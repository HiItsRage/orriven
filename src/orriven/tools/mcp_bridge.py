"""Model Context Protocol (MCP) client bridge, presets, and multi-transport loader."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import importlib
import importlib.util
import json
import os
import re
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

MCPTransport = Literal["auto", "stdio", "streamable_http", "sse"]

_ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env_str(value: str) -> str:
    """Expand ${ENV_VAR} references using current process environment."""
    return _ENV_REF_RE.sub(lambda m: os.environ.get(m.group(1), m.group(0)), value)


def _expand_env_mapping(items: dict[str, str]) -> dict[str, str]:
    return {k: _expand_env_str(v) for k, v in items.items()}


def _normalize_schema(schema: Any) -> dict[str, Any]:
    """Ensure tool parameter schema is valid for OpenAI, Anthropic, and Gemini function calls."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    out = {k: v for k, v in schema.items() if k != "$schema"}
    if "type" not in out:
        out["type"] = "object"
    if out.get("type") == "object" and "properties" not in out:
        out["properties"] = {}
    return out


def _sanitize_qualified_name(server_name: str, tool_name: str, used: set[str]) -> str:
    """Build a unique <=64-char [a-zA-Z0-9_-] tool name compatible with all LLM APIs."""
    srv = re.sub(r"[^a-zA-Z0-9_-]+", "_", server_name).strip("_") or "mcp"
    tl = re.sub(r"[^a-zA-Z0-9_-]+", "_", tool_name).strip("_") or "tool"
    base = f"mcp_{srv}_{tl}"
    if len(base) <= 64 and base not in used:
        return base
    digest = hashlib.sha256(f"{server_name}:{tool_name}".encode()).hexdigest()[:6]
    cand = f"{base[:57]}_{digest}"
    idx = 2
    while cand in used:
        suffix = f"_{digest}_{idx}"
        cand = f"{base[: max(8, 64 - len(suffix))]}{suffix}"
        idx += 1
    return cand


class MCPServerConfig(BaseModel):
    """Configuration for one MCP server (stdio subprocess, Streamable HTTP, or SSE)."""

    transport: MCPTransport = "auto"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = 15.0
    disabled: bool = False
    category: str = "general"
    notes: str = ""

    def effective_transport(self) -> Literal["stdio", "streamable_http", "sse"]:
        """Resolve concrete MCP transport protocol."""
        if self.transport != "auto":
            return self.transport
        if self.url:
            clean = self.url.lower().split("?", 1)[0]
            if clean.endswith("/sse") or "/sse/" in clean:
                return "sse"
            return "streamable_http"
        return "stdio"


class MCPToolSpec(BaseModel):
    """Normalized MCP tool exposed to Orriven agents."""

    qualified_name: str
    server_name: str
    tool_name: str
    description: str
    input_schema: dict[str, Any] = Field(default_factory=dict)


class MCPResourceSpec(BaseModel):
    """Normalized MCP resource readable by agents."""

    server_name: str
    uri: str
    name: str = ""
    description: str = ""
    mime_type: str = ""


class MCPPromptSpec(BaseModel):
    """Normalized MCP prompt template offered by a connected server."""

    server_name: str
    name: str
    description: str = ""
    arguments: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class MCPPreset:
    """Built-in starter MCP template across game engines, software, DBs, and tools."""

    id: str
    label: str
    category: str
    config: MCPServerConfig


