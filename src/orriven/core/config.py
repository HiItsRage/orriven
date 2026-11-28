"""Configuration loading and path resolution for Orriven."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from orriven.tools.mcp_bridge import MCP_PRESETS, MCPServerConfig, save_mcp_json_server

ModelTier = Literal["architect", "specialist", "fast_worker"]
AutonomyMode = Literal["auto", "guarded", "copilot"]
SandboxMode = Literal["local", "docker"]
WorkspaceMode = Literal["auto", "git", "snapshot"]
PermissionProfileId = Literal["full", "coding", "strict", "custom"]
SetupSource = Literal["cli", "web"]


def default_orriven_home() -> Path:
    """Resolve global ~/.orriven home directory, honoring ORRIVEN_HOME if set."""
    env_home = os.environ.get("ORRIVEN_HOME")
    if env_home and env_home.strip():
        return Path(env_home).expanduser().resolve()
    return Path.home() / ".orriven"


class TierModelProfile(BaseModel):
    """Model and sampling configuration for a logical tier."""

    model: str
    temperature: float = 0.2
    max_tokens: int = 4096
    api_base: str | None = None
    api_key_env: str | None = None
    api_version: str | None = None


class LLMSettings(BaseModel):
    """Role-tiered provider-agnostic LLM settings."""

    architect: TierModelProfile = Field(
        default_factory=lambda: TierModelProfile(
            model="gemini/gemini-2.5-pro",
            temperature=0.2,
            max_tokens=8192,
        )
    )
    specialist: TierModelProfile = Field(
        default_factory=lambda: TierModelProfile(
            model="gemini/gemini-2.5-flash",
            temperature=0.25,
            max_tokens=8192,
        )
    )
    fast_worker: TierModelProfile = Field(
        default_factory=lambda: TierModelProfile(
            model="ollama/qwen2.5:7b",
            temperature=0.1,
            max_tokens=2048,
        )
    )
    embedding_model: str = "ollama/nomic-embed-text"
    image_model: str | None = None
    request_timeout_s: float = 90.0
    retry_attempts: int = 0
    retry_base_delay_s: float = 60.0
    retry_max_delay_s: float = 60.0
    rate_limit_cooldown_s: float = 60.0
    offline_retry_delay_s: float = 60.0
    cross_tier_failover: bool = False


class ServerSettings(BaseModel):
    """Local API and web workbench server settings."""

    host: str = "127.0.0.1"
    port: int = 7420


class SandboxSettings(BaseModel):
    """Execution isolation and runtime limits."""

    mode: SandboxMode = "local"
    command_timeout_s: float = 120.0
    max_output_bytes: int = 65_536
    docker_image: str = "python:3.12-slim"
    docker_network_disabled: bool = True
    allow_pc_access: bool = True
    allow_pc_exec: bool = True
    allow_pc_desktop: bool = True
    allow_mcp: bool = True
    internet_enabled: bool = True
    browser_enabled: bool = True
    browser_engine: Literal["auto", "chromium", "mozilla"] = "auto"
    browser_remote_url: str | None = None
    browser_headless: bool = False
    browser_lock_user_input: bool = True
    browser_lock_mode: Literal["auto", "full", "page", "off"] = "auto"
    browser_executable: str | None = None
    browser_profile_dir: Path | None = None
    browser_close_on_exit: bool | None = None


class CoordinatorDefaults(BaseModel):
    """Default bounds for Orriven supervision and control signals."""

    autonomy: AutonomyMode = "auto"
    max_replan_cycles: int = 5
    max_total_nodes: int = 60
    max_comms_hops: int = 6
    exploration_rate: float = 0.15
    default_budget_usd: float = 5.0


class SetupSettings(BaseModel):
    """Shared initial setup & permission profile status across CLI and Web UI."""

    completed: bool = False
    completed_at: str | None = None
    completed_via: SetupSource | None = None
    permission_profile: PermissionProfileId = "full"
    acknowledged_risk: bool = False


class OrrivenSettings(BaseSettings):
    """Global application settings resolved from env vars and ~/.orriven/config.toml."""

    model_config = SettingsConfigDict(
        env_prefix="ORRIVEN_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    home_dir: Path = Field(default_factory=default_orriven_home)
    db_path: Path | None = None
    llm: LLMSettings = Field(default_factory=LLMSettings)
    server: ServerSettings = Field(default_factory=ServerSettings)
    sandbox: SandboxSettings = Field(default_factory=SandboxSettings)
    coordinator: CoordinatorDefaults = Field(default_factory=CoordinatorDefaults)
    setup: SetupSettings = Field(default_factory=SetupSettings)
    mcp_servers: dict[str, MCPServerConfig] = Field(default_factory=dict)

    @property
    def resolved_db_path(self) -> Path:
        """Return the active SQLite database file path."""
        return self.db_path or (self.home_dir / "orriven.db")

    @property
    def config_file_path(self) -> Path:
        """Return the global TOML configuration file path."""
        return self.home_dir / "config.toml"

    def ensure_home(self) -> Path:
        """Ensure ~/.orriven directory tree exists and return it."""
        self.home_dir.mkdir(parents=True, exist_ok=True)
        (self.home_dir / "sandboxes").mkdir(parents=True, exist_ok=True)
        return self.home_dir


class ProjectConfig(BaseModel):
    """Per-project configuration stored in <project_root>/.orriven/project.json."""

    project_name: str
    domain: str = "general"
    workspace_mode: Literal["git", "snapshot"] = "snapshot"
    autonomy: AutonomyMode = "auto"
    sandbox_mode: SandboxMode = "local"


def load_settings(home_dir: Path | None = None) -> OrrivenSettings:
    """Load global settings, merging ~/.orriven/.env and ~/.orriven/config.toml."""
    base_home = home_dir or default_orriven_home()
    env_path = base_home / ".env"
    if env_path.is_file():
        load_dotenv(env_path, override=False)

    toml_path = base_home / "config.toml"
    file_data: dict[str, Any] = {}
    if toml_path.is_file():
        with toml_path.open("rb") as fh:
            file_data = tomllib.load(fh)
    raw_llm = file_data.get("llm")
    if isinstance(raw_llm, dict):
        for tier_key in ("architect", "specialist", "fast_worker"):
            tier_tbl = raw_llm.get(tier_key)
            if isinstance(tier_tbl, dict):
                tier_tbl.pop("fallback_models", None)
        # Upgrade legacy pre-change auto-written defaults to 1-minute unlimited retries
        if (
            raw_llm.get("retry_attempts") == 2
            and raw_llm.get("retry_base_delay_s") == 0.75
            and raw_llm.get("retry_max_delay_s") == 15.0
            and raw_llm.get("rate_limit_cooldown_s") == 15.0
            and raw_llm.get("offline_retry_delay_s") == 1.5
        ):
            for k in (
                "retry_attempts",
                "retry_base_delay_s",
                "retry_max_delay_s",
                "rate_limit_cooldown_s",
                "offline_retry_delay_s",
            ):
                raw_llm.pop(k, None)
    file_data.setdefault("home_dir", base_home)
    return OrrivenSettings(**file_data)


@dataclass(frozen=True)
class PermissionProfileSpec:
    """Named permission & isolation posture shared between CLI and Web onboarding."""

    id: PermissionProfileId
    label: str
    description: str
    default_autonomy: AutonomyMode
    sandbox_overrides: dict[str, Any]


_PERMISSION_PROFILE_SPECS: tuple[PermissionProfileSpec, ...] = (
    PermissionProfileSpec(
        id="full",
        label="Full Workstation Collaboration",
        description=(
            "Local workspace with host PC inspect, commands, desktop GUI control, "
            "collaborative browser tabs, and MCP tools."
        ),
        default_autonomy="auto",
        sandbox_overrides={
            "mode": "local",
            "allow_pc_access": True,
            "allow_pc_exec": True,
            "allow_pc_desktop": True,
            "allow_mcp": True,
            "internet_enabled": True,
            "browser_enabled": True,
            "browser_headless": False,
            "browser_lock_user_input": True,
        },
    ),
    PermissionProfileSpec(
        id="coding",
        label="Guarded Coding Sandbox",
        description=(
            "Local workspace with read-only host inspection, browser, and MCP; "
            "blocks host app launches and GUI desktop control."
        ),
        default_autonomy="guarded",
        sandbox_overrides={
            "mode": "local",
            "allow_pc_access": True,
            "allow_pc_exec": False,
            "allow_pc_desktop": False,
            "allow_mcp": True,
            "internet_enabled": True,
            "browser_enabled": True,
            "browser_headless": False,
            "browser_lock_user_input": True,
        },
    ),
    PermissionProfileSpec(
        id="strict",
        label="Strict Isolated Sandbox",
        description=(
            "Docker container sandbox with outbound container network disabled; "
            "disables host PC, desktop GUI, and host browser access."
        ),
        default_autonomy="copilot",
        sandbox_overrides={
            "mode": "docker",
            "docker_network_disabled": True,
            "allow_pc_access": False,
            "allow_pc_exec": False,
            "allow_pc_desktop": False,
            "allow_mcp": True,
            "internet_enabled": False,
            "browser_enabled": False,
            "browser_headless": True,
            "browser_lock_user_input": False,
        },
    ),
)

PERMISSION_PROFILES: dict[PermissionProfileId, PermissionProfileSpec] = {
    spec.id: spec for spec in _PERMISSION_PROFILE_SPECS
}


def infer_permission_profile(sandbox: SandboxSettings) -> PermissionProfileId:
    """Infer matching permission profile name from concrete sandbox flags."""
    for spec in _PERMISSION_PROFILE_SPECS:
        if all(getattr(sandbox, k) == v for k, v in spec.sandbox_overrides.items()):
            return spec.id
    return "custom"


def serialize_permission_profiles() -> list[dict[str, Any]]:
    """Serialize permission profile presets for UI & API responses."""
    return [
        {
            "id": spec.id,
            "label": spec.label,
            "description": spec.description,
            "default_autonomy": spec.default_autonomy,
            "sandbox": dict(spec.sandbox_overrides),
        }
        for spec in _PERMISSION_PROFILE_SPECS
    ]


def is_onboarding_needed(settings: OrrivenSettings) -> bool:
    """Return True when initial CLI or Web onboarding has not yet been completed."""
    if settings.setup.completed:
        return False
    return not (
        settings.config_file_path.is_file()
        and (detect_configured_providers() or settings.setup.acknowledged_risk)
    )


@dataclass(frozen=True)
class ProviderSpec:
    """Metadata and default role-tiered models for an LLM provider."""

    id: str
    label: str
    category: Literal["cloud", "inference", "enterprise", "local", "custom"]
    architect_model: str
    specialist_model: str
    fast_model: str
    api_key_env: str | None = None
    alias_key_envs: tuple[str, ...] = ()
    api_base_env: str | None = None
    default_api_base: str | None = None
    requires_api_key: bool = True
    aliases: tuple[str, ...] = ()
    notes: str = ""


_PROVIDER_SPECS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id="gemini",
        label="Google Gemini",
        category="cloud",
        architect_model="gemini/gemini-2.5-pro",
        specialist_model="gemini/gemini-2.5-flash",
        fast_model="gemini/gemini-2.5-flash-lite",
        api_key_env="GEMINI_API_KEY",
        alias_key_envs=("GOOGLE_API_KEY",),
    ),
    ProviderSpec(
        id="openai",
        label="OpenAI",
        category="cloud",
        architect_model="openai/gpt-4.1",
        specialist_model="openai/gpt-4.1-mini",
        fast_model="openai/gpt-4.1-nano",
        api_key_env="OPENAI_API_KEY",
        api_base_env="OPENAI_API_BASE",
    ),
    ProviderSpec(
        id="anthropic",
        label="Anthropic Claude",
        category="cloud",
        architect_model="anthropic/claude-sonnet-4-5",
        specialist_model="anthropic/claude-sonnet-4-5",
        fast_model="anthropic/claude-haiku-4-5",
        api_key_env="ANTHROPIC_API_KEY",
        alias_key_envs=("ANTHROPIC_AUTH_TOKEN",),
    ),
    ProviderSpec(
        id="nvidia_nim",
        label="NVIDIA NIM",
        category="inference",
        architect_model="nvidia_nim/meta/llama-3.3-70b-instruct",
        specialist_model="nvidia_nim/qwen/qwen2.5-coder-32b-instruct",
        fast_model="nvidia_nim/meta/llama-3.1-8b-instruct",
        api_key_env="NVIDIA_NIM_API_KEY",
        alias_key_envs=("NVIDIA_API_KEY",),
        api_base_env="NVIDIA_NIM_API_BASE",
        default_api_base="https://integrate.api.nvidia.com/v1",
        aliases=("nvidia", "nim"),
        notes="Cloud or self-hosted NVIDIA NIM microservice.",
    ),
    ProviderSpec(
        id="groq",
        label="Groq",
        category="inference",
        architect_model="groq/llama-3.3-70b-versatile",
        specialist_model="groq/llama-3.3-70b-versatile",
        fast_model="groq/llama-3.1-8b-instant",
        api_key_env="GROQ_API_KEY",
    ),
    ProviderSpec(
        id="deepseek",
        label="DeepSeek",
        category="cloud",
        architect_model="deepseek/deepseek-reasoner",
        specialist_model="deepseek/deepseek-chat",
        fast_model="deepseek/deepseek-chat",
        api_key_env="DEEPSEEK_API_KEY",
    ),
    ProviderSpec(
        id="mistral",
        label="Mistral AI",
        category="cloud",
        architect_model="mistral/mistral-large-latest",
        specialist_model="mistral/codestral-latest",
        fast_model="mistral/mistral-small-latest",
        api_key_env="MISTRAL_API_KEY",
    ),
    ProviderSpec(
        id="xai",
        label="xAI Grok",
        category="cloud",
        architect_model="xai/grok-3",
        specialist_model="xai/grok-3-mini",
        fast_model="xai/grok-3-mini-fast",
        api_key_env="XAI_API_KEY",
        aliases=("grok",),
    ),
    ProviderSpec(
        id="openrouter",
        label="OpenRouter",
        category="inference",
        architect_model="openrouter/google/gemini-2.5-pro",
        specialist_model="openrouter/openai/gpt-4.1-mini",
        fast_model="openrouter/google/gemini-2.5-flash-lite",
        api_key_env="OPENROUTER_API_KEY",
    ),
    ProviderSpec(
        id="cerebras",
        label="Cerebras",
        category="inference",
        architect_model="cerebras/llama-3.3-70b",
        specialist_model="cerebras/llama-3.3-70b",
        fast_model="cerebras/llama3.1-8b",
        api_key_env="CEREBRAS_API_KEY",
        api_base_env="CEREBRAS_API_BASE",
    ),
    ProviderSpec(
        id="sambanova",
        label="SambaNova",
        category="inference",
        architect_model="sambanova/Meta-Llama-3.3-70B-Instruct",
        specialist_model="sambanova/Qwen2.5-Coder-32B-Instruct",
        fast_model="sambanova/Meta-Llama-3.1-8B-Instruct",
        api_key_env="SAMBANOVA_API_KEY",
        api_base_env="SAMBANOVA_API_BASE",
    ),
    ProviderSpec(
        id="together_ai",
        label="Together AI",
        category="inference",
        architect_model="together_ai/meta-llama/Llama-3.3-70B-Instruct-Turbo",
        specialist_model="together_ai/Qwen/Qwen2.5-Coder-32B-Instruct",
        fast_model="together_ai/meta-llama/Meta-Llama-3.1-8B-Instruct-Turbo",
        api_key_env="TOGETHERAI_API_KEY",
        alias_key_envs=("TOGETHER_API_KEY",),
        aliases=("together",),
    ),
    ProviderSpec(
        id="fireworks_ai",
        label="Fireworks AI",
        category="inference",
        architect_model="fireworks_ai/accounts/fireworks/models/llama-v3p3-70b-instruct",
        specialist_model="fireworks_ai/accounts/fireworks/models/qwen2p5-coder-32b-instruct",
        fast_model="fireworks_ai/accounts/fireworks/models/llama-v3p1-8b-instruct",
        api_key_env="FIREWORKS_AI_API_KEY",
        aliases=("fireworks",),
    ),
    ProviderSpec(
        id="deepinfra",
        label="DeepInfra",
        category="inference",
        architect_model="deepinfra/meta-llama/Llama-3.3-70B-Instruct",
        specialist_model="deepinfra/Qwen/Qwen2.5-Coder-32B-Instruct",
        fast_model="deepinfra/meta-llama/Meta-Llama-3.2-3B-Instruct",
        api_key_env="DEEPINFRA_API_KEY",
    ),
    ProviderSpec(
        id="nebius",
        label="Nebius AI Studio",
        category="inference",
        architect_model="nebius/meta-llama/Llama-3.3-70B-Instruct",
        specialist_model="nebius/Qwen/Qwen2.5-Coder-32B-Instruct",
        fast_model="nebius/meta-llama/Meta-Llama-3.1-8B-Instruct",
        api_key_env="NEBIUS_API_KEY",
        api_base_env="NEBIUS_API_BASE",
    ),
    ProviderSpec(
        id="cohere",
        label="Cohere",
        category="cloud",
        architect_model="cohere_chat/command-a-03-2025",
        specialist_model="cohere_chat/command-r-plus-08-2024",
        fast_model="cohere_chat/command-r7b-12-2024",
        api_key_env="COHERE_API_KEY",
        alias_key_envs=("COHEREAI_API_KEY",),
        aliases=("cohere_chat",),
    ),
    ProviderSpec(
        id="perplexity",
        label="Perplexity",
        category="cloud",
        architect_model="perplexity/sonar-reasoning-pro",
        specialist_model="perplexity/sonar-pro",
        fast_model="perplexity/sonar",
        api_key_env="PERPLEXITYAI_API_KEY",
        alias_key_envs=("PERPLEXITY_API_KEY",),
    ),
    ProviderSpec(
        id="huggingface",
        label="Hugging Face",
        category="inference",
        architect_model="huggingface/Qwen/Qwen2.5-72B-Instruct",
        specialist_model="huggingface/Qwen/Qwen2.5-Coder-32B-Instruct",
        fast_model="huggingface/Qwen/Qwen2.5-7B-Instruct",
        api_key_env="HUGGINGFACE_API_KEY",
        alias_key_envs=("HF_TOKEN",),
        aliases=("hf",),
    ),
    ProviderSpec(
        id="github",
        label="GitHub Models",
        category="inference",
        architect_model="github/gpt-4o",
        specialist_model="github/gpt-4o-mini",
        fast_model="github/gpt-4o-mini",
        api_key_env="GITHUB_API_KEY",
        aliases=("github_models",),
    ),
    ProviderSpec(
        id="azure",
        label="Azure OpenAI",
        category="enterprise",
        architect_model="azure/gpt-4.1",
        specialist_model="azure/gpt-4.1-mini",
        fast_model="azure/gpt-4.1-nano",
        api_key_env="AZURE_API_KEY",
        api_base_env="AZURE_API_BASE",
        aliases=("azure_openai",),
        notes="Requires AZURE_API_BASE and AZURE_API_VERSION.",
    ),
    ProviderSpec(
        id="bedrock",
        label="AWS Bedrock",
        category="enterprise",
        architect_model="bedrock/anthropic.claude-3-5-sonnet-20241022-v2:0",
        specialist_model="bedrock/anthropic.claude-3-5-sonnet-20241022-v2:0",
        fast_model="bedrock/anthropic.claude-3-5-haiku-20241022-v1:0",
        api_key_env="AWS_ACCESS_KEY_ID",
        alias_key_envs=("AWS_BEARER_TOKEN_BEDROCK",),
        aliases=("aws", "aws_bedrock"),
        notes="Uses AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY or AWS profile.",
    ),
    ProviderSpec(
        id="vertex_ai",
        label="Google Vertex AI",
        category="enterprise",
        architect_model="vertex_ai/gemini-2.5-pro",
        specialist_model="vertex_ai/gemini-2.5-flash",
        fast_model="vertex_ai/gemini-2.5-flash-lite",
        api_key_env="GOOGLE_APPLICATION_CREDENTIALS",
        alias_key_envs=("VERTEXAI_PROJECT",),
        aliases=("vertex",),
    ),
    ProviderSpec(
        id="ollama",
        label="Ollama (Local)",
        category="local",
        architect_model="ollama/qwen2.5-coder:32b",
        specialist_model="ollama/qwen2.5:14b",
        fast_model="ollama/qwen2.5:7b",
        api_base_env="OLLAMA_API_BASE",
        default_api_base="http://127.0.0.1:11434",
        requires_api_key=False,
    ),
    ProviderSpec(
        id="lm_studio",
        label="LM Studio (Local)",
        category="local",
        architect_model="lm_studio/local-model",
        specialist_model="lm_studio/local-model",
        fast_model="lm_studio/local-model",
        api_key_env="LM_STUDIO_API_KEY",
        api_base_env="LM_STUDIO_API_BASE",
        default_api_base="http://127.0.0.1:1234/v1",
        requires_api_key=False,
        aliases=("lmstudio",),
    ),
    ProviderSpec(
        id="vllm",
        label="vLLM / Hosted vLLM",
        category="local",
        architect_model="hosted_vllm/Qwen/Qwen2.5-32B-Instruct",
        specialist_model="hosted_vllm/Qwen/Qwen2.5-Coder-32B-Instruct",
        fast_model="hosted_vllm/Qwen/Qwen2.5-7B-Instruct",
        api_key_env="HOSTED_VLLM_API_KEY",
        api_base_env="HOSTED_VLLM_API_BASE",
        default_api_base="http://127.0.0.1:8000/v1",
        requires_api_key=False,
        aliases=("hosted_vllm",),
    ),
    ProviderSpec(
        id="openai_compatible",
        label="OpenAI-Compatible Server",
        category="custom",
        architect_model="openai/default",
        specialist_model="openai/default",
        fast_model="openai/default",
        api_key_env="OPENAI_COMPATIBLE_API_KEY",
        api_base_env="OPENAI_COMPATIBLE_API_BASE",
        default_api_base="http://127.0.0.1:8000/v1",
        requires_api_key=False,
        aliases=("custom", "openai_like", "custom_openai"),
        notes="Any OpenAI-compatible HTTP endpoint via api_base.",
    ),
)

PROVIDER_CATALOG: dict[str, ProviderSpec] = {spec.id: spec for spec in _PROVIDER_SPECS}
PROVIDER_ALIASES: dict[str, str] = {
    alias: spec.id for spec in _PROVIDER_SPECS for alias in (spec.id, *spec.aliases)
}

PROVIDER_DEFAULTS: dict[str, tuple[str, str, str, str | None]] = {
    spec.id: (spec.architect_model, spec.specialist_model, spec.fast_model, spec.api_key_env)
    for spec in _PROVIDER_SPECS
}

_KNOWN_LITELLM_PREFIXES: frozenset[str] = frozenset(
    {
        *(spec.id for spec in _PROVIDER_SPECS),
        "hosted_vllm",
        "cohere_chat",
        "openai_like",
        "custom_openai",
        "ollama_chat",
        "azure_ai",
        "bedrock_mantle",
    }
)


def normalize_model_for_provider(provider_id: str, model_name: str) -> str:
    """Prepend the provider's LiteLLM routing prefix if the model ID lacks one."""
    cleaned = model_name.strip()
    first_seg = cleaned.split("/", 1)[0] if "/" in cleaned else ""
    if first_seg in _KNOWN_LITELLM_PREFIXES:
        return cleaned
    prefix_map = {
        "vllm": "hosted_vllm",
        "openai_compatible": "openai",
        "cohere": "cohere_chat",
    }
    prefix = prefix_map.get(provider_id, provider_id)
    return f"{prefix}/{cleaned}"


