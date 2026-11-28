"""Minimal obsidian/daylight visual grammar for Orriven CLI & TUI."""

from __future__ import annotations

import contextlib
import re
import sys
from typing import Literal

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.theme import Theme as RichTheme

_CLI_SIM_INTENT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:start|run|launch|open|create|make|build|design)\s+"
    r"(?:a\s+|an\s+|the\s+|my\s+|new\s+)?"
    r"(?:(?:2d|3d|hybrid|interactive|physics|chemistry|biological|ecological|particle|world)\s+)*"
    r"simulations?\b",
    re.IGNORECASE,
)
_CLI_CODE_TASK_MARKERS = re.compile(
    r"(?:\.[a-z0-9]{1,5}\b|\b(?:test|tests|script|scripts|code|repo|repository|file|files|"
    r"bug|bugs|fix|refactor|class|function|endpoint|api|module|cli|docs)\b)",
    re.IGNORECASE,
)


def web_workbench_url(host: str, port: int, *, tab: str | None = None) -> str:
    """Return a clean localhost-friendly Web Workbench URL (optionally scoped to a tab)."""
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    base = f"http://{display_host}:{port}"
    return f"{base}/?tab={tab}" if tab else base


def is_cli_simulation_request(text: str) -> bool:
    """Detect explicit requests to launch an interactive simulation rather than edit code."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    if cleaned.lower() in {"sim", "simulation", "simulations"}:
        return True
    return bool(_CLI_SIM_INTENT_RE.match(cleaned) and not _CLI_CODE_TASK_MARKERS.search(cleaned))


def make_cli_simulation_notice(host: str, port: int) -> Panel:
    """Build a Rich notice explaining that simulations run only in the Web Workbench."""
    sim_url = web_workbench_url(host, port, tab="simulation")
    body = Text()
    body.append(
        "Simulations are disabled in the Orriven CLI and run only in the Web Workbench "
        "(Simulation Lab).\n\n"
    )
    body.append("Open Web Workbench: ", style="bold")
    body.append(sim_url, style=f"bold underline {TEAL} link {sim_url}")
    body.append("\nLaunch server & browser: ", style=MUTED)
    body.append("orriven ui --open", style=f"bold {EMBER}")
    body.append("  (or type ", style=MUTED)
    body.append("/ui", style=f"bold {EMBER}")
    body.append(" inside TUI)", style=MUTED)
    return Panel(
        body,
        title=f"[bold {EMBER}]Simulations Require Web Workbench[/bold {EMBER}]",
        border_style=EMBER,
        padding=(0, 1),
    )

EMBER = "#e07038"
EMBER_BRIGHT = "#f59e0b"
TEAL = "#2ec4b6"
COBALT = "#60a5fa"
EMERALD = "#34d399"
ROSE = "#fb7185"
MUTED = "#687082"
HAIRLINE = "#252a36"
SURFACE_DARK = "#12151c"
BG_DARK = "#0b0c10"

ORRIVEN_RICH_THEME = RichTheme(
    {
        "brand": f"bold {EMBER}",
        "brand.accent": f"bold {TEAL}",
        "ok": f"bold {EMERALD}",
        "warn": f"bold {EMBER_BRIGHT}",
        "err": f"bold {ROSE}",
        "info": COBALT,
        "muted": MUTED,
    }
)

def ensure_utf8_stdio() -> None:
    """Reconfigure standard text streams to UTF-8 so cp1252 terminals do not crash."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure") and hasattr(stream, "buffer"):
            with contextlib.suppress(Exception):
                stream.reconfigure(encoding="utf-8", errors="replace")


ensure_utf8_stdio()
console = Console(theme=ORRIVEN_RICH_THEME)

ORRIVEN_WORDMARK_LINES = (
    " ██████  ██████  ██████  ██ ██    ██ ███████ ███    ██",
    "██    ██ ██   ██ ██   ██ ██ ██    ██ ██      ████   ██",
    "██    ██ ██████  ██████  ██ ██    ██ █████   ██ ██  ██",
    "██    ██ ██   ██ ██   ██ ██  ██  ██  ██      ██  ██ ██",
    " ██████  ██   ██ ██   ██ ██   ████   ███████ ██   ████",
)


def make_brand_text(*, version: str, subtitle: str = "") -> Text:
    """Create a calm geometric two-tone Orriven wordmark without heavy outer chrome."""
    out = Text()
    for idx, line in enumerate(ORRIVEN_WORDMARK_LINES):
        mid = len(line) // 2
        out.append(line[:mid], style=f"bold {EMBER}")
        out.append(line[mid:], style=f"bold {TEAL}" if idx in (1, 2) else f"bold {EMBER}")
        out.append("\n")
    out.append("◈ orriven ", style=f"bold {EMBER}")
    out.append(f"v{version}", style=f"{TEAL}")
    if subtitle:
        out.append(f"  ·  {subtitle}", style=MUTED)
    return out


def make_brand_banner(
    *,
    version: str,
    subtitle: str = "Autonomous multi-agent AI workbench",
    status_line: str = "",
) -> Panel:
    """Minimal borderless-feel CLI header block matching Kilo / OpenClaw restraint."""
    body = make_brand_text(version=version, subtitle=subtitle)
    if status_line:
        body.append(f"\n{status_line}", style=MUTED)
    return Panel(body, box=box.HORIZONTALS, border_style=HAIRLINE, padding=(0, 1))


def make_styled_table(
    title: str,
    *columns: tuple[str, Literal["left", "right", "center"]],
) -> Table:
    """Construct a clean hairline Rich table with zero visual noise."""
    table = Table(
        title=f"[bold {EMBER}]{title}[/bold {EMBER}]",
        title_justify="left",
        box=box.SIMPLE_HEAD,
        show_header=True,
        header_style=f"bold {TEAL}",
        border_style=HAIRLINE,
        pad_edge=False,
        expand=False,
    )
    for col_name, just in columns:
        table.add_column(col_name, justify=just)
    return table


def format_badge(label: str, *, ok: bool | None = None) -> str:
    """Return crisp status indicator text."""
    if ok is True:
        return f"[{EMERALD}]✓ {label}[/{EMERALD}]"
    if ok is False:
        return f"[{ROSE}]○ {label}[/{ROSE}]"
    return f"[{EMBER_BRIGHT}]◐ {label}[/{EMBER_BRIGHT}]"
