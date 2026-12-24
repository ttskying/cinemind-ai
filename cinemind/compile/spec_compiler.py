"""确定性规格编译器：ProductionSpec → 目标模型方言提示词。

依据：蓝图 §三 L4、§七 P0 验收（同输入编译 3 次哈希一致）。
纪律：
  - 版式、顺序、时间码、锁定语、负面词位置、帧数均由程序渲染，LLM 不参与；
  - 渲染顺序来自 ModuleRegistry.render_order，新增模块自带 render_order 即生效；
  - 编译结果带 digest / spec_version / craft_version / dialect_version，可追溯。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from craft import LIBRARY
from core.truth_state import Verdict
from spec.registry import REGISTRY
from spec.schema import ProductionSpec

DIALECT_DIR = Path(__file__).resolve().parent / "dialects"


def load_dialect(dialect_id: str) -> dict[str, Any]:
    path = DIALECT_DIR / f"{dialect_id}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"提示词方言不存在：{path}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def list_dialects() -> list[str]:
    return sorted(p.stem for p in DIALECT_DIR.glob("*.yaml"))


@dataclass
class SpecCompileResult:
    prompt: str
    digest: str
    dialect: str
    spec_version: str
    craft_version: str
    dialect_version: str
    warnings: list[str] = field(default_factory=list)
    status: Verdict = Verdict.PASS

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt": self.prompt, "digest": self.digest, "dialect": self.dialect,
            "spec_version": self.spec_version, "craft_version": self.craft_version,
            "dialect_version": self.dialect_version,
            "warnings": self.warnings, "status": self.status.value,
        }


class SpecCompiler:
    """把规格渲染成目标模型可读提示词（纯确定性，无随机、无 LLM）。"""

    def __init__(self, dialect_id: str = "generic-zh"):
        self.dialect_id = dialect_id
        self.dialect = load_dialect(dialect_id)

    # ---- 各模块渲染器（固定句式，值来自规格） ----
    def _lines(self, pairs: list[tuple[str, Any]], *, lang: str = "zh") -> list[str]:
        sep = "：" if lang == "zh" else ": "
        return [f"{k}{sep}{v}" for k, v in pairs if v not in (None, "", [], {})]

    def _M01(self, s: ProductionSpec, lang: str) -> list[str]:
        p = s.params
        if p is None:
            return []
        en = lang == "en"
        labels = ("Duration", "FPS", "Frames(computed)", "Aspect", "Resolution",
                  "Seed", "Model", "Language") if en else (
                  "时长", "帧率", "总帧数(程序计算)", "画幅", "分辨率", "随机种子", "目标模型", "语言")
        return self._lines(list(zip(labels, [p.duration, p.fps, p.frames, p.aspect,
                                             p.resolution, p.seed, p.model, p.language])), lang=lang)

    def _M02(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.style
        if v is None:
            return []
        en = lang == "en"
        labels = ("Medium", "Film stock", "Color science", "Era", "Locale", "Texture",
                  "Style lock") if en else ("媒介", "胶片/画质", "色彩科学", "时代", "地域", "材质基调", "风格锁定语")
        return self._lines(list(zip(labels, [v.medium, v.film_stock, v.color_science, v.era,
                                             v.locale, v.texture, v.style_lock_phrase])), lang=lang)

    def _M03(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.characters
        if v is None:
            return []
        out: list[str] = []
        tmpl = self.dialect.get("lock_template", "身份锁定：{identity_lock}；全程不变：{immutable_fields}")
        for c in v.characters:
            out.append(f"[{c.char_id}] " + " / ".join(self._lines([
                ("五官", c.face), ("发型", c.hair), ("服装", c.wardrobe),
                ("道具", ",".join(c.props)), ("参考锚", c.ref_anchor),
            ])))
            out.append(tmpl.format(identity_lock=c.identity_lock,
                                   immutable_fields=",".join(c.immutable_fields)))
            axes = " / ".join(self._lines([
                ("气质基调", c.temperament), ("行为基线", c.behavior_baseline),
                ("说话节奏", c.speech_rhythm), ("习惯动作", c.habit_gesture),
                ("情绪触发", c.emotion_trigger), ("关系位势", c.relation_stance),
            ]))
            if axes.strip():
                out.append("  差异轴：" + axes)
        return out

    def _M04(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.art
        if v is None:
            return []
        return self._lines([("空间", v.space), ("陈设", v.set_dressing), ("材质", v.material),
                            ("天气", v.weather), ("色板", v.palette), ("色彩脚本", v.color_script)])

    def _M05(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.camera
        if v is None:
            return []
        return self._lines([("景别", v.shot_size), ("角度", v.angle), ("焦段", v.focal),
                            ("机位", v.position), ("运镜", v.movement),
                            ("景深", v.depth_of_field), ("曝光", v.exposure),
                            ("构图规则", v.composition_rule), ("取景", v.framing)])

    def _M06(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.lighting
        if v is None:
            return []
        c = v.color_temp_curve
        return self._lines([("光源", v.source), ("方向", v.direction),
                            ("色温曲线", f"{c.curve_id} [{c.start_frame},{c.end_frame}] {len(c.points)}点"),
                            ("光比", v.ratio), ("随时间变化", v.change_over_time)])

    def _M07(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.timeline
        if v is None:
            return []
        by_frame = self.dialect.get("timecode_format") == "frame"
        out: list[str] = []
        for st in v.stages:
            a, b = s.stage_seconds(st)
            tc = (f"帧 {st.start_frame}-{st.end_frame}" if by_frame
                  else f"{a:.3f}-{b:.3f}s")
            out.append(f"[{st.shot_id}] {tc} | {st.beat} | events={','.join(st.event_ids)}")
            cue = st.shot_cue or {}
            if cue:
                parts = " / ".join(self._lines([
                    ("功能", st.shot_function), ("景别", cue.get("shot_size")),
                    ("角度", cue.get("angle")), ("运镜", cue.get("movement")),
                    ("构图", cue.get("composition_rule")), ("光源", cue.get("lighting_source")),
                    ("光比", cue.get("lighting_ratio")), ("切换", cue.get("cut_method")),
                ]))
                if parts:
                    out.append("  分镜：" + parts)
        for e in v.events:
            out.append(f"[event] {e.get('id','')} @{e.get('stage_id','')} {e.get('action','')}")
        return out

    def _M08(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.performance
        if v is None:
            return []
        out: list[str] = []
        for p in v.performances:
            head = f"[{p.character_id}@{p.stage_id}] " if p.character_id else f"[{p.stage_id}] "
            speech = (f"帧{p.speech_frames[0]}-{p.speech_frames[-1]}"
                      if len(p.speech_frames) >= 2 else "")
            out.append(head + " / ".join(self._lines([
                ("触发", p.trigger), ("表情", p.expression), ("微表情", p.micro_expression),
                ("视线", p.gaze), ("动作", p.gesture), ("台词", p.line), ("口型", p.lip_sync),
                ("台词工艺", p.dialogue_style), ("说话帧", speech),
                ("句尾气口", p.breath_after),
                ("入镜状态", p.entry_state), ("出镜状态", p.exit_state),
            ])))
        c = v.emotion_curve
        out.append(f"情绪曲线：{c.curve_id} [{c.start_frame},{c.end_frame}] {len(c.points)}点")
        return out

    def _M09(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.transitions
        if v is None:
            return []
        out: list[str] = []
        for c in v.changes:
            out.append(f"[{c.change_id}] 阶段={c.stage_id} | 触发={c.trigger} | 载体={c.carrier}"
                       f" | 方向={c.direction} | 完成方式={c.completion}"
                       f" | 锚帧={','.join(str(x) for x in c.anchor_frames)}")
        out.append(f"段间重叠帧：{v.overlap_frames}")
        return out

    def _M10(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.audio
        if v is None:
            return []
        c = v.music_curve
        out = [f"音乐曲线：{c.curve_id} [{c.start_frame},{c.end_frame}] {len(c.points)}点"]
        out.append(f"节拍同步：{v.beat_sync}")
        if v.ambient_bed:
            out.append(f"环境底噪：{v.ambient_bed}（跨段连续={'是' if v.ambient_continuous else '否'}）")
        if v.loudness_target:
            out.append(f"响度目标：{v.loudness_target}")
        for cue in v.dialogue_cues:
            if cue.get("silent"):
                out.append(f"[对白] 阶段={cue.get('stage_id','')} 角色={cue.get('character_id','')} "
                           f"工艺={cue.get('dialogue_id','')} 无台词（沉默承载）")
                continue
            out.append(f"[对白] 阶段={cue.get('stage_id','')} 角色={cue.get('character_id','')} "
                       f"帧={cue.get('start_frame','')}-{cue.get('end_frame','')} "
                       f"工艺={cue.get('dialogue_id','')} {cue.get('style','')}")
        for cue in v.sfx_cues:
            out.append(f"[sfx] 帧={cue.get('frame','')} {cue.get('cue','')}")
        return out

    def _M11(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.negatives
        out: list[str] = []
        if s.params and s.params.global_negative:
            out.append(f"全局负面：{s.params.global_negative}")
        if v is not None:
            for p in v.pairs:
                out.append(f"[{p.risk_id}] 风险={p.risk} | 正向动作={p.positive} | 负面词={p.negative}")
        return out

    def _M12(self, s: ProductionSpec, lang: str) -> list[str]:
        v = s.acceptance
        if v is None:
            return []
        return self._lines([("程序验收项", ",".join(v.program_checks)),
                            ("视觉验收项", ",".join(v.visual_checks)),
                            ("证据帧", ",".join(v.evidence_frames)),
                            ("四态结论", v.verdict)])

    def compile(self, spec: ProductionSpec) -> SpecCompileResult:
        lang = self.dialect.get("language", "zh")
        sections: dict[str, str] = self.dialect.get("sections", {})
        renderers = {
            f"M{i:02d}": getattr(self, f"_M{i:02d}") for i in range(1, 13)
        }
        blocks: list[str] = []
        warnings: list[str] = []
        # 全局先行、时间轴主干、事件后置的顺序由注册表 render_order 决定
        for d in REGISTRY.definitions():
            if d.key not in sections:
                continue
            fn = renderers.get(d.key)
            if fn is None:
                # 扩展模块：从 spec.modules 读取 dict，按键排序保证确定性
                extra = spec.modules.get(d.key)
                lines = (f"{k}: {extra[k]}" for k in sorted(extra)) if isinstance(extra, dict) else []
            else:
                lines = fn(spec, lang)
            body = "\n".join(lines)
            if not body.strip():
                warnings.append(f"{d.key} {d.title} 为空，门禁将判模块缺失或空内容")
            blocks.append(f"{sections[d.key]}\n{body}")
        prompt = "\n\n".join(blocks).rstrip() + "\n"
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        max_len = self.dialect.get("max_length")
        status = Verdict.PASS
        if max_len and len(prompt) > max_len:
            warnings.append(f"提示词长度 {len(prompt)} 超过方言上限 {max_len}")
            status = Verdict.FAIL
        return SpecCompileResult(
            prompt=prompt, digest=digest, dialect=self.dialect_id,
            spec_version=spec.spec_version, craft_version=spec.craft_version,
            dialect_version=str(self.dialect.get("version", "1.0")),
            warnings=warnings, status=status,
        )


def compile_spec(spec: ProductionSpec, dialect_id: str = "generic-zh") -> SpecCompileResult:
    return SpecCompiler(dialect_id).compile(spec)