def resolve_provider_id(name: str) -> str | None:
    """Resolve a provider name or alias (e.g. 'nim' -> 'nvidia_nim') to canonical ID."""
    normalized = name.strip().lower().replace("-", "_").replace(" ", "_")
    return PROVIDER_ALIASES.get(normalized)


def is_provider_configured(spec: ProviderSpec) -> bool:
    """Return True when required credentials or local base env vars exist for a provider."""
    if spec.api_key_env and os.environ.get(spec.api_key_env):
        return True
    if any(os.environ.get(alias_key) for alias_key in spec.alias_key_envs):
        return True
    return bool(
        not spec.requires_api_key and spec.api_base_env and os.environ.get(spec.api_base_env)
    )


def detect_configured_providers() -> list[str]:
    """Return sorted provider IDs whose credentials or local base URLs are configured."""
    return sorted(spec.id for spec in _PROVIDER_SPECS if is_provider_configured(spec))


def is_llm_ready(settings: OrrivenSettings) -> bool:
    """Return True if a provider env is ready or architect uses a local/custom endpoint."""
    if detect_configured_providers():
        return True
    arch = settings.llm.architect
    if arch.api_base:
        return True
    return arch.model.startswith(("ollama/", "lm_studio/", "hosted_vllm/", "vllm/"))


