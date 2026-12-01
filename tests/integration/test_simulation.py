"""Integration tests for multi-biome standalone Simulation profiles & chat isolation."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from orriven.core.config import OrrivenSettings
from orriven.core.planner import normalize_domain_for_goal
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app
from orriven.simulation import (
    SimulationController,
    extract_goal_dimensions,
    infer_biome_from_goal,
    infer_simulation_profile,
)


def test_multi_scale_biome_and_dimension_inference() -> None:
    assert infer_biome_from_goal("50m x 40m island survival simulation") == "island"
    assert extract_goal_dimensions("50m x 40m island survival simulation") == (
        50.0,
        40.0,
        "50m × 40m",
    )
    assert infer_biome_from_goal("Simulate an ocean coral ecosystem with predators") == "ecosystem"
    assert infer_biome_from_goal("Model urban traffic intersections and bus routes") == "urban_grid"
    assert infer_biome_from_goal("Simulate orbital satellite rendezvous") == "orbital_space"
    assert infer_biome_from_goal("Warehouse robot swarm picking packages") == "warehouse_swarm"
    assert infer_biome_from_goal("Packet routing & firewall topology") == "cyber_network"
    assert infer_biome_from_goal("3D physics wind tunnel lab experiment") == "research_lab"

    quantum = infer_simulation_profile("Simulate a quantum double-well electron wavefunction")
    assert quantum["scale"] == "quantum"
    assert quantum["ground_style"] == "quantum_field"
    assert quantum["terrain_shape"] == "sphere"

    chem = infer_simulation_profile("Simulate catalytic molecular bonding inside a reaction vessel")
    assert chem["scale"] == "molecular"
    assert chem["simulation_mode"] == "chemistry"
    assert chem["ground_style"] == "reaction_vessel"

    hist = infer_simulation_profile("Simulate Roman trade routes and empire diplomacy")
    assert hist["simulation_mode"] == "historical"

    market = infer_simulation_profile("Simulate an economic market crash with tariffs")
    assert market["simulation_mode"] == "economic"

    # Normal chat normalizer never routes to simulation anymore
    assert normalize_domain_for_goal("simulation", "Simulate predator-prey island") == "coding"
    assert normalize_domain_for_goal("games", "Build a Pygame platformer") == "games"


def test_simulation_controller_builds_clean_environments_and_perturbs() -> None:
    ctrl = SimulationController()
    ev_type, _summary, env_payload = ctrl.build_environment_event(
        {
            "biome": "island",
            "title": "Castaway Island",
            "width": 60,
            "depth": 30,
        },
        source_id="simulation",
        actor_name="Simulation Engine",
    )
    assert ev_type == "simulation_environment"
    assert env_payload["biome"] == "island"
    assert env_payload["orriven_mode"] == "anchor"
    assert env_payload["water_surround"] is True
    assert env_payload["dimensions_label"] == "60m × 30m"
    assert env_payload["scene_rx"] > env_payload["scene_rz"]

    perturbed = ctrl.apply_perturbation(
        {"summary": "Monsoon front lowers surface temperature", "zone": "north"},
        source_id="orriven",
        actor_name="Orriven (Overseer)",
    )
    assert len(perturbed) == 1
    assert perturbed[0][0] == "simulation_finding"
    assert perturbed[0][2]["kind"] == "overseer"


def test_normal_chat_session_remains_detached_from_simulation_mode(tmp_path: Path) -> None:
    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "chat_proj"
    proj_dir.mkdir()
    settings = OrrivenSettings(home_dir=home_dir)

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        del temperature, max_tokens
        sys_msg = str(messages[0].get("content", ""))
        user_msg = str(messages[-1].get("content", ""))
        if "You are Orriven, the executive assistant" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps({"intent": "delegate", "domain": "research", "reply": ""}),
                usage=TokenUsage(total_tokens=10, cost_usd=0.0001),
            )
        if "Orriven's planner" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": "research",
                        "nodes": [
                            {
                                "key": "report",
                                "title": "Write ecology notes",
                                "category": "research",
                                "description": "Write notes.md covering island ecology dynamics.",
                                "depends_on": [],
                                "expected_artifacts": ["notes.md"],
                                "acceptance_criteria": ["notes.md exists"],
                            }
                        ],
                    }
                ),
                usage=TokenUsage(total_tokens=20, cost_usd=0.0002),
            )
        if "organizing a team of specialist agents" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "groups": [
                            {
                                "name": "Research Cluster",
                                "category": "research",
                                "topology": "parallel_swarm",
                                "node_keys": ["report"],
                            }
                        ]
                    }
                ),
                usage=TokenUsage(total_tokens=10, cost_usd=0.0001),
            )
        if "Assess your fit before editing files" in user_msg:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.9,
                        "epistemic_confidence": 0.9,
                        "working_beliefs": ["Writing notes directly in chat workspace"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
                usage=TokenUsage(total_tokens=10, cost_usd=0.0001),
            )
        if "Orriven's objective quality evaluator" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps({"judge_score": 0.9, "notes": ["Clean"], "failure_tags": []}),
                usage=TokenUsage(total_tokens=10, cost_usd=0.0001),
            )
        if tools is None:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps({"steps": ["Write notes.md"], "epistemic_confidence": 0.9}),
                usage=TokenUsage(total_tokens=10, cost_usd=0.0001),
            )
        tool_cnt = sum(1 for m in messages if m.get("role") == "tool")
        if tool_cnt == 0:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "w1",
                        "name": "write_file",
                        "arguments": {"path": "notes.md", "content": "# Ecology Notes\n"},
                    }
                ],
                usage=TokenUsage(total_tokens=15, cost_usd=0.0001),
            )
        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": "sub1",
                    "name": "submit_work",
                    "arguments": {
                        "summary": "Wrote notes.md",
                        "verification_claims": ["notes.md exists"],
                    },
                }
            ],
            usage=TokenUsage(total_tokens=15, cost_usd=0.0001),
        )

    app = create_app(
        settings=settings,
        llm_router=LLMRouter(transport=transport),
        default_project_root=proj_dir,
    )
    with TestClient(app) as client:
        ses = client.post("/api/sessions", json={"title": "Chat Session"}).json()
        sid = ses["session_id"]
        msg_res = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "Simulate predator-prey island ecology dynamics and write notes"},
        )
        assert msg_res.status_code == 200
        body = msg_res.json()
        run_id = body["task_run_id"]
        assert body["domain"] != "simulation"

        for _ in range(80):
            detail = client.get(f"/api/runs/{run_id}").json()
            if detail["run"]["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.05)

        detail = client.get(f"/api/runs/{run_id}").json()
        assert detail["run"]["status"] == "completed"
        assert detail["run"]["domain"] != "simulation"
        assert not any(e["event_type"] == "simulation_environment" for e in detail["events"])
        assert (proj_dir / "notes.md").is_file()
        assert client.get("/api/simulations").json() == []


def test_simulation_chat_stream_emits_user_saved_steps_typing_deltas_and_done(
    tmp_path: Path,
) -> None:
    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "sim_stream_proj"
    proj_dir.mkdir()
    settings = OrrivenSettings(home_dir=home_dir)

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        del temperature, max_tokens, tools
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if not tool_msgs:
            return LLMResponse(
                model=model,
                tier="architect",
                content="",
                raw_tool_calls=[
                    {
                        "id": "sim_c1",
                        "name": "sim_design_world",
                        "arguments": {
                            "title": "Stream Harbor",
                            "biome": "island",
                            "ground_style": "ocean_island",
                            "view_mode": "3d",
                            "active_systems": ["physics_kinematics"],
                        },
                    }
                ],
                usage=TokenUsage(total_tokens=20, cost_usd=0.0001),
            )
        return LLMResponse(
            model=model,
            tier="specialist",
            content="Stream Harbor is initialized and ready to step.",
            usage=TokenUsage(total_tokens=25, cost_usd=0.0001),
        )

    app = create_app(
        settings=settings,
        llm_router=LLMRouter(transport=transport),
        default_project_root=proj_dir,
    )
    with TestClient(app) as client:
        sim = client.post("/api/simulations", json={"blank": True}).json()["simulation"]
        sid = sim["sim_id"]

        streamed_events: list[dict[str, Any]] = []
        with client.stream(
            "POST",
            f"/api/simulations/{sid}/message/stream",
            json={"content": "Build a coastal harbor simulation"},
        ) as resp:
            assert resp.status_code == 200
            for raw_line in resp.iter_lines():
                if raw_line.startswith("data: "):
                    streamed_events.append(json.loads(raw_line[6:]))

        types = [evt["type"] for evt in streamed_events]
        assert types[0] == "user_saved"
        assert streamed_events[0]["message"]["role"] == "user"
        assert streamed_events[0]["message"]["content"] == "Build a coastal harbor simulation"
        assert "run_started" in types
        assert "events" in types
        assert "typing_delta" in types
        assert types[-1] == "done"

        deltas = "".join(evt["delta"] for evt in streamed_events if evt["type"] == "typing_delta")
        assert deltas == "Stream Harbor is initialized and ready to step."

        acting_steps = [
            evt
            for evt in streamed_events
            if evt["type"] == "step" and evt.get("kind") == "acting"
        ]
        assert any(s.get("status") == "running" for s in acting_steps)
        assert any(s.get("status") == "done" for s in acting_steps)

        done_evt = streamed_events[-1]
        assert done_evt["message"]["content"] == "Stream Harbor is initialized and ready to step."
        assert len(done_evt["messages"]) == 2


def test_simulation_runner_recovers_from_length_truncation_and_intro_preamble(
    tmp_path: Path,
) -> None:
    """Truncated tool calls (finish_reason=length) or colon preambles trigger recovery turns."""
    home_dir = tmp_path / "home"
    proj_dir = tmp_path / "project"
    home_dir.mkdir(parents=True)
    proj_dir.mkdir(parents=True)
    settings = OrrivenSettings(home_dir=home_dir)

    call_log: list[dict[str, Any]] = []

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        del temperature, tools
        call_log.append({"max_tokens": max_tokens, "n_msgs": len(messages)})
        idx = len(call_log)
        if idx == 1:
            return LLMResponse(
                model=model,
                tier="architect",
                content="Let me start by designing the world architecture:",
                finish_reason="length",
                usage=TokenUsage(total_tokens=100),
            )
        if idx == 2:
            return LLMResponse(
                model=model,
                tier="architect",
                content="",
                raw_tool_calls=[
                    {
                        "id": "call_design",
                        "name": "sim_design_world",
                        "arguments": {
                            "title": "County of Wycham",
                            "biome": "custom",
                            "scale": "human_scale",
                            "view_mode": "3d",
                            "entities": [
                                {
                                    "id": "martin",
                                    "kind": "humanoid",
                                    "label": "Sir Martin",
                                    "x": 0,
                                    "z": 0,
                                }
                            ],
                        },
                    }
                ],
                finish_reason="tool_calls",
                usage=TokenUsage(total_tokens=150),
            )
        if idx == 3:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="Wycham world initialized.",
                finish_reason="stop",
                usage=TokenUsage(total_tokens=40),
            )
        if idx == 4:
            return LLMResponse(
                model=model,
                tier="architect",
                content="I'll start by setting up the village:",
                finish_reason="stop",
            )
        if idx == 5:
            return LLMResponse(
                model=model,
                tier="architect",
                content="",
                raw_tool_calls=[
                    {
                        "id": "call_d2",
                        "name": "sim_design_world",
                        "arguments": {"title": "Moore Estate"},
                    }
                ],
                finish_reason="tool_calls",
            )
        return LLMResponse(model=model, tier="specialist", content="Moore Estate built.")

    app = create_app(
        settings=settings,
        llm_router=LLMRouter(settings=settings.llm, transport=transport),
        default_project_root=proj_dir,
    )
    with TestClient(app) as client:
        sim = client.post("/api/simulations", json={"blank": True}).json()["simulation"]
        sid = sim["sim_id"]

        events1: list[dict[str, Any]] = []
        with client.stream(
            "POST",
            f"/api/simulations/{sid}/message/stream",
            json={"content": "Build County of Wycham medieval simulation"},
        ) as resp:
            assert resp.status_code == 200
            for raw_line in resp.iter_lines():
                if raw_line.startswith("data: "):
                    events1.append(json.loads(raw_line[6:]))

        assert len(call_log) == 3
        assert call_log[1]["max_tokens"] >= 16384
        assert events1[-1]["message"]["content"] == "Wycham world initialized."
        assert events1[-1]["simulation"]["title"] == "County of Wycham"
        assert any(e["type"] == "events" for e in events1)

        sim2 = client.post("/api/simulations", json={"blank": True}).json()["simulation"]
        sid2 = sim2["sim_id"]
        events2: list[dict[str, Any]] = []
        with client.stream(
            "POST",
            f"/api/simulations/{sid2}/message/stream",
            json={"content": "Create Moore Estate"},
        ) as resp2:
            assert resp2.status_code == 200
            for raw_line in resp2.iter_lines():
                if raw_line.startswith("data: "):
                    events2.append(json.loads(raw_line[6:]))

        assert len(call_log) == 6
        assert events2[-1]["message"]["content"] == "Moore Estate built."
        assert events2[-1]["simulation"]["title"] == "Moore Estate"
