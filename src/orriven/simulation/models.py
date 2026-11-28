"""Data models for standalone persistent simulations."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from orriven.core.models import new_id, utc_now

SimulationStatus = Literal["ready", "running", "paused"]


class SimulationRecord(BaseModel):
    """Persisted standalone simulation session independent of normal chat sessions."""

    sim_id: str = Field(default_factory=lambda: new_id("sim"))
    title: str
    prompt: str = ""
    biome: str = "research_lab"
    scale: str = "human_scale"
    simulation_mode: str = "physics"
    status: SimulationStatus = "ready"
    current_tick: int = 0
    workspace_path: str = ""
    environment: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class SimulationMessageRecord(BaseModel):
    """Chat message between User and Orriven scoped to a standalone Simulation."""

    message_id: str = Field(default_factory=lambda: new_id("smsg"))
    sim_id: str
    sim_run_id: str | None = None
    role: Literal["user", "assistant", "system"] = "user"
    content: str
    assets: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class SimulationRunRecord(BaseModel):
    """Execution run for an agentic Orriven simulation turn (create/evolve/step)."""

    sim_run_id: str = Field(default_factory=lambda: new_id("srun"))
    sim_id: str
    prompt: str
    status: Literal["running", "completed", "failed", "cancelled"] = "running"
    active_systems: list[str] = Field(default_factory=list)
    summary: str = ""
    steps: list[dict[str, Any]] = Field(default_factory=list)
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None


class SimulationEventRecord(BaseModel):
    """Single persisted simulation timeline event (environment, step, finding)."""

    event_id: str = Field(default_factory=lambda: new_id("sev"))
    sim_id: str
    tick: int = 0
    event_type: str
    source_id: str = "engine"
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
