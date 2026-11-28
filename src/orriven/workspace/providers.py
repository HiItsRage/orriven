"""Hybrid workspace isolation providers (Git worktrees and Staging snapshots)."""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import shutil
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Literal

from orriven.core.models import new_id
from orriven.core.proc import run_subprocess
from orriven.workspace.models import ChangeProposal, FileDelta, PathJail

IGNORED_DIRS = {".orriven", ".git", ".venv", "__pycache__", "node_modules", ".pytest_cache"}


def _iter_project_files(root: Path) -> list[Path]:
    """Yield all regular files under root excluding control and cache directories."""
    results: list[Path] = []
    if not root.exists():
        return results
    for item in root.rglob("*"):
        if not item.is_file():
            continue
        rel_parts = item.relative_to(root).parts
        if any(part in IGNORED_DIRS for part in rel_parts):
            continue
        results.append(item)
    return sorted(results)


def _sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65_536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _snapshot_manifest(root: Path) -> dict[str, str]:
    """Return mapping of relative POSIX path -> SHA-256 digest."""
    manifest: dict[str, str] = {}
    for file_path in _iter_project_files(root):
        rel = file_path.relative_to(root).as_posix()
        manifest[rel] = _sha256_file(file_path)
    return manifest


def _manifest_revision(manifest: dict[str, str]) -> str:
    """Compute deterministic revision hash for a manifest dictionary."""
    encoded = json.dumps(manifest, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:12]


def _unified_file_diff(rel_path: str, old_path: Path | None, new_path: Path | None) -> str:
    """Compute readable unified diff for text files, handling binary gracefully."""
    try:
        old_lines = (
            old_path.read_text(encoding="utf-8").splitlines(keepends=True)
            if old_path and old_path.is_file()
            else []
        )
        new_lines = (
            new_path.read_text(encoding="utf-8").splitlines(keepends=True)
            if new_path and new_path.is_file()
            else []
        )
    except UnicodeDecodeError:
        return f"Binary file {rel_path} changed\n"

    return "".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
        )
    )


async def _run_git(cwd: Path, *args: str) -> tuple[int, str, str]:
    """Execute a git subprocess and return (exit_code, stdout, stderr)."""
    res = await run_subprocess(["git", *args], cwd=cwd)
    return (
        res.returncode,
        res.stdout.decode("utf-8", errors="replace").strip(),
        res.stderr.decode("utf-8", errors="replace").strip(),
    )


class WorkspaceProvider(ABC):
    """Abstract interface for isolated agent workspaces and Pull/Push proposals."""

    def __init__(self, project_root: Path, task_run_id: str) -> None:
        self.project_root = project_root.resolve()
        self.task_run_id = task_run_id
        self.control_dir = self.project_root / ".orriven"

    @abstractmethod
    async def prepare_run(self) -> str:
        """Initialize run-level integration state and return base revision ID."""

    @abstractmethod
    async def create_agent_workspace(self, agent_id: str) -> Path:
        """Create an isolated workspace directory for one AgentInstance."""

    @abstractmethod
    async def pull_latest(self, agent_id: str, agent_workspace: Path) -> str:
        """Sync latest merged project changes into the agent's workspace."""

    @abstractmethod
    async def build_proposal(
        self,
        *,
        agent_id: str,
        agent_workspace: Path,
        task_node_id: str,
        summary: str,
        verification_claims: list[str],
    ) -> ChangeProposal | None:
        """Generate a ChangeProposal from workspace edits, or None if no files changed."""

    @abstractmethod
    async def merge_proposal(
        self, proposal: ChangeProposal, agent_workspace: Path
    ) -> ChangeProposal:
        """Validate and integrate a ChangeProposal into the project integration target."""

    @abstractmethod
    async def cleanup_agent_workspace(self, agent_id: str, agent_workspace: Path) -> None:
        """Release temporary worktree or staging directory for a finished agent."""


