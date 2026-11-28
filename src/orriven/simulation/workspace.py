"""Local simulation workspace management, asset storage, and sandboxed script runner."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import mimetypes
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from orriven.core.models import new_id, utc_now
from orriven.core.proc import build_python_exec_command

MAX_SIM_ASSET_BYTES = 25 * 1024 * 1024
MAX_WORKSPACE_READ_CHARS = 32_000
_SAFE_SIM_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")

IMAGE_ASSET_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
MODEL_3D_EXTENSIONS = {".glb", ".gltf", ".obj", ".stl", ".mtl"}
TEXT_WORKSPACE_EXTENSIONS = {
    ".py",
    ".json",
    ".md",
    ".txt",
    ".csv",
    ".tsv",
    ".yaml",
    ".yml",
    ".toml",
    ".js",
    ".ts",
    ".html",
    ".css",
    ".svg",
    ".gltf",
    ".obj",
    ".mtl",
}

ASSET_MIME_OVERRIDES: dict[str, str] = {
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".obj": "model/obj",
    ".stl": "model/stl",
    ".mtl": "text/plain",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".json": "application/json",
    ".py": "text/x-python",
    ".csv": "text/csv",
    ".md": "text/markdown",
}

_MIME_TO_EXT: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "model/gltf-binary": ".glb",
    "model/gltf+json": ".gltf",
    "text/csv": ".csv",
    "application/json": ".json",
    "text/x-python": ".py",
    "text/plain": ".txt",
    "text/markdown": ".md",
}

STARTER_SIM_MODEL_PY = '''"""Local custom simulation logic authored by Orriven & User.

Edit `on_step(state)` or `on_action(action_id, value, state)` to drive custom
physics, agent behavior, 2D draw primitives (`draw_2d`), metrics, or events.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def on_step(state: dict[str, Any]) -> dict[str, Any]:
    """Optional custom step hook called on each simulation advance.

    Args:
        state: Dict with keys tick, environment, parameters, entities, metrics.

    Returns:
        Optional delta dict with keys: entities, draw_2d, metrics, interactions, summary.
    """
    del state
    return {}


