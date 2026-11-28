"""Unit & integration tests for dynamic entity schemas, scoped rules, hierarchy, and spatial scopes."""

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
    apply_schema_to_entity,
    coerce_and_clamp_value,
    compile_safe_rule_expr,
    eval_safe_rule_value,
    normalize_entity_schemas,
    normalize_observation_lens,
    normalize_spatial_scopes,
    parse_and_compile_rule,
    sanitize_attr_name,
    sanitize_entity_state,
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


def test_dynamic_schemas_and_conditional_rules() -> None:
    assert sanitize_attr_name("nerve-level") == "nerve_level"
    with pytest.raises(ValueError):
        sanitize_attr_name("__bad")

    schemas = normalize_entity_schemas(
        {
            "Survivor": {
                "color": "#34d399",
                "parent_kinds": ["faction"],
                "attributes": [
                    {"name": "health", "type": "number", "min": 0, "max": 100, "default": 90},
                    {"name": "nerve", "type": "number", "min": 0, "max": 10, "default": 5},
                    {"name": "status", "type": "enum", "options": ["calm", "panicked"], "default": "calm"},
                ],
            }
        }
    )
    assert "survivor" in schemas

    ent: dict[str, Any] = {"id": "s1", "kind": "Survivor", "state": {"health": 140}}
    apply_schema_to_entity(ent, schemas)
    assert ent["color"] == "#34d399"
    assert ent["state"]["health"] == 100.0
    assert ent["state"]["nerve"] == 5.0
    assert ent["state"]["status"] == "calm"

    assert coerce_and_clamp_value({"type": "boolean"}, "true") is True
    assert sanitize_entity_state({"_hidden": 1, "morale": 0.45678, "rank": "scout"}) == {
        "morale": 0.4568,
        "rank": "scout",
    }

    r_cond = parse_and_compile_rule(
        target_attr=None,
        expr="if nerve < 3 then status = 'panicked' else status = 'calm'",
        applies_to="Survivor",
    )
    assert r_cond["target"] == "status"
    assert r_cond["scoped_keys"] == {"survivor"}
    assert eval_safe_rule_value(r_cond["compiled"], {"nerve": 2}) == "panicked"
    assert eval_safe_rule_value(r_cond["compiled"], {"nerve": 7}) == "calm"

    r_compound = parse_and_compile_rule(
        target_attr=None,
        expr="if molecular.oxygen < 0.1 then health -= 10",
    )
    assert r_compound["target"] == "health"
    assert r_compound["when"] == "molecular.oxygen < 0.1"
    assert eval_safe_rule_value(r_compound["compiled_when"], {"scope__molecular__oxygen": 0.05}) is True
    assert eval_safe_rule_value(r_compound["compiled"], {"health": 50}) == 40.0

    # Dotted object attribute exploit must remain rejected
    with pytest.raises(ValueError):
        compile_safe_rule_expr("entity.__class__")
    with pytest.raises(ValueError):
        parse_and_compile_rule(target_attr=None, expr="x = entity.__class__")


