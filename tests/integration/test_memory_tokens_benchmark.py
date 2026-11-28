"""Tests for chat memory compaction, token/cost telemetry, and model benchmarking."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textual.widgets import Input, Static

from orriven.cli.tui import OrrivenTUI
from orriven.core.compactor import (
    compact_session_history,
    compute_session_memory_status,
)
from orriven.core.config import LLMSettings, OrrivenSettings, TierModelProfile
from orriven.core.events import EventBus
from orriven.core.models import Session, SessionMessage
from orriven.core.orchestrator import Orchestrator
from orriven.db.database import Database
from orriven.db.schema import SCHEMA_VERSION
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app
from orriven.tools.benchmark import benchmark_models


def _make_telemetry_router(*, fail_model: str | None = None) -> LLMRouter:
    captured_prompts: list[dict[str, Any]] = []

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        if fail_model and model == fail_model:
            raise ConnectionError(f"Simulated failure on {model}")

        sys_text = str(messages[0].get("content") or "")
        user_blob = "\n".join(
            str(m.get("content") or "") for m in messages if m.get("role") == "user"
        )
        captured_prompts.append({"model": model, "sys": sys_text, "user": user_blob})

        if "conversation summariser" in sys_text.lower():
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content="User decided to use PostgreSQL with port 5439 and Redis cache.",
                usage=TokenUsage(
                    prompt_tokens=180,
                    completion_tokens=22,
                    total_tokens=202,
                    cost_usd=0.0002,
                ),
                latency_ms=85.0,
            )

        if "You are Orriven, the executive assistant" in sys_text:
            if "toolcheck" in user_blob.lower():
                tool_turns = sum(1 for m in messages if m.get("role") == "tool")
                if tool_turns == 0:
                    return LLMResponse(
                        model=model,
                        tier="architect",
                        content="",
                        raw_tool_calls=[
                            {
                                "id": "call_ls",
                                "name": "list_dir",
                                "arguments": {"path": "."},
                            }
                        ],
                        usage=TokenUsage(
                            prompt_tokens=100,
                            completion_tokens=20,
                            total_tokens=120,
                            cost_usd=0.001,
                        ),
                        latency_ms=110.0,
                    )
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content=json.dumps(
                        {
                            "intent": "chat",
                            "domain": "coding",
                            "reply": "Checked workspace files cleanly.",
                        }
                    ),
                    usage=TokenUsage(
                        prompt_tokens=140,
                        completion_tokens=30,
                        total_tokens=170,
                        cost_usd=0.0015,
                    ),
                    latency_ms=130.0,
                )

            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "intent": "chat",
                        "domain": "general",
                        "reply": "Acknowledged from telemetry router.",
                    }
                ),
                usage=TokenUsage(
                    prompt_tokens=90,
                    completion_tokens=18,
                    total_tokens=108,
                    cost_usd=0.0009,
                ),
                latency_ms=95.0,
            )

        # Benchmark / generic completion
        delay_ms = 35.0 if "fast" in model or "flash" in model else 120.0
        cost = 0.0003 if "flash" in model or "ollama" in model else 0.0025
        return LLMResponse(
            model=model,
            tier="specialist",
            content=f"Benchmark answer from {model}: partition tolerance and consistency.",
            usage=TokenUsage(
                prompt_tokens=60,
                completion_tokens=30,
                total_tokens=90,
                cost_usd=cost,
            ),
            latency_ms=delay_ms,
        )

    retry_kwargs: dict[str, Any] = (
        {
            "retry_attempts": 1,
            "retry_base_delay_s": 0.01,
            "retry_max_delay_s": 0.01,
            "offline_retry_delay_s": 0.01,
        }
        if fail_model
        else {}
    )
    router = LLMRouter(
        settings=LLMSettings(
            architect=TierModelProfile(model="openai/gpt-4.1"),
            specialist=TierModelProfile(model="gemini/gemini-2.5-flash"),
            fast_worker=TierModelProfile(model="ollama/qwen2.5:7b"),
            **retry_kwargs,
        ),
        transport=transport,
    )
    router._captured_prompts = captured_prompts  # type: ignore[attr-defined]
    return router


async def test_compaction_summary_preservation_and_v6_migration(tmp_path: Path) -> None:
    # Verify v6 -> v7 SQLite migration adds message telemetry + model_usage_stats + llm_requests
    db_path = tmp_path / "upgrade_v6.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(
        """
        CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
        INSERT INTO schema_migrations (version, applied_at) VALUES (6, '2026-01-01T00:00:00Z');
        CREATE TABLE sessions (
            session_id TEXT PRIMARY KEY, title TEXT NOT NULL, source_type TEXT NOT NULL,
            project_root TEXT NOT NULL, focus_file TEXT, github_url TEXT,
            github_branch TEXT, autonomy TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE session_messages (
            message_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, task_run_id TEXT,
            role TEXT NOT NULL, content TEXT NOT NULL,
            attachments_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
        );
        INSERT INTO sessions VALUES (
            'ses_old', 'Legacy', 'local', '.', NULL, NULL, NULL, 'auto',
            '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
        );
        INSERT INTO session_messages VALUES (
            'msg_legacy', 'ses_old', NULL, 'user', 'Legacy turn', '[]', '2026-01-01T00:00:01Z'
        );
        """
    )
    raw.commit()
    raw.close()

    db = Database(db_path)
    await db.initialize()
    try:
        assert await db.current_schema_version() == SCHEMA_VERSION == 11
        legacy_msgs = await db.list_session_messages("ses_old")
        assert len(legacy_msgs) == 1
        assert legacy_msgs[0].prompt_tokens == 0
        assert legacy_msgs[0].is_compacted is False

        # Add 18 turns exceeding a modest threshold so compaction triggers cleanly
        ses = await db.create_session(Session(title="Memory Test", project_root=str(tmp_path)))
        for idx in range(18):
            role = "user" if idx % 2 == 0 else "orriven"
            text = (
                f"Turn {idx}: DB port is 5439. "
                if idx == 0
                else f"Turn {idx}: " + ("context padding data " * 12)
            )
            await db.add_session_message(
                SessionMessage(session_id=ses.session_id, role=role, content=text)
            )

        history = await db.list_session_messages(ses.session_id)
        mem_status = compute_session_memory_status(
            history, "openai/gpt-4.1", threshold=1200, token_threshold=300
        )
        assert mem_status["needs_compaction"] is True

        router = _make_telemetry_router()
        outcome = await compact_session_history(
            history,
            router,
            session_id=ses.session_id,
            db=db,
            threshold=1200,
            token_threshold=300,
        )
        assert outcome.compacted is True
        assert outcome.compacted_count == 6
        assert outcome.used_fallback is False
        assert outcome.summary_message is not None
        assert "PostgreSQL with port 5439" in outcome.summary_message.content

        # Reloading active messages from DB returns only summary + 12 recent turns
        reloaded = await db.list_session_messages(ses.session_id)
        assert len(reloaded) == 13
        assert reloaded[0].role == "system"
        assert "[Compacted summary" in reloaded[0].content

        # Ensure triage_or_converse preserves compacted summary even with 12+ recent turns
        orch = Orchestrator(
            settings=OrrivenSettings(home_dir=tmp_path / ".orriven"),
            db=db,
            llm=router,
            event_bus=EventBus(),
        )
        await orch.triage_or_converse(
            session_id=ses.session_id,
            user_message="What DB port did we choose?",
            project_root=tmp_path,
            history=reloaded,
            force_chat=True,
        )
        triage_call = router._captured_prompts[-1]  # type: ignore[attr-defined]
        assert "PostgreSQL with port 5439" in triage_call["user"]

        # Verify fallback summary works when compaction LLM fails
        broken_router = _make_telemetry_router(fail_model="ollama/qwen2.5:7b")
        fallback_outcome = await compact_session_history(
            reloaded,
            broken_router,
            session_id=ses.session_id,
            db=db,
            force=True,
        )
        assert fallback_outcome.compacted is True
        assert fallback_outcome.used_fallback is True
        assert fallback_outcome.summary_message is not None
    finally:
        await db.close()


def test_server_telemetry_compaction_and_benchmark_endpoints(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    router = _make_telemetry_router()
    app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        llm_router=router,
        default_project_root=proj,
    )

    with TestClient(app) as client:
        ses = client.post(
            "/api/sessions",
            json={"title": "Telemetry Session", "source_type": "local", "local_path": str(proj)},
        ).json()
        ses_id = ses["session_id"]

        # Multi-step tool + chat turn accumulates tokens across all internal LLM calls
        res = client.post(
            f"/api/sessions/{ses_id}/message",
            json={"content": "Please run toolcheck on this folder", "mode": "chat"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["mode"] == "chat"
        assert body["message"]["prompt_tokens"] == 240  # 100 + 140
        assert body["message"]["completion_tokens"] == 50  # 20 + 30
        assert body["message"]["cost_usd"] == pytest.approx(0.0025)
        assert body["session_usage"]["total_tokens"] == 290
        assert body["session_usage"]["requests"] == 2

        # Add extra turns and manually compact session via API
        client.post(
            f"/api/sessions/{ses_id}/message",
            json={"content": "Second turn", "mode": "chat"},
        )
        compact_resp = client.post(f"/api/sessions/{ses_id}/compact", json={"force": True})
        assert compact_resp.status_code == 200
        compact_body = compact_resp.json()
        assert compact_body["compacted"] is True
        assert compact_body["compacted_count"] >= 1
        assert compact_body["memory_status"]["has_compacted_summary"] is True

        # Run model benchmark across 3 models (one succeeds fast, one costs more, one fails)
        bench_resp = client.post(
            "/api/benchmark",
            json={
                "prompt": "Explain CAP theorem",
                "models": ["gemini/gemini-2.5-flash", "openai/gpt-4.1", "ollama/qwen2.5:7b"],
                "expected_substring": "partition tolerance",
            },
        )
        assert bench_resp.status_code == 200
        bench = bench_resp.json()
        assert bench["fastest_model"] == "gemini/gemini-2.5-flash"
        assert bench["cheapest_model"] == "gemini/gemini-2.5-flash"
        assert bench["passed_count"] == 3
        assert len(bench["results"]) == 3

        bench_hist = client.get("/api/benchmark").json()
        assert len(bench_hist["recent"]) == 1
        assert bench_hist["recent"][0]["benchmark_id"] == bench["benchmark_id"]

        # Usage overview aggregates chat, compaction, and benchmark telemetry
        overview = client.get("/api/usage/overview").json()
        assert overview["totals"]["calls"] >= 6
        assert overview["totals"]["total_tokens"] > 500
        purposes = {p["purpose"] for p in overview["by_purpose"]}
        assert {"chat", "compact", "benchmark"} <= purposes
        model_names = {m["model"] for m in overview["models"]}
        assert {"openai/gpt-4.1", "gemini/gemini-2.5-flash", "ollama/qwen2.5:7b"} <= model_names

        ses_usage = client.get(f"/api/usage/session/{ses_id}").json()
        assert ses_usage["total_tokens"] > 290
        assert len(ses_usage["recent_requests"]) >= 3


async def test_benchmark_handles_partial_errors_and_timeouts(tmp_path: Path) -> None:
    db = Database(tmp_path / "bench.db")
    await db.initialize()
    try:
        router = _make_telemetry_router(fail_model="openai/broken")
        rec = await benchmark_models(
            prompt="Check consistency",
            models=["gemini/gemini-2.5-flash", "openai/broken"],
            llm_router=router,
            db=db,
            expected_substring="partition",
        )
        assert rec.total_models == 2
        assert rec.passed_count == 1
        assert rec.fastest_model == "gemini/gemini-2.5-flash"
        statuses = {r.model: r.status for r in rec.results}
        assert statuses == {"gemini/gemini-2.5-flash": "ok", "openai/broken": "error"}
    finally:
        await db.close()


async def test_tui_tokens_usage_benchmark_and_compact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / ".orriven"
    proj = tmp_path / "tui_metrics_proj"
    proj.mkdir()
    monkeypatch.setenv("ORRIVEN_HOME", str(home_dir))
    monkeypatch.setenv("ORRIVEN_HOME_DIR", str(home_dir))

    tui_app = OrrivenTUI(
        project_root=proj,
        skip_auto_onboarding=True,
        llm_router=_make_telemetry_router(),
    )
    async with tui_app.run_test(size=(130, 42)) as pilot:
        await pilot.pause(0.1)
        prompt = tui_app.query_one("#prompt-input", Input)

        # Turn 1 + Turn 2 populate token counters & chat history
        for text in ("Hello Orriven", "Run toolcheck please"):
            prompt.value = text
            await pilot.click("#btn-send")
            await pilot.pause(0.2)

        assert tui_app._session_tokens >= 200
        meta_left = str(tui_app.query_one("#composer-meta-left", Static).render())
        assert "tok" in meta_left

        # Run /usage, /benchmark, and /compact commands cleanly without crashing
        prompt.value = "/usage"
        await pilot.click("#btn-send")
        await pilot.pause(0.15)

        prompt.value = "/benchmark -m gemini/gemini-2.5-flash,openai/gpt-4.1 Explain CAP"
        await pilot.click("#btn-send")
        await pilot.pause(0.25)

        prompt.value = "/compact"
        await pilot.click("#btn-send")
        await pilot.pause(0.2)

        assert tui_app.db is not None
        assert tui_app.active_session is not None
        msgs = await tui_app.db.list_session_messages(tui_app.active_session.session_id)
        assert any("[Compacted summary" in m.content for m in msgs)
        benchmarks = await tui_app.db.list_benchmark_runs()
        assert len(benchmarks) == 1
