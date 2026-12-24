"""阶段时长分配 + 台词/声音设计专项测试。

覆盖：
  1. dialogue 工艺库（D-001~D-006）加载与 conflicts 约定；
  2. 阶段耗时非均分：总帧守恒、首尾相接、功能权重、收束定格、duration_reason 可审计；
  3. 台词绑定：每(角色,阶段)有台词工艺、说话帧落在阶段内、D-006 提前 6 帧、D-005 无说话帧；
  4. 环境底噪连续与 M10 对白时间点同源；
  5. 门禁对退化时长/台词缺工艺/提前量不足/底噪断开的四态判定；
  6. 可复现性：3 次编译 digest 一致。
"""

import copy

from compile.spec_compiler import compile_spec, load_dialect
from core.truth_state import Project
from craft import LIBRARY
from spec.orchestrator import SpecOrchestrator
from verify.spec_auditor import audit_spec

STORY = "老人去世，女孩魂体离体，天堂光梯与年轻父亲重逢，温馨"


def _project(duration: float = 10.0, fps: float = 24.0) -> Project:
    return Project(id="D_TIMING", title="天堂光梯",
                   brief={"duration": duration, "fps": fps})


def _baseline(duration: float = 10.0, fps: float = 24.0):
    p = _project(duration, fps)
    s = SpecOrchestrator().build_baseline_spec(p, STORY)
    d = load_dialect("generic-zh")
    r = audit_spec(s, project=p, dialect=d,
                   prompt_length=len(compile_spec(s).prompt))
    return p, s, d, r


# ---------- 工艺库 ----------
def test_dialogue_craft_library_loaded():
    items = LIBRARY.items("dialogue")
    assert {i.id for i in items} == {f"D-00{i}" for i in range(1, 7)}
    for i in items:
        assert i.zh and i.effect and i.applicable
        for cid in i.conflicts:
            assert cid in {x.id for x in items}, f"{i.id} 冲突指向未知项 {cid}"
    # 冲突可消解且互斥：同一规格不会同时保留互相冲突的两项
    assert sum(1 for i in items if i.conflicts) >= 3
    res = LIBRARY.resolve(["D-001", "D-002", "D-005"])
    assert len(res["kept"]) == 1 and res["conflicts_remaining"]
    os_ = LIBRARY.resolve(["D-005", "D-001"])
    assert os_["kept"] == ["D-005"]  # 先到优先，后到的冲突项被剔除
    assert len(LIBRARY.resolve(["D-001", "D-002"])["kept"]) == 1
    res6 = LIBRARY.resolve(["D-006", "D-005"])
    assert len(res6["kept"]) == 2  # 画外声先入与沉默承载不互斥：不同阶段的两种选择


# ---------- 阶段时长非均分 ----------
def test_stage_duration_allocation_nonuniform_and_conserved():
    for duration, fps in ((10, 24), (30, 24), (6, 30), (4, 24), (60, 24)):
        p, s, d, r = _baseline(duration, fps)
        assert r.status.value == "PASS", [
            (c.check, c.detail) for c in r.checks if c.status.value != "PASS"]
        stages = s.timeline.stages
        frames = int(round(duration * fps))
        assert stages[0].start_frame == 0 and stages[-1].end_frame == frames - 1
        for a, b in zip(stages, stages[1:]):
            assert a.end_frame + 1 == b.start_frame
        spans = [x.end_frame - x.start_frame + 1 for x in stages]
        assert sum(spans) == frames
        # 非均分：转折/收束阶段应长于开场建立
        assert len(set(spans)) >= 2, (duration, spans)
        assert spans[-1] >= spans[0]
        assert abs(sum(x.weight for x in stages) - 1.0) < 1e-3
        for st, sp in zip(stages, spans):
            assert st.duration_reason and f"帧数={sp}/{frames}" in st.duration_reason
        # 收束定格帧存在（专门保留的呼吸帧）
        assert stages[-1].hold_frames > 0
        assert all(st.hold_frames == 0 for st in stages[:-1])


def test_stage_duration_nonuniform_by_function_weights():
    _, s, _, _ = _baseline(10, 24)
    by_fn = {st.shot_function: st.end_frame - st.start_frame + 1
             for st in s.timeline.stages}
    # 转折/收束的权重下限高于建立，且时长真实现出差异
    assert by_fn["turn"] > by_fn["establish"]
    assert by_fn["close"] > by_fn["establish"]


# ---------- 台词绑定 ----------
def test_dialogue_bound_per_character_stage_with_frames():
    _, s, _, _ = _baseline(10, 24)
    rows = s.performance.performances
    stages = {st.shot_id: st for st in s.timeline.stages}
    assert rows
    for row in rows:
        assert row.dialogue_style.strip(), row.stage_id
        did = row.dialogue_style.split()[0]
        assert LIBRARY.get(did).domain == "dialogue"
        st = stages[row.stage_id]
        if did == "D-005":
            assert row.speech_frames == []
            assert "闭口" in row.lip_sync or "无口型" in row.lip_sync
        else:
            sf = row.speech_frames
            assert len(sf) == 2 and sf[0] < sf[1]
            assert st.start_frame <= sf[0] < sf[1] <= st.end_frame
            assert row.breath_after.strip()
            assert "待填台词" in row.line
            assert "逐字对齐" in row.lip_sync
    # 同一规格内台词工艺不全是同一种
    assert len({r.dialogue_style.split()[0] for r in rows}) >= 2


