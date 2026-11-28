"""Tests for workspace path-jail enforcement and Bayesian rating logic."""

from __future__ import annotations

from pathlib import Path

import pytest

from orriven.agents.models import compute_bayesian_rating
from orriven.workspace.models import PathJail, WorkspaceViolationError


def test_path_jail_blocks_escapes(tmp_path: Path) -> None:
    workspace = tmp_path / "worktree"
    workspace.mkdir()
    jail = PathJail(workspace)

    safe_file = jail.resolve_path("src/app.py")
    assert safe_file == (workspace / "src" / "app.py").resolve()

    with pytest.raises(WorkspaceViolationError):
        jail.resolve_path("../outside.txt")

    with pytest.raises(WorkspaceViolationError):
        jail.resolve_path(tmp_path / "sibling_secret.txt")


def test_bayesian_rating_shrinks_low_sample_scores() -> None:
    single_lucky = compute_bayesian_rating(total_score=1.0, runs_count=1)
    proven_strong = compute_bayesian_rating(total_score=9.0, runs_count=10)
    assert single_lucky < proven_strong
    assert 0.65 < single_lucky < 0.70

