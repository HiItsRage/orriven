"""Safe local directory and file browser utilities for the Orriven Workbench."""

from __future__ import annotations

import os
import string
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from orriven.workspace.models import PathJail

IGNORED_SYSTEM_NAMES = {
    "$RECYCLE.BIN",
    "System Volume Information",
    "Recovery",
}

_PROJECT_SEARCH_SKIP_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}


class FsRoot(BaseModel):
    """Quick-access root directory shown in the folder browser."""

    label: str
    path: str


class FsEntry(BaseModel):
    """Single directory or file entry returned to the frontend browser."""

    name: str
    path: str
    kind: Literal["dir", "file"]
    is_git_repo: bool = False


class FsListPayload(BaseModel):
    """Directory listing snapshot for the folder/file picker."""

    current_path: str
    parent_path: str | None = None
    roots: list[FsRoot] = Field(default_factory=list)
    entries: list[FsEntry] = Field(default_factory=list)


def list_quick_roots(default_project_root: Path) -> list[FsRoot]:
    """Build quick navigation shortcuts for project root, home, and OS drives."""
    roots: list[FsRoot] = []
    seen: set[str] = set()

    def _add(label: str, path: Path) -> None:
        try:
            resolved = path.resolve()
            key = str(resolved)
            if resolved.is_dir() and key not in seen:
                seen.add(key)
                roots.append(FsRoot(label=label, path=key))
        except OSError:
            return

    _add("Project", default_project_root)
    home = Path.home()
    _add("Home", home)
    for sub in ("Projects", "Desktop", "Documents"):
        candidate = home / sub
        if candidate.is_dir():
            _add(sub, candidate)

    if os.name == "nt":
        for letter in string.ascii_uppercase:
            drive = Path(f"{letter}:\\")
            if drive.exists():
                _add(f"{letter}:", drive)
    else:
        _add("/", Path("/"))

    return roots


def _nearest_existing_dir(raw_path: str | None, fallback: Path) -> Path:
    if not raw_path or not raw_path.strip():
        return fallback.resolve()
    try:
        candidate = Path(raw_path.strip()).expanduser().resolve()
    except OSError:
        return fallback.resolve()

    if candidate.is_file():
        return candidate.parent
    while not candidate.exists() and candidate.parent != candidate:
        candidate = candidate.parent
    return candidate if candidate.is_dir() else fallback.resolve()


def browse_local_fs(
    raw_path: str | None,
    *,
    default_project_root: Path,
    query: str = "",
    limit: int = 350,
) -> FsListPayload:
    """List directories and files at raw_path for UI workspace linking."""
    target = _nearest_existing_dir(raw_path, default_project_root)
    parent = str(target.parent) if target.parent != target else None
    needle = query.strip().lower()

    entries: list[FsEntry] = []
    try:
        children = list(target.iterdir())
    except OSError as exc:
        raise ValueError(f"Cannot read directory '{target}': {exc}") from exc

    for child in children:
        name = child.name
        if name in IGNORED_SYSTEM_NAMES:
            continue
        if needle and needle not in name.lower():
            continue
        try:
            is_dir = child.is_dir()
            is_git = is_dir and (child / ".git").exists()
        except OSError:
            continue

        entries.append(
            FsEntry(
                name=name,
                path=str(child.resolve()),
                kind="dir" if is_dir else "file",
                is_git_repo=is_git,
            )
        )

    entries.sort(
        key=lambda e: (
            0 if e.kind == "dir" else 1,
            1 if e.name.startswith(".") else 0,
            e.name.lower(),
        )
    )

    return FsListPayload(
        current_path=str(target),
        parent_path=parent,
        roots=list_quick_roots(default_project_root),
        entries=entries[:limit],
    )


def create_local_folder(parent_path: str, folder_name: str) -> Path:
    """Create a direct child folder inside parent_path cleanly."""
    cleaned = folder_name.strip()
    if not cleaned or cleaned in (".", "..") or "/" in cleaned or "\\" in cleaned:
        raise ValueError("Folder name must be a single valid directory name.")
    parent = Path(parent_path).expanduser().resolve()
    if not parent.is_dir():
        raise ValueError(f"Parent directory does not exist: {parent_path}")
    target = (parent / cleaned).resolve()
    target.mkdir(parents=False, exist_ok=True)
    return target


class ProjectFileEntry(BaseModel):
    """Single file or directory inside a linked session workspace."""

    name: str
    path: str
    kind: Literal["dir", "file"]
    size_bytes: int = 0
    ext: str = ""


class ProjectFilesPayload(BaseModel):
    """Project-scoped directory listing returned to the right file browser."""

    root: str
    path: str
    entries: list[ProjectFileEntry] = Field(default_factory=list)


def list_project_files(
    project_root: Path,
    rel_path: str = ".",
    *,
    query: str = "",
    limit: int = 500,
) -> ProjectFilesPayload:
    """List workspace directories and files safely inside PathJail."""
    resolved_root = project_root.resolve()
    jail = PathJail(resolved_root)
    target = jail.resolve_path(rel_path or ".")
    if not target.is_dir():
        raise FileNotFoundError(f"Directory not found: {rel_path}")

    norm_dir = target.relative_to(resolved_root).as_posix() or "."
    needle = query.strip().lower()
    entries: list[ProjectFileEntry] = []

    if needle:
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in _PROJECT_SEARCH_SKIP_DIRS and d not in IGNORED_SYSTEM_NAMES
            )
            cur_dir = Path(dirpath)
            for fname in sorted(filenames):
                fpath = cur_dir / fname
                try:
                    rel = fpath.resolve().relative_to(resolved_root).as_posix()
                    if not str(fpath.resolve()).startswith(str(resolved_root)):
                        continue
                    size_b = fpath.stat().st_size
                except (OSError, ValueError):
                    continue
                if needle in rel.lower():
                    entries.append(
                        ProjectFileEntry(
                            name=fname,
                            path=rel,
                            kind="file",
                            size_bytes=size_b,
                            ext=fpath.suffix.lower(),
                        )
                    )
                    if len(entries) >= limit:
                        break
            if len(entries) >= limit:
                break
        return ProjectFilesPayload(root=str(resolved_root), path=norm_dir, entries=entries)

    try:
        children = list(target.iterdir())
    except OSError as exc:
        raise ValueError(f"Cannot read directory '{norm_dir}': {exc}") from exc

    for child in children:
        name = child.name
        if name == ".git" or name in IGNORED_SYSTEM_NAMES:
            continue
        try:
            resolved_child = child.resolve()
            rel = resolved_child.relative_to(resolved_root).as_posix()
            is_dir = resolved_child.is_dir()
            size_b = 0 if is_dir else resolved_child.stat().st_size
        except (OSError, ValueError):
            continue
        entries.append(
            ProjectFileEntry(
                name=name,
                path=rel,
                kind="dir" if is_dir else "file",
                size_bytes=size_b,
                ext="" if is_dir else resolved_child.suffix.lower(),
            )
        )

    entries.sort(
        key=lambda e: (
            0 if e.kind == "dir" else 1,
            1 if e.name.startswith(".") else 0,
            e.name.lower(),
        )
    )
    return ProjectFilesPayload(root=str(resolved_root), path=norm_dir, entries=entries[:limit])
