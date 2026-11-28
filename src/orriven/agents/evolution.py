"""Agent Registry, birth self-naming, evolutionary selection, and mutation."""

from __future__ import annotations

import asyncio
import random
import re
from pathlib import Path
from typing import Literal

from orriven.agents.models import AgentBlueprint, LifecycleState, compute_bayesian_rating
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.models import EvaluationRecord, TaskNode, utc_now
from orriven.db.database import Database
from orriven.llm.router import LLMMessage, LLMRouter
from orriven.skills.registry import SkillRegistry
from orriven.tools.executor import parse_json_payload

DEFAULT_ALLOWED_TOOLS = [
    "list_dir",
    "read_file",
    "write_file",
    "create_dir",
    "delete_file",
    "edit_file",
    "search_files",
    "load_skill",
    "web_search",
    "web_fetch",
    "run_command",
    "pc_inspect",
    "pc_desktop",
    "browser_tabs",
    "browser_interact",
    "read_blackboard",
    "write_blackboard",
    "send_message",
    "request_reassignment",
    "submit_work",
    "scratch_workspace",
    "share_folder",
    "access_shared_folder",
    "organize_collective",
    "divide_role",
    "mcp_*",
    "mcp_resource",
]

FALLBACK_NAMES = [
    "Clara",
    "Julian",
    "Nadia",
    "Theo",
    "Maya",
    "Tariq",
    "Hannah",
    "Samir",
    "Elena",
    "Marcus",
    "Nora",
    "Jonas",
    "Tamar",
    "Kestrel",
    "Rowan",
    "Sable",
    "Vesper",
    "Alder",
    "Linden",
    "Bramble",
    "Corvus",
    "Harbor",
    "Wren",
    "Cedric",
    "Iris",
    "Felix",
    "Linnea",
    "Oscar",
    "Vera",
    "Caleb",
    "Maren",
    "Soren",
]


def _sanitize_chosen_name(raw_name: str, existing_names: set[str]) -> str:
    """Normalize self-chosen name and choose a genuinely different name on collision."""
    lower_existing = {n.lower() for n in existing_names if n}
    cleaned = re.sub(r"[^A-Za-z-]", "", raw_name.strip()).strip("-")[:24]
    if cleaned and cleaned.lower() not in lower_existing:
        return cleaned
    unused = next((n for n in FALLBACK_NAMES if n.lower() not in lower_existing), None)
    if unused is not None:
        return unused
    base = cleaned or "Agent"
    idx = 2
    while f"{base}-{idx}".lower() in lower_existing:
        idx += 1
    return f"{base}-{idx}"


def _keyword_match_score(node: TaskNode, bp: AgentBlueprint) -> float:
    """Compute lightweight overlap score between a TaskNode and AgentBlueprint tags."""
    if bp.category == node.category:
        base = 0.60
    elif bp.category.split("_")[0] == node.category.split("_")[0]:
        base = 0.30
    else:
        base = 0.0
    text = f"{node.title} {node.description}".lower()
    tag_hits = sum(1 for tag in bp.tags if tag.lower() in text)
    return min(1.0, base + min(0.40, tag_hits * 0.12))


