"""模块注册表：支持第 13+ 模块可插拔，且新增模块必须自带门禁与渲染约定。

依据：蓝图 §三「可增删减改」第 2/4 条。
纪律：新模块缺 required_checks 或 render_order → 注册直接 FAIL，不允许静默生效。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spec.schema import MODULE_FIELDS, ProductionSpec


@dataclass(frozen=True)
class ModuleDefinition:
    key: str                       # M01 / M13 ...
    title: str
    field: str | None              # ProductionSpec 上的字段；扩展模块为 None
    schema: Any = None
    render_order: int = 0
    required_checks: tuple[str, ...] = ()
    craft_domain: str = ""         # 绑定的工艺库子域


_BASE: list[ModuleDefinition] = [
    ModuleDefinition("M01", "生成参数", "params", None, 10,
                     ("frame_equation", "params_capable", "prompt_length"), ""),
    ModuleDefinition("M02", "风格与世界锁定", "style", None, 20,
                     ("style_lock",), "color"),
    ModuleDefinition("M03", "人物与身份锁定", "characters", None, 30,
                     ("identity_lock",), ""),
    ModuleDefinition("M04", "美术与画面", "art", None, 40,
                     (), "material"),
    ModuleDefinition("M05", "摄影规格与构图", "camera", None, 50,
                     ("field_completeness", "abstract_word_detection"), "camera,composition"),
    ModuleDefinition("M06", "灯光规格", "lighting", None, 60,
                     ("curve_binding", "field_completeness"), "lighting"),
    ModuleDefinition("M07", "时间轴主干", "timeline", None, 70,
                     ("timeline_contiguous", "frame_equation", "stage_duration"), ""),
    ModuleDefinition("M08", "表演与微表情台词", "performance", None, 80,
                     ("curve_binding", "field_completeness", "dialogue_binding"),
                     "performance,micro_expression,dialogue"),
    ModuleDefinition("M09", "变化与转场", "transitions", None, 90,
                     ("change_quadruple", "completion_allowed"), "transitions"),
    ModuleDefinition("M10", "声音与音乐", "audio", None, 100,
                     ("curve_binding", "ambient_continuity"), "audio"),
    ModuleDefinition("M11", "负面约束双写", "negatives", None, 110,
                     ("risk_double_write",), "negatives"),
    ModuleDefinition("M12", "验收与证据", "acceptance", None, 120,
                     (), ""),
]


class ModuleRegistry:
    """12 固定模块 + 扩展模块注册表。"""

    def __init__(self) -> None:
        self._defs: dict[str, ModuleDefinition] = {d.key: d for d in _BASE}

    def definitions(self) -> list[ModuleDefinition]:
        return sorted(self._defs.values(), key=lambda d: d.render_order)

    def required_modules(self) -> list[str]:
        return list(MODULE_FIELDS.keys())

    def get(self, key: str) -> ModuleDefinition | None:
        return self._defs.get(key)

    def register(self, definition: ModuleDefinition) -> dict[str, Any]:
        """注册扩展模块；门禁约定缺失必须显式失败。"""
        if definition.key in self._defs:
            return {"ok": False, "error": f"模块已存在：{definition.key}"}
        if not definition.required_checks:
            return {"ok": False, "error": f"{definition.key} 缺 required_checks，禁止静默生效"}
        if definition.render_order <= 0:
            return {"ok": False, "error": f"{definition.key} 缺 render_order，禁止静默生效"}
        self._defs[definition.key] = definition
        return {"ok": True, "key": definition.key}

    def unregister(self, key: str) -> dict[str, Any]:
        if key in MODULE_FIELDS:
            return {"ok": False, "error": "固定 12 模块不可摘除，可停用渲染顺序"}
        if key not in self._defs:
            return {"ok": False, "error": f"模块不存在：{key}"}
        del self._defs[key]
        return {"ok": True, "key": key}

    def required_checks(self) -> list[str]:
        out: list[str] = []
        for d in self.definitions():
            for c in d.required_checks:
                if c not in out:
                    out.append(c)
        return out

    def module_presence(self, spec: ProductionSpec) -> dict[str, bool]:
        """逐模块存在性；扩展模块查 spec.modules 字典。"""
        present: dict[str, bool] = {}
        for key, field_name in MODULE_FIELDS.items():
            present[key] = getattr(spec, field_name) is not None
        for d in self.definitions():
            if d.field is None:
                present[d.key] = d.key in spec.modules and spec.modules[d.key] is not None
        return present


# 字段级必填约束（用户诊断："景别/角度/焦段/运镜/构图/光/色温/微表情/出入镜状态都是必填结构"）
# 每一项 = (模块, 规格字段路径, 中文名)。缺失即 Spec Gate FAIL，不允许留给 LLM 自由发挥。
REQUIRED_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("M03", "characters[].behavior_baseline", "角色行为基线"),
    ("M03", "characters[].speech_rhythm", "角色说话节奏"),
    ("M05", "camera.shot_size", "景别"),
    ("M05", "camera.angle", "角度"),
    ("M05", "camera.focal", "焦段"),
    ("M05", "camera.movement", "运镜"),
    ("M05", "camera.composition_rule", "构图"),
    ("M06", "lighting.source", "光源"),
    ("M06", "lighting.direction", "光位"),
    ("M06", "lighting.color_temp_curve.points", "色温曲线采样点"),
    ("M07", "timeline.stages[].shot_function", "叙事功能"),
    ("M07", "timeline.stages[].shot_cue", "逐阶段分镜调度"),
    ("M07", "timeline.stages[].duration_reason", "阶段时长决策理由"),
    ("M08", "performance[].character_id", "表演角色绑定"),
    ("M08", "performance[].micro_expression", "微表情"),
    ("M08", "performance[].dialogue_style", "台词工艺"),
    ("M08", "performance[].entry_state", "入镜状态"),
    ("M08", "performance[].exit_state", "出镜状态"),
    ("M10", "audio.ambient_bed", "环境底噪连续性"),
)


def missing_required_fields(spec: ProductionSpec) -> list[str]:
    """逐项检查字段级必填结构；返回「模块.字段(中文名)」列表。"""
    missing: list[str] = []
    for module, path, label in REQUIRED_FIELDS:
        if path.startswith(("performance[]", "characters[]", "timeline.stages[]")):
            collection = path.split("[")[0]
            attr = path.split(".")[-1]
            if collection == "performance":
                rows = spec.performance.performances if spec.performance else []
            elif collection == "characters":
                rows = spec.characters.characters if spec.characters else []
            else:
                rows = spec.timeline.stages if spec.timeline else []
            if not rows or any(not str(getattr(r, attr, "")).strip() for r in rows):
                missing.append(f"{module}.{path}({label})")
            continue
        obj: Any = spec
        ok = True
        for part in path.split("."):
            obj = getattr(obj, part, None)
            if obj is None:
                ok = False
                break
        if not ok or (isinstance(obj, (str, list, dict, tuple)) and len(obj) == 0):
            missing.append(f"{module}.{path}({label})")
    return missing


REGISTRY = ModuleRegistry()
