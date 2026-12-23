"""显式 ffmpeg 合成脚本：帧对齐 / fps 归一 / 受控转场 / 音轨连续。

依据：蓝图 §四、§七 P1。
纪律：脚本本身是可审计可重放的产物，不用 -c copy 裸拼接；
      未传入真实片段时只生成脚本，不宣称已合成。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spec.schema import ProductionSpec
from video.segment_planner import Segment
from video.stitch_plan import StitchPlan

VALID_METHODS = {"cut", "swap", "match_cut", "motion_continue",
                 "identity_ref", "exposure_match", "stable_settle", "xfade"}


@dataclass
class CompositorScript:
    commands: list[list[str]] = field(default_factory=list)
    text: str = ""
    out_path: str = ""
    status: str = "script_only"

    def to_dict(self) -> dict[str, Any]:
        return {"commands": self.commands, "text": self.text,
                "out_path": self.out_path, "status": self.status}


class Compositor:
    def __init__(self, fps: float = 24.0):
        self.fps = fps

    def build_script(self, spec: ProductionSpec, segments: list[Segment],
                     stitch: StitchPlan, out_path: str,
                     segment_files: dict[str, str] | None = None) -> CompositorScript:
        """生成可重放脚本；segment_files 缺失时仍产出脚本（占位路径清晰可见）。"""
        files = segment_files or {}
        lines: list[str] = ["# CineMind 合成脚本（确定性生成，可审计可重放）",
                            f"# fps={self.fps} segments={len(segments)} "
                            f"seams={stitch.count if hasattr(stitch,'count') else len(stitch.seams)}"]
        commands: list[list[str]] = []
        inputs: list[str] = []
        for seg in segments:
            path = files.get(seg.segment_id, f"SEGMENT_{seg.segment_id}_MISSING.mp4")
            lines.append(f"# {seg.segment_id}: 帧 {seg.start_frame}-{seg.end_frame} "
                         f"({seg.start_sec:.3f}-{seg.end_sec:.3f}s) {seg.beat} | {seg.cut_reason}")
            inputs.append(f"-i {path}")
        filters: list[str] = []
        for idx, seg in enumerate(segments):
            # fps 归一 + 帧对齐（显式 trim/setpts，禁止 -c copy 造成时间戳跳变）
            filters.append(f"[{idx}:v]fps={self.fps},trim=start_frame=0:"
                           f"end_frame={seg.end_frame - seg.start_frame + 1},"
                           f"setpts=PTS-STARTPTS[v{idx}]")
        seam_by_index = {s.index: s for s in stitch.seams}
        chain = "v0"
        for i in range(1, len(segments)):
            seam = seam_by_index.get(i)
            method = seam.method if seam and seam.method in VALID_METHODS else "cut"
            if method == "xfade":
                filters.append(f"[{chain}][v{i}]xfade=transition=fade:duration=0.3"
                               f":offset=0[vx{i}]")
                chain = f"vx{i}"
            else:
                # 硬切 / 动作接动作 / 身份锚 / 曝光对齐：concat 帧级拼接，无渐变
                filters.append(f"[{chain}][v{i}]concat=n=2:v=1:a=0[vx{i}]")
                chain = f"vx{i}"
        lines.append("# filter_complex（帧对齐 + 受控转场，无融化/无隐式渐变）")
        lines.append("filter_complex=" + ";".join(filters))
        # 音轨：环境底噪连续，不重置不静音
        afilter = "".join(f"[{i}:a]" for i in range(len(segments))) + \
                  f"concat=n={len(segments)}:v=0:a=1[aout]"
        lines.append("audio_filter=" + afilter)
        cmd = ["ffmpeg", "-y"] + " ".join(inputs).split() + [
            "-filter_complex", ";".join(filters) + ";" + afilter,
            "-map", f"[{chain}]", "-map", "[aout]",
            "-r", str(self.fps), "-vsync", "cfr", out_path,
        ]
        commands.append(cmd)
        lines.append("command=" + " ".join(cmd))
        return CompositorScript(commands=commands, text="\n".join(lines) + "\n",
                                out_path=out_path, status="script_only")

    def write(self, script: CompositorScript, path: str | Path) -> str:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(script.text, encoding="utf-8")
        return str(p)

    def execute(self, script: CompositorScript) -> dict[str, Any]:
        """真实执行合成；片段占位路径存在时直接失败并如实报告，不伪造。"""
        import subprocess
        if not script.commands:
            return {"ok": False, "status": "UNKNOWN", "error": "无合成命令"}
        cmd = script.commands[0]
        missing = [a for a in cmd if "MISSING" in a]
        if missing:
            return {"ok": False, "status": "UNKNOWN",
                    "error": f"片段文件未提供，仅生成脚本：{missing}"}
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if proc.returncode != 0:
                return {"ok": False, "status": "FAIL", "error": proc.stderr[-600:]}
            return {"ok": True, "status": "PASS", "out_path": script.out_path}
        except Exception as exc:
            return {"ok": False, "status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}