_PRESETS: tuple[MCPPreset, ...] = (
    # Game Engines & Interactive Worlds
    MCPPreset(
        id="godot",
        label="Godot Engine MCP",
        category="game_engines",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "godot-mcp"],
            category="game_engines",
            notes="Scenes, nodes, GDScript & project inspection; requires Node.js + Godot editor.",
        ),
    ),
    MCPPreset(
        id="unity",
        label="Unity Editor MCP",
        category="game_engines",
        config=MCPServerConfig(
            transport="streamable_http",
            url="http://127.0.0.1:8080/mcp",
            category="game_engines",
            notes="Live Unity scene, GameObject & Asset control; start MCP-for-Unity in Unity.",
        ),
    ),
    MCPPreset(
        id="unreal",
        label="Unreal Engine MCP",
        category="game_engines",
        config=MCPServerConfig(
            command="uvx",
            args=["unreal-mcp"],
            category="game_engines",
            notes="Blueprints, actors & level editing; requires Unreal Engine MCP plugin running.",
        ),
    ),
    # Creative, 3D & Design Software
    MCPPreset(
        id="blender",
        label="Blender 3D MCP",
        category="creative_software",
        config=MCPServerConfig(
            command="uvx",
            args=["blender-mcp"],
            category="creative_software",
            notes="Meshes, shaders, lighting & renders; enable BlenderMCP addon inside Blender.",
        ),
    ),
    MCPPreset(
        id="figma",
        label="Figma Design MCP",
        category="creative_software",
        config=MCPServerConfig(
            transport="streamable_http",
            url="http://127.0.0.1:3845/mcp",
            category="creative_software",
            notes="Figma desktop Dev Mode MCP (enable Dev Mode server on port 3845) or remote URL.",
        ),
    ),
    MCPPreset(
        id="obsidian",
        label="Obsidian Knowledge Vault MCP",
        category="creative_software",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "mcp-obsidian", "${OBSIDIAN_VAULT_PATH}"],
            category="creative_software",
            notes="Read/search Markdown notes; set OBSIDIAN_VAULT_PATH or edit args.",
        ),
    ),
    # Software Engineering, DevOps & Web Automation
    MCPPreset(
        id="filesystem",
        label="Filesystem MCP",
        category="software_dev",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@modelcontextprotocol/server-filesystem", "."],
            category="software_dev",
            notes="Official MCP filesystem server scoped to target folder(s).",
        ),
    ),
    MCPPreset(
        id="git",
        label="Git MCP",
        category="software_dev",
        config=MCPServerConfig(
            command="uvx",
            args=["mcp-server-git"],
            category="software_dev",
            notes="Git status, diff, commit & log inspection via Python uvx.",
        ),
    ),
    MCPPreset(
        id="github",
        label="GitHub MCP",
        category="software_dev",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@modelcontextprotocol/server-github"],
            env={"GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"},
            category="software_dev",
            notes="Issues, PRs, code search & repos; uses GITHUB_TOKEN env var.",
        ),
    ),
    MCPPreset(
        id="playwright",
        label="Playwright Browser MCP",
        category="software_dev",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@playwright/mcp@latest"],
            category="software_dev",
            notes="Browser automation and DOM testing via Playwright MCP.",
        ),
    ),
    MCPPreset(
        id="context7",
        label="Context7 Docs MCP",
        category="software_dev",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@upstash/context7-mcp"],
            category="software_dev",
            notes="Live version-accurate library & SDK documentation lookup.",
        ),
    ),
    MCPPreset(
        id="docker",
        label="Docker MCP",
        category="software_dev",
        config=MCPServerConfig(
            command="uvx",
            args=["mcp-server-docker"],
            category="software_dev",
            notes="Inspect/manage containers, images, logs & compose services.",
        ),
    ),
    MCPPreset(
        id="sentry",
        label="Sentry Error Telemetry MCP",
        category="software_dev",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@sentry/mcp-server"],
            env={"SENTRY_ACCESS_TOKEN": "${SENTRY_ACCESS_TOKEN}"},
            category="software_dev",
            notes="Query Sentry issues, stack traces & events; set SENTRY_ACCESS_TOKEN.",
        ),
    ),
    # Databases & Data
    MCPPreset(
        id="postgres",
        label="PostgreSQL MCP",
        category="databases",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@modelcontextprotocol/server-postgres", "${DATABASE_URL}"],
            category="databases",
            notes="Read-only schema & query inspection; set DATABASE_URL.",
        ),
    ),
    MCPPreset(
        id="sqlite",
        label="SQLite MCP",
        category="databases",
        config=MCPServerConfig(
            command="uvx",
            args=["mcp-server-sqlite", "--db-path", "./data.db"],
            category="databases",
            notes="Inspect and query local SQLite databases.",
        ),
    ),
    MCPPreset(
        id="mongodb",
        label="MongoDB MCP",
        category="databases",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "mongodb-mcp-server"],
            env={"MDB_MCP_CONNECTION_STRING": "${MONGODB_URI}"},
            category="databases",
            notes="Inspect collections & run queries; set MONGODB_URI.",
        ),
    ),
    MCPPreset(
        id="supabase",
        label="Supabase MCP",
        category="databases",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@supabase/mcp-server-supabase"],
            env={"SUPABASE_ACCESS_TOKEN": "${SUPABASE_ACCESS_TOKEN}"},
            category="databases",
            notes="Manage Supabase Postgres, migrations & edge functions.",
        ),
    ),
    # Research, Web & Workflow Automation
    MCPPreset(
        id="fetch",
        label="Web Fetch MCP",
        category="research_automation",
        config=MCPServerConfig(
            command="uvx",
            args=["mcp-server-fetch"],
            category="research_automation",
            notes="Clean web page fetching & Markdown extraction.",
        ),
    ),
    MCPPreset(
        id="memory",
        label="Knowledge Graph Memory MCP",
        category="research_automation",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@modelcontextprotocol/server-memory"],
            category="research_automation",
            notes="Entity/relation knowledge graph persistence.",
        ),
    ),
    MCPPreset(
        id="brave_search",
        label="Brave Search MCP",
        category="research_automation",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@modelcontextprotocol/server-brave-search"],
            env={"BRAVE_API_KEY": "${BRAVE_API_KEY}"},
            category="research_automation",
            notes="Web & local search; requires BRAVE_API_KEY.",
        ),
    ),
    MCPPreset(
        id="notion",
        label="Notion MCP",
        category="research_automation",
        config=MCPServerConfig(
            command="npx",
            args=["-y", "@notionhq/notion-mcp-server"],
            env={"NOTION_TOKEN": "${NOTION_TOKEN}"},
            category="research_automation",
            notes="Read/search/update Notion pages & databases.",
        ),
    ),
    MCPPreset(
        id="linear",
        label="Linear Issues MCP",
        category="research_automation",
        config=MCPServerConfig(
            transport="streamable_http",
            url="https://mcp.linear.app/mcp",
            headers={"Authorization": "Bearer ${LINEAR_API_KEY}"},
            category="research_automation",
            notes="Manage Linear issues & cycles; set LINEAR_API_KEY.",
        ),
    ),
    MCPPreset(
        id="n8n",
        label="n8n Workflows MCP",
        category="research_automation",
        config=MCPServerConfig(
            transport="streamable_http",
            url="http://127.0.0.1:5678/mcp-server/http",
            headers={"Authorization": "Bearer ${N8N_API_KEY}"},
            category="research_automation",
            notes="Trigger & inspect n8n automations; set N8N_API_KEY.",
        ),
    ),
)

