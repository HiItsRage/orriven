"""Conversational multi-system Simulation Orchestrator with local workspace, 2D/3D & HUD tools."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from orriven.core.models import utc_now
from orriven.core.proc import build_python_exec_command
from orriven.llm.router import (
    LLMMessage,
    LLMRouter,
    LLMUnavailableError,
    format_retry_step_label,
    llm_retry_scope,
)
from orriven.simulation.assets import (
    generate_external_image_asset,
    save_gltf_asset,
    save_obj_asset,
    save_svg_asset,
)
from orriven.simulation.models import (
    SimulationMessageRecord,
    SimulationRunRecord,
)
from orriven.simulation.profiles import VALID_SYSTEMS
from orriven.simulation.workspace import list_sim_assets, list_workspace_files

if TYPE_CHECKING:
    from orriven.db.database import Database
    from orriven.simulation.controller import SimulationController
    from orriven.simulation.manager import SimulationManager

EmitCallback = Callable[[dict[str, Any]], Awaitable[None]]

SIM_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "sim_design_world",
            "description": (
                "Create or update the simulation world: choose 2D, 3D, or hybrid 2D+3D view_mode, "
                "terrain/volumetric chamber, zones, structures, entities (supporting uploaded "
                ".glb/.gltf/.obj or .png assets), initial 2D draw layers (`draw_2d`), custom "
                "stylized HUD (`custom_hud`), laws, parameters, and concurrent `active_systems`."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "view_mode": {
                        "type": "string",
                        "enum": ["3d", "2d", "hybrid"],
                        "description": (
                            "Render strictly 2D canvas ('2d'), Three.js 3D ('3d'), "
                            "or paired 3D + synchronized 2D overlay/split ('hybrid')."
                        ),
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["replace", "merge"],
                        "description": (
                            "Use 'replace' for a new world or 'merge' to alter existing."
                        ),
                    },
                    "biome": {
                        "type": "string",
                        "enum": [
                            "research_lab",
                            "ecosystem",
                            "island",
                            "urban_grid",
                            "orbital_space",
                            "warehouse_swarm",
                            "cyber_network",
                            "custom",
                        ],
                    },
                    "ground_style": {
                        "type": "string",
                        "enum": [
                            "terrain",
                            "ocean_island",
                            "grid_floor",
                            "urban_pavement",
                            "water_basin",
                            "quantum_field",
                            "reaction_vessel",
                            "space_void",
                        ],
                    },
                    "terrain_shape": {
                        "type": "string",
                        "enum": ["circle", "rectangle", "rounded_rect", "sphere"],
                    },
                    "scale": {
                        "type": "string",
                        "enum": [
                            "quantum",
                            "atomic",
                            "molecular",
                            "cellular",
                            "organism",
                            "human_scale",
                            "planetary",
                            "cosmic",
                        ],
                    },
                    "active_systems": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(VALID_SYSTEMS)},
                        "description": "Compose multiple coupled simulation solvers simultaneously.",
                    },
                    "laws": {"type": "array", "items": {"type": "string"}},
                    "parameters": {
                        "type": "object",
                        "additionalProperties": {"type": "number"},
                    },
                    "zones": {"type": "array", "items": {"type": "object"}},
                    "structures": {"type": "array", "items": {"type": "object"}},
                    "entities": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": (
                            "Heterogeneous actors/bodies/species; optional `model_url` (.glb/.obj) "
                            "or `sprite_url` (.png/.svg) binds uploaded assets. "
                            "Each entity may include `parent_id` (hierarchy) and `scope_id` (spatial scope)."
                        ),
                    },
                    "entity_schemas": {
                        "type": "object",
                        "description": (
                            "Per-kind attribute schemas. Keys are kind names, values are "
                            "{attributes: [{name, type (number|text|boolean|enum), min?, max?, "
                            "step?, unit?, default?, options?, description?}], description?, color?, parent_kinds?}."
                        ),
                        "additionalProperties": {"type": "object"},
                    },
                    "spatial_scopes": {
                        "type": "object",
                        "description": (
                            "Optional layered spatial scopes keyed by scope_id. Each scope defines "
                            "{label, parent_scope?, environment?: {...}, environment_schema?: {...}, "
                            "active_systems?: [...], entity_kinds?: [...], scale_unit?, time_unit?, "
                            "view?: {mode, ground_style, terrain_shape, biome, background, ambient_color, accent_color, ground_color, floor_radius}}."
                        ),
                        "additionalProperties": {"type": "object"},
                    },
                    "active_scope": {
                        "type": "string",
                        "description": "Scope ID currently viewed/active when `spatial_scopes` are defined.",
                    },
                    "environment_state": {
                        "type": "object",
                        "description": "Custom environment attributes (e.g. temperature, medium, oxygen, pH).",
                        "additionalProperties": True,
                    },
                    "environment_schema": {
                        "type": "object",
                        "description": "Typed attribute schema for environment state variables.",
                        "additionalProperties": {"type": "object"},
                    },
                    "background": {
                        "type": "string",
                        "description": "Optional CSS/hex background color for the scene.",
                    },
                    "asset_catalog": {
                        "type": "object",
                        "description": (
                            "Reusable custom 3D/2D asset blueprints keyed by asset_id. Each entry: "
                            "{label, kind?, color?, scale?, model_url?, sprite_url?, texture_url?, "
                            "mesh_parts?: [{shape (box|sphere|cylinder|cone|torus|octahedron|dodecahedron|"
                            "icosahedron|ring|capsule|plane|polygon|tube), pos, rot, scale, args?, points?, "
                            "depth?, radius?, color?, emissive?, emissive_intensity?, opacity?, roughness?, "
                            "metalness?, wireframe?, animate?}], vector_2d?: [{shape (circle|ellipse|rect|"
                            "polygon|polyline|ring|arc|star|text), points?, fill?, stroke?, r?, w?, h?}]}"
                        ),
                        "additionalProperties": {"type": "object"},
                    },
                    "elevation_grid": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "number"}},
                        "description": "Custom 2D heightfield matrix for terrain elevation (overrides ridge formula).",
                    },
                    "surface_grid": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "string"}},
                        "description": "Custom 2D matrix of surface/biome/territory colors rendered on terrain & 2D map.",
                    },
                    "terrain_palette": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Custom gradient color stops [low, mid, high] for procedural heightfield coloring.",
                    },
                    "custom_rules": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "target": {"type": "string"},
                                "expr": {"type": "string", "description": (
                                    "Safe math/text expression OR 'if cond then target=val else fallback' sugar. "
                                    "Supports +=/-=/*=//=, `env.attr`, and `<scope_id>.attr` cross-scope refs."
                                )},
                                "when": {"type": "string", "description": "Pre-condition expression."},
                                "applies_to": {"type": "string", "description": "Entity kind name to scope rule to."},
                                "scope": {"type": "string", "description": "Target 'env' or a scope_id to mutate environment properties."},
                                "in_scope": {"type": "string", "description": "Restrict entity rule to entities in this scope_id."},
                                "label": {"type": "string"},
                            },
                            "required": ["expr"],
                        },
                        "description": "Scoped conditional rules for entities or environments evaluated each tick.",
                    },
                    "observation_lens": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "focus": {"type": "string"},
                            "domains": {"type": "array", "items": {"type": "string"}},
                            "visible_kinds": {"type": "array", "items": {"type": "string"}},
                        },
                        "description": "Named focus view that scopes which domains/entity kinds are actively observed.",
                    },
                    "draw_2d": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Optional 2D draw primitives (circle, rect, line, arrow, sprite, text, heatmap).",
                    },
                    "custom_hud": {
                        "type": "object",
                        "description": "Optional stylized HUD theme and interactive menus/controls.",
                    },
                    "seed_entities": {"type": "boolean"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_draw_2d",
            "description": (
                "Draw or update the interactive 2D Canvas layer (vectors, grids, heatmaps, plots, "
                "arrows, text annotations, and uploaded PNG/SVG sprites) for 2D or hybrid views."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "view_mode": {"type": "string", "enum": ["2d", "3d", "hybrid"]},
                    "merge": {"type": "boolean"},
                    "draw_2d": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {
                                    "type": "string",
                                    "enum": [
                                        "rect",
                                        "circle",
                                        "ellipse",
                                        "line",
                                        "polyline",
                                        "polygon",
                                        "arc",
                                        "arrow",
                                        "text",
                                        "badge",
                                        "grid",
                                        "heatmap",
                                        "trail",
                                        "sprite",
                                    ],
                                },
                                "x": {"type": "number"},
                                "y": {"type": "number"},
                                "x2": {"type": "number"},
                                "y2": {"type": "number"},
                                "r": {"type": "number"},
                                "w": {"type": "number"},
                                "h": {"type": "number"},
                                "color": {"type": "string"},
                                "fill": {"type": "string"},
                                "stroke": {"type": "string"},
                                "opacity": {"type": "number"},
                                "label": {"type": "string"},
                                "text": {"type": "string"},
                                "points": {"type": "array", "items": {"type": "array"}},
                                "sprite_url": {"type": "string"},
                            },
                            "required": ["type"],
                        },
                    },
                },
                "required": ["draw_2d"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_build_hud",
            "description": (
                "Create or restyle custom in-simulation menus, controls, HUD panels, sliders, "
                "dropdown menus, toggles, action buttons, metric counters, and uploaded icon art."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "theme": {
                        "type": "object",
                        "properties": {
                            "preset": {
                                "type": "string",
                                "enum": [
                                    "workbench",
                                    "glass",
                                    "tactical",
                                    "parchment",
                                    "cyber",
                                    "minimal",
                                ],
                            },
                            "accent_color": {"type": "string"},
                            "surface_bg": {"type": "string"},
                            "border_color": {"type": "string"},
                            "text_color": {"type": "string"},
                            "font_family": {"type": "string", "enum": ["sans", "mono", "serif"]},
                            "border_radius": {
                                "type": "string",
                                "enum": ["none", "sm", "md", "lg", "full"],
                            },
                        },
                    },
                    "chrome": {
                        "type": "object",
                        "description": (
                            "Optional user-requested HUD visibility and stepping overrides "
                            "(hide_default_chrome, show_playback, show_rules, show_sandbox, "
                            "show_metrics, show_inspector, auto_step, step_interval_ms, step_ticks)."
                        ),
                        "properties": {
                            "hide_default_chrome": {"type": "boolean"},
                            "show_playback": {"type": "boolean"},
                            "show_rules": {"type": "boolean"},
                            "show_sandbox": {"type": "boolean"},
                            "show_metrics": {"type": "boolean"},
                            "show_inspector": {"type": "boolean"},
                            "auto_step": {"type": "boolean"},
                            "step_interval_ms": {"type": "number"},
                            "step_ticks": {"type": "integer"},
                        },
                    },
                    "panels": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "title": {"type": "string"},
                                "anchor": {
                                    "type": "string",
                                    "enum": [
                                        "top-left",
                                        "top-right",
                                        "bottom-left",
                                        "bottom-right",
                                    ],
                                },
                                "icon_asset": {"type": "string"},
                                "controls": {
                                    "type": "array",
                                    "items": {"type": "object"},
                                    "description": (
                                        "Controls of type button|slider|toggle|select|input|metric|badge|image|text|submenu|table; "
                                        "bind via param_key (numbers), env_key (environment_state text/enum/bool/number or JSON table rows), "
                                        "entity_attr, or metric_key; tables accept columns[] + rows[][]. Actions support step, update_params, "
                                        "update_env, perturb, spawn, update_entity, remove_entity, set_view_mode, set_scope, set_lens, "
                                        "evolve_asset, update_assets, update_rules, or run_hook."
                                    ),
                                },
                            },
                            "required": ["id", "title", "controls"],
                        },
                    },
                },
                "required": ["panels"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_tune_systems",
            "description": (
                "Compose simulation solvers, tune parameters, manage/switch spatial scopes, "
                "update environment state/schemas, attach scoped conditional rules, "
                "update entity schemas, and set observation lens."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "active_systems": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(VALID_SYSTEMS)},
                    },
                    "laws": {"type": "array", "items": {"type": "string"}},
                    "parameters": {
                        "type": "object",
                        "additionalProperties": {"type": "number"},
                    },
                    "custom_rules": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "target": {"type": "string"},
                                "expr": {"type": "string", "description": (
                                    "Safe math/text expression OR 'if cond then target=val else fallback' sugar. "
                                    "Supports +=/-=/*=//=, `env.attr`, and `<scope_id>.attr` cross-scope refs."
                                )},
                                "when": {"type": "string"},
                                "applies_to": {"type": "string"},
                                "scope": {"type": "string", "description": "Target 'env' or a scope_id to mutate environment properties."},
                                "in_scope": {"type": "string", "description": "Restrict entity rule to entities in this scope_id."},
                                "label": {"type": "string"},
                            },
                            "required": ["expr"],
                        },
                        "description": "Add scoped conditional rules evaluated each tick.",
                    },
                    "clear_rules": {
                        "type": "boolean",
                        "description": "If true, clear all existing rules before adding new ones.",
                    },
                    "remove_rule": {
                        "type": "string",
                        "description": "Remove a specific rule by its rule_id.",
                    },
                    "entity_schemas": {
                        "type": "object",
                        "description": "Define/update per-kind attribute schemas (merged with existing).",
                        "additionalProperties": {"type": "object"},
                    },
                    "spatial_scopes": {
                        "type": "object",
                        "description": "Dynamically add or update layered spatial scopes.",
                        "additionalProperties": {"type": "object"},
                    },
                    "active_scope": {
                        "type": "string",
                        "description": "Switch the active spatial scope view.",
                    },
                    "scope_id": {
                        "type": "string",
                        "description": "Target scope_id when updating `environment_state` for a specific scope.",
                    },
                    "remove_scopes": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Remove spatial scopes by scope_id.",
                    },
                    "environment_state": {
                        "type": "object",
                        "description": "Update custom environment properties (on active scope or specified `scope_id`).",
                        "additionalProperties": True,
                    },
                    "environment_schema": {
                        "type": "object",
                        "description": "Define/update typed schema for environment attributes.",
                        "additionalProperties": {"type": "object"},
                    },
                    "observation_lens": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "focus": {"type": "string"},
                            "domains": {"type": "array", "items": {"type": "string"}},
                            "visible_kinds": {"type": "array", "items": {"type": "string"}},
                        },
                        "description": "Set the observation lens (focus view).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_mutate_world",
            "description": (
                "Spawn a body/agent (optionally bound to an uploaded `.glb`/`.png` asset), "
                "apply velocity impulse, paint scalar field, or inject a world event."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {
                        "type": "string",
                        "enum": ["spawn", "impulse", "brush_field", "perturb", "update_entity", "remove_entity"],
                    },
                    "summary": {"type": "string"},
                    "zone": {"type": "string"},
                    "entity_id": {"type": "string"},
                    "kind": {"type": "string"},
                    "label": {"type": "string"},
                    "parent_id": {"type": "string"},
                    "scope_id": {"type": "string"},
                    "rotation_y": {"type": "number"},
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "z": {"type": "number"},
                    "dvx": {"type": "number"},
                    "dvy": {"type": "number"},
                    "dvz": {"type": "number"},
                    "delta": {"type": "number"},
                    "mass": {"type": "number"},
                    "charge": {"type": "number"},
                    "scale": {"type": "number"},
                    "color": {"type": "string"},
                    "asset": {"type": "string"},
                    "asset_id": {"type": "string"},
                    "model_url": {"type": "string"},
                    "sprite_url": {"type": "string"},
                    "texture_url": {"type": "string"},
                    "mesh_parts": {"type": "array", "items": {"type": "object"}},
                    "vector_2d": {"type": "array", "items": {"type": "object"}},
                    "state": {"type": "object"},
                },
                "required": ["operation"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_author_asset",
            "description": (
                "Create, alter, evolve, or generate 3D and 2D assets: reusable procedural 3D/2D "
                "blueprints (`asset_catalog`), local `.svg` vector sprites/textures, real `.gltf`/`.obj` "
                "3D models in `assets/`, optional external AI PNG generation, or terrain/border/zone edits."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {
                        "type": "string",
                        "enum": [
                            "upsert_blueprint",
                            "evolve_asset",
                            "write_svg",
                            "write_gltf",
                            "write_obj",
                            "generate_image",
                            "update_terrain",
                            "remove_asset",
                        ],
                    },
                    "asset_id": {"type": "string"},
                    "base_asset_id": {"type": "string"},
                    "new_asset_id": {"type": "string"},
                    "label": {"type": "string"},
                    "description": {"type": "string"},
                    "color": {"type": "string"},
                    "scale": {"type": "number"},
                    "mesh_parts": {"type": "array", "items": {"type": "object"}},
                    "vector_2d": {"type": "array", "items": {"type": "object"}},
                    "mutations": {
                        "type": "object",
                        "description": "For evolve_asset: {color?, scale?, scale_mult?, tint_all?, add_parts?, remove_parts?, add_vector_2d?, label?}.",
                    },
                    "filename": {"type": "string"},
                    "svg_content": {"type": "string"},
                    "obj_content": {"type": "string"},
                    "prompt": {"type": "string"},
                    "image_model": {"type": "string"},
                    "rebind_kind": {"type": "string", "description": "Bind the created/evolved asset_id onto all unlocked entities of this kind."},
                    "rebind_ids": {"type": "array", "items": {"type": "string"}},
                    "elevation_grid": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                    "surface_grid": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                    "terrain_palette": {"type": "array", "items": {"type": "string"}},
                    "zones": {"type": "array", "items": {"type": "object"}},
                    "structures": {"type": "array", "items": {"type": "object"}},
                    "remove_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["operation"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_step",
            "description": (
                "Advance the simulation by N observable timeline ticks (running active kernels "
                "and any custom local `sim_model.py` `on_step` hook)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticks": {"type": "integer", "minimum": 1, "maximum": 20},
                    "substeps": {"type": "integer", "minimum": 1, "maximum": 8},
                    "summary": {"type": "string"},
                },
                "required": ["ticks"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_list_files",
            "description": "List all local code, HUD, config, and uploaded asset files in workspace.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_read_file",
            "description": "Read a file inside the simulation's local workspace (e.g. `sim_model.py`).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_write_file",
            "description": (
                "Write or update local simulation code or data (especially `sim_model.py` with "
                "`on_step(state)` and `on_action(action_id, value, state)` hooks)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_edit_file",
            "description": "Replace an exact snippet inside a local workspace file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "target": {"type": "string"},
                    "replacement": {"type": "string"},
                },
                "required": ["path", "target", "replacement"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_run_python",
            "description": (
                "Execute Python inside the simulation workspace directory (can import `sim_model`, "
                "read uploaded data in `assets/`, and compute physics/biology/2D coordinates)."
            ),
            "parameters": {
                "type": "object",
                "properties": {"code": {"type": "string"}},
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sim_report",
            "description": "Log a structured hypothesis, behavior, or finding to the simulation log.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["thinking", "behavior", "finding", "hypothesis", "overseer"],
                    },
                    "summary": {"type": "string"},
                    "details": {"type": "string"},
                    "zone": {"type": "string"},
                },
                "required": ["kind", "summary"],
            },
        },
    },
]


class SimulationRunner:
    """Conversational multi-system Simulation Orchestrator with local workspace & assets."""

    def __init__(
        self,
        *,
        db: Database,
        llm: LLMRouter,
        sim_manager: SimulationManager,
    ) -> None:
        self.db = db
        self.llm = llm
        self.sim_manager = sim_manager
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}

    async def cancel_run(self, sim_id: str) -> bool:
        """Cancel any active LLM simulation loop running for `sim_id`."""
        task = self._active_tasks.pop(sim_id, None)
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    @staticmethod
    async def _run_python_calc(code: str, *, cwd: Path | None = None) -> str:
        snippet = (code or "").strip()[:8000]
        if not snippet:
            return "No Python code provided."
        proc = await asyncio.create_subprocess_exec(
            *build_python_exec_command(code=snippet),
            cwd=str(cwd) if cwd and cwd.is_dir() else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=8.0)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            return "Python calculation timed out after 8s."
        stdout = out_b.decode("utf-8", errors="replace").strip()[:2400]
        stderr = err_b.decode("utf-8", errors="replace").strip()[:1200]
        if proc.returncode != 0:
            return f"Python exit={proc.returncode}: {stderr or stdout}"
        return stdout or "(no output)"

    async def _execute_sim_tool(
        self,
        *,
        sim_id: str,
        fn_name: str,
        args: dict[str, Any],
        emit: EmitCallback | None,
    ) -> str:
        record = await self.db.get_simulation(sim_id)
        ctrl = await self.sim_manager.resolve_controller(sim_id)
        if record is None or ctrl is None:
            return "Tool error: simulation no longer exists."
        sim_dir = self.sim_manager.ensure_workspace(sim_id, title=record.title)

        emitted: list[tuple[str, str, dict[str, Any]]] = []
        result_text = ""

        if fn_name == "sim_design_world":
            payload_args = dict(args)
            payload_args.setdefault("orriven_mode", "anchor")
            if "seed_entities" not in payload_args:
                payload_args["seed_entities"] = not bool(payload_args.get("entities"))
            if str(args.get("mode") or "").lower() == "merge" and ctrl.has_environment:
                ev = ctrl.build_update_environment_event(
                    payload_args, source_id="orriven", actor_name="Orriven"
                )
            else:
                ev = ctrl.build_environment_event(
                    payload_args, source_id="orriven", actor_name="Orriven"
                )
            emitted.append(ev)
            step_evs = ctrl.advance_kernel(
                substeps=2,
                summary="Calibrated initial multi-system state",
                auto_seed=not bool(ctrl.entity_states),
            )
            emitted.extend(step_evs)
            if ctrl.environment:
                world_title = str(ctrl.environment.get("title") or "").strip()
                if world_title:
                    record.title = world_title
                    await self.db.update_simulation(record)
            result_text = (
                f"World initialized (view={ctrl.view_mode}, tick={ctrl.tick}, "
                f"systems={ctrl.active_systems}, entities={len(ctrl.entity_states)}, "
                f"metrics={json.dumps(ctrl.last_metrics)})."
            )

        elif fn_name == "sim_draw_2d":
            emitted = ctrl.apply_control("draw_2d", args)
            result_text = (
                f"Updated 2D canvas ({len(ctrl.draw_2d)} primitives, view_mode={ctrl.view_mode})."
            )

        elif fn_name == "sim_build_hud":
            hud_payload = args.get("custom_hud") if isinstance(args.get("custom_hud"), dict) else args
            emitted = ctrl.apply_control("update_hud", {"custom_hud": hud_payload})
            panels = (ctrl.custom_hud or {}).get("panels") or []
            result_text = (
                f"Built stylized HUD with {len(panels)} menu/panel(s): "
                f"{[p.get('title') for p in panels]}."
            )

        elif fn_name == "sim_tune_systems":
            tune_args: dict[str, Any] = {**args, "step_after": False}
            remove_id = tune_args.pop("remove_rule", None)
            if remove_id:
                emitted.extend(ctrl.apply_control("remove_rule", {"rule_id": remove_id}))
            remove_scopes = tune_args.pop("remove_scopes", None)
            if remove_scopes:
                emitted.extend(
                    ctrl.apply_control(
                        "update_scopes",
                        {
                            "remove_scopes": remove_scopes,
                            "spatial_scopes": tune_args.pop("spatial_scopes", None),
                            "active_scope": tune_args.pop("active_scope", None),
                        },
                    )
                )
            emitted.extend(ctrl.apply_control("update_params", tune_args))
            scope_info = f", active_scope={ctrl.active_scope}" if ctrl.active_scope else ""
            result_text = (
                f"Updated systems={ctrl.active_systems}{scope_info}, params={json.dumps(ctrl.parameters)}."
            )

        elif fn_name == "sim_mutate_world":
            op = str(args.get("operation") or "perturb").lower()
            if op == "perturb":
                emitted = ctrl.apply_perturbation(args, source_id="orriven", actor_name="Orriven")
            elif op in ("update_entity", "remove_entity"):
                emitted = ctrl.apply_control(op, args)
            else:
                emitted = ctrl.apply_control(op, args)
            result_text = (
                f"Applied {op}: entities={len(ctrl.entity_states)}, tick={ctrl.tick}, "
                f"metrics={json.dumps(ctrl.last_metrics)}."
            )

        elif fn_name == "sim_author_asset":
            op = str(args.get("operation") or "").strip().lower()
            aid = str(args.get("asset_id") or args.get("new_asset_id") or "custom_asset").strip()
            if op == "upsert_blueprint":
                bp = {
                    "asset_id": aid,
                    "label": args.get("label") or aid,
                    "description": args.get("description") or "",
                    "color": args.get("color"),
                    "scale": args.get("scale"),
                    "mesh_parts": args.get("mesh_parts"),
                    "vector_2d": args.get("vector_2d"),
                }
                emitted = ctrl.apply_control(
                    "update_assets",
                    {
                        "asset_catalog": {aid: {k: v for k, v in bp.items() if v is not None}},
                        "asset_id": aid,
                        "rebind_kind": args.get("rebind_kind"),
                        "rebind_ids": args.get("rebind_ids"),
                    },
                )
                result_text = f"Created/updated blueprint asset '{aid}'."
            elif op == "evolve_asset":
                emitted = ctrl.apply_control("evolve_asset", args)
                result_text = (
                    f"Evolved asset '{args.get('base_asset_id')}' -> "
                    f"'{args.get('new_asset_id') or args.get('base_asset_id')}'."
                )
            elif op == "write_svg":
                rec = save_svg_asset(
                    sim_dir,
                    sim_id,
                    filename=str(args.get("filename") or f"{aid}.svg"),
                    svg_content=str(args.get("svg_content") or ""),
                )
                emitted = ctrl.apply_control(
                    "update_assets",
                    {
                        "asset_catalog": {
                            aid: {
                                "asset_id": aid,
                                "label": args.get("label") or rec.name,
                                "sprite_url": rec.url,
                                "vector_2d": args.get("vector_2d"),
                            }
                        },
                        "asset_id": aid,
                        "rebind_kind": args.get("rebind_kind"),
                        "rebind_ids": args.get("rebind_ids"),
                    },
                )
                result_text = f"Generated SVG sprite/texture '{rec.name}' at {rec.url} (asset_id='{aid}')."
            elif op == "write_gltf":
                parts = list(args.get("mesh_parts") or [])
                if not parts and aid in ctrl.asset_catalog:
                    parts = list(ctrl.asset_catalog[aid].get("mesh_parts") or [])
                rec = save_gltf_asset(
                    sim_dir,
                    sim_id,
                    filename=str(args.get("filename") or f"{aid}.gltf"),
                    mesh_parts=parts,
                    default_color=str(args.get("color") or "#2ec4b6"),
                )
                emitted = ctrl.apply_control(
                    "update_assets",
                    {
                        "asset_catalog": {
                            aid: {
                                "asset_id": aid,
                                "label": args.get("label") or rec.name,
                                "model_url": rec.url,
                                "color": args.get("color"),
                                "vector_2d": args.get("vector_2d"),
                            }
                        },
                        "asset_id": aid,
                        "rebind_kind": args.get("rebind_kind"),
                        "rebind_ids": args.get("rebind_ids"),
                    },
                )
                result_text = f"Generated 3D glTF model '{rec.name}' at {rec.url} (asset_id='{aid}')."
            elif op == "write_obj":
                rec = save_obj_asset(
                    sim_dir,
                    sim_id,
                    filename=str(args.get("filename") or f"{aid}.obj"),
                    obj_text=str(args.get("obj_content") or ""),
                )
                emitted = ctrl.apply_control(
                    "update_assets",
                    {
                        "asset_catalog": {
                            aid: {
                                "asset_id": aid,
                                "label": args.get("label") or rec.name,
                                "model_url": rec.url,
                                "color": args.get("color"),
                            }
                        },
                        "asset_id": aid,
                        "rebind_kind": args.get("rebind_kind"),
                        "rebind_ids": args.get("rebind_ids"),
                    },
                )
                result_text = f"Wrote 3D OBJ model '{rec.name}' at {rec.url} (asset_id='{aid}')."
            elif op == "generate_image":
                gen = await generate_external_image_asset(
                    sim_dir,
                    sim_id,
                    prompt=str(args.get("prompt") or ""),
                    filename=str(args.get("filename") or f"{aid}.png"),
                    model=args.get("image_model"),
                )
                if not gen.get("ok"):
                    return json.dumps(gen)
                ast_rec = gen["asset"]
                emitted = ctrl.apply_control(
                    "update_assets",
                    {
                        "asset_catalog": {
                            aid: {
                                "asset_id": aid,
                                "label": args.get("label") or ast_rec["name"],
                                "sprite_url": ast_rec["url"],
                            }
                        },
                        "asset_id": aid,
                        "rebind_kind": args.get("rebind_kind"),
                        "rebind_ids": args.get("rebind_ids"),
                    },
                )
                result_text = f"Generated PNG asset '{ast_rec['name']}' at {ast_rec['url']} (asset_id='{aid}')."
            elif op == "update_terrain":
                patch_args = {
                    k: args[k]
                    for k in ("elevation_grid", "surface_grid", "terrain_palette", "zones", "structures", "remove_ids")
                    if args.get(k) is not None
                }
                emitted = [ctrl.build_update_environment_event(patch_args, source_id="orriven", actor_name="Orriven")]
                result_text = "Updated terrain heightfield, surface colors, zones, or structures."
            elif op == "remove_asset":
                emitted = ctrl.apply_control("update_assets", {"remove_asset_ids": [aid]})
                result_text = f"Removed asset '{aid}' from catalog."
            else:
                return f"Unknown sim_author_asset operation: {op}"

        elif fn_name == "sim_step":
            ticks = max(1, min(20, int(args.get("ticks") or 4)))
            substeps = max(1, min(8, int(args.get("substeps") or 3)))
            custom_sum = str(args.get("summary") or "") or None
            for _ in range(ticks):
                emitted.extend(
                    ctrl.advance_kernel(
                        substeps=substeps,
                        summary=custom_sum,
                        auto_seed=True,
                    )
                )
            result_text = (
                f"Stepped {ticks} ticks ({substeps} substeps/tick) -> Tick {ctrl.tick}, "
                f"entities={len(ctrl.entity_states)}, metrics={json.dumps(ctrl.last_metrics)}."
            )

        elif fn_name == "sim_list_files":
            files = list_workspace_files(sim_dir, sim_id)
            return json.dumps({"workspace_dir": str(sim_dir), "files": files})

        elif fn_name == "sim_read_file":
            rel = str(args.get("path") or "")
            res = await self.sim_manager.read_workspace_text(sim_id, rel)
            return json.dumps(res or {"error": "Simulation not found"})

        elif fn_name == "sim_write_file":
            rel = str(args.get("path") or "")
            content = str(args.get("content") or "")
            res = await self.sim_manager.write_workspace_text(sim_id, rel, content)
            return f"Wrote {rel} ({len(content)} chars). Files: {len((res or {}).get('files') or [])}"

        elif fn_name == "sim_edit_file":
            rel = str(args.get("path") or "")
            res = await self.sim_manager.edit_workspace_text(
                sim_id,
                rel,
                target_text=str(args.get("target") or ""),
                replacement=str(args.get("replacement") or ""),
            )
            return f"Edited {rel} cleanly. Files: {len((res or {}).get('files') or [])}"

        elif fn_name == "sim_run_python":
            return await self._run_python_calc(str(args.get("code") or ""), cwd=sim_dir)

        elif fn_name == "sim_report":
            emitted.append(
                ctrl.build_finding_event(args, source_id="orriven", actor_name="Orriven")
            )
            result_text = f"Logged report: {emitted[-1][1]}"

        else:
            return f"Unknown simulation tool: {fn_name}"

        if emitted:
            saved_events = await self.sim_manager.persist_emitted(record, ctrl, emitted)
            if emit is not None:
                await emit(
                    {
                        "type": "events",
                        "simulation": record.model_dump(mode="json"),
                        "events": saved_events,
                    }
                )
        return result_text

    async def process_message(
        self,
        sim_id: str,
        content: str,
        *,
        attachments: list[dict[str, Any]] | None = None,
        emit: EmitCallback | None = None,
    ) -> dict[str, Any]:
        """Run a conversational simulation turn with local code, assets, 2D/3D & HUD tools."""
        cleaned = (content or "").strip()
        record = await self.db.get_simulation(sim_id)
        if record is None:
            raise KeyError(f"Simulation not found: {sim_id}")
        ctrl: SimulationController | None = await self.sim_manager.resolve_controller(sim_id)
        if ctrl is None:
            raise KeyError(f"Simulation not found: {sim_id}")
        sim_dir = self.sim_manager.ensure_workspace(sim_id, title=record.title)

        stored_assets: list[dict[str, Any]] = []
        image_data_urls: list[str] = []
        if attachments:
            stored_assets = await self.sim_manager.ingest_assets(sim_id, attachments) or []
            for raw_att, saved in zip(attachments, stored_assets, strict=False):
                if (
                    saved.get("kind") == "image"
                    and isinstance(raw_att.get("data_url"), str)
                    and raw_att["data_url"].startswith("data:image/")
                    and str(saved.get("mime_type") or "") != "image/svg+xml"
                    and len(image_data_urls) < 4
                ):
                    image_data_urls.append(raw_att["data_url"])

        if not cleaned and stored_assets:
            cleaned = f"Uploaded asset(s): {', '.join(a['name'] for a in stored_assets)}"

        user_msg = SimulationMessageRecord(
            sim_id=sim_id,
            role="user",
            content=cleaned,
            assets=stored_assets,
        )
        await self.db.add_sim_message(user_msg)
        if emit is not None:
            await emit({"type": "user_saved", "message": user_msg.model_dump(mode="json")})

        if record.title in ("New Simulation", "Untitled Simulation", "") and cleaned:
            record.title = cleaned[:72]
            record.prompt = cleaned
            await self.db.update_simulation(record)

        srun = SimulationRunRecord(
            sim_id=sim_id,
            prompt=cleaned,
            status="running",
            active_systems=list(ctrl.active_systems),
        )
        await self.db.create_sim_run(srun)
        if emit is not None:
            await emit({"type": "run_started", "run": srun.model_dump(mode="json")})

        history = await self.db.list_sim_messages(sim_id, limit=20)
        world_digest = ctrl.format_live_state() or "(No world initialized yet.)"
        workspace_assets = [a.model_dump(mode="json") for a in list_sim_assets(sim_dir, sim_id)]
        workspace_files = list_workspace_files(sim_dir, sim_id)
        asset_summary = (
            ", ".join(
                f"{a['name']} ({a['kind']}, url={a['url']})" for a in workspace_assets[:16]
            )
            if workspace_assets
            else "None uploaded yet"
        )
        file_summary = ", ".join(f["path"] for f in workspace_files[:20]) or "sim_model.py"

        sys_prompt = (
            "You are Orriven, building and evolving an interactive local simulation studio.\n"
            "Real simulations combine MULTIPLE phenomena simultaneously (physics, chemistry, "
            "biology, contagion, ecology, social trust, economics, custom math, and local scripts). "
            "Visually, you can build 3D Three.js scenes (`view_mode='3d'`), pure 2D Canvas "
            "simulations (`view_mode='2d'` with `sim_draw_2d`), or paired 3D + 2D (`'hybrid'`).\n"
            "You can also design stylized in-simulation menus, buttons, sliders, dropdowns, "
            "toggles, metric HUDs (`sim_build_hud`), and edit local simulation code in "
            "`sim_model.py` (`on_step`, `on_action`) with `sim_write_file` / `sim_edit_file`.\n"
            "\n"
            "**Entity schemas & hierarchy:**\n"
            "Every simulation defines its own entity types via `entity_schemas`. Each kind "
            "(person, planet, cell, kingdom, atom…) has custom typed attributes "
            "(number with min/max/unit, text, boolean, enum). Entities can reference a "
            "`parent_id` for hierarchy (atoms→molecules, citizens→cities→kingdoms). "
            "Schemas are never hardcoded — the user defines what attributes matter.\n"
            "\n"
            "**Spatial scopes & dynamic environments (zero hardcode):**\n"
            "Worlds are not limited to one fixed container or scale. You can define or add "
            "layered `spatial_scopes` dynamically at any point (e.g., `molecular`, `cellular`, "
            "`organism`, `city`, `planetary`, or completely user-invented scopes). Each scope has:\n"
            "  - its own dynamic `environment` properties + typed `environment_schema` "
            "(medium, pH, oxygen, nutrients, ambient_color, etc.)\n"
            "  - its own `active_systems`, `entity_kinds`, `scale_unit`/`time_unit`, `parent_scope`\n"
            "  - its own `view` (`mode`, `ground_style`, `terrain_shape`, `background`, colors, radius)\n"
            "Switch which scope the user sees anytime via `sim_tune_systems(active_scope=...)`, "
            "and place entities in scopes via `scope_id`.\n"
            "\n"
            "**Scoped & cross-scope conditional rules:**\n"
            "Rules evaluate each tick and support:\n"
            "  - `if cond then target = expr else fallback` sugar (and `+=`, `-=`, `*=`, `/=`)\n"
            "  - `when` pre-conditions and `applies_to` kind filtering\n"
            "  - Environment mutations: `if mean_temperature > 100 then env.medium = 'steam'`\n"
            "  - Cross-scope references: `if molecular.oxygen < 0.1 then health -= 10`\n"
            "  - `in_scope` filter for entity rules or `scope` ('env' or a scope_id) for env rules\n"
            "\n"
            "**Observation lens:**\n"
            "A named focus view that filters which domains and entity kinds are actively displayed "
            "within a complex simulation.\n"
            "\n"
            "**Asset & environment authorship (`sim_author_asset`, `asset_catalog`, zero hardcode):**\n"
            "Unless the user supplies/locks specific assets, YOU own designing and evolving the visual world:\n"
            "  - Do NOT settle for plain spheres/boxes when a richer shape tells the story. Use `asset_catalog`\n"
            "    or `sim_author_asset` to craft multi-part 3D `mesh_parts` (supporting `polygon` extrusions,\n"
            "    `tube` splines, `spin_y`/`bob`/`flap_l`/`flap_r`/`pulse` animations) AND crisp 2D `vector_2d`\n"
            "    shapes, procedural `.svg` sprites (`write_svg`), downloadable `.gltf`/`.obj` models\n"
            "    (`write_gltf`/`write_obj`), or optional external PNG sprites (`generate_image` when configured).\n"
            "  - Bind assets via `asset_id` (or `model_url`/`sprite_url`) on both **entities** AND **structures**.\n"
            "  - Shape environments explicitly via `elevation_grid` heightfields, `surface_grid` region/biome colors,\n"
            "    `terrain_palette`, and polygon border zones (`zones[].points`) or curved walls/rivers (`structures[].points`).\n"
            "  - Visually evolve the simulation! When species mutate, factions conquer zones, or structures upgrade,\n"
            "    use `evolve_asset`, rules targeting `asset_id`/`color`/`scale`/`label`, or `sim_model.py` (`on_step`)\n"
            "    returning `asset_catalog`, `structures`, `zones`, `elevation_grid`, `surface_grid`, and `entities` deltas.\n"
            "  - Respect user-uploaded assets (`model_url`/`sprite_url`/`locked=True`) — never overwrite them unless asked.\n"
            "\n"
            f"Available `active_systems`: {', '.join(VALID_SYSTEMS)}.\n"
            f"Local workspace path: {sim_dir}\n"
            f"Workspace files: {file_summary}\n"
            f"Uploaded assets (usable as entity `model_url` / `sprite_url`, `draw_2d` sprites, "
            f"or HUD `icon_asset`): {asset_summary}\n"
            f"Current world state (tick={ctrl.tick}, view={ctrl.view_mode}, "
            f"systems={ctrl.active_systems}):\n{world_digest}\n\n"
            "Guidelines:\n"
            "- You can chat naturally — answer questions, explain concepts, or discuss the sim "
            "without touching it. Only use tools when the user wants to build or change something.\n"
            "- When building or updating a simulation, NEVER stop after planning intro prose "
            "(like 'Let me start by...') — emit tool calls directly.\n"
            "- Keep each tool call JSON compact (< ~3,000 tokens) so responses never truncate at "
            "max_tokens. For large/complex worlds (e.g. dozens of estates, factions, ledgers, or tables): "
            "(1) start with a lean `sim_design_world` (core terrain, key zones/landmarks, 8-12 flagship "
            "entities, `entity_schemas`, `laws`, base `parameters`); (2) write full domain datasets, "
            "hidden events, turn simulation rules (`on_step`, `on_action`), and dynamic state into "
            "`sim_model.py` via `sim_write_file`; (3) use `sim_build_hud` for menus, collapsible panels, "
            "submenus, and `table` controls; (4) run `sim_step` for initial ticks.\n"
            "- When assets (`.glb`/`.gltf`/`.obj` 3D models or `.png`/`.svg` sprites) are provided, "
            "bind their `url` onto entities, structures, 2D sprites, or HUD icons!\n"
            "- Step multiple ticks when observing evolution so metrics and animations populate.\n"
            "- Keep replies concise and grounded in observed files, ticks, and metrics."
        )

        llm_msgs: list[LLMMessage] = [LLMMessage(role="system", content=sys_prompt)]
        hist_slice = history[-10:]
        for idx, hm in enumerate(hist_slice):
            is_last_user = idx == len(hist_slice) - 1 and hm.role == "user"
            if is_last_user and image_data_urls:
                blocks: list[dict[str, Any]] = [{"type": "text", "text": hm.content}]
                for durl in image_data_urls:
                    blocks.append({"type": "image_url", "image_url": {"url": durl}})
                llm_msgs.append(LLMMessage(role=hm.role, content=blocks))
            else:
                llm_msgs.append(LLMMessage(role=hm.role, content=hm.content))

        async def _emit_step(
            step_id: str,
            kind: str,
            label: str,
            status: str = "running",
            detail: str | None = None,
        ) -> None:
            if emit is None:
                return
            payload: dict[str, Any] = {
                "type": "step",
                "step_id": step_id,
                "kind": kind,
                "label": label,
                "status": status,
            }
            if detail:
                payload["detail"] = detail
            await emit(payload)

        async def _emit_delta(delta: str) -> None:
            if emit is None or not delta:
                return
            await emit({"type": "typing_delta", "delta": delta})

        async def _on_sim_retry(info: dict[str, Any]) -> None:
            await _emit_step(
                "llm_retry",
                "thinking",
                format_retry_step_label(info),
                "running",
                detail=info.get("reason"),
            )

        def _make_prose_streamer() -> tuple[
            Callable[[str], Awaitable[None]],
            Callable[[], bool],
        ]:
            streamed = False
            blocked_json = False
            prefix_buf: list[str] = []

            async def _on_token(piece: str) -> None:
                nonlocal streamed, blocked_json
                if emit is None or blocked_json or not piece:
                    return
                if streamed:
                    await _emit_delta(piece)
                    return
                prefix_buf.append(piece)
                joined = "".join(prefix_buf)
                stripped = joined.lstrip()
                if not stripped:
                    return
                if stripped.startswith(("{", "```json")):
                    blocked_json = True
                    prefix_buf.clear()
                    return
                streamed = True
                prefix_buf.clear()
                await _emit_step("compose", "typing", "Streaming response", "running")
                await _emit_delta(joined)

            return _on_token, lambda: streamed

        def _is_unfulfilled_preamble(text: str) -> bool:
            stripped = text.strip()
            if not stripped:
                return False
            lower = stripped.lower()
            return stripped.endswith(":") or any(
                phrase in lower
                for phrase in (
                    "let me start by",
                    "let me begin by",
                    "let me design",
                    "let me build",
                    "let me create",
                    "i'll start by",
                    "i will start by",
                )
            )

        current_task = asyncio.current_task()
        if current_task is not None:
            self._active_tasks[sim_id] = current_task

        final_reply = ""
        final_streamed = False
        recovery_nudges = 0
        turn_max_tokens: int | None = None
        try:
            with llm_retry_scope(_on_sim_retry):
                for turn in range(14):
                    reason_id = f"reason_{turn}"
                    reason_label = (
                        "Reasoning about simulation design..."
                        if turn == 0
                        else f"Running simulation pass {turn}..."
                    )
                    await _emit_step(reason_id, "thinking", reason_label, "running")
                    on_step_token, was_streamed = _make_prose_streamer()
                    active_tier = "architect" if turn == 0 else "specialist"
                    try:
                        resp = await self.llm.complete(
                            llm_msgs,
                            tier=active_tier,
                            temperature=0.35,
                            max_tokens=turn_max_tokens,
                            tools=SIM_TOOLS_SCHEMA,
                            on_token=on_step_token,
                        )
                    except LLMUnavailableError as exc:
                        if turn_max_tokens is not None and exc.category == "transient":
                            turn_max_tokens = None
                            resp = await self.llm.complete(
                                llm_msgs,
                                tier=active_tier,
                                temperature=0.35,
                                tools=SIM_TOOLS_SCHEMA,
                                on_token=on_step_token,
                            )
                        else:
                            raise
                    await _emit_step(
                        reason_id,
                        "thinking",
                        "Analyzed request" if turn == 0 else f"Completed pass {turn}",
                        "done",
                    )
                    tool_calls = resp.raw_tool_calls or []
                    if not tool_calls:
                        candidate_reply = (resp.content or "").strip()
                        if resp.finish_reason == "length" and recovery_nudges < 2:
                            recovery_nudges += 1
                            profile_max = self.llm.profile_for_tier(active_tier).max_tokens
                            turn_max_tokens = max(turn_max_tokens or profile_max, 16384)
                            if was_streamed() and emit is not None:
                                await emit({"type": "typing_reset"})
                            await _emit_step(
                                f"recover_{turn}",
                                "thinking",
                                "Output truncated at token limit — switching to compact step build",
                                "running",
                            )
                            if candidate_reply:
                                llm_msgs.append(LLMMessage(role="assistant", content=candidate_reply))
                            llm_msgs.append(
                                LLMMessage(
                                    role="user",
                                    content=(
                                        "Your previous response/tool call was cut off at max_tokens "
                                        "(`finish_reason='length'`), so its incomplete tool payload was dropped. "
                                        "Keep each tool call compact (< 2,500 tokens): call `sim_design_world` with "
                                        "ONLY core terrain/zones and 8-12 flagship entities, then use separate tool calls "
                                        "for `sim_write_file` (`sim_model.py`), `sim_build_hud`, and `sim_step`."
                                    ),
                                )
                            )
                            continue
                        if (
                            not any(srun.steps)
                            and _is_unfulfilled_preamble(candidate_reply)
                            and recovery_nudges < 2
                        ):
                            recovery_nudges += 1
                            if was_streamed() and emit is not None:
                                await emit({"type": "typing_reset"})
                            llm_msgs.append(LLMMessage(role="assistant", content=candidate_reply))
                            llm_msgs.append(
                                LLMMessage(
                                    role="user",
                                    content=(
                                        "Do not stop at planning intro prose. Emit the concrete simulation "
                                        "tool calls now (`sim_design_world`, `sim_write_file`, `sim_build_hud`, `sim_step`)."
                                    ),
                                )
                            )
                            continue
                        final_reply = candidate_reply
                        final_streamed = was_streamed()
                        break

                    if was_streamed() and emit is not None:
                        await emit({"type": "typing_reset"})

                    llm_msgs.append(
                        LLMMessage(
                            role="assistant",
                            content=resp.content or "",
                            tool_calls=[
                                {
                                    "id": str(tc.get("id") or f"call_{i}"),
                                    "type": "function",
                                    "function": {
                                        "name": str(tc.get("name") or ""),
                                        "arguments": json.dumps(tc.get("arguments") or {}),
                                    },
                                }
                                for i, tc in enumerate(tool_calls)
                            ],
                        )
                    )

                    for i, tc in enumerate(tool_calls):
                        fn_name = str(tc.get("name") or "")
                        args = tc.get("arguments") or {}
                        if not isinstance(args, dict):
                            args = {}
                        sum_txt = str(
                            args.get("title") or args.get("path") or args.get("summary") or fn_name
                        )[:90]
                        step_entry = {"tool": fn_name, "summary": sum_txt}
                        srun.steps.append(step_entry)
                        tool_step_id = f"tool_{turn}_{i}"
                        await _emit_step(
                            tool_step_id,
                            "acting",
                            f"{fn_name}: {step_entry['summary']}",
                            "running",
                        )
                        try:
                            tool_out = await self._execute_sim_tool(
                                sim_id=sim_id,
                                fn_name=fn_name,
                                args=args,
                                emit=emit,
                            )
                        except Exception as exc:
                            tool_out = f"Tool error ({fn_name}): {exc}"
                        await _emit_step(
                            tool_step_id,
                            "acting",
                            f"{fn_name}: {step_entry['summary']}",
                            "done",
                        )
                        llm_msgs.append(
                            LLMMessage(
                                role="tool",
                                tool_call_id=str(tc.get("id") or f"call_{i}"),
                                name=fn_name,
                                content=tool_out,
                            )
                        )
                        srun.active_systems = list(ctrl.active_systems)
                        await self.db.update_sim_run(srun)

            if not final_reply:
                # Only produce a sim-update summary if tools were actually called.
                if any(srun.steps):
                    final_reply = (
                        f"Simulation updated (**{ctrl.view_mode.upper()}**, **Tick {ctrl.tick}**) "
                        f"across `{', '.join(ctrl.active_systems)}`."
                    )
                else:
                    final_reply = "(No response generated.)"

            if emit is not None and final_reply and not final_streamed:
                await _emit_step("compose", "typing", "Streaming response", "running")
                words = final_reply.split(" ")
                step_size = max(1, (len(words) + 9) // 10)
                for idx in range(0, len(words), step_size):
                    piece = " ".join(words[idx : idx + step_size])
                    prefix = "" if idx == 0 else " "
                    await _emit_delta(prefix + piece)
                    await asyncio.sleep(0.008)
            await _emit_step("compose", "typing", "Response ready", "done")

            srun.status = "completed"
            srun.active_systems = list(ctrl.active_systems)
            srun.summary = final_reply[:200]
            srun.finished_at = utc_now()
            await self.db.update_sim_run(srun)

            assistant_msg = SimulationMessageRecord(
                sim_id=sim_id,
                sim_run_id=srun.sim_run_id,
                role="assistant",
                content=final_reply,
            )
            await self.db.add_sim_message(assistant_msg)
            detail = await self.sim_manager.get_simulation_detail(sim_id)
            done_payload = {
                "type": "done",
                "message": assistant_msg.model_dump(mode="json"),
                "run": srun.model_dump(mode="json"),
                **(detail or {}),
            }
            if emit is not None:
                await emit(done_payload)
            return done_payload
        except asyncio.CancelledError:
            srun.status = "cancelled"
            srun.finished_at = utc_now()
            await self.db.update_sim_run(srun)
            if emit is not None:
                await emit({"type": "done", "run": srun.model_dump(mode="json")})
            raise
        except Exception as exc:
            srun.status = "failed"
            srun.summary = str(exc)[:200]
            srun.finished_at = utc_now()
            await self.db.update_sim_run(srun)
            err_payload = {"type": "error", "detail": str(exc)}
            if emit is not None:
                await emit(err_payload)
            return err_payload
        finally:
            self._active_tasks.pop(sim_id, None)
