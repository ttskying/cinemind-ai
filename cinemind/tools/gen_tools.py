"""生成工具：图像/视频模型接入 + job 管理 + 成本控制 + 本地等价工作流。

依据：收敛版 §7.1 generate_image/generate_video、§12.2 模型能力、
30 章规格书 §17.2 模型类型、§17.4 成本控制。
纪律：
  - 未配置真实生成接口时明确返回 UNKNOWN，禁止伪造成功凭证（§16.4）；
  - 模型能力档案中 unknown/不支持的参数必须报错，不得静默丢弃；
  - 成本控制：max_generate_calls_per_task + 付费确认。
  - 本地 ffmpeg 拼接/抽帧为"等价已验证工作流"，与真实 AI 生成明确区分。

追溯：R048 生成诚实 / R049 成本控制 / R050 能力不静默丢弃 / R051 本地等价工作流。
"""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from config import load_model_profile, load_tool_policy
from core.truth_state import Verdict


@dataclass
class Job:
    job_id: str
    kind: str
    status: str = "pending"        # pending / running / completed / failed / unknown
    model: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    result_path: str | None = None
    error: str | None = None
    honest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"job_id": self.job_id, "kind": self.kind, "status": self.status,
                "model": self.model, "params": self.params,
                "result_path": self.result_path, "error": self.error, "honest": self.honest}


