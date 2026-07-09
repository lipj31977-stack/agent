from __future__ import annotations

from src import metadata_db
from src.writing_agents import project_db
from src.writing_agents.real_case_evaluation import (
    _word_count,
    blind_label,
    evaluate_real_case_project,
)
from src.writing_agents.real_case_runner import stage_gate


def _nasa_project(*, unknown_citation: bool = False) -> dict:
    body = """
# 三条不同路径

Katherine Johnson 完成轨迹分析，包括 Freedom 7。[S1]

Dorothy Vaughan 通过管理工作推动团队转型，并成为 FORTRAN 专家。[S2]

Mary Jackson 成为工程师，后来从事平等机会工作。[S3]

三人的工作分别体现数学核验、组织管理和工程研究。[S4][S5][S6]
""".strip()
    if unknown_citation:
        body += "\n\n这一句使用未知证据。[S99]"
    source_table = "\n".join(
        f"- [S{index}] source {index}" for index in range(1, 7)
    )
    markdown = f"{body}\n\n## 来源\n\n{source_table}"
    return {
        "project_id": "p1",
        "orchestrator": "custom",
        "status": "completed",
        "request": {"word_count": _word_count(body)},
        "final_markdown": markdown,
        "steps": [
            {
                "step_id": "characters_parallel",
                "output": {
                    "character_profiles": [{}, {}, {}],
                    "branch_results": [
                        {"status": "completed"},
                        {"status": "completed"},
                        {"status": "completed"},
                    ],
                },
            }
        ],
    }


def test_deterministic_real_case_metrics_can_fully_pass():
    result = evaluate_real_case_project(
        "nasa_hidden_figures",
        _nasa_project(),
    )

    assert result["passed"] is True
    assert result["metrics"]["citation_validity"]["value"] == 1.0
    assert result["metrics"]["core_claim_coverage"]["value"] == 1.0
    assert result["metrics"]["parallel_completeness"]["produced"] == 3


def test_unknown_citation_is_rejected():
    result = evaluate_real_case_project(
        "nasa_hidden_figures",
        _nasa_project(unknown_citation=True),
    )

    citation = result["metrics"]["citation_validity"]
    assert citation["passed"] is False
    assert citation["unknown"] == ["S99"]


def test_real_case_run_and_blind_human_review_persist(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        metadata_db,
        "METADATA_DB_PATH",
        tmp_path / "metadata.sqlite",
    )
    run_id = project_db.create_real_case_run(
        case_id="nasa_hidden_figures",
        orchestrator="custom",
        stage=1,
        config={"model": "mock"},
        source_snapshot={"sources": []},
    )
    project_db.update_real_case_run(
        run_id,
        status="completed",
        deterministic={"passed": True},
    )
    scores = {
        "factual_reliability": 5,
        "character_consistency": 5,
        "readability": 4,
        "source_transparency": 5,
        "uncertainty_handling": 4,
    }
    project_db.create_real_case_human_review(
        run_id,
        blind_label=blind_label(run_id),
        scores=scores,
        notes="盲评",
    )

    saved = project_db.get_real_case_run(run_id)
    reviews = project_db.list_real_case_human_reviews(run_id)
    assert saved is not None
    assert saved["deterministic"]["passed"] is True
    assert reviews[0]["blind_label"] == blind_label(run_id)
    assert reviews[0]["factual_reliability"] == 5


def test_stage_gate_requires_completed_passing_custom(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        metadata_db,
        "METADATA_DB_PATH",
        tmp_path / "metadata.sqlite",
    )
    assert stage_gate("nasa_hidden_figures", "single_agent")[0] is False
    run_id = project_db.create_real_case_run(
        case_id="nasa_hidden_figures",
        orchestrator="custom",
        stage=1,
        config={},
        source_snapshot={},
    )
    project_db.update_real_case_run(
        run_id,
        status="completed",
        deterministic={"passed": True},
    )
    assert stage_gate("nasa_hidden_figures", "single_agent") == (True, "")
    assert stage_gate("nasa_hidden_figures", "langgraph")[0] is False