def _toml_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, Path):
        return json.dumps(str(value))
    return json.dumps(value)


def _format_toml_table(header: str, data: dict[str, Any]) -> list[str]:
    items = [(k, v) for k, v in data.items() if v is not None]
    if not items:
        return []
    lines = [f"[{header}]"]
    for key, val in items:
        lines.append(f"{key} = {_toml_literal(val)}")
    return lines


def save_settings_toml(settings: OrrivenSettings) -> Path:
    """Persist LLM, sandbox, coordinator, server, and MCP tables to config.toml."""
    settings.ensure_home()
    blocks: list[str] = []

    llm_scalar = {
        "embedding_model": settings.llm.embedding_model,
        "request_timeout_s": settings.llm.request_timeout_s,
        "retry_attempts": settings.llm.retry_attempts,
        "retry_base_delay_s": settings.llm.retry_base_delay_s,
        "retry_max_delay_s": settings.llm.retry_max_delay_s,
        "rate_limit_cooldown_s": settings.llm.rate_limit_cooldown_s,
        "offline_retry_delay_s": settings.llm.offline_retry_delay_s,
    }
    blocks.append("\n".join(_format_toml_table("llm", llm_scalar)))
    for tier in ("architect", "specialist", "fast_worker"):
        profile: TierModelProfile = getattr(settings.llm, tier)
        blocks.append("\n".join(_format_toml_table(f"llm.{tier}", profile.model_dump(mode="json"))))

    blocks.append(
        "\n".join(_format_toml_table("sandbox", settings.sandbox.model_dump(mode="json")))
    )
    blocks.append(
        "\n".join(
            _format_toml_table("coordinator", settings.coordinator.model_dump(mode="json"))
        )
    )
    blocks.append(
        "\n".join(_format_toml_table("server", settings.server.model_dump(mode="json")))
    )
    blocks.append(
        "\n".join(_format_toml_table("setup", settings.setup.model_dump(mode="json")))
    )
    for srv_name, srv_cfg in settings.mcp_servers.items():
        raw_srv = srv_cfg.model_dump(mode="json", exclude_defaults=True)
        scalar_srv = {k: v for k, v in raw_srv.items() if not isinstance(v, dict)}
        if lines := _format_toml_table(f"mcp_servers.{srv_name}", scalar_srv):
            blocks.append("\n".join(lines))
        for sub_key in ("env", "headers"):
            sub_val = raw_srv.get(sub_key)
            if isinstance(sub_val, dict) and sub_val:
                tbl = _format_toml_table(f"mcp_servers.{srv_name}.{sub_key}", sub_val)
                blocks.append("\n".join(tbl))

    content = "\n\n".join(b for b in blocks if b.strip()) + "\n"
    settings.config_file_path.write_text(content, encoding="utf-8")
    return settings.config_file_path


