"""M7 入口层测试：API / 持久化 / 前端 / 四态交付闭环。

依据：ADR-002、30 章 §20 API、§21 界面（L3 参考补充）。
纪律：Mock Provider 避免真实 LLM 限速；Mock 必须在报告中明确，不冒充实测。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app as app_module
from core.truth_state import Project
from provider import ModelResponse
from storage import PROJECTS_DIR, delete_project, export_project, load_project, save_project


# ---------------- Mock Provider（明确标记，非真实模型）----------------

class MockProvider:
    """测试替身：模拟主创作与 L2 审查两种返回，不发起任何网络请求。"""

    def __init__(self, *_args, **_kwargs):
        self.calls = 0

    def generate(self, messages, **kwargs):
        self.calls += 1
        if kwargs.get("json_mode"):
            return ModelResponse(
                text='{"issues":[],"unverified":[],"summary":"未发现"}',
                structured={"issues": [], "unverified": [], "summary": "未发现"},
                finish_reason="stop",
                model_id="MOCK",
            )
        return ModelResponse(
            text="## 雨中竹林\n古装女子立于竹林深处，雨丝斜落，目光锁定前方。",
            structured=None,
            finish_reason="stop",
            model_id="MOCK",
        )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app_module, "ModelProvider", MockProvider)
    with TestClient(app_module.app) as c:
        yield c


@pytest.fixture
def clean_projects():
    ids = []
    yield ids
    for pid in ids:
        delete_project(pid)


def test_health_no_key_leak(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert "key_configured" in data["llm"]
    assert "api_key" not in str(data)          # 绝不泄漏密钥
    assert "sk-" not in str(data)


def test_project_crud_and_roundtrip(client, clean_projects):
    r = client.post("/api/projects", json={"id": "TEST_CRUD", "title": "雨中竹林", "brief": {"duration": 20.0}})
    assert r.status_code == 201, r.text
    clean_projects.append("TEST_CRUD")

    got = client.get("/api/projects/TEST_CRUD").json()
    assert got["title"] == "雨中竹林"
    assert got["brief"]["duration"] == 20.0

    listed = client.get("/api/projects").json()
    assert any(p["id"] == "TEST_CRUD" for p in listed["projects"])

    exported = client.post("/api/projects/TEST_CRUD/export").json()
    assert exported["id"] == "TEST_CRUD"

    # 持久化往返（不经 API，直接走 storage）
    p = load_project("TEST_CRUD")
    assert p.title == "雨中竹林"
    assert save_project(p).exists()

    assert client.delete("/api/projects/TEST_CRUD").status_code == 200
    assert client.get("/api/projects/TEST_CRUD").status_code == 404


def test_storage_rejects_unsafe_id():
    from storage import _project_path
    for bad in ["../evil", "a/b", "a b", "", "x" * 65]:
        with pytest.raises(ValueError):
            _project_path(bad)


def test_storage_atomic_no_tmp_residue(clean_projects):
    pid = "TEST_ATOMIC"
    clean_projects.append(pid)
    p = Project(id=pid, title="原子写入")
    for i in range(3):
        save_project(p)
    assert not list(PROJECTS_DIR.glob("*.tmp")), "不应留下半截临时文件"


def test_chat_returns_four_state_report(client, clean_projects):
    client.post("/api/projects", json={"id": "TEST_CHAT", "title": "四态测试"})
    clean_projects.append("TEST_CHAT")

    r = client.post("/api/projects/TEST_CHAT/chat", json={
        "message": "一个雨中竹林的古装女子",
        "enable_l2": True,
        "output_mode": "execution",
    })
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] in {"PASS", "RISK", "UNKNOWN"}
    assert d["report"]["checks"], "必须附四态检查报告"
    assert d["l2_review"] is not None, "L2 默认启用，不得缺失"
    assert "不得宣称成片" in d["honest_note"], "必须有诚实声明"
    assert d["steps"] >= 1

    # 交付已落盘留痕（§6.2 可审计）
    stored = load_project("TEST_CHAT")
    assert len(stored.outputs) == 1


def test_chat_version_conflict(client, clean_projects):
    client.post("/api/projects", json={"id": "TEST_VER", "title": "版本冲突"})
    clean_projects.append("TEST_VER")
    r = client.post("/api/projects/TEST_VER/chat", json={
        "message": "测试", "base_version": "999"
    })
    assert r.status_code == 409
    assert "版本冲突" in r.json()["detail"]


def test_chat_empty_message(client, clean_projects):
    client.post("/api/projects", json={"id": "TEST_EMPTY", "title": "空消息"})
    clean_projects.append("TEST_EMPTY")
    r = client.post("/api/projects/TEST_EMPTY/chat", json={"message": "   "})
    assert r.status_code == 400


def test_validate_endpoint_is_program_only(client, clean_projects):
    client.post("/api/projects", json={"id": "TEST_VAL", "title": "L1校验"})
    clean_projects.append("TEST_VAL")
    r = client.post("/api/projects/TEST_VAL/validate", json={
        "candidate": {"id": "c1", "shots": []}
    })
    assert r.status_code == 200
    checks = r.json()["checks"]
    assert any(c["check"] == "quantity" for c in checks)
    assert any(c["check"] == "time_sum" for c in checks)


def test_frontend_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "CineMind AI" in r.text
    assert "项目事实" in r.text
    assert "api/projects" in r.text
