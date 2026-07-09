from __future__ import annotations

from collections import Counter

import pytest

from src import metadata_db
from src.writing_agents import ApprovalDecision, ArticleRequest
from src.writing_agents import runtime


@pytest.fixture
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(
        metadata_db,
        "METADATA_DB_PATH",
        tmp_path / "metadata.sqlite",
    )
    monkeypatch.setattr(runtime, "require_api_key", lambda: object())
    monkeypatch.setattr(
        metadata_db,
        "list_documents",
        lambda: [{"doc_id": "doc-1", "status": "indexed"}],
    )
    monkeypatch.setattr(
        runtime,
        "retrieve_context",
        lambda *args, **kwargs: [
            {
                "id": "doc-1:0",
                "text": "林舟在2018年加入青禾社区，并在2019年发起智能手机课堂。",
                "metadata": {
                    "doc_id": "doc-1",
                    "file_name": "林舟资料.md",
                    "page": 0,
                    "heading": "关键时间线",
                    "chunk_index": 0,
                },
                "relevance": 0.93,
            }
        ],
    )
    return monkeypatch


def _fake_payload(prompt: str) -> dict:
    if "WritingPlan JSON" in prompt:
        return {
            "angle": "从社区需求看林舟的技术服务",
            "thesis": "林舟用可执行的技术服务回应社区需求。",
            "outline": [
                {
                    "title": "加入社区",
                    "purpose": "说明背景",
                    "key_points": ["2018年加入"],
                }
            ],
            "research_queries": ["林舟加入社区", "林舟智能手机课堂", "林舟影响"],
            "character_targets": ["林舟", "林舟"],
            "review_criteria": ["事实有来源"],
        }
    if "ResearchBrief JSON" in prompt:
        return {
            "key_points": ["林舟2018年加入社区[S1]"],
            "open_questions": [],
        }
    if "CharacterProfile JSON" in prompt:
        return {
            "background": "林舟2018年加入青禾社区[S1]",
            "timeline": ["2018年加入社区[S1]"],
            "motivations": [],
            "conflicts": [],
            "evidence_gaps": ["资料未说明教育背景"],
        }
    if "审核人物 DraftArticle" in prompt:
        return {
            "overall_score": 85,
            "issues": [],
            "missing_sources": [],
            "revision_instructions": ["保持有效引用"],
        }
    if "修订人物文章" in prompt:
        return {
            "title": "林舟与社区技术服务",
            "summary": "一段有资料依据的人物经历。",
            "body_markdown": "林舟在2018年加入青禾社区。[S1]",
            "citations": ["S1"],
        }
    if "生成 DraftArticle JSON" in prompt:
        return {
            "title": "林舟与社区技术服务",
            "summary": "一段有资料依据的人物经历。",
            "body_markdown": "林舟在2018年加入青禾社区。[S1]",
            "citations": ["S1"],
        }
    raise AssertionError(f"未处理的提示词：{prompt[:100]}")


def test_complete_character_workflow_and_stable_citations(
    isolated_runtime,
    monkeypatch,
):
    monkeypatch.setattr(
        runtime,
        "generate_json",
        lambda *, user_prompt, **kwargs: _fake_payload(user_prompt),
    )
    request = ArticleRequest(
        topic="林舟如何服务社区",
        article_type="人物故事",
        word_count=1000,
        selected_doc_ids=["doc-1"],
    )
    project_id = runtime.create_writing_project(request, approval_mode=False)
    result = runtime.run_writing_project(project_id)
    project = runtime.get_writing_project(project_id)

    assert result.status == "completed_with_warnings"
    profile_step = next(
        item
        for item in project["steps"]
        if item["step_id"] == "characters_parallel"
    )
    research_step = next(
        item for item in project["steps"] if item["step_id"] == "research"
    )
    assert profile_step["output"]["character_profiles"][0]["name"] == "林舟"
    assert research_step["output"]["source_catalog"][0]["source_id"] == "S1"
    assert "[S1]" in project["final_markdown"]
    assert "林舟资料.md" in project["final_markdown"]
    assert len(project["steps"]) == 7
    assert project["metrics"]["model_calls"] > 0


def test_parallel_character_partial_failure_does_not_abort_workflow(
    isolated_runtime,
    monkeypatch,
):
    calls = Counter()
    fail_character_once = {"value": True}

    def fake_generate_json(*, user_prompt, **kwargs):
        if "WritingPlan JSON" in user_prompt:
            calls["plan"] += 1
        elif "ResearchBrief JSON" in user_prompt:
            calls["research"] += 1
        elif "CharacterProfile JSON" in user_prompt:
            calls["character"] += 1
            if fail_character_once["value"]:
                fail_character_once["value"] = False
                raise RuntimeError("模拟人物步骤失败")
        return _fake_payload(user_prompt)

    monkeypatch.setattr(runtime, "generate_json", fake_generate_json)
    project_id = runtime.create_writing_project(
        ArticleRequest(topic="林舟的故事", word_count=1000),
        approval_mode=False,
    )

    result = runtime.run_writing_project(project_id)
    assert result.status == "completed_with_warnings"
    character_step = next(
        item
        for item in runtime.get_writing_project(project_id)["steps"]
        if item["step_id"] == "characters_parallel"
    )
    assert character_step["attempt_count"] == 1
    assert character_step["output"]["branch_results"][0]["status"] == "failed"
    assert calls["plan"] == 1
    assert calls["research"] == 3