def save_env_vars(
    updates: dict[str, str | None], *, home_dir: Path | None = None
) -> Path:
    """Save or remove env vars inside ~/.orriven/.env and update os.environ."""
    base_home = home_dir or (Path.home() / ".orriven")
    base_home.mkdir(parents=True, exist_ok=True)
    env_path = base_home / ".env"

    existing: dict[str, str] = {}
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()

    for key, val in updates.items():
        cleaned = (val or "").strip()
        if cleaned:
            existing[key] = cleaned
            os.environ[key] = cleaned
        else:
            existing.pop(key, None)
            os.environ.pop(key, None)

    text = "\n".join(f"{k}={v}" for k, v in existing.items())
    env_path.write_text((text + "\n") if text else "", encoding="utf-8")
    return env_path


def allowed_vault_keys() -> dict[str, str]:
    """Return ordered env variable names editable in Settings along with labels."""
    items: dict[str, str] = {}
    for spec in _PROVIDER_SPECS:
        if spec.api_key_env:
            items.setdefault(spec.api_key_env, f"{spec.label} API Key")
        if spec.api_base_env and spec.category in ("local", "custom", "enterprise"):
            items.setdefault(spec.api_base_env, f"{spec.label} Endpoint URL")
    items.setdefault("NVIDIA_NIM_API_BASE", "NVIDIA NIM Base URL")
    items.setdefault("AZURE_API_BASE", "Azure OpenAI Base URL")
    items.setdefault("AZURE_API_VERSION", "Azure OpenAI API Version")
    items.setdefault("AWS_SECRET_ACCESS_KEY", "AWS Bedrock Secret Access Key")
    items.setdefault("GITHUB_TOKEN", "GitHub Personal Access Token")
    return items


