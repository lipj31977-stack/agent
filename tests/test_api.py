from __future__ import annotations

from fastapi.testclient import TestClient

from src import metadata_db
from src.api import app


def test_fastapi_health_and_project_creation(tmp_path, monkeypatch):
    monkeypatch.setattr(
        metadata_db,
        "METADATA_DB_PATH",
        tmp_path / "api.sqlite",
    )
    client = TestClient(app)
    assert client.get("/health").json() == {"status": "ok"}
    response = client.post(
        "/projects",
        json={
            "topic": "林舟的故事",
            "word_count": 1000,
            "orchestrator": "custom",
        },
    )
    assert response.status_code == 200
    project_id = response.json()["project_id"]
    detail = client.get(f"/projects/{project_id}")
    assert detail.status_code == 200
    assert detail.json()["topic"] == "林舟的故事"
