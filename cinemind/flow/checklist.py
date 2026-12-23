"""项目交付清单：分镜 / 音频 / 成片 / 发布进度，跨窗口随时续接。

依据：五层架构 §2「每个工程维护一份交付清单」。
四态映射：TODO/IN_PROGRESS/DONE/BLOCKED 分别对应 UNKNOWN/UNKNOWN/PASS/FAIL，
不允许未完成项显示为 PASS。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from core.json_store import JsonStore
from flow.dispatcher import FlowDispatcher

ROOT = Path(__file__).resolve().parent.parent
CHECKLISTS_DIR = ROOT / "data" / "checklists"
_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")

STANDARD_ITEMS = [
    ("分镜", "全片分镜与规格书定稿"),
    ("音频", "配乐试听确认与配音/音效就绪"),
    ("成片", "纯净版与署名版成片、画质音量抽检"),
    ("发布", "封面定稿与发布进度确认"),
]


class ChecklistItem(BaseModel):
    id: str
    category: str
    title: str
    status: str = "TODO"                  # TODO / IN_PROGRESS / DONE / BLOCKED
    evidence: list[str] = Field(default_factory=list)
    updated_at: str = ""

    def verdict(self) -> str:
        return {"DONE": "PASS", "BLOCKED": "FAIL"}.get(self.status, "UNKNOWN")


class DeliveryChecklist:
    def __init__(self, project_id: str, path: Path | str | None = None):
        if not _SAFE_ID.match(project_id):
            raise ValueError(f"非法 project_id：{project_id!r}")
        self.project_id = project_id
        self.store = JsonStore(path or (CHECKLISTS_DIR / f"{project_id}.json"))
        raw = self.store.read({"kind": "delivery_checklist", "project_id": project_id,
                               "workflow_id": "", "items": []})
        self.workflow_id = raw.get("workflow_id", "")
        self.items: dict[str, ChecklistItem] = {}
        for it in raw.get("items", []):
            try:
                c = ChecklistItem.model_validate(it)
                self.items[c.id] = c
            except Exception:
                continue

    def init(self, workflow_id: str, dispatcher: FlowDispatcher | None = None) -> dict[str, Any]:
        disp = dispatcher or FlowDispatcher()
        wf = disp.workflows.get(workflow_id, disp.workflows["general"])
        self.workflow_id = workflow_id
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        phase_items = [(f"phase:{i}", "流程", p) for i, p in enumerate(wf.get("phases", []))]
        std_items = [(f"deliver:{cat}", cat, title) for cat, title in STANDARD_ITEMS]
        for iid, cat, title in phase_items + std_items:
            if iid not in self.items:
                self.items[iid] = ChecklistItem(id=iid, category=cat, title=title,
                                                updated_at=now)
        self.save()
        return self.to_dict()

    def update(self, item_id: str, status: str, evidence: str = "") -> ChecklistItem:
        if status not in ("TODO", "IN_PROGRESS", "DONE", "BLOCKED"):
            raise ValueError(f"非法清单状态：{status}")
        if item_id not in self.items:
            raise KeyError(f"清单项不存在：{item_id}")
        c = self.items[item_id]
        c.status = status
        c.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if evidence:
            c.evidence.append(evidence)
        self.save()
        return c

    def save(self) -> None:
        self.store.write({
            "kind": "delivery_checklist", "project_id": self.project_id,
            "workflow_id": self.workflow_id,
            "items": [c.model_dump(mode="json") for c in self.items.values()],
        })

    def summary(self) -> dict[str, Any]:
        verdicts = [c.verdict() for c in self.items.values()]
        status = ("FAIL" if "FAIL" in verdicts else
                  "UNKNOWN" if not verdicts or "UNKNOWN" in verdicts else "PASS")
        return {"status": status, "total": len(self.items),
                "done": sum(1 for c in self.items.values() if c.status == "DONE"),
                "blocked": sum(1 for c in self.items.values() if c.status == "BLOCKED"),
                "pending": sum(1 for c in self.items.values()
                               if c.status in ("TODO", "IN_PROGRESS"))}

    def to_dict(self) -> dict[str, Any]:
        return {"project_id": self.project_id, "workflow_id": self.workflow_id,
                "summary": self.summary(),
                "items": [c.model_dump(mode="json") for c in self.items.values()]}
