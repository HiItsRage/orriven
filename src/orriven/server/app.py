"""FastAPI application factory, session chat, Git controls, REST & WebSocket API."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import unquote, urlparse

from dotenv import dotenv_values
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from orriven import __version__
from orriven.core.compactor import (
    compact_session_history,
    compute_session_memory_status,
)
from orriven.core.config import (
    PROVIDER_CATALOG,
    AutonomyMode,
    CoordinatorDefaults,
    LLMSettings,
    OrrivenSettings,
    SandboxSettings,
    allowed_vault_keys,
    apply_initial_setup,
    detect_configured_providers,
    get_environment_checks,
    infer_permission_profile,
    init_project_workspace,
    is_onboarding_needed,
    is_provider_configured,
    load_settings,
    mask_secret,
    reset_setup_state,
    resolve_provider_id,
    save_env_vars,
    save_provider_setup,
    save_settings_toml,
    serialize_permission_profiles,
)
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.models import (
    ChatAttachment,
    DomainKind,
    NeuroControlSignal,
    Session,
    SessionMessage,
    TaskNode,
    new_id,
    utc_now,
)
from orriven.core.orchestrator import Orchestrator
from orriven.db.database import Database
from orriven.llm.models import discover_provider_models
from orriven.llm.router import LLMRouter
from orriven.memory.models import AntiPatternRecord
from orriven.server.export import (
    format_run_export_markdown as _format_run_export_markdown,
)
from orriven.server.export import (
    format_session_export_markdown as _format_session_export_markdown,
)
from orriven.server.schemas import (
    AntiPatternCreateRequest,
    AntiPatternUpdateRequest,
    ApiKeyUpdateRequest,
    BenchmarkRequest,
    BrowserLockRequest,
    CompactSessionRequest,
    CreateFolderRequest,
    CreateSessionRequest,
    FeedbackRequest,
    GitAuthRequest,
    GitCheckoutRequest,
    GitCommitRequest,
    GitPushRequest,
    InitialSetupRequest,
    MCPServerToggleRequest,
    MCPServerUpsertRequest,
    NeuroUpdateRequest,
    ProposalDecisionRequest,
    ProviderModelsRequest,
    ProviderSetupRequest,
    ReassignmentDecisionRequest,
    RecipeUpdateRequest,
    SessionFileWriteRequest,
    SessionMessageRequest,
    SessionMkdirRequest,
    SettingsUpdateRequest,
    SkillPatchRequest,
    SkillUpsertRequest,
    StartRunRequest,
    UpdateSessionRequest,
)
from orriven.server.sim_routes import create_sim_router
from orriven.simulation.manager import SimulationManager
from orriven.simulation.runner import SimulationRunner
from orriven.skills.models import SkillSpec
from orriven.skills.registry import detect_workspace_stack, validate_skill_id
from orriven.tools.attachments import (
    ingest_session_attachments,
    resolve_session_attachment_file,
)
from orriven.tools.benchmark import benchmark_models, default_benchmark_models
from orriven.tools.executor import ToolExecutor
from orriven.tools.mcp_bridge import (
    MCP_PRESETS,
    MCPBridge,
    MCPServerConfig,
    discover_mcp_servers,
    load_mcp_json_file,
    remove_mcp_json_server,
    save_mcp_json_server,
)
from orriven.workspace.fs_browser import (
    browse_local_fs,
    create_local_folder,
    list_project_files,
)
from orriven.workspace.git_ops import (
    GitCommandError,
    GitStatusInfo,
    default_repo_clone_dir,
    get_git_commit_detail,
    get_git_file_diff,
    get_git_log,
    get_git_status,
    git_checkout,
    git_clone_repo,
    git_commit,
    git_pull,
    git_push,
    git_revert_patch,
    github_auth_status,
    normalize_github_url,
    save_github_token,
)
from orriven.workspace.models import PathJail, WorkspaceViolationError

logger = logging.getLogger(__name__)


def _default_web_dist_dir() -> Path:
    """Locate built frontend static assets across checkout, wheel, and frozen bundles."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "orriven" / "server" / "static"
            if bundled.is_dir():
                return bundled
    here = Path(__file__).resolve()
    if len(here.parents) > 3:
        repo_dist = here.parents[3] / "web" / "dist"
        if repo_dist.is_dir():
            return repo_dist
    return here.parent / "static"


def _resolve_local_target(raw_path: str | None, fallback_dir: Path) -> tuple[Path, str | None]:
    """Resolve a local folder or single file path into (project_root, focus_file)."""
    if not raw_path or not raw_path.strip():
        return fallback_dir, None
    candidate = Path(raw_path.strip()).expanduser().resolve()
    if candidate.is_file():
        return candidate.parent, candidate.name
    return candidate, None


