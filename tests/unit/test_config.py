"""Tests for configuration loading and project workspace initialization."""

from __future__ import annotations

from pathlib import Path

from orriven.core.config import (
    PROVIDER_CATALOG,
    apply_initial_setup,
    detect_configured_providers,
    detect_workspace_mode,
    infer_permission_profile,
    init_project_workspace,
    is_llm_ready,
    is_onboarding_needed,
    load_project_config,
    load_settings,
    normalize_model_for_provider,
    reset_setup_state,
    resolve_provider_id,
    save_provider_setup,
)


def test_load_settings_reads_toml_overrides(tmp_path: Path) -> None:
    home = tmp_path / ".orriven"
    home.mkdir()
    (home / "config.toml").write_text(
        '[server]\nport = 8100\n[coordinator]\nautonomy = "guarded"\n'
        '[llm]\nretry_attempts = 2\nretry_base_delay_s = 0.75\n'
        'retry_max_delay_s = 15.0\nrate_limit_cooldown_s = 15.0\n'
        'offline_retry_delay_s = 1.5\n'
        '[llm.architect]\nmodel = "nvidia_nim/test-model"\n'
        'fallback_models = ["openai/gpt-4.1"]\n',
        encoding="utf-8",
    )

    settings = load_settings(home_dir=home)
    assert settings.server.port == 8100
    assert settings.coordinator.autonomy == "guarded"
    assert settings.resolved_db_path == home / "orriven.db"
    assert not hasattr(settings.llm.architect, "fallback_models")
    assert settings.llm.retry_attempts == 0
    assert settings.llm.retry_base_delay_s == 60.0
    assert settings.llm.retry_max_delay_s == 60.0
    assert settings.llm.rate_limit_cooldown_s == 60.0
    assert settings.llm.offline_retry_delay_s == 60.0


def test_init_project_workspace_detects_git_and_snapshot(tmp_path: Path) -> None:
    snapshot_proj = tmp_path / "novel_project"
    snapshot_proj.mkdir()
    assert detect_workspace_mode(snapshot_proj) == "snapshot"

    cfg_snap = init_project_workspace(snapshot_proj, domain="novel_writing")
    assert cfg_snap.workspace_mode == "snapshot"
    assert (snapshot_proj / ".orriven" / "staging").is_dir()
    loaded = load_project_config(snapshot_proj)
    assert loaded is not None
    assert loaded.domain == "novel_writing"

    git_proj = tmp_path / "code_project"
    (git_proj / ".git").mkdir(parents=True)
    cfg_git = init_project_workspace(git_proj, domain="coding")
    assert cfg_git.workspace_mode == "git"
    assert (git_proj / ".orriven" / "worktrees").is_dir()


def test_expanded_provider_catalog_aliases_and_save_setup(
    tmp_path: Path, monkeypatch
) -> None:
    assert resolve_provider_id("nim") == "nvidia_nim"
    assert resolve_provider_id("nvidia-nim") == "nvidia_nim"
    assert resolve_provider_id("nvidia") == "nvidia_nim"
    assert resolve_provider_id("together") == "together_ai"
    assert resolve_provider_id("lmstudio") == "lm_studio"
    assert resolve_provider_id("hosted-vllm") == "vllm"
    assert resolve_provider_id("custom") == "openai_compatible"
    assert "nvidia_nim" in PROVIDER_CATALOG
    assert "groq" in PROVIDER_CATALOG
    assert "deepseek" in PROVIDER_CATALOG

    assert (
        normalize_model_for_provider("nvidia_nim", "meta/llama-3.3-70b-instruct")
        == "nvidia_nim/meta/llama-3.3-70b-instruct"
    )
    assert (
        normalize_model_for_provider("nvidia_nim", "nvidia_nim/meta/llama-3.3-70b-instruct")
        == "nvidia_nim/meta/llama-3.3-70b-instruct"
    )
    assert normalize_model_for_provider("openai_compatible", "qwen2.5") == "openai/qwen2.5"

    home = tmp_path / ".orriven"
    for _env_key in ("NVIDIA_NIM_API_KEY", "NVIDIA_NIM_API_BASE", "LM_STUDIO_API_BASE"):
        monkeypatch.setenv(_env_key, "")
        monkeypatch.delenv(_env_key, raising=False)

    cfg_path = save_provider_setup(
        provider="nim",
        api_key="nvapi-test-key",
        architect_model="meta/llama-3.3-70b-instruct",
        api_base="https://nim.internal.example/v1",
        home_dir=home,
    )
    assert cfg_path.is_file()
    loaded = load_settings(home_dir=home)
    assert loaded.llm.architect.model == "nvidia_nim/meta/llama-3.3-70b-instruct"
    assert loaded.llm.architect.api_base == "https://nim.internal.example/v1"
    assert "nvidia_nim" in detect_configured_providers()
    assert is_llm_ready(loaded)

    # Local no-key providers remain ready cleanly via saved api_base / prefix
    home_local = tmp_path / ".orriven_local"
    save_provider_setup(provider="lmstudio", home_dir=home_local)
    loaded_local = load_settings(home_dir=home_local)
    assert loaded_local.llm.architect.model.startswith("lm_studio/")
    assert loaded_local.llm.architect.api_base == "http://127.0.0.1:1234/v1"
    assert is_llm_ready(loaded_local)


def test_unified_initial_setup_profiles_and_orriven_home(tmp_path: Path, monkeypatch) -> None:
    custom_home = tmp_path / "shared_home"
    monkeypatch.setenv("ORRIVEN_HOME", str(custom_home))
    for _env_key in ("GROQ_API_KEY", "GITHUB_TOKEN"):
        monkeypatch.setenv(_env_key, "")
        monkeypatch.delenv(_env_key, raising=False)

    initial = load_settings()
    assert initial.home_dir == custom_home.resolve()
    assert is_onboarding_needed(initial) is True

    configured = apply_initial_setup(
        source="cli",
        permission_profile="coding",
        provider="groq",
        api_key="gsk-unified-123",
        default_budget_usd=11.0,
        mcp_presets=["context7"],
    )
    assert configured.setup.completed is True
    assert configured.setup.completed_via == "cli"
    assert configured.setup.permission_profile == "coding"
    assert configured.sandbox.allow_pc_access is True
    assert configured.sandbox.allow_pc_exec is False
    assert configured.sandbox.allow_pc_desktop is False
    assert configured.coordinator.autonomy == "guarded"
    assert configured.coordinator.default_budget_usd == 11.0
    assert infer_permission_profile(configured.sandbox) == "coding"
    assert is_onboarding_needed(configured) is False
    assert (custom_home / "mcp.json").is_file()

    reloaded_after_reset = reset_setup_state()
    assert reloaded_after_reset.setup.completed is False


