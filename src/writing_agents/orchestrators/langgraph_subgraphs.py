from __future__ import annotations

import operator
from collections.abc import Callable
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send


class ParallelSubagentState(TypedDict):
    tasks: list[dict[str, Any]]
    branch_results: Annotated[list[dict[str, Any]], operator.add]


class BranchState(TypedDict):
    task: dict[str, Any]


def build_parallel_subagent_graph(
    worker: Callable[[dict[str, Any]], dict[str, Any]],
):
    """Build a real fan-out/fan-in graph with isolated branch state."""

    def run_branch(state: BranchState) -> dict[str, list[dict[str, Any]]]:
        task = state["task"]
        return {
            "branch_results": [
                {
                    "task_id": task["task_id"],
                    "output": worker(task),
                }
            ]
        }

    def dispatch(state: ParallelSubagentState):
        return [
            Send("branch", {"task": task})
            for task in sorted(
                state["tasks"],
                key=lambda item: item.get("order", 0),
            )
        ]

    builder = StateGraph(ParallelSubagentState)
    builder.add_node("branch", run_branch)
    builder.add_conditional_edges(START, dispatch, ["branch"])
    builder.add_edge("branch", END)
    return builder.compile()
