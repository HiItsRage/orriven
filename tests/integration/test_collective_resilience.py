"""Integration tests for sandbox cards, scratch workspaces, folder ACLs, collective & resilience."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from orriven.agents.collective import WorkspaceACLManager
from orriven.agents.comms import CommsBus
from orriven.agents.models import AgentBlueprint, AgentInstance
from orriven.cli.tui import OrrivenTUI
from orriven.core.config import LLMSettings, OrrivenSettings, SandboxSettings, TierModelProfile
from orriven.core.events import EventBus
from orriven.core.models import TaskRun
from orriven.core.orchestrator import Orchestrator, RunController
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app
from orriven.tools.executor import ToolExecutor
from orriven.workspace.models import WorkspaceViolationError
from orriven.workspace.providers import SnapshotWorkspaceProvider


def test_sandbox_command_stream_persistence_and_resilience_endpoint(tmp_path: Path) -> None:
    proj = tmp_path / "cmd_proj"
    proj.mkdir()
    settings = OrrivenSettings(
        home_dir=tmp_path / ".orriven",
        sandbox=SandboxSettings(mode="local", allow_pc_exec=True),
    )
    app = create_app(
        settings=settings, web_dist_dir=tmp_path / "no_dist", default_project_root=proj
    )

    with TestClient(app) as client:
        ses = client.post(
            "/api/sessions",
            json={"title": "Shell Session", "source_type": "local", "project_root": str(proj)},
        ).json()
        sid = ses["session_id"]

        with client.stream(
            "POST",
            f"/api/sessions/{sid}/message/stream",
            json={"content": "!echo sandbox-card-hello"},
        ) as resp:
            assert resp.status_code == 200
            events = [json.loads(line) for line in resp.iter_lines() if line.strip()]

        types = [e["type"] for e in events]
        assert "user_saved" in types
        assert "sandbox_command" in types
        assert "done" in types
        done_cmds = [e for e in events if e["type"] == "sandbox_command" and e["status"] == "done"]
        done_cmd = done_cmds[-1]
        assert done_cmd["exit_code"] == 0
        assert "sandbox-card-hello" in done_cmd["stdout"]

        detail = client.get(f"/api/sessions/{sid}").json()
        sys_msgs = [m for m in detail["messages"] if m["role"] == "system"]
        assert sys_msgs
        assert sys_msgs[-1]["metadata"]["kind"] == "sandbox_command"

        resilience = client.get("/api/llm/resilience")
        assert resilience.status_code == 200
        assert "cooldowns" in resilience.json()

        # Verify blocked sandbox policy returns blocked card safely
        client.patch("/api/settings", json={"sandbox": {"allow_pc_exec": False}})
        blocked_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "!echo should-block"},
        ).json()
        assert blocked_resp["mode"] == "sandbox_command"
        assert blocked_resp["message"]["metadata"]["status"] == "blocked"


async def test_scratch_workspace_folder_acl_tiers_grouping_and_role_divide(tmp_path: Path) -> None:
    proj = tmp_path / "collective_proj"
    proj.mkdir()
    db_path = tmp_path / "collective.db"
    db = Database(db_path)
    await db.initialize()
    bus = EventBus()
    comms = CommsBus(db=db, event_bus=bus)

    try:
        run = await db.create_task_run(
            TaskRun(task_run_id="run_acl", goal="Collaborate securely", project_root=str(proj))
        )
        ws_prov = SnapshotWorkspaceProvider(project_root=proj, task_run_id=run.task_run_id)
        await ws_prov.prepare_run()
        ws_a = await ws_prov.create_agent_workspace("agt_alpha")
        ws_b = tmp_path / "ws_beta"
        ws_r = tmp_path / "ws_restricted"
        ws_b.mkdir()
        ws_r.mkdir()

        bp = AgentBlueprint(
            blueprint_id="bp_shared",
            name="builder",
            chosen_name="Alpha",
            category="engineering_build",
            system_prompt="Build carefully.",
        )
        await db.upsert_blueprint(bp)

        inst_a = AgentInstance(
            instance_id="agt_alpha",
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Alpha",
            category="engineering_build",
            access_tier="lead",
            workspace_path=str(ws_a),
            status="running",
        )
        inst_b = AgentInstance(
            instance_id="agt_beta",
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Beta",
            category="qa",
            access_tier="contributor",
            workspace_path=str(ws_b),
            status="running",
        )
        inst_r = AgentInstance(
            instance_id="agt_rest",
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Scout",
            category="research",
            access_tier="restricted",
            workspace_path=str(ws_r),
            status="running",
        )
        for inst in (inst_a, inst_b, inst_r):
            await db.upsert_instance(inst)

        acl = WorkspaceACLManager(task_run_id=run.task_run_id, db=db, event_bus=bus, comms=comms)
        exec_a = ToolExecutor(ws_a)
        acl.register_agent(inst_a, ws_a, exec_a)
        acl.register_agent(inst_b, ws_b, ToolExecutor(ws_b))
        acl.register_agent(inst_r, ws_r, ToolExecutor(ws_r))

        # 1. Scratch isolation & promotion
        await acl.handle_scratch(
            agent_id=inst_a.instance_id,
            agent_name=inst_a.display_name,
            workspace_dir=ws_a,
            executor=exec_a,
            action="write",
            path="notes/plan.md",
            content="# Private Draft\nHello",
        )
        assert "(empty directory)" in exec_a.list_dir(".")
        # Verify SnapshotWorkspaceProvider ignores .orriven scratch files until promoted
        prop = await ws_prov.build_proposal(
            agent_id=inst_a.instance_id,
            agent_workspace=ws_a,
            task_node_id="n1",
            summary="draft only",
            verification_claims=[],
        )
        assert prop is None

        promoted = await acl.handle_scratch(
            agent_id=inst_a.instance_id,
            agent_name=inst_a.display_name,
            workspace_dir=ws_a,
            executor=exec_a,
            action="promote",
            path="notes/plan.md",
            promote_to="docs/plan.md",
        )
        assert "docs/plan.md" in promoted
        assert "docs/plan.md" in exec_a.files_touched

        # 2. Folder access sharing & ACL enforcement
        exec_a.write_file("shared_cfg/schema.json", '{"v": 1}')
        with pytest.raises(WorkspaceViolationError):
            await acl.handle_access_shared_folder(
                caller=inst_b,
                owner_agent="Alpha",
                folder_path="shared_cfg",
                action="read_file",
                file_path="schema.json",
            )

        await acl.handle_share_folder(
            owner_id=inst_a.instance_id,
            owner_name=inst_a.display_name,
            workspace_dir=ws_a,
            action="grant",
            path="shared_cfg",
            target_agent="Beta",
            permission="read",
        )
        read_shared = await acl.handle_access_shared_folder(
            caller=inst_b,
            owner_agent="Alpha",
            folder_path="shared_cfg",
            action="read_file",
            file_path="schema.json",
        )
        assert '"v": 1' in read_shared

        # Read-only grant denies write
        with pytest.raises(WorkspaceViolationError):
            await acl.handle_access_shared_folder(
                caller=inst_b,
                owner_agent="Alpha",
                folder_path="shared_cfg",
                action="write_file",
                file_path="schema.json",
                content="{}",
            )

        # Upgrade grant to write
        await acl.handle_share_folder(
            owner_id=inst_a.instance_id,
            owner_name=inst_a.display_name,
            workspace_dir=ws_a,
            action="grant",
            path="shared_cfg",
            target_agent="Beta",
            permission="write",
        )
        wrote_shared = await acl.handle_access_shared_folder(
            caller=inst_b,
            owner_agent="Alpha",
            folder_path="shared_cfg",
            action="write_file",
            file_path="extra.txt",
            content="collab ok",
        )
        assert "shared_cfg/extra.txt" in wrote_shared

        # 3. Tier enforcement & self-organization
        ok_pc, reason_pc = acl.is_tool_permitted_for_tier(inst_r, "pc_inspect")
        assert ok_pc is False and reason_pc is not None
        esc_msg = await acl.handle_organize_collective(
            actor_id=inst_b.instance_id,
            actor_name=inst_b.display_name,
            actor_tier="contributor",
            action="set_access_tier",
            target_agent="Beta",
            access_tier="privileged",
        )
        assert "cannot escalate" in esc_msg.lower()

        grp_res = await acl.handle_organize_collective(
            actor_id=inst_a.instance_id,
            actor_name=inst_a.display_name,
            actor_tier="lead",
            action="create_group",
            group_name="Core API Pod",
            category="api_backend",
            topology="pipeline",
            target_agent="Beta",
        )
        assert "Core API Pod" in grp_res
        groups = await db.list_groups(run.task_run_id)
        assert any(g.name == "Core API Pod" and "agt_beta" in g.member_instance_ids for g in groups)

        # 4. Dynamic role division creates persisted child TaskNodes
        div_msg, created = await acl.handle_divide_role(
            actor=inst_a,
            parent_node_id="node_root",
            subtasks=[
                {
                    "title": "Write API validators",
                    "category": "api_backend",
                    "description": "Validate request schemas",
                    "role_label": "Validator Specialist",
                }
            ],
        )
        assert "1 child TaskNode" in div_msg
        assert len(created) == 1
        persisted_nodes = await db.list_task_nodes(run.task_run_id)
        assert any(n.title == "Write API validators" for n in persisted_nodes)

        # 5. Orriven coordinator inbox processes group_actions & folder_grants
        async def orch_transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "decision": "Reorganize Scout to contributor and share shared_cfg.",
                        "raise_rigor": False,
                        "raise_attention": False,
                        "tier_adjustments": [
                            {
                                "target_agent": "Scout",
                                "access_tier": "contributor",
                                "role_label": "Evidence Scout",
                            }
                        ],
                        "folder_grants": [
                            {
                                "owner_agent": "Alpha",
                                "target_agent": "Scout",
                                "path": "shared_cfg",
                                "permission": "read",
                            }
                        ],
                    }
                ),
                usage=TokenUsage(prompt_tokens=20, completion_tokens=15, total_tokens=35),
            )

        settings = OrrivenSettings(
            home_dir=tmp_path / ".orriven_coord",
            llm=LLMSettings(architect=TierModelProfile(model="mock/coord")),
        )
        orch = Orchestrator(
            settings=settings,
            db=db,
            llm=LLMRouter(settings.llm, transport=orch_transport),
            event_bus=bus,
        )
        ctrl = RunController(run.task_run_id)
        ctrl.acl_manager = acl
        await comms.send(
            task_run_id=run.task_run_id,
            sender_id=inst_r.instance_id,
            recipient_id="orriven",
            kind="request_info",
            summary="Need access to shared_cfg",
            body="Can Orriven grant Scout read access?",
        )
        await orch._process_coordinator_inbox(run, ctrl, comms)
        grants = await db.list_folder_grants(run.task_run_id)
        assert any(g.target_id == inst_r.instance_id and g.granted_by == "orriven" for g in grants)
        updated_insts = {i.instance_id: i for i in await db.list_instances(run.task_run_id)}
        assert updated_insts[inst_r.instance_id].access_tier == "contributor"
    finally:
        await db.close()


async def test_tui_shell_bang_sandbox_card_and_agent_inspect_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / ".orriven_tui"
    proj = tmp_path / "tui_proj"
    proj.mkdir()
    monkeypatch.setenv("ORRIVEN_HOME", str(home_dir))
    monkeypatch.setenv("ORRIVEN_HOME_DIR", str(home_dir))

    async def dummy_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        return LLMResponse(model=model, tier="architect", content='{"intent":"chat","reply":"ok"}')

    llm = LLMRouter(LLMSettings(), transport=dummy_transport)
    app = OrrivenTUI(
        project_root=proj,
        llm_router=llm,
        skip_auto_onboarding=True,
    )
    app.settings.sandbox.mode = "local"
    app.settings.sandbox.allow_pc_exec = True

    async with app.run_test(size=(130, 42)) as pilot:
        await pilot.pause(0.1)
        assert app.db is not None
        await app.db.upsert_blueprint(
            AgentBlueprint(
                blueprint_id="bp_tui_1",
                name="inspect-agent",
                chosen_name="Vesper",
                identity_statement="Inspects backend changes",
                category="verification_qa",
                system_prompt="Verify modules carefully.",
            )
        )
        await app._refresh_inspect_tables()
        await pilot.pause(0.05)

        detail_text = str(app.query_one("#agent-inspect-detail").render())
        assert "Vesper" in detail_text

        await app._handle_shell_bang("echo tui-card-ok")
        assert app.active_session is not None
        msgs = await app.db.list_session_messages(app.active_session.session_id)
        sys_cmds = [
            m
            for m in msgs
            if m.role == "system" and m.metadata.get("kind") == "sandbox_command"
        ]
        assert sys_cmds
        assert "tui-card-ok" in sys_cmds[-1].metadata["stdout"]


async def test_background_run_pre_setup_failure_and_orphan_reconcile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = tmp_path / "fail_proj"
    proj.mkdir()
    settings = OrrivenSettings(home_dir=tmp_path / ".orriven")
    app = create_app(
        settings=settings, web_dist_dir=tmp_path / "no_dist", default_project_root=proj
    )

    from orriven.tools.mcp_bridge import MCPBridge, MCPServerConfig

    async def boom_connect(self: MCPBridge) -> list[Any]:
        raise RuntimeError("MCP init exploded before planning")

    monkeypatch.setattr(MCPBridge, "connect_all", boom_connect)

    # First verify execute_run catches pre-planning errors inside try/except/finally
    db = Database(settings.resolved_db_path)
    await db.initialize()
    try:
        stale = await db.create_task_run(
            TaskRun(
                task_run_id="run_orphan",
                goal="Stuck prior task",
                project_root=str(proj),
                status="planning",
            )
        )
        assert stale.status == "planning"
    finally:
        await db.close()

    with TestClient(app) as client:
        # Startup lifespan must reconcile interrupted runs so UI never spins forever
        runs_resp = client.get("/api/runs").json()
        reconciled = next(r for r in runs_resp if r["task_run_id"] == "run_orphan")
        assert reconciled["status"] == "failed"

        # Now test _spawn_run pre-planning failure + retry goal inheritance
        ses = client.post(
            "/api/sessions",
            json={"title": "Relativity", "source_type": "local", "project_root": str(proj)},
        ).json()
        sid = ses["session_id"]

        settings.mcp_servers["broken"] = MCPServerConfig(command="echo", args=[])
        start_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "Research relativity history", "mode": "task"},
        ).json()
        first_run_id = start_resp["task_run_id"]
        assert first_run_id

        # Poll briefly until background task marks failure cleanly
        import time as _time

        deadline = _time.monotonic() + 3.0
        detail: dict[str, Any] = {}
        while _time.monotonic() < deadline:
            detail = client.get(f"/api/runs/{first_run_id}").json()
            if detail["run"]["status"] == "failed":
                break
            await asyncio.sleep(0.05)

        assert detail["run"]["status"] == "failed"
        evt_types = [e["event_type"] for e in detail["events"]]
        assert "run_started" in evt_types
        assert "run_failed" in evt_types

        # Typing 'retry' should automatically inherit the prior failed goal
        monkeypatch.setattr(
            MCPBridge, "connect_all", lambda self: asyncio.sleep(0, result=[])
        )
        retry_resp = client.post(
            f"/api/sessions/{sid}/message",
            json={"content": "retry", "mode": "task"},
        ).json()
        retry_run_id = retry_resp["task_run_id"]
        retry_detail = client.get(f"/api/runs/{retry_run_id}").json()
        assert retry_detail["run"]["goal"] == "Research relativity history"

