from __future__ import annotations

import json
import uuid
from typing import Any

from src.metadata_db import get_connection, utc_now_iso


PROJECT_STATUSES = {
    "pending",
    "running",
    "completed",
    "completed_with_warnings",
    "failed",
}
STEP_STATUSES = {"pending", "running", "completed", "failed"}


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _json_load(value: str, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def init_writing_db() -> None:
    with get_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS writing_projects (
                project_id TEXT PRIMARY KEY,
                topic TEXT NOT NULL,
                request_json TEXT NOT NULL,
                status TEXT NOT NULL,
                current_step TEXT NOT NULL DEFAULT '',
                final_markdown TEXT NOT NULL DEFAULT '',
                warnings_json TEXT NOT NULL DEFAULT '[]',
                error_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS writing_steps (
                project_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                step_order INTEGER NOT NULL,
                agent_id TEXT NOT NULL,
                status TEXT NOT NULL,
                input_json TEXT NOT NULL DEFAULT '{}',
                output_json TEXT NOT NULL DEFAULT '{}',
                result_markdown TEXT NOT NULL DEFAULT '',
                error_message TEXT NOT NULL DEFAULT '',
                attempt_count INTEGER NOT NULL DEFAULT 0,
                started_at TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (project_id, step_id),
                FOREIGN KEY (project_id) REFERENCES writing_projects(project_id)
                    ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_writing_projects_updated "
            "ON writing_projects(updated_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_writing_steps_project_order "
            "ON writing_steps(project_id, step_order)"
        )


def create_project(request_payload: dict[str, Any]) -> str:
    init_writing_db()
    project_id = uuid.uuid4().hex
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO writing_projects (
                project_id, topic, request_json, status, created_at, updated_at
            )
            VALUES (?, ?, ?, 'pending', ?, ?)
            """,
            (
                project_id,
                str(request_payload.get("topic", "")).strip(),
                _json_dump(request_payload),
                now,
                now,
            ),
        )
    return project_id


def _decode_project(row: dict[str, Any]) -> dict[str, Any]:
    row["request"] = _json_load(row.pop("request_json", ""), {})
    row["warnings"] = _json_load(row.pop("warnings_json", ""), [])
    return row


def _decode_step(row: dict[str, Any]) -> dict[str, Any]:
    row["input"] = _json_load(row.pop("input_json", ""), {})
    row["output"] = _json_load(row.pop("output_json", ""), {})
    return row


def get_project(project_id: str) -> dict[str, Any] | None:
    init_writing_db()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM writing_projects WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    return _decode_project(dict(row)) if row else None


def list_projects() -> list[dict[str, Any]]:
    init_writing_db()
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM writing_projects ORDER BY updated_at DESC"
        ).fetchall()
    return [_decode_project(dict(row)) for row in rows]


def delete_project(project_id: str) -> bool:
    init_writing_db()
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM writing_steps WHERE project_id = ?",
            (project_id,),
        )
        cursor = connection.execute(
            "DELETE FROM writing_projects WHERE project_id = ?",
            (project_id,),
        )
    return cursor.rowcount > 0


def update_project(
    project_id: str,
    *,
    status: str,
    current_step: str = "",
    final_markdown: str | None = None,
    warnings: list[str] | None = None,
    error_message: str = "",
) -> None:
    if status not in PROJECT_STATUSES:
        raise ValueError(f"未知项目状态：{status}")
    init_writing_db()
    assignments = [
        "status = ?",
        "current_step = ?",
        "error_message = ?",
        "updated_at = ?",
    ]
    values: list[Any] = [status, current_step, error_message, utc_now_iso()]
    if final_markdown is not None:
        assignments.append("final_markdown = ?")
        values.append(final_markdown)
    if warnings is not None:
        assignments.append("warnings_json = ?")
        values.append(_json_dump(warnings))
    values.append(project_id)
    with get_connection() as connection:
        cursor = connection.execute(
            f"UPDATE writing_projects SET {', '.join(assignments)} "
            "WHERE project_id = ?",
            values,
        )
    if cursor.rowcount == 0:
        raise ValueError("写作项目不存在。")


def start_step(
    project_id: str,
    *,
    step_id: str,
    step_order: int,
    agent_id: str,
    input_payload: dict[str, Any],
) -> None:
    init_writing_db()
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO writing_steps (
                project_id, step_id, step_order, agent_id, status, input_json,
                attempt_count, started_at
            )
            VALUES (?, ?, ?, ?, 'running', ?, 1, ?)
            ON CONFLICT(project_id, step_id) DO UPDATE SET
                step_order = excluded.step_order,
                agent_id = excluded.agent_id,
                status = 'running',
                input_json = excluded.input_json,
                output_json = '{}',
                result_markdown = '',
                error_message = '',
                attempt_count = writing_steps.attempt_count + 1,
                started_at = excluded.started_at,
                completed_at = ''
            """,
            (
                project_id,
                step_id,
                step_order,
                agent_id,
                _json_dump(input_payload),
                now,
            ),
        )


def complete_step(
    project_id: str,
    *,
    step_id: str,
    output_payload: dict[str, Any],
    result_markdown: str,
) -> None:
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE writing_steps
            SET status = 'completed', output_json = ?, result_markdown = ?,
                error_message = '', completed_at = ?
            WHERE project_id = ? AND step_id = ?
            """,
            (
                _json_dump(output_payload),
                result_markdown,
                utc_now_iso(),
                project_id,
                step_id,
            ),
        )
    if cursor.rowcount == 0:
        raise ValueError("写作步骤不存在。")


def fail_step(project_id: str, *, step_id: str, error_message: str) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE writing_steps
            SET status = 'failed', error_message = ?, completed_at = ?
            WHERE project_id = ? AND step_id = ?
            """,
            (error_message, utc_now_iso(), project_id, step_id),
        )


def get_step(project_id: str, step_id: str) -> dict[str, Any] | None:
    init_writing_db()
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT * FROM writing_steps
            WHERE project_id = ? AND step_id = ?
            """,
            (project_id, step_id),
        ).fetchone()
    return _decode_step(dict(row)) if row else None


def list_steps(project_id: str) -> list[dict[str, Any]]:
    init_writing_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM writing_steps
            WHERE project_id = ?
            ORDER BY step_order, step_id
            """,
            (project_id,),
        ).fetchall()
    return [_decode_step(dict(row)) for row in rows]
