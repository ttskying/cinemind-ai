"""角色去脸谱化专项测试：差异轴、表演指纹、门禁与可复现性。"""

import copy
from pathlib import Path

from compile.spec_compiler import compile_spec, load_dialect
from core.truth_state import Fact, InfoType, Project
from craft import LIBRARY
from spec.orchestrator import TRAIT_AXES, SpecOrchestrator
from verify.spec_auditor import audit_spec

STORY = "老人去世，女孩魂体离体，天堂光梯与年轻父亲重逢，温馨"


def _project() -> Project:
    p = Project(id="D_CHAR", title="天堂光梯", brief={"duration": 10, "fps": 24})
    p.facts.append(Fact(id="f1", subject="角色女孩", value="女孩",
                        type=InfoType.FACT, source="user", locked=True))
    p.facts.append(Fact(id="f2", subject="角色父亲", value="年轻父亲",
                        type=InfoType.FACT, source="user", locked=True))
    return p


def _baseline():
    p = _project()
    s = SpecOrchestrator().build_baseline_spec(p, STORY)
    d = load_dialect("generic-zh")
    r = audit_spec(s, project=p, dialect=d, prompt_length=len(compile_spec(s).prompt))
    return p, s, d, r


def test_craft_traits_and_expression_pool():
    axes = {i.axis for i in LIBRARY.items("character_traits")}
    assert {a for a, _ in TRAIT_AXES} == axes
    assert len(LIBRARY.items("character_traits")) >= 24
    assert len([i for i in LIBRARY.items("micro_expression") if i.emotion]) >= 8
    assert len([i for i in LIBRARY.items("performance") if i.emotion]) >= 4
    resolved = LIBRARY.resolve(["X-001", "X-002", "X-012", "X-014"])
    assert resolved["kept"] == ["X-001", "X-012"]
    assert len(resolved["conflicts_remaining"]) == 2


def test_multi_character_differentiation_and_performance_fingerprint():
    _, s, _, r = _baseline()
    assert r.status.value == "PASS", [(c.check, c.detail) for c in r.checks if c.status.value != "PASS"]
    chars = s.characters.characters
    assert len(chars) == 2
    for axis, _ in TRAIT_AXES:
        assert getattr(chars[0], axis) != getattr(chars[1], axis), axis
    assert not (set(chars[0].trait_ids) & set(chars[1].trait_ids))
    rows = s.performance.performances
    assert len(rows) == len(s.timeline.stages) * len(chars)
    assert {p.character_id for p in rows} == {c.char_id for c in chars}
    assert len({p.micro_expression for p in rows}) == len(rows)
    assert len({p.expression for p in rows}) >= 3
    for sid in {p.stage_id for p in rows}:
        group = [p.micro_expression for p in rows if p.stage_id == sid]
        assert len(set(group)) == len(group)


def test_deterministic_compile_stable_across_runs():
    _, s, _, _ = _baseline()
    digests = [compile_spec(s, "generic-zh").digest for _ in range(3)]
    assert len(set(digests)) == 1
    prompt = compile_spec(s, "generic-zh").prompt
    assert "差异轴：" in prompt
    assert "[女孩@s1]" in prompt and "[年轻父亲@s1]" in prompt


def test_gate_rejects_stereotyping_and_placeholders():
    _, s, d, _ = _baseline()

    def injected(mut):
        s2 = copy.deepcopy(s)
        mut(s2)
        return audit_spec(s2, project=_project(), dialect=d,
                          prompt_length=len(compile_spec(s2).prompt))

    def flatten(s2):
        ref = s2.characters.characters[0]
        for axis, _ in TRAIT_AXES[:5]:
            for c in s2.characters.characters[1:]:
                setattr(c, axis, getattr(ref, axis))

    cases = {
        "character_differentiation": [
            lambda x: setattr(x.characters.characters[0], "temperament", "温柔"),
            lambda x: setattr(x.characters.characters[0], "behavior_baseline", ""),
            flatten,
        ],
        "performance_variety": [
            lambda x: setattr(x.performance.performances[0], "expression", "与阶段情绪一致"),
            lambda x: setattr(x.performance.performances[1], "micro_expression",
                              x.performance.performances[0].micro_expression),
            lambda x: setattr(x.performance.performances[0], "character_id", ""),
        ],
    }
    for check_name, muts in cases.items():
        for mut in muts:
            rep = injected(mut)
            assert rep.status.value == "FAIL", (check_name, rep.status)
            assert check_name in [c.check for c in rep.checks if c.status.value == "FAIL"], check_name
