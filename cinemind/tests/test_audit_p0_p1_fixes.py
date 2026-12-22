"""审计 P0/P1 修复的链路级回归测试（明确标注 Mock，不冒充实测）。

覆盖：
  - ISSUE-002 UNKNOWN 不聚合为 PASS
  - ISSUE-003 工具写入与交付一次事务落盘
  - ISSUE-010 write_event 历史留痕
  - ISSUE-012 版本令牌随 facts/events 变化（409 生效）
  - P1 经验库持久化 + validated 经验注入上下文 + search_experience 真实召回
  - P1 DeltaEngine 原地提交 + apply_delta 工具越界回滚
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.truth_state import Fact, InfoType, Project, Verdict  # noqa: E402
from core.validate import CheckResult, ValidationReport  # noqa: E402
import storage  # noqa: E402
from tools.registry import ToolRegistry  # noqa: E402
from memory.experience import Experience, ExperienceStore, ExpStatus  # noqa: E402
from core.delta import DeltaEngine  # noqa: E402
from agent import assemble_context  # noqa: E402


@pytest.fixture
def isolated_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    return tmp_path


def test_unknown_never_aggregates_to_pass():
    """ISSUE-002：UNKNOWN 不得转 PASS（验收红线）。"""
    report = ValidationReport(project_id="P", candidate_id="C", checks=[
        CheckResult(check="time_sum", status=Verdict.UNKNOWN),
        CheckResult(check="quantity", status=Verdict.PASS),
    ])
    assert report.status is Verdict.UNKNOWN
    report.checks.append(CheckResult(check="ref_valid", status=Verdict.FAIL))
    assert report.status is Verdict.FAIL


def test_tool_write_and_delivery_persist_together(isolated_projects):
    """ISSUE-003：工具写入的 facts 随交付落盘，不被覆盖。"""
    proj = Project(id="P_AUDIT", title="落盘事务", brief={"logline": "测试"})
    storage.save_project(proj)
    loaded = storage.load_project("P_AUDIT")
    reg = ToolRegistry(loaded)
    reg.execute("write_fact", {
        "subject": "配角", "value": "白发老者", "type": "CREATED", "source": "ai",
    })
    storage.append_delivery(loaded, {"status": "UNKNOWN", "text": "..."})
    on_disk = storage.load_project("P_AUDIT")
    assert [f.subject for f in on_disk.facts] == ["配角"]
    assert len(on_disk.outputs) == 1


def test_write_event_records_history(isolated_projects):
    """ISSUE-010：write_event 与其他写工具一样记历史。"""
    proj = Project(id="P_EV", title="事件留痕", brief={"logline": "测试"})
    reg = ToolRegistry(proj)
    assert len(proj.history) == 0
    reg.execute("write_event", {
        "id": "ev_1", "start": 0.0, "end": 2.0, "actor": "女主", "action": "入场",
    })
    assert len(proj.history) == 1
    assert proj.history[-1].trigger == "tool:write_event"


def test_version_token_changes_with_facts(isolated_projects):
    """ISSUE-012：历史条数不变时，facts 变化也应使版本令牌变化。"""
    from app import _current_version
    proj = Project(id="P_VER", title="版本", brief={"logline": "测试"})
    v0 = _current_version(proj)
    proj.facts.append(Fact(id="f_ver", subject="主角", value="林", type=InfoType.FACT, source="user", locked=True))
    assert _current_version(proj) != v0


def test_experience_persistence_and_chinese_recall(tmp_path):
    """P1：经验库持久化 + jieba 中文分词召回 + 仅 validated 注入。"""
    path = tmp_path / "experiences.json"
    store = ExperienceStore(path=path)
    exp = Experience(
        id="exp_001", title="长视频双锚点",
        problem="长视频人物漂移", method="固定锚点与动态锚点双约束",
        applicable=["长视频", "分镜"], status=ExpStatus.VALIDATED,
        test_count=3, success_count=3, tags=["连续性"],
    )
    store.propose(exp)
    store.confirm("exp_001")
    store.validate("exp_001")

    reloaded = ExperienceStore(path=path)
    hits = reloaded.search("长视频分镜连续性")
    assert [h.id for h in hits] == ["exp_001"]

    # 工具链真实召回（不再固定返回空）
    proj = Project(id="P_EXP", title="经验", brief={"logline": "测试"})
    reg = ToolRegistry(proj, experience_store=reloaded)
    res = reg.execute("search_experience", {"query": "长视频分镜连续性"})
    assert res["result"][0]["id"] == "exp_001"

    # candidate 级经验不得进入上下文
    draft = Experience(id="exp_002", title="未验证经验", problem="测试", method="不应注入")
    store.propose(draft)
    msgs = assemble_context(proj, "长视频分镜连续性", experiences=store.search("长视频分镜连续性"))
    assert "长视频双锚点" in msgs[0]["content"]
    assert "未验证经验" not in msgs[0]["content"]


def test_delta_engine_in_place_commit_and_scope_guard():
    """P1：DeltaEngine 原地提交外部引用；越界修改抛异常且不污染原对象。"""
    from core.delta import Op
    proj = Project(id="P_DELTA", title="增量", brief={"logline": "测试"})
    proj.facts.append(Fact(id="f_001", subject="主角", value="甲", type=InfoType.FACT, source="user", locked=True))
    proj.facts.append(Fact(id="f_002", subject="场景", value="竹林", type=InfoType.CREATED, source="ai"))
    eng = DeltaEngine(proj)
    result = eng.apply([Op(op="replace", target="场景", value="雨夜竹林", source="ai")])
    assert "facts.场景" in result["changed"]
    # 外部持有的 proj 必须看到变更与历史
    assert next(f for f in proj.facts if f.subject == "场景").value == "雨夜竹林"
    assert len(proj.history) == 1

    # locked 事实禁止非用户覆盖
    with pytest.raises(Exception):
        eng.apply([Op(op="replace", target="主角", value="乙", source="ai")])
    assert next(f for f in proj.facts if f.subject == "主角").value == "甲"


def test_sanitize_structured_entities_tolerance():
    """真实冒烟修复：模型把 entities 填成描述文本时，容错清洗为计数 1。"""
    from agent import _sanitize_structured
    from core.validate import Candidate
    payload = {
        "id": "candidate", "text": "方案",
        "shots": [
            {"id": "s1", "start": 0, "end": 3, "track": "main",
             "entities": {"竹林": "前景密竹，挂雨", "雨": 1}, "refs": []},
            {"id": "s2", "start": 3, "end": 6, "track": "main",
             "entities": {"主角": 1}, "refs": []},
        ],
        "facts": [], "events": [], "state_changes": [], "params": {},
    }
    cand = Candidate.model_validate(_sanitize_structured(payload))
    assert len(cand.shots) == 2
    assert cand.shots[0].entities == {"竹林": 1, "雨": 1}


def test_apply_delta_tool_registered_and_enforces_guard():
    """P1：apply_delta 工具已进入业务工具链并执行差异保护。"""
    proj = Project(id="P_TOOL", title="工具", brief={"logline": "测试"})
    proj.facts.append(Fact(id="f_001", subject="主角", value="甲", type=InfoType.FACT, source="user", locked=True))
    reg = ToolRegistry(proj)
    names = {t["function"]["name"] for t in reg.openai_tools()}
    assert "apply_delta" in names
    assert "search_experience" in names
    with pytest.raises(Exception):
        reg.execute("apply_delta", {"ops": [
            {"op": "replace", "target": "主角", "value": "乙", "source": "ai"}
        ]})
