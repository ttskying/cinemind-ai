"""M4 媒体验证测试：程序化生成测试视频，验证工具链与诚实声明。"""
import numpy as np
import cv2
import pytest

from tools.media_tools import MediaInspector
from verify.l3_media import MediaVerifier
from core.truth_state import Verdict


@pytest.fixture(scope="module")
def test_video(tmp_path_factory):
    """生成 4 秒视频：前 2 秒渐变运动，后 2 秒静止（含镜头切换）。"""
    tmp = tmp_path_factory.mktemp("media")
    path = tmp / "test.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, 24.0, (320, 240))
    for i in range(96):
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        if i < 48:
            # 运动：亮块横向移动
            x = int(i * 4)
            frame[:, :, :] = 30
            frame[80:160, x:x+60] = 220
        else:
            # 静止：纯色
            frame[:, :, :] = 100
        writer.write(frame)
    writer.release()
    return str(path)


def test_probe(test_video):
    ins = MediaInspector()
    p = ins.probe(test_video)
    assert p["ok"] and p["status"] == "PASS"
    assert p["fps"] == 24.0
    assert 3.5 <= p["duration"] <= 4.5
    assert p["width"] == 320 and p["height"] == 240


def test_split_scenes(test_video):
    ins = MediaInspector()
    scenes = ins.split_scenes(test_video, threshold=30.0)
    assert len(scenes) >= 2, "应检测出运动段与静止段的切换"


def test_extract_frames_event_dense(test_video, tmp_path):
    ins = MediaInspector()
    frames = ins.extract_frames(
        test_video,
        intervals=[{"start": 0, "end": 1, "step": 0.5}, {"start": 2, "end": 2.4, "step": 0.1}],
        out_dir=str(tmp_path / "frames"),
    )
    assert len(frames) >= 8
    # 事件窗口（step=0.1）抽帧更密
    dense = [f for f in frames if f["time_ms"] >= 2000]
    assert len(dense) >= 4
    assert all(f["frame_ref"] for f in frames)
    for f in frames:
        assert __import__("pathlib").Path(f["frame_ref"]).exists()


def test_motion_stats(test_video):
    ins = MediaInspector()
    s = ins.motion_stats(test_video, window=8)
    assert s["ok"] and s["status"] == "PASS"
    # 后半段静止，应检出冻结窗口
    assert len(s["freeze_windows"]) >= 1, "静止段未被检出"


def test_l3_no_media_honest():
    """无实际媒体时，L3 必须返回 UNKNOWN，不得宣称通过。"""
    ins = MediaInspector()
    verifier = MediaVerifier(ins)
    r = verifier.verify_requirement("/nonexistent/video.mp4", "只有一只鸡腿")
    assert r["result"] == Verdict.UNKNOWN.value
    assert "不得宣称" in r["note"]


def test_inspect_batch(test_video):
    ins = MediaInspector()
    out = ins.inspect(test_video, [
        {"op": "probe"}, {"op": "split_scenes"}, {"op": "motion_stats"},
    ])
    assert out["results"]["probe"]["ok"]
    assert len(out["results"]["split_scenes"]) >= 2
    assert out["results"]["motion_stats"]["ok"]
