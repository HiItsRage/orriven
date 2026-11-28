"""Fast browserless internet search and HTTP content extraction for Orriven."""

from __future__ import annotations

import asyncio
import contextlib
import html as html_lib
import ipaddress
import json
import os
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, ClassVar
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlparse

import httpx

from orriven.core.config import SandboxSettings

_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_BLOCKED_METADATA_HOSTS = {
    "169.254.169.254",
    "metadata.google.internal",
    "metadata.goog",
    "100.100.100.200",
}
_LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
_JS_CHALLENGE_MARKERS = (
    "enable javascript",
    "please turn javascript on",
    "javascript is required",
    "checking your browser before accessing",
    "just a moment...",
    "cf-browser-verification",
    "verify you are human",
)


@dataclass(frozen=True)
class WebSearchResult:
    """Normalized search result item across search backends."""

    title: str
    url: str
    domain: str
    snippet: str
    engine: str


def _normalize_http_url(raw_url: str) -> str:
    url = raw_url.strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme:
        return url
    if url.startswith(("localhost", "127.0.0.1", "[::1]")):
        return f"http://{url}"
    return f"https://{url}"


def _validate_http_url(raw_url: str, *, allow_local: bool) -> tuple[str | None, str | None]:
    """Validate URL scheme and block metadata/disallowed addresses."""
    normalized = _normalize_http_url(raw_url)
    if not normalized:
        return None, "URL cannot be empty."
    parsed = urlparse(normalized)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None, f"Only http/https URLs are permitted (got '{scheme or 'none'}')."
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return None, "URL is missing a valid hostname."
    if host in _BLOCKED_METADATA_HOSTS:
        return None, f"Blocked cloud metadata host '{host}'."

    if host in _LOCAL_HOSTNAMES:
        if not allow_local:
            return None, f"Localhost target '{host}' blocked in isolated sandbox mode."
        return normalized, None

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return normalized, None

    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return None, f"Blocked link-local/multicast IP '{ip}'."
    if ip.is_loopback and not allow_local:
        return None, f"Loopback IP '{ip}' blocked in isolated sandbox mode."
    if ip.is_private and not allow_local:
        return None, f"Private network IP '{ip}' blocked in isolated sandbox mode."
    return normalized, None


def _decode_ddg_url(href: str) -> str:
    clean = href.strip()
    if clean.startswith("//"):
        clean = f"https:{clean}"
    parsed = urlparse(clean)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        target = qs.get("uddg") or qs.get("u")
        if target and target[0]:
            return unquote(target[0])
    return clean


