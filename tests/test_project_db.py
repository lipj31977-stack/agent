from __future__ import annotations

from src import metadata_db
from src.writing_agents import project_db


def test_project_and_steps_persist_without_affecting_document_table(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "metadata.sqlite"
    monkeypatch.setattr(metadata_db, "METADATA_DB_PATH", db_path)

    metadata_db.init_db()
    project_id = project_db.create_project(
        {
            "topic": "林舟的社区技术服务",
            "article_type": "人物故事",
            "word_count": 1000,
        }
    )
    project_db.start_step(
        project_id,
        step_id="plan",
        step_order=10,
        agent_id="chief_editor",
        input_payload={"topic": "林舟"},
    )
    project_db.complete_step(
        project_id,
        step_id="plan",
        output_payload={"plan": {"character_targets": ["林舟"]}},
        result_markdown="完成",
    )
    project_db.update_project(
        project_id,
        status="completed",
        final_markdown="# 林舟",
        warnings=[],
    )

    project = project_db.get_project(project_id)
    steps = project_db.list_steps(project_id)
    assert project is not None
    assert project["status"] == "completed"
    assert project["final_markdown"] == "# 林舟"
    assert steps[0]["output"]["plan"]["character_targets"] == ["林舟"]
    assert metadata_db.list_documents() == []

    assert project_db.delete_project(project_id) is True
    assert project_db.get_project(project_id) is None
    assert project_db.list_steps(project_id) == []
