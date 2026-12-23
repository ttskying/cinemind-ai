"""外接 LLM 路由层（L8）。"""

from routing.router import LLMProvider, ModelRouter, OpenAICompatAdapter, RouteDecision

__all__ = ["LLMProvider", "ModelRouter", "OpenAICompatAdapter", "RouteDecision"]
