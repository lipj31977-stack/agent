from __future__ import annotations

from ..schemas import Handoff, RouterDecision


class AgentRouter:
    ALLOWED_AGENTS = {
        "chief_editor",
        "researcher",
        "character_curator",
        "writer",
        "reviewer",
    }

    def route(
        self,
        *,
        has_sources: bool,
        character_count: int,
        needs_review: bool = True,
    ) -> RouterDecision:
        selected = ["chief_editor"]
        if has_sources:
            selected.append("researcher")
        if character_count:
            selected.append("character_curator")
        selected.append("writer")
        if needs_review:
            selected.append("reviewer")
        return RouterDecision(
            selected_agents=selected,
            reason="依据资料、人物数量和审核要求生成最小执行路径。",
            confidence=1.0,
        )


class HandoffGuard:
    def __init__(self, *, max_hops: int = 8) -> None:
        self.max_hops = max_hops

    def validate(self, handoff: Handoff) -> None:
        if handoff.from_agent not in AgentRouter.ALLOWED_AGENTS:
            raise ValueError(f"未知来源 Agent：{handoff.from_agent}")
        if handoff.to_agent not in AgentRouter.ALLOWED_AGENTS:
            raise ValueError(f"未知目标 Agent：{handoff.to_agent}")
        if handoff.from_agent == handoff.to_agent:
            raise ValueError("禁止 Agent 向自身 handoff。")
        if handoff.hop_count >= self.max_hops:
            raise RuntimeError("Handoff 已达到最大跳数。")
