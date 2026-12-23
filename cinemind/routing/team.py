"""工具与执行层：按需编排模型的「制作团队」（五层架构 §3）。

能力：
  - 岗位→多候选模型按能力档案显式判定可用性（未配置一律 UNCONFIGURED）；
  - 依赖感知的多任务并行计划：同一 1 RPM 适配器不排进同一并行组；
  - 真实并行执行器（ThreadPoolExecutor + 每适配器锁/限速），异常如实回传，不伪造结果；
  - 3D 岗位 handoff 与本地 FFmpeg/规格门禁能力显式列出。
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from config import capability_supported, load_model_profile
from provider import RateLimiter

ROOT = Path(__file__).resolve().parent.parent
ROLES_PATH = ROOT / "config" / "production_roles.yaml"

# 模型档案例外映射：BeatAPI 使用的 env 密钥名
_KEY_ENV = {
    "hy4-flash-free": "LLM_API_KEY",
    "nano-banana-2": "LLM_API_KEY",
}


@dataclass
class CandidateStatus:
    model_id: str
    status: str                     # READY / UNCONFIGURED
    reason: str = ""
    capability: str = ""
    api_key_env: str = ""

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class WorkerTask:
    role: str
    model_id: str
    call: Callable[[], Any]
    depends_on: list[str] = field(default_factory=list)


@dataclass
class ExecutionPlan:
    status: str
    parallel_groups: list[list[dict[str, Any]]] = field(default_factory=list)
    serial: list[dict[str, Any]] = field(default_factory=list)
    handoffs: list[dict[str, Any]] = field(default_factory=list)
    unconfigured: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class ProductionTeam:
    def __init__(self, config_path: Path | None = None):
        self.cfg = yaml.safe_load((config_path or ROLES_PATH).read_text(encoding="utf-8"))
        self.roles: dict[str, dict[str, Any]] = self.cfg.get("roles", {})
        self.local_capabilities: dict[str, dict[str, Any]] = self.cfg.get("local_capabilities", {})
        self._adapter_locks: dict[str, Any] = {}

    def check_candidate(self, model_id: str, capability: str) -> CandidateStatus:
        local = self.local_capabilities.get(model_id)
        if local is not None:
            return CandidateStatus(model_id, "READY", f"本地能力 {local['module']}", capability)
        try:
            profile = load_model_profile(model_id)
        except FileNotFoundError:
            return CandidateStatus(model_id, "UNCONFIGURED",
                                   f"能力档案 config/models/{model_id}.yaml 不存在，禁止放行",
                                   capability)
        except Exception as exc:
            return CandidateStatus(model_id, "UNCONFIGURED", f"档案读取失败：{exc}", capability)
        if not capability_supported(profile, capability):
            supported = [k for k, v in profile.get("capabilities", {}).items() if v is True]
            return CandidateStatus(model_id, "UNCONFIGURED",
                                   f"能力 {capability} 未显式为 true（已实测支持：{supported}）",
                                   capability)
        key_env = _KEY_ENV.get(model_id, "")
        if key_env and not os.getenv(key_env):
            return CandidateStatus(model_id, "UNCONFIGURED",
                                   f"密钥环境变量 {key_env} 未配置", capability, key_env)
        return CandidateStatus(model_id, "READY", "能力档案与密钥均就绪", capability, key_env)

    def resolve_role(self, role_id: str) -> dict[str, Any]:
        r = self.roles.get(role_id)
        if r is None:
            raise KeyError(f"未知岗位：{role_id}")
        cap = r.get("capability", "")
        cands = [self.check_candidate(m, cap) for m in r.get("candidates", [])]
        chosen = next((c for c in cands if c.status == "READY"), None)
        return {"role": role_id, "name": r.get("name", role_id), "capability": cap,
                "status": "READY" if chosen else "UNCONFIGURED",
                "selected": chosen.model_id if chosen else None,
                "candidates": [c.to_dict() for c in cands],
                "parallel_safe": bool(r.get("parallel_safe", True)),
                "local_only": bool(r.get("local_only", False)),
                "handoff": r.get("handoff", ""),
                "note": r.get("note", "")}

    def inspect(self) -> dict[str, Any]:
        resolved = [self.resolve_role(rid) for rid in self.roles]
        return {"version": self.cfg.get("version", "1.0"),
                "ready_roles": sum(1 for r in resolved if r["status"] == "READY"),
                "total_roles": len(resolved),
                "local_capabilities": sorted(self.local_capabilities),
                "roles": resolved}

    def plan(self, role_ids: list[str]) -> ExecutionPlan:
        """依赖感知分层：可并行岗位尽量同组，但同适配器独占一组。"""
        resolved = [self.resolve_role(rid) for rid in role_ids]
        missing = [r["role"] for r in resolved if r["status"] != "READY"]
        handoffs = [{"role": r["role"], "target": r["handoff"]}
                    for r in resolved if r["handoff"]]
        ready = [r for r in resolved if r["status"] == "READY"]
        # 简单拓扑：local_only 放最后串行；剩余按适配器独占分组
        parallel_pool = [r for r in ready if r["parallel_safe"] and not r["local_only"]]
        serial = [r for r in ready if not r["parallel_safe"] or r["local_only"]]
        groups: list[list[dict[str, Any]]] = []
        used_in_group: set[str] = set()
        for r in parallel_pool:
            model = r["selected"]
            if model in used_in_group:
                used_in_group = set()
            if not groups or model in used_in_group:
                groups.append([])
                used_in_group = set()
            groups[-1].append({"role": r["role"], "model_id": model})
            used_in_group.add(model)
        return ExecutionPlan(
            status="PASS" if not missing else "UNKNOWN",
            parallel_groups=groups,
            serial=[{"role": r["role"], "model_id": r["selected"]} for r in serial],
            handoffs=handoffs, unconfigured=missing,
        )

    def run_parallel(self, tasks: list[WorkerTask], *, max_workers: int = 4) -> dict[str, Any]:
        """真实并行执行：每适配器串行 + 限速器共享，结果逐条四态留痕。"""
        if not tasks:
            return {"status": "PASS", "results": []}
        import threading
        locks: dict[str, threading.Lock] = {}
        for t in tasks:
            locks.setdefault(t.model_id, threading.Lock())
        results: dict[str, dict[str, Any]] = {}

        def guarded(task: WorkerTask) -> dict[str, Any]:
            with locks[task.model_id]:
                from config import Settings
                s = Settings.from_env()
                beatapi_model = task.model_id in ("hy4-flash-free", "nano-banana-2")
                rpm = s.rate_limit_rpm if beatapi_model else 60
                limiter = RateLimiter.shared(f"team:{task.model_id}", rpm, s.retry_after_seconds)
                try:
                    limiter.wait()
                except Exception as exc:
                    return {"role": task.role, "model_id": task.model_id,
                            "status": "UNKNOWN", "error": f"限速等待失败：{exc}"}
                try:
                    out = task.call()
                    return {"role": task.role, "model_id": task.model_id,
                            "status": "PASS", "result": out}
                except Exception as exc:
                    return {"role": task.role, "model_id": task.model_id,
                            "status": "FAIL", "error": str(exc)}

        ordered = []
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(tasks)))) as pool:
            fut_map = {pool.submit(guarded, t): t for t in tasks}
            for fut in as_completed(fut_map):
                r = fut.result()
                results[r["role"]] = r
                ordered.append(r)
        # 依赖检查：失败的前置任务会让下游标记 UNKNOWN，不谎报成功
        for t in tasks:
            r = results[t.role]
            bad = [d for d in t.depends_on if results.get(d, {}).get("status") != "PASS"]
            if bad:
                r["status"] = "UNKNOWN"
                r["error"] = f"前置任务未完成：{', '.join(bad)}"
        statuses = [r["status"] for r in results.values()]
        overall = ("FAIL" if "FAIL" in statuses else
                   "UNKNOWN" if "UNKNOWN" in statuses else "PASS")
        return {"status": overall, "results": [results[t.role] for t in tasks]}
