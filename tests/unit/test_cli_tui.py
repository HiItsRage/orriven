"""Tests for bare 'orriven' launch, branded Rich CLI output, and Orriven TUI v2."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import Button, ContentSwitcher, Input, OptionList, Switch
from typer.testing import CliRunner

from orriven.cli.main import app as cli_app
from orriven.cli.tui import OrrivenTUI
from orriven.cli.tui_widgets import ModelPickerModal, NewSessionModal, SetupWizardModal
from orriven.core.config import load_settings
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage


def _clean_env(monkeypatch: pytest.MonkeyPatch, home_dir: Path) -> None:
    for key in ("OPENAI_API_KEY", "GROQ_API_KEY", "NVIDIA_NIM_API_KEY", "ORRIVEN_HOME"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ORRIVEN_HOME", str(home_dir))
    monkeypatch.setenv("ORRIVEN_HOME_DIR", str(home_dir))


def test_bare_orriven_command_initiates_tui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    def _fake_launch_tui(
        *,
        project: Path | None = None,
        session_id: str | None = None,
        setup: bool = False,
    ) -> None:
        calls.append({"project": project, "session_id": session_id, "setup": setup})

    monkeypatch.setattr("orriven.cli.main.launch_tui", _fake_launch_tui)
    runner = CliRunner()

    bare = runner.invoke(cli_app, [])
    assert bare.exit_code == 0
    assert calls == [{"project": None, "session_id": None, "setup": False}]

    sub_tui = runner.invoke(cli_app, ["tui", "--project", str(tmp_path), "--setup"])
    assert sub_tui.exit_code == 0
    assert calls[-1] == {"project": tmp_path, "session_id": None, "setup": True}

    sub_chat = runner.invoke(cli_app, ["chat", "--session", "ses_demo"])
    assert sub_chat.exit_code == 0
    assert calls[-1] == {"project": None, "session_id": "ses_demo", "setup": False}


def _make_tui_router() -> LLMRouter:
    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        last_user = next(
            (str(m.get("content", "")) for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        if "You are Orriven, the executive assistant" in sys_msg:
            if "simulate" in last_user.lower():
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content=json.dumps(
                        {"intent": "delegate", "domain": "research", "reply": ""}
                    ),
                    usage=TokenUsage(total_tokens=20, cost_usd=0.0001),
                )
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "intent": "chat",
                        "domain": "general",
                        "reply": "Direct answer from Orriven TUI.",
                    }
                ),
                usage=TokenUsage(total_tokens=20, cost_usd=0.0001),
            )

        if "Orriven's planner" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": "research",
                        "nodes": [
                            {
                                "key": "sim1",
                                "title": "Run quick biome step",
                                "category": "research",
                                "description": "Create sim_notes.md and step sim.",
                                "depends_on": [],
                                "expected_artifacts": ["sim_notes.md"],
                                "acceptance_criteria": ["sim_notes.md exists"],
                            }
                        ],
                    }
                ),
                usage=TokenUsage(total_tokens=40, cost_usd=0.0002),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "tui-sim-agent",
                        "tags": ["simulation", "research"],
                        "model_tier": "specialist",
                        "system_prompt": "Run simulation steps concisely.",
                        "operating_rules": ["Verify sim output."],
                    }
                ),
                usage=TokenUsage(total_tokens=25, cost_usd=0.0001),
            )

        if "newly created specialist agent" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "chosen_name": "Sable",
                        "identity_statement": "Handles terminal simulation tasks.",
                    }
                ),
                usage=TokenUsage(total_tokens=15, cost_usd=0.0001),
            )

        last_msg = str(messages[-1].get("content", ""))
        if "Assess your fit before editing files" in last_msg:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.92,
                        "epistemic_confidence": 0.9,
                        "working_beliefs": ["Ready"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
                usage=TokenUsage(total_tokens=15, cost_usd=0.0001),
            )

        if "Orriven's objective quality evaluator" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {"judge_score": 0.92, "notes": ["Passed"], "failure_tags": []}
                ),
                usage=TokenUsage(total_tokens=20, cost_usd=0.0001),
            )

        if "reusable, project-agnostic workflow recipe" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "title": "Quick Sim",
                        "trigger_pattern": "Sim test",
                        "steps": ["Write file"],
                        "pitfalls_to_avoid": [],
                        "verification_checks": ["exists"],
                    }
                ),
                usage=TokenUsage(total_tokens=15, cost_usd=0.0001),
            )

        tool_cnt = sum(1 for m in messages if m.get("role") == "tool")
        if tool_cnt == 0:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "t_w",
                        "name": "write_file",
                        "arguments": {"path": "sim_notes.md", "content": "# TUI Task Notes\n"},
                    }
                ],
                usage=TokenUsage(total_tokens=20, cost_usd=0.0001),
            )
        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": "t_sub",
                    "name": "submit_work",
                    "arguments": {
                        "summary": "Wrote sim_notes.md cleanly",
                        "verification_claims": ["sim_notes.md created"],
                    },
                }
            ],
            usage=TokenUsage(total_tokens=20, cost_usd=0.0001),
        )

    return LLMRouter(transport=transport)


async def test_tui_onboarding_sessions_controls_and_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / ".orriven"
    proj_a = tmp_path / "proj_alpha"
    proj_a.mkdir()
    _clean_env(monkeypatch, home_dir)

    tui_app = OrrivenTUI(project_root=proj_a, llm_router=_make_tui_router())
    async with tui_app.run_test(size=(130, 42)) as pilot:
        await pilot.pause(0.1)

        # 1. Stepped auto-onboarding modal opens on fresh workspace & syncs shared config
        assert isinstance(tui_app.screen, SetupWizardModal)
        tui_app.screen.set_profile("coding")
        await pilot.click("#sw-tab-2")
        await pilot.pause(0.05)
        await pilot.click("#sw-tab-3")
        await pilot.pause(0.05)
        tui_app.screen.set_provider("ollama")
        await pilot.click("#sw-save")
        await pilot.pause(0.1)

        saved = load_settings(home_dir)
        assert saved.setup.completed is True
        assert saved.setup.completed_via == "cli"
        assert saved.setup.permission_profile == "coding"
        assert saved.sandbox.allow_pc_exec is False
        assert saved.llm.architect.model.startswith("ollama/")

        # Empty-state splash displays cleanly before first conversation turn
        assert tui_app.query_one("#home-hero").display is True
        assert tui_app.query_one("#chat-log").display is False

        # 2. Toggle theme and collapsible sidebar cleanly
        assert tui_app.theme == "orriven-obsidian"
        tui_app.action_toggle_theme()
        assert tui_app.theme == "orriven-daylight"
        tui_app.action_toggle_theme()
        tui_app.action_toggle_sidebar()
        assert tui_app.query_one("#sidebar").has_class("collapsed")
        tui_app.action_toggle_sidebar()
        assert not tui_app.query_one("#sidebar").has_class("collapsed")

        # 3. Create second session linked directly to a distinct folder via NewSessionModal
        tui_app.action_new_session()
        await pilot.pause(0.1)
        assert isinstance(tui_app.screen, NewSessionModal)
        tui_app.screen.query_one("#new-subfolder-input", Input).value = "proj_beta"
        await pilot.click("#mkdir-btn")
        tui_app.screen.query_one("#new-ses-title", Input).value = "Beta Workspace"
        await pilot.click("#new-ses-submit")
        await pilot.pause(0.15)

        assert (proj_a / "proj_beta").is_dir()
        assert tui_app.active_session is not None
        assert tui_app.active_session.title == "Beta Workspace"
        assert Path(tui_app.active_session.project_root) == (proj_a / "proj_beta").resolve()
        assert len(tui_app.sessions) == 2

        # 4. Split-pane Model Picker opens cleanly via shortcut action
        tui_app.action_open_models()
        await pilot.pause(0.1)
        assert isinstance(tui_app.screen, ModelPickerModal)
        await pilot.click("#mp-cancel")
        await pilot.pause(0.05)

        # 5. Controls view updates flat permission switches & autonomy cleanly
        await pilot.click("#nav-controls")
        await pilot.pause(0.05)
        assert tui_app.query_one("#view-switcher", ContentSwitcher).current == "view-controls"
        tui_app.query_one("#ctrl-pc-access", Switch).value = False
        await pilot.click("#auto-copilot")
        tui_app.query_one("#ctrl-budget", Input).value = "9.5"
        await pilot.click("#ctrl-save")
        await pilot.pause(0.1)
        await pilot.click("#nav-workspace")
        await pilot.pause(0.05)

        updated_cfg = load_settings(home_dir)
        assert updated_cfg.sandbox.allow_pc_access is False
        assert updated_cfg.coordinator.autonomy == "copilot"
        assert updated_cfg.coordinator.default_budget_usd == 9.5

        # 6. Slash autocomplete popover activates live on '/' input
        prompt = tui_app.query_one("#prompt-input", Input)
        prompt.value = "/mo"
        await pilot.pause(0.05)
        slash_pop = tui_app.query_one("#slash-popover", OptionList)
        assert slash_pop.has_class("visible")
        assert slash_pop.option_count >= 1

        prompt.value = "/autonomy auto"
        await pilot.click("#btn-send")
        await pilot.pause(0.1)
        assert tui_app.active_session.autonomy == "auto"
        assert not slash_pop.has_class("visible")

        # 7. Direct chat hides home splash cleanly and persists message
        prompt.value = "How are my settings configured?"
        await pilot.click("#btn-send")
        await pilot.pause(0.25)
        assert tui_app.query_one("#home-hero").display is False
        assert tui_app.query_one("#chat-log").display is True
        assert tui_app.db is not None
        msgs = await tui_app.db.list_session_messages(tui_app.active_session.session_id)
        assert any("Direct answer from Orriven TUI." in m.content for m in msgs)

        # 8. Normal chat run completes cleanly without hijacking into simulation world tools
        prompt.value = "Simulate researching biome notes and write sim_notes.md"
        await pilot.click("#btn-send")

        for _ in range(80):
            await asyncio.sleep(0.05)
            await pilot.pause(0.02)
            if (proj_a / "proj_beta" / "sim_notes.md").exists() and not tui_app._busy:
                break

        assert (proj_a / "proj_beta" / "sim_notes.md").exists()
        runs = await tui_app.db.list_session_runs(tui_app.active_session.session_id)
        assert len(runs) == 1
        assert runs[0].status == "completed"
        events = await tui_app.db.list_events(runs[0].task_run_id)
        assert not any(e.event_type == "simulation_environment" for e in events)
        assert "auto" in str(tui_app.query_one("#btn-cycle-autonomy", Button).label)


def test_cli_simulation_commands_redirect_to_web_workbench_with_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit CLI simulation requests are disabled and show a Web Workbench hyperlink."""
    home_dir = tmp_path / ".orriven"
    _clean_env(monkeypatch, home_dir)
    runner = CliRunner()

    sim_res = runner.invoke(cli_app, ["sim"])
    assert sim_res.exit_code == 2
    assert "Web Workbench" in sim_res.output
    assert "http://127.0.0.1:7420/?tab=simulation" in sim_res.output

    sim_alias = runner.invoke(cli_app, ["simulation", "step"])
    assert sim_alias.exit_code == 2
    assert "http://127.0.0.1:7420/?tab=simulation" in sim_alias.output

    run_sim = runner.invoke(cli_app, ["run", "start a 3d simulation of ecosystems"])
    assert run_sim.exit_code == 2
    assert "Simulations are disabled in the Orriven CLI" in run_sim.output
    assert "http://127.0.0.1:7420/?tab=simulation" in run_sim.output


