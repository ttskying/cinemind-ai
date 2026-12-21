"""L2 独立语义审查：新上下文、对抗式找错、证据化结论。

依据：收敛版 §8.3 独立审查提示词、设计哲学第7条「AI 不能作为自己的验收人」。
纪律：
  - 审查者不知道方案的作者解释，任务是找错不是赞美；
  - 每个问题必须给出：原文依据/问题位置/错误原因/最小修改建议；
  - 无证据的问题标 RISK，禁止编造缺陷；没问题的维度明确说"未发现"；
  - 独立于 L1：只处理语义/逻辑/表达/可生成性，不重复程序能判定的检查。

追溯：R032 L2 独立上下文 / R033 证据化找错 / R034 不自我验收。
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from core.truth_state import Project, Verdict
from core.validate import Candidate
from provider import ModelProvider


REVIEWER_PROMPT = """你是独立审查者。你与方案的作者没有任何关系。
你的任务是找出这个方案的错误，而不是评价它的优点。

以下是：用户原始需求 / 已确认事实 / 候选方案 / 本次验收条件。

请逐一检查并回答：
1. 用户的哪一项明确要求未被满足？引用原文。
2. 哪条描述没有事实依据？（把推断/创作伪装成事实）
3. 哪些新增内容未经授权且与已有事实冲突？
4. 哪些要求彼此矛盾？
5. 哪个事件缺少必要前提？哪个状态变化没有原因？
6. 哪个动作在指定时间内无法合理完成？
7. 哪个要求超出目标模型能力？
8. 哪些结论无法验证？

每个问题必须给出：原文依据 / 问题位置 / 错误原因 / 最小修改建议。
没有证据的问题标 RISK，禁止编造缺陷。
确实没有问题的维度，明确说"未发现"。

只输出 JSON：
{"issues":[{"dim":维度序号,"severity":"FAIL|RISK","basis":原文依据,
"location":问题位置,"reason":错误原因,"repair":最小修改建议}],
"unverified":["无法验证的结论"],"summary":"一句话总结"}"""


class ReviewIssue(BaseModel):
    dim: int
    severity: Verdict
    basis: str
    location: str
    reason: str
    repair: str


class ReviewReport(BaseModel):
    project_id: str
    issues: list[ReviewIssue] = Field(default_factory=list)
    unverified: list[str] = Field(default_factory=list)
    summary: str = ""
    model: str = ""
    status: Verdict = Verdict.PASS

    def finalize(self) -> "ReviewReport":
        self.status = Verdict.FAIL if any(
            i.severity is Verdict.FAIL for i in self.issues
        ) else (Verdict.RISK if self.issues or self.unverified else Verdict.PASS)
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "issues": [i.model_dump(mode="json") for i in self.issues],
            "unverified": self.unverified,
            "summary": self.summary,
            "status": self.status.value,
            "model": self.model,
        }


class IndependentReviewer:
    """独立审查器：使用全新上下文，不接收作者解释。"""

    def __init__(self, provider: ModelProvider):
        self.provider = provider

    def review(self, project: Project, candidate: Candidate,
               user_request: str) -> ReviewReport:
        facts_text = "\n".join(
            f"- {f.subject} = {f.value!r} ({f.type.value}, 来源 {f.source}"
            f"{', LOCKED' if f.locked else ''})"
            for f in project.facts
        )
        hard_text = "\n".join(
            f"- {c.target}: {c.rule} [{c.type}]" for c in project.hard_constraints()
        ) or "（无硬约束）"
        cand_text = candidate.text or json.dumps(candidate.model_dump(mode="json"),
                                                  ensure_ascii=False)
        payload = (
            f"=== 用户原始需求 ===\n{user_request}\n\n"
            f"=== 已确认事实 ===\n{facts_text}\n\n"
            f"=== 硬约束 ===\n{hard_text}\n\n"
            f"=== 候选方案 ===\n{cand_text}\n\n"
            f"=== 本次验收条件 ===\n逐条覆盖用户需求、无无据推断、事件有因果、"
            f"动作在时长内可执行、不超模型能力。"
        )
        resp = self.provider.generate(
            [{"role": "user", "content": payload}],
            system=REVIEWER_PROMPT,
            json_mode=True,
            max_tokens=800,
        )
        data = resp.structured or {}
        issues = []
        for raw in data.get("issues", []):
            try:
                sev = Verdict(str(raw.get("severity", "RISK")).upper())
            except ValueError:
                sev = Verdict.RISK
            issues.append(ReviewIssue(
                dim=int(raw.get("dim", 0)), severity=sev,
                basis=str(raw.get("basis", "")), location=str(raw.get("location", "")),
                reason=str(raw.get("reason", "")), repair=str(raw.get("repair", "")),
            ))
        return ReviewReport(
            project_id=project.id, issues=issues,
            unverified=[str(x) for x in data.get("unverified", [])],
            summary=str(data.get("summary", "")),
            model=resp.model_id,
        ).finalize()
