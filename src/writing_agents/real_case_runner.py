from __future__ import annotations

import hashlib
from dataclasses import asdict
from typing import Any

from src.config import get_settings
from src.rag_service import ingest_payload

from . import project_db
from .orchestrators import get_orchestrator
from .real_case_evaluation import (
    case_directory,
    evaluate_real_case_project,
    load_case_snapshot,
    prompt_code_hash,
    run_llm_judge,
)
from .runtime import create_writing_project, get_writing_project
from .schemas import ApprovalDecision, ArticleRequest, WorkflowState


MODE_STAGES = {"custom": 1, "single_agent": 2, "langgraph": 3}


def ingest_real_case(case_id: str) -> list[dict[str, Any]]:
    case_dir = case_directory(case_id)
    results = []
    for path in sorted(case_dir.glob("source_*.md")):
        result = ingest_payload(
            f"real_case_{case_id}_{path.name}",
            path.read_bytes(),
        )
        results.append(asdict(result))
    if not results:
        raise RuntimeError(f"案例 {case_id} 没有可入库的来源文件。")
    return results


def _indexed_doc_ids(case_id: str) -> list[str]:
    from src import metadata_db

    expected_ids = {
        hashlib.sha256(path.read_bytes()).hexdigest()
        for path in case_directory(case_id).glob("source_*.md")
    }
    return [
        item["doc_id"]
        for item in metadata_db.list_documents()
        if item["status"] == "indexed"
        and item["doc_id"] in expected_ids
    ]


def stage_gate(case_id: str, orchestrator: str) -> tuple[bool, str]:
    if orchestrator not in MODE_STAGES:
        return False, f"未知编排器：{orchestrator}"
    if orchestrator == "custom":
        return True, ""
    runs = project_db.list_real_case_runs(case_id=case_id)
    custom = next(
        (
            item
            for item in runs
            if item["orchestrator"] == "custom"
            and item["status"] in {"completed", "completed_with_warnings"}
        ),
        None,
    )
    if custom is None:
        return False, "请先完成 custom 阶段。"
    if not custom.get("deterministic", {}).get("passed"):
        return False, "custom 阶段尚未通过确定性指标，请先检查结果。"
    if orchestrator == "langgraph":
        single = next(
            (
                item
                for item in runs
                if item["orchestrator"] == "single_agent"
                and item["status"] in {
                    "completed",
                    "completed_with_warnings",
                }
            ),
            None,
        )
        if single is None:
            return False, "请先完成 single_agent 阶段。"
    return True, ""


def _run_config(
    case_id: str,
    orchestrator: str,
    *,
    approval_mode: bool,
) -> dict[str, Any]:
    settings = get_settings()
    return {
        "case_id": case_id,
        "orchestrator": orchestrator,
        "approval_mode": approval_mode,
        "model": settings.qwen_model,
        "embedding_model": settings.qwen_embedding_model,
        "enable_thinking": settings.qwen_enable_thinking,
        "rag": {
            "chunk_size": settings.chunk_size,
            "chunk_overlap": settings.chunk_overlap,
            "top_k": settings.top_k,
            "max_distance": settings.max_distance,
        },
        "temperature_policy": "工作流默认值",
        "prompt_code_sha256": prompt_code_hash(),
    }


def _source_snapshot(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "snapshot_created_at": manifest.get("snapshot_created_at", ""),
        "sources": [
            {
                "source_id": item.get("source_id", ""),
                "url": item.get("url", ""),
                "accessed_at": item.get("accessed_at", ""),
                "content_sha256": item.get("content_sha256", ""),
            }
            for item in manifest.get("sources", [])
        ],
    }


def create_real_case_run(
    case_id: str,
    orchestrator: str,
    *,
    approval_mode: bool = False,
    enforce_stage_gate: bool = True,
) -> str:
    allowed, reason = stage_gate(case_id, orchestrator)
    if enforce_stage_gate and not allowed:
        raise RuntimeError(reason)
    snapshot = load_case_snapshot(case_id)
    doc_ids = _indexed_doc_ids(case_id)
    if not doc_ids:
        raise RuntimeError("案例资料尚未入库，请先执行案例资料入库。")
    case = snapshot["case"]
    accessed = sorted(
        {
            item.get("accessed_at", "")[:10]
            for item in snapshot["manifest"].get("sources", [])
            if item.get("accessed_at")
        }
    )
    notes = (
        "仅使用已选案例资料，不使用模型常识补充事实；"
        "明确区分事实、观点、争议和资料缺口。"
        f"资料访问日期：{', '.join(accessed) or '未记录'}。"
    )
    request = ArticleRequest(
        topic=case["topic"],
        article_type=case.get("article_type", "人物分析"),
        audience="对人物史与科技史感兴趣的普通读者",
        style="清晰、克制、证据导向；保留争议与不确定性",
        word_count=int(case.get("target_word_count", 1000)),
        major_characters=list(case.get("characters", [])),
        selected_doc_ids=sorted(doc_ids),
        notes=notes,
    )
    run_id = project_db.create_real_case_run(
        case_id=case_id,
        orchestrator=orchestrator,
        stage=MODE_STAGES[orchestrator],
        config=_run_config(
            case_id,
            orchestrator,
            approval_mode=approval_mode,
        ),
        source_snapshot=_source_snapshot(snapshot["manifest"]),
    )
    try:
        project_id = create_writing_project(
            request,
            approval_mode=approval_mode,
            orchestrator=orchestrator,
        )
        project_db.update_real_case_run(
            run_id,
            status="project_created",
            project_id=project_id,
        )
    except Exception as exc:
        project_db.update_real_case_run(
            run_id,
            status="failed",
            error_message=str(exc),
        )
        raise
    return run_id


