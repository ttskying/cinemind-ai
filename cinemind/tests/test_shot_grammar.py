"""镜头语法与分镜调度专项测试：词表、逐阶段分镜、可复现性与门禁。"""

import copy

from compile.spec_compiler import compile_spec, load_dialect
from core.truth_state import Project
from craft import LIBRARY
from spec.orchestrator import SpecOrchestrator
from verify.spec_auditor import audit_spec

STORY = "老人去世，女孩魂体离体，天堂光梯与年轻父亲重逢，温馨"


def _project() -> Project:
    return Project(id="S_SHOT", title="天堂光梯", brief={"duration": 10, "fps": 24})


def _baseline():
    p = _project()
    s = SpecOrchestrator().build_baseline_spec(p, STORY)
    d = load_dialect("generic-zh")
    r = audit_spec(s, project=p, dialect=d, prompt_length=len(compile_spec(s).prompt))
    return p, s, d, r


def test_shot_grammar_library_loaded():
    g = LIBRARY.grammars()
    assert set(g) == {"establish", "advance", "turn", "close"}
    for fn, cfg in g.items():
        for key in ("shot_sizes", "angles", "movements", "compositions",
                    "lighting", "ratios", "cut_methods", "continuity"):
            assert cfg.get(key), (fn, key)
        assert cfg["cut_methods"]
        assert cfg["lighting"] != []


def test_per_stage_shot_cue_written_and_rendered():
    _, s, _, r = _baseline()
    assert r.status.value == "PASS", [(c.check, c.detail) for c in r.checks if c.status.value != "PASS"]
    stages = s.timeline.stages
    assert len(stages) >= 3
    for st in stages:
        assert st.shot_function in LIBRARY.grammars()
        cue = st.shot_cue
        for field in ("shot_size", "angle", "movement", "composition_rule",
                      "lighting_source", "lighting_ratio", "cut_method", "continuity"):
            assert str(cue.get(field, "")).strip(), (st.shot_id, field)
        assert cue["cut_method"] in LIBRARY.grammar(st.shot_function)["cut_methods"]
    prompt = compile_spec(s).prompt
    assert prompt.count("分镜：") == len(stages)
    assert "功能：establish" in prompt


def test_deterministic_compile_stable_with_shot_cues():
    _, s, _, _ = _baseline()
    assert len({compile_spec(s).digest for _ in range(3)}) == 1
    first = [st.shot_cue for st in s.timeline.stages]
    again = [st.shot_cue for st in SpecOrchestrator().build_baseline_spec(_project(), STORY).timeline.stages]
    assert first == again


def test_shot_function_matches_narrative_position():
    _, s, _, _ = _baseline()
    stages = s.timeline.stages
    assert stages[0].shot_function == "establish"
    assert stages[-1].shot_function == "close"
    assert ("turn" in {st.shot_function for st in stages}) or len(stages) <= 2


def test_gate_rejects_single_camera_and_missing_cues():
    _, s, d, _ = _baseline()

    def injected(mut):
        s2 = copy.deepcopy(s)
        mut(s2)
        r = audit_spec(s2, project=_project(), dialect=d,
                       prompt_length=len(compile_spec(s2).prompt))
        return r, [c.check for c in r.checks if c.status.value == "FAIL"]

    def flatten_shot_size(s2):
        for st in s2.timeline.stages:
            st.shot_cue["shot_size"] = "近景，人物胸部以上入画，焦点在眼部"

    def flatten_movement(s2):
        for st in s2.timeline.stages:
            st.shot_cue["movement"] = "固定机位，无推拉摇移，无手持抖动"

    def flatten_lighting(s2):
        for st in s2.timeline.stages:
            st.shot_cue["lighting_source"] = "侧后方 45° 硬光勾勒轮廓，面部保留微弱补光"

    def flatten_ratio(s2):
        for st in s2.timeline.stages:
            st.shot_cue["lighting_ratio"] = "1:3"

    r, fails = injected(flatten_shot_size)
    assert r.status.value == "FAIL" and "shot_variety" in fails
    r, fails = injected(flatten_movement)
    assert r.status.value == "FAIL" and "shot_variety" in fails
    r, fails = injected(flatten_lighting)
    assert r.status.value == "FAIL" and "shot_variety" in fails
    r, fails = injected(flatten_ratio)
    assert r.status.value == "FAIL" and "shot_variety" in fails

    r, fails = injected(lambda s2: setattr(s2.timeline.stages[1], "shot_cue", {}))
    assert "shot_grammar" in fails

    r, fails = injected(lambda s2: setattr(s2.timeline.stages[0], "shot_function", ""))
    assert "field_completeness" in fails and "shot_grammar" in fails

    r, fails = injected(lambda s2: s2.timeline.stages[1].shot_cue.update({"cut_method": "morph"}))
    assert "shot_grammar" in fails
