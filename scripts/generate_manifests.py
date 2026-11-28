"""Generate Winget, Scoop, Homebrew, and AUR manifests for an Orriven release."""

from __future__ import annotations

import hashlib
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "HiItsRage/orriven"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _project_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def generate_manifests(dist_dir: Path, out_dir: Path, version: str | None = None) -> list[Path]:
    ver = version or _project_version()
    tag = f"v{ver}"
    base_url = f"https://github.com/{REPO}/releases/download/{tag}"

    win_zip = dist_dir / f"orriven-{tag}-windows-x86_64.zip"
    win_setup = dist_dir / f"orriven-{tag}-windows-x86_64-setup.exe"
    lin_tgz = dist_dir / f"orriven-{tag}-linux-x86_64.tar.gz"
    sdist = dist_dir / f"orriven-{ver}.tar.gz"

    written: list[Path] = []
    out_dir.mkdir(parents=True, exist_ok=True)

    if win_zip.is_file():
        scoop_dir = out_dir / "scoop"
        scoop_dir.mkdir(parents=True, exist_ok=True)
        scoop_file = scoop_dir / "orriven.json"
        scoop_data = {
            "version": ver,
            "description": "Self-evolving multi-agent orchestration workbench",
            "homepage": f"https://github.com/{REPO}",
            "license": "MIT",
            "architecture": {
                "64bit": {
                    "url": f"{base_url}/{win_zip.name}",
                    "hash": _sha256(win_zip),
                    "extract_dir": "orriven",
                }
            },
            "bin": "orriven.exe",
            "checkver": "github",
            "autoupdate": {
                "architecture": {
                    "64bit": {
                        "url": f"https://github.com/{REPO}/releases/download/v$version/orriven-v$version-windows-x86_64.zip"
                    }
                }
            },
        }
        scoop_file.write_text(json.dumps(scoop_data, indent=2) + "\n", encoding="utf-8")
        written.append(scoop_file)

    winget_source = win_setup if win_setup.is_file() else (win_zip if win_zip.is_file() else None)
    if winget_source is not None:
        winget_dir = out_dir / "winget" / f"v{ver}"
        winget_dir.mkdir(parents=True, exist_ok=True)
        win_hash = _sha256(winget_source).upper()
        installer_type = "inno" if winget_source == win_setup else "zip"
        nested_block = (
            "    NestedInstallerType: portable\n"
            "    NestedInstallerFiles:\n"
            "      - RelativeFilePath: orriven\\orriven.exe\n"
            "        PortableCommandAlias: orriven\n"
            if installer_type == "zip"
            else ""
        )
        ver_yaml = winget_dir / "HiItsRage.Orriven.yaml"
        ver_yaml.write_text(
            f"PackageIdentifier: HiItsRage.Orriven\n"
            f"PackageVersion: {ver}\n"
            f"DefaultLocale: en-US\n"
            f"ManifestType: version\n"
            f"ManifestVersion: 1.6.0\n",
            encoding="utf-8",
        )
        inst_yaml = winget_dir / "HiItsRage.Orriven.installer.yaml"
        inst_yaml.write_text(
            f"PackageIdentifier: HiItsRage.Orriven\n"
            f"PackageVersion: {ver}\n"
            f"InstallerType: {installer_type}\n"
            f"Installers:\n"
            f"  - Architecture: x64\n"
            f"    InstallerUrl: {base_url}/{winget_source.name}\n"
            f"    InstallerSha256: {win_hash}\n"
            f"{nested_block}"
            f"ManifestType: installer\n"
            f"ManifestVersion: 1.6.0\n",
            encoding="utf-8",
        )
        locale_yaml = winget_dir / "HiItsRage.Orriven.locale.en-US.yaml"
        locale_yaml.write_text(
            f"PackageIdentifier: HiItsRage.Orriven\n"
            f"PackageVersion: {ver}\n"
            f"PackageLocale: en-US\n"
            f"Publisher: HiItsRage\n"
            f"PackageName: Orriven\n"
            f"License: MIT\n"
            f"ShortDescription: Self-evolving multi-agent AI workbench and interactive simulation studio\n"
            f"PackageUrl: https://github.com/{REPO}\n"
            f"ManifestType: defaultLocale\n"
            f"ManifestVersion: 1.6.0\n",
            encoding="utf-8",
        )
        written.extend([ver_yaml, inst_yaml, locale_yaml])

    if lin_tgz.is_file():
        aur_dir = out_dir / "aur"
        aur_dir.mkdir(parents=True, exist_ok=True)
        pkgbuild = aur_dir / "PKGBUILD"
        lin_hash = _sha256(lin_tgz)
        pkgbuild.write_text(
            f"# Maintainer: HiItsRage <47044443+HiItsRage@users.noreply.github.com>\n"
            f"pkgname=orriven-bin\n"
            f"pkgver={ver}\n"
            f"pkgrel=1\n"
            f'pkgdesc="Self-evolving multi-agent AI workbench and interactive simulation studio"\n'
            f"arch=('x86_64')\n"
            f'url="https://github.com/{REPO}"\n'
            f"license=('MIT')\n"
            f"depends=('glibc')\n"
            f"provides=('orriven')\n"
            f"conflicts=('orriven')\n"
            f'source=("{base_url}/{lin_tgz.name}")\n'
            f"sha256sums=('{lin_hash}')\n\n"
            f"package() {{\n"
            f'  install -d "$pkgdir/opt/orriven" "$pkgdir/usr/bin"\n'
            f'  cp -a "$srcdir/orriven/." "$pkgdir/opt/orriven/"\n'
            f'  ln -s /opt/orriven/orriven "$pkgdir/usr/bin/orriven"\n'
            f"}}\n",
            encoding="utf-8",
        )
        written.append(pkgbuild)

    brew_src = lin_tgz if lin_tgz.is_file() else (sdist if sdist.is_file() else None)
    if brew_src is not None:
        brew_dir = out_dir / "homebrew"
        brew_dir.mkdir(parents=True, exist_ok=True)
        formula = brew_dir / "orriven.rb"
        brew_hash = _sha256(brew_src)
        if brew_src == lin_tgz:
            formula_body = (
                f"class Orriven < Formula\n"
                f'  desc "Self-evolving multi-agent AI workbench and interactive simulation studio"\n'
                f'  homepage "https://github.com/{REPO}"\n'
                f'  url "{base_url}/{brew_src.name}"\n'
                f'  sha256 "{brew_hash}"\n'
                f'  license "MIT"\n\n'
                f"  def install\n"
                f'    libexec.install Dir["*"]\n'
                f'    bin.install_symlink libexec/"orriven"\n'
                f"  end\n\n"
                f"  test do\n"
                f'    assert_match "orriven", shell_output("#{{bin}}/orriven --version")\n'
                f"  end\n"
                f"end\n"
            )
        else:
            formula_body = (
                f"class Orriven < Formula\n"
                f"  include Language::Python::Virtualenv\n\n"
                f'  desc "Self-evolving multi-agent AI workbench and interactive simulation studio"\n'
                f'  homepage "https://github.com/{REPO}"\n'
                f'  url "{base_url}/{brew_src.name}"\n'
                f'  sha256 "{brew_hash}"\n'
                f'  license "MIT"\n\n'
                f'  depends_on "python@3.13"\n\n'
                f"  def install\n"
                f'    virtualenv_install_with_resources(using: "python@3.13")\n'
                f"  end\n\n"
                f"  test do\n"
                f'    assert_match "orriven", shell_output("#{{bin}}/orriven --version")\n'
                f"  end\n"
                f"end\n"
            )
        formula.write_text(formula_body, encoding="utf-8")
        written.append(formula)

    return written


def main() -> None:
    dist_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else dist_dir / "manifests"
    files = generate_manifests(dist_dir, out_dir)
    for f in files:
        print(f"Generated manifest: {f}")


if __name__ == "__main__":
    main()
