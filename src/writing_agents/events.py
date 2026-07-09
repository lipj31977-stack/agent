from __future__ import annotations

import json
import queue
import uuid
from collections import defaultdict
from typing import Any, Iterator

from src.metadata_db import get_connection, utc_now_iso

from .schemas import WorkflowEvent


class WorkflowEventStore:
    def __init__(self) -> None:
        self._subscribers: dict[str, list[queue.Queue]] = defaultdict(list)
        with get_connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS workflow_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    project_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def emit(
        self,
        project_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> WorkflowEvent:
        event = WorkflowEvent(
            event_id=uuid.uuid4().hex,
            project_id=project_id,
            event_type=event_type,
            payload=payload or {},
            created_at=utc_now_iso(),
        )
        with get_connection() as connection:
            connection.execute(
                """
                INSERT INTO workflow_events (
                    event_id, project_id, event_type, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    project_id,
                    event_type,
                    json.dumps(event.payload, ensure_ascii=False),
                    event.created_at,
                ),
            )
        for subscriber in self._subscribers[project_id]:
            subscriber.put(event)
        return event

    def list(self, project_id: str, *, after_sequence: int = 0) -> list[dict]:
        with get_connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM workflow_events
                WHERE project_id = ? AND sequence > ?
                ORDER BY sequence
                """,
                (project_id, after_sequence),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json"))
            result.append(item)
        return result

    def subscribe(self, project_id: str, *, timeout: float = 30.0) -> Iterator:
        channel: queue.Queue = queue.Queue()
        self._subscribers[project_id].append(channel)
        try:
            while True:
                try:
                    yield channel.get(timeout=timeout)
                except queue.Empty:
                    return
        finally:
            self._subscribers[project_id].remove(channel)
