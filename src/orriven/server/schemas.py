"""Pydantic request schemas for the Orriven HTTP API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from orriven.core.config import AutonomyMode, PermissionProfileId
from orriven.core.models import DomainKind
from orriven.tools.attachments import AttachmentUploadInput
from orriven.tools.mcp_bridge import MCPTransport


class CreateSessionRequest(BaseModel):
    """Create a persistent workspace session linked to a folder/file or GitHub repo."""

    title: str | None = None
    source_type: Literal["local", "github"] = "local"
    local_path: str | None = None
    github_url: str | None = None
    github_branch: str | None = None
    autonomy: AutonomyMode | None = None


class SessionFileWriteRequest(BaseModel):
    """Create or overwrite a UTF-8 text file inside the session project root."""

    path: str
    content: str


class SessionMkdirRequest(BaseModel):
    """Create a directory inside the session project root."""

    path: str


class UpdateSessionRequest(BaseModel):
    """Rename or re-link an existing Session."""

    title: str | None = None
    source_type: Literal["local", "github"] | None = None
    local_path: str | None = None
    github_url: str | None = None
    github_branch: str | None = None
    autonomy: AutonomyMode | None = None


class SessionMessageRequest(BaseModel):
    """Send a direct chat turn, delegated task, or live steering instruction inside a Session."""

    content: str = ""
    domain: DomainKind = "general"
    mode: Literal["auto", "chat", "task", "steer"] = "auto"
    autonomy: AutonomyMode | None = None
    budget_usd: float | None = None
    attachments: list[AttachmentUploadInput] = Field(default_factory=list)


class GitAuthRequest(BaseModel):
    """Save or clear GitHub personal access token for private repo access."""

    token: str


class GitCheckoutRequest(BaseModel):
    """Switch or create a Git branch."""

    branch: str
    create: bool = False


class GitCommitRequest(BaseModel):
    """Commit staged/modified files in session repository."""

    message: str


class GitPushRequest(BaseModel):
    """Push current or named branch to origin."""

    branch: str | None = None


class CreateFolderRequest(BaseModel):
    """Create a folder inside a browsed parent directory."""

    parent_path: str
    name: str


class StartRunRequest(BaseModel):
    """Payload to launch a standalone TaskRun from the API."""

    goal: str
    project_root: str | None = None
    session_id: str | None = None
    focus_file: str | None = None
    domain: DomainKind = "general"
    autonomy: AutonomyMode | None = None
    budget_usd: float | None = None


class ProposalDecisionRequest(BaseModel):
    """Human decision payload for a pending ChangeProposal."""

    notes: str | None = None


class RecipeUpdateRequest(BaseModel):
    """Mutable fields accepted when updating a saved workflow recipe."""

    title: str | None = None
    domain: str | None = None
    category: str | None = None
    trigger_pattern: str | None = None
    steps: list[str] | None = None
    pitfalls_to_avoid: list[str] | None = None
    verification_checks: list[str] | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class AntiPatternCreateRequest(BaseModel):
    """Payload to record a new persistent anti-pattern / known issue rule."""

    domain: str = "general"
    category: str = "general"
    title: str
    avoidance_rule: str
    failure_tags: list[str] = Field(default_factory=list)


class AntiPatternUpdateRequest(BaseModel):
    """Mutable fields accepted when editing an existing anti-pattern rule."""

    domain: str | None = None
    category: str | None = None
    title: str | None = None
    avoidance_rule: str | None = None
    failure_tags: list[str] | None = None


class SkillUpsertRequest(BaseModel):
    """Create or update a custom SKILL.md craft bundle in user or workspace scope."""

    skill_id: str
    name: str
    description: str = ""
    domains: list[str] = Field(default_factory=lambda: ["general"])
    categories: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    priority: int = Field(default=70, ge=0, le=200)
    enabled: bool = True
    planner_guidance: list[str] = Field(default_factory=list)
    craft_principles: list[str] = Field(default_factory=list)
    anti_slop_rules: list[str] = Field(default_factory=list)
    verification_checklist: list[str] = Field(default_factory=list)
    body: str = ""
    scope: Literal["user", "workspace"] = "user"
    session_id: str | None = None


class SkillPatchRequest(BaseModel):
    """Toggle enabled state or edit fields on an existing skill."""

    enabled: bool | None = None
    name: str | None = None
    description: str | None = None
    domains: list[str] | None = None
    categories: list[str] | None = None
    tags: list[str] | None = None
    priority: int | None = Field(default=None, ge=0, le=200)
    planner_guidance: list[str] | None = None
    craft_principles: list[str] | None = None
    anti_slop_rules: list[str] | None = None
    verification_checklist: list[str] | None = None
    body: str | None = None
    scope: Literal["user", "workspace"] | None = None
    session_id: str | None = None


class BrowserLockRequest(BaseModel):
    """Lock or unlock user control on an Orriven-controlled browser window."""

    locked: bool = True
    mode: Literal["auto", "full", "page", "unlocked"] | None = None


class NeuroUpdateRequest(BaseModel):
    """Coordinator control adjustments sent from UI/CLI."""

    target_scope: str = "global"
    target_id: str | None = None
    exploration_gain: float
    precision_rigor: float
    attention_priority: float
    inhibitory_damping: float
    directive_note: str | None = None


class FeedbackRequest(BaseModel):
    """User score override payload for an evaluation record."""

    eval_id: str
    human_score: float


class ReassignmentDecisionRequest(BaseModel):
    """Approve or deny a pending reassignment request."""

    approved: bool


class ProviderSetupRequest(BaseModel):
    """Configure an LLM provider, model tiers, and optional API base/key."""

    provider: str
    api_key: str | None = None
    api_base: str | None = None
    api_version: str | None = None
    architect_model: str | None = None
    specialist_model: str | None = None
    fast_model: str | None = None
    embedding_model: str | None = None


class InitialSetupRequest(BaseModel):
    """Unified onboarding payload covering permissions, provider, models, and MCP."""

    acknowledged_risk: bool = True
    permission_profile: PermissionProfileId = "full"
    sandbox: dict[str, Any] | None = None
    autonomy: AutonomyMode | None = None
    default_budget_usd: float | None = None
    provider: str | None = None
    api_key: str | None = None
    api_base: str | None = None
    api_version: str | None = None
    architect_model: str | None = None
    specialist_model: str | None = None
    fast_model: str | None = None
    embedding_model: str | None = None
    github_token: str | None = None
    mcp_presets: list[str] | None = None
    skip: bool = False


class ProviderModelsRequest(BaseModel):
    """Query live models from all working providers or a specific target provider."""

    provider: str | None = None
    api_key: str | None = None
    api_base: str | None = None
    live_only: bool = True
    verify_working: bool = False


class MCPServerUpsertRequest(BaseModel):
    """Create or update an MCP server integration."""

    name: str
    preset: str | None = None
    transport: MCPTransport = "auto"
    command: str | None = None
    args: list[str] | None = None
    url: str | None = None
    env: dict[str, str] | None = None
    headers: dict[str, str] | None = None
    cwd: str | None = None
    disabled: bool = False
    category: str = "general"
    notes: str = ""
    project_root: str | None = None


class MCPServerToggleRequest(BaseModel):
    """Enable or disable an existing MCP server without altering stored credentials."""

    disabled: bool
    project_root: str | None = None


class SettingsUpdateRequest(BaseModel):
    """Partial settings update persisted to config.toml and applied live."""

    sandbox: dict[str, Any] | None = None
    coordinator: dict[str, Any] | None = None
    llm: dict[str, Any] | None = None


class ApiKeyUpdateRequest(BaseModel):
    """Store or clear a provider API key or URL override in ~/.orriven/.env."""

    env_var: str
    value: str = ""


class BenchmarkRequest(BaseModel):
    """Run multiple LLM models concurrently on the same test prompt."""

    prompt: str
    models: list[str] = Field(default_factory=list)
    system_prompt: str = "You are a helpful, concise assistant."
    temperature: float = 0.2
    max_tokens: int = 1024
    expected_substring: str | None = None


class CompactSessionRequest(BaseModel):
    """Trigger chat history summarization and compaction for a session."""

    force: bool = True


class SimPerturbRequest(BaseModel):
    """Inject an Overseer scenario event / perturbation into a live simulation run."""

    summary: str
    zone: str | None = None
    details: str | None = None
    structures: list[dict[str, Any]] | None = None
    remove_ids: list[str] | None = None
    metrics: dict[str, Any] | None = None


class SimAssetUploadInput(BaseModel):
    """Asset or file uploaded inline to a Simulation workspace via data URL or base64."""

    name: str
    mime_type: str | None = None
    data_url: str | None = None
    data_base64: str | None = None
    size_bytes: int | None = None


class SimControlRequest(BaseModel):
    """Execute real continuous solver steps, HUD/2D controls, scopes, schemas, spawns, or scripts."""

    action: Literal[
        "step",
        "update_params",
        "update_schemas",
        "remove_rule",
        "set_lens",
        "update_scopes",
        "set_scope",
        "update_assets",
        "evolve_asset",
        "spawn",
        "update_entity",
        "remove_entity",
        "brush_field",
        "impulse",
        "fork",
        "reset",
        "set_view_mode",
        "update_hud",
        "draw_2d",
        "custom_action",
    ]
    ticks: int | None = None
    summary: str | None = None
    view_mode: Literal["2d", "3d", "hybrid"] | None = None
    parameters: dict[str, float] | None = None
    active_systems: list[str] | None = None
    laws: list[str] | None = None
    custom_rule: dict[str, Any] | None = None
    custom_rules: list[dict[str, Any]] | None = None
    clear_rules: bool = False
    rule_id: str | None = None
    entity_schemas: dict[str, Any] | list[dict[str, Any]] | None = None
    remove_kinds: list[str] | None = None
    observation_lens: dict[str, Any] | None = None
    spatial_scopes: dict[str, Any] | list[dict[str, Any]] | None = None
    active_scope: str | None = None
    scope_id: str | None = None
    scope: dict[str, Any] | None = None
    remove_scopes: list[str] | None = None
    environment: dict[str, Any] | None = None
    environment_state: dict[str, Any] | None = None
    environment_schema: dict[str, Any] | list[dict[str, Any]] | None = None
    replace: bool = False
    custom_hud: dict[str, Any] | None = None
    draw_2d: list[dict[str, Any]] | None = None
    merge: bool = False
    action_id: str | None = None
    hook: str | None = None
    value: Any = None
    step_after: bool = True
    x: float | None = None
    y: float | None = None
    z: float | None = None
    vx: float | None = None
    vy: float | None = None
    vz: float | None = None
    kind: str | None = None
    label: str | None = None
    parent_id: str | None = None
    color: str | None = None
    asset: str | None = None
    asset_id: str | None = None
    model_url: str | None = None
    sprite_url: str | None = None
    texture_url: str | None = None
    mesh_parts: list[dict[str, Any]] | None = None
    vector_2d: list[dict[str, Any]] | None = None
    rotation_y: float | None = None
    asset_catalog: dict[str, Any] | list[dict[str, Any]] | None = None
    remove_asset_ids: list[str] | None = None
    base_asset_id: str | None = None
    new_asset_id: str | None = None
    mutations: dict[str, Any] | None = None
    rebind_kind: str | None = None
    rebind_ids: list[str] | None = None
    elevation_grid: list[list[float]] | None = None
    surface_grid: list[list[str]] | None = None
    terrain_palette: list[str] | None = None
    mass: float | None = None
    charge: float | None = None
    scale: float | None = None
    delta: float | None = None
    id: str | None = None
    entity_id: str | None = None
    locked: bool | None = None
    dvx: float | None = None
    dvy: float | None = None
    dvz: float | None = None
    at_tick: int | None = None
    state: dict[str, Any] | None = None


class CreateSimulationRequest(BaseModel):
    """Create a standalone simulation experiment independent of normal chat."""

    title: str | None = None
    prompt: str = ""
    preset_id: str | None = None
    biome: str | None = None
    scale: str | None = None
    simulation_mode: str | None = None
    ground_style: str | None = None
    terrain_shape: str | None = None
    view_mode: Literal["2d", "3d", "hybrid"] | None = None
    active_systems: list[str] | None = None
    laws: list[str] | None = None
    parameters: dict[str, float] | None = None
    entity_schemas: dict[str, Any] | list[dict[str, Any]] | None = None
    observation_lens: dict[str, Any] | None = None
    spatial_scopes: dict[str, Any] | list[dict[str, Any]] | None = None
    active_scope: str | None = None
    environment_state: dict[str, Any] | None = None
    environment_schema: dict[str, Any] | list[dict[str, Any]] | None = None
    asset_catalog: dict[str, Any] | list[dict[str, Any]] | None = None
    elevation_grid: list[list[float]] | None = None
    surface_grid: list[list[str]] | None = None
    terrain_palette: list[str] | None = None
    width: float | None = None
    depth: float | None = None
    dimensions_label: str | None = None
    default_actor_kind: str | None = None
    seed_entities: bool = True
    blank: bool = False


class UpdateSimulationRequest(BaseModel):
    """Rename or update settings on an existing standalone simulation."""

    title: str | None = None


class SimMessageRequest(BaseModel):
    """Send a natural-language instruction, scenario, or asset upload to Orriven."""

    content: str = ""
    attachments: list[SimAssetUploadInput] = Field(default_factory=list)


class SimAssetBatchRequest(BaseModel):
    """Upload one or more PNG/3D/file assets directly into a Simulation workspace."""

    attachments: list[SimAssetUploadInput] = Field(default_factory=list)


class SimFileWriteRequest(BaseModel):
    """Write or update a text script/config inside a Simulation's local workspace."""

    content: str
