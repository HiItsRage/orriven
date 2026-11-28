"""Orriven TUI v2 themes, matte architectural stylesheet, and sleek modal flows."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import (
    Button,
    DirectoryTree,
    Input,
    Label,
    OptionList,
    Static,
    Switch,
)
from textual.widgets.option_list import Option

from orriven.core.config import (
    PERMISSION_PROFILES,
    PROVIDER_CATALOG,
    AutonomyMode,
    OrrivenSettings,
    PermissionProfileId,
    apply_initial_setup,
    detect_configured_providers,
    infer_permission_profile,
    is_provider_configured,
    resolve_provider_id,
)
from orriven.core.models import Session
from orriven.llm.models import discover_provider_models
from orriven.workspace.git_ops import normalize_github_url

ORRIVEN_OBSIDIAN_THEME = Theme(
    name="orriven-obsidian",
    primary="#e07038",
    secondary="#2ec4b6",
    accent="#60a5fa",
    warning="#f59e0b",
    error="#fb7185",
    success="#34d399",
    foreground="#e4e7ee",
    background="#0b0c10",
    surface="#12151c",
    panel="#161a24",
    dark=True,
)

ORRIVEN_DAYLIGHT_THEME = Theme(
    name="orriven-daylight",
    primary="#c85a22",
    secondary="#0f8b80",
    accent="#2563eb",
    warning="#d97706",
    error="#e11d48",
    success="#059669",
    foreground="#1b1f27",
    background="#f6f4ef",
    surface="#ebe7df",
    panel="#ffffff",
    dark=False,
)

TUI_CSS = """
Screen {
    background: $background;
    color: $foreground;
}

* {
    scrollbar-size-vertical: 1;
    scrollbar-size-horizontal: 1;
    scrollbar-background: $background;
    scrollbar-color: $panel;
    scrollbar-color-hover: $primary;
    scrollbar-color-active: $secondary;
}

Button {
    height: 1;
    min-width: 3;
    border: none;
    background: $surface;
    color: $text-muted;
    padding: 0 1;
    margin: 0;
}

Button:hover {
    background: $panel;
    color: $foreground;
}

Button:focus {
    background: $panel;
    color: $primary;
    text-style: bold;
}

Button.accent {
    background: $primary 20%;
    color: $primary;
    text-style: bold;
}

Button.accent:hover {
    background: $primary 32%;
    color: $foreground;
}

Button.teal {
    background: $secondary 18%;
    color: $secondary;
    text-style: bold;
}

Button.ghost {
    background: transparent;
    color: $text-muted;
    padding: 0 1;
}

Button.ghost:hover {
    background: $surface;
    color: $foreground;
}

Button.chip-active {
    background: $panel;
    color: $primary;
    text-style: bold;
}

Button.danger {
    background: $error 14%;
    color: $error;
}

Input {
    height: 3;
    border: tall $panel;
    background: $surface;
    color: $foreground;
    padding: 0 1;
}

Input:focus {
    border: tall $primary 75%;
    background: $panel;
}

OptionList {
    border: none;
    background: transparent;
    padding: 0;
}

OptionList:focus {
    border: none;
}

OptionList > .option-list--option-highlighted {
    background: $primary 18%;
    color: $foreground;
    text-style: bold;
}

DirectoryTree {
    background: $background;
    border: solid $panel;
    padding: 0 1;
}

DataTable {
    background: $background;
    border: solid $panel;
}

DataTable > .datatable--header {
    background: $surface;
    color: $secondary;
    text-style: bold;
}

Switch {
    height: 1;
    border: none;
    background: transparent;
    padding: 0;
}

#top-bar {
    height: 3;
    background: $background;
    border-bottom: solid $panel;
    padding: 1 2 0 2;
    align-vertical: middle;
}

#brand-badge {
    width: auto;
    color: $primary;
    text-style: bold;
    padding-right: 2;
}

#session-summary {
    width: 1fr;
    color: $foreground;
}

#nav-pills {
    width: auto;
    height: 1;
    padding-right: 2;
}

#nav-pills Button, #rail-quick-actions Button {
    margin-right: 1;
}