MCP_PRESETS: dict[str, MCPPreset] = {p.id: p for p in _PRESETS}


def load_mcp_json_file(path: Path) -> dict[str, MCPServerConfig]:
    """Load Claude/Cursor/VS Code compatible mcpServers or servers JSON file."""
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    block = raw.get("mcpServers") or raw.get("servers") or raw.get("mcp_servers") or {}
    if not isinstance(block, dict):
        return {}

    parsed: dict[str, MCPServerConfig] = {}
    for name, item in block.items():
        if not isinstance(item, dict):
            continue
        norm = dict(item)
        if "type" in norm and "transport" not in norm:
            t_val = str(norm.pop("type")).lower()
            norm["transport"] = "streamable_http" if t_val in ("http", "streamable-http") else t_val
        with contextlib.suppress(Exception):
            parsed[str(name)] = MCPServerConfig(**norm)
    return parsed


def save_mcp_json_server(
    path: Path, name: str, config: MCPServerConfig
) -> Path:
    """Persist or update one server inside a standard mcpServers JSON file."""
    existing: dict[str, Any] = {}
    if path.is_file():
        with contextlib.suppress(Exception):
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
    servers_obj = existing.setdefault("mcpServers", {})
    if not isinstance(servers_obj, dict):
        servers_obj = {}
        existing["mcpServers"] = servers_obj
    servers_obj[name] = config.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    return path


