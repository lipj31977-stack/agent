from __future__ import annotations

from functools import lru_cache

from .base import Orchestrator
from .custom import CustomOrchestrator


@lru_cache(maxsize=2)
def get_orchestrator(name: str) -> Orchestrator:
    if name == "custom":
        return CustomOrchestrator()
    if name == "langgraph":
        from .langgraph_impl import LangGraphOrchestrator

        return LangGraphOrchestrator()
    if name == "single_agent":
        from .single import SingleAgentOrchestrator

        return SingleAgentOrchestrator()
    raise ValueError(f"未知编排器：{name}")


__all__ = ["CustomOrchestrator", "Orchestrator", "get_orchestrator"]
