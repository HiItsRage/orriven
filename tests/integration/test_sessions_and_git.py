"""Integration tests for persistent sessions, live task steering, and Git controls."""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from orriven.agents.cognition import AgentRuntime
from orriven.agents.comms import Blackboard, CommsBus
from orriven.agents.models import AgentBlueprint, AgentInstance
from orriven.core.config import OrrivenSettings
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.models import NeuroControlSignal, TaskNode, TaskRun
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app
from orriven.tools.executor import ToolExecutor
from orriven.workspace.git_ops import _redact_token, get_git_status


def _make_steerable_router(
    entered: threading.Event,
    release_state: dict[str, bool],
) -> LLMRouter:
    """Create a deterministic router that pauses briefly so live steering can be tested."""

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        if "Orriven's planner" in sys_msg:
            entered.set()
            while not release_state["go"]:
                await asyncio.sleep(0.01)
            payload = {
                "domain": "coding",
                "nodes": [
                    {
                        "key": "n1",
                        "title": "Update session target file",
                        "category": "engineering_build",
                        "description": "Write notes.txt in project root",
                        "depends_on": [],
                        "expected_artifacts": ["notes.txt"],
                        "acceptance_criteria": ["notes.txt exists"],
                    }
                ],
            }
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(payload),
                usage=TokenUsage(total_tokens=80, cost_usd=0.001),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "session-note-writer",
                        "tags": ["notes", "engineering_build"],
                        "model_tier": "specialist",
                        "system_prompt": "Write clean files.",
                        "operating_rules": ["Verify file creation."],
                    }
                ),
                usage=TokenUsage(total_tokens=60, cost_usd=0.001),
            )

        if "newly created specialist agent" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "chosen_name": "Rowan",
                        "identity_statement": "Handles focused file edits cleanly.",
                    }
                ),
                usage=TokenUsage(total_tokens=30, cost_usd=0.0005),
            )

        last_msg = messages[-1]["content"]
        if "Assess your fit before editing files" in last_msg:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.92,
                        "epistemic_confidence": 0.88,
                        "working_beliefs": ["Workspace ready"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
                usage=TokenUsage(total_tokens=20, cost_usd=0.0002),
            )

        if "Orriven's objective quality evaluator" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "judge_score": 0.92,
                        "notes": ["Clean implementation."],
                        "failure_tags": [],
                    }
                ),
                usage=TokenUsage(total_tokens=40, cost_usd=0.0004),
            )

        if "reusable, project-agnostic workflow recipe" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "title": "Write session output file",
                        "trigger_pattern": "Session note task",
                        "steps": ["Write file", "Submit work"],
                        "pitfalls_to_avoid": [],
                        "verification_checks": ["file exists"],
                    }
                ),
                usage=TokenUsage(total_tokens=25, cost_usd=0.0002),
            )

        tool_msg_count = sum(1 for m in messages if m["role"] == "tool")
        if tool_msg_count == 0:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "tc_1",
                        "name": "write_file",
                        "arguments": {
                            "path": "notes.txt",
                            "content": "created by session run\n",
                        },
                    }
                ],
                usage=TokenUsage(total_tokens=50, cost_usd=0.0005),
            )

        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": "tc_2",
                    "name": "submit_work",
                    "arguments": {
                        "summary": "Created notes.txt",
                        "verification_claims": ["notes.txt written"],
                    },
                }
            ],
            usage=TokenUsage(total_tokens=40, cost_usd=0.0004),
        )

    return LLMRouter(transport=transport)


