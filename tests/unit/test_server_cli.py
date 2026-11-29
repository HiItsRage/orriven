"""Tests for FastAPI endpoints, WebSocket streaming, setup wizard, and CLI commands."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from orriven.cli.main import app as cli_app
from orriven.core.config import OrrivenSettings, load_settings
from orriven.core.events import OrrivenEvent
from orriven.server.app import create_app

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _plain(text: str) -> str:
    """Strip ANSI escape sequences so Rich/Typer assertions stay stable on CI."""
    return _ANSI_ESCAPE_RE.sub("", text)


def _reset_env(monkeypatch, *keys: str) -> None:
    for key in keys:
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key, raising=False)


def test_server_health_and_websocket_stream(tmp_path: Path, monkeypatch) -> None:
    _reset_env(monkeypatch, "NVIDIA_NIM_API_KEY", "NVIDIA_NIM_API_BASE")
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    fastapi_app = create_app(settings=settings, web_dist_dir=tmp_path / "no_dist")

    with TestClient(fastapi_app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["schema_version"] == 11

        prov_resp = client.get("/api/providers")
        assert prov_resp.status_code == 200
        prov_ids = {p["id"] for p in prov_resp.json()["providers"]}
        expected = {"nvidia_nim", "groq", "deepseek", "lm_studio", "vllm", "openai_compatible"}
        assert expected <= prov_ids

        set_resp = client.post(
            "/api/providers/setup",
            json={
                "provider": "nim",
                "api_key": "nvapi-rest-key",
                "architect_model": "meta/llama-3.3-70b-instruct",
            },
        )
        assert set_resp.status_code == 200
        assert set_resp.json()["provider"] == "nvidia_nim"
        assert (
            set_resp.json()["active_llm"]["architect"]["model"]
            == "nvidia_nim/meta/llama-3.3-70b-instruct"
        )

        with client.websocket_connect("/ws/runs/run_demo") as ws:
            event = OrrivenEvent(
                task_run_id="run_demo",
                event_type="log_line",
                source_id="rowan",
                summary="Rowan created src/main.py.",
            )
            asyncio.run(fastapi_app.state.event_bus.publish(event))
            received = ws.receive_json()
            assert received["summary"] == "Rowan created src/main.py."


def test_cli_version_init_setup_and_status(tmp_path: Path, monkeypatch) -> None:
    runner = CliRunner(env={"NO_COLOR": "1", "FORCE_COLOR": "", "TERM": "dumb"})
    fake_home = tmp_path / ".orriven_home"
    _reset_env(monkeypatch, "NVIDIA_NIM_API_KEY", "NVIDIA_NIM_API_BASE", "OLLAMA_API_BASE")
    monkeypatch.setenv("ORRIVEN_HOME_DIR", str(fake_home))
    monkeypatch.setattr("orriven.core.config.Path.home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr("pathlib.Path.home", staticmethod(lambda: tmp_path))

    ver = runner.invoke(cli_app, ["--version"])
    assert ver.exit_code == 0
    assert "orriven" in _plain(ver.stdout)

    help_root = runner.invoke(cli_app, ["help"])
    assert help_root.exit_code == 0
    assert "orriven" in _plain(help_root.stdout)

    help_run = runner.invoke(cli_app, ["help", "run"])
    assert help_run.exit_code == 0
    assert "--sandbox" in _plain(help_run.stdout)

    setup_res = runner.invoke(cli_app, ["setup", "--provider", "ollama"])
    assert setup_res.exit_code == 0
    assert (tmp_path / ".orriven" / "config.toml").is_file()
    loaded = load_settings()
    assert loaded.llm.architect.model.startswith("ollama/")

    nim_setup = runner.invoke(
        cli_app,
        ["setup", "--provider", "nvidia_nim", "--api-key", "nvapi-cli-test"],
    )
    assert nim_setup.exit_code == 0
    assert "NVIDIA NIM" in _plain(nim_setup.stdout)
    loaded_nim = load_settings()
    assert loaded_nim.llm.architect.model.startswith("nvidia_nim/")

    prov_cmd = runner.invoke(cli_app, ["providers"])
    assert prov_cmd.exit_code == 0
    prov_out = _plain(prov_cmd.stdout)
    assert "nvidia_nim" in prov_out
    assert "groq" in prov_out

    status_res = runner.invoke(cli_app, ["status"])
    assert status_res.exit_code == 0
    assert "Orriven Status" in _plain(status_res.stdout)

    proj = tmp_path / "demo"
    proj.mkdir()
    init_res = runner.invoke(cli_app, ["init", str(proj), "--domain", "coding"])
    assert init_res.exit_code == 0
    assert "snapshot" in _plain(init_res.stdout)

    changes_res = runner.invoke(cli_app, ["changes", "list"])
    assert changes_res.exit_code == 0


def test_settings_endpoints_persist_and_mask_keys(tmp_path: Path, monkeypatch) -> None:
    _reset_env(monkeypatch, "GROQ_API_KEY", "NVIDIA_NIM_API_KEY", "NVIDIA_NIM_API_BASE")

    home_dir = tmp_path / ".orriven"
    settings = OrrivenSettings(home_dir=home_dir)
    fastapi_app = create_app(settings=settings, web_dist_dir=tmp_path / "no_dist")

    with TestClient(fastapi_app) as client:
        init_get = client.get("/api/settings")
        assert init_get.status_code == 200
        assert init_get.json()["sandbox"]["mode"] == "local"

        # Store a valid key and confirm raw secret never leaves the server unmasked.
        raw_secret = "gsk-very-secret-groq-token-123456"
        key_save = client.post(
            "/api/settings/keys",
            json={"env_var": "GROQ_API_KEY", "value": raw_secret},
        )
        assert key_save.status_code == 200
        key_body = key_save.json()
        assert key_body["status"] == "saved"
        assert key_body["configured"] is True
        assert raw_secret not in str(key_body)
        assert "groq" in key_body["configured_providers"]

        # Reject non-vault environment keys.
        bad_key = client.post(
            "/api/settings/keys",
            json={"env_var": "PATH", "value": "/malicious"},
        )
        assert bad_key.status_code == 400

        # Configure provider + update permissions & coordinator defaults.
        setup_resp = client.post(
            "/api/providers/setup",
            json={
                "provider": "nvidia_nim",
                "api_key": "nvapi-secret-value-987654",
            },
        )
        assert setup_resp.status_code == 200

        patch_resp = client.patch(
            "/api/settings",
            json={
                "sandbox": {
                    "mode": "local",
                    "allow_pc_desktop": False,
                    "browser_engine": "mozilla",
                    "command_timeout_s": 90,
                },
                "coordinator": {
                    "autonomy": "copilot",
                    "default_budget_usd": 12.5,
                    "max_total_nodes": 42,
                },
            },
        )
        assert patch_resp.status_code == 200
        patched = patch_resp.json()
        assert patched["sandbox"]["allow_pc_desktop"] is False
        assert patched["sandbox"]["browser_engine"] == "mozilla"
        assert patched["sandbox"]["command_timeout_s"] == 90
        assert patched["coordinator"]["autonomy"] == "copilot"
        assert patched["coordinator"]["default_budget_usd"] == 12.5
        assert patched["coordinator"]["max_total_nodes"] == 42
        # Saving settings preserved the active NIM LLM tier profile in config.toml.
        assert patched["llm"]["architect"]["model"].startswith("nvidia_nim/")
        assert raw_secret not in str(patched)
        assert "nvapi-secret-value-987654" not in str(patched)

        groq_row = next(k for k in patched["api_keys"] if k["env_var"] == "GROQ_API_KEY")
        assert groq_row["configured"] is True
        assert groq_row["masked"] is not None
        assert groq_row["masked"].endswith("3456")

        # Reloading from disk reflects all saved settings.
        reloaded = load_settings(home_dir)
        assert reloaded.sandbox.allow_pc_desktop is False
        assert reloaded.sandbox.browser_engine == "mozilla"
        assert reloaded.coordinator.autonomy == "copilot"
        assert reloaded.coordinator.default_budget_usd == 12.5
        assert reloaded.llm.architect.model.startswith("nvidia_nim/")

        # Clearing a stored key removes it cleanly.
        clear_resp = client.post(
            "/api/settings/keys",
            json={"env_var": "GROQ_API_KEY", "value": ""},
        )
        assert clear_resp.status_code == 200
        assert clear_resp.json()["status"] == "cleared"
        assert clear_resp.json()["configured"] is False
        assert "GROQ_API_KEY" not in (home_dir / ".env").read_text(encoding="utf-8")


def test_provider_model_discovery_and_endpoints(tmp_path: Path, monkeypatch) -> None:
    import httpx

    from orriven.llm.models import discover_provider_models

    _reset_env(monkeypatch, "NVIDIA_NIM_API_BASE")
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-live")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-mock-live")

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "integrate.api.nvidia.com/v1/models" in url:
            assert request.headers.get("authorization") == "Bearer nvapi-mock-live"
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "meta/llama-3.3-70b-instruct"},
                        {"id": "nvidia/nv-embedqa-e5-v5"},
                    ]
                },
            )
        if "generativelanguage.googleapis.com/v1beta/models" in url:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-pro",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/text-embedding-004",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        if ":11434/api/tags" in url:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "qwen2.5-coder:14b"},
                        {"name": "nomic-embed-text:latest"},
                    ]
                },
            )
        raise httpx.ConnectError("closed local port", request=request)

    mock_transport = httpx.MockTransport(_mock_handler)
    discovered = asyncio.run(discover_provider_models(transport=mock_transport))
    by_id = {m["id"]: m for m in discovered["models"]}

    assert "nvidia_nim/meta/llama-3.3-70b-instruct" in by_id
    assert by_id["nvidia_nim/meta/llama-3.3-70b-instruct"]["kind"] == "chat"
    assert by_id["nvidia_nim/meta/llama-3.3-70b-instruct"]["source"] == "live"
    assert by_id["nvidia_nim/nvidia/nv-embedqa-e5-v5"]["kind"] == "embedding"
    assert by_id["gemini/gemini-2.5-pro"]["kind"] == "chat"
    assert by_id["gemini/text-embedding-004"]["kind"] == "embedding"
    assert by_id["ollama/qwen2.5-coder:14b"]["kind"] == "chat"
    assert by_id["ollama/nomic-embed-text:latest"]["kind"] == "embedding"

    # Verify strict live-only default excludes presets while opt-in fallback still works.
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    fastapi_app = create_app(settings=settings, web_dist_dir=tmp_path / "no_dist")
    with TestClient(fastapi_app) as client:
        strict_resp = client.post("/api/providers/models", json={"provider": "perplexity"})
        assert strict_resp.status_code == 200
        assert strict_resp.json()["models"] == []

        opt_resp = client.post(
            "/api/providers/models", json={"provider": "perplexity", "live_only": False}
        )
        assert opt_resp.status_code == 200
        ids = {m["id"] for m in opt_resp.json()["models"]}
        assert "perplexity/sonar-pro" in ids

        # Also test verify_working filters out timed-out or broken chat models
        async def _verify_transport_handler(request: httpx.Request) -> httpx.Response:
            if str(request.url).endswith("/models"):
                return httpx.Response(
                    200,
                    json={"data": [{"id": "fast-ok"}, {"id": "slow-dead"}]},
                )
            body = json.loads(request.content.decode("utf-8"))
            if body.get("model") == "fast-ok":
                return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
            raise httpx.ReadTimeout("timed out", request=request)

        # Swap transport directly on discover_provider_models
        monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-live")
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        verified = asyncio.run(
            discover_provider_models(
                provider="nvidia_nim",
                transport=httpx.MockTransport(_verify_transport_handler),
                verify_working=True,
            )
        )
        assert [m["id"] for m in verified["models"]] == ["nvidia_nim/fast-ok"]
        assert verified["models"][0]["latency_ms"] is not None


def test_settings_defaults_mcp_toggle_and_memory_embedding_wiring(
    tmp_path: Path, monkeypatch
) -> None:
    import json

    from orriven.core.config import LLMSettings
    from orriven.core.events import EventBus
    from orriven.db.database import Database
    from orriven.llm.router import LLMRouter
    from orriven.memory.engine import MemoryManager
    from orriven.memory.models import MicroTaskRecipe

    _reset_env(monkeypatch, "OPENAI_API_KEY", "OPENAI_API_BASE")
    home_dir = tmp_path / ".orriven"
    settings = OrrivenSettings(home_dir=home_dir)
    fastapi_app = create_app(
        settings=settings,
        web_dist_dir=tmp_path / "no_dist",
        default_project_root=tmp_path / "proj",
    )

    with TestClient(fastapi_app) as client:
        # 1. Updating coordinator.autonomy applies cleanly to newly created sessions + health.
        patch_coord = client.patch(
            "/api/settings",
            json={"coordinator": {"autonomy": "copilot"}},
        )
        assert patch_coord.status_code == 200
        assert client.get("/api/health").json()["default_autonomy"] == "copilot"

        created_session = client.post("/api/sessions", json={"title": "Inherited Autonomy"})
        assert created_session.status_code == 200
        assert created_session.json()["autonomy"] == "copilot"

        # 2. MCP toggle preserves secret headers/env while flipping disabled cleanly.
        add_mcp = client.post(
            "/api/mcp/servers",
            json={
                "name": "linear",
                "preset": "linear",
                "headers": {"Authorization": "Bearer secret-linear-tok"},
            },
        )
        assert add_mcp.status_code == 200

        toggled = client.patch("/api/mcp/servers/linear", json={"disabled": True})
        assert toggled.status_code == 200
        assert toggled.json()["disabled"] is True

        listed = client.get("/api/mcp").json()["servers"]
        lin = next(s for s in listed if s["name"] == "linear")
        assert lin["disabled"] is True
        raw_mcp = json.loads((home_dir / "mcp.json").read_text(encoding="utf-8"))
        assert (
            raw_mcp["mcpServers"]["linear"]["headers"]["Authorization"]
            == "Bearer secret-linear-tok"
        )

        deleted = client.delete("/api/mcp/servers/linear")
        assert deleted.status_code == 200
        assert deleted.json()["status"] == "deleted"
        assert all(s["name"] != "linear" for s in client.get("/api/mcp").json()["servers"])

    # 3. MemoryManager uses configured embedding_model and handles dimension switches safely.
    async def _verify_memory_embedding() -> None:
        import types

        monkeypatch.setenv("OPENAI_API_KEY", "sk-embed-test")
        seen_models: list[str] = []

        async def _fake_aembedding(**kwargs):
            seen_models.append(kwargs["model"])
            return types.SimpleNamespace(data=[{"embedding": [0.5, 0.5, 0.5, 0.5]}])

        import litellm

        monkeypatch.setattr(litellm, "aembedding", _fake_aembedding)

        db = Database(home_dir / "mem_test.db")
        await db.initialize()
        try:
            llm = LLMRouter(LLMSettings(embedding_model="openai/text-embedding-3-large"))
            mgr = MemoryManager(db=db, llm=llm, event_bus=EventBus())
            recipe = MicroTaskRecipe(
                domain="coding",
                category="engineering_build",
                title="FastAPI health endpoint",
                trigger_pattern="create health endpoint",
                steps=["Add route"],
                confidence=0.9,
            )
            await db.upsert_recipe(recipe)
            # Legacy 64-d embedding stored prior to switching embedding_model
            await db.upsert_recipe_embedding(recipe.recipe_id, [0.1] * 64)
            recalled = await mgr.recall(goal="Build FastAPI health endpoint", domain="coding")
            assert seen_models and seen_models[0] == "openai/text-embedding-3-large"
            assert any(r.recipe_id == recipe.recipe_id for r in recalled.recipes)
        finally:
            await db.close()

    asyncio.run(_verify_memory_embedding())


def test_unified_cli_and_web_onboarding_sync(tmp_path: Path, monkeypatch) -> None:
    """Completing onboarding on either CLI or Web syncs single config so setup never repeats."""
    runner = CliRunner(env={"NO_COLOR": "1", "FORCE_COLOR": "", "TERM": "dumb"})

    # Flow 1: Already-running Web server sees CLI onboarding immediately without restart.
    cli_home = tmp_path / "cli_first_home"
    _reset_env(monkeypatch, "GROQ_API_KEY", "NVIDIA_NIM_API_KEY", "GITHUB_TOKEN", "ORRIVEN_HOME")
    monkeypatch.setenv("ORRIVEN_HOME", str(cli_home))

    server_before = create_app(
        settings=OrrivenSettings(home_dir=cli_home),
        web_dist_dir=tmp_path / "no_dist",
        default_project_root=tmp_path / "proj",
    )
    with TestClient(server_before) as client:
        assert client.get("/api/health").json()["needs_onboarding"] is True
        assert client.get("/api/setup").json()["completed"] is False

        cli_res = runner.invoke(
            cli_app,
            [
                "setup",
                "--profile",
                "coding",
                "--provider",
                "groq",
                "--api-key",
                "gsk-cli-shared-999",
                "--budget",
                "8.5",
                "--mcp",
                "context7",
            ],
        )
        assert cli_res.exit_code == 0

        # Same running server automatically detects CLI changes on disk.
        health_after = client.get("/api/health").json()
        assert health_after["needs_onboarding"] is False
        assert health_after["setup"]["completed_via"] == "cli"
        assert health_after["setup"]["permission_profile"] == "coding"
        assert "groq" in health_after["configured_providers"]

        settings_after = client.get("/api/settings").json()
        assert settings_after["sandbox"]["allow_pc_exec"] is False
        assert settings_after["coordinator"]["autonomy"] == "guarded"
        assert settings_after["coordinator"]["default_budget_usd"] == 8.5
        assert any(s["name"] == "context7" for s in client.get("/api/mcp").json()["servers"])

        # CLI `onboard` sees Web/CLI shared completion and supports `keep`.
        onboard_keep = runner.invoke(cli_app, ["onboard"], input="keep\n")
        assert onboard_keep.exit_code == 0
        assert "Existing setup detected" in onboard_keep.stdout

    # Flow 2: Web Setup Wizard (`POST /api/setup`) satisfies CLI without duplicate setup.
    web_home = tmp_path / "web_first_home"
    _reset_env(monkeypatch, "GROQ_API_KEY", "NVIDIA_NIM_API_KEY", "GITHUB_TOKEN", "ORRIVEN_HOME")
    monkeypatch.setenv("ORRIVEN_HOME", str(web_home))

    web_app = create_app(
        settings=OrrivenSettings(home_dir=web_home),
        web_dist_dir=tmp_path / "no_dist",
        default_project_root=tmp_path / "proj",
    )
    with TestClient(web_app) as client:
        assert client.get("/api/setup").json()["needs_onboarding"] is True
        web_setup = client.post(
            "/api/setup",
            json={
                "acknowledged_risk": True,
                "permission_profile": "strict",
                "provider": "nvidia_nim",
                "api_key": "nvapi-web-shared-777",
                "default_budget_usd": 14.0,
                "mcp_presets": ["playwright"],
                "github_token": "ghp_shared_web_token",
            },
        )
        assert web_setup.status_code == 200
        body = web_setup.json()
        assert body["setup"]["completed"] is True
        assert body["setup"]["completed_via"] == "web"
        assert body["setup"]["needs_onboarding"] is False
        assert body["settings"]["sandbox"]["mode"] == "docker"
        assert "gsk-cli-shared-999" not in str(body)
        assert "nvapi-web-shared-777" not in str(body)

    status_cli = runner.invoke(cli_app, ["status"])
    assert status_cli.exit_code == 0
    assert "via web" in status_cli.stdout
    assert "strict" in status_cli.stdout
    assert "nvidia_nim" in status_cli.stdout

    # Running `orriven onboard` in terminal detects existing Web setup cleanly.
    cli_check = runner.invoke(cli_app, ["onboard"], input="keep\n")
    assert cli_check.exit_code == 0
    assert "configured via web" in cli_check.stdout
    assert "Keeping existing setup" in cli_check.stdout

    # Flow 3: Interactive OpenClaw-style CLI wizard completes full onboarding end-to-end.
    interactive_home = tmp_path / "interactive_cli_home"
    _reset_env(monkeypatch, "GROQ_API_KEY", "NVIDIA_NIM_API_KEY", "GITHUB_TOKEN", "ORRIVEN_HOME")
    monkeypatch.setenv("ORRIVEN_HOME", str(interactive_home))
    interactive_stdin = "\n".join(
        [
            "y",        # Acknowledge security briefing
            "quickstart",
            "coding",   # Permission profile
            "ollama",   # Local provider
            "",         # Accept default Ollama API base
            "n",        # Skip extra MCP/GitHub prompt
            "n",        # Do not launch browser from CLI test
        ]
    ) + "\n"
    wizard_res = runner.invoke(cli_app, ["setup"], input=interactive_stdin)
    assert wizard_res.exit_code == 0
    assert "Saved unified setup" in wizard_res.stdout
    loaded_interactive = load_settings(interactive_home)
    assert loaded_interactive.setup.completed is True
    assert loaded_interactive.setup.completed_via == "cli"
    assert loaded_interactive.setup.permission_profile == "coding"
    assert loaded_interactive.sandbox.allow_pc_exec is False
    assert loaded_interactive.llm.architect.model.startswith("ollama/")
