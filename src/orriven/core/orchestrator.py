"""Main Orriven Orchestrator & Neuro-Overseer coordinating live TaskRuns."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast

from orriven.agents.cognition import AgentRuntime
from orriven.agents.collective import WorkspaceACLManager
from orriven.agents.comms import Blackboard, CommsBus
from orriven.agents.evolution import EvolutionEngine
from orriven.agents.models import (
    AccessTier,
    AgentBlueprint,
    AgentGroup,
    AgentInstance,
    GroupTopology,
    ReassignmentRequest,
)
from orriven.core.config import (
    AutonomyMode,
    OrrivenSettings,
    init_project_workspace,
    is_llm_ready,
    load_project_config,
)
from orriven.core.events import EventBus, EventType, OrrivenEvent
from orriven.core.models import (
    ChatAttachment,
    DomainKind,
    EvaluationRecord,
    NeuroControlSignal,
    SessionMessage,
    TaskNode,
    TaskRun,
    new_id,
    utc_now,
)
from orriven.core.planner import VALID_DOMAINS, TaskDecomposer, normalize_domain_for_goal
from orriven.core.scorer import MultiSignalScorer
from orriven.db.database import Database
from orriven.llm.router import (
    LLMMessage,
    LLMResponse,
    LLMRouter,
    has_active_retry_scope,
    llm_retry_scope,
    llm_usage_scope,
)
from orriven.memory.engine import MemoryManager
from orriven.memory.models import AntiPatternRecord, MicroTaskRecipe
from orriven.skills.registry import SkillRegistry, detect_workspace_stack
from orriven.tools.attachments import (
    build_multimodal_user_content,
    retrieve_relevant_attachment_context,
)
from orriven.tools.executor import AGENT_TOOLS_SCHEMA, ToolExecutor, parse_json_payload
from orriven.tools.mcp_bridge import MCPBridge, discover_mcp_servers
from orriven.tools.pc_browser import BrowserHub, PCTools
from orriven.tools.pc_desktop import DesktopTools
from orriven.tools.web_research import WebResearchClient
from orriven.workspace.models import ChangeProposal
from orriven.workspace.providers import (
    GitWorkspaceProvider,
    WorkspaceManager,
    WorkspaceProvider,
)

logger = logging.getLogger(__name__)


class RunController:
    """Live runtime control handle for an active TaskRun."""

    def __init__(self, task_run_id: str) -> None:
        self.task_run_id = task_run_id
        self.neuro_signal = NeuroControlSignal()
        self.group_signals: dict[str, NeuroControlSignal] = {}
        self.instance_signals: dict[str, NeuroControlSignal] = {}
        self.steering_notes: list[str] = []
        self.pending_resteer = False
        self.executive_notes: list[str] = []
        self.completed_outcomes: dict[str, str] = {}
        self.preferred_blueprints: dict[str, str] = {}
        self.blackboard: Blackboard | None = None
        self.comms: CommsBus | None = None
        self.acl_manager: WorkspaceACLManager | None = None
        self.cancelled = False
        self.budget_warned = False
        self.active_blueprint_ids: set[str] = set()
        self.blueprint_spawn_counts: dict[str, int] = {}
        self.prompt_tokens: int = 0
        self.completion_tokens: int = 0
        self.total_tokens: int = 0
        self.cost_usd: float = 0.0
        self.pending_added_nodes: list[TaskNode] = []
        self.wake_scheduler_event: asyncio.Event = asyncio.Event()
        self._active_project_root: Path | None = None
        self._active_domain: DomainKind = "general"
        self._active_goal: str = ""
        self._proposal_waiters: dict[str, asyncio.Event] = {}
        self._proposal_decisions: dict[str, tuple[bool, str | None]] = {}

    def next_blueprint_seq(self, blueprint_id: str) -> int:
        """Return monotonic per-run spawn sequence for distinct instance display names."""
        nxt = self.blueprint_spawn_counts.get(blueprint_id, 0) + 1
        self.blueprint_spawn_counts[blueprint_id] = nxt
        return nxt

    def resolve_signal(self, group_id: str | None, instance_id: str | None) -> NeuroControlSignal:
        """Resolve effective NeuroControlSignal prioritizing instance > group > global."""
        if instance_id and instance_id in self.instance_signals:
            return self.instance_signals[instance_id]
        if group_id and group_id in self.group_signals:
            return self.group_signals[group_id]
        return self.neuro_signal

    def wait_for_proposal(self, proposal_id: str) -> asyncio.Event:
        evt = asyncio.Event()
        self._proposal_waiters[proposal_id] = evt
        return evt

    def decide_proposal(
        self, proposal_id: str, *, approved: bool, notes: str | None = None
    ) -> bool:
        self._proposal_decisions[proposal_id] = (approved, notes)
        waiter = self._proposal_waiters.get(proposal_id)
        if waiter is not None:
            waiter.set()
            return True
        return False

    def get_decision(self, proposal_id: str) -> tuple[bool, str | None] | None:
        return self._proposal_decisions.get(proposal_id)


class Orchestrator:
    """Coordinates planning, agent creation, workspaces, scoring, and evolution."""

    def __init__(
        self,
        *,
        settings: OrrivenSettings,
        db: Database,
        llm: LLMRouter,
        event_bus: EventBus,
    ) -> None:
        self.settings = settings
        self.db = db
        self.llm = llm
        self.event_bus = event_bus
        self.skills = SkillRegistry(home_dir=settings.home_dir)
        self.memory = MemoryManager(db=db, llm=llm, event_bus=event_bus)
        self.planner = TaskDecomposer(llm=llm, skill_registry=self.skills)
        self.scorer = MultiSignalScorer(llm=llm, skill_registry=self.skills)
        self.evolution = EvolutionEngine(
            db=db, llm=llm, event_bus=event_bus, skill_registry=self.skills
        )
        self.active_runs: dict[str, RunController] = {}
        self.active_browser_hubs: dict[str, BrowserHub] = {}
        self.last_browser_hub: BrowserHub | None = None
        self.llm.add_usage_listener(self._record_llm_usage)
        self.llm.add_retry_listener(self._record_llm_retry)

    def _collect_browser_hubs(self) -> list[tuple[str, BrowserHub]]:
        seen: set[int] = set()
        items: list[tuple[str, BrowserHub]] = []
        for run_id, hub in self.active_browser_hubs.items():
            seen.add(id(hub))
            items.append((run_id, hub))
        if self.last_browser_hub is not None and id(self.last_browser_hub) not in seen:
            items.append((self.last_browser_hub.task_run_id or "", self.last_browser_hub))
        return items

    def get_browser_state(self) -> dict[str, Any]:
        """Return live tracked Orriven-controlled browser windows & tabs across active hubs."""
        hubs = self._collect_browser_hubs()
        if not hubs:
            return {
                "connected": False,
                "browser": "",
                "engine": "",
                "windows": [],
                "tabs": [],
                "locked_count": 0,
            }
        windows: list[dict[str, Any]] = []
        tabs: list[dict[str, Any]] = []
        connected = False
        browser_name = ""
        engine = ""
        for run_id, hub in hubs:
            snap = hub.snapshot_control_state()
            if snap.get("connected"):
                connected = True
                browser_name = str(snap.get("browser") or browser_name)
                engine = str(snap.get("engine") or engine)
            for w in snap.get("windows") or []:
                windows.append({**w, "task_run_id": run_id})
            for t in snap.get("tabs") or []:
                tabs.append({**t, "task_run_id": run_id})
        locked_count = sum(1 for w in windows if w.get("user_locked"))
        return {
            "connected": connected,
            "browser": browser_name,
            "engine": engine,
            "windows": windows,
            "tabs": tabs,
            "locked_count": locked_count,
        }

    async def set_browser_window_lock(
        self, window_id: str, *, locked: bool, mode: str | None = None
    ) -> dict[str, Any] | None:
        """Toggle user-input locking on a controlled browser window by window_id."""
        for _, hub in self._collect_browser_hubs():
            try:
                return await hub.set_window_lock(window_id, locked=locked, mode=mode)
            except KeyError:
                continue
        return None

    async def unlock_all_browser_windows(self) -> int:
        """Unlock user input across every active or recent Orriven BrowserHub."""
        total = 0
        for _, hub in self._collect_browser_hubs():
            total += await hub.unlock_all_windows()
        return total

    async def focus_browser_window(self, window_id: str) -> dict[str, Any] | None:
        """Bring an Orriven-controlled browser window to focus."""
        for _, hub in self._collect_browser_hubs():
            try:
                return await hub.focus_window(window_id)
            except KeyError:
                continue
        return None

    async def tile_browser_windows(self) -> list[dict[str, Any]]:
        """Tile tracked Orriven browser windows cleanly across the desktop work area."""
        arranged: list[dict[str, Any]] = []
        for _, hub in self._collect_browser_hubs():
            arranged.extend(await hub.tile_all_windows())
        return arranged

    async def close_browser_window(self, window_id: str) -> bool:
        """Unlock and close an Orriven-controlled browser window by window_id."""
        for _, hub in self._collect_browser_hubs():
            if await hub.close_window_by_id(window_id):
                return True
        return False

    async def _record_llm_retry(self, payload: dict[str, Any]) -> None:
        """Broadcast provider retry countdowns when no run-scoped listener is active."""
        if has_active_retry_scope():
            return
        run_id = str(payload.get("task_run_id") or "")
        if not run_id:
            return
        attempt_str = (
            f"attempt {payload.get('attempt')}/{payload.get('max_attempts')}"
            if payload.get("max_attempts")
            else f"attempt {payload.get('attempt')}"
        )
        wait_val = float(payload.get("wait_s") or 0.0)
        summary = (
            f"Retrying {payload.get('model')} ({payload.get('kind')}) in "
            f"{wait_val}s ({attempt_str})."
            if wait_val > 0
            else f"{payload.get('model')} failed ({payload.get('kind')}, {attempt_str})."
        )
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=run_id,
                event_type="llm_retry",
                source_id="orriven",
                summary=summary,
                payload=payload,
            )
        )

    async def _record_llm_usage(
        self, response: LLMResponse, ctx: dict[str, Any]
    ) -> None:
        """Persist per-request & per-model LLM telemetry whenever DB is initialized."""
        run_id = ctx.get("task_run_id")
        if isinstance(run_id, str) and (ctrl := self.active_runs.get(run_id)) is not None:
            p_tok = response.usage.prompt_tokens
            c_tok = response.usage.completion_tokens
            t_tok = response.usage.total_tokens or (p_tok + c_tok)
            ctrl.prompt_tokens += p_tok
            ctrl.completion_tokens += c_tok
            ctrl.total_tokens += t_tok
            ctrl.cost_usd += response.usage.cost_usd
        if self.db._conn is None:
            return
        await self.db.record_llm_request(
            model=response.model,
            tier=response.tier,
            purpose=str(ctx.get("purpose") or "general"),
            session_id=ctx.get("session_id"),
            task_run_id=ctx.get("task_run_id"),
            prompt_tokens=response.usage.prompt_tokens,
            completion_tokens=response.usage.completion_tokens,
            total_tokens=response.usage.total_tokens,
            cost_usd=response.usage.cost_usd,
            latency_ms=response.latency_ms,
        )

    async def apply_neuro_signal(
        self,
        task_run_id: str,
        signal: NeuroControlSignal,
    ) -> None:
        """Apply global, group, or instance coordinator control dials to a TaskRun."""
        ctrl = self.active_runs.get(task_run_id)
        if ctrl is not None:
            if signal.target_scope == "group" and signal.target_id:
                ctrl.group_signals[signal.target_id] = signal
            elif signal.target_scope == "instance" and signal.target_id:
                ctrl.instance_signals[signal.target_id] = signal
            else:
                ctrl.neuro_signal = signal
        await self.db.insert_neuro_signal(task_run_id, signal)
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="neuro_signal_sent",
                source_id="orriven",
                summary=(
                    f"Updated {signal.target_scope} coordinator controls "
                    f"(creativity={int(signal.exploration_gain * 100)}%, "
                    f"strictness={int(signal.precision_rigor * 100)}%)."
                ),
                payload=signal.model_dump(mode="json"),
            )
        )

    async def apply_human_feedback(
        self, *, task_run_id: str, eval_id: str, human_score: float
    ) -> EvaluationRecord | None:
        """Apply explicit user score feedback to an evaluation and reconcile blueprint fitness."""
        prev_eval = await self.db.get_evaluation(eval_id)
        updated = await self.db.apply_human_score(eval_id, max(0.0, min(1.0, human_score)))
        if updated is None:
            return None
        bp = await self.db.get_blueprint(updated.blueprint_id)
        if bp is not None:
            if prev_eval is not None and bp.runs_count > 0:
                await self.evolution.reconcile_human_feedback(
                    task_run_id=task_run_id,
                    blueprint=bp,
                    previous_eval=prev_eval,
                    updated_eval=updated,
                )
            else:
                await self.evolution.record_outcome(
                    task_run_id=task_run_id,
                    blueprint=bp,
                    evaluation=updated,
                    tokens_used=0,
                )
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="score_recorded",
                source_id="user",
                summary=f"Recorded user score ({int(human_score * 100)}%) for {eval_id}.",
                payload=updated.model_dump(mode="json"),
            )
        )
        return updated

    async def steer_run(
        self,
        task_run_id: str,
        instruction: str,
        attachments: list[ChatAttachment] | None = None,
    ) -> bool:
        """Inject live user steering guidance into a running TaskRun and active agents."""
        ctrl = self.active_runs.get(task_run_id)
        if ctrl is None:
            return False

        cleaned = instruction.strip()
        if attachments:
            att_names = ", ".join(a.name for a in attachments)
            cleaned = f"{cleaned} [attached: {att_names}]".strip() if cleaned else att_names
        if not cleaned:
            return False

        ctrl.steering_notes.append(cleaned)
        ctrl.pending_resteer = True
        if ctrl.blackboard is not None:
            ctrl.blackboard.set("user_steering", "\n".join(ctrl.steering_notes))
            if attachments:
                existing_raw = ctrl.blackboard.get("attachments")
                merged: list[dict[str, Any]] = []
                if isinstance(existing_raw, str) and existing_raw.strip():
                    try:
                        parsed_existing = json.loads(existing_raw)
                        if isinstance(parsed_existing, list):
                            merged.extend(
                                item for item in parsed_existing if isinstance(item, dict)
                            )
                    except json.JSONDecodeError:
                        pass
                merged.extend(a.model_dump(mode="json") for a in attachments)
                ctrl.blackboard.set("attachments", json.dumps(merged))
                root_str = str(ctrl.blackboard.get("attachment_project_root") or "").strip()
                if root_str:
                    ctx, _ = await retrieve_relevant_attachment_context(
                        query=cleaned,
                        attachments=attachments,
                        project_root=Path(root_str),
                        llm=self.llm,
                    )
                    if ctx:
                        prev_ctx = str(ctrl.blackboard.get("attachment_context") or "").strip()
                        ctrl.blackboard.set(
                            "attachment_context",
                            f"{prev_ctx}\n\n{ctx}".strip() if prev_ctx else ctx,
                        )

        if ctrl.comms is not None:
            instances = await self.db.list_instances(task_run_id)
            for inst in instances:
                if inst.status in ("running", "waiting", "idle"):
                    await ctrl.comms.send(
                        task_run_id=task_run_id,
                        sender_id="user",
                        recipient_id=inst.instance_id,
                        sender_name="You",
                        recipient_name=inst.display_name or inst.instance_id,
                        kind="broadcast_decision",
                        summary=f"User steering: {cleaned[:100]}",
                        body=cleaned,
                    )

        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="log_line",
                source_id="user",
                summary=f"User guidance applied: {cleaned[:120]}",
            )
        )
        return True

    @staticmethod
    def classify_active_message(content: str, requested_mode: str = "auto") -> str:
        """Classify a session message sent while a run is active into chat/parallel/steer."""
        if requested_mode in ("chat", "task", "steer"):
            return "parallel_task" if requested_mode == "task" else requested_mode
        cleaned = content.strip()
        lower = cleaned.lower()
        if not cleaned:
            return "steer"
        if re.match(
            r"^(?:also|meanwhile|in parallel|parallel:|add task|new task|"
            r"new group|spin up|simultaneously)\b",
            lower,
        ) or any(
            cue in lower
            for cue in (
                "in parallel",
                "another group",
                "new group",
                "parallel task",
                "separate task",
                "at the same time",
            )
        ):
            return "parallel_task"
        if cleaned.endswith("?") or re.match(
            r"^(?:what|how|why|who|where|when|which|status|explain|show me|tell me|check)\b",
            lower,
        ):
            return "chat"
        return "steer"

    async def add_live_tasks(
        self,
        task_run_id: str,
        instruction: str,
        *,
        requested_domain: DomainKind = "general",
        attachments: list[ChatAttachment] | None = None,
    ) -> list[TaskNode]:
        """Decompose and inject new parallel TaskNodes directly into an active TaskRun."""
        ctrl = self.active_runs.get(task_run_id)
        if ctrl is None:
            return []

        cleaned = instruction.strip()
        if not cleaned:
            return []

        existing_files: list[str] = []
        if ctrl._active_project_root and ctrl._active_project_root.exists():
            existing_files = [
                p.relative_to(ctrl._active_project_root).as_posix()
                for p in ctrl._active_project_root.rglob("*")
                if p.is_file() and ".orriven" not in p.parts and ".git" not in p.parts
            ]

        effective_domain: DomainKind = (
            ctrl._active_domain if requested_domain == "general" else requested_domain
        )
        with llm_usage_scope(task_run_id=task_run_id, purpose="planner"):
            new_nodes = await self.planner.decompose_followup_tasks(
                task_run_id=task_run_id,
                goal=ctrl._active_goal or cleaned,
                instruction=cleaned,
                requested_domain=effective_domain,
                existing_files=existing_files,
            )
        if not new_nodes:
            return []

        if attachments and ctrl.blackboard is not None:
            await self.steer_run(task_run_id, cleaned, attachments=attachments)

        ctrl.pending_added_nodes.extend(new_nodes)
        ctrl.wake_scheduler_event.set()
        titles = ", ".join(n.title for n in new_nodes)
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="log_line",
                source_id="orriven",
                summary=(
                    f"Queued {len(new_nodes)} parallel task(s) into active swarm: {titles[:100]}"
                ),
            )
        )
        return new_nodes

    async def triage_or_converse(
        self,
        *,
        session_id: str,
        user_message: str,
        project_root: Path,
        focus_file: str | None = None,
        history: list[SessionMessage] | None = None,
        attachments: list[ChatAttachment] | None = None,
        requested_domain: DomainKind = "general",
        force_chat: bool = False,
        active_run_id: str | None = None,
        on_progress: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    ) -> dict[str, Any]:
        """Respond directly to conversational messages or auto-classify tasks for delegation."""

        async def _emit(
            step_id: str,
            kind: str,
            label: str,
            status: str = "running",
            detail: str | None = None,
        ) -> None:
            if on_progress is None:
                return
            payload: dict[str, Any] = {
                "type": "step",
                "step_id": step_id,
                "kind": kind,
                "label": label,
                "status": status,
            }
            if detail:
                payload["detail"] = detail
            maybe = on_progress(payload)
            if asyncio.iscoroutine(maybe) or isinstance(maybe, Awaitable):
                await maybe

        async def _emit_delta(delta: str) -> None:
            if on_progress is None or not delta:
                return
            maybe = on_progress({"type": "typing_delta", "delta": delta})
            if asyncio.iscoroutine(maybe) or isinstance(maybe, Awaitable):
                await maybe

        if (
            self.llm._transport == self.llm._litellm_transport
            and not is_llm_ready(self.settings)
        ):
            return {
                "intent": "chat",
                "domain": requested_domain,
                "reply": (
                    "No LLM provider is configured yet. Open **Settings -> Providers & Models** "
                    "(or run `orriven setup`) to activate a provider or add an API key first."
                ),
            }

        await _emit("context", "thinking", "Inspecting workspace context", "running")
        resolved_root = project_root.resolve()
        executor = ToolExecutor(resolved_root, sandbox=self.settings.sandbox)
        chat_web = WebResearchClient(sandbox=self.settings.sandbox)
        read_only_names = {"list_dir", "read_file", "search_files", "load_skill"}
        if chat_web.is_enabled():
            read_only_names.update({"web_search", "web_fetch"})
        read_only_tools = [
            s
            for s in AGENT_TOOLS_SCHEMA
            if s.get("function", {}).get("name") in read_only_names
        ]
        chat_stack = detect_workspace_stack(resolved_root)
        chat_skills = self.skills.resolve_for_task(
            goal=user_message,
            domain=requested_domain,
            project_root=resolved_root,
            limit=2,
        )

        sample_files = [
            p.relative_to(resolved_root).as_posix()
            for p in resolved_root.rglob("*")
            if p.is_file() and ".orriven" not in p.parts and ".git" not in p.parts
        ][:35]
        recent_runs = await self.db.list_session_runs(session_id, limit=3)
        runs_summary = (
            "\n".join(
                f"- {r.task_run_id} ({r.domain}, status={r.status}): {r.goal[:90]}"
                for r in recent_runs
            )
            or "(none yet)"
        )
        # Always retain compacted summary memory + up to 16 recent turns
        all_history = [m for m in (history or []) if m.content.strip() or m.attachments]
        summaries = [
            m
            for m in all_history
            if m.role == "system" and "[Compacted summary" in m.content
        ]
        recent_turns = [
            m for m in all_history if m not in summaries
        ][-16:]
        ordered_history = [*summaries[-1:], *recent_turns]
        history_turns = [
            (
                f"{m.role.upper()}: "
                f"{m.content[:2500] if m in summaries else m.content[:600]}"
                + (
                    f" [attached: {', '.join(a.name for a in m.attachments)}]"
                    if m.attachments
                    else ""
                )
            )
            for m in ordered_history
        ]
        history_block = "\n".join(history_turns) or "(start of session)"
        focus_hint = f"\nFocused file: {focus_file}" if focus_file else ""
        await _emit(
            "context",
            "thinking",
            f"Scanned workspace ({len(sample_files)} files indexed)",
            "done",
        )

        att_context = ""
        if attachments:
            await _emit(
                "attachments_rag",
                "tool",
                f"Indexing {len(attachments)} attachment(s)",
                "running",
            )
            att_context, _ = await retrieve_relevant_attachment_context(
                query=user_message,
                attachments=attachments,
                project_root=resolved_root,
                llm=self.llm,
            )
            await _emit(
                "attachments_rag",
                "tool",
                f"Prepared {len(attachments)} attachment(s)",
                "done",
            )

        system_prompt = (
            "You are Orriven, the executive assistant and multi-agent orchestrator.\n"
            "Users can talk to you directly (greetings, codebase Q&A, brainstorming, reviewing "
            "settings/status, or architectural advice) OR give you work to execute.\n"
            "When the user only wants conversation, explanation, inspection, online facts/docs "
            "lookups, or discussion, handle it directly (`intent: \"chat\"`) — you may call "
            "`list_dir`, `read_file`, `search_files`, `load_skill`, or fast browserless "
            "`web_search` / `web_fetch` FIRST without opening any browser window.\n"
            "Only choose `intent: \"delegate\"` when the user actually wants work performed "
            "(creating/modifying code or files, running commands/tests, opening browsers or PC "
            "apps, producing research/creative deliverables, etc.)"
            + (" UNLESS forced to reply in chat (`force_chat=True`)." if force_chat else ".")
            + (
                "\nRespond directly in clear, concise natural-language Markdown prose "
                "(do NOT wrap your reply in JSON).\n"
                if force_chat
                else (
                    "\nRespond with a single JSON object:\n"
                    "- intent: 'chat' or 'delegate'\n"
                    "- domain: 'coding' | 'websites' | 'apps' | 'games' "
                    "| 'research' | 'novel_writing' | 'hybrid' | 'general'\n"
                    "- IMPORTANT: Use domain 'games' ONLY for engineering real game software in "
                    "programming languages & external game engines (Unity/C#, Godot/GDScript, "
                    "Unreal/C++, Pygame, Bevy/Rust, Phaser/Three.js, Raylib/SDL2, LÖVE2D) via "
                    "workspace files/commands/engine MCP.\n"
                    "- reply: concise helpful response when intent='chat' "
                    "(or empty string if delegating)\n"
                )
            )
        )
        active_run_block = ""
        if active_run_id and active_run_id in self.active_runs:
            live_instances = await self.db.list_instances(active_run_id)
            live_nodes = await self.db.list_task_nodes(active_run_id)
            inst_lines = ", ".join(
                f"{i.display_name} ({i.category}: {i.status})" for i in live_instances[:12]
            )
            node_lines = ", ".join(
                f"{n.title} [{n.status}]" for n in live_nodes[:12]
            )
            active_run_block = (
                f"\nActive running swarm ({active_run_id}):\n"
                f"- Agents: {inst_lines or 'waking up'}\n"
                f"- Tasks: {node_lines or 'planning'}\n"
            )
        chat_skill_hint = ""
        if chat_skills or chat_stack.detected_stacks:
            sk_names = ", ".join(m.skill.skill_id for m in chat_skills) or "none"
            st_names = ", ".join(chat_stack.detected_stacks) or "generic"
            chat_skill_hint = (
                f"\nDetected stack: {st_names} | Top skills: {sk_names} "
                "(call `load_skill` for coding, game dev, web, or research guidance)"
            )
        user_context = (
            f"Workspace root: {resolved_root}{focus_hint}\n"
            f"Active architect model: {self.settings.llm.architect.model} | "
            f"Sandbox: {self.settings.sandbox.mode} | "
            f"Default autonomy: {self.settings.coordinator.autonomy}"
            f"{chat_skill_hint}\n"
            f"Sample workspace files: {', '.join(sample_files) or '(empty)'}\n"
            f"Recent runs in this session:\n{runs_summary}"
            f"{active_run_block}\n\n"
            f"Recent conversation:\n{history_block}\n\n"
            f"Latest user message:\n{user_message}"
        )
        if att_context:
            user_context = f"{user_context}\n\n{att_context}"

        user_payload = build_multimodal_user_content(
            user_context,
            project_root=resolved_root,
            attachments=attachments or [],
        )
        messages: list[LLMMessage] = [
            LLMMessage(role="system", content=system_prompt),
            LLMMessage(role="user", content=user_payload),
        ]

        turn_prompt_tokens = 0
        turn_completion_tokens = 0
        turn_total_tokens = 0
        turn_cost_usd = 0.0
        turn_latency_ms = 0.0
        turn_requests = 0
        last_model = self.settings.llm.architect.model

        def _turn_meta() -> dict[str, Any]:
            return {
                "usage": {
                    "prompt_tokens": turn_prompt_tokens,
                    "completion_tokens": turn_completion_tokens,
                    "total_tokens": turn_total_tokens,
                    "cost_usd": round(turn_cost_usd, 6),
                },
                "requests": turn_requests,
                "model_used": last_model,
                "latency_ms": round(turn_latency_ms, 2),
            }

        async def _on_triage_retry(info: dict[str, Any]) -> None:
            attempt_str = (
                f"{info.get('attempt')}/{info.get('max_attempts')}"
                if info.get("max_attempts")
                else f"attempt {info.get('attempt')}"
            )
            label = (
                f"Rate/connection recovery ({info.get('kind')}): "
                f"retrying {info.get('model')} in {info.get('wait_s', 0)}s ({attempt_str})"
            )
            await _emit("llm_retry", "thinking", label, "running", detail=info.get("reason"))

        def _make_prose_streamer() -> tuple[
            Callable[[str], Awaitable[None]],
            Callable[[], bool],
        ]:
            streamed = False
            blocked_json = False
            prefix_buf: list[str] = []

            async def _on_token(piece: str) -> None:
                nonlocal streamed, blocked_json
                if not force_chat or on_progress is None or blocked_json:
                    return
                if streamed:
                    await _emit_delta(piece)
                    return
                prefix_buf.append(piece)
                joined = "".join(prefix_buf)
                stripped = joined.lstrip()
                if not stripped:
                    return
                if stripped.startswith(("{", "```json")):
                    blocked_json = True
                    prefix_buf.clear()
                    return
                streamed = True
                prefix_buf.clear()
                await _emit("compose", "typing", "Streaming response", "running")
                await _emit_delta(joined)

            return _on_token, lambda: streamed

        try:
            with (
                llm_usage_scope(session_id=session_id, purpose="chat"),
                llm_retry_scope(_on_triage_retry),
            ):
                for _step in range(4):
                    reason_id = f"reason_{_step}"
                    await _emit(
                        reason_id,
                        "thinking",
                        "Thinking through request & intent"
                        if _step == 0
                        else "Synthesizing findings",
                        "running",
                    )
                    on_step_token, was_streamed = _make_prose_streamer()

                    try:
                        resp = await self.llm.complete(
                            messages,
                            tier="architect",
                            temperature=0.25,
                            max_tokens=1500,
                            tools=read_only_tools,
                            on_token=on_step_token if (force_chat and on_progress) else None,
                        )
                    except Exception as exc:
                        await _emit(reason_id, "thinking", "Provider request failed", "done")
                        if self.llm._transport == self.llm._litellm_transport:
                            return {
                                "intent": "chat",
                                "domain": requested_domain,
                                "reply": (
                                    f"Unable to reach {self.settings.llm.architect.model}: {exc}. "
                                    "Check your provider settings or API key "
                                    "in Settings → Providers & Models."
                                ),
                                **_turn_meta(),
                            }
                        raise
                    turn_requests += 1
                    turn_prompt_tokens += resp.usage.prompt_tokens
                    turn_completion_tokens += resp.usage.completion_tokens
                    turn_total_tokens += resp.usage.total_tokens or (
                        resp.usage.prompt_tokens + resp.usage.completion_tokens
                    )
                    turn_cost_usd += resp.usage.cost_usd
                    turn_latency_ms += resp.latency_ms
                    last_model = resp.model or last_model
                    await _emit(
                        reason_id,
                        "thinking",
                        "Analyzed request" if _step == 0 else "Synthesized findings",
                        "done",
                    )
                    if resp.raw_tool_calls:
                        if any(
                            tc.get("name") not in read_only_names for tc in resp.raw_tool_calls
                        ):
                            await _emit(
                                "delegate",
                                "delegating",
                                f"Delegating {requested_domain} task to agents",
                                "done",
                            )
                            return {
                                "intent": "chat" if force_chat else "delegate",
                                "domain": requested_domain,
                                "reply": resp.content.strip() or "Ready to proceed.",
                                **_turn_meta(),
                            }
                        assistant_calls = [
                            {
                                "id": str(tc.get("id") or f"call_{i}"),
                                "type": "function",
                                "function": {
                                    "name": str(tc.get("name") or ""),
                                    "arguments": json.dumps(tc.get("arguments") or {}),
                                },
                            }
                            for i, tc in enumerate(resp.raw_tool_calls)
                        ]
                        messages.append(
                            LLMMessage(
                                role="assistant",
                                content=resp.content or "",
                                tool_calls=assistant_calls,
                            )
                        )
                        for idx, tc in enumerate(resp.raw_tool_calls):
                            fn = str(tc.get("name") or "")
                            args = tc.get("arguments") or {}
                            tc_id = str(tc.get("id") or f"call_{idx}")
                            step_key = f"tool_{_step}_{tc_id}"
                            target_label = str(
                                args.get("path")
                                or args.get("query")
                                or args.get("url")
                                or args.get("pattern")
                                or "."
                            )
                            verb = (
                                "Reading"
                                if fn == "read_file"
                                else "Listing"
                                if fn == "list_dir"
                                else "Loading skill"
                                if fn == "load_skill"
                                else "Searching web"
                                if fn == "web_search"
                                else "Fetching URL"
                                if fn == "web_fetch"
                                else "Searching"
                            )
                            await _emit(
                                step_key,
                                "tool",
                                f"{verb} {target_label}",
                                "running",
                                detail=fn,
                            )
                            try:
                                if fn == "list_dir":
                                    out = executor.list_dir(str(args.get("path") or "."))
                                elif fn == "read_file":
                                    out = executor.read_file(
                                        str(args.get("path") or ""),
                                        int(args.get("start_line") or 1),
                                        int(args.get("end_line") or 200),
                                    )
                                elif fn == "web_search":
                                    raw_queries = args.get("queries")
                                    q_list = (
                                        [str(q) for q in raw_queries]
                                        if isinstance(raw_queries, list)
                                        else None
                                    )
                                    out = await chat_web.search(
                                        str(args.get("query") or ""),
                                        queries=q_list,
                                        max_results=int(args.get("max_results") or 8),
                                        domain=str(args.get("domain") or ""),
                                        recency=str(args.get("recency") or ""),
                                    )
                                elif fn == "web_fetch":
                                    raw_urls = args.get("urls")
                                    u_list = (
                                        [str(u) for u in raw_urls]
                                        if isinstance(raw_urls, list)
                                        else None
                                    )
                                    out = await chat_web.fetch(
                                        str(args.get("url") or ""),
                                        urls=u_list,
                                        extract_mode=str(args.get("extract_mode") or "markdown"),
                                        max_chars=int(args.get("max_chars") or 12000),
                                        start_offset=int(args.get("start_offset") or 0),
                                    )
                                elif fn == "load_skill":
                                    req_sid = str(args.get("skill_id") or "*").strip().lower()
                                    spec = self.skills.get_skill(
                                        req_sid, project_root=resolved_root
                                    )
                                    if req_sid in ("*", "all", "list", "") or spec is None:
                                        all_sk = self.skills.list_skills(
                                            project_root=resolved_root, include_disabled=False
                                        )
                                        out = "\n".join(
                                            f"- {s.skill_id}: {s.description}" for s in all_sk
                                        )
                                    else:
                                        craft_ln = "\n".join(
                                            f"- {c}" for c in spec.craft_principles
                                        )
                                        anti_ln = "\n".join(
                                            f"- Anti-slop: {a}"
                                            for a in spec.anti_slop_rules
                                        )
                                        out = (
                                            f"# {spec.name} ({spec.skill_id})\n"
                                            f"{spec.description}\n"
                                            f"{craft_ln}\n{anti_ln}\n\n{spec.body}"
                                        )
                                else:
                                    out = executor.search_files(
                                        str(args.get("pattern") or ""),
                                        str(args.get("path") or "."),
                                    )
                            except Exception as exc:
                                out = f"Error: {exc}"
                            await _emit(
                                step_key,
                                "tool",
                                f"{verb} {target_label}",
                                "done",
                                detail=fn,
                            )
                            messages.append(
                                LLMMessage(
                                    role="tool",
                                    name=fn,
                                    tool_call_id=tc_id,
                                    content=out[:8000],
                                )
                            )
                        continue

                    parsed = parse_json_payload(resp.content)
                    if parsed is not None and isinstance(parsed.get("intent"), str):
                        raw_intent = str(parsed["intent"]).lower().strip()
                        raw_domain = str(parsed.get("domain") or requested_domain).strip()
                        resolved_domain: DomainKind = (
                            cast(DomainKind, raw_domain)
                            if requested_domain == "general" and raw_domain in VALID_DOMAINS
                            else requested_domain
                        )
                        if raw_intent != "chat":
                            resolved_domain = normalize_domain_for_goal(
                                resolved_domain, user_message
                            )
                        reply_text = str(parsed.get("reply") or "").strip()
                        if force_chat or (raw_intent == "chat" and reply_text):
                            streamed_prose = was_streamed()
                            await _emit("compose", "typing", "Writing response", "done")
                            return {
                                "intent": "chat",
                                "domain": resolved_domain,
                                "reply": reply_text or resp.content.strip(),
                                "streamed": streamed_prose,
                                **_turn_meta(),
                            }
                        await _emit(
                            "delegate",
                            "delegating",
                            f"Delegating {resolved_domain} task in background",
                            "done",
                        )
                        return {
                            "intent": "delegate",
                            "domain": resolved_domain,
                            "reply": reply_text,
                            **_turn_meta(),
                        }

                    clean_text = resp.content.strip()
                    if clean_text:
                        streamed_prose = was_streamed()
                        await _emit(
                            "compose",
                            "typing",
                            "Response streamed" if streamed_prose else "Writing response",
                            "done",
                        )
                        return {
                            "intent": "chat",
                            "domain": requested_domain,
                            "reply": clean_text,
                            "streamed": streamed_prose,
                            **_turn_meta(),
                        }
                    break
        finally:
            await chat_web.close()
        await _emit(
            "delegate",
            "delegating",
            f"Delegating {requested_domain} task in background",
            "done",
        )
        return {
            "intent": "delegate",
            "domain": requested_domain,
            "reply": "",
            **_turn_meta(),
        }

    async def prepare_retry_failed_nodes(
        self,
        task_run_id: str,
        *,
        new_run_id: str | None = None,
    ) -> tuple[
        TaskRun,
        list[TaskNode],
        set[str],
        dict[str, str],
        int,
        int,
    ]:
        """Prepare a resumed TaskRun preserving completed DAG nodes and retrying failed ones."""
        orig = await self.db.get_task_run(task_run_id)
        if orig is None:
            raise KeyError(f"Run not found: {task_run_id}")
        if task_run_id in self.active_runs:
            raise ValueError("Cannot retry nodes while run is still active.")

        orig_nodes = [
            n
            for n in await self.db.list_task_nodes(task_run_id)
            if n.status != "reassigned"
        ]
        if not orig_nodes:
            raise ValueError("No task nodes found to retry in this run.")

        props = await self.db.list_proposals(task_run_id=task_run_id)
        evals = await self.db.list_evaluations(task_run_id)
        props_by_node: dict[str, list[str]] = {}
        for prop in props:
            props_by_node.setdefault(prop.task_node_id, []).extend(
                d.path for d in prop.files_changed
            )
        eval_by_node: dict[str, str] = {}
        for ev in evals:
            if ev.verdict == "accept":
                eval_by_node[ev.task_node_id] = "; ".join(ev.evidence[:2])

        persisted_outcomes: dict[str, str] = {}
        bb_path = (
            Path(orig.project_root).resolve()
            / ".orriven"
            / "runs"
            / task_run_id
            / "blackboard.json"
        )
        if bb_path.is_file():
            with contextlib.suppress(Exception):
                bb_data = json.loads(bb_path.read_text(encoding="utf-8"))
                raw_out = bb_data.get("node_outcomes")
                if isinstance(raw_out, str) and raw_out.strip():
                    loaded = json.loads(raw_out)
                    if isinstance(loaded, dict):
                        persisted_outcomes = {
                            str(k): str(v) for k, v in loaded.items()
                        }

        target_run_id = new_run_id or new_id("run")
        id_map = {n.node_id: new_id("node") for n in orig_nodes}
        cloned_nodes: list[TaskNode] = []
        preserved_ids: set[str] = set()
        outcomes: dict[str, str] = {}
        retried_count = 0

        for old_n in orig_nodes:
            fresh_nid = id_map[old_n.node_id]
            remapped_deps = [id_map[d] for d in old_n.depends_on if d in id_map]
            is_done = old_n.status == "completed"
            if is_done:
                preserved_ids.add(fresh_nid)
                touched = (
                    ", ".join(sorted(set(props_by_node.get(old_n.node_id, []))))
                    or "none"
                )
                fallback_outcome = (
                    f"{old_n.title}: {eval_by_node.get(old_n.node_id) or 'completed'}"
                    f" | files: {touched}"
                )
                outcomes[fresh_nid] = (
                    persisted_outcomes.get(old_n.node_id) or fallback_outcome
                )
            else:
                retried_count += 1
            cloned_nodes.append(
                old_n.model_copy(
                    update={
                        "node_id": fresh_nid,
                        "task_run_id": target_run_id,
                        "depends_on": remapped_deps,
                        "assigned_instance_id": old_n.assigned_instance_id if is_done else None,
                        "assigned_group_id": None,
                        "status": "completed" if is_done else "pending",
                    }
                )
            )

        if retried_count == 0:
            raise ValueError("All task nodes already completed; nothing to retry.")

        resumed_run = TaskRun(
            task_run_id=target_run_id,
            session_id=orig.session_id,
            goal=orig.goal,
            domain=orig.domain,
            project_root=orig.project_root,
            workspace_mode=orig.workspace_mode,
            autonomy=orig.autonomy,
            status="pending",
            budget_usd=orig.budget_usd,
        )
        await self.db.create_task_run(resumed_run)
        for node in cloned_nodes:
            await self.db.upsert_task_node(node)
        return (
            resumed_run,
            cloned_nodes,
            preserved_ids,
            outcomes,
            retried_count,
            len(preserved_ids),
        )

    async def retry_failed_nodes(
        self,
        task_run_id: str,
        *,
        new_run_id: str | None = None,
    ) -> TaskRun:
        """Create and execute a resumed run keeping completed nodes and retrying failed ones."""
        (
            resumed_run,
            cloned_nodes,
            preserved_ids,
            outcomes,
            _,
            _,
        ) = await self.prepare_retry_failed_nodes(task_run_id, new_run_id=new_run_id)
        return await self.execute_run(
            goal=resumed_run.goal,
            project_root=Path(resumed_run.project_root),
            domain=resumed_run.domain,
            autonomy=resumed_run.autonomy,
            budget_usd=resumed_run.budget_usd,
            task_run_id=resumed_run.task_run_id,
            session_id=resumed_run.session_id,
            seed_nodes=cloned_nodes,
            seed_completed_ids=preserved_ids,
            seed_outcomes=outcomes,
        )

    async def execute_run(
        self,
        *,
        goal: str,
        project_root: Path,
        domain: DomainKind = "general",
        autonomy: AutonomyMode | None = None,
        budget_usd: float | None = None,
        task_run_id: str | None = None,
        session_id: str | None = None,
        focus_file: str | None = None,
        attachments: list[ChatAttachment] | None = None,
        topology_override: GroupTopology | None = None,
        seed_nodes: list[TaskNode] | None = None,
        seed_completed_ids: set[str] | None = None,
        seed_outcomes: dict[str, str] | None = None,
    ) -> TaskRun:
        """Execute a full TaskRun across planning, agents, workspaces, and learning."""
        started_t = time.perf_counter()
        resolved_root = project_root.resolve()
        proj_cfg = load_project_config(resolved_root)
        if proj_cfg is None:
            proj_cfg = init_project_workspace(resolved_root, domain=domain)

        existing_run = await self.db.get_task_run(task_run_id) if task_run_id else None
        if existing_run is not None:
            run = existing_run
            run.status = "planning"
            await self.db.update_task_run(run)
        else:
            run = TaskRun(
                task_run_id=task_run_id or new_id("run"),
                session_id=session_id,
                goal=goal,
                domain=domain if domain != "general" else proj_cfg.domain,  # type: ignore[arg-type]
                project_root=str(resolved_root),
                workspace_mode=proj_cfg.workspace_mode,
                autonomy=autonomy or self.settings.coordinator.autonomy,
                status="planning",
                budget_usd=budget_usd or self.settings.coordinator.default_budget_usd,
            )
            await self.db.create_task_run(run)

        controller = RunController(run.task_run_id)
        if seed_outcomes:
            controller.completed_outcomes.update(seed_outcomes)
        self.active_runs[run.task_run_id] = controller

        ws_provider: WorkspaceProvider | None = None
        browser_hub: BrowserHub | None = None
        mcp_bridge: MCPBridge | None = None
        web_research: WebResearchClient | None = None
        evaluations: list[EvaluationRecord] = []
        winning_blueprints: list[str] = []
        nodes: list[TaskNode] = []

        async def _on_run_retry(info: dict[str, Any]) -> None:
            attempt_str = (
                f"attempt {info.get('attempt')}/{info.get('max_attempts')}"
                if info.get("max_attempts")
                else f"attempt {info.get('attempt')}"
            )
            wait_val = float(info.get("wait_s") or 0.0)
            if wait_val > 0:
                summary = (
                    f"Retrying {info.get('model')} in {wait_val}s "
                    f"({info.get('kind')}, {attempt_str}): "
                    f"{str(info.get('reason') or '')[:90]}"
                )
            else:
                summary = (
                    f"{info.get('model')} failed ({info.get('kind')}, {attempt_str}): "
                    f"{str(info.get('reason') or '')[:90]}"
                )
            await self._emit_phase(
                run.task_run_id,
                summary,
                event_type="llm_retry",
                payload=info,
            )

        usage_scope = llm_usage_scope(
            session_id=session_id,
            task_run_id=run.task_run_id,
            purpose="task_run",
        )
        retry_scope = llm_retry_scope(_on_run_retry, should_stop=lambda: controller.cancelled)
        usage_scope.__enter__()
        retry_scope.__enter__()
        try:
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=run.task_run_id,
                    event_type="run_started",
                    source_id="orriven",
                    summary=f"Started run: {run.goal}",
                    payload=run.model_dump(mode="json"),
                )
            )
            await self._emit_phase(
                run.task_run_id,
                f"Initializing {run.workspace_mode} workspace & shared blackboard...",
            )

            ws_provider = WorkspaceManager.create(
                project_root=resolved_root,
                task_run_id=run.task_run_id,
                mode=run.workspace_mode,
            )
            blackboard = Blackboard(
                run.task_run_id,
                persist_path=(
                    resolved_root / ".orriven" / "runs" / run.task_run_id / "blackboard.json"
                ),
            )
            blackboard.set("attachment_project_root", str(resolved_root))
            if focus_file:
                blackboard.set("focus_file", focus_file)
            if attachments:
                blackboard.set(
                    "attachments", json.dumps([a.model_dump(mode="json") for a in attachments])
                )
                await self._emit_phase(
                    run.task_run_id,
                    f"Indexing {len(attachments)} attachment(s) for task context...",
                )
                att_ctx, _ = await retrieve_relevant_attachment_context(
                    query=run.goal,
                    attachments=attachments,
                    project_root=resolved_root,
                    llm=self.llm,
                )
                if att_ctx:
                    blackboard.set("attachment_context", att_ctx)
            comms = CommsBus(
                db=self.db,
                event_bus=self.event_bus,
                max_hops=self.settings.coordinator.max_comms_hops,
            )
            acl_manager = WorkspaceACLManager(
                task_run_id=run.task_run_id,
                db=self.db,
                event_bus=self.event_bus,
                comms=comms,
            )
            controller.blackboard = blackboard
            controller.comms = comms
            controller.acl_manager = acl_manager
            screenshots_dir = resolved_root / ".orriven" / "runs" / run.task_run_id / "screenshots"
            merged_mcp = (
                discover_mcp_servers(
                    home_dir=self.settings.home_dir,
                    project_root=resolved_root,
                    config_servers=self.settings.mcp_servers,
                )
                if self.settings.sandbox.allow_mcp and self.settings.sandbox.mode != "docker"
                else {}
            )
            mcp_bridge = MCPBridge(merged_mcp, artifacts_dir=screenshots_dir)
            if merged_mcp:
                await self._emit_phase(
                    run.task_run_id,
                    f"Connecting {len(merged_mcp)} MCP server(s)...",
                )
                try:
                    specs = await asyncio.wait_for(mcp_bridge.connect_all(), timeout=15.0)
                    await self._emit_phase(
                        run.task_run_id,
                        f"MCP ready: {len(specs)} tool(s) available.",
                    )
                except TimeoutError:
                    await self._emit_phase(
                        run.task_run_id,
                        "MCP connection timed out after 15s; continuing without slow MCP servers.",
                    )
            pc_tools = PCTools(sandbox=self.settings.sandbox, project_root=resolved_root)
            desktop_tools = DesktopTools(
                sandbox=self.settings.sandbox,
                artifacts_dir=screenshots_dir,
            )
            browser_hub = BrowserHub(
                sandbox=self.settings.sandbox,
                blackboard=blackboard,
                event_bus=self.event_bus,
                task_run_id=run.task_run_id,
                artifacts_dir=screenshots_dir,
            )
            self.active_browser_hubs[run.task_run_id] = browser_hub
            self.last_browser_hub = browser_hub
            web_research = WebResearchClient(sandbox=self.settings.sandbox)

            runtime = AgentRuntime(
                db=self.db,
                llm=self.llm,
                event_bus=self.event_bus,
                comms=comms,
                blackboard=blackboard,
                sandbox=self.settings.sandbox,
                mcp_bridge=mcp_bridge,
                pc_tools=pc_tools,
                desktop_tools=desktop_tools,
                browser_hub=browser_hub,
                web_research=web_research,
                project_root=resolved_root,
                acl_manager=acl_manager,
                skill_registry=self.skills,
            )

            await ws_provider.prepare_run()
            await self._emit_phase(
                run.task_run_id,
                "Recalling past recipes, lessons, and antipatterns from memory...",
            )
            recalled = await self.memory.recall(goal=run.goal, domain=run.domain)
            existing_files = [
                p.relative_to(resolved_root).as_posix()
                for p in resolved_root.rglob("*")
                if p.is_file() and ".orriven" not in p.parts and ".git" not in p.parts
            ]

            tokens_start = self.llm.total_tokens
            prompt_start = self.llm.prompt_tokens
            comp_start = self.llm.completion_tokens
            cost_start = self.llm.total_cost_usd

            roster = await self.db.list_blueprints(include_destructed=False)
            planner_goal = f"{run.goal} (focus file: {focus_file})" if focus_file else run.goal
            if attachments:
                att_summary = ", ".join(f"{a.name} ({a.kind} at {a.rel_path})" for a in attachments)
                planner_goal = f"{planner_goal}\n[Attachments: {att_summary}]"
            if seed_nodes is not None:
                resolved_domain = normalize_domain_for_goal(run.domain, run.goal)
                nodes = list(seed_nodes)
                completed_count = len(seed_completed_ids or ())
                pending_count = max(0, len(nodes) - completed_count)
                await self._emit_phase(
                    run.task_run_id,
                    (
                        f"Resuming DAG: preserving {completed_count} completed task(s), "
                        f"retrying {pending_count} remaining task(s)."
                    ),
                )
            else:
                await self._emit_phase(
                    run.task_run_id,
                    f"Planning task DAG via {self.settings.llm.architect.model}...",
                )
                plan_p_start = self.llm.prompt_tokens
                plan_c_start = self.llm.completion_tokens
                plan_cost_start = self.llm.total_cost_usd
                plan_t0 = time.perf_counter()
                with llm_usage_scope(purpose="planner"):
                    resolved_domain, nodes = await self.planner.decompose(
                        task_run_id=run.task_run_id,
                        goal=planner_goal,
                        requested_domain=run.domain,
                        recalled=recalled,
                        existing_files=existing_files,
                        blueprints=roster,
                        project_root=resolved_root,
                    )
                resolved_domain = normalize_domain_for_goal(resolved_domain, run.goal)
                plan_lat_ms = (time.perf_counter() - plan_t0) * 1000.0
                await self._emit_phase(
                    run.task_run_id,
                    f"Planned {len(nodes)} task(s) in {resolved_domain} ({plan_lat_ms:.0f}ms).",
                )
                if session_id:
                    plan_lines = "\n".join(f"- {n.title} ({n.category})" for n in nodes)
                    await self.db.add_session_message(
                        SessionMessage(
                            session_id=session_id,
                            task_run_id=run.task_run_id,
                            role="orriven",
                            content=f"Planned {len(nodes)} task(s):\n{plan_lines}",
                            prompt_tokens=max(0, self.llm.prompt_tokens - plan_p_start),
                            completion_tokens=max(0, self.llm.completion_tokens - plan_c_start),
                            cost_usd=max(0.0, self.llm.total_cost_usd - plan_cost_start),
                            latency_ms=round(plan_lat_ms, 2),
                            model_used=self.settings.llm.architect.model,
                        )
                    )
            run.domain = resolved_domain
            run.status = "running"
            controller._active_project_root = resolved_root
            controller._active_domain = resolved_domain
            controller._active_goal = run.goal
            await self.db.update_task_run(run)

            groups_by_cat: dict[str, AgentGroup] = {}
            for node in nodes:
                grp = await self._ensure_group(
                    run.task_run_id,
                    groups_by_cat,
                    node.category,
                    topology=topology_override or self._default_topology(node.category),
                )
                node.assigned_group_id = grp.group_id
                await self.db.upsert_task_node(node)
            if groups_by_cat:
                group_names = ", ".join(g.name for g in groups_by_cat.values())
                await self._emit_phase(
                    run.task_run_id,
                    f"Formed {len(groups_by_cat)} team(s): {group_names}.",
                    event_type="group_updated",
                    payload={"groups": [g.model_dump(mode="json") for g in groups_by_cat.values()]},
                )

            completed_ids: set[str] = set(seed_completed_ids or ())
            failed_ids: set[str] = set()
            retired_split_ids: set[str] = set()
            running_tasks: dict[
                asyncio.Task[tuple[TaskNode, EvaluationRecord | None, str | None]], TaskNode
            ] = {}
            running_node_ids: set[str] = set()
            last_oversight_at = time.monotonic()

            async def _sync_dynamic_nodes() -> None:
                added_nodes: list[TaskNode] = []
                known_node_ids = {n.node_id for n in nodes}
                candidates = [*acl_manager.created_nodes]
                if controller.pending_added_nodes:
                    candidates.extend(controller.pending_added_nodes)
                    controller.pending_added_nodes.clear()
                for child_n in candidates:
                    if child_n.node_id not in known_node_ids:
                        grp = await self._ensure_group(
                            run.task_run_id,
                            groups_by_cat,
                            child_n.category,
                            topology=topology_override or self._default_topology(child_n.category),
                        )
                        child_n.assigned_group_id = grp.group_id
                        await self.db.upsert_task_node(child_n)
                        nodes.append(child_n)
                        known_node_ids.add(child_n.node_id)
                        added_nodes.append(child_n)
                if added_nodes:
                    await self._emit_phase(
                        run.task_run_id,
                        (
                            f"Added {len(added_nodes)} parallel task(s); swarm now spans "
                            f"{len(groups_by_cat)} team(s)."
                        ),
                        event_type="group_updated",
                        payload={
                            "groups": [g.model_dump(mode="json") for g in groups_by_cat.values()]
                        },
                    )

            while (
                running_tasks
                or len(completed_ids) + len(failed_ids) + len(retired_split_ids) < len(nodes)
                or controller.pending_added_nodes
            ):
                if controller.cancelled:
                    run.status = "cancelled"
                    for t in list(running_tasks):
                        t.cancel()
                    if running_tasks:
                        await asyncio.gather(*running_tasks.keys(), return_exceptions=True)
                    running_tasks.clear()
                    running_node_ids.clear()
                    break

                await _sync_dynamic_nodes()
                await self._process_coordinator_inbox(run, controller, comms)

                if controller.pending_resteer and controller.steering_notes:
                    controller.pending_resteer = False
                    remaining_pending = [
                        n
                        for n in nodes
                        if n.node_id not in running_node_ids
                        and n.node_id not in completed_ids
                        and n.node_id not in failed_ids
                        and n.node_id not in retired_split_ids
                        and n.status in ("pending", "ready")
                    ]
                    if remaining_pending:
                        completed_nodes = [
                            n for n in nodes if n.node_id in completed_ids
                        ]
                        revised = await self.planner.replan_pending(
                            task_run_id=run.task_run_id,
                            goal=run.goal,
                            steering_notes=controller.steering_notes,
                            completed_nodes=completed_nodes,
                            pending_nodes=remaining_pending,
                            existing_files=existing_files,
                            executive_notes=controller.executive_notes,
                            blueprints=roster,
                        )
                        if revised:
                            for old_n in remaining_pending:
                                old_n.status = "reassigned"
                                await self.db.upsert_task_node(old_n)
                                retired_split_ids.add(old_n.node_id)
                            for rev_n in revised:
                                grp = await self._ensure_group(
                                    run.task_run_id, groups_by_cat, rev_n.category
                                )
                                rev_n.assigned_group_id = grp.group_id
                                await self.db.upsert_task_node(rev_n)
                                nodes.append(rev_n)
                            await self.event_bus.publish(
                                OrrivenEvent(
                                    task_run_id=run.task_run_id,
                                    event_type="log_line",
                                    source_id="orriven",
                                    summary=(
                                        f"Reshaped {len(revised)} remaining task(s) from steering."
                                    ),
                                )
                            )

                cur_spent = (
                    controller.cost_usd
                    if controller.total_tokens > 0
                    else (self.llm.total_cost_usd - cost_start)
                )
                over_budget = cur_spent >= run.budget_usd
                if over_budget:
                    if not running_tasks:
                        await self.event_bus.publish(
                            OrrivenEvent(
                                task_run_id=run.task_run_id,
                                event_type="log_line",
                                source_id="orriven",
                                summary=f"Run stopped at budget cap (${cur_spent:.4f}).",
                            )
                        )
                        run.status = "paused"
                        break
                    ready_nodes = []
                else:
                    ready_nodes = [
                        n
                        for n in nodes
                        if n.node_id not in running_node_ids
                        and n.node_id not in completed_ids
                        and n.node_id not in failed_ids
                        and n.node_id not in retired_split_ids
                        and all(
                            dep in completed_ids or dep in retired_split_ids
                            for dep in n.depends_on
                        )
                    ]

                if ready_nodes:
                    preallocated = await self._prepare_wave_assignments(
                        run=run,
                        ready_nodes=ready_nodes,
                        groups_by_cat=groups_by_cat,
                        controller=controller,
                        ws_provider=ws_provider,
                    )
                    for n in ready_nodes:
                        running_node_ids.add(n.node_id)
                        task = asyncio.create_task(
                            self._execute_node_with_topology(
                                run=run,
                                node=n,
                                group=groups_by_cat[n.category],
                                controller=controller,
                                ws_provider=ws_provider,
                                runtime=runtime,
                                recalled_recipes=recalled.recipes,
                                recalled_antipatterns=recalled.antipatterns,
                                all_nodes=nodes,
                                preallocated=preallocated.get(n.node_id),
                            )
                        )
                        running_tasks[task] = n

                if not running_tasks:
                    blocked_pending = [
                        n
                        for n in nodes
                        if n.node_id not in completed_ids
                        and n.node_id not in failed_ids
                        and n.node_id not in retired_split_ids
                    ]
                    if (
                        not over_budget
                        and blocked_pending
                        and failed_ids
                        and run.replan_cycles < self.settings.coordinator.max_replan_cycles
                    ):
                        completed_nodes = [n for n in nodes if n.node_id in completed_ids]
                        salvage_notes = [
                            *controller.steering_notes,
                            (
                                f"{len(failed_ids)} upstream dependency failed; adapt remaining "
                                "tasks around completed work if possible."
                            ),
                        ]
                        salvaged = await self.planner.replan_pending(
                            task_run_id=run.task_run_id,
                            goal=run.goal,
                            steering_notes=salvage_notes,
                            completed_nodes=completed_nodes,
                            pending_nodes=blocked_pending,
                            existing_files=existing_files,
                            executive_notes=controller.executive_notes,
                            blueprints=roster,
                        )
                        if salvaged:
                            run.replan_cycles += 1
                            await self.db.update_task_run(run)
                            for old_n in blocked_pending:
                                old_n.status = "reassigned"
                                await self.db.upsert_task_node(old_n)
                                retired_split_ids.add(old_n.node_id)
                            for s_n in salvaged:
                                grp = await self._ensure_group(
                                    run.task_run_id, groups_by_cat, s_n.category
                                )
                                s_n.assigned_group_id = grp.group_id
                                await self.db.upsert_task_node(s_n)
                                nodes.append(s_n)
                            continue

                    for n in blocked_pending:
                        n.status = "failed"
                        await self.db.upsert_task_node(n)
                        failed_ids.add(n.node_id)
                    break

                # React immediately as ANY task completes, user injects work, or every 1.2s
                controller.wake_scheduler_event.clear()
                wake_task: asyncio.Task[bool] = asyncio.create_task(
                    controller.wake_scheduler_event.wait()
                )
                wait_set: set[asyncio.Task[Any]] = {*running_tasks.keys(), wake_task}
                done, _ = await asyncio.wait(
                    wait_set,
                    timeout=1.2,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not wake_task.done():
                    wake_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await wake_task
                done.discard(wake_task)

                finished_any = False
                for done_task in done:
                    if done_task not in running_tasks:
                        continue
                    finished_node = running_tasks.pop(done_task)
                    running_node_ids.discard(finished_node.node_id)
                    finished_any = True
                    node, ev, split_reason = await done_task
                    if ev is not None:
                        evaluations.append(ev)
                        if ev.verdict == "accept":
                            winning_blueprints.append(ev.blueprint_id)

                    if split_reason and await self._try_split_node(
                        run=run,
                        parent=node,
                        reason=split_reason,
                        nodes=nodes,
                        groups_by_cat=groups_by_cat,
                    ):
                        retired_split_ids.add(node.node_id)
                        continue

                    if node.status == "completed":
                        completed_ids.add(node.node_id)
                    else:
                        failed_ids.add(node.node_id)
                        cat_recipes = [r for r in recalled.recipes if r.category == node.category]
                        if cat_recipes:
                            await self.memory.penalize_applied_recipes(cat_recipes)

                await _sync_dynamic_nodes()
                now_mono = time.monotonic()
                if controller.completed_outcomes:
                    blackboard.set(
                        "node_outcomes", json.dumps(controller.completed_outcomes)
                    )
                if controller.total_tokens > 0:
                    run.total_tokens = controller.total_tokens
                    run.spent_usd = controller.cost_usd
                else:
                    run.total_tokens = self.llm.total_tokens - tokens_start
                    run.spent_usd = self.llm.total_cost_usd - cost_start
                if finished_any or (now_mono - last_oversight_at) >= 1.2:
                    last_oversight_at = now_mono
                    await self.db.update_task_run(run)

                if not controller.budget_warned and run.spent_usd >= 0.75 * run.budget_usd:
                    controller.budget_warned = True
                    await self.event_bus.publish(
                        OrrivenEvent(
                            task_run_id=run.task_run_id,
                            event_type="log_line",
                            source_id="orriven",
                            summary=(
                                f"Budget reached 75% (${run.spent_usd:.4f}/${run.budget_usd:.2f})."
                            ),
                        )
                    )

                if finished_any or comms.peek_inbox("orriven"):
                    await self._process_coordinator_inbox(run, controller, comms)
                if finished_any:
                    await self._homeostasis_tick(
                        run,
                        controller,
                        evaluations,
                        completed_count=len(completed_ids),
                        failed_count=len(failed_ids),
                    )

            if run.status not in ("cancelled", "paused"):
                run.status = (
                    "completed"
                    if len(completed_ids) + len(retired_split_ids) == len(nodes) and not failed_ids
                    else "failed"
                )
            await self.db.update_task_run(run)

            duration_s = time.perf_counter() - started_t
            primary_topology = topology_override or (
                next(iter(groups_by_cat.values())).topology
                if groups_by_cat
                else "parallel_swarm"
            )
            with llm_usage_scope(purpose="memory"):
                await self.memory.consolidate_run(
                    run=run,
                    nodes=nodes,
                    evaluations=evaluations,
                    winning_blueprint_ids=sorted(set(winning_blueprints)),
                    duration_s=duration_s,
                    group_topology=primary_topology,
                )

            if controller.completed_outcomes:
                blackboard.set(
                    "node_outcomes", json.dumps(controller.completed_outcomes)
                )
            if controller.total_tokens > 0:
                run.total_tokens = controller.total_tokens
                run.spent_usd = controller.cost_usd
            else:
                run.total_tokens = max(0, self.llm.total_tokens - tokens_start)
                run.spent_usd = max(0.0, self.llm.total_cost_usd - cost_start)
            await self.db.update_task_run(run)

            if session_id:
                report_md = await self._build_completion_report(
                    run=run,
                    nodes=nodes,
                    completed_ids=completed_ids,
                    evaluations=evaluations,
                    controller=controller,
                    blackboard=blackboard,
                    resolved_root=resolved_root,
                    duration_s=duration_s,
                )
                await self.db.add_session_message(
                    SessionMessage(
                        session_id=session_id,
                        task_run_id=run.task_run_id,
                        role="orriven",
                        content=report_md,
                        prompt_tokens=controller.prompt_tokens
                        if controller.total_tokens > 0
                        else max(0, self.llm.prompt_tokens - prompt_start),
                        completion_tokens=controller.completion_tokens
                        if controller.total_tokens > 0
                        else max(0, self.llm.completion_tokens - comp_start),
                        cost_usd=run.spent_usd,
                        latency_ms=round(duration_s * 1000.0, 2),
                        model_used=self.settings.llm.specialist.model,
                    )
                )

            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=run.task_run_id,
                    event_type="run_completed" if run.status == "completed" else "run_failed",
                    source_id="orriven",
                    summary=f"Run {run.status}: {len(completed_ids)}/{len(nodes)} tasks succeeded.",
                    payload=run.model_dump(mode="json"),
                )
            )
            return run
        except Exception as exc:
            logging.getLogger(__name__).exception("TaskRun %s failed", run.task_run_id)
            run.status = "cancelled" if controller.cancelled else "failed"
            fail_msg = "Run cancelled." if controller.cancelled else f"Run failed: {exc}"
            with contextlib.suppress(Exception):
                await self.db.update_task_run(run)
            if session_id:
                with contextlib.suppress(Exception):
                    await self.db.add_session_message(
                        SessionMessage(
                            session_id=session_id,
                            task_run_id=run.task_run_id,
                            role="orriven",
                            content=fail_msg,
                        )
                    )
            with contextlib.suppress(Exception):
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=run.task_run_id,
                        event_type="run_failed",
                        source_id="orriven",
                        summary=fail_msg,
                    )
                )
            raise
        finally:
            with contextlib.suppress(Exception):
                retry_scope.__exit__(None, None, None)
            with contextlib.suppress(Exception):
                usage_scope.__exit__(None, None, None)
            self.active_browser_hubs.pop(run.task_run_id, None)
            if browser_hub is not None:
                with contextlib.suppress(Exception):
                    await browser_hub.close()
            if web_research is not None:
                with contextlib.suppress(Exception):
                    await web_research.close()
            if mcp_bridge is not None:
                with contextlib.suppress(Exception):
                    await mcp_bridge.close()
            if isinstance(ws_provider, GitWorkspaceProvider):
                with contextlib.suppress(Exception):
                    await ws_provider.cleanup_integration()
            self.evolution.clear_run_state(run.task_run_id)
            self.active_runs.pop(run.task_run_id, None)

    async def _emit_phase(
        self,
        task_run_id: str,
        summary: str,
        *,
        event_type: EventType = "log_line",
        source_id: str = "orriven",
        payload: dict[str, Any] | None = None,
    ) -> None:
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type=event_type,
                source_id=source_id,
                summary=summary,
                payload=payload or {},
            )
        )

    def _default_topology(self, category: str) -> GroupTopology:
        if "verification" in category or "qa" in category:
            return "critic_pair"
        return "parallel_swarm"

    def _default_access_tier(self, blueprint: AgentBlueprint) -> AccessTier:
        if blueprint.model_tier == "architect" or blueprint.lifecycle_state == "elite":
            return "lead"
        if blueprint.model_tier == "fast_worker" and self.settings.sandbox.mode == "docker":
            return "restricted"
        return "contributor"

    async def _ensure_group(
        self,
        task_run_id: str,
        groups_by_cat: dict[str, AgentGroup],
        category: str,
        *,
        topology: GroupTopology = "parallel_swarm",
    ) -> AgentGroup:
        if category not in groups_by_cat:
            grp = AgentGroup(
                task_run_id=task_run_id,
                name=f"{category.replace('_', ' ').title()} Group",
                category=category,
                topology=topology,
            )
            await self.db.upsert_group(grp)
            groups_by_cat[category] = grp
            await self._emit_phase(
                task_run_id,
                f"Formed {grp.name} ({topology.replace('_', ' ')}).",
                event_type="group_updated",
                payload=grp.model_dump(mode="json"),
            )
        return groups_by_cat[category]

    async def _try_split_node(
        self,
        *,
        run: TaskRun,
        parent: TaskNode,
        reason: str,
        nodes: list[TaskNode],
        groups_by_cat: dict[str, AgentGroup],
    ) -> bool:
        """Split a stalled or split-requested TaskNode into smaller sub-nodes dynamically."""
        if (
            run.replan_cycles >= self.settings.coordinator.max_replan_cycles
            or len(nodes) >= self.settings.coordinator.max_total_nodes
        ):
            return False

        children = await self.planner.split_node(
            task_run_id=run.task_run_id, node=parent, reason=reason
        )
        if not children:
            return False

        run.replan_cycles += 1
        await self.db.update_task_run(run)

        parent.status = "reassigned"
        await self.db.upsert_task_node(parent)

        leaf_ids = [c.node_id for c in children]
        for child in children:
            grp = await self._ensure_group(run.task_run_id, groups_by_cat, child.category)
            child.assigned_group_id = grp.group_id
            await self.db.upsert_task_node(child)
            nodes.append(child)

        for existing in nodes:
            if parent.node_id in existing.depends_on and existing.node_id not in leaf_ids:
                existing.depends_on = [
                    *(d for d in existing.depends_on if d != parent.node_id),
                    leaf_ids[-1],
                ]
                await self.db.upsert_task_node(existing)

        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=run.task_run_id,
                event_type="log_line",
                source_id="orriven",
                summary=f"Split '{parent.title}' into {len(children)} smaller tasks.",
            )
        )
        return True

    async def _prepare_wave_assignments(
        self,
        *,
        run: TaskRun,
        ready_nodes: list[TaskNode],
        groups_by_cat: dict[str, AgentGroup],
        controller: RunController,
        ws_provider: WorkspaceProvider,
    ) -> dict[str, tuple[AgentBlueprint, AgentInstance, Path]]:
        """Spawn distinct blueprints & instances concurrently so peers see each other on turn 0."""
        eligible = [
            node
            for node in ready_nodes
            if groups_by_cat[node.category].topology != "tournament"
        ]
        if not eligible:
            return {}

        assign_lock = asyncio.Lock()

        async def _prepare_one(
            node: TaskNode,
        ) -> tuple[str, tuple[AgentBlueprint, AgentInstance, Path]]:
            group = groups_by_cat[node.category]
            await self._emit_phase(
                run.task_run_id,
                f"Assigning specialist in {group.name} for '{node.title}'.",
                event_type="node_started",
                payload={
                    "node_id": node.node_id,
                    "group_id": group.group_id,
                    "category": node.category,
                    "title": node.title,
                },
            )

            base_sig = controller.resolve_signal(group.group_id, None)
            exploration = max(0.05, min(0.60, base_sig.exploration_gain * 0.5))
            preferred_bp_id = controller.preferred_blueprints.pop(node.node_id, None)
            blueprint: AgentBlueprint | None = None
            async with assign_lock:
                if preferred_bp_id and preferred_bp_id not in controller.active_blueprint_ids:
                    cand_bp = await self.db.get_blueprint(preferred_bp_id)
                    if cand_bp is not None and cand_bp.lifecycle_state != "destructed":
                        blueprint = cand_bp
                        controller.active_blueprint_ids.add(blueprint.blueprint_id)
                avoid_snapshot = set(controller.active_blueprint_ids)

            if blueprint is None:
                blueprint = await self.evolution.select_or_synthesize(
                    task_run_id=run.task_run_id,
                    node=node,
                    domain=run.domain,
                    exploration_rate=exploration,
                    avoid_blueprint_ids=avoid_snapshot,
                )

            async with assign_lock:
                controller.active_blueprint_ids.add(blueprint.blueprint_id)
                seq = controller.next_blueprint_seq(blueprint.blueprint_id)
                inst_display = (
                    blueprint.chosen_name if seq == 1 else f"{blueprint.chosen_name} ({seq})"
                )
                instance = AgentInstance(
                    task_run_id=run.task_run_id,
                    blueprint_id=blueprint.blueprint_id,
                    group_id=group.group_id,
                    display_name=inst_display,
                    category=node.category,
                    access_tier=self._default_access_tier(blueprint),
                    model_tier=blueprint.model_tier,
                    role_label=node.category.replace("_", " "),
                    workspace_path="",
                    status="running",
                )

            agent_ws = await ws_provider.create_agent_workspace(instance.instance_id)
            instance.workspace_path = str(agent_ws)
            await ws_provider.pull_latest(instance.instance_id, agent_ws)
            if controller.acl_manager is not None:
                controller.acl_manager.register_agent(instance, agent_ws)

            async with assign_lock:
                if instance.instance_id not in group.member_instance_ids:
                    group.member_instance_ids.append(instance.instance_id)
                    await self.db.upsert_group(group)

            await self.db.upsert_instance(instance)
            node.assigned_instance_id = instance.instance_id
            node.status = "running"
            await self.db.upsert_task_node(node)

            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=run.task_run_id,
                    event_type="agent_spawned",
                    source_id=instance.instance_id,
                    summary=f"{instance.display_name} started '{node.title}'.",
                    payload=instance.model_dump(mode="json"),
                )
            )
            return node.node_id, (blueprint, instance, agent_ws)

        pairs = await asyncio.gather(*(_prepare_one(node) for node in eligible))
        return dict(pairs)

    async def _build_completion_report(
        self,
        *,
        run: TaskRun,
        nodes: list[TaskNode],
        completed_ids: set[str],
        evaluations: list[EvaluationRecord],
        controller: RunController,
        blackboard: Blackboard,
        resolved_root: Path,
        duration_s: float,
    ) -> str:
        """Build a detailed Markdown summary with findings, workspace files, and team outcomes."""
        proposals = await self.db.list_proposals(task_run_id=run.task_run_id)
        instances = await self.db.list_instances(run.task_run_id)
        messages = await self.db.list_messages(run.task_run_id)
        eval_by_node = {ev.task_node_id: ev for ev in evaluations}
        inst_by_id = {i.instance_id: i for i in instances}

        changed_files: list[str] = []
        seen_files: set[str] = set()
        for prop in proposals:
            if prop.status in ("approved", "merged", "pending", "awaiting_review"):
                for fc in prop.files_changed:
                    p = fc.path.strip()
                    if p and p not in seen_files:
                        seen_files.add(p)
                        changed_files.append(p)

        bb_raw = blackboard.snapshot()
        bb_facts = {
            k: v
            for k, v in bb_raw.items()
            if k not in ("attachments", "attachment_project_root", "orriven_executive_notes")
        }

        task_rows: list[str] = []
        for n in nodes:
            if n.status == "reassigned":
                continue
            inst = inst_by_id.get(n.assigned_instance_id or "")
            agent_label = inst.display_name if inst else "unassigned"
            ev = eval_by_node.get(n.node_id)
            score_label = f" (score {ev.composite_score:.2f})" if ev else ""
            outcome_text = controller.completed_outcomes.get(n.node_id, "")
            summary_tail = f" — {outcome_text}" if outcome_text else f" — status: `{n.status}`"
            task_rows.append(f"- **{n.title}** (`{agent_label}`{score_label}){summary_tail}")

        synthesis_text = ""
        if (
            self.llm._transport == self.llm._litellm_transport
            and completed_ids
            and not controller.cancelled
        ):
            excerpts: list[str] = []
            total_chars = 0
            for rel_path in changed_files[:6]:
                target = resolved_root / rel_path
                if not target.is_file():
                    continue
                with contextlib.suppress(Exception):
                    raw_text = target.read_text(encoding="utf-8", errors="replace").strip()
                    if raw_text:
                        snippet = raw_text[:1200]
                        if total_chars + len(snippet) > 6000:
                            break
                        total_chars += len(snippet)
                        excerpts.append(f"### File: {rel_path}\n{snippet}")

            prompt_parts = [
                f"User goal: {run.goal}",
                f"Run status: {run.status} ({len(completed_ids)}/{len(nodes)} tasks completed)",
                "Completed team outcomes:\n" + ("\n".join(task_rows) or "None"),
            ]
            if bb_facts:
                prompt_parts.append(
                    "Shared blackboard findings:\n" + json.dumps(bb_facts, indent=2)[:2500]
                )
            if excerpts:
                prompt_parts.append("Deliverable file excerpts:\n" + "\n\n".join(excerpts))
            prompt_parts.append(
                "Write a clear, helpful Markdown summary directly answering the user's goal "
                "based on the team's verified work. Highlight concrete findings/results first, "
                "and reference key files naturally. Be thorough yet concise (under 400 words)."
            )
            with contextlib.suppress(Exception):
                resp = await self.llm.complete(
                    [
                        LLMMessage(
                            role="system",
                            content=(
                                "You are Orriven summarizing a completed multi-agent task run. "
                                "Present verified conclusions and file deliverables clearly "
                                "in Markdown."
                            ),
                        ),
                        LLMMessage(role="user", content="\n\n".join(prompt_parts)),
                    ],
                    tier="architect",
                    temperature=0.25,
                    max_tokens=1200,
                )
                synthesis_text = resp.content.strip()

        status_heading = (
            "Task Run Completed"
            if run.status == "completed"
            else "Task Run Cancelled"
            if run.status == "cancelled"
            else "Task Run Paused"
            if run.status == "paused"
            else "Task Run Failed"
        )
        metrics_line = (
            f"{len(completed_ids)}/{len(nodes)} task(s) · "
            f"{len(instances)} agent instance(s) · "
            f"{len(messages)} inter-agent message(s) · "
            f"{duration_s:.1f}s · `${run.spent_usd:.4f}` · `{run.total_tokens}` tokens"
        )

        sections = [f"### {status_heading}\n{metrics_line}"]
        if synthesis_text:
            sections.append(f"#### Summary\n{synthesis_text}")
        elif bb_facts:
            bb_lines = "\n".join(
                f"- **{k}**: {str(v)[:240]}" for k, v in list(bb_facts.items())[:8]
            )
            sections.append(f"#### Shared Findings\n{bb_lines}")

        if changed_files:
            file_lines = "\n".join(f"- [{p}]({p})" for p in changed_files)
            sections.append(f"#### Files Created & Updated ({len(changed_files)})\n{file_lines}")
        else:
            sections.append("#### Files Created & Updated\n- No workspace files were modified.")

        if task_rows:
            sections.append("#### Team Breakdown\n" + "\n".join(task_rows))

        return "\n\n".join(sections)

    async def _execute_node_with_topology(
        self,
        *,
        run: TaskRun,
        node: TaskNode,
        group: AgentGroup,
        controller: RunController,
        ws_provider: WorkspaceProvider,
        runtime: AgentRuntime,
        recalled_recipes: list[MicroTaskRecipe],
        recalled_antipatterns: list[AntiPatternRecord],
        all_nodes: list[TaskNode] | None = None,
        preallocated: tuple[AgentBlueprint, AgentInstance, Path] | None = None,
    ) -> tuple[TaskNode, EvaluationRecord | None, str | None]:
        """Dispatch a TaskNode using tournament or standard/critic_pair topology."""
        if group.topology == "tournament":
            return await self._run_tournament_node(
                run=run,
                node=node,
                group=group,
                controller=controller,
                ws_provider=ws_provider,
                runtime=runtime,
                recalled_recipes=recalled_recipes,
                recalled_antipatterns=recalled_antipatterns,
                all_nodes=all_nodes,
            )

        return await self._run_single_node(
            run=run,
            node=node,
            group=group,
            controller=controller,
            ws_provider=ws_provider,
            runtime=runtime,
            recalled_recipes=recalled_recipes,
            recalled_antipatterns=recalled_antipatterns,
            all_nodes=all_nodes,
            preallocated=preallocated,
        )

    @staticmethod
    def _build_upstream_context(
        node: TaskNode, controller: RunController
    ) -> str | None:
        items = [
            controller.completed_outcomes[dep]
            for dep in node.depends_on
            if dep in controller.completed_outcomes
        ]
        return "\n".join(f"- {item}" for item in items) if items else None

    async def _run_tournament_node(
        self,
        *,
        run: TaskRun,
        node: TaskNode,
        group: AgentGroup,
        controller: RunController,
        ws_provider: WorkspaceProvider,
        runtime: AgentRuntime,
        recalled_recipes: list[MicroTaskRecipe],
        recalled_antipatterns: list[AntiPatternRecord],
        all_nodes: list[TaskNode] | None = None,
    ) -> tuple[TaskNode, EvaluationRecord | None, str | None]:
        """Spawn two competing blueprints for a task and merge only the winner."""
        await self._emit_phase(
            run.task_run_id,
            f"Waking competing specialists in {group.name} for '{node.title}'.",
            event_type="node_started",
            payload={
                "node_id": node.node_id,
                "group_id": group.group_id,
                "category": node.category,
                "title": node.title,
            },
        )
        bp_a = await self.evolution.select_or_synthesize(
            task_run_id=run.task_run_id,
            node=node,
            domain=run.domain,
            exploration_rate=0.0,
        )
        bp_b = await self.evolution.select_or_synthesize(
            task_run_id=run.task_run_id,
            node=node,
            domain=run.domain,
            exploration_rate=1.0,
            avoid_blueprint_ids={bp_a.blueprint_id},
        )
        upstream_ctx = self._build_upstream_context(node, controller)

        async def _trial(
            slot: int, bp: AgentBlueprint
        ) -> tuple[
            AgentBlueprint,
            AgentInstance,
            Path,
            ChangeProposal | None,
            EvaluationRecord,
            str,
            list[str],
        ]:
            inst = AgentInstance(
                task_run_id=run.task_run_id,
                blueprint_id=bp.blueprint_id,
                group_id=group.group_id,
                display_name=f"{bp.chosen_name}·T{slot}",
                category=node.category,
                access_tier=self._default_access_tier(bp),
                model_tier=bp.model_tier,
                role_label=node.category.replace("_", " "),
                workspace_path="",
                status="running",
            )
            ws = await ws_provider.create_agent_workspace(inst.instance_id)
            inst.workspace_path = str(ws)
            await ws_provider.pull_latest(inst.instance_id, ws)
            if controller.acl_manager is not None:
                controller.acl_manager.register_agent(inst, ws)
            if inst.instance_id not in group.member_instance_ids:
                group.member_instance_ids.append(inst.instance_id)
                await self.db.upsert_group(group)
            await self.db.upsert_instance(inst)
            await self._emit_phase(
                run.task_run_id,
                f"{inst.display_name} started tournament trial on '{node.title}'.",
                event_type="agent_spawned",
                source_id=inst.instance_id,
                payload=inst.model_dump(mode="json"),
            )
            if node.assigned_instance_id is None:
                node.assigned_instance_id = inst.instance_id
                node.status = "running"
                await self.db.upsert_task_node(node)

            res = await runtime.execute_node(
                task_run_id=run.task_run_id,
                node=node,
                blueprint=bp,
                instance=inst,
                workspace_dir=ws,
                neuro_signal=controller.resolve_signal(group.group_id, inst.instance_id),
                domain=run.domain,
                signal_provider=lambda g=group.group_id, i=inst.instance_id: (
                    controller.resolve_signal(g, i)
                ),
                recipes=recalled_recipes,
                antipatterns=recalled_antipatterns,
                upstream_context=upstream_ctx,
                peer_nodes=all_nodes,
            )
            prop = await ws_provider.build_proposal(
                agent_id=inst.instance_id,
                agent_workspace=ws,
                task_node_id=node.node_id,
                summary=res.summary,
                verification_claims=res.verification_claims,
            )
            ev = await self.scorer.evaluate(
                task_run_id=run.task_run_id,
                domain=run.domain,
                node=node,
                blueprint=bp,
                instance_id=inst.instance_id,
                workspace_dir=ws,
                execution=res,
                proposal=prop,
            )
            await self.db.insert_evaluation(ev)
            await self.evolution.record_outcome(
                task_run_id=run.task_run_id,
                blueprint=bp,
                evaluation=ev,
                tokens_used=res.tokens_used,
            )
            return bp, inst, ws, prop, ev, res.summary, res.files_touched

        trials = await asyncio.gather(_trial(1, bp_a), _trial(2, bp_b))
        trials_sorted = sorted(trials, key=lambda t: t[4].composite_score, reverse=True)
        winner = trials_sorted[0]
        loser = trials_sorted[1]

        try:
            win_bp, win_inst, win_ws, win_prop, win_ev, win_sum, win_files = winner
            if win_prop is not None:
                await self.db.upsert_proposal(win_prop)
            if win_ev.verdict == "accept":
                merged_ok = (
                    True
                    if win_prop is None
                    else await self._approve_and_merge_proposal(
                        run=run,
                        controller=controller,
                        ws_provider=ws_provider,
                        runtime=runtime,
                        node=node,
                        blueprint=win_bp,
                        instance=win_inst,
                        proposal=win_prop,
                        agent_ws=win_ws,
                    )
                )
                if merged_ok:
                    node.status = "completed"
                    node.assigned_instance_id = win_inst.instance_id
                    await self.db.upsert_task_node(node)
                    controller.completed_outcomes[node.node_id] = (
                        f"{node.title} ({win_bp.chosen_name}): {win_sum[:160]} | "
                        f"files: {', '.join(win_files) or 'none'}"
                    )
                    await self._emit_phase(
                        run.task_run_id,
                        f"Completed '{node.title}' (winner: {win_bp.chosen_name}).",
                        event_type="node_completed",
                        source_id=win_inst.instance_id,
                    )
                    return node, win_ev, None

            node.status = "failed"
            await self.db.upsert_task_node(node)
            return node, win_ev, None
        finally:
            winner_id = winner[1].instance_id
            for _, inst, ws, _, _, _, _ in (winner, loser):
                inst.status = "completed" if inst.instance_id == winner_id else "terminated"
                await self.db.upsert_instance(inst)
                await ws_provider.cleanup_agent_workspace(inst.instance_id, ws)

    async def _run_single_node(
        self,
        *,
        run: TaskRun,
        node: TaskNode,
        group: AgentGroup,
        controller: RunController,
        ws_provider: WorkspaceProvider,
        runtime: AgentRuntime,
        recalled_recipes: list[MicroTaskRecipe],
        recalled_antipatterns: list[AntiPatternRecord],
        all_nodes: list[TaskNode] | None = None,
        preallocated: tuple[AgentBlueprint, AgentInstance, Path] | None = None,
    ) -> tuple[TaskNode, EvaluationRecord | None, str | None]:
        """Execute, review, score, and evolve agents for a single TaskNode."""
        avoid_blueprints: set[str] = set()
        last_eval: EvaluationRecord | None = None
        upstream_ctx = self._build_upstream_context(node, controller)

        if preallocated is None:
            await self._emit_phase(
                run.task_run_id,
                f"Assigning specialist in {group.name} for '{node.title}'.",
                event_type="node_started",
                payload={
                    "node_id": node.node_id,
                    "group_id": group.group_id,
                    "category": node.category,
                    "title": node.title,
                },
            )

        for attempt in range(3):
            if attempt == 0 and preallocated is not None:
                blueprint, instance, agent_ws = preallocated
            else:
                base_sig = controller.resolve_signal(group.group_id, None)
                exploration = max(0.05, min(0.60, base_sig.exploration_gain * 0.5))
                preferred_bp_id = (
                    controller.preferred_blueprints.pop(node.node_id, None)
                    if attempt == 0
                    else None
                )
                blueprint = None
                if preferred_bp_id and preferred_bp_id not in avoid_blueprints:
                    cand_bp = await self.db.get_blueprint(preferred_bp_id)
                    if cand_bp is not None and cand_bp.lifecycle_state != "destructed":
                        blueprint = cand_bp
                if blueprint is None:
                    blueprint = await self.evolution.select_or_synthesize(
                        task_run_id=run.task_run_id,
                        node=node,
                        domain=run.domain,
                        exploration_rate=exploration if attempt == 0 else 0.0,
                        avoid_blueprint_ids=avoid_blueprints | controller.active_blueprint_ids,
                    )
                controller.active_blueprint_ids.add(blueprint.blueprint_id)
                seq = controller.next_blueprint_seq(blueprint.blueprint_id)
                inst_display = (
                    blueprint.chosen_name if seq == 1 else f"{blueprint.chosen_name} ({seq})"
                )
                instance = AgentInstance(
                    task_run_id=run.task_run_id,
                    blueprint_id=blueprint.blueprint_id,
                    group_id=group.group_id,
                    display_name=inst_display,
                    category=node.category,
                    access_tier=self._default_access_tier(blueprint),
                    model_tier=blueprint.model_tier,
                    role_label=node.category.replace("_", " "),
                    workspace_path="",
                    status="running",
                )
                agent_ws = await ws_provider.create_agent_workspace(instance.instance_id)
                instance.workspace_path = str(agent_ws)
                await ws_provider.pull_latest(instance.instance_id, agent_ws)
                if controller.acl_manager is not None:
                    controller.acl_manager.register_agent(instance, agent_ws)

                if instance.instance_id not in group.member_instance_ids:
                    group.member_instance_ids.append(instance.instance_id)
                    await self.db.upsert_group(group)

                await self.db.upsert_instance(instance)
                node.assigned_instance_id = instance.instance_id
                node.status = "running"
                await self.db.upsert_task_node(node)

                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=run.task_run_id,
                        event_type="agent_spawned",
                        source_id=instance.instance_id,
                        summary=f"{instance.display_name} started '{node.title}'.",
                        payload=instance.model_dump(mode="json"),
                    )
                )

            try:
                revision_feedback: str | None = None
                for rev in range(2):
                    sig = controller.resolve_signal(group.group_id, instance.instance_id)
                    node_max_turns = 12
                    exec_res = await runtime.execute_node(
                        task_run_id=run.task_run_id,
                        node=node,
                        blueprint=blueprint,
                        instance=instance,
                        workspace_dir=agent_ws,
                        neuro_signal=sig,
                        domain=run.domain,
                        signal_provider=lambda g=group.group_id, i=instance.instance_id: (
                            controller.resolve_signal(g, i)
                        ),
                        recipes=recalled_recipes,
                        antipatterns=recalled_antipatterns,
                        revision_feedback=revision_feedback,
                        upstream_context=upstream_ctx,
                        peer_nodes=all_nodes,
                        max_turns=node_max_turns,
                    )

                    if exec_res.reassignment_request is not None:
                        split_req = await self._handle_reassignment(
                            run,
                            controller,
                            node,
                            exec_res.reassignment_request,
                            avoid_blueprints,
                            blueprint,
                        )
                        if split_req is not None:
                            return node, last_eval, split_req
                        break

                    proposal = await ws_provider.build_proposal(
                        agent_id=instance.instance_id,
                        agent_workspace=agent_ws,
                        task_node_id=node.node_id,
                        summary=exec_res.summary,
                        verification_claims=exec_res.verification_claims,
                    )
                    if proposal is not None:
                        await self.db.upsert_proposal(proposal)
                        await self.event_bus.publish(
                            OrrivenEvent(
                                task_run_id=run.task_run_id,
                                event_type="proposal_created",
                                source_id=instance.instance_id,
                                summary=(
                                    f"{blueprint.chosen_name} submitted "
                                    f"{len(proposal.files_changed)} file(s) for review."
                                ),
                                payload=proposal.model_dump(mode="json"),
                            )
                        )

                    if group.topology == "critic_pair" and proposal is not None and rev == 0:
                        await self._emit_phase(
                            run.task_run_id,
                            (
                                f"Critic pair reviewing {blueprint.chosen_name}'s changes "
                                f"for '{node.title}'."
                            ),
                        )
                        critic_notes = await self._critic_review(node=node, proposal=proposal)
                        if critic_notes:
                            revision_feedback = critic_notes
                            proposal.status = "changes_requested"
                            proposal.reviewer_notes = critic_notes
                            await self.db.upsert_proposal(proposal)
                            continue

                    await self._emit_phase(
                        run.task_run_id,
                        f"Evaluating {blueprint.chosen_name}'s output for '{node.title}'...",
                    )
                    ev = await self.scorer.evaluate(
                        task_run_id=run.task_run_id,
                        domain=run.domain,
                        node=node,
                        blueprint=blueprint,
                        instance_id=instance.instance_id,
                        workspace_dir=agent_ws,
                        execution=exec_res,
                        proposal=proposal,
                    )
                    last_eval = ev
                    await self.db.insert_evaluation(ev)
                    await self.event_bus.publish(
                        OrrivenEvent(
                            task_run_id=run.task_run_id,
                            event_type="score_recorded",
                            source_id="orriven",
                            summary=(
                                f"Scored {blueprint.chosen_name} on '{node.title}': "
                                f"{ev.composite_score:.2f} ({ev.verdict})."
                            ),
                            payload=ev.model_dump(mode="json"),
                        )
                    )

                    updated_bp = await self.evolution.record_outcome(
                        task_run_id=run.task_run_id,
                        blueprint=blueprint,
                        evaluation=ev,
                        tokens_used=exec_res.tokens_used,
                    )
                    if updated_bp.lifecycle_state == "destructed":
                        await self.evolution.mutate_replacement(
                            task_run_id=run.task_run_id,
                            failed_bp=updated_bp,
                            node=node,
                            failure_tags=ev.failure_tags,
                        )

                    if ev.verdict == "accept":
                        if proposal is not None:
                            merged_ok = await self._approve_and_merge_proposal(
                                run=run,
                                controller=controller,
                                ws_provider=ws_provider,
                                runtime=runtime,
                                node=node,
                                blueprint=blueprint,
                                instance=instance,
                                proposal=proposal,
                                agent_ws=agent_ws,
                            )
                            if not merged_ok:
                                avoid_blueprints.add(blueprint.blueprint_id)
                                break
                        node.status = "completed"
                        instance.status = "completed"
                        controller.completed_outcomes[node.node_id] = (
                            f"{node.title} ({blueprint.chosen_name}): "
                            f"{exec_res.summary[:160]} | "
                            f"files: {', '.join(exec_res.files_touched) or 'none'}"
                        )
                        await self.db.upsert_task_node(node)
                        await self.db.upsert_instance(instance)
                        await self.event_bus.publish(
                            OrrivenEvent(
                                task_run_id=run.task_run_id,
                                event_type="node_completed",
                                source_id=instance.instance_id,
                                summary=f"Completed '{node.title}'.",
                            )
                        )
                        return node, ev, None

                    if ev.verdict == "revise" and rev == 0:
                        revision_feedback = "; ".join(ev.evidence[:3]) or "Please resolve issues."
                        if proposal is not None:
                            proposal.status = "changes_requested"
                            proposal.reviewer_notes = revision_feedback
                            await self.db.upsert_proposal(proposal)
                        continue

                    avoid_blueprints.add(blueprint.blueprint_id)
                    if proposal is not None:
                        proposal.status = "rejected"
                        proposal.reviewer_notes = "; ".join(ev.evidence[:2])
                        await self.db.upsert_proposal(proposal)
                    break
            finally:
                controller.active_blueprint_ids.discard(blueprint.blueprint_id)
                self.evolution._claimed_bps.get(run.task_run_id, set()).discard(
                    blueprint.blueprint_id
                )
                if instance.status == "running":
                    instance.status = "terminated"
                    await self.db.upsert_instance(instance)
                await ws_provider.cleanup_agent_workspace(instance.instance_id, agent_ws)

        # Fallback: split node dynamically before failing hard if replan budget remains
        if run.replan_cycles < self.settings.coordinator.max_replan_cycles:
            return node, last_eval, "Task failed across attempts; splitting into sub-tasks."

        node.status = "failed"
        await self.db.upsert_task_node(node)
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=run.task_run_id,
                event_type="node_failed",
                source_id="orriven",
                summary=f"Task failed after retries: '{node.title}'.",
            )
        )
        return node, last_eval, None

    async def _critic_review(self, *, node: TaskNode, proposal: ChangeProposal) -> str | None:
        """Critic-pair pre-merge inspection returning feedback only if defects exist."""
        resp = await self.llm.complete(
            [
                LLMMessage(
                    role="system",
                    content=(
                        "You are the group verifier. Reply 'OK' if the patch cleanly satisfies "
                        "the task criteria, or return a concise 1-2 sentence fix request."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=(
                        f"Task: {node.title}\nCriteria: {', '.join(node.acceptance_criteria)}\n"
                        f"Patch:\n{proposal.patch_text[:3000]}"
                    ),
                ),
            ],
            tier="architect",
            temperature=0.1,
        )
        text = resp.content.strip()
        if not text or text.upper().startswith("OK"):
            return None
        return text[:300]

    async def _handle_reassignment(
        self,
        run: TaskRun,
        controller: RunController,
        node: TaskNode,
        req: ReassignmentRequest,
        avoid_blueprints: set[str],
        current_bp: AgentBlueprint,
    ) -> str | None:
        """Process bottom-up reassignment/split requests under Orriven Overseer guardrails."""
        if req.request_type == "request_split":
            req.status = "approved"
            await self.db.upsert_reassignment(req)
            return req.reason

        if node.reassignment_count >= 2:
            req.status = "denied"
            await self.db.upsert_reassignment(req)
            return None

        req.status = "approved"
        node.reassignment_count += 1
        if req.recommended_category:
            node.category = req.recommended_category
        if req.request_type in ("volunteer_transfer", "propose_swap") and req.target_node_id:
            all_nodes = await self.db.list_task_nodes(run.task_run_id)
            target = next((n for n in all_nodes if n.node_id == req.target_node_id), None)
            if target is not None and target.status in ("pending", "ready"):
                if req.request_type == "propose_swap":
                    target.category, node.category = node.category, target.category
                else:
                    target.assigned_instance_id = req.source_instance_id
                    controller.preferred_blueprints[target.node_id] = current_bp.blueprint_id
                await self.db.upsert_task_node(target)

        avoid_blueprints.add(current_bp.blueprint_id)
        await self.db.upsert_reassignment(req)
        await self.db.upsert_task_node(node)
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=run.task_run_id,
                event_type="reassignment_decided",
                source_id="orriven",
                summary=f"Reassigned '{node.title}' ({req.request_type}) to {node.category}.",
                payload=req.model_dump(mode="json"),
            )
        )
        return None

    async def _approve_and_merge_proposal(
        self,
        *,
        run: TaskRun,
        controller: RunController,
        ws_provider: WorkspaceProvider,
        runtime: AgentRuntime,
        node: TaskNode,
        blueprint: AgentBlueprint,
        instance: AgentInstance,
        proposal: ChangeProposal,
        agent_ws: Path,
    ) -> bool:
        """Approve/gate a ChangeProposal, attempt merge, and resolve conflicts if needed."""
        if run.autonomy in ("guarded", "copilot"):
            waiter = controller.wait_for_proposal(proposal.proposal_id)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=run.task_run_id,
                    event_type="log_line",
                    source_id="orriven",
                    summary=f"Waiting for user approval on change request {proposal.proposal_id}.",
                )
            )
            await waiter.wait()
            decision = controller.get_decision(proposal.proposal_id)
            if not decision or not decision[0]:
                proposal.status = "rejected"
                proposal.reviewer_notes = decision[1] if decision else "Rejected by user"
                await self.db.upsert_proposal(proposal)
                return False

        proposal.status = "approved"
        merged = await ws_provider.merge_proposal(proposal, agent_ws)
        if merged.status == "conflicted":
            # Pull latest project revision and run a targeted conflict-resolution pass
            await ws_provider.pull_latest(instance.instance_id, agent_ws)
            await runtime.execute_node(
                task_run_id=run.task_run_id,
                node=node,
                blueprint=blueprint,
                instance=instance,
                workspace_dir=agent_ws,
                neuro_signal=controller.resolve_signal(instance.group_id, instance.instance_id),
                domain=run.domain,
                signal_provider=lambda g=instance.group_id, i=instance.instance_id: (
                    controller.resolve_signal(g, i)
                ),
                revision_feedback=(
                    f"Merge conflict detected ({merged.reviewer_notes}). "
                    "Re-apply your changes cleanly on top of the updated workspace files."
                ),
                max_turns=6,
            )
            rebuilt = await ws_provider.build_proposal(
                agent_id=instance.instance_id,
                agent_workspace=agent_ws,
                task_node_id=node.node_id,
                summary=f"{proposal.summary} (rebased)",
                verification_claims=proposal.verification_claims,
            )
            if rebuilt is not None:
                merged = await ws_provider.merge_proposal(rebuilt, agent_ws)

        await self.db.upsert_proposal(merged)
        if merged.status == "merged":
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=run.task_run_id,
                    event_type="proposal_merged",
                    source_id="orriven",
                    summary=f"Merged {len(merged.files_changed)} file(s): {merged.summary[:80]}",
                    payload=merged.model_dump(mode="json"),
                )
            )
            return True
        return False

    @staticmethod
    def _updated_signal(cur: NeuroControlSignal, **updates: object) -> NeuroControlSignal:
        return cur.model_copy(
            update={
                "signal_id": new_id("ctrl"),
                "created_at": utc_now(),
                **updates,
            }
        )

    async def _process_coordinator_inbox(
        self,
        run: TaskRun,
        controller: RunController,
        comms: CommsBus,
    ) -> None:
        """Drain and reason over incoming escalations/requests addressed to Orriven."""
        inbox = comms.drain_inbox("orriven")
        if not inbox:
            return

        actionable = [m for m in inbox if m.kind in ("escalation", "request_info")]
        for msg in inbox:
            sender_label = msg.sender_name or msg.sender_id
            note = f"[{msg.kind}] {sender_label}: {msg.summary}"
            controller.executive_notes.append(note)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=run.task_run_id,
                    event_type="log_line",
                    source_id="orriven",
                    summary=f"Orriven reviewed message from {sender_label}: {msg.summary[:80]}",
                )
            )

        decision_text = ""
        raise_rigor = any(m.kind == "escalation" for m in actionable)
        raise_attention = raise_rigor
        if actionable:
            bb_snap = controller.blackboard.snapshot() if controller.blackboard else {}
            prompt_msgs = "\n".join(
                f"- id={m.sender_id} kind={m.kind} summary={m.summary} body={m.body[:200]}"
                for m in actionable
            )
            try:
                resp = await self.llm.complete(
                    [
                        LLMMessage(
                            role="system",
                            content=(
                                "You are Orriven's executive coordinator resolving agent "
                                "escalations and organizing teams/access. Reply with strict JSON: "
                                "'decision', 'raise_rigor', 'raise_attention', "
                                "'blackboard_key' (optional), 'blackboard_value' (optional), "
                                "optional 'group_actions' ([{action, group_name, category, "
                                "topology, target_agent}]), optional 'tier_adjustments' "
                                "([{target_agent, access_tier, role_label}]), optional "
                                "'folder_grants' ([{owner_agent, target_agent, path, "
                                "permission}])."
                            ),
                        ),
                        LLMMessage(
                            role="user",
                            content=(
                                f"Goal: {run.goal}\n"
                                f"Blackboard: {json.dumps(bb_snap)}\n"
                                f"Incoming messages:\n{prompt_msgs}"
                            ),
                        ),
                    ],
                    tier="architect",
                    temperature=0.1,
                )
                parsed = parse_json_payload(resp.content) or {}
                if isinstance(parsed.get("decision"), str) and parsed["decision"].strip():
                    decision_text = parsed["decision"].strip()[:350]
                if "raise_rigor" in parsed:
                    raise_rigor = bool(parsed["raise_rigor"])
                if "raise_attention" in parsed:
                    raise_attention = bool(parsed["raise_attention"])
                bb_key = str(parsed.get("blackboard_key") or "").strip()[:64]
                bb_val = str(parsed.get("blackboard_value") or "").strip()[:350]
                if bb_key and bb_val and controller.blackboard is not None:
                    controller.blackboard.set(bb_key, bb_val)
                    await self.event_bus.publish(
                        OrrivenEvent(
                            task_run_id=run.task_run_id,
                            event_type="blackboard_updated",
                            source_id="orriven",
                            summary=f"Orriven published executive contract '{bb_key}'.",
                            payload={
                                "key": bb_key,
                                "preview": bb_val[:120],
                                "agent_id": "orriven",
                                "agent_name": "Orriven",
                            },
                        )
                    )
                if controller.acl_manager is not None:
                    for ga in parsed.get("group_actions") or []:
                        if isinstance(ga, dict) and ga.get("action"):
                            await controller.acl_manager.handle_organize_collective(
                                actor_id="orriven",
                                actor_name="Orriven",
                                actor_tier="privileged",
                                is_coordinator=True,
                                action=str(ga["action"]),
                                group_name=ga.get("group_name"),
                                group_id=ga.get("group_id"),
                                category=ga.get("category"),
                                topology=ga.get("topology"),
                                target_agent=ga.get("target_agent"),
                            )
                    for ta in parsed.get("tier_adjustments") or []:
                        if isinstance(ta, dict) and ta.get("target_agent"):
                            act = "set_access_tier" if ta.get("access_tier") else "assign_role"
                            await controller.acl_manager.handle_organize_collective(
                                actor_id="orriven",
                                actor_name="Orriven",
                                actor_tier="privileged",
                                is_coordinator=True,
                                action=act,
                                target_agent=ta.get("target_agent"),
                                access_tier=ta.get("access_tier"),
                                role_label=ta.get("role_label"),
                            )
                    for fg in parsed.get("folder_grants") or []:
                        if (
                            isinstance(fg, dict)
                            and fg.get("owner_agent")
                            and fg.get("target_agent")
                        ):
                            owner = await controller.acl_manager.resolve_instance(
                                str(fg["owner_agent"])
                            )
                            if owner is not None:
                                perm_raw = str(fg.get("permission", "read"))
                                await controller.acl_manager.handle_share_folder(
                                    owner_id=owner.instance_id,
                                    owner_name=owner.display_name,
                                    workspace_dir=Path(owner.workspace_path),
                                    action="grant",
                                    path=str(fg.get("path", ".")),
                                    target_agent=str(fg["target_agent"]),
                                    permission="write" if perm_raw == "write" else "read",
                                    granted_by="orriven",
                                )
            except Exception as exc:
                logger.debug("Optional coordinator action skipped: %s", exc)

        if not decision_text and actionable:
            decision_text = (
                "Orriven reviewed team blockers: align with Blackboard contracts, resolve "
                "root causes directly, and submit only verified artifacts."
            )

        notes_lines = list(controller.executive_notes[-8:])
        if decision_text:
            notes_lines.append(f"[executive_decision] {decision_text[:160]}")

        if controller.blackboard is not None:
            controller.blackboard.set(
                "orriven_executive_notes",
                "\n".join(notes_lines),
            )

        if raise_rigor or raise_attention:
            cur = controller.neuro_signal
            attn_delta = 0.15 if raise_attention else 0.0
            rigor_delta = 0.10 if raise_rigor else 0.0
            next_sig = self._updated_signal(
                cur,
                attention_priority=min(1.0, cur.attention_priority + attn_delta),
                precision_rigor=min(0.95, cur.precision_rigor + rigor_delta),
                directive_note=decision_text[:180] or "Clarify blockers and verify cleanly.",
            )
            await self.apply_neuro_signal(run.task_run_id, next_sig)

        if decision_text:
            inst_map = {
                inst.instance_id: inst
                for inst in await self.db.list_instances(run.task_run_id)
            }
            recipients: set[str] = {m.sender_id for m in actionable if m.sender_id}
            for inst in inst_map.values():
                if inst.status in ("running", "waiting", "idle") and (
                    raise_rigor or inst.instance_id in recipients
                ):
                    recipients.add(inst.instance_id)
            for rid in sorted(recipients):
                target_inst = inst_map.get(rid)
                await comms.send(
                    task_run_id=run.task_run_id,
                    sender_id="orriven",
                    recipient_id=rid,
                    sender_name="Orriven",
                    recipient_name=target_inst.display_name if target_inst else None,
                    kind="broadcast_decision",
                    summary=f"Orriven guidance: {decision_text[:100]}",
                    body=decision_text,
                )

    async def _homeostasis_tick(
        self,
        run: TaskRun,
        controller: RunController,
        evaluations: list[EvaluationRecord],
        *,
        completed_count: int = 0,
        failed_count: int = 0,
    ) -> None:
        """Adjust collective NeuroControlSignal and record Orriven executive state."""
        cur = controller.neuro_signal
        if evaluations:
            recent = evaluations[-3:]
            avg_recent = sum(e.composite_score for e in recent) / len(recent)
            rejected_recent = sum(1 for e in recent if e.verdict == "reject")

            if avg_recent < 0.60 or rejected_recent >= 2:
                next_sig = self._updated_signal(
                    cur,
                    precision_rigor=min(0.95, cur.precision_rigor + 0.15),
                    attention_priority=min(1.0, cur.attention_priority + 0.10),
                    inhibitory_damping=min(0.60, cur.inhibitory_damping + 0.15),
                    exploration_gain=min(0.75, cur.exploration_gain + 0.10),
                    directive_note="Raised rigor, focus, and exploration after low scores.",
                )
                await self.apply_neuro_signal(run.task_run_id, next_sig)
                cur = next_sig
            elif (
                len(recent) >= 2
                and avg_recent >= 0.85
                and (cur.inhibitory_damping > 0.05 or cur.precision_rigor > 0.75)
            ):
                next_sig = self._updated_signal(
                    cur,
                    inhibitory_damping=max(0.0, round(cur.inhibitory_damping - 0.15, 2)),
                    precision_rigor=max(0.70, round(cur.precision_rigor - 0.05, 2)),
                    directive_note="Team performing strongly; relaxed damping.",
                )
                await self.apply_neuro_signal(run.task_run_id, next_sig)
                cur = next_sig

        if controller.blackboard is not None:
            controller.blackboard.set(
                "orriven_state",
                json.dumps(
                    {
                        "completed_tasks": completed_count,
                        "failed_tasks": failed_count,
                        "evaluations": len(evaluations),
                        "precision_rigor": cur.precision_rigor,
                        "exploration_gain": cur.exploration_gain,
                        "attention_priority": cur.attention_priority,
                        "inhibitory_damping": cur.inhibitory_damping,
                        "escalations_reviewed": len(controller.executive_notes),
                    }
                ),
            )