class SnapshotWorkspaceProvider(WorkspaceProvider):
    """Content-addressed staging folder provider for non-Git/general projects."""

    def __init__(self, project_root: Path, task_run_id: str) -> None:
        super().__init__(project_root, task_run_id)
        self.staging_root = self.control_dir / "staging" / task_run_id
        self._merge_lock = asyncio.Lock()

    def _create_agent_workspace_sync(self, agent_id: str) -> Path:
        ws_dir = self.staging_root / agent_id
        if ws_dir.exists():
            shutil.rmtree(ws_dir)
        ws_dir.mkdir(parents=True, exist_ok=True)

        manifest: dict[str, str] = {}
        for src in _iter_project_files(self.project_root):
            rel = src.relative_to(self.project_root)
            dest = ws_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            manifest[rel.as_posix()] = _sha256_file(src)

        self._write_base_manifest(agent_id, manifest)
        return ws_dir

    def _pull_latest_sync(self, agent_id: str, agent_workspace: Path) -> str:
        base_manifest = self._read_base_manifest(agent_id)
        current_agent = _snapshot_manifest(agent_workspace)
        current_root = _snapshot_manifest(self.project_root)

        for rel, root_hash in current_root.items():
            agent_hash = current_agent.get(rel)
            base_hash = base_manifest.get(rel)
            # Only pull files the agent has not independently edited
            if agent_hash == base_hash and root_hash != agent_hash:
                src = self.project_root / rel
                dst = agent_workspace / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                base_manifest[rel] = root_hash

        self._write_base_manifest(agent_id, base_manifest)
        return _manifest_revision(current_root)

    def _build_proposal_sync(
        self,
        *,
        agent_id: str,
        agent_workspace: Path,
        task_node_id: str,
        summary: str,
        verification_claims: list[str],
    ) -> ChangeProposal | None:
        base_manifest = self._read_base_manifest(agent_id)
        agent_manifest = _snapshot_manifest(agent_workspace)

        deltas: list[FileDelta] = []
        diffs: list[str] = []

        all_paths = sorted(set(base_manifest) | set(agent_manifest))
        for rel in all_paths:
            old_hash = base_manifest.get(rel)
            new_hash = agent_manifest.get(rel)
            if old_hash == new_hash:
                continue

            root_file = self.project_root / rel
            agent_file = agent_workspace / rel
            if old_hash is None:
                change_type: Literal["add", "modify", "delete", "rename"] = "add"
                diff_txt = _unified_file_diff(rel, None, agent_file)
            elif new_hash is None:
                change_type = "delete"
                diff_txt = _unified_file_diff(rel, root_file, None)
            else:
                change_type = "modify"
                diff_txt = _unified_file_diff(rel, root_file, agent_file)

            additions = sum(
                1
                for line in diff_txt.splitlines()
                if line.startswith("+") and not line.startswith("+++")
            )
            deletions = sum(
                1
                for line in diff_txt.splitlines()
                if line.startswith("-") and not line.startswith("---")
            )
            deltas.append(
                FileDelta(
                    path=rel,
                    change_type=change_type,
                    additions=additions,
                    deletions=deletions,
                )
            )
            if diff_txt:
                diffs.append(diff_txt)

        if not deltas:
            return None

        return ChangeProposal(
            task_run_id=self.task_run_id,
            task_node_id=task_node_id,
            author_agent_id=agent_id,
            base_revision=_manifest_revision(base_manifest),
            summary=summary,
            files_changed=deltas,
            verification_claims=verification_claims,
            patch_text="\n".join(diffs),
            status="awaiting_review",
        )

    def _merge_proposal_sync(
        self, proposal: ChangeProposal, agent_workspace: Path
    ) -> ChangeProposal:
        base_manifest = self._read_base_manifest(proposal.author_agent_id)
        root_manifest = _snapshot_manifest(self.project_root)

        # Conflict check: verify none of the touched paths changed in root since base_revision
        conflicts: list[str] = []
        for delta in proposal.files_changed:
            if root_manifest.get(delta.path) != base_manifest.get(delta.path):
                conflicts.append(delta.path)

        if conflicts:
            proposal.status = "conflicted"
            proposal.reviewer_notes = f"Conflicting external edits on: {', '.join(conflicts)}"
            return proposal

        root_jail = PathJail(self.project_root)
        ws_jail = PathJail(agent_workspace)
        for delta in proposal.files_changed:
            target = root_jail.resolve_path(delta.path)
            if delta.change_type == "delete":
                if target.is_file():
                    target.unlink()
            else:
                src = ws_jail.resolve_path(delta.path)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)

        proposal.status = "merged"
        return proposal

    async def prepare_run(self) -> str:
        def _prep() -> str:
            self.staging_root.mkdir(parents=True, exist_ok=True)
            manifest = _snapshot_manifest(self.project_root)
            return _manifest_revision(manifest)

        return await asyncio.to_thread(_prep)

    async def create_agent_workspace(self, agent_id: str) -> Path:
        return await asyncio.to_thread(self._create_agent_workspace_sync, agent_id)

    async def pull_latest(self, agent_id: str, agent_workspace: Path) -> str:
        async with self._merge_lock:
            return await asyncio.to_thread(self._pull_latest_sync, agent_id, agent_workspace)

    async def build_proposal(
        self,
        *,
        agent_id: str,
        agent_workspace: Path,
        task_node_id: str,
        summary: str,
        verification_claims: list[str],
    ) -> ChangeProposal | None:
        return await asyncio.to_thread(
            self._build_proposal_sync,
            agent_id=agent_id,
            agent_workspace=agent_workspace,
            task_node_id=task_node_id,
            summary=summary,
            verification_claims=verification_claims,
        )

    async def merge_proposal(
        self, proposal: ChangeProposal, agent_workspace: Path
    ) -> ChangeProposal:
        async with self._merge_lock:
            return await asyncio.to_thread(self._merge_proposal_sync, proposal, agent_workspace)

    async def cleanup_agent_workspace(self, agent_id: str, agent_workspace: Path) -> None:
        def _cleanup() -> None:
            if agent_workspace.exists():
                shutil.rmtree(agent_workspace, ignore_errors=True)
            manifest_path = self._manifest_path(agent_id)
            if manifest_path.exists():
                manifest_path.unlink(missing_ok=True)

        await asyncio.to_thread(_cleanup)

    def _manifest_path(self, agent_id: str) -> Path:
        return self.staging_root / f"{agent_id}.base.json"

    def _write_base_manifest(self, agent_id: str, manifest: dict[str, str]) -> None:
        self._manifest_path(agent_id).write_text(
            json.dumps(manifest, sort_keys=True), encoding="utf-8"
        )

    def _read_base_manifest(self, agent_id: str) -> dict[str, str]:
        path = self._manifest_path(agent_id)
        if not path.is_file():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))


