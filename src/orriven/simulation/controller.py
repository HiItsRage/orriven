"""3D environment builder and multi-agent spatial simulation state controller."""

from __future__ import annotations

import contextlib
import copy
import math
from pathlib import Path
from typing import Any

import numpy as np

from orriven.simulation.assets import (
    clone_and_mutate_asset,
    normalize_asset_catalog,
    normalize_elevation_grid,
    normalize_mesh_parts,
    normalize_surface_grid,
    normalize_terrain_palette,
    normalize_vector_2d,
    sanitize_asset_id,
)
from orriven.simulation.engine import (
    SimulationKernel,
    build_parameter_manifest,
    sample_terrain_y,
)
from orriven.simulation.profiles import (
    _BIOME_PRESETS,
    _VOLUMETRIC_GROUND_STYLES,
    _VOLUMETRIC_SCALES,
    VALID_BIOMES,
    VALID_GROUND_STYLES,
    VALID_INTERACTION_KINDS,
    VALID_MODES,
    VALID_SCALES,
    VALID_TERRAIN_SHAPES,
    ActorBehavior,
    BiomeKind,
    GroundStyle,
    OrrivenMotionMode,
    SimulationMode,
    SimulationScale,
    TerrainShape,
    resolve_active_systems,
)
from orriven.simulation.schema import (
    apply_env_schema_dict,
    apply_schema_to_entity,
    apply_scope_env_schema,
    normalize_entity_schemas,
    normalize_env_schema,
    normalize_kind_key,
    normalize_observation_lens,
    normalize_spatial_scope,
    normalize_spatial_scopes,
    resolve_entity_scope_id,
    sanitize_entity_state,
    sanitize_env_state,
    sanitize_kind_name,
    sanitize_scope_id,
)
from orriven.simulation.workspace import has_custom_sim_model, run_sim_model_hook

__all__ = [
    "SimulationController",
]


def _clamp_coord(val: Any, limit: float) -> float:
    try:
        return round(max(-limit, min(limit, float(val))), 3)
    except (TypeError, ValueError):
        return 0.0


def _normalize_view_mode(raw: Any) -> str:
    val = str(raw or "3d").strip().lower()
    if val in ("2d", "3d", "hybrid"):
        return val
    if val in ("2d+3d", "3d+2d", "both", "split"):
        return "hybrid"
    return "3d"


def _apply_asset_refs(dst: dict[str, Any], src: dict[str, Any]) -> None:
    if "asset_id" in src:
        raw_aid = src.get("asset_id")
        if isinstance(raw_aid, str) and raw_aid.strip():
            with contextlib.suppress(ValueError):
                dst["asset_id"] = sanitize_asset_id(raw_aid)
        elif raw_aid is None or raw_aid == "":
            dst.pop("asset_id", None)
    for key in ("asset", "model_url", "sprite_url", "texture_url"):
        val = src.get(key)
        if isinstance(val, str) and val.strip():
            s_val = val.strip()[:240]
            if not s_val.lower().startswith(("javascript:", "vbscript:")):
                dst[key] = s_val
    if "mesh_parts" in src and isinstance(src.get("mesh_parts"), list):
        parts = normalize_mesh_parts(src["mesh_parts"])
        if parts:
            dst["mesh_parts"] = parts
    if "vector_2d" in src and isinstance(src.get("vector_2d"), list):
        vecs = normalize_vector_2d(src["vector_2d"])
        if vecs:
            dst["vector_2d"] = vecs
    if isinstance(src.get("locked"), bool):
        dst["locked"] = src["locked"]


def _sanitize_draw_2d(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    allowed_types = {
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
    }
    for item in raw[:240]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or item.get("kind") or "circle").strip().lower()
        if kind not in allowed_types:
            continue
        cleaned: dict[str, Any] = {"type": kind}
        for k, v in item.items():
            if k in ("type", "kind"):
                continue
            if (
                isinstance(v, (int, float, str, bool))
                or v is None
                or (isinstance(v, list) and len(v) <= 256)
            ):
                cleaned[str(k)[:32]] = v
        out.append(cleaned)
    return out


