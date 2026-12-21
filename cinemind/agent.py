"""Agent 运行循环：工具调用循环 + 上下文组装 + L1 校验 + 四态交付。

依据：收敛版 §13.3 主循环、§5.2 上下文组装、§8 三层校验、§8.5 四态。
纪律：
  - max_steps=20 防无限循环；
  - AI 输出是候选，未经 L1 校验不交付；
  - 复杂任务由 L2 独立审查（M2 接入），本阶段预留钩子；
  - 无实际媒体不得宣称成片通过（诚实声明）。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Callable

from config import load_tool_policy
from core.truth_state import Project, Verdict
from core.validate import Candidate, ValidationReport, validate
from provider import ModelProvider, ModelResponse
from tools.registry import ToolRegistry


CONSTITUTION_PATH = __import__("pathlib").Path(__file__).resolve().parent / "constitution.md"


def load_constitution() -> str:
    """加载导演宪法（核心资产）；缺失时明确报错，不静默降级。"""
    if not CONSTITUTION_PATH.exists():
        raise FileNotFoundError(f"导演宪法缺失：{CONSTITUTION_PATH}")
    return CONSTITUTION_PATH.read_text(encoding="utf-8")


def assemble_context(
    project: Project,
    user_input: str,
    *,
    task_type: str = "create",
    constitution: str = "",
) -> list[dict[str, Any]]:
    """§5.2 上下文组装：宪法常驻 + 锁定事实 + 硬约束 + 当前状态 + 用户输入。"""
    blocks: list[str] = []
    if constitution:
        blocks.append("=== 导演宪法（最高行为准则）===\n" + constitution)
    blocks.append("=== 项目事实（FACT/locked 不可改；OBSERVED/INFERRED/CREATED 分类对待）===")
    for f in project.facts:
        lock = " [LOCKED]" if f.locked else ""
        blocks.append(f"- {f.subject} = {f.value!r} ({f.type.value}{lock}, 来源:{f.source})")
    hard = project.hard_constraints()
    if hard:
        blocks.append("=== 硬约束（不可违反）===")
        for c in hard:
            blocks.append(f"- {c.target}: {c.rule} [{c.type}]")
    if task_type in ("continue", "modify", "extend") and project.state:
        blocks.append("=== 当前世界状态 ===")
        blocks.append(json.dumps(project.state.model_dump(mode="json"), ensure_ascii=False))
    if task_type in ("story", "shot_design") and project.events:
        blocks.append("=== 近期事件链 ===")
        for e in project.events[-10:]:
            blocks.append(f"- {e.id} [{e.time.start}-{e.time.end}] {e.actor} {e.action}")
    blocks.append("=== 用户本轮请求 ===")
    blocks.append(user_input)
    return [{"role": "user", "content": "\n".join(blocks)}]


@dataclass
class Delivery:
    """四态交付结果。"""

    status: Verdict
    text: str
    validation: dict[str, Any] | None = None
    steps: int = 0
    tool_calls_made: list[str] = field(default_factory=list)
    honest_note: str = ""
    report: dict[str, Any] | None = None       # M2：四态交付报告（§15.1）
    l2_review: dict[str, Any] | None = None    # M2：独立审查结果

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "text": self.text,
            "validation": self.validation,
            "steps": self.steps,
            "tool_calls": self.tool_calls_made,
            "honest_note": self.honest_note,
            "report": self.report,
            "l2_review": self.l2_review,
        }


class Agent:
    """单智能体运行器。所有专业创作由 LLM 自主完成，程序只做保护与验证。"""

    def __init__(self, provider: ModelProvider, project: Project,
                 *, l2_reviewer: Callable | None = None, enable_l2: bool = True,
                 progress: Any | None = None):
        self.provider = provider
        self.project = project
        self.progress = progress  # 可选进度追踪器（progress.Progress）
        self.registry = ToolRegistry(project)
        self.policy = load_tool_policy()
        self.max_steps = int(self.policy.get("max_steps_per_task", 20))
        self.llm_budget = int(self.policy.get("llm_call_budget_per_task", 40))
        self.enable_l2 = enable_l2
        # M2：默认注入独立审查器（新上下文，不与作者共享解释）
        if l2_reviewer is None and enable_l2:
            from verify.l2_review import IndependentReviewer
            l2_reviewer = IndependentReviewer(provider).review
        self.l2_reviewer = l2_reviewer
        self.constitution = load_constitution()

    def _progress_update(self, stage: str, **kwargs: Any) -> None:
        if self.progress is not None:
            self.progress.update(stage, **kwargs)

    async def run(
        self,
        user_input: str,
        *,
        task_type: str = "create",
        candidate: Candidate | None = None,
        profile: dict | None = None,
    ) -> Delivery:
        self._progress_update("context")
        messages = assemble_context(
            self.project, user_input, task_type=task_type, constitution=self.constitution
        )
        tools = self.registry.openai_tools()
        steps = 0
        llm_calls = 0
        made: list[str] = []

        while steps < self.max_steps and llm_calls < self.llm_budget:
            self._progress_update("llm", steps=steps, llm_calls=llm_calls + 1,
                                  detail=f"第 {llm_calls + 1} 次调用目标模型生成方案")
            # 限速等待（time.sleep）与主模型调用都是阻塞 I/O，
            # 必须移出事件循环，否则 uvicorn 单线程被占满，
            # /api/health 等所有并发请求都会假死（见 validation 记录）。
            resp: ModelResponse = await asyncio.to_thread(
                self.provider.generate,
                messages, system=self.constitution, tools=tools,
            )
            llm_calls += 1
            steps += 1

            if resp.has_tool_calls:
                for call in resp.tool_calls:
                    made.append(call["name"] or "")
                    try:
                        args = json.loads(call["arguments"]) if call["arguments"] else {}
                    except json.JSONDecodeError:
                        args = {}
                    result = self.registry.execute(call["name"], args)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(result, ensure_ascii=False),
                    })
                continue

            # 候选方案完成 -> L1 校验
            self._progress_update("l1", steps=steps, llm_calls=llm_calls,
                                  detail="程序校验时间 / 数量 / 引用 / 锁定字段")
            cand = candidate or Candidate(id="agent_candidate")
            if candidate is None:
                # 无结构化候选时，从文本解析出 facts（若模型输出 JSON）
                if resp.structured:
                    try:
                        cand = Candidate.model_validate(resp.structured)
                    except Exception:
                        cand = Candidate(id="agent_candidate", text=resp.text)  # type: ignore[attr-defined]
            report: ValidationReport = validate(self.project, cand, profile=profile)

            if report.has_fail:
                # 带具体错误回炉（§13.3）
                messages.append({
                    "role": "user",
                    "content": "L1 校验发现硬性错误，请局部修正后重发（不要改其他内容）：\n"
                    + json.dumps([f.model_dump(mode="json") for f in report.failures],
                                 ensure_ascii=False),
                })
                continue

            # L2 独立审查（新上下文、对抗式找错；不通过则回炉修正）
            l2_result = None
            if self.l2_reviewer is not None:
                self._progress_update("l2", detail="独立审查器在新上下文中对抗式找错")
                # L2 独立审查同样是阻塞 LLM 调用，移出事件循环。
                l2_result = await asyncio.to_thread(
                    self.l2_reviewer, self.project, cand, user_input
                )
                l2_dict = l2_result.to_dict() if hasattr(l2_result, "to_dict") else l2_result
                l2_status = getattr(l2_result, "status", Verdict.PASS)
                if l2_status is Verdict.FAIL and llm_calls < self.llm_budget:
                    messages.append({
                        "role": "user",
                        "content": "独立审查发现语义问题，请最小范围修正后重发：\n"
                        + json.dumps(l2_dict.get("issues", []), ensure_ascii=False),
                    })
                    continue
            else:
                l2_dict = None

            # 生成四态交付报告（§15.1）
            self._progress_update("delivery", detail="汇总四态校验结论与诚实声明")
            from verify.report import DeliveryReport
            delivery = DeliveryReport(
                project_id=self.project.id, version="M2",
                honest_note="方案级校验；实际媒体效果需 L3 验证确认。",
            )
            for c in report.checks:
                delivery.add(c.check, c.status, c.detail, "L1")
            if l2_dict and l2_dict.get("issues"):
                for issue in l2_dict["issues"]:
                    delivery.add(f"L2-{issue.get('dim')}", Verdict(issue.get("severity", "RISK")),
                                 issue.get("reason", ""), "L2")

            final_status = report.status
            if l2_dict and l2_dict.get("status") == Verdict.FAIL.value:
                final_status = Verdict.FAIL

            return Delivery(
                status=final_status,
                text=resp.text,
                validation=report.model_dump(mode="json"),
                steps=steps,
                tool_calls_made=made,
                l2_review=l2_dict,
                report=delivery.to_dict(),
                honest_note=(
                    "本报告为方案级校验通过；无实际生成媒体，"
                    "不得宣称成片效果/无卡顿已验证（L3 未执行）。"
                ),
            )

        # 达到上限：保存进度，诚实返回（§13.3）
        return Delivery(
            status=Verdict.UNKNOWN,
            text="达到执行上限，当前进度已保存，尚未产出可交付候选方案。",
            steps=steps,
            tool_calls_made=made,
            honest_note="执行上限截断：结果为 UNKNOWN，不可宣称完成。",
        )


def run_agent(project: Project, user_input: str, *, task_type: str = "create") -> Delivery:
    """同步便捷入口。"""
    import asyncio
    provider = ModelProvider()
    agent = Agent(provider, project)
    return asyncio.run(agent.run(user_input, task_type=task_type))
