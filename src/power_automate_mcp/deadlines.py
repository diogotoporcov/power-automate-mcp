"""Carry one monotonic admission deadline through a serialized desktop request."""

import asyncio
from collections.abc import Coroutine
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from time import monotonic
from typing import Any


@dataclass
class Deadline:
    """Share queue evidence with the waiter without changing scanner signatures."""

    expires_at: float
    owner: asyncio.Task[Any] | None = None
    undispatched: bool = True

    def start[T](self, operation: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        """Scope the deadline to this operation and its children."""
        context = copy_context()
        context.run(current.set, self)

        return asyncio.create_task(operation, context=context)

    def remaining(self) -> float:
        """Return seconds left, including any time already spent in queues."""
        return max(0.0, self.expires_at - monotonic())


current: ContextVar[Deadline | None] = ContextVar("desktop_deadline", default=None)


def expired(reserve_s: float = 0.0) -> bool:
    """Reject overdue dispatch even when the event loop has not run its timer."""
    deadline = current.get()

    if deadline is None:
        return False

    if deadline.owner and deadline.owner.cancelling():
        return True

    return deadline.remaining() <= reserve_s
