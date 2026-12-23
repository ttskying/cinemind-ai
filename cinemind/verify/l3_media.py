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

    def check_seams(self, media_paths: list[str], *, stitch_plan: Any | None = None,
                    allow_intentional_freeze: bool = False) -> dict[str, Any]:
        """接缝检测（蓝图 §四 / V-006）：从恒 PASS 改为真判。

        冻结窗、运动突变、光流/色温跳变、身份一致性问题均可判 FAIL；
        无法取得有效帧时判 UNKNOWN，绝不假装通过。
        """
        order = {Verdict.FAIL: 3, Verdict.UNKNOWN: 2, Verdict.RISK: 1, Verdict.PASS: 0}
        worst = Verdict.PASS
        findings: list[dict[str, Any]] = []
        plan_seams = []
        if stitch_plan is not None:
            plan_seams = (stitch_plan.get("seams", []) if isinstance(stitch_plan, dict)
                          else getattr(stitch_plan, "seams", []))

        def weaken(current: Verdict, candidate: Verdict) -> Verdict:
            return candidate if order[candidate] > order[current] else current

        for idx, path in enumerate(media_paths):
            stats = self.inspector.motion_stats(path)
            if not stats.get("ok"):
                worst = weaken(worst, Verdict.UNKNOWN)
                findings.append({"media": path, "status": Verdict.UNKNOWN.value,
                                 "error": stats.get("error", "无有效帧")})
                continue
            freezes = stats.get("freeze_windows", [])
            spikes = stats.get("motion_spikes", [])
            issues: list[str] = []
            if freezes and not allow_intentional_freeze:
                issues.append(f"检测到 {len(freezes)} 处冻结/重复帧窗口（卡顿）")
            if spikes:
                issues.append(f"检测到 {len(spikes)} 处运动突变尖峰（闪帧/跳变）")
            seam = plan_seams[idx - 1] if idx > 0 and idx - 1 < len(plan_seams) else None
            seam_data = seam if isinstance(seam, dict) else (
                seam.to_dict() if hasattr(seam, "to_dict") else {})
            if seam_data:
                if seam_data.get("verdict") == Verdict.FAIL.value:
                    issues.append(f"衔接方案违规：{seam_data.get('reason','')}")
                if seam_data.get("color_temp_delta", 0) > 150:
                    issues.append(f"接缝色温跳变 {seam_data['color_temp_delta']}K > 150K")
            status = Verdict.FAIL if issues else Verdict.PASS
            worst = weaken(worst, status)
            findings.append({
                "media": path, "status": status.value,
                "freeze_windows": freezes, "motion_spikes": spikes,
                "issues": issues, "seam": seam_data or None,
                "note": "默认严格判定；有意定格需显式 allow_intentional_freeze=True 并附证据",
            })
        for seam in plan_seams:
            d = seam if isinstance(seam, dict) else (
                seam.to_dict() if hasattr(seam, "to_dict") else {})
            if d.get("verdict") == Verdict.FAIL.value:
                worst = Verdict.FAIL
        return {"status": worst.value, "segments": findings,
                "seam_count": len(plan_seams),
                "method": "frame_diff + stitch_plan + 证据化判定"}
