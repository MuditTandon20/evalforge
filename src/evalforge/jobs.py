"""Background job queue abstraction.

v1 ships an *in-process* asyncio queue: zero infra, perfect for a single
container. The API depends only on the ``JobQueue`` protocol, so moving to a
durable broker (Redis + arq, SQS, Celery) when you need horizontal workers is
a new class, not a rewrite. See ADR-006 in docs/03-DECISIONS.md for the
trade-off (in-process jobs die with the process -> startup recovery marks
orphaned runs as failed).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

log = logging.getLogger("evalforge.jobs")


class JobQueue(Protocol):
    async def enqueue(self, fn: Callable[..., Awaitable[Any]], *args: Any) -> None: ...
    async def join(self) -> None: ...
    async def close(self) -> None: ...


class InProcessQueue:
    def __init__(self) -> None:
        # Holding strong refs matters: asyncio only keeps *weak* refs to tasks,
        # so an un-referenced task can be garbage-collected mid-flight.
        self._tasks: set[asyncio.Task] = set()

    async def enqueue(self, fn: Callable[..., Awaitable[Any]], *args: Any) -> None:
        task = asyncio.create_task(self._safe(fn, *args))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _safe(fn: Callable[..., Awaitable[Any]], *args: Any) -> None:
        try:
            await fn(*args)
        except Exception:  # never let a job crash silently
            log.exception("background job failed")

    async def join(self) -> None:
        """Wait for all in-flight jobs (used by tests and graceful shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def close(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)
