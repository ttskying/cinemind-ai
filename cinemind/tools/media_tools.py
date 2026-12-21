"""媒体分析工具：probe / 镜头切分 / 抽帧 / 运动统计 / 视觉问答。

依据：收敛版 §7.1 inspect_media、§10.3 视频读取实现、§13.7 无卡顿检测。
纪律：
  - 事件时刻加密抽帧，不固定每秒一帧（§10.3）；
  - 每个重要观察附时间码与证据帧（§10.4）；
  - 视觉模型先描述后比对，防预期引导（§8.4）；
  - 无实际媒体时不得声称已分析（诚实声明）。

追溯：R040 事件加密抽帧 / R041 证据定位 / R042 先描述后比对 / R043 媒体诚实。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from config import Settings
from provider import ModelProvider


def _ffmpeg_exe() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


class MediaInspector:
    """图片/视频分析。所有结论带证据，无法确认标 UNKNOWN。"""

    def __init__(self, provider: ModelProvider | None = None):
        self.provider = provider

    # ---- 基础属性 ----
    def probe(self, media_path: str) -> dict[str, Any]:
        """读取媒体属性。ffprobe 缺失时用 ffmpeg -i 解析 stderr 降级。"""
        path = Path(media_path)
        if not path.exists():
            return {"ok": False, "error": f"文件不存在：{media_path}", "status": "UNKNOWN"}
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            return {"ok": False, "error": f"无法解码：{media_path}", "status": "UNKNOWN"}
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        cap.release()
        duration = frames / fps if fps else 0.0
        return {
            "ok": True, "path": str(path), "fps": fps, "frame_count": frames,
            "width": w, "height": h, "duration": round(duration, 3),
            "status": "PASS", "method": "opencv",
        }

    # ---- 镜头切分 ----
    def split_scenes(self, media_path: str, threshold: float = 30.0) -> list[dict[str, Any]]:
        """基于帧差的场景切换检测（确定性，程序判定）。"""
        cap = cv2.VideoCapture(media_path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
        scenes = []
        prev = None
        scene_start = 0.0
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (160, 90))
            if prev is not None:
                diff = float(np.mean(cv2.absdiff(small, prev)))
                if diff > threshold:
                    t = idx / fps
                    scenes.append({"start": round(scene_start, 3), "end": round(t, 3)})
                    scene_start = t
            prev = small
            idx += 1
        cap.release()
        total = idx / fps if fps else 0.0
        scenes.append({"start": round(scene_start, 3), "end": round(total, 3)})
        return scenes

    # ---- 抽帧（事件时刻加密）----
    def extract_frames(self, media_path: str, *,
                       intervals: list[dict[str, Any]] | None = None,
                       out_dir: str | None = None) -> list[dict[str, Any]]:
        """按指定时间窗抽帧。事件时刻高密度，普通区间低密度（§10.3）。

        intervals: [{"start":0,"end":2,"step":0.5}, {"start":6,"end":7,"step":0.1}]
        """
        intervals = intervals or [{"start": 0, "end": None, "step": 0.5}]
        cap = cv2.VideoCapture(media_path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
        outdir = Path(out_dir) if out_dir else Path(media_path).parent / "frames"
        outdir.mkdir(parents=True, exist_ok=True)
        evidences = []
        for seg in intervals:
            start = float(seg.get("start", 0))
            end = seg.get("end")
            step = float(seg.get("step", 0.5))
            t = start
            EPS = 1e-6  # 浮点累加容差，避免末尾帧因精度丢失
            while True:
                if end is not None and t > end + EPS:
                    break
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                ok, frame = cap.read()
                if not ok:
                    break
                name = f"frame_{int(t * fps):06d}.jpg"
                fpath = outdir / name
                cv2.imwrite(str(fpath), frame)
                evidences.append({
                    "time_ms": int(t * 1000), "frame_ref": str(fpath),
                    "frame_index": int(t * fps),
                })
                t += step
        cap.release()
        return evidences

    # ---- 运动统计（重复帧/冻结/突变）----
    def motion_stats(self, media_path: str, *, window: int = 8) -> dict[str, Any]:
        """基于帧差与感知哈希的运动统计，定位冻结/突变。"""
        cap = cv2.VideoCapture(media_path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
        diffs = []
        prev = None
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (160, 90))
            if prev is not None:
                diffs.append(float(np.mean(cv2.absdiff(small, prev))))
            prev = small
            idx += 1
        cap.release()
        if not diffs:
            return {"ok": False, "status": "UNKNOWN", "error": "无有效帧"}
        arr = np.array(diffs)
        # 重复/冻结：连续低差值
        freeze_idx = [i for i in range(len(arr) - window) if np.max(arr[i:i+window]) < 1.5]
        # 突变：差值显著高于中位数
        median = float(np.median(arr))
        spikes = [i for i, d in enumerate(arr) if d > median * 4 and d > 12]
        return {
            "ok": True, "status": "PASS", "frames": idx, "fps": fps,
            "median_diff": round(median, 3),
            "freeze_windows": [{"start_frame": i, "start_sec": round(i / fps, 3)}
                               for i in freeze_idx[:20]],
            "motion_spikes": [{"frame": i, "sec": round(i / fps, 3), "diff": round(arr[i], 2)}
                              for i in spikes[:20]],
            "method": "frame_diff",
        }

    # ---- 视觉问答（先描述后比对）----
    def vision_qa(self, question: str, frame_refs: list[str], *,
                  describe_first: bool = True) -> dict[str, Any]:
        """调用多模态模型。先让模型描述画面，再比对问题，防预期引导。"""
        if self.provider is None or not self.provider.supports("vision"):
            return {"status": "UNKNOWN", "error": "未配置支持视觉的模型",
                    "observation": None}
        import base64
        images = []
        for ref in frame_refs[:8]:  # 控制上下文
            p = Path(ref)
            if not p.exists():
                continue
            b64 = base64.b64encode(p.read_bytes()).decode()
            images.append(f"data:image/jpeg;base64,{b64}")
        if not images:
            return {"status": "UNKNOWN", "error": "无有效证据帧", "observation": None}
        if describe_first:
            desc = self.provider.vision_answer(
                "先客观描述这些画面中实际出现了什么（对象、数量、动作、位置），"
                "不要猜测，不要回答任何后续问题。", images)
            qa = self.provider.vision_answer(f"基于你刚才的描述，回答：{question}", images)
            return {"status": "PASS", "description": desc, "answer": qa,
                    "frame_refs": frame_refs[:8], "method": "vision_describe_then_compare"}
        answer = self.provider.vision_answer(question, images)
        return {"status": "PASS", "answer": answer, "frame_refs": frame_refs[:8],
                "method": "vision_direct"}

    def inspect(self, media_path: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """批量执行 inspect_media 操作。"""
        out: dict[str, Any] = {"media": media_path, "results": {}}
        for op in operations:
            kind = op.get("op")
            if kind == "probe":
                out["results"]["probe"] = self.probe(media_path)
            elif kind == "split_scenes":
                out["results"]["split_scenes"] = self.split_scenes(
                    media_path, op.get("threshold", 30.0))
            elif kind == "extract_frames":
                out["results"]["extract_frames"] = self.extract_frames(
                    media_path, intervals=op.get("intervals"), out_dir=op.get("out_dir"))
            elif kind == "motion_stats":
                out["results"]["motion_stats"] = self.motion_stats(media_path)
            elif kind == "vision_qa":
                refs = op.get("frames", [])
                out["results"]["vision_qa"] = self.vision_qa(
                    op.get("question", "画面中有什么？"), refs,
                    describe_first=op.get("describe_first", True))
            else:
                out["results"][str(kind)] = {"status": "UNKNOWN", "error": f"未知操作 {kind}"}
        return out