def test_unknown_final_citation_is_warning(
    isolated_runtime,
    monkeypatch,
):
    def fake_generate_json(*, user_prompt, **kwargs):
        payload = _fake_payload(user_prompt)
        if "修订人物文章" in user_prompt:
            payload["body_markdown"] += " 未知说法。[S99]"
            payload["citations"] = ["S1", "S99"]
        return payload

    monkeypatch.setattr(runtime, "generate_json", fake_generate_json)
    project_id = runtime.create_writing_project(
        ArticleRequest(topic="林舟的故事", word_count=1000),
        approval_mode=False,
    )
    result = runtime.run_writing_project(project_id)

    assert result.status == "completed_with_warnings"
    project = runtime.get_writing_project(project_id)
    final_step = next(
        item for item in project["steps"] if item["step_id"] == "final_revise"
    )
    assert any("S99" in warning for warning in result.warnings)
    assert "S99" not in final_step["output"]["final_draft"]["citations"]
    assert "| [S99] |" not in project["final_markdown"]


def test_missing_sources_produces_limited_article_with_warnings(
    isolated_runtime,
    monkeypatch,
):
    monkeypatch.setattr(runtime, "retrieve_context", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        runtime,
        "generate_json",
        lambda *, user_prompt, **kwargs: _fake_payload(user_prompt),
    )
    project_id = runtime.create_writing_project(
        ArticleRequest(topic="林舟的故事", word_count=1000),
        approval_mode=False,
    )
    result = runtime.run_writing_project(project_id)

    assert result.status == "waiting_manual_intervention"
    project = runtime.get_writing_project(project_id)
    research_step = next(
        item for item in project["steps"] if item["step_id"] == "research"
    )
    profile_step = next(
        item
        for item in project["steps"]
        if item["step_id"] == "characters_parallel"
    )
    final_step = next(
        item for item in project["steps"] if item["step_id"] == "rework_2_write"
    )
    assert research_step["output"]["source_catalog"] == []
    assert profile_step["output"]["character_profiles"][0]["evidence_gaps"]
    assert final_step["output"]["final_draft"]["citations"] == []
    assert project["pending_approval"]["checkpoint"] == "manual_intervention"


def test_two_human_approval_checkpoints_and_user_evidence(
    isolated_runtime,
    monkeypatch,
):
    def fake_generate_json(*, user_prompt, **kwargs):
        payload = _fake_payload(user_prompt)
        if "修订人物文章" in user_prompt and "人工确认林舟负责课程设计" in user_prompt:
            payload["body_markdown"] += " 林舟负责课程设计。[U1]"
            payload["citations"] = ["S1", "U1"]
        return payload

    monkeypatch.setattr(runtime, "generate_json", fake_generate_json)
    project_id = runtime.create_writing_project(
        ArticleRequest(topic="林舟的故事", word_count=1000)
    )

    state = runtime.run_writing_project(project_id)
    assert state.status == "waiting_plan_approval"
    state = runtime.resume_writing_project(
        project_id,
        ApprovalDecision(action="approve", checkpoint="plan"),
    )
    assert state.status == "waiting_profile_approval"
    pending = runtime.get_writing_project(project_id)["pending_approval"]
    state = runtime.resume_writing_project(
        project_id,
        ApprovalDecision(
            action="edit",
            checkpoint="profiles",
            patches=pending["payload"],
            user_evidence=["人工确认林舟负责课程设计"],
        ),
    )

    project = runtime.get_writing_project(project_id)
    assert state.status == "completed_with_warnings"
    assert project["user_evidence"][0]["evidence_id"] == "U1"
    assert "[U1]" in project["final_markdown"]


def test_edited_plan_is_used_by_downstream_character_agent(
    isolated_runtime,
    monkeypatch,
):
    monkeypatch.setattr(
        runtime,
        "generate_json",
        lambda *, user_prompt, **kwargs: _fake_payload(user_prompt),
    )
    project_id = runtime.create_writing_project(
        ArticleRequest(topic="社区人物", word_count=1000)
    )
    runtime.run_writing_project(project_id)
    pending = runtime.get_writing_project(project_id)["pending_approval"]
    patched = pending["payload"]
    patched["plan"]["character_targets"] = ["顾明"]
    state = runtime.resume_writing_project(
        project_id,
        ApprovalDecision(
            action="edit",
            checkpoint="plan",
            patches=patched,
        ),
    )
    project = runtime.get_writing_project(project_id)
    character_step = next(
        item
        for item in project["steps"]
        if item["step_id"] == "characters_parallel"
    )
    assert state.status == "waiting_profile_approval"
    assert character_step["input"]["character_names"] == ["顾明"]


