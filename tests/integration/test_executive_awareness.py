"""Integration tests for agent live mid-loop awareness and Orriven executive intelligence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from orriven.agents.cognition import AgentRuntime
from orriven.agents.comms import Blackboard, CommsBus
from orriven.agents.models import AgentBlueprint, AgentInstance
from orriven.core.config import OrrivenSettings
from orriven.core.events import EventBus
from orriven.core.models import (
    EvaluationRecord,
    NeuroControlSignal,
    TaskNode,
    TaskRun,
)
from orriven.core.orchestrator import Orchestrator, RunController
from orriven.core.planner import TaskDecomposer
from orriven.core.scorer import MultiSignalScorer
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter


async def test_agent_live_midloop_comms_signal_reflection_and_consequence_history(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "live_cog.db")
    await db.initialize()
    try:
        bus = EventBus()
        comms = CommsBus(db=db, event_bus=bus)
        blackboard = Blackboard("run_live_cog")

        observed_turns: list[list[dict[str, Any]]] = []
        live_signal = {"sig": NeuroControlSignal(precision_rigor=0.7)}

        run = TaskRun(task_run_id="run_live_cog", goal="Build final.py", project_root=str(tmp_path))
        await db.create_task_run(run)
        bp = AgentBlueprint(
            blueprint_id="bp_live",
            name="live-worker",
            chosen_name="Alder",
            category="engineering_build",
            system_prompt="Build clean verified outputs.",
            lifecycle_state="probation",
            ema_score=0.52,
        )
        await db.upsert_blueprint(bp)

        inst = AgentInstance(
            instance_id="agt_alder",
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Alder",
            category="engineering_build",
            workspace_path=str(tmp_path),
            status="running",
        )
        await db.upsert_instance(inst)

        prev_node = TaskNode(
            node_id="node_prev",
            task_run_id=run.task_run_id,
            title="Prior attempt",
            category="engineering_build",
        )
        await db.upsert_task_node(prev_node)

        await db.insert_evaluation(
            EvaluationRecord(
                task_run_id=run.task_run_id,
                task_node_id=prev_node.node_id,
                agent_instance_id=inst.instance_id,
                blueprint_id=bp.blueprint_id,
                judge_score=0.35,
                governance_score=0.5,
                efficiency_score=0.5,
                composite_score=0.38,
                verdict="reject",
                failure_tags=["broken_tests"],
                evidence=["Assertion failed on edge case"],
            )
        )

        node = TaskNode(
            task_run_id=run.task_run_id,
            title="Deliver verified final.py",
            category="engineering_build",
            expected_artifacts=["final.py"],
        )
        await db.upsert_task_node(node)

        act_turn = {"idx": 0}

        async def dynamic_transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            last_msg = messages[-1]["content"]
            if "Assess your fit before editing files" in last_msg:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content=json.dumps(
                        {
                            "role_fit_score": 0.9,
                            "epistemic_confidence": 0.85,
                            "working_beliefs": ["Initial fit check"],
                            "identified_gaps": [],
                            "recommend_reassignment": False,
                        }
                    ),
                )

            observed_turns.append([dict(m) for m in messages])
            turn_no = act_turn["idx"]
            act_turn["idx"] += 1

            if turn_no == 0:
                # Deliver live mid-loop comms, blackboard update, and Overseer signal for turn 1
                blackboard.set("shared_api", "export OK boolean")
                live_signal["sig"] = NeuroControlSignal(
                    precision_rigor=0.92,
                    directive_note="Check exports carefully",
                )
                await comms.send(
                    task_run_id=run.task_run_id,
                    sender_id="agt_peer",
                    recipient_id=inst.instance_id,
                    kind="provide_info",
                    summary="Schema ready",
                    body="Define OK = True in final.py",
                )
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content="",
                    raw_tool_calls=[
                        {
                            "id": "tc_scratch",
                            "name": "write_file",
                            "arguments": {"path": "scratch.tmp", "content": "wip\n"},
                        },
                        {
                            "id": "tc_bad_submit",
                            "name": "submit_work",
                            "arguments": {"summary": "Trying early submit"},
                        },
                    ],
                )

            if turn_no == 1:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content="",
                    raw_tool_calls=[
                        {
                            "id": "tc_del",
                            "name": "delete_file",
                            "arguments": {"path": "scratch.tmp"},
                        },
                        {
                            "id": "tc_final",
                            "name": "write_file",
                            "arguments": {"path": "final.py", "content": "OK = True\n"},
                        },
                    ],
                )

            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "tc_ok_submit",
                        "name": "submit_work",
                        "arguments": {
                            "summary": "Cleaned scratch clutter and wrote final.py",
                            "verification_claims": ["final.py exists"],
                        },
                    }
                ],
            )

        runtime = AgentRuntime(
            db=db,
            llm=LLMRouter(transport=dynamic_transport),
            event_bus=bus,
            comms=comms,
            blackboard=blackboard,
        )
        res = await runtime.execute_node(
            task_run_id=run.task_run_id,
            node=node,
            blueprint=bp,
            instance=inst,
            workspace_dir=tmp_path,
            neuro_signal=live_signal["sig"],
            signal_provider=lambda: live_signal["sig"],
        )

        assert res.completed is True
        assert not (tmp_path / "scratch.tmp").exists()
        assert (tmp_path / "final.py").is_file()

        first_sys = observed_turns[0][0]["content"]
        assert "broken_tests" in first_sys
        assert "Assertion failed on edge case" in first_sys

        turn1_joined = "\n".join(str(m.get("content", "")) for m in observed_turns[1])
        assert "Self-observation audit blocked submission before reaching Orriven" in turn1_joined
        assert "[Self-State:" in turn1_joined
        assert "[Overseer Signal Update]:" in turn1_joined
        assert "[Live Messages Received]:" in turn1_joined
        assert "Define OK = True in final.py" in turn1_joined
        assert "[Live Blackboard Updates]:" in turn1_joined
        assert "export OK boolean" in turn1_joined
    finally:
        await db.close()


async def test_orriven_inbox_drain_two_way_homeostasis_and_replan_pending(
    tmp_path: Path,
) -> None:
    captured_planner_prompts: list[str] = []

    async def transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        sys_msg = messages[0]["content"]
        usr_msg = messages[-1]["content"]
        captured_planner_prompts.append(usr_msg)

        if "revising remaining tasks" in sys_msg:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "keep_unchanged": False,
                        "nodes": [
                            {
                                "key": "r1",
                                "title": "Steered security harden task",
                                "category": "verification_qa",
                                "description": "Apply live user steering directive",
                                "depends_on": [],
                                "expected_artifacts": ["security.md"],
                                "acceptance_criteria": ["verified"],
                            }
                        ],
                    }
                ),
            )

        return LLMResponse(
            model=model,
            tier="architect",
            content=json.dumps(
                {
                    "domain": "coding",
                    "nodes": [
                        {
                            "key": "n1",
                            "title": "Build module",
                            "category": "engineering_build",
                            "description": "Write code",
                            "depends_on": [],
                            "expected_artifacts": ["app.py"],
                            "acceptance_criteria": ["passes"],
                        }
                    ],
                }
            ),
        )

    db = Database(tmp_path / "exec.db")
    await db.initialize()
    try:
        bus = EventBus()
        comms = CommsBus(db=db, event_bus=bus)
        llm = LLMRouter(transport=transport)
        settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
        orch = Orchestrator(settings=settings, db=db, llm=llm, event_bus=bus)
        planner = TaskDecomposer(llm)

        bp = AgentBlueprint(
            blueprint_id="bp_elite",
            name="elite-qa",
            chosen_name="Wren",
            category="verification_qa",
            system_prompt="Verify.",
            lifecycle_state="elite",
            bayesian_rating=0.91,
            tags=["pytest", "security"],
        )
        await db.upsert_blueprint(bp)

        run = TaskRun(task_run_id="run_exec", goal="Ship API", project_root=str(tmp_path))
        await db.create_task_run(run)

        # 1. Roster-aware decomposition
        _, initial_nodes = await planner.decompose(
            task_run_id=run.task_run_id,
            goal="Ship API",
            blueprints=[bp],
        )
        assert "Available specialist roster:" in captured_planner_prompts[0]
        assert "Wren (verification_qa, state=elite" in captured_planner_prompts[0]

        # 2. Dynamic replan_pending on steering
        revised = await planner.replan_pending(
            task_run_id=run.task_run_id,
            goal="Ship API",
            steering_notes=["Switch remaining work to security hardening"],
            completed_nodes=[],
            pending_nodes=initial_nodes,
        )
        assert revised is not None
        assert revised[0].title == "Steered security harden task"

        # 3. Coordinator inbox drain & two-way homeostasis
        ctrl = RunController(run.task_run_id)
        ctrl.blackboard = Blackboard(run.task_run_id)
        ctrl.comms = comms
        orch.active_runs[run.task_run_id] = ctrl

        inst = AgentInstance(
            instance_id="agt_active",
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Wren·01",
            category="verification_qa",
            workspace_path=str(tmp_path),
            status="running",
        )
        await db.upsert_instance(inst)

        await comms.send(
            task_run_id=run.task_run_id,
            sender_id="agt_active",
            recipient_id="orriven",
            kind="escalation",
            summary="Need contract clarity",
            body="Waiting for API spec",
        )
        await orch._process_coordinator_inbox(run, ctrl, comms)
        assert "Need contract clarity" in (
            ctrl.blackboard.get("orriven_executive_notes") or ""
        )
        assert len(comms.drain_inbox(inst.instance_id)) == 1

        low_evals = [
            EvaluationRecord(
                task_run_id=run.task_run_id,
                task_node_id="n1",
                agent_instance_id="agt_active",
                blueprint_id=bp.blueprint_id,
                judge_score=0.4,
                governance_score=0.5,
                efficiency_score=0.5,
                composite_score=0.42,
                verdict="reject",
            )
            for _ in range(2)
        ]
        await orch._homeostasis_tick(
            run, ctrl, low_evals, completed_count=0, failed_count=1
        )
        assert ctrl.neuro_signal.inhibitory_damping > 0.0
        damping_after_low = ctrl.neuro_signal.inhibitory_damping

        high_evals = [
            EvaluationRecord(
                task_run_id=run.task_run_id,
                task_node_id="n2",
                agent_instance_id="agt_active",
                blueprint_id=bp.blueprint_id,
                judge_score=0.92,
                governance_score=0.9,
                efficiency_score=0.9,
                composite_score=0.91,
                verdict="accept",
            )
            for _ in range(3)
        ]
        await orch._homeostasis_tick(
            run, ctrl, high_evals, completed_count=2, failed_count=1
        )
        assert ctrl.neuro_signal.inhibitory_damping < damping_after_low
        state_json = json.loads(ctrl.blackboard.get("orriven_state") or "{}")
        assert state_json["completed_tasks"] == 2
        assert state_json["escalations_reviewed"] == 1
    finally:
        await db.close()


async def test_closed_awareness_intelligence_gaps(tmp_path: Path) -> None:
    """Verify appraisal context, allowlists, stale checks, name routing, feedback & scorer."""
    db = Database(tmp_path / "gaps.db")
    await db.initialize()
    try:
        bus = EventBus()
        comms = CommsBus(db=db, event_bus=bus)
        blackboard = Blackboard("run_gaps")
        blackboard.set("api_version", "v2")

        run = TaskRun(task_run_id="run_gaps", goal="Ship auth", project_root=str(tmp_path))
        await db.create_task_run(run)

        bp = AgentBlueprint(
            blueprint_id="bp_scoped",
            name="scoped-dev",
            chosen_name="Wren",
            category="engineering_build",
            system_prompt="Build clean verified modules.",
            allowed_tools=[
                "read_file",
                "write_file",
                "run_command",
                "send_message",
                "submit_work",
            ],
            runs_count=1,
            accept_count=1,
            ema_score=0.90,
            bayesian_rating=0.6375,
        )
        await db.upsert_blueprint(bp)

        inst = AgentInstance(
            instance_id="agt_wren",
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Wren·01",
            category="engineering_build",
            workspace_path=str(tmp_path),
            status="running",
        )
        peer = AgentInstance(
            instance_id="agt_sable",
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Sable·01",
            category="verification_qa",
            workspace_path=str(tmp_path),
            status="running",
        )
        await db.upsert_instance(inst)
        await db.upsert_instance(peer)

        node = TaskNode(
            node_id="node_auth",
            task_run_id=run.task_run_id,
            title="Implement mod.py",
            category="engineering_build",
            expected_artifacts=["mod.py"],
        )
        peer_node = TaskNode(
            node_id="node_qa",
            task_run_id=run.task_run_id,
            title="Audit auth flow",
            category="verification_qa",
            status="pending",
        )
        await db.upsert_task_node(node)
        await db.upsert_task_node(peer_node)

        # Unread message and past consequence should reach APPRAISE prompt directly
        await comms.send(
            task_run_id=run.task_run_id,
            sender_id="agt_sable",
            recipient_id="agt_wren",
            kind="provide_info",
            summary="Use strict types",
            body="Prefer explicit int return",
        )
        await db.insert_evaluation(
            EvaluationRecord(
                task_run_id=run.task_run_id,
                task_node_id=node.node_id,
                agent_instance_id="agt_wren",
                blueprint_id=bp.blueprint_id,
                judge_score=0.45,
                governance_score=0.5,
                efficiency_score=0.5,
                composite_score=0.46,
                verdict="revise",
                failure_tags=["missed_edge_cases"],
                evidence=["Unhandled empty input"],
            )
        )

        captured_appraisal: list[str] = []
        captured_tool_schemas: list[list[str]] = []
        observed_msgs: list[list[dict[str, Any]]] = []
        turn_idx = {"n": 0}

        async def transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            sys_msg = messages[0]["content"]
            last_msg = messages[-1]["content"]

            if "executive coordinator resolving agent escalations" in sys_msg:
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content=json.dumps(
                        {
                            "decision": "Use JWT bearer auth across routes",
                            "raise_rigor": True,
                            "raise_attention": True,
                            "blackboard_key": "auth_scheme",
                            "blackboard_value": "Bearer JWT",
                        }
                    ),
                )

            if "Orriven's objective quality evaluator" in sys_msg:
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content=json.dumps(
                        {"judge_score": 0.9, "notes": ["Checked"], "failure_tags": []}
                    ),
                )

            if "Assess your fit before editing files" in last_msg:
                captured_appraisal.append(last_msg)
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content=json.dumps(
                        {
                            "role_fit_score": 0.92,
                            "epistemic_confidence": 0.85,
                            "working_beliefs": ["Ready"],
                            "identified_gaps": ["auth_scheme"],
                            "recommend_reassignment": False,
                        }
                    ),
                )

            captured_tool_schemas.append(
                [str(t.get("function", {}).get("name", "")) for t in (tools or [])]
            )
            observed_msgs.append([dict(m) for m in messages])
            tno = turn_idx["n"]
            turn_idx["n"] += 1

            if tno == 0:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content="",
                    raw_tool_calls=[
                        # Blocked tool, then command, then write after passing command -> stale!
                        {"id": "t_bad", "name": "delete_file", "arguments": {"path": "x.txt"}},
                        {
                            "id": "t_cmd",
                            "name": "run_command",
                            "arguments": {"command": "python -c \"print('ok')\""},
                        },
                        {
                            "id": "t_w",
                            "name": "write_file",
                            "arguments": {"path": "mod.py", "content": "X = 1\n"},
                        },
                        {
                            "id": "t_name_msg",
                            "name": "send_message",
                            "arguments": {
                                "recipient_id": "Sable",
                                "kind": "provide_info",
                                "summary": "Wrote mod.py",
                                "body": "Ready for QA",
                            },
                        },
                        {"id": "t_sub1", "name": "submit_work", "arguments": {"summary": "early"}},
                    ],
                )

            return LLMResponse(
                model=model,
                tier="specialist",
                content="",
                raw_tool_calls=[
                    {
                        "id": "t_sub2",
                        "name": "submit_work",
                        "arguments": {
                            "summary": "Verified mod.py",
                            "verification_claims": ["syntax clean"],
                        },
                    }
                ],
            )

        runtime = AgentRuntime(
            db=db,
            llm=LLMRouter(transport=transport),
            event_bus=bus,
            comms=comms,
            blackboard=blackboard,
        )
        res = await runtime.execute_node(
            task_run_id=run.task_run_id,
            node=node,
            blueprint=bp,
            instance=inst,
            workspace_dir=tmp_path,
            neuro_signal=NeuroControlSignal(),
            upstream_context="models.py created with User schema",
            peer_nodes=[node, peer_node],
        )
        assert res.completed is True

        # 1. Full perceived context reached APPRAISE
        assert len(captured_appraisal) == 1
        ap = captured_appraisal[0]
        assert "missed_edge_cases" in ap
        assert "api_version" in ap
        assert "Use strict types" in ap
        assert "models.py created with User schema" in ap
        assert "Audit auth flow" in ap

        # 2. blueprint.allowed_tools filtered schema & rejected unpermitted dispatch
        assert "delete_file" not in captured_tool_schemas[0]
        turn1_text = "\n".join(str(m.get("content", "")) for m in observed_msgs[1])
        assert "not permitted for this agent blueprint" in turn1_text
        assert "modified after last passing command" in turn1_text

        # 3. Human name 'Sable' resolved directly to peer's instance inbox
        peer_inbox = comms.drain_inbox("agt_sable")
        assert len(peer_inbox) == 1
        assert peer_inbox[0].summary == "Wrote mod.py"

        # 4. Executive LLM inbox resolution sets Blackboard contract & replies to sender
        orch = Orchestrator(
            settings=OrrivenSettings(home_dir=tmp_path / ".orriven"),
            db=db,
            llm=LLMRouter(transport=transport),
            event_bus=bus,
        )
        ctrl = RunController(run.task_run_id)
        ctrl.blackboard = blackboard
        ctrl.comms = comms
        orch.active_runs[run.task_run_id] = ctrl

        await comms.send(
            task_run_id=run.task_run_id,
            sender_id="agt_wren",
            recipient_id="orriven",
            kind="request_info",
            summary="Which auth scheme?",
            body="Need decision",
        )
        await orch._process_coordinator_inbox(run, ctrl, comms)
        assert blackboard.get("auth_scheme") == "Bearer JWT"
        wren_inbox = comms.drain_inbox("agt_wren")
        assert any("JWT bearer auth" in m.body for m in wren_inbox)

        # 5. Human feedback reconciles blueprint without double-counting runs_count
        ev_rec = EvaluationRecord(
            eval_id="eval_reconcile",
            task_run_id=run.task_run_id,
            task_node_id=node.node_id,
            agent_instance_id="agt_wren",
            blueprint_id=bp.blueprint_id,
            judge_score=0.9,
            governance_score=0.9,
            efficiency_score=0.9,
            composite_score=0.90,
            verdict="accept",
        )
        await db.insert_evaluation(ev_rec)
        await orch.apply_human_feedback(
            task_run_id=run.task_run_id, eval_id="eval_reconcile", human_score=0.10
        )
        updated_bp = await db.get_blueprint(bp.blueprint_id)
        assert updated_bp is not None
        assert updated_bp.runs_count == 1

        # 6. Scorer detects Python SyntaxError even without tests
        bad_py = tmp_path / "broken.py"
        bad_py.write_text("def oops(:\n    pass\n", encoding="utf-8")
        res.files_touched = ["broken.py"]
        scorer = MultiSignalScorer(LLMRouter(transport=transport))
        bad_node = TaskNode(
            task_run_id=run.task_run_id,
            title="Check syntax",
            category="engineering_build",
            expected_artifacts=["broken.py"],
        )
        syn_eval = await scorer.evaluate(
            task_run_id=run.task_run_id,
            domain="coding",
            node=bad_node,
            blueprint=bp,
            instance_id="agt_wren",
            workspace_dir=tmp_path,
            execution=res,
            proposal=None,
        )
        assert syn_eval.deterministic_score is not None and syn_eval.deterministic_score < 0.70
        assert any("Python syntax error" in e for e in syn_eval.evidence)

        # 7. General broadcast recipient aliases resolve cleanly and reach all peers
        bcast = await comms.send(
            task_run_id=run.task_run_id,
            sender_id="agt_wren",
            sender_name="Wren",
            recipient_id="team",
            broadcast_targets=["agt_wren", "agt_sable"],
            kind="broadcast_decision",
            summary="Standardized API envelope",
            body="Use {ok, data}",
        )
        assert bcast.recipient_id == "all"
        assert bcast.sender_name == "Wren"
        assert bcast.recipient_name == "All agents"
        assert len(comms.drain_inbox("agt_wren")) == 0
        sable_bcast = comms.drain_inbox("agt_sable")
        assert any(
            m.summary == "Standardized API envelope" and m.recipient_id == "all"
            for m in sable_bcast
        )
    finally:
        await db.close()

