"""M8 修复测试：超时与限速状态丢失。

对应故障：创作请求返回 502 "The read operation timed out"。
根因：①timeout=60s 太短；②每次 new ModelProvider 导致限速状态丢失。
本测试用 Mock 验证修复逻辑，明确标记非真实网络调用。
"""

from __future__ import annotations

import httpx
import pytest

import provider as provider_module
from config import Settings
from provider import ModelProvider, RateLimiter


def test_timeout_config_default_180():
    """超时配置默认 180s（容纳 reasoning 长创作）。"""
    s = Settings.from_env()
    assert s.llm_timeout_seconds == 180, s.llm_timeout_seconds


def test_timeout_config_reads_env(monkeypatch):
    """超时可从环境变量覆盖。"""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "240")
    assert Settings.from_env().llm_timeout_seconds == 240


def test_rate_limiter_shared_same_endpoint():
    """关键修复：同一 endpoint 的两个 provider 共享同一限速器实例。"""
    RateLimiter._registry.clear()
    s = Settings.from_env()
    p1 = ModelProvider(s)
    p2 = ModelProvider(s)
    assert p1.limiter is p2.limiter, "限速器未跨实例共享，连续请求会撞 429"


def test_rate_limiter_different_endpoint_separate():
    """不同 endpoint 使用不同限速器（避免误共享）。"""
    RateLimiter._registry.clear()
    s1 = Settings.from_env()
    s2 = Settings(
        llm_base_url="https://other.example.com/v1",
        llm_api_key=s1.llm_api_key,
        llm_model=s1.llm_model,
        rate_limit_rpm=s1.rate_limit_rpm,
        retry_after_seconds=s1.retry_after_seconds,
    )
    p1 = ModelProvider(s1)
    p2 = ModelProvider(s2)
    assert p1.limiter is not p2.limiter


def test_read_timeout_raises_clear_chinese_error(monkeypatch):
    """ReadTimeout 穷尽重试后抛清晰中文错误，不裸传英文超时。"""
    RateLimiter._registry.clear()
    s = Settings.from_env()
    p = ModelProvider(s)

    def boom(*_a, **_k):
        raise httpx.ReadTimeout("The read operation timed out")

    monkeypatch.setattr(p, "_client", type("C", (), {"post": boom})())
    # 限速器等待置空，避免测试等 60s
    monkeypatch.setattr(p.limiter, "wait", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="模型响应超时"):
        p._post({"model": "x", "messages": []})


def test_read_timeout_retries_within_budget(monkeypatch):
    """ReadTimeout 在预算内重试（验证有限重试而非无限）。"""
    RateLimiter._registry.clear()
    s = Settings.from_env()
    p = ModelProvider(s)
    calls = {"n": 0}

    def flaky(*_a, **_k):
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}]},
            request=httpx.Request("POST", "https://example.com/chat/completions"),
        )

    monkeypatch.setattr(p, "_client", type("C", (), {"post": flaky})())
    monkeypatch.setattr(p.limiter, "wait", lambda *a, **k: None)
    data = p._post({"model": "x", "messages": []})
    assert calls["n"] == 3, calls["n"]
    assert data["choices"][0]["message"]["content"] == "ok"


def test_provider_uses_configured_timeout(monkeypatch):
    """provider 的 httpx client 使用配置的超时值。"""
    RateLimiter._registry.clear()
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "200")
    s = Settings.from_env()
    p = ModelProvider(s)
    assert p._client.timeout.read == 200, p._client.timeout.read