class GitWorkspaceProvider(WorkspaceProvider):
    """Detached Git worktree isolation provider (creates no local branches in repo)."""

    def __init__(self, project_root: Path, task_run_id: str) -> None:
        super().__init__(project_root, task_run_id)
        repo_digest = hashlib.sha256(str(self.project_root).encode("utf-8")).hexdigest()[:12]
        self.worktrees_root = (
            Path(tempfile.gettempdir()) / "orriven-worktrees" / repo_digest / task_run_id
        )
        self.integration_worktree = self.worktrees_root / "_integration"
        self.base_revision = ""
        self._repo_lock = asyncio.Lock()

    async def prepare_run(self) -> str:
        async with self._repo_lock:
            self.worktrees_root.mkdir(parents=True, exist_ok=True)
            code, head_sha, _ = await _run_git(self.project_root, "rev-parse", "--verify", "HEAD")
            if code != 0:
                # Ensure unborn repository has a valid commit to branch worktrees from
                await _run_git(self.project_root, "config", "user.name", "Orriven")
                await _run_git(self.project_root, "config", "user.email", "orriven@local")
                await _run_git(
                    self.project_root,
                    "commit",
                    "--allow-empty",
                    "-m",
                    "chore: initialize orriven base",
                )
                _, head_sha, _ = await _run_git(self.project_root, "rev-parse", "HEAD")

            self.base_revision = head_sha
            if not self.integration_worktree.exists():
                rc, _, err = await _run_git(
                    self.project_root,
                    "worktree",
                    "add",
                    "--detach",
                    str(self.integration_worktree),
                    head_sha,
                )
                if rc != 0:
                    raise RuntimeError(f"Failed creating integration worktree: {err}")
            await _run_git(self.integration_worktree, "config", "user.name", "Orriven")
            await _run_git(self.integration_worktree, "config", "user.email", "orriven@local")
            return head_sha

    async def create_agent_workspace(self, agent_id: str) -> Path:
        async with self._repo_lock:
            ws_dir = self.worktrees_root / agent_id
            if ws_dir.exists():
                await _run_git(self.project_root, "worktree", "remove", "--force", str(ws_dir))
            _, int_sha, _ = await _run_git(self.integration_worktree, "rev-parse", "HEAD")
            rc, _, err = await _run_git(
                self.project_root, "worktree", "add", "--detach", str(ws_dir), int_sha
            )
            if rc != 0:
                raise RuntimeError(f"Failed creating worktree for {agent_id}: {err}")
            await _run_git(ws_dir, "config", "user.name", "Orriven Agent")
            await _run_git(ws_dir, "config", "user.email", f"{agent_id}@orriven.local")
            return ws_dir

    async def pull_latest(self, agent_id: str, agent_workspace: Path) -> str:
        async with self._repo_lock:
            _, int_sha, _ = await _run_git(self.integration_worktree, "rev-parse", "HEAD")
            await _run_git(agent_workspace, "merge", "--no-edit", int_sha)
            _, sha, _ = await _run_git(agent_workspace, "rev-parse", "HEAD")
            return sha

    async def build_proposal(
        self,
        *,
        agent_id: str,
        agent_workspace: Path,
        task_node_id: str,
        summary: str,
        verification_claims: list[str],
    ) -> ChangeProposal | None:
        _, status_out, _ = await _run_git(agent_workspace, "status", "--porcelain")
        if status_out:
            await _run_git(agent_workspace, "add", "-A", "--", ".", ":!.orriven")
            await _run_git(agent_workspace, "commit", "-m", summary[:120] or f"work {agent_id}")

        _, integration_sha, _ = await _run_git(
            self.integration_worktree, "rev-parse", "HEAD"
        )
        _, numstat, _ = await _run_git(
            agent_workspace, "diff", "--numstat", f"{integration_sha}..HEAD"
        )
        if not numstat.strip():
            return None

        _, name_status, _ = await _run_git(
            agent_workspace, "diff", "--name-status", f"{integration_sha}..HEAD"
        )
        status_map: dict[str, Literal["add", "modify", "delete", "rename"]] = {}
        for line in name_status.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                code = parts[0][:1]
                mapped: Literal["add", "modify", "delete", "rename"] = (
                    "add"
                    if code == "A"
                    else "delete"
                    if code == "D"
                    else "rename"
                    if code == "R"
                    else "modify"
                )
                status_map[parts[-1]] = mapped

        deltas: list[FileDelta] = []
        for line in numstat.splitlines():
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            add_s, del_s, rel_path = parts
            deltas.append(
                FileDelta(
                    path=rel_path,
                    change_type=status_map.get(rel_path, "modify"),
                    additions=int(add_s) if add_s.isdigit() else 0,
                    deletions=int(del_s) if del_s.isdigit() else 0,
                )
            )

        _, patch_text, _ = await _run_git(
            agent_workspace, "diff", f"{integration_sha}..HEAD"
        )
        return ChangeProposal(
            task_run_id=self.task_run_id,
            task_node_id=task_node_id,
            author_agent_id=agent_id,
            base_revision=integration_sha,
            summary=summary,
            files_changed=deltas,
            verification_claims=verification_claims,
            patch_text=patch_text,
            status="awaiting_review",
        )

    async def merge_proposal(
        self, proposal: ChangeProposal, agent_workspace: Path
    ) -> ChangeProposal:
        async with self._repo_lock:
            _, agent_sha, _ = await _run_git(agent_workspace, "rev-parse", "HEAD")
            rc, _, err = await _run_git(
                self.integration_worktree,
                "merge",
                "--no-ff",
                "-m",
                f"Merge {proposal.proposal_id}: {proposal.summary[:80]}",
                agent_sha,
            )
            if rc != 0:
                await _run_git(self.integration_worktree, "merge", "--abort")
                proposal.status = "conflicted"
                proposal.reviewer_notes = err or "Git merge conflict detected."
                return proposal

            # Sync clean merged files into project_root when project_root has no local edits
            _, merged_sha, _ = await _run_git(self.integration_worktree, "rev-parse", "HEAD")
            _, dirty, _ = await _run_git(
                self.project_root, "status", "--porcelain", "--", ":!.orriven"
            )
            if not dirty:
                await _run_git(self.project_root, "merge", "--ff-only", merged_sha)
            proposal.status = "merged"
            return proposal

    async def cleanup_agent_workspace(self, agent_id: str, agent_workspace: Path) -> None:
        async with self._repo_lock:
            if agent_workspace.exists():
                await _run_git(
                    self.project_root, "worktree", "remove", "--force", str(agent_workspace)
                )

    async def cleanup_integration(self) -> None:
        """Clean up temporary detached integration worktree directory."""
        async with self._repo_lock:
            if self.integration_worktree.exists():
                await _run_git(
                    self.project_root,
                    "worktree",
                    "remove",
                    "--force",
                    str(self.integration_worktree),
                )
            await _run_git(self.project_root, "worktree", "prune")
            if self.worktrees_root.exists():
                await asyncio.to_thread(shutil.rmtree, self.worktrees_root, True)


class WorkspaceManager:
    """Factory creating the matching WorkspaceProvider for a project run."""

    @staticmethod
    def create(
        *,
        project_root: Path,
        task_run_id: str,
        mode: Literal["git", "snapshot"],
    ) -> WorkspaceProvider:
        if mode == "git":
            return GitWorkspaceProvider(project_root, task_run_id)
        return SnapshotWorkspaceProvider(project_root, task_run_id)


def make_proposal_id() -> str:
    """Helper exposed for proposal tests."""
    return new_id("prop")
