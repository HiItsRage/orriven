"""Portable ZIP and JSON bundle export/import for standalone simulations."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path
from typing import Any

from orriven.simulation.workspace import TEXT_WORKSPACE_EXTENSIONS, safe_workspace_path

ORRSIM_BUNDLE_VERSION = 1
MAX_IMPORT_BYTES = 80 * 1024 * 1024


def export_simulation_zip(detail: dict[str, Any], sim_dir: Path) -> bytes:
    """Package a simulation record, events, messages, runs, code, and assets into a ZIP."""
    buf = io.BytesIO()
    sim = detail.get("simulation") or {}
    manifest_payload = {
        "orrsim_version": ORRSIM_BUNDLE_VERSION,
        "simulation": sim,
        "events": detail.get("events") or [],
        "messages": detail.get("messages") or [],
        "runs": detail.get("runs") or [],
    }
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("orrsim.json", json.dumps(manifest_payload, indent=2, default=str))
        if sim_dir.is_dir():
            for item in sorted(sim_dir.rglob("*")):
                if not item.is_file():
                    continue
                rel = item.relative_to(sim_dir).as_posix()
                if "/__pycache__/" in f"/{rel}/" or rel.endswith(".pyc"):
                    continue
                zf.write(item, f"workspace/{rel}")
    return buf.getvalue()


def export_simulation_json(detail: dict[str, Any], sim_dir: Path) -> dict[str, Any]:
    """Build a portable JSON representation (including text scripts and base64 assets)."""
    files: list[dict[str, Any]] = []
    if sim_dir.is_dir():
        for item in sorted(sim_dir.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(sim_dir).as_posix()
            if "/__pycache__/" in f"/{rel}/" or rel.endswith(".pyc"):
                continue
            raw = item.read_bytes()
            if len(raw) > 10 * 1024 * 1024:
                continue
            if item.suffix.lower() in TEXT_WORKSPACE_EXTENSIONS:
                files.append(
                    {
                        "path": rel,
                        "encoding": "utf-8",
                        "content": raw.decode("utf-8", errors="replace"),
                    }
                )
            else:
                files.append(
                    {
                        "path": rel,
                        "encoding": "base64",
                        "content": base64.b64encode(raw).decode("ascii"),
                    }
                )
    return {
        "orrsim_version": ORRSIM_BUNDLE_VERSION,
        "simulation": detail.get("simulation") or {},
        "events": detail.get("events") or [],
        "messages": detail.get("messages") or [],
        "runs": detail.get("runs") or [],
        "files": files,
    }


def _rewrite_asset_urls(obj: Any, old_id: str, new_id: str) -> Any:
    """Rewrite `/api/simulations/<old_id>/` references to `<new_id>` on import."""
    if not old_id or old_id == new_id:
        return obj
    old_prefix = f"/api/simulations/{old_id}/"
    new_prefix = f"/api/simulations/{new_id}/"
    if isinstance(obj, str):
        return obj.replace(old_prefix, new_prefix)
    if isinstance(obj, list):
        return [_rewrite_asset_urls(x, old_id, new_id) for x in obj]
    if isinstance(obj, dict):
        return {k: _rewrite_asset_urls(v, old_id, new_id) for k, v in obj.items()}
    return obj


def parse_imported_bundle(raw_bytes: bytes) -> dict[str, Any]:
    """Decode and validate an uploaded `.zip` or `.json` Orriven simulation bundle."""
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ValueError(f"Bundle exceeds {MAX_IMPORT_BYTES // (1024 * 1024)} MB import limit.")

    workspace_files: list[tuple[str, bytes]] = []
    manifest: dict[str, Any]
    if raw_bytes[:2] == b"PK":
        total_uncompressed = 0
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            if "orrsim.json" not in zf.namelist():
                raise ValueError("Invalid simulation archive: missing orrsim.json")
            manifest = json.loads(zf.read("orrsim.json").decode("utf-8"))
            for info in zf.infolist():
                if info.is_dir():
                    continue
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_IMPORT_BYTES:
                    raise ValueError("Archive uncompressed payload exceeds import size limit.")
                name = info.filename.replace("\\", "/").lstrip("/")
                if not name.startswith("workspace/"):
                    continue
                rel = name[len("workspace/") :]
                if not rel or ".." in Path(rel).parts:
                    continue
                workspace_files.append((rel, zf.read(info)))
    else:
        parsed = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(parsed, dict) or "simulation" not in parsed:
            raise ValueError("Invalid simulation JSON bundle: missing 'simulation' object.")
        manifest = parsed
        for entry in parsed.get("files") or []:
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            rel = str(entry["path"]).replace("\\", "/").lstrip("/")
            if ".." in Path(rel).parts:
                continue
            enc = str(entry.get("encoding") or "utf-8").lower()
            content_str = str(entry.get("content") or "")
            data = (
                base64.b64decode(content_str)
                if enc == "base64"
                else content_str.encode("utf-8")
            )
            workspace_files.append((rel, data))

    if not isinstance(manifest, dict) or not isinstance(manifest.get("simulation"), dict):
        raise ValueError("Bundle manifest lacks valid simulation metadata.")

    return {
        "simulation": dict(manifest["simulation"]),
        "events": list(manifest.get("events") or []),
        "messages": list(manifest.get("messages") or []),
        "runs": list(manifest.get("runs") or []),
        "workspace_files": workspace_files,
    }


def materialize_imported_workspace(
    sim_dir: Path,
    *,
    old_sim_id: str,
    new_sim_id: str,
    workspace_files: list[tuple[str, bytes]],
) -> None:
    """Write imported code & asset files safely into `sim_dir`."""
    sim_dir.mkdir(parents=True, exist_ok=True)
    for rel, content in workspace_files:
        target = safe_workspace_path(sim_dir, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.suffix.lower() in {
            ".json",
            ".md",
            ".py",
            ".txt",
            ".html",
            ".css",
            ".js",
            ".ts",
            ".svg",
            ".gltf",
            ".mtl",
            ".obj",
        }:
            txt = content.decode("utf-8", errors="replace")
            if old_sim_id and old_sim_id != new_sim_id:
                txt = txt.replace(f"/api/simulations/{old_sim_id}/", f"/api/simulations/{new_sim_id}/")
            target.write_text(txt, encoding="utf-8")
        else:
            target.write_bytes(content)


def rewrite_imported_bundle_ids(
    parsed: dict[str, Any],
    *,
    old_sim_id: str,
    new_sim_id: str,
) -> dict[str, Any]:
    """Update internal URL references inside imported simulation, events, and messages."""
    return {
        "simulation": _rewrite_asset_urls(parsed["simulation"], old_sim_id, new_sim_id),
        "events": _rewrite_asset_urls(parsed["events"], old_sim_id, new_sim_id),
        "messages": _rewrite_asset_urls(parsed["messages"], old_sim_id, new_sim_id),
        "runs": _rewrite_asset_urls(parsed["runs"], old_sim_id, new_sim_id),
    }
