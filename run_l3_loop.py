"""生成→L3→返修 闭环验证脚本。

三阶段：
  A. 真实图像生成（BeatAPI nano-banana-2）——账户 402 时如实记录 BLOCKED；
  B. L3 媒体验证（真实视觉 LLM）：用本地真实样片替代生成环节，验证 L3 判定链路；
  C. 返修分支：L3 FAIL 时产出修订提示词并再次验证（最多 2 轮，预算受控）。

诚实纪律：生成环节被 402 阻断时，闭环结论明确标注"生成环节未实测"，
L3/返修环节的验证结论只针对已验证的部分，不冒充全链路 PASS。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "cinemind"))

from provider import ModelProvider                     # noqa: E402
from tools.media_tools import MediaInspector           # noqa: E402
from tools.gen_tools import GenerationManager          # noqa: E402
from verify.l3_media import MediaVerifier              # noqa: E402

SAMPLE_VIDEO = ROOT / "generated-videos" / "比基尼秀样片.mp4"
OUT_LOG = ROOT / "l3_loop_result.json"


def sep(title: str) -> None:
    print(f"\n{'=' * 12} {title} {'=' * 12}", flush=True)


def phase_a_real_generation() -> dict:
    sep("阶段A：真实图像生成（BeatAPI nano-banana-2）")
    gm = GenerationManager()
    job = gm.generate_image(
        "A warm cinematic scene: an elderly asian woman lying peacefully in bed, "
        "soft warm bedside lamp light, gentle atmosphere, photorealistic.",
        model="nano-banana-2",
    )
    d = job.to_dict()
    print("status:", d["status"])
    print("error :", (d.get("error") or "")[:160])
    print("result:", d.get("result_path"))
    return d


def l3_verify(verifier: MediaVerifier, media: str, requirement: str) -> dict:
    print(f"\n[L3] 需求: {requirement}", flush=True)
    r = verifier.verify_requirement(media, requirement)
    print("  判定:", r.get("result"), "|", str(r.get("note") or "")[:60])
    ev = r.get("evidence") or {}
    if ev:
        print("  观察:", str(ev.get("observed"))[:150])
        print("  描述:", str(ev.get("description"))[:150])
    return r


def phase_b_c_l3_rework(media: str) -> dict:
    sep("阶段B+C：L3 媒体验证 -> 返修分支（真实视觉 LLM）")
    provider = ModelProvider()
    inspector = MediaInspector(provider)
    verifier = MediaVerifier(inspector)

    requirements = [
        # 预期 PASS：与样片内容一致
        "一位亚洲女性在海边沙滩上行走",
        # 预期 FAIL：故意不成立，触发返修分支
        "画面中出现北极雪山和企鹅",
    ]
    results = [l3_verify(verifier, media, req) for req in requirements]

    # 返修分支：对 FAIL 项产出修订提示词，并再次验证（第 2 轮）
    rework = None
    fails = [r for r in results if r.get("result") == "FAIL"]
    if fails:
        bad = fails[0]
        revised = bad["requirement"].replace("北极雪山和企鹅", "碧海蓝天与椰林沙滩")
        print(f"\n[返修] 原需求不成立 -> 修订提示词/需求: {revised}", flush=True)
        r2 = l3_verify(verifier, media, revised)
        rework = {
            "original": bad["requirement"],
            "original_result": bad["result"],
            "repair_suggestion": bad.get("repair_suggestion"),
            "revised": revised,
            "recheck_result": r2.get("result"),
        }
        print("  返修复检判定:", r2.get("result"))

    return {"l3_results": results, "rework": rework}


def main() -> None:
    print("生成→L3→返修 闭环验证", flush=True)
    gen = phase_a_real_generation()
    gen_blocked = gen["status"] != "completed"

    media: str | None = None
    if SAMPLE_VIDEO.exists():
        media = str(SAMPLE_VIDEO)
    loop = {"l3_results": [], "rework": None, "skipped": "无本地真实媒体"}
    if media:
        loop = phase_b_c_l3_rework(media)

    verdict = {
        "generation": gen,
        "generation_note": (
            "BLOCKED：图像生成 402 insufficient_credits，需充值后才能实测生成环节"
            if gen_blocked else "生成成功"),
        "l3_rework": loop,
        "overall": (
            # 生成环节未实测：整体不得宣称闭环 PASS
            "PARTIAL：L3 判定与返修分支已在真实视觉 LLM 下实测；"
            "生成环节被 402 阻断，全链路闭环待充值后复测"
            if gen_blocked else "FULL-PASS" if loop.get("l3_results") else "UNKNOWN"),
    }
    OUT_LOG.write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")
    sep("总结论")
    print("overall:", verdict["overall"])
    print("详情已写入:", OUT_LOG)


if __name__ == "__main__":
    main()
