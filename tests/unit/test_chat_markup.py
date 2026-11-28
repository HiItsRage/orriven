"""Tests for rich CLI chat markup rendering and session file preview API."""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from rich.console import Console

from orriven.cli.markup import render_chat_markup
from orriven.cli.tui import OrrivenTUI
from orriven.core.config import LLMSettings, OrrivenSettings
from orriven.llm.router import LLMResponse, LLMRouter
from orriven.server.app import create_app


def test_render_chat_markup_handles_mixed_markdown_html_tables_menus_and_links(
    tmp_path: Path,
) -> None:
    sample = "\n".join(
        [
            "# Architecture Report",
            "",
            'Status: <span style="color: #2ec4b6; font-size: 18px">Healthy</span> '
            '& <font color="orange">Warm</font> with **bold**, *italic*, ~~old~~.',
            "",
            "See [notes.md](notes.md#L2-L4) for details.",
            "",
            "> [!WARNING]",
            "> Verify sandbox permissions before running.",
            "",
            "<table><tr><th>Module</th><th>State</th></tr>"
            "<tr><td>CLI</td><td>Ready</td></tr></table>",
            "",
            "<details><summary>Menu Options</summary>",
            "",
            "- Item A",
            "- Item B",
            "</details>",
        ]
    )
    renderables = render_chat_markup(sample, project_root=tmp_path)
    buf = StringIO()
    console = Console(file=buf, width=100, force_terminal=True)
    for item in renderables:
        console.print(item)
    rendered = buf.getvalue()
    assert "Architecture Report" in rendered
    assert "Healthy" in rendered
    assert "notes.md" in rendered
    assert "Warning" in rendered
    assert "Module" in rendered
    assert "Menu Options" in rendered


async def test_tui_renders_complex_markup_and_file_api_prevents_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / ".orriven_mk"
    proj = tmp_path / "markup_proj"
    proj.mkdir()
    target = proj / "sample.py"
    target.write_text("line1 = 1\nline2 = 'hello'\nline3 = 3\n", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("top secret", encoding="utf-8")

    monkeypatch.setenv("ORRIVEN_HOME", str(home_dir))
    monkeypatch.setenv("ORRIVEN_HOME_DIR", str(home_dir))

    # 1. Verify TUI renders mixed markup/colors/menus safely without MarkupError
    async def dummy_transport(
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        return LLMResponse(model=model, tier="architect", content="ok")

    app_tui = OrrivenTUI(
        project_root=proj,
        skip_auto_onboarding=True,
        llm_router=LLMRouter(LLMSettings(), transport=dummy_transport),
    )
    async with app_tui.run_test(size=(120, 38)) as pilot:
        await pilot.pause(0.05)
        app_tui._write_orriven_reply(
            '## Summary\n<span style="color: cyan">OK</span> & [sample.py](sample.py#L2)'
        )
        await pilot.pause(0.05)

    # 2. Verify /api/sessions/{id}/file serves workspace slices & blocks path escapes
    settings = OrrivenSettings(home_dir=home_dir)
    fastapi_app = create_app(
        settings=settings, web_dist_dir=tmp_path / "no_dist", default_project_root=proj
    )
    with TestClient(fastapi_app) as client:
        ses = client.post(
            "/api/sessions",
            json={"title": "Files", "source_type": "local", "project_root": str(proj)},
        ).json()
        sid = ses["session_id"]

        ok = client.get(
            f"/api/sessions/{sid}/file",
            params={"path": f"{target.as_uri()}#L2"},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["path"] == "sample.py"
        assert body["start_line"] == 2
        assert any("hello" in row["text"] for row in body["lines"])

        blocked = client.get(
            f"/api/sessions/{sid}/file",
            params={"path": "../secret.txt"},
        )
        assert blocked.status_code == 403

        # 3. Verify project file browser list, full read, save edit, mkdir, and traversal blocks
        (proj / "README.md").write_text("# Hello\n**Bold** text", encoding="utf-8")
        (proj / "docs").mkdir()
        (proj / "docs" / "notes.md").write_text("## Notes", encoding="utf-8")

        root_ls = client.get(f"/api/sessions/{sid}/files")
        assert root_ls.status_code == 200
        names = {e["name"]: e["kind"] for e in root_ls.json()["entries"]}
        assert names["docs"] == "dir"
        assert names["README.md"] == "file"

        search_ls = client.get(f"/api/sessions/{sid}/files", params={"q": "notes"})
        assert search_ls.status_code == 200
        assert [e["path"] for e in search_ls.json()["entries"]] == ["docs/notes.md"]

        full_read = client.get(
            f"/api/sessions/{sid}/file",
            params={"path": "README.md", "full": "true"},
        )
        assert full_read.status_code == 200
        assert full_read.json()["content"] == "# Hello\n**Bold** text"

        save_res = client.put(
            f"/api/sessions/{sid}/file",
            json={"path": "docs/new_guide.md", "content": "# Guide\nUpdated line"},
        )
        assert save_res.status_code == 200
        saved_text = (proj / "docs" / "new_guide.md").read_bytes().decode("utf-8")
        assert saved_text == "# Guide\nUpdated line"

        esc_write = client.put(
            f"/api/sessions/{sid}/file",
            json={"path": "../escape.md", "content": "nope"},
        )
        assert esc_write.status_code == 403

        mk_res = client.post(f"/api/sessions/{sid}/mkdir", json={"path": "docs/sub"})
        assert mk_res.status_code == 200
        assert (proj / "docs" / "sub").is_dir()
