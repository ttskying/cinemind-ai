"""Spec Gate 规格审核门禁：按生产规格书规则逐项判定，输出四态与证据。

依据：蓝图 §六、§七 P1（注入缺陷必须 FAIL 且指出具体模块）。
纪律：与 L1/L2/L3 并列，不合并成百分制；未通过不得进入生成。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from craft import LIBRARY, detect_abstract_terms
from core.truth_state import Project, Verdict
from spec.registry import REGISTRY, missing_required_fields
from spec.schema import ALLOWED_COMPLETIONS, FORBIDDEN_COMPLETIONS, ProductionSpec


def _semantic_texts(spec: ProductionSpec) -> list[str]:
    """收集自由语义槽位文本用于抽象词检测（结构化枚举与程序字段不参与）。"""
    out: list[str] = []
    for obj in (spec.style, spec.art, spec.camera, spec.lighting):
        if obj is None:
            continue
        for v in obj.model_dump(mode="json").values():
            if isinstance(v, str) and v:
                out.append(v)
    if spec.performance:
        for p in spec.performance.performances:
            out.extend(str(v) for v in [
                p.trigger, p.expression, p.micro_expression, p.gaze, p.gesture, p.line,
            ] if v)
    return out


@dataclass
class SpecCheck:
    check: str
    status: Verdict
    detail: str = ""
    evidence: str = ""
    module: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"check": self.check, "status": self.status.value,
                "detail": self.detail, "evidence": self.evidence, "module": self.module}


@dataclass
class SpecAuditReport:
    status: Verdict = Verdict.PASS
    checks: list[SpecCheck] = field(default_factory=list)
    spec_version: str = ""
    craft_version: str = ""
    dialect_version: str = ""

    @property
    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in Verdict}
        for c in self.checks:
            out[c.status.value] += 1
        return out

    @property
    def deliverable(self) -> bool:
        return not any(c.status is Verdict.FAIL for c in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "checks": [c.to_dict() for c in self.checks],
            "counts": self.counts, "deliverable": self.deliverable,
            "spec_version": self.spec_version, "craft_version": self.craft_version,
            "dialect_version": self.dialect_version,
        }


class SpecAuditor:
    """规格门禁；规则名与 ModuleRegistry.required_checks() 对齐。"""

    def __init__(self, dialect: dict[str, Any] | None = None,
                 profile: dict[str, Any] | None = None,
                 prompt_length: int | None = None):
        self.dialect = dialect or {}
        self.profile = profile
        self.prompt_length = prompt_length

    def _add(self, checks: list[SpecCheck], name: str, ok: bool | None,
             detail: str, evidence: str = "", module: str = "",
             *, fail_on_false: bool = True) -> None:
        if ok is None:
            status = Verdict.UNKNOWN
        elif ok:
            status = Verdict.PASS
        else:
            status = Verdict.FAIL if fail_on_false else Verdict.RISK
        checks.append(SpecCheck(check=name, status=status, detail=detail,
                                evidence=evidence, module=module))

    def audit(self, spec: ProductionSpec, project: Project | None = None) -> SpecAuditReport:
        checks: list[SpecCheck] = []

        # 0. 模块齐全率（蓝图 P0：100%）
        presence = REGISTRY.module_presence(spec)
        missing = [k for k, v in presence.items() if not v]
        self._add(checks, "module_completeness", not missing,
                  f"12 模块齐全 {sum(presence.values())}/{len(presence)}"
                  + (f"；缺失：{','.join(missing)}" if missing else ""),
                  f"spec_version={spec.spec_version}", module=",".join(missing))

        p = spec.params
        frames = p.frames if p else 0

        # 1. 帧数等式 + declared_frames 一致性 + 时间轴覆盖范围
        problems: list[str] = []
        if p is None:
            problems.append("M01 缺失")
        else:
            if p.frames != int(round(p.duration * p.fps)):
                problems.append("frames 计算不一致")
            if p.declared_frames is not None and p.declared_frames != p.frames:
                problems.append(f"LLM 自填帧数 {p.declared_frames} != 程序计算 {p.frames}")
            if spec.timeline and spec.timeline.stages:
                last = max(st.end_frame for st in spec.timeline.stages)
                if last != p.frames - 1:
                    problems.append(f"时间轴末帧 {last} != frames-1 {p.frames-1}")
        self._add(checks, "frame_equation", not problems,
                  "；".join(problems) or f"frames={frames}=duration*fps，时间轴覆盖一致",
                  f"duration={p.duration if p else None}, fps={p.fps if p else None}", "M01,M07")

        # 2. 模型能力兼容（unknown 一律不支持）
        required = self.dialect.get("capabilities_required", [])
        caps = (self.profile or {}).get("capabilities", {})
        bad = [c for c in required if caps.get(c) is not True]
        self._add(checks, "params_capable", (None if (required and not self.profile) else not bad),
                  ("能力档案未提供，无法判定：" + ",".join(required)) if required and not self.profile
                  else ("不支持/未确认能力：" + ",".join(bad) if bad else "方言所需能力均被模型档案确认"),
                  f"dialect={self.dialect.get('id','')}", "M01")

        # 3. 提示词长度上限
        max_len = self.dialect.get("max_length")
        if self.prompt_length is None or max_len is None:
            self._add(checks, "prompt_length", None, "未提供编译产物长度或方言上限", "", "M01")
        else:
            self._add(checks, "prompt_length", self.prompt_length <= max_len,
                      f"长度 {self.prompt_length} / 上限 {max_len}",
                      f"dialect={self.dialect.get('id','')}", "M01")

        # 4. 风格锁定语
        sl = spec.style.style_lock_phrase if spec.style else ""
        self._add(checks, "style_lock", bool(sl.strip()),
                  "风格锁定语存在" if sl.strip() else "缺少风格锁定语（风格会逐段漂移）",
                  sl, "M02")

        # 5. 身份锁定与 locked FACT 一致
        ids = spec.characters.characters if spec.characters else []
        lock_issues = [c.char_id for c in ids if not c.identity_lock.strip()]
        if project:
            locked = [f for f in project.facts if f.is_authoritative()]
            text = " ".join(c.identity_lock for c in ids)
            for f in locked:
                if str(f.value) not in text and any(k in f.subject for k in
                                                    ("人物", "角色", "主角", "女孩", "父亲", "服装")):
                    lock_issues.append(f"locked FACT 未进入身份锁定：{f.subject}={f.value}")
        self._add(checks, "identity_lock", bool(ids) and not lock_issues,
                  "；".join(lock_issues) or f"{len(ids)} 个人物均有身份锁定",
                  ",".join(c.identity_lock for c in ids), "M03")

        # 6. 三条曲线绑定
        cids = spec.curve_ids()
        curves = [spec.lighting.color_temp_curve if spec.lighting else None,
                  spec.performance.emotion_curve if spec.performance else None,
                  spec.audio.music_curve if spec.audio else None]
        ranges = [c.frame_range for c in curves if c is not None]
        unique_ids = {v for v in cids.values() if v}
        curve_ok = (len(curves) == 3 and all(c is not None for c in curves)
                    and len(unique_ids) == 1 and len(set(ranges)) == 1)
        self._add(checks, "curve_binding", curve_ok,
                  f"curve_ids={cids}, frame_ranges={ranges}", "M06,M08,M10 共享 curve_id", "M06,M08,M10")

        # 7. 时间轴首尾相接
        stages = sorted(spec.timeline.stages, key=lambda s: s.start_frame) if spec.timeline else []
        tc_issues: list[str] = []
        if not stages:
            tc_issues.append("时间轴无阶段")
        else:
            if stages[0].start_frame != 0:
                tc_issues.append(f"首帧 {stages[0].start_frame} != 0")
            for a, b in zip(stages, stages[1:]):
                if a.end_frame + 1 != b.start_frame:
                    tc_issues.append(f"{a.shot_id}.end={a.end_frame} 与 {b.shot_id}.start={b.start_frame} 不连续")
        self._add(checks, "timeline_contiguous", not tc_issues,
                  "；".join(tc_issues) or f"{len(stages)} 个阶段首尾相接",
                  ",".join(f"{s.shot_id}:{s.start_frame}-{s.end_frame}" for s in stages), "M07")

        # 8. 变化四元组
        changes = spec.transitions.changes if spec.transitions else []
        quad = [c.change_id for c in changes
                if not all([c.trigger, c.carrier, c.direction, c.completion])]
        self._add(checks, "change_quadruple", bool(changes) and not quad,
                  f"四元组缺失：{','.join(quad)}" if quad else f"{len(changes)} 条变化四元组完整",
                  "trigger/carrier/direction/completion", "M09")

        # 9. 完成方式受控（禁止融化/渐变）
        bad_comp = [f"{c.change_id}:{c.completion}" for c in changes
                    if c.completion not in ALLOWED_COMPLETIONS
                    or any(w in c.completion for w in FORBIDDEN_COMPLETIONS)]
        self._add(checks, "completion_allowed", not bad_comp,
                  f"不受控完成方式：{','.join(bad_comp)}" if bad_comp else "全部为受控切换方式",
                  "allowed=" + ",".join(sorted(ALLOWED_COMPLETIONS)), "M09")

        # 10. 风险双写配对率
        pairs = spec.negatives.pairs if spec.negatives else []
        incomplete = [r.risk_id for r in pairs if not r.positive.strip() or not r.negative.strip()]
        expected = {i.id for i in LIBRARY.items("negatives")}
        covered = {r.risk_id for r in pairs}
        gaps = sorted(expected - covered)
        issues = []
        if incomplete:
            issues.append(f"双写不完整：{','.join(incomplete)}")
        if gaps:
            issues.append(f"负面工艺项未覆盖：{','.join(gaps)}")
        if not pairs:
            issues.append("无负面词配对")
        self._add(checks, "risk_double_write", not issues,
                  "；".join(issues) or f"{len(pairs)} 条风险双写配对率 100%",
                  f"positives+negatives={len(pairs)*2}", "M11")

        # 10b. 字段级必填约束（景别/角度/焦段/运镜/构图/光/色温/微表情/出入镜状态）
        missing = missing_required_fields(spec)
        self._add(checks, "field_completeness", not missing,
                  "字段级必填结构齐全" if not missing
                  else "必填字段缺失：" + ",".join(missing),
                  f"required_fields={len(REGISTRY.required_checks())}",
                  ",".join(sorted({m.split('.')[0] for m in missing})) or "M05,M06,M08")

        # 10c. 角色差异轴（身份锁防换脸，差异轴防脸谱化）
        from spec.orchestrator import TRAIT_AXES
        axes = [a for a, _ in TRAIT_AXES]
        ids = spec.characters.characters if spec.characters else []
        diff_issues: list[str] = []
        abstract_labels = ("温柔", "开朗", "霸气", "高冷", "内向", "外向", "善良", "活泼", "冷酷", "甜美")
        observable = ("视线", "目光", "手", "肩", "呼吸", "停顿", "朝向", "嘴", "眉", "眼睑",
                      "步", "重心", "声", "喉", "下颌", "额", "转", "抬", "收", "落", "mm", "°", "s")
        for c in ids:
            empty = [a for a in axes if not str(getattr(c, a, "")).strip()]
            if empty:
                diff_issues.append(f"{c.char_id} 缺差异轴：{','.join(empty)}")
            for a in axes:
                val = str(getattr(c, a, ""))
                if val and any(w in val for w in abstract_labels) and not any(o in val for o in observable):
                    diff_issues.append(f"{c.char_id}.{a} 为抽象脸谱词且无可观察行为")
        if len(ids) >= 2:
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    a, b = ids[i], ids[j]
                    va = [str(getattr(a, k, "")) for k in axes]
                    vb = [str(getattr(b, k, "")) for k in axes]
                    same = sum(1 for x, y in zip(va, vb) if x and x == y)
                    if same >= len(axes) - 1:
                        diff_issues.append(f"{a.char_id} 与 {b.char_id} 差异轴重合 {same}/{len(axes)}")
        rows_all = spec.performance.performances if spec.performance else []
        if ids and rows_all:
            for c in ids:
                if not any(p.character_id == c.char_id for p in rows_all):
                    diff_issues.append(f"{c.char_id} 无绑定表演记录")
        self._add(checks, "character_differentiation", not diff_issues,
                  "；".join(diff_issues) or f"{len(ids)} 个人物六轴差异齐全且无脸谱化",
                  f"axes={len(axes)},traits={sum(len(c.trait_ids) for c in ids)}", "M03")

        # 10d. 表演指纹多样性（跨阶段/跨角色不得复用同一表情占位）
        perf_issues: list[str] = []
        placeholders = ("与阶段情绪一致", "表情自然", "面带微笑", "正常表情", "略显悲伤")
        for p in rows_all:
            for field_name in ("expression", "micro_expression"):
                val = str(getattr(p, field_name, ""))
                if any(ph in val for ph in placeholders):
                    perf_issues.append(f"{p.stage_id}.{field_name} 为抽象占位句")
        if ids and any(p.character_id for p in rows_all):
            unknown = sorted({p.character_id for p in rows_all
                              if p.character_id not in {c.char_id for c in ids}})
            if unknown:
                perf_issues.append(f"表演绑定未知角色：{','.join(unknown)}")
        by_stage: dict[str, list[str]] = {}
        for p in rows_all:
            if p.micro_expression:
                by_stage.setdefault(p.stage_id, []).append(p.micro_expression)
        for sid, vals in by_stage.items():
            if len(vals) >= 2 and len(set(vals)) < len(vals):
                perf_issues.append(f"{sid} 同阶段多角色共用同一微表情")
        u_micro = len({p.micro_expression for p in rows_all if p.micro_expression})
        u_expr = len({p.expression for p in rows_all if p.expression})
        if len(rows_all) >= 2 and u_micro < min(2, len(rows_all)):
            perf_issues.append(f"微表情去重不足：{u_micro}/{len(rows_all)}")
        if len(rows_all) >= 3 and u_expr < min(3, len(rows_all)):
            perf_issues.append(f"表情去重不足：{u_expr}/{len(rows_all)}")
        self._add(checks, "performance_variety", not perf_issues,
                  "；".join(perf_issues) or f"表演指纹多样：表情 {u_expr} 种 / 微表情 {u_micro} 种",
                  f"rows={len(rows_all)},unique_micro={u_micro},unique_expr={u_expr}", "M08")

        # 10f. 镜头语法门禁（逐阶段分镜：功能→景别/机位/运镜/构图/光位/切换）
        stages_all = spec.timeline.stages if spec.timeline else []
        transitions = spec.transitions.changes if spec.transitions else []
        forbidden_cues = ("morph", "melt", "融化", "渐变")
        gm_issues: list[str] = []
        if not stages_all:
            gm_issues.append("时间轴无阶段，无法判定镜头语法")
        for st in stages_all:
            cue = dict(st.shot_cue or {})
            if not cue:
                gm_issues.append(f"{st.shot_id} 缺分镜调度字段")
                continue
            fn = st.shot_function or cue.get("shot_function", "")
            if not str(st.shot_function or "").strip():
                gm_issues.append(f"{st.shot_id} 未标注叙事功能")
            cfg = LIBRARY.grammar(fn)
            if not cfg:
                gm_issues.append(f"{st.shot_id} 未知叙事功能：{fn}")
                continue
            for key, field in (("shot_sizes", "shot_size"), ("angles", "angle"),
                               ("movements", "movement"), ("compositions", "composition_rule"),
                               ("lighting", "lighting_source"), ("ratios", "lighting_ratio"),
                               ("cut_methods", "cut_method")):
                val = str(cue.get(field, "")).strip()
                if not val:
                    gm_issues.append(f"{st.shot_id} 缺{field}")
                    continue
                if any(bad in val for bad in forbidden_cues):
                    gm_issues.append(f"{st.shot_id}.{field} 含未受控形变词")
            cut = str(cue.get("cut_method", ""))
            allowed_cuts = set(cfg.get("cut_methods", []))
            if allowed_cuts and cut not in allowed_cuts:
                gm_issues.append(f"{st.shot_id} 切换方式 {cut} 不属 {fn} 允许集")
        for ch in transitions:
            comp = str(getattr(ch, "completion", ""))
            if not comp or comp not in ALLOWED_COMPLETIONS:
                gm_issues.append(f"{getattr(ch, 'change_id', '?')} 完成方式非法：{comp or '空'}")
        self._add(checks, "shot_grammar", not gm_issues,
                  "；".join(gm_issues) or f"{len(stages_all)} 个阶段分镜字段齐全且切换合法",
                  f"stages={len(stages_all)},changes={len(transitions)}", "M07,M09")

        # 10g. 镜头多样性（禁止全片单机位/单景别/单光位）
        var_issues: list[str] = []
        if len(stages_all) >= 2:
            for field in ("shot_size", "movement", "composition_rule", "lighting_source"):
                vals = [str((st.shot_cue or {}).get(field, "")) for st in stages_all]
                if len({v for v in vals if v}) < 2:
                    var_issues.append(f"全片 {field} 未变化（{len(stages_all)} 阶段同一选择）")
            ratios = [str((st.shot_cue or {}).get("lighting_ratio", "")) for st in stages_all]
            if len({r for r in ratios if r}) < 2:
                var_issues.append("全片光比未变化")
        # 景别跨级必须显式声明切换方式（禁无因跳级）
        size_rank = {"全景": 1, "中景": 2, "近景": 3, "特写": 4}
        def _rank(label: str) -> int:
            if "85mm" in label or "特写" in label:
                return 4
            return next((r for k, r in size_rank.items() if k in label), 0)
        for i in range(len(stages_all) - 1):
            a, b = stages_all[i], stages_all[i + 1]
            ra = _rank(str((a.shot_cue or {}).get("shot_size", "")))
            rb = _rank(str((b.shot_cue or {}).get("shot_size", "")))
            if ra and rb and abs(ra - rb) >= 2:
                cut = str((b.shot_cue or {}).get("cut_method", ""))
                if cut not in ("match_cut", "cut"):
                    var_issues.append(f"{a.shot_id}→{b.shot_id} 景别跨 {abs(ra-rb)} 级缺显式切换")
        self._add(checks, "shot_variety", not var_issues,
                  "；".join(var_issues) or "景别/运镜/构图/光位/光比跨阶段有因果变化",
                  f"variants={len({str((st.shot_cue or {}).get('shot_size','')) for st in stages_all})}", "M05,M06,M07")

        # 10e. 抽象词检测（抽象词必须被具体工艺项承接）
        craft_ids = spec.modules.get("craft_ids", []) if spec.modules else []
        abstract = detect_abstract_terms(_semantic_texts(spec), craft_ids=list(craft_ids))
        self._add(checks, "abstract_word_detection", abstract["status"] == "PASS",
                  abstract["detail"], f"hits={abstract['hits']}", "M02,M04,M05,M06,M08")

        # 10h. 阶段时长分配（非均分 + 帧数守恒 + 收束定格 + 理由可审计）
        dur_issues: list[str] = []
        if not stages_all:
            dur_issues.append("时间轴无阶段，无法判定时长分配")
        else:
            total = sum(st.end_frame - st.start_frame + 1 for st in stages_all)
            expect = spec.params.frames if spec.params else 0
            if expect and total != expect:
                dur_issues.append(f"阶段帧数合计 {total} != 总帧数 {expect}")
            if stages_all[-1].end_frame >= expect > 0:
                dur_issues.append(f"末帧 {stages_all[-1].end_frame} 越过总帧数-1 {expect - 1}")
            spans = [st.end_frame - st.start_frame + 1 for st in stages_all]
            if any(x <= 0 for x in spans):
                dur_issues.append("存在空阶段（时长 ≤0 帧）")
            for st in stages_all:
                if not str(st.duration_reason or "").strip():
                    dur_issues.append(f"{st.shot_id} 缺时长理由")
                if f"{st.end_frame - st.start_frame + 1}/{expect}" not in str(st.duration_reason or ""):
                    dur_issues.append(f"{st.shot_id} 时长理由与帧号不一致")
            if len(stages_all) >= 2:
                if len(set(st.weight for st in stages_all)) == 1 and all(st.weight == 1.0 for st in stages_all):
                    dur_issues.append("所有阶段权重均为 1.0（退化为均分）")
                if len(set(spans)) == 1 and expect >= len(stages_all) * 24:
                    dur_issues.append("各阶段帧数完全相同（未按叙事功能分配）")
                if max(spans) <= min(spans):
                    dur_issues.append("阶段时长无长短差异")
                if not any(st.hold_frames > 0 for st in stages_all):
                    dur_issues.append("收束阶段缺定格帧（hold_frames=0）")
        self._add(checks, "stage_duration", not dur_issues,
                  "；".join(dur_issues) or
                  f"{len(stages_all)} 段按功能分配：" + ",".join(
                      f"{st.shot_id}={st.end_frame - st.start_frame + 1}f" for st in stages_all),
                  f"fps={spec.params.fps if spec.params else None},frames={expect}", "M07")

        # 10i. 台词与对白绑定（每段有台词工艺；说话帧与阶段对齐；声画/口型不自相矛盾）
        dlg_issues: list[str] = []
        rows_all_p = spec.performance.performances if spec.performance else []
        if not rows_all_p:
            dlg_issues.append("无表演行，无法判定台词绑定")
        stage_by_id = {st.shot_id: st for st in stages_all}
        seen_dlg: set[str] = set()
        for row in rows_all_p:
            dstyle = str(row.dialogue_style or "").strip()
            if not dstyle:
                dlg_issues.append(f"{row.stage_id}.{row.character_id} 缺台词工艺")
                continue
            did = dstyle.split()[0]
            if LIBRARY.get(did) is None or LIBRARY.get(did).domain != "dialogue":
                dlg_issues.append(f"{row.stage_id}.{row.character_id} 未知台词工艺 {did}")
                continue
            seen_dlg.add(did)
            silent = did == "D-005"
            sf = list(row.speech_frames)
            st = stage_by_id.get(row.stage_id)
            if silent:
                if sf:
                    dlg_issues.append(f"{row.stage_id}.{row.character_id} 沉默阶段仍写说话帧 {sf}")
                if "闭口" not in str(row.lip_sync or "") and "无口型" not in str(row.lip_sync or ""):
                    dlg_issues.append(f"{row.stage_id}.{row.character_id} 沉默阶段口型未声明闭合")
            else:
                if len(sf) < 2 or sf[0] >= sf[1]:
                    dlg_issues.append(f"{row.stage_id}.{row.character_id} 说话帧非法：{sf}")
                elif st is not None:
                    if sf[0] < st.start_frame or sf[1] > st.end_frame:
                        dlg_issues.append(
                            f"{row.stage_id}.{row.character_id} 说话帧 {sf} 越出阶段 {st.start_frame}-{st.end_frame}")
                if not str(row.line or "").strip():
                    dlg_issues.append(f"{row.stage_id}.{row.character_id} 有说话帧但无台词")
                if not str(row.breath_after or "").strip():
                    dlg_issues.append(f"{row.stage_id}.{row.character_id} 缺句尾气口说明")
        if rows_all_p and not seen_dlg:
            dlg_issues.append("全片无任何台词工艺（可能丢失对白）")
        # M10 对白时间点与表演行同源一致
        cue_map = {(c.get("stage_id"), c.get("character_id")): c
                   for c in (spec.audio.dialogue_cues if spec.audio else [])}
        if rows_all_p and spec.audio:
            for row in rows_all_p:
                row_style = str(row.dialogue_style or "").strip()
                if not row_style:
                    continue
                did = row_style.split()[0]
                cue = cue_map.get((row.stage_id, row.character_id))
                if cue is None:
                    dlg_issues.append(f"{row.stage_id}.{row.character_id} 台词未落入 M10 对白时间点")
                    continue
                if str(cue.get("dialogue_id")) != did:
                    dlg_issues.append(f"{row.stage_id}.{row.character_id} M10 工艺与 M08 不一致")
                if did != "D-005" and cue.get("start_frame") is not None and row.speech_frames:
                    if int(cue["start_frame"]) > int(row.speech_frames[0]) and int(cue.get("lead_frames", 0)) == 0:
                        dlg_issues.append(f"{row.stage_id}.{row.character_id} M10 起帧晚于说话帧")
                    if int(cue.get("end_frame", -1)) != int(row.speech_frames[-1]):
                        dlg_issues.append(f"{row.stage_id}.{row.character_id} M10 止帧与 M08 不一致")
                if did == "D-006" and int(cue.get("lead_frames", 0)) != 6:
                    dlg_issues.append(f"{row.stage_id}.{row.character_id} 画外声先入提前量不足 6 帧")
        self._add(checks, "dialogue_binding", not dlg_issues,
                  "；".join(dlg_issues) or
                  f"{len(rows_all_p)} 行台词工艺齐全，覆盖 {len(seen_dlg)} 种工艺，帧号与阶段对齐",
                  f"dialogue_cues={len(spec.audio.dialogue_cues) if spec.audio else 0}", "M08,M10")

        # 10j. 环境底噪连续性（跨段不重置/不静音）
        amb_issues: list[str] = []
        if spec.audio is None:
            amb_issues.append("M10 缺失")
        else:
            if not str(spec.audio.ambient_bed or "").strip():
                amb_issues.append("缺环境底噪描述（接缝易静音/重置）")
            if not spec.audio.ambient_continuous:
                amb_issues.append("ambient_continuous=False（接缝会断开）")
            if not spec.audio.dialogue_cues:
                amb_issues.append("无对白时间点（对白/旁白时间轴缺失）")
            for cue in spec.audio.dialogue_cues:
                if not cue.get("silent") and cue.get("start_frame", 0) > cue.get("end_frame", 0):
                    amb_issues.append(f"{cue.get('stage_id')} 对白起止帧倒置")
                if not str(cue.get("dialogue_id", "")).strip():
                    amb_issues.append(f"{cue.get('stage_id')} 对白缺工艺追溯")
        self._add(checks, "ambient_continuity", not amb_issues,
                  "；".join(amb_issues) or "环境底噪跨段连续，对白时间点齐全且带工艺追溯",
                  str(spec.audio.ambient_bed if spec.audio else ""), "M10")

        # 11. 工艺项冲突消解（若规格携带 craft_ids）
        if craft_ids:
            res = LIBRARY.resolve(list(craft_ids))
            self._add(checks, "craft_conflicts", not res["conflicts_remaining"],
                      f"冲突剔除 {len(res['conflicts_remaining'])} 项" if res["conflicts_remaining"]
                      else f"{len(res['kept'])} 项工艺无冲突",
                      f"craft_version={spec.craft_version}", "M04,M05,M06")
        else:
            self._add(checks, "craft_conflicts", None,
                      "规格未携带 craft_ids，跳过冲突判定", "", "M04,M05,M06")

        # 12. 注册模块门禁约定
        extra = [d.key for d in REGISTRY.definitions() if d.field is None]
        bad_reg = [k for k in extra if not REGISTRY.get(k).required_checks
                   or REGISTRY.get(k).render_order <= 0]
        self._add(checks, "module_registration", not bad_reg,
                  f"扩展模块缺门禁约定：{','.join(bad_reg)}" if bad_reg
                  else f"固定 12 模块 + {len(extra)} 扩展模块注册合规",
                  f"required_checks={len(REGISTRY.required_checks())}", "M12")

        status = Verdict.PASS
        if any(c.status is Verdict.FAIL for c in checks):
            status = Verdict.FAIL
        elif any(c.status is Verdict.UNKNOWN for c in checks):
            status = Verdict.UNKNOWN
        elif any(c.status is Verdict.RISK for c in checks):
            status = Verdict.RISK
        return SpecAuditReport(status=status, checks=checks,
                               spec_version=spec.spec_version,
                               craft_version=spec.craft_version,
                               dialect_version=str(self.dialect.get("version", "")))


def audit_spec(spec: ProductionSpec, *, project: Project | None = None,
               dialect: dict[str, Any] | None = None,
               profile: dict[str, Any] | None = None,
               prompt_length: int | None = None) -> SpecAuditReport:
    return SpecAuditor(dialect=dialect, profile=profile,
                       prompt_length=prompt_length).audit(spec, project)