#telemetry-pills {
    width: auto;
    color: $text-muted;
    text-align: right;
}

#workspace-body {
    height: 1fr;
}

#sidebar {
    width: 34;
    background: $surface;
    border-right: solid $panel;
    padding: 1 2;
}

#sidebar.collapsed {
    display: none;
}

.rail-heading {
    color: #687082;
    text-style: bold;
    padding: 0 0 1 0;
}

#rail-sessions-hdr {
    height: 1;
    margin-bottom: 1;
    align-vertical: middle;
}

#rail-sessions-label {
    width: 1fr;
    color: #687082;
    text-style: bold;
}

#session-list {
    height: 1fr;
    min-height: 5;
    margin-bottom: 1;
    padding: 0;
}

.session-row {
    height: 1;
    width: 1fr;
    background: transparent;
}

.session-row:hover {
    background: $panel;
}

.session-row.active {
    background: $primary 18%;
}

.session-pick {
    width: 1fr;
    height: 1;
    min-width: 6;
    padding: 0;
    background: transparent;
    color: $text-muted;
    text-align: left;
    content-align: left middle;
}

.session-pick:hover {
    background: transparent;
    color: $foreground;
}

.session-row.active > .session-pick {
    background: transparent;
    color: $foreground;
    text-style: bold;
}

.session-del {
    width: 3;
    min-width: 3;
    height: 1;
    padding: 0;
    background: transparent;
    color: #687082;
    text-align: center;
    content-align: center middle;
}

.session-del:hover, .session-del:focus {
    background: $error 18%;
    color: $error;
    text-style: bold;
}

.rail-divider-block {
    height: auto;
    border-top: solid $panel;
    padding-top: 1;
    margin-top: 1;
}

#rail-context-box {
    height: auto;
    color: #9aa3b2;
    padding: 0;
}

#live-telemetry-box {
    height: auto;
    min-height: 2;
    max-height: 8;
    border-left: heavy $secondary;
    color: #9aa3b2;
    padding: 0 1;
}

#rail-quick-actions {
    height: auto;
    border-top: solid $panel;
    padding-top: 1;
    margin-top: 1;
}

#view-switcher {
    width: 1fr;
    height: 1fr;
}

#view-workspace, #view-controls, #view-inspect {
    width: 1fr;
    height: 1fr;
}

#home-hero {
    height: 1fr;
    align: center middle;
    padding: 1 4;
}

#hero-card {
    width: 78;
    max-width: 94%;
    height: auto;
}

#hero-logo {
    text-align: center;
    padding-bottom: 1;
}

#hero-meta {
    text-align: center;
    color: $text-muted;
    padding-bottom: 2;
}

#hero-hints {
    background: $surface;
    border-left: heavy $primary;
    color: #9aa3b2;
    padding: 1 2;
}

#chat-log {
    height: 1fr;
    background: $background;
    padding: 1 3;
    border: none;
}

#slash-popover {
    display: none;
    height: auto;
    max-height: 9;
    margin: 0 2;
    background: $surface;
    border-left: heavy $secondary;
    padding: 0 1;
}

#slash-popover.visible {
    display: block;
}

#composer-wrap {
    height: auto;
    padding: 0 2 1 2;
    background: $background;
}

#live-status-strip {
    height: 1;
    padding: 0 1;
    margin-bottom: 1;
}

#live-status-text {
    width: 1fr;
    color: $secondary;
}

#live-progress {
    width: 18;
    display: none;
}

#live-progress.active {
    display: block;
}

#composer-card {
    height: auto;
    background: $surface;
    border-left: heavy $primary;
    padding: 1 2;
}

#composer-row {
    height: 1;
    align-vertical: middle;
}

#prompt-chevron {
    width: 2;
    color: $primary;
    text-style: bold;
}

#prompt-input {
    width: 1fr;
    height: 1;
    border: none;
    background: transparent;
    padding: 0;
}

#prompt-input:focus {
    border: none;
    background: transparent;
}

#composer-meta-row {
    height: 1;
    margin-top: 1;
    align-vertical: middle;
}

#composer-meta-left {
    width: 1fr;
    height: 1;
    color: #7c8596;
}

#composer-actions {
    width: auto;
    height: 1;
    align-vertical: middle;
}

