"""统一模型适配层：OpenAI 兼容接口 + 限速节流 + 能力归一化。

依据：ADR-001（顶层模块例外）、收敛版 §13.3 主循环 llm.generate、
30 章规格书 §17 统一 ModelProvider / ModelResponse 接口。
纪律：密钥只从 config.Settings 读取；unknown 能力禁止静默放行；
      reasoning_content 与 content 分离；429 退避后才重试。

实测基线（2026-12-21, hy4-flash-free）：
  - 工具调用 PASS（finish_reason=tool_calls）
  - JSON 模式 PASS（response_format=json_object）
  - 视觉 PASS（image_url data URI）
  - 限速 1 RPM（免费）/ 10 RPM（充值）
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from config import Settings, capability_supported, load_model_profile


@dataclass
class ModelResponse:
    """统一返回结构（30 章规格书 §17.1）。"""

    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    reasoning: str = ""
    structured: dict[str, Any] | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    model_id: str = ""
    finish_reason: str = ""

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


class RateLimiter:
    """按 RPM 的令牌节流：确保两次成功请求间隔 >= 60/rpm 秒。

    关键：限速器按 (base_url, model) 在类级共享。此前 app.py 每次 chat
    都 new ModelProvider()，导致 _last 归零、限速状态丢失，连续请求必撞
    平台 429 → 叠加退避 → 表现为"卡死"。共享后跨请求仍正确节流。
    """

    _registry: dict[str, "RateLimiter"] = {}
    _registry_lock = threading.Lock()

    @classmethod
    def shared(cls, key: str, rpm: int, retry_after: int) -> "RateLimiter":
        """按 endpoint 键返回共享限速器；RPM 变化时热更新参数。"""
        with cls._registry_lock:
            limiter = cls._registry.get(key)
            if limiter is None:
                limiter = cls(rpm, retry_after)
                cls._registry[key] = limiter
            else:
                # 配置热更新（如充值后 RPM 1→10）：更新间隔与退避
                limiter.rpm = max(1, rpm)
                limiter.interval = 60.0 / limiter.rpm
                limiter.retry_after = retry_after
            return limiter

    def __init__(self, rpm: int, retry_after: int):
        self.rpm = max(1, rpm)
        self.retry_after = retry_after
        self.interval = 60.0 / self.rpm
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self, on_tick: Callable[[float], None] | None = None) -> None:
        """等待令牌。on_tick 逐秒回报剩余秒数（不存实例状态，避免并发串扰）。"""
        with self._lock:
            now = time.monotonic()
            remaining = self.interval - (now - self._last)
            if remaining > 0:
                deadline = now + remaining
                # 逐秒分段 sleep，让进度显示能看到倒计时在动
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    if on_tick is not None:
                        on_tick(left)
                    time.sleep(min(1.0, left))
                if on_tick is not None:
                    on_tick(0.0)
            self._last = time.monotonic()


def _explain_http_error(status: int, body: str) -> str:
    """把上游 HTTP 错误翻译成可执行中文说明；绝不泄露 Authorization 头或密钥。"""
    upstream = ""
    try:
        obj = json.loads(body)
        err = obj.get("error") if isinstance(obj, dict) else None
        if isinstance(err, dict):
            upstream = str(err.get("message") or err.get("code") or "")
        elif isinstance(err, str):
            upstream = err
        elif isinstance(obj, dict):
            upstream = str(obj.get("message") or obj.get("detail") or "")
    except Exception:
        upstream = ""
    upstream = upstream.strip().replace("\n", " ")[:400]
    hint = {
        401: "API Key 无效或已过期（401）：检查 .env 的 LLM_API_KEY。",
        402: "模型账户余额不足（402）：充值或换用免费额度内模型。",
        403: "模型不可用或无访问权限（403）：检查 .env 的 LLM_MODEL 是否在当前账户可用列表内（免费账户只能使用免费列表模型）。",
    }.get(status, f"模型服务暂时不可用（{status}）：" if status >= 500 else f"模型请求被拒绝（{status}）：")
    return hint + ("上游说明：" + upstream if upstream else "")


class ModelProvider:
    """外接 LLM 的统一入口。所有能力来自模型档案，未知按不支持。"""

    def __init__(self, settings: Settings | None = None, progress: Any | None = None):
        self.settings = settings or Settings.from_env()
        self.settings.require_key()
        self.profile = load_model_profile(self.settings.llm_model)
        self.progress = progress  # 可选进度追踪器（progress.Progress），不注入时行为不变
        policy = self.profile.get("limits", {})
        rpm = policy.get("rate_limit_rpm") or self.settings.rate_limit_rpm
        retry = policy.get("retry_after_seconds") or self.settings.retry_after_seconds
        # 按 endpoint 共享限速器：跨请求/跨实例保持节流状态，避免撞 429
        key = f"{self.settings.llm_base_url}|{self.settings.llm_model}"
        self.limiter = RateLimiter.shared(key, rpm, retry)
        self._client = httpx.Client(
            base_url=self.settings.llm_base_url,
            headers={"Authorization": f"Bearer {self.settings.llm_api_key}"},
            timeout=self.settings.llm_timeout_seconds,  # 默认 180s，容纳 reasoning 长创作
        )
        self._max_retries = 3

    def supports(self, capability: str) -> bool:
        return capability_supported(self.profile, capability)

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        """带 429 退避与超时重试的 POST。"""
        last_exc: Exception | None = None
        for attempt in range(self._max_retries):
            # 限速等待逐秒回报；无 progress 时 on_tick=None，行为与原来一致
            tick = self.progress.mark_wait if self.progress is not None else None
            self.limiter.wait(on_tick=tick)
            try:
                resp = self._client.post("/chat/completions", json=payload)
            except httpx.ReadTimeout as exc:
                last_exc = exc
                if attempt < self._max_retries - 1:
                    continue
                raise RuntimeError(
                    f"模型响应超时（已重试 {self._max_retries} 次，单次上限 "
                    f"{self.settings.llm_timeout_seconds}s）："
                    "平台繁忙或创作链过长。请稍后重试；若频繁发生，"
                    "建议升级 RPM 配额或关闭 L2 独立审查。"
                ) from exc
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt < self._max_retries - 1:
                    continue
                raise RuntimeError(f"模型连接超时：{exc}") from exc
            if resp.status_code >= 400:
                detail = _explain_http_error(resp.status_code, resp.text)
                if resp.status_code == 429:
                    if attempt < self._max_retries - 1:
                        # 不再额外 sleep(retry_after)：下一轮循环开头的 limiter.wait()
                        # 已按 interval（=retry_after=60s）等待。双重 sleep 会让一次
                        # 429 退化成 120s，连续两次即 240s，表现为"卡死"。
                        continue
                    base = "模型限流：重试耗尽（429），请降低调用频率或升级配额。"
                    up = "上游说明：" + detail.split("上游说明：", 1)[1] if "上游说明：" in detail else ""
                    raise RuntimeError(base + up)
                raise RuntimeError(detail)
            return resp.json()
        raise RuntimeError("模型请求失败")

    def generate(
        self,
        messages: list[dict[str, Any]],
        *,
        system: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        json_mode: bool = False,
        max_tokens: int | None = None,
        temperature: float = 0.3,
    ) -> ModelResponse:
        """统一生成入口。tools 需为 OpenAI function 定义列表。"""
        full_messages: list[dict[str, Any]] = []
        if system:
            if not self.profile.get("prompt", {}).get("system_prompt_support", True):
                # 不支持 system 时降级为 user 首条，不静默丢弃
                full_messages.append({"role": "user", "content": system})
            else:
                full_messages.append({"role": "system", "content": system})
        full_messages.extend(messages)

        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": full_messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        # 工具调用：能力未确认则不注入（禁止静默放行）
        if tools:
            if not self.supports("function_calling"):
                raise RuntimeError("模型未确认支持 function_calling，拒绝注入工具")
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if json_mode:
            if not self.supports("structured_output"):
                raise RuntimeError("模型未确认支持 structured_output，拒绝 JSON 模式")
            payload["response_format"] = {"type": "json_object"}

        data = self._post(payload)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message", {})
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content") or ""

        tool_calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            tool_calls.append({
                "id": tc.get("id"),
                "name": fn.get("name"),
                "arguments": fn.get("arguments"),
            })

        structured = None
        if json_mode and content:
            import json
            try:
                structured = json.loads(content)
            except json.JSONDecodeError:
                structured = None

        return ModelResponse(
            text=content,
            tool_calls=tool_calls,
            reasoning=reasoning,
            structured=structured,
            usage=data.get("usage", {}),
            model_id=data.get("model", self.settings.llm_model),
            finish_reason=choice.get("finish_reason", ""),
        )

    def vision_answer(self, question: str, images: list[str]) -> str:
        """视觉问答：images 为 data URI 或 URL。"""
        if not self.supports("vision"):
            raise RuntimeError("模型未确认支持 vision，拒绝视觉调用")
        content: list[dict[str, Any]] = [{"type": "text", "text": question}]
        for img in images:
            content.append({"type": "image_url", "image_url": {"url": img}})
        resp = self.generate([{"role": "user", "content": content}])
        return resp.text
