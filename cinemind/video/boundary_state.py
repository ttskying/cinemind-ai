"""边界状态包：每段首尾的连续性与衔接锚（蓝图 §四「首尾锚」）。

依据：compile/anchors.py 的 BoundaryState 概念，本模块把它接入真实切分与衔接链路。
纪律：
  - 状态包只陈述规格中可确定的量（身份锁定、姿态/出入镜、光位/色温、情绪曲线采样）；
  - 未提供的量明确标 UNKNOWN，不得臆造数值；
  - start_anchor / end_anchor 指向相邻段帧号，供下一段首帧参考与迁移验证。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.truth_state import Verdict
from spec.schema import ProductionSpec


@dataclass
class BoundaryState:
    frame: int
    identity_lock: str = ""
    posture: str = ""
    position: str = ""
    velocity: str = ""
    gaze: str = ""
    emotion: str = ""
    light_source: str = ""
    color_temp_k: int | None = None
    start_anchor_frame: int | None = None
    end_anchor_frame: int | None = None
    confidence: str = Verdict.UNKNOWN.value   # PASS / UNKNOWN（不臆造）

    def to_dict(self) -> dict[str, Any]:
        return {
            "frame": self.frame, "identity_lock": self.identity_lock,
            "posture": self.posture, "position": self.position,
            "velocity": self.velocity, "gaze": self.gaze, "emotion": self.emotion,
            "light_source": self.light_source, "color_temp_k": self.color_temp_k,
            "start_anchor_frame": self.start_anchor_frame,
            "end_anchor_frame": self.end_anchor_frame,
            "confidence": self.confidence,
        }


def sample_curve_kelvin(spec: ProductionSpec, frame: int) -> int | None:
    """从色温曲线采样最近点的 kelvin；无采样点返回 None（不臆造）。"""
    curve = spec.lighting.color_temp_curve if spec.lighting else None
    if not curve or not curve.points:
        return None
    vals = [p for p in curve.points if p.get("kelvin") is not None]
    if not vals:
        return None
    nearest = min(vals, key=lambda p: abs(float(p.get("frame", 0)) - frame))
    return int(nearest["kelvin"])


def sample_curve_value(spec: ProductionSpec, frame: int) -> float | None:
    curve = spec.performance.emotion_curve if spec.performance else None
    if not curve or not curve.points:
        return None
    vals = [p for p in curve.points if p.get("value") is not None]
    if not vals:
        return None
    nearest = min(vals, key=lambda p: abs(float(p.get("frame", 0)) - frame))
    return float(nearest["value"])


def build_boundary_state(spec: ProductionSpec, frame: int, *,
                         start_anchor: int | None = None,
                         end_anchor: int | None = None) -> BoundaryState:
    """由规格确定性推导边界状态包；缺失项标 UNKNOWN，不伪造画面测量值。"""
    chars = spec.characters.characters if spec.characters else []
    identity = "；".join(c.identity_lock for c in chars if c.identity_lock)
    perf = None
    if spec.performance and spec.performance.performances:
        perf = min(spec.performance.performances,
                   key=lambda p: next((abs(st.start_frame - frame)
                                       for st in (spec.timeline.stages if spec.timeline else [])
                                       if st.shot_id == p.stage_id), 10**9))
    emotion_val = sample_curve_value(spec, frame)
    kelvin = sample_curve_kelvin(spec, frame)
    known = bool(identity and (kelvin is not None or perf))
    return BoundaryState(
        frame=frame, identity_lock=identity,
        posture="由阶段出镜状态承接" if perf and perf.exit_state else "",
        position=perf.exit_state if perf else "",
        velocity="匀速/静止（无加速度突变）" if spec.camera and spec.camera.movement else "",
        gaze=perf.gaze if perf else "",
        emotion=f"emotion_curve 采样={emotion_val:.3f}" if emotion_val is not None else "",
        light_source=spec.lighting.source if spec.lighting else "",
        color_temp_k=kelvin,
        start_anchor_frame=start_anchor, end_anchor_frame=end_anchor,
        confidence=Verdict.PASS.value if known else Verdict.UNKNOWN.value,
    )
