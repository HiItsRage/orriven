"""Path-jailed agent tools and scrubbed subprocess command runner."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from orriven.core.config import SandboxSettings
from orriven.core.proc import run_subprocess
from orriven.workspace.models import PathJail, WorkspaceViolationError

BLOCKED_ENV_PATTERNS = ("API_KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "ORRIVEN_")
BLOCKED_CMD_PATTERNS = (
    r"\brm\s+-rf\s+/",
    r"\bmkfs\b",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bformat\s+[a-zA-Z]:",
)

AGENT_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and subdirectories inside the assigned workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative directory path."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read text contents from a file in the assigned workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file in the assigned workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_dir",
            "description": (
                "Create a folder (and parent folders) to structure a clean environment."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative folder path to create.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_file",
            "description": (
                "Delete a temporary or scratch file so clutter is withheld from Orriven."
            ),
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact substring inside an existing workspace file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "target": {"type": "string"},
                    "replacement": {"type": "string"},
                },
                "required": ["path", "target", "replacement"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search for a regex pattern across files in the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": (
                "Load the full domain skill playbook, craft principles, anti-slop prohibitions, "
                "and verification checklist for a discipline (e.g. 'game-development', "
                "'software-engineering', 'frontend-web-craft', 'deep-research-rigor'). "
                "Call with skill_id='*' to list all available skills."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {
                        "type": "string",
                        "description": "Skill slug identifier or '*' to list catalog.",
                    }
                },
                "required": ["skill_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command inside the isolated workspace folder.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_blackboard",
            "description": "Read shared run contracts, conventions, and facts.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_blackboard",
            "description": (
                "Publish a shared convention or artifact summary to the group blackboard."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["key", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_message",
            "description": (
                "Send a structured message to a specific teammate (display_name or id), "
                "'orriven' (coordinator), or 'all' (general broadcast to every teammate)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "recipient_id": {
                        "type": "string",
                        "description": (
                            "Teammate display_name or instance_id for direct messages, "
                            "'orriven' for coordinator, or 'all' for a general team broadcast."
                        ),
                    },
                    "kind": {
                        "type": "string",
                        "enum": [
                            "handoff",
                            "request_info",
                            "provide_info",
                            "escalation",
                            "broadcast_decision",
                        ],
                    },
                    "summary": {"type": "string"},
                    "body": {"type": "string"},
                    "referenced_files": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["recipient_id", "kind", "summary", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_reassignment",
            "description": (
                "Escalate to Orriven when task skills don't fit, confidence is low, "
                "or the task should be split or swapped."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "request_type": {
                        "type": "string",
                        "enum": [
                            "request_reassignment",
                            "volunteer_transfer",
                            "propose_swap",
                            "request_split",
                        ],
                    },
                    "reason": {"type": "string"},
                    "recommended_category": {"type": "string"},
                    "target_node_id": {
                        "type": "string",
                        "description": "Target node ID for volunteer_transfer or propose_swap.",
                    },
                    "handoff_notes": {"type": "string"},
                },
                "required": ["request_type", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_work",
            "description": (
                "Present verified, high-confidence edits to Orriven for evaluation and reward. "
                "Withhold noisy drafts or speculative clutter."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
                    "verification_claims": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "withheld_notes": {
                        "type": "string",
                        "description": "Optional note on unverified items held back from Orriven.",
                    },
                },
                "required": ["summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scratch_workspace",
            "description": (
                "Manage internal private temporary scratch files/folders excluded from final "
                "proposals (action: write | read | list | mkdir | delete | promote)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["write", "read", "list", "mkdir", "delete", "promote"],
                    },
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "promote_to": {
                        "type": "string",
                        "description": "Target workspace path when action='promote'.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "share_folder",
            "description": (
                "Grant, revoke, or list cross-agent folder access inside your workspace so "
                "specific peer agents or groups can inspect or collaborate on a folder."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["grant", "revoke", "list"],
                    },
                    "path": {"type": "string"},
                    "target_agent": {
                        "type": "string",
                        "description": "Peer name, instance ID, 'group:<id>', or '*'.",
                    },
                    "permission": {
                        "type": "string",
                        "enum": ["read", "write"],
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "access_shared_folder",
            "description": (
                "Inspect or collaborate inside another agent's workspace folder that was shared "
                "with you via folder access grants."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "owner_agent": {"type": "string"},
                    "folder_path": {"type": "string"},
                    "action": {
                        "type": "string",
                        "enum": [
                            "list_dir",
                            "read_file",
                            "write_file",
                            "edit_file",
                            "create_dir",
                        ],
                    },
                    "file_path": {"type": "string"},
                    "content": {"type": "string"},
                    "target": {"type": "string"},
                    "replacement": {"type": "string"},
                },
                "required": ["owner_agent", "folder_path", "action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "organize_collective",
            "description": (
                "Organize agent groups dynamically: create_group, join_group, set_topology, "
                "categorize, set_access_tier, assign_role, or list_team."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "create_group",
                            "join_group",
                            "set_topology",
                            "categorize",
                            "set_access_tier",
                            "assign_role",
                            "list_team",
                        ],
                    },
                    "group_name": {"type": "string"},
                    "group_id": {"type": "string"},
                    "category": {"type": "string"},
                    "topology": {
                        "type": "string",
                        "enum": ["pipeline", "parallel_swarm", "critic_pair", "tournament"],
                    },
                    "target_agent": {"type": "string"},
                    "access_tier": {
                        "type": "string",
                        "enum": ["restricted", "contributor", "lead", "privileged"],
                    },
                    "role_label": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "divide_role",
            "description": (
                "Split your work into categorized parallel or sequential subtasks and assign "
                "specialized roles or peer owners cleanly."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "subtasks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "category": {"type": "string"},
                                "description": {"type": "string"},
                                "role_label": {"type": "string"},
                                "expected_artifacts": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                            },
                            "required": ["title", "category", "description"],
                        },
                    }
                },
                "required": ["subtasks"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_inspect",
            "description": (
                "Full host PC filesystem, process, app, and command access: system_info, "
                "find_apps, processes, list_dir, read_file, search_files, write_file, edit_file, "
                "create_dir, delete_file, open_target, run_command, or kill_process."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "system_info",
                            "find_apps",
                            "processes",
                            "list_dir",
                            "read_file",
                            "search_files",
                            "write_file",
                            "edit_file",
                            "create_dir",
                            "delete_file",
                            "open_target",
                            "run_command",
                            "kill_process",
                        ],
                    },
                    "path": {
                        "type": "string",
                        "description": "Host path, working directory, or URL.",
                    },
                    "query": {
                        "type": "string",
                        "description": "Filter, regex search pattern, or numeric PID.",
                    },
                    "content": {"type": "string"},
                    "target": {"type": "string"},
                    "replacement": {"type": "string"},
                    "command": {"type": "string", "description": "Shell command on host PC."},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_desktop",
            "description": (
                "Control currently open desktop windows, live screen, input, and clipboard: "
                "windows, focus_window, window_action, ui_children, screenshot, click, "
                "double_click, right_click, move, drag, scroll, type_text, press_key, hotkey, "
                "clipboard_get, clipboard_set."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "windows",
                            "focus_window",
                            "window_action",
                            "ui_children",
                            "screenshot",
                            "click",
                            "double_click",
                            "right_click",
                            "move",
                            "drag",
                            "scroll",
                            "type_text",
                            "press_key",
                            "hotkey",
                            "clipboard_get",
                            "clipboard_set",
                        ],
                    },
                    "window": {
                        "type": "string",
                        "description": "Title/process substring of an open window (or hwnd).",
                    },
                    "hwnd": {"type": "integer"},
                    "query": {
                        "type": "string",
                        "description": "Filter or minimize/maximize/restore/close.",
                    },
                    "x": {
                        "type": "integer",
                        "description": "Screen X (or relative if window set).",
                    },
                    "y": {
                        "type": "integer",
                        "description": "Screen Y (or relative if window set).",
                    },
                    "to_x": {"type": "integer"},
                    "to_y": {"type": "integer"},
                    "text": {"type": "string"},
                    "key": {
                        "type": "string",
                        "description": "Key or hotkey e.g. 'ctrl+l', 'enter'.",
                    },
                    "delta_y": {"type": "integer"},
                    "region": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "Optional [x, y, width, height] screen capture region.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Fast browserless online web search (no GUI browser window opened). Use FIRST "
                "for online research, documentation lookups, APIs, benchmarks, pricing, and "
                "fact verification. Supports running 1-4 queries concurrently."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Primary search query."},
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional batch of up to 4 concurrent queries.",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Results per query (1-15, default 8).",
                    },
                    "domain": {
                        "type": "string",
                        "description": "Optional domain filter (e.g. 'docs.python.org').",
                    },
                    "recency": {
                        "type": "string",
                        "enum": ["any", "day", "week", "month", "year"],
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": (
                "Fast browserless HTTP/HTTPS fetcher & readable Markdown extractor (no GUI "
                "browser launched). Reads web pages, docs, JSON APIs, and raw text concurrently "
                "across up to 5 URLs with start_offset pagination."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Target http/https URL."},
                    "urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional batch of up to 5 URLs to fetch concurrently.",
                    },
                    "extract_mode": {
                        "type": "string",
                        "enum": ["markdown", "text", "links", "json", "raw"],
                    },
                    "max_chars": {"type": "integer"},
                    "start_offset": {"type": "integer"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_tabs",
            "description": (
                "Full multi-window & multi-tab browser orchestrator (Chrome, Edge, Brave, "
                "Firefox, Zen, LibreWolf, etc.). Supports creating/managing dedicated Orriven "
                "browser windows across multiple agents (`open_window`, `windows`, `open` with "
                "`new_window` or `window_id`, `tile_windows`, `move_window`, `close_window`), "
                "tab collaboration (`list`, `activate`, `claim`, `release`, `close`), and "
                "locking/unlocking user input ONLY on Orriven-controlled windows (`lock`, "
                "`unlock`). Use `web_search` / `web_fetch` first for fast read-only research!"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list",
                            "windows",
                            "open",
                            "open_window",
                            "activate",
                            "claim",
                            "release",
                            "lock",
                            "unlock",
                            "tile_windows",
                            "move_window",
                            "close",
                            "close_window",
                        ],
                    },
                    "url": {"type": "string", "description": "URL for open / open_window."},
                    "tab_id": {"type": "string", "description": "Target browser tab ID."},
                    "window_id": {
                        "type": "string",
                        "description": "Target Orriven-managed window ID.",
                    },
                    "note": {
                        "type": "string",
                        "description": "Short purpose/handoff note visible to teammates.",
                    },
                    "background": {"type": "boolean"},
                    "new_window": {
                        "type": "boolean",
                        "description": "Open tab in a new dedicated Orriven browser window.",
                    },
                    "isolated": {
                        "type": "boolean",
                        "description": "Open in an isolated clean browser context/session.",
                    },
                    "lock_user": {
                        "type": "boolean",
                        "description": "Lock user mouse/keyboard control on this Orriven window.",
                    },
                    "lock_mode": {
                        "type": "string",
                        "enum": ["auto", "full", "page", "unlocked"],
                    },
                    "left": {"type": "integer"},
                    "top": {"type": "integer"},
                    "width": {"type": "integer"},
                    "height": {"type": "integer"},
                    "window_state": {
                        "type": "string",
                        "enum": ["normal", "maximized", "minimized"],
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_interact",
            "description": (
                "Full interactive browser control (CDP / WebDriver BiDi) on any controlled "
                "window or tab: navigate, snapshot, extract, click, double_click, right_click, "
                "hover, select_option, upload_file, type, press_key, scroll, wait, eval_js, "
                "set_viewport, cookies, back, forward, reload, or screenshot."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "navigate",
                            "snapshot",
                            "extract",
                            "click",
                            "double_click",
                            "right_click",
                            "hover",
                            "select_option",
                            "upload_file",
                            "type",
                            "press_key",
                            "scroll",
                            "wait",
                            "eval_js",
                            "set_viewport",
                            "cookies",
                            "back",
                            "forward",
                            "reload",
                            "screenshot",
                        ],
                    },
                    "tab_id": {"type": "string"},
                    "url": {"type": "string"},
                    "ref": {
                        "type": "string",
                        "description": "Element ref from snapshot (e.g. 'e1').",
                    },
                    "selector": {"type": "string", "description": "Optional CSS selector."},
                    "text": {"type": "string"},
                    "value": {
                        "type": "string",
                        "description": "Option value/label for select_option or mode for cookies.",
                    },
                    "file_paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "File path(s) for upload_file on input[type=file].",
                    },
                    "extract_mode": {
                        "type": "string",
                        "enum": ["markdown", "text", "links", "html"],
                    },
                    "js": {"type": "string"},
                    "key": {"type": "string"},
                    "wait_ms": {"type": "integer"},
                    "submit": {"type": "boolean"},
                    "delta_y": {"type": "integer"},
                    "width": {"type": "integer"},
                    "height": {"type": "integer"},
                    "full_page": {"type": "boolean"},
                    "max_chars": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    },
]


def scrubbed_env() -> dict[str, str]:
    """Return a copy of os.environ with API credentials and secrets removed."""
    return {
        k: v
        for k, v in os.environ.items()
        if not any(pat in k.upper() for pat in BLOCKED_ENV_PATTERNS)
    }


class SandboxCommandResult(BaseModel):
    """Structured command execution result displayed in sandbox cards and tool outputs."""

    command: str
    cwd: str
    shell: str
    sandbox_mode: str
    exit_code: int
    duration_ms: float
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    blocked: bool = False

    def to_tool_text(self, max_bytes: int = 65_536) -> str:
        """Render classic `exit=N\\nstdout\\nstderr` text for LLM tool responses."""
        if self.timed_out:
            return f"Command timed out ({self.duration_ms:.0f}ms)"
        combined = f"exit={self.exit_code}\n{self.stdout}\n{self.stderr}".strip()
        return combined[:max_bytes]


_PS_HINT_RE = re.compile(
    r"(^|\s)(Get-|Set-|New-|Remove-|Select-|Where-Object|ForEach-Object|"
    r"Write-Output|Write-Host|Invoke-|\$env:|\$[A-Za-z_])",
    re.IGNORECASE,
)


def _detect_shell_invocation(
    command: str, *, prefer_powershell: bool = False
) -> tuple[list[str] | str, str, bool]:
    """Pick clean shell command invocation and label."""
    if os.name == "nt":
        wants_ps = prefer_powershell or bool(_PS_HINT_RE.search(command))
        if wants_ps:
            ps_exe = shutil.which("pwsh") or shutil.which("powershell")
            if ps_exe:
                label = "pwsh" if "pwsh" in Path(ps_exe).name.lower() else "powershell"
                return [ps_exe, "-NoProfile", "-Command", command], label, False
        return command, "cmd", True
    return command, "sh", True


async def execute_sandbox_command(
    command: str,
    cwd: Path,
    sandbox: SandboxSettings | None = None,
    *,
    prefer_powershell: bool = False,
) -> SandboxCommandResult:
    """Execute a shell/PowerShell command inside a sandboxed directory or container."""
    cfg = sandbox or SandboxSettings()
    resolved_cwd = cwd.resolve()
    for pat in BLOCKED_CMD_PATTERNS:
        if re.search(pat, command):
            raise WorkspaceViolationError(f"Blocked unsafe command: {command}")

    started = time.perf_counter()
    if cfg.mode == "docker":
        net_flag = ["--network", "none"] if cfg.docker_network_disabled else []
        res = await run_subprocess(
            [
                "docker",
                "run",
                "--rm",
                *net_flag,
                "-v",
                f"{resolved_cwd}:/workspace",
                "-w",
                "/workspace",
                cfg.docker_image,
                "sh",
                "-c",
                command,
            ],
            timeout=cfg.command_timeout_s,
        )
        shell_label = "docker"
    else:
        invocation, shell_label, use_shell = _detect_shell_invocation(
            command, prefer_powershell=prefer_powershell
        )
        res = await run_subprocess(
            invocation,
            cwd=resolved_cwd,
            env=scrubbed_env(),
            shell=use_shell,
            timeout=cfg.command_timeout_s,
        )

    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    out = res.stdout.decode("utf-8", errors="replace")[: cfg.max_output_bytes]
    err = res.stderr.decode("utf-8", errors="replace")[: cfg.max_output_bytes]
    return SandboxCommandResult(
        command=command,
        cwd=str(resolved_cwd),
        shell=shell_label,
        sandbox_mode=cfg.mode,
        exit_code=res.returncode,
        duration_ms=duration_ms,
        stdout=out,
        stderr=err,
        timed_out=res.timed_out,
    )


class ToolExecutor:
    """Executes path-jailed file, scratch, and command tools inside an agent workspace."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        sandbox: SandboxSettings | None = None,
    ) -> None:
        self.jail = PathJail(workspace_root)
        self.sandbox = sandbox or SandboxSettings()
        self.files_touched: list[str] = []
        self.last_command_result: SandboxCommandResult | None = None

    def list_dir(self, path: str = ".") -> str:
        target = self.jail.resolve_path(path)
        if not target.is_dir():
            return f"Not a directory: {path}"
        entries = []
        for entry in sorted(target.iterdir()):
            if entry.name == ".orriven" or entry.name == ".git":
                continue
            kind = "dir" if entry.is_dir() else "file"
            entries.append(f"{kind}\t{entry.relative_to(self.jail.root).as_posix()}")
        return "\n".join(entries) if entries else "(empty directory)"

    def read_file(self, path: str, start_line: int = 1, end_line: int = 200) -> str:
        target = self.jail.resolve_path(path)
        if not target.is_file():
            return f"File not found: {path}"
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        start_idx = max(0, start_line - 1)
        end_idx = min(len(lines), end_line)
        numbered = [f"{i + 1}: {lines[i]}" for i in range(start_idx, end_idx)]
        return "\n".join(numbered)

    def write_file(self, path: str, content: str) -> str:
        target = self.jail.resolve_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        rel = target.relative_to(self.jail.root).as_posix()
        if rel not in self.files_touched:
            self.files_touched.append(rel)
        return f"Wrote {rel} ({len(content)} bytes)"

    def create_dir(self, path: str) -> str:
        target = self.jail.resolve_path(path)
        target.mkdir(parents=True, exist_ok=True)
        rel = target.relative_to(self.jail.root).as_posix()
        return f"Created folder {rel}/"

    def delete_file(self, path: str) -> str:
        target = self.jail.resolve_path(path)
        if not target.is_file():
            return f"File not found: {path}"
        rel = target.relative_to(self.jail.root).as_posix()
        target.unlink()
        if rel in self.files_touched:
            self.files_touched.remove(rel)
        return f"Deleted {rel}"

    def edit_file(self, path: str, target: str, replacement: str) -> str:
        file_path = self.jail.resolve_path(path)
        if not file_path.is_file():
            return f"File not found: {path}"
        text = file_path.read_text(encoding="utf-8")
        if target not in text:
            return f"Target text not found in {path}"
        updated = text.replace(target, replacement, 1)
        file_path.write_text(updated, encoding="utf-8")
        rel = file_path.relative_to(self.jail.root).as_posix()
        if rel not in self.files_touched:
            self.files_touched.append(rel)
        return f"Updated {rel}"

    def search_files(self, pattern: str, path: str = ".") -> str:
        root = self.jail.resolve_path(path)
        regex = re.compile(pattern)
        matches: list[str] = []
        candidates = [root] if root.is_file() else sorted(root.rglob("*"))
        for item in candidates:
            if not item.is_file():
                continue
            rel = item.relative_to(self.jail.root).as_posix()
            if rel.startswith((".git/", ".orriven/")):
                continue
            try:
                for idx, line in enumerate(item.read_text(encoding="utf-8").splitlines(), start=1):
                    if regex.search(line):
                        matches.append(f"{rel}:{idx}: {line.strip()}")
                        if len(matches) >= 50:
                            return "\n".join(matches)
            except UnicodeDecodeError:
                continue
        return "\n".join(matches) if matches else "No matches found."

    async def run_command_detailed(
        self, command: str, *, prefer_powershell: bool = False
    ) -> SandboxCommandResult:
        """Execute a sandboxed command and retain structured result metadata."""
        res = await execute_sandbox_command(
            command,
            self.jail.root,
            self.sandbox,
            prefer_powershell=prefer_powershell,
        )
        self.last_command_result = res
        return res

    async def run_command(self, command: str) -> str:
        res = await self.run_command_detailed(command)
        return res.to_tool_text(self.sandbox.max_output_bytes)


def parse_json_payload(text: str) -> dict[str, Any] | None:
    """Extract a JSON object from plain text or fenced markdown code block."""
    cleaned = text.strip()
    if not cleaned:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    candidate = fenced.group(1) if fenced else cleaned
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(candidate[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None
