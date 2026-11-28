"""Dynamic 2D/3D procedural asset blueprints, SVG/glTF/OBJ generators, and terrain grids."""

from __future__ import annotations

import base64
import copy
import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from orriven.simulation.workspace import SimAssetRecord, ensure_sim_workspace, sanitize_filename

_SAFE_ASSET_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")
_SAFE_COLOR_RE = re.compile(r"^(?:#[0-9A-Fa-f]{3,8}|[A-Za-z][A-Za-z0-9_-]{1,24}|rgba?\([^)]{3,40}\))$")
_SVG_SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)
_SVG_ON_EVENT_RE = re.compile(r"\son[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)

VALID_3D_PART_SHAPES = frozenset({
    "box",
    "sphere",
    "cylinder",
    "cone",
    "torus",
    "octahedron",
    "dodecahedron",
    "icosahedron",
    "ring",
    "capsule",
    "plane",
    "polygon",
    "tube",
})

VALID_3D_ANIMATIONS = frozenset({
    "none",
    "spin_y",
    "spin_x",
    "spin_z",
    "bob",
    "pulse",
    "flap_l",
    "flap_r",
    "stride_l",
    "stride_r",
    "orbit",
})

VALID_2D_VECTOR_SHAPES = frozenset({
    "circle",
    "ellipse",
    "rect",
    "polygon",
    "polyline",
    "ring",
    "arc",
    "star",
    "text",
})

MAX_ASSET_URL_LEN = 240
MAX_TERRAIN_GRID_DIM = 48


def sanitize_asset_id(raw: Any, default: str = "asset_1") -> str:
    """Normalize a reusable asset identifier cleanly."""
    cleaned = re.sub(r"[\s.]+", "_", str(raw or "").strip())[:48]
    if not cleaned or not _SAFE_ASSET_ID_RE.match(cleaned):
        if default and _SAFE_ASSET_ID_RE.match(default):
            return default
        raise ValueError(f"Invalid asset_id: {raw!r}")
    return cleaned


def _sanitize_color(raw: Any, default: str | None = None) -> str | None:
    if not isinstance(raw, str):
        return default
    val = raw.strip()[:48]
    if val and _SAFE_COLOR_RE.match(val):
        return val
    return default


def _sanitize_vec3(raw: Any, default: tuple[float, float, float]) -> list[float]:
    if isinstance(raw, (int, float)) and math.isfinite(float(raw)):
        v = round(float(raw), 4)
        return [v, v, v]
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        vals: list[float] = []
        for idx in range(3):
            try:
                f = float(raw[idx])
                vals.append(round(f, 4) if math.isfinite(f) else default[idx])
            except (TypeError, ValueError):
                vals.append(default[idx])
        return vals
    return [default[0], default[1], default[2]]


def _sanitize_points(raw: Any, *, min_dim: int = 2, max_dim: int = 3, limit: int = 64) -> list[list[float]]:
    if not isinstance(raw, list):
        return []
    out: list[list[float]] = []
    for pt in raw[:limit]:
        if not isinstance(pt, (list, tuple)) or len(pt) < min_dim:
            continue
        dim = min(max_dim, len(pt))
        coords: list[float] = []
        valid = True
        for idx in range(dim):
            try:
                f = float(pt[idx])
                if not math.isfinite(f):
                    valid = False
                    break
                coords.append(round(f, 4))
            except (TypeError, ValueError):
                valid = False
                break
        if valid:
            out.append(coords)
    return out


def normalize_mesh_parts(raw: Any, *, max_parts: int = 32) -> list[dict[str, Any]]:
    """Normalize a list of declarative 3D procedural geometry parts."""
    if not isinstance(raw, list):
        return []
    parts: list[dict[str, Any]] = []
    for idx, item in enumerate(raw[:max_parts]):
        if not isinstance(item, dict):
            continue
        shape = str(item.get("shape") or item.get("type") or "box").strip().lower()
        if shape not in VALID_3D_PART_SHAPES:
            shape = "box"
        part: dict[str, Any] = {
            "id": str(item.get("id") or f"part_{idx + 1}")[:32],
            "shape": shape,
            "pos": _sanitize_vec3(item.get("pos") or item.get("position"), (0.0, 0.0, 0.0)),
            "rot": _sanitize_vec3(item.get("rot") or item.get("rotation"), (0.0, 0.0, 0.0)),
            "scale": _sanitize_vec3(item.get("scale"), (1.0, 1.0, 1.0)),
        }
        if isinstance(item.get("args"), list):
            clean_args: list[float] = []
            for a in item["args"][:8]:
                if isinstance(a, (int, float)) and math.isfinite(float(a)):
                    clean_args.append(round(float(a), 4))
            if clean_args:
                part["args"] = clean_args
        if "points" in item:
            pts = _sanitize_points(item.get("points"), min_dim=2, max_dim=3, limit=48)
            if pts:
                part["points"] = pts
        for num_k, lo, hi in (
            ("depth", 0.01, 6.0),
            ("radius", 0.005, 4.0),
            ("emissive_intensity", 0.0, 4.0),
            ("opacity", 0.02, 1.0),
            ("roughness", 0.0, 1.0),
            ("metalness", 0.0, 1.0),
            ("anim_speed", 0.05, 10.0),
        ):
            v = item.get(num_k)
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                part[num_k] = round(max(lo, min(hi, float(v))), 4)
        for ck in ("color", "emissive"):
            cval = _sanitize_color(item.get(ck))
            if cval:
                part[ck] = cval
        for bk in ("wireframe", "double_side"):
            if isinstance(item.get(bk), bool):
                part[bk] = item[bk]
        anim = str(item.get("animate") or "none").strip().lower()
        if anim in VALID_3D_ANIMATIONS and anim != "none":
            part["animate"] = anim
        tex = item.get("texture_url")
        if isinstance(tex, str) and tex.strip() and not tex.strip().lower().startswith(("javascript:", "vbscript:")):
            part["texture_url"] = tex.strip()[:MAX_ASSET_URL_LEN]
        parts.append(part)
    return parts


def normalize_vector_2d(raw: Any, *, max_items: int = 32) -> list[dict[str, Any]]:
    """Normalize local 2D procedural vector shapes for entity/structure rendering."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:max_items]:
        if not isinstance(item, dict):
            continue
        shape = str(item.get("shape") or item.get("type") or "circle").strip().lower()
        if shape not in VALID_2D_VECTOR_SHAPES:
            shape = "circle"
        vec: dict[str, Any] = {"shape": shape}
        for nk in ("x", "y", "r", "rx", "ry", "w", "h", "line_width", "opacity", "rotation", "font_size", "start_angle", "end_angle"):
            v = item.get(nk)
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                vec[nk] = round(float(v), 4)
        pts = _sanitize_points(item.get("points"), min_dim=2, max_dim=2, limit=48)
        if pts:
            vec["points"] = pts
        for ck in ("fill", "stroke", "color"):
            cval = _sanitize_color(item.get(ck))
            if cval:
                vec[ck] = cval
        if isinstance(item.get("dash"), list):
            dash = [round(max(1.0, float(d)), 2) for d in item["dash"][:4] if isinstance(d, (int, float)) and float(d) > 0]
            if dash:
                vec["dash"] = dash
        if isinstance(item.get("text"), str) and item["text"].strip():
            vec["text"] = item["text"].strip()[:64]
        out.append(vec)
    return out


def normalize_asset_spec(raw: dict[str, Any], *, key_hint: str = "") -> dict[str, Any]:
    """Normalize one reusable asset definition inside `asset_catalog`."""
    aid = sanitize_asset_id(raw.get("asset_id") or raw.get("id") or key_hint)
    entry: dict[str, Any] = {
        "asset_id": aid,
        "label": str(raw.get("label") or aid)[:64],
    }
    if isinstance(raw.get("kind"), str) and raw["kind"].strip():
        entry["kind"] = raw["kind"].strip()[:40]
    if isinstance(raw.get("description"), str) and raw["description"].strip():
        entry["description"] = raw["description"].strip()[:200]
    if isinstance(raw.get("parent_asset_id"), str) and raw["parent_asset_id"].strip():
        entry["parent_asset_id"] = str(raw["parent_asset_id"]).strip()[:48]
    cval = _sanitize_color(raw.get("color"))
    if cval:
        entry["color"] = cval
    if isinstance(raw.get("scale"), (int, float)) and math.isfinite(float(raw["scale"])):
        entry["scale"] = round(max(0.1, min(10.0, float(raw["scale"]))), 4)
    if isinstance(raw.get("locked"), bool):
        entry["locked"] = raw["locked"]

    for uk in ("model_url", "sprite_url", "texture_url"):
        val = raw.get(uk)
        if isinstance(val, str) and val.strip() and not val.strip().lower().startswith(("javascript:", "vbscript:")):
            entry[uk] = val.strip()[:MAX_ASSET_URL_LEN]

    mesh_parts = normalize_mesh_parts(raw.get("mesh_parts"))
    if mesh_parts:
        entry["mesh_parts"] = mesh_parts
    vector_2d = normalize_vector_2d(raw.get("vector_2d"))
    if vector_2d:
        entry["vector_2d"] = vector_2d
    return entry


def normalize_asset_catalog(raw: Any) -> dict[str, dict[str, Any]]:
    """Normalize dict or list of reusable simulation asset definitions."""
    if not raw:
        return {}
    entries: list[tuple[str | None, dict[str, Any]]] = []
    if isinstance(raw, dict):
        for k, v in list(raw.items())[:64]:
            if isinstance(v, dict):
                entries.append((str(k), v))
    elif isinstance(raw, list):
        for v in raw[:64]:
            if isinstance(v, dict):
                entries.append((None, v))

    catalog: dict[str, dict[str, Any]] = {}
    for key_hint, spec in entries:
        try:
            norm = normalize_asset_spec(spec, key_hint=key_hint or "")
        except ValueError:
            continue
        catalog[norm["asset_id"]] = norm
    return catalog


def normalize_elevation_grid(raw: Any, *, max_dim: int = MAX_TERRAIN_GRID_DIM) -> list[list[float]] | None:
    """Validate and clamp a 2D heightfield matrix for terrain elevation."""
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    rows = raw[:max_dim]
    width = max((len(r) for r in rows if isinstance(r, list)), default=0)
    if width < 2:
        return None
    width = min(width, max_dim)
    out: list[list[float]] = []
    for row in rows:
        if not isinstance(row, list):
            out.append([0.0] * width)
            continue
        cleaned_row: list[float] = []
        for idx in range(width):
            val = row[idx] if idx < len(row) else 0.0
            try:
                f = float(val)
                cleaned_row.append(round(max(-4.0, min(6.0, f)), 4) if math.isfinite(f) else 0.0)
            except (TypeError, ValueError):
                cleaned_row.append(0.0)
        out.append(cleaned_row)
    return out


def normalize_surface_grid(raw: Any, *, max_dim: int = MAX_TERRAIN_GRID_DIM) -> list[list[str]] | None:
    """Validate a 2D matrix of surface/territory/biome colors."""
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    rows = raw[:max_dim]
    width = max((len(r) for r in rows if isinstance(r, list)), default=0)
    if width < 2:
        return None
    width = min(width, max_dim)
    out: list[list[str]] = []
    for row in rows:
        if not isinstance(row, list):
            out.append(["#1a3b2b"] * width)
            continue
        cleaned_row: list[str] = []
        for idx in range(width):
            c = _sanitize_color(row[idx] if idx < len(row) else None, "#1a3b2b") or "#1a3b2b"
            cleaned_row.append(c)
        out.append(cleaned_row)
    return out


def normalize_terrain_palette(raw: Any) -> list[str] | None:
    """Normalize a [low, mid, high] gradient color stop list for procedural terrain."""
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    colors: list[str] = []
    for item in raw[:6]:
        c = _sanitize_color(item)
        if c:
            colors.append(c)
    return colors if len(colors) >= 2 else None


def sample_elevation_grid(
    grid: list[list[float]],
    x: float,
    z: float,
    *,
    scene_rx: float = 6.5,
    scene_rz: float = 6.5,
) -> float:
    """Bilinearly sample normalized heightfield `grid` across [-scene_rx, scene_rx] x [-scene_rz, scene_rz]."""
    rows = len(grid)
    cols = len(grid[0]) if rows > 0 else 0
    if rows < 2 or cols < 2:
        return 0.0
    u = max(0.0, min(1.0, (x / max(0.5, scene_rx)) * 0.5 + 0.5)) * (cols - 1)
    v = max(0.0, min(1.0, (z / max(0.5, scene_rz)) * 0.5 + 0.5)) * (rows - 1)
    c0 = min(cols - 2, int(math.floor(u)))
    r0 = min(rows - 2, int(math.floor(v)))
    fc = u - c0
    fr = v - r0
    h00 = float(grid[r0][c0])
    h10 = float(grid[r0][c0 + 1])
    h01 = float(grid[r0 + 1][c0])
    h11 = float(grid[r0 + 1][c0 + 1])
    return round(
        (h00 * (1.0 - fc) + h10 * fc) * (1.0 - fr) + (h01 * (1.0 - fc) + h11 * fc) * fr,
        4,
    )


def sanitize_svg_markup(svg_text: str) -> str:
    """Validate and strip script/event tags from an SVG asset."""
    raw = (svg_text or "").strip()
    if "<svg" not in raw.lower():
        raise ValueError("SVG content must contain an <svg> root element.")
    cleaned = _SVG_SCRIPT_RE.sub("", raw)
    cleaned = _SVG_ON_EVENT_RE.sub("", cleaned)
    return cleaned


def save_svg_asset(
    sim_dir: Path,
    sim_id: str,
    *,
    filename: str,
    svg_content: str,
) -> SimAssetRecord:
    """Write a procedural SVG sprite or texture cleanly into `sim_dir/assets/`."""
    ensure_sim_workspace(sim_dir)
    leaf = sanitize_filename(filename, default="sprite.svg")
    if not leaf.lower().endswith(".svg"):
        leaf = f"{Path(leaf).stem}.svg"
    clean_svg = sanitize_svg_markup(svg_content)
    dest = (sim_dir / "assets" / leaf).resolve()
    dest.write_text(clean_svg, encoding="utf-8")
    return SimAssetRecord(
        name=leaf,
        path=f"assets/{leaf}",
        kind="image",
        mime_type="image/svg+xml",
        size_bytes=len(clean_svg.encode("utf-8")),
        url=f"/api/simulations/{sim_id}/assets/{leaf}",
    )


# ---------------------------------------------------------------------------
# Procedural glTF 2.0 mesh generator (NumPy -> embedded PBR glTF JSON)
# ---------------------------------------------------------------------------


def _hex_to_rgb_floats(color_str: str | None, default: tuple[float, float, float] = (0.18, 0.77, 0.71)) -> list[float]:
    if not color_str:
        return [default[0], default[1], default[2]]
    s = color_str.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) >= 6:
        try:
            r = int(s[0:2], 16) / 255.0
            g = int(s[2:4], 16) / 255.0
            b = int(s[4:6], 16) / 255.0
            return [round(r, 4), round(g, 4), round(b, 4)]
        except ValueError:
            pass
    return [default[0], default[1], default[2]]


def _rotation_matrix_xyz(rx: float, ry: float, rz: float) -> np.ndarray:
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    Rx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float32)
    Ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float32)
    Rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    return Rz @ Ry @ Rx


def _box_mesh(w: float = 0.4, h: float = 0.4, d: float = 0.4) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    hw, hh, hd = w * 0.5, h * 0.5, d * 0.5
    faces = [
        ((0, 0, 1), [(-hw, -hh, hd), (hw, -hh, hd), (hw, hh, hd), (-hw, hh, hd)]),
        ((0, 0, -1), [(hw, -hh, -hd), (-hw, -hh, -hd), (-hw, hh, -hd), (hw, hh, -hd)]),
        ((1, 0, 0), [(hw, -hh, hd), (hw, -hh, -hd), (hw, hh, -hd), (hw, hh, hd)]),
        ((-1, 0, 0), [(-hw, -hh, -hd), (-hw, -hh, hd), (-hw, hh, hd), (-hw, hh, -hd)]),
        ((0, 1, 0), [(-hw, hh, hd), (hw, hh, hd), (hw, hh, -hd), (-hw, hh, -hd)]),
        ((0, -1, 0), [(-hw, -hh, -hd), (hw, -hh, -hd), (hw, -hh, hd), (-hw, -hh, hd)]),
    ]
    verts: list[tuple[float, float, float]] = []
    norms: list[tuple[float, float, float]] = []
    inds: list[int] = []
    for nrm, quad in faces:
        base = len(verts)
        verts.extend(quad)
        norms.extend([nrm] * 4)
        inds.extend([base, base + 1, base + 2, base, base + 2, base + 3])
    return np.array(verts, dtype=np.float32), np.array(norms, dtype=np.float32), np.array(inds, dtype=np.uint32)


def _sphere_mesh(radius: float = 0.25, lat: int = 12, lon: int = 16) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    verts: list[list[float]] = []
    norms: list[list[float]] = []
    inds: list[int] = []
    for i in range(lat + 1):
        theta = i * math.pi / lat
        sin_t, cos_t = math.sin(theta), math.cos(theta)
        for j in range(lon + 1):
            phi = j * math.tau / lon
            nx = sin_t * math.cos(phi)
            ny = cos_t
            nz = sin_t * math.sin(phi)
            verts.append([nx * radius, ny * radius, nz * radius])
            norms.append([nx, ny, nz])
    row_len = lon + 1
    for i in range(lat):
        for j in range(lon):
            a = i * row_len + j
            b = a + row_len
            inds.extend([a, b, a + 1, b, b + 1, a + 1])
    return np.array(verts, dtype=np.float32), np.array(norms, dtype=np.float32), np.array(inds, dtype=np.uint32)


def _cone_or_cylinder_mesh(
    rt: float = 0.18, rb: float = 0.18, height: float = 0.45, segs: int = 14
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    verts: list[list[float]] = []
    norms: list[list[float]] = []
    inds: list[int] = []
    hh = height * 0.5
    slope = (rb - rt) / max(1e-4, height)
    for i in range(segs + 1):
        a = (i / segs) * math.tau
        ca, sa = math.cos(a), math.sin(a)
        nlen = math.hypot(ca, slope, sa) or 1.0
        nrm = [ca / nlen, slope / nlen, sa / nlen]
        verts.append([ca * rt, hh, sa * rt])
        norms.append(nrm)
        verts.append([ca * rb, -hh, sa * rb])
        norms.append(nrm)
    for i in range(segs):
        t0, b0 = i * 2, i * 2 + 1
        t1, b1 = (i + 1) * 2, (i + 1) * 2 + 1
        inds.extend([t0, b0, b1, t0, b1, t1])
    # Top and bottom caps
    for is_top, rad_c, y_val in ((True, rt, hh), (False, rb, -hh)):
        if rad_c <= 1e-4:
            continue
        c_idx = len(verts)
        ny = 1.0 if is_top else -1.0
        verts.append([0.0, y_val, 0.0])
        norms.append([0.0, ny, 0.0])
        for i in range(segs + 1):
            a = (i / segs) * math.tau
            verts.append([math.cos(a) * rad_c, y_val, math.sin(a) * rad_c])
            norms.append([0.0, ny, 0.0])
        for i in range(segs):
            if is_top:
                inds.extend([c_idx, c_idx + 1 + i + 1, c_idx + 1 + i])
            else:
                inds.extend([c_idx, c_idx + 1 + i, c_idx + 1 + i + 1])
    return np.array(verts, dtype=np.float32), np.array(norms, dtype=np.float32), np.array(inds, dtype=np.uint32)


def _torus_mesh(major_r: float = 0.28, tube_r: float = 0.06, segs_u: int = 20, segs_v: int = 10) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    verts: list[list[float]] = []
    norms: list[list[float]] = []
    inds: list[int] = []
    for i in range(segs_u + 1):
        u = (i / segs_u) * math.tau
        cu, su = math.cos(u), math.sin(u)
        for j in range(segs_v + 1):
            v = (j / segs_v) * math.tau
            cv, sv = math.cos(v), math.sin(v)
            x = (major_r + tube_r * cv) * cu
            y = tube_r * sv
            z = (major_r + tube_r * cv) * su
            verts.append([x, y, z])
            norms.append([cv * cu, sv, cv * su])
    stride = segs_v + 1
    for i in range(segs_u):
        for j in range(segs_v):
            a = i * stride + j
            b = a + stride
            inds.extend([a, b, a + 1, b, b + 1, a + 1])
    return np.array(verts, dtype=np.float32), np.array(norms, dtype=np.float32), np.array(inds, dtype=np.uint32)


def _polygon_prism_mesh(points: list[list[float]], depth: float = 0.2) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if len(points) < 3:
        return _box_mesh(0.35, depth, 0.35)
    pts = [(float(p[0]), float(p[1])) for p in points[:32]]
    cx = sum(p[0] for p in pts) / len(pts)
    cz = sum(p[1] for p in pts) / len(pts)
    hh = max(0.02, depth) * 0.5
    n = len(pts)
    verts: list[list[float]] = []
    norms: list[list[float]] = []
    inds: list[int] = []
    # Top cap
    top_c = 0
    verts.append([cx, hh, cz])
    norms.append([0.0, 1.0, 0.0])
    for px, pz in pts:
        verts.append([px, hh, pz])
        norms.append([0.0, 1.0, 0.0])
    for i in range(n):
        nxt = (i + 1) % n
        inds.extend([top_c, 1 + nxt, 1 + i])
    # Bottom cap
    bot_c = len(verts)
    verts.append([cx, -hh, cz])
    norms.append([0.0, -1.0, 0.0])
    for px, pz in pts:
        verts.append([px, -hh, pz])
        norms.append([0.0, -1.0, 0.0])
    for i in range(n):
        nxt = (i + 1) % n
        inds.extend([bot_c, bot_c + 1 + i, bot_c + 1 + nxt])
    # Side walls
    for i in range(n):
        x0, z0 = pts[i]
        x1, z1 = pts[(i + 1) % n]
        dx, dz = x1 - x0, z1 - z0
        slen = math.hypot(dx, dz) or 1.0
        nx_s, nz_s = dz / slen, -dx / slen
        base = len(verts)
        verts.extend([[x0, hh, z0], [x1, hh, z1], [x1, -hh, z1], [x0, -hh, z0]])
        norms.extend([[nx_s, 0.0, nz_s]] * 4)
        inds.extend([base, base + 1, base + 2, base, base + 2, base + 3])
    return np.array(verts, dtype=np.float32), np.array(norms, dtype=np.float32), np.array(inds, dtype=np.uint32)


def _primitive_buffers(part: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    shape = str(part.get("shape") or "box")
    args = part.get("args") or []
    if shape == "polygon" and isinstance(part.get("points"), list):
        return _polygon_prism_mesh(part["points"], float(part.get("depth") or 0.18))
    if shape == "sphere" or shape in ("icosahedron", "dodecahedron"):
        r = float(args[0]) if args else 0.22
        lat = 4 if shape == "icosahedron" else 12
        return _sphere_mesh(radius=max(0.02, r), lat=lat, lon=max(6, lat * 2))
    if shape == "octahedron":
        r = float(args[0]) if args else 0.25
        return _sphere_mesh(radius=max(0.02, r), lat=2, lon=4)
    if shape == "cone":
        r = float(args[0]) if len(args) > 0 else 0.2
        h = float(args[1]) if len(args) > 1 else 0.45
        return _cone_or_cylinder_mesh(rt=0.0, rb=max(0.02, r), height=max(0.04, h))
    if shape in ("cylinder", "capsule"):
        rt = float(args[0]) if len(args) > 0 else 0.16
        rb = float(args[1]) if len(args) > 1 else rt
        h = float(args[2]) if len(args) > 2 else (float(args[1]) if shape == "capsule" and len(args) > 1 else 0.45)
        return _cone_or_cylinder_mesh(rt=max(0.01, rt), rb=max(0.01, rb), height=max(0.04, h))
    if shape in ("torus", "ring"):
        mr = float(args[0]) if len(args) > 0 else 0.26
        tr = float(args[1]) if len(args) > 1 else 0.05
        return _torus_mesh(major_r=max(0.04, mr), tube_r=max(0.01, tr))
    w = float(args[0]) if len(args) > 0 else 0.36
    h = float(args[1]) if len(args) > 1 else (0.04 if shape == "plane" else 0.36)
    d = float(args[2]) if len(args) > 2 else 0.36
    return _box_mesh(w=max(0.02, w), h=max(0.01, h), d=max(0.02, d))


def build_gltf_from_parts(mesh_parts: list[dict[str, Any]], *, default_color: str = "#2ec4b6") -> str:
    """Compile declarative `mesh_parts` into a standalone embedded glTF 2.0 JSON asset."""
    norm_parts = normalize_mesh_parts(mesh_parts)
    if not norm_parts:
        raise ValueError("At least one valid part in mesh_parts is required to generate a glTF model.")

    blob = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []

    def _append_bytes(raw: bytes, *, target: int) -> int:
        while len(blob) % 4 != 0:
            blob.append(0)
        offset = len(blob)
        blob.extend(raw)
        bv_idx = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(raw), "target": target})
        return bv_idx

    for idx, part in enumerate(norm_parts):
        verts, norms, inds = _primitive_buffers(part)
        pos = part.get("pos") or [0.0, 0.0, 0.0]
        rot = part.get("rot") or [0.0, 0.0, 0.0]
        scl = part.get("scale") or [1.0, 1.0, 1.0]
        rmat = _rotation_matrix_xyz(float(rot[0]), float(rot[1]), float(rot[2]))
        s_arr = np.array(scl, dtype=np.float32)
        p_arr = np.array(pos, dtype=np.float32)

        t_verts = ((verts * s_arr) @ rmat.T) + p_arr
        inv_s = np.array([1.0 / max(1e-4, abs(float(x))) for x in s_arr], dtype=np.float32)
        t_norms = (norms * inv_s) @ rmat.T
        nlen = np.linalg.norm(t_norms, axis=1, keepdims=True)
        nlen = np.where(nlen < 1e-6, 1.0, nlen)
        t_norms = (t_norms / nlen).astype(np.float32)

        bv_pos = _append_bytes(t_verts.astype("<f4").tobytes(), target=34962)
        bv_nrm = _append_bytes(t_norms.astype("<f4").tobytes(), target=34962)
        bv_idx = _append_bytes(inds.astype("<u4").tobytes(), target=34963)

        v_min = [round(float(x), 5) for x in t_verts.min(axis=0)]
        v_max = [round(float(x), 5) for x in t_verts.max(axis=0)]

        acc_pos = len(accessors)
        accessors.append({"bufferView": bv_pos, "componentType": 5126, "count": len(t_verts), "type": "VEC3", "min": v_min, "max": v_max})
        acc_nrm = len(accessors)
        accessors.append({"bufferView": bv_nrm, "componentType": 5126, "count": len(t_norms), "type": "VEC3"})
        acc_ind = len(accessors)
        accessors.append({"bufferView": bv_idx, "componentType": 5125, "count": int(inds.size), "type": "SCALAR"})

        rgb = _hex_to_rgb_floats(part.get("color") or default_color)
        opacity = float(part.get("opacity", 1.0))
        mat: dict[str, Any] = {
            "pbrMetallicRoughness": {
                "baseColorFactor": [*rgb, round(opacity, 4)],
                "metallicFactor": float(part.get("metalness", 0.25)),
                "roughnessFactor": float(part.get("roughness", 0.45)),
            },
            "doubleSided": bool(part.get("double_side", False)),
        }
        if opacity < 0.999:
            mat["alphaMode"] = "BLEND"
        if part.get("emissive"):
            e_rgb = _hex_to_rgb_floats(part["emissive"])
            mat["emissiveFactor"] = e_rgb

        mat_idx = len(materials)
        materials.append(mat)
        mesh_idx = len(meshes)
        meshes.append({
            "name": str(part.get("id") or f"part_{idx + 1}"),
            "primitives": [{"attributes": {"POSITION": acc_pos, "NORMAL": acc_nrm}, "indices": acc_ind, "material": mat_idx}],
        })
        nodes.append({"name": f"node_{idx + 1}", "mesh": mesh_idx})

    b64 = base64.b64encode(bytes(blob)).decode("ascii")
    gltf = {
        "asset": {"version": "2.0", "generator": "orriven-sim-assets"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"uri": f"data:application/octet-stream;base64,{b64}", "byteLength": len(blob)}],
    }
    return json.dumps(gltf, separators=(",", ":"))


def save_gltf_asset(
    sim_dir: Path,
    sim_id: str,
    *,
    filename: str,
    mesh_parts: list[dict[str, Any]],
    default_color: str = "#2ec4b6",
) -> SimAssetRecord:
    """Compile `mesh_parts` to a real embedded `.gltf` file inside `sim_dir/assets/`."""
    ensure_sim_workspace(sim_dir)
    leaf = sanitize_filename(filename, default="model.gltf")
    if not leaf.lower().endswith(".gltf"):
        leaf = f"{Path(leaf).stem}.gltf"
    gltf_json = build_gltf_from_parts(mesh_parts, default_color=default_color)
    dest = (sim_dir / "assets" / leaf).resolve()
    dest.write_text(gltf_json, encoding="utf-8")
    return SimAssetRecord(
        name=leaf,
        path=f"assets/{leaf}",
        kind="model_3d",
        mime_type="model/gltf+json",
        size_bytes=len(gltf_json.encode("utf-8")),
        url=f"/api/simulations/{sim_id}/assets/{leaf}",
    )


def save_obj_asset(
    sim_dir: Path,
    sim_id: str,
    *,
    filename: str,
    obj_text: str,
) -> SimAssetRecord:
    """Write a raw `.obj` mesh text file inside `sim_dir/assets/`."""
    ensure_sim_workspace(sim_dir)
    leaf = sanitize_filename(filename, default="mesh.obj")
    if not leaf.lower().endswith(".obj"):
        leaf = f"{Path(leaf).stem}.obj"
    cleaned = (obj_text or "").strip()
    if not cleaned:
        raise ValueError("OBJ mesh text cannot be empty.")
    dest = (sim_dir / "assets" / leaf).resolve()
    dest.write_text(cleaned, encoding="utf-8")
    return SimAssetRecord(
        name=leaf,
        path=f"assets/{leaf}",
        kind="model_3d",
        mime_type="model/obj",
        size_bytes=len(cleaned.encode("utf-8")),
        url=f"/api/simulations/{sim_id}/assets/{leaf}",
    )


def clone_and_mutate_asset(
    base_spec: dict[str, Any],
    mutations: dict[str, Any],
    *,
    new_asset_id: str,
) -> dict[str, Any]:
    """Fork an existing asset blueprint and apply structural/color/part mutations (e.g. evolution)."""
    forked = copy.deepcopy(base_spec)
    forked["asset_id"] = sanitize_asset_id(new_asset_id)
    forked["parent_asset_id"] = base_spec.get("asset_id")
    if isinstance(mutations.get("label"), str) and mutations["label"].strip():
        forked["label"] = mutations["label"].strip()[:64]
    if isinstance(mutations.get("description"), str):
        forked["description"] = mutations["description"].strip()[:200]
    if "color" in mutations:
        cval = _sanitize_color(mutations["color"])
        if cval:
            forked["color"] = cval
    if isinstance(mutations.get("scale"), (int, float)):
        forked["scale"] = round(max(0.1, min(10.0, float(mutations["scale"]))), 4)
    if isinstance(mutations.get("scale_mult"), (int, float)):
        base_s = float(forked.get("scale") or 1.0)
        forked["scale"] = round(max(0.1, min(10.0, base_s * float(mutations["scale_mult"]))), 4)
    for uk in ("model_url", "sprite_url", "texture_url"):
        if isinstance(mutations.get(uk), str) and mutations[uk].strip():
            forked[uk] = mutations[uk].strip()[:MAX_ASSET_URL_LEN]

    parts = list(forked.get("mesh_parts") or [])
    if isinstance(mutations.get("mesh_parts"), list):
        parts = normalize_mesh_parts(mutations["mesh_parts"])
    else:
        remove_ids = {str(x) for x in (mutations.get("remove_parts") or [])}
        if remove_ids:
            parts = [p for p in parts if str(p.get("id")) not in remove_ids]
        if isinstance(mutations.get("tint_all"), str):
            tint = _sanitize_color(mutations["tint_all"])
            if tint:
                for p in parts:
                    p["color"] = tint
        if isinstance(mutations.get("add_parts"), list):
            parts.extend(normalize_mesh_parts(mutations["add_parts"]))
        parts = parts[:32]
    if parts:
        forked["mesh_parts"] = parts

    vecs = list(forked.get("vector_2d") or [])
    if isinstance(mutations.get("vector_2d"), list):
        vecs = normalize_vector_2d(mutations["vector_2d"])
    elif isinstance(mutations.get("add_vector_2d"), list):
        vecs = [*vecs, *normalize_vector_2d(mutations["add_vector_2d"])][:32]
    if vecs:
        forked["vector_2d"] = vecs

    return normalize_asset_spec(forked, key_hint=forked["asset_id"])


async def generate_external_image_asset(
    sim_dir: Path,
    sim_id: str,
    *,
    prompt: str,
    filename: str = "generated.png",
    model: str | None = None,
    size: str = "1024x1024",
) -> dict[str, Any]:
    """Optionally generate a PNG sprite/texture via configured LiteLLM image provider.

    Degrades gracefully when no external image model/API key is configured so
    procedural SVG/glTF authoring can proceed offline without blocking.
    """
    import os

    chosen_model = (model or "").strip() or os.environ.get("ORRIVEN_IMAGE_MODEL", "").strip()
    if not chosen_model:
        if os.environ.get("OPENAI_API_KEY"):
            chosen_model = "dall-e-3"
        elif os.environ.get("GEMINI_API_KEY"):
            chosen_model = "gemini/imagen-3.0-generate-002"
    if not chosen_model:
        return {
            "ok": False,
            "configured": False,
            "error": (
                "No external image generation model configured (set ORRIVEN_IMAGE_MODEL "
                "or OPENAI_API_KEY / GEMINI_API_KEY). Use procedural SVG or 3D glTF/mesh_parts instead."
            ),
        }
    try:
        import httpx
        import litellm

        resp: Any = await litellm.aimage_generation(
            prompt=prompt.strip()[:1000],
            model=chosen_model,
            n=1,
            size=size,
            response_format="b64_json",
        )
        data0 = (getattr(resp, "data", None) or [None])[0]
        if data0 is None:
            return {"ok": False, "configured": True, "error": "Image generation returned empty data."}

        img_bytes: bytes | None = None
        b64_val = getattr(data0, "b64_json", None) or (data0.get("b64_json") if isinstance(data0, dict) else None)
        if isinstance(b64_val, str) and b64_val.strip():
            img_bytes = base64.b64decode(b64_val.strip())
        else:
            url_val = getattr(data0, "url", None) or (data0.get("url") if isinstance(data0, dict) else None)
            if isinstance(url_val, str) and url_val.startswith("http"):
                async with httpx.AsyncClient(timeout=20.0) as client:
                    dl = await client.get(url_val)
                    dl.raise_for_status()
                    img_bytes = dl.content
        if not img_bytes:
            return {"ok": False, "configured": True, "error": "No image bytes in provider response."}

        ensure_sim_workspace(sim_dir)
        leaf = sanitize_filename(filename, default="generated.png")
        if not Path(leaf).suffix:
            leaf = f"{leaf}.png"
        dest = (sim_dir / "assets" / leaf).resolve()
        dest.write_bytes(img_bytes)
        rec = SimAssetRecord(
            name=leaf,
            path=f"assets/{leaf}",
            kind="image",
            mime_type="image/png",
            size_bytes=len(img_bytes),
            url=f"/api/simulations/{sim_id}/assets/{leaf}",
        )
        return {"ok": True, "configured": True, "model": chosen_model, "asset": rec.model_dump(mode="json")}
    except Exception as exc:
        return {"ok": False, "configured": True, "model": chosen_model, "error": str(exc)[:300]}
