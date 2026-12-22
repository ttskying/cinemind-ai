"""增量变更 + 差异审计。

依据：收敛版 §10.1 局部修改五步 + 设计哲学第4条「世界只继承与增量变化」。
纪律：任何超出影响范围的变化 -> 回滚并抛异常（不静默接受）。
追溯：R007 修改越界阻止 -> 植入错误 #12。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from .dependency import DependencyGraph
from .truth_state import Fact, HistoryEntry, InfoType, Project


class ModificationScopeViolation(Exception):
    """改动越出授权范围（§10.1 步骤4）。"""

    def __init__(self, unexpected: dict[str, tuple[Any, Any]]):
        self.unexpected = unexpected
        super().__init__(f"检测到越界修改：{unexpected}")


class LockedFactViolation(Exception):
    """未授权覆盖 locked 事实（宪法第3条 / 植入错误 #1）。"""

    pass


@dataclass
class Op:
    """结构化修改操作。§10.1 步骤1 的解析结果。"""

    op: str                      # replace / add / remove
    target: str                  # 字段路径，如 character.male.hair.color
    value: Any = None
    source: str = "user"         # user 才有权覆盖 locked fact


class DeltaEngine:
    """对 Project 执行受控增量修改。"""

    def __init__(self, project: Project):
        self.project = project

    def _snapshot(self, p: Project) -> dict[str, Any]:
        return p.snapshot()

    def _diff(self, before: dict[str, Any], after: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
        """只比较 facts 值；事件/状态的整体变化也纳入审计。"""
        changed: dict[str, tuple[Any, Any]] = {}
        for section in ("facts", "constraints", "events", "state"):
            b, a = before.get(section), after.get(section)
            if b == a:
                continue
            if isinstance(b, dict) and isinstance(a, dict):
                for k in set(b) | set(a):
                    if b.get(k) != a.get(k):
                        changed[f"{section}.{k}"] = (b.get(k), a.get(k))
            else:
                changed[section] = (b, a)
        return changed

    def apply(
        self,
        ops: list[Op],
        *,
        enforce_scope: bool = True,
        trigger: str = "user_request",
    ) -> dict[str, Any]:
        """执行修改并返回报告。越界自动回滚。

        步骤：授权检查 -> 影响范围 -> 执行 -> 差异审计 -> 提交/回滚（§10.1）。
        """
        original = self._snapshot(self.project)
        working = copy.deepcopy(self.project)
        fact_map = {f.subject: f for f in working.facts}

        # 步骤1-2：解析目标 + 依赖图影响范围
        targets = [op.target for op in ops]
        graph = DependencyGraph(working)
        allowed = graph.resolve(targets)

        # 执行修改
        for op in ops:
            if op.op == "replace":
                fact = fact_map.get(op.target)
                if fact is None:
                    raise KeyError(f"事实不存在，无法 replace：{op.target}")
                if fact.is_authoritative() and op.source != "user":
                    raise LockedFactViolation(
                        f"locked 事实禁止非用户覆盖：{op.target}"
                    )
                fact.value = op.value
                # 值变化后，推断/创作类才可降级类型；用户修改保持 FACT 类型不变
            elif op.op == "add":
                if op.target in fact_map:
                    raise KeyError(f"事实已存在，请用 replace：{op.target}")
                working.facts.append(
                    Fact(
                        id=f"fact_auto_{len(working.facts) + 1}",
                        subject=op.target,
                        value=op.value,
                        type=InfoType.CREATED,
                        source=op.source,
                    )
                )
                fact_map[op.target] = working.facts[-1]
            elif op.op == "remove":
                if op.target not in fact_map:
                    raise KeyError(f"事实不存在，无法 remove：{op.target}")
                working.facts = [f for f in working.facts if f.subject != op.target]
                fact_map.pop(op.target, None)
            else:
                raise ValueError(f"未知操作：{op.op}")

        # 步骤4：差异审计
        after = self._snapshot(working)
        diff = self._diff(original, after)
        unexpected: dict[str, tuple[Any, Any]] = {}
        for path in diff:
            field_path = path[len("facts."):] if path.startswith("facts.") else path
            if not graph.is_within(field_path, allowed):
                unexpected[path] = diff[path]

        if unexpected and enforce_scope:
            raise ModificationScopeViolation(unexpected)  # 步骤4：回滚（未提交）

        # 步骤5：记历史 + 原地提交（保持外部持有的 Project 引用同步）
        # 审计 P1 修复：此前 self.project = working 仅替换自身引用，
        # 外部调用者（Agent/API/工具链）持有的原对象看不到任何变更。
        changed_summary = {k: v[1] for k, v in diff.items()}
        for op in ops:
            working.history.append(
                HistoryEntry(
                    history_id=f"h_{len(working.history) + 1:04d}",
                    trigger=trigger,
                    operation=op.op,
                    target=op.target,
                    old=original.get("facts", {}).get(op.target),
                    new=op.value if op.op in ("replace", "add") else None,
                    unchanged_verified=graph.protected_list(allowed),
                )
            )
        for field_name in type(self.project).model_fields:
            setattr(self.project, field_name, getattr(working, field_name))
        return {
            "changed": changed_summary,
            "unchanged_verified": graph.protected_list(allowed),
            "unexpected": unexpected,
        }
