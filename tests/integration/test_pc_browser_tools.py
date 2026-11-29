"""Integration tests for PC tools, default-browser Chromium CDP & Mozilla BiDi, and waves."""

from __future__ import annotations

import asyncio
import base64
import json
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest
import websockets

from orriven.agents.cognition import AgentRuntime
from orriven.agents.comms import Blackboard, CommsBus
from orriven.agents.models import AgentBlueprint, AgentInstance
from orriven.core.config import SandboxSettings
from orriven.core.events import EventBus
from orriven.core.models import NeuroControlSignal, TaskNode, TaskRun
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.tools import pc_browser
from orriven.tools import pc_desktop as pc_desktop_mod
from orriven.tools.pc_browser import (
    BrowserHub,
    BrowserInstall,
    PCTools,
    classify_browser_engine,
    detect_default_browser,
)
from orriven.tools.pc_desktop import DesktopTools, DesktopWindow, encode_png_rgb


def _to_bidi_remote(val: Any) -> dict[str, Any]:
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "boolean", "value": val}
    if isinstance(val, (int, float)):
        return {"type": "number", "value": val}
    if isinstance(val, str):
        return {"type": "string", "value": val}
    if isinstance(val, list):
        return {"type": "array", "value": [_to_bidi_remote(x) for x in val]}
    if isinstance(val, dict):
        return {"type": "object", "value": [[k, _to_bidi_remote(v)] for k, v in val.items()]}
    return {"type": "string", "value": str(val)}


class _MockCDPCluster:
    """In-process HTTP + WebSocket mock Chromium DevTools Protocol endpoint."""

    def __init__(self) -> None:
        self.tabs: dict[str, dict[str, Any]] = {}
        self.tab_seq = 0
        self.ws_connect_count = 0
        self.methods_called: list[tuple[str, str]] = []
        self._ws_server: Any = None
        self._ws_port = 0
        self._http_server: ThreadingHTTPServer | None = None
        self._http_thread: threading.Thread | None = None
        self.http_port = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.http_port}"

    async def start(self) -> None:
        cluster = self

        async def _ws_handler(ws: Any) -> None:
            cluster.ws_connect_count += 1
            path = getattr(getattr(ws, "request", None), "path", "") or "/"
            tab_id = path.strip("/").split("/")[-1]
            async for raw in ws:
                msg = json.loads(raw)
                cmd_id = msg["id"]
                method = msg["method"]
                params = msg.get("params") or {}
                cluster.methods_called.append((tab_id, method))
                tab = cluster.tabs.get(tab_id, {"url": "about:blank", "title": "Tab"})

                if method == "Runtime.evaluate":
                    expr = str(params.get("expression", ""))
                    if "document.readyState" in expr:
                        val: Any = "complete"
                    elif "elementFromPoint" in expr:
                        val = {"found": True, "domClick": False, "x": 120.0, "y": 80.0}
                    elif "HTMLInputElement" in expr:
                        val = {"found": True, "tag": "input"}
                    elif "getComputedStyle" in expr:
                        val = {
                            "title": tab["title"],
                            "url": tab["url"],
                            "scrollY": 0,
                            "innerHeight": 800,
                            "scrollHeight": 1200,
                            "refs": ['[e1] <button> "Run"', '[e2] <input> "Search"'],
                            "text": f"Rendered {tab['title']} at {tab['url']}",
                        }
                    elif expr.strip() == "1 + 1":
                        val = 2
                    else:
                        val = {"ok": True}
                    result: dict[str, Any] = {"result": {"value": val}}
                elif method == "Page.navigate":
                    tab["url"] = str(params.get("url", tab["url"]))
                    result = {"frameId": tab_id}
                else:
                    result = {}

                await ws.send(json.dumps({"id": cmd_id, "result": result}))

        self._ws_server = await websockets.serve(_ws_handler, "127.0.0.1", 0)
        self._ws_port = int(self._ws_server.sockets[0].getsockname()[1])

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, code: int, payload: Any) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if self.path == "/json/version":
                    self._send_json(200, {"Browser": "MSEdge/Mock"})
                    return
                if self.path == "/json/list":
                    items = [
                        {
                            "id": tid,
                            "type": "page",
                            "title": data["title"],
                            "url": data["url"],
                            "webSocketDebuggerUrl": f"ws://127.0.0.1:{cluster._ws_port}/{tid}",
                        }
                        for tid, data in cluster.tabs.items()
                    ]
                    self._send_json(200, items)
                    return
                if self.path.startswith("/json/activate/"):
                    self._send_json(200, {"ok": True})
                    return
                if self.path.startswith("/json/close/"):
                    tid = self.path.split("/json/close/", 1)[1]
                    cluster.tabs.pop(tid, None)
                    self._send_json(200, {"ok": True})
                    return
                self._send_json(404, {"error": "not found"})

            def do_PUT(self) -> None:
                if self.path.startswith("/json/new"):
                    raw_url = self.path.split("?", 1)[1] if "?" in self.path else "about:blank"
                    url = unquote(raw_url)
                    cluster.tab_seq += 1
                    tid = f"tab_{cluster.tab_seq}"
                    title = f"Page {cluster.tab_seq}"
                    cluster.tabs[tid] = {"url": url, "title": title}
                    self._send_json(
                        200,
                        {
                            "id": tid,
                            "type": "page",
                            "title": title,
                            "url": url,
                            "webSocketDebuggerUrl": f"ws://127.0.0.1:{cluster._ws_port}/{tid}",
                        },
                    )
                    return
                self._send_json(404, {"error": "not found"})

        self._http_server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.http_port = int(self._http_server.server_address[1])
        self._http_thread = threading.Thread(
            target=self._http_server.serve_forever, daemon=True
        )
        self._http_thread.start()

    async def stop(self) -> None:
        if self._http_server is not None:
            self._http_server.shutdown()
            self._http_server.server_close()
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()