def mask_secret(value: str | None) -> str | None:
    """Return masked hint for UI status without leaking secret values."""
    if not value:
        return None
    if len(value) < 8:
        return "••••"
    return f"{value[:3]}•••{value[-4:]}"


def _apply_provider_to_settings(
    settings: OrrivenSettings,
    *,
    provider: str,
    api_key: str | None = None,
    architect_model: str | None = None,
    specialist_model: str | None = None,
    fast_model: str | None = None,
    ollama_base: str = "http://127.0.0.1:11434",
    api_base: str | None = None,
    api_version: str | None = None,
    embedding_model: str | None = None,
) -> tuple[str, dict[str, str | None]]:
    """Mutate LLM settings in place for a provider and return (canonical_id, env_updates)."""
    canonical = resolve_provider_id(provider)
    if canonical is None:
        supported = ", ".join(PROVIDER_CATALOG)
        raise ValueError(f"Unknown provider '{provider}'. Supported: {supported}")
    spec = PROVIDER_CATALOG[canonical]

    arch = normalize_model_for_provider(canonical, architect_model or spec.architect_model)
    model_spec = normalize_model_for_provider(
        canonical, specialist_model or spec.specialist_model
    )
    fast = normalize_model_for_provider(canonical, fast_model or spec.fast_model)

    resolved_base = api_base or (ollama_base if canonical == "ollama" else spec.default_api_base)
    persist_tier_base = bool(
        api_base or canonical in ("lm_studio", "vllm", "openai_compatible", "azure")
    )

    def _build_profile(model_id: str, existing: TierModelProfile) -> TierModelProfile:
        return TierModelProfile(
            model=model_id,
            temperature=existing.temperature,
            max_tokens=existing.max_tokens,
            api_base=resolved_base if (persist_tier_base and resolved_base) else None,
            api_key_env=(
                spec.api_key_env
                if (canonical == "openai_compatible" and spec.api_key_env)
                else None
            ),
            api_version=api_version if (api_version and canonical == "azure") else None,
        )

    settings.llm.architect = _build_profile(arch, settings.llm.architect)
    settings.llm.specialist = _build_profile(model_spec, settings.llm.specialist)
    settings.llm.fast_worker = _build_profile(fast, settings.llm.fast_worker)
    if embedding_model:
        settings.llm.embedding_model = embedding_model

    env_updates: dict[str, str | None] = {}
    if spec.api_base_env and resolved_base and (
        api_base is not None or not spec.requires_api_key or canonical == "azure"
    ):
        env_updates[spec.api_base_env] = resolved_base

    if canonical == "azure":
        ver = api_version or os.environ.get("AZURE_API_VERSION") or "2024-10-21"
        env_updates["AZURE_API_VERSION"] = ver

    if spec.api_key_env and api_key:
        env_updates[spec.api_key_env] = api_key

    return canonical, env_updates


