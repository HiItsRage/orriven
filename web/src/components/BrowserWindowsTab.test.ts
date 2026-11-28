import { describe, expect, it } from "vitest";
import { summarizeBrowserState } from "./BrowserWindowsTab";
import type { BrowserStatePayload } from "../types/orriven";

describe("summarizeBrowserState", () => {
  it("handles null and empty payloads", () => {
    expect(summarizeBrowserState(null)).toEqual({
      windowCount: 0,
      tabCount: 0,
      lockedCount: 0,
      hasLockedWindows: false,
    });
  });

  it("summarizes multiple controlled windows, tabs, and locked counts", () => {
    const payload: BrowserStatePayload = {
      connected: true,
      browser: "chrome",
      engine: "chromium",
      locked_count: 1,
      windows: [
        {
          window_id: "win_1",
          title: "Docs Window",
          browser: "chrome",
          engine: "chromium",
          owned_by_orriven: true,
          user_locked: true,
          lock_mode: "auto",
          owner_id: "agt_1",
          owner_name: "Kestrel",
          note: "Inspect docs",
          bounds: {},
          tab_ids: ["tab_1", "tab_2"],
          active_tab_id: "tab_1",
          tabs: [],
        },
        {
          window_id: "win_2",
          title: "App Preview",
          browser: "chrome",
          engine: "chromium",
          owned_by_orriven: true,
          user_locked: false,
          lock_mode: "unlocked",
          owner_id: "agt_2",
          owner_name: "Vesper",
          note: "Check checkout",
          bounds: {},
          tab_ids: ["tab_3"],
          active_tab_id: "tab_3",
          tabs: [],
        },
      ],
      tabs: [
        {
          tab_id: "tab_1",
          window_id: "win_1",
          title: "Docs",
          url: "https://example.com/docs",
          owner_name: "Kestrel",
          note: "",
          user_locked: true,
        },
        {
          tab_id: "tab_2",
          window_id: "win_1",
          title: "API",
          url: "https://example.com/api",
          owner_name: "Kestrel",
          note: "",
          user_locked: true,
        },
        {
          tab_id: "tab_3",
          window_id: "win_2",
          title: "App",
          url: "https://example.com/app",
          owner_name: "Vesper",
          note: "",
          user_locked: false,
        },
      ],
    };

    expect(summarizeBrowserState(payload)).toEqual({
      windowCount: 2,
      tabCount: 3,
      lockedCount: 1,
      hasLockedWindows: true,
    });
  });
});