class _DDGHTMLParser(HTMLParser):
    """Lightweight parser for DuckDuckGo HTML and Lite search result pages."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[WebSearchResult] = []
        self._in_title_link = False
        self._in_snippet = False
        self._cur_href = ""
        self._cur_title: list[str] = []
        self._cur_snippet: list[str] = []

    def _flush_pending(self) -> None:
        url = _decode_ddg_url(self._cur_href)
        title = re.sub(r"\s+", " ", "".join(self._cur_title)).strip()
        snippet = re.sub(r"\s+", " ", "".join(self._cur_snippet)).strip()
        if url and title and url.startswith(("http://", "https://")):
            domain = (urlparse(url).hostname or "").lower()
            self.results.append(
                WebSearchResult(
                    title=title,
                    url=url,
                    domain=domain,
                    snippet=snippet,
                    engine="duckduckgo",
                )
            )
        self._cur_href = ""
        self._cur_title = []
        self._cur_snippet = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = (attr_map.get("class") or "").split()
        if tag == "a" and ("result__a" in cls or "result-link" in cls):
            if self._cur_href:
                self._flush_pending()
            self._in_title_link = True
            self._cur_href = attr_map.get("href") or ""
            self._cur_title = []
        elif ("result__snippet" in cls or "result-snippet" in cls) and self._cur_href:
            self._in_snippet = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title_link:
            self._in_title_link = False
        elif self._in_snippet and tag in ("a", "div", "span", "td", "p"):
            self._in_snippet = False
            self._flush_pending()

    def handle_data(self, data: str) -> None:
        if self._in_title_link:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)

    def close(self) -> None:
        super().close()
        if self._cur_href:
            self._flush_pending()


class _ReadableHTMLParser(HTMLParser):
    """Convert raw HTML into clean Markdown, links, title, and metadata."""

    _SKIP_TAGS: ClassVar[frozenset[str]] = frozenset(
        {"script", "style", "noscript", "svg", "template", "iframe"}
    )
    _BOILERPLATE_TAGS: ClassVar[frozenset[str]] = frozenset({"nav", "footer", "aside"})
    _BLOCK_TAGS: ClassVar[frozenset[str]] = frozenset(
        {
            "p",
            "div",
            "section",
            "article",
            "main",
            "header",
            "blockquote",
            "tr",
            "dl",
            "dt",
            "dd",
        }
    )

    def __init__(self, base_url: str, *, include_links: bool = True) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.include_links = include_links
        self.title = ""
        self.description = ""
        self.script_count = 0
        self.links: list[tuple[str, str]] = []
        self._seen_links: set[str] = set()

        self._skip_depth = 0
        self._boilerplate_depth = 0
        self._in_title = False
        self._in_pre = False
        self._in_code = False
        self._heading_level = 0
        self._active_link_href: str | None = None
        self._active_link_text: list[str] = []
        self._out: list[str] = []

    def _emit(self, piece: str) -> None:
        self._out.append(piece)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = dict(attrs)
        if t == "script":
            self.script_count += 1
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if t in self._BOILERPLATE_TAGS:
            self._boilerplate_depth += 1
            return
        if self._skip_depth > 0 or self._boilerplate_depth > 0:
            return

        if t == "meta":
            name = (attr_map.get("name") or attr_map.get("property") or "").lower()
            content = (attr_map.get("content") or "").strip()
            if name in ("description", "og:description") and content and not self.description:
                self.description = content
            return

        if t == "title":
            self._in_title = True
            return
        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading_level = int(t[1])
            self._emit("\n\n" + "#" * self._heading_level + " ")
            return
        if t == "pre":
            self._in_pre = True
            self._emit("\n\n```\n")
            return
        if t == "code":
            if not self._in_pre:
                self._in_code = True
                self._emit("`")
            return
        if t == "li":
            self._emit("\n- ")
            return
        if t == "br":
            self._emit("\n")
            return
        if t == "hr":
            self._emit("\n\n---\n\n")
            return
        if t in ("th", "td"):
            self._emit(" | ")
            return
        if t == "a":
            href = (attr_map.get("href") or "").strip()
            if href and not href.startswith(("javascript:", "mailto:", "tel:", "#")):
                abs_url = urljoin(self.base_url, href)
                self._active_link_href = abs_url
                self._active_link_text = []
            return
        if t == "img":
            alt = (attr_map.get("alt") or "").strip()
            if alt:
                self._emit(f"[image: {alt}]")
            return
        if t in self._BLOCK_TAGS:
            self._emit("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if t in self._BOILERPLATE_TAGS:
            self._boilerplate_depth = max(0, self._boilerplate_depth - 1)
            return
        if self._skip_depth > 0 or self._boilerplate_depth > 0:
            return
        if t == "title":
            self._in_title = False
            return
        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading_level = 0
            self._emit("\n\n")
            return
        if t == "pre":
            self._in_pre = False
            self._emit("\n```\n\n")
            return
        if t == "code":
            if self._in_code and not self._in_pre:
                self._in_code = False
                self._emit("`")
            return
        if t == "a" and self._active_link_href is not None:
            href = self._active_link_href
            label = re.sub(r"\s+", " ", "".join(self._active_link_text)).strip()
            self._active_link_href = None
            self._active_link_text = []
            if href not in self._seen_links and len(self.links) < 40:
                self._seen_links.add(href)
                self.links.append((label or href, href))
            if label:
                if self.include_links:
                    self._emit(f"[{label}]({href})")
                else:
                    self._emit(label)
            return
        if t in self._BLOCK_TAGS or t in ("ul", "ol", "table"):
            self._emit("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or self._boilerplate_depth > 0:
            return
        if self._in_title:
            self.title = (self.title + data).strip()
            return
        if self._active_link_href is not None:
            self._active_link_text.append(data)
            return
        if self._in_pre:
            self._emit(data)
            return
        collapsed = re.sub(r"[ \t\r\n]+", " ", data)
        if collapsed.strip():
            self._emit(collapsed)
        elif collapsed and self._out and not self._out[-1].endswith((" ", "\n")):
            self._emit(" ")

    def rendered_markdown(self) -> str:
        raw = html_lib.unescape("".join(self._out))
        lines = [line.strip() if not line.startswith("```") else line for line in raw.splitlines()]
        joined = "\n".join(lines)
        return re.sub(r"\n{3,}", "\n\n", joined).strip()


class WebResearchClient:
    """Fast pooled async client for browserless web search and URL fetching."""

    def __init__(
        self,
        *,
        sandbox: SandboxSettings | None = None,
        http_client: httpx.AsyncClient | None = None,
        cache_ttl_s: float = 90.0,
    ) -> None:
        self.sandbox = sandbox or SandboxSettings()
        self._injected_client = http_client is not None
        self._client: httpx.AsyncClient | None = http_client
        self._cache_ttl_s = max(0.0, cache_ttl_s)
        self._search_cache: dict[str, tuple[float, list[WebSearchResult]]] = {}
        self._fetch_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def is_enabled(self) -> bool:
        """Return True when fast outbound HTTP research is permitted by sandbox settings."""
        if self.sandbox.mode == "docker" and self.sandbox.docker_network_disabled:
            return False
        return self.sandbox.internet_enabled

    def _disabled_reason(self, tool_name: str) -> str | None:
        if self.sandbox.mode == "docker" and self.sandbox.docker_network_disabled:
            return (
                f"Tool error ({tool_name}): Outbound network disabled in Docker sandbox mode."
            )
        if not self.sandbox.internet_enabled:
            return f"Tool error ({tool_name}): Internet access is disabled in Sandbox settings."
        return None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=True,
                timeout=httpx.Timeout(12.0, connect=4.0),
                limits=httpx.Limits(max_connections=24, max_keepalive_connections=12),
                headers={
                    "User-Agent": _DEFAULT_USER_AGENT,
                    "Accept": (
                        "text/html,application/xhtml+xml,application/json,"
                        "text/plain;q=0.9,*/*;q=0.8"
                    ),
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
        return self._client

    async def close(self) -> None:
        """Close pooled HTTP client connections owned by this instance."""
        if self._client is not None and not self._injected_client:
            with contextlib.suppress(Exception):
                await self._client.aclose()
            self._client = None

    async def _search_via_tavily(
        self, query: str, max_results: int, domain: str
    ) -> list[WebSearchResult]:
        api_key = os.environ.get("TAVILY_API_KEY", "").strip()
        if not api_key:
            return []
        payload: dict[str, Any] = {
            "api_key": api_key,
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
        }
        if domain:
            payload["include_domains"] = [domain]
        resp = await self._get_client().post("https://api.tavily.com/search", json=payload)
        resp.raise_for_status()
        data = resp.json()
        out: list[WebSearchResult] = []
        for item in (data.get("results") or [])[:max_results]:
            url = str(item.get("url") or "")
            out.append(
                WebSearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    domain=(urlparse(url).hostname or "").lower(),
                    snippet=str(item.get("content") or "")[:360],
                    engine="tavily",
                )
            )
        return out

    async def _search_via_serper(
        self, query: str, max_results: int
    ) -> list[WebSearchResult]:
        api_key = os.environ.get("SERPER_API_KEY", "").strip()
        if not api_key:
            return []
        resp = await self._get_client().post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            json={"q": query, "num": max_results},
        )
        resp.raise_for_status()
        data = resp.json()
        out: list[WebSearchResult] = []
        for item in (data.get("organic") or [])[:max_results]:
            url = str(item.get("link") or "")
            out.append(
                WebSearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    domain=(urlparse(url).hostname or "").lower(),
                    snippet=str(item.get("snippet") or "")[:360],
                    engine="serper",
                )
            )
        return out

    async def _search_via_brave(
        self, query: str, max_results: int
    ) -> list[WebSearchResult]:
        api_key = os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
        if not api_key:
            return []
        resp = await self._get_client().get(
            "https://api.search.brave.com/res/v1/web/search",
            headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
            params={"q": query, "count": max_results},
        )
        resp.raise_for_status()
        data = resp.json()
        out: list[WebSearchResult] = []
        for item in ((data.get("web") or {}).get("results") or [])[:max_results]:
            url = str(item.get("url") or "")
            out.append(
                WebSearchResult(
                    title=str(item.get("title") or url),
                    url=url,
                    domain=(urlparse(url).hostname or "").lower(),
                    snippet=str(item.get("description") or "")[:360],
                    engine="brave",
                )
            )
        return out

    async def _search_via_ddg(
        self, query: str, max_results: int, recency: str = ""
    ) -> list[WebSearchResult]:
        df_map = {"day": "d", "week": "w", "month": "m", "year": "y"}
        params: dict[str, str] = {"q": query}
        if recency in df_map:
            params["df"] = df_map[recency]
        client = self._get_client()

        for endpoint in ("https://html.duckduckgo.com/html/", "https://lite.duckduckgo.com/lite/"):
            with contextlib.suppress(Exception):
                resp = await client.post(
                    endpoint,
                    data=params,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                if resp.status_code != 200 or not resp.text:
                    continue
                parser = _DDGHTMLParser()
                parser.feed(resp.text)
                parser.close()
                if parser.results:
                    return parser.results[:max_results]
        return []

    async def _search_via_wikipedia(
        self, query: str, max_results: int
    ) -> list[WebSearchResult]:
        qs = urlencode(
            {
                "action": "opensearch",
                "search": query,
                "limit": str(max_results),
                "namespace": "0",
                "format": "json",
            }
        )
        url = f"https://en.wikipedia.org/w/api.php?{qs}"
        with contextlib.suppress(Exception):
            resp = await self._get_client().get(url)
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, list) and len(payload) >= 4:
                    titles, descs, links = payload[1], payload[2], payload[3]
                    out: list[WebSearchResult] = []
                    for title, desc, link in zip(titles, descs, links, strict=False):
                        out.append(
                            WebSearchResult(
                                title=str(title),
                                url=str(link),
                                domain="en.wikipedia.org",
                                snippet=str(desc)[:300],
                                engine="wikipedia",
                            )
                        )
                    return out[:max_results]
        return []

    async def _search_single(
        self, query: str, *, max_results: int, domain: str, recency: str
    ) -> list[WebSearchResult]:
        effective_query = query.strip()
        if domain.strip():
            clean_dom = re.sub(
                r"^https?://", "", domain.strip(), flags=re.IGNORECASE
            ).rstrip("/")
            if f"site:{clean_dom}" not in effective_query.lower():
                effective_query = f"site:{clean_dom} {effective_query}"

        cache_key = f"{effective_query}|{max_results}|{recency}"
        now = time.monotonic()
        cached = self._search_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < self._cache_ttl_s:
            return cached[1]

        results: list[WebSearchResult] = []
        for fn in (
            lambda: self._search_via_tavily(effective_query, max_results, domain),
            lambda: self._search_via_serper(effective_query, max_results),
            lambda: self._search_via_brave(effective_query, max_results),
        ):
            with contextlib.suppress(Exception):
                results = await fn()
            if results:
                break

        if not results:
            results = await self._search_via_ddg(
                effective_query, max_results=max_results, recency=recency
            )
        if not results:
            results = await self._search_via_wikipedia(query.strip(), max_results=max_results)

        if results and self._cache_ttl_s > 0:
            self._search_cache[cache_key] = (now, results)
        return results

    async def search(
        self,
        query: str = "",
        *,
        queries: list[str] | None = None,
        max_results: int = 8,
        domain: str = "",
        recency: str = "",
    ) -> str:
        """Execute fast browserless web search across one or multiple concurrent queries."""
        blocked = self._disabled_reason("web_search")
        if blocked:
            return blocked

        q_list = [str(q).strip() for q in (queries or []) if str(q).strip()]
        if query.strip() and query.strip() not in q_list:
            q_list.insert(0, query.strip())
        if not q_list:
            return "Tool error (web_search): Provide a non-empty 'query' or 'queries' list."
        q_list = q_list[:4]
        clamped_n = max(1, min(int(max_results or 8), 15))
        clean_recency = recency.strip().lower()

        batches = await asyncio.gather(
            *(
                self._search_single(
                    q, max_results=clamped_n, domain=domain.strip(), recency=clean_recency
                )
                for q in q_list
            )
        )

        sections: list[str] = []
        for q, hits in zip(q_list, batches, strict=True):
            header = f"### Web search results for: {q}"
            if not hits:
                sections.append(
                    f"{header}\n(No results retrieved over fast HTTP; try rephrasing query "
                    "or use browser_tabs if site requires interactive JS.)"
                )
                continue
            rows = [header]
            for idx, item in enumerate(hits, start=1):
                snip = f"\n   {item.snippet}" if item.snippet else ""
                rows.append(
                    f"{idx}. [{item.engine}] {item.title}\n   URL: {item.url}{snip}"
                )
            sections.append("\n".join(rows))
        sections.append(
            "Tip: Call `web_fetch` on any promising URL above without opening a browser."
        )
        return "\n\n".join(sections)

    async def _fetch_single(
        self,
        raw_url: str,
        *,
        extract_mode: str,
        max_chars: int,
        start_offset: int,
    ) -> str:
        allow_local = self.sandbox.mode != "docker" and self.sandbox.allow_pc_access
        norm_url, err = _validate_http_url(raw_url, allow_local=allow_local)
        if err or norm_url is None:
            return f"Tool error (web_fetch): {err or 'Invalid URL.'}"

        now = time.monotonic()
        cached = self._fetch_cache.get(norm_url)
        if cached is not None and (now - cached[0]) < self._cache_ttl_s:
            record = cached[1]
        else:
            try:
                resp = await self._get_client().get(norm_url)
            except Exception as exc:
                return f"Tool error (web_fetch): Request failed for {norm_url}: {exc}"
            ctype = (
                str(resp.headers.get("content-type") or "")
                .split(";", 1)[0]
                .strip()
                .lower()
            )
            record = {
                "status": resp.status_code,
                "final_url": str(resp.url),
                "content_type": ctype,
                "body": resp.text,
            }
            if self._cache_ttl_s > 0 and resp.status_code < 500:
                self._fetch_cache[norm_url] = (now, record)

        status = int(record["status"])
        final_url = str(record["final_url"])
        ctype = str(record["content_type"])
        raw_body = str(record["body"])

        mode = extract_mode.strip().lower() or "markdown"
        title = ""
        description = ""
        links: list[tuple[str, str]] = []
        js_note = ""

        if mode == "raw" or mode == "html":
            rendered = raw_body
        elif ctype == "application/json" or mode == "json":
            try:
                rendered = json.dumps(json.loads(raw_body), indent=2)
            except Exception:
                rendered = raw_body
        elif "html" in ctype or raw_body.lstrip().startswith(("<!", "<html", "<HTML")):
            parser = _ReadableHTMLParser(final_url, include_links=(mode != "text"))
            parser.feed(raw_body)
            parser.close()
            title = parser.title
            description = parser.description
            links = parser.links
            if mode == "links":
                rendered = (
                    "\n".join(f"- {label}: {href}" for label, href in links)
                    or "(no links extracted)"
                )
            else:
                rendered = parser.rendered_markdown()
            lower_text = (rendered + "\n" + raw_body[:2500]).lower()
            if (len(rendered) < 220 and parser.script_count >= 3) or any(
                m in lower_text for m in _JS_CHALLENGE_MARKERS
            ):
                js_note = (
                    "\n[Note: This page appears JS-rendered, minimal, or anti-bot protected. "
                    "Use `browser_tabs` / `browser_interact` if live DOM interaction is needed.]"
                )
        else:
            rendered = raw_body

        total_len = len(rendered)
        off = max(0, int(start_offset or 0))
        lim = max(500, min(int(max_chars or 12000), 40000))
        sliced = rendered[off : off + lim]
        remaining = max(0, total_len - (off + len(sliced)))

        meta_lines = [f"URL: {final_url} | status={status} | type={ctype or 'text'}"]
        if title:
            meta_lines.append(f"Title: {title}")
        if description:
            meta_lines.append(f"Description: {description[:280]}")
        meta_lines.append(
            f"Slice: offset={off} chars={len(sliced)} total={total_len} remaining={remaining}"
        )
        if remaining > 0:
            meta_lines.append(
                f"(Pass start_offset={off + len(sliced)} to read next chunk.)"
            )
        if links and mode not in ("links", "raw", "html"):
            sample_links = " | ".join(f"{lbl} ({href})" for lbl, href in links[:8])
            meta_lines.append(f"Key links: {sample_links}")

        return "\n".join(meta_lines) + js_note + "\n\n" + sliced

    async def fetch(
        self,
        url: str = "",
        *,
        urls: list[str] | None = None,
        extract_mode: str = "markdown",
        max_chars: int = 12000,
        start_offset: int = 0,
    ) -> str:
        """Fetch one or multiple HTTP/HTTPS resources concurrently without launching a browser."""
        blocked = self._disabled_reason("web_fetch")
        if blocked:
            return blocked

        targets = [str(u).strip() for u in (urls or []) if str(u).strip()]
        if url.strip() and url.strip() not in targets:
            targets.insert(0, url.strip())
        if not targets:
            return "Tool error (web_fetch): Provide a non-empty 'url' or 'urls' list."
        targets = targets[:5]
        per_budget = (
            max_chars if len(targets) == 1 else max(2500, min(max_chars, 24000 // len(targets)))
        )

        pages = await asyncio.gather(
            *(
                self._fetch_single(
                    target,
                    extract_mode=extract_mode,
                    max_chars=per_budget,
                    start_offset=start_offset,
                )
                for target in targets
            )
        )
        if len(pages) == 1:
            return pages[0]
        return "\n\n---\n\n".join(pages)
