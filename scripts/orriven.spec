# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone Orriven bundles on Windows and Linux."""

from __future__ import annotations

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

SCRIPTS_DIR = Path(SPECPATH).resolve()
ROOT = SCRIPTS_DIR.parent
ENTRY = SCRIPTS_DIR / "pyinstaller_entry.py"
STATIC_DIR = ROOT / "src" / "orriven" / "server" / "static"

if not (STATIC_DIR / "index.html").is_file():
    raise FileNotFoundError(
        f"Missing compiled Web Workbench UI at {STATIC_DIR}. "
        "Run `uv run python scripts/sync_static_ui.py` before running PyInstaller."
    )

datas = [
    (str(STATIC_DIR), "orriven/server/static"),
    (str(ROOT / "LICENSE"), "."),
]
binaries = []
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "aiosqlite",
    "tiktoken_ext",
    "tiktoken_ext.openai_public",
]

hiddenimports += collect_submodules("orriven")

for pkg in ("tiktoken", "tiktoken_ext", "rich"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

for pkg in ("sqlite_vec", "litellm", "textual", "mcp", "docker"):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception:
        pass

ico_path = ROOT / "assets" / "orriven-logo.ico"

a = Analysis(
    [str(ENTRY)],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "pyright", "ruff", "playwright", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="orriven",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=str(ico_path) if ico_path.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="orriven",
)
