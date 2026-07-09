from __future__ import annotations

import json
import uuid
from typing import Any

from src.metadata_db import get_connection, utc_now_iso


PROJECT_STATUSES = {
    "pending",
    "running",
    "waiting_plan_approval",
    "waiting_profile_approval",
    "waiting_manual_intervention",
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


def _ensure_column(
    connection,
    table: str,
    column: str,
    declaration: str,
) -> None:
    columns = {
        row["name"]
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in columns:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def init_writing_db() -> None:
    with get_connection() as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS writing_projects (
                project_id TEXT PRIMARY KEY,
                topic TEXT NOT NULL,
                request_json TEXT NOT NULL,
                status TEXT NOT NULL,
                current_step TEXT NOT NULL DEFAULT '',
                approval_checkpoint TEXT NOT NULL DEFAULT '',
                orchestrator TEXT NOT NULL DEFAULT 'custom',
                approval_mode INTEGER NOT NULL DEFAULT 1,
                rework_count INTEGER NOT NULL DEFAULT 0,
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
                model_calls INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                diff_text TEXT NOT NULL DEFAULT '',
                route_reason TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (project_id, step_id),
                FOREIGN KEY (project_id) REFERENCES writing_projects(project_id)
                    ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS writing_approvals (
                approval_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                checkpoint TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                decision_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                decided_at TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (project_id) REFERENCES writing_projects(project_id)
                    ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS writing_user_evidence (
                project_id TEXT NOT NULL,
                evidence_id TEXT NOT NULL,
                checkpoint TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (project_id, evidence_id),
                FOREIGN KEY (project_id) REFERENCES writing_projects(project_id)
                    ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS writing_route_events (
                event_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                rework_round INTEGER NOT NULL,
                category TEXT NOT NULL,
                route_to TEXT NOT NULL,
                reason TEXT NOT NULL,
                snapshot_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES writing_projects(project_id)
                    ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS evaluation_runs (
                run_id TEXT PRIMARY KEY,
                orchestrator TEXT NOT NULL,
                baseline TEXT NOT NULL,
                status TEXT NOT NULL,
                cases_json TEXT NOT NULL DEFAULT '[]',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                error_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                completed_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS real_case_runs (
                run_id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL,
                project_id TEXT NOT NULL DEFAULT '',
                orchestrator TEXT NOT NULL,
                stage INTEGER NOT NULL,
                status TEXT NOT NULL,
                config_json TEXT NOT NULL DEFAULT '{}',
                source_snapshot_json TEXT NOT NULL DEFAULT '{}',
                deterministic_json TEXT NOT NULL DEFAULT '{}',
                llm_judge_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT NOT NULL DEFAULT '{}',
                error_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                completed_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS real_case_human_reviews (
                review_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                blind_label TEXT NOT NULL,
                factual_reliability INTEGER NOT NULL,
                character_consistency INTEGER NOT NULL,
                readability INTEGER NOT NULL,
                source_transparency INTEGER NOT NULL,
                uncertainty_handling INTEGER NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES real_case_runs(run_id)
                    ON DELETE CASCADE
            )
            """
        )

        # Upgrade databases created by v0.1 without losing local projects.
        project_columns = {
            "approval_checkpoint": "TEXT NOT NULL DEFAULT ''",
            "orchestrator": "TEXT NOT NULL DEFAULT 'custom'",
            "approval_mode": "INTEGER NOT NULL DEFAULT 1",
            "rework_count": "INTEGER NOT NULL DEFAULT 0",
        }
        for name, declaration in project_columns.items():
            _ensure_column(connection, "writing_projects", name, declaration)
        step_columns = {
            "model_calls": "INTEGER NOT NULL DEFAULT 0",
            "duration_ms": "INTEGER NOT NULL DEFAULT 0",
            "diff_text": "TEXT NOT NULL DEFAULT ''",
            "route_reason": "TEXT NOT NULL DEFAULT ''",
        }
        for name, declaration in step_columns.items():
            _ensure_column(connection, "writing_steps", name, declaration)
        _ensure_column(
            connection,
            "real_case_runs",
            "result_json",
            "TEXT NOT NULL DEFAULT '{}'",
        )

        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_writing_projects_updated "
            "ON writing_projects(updated_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_writing_steps_project_order "
            "ON writing_steps(project_id, step_order)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_writing_approvals_project "
            "ON writing_approvals(project_id, sequence)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_real_case_runs_case_stage "
            "ON real_case_runs(case_id, stage, created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_real_case_reviews_run "
            "ON real_case_human_reviews(run_id, created_at DESC)"
        )


def create_project(
    request_payload: dict[str, Any],
    *,
    approval_mode: bool = True,
    orchestrator: str = "custom",
) -> str:
    init_writing_db()
    project_id = uuid.uuid4().hex
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO writing_projects (
                project_id, topic, request_json, status, orchestrator,
                approval_mode, created_at, updated_at
            )
            VALUES (?, ?, ?, 'pending', ?, ?, ?, ?)
            """,
            (
                project_id,
                str(request_payload.get("topic", "")).strip(),
                _json_dump(request_payload),
                orchestrator,
                int(approval_mode),
                now,
                now,
            ),
        )
    return project_id


def _decode_project(row: dict[str, Any]) -> dict[str, Any]:
    row["request"] = _json_load(row.pop("request_json", ""), {})
    row["warnings"] = _json_load(row.pop("warnings_json", ""), [])
    row["approval_mode"] = bool(row.get("approval_mode", 1))
    return row


def _decode_step(row: dict[str, Any]) -> dict[str, Any]:
    row["input"] = _json_load(row.pop("input_json", ""), {})
    row["output"] = _json_load(row.pop("output_json", ""), {})
    return row


def _decode_approval(row: dict[str, Any]) -> dict[str, Any]:
    row["payload"] = _json_load(row.pop("payload_json", ""), {})
    row["decision"] = _json_load(row.pop("decision_json", ""), {})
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
        for table in (
            "writing_steps",
            "writing_approvals",
            "writing_user_evidence",
            "writing_route_events",
        ):
            connection.execute(
                f"DELETE FROM {table} WHERE project_id = ?",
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
    approval_checkpoint: str | None = None,
    rework_count: int | None = None,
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
    optional = {
        "approval_checkpoint": approval_checkpoint,
        "rework_count": rework_count,
        "final_markdown": final_markdown,
        "warnings_json": _json_dump(warnings) if warnings is not None else None,
    }
    for column, value in optional.items():
        if value is not None:
            assignments.append(f"{column} = ?")
            values.append(value)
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
    route_reason: str = "",
) -> dict[str, Any] | None:
    init_writing_db()
    previous = get_step(project_id, step_id)
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO writing_steps (
                project_id, step_id, step_order, agent_id, status, input_json,
                attempt_count, route_reason, started_at
            )
            VALUES (?, ?, ?, ?, 'running', ?, 1, ?, ?)
            ON CONFLICT(project_id, step_id) DO UPDATE SET
                step_order = excluded.step_order,
                agent_id = excluded.agent_id,
                status = 'running',
                input_json = excluded.input_json,
                output_json = '{}',
                result_markdown = '',
                error_message = '',
                model_calls = 0,
                duration_ms = 0,
                diff_text = '',
                route_reason = excluded.route_reason,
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
                route_reason,
                now,
            ),
        )
    return previous


def complete_step(
    project_id: str,
    *,
    step_id: str,
    output_payload: dict[str, Any],
    result_markdown: str,
    model_calls: int = 0,
    duration_ms: int = 0,
    diff_text: str = "",
) -> None:
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE writing_steps
            SET status = 'completed', output_json = ?, result_markdown = ?,
                model_calls = ?, duration_ms = ?, diff_text = ?,
                error_message = '', completed_at = ?
            WHERE project_id = ? AND step_id = ?
            """,
            (
                _json_dump(output_payload),
                result_markdown,
                model_calls,
                duration_ms,
                diff_text,
                utc_now_iso(),
                project_id,
                step_id,
            ),
        )
    if cursor.rowcount == 0:
        raise ValueError("写作步骤不存在。")


def fail_step(
    project_id: str,
    *,
    step_id: str,
    error_message: str,
    model_calls: int = 0,
    duration_ms: int = 0,
) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE writing_steps
            SET status = 'failed', error_message = ?, model_calls = ?,
                duration_ms = ?, completed_at = ?
            WHERE project_id = ? AND step_id = ?
            """,
            (
                error_message,
                model_calls,
                duration_ms,
                utc_now_iso(),
                project_id,
                step_id,
            ),
        )


def reset_steps_from(project_id: str, minimum_order: int) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE writing_steps
            SET status = 'pending', error_message = ''
            WHERE project_id = ? AND step_order >= ?
            """,
            (project_id, minimum_order),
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


def create_approval(
    project_id: str,
    *,
    checkpoint: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    init_writing_db()
    pending = get_pending_approval(project_id)
    if pending and pending["checkpoint"] == checkpoint:
        return pending
    with get_connection() as connection:
        sequence = connection.execute(
            """
            SELECT COALESCE(MAX(sequence), 0) + 1
            FROM writing_approvals WHERE project_id = ?
            """,
            (project_id,),
        ).fetchone()[0]
        approval_id = uuid.uuid4().hex
        connection.execute(
            """
            INSERT INTO writing_approvals (
                approval_id, project_id, checkpoint, sequence, status,
                payload_json, created_at
            )
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                approval_id,
                project_id,
                checkpoint,
                sequence,
                _json_dump(payload),
                utc_now_iso(),
            ),
        )
    return get_approval(approval_id)


def get_approval(approval_id: str) -> dict[str, Any] | None:
    init_writing_db()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM writing_approvals WHERE approval_id = ?",
            (approval_id,),
        ).fetchone()
    return _decode_approval(dict(row)) if row else None


def get_pending_approval(project_id: str) -> dict[str, Any] | None:
    init_writing_db()
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT * FROM writing_approvals
            WHERE project_id = ? AND status = 'pending'
            ORDER BY sequence DESC LIMIT 1
            """,
            (project_id,),
        ).fetchone()
    return _decode_approval(dict(row)) if row else None


def list_approvals(project_id: str) -> list[dict[str, Any]]:
    init_writing_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM writing_approvals
            WHERE project_id = ? ORDER BY sequence
            """,
            (project_id,),
        ).fetchall()
    return [_decode_approval(dict(row)) for row in rows]


