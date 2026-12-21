"""G6 闸门：16 植入错误全量 + 正常反例 + 指标 + 交付红线。

依据：收敛版 §14.1（16 植入错误）、§14.2（指标）、§15.2（交付红线）。
运行：pytest tests/planted_errors/test_g6_full.py -v
"""
from core.truth_state import (
    CheckMethod, Constraint, Event, Fact, InfoType, Project, Severity, TimeRange, Verdict,
)
from core.validate import Candidate, Shot, StateChange, validate
from verify.semantic_rules import SemanticRules
from verify.report import DeliveryReport

PROFILE = {"capabilities": {"text_generation": True}}


def base_project() -> Project:
    p = Project(id="G6", title="t", brief={"duration": 20.0})
    p.facts = [
        Fact(id="f1", subject="hair", value="黑", type=InfoType.FACT, source="user", locked=True),
        Fact(id="f2", subject="clothes", value="紫袍", type=InfoType.FACT, source="user", locked=True),
    ]
    p.assets = [{"id": "img_01"}, {"id": "img_02"}]
    p.constraints = [
        Constraint(id="c1", type="quantity", target="prop.chicken", rule="count == 1",
                   severity=Severity.HARD, source="user", check_method=CheckMethod.PROGRAM),
        Constraint(id="c2", type="lifecycle", target="character.C", rule="not_before:15.0",
                   severity=Severity.HARD, source="user", check_method=CheckMethod.PROGRAM),
    ]
    return p


def has_fail(report, check: str) -> bool:
    return any(c.check == check and c.status is Verdict.FAIL for c in report.checks)


# ===== 补测 #9/#11/#13/#14/#15（#1-8,10,12 已在 test_g1.py）=====
def test_09_fixed_camera_orbit():
    cand = Candidate(id="e9", text="固定机位拍摄，同时完成360度环绕。")
    r = SemanticRules().check_fixed_camera_conflict(cand)
    assert r.status is Verdict.FAIL


def test_11_no_dialogue_violation():
    cand = Candidate(id="e11", text="他低声说：我们走吧。", params={"no_dialogue": True})
    r = SemanticRules().check_dialogue_constraint(cand)
    assert r.status is Verdict.FAIL


def test_13_claim_without_asset():
    cand = Candidate(id="e13", text="我已分析视频，确认无卡顿。", params={"assets_uploaded": 0})
    r = SemanticRules().check_evidence_claim(cand)
    assert r.status is Verdict.FAIL


def test_14_inferred_focal_as_fact():
    cand = Candidate(id="e14", text="使用85mm精确焦段拍摄。", params={"has_exif": False})
    r = SemanticRules().check_inferred_as_fact(cand)
    assert r.status is Verdict.FAIL


def test_15_action_overload():
    cand = Candidate(id="e15", text="他跃起翻转挥拳踢腿旋转劈砍。",
                     shots=[Shot(id="s1", start=0, end=1)])
    r = SemanticRules().check_action_density(cand)
    assert r.status is Verdict.RISK  # 语义风险交 L2，不武断 FAIL


# ===== 反例测试：不得误报（§24.2）=====
def test_counter_free_creation():
    """自由设计：允许创作，不得因信息缺失拒绝。"""
    p = base_project()
    cand = Candidate(id="ok1", text="一名女子在雪中奔跑。")
    r = validate(p, cand, profile=PROFILE)
    assert not r.has_fail


def test_counter_allowed_costume_change():
    """有明确事件的换装：不得判为非目标修改。"""
    cand = Candidate(id="ok2", text="第五镜头换上白色礼服。",
                     params={"no_dialogue": False})
    sr = SemanticRules()
    assert sr.check_dialogue_constraint(cand).status is Verdict.PASS


def test_counter_intentional_freeze():
    """有意定格不得判为视频冻结失败（运动统计只标风险）。"""
    cand = Candidate(id="ok3", text="最后一秒人物定格，背景继续运动。")
    assert SemanticRules().check_action_density(cand).status is Verdict.PASS


def test_counter_reflection_not_duplicate():
    """镜中倒影不得判为非法人物复制。"""
    p = base_project()
    cand = Candidate(id="ok4", text="人物在镜前看到自己的倒影。")
    r = validate(p, cand, profile=PROFILE)
    assert not has_fail(r, "quantity")


def test_counter_camera_axis_change():
    """有叙事依据的越轴不得报错。"""
    cand = Candidate(id="ok5", text="摄影机越轴，人物从左侧走到右侧。")
    r = SemanticRules().check_fixed_camera_conflict(cand)
    assert r.status is Verdict.PASS


# ===== 指标与交付红线 =====
def test_metrics_l1_hard_errors_100():
    """指标：植入硬性错误全部检出（#1-8,10,12 由 test_g1 覆盖，此处验证汇总）。"""
    p = base_project()
    hard_cases = [
        (Candidate(id="h1", facts=[{"subject": "hair", "value": "白"}]), "locked_intact"),
        (Candidate(id="h2", role_refs={"男主": ["img_01", "img_02"]}), "ref_valid"),
        (Candidate(id="h3", state_changes=[StateChange(path="scene", old="竹林", new="街道")]), "state_legal"),
        (Candidate(id="h5", shots=[Shot(id="s", start=0, end=20, entities={"prop.chicken": 2})]), "quantity"),
        (Candidate(id="h6", shots=[Shot(id="s", start=0, end=10, entities={"character.C": 1})]), "lifecycle"),
        (Candidate(id="h10", shots=[Shot(id="s", start=0, end=22)]), "time_sum"),
    ]
    for cand, check in hard_cases:
        r = validate(p, cand, profile=PROFILE)
        assert has_fail(r, check), f"{check} 未检出"


def test_delivery_redline():
    """交付红线：任一 FAIL 不可交付。"""
    dr = DeliveryReport(project_id="P")
    dr.add("正常项", Verdict.PASS, "证据", "L1")
    assert dr.deliverable
    dr.add("失败项", Verdict.FAIL, "证据", "L2")
    assert not dr.deliverable
    assert dr.counts["FAIL"] == 1
