"""Integration tests for web_search/web_fetch and multi-window locked BrowserHub."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest
import websockets
from fastapi.testclient import TestClient

from orriven.agents.cognition import AgentRuntime
from orriven.agents.comms import Blackboard, CommsBus
from orriven.agents.evolution import DEFAULT_ALLOWED_TOOLS
from orriven.agents.models import AgentBlueprint, AgentInstance
from orriven.core.config import OrrivenSettings, SandboxSettings
from orriven.core.events import EventBus
from orriven.core.models import NeuroControlSignal, TaskNode, TaskRun
from orriven.core.orchestrator import Orchestrator
from orriven.db.database import Database
from orriven.llm.router import LLMResponse, LLMRouter, TokenUsage
from orriven.server.app import create_app
from orriven.tools import pc_browser
from orriven.tools.pc_browser import BrowserHub
from orriven.tools.web_research import WebResearchClient


class _MockMultiWindowCDPServer:
    """Mock Chromium cluster with browser CDP socket for windows, locks, and actions."""

    def __init__(self) -> None:
        self.tabs: dict[str, dict[str, Any]] = {}
        self.tab_seq = 0
        self.win_seq = 0
        self.contexts: list[str] = []
        self.browser_methods: list[tuple[str, dict[str, Any]]] = []
        self.tab_methods: list[tuple[str, str, dict[str, Any]]] = []
        self.preload_scripts: list[str] = []
        self.shield_configs: list[tuple[str, str]] = []
        self.bound_history: list[tuple[int, dict[str, Any]]] = []
        self._ws_server: Any = None
        self._ws_port = 0
        self._http_server: ThreadingHTTPServer | None = None
        self._http_thread: threading.Thread | None = None
        self.http_port = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.http_port}"

    async def start(self) -> None:
        srv = self

        async def _ws_handler(ws: Any) -> None:
            path = getattr(getattr(ws, "request", None), "path", "") or "/"
            if "/devtools/browser/" in path:
                async for raw in ws:
                    msg = json.loads(raw)
                    cmd_id = msg["id"]
                    method = msg["method"]
                    params = msg.get("params") or {}
                    srv.browser_methods.append((method, params))
                    if method == "Target.createBrowserContext":
                        ctx_id = f"ctx_{len(srv.contexts) + 1}"
                        srv.contexts.append(ctx_id)
                        res: dict[str, Any] = {"browserContextId": ctx_id}
                    elif method == "Target.createTarget":
                        srv.tab_seq += 1
                        tid = f"tab_{srv.tab_seq}"
                        if params.get("newWindow") or not srv.tabs:
                            srv.win_seq += 1
                            wid = 100 + srv.win_seq
                        else:
                            wid = next(iter(srv.tabs.values()))["cdp_win_id"]
                        url = str(params.get("url") or "about:blank")
                        srv.tabs[tid] = {
                            "url": url,
                            "title": f"Page {srv.tab_seq}",
                            "cdp_win_id": wid,
                        }
                        res = {"targetId": tid}
                    elif method == "Browser.getWindowForTarget":
                        tid = str(params.get("targetId") or "")
                        tab = srv.tabs.get(tid, {"cdp_win_id": 101})
                        res = {
                            "windowId": tab["cdp_win_id"],
                            "bounds": {"left": 0, "top": 0, "width": 800, "height": 600},
                        }
                    elif method == "Browser.setWindowBounds":
                        srv.bound_history.append(
                            (int(params.get("windowId") or 0), dict(params.get("bounds") or {}))
                        )
                        res = {}
                    elif method == "Target.closeTarget":
                        srv.tabs.pop(str(params.get("targetId") or ""), None)
                        res = {"success": True}
                    else:
                        res = {}
                    await ws.send(json.dumps({"id": cmd_id, "result": res}))
                return

            tid = path.strip("/").split("/")[-1]
            async for raw in ws:
                msg = json.loads(raw)
                cmd_id = msg["id"]
                method = msg["method"]
                params = msg.get("params") or {}
                srv.tab_methods.append((tid, method, params))
                tab = srv.tabs.get(tid, {"url": "about:blank", "title": "Tab"})
                if method == "Page.addScriptToEvaluateOnNewDocument":
                    srv.preload_scripts.append(str(params.get("source") or "")[:60])
                    result: dict[str, Any] = {"identifier": f"scr_{tid}"}
                elif method == "Runtime.evaluate":
                    expr = str(params.get("expression", ""))
                    if "__orrivenControlGuard.configure" in expr:
                        srv.shield_configs.append((tid, expr[-80:]))
                        val: Any = {"locked": True}
                    elif "__orrivenControlGuard.setBypass" in expr:
                        val = True
                    elif "document.readyState" in expr:
                        val = "complete"
                    elif "elementFromPoint" in expr:
                        val = {"found": True, "domClick": False, "x": 90.0, "y": 55.0}
                    elif "el.options" in expr:
                        val = {
                            "found": True,
                            "matched": True,
                            "value": "pro",
                            "label": "Pro Tier",
                        }
                    elif "outerHTML" in expr and "main, article" in expr:
                        val = {
                            "title": tab["title"],
                            "url": tab["url"],
                            "links": [{"label": "API Docs", "href": "https://example.com/api"}],
                            "content": f"# {tab['title']}\nClean extracted article body.",
                        }
                    elif "getComputedStyle" in expr:
                        val = {
                            "title": tab["title"],
                            "url": tab["url"],
                            "scrollY": 0,
                            "innerHeight": 800,
                            "scrollHeight": 1200,
                            "refs": ['[e1] <button> "Go"', '[e2] <select> "Plan"'],
                            "text": f"Rendered {tab['title']}",
                        }
                    else:
                        val = True
                    result = {"result": {"value": val}}
                elif method == "DOM.getDocument":
                    result = {"root": {"nodeId": 1}}
                elif method == "DOM.querySelector":
                    result = {"nodeId": 42}
                elif method == "Network.getCookies":
                    result = {
                        "cookies": [
                            {
                                "name": "session_pref",
                                "domain": "example.com",
                                "path": "/",
                                "httpOnly": True,
                                "secure": True,
                            }
                        ]
                    }
                elif method == "Page.navigate":
                    tab["url"] = str(params.get("url", tab["url"]))
                    result = {"frameId": tid}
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
                    self._send_json(
                        200,
                        {
                            "Browser": "Chrome/131.0",
                            "webSocketDebuggerUrl": f"ws://127.0.0.1:{srv._ws_port}/devtools/browser/mock",
                        },
                    )
                    return
                if self.path == "/json/list":
                    self._send_json(
                        200,
                        [
                            {
                                "id": tid,
                                "type": "page",
                                "title": data["title"],
                                "url": data["url"],
                                "webSocketDebuggerUrl": f"ws://127.0.0.1:{srv._ws_port}/{tid}",
                            }
                            for tid, data in srv.tabs.items()
                        ],
                    )
                    return
                if self.path.startswith("/json/activate/"):
                    self._send_json(200, {"ok": True})
                    return
                if self.path.startswith("/json/close/"):
                    tid = self.path.split("/json/close/", 1)[1]
                    srv.tabs.pop(tid, None)
                    self._send_json(200, {"ok": True})
                    return
                self._send_json(404, {})

            def do_PUT(self) -> None:
                if self.path.startswith("/json/new"):
                    raw_url = self.path.split("?", 1)[1] if "?" in self.path else "about:blank"
                    url = unquote(raw_url)
                    srv.tab_seq += 1
                    tid = f"tab_{srv.tab_seq}"
                    srv.win_seq += 1
                    srv.tabs[tid] = {
                        "url": url,
                        "title": f"Page {srv.tab_seq}",
                        "cdp_win_id": 100 + srv.win_seq,
                    }
                    self._send_json(
                        200,
                        {
                            "id": tid,
                            "type": "page",
                            "title": f"Page {srv.tab_seq}",
                            "url": url,
                            "webSocketDebuggerUrl": f"ws://127.0.0.1:{srv._ws_port}/{tid}",
                        },
                    )
                    return
                self._send_json(404, {})

        self._http_server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.http_port = int(self._http_server.server_address[1])
        self._http_thread = threading.Thread(target=self._http_server.serve_forever, daemon=True)
        self._http_thread.start()

    async def stop(self) -> None:
        if self._http_server is not None:
            self._http_server.shutdown()
            self._http_server.server_close()
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()


@pytest.mark.asyncio
async def test_web_research_search_and_fetch_concurrent_without_browser() -> None:
    """web_search & web_fetch execute fast HTTP research without touching any GUI browser."""
    requests_seen: list[str] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))
        url_str = str(request.url)
        if "duckduckgo.com/html" in url_str:
            ddg_href = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.example.com%2Fguide"
            html = (
                "<html><body>"
                '<div class="result">'
                f'<a class="result__a" href="{ddg_href}">Example Guide & Docs</a>'
                '<a class="result__snippet">Official installation and API reference guide.</a>'
                "</div>"
                '<div class="result">'
                '<a class="result__a" href="https://benchmark.example.com/2026">'
                "2026 Performance Report</a>"
                '<a class="result__snippet">Latency benchmark comparison table.</a>'
                "</div></body></html>"
            )
            return httpx.Response(200, text=html, headers={"Content-Type": "text/html"})
        if url_str == "https://docs.example.com/guide":
            page = """
            <html>
              <head>
                <title>Guide Title</title>
                <meta name="description" content="Fast guide summary">
              </head>
              <body>
                <nav>Skip me navigation</nav>
                <main>
                  <h1>Getting Started</h1>
                  <p>Use <a href="/v2/api">the v2 API</a> for async workloads.</p>
                  <pre><code>pip install orriven</code></pre>
                </main>
                <script>console.log("secret_tracker")</script>
              </body>
            </html>
            """
            return httpx.Response(200, text=page, headers={"Content-Type": "text/html"})
        if url_str == "https://api.example.com/data.json":
            return httpx.Response(
                200,
                json={"status": "ok", "count": 42},
                headers={"Content-Type": "application/json"},
            )
        if url_str == "https://spa.example.com/":
            spa_html = (
                "<html><body><div id='root'></div>Please enable JavaScript to continue."
                "<script src='a.js'></script><script src='b.js'></script>"
                "<script src='c.js'></script></body></html>"
            )
            return httpx.Response(200, text=spa_html, headers={"Content-Type": "text/html"})
        return httpx.Response(404, text="not found")

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    web = WebResearchClient(sandbox=SandboxSettings(), http_client=client)
    try:
        search_out = await web.search(queries=["orriven async", "benchmarks"], domain="example.com")
        assert "Example Guide & Docs" in search_out
        assert "https://docs.example.com/guide" in search_out
        assert "Official installation" in search_out

        # Concurrent multi-URL fetch renders clean Markdown + pretty JSON, stripping script/nav
        fetched = await web.fetch(
            urls=["https://docs.example.com/guide", "https://api.example.com/data.json"]
        )
        assert "# Getting Started" in fetched
        assert "Skip me navigation" not in fetched
        assert "secret_tracker" not in fetched
        assert "[the v2 API](https://docs.example.com/v2/api)" in fetched
        assert '"count": 42' in fetched

        # JS-only SPA gracefully hints agent to switch to browser_tabs / browser_interact
        spa_out = await web.fetch("https://spa.example.com/")
        assert "browser_tabs" in spa_out

        # SSRF & sandbox safety enforcement
        ssrf_err = await web.fetch("http://169.254.169.254/latest/meta-data/")
        assert "Blocked" in ssrf_err
        scheme_err = await web.fetch("file:///etc/passwd")
        assert "Only http/https URLs" in scheme_err

        # Cache suppresses duplicate HTTP request
        pre_count = len(requests_seen)
        await web.fetch("https://docs.example.com/guide")
        assert len(requests_seen) == pre_count

        disabled = WebResearchClient(sandbox=SandboxSettings(internet_enabled=False))
        assert "disabled" in await disabled.search("anything")
        docker_off = WebResearchClient(
            sandbox=SandboxSettings(mode="docker", docker_network_disabled=True)
        )
        assert "Docker" in await docker_off.fetch("https://docs.example.com/guide")
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_triage_and_agent_runtime_run_web_research_without_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Orriven triage & AgentRuntime run web_search/web_fetch concurrently without GUI."""
    db = Database(tmp_path / "triage_web.db")
    await db.initialize()
    try:
        cfg = OrrivenSettings(home_dir=tmp_path / "home")
        seen_tools_in_chat: list[str] = []
        turn = 0

        async def _triage_transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            nonlocal turn
            turn += 1
            if turn == 1:
                seen_tools_in_chat.extend(
                    str(t.get("function", {}).get("name")) for t in (tools or [])
                )
                return LLMResponse(
                    model=model,
                    tier="architect",
                    content="",
                    raw_tool_calls=[
                        {
                            "id": "ws_1",
                            "name": "web_search",
                            "arguments": {"query": "Python 3.13 release highlights"},
                        }
                    ],
                )
            return LLMResponse(
                model=model,
                tier="architect",
                content=json.dumps(
                    {
                        "intent": "chat",
                        "domain": "research",
                        "reply": "Python 3.13 introduced free-threaded mode and JIT experiments.",
                    }
                ),
            )

        async def _fake_search(
            self: WebResearchClient, query: str = "", **kwargs: Any
        ) -> str:
            return (
                f"1. [duckduckgo] Python 3.13 Release\n"
                f"   URL: https://python.org/3.13\n   {query}"
            )

        monkeypatch.setattr(WebResearchClient, "search", _fake_search)
        orch = Orchestrator(
            settings=cfg,
            db=db,
            llm=LLMRouter(cfg.llm, transport=_triage_transport),
            event_bus=EventBus(),
        )
        res = await orch.triage_or_converse(
            session_id="ses_web",
            project_root=tmp_path,
            user_message="What was new in Python 3.13?",
            requested_domain="general",
        )
        assert "web_search" in seen_tools_in_chat
        assert "web_fetch" in seen_tools_in_chat
        assert res["intent"] == "chat"
        assert "Python 3.13" in res["reply"]

        # Verify AgentRuntime runs web_search + web_fetch concurrently in a single parallel wave
        waves = AgentRuntime._partition_tool_waves(
            [
                {"id": "1", "name": "web_search", "arguments": {"query": "q1"}},
                {"id": "2", "name": "web_fetch", "arguments": {"url": "https://a.example"}},
                {"id": "3", "name": "web_fetch", "arguments": {"url": "https://b.example"}},
                {"id": "4", "name": "submit_work", "arguments": {"summary": "done"}},
            ]
        )
        assert [[c["id"] for c in w] for w in waves] == [["1", "2", "3"], ["4"]]

        class _SlowWeb(WebResearchClient):
            async def search(self, query: str = "", **kwargs: Any) -> str:
                await asyncio.sleep(0.25)
                return "search_ok"

            async def fetch(self, url: str = "", **kwargs: Any) -> str:
                await asyncio.sleep(0.25)
                return "fetch_ok"

        run = TaskRun(goal="Research fast", domain="research", project_root=str(tmp_path))
        await db.create_task_run(run)
        node = TaskNode(
            task_run_id=run.task_run_id,
            title="Fast parallel research",
            description="Search and fetch docs without browser.",
            category="research_analysis",
        )
        await db.upsert_task_node(node)
        bp = AgentBlueprint(
            name="fast-researcher",
            chosen_name="Astra",
            category="research_analysis",
            system_prompt="Be thorough.",
            allowed_tools=list(DEFAULT_ALLOWED_TOOLS),
        )
        await db.upsert_blueprint(bp)
        inst = AgentInstance(
            task_run_id=run.task_run_id,
            blueprint_id=bp.blueprint_id,
            display_name="Astra",
            category="research_analysis",
            workspace_path=str(tmp_path),
        )
        await db.upsert_instance(inst)

        step_num = 0

        async def _agent_transport(
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
            tools: list[dict[str, Any]] | None = None,
        ) -> LLMResponse:
            nonlocal step_num
            step_num += 1
            if step_num == 1:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content=json.dumps({"role_fit_score": 0.9, "epistemic_confidence": 0.9}),
                    usage=TokenUsage(total_tokens=15),
                )
            if step_num == 2:
                return LLMResponse(
                    model=model,
                    tier="specialist",
                    content="",
                    raw_tool_calls=[
                        {
                            "id": "w1",
                            "name": "web_search",
                            "arguments": {"query": "fast research"},
                        },
                        {
                            "id": "w2",
                            "name": "web_fetch",
                            "arguments": {"url": "https://a.example"},
                        },
                        {
                            "id": "w3",
                            "name": "web_fetch",
                            "arguments": {"url": "https://b.example"},
                        },
                        {
                            "id": "w4",
                            "name": "submit_work",
                            "arguments": {"summary": "Researched fast"},
                        },
                    ],
                    usage=TokenUsage(total_tokens=20),
                )
            return LLMResponse(model=model, tier="specialist", content="done")

        rt = AgentRuntime(
            db=db,
            llm=LLMRouter(cfg.llm, transport=_agent_transport),
            event_bus=EventBus(),
            comms=CommsBus(db=db, event_bus=EventBus()),
            blackboard=Blackboard(run.task_run_id),
            sandbox=SandboxSettings(),
            web_research=_SlowWeb(sandbox=SandboxSettings()),
        )
        t0 = time.perf_counter()
        result = await rt.execute_node(
            task_run_id=run.task_run_id,
            node=node,
            blueprint=bp,
            instance=inst,
            workspace_dir=tmp_path,
            neuro_signal=NeuroControlSignal(),
        )
        elapsed = time.perf_counter() - t0
        assert result.completed is True
        assert elapsed < 0.55
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_browser_hub_multi_window_locking_tiling_and_full_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BrowserHub supports isolated multi-window agents, OS + DOM locking, tiling & full actions."""
    cdp = _MockMultiWindowCDPServer()
    await cdp.start()
    os_lock_calls: list[tuple[int, bool]] = []
    monkeypatch.setattr(
        pc_browser,
        "_win_list_browser_windows",
        lambda hint="", pid_hint=None: [
            {
                "hwnd": 7001,
                "pid": 999,
                "class": "Chrome_WidgetWin_1",
                "title": "Page 1",
                "left": 0,
                "top": 0,
                "width": 800,
                "height": 600,
            },
            {
                "hwnd": 7002,
                "pid": 999,
                "class": "Chrome_WidgetWin_1",
                "title": "Page 2",
                "left": 50,
                "top": 50,
                "width": 800,
                "height": 600,
            },
            {
                "hwnd": 9999,
                "pid": 111,
                "class": "Chrome_WidgetWin_1",
                "title": "Orriven Workbench",
                "left": 0,
                "top": 0,
                "width": 1200,
                "height": 800,
            },
        ],
    )
    monkeypatch.setattr(
        pc_browser,
        "_win_set_window_enabled",
        lambda hwnd, enabled: (os_lock_calls.append((hwnd, enabled)) or True),
    )

    upload_file = tmp_path / "report.txt"
    upload_file.write_text("upload payload", encoding="utf-8")

    try:
        bb = Blackboard("run_win", persist_path=tmp_path / "bb.json")
        hub = BrowserHub(
            sandbox=SandboxSettings(
                browser_remote_url=cdp.base_url,
                browser_lock_user_input=True,
                browser_lock_mode="full",
            ),
            blackboard=bb,
            event_bus=EventBus(),
            task_run_id="run_win",
            artifacts_dir=tmp_path / "shots",
        )

        # Two agents concurrently open two dedicated, user-locked isolated windows
        w1_out, w2_out = await asyncio.gather(
            hub.tabs(
                "open_window",
                agent_id="agt_1",
                agent_name="Kestrel",
                url="https://app.example.com/form",
                note="Form agent",
                isolated=True,
                exclusive=True,
            ),
            hub.tabs(
                "open_window",
                agent_id="agt_2",
                agent_name="Vesper",
                url="https://docs.example.com/api",
                note="Docs agent",
                isolated=True,
                exclusive=True,
            ),
        )
        assert "LOCKED:full" in w1_out
        assert "LOCKED:full" in w2_out
        assert any(m == "Target.createBrowserContext" for m, _ in cdp.browser_methods)
        assert any(
            m == "Target.createTarget" and p.get("newWindow") is True
            for m, p in cdp.browser_methods
        )

        windows_bb = json.loads(bb.get("browser_windows") or "[]")
        assert len(windows_bb) == 2
        assert all(w["user_locked"] and w["owned_by_orriven"] for w in windows_bb)
        assert (7001, False) in os_lock_calls or (7002, False) in os_lock_calls
        # Orriven Workbench HWND 9999 must NEVER be locked
        assert not any(h == 9999 for h, _ in os_lock_calls)

        # Exclusive lock prevents Agent 2 from mutating Agent 1's tab
        denied = await hub.interact(
            "click", agent_id="agt_2", agent_name="Vesper", tab_id="tab_1", ref="e1", wait_ms=0
        )
        assert "exclusively held" in denied

        # Full interactive controls work while window is locked (shield bypassed around input)
        hover_out = await hub.interact(
            "hover",
            agent_id="agt_1",
            agent_name="Kestrel",
            tab_id="tab_1",
            ref="e1",
            wait_ms=0,
        )
        assert "Tab: tab_1" in hover_out
        dbl_out = await hub.interact(
            "double_click",
            agent_id="agt_1",
            agent_name="Kestrel",
            tab_id="tab_1",
            ref="e1",
            wait_ms=0,
        )
        assert "Tab: tab_1" in dbl_out
        sel_out = await hub.interact(
            "select_option",
            agent_id="agt_1",
            agent_name="Kestrel",
            tab_id="tab_1",
            ref="e2",
            value="pro",
        )
        assert "Pro Tier" in sel_out
        up_out = await hub.interact(
            "upload_file",
            agent_id="agt_1",
            agent_name="Kestrel",
            tab_id="tab_1",
            selector="input[type='file']",
            file_paths=[str(upload_file)],
        )
        assert "Attached 1 file(s)" in up_out
        ext_out = await hub.interact(
            "extract",
            agent_id="agt_2",
            agent_name="Vesper",
            tab_id="tab_2",
            extract_mode="markdown",
        )
        assert "Clean extracted article body" in ext_out
        ck_out = await hub.interact(
            "cookies",
            agent_id="agt_1",
            agent_name="Kestrel",
            tab_id="tab_1",
            value="get",
        )
        assert "session_pref" in ck_out
        vp_out = await hub.interact(
            "set_viewport",
            agent_id="agt_1",
            agent_name="Kestrel",
            tab_id="tab_1",
            width=390,
            height=844,
        )
        assert "390x844" in vp_out

        # Tile multiple windows side-by-side cleanly
        tile_out = await hub.tabs("tile_windows", agent_id="agt_1", agent_name="Kestrel")
        assert "Tiled 2 browser window(s)" in tile_out
        assert len(cdp.bound_history) >= 2

        # Closing unlocks all OS HWNDs cleanly
        await hub.close()
        assert any(enabled is True for _, enabled in os_lock_calls)
    finally:
        await cdp.stop()


@pytest.mark.asyncio
async def test_browser_window_control_api_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Server exposes /api/browser/* endpoints to inspect, lock/unlock, tile, focus & close."""
    cdp = _MockMultiWindowCDPServer()
    await cdp.start()
    monkeypatch.setattr(pc_browser, "_win_list_browser_windows", lambda *a, **k: [])
    monkeypatch.setattr(pc_browser, "_win_set_window_enabled", lambda *a, **k: True)

    cfg = OrrivenSettings(home_dir=tmp_path / "home")
    app = create_app(cfg, llm_router=LLMRouter(cfg.llm), default_project_root=tmp_path)
    try:
        with TestClient(app) as client:
            orch: Orchestrator = app.state.orchestrator
            hub = BrowserHub(
                sandbox=SandboxSettings(
                    browser_remote_url=cdp.base_url,
                    browser_lock_user_input=True,
                ),
                task_run_id="run_api",
            )
            orch.last_browser_hub = hub
            await hub.tabs(
                "open_window",
                agent_id="agt_ui",
                agent_name="Astra",
                url="https://example.com",
            )

            st = client.get("/api/browser/state")
            assert st.status_code == 200
            data = st.json()
            assert data["connected"] is True
            assert data["locked_count"] == 1
            wid = data["windows"][0]["window_id"]

            unlocked = client.post(
                f"/api/browser/windows/{wid}/lock",
                json={"locked": False, "mode": "unlocked"},
            )
            assert unlocked.status_code == 200
            assert unlocked.json()["user_locked"] is False

            relocked = client.post(
                f"/api/browser/windows/{wid}/lock",
                json={"locked": True, "mode": "page"},
            )
            assert relocked.status_code == 200
            assert relocked.json()["user_locked"] is True
            assert relocked.json()["lock_mode"] == "page"

            focused = client.post(f"/api/browser/windows/{wid}/focus")
            assert focused.status_code == 200

            tiled = client.post("/api/browser/tile")
            assert tiled.status_code == 200
            assert len(tiled.json()["windows"]) == 1

            unlock_all = client.post("/api/browser/unlock-all")
            assert unlock_all.status_code == 200
            assert unlock_all.json()["unlocked"] == 1

            closed = client.post(f"/api/browser/windows/{wid}/close")
            assert closed.status_code == 200
            assert closed.json()["status"] == "closed"

            missing = client.post("/api/browser/windows/nope/lock", json={"locked": False})
            assert missing.status_code == 404

            # Verify new sandbox toggles persist via settings endpoint
            saved = client.patch(
                "/api/settings",
                json={
                    "sandbox": {
                        "internet_enabled": False,
                        "browser_lock_user_input": False,
                        "browser_lock_mode": "page",
                    }
                },
            )
            assert saved.status_code == 200
            sb = saved.json()["sandbox"]
            assert sb["internet_enabled"] is False
            assert sb["browser_lock_user_input"] is False
            assert sb["browser_lock_mode"] == "page"
            await hub.close()
    finally:
        await cdp.stop()
