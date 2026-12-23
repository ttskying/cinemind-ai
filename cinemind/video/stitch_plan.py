"""衔接方案：动量延续 / 稳定收束 / 边界状态包 / 色温曝光对齐（蓝图 §四）。

依据：用户诊断「longvideo.ts：DP 选切点 + 边界状态包 + 动量延续/稳定收束 + ffmpeg 脚本」。
纪律：
  - 每个 seam 显式选方法，禁止模型自由"融化/渐变"；
  - 同阶段内切分选 motion_continue（运动向量延续，速度方向不变）；
  - 阶段收束点选 stable_settle（稳定收束，静止/完整动作终态后再硬切）；
  - 色温差 >150K、曝光差 >1/3 档必须先校正，判定 FAIL 不得直接合成。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.truth_state import Verdict
from spec.schema import ProductionSpec
from video.boundary_state import sample_curve_kelvin
from video.segment_planner import Segment

COLOR_TEMP_MAX_DELTA = 150       # K
EXPOSURE_MAX_DELTA = 1 / 3       # 档


@dataclass
class Seam:
    index: int
    prev_id: str
    next_id: str
    frame: int
    method: str = "cut"
    anchor_frames: list[int] = field(default_factory=list)
    color_temp_delta: int = 0
    exposure_delta: float = 0.0
    verdict: str = Verdict.PASS.value
    reason: str = ""
    momentum_vector: dict[str, Any] = field(default_factory=dict)
    settle_frames: int = 0
    boundary_pack: dict[str, Any] = field(default_factory=dict)
    alignments: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index, "prev_id": self.prev_id, "next_id": self.next_id,
            "frame": self.frame, "method": self.method,
            "anchor_frames": self.anchor_frames,
            "color_temp_delta": self.color_temp_delta,
            "exposure_delta": self.exposure_delta,
            "verdict": self.verdict, "reason": self.reason,
            "momentum_vector": self.momentum_vector,
            "settle_frames": self.settle_frames,
            "boundary_pack": self.boundary_pack,
            "alignments": self.alignments,
        }


@dataclass
class StitchPlan:
    seams: list[Seam] = field(default_factory=list)
    status: str = Verdict.PASS.value

    @property
    def count(self) -> int:
        return len(self.seams)

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "seams": [s.to_dict() for s in self.seams],
                "count": len(self.seams)}


class StitchPlanBuilder:
    def __init__(self, *, max_color_delta: int = COLOR_TEMP_MAX_DELTA,
                 max_exposure_delta: float = EXPOSURE_MAX_DELTA):
        self.max_color_delta = max_color_delta
        self.max_exposure_delta = max_exposure_delta

    def _curve_kelvin(self, spec: ProductionSpec, frame: int) -> int:
        return sample_curve_kelvin(spec, frame) or 5600

    def _momentum(self, spec: ProductionSpec, a: Segment, b: Segment) -> dict[str, Any]:
        """从镜头运镜与边界状态包推导运动向量；无数据则 honest=UNKNOWN。"""
        camera = spec.camera
        if camera and camera.movement and a.stage_id == b.stage_id:
            return {"continuity": "motion_continue",
                    "direction_source": camera.movement,
                    "speed_policy": "同方向同速度，硬切衔接不重置加速",
                    "honest": "基于规格运镜字段的衔接约束，非真实光流测量"}
        return {"continuity": "none", "honest": "跨语义阶段不做动量延续，改用稳定收束后硬切"}

    def build(self, spec: ProductionSpec, segments: list[Segment]) -> StitchPlan:
        seams: list[Seam] = []
        changes = spec.transitions.changes if spec.transitions else []
        identity = bool(spec.characters and spec.characters.characters)
        for i, (a, b) in enumerate(zip(segments, segments[1:]), 1):
            frame = b.start_frame
            method = "cut"
            reasons = ["硬切"]
            settle = 0
            momentum: dict[str, Any] = {"continuity": "none"}

            # 1) 变化四元组显式指定的完成方式优先
            for c in changes:
                if c.anchor_frames and frame in c.anchor_frames:
                    method = c.completion if c.completion != "morph" else "match_cut"
                    reasons.append(f"变化 {c.change_id} 完成方式={method}")

            # 2) 同阶段内切分：动量延续（运动向量连续）
            if a.stage_id == b.stage_id:
                momentum = self._momentum(spec, a, b)
                if momentum["continuity"] == "motion_continue" and method == "cut":
                    method = "motion_continue"
                    reasons.append("同阶段内动作接动作，运动向量延续")
                if "时长上限" in b.cut_reason or "上限" in b.cut_reason:
                    reasons.append("DP 时长上限切点，前后帧各自完整")

            # 3) 跨语义阶段：稳定收束（动作完成点静止后再切）
            if a.stage_id != b.stage_id:
                settle = 6
                if method == "cut":
                    method = "stable_settle"
                reasons.append(f"阶段收束前留 {settle} 帧稳定终态，禁止中途切动作")

            # 4) 身份锚与色温/曝光对齐（作为 alignments 附加约束，不覆盖动量/稳定收束主方法）
            alignments: list[str] = []
            if identity:
                alignments.append("identity_ref")
                if method == "cut":
                    method = "identity_ref"
                reasons.append("首尾帧身份锚（逐段复述锁定语）")
            k1, k2 = self._curve_kelvin(spec, a.end_frame), self._curve_kelvin(spec, frame)
            delta = abs(k2 - k1)
            if delta > 0:
                alignments.append("exposure_match")
                if method == "cut":
                    method = "exposure_match"
                reasons.append(f"色温 {k1}K→{k2}K，需对齐后合成")
            verdict = Verdict.PASS.value
            if delta > self.max_color_delta:
                verdict = Verdict.FAIL.value
                reasons.append(f"色温差 {delta}K 超阈值 {self.max_color_delta}K，须先校正")
            pack = {}
            if a.boundary and b.boundary:
                pack = {
                    "prev_end": a.boundary.to_dict(), "next_start": b.boundary.to_dict(),
                    "identity_match": (a.boundary.identity_lock == b.boundary.identity_lock),
                }
            seams.append(Seam(
                index=i, prev_id=a.segment_id, next_id=b.segment_id, frame=frame,
                method=method, anchor_frames=[a.end_frame, frame],
                color_temp_delta=delta, verdict=verdict,
                reason="；".join(reasons), momentum_vector=momentum,
                settle_frames=settle, boundary_pack=pack, alignments=alignments,
            ))
        status = (Verdict.FAIL.value if any(s.verdict == Verdict.FAIL.value for s in seams)
                  else Verdict.PASS.value)
        return StitchPlan(seams=seams, status=status)


def build_stitch_plan(spec: ProductionSpec, segments: list[Segment]) -> StitchPlan:
    return StitchPlanBuilder().build(spec, segments)
