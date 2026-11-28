"""Integration tests for multimodal vision attachments, embedding RAG, and TUI staging."""

from __future__ import annotations

import base64
import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from orriven.cli.tui import OrrivenTUI
from orriven.core.config import OrrivenSettings
from orriven.core.models import ChatAttachment
from orriven.db.database import Database
from orriven.db.schema import SCHEMA_VERSION
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage, coerce_message_text
from orriven.server.app import create_app
from orriven.tools.attachments import retrieve_relevant_attachment_context

TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _make_vision_capture_router(captured: list[dict[str, Any]]) -> LLMRouter:
    """Create a deterministic router recording raw multimodal messages for assertions."""

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = str(messages[0]["content"])
        captured.append({"model": model, "sys": sys_msg, "messages": messages})

        if "Orriven, the executive assistant" in sys_msg:
            user_content = messages[-1]["content"]
            has_img = isinstance(user_content, list) and any(
                isinstance(p, dict) and p.get("type") == "image_url" for p in user_content
            )
            txt = coerce_message_text(user_content)
            reply_payload = {
                "intent": "delegate" if "create file" in txt.lower() else "chat",
                "domain": "coding" if "create file" in txt.lower() else "general",
                "reply": (
                    f"Vision received={has_img}. Matched context length={len(txt)}."
                    if "create file" not in txt.lower()
                    else ""
                ),
            }
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(reply_payload),
                usage=TokenUsage(total_tokens=45, cost_usd=0.0005),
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
                                "title": "Inspect attachment and write summary",
                                "category": "engineering_build",
                                "description": "Create file vision_report.txt with findings",
                                "depends_on": [],
                                "expected_artifacts": ["vision_report.txt"],
                                "acceptance_criteria": ["vision_report.txt created"],
                            }
                        ],
                    }
                ),
                usage=TokenUsage(total_tokens=60, cost_usd=0.001),
            )

        if "Orriven's agent architect" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "slug_name": "vision-builder",
                        "tags": ["vision", "engineering_build"],
                        "operating_rules": ["Read attachments and write concise deliverables."],
                        "model_tier": "specialist",
                        "system_prompt": "Handles multimodal engineering specs cleanly.",
                    }
                ),
                usage=TokenUsage(total_tokens=50, cost_usd=0.0008),
            )

        if "newly created specialist agent" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "chosen_name": "Kestrel",
                        "identity_statement": "Handles multimodal engineering specs.",
                    }
                ),
                usage=TokenUsage(total_tokens=30, cost_usd=0.0005),
            )

        if "Assess your fit before editing files" in coerce_message_text(messages[-1]["content"]):
            return LLMResponse(
                model=model,
                tier="specialist",
                content=json.dumps(
                    {
                        "role_fit_score": 0.96,
                        "epistemic_confidence": 0.94,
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
                        "judge_score": 0.95,
                        "notes": ["vision_report.txt verified"],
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
                        "title": "Vision Spec Delivery",
                        "trigger_pattern": "Inspect visual attachment and write deliverable",
                        "steps": ["Inspect attachment", "Write deliverable", "Submit work"],
                        "pitfalls_to_avoid": [],
                        "verification_checks": ["vision_report.txt exists"],
                    }
                ),
                usage=TokenUsage(total_tokens=25, cost_usd=0.0002),
            )

        tool_msg_count = sum(1 for m in messages if m.get("role") == "tool")
        if tool_msg_count == 0:
            return LLMResponse(
                model=model,
                tier="specialist",
                content="Writing vision report.",
                raw_tool_calls=[
                    {
                        "id": "call_write",
                        "name": "write_file",
                        "arguments": {
                            "path": "vision_report.txt",
                            "content": "Verified visual + doc attachment\n",
                        },
                    }
                ],
                usage=TokenUsage(total_tokens=30, cost_usd=0.0004),
            )

        return LLMResponse(
            model=model,
            tier="specialist",
            content="Submitting completed work.",
            raw_tool_calls=[
                {
                    "id": "call_submit",
                    "name": "submit_work",
                    "arguments": {
                        "summary": "Created vision_report.txt from attachment.",
                        "verification_claims": ["vision_report.txt written"],
                    },
                }
            ],
            usage=TokenUsage(total_tokens=25, cost_usd=0.0003),
        )

    return LLMRouter(transport=transport)


