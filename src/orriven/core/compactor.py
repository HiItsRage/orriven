"""Context-window compaction & chat memory tracking."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from orriven.core.models import SessionMessage, new_id

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from orriven.db.database import Database
    from orriven.llm.router import LLMRouter

# Default chat memory thresholds (keep triage prompts crisp even on huge windows)
COMPACT_CHAR_THRESHOLD: int = 40_000
COMPACT_TOKEN_THRESHOLD: int = 10_000
KEEP_RECENT: int = 12

_MODEL_CONTEXT_WINDOWS: tuple[tuple[str, int], ...] = (
    ("gemini-2.5", 1_000_000),
    ("gemini-2.0", 1_000_000),
    ("gemini-1.5", 1_000_000),
    ("gpt-4.1", 1_000_000),
    ("gpt-4o", 128_000),
    ("o3", 200_000),
    ("o4", 200_000),
    ("o1", 200_000),
    ("claude-sonnet-4", 200_000),
    ("claude-opus-4", 200_000),
    ("claude-3-7", 200_000),
    ("claude-3-5", 200_000),
    ("claude-3", 200_000),
    ("deepseek", 128_000),
    ("qwen2.5", 32_768),
    ("qwen3", 32_768),
    ("llama-3.3", 128_000),
    ("llama-3.1", 128_000),
    ("llama3", 8_192),
    ("mistral", 128_000),
)

_SYSTEM_PROMPT = (
    "You are a conversation summariser. Given a transcript between a user and Orriven "
    "(an AI assistant), write a concise, structured summary preserving all important "
    "decisions, facts, file paths, constraints, errors encountered, and task outcomes. "
    "Write in third-person past tense. Output only the summary text."
)


@dataclass
class CompactionOutcome:
    """Result of evaluating or performing session chat-memory compaction."""

    messages: list[SessionMessage]
    compacted: bool = False
    compacted_count: int = 0
    tokens_before: int = 0
    tokens_after: int = 0
    summary_message: SessionMessage | None = None
    used_fallback: bool = False


def estimate_tokens(text: str) -> int:
    """Fast deterministic token count approximation (~4 characters per token)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def estimate_message_tokens(msg: SessionMessage) -> int:
    """Estimate tokens consumed by a SessionMessage including attachment previews."""
    total = estimate_tokens(msg.content) + 4  # role/framing overhead
    for att in msg.attachments:
        if att.extracted_preview:
            total += estimate_tokens(att.extracted_preview[:1500])
        elif att.kind == "image":
            total += 256  # vision patch budget estimate
        else:
            total += 16
    return total


def estimate_history_tokens(messages: list[SessionMessage]) -> int:
    """Estimate total tokens across a chronological list of active messages."""
    return sum(estimate_message_tokens(m) for m in messages)


def get_model_context_window(model: str) -> int:
    """Return conservative context window limit in tokens for *model*."""
    lower = (model or "").lower()
    with_litellm = _try_litellm_max_tokens(model)
    for marker, size in _MODEL_CONTEXT_WINDOWS:
        if marker in lower:
            return size
    if with_litellm is not None:
        return with_litellm
    return 128_000


def _try_litellm_max_tokens(model: str) -> int | None:
    if not model:
        return None
    try:
        import litellm

        info = litellm.get_model_info(model)
        val = info.get("max_input_tokens") or info.get("max_tokens")
        if isinstance(val, int) and val >= 1024:
            return val
    except Exception as exc:
        logger.debug("litellm model info lookup failed for %s: %s", model, exc)
    return None


