"""Unit & runtime tests verifying game dev stays detached from internal 3D Simulation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from orriven.agents.cognition import AgentRuntime
from orriven.agents.comms import Blackboard, CommsBus
from orriven.agents.models import AgentBlueprint, AgentInstance
from orriven.core.config import LLMSettings, OrrivenSettings
from orriven.core.events import EventBus
from orriven.core.models import DomainKind, NeuroControlSignal, TaskNode, TaskRun
from orriven.core.planner import is_game_software_goal, normalize_domain_for_goal
from orriven.core.scorer import MultiSignalScorer
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.skills.registry import SkillRegistry, detect_workspace_stack
from orriven.tools.executor import AGENT_TOOLS_SCHEMA


def test_game_software_classification_and_chat_isolation() -> None:
    unity_goal = (
        "Build a 3D action RPG game in Unity using C# scripts with player combat, "
        "enemy AI, and inventory saving."
    )
    assert is_game_software_goal(unity_goal)
    assert normalize_domain_for_goal("simulation", unity_goal) == "games"

    godot_goal = "Create a 2D metroidvania game in Godot 4 with GDScript state machines"
    assert is_game_software_goal(godot_goal)
    assert normalize_domain_for_goal("general", godot_goal) == "games"

    bevy_goal = "Develop a roguelike dungeon crawler game in Rust Bevy with tilemap physics"
    assert is_game_software_goal(bevy_goal)
    assert normalize_domain_for_goal("coding", bevy_goal) == "games"

    # Normal chat never hijacks ecological/scientific simulation phrasing into 'simulation'
    eco_goal = "Discuss predator prey ecosystem dynamics on an island"
    assert not is_game_software_goal(eco_goal)
    raw_domain: DomainKind = "simulation"
    assert normalize_domain_for_goal(raw_domain, eco_goal) == "coding"
    assert normalize_domain_for_goal("general", eco_goal) == "general"


async def test_chat_tools_and_runtime_exclude_simulation_tools(tmp_path: Path) -> None:
    sim_tool_names = {
        "sim_create_environment",
        "sim_update_environment",
        "sim_move_actor",
        "sim_step",
        "sim_report",
    }
    chat_tool_names = {str(t["function"]["name"]) for t in AGENT_TOOLS_SCHEMA}
    assert sim_tool_names.isdisjoint(chat_tool_names)

    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    db = Database(settings.resolved_db_path)
    await db.initialize()
    try:
        bus = EventBus()
        skills = SkillRegistry(home_dir=settings.home_dir)
        ws_dir = tmp_path / "unity_game"
        ws_dir.mkdir(parents=True, exist_ok=True)
        run = TaskRun(
            goal="Build a Unity C# third-person combat controller",
            domain="games",
            project_root=str(ws_dir),
            status="running",
        )
        await db.create_task_run(run)
        bp = AgentBlueprint(
            name="unity-coder",
            chosen_name="Vex",
            identity_statement="Unity C# engineer",
            category="gameplay_systems",
            domains=["games", "coding"],
            allowed_tools=["write_file", "read_file", "run_command", "submit_work"],
            system_prompt="Build real game source files on disk.",
        )
        await db.upsert_blueprint(bp)
        comms = CommsBus(db=db, event_bus=bus)
        inst = AgentInstance(
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Vex",
            category="gameplay_systems",
            workspace_path=str(ws_dir),
            status="running",
        )
        await db.upsert_instance(inst)
        node = TaskNode(
            task_run_id=run.task_run_id,
            title="Implement combat",
            category="gameplay_systems",
            description="Write Unity PlayerController.cs",
            expected_artifacts=["PlayerController.cs"],
            acceptance_criteria=["PlayerController.cs exists"],
        )

        seen_tool_names: list[list[str]] = []

        async def agent_transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            del temperature, max_tokens
            last_msg = str(messages[-1].get("content", ""))
            if "Assess your fit before editing files" in last_msg:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content=json.dumps(
                        {
                            "role_fit_score": 0.92,
                            "epistemic_confidence": 0.88,
                            "working_beliefs": ["Unity C# workspace ready"],
                            "identified_gaps": [],
                            "recommend_reassignment": False,
                        }
                    ),
                    usage=TokenUsage(total_tokens=20, cost_usd=0.0002),
                )
            if tools is None:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content=json.dumps(
                        {
                            "steps": ["Create PlayerController.cs"],
                            "epistemic_confidence": 0.9,
                        }
                    ),
                    usage=TokenUsage(total_tokens=20, cost_usd=0.0002),
                )

            seen_tool_names.append([str(t["function"]["name"]) for t in tools])
            tool_count = sum(1 for m in messages if m.get("role") == "tool")
            if tool_count == 0:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content="",
                    raw_tool_calls=[
                        {
                            "id": "call_write",
                            "name": "write_file",
                            "arguments": {
                                "path": "PlayerController.cs",
                                "content": "public class PlayerController {}\n",
                            },
                        }
                    ],
                    usage=TokenUsage(total_tokens=30, cost_usd=0.0003),
                )
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "call_submit",
                        "name": "submit_work",
                        "arguments": {
                            "summary": "Implemented PlayerController.cs",
                            "verification_claims": ["Created PlayerController.cs"],
                        },
                    }
                ],
                usage=TokenUsage(total_tokens=20, cost_usd=0.0002),
            )

        runtime = AgentRuntime(
            db=db,
            llm=LLMRouter(LLMSettings(), transport=agent_transport),
            event_bus=bus,
            comms=comms,
            blackboard=Blackboard(task_run_id=run.task_run_id),
            project_root=ws_dir,
            skill_registry=skills,
        )
        result = await runtime.execute_node(
            task_run_id=run.task_run_id,
            node=node,
            blueprint=bp,
            instance=inst,
            workspace_dir=ws_dir,
            neuro_signal=NeuroControlSignal(),
            domain="games",
        )
        assert result.completed
        assert seen_tool_names
        assert sim_tool_names.isdisjoint(set(seen_tool_names[0]))
        assert (ws_dir / "PlayerController.cs").is_file()
    finally:
        await db.close()


def test_game_engine_stack_detection_and_specialized_skills(tmp_path: Path) -> None:
    registry = SkillRegistry(home_dir=tmp_path)

    unity_ws = tmp_path / "unity_proj"
    (unity_ws / "Assets" / "Scripts").mkdir(parents=True, exist_ok=True)
    (unity_ws / "Packages").mkdir(parents=True, exist_ok=True)
    (unity_ws / "Packages" / "manifest.json").write_text(
        json.dumps({"dependencies": {"com.unity.inputsystem": "1.7.0"}}),
        encoding="utf-8",
    )
    (unity_ws / "Assets" / "Scripts" / "Player.cs").write_text(
        "using UnityEngine;\npublic class Player : MonoBehaviour {}\n",
        encoding="utf-8",
    )
    assert "unity" in detect_workspace_stack(unity_ws).detected_stacks
    unity_matches = registry.resolve_for_task(
        goal="Build third-person Unity C# melee combat controller",
        domain="games",
        category="gameplay_systems",
        project_root=unity_ws,
        limit=3,
    )
    assert unity_matches[0].skill.skill_id == "unity-csharp-craft"

    godot_ws = tmp_path / "godot_proj"
    (godot_ws / "scripts").mkdir(parents=True, exist_ok=True)
    (godot_ws / "project.godot").write_text('[application]\nconfig/name="Demo"\n', encoding="utf-8")
    (godot_ws / "scripts" / "player.gd").write_text(
        "extends CharacterBody3D\n", encoding="utf-8"
    )
    assert "godot" in detect_workspace_stack(godot_ws).detected_stacks
    godot_matches = registry.resolve_for_task(
        goal="Implement Godot 4 CharacterBody3D movement in GDScript",
        domain="games",
        category="gameplay_systems",
        project_root=godot_ws,
        limit=3,
    )
    assert godot_matches[0].skill.skill_id == "godot-engine-craft"

    unreal_ws = tmp_path / "unreal_proj"
    (unreal_ws / "Source" / "MyGame").mkdir(parents=True, exist_ok=True)
    (unreal_ws / "MyGame.uproject").write_text('{"FileVersion": 3}\n', encoding="utf-8")
    (unreal_ws / "Source" / "MyGame" / "MyGame.Build.cs").write_text(
        "using UnrealBuildTool;\n", encoding="utf-8"
    )
    assert "unreal" in detect_workspace_stack(unreal_ws).detected_stacks
    unreal_matches = registry.resolve_for_task(
        goal="Build Unreal Engine 5 C++ Enhanced Input combat ability component",
        domain="games",
        category="gameplay_systems",
        project_root=unreal_ws,
        limit=3,
    )
    assert unreal_matches[0].skill.skill_id == "unreal-cpp-craft"

    bevy_ws = tmp_path / "bevy_proj"
    bevy_ws.mkdir(parents=True, exist_ok=True)
    (bevy_ws / "Cargo.toml").write_text(
        '[package]\nname = "space_sim"\n\n[dependencies]\nbevy = "0.15"\n',
        encoding="utf-8",
    )
    assert "bevy" in detect_workspace_stack(bevy_ws).detected_stacks
    bevy_matches = registry.resolve_for_task(
        goal="Implement ECS bullet-hell physics in Rust Bevy",
        domain="games",
        category="gameplay_systems",
        project_root=bevy_ws,
        limit=3,
    )
    assert bevy_matches[0].skill.skill_id == "indie-and-systems-game-craft"

    raylib_ws = tmp_path / "raylib_proj"
    raylib_ws.mkdir(parents=True, exist_ok=True)
    (raylib_ws / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.20)\nfind_package(raylib REQUIRED)\n",
        encoding="utf-8",
    )
    assert "cpp-game" in detect_workspace_stack(raylib_ws).detected_stacks
    raylib_matches = registry.resolve_for_task(
        goal="Build C++ Raylib fixed-timestep platformer physics",
        domain="games",
        category="gameplay_systems",
        project_root=raylib_ws,
        limit=3,
    )
    assert raylib_matches[0].skill.skill_id == "indie-and-systems-game-craft"


def test_anti_slop_catches_csharp_and_rust_stubs(tmp_path: Path) -> None:
    cs_file = tmp_path / "PlayerCombat.cs"
    cs_file.write_text(
        "using System;\n"
        "public class PlayerCombat {\n"
        "    public void Attack() { throw new NotImplementedException(); }\n"
        "}\n",
        encoding="utf-8",
    )
    rs_file = tmp_path / "movement.rs"
    rs_file.write_text("pub fn step_player() {\n    todo!()\n}\n", encoding="utf-8")

    scorer = MultiSignalScorer(LLMRouter(LLMSettings()))
    cs_score, _, cs_tags = scorer._check_anti_slop(
        workspace_dir=tmp_path,
        domain="games",
        files_touched=["PlayerCombat.cs"],
    )
    assert cs_score is not None
    assert cs_score < 1.0
    assert "placeholder_stub" in cs_tags

    rs_score, _, rs_tags = scorer._check_anti_slop(
        workspace_dir=tmp_path,
        domain="games",
        files_touched=["movement.rs"],
    )
    assert rs_score is not None
    assert rs_score < 1.0
    assert "placeholder_stub" in rs_tags
