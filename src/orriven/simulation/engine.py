"""Deterministic & stochastic multi-domain simulation kernels (physics, bio, social, discrete)."""

from __future__ import annotations

import contextlib
import copy
import math
import random
from typing import Any

import networkx as nx
import numpy as np
import simpy

from orriven.simulation.assets import sample_elevation_grid
from orriven.simulation.schema import (
    TOP_LEVEL_NUMERIC_ATTRS,
    TOP_LEVEL_TEXT_ATTRS,
    apply_env_schema_dict,
    apply_schema_to_entity,
    apply_scope_env_schema,
    build_scope_rule_vars,
    coerce_and_clamp_value,
    compile_safe_rule_expr,
    compute_aggregate_rule_vars,
    eval_safe_rule,
    eval_safe_rule_value,
    normalize_kind_key,
    normalize_spatial_scope,
    parse_and_compile_rule,
    resolve_entity_schema,
    resolve_entity_scope_id,
    sanitize_kind_name,
    sanitize_scope_id,
    strip_compiled_rule,
)

DEFAULT_GRID_N = 16
_VISUAL_ENV_KEYS = frozenset({
    "ambient_color",
    "accent_color",
    "ground_color",
    "ground_style",
    "terrain_shape",
    "terrain_roughness",
    "view_mode",
})
_VOLUMETRIC_VIEW_STYLES = frozenset({"quantum_field", "reaction_vessel", "space_void"})
_VOLUMETRIC_VIEW_SCALES = frozenset({"quantum", "atomic", "molecular", "planetary", "cosmic"})

__all__ = [
    "SimulationKernel",
    "build_parameter_manifest",
    "compile_safe_rule_expr",
    "eval_safe_rule",
    "eval_safe_rule_value",
    "sample_terrain_y",
]


def sample_terrain_y(
    x: float,
    z: float,
    *,
    ground_style: str = "terrain",
    scene_rx: float = 6.5,
    scene_rz: float = 6.5,
    terrain_seed: int = 42,
    terrain_roughness: float = 0.32,
    elevation_grid: list[list[float]] | None = None,
) -> float:
    """Deterministic continuous elevation model shared between solver and 3D terrain."""
    if ground_style in ("quantum_field", "reaction_vessel", "space_void"):
        return 0.0
    if elevation_grid is not None and len(elevation_grid) >= 2:
        return sample_elevation_grid(elevation_grid, x, z, scene_rx=scene_rx, scene_rz=scene_rz)
    if ground_style in ("grid_floor", "urban_pavement"):
        return 0.0
    nx_c = x / max(1.0, scene_rx)
    nz_c = z / max(1.0, scene_rz)
    phase = (terrain_seed % 97) * 0.17
    ridge = (
        math.sin(nx_c * 3.1 + phase) * math.cos(nz_c * 2.7 - phase * 0.5) * 0.45
        + math.sin((nx_c + nz_c) * 4.8 + phase * 1.3) * 0.22
        + math.cos((nx_c * 2.1 - nz_c * 3.4) + phase * 0.7) * 0.14
    )
    if ground_style == "ocean_island":
        r = math.hypot(nx_c, nz_c)
        island_dome = max(-0.18, (1.0 - r * r * 1.15) * 0.55)
        return round(max(-0.18, island_dome + ridge * terrain_roughness * 0.65), 4)
    if ground_style == "water_basin":
        r = math.hypot(nx_c, nz_c)
        return round(-0.22 * max(0.0, 1.0 - r * r) + ridge * 0.06, 4)
    return round(ridge * terrain_roughness, 4)


_PASSABLE_STRUCTURE_SHAPES = frozenset({
    "path",
    "road",
    "bridge",
    "river",
    "stream",
    "pond",
    "beacon",
    "portal",
})


def _extract_structure_obstacles(
    structures: list[dict[str, Any]],
) -> tuple[list[tuple[float, float, float]], list[tuple[float, float, float, float, float]]]:
    """Extract circle and line-segment colliders from non-passable world structures."""
    points_obs: list[tuple[float, float, float]] = []
    segs_obs: list[tuple[float, float, float, float, float]] = []
    for st in structures:
        if not isinstance(st, dict):
            continue
        sh = str(st.get("shape") or "").strip().lower()
        if sh in _PASSABLE_STRUCTURE_SHAPES:
            continue
        half_w = max(0.08, float(st.get("width") or 0.24) * 0.5)
        raw_pts = st.get("points")
        if isinstance(raw_pts, list) and len(raw_pts) >= 2:
            for i in range(len(raw_pts) - 1):
                a, b = raw_pts[i], raw_pts[i + 1]
                if not (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple))):
                    continue
                if len(a) < 2 or len(b) < 2:
                    continue
                ax = float(a[0])
                az = float(a[2] if len(a) >= 3 else a[1])
                bx = float(b[0])
                bz = float(b[2] if len(b) >= 3 else b[1])
                segs_obs.append((ax, az, bx, bz, half_w))
        elif st.get("end_x") is not None and st.get("end_z") is not None:
            segs_obs.append(
                (
                    float(st.get("x") or 0.0),
                    float(st.get("z") or 0.0),
                    float(st["end_x"]),
                    float(st["end_z"]),
                    half_w,
                )
            )
        else:
            w = float(st.get("width") or 0.0)
            d = float(st.get("depth") or 0.0)
            rad = max(w, d) * 0.5 if (w > 0 or d > 0) else 0.42 * float(st.get("scale") or 1.0)
            points_obs.append((float(st.get("x") or 0.0), float(st.get("z") or 0.0), max(0.12, rad)))
    return points_obs, segs_obs


def _segments_intersect_2d(
    p0x: float,
    p0z: float,
    p1x: float,
    p1z: float,
    q0x: float,
    q0z: float,
    q1x: float,
    q1z: float,
) -> tuple[bool, float, float]:
    """Return `(hit, ix, iz)` if 2D movement segment intersects wall segment."""
    rx, rz = p1x - p0x, p1z - p0z
    sx, sz = q1x - q0x, q1z - q0z
    denom = rx * sz - rz * sx
    if abs(denom) < 1e-8:
        return False, q0x, q0z
    qpx, qpz = q0x - p0x, q0z - p0z
    t = (qpx * sz - qpz * sx) / denom
    u = (qpx * rz - qpz * rx) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return True, q0x + u * sx, q0z + u * sz
    return False, q0x, q0z


def _resolve_segment_collision(
    prev_x: float,
    prev_z: float,
    px: float,
    pz: float,
    vx: float,
    vz: float,
    ax: float,
    az: float,
    bx: float,
    bz: float,
    clearance: float,
) -> tuple[float, float, float, float] | None:
    """Swept + radial collision against a wall/line segment, preserving the incoming side."""
    abx, abz = bx - ax, bz - az
    len2 = abx * abx + abz * abz
    seg_len = math.sqrt(len2) or 1.0
    perp_x, perp_z = -abz / seg_len, abx / seg_len
    crossed, ix, iz = _segments_intersect_2d(prev_x, prev_z, px, pz, ax, az, bx, bz)

    t = 0.0 if len2 <= 1e-8 else max(0.0, min(1.0, ((px - ax) * abx + (pz - az) * abz) / len2))
    cx, cz = ax + t * abx, az + t * abz
    dx, dz = px - cx, pz - cz
    dist = math.hypot(dx, dz)
    if not crossed and dist >= clearance:
        return None

    prev_side = (prev_x - ax) * perp_x + (prev_z - az) * perp_z
    sgn = 1.0 if prev_side >= 0.0 else -1.0
    if crossed or dist < 1e-5:
        anchor_x, anchor_z = (ix, iz) if crossed else (cx, cz)
        nx, nz = perp_x * sgn, perp_z * sgn
    else:
        anchor_x, anchor_z = cx, cz
        nx, nz = dx / dist, dz / dist

    new_x = anchor_x + nx * (clearance + 0.02)
    new_z = anchor_z + nz * (clearance + 0.02)
    vn = vx * nx + vz * nz
    if vn < 0.0:
        vx -= 1.6 * vn * nx
        vz -= 1.6 * vn * nz
    return new_x, new_z, vx, vz


def _spec(
    key: str,
    label: str,
    lo: float,
    hi: float,
    step: float,
    default: float,
    unit: str = "",
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "min": lo,
        "max": hi,
        "step": step,
        "default": default,
        "unit": unit,
    }


