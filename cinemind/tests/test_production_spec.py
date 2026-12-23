"""ADR-003 生产规格书全链路验收测试（蓝图 22 号 §七 P0/P1/P2）。

纪律：全部为确定性测试，不发起真实外部模型调用；真实模型冒烟需 CINEMIND_REAL_SMOKE=1。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as app_module
from compile.spec_compiler import compile_spec, list_dialects
from core.truth_state import Project
from craft import LIBRARY, MOOD_EXPANSION, detect_abstract_terms
from lab import ReferenceLab, check_reference_structure, run_regression
from lab.rule_injector import inject_into_messages
from routing import ModelRouter, RouteDecision
from spec.orchestrator import SpecOrchestrator
from spec.registry import REGISTRY, ModuleDefinition, missing_required_fields
from spec.schema import ProductionSpec
from verify.l3_media import MediaVerifier
from verify.lint import lint_draft, lint_spec
from verify.spec_auditor import audit_spec
from video import Compositor, SegmentPlanner, build_stitch_plan

ROOT = Path(__file__).resolve().parent.parent


def _project(duration: float = 10.0) -> Project:
    return Project(id="SPEC_TEST", title="规格测试",
                   brief={"duration": duration, "fps": 24})


def _dialect():
    from compile.spec_compiler import load_dialect
    return load_dialect("generic-zh")


# ---------- P0 ----------

def test_compile_deterministic_and_craft_expansion():
    spec = SpecOrchestrator().build_baseline_spec(_project(), "精美电影感的雨中竹林")
    results = [compile_spec(spec) for _ in range(3)]
    assert len({r.digest for r in results}) == 1
    assert results[0].prompt == results[1].prompt == results[2].prompt
    assert REGISTRY.module_presence(spec) == {k: True for k in REGISTRY.required_modules()}
    items = LIBRARY.expand("电影感")
    assert len(items) >= 8
    assert all(i.effect for i in items)
    assert detect_abstract_terms("电影感", craft_ids=[i.id for i in items])["status"] == "PASS"


def test_constitution_revised_and_adr_exists():
    text = (ROOT / "constitution.md").read_text(encoding="utf-8")
    assert "不受固定流程与固定模板约束" not in text
    assert "创作决策不受固定流程约束" in text and "12 模块骨架" in text
    assert (ROOT / "docs" / "adr" / "ADR-003-production-spec.md").exists()


def test_spec_gate_injections_fail_with_module():
    p = _project()
    base = SpecOrchestrator().build_baseline_spec(p, "老人去世，女孩魂体离体，天堂光梯重逢")
    cfg = _dialect()
    base_report = audit_spec(base, project=p, dialect=cfg,
                             prompt_length=len(compile_spec(base).prompt))
    assert base_report.status.value == "PASS"

    def inject(mut):
        s = copy.deepcopy(base)
        mut(s)
        return audit_spec(s, project=p, dialect=cfg,
                          prompt_length=len(compile_spec(s).prompt))

    cases = [
        (lambda s: setattr(s.negatives.pairs[0], "negative", ""), "risk_double_write"),
        (lambda s: setattr(s.timeline.stages[1], "start_frame", 121), "timeline_contiguous"),
        (lambda s: setattr(s.params, "declared_frames", 999), "frame_equation"),
        (lambda s: setattr(s.transitions.changes[0], "completion", "morph"), "completion_allowed"),
        (lambda s: setattr(s, "lighting", None), "module_completeness"),
        (lambda s: setattr(s.audio.music_curve, "curve_id", "other"), "curve_binding"),
    ]
    for mut, check in cases:
        r = inject(mut)
        assert r.status.value == "FAIL", check
        assert check in [c.check for c in r.checks if c.status.value == "FAIL"]


def test_field_completeness_and_abstract_word_detection():
    p = _project()
    base = SpecOrchestrator().build_baseline_spec(p, "画面精美有电影感")
    assert not missing_required_fields(base)
    s1 = copy.deepcopy(base)
    s1.camera.shot_size = ""
    s1.performance.performances[0].exit_state = ""
    r1 = audit_spec(s1, project=p, dialect=_dialect(),
                    prompt_length=len(compile_spec(s1).prompt))
    assert r1.status.value == "FAIL"
    assert "field_completeness" in [c.check for c in r1.checks if c.status.value == "FAIL"]

    s2 = copy.deepcopy(base)
    s2.art.space = "电影感 精美 大片感"
    s2.modules["craft_ids"] = []
    r2 = audit_spec(s2, project=p, dialect=_dialect(),
                    prompt_length=len(compile_spec(s2).prompt))
    assert "abstract_word_detection" in [c.check for c in r2.checks if c.status.value == "FAIL"]


# ---------- P1 ----------

def test_dp_segment_boundary_pack_and_stitch():
    p = _project(30.0)
    s = SpecOrchestrator().build_baseline_spec(p, "长视频切分与动量延续测试")
    planner = SegmentPlanner(max_segment_seconds=5.0)
    segs = planner.plan(s)
    summary = planner.summary(s)
    assert summary["coverage_complete"]
    assert summary["method"] == "dp_optimal_cut"
    assert all(seg.boundary and seg.boundary.color_temp_k is not None for seg in segs)
    assert all(seg.boundary.identity_lock for seg in segs)
    stitch = build_stitch_plan(s, segs)
    assert stitch.status == "PASS"
    methods = {x.method for x in stitch.seams}
    assert "motion_continue" in methods and "stable_settle" in methods
    assert any(x.momentum_vector.get("continuity") == "motion_continue" for x in stitch.seams)
    assert all(x.boundary_pack for x in stitch.seams)
    script = Compositor(fps=s.params.fps).build_script(s, segs, stitch, "data/output/f.mp4")
    assert "filter_complex=" in script.text
    assert "-c copy" not in script.text


def test_seams_true_judgment():
    class MockInspector:
        def __init__(self, stats): self.stats = stats
        def motion_stats(self, path): return self.stats

    bad = MediaVerifier(MockInspector({"ok": True, "freeze_windows": [{"start_frame": 10}],
                                      "motion_spikes": [{"frame": 20, "diff": 30}]}))
    assert bad.check_seams(["a.mp4"])["status"] == "FAIL"
    good = MediaVerifier(MockInspector({"ok": True, "freeze_windows": [],
                                       "motion_spikes": []}))
    assert good.check_seams(["a.mp4"])["status"] == "PASS"
    unknown = MediaVerifier(MockInspector({"ok": False, "error": "无有效帧"}))
    assert unknown.check_seams(["a.mp4"])["status"] == "UNKNOWN"


def test_reference_lab_structure_check_and_three_layers():
    p = _project()
    lab = ReferenceLab(p)
    ref = "固定12模块骨架，先锁全局，时间轴帧数=秒*帧率，色温曲线，负面词双写正向动作+负面词，切换而不是融化"
    r = lab.ingest(kind="text", text=ref)
    assert r["ok"]
    pipeline = lab.run_pipeline(r["asset"], new_story="雨中竹林的古装女子")
    assert "还原出原提示词" not in pipeline["honest"]
    assert pipeline["layers"]["inferred"]["structure_check"]["status"] in ("PASS", "FAIL", "UNKNOWN")
    assert pipeline["layers"]["observed"]["status"] == "PASS"
    assert pipeline["migration"]["status"] in ("PASS", "FAIL", "UNKNOWN")
    compiled = compile_spec(SpecOrchestrator().build_baseline_spec(p, "测试"))
    chk = check_reference_structure(compiled.prompt)
    assert chk["module_coverage"]["rate"] == 1.0
    assert chk["status"] == "PASS"


# ---------- P2 / 实时 lint / 路由 / 回归 ----------

def test_realtime_lint():
    p = _project()
    spec = SpecOrchestrator().build_baseline_spec(p, "精美电影感")
    r = lint_spec(spec, project=p)
    assert r["status"] == "PASS"
    assert not r["issues"]
    assert r["elapsed_ms"] < 1000
    bad = json.loads(spec.model_dump_json())
    bad["camera"]["angle"] = ""
    r2 = lint_draft(bad, project=p)
    assert r2["status"] == "FAIL"
    assert any(i["check"] == "field_completeness" and i["hint"] for i in r2["issues"])


def test_router_fallback_and_regression():
    class Primary:
        model_id = "mock-primary"
        def generate(self, messages, **kw): raise RuntimeError("429 限流")
    class Fallback:
        model_id = "mock-fallback"
        def generate(self, messages, **kw): return {"text": "ok"}
    router = ModelRouter(adapters={"beatapi": Primary(), "openai_compat": Fallback()})
    d = router.route("slot_fill", [{"role": "user", "content": "x"}])
    assert d.status == "PASS" and d.adapter == "openai_compat"
    assert d.attempts[0].status == "FAIL"
    reg = run_regression()
    assert reg["status"] == "PASS"
    assert all(c["reproducible_3x"] and c["frames"] == c["frames_expected"] for c in reg["cases"])


def test_module_registry_extensible():
    assert REGISTRY.register(ModuleDefinition("M13", "测试扩展", None))["ok"] is False
    assert REGISTRY.register(ModuleDefinition(
        "M13", "测试扩展", None, render_order=130, required_checks=("extra_check",)))["ok"] is True
    assert "M13" in REGISTRY.module_presence(ProductionSpec())
    assert REGISTRY.unregister("M13")["ok"] is True


def test_api_new_endpoints_and_frontend_no_placeholder():
    client = TestClient(app_module.app)
    pid = "SPEC_API_TEST"
    client.delete(f"/api/projects/{pid}")
    try:
        client.post("/api/projects", json={"id": pid, "title": "规格链路",
                                           "brief": {"duration": 10, "fps": 24}})
        d = client.post(f"/api/projects/{pid}/spec", json={"message": "精美电影感的长视频"}).json()
        assert d["status"] == "PASS" and d["compile"]["digest"]
        assert client.post(f"/api/projects/{pid}/spec",
                           json={"message": "精美电影感的长视频"}).json()["compile"]["digest"] == d["compile"]["digest"]
        bad = copy.deepcopy(d["spec"])
        bad["negatives"]["pairs"][0]["negative"] = ""
        r = client.post(f"/api/projects/{pid}/lint", json={"spec": bad})
        assert r.status_code == 200 and r.json()["status"] == "FAIL"
        r = client.post(f"/api/projects/{pid}/audit", json={"spec": bad})
        assert r.json()["status"] == "FAIL"
        st = client.post(f"/api/projects/{pid}/stitch", json={"max_segment_seconds": 3}).json()
        assert st["segments"]["coverage_complete"] and "filter_complex=" in st["script"]["text"]
        ref = client.post(f"/api/projects/{pid}/references", json={
            "kind": "text", "text": "固定12模块骨架 时间轴 帧数 色温曲线 负面词双写 切换", "analyze": True}).json()
        assert ref["ok"] and "pipeline" in ref
        assert client.get("/api/craft").status_code == 200
        assert client.post("/api/regression").json()["status"] == "PASS"
        assert client.get("/api/routing").status_code == 200
        assert client.post("/api/feedback", json={"item_ids": ["L-001"], "score": 0.8,
                                                  "case_id": "t1", "verdict": "PASS"}).status_code == 200
        html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        assert "参考素材上传将在后续版本接入" not in html
        assert "/api/projects/" in html and "/api/regression" in html
    finally:
        client.delete(f"/api/projects/{pid}")
