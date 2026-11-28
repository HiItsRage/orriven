"""Unit tests for the domain skills catalog, SKILL.md precedence, stack detection, and runtime."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from orriven.agents.cognition import AgentExecutionResult, AgentRuntime
from orriven.agents.comms import Blackboard, CommsBus
from orriven.agents.evolution import DEFAULT_ALLOWED_TOOLS, EvolutionEngine
from orriven.agents.models import AgentBlueprint, AgentInstance
from orriven.core.config import LLMSettings
from orriven.core.events import EventBus
from orriven.core.models import NeuroControlSignal
from orriven.core.planner import TaskDecomposer
from orriven.core.scorer import MultiSignalScorer
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.skills import (
    BUILTIN_SKILLS,
    SkillRegistry,
    SkillSpec,
    detect_workspace_stack,
    parse_skill_markdown,
    render_skill_markdown,
)


def test_builtin_skills_cover_core_disciplines_and_markdown_roundtrip(tmp_path: Path) -> None:
    """Built-in skills span key domains and custom SKILL.md respects workspace > user > builtin."""
    covered_domains = {d for s in BUILTIN_SKILLS for d in s.domains}
    for req in ("coding", "games", "websites", "apps", "research", "novel_writing"):
        assert req in covered_domains

    assert "load_skill" in DEFAULT_ALLOWED_TOOLS

    reg = SkillRegistry(home_dir=tmp_path / "home")
    custom = SkillSpec(
        skill_id="game-development",
        name="Studio Game Override",
        description="Custom workspace shader and ECS pipeline.",
        domains=["games"],
        categories=["game_design"],
        tags=["three", "shader"],
        priority=120,
        craft_principles=["Keep shader uniforms batched by material."],
        anti_slop_rules=["Never allocate geometry inside frame ticks."],
        verification_checklist=["Verify 60fps draw call count."],
        body="### Shader Handbook\nBatch draw calls strictly.",
    )
    rendered = render_skill_markdown(custom)
    parsed = parse_skill_markdown(rendered, skill_id="game-development", source="workspace")
    assert parsed.name == "Studio Game Override"
    assert "Keep shader uniforms batched by material." in parsed.craft_principles

    repo = tmp_path / "repo"
    repo.mkdir()
    reg.save_custom_skill(custom, scope="workspace", project_root=repo)
    resolved = reg.get_skill("game-development", project_root=repo)
    assert resolved is not None
    assert resolved.source == "workspace"
    assert resolved.name == "Studio Game Override"

    # Disabling hides from resolve_for_task cleanly
    assert reg.set_enabled("game-development", False) is True
    assert all(
        m.skill.skill_id != "game-development"
        for m in reg.resolve_for_task(
            goal="Build a 3D platformer game", domain="games", project_root=repo
        )
    )
    assert reg.set_enabled("game-development", True) is True

    with pytest.raises(ValueError, match="Skill ID must match"):
        reg.save_custom_skill(custom.model_copy(update={"skill_id": "../escape"}), scope="user")


def test_workspace_stack_detection_and_ranking(tmp_path: Path) -> None:
    """detect_workspace_stack detects React+Three/Vite and ranks game & UI skills accordingly."""
    repo = tmp_path / "webgame"
    (repo / "src").mkdir(parents=True)
    (repo / "package.json").write_text(
        json.dumps(
            {
                "scripts": {"build": "vite build", "test": "vitest run"},
                "dependencies": {"react": "^19.0.0", "three": "^0.175.0", "tailwindcss": "^4.0.0"},
            }
        ),
        encoding="utf-8",
    )
    (repo / "tsconfig.json").write_text("{}", encoding="utf-8")
    (repo / "src" / "main.tsx").write_text("export {};\n", encoding="utf-8")

    stack = detect_workspace_stack(repo)
    assert "typescript" in stack.detected_stacks
    assert "react" in stack.detected_stacks
    assert "threejs" in stack.detected_stacks
    assert "npm run build" in stack.verification_hints

    reg = SkillRegistry(home_dir=tmp_path / "home")
    matches = reg.resolve_for_task(
        goal="Build an arcade 3D obstacle runner game with sound effects",
        domain="games",
        category="gameplay_systems",
        project_root=repo,
    )
    assert matches
    assert matches[0].skill.skill_id == "game-development"


async def test_skills_flow_through_planner_evolution_cognition_and_scorer(
    tmp_path: Path,
) -> None:
    """Planner, Evolution, Cognition (including load_skill), and Scorer enforce domain skills."""
    home = tmp_path / "home"
    repo = tmp_path / "game_repo"
    repo.mkdir()
    reg = SkillRegistry(home_dir=home)

    captured_prompts: list[str] = []

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_txt = str(messages[0]["content"])
        usr_txt = str(messages[-1]["content"])
        captured_prompts.append(sys_txt + "\n" + usr_txt)
        if "Orriven's planner" in sys_txt:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": "games",
                        "nodes": [
                            {
                                "key": "n1",
                                "title": "Build arena shooter loop",
                                "category": "gameplay_systems",
                                "description": "Implement dt physics and game state machine",
                                "depends_on": [],
                                "expected_artifacts": ["game.py"],
                                "acceptance_criteria": ["Playable loop with clean dt"],
                            }
                        ],
                    }
                ),
                usage=TokenUsage(prompt_tokens=20, completion_tokens=20, total_tokens=40),
            )
        if "Orriven's agent architect" in sys_txt:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "gameplay-builder",
                        "tags": ["game", "dt"],
                        "model_tier": "specialist",
                        "system_prompt": "Implement deterministic gameplay systems.",
                        "operating_rules": ["Use clamped delta time"],
                    }
                ),
                usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            )
        if "objective quality evaluator" in sys_txt:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "judge_score": 0.9,
                        "notes": ["Clean playable game structure"],
                        "failure_tags": [],
                    }
                ),
                usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            )
        return LLMResponse(
            model=model,
            tier="specialist",
            content="{}",
            usage=TokenUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10),
        )

    router = LLMRouter(LLMSettings(), transport=transport)
    db = Database(tmp_path / "skills_test.db")
    await db.initialize()
    try:
        bus = EventBus()
        planner = TaskDecomposer(llm=router, skill_registry=reg)
        domain, nodes = await planner.decompose(
            task_run_id="run_sk",
            goal="Create a playable arcade dodging game",
            requested_domain="games",
            project_root=repo,
        )
        assert domain == "games"
        assert len(nodes) == 1
        assert any("Game Systems & Playable Craft" in p for p in captured_prompts)

        evo = EvolutionEngine(db=db, llm=router, event_bus=bus, skill_registry=reg)
        bp = await evo.select_or_synthesize(
            task_run_id="run_sk",
            node=nodes[0],
            domain="games",
        )
        assert "game-development" in bp.tags
        assert "load_skill" in bp.allowed_tools
        assert any("delta-time" in r for r in bp.operating_rules)

        bb = Blackboard("run_sk")
        comms = CommsBus(db=db, event_bus=bus)
        runtime = AgentRuntime(
            db=db, llm=router, event_bus=bus, comms=comms, blackboard=bb, skill_registry=reg
        )
        from orriven.tools.executor import ToolExecutor

        ex = ToolExecutor(repo)
        loaded_skill = await runtime._dispatch_tool(
            task_run_id="run_sk",
            agent_id="agt_1",
            agent_name=bp.chosen_name,
            executor=ex,
            fn_name="load_skill",
            args={"skill_id": "game-development"},
        )
        assert "Playable Game Architecture Checklist" in loaded_skill
        assert "Anti-Slop Rules" in loaded_skill

        # Scorer anti-slop detection flags TODO & missing asset ref
        (repo / "game.py").write_text(
            "def tick():\n    # TODO implement collision\n    pass\n", encoding="utf-8"
        )
        (repo / "index.html").write_text(
            '<img src="sprites/missing_ship.png" />', encoding="utf-8"
        )
        scorer = MultiSignalScorer(llm=router, skill_registry=reg)
        slop_ev = await scorer.evaluate(
            task_run_id="run_sk",
            domain="games",
            node=nodes[0],
            blueprint=bp,
            instance_id="agt_1",
            workspace_dir=repo,
            execution=AgentExecutionResult(
                completed=True,
                summary="Drafted game.",
                files_touched=["game.py", "index.html"],
            ),
            proposal=None,
        )
        assert "placeholder_stub" in slop_ev.failure_tags
        assert "missing_asset_ref" in slop_ev.failure_tags
    finally:
        await db.close()


def _bp_stub(bp: AgentBlueprint | None = None) -> AgentInstance:
    return AgentInstance(
        task_run_id="run_sk",
        blueprint_id=bp.blueprint_id if bp else "bp_1",
        display_name="Helper",
        category="coding",
        workspace_path=".",
    )


def test_neuro_signal_default_constructs_cleanly() -> None:
    sig = NeuroControlSignal()
    assert sig.precision_rigor >= 0.0
    assert _bp_stub().display_name == "Helper"