def decide_approval(
    approval_id: str,
    *,
    status: str,
    decision: dict[str, Any],
) -> None:
    if status not in {"approved", "edited", "rejected"}:
        raise ValueError("无效审批状态。")
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE writing_approvals
            SET status = ?, decision_json = ?, decided_at = ?
            WHERE approval_id = ? AND status = 'pending'
            """,
            (status, _json_dump(decision), utc_now_iso(), approval_id),
        )
    if cursor.rowcount == 0:
        raise ValueError("审批不存在或已经处理。")


def add_user_evidence(
    project_id: str,
    *,
    checkpoint: str,
    texts: list[str],
) -> list[dict[str, Any]]:
    init_writing_db()
    normalized = [text.strip() for text in texts if text.strip()]
    if not normalized:
        return []
    with get_connection() as connection:
        existing_count = connection.execute(
            "SELECT COUNT(*) FROM writing_user_evidence WHERE project_id = ?",
            (project_id,),
        ).fetchone()[0]
        for offset, text in enumerate(normalized, start=1):
            evidence_id = f"U{existing_count + offset}"
            connection.execute(
                """
                INSERT INTO writing_user_evidence (
                    project_id, evidence_id, checkpoint, text, created_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (project_id, evidence_id, checkpoint, text, utc_now_iso()),
            )
    return list_user_evidence(project_id)[-len(normalized) :]


