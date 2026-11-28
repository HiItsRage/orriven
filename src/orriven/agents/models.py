"""Domain models for Orriven agents, cognition, identity, and communication."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from orriven.core.config import ModelTier
from orriven.core.models import NeuroControlSignal, new_id, utc_now

LifecycleState = Literal["candidate", "proven", "elite", "probation", "destructed"]
CognitivePhase = Literal["perceive", "appraise", "plan", "act", "reflect", "paused"]
GroupTopology = Literal["pipeline", "parallel_swarm", "critic_pair", "tournament"]
AccessTier = Literal["restricted", "contributor", "lead", "privileged"]
MessageKind = Literal[
    "handoff",
    "request_info",
    "provide_info",
    "review_feedback",
    "reassignment_request",
    "volunteer_offer",
    "neuro_signal",
    "escalation",
    "broadcast_decision",
]


def compute_bayesian_rating(
    total_score: float,
    runs_count: int,
    *,
    prior_mean: float = 0.55,
    prior_weight: int = 3,
) -> float:
    """Compute Bayesian-shrunk rating so low-sample agents don't outrank proven ones."""
    return (prior_weight * prior_mean + total_score) / (prior_weight + max(0, runs_count))


class AgentBlueprint(BaseModel):
    """Persistent evolvable template stored in the Agent Registry."""

    blueprint_id: str = Field(default_factory=lambda: new_id("bp"))
    name: str
    chosen_name: str
    identity_statement: str = ""
    version: int = 1
    parent_blueprint_id: str | None = None
    category: str
    tags: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=lambda: ["general"])
    system_prompt: str
    operating_rules: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    model_tier: ModelTier = "specialist"
    temperature: float = Field(default=0.25, ge=0.0, le=2.0)
    lifecycle_state: LifecycleState = "candidate"
    pinned: bool = False
    runs_count: int = 0
    accept_count: int = 0
    reject_count: int = 0
    ema_score: float = Field(default=0.50, ge=0.0, le=1.0)
    bayesian_rating: float = Field(default=0.55, ge=0.0, le=1.0)
    calibration_score: float = Field(default=0.50, ge=0.0, le=1.0)
    avg_token_cost: float = 0.0
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class AgentGroup(BaseModel):
    """Categorized team of agent instances collaborating on related tasks."""

    group_id: str = Field(default_factory=lambda: new_id("grp"))
    task_run_id: str
    name: str
    category: str
    topology: GroupTopology = "parallel_swarm"
    member_instance_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class AgentInstance(BaseModel):
    """Ephemeral worker instantiated for a specific TaskNode and workspace."""

    instance_id: str = Field(default_factory=lambda: new_id("agt"))
    task_run_id: str
    blueprint_id: str
    group_id: str | None = None
    display_name: str
    category: str
    access_tier: AccessTier = "contributor"
    model_tier: ModelTier = "specialist"
    role_label: str = ""
    shared_folders: list[str] = Field(default_factory=list)
    workspace_path: str
    status: Literal["idle", "running", "waiting", "completed", "terminated"] = "idle"
    created_at: datetime = Field(default_factory=utc_now)


class FolderAccessGrant(BaseModel):
    """Cross-agent folder access grant inside an active TaskRun."""

    grant_id: str = Field(default_factory=lambda: new_id("grant"))
    task_run_id: str
    owner_agent_id: str
    target_id: str  # agent_id, "group:<id>", or "*"
    rel_path: str
    permission: Literal["read", "write"] = "read"
    granted_by: str
    created_at: datetime = Field(default_factory=utc_now)


class CognitiveState(BaseModel):
    """Live metacognitive state tracked per active AgentInstance."""

    instance_id: str
    chosen_name: str
    current_phase: CognitivePhase = "perceive"
    working_beliefs: list[str] = Field(default_factory=list)
    epistemic_confidence: float = Field(default=0.70, ge=0.0, le=1.0)
    role_fit_score: float = Field(default=0.80, ge=0.0, le=1.0)
    cognitive_load: float = Field(default=0.10, ge=0.0, le=1.0)
    drift_count: int = 0
    identified_gaps: list[str] = Field(default_factory=list)
    active_neuro_signal: NeuroControlSignal = Field(default_factory=NeuroControlSignal)
    updated_at: datetime = Field(default_factory=utc_now)


class ReassignmentRequest(BaseModel):
    """Agent-initiated proposal to hand off, swap, volunteer for, or split a task."""

    request_id: str = Field(default_factory=lambda: new_id("reas"))
    task_run_id: str
    source_instance_id: str
    source_node_id: str
    request_type: Literal[
        "request_reassignment",
        "volunteer_transfer",
        "propose_swap",
        "request_split",
    ]
    reason: str
    recommended_category: str | None = None
    recommended_tags: list[str] = Field(default_factory=list)
    target_node_id: str | None = None
    handoff_notes: str = ""
    status: Literal["pending", "approved", "denied", "auto_executed"] = "pending"
    created_at: datetime = Field(default_factory=utc_now)


class AgentMessage(BaseModel):
    """Typed message sent over the audited inter-agent communication bus."""

    message_id: str = Field(default_factory=lambda: new_id("msg"))
    task_run_id: str
    thread_id: str = Field(default_factory=lambda: new_id("thr"))
    sender_id: str
    recipient_id: str
    sender_name: str | None = None
    recipient_name: str | None = None
    kind: MessageKind
    summary: str
    body: str
    referenced_files: list[str] = Field(default_factory=list)
    hop_count: int = 1
    timestamp: datetime = Field(default_factory=utc_now)