class GenerationManager:
    """生成任务管理：模型接入点 + 成本控制 + 本地工作流。"""

    def __init__(self):
        self.policy = load_tool_policy()
        self.max_calls = int(self.policy.get("max_generate_calls_per_task", 5))
        self.calls_in_task = 0
        self.jobs: dict[str, Job] = {}

    def _budget_check(self) -> str | None:
        if self.calls_in_task >= self.max_calls:
            return f"生成调用超出单任务上限 {self.max_calls}，已阻断"
        return None

    def _check_params(self, profile: dict[str, Any], params: dict[str, Any]) -> list[str]:
        """检查模型支持的参数；unknown 按不支持（§12.2）。"""
        problems = []
        caps = profile.get("capabilities", {})
        mapping = {
            "first_frame": "first_frame", "last_frame": "last_frame",
            "image_reference": "image_reference", "video_reference": "video_reference",
            "negative_prompt": "negative_prompt",
        }
        for key in params:
            if key in mapping and caps.get(mapping[key]) is not True:
                problems.append(f"参数 {key} 对应能力 {mapping[key]} 模型不支持或未确认")
        return problems

    def configure_model(self, model_id: str) -> dict[str, Any]:
        """读取模型档案；未配置生成接口时明确标记。"""
        try:
            return load_model_profile(model_id)
        except FileNotFoundError:
            return {"id": model_id, "configured": False, "status": Verdict.UNKNOWN.value}

    def generate_image(self, prompt: str, model: str,
                       params: dict[str, Any] | None = None) -> Job:
        """图像生成。未接入真实接口 -> UNKNOWN，不伪造。"""
        params = params or {}
        if err := self._budget_check():
            return self._fail_job("image", model, err)
        self.calls_in_task += 1  # 每次调用都计数（无论是否配置真实接口）
        profile = self.configure_model(model)
        if not profile.get("configured", True) or profile.get("api_style") != "image-generation":
            return self._unknown_job(
                "image", model, params,
                f"未接入真实图像生成接口（{model}）。"
                "本系统不伪造生成结果；请配置图像模型档案或接入本地工作流。")
        problems = self._check_params(profile, params)
        if problems:
            return self._fail_job("image", model, "；".join(problems))
        return self._beatapi_image_task(prompt, model, params)

    # ---- 真实供应商实现（2026-12-22 接入：BeatAPI 异步任务式图像生成） ----

    def _beatapi_env(self) -> dict[str, str]:
        """从项目根 .env 读取 BeatAPI 凭据（不写死密钥）。"""
        cfg: dict[str, str] = {}
        for candidate in (Path(__file__).resolve().parents[1] / ".env",):
            if candidate.exists():
                for line in candidate.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        cfg[k.strip()] = v.strip()
        return cfg

    def _beatapi_image_task(self, prompt: str, model: str,
                            params: dict[str, Any]) -> Job:
        """BeatAPI 图像生成：POST /v1/images/tasks -> 轮询 -> 下载。402 透明报告。"""
        import httpx
        env = self._beatapi_env()
        key = env.get("LLM_API_KEY")
        if not key:
            return self._fail_job("image", model, "缺少 LLM_API_KEY，无法调用图像生成")
        base = env.get("IMAGE_API_BASE", "https://api.beatapi.io/v1").rstrip("/")
        headers = {"Authorization": f"Bearer {key}"}
        body: dict[str, Any] = {"model": model, "prompt": prompt}
        if params.get("size"):
            body["size"] = params["size"]
        job = Job(job_id=f"job_{uuid.uuid4().hex[:12]}", kind="image",
                  status="running", model=model, params=params,
                  honest="真实 BeatAPI 图像任务（异步）")
        self.jobs[job.job_id] = job
        try:
            r = httpx.post(f"{base}/images/tasks", headers=headers, json=body, timeout=60)
            if r.status_code == 402:
                job.status = "failed"
                job.error = "402 insufficient_credits：图像生成需账户余额（免费层图像模型仍需充值），请到 beatapi.io/dashboard/billing 充值后重试"
                return job
            if r.status_code in (400, 403, 404):
                job.status = "failed"
                job.error = f"{r.status_code}: {r.text[:200]}"
                return job
            r.raise_for_status()
            task_id = r.json()["data"]["id"]
            # 轮询（官方：任务轮询不限速，建议间隔 5s）
            for _ in range(60):  # 上限 ~5 分钟
                time.sleep(5)
                p = httpx.get(f"{base}/tasks/{task_id}", headers=headers, timeout=30)
                d = p.json().get("data", {})
                st = str(d.get("status", "")).lower()
                if st in ("completed", "succeeded", "done"):
                    url = self._extract_media_url(d.get("output"))
                    if not url:
                        job.status = "failed"
                        job.error = f"任务完成但未找到图像 URL: {json.dumps(d.get('output'), ensure_ascii=False)[:200]}"
                        return job
                    out_dir = Path(__file__).resolve().parents[1] / "data" / "generated"
                    out_dir.mkdir(parents=True, exist_ok=True)
                    out_path = out_dir / f"{job.job_id}.png"
                    img = httpx.get(url, timeout=60)
                    img.raise_for_status()
                    out_path.write_bytes(img.content)
                    job.status = "completed"
                    job.result_path = str(out_path)
                    return job
                if st in ("failed", "error"):
                    job.status = "failed"
                    job.error = f"生成任务失败: {json.dumps(d, ensure_ascii=False)[:300]}"
                    return job
            job.status = "failed"
            job.error = "轮询超时（>5 分钟），任务状态未到达 completed"
            return job
        except Exception as e:  # 网络等异常如实报告
            job.status = "failed"
            job.error = f"{type(e).__name__}: {str(e)[:200]}"
            return job

    @staticmethod
    def _extract_media_url(output: Any) -> str | None:
        """从任务 output 中提取图像 URL（兼容 url/image_url/file 结构）。"""
        if isinstance(output, str) and output.startswith("http"):
            return output
        if isinstance(output, dict):
            for k in ("url", "image_url", "file_url"):
                v = output.get(k)
                if isinstance(v, str) and v.startswith("http"):
                    return v
            for v in output.values():
                found = GenerationManager._extract_media_url(v)
                if found:
                    return found
        if isinstance(output, list):
            for item in output:
                found = GenerationManager._extract_media_url(item)
                if found:
                    return found
        return None

    def generate_video(self, prompt: str, model: str,
                       params: dict[str, Any] | None = None) -> Job:
        """视频生成。未接入真实接口 -> UNKNOWN，不伪造。"""
        params = params or {}
        if err := self._budget_check():
            return self._fail_job("video", model, err)
        self.calls_in_task += 1  # 每次调用都计数（无论是否配置真实接口）
        profile = self.configure_model(model)
        if not profile.get("configured", True) or profile.get("api_style") != "video-generation":
            return self._unknown_job(
                "video", model, params,
                f"未接入真实视频生成接口（{model}）。"
                "本系统不伪造生成结果；请配置视频模型档案或接入本地工作流。")
        problems = self._check_params(profile, params)
        if problems:
            return self._fail_job("video", model, "；".join(problems))
        return self._unknown_job("video", model, params,
                                 "模型档案已配置，但供应商 SDK 未实现，禁止伪造结果")

    def local_concat(self, segments: list[str], out_path: str) -> Job:
        """本地等价工作流：ffmpeg 拼接已有片段（真实执行，可验证）。"""
        job = Job(job_id=f"job_{uuid.uuid4().hex[:12]}", kind="local_concat",
                  status="running", model="ffmpeg-local", honest="本地工作流，非 AI 生成")
        self.jobs[job.job_id] = job
        if not segments:
            job.status = "failed"
            job.error = "无片段可拼接"
            return job
        # 用 concat demuxer
        list_file = Path(out_path).parent / f"{job.job_id}_concat.txt"
        list_file.write_text(
            "\n".join(f"file '{str(Path(s).as_posix())}'" for s in segments),
            encoding="utf-8",
        )
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [exe, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
               "-c", "copy", out_path]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                job.status = "failed"
                job.error = proc.stderr[-500:]
            else:
                job.status = "completed"
                job.result_path = out_path
        except Exception as e:
            job.status = "failed"
            job.error = str(e)
        return job

    def local_extract(self, media_path: str, out_pattern: str, *, fps: float | None = None) -> Job:
        """本地等价工作流：ffmpeg 抽帧（真实执行）。"""
        job = Job(job_id=f"job_{uuid.uuid4().hex[:12]}", kind="local_extract",
                  status="running", model="ffmpeg-local", honest="本地工作流，非 AI 生成")
        self.jobs[job.job_id] = job
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [exe, "-y", "-i", media_path]
        if fps:
            cmd += ["-vf", f"fps={fps}"]
        cmd += [out_pattern]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                job.status = "failed"
                job.error = proc.stderr[-500:]
            else:
                job.status = "completed"
                job.result_path = out_pattern
        except Exception as e:
            job.status = "failed"
            job.error = str(e)
        return job

    def _fail_job(self, kind: str, model: str, error: str) -> Job:
        job = Job(job_id=f"job_{uuid.uuid4().hex[:12]}", kind=kind, status="failed",
                  model=model, error=error, honest="失败记录，未产生生成结果")
        self.jobs[job.job_id] = job
        return job

    def _unknown_job(self, kind: str, model: str, params: dict, reason: str) -> Job:
        job = Job(job_id=f"job_{uuid.uuid4().hex[:12]}", kind=kind, status="unknown",
                  model=model, params=params, error=reason,
                  honest="未实际生成：状态 UNKNOWN，不得宣称已完成")
        self.jobs[job.job_id] = job
        return job

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        job = self.jobs.get(job_id)
        return job.to_dict() if job else None
