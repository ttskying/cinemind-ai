"""M3 记忆测试：版本回滚 + 经验生命周期 + 中文分词召回。"""
from core.truth_state import Fact, InfoType, Project
from memory.experience import ExpStatus, Experience, ExperienceStore
from memory.project_memory import ProjectMemory


def test_project_history_and_rollback():
    p = Project(id="P1", title="t")
    p.facts = [Fact(id="f1", subject="hair", value="黑", type=InfoType.FACT, source="user", locked=True)]
    mem = ProjectMemory(p)
    assert mem.current_version == 1
    p.facts[0].value = "白"
    mem.commit("modify", "改发色")
    assert mem.current_version == 2
    diff = mem.diff(1, 2)
    assert "facts.f1" in diff["changed"]
    restored = mem.rollback(1)
    assert restored.facts[0].value == "黑"
    assert mem.current_version == 3  # 回滚也产生新版本
    # 回滚后仍可回答"已确定什么"
    confirmed = mem.confirmed_facts()
    assert any(f["subject"] == "hair" and f["value"] == "黑" for f in confirmed)


def test_experience_lifecycle():
    store = ExperienceStore()
    exp = Experience(id="e1", title="属性污染", problem="动作参考迁移发型",
                     method="按属性分离参考来源", applicable=["multi-reference"])
    store.propose(exp)
    assert exp.status is ExpStatus.CANDIDATE
    store.confirm("e1")
    assert exp.status is ExpStatus.SUPPORTED
    # 无实测记录禁止升级
    try:
        store.validate("e1")
        assert False, "应拒绝无实测记录的升级"
    except ValueError:
        pass
    exp.test_count, exp.success_count = 3, 3
    store.validate("e1")
    assert exp.status is ExpStatus.VALIDATED
    store.deprecate("e1", "模型升级后失效")
    assert exp.status is ExpStatus.DEPRECATED


def test_chinese_tokenizer_recall():
    """R2：中文查询必须真实召回（jieba 分词）。"""
    store = ExperienceStore()
    exp = Experience(
        id="e2", title="多参考素材的属性污染",
        problem="动作参考视频会将原角色的发型和服装迁移到目标人物",
        method="按属性分离参考来源：身份用图片、动作用视频、道具单独指定",
        applicable=["多参考", "动作迁移", "角色替换"],
        tags=["属性污染", "参考素材"],
    )
    store.propose(exp)
    exp.test_count, exp.success_count = 2, 2
    store.validate("e2")
    # 中文查询，与标题/问题用词部分重叠
    hits = store.search("动作参考 发型 迁移", min_status=ExpStatus.VALIDATED)
    assert len(hits) >= 1, "中文检索未召回，R2 未解决"
    assert hits[0].id == "e2"
    # candidate 不应被默认注入
    exp3 = Experience(id="e3", title="测试候选", problem="x", method="y")
    store.propose(exp3)
    assert all(h.id != "e3" for h in store.search("测试候选"))


def test_experience_no_fact_pollution():
    store = ExperienceStore()
    p = Project(id="P", title="t")
    p.facts = [Fact(id="f", subject="hair", value="黑", type=InfoType.FACT, source="user", locked=True)]
    bad = Experience(id="e4", title="改发色", problem="x", method="把 hair 改成白色")
    try:
        store.assert_no_fact_pollution(bad, p)
        assert False, "应拒绝经验覆盖 FACT"
    except ValueError:
        pass