def save_provider_setup(
    *,
    provider: str,
    api_key: str | None = None,
    architect_model: str | None = None,
    specialist_model: str | None = None,
    fast_model: str | None = None,
    ollama_base: str = "http://127.0.0.1:11434",
    api_base: str | None = None,
    api_version: str | None = None,
    embedding_model: str | None = None,
    home_dir: Path | None = None,
    setup_source: SetupSource = "cli",
) -> Path:
    """Persist provider tier models to config.toml and credentials/bases to .env."""
    settings = load_settings(home_dir)
    settings.ensure_home()
    _canonical, env_updates = _apply_provider_to_settings(
        settings,
        provider=provider,
        api_key=api_key,
        architect_model=architect_model,
        specialist_model=specialist_model,
        fast_model=fast_model,
        ollama_base=ollama_base,
        api_base=api_base,
        api_version=api_version,
        embedding_model=embedding_model,
    )
    if not settings.setup.completed:
        settings.setup = SetupSettings(
            completed=True,
            completed_at=datetime.now(UTC).isoformat(),
            completed_via=setup_source,
            permission_profile=infer_permission_profile(settings.sandbox),
            acknowledged_risk=True,
        )
    save_settings_toml(settings)
    if env_updates:
        save_env_vars(env_updates, home_dir=settings.home_dir)
    return settings.config_file_path


