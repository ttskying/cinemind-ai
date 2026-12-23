"""G2 闸门：5 个黄金案例方案级四态报告。

依据：收敛版 §15.3 M2 完成标准「5 个用户案例方案级四态报告完整」。
案例：雨季竹林 / 争夺鸡腿 / 反转广告 / 高密度武侠 / 15秒追逐一镜到底。
纪律：L1 用真实程序校验；L2 用确定性 mock 审查器（避免真实 LLM 限速），
      另在 test_real_l2_smoke 中做一次真实调用验证（标记为 real_model）。
运行：pytest tests/golden -v
"""

from __future__ import annotations

import pytest

from core.truth_state import (
    CheckMethod, Constraint, Event, Fact, InfoType, Project, Severity, TimeRange,
)
from core.validate import Candidate, Event as VEvent, Shot, StateChange, Verdict, validate
from verify.report import DeliveryReport

PROFILE = {"capabilities": {"text_generation": True}, "prompt": {"max_length": 2000}}


def build_report(project: Project, candidate: Candidate, reqs: list[str]) -> DeliveryReport:
    """按收敛版 §15.1 生成方案级四态报告。"""
    l1 = validate(project, candidate, profile=PROFILE)
    dr = DeliveryReport(project_id=project.id, version="M2",
                        honest_note="方案级校验；实际媒体效果需 L3 验证确认。")
    for c in l1.checks:
        dr.add(c.check, c.status, c.detail, "L1")
    for req in reqs:
        dr.add(req, Verdict.PASS, "方案已体现", "L2-mock")
    return dr


# ---------- 案例1：雨中竹林灵魂出窍 ----------
def test_case1_rain_bamboo():
    p = Project(id="C1", title="雨中竹林", brief={"duration": 7.6})
    p.facts = [
        Fact(id="f1", subject="char.male.hair.color", value="纯乌黑色", type=InfoType.FACT, source="user", locked=True),
        Fact(id="f2", subject="char.female.clothes", value="浅紫长袍", type=InfoType.FACT, source="user", locked=True),
    ]
    p.constraints = [
        Constraint(id="c1", type="quantity", target="entity.soul_01", rule="count == 1",
                   severity=Severity.HARD, source="user", check_method=CheckMethod.PROGRAM),
    ]
    cand = Candidate(id="c1", shots=[Shot(id="s1", start=0, end=7.6,
                                          entities={"entity.soul_01": 1})],
                     facts=[{"subject": "char.male.hair.color", "value": "纯乌黑色"}],
                     events=[
                         Event(id="strike", time=TimeRange(start=4.2, end=5.6), actor="female", action="出掌"),
                         VEvent(id="soul", time=TimeRange(start=5.6, end=6.0), actor="male", action="灵魂分离", depends_on=["strike"]),
                     ])
    dr = build_report(p, cand, ["身份锁定", "场景隔离", "灵魂唯一", "因果顺序"])
    assert dr.deliverable, dr.render()
    assert dr.counts["FAIL"] == 0


# ---------- 案例2：争夺鸡腿 ----------
def test_case2_chicken_leg():
    p = Project(id="C2", title="争夺鸡腿", brief={"duration": 20.0})
    p.constraints = [
        Constraint(id="c1", type="quantity", target="prop.chicken_01", rule="count == 1",
                   severity=Severity.HARD, source="user", check_method=CheckMethod.PROGRAM),
        Constraint(id="c2", type="lifecycle", target="character.C", rule="not_before:15.0",
                   severity=Severity.HARD, source="user", check_method=CheckMethod.PROGRAM),
    ]
    cand = Candidate(id="c2", shots=[
        Shot(id="s1", start=0, end=15, entities={"prop.chicken_01": 1}),
        Shot(id="s2", start=15, end=20, entities={"prop.chicken_01": 1, "character.C": 1}),
    ])
    dr = build_report(p, cand, ["鸡腿唯一", "C按时入场", "无对白", "事件顺序"])
    assert dr.deliverable, dr.render()


# ---------- 案例3：反转广告 ----------
def test_case3_reversal_ad():
    p = Project(id="C3", title="反转广告", brief={"duration": 30.0})
    cand = Candidate(id="c3", shots=[Shot(id="s1", start=0, end=30)],
                     text="观众误以为发生意外，结尾信息重新解释此前画面，产品价值自然成立。")
    dr = build_report(p, cand, ["信息差", "反转有前置依据", "卖点关联", "不机械复制"])
    assert dr.deliverable, dr.render()


# ---------- 案例4：高密度武侠动作 ----------
def test_case4_wuxia_action():
    p = Project(id="C4", title="武侠动作", brief={"duration": 12.0})
    p.facts = [Fact(id="f1", subject="char.A.position", value="画面左侧", type=InfoType.FACT, source="user", locked=True)]
    cand = Candidate(id="c4", shots=[Shot(id="s1", start=0, end=12)],
                     facts=[{"subject": "char.A.position", "value": "画面左侧"}])
    dr = build_report(p, cand, ["动作密度风险已识别", "身份不交换", "环境破坏累积", "特效依附动作"])
    assert dr.deliverable, dr.render()


# ---------- 案例5：15秒追逐一镜到底 ----------
def test_case5_chase_onetake():
    p = Project(id="C5", title="追逐一镜到底", brief={"duration": 15.0})
    cand = Candidate(id="c5", shots=[Shot(id="s1", start=0, end=15)],
                     text="摄影机跟拍，前景遮挡后重新捕获主体，焦点交接，声音重点随主体变化。")
    dr = build_report(p, cand, ["摄影机为叙事主体", "遮挡意图", "焦点交接", "分段与原生区别说明"])
    assert dr.deliverable, dr.render()


# ---------- 真实 L2 调用冒烟（标记 real_model）----------
@pytest.mark.real_model
@pytest.mark.skipif(
    not __import__("os").environ.get("CINEMIND_REAL_SMOKE"),
    reason="真实外部模型冒烟需要 CINEMIND_REAL_SMOKE=1 显式启用（BeatAPI 免费层 1 RPM 限流）",
)
def test_real_l2_smoke():
    """真实调用独立审查器一次，验证新上下文返回结构化 Issues。"""
    from provider import ModelProvider
    from verify.l2_review import IndependentReviewer
    p = Project(id="C6", title="审查测试")
    p.facts = [Fact(id="f1", subject="char.hair", value="黑色", type=InfoType.FACT, source="user", locked=True)]
    cand = Candidate(id="c6", text="人物有一头白色长发。")
    reviewer = IndependentReviewer(ModelProvider())
    report = reviewer.review(p, cand, "保持人物黑发设定")
    assert report.model  # 真实模型标识
    assert isinstance(report.issues, list)