#btn-cycle-autonomy {
    width: auto;
    min-width: 11;
    padding: 0;
    margin-right: 1;
    background: $panel;
    color: $secondary;
    text-style: bold;
}

#btn-cycle-autonomy:hover {
    background: $secondary 18%;
    color: $foreground;
}

#btn-send {
    padding: 0;
    margin-right: 1;
}

#btn-stop {
    padding: 0;
}

.page-shell {
    height: 1fr;
    padding: 1 3;
}

.page-scroll {
    height: 1fr;
    padding-right: 1;
}

.page-section {
    background: $surface;
    border-left: tall $panel;
    padding: 1 2;
    margin-bottom: 1;
    height: auto;
}

.section-title {
    color: $primary;
    text-style: bold;
    padding-bottom: 1;
}

.switch-row {
    height: 2;
    align-vertical: middle;
}

.switch-label {
    width: 1fr;
    color: $foreground;
}

.inspect-table {
    height: 10;
    margin-bottom: 1;
}

.page-footer-bar {
    height: 1;
    margin-top: 1;
    align: left middle;
}

.page-footer-bar Button, .inline-row Button {
    margin-right: 1;
    padding: 0;
}

#keyhint-bar {
    height: 1;
    background: $background;
    color: #7c8596;
    padding: 0 2;
}

.modal-backdrop {
    align: center middle;
    background: rgba(5, 6, 9, 0.78);
}

.modal-card {
    width: 82;
    max-width: 94%;
    height: 84%;
    max-height: 92%;
    background: $surface;
    border: round #2c3344;
    padding: 1 2;
}

.modal-header-row {
    height: auto;
    padding-bottom: 1;
    border-bottom: solid $panel;
}

.modal-title {
    color: $primary;
    text-style: bold;
}

.modal-subtitle {
    color: $text-muted;
}

.step-tabs {
    height: 1;
    margin-top: 1;
    margin-bottom: 1;
}

.modal-scroll {
    height: 1fr;
    padding-right: 1;
}

.field-label {
    color: $secondary;
    text-style: bold;
    padding: 1 0 0 0;
}

.modal-footer {
    height: auto;
    border-top: solid $panel;
    padding-top: 1;
    margin-top: 1;
    align: right middle;
}

.modal-footer Button {
    margin-left: 1;
}

.split-pickers {
    height: 1fr;
}

.picker-col {
    width: 1fr;
    height: 1fr;
    margin-right: 1;
    background: $background;
    border: solid $panel;
    padding: 0 1;
}

.picker-col-last {
    width: 1fr;
    height: 1fr;
    background: $background;
    border: solid $panel;
    padding: 0 1;
}

#folder-tree {
    height: 11;
    margin-top: 1;
}

.flex-input {
    width: 1fr;
    margin-right: 1;
}

.inline-row {
    height: auto;
    align-vertical: middle;
    margin-top: 1;
}

