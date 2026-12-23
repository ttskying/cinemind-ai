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


def _sanitize_structured(payload: Any) -> Any:
    """模型输出是不可信数据：解析前做最小容错清洗。

    真实冒烟实测：模型常把 shots[].entities 填成描述文本而非计数整数，
    导致 Pydantic 校验失败回退文本候选、结构化分镜全部丢失。
    此处仅把非整数计数归一为 1（该实体出现一次），不改其他字段。
    """
    if not isinstance(payload, dict):
        return payload
    shots = payload.get("shots")
    if isinstance(shots, list):
        for shot in shots:
            if isinstance(shot, dict) and isinstance(shot.get("entities"), dict):
                shot["entities"] = {
                    k: (v if isinstance(v, int) and not isinstance(v, bool) else 1)
                    for k, v in shot["entities"].items()
                }
    return payload


def assemble_context(
    project: Project,
    user_input: str,
    *,
    task_type: str = "create",
    constitution: str = "",
    experiences: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """§5.2 上下文组装：宪法常驻 + 锁定事实 + 硬约束 + 当前状态 + 用户输入。

    审计 P1 修复：仅注入 validated 级经验（写入纪律），且明确不得覆盖 FACT/硬约束。
    """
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
    if experiences:
        blocks.append("=== 已验证经验（仅参考，不得覆盖上方 FACT 与硬约束）===")
        for exp in experiences:
            blocks.append(
                f"- [{exp.id}] {exp.title}：{exp.method}"
                + (f"（适用：{', '.join(exp.applicable)}；限制：{exp.limitation}）"
                   if exp.limitation else "")
            )
    blocks.append("=== 用户本轮请求 ===")
    blocks.append(user_input)
    return [{"role": "user", "content": "\n".join(blocks)}]


# 三种输出模式（M1.8）：同一事实底座，按受众与用途裁剪呈报方式。
# 解释见 CineMind-Audit/21-输出结构与三版本说明.md；此处为程序可执行约束。
OUTPUT_MODE_GUIDES: dict[str, str] = {
    "execution": (
        "【执行版｜面向生成模型与执行者】text 字段只写可直接执行的规格："
        "生成参数（时长/画幅/帧率）、人物与场景锁定、逐镜执行清单"
        "（时间码、画面、机位、光线、动作、音效、负面词）、硬约束清单。"
        "禁止创作阐释、主题抒情、备选方案与过程说明。"
    ),
    "director": (
        "【导演版｜面向导演与审片沟通】text 字段必须分节呈现："
        "①主题立意与情绪曲线；②人物状态/关系与表演指导；③镜头调度与光影色彩意图；"
        "④逐镜说明（画面 + 为什么这样拍）；⑤风险提示与备选方案。"
        "允许解释设计理由，但每条均须对应 facts 或 shots 中的具体项。"
    ),
    "concise": (
        "【精简版｜面向快速确认】text 字段控制在 400 字以内，仅包含："
        "①一段式梗概；②3–5 条核心硬约束；③不超过 5 个关键分镜节点；"
        "④未决风险（UNKNOWN 项）。禁止展开执行细节与导演阐释。"
    ),
}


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
    output_mode: str = "execution"             # M1.8：execution / director / concise
    spec: dict[str, Any] | None = None         # ADR-003：12 模块生成规格书
    compiled_prompt: str = ""                  # 确定性渲染产物（可直接投喂生成模型）
    compile: dict[str, Any] | None = None      # 编译结果（digest / 版本 / 方言）
    spec_audit: dict[str, Any] | None = None   # Spec Gate 规格门禁结论
    rules_injection: dict[str, Any] | None = None  # 范式库已验证规则注入记录
    brain_injection: dict[str, Any] | None = None  # 记忆与审美层注入记录
    flow_route: dict[str, Any] | None = None       # 1+N 分流路线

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
            "output_mode": self.output_mode,
            "spec": self.spec,
            "compiled_prompt": self.compiled_prompt,
            "compile": self.compile,
            "spec_audit": self.spec_audit,
            "rules_injection": self.rules_injection,
            "brain_injection": self.brain_injection,
            "flow_route": self.flow_route,
        }


