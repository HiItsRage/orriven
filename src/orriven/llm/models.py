"""Live model discovery across connected and local LLM providers."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from orriven.core.config import (
    PROVIDER_CATALOG,
    LLMSettings,
    ProviderSpec,
    detect_configured_providers,
    is_provider_configured,
    normalize_model_for_provider,
    resolve_provider_id,
)

ModelKind = Literal["chat", "embedding"]

_EMBEDDING_MARKERS: tuple[str, ...] = (
    "embed",
    "embedding",
    "nomic-embed",
    "mxbai-embed",
    "bge-",
    "e5-",
    "voyage",
    "snowflake-arctic-embed",
    "text-embedding",
)

_DEFAULT_EMBEDDING_BY_PROVIDER: dict[str, str] = {
    "openai": "openai/text-embedding-3-small",
    "gemini": "gemini/text-embedding-004",
    "mistral": "mistral/mistral-embed",
    "cohere": "cohere/embed-english-v3.0",
    "nvidia_nim": "nvidia_nim/nvidia/nv-embedqa-e5-v5",
    "together_ai": "together_ai/togethercomputer/m2-bert-80M-8k-retrieval",
    "ollama": "ollama/nomic-embed-text",
    "azure": "azure/text-embedding-3-small",
    "vertex_ai": "vertex_ai/text-embedding-005",
    "bedrock": "bedrock/amazon.titan-embed-text-v2:0",
}

_OPENAI_MODELS_BASE: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "nvidia_nim": "https://integrate.api.nvidia.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "mistral": "https://api.mistral.ai/v1",
    "xai": "https://api.x.ai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "cerebras": "https://api.cerebras.ai/v1",
    "sambanova": "https://api.sambanova.ai/v1",
    "together_ai": "https://api.together.xyz/v1",
    "fireworks_ai": "https://api.fireworks.ai/inference/v1",
    "deepinfra": "https://api.deepinfra.com/v1/openai",
    "nebius": "https://api.studio.nebius.com/v1",
    "github": "https://models.inference.ai.azure.com",
    "lm_studio": "http://127.0.0.1:1234/v1",
    "vllm": "http://127.0.0.1:8000/v1",
    "openai_compatible": "http://127.0.0.1:8000/v1",
}

_LOCAL_PROVIDER_IDS: tuple[str, ...] = ("ollama", "lm_studio", "vllm")


@dataclass(frozen=True)
class DiscoveredModel:
    """Single normalized model option resolved for an LLM provider."""

    id: str
    raw_id: str
    provider: str
    provider_label: str
    kind: ModelKind
    source: Literal["live", "preset"]
    latency_ms: float | None = None


def classify_model_kind(raw_id: str, extra_hint: str = "") -> ModelKind:
    """Heuristically distinguish embedding models from chat/reasoning models."""
    haystack = f"{raw_id} {extra_hint}".lower()
    if any(marker in haystack for marker in _EMBEDDING_MARKERS):
        return "embedding"
    return "chat"


def _resolve_provider_key(spec: ProviderSpec, override: str | None = None) -> str | None:
    if override and override.strip():
        return override.strip()
    if spec.api_key_env and (val := os.environ.get(spec.api_key_env)):
        return val
    for alias in spec.alias_key_envs:
        if val := os.environ.get(alias):
            return val
    return None


def _resolve_provider_base(spec: ProviderSpec, override: str | None = None) -> str | None:
    if override and override.strip():
        return override.strip().rstrip("/")
    if spec.api_base_env and (val := os.environ.get(spec.api_base_env)):
        return val.strip().rstrip("/")
    if spec.id in _OPENAI_MODELS_BASE:
        return _OPENAI_MODELS_BASE[spec.id].rstrip("/")
    if spec.default_api_base:
        return spec.default_api_base.rstrip("/")
    return None


def _parse_openai_models(payload: Any) -> list[tuple[str, ModelKind]]:
    items = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []
    out: list[tuple[str, ModelKind]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        raw_id = str(entry.get("id") or "").strip()
        if not raw_id:
            continue
        lower = raw_id.lower()
        if any(
            skip in lower
            for skip in (
                "whisper",
                "tts-",
                "dall-e",
                "gpt-image",
                "moderation",
                "video-detector",
                "gliner",
                "nvclip",
                "nemoguard",
                "safety-guard",
                "content-safety",
                "topic-control",
            )
        ):
            continue
        out.append((raw_id, classify_model_kind(raw_id, str(entry.get("type") or ""))))
    return out


def _parse_gemini_models(payload: Any) -> list[tuple[str, ModelKind]]:
    items = payload.get("models", []) if isinstance(payload, dict) else []
    out: list[tuple[str, ModelKind]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").removeprefix("models/").strip()
        if not name:
            continue
        methods = [str(m) for m in (entry.get("supportedGenerationMethods") or [])]
        is_embed = "embedContent" in methods or "batchEmbedContents" in methods
        is_chat = "generateContent" in methods
        if methods and not (is_embed or is_chat):
            continue
        kind: ModelKind = "embedding" if (is_embed and not is_chat) else classify_model_kind(name)
        out.append((name, kind))
    return out


def _parse_anthropic_models(payload: Any) -> list[tuple[str, ModelKind]]:
    items = payload.get("data", []) if isinstance(payload, dict) else []
    return [
        (str(entry["id"]).strip(), "chat")
        for entry in items
        if isinstance(entry, dict) and entry.get("id")
    ]


def _parse_cohere_models(payload: Any) -> list[tuple[str, ModelKind]]:
    items = payload.get("models", []) if isinstance(payload, dict) else []
    out: list[tuple[str, ModelKind]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        endpoints = [str(e) for e in (entry.get("endpoints") or [])]
        if endpoints and "embed" in endpoints and "chat" not in endpoints:
            out.append((name, "embedding"))
        else:
            out.append((name, classify_model_kind(name)))
    return out


def _parse_ollama_tags(payload: Any) -> list[tuple[str, ModelKind]]:
    items = payload.get("models", []) if isinstance(payload, dict) else []
    out: list[tuple[str, ModelKind]] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or entry.get("model") or "").strip()
        if name:
            out.append((name, classify_model_kind(name)))
    return out


def _parse_huggingface_models(payload: Any) -> list[tuple[str, ModelKind]]:
    if not isinstance(payload, list):
        return []
    return [
        (str(entry["id"]).strip(), "chat")
        for entry in payload
        if isinstance(entry, dict) and entry.get("id")
    ]


def _preset_entries_for_spec(spec: ProviderSpec) -> list[tuple[str, ModelKind]]:
    raw: list[tuple[str, ModelKind]] = []
    for candidate in (spec.architect_model, spec.specialist_model, spec.fast_model):
        if candidate and not any(r[0] == candidate for r in raw):
            raw.append((candidate, "chat"))
    if emb := _DEFAULT_EMBEDDING_BY_PROVIDER.get(spec.id):
        raw.append((emb, "embedding"))
    return raw


async def _fetch_live_entries(
    client: httpx.AsyncClient,
    spec: ProviderSpec,
    api_key: str | None,
    api_base: str | None,
) -> tuple[list[tuple[str, ModelKind]], str | None]:
    """Query the provider's remote or local REST model listing endpoint."""
    try:
        if spec.id == "ollama":
            base = (api_base or "http://127.0.0.1:11434").removesuffix("/v1").rstrip("/")
            resp = await client.get(f"{base}/api/tags")
            resp.raise_for_status()
            return _parse_ollama_tags(resp.json()), None

        if spec.id == "gemini":
            if not api_key:
                return [], "Missing API key"
            base = (api_base or "https://generativelanguage.googleapis.com").rstrip("/")
            resp = await client.get(f"{base}/v1beta/models", params={"key": api_key})
            resp.raise_for_status()
            return _parse_gemini_models(resp.json()), None

        if spec.id == "anthropic":
            if not api_key:
                return [], "Missing API key"
            base = (api_base or "https://api.anthropic.com").rstrip("/")
            resp = await client.get(
                f"{base}/v1/models",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            )
            resp.raise_for_status()
            return _parse_anthropic_models(resp.json()), None

        if spec.id == "cohere":
            if not api_key:
                return [], "Missing API key"
            base = (api_base or "https://api.cohere.com").rstrip("/")
            resp = await client.get(
                f"{base}/v1/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            resp.raise_for_status()
            return _parse_cohere_models(resp.json()), None

        if spec.id == "huggingface":
            if not api_key:
                return [], "Missing API key"
            resp = await client.get(
                "https://huggingface.co/api/models",
                params={"pipeline_tag": "text-generation", "sort": "downloads", "limit": 25},
                headers={"Authorization": f"Bearer {api_key}"},
            )
            resp.raise_for_status()
            return _parse_huggingface_models(resp.json()), None

        if spec.id in _OPENAI_MODELS_BASE:
            if spec.requires_api_key and not api_key:
                return [], "Missing API key"
            base = (api_base or _OPENAI_MODELS_BASE[spec.id]).rstrip("/")
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            resp = await client.get(f"{base}/models", headers=headers)
            resp.raise_for_status()
            return _parse_openai_models(resp.json()), None

        # Providers without a standard key-only REST /models endpoint cannot list live models.
        return [], "Live model listing not supported by this provider endpoint"
    except Exception as exc:
        return [], str(exc)


async def _probe_chat_model(
    client: httpx.AsyncClient,
    spec: ProviderSpec,
    raw_id: str,
    api_key: str | None,
    api_base: str | None,
) -> float | None:
    """Send a minimal 1-token chat ping to verify a live model actually responds HTTP 200."""
    started = time.perf_counter()
    try:
        if spec.id == "ollama":
            base = (api_base or "http://127.0.0.1:11434").removesuffix("/v1").rstrip("/")
            resp = await client.post(
                f"{base}/api/chat",
                json={
                    "model": raw_id,
                    "messages": [{"role": "user", "content": "hi"}],
                    "stream": False,
                    "options": {"num_predict": 1},
                },
                timeout=8.0,
            )
            resp.raise_for_status()
            return round((time.perf_counter() - started) * 1000.0, 1)

        if spec.id == "gemini":
            if not api_key:
                return None
            base = (api_base or "https://generativelanguage.googleapis.com").rstrip("/")
            resp = await client.post(
                f"{base}/v1beta/models/{raw_id}:generateContent",
                params={"key": api_key},
                json={
                    "contents": [{"parts": [{"text": "hi"}]}],
                    "generationConfig": {"maxOutputTokens": 1},
                },
                timeout=8.0,
            )
            resp.raise_for_status()
            return round((time.perf_counter() - started) * 1000.0, 1)

        if spec.id == "anthropic":
            if not api_key:
                return None
            base = (api_base or "https://api.anthropic.com").rstrip("/")
            resp = await client.post(
                f"{base}/v1/messages",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                json={
                    "model": raw_id,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                },
                timeout=8.0,
            )
            resp.raise_for_status()
            return round((time.perf_counter() - started) * 1000.0, 1)

        if spec.id == "cohere":
            if not api_key:
                return None
            base = (api_base or "https://api.cohere.com").rstrip("/")
            resp = await client.post(
                f"{base}/v1/chat",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": raw_id, "message": "hi", "max_tokens": 1},
                timeout=8.0,
            )
            resp.raise_for_status()
            return round((time.perf_counter() - started) * 1000.0, 1)

        if spec.id in _OPENAI_MODELS_BASE:
            if spec.requires_api_key and not api_key:
                return None
            base = (api_base or _OPENAI_MODELS_BASE[spec.id]).rstrip("/")
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            resp = await client.post(
                f"{base}/chat/completions",
                headers=headers,
                json={
                    "model": raw_id,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                },
                timeout=8.0,
            )
            resp.raise_for_status()
            return round((time.perf_counter() - started) * 1000.0, 1)

        return None
    except Exception:
        return None


async def discover_provider_models(
    *,
    provider: str | None = None,
    api_key: str | None = None,
    api_base: str | None = None,
    llm_settings: LLMSettings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    live_only: bool = True,
    verify_working: bool = False,
) -> dict[str, Any]:
    """Retrieve live (and optionally verified working) models across configured providers."""
    del llm_settings
    target_ids: list[str] = []
    if provider:
        canonical = resolve_provider_id(provider)
        if canonical and canonical in PROVIDER_CATALOG:
            target_ids.append(canonical)
    else:
        for pid in detect_configured_providers():
            if pid not in target_ids:
                target_ids.append(pid)
        for local_id in _LOCAL_PROVIDER_IDS:
            if local_id not in target_ids:
                target_ids.append(local_id)

    timeout = httpx.Timeout(connect=0.6, read=5.0, write=3.0, pool=2.0)

    async def _query_one(
        client: httpx.AsyncClient, spec: ProviderSpec
    ) -> tuple[dict[str, Any], list[DiscoveredModel]]:
        is_targeted = bool(provider and resolve_provider_id(provider) == spec.id)
        key_override = api_key if is_targeted else None
        base_override = api_base if is_targeted else None
        resolved_key = _resolve_provider_key(spec, key_override)
        resolved_base = _resolve_provider_base(spec, base_override)

        configured_or_local = (
            bool(resolved_key)
            or is_provider_configured(spec)
            or spec.id in _LOCAL_PROVIDER_IDS
            or bool(base_override)
        )

        discovered: list[DiscoveredModel] = []
        seen_ids: set[str] = set()
        source: Literal["live", "preset"] = "preset"
        err: str | None = None
        live_ok = False

        if configured_or_local:
            live_entries, err = await _fetch_live_entries(
                client, spec, resolved_key, resolved_base
            )
            if live_entries:
                source = "live"
                live_ok = True
                err = None
                for raw_id, kind in live_entries:
                    full_id = normalize_model_for_provider(spec.id, raw_id)
                    if full_id in seen_ids:
                        continue
                    seen_ids.add(full_id)
                    discovered.append(
                        DiscoveredModel(
                            id=full_id,
                            raw_id=raw_id,
                            provider=spec.id,
                            provider_label=spec.label,
                            kind=kind,
                            source="live",
                        )
                    )

        if verify_working and discovered:
            sem = asyncio.Semaphore(6)

            async def _check(item: DiscoveredModel) -> DiscoveredModel | None:
                if item.kind != "chat":
                    return item
                async with sem:
                    lat = await _probe_chat_model(
                        client, spec, item.raw_id, resolved_key, resolved_base
                    )
                if lat is None:
                    return None
                return DiscoveredModel(
                    id=item.id,
                    raw_id=item.raw_id,
                    provider=item.provider,
                    provider_label=item.provider_label,
                    kind=item.kind,
                    source=item.source,
                    latency_ms=lat,
                )

            checked = await asyncio.gather(*(_check(item) for item in discovered))
            discovered = [item for item in checked if item is not None]
            live_ok = len(discovered) > 0

        if not live_only and (
            live_ok or (provider is not None and resolve_provider_id(provider) == spec.id)
        ):
            for preset_id, kind in _preset_entries_for_spec(spec):
                full_id = normalize_model_for_provider(spec.id, preset_id)
                if full_id in seen_ids:
                    continue
                seen_ids.add(full_id)
                discovered.append(
                    DiscoveredModel(
                        id=full_id,
                        raw_id=preset_id.split("/", 1)[-1],
                        provider=spec.id,
                        provider_label=spec.label,
                        kind=kind,
                        source="preset",
                    )
                )

        has_models = len(discovered) > 0
        summary = {
            "provider": spec.id,
            "label": spec.label,
            "connected": live_ok or (not live_only and has_models),
            "source": source if live_ok else ("preset" if has_models else "offline"),
            "count": len(discovered),
            "error": err if (not live_ok and (provider or is_provider_configured(spec))) else None,
        }
        return summary, discovered

    client_kwargs: dict[str, Any] = {"timeout": timeout}
    if transport is not None:
        client_kwargs["transport"] = transport

    async with httpx.AsyncClient(**client_kwargs) as client:
        specs = [PROVIDER_CATALOG[pid] for pid in target_ids if pid in PROVIDER_CATALOG]
        results = await asyncio.gather(*(_query_one(client, spec) for spec in specs))

    providers_summary: list[dict[str, Any]] = []
    models_out: list[dict[str, Any]] = []
    global_seen: set[str] = set()

    for summary, entries in results:
        # When querying all providers, only surface working providers that actually returned models.
        if (summary["connected"] and summary["count"] > 0) or provider:
            providers_summary.append(summary)
        if not summary["connected"] and live_only:
            continue
        for item in entries:
            if live_only and item.source != "live":
                continue
            if item.id in global_seen:
                continue
            global_seen.add(item.id)
            models_out.append(
                {
                    "id": item.id,
                    "raw_id": item.raw_id,
                    "provider": item.provider,
                    "provider_label": item.provider_label,
                    "kind": item.kind,
                    "source": item.source,
                    "latency_ms": item.latency_ms,
                }
            )

    return {
        "models": models_out,
        "providers": providers_summary,
    }
