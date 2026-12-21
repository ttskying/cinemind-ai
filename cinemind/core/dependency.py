"""修改影响范围计算：依赖图。

依据：收敛版 §10.1 步骤2「影响范围（只波及依赖该字段的内容）」。
设计：节点为字段路径（subject / state path），边表示「A 变化会影响 B」。
resolve(ops) 返回允许变化的目标集合；差异审计据此判定越界。
"""

from __future__ import annotations

from fnmatch import fnmatch
from typing import Iterable

from .truth_state import Project


class DependencyGraph:
    """从项目事实、事件、状态构建字段级依赖图。"""

    def __init__(self, project: Project):
        self.project = project
        # edges[source] = set(dependent_paths)
        self.edges: dict[str, set[str]] = {}
        self._build()

    def _add_edge(self, source: str, dependent: str) -> None:
        self.edges.setdefault(source, set()).add(dependent)

    def _build(self) -> None:
        # 1) 事件 state_delta 的键：事件改变某路径 -> 该路径是事件的"下游"
        #    同时 depends_on 表达事件间因果，映射为被依赖事件的状态也受牵连
        for ev in self.project.events:
            for changed_path in ev.state_delta:
                for dep in ev.depends_on:
                    # dep 是事件 id，其 effects 作用于的路径视为前置依赖
                    self._add_edge(changed_path, f"event:{dep}")
            for effect in ev.effects:
                self._add_edge(ev.actor, effect.target)

        # 2) 字段层级前缀依赖：改父字段影响子字段（如 character.male -> character.male.hair）
        subjects = {f.subject for f in self.project.facts}
        for subj in subjects:
            parts = subj.split(".")
            for i in range(1, len(parts)):
                parent = ".".join(parts[:i])
                self._add_edge(parent, subj)

    def add_dependency(self, source: str, dependent: str) -> None:
        """显式声明依赖（供经验/用户补充，不改用户 FACT）。"""
        self._add_edge(source, dependent)

    def resolve(self, targets: Iterable[str]) -> set[str]:
        """给定修改目标，返回允许变化的范围（含目标本身 + 传递依赖）。"""
        allowed: set[str] = set()
        stack = list(targets)
        while stack:
            cur = stack.pop()
            if cur in allowed:
                continue
            allowed.add(cur)
            # 精确依赖 + 通配依赖
            for src, deps in self.edges.items():
                if fnmatch(cur, src) or fnmatch(src, cur):
                    for d in deps:
                        if d not in allowed:
                            stack.append(d)
        return allowed

    def is_within(self, changed_path: str, allowed: set[str]) -> bool:
        """判断实际变化路径是否落在允许范围内（支持通配符）。"""
        return any(
            fnmatch(changed_path, a) or fnmatch(a, changed_path)
            for a in allowed
        )

    def protected_list(self, allowed: set[str]) -> list[str]:
        """返回不应变化的事实路径（供报告 unchanged_verified）。"""
        out = []
        for f in self.project.facts:
            if not self.is_within(f.subject, allowed):
                out.append(f.subject)
        return sorted(out)