def build_parameter_manifest(
    *,
    mode: str,
    scale: str,
    laws: list[str] | None = None,
    active_systems: list[str] | None = None,
) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Return composable numeric parameters & slider metadata across all active systems."""
    from orriven.simulation.profiles import resolve_active_systems

    resolved_systems = set(
        resolve_active_systems(
            mode=mode, scale=scale, laws=laws, explicit_systems=active_systems
        )
    )
    specs_by_key: dict[str, dict[str, Any]] = {
        "time_step_dt": _spec("time_step_dt", "Timestep (dt)", 0.01, 0.25, 0.01, 0.08, "s"),
    }

    def _add(item: dict[str, Any]) -> None:
        specs_by_key.setdefault(str(item["key"]), item)

    if "gravity_orbital" in resolved_systems:
        _add(_spec("gravity_g", "Gravity G", 0.0, 6.0, 0.1, 1.4, "G*"))
        _add(_spec("central_mass", "Star Mass", 1.0, 60.0, 1.0, 18.0, "M"))
        _add(_spec("damping", "Drag", 0.0, 0.15, 0.005, 0.0))

    if "electrostatics" in resolved_systems or "kinetics_thermodynamics" in resolved_systems:
        _add(_spec("temperature_k", "Temperature", 50.0, 1200.0, 10.0, 320.0, "K"))
        _add(_spec("coulomb_k", "Coulomb k", -2.0, 5.0, 0.1, 0.9, "k*"))
        _add(_spec("reaction_rate", "Reaction Prob", 0.0, 1.0, 0.05, 0.45))
        _add(_spec("damping", "Viscosity", 0.0, 0.25, 0.01, 0.02))

    if mode == "physics" and "gravity_orbital" not in resolved_systems:
        _add(_spec("gravity_g", "Gravity g", -5.0, 25.0, 0.25, 9.81, "m/s^2"))
        _add(_spec("restitution", "Bounce", 0.0, 1.0, 0.05, 0.78))
        _add(_spec("damping", "Friction", 0.0, 0.35, 0.01, 0.03))

    if "ecology_trophic" in resolved_systems or "contagion" in resolved_systems:
        r0_default = 1.4 if "contagion" in resolved_systems else 0.0
        _add(_spec("resource_regen", "Resource Regen", 0.0, 1.5, 0.05, 0.35, "/tick"))
        _add(_spec("metabolic_burn", "Metabolic Cost", 0.02, 1.5, 0.02, 0.22, "E/s"))
        _add(_spec("predation_rate", "Predation Drive", 0.0, 2.0, 0.05, 0.85))
        _add(_spec("infection_r0", "Contagion R0", 0.0, 4.0, 0.1, r0_default))

    if "social_trust" in resolved_systems or "logistics_economy" in resolved_systems:
        _add(_spec("trust_decay", "Trust Decay", 0.0, 0.4, 0.01, 0.04, "/tick"))
        _add(_spec("rumor_radius", "Rumor Reach", 0.8, 9.0, 0.2, 3.4, "m"))
        _add(_spec("scarcity_panic", "Scarcity Stress", 0.0, 2.0, 0.05, 0.45))
        _add(_spec("tax_rate", "Tribute / Tax", 0.0, 0.8, 0.05, 0.15))

    if mode == "fictional":
        _add(_spec("gravity_g", "World Gravity", -10.0, 25.0, 0.5, 9.81, "m/s^2"))
        _add(_spec("mana_regen", "Mana Flux", 0.0, 2.0, 0.05, 0.55, "/s"))
        _add(_spec("chaos_flux", "Entropy Flux", 0.0, 1.0, 0.05, 0.25))

    specs = list(specs_by_key.values())
    params = {str(s["key"]): float(s["default"]) for s in specs}
    return params, specs


def _entity_kind_palette(kind: str) -> str:
    k = kind.lower()
    if k in ("predator", "wolf", "virus", "rival"):
        return "#fb7185"
    if k in ("prey", "deer", "herbivore", "cell", "citizen"):
        return "#34d399"
    if k in ("star", "sun"):
        return "#f59e0b"
    if k in ("planet", "moon", "atom", "electron"):
        return "#38bdf8"
    if k in ("molecule", "product"):
        return "#a78bfa"
    return "#2ec4b6"


class SimulationKernel:
    """Runs real numerical, ABM, network, and discrete simulation ticks."""

    def __init__(self, *, seed: int = 42) -> None:
        self.rng = random.Random(seed)
        self.seed = seed
        self.grid_n = DEFAULT_GRID_N
        self.field_grid = np.zeros((DEFAULT_GRID_N, DEFAULT_GRID_N), dtype=float)
        self.social_graph = nx.DiGraph()
        self.social_graphs: dict[str, nx.DiGraph] = {}
        self.compiled_rules: list[dict[str, Any]] = []

    def _get_social_graph(self, scope_key: str | None = None) -> nx.DiGraph:
        if not scope_key or scope_key == "_default":
            return self.social_graph
        return self.social_graphs.setdefault(scope_key, nx.DiGraph())

    def reset_field_for_mode(self, mode: str) -> None:
        """Initialize a spatially varying 2D scalar field appropriate to simulation genre."""
        n = self.grid_n
        y_idx, x_idx = np.mgrid[0:n, 0:n]
        cx = (x_idx - n / 2.0) / (n / 2.0)
        cz = (y_idx - n / 2.0) / (n / 2.0)
        radial = np.clip(1.0 - (cx * cx + cz * cz) * 0.6, 0.05, 1.0)
        if mode in ("ecological", "biological"):
            self.field_grid = np.clip(
                0.45 * radial + 0.25 * np.sin(cx * 3.0) * np.cos(cz * 2.5) + 0.35,
                0.05,
                1.0,
            )
        elif mode in ("chemistry", "physics"):
            self.field_grid = np.clip(0.35 + 0.45 * np.exp(-(cx * cx + cz * cz) * 2.5), 0.05, 1.0)
        elif mode in ("social", "historical", "economic"):
            self.field_grid = np.clip(0.3 + 0.5 * radial, 0.05, 1.0)
        else:
            self.field_grid = np.full((n, n), 0.35, dtype=float)

    def inject_field_pulse(
        self,
        *,
        norm_x: float,
        norm_z: float,
        delta: float = 0.45,
        radius_cells: float = 2.6,
    ) -> None:
        """Paint a circular Gaussian impulse onto the 2D spatial scalar field."""
        n = self.grid_n
        gx = (max(-1.0, min(1.0, norm_x)) * 0.5 + 0.5) * (n - 1)
        gz = (max(-1.0, min(1.0, norm_z)) * 0.5 + 0.5) * (n - 1)
        yy, xx = np.mgrid[0:n, 0:n]
        dist2 = (xx - gx) ** 2 + (yy - gz) ** 2
        kernel = delta * np.exp(-dist2 / max(0.4, radius_cells**2))
        self.field_grid = np.clip(self.field_grid + kernel, 0.0, 1.0)

    def add_custom_rule(
        self,
        *,
        target_attr: str | None = None,
        expr: str,
        when: str | None = None,
        applies_to: Any = None,
        target_scope: Any = None,
        in_scope: Any = None,
        label: str = "",
        rule_id: str | None = None,
    ) -> dict[str, Any]:
        """Compile and attach a live scoped rule across numeric, bool, or text attributes."""
        entry = parse_and_compile_rule(
            target_attr=target_attr,
            expr=expr,
            when=when,
            applies_to=applies_to,
            target_scope=target_scope,
            in_scope=in_scope,
            label=label,
            rule_id=rule_id or f"rule_{len(self.compiled_rules) + 1}",
        )
        # Ensure unique rule ID if caller omitted or collided after removals
        existing_ids = {str(r.get("id")) for r in self.compiled_rules}
        if not entry["id"] or entry["id"] in existing_ids:
            idx = len(self.compiled_rules) + 1
            while f"rule_{idx}" in existing_ids:
                idx += 1
            entry["id"] = f"rule_{idx}"
        self.compiled_rules.append(entry)
        return strip_compiled_rule(entry)

    def remove_custom_rule(self, rule_id: str) -> bool:
        """Remove a compiled rule by ID."""
        before = len(self.compiled_rules)
        self.compiled_rules = [r for r in self.compiled_rules if str(r.get("id")) != rule_id]
        return len(self.compiled_rules) < before

    def clear_custom_rules(self) -> None:
        """Remove all compiled custom rules."""
        self.compiled_rules.clear()

    def sync_rules(self, raw_rules: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        """Replace and recompile rules cleanly from persisted environment specs."""
        self.compiled_rules = []
        serialized: list[dict[str, Any]] = []
        for idx, raw in enumerate(raw_rules or []):
            if not isinstance(raw, dict) or not raw.get("expr"):
                continue
            try:
                added = self.add_custom_rule(
                    target_attr=raw.get("target"),
                    expr=str(raw["expr"]),
                    when=raw.get("when") or raw.get("condition"),
                    applies_to=raw.get("applies_to"),
                    target_scope=raw.get("scope") or raw.get("target_scope"),
                    in_scope=raw.get("in_scope"),
                    label=str(raw.get("label") or ""),
                    rule_id=str(raw.get("id") or f"rule_{idx + 1}"),
                )
                serialized.append(added)
            except ValueError:
                continue
        return serialized

    def seed_entities_if_empty(
        self,
        *,
        mode: str,
        scale: str,
        scene_rx: float,
        scene_rz: float,
        volumetric: bool,
        params: dict[str, float],
        entity_schemas: dict[str, dict[str, Any]] | None = None,
        spatial_scopes: dict[str, dict[str, Any]] | None = None,
        active_scope: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Populate initial entities from defined schemas or fallback domain defaults."""
        if entity_schemas:
            seeded_schema: dict[str, dict[str, Any]] = {}
            palette = ["#2ec4b6", "#38bdf8", "#f59e0b", "#fb7185", "#a78bfa", "#34d399"]
            r_bound = min(scene_rx, scene_rz) * 0.55
            schema_list = list(entity_schemas.values())
            idx = 0
            for s_idx, schema in enumerate(schema_list[:12]):
                kind = str(schema.get("kind") or f"type_{s_idx + 1}")
                base_color = str(schema.get("color") or palette[s_idx % len(palette)])
                count = 2 if len(schema_list) <= 4 else 1
                for copy_i in range(count):
                    idx += 1
                    ang = (idx / max(2, len(schema_list) * count)) * math.tau
                    rad = r_bound * (0.4 + (idx % 3) * 0.22)
                    eid = f"{normalize_kind_key(kind)}_{copy_i + 1}"
                    ent: dict[str, Any] = {
                        "id": eid,
                        "kind": kind,
                        "label": f"{kind} {copy_i + 1}",
                        "x": round(math.cos(ang) * rad, 3),
                        "y": round(((idx % 3) - 1) * 0.25 if volumetric else 0.1, 3),
                        "z": round(math.sin(ang) * rad, 3),
                        "vx": 0.0,
                        "vy": 0.0,
                        "vz": 0.0,
                        "mass": 1.0,
                        "charge": 0.0,
                        "color": base_color,
                        "scale": 0.85,
                        "state": {},
                    }
                    if spatial_scopes:
                        sid = resolve_entity_scope_id(ent, spatial_scopes, active_scope)
                        if sid:
                            ent["scope_id"] = sid
                    apply_schema_to_entity(ent, entity_schemas)
                    seeded_schema[eid] = ent
            if seeded_schema:
                return seeded_schema

        seeded: dict[str, dict[str, Any]] = {}
        r_bound = min(scene_rx, scene_rz) * 0.72

        if scale in ("cosmic", "planetary"):
            m_star = float(params.get("central_mass", 18.0))
            g_const = max(0.05, float(params.get("gravity_g", 1.4)))
            seeded["star_primary"] = {
                "id": "star_primary",
                "kind": "star",
                "label": "Primary Star",
                "x": 0.0,
                "y": 0.0,
                "z": 0.0,
                "vx": 0.0,
                "vy": 0.0,
                "vz": 0.0,
                "mass": m_star,
                "charge": 0.0,
                "color": "#f59e0b",
                "scale": 1.35,
            }
            radii = [r_bound * 0.36, r_bound * 0.62, r_bound * 0.88]
            names = ["Inner Rocky", "Temperate", "Outer Giant"]
            colors = ["#f97316", "#38bdf8", "#818cf8"]
            for i, rad in enumerate(radii):
                ang = i * 2.1
                v_orb = math.sqrt(max(0.05, g_const * m_star / max(0.6, rad)))
                seeded[f"planet_{i + 1}"] = {
                    "id": f"planet_{i + 1}",
                    "kind": "planet",
                    "label": names[i],
                    "x": round(math.cos(ang) * rad, 3),
                    "y": round(math.sin(ang * 0.5) * 0.12 if volumetric else 0.0, 3),
                    "z": round(math.sin(ang) * rad, 3),
                    "vx": round(-math.sin(ang) * v_orb, 4),
                    "vy": 0.0,
                    "vz": round(math.cos(ang) * v_orb, 4),
                    "mass": 0.4 + i * 0.6,
                    "charge": 0.0,
                    "color": colors[i],
                    "scale": 0.65 + i * 0.16,
                }
        elif mode == "chemistry" or scale in ("quantum", "atomic", "molecular"):
            temp = float(params.get("temperature_k", 320.0))
            v_scale = math.sqrt(max(50.0, temp) / 300.0) * 1.15
            for i in range(14):
                ang = (i / 14.0) * math.tau
                dist = (0.25 + (i % 4) * 0.18) * r_bound
                is_reactant = i % 2 == 0
                v_ang = ang + 1.4
                seeded[f"mol_{i + 1}"] = {
                    "id": f"mol_{i + 1}",
                    "kind": "atom" if is_reactant else "molecule",
                    "label": "A" if is_reactant else "B",
                    "x": round(math.cos(ang) * dist, 3),
                    "y": round(((i % 5) - 2) * 0.45 if volumetric else 0.12, 3),
                    "z": round(math.sin(ang) * dist, 3),
                    "vx": round(math.cos(v_ang) * v_scale, 4),
                    "vy": round(((i % 3) - 1) * 0.35 if volumetric else 0.0, 4),
                    "vz": round(math.sin(v_ang) * v_scale, 4),
                    "mass": 1.0 if is_reactant else 2.0,
                    "charge": 1.0 if is_reactant else -1.0,
                    "color": "#38bdf8" if is_reactant else "#2ec4b6",
                    "scale": 0.72 if is_reactant else 0.85,
                    "state": {"species": "A" if is_reactant else "B", "energy": 60.0},
                }
        elif mode in ("ecological", "biological"):
            for i in range(10):
                ang = (i / 10.0) * math.tau
                rad = r_bound * (0.35 + (i % 3) * 0.2)
                is_pred = i < 3
                kind = "virus" if (mode == "biological" and is_pred) else (
                    "predator" if is_pred else ("cell" if mode == "biological" else "prey")
                )
                seeded[f"org_{i + 1}"] = {
                    "id": f"org_{i + 1}",
                    "kind": kind,
                    "label": f"{'Predator' if is_pred else 'Forager'} {i + 1}",
                    "x": round(math.cos(ang) * rad, 3),
                    "y": 0.12,
                    "z": round(math.sin(ang) * rad, 3),
                    "vx": round(-math.sin(ang) * (0.95 if is_pred else 0.7), 4),
                    "vy": 0.0,
                    "vz": round(math.cos(ang) * (0.95 if is_pred else 0.7), 4),
                    "mass": 1.5 if is_pred else 1.0,
                    "color": _entity_kind_palette(kind),
                    "scale": 0.95 if is_pred else 0.75,
                    "state": {
                        "energy": 95.0 if is_pred else 85.0,
                        "role": "predator" if is_pred else "prey",
                        "infected": bool(mode == "biological" and i == 0),
                    },
                }
        elif mode in ("social", "historical", "economic", "observational"):
            factions = ["Guild A", "Guild B", "Merchants"]
            for i in range(9):
                ang = (i / 9.0) * math.tau
                rad = r_bound * (0.3 + (i % 3) * 0.22)
                fac = factions[i % len(factions)]
                seeded[f"cit_{i + 1}"] = {
                    "id": f"cit_{i + 1}",
                    "kind": "humanoid",
                    "label": f"Citizen {i + 1}",
                    "x": round(math.cos(ang) * rad, 3),
                    "y": 0.08,
                    "z": round(math.sin(ang) * rad, 3),
                    "vx": round(self.rng.uniform(-0.6, 0.6), 3),
                    "vy": 0.0,
                    "vz": round(self.rng.uniform(-0.6, 0.6), 3),
                    "mass": 1.0,
                    "color": ["#2ec4b6", "#f59e0b", "#818cf8"][i % 3],
                    "scale": 0.85,
                    "state": {
                        "faction": fac,
                        "resources": round(50.0 + (i % 4) * 15.0, 1),
                        "morale": 0.72,
                        "informed": i == 0,
                    },
                }
            self._init_social_graph(list(seeded.keys()), seeded)
        else:
            for i in range(6):
                ang = (i / 6.0) * math.tau
                seeded[f"unit_{i + 1}"] = {
                    "id": f"unit_{i + 1}",
                    "kind": "particle" if mode == "physics" else "drone",
                    "label": f"Body {i + 1}",
                    "x": round(math.cos(ang) * r_bound * 0.55, 3),
                    "y": 0.8 + (i % 3) * 0.45,
                    "z": round(math.sin(ang) * r_bound * 0.55, 3),
                    "vx": round(self.rng.uniform(-1.1, 1.1), 3),
                    "vy": round(self.rng.uniform(-0.4, 0.9), 3),
                    "vz": round(self.rng.uniform(-1.1, 1.1), 3),
                    "mass": 1.0 + (i % 3) * 0.4,
                    "color": _entity_kind_palette("particle"),
                    "scale": 0.82,
                    "state": {"energy": 80.0},
                }
        if spatial_scopes and active_scope and active_scope in spatial_scopes:
            for ent in seeded.values():
                ent.setdefault("scope_id", active_scope)
        return seeded

    def _init_social_graph(
        self,
        node_ids: list[str],
        entities: dict[str, dict[str, Any]],
        graph: nx.DiGraph | None = None,
    ) -> None:
        g = graph if graph is not None else self.social_graph
        g.clear()
        for nid in node_ids:
            g.add_node(nid)
        for i, a in enumerate(node_ids):
            for j, b in enumerate(node_ids):
                if i >= j:
                    continue
                fa = str((entities.get(a, {}).get("state") or {}).get("faction", ""))
                fb = str((entities.get(b, {}).get("state") or {}).get("faction", ""))
                base_trust = 0.55 if fa and fa == fb else -0.15
                g.add_edge(a, b, trust=base_trust)
                g.add_edge(b, a, trust=base_trust)

    def _diffuse_field(self, *, regen_rate: float, dt: float) -> None:
        g = self.field_grid
        padded = np.pad(g, 1, mode="edge")
        laplacian = (
            padded[0:-2, 1:-1]
            + padded[2:, 1:-1]
            + padded[1:-1, 0:-2]
            + padded[1:-1, 2:]
            - 4.0 * g
        )
        g = g + 0.12 * laplacian + regen_rate * 0.04 * dt * (1.0 - g)
        self.field_grid = np.clip(g, 0.0, 1.0)

    def _sample_field_and_grad(
        self, x: float, z: float, scene_rx: float, scene_rz: float
    ) -> tuple[float, float, float]:
        n = self.grid_n
        gx = int(round(max(0.0, min(n - 1.0, ((x / max(1.0, scene_rx)) * 0.5 + 0.5) * (n - 1)))))
        gz = int(round(max(0.0, min(n - 1.0, ((z / max(1.0, scene_rz)) * 0.5 + 0.5) * (n - 1)))))
        val = float(self.field_grid[gz, gx])
        dx = float(self.field_grid[gz, min(n - 1, gx + 1)] - self.field_grid[gz, max(0, gx - 1)])
        dz = float(self.field_grid[min(n - 1, gz + 1), gx] - self.field_grid[max(0, gz - 1), gx])
        return val, dx, dz

    def _resolve_scope_systems(
        self,
        *,
        explicit_list: list[str] | None,
        fallback_systems: set[str],
        mode: str,
        scale: str,
    ) -> set[str]:
        if explicit_list is None:
            return fallback_systems
        from orriven.simulation.profiles import resolve_active_systems

        return set(
            resolve_active_systems(
                mode=mode, scale=scale, laws=None, explicit_systems=explicit_list
            )
        )

    def _apply_entity_rules(
        self,
        *,
        entity_rules: list[dict[str, Any]],
        entities: dict[str, dict[str, Any]],
        ids: list[str],
        pos: np.ndarray,
        vel: np.ndarray,
        mass: np.ndarray,
        charge: np.ndarray,
        dt: float,
        tick: int,
        params: dict[str, float],
        entity_schemas: dict[str, dict[str, Any]] | None,
        scope_id: str | None,
        scope_env: dict[str, Any],
        all_scope_vars: dict[str, Any],
        agg_vars: dict[str, Any],
        pending_despawns: set[str] | None = None,
        pending_spawns: list[dict[str, Any]] | None = None,
        spawned_scopes: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if not entity_rules:
            return
        child_counts: dict[str, int] = {}
        for ent_c in entities.values():
            pid = ent_c.get("parent_id")
            if isinstance(pid, str) and pid:
                child_counts[pid] = child_counts.get(pid, 0) + 1

        local_env_vars = {
            f"env__{k}": v
            for k, v in scope_env.items()
            if isinstance(v, (int, float, bool, str))
        }

        for idx, eid in enumerate(ids):
            ent_obj = entities[eid]
            st = ent_obj.setdefault("state", {})
            kind_key = normalize_kind_key(str(ent_obj.get("kind") or ""))
            schema_def = resolve_entity_schema(entity_schemas, str(ent_obj.get("kind") or ""))
            schema_attrs_by_name = {
                str(a["name"]): a
                for a in ((schema_def or {}).get("attributes") or [])
                if isinstance(a, dict) and a.get("name")
            }

            scope_vars: dict[str, Any] = {
                k: v for k, v in params.items() if isinstance(v, (int, float, bool, str))
            }
            scope_vars.update(agg_vars)
            scope_vars.update(all_scope_vars)
            scope_vars.update(local_env_vars)
            scope_vars.update(
                {
                    "x": float(pos[idx, 0]),
                    "y": float(pos[idx, 1]),
                    "z": float(pos[idx, 2]),
                    "vx": float(vel[idx, 0]),
                    "vy": float(vel[idx, 1]),
                    "vz": float(vel[idx, 2]),
                    "speed": float(np.linalg.norm(vel[idx])),
                    "mass": float(mass[idx]),
                    "charge": float(charge[idx]),
                    "scale": float(ent_obj.get("scale", 1.0)),
                    "kind": str(ent_obj.get("kind") or ""),
                    "label": str(ent_obj.get("label") or ""),
                    "parent_id": str(ent_obj.get("parent_id") or ""),
                    "asset_id": str(ent_obj.get("asset_id") or ""),
                    "rotation_y": float(ent_obj.get("rotation_y", 0.0)),
                    "scope_id": str(ent_obj.get("scope_id") or scope_id or ""),
                    "child_count": child_counts.get(eid, 0),
                    "dt": dt,
                    "tick": tick,
                }
            )
            for sk, sv in st.items():
                if isinstance(sv, (int, float, bool, str)):
                    scope_vars[sk] = sv
            scope_vars.setdefault("energy", float(st.get("energy", 80.0)))

            parent_id = ent_obj.get("parent_id")
            if isinstance(parent_id, str) and parent_id in entities:
                p_ent = entities[parent_id]
                scope_vars["parent_kind"] = str(p_ent.get("kind") or "")
                scope_vars["parent_label"] = str(p_ent.get("label") or "")
                scope_vars["parent_mass"] = float(p_ent.get("mass", 1.0))
                scope_vars["parent_charge"] = float(p_ent.get("charge", 0.0))
                for pk, pv in (p_ent.get("state") or {}).items():
                    if isinstance(pv, (int, float, bool, str)):
                        scope_vars[f"parent_{pk}"] = pv

            for rule in entity_rules:
                in_scope_set = rule.get("in_scope_set")
                if in_scope_set and (scope_id or "") not in in_scope_set:
                    continue
                scoped_keys = rule.get("scoped_keys")
                if scoped_keys and kind_key not in scoped_keys:
                    continue
                compiled_when = rule.get("compiled_when")
                if compiled_when is not None:
                    cond_val = eval_safe_rule_value(compiled_when, scope_vars)
                    if not cond_val:
                        continue
                res = eval_safe_rule_value(rule["compiled"], scope_vars)
                if res is None:
                    continue
                tgt = str(rule["target"])
                attr_schema = schema_attrs_by_name.get(tgt)
                if attr_schema is not None:
                    res = coerce_and_clamp_value(attr_schema, res)

                if tgt in TOP_LEVEL_NUMERIC_ATTRS and isinstance(res, (int, float, bool)):
                    num = float(res)
                    if tgt == "vx":
                        vel[idx, 0] = num
                    elif tgt == "vy":
                        vel[idx, 1] = num
                    elif tgt == "vz":
                        vel[idx, 2] = num
                    elif tgt == "x":
                        pos[idx, 0] = num
                    elif tgt == "y":
                        pos[idx, 1] = num
                    elif tgt == "z":
                        pos[idx, 2] = num
                    elif tgt == "mass":
                        mass[idx] = max(0.05, num)
                        ent_obj["mass"] = round(mass[idx], 4)
                    elif tgt == "charge":
                        charge[idx] = num
                        ent_obj["charge"] = round(num, 4)
                    elif tgt == "scale":
                        ent_obj["scale"] = round(max(0.15, min(5.0, num)), 3)
                    elif tgt == "rotation_y":
                        ent_obj["rotation_y"] = round(num, 4)
                elif tgt in TOP_LEVEL_TEXT_ATTRS and isinstance(res, str):
                    if tgt in ("model_url", "sprite_url", "texture_url", "asset") and res.strip().lower().startswith(("javascript:", "vbscript:")):
                        continue
                    ent_obj[tgt] = res[:240 if tgt.endswith("_url") or tgt == "asset" else 120]
                elif tgt == "despawn":
                    if bool(res) and pending_despawns is not None:
                        pending_despawns.add(eid)
                elif tgt == "spawn_kind":
                    if (
                        isinstance(res, str)
                        and res.strip()
                        and pending_spawns is not None
                        and len(pending_spawns) < 24
                    ):
                        pending_spawns.append(
                            {
                                "kind": sanitize_kind_name(res),
                                "parent_id": eid,
                                "scope_id": scope_id,
                                "x": float(pos[idx, 0]),
                                "y": float(pos[idx, 1]),
                                "z": float(pos[idx, 2]),
                                "color": ent_obj.get("color"),
                                "asset_id": ent_obj.get("asset_id"),
                            }
                        )
                elif tgt == "spawn_scope":
                    if isinstance(res, str) and res.strip() and spawned_scopes is not None:
                        with contextlib.suppress(ValueError):
                            new_sc = normalize_spatial_scope(
                                {
                                    "scope_id": res,
                                    "label": res.strip()[:60],
                                    "parent_scope": scope_id,
                                    "entity_kinds": [str(ent_obj.get("kind") or "entity")],
                                }
                            )
                            spawned_scopes[new_sc["scope_id"]] = new_sc
                elif tgt == "scope_id" and isinstance(res, str):
                    with contextlib.suppress(ValueError):
                        ent_obj["scope_id"] = sanitize_scope_id(res)
                else:
                    st[tgt] = round(res, 4) if isinstance(res, float) else res
                scope_vars[tgt] = res

    def _apply_env_rules(
        self,
        *,
        env_rules: list[dict[str, Any]],
        target_scope_id: str | None,
        is_active: bool,
        target_env: dict[str, Any],
        env_schema: dict[str, dict[str, Any]] | None,
        scope_obj: dict[str, Any] | None,
        agg_vars: dict[str, Any],
        all_scope_vars: dict[str, Any],
        params: dict[str, float],
        dt: float,
        tick: int,
        env_patch: dict[str, Any],
        spawned_scopes: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if not env_rules:
            return
        matching: list[dict[str, Any]] = []
        for rule in env_rules:
            ts = rule.get("target_scope")
            if (ts == "env" and is_active) or (target_scope_id and ts == target_scope_id):
                matching.append(rule)
        if not matching:
            return

        scope_vars: dict[str, Any] = {
            k: v for k, v in params.items() if isinstance(v, (int, float, bool, str))
        }
        scope_vars.update(agg_vars)
        scope_vars.update(all_scope_vars)
        for ek, ev in target_env.items():
            if isinstance(ev, (int, float, bool, str)):
                scope_vars.setdefault(ek, ev)
                scope_vars[f"env__{ek}"] = ev
        scope_vars["dt"] = dt
        scope_vars["tick"] = tick
        if target_scope_id:
            scope_vars["scope_id"] = target_scope_id

        for rule in matching:
            compiled_when = rule.get("compiled_when")
            if compiled_when is not None and not eval_safe_rule_value(compiled_when, scope_vars):
                continue
            res = eval_safe_rule_value(rule["compiled"], scope_vars)
            if res is None:
                continue
            tgt = str(rule["target"])
            if tgt == "spawn_scope":
                if isinstance(res, str) and res.strip() and spawned_scopes is not None:
                    with contextlib.suppress(ValueError):
                        new_sc = normalize_spatial_scope(
                            {
                                "scope_id": res,
                                "label": res.strip()[:60],
                                "parent_scope": target_scope_id,
                            }
                        )
                        spawned_scopes[new_sc["scope_id"]] = new_sc
                continue
            attr_schema = (env_schema or {}).get(tgt)
            if attr_schema is not None:
                res = coerce_and_clamp_value(attr_schema, res)
            if isinstance(res, float):
                res = round(res, 4)

            target_env[tgt] = res
            scope_vars[tgt] = res
            scope_vars[f"env__{tgt}"] = res
            if target_scope_id:
                all_scope_vars[f"scope__{target_scope_id}__{tgt}"] = res
                all_scope_vars[f"scope_{target_scope_id}_{tgt}"] = res
            if is_active:
                all_scope_vars[f"env__{tgt}"] = res

            if tgt in _VISUAL_ENV_KEYS:
                if scope_obj is not None:
                    v_key = "mode" if tgt == "view_mode" else tgt
                    scope_obj.setdefault("view", {})[v_key] = res
                if is_active:
                    env_patch[tgt] = res

    def _step_entity_group(
        self,
        *,
        entities: dict[str, dict[str, Any]],
        ids: list[str],
        systems: set[str],
        scope_id: str | None,
        scope_env: dict[str, Any],
        ground_style: str,
        volumetric: bool,
        scene_rx: float,
        scene_rz: float,
        scene_ry: float,
        terrain_seed: int,
        terrain_roughness: float,
        elevation_grid: list[list[float]] | None = None,
        obstacles: list[tuple[float, float, float]],
        seg_obstacles: list[tuple[float, float, float, float, float]],
        params: dict[str, float],
        dt: float,
        tick: int,
        entity_schemas: dict[str, dict[str, Any]] | None,
        entity_rules: list[dict[str, Any]],
        all_scope_vars: dict[str, Any],
        agg_vars: dict[str, Any],
        interactions: list[dict[str, Any]],
        pending_despawns: set[str] | None = None,
        pending_spawns: list[dict[str, Any]] | None = None,
        spawned_scopes: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if not ids:
            return
        n = len(ids)
        pos = np.array(
            [
                [
                    float(entities[i].get("x", 0.0)),
                    float(entities[i].get("y", 0.0)),
                    float(entities[i].get("z", 0.0)),
                ]
                for i in ids
            ],
            dtype=float,
        )
        vel = np.array(
            [
                [
                    float(entities[i].get("vx", 0.0)),
                    float(entities[i].get("vy", 0.0)),
                    float(entities[i].get("vz", 0.0)),
                ]
                for i in ids
            ],
            dtype=float,
        )
        mass = np.array(
            [max(0.05, float(entities[i].get("mass", 1.0))) for i in ids],
            dtype=float,
        )
        charge = np.array([float(entities[i].get("charge", 0.0)) for i in ids], dtype=float)
        acc = np.zeros_like(pos)

        is_orbital = "gravity_orbital" in systems
        is_chem_phys = "electrostatics" in systems or "kinetics_thermodynamics" in systems
        coulomb_on = "electrostatics" in systems and float(params.get("coulomb_k", 0.0)) != 0.0
        if (is_orbital or coulomb_on) and n > 1:
            diff = pos[None, :, :] - pos[:, None, :]
            dist2 = np.sum(diff * diff, axis=2) + 0.16
            np.fill_diagonal(dist2, 1e9)
            inv_dist3 = dist2 ** (-1.5)
            if is_orbital:
                g_const = float(params.get("gravity_g", 1.4))
                force_mag = g_const * (mass[None, :] * inv_dist3)
                acc += np.sum(diff * force_mag[:, :, None], axis=1)
            if is_chem_phys:
                c_k = float(params.get("coulomb_k", 0.9))
                q_prod = -c_k * (charge[:, None] * charge[None, :]) * inv_dist3 / mass[:, None]
                acc += np.sum(diff * q_prod[:, :, None], axis=1)

        damping = max(0.0, float(params.get("damping", 0.02)))
        g_surface = float(params.get("gravity_g", 9.81))
        if not is_orbital and not is_chem_phys:
            if volumetric:
                acc[:, 1] -= g_surface * 0.08
            else:
                vel *= max(0.0, 1.0 - damping * dt * 2.5)
        else:
            vel *= max(0.0, 1.0 - damping * dt)

        if "ecology_trophic" in systems:
            meta_burn = float(params.get("metabolic_burn", 0.22))
            pred_drive = float(params.get("predation_rate", 0.85))
            prey_indices = [
                idx
                for idx, eid in enumerate(ids)
                if str(
                    (entities[eid].get("state") or {}).get("role", entities[eid].get("kind", ""))
                )
                not in ("predator", "wolf", "virus")
            ]
            pred_indices = [idx for idx in range(n) if idx not in prey_indices]

            for idx, eid in enumerate(ids):
                st = entities[eid].setdefault("state", {})
                energy = float(st.get("energy", 80.0)) - meta_burn * dt * 3.0
                f_val, gx_f, gz_f = self._sample_field_and_grad(
                    float(pos[idx, 0]), float(pos[idx, 2]), scene_rx, scene_rz
                )
                if idx in prey_indices:
                    acc[idx, 0] += gx_f * 2.4
                    acc[idx, 2] += gz_f * 2.4
                    if pred_indices:
                        p_dists = [
                            (float(np.linalg.norm(pos[p] - pos[idx])), p) for p in pred_indices
                        ]
                        min_d, p_idx = min(p_dists, key=lambda x: x[0])
                        if 0.05 < min_d < 3.2:
                            flee = (pos[idx] - pos[p_idx]) / min_d
                            acc[idx, 0] += flee[0] * 3.0
                            acc[idx, 2] += flee[2] * 3.0
                    if f_val > 0.25:
                        gain = float(params.get("foraging_gain", 1.1)) * dt * 3.5
                        energy = min(130.0, energy + gain)
                elif prey_indices:
                    prey_dists = [
                        (float(np.linalg.norm(pos[q] - pos[idx])), q) for q in prey_indices
                    ]
                    min_d, q_idx = min(prey_dists, key=lambda x: x[0])
                    if min_d > 0.05:
                        chase = (pos[q_idx] - pos[idx]) / min_d
                        acc[idx, 0] += chase[0] * (1.8 * pred_drive)
                        acc[idx, 2] += chase[2] * (1.8 * pred_drive)
                    if min_d < 0.52:
                        prey_id = ids[q_idx]
                        p_st = entities[prey_id].setdefault("state", {})
                        p_st["energy"] = float(p_st.get("energy", 80.0)) - 35.0
                        energy = min(140.0, energy + 28.0)
                        interactions.append(
                            {
                                "from_id": eid,
                                "to_id": prey_id,
                                "kind": "reaction",
                                "color": "#fb7185",
                                "label": "Forage",
                            }
                        )
                st["energy"] = round(max(0.0, energy), 2)

        vel = vel + acc * dt
        speed_mag = np.linalg.norm(vel, axis=1)
        max_spd = 4.8 if not is_orbital else 7.5
        too_fast = speed_mag > max_spd
        if np.any(too_fast):
            vel[too_fast] *= (max_spd / speed_mag[too_fast])[:, None]
        pos = pos + vel * dt

        self._apply_entity_rules(
            entity_rules=entity_rules,
            entities=entities,
            ids=ids,
            pos=pos,
            vel=vel,
            mass=mass,
            charge=charge,
            dt=dt,
            tick=tick,
            params=params,
            entity_schemas=entity_schemas,
            scope_id=scope_id,
            scope_env=scope_env,
            all_scope_vars=all_scope_vars,
            agg_vars=agg_vars,
            pending_despawns=pending_despawns,
            pending_spawns=pending_spawns,
            spawned_scopes=spawned_scopes,
        )

        restitution = max(0.1, min(1.0, float(params.get("restitution", 0.8))))
        lim_x = max(1.2, scene_rx * 0.88)
        lim_z = max(1.2, scene_rz * 0.88)
        for idx, eid in enumerate(ids):
            if eid == "star_primary" and is_orbital:
                pos[idx] = [0.0, 0.0, 0.0]
                vel[idx] = [0.0, 0.0, 0.0]
                continue
            if abs(pos[idx, 0]) > lim_x:
                pos[idx, 0] = math.copysign(lim_x, pos[idx, 0])
                vel[idx, 0] *= -restitution
            if abs(pos[idx, 2]) > lim_z:
                pos[idx, 2] = math.copysign(lim_z, pos[idx, 2])
                vel[idx, 2] *= -restitution

            if volumetric:
                lim_y = max(2.2, scene_ry * 0.82)
                if abs(pos[idx, 1]) > lim_y:
                    pos[idx, 1] = math.copysign(lim_y, pos[idx, 1])
                    vel[idx, 1] *= -restitution
            else:
                for ox, oz, orad in obstacles:
                    dx_o = pos[idx, 0] - ox
                    dz_o = pos[idx, 2] - oz
                    d_o = math.hypot(dx_o, dz_o)
                    if 1e-4 < d_o < orad + 0.28:
                        nx_o, nz_o = dx_o / d_o, dz_o / d_o
                        pos[idx, 0] = ox + nx_o * (orad + 0.3)
                        pos[idx, 2] = oz + nz_o * (orad + 0.3)
                        vel[idx, 0] = nx_o * 0.55
                        vel[idx, 2] = nz_o * 0.55
                prev_x = float(entities[eid].get("x", pos[idx, 0]))
                prev_z = float(entities[eid].get("z", pos[idx, 2]))
                for ax, az, bx, bz, half_w in seg_obstacles:
                    hit = _resolve_segment_collision(
                        prev_x,
                        prev_z,
                        float(pos[idx, 0]),
                        float(pos[idx, 2]),
                        float(vel[idx, 0]),
                        float(vel[idx, 2]),
                        ax,
                        az,
                        bx,
                        bz,
                        half_w + 0.22,
                    )
                    if hit is not None:
                        pos[idx, 0], pos[idx, 2], vel[idx, 0], vel[idx, 2] = hit
                pos[idx, 1] = (
                    sample_terrain_y(
                        float(pos[idx, 0]),
                        float(pos[idx, 2]),
                        ground_style=ground_style,
                        scene_rx=scene_rx,
                        scene_rz=scene_rz,
                        terrain_seed=terrain_seed,
                        terrain_roughness=terrain_roughness,
                        elevation_grid=elevation_grid,
                    )
                    + 0.1
                )

            entities[eid]["x"] = round(float(pos[idx, 0]), 4)
            entities[eid]["y"] = round(float(pos[idx, 1]), 4)
            entities[eid]["z"] = round(float(pos[idx, 2]), 4)
            entities[eid]["vx"] = round(float(vel[idx, 0]), 4)
            entities[eid]["vy"] = round(float(vel[idx, 1]), 4)
            entities[eid]["vz"] = round(float(vel[idx, 2]), 4)

        if "kinetics_thermodynamics" in systems and n > 1:
            react_prob = float(params.get("reaction_rate", 0.45))
            for i in range(n):
                for j in range(i + 1, n):
                    if float(np.linalg.norm(pos[i] - pos[j])) < 0.72:
                        si = entities[ids[i]].setdefault("state", {})
                        sj = entities[ids[j]].setdefault("state", {})
                        if (
                            si.get("species") != sj.get("species")
                            and self.rng.random() < react_prob * 0.35
                        ):
                            si["species"] = "AB"
                            sj["species"] = "AB"
                            entities[ids[i]]["kind"] = "molecule"
                            entities[ids[i]]["color"] = "#a78bfa"
                            entities[ids[i]]["label"] = "AB"
                            interactions.append(
                                {
                                    "from_id": ids[i],
                                    "to_id": ids[j],
                                    "kind": "bond",
                                    "color": "#a78bfa",
                                    "label": "A+B->AB",
                                }
                            )

        if "contagion" in systems and n > 1:
            r0_rate = max(0.0, float(params.get("infection_r0", 1.4)))
            if r0_rate > 0.0:
                for i in range(n):
                    si = entities[ids[i]].setdefault("state", {})
                    if not si.get("infected"):
                        continue
                    for j in range(n):
                        if i == j:
                            continue
                        sj = entities[ids[j]].setdefault("state", {})
                        if sj.get("infected") or sj.get("immune"):
                            continue
                        if (
                            float(np.linalg.norm(pos[i] - pos[j])) < 1.35
                            and self.rng.random() < min(0.65, 0.08 * r0_rate)
                        ):
                            sj["infected"] = True
                            interactions.append(
                                {
                                    "from_id": ids[i],
                                    "to_id": ids[j],
                                    "kind": "reaction",
                                    "color": "#ef4444",
                                    "label": "Contagion",
                                }
                            )

        if ("social_trust" in systems or "logistics_economy" in systems) and n > 1:
            sg = self._get_social_graph(scope_id)
            if set(sg.nodes()) != set(ids):
                self._init_social_graph(ids, entities, graph=sg)
            rumor_r = float(params.get("rumor_radius", 3.4))
            decay = float(params.get("trust_decay", 0.04))
            for i in range(n):
                ei = ids[i]
                si = entities[ei].setdefault("state", {})
                for j in range(i + 1, n):
                    ej = ids[j]
                    if not sg.has_edge(ei, ej):
                        continue
                    dist = float(np.linalg.norm(pos[i] - pos[j]))
                    sj = entities[ej].setdefault("state", {})
                    if dist <= rumor_r:
                        same_fac = si.get("faction") == sj.get("faction")
                        delta_t = 0.06 if same_fac else 0.015 - decay * 0.5
                        cur_trust = float(sg[ei][ej]["trust"])
                        new_t = max(-1.0, min(1.0, cur_trust + delta_t))
                        sg[ei][ej]["trust"] = new_t
                        sg[ej][ei]["trust"] = new_t
                        if si.get("informed") and not sj.get("informed"):
                            sj["informed"] = True
                            interactions.append(
                                {
                                    "from_id": ei,
                                    "to_id": ej,
                                    "kind": "message",
                                    "color": "#38bdf8" if new_t >= 0 else "#fb7185",
                                    "label": "Rumor" if new_t >= 0 else "Dispute",
                                }
                            )

    def _compute_group_metrics(
        self,
        *,
        group_entities: dict[str, dict[str, Any]],
        systems: set[str],
        params: dict[str, float],
        social_graph: nx.DiGraph,
        active_env_state: dict[str, Any] | None,
        anomalies: list[str],
    ) -> dict[str, Any]:
        metrics: dict[str, Any] = {}
        if group_entities:
            all_ids = list(group_entities.keys())
            pos_arr = np.array(
                [
                    [
                        float(group_entities[i]["x"]),
                        float(group_entities[i]["y"]),
                        float(group_entities[i]["z"]),
                    ]
                    for i in all_ids
                ],
                dtype=float,
            )
            vel_arr = np.array(
                [
                    [
                        float(group_entities[i].get("vx", 0.0)),
                        float(group_entities[i].get("vy", 0.0)),
                        float(group_entities[i].get("vz", 0.0)),
                    ]
                    for i in all_ids
                ],
                dtype=float,
            )
            mass_arr = np.array(
                [max(0.05, float(group_entities[i].get("mass", 1.0))) for i in all_ids],
                dtype=float,
            )
            ke = float(0.5 * np.sum(mass_arr * np.sum(vel_arr * vel_arr, axis=1)))
            mean_spd = float(np.mean(np.linalg.norm(vel_arr, axis=1)))
            metrics["entity_count"] = len(all_ids)
            if (
                "gravity_orbital" in systems
                or "electrostatics" in systems
                or "kinetics_thermodynamics" in systems
                or mean_spd > 1e-3
            ):
                metrics["kinetic_energy"] = round(ke, 3)
                metrics["mean_speed"] = round(mean_spd, 3)

            if "gravity_orbital" in systems and len(all_ids) > 1:
                diff = pos_arr[None, :, :] - pos_arr[:, None, :]
                dist = np.sqrt(np.sum(diff * diff, axis=2) + 0.16)
                np.fill_diagonal(dist, np.inf)
                g_const = float(params.get("gravity_g", 1.4))
                pe = float(-0.5 * g_const * np.sum((mass_arr[:, None] * mass_arr[None, :]) / dist))
                metrics["potential_energy"] = round(pe, 3)
                metrics["total_energy"] = round(ke + pe, 3)

            if "kinetics_thermodynamics" in systems:
                ab_count = sum(
                    1
                    for e in group_entities.values()
                    if (e.get("state") or {}).get("species") == "AB"
                )
                metrics["product_yield_pct"] = round(
                    100.0 * ab_count / max(1, len(group_entities)), 1
                )
                metrics["temperature_k"] = round(float(params.get("temperature_k", 320.0)), 1)

            if "ecology_trophic" in systems:
                prey_n = sum(
                    1
                    for e in group_entities.values()
                    if str((e.get("state") or {}).get("role", e.get("kind", "")))
                    not in ("predator", "wolf", "virus")
                )
                pred_n = len(group_entities) - prey_n
                e_vals = [
                    float((e.get("state") or {}).get("energy", 75.0))
                    for e in group_entities.values()
                ]
                mean_e = float(np.mean(e_vals))
                metrics["prey_count"] = prey_n
                metrics["predator_count"] = pred_n
                metrics["mean_energy"] = round(mean_e, 1)
                metrics["mean_fertility"] = round(float(np.mean(self.field_grid)), 3)
                if prey_n <= 1:
                    anomalies.append("Ecological alert: prey population near extinction.")

            if "contagion" in systems:
                inf_n = sum(
                    1 for e in group_entities.values() if (e.get("state") or {}).get("infected")
                )
                metrics["infected_count"] = inf_n

            if "social_trust" in systems:
                trusts = [
                    float(d.get("trust", 0.0)) for _, _, d in social_graph.edges(data=True)
                ]
                informed = sum(
                    1 for e in group_entities.values() if (e.get("state") or {}).get("informed")
                )
                metrics["mean_trust"] = round(float(np.mean(trusts)) if trusts else 0.0, 3)
                metrics["rumor_reach_pct"] = round(
                    100.0 * informed / max(1, len(group_entities)), 1
                )
                if trusts and float(np.mean(trusts)) < -0.25:
                    anomalies.append("Social polarization warning: mean trust dropped below -0.25.")

        if "logistics_economy" in systems:
            env_sp = simpy.Environment()
            depot = simpy.Resource(env_sp, capacity=2)
            served = 0

            def _supply_convoy(delay: float) -> Any:
                nonlocal served
                yield env_sp.timeout(delay)
                with depot.request() as req:
                    yield req
                    yield env_sp.timeout(0.25)
                    served += 1

            for k in range(min(5, max(2, len(group_entities) // 2))):
                env_sp.process(_supply_convoy(k * 0.12))
            env_sp.run(until=2.0)
            metrics["logistics_throughput"] = served

        if active_env_state:
            added = 0
            for ek, ev in active_env_state.items():
                if added >= 6:
                    break
                if ek not in metrics and isinstance(ev, (int, float, bool, str)):
                    metrics[ek] = round(ev, 4) if isinstance(ev, float) else ev
                    added += 1
        return metrics

    def step(
        self,
        *,
        entities: dict[str, dict[str, Any]],
        structures: list[dict[str, Any]],
        mode: str,
        scale: str,
        ground_style: str,
        volumetric: bool,
        scene_rx: float,
        scene_rz: float,
        scene_ry: float,
        terrain_seed: int,
        terrain_roughness: float,
        params: dict[str, float],
        substeps: int = 1,
        active_systems: list[str] | None = None,
        entity_schemas: dict[str, dict[str, Any]] | None = None,
        tick: int = 0,
        spatial_scopes: dict[str, dict[str, Any]] | None = None,
        active_scope: str | None = None,
        environment_state: dict[str, Any] | None = None,
        environment_schema: dict[str, dict[str, Any]] | None = None,
        elevation_grid: list[list[float]] | None = None,
    ) -> dict[str, Any]:
        """Advance coupled physics/bio/social solvers, dynamic spatial scopes & scoped rules."""
        from orriven.simulation.profiles import resolve_active_systems

        systems = set(
            resolve_active_systems(
                mode=mode, scale=scale, laws=None, explicit_systems=active_systems
            )
        )
        dt = max(0.005, min(0.25, float(params.get("time_step_dt", 0.08))))
        obstacles, seg_obstacles = _extract_structure_obstacles(structures)

        interactions: list[dict[str, Any]] = []
        anomalies: list[str] = []
        env_patch: dict[str, Any] = {}
        spawned_scopes: dict[str, dict[str, Any]] = {}

        if entity_schemas and entities:
            for ent in entities.values():
                apply_schema_to_entity(ent, entity_schemas)

        env_state_ref = environment_state if environment_state is not None else {}
        if spatial_scopes:
            for sc in spatial_scopes.values():
                apply_scope_env_schema(sc)
            resolved_active = (
                active_scope
                if active_scope and active_scope in spatial_scopes
                else next(iter(spatial_scopes))
            )
        else:
            resolved_active = None
            apply_env_schema_dict(env_state_ref, environment_schema)

        entity_rules = [r for r in self.compiled_rules if not r.get("target_scope")]
        env_rules = [r for r in self.compiled_rules if r.get("target_scope")]

        def _make_scope_spec(sid: str | None, sc: dict[str, Any] | None) -> tuple[str | None, set[str], dict[str, Any], dict[str, dict[str, Any]] | None, dict[str, Any] | None, str, bool, float, float, float]:
            if sc is None:
                return (
                    None,
                    systems,
                    env_state_ref,
                    environment_schema,
                    None,
                    ground_style,
                    volumetric,
                    scene_rx,
                    scene_rz,
                    scene_ry,
                )
            sc_view = sc.get("view") or {}
            sc_systems = self._resolve_scope_systems(
                explicit_list=sc.get("active_systems"),
                fallback_systems=systems,
                mode=mode,
                scale=str(sc_view.get("scale") or scale),
            )
            sc_gs = str(sc_view.get("ground_style") or ground_style)
            sc_scale = str(sc_view.get("scale") or scale)
            sc_vol = (
                sc_gs in _VOLUMETRIC_VIEW_STYLES
                or sc_view.get("terrain_shape") == "sphere"
                or sc_scale in _VOLUMETRIC_VIEW_SCALES
            )
            sc_rx = float(sc_view.get("floor_radius") or scene_rx)
            sc_rz = float(sc_view.get("floor_radius") or scene_rz)
            sc_ry = (
                round(max(4.5, min(9.5, max(sc_rx, sc_rz) * 0.85)), 2)
                if sc_vol
                else scene_ry
            )
            return (
                sid,
                sc_systems,
                sc.setdefault("environment", {}),
                sc.get("environment_schema"),
                sc,
                sc_gs,
                sc_vol,
                sc_rx,
                sc_rz,
                sc_ry,
            )

        scope_specs = (
            [_make_scope_spec(sid, sc) for sid, sc in spatial_scopes.items()]
            if spatial_scopes
            else [_make_scope_spec(None, None)]
        )

        need_field = any(
            "scalar_field" in sp[1] or "ecology_trophic" in sp[1] for sp in scope_specs
        )

        def _partition_ids() -> dict[str | None, list[str]]:
            if not spatial_scopes:
                return {None: list(entities.keys())}
            buckets: dict[str | None, list[str]] = {sid: [] for sid in spatial_scopes}
            for eid, ent in entities.items():
                sid = resolve_entity_scope_id(ent, spatial_scopes, resolved_active)
                buckets.setdefault(sid, []).append(eid)
            return buckets

        for _sub_idx in range(max(1, min(30, substeps))):
            if need_field:
                self._diffuse_field(regen_rate=float(params.get("resource_regen", 0.2)), dt=dt)

            buckets = _partition_ids()
            scope_aggs = (
                {
                    sid: compute_aggregate_rule_vars(
                        {eid: entities[eid] for eid in buckets.get(sid, []) if eid in entities}
                    )
                    for sid in spatial_scopes
                }
                if spatial_scopes
                else None
            )
            all_scope_vars = build_scope_rule_vars(
                spatial_scopes,
                active_scope=resolved_active,
                active_env_state=env_state_ref,
                scope_aggregates=scope_aggs,
            )

            pending_despawns: set[str] = set()
            pending_spawns: list[dict[str, Any]] = []
            step_spawned_scopes: dict[str, dict[str, Any]] = {}

            for (
                sid,
                sc_systems,
                sc_env,
                sc_schema,
                sc_obj,
                sc_gs,
                sc_vol,
                sc_rx,
                sc_rz,
                sc_ry,
            ) in scope_specs:
                g_ids = [eid for eid in buckets.get(sid, []) if eid not in pending_despawns]
                g_ents = {eid: entities[eid] for eid in g_ids if eid in entities}
                agg_vars = (
                    scope_aggs.get(sid) if (sid and scope_aggs) else None
                ) or compute_aggregate_rule_vars(g_ents)
                if g_ids:
                    self._step_entity_group(
                        entities=entities,
                        ids=g_ids,
                        systems=sc_systems,
                        scope_id=sid,
                        scope_env=sc_env,
                        ground_style=sc_gs,
                        volumetric=sc_vol,
                        scene_rx=sc_rx,
                        scene_rz=sc_rz,
                        scene_ry=sc_ry,
                        terrain_seed=terrain_seed,
                        terrain_roughness=terrain_roughness,
                        elevation_grid=elevation_grid,
                        obstacles=obstacles,
                        seg_obstacles=seg_obstacles,
                        params=params,
                        dt=dt,
                        tick=tick,
                        entity_schemas=entity_schemas,
                        entity_rules=entity_rules,
                        all_scope_vars=all_scope_vars,
                        agg_vars=agg_vars,
                        interactions=interactions,
                        pending_despawns=pending_despawns,
                        pending_spawns=pending_spawns,
                        spawned_scopes=step_spawned_scopes,
                    )
                if env_rules:
                    updated_aggs = compute_aggregate_rule_vars(
                        {
                            eid: entities[eid]
                            for eid in g_ids
                            if eid in entities and eid not in pending_despawns
                        }
                    )
                    self._apply_env_rules(
                        env_rules=env_rules,
                        target_scope_id=sid,
                        is_active=(sid == resolved_active) if spatial_scopes else True,
                        target_env=sc_env,
                        env_schema=sc_schema,
                        scope_obj=sc_obj,
                        agg_vars=updated_aggs,
                        all_scope_vars=all_scope_vars,
                        params=params,
                        dt=dt,
                        tick=tick,
                        env_patch=env_patch,
                        spawned_scopes=step_spawned_scopes,
                    )

            for deid in pending_despawns:
                entities.pop(deid, None)

            for sp_req in pending_spawns:
                if len(entities) >= 200:
                    break
                new_eid = f"ent_{tick}_{_sub_idx}_{len(entities) + 1}_{int(self.rng.random() * 1000)}"
                jx = (self.rng.random() - 0.5) * 0.45
                jz = (self.rng.random() - 0.5) * 0.45
                child: dict[str, Any] = {
                    "id": new_eid,
                    "kind": sp_req["kind"],
                    "label": sp_req["kind"],
                    "x": round(max(-scene_rx * 0.88, min(scene_rx * 0.88, sp_req["x"] + jx)), 4),
                    "y": round(sp_req["y"], 4),
                    "z": round(max(-scene_rz * 0.88, min(scene_rz * 0.88, sp_req["z"] + jz)), 4),
                    "vx": round((self.rng.random() - 0.5) * 0.3, 4),
                    "vy": 0.0,
                    "vz": round((self.rng.random() - 0.5) * 0.3, 4),
                    "mass": 1.0,
                    "charge": 0.0,
                    "color": sp_req.get("color") or "#2ec4b6",
                    "scale": 1.0,
                    "state": {},
                }
                if sp_req.get("parent_id"):
                    child["parent_id"] = sp_req["parent_id"]
                if sp_req.get("scope_id"):
                    child["scope_id"] = sp_req["scope_id"]
                if sp_req.get("asset_id"):
                    child["asset_id"] = sp_req["asset_id"]
                apply_schema_to_entity(child, entity_schemas)
                entities[new_eid] = child

            if step_spawned_scopes:
                if spatial_scopes is None:
                    spatial_scopes = {}
                for new_sid, new_sc in step_spawned_scopes.items():
                    if new_sid not in spatial_scopes and len(spatial_scopes) < 24:
                        spatial_scopes[new_sid] = new_sc
                        spawned_scopes[new_sid] = new_sc
                        scope_specs.append(_make_scope_spec(new_sid, new_sc))
                        if resolved_active is None:
                            resolved_active = new_sid

        # Legacy built-in trophic starvation only when world uses no custom schema/despawn rules
        has_despawn_rules = any(r.get("target") == "despawn" for r in entity_rules)
        if not entity_schemas and not has_despawn_rules:
            final_buckets = _partition_ids()
            for sid, sc_systems, *_ in scope_specs:
                if "ecology_trophic" not in sc_systems:
                    continue
                g_ids = final_buckets.get(sid, [])
                dead = [
                    eid
                    for eid in g_ids
                    if eid in entities
                    and float((entities[eid].get("state") or {}).get("energy", 50.0)) <= 0.0
                ]
                remaining = len(g_ids)
                for eid in dead:
                    if remaining > 2:
                        entities.pop(eid, None)
                        remaining -= 1

        # Compute metrics for the active scope (or whole world if no spatial_scopes)
        if spatial_scopes and resolved_active:
            act_ids = [
                eid
                for eid, ent in entities.items()
                if resolve_entity_scope_id(ent, spatial_scopes, resolved_active) == resolved_active
            ]
            act_ents = {eid: entities[eid] for eid in act_ids}
            act_spec = next((sp for sp in scope_specs if sp[0] == resolved_active), scope_specs[0])
            act_systems = act_spec[1]
            act_env_state = act_spec[2]
            act_sg = self._get_social_graph(resolved_active)
        else:
            act_ents = entities
            act_systems = systems
            act_env_state = env_state_ref
            act_sg = self.social_graph

        metrics = self._compute_group_metrics(
            group_entities=act_ents,
            systems=act_systems,
            params=params,
            social_graph=act_sg,
            active_env_state=act_env_state,
            anomalies=anomalies,
        )

        out: dict[str, Any] = {
            "entities": list(entities.values()),
            "interactions": interactions[:24],
            "metrics": metrics,
            "field_grid": np.round(self.field_grid, 3).tolist(),
            "anomalies": anomalies,
        }
        if env_patch:
            out["env_patch"] = env_patch
        if spawned_scopes:
            out["spawned_scopes"] = copy.deepcopy(spawned_scopes)
        if environment_state is not None and env_state_ref:
            out["environment_state"] = dict(env_state_ref)
        if spatial_scopes:
            out["scope_environments"] = {
                sid: dict(sc.get("environment") or {}) for sid, sc in spatial_scopes.items()
            }
        return out
