"""外接 LLM 路由与多适配器抽象（蓝图 §三 L8、§七 P2）。

依据：用户诉求「自动化的，它可以接外接 LLM 模型」；蓝图「provider/router.py + adapters」。
纪律：
  - 路由表来自 config/routing.yaml（YAML 数据即能力，增删模型不改 Python 引擎）；
  - 密钥只从 env 读取；能力档案缺失或能力未显式 true → 不可用，禁止静默放行；
  - 默认单模型单次填表（绕开 1 RPM），支持按任务类型主备 fallback；
  - 所有尝试与失败原因留痕，全部失败抛真实错误，不伪造结果。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml

from config import Settings, capability_supported, load_model_profile

ROUTING_PATH = Path(__file__).resolve().parent.parent / "config" / "routing.yaml"


class LLMProvider(Protocol):
    """统一生成协议：任何外接模型适配器实现该接口即可接入路由。"""

    def generate(self, messages: list[dict[str, Any]], **kwargs: Any) -> Any: ...


@dataclass
class RouteAttempt:
    adapter: str
    model_id: str
    status: str
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"adapter": self.adapter, "model_id": self.model_id,
                "status": self.status, "error": self.error}


@dataclass
class RouteDecision:
    task_type: str
    status: str
    adapter: str = ""
    model_id: str = ""
    attempts: list[RouteAttempt] = field(default_factory=list)
    response: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {"task_type": self.task_type, "status": self.status,
                "adapter": self.adapter, "model_id": self.model_id,
                "attempts": [a.to_dict() for a in self.attempts]}


class OpenAICompatAdapter:
    """OpenAI 兼容端点适配器：复用已有 ModelProvider 的限速/重试/能力档案。"""

    def __init__(self, adapter_id: str, cfg: dict[str, Any]):
        self.adapter_id = adapter_id
        self.cfg = cfg
        self._provider: Any = None
        self.profile: dict[str, Any] = {}
        self.error: str = ""

    def available(self) -> bool:
        key_env = self.cfg.get("api_key_env", "")
        if not key_env or not os.getenv(key_env):
            self.error = f"未配置密钥环境变量 {key_env}"
            return False
        profile_id = self.cfg.get("profile")
        if profile_id:
            try:
                self.profile = load_model_profile(profile_id)
            except Exception as exc:
                self.error = str(exc)
                return False
        else:
            self.error = "缺少能力档案（adapters.*.profile 为空），禁止静默放行"
            return False
        self.error = ""
        return True

    @property
    def model_id(self) -> str:
        return self.cfg.get("profile") or os.getenv(self.cfg.get("model_env", ""), "unknown")

    def generate(self, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        if not self.available():
            raise RuntimeError(f"适配器 {self.adapter_id} 不可用：{self.error}")
        if self._provider is None:
            from provider import ModelProvider
            settings = Settings(
                llm_base_url=os.getenv(self.cfg.get("base_url_env", ""),
                                       "https://api.beatapi.io/v1").rstrip("/"),
                llm_api_key=os.getenv(self.cfg.get("api_key_env", ""), ""),
                llm_model=os.getenv(self.cfg.get("model_env", ""),
                                    self.cfg.get("profile", "")),
                rate_limit_rpm=int(os.getenv(self.cfg.get("rpm_env", ""), "1") or 1),
                retry_after_seconds=int(os.getenv(self.cfg.get("retry_env", ""), "60") or 60),
            )
            self._provider = ModelProvider(settings)
        return self._provider.generate(messages, **kwargs)

    def supports(self, capability: str) -> bool:
        return capability_supported(self.profile, capability)


class ModelRouter:
    def __init__(self, config_path: Path | None = None,
                 adapters: dict[str, LLMProvider] | None = None):
        self.config = yaml.safe_load((config_path or ROUTING_PATH).read_text(encoding="utf-8"))
        self._injections = adapters or {}
        self.adapters: dict[str, Any] = {}
        for aid, cfg in self.config.get("adapters", {}).items():
            if aid in self._injections:
                self.adapters[aid] = self._injections[aid]
            else:
                self.adapters[aid] = OpenAICompatAdapter(aid, cfg)

    def inspect(self) -> dict[str, Any]:
        out = {}
        for aid, ad in self.adapters.items():
            avail = True if aid in self._injections else ad.available()
            out[aid] = {"available": avail, "model_id": getattr(ad, "model_id", aid),
                        "error": getattr(ad, "error", "")}
        return {"version": self.config.get("version"), "mode": self.config.get("mode"),
                "routes": self.config.get("routes", {}), "adapters": out}

    def route(self, task_type: str, messages: list[dict[str, Any]], *,
              capability: str | None = None, **kwargs: Any) -> RouteDecision:
        order = self.config.get("routes", {}).get(task_type)
        if not order:
            return RouteDecision(task_type=task_type, status="UNKNOWN",
                                 attempts=[RouteAttempt("", "", "UNKNOWN",
                                                        f"任务类型未登记路由：{task_type}")])
        attempts: list[RouteAttempt] = []
        for aid in order:
            ad = self.adapters.get(aid)
            if ad is None:
                attempts.append(RouteAttempt(aid, "", "UNKNOWN", "适配器未登记"))
                continue
            if aid not in self._injections and not ad.available():
                attempts.append(RouteAttempt(aid, getattr(ad, "model_id", ""),
                                             "UNKNOWN", getattr(ad, "error", "不可用")))
                continue
            model_id = getattr(ad, "model_id", aid)
            if capability and hasattr(ad, "supports") and not ad.supports(capability):
                attempts.append(RouteAttempt(aid, model_id, "UNKNOWN",
                                             f"能力档案未确认支持 {capability}，禁止静默放行"))
                continue
            try:
                resp = ad.generate(messages, **kwargs)
                attempts.append(RouteAttempt(aid, model_id, "PASS"))
                return RouteDecision(task_type=task_type, status="PASS", adapter=aid,
                                     model_id=model_id, attempts=attempts, response=resp)
            except Exception as exc:
                attempts.append(RouteAttempt(aid, model_id, "FAIL", str(exc)))
        return RouteDecision(task_type=task_type, status="UNKNOWN", attempts=attempts)
