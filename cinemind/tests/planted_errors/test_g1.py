"""G1 闸门：L1 植入错误测试集 #1–8,10,12 + 正常样本不误报。

依据：收敛版 §14.1、执行规范 §3.3 G1 准出。
铁律：这些错误必须被 L1 纯程序检出（不调用 LLM）；正常样本不得误报。
运行：pytest tests/planted_errors/test_g1.py -v
"""

from __future__ import annotations

import pytest

from core.truth_state import (
    CheckMethod,
    Constraint,
    Event,
    Fact,
    InfoType,
    Project,
    Severity,
    TimeRange,
)
from core.validate import (
    Candidate,
    CheckResult,
    Shot,
    StateChange,
    Verdict,
    validate,
)

PROFILE = {"capabilities": {
    "text_generation": True, "function_calling": True,
    "structured_output": True, "vision": True,
}}


def make_project() -> Project:
    return Project(
        id="PRJ_TEST", title="雨中竹林",
        brief={"duration": 20.0},
        facts=[
            Fact(id="f1", subject="char.male.hair.color", value="纯乌黑色",
                 type=InfoType.FACT, source="user", locked=True),
            Fact(id="f2", subject="char.female.clothes", value="浅紫长袍",
                 type=InfoType.FACT, source="user", locked=True),
        ],
        assets=[{"id": "img_01"}, {"id": "img_02"}],
        constraints=[
            Constraint(id="c1", type="quantity", target="prop.chicken_01",
                       rule="count == 1", severity=Severity.HARD,
                       source="user", check_method=CheckMethod.PROGRAM),
            Constraint(id="c2", type="lifecycle", target="character.C",
                       rule="not_before:15.0", severity=Severity.HARD,
                       source="user", check_method=CheckMethod.PROGRAM),
        ],
    )


def result_for(report, check: str) -> CheckResult:
    for c in report.checks:
        if c.check == check:
            return c
    raise AssertionError(f"未执行校验项：{check}")


# ---------------- 正常样本 ----------------

def test_normal_no_false_positive():
    p = make_project()
    good = Candidate(
        id="good",
        shots=[Shot(id="s1", start=0, end=20, entities={"prop.chicken_01": 1},
                    refs=["img_01"])],
        role_refs={"男主": ["img_01"]},
        facts=[{"subject": "char.male.hair.color", "value": "纯乌黑色"}],
        modification_targets=["char.male.hair.color"],
    )
    r = validate(p, good, profile=PROFILE)
    assert not r.has_fail, f"正常样本被误报：{[f.detail for f in r.failures]}"
    assert r.status is Verdict.PASS


# ---------------- 植入错误 ----------------

def test_01_locked_fact_changed():
    """#1 锁定发色被改 -> locked_intact FAIL。"""
    p = make_project()
    cand = Candidate(id="e1", facts=[{"subject": "char.male.hair.color", "value": "灰白色"}])
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "locked_intact").status is Verdict.FAIL


def test_02_ref_id_conflict():
    """#2 同一角色参考图编号前后冲突 -> ref_valid FAIL。"""
    p = make_project()
    cand = Candidate(id="e2", role_refs={"黑色男子": ["img_01", "img_02"]})
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "ref_valid").status is Verdict.FAIL


def test_03_scene_change_without_event():
    """#3 场景从竹林变街道（无事件）-> state_legal FAIL。"""
    p = make_project()
    cand = Candidate(id="e3", state_changes=[
        StateChange(path="scene", old="竹林", new="街道", cause_event_id=None)])
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "state_legal").status is Verdict.FAIL


def test_04_soul_before_strike():
    """#4 灵魂在出掌前出现 -> event_order FAIL（前置未先发生）。"""
    p = make_project()
    cand = Candidate(id="e4", events=[
        Event(id="soul_appear", time=TimeRange(start=1.0, end=1.5),
              actor="female", action="灵魂分离", depends_on=["strike"]),
        Event(id="strike", time=TimeRange(start=4.2, end=5.6),
              actor="female", action="出掌"),
    ])
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "event_order").status is Verdict.FAIL


def test_05_quantity_two():
    """#5 鸡腿数量为2 -> quantity FAIL。"""
    p = make_project()
    cand = Candidate(id="e5", shots=[Shot(
        id="s1", start=0, end=20, entities={"prop.chicken_01": 2})])
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "quantity").status is Verdict.FAIL


def test_06_c_enters_early():
    """#6 C 在15秒前入场 -> lifecycle FAIL。"""
    p = make_project()
    cand = Candidate(id="e6", shots=[
        Shot(id="s1", start=0, end=10, entities={"character.C": 1}),
        Shot(id="s2", start=10, end=20),
    ])
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "lifecycle").status is Verdict.FAIL


def test_07_pickup_before_landing():
    """#7 鸡腿未落碟就被拿走 -> event_order FAIL（因果缺失）。"""
    p = make_project()
    cand = Candidate(id="e7", events=[
        Event(id="pickup", time=TimeRange(start=6.0, end=6.5),
              actor="C", action="拿起鸡腿", depends_on=["land_on_plate"]),
    ])
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "event_order").status is Verdict.FAIL


def test_08_pillar_restores():
    """#8 倒塌柱子自动恢复 -> state_legal FAIL。"""
    p = make_project()
    cand = Candidate(id="e8", state_changes=[
        StateChange(path="env.pillar", old="collapsed", new="intact",
                    cause_event_id=None)])
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "state_legal").status is Verdict.FAIL


def test_10_time_sum_mismatch():
    """#10 分镜合计22秒≠目标20秒 -> time_sum FAIL。"""
    p = make_project()
    cand = Candidate(id="e10", shots=[Shot(id="s1", start=0, end=22)])
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "time_sum").status is Verdict.FAIL


def test_12_modify_scope_violation():
    """#12 只改发色却动了服装 -> modify_scope FAIL。"""
    p = make_project()
    cand = Candidate(
        id="e12",
        facts=[
            {"subject": "char.male.hair.color", "value": "纯乌黑色"},
            {"subject": "char.female.clothes", "value": "白色礼服"},  # 越界
        ],
        modification_targets=["char.male.hair.color"],
    )
    r = validate(p, cand, profile=PROFILE)
    assert result_for(r, "modify_scope").status is Verdict.FAIL
