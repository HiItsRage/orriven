"""Rich terminal markup renderer supporting Markdown, HTML colors/sizes, menus, tables & files."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from rich import box
from rich.console import Group, RenderableType
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from orriven.cli.theme import COBALT, EMBER, EMBER_BRIGHT, EMERALD, MUTED, ROSE, TEAL

_CALLOUT_STYLES: dict[str, tuple[str, str]] = {
    "NOTE": (COBALT, "Note"),
    "TIP": (TEAL, "Tip"),
    "IMPORTANT": (EMBER_BRIGHT, "Important"),
    "WARNING": (EMBER, "Warning"),
    "CAUTION": (ROSE, "Caution"),
}

_FONT_SIZE_MAP = {
    "1": "dim",
    "2": "dim",
    "3": "",
    "4": "bold",
    "5": "bold underline",
    "6": "bold reverse",
    "7": "bold reverse",
}

_DETAILS_RE = re.compile(
    r"<details(?:\s[^>]*)?>\s*<summary>(.*?)</summary>(.*?)</details>",
    re.IGNORECASE | re.DOTALL,
)
_TABLE_RE = re.compile(r"<table(?:\s[^>]*)?>(.*?)</table>", re.IGNORECASE | re.DOTALL)
_CALLOUT_RE = re.compile(
    r"^(?:>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\][^\n]*\n)((?:>\s?[^\n]*(?:\n|$))*)",
    re.IGNORECASE | re.MULTILINE,
)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_HTML_INLINE_TAG_RE = re.compile(
    r"<(span|font|mark|u|small|big|b|strong|i|em|code|kbd)\b([^>]*)>(.*?)</\1>",
    re.IGNORECASE | re.DOTALL,
)
_RICH_COLOR_RE = re.compile(
    r"\[((?:bold|italic|underline|strike|dim)?\s*"
    r"(?:red|green|blue|cyan|magenta|yellow|white|black|orange|"
    r"#[0-9a-fA-F]{3,6}|bold|italic|underline|dim|link=[^\]]+))\](.*?)\[/[^\]]*\]",
    re.DOTALL,
)


class _HTMLTableParser(HTMLParser):
    """Extract header and body rows cleanly from an HTML <table> fragment."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[tuple[bool, list[str]]] = []
        self._in_cell = False
        self._is_header = False
        self._current_row: list[str] = []
        self._cell_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low == "tr":
            self._current_row = []
        elif low in ("th", "td"):
            self._in_cell = True
            self._is_header = low == "th"
            self._cell_buf = []
        elif low == "br" and self._in_cell:
            self._cell_buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in ("th", "td") and self._in_cell:
            self._in_cell = False
            self._current_row.append("".join(self._cell_buf).strip())
        elif low == "tr" and self._current_row:
            self.rows.append((self._is_header, list(self._current_row)))
            self._current_row = []

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_buf.append(data)


def _normalize_color(raw: str) -> str:
    val = raw.strip().lower().rstrip(";")
    mapping = {
        "orange": "#e07038",
        "amber": "#fbbf24",
        "teal": "#2ec4b6",
        "emerald": "#34d399",
        "sky": "#38bdf8",
        "violet": "#a78bfa",
        "rose": "#fb7185",
        "gray": "#9aa4b2",
        "grey": "#9aa4b2",
    }
    if val in mapping:
        return mapping[val]
    if re.fullmatch(r"#[0-9a-f]{3,6}", val) or val in {
        "red",
        "green",
        "blue",
        "cyan",
        "magenta",
        "yellow",
        "white",
        "black",
    }:
        return val
    return ""


