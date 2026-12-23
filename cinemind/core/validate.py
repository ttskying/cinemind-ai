"""L1 确定性校验：10 项，纯程序、零 LLM、结果确定。

依据：收敛版 §8.2 CHECKS + §14.1 植入错误测试。
铁律：程序能判定的错误绝不交给 AI 判断（宪法第6条）。

10 项：
  time_sum / time_overlap / quantity / ref_valid / lifecycle /
  event_order / state_legal / locked_intact / model_capable / modify_scope

对应植入错误：
  #1 locked_intact | #2 ref_valid | #3 state_legal | #4 event_order/lifecycle
  #5 quantity | #6 lifecycle | #7 event_order | #8 state_legal
  #10 time_sum | #12 modify_scope
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from pydantic import BaseModel, Field

from .dependency import DependencyGraph
from .truth_state import CheckMethod, Constraint, Event, Project, Verdict


# ---------------- 候选方案结构（AI 输出的候选，未可信）----------------

class Shot(BaseModel):
    id: str
    start: float
    end: float
    track: str = "main"
    entities: dict[str, int] = Field(default_factory=dict)  # entity_id -> count
    refs: list[str] = Field(default_factory=list)           # 本镜头引用的资产 id


class StateChange(BaseModel):
    path: str
    old: Any = None
    new: Any = None
    cause_event_id: str | None = None
    at_time: float | None = None


class Candidate(BaseModel):
    """AI 产出的候选方案：未经校验管线前不可交付。"""

    id: str = "candidate"
    text: str = ""                                        # 原始候选文本（非结构化时保留）
    shots: list[Shot] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    facts: list[dict[str, Any]] = Field(default_factory=list)  # {subject,value,type,locked}
    state_changes: list[StateChange] = Field(default_factory=list)
    role_refs: dict[str, list[str]] = Field(default_factory=dict)  # 角色 -> 引用的资产 id 列表
    params: dict[str, Any] = Field(default_factory=dict)           # 使用的模型参数
    modification_targets: list[str] = Field(default_factory=list)  # 本次授权修改的目标
    # 蓝图 §九：候选从"自由文本"升级为"自由文本 + 可选规格"，向后兼容旧测试。
    spec: dict[str, Any] | None = None                            # ProductionSpec 序列化

    def spec_object(self):
        """惰性解析规格，避免 core 层依赖 spec 层（无规格时返回 None）。"""
        if not self.spec:
            return None
        from spec.schema import ProductionSpec
        return ProductionSpec.model_validate(self.spec)


# ---------------- 结果 ----------------

class CheckResult(BaseModel):
    check: str
    status: Verdict
    detail: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)


class ValidationReport(BaseModel):
    project_id: str
    candidate_id: str
    checks: list[CheckResult] = Field(default_factory=list)

    @property
    def failures(self) -> list[CheckResult]:
        return [c for c in self.checks if c.status is Verdict.FAIL]

    @property
    def has_fail(self) -> bool:
        return bool(self.failures)

    @property
    def status(self) -> Verdict:
        """四态聚合：FAIL > UNKNOWN > RISK > PASS。

        审计 ISSUE-002 修复：UNKNOWN 不得被聚合为 PASS（验收红线）。
        只要存在 UNKNOWN（无法验证项），整体不得宣称通过；
        无 FAIL 且无 UNKNOWN 时，有 RISK 则 RISK，否则 PASS。
        """
        if self.has_fail:
            return Verdict.FAIL
        if any(c.status is Verdict.UNKNOWN for c in self.checks):
            return Verdict.UNKNOWN
        if any(c.status is Verdict.RISK for c in self.checks):
            return Verdict.RISK
        return Verdict.PASS


# ---------------- 规则解析 ----------------

def _parse_rule(rule: str) -> dict[str, Any]:
    """解析 Constraint.rule：支持 'count == 1' / 'not_before:15.0' / JSON。"""
    rule = rule.strip()
    if rule.startswith("{"):
        try:
            return json.loads(rule)
        except json.JSONDecodeError:
            pass
    m = re.match(r"count\s*==\s*(\d+)", rule)
    if m:
        return {"count": int(m.group(1))}
    m = re.match(r"not_before\s*:\s*([\d.]+)", rule)
    if m:
        return {"not_before": float(m.group(1))}
    m = re.match(r"not_after\s*:\s*([\d.]+)", rule)
    if m:
        return {"not_after": float(m.group(1))}
    return {}


# ---------------- 10 项校验函数 ----------------

def check_time_sum(project: Project, cand: Candidate) -> CheckResult:
    """#10 分镜合计时长 == 目标时长。"""
    expected = project.brief.get("duration")
    if expected is None:
        return CheckResult(check="time_sum", status=Verdict.UNKNOWN,
                           detail="项目未定义目标时长，无法校验")
    if not cand.shots:
        return CheckResult(check="time_sum", status=Verdict.UNKNOWN,
                           detail="候选未提供分镜，无法计算时长（不武断判定）")
    total = round(sum(s.end - s.start for s in cand.shots), 4)
    ok = abs(total - float(expected)) < 0.01
    return CheckResult(
        check="time_sum",
        status=Verdict.PASS if ok else Verdict.FAIL,
        detail=f"分镜合计 {total}s vs 目标 {expected}s",
        evidence={"total": total, "expected": expected},
    )


