"""Orriven command-line interface."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import logging
import multiprocessing
import os
import runpy
import shutil
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Annotated, Any

import typer
import uvicorn
from rich.panel import Panel

from orriven import __version__
from orriven.agents.models import AgentBlueprint
from orriven.cli.theme import (
    COBALT,
    EMBER,
    EMBER_BRIGHT,
    EMERALD,
    MUTED,
    TEAL,
    console,
    ensure_utf8_stdio,
    format_badge,
    is_cli_simulation_request,
    make_brand_banner,
    make_cli_simulation_notice,
    make_styled_table,
    web_workbench_url,
)
from orriven.cli.tui import launch_tui
from orriven.core.config import (
    PERMISSION_PROFILES,
    PROVIDER_CATALOG,
    AutonomyMode,
    OrrivenSettings,
    PermissionProfileId,
    SandboxMode,
    WorkspaceMode,
    apply_initial_setup,
    detect_configured_providers,
    infer_permission_profile,
    init_project_workspace,
    is_llm_ready,
    is_onboarding_needed,
    is_provider_configured,
    load_settings,
    reset_setup_state,
    resolve_provider_id,
)
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.models import DomainKind, utc_now
from orriven.core.orchestrator import Orchestrator
from orriven.core.proc import INTERNAL_PY_EVAL_FLAG, INTERNAL_PY_FILE_FLAG
from orriven.db.database import Database
from orriven.llm.models import discover_provider_models
from orriven.llm.router import LLMRouter
from orriven.server.app import create_app
from orriven.tools.mcp_bridge import (
    MCP_PRESETS,
    MCPBridge,
    MCPServerConfig,
    MCPTransport,
    discover_mcp_servers,
    remove_mcp_json_server,
    save_mcp_json_server,
)

logger = logging.getLogger(__name__)

app = typer.Typer(
    name="orriven",
    help="Multi-agent AI orchestration workbench CLI (use 'orriven ui' for Web Workbench & simulations).",
    no_args_is_help=False,
    rich_markup_mode="rich",
)
runs_app = typer.Typer(help="List task runs.", no_args_is_help=True, rich_markup_mode="rich")
agents_app = typer.Typer(help="Manage saved agents.", no_args_is_help=True, rich_markup_mode="rich")
changes_app = typer.Typer(
    help="Review change requests.", no_args_is_help=True, rich_markup_mode="rich"
)
memory_app = typer.Typer(
    help="Inspect saved memory.", no_args_is_help=True, rich_markup_mode="rich"
)
mcp_app = typer.Typer(
    help="Manage MCP integrations (game engines, apps, DBs, tools).",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

app.add_typer(runs_app, name="runs")
app.add_typer(agents_app, name="agents")
app.add_typer(changes_app, name="changes")
app.add_typer(changes_app, name="proposals", hidden=True)
app.add_typer(memory_app, name="memory")
app.add_typer(mcp_app, name="mcp")


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"[{EMBER}]◆ orriven[/{EMBER}] [{TEAL}]{__version__}[/{TEAL}]")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def root(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show version.",
        ),
    ] = False,
    project: Annotated[
        Path | None,
        typer.Option("--project", "-p", help="Workspace folder for interactive TUI."),
    ] = None,
    session: Annotated[
        str | None,
        typer.Option("--session", "-s", help="Open an existing session ID in interactive TUI."),
    ] = None,
    setup_wizard: Annotated[
        bool,
        typer.Option("--setup", help="Open guided setup wizard immediately inside TUI."),
    ] = False,
) -> None:
    """Launch Orriven interactive terminal workbench (or run a subcommand)."""
    if ctx.invoked_subcommand is None:
        launch_tui(project=project, session_id=session, setup=setup_wizard)


@app.command("tui")
def tui_cmd(
    project: Annotated[
        Path | None,
        typer.Option("--project", "-p", help="Workspace folder for interactive TUI."),
    ] = None,
    session: Annotated[
        str | None,
        typer.Option("--session", "-s", help="Open a specific saved session ID."),
    ] = None,
    setup_wizard: Annotated[
        bool,
        typer.Option("--setup", help="Open guided setup wizard immediately inside TUI."),
    ] = False,
) -> None:
    """Launch the interactive Orriven Terminal Workbench UI."""
    launch_tui(project=project, session_id=session, setup=setup_wizard)


@app.command("chat")
def chat_cmd(
    project: Annotated[
        Path | None,
        typer.Option("--project", "-p", help="Workspace folder for chat session."),
    ] = None,
    session: Annotated[
        str | None,
        typer.Option("--session", "-s", help="Resume a saved session ID."),
    ] = None,
) -> None:
    """Alias for launching the interactive Orriven terminal chat & workbench."""
    launch_tui(project=project, session_id=session, setup=False)


@app.command(hidden=True)
def version() -> None:
    """Show version."""
    console.print(f"orriven {__version__}")


@app.command("help")
def help_cmd(
    ctx: typer.Context,
    command: Annotated[
        list[str] | None,
        typer.Argument(help="Optional command path."),
    ] = None,
) -> None:
    """Show command help."""
    target_ctx = ctx.parent
    if target_ctx is None:
        return

    if not command:
        settings = load_settings()
        provs = detect_configured_providers()
        console.print(
            make_brand_banner(
                version=__version__,
                status_line=(
                    f"Home: {settings.home_dir} · Providers: {', '.join(provs) or 'none'} · "
                    f"Run bare 'orriven' for interactive TUI"
                ),
            )
        )
        console.print(target_ctx.get_help())
        return

    cur_cmd = target_ctx.command
    cur_ctx = target_ctx
    for part in command:
        get_command = getattr(cur_cmd, "get_command", None)
        if get_command is None:
            console.print(f"Unknown command: {' '.join(command)}")
            raise typer.Exit(code=1)
        sub = get_command(cur_ctx, part)
        if sub is None:
            console.print(f"Unknown command: {' '.join(command)}")
            raise typer.Exit(code=1)
        cur_ctx = type(target_ctx)(sub, info_name=part, parent=cur_ctx)
        cur_cmd = sub

    console.print(cur_ctx.get_help())


def _resolve_profile_choice(raw: str) -> PermissionProfileId:
    cleaned = raw.strip().lower()
    mapping: dict[str, PermissionProfileId] = {
        "1": "full",
        "full": "full",
        "2": "coding",
        "coding": "coding",
        "guarded": "coding",
        "3": "strict",
        "strict": "strict",
        "docker": "strict",
        "4": "custom",
        "custom": "custom",
    }
    if cleaned not in mapping:
        raise typer.BadParameter(
            f"Unknown permission profile '{raw}'. Choose full, coding, strict, or custom."
        )
    return mapping[cleaned]


def _prompt_permissions_and_autonomy(
    existing: OrrivenSettings,
    *,
    quickstart: bool,
) -> tuple[PermissionProfileId, dict[str, Any] | None, AutonomyMode, float]:
    table = make_styled_table(
        "Permission Profiles",
        ("Profile", "left"),
        ("Sandbox", "left"),
        ("Host / Desktop / Browser / MCP", "left"),
        ("Autonomy", "left"),
    )
    for spec in PERMISSION_PROFILES.values():
        sb = spec.sandbox_overrides
        caps = (
            f"pc={sb['allow_pc_access']} · exec={sb['allow_pc_exec']} · "
            f"gui={sb['allow_pc_desktop']} · browser={sb['browser_enabled']} · "
            f"mcp={sb['allow_mcp']}"
        )
        table.add_row(spec.id, str(sb["mode"]), caps, spec.default_autonomy)
    table.add_row("custom", "choose", "Toggle each permission individually", "choose")
    console.print(table)

    default_prof = (
        existing.setup.permission_profile
        if existing.setup.completed
        else infer_permission_profile(existing.sandbox)
    )
    raw_profile = typer.prompt(
        "Permission profile (full | coding | strict | custom)",
        default=default_prof,
    )
    profile = _resolve_profile_choice(raw_profile)
    sandbox_overrides: dict[str, Any] | None = None
    spec = PERMISSION_PROFILES.get(profile)

    if profile == "custom":
        mode_raw = typer.prompt(
            "Sandbox mode (local | docker)",
            default=existing.sandbox.mode,
        ).strip().lower()
        sb_mode: SandboxMode = "docker" if mode_raw == "docker" else "local"
        if sb_mode == "docker":
            net_off = typer.confirm(
                "Disable outbound network inside Docker containers?",
                default=existing.sandbox.docker_network_disabled,
            )
            allow_mcp = typer.confirm("Allow MCP tool servers?", default=existing.sandbox.allow_mcp)
            sandbox_overrides = {
                "mode": "docker",
                "docker_network_disabled": net_off,
                "allow_pc_access": False,
                "allow_pc_exec": False,
                "allow_pc_desktop": False,
                "browser_enabled": False,
                "browser_headless": True,
                "allow_mcp": allow_mcp,
            }
        else:
            pc_access = typer.confirm(
                "Allow host PC inspect & search (files/processes/ports)?",
                default=existing.sandbox.allow_pc_access,
            )
            pc_exec = typer.confirm(
                "Allow host commands & launching local applications?",
                default=existing.sandbox.allow_pc_exec,
            )
            pc_desktop = typer.confirm(
                "Allow live desktop GUI control (windows, screenshots, input, clipboard)?",
                default=existing.sandbox.allow_pc_desktop,
            )
            br_enabled = typer.confirm(
                "Allow collaborative browser tabs?",
                default=existing.sandbox.browser_enabled,
            )
            br_engine = existing.sandbox.browser_engine
            if br_enabled:
                br_raw = typer.prompt(
                    "Browser engine (auto | chromium | mozilla)",
                    default=existing.sandbox.browser_engine,
                ).strip().lower()
                br_engine = (
                    br_raw if br_raw in ("auto", "chromium", "mozilla") else "auto"
                )
            allow_mcp = typer.confirm(
                "Allow MCP tool & resource servers?",
                default=existing.sandbox.allow_mcp,
            )
            sandbox_overrides = {
                "mode": "local",
                "allow_pc_access": pc_access,
                "allow_pc_exec": pc_exec,
                "allow_pc_desktop": pc_desktop,
                "browser_enabled": br_enabled,
                "browser_engine": br_engine,
                "allow_mcp": allow_mcp,
            }

    default_auto: AutonomyMode = spec.default_autonomy if spec else existing.coordinator.autonomy
    budget = existing.coordinator.default_budget_usd
    if not quickstart or profile == "custom":
        auto_raw = typer.prompt(
            "Default autonomy (auto | guarded | copilot)",
            default=default_auto,
        ).strip().lower()
        chosen_auto: AutonomyMode = (
            auto_raw if auto_raw in ("auto", "guarded", "copilot") else default_auto  # type: ignore[assignment]
        )
        budget = float(
            typer.prompt(
                "Default run budget in USD",
                default=str(existing.coordinator.default_budget_usd),
            )
        )
        return profile, sandbox_overrides, chosen_auto, budget

    return profile, sandbox_overrides, default_auto, budget


def _prompt_provider_and_models(
    existing: OrrivenSettings,
    *,
    quickstart: bool,
) -> dict[str, Any]:
    ready_set = set(detect_configured_providers())
    featured = [
        "gemini",
        "openai",
        "anthropic",
        "nvidia_nim",
        "groq",
        "deepseek",
        "openrouter",
        "xai",
        "mistral",
        "ollama",
        "lm_studio",
        "vllm",
        "openai_compatible",
    ]
    hints = [f"{pid}{'*' if pid in ready_set else ''}" for pid in featured]
    console.print(
        f"[bold]Providers (26 supported; * ready):[/bold] {', '.join(hints)} "
        "([dim]'orriven providers' for full list[/dim])"
    )
    arch_prefix = existing.llm.architect.model.split("/", 1)[0]
    default_prov = resolve_provider_id(arch_prefix) or (
        next(iter(ready_set)) if ready_set else "gemini"
    )
    raw_choice = typer.prompt("LLM Provider", default=default_prov)
    chosen = resolve_provider_id(raw_choice)
    if chosen is None:
        supported = ", ".join(PROVIDER_CATALOG)
        console.print(f"Unknown provider '{raw_choice}'. Supported: {supported}")
        raise typer.Exit(code=1)

    spec = PROVIDER_CATALOG[chosen]
    entered_key: str | None = None
    if spec.requires_api_key:
        env_hint = spec.api_key_env or "env var"
        already = is_provider_configured(spec)
        status_hint = "already set; press Enter to keep" if already else "leave blank to skip"
        entered_key = (
            typer.prompt(
                f"API key ({env_hint}; {status_hint})",
                default="",
                hide_input=True,
            ).strip()
            or None
        )

    entered_base: str | None = None
    if (
        not quickstart
        or spec.category in ("local", "custom", "enterprise")
        or chosen == "nvidia_nim"
    ):
        default_base = (
            existing.llm.architect.api_base
            or (os.environ.get(spec.api_base_env) if spec.api_base_env else None)
            or spec.default_api_base
            or ""
        )
        base_prompt = typer.prompt(
            "API base URL (Enter for default)",
            default=default_base,
        ).strip()
        entered_base = base_prompt or None

    entered_version: str | None = None
    if chosen == "azure":
        entered_version = (
            typer.prompt(
                "Azure API Version",
                default=existing.llm.architect.api_version or "2024-10-21",
            ).strip()
            or None
        )

    arch_model = spec.architect_model
    spec_model = spec.specialist_model
    fast_model = spec.fast_model
    emb_model = existing.llm.embedding_model

    discovered_chat: list[str] = []
    discovered_emb: list[str] = []
    try:
        res = asyncio.run(
            discover_provider_models(
                provider=chosen,
                api_key=entered_key,
                api_base=entered_base,
                llm_settings=existing.llm,
            )
        )
        discovered_chat = [m["id"] for m in res["models"] if m["kind"] == "chat"]
        discovered_emb = [m["id"] for m in res["models"] if m["kind"] == "embedding"]
        live_count = sum(1 for m in res["models"] if m["source"] == "live")
        if live_count:
            console.print(
                f"[green]Discovered {live_count} live model(s) from {spec.label}:[/green] "
                + ", ".join(discovered_chat[:6])
            )
    except Exception as exc:
        logger.debug("Live model discovery skipped during CLI setup: %s", exc)

    if not quickstart:
        arch_model = typer.prompt(
            "Architect model",
            default=discovered_chat[0] if discovered_chat else spec.architect_model,
        )
        spec_model = typer.prompt("Specialist model", default=spec.specialist_model)
        fast_model = typer.prompt("Fast worker model", default=spec.fast_model)
        emb_default = discovered_emb[0] if discovered_emb else existing.llm.embedding_model
        emb_model = typer.prompt("Embedding model", default=emb_default)

    return {
        "provider": chosen,
        "api_key": entered_key,
        "api_base": entered_base,
        "api_version": entered_version,
        "architect_model": arch_model,
        "specialist_model": spec_model,
        "fast_model": fast_model,
        "embedding_model": emb_model,
    }


def _run_interactive_onboarding(*, force_reset: bool = False) -> None:
    existing = load_settings()
    console.print(
        make_brand_banner(
            version=__version__,
            subtitle="Initial Setup & Security Onboarding",
            status_line=(
                f"Shared config: {existing.home_dir} (Web Workbench & CLI use this same config)"
            ),
        )
    )

    if force_reset:
        existing = reset_setup_state(existing.home_dir)
    elif not is_onboarding_needed(existing):
        via = existing.setup.completed_via or "existing config"
        console.print(
            f"Existing setup detected (configured via [bold]{via}[/bold], "
            f"profile=[bold]{existing.setup.permission_profile}[/bold], "
            f"architect=[cyan]{existing.llm.architect.model}[/cyan])."
        )
        action = typer.prompt(
            "Action (keep | update | reset)",
            default="update",
        ).strip().lower()
        if action == "keep":
            console.print("Keeping existing setup (shared cleanly with Web UI).")
            return
        if action == "reset":
            existing = reset_setup_state(existing.home_dir)

    console.print(
        Panel(
            "Orriven coordinates autonomous AI agents that can read/edit project files,\n"
            "run commands inside your sandbox, collaborate in your browser, capture/control\n"
            "your desktop GUI when permitted, and connect to configured MCP servers.\n"
            "Choose a permission profile below that fits your workflow.",
            title="Capabilities & Security",
            border_style="yellow",
        )
    )
    if not typer.confirm("Acknowledge capabilities and continue setup?", default=True):
        console.print("Setup cancelled.")
        raise typer.Exit(code=0)

    flow = typer.prompt("Setup mode (quickstart | custom)", default="quickstart").strip().lower()
    quickstart = flow != "custom"

    profile, sandbox_overrides, autonomy, budget = _prompt_permissions_and_autonomy(
        existing, quickstart=quickstart
    )
    prov_cfg = _prompt_provider_and_models(existing, quickstart=quickstart)

    mcp_list: list[str] = []
    github_token: str | None = None
    want_extra = (
        True
        if not quickstart
        else typer.confirm(
            "Configure optional starter MCP integrations or GitHub token?",
            default=False,
        )
    )
    if want_extra:
        sample_presets = ", ".join(list(MCP_PRESETS)[:8])
        raw_mcp = typer.prompt(
            f"MCP presets to install ({sample_presets}; comma-separated, blank to skip)",
            default="",
        ).strip()
        if raw_mcp:
            mcp_list = [p.strip() for p in raw_mcp.split(",") if p.strip()]
        if not os.environ.get("GITHUB_TOKEN"):
            gh = typer.prompt(
                "Optional GitHub Personal Access Token for private repos (blank to skip)",
                default="",
                hide_input=True,
            ).strip()
            github_token = gh or None

    saved = apply_initial_setup(
        source="cli",
        home_dir=existing.home_dir,
        acknowledged_risk=True,
        permission_profile=profile,
        sandbox_overrides=sandbox_overrides,
        autonomy=autonomy,
        default_budget_usd=budget,
        provider=prov_cfg["provider"],
        api_key=prov_cfg["api_key"],
        api_base=prov_cfg["api_base"],
        api_version=prov_cfg["api_version"],
        architect_model=prov_cfg["architect_model"],
        specialist_model=prov_cfg["specialist_model"],
        fast_model=prov_cfg["fast_model"],
        embedding_model=prov_cfg["embedding_model"],
        github_token=github_token,
        mcp_presets=mcp_list or None,
    )
    console.print(
        f"\n[green]Saved unified setup[/green] ({saved.setup.permission_profile} profile, "
        f"{saved.llm.architect.model}) to {saved.config_file_path}."
    )
    _render_status()
    console.print(
        "[dim]Web Workbench ('orriven ui --open') reads this same config automatically.[/dim]"
    )
    if typer.confirm("Launch Web Workbench now?", default=False):
        _launch_ui(saved.server.host, saved.server.port, Path("."), open_browser=True)


def _execute_setup_command(
    *,
    provider: str | None,
    api_key: str | None,
    architect_model: str | None,
    specialist_model: str | None,
    fast_model: str | None,
    api_base: str | None,
    api_version: str | None,
    embedding_model: str | None,
    ollama_base: str,
    profile: str | None,
    sandbox: SandboxMode | None,
    autonomy: AutonomyMode | None,
    budget: float | None,
    browser_engine: str | None,
    mcp: list[str] | None,
    github_token: str | None,
    skip: bool,
    reset: bool,
    interactive: bool,
) -> None:
    has_flags = (
        any(
            v is not None
            for v in (
                provider,
                api_key,
                architect_model,
                specialist_model,
                fast_model,
                api_base,
                api_version,
                embedding_model,
                profile,
                sandbox,
                autonomy,
                budget,
                browser_engine,
                mcp,
                github_token,
            )
        )
        or skip
    )

    if interactive or not has_flags:
        _run_interactive_onboarding(force_reset=reset)
        return

    existing = reset_setup_state() if reset else load_settings()
    chosen_provider: str | None = None
    spec_label = "Configuration"
    if provider is not None:
        chosen_provider = resolve_provider_id(provider)
        if chosen_provider is None:
            supported = ", ".join(PROVIDER_CATALOG)
            console.print(f"Unknown provider '{provider}'. Supported: {supported}")
            raise typer.Exit(code=1)
        spec = PROVIDER_CATALOG[chosen_provider]
        spec_label = spec.label
        if spec.requires_api_key and api_key is None:
            env_hint = spec.api_key_env or "env var"
            entered = typer.prompt(
                f"API key ({env_hint}; leave blank to use env var)",
                default="",
                hide_input=True,
            )
            api_key = entered or None

    resolved_profile: PermissionProfileId = (
        _resolve_profile_choice(profile)
        if profile is not None
        else infer_permission_profile(existing.sandbox)
    )
    sb_overrides: dict[str, Any] = {}
    if sandbox is not None:
        sb_overrides["mode"] = sandbox
        if sandbox == "docker":
            sb_overrides.update(
                {
                    "allow_pc_access": False,
                    "allow_pc_exec": False,
                    "allow_pc_desktop": False,
                    "browser_enabled": False,
                }
            )
    if browser_engine is not None and browser_engine in ("auto", "chromium", "mozilla"):
        sb_overrides["browser_engine"] = browser_engine

    saved = apply_initial_setup(
        source="cli",
        home_dir=existing.home_dir,
        acknowledged_risk=True,
        permission_profile=resolved_profile,
        sandbox_overrides=sb_overrides or None,
        autonomy=autonomy or (
            PERMISSION_PROFILES[resolved_profile].default_autonomy
            if profile is not None and resolved_profile in PERMISSION_PROFILES
            else existing.coordinator.autonomy
        ),
        default_budget_usd=budget,
        provider=chosen_provider,
        api_key=api_key,
        api_base=api_base,
        api_version=api_version,
        ollama_base=ollama_base,
        architect_model=architect_model,
        specialist_model=specialist_model,
        fast_model=fast_model,
        embedding_model=embedding_model,
        github_token=github_token,
        mcp_presets=mcp,
        skip=skip,
    )
    if chosen_provider:
        console.print(
            f"Saved {spec_label} ({chosen_provider}) setup ({saved.setup.permission_profile} "
            f"profile) to {saved.config_file_path} (synced with Web UI)"
        )
    else:
        console.print(
            f"Saved Orriven setup ({saved.setup.permission_profile} profile) to "
            f"{saved.config_file_path} (synced with Web UI)"
        )


@app.command()
def setup(
    provider: Annotated[
        str | None,
        typer.Option("--provider", "-p", help="LLM provider ID or alias (e.g. nvidia_nim)."),
    ] = None,
    api_key: Annotated[
        str | None,
        typer.Option("--api-key", "-k", help="Provider API key."),
    ] = None,
    architect_model: Annotated[
        str | None,
        typer.Option("--architect-model", help="Override architect model."),
    ] = None,
    specialist_model: Annotated[
        str | None,
        typer.Option("--specialist-model", help="Override specialist model."),
    ] = None,
    fast_model: Annotated[
        str | None,
        typer.Option("--fast-model", help="Override fast worker model."),
    ] = None,
    api_base: Annotated[
        str | None,
        typer.Option("--api-base", help="Custom API base URL (NIM, vLLM, LM Studio, Azure, etc.)."),
    ] = None,
    api_version: Annotated[
        str | None,
        typer.Option("--api-version", help="Optional API version (e.g. Azure OpenAI)."),
    ] = None,
    embedding_model: Annotated[
        str | None,
        typer.Option("--embedding-model", help="Optional override for memory embedding model."),
    ] = None,
    ollama_base: Annotated[
        str,
        typer.Option("--ollama-base", help="Local Ollama URL."),
    ] = "http://127.0.0.1:11434",
    profile: Annotated[
        str | None,
        typer.Option("--profile", help="Permission profile: full, coding, or strict."),
    ] = None,
    sandbox: Annotated[
        SandboxMode | None,
        typer.Option("--sandbox", "-s", help="Execution sandbox: local or docker."),
    ] = None,
    autonomy: Annotated[
        AutonomyMode | None,
        typer.Option("--autonomy", "-a", help="Default autonomy: auto, guarded, or copilot."),
    ] = None,
    budget: Annotated[
        float | None,
        typer.Option("--budget", "-b", help="Default run budget in USD."),
    ] = None,
    browser_engine: Annotated[
        str | None,
        typer.Option("--browser-engine", help="Browser preference: auto, chromium, or mozilla."),
    ] = None,
    mcp: Annotated[
        list[str] | None,
        typer.Option("--mcp", help="Starter MCP preset ID to install (repeatable)."),
    ] = None,
    github_token: Annotated[
        str | None,
        typer.Option("--github-token", help="Optional GitHub token for private repos."),
    ] = None,
    skip: Annotated[
        bool,
        typer.Option("--skip", help="Complete onboarding using permission defaults only."),
    ] = False,
    reset: Annotated[
        bool,
        typer.Option("--reset", help="Clear existing onboarding completion flag before setup."),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option("--interactive", "-i", help="Run full guided interactive setup wizard."),
    ] = False,
) -> None:
    """Guided onboarding & setup (permissions, providers, models, MCP) shared with Web UI."""
    _execute_setup_command(
        provider=provider,
        api_key=api_key,
        architect_model=architect_model,
        specialist_model=specialist_model,
        fast_model=fast_model,
        api_base=api_base,
        api_version=api_version,
        embedding_model=embedding_model,
        ollama_base=ollama_base,
        profile=profile,
        sandbox=sandbox,
        autonomy=autonomy,
        budget=budget,
        browser_engine=browser_engine,
        mcp=mcp,
        github_token=github_token,
        skip=skip,
        reset=reset,
        interactive=interactive,
    )


@app.command()
def onboard(
    interactive: Annotated[
        bool,
        typer.Option("--interactive/--quick", "-i", help="Run full interactive setup wizard."),
    ] = True,
    reset: Annotated[
        bool,
        typer.Option("--reset", help="Reset onboarding completion state before running."),
    ] = False,
) -> None:
    """Alias for 'orriven setup' — OpenClaw-style unified initial onboarding."""
    _execute_setup_command(
        provider=None,
        api_key=None,
        architect_model=None,
        specialist_model=None,
        fast_model=None,
        api_base=None,
        api_version=None,
        embedding_model=None,
        ollama_base="http://127.0.0.1:11434",
        profile=None,
        sandbox=None,
        autonomy=None,
        budget=None,
        browser_engine=None,
        mcp=None,
        github_token=None,
        skip=False,
        reset=reset,
        interactive=interactive,
    )


@app.command()
def init(
    path: Annotated[Path, typer.Argument(help="Project folder.")] = Path("."),
    domain: Annotated[DomainKind, typer.Option("--domain", "-d", help="Task domain.")] = "general",
    mode: Annotated[WorkspaceMode, typer.Option("--mode", "-m", help="Workspace mode.")] = "auto",
) -> None:
    """Initialize a project folder."""
    cfg = init_project_workspace(path, domain=domain, workspace_mode=mode)
    console.print(f"Initialized '{cfg.project_name}' ({cfg.workspace_mode}).")


@app.command()
def run(
    goal: Annotated[str, typer.Argument(help="Task goal.")],
    project: Annotated[Path, typer.Option("--project", "-p", help="Project folder.")] = Path("."),
    domain: Annotated[DomainKind, typer.Option("--domain", "-d", help="Task domain.")] = "general",
    autonomy: Annotated[
        AutonomyMode | None, typer.Option("--autonomy", "-a", help="Approval mode.")
    ] = None,
    sandbox: Annotated[
        SandboxMode | None, typer.Option("--sandbox", "-s", help="Sandbox: local or docker.")
    ] = None,
    budget: Annotated[
        float | None, typer.Option("--budget", "-b", help="Max budget in USD.")
    ] = None,
    ui: Annotated[bool, typer.Option("--ui", help="Open web workbench.")] = False,
) -> None:
    """Run a task."""
    settings = load_settings()
    settings.ensure_home()
    if is_cli_simulation_request(goal):
        console.print(make_cli_simulation_notice(settings.server.host, settings.server.port))
        raise typer.Exit(code=2)
    if sandbox is not None:
        settings.sandbox.mode = sandbox

    if not is_llm_ready(settings):
        console.print(
            "No LLM provider configured. Run 'orriven setup' (or 'orriven providers' to list)."
        )
        raise typer.Exit(code=1)

    if ui:
        fastapi_app = create_app(settings, default_project_root=project)
        thread = threading.Thread(
            target=uvicorn.run,
            args=(fastapi_app,),
            kwargs={
                "host": settings.server.host,
                "port": settings.server.port,
                "log_level": "warning",
            },
            daemon=True,
        )
        thread.start()
        console.print(f"Workbench: http://{settings.server.host}:{settings.server.port}")

    async def _execute() -> int:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        bus = EventBus()

        async def _print_evt(evt: OrrivenEvent) -> None:
            with contextlib.suppress(Exception):
                await db.insert_event(evt)
            ts = evt.timestamp.strftime("%H:%M:%S")
            badge_col = (
                EMERALD
                if evt.event_type in ("run_completed", "agent_spawned")
                else EMBER_BRIGHT
                if evt.event_type == "proposal_created"
                else TEAL
            )
            console.print(
                f"[{MUTED}]{ts}[/{MUTED}] [{badge_col}]◆ {evt.source_id}[/{badge_col}] "
                f"{evt.summary}"
            )

        bus.subscribe_global(_print_evt)
        llm = LLMRouter(settings.llm)
        orch = Orchestrator(settings=settings, db=db, llm=llm, event_bus=bus)
        try:
            res = await orch.execute_run(
                goal=goal,
                project_root=project,
                domain=domain,
                autonomy=autonomy,
                budget_usd=budget,
            )
            console.print(
                f"\nDone ({res.status}): {res.total_tokens} tokens · ${res.spent_usd:.4f}"
            )
            return 0 if res.status == "completed" else 1
        finally:
            await db.close()

    exit_code = asyncio.run(_execute())
    raise typer.Exit(code=exit_code)


def _render_status() -> None:
    settings = load_settings()
    settings.ensure_home()

    async def _init_db() -> tuple[int, bool]:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        ver = await db.current_schema_version()
        vec = db.vec_enabled
        await db.close()
        return ver, vec

    schema_ver, vec_enabled = asyncio.run(_init_db())
    providers = detect_configured_providers()
    git_path = shutil.which("git")
    docker_path = shutil.which("docker")
    mcp_ready = importlib.util.find_spec("mcp") is not None
    mcp_servers = discover_mcp_servers(
        home_dir=settings.home_dir,
        project_root=Path.cwd(),
        config_servers=settings.mcp_servers,
    )

    table = make_styled_table(
        "Orriven Status",
        ("Item", "left"),
        ("Status", "left"),
        ("Detail", "left"),
    )
    onboarding_done = not is_onboarding_needed(settings)
    setup_via = settings.setup.completed_via or ("config" if onboarding_done else "pending")
    table.add_row(
        "[bold]Onboarding[/bold]",
        format_badge("Complete", ok=True) if onboarding_done else format_badge("Pending"),
        f"via {setup_via} · profile={settings.setup.permission_profile}"
        if onboarding_done
        else "Run 'orriven' (F2), 'orriven setup', or 'orriven ui --open'",
    )
    table.add_row(
        f"[{COBALT}]Permissions[/{COBALT}]",
        format_badge(settings.sandbox.mode, ok=True),
        f"pc={settings.sandbox.allow_pc_access} exec={settings.sandbox.allow_pc_exec} "
        f"gui={settings.sandbox.allow_pc_desktop} browser={settings.sandbox.browser_enabled} "
        f"mcp={settings.sandbox.allow_mcp} · autonomy={settings.coordinator.autonomy} "
        f"budget=${settings.coordinator.default_budget_usd:.2f}",
    )
    table.add_row(
        f"[{COBALT}]Providers[/{COBALT}]",
        format_badge("Ready", ok=True) if providers else format_badge("Not set", ok=False),
        ", ".join(providers) if providers else "Run 'orriven setup' ('orriven providers')",
    )
    table.add_row(
        f"[{MUTED}]Database[/{MUTED}]",
        format_badge("Ready", ok=True),
        f"{settings.resolved_db_path} (v{schema_ver})",
    )
    table.add_row(
        f"[{MUTED}]Vector Search[/{MUTED}]",
        format_badge("sqlite-vec", ok=True) if vec_enabled else format_badge("Fallback"),
        "sqlite-vec" if vec_enabled else "Python cosine fallback",
    )
    table.add_row(
        f"[{MUTED}]MCP SDK[/{MUTED}]",
        format_badge("Ready", ok=True) if mcp_ready else format_badge("Optional"),
        f"Installed ({len(mcp_servers)} server(s); 'orriven mcp presets')"
        if mcp_ready
        else "Not installed",
    )
    table.add_row(
        f"[{MUTED}]Git[/{MUTED}]",
        format_badge("Ready", ok=True) if git_path else format_badge("Missing", ok=False),
        git_path or "Not found",
    )
    table.add_row(
        f"[{MUTED}]Docker[/{MUTED}]",
        format_badge("Ready", ok=True) if docker_path else format_badge("Optional"),
        docker_path or "Local mode",
    )
    table.add_row(f"[{TEAL}]Architect[/{TEAL}]", "Configured", settings.llm.architect.model)
    table.add_row(f"[{TEAL}]Specialist[/{TEAL}]", "Configured", settings.llm.specialist.model)
    table.add_row(f"[{TEAL}]Fast worker[/{TEAL}]", "Configured", settings.llm.fast_worker.model)
    console.print(
        make_brand_banner(
            version=__version__,
            status_line=(
                f"Home: {settings.home_dir} · Launch interactive TUI with bare 'orriven'"
            ),
        )
    )
    console.print(table)


@app.command()
def status() -> None:
    """Check environment and setup."""
    _render_status()


@app.command(hidden=True)
def doctor() -> None:
    """Check environment and setup."""
    _render_status()


@app.command("providers")
def list_providers() -> None:
    """List supported LLM providers and active readiness."""
    load_settings()
    table = make_styled_table(
        "Supported LLM Providers",
        ("Provider (Aliases)", "left"),
        ("Type", "left"),
        ("Env Key / Base", "left"),
        ("Status", "left"),
        ("Default Architect Model", "left"),
    )
    for spec in PROVIDER_CATALOG.values():
        names = spec.id + (f" ({', '.join(spec.aliases)})" if spec.aliases else "")
        env_info = spec.api_key_env or spec.api_base_env or "-"
        if spec.default_api_base and spec.api_key_env:
            env_info = f"{spec.api_key_env} | {spec.default_api_base}"
        elif spec.default_api_base:
            env_info = spec.default_api_base
        ready = format_badge("Ready", ok=True) if is_provider_configured(spec) else "Not set"
        table.add_row(names, spec.category, env_info, ready, spec.architect_model)
    console.print(table)


def _launch_ui(
    host: str,
    port: int,
    project: Path,
    open_browser: bool,
    *,
    tab: str | None = None,
) -> None:
    settings = load_settings()
    fastapi_app = create_app(settings, default_project_root=project)
    url = web_workbench_url(host, port, tab=tab)
    console.print(f"Orriven workbench: [link={url}]{url}[/link]")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    uvicorn.run(fastapi_app, host=host, port=port, log_level="info")


@app.command()
def ui(
    host: Annotated[str, typer.Option("--host", help="Bind host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Bind port.")] = 7420,
    project: Annotated[Path, typer.Option("--project", "-p", help="Project folder.")] = Path("."),
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open browser automatically.")
    ] = False,
) -> None:
    """Open web workbench."""
    _launch_ui(host, port, project, open_browser)


def _handle_cli_simulation_disabled(
    *,
    open_workbench: bool = False,
    project: Path = Path("."),
) -> None:
    settings = load_settings()
    console.print(make_cli_simulation_notice(settings.server.host, settings.server.port))
    if open_workbench:
        _launch_ui(
            settings.server.host,
            settings.server.port,
            project,
            True,
            tab="simulation",
        )
        return
    raise typer.Exit(code=2)


@app.command("sim")
def sim_disabled_cmd(
    args: Annotated[
        list[str] | None,
        typer.Argument(help="Simulations are disabled on CLI; use the Web Workbench."),
    ] = None,
    open_workbench: Annotated[
        bool,
        typer.Option("--open", help="Launch and open the Web Workbench Simulation Lab."),
    ] = False,
    project: Annotated[Path, typer.Option("--project", "-p", help="Project folder.")] = Path("."),
) -> None:
    """Simulations are disabled on CLI — use the Web Workbench instead."""
    del args
    _handle_cli_simulation_disabled(open_workbench=open_workbench, project=project)


@app.command("simulation", hidden=True)
def simulation_disabled_alias(
    args: Annotated[list[str] | None, typer.Argument()] = None,
    open_workbench: Annotated[bool, typer.Option("--open")] = False,
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
) -> None:
    """Simulations are disabled on CLI — use the Web Workbench instead."""
    del args
    _handle_cli_simulation_disabled(open_workbench=open_workbench, project=project)


@app.command("simulations", hidden=True)
def simulations_disabled_alias(
    args: Annotated[list[str] | None, typer.Argument()] = None,
    open_workbench: Annotated[bool, typer.Option("--open")] = False,
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
) -> None:
    """Simulations are disabled on CLI — use the Web Workbench instead."""
    del args
    _handle_cli_simulation_disabled(open_workbench=open_workbench, project=project)


@app.command(hidden=True)
def dashboard(
    host: Annotated[str, typer.Option("--host", help="Bind host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Bind port.")] = 7420,
    project: Annotated[Path, typer.Option("--project", "-p", help="Project folder.")] = Path("."),
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open browser automatically.")
    ] = False,
) -> None:
    """Open web workbench."""
    _launch_ui(host, port, project, open_browser)


@runs_app.command("list")
def list_runs(limit: int = 20) -> None:
    """List recent runs."""
    settings = load_settings()

    async def _fetch() -> list[tuple[str, str, str, str]]:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        items = await db.list_task_runs(limit=limit)
        await db.close()
        return [(r.task_run_id, r.status, r.domain, r.goal[:60]) for r in items]

    rows = asyncio.run(_fetch())
    if not rows:
        console.print("No task runs yet.")
        return

    table = make_styled_table(
        "Runs",
        ("ID", "left"),
        ("Status", "left"),
        ("Domain", "left"),
        ("Goal", "left"),
    )
    for row in rows:
        table.add_row(*row)
    console.print(table)


@agents_app.command("list")
def list_agents(include_retired: bool = False) -> None:
    """List saved agents."""
    settings = load_settings()

    async def _fetch() -> list[tuple[str, str, str, str, str, str]]:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        items = await db.list_blueprints(include_destructed=include_retired)
        await db.close()
        return [
            (
                bp.blueprint_id,
                bp.chosen_name,
                bp.category,
                bp.lifecycle_state,
                f"{bp.bayesian_rating:.2f}",
                str(bp.runs_count),
            )
            for bp in items
        ]

    rows = asyncio.run(_fetch())
    if not rows:
        console.print("No saved agents yet.")
        return

    table = make_styled_table(
        "Agents",
        ("ID", "left"),
        ("Name", "left"),
        ("Category", "left"),
        ("State", "left"),
        ("Score", "right"),
        ("Runs", "right"),
    )
    for row in rows:
        table.add_row(*row)
    console.print(table)


@agents_app.command("inspect")
def inspect_agent(blueprint_id: str) -> None:
    """Inspect one agent."""
    settings = load_settings()

    async def _fetch() -> AgentBlueprint | None:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        bp = await db.get_blueprint(blueprint_id)
        await db.close()
        return bp

    bp = asyncio.run(_fetch())
    if bp is None:
        console.print(f"Agent not found: {blueprint_id}")
        raise typer.Exit(code=1)
    console.print_json(bp.model_dump_json(indent=2))


@agents_app.command("pin")
def pin_agent(blueprint_id: str) -> None:
    """Protect an agent from retirement."""
    settings = load_settings()

    async def _toggle() -> AgentBlueprint | None:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        bp = await db.get_blueprint(blueprint_id)
        if bp is not None:
            bp.pinned = not bp.pinned
            bp.updated_at = utc_now()
            await db.upsert_blueprint(bp)
        await db.close()
        return bp

    bp = asyncio.run(_toggle())
    if bp is None:
        console.print(f"Agent not found: {blueprint_id}")
        raise typer.Exit(code=1)
    console.print(f"{bp.chosen_name} pinned={bp.pinned}")


def _purge_retired() -> None:
    settings = load_settings()

    async def _purge() -> int:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        count = await db.purge_destructed_blueprints()
        await db.close()
        return count

    removed = asyncio.run(_purge())
    console.print(f"Removed {removed} retired agent(s).")


@agents_app.command("purge")
def purge_agents() -> None:
    """Remove retired agents."""
    _purge_retired()


@agents_app.command("purge-destructed", hidden=True)
def purge_destructed() -> None:
    """Remove retired agents."""
    _purge_retired()


@agents_app.command("export")
def export_agents(output: Path) -> None:
    """Export agents to JSON."""
    settings = load_settings()

    async def _export() -> list[dict[str, object]]:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        items = await db.list_blueprints(include_destructed=False)
        await db.close()
        return [bp.model_dump(mode="json") for bp in items]

    data = asyncio.run(_export())
    output.write_text(json.dumps(data, indent=2), encoding="utf-8")
    console.print(f"Exported {len(data)} agent(s) to {output}.")


@agents_app.command("import")
def import_agents(source: Path) -> None:
    """Import agents from JSON."""
    raw = json.loads(source.read_text(encoding="utf-8"))
    settings = load_settings()

    async def _import() -> int:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        count = 0
        for item in raw:
            bp = AgentBlueprint.model_validate(item)
            await db.upsert_blueprint(bp)
            count += 1
        await db.close()
        return count

    imported = asyncio.run(_import())
    console.print(f"Imported {imported} agent(s) from {source}.")


@changes_app.command("list")
def list_changes(run_id: str | None = None) -> None:
    """List change requests."""
    settings = load_settings()

    async def _fetch() -> list[tuple[str, str, str, str]]:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        items = await db.list_proposals(task_run_id=run_id)
        await db.close()
        return [(p.proposal_id, p.status, p.author_agent_id, p.summary[:55]) for p in items]

    rows = asyncio.run(_fetch())
    if not rows:
        console.print("No change requests yet.")
        return

    table = make_styled_table(
        "Changes",
        ("ID", "left"),
        ("Status", "left"),
        ("Author", "left"),
        ("Summary", "left"),
    )
    for row in rows:
        table.add_row(*row)
    console.print(table)


@changes_app.command("diff")
def diff_change(proposal_id: str) -> None:
    """Show patch diff."""
    settings = load_settings()

    async def _fetch() -> str | None:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        prop = await db.get_proposal(proposal_id)
        await db.close()
        return prop.patch_text if prop else None

    patch = asyncio.run(_fetch())
    if patch is None:
        console.print(f"Change not found: {proposal_id}")
        raise typer.Exit(code=1)
    console.print(patch or "(empty diff)")


@changes_app.command("approve")
def approve_change(proposal_id: str) -> None:
    """Approve a change request."""
    settings = load_settings()

    async def _approve() -> bool:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        prop = await db.get_proposal(proposal_id)
        if prop is None:
            await db.close()
            return False
        prop.status = "approved"
        await db.upsert_proposal(prop)
        await db.close()
        return True

    if not asyncio.run(_approve()):
        console.print(f"Change not found: {proposal_id}")
        raise typer.Exit(code=1)
    console.print(f"Approved {proposal_id}.")


@changes_app.command("reject")
def reject_change(proposal_id: str, reason: str = "Rejected via CLI") -> None:
    """Reject a change request."""
    settings = load_settings()

    async def _reject() -> bool:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        prop = await db.get_proposal(proposal_id)
        if prop is None:
            await db.close()
            return False
        prop.status = "rejected"
        prop.reviewer_notes = reason
        await db.upsert_proposal(prop)
        await db.close()
        return True

    if not asyncio.run(_reject()):
        console.print(f"Change not found: {proposal_id}")
        raise typer.Exit(code=1)
    console.print(f"Rejected {proposal_id}.")


@memory_app.command("list")
def list_memory() -> None:
    """List saved workflows."""
    settings = load_settings()

    async def _fetch() -> tuple[list[tuple[str, str, str, str]], int]:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        recipes = await db.list_recipes(limit=25)
        episodes = await db.list_episodes(limit=25)
        await db.close()
        return (
            [(r.domain, r.category, r.title[:50], f"{r.confidence:.2f}") for r in recipes],
            len(episodes),
        )

    rows, ep_count = asyncio.run(_fetch())
    console.print(f"Episodes: {ep_count}")
    if not rows:
        console.print("No saved workflows yet.")
        return

    table = make_styled_table(
        "Workflows",
        ("Domain", "left"),
        ("Category", "left"),
        ("Title", "left"),
        ("Confidence", "right"),
    )
    for row in rows:
        table.add_row(*row)
    console.print(table)


def _show_issues() -> None:
    settings = load_settings()

    async def _fetch() -> list[tuple[str, str, str, str]]:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        items = await db.list_antipatterns(limit=30)
        await db.close()
        return [(a.domain, a.category, a.title[:50], str(a.occurrences)) for a in items]

    rows = asyncio.run(_fetch())
    if not rows:
        console.print("No known issues recorded yet.")
        return
    table = make_styled_table(
        "Known Issues",
        ("Domain", "left"),
        ("Category", "left"),
        ("Summary", "left"),
        ("Hits", "right"),
    )
    for row in rows:
        table.add_row(*row)
    console.print(table)


@memory_app.command("issues")
def list_issues() -> None:
    """List known issues."""
    _show_issues()


@memory_app.command("antipatterns", hidden=True)
def list_antipatterns() -> None:
    """List known issues."""
    _show_issues()


@memory_app.command("prune")
def prune_memory(min_confidence: float = 0.35) -> None:
    """Remove weak workflows."""
    settings = load_settings()

    async def _prune() -> int:
        db = Database(settings.resolved_db_path)
        await db.initialize()
        count = await db.prune_weak_recipes(min_confidence=min_confidence)
        await db.close()
        return count

    removed = asyncio.run(_prune())
    console.print(f"Pruned {removed} stale workflow(s).")


def _parse_kv_pairs(pairs: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in pairs or []:
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip()] = v
    return out


@mcp_app.command("presets")
def mcp_presets(category: str | None = None) -> None:
    """List built-in MCP server templates across engines, apps, DBs, and tools."""
    table = make_styled_table(
        "MCP Server Presets",
        ("Preset", "left"),
        ("Field", "left"),
        ("Transport", "left"),
        ("Notes", "left"),
    )
    for p in MCP_PRESETS.values():
        if category and p.category != category:
            continue
        table.add_row(p.id, p.category, p.config.effective_transport(), p.config.notes)
    console.print(table)


@mcp_app.command("list")
def mcp_list(project: Path = Path(".")) -> None:
    """List discovered MCP servers across ~/.orriven/mcp.json, config.toml, and project."""
    settings = load_settings()
    servers = discover_mcp_servers(
        home_dir=settings.home_dir,
        project_root=project,
        config_servers=settings.mcp_servers,
    )
    if not servers:
        console.print("No MCP servers configured. Run 'orriven mcp presets' or 'orriven mcp add'.")
        return
    table = make_styled_table(
        "Configured MCP Servers",
        ("Name", "left"),
        ("Transport", "left"),
        ("Endpoint / Command", "left"),
        ("State", "left"),
    )
    for name, cfg in servers.items():
        tr = cfg.effective_transport()
        target = cfg.url or f"{cfg.command or ''} {' '.join(cfg.args)}".strip()
        state = "disabled" if cfg.disabled else "enabled"
        table.add_row(name, tr, target[:75], state)
    console.print(table)


@mcp_app.command("add")
def mcp_add(
    name: Annotated[str, typer.Argument(help="Preset ID or custom server name.")],
    command: Annotated[
        str | None, typer.Option("--command", "-c", help="Stdio executable.")
    ] = None,
    arg: Annotated[list[str] | None, typer.Option("--arg", "-a", help="Repeatable arg.")] = None,
    url: Annotated[str | None, typer.Option("--url", "-u", help="HTTP/SSE server URL.")] = None,
    transport: Annotated[
        MCPTransport, typer.Option("--transport", "-t", help="auto|stdio|streamable_http|sse")
    ] = "auto",
    env: Annotated[
        list[str] | None, typer.Option("--env", "-e", help="KEY=VALUE env override.")
    ] = None,
    header: Annotated[
        list[str] | None, typer.Option("--header", "-H", help="KEY=VALUE HTTP header.")
    ] = None,
    cwd: Annotated[str | None, typer.Option("--cwd", help="Working dir for stdio.")] = None,
    project_scope: Annotated[
        bool, typer.Option("--project", help="Save in ./.orriven/mcp.json instead of home.")
    ] = False,
) -> None:
    """Add or update an MCP server (from a built-in preset or custom command/URL)."""
    settings = load_settings()
    preset = MCP_PRESETS.get(name)
    env_map = _parse_kv_pairs(env)
    hdr_map = _parse_kv_pairs(header)

    if preset is not None and command is None and url is None:
        base = preset.config.model_copy(deep=True)
        if arg:
            base.args = arg
        if env_map:
            base.env.update(env_map)
        if hdr_map:
            base.headers.update(hdr_map)
        if cwd:
            base.cwd = cwd
        if transport != "auto":
            base.transport = transport
        cfg = base
    else:
        if command is None and url is None:
            console.print(f"Specify --command or --url for custom server '{name}'.")
            raise typer.Exit(code=1)
        cfg = MCPServerConfig(
            transport=transport,
            command=command,
            args=arg or [],
            url=url,
            env=env_map,
            headers=hdr_map,
            cwd=cwd,
        )

    dest = (
        Path.cwd() / ".orriven" / "mcp.json"
        if project_scope
        else settings.home_dir / "mcp.json"
    )
    saved = save_mcp_json_server(dest, name, cfg)
    console.print(f"Saved MCP server '{name}' ({cfg.effective_transport()}) to {saved}")


@mcp_app.command("remove")
def mcp_remove(
    name: str,
    project_scope: Annotated[
        bool, typer.Option("--project", help="Remove from ./.orriven/mcp.json instead of home.")
    ] = False,
) -> None:
    """Remove an MCP server from Orriven config."""
    settings = load_settings()
    target = (
        Path.cwd() / ".orriven" / "mcp.json"
        if project_scope
        else settings.home_dir / "mcp.json"
    )
    if not remove_mcp_json_server(target, name):
        console.print(f"MCP server '{name}' not found in {target}.")
        raise typer.Exit(code=1)
    console.print(f"Removed MCP server '{name}' from {target}.")


@mcp_app.command("test")
def mcp_test(
    name: Annotated[str | None, typer.Argument(help="Optional single server name.")] = None,
    project: Path = Path("."),
) -> None:
    """Connect to configured MCP servers and report discovered tools/resources/prompts."""
    settings = load_settings()
    servers = discover_mcp_servers(
        home_dir=settings.home_dir,
        project_root=project,
        config_servers=settings.mcp_servers,
    )
    if name:
        if name not in servers:
            console.print(f"MCP server '{name}' is not configured.")
            raise typer.Exit(code=1)
        servers = {name: servers[name]}

    async def _probe() -> str:
        bridge = MCPBridge(servers)
        await bridge.connect_all()
        report = bridge.summary()
        await bridge.close()
        return report

    console.print(asyncio.run(_probe()) or "No MCP servers configured.")


def main() -> None:
    """CLI process entrypoint (handles frozen multiprocessing and internal script hooks)."""
    ensure_utf8_stdio()
    multiprocessing.freeze_support()
    if getattr(sys, "frozen", False) and len(sys.argv) >= 3:
        flag = sys.argv[1]
        if flag == INTERNAL_PY_EVAL_FLAG:
            code = sys.argv[2]
            sys.argv = ["-c", *sys.argv[3:]]
            exec(compile(code, "<orriven-eval>", "exec"), {"__name__": "__main__"})
            return
        if flag == INTERNAL_PY_FILE_FLAG:
            script = sys.argv[2]
            sys.argv = [script, *sys.argv[3:]]
            runpy.run_path(script, run_name="__main__")
            return
    app()
