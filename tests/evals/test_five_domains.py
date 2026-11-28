"""Behavioral evaluation suite across all 5 core domains plus Phase 4 capabilities."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from orriven.agents.models import ReassignmentRequest
from orriven.core.config import OrrivenSettings, SandboxSettings
from orriven.core.events import EventBus
from orriven.core.models import DomainKind, TaskRun
from orriven.core.orchestrator import Orchestrator
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app
from orriven.tools.executor import ToolExecutor
from orriven.tools.mcp_bridge import MCPBridge, MCPServerConfig

DOMAIN_SCENARIOS: list[tuple[DomainKind, str, str, str]] = [
    (
        "coding",
        "Build Python math helper",
        "calc.py",
        "def add(a: int, b: int) -> int:\n    return a + b\n",
    ),
    ("websites", "Build landing page HTML", "index.html", "<!doctype html><h1>Orriven</h1>\n"),
    ("games", "Build 2D canvas game loop", "game.js", "export function tick(dt) { return dt; }\n"),
    (
        "research",
        "Research multi-agent evaluation",
        "report.md",
        "# Evaluation Findings\n\n"
        + ("Multi-signal scoring analysis. " * 20)
        + "https://example.org\n",
    ),
    (
        "novel_writing",
        "Draft opening sci-fi chapter",
        "chapter1.md",
        "# Chapter 1\n\n"
        + ("The orbital station drifted quietly above the terminator. " * 12)
        + "\n",
    ),
]


def _make_domain_router(target_file: str, file_content: str, domain: DomainKind) -> LLMRouter:
    """Create a scripted transport tailored for each domain benchmark."""

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        last_msg = messages[-1]["content"]

        if "Orriven's planner" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": domain,
                        "nodes": [
                            {
                                "key": "n1",
                                "title": f"Create {target_file}",
                                "category": "creative_writing"
                                if domain == "novel_writing"
                                else "research_analysis"
                                if domain == "research"
                                else "engineering_build",
                                "description": f"Produce {target_file}",
                                "depends_on": [],
                                "expected_artifacts": [target_file],
                                "acceptance_criteria": [f"{target_file} matches goal"],
                            }
                        ],
                    }
                ),
                usage=TokenUsage(total_tokens=60, cost_usd=0.001),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": f"{domain}-worker",
                        "tags": [domain],
                        "model_tier": "specialist",
                        "system_prompt": f"Execute {domain} deliverables accurately.",
                        "operating_rules": ["Verify deliverable exists."],
                    }
                ),
                usage=TokenUsage(total_tokens=50, cost_usd=0.0008),
            )

        if "newly created specialist agent" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "chosen_name": f"Harbor-{domain[:3]}",
                        "identity_statement": f"Focuses on {domain} tasks.",
                    }
                ),
                usage=TokenUsage(total_tokens=30, cost_usd=0.0003),
            )

        if "Assess your fit before editing files" in last_msg:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.90,
                        "epistemic_confidence": 0.85,
                        "working_beliefs": ["Ready"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
                usage=TokenUsage(total_tokens=30, cost_usd=0.0003),
            )

        if "Orriven's objective quality evaluator" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps({"judge_score": 0.92, "notes": ["Strong"], "failure_tags": []}),
                usage=TokenUsage(total_tokens=40, cost_usd=0.0005),
            )

        if "reusable, project-agnostic workflow recipe" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "title": f"{domain} deliverable recipe",
                        "trigger_pattern": f"{domain} {target_file}",
                        "steps": [f"Draft {target_file}", "Verify output"],
                    }
                ),
                usage=TokenUsage(total_tokens=40, cost_usd=0.0004),
            )

        tool_count = sum(1 for m in messages if m["role"] == "tool")
        if tool_count == 0:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "w_1",
                        "name": "write_file",
                        "arguments": {"path": target_file, "content": file_content},
                    }
                ],
                usage=TokenUsage(total_tokens=50, cost_usd=0.0005),
            )

        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": "sub_1",
                    "name": "submit_work",
                    "arguments": {"summary": f"Delivered {target_file}", "verification_claims": []},
                }
            ],
            usage=TokenUsage(total_tokens=30, cost_usd=0.0003),
        )

    return LLMRouter(transport=transport)


@pytest.mark.parametrize(("domain", "goal", "target_file", "file_content"), DOMAIN_SCENARIOS)
async def test_five_domain_benchmarks(
    tmp_path: Path,
    domain: DomainKind,
    goal: str,
    target_file: str,
    file_content: str,
) -> None:
    proj = tmp_path / f"proj_{domain}"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    db = Database(settings.resolved_db_path)
    await db.initialize()
    bus = EventBus()
    orch = Orchestrator(
        settings=settings,
        db=db,
        llm=_make_domain_router(target_file, file_content, domain),
        event_bus=bus,
    )

    try:
        run = await orch.execute_run(goal=goal, project_root=proj, domain=domain)
        assert run.status == "completed"
        assert (proj / target_file).is_file()
        evals = await db.list_evaluations(run.task_run_id)
        assert len(evals) == 1
        assert evals[0].verdict == "accept"
    finally:
        await db.close()


async def test_docker_sandbox_command_and_mcp_stdio_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    captured_cmds: list[tuple[Any, ...]] = []

    class FakeProc:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"sandbox_ok\n", b""

        def kill(self) -> None:
            pass

    async def fake_exec(*args: Any, **kwargs: Any) -> FakeProc:
        captured_cmds.append(args)
        return FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    executor = ToolExecutor(
        ws, sandbox=SandboxSettings(mode="docker", docker_network_disabled=True)
    )
    out = await executor.run_command("python -V")
    assert "sandbox_ok" in out
    assert captured_cmds[0][0] == "docker"
    assert "--network" in captured_cmds[0] and "none" in captured_cmds[0]

    # Exercise MCPBridge.connect_all and call_tool using synthetic mcp modules
    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def initialize(self) -> None:
            return None

        async def list_tools(self) -> Any:
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(
                        name="echo",
                        description="Echo text",
                        inputSchema={"type": "object", "properties": {}},
                    )
                ]
            )

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            return SimpleNamespace(content=[SimpleNamespace(text=f"{name}:{arguments}")])

    class FakeStdioCtx:
        async def __aenter__(self) -> tuple[str, str]:
            return "r", "w"

        async def __aexit__(self, *args: Any) -> None:
            return None

    fake_mcp = SimpleNamespace(
        ClientSession=lambda r, w: FakeSession(),
        StdioServerParameters=lambda **kw: kw,
    )
    fake_stdio = SimpleNamespace(stdio_client=lambda params: FakeStdioCtx())
    monkeypatch.setitem(sys.modules, "mcp", fake_mcp)
    monkeypatch.setitem(sys.modules, "mcp.client", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "mcp.client.stdio", fake_stdio)
    monkeypatch.setattr(MCPBridge, "sdk_available", staticmethod(lambda: True))

    bridge = MCPBridge({"demo": MCPServerConfig(command="echo")})
    specs = await bridge.connect_all()
    assert len(specs) == 1
    assert specs[0].qualified_name == "mcp_demo_echo"
    res = await bridge.call_tool("mcp_demo_echo", {"msg": "hi"})
    assert "echo:{'msg': 'hi'}" in res
    await bridge.close()


def test_sdd06_dag_cognition_reassignment_and_memory_search_endpoints(tmp_path: Path) -> None:
    proj = tmp_path / "api_proj"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        llm_router=_make_domain_router("a.py", "x=1\n", "coding"),
        default_project_root=proj,
    )
    with TestClient(app) as client:
        db: Database = app.state.db
        run = TaskRun(goal="Endpoint check", domain="coding", project_root=str(proj))
        req = ReassignmentRequest(
            task_run_id=run.task_run_id,
            source_instance_id="agt_1",
            source_node_id="node_1",
            request_type="volunteer_transfer",
            reason="Idle and better suited",
        )
        asyncio.run(db.create_task_run(run))
        asyncio.run(db.upsert_reassignment(req))

        assert client.get(f"/api/runs/{run.task_run_id}/dag").status_code == 200
        assert client.get(f"/api/runs/{run.task_run_id}/cognition").status_code == 200
        assert client.get("/api/memory/search?q=test").status_code == 200
        dec = client.post(
            f"/api/reassignments/{req.request_id}/decide", json={"approved": True}
        )
        assert dec.status_code == 200
        assert dec.json()["status"] == "approved"