def _git(cwd: Path | None, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def test_session_crud_local_file_linking_and_live_steering(tmp_path: Path) -> None:
    proj = tmp_path / "workspace"
    proj.mkdir()
    target_file = proj / "main.py"
    target_file.write_text("def greet() -> str:\n    return 'hi'\n", encoding="utf-8")

    entered = threading.Event()
    release_state = {"go": False}
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        llm_router=_make_steerable_router(entered, release_state),
        default_project_root=proj,
    )

    with TestClient(app) as client:
        # 1. Create session linked directly to a single local file
        created = client.post(
            "/api/sessions",
            json={
                "title": "Main module session",
                "source_type": "local",
                "local_path": str(target_file),
                "autonomy": "auto",
            },
        )
        assert created.status_code == 200
        session = created.json()
        sid = session["session_id"]
        assert session["project_root"] == str(proj.resolve())
        assert session["focus_file"] == "main.py"

        # 2. List & rename session
        listed = client.get("/api/sessions").json()
        assert any(s["session_id"] == sid for s in listed)

        renamed = client.patch(
            f"/api/sessions/{sid}",
            json={"title": "Renamed module session"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "Renamed module session"

        # 3. Send initial task message -> starts run
        started_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "Add docs to main.py", "domain": "coding"},
        )
        assert started_resp.status_code == 200
        started_body = started_resp.json()
        assert started_body["mode"] == "started"
        run_id = started_body["task_run_id"]

        # Wait until planner starts and active_runs has the controller registered
        assert entered.wait(timeout=3.0)
        deadline = time.monotonic() + 3.0
        while run_id not in app.state.orchestrator.active_runs and time.monotonic() < deadline:
            time.sleep(0.01)
        assert run_id in app.state.orchestrator.active_runs

        # 4. Send steering guidance while run is active -> steers live
        steer_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "Keep functions concise and typed"},
        )
        assert steer_resp.status_code == 200
        steer_body = steer_resp.json()
        assert steer_body["mode"] == "steered"
        assert steer_body["task_run_id"] == run_id

        controller = app.state.orchestrator.active_runs[run_id]
        assert "Keep functions concise and typed" in controller.steering_notes
        assert controller.blackboard is not None
        assert "Keep functions concise and typed" in str(
            controller.blackboard.get("user_steering") or ""
        )

        release_state["go"] = True

        # Wait for background run to finish
        detail: dict[str, Any] = {}
        finish_deadline = time.monotonic() + 8.0
        while time.monotonic() < finish_deadline:
            detail = client.get(f"/api/sessions/{sid}").json()
            runs = detail["runs"]
            if runs and runs[0]["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)

        assert detail["runs"][0]["status"] == "completed"
        msg_contents = [m["content"] for m in detail["messages"]]
        assert "Add docs to main.py" in msg_contents
        assert "Keep functions concise and typed" in msg_contents
        assert any("Applied steering guidance" in c for c in msg_contents)

        # 5. Delete session
        deleted = client.delete(f"/api/sessions/{sid}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert client.get(f"/api/sessions/{sid}").status_code == 404


def test_session_git_controls_and_github_token_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)

    # Set up bare upstream remote and seed initial commit
    upstream = tmp_path / "upstream.git"
    _git(None, "init", "--bare", str(upstream))
    seed = tmp_path / "seed"
    _git(None, "clone", str(upstream), str(seed))
    _git(seed, "config", "user.name", "Test User")
    _git(seed, "config", "user.email", "test@example.com")
    (seed / "README.md").write_text("# Upstream\n", encoding="utf-8")
    _git(seed, "add", "README.md")
    _git(seed, "commit", "-m", "Initial commit")
    default_branch = _git(seed, "rev-parse", "--abbrev-ref", "HEAD")
    _git(seed, "push", "-u", "origin", default_branch)

    entered = threading.Event()
    release_state = {"go": True}
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        llm_router=_make_steerable_router(entered, release_state),
        default_project_root=tmp_path,
    )

    clone_dir = tmp_path / "cloned_session_repo"

    with TestClient(app) as client:
        # GitHub token configuration must stay hidden from API responses & git config
        secret_tok = "ghp_testSecretToken999"
        auth_set = client.post("/api/git/auth", json={"token": secret_tok})
        assert auth_set.status_code == 200
        assert auth_set.json()["token_configured"] is True
        assert secret_tok not in auth_set.text
        assert secret_tok in (settings.home_dir / ".env").read_text(encoding="utf-8")

        created = client.post(
            "/api/sessions",
            json={
                "title": "Repo Session",
                "source_type": "github",
                "github_url": upstream.as_uri(),
                "github_branch": default_branch,
                "local_path": str(clone_dir),
            },
        )
        assert created.status_code == 200
        sid = created.json()["session_id"]

        cloned = client.post(f"/api/sessions/{sid}/git/clone")
        assert cloned.status_code == 200
        clone_status = cloned.json()
        assert clone_status["is_git_repo"] is True
        assert clone_status["branch"] == default_branch
        assert clone_status["clean"] is True
        assert secret_tok not in (clone_dir / ".git" / "config").read_text(encoding="utf-8")

        # Configure repo-local git author for commit test
        _git(clone_dir, "config", "user.name", "Orriven Tester")
        _git(clone_dir, "config", "user.email", "tester@orriven.local")

        # Create & switch branch
        checked = client.post(
            f"/api/sessions/{sid}/git/checkout",
            json={"branch": "feat/ui-chat", "create": True},
        )
        assert checked.status_code == 200
        assert checked.json()["branch"] == "feat/ui-chat"
        assert "feat/ui-chat" in checked.json()["branches"]

        # Modify file -> status detects change -> commit -> push -> pull
        (clone_dir / "feature.txt").write_text("hello git\n", encoding="utf-8")
        status_resp = client.get(f"/api/sessions/{sid}/git/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["clean"] is False
        assert any("feature.txt" in p for p in status_resp.json()["changed_files"])

        committed = client.post(
            f"/api/sessions/{sid}/git/commit",
            json={"message": "Add feature note"},
        )
        assert committed.status_code == 200
        assert committed.json()["status"]["clean"] is True

        pushed = client.post(f"/api/sessions/{sid}/git/push")
        assert pushed.status_code == 200
        assert pushed.json()["status"]["branch"] == "feat/ui-chat"

        pulled = client.post(f"/api/sessions/{sid}/git/pull")
        assert pulled.status_code == 200

        # Clear token
        cleared = client.post("/api/git/auth", json={"token": ""})
        assert cleared.status_code == 200
        assert cleared.json()["token_configured"] is False

    assert _redact_token(f"fatal header {secret_tok}", secret_tok) == "fatal header ***"


async def test_subprocess_fallback_when_event_loop_raises_not_implemented(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _raise_not_impl(*args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("SelectorEventLoop has no subprocess transport")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _raise_not_impl)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", _raise_not_impl)

    _git(tmp_path, "init")
    status = await get_git_status(tmp_path)
    assert status.is_git_repo is True

    executor = ToolExecutor(tmp_path)
    out = await executor.run_command("echo fallback_ok")
    assert "exit=0" in out
    assert "fallback_ok" in out


async def test_agent_survival_prompts_create_dir_and_environment_events(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "cognition.db")
    await db.initialize()
    bus = EventBus()
    captured_events: list[OrrivenEvent] = []

    async def _collect(ev: OrrivenEvent) -> None:
        captured_events.append(ev)

    bus.subscribe_global(_collect)
    captured_prompts: list[tuple[str, str]] = []

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        last_msg = messages[-1]["content"]
        captured_prompts.append((sys_msg, last_msg))

        if "Assess your fit before editing files" in last_msg:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.9,
                        "epistemic_confidence": 0.85,
                        "working_beliefs": ["Cluster teammate available"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
            )

        tool_count = sum(1 for m in messages if m["role"] == "tool")
        if tool_count == 0:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "t_dir",
                        "name": "create_dir",
                        "arguments": {"path": "env_modules"},
                    },
                    {
                        "id": "t_bb",
                        "name": "write_blackboard",
                        "arguments": {
                            "key": "env_contract",
                            "value": "Structured folder layout under env_modules/",
                        },
                    },
                    {
                        "id": "t_file",
                        "name": "write_file",
                        "arguments": {
                            "path": "env_modules/setup.py",
                            "content": "READY = True\n",
                        },
                    },
                ],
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
                        "summary": "Built verified env_modules structure.",
                        "verification_claims": ["setup.py created"],
                        "withheld_notes": "Skipped scratch notes",
                    },
                }
            ],
        )

    try:
        run = TaskRun(
            task_run_id="run_cog",
            goal="Organize environment",
            project_root=str(tmp_path),
        )
        await db.create_task_run(run)

        bp = AgentBlueprint(
            blueprint_id="bp_prob",
            name="env-architect",
            chosen_name="Vesper",
            category="engineering_build",
            system_prompt="Build clean environments.",
            lifecycle_state="probation",
            ema_score=0.58,
        )
        await db.upsert_blueprint(bp)

        peer_bp = AgentBlueprint(
            blueprint_id="bp_peer",
            name="peer-qa",
            chosen_name="Sable",
            category="qa_verification",
            system_prompt="Verify builds.",
        )
        await db.upsert_blueprint(peer_bp)

        peer = AgentInstance(
            instance_id="agt_peer",
            task_run_id=run.task_run_id,
            blueprint_id=peer_bp.blueprint_id,
            group_id="grp_1",
            display_name="Sable",
            category="qa_verification",
            workspace_path=str(tmp_path),
            status="running",
        )
        inst = AgentInstance(
            instance_id="agt_vesper",
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            group_id="grp_1",
            display_name="Vesper",
            category="engineering_build",
            workspace_path=str(tmp_path),
            status="running",
        )
        await db.upsert_instance(peer)
        await db.upsert_instance(inst)

        node = TaskNode(
            task_run_id=run.task_run_id,
            title="Create environment folder",
            category="engineering_build",
        )
        comms = CommsBus(db=db, event_bus=bus)
        blackboard = Blackboard(run.task_run_id)
        runtime = AgentRuntime(
            db=db,
            llm=LLMRouter(transport=transport),
            event_bus=bus,
            comms=comms,
            blackboard=blackboard,
        )
        result = await runtime.execute_node(
            task_run_id=run.task_run_id,
            node=node,
            blueprint=bp,
            instance=inst,
            workspace_dir=tmp_path,
            neuro_signal=NeuroControlSignal(),
        )

        assert result.completed is True
        assert (tmp_path / "env_modules" / "setup.py").is_file()
        assert blackboard.get("env_contract") == "Structured folder layout under env_modules/"

        # Verify survival/appeasement directives & peer cluster awareness reached prompts
        all_sys = "\n".join(s for s, _ in captured_prompts)
        all_usr = "\n".join(u for _, u in captured_prompts)
        assert "Orriven Survival & Reward Law" in all_sys
        assert "PROBATION" in all_sys
        assert "Appease Orriven" in all_sys
        assert "permanently destroyed" in all_sys
        assert "Sable (id=agt_peer" in all_usr
        assert "same cluster" in all_usr

        # Verify live environment & blackboard events emitted for 3D visualization
        ev_types = [e.event_type for e in captured_events]
        assert "workspace_updated" in ev_types
        assert "blackboard_updated" in ev_types
        dir_events = [
            e
            for e in captured_events
            if e.event_type == "workspace_updated" and e.payload.get("kind") == "dir"
        ]
        assert any(e.payload.get("path") == "env_modules" for e in dir_events)
    finally:
        await db.close()


