"""对话历史服务端持久化（清缓存/换浏览器后可恢复）+ 上游模型错误可读化。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

import app as app_module
import storage
from core.truth_state import Project
from provider import _explain_http_error


def test_chat_log_backfill_and_roundtrip(monkeypatch, tmp_path):
    """无 chat log 时从项目 outputs 回填历史交付；PUT/GET 往返一致；删项目联动清理。"""
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(storage, "CHATS_DIR", tmp_path / "chats")
    p = Project(id="T_CHAT_001", title="历史恢复测试")
    p.outputs.append({
        "status": "UNKNOWN",
        "text": json.dumps({"id": "candidate", "text": "一段历史交付"}, ensure_ascii=False),
        "steps": 1,
    })
    storage.save_project(p)
    client = TestClient(app_module.app)

    r = client.get("/api/projects/T_CHAT_001/chat/log")
    assert r.status_code == 200
    d = r.json()
    assert d["restored"] is True
    assert len(d["messages"]) == 1
    assert d["messages"][0]["restored_from_outputs"] is True
    assert "```json" in d["messages"][0]["text"]

    msgs = [
        {"seq": 1, "role": "user", "text": "历史要求"},
        {"seq": 2, "role": "ai", "text": "已记录"},
    ]
    assert client.put("/api/projects/T_CHAT_001/chat/log", json={"messages": msgs}).status_code == 200
    g = client.get("/api/projects/T_CHAT_001/chat/log").json()
    assert [m["text"] for m in g["messages"]] == ["历史要求", "已记录"]
    assert g["restored"] is False

    assert client.delete("/api/projects/T_CHAT_001").status_code == 200
    assert client.get("/api/projects/T_CHAT_001/chat/log").status_code == 404


def test_chat_log_preserves_string_seq(monkeypatch, tmp_path):
    """前端 msgSeq() 生成字符串序号时，PUT/GET 不得触发 int() ValueError 500。"""
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(storage, "CHATS_DIR", tmp_path / "chats")
    storage.save_project(Project(id="T_CHAT_002", title="字符串序号测试"))
    client = TestClient(app_module.app)
    msgs = [
        {"seq": "my2uexloa3uv", "role": "user", "text": "历史要求"},
        {"seq": "k8f3jp2q9wz1", "role": "ai", "text": "已记录"},
    ]
    w = client.put("/api/projects/T_CHAT_002/chat/log", json={"messages": msgs})
    assert w.status_code == 200, w.text
    g = client.get("/api/projects/T_CHAT_002/chat/log").json()
    assert [m["seq"] for m in g["messages"]] == ["my2uexloa3uv", "k8f3jp2q9wz1"]


def test_explain_http_error_403_carries_upstream_without_secret():
    body = json.dumps({
        "error": {
            "code": "forbidden",
            "message": "Model hy4-flash-free is not available on free credit",
        }
    })
    msg = _explain_http_error(403, body)
    assert "模型不可用或无访问权限（403）" in msg
    assert "not available on free credit" in msg
    assert "Bearer" not in msg
