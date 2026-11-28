"""Integration tests for standalone SimulationKernel math, AST rules, and /api/simulations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from orriven.core.config import OrrivenSettings
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app
from orriven.simulation import (
    SimulationController,
    SimulationKernel,
    compile_safe_rule_expr,
    eval_safe_rule,
    infer_simulation_profile,
    sample_terrain_y,
)


def _dummy_router() -> LLMRouter:
    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        del messages, temperature, max_tokens, tools
        return LLMResponse(
            model=model,
            tier="architect",
            content="{}",
            usage=TokenUsage(total_tokens=5, cost_usd=0.0),
        )

    return LLMRouter(transport=transport)


def test_ast_rule_compiler_and_terrain_heightfield() -> None:
    code = compile_safe_rule_expr("energy + 2.5 * dt + sin(x)")
    val = eval_safe_rule(code, {"energy": 10.0, "dt": 0.2, "x": 0.0})
    assert val is not None and abs(val - 10.5) < 1e-6

    with pytest.raises(ValueError):
        compile_safe_rule_expr("__import__('os').system('echo pwn')")
    with pytest.raises(ValueError):
        compile_safe_rule_expr("entity.__class__")

    center_h = sample_terrain_y(
        0.0, 0.0, ground_style="ocean_island", scene_rx=7.0, scene_rz=7.0, terrain_seed=19
    )
    rim_h = sample_terrain_y(
        6.5, 6.5, ground_style="ocean_island", scene_rx=7.0, scene_rz=7.0, terrain_seed=19
    )
    assert center_h > rim_h
    assert sample_terrain_y(1.2, 2.3, ground_style="grid_floor") == 0.0


def test_kernels_step_orbital_chemistry_biological_and_historical() -> None:
    # 1. N-body orbital step conserves finite bounds & returns total_energy
    kernel_nb = SimulationKernel()
    entities_nb = {
        "star_primary": {
            "id": "star_primary",
            "kind": "star",
            "label": "Sun",
            "x": 0.0,
            "y": 0.0,
            "z": 0.0,
            "vx": 0.0,
            "vy": 0.0,
            "vz": 0.0,
            "mass": 12.0,
            "color": "#f59e0b",
        },
        "planet_1": {
            "id": "planet_1",
            "kind": "planet",
            "label": "Earth",
            "x": 3.0,
            "y": 0.0,
            "z": 0.0,
            "vx": 0.0,
            "vy": 0.0,
            "vz": 2.0,
            "mass": 0.2,
            "color": "#38bdf8",
        },
    }
    res_nb = kernel_nb.step(
        entities=entities_nb,
        structures=[],
        mode="physics",
        scale="planetary",
        ground_style="space_void",
        volumetric=True,
        scene_rx=8.0,
        scene_rz=8.0,
        scene_ry=8.0,
        terrain_seed=1,
        terrain_roughness=0.2,
        params={"gravity_g": 1.0, "dt": 0.04, "damping": 0.0},
        substeps=5,
    )
    assert len(res_nb["entities"]) == 2
    assert "total_energy" in res_nb["metrics"]

    # 2. Molecular chemistry chamber tracks temperature_k & product yield
    ctrl_chem = SimulationController()
    ctrl_chem.build_environment_event(
        {
            "title": "Gas Reactor",
            "biome": "research_lab",
            "scale": "molecular",
            "ground_style": "reaction_vessel",
            "simulation_mode": "chemistry",
            "seed_entities": True,
        }
    )
    step_ev = ctrl_chem.advance_kernel(substeps=4)[0][2]
    assert step_ev["metrics"]["temperature_k"] > 0
    assert "product_yield_pct" in step_ev["metrics"]
    assert len(step_ev["entities"]) >= 4

    # 3. Ecological / Biological field + trophic balance
    prof_eco = infer_simulation_profile("Simulate predator prey ecosystem dynamics in a meadow")
    assert prof_eco["simulation_mode"] == "ecological"
    ctrl_eco = SimulationController()
    ctrl_eco.build_environment_event(
        {
            "title": "Meadow Ecology",
            "biome": prof_eco["biome"],
            "scale": prof_eco["scale"],
            "simulation_mode": prof_eco["simulation_mode"],
            "seed_entities": True,
        }
    )
    eco_payload = ctrl_eco.advance_kernel(substeps=6)[0][2]
    assert "prey_count" in eco_payload["metrics"]
    assert "mean_fertility" in eco_payload["metrics"]
    assert isinstance(eco_payload["field_grid"], list)
    assert len(eco_payload["field_grid"]) == 16

    # 4. Historical SimPy logistics + NetworkX social trust metrics
    ctrl_hist = SimulationController()
    ctrl_hist.build_environment_event(
        {
            "title": "Empire Supply Network",
            "biome": "custom",
            "scale": "human_scale",
            "simulation_mode": "historical",
            "seed_entities": True,
        }
    )
    hist_payload = ctrl_hist.advance_kernel(substeps=5)[0][2]
    assert "mean_trust" in hist_payload["metrics"]
    assert hist_payload["metrics"]["logistics_throughput"] >= 1


def test_standalone_simulation_crud_controls_persistence_and_chat_detachment(
    tmp_path: Path,
) -> None:
    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "proj_sim_v2"
    proj_dir.mkdir()
    settings = OrrivenSettings(home_dir=home_dir)

    app = create_app(
        settings=settings,
        llm_router=_dummy_router(),
        default_project_root=proj_dir,
    )
    with TestClient(app) as client:
        # Presets catalog available upfront
        presets_res = client.get("/api/simulations/presets")
        assert presets_res.status_code == 200
        presets = presets_res.json()["presets"]
        assert len(presets) >= 5

        # Create standalone simulation
        create_res = client.post(
            "/api/simulations",
            json={
                "title": "Orbital Three-Body Chamber",
                "prompt": "Simulate planetary orbital mechanics with gravitational slingshot",
            },
        )
        assert create_res.status_code == 200
        created = create_res.json()
        sim_id = created["simulation"]["sim_id"]
        assert created["simulation"]["simulation_mode"] == "physics"
        assert created["simulation"]["scale"] == "planetary"
        assert len(created["events"]) >= 2

        # Old coupled run route is gone (completely detached; SPA catch-all returns 404/405)
        assert (
            client.post("/api/runs/run_fake/simulate/control", json={"action": "step"}).status_code
            in (404, 405)
        )

        # Live step
        step_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "step", "ticks": 4},
        )
        assert step_res.status_code == 200
        assert any(e["event_type"] == "simulation_step" for e in step_res.json()["events"])

        # Parameter tweak + valid AST custom rule
        param_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={
                "action": "update_params",
                "parameters": {"gravity_g": 1.65},
                "custom_rule": {"target": "vy", "expr": "-y * 0.2"},
                "step_after": True,
            },
        )
        assert param_res.status_code == 200
        param_evs = param_res.json()["events"]
        assert any(e["event_type"] == "simulation_environment" for e in param_evs)

        # Spawn body
        spawn_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "spawn", "x": 1.5, "z": -1.2, "kind": "planet", "label": "Comet X"},
        )
        assert spawn_res.status_code == 200

        # Velocity impulse on seeded orbital planet_1
        imp_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "impulse", "entity_id": "planet_1", "dvx": 0.9, "dvz": 0.7},
        )
        assert imp_res.status_code == 200

        # Field brush pulse
        brush_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "brush_field", "x": 0.0, "z": 0.0, "delta": 0.6},
        )
        assert brush_res.status_code == 200
        assert any("field_grid" in e["payload"] for e in brush_res.json()["events"])

        # Fork branch back to Tick 1
        fork_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "fork", "at_tick": 1},
        )
        assert fork_res.status_code == 200
        assert any(
            e["event_type"] == "simulation_finding" and "forked" in e["summary"].lower()
            for e in fork_res.json()["events"]
        )

        # Inject world perturbation
        perturb_res = client.post(
            f"/api/simulations/{sim_id}/perturb",
            json={"summary": "Solar flare electromagnetic burst", "zone": "orbit"},
        )
        assert perturb_res.status_code == 200
        assert any(e["event_type"] == "simulation_finding" for e in perturb_res.json()["events"])

        # Unsafe custom rule returns 400
        bad_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={
                "action": "update_params",
                "custom_rule": {"target": "vy", "expr": "__import__('sys').exit(1)"},
            },
        )
        assert bad_res.status_code == 400

        # Rename simulation
        patch_res = client.patch(
            f"/api/simulations/{sim_id}",
            json={"title": "Renamed Orbital Chamber"},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["simulation"]["title"] == "Renamed Orbital Chamber"

        # Reset simulation cleanly
        reset_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "reset"},
        )
        assert reset_res.status_code == 200

    # Re-open app from disk to prove SQLite persistence + controller rehydration
    app_reloaded = create_app(
        settings=settings,
        llm_router=_dummy_router(),
        default_project_root=proj_dir,
    )
    with TestClient(app_reloaded) as client2:
        listed = client2.get("/api/simulations").json()
        assert len(listed) == 1
        assert listed[0]["title"] == "Renamed Orbital Chamber"

        after_restart_step = client2.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "step", "ticks": 3},
        )
        assert after_restart_step.status_code == 200

        del_res = client2.delete(f"/api/simulations/{sim_id}")
        assert del_res.status_code == 200
        assert client2.get("/api/simulations").json() == []


def test_composable_multisystem_kernel_step() -> None:
    """Multiple physical, biological, chemical, social & economic solvers compose in one step."""
    kernel = SimulationKernel()
    entities = {
        "star_primary": {
            "id": "star_primary",
            "kind": "star",
            "label": "Sun",
            "x": 0.0,
            "y": 0.0,
            "z": 0.0,
            "vx": 0.0,
            "vy": 0.0,
            "vz": 0.0,
            "mass": 10.0,
            "color": "#f59e0b",
        },
        "reactant_1": {
            "id": "reactant_1",
            "kind": "reactant_a",
            "label": "Reagent A",
            "x": 1.2,
            "y": 0.2,
            "z": 0.5,
            "vx": 0.2,
            "vy": 0.0,
            "vz": 0.1,
            "mass": 0.4,
            "energy": 0.7,
            "color": "#38bdf8",
        },
        "carrier_1": {
            "id": "carrier_1",
            "kind": "citizen",
            "label": "Patient Zero",
            "x": 0.4,
            "y": 0.0,
            "z": 0.3,
            "vx": 0.1,
            "vy": 0.0,
            "vz": -0.1,
            "infected": True,
            "trust": 0.75,
            "color": "#ef4444",
        },
        "prey_1": {
            "id": "prey_1",
            "kind": "prey",
            "label": "Herd",
            "x": -1.5,
            "y": 0.0,
            "z": -0.6,
            "vx": 0.2,
            "vy": 0.0,
            "vz": 0.15,
            "energy": 0.85,
            "color": "#34d399",
        },
        "convoy_1": {
            "id": "convoy_1",
            "kind": "convoy",
            "label": "Supply Convoy",
            "x": 2.0,
            "y": 0.0,
            "z": -1.0,
            "vx": -0.1,
            "vy": 0.0,
            "vz": 0.2,
            "trust": 0.65,
            "color": "#eab308",
        },
    }
    res = kernel.step(
        entities=entities,
        structures=[],
        mode="custom",
        active_systems=[
            "gravity_orbital",
            "kinetics_thermodynamics",
            "contagion",
            "ecology_trophic",
            "social_trust",
            "logistics_economy",
            "scalar_field",
        ],
        scale="human_scale",
        ground_style="terrain",
        volumetric=False,
        scene_rx=7.0,
        scene_rz=7.0,
        scene_ry=4.0,
        terrain_seed=7,
        terrain_roughness=0.25,
        params={
            "gravity_g": 0.8,
            "temperature_k": 325.0,
            "infection_r0": 0.65,
            "dt": 0.04,
        },
        substeps=4,
    )
    metrics = res["metrics"]
    assert "total_energy" in metrics
    assert "temperature_k" in metrics
    assert "infected_count" in metrics
    assert "prey_count" in metrics
    assert "mean_trust" in metrics
    assert metrics["logistics_throughput"] >= 1


def test_conversational_simulation_runner_blank_world_tools_and_cancel(tmp_path: Path) -> None:
    """Conversational SimulationRunner composes systems via tools and persists messages & runs."""
    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "proj_sim_chat"
    proj_dir.mkdir()
    settings = OrrivenSettings(home_dir=home_dir)

    def _scripted_sim_router() -> LLMRouter:
        async def transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            del temperature, max_tokens
            assert tools is not None
            tool_names = {str(t.get("function", {}).get("name")) for t in tools}
            assert {"sim_design_world", "sim_tune_systems", "sim_step", "sim_report"} <= tool_names
            has_tool_outputs = any(m.get("role") == "tool" for m in messages)
            if not has_tool_outputs:
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content="",
                    usage=TokenUsage(total_tokens=15, cost_usd=0.0),
                    raw_tool_calls=[
                        {
                            "id": "tc_design",
                            "name": "sim_design_world",
                            "arguments": {
                                "title": "Volcanic Winter Port",
                                "biome": "island",
                                "scale": "human_scale",
                                "ground_style": "ocean_island",
                                "active_systems": [
                                    "kinetics_thermodynamics",
                                    "ecology_trophic",
                                    "contagion",
                                    "social_trust",
                                    "logistics_economy",
                                    "scalar_field",
                                ],
                                "seed_entities": True,
                            },
                        },
                        {
                            "id": "tc_step",
                            "name": "sim_step",
                            "arguments": {
                                "ticks": 3,
                                "summary": "Volcanic chill spreads contagion along caravans",
                            },
                        },
                        {
                            "id": "tc_rep",
                            "name": "sim_report",
                            "arguments": {
                                "kind": "finding",
                                "summary": "Grain supply strain lowers civic trust",
                            },
                        },
                    ],
                )
            return LLMResponse(
                model=model,
                tier="specialist",
                content=(
                    "Built **Volcanic Winter Port** and stepped all 6 systems through Tick 3."
                ),
                usage=TokenUsage(total_tokens=18, cost_usd=0.0),
            )

        return LLMRouter(transport=transport)

    app = create_app(
        settings=settings,
        llm_router=_scripted_sim_router(),
        default_project_root=proj_dir,
    )
    with TestClient(app) as client:
        blank_res = client.post("/api/simulations", json={})
        assert blank_res.status_code == 200
        blank_body = blank_res.json()
        sim_id = blank_body["simulation"]["sim_id"]
        assert blank_body["simulation"]["current_tick"] == 0
        assert blank_body["simulation"]["environment"] == {}
        assert blank_body["messages"] == []
        assert blank_body["runs"] == []

        msg_res = client.post(
            f"/api/simulations/{sim_id}/message",
            json={"content": "Simulate a coastal port under volcanic winter with contagion"},
        )
        assert msg_res.status_code == 200
        body = msg_res.json()
        assert body["type"] == "done"
        assert body["simulation"]["title"] == "Volcanic Winter Port"
        assert body["simulation"]["current_tick"] >= 3
        assert body["run"]["status"] == "completed"
        assert len(body["run"]["steps"]) == 3
        assert "contagion" in body["run"]["active_systems"]
        assert len(body["messages"]) == 2
        assert body["messages"][0]["role"] == "user"
        assert body["messages"][1]["role"] == "assistant"

        cancel_res = client.post(f"/api/simulations/{sim_id}/cancel")
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "idle"

    # Re-open app from disk to verify sim_messages and sim_runs persistence
    app_reloaded = create_app(
        settings=settings,
        llm_router=_scripted_sim_router(),
        default_project_root=proj_dir,
    )
    with TestClient(app_reloaded) as client2:
        detail = client2.get(f"/api/simulations/{sim_id}")
        assert detail.status_code == 200
        d = detail.json()
        assert d["simulation"]["title"] == "Volcanic Winter Port"
        assert len(d["messages"]) == 2
        assert len(d["runs"]) == 1
        assert len(d["events"]) >= 2


def test_local_workspace_assets_custom_code_2d_hud_export_and_import(tmp_path: Path) -> None:
    """Simulations persist local code/assets, draw 2D, build custom HUDs, export & re-import."""
    import base64

    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "proj_sim_bundle"
    proj_dir.mkdir()
    settings = OrrivenSettings(home_dir=home_dir)

    png_1x1_b64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    custom_model_py = '''"""Custom coded simulation module."""
import json, sys

def on_step(state):
    tick = int(state.get("tick") or 1)
    return {
        "metrics": {"script_tick": tick, "custom_flux": round(tick * 1.5, 2)},
        "draw_2d": [{"type": "circle", "x": 0.5, "y": -0.5, "r": 1.2, "color": "#38bdf8"}],
        "summary": f"Scripted hook stepped tick {tick}",
    }

def on_action(action_id, value, state):
    return {
        "parameters": {"pulse_power": float(value or 2.0)},
        "metrics": {"boosted": True},
        "summary": f"Action {action_id} fired cleanly",
    }

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "step"
    p = json.loads(sys.stdin.read() or "{}")
    if mode == "action":
        out = on_action(str(p.get("action_id") or ""), p.get("value"), dict(p.get("state") or {}))
    else:
        out = on_step(p)
    sys.stdout.write(json.dumps(out))
'''

    def _scripted_builder_router() -> LLMRouter:
        async def transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            del temperature, max_tokens
            assert tools is not None
            names = {str(t.get("function", {}).get("name")) for t in tools}
            assert {"sim_draw_2d", "sim_build_hud", "sim_write_file"} <= names
            has_tools = any(m.get("role") == "tool" for m in messages)
            if not has_tools:
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content="",
                    usage=TokenUsage(total_tokens=15, cost_usd=0.0),
                    raw_tool_calls=[
                        {
                            "id": "tc_w1",
                            "name": "sim_design_world",
                            "arguments": {
                                "title": "2D Hybrid Ship Sandbox",
                                "biome": "custom",
                                "view_mode": "hybrid",
                                "entities": [
                                    {
                                        "id": "ship_1",
                                        "kind": "vessel",
                                        "label": "Scout",
                                        "x": 0.0,
                                        "z": 0.0,
                                        "model_url": "/api/simulations/placeholder/assets/craft.glb",
                                        "color": "#38bdf8",
                                    }
                                ],
                            },
                        },
                        {
                            "id": "tc_code",
                            "name": "sim_write_file",
                            "arguments": {"path": "sim_model.py", "content": custom_model_py},
                        },
                        {
                            "id": "tc_2d",
                            "name": "sim_draw_2d",
                            "arguments": {
                                "view_mode": "hybrid",
                                "draw_2d": [
                                    {
                                        "type": "arrow",
                                        "x": 0,
                                        "y": 0,
                                        "x2": 2.0,
                                        "y2": 1.0,
                                        "stroke": "#2ec4b6",
                                    }
                                ],
                            },
                        },
                        {
                            "id": "tc_hud",
                            "name": "sim_build_hud",
                            "arguments": {
                                "theme": {"preset": "cyber", "accent_color": "#38bdf8"},
                                "panels": [
                                    {
                                        "id": "thruster_menu",
                                        "title": "Thruster Deck",
                                        "anchor": "top-right",
                                        "controls": [
                                            {
                                                "id": "ignite",
                                                "type": "button",
                                                "label": "Ignite Booster",
                                                "variant": "primary",
                                                "action": {
                                                    "kind": "run_hook",
                                                    "action_id": "ignite",
                                                    "value": 3.5,
                                                },
                                            }
                                        ],
                                    }
                                ],
                            },
                        },
                        {"id": "tc_step", "name": "sim_step", "arguments": {"ticks": 2}},
                    ],
                )
            return LLMResponse(
                model=model,
                tier="specialist",
                content="Built hybrid 2D+3D workspace with custom `sim_model.py` and Cyber HUD.",
                usage=TokenUsage(total_tokens=15, cost_usd=0.0),
            )

        return LLMRouter(transport=transport)

    app = create_app(
        settings=settings,
        llm_router=_scripted_builder_router(),
        default_project_root=proj_dir,
    )
    with TestClient(app) as client:
        sim_res = client.post("/api/simulations", json={}).json()
        sim_id = sim_res["simulation"]["sim_id"]
        ws_dir = Path(sim_res["simulation"]["workspace_path"])
        assert ws_dir.is_dir()
        assert (ws_dir / "sim_model.py").is_file()

        # Upload PNG sprite via message attachments & 3D .glb directly via /assets
        glb_upload = client.post(
            f"/api/simulations/{sim_id}/assets",
            json={
                "attachments": [
                    {
                        "name": "craft.glb",
                        "mime_type": "model/gltf-binary",
                        "data_base64": base64.b64encode(b"glTF\x02\x00\x00\x00").decode("ascii"),
                    }
                ]
            },
        )
        assert glb_upload.status_code == 200
        assert glb_upload.json()["uploaded"][0]["kind"] == "model_3d"
        assert client.get(f"/api/simulations/{sim_id}/assets/craft.glb").status_code == 200

        # Traversal protection (percent-encoded so HTTP client forwards raw '..' segments)
        assert client.get(f"/api/simulations/{sim_id}/files/%2e%2e/%2e%2e/etc/passwd").status_code == 400
        assert (
            client.put(
                f"/api/simulations/{sim_id}/files/%2e%2e/escape.py",
                json={"content": "x = 1"},
            ).status_code
            == 400
        )

        # Conversational turn with PNG attachment creates code, 2D draw, HUD, and runs script
        msg_res = client.post(
            f"/api/simulations/{sim_id}/message",
            json={
                "content": "Create 2D+3D hybrid craft sim with cyber thruster menu",
                "attachments": [
                    {
                        "name": "emblem.png",
                        "mime_type": "image/png",
                        "data_url": f"data:image/png;base64,{png_1x1_b64}",
                    }
                ],
            },
        )
        assert msg_res.status_code == 200
        body = msg_res.json()
        assert body["simulation"]["environment"]["view_mode"] == "hybrid"
        assert len(body["simulation"]["environment"]["draw_2d"]) >= 1
        assert body["simulation"]["environment"]["custom_hud"]["theme"]["preset"] == "cyber"
        assert any(a["name"] == "emblem.png" for a in body["assets"])
        assert len(body["messages"][0]["assets"]) == 1
        step_evs = [e for e in body["events"] if e["event_type"] == "simulation_step"]
        assert step_evs[-1]["payload"]["metrics"]["custom_flux"] > 0

        # Execute custom HUD hook action against local sim_model.py
        hook_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "custom_action", "action_id": "ignite", "value": 4.2},
        )
        assert hook_res.status_code == 200
        assert hook_res.json()["simulation"]["environment"]["parameters"]["pulse_power"] == 4.2

        # Export portable .zip archive and .json bundle
        zip_resp = client.get(f"/api/simulations/{sim_id}/export?format=zip")
        assert zip_resp.status_code == 200
        assert zip_resp.content[:2] == b"PK"
        json_resp = client.get(f"/api/simulations/{sim_id}/export?format=json")
        assert json_resp.status_code == 200
        assert json_resp.json()["orrsim_version"] == 1

        # Delete removes SQLite record AND local folder
        del_resp = client.delete(f"/api/simulations/{sim_id}")
        assert del_resp.status_code == 200
        assert not ws_dir.exists()

        # Re-import .zip archive and verify full workspace + assets + HUD + timeline restored
        imp_resp = client.post(
            "/api/simulations/import",
            files={"file": ("shared_sim.orrsim.zip", zip_resp.content, "application/zip")},
        )
        assert imp_resp.status_code == 200
        restored = imp_resp.json()
        new_id = restored["simulation"]["sim_id"]
        assert new_id != sim_id
        assert restored["simulation"]["title"] == "2D Hybrid Ship Sandbox"
        assert restored["simulation"]["environment"]["view_mode"] == "hybrid"
        assert any(a["name"] == "emblem.png" for a in restored["assets"])
        assert any(f["path"] == "sim_model.py" for f in restored["files"])
        assert client.get(f"/api/simulations/{new_id}/assets/craft.glb").status_code == 200