def check_time_overlap(project: Project, cand: Candidate) -> CheckResult:
    """同一轨道镜头不得非法重叠/倒序。"""
    by_track: dict[str, list[Shot]] = {}
    for s in cand.shots:
        by_track.setdefault(s.track, []).append(s)
    problems = []
    for track, shots in by_track.items():
        ordered = sorted(shots, key=lambda s: s.start)
        cursor = 0.0
        for s in ordered:
            if s.end <= s.start:
                problems.append(f"{s.id}: 时长非正")
            if s.start < cursor - 0.001:
                problems.append(f"{s.id}: 与前一镜头重叠/倒序")
            cursor = s.end
    return CheckResult(
        check="time_overlap",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "轨道无非法重叠",
        evidence={"problems": problems},
    )


def check_quantity(project: Project, cand: Candidate) -> CheckResult:
    """#5 结构化对象数量约束（鸡腿只能 1 只）。"""
    problems = []
    for c in project.constraints:
        if c.type != "quantity":
            continue
        parsed = _parse_rule(c.rule)
        expected = parsed.get("count")
        if expected is None:
            continue
        for shot in cand.shots:
            actual = shot.entities.get(c.target)
            if actual is not None and actual != expected:
                problems.append(
                    f"{c.target} 在 {shot.id} 数量为 {actual}，要求 {expected}"
                )
    return CheckResult(
        check="quantity",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "数量约束满足",
        evidence={"problems": problems},
    )


def check_ref_valid(project: Project, cand: Candidate) -> CheckResult:
    """#2 资产引用有效 + 同一角色前后引用一致（不得编号冲突）。"""
    asset_ids = {a.get("id") for a in project.assets}
    problems = []
    # 角色引用冲突：同一角色绑定多个不同资产
    for role, refs in cand.role_refs.items():
        distinct = set(refs)
        if len(distinct) > 1:
            problems.append(f"角色[{role}]引用冲突：{sorted(distinct)}")
    # 引用不存在
    for shot in cand.shots:
        for ref in shot.refs:
            if asset_ids and ref not in asset_ids:
                problems.append(f"{shot.id} 引用不存在资产：{ref}")
    for role, refs in cand.role_refs.items():
        for ref in refs:
            if asset_ids and ref not in asset_ids:
                problems.append(f"角色[{role}]引用不存在资产：{ref}")
    return CheckResult(
        check="ref_valid",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "资产引用有效且一致",
        evidence={"problems": problems},
    )


def check_lifecycle(project: Project, cand: Candidate) -> CheckResult:
    """#4/#6 对象出场生命周期（C 不得早于 15s；灵魂不得提前）。"""
    problems = []
    for c in project.constraints:
        if c.type != "lifecycle":
            continue
        parsed = _parse_rule(c.rule)
        first_seen = None
        for shot in cand.shots:
            if c.target in shot.entities:
                first_seen = shot.start if first_seen is None else min(first_seen, shot.start)
        if "not_before" in parsed and first_seen is not None:
            if first_seen < parsed["not_before"]:
                problems.append(
                    f"{c.target} 在 {first_seen}s 出现，早于 {parsed['not_before']}s"
                )
        if "not_after" in parsed and first_seen is not None:
            if first_seen > parsed["not_after"]:
                problems.append(
                    f"{c.target} 在 {first_seen}s 出现，晚于 {parsed['not_after']}s"
                )
    return CheckResult(
        check="lifecycle",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "生命周期约束满足",
        evidence={"problems": problems},
    )


def check_event_order(project: Project, cand: Candidate) -> CheckResult:
    """#4/#7 事件依赖无环、前置事件存在且先发生（因果链）。"""
    problems = []
    by_id = {e.id: e for e in cand.events}
    # 环检测 + 前置存在性 + 时序
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(eid: str, stack: tuple[str, ...] = ()) -> None:
        if eid in visiting:
            problems.append(f"事件依赖成环：{'->'.join(stack + (eid,))}")
            return
        if eid in visited or eid not in by_id:
            return
        visiting.add(eid)
        ev = by_id[eid]
        for dep in ev.depends_on:
            if dep not in by_id:
                problems.append(f"{eid} 依赖的事件不存在：{dep}")
            else:
                dep_ev = by_id[dep]
                if dep_ev.time.end > ev.time.start + 1e-6:
                    problems.append(
                        f"{eid} 在前置 {dep} 完成前发生"
                        f"（{dep} 结束 {dep_ev.time.end} > {eid} 开始 {ev.time.start}）"
                    )
                dfs(dep, stack + (eid,))
        visiting.discard(eid)
        visited.add(eid)

    for e in cand.events:
        dfs(e.id)
    return CheckResult(
        check="event_order",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "事件因果链有序无环",
        evidence={"problems": problems},
    )


