from __future__ import annotations

import json
from dataclasses import asdict

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .writing_agents import (
    ApprovalDecision,
    ArticleRequest,
    create_writing_project,
    get_writing_project,
)
from .writing_agents.background import task_manager


app = FastAPI(title="Local RAG Multi-Agent API", version="0.3.0")


class ProjectCreateBody(BaseModel):
    topic: str
    article_type: str = "人物故事"
    audience: str = "普通读者"
    style: str = "清晰、克制、有依据"
    word_count: int = Field(default=2000, ge=500, le=10000)
    major_characters: list[str] = Field(default_factory=list)
    selected_doc_ids: list[str] = Field(default_factory=list)
    notes: str = ""
    orchestrator: str = "custom"
    approval_mode: bool = True


class StartBody(BaseModel):
    idempotency_key: str


class ApprovalBody(BaseModel):
    action: str
    checkpoint: str
    patches: dict = Field(default_factory=dict)
    user_evidence: list[str] = Field(default_factory=list)
    feedback: str = ""


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/projects")
def create_project(body: ProjectCreateBody) -> dict:
    request_fields = body.model_dump(
        exclude={"orchestrator", "approval_mode"}
    )
    project_id = create_writing_project(
        ArticleRequest(**request_fields),
        approval_mode=body.approval_mode,
        orchestrator=body.orchestrator,
    )
    return {"project_id": project_id}


@app.post("/projects/{project_id}/start")
def start_project(project_id: str, body: StartBody) -> dict:
    project = get_writing_project(project_id)
    if project is None:
        raise HTTPException(404, "项目不存在")
    job = task_manager.submit(
        project_id=project_id,
        orchestrator=project["orchestrator"],
        idempotency_key=body.idempotency_key,
    )
    return asdict(job)


@app.get("/projects/{project_id}")
def project_detail(project_id: str) -> dict:
    project = get_writing_project(project_id)
    if project is None:
        raise HTTPException(404, "项目不存在")
    return project


@app.post("/projects/{project_id}/approve")
def approve(project_id: str, body: ApprovalBody) -> dict:
    project = get_writing_project(project_id)
    if project is None:
        raise HTTPException(404, "项目不存在")
    try:
        decision = ApprovalDecision(**body.model_dump())
        state = task_manager.resume(
            project_id=project_id,
            orchestrator=project["orchestrator"],
            decision=decision,
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return asdict(state)


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, bool]:
    if not task_manager.cancel(job_id):
        raise HTTPException(404, "任务不存在")
    return {"cancelled": True}


@app.get("/projects/{project_id}/events")
def project_events(project_id: str):
    def stream():
        for item in task_manager.events.list(project_id):
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
        for event in task_manager.events.subscribe(project_id):
            yield f"data: {json.dumps(asdict(event), ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
