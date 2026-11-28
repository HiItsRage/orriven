"""Curated domain skills, workspace stack detection, and SKILL.md registry."""

from __future__ import annotations

from orriven.skills.catalog import BUILTIN_SKILLS
from orriven.skills.models import (
    SkillMatch,
    SkillSource,
    SkillSpec,
    WorkspaceStackProfile,
)
from orriven.skills.registry import (
    SkillRegistry,
    detect_workspace_stack,
    parse_skill_markdown,
    render_skill_markdown,
)

__all__ = [
    "BUILTIN_SKILLS",
    "SkillMatch",
    "SkillRegistry",
    "SkillSource",
    "SkillSpec",
    "WorkspaceStackProfile",
    "detect_workspace_stack",
    "parse_skill_markdown",
    "render_skill_markdown",
]
