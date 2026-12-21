"""M5 生成闭环测试：生成诚实 + 成本控制 + 本地工作流 + 双锚点。"""
import numpy as np
import cv2

from tools.gen_tools import GenerationManager
from compile.anchors import AnchorManager, BoundaryState
from core.truth_state import Fact, InfoType, Project, Verdict


def test_generate_unknown_when_not_configured():
    """未接入真实生成接口 -> UNKNOWN，禁止伪造成功。"""
    gm = GenerationManager()
    job = gm.generate_image("一只猫", "nonexistent_image_model")
    assert job.status == "unknown"
    assert "未接入" in job.error
    assert job.result_path is None
    assert "不得宣称" in job.honest
    assert gm.get_job(job.job_id)["status"] == "unknown"


def test_cost_control():
    """单任务生成调用上限阻断。"""
    gm = GenerationManager()
    gm.max_calls = 2
    for _ in range(2):
        j = gm.generate_video("x", "nonexistent_video_model")
        assert j.status == "unknown"
    j3 = gm.generate_video("x", "nonexistent_video_model")
    assert j3.status == "failed"
    assert "上限" in j3.error


def test_unsupported_params_rejected():
    """模型档案中 unknown 能力不得静默丢弃。"""
    import yaml
    from pathlib import Path
    # 构造带 last_frame: false 的临时档案
    profile = {"capabilities": {"last_frame": False}}
    gm = GenerationManager()
    problems = gm._check_params(profile, {"last_frame": "frame.jpg"})
    assert problems and "last_frame" in problems[0]


def test_local_concat_and_extract(tmp_path):
    """本地 ffmpeg 工作流真实执行。"""
    gm = GenerationManager()
    # 造两个片段
    segs = []
    for n in range(2):
        p = tmp_path / f"seg{n}.mp4"
        w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), 24.0, (160, 120))
        for i in range(24):
            f = np.zeros((120, 160, 3), dtype=np.uint8)
            f[:, :, :] = 50 + n * 80
            w.write(f)
        w.release()
        segs.append(str(p))
    out = str(tmp_path / "combined.mp4")
    job = gm.local_concat(segs, out)
    assert job.status == "completed", job.error
    assert __import__("pathlib").Path(out).exists()
    # 抽帧
    pattern = str(tmp_path / "f_%03d.jpg")
    job2 = gm.local_extract(out, pattern, fps=5)
    assert job2.status == "completed", job2.error
    frames = list(tmp_path.glob("f_*.jpg"))
    assert len(frames) >= 1


def test_anchors_identity_and_motion():
    p = Project(id="P", title="长视频")
    p.facts = [Fact(id="f1", subject="char.A.hair", value="黑", type=InfoType.FACT, source="user", locked=True)]
    am = AnchorManager(p)
    assert am.fixed["char.A.hair"] == "黑"
    # 身份错误拒绝继承
    bad = am.check_identity({"char.A.hair": "白"})
    assert bad["status"] == Verdict.FAIL.value
    assert "拒绝继承" in bad["action"]
    # 边界状态 + 运动连续性
    b = BoundaryState(segment_id="seg1", end_frame=72, characters={
        "A": {"motion": {"direction": "left"}, "gaze": "forward"}
    })
    am.add_boundary(b)
    inp = am.build_segment_input("继续奔跑")
    assert inp["previous_boundary"]["segment_id"] == "seg1"
    assert inp["fixed_anchors"]["char.A.hair"] == "黑"
    ok = am.check_motion_continuity(b, {"A": {"motion": {"direction": "left"}, "gaze": "forward"}})
    assert ok["status"] == Verdict.PASS.value
    bad2 = am.check_motion_continuity(b, {"A": {"motion": {"direction": "right"}, "gaze": "forward"}})
    assert bad2["status"] == Verdict.RISK.value
