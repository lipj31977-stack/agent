from __future__ import annotations

from ..runtime import ProgressCallback, _workflow_state
from ..schemas import ApprovalDecision, WorkflowState
from ..single_agent import run_single_agent_project


class SingleAgentOrchestrator:
    name = "single_agent"

    def start(
        self,
        project_id: str,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> WorkflowState:
        return run_single_agent_project(
            project_id,
            progress_callback=progress_callback,
        )

    def resume(
        self,
        project_id: str,
        decision: ApprovalDecision,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> WorkflowState:
        raise ValueError("单 Agent 基线没有人工审批节点。")

    def get_state(self, project_id: str) -> WorkflowState:
        return _workflow_state(project_id)
