"""Collective memory hybrid retrieval (FTS5 + vector RRF) and auto-learning consolidation."""

from __future__ import annotations

import hashlib
import importlib.util
import logging
import math
import os
import re
from dataclasses import dataclass
from typing import Any

from orriven.core.config import PROVIDER_CATALOG, is_provider_configured
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.models import EvaluationRecord, TaskNode, TaskRun, utc_now
from orriven.db.database import Database
from orriven.llm.router import LLMMessage, LLMRouter
from orriven.memory.models import AntiPatternRecord, EpisodeRecord, MicroTaskRecipe
from orriven.tools.executor import parse_json_payload

logger = logging.getLogger(__name__)


@dataclass
class RecalledContext:
    """Historical recipes, episodes, and known issues matched for a new run."""

    recipes: list[MicroTaskRecipe]
    episodes: list[EpisodeRecord]
    antipatterns: list[AntiPatternRecord]


def embed_text_local(text: str, dims: int = 64) -> list[float]:
    """Compute a deterministic normalized trigram/token projection vector."""
    vec = [0.0] * dims
    tokens = re.findall(r"[a-z0-9_]{2,}", text.lower())
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if len(a) != len(b) or not a:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True))


def sqlite_vec_available() -> bool:
    """Return True when the optional `sqlite_vec` extension package is installed."""
    return importlib.util.find_spec("sqlite_vec") is not None


async def compute_embedding(
    text: str,
    *,
    model: str | None = None,
    use_api: bool = False,
    api_base: str | None = None,
    api_key: str | None = None,
) -> list[float]:
    """Compute embedding via LiteLLM when enabled, falling back cleanly to local projection."""
    if use_api and model:
        try:
            import litellm

            kw: dict[str, Any] = {
                "model": model,
                "input": [text[:2000]],
                "timeout": 4.0,
            }
            if api_base:
                kw["api_base"] = api_base
            if api_key:
                kw["api_key"] = api_key
            resp: Any = await litellm.aembedding(**kw)
            vec = resp.data[0]["embedding"]
            if isinstance(vec, list) and vec:
                return [float(x) for x in vec]
        except Exception as exc:
            logger.debug("Embedding API fallback to local projection: %s", exc)
    return embed_text_local(text)


def is_embedding_provider_ready(embedding_model: str) -> bool:
    """Return True when the configured embedding model's provider credentials/base exist."""
    prefix = embedding_model.split("/", 1)[0] if "/" in embedding_model else ""
    spec_key = {"hosted_vllm": "vllm", "cohere_chat": "cohere"}.get(prefix, prefix)
    spec = PROVIDER_CATALOG.get(spec_key)
    if spec is None:
        return False
    if spec.requires_api_key:
        return is_provider_configured(spec)
    return bool(spec.api_base_env and os.environ.get(spec.api_base_env))


async def embed_text_with_router(llm: LLMRouter, text: str) -> list[float]:
    """Compute an embedding vector using settings.llm.embedding_model or local projection."""
    emb_model = (llm.settings.embedding_model or "").strip()
    use_live = (
        bool(emb_model)
        and llm._transport == llm._litellm_transport
        and is_embedding_provider_ready(emb_model)
    )
    if not use_live:
        return embed_text_local(text)
    kwargs = llm.build_litellm_kwargs(
        model=emb_model,
        messages=[],
        temperature=0.0,
        max_tokens=1,
    )
    return await compute_embedding(
        text,
        model=emb_model,
        use_api=True,
        api_base=kwargs.get("api_base"),
        api_key=kwargs.get("api_key"),
    )


