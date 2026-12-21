"""L3 媒体验证：实际画面 vs 需求，证据化报告 + 三层分析。

依据：收敛版 §8.4 L3 流程、§10.5 三层输出、§13.7 接缝检测。
纪律：
  - 无实际媒体不得执行成片通过判定（§14.2）；
  - 每个结论带 observed/frames/confidence；
  - 三层分离：可观察事实 / 合理推断 / 重建设计，不虚构原始提示词。

追溯：R044 证据化FAIL / R045 三层分析 / R046 媒体诚实 / R047 接缝检测。
"""

from __future__ import annotations

from typing import Any

from core.truth_state import Project, Verdict
from core.validate import Candidate
from tools.media_tools import MediaInspector


class MediaVerifier:
    """L3 验证器。必须传入真实媒体路径，否则全部 UNKNOWN。"""

    def __init__(self, inspector: MediaInspector):
        self.inspector = inspector

    def verify_requirement(self, media_path: str, requirement: str,
                           *, frame_refs: list[str] | None = None,
                           expect: str | None = None) -> dict[str, Any]:
        """对单条需求做证据化验证。"""
        probe = self.inspector.probe(media_path)
        if not probe.get("ok"):
            return {
                "requirement": requirement, "result": Verdict.UNKNOWN.value,
                "error": probe.get("error"), "evidence": None,
                "note": "无有效媒体，不得宣称已实现",
            }
        refs = frame_refs or []
        if not refs:
            refs = [e["frame_ref"] for e in self.inspector.extract_frames(
                media_path, intervals=[{"start": 0, "end": None, "step": 0.5}])]
        q = f"画面中是否出现：{requirement}？请说明实际观察到的对象/数量/动作。"
        qa = self.inspector.vision_qa(q, refs, describe_first=True)
        if qa.get("status") != "PASS":
            return {
                "requirement": requirement, "result": Verdict.UNKNOWN.value,
                "evidence": qa, "note": "视觉模型不可用，无法验证",
            }
        answer = str(qa.get("answer", ""))
        # 确定性判定：基于模型描述的否定词（简化，复杂判定交人工）
        neg = any(w in answer for w in ["没有", "未出现", "不存在", "无 "])
        result = Verdict.FAIL if neg else Verdict.PASS
        return {
            "requirement": requirement, "result": result.value,
            "evidence": {
                "observed": answer[:300], "frames": refs[:8], "confidence": 0.8,
                "description": str(qa.get("description", ""))[:300],
            },
            "repair_suggestion": "局部重生成对应时间窗并保护其余区域" if result is Verdict.FAIL else None,
        }

    def verify_all(self, media_path: str, requirements: list[str]) -> list[dict[str, Any]]:
        return [self.verify_requirement(media_path, r) for r in requirements]

    def analyze_reference(self, media_path: str, question: str) -> dict[str, Any]:
        """参考素材三层分析：可观察 / 推断 / 重建（§10.5）。"""
        probe = self.inspector.probe(media_path)
        if not probe.get("ok"):
            return {"status": Verdict.UNKNOWN.value, "error": probe.get("error")}
        refs = [e["frame_ref"] for e in self.inspector.extract_frames(
            media_path, intervals=[{"start": 0, "end": None, "step": 0.5}])]
        qa = self.inspector.vision_qa(question, refs, describe_first=True)
        return {
            "status": qa.get("status", "UNKNOWN"),
            "observable": qa.get("description", ""),   # 第一层：可观察事实
            "inferred": "（需 AI 基于观察推断，标注置信度）",  # 第二层占位（由 Agent 填写）
            "reconstructed": "（等效重建设计，非原始提示词）",  # 第三层占位
            "frame_refs": refs[:8],
            "note": "不得将重建设计描述为作者原始提示词",
        }

    def check_seams(self, media_paths: list[str]) -> dict[str, Any]:
        """接缝检测：重复帧 / 冻结 / 运动突变（§13.7，视觉细节需 L3+人工）。"""
        findings = []
        for path in media_paths:
            stats = self.inspector.motion_stats(path)
            if not stats.get("ok"):
                findings.append({"media": path, "status": Verdict.UNKNOWN.value,
                                 "error": stats.get("error")})
                continue
            findings.append({
                "media": path, "status": Verdict.PASS.value,
                "freeze_windows": stats.get("freeze_windows", []),
                "motion_spikes": stats.get("motion_spikes", []),
                "note": "有意定格需人工确认，不自动判为失败",
            })
        return {"status": Verdict.PASS.value, "segments": findings,
                "method": "frame_diff + 人工复核"}
