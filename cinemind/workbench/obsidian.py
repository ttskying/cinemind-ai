"""Obsidian 知识库双向同步适配器（五层架构 §4「底层直连 Obsidian」）。

纪律：
  - 未配置 CINEMIND_OBSIDIAN_VAULT 时返回 UNKNOWN，不虚构同步成功；
  - 只在工作台侧读写 `<vault>/CineMind-Sync/`，不动用户其他笔记；
  - 拉取时按 Markdown 标题/标签解析为素材条目，保留来源路径可追溯。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from workbench.assets import KINDS, Workbench

VAULT_ENV = "CINEMIND_OBSIDIAN_VAULT"
SYNC_DIR = "CineMind-Sync"


class ObsidianSync:
    def __init__(self, vault_path: Path | str | None = None, workbench: Workbench | None = None):
        self.vault = Path(vault_path) if vault_path is not None else (
            Path(os.environ[VAULT_ENV]) if os.getenv(VAULT_ENV) else None)
        self.workbench = workbench or Workbench()

    def status(self) -> dict[str, Any]:
        ok = bool(self.vault and self.vault.exists() and self.vault.is_dir())
        return {"status": "PASS" if ok else "UNKNOWN",
                "vault": str(self.vault) if self.vault else None,
                "sync_dir": str(self.vault / SYNC_DIR) if ok else None,
                "reason": "" if ok else "未配置 CINEMIND_OBSIDIAN_VAULT 或目录不存在"}

    def pull(self) -> dict[str, Any]:
        st = self.status()
        if st["status"] != "PASS":
            return st
        root = self.vault / SYNC_DIR
        if not root.exists():
            return {"status": "UNKNOWN", "reason": f"同步目录不存在：{root}", "imported": 0}
        imported = 0
        for md in sorted(root.glob("*.md")):
            kind = md.stem if md.stem in KINDS else "skill_library"
            text = md.read_text(encoding="utf-8")
            for title, body in re.findall(r"^##\s+(.+?)\s*$(.*?)(?=^##\s+|\Z)",
                                          text, re.M | re.S):
                self.workbench.add(kind=kind, name=title.strip(), content=body.strip(),
                                   location=str(md), tags=["obsidian"])
                imported += 1
        return {"status": "PASS", "imported": imported, "vault": str(self.vault)}

    def push(self) -> dict[str, Any]:
        st = self.status()
        if st["status"] != "PASS":
            return st
        root = self.vault / SYNC_DIR
        root.mkdir(parents=True, exist_ok=True)
        written = []
        for kind in KINDS:
            items = [a for a in self.workbench.assets.values() if a.kind == kind]
            if not items:
                continue
            p = root / f"{kind}.md"
            p.write_text("\n\n".join(
                f"## {a.name}\n\n{a.content}" for a in items), encoding="utf-8")
            written.append(str(p))
        return {"status": "PASS", "written": written,
                "reason": "接入同一知识库的 Agent 可及时同步调用"}