class MemoryManager:
    """Retrieves collective knowledge via RRF and consolidates lessons after runs."""

    def __init__(
        self,
        *,
        db: Database,
        llm: LLMRouter,
        event_bus: EventBus,
    ) -> None:
        self.db = db
        self.llm = llm
        self.event_bus = event_bus

    def _embedding_provider_ready(self, embedding_model: str) -> bool:
        return is_embedding_provider_ready(embedding_model)

    async def _embed_text(self, text: str) -> list[float]:
        return await embed_text_with_router(self.llm, text)

    async def recall(self, *, goal: str, domain: str | None = None) -> RecalledContext:
        """Retrieve relevant saved workflows (FTS5 + vector RRF), episodes, and issues."""
        fts_hits = await self.db.search_recipes_fts(goal, limit=12)
        all_candidates = await self.db.list_recipes(
            domain=domain, min_confidence=0.35, limit=50
        )
        if not all_candidates and domain:
            all_candidates = await self.db.list_recipes(min_confidence=0.35, limit=50)

        embeddings = await self.db.list_recipe_embeddings()
        query_vec = await self._embed_text(goal)
        local_query_vec = embed_text_local(goal)

        semantic_scored: list[tuple[float, MicroTaskRecipe]] = []
        for recipe in all_candidates:
            vec = embeddings.get(recipe.recipe_id)
            if vec is None:
                vec = await self._embed_text(f"{recipe.title} {recipe.trigger_pattern}")
            if len(vec) == len(query_vec):
                score = cosine_similarity(query_vec, vec)
            else:
                score = cosine_similarity(
                    local_query_vec,
                    embed_text_local(f"{recipe.title} {recipe.trigger_pattern}"),
                )
            semantic_scored.append((score, recipe))
        semantic_scored.sort(key=lambda item: item[0], reverse=True)

        # Reciprocal Rank Fusion (RRF) weighted by recipe confidence
        rrf_scores: dict[str, float] = {}
        by_id: dict[str, MicroTaskRecipe] = {}
        k = 60.0
        for rank, recipe in enumerate(fts_hits):
            if recipe.confidence < 0.35:
                continue
            by_id[recipe.recipe_id] = recipe
            rrf_scores[recipe.recipe_id] = rrf_scores.get(recipe.recipe_id, 0.0) + 1.0 / (k + rank)

        for rank, (_, recipe) in enumerate(semantic_scored[:12]):
            by_id[recipe.recipe_id] = recipe
            rrf_scores[recipe.recipe_id] = rrf_scores.get(recipe.recipe_id, 0.0) + 1.0 / (k + rank)

        ranked = sorted(
            by_id.values(),
            key=lambda r: rrf_scores.get(r.recipe_id, 0.0) * (0.5 + 0.5 * r.confidence),
            reverse=True,
        )[:5]

        episodes = await self.db.list_episodes(domain=domain, limit=5)
        antipatterns = await self.db.list_antipatterns(domain=domain, limit=5)
        return RecalledContext(
            recipes=ranked,
            episodes=episodes,
            antipatterns=antipatterns,
        )

    async def penalize_applied_recipes(self, recipes: list[MicroTaskRecipe]) -> None:
        """Lower confidence on recipes that accompanied a failed/rejected task node."""
        for recipe in recipes:
            recipe.failure_count += 1
            recipe.confidence = max(0.10, recipe.confidence - 0.15)
            recipe.last_used_at = utc_now()
            await self.db.upsert_recipe(recipe)

    async def consolidate_run(
        self,
        *,
        run: TaskRun,
        nodes: list[TaskNode],
        evaluations: list[EvaluationRecord],
        winning_blueprint_ids: list[str],
        duration_s: float,
        group_topology: str = "parallel_swarm",
    ) -> None:
        """Distill EpisodeRecord, MicroTaskRecipes, and AntiPatterns from a completed run."""
        avg_score = (
            sum(ev.composite_score for ev in evaluations) / len(evaluations)
            if evaluations
            else 0.0
        )
        dag_summary = " -> ".join(f"{n.category}:{n.title[:30]}" for n in nodes[:8])
        episode = EpisodeRecord(
            task_run_id=run.task_run_id,
            domain=run.domain,
            goal_summary=run.goal[:200],
            dag_template_summary=dag_summary,
            group_topology=group_topology,
            winning_blueprint_ids=winning_blueprint_ids,
            composite_score=avg_score,
            duration_s=duration_s,
            total_cost_usd=run.spent_usd,
        )
        await self.db.insert_episode(episode)

        eval_by_node = {ev.task_node_id: ev for ev in evaluations}
        recipes_added = 0
        for node in nodes:
            ev = eval_by_node.get(node.node_id)
            if ev is None:
                continue
            if ev.verdict == "accept" and ev.composite_score >= 0.80:
                recipe = await self._distill_recipe(run=run, node=node, evaluation=ev)
                await self.db.upsert_recipe(recipe)
                vec = await self._embed_text(
                    f"{recipe.title} {recipe.trigger_pattern} {' '.join(recipe.steps)}"
                )
                await self.db.upsert_recipe_embedding(recipe.recipe_id, vec)
                recipes_added += 1
            elif ev.verdict == "reject" or ev.failure_tags:
                for tag in ev.failure_tags or ["task_rejected"]:
                    anti = AntiPatternRecord(
                        domain=run.domain,
                        category=node.category,
                        title=f"Avoid {tag.replace('_', ' ')} in {node.category}",
                        failure_tags=[tag],
                        avoidance_rule=(
                            "; ".join(ev.evidence[:2])
                            or f"Verify {node.title} acceptance criteria before submitting."
                        )[:240],
                    )
                    await self.db.upsert_antipattern(anti)

        await self.db.prune_weak_recipes(min_confidence=0.35)
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=run.task_run_id,
                event_type="memory_consolidated",
                source_id="orriven",
                summary=(
                    f"Saved run summary and {recipes_added} reusable workflow(s) to memory."
                ),
                payload={"recipes_added": recipes_added, "avg_score": avg_score},
            )
        )

    async def _distill_recipe(
        self,
        *,
        run: TaskRun,
        node: TaskNode,
        evaluation: EvaluationRecord,
    ) -> MicroTaskRecipe:
        """Distill a generalized reusable MicroTaskRecipe from a strong TaskNode."""
        existing = await self.db.search_recipes_fts(node.title, limit=3)
        node_tokens = set(re.findall(r"[a-z0-9_]{2,}", node.title.lower()))
        for cand in existing:
            if cand.category == node.category and cand.domain == run.domain:
                cand_tokens = set(
                    re.findall(r"[a-z0-9_]{2,}", f"{cand.title} {cand.trigger_pattern}".lower())
                )
                union = node_tokens | cand_tokens
                sim = len(node_tokens & cand_tokens) / len(union) if union else 0.0
                if sim >= 0.45:
                    cand.success_count += 1
                    cand.confidence = min(0.99, cand.confidence + 0.03)
                    cand.last_used_at = utc_now()
                    return cand

        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content=(
                        "Distill a reusable, project-agnostic workflow recipe from a successful "
                        "micro-task. Never include secrets or machine paths. Reply with JSON keys: "
                        "'title', 'trigger_pattern', 'steps' (list of 3-5 strings), "
                        "'pitfalls_to_avoid' (list), 'verification_checks' (list)."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=(
                        f"Domain: {run.domain}\nCategory: {node.category}\n"
                        f"Task: {node.title}\nDescription: {node.description}\n"
                        f"Criteria: {', '.join(node.acceptance_criteria)}\n"
                        f"Evidence: {', '.join(evaluation.evidence[:3])}"
                    ),
                ),
            ],
            tier="fast_worker",
            temperature=0.2,
        )
        parsed = parse_json_payload(resp.content) or {}
        return MicroTaskRecipe(
            domain=run.domain,
            category=node.category,
            title=str(parsed.get("title") or node.title)[:120],
            trigger_pattern=str(parsed.get("trigger_pattern") or node.description or node.title)[
                :200
            ],
            steps=[str(s) for s in (parsed.get("steps") or [node.title])][:6],
            pitfalls_to_avoid=[str(p) for p in (parsed.get("pitfalls_to_avoid") or [])][:4],
            verification_checks=[
                str(c) for c in (parsed.get("verification_checks") or node.acceptance_criteria)
            ][:4],
            confidence=max(0.75, min(0.95, evaluation.composite_score)),
        )