def test_session_attachments_multimodal_serving_and_persistence(tmp_path: Path) -> None:
    proj = tmp_path / "vision_proj"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    captured: list[dict[str, Any]] = []
    router = _make_vision_capture_router(captured)

    app = create_app(settings=settings, web_dist_dir=tmp_path / "no_dist", llm_router=router)
    with TestClient(app) as client:
        ses = client.post(
            "/api/sessions",
            json={"title": "Vision Check", "source_type": "local", "local_path": str(proj)},
        ).json()
        sid = ses["session_id"]

        large_doc = (
            ("# Intro\nGeneral background noise paragraph.\n\n" * 60)
            + "# Telemetry Anomaly\nSensor 7B spiked to 994 kPa due to valve flutter.\n\n"
            + ("# Appendix\nBoilerplate checksum tables and logs.\n\n" * 60)
        )
        doc_b64 = base64.b64encode(large_doc.encode("utf-8")).decode("ascii")

        resp = client.post(
            f"/api/sessions/{sid}/message",
            json={
                "content": "What caused Sensor 7B anomaly in this screenshot and log?",
                "mode": "chat",
                "attachments": [
                    {
                        "name": "panel.png",
                        "mime_type": "image/png",
                        "data_url": f"data:image/png;base64,{TINY_PNG_B64}",
                    },
                    {
                        "name": "telemetry.md",
                        "mime_type": "text/markdown",
                        "data_base64": doc_b64,
                    },
                ],
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["mode"] == "chat"
        assert "Vision received=True" in body["reply"]

        # Verify triage received OpenAI/LiteLLM image_url multimodal blocks and semantic excerpt
        assert len(captured) >= 1
        first_user_msg = captured[0]["messages"][-1]["content"]
        assert isinstance(first_user_msg, list)
        assert first_user_msg[0]["type"] == "text"
        assert "Sensor 7B spiked to 994 kPa" in first_user_msg[0]["text"]
        assert first_user_msg[1]["type"] == "image_url"
        assert first_user_msg[1]["image_url"]["url"].startswith("data:image/png;base64,")

        # Verify session history persisted attachments and attachment download endpoint works
        detail = client.get(f"/api/sessions/{sid}").json()
        user_msgs = [m for m in detail["messages"] if m["role"] == "user"]
        assert len(user_msgs) == 1
        atts = user_msgs[0]["attachments"]
        assert len(atts) == 2
        assert atts[0]["kind"] == "image"
        assert atts[1]["kind"] == "text"

        img_resp = client.get(atts[0]["url"])
        assert img_resp.status_code == 200
        assert img_resp.content == base64.b64decode(TINY_PNG_B64)

        # Path traversal attempt fails cleanly
        bad_resp = client.get(f"/api/sessions/{sid}/attachments/..%2F..%2Fsecret")
        assert bad_resp.status_code == 404


def test_session_attachments_propagate_to_delegated_agents_stream(tmp_path: Path) -> None:
    proj = tmp_path / "delegate_vision_proj"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    captured: list[dict[str, Any]] = []
    router = _make_vision_capture_router(captured)

    app = create_app(settings=settings, web_dist_dir=tmp_path / "no_dist", llm_router=router)
    with TestClient(app) as client:
        ses = client.post(
            "/api/sessions",
            json={"title": "Delegate Vision", "source_type": "local", "local_path": str(proj)},
        ).json()
        sid = ses["session_id"]

        with client.stream(
            "POST",
            f"/api/sessions/{sid}/message/stream",
            json={
                "content": "Create file from screenshot spec",
                "mode": "task",
                "attachments": [
                    {
                        "name": "spec.png",
                        "mime_type": "image/png",
                        "data_url": f"data:image/png;base64,{TINY_PNG_B64}",
                    }
                ],
            },
        ) as stream_resp:
            assert stream_resp.status_code == 200
            events = [json.loads(line) for line in stream_resp.iter_lines() if line.strip()]

        assert any(
            e["type"] == "user_saved" and len(e["message"]["attachments"]) == 1
            for e in events
        )
        done_evt = next(e for e in events if e["type"] == "done")
        assert done_evt["mode"] == "started"
        run_id = done_evt["task_run_id"]
        assert run_id

        deadline = time.monotonic() + 8.0
        final_status = ""
        while time.monotonic() < deadline:
            run_resp = client.get(f"/api/runs/{run_id}")
            if run_resp.status_code == 200:
                final_status = run_resp.json()["run"]["status"]
                if final_status in ("completed", "failed", "budget_exceeded", "cancelled"):
                    break
            time.sleep(0.05)

        assert final_status == "completed"
        assert (proj / "vision_report.txt").exists()

    # Verify specialist execution step also received the multimodal image block
    assert any(
        "Handles multimodal engineering specs cleanly." in call["sys"]
        and isinstance(call["messages"][-1]["content"], list)
        and any(p.get("type") == "image_url" for p in call["messages"][-1]["content"])
        for call in captured
    )


@pytest.mark.asyncio
async def test_embedding_rag_uses_configured_embedding_model_and_db_v6_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Verify v5 SQLite database migrates cleanly to v6 with attachments_json
    db_path = tmp_path / "legacy_v5.db"
    raw_conn = sqlite3.connect(db_path)
    raw_conn.executescript(
        """
        CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
        INSERT INTO schema_migrations (version, applied_at) VALUES (5, '2026-01-01T00:00:00Z');
        CREATE TABLE sessions (
            session_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            source_type TEXT NOT NULL,
            project_root TEXT NOT NULL,
            focus_file TEXT,
            github_url TEXT,
            github_branch TEXT,
            autonomy TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE session_messages (
            message_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            task_run_id TEXT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    raw_conn.commit()
    raw_conn.close()

    db = Database(db_path)
    await db.initialize()
    assert await db.current_schema_version() == SCHEMA_VERSION == 11
    await db.close()

    # 2. Verify configured embedding_model in Settings is called during attachment chunk RAG
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-embed")
    router = LLMRouter()
    router.settings.embedding_model = "openai/text-embedding-3-small"

    embed_calls: list[dict[str, Any]] = []

    async def fake_aembedding(**kwargs: Any) -> Any:
        embed_calls.append(kwargs)
        txt = str(kwargs["input"][0])
        vec = [1.0, 0.0] if ("quasar" in txt.lower() or "orbit" in txt.lower()) else [0.0, 1.0]
        return SimpleNamespace(data=[{"embedding": vec}])

    monkeypatch.setattr("litellm.aembedding", fake_aembedding)

    proj = tmp_path / "rag_proj"
    proj.mkdir()
    att_dir = proj / ".orriven" / "attachments"
    att_dir.mkdir(parents=True)
    doc_path = att_dir / "att_rag_notes.txt"
    long_text = (
        ("Padding notes on UI colors and margins.\n" * 90)
        + "\nQuasar orbit synchronization uses quaternion slew limits.\n"
        + ("More unrelated footer logs.\n" * 90)
    )
    doc_path.write_text(long_text, encoding="utf-8")

    att = ChatAttachment(
        attachment_id="att_rag",
        name="notes.txt",
        mime_type="text/plain",
        kind="text",
        size_bytes=len(long_text),
        rel_path=".orriven/attachments/att_rag_notes.txt",
    )
    ctx, imgs = await retrieve_relevant_attachment_context(
        query="Explain quasar orbit synchronization",
        attachments=[att],
        project_root=proj,
        llm=router,
        inline_char_limit=200,
    )
    assert imgs == []
    assert any(c["model"] == "openai/text-embedding-3-small" for c in embed_calls)
    assert "quaternion slew limits" in ctx
    assert "openai/text-embedding-3-small" in ctx


@pytest.mark.asyncio
async def test_cli_tui_attach_and_inline_at_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / ".orriven"
    proj = tmp_path / "cli_attach_proj"
    proj.mkdir()
    sample_txt = proj / "brief.md"
    sample_txt.write_text("Project brief: laser interferometry calibration.", encoding="utf-8")
    shot_png = proj / "shot.png"
    shot_png.write_bytes(base64.b64decode(TINY_PNG_B64))

    monkeypatch.setenv("ORRIVEN_HOME", str(home))
    captured: list[dict[str, Any]] = []
    router = _make_vision_capture_router(captured)

    app = OrrivenTUI(project_root=proj, skip_auto_onboarding=True, llm_router=router)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        inp = app.query_one("#prompt-input")
        inp.focus()  # type: ignore[union-attr]
        inp.value = f"/attach {shot_png.name}"  # type: ignore[attr-defined]
        await pilot.press("enter")
        await pilot.pause()
        assert len(app._pending_attachments) == 1

        inp.value = "Describe @brief.md and the screenshot"  # type: ignore[attr-defined]
        await pilot.press("enter")
        await pilot.pause()

        assert len(app._pending_attachments) == 0
        assert len(captured) >= 1
        user_content = captured[0]["messages"][-1]["content"]
        assert isinstance(user_content, list)
        assert "laser interferometry calibration" in user_content[0]["text"]
        assert user_content[1]["type"] == "image_url"

        assert app.db is not None and app.active_session is not None
        msgs = await app.db.list_session_messages(app.active_session.session_id)
        user_msgs = [m for m in msgs if m.role == "user"]
        assert len(user_msgs) == 1
        assert len(user_msgs[0].attachments) == 2
