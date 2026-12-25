"""项目持久化层：data/projects/{id}.json，原子写入 + 崩溃安全。

依据：收敛版 §4.1 Project 根对象、§6.2 项目记忆（可回滚可审计）；
      30 章规格书 §18.4 项目文件目录（L3 参考补充）。
纪律：只存项目数据与四态交付，绝不存 API 密钥。

追溯矩阵（待更新）：
  R049 入口层 storage -> Project 落盘往返一致
  R050 原子写入      -> 中断不留半截 JSON
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
import re
import tempfile
from pathlib import Path
from typing import Any

from core.truth_state import Project

ROOT = Path(__file__).resolve().parent
PROJECTS_DIR = ROOT / "data" / "projects"
_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def _project_path(project_id: str) -> Path:
    if not _SAFE_ID.match(project_id):
        raise ValueError(f"非法 project_id：{project_id!r}（仅允许字母数字下划线连字符，≤64 字符）")
    return PROJECTS_DIR / f"{project_id}.json"


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    """同目录临时文件 + os.replace，避免崩溃留下半截 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_project(project: Project) -> Path:
    """保存项目（整份快照）。R5 差异压缩为 backlog，V1 用快照。"""
    path = _project_path(project.id)
    _atomic_write(path, {"kind": "project", "project": project.model_dump(mode="json")})
    return path


def load_project(project_id: str) -> Project:
    path = _project_path(project_id)
    if not path.exists():
        raise FileNotFoundError(f"项目不存在：{project_id}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("kind") != "project":
        raise ValueError(f"项目文件格式非法：{path}")
    return Project.model_validate(raw["project"])


def list_projects() -> list[dict[str, Any]]:
    """返回项目摘要列表（不含完整 facts，便于前端快速渲染）。"""
    if not PROJECTS_DIR.exists():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(PROJECTS_DIR.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("kind") != "project":
                continue
            p = Project.model_validate(raw["project"])
            out.append({
                "id": p.id,
                "title": p.title,
                "created_at": p.created_at,
                "fact_count": len(p.facts),
                "constraint_count": len(p.constraints),
                "history_count": len(p.history),
            })
        except Exception:
            # 单个损坏文件不阻塞列表，但明确标记（不静默吞掉）
            out.append({"id": path.stem, "title": "(数据损坏)", "error": "无法解析项目文件"})
    return out


def delete_project(project_id: str) -> bool:
    path = _project_path(project_id)
    if not path.exists():
        return False
    path.unlink()
    return True


def append_delivery(project: Project, delivery: dict[str, Any]) -> None:
    """把四态交付追加到项目的 outputs 并落盘。

    审计 ISSUE-003 修复：接收 Agent 持有的同一 Project 对象，
    与工具写入（write_fact/update_state/write_event）合并为一次落盘事务，
    禁止重新 load 磁盘旧版本覆盖内存修改。
    """
    project.outputs.append(delivery)
    save_project(project)


def export_project(project_id: str) -> dict[str, Any]:
    """导出完整项目（含所有交付与历史），供下载/备份。"""
    project = load_project(project_id)
    return project.model_dump(mode="json")


# ---------------- 对话历史持久化（data/chats/{id}.json） ----------------
# 对话消息不再只依赖浏览器 localStorage：换浏览器 / 清缓存 / 换 origin 后仍可从服务端恢复。
CHATS_DIR = ROOT / "data" / "chats"
CHAT_LOG_MAX = 50
_ALLOWED_CHAT_KEYS = frozenset({
    "seq", "role", "kind", "text", "ts", "status", "checks", "honest",
    "steps", "l2", "failed", "next", "errorTitle", "needReload",
    "retryText", "expanded", "pending", "restored_from_outputs",
})


def _chat_path(project_id: str) -> Path:
    if not _SAFE_ID.match(project_id):
        raise ValueError(f"非法 project_id：{project_id!r}（仅允许字母数字下划线连字符，≤64 字符）")
    return CHATS_DIR / f"{project_id}.json"


def _pretty_output_text(text: str) -> str:
    """项目 outputs 中的候选常为 JSON 字符串，回填时美化并包成代码块，便于阅读。"""
    t = str(text or "")
    if t.lstrip().startswith("{"):
        try:
            obj = json.loads(t)
            return "```json\n" + json.dumps(obj, ensure_ascii=False, indent=2) + "\n```"
        except Exception:
            return t
    return t


def load_chat_log(project_id: str) -> dict[str, Any]:
    """读取对话历史；首次访问时从项目 outputs 回填历史交付，绝不虚构用户输入。"""
    path = _chat_path(project_id)
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("kind") == "chat_log":
                return {
                    "kind": "chat_log", "project_id": project_id,
                    "messages": list(raw.get("messages") or [])[-CHAT_LOG_MAX:],
                    "updated_at": raw.get("updated_at") or "",
                    "restored": bool(raw.get("restored")),
                }
        except Exception:
            pass  # 损坏文件按无历史处理，随后保存会原子覆盖
    msgs: list[dict[str, Any]] = []
    try:
        proj_path = _project_path(project_id)
        if proj_path.exists():
            raw = json.loads(proj_path.read_text(encoding="utf-8"))
            outs = (raw.get("project") or {}).get("outputs") or []
            for idx, o in enumerate(outs, 1):
                checks = ((o.get("report") or {}).get("checks")
                          or (o.get("validation") or {}).get("checks") or [])
                msgs.append({
                    "seq": idx, "role": "ai", "text": _pretty_output_text(o.get("text") or ""),
                    "status": o.get("status") or "", "checks": checks,
                    "honest": o.get("honest_note") or "", "steps": o.get("steps") or 0,
                    "l2": bool(o.get("l2_review")), "pending": False, "expanded": False,
                    "restored_from_outputs": True,
                })
    except Exception:
        msgs = []
    payload = {
        "kind": "chat_log", "project_id": project_id,
        "messages": msgs[-CHAT_LOG_MAX:],
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "restored": bool(msgs),
    }
    if msgs:
        _atomic_write(path, payload)
    return payload


def save_chat_log(project_id: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """保存对话历史（整份快照，≤50 条，原子写入）。"""
    path = _chat_path(project_id)
    clean: list[dict[str, Any]] = []
    for m in (messages or [])[-CHAT_LOG_MAX:]:
        if not isinstance(m, dict):
            continue
        item = {k: v for k, v in m.items() if k in _ALLOWED_CHAT_KEYS}
        if item.get("role") not in ("user", "ai", "system"):
            continue
        # 前端 msgSeq() 生成的 seq 可能是字符串 ID（如 my2uexloa3uv），必须原样保留
        seq = item.get("seq")
        if seq is None or seq == "" or isinstance(seq, bool):
            item["seq"] = len(clean) + 1
        elif isinstance(seq, int):
            item["seq"] = seq
        else:
            try:
                item["seq"] = int(seq)
            except (TypeError, ValueError):
                item["seq"] = str(seq)[:64]
        clean.append(item)
    payload = {
        "kind": "chat_log", "project_id": project_id, "messages": clean,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "restored": any(bool(x.get("restored_from_outputs")) for x in clean),
    }
    _atomic_write(path, payload)
    return payload


def delete_chat_log(project_id: str) -> bool:
    path = _chat_path(project_id)
    if not path.exists():
        return False
    path.unlink()
    return True
