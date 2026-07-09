from __future__ import annotations

from collections import Counter

import pytest

from src import metadata_db
from src.writing_agents import ArticleRequest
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
    project_id = runtime.create_writing_project(request)
    result = runtime.run_writing_project(project_id)

    assert result.status == "completed_with_warnings"
    assert [profile.name for profile in result.character_profiles] == ["林舟"]
    assert [source.source_id for source in result.source_catalog] == ["S1"]
    assert "[S1]" in result.final_markdown
    assert "林舟资料.md" in result.final_markdown
    assert len(result.records) == 6


def test_retry_reuses_completed_plan_and_research(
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
        ArticleRequest(topic="林舟的故事", word_count=1000)
    )

    with pytest.raises(RuntimeError, match="模拟人物步骤失败"):
        runtime.run_writing_project(project_id)
    first_counts = calls.copy()
    assert runtime.get_writing_project(project_id)["status"] == "failed"

    result = runtime.retry_writing_project(project_id)
    assert result.status == "completed_with_warnings"
    assert calls["plan"] == first_counts["plan"]
    assert calls["research"] == first_counts["research"]
    character_step = next(
        item for item in result.records if item.step_id == "character_1"
    )
    assert character_step.attempt_count == 2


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
        ArticleRequest(topic="林舟的故事", word_count=1000)
    )
    result = runtime.run_writing_project(project_id)

    assert result.status == "completed_with_warnings"
    assert any("S99" in warning for warning in result.warnings)
    assert "S99" not in result.final_draft.citations
    assert "| [S99] |" not in result.final_markdown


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
        ArticleRequest(topic="林舟的故事", word_count=1000)
    )
    result = runtime.run_writing_project(project_id)

    assert result.status == "completed_with_warnings"
    assert result.source_catalog == []
    assert result.character_profiles[0].evidence_gaps
    assert result.final_draft.citations == []
    assert "没有通过校验的来源引用" in result.final_markdown
