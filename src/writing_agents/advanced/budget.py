from __future__ import annotations

import time

from ..schemas import ExecutionBudget


class BudgetExceeded(RuntimeError):
    pass


class BudgetTracker:
    def __init__(self, budget: ExecutionBudget | None = None) -> None:
        self.budget = budget or ExecutionBudget()
        self.model_calls = 0
        self.tool_calls = 0
        self.started = time.perf_counter()

    @property
    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self.started) * 1000)

    def consume_model_call(self, count: int = 1) -> None:
        self.model_calls += count
        self.check()

    def consume_tool_call(self, count: int = 1) -> None:
        self.tool_calls += count
        self.check()

    def check(self) -> None:
        if self.model_calls > self.budget.max_model_calls:
            raise BudgetExceeded("模型调用预算已耗尽。")
        if self.tool_calls > self.budget.max_tool_calls:
            raise BudgetExceeded("工具调用预算已耗尽。")
        if self.elapsed_ms > self.budget.max_duration_ms:
            raise BudgetExceeded("执行时间预算已耗尽。")

    def snapshot(self) -> dict[str, int]:
        return {
            "model_calls": self.model_calls,
            "tool_calls": self.tool_calls,
            "elapsed_ms": self.elapsed_ms,
        }
