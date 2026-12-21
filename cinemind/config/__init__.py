"""CineMind config 包：环境变量 / .env / 模型能力档案 / 工具策略加载。

依据：收敛版 §12.2 模型能力档案、§7.3 工具策略。
纪律：密钥只从环境或 .env 读取，禁止硬编码；unknown 能力默认不支持。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """极简 .env 读取：只填未设置的环境变量，不覆盖外部注入。"""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


_load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    rate_limit_rpm: int
    retry_after_seconds: int
    llm_timeout_seconds: int = 180  # reasoning 模型长创作需 >60s，默认 180s

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            llm_base_url=os.getenv("LLM_BASE_URL", "https://api.beatapi.io/v1").rstrip("/"),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_model=os.getenv("LLM_MODEL", "hy4-flash-free"),
            rate_limit_rpm=int(os.getenv("LLM_RATE_LIMIT_RPM", "1")),
            retry_after_seconds=int(os.getenv("LLM_RETRY_AFTER_SECONDS", "60")),
            llm_timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "180")),
        )

    def require_key(self) -> None:
        if not self.llm_api_key:
            raise RuntimeError(
                "LLM_API_KEY 未配置：请在 .env 中填写，或通过环境变量注入（禁止硬编码）"
            )


def load_model_profile(model_id: str) -> dict[str, Any]:
    """读取模型能力档案；不存在则抛错，禁止静默降级。"""
    path = ROOT / "config" / "models" / f"{model_id}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"模型能力档案不存在：{path}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_tool_policy() -> dict[str, Any]:
    path = ROOT / "config" / "tool_policy.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def capability_supported(profile: dict[str, Any], name: str) -> bool:
    """能力判定：只有显式 true 才为支持，unknown / false 一律按不支持（§12.2）。"""
    return profile.get("capabilities", {}).get(name) is True