def effective_compaction_threshold(
    model: str = "",
    *,
    char_threshold: int = COMPACT_CHAR_THRESHOLD,
    token_threshold: int | None = None,
) -> int:
    """Return active chat-memory token limit scaled to the target model context window."""
    if token_threshold is not None:
        return max(64, token_threshold)
    ctx_window = get_model_context_window(model)
    char_as_tokens = max(256, char_threshold // 4)
    # Compact before either the chat budget (~10k tokens) or 65% of smaller model windows
    return min(char_as_tokens, int(ctx_window * 0.65), COMPACT_TOKEN_THRESHOLD)


def compute_session_memory_status(
    messages: list[SessionMessage],
    model: str = "",
    *,
    threshold: int = COMPACT_CHAR_THRESHOLD,
    token_threshold: int | None = None,
) -> dict[str, Any]:
    """Return chat-memory pressure and context-window stats for UI/CLI display."""
    est_tokens = estimate_history_tokens(messages)
    total_chars = sum(len(m.content) for m in messages)
    ctx_window = get_model_context_window(model)
    compact_at = effective_compaction_threshold(
        model, char_threshold=threshold, token_threshold=token_threshold
    )
    has_summary = any(
        m.role == "system" and "[Compacted summary" in m.content for m in messages
    )
    pct = min(100.0, (est_tokens / compact_at) * 100.0) if compact_at > 0 else 0.0
    ctx_pct = min(100.0, (est_tokens / ctx_window) * 100.0) if ctx_window > 0 else 0.0
    return {
        "message_count": len(messages),
        "total_chars": total_chars,
        "estimated_tokens": est_tokens,
        "context_window_tokens": ctx_window,
        "compaction_threshold_tokens": compact_at,
        "budget_utilization_pct": round(pct, 1),
        "context_utilization_pct": round(ctx_pct, 2),
        "has_compacted_summary": has_summary,
        "needs_compaction": (total_chars > threshold or est_tokens > compact_at)
        and len(messages) >= 3,
    }


def _extractive_fallback_summary(messages: list[SessionMessage]) -> str:
    """Deterministic bullet summary used when LLM summarization is unavailable."""
    bullets: list[str] = []
    for m in messages[-16:]:
        role = m.role.upper()
        snippet = " ".join(m.content.split())[:180]
        if m.attachments:
            snippet += f" [files: {', '.join(a.name for a in m.attachments)}]"
        if snippet:
            bullets.append(f"- {role}: {snippet}")
    return "\n".join(bullets) or "(earlier conversation compacted)"


async def compact_session_history(
    messages: list[SessionMessage],
    llm: LLMRouter,
    *,
    session_id: str,
    db: Database,
    threshold: int = COMPACT_CHAR_THRESHOLD,
    token_threshold: int | None = None,
    keep_recent: int = KEEP_RECENT,
    model: str = "",
    force: bool = False,
) -> CompactionOutcome:
    """Summarise and compact old messages when limits are exceeded or *force* is True.

    Marks compacted messages ``is_compacted=True`` in SQLite so future queries
    automatically read only the persisted summary + recent active turns.
    """
    tokens_before = estimate_history_tokens(messages)
    total_chars = sum(len(m.content) for m in messages)
    eff_tok_limit = effective_compaction_threshold(
        model, char_threshold=threshold, token_threshold=token_threshold
    )

    if not messages:
        return CompactionOutcome(messages=messages, tokens_before=0, tokens_after=0)

    exceeded = total_chars > threshold or tokens_before > eff_tok_limit
    if not force and not exceeded:
        return CompactionOutcome(
            messages=messages,
            tokens_before=tokens_before,
            tokens_after=tokens_before,
        )

    if len(messages) < 3:
        return CompactionOutcome(
            messages=messages,
            tokens_before=tokens_before,
            tokens_after=tokens_before,
        )

    # Keep `keep_recent` recent messages when history is longer, or split smaller overflowing sets
    effective_keep = (
        keep_recent if len(messages) > keep_recent else max(2, len(messages) // 2)
    )
    if force and len(messages) > 4:
        effective_keep = min(effective_keep, 4)

    to_compact = messages[:-effective_keep]
    to_keep = messages[-effective_keep:]
    if not to_compact:
        return CompactionOutcome(
            messages=messages,
            tokens_before=tokens_before,
            tokens_after=tokens_before,
        )

    transcript_lines: list[str] = []
    for m in to_compact:
        prefix = {"user": "USER", "orriven": "ORRIVEN", "system": "SYSTEM"}.get(m.role, m.role)
        body = m.content[:1500]
        if m.attachments:
            body += f" [attached: {', '.join(a.name for a in m.attachments)}]"
        transcript_lines.append(f"{prefix}: {body}")
    transcript = "\n".join(transcript_lines)

    from orriven.llm.router import LLMMessage, llm_usage_scope

    prompt_toks = 0
    comp_toks = 0
    cost_usd = 0.0
    latency_ms = 0.0
    model_used = ""
    used_fallback = False

    try:
        with llm_usage_scope(session_id=session_id, purpose="compact"):
            summary_response = await llm.complete(
                [
                    LLMMessage(role="system", content=_SYSTEM_PROMPT),
                    LLMMessage(
                        role="user",
                        content=(
                            "Please summarise the following conversation transcript:\n\n"
                            f"{transcript}"
                        ),
                    ),
                ],
                tier="fast_worker",
                temperature=0.2,
                max_tokens=1024,
            )
        summary_text = summary_response.content.strip()
        prompt_toks = summary_response.usage.prompt_tokens
        comp_toks = summary_response.usage.completion_tokens
        cost_usd = summary_response.usage.cost_usd
        latency_ms = summary_response.latency_ms
        model_used = summary_response.model
        if not summary_text:
            summary_text = _extractive_fallback_summary(to_compact)
            used_fallback = True
    except Exception:
        summary_text = _extractive_fallback_summary(to_compact)
        used_fallback = True

    summary_msg = SessionMessage(
        message_id=new_id("smsg"),
        session_id=session_id,
        role="system",
        content=(
            f"[Compacted summary of {len(to_compact)} earlier message(s)]\n{summary_text}"
        ),
        prompt_tokens=prompt_toks,
        completion_tokens=comp_toks,
        cost_usd=cost_usd,
        latency_ms=latency_ms,
        model_used=model_used,
        created_at=to_compact[0].created_at,
    )
    await db.add_session_message(summary_msg)
    await db.mark_messages_compacted([m.message_id for m in to_compact])

    new_history = [summary_msg, *to_keep]
    tokens_after = estimate_history_tokens(new_history)
    return CompactionOutcome(
        messages=new_history,
        compacted=True,
        compacted_count=len(to_compact),
        tokens_before=tokens_before,
        tokens_after=tokens_after,
        summary_message=summary_msg,
        used_fallback=used_fallback,
    )


async def maybe_compact_history(
    messages: list[SessionMessage],
    llm: LLMRouter,
    *,
    session_id: str,
    db: Database,
    threshold: int = COMPACT_CHAR_THRESHOLD,
    token_threshold: int | None = None,
    model: str = "",
) -> list[SessionMessage]:
    """Convenience wrapper returning compacted message list when limits are exceeded."""
    outcome = await compact_session_history(
        messages,
        llm,
        session_id=session_id,
        db=db,
        threshold=threshold,
        token_threshold=token_threshold,
        model=model,
        force=False,
    )
    return outcome.messages