def check_state_legal(project: Project, cand: Candidate) -> CheckResult:
    """#3/#8 每个状态变化必须有因果事件；受损物不得无因恢复。"""
    problems = []
    event_ids = {e.id for e in cand.events}
    for sc in cand.state_changes:
        if sc.cause_event_id is None or sc.cause_event_id not in event_ids:
            problems.append(f"状态变化 {sc.path} 缺少合法因果事件")
        # 恢复类变化：old 表示损坏态而 new 表示完好态，需明确事件
        if isinstance(sc.old, str) and isinstance(sc.new, str):
            damaged = {"collapsed", "broken", "destroyed", "damaged", "wet", "cracked"}
            restored = {"intact", "whole", "dry", "restored"}
            if sc.old.lower() in damaged and sc.new.lower() in restored and sc.cause_event_id is None:
                problems.append(f"受损状态无因恢复：{sc.path} {sc.old}->{sc.new}")
    return CheckResult(
        check="state_legal",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "状态变化均有因果支撑",
        evidence={"problems": problems},
    )


def check_locked_intact(project: Project, cand: Candidate) -> CheckResult:
    """#1 用户 locked 事实不得被候选方案修改。"""
    problems = []
    locked = {f.subject: f.value for f in project.facts if f.is_authoritative()}
    for cf in cand.facts:
        subj = cf.get("subject")
        if subj in locked and cf.get("value") != locked[subj]:
            problems.append(
                f"locked 事实被改：{subj} {locked[subj]!r} -> {cf.get('value')!r}"
            )
    return CheckResult(
        check="locked_intact",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "锁定事实未被修改",
        evidence={"problems": problems},
    )


def check_model_capable(project: Project, cand: Candidate, profile: dict | None) -> CheckResult:
    """模型不支持的参数不得静默使用（§12.2 unknown 按不支持）。"""
    if profile is None:
        return CheckResult(check="model_capable", status=Verdict.UNKNOWN,
                           detail="未提供模型能力档案，无法校验参数")
    caps = profile.get("capabilities", {})
    problems = []
    # 候选使用的控制能力必须被档案显式支持
    required = cand.params.get("requires_capabilities", [])
    for cap in required:
        if caps.get(cap) is not True:
            problems.append(f"模型不支持或未确认能力：{cap}")
    return CheckResult(
        check="model_capable",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "模型能力满足参数要求",
        evidence={"problems": problems},
    )


def check_modify_scope(project: Project, cand: Candidate) -> CheckResult:
    """#12 局部修改只触及授权目标。"""
    if not cand.modification_targets:
        return CheckResult(check="modify_scope", status=Verdict.UNKNOWN,
                           detail="未声明本次修改目标，跳过范围审计")
    graph = DependencyGraph(project)
    allowed = graph.resolve(cand.modification_targets)
    problems = []
    for cf in cand.facts:
        subj = cf.get("subject")
        if not graph.is_within(subj, allowed):
            problems.append(f"越界修改：{subj} 不在授权范围 {sorted(allowed)}")
    for sc in cand.state_changes:
        if not graph.is_within(sc.path, allowed):
            problems.append(f"越界状态变化：{sc.path}")
    return CheckResult(
        check="modify_scope",
        status=Verdict.FAIL if problems else Verdict.PASS,
        detail="; ".join(problems) or "修改未越界",
        evidence={"problems": problems},
    )


# ---------------- 汇总入口 ----------------

ALL_CHECKS: list[tuple[str, Callable]] = [
    ("time_sum", check_time_sum),
    ("time_overlap", check_time_overlap),
    ("quantity", check_quantity),
    ("ref_valid", check_ref_valid),
    ("lifecycle", check_lifecycle),
    ("event_order", check_event_order),
    ("state_legal", check_state_legal),
    ("locked_intact", check_locked_intact),
    ("model_capable", check_model_capable),
    ("modify_scope", check_modify_scope),
]


def validate(
    project: Project,
    candidate: Candidate,
    *,
    profile: dict | None = None,
    checks: list[str] | None = None,
) -> ValidationReport:
    """对候选方案执行 L1 校验。默认跑全部 10 项。"""
    report = ValidationReport(project_id=project.id, candidate_id=candidate.id)
    selected = set(checks) if checks else {name for name, _ in ALL_CHECKS}
    for name, fn in ALL_CHECKS:
        if name not in selected:
            continue
        if name == "model_capable":
            result = fn(project, candidate, profile)
        else:
            result = fn(project, candidate)
        report.checks.append(result)

    # 审计 ISSUE-001 修复：语义规则（#9/#11/#13/#14/#15）纳入正式校验管线。
    # 延迟导入避免与 verify.semantic_rules 的循环依赖。
    from verify.semantic_rules import SemanticRules
    for semantic_check in SemanticRules().check_all(project, candidate):
        report.checks.append(semantic_check)
    return report
