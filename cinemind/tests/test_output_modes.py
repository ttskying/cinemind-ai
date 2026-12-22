"""三版本输出模式测试（M1.8 落地验证）。

验证：execution / director / concise 三种模式的提示词约束与交付标签真实生效，
不再只是存储一个 output_mode 字符串。Mock Provider，非真实模型。
"""
from __future__ import annotations

import pytest

import agent as agent_module
from agent import Agent, OUTPUT_MODE_GUIDES
from core.truth_state import Project, Verdict
from provider import ModelResponse


class ModeMockProvider:
    def __init__(self, *_a, **_k):
        self.seen_messages: list[list[dict]] = []

    def generate(self, messages, **kwargs):
        self.seen_messages.append(messages)
        return ModelResponse(
            text='{"id":"candidate","text":"【执行清单】0-3s 雨中竹林","shots":[],"facts":[],"events":[],"state_changes":[],"params":{}}',
            structured={"id": "candidate", "text": "【执行清单】0-3s 雨中竹林",
                        "shots": [], "facts": [], "events": [], "state_changes": [], "params": {}},
            finish_reason="stop",
            model_id="MOCK",
        )


@pytest.fixture
def project():
    p = Project(id="P_MODE", title="三版本测试")
    return p


def test_three_modes_have_distinct_guides():
    assert set(OUTPUT_MODE_GUIDES) == {"execution", "director", "concise"}
    assert len(set(OUTPUT_MODE_GUIDES.values())) == 3
    assert "禁止创作阐释" in OUTPUT_MODE_GUIDES["execution"]
    assert "为什么这样拍" in OUTPUT_MODE_GUIDES["director"]
    assert "400 字以内" in OUTPUT_MODE_GUIDES["concise"]


@pytest.mark.parametrize("mode", ["execution", "director", "concise"])
def test_agent_injects_mode_guide_and_tags_delivery(project, mode):
    import asyncio
    provider = ModeMockProvider()
    ag = Agent(provider, project, enable_l2=False)
    d = asyncio.run(ag.run("雨中竹林古装女子", output_mode=mode))
    assert d.output_mode == mode
    assert d.to_dict()["output_mode"] == mode
    assert d.status in (Verdict.PASS, Verdict.UNKNOWN)
    # 模式约束确实进入发给模型的消息
    joined = "\n".join(str(m.get("content")) for m in provider.seen_messages[0])
    assert OUTPUT_MODE_GUIDES[mode] in joined


def test_unknown_mode_rejected(project):
    import asyncio
    ag = Agent(ModeMockProvider(), project, enable_l2=False)
    with pytest.raises(ValueError, match="未知输出模式"):
        asyncio.run(ag.run("测试", output_mode="invalid"))