def apply_initial_setup(
    *,
    source: SetupSource,
    home_dir: Path | None = None,
    acknowledged_risk: bool = True,
    permission_profile: PermissionProfileId = "full",
    sandbox_overrides: dict[str, Any] | None = None,
    autonomy: AutonomyMode | None = None,
    default_budget_usd: float | None = None,
    provider: str | None = None,
    api_key: str | None = None,
    api_base: str | None = None,
    api_version: str | None = None,
    ollama_base: str = "http://127.0.0.1:11434",
    architect_model: str | None = None,
    specialist_model: str | None = None,
    fast_model: str | None = None,
    embedding_model: str | None = None,
    github_token: str | None = None,
    mcp_presets: list[str] | None = None,
    skip: bool = False,
) -> OrrivenSettings:
    """Apply and persist full onboarding configuration shared by CLI and Web UI."""
    settings = load_settings(home_dir)
    settings.ensure_home()

    merged_sandbox = settings.sandbox.model_dump(mode="python")
    profile_spec = PERMISSION_PROFILES.get(permission_profile)
    if profile_spec is not None:
        merged_sandbox.update(profile_spec.sandbox_overrides)
    if sandbox_overrides:
        merged_sandbox.update(sandbox_overrides)
    settings.sandbox = SandboxSettings.model_validate(merged_sandbox)

    resolved_autonomy = autonomy or (
        profile_spec.default_autonomy if profile_spec else settings.coordinator.autonomy
    )
    settings.coordinator.autonomy = resolved_autonomy
    if default_budget_usd is not None:
        settings.coordinator.default_budget_usd = max(0.0, float(default_budget_usd))

    env_updates: dict[str, str | None] = {}
    if provider and not skip:
        _canonical, prov_env = _apply_provider_to_settings(
            settings,
            provider=provider,
            api_key=api_key,
            architect_model=architect_model,
            specialist_model=specialist_model,
            fast_model=fast_model,
            ollama_base=ollama_base,
            api_base=api_base,
            api_version=api_version,
            embedding_model=embedding_model,
        )
        env_updates.update(prov_env)

    if github_token and github_token.strip():
        env_updates["GITHUB_TOKEN"] = github_token.strip()

    resolved_profile = (
        infer_permission_profile(settings.sandbox)
        if permission_profile == "custom"
        else permission_profile
    )
    if profile_spec is not None and sandbox_overrides:
        resolved_profile = infer_permission_profile(settings.sandbox)

    settings.setup = SetupSettings(
        completed=True,
        completed_at=datetime.now(UTC).isoformat(),
        completed_via=source,
        permission_profile=resolved_profile,
        acknowledged_risk=acknowledged_risk or skip,
    )

    save_settings_toml(settings)
    if env_updates:
        save_env_vars(env_updates, home_dir=settings.home_dir)

    if mcp_presets:
        mcp_file = settings.home_dir / "mcp.json"
        for preset_name in mcp_presets:
            clean = preset_name.strip()
            if not clean:
                continue
            preset = MCP_PRESETS.get(clean)
            if preset is None:
                supported = ", ".join(MCP_PRESETS)
                raise ValueError(f"Unknown MCP preset '{clean}'. Supported: {supported}")
            save_mcp_json_server(mcp_file, clean, preset.config.model_copy(deep=True))

    return load_settings(settings.home_dir)


