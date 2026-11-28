"""Tests for async EventBus delivery and stream queues."""

from __future__ import annotations

from orriven.core.events import EventBus, OrrivenEvent


async def test_event_bus_broadcast_and_stream() -> None:
    bus = EventBus()
    received_global: list[str] = []
    received_run: list[str] = []

    async def on_global(evt: OrrivenEvent) -> None:
        received_global.append(evt.event_id)

    async def on_run(evt: OrrivenEvent) -> None:
        received_run.append(evt.summary)

    bus.subscribe_global(on_global)
    bus.subscribe_run("run_1", on_run)
    stream = bus.open_stream("run_1")

    evt1 = OrrivenEvent(task_run_id="run_1", event_type="agent_spawned", summary="Rowan joined.")
    evt2 = OrrivenEvent(task_run_id="run_2", event_type="run_started", summary="Other run.")
    await bus.publish(evt1)
    await bus.publish(evt2)

    assert received_global == [evt1.event_id, evt2.event_id]
    assert received_run == ["Rowan joined."]

    streamed = stream.get_nowait()
    assert streamed.event_id == evt1.event_id
    assert stream.empty()

    bus.close_stream("run_1", stream)

