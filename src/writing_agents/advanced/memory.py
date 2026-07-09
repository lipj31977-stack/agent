from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from src.metadata_db import get_connection, utc_now_iso

from ..schemas import MemoryItem, MemoryPolicy


class MemoryStore:
    def __init__(self) -> None:
        self.init_db()

    @staticmethod
    def init_db() -> None:
        with get_connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_memories (
                    memory_id TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    content_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_agent_memories_namespace "
                "ON agent_memories(namespace, status)"
            )

    def propose(
        self,
        *,
        policy: MemoryPolicy,
        kind: str,
        content: dict[str, Any],
    ) -> MemoryItem:
        memory_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc)
        expires_at = (
            (now + timedelta(seconds=policy.ttl_seconds)).isoformat()
            if policy.ttl_seconds > 0
            else ""
        )
        status = "pending" if policy.require_approval else "approved"
        with get_connection() as connection:
            connection.execute(
                """
                INSERT INTO agent_memories (
                    memory_id, namespace, kind, content_json, status,
                    created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    memory_id,
                    policy.namespace,
                    kind,
                    json.dumps(content, ensure_ascii=False),
                    status,
                    utc_now_iso(),
                    expires_at,
                ),
            )
        return self.get(memory_id)

    def decide(self, memory_id: str, *, approved: bool) -> MemoryItem:
        with get_connection() as connection:
            cursor = connection.execute(
                "UPDATE agent_memories SET status = ? WHERE memory_id = ?",
                ("approved" if approved else "rejected", memory_id),
            )
        if cursor.rowcount == 0:
            raise ValueError("记忆不存在。")
        return self.get(memory_id)

    def get(self, memory_id: str) -> MemoryItem:
        with get_connection() as connection:
            row = connection.execute(
                "SELECT * FROM agent_memories WHERE memory_id = ?",
                (memory_id,),
            ).fetchone()
        if row is None:
            raise ValueError("记忆不存在。")
        item = dict(row)
        return MemoryItem(
            memory_id=item["memory_id"],
            namespace=item["namespace"],
            kind=item["kind"],
            content=json.loads(item["content_json"]),
            status=item["status"],
            created_at=item["created_at"],
            expires_at=item["expires_at"],
        )

    def search(
        self,
        namespace: str,
        *,
        kind: str | None = None,
    ) -> list[MemoryItem]:
        query = (
            "SELECT memory_id FROM agent_memories "
            "WHERE namespace = ? AND status = 'approved'"
        )
        params: list[Any] = [namespace]
        if kind:
            query += " AND kind = ?"
            params.append(kind)
        query += " ORDER BY created_at"
        with get_connection() as connection:
            rows = connection.execute(query, params).fetchall()
        now = datetime.now(timezone.utc)
        result = []
        for row in rows:
            item = self.get(row["memory_id"])
            if item.expires_at:
                expires = datetime.fromisoformat(item.expires_at)
                if expires <= now:
                    continue
            result.append(item)
        return result

    def update(self, memory_id: str, content: dict[str, Any]) -> MemoryItem:
        with get_connection() as connection:
            cursor = connection.execute(
                "UPDATE agent_memories SET content_json = ? WHERE memory_id = ?",
                (json.dumps(content, ensure_ascii=False), memory_id),
            )
        if cursor.rowcount == 0:
            raise ValueError("记忆不存在。")
        return self.get(memory_id)

    def delete(self, memory_id: str) -> bool:
        with get_connection() as connection:
            cursor = connection.execute(
                "DELETE FROM agent_memories WHERE memory_id = ?",
                (memory_id,),
            )
        return cursor.rowcount > 0
