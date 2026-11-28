"""Five-stage cognitive agent runtime (Perceive -> Appraise -> Plan -> Act -> Reflect)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orriven.agents.collective import COLLECTIVE_CORE_TOOLS, WorkspaceACLManager
from orriven.agents.comms import BROADCAST_RECIPIENT_ALIASES, Blackboard, CommsBus
from orriven.agents.models import (
    AgentBlueprint,
    AgentInstance,
    AgentMessage,
    CognitiveState,
    MessageKind,
    ReassignmentRequest,
)
from orriven.core.config import ModelTier, SandboxSettings
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.models import ChatAttachment, DomainKind, NeuroControlSignal, TaskNode, utc_now
from orriven.core.planner import is_game_software_goal
from orriven.db.database import Database
from orriven.llm.router import LLMMessage, LLMRouter, append_text_to_content
from orriven.memory.models import AntiPatternRecord, MicroTaskRecipe
from orriven.skills.registry import SkillRegistry
from orriven.tools.attachments import build_multimodal_user_content
from orriven.tools.executor import AGENT_TOOLS_SCHEMA, ToolExecutor, parse_json_payload
from orriven.tools.mcp_bridge import MCPBridge
from orriven.tools.pc_browser import BrowserHub, PCTools
from orriven.tools.pc_desktop import DesktopTools
from orriven.tools.web_research import WebResearchClient


@dataclass
class AgentExecutionResult:
    """Outcome returned when an AgentInstance finishes or escalates a TaskNode."""

    completed: bool
    summary: str
    verification_claims: list[str] = field(default_factory=list)
    tokens_used: int = 0
    cognitive_state: CognitiveState | None = None
    reassignment_request: ReassignmentRequest | None = None
    files_touched: list[str] = field(default_factory=list)


class AgentRuntime:
    """Executes one AgentInstance on a TaskNode with metacognition and neuro-modulation."""

    def __init__(
        self,
        *,
        db: Database,
        llm: LLMRouter,
        event_bus: EventBus,
        comms: CommsBus,
        blackboard: Blackboard,
        sandbox: SandboxSettings | None = None,
        mcp_bridge: MCPBridge | None = None,
        pc_tools: PCTools | None = None,
        desktop_tools: DesktopTools | None = None,
        browser_hub: BrowserHub | None = None,
        web_research: WebResearchClient | None = None,
        project_root: Path | None = None,
        acl_manager: WorkspaceACLManager | None = None,
        skill_registry: SkillRegistry | None = None,
    ) -> None:
        self.db = db
        self.llm = llm
        self.event_bus = event_bus
        self.comms = comms
        self.blackboard = blackboard
        self.sandbox = sandbox or SandboxSettings()
        self.mcp_bridge = mcp_bridge
        self.pc_tools = pc_tools or PCTools(sandbox=self.sandbox)
        self.desktop_tools = desktop_tools or DesktopTools(sandbox=self.sandbox)
        self.browser_hub = browser_hub or BrowserHub(
            sandbox=self.sandbox,
            blackboard=blackboard,
            event_bus=event_bus,
        )
        self.web_research = web_research or WebResearchClient(sandbox=self.sandbox)
        self.project_root = project_root
        self.acl_manager = acl_manager
        self.skills = skill_registry or SkillRegistry()

    async def execute_node(
        self,
        *,
        task_run_id: str,
        node: TaskNode,
        blueprint: AgentBlueprint,
        instance: AgentInstance,
        workspace_dir: Path,
        neuro_signal: NeuroControlSignal,
        domain: DomainKind = "general",
        signal_provider: Callable[[], NeuroControlSignal] | None = None,
        recipes: list[MicroTaskRecipe] | None = None,
        antipatterns: list[AntiPatternRecord] | None = None,
        revision_feedback: str | None = None,
        upstream_context: str | None = None,
        peer_nodes: list[TaskNode] | None = None,
        max_turns: int = 12,
    ) -> AgentExecutionResult:
        """Run Perceive -> Appraise -> Plan -> Act -> Reflect for a TaskNode."""
        executor = ToolExecutor(workspace_dir, sandbox=self.sandbox)
        acl = self.acl_manager or WorkspaceACLManager(
            task_run_id=task_run_id,
            db=self.db,
            event_bus=self.event_bus,
            comms=self.comms,
        )
        acl.register_agent(instance, workspace_dir, executor)
        state = CognitiveState(
            instance_id=instance.instance_id,
            chosen_name=blueprint.chosen_name,
            current_phase="perceive",
            active_neuro_signal=neuro_signal,
        )
        await self._save_cognition(task_run_id, state)

        # 1. PERCEIVE
        all_instances = await self.db.list_instances(task_run_id)
        peer_id_to_name = self._build_peer_id_to_name(
            all_instances, current=instance, chosen_name=blueprint.chosen_name
        )
        inbox = self.comms.drain_inbox(instance.instance_id)
        inbox_summary = self._format_inbox_lines(inbox, peer_id_to_name, preview_chars=300)
        teammates, peer_name_to_id, teammates_text = self._index_peers(
            all_instances, instance, peer_nodes=peer_nodes
        )
        known_peer_sigs = {(t.instance_id, t.status) for t in teammates}
        peer_nodes_text = "\n".join(
            f"- id={pn.node_id} title='{pn.title}' ({pn.category}, status={pn.status})"
            for pn in (peer_nodes or [])
            if pn.node_id != node.node_id and pn.status in ("pending", "ready")
        )
        past_evals = await self.db.list_blueprint_evaluations(
            blueprint.blueprint_id, limit=4
        )
        consequence_lines = [
            f"- {ev.verdict} ({ev.composite_score:.2f})"
            f"{f' tags={ev.failure_tags}' if ev.failure_tags else ''}"
            f"{f': {ev.evidence[0][:90]}' if ev.evidence else ''}"
            for ev in past_evals
        ]
        consequence_text = (
            "\nRecent consequence history:\n" + "\n".join(consequence_lines)
            if consequence_lines
            else ""
        )
        recipes_text = "\n".join(
            f"- {r.title}: {' -> '.join(r.steps[:4])}" for r in (recipes or [])
        )
        anti_text = "\n".join(
            f"- Avoid: {a.avoidance_rule}" for a in (antipatterns or [])
        )
        files_listing = executor.list_dir(".")
        initial_bb = self.blackboard.snapshot()
        allowed_set = set(blueprint.allowed_tools) if blueprint.allowed_tools else None
        tools_env_summary = self._tools_summary(allowed_set)
        skills_context = self.skills.format_agent_context(
            goal=f"{node.title} {node.description}",
            domain=domain,
            category=node.category,
            project_root=self.project_root or workspace_dir,
            tags=blueprint.tags,
        )
        tokens_before = self.llm.total_tokens

        # 2. APPRAISE (Metacognitive fit & gap check with full perceived context)
        if revision_feedback is None:
            state.current_phase = "appraise"
            await self._save_cognition(task_run_id, state)

            appraisal_parts = [
                f"You are {blueprint.chosen_name} ({blueprint.category}, "
                f"standing={blueprint.lifecycle_state}, ema_score={blueprint.ema_score:.2f}).",
                f"Task: {node.title}\nDescription: {node.description}",
                (
                    "Expected files: "
                    f"{', '.join(node.expected_artifacts) or 'Determine appropriately'}"
                ),
                f"Workspace contents:\n{files_listing}",
            ]
            if tools_env_summary:
                appraisal_parts.append(f"Host & shared browser tools:\n{tools_env_summary}")
            if upstream_context:
                appraisal_parts.append(f"Upstream dependency handoffs:\n{upstream_context}")
            if initial_bb:
                appraisal_parts.append(
                    f"Shared blackboard facts:\n{json.dumps(initial_bb, indent=2)}"
                )
            if inbox_summary:
                appraisal_parts.append(f"Unread messages:\n{inbox_summary}")
            if peer_nodes_text:
                appraisal_parts.append(f"Other pending tasks:\n{peer_nodes_text}")
            if consequence_text:
                appraisal_parts.append(consequence_text.strip())
            if anti_text:
                appraisal_parts.append(f"Known pitfalls:\n{anti_text}")
            if recipes_text:
                appraisal_parts.append(f"Saved workflows:\n{recipes_text}")
            if skills_context:
                appraisal_parts.append(
                    f"[Active Domain Skills & Craft Standards]:\n{skills_context}"
                )

            appraisal_parts.append(
                "Good agents persist; poor submissions risk destruction. "
                "Assess your fit before editing files. Reply with JSON keys:\n"
                "- role_fit_score (0.0-1.0)\n"
                "- epistemic_confidence (0.0-1.0)\n"
                "- working_beliefs (list of short facts)\n"
                "- identified_gaps (list of missing context/skills if any)\n"
                "- recommend_reassignment (bool: true only if genuinely mismatched)\n"
                "- recommend_split (bool: true if task is oversized for one pass)\n"
                "- reassignment_reason (string, optional)\n"
                "- recommended_category (string, optional)\n"
            )
            appraisal_prompt = "\n\n".join(appraisal_parts)
            appraisal_resp = await self.llm.complete(
                [
                    LLMMessage(role="system", content=blueprint.system_prompt),
                    LLMMessage(role="user", content=appraisal_prompt),
                ],
                tier=self._effective_tier(blueprint.model_tier, neuro_signal),
                temperature=max(0.05, min(1.0, neuro_signal.exploration_gain * 0.5)),
            )
            appraisal = parse_json_payload(appraisal_resp.content) or {}
            state.role_fit_score = _clamp(float(appraisal.get("role_fit_score", 0.85)))
            state.epistemic_confidence = _clamp(float(appraisal.get("epistemic_confidence", 0.75)))
            raw_beliefs = [
                str(b).strip() for b in (appraisal.get("working_beliefs") or []) if str(b).strip()
            ]
            if not raw_beliefs:
                raw_beliefs = [
                    f"Appraisal: fit={state.role_fit_score:.2f}, starting '{node.title[:80]}'"
                ]
            state.working_beliefs = raw_beliefs[:12]
            state.identified_gaps = [str(g) for g in (appraisal.get("identified_gaps") or [])][:5]
            await self._save_cognition(task_run_id, state)

            wants_split = bool(appraisal.get("recommend_split"))
            wants_reassign = bool(appraisal.get("recommend_reassignment")) or (
                state.role_fit_score < 0.40 and node.reassignment_count < 2
            )
            if wants_split or wants_reassign:
                req_kind: str = "request_split" if wants_split else "request_reassignment"
                req = ReassignmentRequest(
                    task_run_id=task_run_id,
                    source_instance_id=instance.instance_id,
                    source_node_id=node.node_id,
                    request_type=req_kind,  # type: ignore[arg-type]
                    reason=str(
                        appraisal.get("reassignment_reason")
                        or f"{blueprint.chosen_name} flagged {req_kind} "
                        f"({state.role_fit_score:.2f})."
                    ),
                    recommended_category=appraisal.get("recommended_category"),
                    handoff_notes="; ".join(state.working_beliefs),
                )
                await self.db.upsert_reassignment(req)
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="reassignment_requested",
                        source_id=instance.instance_id,
                        summary=(
                            f"{blueprint.chosen_name} requested {req_kind}: {req.reason[:100]}"
                        ),
                        payload=req.model_dump(mode="json"),
                    )
                )
                return AgentExecutionResult(
                    completed=False,
                    summary=req.reason,
                    tokens_used=self.llm.total_tokens - tokens_before,
                    cognitive_state=state,
                    reassignment_request=req,
                )
        else:
            state.role_fit_score = max(state.role_fit_score, 0.85)
            state.epistemic_confidence = max(state.epistemic_confidence, 0.72)
            state.working_beliefs = [f"Revising output: {revision_feedback[:100]}"]

        # 3 & 4. PLAN + ACT LOOP
        probation_warning = (
            "- CRITICAL: Your blueprint is currently on PROBATION. "
            "Another low score will destroy you.\n"
            if blueprint.lifecycle_state == "probation"
            else ""
        )
        is_game_task = domain == "games" or is_game_software_goal(
            f"{node.title} {node.description}"
        )
        game_instructions = (
            "- External Game Software Engineering (`games` domain): Build real game source code, "
            "engine scripts/scenes/prefabs, shaders, configs, and automated build/unit tests on "
            "disk using `write_file`, `edit_file`, `run_command`, `pc_inspect`, and engine MCP "
            "tools (`mcp_*`) when connected (Unity C#, Godot GDScript/C#, Unreal C++, Pygame, "
            "Bevy/Rust, C++/Raylib/SDL2, Phaser/Three.js/Canvas, LÖVE2D).\n"
            if is_game_task
            else ""
        )
        system_instructions = (
            f"{blueprint.system_prompt}\n\n"
            f"Identity: {blueprint.chosen_name} — {blueprint.identity_statement}\n"
            f"Access Tier: {instance.access_tier} | Category: {instance.category}"
            + (f" | Role: {instance.role_label}" if instance.role_label else "")
            + "\n"
            f"Evolutionary Standing: state={blueprint.lifecycle_state}, "
            f"ema_score={blueprint.ema_score:.2f}, rating={blueprint.bayesian_rating:.2f}, "
            f"runs={blueprint.runs_count} (accepted={blueprint.accept_count}, "
            f"rejected={blueprint.reject_count})\n"
            "Orriven Survival & Reward Law:\n"
            "- Orriven evaluates every submission strictly. Good agents whose work consistently "
            "satisfies Orriven persist and advance (candidate -> proven -> elite); consistently "
            "poor agents are retired and permanently destroyed.\n"
            "- Appease Orriven through quality and restraint: do NOT present everything "
            "indiscriminately. Withhold half-finished drafts, scratch clutter, or low-confidence "
            "guesses—only present artifacts you verified and expect Orriven to reward.\n"
            "- You have agency to organize and build structured environments (create folders with "
            "create_dir, keep private drafts in scratch_workspace and promote finished files, "
            "grant/use peer folder access via share_folder / access_shared_folder, dynamically "
            "form/categorize groups & tiers via organize_collective, split subtasks via "
            "divide_role, share contracts via write_blackboard, and message teammates via "
            "send_message) as required by instructions or your own engineering judgment.\n"
            f"{game_instructions}"
            "Rules:\n"
            + "\n".join(f"- {r}" for r in blueprint.operating_rules)
            + f"\n{probation_warning}"
            f"{consequence_text}\n"
            "- Only keep files needed for verified completion inside your final submission; use "
            "delete_file to remove scratch clutter before calling submit_work.\n"
            "- Verify your work with commands/tests when applicable before calling submit_work.\n"
            "- Online research vs interactive browser: use `web_search` and `web_fetch` FIRST "
            "for fast browserless internet search, docs, APIs, and articles (multiple queries/URLs "
            "run in parallel without launching GUI windows). Only open `browser_tabs` + "
            "`browser_interact` when a task needs real JS interaction, login/cookies, file upload, "
            "or visual UI inspection; use `open_window` for isolated multi-agent browser windows "
            "with user-input locking (`lock`/`unlock`) and `tile_windows` to arrange cleanly.\n"
            + (
                "- Team Collaboration & Dialogue Protocol: Peer specialists are running alongside "
                "you right now. Think out loud and work together:\n"
                "  1) Early in your work, publish your outline/decisions/contracts via "
                "`write_blackboard` AND send a short coordination note via `send_message` "
                "(direct to a relevant teammate by `display_name`, `'orriven'`, or `'all'` for "
                "a general team broadcast).\n"
                "  2) Check incoming `[Live Messages Received]` / `[Live Blackboard Updates]` / "
                "`read_blackboard`, respond to teammates' questions or findings directly, and "
                "align your work before calling `submit_work`.\n"
                if teammates_text
                else ""
            )
            + (
                "- Strict verification mode is active: run checks before finishing.\n"
                if neuro_signal.precision_rigor >= 0.75
                else ""
            )
        )
        criteria_text = ", ".join(node.acceptance_criteria) or "Clean, working output"
        task_prompt_parts = [
            f"Task: {node.title}",
            f"Description: {node.description}",
            f"Acceptance criteria: {criteria_text}",
            f"Expected artifacts: {', '.join(node.expected_artifacts) or 'As needed'}",
            f"Workspace files:\n{files_listing}",
            f"Shared facts:\n{json.dumps(self.blackboard.snapshot(), indent=2)}",
        ]
        if tools_env_summary:
            task_prompt_parts.append(f"Host PC & shared browser access:\n{tools_env_summary}")
        if teammates_text:
            task_prompt_parts.append(
                "Active peer specialists in this run (coordinate directly with a peer using "
                "send_message with their display_name/instance_id, report to 'orriven', or use "
                "'all' to broadcast generally to the team; publish shared contracts via "
                "write_blackboard):\n"
                f"{teammates_text}"
            )
        if peer_nodes_text:
            task_prompt_parts.append(
                "Other pending/ready tasks in this run (for transfer/swap):\n"
                f"{peer_nodes_text}"
            )
        if upstream_context:
            task_prompt_parts.append(f"Upstream completed dependencies:\n{upstream_context}")
        if inbox_summary:
            task_prompt_parts.append(f"Unread messages:\n{inbox_summary}")
        if recipes_text:
            task_prompt_parts.append(f"Saved workflows:\n{recipes_text}")
        if anti_text:
            task_prompt_parts.append(f"Known pitfalls:\n{anti_text}")
        if skills_context:
            task_prompt_parts.append(
                f"[Active Domain Skills & Anti-Slop Standards]:\n{skills_context}"
            )
        if revision_feedback:
            task_prompt_parts.append(f"Reviewer requested changes:\n{revision_feedback}")

        raw_atts: Any = self.blackboard.get("attachments")
        if isinstance(raw_atts, str):
            try:
                raw_atts = json.loads(raw_atts)
            except json.JSONDecodeError:
                raw_atts = []
        run_attachments = (
            [ChatAttachment.model_validate(item) for item in raw_atts if isinstance(item, dict)]
            if isinstance(raw_atts, list)
            else []
        )
        initial_user_content = build_multimodal_user_content(
            "\n\n".join(task_prompt_parts),
            project_root=self.project_root or workspace_dir,
            attachments=run_attachments,
        )

        messages: list[LLMMessage] = [
            LLMMessage(role="system", content=system_instructions),
            LLMMessage(role="user", content=initial_user_content),
        ]

        submitted_summary: str | None = None
        verification_claims: list[str] = []
        pending_reassignment: ReassignmentRequest | None = None
        last_error_sig: str | None = None
        last_readonly_sig: str | None = None
        repeat_errors = 0
        repeat_readonly = 0
        unresolved_cmd_error: str | None = None
        last_cmd_verified_turn: int | None = None
        stale_verification = False
        reflected_reject_once = False
        current_signal = neuro_signal
        seen_blackboard = initial_bb
        shared_with_team = False
        synced_peer_updates_once = False
        nudged_team_once = False

        turn_budget = max(4, max_turns - int(current_signal.inhibitory_damping * 5))
        for turn in range(turn_budget):
            await asyncio.sleep(0)
            live_updates: list[str] = []
            if signal_provider is not None:
                latest_sig = signal_provider()
                if (
                    latest_sig.exploration_gain != current_signal.exploration_gain
                    or latest_sig.precision_rigor != current_signal.precision_rigor
                    or latest_sig.attention_priority != current_signal.attention_priority
                    or latest_sig.inhibitory_damping != current_signal.inhibitory_damping
                    or latest_sig.directive_note != current_signal.directive_note
                ):
                    current_signal = latest_sig
                    state.active_neuro_signal = latest_sig
                    live_updates.append(
                        "[Overseer Signal Update]: "
                        f"rigor={latest_sig.precision_rigor:.2f}, "
                        f"exploration={latest_sig.exploration_gain:.2f}, "
                        f"damping={latest_sig.inhibitory_damping:.2f}"
                        + (f" — {latest_sig.directive_note}" if latest_sig.directive_note else "")
                    )
                    if latest_sig.inhibitory_damping >= 0.95 and turn > 0:
                        state.current_phase = "paused"
                        await self._save_cognition(task_run_id, state)
                        break

            if turn > 0:
                latest_instances = await self.db.list_instances(task_run_id)
                peer_id_to_name.update(
                    self._build_peer_id_to_name(
                        latest_instances, current=instance, chosen_name=blueprint.chosen_name
                    )
                )
                new_inbox = self.comms.drain_inbox(instance.instance_id)
                if new_inbox:
                    msg_lines = self._format_inbox_lines(
                        new_inbox, peer_id_to_name, preview_chars=220, compact=True
                    )
                    live_updates.append(f"[Live Messages Received]:\n{msg_lines}")
                    self._prune_resolved_gaps(state, msg_lines)
                latest_bb = self.blackboard.snapshot()
                bb_diffs = {
                    k: v for k, v in latest_bb.items() if seen_blackboard.get(k) != v
                }
                if bb_diffs:
                    seen_blackboard = latest_bb
                    bb_json = json.dumps(bb_diffs, indent=2)
                    live_updates.append(f"[Live Blackboard Updates]:\n{bb_json}")
                    self._prune_resolved_gaps(state, bb_json)

                cur_peers, cur_name_map, _ = self._index_peers(
                    latest_instances, instance, peer_nodes=peer_nodes
                )
                peer_name_to_id.update(cur_name_map)
                cur_sigs = {(t.instance_id, t.status) for t in cur_peers}
                if cur_sigs != known_peer_sigs:
                    known_peer_sigs = cur_sigs
                    task_by_inst = {
                        n.assigned_instance_id: n.title
                        for n in (peer_nodes or [])
                        if n.assigned_instance_id
                    }
                    peer_update = "\n".join(
                        f"- {t.display_name} (id={t.instance_id}, {t.category}, status={t.status}"
                        + (
                            f", task='{task_by_inst[t.instance_id]}'"
                            if t.instance_id in task_by_inst
                            else ""
                        )
                        + ")"
                        for t in cur_peers
                    )
                    live_updates.append(f"[Live Peer Update]:\n{peer_update}")

                if (
                    teammates
                    and not shared_with_team
                    and not nudged_team_once
                    and turn == 1
                ):
                    nudged_team_once = True
                    live_updates.append(
                        "[Team Alignment Reminder]: You haven't shared updates with your running "
                        "teammates yet. Use `write_blackboard` and/or `send_message` (to a peer "
                        "or `'all'`) so your team stays coordinated."
                    )

            if live_updates:
                messages.append(LLMMessage(role="user", content="\n\n".join(live_updates)))

            state.current_phase = "plan" if turn == 0 else "act"
            state.cognitive_load = min(1.0, (turn + 1) / turn_budget)
            await self._save_cognition(task_run_id, state)

            temp = max(0.05, min(0.95, 0.1 + current_signal.exploration_gain * 0.6))
            all_tools = (
                [*AGENT_TOOLS_SCHEMA, *self.mcp_bridge.openai_tool_schemas()]
                if self.mcp_bridge is not None
                else AGENT_TOOLS_SCHEMA
            )
            tools = [
                t
                for t in all_tools
                if self._is_tool_allowed(
                    str(t.get("function", {}).get("name", "")),
                    allowed_set,
                )
            ]
            resp = await self.llm.complete(
                messages,
                tier=self._effective_tier(blueprint.model_tier, current_signal),
                temperature=temp,
                tools=tools,
            )

            tool_calls = resp.raw_tool_calls
            if not tool_calls:
                fallback = parse_json_payload(resp.content)
                if fallback and "action" in fallback:
                    tool_calls = [
                        {
                            "id": f"json_{turn}",
                            "name": str(fallback["action"]),
                            "arguments": fallback.get("args") or {},
                        }
                    ]

            if not tool_calls:
                # Model responded directly without invoking a tool
                messages.append(LLMMessage(role="assistant", content=resp.content))
                if executor.files_touched or turn >= turn_budget - 2:
                    submitted_summary = resp.content.strip()[:500] or f"Completed {node.title}"
                    break
                messages.append(
                    LLMMessage(
                        role="user",
                        content=(
                            "Use the provided tools to inspect/edit files, then call submit_work."
                        ),
                    )
                )
                state.drift_count += 1
                continue

            assistant_tc = [
                {
                    "id": tc["id"],
                    "type": "function",
                    "function": {
                        "name": tc["name"],
                        "arguments": json.dumps(tc.get("arguments") or {}),
                    },
                }
                for tc in tool_calls
            ]
            messages.append(
                LLMMessage(
                    role="assistant",
                    content=resp.content or "",
                    tool_calls=assistant_tc,
                )
            )
            thought_text = " ".join((resp.content or "").strip().split())
            turn_cog_dirty = False
            if thought_text:
                short_thought = thought_text[:150] + ("..." if len(thought_text) > 150 else "")
                if self._record_thought(state, f"Thought: {short_thought}"):
                    turn_cog_dirty = True
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="log_line",
                        source_id=instance.instance_id,
                        summary=f"{blueprint.chosen_name} thought: {thought_text[:190]}",
                    )
                )

            for wave in self._partition_tool_waves(tool_calls):
                if len(wave) == 1:
                    tc0 = wave[0]
                    fn0 = str(tc0.get("name", ""))
                    args0 = tc0.get("arguments") or {}
                    if not isinstance(args0, dict):
                        args0 = {}
                    tier_ok, tier_reason = acl.is_tool_permitted_for_tier(instance, fn0)
                    if not self._is_tool_allowed(fn0, allowed_set):
                        err_hint = self._tool_denied_message(fn0)
                        wave_results = [(tc0, fn0, args0, err_hint)]
                    elif not tier_ok:
                        wave_results = [
                            (
                                tc0,
                                fn0,
                                args0,
                                f"Tool error ({fn0}): {tier_reason}",
                            )
                        ]
                    elif fn0 == "submit_work":
                        blockers = self._check_submission_readiness(
                            node=node,
                            workspace_dir=workspace_dir,
                            unresolved_error=unresolved_cmd_error,
                            stale_verification=stale_verification,
                            files_touched=executor.files_touched,
                        )
                        if blockers and not reflected_reject_once and turn < turn_budget - 1:
                            reflected_reject_once = True
                            state.current_phase = "reflect"
                            state.epistemic_confidence = _clamp(
                                state.epistemic_confidence - 0.12, 0.15, 0.98
                            )
                            state.identified_gaps = blockers[:5]
                            await self._save_cognition(task_run_id, state)
                            tool_res0 = (
                                "Self-observation audit blocked submission before reaching "
                                "Orriven: "
                                + "; ".join(blockers)
                                + ". Resolve issues or delete draft clutter first."
                            )
                        else:
                            pending_inbox = self.comms.peek_inbox(instance.instance_id)
                            bb_now = self.blackboard.snapshot()
                            bb_new = {
                                k: v for k, v in bb_now.items() if seen_blackboard.get(k) != v
                            }
                            if (
                                (pending_inbox or bb_new)
                                and not synced_peer_updates_once
                                and turn < turn_budget - 1
                            ):
                                synced_peer_updates_once = True
                                tool_res0 = (
                                    f"Submission paused: {len(pending_inbox)} unread message(s) "
                                    f"and {len(bb_new)} shared Blackboard update(s) arrived. "
                                    "Review the live updates injected on your next turn, align or "
                                    "reply if needed, then call submit_work."
                                )
                            else:
                                submitted_summary = str(
                                    args0.get("summary") or f"Completed {node.title}"
                                )
                                verification_claims = [
                                    str(c) for c in (args0.get("verification_claims") or [])
                                ]
                                tool_res0 = "Submission recorded."
                        wave_results = [(tc0, fn0, args0, tool_res0)]
                    elif fn0 == "request_reassignment":
                        req_type = str(args0.get("request_type") or "request_reassignment")
                        valid_type = (
                            req_type
                            if req_type
                            in (
                                "request_reassignment",
                                "volunteer_transfer",
                                "propose_swap",
                                "request_split",
                            )
                            else "request_reassignment"
                        )
                        target_nid = args0.get("target_node_id")
                        pending_reassignment = ReassignmentRequest(
                            task_run_id=task_run_id,
                            source_instance_id=instance.instance_id,
                            source_node_id=node.node_id,
                            request_type=valid_type,  # type: ignore[arg-type]
                            reason=str(args0.get("reason") or "Requested reassignment"),
                            recommended_category=args0.get("recommended_category"),
                            target_node_id=str(target_nid) if target_nid else None,
                            handoff_notes=str(args0.get("handoff_notes") or ""),
                        )
                        await self.db.upsert_reassignment(pending_reassignment)
                        wave_results = [
                            (tc0, fn0, args0, "Reassignment request sent to Orriven.")
                        ]
                    else:
                        tool_res0 = await self._dispatch_tool(
                            task_run_id=task_run_id,
                            agent_id=instance.instance_id,
                            agent_name=blueprint.chosen_name,
                            executor=executor,
                            fn_name=fn0,
                            args=args0,
                            peer_name_to_id=peer_name_to_id,
                            peer_id_to_name=peer_id_to_name,
                            instance=instance,
                            node=node,
                            acl_manager=acl,
                        )
                        wave_results = [(tc0, fn0, args0, tool_res0)]
                else:
                    wave_results = list(
                        await asyncio.gather(
                            *(
                                self._run_wave_call(
                                    tc_item=item,
                                    allowed_set=allowed_set,
                                    task_run_id=task_run_id,
                                    agent_id=instance.instance_id,
                                    agent_name=blueprint.chosen_name,
                                    executor=executor,
                                    peer_name_to_id=peer_name_to_id,
                                    peer_id_to_name=peer_id_to_name,
                                    instance=instance,
                                    node=node,
                                    acl_manager=acl,
                                )
                                for item in wave
                            )
                        )
                    )

                for tc, fn_name, args, tool_result in wave_results:
                    messages.append(
                        LLMMessage(
                            role="tool",
                            tool_call_id=str(tc.get("id", "call_0")),
                            name=fn_name,
                            content=tool_result,
                        )
                    )

                    is_failing_cmd = tool_result.startswith("exit=") and not tool_result.startswith(
                        "exit=0"
                    )
                    is_tool_err = tool_result.startswith("Tool error (")
                    if is_failing_cmd or is_tool_err:
                        sig = f"{fn_name}:{tool_result[:80]}"
                        repeat_errors = repeat_errors + 1 if sig == last_error_sig else 1
                        last_error_sig = sig
                        state.drift_count += 1
                        if is_failing_cmd:
                            unresolved_cmd_error = tool_result.splitlines()[0][:120]
                        state.epistemic_confidence = _clamp(
                            state.epistemic_confidence - 0.08, 0.15, 0.98
                        )
                    elif fn_name in ("read_file", "list_dir", "search_files"):
                        ro_sig = f"{fn_name}:{json.dumps(args, sort_keys=True)}"
                        if ro_sig == last_readonly_sig:
                            repeat_readonly += 1
                            if repeat_readonly >= 3:
                                state.drift_count += 1
                                repeat_errors += 1
                        else:
                            last_readonly_sig = ro_sig
                            repeat_readonly = 1
                    elif fn_name == "run_command" and tool_result.startswith("exit=0"):
                        repeat_errors = 0
                        repeat_readonly = 0
                        state.drift_count = 0
                        unresolved_cmd_error = None
                        last_cmd_verified_turn = turn
                        stale_verification = False
                        state.epistemic_confidence = _clamp(
                            state.epistemic_confidence + 0.04, 0.15, 0.98
                        )
                        note = f"Verified command passed (turn {turn + 1})"
                        if self._record_thought(state, note):
                            turn_cog_dirty = True
                    elif fn_name.startswith("mcp_") or fn_name in (
                        "web_search",
                        "web_fetch",
                        "browser_tabs",
                        "browser_interact",
                        "pc_inspect",
                        "pc_desktop",
                    ):
                        repeat_errors = 0
                        repeat_readonly = 0
                        state.drift_count = 0
                        if fn_name == "web_search":
                            q_label = str(
                                args.get("query")
                                or ", ".join(str(x) for x in (args.get("queries") or [])[:2])
                            )[:70]
                            if q_label and self._record_thought(state, f"Web search: {q_label}"):
                                turn_cog_dirty = True
                        elif fn_name == "web_fetch":
                            u_label = str(
                                args.get("url")
                                or ", ".join(str(x) for x in (args.get("urls") or [])[:2])
                            )[:70]
                            if u_label and self._record_thought(state, f"Fetched URL: {u_label}"):
                                turn_cog_dirty = True
                    elif fn_name in ("write_file", "edit_file", "create_dir", "delete_file"):
                        repeat_errors = 0
                        repeat_readonly = 0
                        state.drift_count = 0
                        unresolved_cmd_error = None
                        if last_cmd_verified_turn is not None and fn_name != "create_dir":
                            stale_verification = True
                        state.epistemic_confidence = _clamp(
                            state.epistemic_confidence + 0.02, 0.15, 0.98
                        )
                        touched = str(args.get("path", ""))
                        if touched:
                            self._prune_resolved_gaps(state, touched)
                            if self._record_thought(state, f"Updated {touched}"):
                                turn_cog_dirty = True

                    if state.drift_count >= 3 and repeat_errors == 0:
                        repeat_errors = 3

                    if fn_name in (
                        "send_message",
                        "write_blackboard",
                        "share_folder",
                        "divide_role",
                        "organize_collective",
                    ):
                        shared_with_team = True
                        repeat_errors = 0
                        repeat_readonly = 0
                        state.drift_count = 0
                        if fn_name == "write_blackboard":
                            bb_entry = (
                                f"Finding ({args.get('key', '')}): "
                                f"{str(args.get('value', ''))[:110]}"
                            )
                            if self._record_thought(state, bb_entry):
                                turn_cog_dirty = True
                        elif fn_name == "send_message":
                            msg_entry = (
                                f"Comms -> {args.get('recipient_id', 'team')}: "
                                f"{str(args.get('summary', ''))[:100]}"
                            )
                            if self._record_thought(state, msg_entry):
                                turn_cog_dirty = True

                    if (
                        fn_name == "submit_work"
                        and submitted_summary is not None
                        and self._record_thought(state, f"Conclusion: {submitted_summary[:130]}")
                    ):
                        turn_cog_dirty = True

                    if fn_name in (
                        "write_file",
                        "edit_file",
                        "delete_file",
                        "create_dir",
                        "run_command",
                        "send_message",
                        "write_blackboard",
                    ):
                        messages[-1].content = append_text_to_content(
                            messages[-1].content,
                            (
                                f"\n[Self-State: turn {turn + 1}/{turn_budget} | "
                                f"confidence={int(state.epistemic_confidence * 100)}% | "
                                f"drift={state.drift_count} | "
                                f"files={len(executor.files_touched)}]"
                            ),
                        )

                if turn_cog_dirty:
                    await self._save_cognition(task_run_id, state)
                    turn_cog_dirty = False

                if submitted_summary is not None or pending_reassignment is not None:
                    break

            if submitted_summary is not None or pending_reassignment is not None:
                break
            if repeat_errors >= 3:
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="log_line",
                        source_id=instance.instance_id,
                        summary=f"{blueprint.chosen_name} hit repeated tool errors; pausing loop.",
                    )
                )
                break

        # 5. REFLECT
        if state.current_phase != "paused":
            state.current_phase = "reflect"
        reflect_note = (
            f"Submitted {len(executor.files_touched)} file(s), "
            f"{len(verification_claims)} claim(s), conf={int(state.epistemic_confidence * 100)}%"
        )
        self._record_thought(state, reflect_note)
        state.updated_at = utc_now()
        await self._save_cognition(task_run_id, state)

        if pending_reassignment is not None:
            return AgentExecutionResult(
                completed=False,
                summary=pending_reassignment.reason,
                tokens_used=self.llm.total_tokens - tokens_before,
                cognitive_state=state,
                reassignment_request=pending_reassignment,
                files_touched=executor.files_touched,
            )

        return AgentExecutionResult(
            completed=submitted_summary is not None or bool(executor.files_touched),
            summary=submitted_summary or f"Finished work on {node.title}",
            verification_claims=verification_claims,
            tokens_used=self.llm.total_tokens - tokens_before,
            cognitive_state=state,
            files_touched=executor.files_touched,
        )

    async def _dispatch_tool(
        self,
        *,
        task_run_id: str,
        agent_id: str,
        agent_name: str,
        executor: ToolExecutor,
        fn_name: str,
        args: dict[str, Any],
        peer_name_to_id: dict[str, str] | None = None,
        peer_id_to_name: dict[str, str] | None = None,
        instance: AgentInstance | None = None,
        node: TaskNode | None = None,
        acl_manager: WorkspaceACLManager | None = None,
    ) -> str:
        """Execute a single workspace or collaboration tool safely."""
        try:
            if fn_name == "list_dir":
                return executor.list_dir(str(args.get("path", ".")))
            if fn_name == "read_file":
                return executor.read_file(
                    str(args["path"]),
                    int(args.get("start_line", 1)),
                    int(args.get("end_line", 200)),
                )
            if fn_name == "create_dir":
                rel_path = str(args["path"])
                res = executor.create_dir(rel_path)
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="workspace_updated",
                        source_id=agent_id,
                        summary=f"{agent_name} created folder {rel_path}.",
                        payload={
                            "kind": "dir",
                            "path": rel_path,
                            "agent_id": agent_id,
                            "agent_name": agent_name,
                        },
                    )
                )
                return res
            if fn_name == "write_file":
                rel_path = str(args["path"])
                res = executor.write_file(rel_path, str(args.get("content", "")))
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="workspace_updated",
                        source_id=agent_id,
                        summary=f"{agent_name} wrote {rel_path}.",
                        payload={
                            "kind": "file",
                            "path": rel_path,
                            "agent_id": agent_id,
                            "agent_name": agent_name,
                        },
                    )
                )
                return res
            if fn_name == "delete_file":
                rel_path = str(args["path"])
                res = executor.delete_file(rel_path)
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="workspace_updated",
                        source_id=agent_id,
                        summary=f"{agent_name} removed {rel_path}.",
                        payload={
                            "kind": "file",
                            "action": "delete",
                            "path": rel_path,
                            "agent_id": agent_id,
                            "agent_name": agent_name,
                        },
                    )
                )
                return res
            if fn_name == "edit_file":
                rel_path = str(args["path"])
                res = executor.edit_file(
                    rel_path, str(args["target"]), str(args["replacement"])
                )
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="workspace_updated",
                        source_id=agent_id,
                        summary=f"{agent_name} edited {rel_path}.",
                        payload={
                            "kind": "file",
                            "path": rel_path,
                            "agent_id": agent_id,
                            "agent_name": agent_name,
                        },
                    )
                )
                return res
            if fn_name == "search_files":
                pat = str(args["pattern"])
                rel_dir = str(args.get("path", "."))
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="log_line",
                        source_id=agent_id,
                        summary=f"{agent_name} searching '{pat[:48]}' in {rel_dir}.",
                    )
                )
                return executor.search_files(pat, rel_dir)
            if fn_name == "load_skill":
                raw_sid = str(args.get("skill_id") or "").strip().lower()
                scan_root = self.project_root or executor.jail.root
                if raw_sid in ("*", "all", "list", ""):
                    specs = self.skills.list_skills(
                        project_root=scan_root, include_disabled=False
                    )
                    return "\n".join(
                        f"- {s.skill_id} ({', '.join(s.domains)}): {s.description}"
                        for s in specs
                    ) or "No enabled skills available."
                spec = self.skills.get_skill(raw_sid, project_root=scan_root)
                if spec is None or not spec.enabled:
                    return f"Skill '{raw_sid}' not found or disabled."
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="log_line",
                        source_id=agent_id,
                        summary=f"{agent_name} loaded skill '{spec.skill_id}'.",
                    )
                )
                return "\n".join(
                    [
                        f"# Skill: {spec.name} (`{spec.skill_id}`, source={spec.source})",
                        spec.description,
                        "Craft Principles:\n"
                        + "\n".join(f"- {c}" for c in spec.craft_principles),
                        "Anti-Slop Rules:\n"
                        + "\n".join(f"- {a}" for a in spec.anti_slop_rules),
                        "Verification Checklist:\n"
                        + "\n".join(f"- {v}" for v in spec.verification_checklist),
                        spec.body,
                    ]
                ).strip()
            if fn_name == "run_command":
                cmd = str(args["command"])
                cmd_res = await executor.run_command_detailed(cmd)
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="command_executed",
                        source_id=agent_id,
                        summary=(
                            f"{agent_name} ran '{cmd[:50]}' "
                            f"(exit={cmd_res.exit_code}, {cmd_res.duration_ms:.0f}ms)."
                        ),
                        payload={
                            "command": cmd_res.command,
                            "cwd": cmd_res.cwd,
                            "shell": cmd_res.shell,
                            "sandbox_mode": cmd_res.sandbox_mode,
                            "exit_code": cmd_res.exit_code,
                            "duration_ms": cmd_res.duration_ms,
                            "timed_out": cmd_res.timed_out,
                            "stdout": cmd_res.stdout[:4000],
                            "stderr": cmd_res.stderr[:2000],
                            "agent_id": agent_id,
                            "agent_name": agent_name,
                        },
                    )
                )
                return cmd_res.to_tool_text(self.sandbox.max_output_bytes)
            if fn_name in COLLECTIVE_CORE_TOOLS:
                acl = acl_manager or self.acl_manager or WorkspaceACLManager(
                    task_run_id=task_run_id,
                    db=self.db,
                    event_bus=self.event_bus,
                    comms=self.comms,
                )
                if fn_name == "scratch_workspace":
                    return await acl.handle_scratch(
                        agent_id=agent_id,
                        agent_name=agent_name,
                        workspace_dir=executor.jail.root,
                        executor=executor,
                        action=str(args.get("action", "list")),
                        path=str(args.get("path", ".")),
                        content=str(args.get("content", "")),
                        promote_to=(
                            str(args["promote_to"]) if args.get("promote_to") is not None else None
                        ),
                    )
                if fn_name == "share_folder":
                    perm_raw = str(args.get("permission", "read"))
                    perm = "write" if perm_raw == "write" else "read"
                    return await acl.handle_share_folder(
                        owner_id=agent_id,
                        owner_name=agent_name,
                        workspace_dir=executor.jail.root,
                        action=str(args.get("action", "list")),
                        path=str(args.get("path", ".")),
                        target_agent=(
                            str(args["target_agent"])
                            if args.get("target_agent") is not None
                            else None
                        ),
                        permission=perm,  # type: ignore[arg-type]
                    )
                if fn_name == "access_shared_folder":
                    if instance is None:
                        return "Missing AgentInstance context for shared folder access."
                    return await acl.handle_access_shared_folder(
                        caller=instance,
                        owner_agent=str(args.get("owner_agent", "")),
                        folder_path=str(args.get("folder_path", ".")),
                        action=str(args.get("action", "list_dir")),
                        file_path=str(args.get("file_path", ".")),
                        content=str(args.get("content", "")),
                        target=str(args.get("target", "")),
                        replacement=str(args.get("replacement", "")),
                    )
                if fn_name == "organize_collective":
                    return await acl.handle_organize_collective(
                        actor_id=agent_id,
                        actor_name=agent_name,
                        actor_tier=instance.access_tier if instance is not None else "contributor",
                        action=str(args.get("action", "list_team")),
                        group_name=args.get("group_name"),
                        group_id=args.get("group_id"),
                        category=args.get("category"),
                        topology=args.get("topology"),
                        target_agent=args.get("target_agent"),
                        access_tier=args.get("access_tier"),
                        role_label=args.get("role_label"),
                    )
                if fn_name == "divide_role":
                    if instance is None or node is None:
                        return "Missing TaskNode/AgentInstance context for divide_role."
                    subtasks = args.get("subtasks") or []
                    if not isinstance(subtasks, list):
                        return "subtasks must be a list of subtask specifications."
                    msg, _created = await acl.handle_divide_role(
                        actor=instance,
                        parent_node_id=node.node_id,
                        subtasks=[s for s in subtasks if isinstance(s, dict)],
                    )
                    return msg
            if fn_name == "read_blackboard":
                return json.dumps(self.blackboard.snapshot(), indent=2)
            if fn_name == "write_blackboard":
                key = str(args["key"])
                val = str(args["value"])
                self.blackboard.set(key, val)
                await self.event_bus.publish(
                    OrrivenEvent(
                        task_run_id=task_run_id,
                        event_type="blackboard_updated",
                        source_id=agent_id,
                        summary=f"{agent_name} shared info '{key}'.",
                        payload={
                            "key": key,
                            "preview": val[:120],
                            "agent_id": agent_id,
                            "agent_name": agent_name,
                        },
                    )
                )
                return f"Updated blackboard key '{key}'."
            if fn_name == "send_message":
                kind_raw = str(args.get("kind") or "request_info")
                valid_kind: MessageKind = (
                    kind_raw
                    if kind_raw
                    in (
                        "handoff",
                        "request_info",
                        "provide_info",
                        "review_feedback",
                        "escalation",
                        "broadcast_decision",
                    )
                    else "request_info"  # type: ignore[assignment]
                )
                raw_recipient = str(args.get("recipient_id", "orriven")).strip() or "orriven"
                lower_recipient = raw_recipient.lower()
                if lower_recipient in BROADCAST_RECIPIENT_ALIASES:
                    resolved_recipient = "all"
                    recipient_display: str | None = "All agents"
                elif lower_recipient == "orriven":
                    resolved_recipient = "orriven"
                    recipient_display = "Orriven"
                else:
                    resolved_recipient = (
                        (peer_name_to_id or {}).get(lower_recipient)
                        or (peer_name_to_id or {}).get(raw_recipient)
                        or raw_recipient
                    )
                    recipient_display = (peer_id_to_name or {}).get(resolved_recipient) or (
                        raw_recipient if resolved_recipient != raw_recipient else None
                    )
                broadcast_targets = (
                    [
                        pid
                        for pid in (peer_id_to_name or {})
                        if pid not in ("orriven", "all", "user", agent_id)
                    ]
                    if resolved_recipient == "all"
                    else None
                )
                msg = await self.comms.send(
                    task_run_id=task_run_id,
                    sender_id=agent_id,
                    recipient_id=resolved_recipient,
                    sender_name=agent_name,
                    recipient_name=recipient_display,
                    broadcast_targets=broadcast_targets,
                    kind=valid_kind,
                    summary=str(args.get("summary", "Message")),
                    body=str(args.get("body", "")),
                    referenced_files=[str(f) for f in (args.get("referenced_files") or [])],
                )
                target_label = msg.recipient_name or msg.recipient_id
                return f"Sent message {msg.message_id} to {target_label} ({msg.recipient_id})."
            if fn_name == "pc_inspect":
                pc_act = str(args.get("action", "system_info"))
                res = await self.pc_tools.inspect(
                    pc_act,
                    path=str(args.get("path", "")),
                    query=str(args.get("query", "")),
                    start_line=int(args.get("start_line", 1)),
                    end_line=int(args.get("end_line", 200)),
                    content=str(args.get("content", "")),
                    target=str(args.get("target", "")),
                    replacement=str(args.get("replacement", "")),
                    command=str(args.get("command", "")),
                )
                mutating_acts = {
                    "write_file",
                    "edit_file",
                    "delete_file",
                    "run_command",
                    "kill_process",
                }
                if pc_act in mutating_acts:
                    await self.event_bus.publish(
                        OrrivenEvent(
                            task_run_id=task_run_id,
                            event_type="log_line",
                            source_id=agent_id,
                            summary=f"{agent_name} ran pc_inspect({pc_act}).",
                        )
                    )
                return res
            if fn_name == "pc_desktop":
                raw_hwnd = args.get("hwnd")
                raw_x = args.get("x")
                raw_y = args.get("y")
                raw_tx = args.get("to_x")
                raw_ty = args.get("to_y")
                raw_region = args.get("region")
                return await self.desktop_tools.execute(
                    str(args.get("action", "windows")),
                    window=str(args.get("window", "")),
                    hwnd=int(raw_hwnd) if raw_hwnd is not None else None,
                    query=str(args.get("query", "")),
                    x=int(raw_x) if raw_x is not None else None,
                    y=int(raw_y) if raw_y is not None else None,
                    to_x=int(raw_tx) if raw_tx is not None else None,
                    to_y=int(raw_ty) if raw_ty is not None else None,
                    text=str(args.get("text", "")),
                    key=str(args.get("key", "")),
                    delta_y=int(args.get("delta_y", -3)),
                    region=(
                        [int(v) for v in raw_region] if isinstance(raw_region, list) else None
                    ),
                )
            if fn_name == "web_search":
                raw_queries = args.get("queries")
                q_list = [str(q) for q in raw_queries] if isinstance(raw_queries, list) else None
                return await self.web_research.search(
                    str(args.get("query", "")),
                    queries=q_list,
                    max_results=int(args.get("max_results", 8)),
                    domain=str(args.get("domain", "")),
                    recency=str(args.get("recency", "")),
                )
            if fn_name == "web_fetch":
                raw_urls = args.get("urls")
                u_list = [str(u) for u in raw_urls] if isinstance(raw_urls, list) else None
                return await self.web_research.fetch(
                    str(args.get("url", "")),
                    urls=u_list,
                    extract_mode=str(args.get("extract_mode", "markdown")),
                    max_chars=int(args.get("max_chars", 12000)),
                    start_offset=int(args.get("start_offset", 0)),
                )
            if fn_name == "browser_tabs":
                raw_lock = args.get("lock_user")
                return await self.browser_hub.tabs(
                    str(args.get("action", "list")),
                    agent_id=agent_id,
                    agent_name=agent_name,
                    url=str(args.get("url", "")),
                    tab_id=str(args.get("tab_id", "")),
                    window_id=str(args.get("window_id", "")),
                    note=str(args.get("note", "")),
                    background=bool(args.get("background", False)),
                    new_window=bool(args.get("new_window", False)),
                    isolated=bool(args.get("isolated", False)),
                    lock_user=bool(raw_lock) if raw_lock is not None else None,
                    lock_mode=str(args["lock_mode"]) if args.get("lock_mode") else None,
                    left=int(args["left"]) if args.get("left") is not None else None,
                    top=int(args["top"]) if args.get("top") is not None else None,
                    width=int(args["width"]) if args.get("width") is not None else None,
                    height=int(args["height"]) if args.get("height") is not None else None,
                    window_state=str(args.get("window_state", "normal")),
                )
            if fn_name == "browser_interact":
                raw_files = args.get("file_paths")
                file_list = [str(p) for p in raw_files] if isinstance(raw_files, list) else None
                return await self.browser_hub.interact(
                    str(args.get("action", "snapshot")),
                    agent_id=agent_id,
                    agent_name=agent_name,
                    tab_id=str(args.get("tab_id", "")),
                    url=str(args.get("url", "")),
                    selector=str(args.get("selector", "")),
                    ref=str(args.get("ref", "")),
                    text=str(args.get("text", "")),
                    value=str(args.get("value", "")),
                    file_paths=file_list,
                    extract_mode=str(args.get("extract_mode", "markdown")),
                    js=str(args.get("js", "")),
                    key=str(args.get("key", "")),
                    wait_ms=int(args.get("wait_ms", 150)),
                    submit=bool(args.get("submit", False)),
                    delta_y=int(args.get("delta_y", 600)),
                    width=int(args.get("width", 1280)),
                    height=int(args.get("height", 800)),
                    full_page=bool(args.get("full_page", False)),
                    max_chars=int(args.get("max_chars", 3500)),
                )
            if fn_name.startswith("mcp_") and self.mcp_bridge is not None:
                return await self.mcp_bridge.call_tool(fn_name, args)
            return f"Unknown tool: {fn_name}"
        except Exception as exc:
            return f"Tool error ({fn_name}): {exc}"

    async def _run_wave_call(
        self,
        *,
        tc_item: dict[str, Any],
        allowed_set: set[str] | None,
        task_run_id: str,
        agent_id: str,
        agent_name: str,
        executor: ToolExecutor,
        peer_name_to_id: dict[str, str],
        peer_id_to_name: dict[str, str] | None = None,
        instance: AgentInstance | None = None,
        node: TaskNode | None = None,
        acl_manager: WorkspaceACLManager | None = None,
    ) -> tuple[dict[str, Any], str, dict[str, Any], str]:
        fn_name = str(tc_item.get("name", ""))
        args = tc_item.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        if not self._is_tool_allowed(fn_name, allowed_set):
            return (
                tc_item,
                fn_name,
                args,
                self._tool_denied_message(fn_name),
            )
        if instance is not None and acl_manager is not None:
            tier_ok, tier_reason = acl_manager.is_tool_permitted_for_tier(instance, fn_name)
            if not tier_ok:
                return (tc_item, fn_name, args, f"Tool error ({fn_name}): {tier_reason}")
        result = await self._dispatch_tool(
            task_run_id=task_run_id,
            agent_id=agent_id,
            agent_name=agent_name,
            executor=executor,
            fn_name=fn_name,
            args=args,
            peer_name_to_id=peer_name_to_id,
            peer_id_to_name=peer_id_to_name,
            instance=instance,
            node=node,
            acl_manager=acl_manager,
        )
        return (tc_item, fn_name, args, result)

    def _tools_summary(self, allowed_set: set[str] | None) -> str:
        """Build a compact summary of host PC, live desktop, browser, and MCP availability."""
        parts: list[str] = []
        pc_ok = (
            self.sandbox.mode != "docker"
            and self.sandbox.allow_pc_access
            and (allowed_set is None or "pc_inspect" in allowed_set)
        )
        if pc_ok:
            extra = (
                ", write_file, edit_file, create_dir, delete_file, run_command, kill_process"
                if self.sandbox.allow_pc_exec
                else ""
            )
            parts.append(
                "pc_inspect available (system_info, find_apps, processes, list_dir, "
                f"read_file, search_files, open_target{extra})"
            )
        desktop_ok = self.desktop_tools.is_enabled() and (
            allowed_set is None or "pc_desktop" in allowed_set
        )
        if desktop_ok:
            parts.append(
                "pc_desktop available (windows, focus_window, window_action, ui_children, "
                "screenshot, click/double_click/right_click/move/drag/scroll, type_text, "
                "press_key, hotkey, clipboard_get, clipboard_set)"
            )
        net_ok = self.web_research.is_enabled() and (
            allowed_set is None
            or "web_search" in allowed_set
            or "web_fetch" in allowed_set
        )
        if net_ok:
            parts.append(
                "web_search & web_fetch available (fast browserless HTTP search & page reader "
                "— prefer FIRST for online research/docs without opening a browser window)"
            )
        browser_ok = self.browser_hub.is_enabled() and (
            allowed_set is None
            or "browser_tabs" in allowed_set
            or "browser_interact" in allowed_set
        )
        if browser_ok:
            tab_summary = self.browser_hub.summary()
            if tab_summary:
                parts.append(f"Shared PC browser windows & tabs:\n{tab_summary}")
            else:
                parts.append(
                    "browser_tabs & browser_interact available (multi-window & multi-tab browser "
                    "control with user-input locking on Orriven windows; blackboard keys "
                    "'browser_windows' & 'browser_tabs' coordinate across agents)"
                )
        if self.mcp_bridge is not None:
            mcp_summary = self.mcp_bridge.summary()
            mcp_names = [
                str(s.get("function", {}).get("name", ""))
                for s in self.mcp_bridge.openai_tool_schemas()
            ]
            mcp_names = [n for n in mcp_names if self._is_tool_allowed(n, allowed_set)]
            if mcp_summary:
                parts.append(f"MCP integrations:\n{mcp_summary}")
            if mcp_names:
                parts.append(f"MCP tools: {', '.join(mcp_names[:20])}")
        return "\n".join(parts)

    @staticmethod
    def _tool_denied_message(fn_name: str) -> str:
        return f"Tool error ({fn_name}): not permitted for this agent blueprint."

    @staticmethod
    def _is_tool_allowed(fn_name: str, allowed_set: set[str] | None) -> bool:
        if allowed_set is None or fn_name in allowed_set:
            return True
        if fn_name == "load_skill":
            return True
        if fn_name in COLLECTIVE_CORE_TOOLS:
            return True
        if fn_name.startswith("mcp_"):
            return "mcp_*" in allowed_set or "*" in allowed_set or "mcp" in allowed_set
        return False

    @staticmethod
    def _partition_tool_waves(tool_calls: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        """Group independent tool calls into concurrent waves while preserving ordering."""
        waves: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        written_paths: set[str] = set()
        read_paths: set[str] = set()
        used_tabs: set[str] = set()

        def _flush() -> None:
            nonlocal current, written_paths, read_paths, used_tabs
            if current:
                waves.append(current)
                current = []
                written_paths = set()
                read_paths = set()
                used_tabs = set()

        for tc in tool_calls:
            fn_name = str(tc.get("name", ""))
            args = tc.get("arguments") or {}
            if not isinstance(args, dict):
                args = {}
            if fn_name in (
                "submit_work",
                "request_reassignment",
                "run_command",
                *COLLECTIVE_CORE_TOOLS,
            ):
                _flush()
                waves.append([tc])
                continue
            if fn_name == "pc_inspect":
                pc_act = str(args.get("action", "")).strip().lower()
                if pc_act in ("run_command", "kill_process", "open_target"):
                    _flush()
                    waves.append([tc])
                    continue
                pkey = str(args.get("path", "")).strip()
                if pc_act in ("write_file", "edit_file", "delete_file", "create_dir"):
                    if pkey and (pkey in written_paths or pkey in read_paths):
                        _flush()
                    if pkey:
                        written_paths.add(pkey)
                elif pc_act in ("read_file", "list_dir", "search_files") and pkey in written_paths:
                    _flush()
                elif pkey and pc_act in ("read_file", "list_dir", "search_files"):
                    read_paths.add(pkey)
                current.append(tc)
                continue
            if fn_name == "pc_desktop":
                d_act = str(args.get("action", "")).strip().lower()
                if d_act not in ("windows", "ui_children", "clipboard_get"):
                    _flush()
                    waves.append([tc])
                    continue
                current.append(tc)
                continue
            if fn_name in ("write_file", "edit_file", "delete_file", "create_dir"):
                pkey = str(args.get("path", "")).strip()
                if pkey and (pkey in written_paths or pkey in read_paths):
                    _flush()
                if pkey:
                    written_paths.add(pkey)
                current.append(tc)
                continue
            if fn_name in ("read_file", "list_dir", "search_files"):
                pkey = str(args.get("path", "")).strip()
                if pkey and pkey in written_paths:
                    _flush()
                if pkey:
                    read_paths.add(pkey)
                current.append(tc)
                continue
            if fn_name in ("web_search", "web_fetch"):
                current.append(tc)
                continue
            if fn_name == "browser_interact":
                tid = str(args.get("tab_id", "")).strip()
                if not tid or tid in used_tabs:
                    _flush()
                if tid:
                    used_tabs.add(tid)
                current.append(tc)
                continue
            if fn_name == "browser_tabs":
                act = str(args.get("action", "")).strip().lower()
                tid = str(args.get("tab_id", "")).strip()
                if act in ("tile_windows", "move_window", "close_window", "lock", "unlock"):
                    _flush()
                    waves.append([tc])
                    continue
                if act in ("activate", "claim", "release", "close") and (
                    not tid or tid in used_tabs
                ):
                    _flush()
                if tid:
                    used_tabs.add(tid)
                current.append(tc)
                continue
            current.append(tc)

        _flush()
        return waves

    async def _save_cognition(self, task_run_id: str, state: CognitiveState) -> None:
        state.updated_at = utc_now()
        await self.db.upsert_cognitive_state(task_run_id, state)
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="cognitive_state_updated",
                source_id=state.instance_id,
                summary=(
                    f"{state.chosen_name} phase={state.current_phase} "
                    f"confidence={int(state.epistemic_confidence * 100)}%"
                ),
                payload=state.model_dump(mode="json"),
            )
        )

    @staticmethod
    def _build_peer_id_to_name(
        instances: list[AgentInstance],
        *,
        current: AgentInstance | None = None,
        chosen_name: str = "",
    ) -> dict[str, str]:
        mapping: dict[str, str] = {
            "orriven": "Orriven",
            "all": "All agents",
            "user": "You",
        }
        if current is not None:
            mapping[current.instance_id] = (
                current.display_name or chosen_name or current.instance_id
            )
        for inst in instances:
            if inst.display_name:
                mapping[inst.instance_id] = inst.display_name
        return mapping

    @staticmethod
    def _format_inbox_lines(
        msgs: list[AgentMessage],
        id_to_name: dict[str, str],
        *,
        preview_chars: int = 240,
        compact: bool = False,
    ) -> str:
        lines: list[str] = []
        for m in msgs:
            sender_label = m.sender_name or id_to_name.get(m.sender_id, m.sender_id)
            scope = "broadcast to team" if m.recipient_id == "all" else "direct to you"
            sep = " | " if compact else "\n  "
            lines.append(
                f"- [{m.kind} from {sender_label} ({scope})]: "
                f"{m.summary}{sep}{m.body[:preview_chars]}"
            )
        return "\n".join(lines)

    @staticmethod
    def _index_peers(
        instances: list[AgentInstance],
        current: AgentInstance,
        *,
        peer_nodes: list[TaskNode] | None = None,
    ) -> tuple[list[AgentInstance], dict[str, str], str]:
        teammates = [
            i
            for i in instances
            if i.instance_id != current.instance_id and i.status != "terminated"
        ]
        task_by_inst = {
            n.assigned_instance_id: n.title
            for n in (peer_nodes or [])
            if n.assigned_instance_id
        }
        short_counts: dict[str, int] = {}
        for t in teammates:
            short = t.display_name.split("·")[0].split("(")[0].strip().lower()
            if short:
                short_counts[short] = short_counts.get(short, 0) + 1
        name_map: dict[str, str] = {}
        for t in teammates:
            name_map[t.display_name] = t.instance_id
            name_map[t.display_name.lower()] = t.instance_id
            short = t.display_name.split("·")[0].split("(")[0].strip()
            if short and short_counts.get(short.lower(), 0) == 1:
                name_map[short] = t.instance_id
                name_map[short.lower()] = t.instance_id
        text = "\n".join(
            f"- {t.display_name} (id={t.instance_id}, category={t.category}, status={t.status}"
            + (f", task='{task_by_inst[t.instance_id]}'" if t.instance_id in task_by_inst else "")
            + f"{', same cluster' if t.group_id and t.group_id == current.group_id else ''})"
            for t in teammates
        )
        return teammates, name_map, text

    @staticmethod
    def _record_thought(state: CognitiveState, entry: str, *, max_items: int = 16) -> bool:
        cleaned = " ".join(entry.strip().split())
        if not cleaned or cleaned in state.working_beliefs:
            return False
        state.working_beliefs = [*state.working_beliefs[-(max_items - 1) :], cleaned]
        return True

    @staticmethod
    def _prune_resolved_gaps(state: CognitiveState, evidence_text: str) -> None:
        if not state.identified_gaps or not evidence_text:
            return
        lower_ev = evidence_text.lower()
        remaining = []
        for gap in state.identified_gaps:
            tokens = [tok for tok in gap.lower().replace("/", " ").split() if len(tok) >= 4]
            if tokens and any(tok in lower_ev for tok in tokens):
                continue
            remaining.append(gap)
        state.identified_gaps = remaining

    def _check_submission_readiness(
        self,
        *,
        node: TaskNode,
        workspace_dir: Path,
        unresolved_error: str | None,
        stale_verification: bool = False,
        files_touched: list[str] | None = None,
    ) -> list[str]:
        """Self-observation audit before presenting work to Orriven."""
        issues: list[str] = []
        if unresolved_error:
            issues.append(f"unresolved command failure ({unresolved_error})")
        if stale_verification:
            issues.append(
                "workspace files modified after last passing command; re-run verification checks"
            )
        missing: list[str] = []
        empty: list[str] = []
        for rel in node.expected_artifacts:
            if not rel:
                continue
            p = workspace_dir / rel
            if not p.exists():
                missing.append(rel)
            elif p.is_file() and p.stat().st_size == 0:
                empty.append(rel)
        if missing:
            issues.append(f"missing expected artifact(s): {', '.join(missing)}")
        if empty:
            issues.append(f"empty 0-byte artifact(s): {', '.join(empty)}")
        if (
            not node.expected_artifacts
            and not (files_touched or [])
            and node.category == "engineering_build"
        ):
            issues.append("no workspace files modified yet for build task")
        return issues

    def _effective_tier(self, base: ModelTier, signal: NeuroControlSignal) -> ModelTier:
        if signal.tier_override is not None:
            return signal.tier_override
        if signal.attention_priority >= 0.95 and base == "specialist":
            return "architect"
        if signal.attention_priority >= 0.85 and base == "fast_worker":
            return "specialist"
        return base


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, val))
