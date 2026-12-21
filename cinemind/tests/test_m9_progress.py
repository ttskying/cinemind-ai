"""M9 进度显示测试：真实阶段追踪 + 逐秒限速回报 + API 轮询。

Mock/纯逻辑测试，明确标记非真实网络调用。
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import app as app_module
import progress as progress_mod
from progress import Progress, STAGES, begin, get, snapshot
from provider import RateLimiter, ModelResponse


class _MockProvider:
    def __init__(self, *_a, **_k):
        pass

    def generate(self, messages, **kwargs):
        return ModelResponse(text="ok", finish_reason="stop", model_id="MOCK")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app_module, "ModelProvider", _MockProvider)
    with TestClient(app_module.app) as c:
        yield c


def test_progress_initial_state():
    p = Progress("p1")
    d = p.to_dict()
    assert d["stage"] == "queued"
    assert d["status"] == "running"
    assert d["elapsed"] >= 0


def test_progress_stage_updates():
    p = Progress("p1")
    p.update("llm", steps=1, llm_calls=2, detail="生成中")
    d = p.to_dict()
    assert d["stage"] == "llm"
    assert d["label"] == STAGES["llm"][0]
    assert d["steps"] == 1 and d["llm_calls"] == 2
    assert d["detail"] == "生成中"


def test_progress_wait_countdown():
    p = Progress("p1")
    p.mark_wait(45.6)
    d = p.to_dict()
    assert d["stage"] == "limit_wait"
    assert d["wait_remaining"] == 45.6
    assert "等待令牌恢复" in d["detail"]
    # 非等待阶段会清空倒计时
    p.update("l1")
    assert p.to_dict()["wait_remaining"] == 0.0


def test_progress_finish_and_fail():
    p = Progress("p1")
    p.finish("完成：PASS")
    assert p.to_dict()["status"] == "done"
    assert p.to_dict()["note"] == "完成：PASS"
    p2 = Progress("p2")
    p2.fail("超时")
    assert p2.to_dict()["status"] == "error"


def test_registry_isolated_by_project():
    p1 = begin("proj_a")
    p2 = begin("proj_b")
    p1.update("l2")
    assert get("proj_a").stage == "l2"
    assert get("proj_b").stage == "queued"
    assert snapshot("proj_a")["stage"] == "l2"


def test_rate_limiter_ticks_during_wait():
    """限速等待期间逐秒回调（用极短 interval 加速测试）。"""
    ticks = []
    rl = RateLimiter(120, 1)  # interval = 0.5s
    rl.wait()  # 首次调用初始化 _last（此前为 0，now-0 已远超间隔，不触发等待）
    rl.wait(on_tick=lambda r: ticks.append(r))  # 第二次调用进入等待窗口
    assert len(ticks) >= 1, "限速等待应触发逐秒回报"
    assert ticks[-1] == 0.0, "最后一次回报应为 0"


def test_progress_api(client, monkeypatch):
    """API 暴露真实进度；无任务返回 idle。"""
    r = client.get("/api/progress/NOT_STARTED_PROJECT")
    assert r.status_code == 200
    assert r.json()["status"] == "idle"

    # 手动登记一个进度，验证接口读注册表
    prog = begin("API_TEST")
    prog.update("llm", steps=1, llm_calls=1)
    r = client.get("/api/progress/API_TEST")
    assert r.status_code == 200
    assert r.json()["stage"] == "llm"
    assert r.json()["steps"] == 1
