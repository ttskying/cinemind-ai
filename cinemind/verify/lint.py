"""实时结构体检（lint.ts 等价物）：编辑过程中即时运行，前移 L1 校验。

依据：用户诊断第 7 条「L1 校验保留，并前移到编辑过程中实时运行（lint.ts）」。
纪律：
  - 纯确定性、零 LLM、毫秒级；每次提交或规格编辑均可调用；
  - 复用 Spec Gate 同一套规则（单一事实源），不另造第二套判定；
  - 输出逐项问题定位（模块/字段/建议），供前端实时高亮；
  - 草稿不完整时返回 FAIL/UNKNOWN 而非抛异常，不伪造 PASS。
"""

from __future__ import annotations

import time
from typing import Any

from compile.spec_compiler import compile_spec, load_dialect
from core.truth_state import Project, Verdict
from spec.registry import missing_required_fields
from spec.schema import ProductionSpec
from verify.spec_auditor import audit_spec

# 常见缺陷 → 修复建议（实时提示用）
FIX_HINTS: dict[str, str] = {
    "module_completeness": "补全缺失的 12 模块后再编译",
    "field_completeness": "景别/角度/焦段/运镜/构图/光位/色温/微表情/出入镜状态均为必填，不能留空",
    "abstract_word_detection": "把「电影感/精美/逼真」等抽象词展开为具体光位、色温、构图、运动与材质工艺项",
    "frame_equation": "总帧数由程序按 duration × fps 计算，时间轴末帧须等于 frames-1",
    "timeline_contiguous": "相邻阶段必须满足 stage[i].end_frame + 1 == stage[i+1].start_frame",
    "change_quadruple": "每条变化补齐 trigger / carrier / direction / completion",
    "completion_allowed": "完成方式只能取受控枚举，禁止 morph/melt/融化/渐变",
    "risk_double_write": "每条物理风险先写正向动作，再写负面词，二者成对",
    "curve_binding": "情绪/色温/音乐三条曲线共享同一 curve_id 与 frame_range",
    "identity_lock": "每个角色须有身份锁定语，并与 locked FACT 一致",
    "craft_conflicts": "从 craft_ids 中剔除互相冲突的工艺项",
    "prompt_length": "缩短或切换方言，遵守目标模型提示词长度上限",
    "params_capable": "改用模型档案已确认支持的能力，或提供能力档案后重判",
}


def lint_spec(spec: ProductionSpec, *, project: Project | None = None,
              dialect: str = "generic-zh",
              profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """对规格做实时体检；不修改项目状态，不触发 LLM。"""
    t0 = time.perf_counter()
    try:
        cfg = load_dialect(dialect)
        compiled = compile_spec(spec, dialect)
        prompt_length = len(compiled.prompt)
    except Exception as exc:
        return {
            "status": Verdict.UNKNOWN.value,
            "checks": [], "issues": [{"check": "dialect_load", "status": "UNKNOWN",
                                      "detail": f"方言加载失败：{exc}"}],
            "counts": {"PASS": 0, "FAIL": 0, "RISK": 0, "UNKNOWN": 1},
            "missing_fields": missing_required_fields(spec),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    report = audit_spec(spec, project=project, dialect=cfg, profile=profile,
                        prompt_length=prompt_length)
    issues = []
    for c in report.checks:
        if c.status is Verdict.PASS:
            continue
        issues.append({
            "check": c.check, "status": c.status.value,
            "module": c.module, "detail": c.detail, "evidence": c.evidence,
            "hint": FIX_HINTS.get(c.check, "按生产规格书骨架修正该字段"),
        })
    return {
        "status": report.status.value,
        "checks": [c.to_dict() for c in report.checks],
        "issues": issues,
        "counts": report.counts,
        "missing_fields": missing_required_fields(spec),
        "digest": compiled.digest,
        "prompt_length": prompt_length,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        "honest": "实时结构体检仅覆盖确定性规格规则，不替代 L3 媒体验证",
    }


def lint_draft(draft: dict[str, Any] | ProductionSpec, *, project: Project | None = None,
               dialect: str = "generic-zh") -> dict[str, Any]:
    """编辑中的草稿体检：接受部分字段字典，缺失模块不抛异常而给出可判定结论。"""
    if isinstance(draft, ProductionSpec):
        return lint_spec(draft, project=project, dialect=dialect)
    try:
        spec = ProductionSpec.model_validate(draft)
    except Exception as exc:
        return {"status": Verdict.FAIL.value, "checks": [],
                "issues": [{"check": "schema_parse", "status": "FAIL",
                            "module": "M01-M12", "detail": str(exc),
                            "hint": "按 ProductionSpec v1 结构修正字段类型"}],
                "counts": {"PASS": 0, "FAIL": 1, "RISK": 0, "UNKNOWN": 0},
                "missing_fields": [], "elapsed_ms": 0.0}
    return lint_spec(spec, project=project, dialect=dialect)
