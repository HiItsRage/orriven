"""Core task, evaluation, and neuro-control domain models."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from orriven.core.config import AutonomyMode, ModelTier


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    """Generate a compact readable unique identifier."""
    return f"{prefix}_{uuid4().hex[:12]}"


DomainKind = Literal[
    "coding",
    "websites",
    "apps",
    "games",
    "simulation",
    "research",
    "novel_writing",
    "hybrid",
    "general",
]

TaskRunStatus = Literal[
    "pending",
    "planning",
    "running",
    "paused",
    "completed",
    "failed",
    "cancelled",
]

TaskNodeStatus = Literal[
    "pending",
    "ready",
    "running",
    "awaiting_review",
    "completed",
    "failed",
    "reassigned",
]


class TaskNode(BaseModel):
    """Atomic micro-task within a TaskRun dependency graph."""

    node_id: str = Field(default_factory=lambda: new_id("node"))
    task_run_id: str
    title: str
    category: str
    description: str = ""
    depends_on: list[str] = Field(default_factory=list)
    expected_artifacts: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    assigned_instance_id: str | None = None
    assigned_group_id: str | None = None
    status: TaskNodeStatus = "pending"
    reassignment_count: int = 0
    max_tokens: int = 32_000
    timeout_s: float = 300.0


class Session(BaseModel):
    """Persistent user workspace session linked to a local folder/file or GitHub repo."""

    session_id: str = Field(default_factory=lambda: new_id("ses"))
    title: str = "New session"
    source_type: Literal["local", "github"] = "local"
    project_root: str
    focus_file: str | None = None
    github_url: str | None = None
    github_branch: str | None = None
    autonomy: AutonomyMode = "auto"
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ChatAttachment(BaseModel):
    """Image or file attached to a SessionMessage and stored inside the session workspace."""

    attachment_id: str = Field(default_factory=lambda: new_id("att"))
    name: str
    mime_type: str
    kind: Literal["image", "text", "binary"] = "text"
    size_bytes: int = 0
    rel_path: str
    url: str = ""
    extracted_preview: str = ""


class SessionMessage(BaseModel):
    """Chat message or steering directive within a Session timeline."""

    message_id: str = Field(default_factory=lambda: new_id("smsg"))
    session_id: str
    task_run_id: str | None = None
    role: Literal["user", "orriven", "system"]
    content: str
    attachments: list[ChatAttachment] = Field(default_factory=list)
    # Token / cost telemetry populated for orriven-role messages
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    model_used: str = ""
    is_compacted: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class TaskRun(BaseModel):
    """Top-level user objective coordinated by Orriven."""

    task_run_id: str = Field(default_factory=lambda: new_id("run"))
    session_id: str | None = None
    goal: str
    domain: DomainKind = "general"
    project_root: str
    workspace_mode: Literal["git", "snapshot"] = "snapshot"
    autonomy: AutonomyMode = "auto"
    status: TaskRunStatus = "pending"
    budget_usd: float = 5.0
    spent_usd: float = 0.0
    total_tokens: int = 0
    replan_cycles: int = 0
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class EvaluationRecord(BaseModel):
    """Multi-signal score breakdown emitted by Orriven's Scorer."""

    eval_id: str = Field(default_factory=lambda: new_id("eval"))
    task_run_id: str
    task_node_id: str
    agent_instance_id: str
    blueprint_id: str
    deterministic_score: float | None = Field(default=None, ge=0.0, le=1.0)
    judge_score: float = Field(ge=0.0, le=1.0)
    governance_score: float = Field(ge=0.0, le=1.0)
    efficiency_score: float = Field(ge=0.0, le=1.0)
    calibration_score: float | None = Field(default=None, ge=0.0, le=1.0)
    human_score: float | None = Field(default=None, ge=0.0, le=1.0)
    composite_score: float = Field(ge=0.0, le=1.0)
    verdict: Literal["accept", "revise", "reject"]
    evidence: list[str] = Field(default_factory=list)
    failure_tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class NeuroControlSignal(BaseModel):
    """Modulatory oversight signals broadcast by Orriven to shape collective behavior."""

    signal_id: str = Field(default_factory=lambda: new_id("ctrl"))
    target_scope: Literal["global", "group", "instance"] = "global"
    target_id: str | None = None
    exploration_gain: float = Field(default=0.35, ge=0.0, le=1.0)
    precision_rigor: float = Field(default=0.70, ge=0.0, le=1.0)
    attention_priority: float = Field(default=0.50, ge=0.0, le=1.0)
    inhibitory_damping: float = Field(default=0.0, ge=0.0, le=1.0)
    tier_override: ModelTier | None = None
    directive_note: str | None = None
    created_at: datetime = Field(default_factory=utc_now)