class _MockBiDiServer:
    """In-process W3C WebDriver BiDi WebSocket server simulating Firefox / Zen."""

    def __init__(self) -> None:
        self.tabs: dict[str, dict[str, str]] = {}
        self.ctx_seq = 0
        self.ws_connect_count = 0
        self.methods_called: list[str] = []
        self._server: Any = None
        self.port = 0

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/session"

    async def start(self) -> None:
        srv = self

        async def _handler(ws: Any) -> None:
            srv.ws_connect_count += 1
            async for raw in ws:
                msg = json.loads(raw)
                cmd_id = msg["id"]
                method = msg["method"]
                params = msg.get("params") or {}
                srv.methods_called.append(method)

                if method == "session.new":
                    res: dict[str, Any] = {"sessionId": "bidi_ses_1", "capabilities": {}}
                elif method == "browsingContext.create":
                    srv.ctx_seq += 1
                    cid = f"moz_{srv.ctx_seq}"
                    srv.tabs[cid] = {"url": "about:blank", "title": f"Firefox Tab {srv.ctx_seq}"}
                    res = {"context": cid}
                elif method == "browsingContext.navigate":
                    cid = str(params["context"])
                    tab = srv.tabs.setdefault(cid, {"url": "", "title": cid})
                    tab["url"] = str(params["url"])
                    res = {"navigation": "nav_1", "url": tab["url"]}
                elif method == "browsingContext.getTree":
                    res = {
                        "contexts": [
                            {"context": cid, "url": info["url"], "children": []}
                            for cid, info in srv.tabs.items()
                        ]
                    }
                elif method in (
                    "browsingContext.activate",
                    "browsingContext.reload",
                    "browsingContext.traverseHistory",
                ):
                    res = {}
                elif method == "browsingContext.close":
                    srv.tabs.pop(str(params["context"]), None)
                    res = {}
                elif method == "browsingContext.captureScreenshot":
                    res = {"data": base64.b64encode(b"PNGDATA").decode("ascii")}
                elif method == "script.evaluate":
                    cid = str((params.get("target") or {}).get("context", ""))
                    tab = srv.tabs.get(cid, {"url": "about:blank", "title": "Tab"})
                    expr = str(params.get("expression", ""))
                    if expr.strip() == "document.title":
                        val: Any = tab["title"]
                    elif "document.readyState" in expr:
                        val = "complete"
                    elif "elementFromPoint" in expr:
                        val = {"found": True, "domClick": False, "x": 64.0, "y": 42.0}
                    elif "HTMLInputElement" in expr:
                        val = {"found": True, "tag": "input"}
                    elif "getComputedStyle" in expr:
                        val = {
                            "title": tab["title"],
                            "url": tab["url"],
                            "scrollY": 0,
                            "innerHeight": 720,
                            "scrollHeight": 1000,
                            "refs": ['[e1] <button> "Go"', '[e2] <input> "Query"'],
                            "text": f"Gecko {tab['title']} -> {tab['url']}",
                        }
                    elif expr.strip() == "2 + 3":
                        val = 5
                    else:
                        val = True
                    res = {"realm": "r1", "type": "success", "result": _to_bidi_remote(val)}
                elif method == "input.performActions":
                    res = {}
                else:
                    res = {}

                await ws.send(json.dumps({"id": cmd_id, "type": "success", "result": res}))

        self._server = await websockets.serve(_handler, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()


def test_default_browser_detection_and_engine_classification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Any Chromium or Mozilla fork is classified accurately and OS default takes priority."""
    assert classify_browser_engine("ChromeHTML") == "chromium"
    assert classify_browser_engine("MSEdgeHTM") == "chromium"
    assert classify_browser_engine(Path("C:/Apps/Brave/brave.exe")) == "chromium"
    assert classify_browser_engine(Path("C:/Apps/Vivaldi/vivaldi.exe")) == "chromium"
    assert classify_browser_engine(Path("C:/Apps/Opera/opera.exe")) == "chromium"
    assert classify_browser_engine("FirefoxURL-308046B0AF4A39CB") == "mozilla"
    assert classify_browser_engine(Path("C:/Programs/Zen Browser/zen.exe")) == "mozilla"
    assert classify_browser_engine(Path("/usr/bin/librewolf")) == "mozilla"
    assert classify_browser_engine(Path("C:/Apps/Floorp/floorp.exe")) == "mozilla"
    assert classify_browser_engine("com.apple.Safari") is None

    fake_zen = tmp_path / "zen.exe"
    fake_zen.write_text("exe", encoding="utf-8")
    fake_edge = tmp_path / "msedge.exe"
    fake_edge.write_text("exe", encoding="utf-8")

    # Configured browser overrides OS default cleanly
    cfg = detect_default_browser(preferred=str(fake_zen))
    assert cfg is not None
    assert cfg.engine == "mozilla" and cfg.name == "zen" and cfg.source == "configured"

    # OS default (e.g. Mozilla Zen) wins over installed Chromium browsers when engine="auto"
    monkeypatch.setattr(
        pc_browser,
        "_os_default_browser",
        lambda: BrowserInstall(
            name="zen", executable=fake_zen, engine="mozilla", source="os_default"
        ),
    )
    resolved = detect_default_browser()
    assert resolved is not None and resolved.engine == "mozilla" and resolved.source == "os_default"

    # Explicit engine override skips mismatched OS default
    monkeypatch.setattr(
        pc_browser,
        "_known_browser_candidates",
        lambda: [("msedge", "chromium", fake_edge), ("zen", "mozilla", fake_zen)],
    )
    forced_chromium = detect_default_browser(engine_override="chromium")
    assert forced_chromium is not None and forced_chromium.name == "msedge"


@pytest.mark.asyncio
async def test_pc_tools_inspect_and_security_boundaries(tmp_path: Path) -> None:
    """PCTools inspects the PC quickly while blocking secret files and Docker mode."""
    (tmp_path / "notes.txt").write_text("alpha\nbeta\n", encoding="utf-8")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=secret\n", encoding="utf-8")
    (tmp_path / "secrets.json").write_text('{"token":"abc"}', encoding="utf-8")
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "id_rsa").write_text("PRIVATE KEY", encoding="utf-8")

    pc = PCTools(sandbox=SandboxSettings(), project_root=tmp_path)
    sys_info = await pc.inspect("system_info")
    assert "OS:" in sys_info
    assert "CPU cores:" in sys_info
    assert "Default browser:" in sys_info

    apps = await pc.inspect("find_apps", query="python")
    assert "python\t" in apps

    procs = await pc.inspect("processes", query="python")
    assert procs and not procs.startswith("Tool error (")

    listing = await pc.inspect("list_dir", path=str(tmp_path))
    assert "notes.txt" in listing
    assert ".env" not in listing
    assert "secrets.json" not in listing

    txt = await pc.inspect("read_file", path=str(tmp_path / "notes.txt"))
    assert "1: alpha" in txt and "2: beta" in txt

    for blocked_path in (tmp_path / ".env", tmp_path / "secrets.json", ssh_dir / "id_rsa"):
        err = await pc.inspect("read_file", path=str(blocked_path))
        assert "Access blocked" in err

    js_err = await pc.inspect("open_target", path="javascript:alert(1)")
    assert "Only http/https URLs" in js_err

    docker_pc = PCTools(sandbox=SandboxSettings(mode="docker"), project_root=tmp_path)
    assert "Host PC access is disabled" in await docker_pc.inspect("system_info")


@pytest.mark.asyncio
async def test_browser_hub_chromium_cdp_shared_tabs_and_speed(tmp_path: Path) -> None:
    """Chromium/Edge/Brave/Chrome CDP tabs sync to Blackboard and pool per-tab WebSockets."""
    cdp = _MockCDPCluster()
    await cdp.start()
    try:
        bb = Blackboard("run_cdp", persist_path=tmp_path / "bb.json")
        bus = EventBus()
        hub = BrowserHub(
            sandbox=SandboxSettings(browser_remote_url=cdp.base_url),
            blackboard=bb,
            event_bus=bus,
            task_run_id="run_cdp",
        )

        snap1 = await hub.tabs(
            "open",
            agent_id="agt_a",
            agent_name="Alpha",
            url="https://example.com/docs",
            note="Docs lookup",
        )
        snap2 = await hub.tabs(
            "open",
            agent_id="agt_b",
            agent_name="Beta",
            url="https://example.com/api",
            note="API metrics",
        )
        assert "https://example.com/docs" in snap1
        assert "https://example.com/api" in snap2

        shared_tabs = json.loads(bb.get("browser_tabs") or "[]")
        assert len(shared_tabs) == 2
        assert all(t["engine"] == "chromium" for t in shared_tabs)
        assert {t["owner_name"] for t in shared_tabs} == {"Alpha", "Beta"}

        claim_res = await hub.tabs(
            "claim",
            agent_id="agt_a",
            agent_name="Alpha",
            tab_id="tab_2",
            note="Co-editing query",
        )
        assert "Claimed tab tab_2" in claim_res

        click_out, type_out, js_out = await asyncio.gather(
            hub.interact(
                "click", agent_id="agt_a", agent_name="Alpha", tab_id="tab_1", ref="e1", wait_ms=0
            ),
            hub.interact(
                "type",
                agent_id="agt_b",
                agent_name="Beta",
                tab_id="tab_2",
                selector="#q",
                text="orriven",
                submit=True,
                wait_ms=0,
            ),
            hub.interact(
                "eval_js", agent_id="agt_a", agent_name="Alpha", tab_id="tab_1", js="1 + 1"
            ),
        )
        assert "Tab: tab_1" in click_out
        assert "Typed into #q and pressed Enter" in type_out
        assert js_out.strip() == "2"

        # Pooled WebSockets: 2 tabs opened -> only 2 WS handshakes across 5+ CDP operations.
        assert cdp.ws_connect_count == 2
        assert ("tab_1", "Input.dispatchMouseEvent") in cdp.methods_called
        assert ("tab_2", "Input.dispatchKeyEvent") in cdp.methods_called

        docker_hub = BrowserHub(sandbox=SandboxSettings(mode="docker"))
        assert "Host browser access is disabled" in await docker_hub.tabs(
            "list", agent_id="agt_a", agent_name="Alpha"
        )

        await hub.close()
    finally:
        await cdp.stop()


@pytest.mark.asyncio
async def test_browser_hub_mozilla_bidi_shared_tabs_and_multiplexing(tmp_path: Path) -> None:
    """Mozilla/Firefox/Zen BiDi multiplexes concurrent agents on one shared WebSocket."""
    bidi = _MockBiDiServer()
    await bidi.start()
    try:
        bb = Blackboard("run_bidi", persist_path=tmp_path / "bb_bidi.json")
        bus = EventBus()
        hub = BrowserHub(
            sandbox=SandboxSettings(browser_remote_url=bidi.ws_url, browser_engine="mozilla"),
            blackboard=bb,
            event_bus=bus,
            task_run_id="run_bidi",
            artifacts_dir=tmp_path / "shots",
        )

        snap1 = await hub.tabs(
            "open",
            agent_id="agt_a",
            agent_name="Kestrel",
            url="https://mozilla.org/en-US",
            note="Mozilla docs",
        )
        snap2 = await hub.tabs(
            "open",
            agent_id="agt_b",
            agent_name="Vesper",
            url="https://example.org",
            note="Verify page",
        )
        assert "https://mozilla.org/en-US" in snap1
        assert "https://example.org" in snap2

        shared_tabs = json.loads(bb.get("browser_tabs") or "[]")
        assert len(shared_tabs) == 2
        assert all(t["engine"] == "mozilla" for t in shared_tabs)

        # Two agents concurrently act across both Firefox/Zen tabs over ONE multiplexed socket
        c_out, t_out, j_out, shot_out = await asyncio.gather(
            hub.interact(
                "click", agent_id="agt_a", agent_name="Kestrel", tab_id="moz_1", ref="e1", wait_ms=0
            ),
            hub.interact(
                "type",
                agent_id="agt_b",
                agent_name="Vesper",
                tab_id="moz_2",
                selector="#q",
                text="bidi",
                submit=True,
                wait_ms=0,
            ),
            hub.interact(
                "eval_js", agent_id="agt_a", agent_name="Kestrel", tab_id="moz_1", js="2 + 3"
            ),
            hub.interact("screenshot", agent_id="agt_b", agent_name="Vesper", tab_id="moz_2"),
        )
        assert "Tab: moz_1" in c_out
        assert "Typed into #q and pressed Enter" in t_out
        assert j_out.strip() == "5"
        assert "Saved screenshot" in shot_out

        # Only ONE WebSocket connection was opened and shared across all tabs & agents
        assert bidi.ws_connect_count == 1
        assert "session.new" in bidi.methods_called
        assert "input.performActions" in bidi.methods_called

        await hub.tabs("close", agent_id="agt_a", agent_name="Kestrel", tab_id="moz_2")
        assert "moz_2" not in bidi.tabs
        await hub.close()
    finally:
        await bidi.stop()


@pytest.mark.asyncio
async def test_agent_runtime_parallel_waves_execute_concurrently(tmp_path: Path) -> None:
    """AgentRuntime partitions parallel waves and runs independent PC/browser calls concurrently."""
    (tmp_path / "a.txt").write_text("file A", encoding="utf-8")
    (tmp_path / "b.txt").write_text("file B", encoding="utf-8")

    waves = AgentRuntime._partition_tool_waves(
        [
            {"id": "1", "name": "read_file", "arguments": {"path": "a.txt"}},
            {"id": "2", "name": "read_file", "arguments": {"path": "b.txt"}},
            {
                "id": "3",
                "name": "browser_interact",
                "arguments": {"tab_id": "t1", "action": "snapshot"},
            },
            {
                "id": "4",
                "name": "browser_interact",
                "arguments": {"tab_id": "t2", "action": "snapshot"},
            },
            {"id": "5", "name": "write_file", "arguments": {"path": "out.txt", "content": "ok"}},
            {"id": "6", "name": "read_file", "arguments": {"path": "out.txt"}},
            {"id": "7", "name": "submit_work", "arguments": {"summary": "done"}},
        ]
    )
    assert [[c["id"] for c in w] for w in waves] == [["1", "2", "3", "4", "5"], ["6"], ["7"]]

    class _SlowPC(PCTools):
        async def inspect(self, action: str, **kwargs: Any) -> str:
            await asyncio.sleep(0.30)
            return f"pc:{action}"

    class _SlowBrowser(BrowserHub):
        async def tabs(self, action: str, **kwargs: Any) -> str:
            await asyncio.sleep(0.30)
            return "tab_fast"

    db = Database(tmp_path / "test.db")
    await db.initialize()
    try:
        run = TaskRun(goal="Parallel check", domain="coding", project_root=str(tmp_path))
        await db.create_task_run(run)
        node = TaskNode(
            task_run_id=run.task_run_id,
            title="Inspect concurrently",
            description="Read files, check PC, open browser tab, write result.",
            category="engineering_build",
            expected_artifacts=["result.txt"],
        )
        await db.upsert_task_node(node)
        bp = AgentBlueprint(
            name="speed-worker",
            chosen_name="Swift",
            category="engineering_build",
            system_prompt="Be fast.",
        )
        await db.upsert_blueprint(bp)
        inst = AgentInstance(
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Swift",
            category="engineering_build",
            workspace_path=str(tmp_path),
        )
        await db.upsert_instance(inst)

        call_num = 0

        async def transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            nonlocal call_num
            call_num += 1
            last_msg = messages[-1]["content"]
            if "Assess your fit before editing files" in last_msg:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content=json.dumps({"role_fit_score": 0.9, "epistemic_confidence": 0.9}),
                    usage=TokenUsage(total_tokens=20),
                )
            if call_num == 2:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content="",
                    raw_tool_calls=[
                        {"id": "c1", "name": "pc_inspect", "arguments": {"action": "system_info"}},
                        {
                            "id": "c2",
                            "name": "browser_tabs",
                            "arguments": {"action": "open", "url": "https://example.com"},
                        },
                        {"id": "c3", "name": "read_file", "arguments": {"path": "a.txt"}},
                        {"id": "c4", "name": "read_file", "arguments": {"path": "b.txt"}},
                        {
                            "id": "c5",
                            "name": "write_file",
                            "arguments": {"path": "result.txt", "content": "merged"},
                        },
                        {"id": "c6", "name": "submit_work", "arguments": {"summary": "All done"}},
                    ],
                    usage=TokenUsage(total_tokens=40),
                )
            return LLMResponse(model=model, tier="specialist", content="done", usage=TokenUsage())

        bus = EventBus()
        bb = Blackboard(run.task_run_id)
        comms = CommsBus(db=db, event_bus=bus)
        runtime = AgentRuntime(
            db=db,
            llm=LLMRouter(transport=transport),
            event_bus=bus,
            comms=comms,
            blackboard=bb,
            pc_tools=_SlowPC(sandbox=SandboxSettings(), project_root=tmp_path),
            browser_hub=_SlowBrowser(sandbox=SandboxSettings(), blackboard=bb, event_bus=bus),
        )
        t0 = time.perf_counter()
        res = await runtime.execute_node(
            task_run_id=run.task_run_id,
            node=node,
            blueprint=bp,
            instance=inst,
            workspace_dir=tmp_path,
            neuro_signal=NeuroControlSignal(),
        )
        elapsed = time.perf_counter() - t0
        assert res.completed is True
        assert res.summary == "All done"
        assert "result.txt" in res.files_touched
        assert (tmp_path / "result.txt").read_text(encoding="utf-8") == "merged"
        assert elapsed < 0.50
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_full_host_pc_file_shell_and_devtools_active_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PCTools performs full host CRUD/exec and BrowserHub attaches via DevToolsActivePort."""
    host_dir = tmp_path / "external_pc_dir"
    pc = PCTools(sandbox=SandboxSettings(), project_root=tmp_path)

    assert "Created host folder" in await pc.inspect("create_dir", path=str(host_dir))
    target_file = host_dir / "app.txt"
    assert "Wrote host file" in await pc.inspect(
        "write_file", path=str(target_file), content="hello old_world\nline2\n"
    )
    assert "Updated host file" in await pc.inspect(
        "edit_file", path=str(target_file), target="old_world", replacement="open_pc"
    )
    hits = await pc.inspect("search_files", path=str(host_dir), query="open_pc")
    assert "hello open_pc" in hits

    cmd_out = await pc.inspect(
        "run_command",
        path=str(host_dir),
        command='python -c "print(6 * 7)"',
    )
    assert "exit=0" in cmd_out and "42" in cmd_out

    assert "Deleted host file" in await pc.inspect("delete_file", path=str(target_file))
    assert not target_file.exists()

    # Secret files & disabled exec remain strictly protected
    secret_env = host_dir / ".env"
    assert "Access blocked" in await pc.inspect(
        "write_file", path=str(secret_env), content="KEY=1"
    )
    no_exec_pc = PCTools(sandbox=SandboxSettings(allow_pc_exec=False), project_root=tmp_path)
    assert "disabled" in await no_exec_pc.inspect(
        "run_command", path=str(host_dir), command="echo hi"
    )

    # BrowserHub discovers an already-open Chromium instance via DevToolsActivePort
    cdp = _MockCDPCluster()
    await cdp.start()
    try:
        port_file = tmp_path / "DevToolsActivePort"
        port_file.write_text(f"{cdp.http_port}\n/devtools/browser/mock\n", encoding="utf-8")
        monkeypatch.setattr(
            pc_browser,
            "_active_chromium_devtools_urls",
            lambda: [f"http://127.0.0.1:{cdp.http_port}"],
        )
        hub = BrowserHub(
            sandbox=SandboxSettings(browser_engine="chromium"),
            blackboard=Blackboard("run_dt"),
        )
        out = await hub.tabs(
            "open", agent_id="a1", agent_name="Kestrel", url="https://example.org"
        )
        assert "https://example.org" in out
        await hub.close()
    finally:
        await cdp.stop()


@pytest.mark.asyncio
async def test_pc_desktop_windows_png_input_clipboard_and_wave_barriers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DesktopTools exposes live windows, valid PNG capture, safe input routing, and barriers."""
    # 1. Verify stdlib PNG encoder outputs valid PNG IHDR + zlib payload
    rgb = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0])
    png = encode_png_rgb(2, 2, rgb)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    ihdr_len = struct.unpack(">I", png[8:12])[0]
    assert ihdr_len == 13 and png[12:16] == b"IHDR"
    w, h = struct.unpack(">II", png[16:24])
    assert (w, h) == (2, 2)
    idat_len = struct.unpack(">I", png[33:37])[0]
    assert png[37:41] == b"IDAT"
    raw_scanlines = zlib.decompress(png[41 : 41 + idat_len])
    assert len(raw_scanlines) == (2 * 3 + 1) * 2

    # 2. Verify live DesktopTools actions via isolated mocked window/input/screenshot hooks
    dt = DesktopTools(sandbox=SandboxSettings(), artifacts_dir=tmp_path / "desktop_shots")
    sample_win = DesktopWindow(
        hwnd=101,
        pid=4242,
        process="msedge.exe",
        title="Microsoft Edge - Docs",
        x=100,
        y=50,
        width=1200,
        height=800,
        state="normal",
        focused=True,
    )
    monkeypatch.setattr(
        dt,
        "list_windows",
        lambda query="": [sample_win] if "edge" in query.lower() or not query else [],
    )
    focused: list[int] = []
    sent_batches: list[int] = []
    monkeypatch.setattr(pc_desktop_mod, "_is_windows", lambda: True)
    monkeypatch.setattr(dt, "_focus_win_handle", lambda hwnd: focused.append(hwnd))
    monkeypatch.setattr(dt, "_win_mouse_abs", lambda ax, ay: (ax, ay))
    monkeypatch.setattr(dt, "_win_send_inputs", lambda items: sent_batches.append(len(items)))
    monkeypatch.setattr(dt, "_capture_win_png", lambda x, y, w, h: png)

    win_list = await dt.execute("windows", query="edge")
    assert "hwnd=101" in win_list and "Microsoft Edge - Docs" in win_list

    focus_out = await dt.execute("focus_window", window="edge")
    assert "hwnd=101" in focus_out

    shot_out = await dt.execute("screenshot", window="edge")
    assert "Captured desktop screenshot" in shot_out

    click_out = await dt.execute("click", window="edge", x=40, y=20)
    assert "(140, 70)" in click_out

    type_out = await dt.execute("type_text", window="edge", text="hi\t!")
    assert "Typed 4 character(s)" in type_out

    hk_out = await dt.execute("hotkey", window="edge", key="ctrl+l")
    assert "ctrl+l" in hk_out
    assert focused == [101, 101, 101, 101]
    assert len(sent_batches) == 3

    # Missing POSIX GUI binaries degrade gracefully instead of raising FileNotFoundError
    monkeypatch.setattr(pc_desktop_mod, "_is_windows", lambda: False)
    monkeypatch.setattr(pc_desktop_mod.shutil, "which", lambda _name: None)
    if dt._enum_windows_posix() != []:
        pytest.fail("Expected empty list when POSIX desktop tools are unavailable")
    assert "Tool error (pc_desktop):" in await dt.execute("focus_window", window="edge")

    # 3. Verify Docker/config disable enforcement
    docker_dt = DesktopTools(sandbox=SandboxSettings(mode="docker"))
    assert "disabled" in await docker_dt.execute("windows")
    no_gui_dt = DesktopTools(sandbox=SandboxSettings(allow_pc_desktop=False))
    assert "disabled" in await no_gui_dt.execute("windows")

    # 4. Verify AgentRuntime._partition_tool_waves keeps mutating GUI & host exec ordered
    waves = AgentRuntime._partition_tool_waves(
        [
            {"id": "1", "name": "pc_desktop", "arguments": {"action": "windows"}},
            {"id": "2", "name": "read_file", "arguments": {"path": "a.py"}},
            {
                "id": "3",
                "name": "pc_desktop",
                "arguments": {"action": "focus_window", "window": "edge"},
            },
            {"id": "4", "name": "pc_desktop", "arguments": {"action": "hotkey", "key": "ctrl+l"}},
            {
                "id": "5",
                "name": "pc_desktop",
                "arguments": {"action": "type_text", "text": "example.com"},
            },
            {
                "id": "6",
                "name": "pc_inspect",
                "arguments": {"action": "run_command", "command": "echo ok"},
            },
        ]
    )
    assert [[c["id"] for c in w] for w in waves] == [["1", "2"], ["3"], ["4"], ["5"], ["6"]]
