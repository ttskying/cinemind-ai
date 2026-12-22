"""工具注册与执行：6 组工具 + 权限 + 参数校验 + 写操作历史。

依据：收敛版 §7.1 工具总表、§7.2 签名、§7.3 权限策略、§16.4 执行可信性。
纪律：
  - AI 不能自行声明工具执行成功，只有程序返回真实结果才算；
  - 工具结果不得修改 locked fact（forbidden）；
  - 状态变更必须关联 cause_event_id（write_requires）；
  - 所有写操作自动记历史，可回滚。
"""

from __future__ import annotations

from typing import Any, Callable

from config import load_tool_policy

from core.truth_state import (
    Event,
    Fact,
    HistoryEntry,
    InfoType,
    Project,
    utcnow,
)

ToolFn = Callable[..., Any]


class ToolDenied(Exception):
    """工具被权限/参数校验拒绝。"""

    pass


class ToolRegistry:
    """工具注册表。AI 提出调用，程序执行并校验。"""

    def __init__(self, project: Project, experience_store: Any | None = None):
        self.project = project
        # 审计 P1 修复：注入经验库；缺省时懒加载，保证独立调用也可用
        self.experience_store = experience_store
        self.policy = load_tool_policy()
        self._tools: dict[str, dict[str, Any]] = {}
        self._register_builtins()
        self.call_log: list[dict[str, Any]] = []  # 执行留痕（§16.4）

    def register(self, name: str, description: str, parameters: dict, fn: ToolFn) -> None:
        self._tools[name] = {
            "description": description,
            "parameters": parameters,
            "fn": fn,
        }

    def _register_builtins(self) -> None:
        """§7.1 六组工具的最小实现（V1 地基）。"""
        self.register(
            "read_project",
            "读取项目事实/约束/事件/状态，默认摘要。",
            {"type": "object", "properties": {
                "sections": {"type": "array", "items": {"type": "string"}},
            }},
            self._read_project,
        )
        self.register(
            "write_fact",
            "写入事实。locked=True 的已有 fact 仅 source=user 可覆盖。",
            {"type": "object", "properties": {
                "subject": {"type": "string"}, "value": {},
                "type": {"type": "string", "enum": [t.value for t in InfoType]},
                "source": {"type": "string"}, "locked": {"type": "boolean"},
            }, "required": ["subject", "value", "type", "source"]},
            self._write_fact,
        )
        self.register(
            "update_state",
            "状态变更，必须关联 cause_event_id 否则拒绝。",
            {"type": "object", "properties": {
                "entity": {"type": "string"}, "changes": {"type": "object"},
                "cause_event_id": {"type": "string"},
            }, "required": ["entity", "changes", "cause_event_id"]},
            self._update_state,
        )
        self.register(
            "write_event",
            "写入事件（因果链载体）。",
            {"type": "object", "properties": {
                "id": {"type": "string"}, "start": {"type": "number"},
                "end": {"type": "number"}, "actor": {"type": "string"},
                "action": {"type": "string"}, "depends_on": {"type": "array",
                "items": {"type": "string"}},
            }, "required": ["id", "start", "end", "actor", "action"]},
            self._write_event,
        )
        self.register(
            "validate",
            "L1 确定性校验（由 Agent 在候选完成后调用）。",
            {"type": "object", "properties": {"checks": {"type": "array",
                "items": {"type": "string"}}}},
            self._validate,
        )
        self.register(
            "search_experience",
            "检索已验证经验（仅 validated，中文分词召回，不覆盖 FACT/硬约束）。",
            {"type": "object", "properties": {"query": {"type": "string"}},
             "required": ["query"]},
            self._search_experience,
        )
        self.register(
            "apply_delta",
            "受控增量修改事实，执行影响范围分析与差异审计；越界或覆盖 locked 事实自动回滚。",
            {"type": "object", "properties": {
                "ops": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "op": {"type": "string", "enum": ["replace", "add", "remove"]},
                        "target": {"type": "string"},
                        "value": {},
                        "source": {"type": "string"},
                    },
                    "required": ["op", "target"],
                }},
                "trigger": {"type": "string"},
            }, "required": ["ops"]},
            self._apply_delta,
        )

    # ---- 工具实现 ----

    def _read_project(self, sections: list[str] | None = None) -> dict[str, Any]:
        p = self.project
        sections = sections or ["brief", "facts", "constraints", "events", "state"]
        out: dict[str, Any] = {}
        if "brief" in sections:
            out["brief"] = p.brief
        if "facts" in sections:
            out["facts"] = [f.model_dump(mode="json") for f in p.facts]
        if "constraints" in sections:
            out["constraints"] = [c.model_dump(mode="json") for c in p.constraints]
        if "events" in sections:
            out["events"] = [e.model_dump(mode="json") for e in p.events]
        if "state" in sections and p.state:
            out["state"] = p.state.model_dump(mode="json")
        return out

    def _write_fact(self, subject: str, value: Any, type: str, source: str,
                    locked: bool = False, **kw: Any) -> dict[str, Any]:
        existing = self.project.get_fact(subject)
        if existing and existing.is_authoritative() and source != "user":
            raise ToolDenied(f"locked 事实禁止非用户覆盖：{subject}")
        if existing:
            old = existing.value
            existing.value = value
            existing.type = InfoType(type)
            if source == "user":
                existing.locked = locked or existing.locked
        else:
            old = None
            self.project.facts.append(Fact(
                id=f"fact_{len(self.project.facts)+1:03d}",
                subject=subject, value=value, type=InfoType(type),
                source=source, locked=(source == "user" and locked),
            ))
        self.project.history.append(HistoryEntry(
            history_id=f"h_{len(self.project.history)+1:04d}",
            trigger="tool:write_fact", operation="replace" if old is not None else "add",
            target=subject, old=old, new=value,
        ))
        return {"ok": True, "subject": subject, "value": value}

    def _update_state(self, entity: str, changes: dict[str, Any],
                      cause_event_id: str, **kw: Any) -> dict[str, Any]:
        # 强制前置：因果事件（write_requires）
        requires = self.policy.get("write_requires", {}).get("update_state", [])
        if "cause_event_id" in requires and not cause_event_id:
            raise ToolDenied("状态变更必须关联 cause_event_id")
        event_ids = {e.id for e in self.project.events}
        if cause_event_id not in event_ids:
            raise ToolDenied(f"因果事件不存在：{cause_event_id}")
        if self.project.state is None:
            from core.truth_state import State
            self.project.state = State(at_time=0.0)
        for key, value in changes.items():
            self.project.state.entities.setdefault(entity, {})[key] = value
        self.project.history.append(HistoryEntry(
            history_id=f"h_{len(self.project.history)+1:04d}",
            trigger="tool:update_state", operation="replace",
            target=f"{entity}", old=None, new=changes,
        ))
        return {"ok": True, "entity": entity, "changes": changes,
                "cause_event_id": cause_event_id}

    def _write_event(self, id: str, start: float, end: float, actor: str,
                     action: str, depends_on: list[str] | None = None, **kw: Any) -> dict:
        from core.truth_state import Event, TimeRange
        ev = Event(id=id, time=TimeRange(start=start, end=end), actor=actor,
                   action=action, depends_on=depends_on or [])
        self.project.events.append(ev)
        # 审计 ISSUE-010 修复：事件写入补记历史，与其他工具留痕一致
        self.project.history.append(HistoryEntry(
            history_id=f"h_{len(self.project.history)+1:04d}",
            trigger="tool:write_event", operation="add",
            target=ev.id, old=None,
            new={"actor": actor, "action": action, "time": [start, end]},
        ))
        return {"ok": True, "event_id": ev.id}

    def _validate(self, checks: list[str] | None = None) -> dict[str, Any]:
        from core.validate import Candidate, validate
        # V1 地基：对当前项目状态做基本校验（候选方案由 Agent 传入时单独校验）
        cand = Candidate()
        report = validate(self.project, cand, checks=checks)
        return report.model_dump(mode="json")

    def _search_experience(self, query: str) -> list[dict[str, Any]]:
        """审计 P1 修复：真实检索 validated 经验（中文分词 jieba），不再固定返回空。"""
        if self.experience_store is None:
            from memory.experience import ExperienceStore
            self.experience_store = ExperienceStore()
        hits = self.experience_store.search(query)
        return [
            {"id": e.id, "title": e.title, "method": e.method,
             "applicable": e.applicable, "limitation": e.limitation,
             "status": e.status.value}
            for e in hits
        ]

    def _apply_delta(self, ops: list[dict[str, Any]],
                     trigger: str = "agent_delta", **kw: Any) -> dict[str, Any]:
        """审计 P1 修复：DeltaEngine 进入业务工具链（越界自动回滚）。"""
        from core.delta import DeltaEngine, Op
        parsed = [Op(op=o["op"], target=o["target"], value=o.get("value"),
                     source=o.get("source", "ai")) for o in ops]
        return DeltaEngine(self.project).apply(parsed, trigger=trigger)

    # ---- 对外接口 ----

    def openai_tools(self) -> list[dict[str, Any]]:
        """生成 OpenAI tools 定义供 LLM 使用。"""
        result = []
        for name, spec in self._tools.items():
            result.append({
                "type": "function",
                "function": {
                    "name": name,
                    "description": spec["description"],
                    "parameters": spec["parameters"],
                },
            })
        return result

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """执行工具：参数校验 + 权限 + 记录执行结果（§16.4）。"""
        if name not in self._tools:
            raise ToolDenied(f"未注册的工具：{name}")
        try:
            result = self._tools[name]["fn"](**arguments)
            entry = {"tool": name, "arguments": arguments, "ok": True, "result": result}
        except Exception as e:
            entry = {"tool": name, "arguments": arguments, "ok": False, "error": str(e)}
            self.call_log.append(entry)
            raise
        self.call_log.append(entry)
        return {"ok": True, "result": result}
