from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from ..schemas import BranchResult, MergePolicy, ParallelTask


class CancellationToken:
    def __init__(self) -> None:
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        self._cancelled = True

    def raise_if_cancelled(self) -> None:
        if self._cancelled:
            raise asyncio.CancelledError("任务已取消")


class ParallelRunner:
    def __init__(
        self,
        *,
        max_parallelism: int = 4,
        merge_policy: MergePolicy | None = None,
    ) -> None:
        if max_parallelism < 1:
            raise ValueError("max_parallelism 必须大于 0。")
        self.max_parallelism = max_parallelism
        self.merge_policy = merge_policy or MergePolicy()

    async def run(
        self,
        tasks: list[ParallelTask],
        worker: Callable[[ParallelTask], Awaitable[Any]],
        *,
        cancellation_token: CancellationToken | None = None,
    ) -> list[BranchResult]:
        semaphore = asyncio.Semaphore(self.max_parallelism)
        token = cancellation_token or CancellationToken()
        results: list[BranchResult] = []
        lock = asyncio.Lock()

        async def execute(task: ParallelTask) -> None:
            started = time.perf_counter()
            status = "completed"
            output: Any = None
            error_message = ""
            try:
                token.raise_if_cancelled()
                async with semaphore:
                    token.raise_if_cancelled()
                    output = await asyncio.wait_for(
                        worker(task),
                        timeout=task.timeout_seconds,
                    )
            except TimeoutError:
                status = "timeout"
                error_message = f"超过 {task.timeout_seconds:.1f}s 超时"
            except asyncio.CancelledError:
                status = "cancelled"
                error_message = "任务已取消"
            except Exception as exc:
                status = "failed"
                error_message = str(exc) or exc.__class__.__name__
            result = BranchResult(
                task_id=task.task_id,
                agent_id=task.agent_id,
                status=status,
                output=output,
                error_message=error_message,
                duration_ms=int((time.perf_counter() - started) * 1000),
                order=task.order,
            )
            async with lock:
                results.append(result)

        async with asyncio.TaskGroup() as group:
            for task in tasks:
                group.create_task(execute(task))

        if self.merge_policy.deterministic_order:
            results.sort(key=lambda item: (item.order, item.task_id))
        successes = sum(item.status == "completed" for item in results)
        if successes < self.merge_policy.minimum_successes:
            raise RuntimeError(
                f"并行分支仅成功 {successes} 个，低于最低要求 "
                f"{self.merge_policy.minimum_successes}。"
            )
        if not self.merge_policy.allow_partial and successes != len(results):
            errors = "；".join(
                item.error_message for item in results if item.error_message
            )
            raise RuntimeError(f"并行任务存在失败分支：{errors}")
        return results


def run_parallel_sync(
    tasks: list[ParallelTask],
    worker: Callable[[ParallelTask], Awaitable[Any]],
    *,
    max_parallelism: int = 4,
    merge_policy: MergePolicy | None = None,
    cancellation_token: CancellationToken | None = None,
) -> list[BranchResult]:
    runner = ParallelRunner(
        max_parallelism=max_parallelism,
        merge_policy=merge_policy,
    )
    return asyncio.run(
        runner.run(
            tasks,
            worker,
            cancellation_token=cancellation_token,
        )
    )
