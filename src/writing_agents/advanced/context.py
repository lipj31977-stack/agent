from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


ContextStrategy = Literal["full", "summary", "retrieval"]


@dataclass(frozen=True)
class AgentProtocol:
    agent_id: str
    readable_fields: set[str]
    writable_fields: set[str]
    strategy: ContextStrategy = "retrieval"
    max_characters: int = 16_000

    def build_context(
        self,
        state: dict[str, Any],
        *,
        summary: str = "",
        retrieved: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self.strategy == "summary":
            return {"summary": summary[: self.max_characters]}
        source = retrieved if self.strategy == "retrieval" else state
        context = {
            key: source[key]
            for key in self.readable_fields
            if key in source
        }
        text = repr(context)
        if len(text) > self.max_characters:
            return {"truncated_context": text[: self.max_characters]}
        return context

    def validate_update(self, update: dict[str, Any]) -> None:
        forbidden = set(update) - self.writable_fields
        if forbidden:
            raise PermissionError(
                f"Agent {self.agent_id} 无权写入：{sorted(forbidden)}"
            )
