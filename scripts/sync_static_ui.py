"""Build the React Web Workbench and copy static assets into src/orriven/server/static."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    web_dir = repo_root / "web"
    dist_dir = web_dir / "dist"
    target_dir = repo_root / "src" / "orriven" / "server" / "static"

    npm_cmd = shutil.which("npm") or "npm"
    subprocess.run([npm_cmd, "run", "build"], cwd=str(web_dir), check=True)
    if target_dir.exists():
        shutil.rmtree(target_dir)
    shutil.copytree(dist_dir, target_dir)
    print(f"Synced {dist_dir} -> {target_dir}")


if __name__ == "__main__":
    main()