def on_action(action_id: str, value: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Optional handler for custom HUD buttons, sliders, toggles, and menus."""
    del action_id, value, state
    return {}


def _main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "step"
    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}
    if mode == "action":
        res = on_action(
            str(payload.get("action_id") or ""),
            payload.get("value"),
            dict(payload.get("state") or {}),
        )
    else:
        res = on_step(payload)
    sys.stdout.write(json.dumps(res if isinstance(res, dict) else {}))


if __name__ == "__main__":
    _main()
'''

_STARTER_HASH = hashlib.sha256(STARTER_SIM_MODEL_PY.encode("utf-8")).hexdigest()


class SimAssetRecord(BaseModel):
    """Metadata for a user-uploaded or generated asset inside a simulation workspace."""

    asset_id: str = Field(default_factory=lambda: new_id("ast"))
    name: str
    path: str
    kind: Literal["image", "model_3d", "data"] = "data"
    mime_type: str = "application/octet-stream"
    size_bytes: int = 0
    url: str
    created_at: str = Field(default_factory=lambda: utc_now().isoformat())


def sanitize_filename(name: str, default: str = "file.bin") -> str:
    """Normalize a filename into a safe workspace leaf name."""
    leaf = Path((name or "").strip()).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", leaf).strip("._")
    if not cleaned:
        return default
    if len(cleaned) <= 84:
        return cleaned
    stem = Path(cleaned).stem[:64]
    suffix = Path(cleaned).suffix[:18]
    return f"{stem}{suffix}"


def classify_asset_kind(suffix: str) -> Literal["image", "model_3d", "data"]:
    """Classify a workspace file extension into image, 3D model, or data/code."""
    ext = suffix.lower()
    if ext in IMAGE_ASSET_EXTENSIONS:
        return "image"
    if ext in MODEL_3D_EXTENSIONS:
        return "model_3d"
    return "data"


def guess_mime_type(path: Path) -> str:
    """Resolve accurate MIME type including 3D glTF/OBJ formats."""
    ext = path.suffix.lower()
    if ext in ASSET_MIME_OVERRIDES:
        return ASSET_MIME_OVERRIDES[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def resolve_sim_dir(simulations_dir: Path, sim_id: str) -> Path:
    """Resolve and validate the local workspace root directory for a simulation."""
    clean = (sim_id or "").strip()
    if not clean or not _SAFE_SIM_ID_RE.match(clean):
        raise ValueError(f"Invalid simulation identifier: {sim_id!r}")
    root = simulations_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    return (root / clean).resolve()


def safe_workspace_path(sim_dir: Path, rel_path: str) -> Path:
    """Resolve a workspace-relative path safely inside `sim_dir`."""
    cleaned = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        raise ValueError(f"Unsafe workspace path: {rel_path!r}")
    root = sim_dir.resolve()
    candidate = (root / cleaned).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError(f"Path escapes simulation workspace: {rel_path!r}")
    return candidate


def ensure_sim_workspace(sim_dir: Path, *, title: str = "New Simulation") -> Path:
    """Create the local simulation workspace directory, `assets/`, and starter files."""
    sim_dir.mkdir(parents=True, exist_ok=True)
    (sim_dir / "assets").mkdir(parents=True, exist_ok=True)
    readme = sim_dir / "README.md"
    if not readme.exists():
        readme.write_text(
            f"# {title or 'Orriven Simulation'}\n\n"
            "Local portable Orriven simulation workspace.\n"
            "- `sim_model.py`: Custom local solver/draw hooks (`on_step`, `on_action`)\n"
            "- `hud.json`: Stylized in-simulation HUD & menu layout\n"
            "- `world.json`: Persisted simulation environment snapshot\n"
            "- `assets/`: Uploaded sprites, textures, 3D models (`.glb`/`.gltf`/`.obj`), data\n",
            encoding="utf-8",
        )
    model_file = sim_dir / "sim_model.py"
    if not model_file.exists():
        model_file.write_text(STARTER_SIM_MODEL_PY, encoding="utf-8")
    return sim_dir


def delete_sim_workspace(sim_dir: Path) -> None:
    """Remove a simulation's local workspace folder cleanly."""
    if sim_dir.exists() and sim_dir.is_dir():
        shutil.rmtree(sim_dir, ignore_errors=True)


def list_workspace_files(sim_dir: Path, sim_id: str) -> list[dict[str, Any]]:
    """Return all user/system files and assets inside a simulation workspace."""
    if not sim_dir.exists():
        return []
    files: list[dict[str, Any]] = []
    for item in sorted(sim_dir.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(sim_dir).as_posix()
        if "/__pycache__/" in f"/{rel}/" or rel.endswith(".pyc"):
            continue
        ext = item.suffix.lower()
        is_asset = rel.startswith("assets/")
        url = (
            f"/api/simulations/{sim_id}/assets/{rel[len('assets/'):]}"
            if is_asset
            else f"/api/simulations/{sim_id}/files/{rel}"
        )
        stat = item.stat()
        files.append(
            {
                "path": rel,
                "name": item.name,
                "size_bytes": stat.st_size,
                "kind": classify_asset_kind(ext),
                "mime_type": guess_mime_type(item),
                "is_text": ext in TEXT_WORKSPACE_EXTENSIONS,
                "is_asset": is_asset,
                "url": url,
                "updated_at": datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
            }
        )
    return files


def read_workspace_file(
    sim_dir: Path, rel_path: str, *, max_chars: int = MAX_WORKSPACE_READ_CHARS
) -> dict[str, Any]:
    """Read a workspace text file safely (or metadata for binary assets)."""
    target = safe_workspace_path(sim_dir, rel_path)
    if not target.is_file():
        raise FileNotFoundError(f"Workspace file not found: {rel_path}")
    ext = target.suffix.lower()
    mime = guess_mime_type(target)
    size = target.stat().st_size
    if ext not in TEXT_WORKSPACE_EXTENSIONS and not mime.startswith("text/"):
        return {
            "path": target.relative_to(sim_dir).as_posix(),
            "binary": True,
            "mime_type": mime,
            "size_bytes": size,
            "content": None,
        }
    text = target.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > max_chars
    return {
        "path": target.relative_to(sim_dir).as_posix(),
        "binary": False,
        "mime_type": mime,
        "size_bytes": size,
        "truncated": truncated,
        "content": text[:max_chars],
    }


def write_workspace_file(sim_dir: Path, rel_path: str, content: str) -> Path:
    """Write or overwrite a UTF-8 file inside the simulation workspace."""
    target = safe_workspace_path(sim_dir, rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def edit_workspace_file(
    sim_dir: Path, rel_path: str, *, target_text: str, replacement: str
) -> Path:
    """Apply a targeted string replacement to an existing workspace file."""
    target = safe_workspace_path(sim_dir, rel_path)
    if not target.is_file():
        raise FileNotFoundError(f"Workspace file not found: {rel_path}")
    current = target.read_text(encoding="utf-8", errors="replace")
    if target_text not in current:
        raise ValueError(f"Target snippet not found in {rel_path}")
    updated = current.replace(target_text, replacement, 1)
    target.write_text(updated, encoding="utf-8")
    return target


def _decode_upload_bytes(upload: dict[str, Any]) -> tuple[bytes, str | None]:
    mime_hint = str(upload.get("mime_type") or "").strip() or None
    raw_b64 = ""
    data_url = str(upload.get("data_url") or "").strip()
    if data_url:
        if data_url.startswith("data:") and "," in data_url:
            header, raw_b64 = data_url.split(",", 1)
            if ";" in header:
                parsed_mime = header[5:].split(";", 1)[0].strip()
                if parsed_mime and not mime_hint:
                    mime_hint = parsed_mime
        else:
            raw_b64 = data_url
    elif upload.get("data_base64"):
        raw_b64 = str(upload["data_base64"]).strip()
    if not raw_b64:
        raise ValueError("Uploaded asset must include data_url or data_base64.")
    try:
        decoded = base64.b64decode(raw_b64, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"Invalid base64 asset payload: {exc}") from exc
    if len(decoded) > MAX_SIM_ASSET_BYTES:
        raise ValueError(f"Asset exceeds {MAX_SIM_ASSET_BYTES // (1024 * 1024)} MB limit.")
    return decoded, mime_hint


def ingest_sim_asset(
    sim_dir: Path,
    sim_id: str,
    upload: dict[str, Any],
) -> SimAssetRecord:
    """Save an uploaded PNG/SVG/JPG/3D model/file into `sim_dir/assets/`."""
    ensure_sim_workspace(sim_dir)
    payload_bytes, mime_hint = _decode_upload_bytes(upload)
    raw_name = str(upload.get("name") or "asset.bin")
    clean_name = sanitize_filename(raw_name, default="asset.bin")
    ext = Path(clean_name).suffix.lower()
    if not ext and mime_hint:
        ext = _MIME_TO_EXT.get(mime_hint.lower(), ".bin")
        clean_name = f"{clean_name}{ext}"

    assets_dir = (sim_dir / "assets").resolve()
    dest = assets_dir / clean_name
    if dest.exists() and dest.read_bytes() != payload_bytes:
        stem = Path(clean_name).stem
        suffix = Path(clean_name).suffix
        idx = 2
        while (assets_dir / f"{stem}_{idx}{suffix}").exists():
            idx += 1
        clean_name = f"{stem}_{idx}{suffix}"
        dest = assets_dir / clean_name

    dest.write_bytes(payload_bytes)
    rel_path = f"assets/{clean_name}"
    resolved_mime = mime_hint or guess_mime_type(dest)
    return SimAssetRecord(
        name=clean_name,
        path=rel_path,
        kind=classify_asset_kind(dest.suffix),
        mime_type=resolved_mime,
        size_bytes=len(payload_bytes),
        url=f"/api/simulations/{sim_id}/assets/{clean_name}",
    )


def list_sim_assets(sim_dir: Path, sim_id: str) -> list[SimAssetRecord]:
    """List all uploaded/generated assets in `sim_dir/assets/`."""
    assets_dir = sim_dir / "assets"
    if not assets_dir.is_dir():
        return []
    out: list[SimAssetRecord] = []
    for item in sorted(assets_dir.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(assets_dir).as_posix()
        stat = item.stat()
        out.append(
            SimAssetRecord(
                asset_id=hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12],
                name=item.name,
                path=f"assets/{rel}",
                kind=classify_asset_kind(item.suffix),
                mime_type=guess_mime_type(item),
                size_bytes=stat.st_size,
                url=f"/api/simulations/{sim_id}/assets/{rel}",
                created_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
            )
        )
    return out


def has_custom_sim_model(sim_dir: Path) -> bool:
    """Return True if `sim_model.py` was customized beyond the starter scaffold."""
    model_file = sim_dir / "sim_model.py"
    if not model_file.is_file():
        return False
    digest = hashlib.sha256(model_file.read_bytes()).hexdigest()
    return digest != _STARTER_HASH


def run_sim_model_hook(
    sim_dir: Path,
    *,
    hook: Literal["step", "action"],
    payload: dict[str, Any],
    timeout_s: float = 6.0,
) -> dict[str, Any]:
    """Execute `sim_model.py` safely inside `sim_dir` with JSON stdin/stdout."""
    model_file = sim_dir / "sim_model.py"
    if not model_file.is_file():
        return {"ok": False, "error": "sim_model.py not found in workspace"}
    try:
        proc = subprocess.run(
            build_python_exec_command(script_path=model_file, script_args=[hook]),
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            cwd=str(sim_dir),
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"sim_model.py {hook} timed out after {timeout_s}s"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()[:1000]
        return {"ok": False, "error": err}
    raw_out = (proc.stdout or "").strip()
    if not raw_out:
        return {"ok": True, "result": {}}
    try:
        parsed = json.loads(raw_out)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"Invalid JSON from sim_model.py: {exc}"}
    if not isinstance(parsed, dict):
        return {"ok": False, "error": "sim_model.py must emit a JSON object"}
    return {"ok": True, "result": parsed}


def sync_workspace_state(
    sim_dir: Path,
    *,
    record_dict: dict[str, Any],
    hud_spec: dict[str, Any] | None = None,
) -> None:
    """Keep local `world.json` and `hud.json` synchronized with simulation state."""
    ensure_sim_workspace(sim_dir, title=str(record_dict.get("title") or "Simulation"))
    (sim_dir / "world.json").write_text(
        json.dumps(record_dict, indent=2, default=str), encoding="utf-8"
    )
    if hud_spec is not None:
        (sim_dir / "hud.json").write_text(
            json.dumps(hud_spec, indent=2, default=str), encoding="utf-8"
        )
