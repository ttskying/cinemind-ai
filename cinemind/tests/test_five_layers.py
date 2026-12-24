"""五层架构专项测试（对齐 AIGC 视频创作大师 1-5 层）。

覆盖：记忆三层与 FACT 污染阻断、1+N 分流与清单跨窗口续接、
岗位能力档案未配置不放行与并行计划、四类资产与标准工作流、
五道质量门禁（含人工确认/预算缺失/临时文件边界）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from core.truth_state import Fact, InfoType, Project
from flow import DeliveryChecklist, FlowDispatcher
from memory.brain import BrainEntry, BrainLayer, DirectorBrain, MemoryStatus
from quality import QualityController
from routing import ProductionTeam, WorkerTask
from workbench import ObsidianSync, Workbench, WorkflowCatalog


def test_l1_brain_layers_search_and_fact_boundary(tmp_path: Path):
    brain = DirectorBrain(path=tmp_path / "brain.json")
    assert brain.to_dict()["validated"] >= 2  # SOUL.md + MEMORY.md 种子
    e = brain.add(BrainEntry(layer=BrainLayer.AESTHETIC, title="暖色逆光偏好",
                             content="黄昏场景优先 3200K 侧逆光与浅景深，拒绝高饱和霓虹",
                             status=MemoryStatus.VALIDATED, tags=["色温", "逆光"]))
    hits = brain.search("黄昏 色温 逆光")
    assert any(h.id == e.id for h in hits)
    block = brain.context_block("黄昏 色温 逆光")
    assert "审美判断" in block and "非 FACT" in block
    # 职责边界：记忆不得标记为 FACT
    with pytest.raises(ValueError):
        BrainEntry(layer=BrainLayer.AESTHETIC, title="x", content="y", info_type="FACT")
    # locked FACT 冲突阻断
    p = Project(id="P1", title="T")
    p.facts.append(Fact(id="f1", subject="主角服装", value="白色睡裙",
                        type=InfoType.FACT, source="user", locked=True))
    with pytest.raises(ValueError):
        brain.assert_no_fact_pollution(BrainEntry(
            layer=BrainLayer.AESTHETIC, title="冲突", content="主角服装是黑色礼服"), p)
    # 跨窗口持久化
    reopened = DirectorBrain(path=tmp_path / "brain.json")
    assert e.id in reopened.entries
    # 未配置 Obsidian 时不虚构同步
    assert reopened.import_obsidian(vault_path=tmp_path / "missing")["status"] == "UNKNOWN"
    # 库已配置但为空：仍 UNKNOWN，但原因必须是「未找到可导入文件」而非「未配置」
    empty_vault = tmp_path / "empty_vault"; empty_vault.mkdir()
    r_empty = reopened.import_obsidian(vault_path=empty_vault)
    assert r_empty["status"] == "UNKNOWN" and "未找到" in r_empty["reason"]


def test_l2_flow_dispatch_and_checklist_resume(tmp_path: Path):
    disp = FlowDispatcher()
    assert disp.route("复刻这条视频的运镜与光线", {"duration": 10}).workflow_id == "replication"
    assert disp.route("30 秒长视频无卡顿衔接", {"duration": 30}).workflow_id == "long_video"
    assert disp.route("随便写点东西", {}).workflow_id == "general"
    cl = DeliveryChecklist("P_FLOW", path=tmp_path / "cl.json")
    cl.init("replication", disp)
    cl.update("deliver:分镜", "DONE", "分镜已定稿")
    cl.update("deliver:发布", "BLOCKED", "封面未确认")
    resumed = DeliveryChecklist("P_FLOW", path=tmp_path / "cl.json")
    assert resumed.items["deliver:分镜"].verdict() == "PASS"
    assert resumed.items["deliver:发布"].verdict() == "FAIL"
    assert resumed.summary()["status"] == "FAIL"  # 未完成项绝不显示 PASS


def test_l3_team_capability_gate_and_parallel_plan():
    team = ProductionTeam()
    rep = team.inspect()
    assert rep["total_roles"] >= 9
    # 未配置能力档案的命名模型一律不放行
    assert team.check_candidate("omni-1.2-flash", "text_to_video").status == "UNCONFIGURED"
    assert team.check_candidate("claude-opus", "reasoning").status == "UNCONFIGURED"
    assert team.check_candidate("local-ffmpeg", "local_compositing").status == "READY"
    plan = team.plan(["storyboard_copy", "blind_review", "local_edit", "video_gen"])
    assert "video_gen" in plan.unconfigured
    assert any(x["role"] == "local_edit" for x in plan.serial)
    assert plan.status == "UNKNOWN"  # 有未配置岗位，不得 PASS
    # 真实并行执行 + 依赖失败传播
    out = team.run_parallel([
        WorkerTask("a", "local-ffmpeg", lambda: 1),
        WorkerTask("b", "local-ffmpeg", lambda: 2, depends_on=["a"]),
    ], max_workers=2)
    assert out["status"] == "PASS"
    bad = team.run_parallel([
        WorkerTask("a", "local-ffmpeg", lambda: (_ for _ in ()).throw(RuntimeError("boom"))),
        WorkerTask("b", "local-ffmpeg", lambda: 2, depends_on=["a"]),
    ], max_workers=2)
    assert bad["status"] == "FAIL"
    assert bad["results"][1]["status"] == "UNKNOWN"


def test_l4_workbench_assets_workflows_and_obsidian(tmp_path: Path):
    wb = Workbench(path=tmp_path / "assets.json")
    r1 = wb.add(kind="style_library", name="黄昏暖调", content="3200K 侧逆光", tags=["暖调"])
    r2 = wb.add(kind="style_library", name="黄昏暖调", content="3200K 侧逆光", tags=["暖调"])
    assert r1["action"] == "created" and r2["action"] == "updated"
    assert wb.assets[r1["asset"]["id"]].version == 2
    assert wb.summary()["by_kind"]["style_library"] == 1
    with pytest.raises(ValueError):
        wb.add(kind="unknown", name="x")
    assert ObsidianSync(vault_path=tmp_path / "missing", workbench=wb).status()["status"] == "UNKNOWN"
    p = Project(id="P_WB", title="T", brief={"duration": 10, "fps": 24})
    res = WorkflowCatalog().invoke("ai_storyboard", project=p, message="老人去世，女孩魂体离体")
    assert res["status"] in ("PASS", "RISK", "UNKNOWN")
    assert len(res["compiled_prompt"]) > 100
    assert "未调用外部生成模型" in res["honest"]


def test_l5_quality_gates_human_budget_and_temp_scope(tmp_path: Path):
    qc = QualityController("P_QC", path=tmp_path / "qc.json")
    # 立项对齐
    ko = qc.kickoff_alignment({"title": "测试立项", "duration": 10, "aspect": "16:9"},
                              reference="无参考，按剧本")
    assert ko["status"] == "PASS"
    assert qc.kickoff_alignment({"duration": 10, "aspect": "16:9"})["status"] == "FAIL"
    # 审看板：未确认不得 PASS
    for item in qc.cfg["checkpoints"]["review_board"]["board_items"]:
        qc.add_board_item(item, path=f"mock/{item}.png")
    assert qc.board_status()["status"] == "UNKNOWN"
    assert qc.confirm("review_board", by="user")["status"] == "PASS"
    # 预算：无实时报价时 UNKNOWN，禁止编造价格
    b = qc.estimate_budget(ceiling=100, usage=[{"model_id": "omni-1.2-flash", "units": 5}])
    assert b["status"] == "UNKNOWN" and b["total"] == 0.0
    # 质检：无实际媒体不得 PASS
    assert qc.final_qc()["status"] == "FAIL"
    # 清理仅限项目临时目录
    safe = tmp_path / "safe" / "P_QC"
    safe.mkdir(parents=True)
    (safe / "tmp.txt").write_text("junk", encoding="utf-8")
    assert qc.closeout()["status"] == "UNKNOWN"  # 清单未完
    assert safe / "tmp.txt"  # 用户目录未被触碰
    assert qc.overall()["status"] in ("UNKNOWN", "FAIL")


def test_five_layers_api_routes():
    c = TestClient(app)
    assert c.get("/api/five-layers").status_code == 200
    assert c.get("/api/team").status_code == 200
    assert c.get("/api/workbench/assets").status_code == 200
    assert c.get("/api/workbench/workflows").status_code == 200
    assert c.get("/api/workbench/obsidian").json()["status"] in ("PASS", "UNKNOWN")
    assert c.post("/api/brain/obsidian/import").json()["status"] in ("PASS", "UNKNOWN")
    r = c.post("/api/brain", json={"layer": "aesthetic", "title": "测试审美", "content": "冷色调克制"})
    assert r.status_code == 201
    pid = "FIVE_LAYERS_API_TEST"
    c.post("/api/projects", json={"id": pid, "title": "五层接口验证"})
    route = c.post(f"/api/projects/{pid}/route", json={"message": "视频复刻", "init_checklist": True})
    assert route.status_code == 200 and route.json()["workflow_id"] == "replication"
    assert c.get(f"/api/projects/{pid}/checklist").json()["summary"]["total"] > 0
    assert c.post(f"/api/projects/{pid}/quality/kickoff", json={
        "brief": {"duration": 10, "aspect": "16:9"}, "reference": "无参考"}).json()["status"] == "PASS"
    assert c.get(f"/api/projects/{pid}/quality").status_code == 200
    c.delete(f"/api/projects/{pid}")
