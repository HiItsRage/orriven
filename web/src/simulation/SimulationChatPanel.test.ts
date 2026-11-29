import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { simApi } from "./api";
import { SimulationChatPanel } from "./SimulationChatPanel";
import type { SimulationLiveTurnState, SimulationMessageRecord } from "./types";

describe("SimulationChatPanel & simApi streaming", () => {
  it("renders optimistic user messages immediately and streams steps + draft prose live", () => {
    const nowIso = new Date().toISOString();
    const pendingUser: SimulationMessageRecord = {
      message_id: "local_pending_1",
      sim_id: "sim_live",
      role: "user",
      content: "Create a tidal coral reef ecosystem",
      created_at: nowIso,
      pending: true,
    };
    const liveTurn: SimulationLiveTurnState = {
      simId: "sim_live",
      status: "typing",
      steps: [
        {
          step_id: "reason_0",
          kind: "thinking",
          label: "Analyzed request",
          status: "done",
        },
        {
          step_id: "tool_0_0",
          kind: "acting",
          label: "sim_design_world: Tidal Coral Reef",
          status: "running",
        },
      ],
      draftReply: "Building **Tidal Coral Reef** with tidal currents",
    };

    const html = renderToStaticMarkup(
      createElement(SimulationChatPanel, {
        simulation: null,
        messages: [pendingUser],
        runs: [],
        liveTurn,
        busy: true,
        onSendMessage: () => undefined,
        onCancelRun: () => undefined,
      })
    );

    expect(html).toContain("Create a tidal coral reef ecosystem");
    expect(html).toContain("Sending...");
    expect(html).toContain("typing...");
    expect(html).toContain("Analyzed request");
    expect(html).toContain("sim_design_world: Tidal Coral Reef");
    expect(html).toContain("Building");
    expect(html).toContain(">Tidal Coral Reef</strong>");
    expect(html).not.toContain("Spin up a world");
  });

  it("parses user_saved, structured & legacy steps, typing_delta, typing_reset, and done across chunk boundaries", async () => {
    const encoder = new TextEncoder();
    const ts = new Date().toISOString();
    const sse = [
      `data: ${JSON.stringify({
        type: "user_saved",
        message: {
          message_id: "sm_u1",
          sim_id: "sim_1",
          role: "user",
          content: "Build orbital belt",
          created_at: ts,
        },
      })}`,
      `data: ${JSON.stringify({ type: "step", label: "Legacy thinking step" })}`,
      `data: ${JSON.stringify({ type: "typing_delta", delta: "Temp preamble" })}`,
      `data: ${JSON.stringify({ type: "typing_reset" })}`,
      `data: ${JSON.stringify({
        type: "step",
        step_id: "tool_1",
        kind: "acting",
        label: "sim_design_world: Orbital Belt",
        status: "done",
      })}`,
      `data: ${JSON.stringify({ type: "typing_delta", delta: "Orbital belt ready." })}`,
      `data: ${JSON.stringify({ type: "done", simulation: { sim_id: "sim_1" }, events: [] })}`,
    ].join("\r\n\r\n");

    const splitAt = Math.floor(sse.length / 2);
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(sse.slice(0, splitAt)));
        controller.enqueue(encoder.encode(sse.slice(splitAt)));
        controller.close();
      },
    });

    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(stream, { status: 200 })));

    const eventsSeen: string[] = [];
    let draft = "";
    let stepLabels: string[] = [];

    await simApi.streamMessage("sim_1", "Build orbital belt", {
      onUserSaved: (m) => eventsSeen.push(`user:${m.message_id}`),
      onStep: (st) => {
        stepLabels = [...stepLabels, `${st.kind}:${st.status}:${st.label}`];
      },
      onTypingDelta: (delta) => {
        draft += delta;
      },
      onTypingReset: () => {
        draft = "";
      },
      onDone: () => eventsSeen.push("done"),
    });

    vi.unstubAllGlobals();

    expect(eventsSeen).toEqual(["user:sm_u1", "done"]);
    expect(stepLabels).toEqual([
      "thinking:running:Legacy thinking step",
      "acting:done:sim_design_world: Orbital Belt",
    ]);
    expect(draft).toBe("Orbital belt ready.");
  });
});
