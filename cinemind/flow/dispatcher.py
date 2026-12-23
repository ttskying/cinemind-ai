"""流程与调度层：1+N 按片型选路线的「制片总管」。

依据：五层架构 §2「由视频 Bot 作为总控接收主题与需求，按片子定位与类型分流」。
纪律：
  - 路线来自 flow/routes.yaml，增删片型不改 Python 引擎；
  - 关键词命中与时长条件均留证据，确定性可复现；
  - 分流结果只决定流程与技能组合，不替代 Spec Gate / 人工确认门禁。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
ROUTES_PATH = ROOT / "flow" / "routes.yaml"


@dataclass
class RouteDecision:
    workflow_id: str
    name: str
    status: str
    phases: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    human_gates: list[str] = field(default_factory=list)
    deliverables: list[str] = field(default_factory=list)
    reason: str = ""
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class FlowDispatcher:
    def __init__(self, config_path: Path | None = None):
        self.cfg = yaml.safe_load((config_path or ROUTES_PATH).read_text(encoding="utf-8"))
        self.workflows: dict[str, dict[str, Any]] = self.cfg.get("workflows", {})

    @staticmethod
    def _duration(brief: Any) -> float:
        if isinstance(brief, dict):
            try:
                return float(brief.get("duration", 0) or 0)
            except (TypeError, ValueError):
                return 0.0
        return 0.0

    def route(self, message: str, brief: Any = None) -> RouteDecision:
        text = (message or "").lower()
        duration = self._duration(brief)
        best_id, best_score, evidence = "general", 0, []
        for wid, wf in self.workflows.items():
            if wid == "general":
                continue
            hits = [k for k in wf.get("keywords", []) if k.lower() in text]
            score = len(hits)
            cond = []
            min_d = wf.get("min_duration")
            if min_d is not None and duration >= float(min_d):
                score += 2
                cond.append(f"duration={duration:g}s >= {min_d:g}s")
            if score > best_score:
                best_id, best_score = wid, score
                evidence = [f"关键词命中: {', '.join(hits)}"] if hits else []
                evidence += [f"长度条件: {c}" for c in cond]
        wf = self.workflows.get(best_id, self.workflows["general"])
        return RouteDecision(
            workflow_id=best_id, name=wf.get("name", best_id), status="PASS",
            phases=list(wf.get("phases", [])), skills=list(wf.get("skills", [])),
            human_gates=list(wf.get("human_gates", [])),
            deliverables=list(wf.get("deliverables", [])),
            reason="；".join(evidence) if evidence else "无显式片型特征，进入通用创作路线",
            evidence=evidence or ["default_route:general"],
        )

    def list_workflows(self) -> list[dict[str, Any]]:
        return [{"id": wid, "name": w.get("name", wid), "phases": w.get("phases", []),
                 "skills": w.get("skills", []), "human_gates": w.get("human_gates", [])}
                for wid, w in self.workflows.items()]