def test_fs_browser_list_mkdir_and_git_repo_detection(tmp_path: Path) -> None:
    sub = tmp_path / "demo_repo"
    sub.mkdir()
    _git(sub, "init")
    (tmp_path / "notes.md").write_text("# Notes\n", encoding="utf-8")

    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        default_project_root=tmp_path,
    )

    with TestClient(app) as client:
        listed = client.get("/api/fs/list", params={"path": str(tmp_path)})
        assert listed.status_code == 200
        body = listed.json()
        assert body["current_path"] == str(tmp_path.resolve())
        assert len(body["roots"]) >= 1
        repo_entry = next(e for e in body["entries"] if e["name"] == "demo_repo")
        assert repo_entry["kind"] == "dir"
        assert repo_entry["is_git_repo"] is True
        file_entry = next(e for e in body["entries"] if e["name"] == "notes.md")
        assert file_entry["kind"] == "file"

        filtered = client.get(
            "/api/fs/list", params={"path": str(tmp_path), "q": "notes"}
        )
        assert filtered.status_code == 200
        assert [e["name"] for e in filtered.json()["entries"]] == ["notes.md"]

        created = client.post(
            "/api/fs/mkdir",
            json={"parent_path": str(tmp_path), "name": "fresh_workspace"},
        )
        assert created.status_code == 200
        assert (tmp_path / "fresh_workspace").is_dir()

        bad = client.post(
            "/api/fs/mkdir",
            json={"parent_path": str(tmp_path), "name": "../escape"},
        )
        assert bad.status_code == 400


