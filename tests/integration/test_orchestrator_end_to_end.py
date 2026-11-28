"""End-to-end integration tests for Orchestrator, evolution, reassignment, memory, and API."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from orriven.agents.evolution import EvolutionEngine
from orriven.agents.models import AgentBlueprint
from orriven.core.config import OrrivenSettings
from orriven.core.events import EventBus
from orriven.core.models import EvaluationRecord, TaskNode
from orriven.core.orchestrator import Orchestrator
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app


def _make_scripted_router() -> LLMRouter:
    """Create a deterministic LLM transport simulating planner, agents, judge, and memory."""
    turn_state = {"reassigned_once": False}

    async def scripted_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        last_msg = messages[-1]["content"]

        if "Orriven's planner" in sys_msg:
            desc_prefix = "TRIGGER_REASSIGN " if "TRIGGER_REASSIGN" in last_msg else ""
            payload = {
                "domain": "coding",
                "nodes": [
                    {
                        "key": "n1",
                        "title": "Write greeting module and test",
                        "category": "engineering_build",
                        "description": (
                            f"{desc_prefix}Create hello.py returning hello and test_hello.py"
                        ),
                        "depends_on": [],
                        "expected_artifacts": ["hello.py", "test_hello.py"],
                        "acceptance_criteria": ["pytest passes"],
                    }
                ],
            }
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(payload),
                usage=TokenUsage(total_tokens=100, cost_usd=0.001),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "python-tdd-builder",
                        "tags": ["python", "pytest", "engineering_build"],
                        "model_tier": "specialist",
                        "system_prompt": "Write clean Python code and pytest unit tests.",
                        "operating_rules": ["Always verify with pytest before submitting."],
                    }
                ),
                usage=TokenUsage(total_tokens=80, cost_usd=0.001),
            )

        if "newly created specialist agent" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "chosen_name": "Kestrel",
                        "identity_statement": "Builds tested Python modules accurately.",
                    }
                ),
                usage=TokenUsage(total_tokens=40, cost_usd=0.0005),
            )

        if "Assess your fit before editing files" in last_msg:
            if "TRIGGER_REASSIGN" in last_msg and not turn_state["reassigned_once"]:
                turn_state["reassigned_once"] = True
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content=json.dumps(
                        {
                            "role_fit_score": 0.25,
                            "epistemic_confidence": 0.30,
                            "working_beliefs": ["Needs engineering_build specialist"],
                            "identified_gaps": ["Requires Python test expertise"],
                            "recommend_reassignment": True,
                            "reassignment_reason": "Need Python specialist",
                            "recommended_category": "engineering_build",
                        }
                    ),
                    usage=TokenUsage(total_tokens=50, cost_usd=0.0005),
                )
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.92,
                        "epistemic_confidence": 0.88,
                        "working_beliefs": ["Workspace ready"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
                usage=TokenUsage(total_tokens=50, cost_usd=0.0005),
            )

        if "Orriven's objective quality evaluator" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "judge_score": 0.92,
                        "notes": ["Clean implementation and verified tests."],
                        "failure_tags": [],
                    }
                ),
                usage=TokenUsage(total_tokens=60, cost_usd=0.001),
            )

        if "reusable, project-agnostic workflow recipe" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "title": "Build and test Python module",
                        "trigger_pattern": "Python module with pytest verification",
                        "steps": ["Write module", "Write pytest tests", "Run pytest"],
                        "pitfalls_to_avoid": ["Skip testing"],
                        "verification_checks": ["pytest -q"],
                    }
                ),
                usage=TokenUsage(total_tokens=50, cost_usd=0.0005),
            )

        # Tool-calling loop for AgentRuntime
        tool_msg_count = sum(1 for m in messages if m["role"] == "tool")
        if tool_msg_count == 0:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "tc_1",
                        "name": "write_file",
                        "arguments": {
                            "path": "hello.py",
                            "content": "def greet() -> str:\n    return 'hello'\n",
                        },
                    },
                    {
                        "id": "tc_2",
                        "name": "write_file",
                        "arguments": {
                            "path": "test_hello.py",
                            "content": (
                                "from hello import greet\n\n"
                                "def test_greet() -> None:\n"
                                "    assert greet() == 'hello'\n"
                            ),
                        },
                    },
                ],
                usage=TokenUsage(total_tokens=90, cost_usd=0.001),
            )

        if tool_msg_count == 2:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "tc_3",
                        "name": "run_command",
                        "arguments": {"command": "pytest -q"},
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
                    "id": "tc_4",
                    "name": "submit_work",
                    "arguments": {
                        "summary": "Created hello.py and verified with pytest.",
                        "verification_claims": ["pytest -q passed"],
                    },
                }
            ],
            usage=TokenUsage(total_tokens=40, cost_usd=0.0005),
        )

    return LLMRouter(transport=scripted_transport)


async def test_orchestrator_full_run_and_memory_recall(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    db = Database(settings.resolved_db_path)
    await db.initialize()
    bus = EventBus()
    router = _make_scripted_router()
    orch = Orchestrator(settings=settings, db=db, llm=router, event_bus=bus)

    try:
        run = await orch.execute_run(
            goal="Create hello.py with pytest unit test",
            project_root=proj,
            domain="coding",
            autonomy="auto",
        )
        assert run.status == "completed"
        assert (proj / "hello.py").is_file()
        assert (proj / "test_hello.py").is_file()

        blueprints = await db.list_blueprints()
        assert any(bp.chosen_name == "Kestrel" and bp.runs_count == 1 for bp in blueprints)

        proposals = await db.list_proposals(task_run_id=run.task_run_id)
        assert len(proposals) == 1
        assert proposals[0].status == "merged"

        recalled = await orch.memory.recall(
            goal="Create Python module with pytest", domain="coding"
        )
        assert len(recalled.recipes) >= 1
        assert len(recalled.episodes) == 1

        # Verify bottom-up reassignment flow when an agent flags mismatch
        run_reassign = await orch.execute_run(
            goal="TRIGGER_REASSIGN Create hello.py with pytest",
            project_root=proj,
            domain="coding",
            autonomy="auto",
        )
        assert run_reassign.status == "completed"
        reassignments = await db.list_reassignments(run_reassign.task_run_id)
        assert len(reassignments) == 1
        assert reassignments[0].status == "approved"
    finally:
        await db.close()


async def test_evolution_promotes_strong_and_destructs_weak(tmp_path: Path) -> None:
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    db = Database(settings.resolved_db_path)
    await db.initialize()
    bus = EventBus()
    evo = EvolutionEngine(db=db, llm=_make_scripted_router(), event_bus=bus)

    try:
        strong = AgentBlueprint(
            name="strong-bp",
            chosen_name="Vesper",
            category="engineering_build",
            system_prompt="Strong specialist.",
        )
        weak = AgentBlueprint(
            name="weak-bp",
            chosen_name="Flint",
            category="engineering_build",
            system_prompt="Weak specialist.",
        )
        await db.upsert_blueprint(strong)
        await db.upsert_blueprint(weak)

        node = TaskNode(task_run_id="run_evo", title="Build module", category="engineering_build")
        for _ in range(3):
            ev_good = EvaluationRecord(
                task_run_id="run_evo",
                task_node_id=node.node_id,
                agent_instance_id="agt_1",
                blueprint_id=strong.blueprint_id,
                judge_score=0.9,
                governance_score=0.9,
                efficiency_score=0.9,
                composite_score=0.90,
                verdict="accept",
            )
            strong = await evo.record_outcome(
                task_run_id="run_evo", blueprint=strong, evaluation=ev_good, tokens_used=100
            )
        assert strong.lifecycle_state == "proven"

        for _ in range(4):
            ev_bad = EvaluationRecord(
                task_run_id="run_evo",
                task_node_id=node.node_id,
                agent_instance_id="agt_2",
                blueprint_id=weak.blueprint_id,
                judge_score=0.3,
                governance_score=0.4,
                efficiency_score=0.5,
                composite_score=0.35,
                verdict="reject",
                failure_tags=["broken_tests"],
            )
            weak = await evo.record_outcome(
                task_run_id="run_evo", blueprint=weak, evaluation=ev_bad, tokens_used=200
            )
        assert weak.lifecycle_state == "destructed"
        active = await db.list_blueprints(include_destructed=False)
        assert all(bp.blueprint_id != weak.blueprint_id for bp in active)
    finally:
        await db.close()


def test_server_live_endpoints_and_v1_upgrade(tmp_path: Path) -> None:
    proj = tmp_path / "api_proj"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        llm_router=_make_scripted_router(),
        default_project_root=proj,
    )

    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["schema_version"] == 11

        mem = client.get("/api/memory").json()
        assert "recipes" in mem and "episodes" in mem


async def test_parallel_wave_distinct_identities_peer_comms_and_summary(tmp_path: Path) -> None:
    """Parallel tasks in one category must get distinct names, peer roster, and rich summary."""
    from orriven.core.models import Session

    proj = tmp_path / "relativity_proj"
    proj.mkdir()
    captured_user_prompts: list[str] = []
    sent_peer_once = {"done": False}

    async def multi_agent_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = str(messages[0]["content"])
        last_msg = str(messages[-1]["content"])

        if "Orriven's planner" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": "research",
                        "nodes": [
                            {
                                "key": "sr",
                                "title": "Research Special Relativity",
                                "category": "research_analysis",
                                "description": "Write sr.md",
                                "depends_on": [],
                                "expected_artifacts": ["sr.md"],
                                "acceptance_criteria": ["sr.md created"],
                            },
                            {
                                "key": "gr",
                                "title": "Research General Relativity",
                                "category": "research_analysis",
                                "description": "Write gr.md",
                                "depends_on": [],
                                "expected_artifacts": ["gr.md"],
                                "acceptance_criteria": ["gr.md created"],
                            },
                            {
                                "key": "exp",
                                "title": "Research Experimental Tests",
                                "category": "research_analysis",
                                "description": "Write exp.md",
                                "depends_on": [],
                                "expected_artifacts": ["exp.md"],
                                "acceptance_criteria": ["exp.md created"],
                            },
                        ],
                    }
                ),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "physics-researcher",
                        "tags": ["physics", "relativity"],
                        "model_tier": "specialist",
                        "system_prompt": "Research and document findings cleanly.",
                        "operating_rules": ["Coordinate with teammates."],
                    }
                ),
            )

        if "newly created specialist agent" in sys_msg:
            if "Special Relativity" in last_msg:
                chosen = "Nadia"
            elif "General Relativity" in last_msg:
                chosen = "Julian"
            else:
                chosen = "Elena"
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "chosen_name": chosen,
                        "identity_statement": "Researches theoretical physics thoroughly.",
                    }
                ),
            )

        if "Assess your fit before editing files" in last_msg:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.9,
                        "epistemic_confidence": 0.9,
                        "working_beliefs": ["Ready to research"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
            )

        if "Orriven's objective quality evaluator" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps({"judge_score": 0.93, "notes": ["Solid"], "failure_tags": []}),
            )

        if "reusable, project-agnostic workflow recipe" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "title": "Physics synthesis",
                        "trigger_pattern": "relativity",
                        "steps": ["Research", "Write summary"],
                        "pitfalls_to_avoid": [],
                        "verification_checks": [],
                    }
                ),
            )

        # Agent execution turns
        first_user = next(str(m["content"]) for m in messages if m["role"] == "user")
        tool_msg_count = sum(1 for m in messages if m["role"] == "tool")
        if tool_msg_count == 0:
            captured_user_prompts.append(first_user)
            target_file = (
                "sr.md"
                if "Task: Research Special Relativity" in first_user
                else "gr.md"
                if "Task: Research General Relativity" in first_user
                else "exp.md"
            )
            calls: list[dict[str, Any]] = [
                {
                    "id": f"w_{target_file}",
                    "name": "write_file",
                    "arguments": {
                        "path": target_file,
                        "content": (
                            f"# {target_file}\n\n"
                            + ("Einstein relativity physics analysis and verified notes. " * 10)
                            + "\n"
                        ),
                    },
                }
            ]
            if not sent_peer_once["done"] and "Julian" in first_user:
                sent_peer_once["done"] = True
                calls.append(
                    {
                        "id": "msg_peer",
                        "name": "send_message",
                        "arguments": {
                            "recipient_id": "Julian",
                            "kind": "provide_info",
                            "summary": "Sharing reference terminology",
                            "body": "Use consistent metric signature across sections.",
                        },
                    }
                )
            return LLMResponse(model=model, tier="specialist", content="", raw_tool_calls=calls)

        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": "sub_1",
                    "name": "submit_work",
                    "arguments": {
                        "summary": "Completed research section cleanly.",
                        "verification_claims": ["Markdown verified"],
                    },
                }
            ],
        )

    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    db = Database(settings.resolved_db_path)
    await db.initialize()
    bus = EventBus()
    router = LLMRouter(transport=multi_agent_transport)
    orch = Orchestrator(settings=settings, db=db, llm=router, event_bus=bus)

    try:
        ses = await db.create_session(
            Session(title="Relativity Study", source_type="local", project_root=str(proj))
        )
        seen_msg_at_completion: dict[str, int] = {"count": 0}

        async def _on_bus_event(evt: Any) -> None:
            if evt.event_type == "run_completed":
                msgs_now = await db.list_session_messages(ses.session_id)
                seen_msg_at_completion["count"] = len(msgs_now)

        bus.subscribe_global(_on_bus_event)
        run = await orch.execute_run(
            goal="Research theory of relativity",
            project_root=proj,
            session_id=ses.session_id,
        )
        assert run.status == "completed"

        instances = await db.list_instances(run.task_run_id)
        display_names = [i.display_name for i in instances]
        blueprint_ids = [i.blueprint_id for i in instances]
        assert len(instances) == 3
        assert len(set(display_names)) == 3
        assert len(set(blueprint_ids)) == 3
        assert {"Nadia", "Julian", "Elena"} == set(display_names)

        # Collision fallback chooses a completely different name instead of Name-2
        from orriven.agents.evolution import _sanitize_chosen_name

        assert _sanitize_chosen_name("Aria", {"Aria"}) == "Clara"
        assert _sanitize_chosen_name("Aria", {"Aria", "Clara"}) == "Julian"

        # Turn 0 must already show teammates and Team Collaboration Protocol
        assert len(captured_user_prompts) == 3
        assert all("Active peer specialists in this run" in p for p in captured_user_prompts)
        assert all("task='Research " in p for p in captured_user_prompts)

        # Inter-agent message was persisted
        inter_msgs = await db.list_messages(run.task_run_id)
        assert len(inter_msgs) >= 1

        # Completion report was stored BEFORE run_completed fired, including files & breakdown
        assert seen_msg_at_completion["count"] >= 1
        session_msgs = await db.list_session_messages(ses.session_id)
        final_msg = session_msgs[-1].content
        assert "### Task Run Completed" in final_msg
        assert "Files Created & Updated" in final_msg
        assert "[sr.md](sr.md)" in final_msg
        assert "[gr.md](gr.md)" in final_msg
        assert "[exp.md](exp.md)" in final_msg
        assert "Team Breakdown" in final_msg
        assert "Julian" in final_msg
    finally:
        await db.close()


async def test_continuous_parallel_scheduler_no_wave_barrier_and_live_comms(
    tmp_path: Path,
) -> None:
    """Verify concurrent spawning, continuous unblocking, and live mid-run inbox comms."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "README.md").write_text("# Parallel Test\n", encoding="utf-8")

    timing: dict[str, float] = {}
    concurrency = {"active": 0, "peak": 0}
    agent_names = ["Soren", "Linnea", "Caleb", "Tamar"]
    wake_idx = {"n": 0}

    async def concurrent_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = str(messages[0]["content"])
        user_last = str(messages[-1]["content"])

        if "Orriven's planner" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": "hybrid",
                        "nodes": [
                            {
                                "key": "fast_a",
                                "title": "Fast Research Track",
                                "category": "research_analysis",
                                "description": "Finish quickly to unblock child_d",
                                "depends_on": [],
                                "expected_artifacts": ["fast_a.md"],
                                "acceptance_criteria": ["Created fast_a.md"],
                            },
                            {
                                "key": "slow_b",
                                "title": "Slow Build Track",
                                "category": "engineering_build",
                                "description": "Long running parallel build",
                                "depends_on": [],
                                "expected_artifacts": ["slow_b.py"],
                                "acceptance_criteria": ["Created slow_b.py"],
                            },
                            {
                                "key": "peer_c",
                                "title": "Parallel Comms Track",
                                "category": "research_analysis",
                                "description": "Ask Orriven and broadcast team update",
                                "depends_on": [],
                                "expected_artifacts": ["peer_c.md"],
                                "acceptance_criteria": ["Created peer_c.md"],
                            },
                            {
                                "key": "child_d",
                                "title": "Downstream Dependent Track",
                                "category": "engineering_build",
                                "description": (
                                    "Starts right after fast_a without waiting on slow_b"
                                ),
                                "depends_on": ["fast_a"],
                                "expected_artifacts": ["child_d.py"],
                                "acceptance_criteria": ["Created child_d.py"],
                            },
                        ],
                    }
                ),
            )

        if "Orriven's agent architect" in sys_msg:
            await asyncio.sleep(0.03)
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "parallel-worker",
                        "tags": ["research_analysis", "engineering_build", "hybrid"],
                        "model_tier": "specialist",
                        "system_prompt": "Work concurrently and share contracts cleanly.",
                        "operating_rules": ["Collaborate actively."],
                    }
                ),
            )

        if "waking up for the first time" in sys_msg:
            await asyncio.sleep(0.03)
            idx = wake_idx["n"]
            wake_idx["n"] += 1
            chosen = agent_names[idx % len(agent_names)]
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {"chosen_name": chosen, "identity_statement": f"Parallel agent {chosen}"}
                ),
            )

        if "Orriven's executive coordinator" in sys_msg:
            timing["orriven_inbox_handled"] = time.monotonic()
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "decision": "Proceed with unified schema v2.",
                        "raise_rigor": False,
                        "raise_attention": False,
                        "blackboard_key": "exec_schema",
                        "blackboard_value": "v2",
                    }
                ),
            )

        if "Recommend_reassignment" in user_last or "recommend_reassignment" in user_last:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.94,
                        "epistemic_confidence": 0.9,
                        "working_beliefs": ["Aligned"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
            )

        if (
            "evaluating an AI agent submission" in sys_msg
            or "Orriven's strict quality judge" in sys_msg
        ):
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {"judge_score": 0.95, "verdict": "accept", "evidence": ["verified"]}
                ),
            )

        if "consolidat" in sys_msg.lower() or "recipe" in sys_msg.lower():
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "title": "Parallel run",
                        "trigger_pattern": "parallel",
                        "steps": ["Execute concurrently"],
                        "pitfalls_to_avoid": [],
                        "verification_checks": [],
                    }
                ),
            )

        first_user = next(str(m["content"]) for m in messages if m["role"] == "user")
        tool_msgs = [m for m in messages if m["role"] == "tool"]

        key = (
            "fast_a"
            if "Task: Fast Research Track" in first_user
            else "slow_b"
            if "Task: Slow Build Track" in first_user
            else "peer_c"
            if "Task: Parallel Comms Track" in first_user
            else "child_d"
        )

        if not tool_msgs:
            concurrency["active"] += 1
            concurrency["peak"] = max(concurrency["peak"], concurrency["active"])
            timing.setdefault(f"{key}_start", time.monotonic())
            try:
                if key == "slow_b":
                    await asyncio.sleep(0.65)
                elif key == "peer_c":
                    await asyncio.sleep(0.05)
                else:
                    await asyncio.sleep(0.02)
            finally:
                concurrency["active"] -= 1

            fname = {
                "fast_a": "fast_a.md",
                "slow_b": "slow_b.py",
                "peer_c": "peer_c.md",
                "child_d": "child_d.py",
            }[key]
            content = (
                "# verified content with details\n" * 6
                if fname.endswith(".md")
                else "def ok() -> int:\n    return 42\n"
            )
            calls: list[dict[str, Any]] = [
                {
                    "id": f"w_{key}",
                    "name": "write_file",
                    "arguments": {"path": fname, "content": content},
                }
            ]
            if key == "peer_c":
                calls.append(
                    {
                        "id": "ask_orriven",
                        "name": "send_message",
                        "arguments": {
                            "recipient_id": "orriven",
                            "kind": "request_info",
                            "summary": "Confirm schema version",
                            "body": "Should we target v2?",
                        },
                    }
                )
                calls.append(
                    {
                        "id": "bcast_team",
                        "name": "send_message",
                        "arguments": {
                            "recipient_id": "all",
                            "kind": "provide_info",
                            "summary": "Research metrics aligned",
                            "body": "Sharing common metrics across teams.",
                        },
                    }
                )
            return LLMResponse(model=model, tier="specialist", content="", raw_tool_calls=calls)

        timing[f"{key}_end"] = time.monotonic()
        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": f"sub_{key}",
                    "name": "submit_work",
                    "arguments": {"summary": f"Done {key}", "verification_claims": ["checked"]},
                }
            ],
        )

    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    db = Database(settings.resolved_db_path)
    await db.initialize()
    bus = EventBus()
    router = LLMRouter(transport=concurrent_transport)
    orch = Orchestrator(settings=settings, db=db, llm=router, event_bus=bus)

    try:
        run = await orch.execute_run(
            goal="Run parallel research and engineering", project_root=proj
        )
        assert run.status == "completed"

        # Multiple independent agents overlapped concurrently instead of running in a serial queue
        assert concurrency["peak"] >= 2

        # child_d (depends_on=['fast_a']) MUST start BEFORE slow_b finishes (no wave barrier!)
        assert timing["child_d_start"] < timing["slow_b_end"]

        # Both distinct groups ran simultaneously and self-named agents got unique names
        groups = await db.list_groups(run.task_run_id)
        instances = await db.list_instances(run.task_run_id)
        assert len({g.category for g in groups}) == 2
        assert len({i.display_name for i in instances}) == 4
        msgs = await db.list_messages(run.task_run_id)
        assert any(m.recipient_id == "all" and m.recipient_name == "All agents" for m in msgs)
        assert any(m.recipient_id == "orriven" for m in msgs)
    finally:
        await db.close()
