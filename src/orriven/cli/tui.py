"""Orriven v2 interactive Terminal Workbench UI inspired by Kilo & OpenClaw."""

from __future__ import annotations

import asyncio
import contextlib
import os
import threading
import webbrowser
from pathlib import Path
from typing import Any, ClassVar

import uvicorn
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Button,
    ContentSwitcher,
    DataTable,
    Input,
    Label,
    OptionList,
    ProgressBar,
    RichLog,
    Static,
    Switch,
)
from textual.widgets.option_list import Option

from orriven import __version__
from orriven.cli.markup import render_chat_markup
from orriven.cli.theme import (
    COBALT,
    EMBER,
    EMBER_BRIGHT,
    EMERALD,
    HAIRLINE,
    MUTED,
    ROSE,
    TEAL,
    is_cli_simulation_request,
    make_brand_text,
    make_cli_simulation_notice,
    web_workbench_url,
)
from orriven.cli.tui_widgets import (
    ORRIVEN_DAYLIGHT_THEME,
    ORRIVEN_OBSIDIAN_THEME,
    TUI_CSS,
    ModelPickerModal,
    NewSessionModal,
    SetupWizardModal,
    apply_profile_switches,
)
from orriven.core.compactor import (
    compact_session_history,
    compute_session_memory_status,
)
from orriven.core.config import (
    AutonomyMode,
    OrrivenSettings,
    PermissionProfileId,
    apply_initial_setup,
    detect_configured_providers,
    infer_permission_profile,
    is_llm_ready,
    is_onboarding_needed,
    load_settings,
    save_settings_toml,
)
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.models import ChatAttachment, Session, SessionMessage, new_id
from orriven.core.orchestrator import Orchestrator
from orriven.db.database import Database
from orriven.llm.router import LLMRouter
from orriven.server.app import create_app
from orriven.tools.attachments import AttachmentUploadInput, ingest_session_attachments
from orriven.tools.benchmark import benchmark_models
from orriven.tools.executor import ToolExecutor
from orriven.tools.mcp_bridge import discover_mcp_servers

SLASH_COMMANDS: list[tuple[str, str]] = [
    ("/setup", "Guided permissions, providers & security setup (F2)"),
    ("/connect", "Connect API key & choose provider model (Ctrl+M)"),
    ("/models", "Switch architect/specialist/fast models (Ctrl+M)"),
    ("/new", "New session linked to a folder or GitHub repo (Ctrl+N)"),
    ("/folder", "Relink current session to another directory"),
    ("/attach", "Stage an image or document (or use @path) for next turn"),
    ("/usage", "Show token, cost, context memory & per-model usage"),
    ("/compact", "Summarize & compact older chat memory into summary"),
    ("/benchmark", "Test & compare models side-by-side (/benchmark [-m a,b] prompt)"),
    ("/autonomy", "Cycle or set autonomy: auto | guarded | copilot"),
    ("/profile", "Switch security profile: full | coding | strict"),
    ("/details", "Toggle verbose tool & telemetry trace stream"),
    ("/theme", "Toggle Obsidian Dark / Daylight Light theme (Ctrl+T)"),
    ("/status", "Show diagnostics, providers & MCP status inline"),
    ("/ui", "Launch Web Workbench & Simulation Lab in browser"),
    ("/sim", "Simulations run in Web Workbench only — opens link info"),
    ("/clear", "Reset stream view to splash"),
    ("/help", "Show all shortcuts and commands"),
    ("/exit", "Exit Orriven"),
]


