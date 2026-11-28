"""Collective workspace sharing, scratch spaces, tiers, grouping, and role division."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Literal

from orriven.agents.comms import CommsBus
from orriven.agents.models import (
    AccessTier,
    AgentGroup,
    AgentInstance,
    FolderAccessGrant,
    GroupTopology,
)
from orriven.core.events import EventBus, OrrivenEvent
from orriven.core.models import TaskNode
from orriven.db.database import Database
from orriven.tools.executor import ToolExecutor
from orriven.workspace.models import PathJail, WorkspaceViolationError

ACCESS_TIER_RANK: dict[AccessTier, int] = {
    "restricted": 0,
    "contributor": 1,
    "lead": 2,
    "privileged": 3,
}

HOST_PRIVILEGED_TOOLS = {"pc_inspect", "pc_desktop"}
COLLECTIVE_CORE_TOOLS = {
    "scratch_workspace",
    "share_folder",
    "access_shared_folder",
    "organize_collective",
    "divide_role",
}


class WorkspaceACLManager:
    """Manages agent scratch workspaces, folder ACLs, groups, tiers, and role splits."""

    def __init__(
        self,
        *,
        task_run_id: str,
        db: Database,
        event_bus: EventBus,
        comms: CommsBus | None = None,
    ) -> None:
        self.task_run_id = task_run_id
        self.db = db
        self.event_bus = event_bus
        self.comms = comms
        self._instances: dict[str, AgentInstance] = {}
        self._workspaces: dict[str, Path] = {}
        self._executors: dict[str, ToolExecutor] = {}
        self.created_nodes: list[TaskNode] = []

    def register_agent(
        self,
        instance: AgentInstance,
        workspace_dir: Path,
        executor: ToolExecutor | None = None,
    ) -> None:
        """Register an active AgentInstance and its isolated workspace directory."""
        self._instances[instance.instance_id] = instance
        self._workspaces[instance.instance_id] = workspace_dir.resolve()
        if executor is not None:
            self._executors[instance.instance_id] = executor

    def is_tool_permitted_for_tier(
        self, instance: AgentInstance, fn_name: str
    ) -> tuple[bool, str | None]:
        """Enforce capability gates based on the instance's AccessTier."""
        tier = instance.access_tier
        if tier == "restricted":
            if fn_name in HOST_PRIVILEGED_TOOLS:
                return False, "Restricted agents cannot access host PC tools."
            if fn_name == "share_folder":
                return False, "Restricted agents cannot grant cross-agent folder access."
        return True, None

    async def resolve_instance(self, identifier: str) -> AgentInstance | None:
        """Resolve an AgentInstance by exact ID, display name, or unique prefix."""
        needle = identifier.strip()
        if not needle:
            return None
        if needle in self._instances:
            return self._instances[needle]

        instances = list(self._instances.values())
        if not instances:
            instances = await self.db.list_instances(self.task_run_id)
            for inst in instances:
                self._instances[inst.instance_id] = inst
                self._workspaces.setdefault(inst.instance_id, Path(inst.workspace_path).resolve())

        lowered = needle.lower()
        for inst in instances:
            if inst.instance_id == needle or inst.display_name.lower() == lowered:
                return inst
        for inst in instances:
            if inst.display_name.lower().startswith(lowered) or inst.instance_id.startswith(needle):
                return inst
        return None

    async def _list_all_instances(self) -> list[AgentInstance]:
        db_instances = await self.db.list_instances(self.task_run_id)
        by_id = {inst.instance_id: inst for inst in db_instances}
        by_id.update(self._instances)
        return list(by_id.values())

    def _scratch_root(self, agent_id: str, workspace_dir: Path) -> Path:
        root = workspace_dir.resolve() / ".orriven" / "scratch" / agent_id
        root.mkdir(parents=True, exist_ok=True)
        return root

    async def handle_scratch(
        self,
        *,
        agent_id: str,
        agent_name: str,
        workspace_dir: Path,
        executor: ToolExecutor,
        action: str,
        path: str = ".",
        content: str = "",
        promote_to: str | None = None,
    ) -> str:
        """Perform an operation inside the agent's private internal scratch workspace."""
        scratch_root = self._scratch_root(agent_id, workspace_dir)
        jail = PathJail(scratch_root)

        if action == "list":
            target = jail.resolve_path(path or ".")
            if not target.is_dir():
                return f"Scratch path is not a directory: {path}"
            rows: list[str] = []
            for item in sorted(target.rglob("*")):
                kind = "dir" if item.is_dir() else "file"
                rows.append(f"{kind}\t{item.relative_to(scratch_root).as_posix()}")
            return "\n".join(rows) if rows else "(empty scratch workspace)"

        if action == "mkdir":
            target = jail.resolve_path(path or "notes")
            target.mkdir(parents=True, exist_ok=True)
            rel = target.relative_to(scratch_root).as_posix()
            return f"Created scratch folder .orriven/scratch/{agent_id}/{rel}/"

        if action == "write":
            if not path or path == ".":
                return "Specify a scratch file path."
            target = jail.resolve_path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            rel = target.relative_to(scratch_root).as_posix()
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="log_line",
                    source_id=agent_id,
                    summary=f"{agent_name} updated private scratch '{rel}'.",
                )
            )
            return f"Wrote private scratch {rel} ({len(content)} bytes)"

        if action == "read":
            target = jail.resolve_path(path)
            if not target.is_file():
                return f"Scratch file not found: {path}"
            return target.read_text(encoding="utf-8", errors="replace")[:32_000]

        if action == "delete":
            if not path or path == ".":
                return "Refusing to delete scratch root directly."
            target = jail.resolve_path(path)
            if target.is_dir():
                shutil.rmtree(target)
                return f"Deleted scratch folder {path}"
            if target.is_file():
                target.unlink()
                return f"Deleted scratch file {path}"
            return f"Scratch path not found: {path}"

        if action == "promote":
            src = jail.resolve_path(path)
            if not src.is_file():
                return f"Scratch file not found to promote: {path}"
            dest_rel = (promote_to or path).strip()
            msg = executor.write_file(dest_rel, src.read_text(encoding="utf-8", errors="replace"))
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="workspace_updated",
                    source_id=agent_id,
                    summary=f"{agent_name} promoted scratch '{path}' -> '{dest_rel}'.",
                    payload={"files_touched": list(executor.files_touched)},
                )
            )
            return f"Promoted scratch '{path}' -> {msg}"

        return f"Unsupported scratch action: {action}"

    async def handle_share_folder(
        self,
        *,
        owner_id: str,
        owner_name: str,
        workspace_dir: Path,
        action: str,
        path: str = ".",
        target_agent: str | None = None,
        permission: Literal["read", "write"] = "read",
        granted_by: str | None = None,
    ) -> str:
        """Grant, revoke, or list cross-agent folder access grants on owner's workspace."""
        owner = await self.resolve_instance(owner_id)
        if owner is not None and owner.access_tier == "restricted" and granted_by is None:
            return "Restricted agents cannot grant cross-agent folder access."

        if action == "list":
            grants = await self.db.list_folder_grants(self.task_run_id)
            mine = [g for g in grants if g.owner_agent_id == owner_id]
            if not mine:
                return "No active folder grants from your workspace."
            return "\n".join(
                f"{g.rel_path} -> {g.target_id} ({g.permission}) by {g.granted_by}" for g in mine
            )

        jail = PathJail(workspace_dir)
        resolved = jail.resolve_path(path or ".")
        norm_rel = "." if resolved == jail.root else resolved.relative_to(jail.root).as_posix()
        if norm_rel == ".git" or norm_rel.startswith(".git/"):
            raise WorkspaceViolationError("Cannot share internal .git metadata.")

        if not target_agent:
            return "Specify target_agent (agent name/id, 'group:<id>', or '*')."

        resolved_target = await self._resolve_share_target(target_agent)
        if resolved_target is None:
            return f"Unknown share target: {target_agent}"

        if action == "grant":
            if resolved != jail.root and not resolved.exists():
                resolved.mkdir(parents=True, exist_ok=True)
            grant = FolderAccessGrant(
                task_run_id=self.task_run_id,
                owner_agent_id=owner_id,
                target_id=resolved_target,
                rel_path=norm_rel,
                permission=permission,
                granted_by=granted_by or owner_id,
            )
            await self.db.upsert_folder_grant(grant)
            if owner is not None and norm_rel not in owner.shared_folders:
                owner.shared_folders.append(norm_rel)
                await self.db.upsert_instance(owner)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="folder_access_updated",
                    source_id=owner_id,
                    summary=(
                        f"{owner_name} granted {permission} access on '{norm_rel}' "
                        f"to {resolved_target}."
                    ),
                    payload=grant.model_dump(mode="json"),
                )
            )
            return f"Granted {permission} access to '{norm_rel}' for {resolved_target}."

        if action == "revoke":
            removed = await self.db.delete_folder_grant(
                self.task_run_id, owner_id, resolved_target, norm_rel
            )
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="folder_access_updated",
                    source_id=owner_id,
                    summary=f"{owner_name} revoked '{norm_rel}' access for {resolved_target}.",
                    payload={"owner_agent_id": owner_id, "target_id": resolved_target},
                )
            )
            return f"Revoked {removed} grant(s) on '{norm_rel}' for {resolved_target}."

        return f"Unsupported share_folder action: {action}"

    async def _resolve_share_target(self, target_agent: str) -> str | None:
        token = target_agent.strip()
        if token == "*":
            return "*"
        if token.startswith("group:"):
            suffix = token.split(":", 1)[1].strip()
            groups = await self.db.list_groups(self.task_run_id)
            for grp in groups:
                if grp.group_id == suffix or grp.name.lower() == suffix.lower():
                    return f"group:{grp.group_id}"
            return token
        peer = await self.resolve_instance(token)
        return peer.instance_id if peer is not None else None

    async def handle_access_shared_folder(
        self,
        *,
        caller: AgentInstance,
        owner_agent: str,
        folder_path: str,
        action: str,
        file_path: str = ".",
        content: str = "",
        target: str = "",
        replacement: str = "",
    ) -> str:
        """Read or write inside another agent's workspace folder governed by ACL grants."""
        owner = await self.resolve_instance(owner_agent)
        if owner is None:
            return f"Unknown owner agent: {owner_agent}"
        owner_ws = self._workspaces.get(owner.instance_id) or Path(owner.workspace_path).resolve()
        if not owner_ws.exists():
            return f"Owner workspace no longer exists for {owner.display_name}."

        grants = await self.db.list_folder_grants(self.task_run_id)
        allowed_targets = {caller.instance_id, "*"}
        if caller.group_id:
            allowed_targets.add(f"group:{caller.group_id}")

        norm_folder = folder_path.strip().strip("/") or "."
        matched: FolderAccessGrant | None = None
        for grant in grants:
            if grant.owner_agent_id != owner.instance_id:
                continue
            if grant.target_id not in allowed_targets:
                continue
            if self._folder_covers(grant.rel_path, norm_folder) and (
                matched is None or grant.permission == "write"
            ):
                matched = grant

        if matched is None and caller.access_tier != "privileged":
            raise WorkspaceViolationError(
                f"Access denied: {caller.display_name} has no grant on "
                f"{owner.display_name}:{norm_folder}."
            )

        is_write = action in {"write_file", "edit_file", "create_dir"}
        if is_write:
            if caller.access_tier == "restricted":
                raise WorkspaceViolationError(
                    "Access denied: restricted agents cannot write to shared folders."
                )
            if caller.access_tier != "privileged" and (
                matched is None or matched.permission != "write"
            ):
                raise WorkspaceViolationError(
                    f"Write denied on {owner.display_name}:{norm_folder} (read-only grant)."
                )

        owner_exec = self._executors.get(owner.instance_id) or ToolExecutor(owner_ws)
        scoped_rel = (
            file_path
            if norm_folder == "."
            else (
                norm_folder
                if file_path in ("", ".")
                else f"{norm_folder}/{file_path.lstrip('/')}"
            )
        )

        if action == "list_dir":
            return owner_exec.list_dir(scoped_rel)
        if action == "read_file":
            return owner_exec.read_file(scoped_rel)
        if action == "create_dir":
            return owner_exec.create_dir(scoped_rel)
        if action == "write_file":
            res = owner_exec.write_file(scoped_rel, content)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="workspace_updated",
                    source_id=caller.instance_id,
                    summary=f"{caller.display_name} wrote shared '{scoped_rel}'.",
                    payload={"owner_agent_id": owner.instance_id, "rel_path": scoped_rel},
                )
            )
            return res
        if action == "edit_file":
            res = owner_exec.edit_file(scoped_rel, target, replacement)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="workspace_updated",
                    source_id=caller.instance_id,
                    summary=f"{caller.display_name} edited shared '{scoped_rel}'.",
                    payload={"owner_agent_id": owner.instance_id, "rel_path": scoped_rel},
                )
            )
            return res
        return f"Unsupported access_shared_folder action: {action}"

    @staticmethod
    def _folder_covers(granted_rel: str, requested_rel: str) -> bool:
        g = granted_rel.strip().strip("/") or "."
        r = requested_rel.strip().strip("/") or "."
        if g == ".":
            return True
        return r == g or r.startswith(f"{g}/")

    async def handle_organize_collective(
        self,
        *,
        actor_id: str,
        actor_name: str,
        actor_tier: AccessTier = "contributor",
        is_coordinator: bool = False,
        action: str,
        group_name: str | None = None,
        group_id: str | None = None,
        category: str | None = None,
        topology: GroupTopology | None = None,
        target_agent: str | None = None,
        access_tier: AccessTier | None = None,
        role_label: str | None = None,
    ) -> str:
        """Create/join groups, set topology/category, adjust access tiers, or assign roles."""
        groups = await self.db.list_groups(self.task_run_id)
        instances = await self._list_all_instances()

        if action == "list_team":
            lines = ["Groups:"]
            for grp in groups:
                lines.append(
                    f"- {grp.name} ({grp.group_id}) [{grp.category}] "
                    f"topology={grp.topology} members={grp.member_instance_ids}"
                )
            lines.append("Agents:")
            for inst in instances:
                lines.append(
                    f"- {inst.display_name} ({inst.instance_id}) cat={inst.category} "
                    f"tier={inst.access_tier} role={inst.role_label or '-'} group={inst.group_id}"
                )
            return "\n".join(lines)

        if actor_tier == "restricted" and not is_coordinator:
            return f"Restricted agents cannot run collective action '{action}'."

        target_inst = (
            await self.resolve_instance(target_agent)
            if target_agent
            else self._instances.get(actor_id)
        )

        if action == "create_group":
            name = (group_name or category or "Collective Team").strip()
            cat = (category or (target_inst.category if target_inst else "general")).strip()
            topo: GroupTopology = topology or "parallel_swarm"
            members = [target_inst.instance_id] if target_inst is not None else []
            grp = AgentGroup(
                task_run_id=self.task_run_id,
                name=name,
                category=cat,
                topology=topo,
                member_instance_ids=members,
            )
            await self.db.upsert_group(grp)
            if target_inst is not None:
                await self._move_instance_to_group(target_inst, grp, groups)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="group_updated",
                    source_id=actor_id,
                    summary=f"{actor_name} created group '{grp.name}' ({grp.topology}).",
                    payload=grp.model_dump(mode="json"),
                )
            )
            return f"Created group {grp.name} ({grp.group_id}) topology={grp.topology}"

        if action == "join_group":
            grp = self._find_group(groups, group_id=group_id, group_name=group_name)
            if grp is None or target_inst is None:
                return "Group or target agent not found."
            await self._move_instance_to_group(target_inst, grp, groups)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="group_updated",
                    source_id=actor_id,
                    summary=f"{target_inst.display_name} joined group '{grp.name}'.",
                    payload=grp.model_dump(mode="json"),
                )
            )
            return f"Moved {target_inst.display_name} into group {grp.name}."

        if action == "set_topology":
            grp = self._find_group(
                groups,
                group_id=group_id or (target_inst.group_id if target_inst else None),
                group_name=group_name,
            )
            if grp is None or topology is None:
                return "Specify an existing group and valid topology."
            grp.topology = topology
            await self.db.upsert_group(grp)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="group_updated",
                    source_id=actor_id,
                    summary=f"{actor_name} set '{grp.name}' topology -> {topology}.",
                    payload=grp.model_dump(mode="json"),
                )
            )
            return f"Updated {grp.name} topology -> {topology}"

        if action == "categorize":
            if target_inst is None or not category:
                return "Specify target_agent and category."
            target_inst.category = category.strip()
            await self.db.upsert_instance(target_inst)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="group_updated",
                    source_id=actor_id,
                    summary=f"{target_inst.display_name} categorized as '{target_inst.category}'.",
                    payload={"instance_id": target_inst.instance_id, "category": category},
                )
            )
            return f"Categorized {target_inst.display_name} -> {target_inst.category}"

        if action == "set_access_tier":
            if target_inst is None or access_tier is None:
                return "Specify target_agent and access_tier."
            if not is_coordinator:
                actor_rank = ACCESS_TIER_RANK[actor_tier]
                wanted_rank = ACCESS_TIER_RANK[access_tier]
                if actor_tier == "contributor" and target_inst.instance_id != actor_id:
                    return "Contributors cannot alter another agent's access tier."
                if wanted_rank > actor_rank:
                    return f"Tier '{actor_tier}' cannot escalate to '{access_tier}'."
                if access_tier == "privileged" and actor_tier != "privileged":
                    return "Only Orriven coordinator or privileged leads can grant privileged tier."
            target_inst.access_tier = access_tier
            await self.db.upsert_instance(target_inst)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="tier_updated",
                    source_id=actor_id,
                    summary=f"{target_inst.display_name} access tier -> {access_tier}.",
                    payload={"instance_id": target_inst.instance_id, "access_tier": access_tier},
                )
            )
            return f"Set {target_inst.display_name} access_tier={access_tier}"

        if action == "assign_role":
            if target_inst is None or not role_label:
                return "Specify target_agent and role_label."
            target_inst.role_label = role_label.strip()
            if category:
                target_inst.category = category.strip()
            await self.db.upsert_instance(target_inst)
            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="tier_updated",
                    source_id=actor_id,
                    summary=f"{target_inst.display_name} role -> '{target_inst.role_label}'.",
                    payload={
                        "instance_id": target_inst.instance_id,
                        "role_label": target_inst.role_label,
                        "category": target_inst.category,
                    },
                )
            )
            return f"Assigned role '{target_inst.role_label}' to {target_inst.display_name}"

        return f"Unsupported organize_collective action: {action}"

    async def _move_instance_to_group(
        self,
        instance: AgentInstance,
        target_group: AgentGroup,
        all_groups: list[AgentGroup],
    ) -> None:
        for grp in all_groups:
            if (
                grp.group_id != target_group.group_id
                and instance.instance_id in grp.member_instance_ids
            ):
                grp.member_instance_ids = [
                    mid for mid in grp.member_instance_ids if mid != instance.instance_id
                ]
                await self.db.upsert_group(grp)
        if instance.instance_id not in target_group.member_instance_ids:
            target_group.member_instance_ids.append(instance.instance_id)
            await self.db.upsert_group(target_group)
        instance.group_id = target_group.group_id
        await self.db.upsert_instance(instance)

    @staticmethod
    def _find_group(
        groups: list[AgentGroup], *, group_id: str | None = None, group_name: str | None = None
    ) -> AgentGroup | None:
        for grp in groups:
            if group_id and grp.group_id == group_id:
                return grp
            if group_name and grp.name.lower() == group_name.strip().lower():
                return grp
        return None

    async def handle_divide_role(
        self,
        *,
        actor: AgentInstance,
        parent_node_id: str,
        subtasks: list[dict[str, Any]],
    ) -> tuple[str, list[TaskNode]]:
        """Split an agent's role into downstream specialized TaskNodes persisted in DB."""
        if actor.access_tier == "restricted":
            return "Restricted agents cannot spawn or divide role subtasks.", []
        if not subtasks:
            return "Provide at least one subtask to divide_role.", []

        capped = subtasks[:4]
        created: list[TaskNode] = []
        groups = await self.db.list_groups(self.task_run_id)
        by_cat = {g.category.lower(): g for g in groups}

        for item in capped:
            title = str(item.get("title") or "Subtask").strip()
            category = str(item.get("category") or actor.category).strip()
            description = str(item.get("description") or title).strip()
            role_label = str(item.get("role_label") or "").strip()
            expected = [str(x) for x in item.get("expected_artifacts", [])]
            if role_label:
                description = f"[Role: {role_label}] {description}"

            grp = by_cat.get(category.lower())
            if grp is None:
                grp = AgentGroup(
                    task_run_id=self.task_run_id,
                    name=f"{category.title()} Pod",
                    category=category,
                    topology="parallel_swarm",
                    member_instance_ids=[],
                )
                await self.db.upsert_group(grp)
                by_cat[category.lower()] = grp

            child = TaskNode(
                task_run_id=self.task_run_id,
                title=title,
                category=category,
                description=description,
                depends_on=[parent_node_id],
                expected_artifacts=expected,
                assigned_group_id=grp.group_id,
                status="pending",
            )
            await self.db.upsert_task_node(child)
            created.append(child)
            self.created_nodes.append(child)

            await self.event_bus.publish(
                OrrivenEvent(
                    task_run_id=self.task_run_id,
                    event_type="task_node_created",
                    source_id=actor.instance_id,
                    summary=(
                        f"{actor.display_name} divided role -> "
                        f"'{child.title}' ({child.category})."
                    ),
                    payload={
                        "node_id": child.node_id,
                        "parent_node_id": parent_node_id,
                        "category": child.category,
                        "assigned_group_id": grp.group_id,
                    },
                )
            )

        if self.comms is not None:
            titles = ", ".join(c.title for c in created)
            await self.comms.send(
                task_run_id=self.task_run_id,
                sender_id=actor.instance_id,
                recipient_id="orriven",
                sender_name=actor.display_name,
                recipient_name="Orriven",
                kind="broadcast_decision",
                summary=f"Divided role into {len(created)} subtasks",
                body=f"{actor.display_name} spawned {len(created)} subtasks: {titles}",
            )

        return (
            f"Divided role into {len(created)} child TaskNode(s) scheduled after {parent_node_id}.",
            created,
        )
