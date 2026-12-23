"""规格回归案例集：逐案四态报告 + 编译可复现性 + 门禁 + 实时 lint。

依据：蓝图 §七 P2「回归案例逐案出四态报告」；用户诊断「无自适应能力」的基线。
纪律：
  - 默认只做确定性规格层回归（无需外部 LLM，可程序判定）；
  - 同一 brief 编译 3 次必须逐字符一致；
  - 判定遵循四态：FAIL 优先于 UNKNOWN 优先于 RISK 优先于 PASS；
  - 案例来源如实标注，不冒充用户原始案例。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from compile.spec_compiler import compile_spec
from core.truth_state import Project, Verdict
from lab.structure_check import check_reference_structure
from spec.orchestrator import SpecOrchestrator
from verify.lint import lint_spec

CASES_PATH = Path(__file__).resolve().parent / "golden_cases" / "cases.json"


def load_cases(path: Path | None = None) -> dict[str, Any]:
    return json.loads((path or CASES_PATH).read_text(encoding="utf-8"))


def run_regression(*, dialect: str = "generic-zh",
                   cases_path: Path | None = None) -> dict[str, Any]:
    data = load_cases(cases_path)
    results: list[dict[str, Any]] = []
    for c in data["cases"]:
        project = Project(id=c["id"], title=c["name"],
                          brief={"duration": c["duration"], "fps": c["fps"]})
        spec = SpecOrchestrator().build_baseline_spec(project, c["brief"])
        compiled = [compile_spec(spec, dialect) for _ in range(3)]
        digests = {r.digest for r in compiled}
        lint = lint_spec(spec, project=project, dialect=dialect)
        structural = check_reference_structure(compiled[0].prompt, dialect=dialect)
        frames_ok = spec.params.frames == c["expect"]["frames"]
        status = Verdict.PASS
        if len(digests) != 1 or not frames_ok or lint["status"] in ("FAIL", "UNKNOWN"):
            status = Verdict.FAIL
        elif structural["status"] == "UNKNOWN" or lint["status"] == "RISK":
            status = Verdict.UNKNOWN
        results.append({
            "id": c["id"], "name": c["name"], "status": status.value,
            "frames": spec.params.frames, "frames_expected": c["expect"]["frames"],
            "reproducible_3x": len(digests) == 1, "digest": compiled[0].digest[:16],
            "lint": lint["status"], "lint_issues": lint["issues"],
            "structure_check": structural["status"],
            "structure_coverage": structural["module_coverage"]["rate"],
            "prompt_length": len(compiled[0].prompt),
        })
    counts = {s.value: sum(1 for r in results if r["status"] == s.value) for s in Verdict}
    return {
        "status": (Verdict.FAIL.value if counts["FAIL"] else
                   Verdict.UNKNOWN.value if counts["UNKNOWN"] else
                   Verdict.RISK.value if counts["RISK"] else Verdict.PASS.value),
        "counts": counts, "cases": results,
        "source": data["source"],
        "honest": "规格层确定性回归；不含真实媒体生成与 L3 画面判定",
    }