def test_hierarchy_cross_scope_and_env_mutation_rules() -> None:
    scopes = normalize_spatial_scopes(
        {
            "molecular": {
                "label": "Primordial Soup",
                "scale_unit": "nm",
                "time_unit": "us",
                "active_systems": ["kinetics_thermodynamics", "custom_rules"],
                "entity_kinds": ["molecule"],
                "environment": {"temperature": 98.0, "oxygen": 0.05, "medium": "liquid"},
                "environment_schema": {
                    "temperature": {"type": "number", "min": 0, "max": 500},
                    "medium": {"type": "enum", "options": ["ice", "liquid", "steam"]},
                },
                "view": {"mode": "3d", "ground_style": "reaction_vessel", "ambient_color": "#0d1b2a"},
            },
            "kingdoms": {
                "label": "Kingdom Layer",
                "parent_scope": "molecular",
                "scale_unit": "km",
                "active_systems": ["custom_rules"],
                "entity_kinds": ["kingdom", "citizen"],
                "environment": {"stability": 0.8},
                "view": {"mode": "2d", "ground_style": "terrain", "background": "#101820"},
            },
        }
    )
    assert "molecular" in scopes and "kingdoms" in scopes

    ctrl = SimulationController()
    ctrl.build_environment_event(
        {
            "title": "Alternate Earth Multi-Scope",
            "biome": "custom",
            "spatial_scopes": scopes,
            "active_scope": "molecular",
            "entity_schemas": {
                "molecule": {
                    "kind": "molecule",
                    "attributes": [{"name": "energy", "type": "number", "min": 0, "max": 200, "default": 120}],
                },
                "kingdom": {
                    "kind": "kingdom",
                    "attributes": [{"name": "tax_rate", "type": "number", "min": 0, "max": 1, "default": 0.25}],
                },
                "citizen": {
                    "kind": "citizen",
                    "parent_kinds": ["kingdom"],
                    "attributes": [
                        {"name": "health", "type": "number", "min": 0, "max": 100, "default": 100},
                        {"name": "loyalty", "type": "number", "min": 0, "max": 100, "default": 60},
                        {"name": "mood", "type": "text", "default": "loyal"},
                    ],
                },
            },
            "entities": [
                {"id": "mol_1", "kind": "molecule", "scope_id": "molecular", "x": 0, "z": 0, "state": {"energy": 115}},
                {"id": "k_north", "kind": "kingdom", "scope_id": "kingdoms", "x": 1, "z": 1, "state": {"tax_rate": 0.6}},
                {"id": "cit_1", "kind": "citizen", "parent_id": "k_north", "scope_id": "kingdoms", "x": 1.2, "z": 0.8},
            ],
            "custom_rules": [
                # Environment mutation: mean_energy > 100 boils molecular soup & shifts ambient color
                {"expr": "if mean_energy > 100 then env.medium = 'steam'"},
                {"expr": "if molecular.temperature > 95 then env.ambient_color = '#441100'"},
                # Cross-scope: low molecular.oxygen damages citizen health
                {"expr": "if molecular.oxygen < 0.1 then health -= 15", "applies_to": "citizen"},
                # Parent hierarchy: high parent tax_rate causes citizen mood change
                {"expr": "if parent.tax_rate > 0.5 then mood = 'revolt'", "applies_to": "citizen"},
            ],
        }
    )

    step_ev = ctrl.advance_kernel(substeps=1)[0][2]
    assert ctrl.spatial_scopes["molecular"]["environment"]["medium"] == "steam"
    assert step_ev["scope_environments"]["molecular"]["medium"] == "steam"
    assert ctrl.environment is not None
    assert ctrl.environment["ambient_color"] == "#441100"

    cit = ctrl.entity_states["cit_1"]
    assert cit["state"]["health"] == 85.0
    assert cit["state"]["mood"] == "revolt"

    # Dynamically switch scope to kingdoms
    switch_evs = ctrl.apply_control("set_scope", {"scope_id": "kingdoms"})
    assert ctrl.active_scope == "kingdoms"
    assert ctrl.view_mode == "2d"
    assert switch_evs[0][2]["background"] == "#101820"
    assert switch_evs[0][2]["active_scope"] == "kingdoms"


