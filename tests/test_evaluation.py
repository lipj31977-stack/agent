from __future__ import annotations

from src import metadata_db
from src.writing_agents import project_db
from src.writing_agents.evaluation import (
    load_real_evaluation_cases,
    list_evaluation_cases,
    portfolio_metrics,
    run_contract_evaluation,
)


def test_fixed_evaluation_suite_and_metrics(tmp_path, monkeypatch):
    monkeypatch.setattr(
        metadata_db,
        "METADATA_DB_PATH",
        tmp_path / "metadata.sqlite",
    )
    cases = list_evaluation_cases()
    assert len(cases) == 10
    assert len(load_real_evaluation_cases()) == 10
    assert {item["case_id"] for item in cases} == {
        f"E{index:02d}" for index in range(1, 11)
    }

    result = run_contract_evaluation("custom")
    assert result["metrics"]["pass_rate"] == 1.0
    assert project_db.list_evaluation_runs()[0]["status"] == "completed"

    rows = portfolio_metrics(
        [
            {
                "project_id": "p1",
                "orchestrator": "custom",
                "status": "completed",
                "final_markdown": "事实[S1]\n\n## 来源\n\n| [S1] | 文件 |",
                "route_events": [
                    {"category": "research", "route_to": "researcher"}
                ],
                "metrics": {
                    "model_calls": 3,
                    "duration_ms": 100,
                    "failed_steps": 0,
                    "human_interventions": 2,
                },
            }
        ]
    )
    assert rows[0]["completion_rate"] == 1.0
    assert rows[0]["citation_validity"] == 1.0
    assert rows[0]["route_accuracy"] == 1.0
