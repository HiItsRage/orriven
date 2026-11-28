"""Package built PyInstaller standalone bundles into OS-native archives (.zip / .tar.gz / .deb / .exe)."""

from __future__ import annotations

import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def project_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def normalized_arch() -> str:
    mach = platform.machine().lower()
    if mach in ("amd64", "x86_64", "x64"):
        return "x86_64"
    if mach in ("arm64", "aarch64"):
        return "arm64"
    return mach


def deb_arch(arch: str) -> str:
    return {"x86_64": "amd64", "arm64": "arm64"}.get(arch, arch)


def build_zip(bundle_dir: Path, out_zip: Path) -> Path:
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(bundle_dir.rglob("*")):
            if file_path.is_file():
                arc = Path("orriven") / file_path.relative_to(bundle_dir)
                zf.write(file_path, arc.as_posix())
    return out_zip


def build_tar_gz(bundle_dir: Path, out_tgz: Path) -> Path:
    if out_tgz.exists():
        out_tgz.unlink()
    with tarfile.open(out_tgz, "w:gz") as tf:
        for file_path in sorted(bundle_dir.rglob("*")):
            arc = Path("orriven") / file_path.relative_to(bundle_dir)
            tf.add(file_path, arcname=arc.as_posix(), recursive=False)
    return out_tgz


def build_deb(bundle_dir: Path, version: str, arch: str, dist_dir: Path) -> Path | None:
    dpkg_deb = shutil.which("dpkg-deb")
    if not dpkg_deb:
        print("dpkg-deb not found; skipping .deb package creation.")
        return None
    d_arch = deb_arch(arch)
    stage_dir = dist_dir / f"deb-stage-{version}-{d_arch}"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    opt_dir = stage_dir / "opt" / "orriven"
    usr_bin = stage_dir / "usr" / "bin"
    deb_meta = stage_dir / "DEBIAN"
    opt_dir.parent.mkdir(parents=True, exist_ok=True)
    usr_bin.mkdir(parents=True, exist_ok=True)
    deb_meta.mkdir(parents=True, exist_ok=True)

    shutil.copytree(bundle_dir, opt_dir, symlinks=True)
    bin_path = opt_dir / "orriven"
    if bin_path.exists():
        bin_path.chmod(bin_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    (usr_bin / "orriven").symlink_to("/opt/orriven/orriven")

    control = (
        f"Package: orriven\n"
        f"Version: {version}\n"
        f"Section: devel\n"
        f"Priority: optional\n"
        f"Architecture: {d_arch}\n"
        f"Maintainer: HiItsRage <47044443+HiItsRage@users.noreply.github.com>\n"
        f"Homepage: https://github.com/HiItsRage/orriven\n"
        f"Depends: libc6\n"
        f"Description: Multi-agent AI workbench and interactive simulation studio\n"
    )
    (deb_meta / "control").write_text(control, encoding="utf-8")

    out_deb = dist_dir / f"orriven_{version}_{d_arch}.deb"
    if out_deb.exists():
        out_deb.unlink()
    subprocess.run([dpkg_deb, "--build", "--root-owner-group", str(stage_dir), str(out_deb)], check=True)
    shutil.rmtree(stage_dir, ignore_errors=True)
    return out_deb


def maybe_build_inno_setup(bundle_dir: Path, version: str, dist_dir: Path) -> Path | None:
    iscc = shutil.which("iscc") or shutil.which("ISCC.exe")
    if not iscc:
        candidate = (
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
            / "Inno Setup 6"
            / "ISCC.exe"
        )
        if candidate.is_file():
            iscc = str(candidate)
    if not iscc:
        print("Inno Setup (ISCC.exe) not found; skipping Windows setup .exe installer.")
        return None
    iss = ROOT / "scripts" / "orriven.iss"
    subprocess.run(
        [
            iscc,
            f"/DMyAppVersion={version}",
            f"/DSourceDir={bundle_dir}",
            f"/DOutputDir={dist_dir}",
            str(iss),
        ],
        check=True,
    )
    setup_exe = dist_dir / f"orriven-v{version}-windows-x86_64-setup.exe"
    return setup_exe if setup_exe.is_file() else None


def main() -> None:
    dist_dir = ROOT / "dist"
    bundle_dir = dist_dir / "orriven"
    if not bundle_dir.is_dir():
        raise FileNotFoundError(f"Expected PyInstaller bundle at {bundle_dir}")
    ver = project_version()
    arch = normalized_arch()

    artifacts: list[Path] = []
    if sys.platform == "win32":
        artifacts.append(build_zip(bundle_dir, dist_dir / f"orriven-v{ver}-windows-{arch}.zip"))
        setup_exe = maybe_build_inno_setup(bundle_dir, ver, dist_dir)
        if setup_exe is not None:
            artifacts.append(setup_exe)
    elif sys.platform.startswith("linux"):
        artifacts.append(build_tar_gz(bundle_dir, dist_dir / f"orriven-v{ver}-linux-{arch}.tar.gz"))
        deb = build_deb(bundle_dir, ver, arch, dist_dir)
        if deb is not None:
            artifacts.append(deb)
    else:
        artifacts.append(build_tar_gz(bundle_dir, dist_dir / f"orriven-v{ver}-{sys.platform}-{arch}.tar.gz"))

    for item in artifacts:
        print(f"Built native artifact: {item}")


if __name__ == "__main__":
    main()
