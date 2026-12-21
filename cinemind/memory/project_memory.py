"""项目记忆：历史版本 + 回滚 + 审计。

依据：收敛版 §6.2 项目记忆、30 章规格书 §18.3 版本管理。
纪律：历史版本不可被后续修改覆盖；可回滚、可审计、可回答"已确定什么"。
追溯：R035 历史回滚 / R036 审计留痕。
（R5 全量快照膨胀风险：V1 用 JSON 快照 + 基线压缩，长项目顺延 backlog。）
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.truth_state import Project, utcnow


@dataclass
class VersionSnapshot:
    version: int
    timestamp: str
    trigger: str
    note: str
    data: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "timestamp": self.timestamp,
                "trigger": self.trigger, "note": self.note, "data": self.data}


class ProjectMemory:
    """项目版本管理。内存态 + 可选落盘。"""

    def __init__(self, project: Project, storage_dir: Path | None = None):
        self.project = project
        self.storage_dir = storage_dir
        self.snapshots: list[VersionSnapshot] = []
        self._version = 0
        self.commit("initial", "初始版本")

    def commit(self, trigger: str, note: str = "") -> int:
        """提交当前项目状态为新版本。"""
        self._version += 1
        snap = VersionSnapshot(
            version=self._version, timestamp=utcnow(), trigger=trigger, note=note,
            data=copy.deepcopy(self.project.model_dump(mode="json")),
        )
        self.snapshots.append(snap)
        self._persist(snap)
        return self._version

    def _persist(self, snap: VersionSnapshot) -> None:
        if not self.storage_dir:
            return
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        path = self.storage_dir / f"v{snap.version:04d}.json"
        path.write_text(json.dumps(snap.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8")

    def rollback(self, version: int) -> Project:
        """回滚到指定版本（不删除该版本之后的历史，仅创建新分支点）。"""
        snap = next((s for s in self.snapshots if s.version == version), None)
        if snap is None:
            raise ValueError(f"版本不存在：v{version}")
        restored = Project.model_validate(snap.data)
        self.project = restored
        self.commit(f"rollback_to_v{version}", f"回滚到 v{version}")
        return restored

    def diff(self, v1: int, v2: int) -> dict[str, Any]:
        """对比两个版本的事实/约束/事件差异。"""
        def get(v: int) -> dict[str, Any]:
            snap = next((s for s in self.snapshots if s.version == v), None)
            if snap is None:
                raise ValueError(f"版本不存在：v{v}")
            return snap.data

        a, b = get(v1), get(v2)
        result: dict[str, Any] = {"added": {}, "removed": {}, "changed": {}}
        for section in ("facts", "constraints", "events"):
            amap = {x["id"]: x for x in a.get(section, [])}
            bmap = {x["id"]: x for x in b.get(section, [])}
            for k in bmap:
                if k not in amap:
                    result["added"][f"{section}.{k}"] = bmap[k]
                elif amap[k] != bmap[k]:
                    result["changed"][f"{section}.{k}"] = {"old": amap[k], "new": bmap[k]}
            for k in amap:
                if k not in bmap:
                    result["removed"][f"{section}.{k}"] = amap[k]
        return result

    def confirmed_facts(self) -> list[dict[str, Any]]:
        """回答"这个项目里已经确定了什么"：当前版本 locked 事实。"""
        return [
            {"subject": f.subject, "value": f.value, "source": f.source}
            for f in self.project.facts if f.is_authoritative()
        ]

    @property
    def current_version(self) -> int:
        return self._version