def _style_from_attrs(tag: str, attrs_str: str) -> str:
    low = tag.lower()
    if low == "mark":
        return f"bold black on {EMBER_BRIGHT}"
    if low == "u":
        return "underline"
    if low == "small":
        return f"dim {MUTED}"
    if low == "big":
        return "bold"
    if low in ("b", "strong"):
        return "bold"
    if low in ("i", "em"):
        return "italic"
    if low in ("code", "kbd"):
        return f"bold {TEAL}"

    styles: list[str] = []
    color_match = re.search(r'color\s*[:=]\s*["\']?([^;"\'\s>]+)', attrs_str, re.IGNORECASE)
    if color_match and (col := _normalize_color(color_match.group(1))):
        styles.append(col)
    bg_match = re.search(
        r'background(?:-color)?\s*[:=]\s*["\']?([^;"\'\s>]+)', attrs_str, re.IGNORECASE
    )
    if bg_match and (bg := _normalize_color(bg_match.group(1))):
        styles.append(f"on {bg}")
    size_match = re.search(
        r'(?:font-size\s*:\s*(\d+(?:\.\d+)?)\s*(px|em|rem)?|size\s*=\s*["\']?([1-7]))',
        attrs_str,
        re.IGNORECASE,
    )
    if size_match:
        if size_match.group(3):
            extra = _FONT_SIZE_MAP.get(size_match.group(3), "")
            if extra:
                styles.append(extra)
        elif size_match.group(1):
            num = float(size_match.group(1))
            unit = (size_match.group(2) or "px").lower()
            px = num * 14 if unit in ("em", "rem") else num
            if px >= 16:
                styles.append("bold")
            elif px <= 11:
                styles.append("dim")
    if re.search(r"font-weight\s*:\s*(?:bold|[6-9]00)", attrs_str, re.IGNORECASE):
        styles.append("bold")
    if re.search(r"font-style\s*:\s*italic", attrs_str, re.IGNORECASE):
        styles.append("italic")
    if re.search(r"text-decoration\s*:\s*underline", attrs_str, re.IGNORECASE):
        styles.append("underline")
    return " ".join(dict.fromkeys(styles))


def _resolve_file_url(href: str, project_root: Path | None) -> str:
    if href.startswith(("http://", "https://", "mailto:", "file://")):
        return href
    clean_href = re.sub(r"(#L\d+(?:-L?\d+)?|:\d+(?::\d+)?)$", "", href)
    if project_root is not None and not Path(clean_href).is_absolute():
        return (project_root / clean_href).resolve().as_uri()
    if Path(clean_href).is_absolute():
        return Path(clean_href).resolve().as_uri()
    return href


def _convert_inline_to_rich_markup(line: str, project_root: Path | None) -> str:
    """Convert HTML inline spans/colors/links & markdown links on one line to Rich markup."""
    escaped = line

    def _replace_link(match: re.Match[str]) -> str:
        label, href = match.group(1), match.group(2)
        resolved = _resolve_file_url(href, project_root)
        is_web = href.startswith(("http://", "https://", "mailto:"))
        is_file = href.startswith("file://") or not is_web
        color = "#38bdf8" if is_file else TEAL
        return f"[link={resolved}][bold {color}]{label}[/bold {color}][/link]"

    escaped = _MD_LINK_RE.sub(_replace_link, escaped)
    escaped = re.sub(
        r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
        lambda m: f"[link={_resolve_file_url(m.group(1), project_root)}]"
        f"[bold #38bdf8]{m.group(2)}[/bold #38bdf8][/link]",
        escaped,
        flags=re.IGNORECASE | re.DOTALL,
    )

    # Iteratively unwrap nested inline HTML style tags from inside out
    for _ in range(4):
        updated = _HTML_INLINE_TAG_RE.sub(
            lambda m: (
                f"[{st}]{m.group(3)}[/{st}]"
                if (st := _style_from_attrs(m.group(1), m.group(2)))
                else m.group(3)
            ),
            escaped,
        )
        if updated == escaped:
            break
        escaped = updated

    # Clean simple markdown bold/italic on Rich markup lines cleanly
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"[bold]\1[/bold]", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"[italic]\1[/italic]", escaped)
    escaped = re.sub(r"~~([^~]+)~~", r"[strike]\1[/strike]", escaped)
    escaped = re.sub(r"`([^`\n]+)`", rf"[bold {TEAL}]\1[/bold {TEAL}]", escaped)
    return html.unescape(escaped)