def remove_mcp_json_server(path: Path, name: str) -> bool:
    """Remove a named MCP server from an mcpServers JSON file."""
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    removed = False
    for key in ("mcpServers", "servers"):
        section = data.get(key)
        if isinstance(section, dict) and name in section:
            section.pop(name, None)
            removed = True
    if removed:
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return removed


def discover_mcp_servers(
    *,
    home_dir: Path | None = None,
    project_root: Path | None = None,
    config_servers: dict[str, MCPServerConfig] | None = None,
) -> dict[str, MCPServerConfig]:
    """Merge MCP servers from ~/.orriven/mcp.json, config.toml, and project .mcp.json files."""
    merged: dict[str, MCPServerConfig] = {}
    base_home = home_dir or (Path.home() / ".orriven")
    merged.update(load_mcp_json_file(base_home / "mcp.json"))
    if config_servers:
        merged.update(config_servers)
    if project_root is not None:
        root = project_root.resolve()
        merged.update(load_mcp_json_file(root / ".vscode" / "mcp.json"))
        merged.update(load_mcp_json_file(root / ".mcp.json"))
        merged.update(load_mcp_json_file(root / ".orriven" / "mcp.json"))
    return merged


class MCPBridge:
    """Connects to stdio, Streamable HTTP, and SSE MCP servers concurrently."""

    def __init__(
        self,
        servers: dict[str, MCPServerConfig] | None = None,
        *,
        artifacts_dir: Path | None = None,
    ) -> None:
        self.servers = servers or {}
        self.artifacts_dir = artifacts_dir
        self._stack = AsyncExitStack()
        self._sessions: dict[str, Any] = {}
        self._tool_specs: dict[str, MCPToolSpec] = {}
        self._resources: list[MCPResourceSpec] = []
        self._prompts: list[MCPPromptSpec] = []
        self.server_errors: dict[str, str] = {}

    @staticmethod
    def sdk_available() -> bool:
        """Return True when the optional `mcp` Python SDK is installed."""
        return importlib.util.find_spec("mcp") is not None

    async def _open_session(
        self, server_name: str, cfg: MCPServerConfig, mcp_mod: Any
    ) -> Any:
        transport = cfg.effective_transport()
        ClientSession = mcp_mod.ClientSession

        if transport == "stdio":
            if not cfg.command:
                raise ValueError(f"MCP server '{server_name}' uses stdio but has no 'command'.")
            stdio_mod = importlib.import_module("mcp.client.stdio")
            StdioServerParameters = mcp_mod.StdioServerParameters
            merged_env: dict[str, str] | None = None
            if cfg.env:
                merged_env = {**os.environ, **_expand_env_mapping(cfg.env)}
            params_kw: dict[str, Any] = {
                "command": _expand_env_str(cfg.command),
                "args": [_expand_env_str(a) for a in cfg.args],
                "env": merged_env,
            }
            if cfg.cwd:
                params_kw["cwd"] = _expand_env_str(cfg.cwd)
            params = StdioServerParameters(**params_kw)
            streams = await self._stack.enter_async_context(stdio_mod.stdio_client(params))
            session = await self._stack.enter_async_context(
                ClientSession(streams[0], streams[1])
            )
            await session.initialize()
            return session

        if not cfg.url:
            raise ValueError(f"MCP server '{server_name}' requires 'url' for {transport}.")
        target_url = _expand_env_str(cfg.url)
        headers = _expand_env_mapping(cfg.headers) if cfg.headers else None

        if transport == "sse":
            sse_mod = importlib.import_module("mcp.client.sse")
            streams = await self._stack.enter_async_context(
                sse_mod.sse_client(target_url, headers=headers, timeout=cfg.timeout_s)
            )
            session = await self._stack.enter_async_context(
                ClientSession(streams[0], streams[1])
            )
            await session.initialize()
            return session

        # Streamable HTTP (fallback to SSE automatically if auto mode hits an SSE-only server)
        http_mod = importlib.import_module("mcp.client.streamable_http")
        try:
            http_kw: dict[str, Any] = {}
            if headers:
                httpx_mod = importlib.import_module("httpx")
                client = await self._stack.enter_async_context(
                    httpx_mod.AsyncClient(headers=headers, timeout=cfg.timeout_s)
                )
                http_kw["http_client"] = client
            streams = await self._stack.enter_async_context(
                http_mod.streamable_http_client(target_url, **http_kw)
            )
            session = await self._stack.enter_async_context(
                ClientSession(streams[0], streams[1])
            )
            await session.initialize()
            return session
        except Exception:
            if cfg.transport != "auto":
                raise
            sse_mod = importlib.import_module("mcp.client.sse")
            streams = await self._stack.enter_async_context(
                sse_mod.sse_client(target_url, headers=headers, timeout=cfg.timeout_s)
            )
            session = await self._stack.enter_async_context(
                ClientSession(streams[0], streams[1])
            )
            await session.initialize()
            return session

    async def _connect_one(
        self, server_name: str, cfg: MCPServerConfig, mcp_mod: Any, used_names: set[str]
    ) -> list[MCPToolSpec]:
        if cfg.disabled:
            return []
        try:
            session = await asyncio.wait_for(
                self._open_session(server_name, cfg, mcp_mod),
                timeout=cfg.timeout_s,
            )
            self._sessions[server_name] = session

            discovered: list[MCPToolSpec] = []
            tools_resp = await asyncio.wait_for(session.list_tools(), timeout=cfg.timeout_s)
            for tool in getattr(tools_resp, "tools", []):
                qname = _sanitize_qualified_name(server_name, str(tool.name), used_names)
                used_names.add(qname)
                spec = MCPToolSpec(
                    qualified_name=qname,
                    server_name=server_name,
                    tool_name=str(tool.name),
                    description=getattr(tool, "description", "") or str(tool.name),
                    input_schema=_normalize_schema(getattr(tool, "inputSchema", None)),
                )
                self._tool_specs[qname] = spec
                discovered.append(spec)

            if hasattr(session, "list_resources"):
                with contextlib.suppress(Exception):
                    res_resp = await asyncio.wait_for(session.list_resources(), timeout=5.0)
                    for r in getattr(res_resp, "resources", []) or []:
                        self._resources.append(
                            MCPResourceSpec(
                                server_name=server_name,
                                uri=str(getattr(r, "uri", "")),
                                name=str(getattr(r, "name", "") or ""),
                                description=str(getattr(r, "description", "") or ""),
                                mime_type=str(getattr(r, "mimeType", "") or ""),
                            )
                        )

            if hasattr(session, "list_prompts"):
                with contextlib.suppress(Exception):
                    p_resp = await asyncio.wait_for(session.list_prompts(), timeout=5.0)
                    for p in getattr(p_resp, "prompts", []) or []:
                        arg_names = [
                            str(getattr(a, "name", ""))
                            for a in (getattr(p, "arguments", None) or [])
                            if getattr(a, "name", None)
                        ]
                        self._prompts.append(
                            MCPPromptSpec(
                                server_name=server_name,
                                name=str(getattr(p, "name", "")),
                                description=str(getattr(p, "description", "") or ""),
                                arguments=arg_names,
                            )
                        )
            return discovered
        except Exception as exc:
            self.server_errors[server_name] = str(exc)[:200]
            return []

    async def connect_all(self) -> list[MCPToolSpec]:
        """Connect to all enabled MCP servers concurrently with fault isolation."""
        if not self.servers or not self.sdk_available():
            return []

        mcp_mod = importlib.import_module("mcp")
        used_names: set[str] = set(self._tool_specs)
        batches = await asyncio.gather(
            *(
                self._connect_one(server_name, cfg, mcp_mod, used_names)
                for server_name, cfg in self.servers.items()
            )
        )
        return [spec for batch in batches for spec in batch]

    def has_resources_or_prompts(self) -> bool:
        """Return True when connected MCP servers expose resources or prompts."""
        return bool(self._sessions and (self._resources or self._prompts))

    def resource_tool_schema(self) -> dict[str, Any]:
        """Return schema for the shared MCP resource/prompt accessor tool."""
        return {
            "type": "function",
            "function": {
                "name": "mcp_resource",
                "description": (
                    "Inspect connected MCP servers, read MCP resources (scenes, docs, schemas), "
                    "or expand MCP prompt templates."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "list_servers",
                                "list_resources",
                                "read_resource",
                                "list_prompts",
                                "get_prompt",
                            ],
                        },
                        "server_name": {"type": "string"},
                        "uri": {"type": "string", "description": "Resource URI for read_resource."},
                        "prompt_name": {"type": "string"},
                        "arguments": {"type": "object"},
                    },
                    "required": ["action"],
                },
            },
        }

    def openai_tool_schemas(self) -> list[dict[str, Any]]:
        """Return OpenAI-format function definitions for all connected MCP tools."""
        schemas = [
            {
                "type": "function",
                "function": {
                    "name": spec.qualified_name,
                    "description": f"[MCP:{spec.server_name}] {spec.description}",
                    "parameters": _normalize_schema(spec.input_schema),
                },
            }
            for spec in self._tool_specs.values()
        ]
        if self.has_resources_or_prompts():
            schemas.append(self.resource_tool_schema())
        return schemas

    def _format_contents(self, contents: list[Any], *, prefix: str) -> str:
        parts: list[str] = []
        for item in contents:
            text_val = getattr(item, "text", None)
            if text_val is not None:
                parts.append(str(text_val))
                continue
            data_val = getattr(item, "data", None)
            mime_val = str(getattr(item, "mimeType", "application/octet-stream"))
            if isinstance(data_val, str) and data_val:
                raw_bytes = b""
                with contextlib.suppress(Exception):
                    raw_bytes = base64.b64decode(data_val)
                if self.artifacts_dir is not None and raw_bytes and mime_val.startswith("image/"):
                    ext = mime_val.split("/", 1)[1].split(";", 1)[0] or "png"
                    self.artifacts_dir.mkdir(parents=True, exist_ok=True)
                    out = self.artifacts_dir / f"mcp_{prefix}_{int(time.time() * 1000)}.{ext}"
                    out.write_bytes(raw_bytes)
                    parts.append(f"[Image saved ({len(raw_bytes)} bytes, {mime_val}) -> {out}]")
                else:
                    parts.append(f"[Binary content: {mime_val}, {len(raw_bytes)} bytes]")
                continue
            res_obj = getattr(item, "resource", None)
            if res_obj is not None:
                res_txt = getattr(res_obj, "text", None)
                if res_txt is not None:
                    parts.append(str(res_txt))
                    continue
            parts.append(str(item))
        return "\n".join(parts) if parts else "(ok)"

    async def call_tool(self, qualified_name: str, arguments: dict[str, Any]) -> str:
        """Invoke a discovered MCP tool (or mcp_resource) and return normalized text."""
        if qualified_name == "mcp_resource":
            return await self._handle_resource_tool(arguments)

        spec = self._tool_specs.get(qualified_name)
        if spec is None:
            return f"Unknown MCP tool: {qualified_name}"
        session = self._sessions.get(spec.server_name)
        if session is None:
            return f"MCP server '{spec.server_name}' is not connected."

        result = await session.call_tool(spec.tool_name, arguments=arguments)
        contents = getattr(result, "content", []) or []
        rendered = self._format_contents(contents, prefix=spec.server_name)
        if getattr(result, "isError", False):
            return f"Tool error ({qualified_name}): {rendered}"
        return rendered

    async def _handle_resource_tool(self, arguments: dict[str, Any]) -> str:
        act = str(arguments.get("action", "list_servers")).strip().lower()
        srv = str(arguments.get("server_name", "")).strip()

        if act == "list_servers":
            return self.summary() or "No MCP servers configured."
        if act == "list_resources":
            items = [r for r in self._resources if not srv or r.server_name == srv]
            if not items:
                return "No MCP resources advertised."
            return "\n".join(
                f"{r.server_name}\t{r.uri}\t{r.name or r.description[:60]}" for r in items[:80]
            )
        if act == "read_resource":
            uri = str(arguments.get("uri", "")).strip()
            if not uri:
                return "Tool error (mcp_resource): 'uri' is required for read_resource."
            if not srv:
                matches = [r.server_name for r in self._resources if r.uri == uri]
                if len(matches) == 1:
                    srv = matches[0]
                elif len(self._sessions) == 1:
                    srv = next(iter(self._sessions))
            session = self._sessions.get(srv)
            if session is None:
                return f"Tool error (mcp_resource): Connected server required (got '{srv}')."
            res = await session.read_resource(uri)
            return self._format_contents(getattr(res, "contents", []) or [], prefix=srv)
        if act == "list_prompts":
            items = [p for p in self._prompts if not srv or p.server_name == srv]
            if not items:
                return "No MCP prompts advertised."
            return "\n".join(
                f"{p.server_name}\t{p.name}({', '.join(p.arguments)})\t{p.description[:60]}"
                for p in items[:80]
            )
        if act == "get_prompt":
            pname = str(arguments.get("prompt_name", "")).strip()
            if not pname:
                return "Tool error (mcp_resource): 'prompt_name' is required for get_prompt."
            if not srv:
                matches = [p.server_name for p in self._prompts if p.name == pname]
                if len(matches) == 1:
                    srv = matches[0]
                elif len(self._sessions) == 1:
                    srv = next(iter(self._sessions))
            session = self._sessions.get(srv)
            if session is None:
                return f"Tool error (mcp_resource): Connected server required (got '{srv}')."
            p_args = arguments.get("arguments")
            str_args = (
                {str(k): str(v) for k, v in p_args.items()} if isinstance(p_args, dict) else None
            )
            res = await session.get_prompt(pname, arguments=str_args)
            msgs = getattr(res, "messages", []) or []
            lines = []
            for m in msgs:
                content_obj = getattr(m, "content", None)
                txt = getattr(content_obj, "text", str(content_obj))
                lines.append(f"[{getattr(m, 'role', 'user')}] {txt}")
            return "\n".join(lines) if lines else "(empty prompt)"
        return f"Tool error (mcp_resource): Unknown action '{act}'."

    def summary(self) -> str:
        """Return concise status summary of connected and offline MCP servers."""
        lines: list[str] = []
        for sname in self.servers:
            if sname in self._sessions:
                t_count = sum(1 for sp in self._tool_specs.values() if sp.server_name == sname)
                r_count = sum(1 for r in self._resources if r.server_name == sname)
                p_count = sum(1 for p in self._prompts if p.server_name == sname)
                lines.append(
                    f"- {sname}: connected ({t_count} tools, "
                    f"{r_count} resources, {p_count} prompts)"
                )
            elif self.servers[sname].disabled:
                lines.append(f"- {sname}: disabled")
            elif sname in self.server_errors:
                lines.append(f"- {sname}: offline ({self.server_errors[sname]})")
            else:
                lines.append(f"- {sname}: not connected")
        return "\n".join(lines)

    async def close(self) -> None:
        """Close all open MCP client sessions."""
        with contextlib.suppress(Exception):
            await self._stack.aclose()
        self._sessions.clear()
        self._tool_specs.clear()
        self._resources.clear()
        self._prompts.clear()
        self.server_errors.clear()