async def test_tui_simulation_redirect_notice_keeps_code_tasks_working(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TUI `/sim` and simulation prompts show the Web Workbench redirect without starting a CLI run."""
    home_dir = tmp_path / ".orriven"
    proj_dir = tmp_path / "proj_sim_cli_redirect"
    proj_dir.mkdir()
    _clean_env(monkeypatch, home_dir)

    tui_app = OrrivenTUI(project_root=proj_dir, llm_router=_make_tui_router())
    async with tui_app.run_test(size=(130, 42)) as pilot:
        await pilot.pause(0.1)
        if isinstance(tui_app.screen, SetupWizardModal):
            tui_app.screen.set_provider("ollama")
            await pilot.click("#sw-save")
            await pilot.pause(0.1)

        prompt = tui_app.query_one("#prompt-input", Input)
        prompt.value = "/sim"
        await pilot.click("#btn-send")
        await pilot.pause(0.1)
        assert tui_app.query_one("#chat-log").display is True
        runs_after_slash = await tui_app.db.list_session_runs(tui_app.active_session.session_id)  # type: ignore[union-attr]
        assert len(runs_after_slash) == 0

        prompt.value = "create an interactive 3d simulation of kingdoms"
        await pilot.click("#btn-send")
        await pilot.pause(0.1)
        runs_after_prompt = await tui_app.db.list_session_runs(tui_app.active_session.session_id)  # type: ignore[union-attr]
        assert len(runs_after_prompt) == 0
