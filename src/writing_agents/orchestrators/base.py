from __future__ import annotations

from typing import Protocol

from ..runtime import ProgressCallback
from ..schemas import ApprovalDecision, WorkflowState


class Orchestrator(Protocol):
    name: str

    def start(
        self,
        project_id: str,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> WorkflowState: ...

    def resume(
        self,
        project_id: str,
        decision: ApprovalDecision,
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> WorkflowState: ...

    def get_state(self, project_id: str) -> WorkflowState: ...
