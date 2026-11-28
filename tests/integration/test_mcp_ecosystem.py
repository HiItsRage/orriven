"""Integration tests for multi-transport MCP compatibility, discovery, presets, and allowlists."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from orriven.agents.cognition import AgentRuntime
from orriven.agents.comms import Blackboard, CommsBus
from orriven.agents.evolution import DEFAULT_ALLOWED_TOOLS
from orriven.agents.models import AgentBlueprint, AgentInstance
from orriven.cli.main import app as cli_app
from orriven.core.config import OrrivenSettings, SandboxSettings
from orriven.core.events import EventBus
from orriven.core.models import NeuroControlSignal, TaskNode, TaskRun
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app
from orriven.tools.mcp_bridge import (
    MCP_PRESETS,
    MCPBridge,
    MCPServerConfig,
    _expand_env_str,
    discover_mcp_servers,
    remove_mcp_json_server,
    save_mcp_json_server,
)


def test_mcp_presets_discovery_and_env_expansion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Multi-field MCP presets and Claude/Cursor/VS Code .mcp.json discovery work cleanly."""
    assert {"godot", "unity", "unreal", "blender", "figma", "postgres", "github", "fetch"} <= set(
        MCP_PRESETS
    )
    monkeypatch.setenv("GAME_MCP_TOKEN", "tok-999")
    assert _expand_env_str("Bearer ${GAME_MCP_TOKEN}") == "Bearer tok-999"

    home = tmp_path / ".orriven"
    proj = tmp_path / "godot_game"
    (proj / ".vscode").mkdir(parents=True)
    save_mcp_json_server(home / "mcp.json", "blender", MCP_PRESETS["blender"].config)
    (proj / ".vscode" / "mcp.json").write_text(
        json.dumps(
            {
                "servers": {
                    "unity": {
                        "type": "http",
                        "url": "http://127.0.0.1:8080/mcp",
                        "headers": {"Authorization": "Bearer ${GAME_MCP_TOKEN}"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (proj / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"godot": {"command": "npx", "args": ["-y", "godot-mcp"]}}}),
        encoding="utf-8",
    )

    merged = discover_mcp_servers(home_dir=home, project_root=proj)
    assert set(merged) == {"blender", "unity", "godot"}
    assert merged["unity"].effective_transport() == "streamable_http"
    assert merged["godot"].effective_transport() == "stdio"

    assert remove_mcp_json_server(home / "mcp.json", "blender") is True
    assert "blender" not in discover_mcp_servers(home_dir=home, project_root=proj)


@pytest.mark.asyncio
async def test_mcp_bridge_transports_resources_prompts_and_fault_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MCPBridge connects stdio, Streamable HTTP, and SSE fallback while isolating offline nodes."""

    class _FakeSession:
        def __init__(self, tag: str) -> None:
            self.tag = tag

        async def __aenter__(self) -> _FakeSession:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def initialize(self) -> None:
            return None

        async def list_tools(self) -> Any:
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(
                        name=f"{self.tag}.scene/inspect_" + ("x" * 60),
                        description=f"Inspect {self.tag}",
                        inputSchema={"$schema": "https://json-schema.org/draft/2020-12/schema"},
                    )
                ]
            )

        async def list_resources(self) -> Any:
            if self.tag != "unity":
                return SimpleNamespace(resources=[])
            return SimpleNamespace(
                resources=[
                    SimpleNamespace(
                        uri="unity://scene/main",
                        name="MainScene",
                        description="Active Unity scene",
                        mimeType="application/json",
                    )
                ]
            )

        async def read_resource(self, uri: str) -> Any:
            return SimpleNamespace(contents=[SimpleNamespace(text=f"scene-data:{uri}")])

        async def list_prompts(self) -> Any:
            if self.tag != "unity":
                return SimpleNamespace(prompts=[])
            return SimpleNamespace(
                prompts=[
                    SimpleNamespace(
                        name="build_level",
                        description="Generate level layout",
                        arguments=[SimpleNamespace(name="theme")],
                    )
                ]
            )

        async def get_prompt(self, name: str, arguments: dict[str, str] | None = None) -> Any:
            return SimpleNamespace(
                messages=[
                    SimpleNamespace(
                        role="user",
                        content=SimpleNamespace(text=f"{name}:{arguments}"),
                    )
                ]
            )

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            if self.tag == "blender":
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            data=base64.b64encode(b"FAKEPNG").decode("ascii"),
                            mimeType="image/png",
                        )
                    ]
                )
            return SimpleNamespace(content=[SimpleNamespace(text=f"{self.tag}:{name}")])

    class _StreamCtx:
        def __init__(self, tag: str, streams: tuple[Any, ...]) -> None:
            self.tag = tag
            self.streams = streams

        async def __aenter__(self) -> tuple[Any, ...]:
            return self.streams

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _FakeHttpClient:
        def __init__(self, **kw: Any) -> None:
            self.kw = kw

        async def __aenter__(self) -> _FakeHttpClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    def _fake_stdio(params: Any) -> _StreamCtx:
        cmd = params["command"]
        if cmd == "offline-cmd":
            raise ConnectionError("Game editor not open")
        return _StreamCtx("godot", ("godot", "w"))

    def _fake_streamable(url: str, **kw: Any) -> _StreamCtx:
        if "sse-only" in url:
            raise RuntimeError("HTTP 405 Method Not Allowed")
        return _StreamCtx("unity", ("unity", "w", lambda: "ses_1"))

    def _fake_sse(url: str, **kw: Any) -> _StreamCtx:
        return _StreamCtx("blender", ("blender", "w"))

    fake_mcp = SimpleNamespace(
        ClientSession=lambda r, w: _FakeSession(str(r)),
        StdioServerParameters=lambda **kw: kw,
    )
    monkeypatch.setitem(sys.modules, "mcp", fake_mcp)
    monkeypatch.setitem(sys.modules, "mcp.client", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mcp.client.stdio", SimpleNamespace(stdio_client=_fake_stdio))
    monkeypatch.setitem(
        sys.modules,
        "mcp.client.streamable_http",
        SimpleNamespace(streamable_http_client=_fake_streamable),
    )
    monkeypatch.setitem(sys.modules, "mcp.client.sse", SimpleNamespace(sse_client=_fake_sse))
    monkeypatch.setitem(sys.modules, "httpx2", SimpleNamespace(AsyncClient=_FakeHttpClient))
    monkeypatch.setattr(MCPBridge, "sdk_available", staticmethod(lambda: True))

    bridge = MCPBridge(
        {
            "godot-dev": MCPServerConfig(command="npx", args=["-y", "godot-mcp"]),
            "unity": MCPServerConfig(
                url="http://127.0.0.1:8080/mcp",
                headers={"Authorization": "Bearer secret"},
            ),
            "blender": MCPServerConfig(url="http://127.0.0.1:9000/sse-only"),
            "offline": MCPServerConfig(command="offline-cmd"),
        },
        artifacts_dir=tmp_path / "mcp_shots",
    )
    specs = await bridge.connect_all()
    assert len(specs) == 3
    assert "offline" in bridge.server_errors
    assert all(len(s.qualified_name) <= 64 for s in specs)
    assert all(s.input_schema["type"] == "object" and "properties" in s.input_schema for s in specs)

    schemas = bridge.openai_tool_schemas()
    names = {s["function"]["name"] for s in schemas}
    assert "mcp_resource" in names

    res_list = await bridge.call_tool("mcp_resource", {"action": "list_resources"})
    assert "unity://scene/main" in res_list
    assert "scene-data:unity://scene/main" in await bridge.call_tool(
        "mcp_resource", {"action": "read_resource", "uri": "unity://scene/main"}
    )
    prompts_list = await bridge.call_tool("mcp_resource", {"action": "list_prompts"})
    assert "build_level(theme)" in prompts_list
    assert "dark" in await bridge.call_tool(
        "mcp_resource",
        {"action": "get_prompt", "prompt_name": "build_level", "arguments": {"theme": "dark"}},
    )

    blender_q = next(s.qualified_name for s in specs if s.server_name == "blender")
    img_res = await bridge.call_tool(blender_q, {})
    assert "Image saved" in img_res

    await bridge.close()


@pytest.mark.asyncio
async def test_agent_runtime_permits_mcp_tools_with_default_blueprint(tmp_path: Path) -> None:
    """Default blueprints with 'mcp_*' allowlist can invoke dynamically discovered MCP tools."""
    class _StubMCPBridge(MCPBridge):
        async def connect_all(self) -> list[Any]:
            return []

        def openai_tool_schemas(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {
                        "name": "mcp_blender_render",
                        "description": "[MCP:blender] Render scene",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
                self.resource_tool_schema(),
            ]

        async def call_tool(self, qualified_name: str, arguments: dict[str, Any]) -> str:
            return f"ran:{qualified_name}"

        def summary(self) -> str:
            return "- blender: connected (1 tools, 1 resources, 0 prompts)"

    db = Database(tmp_path / "test.db")
    await db.initialize()
    try:
        run = TaskRun(goal="Render via MCP", domain="games", project_root=str(tmp_path))
        await db.create_task_run(run)
        node = TaskNode(
            task_run_id=run.task_run_id,
            title="Use Blender MCP",
            description="Invoke Blender MCP tool and write scene.txt",
            category="engineering_build",
            expected_artifacts=["scene.txt"],
        )
        await db.upsert_task_node(node)
        bp = AgentBlueprint(
            name="mcp-default",
            chosen_name="Vesper",
            category="engineering_build",
            system_prompt="Use tools.",
            allowed_tools=list(DEFAULT_ALLOWED_TOOLS),
        )
        await db.upsert_blueprint(bp)
        inst = AgentInstance(
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Vesper",
            category="engineering_build",
            workspace_path=str(tmp_path),
        )
        await db.upsert_instance(inst)

        seen_tools: list[str] = []
        turn = 0

        async def transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            nonlocal turn
            turn += 1
            if tools:
                seen_tools.extend(str(t["function"]["name"]) for t in tools)
            last = messages[-1]["content"]
            if "Assess your fit before editing files" in last:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content=json.dumps({"role_fit_score": 0.9, "epistemic_confidence": 0.9}),
                    usage=TokenUsage(total_tokens=10),
                )
            if turn == 2:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content="",
                    raw_tool_calls=[
                        {"id": "m1", "name": "mcp_blender_render", "arguments": {}},
                        {
                            "id": "w1",
                            "name": "write_file",
                            "arguments": {"path": "scene.txt", "content": "ok"},
                        },
                        {"id": "s1", "name": "submit_work", "arguments": {"summary": "Rendered"}},
                    ],
                    usage=TokenUsage(total_tokens=20),
                )
            return LLMResponse(model=model, tier="specialist", content="done", usage=TokenUsage())

        bus = EventBus()
        runtime = AgentRuntime(
            db=db,
            llm=LLMRouter(transport=transport),
            event_bus=bus,
            comms=CommsBus(db=db, event_bus=bus),
            blackboard=Blackboard(run.task_run_id),
            sandbox=SandboxSettings(),
            mcp_bridge=_StubMCPBridge(),
        )
        res = await runtime.execute_node(
            task_run_id=run.task_run_id,
            node=node,
            blueprint=bp,
            instance=inst,
            workspace_dir=tmp_path,
            neuro_signal=NeuroControlSignal(),
        )
        assert res.completed is True
        assert "mcp_blender_render" in seen_tools
        assert "mcp_resource" in seen_tools
    finally:
        await db.close()


def test_cli_and_rest_mcp_management(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI `orriven mcp` commands and FastAPI `/api/mcp` routes manage presets safely."""
    home = tmp_path / ".orriven"
    monkeypatch.setenv("ORRIVEN_HOME_DIR", str(home))
    monkeypatch.setattr("orriven.core.config.Path.home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr("pathlib.Path.home", staticmethod(lambda: tmp_path))

    runner = CliRunner()
    pre = runner.invoke(cli_app, ["mcp", "presets"])
    assert pre.exit_code == 0 and "godot" in pre.stdout and "blender" in pre.stdout

    add_godot = runner.invoke(cli_app, ["mcp", "add", "godot"])
    assert add_godot.exit_code == 0 and "godot" in add_godot.stdout

    lst = runner.invoke(cli_app, ["mcp", "list"])
    assert lst.exit_code == 0 and "godot" in lst.stdout

    rem = runner.invoke(cli_app, ["mcp", "remove", "godot"])
    assert rem.exit_code == 0

    settings = OrrivenSettings(home_dir=home)
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        default_project_root=tmp_path,
    )
    with TestClient(app) as client:
        post = client.post(
            "/api/mcp/servers",
            json={
                "name": "unity",
                "preset": "unity",
                "headers": {"Authorization": "Bearer super-secret-value"},
            },
        )
        assert post.status_code == 200
        assert post.json()["transport"] == "streamable_http"

        listing = client.get("/api/mcp")
        assert listing.status_code == 200
        payload = listing.json()
        assert "super-secret-value" not in json.dumps(payload)
        unity_entry = next(s for s in payload["servers"] if s["name"] == "unity")
        assert unity_entry["header_keys"] == ["Authorization"]

        deleted = client.delete("/api/mcp/servers/unity")
        assert deleted.status_code == 200 and deleted.json()["status"] == "deleted"
