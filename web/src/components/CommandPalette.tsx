import { FileCode2, Search, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { NavSection, ProjectFileEntry, SessionItem, ThemeMode } from "../types/orriven";

export interface PaletteCommand {
  id: string;
  label: string;
  category: "View" | "Session" | "File" | "Action" | "Run" | "Export";
  detail?: string;
  run: () => void;
}

export interface CommandPaletteProps {
  open: boolean;
  sessionId: string | null;
  navItems: { id: NavSection; label: string }[];
  sessions: SessionItem[];
  themeMode: ThemeMode;
  show3D: boolean;
  showLabels: boolean;
  fileSidebarOpen: boolean;
  isRunning: boolean;
  canRetryFailed: boolean;
  canCompactMemory: boolean;
  hasActiveSession: boolean;
  hasActiveRun: boolean;
  onClose: () => void;
  onSelectNav: (id: NavSection) => void;
  onSwitchSession: (sessionId: string) => void;
  onOpenFile: (path: string) => void;
  onCreateSession: () => void;
  onToggleTheme: () => void;
  onToggleShow3D: () => void;
  onToggleLabels: () => void;
  onToggleFiles: () => void;
  onCompactMemory: () => void;
  onCancelRun: () => void;
  onRetryFailed?: () => void;
  onExportSessionMd?: () => void;
  onExportSessionJson?: () => void;
  onExportRunMd?: () => void;
}

export function CommandPalette({
  open,
  sessionId,
  navItems,
  sessions,
  themeMode,
  show3D,
  showLabels,
  fileSidebarOpen,
  isRunning,
  canRetryFailed,
  canCompactMemory,
  hasActiveSession,
  hasActiveRun,
  onClose,
  onSelectNav,
  onSwitchSession,
  onOpenFile,
  onCreateSession,
  onToggleTheme,
  onToggleShow3D,
  onToggleLabels,
  onToggleFiles,
  onCompactMemory,
  onCancelRun,
  onRetryFailed,
  onExportSessionMd,
  onExportSessionJson,
  onExportRunMd,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [workspaceFiles, setWorkspaceFiles] = useState<ProjectFileEntry[]>([]);

  useEffect(() => {
    if (!open) {
      setQuery("");
      setSelectedIndex(0);
    }
  }, [open]);

  useEffect(() => {
    if (!open || !sessionId) {
      setWorkspaceFiles([]);
      return;
    }
    let cancelled = false;
    const trimmed = query.trim();
    const timer = window.setTimeout(() => {
      api
        .listSessionFiles(sessionId, ".", trimmed)
        .then((res) => {
          if (!cancelled) {
            setWorkspaceFiles(
              res.entries.filter((e) => e.kind === "file").slice(0, 14)
            );
          }
        })
        .catch(() => {
          if (!cancelled) setWorkspaceFiles([]);
        });
    }, trimmed ? 120 : 0);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [open, sessionId, query]);

  const commands = useMemo<PaletteCommand[]>(() => {
    const list: PaletteCommand[] = [
      ...navItems.map((nav) => ({
        id: `nav:${nav.id}`,
        label: `Go to ${nav.label}`,
        category: "View" as const,
        run: () => onSelectNav(nav.id),
      })),
      ...sessions.map((s) => ({
        id: `ses:${s.session_id}`,
        label: `Switch session: ${s.title}`,
        category: "Session" as const,
        detail: s.is_running ? "running" : s.source_type,
        run: () => onSwitchSession(s.session_id),
      })),
      ...workspaceFiles.map((entry) => ({
        id: `file:${entry.path}`,
        label: `Open file: ${entry.path}`,
        category: "File" as const,
        run: () => onOpenFile(entry.path),
      })),
      {
        id: "act:new-session",
        label: "Create New Session",
        category: "Action",
        run: onCreateSession,
      },
      {
        id: "act:toggle-3d",
        label: show3D ? "Switch Overview to 2D Table" : "Switch Overview to 3D View",
        category: "Action",
        run: onToggleShow3D,
      },
      {
        id: "act:toggle-theme",
        label: `Switch to ${themeMode === "dark" ? "Light" : "Dark"} Theme`,
        category: "Action",
        run: onToggleTheme,
      },
      {
        id: "act:toggle-labels",
        label: showLabels ? "Hide 3D Scene Labels" : "Show 3D Scene Labels",
        category: "Action",
        run: onToggleLabels,
      },
      {
        id: "act:toggle-files",
        label: fileSidebarOpen ? "Collapse File Browser" : "Expand File Browser",
        category: "Action",
        run: onToggleFiles,
      },
    ];

    if (canCompactMemory) {
      list.push({
        id: "act:compact-memory",
        label: "Compact Chat Memory",
        category: "Action",
        run: onCompactMemory,
      });
    }
    if (isRunning && hasActiveRun) {
      list.push({
        id: "act:cancel-run",
        label: "Stop Active Background Run",
        category: "Run",
        run: onCancelRun,
      });
    }
    if (!isRunning && canRetryFailed && onRetryFailed) {
      list.push({
        id: "act:retry-failed",
        label: "Retry Failed DAG Nodes",
        category: "Run",
        run: onRetryFailed,
      });
    }
    if (hasActiveSession && onExportSessionMd) {
      list.push({
        id: "exp:ses-md",
        label: "Export Session Report (Markdown)",
        category: "Export",
        run: onExportSessionMd,
      });
    }
    if (hasActiveSession && onExportSessionJson) {
      list.push({
        id: "exp:ses-json",
        label: "Export Session Transcript & State (JSON)",
        category: "Export",
        run: onExportSessionJson,
      });
    }
    if (hasActiveRun && onExportRunMd) {
      list.push({
        id: "exp:run-md",
        label: "Export Active Run Bundle (Markdown)",
        category: "Export",
        run: onExportRunMd,
      });
    }

    const q = query.trim().toLowerCase();
    if (!q) return list;
    return list.filter((cmd) =>
      `${cmd.category} ${cmd.label} ${cmd.detail ?? ""}`.toLowerCase().includes(q)
    );
  }, [
    navItems,
    sessions,
    workspaceFiles,
    themeMode,
    show3D,
    showLabels,
    fileSidebarOpen,
    isRunning,
    canRetryFailed,
    canCompactMemory,
    hasActiveSession,
    hasActiveRun,
    query,
    onSelectNav,
    onSwitchSession,
    onOpenFile,
    onCreateSession,
    onToggleShow3D,
    onToggleTheme,
    onToggleLabels,
    onToggleFiles,
    onCompactMemory,
    onCancelRun,
    onRetryFailed,
    onExportSessionMd,
    onExportSessionJson,
    onExportRunMd,
  ]);

  useEffect(() => {
    setSelectedIndex((prev) =>
      commands.length === 0 ? 0 : Math.min(prev, commands.length - 1)
    );
  }, [commands.length]);

  if (!open) return null;

  const executeCommand = (cmd: PaletteCommand | undefined) => {
    if (!cmd) return;
    onClose();
    cmd.run();
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Command Palette"
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 pt-[14vh] backdrop-blur-xs"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[540px] overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] shadow-2xl"
      >
        <div className="flex items-center gap-2 border-b border-[var(--border-hairline)] px-3.5 py-2.5">
          <Search className="h-4 w-4 text-[var(--text-muted)]" />
          <input
            type="text"
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setSelectedIndex(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setSelectedIndex((i) =>
                  commands.length ? (i + 1) % commands.length : 0
                );
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setSelectedIndex((i) =>
                  commands.length ? (i - 1 + commands.length) % commands.length : 0
                );
              } else if (e.key === "Enter") {
                e.preventDefault();
                executeCommand(commands[selectedIndex]);
              }
            }}
            placeholder="Jump to view, session, file, or action..."
            aria-label="Command search"
            className="w-full bg-transparent text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none"
          />
          <button
            type="button"
            aria-label="Close command palette"
            onClick={onClose}
            className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
        <div className="max-h-[360px] divide-y divide-[var(--border-hairline)] overflow-y-auto p-1.5">
          {commands.length === 0 ? (
            <div className="px-3 py-6 text-center text-[12px] text-[var(--text-muted)]">
              No matching commands or workspace files.
            </div>
          ) : (
            commands.map((cmd, idx) => (
              <button
                key={cmd.id}
                type="button"
                onMouseEnter={() => setSelectedIndex(idx)}
                onClick={() => executeCommand(cmd)}
                className={`flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-[12.5px] transition-colors ${
                  idx === selectedIndex
                    ? "bg-[var(--bg-hover)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span className="flex min-w-0 items-center gap-2">
                  {cmd.category === "File" && (
                    <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[var(--signal-teal)]" />
                  )}
                  <span className="truncate">{cmd.label}</span>
                </span>
                <span className="mono shrink-0 text-[10px] uppercase text-[var(--text-muted)]">
                  {cmd.detail ? `${cmd.detail} · ${cmd.category}` : cmd.category}
                </span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
