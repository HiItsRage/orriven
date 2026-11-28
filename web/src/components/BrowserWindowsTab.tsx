import {
  ExternalLink,
  Globe,
  LayoutGrid,
  Lock,
  RefreshCw,
  Unlock,
  X,
} from "lucide-react";
import type { BrowserStatePayload } from "../types/orriven";

export function summarizeBrowserState(state: BrowserStatePayload | null): {
  windowCount: number;
  tabCount: number;
  lockedCount: number;
  hasLockedWindows: boolean;
} {
  if (!state) {
    return {
      windowCount: 0,
      tabCount: 0,
      lockedCount: 0,
      hasLockedWindows: false,
    };
  }
  const lockedCount =
    typeof state.locked_count === "number"
      ? state.locked_count
      : state.windows.filter((w) => w.user_locked).length;
  return {
    windowCount: state.windows.length,
    tabCount: state.tabs.length,
    lockedCount,
    hasLockedWindows: lockedCount > 0,
  };
}

interface BrowserWindowsTabProps {
  state: BrowserStatePayload | null;
  busy?: boolean;
  onRefresh: () => void;
  onToggleLock: (windowId: string, nextLocked: boolean) => void;
  onUnlockAll: () => void;
  onTileWindows: () => void;
  onFocusWindow: (windowId: string) => void;
  onCloseWindow: (windowId: string) => void;
}

export function BrowserWindowsTab({
  state,
  busy = false,
  onRefresh,
  onToggleLock,
  onUnlockAll,
  onTileWindows,
  onFocusWindow,
  onCloseWindow,
}: BrowserWindowsTabProps) {
  const summary = summarizeBrowserState(state);

  return (
    <div className="flex h-full flex-col bg-[var(--bg-canvas)]">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]/60 px-4 py-1.5 text-[11.5px]">
        <div className="flex items-center gap-2 text-[var(--text-secondary)]">
          <Globe className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
          <span className="font-medium text-[var(--text-primary)]">
            {state?.connected
              ? `${state.browser || state.engine} (${state.engine})`
              : "No active browser automation session"}
          </span>
          <span className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-1.5 py-0 text-[10px]">
            {summary.windowCount} window{summary.windowCount === 1 ? "" : "s"} ·{" "}
            {summary.tabCount} tab{summary.tabCount === 1 ? "" : "s"}
          </span>
          {summary.hasLockedWindows && (
            <span className="mono rounded border border-[var(--signal-teal)]/45 bg-[var(--signal-teal-soft)] px-1.5 py-0 text-[10px] font-medium text-[var(--signal-teal)]">
              {summary.lockedCount} LOCKED
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {summary.hasLockedWindows && (
            <button
              type="button"
              disabled={busy}
              onClick={onUnlockAll}
              className="orr-btn-secondary h-6 gap-1 border-amber-400/40 bg-amber-500/10 px-2 text-[11px] text-amber-300 hover:bg-amber-500/20"
            >
              <Unlock className="h-3 w-3" />
              <span>Unlock All</span>
            </button>
          )}
          {summary.windowCount > 1 && (
            <button
              type="button"
              disabled={busy}
              onClick={onTileWindows}
              className="orr-btn-secondary h-6 gap-1 px-2 text-[11px]"
            >
              <LayoutGrid className="h-3 w-3" />
              <span>Tile Windows</span>
            </button>
          )}
          <button
            type="button"
            disabled={busy}
            onClick={onRefresh}
            aria-label="Refresh browser state"
            className="orr-btn-secondary h-6 gap-1 px-2 text-[11px]"
          >
            <RefreshCw className="h-3 w-3" />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-auto p-3">
        {!state || state.windows.length === 0 ? (
          <div className="flex h-full items-center justify-center text-center text-[12px] text-[var(--text-muted)]">
            No active browser windows — interactive sessions appear here when agents open a browser.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-2">
            {state.windows.map((win) => (
              <div
                key={win.window_id}
                data-testid={`browser-window-${win.window_id}`}
                className="flex flex-col gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-panel)] p-2.5 text-[12px]"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0 flex items-center gap-2">
                    <span className="mono shrink-0 rounded bg-[var(--bg-canvas)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                      {win.window_id}
                    </span>
                    <span className="truncate font-semibold text-[var(--text-primary)]">
                      {win.title || "Orriven Window"}
                    </span>
                    {win.owner_name && (
                      <span className="mono shrink-0 rounded border border-[var(--accent)]/35 bg-[var(--accent-soft)] px-1.5 py-0 text-[10px] text-[var(--accent)]">
                        {win.owner_name}
                      </span>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onToggleLock(win.window_id, !win.user_locked)}
                      title={
                        win.user_locked
                          ? "Unlock user mouse & keyboard on this window"
                          : "Lock user input on this Orriven window"
                      }
                      className={`inline-flex h-6 items-center gap-1 rounded border px-2 text-[10.5px] font-medium transition-colors ${
                        win.user_locked
                          ? "border-[var(--signal-teal)]/45 bg-[var(--signal-teal-soft)] text-[var(--signal-teal)] hover:bg-[var(--signal-teal)]/20"
                          : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      {win.user_locked ? (
                        <>
                          <Lock className="h-3 w-3" />
                          <span>Locked</span>
                        </>
                      ) : (
                        <>
                          <Unlock className="h-3 w-3" />
                          <span>Lock</span>
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onFocusWindow(win.window_id)}
                      title="Bring window to front"
                      className="inline-flex h-6 w-6 items-center justify-center rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    >
                      <ExternalLink className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onCloseWindow(win.window_id)}
                      title="Unlock and close window"
                      className="inline-flex h-6 w-6 items-center justify-center rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-muted)] hover:text-[var(--status-error)]"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                </div>

                {win.tabs.length > 0 && (
                  <div className="space-y-1 border-t border-[var(--border-hairline)] pt-1.5">
                    {win.tabs.map((tab) => (
                      <div
                        key={tab.tab_id}
                        className="flex items-center justify-between gap-2 text-[11px]"
                      >
                        <span className="truncate font-medium text-[var(--text-primary)]">
                          {tab.title || "(untitled)"}
                        </span>
                        <span className="mono max-w-[55%] truncate text-[10px] text-[var(--text-muted)]">
                          {tab.url}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
