"""Parallel model benchmarking & verification runner."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from orriven.core.config import LLMSettings
from orriven.core.models import new_id, utc_now
from orriven.llm.router import LLMMessage, LLMRouter, llm_usage_scope

if TYPE_CHECKING:
    from orriven.db.database import Database


class BenchmarkModelResult(BaseModel):
    """Benchmark telemetry and output for one model execution."""

    model: str
    status: str = "ok"  # ok | error | timeout
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    tokens_per_sec: float = 0.0
    output: str = ""
    matched_expected: bool | None = None
    error: str | None = None


class BenchmarkRunRecord(BaseModel):
    """Complete benchmark run comparing one or more models on a prompt."""

    benchmark_id: str = Field(default_factory=lambda: new_id("bench"))
    prompt: str
    system_prompt: str = "You are a helpful, concise assistant."
    expected_substring: str | None = None
    models: list[str] = Field(default_factory=list)
    results: list[BenchmarkModelResult] = Field(default_factory=list)
    fastest_model: str | None = None
    cheapest_model: str | None = None
    passed_count: int = 0
    total_models: int = 0
    created_at: str = Field(default_factory=lambda: utc_now().isoformat())


def default_benchmark_models(settings: LLMSettings) -> list[str]:
    """Collect distinct configured primary tier models."""
    ordered: list[str] = []
    for candidate in (
        settings.architect.model,
        settings.specialist.model,
        settings.fast_worker.model,
    ):
        if candidate and candidate not in ordered:
            ordered.append(candidate)
    return ordered


async def _run_single_model(
    model: str,
    *,
    messages: list[dict[str, object]],
    router: LLMRouter,
    temperature: float,
    max_tokens: int,
    timeout_s: float,
    expected_substring: str | None,
) -> BenchmarkModelResult:
    started = time.perf_counter()
    try:
        resp = await asyncio.wait_for(
            router._transport(model, messages, temperature, max_tokens, None),
            timeout=timeout_s,
        )
        elapsed_ms = (
            resp.latency_ms if resp.latency_ms > 0 else (time.perf_counter() - started) * 1000.0
        )
        p_tok = resp.usage.prompt_tokens
        c_tok = resp.usage.completion_tokens
        tot_tok = resp.usage.total_tokens or (p_tok + c_tok)
        cost = resp.usage.cost_usd
        tps = (c_tok / (elapsed_ms / 1000.0)) if elapsed_ms > 0 and c_tok > 0 else 0.0
        matched: bool | None = None
        if expected_substring and expected_substring.strip():
            matched = expected_substring.strip().lower() in (resp.content or "").lower()
        return BenchmarkModelResult(
            model=resp.model or model,
            status="ok",
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=tot_tok,
            cost_usd=cost,
            latency_ms=round(elapsed_ms, 2),
            tokens_per_sec=round(tps, 2),
            output=resp.content or "",
            matched_expected=matched,
        )
    except TimeoutError:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return BenchmarkModelResult(
            model=model,
            status="timeout",
            latency_ms=round(elapsed_ms, 2),
            matched_expected=False if expected_substring else None,
            error=f"Timed out after {timeout_s:.1f}s",
        )
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return BenchmarkModelResult(
            model=model,
            status="error",
            latency_ms=round(elapsed_ms, 2),
            matched_expected=False if expected_substring else None,
            error=str(exc),
        )


async def benchmark_models(
    prompt: str,
    models: list[str] | None = None,
    llm_settings: LLMSettings | None = None,
    *,
    llm_router: LLMRouter | None = None,
    db: Database | None = None,
    system_prompt: str = "You are a helpful, concise assistant.",
    temperature: float = 0.2,
    max_tokens: int = 1024,
    expected_substring: str | None = None,
    timeout_s: float = 45.0,
) -> BenchmarkRunRecord:
    """Run the same prompt concurrently against *models* and rank results."""
    router = llm_router or LLMRouter(settings=llm_settings)
    target_models = [m.strip() for m in (models or []) if m and m.strip()]
    if not target_models:
        target_models = default_benchmark_models(router.settings)

    deduped: list[str] = []
    for m in target_models:
        if m not in deduped:
            deduped.append(m)

    payload = [
        m.model_dump(exclude_none=True)
        for m in [
            LLMMessage(role="system", content=system_prompt),
            LLMMessage(role="user", content=prompt),
        ]
    ]

    with llm_usage_scope(purpose="benchmark"):
        results = await asyncio.gather(
            *(
                _run_single_model(
                    m,
                    messages=payload,
                    router=router,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout_s=timeout_s,
                    expected_substring=expected_substring,
                )
                for m in deduped
            )
        )

    # Sort successful runs fastest-first, errors last
    sorted_results = sorted(
        results,
        key=lambda r: (0 if r.status == "ok" else 1, r.latency_ms),
    )

    ok_runs = [r for r in sorted_results if r.status == "ok"]
    fastest = min(ok_runs, key=lambda r: r.latency_ms).model if ok_runs else None
    cheapest = min(ok_runs, key=lambda r: (r.cost_usd, r.total_tokens)).model if ok_runs else None
    passed_cnt = sum(
        1
        for r in sorted_results
        if r.status == "ok" and (r.matched_expected is None or r.matched_expected)
    )

    record = BenchmarkRunRecord(
        prompt=prompt,
        system_prompt=system_prompt,
        expected_substring=expected_substring,
        models=deduped,
        results=sorted_results,
        fastest_model=fastest,
        cheapest_model=cheapest,
        passed_count=passed_cnt,
        total_models=len(deduped),
    )

    if db is not None:
        for r in sorted_results:
            await db.record_llm_request(
                purpose="benchmark",
                tier="benchmark",
                model=r.model,
                prompt_tokens=r.prompt_tokens,
                completion_tokens=r.completion_tokens,
                total_tokens=r.total_tokens,
                cost_usd=r.cost_usd,
                latency_ms=r.latency_ms,
                status=r.status,
                error=r.error or "",
            )
        await db.save_benchmark_run(record)

    return record