def _preprocess_html_blocks(text: str, project_root: Path | None) -> str:
    """Normalize basic structural HTML (headings, lists, hr, br, blockquote, anchors)."""
    out = text
    out = re.sub(
        r"<h([1-6])[^>]*>(.*?)</h\1>",
        lambda m: f"\n{'#' * int(m.group(1))} {m.group(2).strip()}\n",
        out,
        flags=re.IGNORECASE | re.DOTALL,
    )
    out = re.sub(r"<hr\s*/?>", "\n---\n", out, flags=re.IGNORECASE)
    out = re.sub(r"<br\s*/?>", "  \n", out, flags=re.IGNORECASE)
    out = re.sub(
        r"<li[^>]*>(.*?)</li>",
        lambda m: f"- {m.group(1).strip()}\n",
        out,
        flags=re.IGNORECASE | re.DOTALL,
    )
    out = re.sub(r"</?(?:ul|ol|p|div|section|nav|menu)[^>]*>", "\n", out, flags=re.IGNORECASE)
    out = re.sub(
        r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
        lambda m: f"[{m.group(2).strip()}]({_resolve_file_url(m.group(1), project_root)})",
        out,
        flags=re.IGNORECASE | re.DOTALL,
    )

    def _rel_md_link(match: re.Match[str]) -> str:
        label, href = match.group(1), match.group(2)
        return f"[{label}]({_resolve_file_url(href, project_root)})"

    out = _MD_LINK_RE.sub(_rel_md_link, out)
    return out


def _render_html_table(raw_table_inner: str) -> Table:
    parser = _HTMLTableParser()
    parser.feed(f"<table>{raw_table_inner}</table>")
    tbl = Table(box=box.ROUNDED, border_style="#2c3444", header_style=f"bold {TEAL}")
    if not parser.rows:
        return tbl
    header_rows = [cells for is_hdr, cells in parser.rows if is_hdr]
    body_rows = [cells for is_hdr, cells in parser.rows if not is_hdr]
    if not header_rows and body_rows:
        header_rows = [body_rows[0]]
        body_rows = body_rows[1:]
    col_count = max(
        len(header_rows[0]) if header_rows else 0,
        max((len(r) for r in body_rows), default=0),
    )
    headers = header_rows[0] if header_rows else [f"Col {i + 1}" for i in range(col_count)]
    for i in range(col_count):
        tbl.add_column(headers[i] if i < len(headers) else "")
    for row in body_rows:
        padded = [row[i] if i < len(row) else "" for i in range(col_count)]
        tbl.add_row(*padded)
    return tbl


def _render_plain_segment(segment: str, project_root: Path | None) -> list[RenderableType]:
    cleaned = _preprocess_html_blocks(segment, project_root).strip()
    if not cleaned:
        return []

    out: list[RenderableType] = []
    pos = 0
    for match in _CALLOUT_RE.finditer(cleaned):
        if match.start() > pos:
            out.extend(_render_markdown_or_colored(cleaned[pos : match.start()], project_root))
        kind = match.group(1).upper()
        border_col, label = _CALLOUT_STYLES.get(kind, (COBALT, kind.title()))
        body_lines = [
            re.sub(r"^>\s?", "", ln) for ln in match.group(2).splitlines() if ln.strip()
        ]
        inner = _render_markdown_or_colored("\n".join(body_lines), project_root)
        renderable: RenderableType = (
            Group(*inner) if len(inner) > 1 else (inner[0] if inner else Text(""))
        )
        out.append(Panel(renderable, title=label, border_style=border_col, padding=(0, 1)))
        pos = match.end()

    if pos < len(cleaned):
        out.extend(_render_markdown_or_colored(cleaned[pos:], project_root))
    return out


