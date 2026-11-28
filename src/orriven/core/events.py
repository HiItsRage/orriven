"""Typed async event bus for live UI streaming and audit logging."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from orriven.core.models import new_id, utc_now

EventType = Literal[
    "run_started",
    "run_completed",
    "run_failed",
    "node_started",
    "node_completed",
    "node_failed",
    "task_node_created",
    "agent_spawned",
    "agent_named",
    "cognitive_state_updated",
    "neuro_signal_sent",
    "reassignment_requested",
    "reassignment_decided",
    "message_sent",
    "proposal_created",
    "proposal_reviewed",
    "proposal_merged",
    "score_recorded",
    "agent_promoted",
    "agent_destructed",
    "workspace_updated",
    "blackboard_updated",
    "command_executed",
    "folder_access_updated",
    "group_updated",
    "tier_updated",
    "llm_retry",
    "memory_consolidated",
    "simulation_environment",
    "simulation_step",
    "simulation_finding",
    "log_line",
]


class OrrivenEvent(BaseModel):
    """Structured event emitted throughout an Orriven TaskRun."""

    event_id: str = Field(default_factory=lambda: new_id("evt"))
    task_run_id: str
    event_type: EventType
    source_id: str = "orriven"
    summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=utc_now)


EventHandler = Callable[[OrrivenEvent], Awaitable[None]]


class EventBus:
    """In-process async pub/sub bus supporting per-run and global listeners."""

    def __init__(self) -> None:
        self._global_handlers: list[EventHandler] = []
        self._run_handlers: dict[str, list[EventHandler]] = defaultdict(list)
        self._queues: dict[str, set[asyncio.Queue[OrrivenEvent]]] = defaultdict(set)

    def subscribe_global(self, handler: EventHandler) -> None:
        """Register an async callback invoked for every published event."""
        self._global_handlers.append(handler)

    def subscribe_run(self, task_run_id: str, handler: EventHandler) -> None:
        """Register an async callback scoped to one TaskRun."""
        self._run_handlers[task_run_id].append(handler)

    def open_stream(self, task_run_id: str) -> asyncio.Queue[OrrivenEvent]:
        """Create a bounded async queue for WebSocket/SSE consumers."""
        queue: asyncio.Queue[OrrivenEvent] = asyncio.Queue(maxsize=500)
        self._queues[task_run_id].add(queue)
        return queue

    def close_stream(self, task_run_id: str, queue: asyncio.Queue[OrrivenEvent]) -> None:
        """Remove a closed stream queue."""
        self._queues[task_run_id].discard(queue)
        if not self._queues[task_run_id]:
            self._queues.pop(task_run_id, None)

    async def publish(self, event: OrrivenEvent) -> None:
        """Broadcast an event to callbacks and live stream queues."""
        handlers = [*self._global_handlers, *self._run_handlers.get(event.task_run_id, ())]
        if handlers:
            await asyncio.gather(*(handler(event) for handler in handlers))

        for queue in list(self._queues.get(event.task_run_id, ())):
            if queue.full():
                _ = queue.get_nowait()
            queue.put_nowait(event)