def list_user_evidence(project_id: str) -> list[dict[str, Any]]:
    init_writing_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT evidence_id, text, checkpoint, created_at
            FROM writing_user_evidence
            WHERE project_id = ?
            ORDER BY CAST(SUBSTR(evidence_id, 2) AS INTEGER)
            """,
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def add_route_event(
    project_id: str,
    *,
    rework_round: int,
    category: str,
    route_to: str,
    reason: str,
    snapshot: dict[str, Any],
) -> None:
    init_writing_db()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO writing_route_events (
                event_id, project_id, rework_round, category, route_to,
                reason, snapshot_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex,
                project_id,
                rework_round,
                category,
                route_to,
                reason,
                _json_dump(snapshot),
                utc_now_iso(),
            ),
        )


def list_route_events(project_id: str) -> list[dict[str, Any]]:
    init_writing_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM writing_route_events
            WHERE project_id = ? ORDER BY rework_round, created_at
            """,
            (project_id,),
        ).fetchall()
    result = []
    for raw in rows:
        item = dict(raw)
        item["snapshot"] = _json_load(item.pop("snapshot_json", ""), {})
        result.append(item)
    return result


def project_metrics(project_id: str) -> dict[str, Any]:
    init_writing_db()
    with get_connection() as connection:
        step_metrics = connection.execute(
            """
            SELECT COALESCE(SUM(model_calls), 0),
                   COALESCE(SUM(duration_ms), 0),
                   SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END)
            FROM writing_steps WHERE project_id = ?
            """,
            (project_id,),
        ).fetchone()
        human_interventions = connection.execute(
            """
            SELECT COUNT(*) FROM writing_approvals
            WHERE project_id = ? AND status != 'pending'
            """,
            (project_id,),
        ).fetchone()[0]
    return {
        "model_calls": int(step_metrics[0] or 0),
        "duration_ms": int(step_metrics[1] or 0),
        "failed_steps": int(step_metrics[2] or 0),
        "human_interventions": int(human_interventions),
    }