def _sanitize_custom_hud(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    if isinstance(raw.get("theme"), dict):
        out["theme"] = {
            str(k)[:32]: v
            for k, v in raw["theme"].items()
            if isinstance(v, (str, bool, int, float))
        }
    if isinstance(raw.get("chrome"), dict):
        out["chrome"] = {
            str(k)[:32]: v
            for k, v in raw["chrome"].items()
            if isinstance(v, (str, bool, int, float))
        }
    if isinstance(raw.get("panels"), list):
        panels: list[dict[str, Any]] = []
        for idx, p in enumerate(raw["panels"][:12]):
            if not isinstance(p, dict):
                continue
            panel = copy.deepcopy(p)
            panel.setdefault("id", f"panel_{idx + 1}")
            panel.setdefault("title", f"Panel {idx + 1}")
            panel.setdefault("anchor", "top-right")
            if isinstance(panel.get("controls"), list):
                panel["controls"] = panel["controls"][:24]
            panels.append(panel)
        out["panels"] = panels
    return out


def _normalize_biome(raw: Any) -> BiomeKind:
    cand = str(raw or "research_lab").strip().lower().replace("-", "_").replace(" ", "_")
    if cand in VALID_BIOMES:
        return cand  # type: ignore[return-value]
    return "custom"


def _normalize_ground_style(raw: Any, biome: BiomeKind, water_surround: bool) -> GroundStyle:
    cand = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if cand in VALID_GROUND_STYLES:
        return cand  # type: ignore[return-value]
    if biome == "island" or water_surround:
        return "ocean_island"
    if biome == "orbital_space":
        return "space_void"
    if biome == "urban_grid":
        return "urban_pavement"
    if biome in ("research_lab", "warehouse_swarm", "cyber_network"):
        return "grid_floor"
    return "terrain"


def _normalize_terrain_shape(raw: Any, ground_style: GroundStyle) -> TerrainShape:
    cand = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if cand in VALID_TERRAIN_SHAPES:
        return cand  # type: ignore[return-value]
    if ground_style in ("space_void", "quantum_field"):
        return "sphere"
    if ground_style in ("grid_floor", "urban_pavement", "reaction_vessel"):
        return "rectangle"
    return "circle"


def _normalize_scale(
    raw: Any, ground_style: GroundStyle, biome: BiomeKind
) -> SimulationScale:
    cand = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if cand in VALID_SCALES:
        return cand  # type: ignore[return-value]
    if ground_style == "quantum_field":
        return "atomic"
    if ground_style == "reaction_vessel":
        return "molecular"
    if ground_style == "space_void" or biome == "orbital_space":
        return "planetary"
    return "human_scale"


def _normalize_mode(
    raw: Any, biome: BiomeKind, ground_style: GroundStyle
) -> SimulationMode:
    cand = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if cand in VALID_MODES:
        return cand  # type: ignore[return-value]
    if ground_style == "reaction_vessel":
        return "chemistry"
    if ground_style in ("quantum_field", "space_void") or biome == "orbital_space":
        return "physics"
    if biome == "ecosystem":
        return "ecological"
    return "observational"


def _infer_default_actor_kind(
    ground_style: GroundStyle, biome: BiomeKind, mode: SimulationMode
) -> str:
    if ground_style == "quantum_field":
        return "atom"
    if ground_style == "reaction_vessel" or mode == "chemistry":
        return "molecule"
    if ground_style == "water_basin" or mode == "biological":
        return "cell"
    if ground_style == "space_void" or biome == "orbital_space":
        return "starship"
    if biome == "ecosystem" or mode == "ecological":
        return "animal"
    if biome in ("island", "urban_grid") or mode in ("social", "observational"):
        return "humanoid"
    if biome == "warehouse_swarm":
        return "rover"
    return "humanoid" if mode == "fictional" else "drone"


def _normalize_laws(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw[:10]:
        text = str(item or "").strip()[:48]
        if text:
            out.append(text)
    return out


class SimulationController:
    """Tracks per-Run 3D worlds, incremental merges, actor states, findings, and sim ticks."""

    def __init__(self) -> None:
        self.environment: dict[str, Any] | None = None
        self.tick: int = 0
        self.zones_by_key: dict[str, tuple[float, float, float]] = {}
        self.scene_rx: float = 6.5
        self.scene_ry: float = 4.0
        self.scene_rz: float = 6.5
        self.volumetric: bool = False
        self.world_half_x: float = 6.5
        self.world_half_z: float = 6.5
        self.step_count: int = 0
        self.actor_states: dict[str, dict[str, Any]] = {}
        self.actor_vitals: dict[str, dict[str, Any]] = {}
        self.entity_states: dict[str, dict[str, Any]] = {}
        self.findings_log: list[dict[str, Any]] = []
        self.last_metrics: dict[str, Any] = {}
        self.active_systems: list[str] = ["scalar_field"]
        self.last_step_summary: str = ""
        self.kernel: SimulationKernel = SimulationKernel(seed=42)
        self.parameters: dict[str, float] = {}
        self.param_specs: list[dict[str, Any]] = []
        self.terrain_seed: int = 42
        self.terrain_roughness: float = 0.32
        self.custom_rules: list[dict[str, Any]] = []
        self.entity_schemas: dict[str, dict[str, Any]] = {}
        self.observation_lens: dict[str, Any] = {}
        self.spatial_scopes: dict[str, dict[str, Any]] = {}
        self.active_scope: str | None = None
        self.environment_schema: dict[str, dict[str, Any]] = {}
        self.environment_state: dict[str, Any] = {}
        self.asset_catalog: dict[str, dict[str, Any]] = {}
        self.elevation_grid: list[list[float]] | None = None
        self.surface_grid: list[list[str]] | None = None
        self.terrain_palette: list[str] | None = None
        self.checkpoints: dict[int, dict[str, Any]] = {}
        self.workspace_dir: Path | None = None
        self.view_mode: str = "3d"
        self.draw_2d: list[dict[str, Any]] = []
        self.custom_hud: dict[str, Any] = {}
        self.custom_data: dict[str, Any] = {}

    def simulation_summary_metrics(self) -> dict[str, Any]:
        """Return objective richness metrics used for simulation evaluation and diagnostics."""
        kinds = [str(f.get("kind") or "finding") for f in self.findings_log]
        return {
            "has_environment": self.has_environment,
            "tick": self.tick,
            "step_count": self.step_count,
            "actor_count": len(self.actor_states),
            "entity_count": len(self.entity_states),
            "scope_count": len(self.spatial_scopes),
            "active_scope": self.active_scope,
            "finding_count": len(self.findings_log),
            "thinking_count": sum(1 for k in kinds if k == "thinking"),
            "behavior_count": sum(1 for k in kinds if k == "behavior"),
            "discovery_count": sum(1 for k in kinds if k in ("finding", "hypothesis")),
            "metric_keys": sorted(self.last_metrics.keys()),
        }

    def _normalize_entity_record(
        self,
        raw_ent: dict[str, Any],
        *,
        default_id: str,
        default_kind: str,
        default_color: str,
        default_scale: float = 0.85,
        default_y: float | None = None,
    ) -> dict[str, Any]:
        eid = str(raw_ent.get("id") or default_id)[:40]
        ex, ez = self._map_xz(raw_ent.get("x"), raw_ent.get("z"), 0.0, 0.0, margin=0.92)
        y_fb = (0.1 if not self.volumetric else 0.0) if default_y is None else default_y
        ey = self._clamp_y(raw_ent.get("y"), y_fb)
        ent_dict: dict[str, Any] = {
            "id": eid,
            "kind": sanitize_kind_name(raw_ent.get("kind") or default_kind or "entity"),
            "label": str(raw_ent.get("label") or eid)[:48],
            "x": ex,
            "y": ey,
            "z": ez,
            "vx": round(float(raw_ent.get("vx") or 0.0), 4),
            "vy": round(float(raw_ent.get("vy") or 0.0), 4),
            "vz": round(float(raw_ent.get("vz") or 0.0), 4),
            "mass": max(0.05, float(raw_ent.get("mass") or 1.0)),
            "charge": float(raw_ent.get("charge") or 0.0),
            "color": str(raw_ent.get("color") or default_color),
            "scale": max(0.15, min(5.0, float(raw_ent.get("scale") or default_scale))),
            "state": sanitize_entity_state(raw_ent.get("state") or {}),
        }
        if isinstance(raw_ent.get("parent_id"), str) and raw_ent["parent_id"].strip():
            ent_dict["parent_id"] = raw_ent["parent_id"].strip()[:40]
        if isinstance(raw_ent.get("rotation_y"), (int, float)) and math.isfinite(float(raw_ent["rotation_y"])):
            ent_dict["rotation_y"] = round(float(raw_ent["rotation_y"]), 4)
        raw_sid = raw_ent.get("scope_id")
        if isinstance(raw_sid, str) and raw_sid.strip():
            with contextlib.suppress(ValueError):
                ent_dict["scope_id"] = sanitize_scope_id(raw_sid)
        elif self.spatial_scopes:
            resolved_sid = resolve_entity_scope_id(ent_dict, self.spatial_scopes, self.active_scope)
            if resolved_sid:
                ent_dict["scope_id"] = resolved_sid
        _apply_asset_refs(ent_dict, raw_ent)
        apply_schema_to_entity(ent_dict, self.entity_schemas)
        return ent_dict

    def _sync_volumetric_flags(self, env: dict[str, Any]) -> None:
        self.volumetric = (
            env.get("ground_style") in _VOLUMETRIC_GROUND_STYLES
            or env.get("terrain_shape") == "sphere"
            or env.get("scale") in _VOLUMETRIC_SCALES
        )
        self.scene_ry = (
            round(max(4.5, min(9.5, max(self.scene_rx, self.scene_rz) * 0.85)), 2)
            if self.volumetric
            else 5.0
        )

    def _apply_active_scope_to_env(
        self,
        env: dict[str, Any],
        *,
        explicit_keys: set[str] | None = None,
        apply_scope_systems: bool = True,
    ) -> None:
        """Apply active spatial scope view/state/schema (or single-scope env_state) onto `env`."""
        explicit = explicit_keys or set()
        if self.spatial_scopes:
            if not self.active_scope or self.active_scope not in self.spatial_scopes:
                self.active_scope = next(iter(self.spatial_scopes))
            sc = self.spatial_scopes[self.active_scope]
            apply_scope_env_schema(sc)
            view = sc.get("view") or {}
            if view.get("mode") and "view_mode" not in explicit:
                self.view_mode = _normalize_view_mode(view["mode"])
                env["view_mode"] = self.view_mode
            if view.get("biome") and "biome" not in explicit:
                env["biome"] = _normalize_biome(view["biome"])
            cur_biome = _normalize_biome(env.get("biome"))
            if "water_surround" in view and "water_surround" not in explicit:
                env["water_surround"] = bool(view["water_surround"])
            if view.get("ground_style") and "ground_style" not in explicit:
                env["ground_style"] = _normalize_ground_style(
                    view["ground_style"], cur_biome, bool(env.get("water_surround"))
                )
            if view.get("terrain_shape") and "terrain_shape" not in explicit:
                env["terrain_shape"] = _normalize_terrain_shape(
                    view["terrain_shape"], env.get("ground_style", "terrain")
                )
            if view.get("scale") and "scale" not in explicit:
                env["scale"] = _normalize_scale(
                    view["scale"], env.get("ground_style", "terrain"), cur_biome
                )
            for ck in ("background", "ambient_color", "accent_color", "ground_color"):
                if view.get(ck) and ck not in explicit:
                    env[ck] = str(view[ck])[:32]
            if isinstance(view.get("terrain_roughness"), (int, float)) and "terrain_roughness" not in explicit:
                self.terrain_roughness = max(0.0, min(1.0, float(view["terrain_roughness"])))
                env["terrain_roughness"] = self.terrain_roughness
            if isinstance(view.get("floor_radius"), (int, float)) and "floor_radius" not in explicit:
                fr = max(1.0, min(50.0, float(view["floor_radius"])))
                env["floor_radius"] = fr
                env["scene_rx"] = fr
                env["scene_rz"] = fr
                self.scene_rx = fr
                self.scene_rz = fr
                self.world_half_x = fr
                self.world_half_z = fr
            self._sync_volumetric_flags(env)

            if apply_scope_systems and sc.get("active_systems") and "active_systems" not in explicit:
                self.active_systems = resolve_active_systems(
                    mode=str(env.get("simulation_mode") or "observational"),
                    scale=str(env.get("scale") or "human_scale"),
                    laws=list(env.get("laws") or []),
                    explicit_systems=list(sc["active_systems"]),
                )
                env["active_systems"] = list(self.active_systems)

            env["active_scope"] = self.active_scope
            env["spatial_scopes"] = copy.deepcopy(self.spatial_scopes)
            env["environment_state"] = copy.deepcopy(sc.get("environment") or {})
            env["environment_schema"] = copy.deepcopy(sc.get("environment_schema") or {})
        else:
            self.active_scope = None
            env.pop("active_scope", None)
            env.pop("spatial_scopes", None)
            apply_env_schema_dict(self.environment_state, self.environment_schema)
            if self.environment_state:
                env["environment_state"] = copy.deepcopy(self.environment_state)
            else:
                env.pop("environment_state", None)
            if self.environment_schema:
                env["environment_schema"] = copy.deepcopy(self.environment_schema)
            else:
                env.pop("environment_schema", None)

    def _apply_env_step_updates(self, k_res: dict[str, Any]) -> dict[str, Any]:
        """Apply any rule-driven environment state / visual patches from a kernel step."""
        step_env_fields: dict[str, Any] = {}
        env_patch = k_res.get("env_patch")
        if isinstance(env_patch, dict) and env_patch:
            step_env_fields["environment_patch"] = copy.deepcopy(env_patch)
            if self.environment is not None:
                for pk, pv in env_patch.items():
                    if pk == "view_mode":
                        self.view_mode = _normalize_view_mode(pv)
                        self.environment["view_mode"] = self.view_mode
                    elif pk == "terrain_roughness" and isinstance(pv, (int, float)):
                        self.terrain_roughness = max(0.0, min(1.0, float(pv)))
                        self.environment["terrain_roughness"] = self.terrain_roughness
                    else:
                        self.environment[pk] = pv
                self._sync_volumetric_flags(self.environment)

        spawned_scopes = k_res.get("spawned_scopes")
        if isinstance(spawned_scopes, dict) and spawned_scopes:
            for sid, sc_raw in spawned_scopes.items():
                if sid not in self.spatial_scopes and isinstance(sc_raw, dict):
                    with contextlib.suppress(ValueError):
                        norm_sc = normalize_spatial_scope(sc_raw, key_hint=sid)
                        self.spatial_scopes[norm_sc["scope_id"]] = norm_sc
            step_env_fields["spatial_scopes"] = copy.deepcopy(self.spatial_scopes)
            if self.environment is not None:
                self.environment["spatial_scopes"] = copy.deepcopy(self.spatial_scopes)
                if not self.active_scope and self.spatial_scopes:
                    self.active_scope = next(iter(self.spatial_scopes))
                    self.environment["active_scope"] = self.active_scope

        scope_envs = k_res.get("scope_environments")
        if isinstance(scope_envs, dict) and scope_envs:
            for sid, senv in scope_envs.items():
                if sid in self.spatial_scopes and isinstance(senv, dict):
                    self.spatial_scopes[sid]["environment"] = copy.deepcopy(senv)
            step_env_fields["scope_environments"] = copy.deepcopy(scope_envs)
            if self.environment is not None:
                self.environment["spatial_scopes"] = copy.deepcopy(self.spatial_scopes)
                if self.active_scope and self.active_scope in self.spatial_scopes:
                    act_env = copy.deepcopy(
                        self.spatial_scopes[self.active_scope].get("environment") or {}
                    )
                    self.environment["environment_state"] = act_env
                    step_env_fields["environment_state"] = act_env

        env_state = k_res.get("environment_state")
        if isinstance(env_state, dict) and env_state and not self.spatial_scopes:
            self.environment_state = copy.deepcopy(env_state)
            step_env_fields["environment_state"] = copy.deepcopy(env_state)
            if self.environment is not None:
                self.environment["environment_state"] = copy.deepcopy(env_state)
        return step_env_fields

    def _apply_script_delta(
        self,
        delta: dict[str, Any],
        *,
        metrics: dict[str, Any],
    ) -> dict[str, Any]:
        """Apply partial/full visual, entity, asset, border, structure, or terrain mutations from scripts."""
        step_patch: dict[str, Any] = {}
        accent = str((self.environment or {}).get("accent_color") or "#2ec4b6")

        if isinstance(delta.get("parameters"), dict):
            for pk, pv in delta["parameters"].items():
                if isinstance(pv, (int, float)):
                    self.parameters[str(pk)[:32]] = round(float(pv), 4)
            if self.environment is not None:
                self.environment["parameters"] = dict(self.parameters)

        if delta.get("asset_catalog") is not None or delta.get("remove_asset_ids"):
            merged_cat = copy.deepcopy(self.asset_catalog)
            if delta.get("asset_catalog") is not None:
                merged_cat.update(normalize_asset_catalog(delta["asset_catalog"]))
            for raid in delta.get("remove_asset_ids") or []:
                with contextlib.suppress(ValueError):
                    merged_cat.pop(sanitize_asset_id(raid), None)
            self.asset_catalog = merged_cat
            if self.environment is not None:
                self.environment["asset_catalog"] = copy.deepcopy(self.asset_catalog)
            step_patch["asset_catalog"] = copy.deepcopy(self.asset_catalog)

        if delta.get("elevation_grid") is not None:
            egrid = normalize_elevation_grid(delta["elevation_grid"])
            if egrid is not None:
                self.elevation_grid = egrid
                if self.environment is not None:
                    self.environment["elevation_grid"] = copy.deepcopy(egrid)
                step_patch["elevation_grid"] = copy.deepcopy(egrid)

        if delta.get("surface_grid") is not None:
            sgrid = normalize_surface_grid(delta["surface_grid"])
            if sgrid is not None:
                self.surface_grid = sgrid
                if self.environment is not None:
                    self.environment["surface_grid"] = copy.deepcopy(sgrid)
                step_patch["surface_grid"] = copy.deepcopy(sgrid)

        if delta.get("terrain_palette") is not None:
            tpal = normalize_terrain_palette(delta["terrain_palette"])
            if tpal is not None:
                self.terrain_palette = tpal
                if self.environment is not None:
                    self.environment["terrain_palette"] = list(tpal)
                step_patch["terrain_palette"] = list(tpal)

        if (
            isinstance(delta.get("structures"), list)
            or isinstance(delta.get("upsert_structures"), list)
            or delta.get("remove_structure_ids")
        ):
            if isinstance(delta.get("structures"), list):
                next_structs = [
                    self._normalize_structure(st, idx, accent)
                    for idx, st in enumerate(delta["structures"][:64])
                    if isinstance(st, dict)
                ]
            else:
                rm_s = {str(x) for x in (delta.get("remove_structure_ids") or [])}
                s_map = {
                    str(s["id"]): dict(s)
                    for s in ((self.environment or {}).get("structures") or [])
                    if isinstance(s, dict) and str(s.get("id")) not in rm_s
                }
                for idx, st in enumerate(delta.get("upsert_structures") or []):
                    if isinstance(st, dict):
                        ns = self._normalize_structure(st, len(s_map) + idx, accent)
                        s_map[ns["id"]] = ns
                next_structs = list(s_map.values())[:64]
            if self.environment is not None:
                self.environment["structures"] = next_structs
            step_patch["structures"] = copy.deepcopy(next_structs)

        if (
            isinstance(delta.get("zones"), list)
            or isinstance(delta.get("upsert_zones"), list)
            or delta.get("remove_zone_ids")
        ):
            if isinstance(delta.get("zones"), list):
                next_zones = [
                    self._normalize_zone(z, idx, accent)
                    for idx, z in enumerate(delta["zones"][:24])
                    if isinstance(z, dict)
                ]
            else:
                rm_z = {str(x) for x in (delta.get("remove_zone_ids") or [])}
                z_map = {
                    str(z["id"]): dict(z)
                    for z in ((self.environment or {}).get("zones") or [])
                    if isinstance(z, dict) and str(z.get("id")) not in rm_z
                }
                for idx, z in enumerate(delta.get("upsert_zones") or []):
                    if isinstance(z, dict):
                        nz = self._normalize_zone(z, len(z_map) + idx, accent)
                        z_map[nz["id"]] = nz
                next_zones = list(z_map.values())[:24]
            self._index_zones(next_zones)
            if self.environment is not None:
                self.environment["zones"] = next_zones
            step_patch["zones"] = copy.deepcopy(next_zones)

        if isinstance(delta.get("entities"), list):
            updated_ents: dict[str, dict[str, Any]] = {}
            for raw_e in delta["entities"][:200]:
                if isinstance(raw_e, dict) and raw_e.get("id"):
                    norm_e = self._normalize_entity_record(
                        raw_e,
                        default_id=str(raw_e["id"]),
                        default_kind=str((self.environment or {}).get("default_actor_kind") or "entity"),
                        default_color=accent,
                    )
                    updated_ents[norm_e["id"]] = norm_e
            if updated_ents:
                self.entity_states = updated_ents

        if isinstance(delta.get("metrics"), dict):
            for mk, mv in delta["metrics"].items():
                if isinstance(mv, (int, float, str, bool)):
                    metrics[str(mk)[:32]] = mv

        if isinstance(delta.get("draw_2d"), list):
            self.draw_2d = _sanitize_draw_2d(delta["draw_2d"])
            if self.environment is not None:
                self.environment["draw_2d"] = list(self.draw_2d)

        if isinstance(delta.get("custom_hud"), dict) and self.environment is not None:
            self.custom_hud = _sanitize_custom_hud(delta["custom_hud"])
            self.environment["custom_hud"] = copy.deepcopy(self.custom_hud)

        if isinstance(delta.get("custom_data"), dict):
            self.custom_data = dict(delta["custom_data"])

        if isinstance(delta.get("environment_patch"), dict) and self.environment is not None:
            ep = delta["environment_patch"]
            clean_ep: dict[str, Any] = {}
            for k, v in ep.items():
                if k in ("ground_color", "accent_color", "ambient_color", "background") and isinstance(v, str):
                    clean_ep[k] = v[:32]
                    self.environment[k] = clean_ep[k]
            if clean_ep:
                step_patch["environment_patch"] = clean_ep

        return step_patch

    def _clamp_y(self, raw_y: Any, default_y: float = 0.0) -> float:
        try:
            val = float(raw_y) if raw_y is not None else default_y
        except (TypeError, ValueError):
            val = default_y
        bound = self.scene_ry if self.volumetric else 5.0
        if self.volumetric and abs(val) > self.scene_ry * 1.1:
            scale_ref = max(1.0, self.world_half_x, self.world_half_z)
            if scale_ref > self.scene_ry:
                val = val * (self.scene_ry / scale_ref)
        return _clamp_coord(val, bound)

    @property
    def has_environment(self) -> bool:
        """Return True once a 3D simulation world has been initialized for this run."""
        return self.environment is not None

    def _compute_scene_bounds(
        self,
        args: dict[str, Any],
        preset: dict[str, Any],
    ) -> tuple[float, float, float, float | None, float | None, str | None]:
        raw_w = args.get("width")
        raw_d = args.get("depth") if args.get("depth") is not None else args.get("length")
        world_w: float | None = None
        world_d: float | None = None
        try:
            if raw_w is not None and float(raw_w) > 0:
                world_w = float(raw_w)
            if raw_d is not None and float(raw_d) > 0:
                world_d = float(raw_d)
        except (TypeError, ValueError):
            world_w = None
            world_d = None

        if world_w is not None and world_d is None:
            world_d = world_w
        elif world_d is not None and world_w is None:
            world_w = world_d

        raw_radius = args.get("floor_radius") or preset.get("floor_radius") or 6.8
        try:
            base_radius = max(4.2, min(14.0, float(raw_radius)))
        except (TypeError, ValueError):
            base_radius = 6.8

        if world_w is not None and world_d is not None:
            ratio = max(0.45, min(2.2, world_w / max(0.1, world_d)))
            major = min(11.0, max(6.4, max(world_w, world_d) / 2.0))
            if ratio >= 1.0:
                scene_rx = round(major, 2)
                scene_rz = round(major / ratio, 2)
            else:
                scene_rz = round(major, 2)
                scene_rx = round(major * ratio, 2)
            floor_radius = round(max(scene_rx, scene_rz), 2)
            self.world_half_x = max(1.0, world_w / 2.0)
            self.world_half_z = max(1.0, world_d / 2.0)
            dim_label = str(
                args.get("dimensions_label")
                or f"{world_w:g}m × {world_d:g}m"
            )[:40]
        else:
            scene_rx = base_radius
            scene_rz = base_radius
            floor_radius = base_radius
            self.world_half_x = base_radius
            self.world_half_z = base_radius
            dim_label = str(args.get("dimensions_label") or "")[:40] or None

        self.scene_rx = scene_rx
        self.scene_rz = scene_rz
        return floor_radius, scene_rx, scene_rz, world_w, world_d, dim_label

    def _map_xz(
        self,
        raw_x: Any,
        raw_z: Any,
        default_x: float = 0.0,
        default_z: float = 0.0,
        margin: float = 0.88,
    ) -> tuple[float, float]:
        try:
            x = float(raw_x) if raw_x is not None else default_x
        except (TypeError, ValueError):
            x = default_x
        try:
            z = float(raw_z) if raw_z is not None else default_z
        except (TypeError, ValueError):
            z = default_z
        if (abs(x) > self.scene_rx * 1.1 and self.world_half_x > self.scene_rx) or (
            abs(z) > self.scene_rz * 1.1 and self.world_half_z > self.scene_rz
        ):
            x = x * (self.scene_rx / max(1.0, self.world_half_x))
            z = z * (self.scene_rz / max(1.0, self.world_half_z))
        return _clamp_coord(x, self.scene_rx * margin), _clamp_coord(z, self.scene_rz * margin)

    def _normalize_zone(
        self, z: dict[str, Any], idx: int, accent_color: str
    ) -> dict[str, Any]:
        zid = str(z.get("id") or f"zone_{idx + 1}")
        zlabel = str(z.get("label") or zid)[:60]
        zx, zz = self._map_xz(
            z.get("x"), z.get("z"), math.cos(idx) * 3.0, math.sin(idx) * 3.0, margin=0.86
        )
        zy = self._clamp_y(z.get("y"), 0.0)
        zrad = max(0.5, min(6.0, float(z.get("radius") or 1.35)))
        zcolor = str(z.get("color") or accent_color)
        out: dict[str, Any] = {
            "id": zid,
            "label": zlabel,
            "x": zx,
            "y": zy,
            "z": zz,
            "radius": round(zrad, 2),
            "color": zcolor,
        }
        if isinstance(z.get("points"), list) and len(z["points"]) >= 3:
            poly: list[list[float]] = []
            for pt in z["points"][:48]:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    px, pz = self._map_xz(pt[0], pt[1], zx, zz, margin=0.96)
                    poly.append([px, pz])
            if len(poly) >= 3:
                out["points"] = poly
        if isinstance(z.get("fill_opacity"), (int, float)):
            out["fill_opacity"] = round(max(0.0, min(0.95, float(z["fill_opacity"]))), 3)
        if isinstance(z.get("border_width"), (int, float)):
            out["border_width"] = round(max(0.5, min(8.0, float(z["border_width"]))), 2)
        if z.get("border_style") in ("solid", "dashed"):
            out["border_style"] = str(z["border_style"])
        if isinstance(z.get("height"), (int, float)):
            out["height"] = round(max(0.0, min(3.0, float(z["height"]))), 3)
        if isinstance(z.get("locked"), bool):
            out["locked"] = z["locked"]
        return out

    def _normalize_structure(
        self, st: dict[str, Any], idx: int, accent_color: str
    ) -> dict[str, Any]:
        sid = str(st.get("id") or f"prop_{idx + 1}")
        shape = str(st.get("shape") or st.get("kind") or "box").strip().lower()
        sx, sz = self._map_xz(st.get("x"), st.get("z"), 0.0, 0.0, margin=0.90)
        sy = self._clamp_y(st.get("y"), 0.0)
        scale_val = st.get("scale", 1.0)
        scale = (
            max(0.2, min(5.0, float(scale_val)))
            if isinstance(scale_val, (int, float))
            else 1.0
        )
        out: dict[str, Any] = {
            "id": sid,
            "shape": shape,
            "label": str(st.get("label") or "")[:60],
            "x": sx,
            "y": sy,
            "z": sz,
            "scale": round(scale, 2),
            "color": str(st.get("color") or accent_color),
            "rotation_y": float(st.get("rotation_y") or 0.0),
            "animate": str(st.get("animate") or "none"),
        }
        if st.get("end_x") is not None and st.get("end_z") is not None:
            ex, ez = self._map_xz(st["end_x"], st["end_z"], sx, sz, margin=0.92)
            out["end_x"] = ex
            out["end_z"] = ez
        if isinstance(st.get("points"), list) and len(st["points"]) >= 2:
            pts_out: list[list[float]] = []
            for pt in st["points"][:48]:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    if len(pt) >= 3:
                        px, pz = self._map_xz(pt[0], pt[2], sx, sz, margin=0.96)
                        pts_out.append([px, self._clamp_y(pt[1], sy), pz])
                    else:
                        px, pz = self._map_xz(pt[0], pt[1], sx, sz, margin=0.96)
                        pts_out.append([px, pz])
            if len(pts_out) >= 2:
                out["points"] = pts_out
        for dim_key in ("width", "height", "depth", "extrude_height", "opacity"):
            if isinstance(st.get(dim_key), (int, float)) and float(st[dim_key]) > 0:
                hi = 1.0 if dim_key == "opacity" else 14.0
                out[dim_key] = round(min(hi, float(st[dim_key])), 3)
        _apply_asset_refs(out, st)
        return out

    def _index_zones(self, zones: list[dict[str, Any]]) -> None:
        self.zones_by_key.clear()
        for entry in zones:
            coords = (float(entry["x"]), float(entry["y"]), float(entry["z"]))
            self.zones_by_key[str(entry["id"]).lower()] = coords
            self.zones_by_key[str(entry["label"]).lower()] = coords

    def build_environment_event(
        self,
        args: dict[str, Any],
        *,
        source_id: str = "orriven",
        actor_name: str = "Orriven",
    ) -> tuple[str, str, dict[str, Any]]:
        """Validate and merge biome presets with explicit dimensions, zones, and props."""
        if str(args.get("mode") or "").lower().strip() == "merge" and self.environment is not None:
            return self.build_update_environment_event(
                args, source_id=source_id, actor_name=actor_name
            )

        biome = _normalize_biome(args.get("biome"))
        preset = _BIOME_PRESETS.get(biome, _BIOME_PRESETS["research_lab"])
        floor_radius, scene_rx, scene_rz, world_w, world_d, dim_label = (
            self._compute_scene_bounds(args, preset)
        )

        title = str(args.get("title") or preset.get("title") or "3D Simulation Arena")[:100]
        description = str(args.get("description") or "")[:300]
        accent_color = str(args.get("accent_color") or preset.get("accent_color") or "#2ec4b6")
        ambient_color = str(args.get("ambient_color") or preset.get("ambient_color") or "#0f1722")
        water_surround = bool(
            args.get("water_surround")
            if args.get("water_surround") is not None
            else preset.get("water_surround", biome == "island")
        )
        ground_style = _normalize_ground_style(
            args.get("ground_style"), biome, water_surround
        )
        terrain_shape = _normalize_terrain_shape(args.get("terrain_shape"), ground_style)
        scale = _normalize_scale(args.get("scale"), ground_style, biome)
        simulation_mode = _normalize_mode(args.get("simulation_mode"), biome, ground_style)
        laws = _normalize_laws(args.get("laws"))
        prev_kind = (
            str(self.environment.get("default_actor_kind") or "")
            if self.environment and self.environment.get("biome") == biome
            else ""
        )
        raw_kind = str(args.get("default_actor_kind") or "").strip().lower()[:24]
        default_actor_kind = (
            raw_kind
            or prev_kind
            or _infer_default_actor_kind(ground_style, biome, simulation_mode)
        )
        self.volumetric = (
            ground_style in _VOLUMETRIC_GROUND_STYLES
            or terrain_shape == "sphere"
            or scale in _VOLUMETRIC_SCALES
        )
        self.scene_ry = (
            round(max(4.5, min(9.5, max(scene_rx, scene_rz) * 0.85)), 2)
            if self.volumetric
            else 5.0
        )
        ground_color = (
            str(args["ground_color"])[:32] if args.get("ground_color") else None
        )
        raw_orriven_mode = str(args.get("orriven_mode") or "anchor").lower().strip()
        orriven_mode: OrrivenMotionMode = (
            raw_orriven_mode  # type: ignore[assignment]
            if raw_orriven_mode in ("roam", "inspect", "orbit", "anchor")
            else "anchor"
        )

        raw_zones = args.get("zones")
        zone_source = (
            raw_zones
            if isinstance(raw_zones, list) and len(raw_zones) > 0
            else (preset.get("zones", []) if biome != "custom" else [])
        )
        zones = [
            self._normalize_zone(z, idx, accent_color)
            for idx, z in enumerate(zone_source[:18])
            if isinstance(z, dict)
        ]
        self._index_zones(zones)

        raw_structs = args.get("structures")
        struct_source = (
            raw_structs
            if isinstance(raw_structs, list) and len(raw_structs) > 0
            else (preset.get("structures", []) if biome != "custom" else [])
        )
        structures = [
            self._normalize_structure(st, idx, accent_color)
            for idx, st in enumerate(struct_source[:48])
            if isinstance(st, dict)
        ]

        terrain_seed = int(args.get("terrain_seed") or (abs(hash(title)) % 9000 + 100))
        try:
            terrain_roughness = max(0.0, min(1.0, float(args.get("terrain_roughness", 0.32))))
        except (TypeError, ValueError):
            terrain_roughness = 0.32
        self.terrain_seed = terrain_seed
        self.terrain_roughness = terrain_roughness
        self.kernel = SimulationKernel(seed=terrain_seed)
        self.asset_catalog = normalize_asset_catalog(args.get("asset_catalog"))
        self.elevation_grid = normalize_elevation_grid(args.get("elevation_grid"))
        self.surface_grid = normalize_surface_grid(args.get("surface_grid"))
        self.terrain_palette = normalize_terrain_palette(args.get("terrain_palette"))
        self.entity_schemas = normalize_entity_schemas(args.get("entity_schemas"))
        self.observation_lens = normalize_observation_lens(args.get("observation_lens"))
        self.spatial_scopes = normalize_spatial_scopes(args.get("spatial_scopes"))
        raw_act_scope = args.get("active_scope") or self.observation_lens.get("scope_id")
        self.active_scope = None
        if isinstance(raw_act_scope, str) and raw_act_scope.strip():
            try:
                cand_sid = sanitize_scope_id(raw_act_scope)
                if cand_sid in self.spatial_scopes:
                    self.active_scope = cand_sid
            except ValueError:
                pass
        if self.active_scope is None and self.spatial_scopes:
            self.active_scope = next(iter(self.spatial_scopes))
        self.environment_schema = normalize_env_schema(args.get("environment_schema"))
        self.environment_state = sanitize_env_state(args.get("environment_state"))
        apply_env_schema_dict(self.environment_state, self.environment_schema)
        self.custom_rules = (
            self.kernel.sync_rules(args["custom_rules"])
            if isinstance(args.get("custom_rules"), list)
            else []
        )
        raw_explicit_systems = (
            args.get("active_systems")
            if isinstance(args.get("active_systems"), list)
            else None
        )
        self.active_systems = resolve_active_systems(
            mode=simulation_mode,
            scale=scale,
            laws=laws,
            explicit_systems=[str(x) for x in raw_explicit_systems]
            if raw_explicit_systems is not None
            else None,
        )
        params, specs = build_parameter_manifest(
            mode=simulation_mode,
            scale=scale,
            laws=laws,
            active_systems=self.active_systems,
        )
        if isinstance(args.get("parameters"), dict):
            for pk, pv in args["parameters"].items():
                if isinstance(pv, (int, float)):
                    params[str(pk)[:32]] = round(float(pv), 4)
        self.parameters = params
        self.param_specs = specs
        self.kernel.reset_field_for_mode(simulation_mode)
        if isinstance(args.get("entities"), list) and len(args["entities"]) > 0:
            custom_entities: dict[str, dict[str, Any]] = {}
            for idx_e, raw_ent in enumerate(args["entities"][:200]):
                if not isinstance(raw_ent, dict):
                    continue
                ent_dict = self._normalize_entity_record(
                    raw_ent,
                    default_id=f"ent_{idx_e + 1}",
                    default_kind=default_actor_kind or "entity",
                    default_color=accent_color,
                )
                custom_entities[ent_dict["id"]] = ent_dict
            if custom_entities:
                self.entity_states = custom_entities
        if args.get("seed_entities") and not self.entity_states:
            self.entity_states = self.kernel.seed_entities_if_empty(
                mode=simulation_mode,
                scale=scale,
                scene_rx=scene_rx,
                scene_rz=scene_rz,
                volumetric=self.volumetric,
                params=self.parameters,
                entity_schemas=self.entity_schemas or None,
                spatial_scopes=self.spatial_scopes or None,
                active_scope=self.active_scope,
            )
        if args.get("view_mode"):
            self.view_mode = _normalize_view_mode(args.get("view_mode"))
        if isinstance(args.get("draw_2d"), list):
            self.draw_2d = _sanitize_draw_2d(args.get("draw_2d"))
        if isinstance(args.get("custom_hud"), dict):
            self.custom_hud = _sanitize_custom_hud(args.get("custom_hud"))
        field_list = np.round(self.kernel.field_grid, 3).tolist()

        payload: dict[str, Any] = {
            "title": title,
            "biome": biome,
            "description": description,
            "view_mode": self.view_mode,
            "floor_radius": floor_radius,
            "scene_rx": scene_rx,
            "scene_rz": scene_rz,
            "width": world_w,
            "depth": world_d,
            "dimensions_label": dim_label,
            "water_surround": water_surround,
            "ground_style": ground_style,
            "terrain_shape": terrain_shape,
            "terrain_seed": terrain_seed,
            "terrain_roughness": terrain_roughness,
            "scale": scale,
            "simulation_mode": simulation_mode,
            "active_systems": list(self.active_systems),
            "observation_lens": copy.deepcopy(self.observation_lens),
            "entity_schemas": copy.deepcopy(self.entity_schemas),
            "laws": laws,
            "parameters": dict(self.parameters),
            "param_specs": list(self.param_specs),
            "custom_rules": list(self.custom_rules),
            "asset_catalog": copy.deepcopy(self.asset_catalog),
            "field_grid": field_list,
            "default_actor_kind": default_actor_kind or None,
            "ground_color": ground_color,
            "accent_color": accent_color,
            "ambient_color": ambient_color,
            "orriven_mode": orriven_mode,
            "zones": zones,
            "structures": structures,
            "draw_2d": list(self.draw_2d),
            "custom_hud": copy.deepcopy(self.custom_hud),
            "creator_id": source_id,
        }
        if self.elevation_grid is not None:
            payload["elevation_grid"] = copy.deepcopy(self.elevation_grid)
        if self.surface_grid is not None:
            payload["surface_grid"] = copy.deepcopy(self.surface_grid)
        if self.terrain_palette is not None:
            payload["terrain_palette"] = list(self.terrain_palette)
        if isinstance(args.get("background"), str) and args["background"].strip():
            payload["background"] = args["background"].strip()[:32]
        explicit_env_keys = {k for k, v in args.items() if v is not None}
        self._apply_active_scope_to_env(
            payload,
            explicit_keys=explicit_env_keys,
            apply_scope_systems="active_systems" not in explicit_env_keys,
        )
        self.environment = payload
        self.save_checkpoint()
        dim_suffix = f", {dim_label}" if dim_label else ""
        summary = (
            f"{actor_name} created 3D {biome.replace('_', ' ')} environment '{title}' "
            f"({len(zones)} zones, {len(structures)} structures{dim_suffix})."
        )
        return "simulation_environment", summary, payload

    def build_update_environment_event(
        self,
        args: dict[str, Any],
        *,
        source_id: str = "orriven",
        actor_name: str = "Orriven",
    ) -> tuple[str, str, dict[str, Any]]:
        """Incrementally add, update, or remove zones and structures without wiping the world."""
        if self.environment is None:
            return self.build_environment_event(args, source_id=source_id, actor_name=actor_name)

        env = dict(self.environment)
        accent_color = str(args.get("accent_color") or env.get("accent_color") or "#2ec4b6")
        for key in ("title", "description", "accent_color", "ambient_color", "ground_color"):
            if args.get(key):
                env[key] = str(args[key])[:300 if key == "description" else 100]
        if args.get("ground_style"):
            env["ground_style"] = _normalize_ground_style(
                args["ground_style"],
                _normalize_biome(env.get("biome")),
                bool(env.get("water_surround")),
            )
        if args.get("terrain_shape"):
            env["terrain_shape"] = _normalize_terrain_shape(
                args["terrain_shape"], env["ground_style"]
            )
        if args.get("scale"):
            env["scale"] = _normalize_scale(
                args["scale"], env["ground_style"], _normalize_biome(env.get("biome"))
            )
        if args.get("simulation_mode"):
            env["simulation_mode"] = _normalize_mode(
                args["simulation_mode"],
                _normalize_biome(env.get("biome")),
                env["ground_style"],
            )
        if isinstance(args.get("laws"), list):
            env["laws"] = _normalize_laws(args["laws"])
        if args.get("default_actor_kind"):
            env["default_actor_kind"] = str(args["default_actor_kind"]).strip().lower()[:24]
        self.volumetric = (
            env.get("ground_style") in _VOLUMETRIC_GROUND_STYLES
            or env.get("terrain_shape") == "sphere"
            or env.get("scale") in _VOLUMETRIC_SCALES
        )
        self.scene_ry = (
            round(max(4.5, min(9.5, max(self.scene_rx, self.scene_rz) * 0.85)), 2)
            if self.volumetric
            else 5.0
        )

        remove_ids = {str(rid) for rid in (args.get("remove_ids") or []) if rid}
        zones_by_id = {
            str(z["id"]): dict(z)
            for z in (env.get("zones") or [])
            if isinstance(z, dict) and str(z.get("id")) not in remove_ids
        }
        added_zones = 0
        for idx, z in enumerate(args.get("zones") or []):
            if isinstance(z, dict):
                norm_z = self._normalize_zone(z, len(zones_by_id) + idx, accent_color)
                zones_by_id[norm_z["id"]] = norm_z
                added_zones += 1
        zones = list(zones_by_id.values())[:18]
        self._index_zones(zones)

        structs_by_id = {
            str(s["id"]): dict(s)
            for s in (env.get("structures") or [])
            if isinstance(s, dict) and str(s.get("id")) not in remove_ids
        }
        added_structs = 0
        for idx, st in enumerate(args.get("structures") or []):
            if isinstance(st, dict):
                norm_s = self._normalize_structure(st, len(structs_by_id) + idx, accent_color)
                structs_by_id[norm_s["id"]] = norm_s
                added_structs += 1
        structures = list(structs_by_id.values())[:48]

        env["zones"] = zones
        env["structures"] = structures
        if args.get("asset_catalog") is not None:
            merged_cat = copy.deepcopy(self.asset_catalog)
            merged_cat.update(normalize_asset_catalog(args["asset_catalog"]))
            self.asset_catalog = merged_cat
        for raid in args.get("remove_asset_ids") or []:
            with contextlib.suppress(ValueError):
                self.asset_catalog.pop(sanitize_asset_id(raid), None)
        env["asset_catalog"] = copy.deepcopy(self.asset_catalog)
        if args.get("elevation_grid") is not None:
            eg = normalize_elevation_grid(args["elevation_grid"])
            if eg is not None:
                self.elevation_grid = eg
                env["elevation_grid"] = copy.deepcopy(eg)
        if args.get("surface_grid") is not None:
            sg = normalize_surface_grid(args["surface_grid"])
            if sg is not None:
                self.surface_grid = sg
                env["surface_grid"] = copy.deepcopy(sg)
        if args.get("terrain_palette") is not None:
            tp = normalize_terrain_palette(args["terrain_palette"])
            if tp is not None:
                self.terrain_palette = tp
                env["terrain_palette"] = list(tp)
        if isinstance(args.get("background"), str) and args["background"].strip():
            env["background"] = args["background"].strip()[:32]
        if args.get("entity_schemas") is not None:
            new_schemas = normalize_entity_schemas(args["entity_schemas"])
            merged_schemas = dict(self.entity_schemas)
            merged_schemas.update(new_schemas)
            self.entity_schemas = merged_schemas
        env["entity_schemas"] = copy.deepcopy(self.entity_schemas)
        if args.get("spatial_scopes") is not None:
            incoming_scopes = normalize_spatial_scopes(args["spatial_scopes"])
            merged_scopes = copy.deepcopy(self.spatial_scopes)
            merged_scopes.update(incoming_scopes)
            self.spatial_scopes = merged_scopes
        if args.get("environment_schema") is not None:
            merged_es = dict(self.environment_schema)
            merged_es.update(normalize_env_schema(args["environment_schema"]))
            self.environment_schema = merged_es
        if isinstance(args.get("environment_state"), dict):
            self.environment_state.update(sanitize_env_state(args["environment_state"]))
        if isinstance(args.get("observation_lens"), dict):
            self.observation_lens = normalize_observation_lens(args["observation_lens"])
        env["observation_lens"] = copy.deepcopy(self.observation_lens)
        raw_sid_switch = args.get("active_scope") or self.observation_lens.get("scope_id")
        switched_scope = False
        if isinstance(raw_sid_switch, str) and raw_sid_switch.strip():
            try:
                cand_sid = sanitize_scope_id(raw_sid_switch)
                if cand_sid in self.spatial_scopes:
                    switched_scope = self.active_scope != cand_sid
                    self.active_scope = cand_sid
            except ValueError:
                pass
        if isinstance(args.get("active_systems"), list):
            self.active_systems = resolve_active_systems(
                mode=str(env.get("simulation_mode") or "observational"),
                scale=str(env.get("scale") or "human_scale"),
                laws=list(env.get("laws") or []),
                explicit_systems=[str(x) for x in args["active_systems"]],
            )
        env["active_systems"] = list(self.active_systems)
        if isinstance(args.get("custom_rules"), list):
            self.custom_rules = self.kernel.sync_rules(args["custom_rules"])
        env["custom_rules"] = list(self.custom_rules)
        if isinstance(args.get("parameters"), dict):
            for pk, pv in args["parameters"].items():
                if isinstance(pv, (int, float)):
                    self.parameters[str(pk)[:32]] = round(float(pv), 4)
            env["parameters"] = dict(self.parameters)
        if isinstance(args.get("entities"), list):
            for idx_e, raw_ent in enumerate(args["entities"][:200]):
                if not isinstance(raw_ent, dict):
                    continue
                eid_raw = str(raw_ent.get("id") or f"ent_{len(self.entity_states) + idx_e + 1}")[:40]
                if eid_raw in remove_ids:
                    continue
                ent_dict = self._normalize_entity_record(
                    raw_ent,
                    default_id=eid_raw,
                    default_kind=str(env.get("default_actor_kind") or "entity"),
                    default_color=accent_color,
                )
                self.entity_states[ent_dict["id"]] = ent_dict
        for rid in remove_ids:
            self.entity_states.pop(rid, None)
        if self.entity_schemas:
            for ent_v in self.entity_states.values():
                apply_schema_to_entity(ent_v, self.entity_schemas)

        if args.get("view_mode"):
            self.view_mode = _normalize_view_mode(args.get("view_mode"))
        env["view_mode"] = self.view_mode
        if isinstance(args.get("draw_2d"), list):
            self.draw_2d = _sanitize_draw_2d(args.get("draw_2d"))
        env["draw_2d"] = list(self.draw_2d)
        if isinstance(args.get("custom_hud"), dict):
            self.custom_hud = _sanitize_custom_hud(args.get("custom_hud"))
        env["custom_hud"] = copy.deepcopy(self.custom_hud)
        explicit_keys = {k for k, v in args.items() if v is not None}
        if args.get("spatial_scopes") is not None or args.get("active_scope") or args.get("environment_state") is not None or args.get("environment_schema") is not None:
            self._apply_active_scope_to_env(
                env,
                explicit_keys=explicit_keys,
                apply_scope_systems=(switched_scope or "spatial_scopes" in explicit_keys) and "active_systems" not in explicit_keys,
            )
        self.environment = env
        self.save_checkpoint()
        summary = (
            f"{actor_name} updated environment '{env['title']}' "
            f"(+{added_zones} zones, +{added_structs} structures, -{len(remove_ids)} removed)."
        )
        return "simulation_environment", summary, env

    def resolve_actor_id(
        self,
        raw_actor: Any,
        *,
        self_agent_id: str,
        peer_name_to_id: dict[str, str] | None = None,
    ) -> str:
        """Resolve 'self', 'orriven', display name, or exact ID to canonical actor ID."""
        cleaned = str(raw_actor or "self").strip()
        lower = cleaned.lower()
        if lower in ("", "self", "me"):
            return self_agent_id
        if lower == "orriven":
            return "orriven"
        if peer_name_to_id:
            if lower in peer_name_to_id:
                return peer_name_to_id[lower]
            if cleaned in peer_name_to_id:
                return peer_name_to_id[cleaned]
        return cleaned

    def _resolve_target_coords(self, item: dict[str, Any]) -> tuple[float, float, float]:
        zone_name = str(item.get("zone") or "").strip().lower()
        default_y = 0.0 if self.volumetric else 0.08
        if zone_name and zone_name in self.zones_by_key:
            zx, zy, zz = self.zones_by_key[zone_name]
            mx, mz = self._map_xz(item.get("x"), item.get("z"), zx, zz, margin=0.90)
            y_fallback = zy if self.volumetric else zy + 0.08
            return (
                mx,
                self._clamp_y(item.get("y"), y_fallback),
                mz,
            )
        mx, mz = self._map_xz(item.get("x"), item.get("z"), 0.0, 0.0, margin=0.90)
        return (
            mx,
            self._clamp_y(item.get("y"), default_y),
            mz,
        )

    def _normalize_actor_move(
        self,
        item: dict[str, Any],
        *,
        self_agent_id: str,
        peer_name_to_id: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        actor_id = self.resolve_actor_id(
            item.get("actor_id"),
            self_agent_id=self_agent_id,
            peer_name_to_id=peer_name_to_id,
        )
        tx, ty, tz = self._resolve_target_coords(item)
        raw_behavior = str(item.get("behavior") or "goto").lower().strip()
        behavior: ActorBehavior = (
            raw_behavior  # type: ignore[assignment]
            if raw_behavior in ("goto", "patrol", "orbit", "wander", "roam", "idle")
            else "goto"
        )
        speed = max(0.35, min(5.0, float(item.get("speed") or 1.4)))
        waypoints: list[list[float]] = []
        if isinstance(item.get("waypoints"), list):
            for wp in item["waypoints"][:12]:
                if isinstance(wp, (list, tuple)) and len(wp) >= 2:
                    raw_wz = wp[2] if len(wp) == 3 else wp[1]
                    wx, wz = self._map_xz(wp[0], raw_wz, 0.0, 0.0, margin=0.90)
                    wy = self._clamp_y(
                        wp[1] if len(wp) == 3 else (0.0 if self.volumetric else 0.08),
                        0.0 if self.volumetric else 0.08,
                    )
                    waypoints.append([wx, wy, wz])
        out: dict[str, Any] = {
            "actor_id": actor_id,
            "x": tx,
            "y": ty,
            "z": tz,
            "behavior": behavior,
            "speed": round(speed, 2),
        }
        if item.get("actor_kind"):
            out["actor_kind"] = str(item["actor_kind"]).strip().lower()[:24]
        if item.get("goal"):
            out["goal"] = str(item["goal"]).strip()[:80]
        if isinstance(item.get("state"), dict):
            clean_st: dict[str, Any] = {}
            for k, v in list(item["state"].items())[:8]:
                if isinstance(v, (int, float, str, bool)):
                    if isinstance(v, float):
                        clean_st[str(k)[:24]] = round(v, 3)
                    elif isinstance(v, str):
                        clean_st[str(k)[:24]] = v[:32]
                    else:
                        clean_st[str(k)[:24]] = v
            if clean_st:
                out["state"] = clean_st
        if item.get("zone"):
            out["zone"] = str(item["zone"])[:60]
        if item.get("status_note"):
            out["status_note"] = str(item["status_note"])[:80]
        if waypoints:
            out["waypoints"] = waypoints
        return out

    def _record_actor_state(self, move: dict[str, Any], default_name: str = "") -> None:
        aid = str(move.get("actor_id") or "")
        if not aid:
            return
        prev = self.actor_states.get(aid, {})
        actor_kind = move.get("actor_kind") or prev.get("actor_kind") or ""
        goal = move.get("goal") or prev.get("goal") or ""
        if isinstance(move.get("state"), dict):
            cur_vitals = dict(self.actor_vitals.get(aid, {}))
            cur_vitals.update(move["state"])
            self.actor_vitals[aid] = cur_vitals
        self.actor_states[aid] = {
            "actor_id": aid,
            "name": "Orriven" if aid == "orriven" else (default_name or aid),
            "actor_kind": actor_kind,
            "goal": goal,
            "x": move.get("x", 0.0),
            "y": move.get("y", 0.0),
            "z": move.get("z", 0.0),
            "behavior": move.get("behavior", "idle"),
            "zone": move.get("zone") or "",
            "status_note": move.get("status_note") or "",
            "tick": self.tick,
        }

    def build_move_event(
        self,
        args: dict[str, Any],
        *,
        source_id: str,
        actor_name: str,
        peer_name_to_id: dict[str, str] | None = None,
    ) -> tuple[str, str, dict[str, Any]]:
        """Build a simulation_step event moving one actor (self or peer, keeping Overseer fixed)."""
        move = self._normalize_actor_move(
            args,
            self_agent_id=source_id,
            peer_name_to_id=peer_name_to_id,
        )
        if (
            move["actor_id"] == "orriven"
            and self.environment is not None
            and self.environment.get("orriven_mode", "anchor") == "anchor"
        ):
            dest_label = move.get("zone") or f"({move['x']:.1f}, {move['z']:.1f})"
            note = str(move.get("status_note") or f"Observing {dest_label}")[:80]
            overseer_finding = {
                "kind": "overseer",
                "summary": f"Orriven (Overseer perch) observing {dest_label}: {note}"[:200],
                "zone": str(move.get("zone") or "")[:60],
            }
            return self.build_finding_event(
                overseer_finding, source_id="orriven", actor_name="Orriven"
            )
        self.tick += 1
        self.step_count += 1
        who = "Orriven" if move["actor_id"] == "orriven" else actor_name
        self._record_actor_state(move, default_name=who)
        dest = move.get("zone") or f"({move['x']:.1f}, {move['z']:.1f})"
        note = f" — {move['status_note']}" if move.get("status_note") else ""
        summary = f"{who} moving ({move['behavior']}) to {dest}{note}."
        self.last_step_summary = summary
        payload: dict[str, Any] = {
            "tick": self.tick,
            "summary": summary,
            "actor_moves": [move],
            "metrics": {},
            "entities": [],
            "interactions": [],
        }
        return "simulation_step", summary, payload

    def build_step_event(
        self,
        args: dict[str, Any],
        *,
        source_id: str,
        actor_name: str,
        peer_name_to_id: dict[str, str] | None = None,
    ) -> tuple[str, str, dict[str, Any]]:
        """Build a full simulation_step frame with actors, entities, metrics, and beams."""
        if args.get("tick") is not None:
            try:
                self.tick = max(self.tick + 1, int(args["tick"]))
            except (TypeError, ValueError):
                self.tick += 1
        else:
            self.tick += 1
        self.step_count += 1

        moves: list[dict[str, Any]] = []
        raw_moves = args.get("actor_moves")
        if isinstance(raw_moves, list):
            for entry in raw_moves[:20]:
                if isinstance(entry, dict):
                    mv = self._normalize_actor_move(
                        entry,
                        self_agent_id=source_id,
                        peer_name_to_id=peer_name_to_id,
                    )
                    moves.append(mv)
                    self._record_actor_state(
                        mv,
                        default_name=(
                            actor_name if mv["actor_id"] == source_id else mv["actor_id"]
                        ),
                    )
        if isinstance(args.get("orriven_move"), dict):
            omv = self._normalize_actor_move(
                {"actor_id": "orriven", **args["orriven_move"]},
                self_agent_id=source_id,
                peer_name_to_id=peer_name_to_id,
            )
            moves.append(omv)
            self._record_actor_state(omv, default_name="Orriven")

        entities: list[dict[str, Any]] = []
        raw_entities = args.get("entities")
        if isinstance(raw_entities, list):
            for idx, ent in enumerate(raw_entities[:200]):
                if not isinstance(ent, dict):
                    continue
                ent_obj = self._normalize_entity_record(
                    ent,
                    default_id=f"ent_{idx}",
                    default_kind="unit",
                    default_color="#2ec4b6",
                    default_scale=1.0,
                    default_y=0.0,
                )
                ex, ey, ez = ent_obj["x"], ent_obj["y"], ent_obj["z"]
                if ent.get("target_x") is not None and ent.get("target_z") is not None:
                    tx, tz = self._map_xz(
                        ent["target_x"], ent["target_z"], ex, ez, margin=0.92
                    )
                    ent_obj["target_x"] = tx
                    ent_obj["target_z"] = tz
                    if ent.get("target_y") is not None:
                        ent_obj["target_y"] = self._clamp_y(ent["target_y"], ey)
                elif ent.get("target_y") is not None:
                    ent_obj["target_x"] = ex
                    ent_obj["target_z"] = ez
                    ent_obj["target_y"] = self._clamp_y(ent["target_y"], ey)
                self.entity_states[ent_obj["id"]] = ent_obj
                entities.append(ent_obj)

        interactions: list[dict[str, Any]] = []
        raw_inter = args.get("interactions")
        if isinstance(raw_inter, list):
            for item in raw_inter[:24]:
                if not isinstance(item, dict):
                    continue
                inter: dict[str, Any] = {
                    "color": str(item.get("color") or "#f59e0b"),
                }
                raw_kind = str(item.get("kind") or "").strip().lower()
                if raw_kind in VALID_INTERACTION_KINDS:
                    inter["kind"] = raw_kind
                if item.get("from_id"):
                    inter["from_id"] = self.resolve_actor_id(
                        item["from_id"],
                        self_agent_id=source_id,
                        peer_name_to_id=peer_name_to_id,
                    )
                if item.get("to_id"):
                    inter["to_id"] = self.resolve_actor_id(
                        item["to_id"],
                        self_agent_id=source_id,
                        peer_name_to_id=peer_name_to_id,
                    )
                if item.get("label"):
                    inter["label"] = str(item["label"])[:48]
                interactions.append(inter)

        metrics: dict[str, Any] = {}
        if isinstance(args.get("metrics"), dict):
            for k, v in list(args["metrics"].items())[:10]:
                if isinstance(v, (int, float, str, bool)):
                    metrics[str(k)[:32]] = round(v, 4) if isinstance(v, float) else v
        if metrics:
            self.last_metrics.update(metrics)

        step_summary = str(
            args.get("summary") or f"{actor_name} advanced simulation to tick {self.tick}."
        )[:220]
        self.last_step_summary = step_summary
        field_out: list[list[float]] | None = None
        adv_raw = args.get("advance_ticks")
        try:
            adv_ticks = int(adv_raw) if adv_raw is not None else 0
        except (TypeError, ValueError):
            adv_ticks = 0
        if adv_ticks > 0 or bool(args.get("run_physics")):
            env_ref = self.environment or {}
            k_res = self.kernel.step(
                entities=self.entity_states,
                structures=list(env_ref.get("structures") or []),
                mode=str(env_ref.get("simulation_mode") or "observational"),
                scale=str(env_ref.get("scale") or "human_scale"),
                ground_style=str(env_ref.get("ground_style") or "terrain"),
                volumetric=self.volumetric,
                scene_rx=self.scene_rx,
                scene_rz=self.scene_rz,
                scene_ry=self.scene_ry,
                terrain_seed=self.terrain_seed,
                terrain_roughness=self.terrain_roughness,
                params=self.parameters,
                substeps=max(1, min(30, adv_ticks or 4)),
                active_systems=self.active_systems,
                entity_schemas=self.entity_schemas or None,
                tick=self.tick,
                spatial_scopes=self.spatial_scopes or None,
                active_scope=self.active_scope,
                environment_state=self.environment_state,
                environment_schema=self.environment_schema or None,
                elevation_grid=self.elevation_grid,
            )
            step_env_extra = self._apply_env_step_updates(k_res)
            entities = k_res["entities"]
            if k_res["interactions"]:
                interactions = [*interactions, *k_res["interactions"]][:24]
            metrics = {**k_res["metrics"], **metrics}
            self.last_metrics.update(metrics)
            field_out = k_res["field_grid"]
        else:
            step_env_extra = {}

        payload: dict[str, Any] = {
            "tick": self.tick,
            "summary": step_summary,
            "actor_moves": moves,
            "entities": entities,
            "interactions": interactions,
            "metrics": metrics,
            **step_env_extra,
        }
        if field_out is not None:
            payload["field_grid"] = field_out
        self.save_checkpoint()
        return "simulation_step", step_summary, payload

    def save_checkpoint(self) -> None:
        """Persist a lightweight rollback snapshot for the current simulation tick."""
        snap = {
            "tick": self.tick,
            "environment": copy.deepcopy(self.environment),
            "entity_states": copy.deepcopy(self.entity_states),
            "actor_states": copy.deepcopy(self.actor_states),
            "actor_vitals": copy.deepcopy(self.actor_vitals),
            "parameters": dict(self.parameters),
            "active_systems": list(self.active_systems),
            "entity_schemas": copy.deepcopy(self.entity_schemas),
            "observation_lens": copy.deepcopy(self.observation_lens),
            "spatial_scopes": copy.deepcopy(self.spatial_scopes),
            "active_scope": self.active_scope,
            "environment_schema": copy.deepcopy(self.environment_schema),
            "environment_state": copy.deepcopy(self.environment_state),
            "asset_catalog": copy.deepcopy(self.asset_catalog),
            "elevation_grid": copy.deepcopy(self.elevation_grid),
            "surface_grid": copy.deepcopy(self.surface_grid),
            "terrain_palette": list(self.terrain_palette) if self.terrain_palette else None,
            "custom_rules": copy.deepcopy(self.custom_rules),
            "last_metrics": dict(self.last_metrics),
            "field_grid": self.kernel.field_grid.copy(),
        }
        self.checkpoints[self.tick] = snap
        if len(self.checkpoints) > 64:
            oldest = min(self.checkpoints.keys())
            if oldest != self.tick:
                self.checkpoints.pop(oldest, None)

    def advance_kernel(
        self,
        *,
        substeps: int = 6,
        summary: str | None = None,
        auto_seed: bool = True,
        source_id: str = "orriven",
        actor_name: str = "Simulation Kernel",
    ) -> list[tuple[str, str, dict[str, Any]]]:
        """Advance coupled simulation solvers, scoped rules, and local script hooks."""
        emitted: list[tuple[str, str, dict[str, Any]]] = []
        if self.environment is None:
            emitted.append(
                self.build_environment_event(
                    {
                        "biome": "research_lab",
                        "title": "Simulation Environment",
                        "seed_entities": True,
                    },
                    source_id=source_id,
                    actor_name=actor_name,
                )
            )
        env_ref = self.environment or {}
        mode = str(env_ref.get("simulation_mode") or "observational")
        scale = str(env_ref.get("scale") or "human_scale")
        ground_style = str(env_ref.get("ground_style") or "terrain")
        if auto_seed and not self.entity_states:
            self.entity_states = self.kernel.seed_entities_if_empty(
                mode=mode,
                scale=scale,
                scene_rx=self.scene_rx,
                scene_rz=self.scene_rz,
                volumetric=self.volumetric,
                params=self.parameters,
                entity_schemas=self.entity_schemas or None,
                spatial_scopes=self.spatial_scopes or None,
                active_scope=self.active_scope,
            )
        self.tick += 1
        self.step_count += 1
        k_res = self.kernel.step(
            entities=self.entity_states,
            structures=list(env_ref.get("structures") or []),
            mode=mode,
            scale=scale,
            ground_style=ground_style,
            volumetric=self.volumetric,
            scene_rx=self.scene_rx,
            scene_rz=self.scene_rz,
            scene_ry=self.scene_ry,
            terrain_seed=self.terrain_seed,
            terrain_roughness=self.terrain_roughness,
            params=self.parameters,
            substeps=max(1, min(30, substeps)),
            active_systems=self.active_systems,
            entity_schemas=self.entity_schemas or None,
            tick=self.tick,
            spatial_scopes=self.spatial_scopes or None,
            active_scope=self.active_scope,
            environment_state=self.environment_state,
            environment_schema=self.environment_schema or None,
            elevation_grid=self.elevation_grid,
        )
        step_env_extra = self._apply_env_step_updates(k_res)
        metrics = dict(k_res["metrics"])
        frame_entities = list(k_res["entities"])
        frame_interactions = list(k_res["interactions"])
        frame_draw_2d = list(self.draw_2d)
        hook_summary: str | None = None

        if self.workspace_dir is not None and has_custom_sim_model(self.workspace_dir):
            hook_out = run_sim_model_hook(
                self.workspace_dir,
                hook="step",
                payload={
                    "tick": self.tick,
                    "environment": env_ref,
                    "parameters": self.parameters,
                    "entities": frame_entities,
                    "metrics": metrics,
                    "custom_data": self.custom_data,
                },
            )
            if hook_out.get("ok") and isinstance(hook_out.get("result"), dict):
                delta = hook_out["result"]
                script_patch = self._apply_script_delta(delta, metrics=metrics)
                step_env_extra.update(script_patch)
                if isinstance(delta.get("entities"), list) and self.entity_states:
                    frame_entities = list(self.entity_states.values())
                frame_draw_2d = list(self.draw_2d)
                if isinstance(delta.get("interactions"), list):
                    frame_interactions.extend(delta["interactions"][:16])
                if isinstance(delta.get("summary"), str) and delta["summary"].strip():
                    hook_summary = delta["summary"].strip()
            elif not hook_out.get("ok"):
                err_txt = str(hook_out.get("error") or "Unknown sim_model.py on_step error")[:200]
                metrics["script_error"] = err_txt[:80]
                emitted.append(
                    self.build_finding_event(
                        {
                            "kind": "overseer",
                            "summary": f"sim_model.py on_step failed: {err_txt}",
                            "details": err_txt,
                        },
                        source_id="sim_model",
                        actor_name="Simulation Script",
                    )
                )

        self.last_metrics.update(metrics)
        step_summary = (
            summary
            or hook_summary
            or (
                f"Tick {self.tick}: stepped {len(frame_entities)} bodies "
                f"({mode}, dt={self.parameters.get('time_step_dt', 0.08)}s)."
            )
        )[:220]
        self.last_step_summary = step_summary
        payload: dict[str, Any] = {
            "tick": self.tick,
            "summary": step_summary,
            "actor_moves": list(self.actor_states.values()),
            "entities": frame_entities,
            "interactions": frame_interactions,
            "metrics": metrics,
            "field_grid": k_res["field_grid"],
            "draw_2d": frame_draw_2d,
            **step_env_extra,
        }
        self.save_checkpoint()
        emitted.append(("simulation_step", step_summary, payload))
        for alert in k_res.get("anomalies", []):
            emitted.append(
                self.build_finding_event(
                    {"kind": "overseer", "summary": alert, "metrics": metrics},
                    source_id="orriven",
                    actor_name="Orriven (Overseer)",
                )
            )
        return emitted

    def apply_control(
        self,
        action: str,
        payload: dict[str, Any],
    ) -> list[tuple[str, str, dict[str, Any]]]:
        """Run UI/API controls: step, update_params, spawn, brush_field, impulse, fork."""
        act = action.strip().lower()
        if act == "step":
            ticks = int(payload.get("ticks") or 6)
            return self.advance_kernel(
                substeps=max(1, min(30, ticks)),
                summary=str(payload.get("summary") or "") or None,
            )

        if act == "update_params":
            raw_params = payload.get("parameters")
            if isinstance(raw_params, dict):
                prev_temp = self.parameters.get("temperature_k")
                for k, v in raw_params.items():
                    if isinstance(v, (int, float)):
                        self.parameters[str(k)[:32]] = round(float(v), 4)
                new_temp = self.parameters.get("temperature_k")
                if prev_temp and new_temp and prev_temp > 1.0 and abs(new_temp - prev_temp) > 1.0:
                    ratio = math.sqrt(max(10.0, new_temp) / prev_temp)
                    for ent in self.entity_states.values():
                        for vk in ("vx", "vy", "vz"):
                            if isinstance(ent.get(vk), (int, float)):
                                ent[vk] = round(float(ent[vk]) * ratio, 4)
            rule_summary = ""
            if payload.get("clear_rules"):
                self.kernel.clear_custom_rules()
                self.custom_rules = []
            if isinstance(payload.get("custom_rules"), list):
                for cr_item in payload["custom_rules"]:
                    if isinstance(cr_item, dict) and cr_item.get("expr"):
                        added = self.kernel.add_custom_rule(
                            target_attr=cr_item.get("target"),
                            expr=str(cr_item.get("expr") or ""),
                            when=cr_item.get("when") or cr_item.get("condition"),
                            applies_to=cr_item.get("applies_to"),
                            target_scope=cr_item.get("scope") or cr_item.get("target_scope"),
                            in_scope=cr_item.get("in_scope"),
                            label=str(cr_item.get("label") or ""),
                            rule_id=cr_item.get("id"),
                        )
                        self.custom_rules.append(added)
                        rule_summary = f" + {len(self.custom_rules)} rules"
            if isinstance(payload.get("custom_rule"), dict):
                cr = payload["custom_rule"]
                added = self.kernel.add_custom_rule(
                    target_attr=cr.get("target"),
                    expr=str(cr.get("expr") or "vy"),
                    when=cr.get("when") or cr.get("condition"),
                    applies_to=cr.get("applies_to"),
                    target_scope=cr.get("scope") or cr.get("target_scope"),
                    in_scope=cr.get("in_scope"),
                    label=str(cr.get("label") or ""),
                    rule_id=cr.get("id"),
                )
                self.custom_rules.append(added)
                rule_summary = f" + rule '{added['label']}'"
            emitted: list[tuple[str, str, dict[str, Any]]] = []
            if self.environment is not None:
                if isinstance(payload.get("laws"), list):
                    self.environment["laws"] = _normalize_laws(payload["laws"])
                if isinstance(payload.get("active_systems"), list):
                    self.active_systems = resolve_active_systems(
                        mode=str(self.environment.get("simulation_mode") or "observational"),
                        scale=str(self.environment.get("scale") or "human_scale"),
                        laws=list(self.environment.get("laws") or []),
                        explicit_systems=[str(x) for x in payload["active_systems"]],
                    )
                    self.environment["active_systems"] = list(self.active_systems)
                if isinstance(payload.get("observation_lens"), dict):
                    self.observation_lens = normalize_observation_lens(payload["observation_lens"])
                    self.environment["observation_lens"] = copy.deepcopy(self.observation_lens)
                if payload.get("entity_schemas") is not None:
                    merged_schemas = dict(self.entity_schemas)
                    merged_schemas.update(normalize_entity_schemas(payload["entity_schemas"]))
                    self.entity_schemas = merged_schemas
                    self.environment["entity_schemas"] = copy.deepcopy(self.entity_schemas)
                    for ent_v in self.entity_states.values():
                        apply_schema_to_entity(ent_v, self.entity_schemas)
                if payload.get("spatial_scopes") is not None:
                    merged_sc = copy.deepcopy(self.spatial_scopes)
                    merged_sc.update(normalize_spatial_scopes(payload["spatial_scopes"]))
                    self.spatial_scopes = merged_sc
                if payload.get("environment_schema") is not None:
                    merged_es = dict(self.environment_schema)
                    merged_es.update(normalize_env_schema(payload["environment_schema"]))
                    self.environment_schema = merged_es
                env_patch_in = payload.get("environment_state") or payload.get("environment")
                if isinstance(env_patch_in, dict):
                    clean_env_in = sanitize_env_state(env_patch_in)
                    target_sid = payload.get("scope_id") or payload.get("active_scope") or self.active_scope
                    if self.spatial_scopes and isinstance(target_sid, str):
                        try:
                            norm_sid = sanitize_scope_id(target_sid)
                            if norm_sid in self.spatial_scopes:
                                sc_obj = self.spatial_scopes[norm_sid]
                                sc_obj.setdefault("environment", {}).update(clean_env_in)
                                apply_scope_env_schema(sc_obj)
                        except ValueError:
                            pass
                    else:
                        self.environment_state.update(clean_env_in)
                switched_sc = False
                if isinstance(payload.get("active_scope"), str) and payload["active_scope"].strip():
                    try:
                        cand_sid = sanitize_scope_id(payload["active_scope"])
                        if cand_sid in self.spatial_scopes:
                            switched_sc = self.active_scope != cand_sid
                            self.active_scope = cand_sid
                    except ValueError:
                        pass
                if (
                    payload.get("spatial_scopes") is not None
                    or payload.get("active_scope")
                    or payload.get("environment_schema") is not None
                    or isinstance(env_patch_in, dict)
                ):
                    self._apply_active_scope_to_env(
                        self.environment,
                        explicit_keys=set(payload.keys()),
                        apply_scope_systems=switched_sc and "active_systems" not in payload,
                    )
                self.environment["parameters"] = dict(self.parameters)
                self.environment["custom_rules"] = list(self.custom_rules)
                self.save_checkpoint()
                emitted.append(
                    (
                        "simulation_environment",
                        f"Updated live laws/parameters{rule_summary}.",
                        copy.deepcopy(self.environment),
                    )
                )
            p_desc = ", ".join(f"{k}={v}" for k, v in list(self.parameters.items())[:5])
            emitted.append(
                self.build_finding_event(
                    {
                        "kind": "overseer",
                        "summary": f"Parameters tuned ({p_desc}){rule_summary}"[:200],
                    },
                    source_id="orriven",
                    actor_name="Orriven (Overseer)",
                )
            )
            if payload.get("step_after", True) and self.environment is not None:
                emitted.extend(
                    self.advance_kernel(
                        substeps=3, summary=f"Adapted to new rules{rule_summary}"
                    )
                )
            return emitted

        if act == "update_schemas":
            if self.environment is None:
                self.build_environment_event({"biome": "custom", "title": "Simulation World"})
            assert self.environment is not None
            replace_all = bool(payload.get("replace"))
            incoming = normalize_entity_schemas(payload.get("entity_schemas"))
            if replace_all:
                self.entity_schemas = incoming
            else:
                merged_s = dict(self.entity_schemas)
                merged_s.update(incoming)
                for rk in payload.get("remove_kinds") or []:
                    merged_s.pop(normalize_kind_key(str(rk)), None)
                self.entity_schemas = merged_s
            for ent_v in self.entity_states.values():
                apply_schema_to_entity(ent_v, self.entity_schemas)
            self.environment["entity_schemas"] = copy.deepcopy(self.entity_schemas)
            self.save_checkpoint()
            kind_names = ", ".join(s["kind"] for s in self.entity_schemas.values()) or "none"
            return [
                (
                    "simulation_environment",
                    f"Updated entity schemas ({kind_names}).",
                    copy.deepcopy(self.environment),
                )
            ]

        if act == "remove_rule":
            rid = str(payload.get("rule_id") or "")
            removed = self.kernel.remove_custom_rule(rid)
            self.custom_rules = [r for r in self.custom_rules if str(r.get("id")) != rid]
            if self.environment is not None:
                self.environment["custom_rules"] = list(self.custom_rules)
                self.save_checkpoint()
                return [
                    (
                        "simulation_environment",
                        f"Removed rule '{rid}'." if removed else f"Rule '{rid}' not found.",
                        copy.deepcopy(self.environment),
                    )
                ]
            return []

        if act == "update_scopes":
            if self.environment is None:
                self.build_environment_event({"biome": "custom", "title": "Simulation World"})
            assert self.environment is not None
            replace_all = bool(payload.get("replace"))
            incoming = normalize_spatial_scopes(payload.get("spatial_scopes"))
            if replace_all:
                self.spatial_scopes = incoming
            else:
                merged_sc = copy.deepcopy(self.spatial_scopes)
                merged_sc.update(incoming)
                for rsid in payload.get("remove_scopes") or []:
                    try:
                        merged_sc.pop(sanitize_scope_id(rsid), None)
                    except ValueError:
                        continue
                self.spatial_scopes = merged_sc
            req_act = payload.get("active_scope") or payload.get("scope_id")
            if isinstance(req_act, str) and req_act.strip():
                cand_sid = sanitize_scope_id(req_act)
                if cand_sid in self.spatial_scopes:
                    self.active_scope = cand_sid
            if payload.get("environment_schema") is not None:
                self.environment_schema = normalize_env_schema(payload["environment_schema"])
            if isinstance(payload.get("environment_state"), dict):
                self.environment_state.update(sanitize_env_state(payload["environment_state"]))
            if self.spatial_scopes:
                for ent_v in self.entity_states.values():
                    if not ent_v.get("scope_id") or ent_v["scope_id"] not in self.spatial_scopes:
                        sid = resolve_entity_scope_id(ent_v, self.spatial_scopes, self.active_scope)
                        if sid:
                            ent_v["scope_id"] = sid
            self._apply_active_scope_to_env(self.environment, apply_scope_systems=True)
            self.save_checkpoint()
            scope_names = ", ".join(self.spatial_scopes.keys()) or "default"
            return [
                (
                    "simulation_environment",
                    f"Updated spatial scopes ({scope_names}); active='{self.active_scope or 'default'}'.",
                    copy.deepcopy(self.environment),
                )
            ]

        if act == "set_scope":
            if self.environment is None:
                self.build_environment_event({"biome": "custom", "title": "Simulation World"})
            assert self.environment is not None
            raw_sid = payload.get("scope_id") or payload.get("active_scope")
            if not raw_sid or not str(raw_sid).strip():
                raise ValueError("scope_id is required for set_scope action.")
            sid = sanitize_scope_id(raw_sid)
            if isinstance(payload.get("scope"), dict):
                normalized_one = normalize_spatial_scopes({sid: payload["scope"]})
                self.spatial_scopes.update(normalized_one)
            if sid not in self.spatial_scopes:
                raise ValueError(f"Unknown spatial scope: {sid}")
            if isinstance(payload.get("environment"), dict):
                sc_obj = self.spatial_scopes[sid]
                sc_obj.setdefault("environment", {}).update(sanitize_env_state(payload["environment"]))
                apply_scope_env_schema(sc_obj)
            self.active_scope = sid
            if isinstance(payload.get("observation_lens"), dict):
                self.observation_lens = normalize_observation_lens(payload["observation_lens"])
                self.environment["observation_lens"] = copy.deepcopy(self.observation_lens)
            self._apply_active_scope_to_env(self.environment, apply_scope_systems=True)
            self.save_checkpoint()
            label = self.spatial_scopes[sid].get("label") or sid
            return [
                (
                    "simulation_environment",
                    f"Switched active spatial scope to '{label}' ({sid}).",
                    copy.deepcopy(self.environment),
                )
            ]

        if act == "set_lens":
            if self.environment is None:
                self.build_environment_event({"biome": "custom", "title": "Simulation World"})
            assert self.environment is not None
            if isinstance(payload.get("observation_lens"), dict):
                self.observation_lens = normalize_observation_lens(payload["observation_lens"])
            self.environment["observation_lens"] = copy.deepcopy(self.observation_lens)
            raw_sid = payload.get("scope_id") or self.observation_lens.get("scope_id")
            if isinstance(raw_sid, str) and raw_sid.strip() and self.spatial_scopes:
                try:
                    cand_sid = sanitize_scope_id(raw_sid)
                    if cand_sid in self.spatial_scopes:
                        self.active_scope = cand_sid
                        self._apply_active_scope_to_env(self.environment, apply_scope_systems=True)
                except ValueError:
                    pass
            if isinstance(payload.get("active_systems"), list):
                self.active_systems = resolve_active_systems(
                    mode=str(self.environment.get("simulation_mode") or "observational"),
                    scale=str(self.environment.get("scale") or "human_scale"),
                    laws=list(self.environment.get("laws") or []),
                    explicit_systems=[str(x) for x in payload["active_systems"]],
                )
                self.environment["active_systems"] = list(self.active_systems)
            self.save_checkpoint()
            lens_name = self.observation_lens.get("name") or self.active_scope or ", ".join(self.active_systems) or "custom"
            return [
                (
                    "simulation_environment",
                    f"Observation lens set to '{lens_name}'.",
                    copy.deepcopy(self.environment),
                )
            ]

        if act == "update_assets":
            if self.environment is None:
                self.build_environment_event({"biome": "custom", "title": "Simulation World"})
            assert self.environment is not None
            replace_all = bool(payload.get("replace"))
            incoming = normalize_asset_catalog(payload.get("asset_catalog"))
            if replace_all:
                self.asset_catalog = incoming
            else:
                merged_cat = copy.deepcopy(self.asset_catalog)
                merged_cat.update(incoming)
                for raid in payload.get("remove_asset_ids") or []:
                    with contextlib.suppress(ValueError):
                        merged_cat.pop(sanitize_asset_id(raid), None)
                self.asset_catalog = merged_cat
            rebound = False
            target_aid = str(payload.get("new_asset_id") or payload.get("asset_id") or "")
            if isinstance(payload.get("rebind_kind"), str) and payload["rebind_kind"].strip() and target_aid:
                rk = normalize_kind_key(payload["rebind_kind"])
                for ent in self.entity_states.values():
                    if normalize_kind_key(str(ent.get("kind") or "")) == rk and not ent.get("locked"):
                        ent["asset_id"] = target_aid
                        rebound = True
            for eid in payload.get("rebind_ids") or []:
                if eid in self.entity_states and target_aid:
                    self.entity_states[eid]["asset_id"] = target_aid
                    rebound = True
            self.environment["asset_catalog"] = copy.deepcopy(self.asset_catalog)
            self.save_checkpoint()
            names = ", ".join(self.asset_catalog.keys()) or "none"
            emitted_u: list[tuple[str, str, dict[str, Any]]] = [
                (
                    "simulation_environment",
                    f"Updated asset catalog ({names}).",
                    copy.deepcopy(self.environment),
                )
            ]
            if rebound:
                emitted_u.extend(
                    self.advance_kernel(substeps=1, summary=f"Applied asset '{target_aid}'", auto_seed=False)
                )
            return emitted_u

        if act == "evolve_asset":
            if self.environment is None:
                self.build_environment_event({"biome": "custom", "title": "Simulation World"})
            assert self.environment is not None
            base_id = sanitize_asset_id(payload.get("base_asset_id") or payload.get("asset_id") or "")
            if base_id not in self.asset_catalog:
                raise ValueError(f"Base asset not found in catalog: {base_id}")
            new_id = sanitize_asset_id(payload.get("new_asset_id") or base_id)
            evolved = clone_and_mutate_asset(
                self.asset_catalog[base_id],
                dict(payload.get("mutations") or payload),
                new_asset_id=new_id,
            )
            self.asset_catalog[new_id] = evolved
            rebound = False
            if isinstance(payload.get("rebind_kind"), str) and payload["rebind_kind"].strip():
                rk = normalize_kind_key(payload["rebind_kind"])
                for ent in self.entity_states.values():
                    if normalize_kind_key(str(ent.get("kind") or "")) == rk and not ent.get("locked"):
                        ent["asset_id"] = new_id
                        rebound = True
            for eid in payload.get("rebind_ids") or []:
                if eid in self.entity_states:
                    self.entity_states[eid]["asset_id"] = new_id
                    rebound = True
            for st in self.environment.get("structures") or []:
                if isinstance(st, dict) and st.get("id") in (payload.get("rebind_ids") or []):
                    st["asset_id"] = new_id
            self.environment["asset_catalog"] = copy.deepcopy(self.asset_catalog)
            self.save_checkpoint()
            emitted_ev: list[tuple[str, str, dict[str, Any]]] = [
                (
                    "simulation_environment",
                    f"Evolved asset '{base_id}' -> '{new_id}'.",
                    copy.deepcopy(self.environment),
                )
            ]
            if rebound:
                emitted_ev.extend(
                    self.advance_kernel(substeps=1, summary=f"Evolved asset {base_id} -> {new_id}", auto_seed=False)
                )
            return emitted_ev

        if act == "spawn":
            if self.environment is None:
                self.build_environment_event({"biome": "research_lab", "title": "Sandbox World"})
            env_ref = self.environment or {}
            ground_style = str(env_ref.get("ground_style") or "terrain")
            ex, ez = self._map_xz(payload.get("x"), payload.get("z"), 0.0, 0.0, margin=0.92)
            base_y = (
                0.0
                if self.volumetric
                else sample_terrain_y(
                    ex,
                    ez,
                    ground_style=ground_style,
                    scene_rx=self.scene_rx,
                    scene_rz=self.scene_rz,
                    terrain_seed=self.terrain_seed,
                    terrain_roughness=self.terrain_roughness,
                    elevation_grid=self.elevation_grid,
                )
                + 0.1
            )
            ey = self._clamp_y(payload.get("y"), base_y)
            raw_kind = payload.get("kind") or env_ref.get("default_actor_kind") or "entity"
            kind = sanitize_kind_name(raw_kind)
            eid = str(
                payload.get("entity_id")
                or payload.get("id")
                or f"ent_{len(self.entity_states) + 1}_{self.tick}"
            )[:40]
            has_motion_solver = any(
                s in ("gravity_orbital", "electrostatics", "kinetics_thermodynamics", "ecology_trophic")
                for s in self.active_systems
            )
            default_vx = 0.4 if has_motion_solver else 0.0
            default_vz = -0.35 if has_motion_solver else 0.0
            raw_state = payload.get("state")
            if raw_state is None and not self.entity_schemas and "ecology_trophic" in self.active_systems:
                init_state: dict[str, Any] = {"energy": 95.0}
            else:
                init_state = sanitize_entity_state(raw_state or {})
            ent_obj: dict[str, Any] = {
                "id": eid,
                "kind": kind,
                "label": str(payload.get("label") or kind)[:48],
                "x": ex,
                "y": ey,
                "z": ez,
                "vx": round(float(payload["vx"]) if payload.get("vx") is not None else default_vx, 4),
                "vy": round(float(payload.get("vy") or 0.0), 4),
                "vz": round(float(payload["vz"]) if payload.get("vz") is not None else default_vz, 4),
                "mass": max(0.05, float(payload.get("mass") or 1.0)),
                "charge": float(payload.get("charge") or 0.0),
                "color": str(payload.get("color") or env_ref.get("accent_color") or "#2ec4b6"),
                "scale": max(0.2, min(3.0, float(payload.get("scale") or 0.9))),
                "state": init_state,
            }
            if isinstance(payload.get("parent_id"), str) and payload["parent_id"].strip():
                ent_obj["parent_id"] = payload["parent_id"].strip()[:40]
            raw_sp_sid = payload.get("scope_id")
            if isinstance(raw_sp_sid, str) and raw_sp_sid.strip():
                with contextlib.suppress(ValueError):
                    ent_obj["scope_id"] = sanitize_scope_id(raw_sp_sid)
            elif self.spatial_scopes:
                res_sid = resolve_entity_scope_id(ent_obj, self.spatial_scopes, self.active_scope)
                if res_sid:
                    ent_obj["scope_id"] = res_sid
            _apply_asset_refs(ent_obj, payload)
            apply_schema_to_entity(ent_obj, self.entity_schemas)
            self.entity_states[eid] = ent_obj
            step_ev = self.advance_kernel(
                substeps=1,
                summary=f"Spawned {ent_obj['label']} ({kind}) at ({ex:.1f}, {ez:.1f})",
                auto_seed=False,
            )
            return step_ev

        if act == "update_entity":
            eid = str(payload.get("entity_id") or payload.get("id") or "")
            if eid not in self.entity_states:
                raise ValueError(f"Entity not found: {eid}")
            ent = self.entity_states[eid]
            if payload.get("kind"):
                ent["kind"] = sanitize_kind_name(payload["kind"])
            if payload.get("label"):
                ent["label"] = str(payload["label"])[:48]
            if payload.get("color"):
                ent["color"] = str(payload["color"])[:32]
            if "parent_id" in payload:
                pid = payload.get("parent_id")
                if isinstance(pid, str) and pid.strip():
                    ent["parent_id"] = pid.strip()[:40]
                else:
                    ent.pop("parent_id", None)
            if "scope_id" in payload:
                spid = payload.get("scope_id")
                if isinstance(spid, str) and spid.strip():
                    ent["scope_id"] = sanitize_scope_id(spid)
                else:
                    ent.pop("scope_id", None)
            if payload.get("x") is not None or payload.get("z") is not None:
                nx, nz = self._map_xz(payload.get("x"), payload.get("z"), ent["x"], ent["z"], margin=0.92)
                ent["x"] = nx
                ent["z"] = nz
            if payload.get("y") is not None:
                ent["y"] = self._clamp_y(payload.get("y"), ent.get("y", 0.0))
            for nk in ("vx", "vy", "vz", "mass", "charge", "scale", "rotation_y"):
                if isinstance(payload.get(nk), (int, float)):
                    val_n = float(payload[nk])
                    if nk == "mass":
                        val_n = max(0.05, val_n)
                    elif nk == "scale":
                        val_n = max(0.15, min(5.0, val_n))
                    ent[nk] = round(val_n, 4)
            if isinstance(payload.get("state"), dict):
                cur_st = dict(ent.get("state") or {})
                cur_st.update(sanitize_entity_state(payload["state"]))
                ent["state"] = cur_st
            _apply_asset_refs(ent, payload)
            apply_schema_to_entity(ent, self.entity_schemas)
            return self.advance_kernel(
                substeps=1,
                summary=str(payload.get("summary") or f"Updated {ent.get('label') or eid}"),
                auto_seed=False,
            )

        if act == "remove_entity":
            eid = str(payload.get("entity_id") or payload.get("id") or "")
            removed_ent = self.entity_states.pop(eid, None)
            for other in self.entity_states.values():
                if other.get("parent_id") == eid:
                    other.pop("parent_id", None)
            label = (removed_ent or {}).get("label") or eid
            return self.advance_kernel(
                substeps=1,
                summary=f"Removed {label}",
                auto_seed=False,
            )

        if act == "brush_field":
            if self.environment is None:
                self.build_environment_event({"biome": "research_lab", "title": "Field Sandbox"})
            bx = float(payload.get("x") or 0.0) / max(1.0, self.scene_rx)
            bz = float(payload.get("z") or 0.0) / max(1.0, self.scene_rz)
            delta = max(-1.0, min(1.0, float(payload.get("delta") or 0.45)))
            self.kernel.inject_field_pulse(norm_x=bx, norm_z=bz, delta=delta)
            return self.advance_kernel(
                substeps=2,
                summary=(
                    f"Applied field pulse ({delta:+.2f}) near "
                    f"({payload.get('x', 0):.1f}, {payload.get('z', 0):.1f})"
                ),
                auto_seed=bool(not self.entity_states),
            )

        if act == "impulse":
            eid = str(payload.get("entity_id") or "")
            if eid in self.entity_states:
                ent = self.entity_states[eid]
                ent["vx"] = round(float(ent.get("vx") or 0.0) + float(payload.get("dvx") or 1.2), 4)
                ent["vy"] = round(float(ent.get("vy") or 0.0) + float(payload.get("dvy") or 0.0), 4)
                ent["vz"] = round(float(ent.get("vz") or 0.0) + float(payload.get("dvz") or 0.8), 4)
            return self.advance_kernel(
                substeps=3, summary=f"Applied impulse to {eid}", auto_seed=False
            )

        if act == "fork":
            raw_at = payload.get("at_tick")
            req_tick = self.tick if raw_at is None else int(raw_at)
            if req_tick not in self.checkpoints and self.checkpoints:
                req_tick = min(self.checkpoints.keys(), key=lambda t: abs(t - req_tick))
            snap = self.checkpoints.get(req_tick)
            emitted_fork: list[tuple[str, str, dict[str, Any]]] = []
            if snap is not None:
                self.tick = int(snap["tick"])
                self.entity_states = copy.deepcopy(snap["entity_states"])
                self.actor_states = copy.deepcopy(snap["actor_states"])
                self.actor_vitals = copy.deepcopy(snap["actor_vitals"])
                self.parameters = dict(snap["parameters"])
                if isinstance(snap.get("active_systems"), list):
                    self.active_systems = list(snap["active_systems"])
                if isinstance(snap.get("entity_schemas"), dict):
                    self.entity_schemas = copy.deepcopy(snap["entity_schemas"])
                if isinstance(snap.get("observation_lens"), dict):
                    self.observation_lens = copy.deepcopy(snap["observation_lens"])
                if isinstance(snap.get("spatial_scopes"), dict):
                    self.spatial_scopes = copy.deepcopy(snap["spatial_scopes"])
                self.active_scope = snap.get("active_scope")
                if isinstance(snap.get("environment_schema"), dict):
                    self.environment_schema = copy.deepcopy(snap["environment_schema"])
                if isinstance(snap.get("environment_state"), dict):
                    self.environment_state = copy.deepcopy(snap["environment_state"])
                if isinstance(snap.get("asset_catalog"), dict):
                    self.asset_catalog = copy.deepcopy(snap["asset_catalog"])
                self.elevation_grid = copy.deepcopy(snap.get("elevation_grid"))
                self.surface_grid = copy.deepcopy(snap.get("surface_grid"))
                self.terrain_palette = list(snap["terrain_palette"]) if isinstance(snap.get("terrain_palette"), list) else None
                if isinstance(snap.get("custom_rules"), list):
                    self.custom_rules = self.kernel.sync_rules(snap["custom_rules"])
                self.last_metrics = dict(snap["last_metrics"])
                self.kernel.field_grid = snap["field_grid"].copy()
                snap_env = snap.get("environment")
                if isinstance(snap_env, dict):
                    env_copy: dict[str, Any] = copy.deepcopy(snap_env)
                    self.environment = env_copy
                    env_event_payload = copy.deepcopy(env_copy)
                    env_event_payload["forked_at_tick"] = req_tick
                    emitted_fork.append(
                        (
                            "simulation_environment",
                            f"Forked simulation world at Tick {req_tick}.",
                            env_event_payload,
                        )
                    )
                for stale_t in [t for t in self.checkpoints if t > req_tick]:
                    self.checkpoints.pop(stale_t, None)
            emitted_fork.append(
                self.build_finding_event(
                    {
                        "kind": "overseer",
                        "summary": f"Timeline forked cleanly from Tick {req_tick}."[:200],
                    },
                    source_id="orriven",
                    actor_name="Orriven (Overseer)",
                )
            )
            emitted_fork.extend(
                self.advance_kernel(
                    substeps=2,
                    summary=f"Fork branch initialized from Tick {req_tick}",
                    auto_seed=False,
                )
            )
            return emitted_fork

        if act == "set_view_mode":
            self.view_mode = _normalize_view_mode(payload.get("view_mode"))
            if self.environment is None:
                self.build_environment_event({"biome": "custom", "title": "Simulation World"})
            assert self.environment is not None
            self.environment["view_mode"] = self.view_mode
            self.save_checkpoint()
            return [
                (
                    "simulation_environment",
                    f"Switched viewport to {self.view_mode.upper()} mode.",
                    copy.deepcopy(self.environment),
                )
            ]

        if act == "update_hud":
            if self.environment is None:
                self.build_environment_event({"biome": "custom", "title": "Simulation World"})
            assert self.environment is not None
            self.custom_hud = _sanitize_custom_hud(payload.get("custom_hud") or payload)
            self.environment["custom_hud"] = copy.deepcopy(self.custom_hud)
            self.save_checkpoint()
            return [
                (
                    "simulation_environment",
                    "Updated custom in-simulation HUD & menu layout.",
                    copy.deepcopy(self.environment),
                )
            ]

        if act == "draw_2d":
            if self.environment is None:
                self.build_environment_event(
                    {"biome": "custom", "title": "2D Canvas Simulation", "view_mode": "2d"}
                )
            assert self.environment is not None
            items = _sanitize_draw_2d(payload.get("draw_2d") or payload.get("items"))
            if payload.get("merge") and self.draw_2d:
                self.draw_2d = [*self.draw_2d, *items][-240:]
            else:
                self.draw_2d = items
            self.environment["draw_2d"] = list(self.draw_2d)
            if payload.get("view_mode"):
                self.view_mode = _normalize_view_mode(payload.get("view_mode"))
                self.environment["view_mode"] = self.view_mode
            self.save_checkpoint()
            return [
                (
                    "simulation_environment",
                    f"Updated 2D draw layer ({len(self.draw_2d)} primitives).",
                    copy.deepcopy(self.environment),
                )
            ]

        if act == "custom_action":
            hook_id = str(payload.get("action_id") or payload.get("hook") or "action")
            hook_val = payload.get("value")
            emitted_hook: list[tuple[str, str, dict[str, Any]]] = []
            if self.workspace_dir is not None and has_custom_sim_model(self.workspace_dir):
                hook_res = run_sim_model_hook(
                    self.workspace_dir,
                    hook="action",
                    payload={
                        "action_id": hook_id,
                        "value": hook_val,
                        "state": {
                            "tick": self.tick,
                            "environment": self.environment or {},
                            "parameters": self.parameters,
                            "entities": list(self.entity_states.values()),
                            "metrics": self.last_metrics,
                            "custom_data": self.custom_data,
                        },
                    },
                )
                if hook_res.get("ok") and isinstance(hook_res.get("result"), dict):
                    delta = hook_res["result"]
                    self._apply_script_delta(delta, metrics=self.last_metrics)
                    action_sum = str(delta.get("summary") or f"Action '{hook_id}' executed")[:200]
                    emitted_hook.append(
                        self.build_finding_event(
                            {"kind": "overseer", "summary": action_sum},
                            source_id="sim_model",
                            actor_name="Simulation Script",
                        )
                    )
                    emitted_hook.extend(
                        self.advance_kernel(substeps=1, summary=action_sum, auto_seed=False)
                    )
                    return emitted_hook
                if not hook_res.get("ok"):
                    err_txt = str(hook_res.get("error") or f"Action '{hook_id}' script error")[:200]
                    return [
                        self.build_finding_event(
                            {"kind": "overseer", "summary": f"sim_model.py on_action failed: {err_txt}"},
                            source_id="sim_model",
                            actor_name="Simulation Script",
                        )
                    ]

            emitted_hook.append(
                self.build_finding_event(
                    {"kind": "overseer", "summary": f"Triggered HUD action '{hook_id}'"},
                    source_id="orriven",
                    actor_name="HUD Control",
                )
            )
            emitted_hook.extend(self.advance_kernel(substeps=2, auto_seed=False))
            return emitted_hook

        raise ValueError(f"Unsupported simulation control action: {action}")

    def rehydrate_from_events(self, events: list[dict[str, Any]]) -> None:
        """Rebuild controller state, entities, params, field, and checkpoints from DB events."""
        for ev in events:
            et = str(ev.get("event_type") or "")
            p = ev.get("payload")
            if not isinstance(p, dict):
                continue
            if et == "simulation_environment":
                if p.get("reset") is True:
                    self.entity_states.clear()
                    self.actor_states.clear()
                    self.checkpoints.clear()
                    self.tick = 0
                    self.step_count = 0
                elif isinstance(p.get("forked_at_tick"), int):
                    fork_t = int(p["forked_at_tick"])
                    self.tick = fork_t
                    for stale_t in [t for t in self.checkpoints if t > fork_t]:
                        self.checkpoints.pop(stale_t, None)
                self.environment = copy.deepcopy(p)
                self.scene_rx = float(p.get("scene_rx") or p.get("floor_radius") or 6.5)
                self.scene_rz = float(p.get("scene_rz") or p.get("floor_radius") or 6.5)
                self.volumetric = bool(
                    p.get("ground_style") in _VOLUMETRIC_GROUND_STYLES
                    or p.get("terrain_shape") == "sphere"
                    or p.get("scale") in _VOLUMETRIC_SCALES
                )
                self.terrain_seed = int(p.get("terrain_seed") or 42)
                self.terrain_roughness = float(p.get("terrain_roughness") or 0.32)
                if isinstance(p.get("active_systems"), list):
                    self.active_systems = resolve_active_systems(
                        mode=str(p.get("simulation_mode") or "observational"),
                        scale=str(p.get("scale") or "human_scale"),
                        laws=list(p.get("laws") or []),
                        explicit_systems=[str(x) for x in p["active_systems"]],
                    )
                else:
                    self.active_systems = resolve_active_systems(
                        mode=str(p.get("simulation_mode") or "observational"),
                        scale=str(p.get("scale") or "human_scale"),
                        laws=list(p.get("laws") or []),
                    )
                if isinstance(p.get("parameters"), dict):
                    self.parameters = {
                        str(k): float(v)
                        for k, v in p["parameters"].items()
                        if isinstance(v, (int, float))
                    }
                else:
                    mode = str(p.get("simulation_mode") or "observational")
                    scale = str(p.get("scale") or "human_scale")
                    self.parameters, self.param_specs = build_parameter_manifest(
                        mode=mode, scale=scale, laws=list(p.get("laws") or [])
                    )
                if isinstance(p.get("param_specs"), list):
                    self.param_specs = list(p["param_specs"])
                if isinstance(p.get("entity_schemas"), dict):
                    self.entity_schemas = normalize_entity_schemas(p["entity_schemas"])
                if isinstance(p.get("observation_lens"), dict):
                    self.observation_lens = normalize_observation_lens(p["observation_lens"])
                if isinstance(p.get("spatial_scopes"), dict):
                    self.spatial_scopes = normalize_spatial_scopes(p["spatial_scopes"])
                else:
                    self.spatial_scopes = {}
                raw_act_sc = p.get("active_scope")
                self.active_scope = (
                    sanitize_scope_id(raw_act_sc)
                    if isinstance(raw_act_sc, str) and raw_act_sc.strip()
                    else None
                )
                self.environment_schema = normalize_env_schema(p.get("environment_schema"))
                self.environment_state = sanitize_env_state(p.get("environment_state"))
                self.asset_catalog = normalize_asset_catalog(p.get("asset_catalog"))
                self.elevation_grid = normalize_elevation_grid(p.get("elevation_grid"))
                self.surface_grid = normalize_surface_grid(p.get("surface_grid"))
                self.terrain_palette = normalize_terrain_palette(p.get("terrain_palette"))
                if isinstance(p.get("custom_rules"), list):
                    self.custom_rules = self.kernel.sync_rules(p["custom_rules"])
                if isinstance(p.get("field_grid"), list):
                    try:
                        self.kernel.field_grid = np.array(p["field_grid"], dtype=float)
                    except Exception:
                        self.kernel.reset_field_for_mode(
                            str(p.get("simulation_mode") or "observational")
                        )
                if p.get("view_mode"):
                    self.view_mode = _normalize_view_mode(p.get("view_mode"))
                if isinstance(p.get("draw_2d"), list):
                    self.draw_2d = _sanitize_draw_2d(p.get("draw_2d"))
                if isinstance(p.get("custom_hud"), dict):
                    self.custom_hud = _sanitize_custom_hud(p.get("custom_hud"))
                self._index_zones(list(p.get("zones") or []))
                self.save_checkpoint()
            elif et == "simulation_step":
                if isinstance(p.get("tick"), int):
                    self.tick = max(self.tick, int(p["tick"]))
                for mv in p.get("actor_moves") or []:
                    if isinstance(mv, dict):
                        self._record_actor_state(
                            mv, default_name=str(mv.get("actor_id") or "actor")
                        )
                ents = p.get("entities")
                if isinstance(ents, list) and ents:
                    self.entity_states = {
                        str(e["id"]): copy.deepcopy(e)
                        for e in ents
                        if isinstance(e, dict) and e.get("id")
                    }
                if isinstance(p.get("field_grid"), list):
                    with contextlib.suppress(Exception):
                        self.kernel.field_grid = np.array(p["field_grid"], dtype=float)
                if isinstance(p.get("draw_2d"), list):
                    self.draw_2d = _sanitize_draw_2d(p.get("draw_2d"))
                if isinstance(p.get("metrics"), dict):
                    self.last_metrics.update(p["metrics"])
                self._apply_env_step_updates(
                    {
                        "env_patch": p.get("environment_patch"),
                        "environment_state": p.get("environment_state"),
                        "scope_environments": p.get("scope_environments"),
                    }
                )
                if p.get("asset_catalog") is not None:
                    self.asset_catalog = normalize_asset_catalog(p["asset_catalog"])
                    if self.environment is not None:
                        self.environment["asset_catalog"] = copy.deepcopy(self.asset_catalog)
                if p.get("elevation_grid") is not None:
                    self.elevation_grid = normalize_elevation_grid(p["elevation_grid"])
                    if self.environment is not None and self.elevation_grid is not None:
                        self.environment["elevation_grid"] = copy.deepcopy(self.elevation_grid)
                if p.get("surface_grid") is not None:
                    self.surface_grid = normalize_surface_grid(p["surface_grid"])
                    if self.environment is not None and self.surface_grid is not None:
                        self.environment["surface_grid"] = copy.deepcopy(self.surface_grid)
                if p.get("terrain_palette") is not None:
                    self.terrain_palette = normalize_terrain_palette(p["terrain_palette"])
                    if self.environment is not None and self.terrain_palette is not None:
                        self.environment["terrain_palette"] = list(self.terrain_palette)
                if isinstance(p.get("structures"), list) and self.environment is not None:
                    self.environment["structures"] = copy.deepcopy(p["structures"])
                if isinstance(p.get("zones"), list) and self.environment is not None:
                    self.environment["zones"] = copy.deepcopy(p["zones"])
                    self._index_zones(self.environment["zones"])
                self.step_count += 1
                self.save_checkpoint()
            elif et == "simulation_finding":
                self.findings_log = [*self.findings_log[-39:], copy.deepcopy(p)]

    def build_finding_event(
        self,
        args: dict[str, Any],
        *,
        source_id: str,
        actor_name: str,
    ) -> tuple[str, str, dict[str, Any]]:
        """Record a structured simulation finding, thinking, or behavior report."""
        raw_kind = str(args.get("kind") or "finding").strip().lower()
        kind = (
            raw_kind
            if raw_kind in ("finding", "thinking", "behavior", "hypothesis", "overseer")
            else "finding"
        )
        summary_text = str(args.get("summary") or "Observation recorded")[:200]
        details = str(args.get("details") or "")[:400]
        zone = str(args.get("zone") or "")[:60]
        metrics: dict[str, Any] = {}
        if isinstance(args.get("metrics"), dict):
            for k, v in list(args["metrics"].items())[:8]:
                if isinstance(v, (int, float, str, bool)):
                    metrics[str(k)[:32]] = round(v, 4) if isinstance(v, float) else v
        if metrics:
            self.last_metrics.update(metrics)

        entry = {
            "tick": self.tick,
            "actor_id": source_id,
            "actor_name": actor_name,
            "kind": kind,
            "summary": summary_text,
            "details": details,
            "zone": zone,
            "metrics": metrics,
        }
        self.findings_log = [*self.findings_log[-39:], entry]
        formatted = f"[{kind.upper()}] {actor_name}: {summary_text}"
        return "simulation_finding", formatted, entry

    def apply_perturbation(
        self,
        args: dict[str, Any],
        *,
        source_id: str = "orriven",
        actor_name: str = "Orriven (Overseer)",
    ) -> list[tuple[str, str, dict[str, Any]]]:
        """Inject an Overseer scenario event/perturbation into environment and findings stream."""
        emitted: list[tuple[str, str, dict[str, Any]]] = []
        has_env_patch = bool(
            args.get("structures")
            or args.get("zones")
            or args.get("remove_ids")
            or args.get("ground_color")
        )
        if has_env_patch and self.environment is not None:
            emitted.append(
                self.build_update_environment_event(
                    args, source_id=source_id, actor_name=actor_name
                )
            )
        metrics = args.get("metrics") if isinstance(args.get("metrics"), dict) else None
        emitted.append(
            self.build_finding_event(
                {
                    "kind": "overseer",
                    "summary": str(args.get("summary") or "Overseer perturbation applied.")[:200],
                    "details": str(args.get("details") or "")[:400],
                    "zone": str(args.get("zone") or "")[:60],
                    "metrics": metrics,
                },
                source_id=source_id,
                actor_name=actor_name,
            )
        )
        return emitted

    def format_live_state(
        self,
        peer_id_to_name: dict[str, str] | None = None,
        *,
        self_agent_id: str = "",
    ) -> str:
        """Render a concise live snapshot of world layout, actors, metrics, and findings."""
        if self.environment is None:
            return ""
        env = self.environment
        dims = env.get("dimensions_label") or f"r={env.get('floor_radius', 6.5)}"
        laws_str = ", ".join(env.get("laws") or [])
        lines = [
            (
                f"World: '{env.get('title', 'Simulation')}' "
                f"(view={self.view_mode}, scale={env.get('scale', 'human_scale')}, "
                f"mode={env.get('simulation_mode', 'observational')}, "
                f"biome={env.get('biome')}, ground={env.get('ground_style')}, "
                f"shape={env.get('terrain_shape')}, dims={dims}, tick={self.tick})"
            )
        ]
        if self.observation_lens:
            lens_parts = [
                str(self.observation_lens.get("name") or ""),
                str(self.observation_lens.get("focus") or ""),
            ]
            if self.observation_lens.get("domains"):
                lens_parts.append("domains=" + ",".join(self.observation_lens["domains"]))
            lens_str = " | ".join(p for p in lens_parts if p)
            if lens_str:
                lines.append(f"Observation lens: {lens_str} (solvers={self.active_systems})")
        if self.spatial_scopes:
            scope_counts: dict[str, int] = {}
            for ent_sc in self.entity_states.values():
                sid = resolve_entity_scope_id(ent_sc, self.spatial_scopes, self.active_scope)
                if sid:
                    scope_counts[sid] = scope_counts.get(sid, 0) + 1
            sc_lines: list[str] = []
            for sid, sc in list(self.spatial_scopes.items())[:10]:
                active_tag = " [ACTIVE]" if sid == self.active_scope else ""
                parent_tag = f" parent={sc['parent_scope']}" if sc.get("parent_scope") else ""
                unit_tag = (
                    f" scale={sc.get('scale_unit', '')}"
                    + (f"/{sc['time_unit']}" if sc.get("time_unit") else "")
                    if sc.get("scale_unit") or sc.get("time_unit")
                    else ""
                )
                env_sample = ", ".join(
                    f"{ek}={ev}" for ek, ev in list((sc.get("environment") or {}).items())[:5]
                )
                env_tag = f" env=[{env_sample}]" if env_sample else ""
                kinds_tag = (
                    f" kinds={sc['entity_kinds'][:4]}" if sc.get("entity_kinds") else ""
                )
                sc_lines.append(
                    f"  - {sid}{active_tag} ({sc.get('label', sid)}): "
                    f"entities={scope_counts.get(sid, 0)}{parent_tag}{unit_tag}{kinds_tag}{env_tag}"
                )
            lines.append("Spatial scopes:\n" + "\n".join(sc_lines))
        elif self.environment_state:
            es_str = ", ".join(f"{ek}={ev}" for ek, ev in list(self.environment_state.items())[:8])
            lines.append(f"Environment state: {es_str}")
        if self.entity_schemas:
            schema_strs: list[str] = []
            for s in list(self.entity_schemas.values())[:10]:
                attr_desc = ", ".join(
                    f"{a['name']}:{a['type']}"
                    + (
                        f"[{a.get('min', '')}..{a.get('max', '')}]"
                        if "min" in a or "max" in a
                        else ""
                    )
                    for a in (s.get("attributes") or [])[:8]
                )
                parent_hint = (
                    f" child_of={s['parent_kinds']}" if s.get("parent_kinds") else ""
                )
                schema_strs.append(f"{s['kind']}({attr_desc}){parent_hint}")
            lines.append("Entity schemas: " + " ; ".join(schema_strs))
        if self.custom_rules:
            r_str = " ; ".join(str(r.get("label") or r.get("expr")) for r in self.custom_rules[:10])
            lines.append(f"Active rules ({len(self.custom_rules)}): {r_str}")
        hud_panels = (self.custom_hud or {}).get("panels") or []
        if hud_panels:
            panel_desc = ", ".join(str(p.get("title") or p.get("id")) for p in hud_panels[:6])
            lines.append(f"Custom HUD panels ({len(hud_panels)}): {panel_desc}")
        if self.draw_2d:
            lines.append(f"2D draw layer: {len(self.draw_2d)} primitives active")
        if self.asset_catalog:
            cat_desc = ", ".join(
                f"{aid}[{'3d' if a.get('mesh_parts') or a.get('model_url') else '2d' if a.get('vector_2d') or a.get('sprite_url') else 'ref'}]"
                for aid, a in list(self.asset_catalog.items())[:14]
            )
            lines.append(f"Asset catalog ({len(self.asset_catalog)}): {cat_desc}")
        if self.elevation_grid:
            lines.append(
                f"Custom elevation grid: {len(self.elevation_grid)}x{len(self.elevation_grid[0])}"
            )
        if laws_str:
            lines.append(f"Governing laws: {laws_str}")
        zones = env.get("zones") or []
        if zones:
            z_str = ", ".join(
                (
                    f"{z.get('id')}='{z.get('label')}'@"
                    f"({z.get('x')},{z.get('y')},{z.get('z')})"
                    if self.volumetric
                    else f"{z.get('id')}='{z.get('label')}'@({z.get('x')},{z.get('z')})"
                )
                for z in zones[:10]
            )
            lines.append(f"Zones: {z_str}")
        structs = env.get("structures") or []
        if structs:
            s_str = ", ".join(f"{s.get('id')}({s.get('shape')})" for s in structs[:14])
            lines.append(f"Structures ({len(structs)}): {s_str}")
        if self.last_metrics:
            metrics_str = ", ".join(f"{k}={v}" for k, v in self.last_metrics.items())
            lines.append(f"Latest metrics: {metrics_str}")
        if self.actor_states:
            actor_lines = []
            for aid, st in list(self.actor_states.items())[:10]:
                label = (peer_id_to_name or {}).get(aid) or st.get("name") or aid
                you = " (YOU)" if aid == self_agent_id else ""
                loc = st.get("zone") or (
                    f"({st.get('x')},{st.get('y')},{st.get('z')})"
                    if self.volumetric
                    else f"({st.get('x')},{st.get('z')})"
                )
                kind_tag = f"[{st['actor_kind']}]" if st.get("actor_kind") else ""
                goal_tag = f" (goal={st['goal']})" if st.get("goal") else ""
                vitals = self.actor_vitals.get(aid) or {}
                v_tag = (
                    " [" + ", ".join(f"{k}={v}" for k, v in list(vitals.items())[:4]) + "]"
                    if vitals
                    else ""
                )
                note = f" — {st['status_note']}" if st.get("status_note") else ""
                actor_lines.append(
                    f"  - {label}{kind_tag}{you}: {st.get('behavior')} @ {loc}"
                    f"{goal_tag}{v_tag}{note}"
                )
            lines.append("Actors in world:\n" + "\n".join(actor_lines))
        if self.entity_states:
            ent_lines: list[str] = []
            for e in list(self.entity_states.values())[:14]:
                st_sample = ", ".join(
                    f"{sk}={sv}" for sk, sv in list((e.get("state") or {}).items())[:5]
                )
                parent_tag = f" in {e['parent_id']}" if e.get("parent_id") else ""
                scope_tag = f" @{e['scope_id']}" if e.get("scope_id") and len(self.spatial_scopes) > 1 else ""
                st_tag = f" [{st_sample}]" if st_sample else ""
                ent_lines.append(
                    f"{e.get('id')}({e.get('kind')}{parent_tag}{scope_tag})@({e.get('x')},{e.get('y')},{e.get('z')}){st_tag}"
                )
            lines.append("Entities: " + " | ".join(ent_lines))
        if self.findings_log:
            f_lines = [
                f"  - [{f['kind']}] {f['actor_name']}: {f['summary']}"
                for f in self.findings_log[-6:]
            ]
            lines.append("Recent findings & observations:\n" + "\n".join(f_lines))
        return "\n".join(lines)