def reset_setup_state(home_dir: Path | None = None) -> OrrivenSettings:
    """Clear onboarding completion flag so the next CLI or Web launch re-prompts."""
    settings = load_settings(home_dir)
    settings.ensure_home()
    settings.setup.completed = False
    settings.setup.completed_at = None
    settings.setup.completed_via = None
    settings.setup.acknowledged_risk = False
    save_settings_toml(settings)
    return settings


def get_environment_checks(settings: OrrivenSettings) -> dict[str, Any]:
    """Inspect local runtime readiness shared by CLI doctor/status and Web Setup UI."""
    git_path = shutil.which("git")
    docker_path = shutil.which("docker")
    mcp_sdk = importlib.util.find_spec("mcp") is not None
    configured = detect_configured_providers()
    return {
        "llm_ready": is_llm_ready(settings),
        "configured_providers": configured,
        "git_available": bool(git_path),
        "git_path": git_path,
        "docker_available": bool(docker_path),
        "docker_path": docker_path,
        "mcp_sdk": mcp_sdk,
        "github_auth": bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")),
        "config_exists": settings.config_file_path.is_file(),
        "env_exists": (settings.home_dir / ".env").is_file(),
    }


def detect_workspace_mode(project_root: Path) -> Literal["git", "snapshot"]:
    """Auto-detect Git mode when .git exists, otherwise Staging Snapshot mode."""
    return "git" if (project_root / ".git").exists() else "snapshot"


def init_project_workspace(
    project_root: Path,
    *,
    domain: str = "general",
    workspace_mode: WorkspaceMode = "auto",
) -> ProjectConfig:
    """Create <project_root>/.orriven metadata directories and project.json."""
    resolved_root = project_root.resolve()
    control_dir = resolved_root / ".orriven"
    for sub in ("runs", "worktrees", "staging", "proposals", "artifacts"):
        (control_dir / sub).mkdir(parents=True, exist_ok=True)

    resolved_mode: Literal["git", "snapshot"] = (
        detect_workspace_mode(resolved_root) if workspace_mode == "auto" else workspace_mode
    )
    cfg = ProjectConfig(
        project_name=resolved_root.name,
        domain=domain,
        workspace_mode=resolved_mode,
    )
    (control_dir / "project.json").write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
    return cfg


def load_project_config(project_root: Path) -> ProjectConfig | None:
    """Read <project_root>/.orriven/project.json if initialized."""
    cfg_path = project_root.resolve() / ".orriven" / "project.json"
    if not cfg_path.is_file():
        return None
    return ProjectConfig.model_validate(json.loads(cfg_path.read_text(encoding="utf-8")))

