from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol


PersistenceMode = Literal["per_invocation", "per_thread", "stateless"]


class AgentSubgraph(Protocol):
    name: str
    persistence_mode: PersistenceMode

    def invoke(self, state: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class FunctionSubgraph:
    name: str
    handler: Any
    input_keys: set[str]
    output_keys: set[str]
    persistence_mode: PersistenceMode = "per_invocation"

    def invoke(self, state: dict[str, Any]) -> dict[str, Any]:
        private_input = {
            key: state[key] for key in self.input_keys if key in state
        }
        output = self.handler(private_input)
        if not isinstance(output, dict):
            raise TypeError(f"子图 {self.name} 必须返回字典。")
        unexpected = set(output) - self.output_keys
        if unexpected:
            raise ValueError(
                f"子图 {self.name} 写入了未授权字段：{sorted(unexpected)}"
            )
        return output


class SubgraphRegistry:
    def __init__(self) -> None:
        self._items: dict[str, AgentSubgraph] = {}

    def register(self, subgraph: AgentSubgraph) -> None:
        if subgraph.name in self._items:
            raise ValueError(f"子图已注册：{subgraph.name}")
        self._items[subgraph.name] = subgraph

    def invoke(self, name: str, state: dict[str, Any]) -> dict[str, Any]:
        try:
            subgraph = self._items[name]
        except KeyError as exc:
            raise ValueError(f"未知子图：{name}") from exc
        return subgraph.invoke(state)
