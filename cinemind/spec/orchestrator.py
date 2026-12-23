"""规格编排器：一句话/剧本 → 12 模块规格自动组装。

依据：蓝图 §三 L3、§七 P0。
纪律：
  - 默认单模型单次填表（single_pass），不额外增加 LLM 调用，兼容 1 RPM 免费层；
  - 规格骨架、帧数、时间轴、锁定语、双写、曲线绑定由**程序确定性组装**，
    LLM 只在 use_llm=True 时补充语义槽位，不得决定版式与帧数；
  - LLM 填槽失败时降级到确定性基线并如实标注，禁止伪造"AI 已生成规格"。
"""

from __future__ import annotations

import json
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

        # M07 时间轴：阶段首尾相接（帧号连续，无重叠无空隙）
        stages: list[Stage] = []
        for i, beat in enumerate(beat_list):
            start = i * frames // n
            end = ((i + 1) * frames // n) - 1 if i < n - 1 else frames - 1
            stages.append(Stage(shot_id=f"s{i+1}", start_frame=start, end_frame=end,
                                beat=str(beat), event_ids=[]))
        events = [{"id": f"e{i+1}", "stage_id": st.shot_id, "action": st.beat}
                  for i, st in enumerate(stages)]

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

        # M09 变化四元组：每阶段边界一条，完成方式一律 cut
        changes = [Change(change_id=f"c{i+1}", stage_id=st.shot_id,
                          trigger=f"进入阶段{i+1}", carrier="画面",
                          direction="按阶段顺序", completion="cut",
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

        # 出入镜状态：由阶段动作与镜头骨架确定，作为下一段的边界锚
        performances = []
        for idx, st in enumerate(stages):
            performances.append(Performance(
                stage_id=st.shot_id, trigger=st.beat,
                expression="与阶段情绪一致",
                micro_expression=one("E-001", "嘴角上扬约 2mm，仅颧大肌参与，其余面部肌群保持"),
                gaze=one("E-004", "视线偏移约 5°，头部不动，仅眼球运动"),
                entry_state=f"{st.shot_id} 入镜：静止于画面三分线，朝向与上一阶段出镜方向一致",
                exit_state=f"{st.shot_id} 出镜：保持同一朝向，不瞬移不闪现，交由下一段首帧承接",
            ))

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
                                      for c in changes if c.anchor_frames]),
            negatives=NegativeSpec(pairs=pairs),
            acceptance=AcceptanceSpec(program_checks=REGISTRY.required_checks(),
                                      visual_checks=["身份一致", "无卡顿", "无融化"],
                                      evidence_frames=[], verdict="UNKNOWN"),
            modules={"craft_ids": craft_ids},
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
