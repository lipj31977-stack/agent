from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from src.config import LANGGRAPH_DB_PATH, ensure_data_dirs

from ..runtime import (
    ProgressCallback,
    _workflow_state,
    resume_writing_project,
    run_writing_project,
)
from ..schemas import ApprovalDecision, WorkflowState


class _GraphState(TypedDict, total=False):
    project_id: str
    decision: dict[str, Any] | None
    status: str
    checkpoint: str


class LangGraphOrchestrator:
    """LangGraph adapter using the same domain runtime and SQLite contracts."""

    name = "langgraph"

    def __init__(self) -> None:
        ensure_data_dirs()
        self._connection = sqlite3.connect(
            LANGGRAPH_DB_PATH,
            check_same_thread=False,
        )
        self._checkpointer = SqliteSaver(self._connection)
        self._graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(_GraphState)
        builder.add_node("execute", self._execute)
        builder.add_node("approval", self._approval)
        builder.add_edge(START, "execute")
        builder.add_conditional_edges(
            "execute",
            self._next_node,
            {"approval": "approval", "end": END},
        )
        builder.add_edge("approval", "execute")
        return builder.compile(checkpointer=self._checkpointer)

    @staticmethod
    def _execute(state: _GraphState) -> _GraphState:
        project_id = state["project_id"]
        raw_decision = state.get("decision")
        if raw_decision:
            result = resume_writing_project(
                project_id,
                ApprovalDecision(**raw_decision),
            )
        else:
            result = run_writing_project(project_id)
        return {
            "project_id": project_id,
            "decision": None,
            "status": result.status,
            "checkpoint": result.approval_checkpoint,
        }

    @staticmethod
    def _next_node(state: _GraphState) -> str:
        return "approval" if state.get("checkpoint") else "end"

    @staticmethod
    def _approval(state: _GraphState) -> _GraphState:
        decision = interrupt(
            {
                "project_id": state["project_id"],
                "checkpoint": state["checkpoint"],
            }
        )
        return {
            "project_id": state["project_id"],
            "decision": decision,
            "status": state["status"],
            "checkpoint": "",
        }

    @staticmethod
    def _config(project_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": project_id}}

    def start(
        self,
        project_id: str,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> WorkflowState:
        # Domain-level progress remains persisted even though graph events are
        # checkpointed separately.
        self._graph.invoke(
            {"project_id": project_id, "decision": None},
            self._config(project_id),
        )
        return _workflow_state(project_id)

    def resume(
        self,
        project_id: str,
        decision: ApprovalDecision,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> WorkflowState:
        self._graph.invoke(
            Command(resume=asdict(decision)),
            self._config(project_id),
        )
        return _workflow_state(project_id)

    def get_state(self, project_id: str) -> WorkflowState:
        return _workflow_state(project_id)