#local-target-pane, #github-target-pane {
    height: auto;
}
"""


def apply_profile_switches(owner: Any, prefix: str, prof: PermissionProfileId) -> None:
    """Sync permission Switch widgets cleanly from a named permission profile."""
    spec = PERMISSION_PROFILES.get(prof)
    if spec is None:
        return
    ov = spec.sandbox_overrides
    owner.query_one(f"#{prefix}-pc-access", Switch).value = bool(ov.get("allow_pc_access"))
    owner.query_one(f"#{prefix}-pc-exec", Switch).value = bool(ov.get("allow_pc_exec"))
    owner.query_one(f"#{prefix}-pc-desktop", Switch).value = bool(ov.get("allow_pc_desktop"))
    owner.query_one(f"#{prefix}-browser", Switch).value = bool(ov.get("browser_enabled"))
    owner.query_one(f"#{prefix}-mcp", Switch).value = bool(ov.get("allow_mcp"))


class NewSessionModal(ModalScreen[Session | None]):
    """Clean dialog to create a workspace session linked to a folder, file, or GitHub repo."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, *, default_root: Path, home_dir: Path) -> None:
        super().__init__()
        self._default_root = default_root.resolve()
        self._home_dir = home_dir
        self._source_type: str = "local"

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-backdrop"), Vertical(classes="modal-card"):
            with Vertical(classes="modal-header-row"):
                yield Static("◈ New Workspace Session", classes="modal-title")
                yield Static(
                    "Each session isolates its own linked folder, single file, or GitHub repo.",
                    classes="modal-subtitle",
                )

            with Horizontal(classes="step-tabs"):
                yield Button("Local Folder / File", id="mode-local-btn", classes="chip-active")
                yield Button("GitHub Repository", id="mode-github-btn", classes="ghost")

            with VerticalScroll(classes="modal-scroll"):
                yield Label("Title (optional — blank uses folder name)", classes="field-label")
                yield Input(
                    placeholder=f"Auto ({self._default_root.name or 'Workspace'})",
                    id="new-ses-title",
                )

                with Vertical(id="local-target-pane"):
                    yield Label("Target Directory or File Path", classes="field-label")
                    yield Input(value=str(self._default_root), id="new-ses-path")
                    yield Label("Create Subfolder in Target Directory", classes="field-label")
                    with Horizontal(classes="inline-row"):
                        yield Input(
                            placeholder="New folder name...",
                            id="new-subfolder-input",
                            classes="flex-input",
                        )
                        yield Button("+ Create Folder", id="mkdir-btn", classes="teal")
                    yield DirectoryTree(self._default_root, id="folder-tree")

                with Vertical(id="github-target-pane"):
                    yield Label("Repository URL or owner/repo", classes="field-label")
                    yield Input(
                        placeholder="owner/repo or https://github.com/owner/repo",
                        id="new-ses-gh-url",
                    )
                    yield Label("Branch (optional)", classes="field-label")
                    yield Input(placeholder="main", id="new-ses-gh-branch")

                yield Static("", id="new-ses-error")

            with Horizontal(classes="modal-footer"):
                yield Button("Cancel", id="new-ses-cancel", classes="ghost")
                yield Button("Create Session", id="new-ses-submit", classes="accent")

    def on_mount(self) -> None:
        self.query_one("#github-target-pane").display = False

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_directory_tree_directory_selected(self, evt: DirectoryTree.DirectorySelected) -> None:
        self.query_one("#new-ses-path", Input).value = str(evt.path)

    def on_directory_tree_file_selected(self, evt: DirectoryTree.FileSelected) -> None:
        self.query_one("#new-ses-path", Input).value = str(evt.path)

    def on_button_pressed(self, evt: Button.Pressed) -> None:
        bid = evt.button.id
        if bid == "new-ses-cancel":
            self.dismiss(None)
        elif bid == "mode-local-btn":
            self._source_type = "local"
            self.query_one("#mode-local-btn", Button).set_classes("chip-active")
            self.query_one("#mode-github-btn", Button).set_classes("ghost")
            self.query_one("#local-target-pane").display = True
            self.query_one("#github-target-pane").display = False
        elif bid == "mode-github-btn":
            self._source_type = "github"
            self.query_one("#mode-local-btn", Button).set_classes("ghost")
            self.query_one("#mode-github-btn", Button).set_classes("chip-active")
            self.query_one("#local-target-pane").display = False
            self.query_one("#github-target-pane").display = True
        elif bid == "mkdir-btn":
            self._create_subfolder()
        elif bid == "new-ses-submit":
            self._submit()

    def _create_subfolder(self) -> None:
        err_widget = self.query_one("#new-ses-error", Static)
        sub_name = self.query_one("#new-subfolder-input", Input).value.strip()
        if not sub_name or any(sep in sub_name for sep in ("/", "\\", "..")):
            err_widget.update("[#fb7185]Enter a valid subfolder name.[/#fb7185]")
            return
        base_raw = self.query_one("#new-ses-path", Input).value.strip()
        base = Path(base_raw).expanduser() if base_raw else self._default_root
        if base.is_file():
            base = base.parent
        new_dir = (base / sub_name).resolve()
        new_dir.mkdir(parents=True, exist_ok=True)
        self.query_one("#new-ses-path", Input).value = str(new_dir)
        self.query_one("#new-subfolder-input", Input).value = ""
        self.query_one("#folder-tree", DirectoryTree).path = new_dir
        err_widget.update(f"[#34d399]✓ Created {new_dir}[/#34d399]")

    def _submit(self) -> None:
        err_widget = self.query_one("#new-ses-error", Static)
        title_raw = self.query_one("#new-ses-title", Input).value.strip()
        if self._source_type == "github":
            url_raw = self.query_one("#new-ses-gh-url", Input).value.strip()
            if not url_raw:
                err_widget.update("[#fb7185]GitHub repository URL is required.[/#fb7185]")
                return
            normalized = normalize_github_url(url_raw)
            branch = self.query_one("#new-ses-gh-branch", Input).value.strip() or None
            repo_slug = normalized.rsplit("/", 1)[-1].removesuffix(".git")
            repo_dir = (self._home_dir / "repos" / repo_slug).resolve()
            self.dismiss(
                Session(
                    title=title_raw or repo_slug,
                    source_type="github",
                    project_root=str(repo_dir),
                    github_url=normalized,
                    github_branch=branch,
                )
            )
            return

        path_raw = self.query_one("#new-ses-path", Input).value.strip()
        candidate = Path(path_raw).expanduser().resolve() if path_raw else self._default_root
        if candidate.is_file():
            root_path = candidate.parent
            focus_file: str | None = candidate.name
        else:
            root_path = candidate
            focus_file = None
        root_path.mkdir(parents=True, exist_ok=True)
        default_title = focus_file or root_path.name or "Workspace"
        self.dismiss(
            Session(
                title=title_raw or default_title,
                source_type="local",
                project_root=str(root_path),
                focus_file=focus_file,
            )
        )


