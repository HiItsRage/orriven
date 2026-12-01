"""Role-tiered provider-agnostic LLM router backed by LiteLLM."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import socket
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from orriven.core.config import (
    PROVIDER_CATALOG,
    LLMSettings,
    ModelTier,
    TierModelProfile,
)


class LLMMessage(BaseModel):
    """Single chat message (text or multimodal blocks) passed to an LLM provider."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[dict[str, Any]]
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[dict[str, Any]] | None = None


def coerce_message_text(content: str | list[dict[str, Any]]) -> str:
    """Extract plain text from either a string or multimodal content parts list."""
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict):
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                parts.append(block["text"])
            elif block.get("type") == "image_url":
                parts.append("[image]")
    return "\n".join(parts)


def append_text_to_content(
    content: str | list[dict[str, Any]], suffix: str
) -> str | list[dict[str, Any]]:
    """Safely append text to either a string message or multimodal content parts list."""
    if isinstance(content, str):
        return f"{content}{suffix}"
    updated = [dict(part) for part in content]
    for part in updated:
        if part.get("type") == "text":
            part["text"] = f"{part.get('text', '')}{suffix}"
            return updated
    updated.append({"type": "text", "text": suffix})
    return updated


class TokenUsage(BaseModel):
    """Token and cost usage for one completion call."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0


class LLMResponse(BaseModel):
    """Normalized LLM completion response across cloud and local backends."""

    model: str
    tier: ModelTier
    content: str
    usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: float = 0.0
    raw_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    finish_reason: str | None = None


LLMErrorKind = Literal[
    "rate_limit",
    "model_unavailable",
    "offline",
    "auth",
    "context_limit",
    "transient",
]


@dataclass(frozen=True)
class LLMFailureInfo:
    """Classified LLM failure with retry guidance."""

    model: str
    kind: LLMErrorKind
    retryable: bool
    message: str
    retry_after_s: float | None = None


class LLMUnavailableError(RuntimeError):
    """Raised when a configured tier model fails and cannot recover."""

    def __init__(
        self,
        message: str,
        *,
        category: LLMErrorKind = "transient",
        retry_after_s: float | None = None,
        attempts: int = 1,
        last_error: Exception | None = None,
    ) -> None:
        super().__init__(message)
        self.category = category
        self.retry_after_s = retry_after_s
        self.attempts = attempts
        self.last_error = last_error


_RETRY_AFTER_RE = re.compile(
    r"retry[-_\s]*(?:after|in)?\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(ms|s|sec|seconds|m)?",
    re.IGNORECASE,
)


def classify_llm_error(exc: Exception, model: str = "") -> LLMFailureInfo:
    """Classify an exception from LiteLLM / transport into rate-limit, offline, or outage."""
    msg = str(exc) or exc.__class__.__name__
    lower = msg.lower()
    cls_name = exc.__class__.__name__.lower()
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        resp_obj = getattr(exc, "response", None)
        status_code = getattr(resp_obj, "status_code", None)

    retry_after: float | None = None
    headers = getattr(getattr(exc, "response", None), "headers", None)
    if isinstance(headers, dict):
        raw_ra = headers.get("retry-after") or headers.get("Retry-After")
        if raw_ra is not None:
            with contextlib.suppress(ValueError):
                retry_after = max(0.2, float(raw_ra))
    if retry_after is None:
        m = _RETRY_AFTER_RE.search(msg)
        if m:
            val = float(m.group(1))
            unit = (m.group(2) or "s").lower()
            if unit == "ms":
                val /= 1000.0
            elif unit == "m":
                val *= 60.0
            if 0.05 <= val <= 120.0:
                retry_after = val

    # 1. Context limit exceeded -> caller must compact, sleeping won't fix
    if (
        "contextwindow" in cls_name
        or "context length" in lower
        or "maximum context" in lower
        or "too many tokens" in lower
    ):
        return LLMFailureInfo(
            model=model,
            kind="context_limit",
            retryable=False,
            message=msg,
        )

    # 2. Rate limit / quota throttling (check before 403/auth in case a gateway returns 403 quota)
    if (
        status_code == 429
        or "ratelimit" in cls_name
        or "resourceexhausted" in cls_name
        or "rate limit" in lower
        or "rate_limit" in lower
        or "too many requests" in lower
        or "quota exceeded" in lower
        or "resource exhausted" in lower
        or "tokens per minute" in lower
        or "requests per minute" in lower
    ):
        return LLMFailureInfo(
            model=model,
            kind="rate_limit",
            retryable=True,
            message=msg,
            retry_after_s=retry_after,
        )

    # 3. Authentication / billing / credit issues -> do not sleep-retry
    if (
        status_code in (401, 402, 403)
        or "authentication" in cls_name
        or "invalid api key" in lower
        or "incorrect api key" in lower
        or "unauthorized" in lower
        or "credit balance" in lower
        or "insufficient credits" in lower
        or "payment required" in lower
    ):
        return LLMFailureInfo(
            model=model,
            kind="auth",
            retryable=False,
            message=msg,
        )

    # 3b. Client payload / unsupported parameter errors -> fail fast with real reason
    if (
        status_code in (400, 422)
        or "badrequest" in cls_name
        or "unprocessable" in cls_name
        or "invalid_request_error" in lower
    ):
        return LLMFailureInfo(
            model=model,
            kind="transient",
            retryable=False,
            message=msg,
        )

    # 4. Model missing / retired / provider overloaded
    if (
        status_code in (404, 410, 503, 529)
        or "notfound" in cls_name
        or "serviceunavailable" in cls_name
        or "model_not_found" in lower
        or "does not exist" in lower
        or "model not found" in lower
        or "overloaded" in lower
        or "capacity" in lower
    ):
        return LLMFailureInfo(
            model=model,
            kind="model_unavailable",
            retryable=status_code in (503, 529) or "overloaded" in lower or "capacity" in lower,
            message=msg,
            retry_after_s=retry_after,
        )

    # 5. Offline / DNS / socket / timeout errors
    if (
        isinstance(exc, (ConnectionError, TimeoutError, socket.gaierror, OSError))
        or "apiconnection" in cls_name
        or "timeout" in cls_name
        or "connection" in lower
        or "timed out" in lower
        or "network is unreachable" in lower
        or "getaddrinfo" in lower
        or "name resolution" in lower
        or "econnrefused" in lower
        or "offline" in lower
    ):
        return LLMFailureInfo(
            model=model,
            kind="offline",
            retryable=True,
            message=msg,
            retry_after_s=retry_after,
        )

    return LLMFailureInfo(
        model=model,
        kind="transient",
        retryable=True,
        message=msg,
        retry_after_s=retry_after,
    )


CompletionTransport = Callable[
    [str, list[dict[str, Any]], float, int, list[dict[str, Any]] | None],
    Awaitable[LLMResponse],
]
TokenCallback = Callable[[str], Awaitable[None] | None]
UsageListener = Callable[[LLMResponse, dict[str, Any]], Awaitable[None] | None]
RetryListener = Callable[[dict[str, Any]], Awaitable[None] | None]

_TIER_FAILOVER_ORDER: dict[ModelTier, tuple[ModelTier, ...]] = {
    "architect": ("architect", "specialist", "fast_worker"),
    "specialist": ("specialist", "architect", "fast_worker"),
    "fast_worker": ("fast_worker", "specialist", "architect"),
}

_LLM_USAGE_CTX: ContextVar[dict[str, Any] | None] = ContextVar(
    "orriven_llm_usage_ctx", default=None
)
_LLM_RETRY_CTX: ContextVar[RetryListener | None] = ContextVar(
    "orriven_llm_retry_ctx", default=None
)
_LLM_CANCEL_CTX: ContextVar[Callable[[], bool] | None] = ContextVar(
    "orriven_llm_cancel_ctx", default=None
)


@contextlib.contextmanager
def llm_usage_scope(
    *,
    session_id: str | None = None,
    task_run_id: str | None = None,
    purpose: str | None = None,
) -> Iterator[None]:
    """Attach contextual attribution (session, run, purpose) to nested LLM calls."""
    prev = _LLM_USAGE_CTX.get() or {}
    merged = dict(prev)
    if session_id is not None:
        merged["session_id"] = session_id
    if task_run_id is not None:
        merged["task_run_id"] = task_run_id
    if purpose is not None:
        merged["purpose"] = purpose
    token = _LLM_USAGE_CTX.set(merged)
    try:
        yield
    finally:
        _LLM_USAGE_CTX.reset(token)


@contextlib.contextmanager
def llm_retry_scope(
    listener: RetryListener | None,
    *,
    should_stop: Callable[[], bool] | None = None,
) -> Iterator[None]:
    """Attach a per-call retry countdown listener and optional cancel predicate."""
    token = _LLM_RETRY_CTX.set(listener)
    cancel_token = _LLM_CANCEL_CTX.set(should_stop)
    try:
        yield
    finally:
        _LLM_CANCEL_CTX.reset(cancel_token)
        _LLM_RETRY_CTX.reset(token)


def has_active_retry_scope() -> bool:
    """Return True when a call-scoped llm_retry_scope listener is currently active."""
    return _LLM_RETRY_CTX.get() is not None


def format_retry_step_label(info: dict[str, Any]) -> str:
    """Format a concise live-step status line for an active LLM retry notification."""
    attempt_str = (
        f"{info.get('attempt')}/{info.get('max_attempts')}"
        if info.get("max_attempts")
        else f"attempt {info.get('attempt')}"
    )
    return (
        f"Rate/connection recovery ({info.get('kind')}): "
        f"retrying {info.get('model')} in {info.get('wait_s', 0)}s ({attempt_str})"
    )


class LLMRouter:
    """Routes completion calls by agent tier with fixed-interval retries and usage tracking."""

    def __init__(
        self,
        settings: LLMSettings | None = None,
        transport: CompletionTransport | None = None,
    ) -> None:
        self.settings = settings or LLMSettings()
        self._transport = transport or self._litellm_transport
        self.total_tokens: int = 0
        self.prompt_tokens: int = 0
        self.completion_tokens: int = 0
        self.total_cost_usd: float = 0.0
        self.calls_count: int = 0
        # Per-model aggregated stats for the lifetime of this router instance
        self._per_model: dict[str, dict[str, float | int]] = {}
        self._usage_listeners: list[UsageListener] = []
        self._retry_listeners: list[RetryListener] = []
        self._cooldowns: dict[str, dict[str, Any]] = {}
        self._retry_events: list[dict[str, Any]] = []

    def add_usage_listener(self, listener: UsageListener) -> None:
        """Register a listener notified after every successful LLM completion."""
        if listener not in self._usage_listeners:
            self._usage_listeners.append(listener)

    def add_retry_listener(self, listener: RetryListener) -> None:
        """Register a listener notified on rate-limit, offline, or transient retry waits."""
        if listener not in self._retry_listeners:
            self._retry_listeners.append(listener)

    def profile_for_tier(self, tier: ModelTier) -> TierModelProfile:
        """Return the configured model profile for a logical tier."""
        return getattr(self.settings, tier)

    def record_response_metrics(self, response: LLMResponse, model_name: str = "") -> None:
        """Accumulate in-memory token, cost, and per-model stats from a completion response."""
        p_tok = response.usage.prompt_tokens
        c_tok = response.usage.completion_tokens
        if response.usage.total_tokens <= 0 and (p_tok > 0 or c_tok > 0):
            response.usage.total_tokens = p_tok + c_tok
        t_tok = response.usage.total_tokens
        self.calls_count += 1
        self.prompt_tokens += p_tok
        self.completion_tokens += c_tok
        self.total_tokens += t_tok
        self.total_cost_usd += response.usage.cost_usd
        used_model = response.model or model_name
        bucket = self._per_model.setdefault(
            used_model,
            {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
                "total_latency_ms": 0.0,
            },
        )
        bucket["calls"] = int(bucket["calls"]) + 1
        bucket["prompt_tokens"] = int(bucket["prompt_tokens"]) + p_tok
        bucket["completion_tokens"] = int(bucket["completion_tokens"]) + c_tok
        bucket["total_tokens"] = int(bucket["total_tokens"]) + t_tok
        bucket["cost_usd"] = float(bucket["cost_usd"]) + response.usage.cost_usd
        bucket["total_latency_ms"] = float(bucket["total_latency_ms"]) + response.latency_ms

    def _cooldown_remaining(self, model_name: str) -> float:
        entry = self._cooldowns.get(model_name)
        if entry is None:
            return 0.0
        rem = float(entry.get("until_monotonic", 0.0)) - time.monotonic()
        if rem <= 0:
            self._cooldowns.pop(model_name, None)
            return 0.0
        return rem

    def _is_in_cooldown(self, model_name: str) -> bool:
        return self._cooldown_remaining(model_name) > 0

    def clear_cooldowns(self) -> None:
        """Clear all active provider cooldown entries (e.g. after settings/key updates)."""
        self._cooldowns.clear()

    def _mark_cooldown(self, info: LLMFailureInfo) -> None:
        if not info.retryable:
            return
        base_cd = (
            info.retry_after_s
            if info.retry_after_s is not None
            else (
                self.settings.rate_limit_cooldown_s
                if info.kind in ("rate_limit", "model_unavailable", "auth")
                else max(2.0, self.settings.offline_retry_delay_s)
            )
        )
        prev = self._cooldowns.get(info.model)
        failures = int(prev.get("failures", 0)) + 1 if prev else 1
        duration = max(0.0, min(120.0, base_cd))
        retry_at = datetime.now(UTC) + timedelta(seconds=duration)
        self._cooldowns[info.model] = {
            "model": info.model,
            "kind": info.kind,
            "reason": info.message[:180],
            "failures": failures,
            "until_monotonic": time.monotonic() + duration,
            "retry_at": retry_at.isoformat(),
        }

    async def _emit_retry_event(self, payload: dict[str, Any]) -> None:
        ctx = _LLM_USAGE_CTX.get() or {}
        enriched = dict(payload)
        for key in ("session_id", "task_run_id", "purpose"):
            if ctx.get(key) and key not in enriched:
                enriched[key] = ctx[key]
        self._retry_events = [*self._retry_events[-29:], enriched]
        listeners = list(self._retry_listeners)
        ctx_cb = _LLM_RETRY_CTX.get()
        if ctx_cb is not None and ctx_cb not in listeners:
            listeners.append(ctx_cb)
        for listener in listeners:
            with contextlib.suppress(Exception):
                maybe = listener(enriched)
                if maybe is not None:
                    await maybe

    def get_resilience_status(self) -> dict[str, Any]:
        """Return active circuit-breaker cooldowns (with countdown) & recent retry events."""
        now_m = time.monotonic()
        active: list[dict[str, Any]] = []
        for m, info in list(self._cooldowns.items()):
            rem = float(info.get("until_monotonic", 0.0)) - now_m
            if rem <= 0:
                self._cooldowns.pop(m, None)
                continue
            active.append(
                {
                    "model": m,
                    "kind": info["kind"],
                    "reason": info["reason"],
                    "failures": info["failures"],
                    "remaining_s": round(rem, 1),
                    "retry_at": info["retry_at"],
                }
            )
        return {"cooldowns": active, "recent_events": list(self._retry_events)}

    def _is_cancelled(self) -> bool:
        pred = _LLM_CANCEL_CTX.get()
        if pred is None:
            return False
        with contextlib.suppress(Exception):
            return bool(pred())
        return False

    def _compute_wait_s(self, info: LLMFailureInfo) -> float:
        base = (
            self.settings.offline_retry_delay_s
            if info.kind == "offline"
            else max(self.settings.retry_base_delay_s, self.settings.rate_limit_cooldown_s)
            if info.kind == "rate_limit"
            else self.settings.retry_base_delay_s
        )
        raw_wait = max(base, info.retry_after_s or 0.0)
        return max(0.0, min(self.settings.retry_max_delay_s, raw_wait))

    async def _sleep_with_countdown(
        self,
        *,
        model_name: str,
        tier: ModelTier,
        kind: str,
        wait_s: float,
        next_attempt: int,
        max_attempts: int | None,
        reason: str,
    ) -> bool:
        """Sleep before retrying while emitting coarse countdown notices; False if cancelled."""
        await self._emit_retry_event(
            {
                "type": "llm_retry",
                "tier": tier,
                "model": model_name,
                "kind": kind,
                "attempt": next_attempt,
                "max_attempts": max_attempts,
                "wait_s": round(wait_s, 2),
                "reason": reason[:160],
            }
        )
        remaining = wait_s
        elapsed_since_emit = 0.0
        while remaining > 0:
            if self._is_cancelled():
                return False
            step = min(0.5, remaining)
            await asyncio.sleep(step)
            remaining -= step
            elapsed_since_emit += step
            if wait_s >= 20.0 and elapsed_since_emit >= 15.0 and remaining > 5.0:
                elapsed_since_emit = 0.0
                await self._emit_retry_event(
                    {
                        "type": "llm_retry",
                        "tier": tier,
                        "model": model_name,
                        "kind": kind,
                        "attempt": next_attempt,
                        "max_attempts": max_attempts,
                        "wait_s": round(remaining, 1),
                        "reason": reason[:160],
                    }
                )
        return not self._is_cancelled()

    def _resolve_candidate_tiers(
        self,
        tier: ModelTier,
        *,
        allow_failover: bool | None = None,
        fallback_tiers: Sequence[ModelTier] | None = None,
    ) -> list[tuple[ModelTier, TierModelProfile]]:
        """Return ordered unique-model `(tier, profile)` candidates for completion."""
        if fallback_tiers is not None:
            raw_tiers: list[ModelTier] = [tier, *fallback_tiers]
        elif (
            allow_failover if allow_failover is not None else self.settings.cross_tier_failover
        ):
            raw_tiers = list(_TIER_FAILOVER_ORDER.get(tier, (tier,)))
        else:
            return [(tier, self.profile_for_tier(tier))]

        seen_models: set[str] = set()
        candidates: list[tuple[ModelTier, TierModelProfile]] = []
        for cand_tier in raw_tiers:
            prof = self.profile_for_tier(cand_tier)
            if prof.model in seen_models:
                continue
            seen_models.add(prof.model)
            candidates.append((cand_tier, prof))
        return candidates or [(tier, self.profile_for_tier(tier))]

    async def _invoke_usage_listeners(self, response: LLMResponse) -> None:
        ctx = dict(_LLM_USAGE_CTX.get() or {})
        for listener in list(self._usage_listeners):
            with contextlib.suppress(Exception):
                maybe = listener(response, ctx)
                if maybe is not None:
                    await maybe

    async def _attempt_candidate(
        self,
        *,
        tier: ModelTier,
        profile: TierModelProfile,
        payload: list[dict[str, Any]],
        resolved_temp: float,
        resolved_max: int,
        tools: list[dict[str, Any]] | None,
        on_token: TokenCallback | None,
        max_attempts: int | None,
        allow_cooldown_wait: bool,
        allow_retry_sleep: bool,
    ) -> tuple[LLMResponse | None, Exception | None, LLMFailureInfo | None, int, bool]:
        """Try one tier/model candidate; return `(response, err, info, attempts, streamed)`."""
        model_name = profile.model
        attempt = 0
        last_error: Exception | None = None
        last_info: LLMFailureInfo | None = None
        use_streaming = (
            on_token is not None and self._transport == self._litellm_transport
        )
        emitted_any = False

        while True:
            if self._is_cancelled():
                raise LLMUnavailableError(
                    f"Cancelled while waiting for tier '{tier}' model '{model_name}'",
                    category=last_info.kind if last_info else "transient",
                    retry_after_s=None,
                    attempts=max(1, attempt),
                    last_error=last_error,
                ) from last_error

            if attempt == 0:
                cd_rem = min(
                    self._cooldown_remaining(model_name), self.settings.retry_max_delay_s
                )
                if cd_rem > 0.05:
                    cd_info = self._cooldowns.get(model_name) or {}
                    if not allow_cooldown_wait:
                        cd_kind_raw = str(cd_info.get("kind") or "rate_limit")
                        kind_map: dict[str, LLMErrorKind] = {
                            "rate_limit": "rate_limit",
                            "offline": "offline",
                            "model_unavailable": "model_unavailable",
                            "auth": "auth",
                            "context_limit": "context_limit",
                            "transient": "transient",
                        }
                        last_info = LLMFailureInfo(
                            model=model_name,
                            kind=kind_map.get(cd_kind_raw, "transient"),
                            retryable=True,
                            message=str(cd_info.get("reason") or "Active provider cooldown"),
                            retry_after_s=cd_rem,
                        )
                        return None, last_error, last_info, attempt, emitted_any
                    ok = await self._sleep_with_countdown(
                        model_name=model_name,
                        tier=tier,
                        kind=str(cd_info.get("kind") or "rate_limit"),
                        wait_s=cd_rem,
                        next_attempt=1,
                        max_attempts=max_attempts,
                        reason=str(cd_info.get("reason") or "Active provider cooldown"),
                    )
                    if not ok:
                        raise LLMUnavailableError(
                            f"Cancelled during cooldown for tier '{tier}' model '{model_name}'",
                            category=last_info.kind if last_info else "rate_limit",
                            retry_after_s=None,
                            attempts=1,
                            last_error=last_error,
                        ) from last_error

            attempt += 1
            try:
                started = time.perf_counter()
                if use_streaming:
                    response, streamed_now = await self._litellm_streaming_transport(
                        model_name,
                        payload,
                        resolved_temp,
                        resolved_max,
                        tools,
                        on_token=on_token,
                    )
                    emitted_any = emitted_any or streamed_now
                else:
                    response = await self._transport(
                        model_name, payload, resolved_temp, resolved_max, tools
                    )
                if response.latency_ms <= 0:
                    response.latency_ms = (time.perf_counter() - started) * 1000.0
                response.tier = tier
                self._cooldowns.pop(model_name, None)
                self.record_response_metrics(response, model_name)
                await self._invoke_usage_listeners(response)
                return response, None, None, attempt, emitted_any
            except Exception as exc:
                last_error = exc
                info = classify_llm_error(exc, model_name)
                last_info = info
                self._mark_cooldown(info)
                can_retry = (
                    not emitted_any
                    and allow_retry_sleep
                    and info.retryable
                    and (max_attempts is None or attempt < max_attempts)
                )
                if not can_retry:
                    await self._emit_retry_event(
                        {
                            "type": "llm_retry",
                            "tier": tier,
                            "model": model_name,
                            "kind": info.kind,
                            "attempt": attempt,
                            "max_attempts": max_attempts,
                            "wait_s": 0.0,
                            "reason": info.message[:160],
                        }
                    )
                    return None, last_error, last_info, attempt, emitted_any

                wait_s = self._compute_wait_s(info)
                if wait_s > 0:
                    ok = await self._sleep_with_countdown(
                        model_name=model_name,
                        tier=tier,
                        kind=info.kind,
                        wait_s=wait_s,
                        next_attempt=attempt + 1,
                        max_attempts=max_attempts,
                        reason=info.message[:160],
                    )
                    if not ok:
                        return None, last_error, last_info, attempt, emitted_any

    async def complete(
        self,
        messages: list[LLMMessage],
        *,
        tier: ModelTier = "specialist",
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        on_token: TokenCallback | None = None,
        allow_failover: bool | None = None,
        fallback_tiers: Sequence[ModelTier] | None = None,
    ) -> LLMResponse:
        """Complete a prompt on the requested tier with cooldown/retry & optional failover."""
        candidates = self._resolve_candidate_tiers(
            tier, allow_failover=allow_failover, fallback_tiers=fallback_tiers
        )
        payload = [msg.model_dump(exclude_none=True) for msg in messages]
        max_attempts: int | None = (
            1 + self.settings.retry_attempts if self.settings.retry_attempts > 0 else None
        )

        primary_tier, primary_profile = candidates[0]
        last_error: Exception | None = None
        last_info: LLMFailureInfo | None = None
        total_attempts = 0

        if len(candidates) == 1:
            resolved_temp = (
                primary_profile.temperature if temperature is None else temperature
            )
            resolved_max = (
                primary_profile.max_tokens if max_tokens is None else max_tokens
            )
            resp, last_error, last_info, total_attempts, _ = await self._attempt_candidate(
                tier=primary_tier,
                profile=primary_profile,
                payload=payload,
                resolved_temp=resolved_temp,
                resolved_max=resolved_max,
                tools=tools,
                on_token=on_token,
                max_attempts=max_attempts,
                allow_cooldown_wait=True,
                allow_retry_sleep=True,
            )
            if resp is not None:
                return resp
        else:
            rounds = 0
            while max_attempts is None or rounds < max_attempts:
                rounds += 1
                any_retryable = False
                for idx, (cand_tier, cand_profile) in enumerate(candidates):
                    has_later_uncooled = any(
                        self._cooldown_remaining(p.model) <= 0.05
                        for _, p in candidates[idx + 1 :]
                    )
                    resolved_temp = (
                        cand_profile.temperature if temperature is None else temperature
                    )
                    resolved_max = (
                        cand_profile.max_tokens if max_tokens is None else max_tokens
                    )
                    is_last_cand = idx == len(candidates) - 1
                    resp, err, info, attempts, emitted = await self._attempt_candidate(
                        tier=cand_tier,
                        profile=cand_profile,
                        payload=payload,
                        resolved_temp=resolved_temp,
                        resolved_max=resolved_max,
                        tools=tools,
                        on_token=on_token,
                        max_attempts=1,
                        allow_cooldown_wait=(
                            is_last_cand and not has_later_uncooled and rounds > 1
                        ),
                        allow_retry_sleep=False,
                    )
                    total_attempts += max(1, attempts)
                    if resp is not None:
                        return resp
                    if err is not None:
                        last_error = err
                    if info is not None:
                        last_info = info
                        if info.retryable:
                            any_retryable = True
                    if emitted:
                        break
                    if not is_last_cand:
                        next_tier, next_profile = candidates[idx + 1]
                        await self._emit_retry_event(
                            {
                                "type": "llm_retry",
                                "tier": cand_tier,
                                "model": cand_profile.model,
                                "kind": "failover",
                                "attempt": rounds,
                                "max_attempts": max_attempts,
                                "wait_s": 0.0,
                                "reason": (
                                    f"Failing over from {cand_profile.model} to "
                                    f"{next_tier} ({next_profile.model})"
                                ),
                            }
                        )
                if (
                    not any_retryable
                    or (max_attempts is not None and rounds >= max_attempts)
                    or self._is_cancelled()
                ):
                    break
                wait_s = self._compute_wait_s(
                    last_info
                    or LLMFailureInfo(
                        model=primary_profile.model,
                        kind="transient",
                        retryable=True,
                        message="All candidate tiers failed",
                    )
                )
                if wait_s > 0:
                    ok = await self._sleep_with_countdown(
                        model_name=primary_profile.model,
                        tier=primary_tier,
                        kind=last_info.kind if last_info else "transient",
                        wait_s=wait_s,
                        next_attempt=rounds + 1,
                        max_attempts=max_attempts,
                        reason="Waiting before retrying failover tiers",
                    )
                    if not ok:
                        break

        kind = last_info.kind if last_info else "transient"
        failed_model = last_info.model if last_info else primary_profile.model
        hint = (
            " (offline/unreachable — check internet connection or local provider)"
            if kind == "offline"
            else " (rate limited — retries stopped)"
            if kind == "rate_limit"
            else " (model unavailable — check Settings -> Providers & Models)"
            if kind == "model_unavailable"
            else " (authentication failed — verify API key in Settings -> API Keys)"
            if kind == "auth"
            else ""
        )
        raise LLMUnavailableError(
            f"Model '{failed_model}' failed for tier '{tier}'{hint}",
            category=kind,
            retry_after_s=last_info.retry_after_s if last_info else None,
            attempts=max(1, total_attempts),
            last_error=last_error,
        ) from last_error

    def get_per_model_stats(self) -> dict[str, dict[str, float | int]]:
        """Return in-memory per-model usage accumulated since router creation."""
        out: dict[str, dict[str, float | int]] = {}
        for m, v in self._per_model.items():
            row = dict(v)
            calls = int(row.get("calls", 0))
            lat = float(row.get("total_latency_ms", 0.0))
            comp = int(row.get("completion_tokens", 0))
            row["avg_latency_ms"] = round(lat / calls, 2) if calls > 0 else 0.0
            row["tokens_per_sec"] = round(comp / (lat / 1000.0), 2) if lat > 0 and comp > 0 else 0.0
            out[m] = row
        return out

    def reset_session_stats(self) -> None:
        """Reset per-session in-memory accumulators (call at start of each session)."""
        self.total_tokens = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_cost_usd = 0.0
        self.calls_count = 0
        self._per_model.clear()

    def _find_profile_for_model(self, model_name: str) -> TierModelProfile | None:
        for tier_name in ("architect", "specialist", "fast_worker"):
            profile: TierModelProfile = getattr(self.settings, tier_name)
            if profile.model == model_name:
                return profile
        return None

    def build_litellm_kwargs(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        profile: TierModelProfile | None = None,
    ) -> dict[str, Any]:
        """Build LiteLLM acompletion kwargs with custom bases and env key aliases."""
        active_profile = profile or self._find_profile_for_model(model)
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "timeout": self.settings.request_timeout_s,
            "num_retries": 0,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        if active_profile is not None:
            if active_profile.api_base:
                kwargs["api_base"] = active_profile.api_base
            if active_profile.api_version:
                kwargs["api_version"] = active_profile.api_version
            if active_profile.api_key_env and (
                env_val := os.environ.get(active_profile.api_key_env)
            ):
                kwargs["api_key"] = env_val

        prefix = model.split("/", 1)[0] if "/" in model else ""
        spec_key = {"hosted_vllm": "vllm", "cohere_chat": "cohere"}.get(prefix, prefix)
        spec = PROVIDER_CATALOG.get(spec_key)

        if spec is not None:
            if "api_base" not in kwargs and spec.api_base_env:
                if base_val := os.environ.get(spec.api_base_env):
                    kwargs["api_base"] = base_val
                elif not spec.requires_api_key and spec.default_api_base:
                    kwargs["api_base"] = spec.default_api_base
            if (
                "api_key" not in kwargs
                and spec.api_key_env
                and not os.environ.get(spec.api_key_env)
            ):
                for alias_env in spec.alias_key_envs:
                    if alias_val := os.environ.get(alias_env):
                        kwargs["api_key"] = alias_val
                        break
            if "api_key" not in kwargs and prefix == "lm_studio":
                kwargs["api_key"] = os.environ.get("LM_STUDIO_API_KEY") or "lm-studio"
            if (
                "api_key" not in kwargs
                and prefix == "github"
                and (tok := os.environ.get("GITHUB_TOKEN"))
            ):
                kwargs["api_key"] = tok

        if (
            "api_base" in kwargs
            and "api_key" not in kwargs
            and prefix == "openai"
            and not os.environ.get("OPENAI_API_KEY")
        ):
            kwargs["api_key"] = "custom-key"

        return kwargs

    @staticmethod
    def _parse_tool_call_entry(
        tc_id: str,
        name: str,
        raw_args: Any,
    ) -> dict[str, Any]:
        if isinstance(raw_args, str):
            try:
                parsed_args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError:
                parsed_args = {"_raw": raw_args}
        else:
            parsed_args = raw_args
        return {
            "id": tc_id,
            "name": name,
            "arguments": parsed_args,
        }

    @classmethod
    def _parse_raw_tool_calls(cls, raw_tc: Any) -> list[dict[str, Any]]:
        tool_calls: list[dict[str, Any]] = []
        for idx, tc in enumerate(raw_tc or []):
            fn = getattr(tc, "function", None)
            tc_id = str(getattr(tc, "id", f"call_{idx}") or f"call_{idx}")
            name = str(getattr(fn, "name", "") if fn else "")
            raw_args = getattr(fn, "arguments", "{}") if fn else "{}"
            tool_calls.append(cls._parse_tool_call_entry(tc_id, name, raw_args))
        return tool_calls

    @staticmethod
    def _build_llm_response(
        *,
        model: str,
        content: str,
        tool_calls: list[dict[str, Any]],
        usage_obj: Any,
        raw_response: Any = None,
        finish_reason: str | None = None,
    ) -> LLMResponse:
        prompt_tokens = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage_obj, "completion_tokens", 0) or 0)
        total_tokens = int(
            getattr(usage_obj, "total_tokens", prompt_tokens + completion_tokens) or 0
        )
        hidden_params = getattr(raw_response, "_hidden_params", {}) or {}
        cost_usd = float(hidden_params.get("response_cost", 0.0) or 0.0)
        if cost_usd <= 0.0:
            with contextlib.suppress(Exception):
                import litellm

                if raw_response is not None:
                    computed = litellm.completion_cost(completion_response=raw_response)
                    if computed:
                        cost_usd = float(computed)
                if cost_usd <= 0.0 and (prompt_tokens > 0 or completion_tokens > 0):
                    p_cost, c_cost = litellm.cost_per_token(
                        model=model,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                    )
                    cost_usd = float((p_cost or 0.0) + (c_cost or 0.0))
        return LLMResponse(
            model=model,
            tier="specialist",
            content=content,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                cost_usd=cost_usd,
            ),
            raw_tool_calls=tool_calls,
            finish_reason=finish_reason,
        )

    async def _litellm_transport(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        """Invoke LiteLLM async completion and normalize response metadata."""
        import litellm

        litellm.suppress_debug_info = True
        kwargs = self.build_litellm_kwargs(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
        )
        hard_timeout = max(5.0, float(self.settings.request_timeout_s) + 5.0)
        raw: Any = await asyncio.wait_for(litellm.acompletion(**kwargs), timeout=hard_timeout)
        choices = getattr(raw, "choices", None) or []
        if not choices:
            raise RuntimeError("Provider returned an empty response (no choices).")
        choice0 = choices[0]
        choice = choice0.message
        tool_calls = self._parse_raw_tool_calls(getattr(choice, "tool_calls", None))
        return self._build_llm_response(
            model=model,
            content=choice.content or "",
            tool_calls=tool_calls,
            usage_obj=getattr(raw, "usage", None),
            raw_response=raw,
            finish_reason=getattr(choice0, "finish_reason", None),
        )

    async def _litellm_streaming_transport(
        self,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        *,
        on_token: TokenCallback | None = None,
    ) -> tuple[LLMResponse, bool]:
        """Invoke LiteLLM streaming completion, forwarding text deltas via `on_token`."""
        import litellm

        litellm.suppress_debug_info = True
        kwargs = self.build_litellm_kwargs(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
        )
        kwargs["stream"] = True
        prefix = model.split("/", 1)[0] if "/" in model else ""
        if prefix not in {"ollama", "ollama_chat"}:
            kwargs["stream_options"] = {"include_usage": True}

        hard_timeout = max(5.0, float(self.settings.request_timeout_s) + 5.0)
        content_parts: list[str] = []
        tc_buckets: dict[int, dict[str, Any]] = {}
        usage_obj: Any = None
        last_chunk: Any = None
        finish_reason: str | None = None
        emitted_any = False

        async with asyncio.timeout(hard_timeout):
            raw_stream: Any = await litellm.acompletion(**kwargs)
            async for chunk in raw_stream:
                last_chunk = chunk
                c_usage = getattr(chunk, "usage", None)
                if c_usage is not None:
                    usage_obj = c_usage
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                choice0 = choices[0]
                if fr := getattr(choice0, "finish_reason", None):
                    finish_reason = str(fr)
                delta = getattr(choice0, "delta", None) or getattr(choice0, "message", None)
                if delta is None:
                    continue
                piece = getattr(delta, "content", None)
                if isinstance(piece, str) and piece:
                    content_parts.append(piece)
                    if on_token is not None:
                        emitted_any = True
                        with contextlib.suppress(Exception):
                            maybe = on_token(piece)
                            if maybe is not None:
                                await maybe
                for tc in getattr(delta, "tool_calls", None) or []:
                    idx = int(getattr(tc, "index", len(tc_buckets)) or 0)
                    bucket = tc_buckets.setdefault(
                        idx, {"id": f"call_{idx}", "name": "", "arguments": ""}
                    )
                    if tc_id := getattr(tc, "id", None):
                        bucket["id"] = str(tc_id)
                    if fn := getattr(tc, "function", None):
                        if fn_name := getattr(fn, "name", None):
                            bucket["name"] += str(fn_name)
                        if isinstance(fn_args := getattr(fn, "arguments", None), str) and fn_args:
                            bucket["arguments"] += fn_args

        tool_calls = [
            self._parse_tool_call_entry(
                str(b["id"]), str(b["name"]), str(b["arguments"])
            )
            for b in (tc_buckets[k] for k in sorted(tc_buckets))
        ]
        response = self._build_llm_response(
            model=model,
            content="".join(content_parts),
            tool_calls=tool_calls,
            usage_obj=usage_obj,
            raw_response=last_chunk,
            finish_reason=finish_reason,
        )
        return response, emitted_any
