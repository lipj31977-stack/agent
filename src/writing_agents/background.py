from __future__ import annotations

import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any

from .advanced.parallel import CancellationToken
from .events import WorkflowEventStore
from .orchestrators import get_orchestrator
from .schemas import ApprovalDecision


@dataclass
class BackgroundJob:
    job_id: str
    project_id: str
    idempotency_key: str
    status: str = "queued"
    error_message: str = ""


class BackgroundTaskManager:
    def __init__(self, *, max_workers: int = 2) -> None:
        self.executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="writing-agent",
        )
        self.events = WorkflowEventStore()
        self._jobs: dict[str, BackgroundJob] = {}
        self._by_key: dict[str, str] = {}
        self._futures: dict[str, Future] = {}
        self._tokens: dict[str, CancellationToken] = {}
        self._lock = threading.Lock()

    def submit(
        self,
        *,
        project_id: str,
        orchestrator: str,
        idempotency_key: str,
    ) -> BackgroundJob:
        with self._lock:
            existing_id = self._by_key.get(idempotency_key)
            if existing_id:
                return self._jobs[existing_id]
            job = BackgroundJob(
                job_id=uuid.uuid4().hex,
                project_id=project_id,
                idempotency_key=idempotency_key,
            )
            self._jobs[job.job_id] = job
            self._by_key[idempotency_key] = job.job_id
            token = CancellationToken()
            self._tokens[job.job_id] = token
            self._futures[job.job_id] = self.executor.submit(
                self._run,
                job,
                orchestrator,
                token,
            )
            return job

    def _run(
        self,
        job: BackgroundJob,
        orchestrator: str,
        token: CancellationToken,
    ) -> None:
        job.status = "running"
        self.events.emit(job.project_id, "job_started", asdict(job))

        def progress(step_id: str, status: str, message: str) -> None:
            token.raise_if_cancelled()
            self.events.emit(
                job.project_id,
                "step_progress",
                {"step_id": step_id, "status": status, "message": message},
            )

        try:
            state = get_orchestrator(orchestrator).start(
                job.project_id,
                progress_callback=progress,
            )
            token.raise_if_cancelled()
            job.status = (
                "waiting" if state.status.startswith("waiting_") else "completed"
            )
            self.events.emit(
                job.project_id,
                "job_finished",
                {"status": state.status},
            )
        except BaseException as exc:
            job.status = "cancelled" if token.cancelled else "failed"
            job.error_message = str(exc) or exc.__class__.__name__
            self.events.emit(
                job.project_id,
                "job_failed",
                {
                    "status": job.status,
                    "error": job.error_message,
                },
            )

    def resume(
        self,
        *,
        project_id: str,
        orchestrator: str,
        decision: ApprovalDecision,
    ) -> Any:
        self.events.emit(
            project_id,
            "approval_received",
            {"checkpoint": decision.checkpoint, "action": decision.action},
        )
        return get_orchestrator(orchestrator).resume(project_id, decision)

    def cancel(self, job_id: str) -> bool:
        token = self._tokens.get(job_id)
        if token is None:
            return False
        token.cancel()
        future = self._futures.get(job_id)
        if future:
            future.cancel()
        self._jobs[job_id].status = "cancelled"
        self.events.emit(
            self._jobs[job_id].project_id,
            "job_cancelled",
            {"job_id": job_id},
        )
        return True

    def get(self, job_id: str) -> BackgroundJob | None:
        return self._jobs.get(job_id)


task_manager = BackgroundTaskManager()