def _render_markdown_or_colored(segment: str, project_root: Path | None) -> list[RenderableType]:
    stripped = segment.strip()
    if not stripped:
        return []

    # Split cleanly around fenced code blocks so code fences keep pure syntax highlighting
    fence_re = re.compile(r"(```[\s\S]*?```)", re.MULTILINE)
    parts = fence_re.split(stripped)
    renderables: list[RenderableType] = []
    for part in parts:
        chunk = part.strip()
        if not chunk:
            continue
        if chunk.startswith("```"):
            renderables.append(Markdown(chunk, code_theme="monokai", hyperlinks=True))
            continue

        has_rich_or_html_style = bool(
            _HTML_INLINE_TAG_RE.search(chunk) or _RICH_COLOR_RE.search(chunk)
        )
        if not has_rich_or_html_style:
            renderables.append(Markdown(chunk, code_theme="monokai", hyperlinks=True))
            continue

        # Render line-by-line keeping Markdown pipe tables cleanly intact
        buf_md: list[str] = []
        for ln in chunk.splitlines():
            line_has_style = bool(_HTML_INLINE_TAG_RE.search(ln) or _RICH_COLOR_RE.search(ln))
            if line_has_style and not ln.lstrip().startswith("|"):
                if buf_md:
                    renderables.append(
                        Markdown("\n".join(buf_md), code_theme="monokai", hyperlinks=True)
                    )
                    buf_md.clear()
                rich_line = _convert_inline_to_rich_markup(ln, project_root)
                try:
                    renderables.append(Text.from_markup(rich_line))
                except Exception:
                    renderables.append(Text(re.sub(r"<[^>]+>", "", ln)))
            else:
                # Strip inline HTML tags inside table cells cleanly
                clean_ln = re.sub(r"<[^>]+>", "", ln) if ln.lstrip().startswith("|") else ln
                buf_md.append(clean_ln)
        if buf_md:
            renderables.append(Markdown("\n".join(buf_md), code_theme="monokai", hyperlinks=True))
    return renderables


def render_chat_markup(
    content: str, *, project_root: Path | None = None
) -> list[RenderableType]:
    """Render mixed Markdown, HTML colors/font sizes, menus, tables, and file links to Rich."""
    if not content.strip():
        return [Text("")]

    renderables: list[RenderableType] = []
    token_re = re.compile(
        r"(<details(?:\s[^>]*)?>\s*<summary>.*?</summary>.*?</details>|<table(?:\s[^>]*)?>.*?</table>)",
        re.IGNORECASE | re.DOTALL,
    )
    pos = 0
    for match in token_re.finditer(content):
        if match.start() > pos:
            renderables.extend(_render_plain_segment(content[pos : match.start()], project_root))
        block = match.group(0)
        det = _DETAILS_RE.match(block)
        if det:
            summary_txt = re.sub(r"<[^>]+>", "", det.group(1)).strip() or "Details"
            inner_items = render_chat_markup(det.group(2), project_root=project_root)
            inner_group: RenderableType = (
                Group(*inner_items)
                if len(inner_items) > 1
                else (inner_items[0] if inner_items else Text(""))
            )
            renderables.append(
                Panel(
                    inner_group,
                    title=f"▸ {summary_txt}",
                    border_style=EMERALD if "pass" in summary_txt.lower() else COBALT,
                    padding=(0, 1),
                )
            )
        else:
            tbl_match = _TABLE_RE.match(block)
            if tbl_match:
                renderables.append(_render_html_table(tbl_match.group(1)))
        pos = match.end()

    if pos < len(content):
        renderables.extend(_render_plain_segment(content[pos:], project_root))

    return renderables or [Markdown(content, code_theme="monokai", hyperlinks=True)]


def coerce_markup_summary(text: Any) -> str:
    """Safely render any string representation cleanly for compact previews."""
    return str(text or "")
