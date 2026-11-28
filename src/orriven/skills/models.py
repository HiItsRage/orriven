"""Data schemas for Orriven domain skills and stack auto-detection."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SkillSource = Literal["builtin", "user", "workspace"]


class SkillSpec(BaseModel):
    """Structured craft, anti-slop, and verification specification for a discipline."""

    skill_id: str
    name: str
    description: str
    domains: list[str] = Field(default_factory=lambda: ["general"])
    categories: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    priority: int = 50
    source: SkillSource = "builtin"
    enabled: bool = True
    planner_guidance: list[str] = Field(default_factory=list)
    craft_principles: list[str] = Field(default_factory=list)
    anti_slop_rules: list[str] = Field(default_factory=list)
    verification_checklist: list[str] = Field(default_factory=list)
    body: str = ""
    file_path: str | None = None


class WorkspaceStackProfile(BaseModel):
    """Lightweight technology and verification stack detected in a workspace."""

    detected_stacks: list[str] = Field(default_factory=list)
    detected_tags: list[str] = Field(default_factory=list)
    verification_hints: list[str] = Field(default_factory=list)
    sample_files: list[str] = Field(default_factory=list)


class SkillMatch(BaseModel):
    """Ranked skill resolved for a specific goal, domain, category, and repo stack."""

    skill: SkillSpec
    score: float
    matched_reasons: list[str] = Field(default_factory=list)