class ModelPickerModal(ModalScreen[bool]):
    """Kilo-style split-pane provider + live model selector."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, settings: OrrivenSettings) -> None:
        super().__init__()
        self._settings = settings
        arch_prefix = settings.llm.architect.model.split("/", 1)[0]
        resolved = resolve_provider_id(arch_prefix)
        self._selected_provider = (
            resolved if resolved in PROVIDER_CATALOG else next(iter(PROVIDER_CATALOG))
        )

    def compose(self) -> ComposeResult:
        spec = PROVIDER_CATALOG[self._selected_provider]
        with Vertical(classes="modal-backdrop"), Vertical(classes="modal-card"):
            with Vertical(classes="modal-header-row"):
                yield Static("◈ Providers & Model Routing", classes="modal-title")
                yield Static(
                    "Select a provider on the left and a model on the right · Saved to ~/.orriven",
                    classes="modal-subtitle",
                )

            with Horizontal(classes="split-pickers"):
                with Vertical(classes="picker-col"):
                    yield Label("Providers", classes="field-label")
                    yield OptionList(id="mp-providers-list")
                with Vertical(classes="picker-col-last"):
                    yield Label("Models", classes="field-label")
                    yield OptionList(id="mp-models-list")

            yield Label("API Key (leave blank to keep stored key)", classes="field-label")
            with Horizontal(classes="inline-row"):
                yield Input(
                    placeholder="Paste API key...",
                    password=True,
                    id="mp-api-key",
                    classes="flex-input",
                )
                yield Button("Fetch Live", id="mp-discover", classes="teal")

            yield Label("Architect / Active Model", classes="field-label")
            yield Input(value=self._settings.llm.architect.model, id="mp-arch")
            yield Input(
                value=self._settings.llm.architect.api_base or (spec.default_api_base or ""),
                placeholder="Optional custom API base URL...",
                id="mp-api-base",
            )
            yield Static("", id="mp-status")

            with Horizontal(classes="modal-footer"):
                yield Button("Cancel", id="mp-cancel", classes="ghost")
                yield Button("Apply Model", id="mp-save", classes="accent")

    def on_mount(self) -> None:
        plist = self.query_one("#mp-providers-list", OptionList)
        sel_idx = 0
        for idx, (pid, spec) in enumerate(PROVIDER_CATALOG.items()):
            mark = (
                "[#34d399]●[/#34d399]"
                if is_provider_configured(spec)
                else "[#687082]○[/#687082]"
            )
            plist.add_option(Option(f"{mark} {spec.label}", id=pid))
            if pid == self._selected_provider:
                sel_idx = idx
        plist.highlighted = sel_idx
        self._populate_preset_models(self._selected_provider)

    def action_cancel(self) -> None:
        self.dismiss(False)

    def _populate_preset_models(self, pid: str) -> None:
        spec = PROVIDER_CATALOG.get(pid)
        if spec is None:
            return
        mlist = self.query_one("#mp-models-list", OptionList)
        mlist.clear_options()
        self.query_one("#mp-api-base", Input).value = spec.default_api_base or ""
        self.query_one("#mp-status", Static).update(
            "[#687082]Click 'Fetch Models' for live provider models or type an ID below.[/#687082]"
        )

    def on_option_list_option_selected(self, evt: OptionList.OptionSelected) -> None:
        oid = evt.option.id
        if not oid:
            return
        if evt.option_list.id == "mp-providers-list":
            self._selected_provider = oid
            self._populate_preset_models(oid)
        elif evt.option_list.id == "mp-models-list":
            self.query_one("#mp-arch", Input).value = oid
            self.query_one("#mp-status", Static).update(
                f"[#2ec4b6]✓ Selected model: {oid}[/#2ec4b6]"
            )

    def on_button_pressed(self, evt: Button.Pressed) -> None:
        bid = evt.button.id
        if bid == "mp-cancel":
            self.dismiss(False)
        elif bid == "mp-discover":
            self.run_worker(self._discover(), exclusive=True)
        elif bid == "mp-save":
            self._save()

    async def _discover(self) -> None:
        status = self.query_one("#mp-status", Static)
        api_key = self.query_one("#mp-api-key", Input).value.strip() or None
        api_base = self.query_one("#mp-api-base", Input).value.strip() or None
        status.update("[#2ec4b6]◐ Querying provider models...[/#2ec4b6]")
        try:
            res = await discover_provider_models(
                provider=self._selected_provider,
                api_key=api_key,
                api_base=api_base,
                llm_settings=self._settings.llm,
            )
            mlist = self.query_one("#mp-models-list", OptionList)
            mlist.clear_options()
            chats = [
                m
                for m in res["models"]
                if m["kind"] == "chat" and m.get("source") == "live"
            ]
            for m in chats[:30]:
                mlist.add_option(Option(f"{m['id']}  [#34d399]live[/#34d399]", id=m["id"]))
            if chats:
                status.update(f"[#34d399]✓ Loaded {len(chats)} live chat model(s).[/#34d399]")
            else:
                status.update(
                    "[#f59e0b]No live models returned; enter a custom model ID manually.[/#f59e0b]"
                )
        except Exception as exc:
            status.update(f"[#fb7185]Error: {exc}[/#fb7185]")

    def _save(self) -> None:
        api_key = self.query_one("#mp-api-key", Input).value.strip() or None
        api_base = self.query_one("#mp-api-base", Input).value.strip() or None
        arch = self.query_one("#mp-arch", Input).value.strip() or None
        apply_initial_setup(
            source="cli",
            home_dir=self._settings.home_dir,
            acknowledged_risk=True,
            permission_profile=infer_permission_profile(self._settings.sandbox),
            provider=self._selected_provider,
            api_key=api_key,
            api_base=api_base,
            architect_model=arch,
        )
        self.dismiss(True)


class SetupWizardModal(ModalScreen[bool]):
    """Stepped OpenClaw-style onboarding & security setup synced with Web Workbench."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, settings: OrrivenSettings) -> None:
        super().__init__()
        self._settings = settings
        arch_prefix = settings.llm.architect.model.split("/", 1)[0]
        resolved = resolve_provider_id(arch_prefix)
        self._provider = resolved if resolved in PROVIDER_CATALOG else "gemini"
        self._profile: PermissionProfileId = (
            settings.setup.permission_profile
            if settings.setup.completed
            else infer_permission_profile(settings.sandbox)
        )
        self._autonomy: AutonomyMode = settings.coordinator.autonomy
        self._step = 1

    def compose(self) -> ComposeResult:
        spec = PROVIDER_CATALOG[self._provider]
        sb = self._settings.sandbox
        with Vertical(classes="modal-backdrop"), Vertical(classes="modal-card"):
            with Vertical(classes="modal-header-row"):
                yield Static("◈ Orriven Setup & Onboarding", classes="modal-title")
                yield Static(
                    f"Shared config: {self._settings.home_dir} · synced with Web Workbench",
                    classes="modal-subtitle",
                )

            with Horizontal(classes="step-tabs"):
                yield Button("1 · Profile", id="sw-tab-1", classes="chip-active")
                yield Button("2 · Permissions", id="sw-tab-2", classes="ghost")
                yield Button("3 · Provider & Key", id="sw-tab-3", classes="ghost")

            with VerticalScroll(classes="modal-scroll"):
                with Vertical(id="sw-step-1"):
                    yield Static(
                        "Orriven executes autonomous agents across files, terminal, browser tabs, "
                        "desktop UI, and MCP integrations according to your chosen security tier.",
                        classes="page-section",
                    )
                    yield Label("Choose Security & Autonomy Profile", classes="field-label")
                    yield OptionList(id="sw-profile-list")

                with Vertical(id="sw-step-2"):
                    yield Label("Capability Overrides", classes="field-label")
                    with Horizontal(classes="switch-row"):
                        yield Label("Host PC Inspect", classes="switch-label")
                        yield Switch(value=sb.allow_pc_access, id="sw-pc-access")
                    with Horizontal(classes="switch-row"):
                        yield Label("Host Commands & Apps", classes="switch-label")
                        yield Switch(value=sb.allow_pc_exec, id="sw-pc-exec")
                    with Horizontal(classes="switch-row"):
                        yield Label("Desktop GUI Control", classes="switch-label")
                        yield Switch(value=sb.allow_pc_desktop, id="sw-pc-desktop")
                    with Horizontal(classes="switch-row"):
                        yield Label("Collaborative Browser", classes="switch-label")
                        yield Switch(value=sb.browser_enabled, id="sw-browser")
                    with Horizontal(classes="switch-row"):
                        yield Label("MCP Tool Servers", classes="switch-label")
                        yield Switch(value=sb.allow_mcp, id="sw-mcp")
                    yield Label("Execution Autonomy", classes="field-label")
                    yield OptionList(
                        Option("auto     Apply edits & run autonomous steps", id="auto"),
                        Option("guarded  Review high-impact proposals before merge", id="guarded"),
                        Option(
                            "copilot  Interactive checkpoints before applying edits", id="copilot"
                        ),
                        id="sw-autonomy-list",
                    )
                    yield Label("Default Budget (USD)", classes="field-label")
                    yield Input(
                        value=str(self._settings.coordinator.default_budget_usd),
                        id="sw-budget",
                    )

                with Vertical(id="sw-step-3"):
                    yield Label("LLM Provider", classes="field-label")
                    yield OptionList(id="sw-provider-list")
                    yield Label("API Key (masked — blank uses environment)", classes="field-label")
                    yield Input(
                        placeholder="Paste API key...",
                        password=True,
                        id="sw-api-key",
                    )
                    yield Label("Custom API Base URL (optional)", classes="field-label")
                    yield Input(value=spec.default_api_base or "", id="sw-api-base")

                yield Static("", id="sw-status")

            with Horizontal(classes="modal-footer"):
                yield Button("Skip", id="sw-skip", classes="ghost")
                yield Button("Next ▸", id="sw-next", classes="teal")
                yield Button("Save & Enter", id="sw-save", classes="accent")

    def on_mount(self) -> None:
        prof_list = self.query_one("#sw-profile-list", OptionList)
        for pid, spec in PERMISSION_PROFILES.items():
            mark = "▸ " if pid == self._profile else "  "
            prof_list.add_option(Option(f"{mark}{spec.label} ({pid})", id=pid))
        prof_list.add_option(Option("  Custom Permissions (custom)", id="custom"))

        ready = set(detect_configured_providers())
        prov_list = self.query_one("#sw-provider-list", OptionList)
        sel_idx = 0
        for idx, (pid, pspec) in enumerate(PROVIDER_CATALOG.items()):
            dot = "[#34d399]●[/#34d399]" if pid in ready else "[#687082]○[/#687082]"
            prov_list.add_option(Option(f"{dot} {pspec.label} ({pid})", id=pid))
            if pid == self._provider:
                sel_idx = idx
        prov_list.highlighted = sel_idx
        self._show_step(1)

    def action_cancel(self) -> None:
        self.dismiss(False)

    def _show_step(self, step: int) -> None:
        self._step = max(1, min(3, step))
        for idx in (1, 2, 3):
            self.query_one(f"#sw-step-{idx}").display = idx == self._step
            self.query_one(f"#sw-tab-{idx}", Button).set_classes(
                "chip-active" if idx == self._step else "ghost"
            )
        self.query_one("#sw-next", Button).display = self._step < 3

    def set_profile(self, prof: PermissionProfileId) -> None:
        self._profile = prof
        apply_profile_switches(self, "sw", prof)
        spec = PERMISSION_PROFILES.get(prof)
        if spec is not None:
            self._autonomy = spec.default_autonomy

    def set_provider(self, pid: str) -> None:
        if pid in PROVIDER_CATALOG:
            self._provider = pid
            pspec = PROVIDER_CATALOG[pid]
            self.query_one("#sw-api-base", Input).value = pspec.default_api_base or ""

    def on_option_list_option_selected(self, evt: OptionList.OptionSelected) -> None:
        oid = evt.option.id
        if not oid:
            return
        if evt.option_list.id == "sw-profile-list" and oid in (
            "full",
            "coding",
            "strict",
            "custom",
        ):
            self.set_profile(oid)  # type: ignore[arg-type]
            self.query_one("#sw-status", Static).update(
                f"[#2ec4b6]Selected profile: {oid}[/#2ec4b6]"
            )
        elif evt.option_list.id == "sw-autonomy-list" and oid in ("auto", "guarded", "copilot"):
            self._autonomy = oid  # type: ignore[assignment]
            self.query_one("#sw-status", Static).update(
                f"[#2ec4b6]Selected autonomy: {oid}[/#2ec4b6]"
            )
        elif evt.option_list.id == "sw-provider-list":
            self.set_provider(oid)
            self.query_one("#sw-status", Static).update(
                f"[#2ec4b6]Selected provider: {oid}[/#2ec4b6]"
            )

    def on_button_pressed(self, evt: Button.Pressed) -> None:
        bid = evt.button.id
        if bid == "sw-tab-1":
            self._show_step(1)
        elif bid == "sw-tab-2":
            self._show_step(2)
        elif bid == "sw-tab-3":
            self._show_step(3)
        elif bid == "sw-next":
            self._show_step(self._step + 1)
        elif bid == "sw-skip":
            apply_initial_setup(
                source="cli",
                home_dir=self._settings.home_dir,
                acknowledged_risk=True,
                skip=True,
            )
            self.dismiss(True)
        elif bid == "sw-save":
            self._save_setup()

    def _save_setup(self) -> None:
        sb_mode = "docker" if self._profile == "strict" else "local"
        sandbox_overrides: dict[str, Any] = {
            "mode": sb_mode,
            "allow_pc_access": self.query_one("#sw-pc-access", Switch).value,
            "allow_pc_exec": self.query_one("#sw-pc-exec", Switch).value,
            "allow_pc_desktop": self.query_one("#sw-pc-desktop", Switch).value,
            "browser_enabled": self.query_one("#sw-browser", Switch).value,
            "allow_mcp": self.query_one("#sw-mcp", Switch).value,
        }
        api_key = self.query_one("#sw-api-key", Input).value.strip() or None
        api_base = self.query_one("#sw-api-base", Input).value.strip() or None
        try:
            budget = float(self.query_one("#sw-budget", Input).value.strip() or "5.0")
        except ValueError:
            budget = 5.0
        apply_initial_setup(
            source="cli",
            home_dir=self._settings.home_dir,
            acknowledged_risk=True,
            permission_profile=self._profile,
            sandbox_overrides=sandbox_overrides,
            autonomy=self._autonomy,
            default_budget_usd=budget,
            provider=self._provider,
            api_key=api_key,
            api_base=api_base,
        )
        self.dismiss(True)
