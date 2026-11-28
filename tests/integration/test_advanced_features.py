"""Integration tests for DAG splitting, tournaments, crossover, RRF memory, MCP, and API."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from orriven.agents.cognition import AgentExecutionResult
from orriven.agents.evolution import EvolutionEngine
from orriven.agents.models import AgentBlueprint
from orriven.cli.main import app as cli_app
from orriven.core.config import OrrivenSettings
from orriven.core.events import EventBus
from orriven.core.models import EvaluationRecord, TaskNode, TaskRun
from orriven.core.orchestrator import Orchestrator
from orriven.core.scorer import MultiSignalScorer
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.memory.engine import MemoryManager, embed_text_local
from orriven.memory.models import MicroTaskRecipe
from orriven.server.app import create_app
from orriven.tools.mcp_bridge import MCPBridge, MCPServerConfig, MCPToolSpec


def _advanced_router() -> LLMRouter:
    """Deterministic transport supporting split, tournament, crossover, and judge."""
    state = {"split_done": False, "file_counter": 0}

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        last_msg = messages[-1]["content"]

        if "Orriven's planner splitting a task" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "nodes": [
                            {
                                "key": "s1",
                                "title": "Write part A",
                                "category": "engineering_build",
                                "description": "Create part_a.py",
                                "depends_on": [],
                                "expected_artifacts": ["part_a.py"],
                                "acceptance_criteria": ["part_a exists"],
                            },
                            {
                                "key": "s2",
                                "title": "Write part B",
                                "category": "engineering_build",
                                "description": "Create part_b.py",
                                "depends_on": ["s1"],
                                "expected_artifacts": ["part_b.py"],
                                "acceptance_criteria": ["part_b exists"],
                            },
                        ]
                    }
                ),
                usage=TokenUsage(total_tokens=70, cost_usd=0.001),
            )

        if "Orriven's planner" in sys_msg:
            is_tourney = "tournament" in last_msg.lower()
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": "coding",
                        "nodes": [
                            {
                                "key": "n1",
                                "title": "Build tournament file"
                                if is_tourney
                                else "Build split-able module",
                                "category": "engineering_build",
                                "description": (
                                    "Create part_a.py"
                                    if is_tourney
                                    else "Deliver parts A and B"
                                ),
                                "depends_on": [],
                                "expected_artifacts": (
                                    ["part_a.py"] if is_tourney else ["part_a.py", "part_b.py"]
                                ),
                                "acceptance_criteria": ["files exist"],
                            }
                        ],
                    }
                ),
                usage=TokenUsage(total_tokens=70, cost_usd=0.001),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "module-builder",
                        "tags": ["python", "engineering_build"],
                        "model_tier": "specialist",
                        "system_prompt": "Write clean Python artifacts.",
                        "operating_rules": ["Check file paths."],
                    }
                ),
                usage=TokenUsage(total_tokens=50, cost_usd=0.001),
            )

        if "newly created specialist agent" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {"chosen_name": "Alder", "identity_statement": "Builds modular Python."}
                ),
                usage=TokenUsage(total_tokens=30, cost_usd=0.0005),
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
                usage=TokenUsage(total_tokens=30, cost_usd=0.0005),
            )

        if "Orriven's objective quality evaluator" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps({"judge_score": 0.90, "notes": ["Clean"], "failure_tags": []}),
                usage=TokenUsage(total_tokens=40, cost_usd=0.0005),
            )

        if "reusable, project-agnostic workflow recipe" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "title": "Modular split workflow",
                        "trigger_pattern": "Split broad task",
                        "steps": ["Create part A", "Create part B"],
                    }
                ),
                usage=TokenUsage(total_tokens=40, cost_usd=0.0005),
            )

        # Agent tool loop
        user_content = messages[1]["content"]
        tool_count = sum(1 for m in messages if m["role"] == "tool")
        if "Deliver parts A and B" in user_content and not state["split_done"] and tool_count == 0:
            state["split_done"] = True
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "split_1",
                        "name": "request_reassignment",
                        "arguments": {
                            "request_type": "request_split",
                            "reason": "Too broad; split into part A and part B",
                        },
                    }
                ],
                usage=TokenUsage(total_tokens=40, cost_usd=0.0005),
            )

        target_file = "part_b.py" if "part_b.py" in user_content else "part_a.py"
        if tool_count == 0:
            state["file_counter"] += 1
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": f"w_{state['file_counter']}",
                        "name": "write_file",
                        "arguments": {"path": target_file, "content": "VALUE = 1\n"},
                    }
                ],
                usage=TokenUsage(total_tokens=40, cost_usd=0.0005),
            )

        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": "sub",
                    "name": "submit_work",
                    "arguments": {"summary": f"Created {target_file}", "verification_claims": []},
                }
            ],
            usage=TokenUsage(total_tokens=30, cost_usd=0.0005),
        )

    return LLMRouter(transport=transport)


async def test_dynamic_node_split_and_tournament_topology(tmp_path: Path) -> None:
    proj_split = tmp_path / "split_proj"
    proj_split.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    db = Database(settings.resolved_db_path)
    await db.initialize()
    bus = EventBus()
    orch = Orchestrator(settings=settings, db=db, llm=_advanced_router(), event_bus=bus)

    try:
        run_split = await orch.execute_run(
            goal="Build module across parts A and B",
            project_root=proj_split,
            domain="coding",
        )
        assert run_split.status == "completed"
        assert run_split.replan_cycles >= 1
        assert (proj_split / "part_a.py").is_file()
        assert (proj_split / "part_b.py").is_file()

        proj_tourney = tmp_path / "tourney_proj"
        proj_tourney.mkdir()
        run_t = await orch.execute_run(
            goal="Build single file in tournament",
            project_root=proj_tourney,
            domain="coding",
            topology_override="tournament",
        )
        assert run_t.status == "completed"
        evals = await db.list_evaluations(run_t.task_run_id)
        assert len(evals) >= 2
    finally:
        await db.close()


async def test_crossover_rrf_memory_decay_and_research_scorer(tmp_path: Path) -> None:
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    db = Database(settings.resolved_db_path)
    await db.initialize()
    bus = EventBus()
    router = _advanced_router()
    evo = EvolutionEngine(db=db, llm=router, event_bus=bus)
    mem = MemoryManager(db=db, llm=router, event_bus=bus)
    scorer = MultiSignalScorer(llm=router)

    try:
        bp_a = AgentBlueprint(
            name="bp-a",
            chosen_name="Cairn",
            category="research_analysis",
            tags=["citations"],
            system_prompt="Verify citations.",
            operating_rules=["Include source links."],
            lifecycle_state="elite",
        )
        bp_b = AgentBlueprint(
            name="bp-b",
            chosen_name="Linden",
            category="creative_writing",
            tags=["structure"],
            system_prompt="Write clear prose.",
            operating_rules=["Use structured headings."],
            lifecycle_state="proven",
        )
        await db.upsert_blueprint(bp_a)
        await db.upsert_blueprint(bp_b)

        node = TaskNode(
            task_run_id="run_x",
            title="Write structured research synthesis",
            category="research_analysis",
            expected_artifacts=["report.md"],
        )
        hybrid = await evo.crossover_elites(
            task_run_id="run_x", parent_a=bp_a, parent_b=bp_b, node=node, domain="research"
        )
        assert len(hybrid.operating_rules) == 2

        # Hybrid RRF memory + decay pruning
        good_rcp = MicroTaskRecipe(
            domain="research",
            category="research_analysis",
            title="Verify source links in markdown report",
            trigger_pattern="research markdown citations",
            steps=["Collect URLs", "Check formatting"],
            confidence=0.90,
        )
        weak_rcp = MicroTaskRecipe(
            domain="research",
            category="research_analysis",
            title="Bad failing workflow",
            trigger_pattern="research markdown",
            steps=["Guess facts"],
            confidence=0.40,
        )
        await db.upsert_recipe(good_rcp)
        await db.upsert_recipe_embedding(
            good_rcp.recipe_id, embed_text_local("Verify source links in markdown report")
        )
        await db.upsert_recipe(weak_rcp)
        await mem.penalize_applied_recipes([weak_rcp])
        await mem.penalize_applied_recipes([weak_rcp])
        pruned = await db.prune_weak_recipes(min_confidence=0.35)
        assert pruned == 1

        recalled = await mem.recall(goal="research markdown report citations", domain="research")
        assert len(recalled.recipes) == 1
        assert recalled.recipes[0].recipe_id == good_rcp.recipe_id

        # Research deterministic check (words + headings + URLs)
        ws = tmp_path / "res_ws"
        ws.mkdir()
        (ws / "report.md").write_text(
            "# Research Report\n\n" + ("evidence analysis detail " * 25) + "https://example.org\n",
            encoding="utf-8",
        )
        ev = await scorer.evaluate(
            task_run_id="run_x",
            domain="research",
            node=node,
            blueprint=hybrid,
            instance_id="agt_1",
            workspace_dir=ws,
            execution=AgentExecutionResult(
                completed=True, summary="Report written", files_touched=["report.md"]
            ),
            proposal=None,
        )
        assert ev.deterministic_score == 1.0
        assert any("Citation links found: 1" in e for e in ev.evidence)
    finally:
        await db.close()


def test_mcp_bridge_cli_commands_and_feedback_api(tmp_path: Path) -> None:
    bridge = MCPBridge({"fs": MCPServerConfig(command="npx", args=["-y", "server"])})
    bridge._tool_specs["mcp_fs_read"] = MCPToolSpec(
        qualified_name="mcp_fs_read",
        server_name="fs",
        tool_name="read",
        description="Read via MCP",
    )
    schemas = bridge.openai_tool_schemas()
    assert schemas[0]["function"]["name"] == "mcp_fs_read"

    # CLI export/import + feedback API
    proj = tmp_path / "cli_proj"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        llm_router=_advanced_router(),
        default_project_root=proj,
    )

    with TestClient(app) as client:
        import asyncio

        db: Database = app.state.db
        run = TaskRun(goal="Feedback test", domain="coding", project_root=str(proj))
        bp = AgentBlueprint(
            name="fb-bp", chosen_name="Tamar", category="coding", system_prompt="Code"
        )
        node = TaskNode(task_run_id=run.task_run_id, title="Task 1", category="coding")
        ev = EvaluationRecord(
            task_run_id=run.task_run_id,
            task_node_id=node.node_id,
            agent_instance_id="agt_fb",
            blueprint_id=bp.blueprint_id,
            judge_score=0.8,
            governance_score=0.8,
            efficiency_score=0.8,
            composite_score=0.8,
            verdict="accept",
        )
        asyncio.run(db.create_task_run(run))
        asyncio.run(db.upsert_blueprint(bp))
        asyncio.run(db.upsert_task_node(node))
        asyncio.run(db.insert_evaluation(ev))

        fb_resp = client.post(
            f"/api/runs/{run.task_run_id}/feedback",
            json={"eval_id": ev.eval_id, "human_score": 1.0},
        )
        assert fb_resp.status_code == 200
        assert fb_resp.json()["human_score"] == 1.0

        reas_resp = client.get(f"/api/runs/{run.task_run_id}/reassignments")
        assert reas_resp.status_code == 200
        assert reas_resp.json() == []

    runner = CliRunner()
    export_path = tmp_path / "agents.json"
    env = {"ORRIVEN_HOME_DIR": str(tmp_path / ".orriven")}
    res_exp = runner.invoke(cli_app, ["agents", "export", str(export_path)], env=env)
    assert res_exp.exit_code == 0
    assert export_path.is_file()
    res_prune = runner.invoke(cli_app, ["memory", "prune"], env=env)
    assert res_prune.exit_code == 0
