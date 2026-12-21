"""创作进度追踪：按项目记录真实执行阶段，供前端轮询显示。

设计原则：
  - 进度反映真实阶段（上下文→LLM→限速等待→L1→L2→交付），不是假计时器；
  - 线程安全：Agent 在 asyncio.to_thread 的工作线程里更新，HTTP 在事件循环读；
  - 松耦合：Agent / provider 通过可选注入更新，不注入时行为不变（兼容 Mock 测试）；
  - 完成/失败都要留下终态，避免前端永远轮询。

依据：用户诉求"增加过程执行进度和实时情况显示，否则一直等不知道是否正常"。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

# 阶段码 → (显示标签, 默认说明)。前端直接消费 label / detail。
STAGES: dict[str, tuple[str, str]] = {
    "queued": ("排队中", "请求已接收，等待执行"),
    "context": ("加载项目上下文", "读取事实、约束、相关经验"),
    "llm": ("AI 正在创作", "生成创作方案（可能触发限速等待）"),
    "limit_wait": ("限速等待中", "免费模型 1 次/分钟，等待令牌恢复"),
    "l1": ("L1 确定性校验", "程序校验时间 / 数量 / 引用 / 锁定字段"),
    "l2": ("L2 独立审查", "新上下文对抗式找错"),
    "delivery": ("生成交付报告", "汇总四态结论"),
    "done": ("完成", ""),
    "error": ("失败", ""),
}


class Progress:
    """单个项目的进度状态（线程安全）。"""

    def __init__(self, project_id: str):
        self.project_id = project_id
        self._lock = threading.RLock()
        self.stage = "queued"
        self.label, self.detail = STAGES["queued"]
        self.status = "running"  # running / done / error
        self.started_at = time.time()
        self.updated_at = self.started_at
        self.steps = 0
        self.llm_calls = 0
        self.wait_remaining = 0.0  # 限速剩余秒数（等待中逐秒更新）
        self.note = ""  # 终态说明（成功摘要 / 错误原因）

    def update(
        self,
        stage: str,
        *,
        detail: str | None = None,
        steps: int | None = None,
        llm_calls: int | None = None,
        note: str | None = None,
    ) -> None:
        label, default_detail = STAGES.get(stage, (stage, ""))
        with self._lock:
            self.stage = stage
            self.label = label
            self.detail = detail if detail is not None else default_detail
            if steps is not None:
                self.steps = steps
            if llm_calls is not None:
                self.llm_calls = llm_calls
            if note is not None:
                self.note = note
            if stage != "limit_wait":
                self.wait_remaining = 0.0
            self.updated_at = time.time()

    def mark_wait(self, remaining: float) -> None:
        """限速等待逐秒回调：更新剩余秒数，让前端看到倒计时在动。"""
        with self._lock:
            self.stage = "limit_wait"
            self.label, default_detail = STAGES["limit_wait"]
            self.wait_remaining = max(0.0, remaining)
            self.detail = f"等待令牌恢复，约 {self.wait_remaining:.0f}s（免费模型 1 次/分钟）"
            self.updated_at = time.time()

    def finish(self, note: str = "") -> None:
        self.update("done", note=note)
        with self._lock:
            self.status = "done"
            self.wait_remaining = 0.0

    def fail(self, note: str) -> None:
        self.update("error", detail=note, note=note)
        with self._lock:
            self.status = "error"
            self.wait_remaining = 0.0

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            return {
                "project_id": self.project_id,
                "stage": self.stage,
                "label": self.label,
                "detail": self.detail,
                "status": self.status,
                "started_at": self.started_at,
                "updated_at": self.updated_at,
                "elapsed": round(now - self.started_at, 1),
                "steps": self.steps,
                "llm_calls": self.llm_calls,
                "wait_remaining": round(self.wait_remaining, 1),
                "note": self.note,
            }


# ---------------- 全局注册表（按项目隔离）----------------

_registry: dict[str, Progress] = {}
_registry_lock = threading.Lock()


def begin(project_id: str) -> Progress:
    """开始一次创作：重置该项目的进度（同一项目重复提交以最新为准）。"""
    with _registry_lock:
        p = Progress(project_id)
        _registry[project_id] = p
        return p


def get(project_id: str) -> Progress | None:
    with _registry_lock:
        return _registry.get(project_id)


def snapshot(project_id: str) -> dict[str, Any] | None:
    p = get(project_id)
    return p.to_dict() if p else None


def wait_tick_factory(progress: Progress | None) -> Callable[[float], None] | None:
    """给 RateLimiter 用的逐秒回调；无进度对象时返回 None（保持原行为）。"""
    if progress is None:
        return None
    return progress.mark_wait
