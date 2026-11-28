"""Integration tests for FastAPI /api/skills discovery, custom SKILL.md CRUD, and toggles."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from orriven.core.config import OrrivenSettings
from orriven.llm.router import LLMRouter
from orriven.server.app import create_app


def test_skills_rest_api_list_create_toggle_and_delete(tmp_path: Path) -> None:
    home = tmp_path / "home"
    proj = tmp_path / "workspace_proj"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "pyproject.toml").write_text(
        '[project]\ndependencies = ["fastapi", "pytest"]\n', encoding="utf-8"
    )
    (proj / "package.json").write_text(
        json.dumps({"scripts": {"build": "vite build"}, "dependencies": {"react": "^19.0.0"}}),
        encoding="utf-8",
    )

    cfg = OrrivenSettings(home_dir=home)
    app = create_app(cfg, llm_router=LLMRouter(cfg.llm), default_project_root=proj)

    with TestClient(app) as client:
        ses_id = client.post(
            "/api/sessions",
            json={"title": "Skills Test", "source_type": "local", "local_path": str(proj)},
        ).json()["session_id"]

        listed = client.get("/api/skills", params={"session_id": ses_id})
        assert listed.status_code == 200
        body = listed.json()
        skill_ids = {s["skill_id"] for s in body["skills"]}
        assert "software-engineering" in skill_ids
        assert "game-development" in skill_ids
        assert "deep-research-rigor" in skill_ids
        assert "python" in body["stack"]["detected_stacks"]
        assert "fastapi" in body["stack"]["detected_stacks"]
        assert "react" in body["stack"]["detected_stacks"]

        # Create workspace-scoped custom skill (writes .orriven/skills/<id>/SKILL.md)
        created = client.post(
            "/api/skills",
            json={
                "skill_id": "godot-rpg-craft",
                "name": "Godot RPG Craft",
                "description": "State-machine combat, ink dialogue, and deterministic saves.",
                "domains": ["games"],
                "categories": ["gameplay_systems"],
                "tags": ["godot", "rpg"],
                "craft_principles": ["Separate stats resource files from scene nodes."],
                "anti_slop_rules": ["Never hardcode dialogue trees inside physics scripts."],
                "verification_checklist": ["Verify save/load round-trip on player stats."],
                "body": "### Combat System\nUse Resource-backed hitboxes.",
                "scope": "workspace",
                "session_id": ses_id,
            },
        )
        assert created.status_code == 200
        assert created.json()["source"] == "workspace"
        assert (proj / ".orriven" / "skills" / "godot-rpg-craft" / "SKILL.md").is_file()

        # Toggle enabled state via PATCH
        disabled = client.patch(
            "/api/skills/godot-rpg-craft",
            json={"enabled": False, "session_id": ses_id},
        )
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False

        reenabled = client.patch(
            "/api/skills/godot-rpg-craft",
            json={"enabled": True, "session_id": ses_id},
        )
        assert reenabled.status_code == 200
        assert reenabled.json()["enabled"] is True

        # Built-in skills cannot be deleted cleanly (400), while custom skills can
        assert (
            client.delete(
                "/api/skills/software-engineering", params={"session_id": ses_id}
            ).status_code
            == 400
        )
        deleted = client.delete(
            "/api/skills/godot-rpg-craft", params={"session_id": ses_id}
        )
        assert deleted.status_code == 200
        assert not (proj / ".orriven" / "skills" / "godot-rpg-craft" / "SKILL.md").exists()
