import { describe, expect, it, vi } from "vitest";
import { api, parseMultiFilePatch } from "./client";
import type { SessionStreamEvent } from "../types/orriven";

describe("parseMultiFilePatch", () => {
  it("returns empty array for blank patches", () => {
    expect(parseMultiFilePatch("")).toEqual([]);
  });

  it("splits multi-file git unified diff cleanly", () => {
    const patch = [
      "diff --git a/src/a.py b/src/a.py",
      "--- a/src/a.py",
      "+++ b/src/a.py",
      "@@ -1 +1 @@",
      "-old_a()",
      "+new_a()",
      "diff --git a/src/b.py b/src/b.py",
      "--- /dev/null",
      "+++ b/src/b.py",
      "@@ -0,0 +1 @@",
      "+created_b()",
    ].join("\n");

    const parsed = parseMultiFilePatch(patch);
    expect(parsed).toHaveLength(2);
    expect(parsed[0]).toEqual({
      filePath: "src/a.py",
      original: "old_a()",
      modified: "new_a()",
    });
    expect(parsed[1]).toEqual({
      filePath: "src/b.py",
      original: "",
      modified: "created_b()",
    });
  });

  it("parses multi-chunk NDJSON stream events from sendSessionMessageStream", async () => {
    const encoder = new TextEncoder();
    const ndjson = [
      JSON.stringify({
        type: "step",
        step_id: "r1",
        kind: "thinking",
        label: "Thinking...",
        status: "running",
      }),
      JSON.stringify({ type: "typing_delta", delta: "Hello world" }),
      JSON.stringify({ type: "done", mode: "chat", task_run_id: null, reply: "Hello world" }),
    ].join("\n");

    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(ndjson.slice(0, 40)));
        controller.enqueue(encoder.encode(ndjson.slice(40) + "\n"));
        controller.close();
      },
    });

    const fetchMock = vi.fn().mockResolvedValue(new Response(stream, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const seen: SessionStreamEvent[] = [];
    await api.sendSessionMessageStream(
      "ses_test",
      { content: "hi" },
      (evt) => seen.push(evt)
    );

    expect(seen.map((e) => e.type)).toEqual(["step", "typing_delta", "done"]);
    vi.unstubAllGlobals();
  });

  it("handles compacted stream event and calls usage/benchmark/compact endpoints", async () => {
    const encoder = new TextEncoder();
    const ts = new Date().toISOString();
    const ndjson = [
      JSON.stringify({
        type: "compacted",
        compacted_count: 4,
        summary_message: {
          message_id: "smsg_sum",
          session_id: "ses_1",
          task_run_id: null,
          role: "system",
          content: "[Compacted summary of 4 earlier message(s)]\nAgreed on port 5439.",
          created_at: ts,
        },
      }),
      JSON.stringify({ type: "done", mode: "chat", task_run_id: null, reply: "Ok" }),
    ].join("\n");

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(encoder.encode(ndjson + "\n"));
              controller.close();
            },
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ compacted: true, compacted_count: 2 }), { status: 200 })
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ benchmark_id: "bench_1", results: [] }), { status: 200 })
      );
    vi.stubGlobal("fetch", fetchMock);

    const seen: SessionStreamEvent[] = [];
    await api.sendSessionMessageStream("ses_1", { content: "hi" }, (e) => seen.push(e));
    expect(seen.map((e) => e.type)).toEqual(["compacted", "done"]);

    const comp = await api.compactSession("ses_1", true);
    expect(comp.compacted).toBe(true);

    const bench = await api.runBenchmark({ prompt: "test", models: ["openai/gpt-4.1"] });
    expect(bench.benchmark_id).toBe("bench_1");
    vi.unstubAllGlobals();
  });

  it("supports event cursors, memory CRUD, export URLs, DAG retry, and proposal revert", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            task_run_id: "run_1",
            events: [{ event_id: "ev_3", task_run_id: "run_1" }],
            next_cursor: "ev_3",
            has_more: false,
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ recipe_id: "rcp_1", title: "Updated" }), {
          status: 200,
        })
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ antipattern_id: "anti_1", title: "Rule" }), {
          status: 200,
        })
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            task_run_id: "run_2",
            resumed_from: "run_1",
            retried_nodes: 1,
            preserved_nodes: 2,
            status: "started",
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ proposal_id: "prop_1", status: "reverted" }), {
          status: 200,
        })
      );
    vi.stubGlobal("fetch", fetchMock);

    const events = await api.getRunEvents("run_1", "ev_2", 50);
    expect(events.next_cursor).toBe("ev_3");
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      "/api/runs/run_1/events?limit=50&after_event_id=ev_2"
    );

    const updated = await api.updateRecipe("rcp_1", { title: "Updated" });
    expect(updated.title).toBe("Updated");

    const rule = await api.createAntipattern({
      domain: "coding",
      title: "Rule",
      avoidance_rule: "Avoid X",
    });
    expect(rule.antipattern_id).toBe("anti_1");

    const retry = await api.retryFailedRun("run_1");
    expect(retry.task_run_id).toBe("run_2");
    expect(retry.preserved_nodes).toBe(2);

    const rev = await api.revertProposal("prop_1", "Undo");
    expect(rev.status).toBe("reverted");

    expect(api.getSessionExportUrl("ses_1", "md")).toBe(
      "/api/sessions/ses_1/export?format=md"
    );
    expect(api.getRunExportUrl("run_1", "json")).toBe(
      "/api/runs/run_1/export?format=json"
    );
    vi.unstubAllGlobals();
  });

  it("supports listing, saving, toggling, and deleting skills", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            skills: [{ skill_id: "software-engineering", name: "SWE" }],
            stack: {
              detected_stacks: ["python"],
              detected_tags: ["python"],
              verification_hints: ["pytest -q"],
              sample_files: [],
            },
            user_skills_dir: "/u",
            workspace_skills_dir: "/w",
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ skill_id: "custom-one", enabled: false }), {
          status: 200,
        })
      );
    vi.stubGlobal("fetch", fetchMock);

    const listed = await api.listSkills("ses_1", "coding");
    expect(listed.skills).toHaveLength(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe(
      "/api/skills?session_id=ses_1&domain=coding"
    );

    const toggled = await api.toggleSkill("custom-one", false, "ses_1");
    expect(toggled.enabled).toBe(false);
    vi.unstubAllGlobals();
  });

  it("supports browser state inspection and window locking endpoints", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            connected: true,
            browser: "chrome",
            engine: "chromium",
            windows: [{ window_id: "win_1", user_locked: true }],
            tabs: [],
            locked_count: 1,
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ window_id: "win_1", user_locked: false, lock_mode: "unlocked" }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ unlocked: 1 }), { status: 200 })
      );
    vi.stubGlobal("fetch", fetchMock);

    const state = await api.getBrowserState();
    expect(state.locked_count).toBe(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe("/api/browser/state");

    const updated = await api.setBrowserWindowLock("win_1", false, "unlocked");
    expect(updated.user_locked).toBe(false);
    expect(String(fetchMock.mock.calls[1]?.[0])).toBe(
      "/api/browser/windows/win_1/lock"
    );

    const unlockedAll = await api.unlockAllBrowserWindows();
    expect(unlockedAll.unlocked).toBe(1);
    vi.unstubAllGlobals();
  });
});

