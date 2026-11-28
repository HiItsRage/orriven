"""Integration tests for event cursors, memory CRUD, export bundles, DAG retry, and revert."""

from __future__ import annotations

import asyncio
import difflib
import json
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from orriven.core.config import OrrivenSettings
from orriven.core.events import OrrivenEvent
from orriven.core.models import SessionMessage, TaskNode, TaskRun
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.memory.models import MicroTaskRecipe
from orriven.server.app import create_app
from orriven.workspace.models import ChangeProposal, FileDelta


def _run_coro(coro: Any) -> Any:
    return asyncio.run(coro)


def test_incremental_event_cursors_and_export_bundles(tmp_path: Path) -> None:
    """Verify event cursor pagination plus Markdown/JSON session & run export."""
    home = tmp_path / "home"
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    cfg = OrrivenSettings(home_dir=home)
    router = LLMRouter(cfg.llm)
    app = create_app(cfg, llm_router=router, default_project_root=proj)

    with TestClient(app) as client:
        ses_resp = client.post(
            "/api/sessions",
            json={"title": "Cursor Session", "source_type": "local", "local_path": str(proj)},
        )
        assert ses_resp.status_code == 200
        sid = ses_resp.json()["session_id"]

        db = app.state.db
        run = TaskRun(
            session_id=sid,
            goal="Inspect workspace metrics",
            domain="research",
            project_root=str(proj),
            workspace_mode="snapshot",
            autonomy="auto",
            status="completed",
            budget_usd=5.0,
        )
        _run_coro(db.create_task_run(run))
        _run_coro(
            db.add_session_message(
                SessionMessage(
                    session_id=sid,
                    task_run_id=run.task_run_id,
                    role="user",
                    content="Summarize current architecture.",
                )
            )
        )
        _run_coro(
            db.add_session_message(
                SessionMessage(
                    session_id=sid,
                    task_run_id=run.task_run_id,
                    role="orriven",
                    content="Architecture is healthy.",
                )
            )
        )

        ev_ids: list[str] = []
        for idx in range(4):
            ev = OrrivenEvent(
                task_run_id=run.task_run_id,
                event_type="log_line",
                source_id="orriven",
                summary=f"Event #{idx + 1}",
                timestamp=datetime(
                    2026, 1, 1, tzinfo=UTC
                ),  # Same timestamp tests rowid tie-break
            )
            ev_ids.append(ev.event_id)
            _run_coro(db.insert_event(ev))

        all_ev = client.get(f"/api/runs/{run.task_run_id}/events")
        assert all_ev.status_code == 200
        body = all_ev.json()
        assert [e["event_id"] for e in body["events"]] == ev_ids
        assert body["next_cursor"] == ev_ids[-1]
        assert body["has_more"] is False

        inc = client.get(
            f"/api/runs/{run.task_run_id}/events", params={"after_event_id": ev_ids[1]}
        ).json()
        assert [e["event_id"] for e in inc["events"]] == ev_ids[2:]
        assert inc["next_cursor"] == ev_ids[-1]

        tail = client.get(
            f"/api/runs/{run.task_run_id}/events", params={"after_event_id": ev_ids[-1]}
        ).json()
        assert tail["events"] == []
        assert tail["next_cursor"] == ev_ids[-1]

        # Session & Run exports (Markdown and JSON)
        ses_md = client.get(f"/api/sessions/{sid}/export", params={"format": "md"})
        assert ses_md.status_code == 200
        assert "attachment;" in ses_md.headers["content-disposition"]
        assert "Cursor Session" in ses_md.text
        assert "Architecture is healthy." in ses_md.text

        ses_json = client.get(f"/api/sessions/{sid}/export", params={"format": "json"})
        assert ses_json.status_code == 200
        assert ses_json.json()["session"]["session_id"] == sid
        assert len(ses_json.json()["messages"]) == 2

        run_md = client.get(
            f"/api/runs/{run.task_run_id}/export", params={"format": "md"}
        )
        assert run_md.status_code == 200
        assert "Inspect workspace metrics" in run_md.text
        assert "Event #4" in run_md.text

        run_json = client.get(
            f"/api/runs/{run.task_run_id}/export", params={"format": "json"}
        )
        assert run_json.status_code == 200
        assert run_json.json()["run"]["task_run_id"] == run.task_run_id
        assert len(run_json.json()["events"]) == 4