def test_http_control_and_persistence_for_schemas_scopes_and_lens(tmp_path: Path) -> None:
    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "proj_scopes"
    proj_dir.mkdir()
    settings = OrrivenSettings(home_dir=home_dir)

    app = create_app(
        settings=settings,
        llm_router=_dummy_router(),
        default_project_root=proj_dir,
    )
    with TestClient(app) as client:
        res = client.post(
            "/api/simulations",
            json={
                "title": "Dynamic Scope & Schema Lab",
                "biome": "custom",
                "active_systems": ["custom_rules"],
                "entity_schemas": {
                    "cell": {
                        "kind": "cell",
                        "attributes": [{"name": "atp", "type": "number", "min": 0, "max": 100, "default": 50}],
                    }
                },
            },
        )
        assert res.status_code == 200
        sim_id = res.json()["simulation"]["sim_id"]

        # Add scopes dynamically via /control update_scopes
        up_sc = client.post(
            f"/api/simulations/{sim_id}/control",
            json={
                "action": "update_scopes",
                "active_scope": "cellular",
                "spatial_scopes": {
                    "cellular": {
                        "label": "Cytosol",
                        "entity_kinds": ["cell"],
                        "environment": {"oxygen": 0.4, "medium": "gel"},
                        "view": {"mode": "hybrid", "background": "#0a192f"},
                    },
                    "tissue": {
                        "label": "Tissue Sheet",
                        "parent_scope": "cellular",
                        "entity_kinds": ["organ"],
                        "environment": {"oxygen": 0.8},
                        "view": {"mode": "3d", "ground_style": "terrain"},
                    },
                },
            },
        )
        assert up_sc.status_code == 200
        assert up_sc.json()["simulation"]["environment"]["active_scope"] == "cellular"

        # Update observation lens + custom rule via REST control
        lens_def = normalize_observation_lens(
            {"name": "Metabolic View", "domains": ["biology"], "visible_kinds": ["cell"]}
        )
        lens_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "set_lens", "observation_lens": lens_def},
        )
        assert lens_res.status_code == 200

        rule_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={
                "action": "update_params",
                "custom_rule": {
                    "expr": "if cellular.oxygen > 0.2 then atp += 5",
                    "applies_to": "cell",
                },
                "step_after": True,
            },
        )
        assert rule_res.status_code == 200

        # Switch active scope to tissue
        sw_res = client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "set_scope", "scope_id": "tissue"},
        )
        assert sw_res.status_code == 200
        assert sw_res.json()["simulation"]["environment"]["active_scope"] == "tissue"
        assert sw_res.json()["simulation"]["environment"]["view_mode"] == "3d"

    # Verify DB persistence + rehydration across app restart
    app2 = create_app(
        settings=settings,
        llm_router=_dummy_router(),
        default_project_root=proj_dir,
    )
    with TestClient(app2) as client2:
        detail = client2.get(f"/api/simulations/{sim_id}").json()
        env = detail["simulation"]["environment"]
        assert env["active_scope"] == "tissue"
        assert "cellular" in env["spatial_scopes"]
        assert "cell" in env["entity_schemas"]
        assert env["observation_lens"]["name"] == "Metabolic View"
        step_res = client2.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "step", "ticks": 2},
        )
        assert step_res.status_code == 200


