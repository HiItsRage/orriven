"""Collective memory schemas for episodes, workflows, and known issues."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from orriven.core.models import new_id, utc_now


class MicroTaskRecipe(BaseModel):
    """Reusable procedural workflow distilled from high-scoring micro-tasks."""

    recipe_id: str = Field(default_factory=lambda: new_id("rcp"))
    domain: str
    category: str
    title: str
    trigger_pattern: str
    recommended_blueprint_tags: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    pitfalls_to_avoid: list[str] = Field(default_factory=list)
    verification_checks: list[str] = Field(default_factory=list)
    success_count: int = 1
    failure_count: int = 0
    confidence: float = Field(default=0.80, ge=0.0, le=1.0)
    last_used_at: datetime = Field(default_factory=utc_now)


class EpisodeRecord(BaseModel):
    """Compressed historical summary of a completed or failed TaskRun."""

    episode_id: str = Field(default_factory=lambda: new_id("ep"))
    task_run_id: str
    domain: str
    goal_summary: str
    dag_template_summary: str
    group_topology: str
    winning_blueprint_ids: list[str] = Field(default_factory=list)
    composite_score: float = Field(ge=0.0, le=1.0)
    duration_s: float = 0.0
    total_cost_usd: float = 0.0
    created_at: datetime = Field(default_factory=utc_now)


class AntiPatternRecord(BaseModel):
    """Captured failure mode injected as negative guidance in future planning."""

    antipattern_id: str = Field(default_factory=lambda: new_id("anti"))
    domain: str
    category: str
    title: str
    failure_tags: list[str] = Field(default_factory=list)
    avoidance_rule: str
    occurrences: int = 1
    created_at: datetime = Field(default_factory=utc_now)

