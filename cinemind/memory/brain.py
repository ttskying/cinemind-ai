"""记忆与审美层：越用越懂审美的「导演大脑」（五层架构 L1）。

三类记忆严格分离：
  - soul     职责边界与操作边界（对应 Obsidian「Bot 总库」SOUL.md）
  - pitfall  踩坑记忆：制作教训、工具排障、平台常见问题（对应 MEMORY.md 与工作手册）
  - aesthetic 审美判断：画面审美、文案偏好、否稿标准（对应「个人分身」，供其他 Bot 共用）

纪律：
  - 全部条目以 INFERRED/OBSERVED/CREATED 性质保存，永不写入 Project.facts，不覆盖 locked 事实；
  - 仅 VALIDATED 条目默认注入创作上下文；CANDIDATE 需人工或回归验证后晋级；
  - 可选 Obsidian Vault 直连：配置 CINEMIND_OBSIDIAN_VAULT 后可读总库 SOUL.md / MEMORY.md / 个人分身；
    未配置时本地文件持久化，跨窗口持续生效，且不虚构同步成功。
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from core.json_store import JsonStore
from core.truth_state import Project

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BRAIN_PATH = ROOT / "data" / "brain.json"
VAULT_ENV = "CINEMIND_OBSIDIAN_VAULT"

# 不得被记忆条目覆盖的硬事实特征（仅用于阻断自动写入 FACT）
_FACT_ASSERTION = re.compile(
    r"(必须写入\s*facts|将.{0,12}设为\s*FACT|主角(?:的)?(?:名字|服装|年龄)\s*是)",
    re.I,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stable_id(prefix: str, text: str) -> str:
    return f"{prefix}_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:10]}"


class BrainLayer(str, Enum):
    SOUL = "soul"
    PITFALL = "pitfall"
    AESTHETIC = "aesthetic"


class MemoryStatus(str, Enum):
    CANDIDATE = "candidate"
    VALIDATED = "validated"
    DEPRECATED = "deprecated"


class BrainEntry(BaseModel):
    id: str = ""
    layer: BrainLayer
    title: str
    content: str
    scope: str = "global"                 # global / project:<id> / shared
    info_type: str = "INFERRED"           # 只做记忆，不冒充 FACT
    status: MemoryStatus = MemoryStatus.CANDIDATE
    source: str = ""                      # 文件路径 / 项目 / 人工确认
    applicable: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=_now)
    last_validated: str | None = None

    @field_validator("info_type")
    @classmethod
    def reject_fact_type(cls, v: str) -> str:
        if str(v).upper() == "FACT":
            raise ValueError("记忆条目不得标记为 FACT；事实仅能由用户/授权工具写入 Project.facts")
        return v


class DirectorBrain:
    """跨窗口导演大脑：三类记忆的读写、检索、晋级与 Obsidian 导入。"""

    def __init__(self, path: Path | str | None = None, vault_path: Path | str | None = None):
        self.store = JsonStore(path or DEFAULT_BRAIN_PATH)
        self.vault_path = Path(vault_path) if vault_path is not None else (
            Path(os.environ[VAULT_ENV]) if os.getenv(VAULT_ENV) else None
        )
        raw = self.store.read({"kind": "director_brain", "version": 1, "entries": []})
        self.entries: dict[str, BrainEntry] = {}
        for item in raw.get("entries", []):
            try:
                e = BrainEntry.model_validate(item)
                self.entries[e.id] = e
            except Exception:
                continue
        if not self.entries:
            self._seed_from_repo()

    def _seed_from_repo(self) -> None:
        soul = (ROOT / "memory" / "SOUL.md")
        mem = (ROOT / "memory" / "MEMORY.md")
        if soul.exists():
            self.add(BrainEntry(layer=BrainLayer.SOUL, title="职责边界与操作边界",
                                content=soul.read_text(encoding="utf-8"),
                                status=MemoryStatus.VALIDATED, source=str(soul),
                                tags=["so", "职责", "边界"]), save=False)
        if mem.exists():
            self.add(BrainEntry(layer=BrainLayer.PITFALL, title="踩坑记忆与工作手册",
                                content=mem.read_text(encoding="utf-8"),
                                status=MemoryStatus.VALIDATED, source=str(mem),
                                tags=["pitfall", "排障", "教训"]), save=False)
        self.save()

    def save(self) -> None:
        self.store.write({
            "kind": "director_brain", "version": 1,
            "entries": [e.model_dump(mode="json") for e in self.entries.values()],
        })

    def assert_no_fact_pollution(self, entry: BrainEntry, project: Project | None = None) -> None:
        text = f"{entry.title}\n{entry.content}"
        if _FACT_ASSERTION.search(text):
            raise ValueError("记忆条目试图改写硬事实/FACT，已拒绝（职责边界）")
        if project is not None:
            for f in project.facts:
                if f.locked and f.subject and f.subject in text and str(f.value) not in text:
                    raise ValueError(f"记忆条目与 locked 事实冲突：{f.subject}")

    def add(self, entry: BrainEntry, *, project: Project | None = None,
            save: bool = True) -> BrainEntry:
        self.assert_no_fact_pollution(entry, project)
        if not entry.id:
            entry.id = _stable_id(entry.layer.value, entry.title + entry.content)
        if entry.id in self.entries:
            old = self.entries[entry.id]
            entry.created_at = old.created_at
        self.entries[entry.id] = entry
        if save:
            self.save()
        return entry

    def validate(self, entry_id: str, evidence: str = "") -> BrainEntry:
        if entry_id not in self.entries:
            raise KeyError(f"记忆条目不存在：{entry_id}")
        e = self.entries[entry_id]
        e.status = MemoryStatus.VALIDATED
        e.last_validated = _now()
        if evidence:
            e.evidence.append(evidence)
        self.save()
        return e

    def deprecate(self, entry_id: str, reason: str = "") -> BrainEntry:
        if entry_id not in self.entries:
            raise KeyError(f"记忆条目不存在：{entry_id}")
        e = self.entries[entry_id]
        e.status = MemoryStatus.DEPRECATED
        if reason:
            e.evidence.append(f"deprecated: {reason}")
        self.save()
        return e

    @staticmethod
    def _tokens(text: str) -> set[str]:
        try:
            import jieba
            return {w.strip().lower() for w in jieba.cut(text)
                    if len(w.strip()) >= 2 and not w.strip().isdigit()}
        except Exception:
            low = text.lower()
            return {low[i:i + 2] for i in range(len(low) - 1) if low[i:i + 2].strip()}

    def search(self, query: str, *, layers: list[BrainLayer] | None = None,
               min_status: MemoryStatus = MemoryStatus.VALIDATED,
               limit: int = 6) -> list[BrainEntry]:
        order = {MemoryStatus.VALIDATED: 2, MemoryStatus.CANDIDATE: 1, MemoryStatus.DEPRECATED: 0}
        q = self._tokens(query)
        scored: list[tuple[float, BrainEntry]] = []
        for e in self.entries.values():
            if order[e.status] < order[min_status]:
                continue
            if layers and e.layer not in layers:
                continue
            hay = self._tokens(" ".join([e.title, e.content, " ".join(e.tags),
                                         " ".join(e.applicable)]))
            overlap = len(q & hay)
            score = overlap / max(1, len(q)) if q else 0.0
            if e.layer == BrainLayer.SOUL:
                score += 0.01  # 职责边界恒常生效
            if overlap or e.layer == BrainLayer.SOUL:
                scored.append((score, e))
        scored.sort(key=lambda x: (-x[0], x[1].id))
        return [e for _, e in scored[:limit]]

    def context_block(self, query: str, *, max_chars: int = 2600) -> str:
        """渲染注入块：分层、截断、明确非 FACT 标识。"""
        hits = self.search(query)
        blocks: list[str] = []
        budget = max_chars
        for layer, label in ((BrainLayer.SOUL, "职责边界"),
                             (BrainLayer.AESTHETIC, "审美判断与否稿标准"),
                             (BrainLayer.PITFALL, "踩坑记忆")):
            items = [e for e in hits if e.layer == layer]
            if not items:
                continue
            lines = [f"【{label}（记忆，非 FACT，不得覆盖 locked 事实）】"]
            for e in items:
                snippet = e.content.strip().replace("\n", " / ")
                if len(snippet) > 420:
                    snippet = snippet[:420] + "…"
                lines.append(f"- {e.title}: {snippet}")
            chunk = "\n".join(lines)
            if budget <= 0:
                break
            blocks.append(chunk[:budget])
            budget -= len(chunk)
        return "\n\n".join(blocks)

    # ---- 可选 Obsidian 总库对接 ----
    def import_obsidian(self, vault_path: Path | str | None = None) -> dict[str, Any]:
        vault = Path(vault_path) if vault_path is not None else self.vault_path
        if vault is None or not vault.exists():
            return {"status": "UNKNOWN", "reason": "未配置 CINEMIND_OBSIDIAN_VAULT 或目录不存在",
                    "imported": []}
        mapping = [
            (BrainLayer.SOUL, vault / "SOUL.md", "Bot 总库 SOUL.md"),
            (BrainLayer.PITFALL, vault / "MEMORY.md", "MEMORY.md 踩坑记忆"),
        ]
        persona = vault / "个人分身"
        if persona.exists():
            for md in sorted(persona.glob("*.md")):
                mapping.append((BrainLayer.AESTHETIC, md, f"个人分身/{md.stem}"))
        imported: list[str] = []
        for layer, path, title in mapping:
            if not path.exists():
                continue
            e = self.add(BrainEntry(
                layer=layer, title=title, content=path.read_text(encoding="utf-8"),
                status=MemoryStatus.VALIDATED, source=str(path), tags=["obsidian", layer.value],
            ), save=False)
            imported.append(e.id)
        self.save()
        if not imported:
            return {"status": "UNKNOWN", "vault": str(vault), "imported": imported,
                    "reason": "库已连接，但未找到可导入文件（需要库根目录的 SOUL.md、MEMORY.md 或 个人分身/*.md）"}
        return {"status": "PASS", "vault": str(vault), "imported": imported}

    def export_obsidian(self, vault_path: Path | str | None = None) -> dict[str, Any]:
        """显式导出到总库 CineMind-Sync/，默认不自动写外部目录。"""
        vault = Path(vault_path) if vault_path is not None else self.vault_path
        if vault is None or not vault.exists():
            return {"status": "UNKNOWN", "reason": "未配置 Obsidian 总库，未写入任何外部文件"}
        target = vault / "CineMind-Sync"
        target.mkdir(parents=True, exist_ok=True)
        written = []
        for layer in BrainLayer:
            items = [e for e in self.entries.values() if e.layer == layer]
            if not items:
                continue
            p = target / f"{layer.value}.md"
            p.write_text("\n\n---\n\n".join(
                f"## {e.title}\n\n{e.content}" for e in items), encoding="utf-8")
            written.append(str(p))
        return {"status": "PASS", "written": written}

    def to_dict(self) -> dict[str, Any]:
        return {
            "counts": {l.value: sum(1 for e in self.entries.values() if e.layer == l)
                       for l in BrainLayer},
            "validated": sum(1 for e in self.entries.values()
                             if e.status == MemoryStatus.VALIDATED),
            "obsidian_vault": str(self.vault_path) if self.vault_path else None,
            "entries": [e.model_dump(mode="json") for e in self.entries.values()],
        }
