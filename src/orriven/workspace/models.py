"""Workspace isolation models, ChangeProposal schema, and path-jail containment."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from orriven.core.models import new_id, utc_now

ProposalStatus = Literal[
    "pending_checks",
    "awaiting_review",
    "changes_requested",
    "approved",
    "merged",
    "reverted",
    "rejected",
    "conflicted",
]


class WorkspaceViolationError(PermissionError):
    """Raised when an agent attempts a file operation outside its assigned jail."""


class PathJail:
    """Enforces strict canonical containment inside an isolated workspace root."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def resolve_path(self, relative_or_nested: str | Path) -> Path:
        """Resolve a candidate path and assert it remains inside the jail root."""
        raw = Path(relative_or_nested)
        candidate = (self.root / raw).resolve() if not raw.is_absolute() else raw.resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise WorkspaceViolationError(
                f"Access denied outside workspace root {self.root}: {relative_or_nested}"
            ) from exc
        return candidate


class FileDelta(BaseModel):
    """Single modified file summary inside a ChangeProposal."""

    path: str
    change_type: Literal["add", "modify", "delete", "rename"]
    additions: int = 0
    deletions: int = 0


class ChangeProposal(BaseModel):
    """Unified Pull/Push request submitted by an agent for integration review."""

    proposal_id: str = Field(default_factory=lambda: new_id("prop"))
    task_run_id: str
    task_node_id: str
    author_agent_id: str
    target_scope: Literal["project_integration", "group_shared"] = "project_integration"
    base_revision: str
    summary: str
    files_changed: list[FileDelta] = Field(default_factory=list)
    verification_claims: list[str] = Field(default_factory=list)
    patch_text: str = ""
    status: ProposalStatus = "pending_checks"
    reviewer_notes: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