def test_local_svg_gltf_mutation_and_unconfigured_image_gen(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Author sanitized SVGs, compile glTF blueprints, evolve assets, and degrade cleanly."""
    import asyncio
    import json

    from orriven.simulation.assets import (
        clone_and_mutate_asset,
        generate_external_image_asset,
        normalize_asset_spec,
        save_gltf_asset,
        save_svg_asset,
    )

    sim_dir = tmp_path / "sim_asset_ws"
    svg_rec = save_svg_asset(
        sim_dir,
        "sim_asset_1",
        filename="crest.svg",
        svg_content=(
            '<svg width="32" height="32">'
            "<script>alert('xss')</script>"
            '<circle cx="16" cy="16" r="10" onclick="evil()" fill="#2ec4b6"/>'
            "</svg>"
        ),
    )
    assert svg_rec.kind == "image"
    assert svg_rec.mime_type == "image/svg+xml"
    svg_text = (sim_dir / svg_rec.path).read_text(encoding="utf-8")
    assert "<script" not in svg_text.lower()
    assert "onclick" not in svg_text.lower()
    assert "<circle" in svg_text

    gltf_rec = save_gltf_asset(
        sim_dir,
        "sim_asset_1",
        filename="creature.gltf",
        mesh_parts=[
            {"id": "body", "shape": "capsule", "args": [0.15, 0.3], "color": "#2ec4b6"},
            {"id": "crest", "shape": "cone", "args": [0.1, 0.25], "pos": [0, 0.3, 0]},
        ],
    )
    assert gltf_rec.kind == "model_3d"
    gltf_doc = json.loads((sim_dir / gltf_rec.path).read_text(encoding="utf-8"))
    assert gltf_doc["asset"]["version"] == "2.0"
    assert len(gltf_doc["meshes"]) >= 1
    assert gltf_doc["buffers"][0]["uri"].startswith("data:application/octet-stream;base64,")

    base_spec = normalize_asset_spec(
        {
            "asset_id": "creature_v1",
            "label": "Proto Creature",
            "color": "#2ec4b6",
            "scale": 1.0,
            "mesh_parts": [{"id": "core", "shape": "sphere", "args": [0.2], "color": "#2ec4b6"}],
            "vector_2d": [{"shape": "circle", "r": 0.4, "fill": "#2ec4b6"}],
        }
    )
    evolved = clone_and_mutate_asset(
        base_spec,
        {
            "scale_mult": 1.5,
            "tint_all": "#f97316",
            "add_parts": [{"id": "horn", "shape": "cone", "args": [0.08, 0.2], "pos": [0, 0.3, 0]}],
            "add_vector_2d": [{"shape": "star", "r": 0.25, "fill": "#f97316"}],
        },
        new_asset_id="creature_v2",
    )
    assert evolved["asset_id"] == "creature_v2"
    assert evolved["parent_asset_id"] == "creature_v1"
    assert evolved["scale"] == 1.5
    assert len(evolved["mesh_parts"]) == 2
    assert evolved["mesh_parts"][0]["color"] == "#f97316"
    assert len(evolved["vector_2d"]) == 2

    monkeypatch.delenv("ORRIVEN_IMAGE_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    gen_res = asyncio.run(
        generate_external_image_asset(sim_dir, "sim_asset_1", prompt="Bioluminescent beetle")
    )
    assert gen_res["ok"] is False
    assert gen_res["configured"] is False
    assert "No external image generation model configured" in gen_res["error"]


def test_rules_mutate_asset_id_rotation_and_script_evolves_world(tmp_path: Path) -> None:
    """Rules mutate asset_id/rotation_y and sim_model.py shifts terrain, borders, and assets."""
    from orriven.simulation import SimulationController

    ws_dir = tmp_path / "sim_world_dyn"
    ws_dir.mkdir()
    (ws_dir / "sim_model.py").write_text(
        '''import json, sys

def on_step(state):
    tick = int(state.get("tick") or 1)
    if tick < 2:
        return {"metrics": {"script_tick": tick}}
    return {
        "asset_catalog": {
            "kingdom_banner_v2": {
                "asset_id": "kingdom_banner_v2",
                "color": "#ef4444",
                "scale": 1.4,
                "mesh_parts": [{"id": "spire", "shape": "cone", "args": [0.22, 0.7]}],
            }
        },
        "zones": [
            {
                "id": "north_realm",
                "label": "Conquered North",
                "x": 0.0,
                "z": -1.5,
                "radius": 2.4,
                "color": "#ef4444",
                "points": [[-3.0, -3.5], [3.0, -3.5], [3.5, 0.5], [-3.5, 0.5]],
                "border_style": "dashed",
                "border_width": 3.0,
                "fill_opacity": 0.25,
            }
        ],
        "structures": [
            {
                "id": "wall_1",
                "shape": "wall",
                "x": 0.0,
                "z": 0.5,
                "points": [[-3.5, 0.5], [0.0, 1.0], [3.5, 0.5]],
                "color": "#ef4444",
                "scale": 1.2,
                "asset_id": "kingdom_banner_v2",
            }
        ],
        "elevation_grid": [
            [0.0, 0.2, 0.0],
            [0.2, 1.6, 0.2],
            [0.0, 0.2, 0.0],
        ],
        "surface_grid": [
            ["#1e293b", "#7f1d1d"],
            ["#1e293b", "#dc2626"],
        ],
        "metrics": {"script_tick": tick, "border_shifted": True},
        "summary": "Kingdom border expanded and highland rose",
    }

if __name__ == "__main__":
    p = json.loads(sys.stdin.read() or "{}")
    sys.stdout.write(json.dumps(on_step(p)))
''',
        encoding="utf-8",
    )

    ctrl = SimulationController()
    ctrl.workspace_dir = ws_dir
    ctrl.build_environment_event(
        {
            "title": "Dynamic Realm",
            "biome": "ecosystem",
            "floor_radius": 6.0,
            "active_systems": ["rules"],
            "entity_schemas": {
                "creature": {
                    "kind": "creature",
                    "attributes": [{"name": "energy", "type": "number", "default": 8.0}],
                }
            },
            "custom_rules": [
                {
                    "applies_to": "creature",
                    "target": "asset_id",
                    "when": "energy > 5",
                    "expr": "'creature_alpha'",
                },
                {
                    "applies_to": "creature",
                    "target": "rotation_y",
                    "when": "energy > 5",
                    "expr": "1.57",
                },
            ],
            "zones": [
                {"id": "north_realm", "label": "North", "x": 0.0, "z": -2.0, "radius": 2.0}
            ],
        }
    )
    ctrl.apply_control(
        "spawn",
        {"id": "c1", "kind": "creature", "x": 0.0, "z": 0.0, "asset_id": "creature_base", "state": {"energy": 9.0}},
    )

    emitted_t1 = ctrl.advance_kernel(substeps=1, summary="Tick 1", auto_seed=False)
    ent_t1 = emitted_t1[-1][2]["entities"][0]
    assert ent_t1["asset_id"] == "creature_alpha"
    assert abs(float(ent_t1["rotation_y"]) - 1.57) < 1e-3

    emitted_t2 = ctrl.advance_kernel(substeps=1, summary="Tick 2", auto_seed=False)
    step_payload_t2 = emitted_t2[-1][2]
    assert step_payload_t2["elevation_grid"][1][1] == 1.6
    assert step_payload_t2["surface_grid"][1][1] == "#dc2626"
    assert ctrl.environment is not None
    assert ctrl.environment["zones"][0]["label"] == "Conquered North"
    assert len(ctrl.environment["zones"][0]["points"]) == 4
    assert len(ctrl.environment["structures"][0]["points"]) == 3
    assert ctrl.environment["asset_catalog"]["kingdom_banner_v2"]["color"] == "#ef4444"


def test_api_update_assets_and_evolve_asset_persistence(tmp_path: Path) -> None:
    """REST control update_assets and evolve_asset persist to SQLite and protect locked entities."""
    from fastapi.testclient import TestClient

    from orriven.core.config import OrrivenSettings
    from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
    from orriven.server.app import create_app

    async def dummy_transport(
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
            content="ok",
            usage=TokenUsage(total_tokens=1, cost_usd=0.0),
        )

    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "proj_assets"
    proj_dir.mkdir()
    settings = OrrivenSettings(home_dir=home_dir)
    app = create_app(
        settings=settings,
        llm_router=LLMRouter(transport=dummy_transport),
        default_project_root=proj_dir,
    )

    with TestClient(app) as client:
        sim_res = client.post(
            "/api/simulations",
            json={
                "title": "Flora Evolution",
                "biome": "ecosystem",
                "seed_entities": False,
                "asset_catalog": {
                    "flora_v1": {
                        "asset_id": "flora_v1",
                        "label": "Fern",
                        "color": "#10b981",
                        "scale": 1.0,
                        "mesh_parts": [{"id": "stem", "shape": "cylinder", "args": [0.08, 0.1, 0.4]}],
                    }
                },
            },
        )
        assert sim_res.status_code == 200
        sim_id = sim_res.json()["simulation"]["sim_id"]

        client.post(
            f"/api/simulations/{sim_id}/control",
            json={"action": "spawn", "entity_id": "p_unlock", "kind": "plant", "x": 1.0, "z": 0.0},
        )
        client.post(
            f"/api/simulations/{sim_id}/control",
            json={
                "action": "spawn",
                "entity_id": "p_locked",
                "kind": "plant",
                "x": -1.0,
                "z": 0.0,
                "asset_id": "user_custom",
                "locked": True,
            },
        )

        upd = client.post(
            f"/api/simulations/{sim_id}/control",
            json={
                "action": "update_assets",
                "asset_catalog": {
                    "flora_v1": {
                        "asset_id": "flora_v1",
                        "label": "Fern",
                        "color": "#22c55e",
                        "scale": 1.1,
                        "mesh_parts": [{"id": "stem", "shape": "cylinder", "args": [0.08, 0.1, 0.45]}],
                    }
                },
                "rebind_kind": "plant",
                "new_asset_id": "flora_v1",
            },
        )
        assert upd.status_code == 200

        evo = client.post(
            f"/api/simulations/{sim_id}/control",
            json={
                "action": "evolve_asset",
                "base_asset_id": "flora_v1",
                "new_asset_id": "flora_evolved",
                "mutations": {
                    "color": "#a855f7",
                    "scale_mult": 1.5,
                    "add_parts": [{"id": "bloom", "shape": "icosahedron", "args": [0.16], "pos": [0, 0.45, 0]}],
                },
                "rebind_kind": "plant",
            },
        )
        assert evo.status_code == 200
        evo_body = evo.json()
        cat = evo_body["simulation"]["environment"]["asset_catalog"]
        assert cat["flora_evolved"]["parent_asset_id"] == "flora_v1"
        assert cat["flora_evolved"]["color"] == "#a855f7"

        step_ev = [e for e in evo_body["events"] if e["event_type"] == "simulation_step"][-1]
        by_id = {e["id"]: e for e in step_ev["payload"]["entities"]}
        assert by_id["p_unlock"]["asset_id"] == "flora_evolved"
        assert by_id["p_locked"].get("asset_id") == "user_custom"

    app_reloaded = create_app(
        settings=settings,
        llm_router=LLMRouter(transport=dummy_transport),
        default_project_root=proj_dir,
    )
    with TestClient(app_reloaded) as client2:
        detail = client2.get(f"/api/simulations/{sim_id}")
        assert detail.status_code == 200
        loaded_cat = detail.json()["simulation"]["environment"]["asset_catalog"]
        assert "flora_evolved" in loaded_cat
        assert loaded_cat["flora_evolved"]["color"] == "#a855f7"


def test_flat_style_elevation_grid_script_errors_hud_chrome_and_svg_import(
    tmp_path: Path,
) -> None:
    """Custom elevation grids apply on non-volumetric floors, errors surface, chrome persists."""
    from orriven.simulation import SimulationController, sample_terrain_y
    from orriven.simulation.bundle import materialize_imported_workspace

    grid = [
        [0.0, 0.0, 0.0],
        [0.0, 1.8, 0.0],
        [0.0, 0.0, 0.0],
    ]
    assert (
        sample_terrain_y(
            0.0,
            0.0,
            ground_style="urban_pavement",
            scene_rx=4.0,
            scene_rz=4.0,
            elevation_grid=grid,
        )
        == 1.8
    )
    assert (
        sample_terrain_y(
            0.0,
            0.0,
            ground_style="quantum_field",
            scene_rx=4.0,
            scene_rz=4.0,
            elevation_grid=grid,
        )
        == 0.0
    )

    ws_dir = tmp_path / "sim_err_ws"
    ws_dir.mkdir()
    (ws_dir / "sim_model.py").write_text(
        "raise RuntimeError('broken custom step script')\n",
        encoding="utf-8",
    )
    ctrl = SimulationController()
    ctrl.workspace_dir = ws_dir
    ctrl.build_environment_event({"title": "Error Surface Test", "biome": "custom"})
    ctrl.apply_control(
        "update_hud",
        {
            "custom_hud": {
                "chrome": {"hide_default_chrome": True, "auto_step": False, "step_ticks": 3},
                "panels": [
                    {
                        "id": "user_deck",
                        "title": "User Controls",
                        "controls": [{"id": "btn", "type": "button", "label": "Pulse"}],
                    }
                ],
            }
        },
    )
    assert ctrl.custom_hud["chrome"]["hide_default_chrome"] is True
    assert ctrl.custom_hud["chrome"]["auto_step"] is False

    emitted = ctrl.advance_kernel(substeps=1, auto_seed=False)
    findings = [e for e in emitted if e[0] == "simulation_finding"]
    assert any("sim_model.py on_step failed" in f[1] for f in findings)
    step_evs = [e for e in emitted if e[0] == "simulation_step"]
    assert "script_error" in step_evs[-1][2]["metrics"]

    fork_ev = ctrl.apply_control("fork", {"at_tick": 1})
    assert fork_ev[0][2]["forked_at_tick"] == 1

    imp_dir = tmp_path / "imported_ws"
    materialize_imported_workspace(
        imp_dir,
        old_sim_id="old_123",
        new_sim_id="new_456",
        workspace_files=[
            (
                "assets/banner.svg",
                b'<svg><image href="/api/simulations/old_123/assets/crest.png"/></svg>',
            )
        ],
    )
    rewritten_svg = (imp_dir / "assets" / "banner.svg").read_text(encoding="utf-8")
    assert "/api/simulations/new_456/assets/crest.png" in rewritten_svg


def test_cross_scope_aggregates_lifecycle_rules_and_wall_segment_collision() -> None:
    """Rules can aggregate across scopes, spawn scopes/entities, despawn, and hit wall segments."""
    from orriven.simulation import SimulationController

    ctrl = SimulationController()
    ctrl.build_environment_event(
        {
            "title": "Dynamic Colony & Wall",
            "biome": "custom",
            "floor_radius": 6.0,
            "active_systems": ["kinetics_thermodynamics", "custom_rules"],
            "entity_schemas": {
                "cell": {
                    "kind": "cell",
                    "attributes": [
                        {"name": "health", "type": "number", "default": 10.0},
                        {"name": "repro", "type": "number", "default": 0.0},
                    ],
                }
            },
            "spatial_scopes": {
                "cell": {
                    "scope_id": "cell",
                    "label": "Cellular",
                    "entity_kinds": ["cell"],
                    "environment": {"nutrients": 5.0},
                }
            },
            "active_scope": "cell",
            "structures": [
                {
                    "id": "wall_seg",
                    "shape": "wall",
                    "x": 0.0,
                    "z": 0.0,
                    "width": 0.25,
                    "points": [[-0.5, -2.5], [-0.5, 2.5]],
                }
            ],
            "custom_rules": [
                {
                    "when": "cell.entity_count >= 2",
                    "target": "cell.spawn_scope",
                    "expr": "'organism'",
                },
                {
                    "applies_to": "cell",
                    "when": "repro >= 1.0",
                    "target": "spawn_kind",
                    "expr": "'cell'",
                },
                {
                    "applies_to": "cell",
                    "when": "repro >= 1.0",
                    "target": "repro",
                    "expr": "0.0",
                },
                {
                    "applies_to": "cell",
                    "when": "health <= 0",
                    "target": "despawn",
                    "expr": "True",
                },
            ],
            "seed_entities": False,
        }
    )

    # Spawn colliding runner on -x side headed straight into vertical wall segment at x=-0.5,
    # a dividing mother cell (repro=1.0), and a dying cell (health=0.0).
    ctrl.entity_states = {
        "runner": {
            "id": "runner",
            "kind": "cell",
            "scope_id": "cell",
            "x": -0.78,
            "y": 0.0,
            "z": 0.0,
            "vx": 4.0,
            "vy": 0.0,
            "vz": 0.0,
            "mass": 1.0,
            "charge": 0.0,
            "color": "#38bdf8",
            "scale": 1.0,
            "state": {"health": 10.0, "repro": 0.0},
        },
        "mother": {
            "id": "mother",
            "kind": "cell",
            "scope_id": "cell",
            "x": -3.0,
            "y": 0.0,
            "z": 1.0,
            "vx": 0.0,
            "vy": 0.0,
            "vz": 0.0,
            "mass": 1.0,
            "charge": 0.0,
            "color": "#22c55e",
            "scale": 1.0,
            "state": {"health": 10.0, "repro": 1.0},
        },
        "dying": {
            "id": "dying",
            "kind": "cell",
            "scope_id": "cell",
            "x": -3.5,
            "y": 0.0,
            "z": -1.0,
            "vx": 0.0,
            "vy": 0.0,
            "vz": 0.0,
            "mass": 1.0,
            "charge": 0.0,
            "color": "#ef4444",
            "scale": 1.0,
            "state": {"health": 0.0, "repro": 0.0},
        },
    }

    emitted = ctrl.advance_kernel(substeps=1, auto_seed=False)
    step_payload = emitted[-1][2]
    ids_after = {e["id"]: e for e in step_payload["entities"]}
    assert "dying" not in ids_after
    assert len(ids_after) == 3  # runner + mother + 1 spawned child cell
    assert ids_after["runner"]["x"] < -0.5
    assert ids_after["runner"]["vx"] < 0.0
    assert "organism" in ctrl.spatial_scopes
    assert "organism" in step_payload["spatial_scopes"]


def test_db_fork_prune_and_reset_clear_persist_across_reload(tmp_path: Path) -> None:
    """DB events stay pruned on fork and cleared on reset across full app reloads."""
    from fastapi.testclient import TestClient

    from orriven.core.config import OrrivenSettings
    from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
    from orriven.server.app import create_app

    async def dummy_transport(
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
            content="ok",
            usage=TokenUsage(total_tokens=1, cost_usd=0.0),
        )

    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "proj_fork_reset"
    proj_dir.mkdir()
    settings = OrrivenSettings(home_dir=home_dir)
    app = create_app(
        settings=settings,
        llm_router=LLMRouter(transport=dummy_transport),
        default_project_root=proj_dir,
    )

    with TestClient(app) as client:
        sim_res = client.post("/api/simulations", json={"title": "Fork Reset DB", "biome": "custom"})
        sim_id = sim_res.json()["simulation"]["sim_id"]
        for _ in range(3):
            assert (
                client.post(f"/api/simulations/{sim_id}/control", json={"action": "step", "ticks": 1}).status_code
                == 200
            )
        assert (
            client.post(f"/api/simulations/{sim_id}/control", json={"action": "fork", "at_tick": 1}).status_code
            == 200
        )

    app_reloaded = create_app(
        settings=settings,
        llm_router=LLMRouter(transport=dummy_transport),
        default_project_root=proj_dir,
    )
    with TestClient(app_reloaded) as client2:
        detail = client2.get(f"/api/simulations/{sim_id}").json()
        step_ticks = [e["tick"] for e in detail["events"] if e["event_type"] == "simulation_step"]
        assert max(step_ticks) == 2
        assert step_ticks.count(3) == 0

        rst = client2.post(f"/api/simulations/{sim_id}/control", json={"action": "reset"})
        assert rst.status_code == 200

    app_reloaded_2 = create_app(
        settings=settings,
        llm_router=LLMRouter(transport=dummy_transport),
        default_project_root=proj_dir,
    )
    with TestClient(app_reloaded_2) as client3:
        detail2 = client3.get(f"/api/simulations/{sim_id}").json()
        assert len(detail2["events"]) == 2
        assert detail2["events"][0]["event_type"] == "simulation_environment"
        assert detail2["events"][0]["payload"]["reset"] is True
