from __future__ import annotations

from ..runtime import (
    ProgressCallback,
    _workflow_state,
    resume_writing_project,
    run_writing_project,
)
from ..schemas import ApprovalDecision, WorkflowState


class CustomOrchestrator:
    name = "custom"

    def start(
        self,
        project_id: str,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> WorkflowState:
        return run_writing_project(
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
        return resume_writing_project(
            project_id,
            decision,
            progress_callback=progress_callback,
        )

    def get_state(self, project_id: str) -> WorkflowState:
        return _workflow_state(project_id)
