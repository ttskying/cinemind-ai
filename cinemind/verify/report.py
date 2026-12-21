"""四态验收报告：汇总 L1/L2/L3，废除百分制。

依据：收敛版 §8.5、§15.1 交付报告模板、执行规范 §3.2。
纪律：PASS 有证据/FAIL 阻断/RISK 标注/UNKNOWN 不得宣称已实现。
四种状态不得合并成一个平均分（设计哲学）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from core.truth_state import Project, Verdict


class CheckLine(BaseModel):
    requirement: str
    status: Verdict
    evidence: str = ""
    source: str = ""             # L1 / L2 / L3


class DeliveryReport(BaseModel):
    project_id: str
    version: str = "M1"
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    checks: list[CheckLine] = Field(default_factory=list)
    changed: list[str] = Field(default_factory=list)
    unchanged_verified: list[str] = Field(default_factory=list)
    honest_note: str = ""

    def add(self, requirement: str, status: Verdict, evidence: str = "", source: str = "") -> None:
        self.checks.append(CheckLine(requirement=requirement, status=status,
                                     evidence=evidence, source=source))

    @property
    def has_fail(self) -> bool:
        return any(c.status is Verdict.FAIL for c in self.checks)

    @property
    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in Verdict}
        for c in self.checks:
            out[c.status.value] += 1
        return out

    @property
    def deliverable(self) -> bool:
        """交付红线：任一 FAIL 不可交付；UNKNOWN 需明确标注。"""
        return not self.has_fail

    def render(self) -> str:
        c = self.counts
        lines = [
            f"# 交付报告｜项目 {self.project_id}｜{self.generated_at[:10]}",
            "",
            "## 需求覆盖",
        ]
        for line in self.checks:
            mark = {Verdict.PASS: "✔", Verdict.FAIL: "✘",
                    Verdict.RISK: "⚠", Verdict.UNKNOWN: "？"}[line.status]
            lines.append(f"{mark} {line.requirement} —— {line.status.value}"
                         f"（{line.source}）{(' | ' + line.evidence) if line.evidence else ''}")
        lines += [
            "",
            "## 校验结论",
            f"[PASS] {c['PASS']} 项 / [FAIL] {c['FAIL']} 项 / "
            f"[RISK] {c['RISK']} 项 / [UNKNOWN] {c['UNKNOWN']} 项",
            "",
            "## 本次修改范围",
            "changed: " + (", ".join(self.changed) or "无"),
            "unchanged_verified: " + (", ".join(self.unchanged_verified) or "无"),
            "",
            "## 诚实声明",
            self.honest_note or "本报告为方案级校验；实际媒体效果需相应 L3 验证确认。",
            "",
            f"**交付权限**：{'可交付（附 RISK/UNKNOWN 标注）' if self.deliverable else '阻断（存在 FAIL）'}",
        ]
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id, "version": self.version,
            "generated_at": self.generated_at,
            "checks": [c.model_dump(mode="json") for c in self.checks],
            "counts": self.counts, "changed": self.changed,
            "unchanged_verified": self.unchanged_verified,
            "honest_note": self.honest_note, "deliverable": self.deliverable,
        }
