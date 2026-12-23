"""长视频切分策略：DP 最优选切点 + 边界状态包（蓝图 §四、§三 L6）。

依据：用户诊断「longvideo.ts：DP 选切点 + 边界状态包 + 动量延续/稳定收束 + ffmpeg 脚本」。
纪律：
  - 候选切点只取语义边界（stage 边界）、动作完成点（变化四元组锚帧）与均匀网格点；
  - 动态规划最小化代价：跨语义边界惩罚 + 时长偏离惩罚 - 动作完成点奖励；
  - 每段携带 BoundaryState（姿态/位置/速度/视线/情绪/光位/色温/身份锚）；
  - 切分结果帧数连续覆盖 [0, frames-1]，无空隙无越界。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spec.schema import ProductionSpec
from video.boundary_state import BoundaryState, build_boundary_state


@dataclass
class Segment:
    segment_id: str
    start_frame: int
    end_frame: int
    start_sec: float
    end_sec: float
    beat: str = ""
    overlap_frames: int = 0
    cut_reason: str = ""
    stage_id: str = ""
    dp_cost: float = 0.0
    boundary: BoundaryState | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id, "start_frame": self.start_frame,
            "end_frame": self.end_frame, "start_sec": round(self.start_sec, 3),
            "end_sec": round(self.end_sec, 3), "beat": self.beat,
            "overlap_frames": self.overlap_frames, "cut_reason": self.cut_reason,
            "stage_id": self.stage_id, "dp_cost": round(self.dp_cost, 3),
            "boundary": self.boundary.to_dict() if self.boundary else None,
        }


class SegmentPlanner:
    def __init__(self, max_segment_seconds: float = 5.0, overlap_frames: int = 2,
                 min_segment_seconds: float = 0.8):
        self.max_segment_seconds = max_segment_seconds
        self.overlap_frames = overlap_frames
        self.min_segment_seconds = min_segment_seconds

    def candidate_frames(self, spec: ProductionSpec, fps: float,
                         max_frames: int) -> list[int]:
        """生成合法候选切点：0、frames、语义边界、动作完成点、均匀网格。"""
        frames = spec.params.frames if spec.params else 0
        if frames <= 0:
            return []
        pts = {0, frames}
        stage_bounds: set[int] = {0, frames}
        if spec.timeline:
            for st in spec.timeline.stages:
                pts.add(st.start_frame)
                pts.add(min(frames, st.end_frame + 1))
                stage_bounds.add(st.start_frame)
                stage_bounds.add(min(frames, st.end_frame + 1))
        anchors: set[int] = set()
        if spec.transitions:
            for c in spec.transitions.changes:
                for f in c.anchor_frames:
                    if 0 <= f <= frames:
                        pts.add(f)
                        anchors.add(f)
        step = max(1, max_frames // 3)
        pts.update(range(0, frames + 1, step))
        self._stage_bounds = stage_bounds
        self._anchors = anchors
        return sorted(p for p in pts if 0 <= p <= frames)

    def _edge_cost(self, a: int, b: int, ideal: float) -> float:
        """段 [a,b) 的代价：越短越接近上限越好；跨越语义边界重罚；锚帧奖励。"""
        length = b - a
        cost = 12.0 * abs(length - ideal) / max(1.0, ideal)
        interior = set(range(a + 1, b))
        crosses = len(interior & self._stage_bounds)
        cost += 60.0 * crosses
        if b in self._anchors:
            cost -= 15.0
        if a in self._anchors:
            cost -= 5.0
        return cost

    def dp_plan(self, spec: ProductionSpec) -> list[tuple[int, int, float]]:
        """动态规划求全局最优切分，返回 [(start, end, cost), ...]。"""
        if spec.params is None or spec.timeline is None:
            return []
        fps = spec.params.fps
        frames = spec.params.frames
        max_frames = max(1, int(self.max_segment_seconds * fps))
        min_frames = max(1, min(max_frames, int(self.min_segment_seconds * fps)))
        nodes = self.candidate_frames(spec, fps, max_frames)
        if not nodes or nodes[0] != 0 or nodes[-1] != frames:
            return []
        ideal = float(max_frames)
        dp: dict[int, float] = {0: 0.0}
        prev: dict[int, int] = {}
        for j in nodes[1:]:
            best: float | None = None
            best_i = -1
            for i in nodes:
                if i >= j or i not in dp:
                    continue
                length = j - i
                if not (min_frames <= length <= max_frames):
                    continue
                cand = dp[i] + self._edge_cost(i, j, ideal)
                if best is None or cand < best:
                    best, best_i = cand, i
            if best is not None:
                dp[j] = best
                prev[j] = best_i
        if frames not in dp:
            return []  # 无可行路径，交由 plan() 确定性降级
        path: list[int] = []
        cur = frames
        while cur != 0:
            path.append(cur)
            cur = prev[cur]
        path.append(0)
        path.reverse()
        edges = []
        for a, b in zip(path, path[1:]):
            edges.append((a, b, self._edge_cost(a, b, ideal)))
        return edges

    def plan(self, spec: ProductionSpec) -> list[Segment]:
        if spec.params is None or spec.timeline is None:
            return []
        fps = spec.params.fps
        edges = self.dp_plan(spec)
        if not edges:
            # 确定性降级：帧上限内均分，保证覆盖完整
            max_frames = max(1, int(self.max_segment_seconds * fps))
            total = spec.params.frames
            n = max(1, (total + max_frames - 1) // max_frames)
            edges = [(i * total // n, (i + 1) * total // n, 0.0) for i in range(n)]
        stages = sorted(spec.timeline.stages, key=lambda s: s.start_frame)
        changes = {c.stage_id: c for c in (spec.transitions.changes if spec.transitions else [])}
        out: list[Segment] = []
        for i, (start, end, cost) in enumerate(edges):
            stage = next((st for st in stages if st.start_frame <= start <= st.end_frame), stages[0])
            c = changes.get(stage.shot_id)
            reasons = [f"DP 选切点(代价={cost:.1f})"]
            if start in getattr(self, "_stage_bounds", set()):
                reasons.append("语义/阶段边界")
            if start in getattr(self, "_anchors", set()):
                reasons.append("动作完成点锚帧")
            if c and c.completion:
                reasons.append(f"完成方式={c.completion}")
            if end - start < int(self.max_segment_seconds * fps):
                reasons.append("时长上限/动作完成点约束")
            seg = Segment(
                segment_id=f"seg_{len(out)+1:03d}", start_frame=start, end_frame=end - 1,
                start_sec=start / fps, end_sec=end / fps,
                beat=f"{stage.beat}" + (f"#{i+1}" if len(edges) > len(stages) else ""),
                overlap_frames=(self.overlap_frames if out else 0),
                cut_reason="；".join(reasons), stage_id=stage.shot_id, dp_cost=cost,
            )
            out.append(seg)
        # 边界状态包：每段携带首尾锚 + 姿态/位置/速度/视线/情绪/光位/色温
        identity = "；".join(c.identity_lock for c in
                            (spec.characters.characters if spec.characters else []))
        for idx, seg in enumerate(out):
            prev_end = out[idx - 1].end_frame if idx > 0 else None
            next_start = out[idx + 1].start_frame if idx + 1 < len(out) else None
            seg.boundary = build_boundary_state(
                spec, seg.start_frame,
                start_anchor=prev_end if prev_end is not None else seg.start_frame,
                end_anchor=seg.end_frame,
            )
            seg.boundary.identity_lock = identity or seg.boundary.identity_lock
            if next_start is not None:
                seg.boundary.end_anchor_frame = next_start
        return out

    def summary(self, spec: ProductionSpec) -> dict[str, Any]:
        segs = self.plan(spec)
        frames = spec.params.frames if spec.params else 0
        covered = sum(s.end_frame - s.start_frame + 1 for s in segs)
        contiguous = all(a.end_frame + 1 == b.start_frame for a, b in zip(segs, segs[1:]))
        return {
            "segments": [s.to_dict() for s in segs], "count": len(segs),
            "frames_expected": frames, "frames_covered": covered,
            "coverage_complete": covered == frames and contiguous,
            "overlap_policy": self.overlap_frames,
            "max_segment_seconds": self.max_segment_seconds,
            "method": "dp_optimal_cut",
            "total_dp_cost": round(sum(s.dp_cost for s in segs), 3),
        }
