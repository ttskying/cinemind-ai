"""工艺库加载器：版本化词表 + 冲突消解 + 抽象词展开 + 反馈晋级/淘汰。

依据：蓝图 §三 L2 与 §七 P2。
纪律：
  - "电影感"等抽象词必须展开为带 effect 的具体工艺项（验收 ≥8 条）；
  - conflicts 由程序消解，不允许同时进入同一规格；
  - 晋级/淘汰必须留证据链（feedback.json），不得静默改词表。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CRAFT_DIR = Path(__file__).resolve().parent
FEEDBACK_PATH = CRAFT_DIR / "feedback.json"

# 抽象词 → 工艺项（保证"电影感"落成光/色/构图/运动/材质/负面词）
MOOD_EXPANSION: dict[str, list[str]] = {
    "电影感": ["L-001", "C-002", "K-001", "O-001", "O-004", "S-003", "M-001", "M-002", "P-001", "N-003"],
    "逼真": ["M-001", "M-002", "O-004", "S-003", "C-002", "L-003", "N-002", "N-005"],
    "精美": ["K-001", "K-004", "O-002", "L-004", "S-002", "M-001", "E-001", "P-002"],
    "精准": ["P-001", "P-003", "E-001", "E-004", "C-001", "T-001", "T-005", "N-003"],
    "温馨": ["L-004", "O-002", "K-002", "S-002", "A-001", "P-002", "E-001", "T-003"],
    "无卡顿": ["T-001", "T-002", "T-003", "T-005", "N-004", "A-003", "N-003", "P-003"],
}


@dataclass
class CraftItem:
    id: str
    domain: str
    label: str
    zh: str = ""
    en: str = ""
    effect: str = ""
    applicable: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    risk_tags: list[str] = field(default_factory=list)
    model_support: str = "unknown"
    version: str = "0.1"
    axis: str = ""       # 结构轴：character_traits 的差异轴 / 表演情绪轴
    emotion: str = ""    # 情绪标签：用于按(角色,阶段,情绪)确定性选候选

    @property
    def evidence(self) -> str:
        return f"craft/{self.domain}.yaml#{self.id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "domain": self.domain, "label": self.label,
            "zh": self.zh, "en": self.en, "effect": self.effect,
            "applicable": self.applicable, "conflicts": self.conflicts,
            "risk_tags": self.risk_tags, "model_support": self.model_support,
            "version": self.version, "evidence": self.evidence,
            "axis": self.axis, "emotion": self.emotion,
        }


class CraftLibrary:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else CRAFT_DIR
        self._items: dict[str, CraftItem] = {}
        self._versions: dict[str, str] = {}
        self._grammars: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        for f in sorted(self.path.glob("*.yaml")):
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            domain = data.get("domain", f.stem)
            self._versions[domain] = str(data.get("version", "0.1"))
            if domain == "shot_grammar":
                for fn, cfg in (data.get("functions") or {}).items():
                    self._grammars[fn] = dict(cfg)
            for raw in data.get("items", []):
                item = CraftItem(
                    id=raw["id"], domain=domain, label=raw.get("label", ""),
                    zh=raw.get("zh", ""), en=raw.get("en", ""),
                    effect=raw.get("effect", ""), applicable=raw.get("applicable", []),
                    conflicts=raw.get("conflicts", []), risk_tags=raw.get("risk_tags", []),
                    model_support=str(raw.get("model_support", "unknown")),
                    version=self._versions[domain],
                    axis=str(raw.get("axis", "")),
                    emotion=str(raw.get("emotion", "")),
                )
                self._items[item.id] = item

    def versions(self) -> dict[str, str]:
        return dict(self._versions)

    def domains(self) -> list[str]:
        return sorted(self._versions)

    def grammars(self) -> dict[str, dict[str, Any]]:
        """叙事功能 → 镜头语法（数据即能力，增删功能不改 Python 引擎）。"""
        return {k: dict(v) for k, v in self._grammars.items()}

    def grammar(self, function: str) -> dict[str, Any] | None:
        cfg = self._grammars.get(function)
        return dict(cfg) if cfg else None

    def items(self, domain: str | None = None) -> list[CraftItem]:
        return [i for i in self._items.values() if domain is None or i.domain == domain]

    def get(self, item_id: str) -> CraftItem | None:
        return self._items.get(item_id)

    def expand(self, mood: str) -> list[CraftItem]:
        """抽象词展开为具体工艺项；返回已消解冲突后的集合。"""
        ids = MOOD_EXPANSION.get(mood, [])
        return [self._items[i] for i in self.resolve(ids)["kept"] if i in self._items]

    def resolve(self, ids: list[str]) -> dict[str, Any]:
        """冲突消解：按输入顺序保留，后到冲突项剔除并记录理由。"""
        kept: list[str] = []
        removed: list[dict[str, str]] = []
        for item_id in ids:
            item = self._items.get(item_id)
            if item is None:
                removed.append({"id": item_id, "reason": "工艺项不存在"})
                continue
            clash = next((k for k in kept
                          if item_id in (self._items[k].conflicts if k in self._items else [])
                          or (k in item.conflicts)), None)
            if clash:
                removed.append({"id": item_id, "reason": f"与 {clash} 冲突，按先到优先剔除"})
            else:
                kept.append(item_id)
        return {"kept": kept, "removed": removed,
                "conflicts_remaining": [r for r in removed if "冲突" in r["reason"]]}

    # ---- 自适应回流：证据链持久化 ----
    def _feedback(self) -> dict[str, Any]:
        if FEEDBACK_PATH.exists():
            return json.loads(FEEDBACK_PATH.read_text(encoding="utf-8"))
        return {"version": "0.1", "records": {}}

    def _save_feedback(self, data: dict[str, Any]) -> None:
        FEEDBACK_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def record_feedback(self, item_id: str, *, score: float, case_id: str,
                        verdict: str, evidence: str = "") -> dict[str, Any]:
        data = self._feedback()
        rec = data["records"].setdefault(item_id, {"hits": 0, "scores": [], "history": []})
        rec["hits"] += 1
        rec["scores"].append(score)
        rec["history"].append({"case_id": case_id, "verdict": verdict,
                               "score": score, "evidence": evidence})
        rec["mean_score"] = round(sum(rec["scores"]) / len(rec["scores"]), 3)
        rec["state"] = self._state(rec)
        self._save_feedback(data)
        return {"ok": True, "item_id": item_id, "state": rec["state"],
                "mean_score": rec["mean_score"], "hits": rec["hits"]}

    @staticmethod
    def _state(rec: dict[str, Any]) -> str:
        if rec["hits"] >= 3 and rec["mean_score"] >= 0.7:
            return "promoted"
        if rec["hits"] >= 3 and rec["mean_score"] < 0.4:
            return "demoted"
        return "observed"

    def state_of(self, item_id: str) -> str:
        return self._feedback()["records"].get(item_id, {}).get("state", "unseen")


# 抽象词检测：这些词不得直接留在规格槽位里，必须由 MOOD_EXPANSION 展开为具体工艺项
ABSTRACT_TERMS: tuple[str, ...] = (
    "电影感", "精美", "逼真", "高级感", "唯美", "氛围感", "震撼",
    "艺术感", "精致", "高级", "质感好", "大片感", "有质感",
)


def detect_abstract_terms(texts: list[str] | str, *, craft_ids: list[str] | None = None) -> dict[str, Any]:
    """检测未落实为光/色/构图/运动的抽象形容词。

    判定纪律：
      - 若出现抽象词且已绑定对应工艺项（craft_ids），判定为已展开 PASS；
      - 若出现抽象词但无工艺项承接，判定为 FAIL（画面精度无法保证）；
      - 无抽象词 PASS。
    """
    if isinstance(texts, str):
        texts = [texts]
    blob = "\n".join(t for t in texts if t)
    hits = [t for t in ABSTRACT_TERMS if t in blob]
    if not hits:
        return {"status": "PASS", "hits": [], "expanded": [], "detail": "未检出未落实的抽象形容词"}
    kept = set(LIBRARY.resolve(craft_ids or [])["kept"])
    expanded_moods = [m for m, ids in MOOD_EXPANSION.items()
                      if m in hits and any(i in kept for i in ids)]
    unexpanded = [h for h in hits if h not in expanded_moods]
    # 已经展开为具体工艺项的抽象词须有 ≥8 条具体项承接（验收门槛）
    for m in expanded_moods:
        if len([i for i in MOOD_EXPANSION[m] if i in kept]) < 8:
            unexpanded.append(m)
    unexpanded = sorted(set(unexpanded))
    return {
        "status": "FAIL" if unexpanded else "PASS",
        "hits": hits, "expanded": expanded_moods, "unexpanded": unexpanded,
        "detail": ("抽象词未展开为具体工艺项：" + ",".join(unexpanded)
                   if unexpanded else
                   f"抽象词 {','.join(expanded_moods)} 已展开为 {len(kept)} 条具体工艺项"),
    }


LIBRARY = CraftLibrary()