def test_memory_crud_api_updates_fts_and_antipatterns(tmp_path: Path) -> None:
    """Verify PATCH/DELETE recipes refresh FTS5 and POST/PATCH/DELETE antipatterns."""
    home = tmp_path / "home"
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    cfg = OrrivenSettings(home_dir=home)
    app = create_app(cfg, llm_router=LLMRouter(cfg.llm), default_project_root=proj)

    with TestClient(app) as client:
        db = app.state.db
        rcp = MicroTaskRecipe(
            domain="coding",
            category="engineering_build",
            title="Legacy SQLite migration",
            trigger_pattern="migrate database schema",
            steps=["Inspect schema", "Run pytest"],
            confidence=0.72,
        )
        _run_coro(db.upsert_recipe(rcp))

        patch_resp = client.patch(
            f"/api/memory/recipes/{rcp.recipe_id}",
            json={
                "title": "Modern Alembic SQLite migration",
                "confidence": 0.94,
                "steps": ["Backup DB", "Run alembic upgrade head"],
            },
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["title"] == "Modern Alembic SQLite migration"
        assert patch_resp.json()["confidence"] == 0.94

        search_hit = client.get("/api/memory/search", params={"q": "Alembic"}).json()
        assert any(r["recipe_id"] == rcp.recipe_id for r in search_hit["recipes"])

        del_rcp = client.delete(f"/api/memory/recipes/{rcp.recipe_id}")
        assert del_rcp.status_code == 200
        assert client.delete(f"/api/memory/recipes/{rcp.recipe_id}").status_code == 404

        create_anti = client.post(
            "/api/memory/antipatterns",
            json={
                "domain": "coding",
                "category": "verification",
                "title": "Skip pyright before build",
                "avoidance_rule": "Always run pyright on modified packages.",
            },
        )
        assert create_anti.status_code == 200
        anti_id = create_anti.json()["antipattern_id"]

        patch_anti = client.patch(
            f"/api/memory/antipatterns/{anti_id}",
            json={"avoidance_rule": "Always run ruff and pyright before merging."},
        )
        assert patch_anti.status_code == 200
        assert "ruff" in patch_anti.json()["avoidance_rule"]

        assert client.delete(f"/api/memory/antipatterns/{anti_id}").status_code == 200
        assert client.delete(f"/api/memory/antipatterns/{anti_id}").status_code == 404


def test_retry_failed_dag_nodes_preserves_completed_upstream(tmp_path: Path) -> None:
    """Retrying failed nodes reuses upstream completed outcomes without re-running them."""
    home = tmp_path / "home"
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    cfg = OrrivenSettings(home_dir=home)
    cfg.coordinator.exploration_rate = 0.0
    cfg.coordinator.max_replan_cycles = 0

    executed_prompts: list[str] = []

    async def deterministic_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_prompt = str(messages[0]["content"])
        user_msg = str(messages[-1]["content"])
        if "EvolutionEngine" in sys_prompt or "slug_name" in user_msg:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "slug_name": "retry-specialist",
                        "tags": ["coding"],
                        "model_tier": "specialist",
                        "system_prompt": "Execute deterministically.",
                        "operating_rules": [],
                    }
                ),
                usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            )
        if "CriticScorer" in sys_prompt or "composite_score" in user_msg or "verdict" in sys_prompt:
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "judge_score": 0.9,
                        "governance_score": 0.95,
                        "verdict": "accept",
                        "evidence": ["Retried downstream node succeeded cleanly."],
                        "failure_tags": [],
                    }
                ),
                usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            )
        if tools:
            executed_prompts.append(user_msg)
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "summary": "Wired downstream module using upstream API.",
                        "notes": "Upstream API confirmed present.",
                        "confidence": 0.92,
                    }
                ),
                usage=TokenUsage(prompt_tokens=20, completion_tokens=15, total_tokens=35),
            )
        return LLMResponse(
            model=model,
            tier="architect",
            content="Completed successfully.",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
        )

    router = LLMRouter(cfg.llm, transport=deterministic_transport)
    app = create_app(cfg, llm_router=router, default_project_root=proj)

    with TestClient(app) as client:
        ses_id = client.post(
            "/api/sessions",
            json={"title": "DAG Retry", "source_type": "local", "local_path": str(proj)},
        ).json()["session_id"]

        db = app.state.db
        orig_run = TaskRun(
            session_id=ses_id,
            goal="Build module then wire endpoint",
            domain="coding",
            project_root=str(proj),
            workspace_mode="snapshot",
            autonomy="auto",
            status="failed",
            budget_usd=5.0,
        )
        _run_coro(db.create_task_run(orig_run))

        n1 = TaskNode(
            task_run_id=orig_run.task_run_id,
            title="Create upstream module",
            category="engineering_build",
            description="Create core helper module",
            status="completed",
        )
        n2 = TaskNode(
            task_run_id=orig_run.task_run_id,
            title="Wire downstream endpoint",
            category="engineering_build",
            description="Use upstream module output",
            depends_on=[n1.node_id],
            status="failed",
        )
        _run_coro(db.upsert_task_node(n1))
        _run_coro(db.upsert_task_node(n2))

        bb_dir = proj / ".orriven" / "runs" / orig_run.task_run_id
        bb_dir.mkdir(parents=True, exist_ok=True)
        (bb_dir / "blackboard.json").write_text(
            json.dumps(
                {
                    "node_outcomes": json.dumps(
                        {n1.node_id: "Create upstream module: created api.py"}
                    )
                }
            ),
            encoding="utf-8",
        )

        retry_resp = client.post(f"/api/runs/{orig_run.task_run_id}/retry-failed")
        assert retry_resp.status_code == 200
        retry_body = retry_resp.json()
        new_run_id = retry_body["task_run_id"]
        assert retry_body["resumed_from"] == orig_run.task_run_id
        assert retry_body["preserved_nodes"] == 1
        assert retry_body["retried_nodes"] == 1

        deadline = time.monotonic() + 8.0
        detail: dict[str, Any] = {}
        while time.monotonic() < deadline:
            detail = client.get(f"/api/runs/{new_run_id}").json()
            if detail["run"]["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)

        assert detail["run"]["status"] == "completed"
        statuses = {n["title"]: n["status"] for n in detail["nodes"]}
        assert statuses == {
            "Create upstream module": "completed",
            "Wire downstream endpoint": "completed",
        }
        completed_summaries = [
            e["summary"]
            for e in detail["events"]
            if e["event_type"] == "node_completed"
        ]
        assert len(completed_summaries) == 1
        assert "Wire downstream endpoint" in completed_summaries[0]
        assert any("created api.py" in p for p in executed_prompts)


def test_proposal_revert_in_snapshot_and_git_workspaces(tmp_path: Path) -> None:
    """Verify POST /api/proposals/{id}/revert restores files in both snapshot and Git repos."""
    # Part A: Snapshot workspace
    home_snap = tmp_path / "home_snap"
    proj_snap = tmp_path / "proj_snap"
    (proj_snap / "src").mkdir(parents=True, exist_ok=True)
    target = proj_snap / "src" / "hello.txt"
    before = "line 1\nline 2\n"
    after = "line 1\nline 2 modified\nline 3\n"
    target.write_text(after, encoding="utf-8")
    patch_snap = "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile="a/src/hello.txt",
            tofile="b/src/hello.txt",
        )
    )

    cfg_snap = OrrivenSettings(home_dir=home_snap)
    app_snap = create_app(
        cfg_snap, llm_router=LLMRouter(cfg_snap.llm), default_project_root=proj_snap
    )
    with TestClient(app_snap) as client:
        db = app_snap.state.db
        run = TaskRun(
            goal="Update hello",
            domain="coding",
            project_root=str(proj_snap),
            workspace_mode="snapshot",
            autonomy="auto",
            status="completed",
            budget_usd=5.0,
        )
        _run_coro(db.create_task_run(run))
        node = TaskNode(task_run_id=run.task_run_id, title="Edit hello", category="coding")
        _run_coro(db.upsert_task_node(node))
        prop = ChangeProposal(
            task_run_id=run.task_run_id,
            task_node_id=node.node_id,
            author_agent_id="agt_1",
            base_revision="rev_1",
            summary="Modify hello.txt",
            files_changed=[
                FileDelta(
                    path="src/hello.txt",
                    change_type="modify",
                    additions=2,
                    deletions=1,
                )
            ],
            patch_text=patch_snap,
            status="merged",
        )
        _run_coro(db.upsert_proposal(prop))

        rev = client.post(
            f"/api/proposals/{prop.proposal_id}/revert", json={"notes": "Undo edit"}
        )
        assert rev.status_code == 200
        assert rev.json()["status"] == "reverted"
        assert target.read_text(encoding="utf-8") == before
        # Already reverted -> 400 on second attempt
        assert (
            client.post(f"/api/proposals/{prop.proposal_id}/revert").status_code == 400
        )

    # Part B: Real Git repository workspace
    home_git = tmp_path / "home_git"
    proj_git = tmp_path / "proj_git"
    proj_git.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=proj_git, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=proj_git,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=proj_git,
        check=True,
        capture_output=True,
    )
    git_file = proj_git / "app.py"
    orig_py = "VALUE = 1\n"
    next_py = "VALUE = 42\n"
    git_file.write_text(orig_py, encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=proj_git, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=proj_git,
        check=True,
        capture_output=True,
    )
    git_file.write_text(next_py, encoding="utf-8")
    diff_proc = subprocess.run(
        ["git", "diff", "app.py"],
        cwd=proj_git,
        check=True,
        capture_output=True,
        text=True,
    )

    cfg_git = OrrivenSettings(home_dir=home_git)
    app_git = create_app(
        cfg_git, llm_router=LLMRouter(cfg_git.llm), default_project_root=proj_git
    )
    with TestClient(app_git) as client:
        db = app_git.state.db
        run = TaskRun(
            goal="Update value",
            domain="coding",
            project_root=str(proj_git),
            workspace_mode="git",
            autonomy="auto",
            status="completed",
            budget_usd=5.0,
        )
        _run_coro(db.create_task_run(run))
        node = TaskNode(task_run_id=run.task_run_id, title="Edit app", category="coding")
        _run_coro(db.upsert_task_node(node))
        prop = ChangeProposal(
            task_run_id=run.task_run_id,
            task_node_id=node.node_id,
            author_agent_id="agt_2",
            base_revision="HEAD",
            summary="Bump VALUE",
            files_changed=[
                FileDelta(
                    path="app.py",
                    change_type="modify",
                    additions=1,
                    deletions=1,
                )
            ],
            patch_text=diff_proc.stdout,
            status="merged",
        )
        _run_coro(db.upsert_proposal(prop))

        rev = client.post(f"/api/proposals/{prop.proposal_id}/revert")
        assert rev.status_code == 200
        assert rev.json()["status"] == "reverted"
        assert git_file.read_text(encoding="utf-8") == orig_py
