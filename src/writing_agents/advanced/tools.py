from __future__ import annotations

import inspect
import time
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from ..schemas import ToolCallRecord, ToolDefinition, ToolPermission
from .budget import BudgetTracker


class ToolRegistry:
    def __init__(self) -> None:
        self._definitions: dict[str, ToolDefinition] = {}
        self._handlers: dict[str, Callable[..., Any]] = {}
        self._permissions: dict[str, ToolPermission] = {}
        self._call_counts: dict[tuple[str, str], int] = defaultdict(int)
        self.records: list[ToolCallRecord] = []

    def register(
        self,
        definition: ToolDefinition,
        handler: Callable[..., Any],
    ) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"工具已注册：{definition.name}")
        self._definitions[definition.name] = definition
        self._handlers[definition.name] = handler

    def set_permission(self, permission: ToolPermission) -> None:
        self._permissions[permission.agent_id] = permission

    def available_for(self, agent_id: str) -> list[ToolDefinition]:
        permission = self._permissions.get(agent_id)
        if permission is None:
            return []
        return [
            self._definitions[name]
            for name in permission.tool_names
            if name in self._definitions
            and agent_id in self._definitions[name].allowed_agents
        ]

    def call(
        self,
        *,
        agent_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        budget: BudgetTracker | None = None,
    ) -> ToolCallRecord:
        started = time.perf_counter()
        status = "completed"
        output: Any = None
        error_message = ""
        try:
            definition = self._definitions.get(tool_name)
            permission = self._permissions.get(agent_id)
            if definition is None:
                raise ValueError(f"未知工具：{tool_name}")
            if (
                permission is None
                or tool_name not in permission.tool_names
                or agent_id not in definition.allowed_agents
            ):
                raise PermissionError(
                    f"Agent {agent_id} 无权调用工具 {tool_name}。"
                )
            key = (agent_id, tool_name)
            if self._call_counts[key] >= permission.max_calls:
                raise RuntimeError(f"工具 {tool_name} 已达到调用上限。")
            signature = inspect.signature(self._handlers[tool_name])
            signature.bind(**arguments)
            if budget:
                budget.consume_tool_call()
            self._call_counts[key] += 1
            output = self._handlers[tool_name](**arguments)
        except Exception as exc:
            status = "failed"
            error_message = str(exc) or exc.__class__.__name__
        record = ToolCallRecord(
            tool_name=tool_name,
            agent_id=agent_id,
            status=status,
            arguments=arguments,
            output=output,
            error_message=error_message,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        self.records.append(record)
        return record

    def definitions(self) -> list[ToolDefinition]:
        return list(self._definitions.values())


def build_default_tool_registry(
    *,
    rag_search: Callable[..., Any],
    list_documents: Callable[..., Any],
    citation_validator: Callable[..., Any],
) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            "rag_search",
            "从本地资料库检索证据片段",
            {"query": "string", "selected_doc_ids": "array"},
            ["chief_editor", "researcher", "character_curator"],
        ),
        rag_search,
    )
    registry.register(
        ToolDefinition(
            "list_documents",
            "查看已入库资料元数据",
            {},
            ["chief_editor", "researcher"],
        ),
        list_documents,
    )
    registry.register(
        ToolDefinition(
            "validate_citations",
            "校验正文引用编号",
            {"body": "string", "valid_ids": "array"},
            ["writer", "reviewer"],
        ),
        citation_validator,
    )
    for agent_id, names in {
        "chief_editor": ["rag_search", "list_documents"],
        "researcher": ["rag_search", "list_documents"],
        "character_curator": ["rag_search"],
        "writer": ["validate_citations"],
        "reviewer": ["validate_citations"],
    }.items():
        registry.set_permission(ToolPermission(agent_id, names, max_calls=10))
    return registry
