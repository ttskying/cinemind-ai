"""规格编排器：一句话/剧本 → 12 模块规格自动组装。

依据：蓝图 §三 L3、§七 P0。
纪律：
  - 默认单模型单次填表（single_pass），不额外增加 LLM 调用，兼容 1 RPM 免费层；
  - 规格骨架、帧数、时间轴、锁定语、双写、曲线绑定由**程序确定性组装**，
    LLM 只在 use_llm=True 时补充语义槽位，不得决定版式与帧数；
  - LLM 填槽失败时降级到确定性基线并如实标注，禁止伪造"AI 已生成规格"。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml

from craft import LIBRARY
from core.truth_state import Project
from spec.registry import REGISTRY
from spec.schema import (
    AcceptanceSpec, ArtDirection, AudioSpec, CameraSpec, Change, Character,
    CharacterBible, Curve, LightingSpec, NegativeSpec, Performance, PerformanceSpec,
    ProductionParams, ProductionSpec, RiskPair, Stage, StyleBible, Timeline,
    TransitionSpec,
)

ROLES_PATH = Path(__file__).resolve().parent / "roles.yaml"

DEFAULT_BEATS = ["开场建立", "事件推进", "情绪转折", "收束定格"]

# 风险 → 正向工艺项（双写配对，确定性）
RISK_POSITIVE_PAIR: dict[str, str] = {
    "N-001": "T-003", "N-002": "P-001", "N-003": "T-001",
    "N-004": "T-002", "N-005": "K-004",
}

# 角色差异轴（身份锁防换脸，差异轴防脸谱化）
TRAIT_AXES: tuple[tuple[str, str], ...] = (
    ("temperament", "气质基调"),
    ("behavior_baseline", "行为基线"),
    ("speech_rhythm", "说话节奏"),
    ("habit_gesture", "习惯动作"),
    ("emotion_trigger", "情绪触发点"),
    ("relation_stance", "关系位势"),
)

EMOTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "悲伤": ("去世", "离世", "死亡", "哭", "泪", "告别", "悲伤", "哀"),
    "温馨": ("重逢", "拥抱", "温暖", "温馨", "微笑", "父亲", "母亲", "家"),
    "惊讶": ("突然", "惊讶", "意外", "愣", "怔"),
    "犹豫": ("犹豫", "迟疑", "欲言又止", "停顿", "不敢"),
    "坚定": ("决定", "坚定", "决意", "挺身", "守护"),
    "释然": ("释然", "放下", "安心", "平静", "痊愈"),
}
EMOTION_ORDER = ("悲伤", "温馨", "犹豫", "坚定", "惊讶", "释然")


def _stable_index(key: str, size: int) -> int:
    """稳定哈希选下标：同一输入必得同一结果，不用随机数，保住可复现性。"""
    if size <= 1:
        return 0
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % size


def _infer_emotion(beat: str, user_input: str, idx: int) -> str:
    for emo, kws in EMOTION_KEYWORDS.items():
        if any(k in beat for k in kws):
            return emo
    for emo, kws in EMOTION_KEYWORDS.items():
        if any(k in user_input for k in kws):
            return EMOTION_ORDER[(EMOTION_ORDER.index(emo) + idx) % len(EMOTION_ORDER)]
    return EMOTION_ORDER[idx % len(EMOTION_ORDER)]


def _ranked_pool(pool: list[Any], emotion: str) -> list[Any]:
    """同情绪优先、其余情绪补位，使阶段数超过单情绪候选数时仍保持去重。"""
    return [i for i in pool if i.emotion == emotion] + [i for i in pool if i.emotion != emotion]


def _pick_distinct(pool: list[Any], key: str, used: set[str], slot: str) -> Any | None:
    """稳定哈希选候选并按 used 线性探测，避免同项目角色/阶段复用同一工艺项。"""
    if not pool:
        return None
    start = _stable_index(f"{key}|{slot}", len(pool))
    for offset in range(len(pool)):
        it = pool[(start + offset) % len(pool)]
        if it.id not in used:
            return it
    return pool[start]


def _assign_traits(chars: list[Character], user_input: str) -> list[str]:
    """为每个人物在六条差异轴上分配互不重复的可观察行为；返回工艺项 ID。"""
    used: dict[str, set[str]] = {axis: set() for axis, _ in TRAIT_AXES}
    chosen_ids: list[str] = []
    for idx, c in enumerate(chars):
        ids: list[str] = []
        for axis, _ in TRAIT_AXES:
            pool = [i for i in LIBRARY.items("character_traits") if i.axis == axis]
            item = _pick_distinct(pool, f"{user_input[:80]}|{c.char_id}|{idx}",
                                  used[axis], axis)
            if item is None:
                continue
            used[axis].add(item.id)
            setattr(c, axis, item.zh)
            ids.append(item.id)
        c.trait_ids = ids
        chosen_ids.extend(ids)
    return chosen_ids


def _build_performances(stages: list[Any], chars: list[Character],
                        user_input: str) -> tuple[list[Performance], list[str], list[dict[str, Any]]]:
    """按(角色, 阶段, 情绪)从工艺库确定性选取表演与微表情，消除全员共用占位。

    台词同源：每(角色, 阶段)从 dialogue 工艺库确定性选 D-xxx，帧号由阶段帧号换算，
    返回的 cue 列表与 M10 audio.dialogue_cues 共用同一来源（单一事实源）。
    """
    actors = chars or [Character(char_id="主角", identity_lock="全程同一张脸")]
    expr_pool = [i for i in LIBRARY.items("performance") if i.emotion]
    micro_pool = [i for i in LIBRARY.items("micro_expression") if i.emotion]
    dialogue_pool = LIBRARY.items("dialogue")
    gaze_pool = [i for i in (LIBRARY.get("E-004"), LIBRARY.get("E-010")) if i]
    used_expr: set[str] = set()
    used_micro: set[str] = set()
    used_dlg: set[str] = set()
    rows: list[Performance] = []
    cues: list[dict[str, Any]] = []
    chosen_ids: list[str] = []
    for idx, st in enumerate(stages):
        emo = _infer_emotion(st.beat, user_input, idx)
        span = max(1, st.end_frame - st.start_frame + 1)
        for c in actors:
            key = f"{user_input[:80]}|{c.char_id}|{st.shot_id}|{emo}"
            expr = _pick_distinct(_ranked_pool(expr_pool, emo), key, used_expr, "expression")
            micro = _pick_distinct(_ranked_pool(micro_pool, emo), key, used_micro, "micro_expression")
            gaze = _pick_distinct(gaze_pool, key, set(), "gaze")
            # 同一项目内尽量让 (角色, 阶段) 覆盖不同台词工艺，打满后允许复用
            dlg = _pick_distinct(dialogue_pool, key, used_dlg, "dialogue")
            if dlg is not None:
                used_dlg.add(dlg.id)
            if expr:
                used_expr.add(expr.id)
            if micro:
                used_micro.add(micro.id)
            ids = [i.id for i in (expr, micro, gaze, dlg) if i]
            chosen_ids.extend(ids)

            # 台词时间轴：起帧在阶段前 1/6 处（留入镜），止帧在阶段后 1/5 前（留气口）
            # D-006 画外声先入须真实提前 6 帧：期望起帧至少距阶段首帧 6 帧，提前量才是 6
            lead = 0
            if dlg is not None and dlg.id != "D-005":
                want = st.start_frame + max(1, span // 6)
                if dlg.id == "D-006":
                    want = st.start_frame + max(6, span // 6)
                    cue_start = max(st.start_frame, want - 6)
                    lead = want - cue_start
                else:
                    cue_start = want
                s_frame, e_frame = want, want
                e_frame = want + max(1, int(span * 0.55)) - 1
                e_frame = min(e_frame, st.end_frame - max(1, span // 5))
                if e_frame <= s_frame:
                    s_frame = max(st.start_frame, min(want, st.end_frame - 1))
                    e_frame = max(s_frame, st.end_frame - 1)
                    cue_start = s_frame - lead if dlg.id == "D-006" else s_frame
            else:
                s_frame, e_frame, cue_start = 0, 0, 0
            breath = (f"句尾气口 {max(1, span // 12)} 帧（句间留 0.5s）"
                      if dlg is not None and dlg.id != "D-005" else
                      "本阶段无台词，呼吸声承载，不配旁白" if dlg is not None else "")
            if dlg is not None and dlg.id == "D-005":
                line_text, lip_text = "（本阶段无台词，以视线/呼吸/手部动作承载）", "全程闭口，无口型"
            elif dlg is not None:
                # 台词文本内容程序不虚构：留可追溯填槽位 + 工艺约束，供 LLM/人工按约束填词
                line_text = f"⟨待填台词：{dlg.label}｜{dlg.zh}⟩"
                lip_text = "与语音逐字对齐，口型帧=语音帧，不提前不滞后"
            else:
                line_text, lip_text = "", "全程闭口，无口型"
            rows.append(Performance(
                stage_id=st.shot_id, character_id=c.char_id, trigger=st.beat,
                expression=expr.zh if expr else "按阶段情绪具体描述，禁止抽象词",
                micro_expression=micro.zh if micro else "按角色情绪具体描述，禁止抽象词",
                gaze=gaze.zh if gaze else "视线目标明确到具体对象，跨阶段不突变",
                gesture=c.habit_gesture,
                line=line_text, lip_sync=lip_text,
                entry_state=f"{c.char_id}@{st.shot_id} 入镜：静止于画面三分线，朝向与上一阶段出镜方向一致",
                exit_state=f"{c.char_id}@{st.shot_id} 出镜：保持同一朝向，不瞬移不闪现，交由下一段首帧承接",
                expression_ids=ids,
                dialogue_style=(f"{dlg.id} {dlg.label}：{dlg.zh}" if dlg is not None else ""),
                speech_frames=[s_frame, e_frame] if (dlg is not None and dlg.id != "D-005") else [],
                breath_after=breath,
            ))
            if dlg is not None:
                cues.append({
                    "stage_id": st.shot_id, "character_id": c.char_id,
                    "dialogue_id": dlg.id, "style": dlg.label,
                    "start_frame": cue_start,
                    "end_frame": e_frame,
                    "silent": dlg.id == "D-005",
                    "lead_frames": lead,
                })
    return rows, chosen_ids, cues


# 叙事功能 → 分镜调度（全局风格锁定，逐阶段镜头有因果变化）
SHOT_FUNCTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "establish": ("开场", "建立", "交代", "全景", "环境", "空镜"),
    "advance": ("推进", "发展", "对话", "行走", "动作", "准备"),
    "turn": ("转折", "冲突", "去世", "离世", "离体", "突然", "意外", "争执", "惊讶"),
    "close": ("重逢", "收束", "定格", "结尾", "结束", "释然", "温馨", "落幕"),
}
CUE_GROUPS: tuple[tuple[str, str], ...] = (
    ("shot_sizes", "shot_size"),
    ("angles", "angle"),
    ("movements", "movement"),
    ("compositions", "composition_rule"),
    ("lighting", "lighting_source"),
    ("ratios", "lighting_ratio"),
    ("cut_methods", "cut_method"),
)


def _infer_shot_function(beat: str, user_input: str, idx: int, total: int) -> str:
    for fn, kws in SHOT_FUNCTION_KEYWORDS.items():
        if any(k in beat for k in kws):
            return fn
    if idx == 0:
        return "establish"
    if idx == total - 1 and total > 1:
        return "close"
    for fn, kws in SHOT_FUNCTION_KEYWORDS.items():
        if any(k in user_input for k in kws):
            return ("turn" if fn == "turn" else "advance") if idx % 2 else "advance"
    return "turn" if idx % 2 else "advance"


def _build_shot_cues(stages: list[Any], user_input: str) -> list[str]:
    """按叙事功能从镜头语法确定性选景气，写入 Stage.shot_cue；返回工艺项 ID。"""
    used: dict[str, set[str]] = {field: set() for _, field in CUE_GROUPS}
    prev: dict[str, str] = {}
    chosen_ids: list[str] = []
    total = len(stages)
    for idx, st in enumerate(stages):
        fn = _infer_shot_function(st.beat, user_input, idx, total)
        cfg = LIBRARY.grammar(fn) or {}
        seed = f"{user_input[:80]}|{st.shot_id}|{fn}"
        cue: dict[str, Any] = {"shot_function": fn,
                               "continuity": cfg.get("continuity", "")}
        for key, field in CUE_GROUPS:
            items = [str(x) for x in cfg.get(key, [])]
            if not items:
                continue
            start = _stable_index(f"{seed}|{field}", len(items))
            picked = None
            for offset in range(len(items)):
                cand = items[(start + offset) % len(items)]
                if cand not in used[field] and cand != prev.get(field):
                    picked = cand
                    break
            if picked is None:
                picked = items[(start + 1) % len(items)] if items[start] == prev.get(field) else items[start]
            cue[field] = (LIBRARY.get(picked).zh or picked) if LIBRARY.get(picked) else picked
            used[field].add(picked)
            prev[field] = picked
        gid = cfg.get("grammar_id")
        if gid:
            chosen_ids.append(str(gid))
        extra = [cue.get("shot_size"), cue.get("movement"), cue.get("composition_rule"),
                 cue.get("lighting_source")]
        chosen_ids.extend(str(x) for x in extra if x)
        st.shot_function = fn
        st.shot_cue = cue
    return chosen_ids


def load_roles() -> dict[str, Any]:
    return yaml.safe_load(ROLES_PATH.read_text(encoding="utf-8"))


class SpecOrchestrator:
    """意图解析 → 槽位规划 → 确定性组装 →（可选）LLM 填槽 → 冲突消解。"""

    def __init__(self, *, use_llm: bool = False, mood: str = "电影感"):
        self.use_llm = use_llm
        self.mood = mood
        self.roles = load_roles()

    # ---- 意图解析与槽位规划 ----
    def plan_slots(self, project: Project, user_input: str) -> dict[str, Any]:
        brief = project.brief or {}
        duration = float(brief.get("duration", 10.0) or 10.0)
        fps = float(brief.get("fps", 24.0) or 24.0)
        beats = brief.get("beats") or DEFAULT_BEATS
        locked = [f for f in project.facts if f.is_authoritative()]
        return {
            "duration": duration, "fps": fps,
            "frames": int(round(duration * fps)),
            "beats": list(beats), "mood": self.mood,
            "user_input": user_input,
            "locked_facts": [{"subject": f.subject, "value": f.value} for f in locked],
            "modules": REGISTRY.required_modules(),
            "roles": [r["id"] for r in self.roles.get("roles", [])],
            "mode": self.roles.get("mode", "single_pass"),
            "craft_items": [i.id for i in LIBRARY.expand(self.mood)],
            "conflicts": LIBRARY.resolve([i.id for i in LIBRARY.expand(self.mood)]),
        }

    # ---- 确定性基线组装（核心自动化能力） ----
    def build_baseline_spec(self, project: Project, user_input: str) -> ProductionSpec:
        plan = self.plan_slots(project, user_input)
        frames = plan["frames"]
        fps = plan["fps"]
        curve_range = (0, frames - 1)
        beat_list = plan["beats"]
        n = max(1, len(beat_list))

        # M07 时间轴：先分配阶段时长（非均分），再建 Stage；首尾相接由程序校验
        stages: list[Stage] = []
        beats = [str(b) for b in beat_list]
        weights_plan = [0.0] * n
        pre_fns = [_infer_shot_function(b, user_input, i, n) for i, b in enumerate(beats)]
        for i, beat in enumerate(beats):
            stages.append(Stage(shot_id=f"s{i+1}", start_frame=0, end_frame=0,
                                beat=beat, event_ids=[],
                                shot_function=pre_fns[i]))
        # 先按功能权重算出每段帧数，再回迁到 Stage（顺序与语义解耦，避免循环依赖）
        def _alloc_weights() -> list[float]:
            base = {"establish": 0.85, "advance": 1.0, "turn": 1.15, "close": 1.1}
            out = []
            for idx, st in enumerate(stages):
                fn = st.shot_function or ("establish" if idx == 0 else
                                          "close" if idx == n - 1 else "advance")
                w = base.get(fn, 1.0) * (1.0 + 0.10 * _stable_index(
                    f"{user_input[:80]}|{st.shot_id}", 3))
                if any(k in st.beat for k in ("转折", "冲突", "去世")): w *= 1.10
                if any(k in st.beat for k in ("收束", "定格", "结尾")): w *= 1.05
                if any(k in st.beat for k in ("建立", "开场", "交代")): w *= 0.95
                out.append(max(0.5, w))
            return out
        min_frames = max(4, min(int(round(fps)), frames // max(1, n * 2)))
        if n <= 1:
            stages[0].start_frame, stages[0].end_frame = 0, frames - 1
            stages[0].weight, stages[0].duration_reason = 1.0, f"单一阶段覆盖全片 {frames} 帧"
        else:
            ws = _alloc_weights()
            total_w = sum(ws)
            raw = [frames * w / total_w for w in ws]
            alloc = [max(min_frames, int(round(x))) for x in raw]
            diff = frames - sum(alloc)
            attempts = 0
            while diff != 0 and attempts < 4:
                attempts += 1
                order = sorted(range(n), key=lambda i: (-abs(raw[i] - alloc[i]), i))
                moved = False
                for i in order:
                    if diff == 0:
                        break
                    step = 1 if diff > 0 else -1
                    if alloc[i] <= max(1, min_frames // 2) and step < 0:
                        continue
                    alloc[i] += step
                    diff -= step
                    moved = True
                if not moved:
                    break
            if sum(alloc) != frames:
                alloc = [frames // n] * n
                for i in range(frames - sum(alloc)):
                    alloc[i % n] += 1
            cursor = 0
            hold_default = max(2, int(round(fps * 0.25)))
            for i, (st, a) in enumerate(zip(stages, alloc)):
                hold = hold_default if st.shot_function == "close" else 0
                st.start_frame, st.end_frame = cursor, cursor + a - 1
                st.hold_frames = hold
                st.weight = round(a / frames, 4) if frames else 0.0
                st.duration_reason = (
                    f"功能={st.shot_function or 'n/a'} 帧数={a}/{frames} 占比={st.weight:.2%}"
                    f"（下限 {min_frames} 帧，定格 {hold} 帧）"
                )
                cursor += a
            stages[-1].end_frame = frames - 1
        events = [{"id": f"e{i+1}", "stage_id": st.shot_id, "action": st.beat}
                  for i, st in enumerate(stages)]
        shot_cue_ids = _build_shot_cues(stages, user_input)

        # M03 身份锁定：locked FACT 直接成为不可漂移锚
        chars: list[Character] = []
        for f in project.facts:
            if f.is_authoritative() and any(k in f.subject for k in
                                            ("人物", "角色", "主角", "女孩", "父亲", "身份", "服装")):
                chars.append(Character(char_id=str(f.value), identity_lock=f"{f.subject}={f.value}",
                                       immutable_fields=[f.subject]))
        if not chars:
            chars = [Character(char_id="主角", identity_lock="全程同一张脸、同一服装",
                               immutable_fields=["五官", "发型", "服装"])]
        trait_ids = _assign_traits(chars, user_input)

        # M09 变化四元组：每阶段边界一条，完成方式由镜头语法的 cut_method 决定
        changes = [Change(change_id=f"c{i+1}", stage_id=st.shot_id,
                          trigger=f"进入阶段{i+1}", carrier="画面",
                          direction="按阶段顺序",
                          completion=str(st.shot_cue.get("cut_method") or "cut"),
                          anchor_frames=[st.start_frame])
                   for i, st in enumerate(stages)]

        # M11 风险双写：每条负面词绑定一条正向工艺动作
        pairs: list[RiskPair] = []
        for neg in LIBRARY.items("negatives"):
            pos = LIBRARY.get(RISK_POSITIVE_PAIR.get(neg.id, "P-001"))
            pairs.append(RiskPair(
                risk_id=neg.id, stage_id=stages[0].shot_id if stages else "",
                risk=neg.label, positive=pos.zh if pos else "按正向动作描述执行",
                negative=neg.zh.replace("负面：", ""),
            ))

        # 把用户意图里出现的抽象词一并展开，避免"精美/电影感"原样留在槽位
        from craft import MOOD_EXPANSION
        moods = [self.mood] + [m for m in MOOD_EXPANSION if m in user_input]
        craft_ids = LIBRARY.resolve([cid for m in moods for cid in MOOD_EXPANSION.get(m, [])])["kept"]
        craft = {i.id: i for i in (LIBRARY.get(cid) for cid in craft_ids) if i}

        def pick(domain: str, default: str = "") -> str:
            hits = [i.zh for i in craft.values() if i.domain == domain]
            return "；".join(hits) if hits else default

        def one(item_id: str, default: str = "") -> str:
            it = LIBRARY.get(item_id)
            return it.zh if it else default

        # 色温曲线采样点必须带 kelvin；每阶段步进受接缝阈值约束（<150K）
        curve = lambda: Curve(curve_id="main", start_frame=curve_range[0],
                              end_frame=curve_range[1],
                              points=[{"frame": st.start_frame, "value": i / max(1, n - 1),
                                       "kelvin": 3200 + 40 * i}
                                      for i, st in enumerate(stages)])
        light_curve, perf_curve, audio_curve = curve(), curve(), curve()

        # 角色×阶段表演指纹：稳定哈希选候选，消除全角色共用同一微表情/占位句
        performances, perf_craft_ids, dialogue_cues = _build_performances(stages, chars, user_input)

        spec = ProductionSpec(
            project_id=project.id, title=project.title, brief=user_input[:500],
            params=ProductionParams(duration=plan["duration"], fps=fps,
                                    aspect=str((project.brief or {}).get("aspect", "9:16")),
                                    model=str((project.brief or {}).get("model", "nano-banana-2"))),
            style=StyleBible(medium=pick("color", "真人实拍质感"),
                             texture=pick("material"),
                             style_lock_phrase="全程同一影像风格，不随阶段变化"),
            characters=CharacterBible(characters=chars),
            art=ArtDirection(space=user_input[:120], material=pick("material")),
            camera=CameraSpec(
                shot_size=one("C-007", "近景，人物胸部以上入画，焦点在眼部"),
                angle=one("C-009", "平视角度，镜头与人物眼睛等高，水平线严格水平"),
                focal=pick("camera", "85mm，f/1.8，焦点锁定眼部，背景虚化"),
                movement=one("C-011", "固定机位，无推拉摇移，无手持抖动"),
                composition_rule=pick("composition", "三分法，主体置于左/右三分线，视线方向留白"),
                framing=one("C-013"),
            ),
            lighting=LightingSpec(source=pick("lighting"), direction=one("L-001", "侧后方 45°"),
                                  ratio="1:3", color_temp_curve=light_curve),
            timeline=Timeline(stages=stages, events=events),
            performance=PerformanceSpec(performances=performances, emotion_curve=perf_curve),
            transitions=TransitionSpec(changes=changes, overlap_frames=0),
            audio=AudioSpec(music_curve=audio_curve, beat_sync="与阶段边界对齐",
                            sfx_cues=[{"frame": c.anchor_frames[0], "cue": c.trigger}
                                      for c in changes if c.anchor_frames],
                            ambient_bed=one("A-003", "跨段环境底噪连续，接缝处不重置、不静音"),
                            ambient_continuous=True,
                            dialogue_cues=dialogue_cues,
                            loudness_target=""),
            negatives=NegativeSpec(pairs=pairs),
            acceptance=AcceptanceSpec(program_checks=REGISTRY.required_checks(),
                                      visual_checks=["身份一致", "无卡顿", "无融化"],
                                      evidence_frames=[], verdict="UNKNOWN"),
            modules={"craft_ids": LIBRARY.resolve(craft_ids + trait_ids + perf_craft_ids + shot_cue_ids)["kept"]},
        )
        return spec

    # ---- 可选 LLM 语义填槽 ----
    def fill(self, project: Project, user_input: str,
             provider: Any | None = None) -> dict[str, Any]:
        spec = self.build_baseline_spec(project, user_input)
        notes = ["确定性基线组装（程序生产规格骨架，非 LLM 自由文本）"]
        if self.use_llm and provider is not None:
            messages = [
                {"role": "system", "content": "你只负责为生成规格补充语义槽位。"
                 "禁止改动 frame 相关字段、模块顺序、锁定语与负面词位置。"},
                {"role": "user", "content":
                 "现有规格（JSON）：\n" + json.dumps(spec.model_dump(mode="json"), ensure_ascii=False)
                 + "\n用户意图：" + user_input
                 + "\n请仅补充各模块的语义字段，返回同结构 JSON，不要输出其他内容。"},
            ]
            try:
                resp = provider.generate(messages, json_mode=True)
                if resp.structured:
                    merged = spec.model_dump(mode="json")
                    incoming = resp.structured
                    # 只允许覆盖非帧/非结构字段，防止 LLM 决定帧数与时间轴
                    for key in ("style", "art", "camera", "lighting", "performance", "audio"):
                        if isinstance(incoming.get(key), dict) and isinstance(merged.get(key), dict):
                            for k, v in incoming[key].items():
                                if k in merged[key] and not isinstance(merged[key][k], (dict, list)):
                                    merged[key][k] = v
                    spec = ProductionSpec.model_validate(merged)
                    notes.append("LLM 语义填槽成功（帧数与骨架仍由程序锁定）")
                else:
                    notes.append("LLM 未返回结构化槽位，保持确定性基线")
            except Exception as exc:
                notes.append(f"LLM 填槽失败，如实降级到确定性基线：{type(exc).__name__}: {exc}")
        return {"spec": spec, "notes": notes, "plan": self.plan_slots(project, user_input)}