class OrrivenTUI(App[None]):
    """Minimal, high-craft interactive terminal workbench for Orriven."""

    CSS = TUI_CSS
    TITLE = "Orriven Terminal Workbench"

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+1", "view_workspace", "Workspace", priority=True),
        Binding("ctrl+2", "view_controls", "Controls", priority=True),
        Binding("ctrl+3", "view_inspect", "Inspect", priority=True),
        Binding("ctrl+n", "new_session", "New Session", priority=True),
        Binding("ctrl+m", "open_models", "Models", priority=True),
        Binding("ctrl+b", "toggle_sidebar", "Sidebar", priority=True),
        Binding("f2", "open_setup", "Setup", priority=True),
        Binding("ctrl+t", "toggle_theme", "Theme", priority=True),
        Binding("ctrl+x", "stop_run", "Stop Run", priority=True),
        Binding("ctrl+l", "clear_log", "Clear", priority=True),
        Binding("ctrl+q", "quit_app", "Quit", priority=True),
    ]

    def __init__(
        self,
        *,
        project_root: Path | None = None,
        session_id: str | None = None,
        open_setup: bool = False,
        skip_auto_onboarding: bool = False,
        llm_router: LLMRouter | None = None,
    ) -> None:
        super().__init__()
        self._initial_project = (project_root or Path.cwd()).resolve()
        self._initial_session_id = session_id
        self._open_setup = open_setup
        self._skip_auto_onboarding = skip_auto_onboarding
        self._injected_llm = llm_router

        self.settings: OrrivenSettings = load_settings()
        self.db: Database | None = None
        self.event_bus = EventBus()
        self.orchestrator: Orchestrator | None = None

        self.sessions: list[Session] = []
        self.active_session: Session | None = None
        self.active_run_id: str | None = None
        self._busy = False
        self._ui_started = False
        self._verbose_details = True
        self._controls_profile: PermissionProfileId = "full"
        self._controls_autonomy: AutonomyMode = "auto"
        self._proposal_ids: list[str] = []
        self._live_agents: dict[str, str] = {}
        self._pending_attachments: list[AttachmentUploadInput] = []
        self._session_tokens: int = 0
        self._session_cost_usd: float = 0.0
        self._session_ctx_tokens: int = 0
        self._session_ctx_threshold: int = 10_000
        self._session_ctx_pct: float = 0.0

    def compose(self) -> ComposeResult:
        with Horizontal(id="top-bar"):
            yield Static("◈ orriven", id="brand-badge")
            yield Static("workspace", id="session-summary")
            with Horizontal(id="nav-pills"):
                yield Button("Workspace", id="nav-workspace", classes="chip-active")
                yield Button("Controls", id="nav-controls", classes="ghost")
                yield Button("Inspect", id="nav-inspect", classes="ghost")
            yield Static("", id="telemetry-pills")

        with Horizontal(id="workspace-body"):
            with Vertical(id="sidebar"):
                with Horizontal(id="rail-sessions-hdr"):
                    yield Static("SESSIONS", id="rail-sessions-label")
                    yield Button("+ new", id="btn-new-ses", classes="teal")
                yield VerticalScroll(id="session-list")

                with Vertical(classes="rail-divider-block"):
                    yield Static("WORKSPACE", classes="rail-heading")
                    yield Static("", id="rail-context-box")

                with Vertical(classes="rail-divider-block"):
                    yield Static("AGENTS", classes="rail-heading")
                    yield Static("idle — ready for run", id="live-telemetry-box")

                with Horizontal(id="rail-quick-actions"):
                    yield Button("setup", id="btn-open-setup", classes="ghost")
                    yield Button("models", id="btn-open-models", classes="ghost")
                    yield Button("web ui", id="btn-launch-web", classes="ghost")

            with ContentSwitcher(initial="view-workspace", id="view-switcher"):
                with Vertical(id="view-workspace"):
                    with Vertical(id="home-hero"), Vertical(id="hero-card"):
                        yield Static("", id="hero-logo")
                        yield Static("", id="hero-meta")
                        yield Static(
                            "[#e07038]▸[/#e07038] [b]/setup[/b]     permissions & keys      "
                            "[#2ec4b6]▸[/#2ec4b6] [b]/new[/b]       new folder session\n"
                            "[#e07038]▸[/#e07038] [b]/models[/b]    switch provider/model   "
                            "[#2ec4b6]▸[/#2ec4b6] [b]/folder[/b]    relink directory\n"
                            "[#e07038]▸[/#e07038] [b]!shell[/b]     run host command        "
                            "[#2ec4b6]▸[/#2ec4b6] [b]/ui[/b]        web workbench & sim\n"
                            "[#e07038]▸[/#e07038] [b]@file[/b]      reference file path     "
                            "[#2ec4b6]▸[/#2ec4b6] [b]/help[/b]      commands & hotkeys",
                            id="hero-hints",
                        )

                    yield RichLog(id="chat-log", wrap=True, markup=True, auto_scroll=True)
                    yield OptionList(id="slash-popover")

                    with Vertical(id="composer-wrap"):
                        with Horizontal(id="live-status-strip"):
                            yield Static("", id="live-status-text")
                            yield ProgressBar(
                                total=None,
                                show_eta=False,
                                show_percentage=False,
                                id="live-progress",
                            )
                        with Vertical(id="composer-card"):
                            with Horizontal(id="composer-row"):
                                yield Static("›", id="prompt-chevron")
                                yield Input(
                                    placeholder=(
                                        "Ask anything, run a task, or type /..."
                                    ),
                                    id="prompt-input",
                                )
                            with Horizontal(id="composer-meta-row"):
                                yield Static("", id="composer-meta-left")
                                with Horizontal(id="composer-actions"):
                                    yield Button(
                                        "auto ▾",
                                        id="btn-cycle-autonomy",
                                        tooltip=(
                                            "Switch execution autonomy: auto · guarded · copilot"
                                        ),
                                    )
                                    yield Button("send ↵", id="btn-send", classes="accent")
                                    yield Button("stop", id="btn-stop", classes="danger")

                with Vertical(id="view-controls", classes="page-shell"):
                    with VerticalScroll(classes="page-scroll"):
                        with Vertical(classes="page-section"):
                            yield Static("Permission Profile", classes="section-title")
                            with Horizontal(classes="inline-row"):
                                yield Button("full", id="prof-full", classes="ghost")
                                yield Button("coding", id="prof-coding", classes="ghost")
                                yield Button("strict", id="prof-strict", classes="ghost")
                                yield Button("custom", id="prof-custom", classes="ghost")
                            with Horizontal(classes="switch-row"):
                                yield Label("Docker Container Isolation", classes="switch-label")
                                yield Switch(value=False, id="ctrl-docker")
                            with Horizontal(classes="switch-row"):
                                yield Label("Host PC Inspect & Search", classes="switch-label")
                                yield Switch(value=True, id="ctrl-pc-access")
                            with Horizontal(classes="switch-row"):
                                yield Label("Host Commands & App Launch", classes="switch-label")
                                yield Switch(value=True, id="ctrl-pc-exec")
                            with Horizontal(classes="switch-row"):
                                yield Label("Desktop GUI Control", classes="switch-label")
                                yield Switch(value=True, id="ctrl-pc-desktop")
                            with Horizontal(classes="switch-row"):
                                yield Label("Collaborative Browser Tabs", classes="switch-label")
                                yield Switch(value=True, id="ctrl-browser")
                            with Horizontal(classes="switch-row"):
                                yield Label("MCP Tool Servers", classes="switch-label")
                                yield Switch(value=True, id="ctrl-mcp")

                        with Vertical(classes="page-section"):
                            yield Static("Execution Autonomy & Budget", classes="section-title")
                            with Horizontal(classes="inline-row"):
                                yield Button("auto", id="auto-auto", classes="ghost")
                                yield Button("guarded", id="auto-guarded", classes="ghost")
                                yield Button("copilot", id="auto-copilot", classes="ghost")
                            yield Label("Default Budget USD", classes="field-label")
                            yield Input(value="5.0", id="ctrl-budget")

                    with Horizontal(classes="page-footer-bar"):
                        yield Button("Save Controls", id="ctrl-save", classes="accent")
                        yield Button(
                            "Providers & Models (^M)", id="ctrl-models-btn", classes="teal"
                        )
                        yield Button("Guided Setup (F2)", id="ctrl-wizard-btn", classes="ghost")

                with Vertical(id="view-inspect", classes="page-shell"):
                    with VerticalScroll(classes="page-scroll"):
                        with Vertical(classes="page-section"):
                            yield Static("Recent Task Runs", classes="section-title")
                            yield DataTable(id="runs-table", classes="inspect-table")
                        with Vertical(classes="page-section"):
                            yield Static("Saved Agent Blueprints", classes="section-title")
                            yield DataTable(id="agents-table", classes="inspect-table")
                            yield Static(
                                "Select an agent to inspect.",
                                id="agent-inspect-detail",
                            )
                        with Vertical(classes="page-section"):
                            yield Static("Per-Model Token & Latency Usage", classes="section-title")
                            yield DataTable(id="usage-table", classes="inspect-table")
                        with Vertical(classes="page-section"):
                            yield Static("Pending Change Proposals", classes="section-title")
                            yield DataTable(id="proposals-table", classes="inspect-table")

                    with Horizontal(classes="page-footer-bar"):
                        yield Button("✓ Approve Proposal", id="prop-approve", classes="teal")
                        yield Button("× Reject Proposal", id="prop-reject", classes="danger")
                        yield Button("↻ Refresh", id="inspect-refresh", classes="ghost")

        yield Static(
            "  ^n session   ^m models   ^b rail   ^1/2/3 view   f2 setup   "
            "^t theme   ^p palette   ^q quit",
            id="keyhint-bar",
        )

    async def on_mount(self) -> None:
        self.register_theme(ORRIVEN_OBSIDIAN_THEME)
        self.register_theme(ORRIVEN_DAYLIGHT_THEME)
        self.theme = "orriven-obsidian"

        self.settings.ensure_home()
        self.db = Database(self.settings.resolved_db_path)
        await self.db.initialize()
        llm = self._injected_llm or LLMRouter(self.settings.llm)
        self.orchestrator = Orchestrator(
            settings=self.settings,
            db=self.db,
            llm=llm,
            event_bus=self.event_bus,
        )
        self.event_bus.subscribe_global(self._on_bus_event)

        self._init_tables()
        await self._refresh_sessions(select_id=self._initial_session_id)
        self._sync_controls_from_settings()
        await self._load_active_session_history()
        await self._refresh_inspect_tables()

        self.query_one("#prompt-input", Input).focus()

        if self._open_setup or (
            not self._skip_auto_onboarding and is_onboarding_needed(self.settings)
        ):
            self.call_later(self.action_open_setup)

    async def on_unmount(self) -> None:
        self._cancel_active_run()
        if self.db is not None:
            await self.db.close()
            self.db = None

    def _cancel_active_run(self) -> bool:
        if self.orchestrator and self.active_run_id:
            ctrl = self.orchestrator.active_runs.get(self.active_run_id)
            if ctrl is not None:
                ctrl.cancelled = True
                return True
        return False

    def _init_tables(self) -> None:
        runs_tbl = self.query_one("#runs-table", DataTable)
        runs_tbl.cursor_type = "row"
        runs_tbl.add_columns("Run ID", "Status", "Domain", "Spend", "Goal")

        agents_tbl = self.query_one("#agents-table", DataTable)
        agents_tbl.cursor_type = "row"
        agents_tbl.add_columns("ID", "Name", "Category", "State", "Score", "Runs")

        props_tbl = self.query_one("#proposals-table", DataTable)
        props_tbl.cursor_type = "row"
        props_tbl.add_columns("Proposal", "Status", "Author", "Summary")

        usage_tbl = self.query_one("#usage-table", DataTable)
        usage_tbl.cursor_type = "row"
        usage_tbl.add_columns("Model", "Calls", "Prompt", "Completion", "Total", "Cost", "Latency")

    def _reload_runtime_settings(self) -> None:
        self.settings = load_settings(self.settings.home_dir)
        if self.orchestrator is not None:
            self.orchestrator.settings = self.settings
            if self._injected_llm is None:
                self.orchestrator.llm = LLMRouter(self.settings.llm)
        self._sync_controls_from_settings()
        self._update_chrome()

    def _sync_controls_from_settings(self) -> None:
        sb = self.settings.sandbox
        profile = (
            self.settings.setup.permission_profile
            if self.settings.setup.completed
            else infer_permission_profile(sb)
        )
        self._controls_profile = profile
        for p in ("full", "coding", "strict", "custom"):
            self.query_one(f"#prof-{p}", Button).set_classes(
                "chip-active" if p == profile else "ghost"
            )
        self.query_one("#ctrl-docker", Switch).value = sb.mode == "docker"
        self.query_one("#ctrl-pc-access", Switch).value = sb.allow_pc_access
        self.query_one("#ctrl-pc-exec", Switch).value = sb.allow_pc_exec
        self.query_one("#ctrl-pc-desktop", Switch).value = sb.allow_pc_desktop
        self.query_one("#ctrl-browser", Switch).value = sb.browser_enabled
        self.query_one("#ctrl-mcp", Switch).value = sb.allow_mcp

        self._controls_autonomy = self.settings.coordinator.autonomy
        for a in ("auto", "guarded", "copilot"):
            self.query_one(f"#auto-{a}", Button).set_classes(
                "chip-active" if a == self._controls_autonomy else "ghost"
            )
        self.query_one("#ctrl-budget", Input).value = str(
            self.settings.coordinator.default_budget_usd
        )

    def _update_chrome(self) -> None:
        ses = self.active_session
        ses_summary = self.query_one("#session-summary", Static)
        target = (
            (ses.github_url or ses.project_root)
            if ses and ses.source_type == "github"
            else (
                f"{ses.project_root}/{ses.focus_file}"
                if ses and ses.focus_file
                else (ses.project_root if ses else str(self._initial_project))
            )
        )
        short_target = target if len(target) <= 34 else f"…{target[-32:]}"
        leaf_target = (
            ses.github_url.replace("https://github.com/", "").removesuffix(".git")
            if ses and ses.source_type == "github" and ses.github_url
            else (ses.focus_file if ses and ses.focus_file else (Path(target).name or target))
        )
        title = ses.title if ses else "Workspace"
        ses_summary.update(f"[b]{title}[/b]  [{MUTED}]{short_target}[/{MUTED}]")

        ready = not is_onboarding_needed(self.settings)
        dot = (
            f"[{EMERALD}]● ready[/{EMERALD}]"
            if ready
            else f"[{EMBER_BRIGHT}]○ setup[/{EMBER_BRIGHT}]"
        )
        arch = self.settings.llm.architect.model
        prof = (
            self.settings.setup.permission_profile
            if self.settings.setup.completed
            else infer_permission_profile(self.settings.sandbox)
        )
        auto = ses.autonomy if ses else self.settings.coordinator.autonomy
        self.query_one("#telemetry-pills", Static).update(
            f"{dot}  [{COBALT}]{arch}[/{COBALT}]  [{MUTED}]· {prof}[/{MUTED}]"
        )
        arch_short = arch.split("/", 1)[-1]
        arch_disp = arch_short if len(arch_short) <= 24 else f"{arch_short[:23]}…"
        leaf_disp = leaf_target if len(leaf_target) <= 20 else f"{leaf_target[:19]}…"
        att_badge = (
            f"  [{TEAL}]· {len(self._pending_attachments)} attached "
            f"({', '.join(a.name for a in self._pending_attachments[:2])})[/{TEAL}]"
            if self._pending_attachments
            else ""
        )
        tok_badge = (
            f"  [{MUTED}]· {self._session_tokens:,} tok "
            f"(${self._session_cost_usd:.4f})[/{MUTED}]"
            if self._session_tokens > 0
            else ""
        )
        ctx_badge = (
            f"  [{COBALT}]· ctx {self._session_ctx_pct:.0f}%[/{COBALT}]"
            if self._session_ctx_tokens > 0
            else ""
        )
        self.query_one("#composer-meta-left", Static).update(
            f"[{EMBER}]◈ {arch_disp}[/{EMBER}]  [{MUTED}]· {leaf_disp}[/{MUTED}]"
            f"{tok_badge}{ctx_badge}{att_badge}"
        )
        mode_btn = self.query_one("#btn-cycle-autonomy", Button)
        mode_label = f"{auto} ▾"
        if str(mode_btn.label) != mode_label:
            mode_btn.label = mode_label
            mode_btn.refresh(layout=True)

        self.query_one("#rail-context-box", Static).update(
            f"[{MUTED}]dir   [/{MUTED}]{leaf_target}\n"
            f"[{MUTED}]model [/{MUTED}][{TEAL}]{arch_short}[/{TEAL}]\n"
            f"[{MUTED}]mode  [/{MUTED}]{prof} · {auto}\n"
            f"[{MUTED}]mem   [/{MUTED}]{self._session_ctx_tokens:,}/"
            f"{self._session_ctx_threshold:,} tok ({self._session_ctx_pct:.0f}%)\n"
            f"[{MUTED}]used  [/{MUTED}]{self._session_tokens:,} tok · "
            f"${self._session_cost_usd:.4f}"
        )

        provs = ", ".join(detect_configured_providers()) or "none configured (press F2)"
        self.query_one("#hero-logo", Static).update(
            make_brand_text(version=__version__, subtitle="Interactive Multi-Agent CLI")
        )
        self.query_one("#hero-meta", Static).update(
            f"[{TEAL}]{arch}[/{TEAL}]  [{MUTED}]· {short_target} · providers: {provs}[/{MUTED}]"
        )

    def _set_empty_hero(self, show_hero: bool) -> None:
        self.query_one("#home-hero").display = show_hero
        self.query_one("#chat-log").display = not show_hero

    def _format_session_row_label(self, ses: Session, *, is_cur: bool) -> str:
        leaf = (
            ses.github_url.replace("https://github.com/", "").removesuffix(".git")
            if ses.source_type == "github" and ses.github_url
            else (ses.focus_file or Path(ses.project_root).name or ses.project_root)
        )
        prefix = "▸" if is_cur else " "
        raw = ses.title if leaf == ses.title else f"{ses.title} · {leaf}"
        if len(raw) > 21:
            raw = f"{raw[:20]}…"
        if leaf == ses.title or " · " not in raw:
            return f"{prefix} {raw}"
        head, tail = raw.split(" · ", 1)
        return f"{prefix} {head} [{MUTED}]· {tail}[/{MUTED}]"

    async def _render_session_list(self) -> None:
        slist = self.query_one("#session-list", VerticalScroll)
        await slist.remove_children()
        rows: list[Horizontal] = []
        for ses in self.sessions:
            is_cur = (
                self.active_session is not None
                and ses.session_id == self.active_session.session_id
            )
            target = (
                ses.github_url
                if ses.source_type == "github" and ses.github_url
                else (ses.focus_file or ses.project_root)
            )
            pick_btn = Button(
                self._format_session_row_label(ses, is_cur=is_cur),
                id=f"ses-pick-{ses.session_id}",
                classes="session-pick",
                tooltip=f"{ses.title} -> {target}",
            )
            del_btn = Button(
                "×",
                id=f"ses-del-{ses.session_id}",
                classes="session-del",
                tooltip=f"Delete session '{ses.title}'",
            )
            row_cls = "session-row active" if is_cur else "session-row"
            rows.append(
                Horizontal(pick_btn, del_btn, id=f"ses-row-{ses.session_id}", classes=row_cls)
            )
        if rows:
            await slist.mount(*rows)

    async def _refresh_sessions(self, *, select_id: str | None = None) -> None:
        assert self.db is not None
        self.sessions = await self.db.list_sessions(limit=50)
        if not self.sessions:
            first = Session(
                title=self._initial_project.name or "Workspace",
                source_type="local",
                project_root=str(self._initial_project),
                autonomy=self.settings.coordinator.autonomy,
            )
            await self.db.create_session(first)
            self.sessions = [first]

        chosen: Session | None = None
        if select_id:
            chosen = next((s for s in self.sessions if s.session_id == select_id), None)
        if chosen is None and self.active_session is not None:
            chosen = next(
                (s for s in self.sessions if s.session_id == self.active_session.session_id),
                None,
            )
        self.active_session = chosen or self.sessions[0]
        await self._render_session_list()
        self._update_chrome()

    async def _sync_session_telemetry(self) -> None:
        if self.db is None or self.active_session is None:
            self._session_tokens = 0
            self._session_cost_usd = 0.0
            self._session_ctx_tokens = 0
            self._session_ctx_pct = 0.0
            self._update_chrome()
            return
        usage = await self.db.get_session_usage(self.active_session.session_id)
        msgs = await self.db.list_session_messages(self.active_session.session_id, limit=200)
        mem = compute_session_memory_status(msgs, self.settings.llm.architect.model)
        self._session_tokens = int(usage.get("total_tokens") or 0)
        self._session_cost_usd = float(usage.get("cost_usd") or 0.0)
        self._session_ctx_tokens = int(mem.get("estimated_tokens") or 0)
        self._session_ctx_threshold = int(mem.get("compaction_threshold_tokens") or 10_000)
        self._session_ctx_pct = float(mem.get("budget_utilization_pct") or 0.0)
        self._update_chrome()

    async def _load_active_session_history(self) -> None:
        if self.db is None or self.active_session is None:
            return
        log = self.query_one("#chat-log", RichLog)
        log.clear()
        msgs = await self.db.list_session_messages(self.active_session.session_id, limit=80)
        await self._sync_session_telemetry()
        if not msgs:
            self._set_empty_hero(True)
            return
        self._set_empty_hero(False)
        for msg in msgs:
            if msg.role == "user":
                self._write_user_message(msg.content, attachments=msg.attachments)
            elif msg.role == "system" and (msg.metadata or {}).get("kind") == "sandbox_command":
                self._write_sandbox_card(msg.metadata)
            elif msg.role == "system" and "[Compacted summary" in msg.content:
                self._write_notice(f"[{COBALT}]◈ {msg.content[:240]}[/{COBALT}]")
            else:
                self._write_orriven_reply(
                    msg.content,
                    prompt_tokens=msg.prompt_tokens,
                    completion_tokens=msg.completion_tokens,
                    cost_usd=msg.cost_usd,
                    latency_ms=msg.latency_ms,
                    model_used=msg.model_used,
                )

    def _write_user_message(
        self, content: str, attachments: list[ChatAttachment] | None = None
    ) -> None:
        self._set_empty_hero(False)
        log = self.query_one("#chat-log", RichLog)
        txt = Text()
        txt.append("┃ You\n", style=f"bold {EMBER}")
        if content:
            txt.append(f"  {content}", style="bold")
        if attachments:
            prefix = "\n  " if content else "  "
            txt.append(prefix, style=f"{TEAL}")
            for idx, att in enumerate(attachments):
                if idx:
                    txt.append("  ", style=f"{TEAL}")
                tag = "img" if att.kind == "image" else "file"
                txt.append(f"[{tag}: {att.name}]", style=f"bold {TEAL}")
        log.write(txt)
        log.write(Text(""))

    def _write_orriven_reply(
        self,
        content: str,
        *,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: float = 0.0,
        model_used: str = "",
    ) -> None:
        self._set_empty_hero(False)
        log = self.query_one("#chat-log", RichLog)
        header = Text("◈ Orriven", style=f"bold {TEAL}")
        tot_tok = prompt_tokens + completion_tokens
        if tot_tok > 0 or model_used:
            parts: list[str] = []
            if model_used:
                parts.append(model_used.split("/", 1)[-1])
            if tot_tok > 0:
                parts.append(f"{tot_tok:,} tok ({prompt_tokens}↑ {completion_tokens}↓)")
            if cost_usd > 0:
                parts.append(f"${cost_usd:.4f}")
            if latency_ms > 0:
                parts.append(f"{latency_ms:.0f}ms")
            if parts:
                header.append(f"  [{' · '.join(parts)}]", style=MUTED)
        log.write(header)
        proj_root = Path(self.active_session.project_root) if self.active_session else None
        for renderable in render_chat_markup(content, project_root=proj_root):
            log.write(renderable)
        log.write(Text(""))

    def _write_notice(self, markup: str, *, preserve_hero: bool = False) -> None:
        if preserve_hero and self.query_one("#home-hero").display:
            self.query_one("#live-status-text", Static).update(markup)
            return
        self._set_empty_hero(False)
        self.query_one("#chat-log", RichLog).write(f"  {markup}")

    def _write_sandbox_card(self, meta: dict[str, Any]) -> None:
        self._set_empty_hero(False)
        log = self.query_one("#chat-log", RichLog)
        cmd = str(meta.get("command") or "")
        shell = str(meta.get("shell") or "sh")
        mode = str(meta.get("sandbox_mode") or "host")
        cwd = str(meta.get("cwd") or "")
        exit_code = meta.get("exit_code", 0)
        duration_ms = float(meta.get("duration_ms") or 0.0)
        status = str(meta.get("status") or "done")
        agent_name = str(meta.get("agent_name") or "")
        stdout = str(meta.get("stdout") or "").strip()
        stderr = str(meta.get("stderr") or "").strip()
        ok = status != "blocked" and exit_code == 0 and not meta.get("timed_out")
        border = TEAL if ok else ROSE
        body = Text()
        body.append(f"$ {cmd}\n", style="bold")
        if cwd:
            body.append(f"cwd: {cwd}\n", style=MUTED)
        output_text = "\n".join(part for part in (stdout, stderr) if part).strip() or "(no output)"
        body.append(output_text[:1800], style=ROSE if (stderr and not stdout) else "")
        who = f"{agent_name} · " if agent_name else ""
        title = (
            f"{who}{shell} · sandbox={mode} · "
            f"{'blocked' if status == 'blocked' else f'exit {exit_code}'} · {duration_ms:.0f}ms"
        )
        log.write(Panel(body, title=title, border_style=border, padding=(0, 1)))
        log.write(Text(""))

    def _set_activity(self, status: str, *, busy: bool) -> None:
        self._busy = busy
        self.query_one("#live-status-text", Static).update(status)
        pbar = self.query_one("#live-progress", ProgressBar)
        if busy:
            pbar.add_class("active")
        else:
            pbar.remove_class("active")

    async def _on_bus_event(self, evt: OrrivenEvent) -> None:
        if self.db is not None:
            with contextlib.suppress(Exception):
                await self.db.insert_event(evt)
        if self.active_run_id and evt.task_run_id != self.active_run_id:
            return
        ts = evt.timestamp.strftime("%H:%M:%S")
        et = evt.event_type

        if et == "agent_spawned":
            name = str(evt.payload.get("display_name") or evt.source_id)
            self._live_agents[evt.source_id] = f"[{TEAL}]●[/{TEAL}] {name}"
            if self._verbose_details:
                self._write_notice(
                    f"[{MUTED}]{ts}[/{MUTED}] [{EMERALD}]+[/{EMERALD}] {evt.summary}"
                )
        elif et == "agent_cognition":
            phase = str(evt.payload.get("current_phase") or "think")
            conf = float(evt.payload.get("epistemic_confidence") or 0.0)
            name = str(evt.payload.get("chosen_name") or evt.source_id)
            self._live_agents[evt.source_id] = (
                f"[{COBALT}]◐[/{COBALT}] {name} [{MUTED}]{phase} {conf * 100:.0f}%[/{MUTED}]"
            )
        elif et == "command_executed":
            self._write_sandbox_card(evt.payload)
        elif et == "llm_retry":
            self.query_one("#live-status-text", Static).update(
                f"[{EMBER_BRIGHT}]↻ {evt.summary}[/{EMBER_BRIGHT}]"
            )
            self._write_notice(
                f"[{MUTED}]{ts}[/{MUTED}] [{EMBER_BRIGHT}]↻[/{EMBER_BRIGHT}] {evt.summary}"
            )
        elif et in ("folder_access_updated", "group_updated", "tier_updated"):
            self._write_notice(f"[{MUTED}]{ts}[/{MUTED}] [{TEAL}]◈[/{TEAL}] {evt.summary}")
        elif et in ("run_completed", "run_failed", "run_cancelled"):
            col = EMERALD if et == "run_completed" else ROSE
            self._write_notice(f"[{MUTED}]{ts}[/{MUTED}] [{col}]✓[/{col}] {evt.summary}")
        elif self._verbose_details and et in (
            "tool_call",
            "workspace_updated",
            "node_completed",
            "evaluation_scored",
        ):
            self._write_notice(f"[{MUTED}]{ts}[/{MUTED}] [{COBALT}]·[/{COBALT}] {evt.summary}")
        elif et == "proposal_created":
            self._write_notice(
                f"[{MUTED}]{ts}[/{MUTED}] [{EMBER_BRIGHT}]![/{EMBER_BRIGHT}] {evt.summary}"
            )

        self._refresh_live_telemetry_box()

    def _refresh_live_telemetry_box(self) -> None:
        lines: list[str] = []
        if self._live_agents:
            lines.extend(list(self._live_agents.values())[:5])
        if not lines:
            lines.append("idle — ready for run")
        self.query_one("#live-telemetry-box", Static).update("\n".join(lines))

    async def _refresh_inspect_tables(self) -> None:
        if self.db is None:
            return
        runs = await self.db.list_task_runs(limit=25)
        r_tbl = self.query_one("#runs-table", DataTable)
        r_tbl.clear()
        for r in runs:
            r_tbl.add_row(r.task_run_id, r.status, r.domain, f"${r.spent_usd:.3f}", r.goal[:44])

        bps = await self.db.list_blueprints(include_destructed=False)
        a_tbl = self.query_one("#agents-table", DataTable)
        a_tbl.clear()
        self._agent_bp_ids = []
        for bp in bps[:30]:
            self._agent_bp_ids.append(bp.blueprint_id)
            a_tbl.add_row(
                bp.blueprint_id,
                bp.chosen_name,
                bp.category,
                bp.lifecycle_state,
                f"{bp.bayesian_rating:.2f}",
                str(bp.runs_count),
            )
        if self._agent_bp_ids:
            await self._update_agent_inspect_detail(max(0, a_tbl.cursor_row))

        props = await self.db.list_proposals(task_run_id=self.active_run_id)
        p_tbl = self.query_one("#proposals-table", DataTable)
        p_tbl.clear()
        self._proposal_ids = []
        for prop in props[:30]:
            self._proposal_ids.append(prop.proposal_id)
            p_tbl.add_row(
                prop.proposal_id,
                prop.status,
                prop.author_agent_id,
                prop.summary[:46],
            )

        u_tbl = self.query_one("#usage-table", DataTable)
        u_tbl.clear()
        model_stats = await self.db.get_model_usage_stats(days=30)
        for ms in model_stats[:30]:
            u_tbl.add_row(
                str(ms["model"]),
                str(ms["calls"]),
                f"{int(ms['prompt_tokens']):,}",
                f"{int(ms['completion_tokens']):,}",
                f"{int(ms['total_tokens']):,}",
                f"${float(ms['cost_usd']):.4f}",
                f"{float(ms['avg_latency_ms']):.0f}ms",
            )

    def _switch_view(self, view_id: str) -> None:
        self.query_one("#view-switcher", ContentSwitcher).current = view_id
        for bid, vid in (
            ("#nav-workspace", "view-workspace"),
            ("#nav-controls", "view-controls"),
            ("#nav-inspect", "view-inspect"),
        ):
            self.query_one(bid, Button).set_classes("chip-active" if vid == view_id else "ghost")
        if view_id == "view-inspect":
            self.run_worker(self._refresh_inspect_tables())

    # --- Actions ---

    def action_view_workspace(self) -> None:
        self._switch_view("view-workspace")

    def action_view_controls(self) -> None:
        self._switch_view("view-controls")

    def action_view_inspect(self) -> None:
        self._switch_view("view-inspect")

    def action_toggle_sidebar(self) -> None:
        sidebar = self.query_one("#sidebar")
        if sidebar.has_class("collapsed"):
            sidebar.remove_class("collapsed")
        else:
            sidebar.add_class("collapsed")

    def action_toggle_theme(self) -> None:
        self.theme = (
            "orriven-daylight" if self.theme == "orriven-obsidian" else "orriven-obsidian"
        )

    def action_clear_log(self) -> None:
        self.query_one("#chat-log", RichLog).clear()
        self._set_empty_hero(True)

    def action_quit_app(self) -> None:
        self.exit()

    def action_stop_run(self) -> None:
        if self._cancel_active_run():
            self._set_activity("stopping...", busy=False)

    def action_open_setup(self) -> None:
        def _after(saved: bool | None) -> None:
            if saved:
                self._reload_runtime_settings()
                self._write_notice(
                    f"[{EMERALD}]✓ setup saved -> {self.settings.config_file_path}[/{EMERALD}]",
                    preserve_hero=True,
                )

        self.push_screen(SetupWizardModal(self.settings), callback=_after)

    def action_open_models(self) -> None:
        def _after(saved: bool | None) -> None:
            if saved:
                self._reload_runtime_settings()
                self._write_notice(
                    f"[{EMERALD}]✓ model -> {self.settings.llm.architect.model}[/{EMERALD}]",
                    preserve_hero=True,
                )

        self.push_screen(ModelPickerModal(self.settings), callback=_after)

    def action_new_session(self) -> None:
        base_dir = (
            Path(self.active_session.project_root)
            if self.active_session is not None
            else self._initial_project
        )

        def _after(created: Session | None) -> None:
            if created is not None:
                self.run_worker(self._activate_created_session(created))

        self.push_screen(
            NewSessionModal(default_root=base_dir, home_dir=self.settings.home_dir),
            callback=_after,
        )

    async def _activate_created_session(self, created: Session) -> None:
        assert self.db is not None
        created.autonomy = self.settings.coordinator.autonomy
        await self.db.create_session(created)
        await self._refresh_sessions(select_id=created.session_id)
        await self._load_active_session_history()
        self._write_notice(
            f"[{TEAL}]✓ linked session '{created.title}' -> {created.project_root}[/{TEAL}]",
            preserve_hero=True,
        )

    # --- UI Events ---

    def on_input_changed(self, evt: Input.Changed) -> None:
        if evt.input.id != "prompt-input":
            return
        pop = self.query_one("#slash-popover", OptionList)
        val = evt.value.strip()
        if not val.startswith("/"):
            pop.remove_class("visible")
            pop.clear_options()
            return
        query = val.lower()
        matches = [
            (cmd, desc) for cmd, desc in SLASH_COMMANDS if cmd.startswith(query.split()[0])
        ]
        pop.clear_options()
        if not matches:
            pop.remove_class("visible")
            return
        for cmd, desc in matches[:8]:
            lbl = f"[{EMBER}]{cmd:<10}[/{EMBER}] [{MUTED}]{desc}[/{MUTED}]"
            pop.add_option(Option(lbl, id=cmd))
        pop.add_class("visible")

    def on_input_submitted(self, evt: Input.Submitted) -> None:
        if evt.input.id == "prompt-input":
            self.query_one("#slash-popover", OptionList).remove_class("visible")
            self.run_worker(self._handle_prompt_submit())

    async def on_option_list_option_selected(self, evt: OptionList.OptionSelected) -> None:
        oid = evt.option.id
        if not oid:
            return
        if evt.option_list.id == "slash-popover":
            evt.option_list.remove_class("visible")
            inp = self.query_one("#prompt-input", Input)
            if oid in ("/attach", "/folder", "/autonomy", "/profile", "/benchmark"):
                inp.value = f"{oid} "
                inp.focus()
            else:
                inp.value = oid
                await self._handle_prompt_submit()

    async def on_data_table_row_selected(self, evt: DataTable.RowSelected) -> None:
        if evt.data_table.id == "agents-table":
            await self._update_agent_inspect_detail(evt.cursor_row)

    async def on_data_table_row_highlighted(self, evt: DataTable.RowHighlighted) -> None:
        if evt.data_table.id == "agents-table":
            await self._update_agent_inspect_detail(evt.cursor_row)

    async def _update_agent_inspect_detail(self, row_idx: int) -> None:
        box = self.query_one("#agent-inspect-detail", Static)
        bp_ids = getattr(self, "_agent_bp_ids", [])
        if self.db is None or row_idx < 0 or row_idx >= len(bp_ids):
            box.update("Select an agent blueprint row above to inspect thinking & contributions.")
            return
        bp = await self.db.get_blueprint(bp_ids[row_idx])
        if bp is None:
            return
        evals = await self.db.list_blueprint_evaluations(bp.blueprint_id, limit=5)
        run_id = evals[0].task_run_id if evals else self.active_run_id
        cog_summary = "No active/recent cognitive state recorded yet."
        tier_line = f"model_tier={bp.model_tier} · standing={bp.lifecycle_state}"
        contrib_lines: list[str] = []
        if run_id:
            insts = [
                i for i in await self.db.list_instances(run_id) if i.blueprint_id == bp.blueprint_id
            ]
            cog_states = await self.db.list_cognitive_states(run_id)
            inst_ids = {i.instance_id for i in insts}
            if insts:
                latest = insts[-1]
                role_txt = latest.role_label or latest.category
                tier_line += f" · access={latest.access_tier} · role={role_txt}"
                if latest.shared_folders:
                    tier_line += f" · shared={','.join(latest.shared_folders)}"
            cog = next((c for c in cog_states if c.instance_id in inst_ids), None)
            if cog is not None:
                beliefs = "; ".join(cog.working_beliefs[:3]) or "no recorded beliefs"
                cog_summary = (
                    f"Phase={cog.current_phase} · conf={cog.epistemic_confidence:.2f} · "
                    f"fit={cog.role_fit_score:.2f} — {beliefs}"
                )
            all_props = await self.db.list_proposals(task_run_id=run_id)
            props = [p for p in all_props if p.author_agent_id in inst_ids]
            for prop in props[:3]:
                files = ", ".join(d.path for d in prop.files_changed[:4]) or "no file delta"
                contrib_lines.append(f"  - [{prop.status}] {prop.summary[:72]} ({files})")
        if evals:
            for ev in evals[:2]:
                contrib_lines.append(
                    f"  - score={ev.composite_score:.2f} ({ev.verdict}): "
                    f"{ev.evidence[0][:72] if ev.evidence else 'verified'}"
                )
        lines = [
            f"[b]{bp.chosen_name}[/b] [{MUTED}]({bp.blueprint_id})[/{MUTED}] — "
            f"{bp.identity_statement[:95]}",
            f"[{TEAL}]{tier_line}[/{TEAL}]",
            f"[{COBALT}]Thinking:[/{COBALT}] {cog_summary}",
            f"[{EMBER_BRIGHT}]Contributions & Scores:[/{EMBER_BRIGHT}]",
            *(contrib_lines or ["  - No recorded run contributions yet."]),
        ]
        box.update("\n".join(lines))

    async def on_button_pressed(self, evt: Button.Pressed) -> None:
        bid = evt.button.id or ""
        if bid == "nav-workspace":
            self._switch_view("view-workspace")
        elif bid == "nav-controls":
            self._switch_view("view-controls")
        elif bid == "nav-inspect":
            self._switch_view("view-inspect")
        elif bid == "btn-new-ses":
            self.action_new_session()
        elif bid.startswith("ses-pick-"):
            ses_id = bid.removeprefix("ses-pick-")
            if self.active_session is None or self.active_session.session_id != ses_id:
                await self._refresh_sessions(select_id=ses_id)
                await self._load_active_session_history()
        elif bid.startswith("ses-del-"):
            await self._delete_session(bid.removeprefix("ses-del-"))
        elif bid in ("btn-open-setup", "ctrl-wizard-btn"):
            self.action_open_setup()
        elif bid in ("btn-open-models", "ctrl-models-btn"):
            self.action_open_models()
        elif bid == "btn-launch-web":
            self._launch_web_server()
        elif bid == "btn-send":
            self.query_one("#slash-popover", OptionList).remove_class("visible")
            await self._handle_prompt_submit()
        elif bid == "btn-stop":
            self.action_stop_run()
        elif bid == "btn-cycle-autonomy":
            await self._cycle_autonomy()
        elif bid.startswith("prof-"):
            prof = bid.removeprefix("prof-")
            if prof in ("full", "coding", "strict", "custom"):
                self._controls_profile = prof  # type: ignore[assignment]
                for p in ("full", "coding", "strict", "custom"):
                    self.query_one(f"#prof-{p}", Button).set_classes(
                        "chip-active" if p == prof else "ghost"
                    )
                apply_profile_switches(self, "ctrl", self._controls_profile)
                self.query_one("#ctrl-docker", Switch).value = prof == "strict"
        elif bid.startswith("auto-"):
            auto = bid.removeprefix("auto-")
            if auto in ("auto", "guarded", "copilot"):
                self._controls_autonomy = auto  # type: ignore[assignment]
                for a in ("auto", "guarded", "copilot"):
                    self.query_one(f"#auto-{a}", Button).set_classes(
                        "chip-active" if a == auto else "ghost"
                    )
        elif bid == "ctrl-save":
            self._save_controls_tab()
        elif bid == "inspect-refresh":
            await self._refresh_inspect_tables()
        elif bid == "prop-approve":
            await self._decide_proposal(approved=True)
        elif bid == "prop-reject":
            await self._decide_proposal(approved=False)

    async def _delete_session(self, session_id: str) -> None:
        if self.db is None:
            return
        target = next((s for s in self.sessions if s.session_id == session_id), None)
        title = target.title if target else session_id
        was_last = len(self.sessions) <= 1
        was_active = (
            self.active_session is not None and self.active_session.session_id == session_id
        )
        if was_active and self.active_run_id:
            self._cancel_active_run()
        await self.db.delete_session(session_id)
        if was_active:
            self.active_session = None
            self._pending_attachments.clear()
        keep_id = (
            None
            if was_active or self.active_session is None
            else self.active_session.session_id
        )
        await self._refresh_sessions(select_id=keep_id)
        if was_active:
            await self._load_active_session_history()
        msg = (
            f"[{TEAL}]✓ cleared '{title}' · started fresh workspace session[/{TEAL}]"
            if was_last
            else f"[{TEAL}]✓ deleted session '{title}'[/{TEAL}]"
        )
        self._write_notice(msg, preserve_hero=True)

    async def _cycle_autonomy(self) -> None:
        order: list[AutonomyMode] = ["auto", "guarded", "copilot"]
        cur: AutonomyMode = (
            self.active_session.autonomy
            if self.active_session
            else self.settings.coordinator.autonomy
        )
        nxt = order[(order.index(cur) + 1) % len(order)]
        self.settings.coordinator.autonomy = nxt
        save_settings_toml(self.settings)
        if self.db and self.active_session:
            self.active_session.autonomy = nxt
            await self.db.update_session(self.active_session)
        self._sync_controls_from_settings()
        self._update_chrome()

    def _save_controls_tab(self) -> None:
        sb_mode = "docker" if self.query_one("#ctrl-docker", Switch).value else "local"
        try:
            budget = float(self.query_one("#ctrl-budget", Input).value.strip() or "5.0")
        except ValueError:
            budget = 5.0

        apply_initial_setup(
            source="cli",
            home_dir=self.settings.home_dir,
            acknowledged_risk=True,
            permission_profile=self._controls_profile,
            sandbox_overrides={
                "mode": sb_mode,
                "allow_pc_access": self.query_one("#ctrl-pc-access", Switch).value,
                "allow_pc_exec": self.query_one("#ctrl-pc-exec", Switch).value,
                "allow_pc_desktop": self.query_one("#ctrl-pc-desktop", Switch).value,
                "browser_enabled": self.query_one("#ctrl-browser", Switch).value,
                "allow_mcp": self.query_one("#ctrl-mcp", Switch).value,
            },
            autonomy=self._controls_autonomy,
            default_budget_usd=budget,
        )
        self._reload_runtime_settings()
        self._write_notice(
            f"[{EMERALD}]✓ controls saved -> {self.settings.config_file_path}[/{EMERALD}]",
            preserve_hero=True,
        )

    async def _decide_proposal(self, *, approved: bool) -> None:
        if self.db is None:
            return
        tbl = self.query_one("#proposals-table", DataTable)
        row_idx = tbl.cursor_row
        if row_idx < 0 or row_idx >= len(self._proposal_ids):
            return
        pid = self._proposal_ids[row_idx]
        prop = await self.db.get_proposal(pid)
        if prop is None:
            return
        prop.status = "approved" if approved else "rejected"
        prop.reviewer_notes = "Decided via Orriven TUI"
        await self.db.upsert_proposal(prop)
        if self.orchestrator and self.active_run_id:
            ctrl = self.orchestrator.active_runs.get(self.active_run_id)
            if ctrl:
                ctrl.decide_proposal(pid, approved=approved, notes=prop.reviewer_notes)
        await self._refresh_inspect_tables()

    def _launch_web_server(self, *, tab: str | None = None) -> None:
        url = web_workbench_url(self.settings.server.host, self.settings.server.port, tab=tab)
        if not self._ui_started:
            target = (
                Path(self.active_session.project_root)
                if self.active_session
                else self._initial_project
            )
            fastapi_app = create_app(self.settings, default_project_root=target)
            thread = threading.Thread(
                target=uvicorn.run,
                args=(fastapi_app,),
                kwargs={
                    "host": self.settings.server.host,
                    "port": self.settings.server.port,
                    "log_level": "warning",
                },
                daemon=True,
            )
            thread.start()
            self._ui_started = True
        webbrowser.open(url)
        self._write_notice(f"[{TEAL}]✓ Web Workbench live -> [link={url}]{url}[/link][/{TEAL}]")

    def _collect_inline_attachments(
        self, raw: str, project_root: Path
    ) -> list[AttachmentUploadInput]:
        """Resolve staged attachments and any `@path` file references in the prompt."""
        collected = list(self._pending_attachments)
        seen_paths = {a.local_path for a in collected if a.local_path}
        for token in raw.split():
            if not token.startswith("@") or len(token) < 2:
                continue
            cand_raw = token[1:].strip("\"'`,;)")
            if not cand_raw:
                continue
            p = Path(cand_raw).expanduser()
            resolved = p.resolve() if p.is_absolute() else (project_root / p).resolve()
            if resolved.is_file() and str(resolved) not in seen_paths:
                seen_paths.add(str(resolved))
                collected.append(
                    AttachmentUploadInput(name=resolved.name, local_path=str(resolved))
                )
        return collected

    async def _handle_prompt_submit(self) -> None:
        inp = self.query_one("#prompt-input", Input)
        raw = inp.value.strip()
        if not raw and not self._pending_attachments:
            return
        inp.value = ""

        if raw.startswith("/"):
            await self._handle_slash_command(raw)
            return
        if raw.startswith("!"):
            await self._handle_shell_bang(raw[1:].strip())
            return

        if self.active_session is None or self.orchestrator is None or self.db is None:
            return

        project_root = Path(self.active_session.project_root)
        project_root.mkdir(parents=True, exist_ok=True)
        att_inputs = self._collect_inline_attachments(raw, project_root)
        stored_attachments: list[ChatAttachment] = []
        if att_inputs:
            try:
                stored_attachments = await asyncio.to_thread(
                    ingest_session_attachments,
                    att_inputs,
                    session_id=self.active_session.session_id,
                    project_root=project_root,
                )
            except ValueError as exc:
                self._write_notice(f"[{ROSE}]× attachment error: {exc}[/{ROSE}]")
                return
            self._pending_attachments.clear()
            self._update_chrome()

        effective_prompt = raw or (
            f"Analyze attached file(s): {', '.join(a.name for a in stored_attachments)}"
        )

        if raw and not att_inputs and is_cli_simulation_request(raw):
            self._write_user_message(raw)
            self.query_one("#chat-log", RichLog).write(
                make_cli_simulation_notice(self.settings.server.host, self.settings.server.port)
            )
            return

        if self.active_run_id and self.active_run_id in self.orchestrator.active_runs:
            self._write_user_message(raw, attachments=stored_attachments)
            await self.db.add_session_message(
                SessionMessage(
                    session_id=self.active_session.session_id,
                    role="user",
                    content=raw,
                    attachments=stored_attachments,
                )
            )
            await self.orchestrator.steer_run(
                self.active_run_id, raw, attachments=stored_attachments or None
            )
            self._write_notice(
                f"[{TEAL}]↳ steered active run {self.active_run_id}[/{TEAL}]"
            )
            return

        if not is_llm_ready(self.settings) and self._injected_llm is None:
            self._write_notice(
                f"[{EMBER_BRIGHT}]no provider configured — opening setup[/{EMBER_BRIGHT}]"
            )
            self.action_open_setup()
            return

        self._write_user_message(raw, attachments=stored_attachments)
        history = await self.db.list_session_messages(self.active_session.session_id, limit=200)
        compact_outcome = await compact_session_history(
            history,
            self.orchestrator.llm,
            session_id=self.active_session.session_id,
            db=self.db,
            model=self.settings.llm.architect.model,
        )
        if compact_outcome.compacted:
            history = compact_outcome.messages
            self._write_notice(
                f"[{COBALT}]◈ compacted {compact_outcome.compacted_count} messages "
                f"({compact_outcome.tokens_before}->{compact_outcome.tokens_after} tok)"
                f"[/{COBALT}]"
            )
        await self.db.add_session_message(
            SessionMessage(
                session_id=self.active_session.session_id,
                role="user",
                content=raw,
                attachments=stored_attachments,
            )
        )
        self._set_activity("◐ thinking & inspecting intent...", busy=True)

        async def _progress(evt: dict[str, Any]) -> None:
            if evt.get("type") == "step" and evt.get("label"):
                self.query_one("#live-status-text", Static).update(
                    f"[{TEAL}]◐ {evt['label']}[/{TEAL}]"
                )

        try:
            triage = await self.orchestrator.triage_or_converse(
                session_id=self.active_session.session_id,
                user_message=effective_prompt,
                project_root=project_root,
                focus_file=self.active_session.focus_file,
                history=history,
                attachments=stored_attachments or None,
                on_progress=_progress,
            )
            if triage.get("intent") == "chat":
                reply = str(triage.get("reply") or "Ready.")
                usage_raw = triage.get("usage") or {}
                p_tok = int(usage_raw.get("prompt_tokens") or 0)
                c_tok = int(usage_raw.get("completion_tokens") or 0)
                cost_usd = float(usage_raw.get("cost_usd") or 0.0)
                lat_ms = float(triage.get("latency_ms") or 0.0)
                model_used = str(triage.get("model_used") or "")
                await self.db.add_session_message(
                    SessionMessage(
                        session_id=self.active_session.session_id,
                        role="orriven",
                        content=reply,
                        prompt_tokens=p_tok,
                        completion_tokens=c_tok,
                        cost_usd=cost_usd,
                        latency_ms=lat_ms,
                        model_used=model_used,
                    )
                )
                self._write_orriven_reply(
                    reply,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    cost_usd=cost_usd,
                    latency_ms=lat_ms,
                    model_used=model_used,
                )
                await self._sync_session_telemetry()
                self._set_activity("", busy=False)
                return

            self._live_agents.clear()
            domain = triage.get("domain") or "general"
            self._set_activity(f"◐ orchestrating {domain} run...", busy=True)
            self.run_worker(
                self._execute_background_run(
                    effective_prompt, domain, attachments=stored_attachments or None
                ),
                exclusive=False,
            )
        except Exception as exc:
            self._set_activity("", busy=False)
            self._write_notice(f"[{ROSE}]× {exc}[/{ROSE}]")

    async def _handle_shell_bang(self, command: str) -> None:
        if not command or self.active_session is None or self.db is None:
            return
        self._write_user_message(f"!{command}")
        await self.db.add_session_message(
            SessionMessage(
                session_id=self.active_session.session_id,
                role="user",
                content=f"!{command}",
            )
        )
        can_run = self.settings.sandbox.mode == "docker" or self.settings.sandbox.allow_pc_exec
        shell_default = (
            "docker"
            if self.settings.sandbox.mode == "docker"
            else ("pwsh" if os.name == "nt" else "sh")
        )
        cwd_path = Path(self.active_session.project_root).resolve()
        if not can_run:
            blocked_meta = {
                "kind": "sandbox_command",
                "command": command,
                "shell": shell_default,
                "cwd": str(cwd_path),
                "sandbox_mode": self.settings.sandbox.mode,
                "status": "blocked",
                "exit_code": -1,
                "duration_ms": 0.0,
                "stdout": "",
                "stderr": (
                    "Host commands disabled by active profile "
                    "(enable in Controls or switch to Docker sandbox)."
                ),
                "timed_out": False,
            }
            self._write_sandbox_card(blocked_meta)
            await self.db.add_session_message(
                SessionMessage(
                    session_id=self.active_session.session_id,
                    role="system",
                    content=f"$ {command} (blocked)",
                    metadata=blocked_meta,
                )
            )
            return
        self._set_activity(f"◐ $ {command}", busy=True)
        try:
            cmd_res = await ToolExecutor(
                cwd_path, sandbox=self.settings.sandbox
            ).run_command_detailed(command, prefer_powershell=True)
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
            self._write_sandbox_card(cmd_meta)
            await self.db.add_session_message(
                SessionMessage(
                    session_id=self.active_session.session_id,
                    role="system",
                    content=f"$ {command} (exit={cmd_res.exit_code})",
                    metadata=cmd_meta,
                )
            )
        except Exception as exc:
            self._write_notice(f"[{ROSE}]× shell error: {exc}[/{ROSE}]")
        finally:
            self._set_activity("", busy=False)

    async def _execute_background_run(
        self,
        goal: str,
        domain: Any,
        attachments: list[ChatAttachment] | None = None,
    ) -> None:
        assert self.orchestrator is not None
        assert self.db is not None
        assert self.active_session is not None
        run_id = new_id("run")
        self.active_run_id = run_id
        try:
            res = await self.orchestrator.execute_run(
                goal=goal,
                project_root=Path(self.active_session.project_root),
                domain=domain,
                autonomy=self.active_session.autonomy,
                session_id=self.active_session.session_id,
                focus_file=self.active_session.focus_file,
                attachments=attachments,
                task_run_id=run_id,
            )
            summary = (
                f"Run `{res.task_run_id}` finished (**{res.status}**) · "
                f"{res.total_tokens} tokens · `${res.spent_usd:.4f}`."
            )
            await self.db.add_session_message(
                SessionMessage(
                    session_id=self.active_session.session_id,
                    task_run_id=res.task_run_id,
                    role="orriven",
                    content=summary,
                    cost_usd=res.spent_usd,
                    model_used=self.settings.llm.specialist.model,
                )
            )
            self._write_orriven_reply(
                summary,
                cost_usd=res.spent_usd,
                model_used=self.settings.llm.specialist.model,
            )
            await self._sync_session_telemetry()
            await self._refresh_inspect_tables()
        except Exception as exc:
            self._write_notice(f"[{ROSE}]× run failed: {exc}[/{ROSE}]")
        finally:
            self.active_run_id = None
            self._set_activity("", busy=False)

    async def _handle_slash_command(self, raw: str) -> None:
        parts = raw.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/exit", "/quit", "/q"):
            self.exit()
        elif cmd == "/clear":
            self.action_clear_log()
        elif cmd == "/setup":
            self.action_open_setup()
        elif cmd in ("/model", "/models", "/provider", "/connect"):
            self.action_open_models()
        elif cmd == "/details":
            self._verbose_details = not self._verbose_details
            state = "verbose" if self._verbose_details else "compact"
            self._write_notice(f"[{TEAL}]· trace stream -> {state}[/{TEAL}]")
        elif cmd == "/theme":
            self.action_toggle_theme()
        elif cmd == "/ui":
            self._launch_web_server()
        elif cmd in ("/sim", "/simulation", "/simulations"):
            self._set_empty_hero(False)
            self.query_one("#chat-log", RichLog).write(
                make_cli_simulation_notice(self.settings.server.host, self.settings.server.port)
            )
        elif cmd == "/new":
            if arg:
                target = Path(arg).expanduser().resolve()
                target.mkdir(parents=True, exist_ok=True)
                await self._activate_created_session(
                    Session(
                        title=target.name or "Workspace",
                        source_type="local",
                        project_root=str(target),
                    )
                )
            else:
                self.action_new_session()
        elif cmd == "/folder":
            if not arg or self.db is None or self.active_session is None:
                self._write_notice(f"[{EMBER_BRIGHT}]usage: /folder <path>[/{EMBER_BRIGHT}]")
                return
            target = Path(arg).expanduser().resolve()
            if target.is_file():
                self.active_session.project_root = str(target.parent)
                self.active_session.focus_file = target.name
            else:
                target.mkdir(parents=True, exist_ok=True)
                self.active_session.project_root = str(target)
                self.active_session.focus_file = None
            await self.db.update_session(self.active_session)
            await self._refresh_sessions(select_id=self.active_session.session_id)
            self._write_notice(
                f"[{EMERALD}]✓ linked session -> {self.active_session.project_root}[/{EMERALD}]"
            )
        elif cmd == "/attach":
            if not arg:
                self._write_notice(
                    f"[{EMBER_BRIGHT}]usage: /attach <file_path> | /attach clear[/{EMBER_BRIGHT}]",
                    preserve_hero=True,
                )
                return
            if arg.lower() == "clear":
                self._pending_attachments.clear()
                self._update_chrome()
                self._write_notice(
                    f"[{TEAL}]· cleared staged attachments[/{TEAL}]",
                    preserve_hero=True,
                )
                return
            raw_path = Path(arg.strip("\"'")).expanduser()
            base_dir = (
                Path(self.active_session.project_root)
                if self.active_session is not None
                else self._initial_project
            )
            target = (
                raw_path.resolve()
                if raw_path.is_absolute()
                else (base_dir / raw_path).resolve()
            )
            if not target.exists() or not target.is_file():
                self._write_notice(
                    f"[{ROSE}]× file not found: {arg}[/{ROSE}]",
                    preserve_hero=True,
                )
                return
            if str(target) not in {a.local_path for a in self._pending_attachments}:
                self._pending_attachments.append(
                    AttachmentUploadInput(name=target.name, local_path=str(target))
                )
            self._update_chrome()
            self._write_notice(
                f"[{EMERALD}]✓ staged {target.name} ({len(self._pending_attachments)} ready)"
                f"[/{EMERALD}]",
                preserve_hero=True,
            )
        elif cmd == "/autonomy":
            if arg.lower() in ("auto", "guarded", "copilot"):
                self.settings.coordinator.autonomy = arg.lower()  # type: ignore[assignment]
                save_settings_toml(self.settings)
                if self.db and self.active_session:
                    self.active_session.autonomy = arg.lower()  # type: ignore[assignment]
                    await self.db.update_session(self.active_session)
                self._sync_controls_from_settings()
                self._update_chrome()
                self._write_notice(
                    f"[{EMERALD}]✓ autonomy -> {arg.lower()}[/{EMERALD}]",
                    preserve_hero=True,
                )
            else:
                self._write_notice(
                    f"[{EMBER_BRIGHT}]usage: /autonomy auto | guarded | copilot[/{EMBER_BRIGHT}]"
                )
        elif cmd == "/profile":
            if arg.lower() in ("full", "coding", "strict"):
                apply_initial_setup(
                    source="cli",
                    home_dir=self.settings.home_dir,
                    acknowledged_risk=True,
                    permission_profile=arg.lower(),  # type: ignore[arg-type]
                )
                self._reload_runtime_settings()
                self._write_notice(f"[{EMERALD}]✓ profile -> {arg.lower()}[/{EMERALD}]")
            else:
                self._write_notice(
                    f"[{EMBER_BRIGHT}]usage: /profile full | coding | strict[/{EMBER_BRIGHT}]"
                )
        elif cmd == "/compact":
            if self.db is None or self.active_session is None or self.orchestrator is None:
                return
            msgs = await self.db.list_session_messages(self.active_session.session_id, limit=200)
            self._set_activity("◐ compacting chat memory...", busy=True)
            try:
                outcome = await compact_session_history(
                    msgs,
                    self.orchestrator.llm,
                    session_id=self.active_session.session_id,
                    db=self.db,
                    model=self.settings.llm.architect.model,
                    force=True,
                )
                await self._sync_session_telemetry()
                if outcome.compacted:
                    self._write_notice(
                        f"[{EMERALD}]✓ compacted {outcome.compacted_count} messages "
                        f"({outcome.tokens_before}->{outcome.tokens_after} est tok)[/{EMERALD}]"
                    )
                else:
                    self._write_notice(
                        f"[{MUTED}]· need at least 3 messages to compact memory[/{MUTED}]"
                    )
            finally:
                self._set_activity("", busy=False)
        elif cmd in ("/usage", "/stats"):
            if self.db is None or self.active_session is None:
                return
            await self._render_usage_report()
        elif cmd in ("/benchmark", "/bench"):
            await self._run_benchmark_command(arg)
        elif cmd == "/status":
            provs = detect_configured_providers()
            mcp_cnt = len(
                discover_mcp_servers(
                    home_dir=self.settings.home_dir,
                    project_root=Path(self.active_session.project_root)
                    if self.active_session
                    else self._initial_project,
                    config_servers=self.settings.mcp_servers,
                )
            )
            self._set_empty_hero(False)
            self.query_one("#chat-log", RichLog).write(
                Panel(
                    f"Home        {self.settings.home_dir}\n"
                    f"Model       {self.settings.llm.architect.model}\n"
                    f"Providers   {', '.join(provs) or 'none'}\n"
                    f"Profile     {self.settings.setup.permission_profile}  ·  "
                    f"Autonomy: {self.settings.coordinator.autonomy}  ·  MCP: {mcp_cnt}\n"
                    f"PID         {os.getpid()}",
                    title=f"[bold {TEAL}]Status[/bold {TEAL}]",
                    border_style=HAIRLINE,
                )
            )
        else:
            lines = "\n".join(f"  [{EMBER}]{c:<11}[/{EMBER}] {d}" for c, d in SLASH_COMMANDS)
            self._set_empty_hero(False)
            self.query_one("#chat-log", RichLog).write(
                Panel(
                    lines,
                    title=f"[bold {COBALT}]Commands[/bold {COBALT}]",
                    border_style=HAIRLINE,
                )
            )

    async def _render_usage_report(self) -> None:
        assert self.db is not None
        assert self.active_session is not None
        await self._sync_session_telemetry()
        ses_usage = await self.db.get_session_usage(self.active_session.session_id)
        msgs = await self.db.list_session_messages(self.active_session.session_id, limit=200)
        mem = compute_session_memory_status(msgs, self.settings.llm.architect.model)
        models = await self.db.get_model_usage_stats(days=30)
        recent_reqs = await self.db.list_llm_requests(limit=8)

        self._set_empty_hero(False)
        log = self.query_one("#chat-log", RichLog)
        log.write(
            Panel(
                f"Session       {self.active_session.title}\n"
                f"Tokens        {int(ses_usage['total_tokens']):,} "
                f"(in {int(ses_usage['prompt_tokens']):,} / "
                f"out {int(ses_usage['completion_tokens']):,})\n"
                f"Cost          ${float(ses_usage['cost_usd']):.4f}  ·  "
                f"Requests: {int(ses_usage['requests'])}  ·  "
                f"Task Runs: {int(ses_usage['runs'])}\n"
                f"Chat Memory   {mem['estimated_tokens']:,} / "
                f"{mem['compaction_threshold_tokens']:,} est tok "
                f"({mem['budget_utilization_pct']}%)  ·  "
                f"Window: {mem['context_window_tokens']:,}",
                title=f"[bold {TEAL}]Session Usage & Context Memory[/bold {TEAL}]",
                border_style=HAIRLINE,
            )
        )

        if models:
            tbl = Table(title="Per-Model Usage (30d)", border_style=HAIRLINE)
            tbl.add_column("Model", style=f"bold {TEAL}")
            tbl.add_column("Calls", justify="right")
            tbl.add_column("Prompt", justify="right")
            tbl.add_column("Output", justify="right")
            tbl.add_column("Total", justify="right")
            tbl.add_column("Cost", justify="right")
            tbl.add_column("Avg Latency", justify="right")
            tbl.add_column("Tok/s", justify="right")
            for m in models:
                tbl.add_row(
                    str(m["model"]),
                    str(m["calls"]),
                    f"{int(m['prompt_tokens']):,}",
                    f"{int(m['completion_tokens']):,}",
                    f"{int(m['total_tokens']):,}",
                    f"${float(m['cost_usd']):.4f}",
                    f"{float(m['avg_latency_ms']):.0f}ms",
                    f"{float(m['avg_tokens_per_sec']):.1f}",
                )
            log.write(tbl)

        if recent_reqs:
            rtbl = Table(title="Recent LLM Requests", border_style=HAIRLINE)
            rtbl.add_column("Purpose", style=COBALT)
            rtbl.add_column("Model")
            rtbl.add_column("In", justify="right")
            rtbl.add_column("Out", justify="right")
            rtbl.add_column("Cost", justify="right")
            rtbl.add_column("Latency", justify="right")
            for r in recent_reqs:
                rtbl.add_row(
                    str(r["purpose"]),
                    str(r["model"]).split("/", 1)[-1],
                    f"{int(r['prompt_tokens']):,}",
                    f"{int(r['completion_tokens']):,}",
                    f"${float(r['cost_usd']):.4f}",
                    f"{float(r['latency_ms']):.0f}ms",
                )
            log.write(rtbl)

    async def _run_benchmark_command(self, arg: str) -> None:
        if not arg:
            self._write_notice(
                f"[{EMBER_BRIGHT}]usage: /benchmark [-m model1,model2] <prompt>[/{EMBER_BRIGHT}]"
            )
            return
        models: list[str] = []
        prompt = arg.strip()
        if prompt.startswith(("-m ", "--models ")):
            parts = prompt.split(maxsplit=2)
            if len(parts) < 3:
                self._write_notice(
                    f"[{EMBER_BRIGHT}]usage: /benchmark -m model1,model2 <prompt>"
                    f"[/{EMBER_BRIGHT}]"
                )
                return
            models = [m.strip() for m in parts[1].split(",") if m.strip()]
            prompt = parts[2].strip()

        if self.orchestrator is None:
            return
        if not is_llm_ready(self.settings) and self._injected_llm is None:
            self._write_notice(
                f"[{EMBER_BRIGHT}]no provider configured — run /setup or /models first"
                f"[/{EMBER_BRIGHT}]"
            )
            return

        self._set_activity("◐ benchmarking models in parallel...", busy=True)
        try:
            rec = await benchmark_models(
                prompt=prompt,
                models=models,
                llm_settings=self.settings.llm,
                llm_router=self.orchestrator.llm,
                db=self.db,
            )
            await self._sync_session_telemetry()
            await self._refresh_inspect_tables()
            self._set_empty_hero(False)
            log = self.query_one("#chat-log", RichLog)
            tbl = Table(
                title=f"Model Benchmark · {prompt[:48]}",
                border_style=HAIRLINE,
            )
            tbl.add_column("Model", style=f"bold {TEAL}")
            tbl.add_column("Status")
            tbl.add_column("In/Out", justify="right")
            tbl.add_column("Cost", justify="right")
            tbl.add_column("Latency", justify="right")
            tbl.add_column("Tok/s", justify="right")
            tbl.add_column("Preview")
            for res in rec.results:
                badge = "✓" if res.status == "ok" else res.status
                tag = " ⚡" if rec.fastest_model == res.model else ""
                preview = (
                    (res.error or "")[:55]
                    if res.status != "ok"
                    else " ".join(res.output.split())[:65]
                )
                tbl.add_row(
                    f"{res.model}{tag}",
                    badge,
                    f"{res.prompt_tokens}/{res.completion_tokens}",
                    f"${res.cost_usd:.4f}",
                    f"{res.latency_ms:.0f}ms",
                    f"{res.tokens_per_sec:.1f}",
                    preview,
                )
            log.write(tbl)
        except Exception as exc:
            self._write_notice(f"[{ROSE}]× benchmark failed: {exc}[/{ROSE}]")
        finally:
            self._set_activity("", busy=False)


def launch_tui(
    *,
    project: Path | None = None,
    session_id: str | None = None,
    setup: bool = False,
) -> None:
    """Start the interactive full-screen Orriven Terminal Workbench."""
    tui_app = OrrivenTUI(
        project_root=project,
        session_id=session_id,
        open_setup=setup,
    )
    tui_app.run()