class EvolutionEngine:
    """Manages blueprint selection, synthesis, self-naming, scoring updates, and retirement."""

    def __init__(
        self,
        *,
        db: Database,
        llm: LLMRouter,
        event_bus: EventBus,
        skill_registry: SkillRegistry | None = None,
    ) -> None:
        self.db = db
        self.llm = llm
        self.event_bus = event_bus
        self.skills = skill_registry or SkillRegistry()
        self._run_locks: dict[str, asyncio.Lock] = {}
        self._reserved_names: dict[str, set[str]] = {}
        self._claimed_bps: dict[str, set[str]] = {}

    def clear_run_state(self, task_run_id: str) -> None:
        """Release per-run name and blueprint reservations when a run completes."""
        self._run_locks.pop(task_run_id, None)
        self._reserved_names.pop(task_run_id, None)
        self._claimed_bps.pop(task_run_id, None)

    async def _prepare_selection(
        self,
        *,
        task_run_id: str,
        node: TaskNode,
        domain: str,
        exploration_rate: float,
        avoid_blueprint_ids: set[str] | None,
    ) -> tuple[AgentBlueprint | None, AgentBlueprint | None, set[str], list[AgentBlueprint]]:
        claimed = self._claimed_bps.setdefault(task_run_id, set())
        avoid = set(avoid_blueprint_ids or ()) | claimed
        all_bps = await self.db.list_blueprints(include_destructed=True)
        pool = [
            bp
            for bp in all_bps
            if bp.lifecycle_state != "destructed"
            and bp.blueprint_id not in avoid
            and bp.lifecycle_state != "probation"
        ]

        scored: list[tuple[float, AgentBlueprint]] = []
        for bp in pool:
            match = _keyword_match_score(node, bp)
            if match < 0.25 and domain not in bp.domains and "general" not in bp.domains:
                continue
            fitness = 0.6 * bp.bayesian_rating + 0.4 * bp.ema_score
            total = 0.55 * fitness + 0.45 * match
            scored.append((total, bp))

        scored.sort(key=lambda item: item[0], reverse=True)
        explore = random.random() < exploration_rate

        if scored and not explore and scored[0][0] >= 0.48:
            winner = scored[0][1]
            claimed.add(winner.blueprint_id)
            return winner, None, set(), []

        reserved = self._reserved_names.setdefault(task_run_id, set())
        existing_names = {bp.chosen_name for bp in all_bps if bp.chosen_name} | reserved
        retired_same_cat = [
            bp
            for bp in all_bps
            if bp.lifecycle_state == "destructed" and bp.category == node.category
        ][:4]
        return None, (scored[0][1] if scored else None), existing_names, retired_same_cat

    async def select_or_synthesize(
        self,
        *,
        task_run_id: str,
        node: TaskNode,
        domain: str,
        exploration_rate: float = 0.15,
        avoid_blueprint_ids: set[str] | None = None,
    ) -> AgentBlueprint:
        """Pick a proven specialist or synthesize & self-name one without serializing LLM calls."""
        lock = self._run_locks.setdefault(task_run_id, asyncio.Lock())
        async with lock:
            chosen, parent_bp, existing_names, retired_same_cat = await self._prepare_selection(
                task_run_id=task_run_id,
                node=node,
                domain=domain,
                exploration_rate=exploration_rate,
                avoid_blueprint_ids=avoid_blueprint_ids,
            )
            if chosen is not None:
                if "browser_tabs" in chosen.allowed_tools:
                    for net_tool in ("web_search", "web_fetch"):
                        if net_tool not in chosen.allowed_tools:
                            chosen.allowed_tools.append(net_tool)
                return chosen

        # Synthesize & wake outside the run lock so all ready wave specialists launch concurrently.
        blueprint = await self.synthesize_blueprint(
            task_run_id=task_run_id,
            node=node,
            domain=domain,
            parent_blueprint=parent_bp,
            existing_names_override=existing_names,
            retired_same_cat_override=retired_same_cat,
            persist=False,
        )

        async with lock:
            all_now = await self.db.list_blueprints(include_destructed=True)
            reserved = self._reserved_names.setdefault(task_run_id, set())
            taken = {bp.chosen_name for bp in all_now if bp.chosen_name} | reserved
            blueprint.chosen_name = _sanitize_chosen_name(blueprint.chosen_name, taken)
            reserved.add(blueprint.chosen_name)
            self._claimed_bps.setdefault(task_run_id, set()).add(blueprint.blueprint_id)
            await self.db.upsert_blueprint(blueprint)

        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="agent_named",
                source_id=blueprint.blueprint_id,
                summary=f"{blueprint.chosen_name} registered as {blueprint.category}.",
                payload={
                    "blueprint_id": blueprint.blueprint_id,
                    "chosen_name": blueprint.chosen_name,
                    "category": blueprint.category,
                },
            )
        )
        return blueprint

    async def synthesize_blueprint(
        self,
        *,
        task_run_id: str,
        node: TaskNode,
        domain: str,
        parent_blueprint: AgentBlueprint | None = None,
        existing_names_override: set[str] | None = None,
        retired_same_cat_override: list[AgentBlueprint] | None = None,
        persist: bool = True,
        project_root: Path | None = None,
    ) -> AgentBlueprint:
        """Synthesize a tailored AgentBlueprint and trigger wake_and_self_name."""
        if existing_names_override is None or retired_same_cat_override is None:
            all_existing = await self.db.list_blueprints(include_destructed=True)
            existing_names = {bp.chosen_name for bp in all_existing if bp.chosen_name}
            retired_same_cat = [
                bp
                for bp in all_existing
                if bp.lifecycle_state == "destructed" and bp.category == node.category
            ][:4]
        else:
            existing_names = set(existing_names_override)
            retired_same_cat = retired_same_cat_override
        tombstone_hint = ""
        if retired_same_cat:
            retired_rules = [r for bp in retired_same_cat for r in bp.operating_rules[:2]]
            tombstone_hint = (
                "\nPrior agents retired in this category ("
                + ", ".join(bp.chosen_name for bp in retired_same_cat)
                + "); strengthen guardrails beyond rules: "
                + "; ".join(retired_rules[:4])
                + "\n"
            )

        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="log_line",
                source_id="orriven",
                summary=(
                    f"Synthesizing specialist blueprint for '{node.title}' "
                    f"({self.llm.profile_for_tier('architect').model})..."
                ),
            )
        )

        skill_matches = self.skills.resolve_for_task(
            goal=f"{node.title} {node.description}",
            domain=domain,
            category=node.category,
            project_root=project_root,
            limit=2,
        )
        primary_skill = skill_matches[0].skill if skill_matches else None
        skill_hint = ""
        if primary_skill is not None:
            craft_preview = "; ".join(primary_skill.craft_principles[:3])
            anti_preview = "; ".join(primary_skill.anti_slop_rules[:2])
            skill_hint = (
                f"\nPrimary Skill Anchor [{primary_skill.name} / {primary_skill.skill_id}]:\n"
                f"- Craft: {craft_preview}\n"
                f"- Anti-Slop: {anti_preview}\n"
            )

        prompt = (
            "Design a specialized AI worker agent for this micro-task.\n"
            f"Domain: {domain}\n"
            f"Category: {node.category}\n"
            f"Task title: {node.title}\n"
            f"Task description: {node.description}\n"
            f"Acceptance criteria: {', '.join(node.acceptance_criteria)}"
            f"{skill_hint}"
            f"{tombstone_hint}\n\n"
            "Return JSON with keys:\n"
            "- slug_name: short hyphenated technical slug (e.g. 'python-cli-builder')\n"
            "- tags: list of 3-6 concise lowercase capability tags\n"
            "- model_tier: one of 'architect', 'specialist', 'fast_worker'\n"
            "- system_prompt: focused craft instructions grounded in concrete engineering/domain "
            "standards (no generic fluff)\n"
            "- operating_rules: list of 3-5 concrete anti-slop & verification rules\n"
        )

        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content=(
                        "You are Orriven's agent architect. Reply with valid JSON only. "
                        "Keep instructions clear, practical, selective (agents only present "
                        "verified work earning Orriven's reward; low-scoring agents are "
                        "destroyed), and free of fluff."
                    ),
                ),
                LLMMessage(role="user", content=prompt),
            ],
            tier="architect",
            temperature=0.35,
        )
        parsed = parse_json_payload(resp.content) or {}
        slug = str(parsed.get("slug_name") or f"{node.category}-specialist").strip()
        raw_tier = str(parsed.get("model_tier") or "specialist")
        model_tier: Literal["architect", "specialist", "fast_worker"] = (
            raw_tier
            if raw_tier in ("architect", "specialist", "fast_worker")
            else "specialist"  # type: ignore[assignment]
        )

        sys_prompt = str(
            parsed.get("system_prompt")
            or f"You are a focused {node.category} specialist completing {node.title}."
        )
        raw_rules = [
            str(r).strip()
            for r in (parsed.get("operating_rules") or [])
            if str(r).strip()
        ]
        raw_tags = [
            str(t).strip().lower()
            for t in (parsed.get("tags") or [node.category, domain])
            if str(t).strip()
        ]
        if primary_skill is not None:
            for anchor_rule in (
                *primary_skill.craft_principles[:2],
                *primary_skill.anti_slop_rules[:1],
            ):
                if anchor_rule not in raw_rules:
                    raw_rules.append(anchor_rule)
            if primary_skill.skill_id not in raw_tags:
                raw_tags.append(primary_skill.skill_id)
        chosen_name, identity_statement = await self._wake_and_self_name(
            category=node.category,
            domain=domain,
            system_prompt=sys_prompt,
            existing_names=existing_names,
            task_title=node.title,
        )

        blueprint = AgentBlueprint(
            name=slug[:48],
            chosen_name=chosen_name,
            identity_statement=identity_statement,
            version=(parent_blueprint.version + 1) if parent_blueprint else 1,
            parent_blueprint_id=parent_blueprint.blueprint_id if parent_blueprint else None,
            category=node.category,
            tags=raw_tags[:8],
            domains=[domain],
            system_prompt=sys_prompt,
            operating_rules=raw_rules[:6],
            allowed_tools=list(DEFAULT_ALLOWED_TOOLS),
            model_tier=model_tier,
        )
        if persist:
            await self.db.upsert_blueprint(blueprint)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=task_run_id,
                    event_type="agent_named",
                    source_id=blueprint.blueprint_id,
                    summary=f"{blueprint.chosen_name} registered as {blueprint.category}.",
                    payload={
                        "blueprint_id": blueprint.blueprint_id,
                        "chosen_name": blueprint.chosen_name,
                        "category": blueprint.category,
                    },
                )
            )
        return blueprint

    async def _wake_and_self_name(
        self,
        *,
        category: str,
        domain: str,
        system_prompt: str,
        existing_names: set[str],
        task_title: str = "",
    ) -> tuple[str, str]:
        """Wake a newly created agent so it picks its own unique name and work summary."""
        lower_existing = {n.lower() for n in existing_names if n}
        rejected_hint = ""
        parsed: dict[str, object] = {}

        for _attempt in range(2):
            taken_list = ", ".join(sorted(existing_names)[:50]) or "none"
            resp = await self.llm.complete(
                [
                    LLMMessage(
                        role="system",
                        content=(
                            "You are a newly created specialist agent waking up for the first "
                            "time. Name yourself with one unique, natural single-word first name "
                            "(no numbers, no suffixes, no sci-fi titles, no generic clichés like "
                            "Aria) and write a one-sentence summary of what you focus on. "
                            "Reply in JSON with keys 'chosen_name' and 'identity_statement'."
                        ),
                    ),
                    LLMMessage(
                        role="user",
                        content=(
                            f"Category: {category}\nDomain: {domain}\n"
                            + (f"Assigned task: {task_title}\n" if task_title else "")
                            + f"Your role: {system_prompt[:240]}\n"
                            + "Already taken teammate names (DO NOT use any of these): "
                            + f"{taken_list}\n"
                            + rejected_hint
                        ),
                    ),
                ],
                tier="fast_worker",
                temperature=0.9,
            )
            parsed = parse_json_payload(resp.content) or {}
            candidate = re.sub(
                r"[^A-Za-z-]", "", str(parsed.get("chosen_name") or "").strip()
            ).strip("-")[:24]
            if candidate and candidate.lower() not in lower_existing:
                break
            if candidate:
                rejected_hint = (
                    f"'{candidate}' is already taken. Pick a completely different name."
                )

        chosen = _sanitize_chosen_name(str(parsed.get("chosen_name") or ""), existing_names)
        statement = str(
            parsed.get("identity_statement")
            or f"Handles {category} tasks reliably for {domain} projects."
        ).strip()[:200]
        return chosen, statement

    async def record_outcome(
        self,
        *,
        task_run_id: str,
        blueprint: AgentBlueprint,
        evaluation: EvaluationRecord,
        tokens_used: int,
    ) -> AgentBlueprint:
        """Update cumulative fitness stats and apply keep / probation / destruct transitions."""
        prev_runs = blueprint.runs_count
        total_score_before = blueprint.bayesian_rating * (3 + prev_runs) - 3 * 0.55
        new_runs = prev_runs + 1
        new_total = total_score_before + evaluation.composite_score

        blueprint.runs_count = new_runs
        if evaluation.verdict == "accept":
            blueprint.accept_count += 1
        elif evaluation.verdict == "reject":
            blueprint.reject_count += 1

        alpha = 0.35
        blueprint.ema_score = (
            evaluation.composite_score
            if prev_runs == 0
            else (1 - alpha) * blueprint.ema_score + alpha * evaluation.composite_score
        )
        blueprint.bayesian_rating = compute_bayesian_rating(new_total, new_runs)
        if evaluation.calibration_score is not None:
            blueprint.calibration_score = (
                evaluation.calibration_score
                if prev_runs == 0
                else 0.7 * blueprint.calibration_score + 0.3 * evaluation.calibration_score
            )
        blueprint.avg_token_cost = (
            (blueprint.avg_token_cost * prev_runs + tokens_used) / new_runs
        )

        old_state = blueprint.lifecycle_state
        new_state = self._next_lifecycle_state(blueprint)
        blueprint.lifecycle_state = new_state
        blueprint.updated_at = utc_now()
        await self.db.upsert_blueprint(blueprint)

        if new_state != old_state:
            if new_state in ("proven", "elite"):
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="agent_promoted",
                        source_id=blueprint.blueprint_id,
                        summary=f"{blueprint.chosen_name} promoted to {new_state}.",
                        payload={"blueprint_id": blueprint.blueprint_id, "state": new_state},
                    )
                )
            elif new_state == "destructed":
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="agent_destructed",
                        source_id=blueprint.blueprint_id,
                        summary=(
                            f"{blueprint.chosen_name} retired after sustained low scores "
                            f"({blueprint.ema_score:.2f})."
                        ),
                        payload={
                            "blueprint_id": blueprint.blueprint_id,
                            "failure_tags": evaluation.failure_tags,
                        },
                    )
                )

        return blueprint

    async def reconcile_human_feedback(
        self,
        *,
        task_run_id: str,
        blueprint: AgentBlueprint,
        previous_eval: EvaluationRecord,
        updated_eval: EvaluationRecord,
    ) -> AgentBlueprint:
        """Adjust fitness metrics when human feedback updates an already-counted run."""
        prev_runs = max(1, blueprint.runs_count)
        total_score = blueprint.bayesian_rating * (3 + prev_runs) - 3 * 0.55
        adjusted_total = max(
            0.0, total_score - previous_eval.composite_score + updated_eval.composite_score
        )

        if previous_eval.verdict != updated_eval.verdict:
            if previous_eval.verdict == "accept":
                blueprint.accept_count = max(0, blueprint.accept_count - 1)
            elif previous_eval.verdict == "reject":
                blueprint.reject_count = max(0, blueprint.reject_count - 1)
            if updated_eval.verdict == "accept":
                blueprint.accept_count += 1
            elif updated_eval.verdict == "reject":
                blueprint.reject_count += 1

        alpha = 0.35
        blueprint.ema_score = max(
            0.0,
            min(
                1.0,
                blueprint.ema_score
                + alpha * (updated_eval.composite_score - previous_eval.composite_score),
            ),
        )
        blueprint.bayesian_rating = compute_bayesian_rating(adjusted_total, prev_runs)
        old_state = blueprint.lifecycle_state
        new_state = self._next_lifecycle_state(blueprint)
        blueprint.lifecycle_state = new_state
        blueprint.updated_at = utc_now()
        await self.db.upsert_blueprint(blueprint)

        if new_state != old_state:
            event_type = (
                "agent_promoted"
                if new_state in ("proven", "elite")
                else "agent_destructed"
                if new_state == "destructed"
                else None
            )
            if event_type is not None:
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type=event_type,
                        source_id=blueprint.blueprint_id,
                        summary=(
                            f"{blueprint.chosen_name} transitioned to {new_state} "
                            "after human feedback."
                        ),
                        payload={"blueprint_id": blueprint.blueprint_id, "state": new_state},
                    )
                )
        return blueprint

    def _next_lifecycle_state(self, bp: AgentBlueprint) -> LifecycleState:
        """Evaluate survival, promotion, probation, or destruction rules."""
        if bp.pinned:
            if bp.lifecycle_state in ("probation", "destructed"):
                return "proven"
            return bp.lifecycle_state

        state = bp.lifecycle_state
        if state == "candidate":
            if bp.runs_count >= 3 and bp.ema_score >= 0.78:
                return "proven"
            if bp.runs_count >= 3 and bp.ema_score < 0.52:
                return "probation"
            return "candidate"

        if state == "proven":
            if bp.runs_count >= 8 and bp.ema_score >= 0.88:
                return "elite"
            if bp.ema_score < 0.62:
                return "probation"
            return "proven"

        if state == "elite":
            if bp.ema_score < 0.62:
                return "probation"
            return "elite"

        if state == "probation":
            if bp.ema_score >= 0.72:
                return "proven"
            if bp.reject_count >= 2 or bp.ema_score < 0.60:
                return "destructed"
            return "probation"

        return state

    async def mutate_replacement(
        self,
        *,
        task_run_id: str,
        failed_bp: AgentBlueprint,
        node: TaskNode,
        failure_tags: list[str],
    ) -> AgentBlueprint:
        """Create an improved v(k+1) blueprint addressing observed failure tags."""
        all_existing = await self.db.list_blueprints(include_destructed=True)
        existing_names = {bp.chosen_name for bp in all_existing}

        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content=(
                        "You are improving a retired agent blueprint. Return JSON with "
                        "'system_prompt', 'operating_rules' (list), and 'model_tier'."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=(
                        f"Old prompt: {failed_bp.system_prompt}\n"
                        f"Old rules: {failed_bp.operating_rules}\n"
                        f"Failure tags: {failure_tags}\n"
                        f"Next task: {node.title} ({node.description})"
                    ),
                ),
            ],
            tier="architect",
        )
        parsed = parse_json_payload(resp.content) or {}
        chosen_name, statement = await self._wake_and_self_name(
            category=failed_bp.category,
            domain=failed_bp.domains[0] if failed_bp.domains else "general",
            system_prompt=str(parsed.get("system_prompt") or failed_bp.system_prompt),
            existing_names=existing_names,
        )
        raw_tier = str(parsed.get("model_tier") or failed_bp.model_tier)
        tier: Literal["architect", "specialist", "fast_worker"] = (
            raw_tier
            if raw_tier in ("architect", "specialist", "fast_worker")
            else failed_bp.model_tier  # type: ignore[assignment]
        )

        child = AgentBlueprint(
            name=f"{failed_bp.name}-v{failed_bp.version + 1}"[:48],
            chosen_name=chosen_name,
            identity_statement=statement,
            version=failed_bp.version + 1,
            parent_blueprint_id=failed_bp.blueprint_id,
            category=failed_bp.category,
            tags=list(failed_bp.tags),
            domains=list(failed_bp.domains),
            system_prompt=str(parsed.get("system_prompt") or failed_bp.system_prompt),
            operating_rules=[
                str(r) for r in (parsed.get("operating_rules") or failed_bp.operating_rules)
            ][:8],
            allowed_tools=list(failed_bp.allowed_tools),
            model_tier=tier,
        )
        await self.db.upsert_blueprint(child)
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="agent_named",
                source_id=child.blueprint_id,
                summary=(
                    f"{child.chosen_name} created to replace {failed_bp.chosen_name}."
                ),
                payload={"blueprint_id": child.blueprint_id, "parent_id": failed_bp.blueprint_id},
            )
        )
        return child

    async def crossover_elites(
        self,
        *,
        task_run_id: str,
        parent_a: AgentBlueprint,
        parent_b: AgentBlueprint,
        node: TaskNode,
        domain: str,
    ) -> AgentBlueprint:
        """Breed two proven/elite blueprints into a cross-domain specialist."""
        all_existing = await self.db.list_blueprints(include_destructed=True)
        existing_names = {bp.chosen_name for bp in all_existing}

        combined_rules = list(dict.fromkeys([*parent_a.operating_rules, *parent_b.operating_rules]))
        combined_tags = list(dict.fromkeys([*parent_a.tags, *parent_b.tags]))[:8]
        blended_prompt = (
            f"{parent_a.system_prompt}\n\nAdditional verification & discipline:\n"
            f"{parent_b.system_prompt[:400]}"
        )
        chosen_name, statement = await self._wake_and_self_name(
            category=node.category,
            domain=domain,
            system_prompt=blended_prompt,
            existing_names=existing_names,
        )
        hybrid = AgentBlueprint(
            name=f"{parent_a.chosen_name.lower()}-{parent_b.chosen_name.lower()}-hybrid"[:48],
            chosen_name=chosen_name,
            identity_statement=statement,
            version=max(parent_a.version, parent_b.version) + 1,
            parent_blueprint_id=parent_a.blueprint_id,
            category=node.category,
            tags=combined_tags,
            domains=list(dict.fromkeys([domain, *parent_a.domains, *parent_b.domains]))[:4],
            system_prompt=blended_prompt,
            operating_rules=combined_rules[:8],
            allowed_tools=list(dict.fromkeys([*parent_a.allowed_tools, *parent_b.allowed_tools])),
            model_tier=parent_a.model_tier,
        )
        await self.db.upsert_blueprint(hybrid)
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="agent_named",
                source_id=hybrid.blueprint_id,
                summary=(
                    f"{hybrid.chosen_name} synthesized from "
                    f"{parent_a.chosen_name} + {parent_b.chosen_name}."
                ),
                payload={"blueprint_id": hybrid.blueprint_id},
            )
        )
        return hybrid
