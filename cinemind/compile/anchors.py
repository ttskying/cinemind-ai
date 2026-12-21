"""长视频双锚点：固定锚点 + 动态锚点 + 边界状态包。

依据：收敛版 §10.2 双锚点机制、30 章规格书 §13.3/§13.4。
纪律：
  - 固定锚点来自用户确认资产，动态锚点来自上一段已验收实际状态；
  - 不能只继承最后一帧（错误会累积）；
  - 身份错误拒绝继承，先修复；运动断裂走接缝区重生成。

追溯：R052 双锚点分离 / R053 边界状态包 / R054 身份错误拒绝继承。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from core.truth_state import Project, Verdict


@dataclass
class BoundaryState:
    """片段交接的边界状态包（§13.4）。"""

    segment_id: str
    end_frame: int
    fps: float = 24.0
    characters: dict[str, Any] = field(default_factory=dict)
    camera: dict[str, Any] = field(default_factory=dict)
    environment: dict[str, Any] = field(default_factory=dict)
    pending_events: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    confidence: dict[str, str] = field(default_factory=dict)  # observed / inferred / unknown

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id, "end_frame": self.end_frame, "fps": self.fps,
            "characters": self.characters, "camera": self.camera,
            "environment": self.environment, "pending_events": self.pending_events,
            "evidence": self.evidence, "confidence": self.confidence,
        }


class AnchorManager:
    """固定锚点 + 动态锚点管理。"""

    def __init__(self, project: Project):
        self.project = project
        self.fixed: dict[str, Any] = {}       # 用户确认资产：身份/五官/发型/服装/道具/场景
        self.dynamic: dict[str, Any] = {}     # 上一段实际状态：姿态/位置/速度/情绪/损坏
        self.boundaries: list[BoundaryState] = []
        self._extract_fixed()

    def _extract_fixed(self) -> None:
        """从 locked FACT 提取固定锚点（用户确认，不可漂移）。"""
        for f in self.project.facts:
            if f.is_authoritative():
                self.fixed[f.subject] = f.value

    def set_dynamic(self, key: str, value: Any, *, source: str = "observed") -> None:
        """设置动态锚点，标注来源（observed/inferred）。"""
        self.dynamic[key] = {"value": value, "source": source}

    def add_boundary(self, boundary: BoundaryState) -> None:
        """记录片段尾部边界状态，供下一段继承。"""
        self.boundaries.append(boundary)

    def build_segment_input(self, next_goal: str) -> dict[str, Any]:
        """下一段生成输入 = 固定锚点 + 上一段动态锚点 + 剧情目标 + 尾部参考。"""
        last = self.boundaries[-1] if self.boundaries else None
        return {
            "fixed_anchors": copy.deepcopy(self.fixed),
            "dynamic_anchors": copy.deepcopy(self.dynamic),
            "previous_boundary": last.to_dict() if last else None,
            "tail_visual_ref": last.evidence if last else [],
            "next_goal": next_goal,
            "note": "固定身份与动态动作分别继承，禁止只继承最后一帧",
        }

    def check_identity(self, observed: dict[str, Any]) -> dict[str, Any]:
        """生成后与固定锚点比对：身份错误拒绝继承，先修复。"""
        violations = []
        for key, expected in self.fixed.items():
            if key in observed and observed[key] != expected:
                violations.append({"anchor": key, "expected": expected,
                                   "observed": observed[key]})
        return {
            "status": Verdict.FAIL.value if violations else Verdict.PASS.value,
            "violations": violations,
            "action": "身份错误：拒绝继承，先修复" if violations else "可继承",
        }

    def check_motion_continuity(self, boundary: BoundaryState,
                                next_start: dict[str, Any]) -> dict[str, Any]:
        """运动断裂检测：位置/速度/动作阶段差异过大则标记接缝重生成。"""
        issues = []
        for name, prev in boundary.characters.items():
            cur = next_start.get(name, {})
            if prev.get("motion", {}).get("direction") != cur.get("motion", {}).get("direction"):
                issues.append(f"{name} 运动方向不连续")
            if prev.get("gaze") != cur.get("gaze"):
                issues.append(f"{name} 视线目标突变")
        return {
            "status": Verdict.RISK.value if issues else Verdict.PASS.value,
            "issues": issues,
            "action": "运动断裂：接缝区重生成或调整分段" if issues else "连续",
        }
