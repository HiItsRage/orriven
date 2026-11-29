"""Unit tests for packaging metadata, frozen runtime paths, installers, and release manifests."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from orriven import __version__
from orriven.core.proc import (
    INTERNAL_PY_EVAL_FLAG,
    INTERNAL_PY_FILE_FLAG,
    build_python_exec_command,
)
from orriven.server.app import _default_web_dist_dir

ROOT = Path(__file__).resolve().parents[2]


def test_version_matches_pyproject() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == __version__
    assert pyproject["project"]["scripts"]["orriven"] == "orriven.cli.main:main"


def test_frozen_helpers_and_web_dist_resolution(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    cmd_script = build_python_exec_command(script_path=tmp_path / "sim.py", script_args=["step"])
    assert cmd_script == [sys.executable, "-I", str(tmp_path / "sim.py"), "step"]

    cmd_eval = build_python_exec_command(code="print(1)")
    assert cmd_eval == [sys.executable, "-I", "-c", "print(1)"]

    bundle_root = tmp_path / "_meipass"
    static_dir = bundle_root / "orriven" / "server" / "static"
    static_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle_root), raising=False)

    assert _default_web_dist_dir() == static_dir
    assert build_python_exec_command(script_path=tmp_path / "sim.py", script_args=["action"]) == [
        sys.executable,
        INTERNAL_PY_FILE_FLAG,
        str(tmp_path / "sim.py"),
        "action",
    ]
    assert build_python_exec_command(code="print(2)") == [
        sys.executable,
        INTERNAL_PY_EVAL_FLAG,
        "print(2)",
    ]


def test_one_liner_installers_valid() -> None:
    sh_path = ROOT / "scripts" / "install.sh"
    ps1_path = ROOT / "scripts" / "install.ps1"
    assert sh_path.is_file()
    assert ps1_path.is_file()

    sh_text = sh_path.read_text(encoding="utf-8")
    ps1_text = ps1_path.read_text(encoding="utf-8")
    assert "HiItsRage/orriven" in sh_text
    assert "SHA256SUMS.txt" in sh_text
    assert "uv tool install --python 3.13" in sh_text

    assert "HiItsRage/orriven" in ps1_text
    assert "SHA256SUMS.txt" in ps1_text
    assert "uv tool install --python 3.13" in ps1_text

    if os.name == "nt":
        ps_exe = shutil.which("pwsh") or shutil.which("powershell")
        if ps_exe:
            res = subprocess.run(
                [
                    ps_exe,
                    "-NoProfile",
                    "-Command",
                    (
                        "$e=$null;"
                        f"[System.Management.Automation.Language.Parser]::ParseFile('{ps1_path}',[ref]$null,[ref]$e);"
                        "if($e.Count -gt 0){throw ($e|Out-String)}"
                    ),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            assert res.returncode == 0, res.stderr
    else:
        sh_bin = shutil.which("sh")
        if sh_bin:
            res = subprocess.run([sh_bin, "-n", str(sh_path)], capture_output=True, text=True)
            assert res.returncode == 0, res.stderr


def test_generate_manifests_outputs_os_packages(tmp_path: Path) -> None:
    manifest_mod_path = ROOT / "scripts" / "generate_manifests.py"
    spec = importlib.util.spec_from_file_location("orriven_generate_manifests", manifest_mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    generate_manifests = mod.generate_manifests

    ver = __version__
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / f"orriven-v{ver}-windows-x86_64.zip").write_bytes(b"zip-bytes")
    (dist_dir / f"orriven-v{ver}-windows-x86_64-setup.exe").write_bytes(b"exe-bytes")
    (dist_dir / f"orriven-v{ver}-linux-x86_64.tar.gz").write_bytes(b"tgz-bytes")
    (dist_dir / f"orriven-{ver}.tar.gz").write_bytes(b"sdist-bytes")

    out_dir = tmp_path / "manifests"
    written = generate_manifests(dist_dir, out_dir, version=ver)
    names = {p.name for p in written}
    assert {
        "orriven.json",
        "HiItsRage.Orriven.yaml",
        "HiItsRage.Orriven.installer.yaml",
        "HiItsRage.Orriven.locale.en-US.yaml",
        "PKGBUILD",
        "orriven.rb",
    } <= names

    scoop = json.loads((out_dir / "scoop" / "orriven.json").read_text(encoding="utf-8"))
    assert scoop["version"] == ver
    assert scoop["bin"] == "orriven.exe"
