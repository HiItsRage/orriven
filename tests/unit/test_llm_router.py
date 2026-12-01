"""Tests for role-tiered LLMRouter single-model 1-minute retry and usage tracking."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from orriven.core.config import LLMSettings, TierModelProfile
from orriven.llm.router import (
    LLMFailureInfo,
    LLMMessage,
    LLMResponse,
    LLMRouter,
    LLMUnavailableError,
    TokenUsage,
    classify_llm_error,
    format_retry_step_label,
    llm_retry_scope,
)


async def test_llm_router_never_uses_fallback_and_retries_same_model() -> None:
    calls: list[str] = []

    async def mock_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        calls.append(model)
        if len(calls) < 4:
            raise RuntimeError("429 Too Many Requests: rate limit exceeded")
        return LLMResponse(
            model=model,
            tier="architect",
            content=f"ok:{messages[0]['content']}",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15, cost_usd=0.01),
        )

    # Verify default policy is 1-minute delays with unlimited retries & no fallback_models field
    defaults = LLMSettings()
    assert defaults.retry_attempts == 0
    assert defaults.retry_base_delay_s == 60.0
    assert defaults.retry_max_delay_s == 60.0
    assert defaults.rate_limit_cooldown_s == 60.0
    assert defaults.offline_retry_delay_s == 60.0
    assert not hasattr(defaults.architect, "fallback_models")

    # Legacy fallback_models input must be ignored cleanly
    arch_profile = TierModelProfile.model_validate(
        {"model": "primary/only", "fallback_models": ["backup/never-called"]}
    )
    assert not hasattr(arch_profile, "fallback_models")

    default_router = LLMRouter(settings=defaults)
    assert default_router._compute_wait_s(
        LLMFailureInfo(model="primary/only", kind="rate_limit", retryable=True, message="429")
    ) == pytest.approx(60.0)
    assert default_router._compute_wait_s(
        LLMFailureInfo(model="primary/only", kind="offline", retryable=True, message="timeout")
    ) == pytest.approx(60.0)
    assert default_router._compute_wait_s(
        LLMFailureInfo(model="primary/only", kind="transient", retryable=True, message="502")
    ) == pytest.approx(60.0)

    settings = LLMSettings(
        architect=arch_profile,
        retry_attempts=0,
        retry_base_delay_s=0.01,
        retry_max_delay_s=0.02,
        rate_limit_cooldown_s=0.01,
        offline_retry_delay_s=0.01,
    )
    router = LLMRouter(settings=settings, transport=mock_transport)
    resp = await router.complete([LLMMessage(role="user", content="plan")], tier="architect")

    # Retries only the configured model repeatedly; never switches models
    assert calls == ["primary/only", "primary/only", "primary/only", "primary/only"]
    assert resp.model == "primary/only"
    assert resp.content == "ok:plan"
    assert router.calls_count == 1
    assert router.total_tokens == 15
    assert router.total_cost_usd == pytest.approx(0.01)


async def test_llm_router_raises_non_retryable_and_bounded_or_cancelled_failures() -> None:
    calls: list[str] = []

    async def failing_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        calls.append(model)
        if len(calls) == 1 and model == "auth/bad":
            raise RuntimeError("401 Unauthorized: invalid_api_key")
        raise TimeoutError(f"down: {model}")

    # Auth errors do not sleep-retry
    auth_router = LLMRouter(
        settings=LLMSettings(fast_worker=TierModelProfile(model="auth/bad")),
        transport=failing_transport,
    )
    with pytest.raises(LLMUnavailableError, match="Model 'auth/bad' failed"):
        await auth_router.complete([LLMMessage(role="user", content="hi")], tier="fast_worker")
    assert calls == ["auth/bad"]

    # Bounded retry configuration raises cleanly after configured attempts
    calls.clear()
    bounded_router = LLMRouter(
        settings=LLMSettings(
            fast_worker=TierModelProfile(model="only/model"),
            retry_attempts=1,
            retry_base_delay_s=0.01,
            retry_max_delay_s=0.02,
            offline_retry_delay_s=0.01,
        ),
        transport=failing_transport,
    )
    with pytest.raises(LLMUnavailableError, match="Model 'only/model' failed"):
        await bounded_router.complete([LLMMessage(role="user", content="hi")], tier="fast_worker")
    assert calls == ["only/model", "only/model"]

    # Active cancel predicate stops unlimited 60s retry sleep immediately
    calls.clear()
    stop_flag = False

    async def always_rate_limited(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        nonlocal stop_flag
        calls.append(model)
        stop_flag = True
        raise RuntimeError("429 Too Many Requests")

    cancel_router = LLMRouter(
        settings=LLMSettings(specialist=TierModelProfile(model="nim/model")),
        transport=always_rate_limited,
    )
    with (
        llm_retry_scope(None, should_stop=lambda: stop_flag),
        pytest.raises(LLMUnavailableError, match="Model 'nim/model' failed"),
    ):
        await cancel_router.complete([LLMMessage(role="user", content="hi")], tier="specialist")
    assert calls == ["nim/model"]


def test_llm_router_provider_kwargs_aliases_and_custom_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NVIDIA_NIM_API_KEY", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-alias-secret")
    monkeypatch.setenv("NVIDIA_NIM_API_BASE", "https://nim-edge.local/v1")

    router = LLMRouter(
        settings=LLMSettings(
            architect=TierModelProfile(model="nvidia_nim/meta/llama-3.3-70b-instruct"),
            specialist=TierModelProfile(
                model="openai/my-local-coder",
                api_base="http://127.0.0.1:8080/v1",
                api_key_env="CUSTOM_LOCAL_TOKEN",
            ),
            fast_worker=TierModelProfile(model="lm_studio/local-model"),
        )
    )
    nim_kwargs = router.build_litellm_kwargs(
        model="nvidia_nim/meta/llama-3.3-70b-instruct",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.2,
        max_tokens=1024,
    )
    assert nim_kwargs["api_key"] == "nvapi-alias-secret"
    assert nim_kwargs["api_base"] == "https://nim-edge.local/v1"

    monkeypatch.setenv("CUSTOM_LOCAL_TOKEN", "local-secret")
    custom_kwargs = router.build_litellm_kwargs(
        model="openai/my-local-coder",
        messages=[{"role": "user", "content": "code"}],
        temperature=0.1,
        max_tokens=1024,
    )
    assert custom_kwargs["api_base"] == "http://127.0.0.1:8080/v1"
    assert custom_kwargs["api_key"] == "local-secret"

    lms_kwargs = router.build_litellm_kwargs(
        model="lm_studio/local-model",
        messages=[{"role": "user", "content": "fast"}],
        temperature=0.1,
        max_tokens=512,
    )
    assert lms_kwargs["api_base"] == "http://127.0.0.1:1234/v1"
    assert lms_kwargs["api_key"] == "lm-studio"


def test_classify_llm_error_categories_and_retry_after() -> None:
    rl = classify_llm_error(
        RuntimeError("429 Too Many Requests; Retry-After: 4s"),
        "openai/gpt-4.1",
    )
    assert rl.kind == "rate_limit"
    assert rl.retryable is True
    assert rl.retry_after_s == pytest.approx(4.0)

    off = classify_llm_error(OSError("ConnectionRefusedError: network unreachable"), "local/llama")
    assert off.kind == "offline"
    assert off.retryable is True

    unavail = classify_llm_error(RuntimeError("ModelNotFound: model_not_found"), "x/missing")
    assert unavail.kind == "model_unavailable"
    assert unavail.retryable is False

    overloaded = classify_llm_error(RuntimeError("503 service overloaded"), "x/busy")
    assert overloaded.kind == "model_unavailable"
    assert overloaded.retryable is True

    auth = classify_llm_error(RuntimeError("401 Unauthorized: invalid_api_key"), "x/auth")
    assert auth.kind == "auth"
    assert auth.retryable is False

    quota_403 = classify_llm_error(RuntimeError("403 quota exceeded for requests"), "x/quota")
    assert quota_403.kind == "rate_limit"
    assert quota_403.retryable is True


async def test_llm_router_retry_timer_cooldown_and_recovery() -> None:
    attempts = 0
    retry_events: list[dict[str, Any]] = []

    async def flaky_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("429 rate limit exceeded, retry after 0.05s")
        return LLMResponse(
            model=model,
            tier="specialist",
            content="recovered",
            usage=TokenUsage(prompt_tokens=6, completion_tokens=4, total_tokens=10),
        )

    settings = LLMSettings(
        specialist=TierModelProfile(model="primary/flaky"),
        retry_attempts=2,
        retry_base_delay_s=0.02,
        retry_max_delay_s=0.2,
        rate_limit_cooldown_s=0.02,
    )
    router = LLMRouter(settings=settings, transport=flaky_transport)
    with llm_retry_scope(retry_events.append):
        resp = await router.complete([LLMMessage(role="user", content="ping")], tier="specialist")

    assert resp.content == "recovered"
    assert attempts == 2
    assert any(e.get("type") == "llm_retry" and e.get("kind") == "rate_limit" for e in retry_events)
    assert router.get_resilience_status()["cooldowns"] == []


async def test_llm_router_offline_and_cooldown_resilience_status() -> None:
    async def offline_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        raise ConnectionError("Temporary failure in name resolution")

    settings = LLMSettings(
        architect=TierModelProfile(model="cloud/down"),
        retry_attempts=1,
        retry_base_delay_s=0.01,
        retry_max_delay_s=0.05,
        offline_retry_delay_s=0.01,
        rate_limit_cooldown_s=10.0,
    )
    router = LLMRouter(settings=settings, transport=offline_transport)
    with pytest.raises(LLMUnavailableError) as exc_info:
        await router.complete([LLMMessage(role="user", content="hi")], tier="architect")

    assert exc_info.value.category == "offline"
    status = router.get_resilience_status()
    models_in_cd = {c["model"] for c in status["cooldowns"]}
    assert "cloud/down" in models_in_cd


async def test_evolution_agent_self_naming_and_litellm_kwargs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from orriven.agents.evolution import EvolutionEngine
    from orriven.core.events import EventBus
    from orriven.core.models import TaskNode
    from orriven.db.database import Database

    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-test-only")

    router = LLMRouter(
        LLMSettings(
            architect=TierModelProfile(model="nvidia_nim/nvidia/nemotron-3-ultra-550b-a55b"),
            fast_worker=TierModelProfile(model="nvidia_nim/z-ai/glm-5.3-flash"),
        )
    )
    kw = router.build_litellm_kwargs(
        model="nvidia_nim/nvidia/nemotron-3-ultra-550b-a55b",
        messages=[{"role": "user", "content": "hi"}],
        temperature=0.2,
        max_tokens=100,
    )
    assert kw["num_retries"] == 0

    calls: list[str] = []

    async def self_naming_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        calls.append(model)
        sys_msg = str(messages[0]["content"])
        if "newly created specialist agent" in sys_msg:
            return LLMResponse(
                model=model,
                tier="fast_worker",
                content=json.dumps(
                    {
                        "chosen_name": "Kepler",
                        "identity_statement": "Researches general and special relativity.",
                    }
                ),
            )
        return LLMResponse(
            model=model,
            tier="architect",
            content=json.dumps(
                {
                    "slug_name": "relativity-researcher",
                    "tags": ["physics", "relativity"],
                    "model_tier": "specialist",
                    "system_prompt": "Verify citations and equations carefully.",
                    "operating_rules": ["Cite primary papers."],
                }
            ),
        )

    evo_router = LLMRouter(LLMSettings(), transport=self_naming_transport)
    db = Database(tmp_path / "evo.db")
    await db.initialize()
    try:
        bus = EventBus()
        evo = EvolutionEngine(db=db, llm=evo_router, event_bus=bus)
        node = TaskNode(
            task_run_id="run_single",
            title="Research Special Relativity Fundamentals",
            category="research_analysis",
        )
        bp = await evo.select_or_synthesize(
            task_run_id="run_single",
            node=node,
            domain="research",
            exploration_rate=0.0,
        )
        assert bp.chosen_name == "Kepler"
        assert len(calls) == 2
    finally:
        await db.close()


async def test_llm_router_streaming_forwards_tokens_and_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify LiteLLM stream=True chunks trigger on_token live and aggregate usage."""
    import sys
    from types import SimpleNamespace

    chunks_data = [
        SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="Hello", tool_calls=[]))],
            usage=None,
        ),
        SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content=" world", tool_calls=[]))],
            usage=None,
        ),
        SimpleNamespace(
            choices=[],
            usage=SimpleNamespace(prompt_tokens=11, completion_tokens=4, total_tokens=15),
            _hidden_params={"response_cost": 0.00042},
        ),
    ]

    async def fake_acompletion(**kwargs: Any) -> Any:
        assert kwargs.get("stream") is True

        async def _gen():
            for item in chunks_data:
                yield item

        return _gen()

    fake_litellm = SimpleNamespace(
        suppress_debug_info=True,
        acompletion=fake_acompletion,
        completion_cost=lambda **_: 0.0,
        cost_per_token=lambda **_: (0.0, 0.0),
    )
    monkeypatch.setitem(sys.modules, "litellm", fake_litellm)

    router = LLMRouter(LLMSettings(request_timeout_s=30.0))
    streamed_tokens: list[str] = []
    resp = await router.complete(
        [LLMMessage(role="user", content="hi")],
        tier="architect",
        on_token=lambda tok: streamed_tokens.append(tok),
    )
    assert streamed_tokens == ["Hello", " world"]
    assert resp.content == "Hello world"
    assert resp.usage.prompt_tokens == 11
    assert resp.usage.completion_tokens == 4
    assert resp.usage.total_tokens == 15
    assert resp.usage.cost_usd == pytest.approx(0.00042)


