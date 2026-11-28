"""Workspace stack detector, SKILL.md parser, and skill matching registry."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import yaml

from orriven.core.config import default_orriven_home
from orriven.core.models import DomainKind
from orriven.skills.catalog import BUILTIN_SKILLS
from orriven.skills.models import (
    SkillMatch,
    SkillSource,
    SkillSpec,
    WorkspaceStackProfile,
)

logger = logging.getLogger(__name__)

_IGNORED_SCAN_DIRS = {
    ".git",
    ".orriven",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    ".pytest_cache",
    "target",
}
_SAFE_SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


def validate_skill_id(raw_id: str) -> str:
    """Validate and normalize a safe slug skill identifier."""
    cleaned = raw_id.strip().lower().replace(" ", "-")
    if not _SAFE_SKILL_ID_RE.match(cleaned):
        raise ValueError(
            "Skill ID must match '^[a-z0-9][a-z0-9_-]{1,63}$' (slug chars only)."
        )
    return cleaned


def detect_workspace_stack(project_root: Path | None) -> WorkspaceStackProfile:
    """Inspect manifests and top-level files to detect language/framework stacks."""
    if project_root is None or not project_root.exists():
        return WorkspaceStackProfile()

    root = project_root.resolve()
    stacks: list[str] = []
    tags: list[str] = []
    checks: list[str] = []
    samples: list[str] = []

    def _add_stack(name: str, extra_tags: list[str], hint: str | None = None) -> None:
        if name not in stacks:
            stacks.append(name)
        for t in extra_tags:
            if t not in tags:
                tags.append(t)
        if hint and hint not in checks:
            checks.append(hint)

    # Bound directory scan for speed on huge monorepos
    ext_counts: dict[str, int] = {}
    for idx, p in enumerate(root.rglob("*")):
        if idx >= 450:
            break
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part in _IGNORED_SCAN_DIRS for part in rel.parts):
            continue
        if len(samples) < 25:
            samples.append(rel.as_posix())
        ext = p.suffix.lower()
        if ext:
            ext_counts[ext] = ext_counts.get(ext, 0) + 1

    # Python ecosystems
    pyproj = root / "pyproject.toml"
    req_txt = root / "requirements.txt"
    if pyproj.is_file() or req_txt.is_file() or ext_counts.get(".py", 0) > 0:
        py_blob = ""
        if pyproj.is_file():
            py_blob += pyproj.read_text(encoding="utf-8", errors="replace").lower()
        if req_txt.is_file():
            py_blob += "\n" + req_txt.read_text(encoding="utf-8", errors="replace").lower()
        _add_stack("python", ["python", "coding"], "pytest -q")
        if "fastapi" in py_blob or "starlette" in py_blob:
            _add_stack("fastapi", ["fastapi", "api", "backend"])
        if any(
            pkg in py_blob for pkg in ("pygame", "arcade", "ursina", "panda3d")
        ):
            _add_stack("pygame", ["pygame", "python", "game", "games"])
        if "sqlite" in py_blob or "aiosqlite" in py_blob or "sqlalchemy" in py_blob:
            _add_stack("sql", ["sql", "sqlite", "database"])

    # JS / TS ecosystems
    pkg_path = root / "package.json"
    if pkg_path.is_file() or ext_counts.get(".ts", 0) + ext_counts.get(".tsx", 0) > 0:
        pkg_deps: set[str] = set()
        pkg_scripts: dict[str, str] = {}
        if pkg_path.is_file():
            try:
                raw_pkg = json.loads(pkg_path.read_text(encoding="utf-8", errors="replace"))
                for sec in ("dependencies", "devDependencies", "peerDependencies"):
                    sec_map = raw_pkg.get(sec)
                    if isinstance(sec_map, dict):
                        pkg_deps.update(str(k).lower() for k in sec_map)
                if isinstance(raw_pkg.get("scripts"), dict):
                    pkg_scripts = {
                        str(k): str(v) for k, v in raw_pkg["scripts"].items()
                    }
            except (OSError, json.JSONDecodeError):
                pass
        build_hint = "npm run build" if "build" in pkg_scripts else None
        is_ts = (root / "tsconfig.json").is_file() or ext_counts.get(".ts", 0) > 0
        _add_stack(
            "typescript" if is_ts else "node",
            ["typescript", "javascript", "node"],
            build_hint,
        )
        if "test" in pkg_scripts and "npm test" not in checks:
            checks.append("npm test")
        if "react" in pkg_deps or ext_counts.get(".tsx", 0) > 0 or ext_counts.get(".jsx", 0) > 0:
            _add_stack("react", ["react", "tsx", "frontend", "ui"])
        if "three" in pkg_deps or "@react-three/fiber" in pkg_deps:
            _add_stack("threejs", ["three", "webgl", "3d", "game"])
        if "phaser" in pkg_deps or "pixi.js" in pkg_deps or "kaplay" in pkg_deps:
            _add_stack("web-game", ["phaser", "canvas", "game", "games"])
        if "tailwindcss" in pkg_deps:
            _add_stack("tailwind", ["tailwind", "css", "frontend"])

    # Standalone HTML/Canvas or game engine / systems manifests
    if (root / "index.html").is_file() and "react" not in stacks:
        _add_stack("html-web", ["html", "css", "canvas", "frontend"])

    cargo_toml = root / "Cargo.toml"
    if cargo_toml.is_file():
        cargo_blob = cargo_toml.read_text(encoding="utf-8", errors="replace").lower()
        _add_stack("rust", ["rust", "cargo"], "cargo check")
        if any(g in cargo_blob for g in ("bevy", "macroquad", "fyrox", "ggez")):
            _add_stack("bevy", ["bevy", "rust", "ecs", "game", "games"], "cargo test")

    if (root / "go.mod").is_file():
        _add_stack("go", ["go"], "go test ./...")

    # Unity project detection (Assets/ + ProjectSettings or Packages or .unity/.prefab/.asmdef)
    is_unity = (
        (root / "ProjectSettings" / "ProjectVersion.txt").is_file()
        or ((root / "Assets").is_dir() and (root / "Packages" / "manifest.json").is_file())
        or ext_counts.get(".unity", 0) > 0
        or ext_counts.get(".prefab", 0) > 0
        or ext_counts.get(".asmdef", 0) > 0
    )
    if is_unity:
        _add_stack("unity", ["unity", "csharp", "unity3d", "game", "games"])

    # Unreal Engine project detection (.uproject / .Target.cs / Unreal C++)
    has_uproject = any(root.glob("*.uproject"))
    is_unreal = has_uproject or any(
        s.endswith((".Target.cs", ".Build.cs")) for s in samples
    )
    if is_unreal:
        _add_stack("unreal", ["unreal", "ue5", "cpp", "game", "games"])

    # Godot project detection (project.godot / .gd / .tscn)
    if (
        (root / "project.godot").is_file()
        or ext_counts.get(".gd", 0) > 0
        or ext_counts.get(".tscn", 0) > 0
    ):
        _add_stack(
            "godot",
            ["godot", "gdscript", "tscn", "game", "games"],
            "godot --headless --quit",
        )

    # Generic C# / .NET / MonoGame (when not already covered cleanly)
    csproj_files = list(root.glob("*.csproj"))[:4]
    if csproj_files or any(root.glob("*.sln")) or ext_counts.get(".cs", 0) > 0:
        cs_blob = "\n".join(
            p.read_text(encoding="utf-8", errors="replace").lower() for p in csproj_files
        )
        if "unityengine" in cs_blob and "unity" not in stacks:
            _add_stack("unity", ["unity", "csharp", "unity3d", "game", "games"])
        if "monogame" in cs_blob or "fna" in cs_blob:
            _add_stack("monogame", ["monogame", "csharp", "game", "games"], "dotnet build")
        _add_stack(
            "csharp",
            ["csharp", "dotnet"],
            None if "unity" in stacks else "dotnet build",
        )

    # C / C++ / Raylib / SDL2 / SFML
    cmake_path = root / "CMakeLists.txt"
    if cmake_path.is_file() or (ext_counts.get(".cpp", 0) + ext_counts.get(".hpp", 0)) > 0:
        cmake_blob = (
            cmake_path.read_text(encoding="utf-8", errors="replace").lower()
            if cmake_path.is_file()
            else ""
        )
        cpp_tags = ["cpp"]
        if any(g in cmake_blob for g in ("raylib", "sdl2", "sdl3", "sfml")):
            cpp_tags.extend(["raylib", "sdl2", "game", "games"])
            _add_stack("cpp-game", cpp_tags)
        elif "unreal" not in stacks:
            _add_stack("cpp", cpp_tags)

    # Lua / LÖVE2D
    if (
        (root / "main.lua").is_file()
        or (root / "conf.lua").is_file()
        or ext_counts.get(".lua", 0) > 0
    ):
        _add_stack("love2d", ["lua", "love2d", "game", "games"])

    return WorkspaceStackProfile(
        detected_stacks=stacks,
        detected_tags=tags,
        verification_hints=checks,
        sample_files=samples,
    )


def _as_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, list):
        return [str(v).strip() for v in val if str(v).strip()]
    if isinstance(val, str):
        return [item.strip() for item in val.split(",") if item.strip()]
    return []


def _extract_bullets(section_text: str) -> list[str]:
    items: list[str] = []
    for line in section_text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("- ", "* ")):
            cleaned = stripped[2:].strip()
            if cleaned:
                items.append(cleaned)
    return items


def parse_skill_markdown(
    raw_text: str,
    *,
    skill_id: str,
    source: SkillSource,
    file_path: Path | None = None,
) -> SkillSpec:
    """Parse YAML frontmatter + markdown body into a structured SkillSpec."""
    meta: dict[str, Any] = {}
    body = raw_text.strip()
    if raw_text.startswith("---"):
        lines = raw_text.splitlines()
        end_idx: int | None = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end_idx = i
                break
        if end_idx is not None:
            front_raw = "\n".join(lines[1:end_idx])
            body = "\n".join(lines[end_idx + 1 :]).strip()
            loaded = yaml.safe_load(front_raw)
            if isinstance(loaded, dict):
                meta = loaded

    # Allow sections inside markdown headings when not set in frontmatter
    sections: dict[str, str] = {}
    cur_head: str | None = None
    cur_buf: list[str] = []
    remaining_body_lines: list[str] = []
    structured_headings = {
        "planner guidance": "planner_guidance",
        "craft principles": "craft_principles",
        "anti-slop rules": "anti_slop_rules",
        "verification checklist": "verification_checklist",
    }
    for line in body.splitlines():
        if line.startswith("## "):
            heading_key = structured_headings.get(line[3:].strip().lower())
            if cur_head is not None:
                sections[cur_head] = "\n".join(cur_buf).strip()
            cur_head = heading_key
            cur_buf = []
            if heading_key is None:
                remaining_body_lines.append(line)
        elif cur_head is not None:
            cur_buf.append(line)
        else:
            remaining_body_lines.append(line)
    if cur_head is not None:
        sections[cur_head] = "\n".join(cur_buf).strip()

    clean_body = "\n".join(remaining_body_lines).strip()
    if not clean_body:
        clean_body = body

    planner = _as_str_list(meta.get("planner_guidance")) or _extract_bullets(
        sections.get("planner_guidance", "")
    )
    craft = _as_str_list(meta.get("craft_principles")) or _extract_bullets(
        sections.get("craft_principles", "")
    )
    anti = _as_str_list(meta.get("anti_slop_rules")) or _extract_bullets(
        sections.get("anti_slop_rules", "")
    )
    checks = _as_str_list(meta.get("verification_checklist")) or _extract_bullets(
        sections.get("verification_checklist", "")
    )

    return SkillSpec(
        skill_id=validate_skill_id(str(meta.get("skill_id") or skill_id)),
        name=str(meta.get("name") or skill_id.replace("-", " ").title()).strip(),
        description=str(meta.get("description") or "").strip()
        or "Custom domain skill playbook.",
        domains=_as_str_list(meta.get("domains")) or ["general"],
        categories=_as_str_list(meta.get("categories")),
        tags=[t.lower() for t in _as_str_list(meta.get("tags"))],
        priority=int(meta.get("priority", 65) or 65),
        source=source,
        enabled=bool(meta.get("enabled", True)),
        planner_guidance=planner,
        craft_principles=craft,
        anti_slop_rules=anti,
        verification_checklist=checks,
        body=clean_body,
        file_path=str(file_path) if file_path else None,
    )


def render_skill_markdown(spec: SkillSpec) -> str:
    """Serialize a SkillSpec cleanly as YAML frontmatter + Markdown playbook."""
    front: dict[str, Any] = {
        "name": spec.name,
        "description": spec.description,
        "domains": spec.domains,
        "categories": spec.categories,
        "tags": spec.tags,
        "priority": spec.priority,
        "enabled": spec.enabled,
    }
    if spec.planner_guidance:
        front["planner_guidance"] = spec.planner_guidance
    if spec.craft_principles:
        front["craft_principles"] = spec.craft_principles
    if spec.anti_slop_rules:
        front["anti_slop_rules"] = spec.anti_slop_rules
    if spec.verification_checklist:
        front["verification_checklist"] = spec.verification_checklist
    yaml_txt = yaml.safe_dump(front, sort_keys=False, allow_unicode=True).strip()
    body_txt = spec.body.strip() or f"# {spec.name}\n\n{spec.description}"
    return f"---\n{yaml_txt}\n---\n\n{body_txt}\n"


class SkillRegistry:
    """Loads built-in, user-global (~/.orriven/skills), and workspace (.orriven/skills) skills."""

    def __init__(self, home_dir: Path | None = None) -> None:
        self.home_dir = (home_dir or default_orriven_home()).resolve()

    @property
    def user_skills_dir(self) -> Path:
        return self.home_dir / "skills"

    @property
    def _disabled_file(self) -> Path:
        return self.user_skills_dir / "_disabled.json"

    def _read_disabled_ids(self) -> set[str]:
        if not self._disabled_file.is_file():
            return set()
        try:
            raw = json.loads(self._disabled_file.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return {str(item) for item in raw}
        except (OSError, json.JSONDecodeError):
            pass
        return set()

    def _write_disabled_ids(self, disabled: set[str]) -> None:
        self.user_skills_dir.mkdir(parents=True, exist_ok=True)
        self._disabled_file.write_text(
            json.dumps(sorted(disabled), indent=2), encoding="utf-8"
        )

    def _scan_dir_skills(
        self, skills_dir: Path, source: SkillSource
    ) -> list[SkillSpec]:
        loaded: list[SkillSpec] = []
        if not skills_dir.is_dir():
            return loaded
        for child in sorted(skills_dir.iterdir()):
            if not child.is_dir():
                continue
            skill_md = child / "SKILL.md"
            if not skill_md.is_file():
                continue
            try:
                raw = skill_md.read_text(encoding="utf-8", errors="replace")
                spec = parse_skill_markdown(
                    raw, skill_id=child.name, source=source, file_path=skill_md
                )
                loaded.append(spec)
            except Exception as exc:
                logger.debug("Skipping malformed custom skill in %s: %s", skill_md, exc)
                continue
        return loaded

    def list_skills(
        self,
        *,
        project_root: Path | None = None,
        include_disabled: bool = True,
    ) -> list[SkillSpec]:
        """Return merged skills sorted by priority descending (workspace > user > builtin)."""
        disabled_ids = self._read_disabled_ids()
        merged: dict[str, SkillSpec] = {
            s.skill_id: s.model_copy(update={"enabled": s.skill_id not in disabled_ids})
            for s in BUILTIN_SKILLS
        }
        for spec in self._scan_dir_skills(self.user_skills_dir, "user"):
            if spec.skill_id in disabled_ids:
                spec.enabled = False
            merged[spec.skill_id] = spec
        if project_root is not None:
            ws_dir = project_root.resolve() / ".orriven" / "skills"
            for spec in self._scan_dir_skills(ws_dir, "workspace"):
                if spec.skill_id in disabled_ids:
                    spec.enabled = False
                merged[spec.skill_id] = spec

        items = list(merged.values())
        if not include_disabled:
            items = [s for s in items if s.enabled]
        items.sort(key=lambda s: (s.priority, s.name), reverse=True)
        return items

    def get_skill(
        self, skill_id: str, *, project_root: Path | None = None
    ) -> SkillSpec | None:
        """Look up a skill by exact ID across built-in, user, and workspace scopes."""
        target = skill_id.strip().lower()
        for spec in self.list_skills(project_root=project_root, include_disabled=True):
            if spec.skill_id == target:
                return spec
        return None

    def set_enabled(
        self,
        skill_id: str,
        enabled: bool,
        *,
        project_root: Path | None = None,
    ) -> bool:
        """Persist enable/disable state for any skill ID; return False if unknown."""
        clean_id = skill_id.strip().lower()
        known = self.get_skill(clean_id, project_root=project_root)
        if known is None:
            return False
        disabled = self._read_disabled_ids()
        if enabled:
            disabled.discard(clean_id)
        else:
            disabled.add(clean_id)
        self._write_disabled_ids(disabled)
        return True

    def save_custom_skill(
        self,
        spec: SkillSpec,
        *,
        scope: SkillSource = "user",
        project_root: Path | None = None,
    ) -> SkillSpec:
        """Create or update a SKILL.md bundle in user (~/.orriven) or workspace scope."""
        clean_id = validate_skill_id(spec.skill_id)
        if scope == "workspace":
            if project_root is None:
                raise ValueError("Workspace path is required to save a workspace skill.")
            base_dir = project_root.resolve() / ".orriven" / "skills"
        else:
            scope = "user"
            base_dir = self.user_skills_dir

        skill_folder = base_dir / clean_id
        skill_folder.mkdir(parents=True, exist_ok=True)
        skill_file = skill_folder / "SKILL.md"
        saved = spec.model_copy(
            update={
                "skill_id": clean_id,
                "source": scope,
                "file_path": str(skill_file),
            }
        )
        skill_file.write_text(render_skill_markdown(saved), encoding="utf-8")
        # Sync disabled list cleanly if explicitly enabled/disabled
        disabled = self._read_disabled_ids()
        if saved.enabled:
            disabled.discard(clean_id)
        else:
            disabled.add(clean_id)
        self._write_disabled_ids(disabled)
        return saved

    def delete_custom_skill(
        self,
        skill_id: str,
        *,
        project_root: Path | None = None,
    ) -> bool:
        """Delete a user or workspace custom SKILL.md folder cleanly."""
        import shutil

        clean_id = skill_id.strip().lower()
        existing = self.get_skill(clean_id, project_root=project_root)
        if existing is None:
            return False
        if existing.source == "builtin":
            raise ValueError(
                "Built-in skills cannot be deleted; disable the skill instead."
            )
        targets: list[Path] = [self.user_skills_dir / clean_id]
        if project_root is not None:
            targets.append(project_root.resolve() / ".orriven" / "skills" / clean_id)
        removed = False
        for tdir in targets:
            if tdir.is_dir():
                shutil.rmtree(tdir, ignore_errors=True)
                removed = True
        disabled = self._read_disabled_ids()
        if clean_id in disabled:
            disabled.discard(clean_id)
            self._write_disabled_ids(disabled)
        return removed

    def resolve_for_task(
        self,
        *,
        goal: str,
        domain: DomainKind | str = "general",
        category: str = "",
        project_root: Path | None = None,
        tags: list[str] | None = None,
        limit: int = 3,
    ) -> list[SkillMatch]:
        """Rank enabled skills matching domain, category, goal keywords, and repo stack."""
        stack = detect_workspace_stack(project_root)
        text = f"{goal} {category} {' '.join(tags or [])}".lower()
        cat_clean = category.strip().lower()
        dom_clean = str(domain).strip().lower()

        matches: list[SkillMatch] = []
        for spec in self.list_skills(project_root=project_root, include_disabled=False):
            score = 0.0
            reasons: list[str] = []

            if dom_clean in spec.domains:
                score += 4.0
                reasons.append(f"domain:{dom_clean}")
            elif "general" in spec.domains and dom_clean == "general":
                score += 1.5
                reasons.append("domain:general")

            if cat_clean:
                if cat_clean in spec.categories:
                    score += 3.5
                    reasons.append(f"category:{cat_clean}")
                elif any(
                    cat_clean.split("_")[0] == c.split("_")[0]
                    for c in spec.categories
                ):
                    score += 1.5

            keyword_hits = [t for t in spec.tags if t in text]
            if keyword_hits:
                score += min(3.0, len(keyword_hits) * 0.9)
                reasons.append(f"keywords:{','.join(keyword_hits[:3])}")

            stack_hits = [t for t in spec.tags if t in stack.detected_tags]
            if stack_hits:
                score += min(2.0, len(stack_hits) * 0.7)
                reasons.append(f"stack:{','.join(stack_hits[:3])}")

            if spec.source == "workspace":
                score += 1.2
                reasons.append("workspace-override")
            elif spec.source == "user":
                score += 0.5

            if score <= 0.0:
                continue
            score += spec.priority / 200.0
            matches.append(
                SkillMatch(skill=spec, score=round(score, 3), matched_reasons=reasons)
            )

        matches.sort(key=lambda m: m.score, reverse=True)
        return matches[: max(1, limit)]

    def format_planner_context(
        self,
        *,
        goal: str,
        domain: DomainKind | str,
        project_root: Path | None = None,
    ) -> str:
        """Render concise domain-specific DAG decomposition rules & stack checks for Planner."""
        matches = self.resolve_for_task(
            goal=goal, domain=domain, project_root=project_root, limit=2
        )
        stack = detect_workspace_stack(project_root)
        if not matches and not stack.detected_stacks:
            return ""
        lines: list[str] = ["\nActive Domain Skills & Quality Standards:"]
        if stack.detected_stacks:
            lines.append(
                f"- Detected Workspace Stack: {', '.join(stack.detected_stacks)}"
                + (
                    f" (recommended checks: {', '.join(stack.verification_hints)})"
                    if stack.verification_hints
                    else ""
                )
            )
        for m in matches:
            sk = m.skill
            lines.append(f"- Skill [{sk.name}] ({sk.skill_id}): {sk.description}")
            for pg in sk.planner_guidance[:2]:
                lines.append(f"  * Plan rule: {pg}")
            if sk.verification_checklist:
                lines.append(f"  * Gate: {sk.verification_checklist[0]}")
        return "\n".join(lines) + "\n"

    def format_agent_context(
        self,
        *,
        goal: str,
        domain: DomainKind | str,
        category: str,
        project_root: Path | None = None,
        tags: list[str] | None = None,
    ) -> str:
        """Render craft standards, anti-slop guardrails, and on-demand load_skill index."""
        matches = self.resolve_for_task(
            goal=goal,
            domain=domain,
            category=category,
            project_root=project_root,
            tags=tags,
            limit=3,
        )
        if not matches:
            return ""
        stack = detect_workspace_stack(project_root)
        parts: list[str] = []
        if stack.detected_stacks:
            parts.append(
                f"Detected stack: {', '.join(stack.detected_stacks)}"
                + (
                    f" | Verification commands: {', '.join(stack.verification_hints)}"
                    if stack.verification_hints
                    else ""
                )
            )
        primary = matches[0].skill
        parts.append(
            f"Primary Active Skill: **{primary.name}** (`{primary.skill_id}`, "
            f"source={primary.source})"
        )
        if primary.craft_principles:
            parts.append("Craft Standards:")
            parts.extend(f"  - {c}" for c in primary.craft_principles[:4])
        if primary.anti_slop_rules:
            parts.append("Anti-Slop Prohibitions:")
            parts.extend(f"  - {a}" for a in primary.anti_slop_rules[:4])
        if primary.verification_checklist:
            parts.append("Mandatory Pre-Submission Checks:")
            parts.extend(f"  - {v}" for v in primary.verification_checklist[:3])
        if primary.body:
            parts.append(f"Core Playbook ({primary.skill_id}):\n{primary.body[:700]}")

        all_enabled = self.list_skills(project_root=project_root, include_disabled=False)
        others = [
            f"`{s.skill_id}` ({s.description[:72]})"
            for s in all_enabled
            if s.skill_id != primary.skill_id
        ][:6]
        if others:
            parts.append(
                "Additional Skills available on demand via `load_skill(skill_id)`: "
                + "; ".join(others)
            )
        return "\n".join(parts)

    def format_scorer_rubric(
        self,
        *,
        goal: str,
        domain: DomainKind | str,
        category: str,
        project_root: Path | None = None,
    ) -> str:
        """Render compact anti-slop and verification rubric for the Scorer judge."""
        matches = self.resolve_for_task(
            goal=goal, domain=domain, category=category, project_root=project_root, limit=2
        )
        if not matches:
            return ""
        lines: list[str] = ["Domain Skill Evaluation Rubric:"]
        for m in matches:
            sk = m.skill
            for rule in sk.anti_slop_rules[:2]:
                lines.append(f"- Anti-slop: {rule}")
            for chk in sk.verification_checklist[:2]:
                lines.append(f"- Verify: {chk}")
        return "\n".join(lines) + "\n"