def create_evaluation_run(
    *,
    orchestrator: str,
    baseline: str,
) -> str:
    init_writing_db()
    run_id = uuid.uuid4().hex
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO evaluation_runs (
                run_id, orchestrator, baseline, status, created_at
            )
            VALUES (?, ?, ?, 'running', ?)
            """,
            (run_id, orchestrator, baseline, utc_now_iso()),
        )
    return run_id


def complete_evaluation_run(
    run_id: str,
    *,
    status: str,
    cases: list[dict[str, Any]],
    metrics: dict[str, Any],
    error_message: str = "",
) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE evaluation_runs
            SET status = ?, cases_json = ?, metrics_json = ?,
                error_message = ?, completed_at = ?
            WHERE run_id = ?
            """,
            (
                status,
                _json_dump(cases),
                _json_dump(metrics),
                error_message,
                utc_now_iso(),
                run_id,
            ),
        )


def list_evaluation_runs() -> list[dict[str, Any]]:
    init_writing_db()
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM evaluation_runs ORDER BY created_at DESC"
        ).fetchall()
    result = []
    for raw in rows:
        item = dict(raw)
        item["cases"] = _json_load(item.pop("cases_json", ""), [])
        item["metrics"] = _json_load(item.pop("metrics_json", ""), {})
        result.append(item)
    return result