class Agent:
    """单智能体运行器。所有专业创作由 LLM 自主完成，程序只做保护与验证。"""

    def __init__(self, provider: ModelProvider, project: Project,
                 *, l2_reviewer: Callable | None = None, enable_l2: bool = True,
                 progress: Any | None = None):
        self.provider = provider
        self.project = project
        self.progress = progress  # 可选进度追踪器（progress.Progress）
        # 审计 P1 修复：经验库持久化并接入 Agent 上下文与工具链
        from memory.experience import ExperienceStore
        self.experience_store = ExperienceStore()
        self.registry = ToolRegistry(project, experience_store=self.experience_store)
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
        output_mode: str = "execution",
        spec_enabled: bool = True,          # ADR-003：程序自动组装 12 模块规格
        dialect: str = "generic-zh",
        use_spec_llm: bool = False,         # 可选 LLM 语义填槽（默认关闭，兼容 1 RPM）
    ) -> Delivery:
        if output_mode not in OUTPUT_MODE_GUIDES:
            raise ValueError(f"未知输出模式：{output_mode}（可选：{', '.join(OUTPUT_MODE_GUIDES)}）")
        self._progress_update("context")
        # 审计 P1 修复：检索 validated 经验并注入上下文（不污染 FACT/硬约束）
        matched_experiences = self.experience_store.search(user_input)
        messages = assemble_context(
            self.project, user_input, task_type=task_type,
            constitution=self.constitution, experiences=matched_experiences,
        )
        # 范式库规则注入：仅注入已验证 Pattern 与已晋级工艺项，可追溯、幂等
        from lab.rule_injector import inject_into_messages
        rules_injection = inject_into_messages(messages)
        # 五层架构 L1：导演大脑（职责边界/审美判断/踩坑记忆）跨窗口注入，非 FACT
        from memory.brain import DirectorBrain
        from flow import FlowDispatcher
        brain = DirectorBrain()
        brain_block = brain.context_block(user_input)
        if brain_block:
            messages.append({"role": "user", "content": brain_block})
        brain_injection = {"status": "PASS" if brain_block else "UNKNOWN",
                           "chars": len(brain_block),
                           "validated": brain.to_dict()["validated"]}
        route = FlowDispatcher().route(user_input, self.project.brief)
        tools = self.registry.openai_tools()
        steps = 0
        llm_calls = 0
        made: list[str] = []

        # 审计 ISSUE-001 修复：json_object 只保证 JSON 合法、不约束 schema，
        # 必须显式告知模型候选 JSON 结构，否则模型可能输出任意 JSON，
        # 被 Pydantic 静默解析为空候选。
        messages.append({
            "role": "user",
            "content": (
                OUTPUT_MODE_GUIDES[output_mode] + "\n\n"
                "输出格式要求：最终方案必须以 JSON 对象返回，结构如下：\n"
                '{"id":"candidate","text":"方案说明（不要在此重复分镜明细）",'
                '"shots":[{"id":"s1","start":0,"end":3,"track":"main",'
                '"entities":{"主角":1},"refs":[]}],"events":[],'
                '"facts":[{"subject":"...","value":"...","type":"CREATED"}],'
                '"state_changes":[],"params":{}}\n'
                "强制要求：\n"
                "1. 每个分镜必须逐条填入 shots 数组（start/end 为秒，且相邻分镜时间连续不重叠）；\n"
                "2. shots[].entities 的值必须是整数（该实体在本镜头的出现数量，如 {\"主角\":1}），"
                "禁止填描述文本；实体描述写进 text；\n"
                "3. 事实写入 facts，不得写入 text 代替；\n"
                "4. 无法结构化的说明才放 text；\n"
                "5. 除最终 JSON 外不要输出其他内容。"
            ),
        })

        # ADR-003：程序确定性组装 12 模块生成规格书并渲染为提示词。
        # 版式、时间码、锁定语、负面词位置、帧数不由 LLM 决定，消除"每次都不一样"。
        spec = None
        compiled = None
        spec_notes: list[str] = []
        audit_result = None
        if spec_enabled:
            self._progress_update("context", detail="自动组装 12 模块生成规格书")
            from compile.spec_compiler import compile_spec, load_dialect
            from spec.orchestrator import SpecOrchestrator
            from verify.spec_auditor import audit_spec
            assembled = SpecOrchestrator(use_llm=use_spec_llm).fill(
                self.project, user_input, provider=self.provider if use_spec_llm else None)
            spec = assembled["spec"]
            spec_notes = assembled["notes"]
            compiled = compile_spec(spec, dialect)
            # Spec Gate：规格门禁未通过不得进入生成（蓝图 §六）
            dialect_cfg = load_dialect(dialect)
            audit_result = audit_spec(
                spec, project=self.project, dialect=dialect_cfg,
                profile=profile, prompt_length=len(compiled.prompt))
            spec_notes.append(f"Spec Gate：{audit_result.status.value} "
                              f"({audit_result.counts['PASS']} PASS / {audit_result.counts['FAIL']} FAIL)")
            messages.append({
                "role": "user",
                "content": (
                    "=== 生成规格书（程序确定性渲染，格式不可改）===\n"
                    + compiled.prompt
                    + "\n你的 text 必须与上述规格一致：不得改写时间码、帧数、锁定语、"
                      "模块顺序与负面词；只补充语义说明，不要复制规格全文。"
                ),
            })

        while steps < self.max_steps and llm_calls < self.llm_budget:
            self._progress_update("llm", steps=steps, llm_calls=llm_calls + 1,
                                  detail=f"第 {llm_calls + 1} 次调用目标模型生成方案")
            # 限速等待（time.sleep）与主模型调用都是阻塞 I/O，
            # 必须移出事件循环，否则 uvicorn 单线程被占满，
            # /api/health 等所有并发请求都会假死（见 validation 记录）。
            resp: ModelResponse = await asyncio.to_thread(
                self.provider.generate,
                messages, system=self.constitution, tools=tools,
                json_mode=True,  # 审计 ISSUE-001 修复：让 LLM 输出结构化候选
            )
            llm_calls += 1
            steps += 1

            # 审计 ISSUE-009 修复：finish_reason 非 stop 时不得当成功候选。
            if resp.finish_reason and resp.finish_reason not in ("stop", "tool_calls"):
                self._progress_update("delivery", detail=f"响应被截断（{resp.finish_reason}）")
                return Delivery(
                    status=Verdict.UNKNOWN,
                    text=resp.text,
                    steps=steps,
                    tool_calls_made=made,
                    honest_note=f"模型响应 finish_reason={resp.finish_reason}（可能截断或内容过滤），"
                                "结果不完整，标记 UNKNOWN，不得宣称完成。",
                    brain_injection=brain_injection,
                    flow_route=route.to_dict(),
                )

            if resp.has_tool_calls:
                for call in resp.tool_calls:
                    made.append(call["name"] or "")
                    try:
                        args = json.loads(call["arguments"]) if call["arguments"] else {}
                    except json.JSONDecodeError:
                        args = {}
                    try:
                        result = self.registry.execute(call["name"], args)
                    except Exception as exc:
                        # 审计 P1 修复：工具拒绝/越界不得让整次创作 502，
                        # 必须把真实失败结果回传模型，由其修正（禁止伪造成功）
                        result = {"ok": False, "error": str(exc)}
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
                # 结构化输出优先；否则自由文本必须进入候选（审计 ISSUE-001 修复）。
                if resp.structured:
                    try:
                        cand = Candidate.model_validate(_sanitize_structured(resp.structured))
                    except Exception as exc:
                        self._progress_update(
                            "l1", detail=f"结构化候选解析失败，回退文本候选：{exc}")
                        cand = Candidate(id="agent_candidate", text=resp.text)
                    else:
                        # 审计补充：Pydantic 默认忽略未知字段——若模型返回了
                        # 非候选结构的 JSON（如审查格式），会静默产出空候选。
                        # 检测：候选无任何实质内容且原始文本非空 → 回退文本候选。
                        if (not cand.text and not cand.shots and not cand.events
                                and not cand.facts and not cand.state_changes
                                and resp.text.strip()):
                            cand = Candidate(id="agent_candidate", text=resp.text)
                else:
                    cand = Candidate(id="agent_candidate", text=resp.text)
            if spec is not None and candidate is None:
                cand.spec = spec.model_dump(mode="json")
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
            # 审计 ISSUE-004：候选文本为空时禁止 L2（审查空对象无意义）。
            l2_result = None
            cand_text = cand.text or ""
            if self.l2_reviewer is not None and cand_text.strip():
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
            if audit_result is not None:
                for c in audit_result.checks:
                    delivery.add(f"SPEC-{c.check}", c.status,
                                 f"[{c.module}] {c.detail}", "Spec Gate")
            if l2_dict and l2_dict.get("issues"):
                for issue in l2_dict["issues"]:
                    delivery.add(f"L2-{issue.get('dim')}", Verdict(issue.get("severity", "RISK")),
                                 issue.get("reason", ""), "L2")

            final_status = report.status
            if l2_dict:
                l2_s = l2_dict.get("status")
                # 合并 L1/L2 为最弱结论（FAIL > UNKNOWN > RISK > PASS）
                if l2_s == Verdict.FAIL.value:
                    final_status = Verdict.FAIL
                elif l2_s == Verdict.UNKNOWN.value and final_status is Verdict.PASS:
                    final_status = Verdict.UNKNOWN
                elif l2_s == Verdict.RISK.value and final_status is Verdict.PASS:
                    final_status = Verdict.RISK
            # 规格门禁为最弱结论合并；FAIL 时阻断编译提示词进入生成
            if audit_result is not None:
                if audit_result.status is Verdict.FAIL:
                    final_status = Verdict.FAIL
                elif audit_result.status is Verdict.UNKNOWN and final_status is Verdict.PASS:
                    final_status = Verdict.UNKNOWN
                elif audit_result.status is Verdict.RISK and final_status is Verdict.PASS:
                    final_status = Verdict.RISK

            return Delivery(
                status=final_status,
                text=resp.text,
                validation=report.model_dump(mode="json"),
                steps=steps,
                tool_calls_made=made,
                l2_review=l2_dict,
                report=delivery.to_dict(),
                output_mode=output_mode,
                spec=spec.model_dump(mode="json") if spec is not None else None,
                compiled_prompt=(compiled.prompt if compiled is not None
                                 and (audit_result is None or audit_result.deliverable) else ""),
                compile=compiled.to_dict() if compiled is not None else None,
                spec_audit=audit_result.to_dict() if audit_result is not None else None,
                rules_injection=rules_injection,
                brain_injection=brain_injection,
                flow_route=route.to_dict(),
                honest_note=(
                    "本报告为方案级校验通过；无实际生成媒体，"
                    "不得宣称成片效果/无卡顿已验证（L3 未执行）。"
                    + ("；规格组装：" + "、".join(spec_notes) if spec_notes else "")
                ),
            )

        # 达到上限：保存进度，诚实返回（§13.3）
        return Delivery(
            status=Verdict.UNKNOWN,
            text="达到执行上限，当前进度已保存，尚未产出可交付候选方案。",
            steps=steps,
            tool_calls_made=made,
            honest_note="执行上限截断：结果为 UNKNOWN，不可宣称完成。",
            brain_injection=brain_injection,
            flow_route=route.to_dict(),
        )


def run_agent(project: Project, user_input: str, *, task_type: str = "create") -> Delivery:
    """同步便捷入口。"""
    import asyncio
    provider = ModelProvider()
    agent = Agent(provider, project)
    return asyncio.run(agent.run(user_input, task_type=task_type))