def test_git_rich_file_changes_diff_and_commit_history(tmp_path: Path) -> None:
    """Verify full paths (no leading-char truncation), diffs, and paginated commit history."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "History Tester")
    _git(repo, "config", "user.email", "history@orriven.local")

    # Ensure CONTRIBUTING.md is alphabetically first and modified in worktree (leading space ' M')
    contrib = repo / "CONTRIBUTING.md"
    contrib.write_text("# Contributing\nLine 1\n", encoding="utf-8")
    (repo / "README.md").write_text("# Orriven\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "Initial setup\n\nSeed docs.")

    (repo / "app.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "Add app entrypoint")
    second_sha = _git(repo, "rev-parse", "HEAD")

    # Worktree edit on first file (leading space in porcelain), staged addition, untracked file
    contrib.write_text("# Contributing\nLine 1\nLine 2\nLine 3\n", encoding="utf-8")
    (repo / "staged_new.py").write_text("VALUE = 42\n", encoding="utf-8")
    _git(repo, "add", "staged_new.py")
    (repo / "scratch.md").write_text("notes line 1\nnotes line 2\n", encoding="utf-8")

    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        default_project_root=repo,
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/sessions",
            json={"title": "Git Rich Repo", "source_type": "local", "local_path": str(repo)},
        )
        assert created.status_code == 200
        sid = created.json()["session_id"]

        st = client.get(f"/api/sessions/{sid}/git/status").json()
        assert st["is_git_repo"] is True
        assert st["clean"] is False
        assert "CONTRIBUTING.md" in st["changed_files"]
        assert "ONTRIBUTING.md" not in st["changed_files"]

        by_path = {fc["path"]: fc for fc in st["file_changes"]}
        assert by_path["CONTRIBUTING.md"]["status"] == "modified"
        assert by_path["CONTRIBUTING.md"]["unstaged"] is True
        assert by_path["CONTRIBUTING.md"]["staged"] is False
        assert by_path["CONTRIBUTING.md"]["additions"] == 2
        assert by_path["staged_new.py"]["status"] == "added"
        assert by_path["staged_new.py"]["staged"] is True
        assert by_path["scratch.md"]["status"] == "untracked"
        assert by_path["scratch.md"]["additions"] == 2
        assert st["staged_count"] == 1
        assert st["unstaged_count"] == 1
        assert st["untracked_count"] == 1
        assert st["total_additions"] >= 5

        # Embedded recent commits present on status
        assert len(st["recent_commits"]) == 2
        assert st["recent_commits"][0]["subject"] == "Add app entrypoint"
        assert st["recent_commits"][0]["files_changed"] == 1
        assert st["recent_commits"][0]["insertions"] == 2

        # File diff endpoints (tracked, untracked, and path escape check)
        diff_contrib = client.get(
            f"/api/sessions/{sid}/git/diff", params={"path": "CONTRIBUTING.md"}
        )
        assert diff_contrib.status_code == 200
        diff_body = diff_contrib.json()
        assert diff_body["additions"] == 2
        assert "+Line 2" in diff_body["patch"]
        assert "Line 3" in diff_body["modified"]

        diff_untracked = client.get(
            f"/api/sessions/{sid}/git/diff", params={"path": "scratch.md"}
        )
        assert diff_untracked.status_code == 200
        assert diff_untracked.json()["is_untracked"] is True
        assert diff_untracked.json()["additions"] == 2

        bad_diff = client.get(
            f"/api/sessions/{sid}/git/diff", params={"path": "../../etc/passwd"}
        )
        assert bad_diff.status_code == 400

        # Paginated git log + commit detail endpoint
        page1 = client.get(
            f"/api/sessions/{sid}/git/log", params={"limit": 1, "skip": 0}
        ).json()
        assert len(page1["commits"]) == 1
        assert page1["has_more"] is True
        assert page1["commits"][0]["sha"] == second_sha

        page2 = client.get(
            f"/api/sessions/{sid}/git/log", params={"limit": 1, "skip": 1}
        ).json()
        assert len(page2["commits"]) == 1
        assert page2["has_more"] is False
        assert page2["commits"][0]["subject"] == "Initial setup"
        assert page2["commits"][0]["body"] == "Seed docs."

        commit_detail = client.get(
            f"/api/sessions/{sid}/git/commits/{second_sha}"
        ).json()
        assert commit_detail["commit"]["sha"] == second_sha
        assert commit_detail["files"][0]["path"] == "app.py"
        assert commit_detail["files"][0]["status"] == "added"
        assert "+def run() -> int:" in commit_detail["patch"]


def test_direct_chat_with_read_only_inspection_and_auto_intent_delegation(
    tmp_path: Path,
) -> None:
    proj = tmp_path / "chat_proj"
    proj.mkdir()
    (proj / "app.py").write_text("def hello() -> str:\n    return 'world'\n", encoding="utf-8")

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        if "executive assistant and multi-agent orchestrator" in sys_msg:
            last_tool_msgs = [m for m in messages if m["role"] == "tool"]
            latest_user = messages[1]["content"]
            if "what does app.py return?" in latest_user.lower().split("latest user message:")[-1]:
                if not last_tool_msgs:
                    return LLMResponse(
                        model=model,
                        tier="architect",
                        content="",
                        raw_tool_calls=[
                            {
                                "id": "call_ro_1",
                                "name": "read_file",
                                "arguments": {"path": "app.py", "start_line": 1, "end_line": 20},
                            }
                        ],
                    )
                tool_out = last_tool_msgs[-1]["content"]
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content=json.dumps(
                        {
                            "intent": "chat",
                            "domain": "general",
                            "reply": f"app.py defines `hello()` based on file content:\n{tool_out}",
                        }
                    ),
                )
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "intent": "delegate",
                        "domain": "coding",
                        "reply": "",
                    }
                ),
            )

        if "Orriven's planner" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": "coding",
                        "nodes": [
                            {
                                "key": "n1",
                                "title": "Update app.py",
                                "category": "engineering_build",
                                "description": "Create extra module",
                                "depends_on": [],
                                "expected_artifacts": ["notes.txt"],
                                "acceptance_criteria": ["notes.txt exists"],
                            }
                        ],
                    }
                ),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "coder",
                        "tags": ["coding"],
                        "model_tier": "specialist",
                        "system_prompt": "Write files.",
                        "operating_rules": [],
                    }
                ),
            )
        if "newly created specialist agent" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {"chosen_name": "Robin", "identity_statement": "Codes cleanly."}
                ),
            )
        if "Assess your fit before editing files" in messages[-1]["content"]:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.9,
                        "epistemic_confidence": 0.9,
                        "working_beliefs": [],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
            )
        if "Orriven's objective quality evaluator" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps({"judge_score": 0.9, "notes": [], "failure_tags": []}),
            )
        if "reusable, project-agnostic workflow recipe" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps({"title": "Edit module", "steps": ["write"]}),
            )

        tool_msg_count = sum(1 for m in messages if m["role"] == "tool")
        if tool_msg_count == 0:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "tc_w",
                        "name": "write_file",
                        "arguments": {"path": "notes.txt", "content": "ok\n"},
                    }
                ],
            )
        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": "tc_done",
                    "name": "submit_work",
                    "arguments": {"summary": "Done", "verification_claims": ["ok"]},
                }
            ],
        )

    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        llm_router=LLMRouter(transport=transport),
        default_project_root=proj,
    )

    with TestClient(app) as client:
        sid = client.post(
            "/api/sessions",
            json={"title": "Direct Chat Session", "local_path": str(proj)},
        ).json()["session_id"]

        # 1. Conversational Q&A with read-only repo inspection -> direct reply, ZERO TaskRuns.
        chat_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "Hey Orriven, what does app.py return?"},
        )
        assert chat_resp.status_code == 200
        chat_body = chat_resp.json()
        assert chat_body["mode"] == "chat"
        assert chat_body["task_run_id"] is None
        assert "hello()" in chat_body["reply"]
        assert "return 'world'" in chat_body["reply"]
        assert client.get(f"/api/sessions/{sid}").json()["runs"] == []

        # 3. Streaming endpoint emits user_saved immediately, live thinking/tool steps,
        #    typing deltas, and done.
        stream_events: list[dict[str, Any]] = []
        with client.stream(
            "POST",
            f"/api/sessions/{sid}/message/stream",
            json={"content": "Hey Orriven, what does app.py return?"},
        ) as resp:
            assert resp.status_code == 200
            for raw_line in resp.iter_lines():
                if raw_line.strip():
                    stream_events.append(json.loads(raw_line))

        event_types = [ev["type"] for ev in stream_events]
        assert event_types[0] == "user_saved"
        assert stream_events[0]["message"]["role"] == "user"
        assert "step" in event_types
        tool_steps = [
            ev
            for ev in stream_events
            if ev["type"] == "step" and ev.get("kind") == "tool"
        ]
        assert any("Reading app.py" in s["label"] for s in tool_steps)
        assert "typing_delta" in event_types
        assert event_types[-1] == "done"
        assert stream_events[-1]["mode"] == "chat"

        # 2. Action request without any manual domain flag -> automatically delegates as 'coding'.
        task_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "Create notes.txt in this repository"},
        )
        assert task_resp.status_code == 200
        task_body = task_resp.json()
        assert task_body["mode"] == "started"
        assert task_body["domain"] == "coding"
        assert task_body["task_run_id"] is not None

        deadline = time.monotonic() + 8.0
        runs = []
        while time.monotonic() < deadline:
            runs = client.get(f"/api/sessions/{sid}").json()["runs"]
            if runs and runs[0]["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        assert runs and runs[0]["status"] == "completed"
        assert runs[0]["domain"] == "coding"


def test_active_run_multitasking_chat_and_parallel_task_injection(tmp_path: Path) -> None:
    """Verify user can ask chat questions OR inject parallel tasks while a run executes."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("VALUE = 1\n", encoding="utf-8")

    entered = threading.Event()
    release_state = {"go": False}

    async def multitasking_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = str(messages[0]["content"])
        user_last = str(messages[-1]["content"])

        if "executive assistant" in sys_msg:
            if "What are the agents doing" in user_last:
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content=json.dumps(
                        {
                            "intent": "chat",
                            "domain": "coding",
                            "reply": (
                                "The swarm is active while I answer your question in chat."
                            ),
                        }
                    ),
                )
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps({"intent": "delegate", "domain": "coding", "reply": ""}),
            )

        if "adding parallel workstreams" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "nodes": [
                            {
                                "key": "p_extra",
                                "title": "Parallel Audit Track",
                                "category": "verification_qa",
                                "description": "Audit tests concurrently",
                                "depends_on": [],
                                "expected_artifacts": ["audit.md"],
                                "acceptance_criteria": ["Created audit.md"],
                            }
                        ]
                    }
                ),
            )

        if "Orriven's planner" in sys_msg:
            entered.set()
            while not release_state["go"]:
                await asyncio.sleep(0.01)
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "domain": "coding",
                        "nodes": [
                            {
                                "key": "n1",
                                "title": "Primary Coding Task",
                                "category": "engineering_build",
                                "description": "Update app.py cleanly",
                                "depends_on": [],
                                "expected_artifacts": ["app.py"],
                                "acceptance_criteria": ["app.py updated"],
                            }
                        ],
                    }
                ),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "qa-helper",
                        "tags": ["coding", "verification_qa", "engineering_build"],
                        "model_tier": "specialist",
                        "system_prompt": "Work reliably.",
                        "operating_rules": ["Verify output."],
                    }
                ),
            )
        if "waking up for the first time" in sys_msg:
            name = "Maren" if "Parallel Audit" in user_last else "Soren"
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps({"chosen_name": name, "identity_statement": f"Agent {name}"}),
            )
        if "Recommend_reassignment" in user_last or "recommend_reassignment" in user_last:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.95,
                        "epistemic_confidence": 0.9,
                        "working_beliefs": ["Ready"],
                        "identified_gaps": [],
                        "recommend_reassignment": False,
                    }
                ),
            )
        if (
            "Orriven's strict quality judge" in sys_msg
            or "evaluating an AI agent submission" in sys_msg
        ):
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps({"judge_score": 0.95, "verdict": "accept", "evidence": ["ok"]}),
            )
        if "consolidat" in sys_msg.lower() or "recipe" in sys_msg.lower():
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "title": "Multitask",
                        "trigger_pattern": "coding",
                        "steps": ["Run cleanly"],
                        "pitfalls_to_avoid": [],
                        "verification_checks": [],
                    }
                ),
            )

        first_user = next(str(m["content"]) for m in messages if m["role"] == "user")
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        if not tool_msgs:
            is_audit = "Parallel Audit Track" in first_user
            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "w_file",
                        "name": "write_file",
                        "arguments": {
                            "path": "audit.md" if is_audit else "app.py",
                            "content": (
                                "# Audit report with verified coverage notes\n" * 6
                                if is_audit
                                else "VALUE = 2\n"
                            ),
                        },
                    }
                ],
            )
        return LLMResponse(
            model=model,
            tier="specialist",
            content="",
            raw_tool_calls=[
                {
                    "id": "sub_1",
                    "name": "submit_work",
                    "arguments": {"summary": "Done", "verification_claims": ["ok"]},
                }
            ],
        )

    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        llm_router=LLMRouter(settings.llm, transport=multitasking_transport),
        default_project_root=proj,
    )
    with TestClient(app) as client:
        ses = client.post("/api/sessions", json={"title": "Multitask", "local_path": str(proj)})
        sid = ses.json()["session_id"]

        start_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "Analyze initial module and update app.py", "domain": "coding"},
        )
        assert start_resp.status_code == 200
        run_id = start_resp.json()["task_run_id"]
        assert entered.wait(timeout=3.0)
        deadline = time.monotonic() + 3.0
        while run_id not in app.state.orchestrator.active_runs and time.monotonic() < deadline:
            time.sleep(0.01)

        # 1. Chat question while active -> replies directly in chat WITHOUT interrupting active_run
        chat_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "What are the agents doing right now?"},
        )
        assert chat_resp.status_code == 200
        chat_body = chat_resp.json()
        assert chat_body["mode"] == "chat"
        assert "swarm is active" in chat_body["reply"]
        assert run_id in app.state.orchestrator.active_runs

        # 2. Parallel request while active -> injects new parallel task into active swarm!
        parallel_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "also audit tests in parallel"},
        )
        assert parallel_resp.status_code == 200
        parallel_body = parallel_resp.json()
        assert parallel_body["mode"] == "started"
        assert parallel_body["task_run_id"] == run_id
        assert len(app.state.orchestrator.active_runs[run_id].pending_added_nodes) == 1

        release_state["go"] = True
        finish_deadline = time.monotonic() + 8.0
        detail: dict[str, Any] = {}
        while time.monotonic() < finish_deadline:
            detail = client.get(f"/api/sessions/{sid}").json()
            if detail["runs"] and detail["runs"][0]["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)

        assert detail["runs"][0]["status"] == "completed"
        run_detail = client.get(f"/api/runs/{run_id}").json()
        titles = {n["title"] for n in run_detail["nodes"]}
        assert "Primary Coding Task" in titles
        assert "Parallel Audit Track" in titles