def test_dialogue_cues_same_source_as_performance_and_lead_six_frames():
    _, s, _, _ = _baseline(10, 24)
    cues = {(c["stage_id"], c["character_id"]): c for c in s.audio.dialogue_cues}
    assert cues
    for row in s.performance.performances:
        did = row.dialogue_style.split()[0]
        cue = cues[(row.stage_id, row.character_id)]
        assert cue["dialogue_id"] == did
        if did == "D-006":
            assert cue["lead_frames"] == 6
            assert cue["start_frame"] == row.speech_frames[0] - 6
            assert cue["start_frame"] >= 0
        if did != "D-005":
            assert cue["end_frame"] == row.speech_frames[-1]
            assert cue["silent"] is False
        else:
            assert cue["silent"] is True


# ---------- 声音连续性 ----------
def test_ambient_bed_continuous_and_m10_rendered():
    _, s, _, _ = _baseline(10, 24)
    assert s.audio.ambient_bed.strip()
    assert s.audio.ambient_continuous is True
    prompt = compile_spec(s).prompt
    assert "环境底噪：" in prompt and "跨段连续=是" in prompt
    assert "[对白]" in prompt
    assert "台词工艺：" in prompt and "说话帧：" in prompt
    assert "句尾气口" in prompt
    # 未测响度：不得虚构具体分值
    assert s.audio.loudness_target == ""
    assert "响度目标" not in prompt


# ---------- 门禁四态 ----------
def test_gate_rejects_degraded_timing_and_dialogue():
    p, s, d, _ = _baseline(10, 24)

    def run(mut):
        s2 = copy.deepcopy(s)
        mut(s2)
        r = audit_spec(s2, project=p, dialect=d,
                       prompt_length=len(compile_spec(s2).prompt))
        return r, [c.check for c in r.checks if c.status.value == "FAIL"]

    # 1) 均分退化：权重全 1.0 且帧数相同 → stage_duration FAIL
    def equal_split(s2):
        n = len(s2.timeline.stages)
        frames = s2.params.frames
        for i, st in enumerate(s2.timeline.stages):
            st.start_frame = i * (frames // n)
            st.end_frame = (i + 1) * (frames // n) - 1
            st.weight = 1.0
            st.hold_frames = 0
            st.duration_reason = f"均分 {st.end_frame - st.start_frame + 1}/{frames}"
    r, fails = run(equal_split)
    assert r.status.value == "FAIL" and "stage_duration" in fails

    # 2) 时长理由缺失 → stage_duration FAIL
    r, fails = run(lambda s2: setattr(s2.timeline.stages[0], "duration_reason", ""))
    assert "stage_duration" in fails

    # 3) 台词工艺被清空 → dialogue_binding FAIL + field_completeness
    r, fails = run(lambda s2: setattr(s2.performance.performances[0], "dialogue_style", ""))
    assert "dialogue_binding" in fails and "field_completeness" in fails

    # 4) 说话帧越出阶段 → dialogue_binding FAIL
    def out_of_stage(s2):
        row = s2.performance.performances[0]
        row.speech_frames = [0, s2.params.frames + 50]
    r, fails = run(out_of_stage)
    assert "dialogue_binding" in fails

    # 5) 沉默阶段仍写说话帧 → dialogue_binding FAIL
    def silent_with_speech(s2):
        row = s2.performance.performances[0]
        row.dialogue_style = "D-005 沉默承载：本阶段无一字台词"
        row.speech_frames = [10, 20]
    r, fails = run(silent_with_speech)
    assert "dialogue_binding" in fails

    # 6) 画外声先入提前量不足 6 帧 → dialogue_binding FAIL
    def short_lead(s2):
        for c in s2.audio.dialogue_cues:
            if c["dialogue_id"] == "D-006":
                c["lead_frames"] = 2
    r, fails = run(short_lead)
    assert "dialogue_binding" in fails

    # 7) 环境底噪断开 → ambient_continuity FAIL
    r, fails = run(lambda s2: setattr(s2.audio, "ambient_continuous", False))
    assert "ambient_continuity" in fails

    # 8) 对白时间点被清空 → ambient_continuity FAIL
    r, fails = run(lambda s2: setattr(s2.audio, "dialogue_cues", []))
    assert "ambient_continuity" in fails


# ---------- 可复现性 ----------
def test_timing_and_dialogue_deterministic_3x():
    p = _project(10, 24)
    specs = [SpecOrchestrator().build_baseline_spec(p, STORY) for _ in range(3)]
    assert len({compile_spec(s).digest for s in specs}) == 1
    a, b = specs[0], specs[1]
    assert [st.duration_reason for st in a.timeline.stages] == \
           [st.duration_reason for st in b.timeline.stages]
    assert [(r.dialogue_style, r.speech_frames) for r in a.performance.performances] == \
           [(r.dialogue_style, r.speech_frames) for r in b.performance.performances]
    assert a.audio.dialogue_cues == b.audio.dialogue_cues
