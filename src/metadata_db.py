from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import METADATA_DB_PATH, ensure_data_dirs


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_connection() -> sqlite3.Connection:
    ensure_data_dirs()
    connection = sqlite3.connect(METADATA_DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    with get_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                doc_id TEXT PRIMARY KEY,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                file_hash TEXT NOT NULL UNIQUE,
                uploaded_at TEXT NOT NULL,
                indexed_at TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                chunk_count INTEGER NOT NULL DEFAULT 0,
                error_message TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(file_hash)"
        )


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def get_document(doc_id: str) -> dict[str, Any] | None:
    init_db()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM documents WHERE doc_id = ?", (doc_id,)
        ).fetchone()
    return row_to_dict(row)


def get_document_by_hash(file_hash: str) -> dict[str, Any] | None:
    init_db()
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM documents WHERE file_hash = ?", (file_hash,)
        ).fetchone()
    return row_to_dict(row)


def list_documents() -> list[dict[str, Any]]:
    init_db()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT doc_id, original_name, stored_name, file_path, file_type, file_size,
                   file_hash, uploaded_at, indexed_at, status, chunk_count, error_message
            FROM documents
            ORDER BY uploaded_at DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def upsert_document(
    *,
    doc_id: str,
    original_name: str,
    stored_name: str,
    file_path: Path,
    file_type: str,
    file_size: int,
    file_hash: str,
    status: str,
) -> None:
    init_db()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO documents (
                doc_id, original_name, stored_name, file_path, file_type, file_size,
                file_hash, uploaded_at, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                original_name = excluded.original_name,
                stored_name = excluded.stored_name,
                file_path = excluded.file_path,
                file_type = excluded.file_type,
                file_size = excluded.file_size,
                uploaded_at = excluded.uploaded_at,
                status = excluded.status,
                error_message = '',
                chunk_count = 0,
                indexed_at = ''
            """,
            (
                doc_id,
                original_name,
                stored_name,
                str(file_path),
                file_type,
                file_size,
                file_hash,
                utc_now_iso(),
                status,
            ),
        )


def update_document_status(
    doc_id: str,
    *,
    status: str,
    chunk_count: int | None = None,
    error_message: str = "",
) -> None:
    init_db()
    indexed_at = utc_now_iso() if status == "indexed" else ""
    with get_connection() as connection:
        if chunk_count is None:
            connection.execute(
                """
                UPDATE documents
                SET status = ?, error_message = ?, indexed_at = ?
                WHERE doc_id = ?
                """,
                (status, error_message, indexed_at, doc_id),
            )
        else:
            connection.execute(
                """
                UPDATE documents
                SET status = ?, chunk_count = ?, error_message = ?, indexed_at = ?
                WHERE doc_id = ?
                """,
                (status, chunk_count, error_message, indexed_at, doc_id),
            )


def delete_document(doc_id: str) -> dict[str, Any] | None:
    init_db()
    document = get_document(doc_id)
    if document is None:
        return None
    with get_connection() as connection:
        connection.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
    return document
