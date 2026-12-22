"""真实 LLM 冒烟验证：json_mode+tools 兼容性、候选 JSON 结构符合率、L1 真实校验。

运行：python real_smoke.py
说明：消耗真实模型配额（1 RPM），单次创作可能需 1-3 分钟；结果写入 data/projects。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "cinemind"))

from agent import Agent  # noqa: E402
from core.truth_state import Project  # noqa: E402
from provider import ModelProvider  # noqa: E402


class RecordingProvider(ModelProvider):
    """记录每次真实响应，不改变行为。"""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.log: list[dict] = []

    def generate(self, messages, **kwargs):
        resp = super().generate(messages, **kwargs)
        entry = {
            "json_mode": kwargs.get("json_mode", False),
            "has_tools": bool(kwargs.get("tools")),
            "finish_reason": resp.finish_reason,
            "text_len": len(resp.text or ""),
            "structured_type": type(resp.structured).__name__ if resp.structured is not None else None,
            "structured_keys": list(resp.structured.keys()) if isinstance(resp.structured, dict) else None,
            "has_tool_calls": resp.has_tool_calls,
            "tool_call_names": [c.get("name") for c in (resp.tool_calls or [])],
            "text_head": (resp.text or "")[:200],
        }
        # 解析诊断：直接验证 structured 能否被 Candidate 解析，失败则打印原因
        if resp.structured is not None:
            from agent import _sanitize_structured
            from core.validate import Candidate
            try:
                cand = Candidate.model_validate(_sanitize_structured(resp.structured))
                entry["candidate_parse"] = "OK"
                entry["candidate_shots"] = len(cand.shots)
                entry["candidate_facts"] = len(cand.facts)
                entry["candidate_events"] = len(cand.events)
            except Exception as exc:  # noqa: BLE001
                entry["candidate_parse"] = f"FAIL: {exc}"
            Path("real_smoke_structured.json").write_text(
                json.dumps(resp.structured, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log.append(entry)
        print("[RESP]", json.dumps(entry, ensure_ascii=False), flush=True)
        return resp


async def main() -> int:
    project = Project(
        id="SMOKE_REAL_001",
        title="真实冒烟-雨中竹林",
        brief={"logline": "雨中竹林的古装女子，30秒短片", "duration": 30},
    )
    provider = RecordingProvider()
    agent = Agent(provider, project, enable_l2=False)
    delivery = await agent.run("一个雨中竹林的古装女子，给出分镜方案", task_type="create")

    print("\n=== DELIVERY ===")
    print("status:", delivery.status.value)
    print("steps:", delivery.steps)
    print("tool_calls:", delivery.tool_calls_made)
    print("honest_note:", delivery.honest_note)
    if delivery.report:
        print("checks:")
        for c in delivery.report.get("checks", []):
            print(f"  - {c.get('requirement')}: {c.get('status')} | {str(c.get('evidence'))[:90]}")
    print("text_head:", (delivery.text or "")[:300])

    print("\n=== SUMMARY ===")
    n = len(provider.log)
    ok_json = sum(1 for x in provider.log if x["structured_type"] is not None)
    print(f"llm_calls={n} structured_responses={ok_json}")
    print("finish_reasons:", [x["finish_reason"] for x in provider.log])
    print("any_tool_calls:", any(x["has_tool_calls"] for x in provider.log))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
