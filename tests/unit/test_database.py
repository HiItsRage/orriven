"""Tests for async SQLite initialization and core repositories."""

from __future__ import annotations

from pathlib import Path

from orriven.agents.models import AgentBlueprint
from orriven.core.events import OrrivenEvent
from orriven.core.models import TaskRun
from orriven.db.database import Database
from orriven.db.schema import SCHEMA_VERSION


async def test_database_roundtrip(tmp_path: Path) -> None:
    db = Database(tmp_path / "test_orriven.db")
    await db.initialize()
    try:
        assert await db.current_schema_version() == SCHEMA_VERSION
        assert db.vec_enabled is True

        run = TaskRun(goal="Build unit-tested CLI", domain="coding", project_root=str(tmp_path))
        await db.create_task_run(run)
        runs = await db.list_task_runs()
        assert len(runs) == 1
        assert runs[0].task_run_id == run.task_run_id

        proven_bp = AgentBlueprint(
            name="python-builder-v1",
            chosen_name="Rowan",
            identity_statement="Builds clean Python modules with tests.",
            category="engineering_build",
            system_prompt="Write clean tested Python.",
            lifecycle_state="proven",
            bayesian_rating=0.84,
        )
        retired_bp = AgentBlueprint(
            name="weak-builder-v1",
            chosen_name="Ash",
            category="engineering_build",
            system_prompt="Stub prompt.",
            lifecycle_state="destructed",
            bayesian_rating=0.31,
        )
        await db.upsert_blueprint(proven_bp)
        await db.upsert_blueprint(retired_bp)

        active = await db.list_blueprints(include_destructed=False)
        assert [b.chosen_name for b in active] == ["Rowan"]

        all_bps = await db.list_blueprints(include_destructed=True)
        assert len(all_bps) == 2

        evt = OrrivenEvent(
            task_run_id=run.task_run_id,
            event_type="run_started",
            summary="Started task run.",
        )
        await db.insert_event(evt)
        events = await db.list_events(run.task_run_id)
        assert len(events) == 1
        assert events[0].summary == "Started task run."
    finally:
        await db.close()

