"""CineMind 运行入口：FastAPI Web 服务 + CLI（serve / doctor / chat）。

依据：收敛版 §13.1 技术栈、M1.1 交付文件 app.py；30 章规格书 §20 API、§21 界面（L3 参考）。
设计例外：ADR-002（storage.py / app.py / frontend 为清单外入口层）。

纪律：
  - 入口层只做传输与持久化，不参与创作判断（创作仍走 Agent→L1→L2→四态）；
  - 密钥只从 .env 读取，/api/health 只暴露"是否配置"，不暴露明文；
  - 任何异常都不得丢失项目数据；
  - 1 RPM 限速下，前端须提示等待，不伪装即时响应。

启动：
  python app.py serve --host 127.0.0.1 --port 8000
  python app.py doctor
  python app.py chat PRJ_001 "雨中竹林的古装女子"
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import Agent, load_constitution
from config import Settings, load_model_profile, load_tool_policy
from core.truth_state import Project
from core.validate import Candidate, validate
from provider import ModelProvider
import progress as progress_mod
from storage import (
    append_delivery,
    delete_project,
    export_project,
    list_projects,
    load_project,
    save_project,
)

ROOT = Path(__file__).resolve().parent

app = FastAPI(
    title="CineMind AI",
    description="Grounded Creative Agent｜有事实约束的自主创作智能体",
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    # 审计 ISSUE-011 修复：allow_origins 中带端口通配符不生效，
    # 改用 allow_origin_regex 匹配任意本地端口
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------- 请求模型（Pydantic 强 Schema）----------------

class CreateProjectRequest(BaseModel):
    id: str | None = None
    title: str = "未命名项目"
    brief: dict[str, Any] = Field(default_factory=dict)


class ChatRequest(BaseModel):
    message: str
    task_type: str = "create"
    base_version: str | None = None      # 并发版本校验（30 章 §22.4）
    output_mode: str = "execution"       # execution / director / concise
    # §8.1 L2 触发条件：复杂任务 | 用户要求 | L1 后抽样。默认走 L1 确定性校验
    # （纯程序，毫秒级）；用户显式开启才跑 L2（新上下文独立审查，+1 次 LLM 调用）。
    # 这不违反哲学 #7：L1 不是 AI 自验，用户主动要求时 L2 独立审查照常执行。
    enable_l2: bool = False
    profile: dict[str, Any] | None = None


class ValidateRequest(BaseModel):
    candidate: dict[str, Any]
    profile: dict[str, Any] | None = None


# ---------------- 工具函数 ----------------

def _get_project(project_id: str) -> Project:
    try:
        return load_project(project_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"项目不存在：{project_id}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _current_version(project: Project) -> str:
    """版本标识：历史+事实+事件联合计数。

    审计 ISSUE-012 修复：此前仅计 history 恒为 0，409 并发保护形同虚设；
    工具写入 facts/events 后版本自然变化，可检测并发覆盖。
    """
    return f"{len(project.history)}:{len(project.facts)}:{len(project.events)}"


# ---------------- API 路由 ----------------

@app.get("/api/health")
def health() -> dict[str, Any]:
    """健康检查：只暴露配置状态，绝不暴露密钥。"""
    s = Settings.from_env()
    profile: dict[str, Any] = {}
    profile_error = None
    try:
        profile = load_model_profile(s.llm_model)
    except Exception as exc:                      # 档案缺失必须显式报告
        profile_error = str(exc)
    return {
        "status": "ok",
        "llm": {
            "base_url": s.llm_base_url,
            "model": s.llm_model,
            "key_configured": bool(s.llm_api_key),   # 只给布尔，不给明文
            "rate_limit_rpm": s.rate_limit_rpm,
            "profile_loaded": bool(profile),
            "profile_error": profile_error,
        },
        "constitution_loaded": (ROOT / "constitution.md").exists(),
        "storage_dir": str(ROOT / "data" / "projects"),
    }


@app.post("/api/projects", status_code=201)
def create_project(req: CreateProjectRequest) -> dict[str, Any]:
    import uuid
    project_id = req.id or f"proj_{uuid.uuid4().hex[:12]}"
    try:
        project = Project(id=project_id, title=req.title, brief=req.brief)
        save_project(project)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"id": project.id, "title": project.title, "created_at": project.created_at}


@app.get("/api/projects")
def list_all_projects() -> dict[str, Any]:
    projects = list_projects()
    return {"total": len(projects), "projects": projects}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict[str, Any]:
    return _get_project(project_id).model_dump(mode="json")


@app.delete("/api/projects/{project_id}")
def remove_project(project_id: str) -> dict[str, Any]:
    if not delete_project(project_id):
        raise HTTPException(status_code=404, detail=f"项目不存在：{project_id}")
    return {"deleted": project_id}


@app.get("/api/projects/{project_id}/state")
def get_state(project_id: str) -> dict[str, Any]:
    project = _get_project(project_id)
    return {
        "facts": [f.model_dump(mode="json") for f in project.facts],
        "constraints": [c.model_dump(mode="json") for c in project.constraints],
        "events": [e.model_dump(mode="json") for e in project.events],
        "state": project.state.model_dump(mode="json") if project.state else None,
        "evidence": [e.model_dump(mode="json") for e in project.evidence],
    }


@app.get("/api/projects/{project_id}/versions")
def get_versions(project_id: str) -> dict[str, Any]:
    project = _get_project(project_id)
    history = [h.model_dump(mode="json") for h in project.history]
    return {"total": len(history), "versions": history}


@app.post("/api/projects/{project_id}/validate")
def validate_project(project_id: str, req: ValidateRequest) -> dict[str, Any]:
    """纯程序 L1 校验（不调用 LLM），供前端"重新检查"按钮使用。"""
    project = _get_project(project_id)
    try:
        candidate = Candidate.model_validate(req.candidate)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"候选结构非法：{exc}")
    report = validate(project, candidate, profile=req.profile)
    return report.model_dump(mode="json")


@app.post("/api/projects/{project_id}/chat")
async def chat(project_id: str, req: ChatRequest) -> Any:
    """创作主入口：Agent 循环 → L1 → L2 → 四态报告，落盘留痕。"""
    project = _get_project(project_id)
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="message 不得为空")
    if req.base_version and req.base_version != _current_version(project):
        raise HTTPException(
            status_code=409,
            detail="版本冲突：项目已被其他窗口修改，请刷新后重试（禁止覆盖）",
        )
    prog = progress_mod.begin(project_id)  # 开始追踪：前端可轮询真实阶段
    try:
        provider = ModelProvider(progress=prog)
        agent = Agent(provider, project, enable_l2=req.enable_l2, progress=prog)
        delivery = await agent.run(
            req.message, task_type=req.task_type, profile=req.profile,
            output_mode=req.output_mode,
        )
        payload = delivery.to_dict()
        payload["output_mode"] = req.output_mode
        # 审计 ISSUE-003 修复：落盘 Agent 持有的同一 project 对象（工具写入+交付一次保存）
        append_delivery(project, payload)
        prog.finish(f"创作完成：{delivery.status.value}，{delivery.steps} 步")
        return payload
    except Exception as exc:
        # 异常不丢失项目：项目文件此前已保存，此处只如实返回错误
        prog.fail(str(exc))
        return JSONResponse(
            status_code=502,
            content={"error": f"创作失败：{exc}", "project_id": project_id},
        )


@app.get("/api/progress/{project_id}")
def get_progress(project_id: str) -> dict[str, Any]:
    """查询创作实时进度；无进行中任务时返回 idle。"""
    snap = progress_mod.snapshot(project_id)
    if snap is None:
        return {"status": "idle", "stage": "idle", "label": "空闲",
                "detail": "当前没有进行中的创作", "elapsed": 0}
    return snap


@app.post("/api/projects/{project_id}/export")
def export_project_api(project_id: str) -> dict[str, Any]:
    try:
        return export_project(project_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"项目不存在：{project_id}")


# ---------------- 静态前端（注册在 API 之后，避免拦截 /api/*）----------------

_FRONTEND = ROOT / "frontend"
if _FRONTEND.exists():
    app.mount("/", StaticFiles(directory=str(_FRONTEND), html=True), name="frontend")


# ---------------- CLI ----------------

def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn
    s = Settings.from_env()
    print(f"[CineMind] 启动 http://{args.host}:{args.port}  |  model={s.llm_model}  |  RPM={s.rate_limit_rpm}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


def cmd_doctor(_args: argparse.Namespace) -> None:
    """环境自检：逐项报告，不静默跳过。"""
    s = Settings.from_env()
    print("=== CineMind 环境自检 ===")
    print(f"[{'OK' if s.llm_api_key else 'FAIL'}] LLM_API_KEY {'已配置' if s.llm_api_key else '未配置（.env 或环境变量）'}")
    try:
        p = load_model_profile(s.llm_model)
        print(f"[OK] 模型能力档案 {s.llm_model}（{len(p.get('capabilities', {}))} 项能力）")
    except Exception as exc:
        print(f"[FAIL] 模型能力档案：{exc}")
    print(f"[{'OK' if (ROOT / 'constitution.md').exists() else 'FAIL'}] 导演宪法 constitution.md")
    print(f"[{'OK' if _FRONTEND.exists() else 'FAIL'}] 前端目录 frontend/")
    try:
        import imageio_ffmpeg
        print(f"[OK] FFmpeg {imageio_ffmpeg.get_ffmpeg_exe()}")
    except Exception as exc:
        print(f"[WARN] FFmpeg 不可用：{exc}（M4 媒体分析受限）")
    print(f"[OK] 项目目录 {ROOT / 'data' / 'projects'}")
    print(f"[INFO] 限速 {s.rate_limit_rpm} RPM，单次完整创作（含 L2）可能需要 60 秒以上")


def cmd_chat(args: argparse.Namespace) -> None:
    project = _get_project(args.project_id)
    provider = ModelProvider()
    agent = Agent(provider, project, enable_l2=not args.no_l2)
    delivery = asyncio.run(agent.run(args.message, task_type=args.task_type))
    payload = delivery.to_dict()
    append_delivery(project, payload)  # ISSUE-003：同一对象一次落盘
    print(payload["text"])
    print(f"\n[状态 {payload['status']} | 步骤 {payload['steps']} | L2 {'是' if payload.get('l2_review') else '否'}]")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="cinemind", description="CineMind AI 运行入口")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="启动 Web 服务")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.set_defaults(func=cmd_serve)

    p_doctor = sub.add_parser("doctor", help="环境自检")
    p_doctor.set_defaults(func=cmd_doctor)

    p_chat = sub.add_parser("chat", help="命令行创作")
    p_chat.add_argument("project_id")
    p_chat.add_argument("message")
    p_chat.add_argument("--task-type", default="create")
    p_chat.add_argument("--no-l2", action="store_true", help="关闭 L2 独立审查（调试用，不建议）")
    p_chat.set_defaults(func=cmd_chat)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