async def test_llm_router_opt_in_cross_tier_failover() -> None:
    """When cross_tier_failover=True, failover advances immediately to healthy backup tier."""
    attempted_models: list[str] = []
    retry_events: list[dict[str, Any]] = []

    async def failover_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        attempted_models.append(model)
        if model == "openai/primary":
            raise RuntimeError("429 Too Many Requests: primary saturated")
        return LLMResponse(
            model=model,
            tier="specialist",
            content="Served from backup tier",
            usage=TokenUsage(prompt_tokens=8, completion_tokens=5, total_tokens=13),
        )

    settings = LLMSettings(
        architect=TierModelProfile(model="openai/primary"),
        specialist=TierModelProfile(model="openai/backup"),
        fast_worker=TierModelProfile(model="openai/fast"),
        cross_tier_failover=True,
        retry_attempts=1,
        rate_limit_cooldown_s=60.0,
    )
    router = LLMRouter(settings, transport=failover_transport)

    async def _rec(evt: dict[str, Any]) -> None:
        retry_events.append(evt)

    with llm_retry_scope(_rec):
        resp = await router.complete(
            [LLMMessage(role="user", content="ping")],
            tier="architect",
        )

    assert resp.model == "openai/backup"
    assert resp.tier == "specialist"
    assert resp.content == "Served from backup tier"
    assert attempted_models == ["openai/primary", "openai/backup"]
    assert any(evt.get("kind") == "failover" for evt in retry_events)


