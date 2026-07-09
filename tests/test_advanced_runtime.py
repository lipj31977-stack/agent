from __future__ import annotations

import asyncio

import pytest

from src import metadata_db
from src.writing_agents.advanced.budget import BudgetExceeded, BudgetTracker
from src.writing_agents.advanced.conflicts import (
    arbitrate_conflict,
    detect_conflicts,
)
from src.writing_agents.advanced.context import AgentProtocol
from src.writing_agents.advanced.memory import MemoryStore
from src.writing_agents.advanced.parallel import ParallelRunner
from src.writing_agents.advanced.router import AgentRouter, HandoffGuard
from src.writing_agents.advanced.subgraphs import FunctionSubgraph
from src.writing_agents.advanced.tools import ToolRegistry
from src.writing_agents.events import WorkflowEventStore
from src.writing_agents.faults import FaultInjector, FaultProfile
from src.writing_agents.orchestrators.langgraph_subgraphs import (
    build_parallel_subagent_graph,
)
from src.writing_agents.schemas import (
    Claim,
    Evidence,
    ExecutionBudget,
    Handoff,
    MemoryPolicy,
    MergePolicy,
    ParallelTask,
    ToolDefinition,
    ToolPermission,
)


@pytest.mark.asyncio
async def test_parallel_runner_is_deterministic_and_allows_partial_failure():
    runner = ParallelRunner(
        max_parallelism=2,
        merge_policy=MergePolicy(allow_partial=True, minimum_successes=1),
    )

    async def worker(task):
        await asyncio.sleep(0.01 if task.order else 0.02)
        if task.task_id == "bad":
            raise RuntimeError("branch failed")
        return task.payload["value"] * 2

    results = await runner.run(
        [
            ParallelTask("second", "researcher", {"value": 2}, order=2),
            ParallelTask("bad", "researcher", {"value": 0}, order=1),
            ParallelTask("first", "researcher", {"value": 1}, order=0),
        ],
        worker,
    )
    assert [item.task_id for item in results] == ["first", "bad", "second"]
    assert results[1].status == "failed"
    assert results[2].output == 4


def test_tool_registry_enforces_permission_and_limit():
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            "echo",
            "echo",
            {"value": "string"},
            ["researcher"],
        ),
        lambda value: value,
    )
    registry.set_permission(
        ToolPermission("researcher", ["echo"], max_calls=1)
    )
    assert registry.call(
        agent_id="researcher",
        tool_name="echo",
        arguments={"value": "ok"},
    ).output == "ok"
    assert registry.call(
        agent_id="researcher",
        tool_name="echo",
        arguments={"value": "again"},
    ).status == "failed"
    assert registry.call(
        agent_id="writer",
        tool_name="echo",
        arguments={"value": "forbidden"},
    ).status == "failed"


def test_subgraph_protocol_and_context_permissions():
    subgraph = FunctionSubgraph(
        name="research",
        handler=lambda state: {"brief": state["query"].upper()},
        input_keys={"query"},
        output_keys={"brief"},
    )
    assert subgraph.invoke({"query": "rag", "secret": "hidden"}) == {
        "brief": "RAG"
    }
    protocol = AgentProtocol(
        "writer",
        readable_fields={"brief"},
        writable_fields={"draft"},
        strategy="full",
    )
    assert protocol.build_context({"brief": "ok", "secret": "no"}) == {
        "brief": "ok"
    }
    with pytest.raises(PermissionError):
        protocol.validate_update({"review": "forbidden"})


def test_router_and_handoff_guard():
    decision = AgentRouter().route(
        has_sources=True,
        character_count=2,
    )
    assert decision.selected_agents == [
        "chief_editor",
        "researcher",
        "character_curator",
        "writer",
        "reviewer",
    ]
    HandoffGuard(max_hops=2).validate(
        Handoff("researcher", "writer", "资料完成", hop_count=1)
    )
    with pytest.raises(RuntimeError):
        HandoffGuard(max_hops=2).validate(
            Handoff("researcher", "writer", "循环", hop_count=2)
        )


def test_memory_requires_approval_and_supports_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(
        metadata_db,
        "METADATA_DB_PATH",
        tmp_path / "memory.sqlite",
    )
    store = MemoryStore()
    item = store.propose(
        policy=MemoryPolicy("user:1", require_approval=True),
        kind="style",
        content={"style": "简洁"},
    )
    assert item.status == "pending"
    assert store.search("user:1") == []
    store.decide(item.memory_id, approved=True)
    assert store.search("user:1")[0].content["style"] == "简洁"
    assert store.delete(item.memory_id)


def test_conflict_detection_and_evidence_arbitration():
    claims = [
        Claim("c1", "林舟", "加入年份", "2018", ["S1"]),
        Claim("c2", "林舟", "加入年份", "2019", ["S2"]),
    ]
    conflict = detect_conflicts(claims)[0]
    resolved = arbitrate_conflict(
        conflict,
        [
            Evidence("S1", "rag", "正式记录", reliability=0.9),
            Evidence("S2", "rag", "回忆材料", reliability=0.4),
        ],
    )
    assert resolved.status == "resolved"
    assert "2018" in resolved.resolution


def test_budget_tracker_stops_unbounded_calls():
    tracker = BudgetTracker(
        ExecutionBudget(max_model_calls=1, max_tool_calls=1)
    )
    tracker.consume_model_call()
    with pytest.raises(BudgetExceeded):
        tracker.consume_model_call()


def test_langgraph_send_fanout_and_fanin():
    graph = build_parallel_subagent_graph(
        lambda task: task["value"] * 2
    )
    result = graph.invoke(
        {
            "tasks": [
                {"task_id": "b", "value": 2, "order": 2},
                {"task_id": "a", "value": 1, "order": 1},
            ],
            "branch_results": [],
        }
    )
    assert {item["task_id"] for item in result["branch_results"]} == {"a", "b"}


def test_fault_injection_and_event_store(tmp_path, monkeypatch):
    monkeypatch.setattr(
        metadata_db,
        "METADATA_DB_PATH",
        tmp_path / "events.sqlite",
    )
    injector = FaultInjector(FaultProfile(timeout_probability=1), seed=1)
    with pytest.raises(TimeoutError):
        injector.wrap(lambda: "ok")()

    events = WorkflowEventStore()
    events.emit("p1", "started", {"value": 1})
    assert events.list("p1")[0]["payload"] == {"value": 1}
