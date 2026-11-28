"""Task domain classification and dependency-aware DAG micro-task planning."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

from orriven.core.models import DomainKind, TaskNode, new_id
from orriven.llm.router import LLMMessage, LLMRouter
from orriven.memory.engine import RecalledContext
from orriven.skills.registry import SkillRegistry
from orriven.tools.executor import parse_json_payload

if TYPE_CHECKING:
    from orriven.agents.models import AgentBlueprint

VALID_DOMAINS: set[str] = {
    "coding",
    "websites",
    "apps",
    "games",
    "research",
    "novel_writing",
    "hybrid",
    "general",
}

_GAME_SOFTWARE_KEYWORDS = (
    "unity",
    "unity3d",
    "unreal",
    "ue4",
    "ue5",
    "godot",
    "gdscript",
    "pygame",
    "pyarcade",
    "ursina",
    "panda3d",
    "bevy",
    "macroquad",
    "fyrox",
    "phaser",
    "pixijs",
    "pixi.js",
    "kaplay",
    "kaboom",
    "raylib",
    "sdl2",
    "sfml",
    "monogame",
    "libgdx",
    "love2d",
    "gamemaker",
    "defold",
    "cocos",
    "rpg maker",
    ".uproject",
    ".csproj",
    ".tscn",
    ".prefab",
    ".unity",
    "video game",
    "arcade game",
    "playable game",
    "browser game",
    "indie game",
    "2d game",
    "3d game",
    "pc game",
    "mobile game",
    "web game",
    "fps game",
    "rpg game",
    "puzzle game",
    "racing game",
    "fighting game",
    "platformer",
    "roguelike",
    "metroidvania",
    "tower defense",
    "bullet hell",
    "game engine",
    "game dev",
    "game development",
    "make a game",
    "build a game",
    "create a game",
    "tilemap",
    "shader",
    "hlsl",
    "glsl",
    "wgsl",
)


def is_game_software_goal(goal: str) -> bool:
    """Return True when goal requests building software games in code or external engines."""
    lower = (goal or "").lower()
    if not lower:
        return False
    if any(marker in lower for marker in _GAME_SOFTWARE_KEYWORDS):
        return True
    game_langs = (
        "c#",
        "csharp",
        "c++",
        "cpp",
        "rust",
        "python",
        "typescript",
        "javascript",
        "lua",
    )
    return "game" in lower and any(lang in lower for lang in game_langs)


def normalize_domain_for_goal(domain: DomainKind, goal: str) -> DomainKind:
    """Keep software game engineering in 'games' and never hijack normal chat into simulation."""
    if is_game_software_goal(goal):
        return "games"
    if domain == "simulation":
        return "coding"
    return domain


class TaskDecomposer:
    """Breaks a user goal into an executable DAG of TaskNodes."""

    def __init__(
        self,
        llm: LLMRouter,
        *,
        skill_registry: SkillRegistry | None = None,
    ) -> None:
        self.llm = llm
        self.skills = skill_registry or SkillRegistry()

    async def decompose(
        self,
        *,
        task_run_id: str,
        goal: str,
        requested_domain: DomainKind = "general",
        recalled: RecalledContext | None = None,
        existing_files: list[str] | None = None,
        blueprints: list[AgentBlueprint] | None = None,
        project_root: Path | None = None,
    ) -> tuple[DomainKind, list[TaskNode]]:
        """Classify domain if needed and return a validated topological TaskNode list."""
        recipe_hints = ""
        anti_hints = ""
        if recalled:
            if recalled.recipes:
                recipe_hints = "\nRelevant saved workflows:\n" + "\n".join(
                    f"- {r.title} ({r.category}): {' -> '.join(r.steps[:3])}"
                    for r in recalled.recipes
                )
            if recalled.antipatterns:
                anti_hints = "\nKnown pitfalls to avoid:\n" + "\n".join(
                    f"- {a.avoidance_rule}" for a in recalled.antipatterns
                )

        roster_hint = ""
        if blueprints:
            active_bps = [bp for bp in blueprints if bp.lifecycle_state != "destructed"][:12]
            if active_bps:
                roster_hint = "\nAvailable specialist roster:\n" + "\n".join(
                    f"- {bp.chosen_name} ({bp.category}, state={bp.lifecycle_state}, "
                    f"rating={bp.bayesian_rating:.2f}, tags={','.join(bp.tags[:4])})"
                    for bp in active_bps
                )

        files_hint = ", ".join((existing_files or [])[:30]) or "(empty workspace)"

        skill_block = self.skills.format_planner_context(
            goal=goal, domain=requested_domain, project_root=project_root
        )

        is_game_goal = requested_domain == "games" or is_game_software_goal(goal)

        game_block = ""
        if is_game_goal:
            game_block = (
                "\nExternal Game Engineering Rules (`games` domain):\n"
                "- Build REAL playable/compilable game software in the requested programming "
                "language or engine (Unity C# scripts/.asmdef/prefabs, Godot GDScript/.tscn, "
                "Unreal C++/.uproject, Rust/Bevy, Python/Pygame, C++/Raylib/SDL2, TypeScript/"
                "Phaser/Three.js/Canvas) on disk via `write_file`, `edit_file`, `run_command`, "
                "`pc_inspect`, and engine MCP tools (`mcp_*`) when connected.\n"
                "- Decompose into clean software engineering modules: e.g., (n1) pure "
                "gameplay/physics/state-machine core + data configs, (n2) engine scene/scripts/"
                "input/audio/UI integration, (n3) automated headless/compiler verification tests.\n"
            )

        prompt = (
            f"Goal: {goal}\n"
            f"Requested domain: {requested_domain}\n"
            f"Existing project files: {files_hint}\n"
            f"{recipe_hints}{anti_hints}{roster_hint}{skill_block}{game_block}\n\n"
            "Decompose this goal into 1 to 8 crisp, parallelizable micro-tasks (DAG nodes) so "
            "multiple specialist agents and groups can collaborate concurrently.\n"
            "Concurrency & grouping rules:\n"
            "- MAXIMIZE PARALLEL EXECUTION: set `depends_on: []` on independent subtopics, "
            "modules, research tracks, or deliverables so agents wake and run simultaneously!\n"
            "- Fast online research vs browser control: instruct research/analysis agents to use "
            "`web_search` and `web_fetch` FIRST (fast parallel HTTP without opening Chrome/Edge). "
            "Reserve `browser_tabs` (`open_window` with user-input locking, multi-tab workspace, "
            "`tile_windows`) + `browser_interact` strictly for interactive web apps, login-gated "
            "workflows, dynamic JS rendering, or live UI verification across separate windows.\n"
            "- Only use `depends_on` when a node genuinely requires another node's produced file "
            "or integration.\n"
            "- Assign disjoint file ownership when nodes run in parallel.\n"
            "- Use distinct specialized categories ONLY when work genuinely spans multiple "
            "disciplines (e.g., research_analysis, engineering_build, gameplay_systems, "
            "creative_writing, verification_qa).\n"
            "Domain classification rules:\n"
            "- Use `'games'` strictly for creating/modifying external video game software in "
            "programming languages & game engines (Unity C#, Godot, Unreal C++, Pygame, Bevy, "
            "Raylib, Phaser, Three.js, LÖVE2D, etc.).\n"
            "- Preserve exact dimensions, engine targets, rules, and constraints from the goal.\n"
            "Reply in JSON with keys:\n"
            "- domain: coding, websites, apps, games, research, novel_writing, "
            "hybrid, general\n"
            "- nodes: list of objects, each having:\n"
            "  - key: short string id like 'n1', 'n2'\n"
            "  - title: concise task title\n"
            "  - category: e.g. research_analysis, engineering_build, gameplay_systems, "
            "creative_writing, verification_qa\n"
            "  - description: clear actionable instructions\n"
            "  - depends_on: list of upstream node keys (empty `[]` whenever parallelizable!)\n"
            "  - expected_artifacts: list of relative file paths to create/update\n"
            "  - acceptance_criteria: list of verifiable criteria\n"
        )

        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content=(
                        "You are Orriven's planner. Produce a minimal, realistic task graph in "
                        "valid JSON. Keep micro-tasks concrete and avoid unnecessary overhead."
                    ),
                ),
                LLMMessage(role="user", content=prompt),
            ],
            tier="architect",
            temperature=0.2,
        )
        parsed = parse_json_payload(resp.content) or {}

        raw_domain = str(parsed.get("domain") or requested_domain)
        resolved_domain: DomainKind = (
            cast(DomainKind, raw_domain)
            if requested_domain == "general" and raw_domain in VALID_DOMAINS
            else requested_domain
        )
        resolved_domain = normalize_domain_for_goal(resolved_domain, goal)

        raw_nodes = parsed.get("nodes")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            fallback = TaskNode(
                task_run_id=task_run_id,
                title=goal[:80],
                category="engineering_build" if resolved_domain == "coding" else "general",
                description=goal,
                acceptance_criteria=["Deliver clean, verified project output matching the goal."],
            )
            return resolved_domain, [fallback]

        key_to_id: dict[str, str] = {}
        for idx, raw in enumerate(raw_nodes[:10]):
            if isinstance(raw, dict):
                key = str(raw.get("key") or f"n{idx + 1}")
                key_to_id[key] = new_id("node")

        nodes: list[TaskNode] = []
        seen_ids: set[str] = set()
        for idx, raw in enumerate(raw_nodes[:10]):
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or f"n{idx + 1}")
            node_id = key_to_id[key]
            raw_deps = [str(d) for d in (raw.get("depends_on") or [])]
            # Keep only valid backward dependencies to guarantee DAG acyclicity
            deps = [
                key_to_id[d]
                for d in raw_deps
                if d in key_to_id and key_to_id[d] in seen_ids and key_to_id[d] != node_id
            ]
            seen_ids.add(node_id)
            nodes.append(
                TaskNode(
                    node_id=node_id,
                    task_run_id=task_run_id,
                    title=str(raw.get("title") or f"Step {idx + 1}")[:120],
                    category=str(raw.get("category") or "engineering_build"),
                    description=str(raw.get("description") or goal),
                    depends_on=deps,
                    expected_artifacts=[str(p) for p in (raw.get("expected_artifacts") or [])],
                    acceptance_criteria=[str(c) for c in (raw.get("acceptance_criteria") or [])],
                )
            )

        return resolved_domain, nodes

    async def split_node(
        self,
        *,
        task_run_id: str,
        node: TaskNode,
        reason: str,
    ) -> list[TaskNode]:
        """Split a broad or stalled TaskNode into 2-3 smaller sequential/parallel sub-nodes."""
        prompt = (
            f"Split this oversized or blocked task into 2 to 3 smaller concrete sub-tasks.\n"
            f"Original title: {node.title}\n"
            f"Description: {node.description}\n"
            f"Reason for split: {reason}\n"
            "Return JSON with key 'nodes': list of 2-3 objects having "
            "'key', 'title', 'category', 'description', 'depends_on', "
            "'expected_artifacts', 'acceptance_criteria'."
        )
        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content="You are Orriven's planner splitting a task. Reply in JSON only.",
                ),
                LLMMessage(role="user", content=prompt),
            ],
            tier="architect",
            temperature=0.2,
        )
        parsed = parse_json_payload(resp.content) or {}
        raw_nodes = parsed.get("nodes")
        if not isinstance(raw_nodes, list) or len(raw_nodes) < 2:
            return []

        key_to_id: dict[str, str] = {}
        for idx, raw in enumerate(raw_nodes[:3]):
            if isinstance(raw, dict):
                key = str(raw.get("key") or f"s{idx + 1}")
                key_to_id[key] = new_id("node")

        children: list[TaskNode] = []
        seen: set[str] = set()
        for idx, raw in enumerate(raw_nodes[:3]):
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or f"s{idx + 1}")
            nid = key_to_id[key]
            internal_deps = [
                key_to_id[str(d)]
                for d in (raw.get("depends_on") or [])
                if str(d) in key_to_id and key_to_id[str(d)] in seen
            ]
            seen.add(nid)
            children.append(
                TaskNode(
                    node_id=nid,
                    task_run_id=task_run_id,
                    title=str(raw.get("title") or f"{node.title} ({idx + 1})")[:120],
                    category=str(raw.get("category") or node.category),
                    description=str(raw.get("description") or node.description),
                    depends_on=[*node.depends_on, *internal_deps],
                    expected_artifacts=[str(p) for p in (raw.get("expected_artifacts") or [])],
                    acceptance_criteria=[str(c) for c in (raw.get("acceptance_criteria") or [])],
                )
            )
        return children

    async def replan_pending(
        self,
        *,
        task_run_id: str,
        goal: str,
        steering_notes: list[str],
        completed_nodes: list[TaskNode],
        pending_nodes: list[TaskNode],
        existing_files: list[str] | None = None,
        executive_notes: list[str] | None = None,
        blueprints: list[AgentBlueprint] | None = None,
    ) -> list[TaskNode] | None:
        """Optionally adjust pending TaskNodes after live steering or blockers."""
        if not pending_nodes or (not steering_notes and not executive_notes):
            return None

        completed_summary = "\n".join(f"- {n.title} ({n.category})" for n in completed_nodes)
        pending_summary = "\n".join(
            f"- key={n.node_id} title={n.title} ({n.category}): {n.description[:120]}"
            for n in pending_nodes
        )
        steering_block = (
            "\n".join(f"- {s}" for s in steering_notes) if steering_notes else "(none)"
        )
        exec_block = (
            "\n\nExecutive notes / escalations:\n"
            + "\n".join(f"- {n}" for n in executive_notes[-6:])
            if executive_notes
            else ""
        )
        files_block = (
            f"\nWorkspace files: {', '.join(existing_files[:25])}"
            if existing_files
            else ""
        )
        roster_block = ""
        if blueprints:
            active_bps = [bp for bp in blueprints if bp.lifecycle_state != "destructed"][:10]
            if active_bps:
                roster_block = "\nAvailable specialists:\n" + "\n".join(
                    f"- {bp.chosen_name} ({bp.category}, rating={bp.bayesian_rating:.2f})"
                    for bp in active_bps
                )

        prompt = (
            f"Original goal: {goal}\n"
            f"Live user steering instructions:\n{steering_block}"
            f"{exec_block}{files_block}{roster_block}"
            f"\n\nCompleted tasks:\n{completed_summary or '(none)'}\n"
            f"\nRemaining pending tasks:\n{pending_summary}\n\n"
            "Decide if the remaining pending tasks should change. Return JSON:\n"
            "{'keep_unchanged': bool, 'nodes': [...] (only if changed, up to 4 tasks with "
            "'key', 'title', 'category', 'description', 'depends_on', "
            "'expected_artifacts', 'acceptance_criteria')}"
        )
        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content=(
                        "You are Orriven's planner revising remaining tasks after live guidance. "
                        "Reply in valid JSON only."
                    ),
                ),
                LLMMessage(role="user", content=prompt),
            ],
            tier="architect",
            temperature=0.2,
        )
        parsed = parse_json_payload(resp.content) or {}
        if parsed.get("keep_unchanged", True):
            return None
        raw_nodes = parsed.get("nodes")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            return None

        completed_ids = [n.node_id for n in completed_nodes]
        key_to_id: dict[str, str] = {}
        for idx, raw in enumerate(raw_nodes[:4]):
            if isinstance(raw, dict):
                key_to_id[str(raw.get("key") or f"r{idx + 1}")] = new_id("node")

        revised: list[TaskNode] = []
        seen: set[str] = set()
        for idx, raw in enumerate(raw_nodes[:4]):
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or f"r{idx + 1}")
            nid = key_to_id[key]
            internal_deps = [
                key_to_id[str(d)]
                for d in (raw.get("depends_on") or [])
                if str(d) in key_to_id and key_to_id[str(d)] in seen
            ]
            seen.add(nid)
            revised.append(
                TaskNode(
                    node_id=nid,
                    task_run_id=task_run_id,
                    title=str(raw.get("title") or f"Steered step {idx + 1}")[:120],
                    category=str(raw.get("category") or "engineering_build"),
                    description=str(raw.get("description") or steering_notes[-1]),
                    depends_on=[*completed_ids, *internal_deps],
                    expected_artifacts=[str(p) for p in (raw.get("expected_artifacts") or [])],
                    acceptance_criteria=[str(c) for c in (raw.get("acceptance_criteria") or [])],
                )
            )
        return revised or None

    async def decompose_followup_tasks(
        self,
        *,
        task_run_id: str,
        goal: str,
        instruction: str,
        requested_domain: DomainKind = "general",
        existing_files: list[str] | None = None,
    ) -> list[TaskNode]:
        """Plan 1-4 parallelizable follow-up TaskNodes to inject live into an active run."""
        cleaned = instruction.strip()
        if not cleaned:
            return []
        files_hint = ", ".join((existing_files or [])[:25]) or "(empty workspace)"
        prompt = (
            f"Active run main goal: {goal}\n"
            f"New parallel request from user: {cleaned}\n"
            f"Domain hint: {requested_domain}\n"
            f"Workspace files: {files_hint}\n\n"
            "Decompose ONLY the new parallel request into 1 to 4 independent micro-tasks that "
            "can start IMMEDIATELY (`depends_on: []` unless internal ordering is strictly needed) "
            "alongside existing running agents. Avoid editing files already owned unless asked.\n"
            "Return JSON: {'nodes': [{'key', 'title', 'category', 'description', 'depends_on', "
            "'expected_artifacts', 'acceptance_criteria'}]}."
        )
        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content="You are Orriven's planner adding parallel workstreams. JSON only.",
                ),
                LLMMessage(role="user", content=prompt),
            ],
            tier="architect",
            temperature=0.2,
        )
        parsed = parse_json_payload(resp.content) or {}
        raw_nodes = parsed.get("nodes")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            default_cat = (
                "engineering_build" if requested_domain == "coding" else "research_analysis"
            )
            return [
                TaskNode(
                    task_run_id=task_run_id,
                    title=cleaned[:80],
                    category=default_cat,
                    description=cleaned,
                    acceptance_criteria=["Complete parallel request with verified output."],
                )
            ]

        key_to_id: dict[str, str] = {}
        for idx, raw in enumerate(raw_nodes[:4]):
            if isinstance(raw, dict):
                key_to_id[str(raw.get("key") or f"p{idx + 1}")] = new_id("node")

        added: list[TaskNode] = []
        seen: set[str] = set()
        for idx, raw in enumerate(raw_nodes[:4]):
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or f"p{idx + 1}")
            nid = key_to_id[key]
            internal_deps = [
                key_to_id[str(d)]
                for d in (raw.get("depends_on") or [])
                if str(d) in key_to_id and key_to_id[str(d)] in seen
            ]
            seen.add(nid)
            added.append(
                TaskNode(
                    node_id=nid,
                    task_run_id=task_run_id,
                    title=str(raw.get("title") or cleaned[:80])[:120],
                    category=str(raw.get("category") or "research_analysis"),
                    description=str(raw.get("description") or cleaned),
                    depends_on=internal_deps,
                    expected_artifacts=[str(p) for p in (raw.get("expected_artifacts") or [])],
                    acceptance_criteria=[str(c) for c in (raw.get("acceptance_criteria") or [])],
                )
            )
        return added or [
            TaskNode(
                task_run_id=task_run_id,
                title=cleaned[:80],
                category="research_analysis",
                description=cleaned,
                acceptance_criteria=["Complete parallel request cleanly."],
            )
        ]