async def test_bad_request_and_billing_errors_fail_fast_without_cooldown() -> None:
    class _StatusErr(RuntimeError):
        def __init__(self, msg: str, status_code: int) -> None:
            super().__init__(msg)
            self.status_code = status_code

    bad_req = classify_llm_error(_StatusErr("Invalid tool schema parameter", 400), "nvidia_nim/x")
    assert bad_req.kind == "transient"
    assert bad_req.retryable is False

    billing = classify_llm_error(_StatusErr("Insufficient credits", 402), "nvidia_nim/x")
    assert billing.kind == "auth"
    assert billing.retryable is False

    calls = 0

    async def fail_400(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        nonlocal calls
        calls += 1
        raise _StatusErr("BadRequestError: unsupported parameter", 400)

    router = LLMRouter(
        LLMSettings(
            architect=TierModelProfile(model="nvidia_nim/x"),
            retry_attempts=0,
            retry_base_delay_s=60.0,
        ),
        transport=fail_400,
    )
    with pytest.raises(LLMUnavailableError):
        await router.complete([LLMMessage(role="user", content="hi")], tier="architect")
    assert calls == 1
    assert router.get_resilience_status()["cooldowns"] == []

    assert (
        format_retry_step_label(
            {
                "kind": "transient",
                "model": "nvidia_nim/x",
                "wait_s": 45.0,
                "attempt": 2,
                "max_attempts": None,
            }
        )
        == "Rate/connection recovery (transient): retrying nvidia_nim/x in 45.0s (attempt 2)"
    )
    assert (
        format_retry_step_label(
            {
                "kind": "rate_limit",
                "model": "nvidia_nim/x",
                "wait_s": 10.0,
                "attempt": 2,
                "max_attempts": 3,
            }
        )
        == "Rate/connection recovery (rate_limit): retrying nvidia_nim/x in 10.0s (2/3)"
    )