def _sync_run_result(
    run_id: str,
    state: WorkflowState,
    *,
    include_llm_judge: bool,
) -> WorkflowState:
    run = project_db.get_real_case_run(run_id)
    if run is None:
        raise ValueError("真实案例运行记录不存在。")
    if state.status not in {"completed", "completed_with_warnings"}:
        project_db.update_real_case_run(run_id, status=state.status)
        return state
    project = get_writing_project(run["project_id"])
    if project is None:
        raise ValueError("真实案例关联的写作项目不存在。")
    deterministic = evaluate_real_case_project(run["case_id"], project)
    judge = (
        run_llm_judge(run["case_id"], project)
        if include_llm_judge
        else None
    )
    result_snapshot = {
        "project_status": project["status"],
        "final_markdown": project["final_markdown"],
        "warnings": project.get("warnings", []),
        "metrics": project.get("metrics", {}),
        "rework_count": project.get("rework_count", 0),
        "approval_count": len(project.get("approvals", [])),
        "route_events": project.get("route_events", []),
    }
    project_db.update_real_case_run(
        run_id,
        status=state.status,
        deterministic=deterministic,
        llm_judge=judge,
        result=result_snapshot,
    )
    return state


def run_real_case(
    run_id: str,
    *,
    include_llm_judge: bool = False,
) -> WorkflowState:
    run = project_db.get_real_case_run(run_id)
    if run is None:
        raise ValueError("真实案例运行记录不存在。")
    if not run["project_id"]:
        raise RuntimeError("真实案例尚未关联写作项目。")
    project_db.update_real_case_run(run_id, status="running")
    try:
        state = get_orchestrator(run["orchestrator"]).start(
            run["project_id"]
        )
        return _sync_run_result(
            run_id,
            state,
            include_llm_judge=include_llm_judge,
        )
    except Exception as exc:
        project_db.update_real_case_run(
            run_id,
            status="failed",
            error_message=str(exc),
        )
        raise


def resume_real_case(
    run_id: str,
    decision: ApprovalDecision,
    *,
    include_llm_judge: bool = False,
) -> WorkflowState:
    run = project_db.get_real_case_run(run_id)
    if run is None:
        raise ValueError("真实案例运行记录不存在。")
    try:
        state = get_orchestrator(run["orchestrator"]).resume(
            run["project_id"],
            decision,
        )
        return _sync_run_result(
            run_id,
            state,
            include_llm_judge=include_llm_judge,
        )
    except Exception as exc:
        project_db.update_real_case_run(
            run_id,
            status="failed",
            error_message=str(exc),
        )
        raise


def evaluate_existing_real_case_run(
    run_id: str,
    *,
    include_llm_judge: bool = False,
) -> dict[str, Any]:
    run = project_db.get_real_case_run(run_id)
    if run is None:
        raise ValueError("真实案例运行记录不存在。")
    project = get_writing_project(run["project_id"])
    if project is None:
        raise ValueError("真实案例关联的写作项目不存在。")
    deterministic = evaluate_real_case_project(run["case_id"], project)
    judge = (
        run_llm_judge(run["case_id"], project)
        if include_llm_judge
        else run.get("llm_judge", {})
    )
    project_db.update_real_case_run(
        run_id,
        status=run["status"],
        deterministic=deterministic,
        llm_judge=judge or None,
        result={
            "project_status": project["status"],
            "final_markdown": project["final_markdown"],
            "warnings": project.get("warnings", []),
            "metrics": project.get("metrics", {}),
            "rework_count": project.get("rework_count", 0),
            "approval_count": len(project.get("approvals", [])),
            "route_events": project.get("route_events", []),
        },
    )
    return {
        "deterministic": deterministic,
        "llm_judge": judge,
    }
