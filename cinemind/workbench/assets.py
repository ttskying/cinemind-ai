"""素材与工作台层：四类视频资产分类沉淀（五层架构 §4）。

资产分类：
  - personal_work    个人作品：定稿双版成片与封面
  - style_library    视频风格库：风格 prompt 与实拍参考图
  - material_library 视频素材库：可复用字卡、转场、配乐与音效
  - skill_library    视频技能库：各类制作与工具 Skill

纪律：同内容去重（sha256）；资产仅记录元数据与路径/文本，不复制或删除用户个人文件。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from core.json_store import JsonStore

ROOT = Path(__file__).resolve().parent.parent
ASSETS_PATH = ROOT / "data" / "workbench" / "assets.json"

KINDS = ("personal_work", "style_library", "material_library", "skill_library")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Asset(BaseModel):
    id: str
    kind: str
    name: str
    content: str = ""                 # 文本/prompt/技能定义，或相对路径
    location: str = ""                # 本地路径或知识库链接
    tags: list[str] = Field(default_factory=list)
    source_project: str = ""
    sha256: str = ""
    version: int = 1
    created_at: str = Field(default_factory=_now)
    metadata: dict[str, Any] = Field(default_factory=dict)


class Workbench:
    def __init__(self, path: Path | str | None = None):
        self.store = JsonStore(path or ASSETS_PATH)
        raw = self.store.read({"kind": "workbench_assets", "version": 1, "assets": []})
        self.assets: dict[str, Asset] = {}
        for item in raw.get("assets", []):
            try:
                a = Asset.model_validate(item)
                self.assets[a.id] = a
            except Exception:
                continue

    def save(self) -> None:
        self.store.write({"kind": "workbench_assets", "version": 1,
                          "assets": [a.model_dump(mode="json") for a in self.assets.values()]})

    def add(self, *, kind: str, name: str, content: str = "", location: str = "",
            tags: list[str] | None = None, source_project: str = "",
            metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        if kind not in KINDS:
            raise ValueError(f"未知资产类别：{kind}（可选：{', '.join(KINDS)}）")
        digest = hashlib.sha256(f"{kind}|{name}|{content}|{location}".encode("utf-8")).hexdigest()
        aid = f"{kind}_{digest[:12]}"
        if aid in self.assets:
            old = self.assets[aid]
            old.version += 1
            old.tags = sorted(set(old.tags) | set(tags or []))
            old.metadata.update(metadata or {})
            self.save()
            return {"status": "PASS", "action": "updated", "asset": old.model_dump(mode="json")}
        a = Asset(id=aid, kind=kind, name=name, content=content, location=location,
                  tags=tags or [], source_project=source_project, sha256=digest,
                  metadata=metadata or {})
        self.assets[aid] = a
        self.save()
        return {"status": "PASS", "action": "created", "asset": a.model_dump(mode="json")}

    def get(self, asset_id: str) -> Asset | None:
        return self.assets.get(asset_id)

    def list(self, kind: str | None = None, tag: str | None = None) -> list[dict[str, Any]]:
        out = list(self.assets.values())
        if kind:
            out = [a for a in out if a.kind == kind]
        if tag:
            out = [a for a in out if tag in a.tags]
        return [a.model_dump(mode="json") for a in sorted(out, key=lambda x: x.id)]

    def search(self, query: str) -> list[dict[str, Any]]:
        q = (query or "").lower()
        if not q:
            return self.list()
        hits = [a for a in self.assets.values()
                if q in (a.name + " " + a.content + " " + " ".join(a.tags)).lower()]
        return [a.model_dump(mode="json") for a in sorted(hits, key=lambda x: x.id)]

    def summary(self) -> dict[str, Any]:
        return {"total": len(self.assets),
                "by_kind": {k: sum(1 for a in self.assets.values() if a.kind == k)
                            for k in KINDS}}