def create_real_case_run(
    *,
    case_id: str,
    orchestrator: str,
    stage: int,
    config: dict[str, Any],
    source_snapshot: dict[str, Any],
) -> str:
    init_writing_db()
    run_id = uuid.uuid4().hex
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO real_case_runs (
                run_id, case_id, orchestrator, stage, status, config_json,
                source_snapshot_json, created_at
            )
            VALUES (?, ?, ?, ?, 'created', ?, ?, ?)
            """,
            (
                run_id,
                case_id,
                orchestrator,
                stage,
                _json_dump(config),
                _json_dump(source_snapshot),
                utc_now_iso(),
            ),
        )
    return run_id


def update_real_case_run(
    run_id: str,
    *,
    status: str,
    project_id: str | None = None,
    deterministic: dict[str, Any] | None = None,
    llm_judge: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    error_message: str = "",
) -> None:
    assignments = ["status = ?", "error_message = ?"]
    values: list[Any] = [status, error_message]
    if project_id is not None:
        assignments.append("project_id = ?")
        values.append(project_id)
    if deterministic is not None:
        assignments.append("deterministic_json = ?")
        values.append(_json_dump(deterministic))
    if llm_judge is not None:
        assignments.append("llm_judge_json = ?")
        values.append(_json_dump(llm_judge))
    if result is not None:
        assignments.append("result_json = ?")
        values.append(_json_dump(result))
    if status in {"completed", "completed_with_warnings", "failed"}:
        assignments.append("completed_at = ?")
        values.append(utc_now_iso())
    values.append(run_id)
    with get_connection() as connection:
        cursor = connection.execute(
            f"UPDATE real_case_runs SET {', '.join(assignments)} "
            "WHERE run_id = ?",
            values,
        )
    if cursor.rowcount == 0:
        raise ValueError("真实案例运行记录不存在。")


def _decode_real_case_run(row: dict[str, Any]) -> dict[str, Any]:
    row["config"] = _json_load(row.pop("config_json", ""), {})
    row["source_snapshot"] = _json_load(
        row.pop("source_snapshot_json", ""),
        {},
    )
    row["deterministic"] = _json_load(
        row.pop("deterministic_json", ""),
        {},
    )
    row["llm_judge"] = _json_load(row.pop("llm_judge_json", ""), {})
    row["result"] = _json_load(row.pop("result_json", ""), {})
    return row


def get_real_case_run(run_id: str) -> dict[str, Any] | None:
    init_writing_db()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM real_case_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    return _decode_real_case_run(dict(row)) if row else None


def list_real_case_runs(
    *,
    case_id: str | None = None,
) -> list[dict[str, Any]]:
    init_writing_db()
    query = "SELECT * FROM real_case_runs"
    params: tuple[Any, ...] = ()
    if case_id:
        query += " WHERE case_id = ?"
        params = (case_id,)
    query += " ORDER BY created_at DESC"
    with get_connection() as connection:
        rows = connection.execute(query, params).fetchall()
    return [_decode_real_case_run(dict(row)) for row in rows]


def create_real_case_human_review(
    run_id: str,
    *,
    blind_label: str,
    scores: dict[str, int],
    notes: str = "",
) -> str:
    required = (
        "factual_reliability",
        "character_consistency",
        "readability",
        "source_transparency",
        "uncertainty_handling",
    )
    normalized = {name: int(scores[name]) for name in required}
    if any(value < 1 or value > 5 for value in normalized.values()):
        raise ValueError("人工评分必须在 1 到 5 之间。")
    if get_real_case_run(run_id) is None:
        raise ValueError("真实案例运行记录不存在。")
    review_id = uuid.uuid4().hex
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO real_case_human_reviews (
                review_id, run_id, blind_label, factual_reliability,
                character_consistency, readability, source_transparency,
                uncertainty_handling, notes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                review_id,
                run_id,
                blind_label,
                normalized["factual_reliability"],
                normalized["character_consistency"],
                normalized["readability"],
                normalized["source_transparency"],
                normalized["uncertainty_handling"],
                notes.strip(),
                utc_now_iso(),
            ),
        )
    return review_id


def list_real_case_human_reviews(
    run_id: str,
) -> list[dict[str, Any]]:
    init_writing_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM real_case_human_reviews
            WHERE run_id = ? ORDER BY created_at DESC
            """,
            (run_id,),
        ).fetchall()
    return [dict(row) for row in rows]