def test_rejected_plan_is_regenerated_and_paused_again(
    isolated_runtime,
    monkeypatch,
):
    monkeypatch.setattr(
        runtime,
        "generate_json",
        lambda *, user_prompt, **kwargs: _fake_payload(user_prompt),
    )
    project_id = runtime.create_writing_project(
        ArticleRequest(topic="林舟的故事", word_count=1000)
    )
    runtime.run_writing_project(project_id)
    state = runtime.resume_writing_project(
        project_id,
        ApprovalDecision(
            action="reject",
            checkpoint="plan",
            feedback="提纲需要更聚焦关键选择",
        ),
    )
    project = runtime.get_writing_project(project_id)
    plan_step = next(
        item for item in project["steps"] if item["step_id"] == "plan"
    )
    assert state.status == "waiting_plan_approval"
    assert plan_step["attempt_count"] == 2
    assert len(project["approvals"]) == 2


def test_rework_routes_twice_then_waits_for_manual_intervention(
    isolated_runtime,
    monkeypatch,
):
    def fake_generate_json(*, user_prompt, **kwargs):
        payload = _fake_payload(user_prompt)
        if "审核人物 DraftArticle" in user_prompt:
            return {
                "overall_score": 50,
                "issues": [
                    {
                        "severity": "high",
                        "category": "research",
                        "message": "缺少关键事实来源",
                        "suggested_fix": "重新调研",
                        "route_to": "researcher",
                    }
                ],
                "missing_sources": ["关键事实"],
                "revision_instructions": ["重新调研"],
            }
        return payload

    monkeypatch.setattr(runtime, "generate_json", fake_generate_json)
    project_id = runtime.create_writing_project(
        ArticleRequest(topic="林舟的故事", word_count=1000),
        approval_mode=False,
    )
    state = runtime.run_writing_project(project_id)
    project = runtime.get_writing_project(project_id)

    assert state.status == "waiting_manual_intervention"
    assert project["rework_count"] == 2
    assert len(project["route_events"]) == 2
    assert all(
        event["route_to"] == "researcher"
        for event in project["route_events"]
    )


def test_langgraph_orchestrator_uses_same_approval_contract(
    isolated_runtime,
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(
        runtime,
        "generate_json",
        lambda *, user_prompt, **kwargs: _fake_payload(user_prompt),
    )
    from src.writing_agents.orchestrators import langgraph_impl

    monkeypatch.setattr(
        langgraph_impl,
        "LANGGRAPH_DB_PATH",
        tmp_path / "langgraph.sqlite",
    )
    orchestrator = langgraph_impl.LangGraphOrchestrator()
    project_id = runtime.create_writing_project(
        ArticleRequest(topic="林舟的故事", word_count=1000),
        orchestrator="langgraph",
    )

    state = orchestrator.start(project_id)
    assert state.status == "waiting_plan_approval"
    # Recreate the adapter to prove checkpoint recovery across process restarts.
    resumed_orchestrator = langgraph_impl.LangGraphOrchestrator()
    state = resumed_orchestrator.resume(
        project_id,
        ApprovalDecision(action="approve", checkpoint="plan"),
    )
    assert state.status == "waiting_profile_approval"
    final_orchestrator = langgraph_impl.LangGraphOrchestrator()
    state = final_orchestrator.resume(
        project_id,
        ApprovalDecision(action="approve", checkpoint="profiles"),
    )
    assert state.status == "completed_with_warnings"


def test_single_agent_baseline_uses_one_model_call(
    isolated_runtime,
    monkeypatch,
):
    monkeypatch.setattr(
        runtime,
        "generate_json",
        lambda **kwargs: {
            "title": "林舟",
            "summary": "单 Agent 基线",
            "body_markdown": "林舟加入社区。[S1]",
            "citations": ["S1"],
        },
    )
    from src.writing_agents.single_agent import run_single_agent_project
    from src.writing_agents import single_agent

    monkeypatch.setattr(
        single_agent,
        "retrieve_context",
        runtime.retrieve_context,
    )

    project_id = runtime.create_writing_project(
        ArticleRequest(topic="林舟的故事", word_count=1000),
        approval_mode=False,
        orchestrator="single_agent",
    )
    state = run_single_agent_project(project_id)
    project = runtime.get_writing_project(project_id)
    assert state.status == "completed"
    assert project["metrics"]["model_calls"] == 1
    assert len(project["steps"]) == 1
