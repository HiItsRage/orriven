"""Integration tests for Git and Snapshot workspace isolation and pull/push merges."""

from __future__ import annotations

import asyncio
from pathlib import Path

from orriven.workspace.providers import GitWorkspaceProvider, SnapshotWorkspaceProvider


async def test_snapshot_workspace_pull_push_and_conflict(tmp_path: Path) -> None:
    proj = tmp_path / "novel"
    proj.mkdir()
    (proj / "chapter1.md").write_text("Line 1\n", encoding="utf-8")

    provider = SnapshotWorkspaceProvider(proj, "run_snap_1")
    await provider.prepare_run()

    ws_a = await provider.create_agent_workspace("agent_a")
    ws_b = await provider.create_agent_workspace("agent_b")

    # Agent A updates chapter1.md and adds outline.md
    (ws_a / "chapter1.md").write_text("Line 1\nLine 2 by A\n", encoding="utf-8")
    (ws_a / "outline.md").write_text("# Outline\n", encoding="utf-8")

    prop_a = await provider.build_proposal(
        agent_id="agent_a",
        agent_workspace=ws_a,
        task_node_id="node_1",
        summary="Expand chapter 1 and add outline",
        verification_claims=["checked continuity"],
    )
    assert prop_a is not None
    assert len(prop_a.files_changed) == 2
    assert "Line 2 by A" in prop_a.patch_text

    merged_a = await provider.merge_proposal(prop_a, ws_a)
    assert merged_a.status == "merged"
    assert (proj / "outline.md").is_file()
    assert "Line 2 by A" in (proj / "chapter1.md").read_text(encoding="utf-8")

    # Agent B edits the same chapter1.md without pulling A's merge -> conflict detected
    (ws_b / "chapter1.md").write_text("Line 1\nLine 2 by B\n", encoding="utf-8")
    prop_b = await provider.build_proposal(
        agent_id="agent_b",
        agent_workspace=ws_b,
        task_node_id="node_2",
        summary="Edit chapter 1 concurrently",
        verification_claims=[],
    )
    assert prop_b is not None
    merged_b = await provider.merge_proposal(prop_b, ws_b)
    assert merged_b.status == "conflicted"

    await provider.cleanup_agent_workspace("agent_a", ws_a)
    await provider.cleanup_agent_workspace("agent_b", ws_b)


async def test_git_workspace_worktree_branch_and_merge(tmp_path: Path) -> None:
    repo = tmp_path / "git_proj"
    repo.mkdir()
    proc = await asyncio.create_subprocess_exec("git", "init", cwd=str(repo))
    await proc.communicate()

    provider = GitWorkspaceProvider(repo, "run_git_1")
    await provider.prepare_run()

    ws = await provider.create_agent_workspace("agent_git_1")
    (ws / "app.py").write_text("def greet() -> str:\n    return 'hi'\n", encoding="utf-8")

    prop = await provider.build_proposal(
        agent_id="agent_git_1",
        agent_workspace=ws,
        task_node_id="node_git",
        summary="Add greet function",
        verification_claims=["syntax ok"],
    )
    assert prop is not None
    assert any(d.path == "app.py" and d.change_type == "add" for d in prop.files_changed)

    # Verify zero local branches or worktree subdirs inside repo were created even mid-run
    assert not (repo / ".orriven" / "worktrees").exists()
    mid_branch_proc = await asyncio.create_subprocess_exec(
        "git",
        "branch",
        "--list",
        "orriven/*",
        cwd=str(repo),
        stdout=asyncio.subprocess.PIPE,
    )
    mid_out, _ = await mid_branch_proc.communicate()
    assert mid_out.decode("utf-8", errors="replace").strip() == ""

    merged = await provider.merge_proposal(prop, ws)
    assert merged.status == "merged"
    assert (repo / "app.py").is_file()

    await provider.cleanup_agent_workspace("agent_git_1", ws)
    await provider.cleanup_integration()

    # Verify worktrees directory is also completely cleaned up
    assert not provider.worktrees_root.exists()

