from __future__ import annotations

from dataclasses import asdict

from src.config import get_settings
from src.rag_service import retrieve_context

from . import project_db
from .runtime import (
    ProgressCallback,
    _SourceRegistry,
    _execute_step,
    _generate_json,
    _normalize_draft,
    _preflight_project,
    _request_from_dict,
    _workflow_state,
    format_draft_markdown,
    format_final_article_markdown,
)
from .schemas import DraftArticle, WorkflowState, WritingPlan


def run_single_agent_project(
    project_id: str,
    *,
    progress_callback: ProgressCallback | None = None,
) -> WorkflowState:
    project = project_db.get_project(project_id)
    if project is None:
        raise ValueError("写作项目不存在。")
    if project["status"] in {"completed", "completed_with_warnings"}:
        return _workflow_state(project_id)
    request = _request_from_dict(project["request"])
    _preflight_project(project_id, request)
    settings = get_settings()
    registry = _SourceRegistry()

    def action() -> tuple[dict, str]:
        contexts = retrieve_context(
            request.topic,
            top_k=min(10, max(settings.top_k, 5)),
            max_distance=settings.max_distance,
            selected_doc_ids=request.selected_doc_ids or None,
        )
        sources = [registry.add_context(context) for context in contexts]
        plan = WritingPlan(
            angle=request.topic,
            thesis=request.notes or request.topic,
            character_targets=request.major_characters,
        )
        payload = _generate_json(
            system_prompt=(
                "你是单 Agent 人物写作基线。只使用给定来源写作，不得补充模型常识。"
            ),
            user_prompt=(
                "输出包含 title、summary、body_markdown、citations 的 JSON。"
                "正文事实使用 [S编号]。\n\n"
                f"request={asdict(request)}\n"
                f"sources={[asdict(item) for item in sources]}"
            ),
        )
        draft = _normalize_draft(payload, plan, sources)
        return (
            {
                "draft": asdict(draft),
                "source_catalog": [asdict(item) for item in sources],
            },
            format_draft_markdown(draft),
        )

    output = _execute_step(
        project_id,
        step_id="single_agent",
        step_order=10,
        agent_id="writer",
        input_payload={"request": asdict(request)},
        action=action,
        progress_callback=progress_callback,
    )
    draft = DraftArticle(**output["draft"])
    sources = registry.all()
    if not sources:
        from .runtime import _source_from_dict

        sources = [
            _source_from_dict(item)
            for item in output.get("source_catalog", [])
        ]
    warnings = [] if draft.citations else ["单 Agent 基线没有有效引用。"]
    status = "completed_with_warnings" if warnings else "completed"
    project_db.update_project(
        project_id,
        status=status,
        final_markdown=format_final_article_markdown(draft, sources),
        warnings=warnings,
        current_step="",
    )
    return _workflow_state(project_id)