def create_app(
    settings: OrrivenSettings | None = None,
    *,
    web_dist_dir: Path | None = None,
    llm_router: LLMRouter | None = None,
    default_project_root: Path | None = None,
) -> FastAPI:
    """Construct and configure the Orriven FastAPI server."""
    cfg = settings or load_settings()
    bus = EventBus()
    db = Database(cfg.resolved_db_path)
    llm = llm_router or LLMRouter(cfg.llm)
    orchestrator = Orchestrator(settings=cfg, db=db, llm=llm, event_bus=bus)
    sim_manager = SimulationManager(
        db=db, simulations_dir=cfg.home_dir / "simulations"
    )
    sim_runner = SimulationRunner(db=db, llm=llm, sim_manager=sim_manager)
    background_tasks: set[asyncio.Task[Any]] = set()
    base_project_dir = (default_project_root or Path.cwd()).resolve()

    def _mtime_ns(path: Path) -> int | None:
        return path.stat().st_mtime_ns if path.is_file() else None

    def _read_env_snapshot(path: Path) -> dict[str, str]:
        if not path.is_file():
            return {}
        return {k: v for k, v in dotenv_values(path).items() if v is not None}

    disk_state: dict[str, Any] = {
        "config_mtime": _mtime_ns(cfg.config_file_path),
        "env_mtime": _mtime_ns(cfg.home_dir / ".env"),
        "env_snapshot": _read_env_snapshot(cfg.home_dir / ".env"),
    }

    def _mark_disk_state() -> None:
        env_file = cfg.home_dir / ".env"
        disk_state["config_mtime"] = _mtime_ns(cfg.config_file_path)
        disk_state["env_mtime"] = _mtime_ns(env_file)
        disk_state["env_snapshot"] = _read_env_snapshot(env_file)

    def _apply_loaded_settings(fresh: OrrivenSettings) -> None:
        cfg.llm = fresh.llm
        cfg.sandbox = fresh.sandbox
        cfg.coordinator = fresh.coordinator
        cfg.server = fresh.server
        cfg.setup = fresh.setup
        cfg.mcp_servers = fresh.mcp_servers
        llm.settings = cfg.llm
        llm.clear_cooldowns()

    def _sync_cfg_from_disk() -> None:
        """Reload config.toml / .env when modified externally (e.g. via CLI)."""
        env_file = cfg.home_dir / ".env"
        cur_env_mtime = _mtime_ns(env_file)
        if cur_env_mtime != disk_state["env_mtime"]:
            prev_snap: dict[str, str] = disk_state["env_snapshot"]
            next_snap = _read_env_snapshot(env_file)
            for removed_key, prev_val in prev_snap.items():
                if removed_key not in next_snap and os.environ.get(removed_key) == prev_val:
                    os.environ.pop(removed_key, None)
            for env_key, env_val in next_snap.items():
                os.environ[env_key] = env_val
            disk_state["env_snapshot"] = next_snap
            disk_state["env_mtime"] = cur_env_mtime

        cur_cfg_mtime = _mtime_ns(cfg.config_file_path)
        if cur_cfg_mtime is not None and cur_cfg_mtime != disk_state["config_mtime"]:
            fresh = load_settings(cfg.home_dir)
            _apply_loaded_settings(fresh)
            disk_state["config_mtime"] = cur_cfg_mtime

    async def _persist_event(event: Any) -> None:
        await db.insert_event(event)

    def _spawn_run(
        *,
        run_id: str,
        goal: str,
        project_root: Path,
        domain: DomainKind,
        autonomy: AutonomyMode | None,
        budget_usd: float | None,
        session_id: str | None,
        focus_file: str | None,
        attachments: list[ChatAttachment] | None = None,
        seed_nodes: list[TaskNode] | None = None,
        seed_completed_ids: set[str] | None = None,
        seed_outcomes: dict[str, str] | None = None,
    ) -> None:
        async def _runner() -> None:
            try:
                await orchestrator.execute_run(
                    goal=goal,
                    project_root=project_root,
                    domain=domain,
                    autonomy=autonomy,
                    budget_usd=budget_usd,
                    task_run_id=run_id,
                    session_id=session_id,
                    focus_file=focus_file,
                    attachments=attachments,
                    seed_nodes=seed_nodes,
                    seed_completed_ids=seed_completed_ids,
                    seed_outcomes=seed_outcomes,
                )
            except asyncio.CancelledError:
                orchestrator.active_runs.pop(run_id, None)
                with contextlib.suppress(Exception):
                    existing = await db.get_task_run(run_id)
                    if existing and existing.status in ("pending", "planning", "running"):
                        existing.status = "cancelled"
                        await db.update_task_run(existing)
                        await bus.publish(
                            OrrivenEvent(
                                task_run_id=run_id,
                                event_type="run_failed",
                                source_id="orriven",
                                summary="Run cancelled.",
                            )
                        )
            except Exception as exc:
                logger.exception("Background run %s failed unexpectedly", run_id)
                orchestrator.active_runs.pop(run_id, None)
                with contextlib.suppress(Exception):
                    existing = await db.get_task_run(run_id)
                    if existing and existing.status in ("pending", "planning", "running"):
                        existing.status = "failed"
                        await db.update_task_run(existing)
                        if session_id:
                            await db.add_session_message(
                                SessionMessage(
                                    session_id=session_id,
                                    task_run_id=run_id,
                                    role="orriven",
                                    content=f"Run failed: {exc}",
                                )
                            )
                        await bus.publish(
                            OrrivenEvent(
                                task_run_id=run_id,
                                event_type="run_failed",
                                source_id="orriven",
                                summary=f"Run failed: {exc}",
                            )
                        )

        task = asyncio.create_task(_runner())
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)

    async def _build_run_detail(run_id: str) -> dict[str, Any]:
        run = await db.get_task_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        nodes = await db.list_task_nodes(run_id)
        groups = await db.list_groups(run_id)
        instances = await db.list_instances(run_id)
        blueprints = await db.list_blueprints(include_destructed=True)
        cognition = await db.list_cognitive_states(run_id)
        messages = await db.list_messages(run_id)
        actor_names: dict[str, str] = {
            "orriven": "Orriven",
            "all": "All agents",
            "team": "All agents",
            "broadcast": "All agents",
            "everyone": "All agents",
            "general": "All agents",
            "peers": "All agents",
            "*": "All agents",
            "user": "You",
        }
        for grp in groups:
            actor_names[f"group:{grp.group_id}"] = grp.name
        for bp in blueprints:
            if bp.chosen_name:
                actor_names[bp.blueprint_id] = bp.chosen_name
        for inst in instances:
            actor_names[inst.instance_id] = (
                inst.display_name or actor_names.get(inst.blueprint_id) or inst.instance_id
            )
        for msg in messages:
            if not msg.sender_name:
                msg.sender_name = actor_names.get(msg.sender_id)
            if not msg.recipient_name:
                msg.recipient_name = (
                    actor_names.get(msg.recipient_id)
                    or actor_names.get(msg.recipient_id.strip().lower())
                )
        proposals = await db.list_proposals(task_run_id=run_id)
        evaluations = await db.list_evaluations(run_id)
        reassignments = await db.list_reassignments(run_id)
        folder_grants = await db.list_folder_grants(run_id)
        events = await db.list_events(run_id, limit=500)
        ctrl = orchestrator.active_runs.get(run_id)
        neuro = ctrl.neuro_signal if ctrl else await db.latest_neuro_signal(run_id)
        group_signals = (
            {k: v.model_dump(mode="json") for k, v in ctrl.group_signals.items()} if ctrl else {}
        )
        instance_signals = (
            {k: v.model_dump(mode="json") for k, v in ctrl.instance_signals.items()} if ctrl else {}
        )

        return {
            "run": run.model_dump(mode="json"),
            "nodes": [n.model_dump(mode="json") for n in nodes],
            "groups": [g.model_dump(mode="json") for g in groups],
            "instances": [i.model_dump(mode="json") for i in instances],
            "cognitive_states": [c.model_dump(mode="json") for c in cognition],
            "messages": [m.model_dump(mode="json") for m in messages],
            "proposals": [p.model_dump(mode="json") for p in proposals],
            "evaluations": [e.model_dump(mode="json") for e in evaluations],
            "reassignments": [r.model_dump(mode="json") for r in reassignments],
            "folder_grants": [g.model_dump(mode="json") for g in folder_grants],
            "events": [ev.model_dump(mode="json") for ev in events],
            "neuro_signal": neuro.model_dump(mode="json"),
            "group_signals": group_signals,
            "instance_signals": instance_signals,
        }

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        cfg.ensure_home()
        await db.initialize()
        # Reconcile interrupted runs from previous server sessions so the UI never stays stuck.
        with contextlib.suppress(Exception):
            for stale in await db.list_task_runs(limit=100):
                if (
                    stale.status in ("pending", "planning", "running")
                    and stale.task_run_id not in orchestrator.active_runs
                ):
                    stale.status = "failed"
                    await db.update_task_run(stale)
        bus.subscribe_global(_persist_event)
        app.state.settings = cfg
        app.state.db = db
        app.state.event_bus = bus
        app.state.orchestrator = orchestrator
        app.state.sim_manager = sim_manager
        app.state.sim_runner = sim_runner
        try:
            yield
        finally:
            with contextlib.suppress(Exception):
                await orchestrator.unlock_all_browser_windows()
            for task in list(background_tasks):
                task.cancel()
            await db.close()

    app = FastAPI(title="Orriven", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(create_sim_router(sim_manager, sim_runner))

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        _sync_cfg_from_disk()
        version = await db.current_schema_version()
        return {
            "status": "ok",
            "version": __version__,
            "schema_version": version,
            "sqlite_vec": db.vec_enabled,
            "db_path": str(cfg.resolved_db_path),
            "default_project_root": str(base_project_dir),
            "configured_providers": detect_configured_providers(),
            "architect_model": cfg.llm.architect.model,
            "default_autonomy": cfg.coordinator.autonomy,
            "sandbox_mode": cfg.sandbox.mode,
            "needs_onboarding": is_onboarding_needed(cfg),
            "setup": cfg.setup.model_dump(mode="json"),
        }

    def _active_llm_summary() -> dict[str, Any]:
        return {
            "architect": {
                "model": cfg.llm.architect.model,
                "api_base": cfg.llm.architect.api_base,
            },
            "specialist": {
                "model": cfg.llm.specialist.model,
                "api_base": cfg.llm.specialist.api_base,
            },
            "fast_worker": {
                "model": cfg.llm.fast_worker.model,
                "api_base": cfg.llm.fast_worker.api_base,
            },
            "embedding_model": cfg.llm.embedding_model,
        }

    def _serialize_providers() -> list[dict[str, Any]]:
        return [
            {
                "id": spec.id,
                "label": spec.label,
                "category": spec.category,
                "aliases": list(spec.aliases),
                "api_key_env": spec.api_key_env,
                "alias_key_envs": list(spec.alias_key_envs),
                "api_base_env": spec.api_base_env,
                "default_api_base": spec.default_api_base,
                "requires_api_key": spec.requires_api_key,
                "architect_model": spec.architect_model,
                "specialist_model": spec.specialist_model,
                "fast_model": spec.fast_model,
                "configured": is_provider_configured(spec),
                "notes": spec.notes,
            }
            for spec in PROVIDER_CATALOG.values()
        ]

    @app.get("/api/providers")
    async def list_providers_api() -> dict[str, Any]:
        _sync_cfg_from_disk()
        return {
            "providers": _serialize_providers(),
            "configured_providers": detect_configured_providers(),
            "active_llm": _active_llm_summary(),
        }

    @app.get("/api/providers/models")
    async def list_connected_provider_models_api(
        provider: str | None = None,
        live_only: bool = True,
        verify_working: bool = False,
    ) -> dict[str, Any]:
        _sync_cfg_from_disk()
        return await discover_provider_models(
            provider=provider,
            llm_settings=cfg.llm,
            live_only=live_only,
            verify_working=verify_working,
        )

    @app.post("/api/providers/models")
    async def fetch_provider_models_api(
        req: ProviderModelsRequest | None = None,
    ) -> dict[str, Any]:
        _sync_cfg_from_disk()
        body = req or ProviderModelsRequest()
        return await discover_provider_models(
            provider=body.provider,
            api_key=body.api_key,
            api_base=body.api_base,
            llm_settings=cfg.llm,
            live_only=body.live_only,
            verify_working=body.verify_working,
        )

    @app.post("/api/providers/setup")
    async def setup_provider_api(req: ProviderSetupRequest) -> dict[str, Any]:
        canonical = resolve_provider_id(req.provider)
        if canonical is None:
            raise HTTPException(status_code=400, detail=f"Unknown provider '{req.provider}'.")
        save_provider_setup(
            provider=canonical,
            api_key=req.api_key,
            architect_model=req.architect_model,
            specialist_model=req.specialist_model,
            fast_model=req.fast_model,
            api_base=req.api_base,
            api_version=req.api_version,
            embedding_model=req.embedding_model,
            home_dir=cfg.home_dir,
            setup_source="web",
        )
        _apply_loaded_settings(load_settings(cfg.home_dir))
        _mark_disk_state()
        return {
            "status": "saved",
            "provider": canonical,
            "configured_providers": detect_configured_providers(),
            "active_llm": _active_llm_summary(),
            "setup": cfg.setup.model_dump(mode="json"),
        }

    def _serialize_setup_status() -> dict[str, Any]:
        return {
            **cfg.setup.model_dump(mode="json"),
            "needs_onboarding": is_onboarding_needed(cfg),
            "permission_profiles": serialize_permission_profiles(),
            "checks": get_environment_checks(cfg),
        }

    def _serialize_settings() -> dict[str, Any]:
        vault = allowed_vault_keys()
        return {
            "llm": cfg.llm.model_dump(mode="json"),
            "sandbox": cfg.sandbox.model_dump(mode="json"),
            "coordinator": cfg.coordinator.model_dump(mode="json"),
            "server": cfg.server.model_dump(mode="json"),
            "setup": cfg.setup.model_dump(mode="json"),
            "needs_onboarding": is_onboarding_needed(cfg),
            "permission_profiles": serialize_permission_profiles(),
            "checks": get_environment_checks(cfg),
            "paths": {
                "home_dir": str(cfg.home_dir),
                "config_path": str(cfg.config_file_path),
                "db_path": str(cfg.resolved_db_path),
                "default_project_root": str(base_project_dir),
            },
            "providers": _serialize_providers(),
            "configured_providers": detect_configured_providers(),
            "api_keys": [
                {
                    "env_var": env_key,
                    "label": label,
                    "configured": bool(os.environ.get(env_key)),
                    "masked": mask_secret(os.environ.get(env_key)),
                }
                for env_key, label in vault.items()
            ],
        }

    @app.get("/api/setup")
    async def get_setup_api() -> dict[str, Any]:
        _sync_cfg_from_disk()
        return _serialize_setup_status()

    @app.post("/api/setup")
    async def run_setup_api(req: InitialSetupRequest) -> dict[str, Any]:
        try:
            fresh = apply_initial_setup(
                source="web",
                home_dir=cfg.home_dir,
                acknowledged_risk=req.acknowledged_risk,
                permission_profile=req.permission_profile,
                sandbox_overrides=req.sandbox,
                autonomy=req.autonomy,
                default_budget_usd=req.default_budget_usd,
                provider=req.provider,
                api_key=req.api_key,
                api_base=req.api_base,
                api_version=req.api_version,
                architect_model=req.architect_model,
                specialist_model=req.specialist_model,
                fast_model=req.fast_model,
                embedding_model=req.embedding_model,
                github_token=req.github_token,
                mcp_presets=req.mcp_presets,
                skip=req.skip,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _apply_loaded_settings(fresh)
        _mark_disk_state()
        return {
            "status": "saved",
            "setup": _serialize_setup_status(),
            "settings": _serialize_settings(),
        }

    @app.post("/api/setup/reset")
    async def reset_setup_api() -> dict[str, Any]:
        fresh = reset_setup_state(cfg.home_dir)
        _apply_loaded_settings(fresh)
        _mark_disk_state()
        return _serialize_setup_status()

    @app.get("/api/settings")
    async def get_settings_api() -> dict[str, Any]:
        _sync_cfg_from_disk()
        return _serialize_settings()

    @app.get("/api/llm/resilience")
    async def get_llm_resilience_api() -> dict[str, Any]:
        return orchestrator.llm.get_resilience_status()

    @app.patch("/api/settings")
    async def update_settings_api(req: SettingsUpdateRequest) -> dict[str, Any]:
        _sync_cfg_from_disk()
        try:
            if req.sandbox is not None:
                merged_sb = {**cfg.sandbox.model_dump(mode="python"), **req.sandbox}
                cfg.sandbox = SandboxSettings.model_validate(merged_sb)
                cfg.setup.permission_profile = infer_permission_profile(cfg.sandbox)
            if req.coordinator is not None:
                merged_coord = {**cfg.coordinator.model_dump(mode="python"), **req.coordinator}
                cfg.coordinator = CoordinatorDefaults.model_validate(merged_coord)
            if req.llm is not None:
                merged_llm = {**cfg.llm.model_dump(mode="python"), **req.llm}
                cfg.llm = LLMSettings.model_validate(merged_llm)
                llm.settings = cfg.llm
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        save_settings_toml(cfg)
        _mark_disk_state()
        return _serialize_settings()

    @app.post("/api/settings/keys")
    async def update_api_key_api(req: ApiKeyUpdateRequest) -> dict[str, Any]:
        vault = allowed_vault_keys()
        env_key = req.env_var.strip()
        if env_key not in vault:
            raise HTTPException(
                status_code=400, detail=f"Unsupported credential key '{env_key}'."
            )
        save_env_vars({env_key: req.value.strip() or None}, home_dir=cfg.home_dir)
        _mark_disk_state()
        cur_val = os.environ.get(env_key)
        return {
            "status": "saved" if cur_val else "cleared",
            "env_var": env_key,
            "configured": bool(cur_val),
            "masked": mask_secret(cur_val),
            "configured_providers": detect_configured_providers(),
        }

    # --- MCP Integrations ---

    @app.get("/api/mcp")
    async def list_mcp_api(project_root: str | None = None) -> dict[str, Any]:
        _sync_cfg_from_disk()
        target_root = (
            Path(project_root).expanduser().resolve() if project_root else base_project_dir
        )
        servers = discover_mcp_servers(
            home_dir=cfg.home_dir,
            project_root=target_root,
            config_servers=cfg.mcp_servers,
        )
        return {
            "sdk_available": MCPBridge.sdk_available(),
            "servers": [
                {
                    "name": sname,
                    "transport": scfg.effective_transport(),
                    "command": scfg.command,
                    "args": scfg.args,
                    "url": scfg.url,
                    "env_keys": sorted(scfg.env.keys()),
                    "header_keys": sorted(scfg.headers.keys()),
                    "disabled": scfg.disabled,
                    "category": scfg.category,
                    "notes": scfg.notes,
                }
                for sname, scfg in servers.items()
            ],
            "presets": [
                {
                    "id": p.id,
                    "label": p.label,
                    "category": p.category,
                    "transport": p.config.effective_transport(),
                    "notes": p.config.notes,
                }
                for p in MCP_PRESETS.values()
            ],
        }

    @app.post("/api/mcp/servers")
    async def upsert_mcp_server_api(req: MCPServerUpsertRequest) -> dict[str, Any]:
        clean_name = req.name.strip()
        if not clean_name:
            raise HTTPException(status_code=400, detail="Server name is required.")
        preset_key = req.preset or (clean_name if clean_name in MCP_PRESETS else None)
        if preset_key and req.command is None and req.url is None:
            if preset_key not in MCP_PRESETS:
                raise HTTPException(status_code=400, detail=f"Unknown MCP preset '{preset_key}'.")
            scfg = MCP_PRESETS[preset_key].config.model_copy(deep=True)
            if req.args is not None:
                scfg.args = req.args
            if req.env:
                scfg.env.update(req.env)
            if req.headers:
                scfg.headers.update(req.headers)
            if req.cwd is not None:
                scfg.cwd = req.cwd
            scfg.disabled = req.disabled
        else:
            if req.command is None and req.url is None:
                raise HTTPException(
                    status_code=400, detail="Either command, url, or preset is required."
                )
            scfg = MCPServerConfig(
                transport=req.transport,
                command=req.command,
                args=req.args or [],
                url=req.url,
                env=req.env or {},
                headers=req.headers or {},
                cwd=req.cwd,
                disabled=req.disabled,
                category=req.category,
                notes=req.notes,
            )

        if req.project_root:
            dest = Path(req.project_root).expanduser().resolve() / ".orriven" / "mcp.json"
        else:
            dest = cfg.home_dir / "mcp.json"
            cfg.mcp_servers[clean_name] = scfg
        saved_path = save_mcp_json_server(dest, clean_name, scfg)
        return {
            "status": "saved",
            "name": clean_name,
            "transport": scfg.effective_transport(),
            "path": str(saved_path),
        }

    @app.patch("/api/mcp/servers/{name}")
    async def toggle_mcp_server_api(
        name: str, req: MCPServerToggleRequest
    ) -> dict[str, Any]:
        target_root = (
            Path(req.project_root).expanduser().resolve() if req.project_root else base_project_dir
        )
        discovered = discover_mcp_servers(
            home_dir=cfg.home_dir,
            project_root=target_root,
            config_servers=cfg.mcp_servers,
        )
        if name not in discovered:
            raise HTTPException(status_code=404, detail=f"MCP server '{name}' not found.")

        updated_cfg = discovered[name].model_copy(deep=True)
        updated_cfg.disabled = req.disabled

        # Write back to whichever project file owns the server, else global mcp.json.
        project_candidates = [
            target_root / ".orriven" / "mcp.json",
            target_root / ".mcp.json",
            target_root / ".vscode" / "mcp.json",
        ]
        dest = next(
            (p for p in project_candidates if name in load_mcp_json_file(p)),
            cfg.home_dir / "mcp.json",
        )
        if dest == cfg.home_dir / "mcp.json" or name in cfg.mcp_servers:
            cfg.mcp_servers[name] = updated_cfg
            save_settings_toml(cfg)
            _mark_disk_state()
        save_mcp_json_server(dest, name, updated_cfg)
        return {"status": "updated", "name": name, "disabled": req.disabled}

    @app.delete("/api/mcp/servers/{name}")
    async def delete_mcp_server_api(name: str, project_root: str | None = None) -> dict[str, Any]:
        target_root = (
            Path(project_root).expanduser().resolve() if project_root else base_project_dir
        )
        removed = False
        for candidate in (
            target_root / ".orriven" / "mcp.json",
            target_root / ".mcp.json",
            target_root / ".vscode" / "mcp.json",
        ):
            if remove_mcp_json_server(candidate, name):
                removed = True
        if not removed:
            removed = remove_mcp_json_server(cfg.home_dir / "mcp.json", name)
            if name in cfg.mcp_servers:
                cfg.mcp_servers.pop(name, None)
                save_settings_toml(cfg)
                _mark_disk_state()
                removed = True
        return {"status": "deleted" if removed else "not_found", "name": name}

    # --- Local Filesystem Browser ---

    @app.get("/api/fs/list")
    async def fs_list(path: str | None = None, q: str = "") -> dict[str, Any]:
        try:
            payload = await asyncio.to_thread(
                browse_local_fs,
                path,
                default_project_root=base_project_dir,
                query=q,
            )
            return payload.model_dump(mode="json")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/fs/mkdir")
    async def fs_mkdir(req: CreateFolderRequest) -> dict[str, str]:
        try:
            created = await asyncio.to_thread(
                create_local_folder, req.parent_path, req.name
            )
            return {"path": str(created)}
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Sessions & Chat Steering ---

    @app.get("/api/sessions")
    async def list_sessions(limit: int = 50) -> list[dict[str, Any]]:
        sessions = await db.list_sessions(limit=limit)
        out: list[dict[str, Any]] = []
        for s in sessions:
            runs = await db.list_session_runs(s.session_id, limit=1)
            active = bool(runs and runs[0].task_run_id in orchestrator.active_runs)
            item = s.model_dump(mode="json")
            item["active_run_status"] = runs[0].status if runs else None
            item["is_running"] = active
            out.append(item)
        return out

    @app.post("/api/sessions")
    async def create_session(req: CreateSessionRequest) -> dict[str, Any]:
        if req.source_type == "github":
            if not req.github_url or not req.github_url.strip():
                raise HTTPException(status_code=400, detail="GitHub URL is required.")
            normalized_url = normalize_github_url(req.github_url)
            root_path = (
                Path(req.local_path).expanduser().resolve()
                if req.local_path and req.local_path.strip()
                else default_repo_clone_dir(normalized_url, cfg.home_dir)
            )
            focus_file = None
            default_title = normalized_url.rsplit("/", 1)[-1].removesuffix(".git")
        else:
            root_path, focus_file = _resolve_local_target(req.local_path, base_project_dir)
            normalized_url = None
            default_title = focus_file or root_path.name or "Workspace"

        session = Session(
            title=(req.title or "").strip() or default_title,
            source_type=req.source_type,
            project_root=str(root_path),
            focus_file=focus_file,
            github_url=normalized_url,
            github_branch=req.github_branch,
            autonomy=req.autonomy or cfg.coordinator.autonomy,
        )
        await db.create_session(session)
        return session.model_dump(mode="json")

    @app.get("/api/sessions/{session_id}")
    async def get_session_detail(session_id: str) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        messages = await db.list_session_messages(session_id)
        runs = await db.list_session_runs(session_id)
        active_detail = (
            await _build_run_detail(runs[0].task_run_id) if runs else None
        )
        root_dir = Path(session.project_root)
        git_status = (
            (await get_git_status(root_dir)).model_dump(mode="json")
            if root_dir.exists()
            else GitStatusInfo(is_git_repo=False, repo_root=str(root_dir)).model_dump(mode="json")
        )
        session_usage = await db.get_session_usage(session_id)
        memory_status = compute_session_memory_status(
            messages, cfg.llm.architect.model
        )
        return {
            "session": session.model_dump(mode="json"),
            "messages": [m.model_dump(mode="json") for m in messages],
            "runs": [r.model_dump(mode="json") for r in runs],
            "active_run_detail": active_detail,
            "git_status": git_status,
            "session_usage": session_usage,
            "memory_status": memory_status,
        }

    @app.patch("/api/sessions/{session_id}")
    async def update_session(session_id: str, req: UpdateSessionRequest) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        if req.title is not None and req.title.strip():
            session.title = req.title.strip()
        if req.source_type is not None:
            session.source_type = req.source_type
        if req.local_path is not None:
            root_path, focus_file = _resolve_local_target(req.local_path, base_project_dir)
            session.project_root = str(root_path)
            session.focus_file = focus_file
        if req.github_url is not None:
            session.github_url = (
                normalize_github_url(req.github_url) if req.github_url.strip() else None
            )
            if session.source_type == "github" and session.github_url and not req.local_path:
                session.project_root = str(
                    default_repo_clone_dir(session.github_url, cfg.home_dir)
                )
        if req.github_branch is not None:
            session.github_branch = req.github_branch.strip() or None
        if req.autonomy is not None:
            session.autonomy = req.autonomy
        await db.update_session(session)
        return session.model_dump(mode="json")

    @app.delete("/api/sessions/{session_id}")
    async def delete_session(session_id: str) -> dict[str, bool]:
        deleted = await db.delete_session(session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Session not found.")
        return {"deleted": True}

    async def _process_session_message(
        session_id: str,
        req: SessionMessageRequest,
        emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        async def _send(evt: dict[str, Any]) -> None:
            if emit is not None:
                await emit(evt)

        _sync_cfg_from_disk()
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        content = req.content.strip()
        if not content and not req.attachments:
            raise HTTPException(status_code=400, detail="Message or attachment is required.")

        # Check if a run in this session is actively executing -> steer live!
        runs = await db.list_session_runs(session_id, limit=1)
        active_run = (
            runs[0]
            if runs and runs[0].task_run_id in orchestrator.active_runs
            else None
        )

        # Auto-clone GitHub repository before saving attachments into empty folder
        target_root = Path(session.project_root)
        needs_clone = (
            active_run is None
            and session.source_type == "github"
            and session.github_url
            and not (target_root / ".git").exists()
        )
        if needs_clone and session.github_url:
            await _send(
                {
                    "type": "step",
                    "step_id": "git_clone",
                    "kind": "tool",
                    "label": f"Cloning {session.github_url}",
                    "status": "running",
                }
            )
            try:
                status = await git_clone_repo(
                    session.github_url, target_root, branch=session.github_branch
                )
                session.github_branch = status.branch
                await db.update_session(session)
                await _send(
                    {
                        "type": "step",
                        "step_id": "git_clone",
                        "kind": "tool",
                        "label": f"Cloned branch {status.branch}",
                        "status": "done",
                    }
                )
            except GitCommandError as exc:
                await _send(
                    {
                        "type": "step",
                        "step_id": "git_clone",
                        "kind": "tool",
                        "label": f"Clone failed: {exc}",
                        "status": "done",
                    }
                )
                raise HTTPException(status_code=400, detail=f"Git clone failed: {exc}") from exc

        target_root.mkdir(parents=True, exist_ok=True)

        stored_attachments: list[ChatAttachment] = []
        if req.attachments:
            await _send(
                {
                    "type": "step",
                    "step_id": "attachments",
                    "kind": "tool",
                    "label": f"Processing {len(req.attachments)} attachment(s)",
                    "status": "running",
                }
            )
            try:
                stored_attachments = await asyncio.to_thread(
                    ingest_session_attachments,
                    req.attachments,
                    session_id=session_id,
                    project_root=target_root,
                )
            except ValueError as exc:
                await _send(
                    {
                        "type": "step",
                        "step_id": "attachments",
                        "kind": "tool",
                        "label": f"Attachment rejected: {exc}",
                        "status": "done",
                    }
                )
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            await _send(
                {
                    "type": "step",
                    "step_id": "attachments",
                    "kind": "tool",
                    "label": f"Attached {len(stored_attachments)} file(s)",
                    "status": "done",
                }
            )

        effective_prompt = content or (
            f"Analyze attached file(s): {', '.join(a.name for a in stored_attachments)}"
        )

        if content.startswith("!") and active_run is None:
            cmd = content[1:].strip()
            if cmd:
                user_msg = SessionMessage(
                    session_id=session_id,
                    role="user",
                    content=content,
                    attachments=stored_attachments,
                )
                await db.add_session_message(user_msg)
                await _send({"type": "user_saved", "message": user_msg.model_dump(mode="json")})
                msg_id = new_id("smsg")
                can_run = cfg.sandbox.mode == "docker" or cfg.sandbox.allow_pc_exec
                init_shell = (
                    "docker"
                    if cfg.sandbox.mode == "docker"
                    else ("pwsh" if os.name == "nt" else "sh")
                )
                cwd_str = str(target_root.resolve())
                if not can_run:
                    cmd_meta: dict[str, Any] = {
                        "kind": "sandbox_command",
                        "command": cmd,
                        "shell": init_shell,
                        "cwd": cwd_str,
                        "sandbox_mode": cfg.sandbox.mode,
                        "status": "blocked",
                        "exit_code": -1,
                        "duration_ms": 0.0,
                        "stdout": "",
                        "stderr": (
                            "Command execution disabled by active sandbox policy "
                            "(enable Host Commands or Docker mode in Settings -> Sandbox)."
                        ),
                        "timed_out": False,
                    }
                else:
                    await _send(
                        {
                            "type": "sandbox_command",
                            "message_id": msg_id,
                            "command": cmd,
                            "shell": init_shell,
                            "cwd": cwd_str,
                            "sandbox_mode": cfg.sandbox.mode,
                            "status": "running",
                        }
                    )
                    try:
                        cmd_res = await ToolExecutor(
                            target_root.resolve(), sandbox=cfg.sandbox
                        ).run_command_detailed(cmd, prefer_powershell=True)
                        cmd_meta = {
                            "kind": "sandbox_command",
                            "command": cmd_res.command,
                            "shell": cmd_res.shell,
                            "cwd": cmd_res.cwd,
                            "sandbox_mode": cmd_res.sandbox_mode,
                            "status": "done",
                            "exit_code": cmd_res.exit_code,
                            "duration_ms": cmd_res.duration_ms,
                            "stdout": cmd_res.stdout[:8000],
                            "stderr": cmd_res.stderr[:4000],
                            "timed_out": cmd_res.timed_out,
                        }
                    except Exception as exc:
                        cmd_meta = {
                            "kind": "sandbox_command",
                            "command": cmd,
                            "shell": init_shell,
                            "cwd": cwd_str,
                            "sandbox_mode": cfg.sandbox.mode,
                            "status": "blocked",
                            "exit_code": -1,
                            "duration_ms": 0.0,
                            "stdout": "",
                            "stderr": str(exc),
                            "timed_out": False,
                        }
                sys_msg = SessionMessage(
                    message_id=msg_id,
                    session_id=session_id,
                    role="system",
                    content=f"$ {cmd} (exit={cmd_meta['exit_code']})",
                    metadata=cmd_meta,
                )
                await db.add_session_message(sys_msg)
                await _send(
                    {
                        "type": "sandbox_command",
                        "message_id": msg_id,
                        **cmd_meta,
                        "message": sys_msg.model_dump(mode="json"),
                    }
                )
                done_cmd: dict[str, Any] = {
                    "mode": "sandbox_command",
                    "message": sys_msg.model_dump(mode="json"),
                }
                await _send({"type": "done", **done_cmd})
                return done_cmd

        if active_run is not None:
            active_action = orchestrator.classify_active_message(content, req.mode)
            if active_action == "parallel_task":
                user_msg = SessionMessage(
                    session_id=session_id,
                    task_run_id=active_run.task_run_id,
                    role="user",
                    content=content,
                    attachments=stored_attachments,
                )
                await db.add_session_message(user_msg)
                await _send({"type": "user_saved", "message": user_msg.model_dump(mode="json")})
                added_nodes = await orchestrator.add_live_tasks(
                    active_run.task_run_id,
                    effective_prompt,
                    requested_domain=req.domain,
                    attachments=stored_attachments or None,
                )
                if added_nodes:
                    titles = ", ".join(n.title for n in added_nodes)
                    parallel_msg = SessionMessage(
                        session_id=session_id,
                        task_run_id=active_run.task_run_id,
                        role="orriven",
                        content=(
                            f"Added {len(added_nodes)} parallel task(s) to the active swarm: "
                            f"{titles}"
                        ),
                    )
                    await db.add_session_message(parallel_msg)
                    p_res: dict[str, Any] = {
                        "mode": "started",
                        "task_run_id": active_run.task_run_id,
                        "domain": req.domain,
                        "message": parallel_msg.model_dump(mode="json"),
                    }
                    await _send({"type": "done", **p_res})
                    return p_res

            if active_action == "steer":
                user_msg = SessionMessage(
                    session_id=session_id,
                    task_run_id=active_run.task_run_id,
                    role="user",
                    content=content,
                    attachments=stored_attachments,
                )
                await db.add_session_message(user_msg)
                await _send({"type": "user_saved", "message": user_msg.model_dump(mode="json")})
                await orchestrator.steer_run(
                    active_run.task_run_id,
                    content,
                    attachments=stored_attachments or None,
                )
                steer_note = content or ", ".join(a.name for a in stored_attachments)
                steer_msg = SessionMessage(
                    session_id=session_id,
                    task_run_id=active_run.task_run_id,
                    role="orriven",
                    content=f"Applied steering guidance to active run: {steer_note}",
                )
                await db.add_session_message(steer_msg)
                result: dict[str, Any] = {
                    "mode": "steered",
                    "task_run_id": active_run.task_run_id,
                    "message": steer_msg.model_dump(mode="json"),
                }
                await _send({"type": "done", **result})
                return result

        # Snapshot prior history BEFORE recording the current user turn.
        history = await db.list_session_messages(session_id)
        compact_outcome = await compact_session_history(
            history,
            orchestrator.llm,
            session_id=session_id,
            db=db,
            model=cfg.llm.architect.model,
        )
        if compact_outcome.compacted:
            history = compact_outcome.messages
            await _send(
                {
                    "type": "step",
                    "step_id": "memory_compact",
                    "kind": "tool",
                    "label": (
                        f"Compacted {compact_outcome.compacted_count} messages "
                        f"({compact_outcome.tokens_before}->{compact_outcome.tokens_after} tok)"
                    ),
                    "status": "done",
                }
            )
            if compact_outcome.summary_message is not None:
                await _send(
                    {
                        "type": "compacted",
                        "compacted_count": compact_outcome.compacted_count,
                        "summary_message": compact_outcome.summary_message.model_dump(
                            mode="json"
                        ),
                        "messages": [
                            m.model_dump(mode="json") for m in compact_outcome.messages
                        ],
                    }
                )
        if session.title in ("New session", "Workspace") and len(effective_prompt) > 6:
            session.title = effective_prompt[:42].strip()
            await db.update_session(session)

        user_msg = SessionMessage(
            session_id=session_id,
            task_run_id=active_run.task_run_id if active_run else None,
            role="user",
            content=content,
            attachments=stored_attachments,
        )
        await db.add_session_message(user_msg)
        await _send({"type": "user_saved", "message": user_msg.model_dump(mode="json")})

        resolved_domain: DomainKind = req.domain
        if req.mode != "task" or active_run is not None:
            triage = await orchestrator.triage_or_converse(
                session_id=session_id,
                user_message=effective_prompt,
                project_root=target_root,
                focus_file=session.focus_file,
                history=history,
                attachments=stored_attachments or None,
                requested_domain=req.domain,
                force_chat=(req.mode == "chat" or active_run is not None),
                active_run_id=active_run.task_run_id if active_run else None,
                on_progress=emit,
                should_stop=should_stop,
            )
            if triage.get("domain"):
                resolved_domain = triage["domain"]
            if triage.get("intent") == "chat":
                reply_text = str(triage.get("reply") or "").strip()
                usage_raw = triage.get("usage") or {}
                p_tok = int(usage_raw.get("prompt_tokens") or 0)
                c_tok = int(usage_raw.get("completion_tokens") or 0)
                cost_usd = float(usage_raw.get("cost_usd") or 0.0)
                lat_ms = float(triage.get("latency_ms") or 0.0)
                model_used = str(triage.get("model_used") or "")
                reply_msg = SessionMessage(
                    session_id=session_id,
                    task_run_id=active_run.task_run_id if active_run else None,
                    role="orriven",
                    content=reply_text or "Ready.",
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    cost_usd=cost_usd,
                    latency_ms=lat_ms,
                    model_used=model_used,
                )
                await db.add_session_message(reply_msg)
                if emit is not None and reply_text and not triage.get("streamed"):
                    words = reply_text.split(" ")
                    step_size = max(1, (len(words) + 9) // 10)
                    for idx in range(0, len(words), step_size):
                        piece = " ".join(words[idx : idx + step_size])
                        prefix = "" if idx == 0 else " "
                        await _send({"type": "typing_delta", "delta": prefix + piece})
                        await asyncio.sleep(0.008)
                session_usage = await db.get_session_usage(session_id)
                memory_status = compute_session_memory_status(
                    [*history, user_msg, reply_msg], cfg.llm.architect.model
                )
                chat_res: dict[str, Any] = {
                    "mode": "chat",
                    "task_run_id": None,
                    "reply": reply_text,
                    "domain": resolved_domain,
                    "message": reply_msg.model_dump(mode="json"),
                    "usage": usage_raw,
                    "session_usage": session_usage,
                    "memory_status": memory_status,
                }
                await _send({"type": "done", **chat_res})
                return chat_res

        goal_to_run = effective_prompt
        if goal_to_run.strip().lower() in {"retry", "try again", "rerun", "redo"}:
            prev_runs = await db.list_session_runs(session_id, limit=5)
            prev_goal = next(
                (
                    r.goal
                    for r in prev_runs
                    if r.status in ("failed", "cancelled", "paused")
                    and r.goal.strip().lower() not in {"retry", "try again", "rerun", "redo"}
                ),
                None,
            )
            if prev_goal:
                goal_to_run = prev_goal

        run_id = new_id("run")
        _spawn_run(
            run_id=run_id,
            goal=goal_to_run,
            project_root=target_root,
            domain=resolved_domain,
            autonomy=req.autonomy or session.autonomy,
            budget_usd=req.budget_usd,
            session_id=session_id,
            focus_file=session.focus_file,
            attachments=stored_attachments or None,
        )
        await asyncio.sleep(0.02)
        started_res: dict[str, Any] = {
            "mode": "started",
            "task_run_id": run_id,
            "domain": resolved_domain,
        }
        await _send({"type": "done", **started_res})
        return started_res

    @app.post("/api/sessions/{session_id}/message")
    async def send_session_message(
        session_id: str, req: SessionMessageRequest
    ) -> dict[str, Any]:
        return await _process_session_message(session_id, req)

    @app.post("/api/sessions/{session_id}/message/stream")
    async def stream_session_message(
        session_id: str, req: SessionMessageRequest
    ) -> StreamingResponse:
        _sync_cfg_from_disk()
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        if not req.content.strip() and not req.attachments:
            raise HTTPException(status_code=400, detail="Message or attachment is required.")

        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        disconnected = False

        async def _emit(evt: dict[str, Any]) -> None:
            await queue.put(evt)

        async def _worker() -> None:
            try:
                await _process_session_message(
                    session_id,
                    req,
                    emit=_emit,
                    should_stop=lambda: disconnected,
                )
            except asyncio.CancelledError:
                pass
            except HTTPException as exc:
                await queue.put({"type": "error", "detail": str(exc.detail)})
            except Exception as exc:
                await queue.put({"type": "error", "detail": str(exc)})
            finally:
                await queue.put(None)

        task = asyncio.create_task(_worker())
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)

        async def _event_stream() -> AsyncIterator[str]:
            nonlocal disconnected
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield json.dumps(item) + "\n"
            finally:
                disconnected = True
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _event_stream(),
            media_type="application/x-ndjson",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/sessions/{session_id}/attachments/{attachment_id}")
    async def get_session_attachment(session_id: str, attachment_id: str) -> FileResponse:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        found = resolve_session_attachment_file(Path(session.project_root), attachment_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Attachment not found.")
        file_path, media_type = found
        return FileResponse(path=file_path, media_type=media_type, filename=file_path.name)

    @app.get("/api/sessions/{session_id}/files")
    async def list_session_files_api(
        session_id: str,
        path: str = ".",
        q: str = "",
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        try:
            payload = list_project_files(Path(session.project_root), path, query=q)
            return payload.model_dump(mode="json")
        except WorkspaceViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/sessions/{session_id}/file")
    async def read_session_file(
        session_id: str,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
        full: bool = False,
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        root_dir = Path(session.project_root).resolve()
        raw_target = path.strip()
        if "#" in raw_target and start_line is None:
            raw_target, frag = raw_target.split("#", 1)
            frag_match = re.match(r"L(\d+)(?:-L?(\d+))?", frag)
            if frag_match:
                start_line = int(frag_match.group(1))
                end_line = int(frag_match.group(2) or frag_match.group(1))
        if raw_target.lower().startswith("file:"):
            parsed = urlparse(raw_target)
            fs_path = unquote(parsed.path)
            if os.name == "nt" and len(fs_path) >= 3 and fs_path[0] == "/" and fs_path[2] == ":":
                fs_path = fs_path[1:]
            raw_target = fs_path
        try:
            target = PathJail(root_dir).resolve_path(raw_target)
        except WorkspaceViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"File not found: {raw_target}")

        raw_bytes = target.read_bytes()
        if b"\x00" in raw_bytes[:4096]:
            raise HTTPException(status_code=415, detail="Binary file preview is not supported.")
        max_bytes = 512_000 if full else 300_000
        text_content = raw_bytes[:max_bytes].decode("utf-8", errors="replace").replace("\r\n", "\n")
        all_lines = text_content.splitlines()
        total_lines = len(all_lines)
        if full:
            view_start = 1
            view_end = total_lines
        else:
            view_start = max(1, (start_line - 20) if start_line else 1)
            view_end = min(total_lines, max(view_start + 240, (end_line + 25) if end_line else 240))
        sliced = [
            {"line": idx + 1, "text": all_lines[idx]}
            for idx in range(view_start - 1, view_end)
        ]
        result: dict[str, Any] = {
            "path": target.relative_to(root_dir).as_posix(),
            "abs_path": str(target),
            "total_lines": total_lines,
            "start_line": start_line,
            "end_line": end_line,
            "view_start": view_start,
            "view_end": view_end,
            "truncated": len(raw_bytes) > max_bytes or view_end < total_lines,
            "lines": sliced,
        }
        if full:
            result["content"] = text_content
        return result

    @app.put("/api/sessions/{session_id}/file")
    async def write_session_file(
        session_id: str,
        req: SessionFileWriteRequest,
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        root_dir = Path(session.project_root).resolve()
        try:
            target = PathJail(root_dir).resolve_path(req.path.strip())
        except WorkspaceViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        rel = target.relative_to(root_dir).as_posix()
        if not rel or rel == "." or ".git" in target.relative_to(root_dir).parts:
            raise HTTPException(status_code=403, detail="Cannot write to protected path.")
        if target.is_dir():
            raise HTTPException(status_code=400, detail=f"Target is a directory: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(req.content)
        return {
            "path": rel,
            "abs_path": str(target),
            "size_bytes": target.stat().st_size,
            "total_lines": len(req.content.splitlines()),
        }

    @app.post("/api/sessions/{session_id}/mkdir")
    async def mkdir_session_dir(
        session_id: str,
        req: SessionMkdirRequest,
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        root_dir = Path(session.project_root).resolve()
        try:
            target = PathJail(root_dir).resolve_path(req.path.strip())
        except WorkspaceViolationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        rel = target.relative_to(root_dir).as_posix()
        if not rel or rel == "." or ".git" in target.relative_to(root_dir).parts:
            raise HTTPException(status_code=403, detail="Cannot create protected folder.")
        if target.is_file():
            raise HTTPException(status_code=400, detail=f"A file already exists at {rel}.")
        target.mkdir(parents=True, exist_ok=True)
        return {"path": rel, "abs_path": str(target)}

    # --- Git & GitHub Controls ---

    @app.get("/api/git/auth")
    async def get_git_auth() -> dict[str, bool]:
        return github_auth_status()

    @app.post("/api/git/auth")
    async def set_git_auth(req: GitAuthRequest) -> dict[str, bool]:
        save_github_token(req.token, cfg.home_dir)
        _mark_disk_state()
        return github_auth_status()

    @app.get("/api/sessions/{session_id}/git/status")
    async def session_git_status(session_id: str) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        root_dir = Path(session.project_root)
        if not root_dir.exists():
            return GitStatusInfo(
                is_git_repo=False, repo_root=str(root_dir)
            ).model_dump(mode="json")
        return (await get_git_status(root_dir)).model_dump(mode="json")

    @app.get("/api/sessions/{session_id}/git/log")
    async def session_git_log(
        session_id: str, limit: int = 30, skip: int = 0
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        root_dir = Path(session.project_root)
        if not root_dir.exists():
            return {"commits": [], "has_more": False}
        commits, has_more = await get_git_log(root_dir, limit=limit, skip=skip)
        return {
            "commits": [c.model_dump(mode="json") for c in commits],
            "has_more": has_more,
        }

    @app.get("/api/sessions/{session_id}/git/diff")
    async def session_git_diff(
        session_id: str, path: str, commit_sha: str | None = None
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        try:
            diff = await get_git_file_diff(
                Path(session.project_root), path, commit_sha=commit_sha
            )
            return diff.model_dump(mode="json")
        except GitCommandError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/sessions/{session_id}/git/commits/{sha}")
    async def session_git_commit_detail(session_id: str, sha: str) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        try:
            detail = await get_git_commit_detail(Path(session.project_root), sha)
            return detail.model_dump(mode="json")
        except GitCommandError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/git/clone")
    async def session_git_clone(session_id: str) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        if not session.github_url:
            raise HTTPException(status_code=400, detail="Session has no GitHub URL.")
        try:
            status = await git_clone_repo(
                session.github_url,
                Path(session.project_root),
                branch=session.github_branch,
            )
            init_project_workspace(Path(session.project_root), workspace_mode="git")
            session.github_branch = status.branch
            await db.update_session(session)
            await db.add_session_message(
                SessionMessage(
                    session_id=session_id,
                    role="system",
                    content=f"Cloned {session.github_url} ({status.branch}).",
                )
            )
            return status.model_dump(mode="json")
        except GitCommandError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/git/checkout")
    async def session_git_checkout(
        session_id: str, req: GitCheckoutRequest
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        try:
            status = await git_checkout(
                Path(session.project_root), req.branch, create=req.create
            )
            session.github_branch = status.branch
            await db.update_session(session)
            return status.model_dump(mode="json")
        except GitCommandError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/git/pull")
    async def session_git_pull(session_id: str) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        try:
            msg, status = await git_pull(Path(session.project_root))
            await db.add_session_message(
                SessionMessage(session_id=session_id, role="system", content=f"Git pull: {msg}")
            )
            return {"message": msg, "status": status.model_dump(mode="json")}
        except GitCommandError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/git/commit")
    async def session_git_commit(
        session_id: str, req: GitCommitRequest
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        try:
            msg, status = await git_commit(Path(session.project_root), req.message)
            await db.add_session_message(
                SessionMessage(
                    session_id=session_id,
                    role="system",
                    content=f"Committed: {req.message}",
                )
            )
            return {"message": msg, "status": status.model_dump(mode="json")}
        except GitCommandError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/git/push")
    async def session_git_push(
        session_id: str, req: GitPushRequest | None = None
    ) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        try:
            msg, status = await git_push(
                Path(session.project_root),
                branch=req.branch if req else None,
            )
            await db.add_session_message(
                SessionMessage(
                    session_id=session_id,
                    role="system",
                    content=f"Pushed {status.branch} to origin.",
                )
            )
            return {"message": msg, "status": status.model_dump(mode="json")}
        except GitCommandError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Task Runs, Proposals, Agents & Memory ---

    @app.get("/api/runs")
    async def list_runs(limit: int = 50) -> list[dict[str, Any]]:
        runs = await db.list_task_runs(limit=limit)
        return [run.model_dump(mode="json") for run in runs]

    @app.post("/api/runs")
    async def start_run(req: StartRunRequest) -> dict[str, Any]:
        if not req.goal.strip():
            raise HTTPException(status_code=400, detail="Goal cannot be empty.")
        run_id = new_id("run")
        target_root = Path(req.project_root).resolve() if req.project_root else base_project_dir
        target_root.mkdir(parents=True, exist_ok=True)
        _spawn_run(
            run_id=run_id,
            goal=req.goal.strip(),
            project_root=target_root,
            domain=req.domain,
            autonomy=req.autonomy,
            budget_usd=req.budget_usd,
            session_id=req.session_id,
            focus_file=req.focus_file,
        )
        await asyncio.sleep(0.02)
        return {"task_run_id": run_id, "project_root": str(target_root), "status": "started"}

    @app.get("/api/runs/{run_id}")
    async def get_run_detail(run_id: str) -> dict[str, Any]:
        return await _build_run_detail(run_id)

    @app.get("/api/runs/{run_id}/dag")
    async def get_run_dag(run_id: str) -> dict[str, Any]:
        run = await db.get_task_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        nodes = await db.list_task_nodes(run_id)
        edges = [{"from": dep, "to": n.node_id} for n in nodes for dep in n.depends_on]
        return {"nodes": [n.model_dump(mode="json") for n in nodes], "edges": edges}

    @app.get("/api/runs/{run_id}/cognition")
    async def get_run_cognition(run_id: str) -> list[dict[str, Any]]:
        states = await db.list_cognitive_states(run_id)
        return [s.model_dump(mode="json") for s in states]

    @app.get("/api/runs/{run_id}/events")
    async def list_run_events(
        run_id: str,
        after_event_id: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        run = await db.get_task_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        capped_limit = max(1, min(1000, limit))
        events = await db.list_events(
            run_id,
            limit=capped_limit,
            after_event_id=after_event_id,
        )
        return {
            "task_run_id": run_id,
            "events": [e.model_dump(mode="json") for e in events],
            "next_cursor": events[-1].event_id if events else after_event_id,
            "has_more": len(events) >= capped_limit,
        }

    @app.get("/api/runs/{run_id}/export")
    async def export_run_bundle(
        run_id: str,
        export_format: Annotated[str, Query(alias="format")] = "md",
    ) -> Response:
        fmt = export_format.strip().lower()
        if fmt not in {"md", "markdown", "json"}:
            raise HTTPException(
                status_code=400, detail="Unsupported export format. Use 'md' or 'json'."
            )
        detail = await _build_run_detail(run_id)
        if fmt == "json":
            return JSONResponse(
                content=detail,
                headers={
                    "Content-Disposition": f'attachment; filename="orriven-run-{run_id}.json"'
                },
            )
        md_text = _format_run_export_markdown(detail)
        return Response(
            content=md_text,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="orriven-run-{run_id}.md"'
            },
        )

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel_run(run_id: str) -> dict[str, str]:
        ctrl = orchestrator.active_runs.get(run_id)
        if ctrl is None:
            raise HTTPException(status_code=404, detail="Run is not currently active.")
        ctrl.cancelled = True
        return {"status": "cancelling"}

    @app.post("/api/runs/{run_id}/retry-failed")
    async def retry_failed_run(run_id: str) -> dict[str, Any]:
        try:
            (
                resumed_run,
                cloned_nodes,
                preserved_ids,
                outcomes,
                retried_cnt,
                preserved_cnt,
            ) = await orchestrator.prepare_retry_failed_nodes(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        _spawn_run(
            run_id=resumed_run.task_run_id,
            goal=resumed_run.goal,
            project_root=Path(resumed_run.project_root),
            domain=resumed_run.domain,
            autonomy=resumed_run.autonomy,
            budget_usd=resumed_run.budget_usd,
            session_id=resumed_run.session_id,
            focus_file=None,
            seed_nodes=cloned_nodes,
            seed_completed_ids=preserved_ids,
            seed_outcomes=outcomes,
        )
        await asyncio.sleep(0.02)
        return {
            "task_run_id": resumed_run.task_run_id,
            "resumed_from": run_id,
            "retried_nodes": retried_cnt,
            "preserved_nodes": preserved_cnt,
            "status": "started",
        }

    @app.post("/api/runs/{run_id}/neuro")
    async def update_neuro(run_id: str, req: NeuroUpdateRequest) -> dict[str, Any]:
        run = await db.get_task_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        scope = (
            req.target_scope if req.target_scope in ("global", "group", "instance") else "global"
        )
        signal = NeuroControlSignal(
            target_scope=scope,  # type: ignore[arg-type]
            target_id=req.target_id,
            exploration_gain=max(0.0, min(1.0, req.exploration_gain)),
            precision_rigor=max(0.0, min(1.0, req.precision_rigor)),
            attention_priority=max(0.0, min(1.0, req.attention_priority)),
            inhibitory_damping=max(0.0, min(1.0, req.inhibitory_damping)),
            directive_note=req.directive_note,
        )
        await orchestrator.apply_neuro_signal(run_id, signal)
        return signal.model_dump(mode="json")

    @app.post("/api/runs/{run_id}/feedback")
    async def submit_feedback(run_id: str, req: FeedbackRequest) -> dict[str, Any]:
        updated = await orchestrator.apply_human_feedback(
            task_run_id=run_id, eval_id=req.eval_id, human_score=req.human_score
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Evaluation record not found.")
        return updated.model_dump(mode="json")

    @app.get("/api/runs/{run_id}/reassignments")
    async def list_reassignments(run_id: str) -> list[dict[str, Any]]:
        items = await db.list_reassignments(run_id)
        return [r.model_dump(mode="json") for r in items]

    @app.post("/api/reassignments/{request_id}/decide")
    async def decide_reassignment(
        request_id: str, body: ReassignmentDecisionRequest
    ) -> dict[str, Any]:
        req = await db.get_reassignment(request_id)
        if req is None:
            raise HTTPException(status_code=404, detail="Reassignment request not found.")
        req.status = "approved" if body.approved else "denied"
        await db.upsert_reassignment(req)
        return req.model_dump(mode="json")

    @app.get("/api/proposals")
    async def list_proposals(run_id: str | None = None) -> list[dict[str, Any]]:
        items = await db.list_proposals(task_run_id=run_id)
        return [p.model_dump(mode="json") for p in items]

    @app.post("/api/proposals/{proposal_id}/approve")
    async def approve_proposal(
        proposal_id: str, body: ProposalDecisionRequest | None = None
    ) -> dict[str, Any]:
        prop = await db.get_proposal(proposal_id)
        if prop is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        notes = body.notes if body else None
        ctrl = orchestrator.active_runs.get(prop.task_run_id)
        if ctrl:
            ctrl.decide_proposal(proposal_id, approved=True, notes=notes)
        prop.status = "approved"
        prop.reviewer_notes = notes
        await db.upsert_proposal(prop)
        return prop.model_dump(mode="json")

    @app.post("/api/proposals/{proposal_id}/reject")
    async def reject_proposal(
        proposal_id: str, body: ProposalDecisionRequest | None = None
    ) -> dict[str, Any]:
        prop = await db.get_proposal(proposal_id)
        if prop is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        notes = body.notes if body else "Changes requested"
        ctrl = orchestrator.active_runs.get(prop.task_run_id)
        if ctrl and ctrl.decide_proposal(proposal_id, approved=False, notes=notes):
            prop.status = "changes_requested"
        else:
            prop.status = "rejected"
        prop.reviewer_notes = notes
        await db.upsert_proposal(prop)
        return prop.model_dump(mode="json")

    @app.post("/api/proposals/{proposal_id}/revert")
    async def revert_proposal_patch(
        proposal_id: str, body: ProposalDecisionRequest | None = None
    ) -> dict[str, Any]:
        prop = await db.get_proposal(proposal_id)
        if prop is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop.status not in {"merged", "approved"}:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot revert proposal in status '{prop.status}'.",
            )
        run = await db.get_task_run(prop.task_run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Associated task run not found.")
        try:
            reverted_files = await git_revert_patch(
                Path(run.project_root), prop.patch_text
            )
        except (GitCommandError, WorkspaceViolationError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        prop.status = "reverted"
        prop.reviewer_notes = (
            body.notes
            if body and body.notes
            else f"Reverted patch ({', '.join(reverted_files)})"
        )
        prop.updated_at = utc_now()
        await db.upsert_proposal(prop)
        await bus.publish(
            OrrivenEvent(
                task_run_id=prop.task_run_id,
                event_type="log_line",
                source_id="human",
                summary=(
                    f"Reverted proposal {prop.proposal_id}: "
                    f"{', '.join(reverted_files) or 'patch'}"
                ),
            )
        )
        return prop.model_dump(mode="json")

    @app.get("/api/agents")
    async def list_agents(include_retired: bool = False) -> list[dict[str, Any]]:
        blueprints = await db.list_blueprints(include_destructed=include_retired)
        return [bp.model_dump(mode="json") for bp in blueprints]

    @app.post("/api/agents/{blueprint_id}/pin")
    async def pin_agent(blueprint_id: str) -> dict[str, Any]:
        bp = await db.get_blueprint(blueprint_id)
        if bp is None:
            raise HTTPException(status_code=404, detail="Agent blueprint not found.")
        bp.pinned = not bp.pinned
        bp.updated_at = utc_now()
        await db.upsert_blueprint(bp)
        return bp.model_dump(mode="json")

    @app.post("/api/agents/{blueprint_id}/retire")
    async def retire_agent(blueprint_id: str) -> dict[str, Any]:
        bp = await db.get_blueprint(blueprint_id)
        if bp is None:
            raise HTTPException(status_code=404, detail="Agent blueprint not found.")
        bp.lifecycle_state = "destructed"
        bp.updated_at = utc_now()
        await db.upsert_blueprint(bp)
        return bp.model_dump(mode="json")

    async def _resolve_skill_root(session_id: str | None) -> Path:
        if session_id:
            ses = await db.get_session(session_id)
            if ses is not None:
                return Path(ses.project_root).resolve()
        return base_project_dir

    @app.get("/api/skills")
    async def list_skills_api(
        session_id: str | None = None,
        domain: str | None = None,
    ) -> dict[str, Any]:
        root = await _resolve_skill_root(session_id)
        skills = orchestrator.skills.list_skills(project_root=root, include_disabled=True)
        if domain and domain.strip().lower() not in ("", "all"):
            dom = domain.strip().lower()
            skills = [s for s in skills if dom in s.domains]
        stack = detect_workspace_stack(root)
        return {
            "skills": [s.model_dump(mode="json") for s in skills],
            "stack": stack.model_dump(mode="json"),
            "user_skills_dir": str(orchestrator.skills.user_skills_dir),
            "workspace_skills_dir": str(root / ".orriven" / "skills"),
        }

    @app.get("/api/skills/{skill_id}")
    async def get_skill_api(
        skill_id: str, session_id: str | None = None
    ) -> dict[str, Any]:
        root = await _resolve_skill_root(session_id)
        spec = orchestrator.skills.get_skill(skill_id, project_root=root)
        if spec is None:
            raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")
        return spec.model_dump(mode="json")

    @app.post("/api/skills")
    async def upsert_skill_api(req: SkillUpsertRequest) -> dict[str, Any]:
        root = await _resolve_skill_root(req.session_id)
        try:
            clean_id = validate_skill_id(req.skill_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not req.name.strip():
            raise HTTPException(status_code=400, detail="Skill name cannot be empty.")
        spec = SkillSpec(
            skill_id=clean_id,
            name=req.name.strip(),
            description=req.description.strip() or req.name.strip(),
            domains=[d.strip().lower() for d in req.domains if d.strip()] or ["general"],
            categories=[c.strip().lower() for c in req.categories if c.strip()],
            tags=[t.strip().lower() for t in req.tags if t.strip()],
            priority=req.priority,
            enabled=req.enabled,
            planner_guidance=[x.strip() for x in req.planner_guidance if x.strip()],
            craft_principles=[x.strip() for x in req.craft_principles if x.strip()],
            anti_slop_rules=[x.strip() for x in req.anti_slop_rules if x.strip()],
            verification_checklist=[
                x.strip() for x in req.verification_checklist if x.strip()
            ],
            body=req.body.strip(),
        )
        saved = orchestrator.skills.save_custom_skill(
            spec, scope=req.scope, project_root=root
        )
        return saved.model_dump(mode="json")

    @app.patch("/api/skills/{skill_id}")
    async def patch_skill_api(
        skill_id: str, req: SkillPatchRequest
    ) -> dict[str, Any]:
        root = await _resolve_skill_root(req.session_id)
        existing = orchestrator.skills.get_skill(skill_id, project_root=root)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")
        updates = req.model_dump(exclude_none=True)
        scope_override = updates.pop("scope", None)
        updates.pop("session_id", None)
        if set(updates.keys()) == {"enabled"} or not updates:
            if req.enabled is not None:
                orchestrator.skills.set_enabled(
                    existing.skill_id, req.enabled, project_root=root
                )
            refreshed = orchestrator.skills.get_skill(existing.skill_id, project_root=root)
            return (refreshed or existing).model_dump(mode="json")
        # Any field customization creates/updates a custom SKILL.md override
        target_scope: Literal["user", "workspace"] = (
            scope_override
            if scope_override in ("user", "workspace")
            else ("workspace" if existing.source == "workspace" else "user")
        )
        merged = existing.model_copy(update=updates)
        saved = orchestrator.skills.save_custom_skill(
            merged, scope=target_scope, project_root=root
        )
        return saved.model_dump(mode="json")

    @app.delete("/api/skills/{skill_id}")
    async def delete_skill_api(
        skill_id: str, session_id: str | None = None
    ) -> dict[str, str]:
        root = await _resolve_skill_root(session_id)
        try:
            removed = orchestrator.skills.delete_custom_skill(
                skill_id, project_root=root
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")
        return {"status": "deleted", "skill_id": skill_id}

    @app.get("/api/memory")
    @app.get("/api/memory/search")
    async def search_memory(q: str = "", domain: str | None = None) -> dict[str, Any]:
        recipes = (
            await db.search_recipes_fts(q, limit=30)
            if q.strip()
            else await db.list_recipes(domain=domain, limit=30)
        )
        episodes = await db.list_episodes(domain=domain, limit=30)
        antipatterns = await db.list_antipatterns(domain=domain, limit=30)
        return {
            "recipes": [r.model_dump(mode="json") for r in recipes],
            "episodes": [e.model_dump(mode="json") for e in episodes],
            "antipatterns": [a.model_dump(mode="json") for a in antipatterns],
        }

    @app.patch("/api/memory/recipes/{recipe_id}")
    async def update_memory_recipe(
        recipe_id: str, req: RecipeUpdateRequest
    ) -> dict[str, Any]:
        payload = req.model_dump(exclude_none=True)
        for str_key in ("title", "domain", "category", "trigger_pattern"):
            if str_key in payload:
                cleaned = str(payload[str_key]).strip()
                if not cleaned:
                    raise HTTPException(
                        status_code=400, detail=f"{str_key} cannot be empty."
                    )
                payload[str_key] = cleaned
        updated = await db.update_recipe(recipe_id, **payload)
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Recipe not found: {recipe_id}")
        return updated.model_dump(mode="json")

    @app.delete("/api/memory/recipes/{recipe_id}")
    async def delete_memory_recipe(recipe_id: str) -> dict[str, str]:
        removed = await db.delete_recipe(recipe_id)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Recipe not found: {recipe_id}")
        return {"status": "deleted", "recipe_id": recipe_id}

    @app.post("/api/memory/antipatterns")
    async def create_memory_antipattern(
        req: AntiPatternCreateRequest,
    ) -> dict[str, Any]:
        title = req.title.strip()
        rule = req.avoidance_rule.strip()
        if not title or not rule:
            raise HTTPException(
                status_code=400,
                detail="Both title and avoidance_rule are required.",
            )
        anti = AntiPatternRecord(
            domain=req.domain.strip() or "general",
            category=req.category.strip() or "general",
            title=title,
            avoidance_rule=rule,
            failure_tags=[t.strip() for t in req.failure_tags if t.strip()],
        )
        await db.upsert_antipattern(anti)
        return anti.model_dump(mode="json")

    @app.patch("/api/memory/antipatterns/{antipattern_id}")
    async def update_memory_antipattern(
        antipattern_id: str, req: AntiPatternUpdateRequest
    ) -> dict[str, Any]:
        payload = req.model_dump(exclude_none=True)
        for str_key in ("title", "domain", "category", "avoidance_rule"):
            if str_key in payload:
                cleaned = str(payload[str_key]).strip()
                if not cleaned:
                    raise HTTPException(
                        status_code=400, detail=f"{str_key} cannot be empty."
                    )
                payload[str_key] = cleaned
        updated = await db.update_antipattern(antipattern_id, **payload)
        if updated is None:
            raise HTTPException(
                status_code=404, detail=f"Antipattern not found: {antipattern_id}"
            )
        return updated.model_dump(mode="json")

    @app.delete("/api/memory/antipatterns/{antipattern_id}")
    async def delete_memory_antipattern(antipattern_id: str) -> dict[str, str]:
        removed = await db.delete_antipattern(antipattern_id)
        if not removed:
            raise HTTPException(
                status_code=404, detail=f"Antipattern not found: {antipattern_id}"
            )
        return {"status": "deleted", "antipattern_id": antipattern_id}

    # --- Chat Memory Compaction, Token Telemetry & Model Benchmarking ---

    @app.post("/api/sessions/{session_id}/compact")
    async def compact_session(
        session_id: str, req: CompactSessionRequest | None = None
    ) -> dict[str, Any]:
        _sync_cfg_from_disk()
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        history = await db.list_session_messages(session_id)
        force = req.force if req is not None else True
        outcome = await compact_session_history(
            history,
            orchestrator.llm,
            session_id=session_id,
            db=db,
            model=cfg.llm.architect.model,
            force=force,
        )
        memory_status = compute_session_memory_status(
            outcome.messages, cfg.llm.architect.model
        )
        return {
            "compacted": outcome.compacted,
            "compacted_count": outcome.compacted_count,
            "tokens_before": outcome.tokens_before,
            "tokens_after": outcome.tokens_after,
            "used_fallback": outcome.used_fallback,
            "messages": [m.model_dump(mode="json") for m in outcome.messages],
            "memory_status": memory_status,
            "session_usage": await db.get_session_usage(session_id),
        }

    @app.get("/api/sessions/{session_id}/export")
    async def export_session_bundle(
        session_id: str,
        export_format: Annotated[str, Query(alias="format")] = "md",
    ) -> Response:
        fmt = export_format.strip().lower()
        if fmt not in {"md", "markdown", "json"}:
            raise HTTPException(
                status_code=400, detail="Unsupported export format. Use 'md' or 'json'."
            )
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        messages = await db.list_session_messages(session_id)
        runs = await db.list_session_runs(session_id, limit=25)
        usage = await db.get_session_usage(session_id)
        ses_dict = session.model_dump(mode="json")
        run_dicts = [r.model_dump(mode="json") for r in runs]
        msg_dicts = [m.model_dump(mode="json") for m in messages]
        if fmt == "json":
            return JSONResponse(
                content={
                    "session": ses_dict,
                    "session_usage": usage,
                    "runs": run_dicts,
                    "messages": msg_dicts,
                },
                headers={
                    "Content-Disposition": (
                        f'attachment; filename="orriven-session-{session_id}.json"'
                    )
                },
            )
        md_text = _format_session_export_markdown(ses_dict, usage, run_dicts, msg_dicts)
        return Response(
            content=md_text,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="orriven-session-{session_id}.md"'
                )
            },
        )

    @app.get("/api/usage/overview")
    async def get_usage_overview(days: int = 30) -> dict[str, Any]:
        return await db.get_usage_overview(days=max(1, min(days, 365)))

    @app.get("/api/usage/models")
    async def get_model_usage(days: int = 30) -> dict[str, Any]:
        return {
            "days": days,
            "models": await db.get_model_usage_stats(days=max(1, min(days, 365))),
        }

    @app.get("/api/usage/session/{session_id}")
    async def get_session_usage_endpoint(session_id: str) -> dict[str, Any]:
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        messages = await db.list_session_messages(session_id)
        summary = await db.get_session_usage(session_id)
        recent_requests = await db.list_llm_requests(session_id=session_id, limit=50)
        memory_status = compute_session_memory_status(
            messages, cfg.llm.architect.model
        )
        return {
            **summary,
            "memory_status": memory_status,
            "recent_requests": recent_requests,
        }

    @app.get("/api/usage/runs/{run_id}")
    async def get_run_usage_endpoint(run_id: str) -> dict[str, Any]:
        run = await db.get_task_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        requests = await db.list_llm_requests(task_run_id=run_id, limit=100)
        return {
            "task_run_id": run_id,
            "total_tokens": run.total_tokens,
            "spent_usd": run.spent_usd,
            "requests": requests,
        }

    @app.get("/api/benchmark")
    async def list_benchmarks() -> dict[str, Any]:
        _sync_cfg_from_disk()
        return {
            "default_models": default_benchmark_models(cfg.llm),
            "recent": await db.list_benchmark_runs(limit=20),
        }

    @app.post("/api/benchmark")
    async def run_benchmark_endpoint(req: BenchmarkRequest) -> dict[str, Any]:
        _sync_cfg_from_disk()
        if not req.prompt.strip():
            raise HTTPException(status_code=400, detail="Benchmark prompt cannot be empty.")
        record = await benchmark_models(
            prompt=req.prompt.strip(),
            models=req.models,
            llm_settings=cfg.llm,
            llm_router=orchestrator.llm,
            db=db,
            system_prompt=req.system_prompt,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            expected_substring=req.expected_substring,
        )
        return record.model_dump(mode="json")

    @app.get("/api/browser/state")
    async def get_browser_state_api() -> dict[str, Any]:
        return orchestrator.get_browser_state()

    @app.post("/api/browser/windows/{window_id}/lock")
    async def lock_browser_window_api(
        window_id: str, req: BrowserLockRequest
    ) -> dict[str, Any]:
        updated = await orchestrator.set_browser_window_lock(
            window_id, locked=req.locked, mode=req.mode
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Browser window not found: {window_id}")
        return updated

    @app.post("/api/browser/unlock-all")
    async def unlock_all_browser_windows_api() -> dict[str, int]:
        count = await orchestrator.unlock_all_browser_windows()
        return {"unlocked": count}

    @app.post("/api/browser/windows/{window_id}/focus")
    async def focus_browser_window_api(window_id: str) -> dict[str, Any]:
        focused = await orchestrator.focus_browser_window(window_id)
        if focused is None:
            raise HTTPException(status_code=404, detail=f"Browser window not found: {window_id}")
        return focused

    @app.post("/api/browser/tile")
    async def tile_browser_windows_api() -> dict[str, Any]:
        arranged = await orchestrator.tile_browser_windows()
        return {"windows": arranged}

    @app.post("/api/browser/windows/{window_id}/close")
    async def close_browser_window_api(window_id: str) -> dict[str, str]:
        closed = await orchestrator.close_browser_window(window_id)
        if not closed:
            raise HTTPException(status_code=404, detail=f"Browser window not found: {window_id}")
        return {"status": "closed", "window_id": window_id}

    @app.websocket("/ws/runs/{run_id}")
    async def run_stream(websocket: WebSocket, run_id: str) -> None:
        await websocket.accept()
        queue = bus.open_stream(run_id)
        try:
            while True:
                event = await queue.get()
                await websocket.send_json(event.model_dump(mode="json"))
        except WebSocketDisconnect:
            pass
        finally:
            bus.close_stream(run_id, queue)

    dist = web_dist_dir or _default_web_dist_dir()
    if dist.is_dir():

        class _NoCacheHtmlStaticFiles(StaticFiles):
            """Prevent stale browser-cached index.html after CLI/package rebuilds."""

            def file_response(
                self,
                full_path: os.PathLike[str] | str,
                stat_result: os.stat_result,
                scope: Any,
                status_code: int = 200,
            ) -> Response:
                if str(full_path).lower().endswith(".html"):
                    resp = FileResponse(
                        full_path, status_code=status_code, stat_result=stat_result
                    )
                    resp.headers["Cache-Control"] = "no-store, max-age=0"
                    return resp
                return super().file_response(
                    full_path, stat_result, scope, status_code=status_code
                )

        app.mount(
            "/",
            _NoCacheHtmlStaticFiles(directory=str(dist), html=True),
            name="workbench",
        )

    return app
