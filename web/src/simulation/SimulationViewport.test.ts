import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SimulationCustomHud } from "./SimulationCustomHud";
import { SimulationViewport } from "./SimulationViewport";
import type { CustomHudSpec, SimulationEventLike } from "./types";

describe("SimulationViewport & SimulationCustomHud", () => {
  it("renders zero hardcoded corner HUDs or viewport controls when custom_hud is absent", () => {
    const events: SimulationEventLike[] = [
      {
        event_id: "se_1",
        event_type: "simulation_environment",
        source_id: "orriven",
        summary: "Wycham world",
        payload: {
          title: "County of Wycham",
          biome: "custom",
          view_mode: "2d",
          metrics: { treasury: 420 },
        },
        timestamp: "2026-12-02T00:00:00Z",
      },
      {
        event_id: "se_2",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "Tick 1",
        payload: {
          tick: 1,
          entities: [{ id: "moore", kind: "estate", label: "Moore", x: 0, y: 0, z: 0 }],
          metrics: { grain_bu: 642 },
        },
        timestamp: "2026-12-02T00:00:01Z",
      },
    ];

    const html = renderToStaticMarkup(
      createElement(SimulationViewport, {
        events,
        themeMode: "dark",
        viewModeOverride: "2d",
        controlBusy: false,
        onControlSimulation: () => undefined,
      })
    );

    expect(html).toContain('data-testid="simulation-viewport"');
    expect(html).toContain('data-testid="simulation-2d-canvas"');
    expect(html).not.toContain('data-role="simulation-hud"');
    expect(html).not.toContain("Follow Orriven");
    expect(html).not.toContain("Zoom in 2D canvas");
    expect(html).not.toContain("Apply Rules");
    expect(html).not.toContain("Overseer Probe");
  });

  it("places author-defined custom_hud panels cleanly in corners and renders collapsible tables", () => {
    const customHud: CustomHudSpec = {
      theme: { preset: "parchment" },
      panels: [
        {
          id: "ledger_panel",
          title: "Estates Ledger",
          anchor: "top-left",
          controls: [
            {
              id: "estates_tbl",
              type: "table",
              label: "Holdings",
              columns: ["Estate", "Barony", "Grain (bu)"],
              rows: [["Moore", "Blackridge", 642]],
            },
          ],
        },
        {
          id: "date_panel",
          title: "Chronicle",
          anchor: "bottom-right",
          controls: [{ id: "date_badge", type: "text", content: "Year 1241, Spring" }],
        },
      ],
    };

    const html = renderToStaticMarkup(
      createElement(SimulationCustomHud, {
        customHud,
        parameters: {},
        metrics: {},
        onRunSimControl: () => undefined,
      })
    );

    expect(html).toContain("left-3 top-3");
    expect(html).toContain("right-3 bottom-3");
    expect(html).not.toContain("bottom-24");
    expect(html).not.toContain("bottom-14");
    expect(html).toContain("Estates Ledger");
    expect(html).toContain("Grain (bu)");
    expect(html).toContain("Blackridge");
    expect(html).toContain("Year 1241, Spring");
  });
});
