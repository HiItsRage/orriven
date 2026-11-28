import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { CommandPalette } from "./CommandPalette";

describe("CommandPalette", () => {
  it("renders nothing when closed", () => {
    const html = renderToStaticMarkup(
      createElement(CommandPalette, {
        open: false,
        sessionId: "ses_1",
        navItems: [{ id: "overview", label: "Overview" }],
        sessions: [],
        themeMode: "dark",
        show3D: true,
        showLabels: true,
        fileSidebarOpen: true,
        isRunning: false,
        canRetryFailed: false,
        canCompactMemory: false,
        hasActiveSession: true,
        hasActiveRun: false,
        onClose: () => undefined,
        onSelectNav: () => undefined,
        onSwitchSession: () => undefined,
        onOpenFile: () => undefined,
        onCreateSession: () => undefined,
        onToggleTheme: () => undefined,
        onToggleShow3D: () => undefined,
        onToggleLabels: () => undefined,
        onToggleFiles: () => undefined,
        onCompactMemory: () => undefined,
        onCancelRun: () => undefined,
      })
    );
    expect(html).toBe("");
  });

  it("renders navigation, session, export, and retry commands when open", () => {
    const html = renderToStaticMarkup(
      createElement(CommandPalette, {
        open: true,
        sessionId: "ses_1",
        navItems: [
          { id: "overview", label: "Overview" },
          { id: "memory", label: "Memory" },
        ],
        sessions: [
          {
            session_id: "ses_1",
            title: "Main Repo",
            source_type: "local",
            project_root: "E:/Projects/orriven",
            focus_file: null,
            github_url: null,
            github_branch: null,
            autonomy: "auto",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
        themeMode: "dark",
        show3D: true,
        showLabels: true,
        fileSidebarOpen: false,
        isRunning: false,
        canRetryFailed: true,
        canCompactMemory: true,
        hasActiveSession: true,
        hasActiveRun: true,
        onClose: () => undefined,
        onSelectNav: () => undefined,
        onSwitchSession: () => undefined,
        onOpenFile: () => undefined,
        onCreateSession: () => undefined,
        onToggleTheme: () => undefined,
        onToggleShow3D: () => undefined,
        onToggleLabels: () => undefined,
        onToggleFiles: () => undefined,
        onCompactMemory: () => undefined,
        onCancelRun: () => undefined,
        onRetryFailed: () => undefined,
        onExportSessionMd: () => undefined,
        onExportRunMd: () => undefined,
      })
    );
    expect(html).toContain("Command Palette");
    expect(html).toContain("Go to Memory");
    expect(html).toContain("Switch session: Main Repo");
    expect(html).toContain("Compact Chat Memory");
    expect(html).toContain("Retry Failed DAG Nodes");
    expect(html).toContain("Export Session Report (Markdown)");
    expect(html).toContain("Export Active Run Bundle (Markdown)");
  });
});
