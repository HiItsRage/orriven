import {
  Bold,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronRight,
  Code2,
  Columns2,
  Copy,
  Eye,
  FileCode2,
  FilePlus,
  FileText,
  Folder,
  FolderOpen,
  FolderPlus,
  FolderTree,
  GitCompareArrows,
  Heading2,
  Highlighter,
  Italic,
  Link2,
  Loader2,
  Maximize2,
  Minimize2,
  PanelRightClose,
  PanelRightOpen,
  Pencil,
  Quote,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Table2,
  X,
} from "lucide-react";
import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { api } from "../api/client";
import type { ProjectFileEntry, ThemeMode } from "../types/orriven";
import { RichMarkup, type FileLinkTarget } from "./RichMarkup";
import { SafeDiffEditor, detectLanguageFromPath } from "./gitHelpers";

export interface SidebarFileRequest {
  path: string;
  edit?: boolean;
  startLine?: number;
  endLine?: number;
  nonce: number;
}

interface ProjectFilesSidebarProps {
  sessionId: string | null;
  projectRoot: string | null;
  open: boolean;
  width: number;
  refreshKey?: string;
  themeMode?: ThemeMode;
  requestedFile?: SidebarFileRequest | null;
  onToggleOpen: () => void;
  onResizeWidth: (nextWidth: number) => void;
  onFileSaved?: (relPath: string) => void;
}

const MARKUP_EXTS = new Set([".md", ".mdx", ".markdown", ".txt"]);

function isMarkupFile(filePath: string): boolean {
  const idx = filePath.lastIndexOf(".");
  if (idx < 0) return false;
  return MARKUP_EXTS.has(filePath.slice(idx).toLowerCase());
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function resolveRelativeLink(currentFilePath: string, targetPath: string): string {
  const cleaned = targetPath.replace(/^file:\/\//i, "").trim();
  if (!cleaned) return "";
  if (cleaned.startsWith("./")) return cleaned.slice(2);
  if (!cleaned.includes("/") && !cleaned.includes("\\") && currentFilePath.includes("/")) {
    const parent = currentFilePath.slice(0, currentFilePath.lastIndexOf("/"));
    return `${parent}/${cleaned}`;
  }
  return cleaned;
}

const CODE_TOKEN_RE =
  /(\/\/.*$|#.*$|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b(?:import|from|export|default|const|let|var|function|async|await|return|if|else|elif|for|while|break|continue|switch|case|try|catch|except|finally|raise|throw|class|def|interface|type|extends|implements|new|typeof|in|as|with|yield|true|false|null|undefined|True|False|None|and|or|not|pass)\b|\b\d+(?:\.\d+)?\b)/g;

function highlightCodeLine(lineText: string): ReactNode {
  if (!lineText) return " ";
  const nodes: ReactNode[] = [];
  let lastIdx = 0;
  let seq = 0;
  const regex = new RegExp(CODE_TOKEN_RE.source, "g");
  for (const m of lineText.matchAll(regex)) {
    const idx = m.index ?? 0;
    if (idx > lastIdx) {
      nodes.push(
        <Fragment key={`t-${seq++}`}>{lineText.slice(lastIdx, idx)}</Fragment>
      );
    }
    const tok = m[0];
    let cls: string;
    if (tok.startsWith("//") || tok.startsWith("#")) {
      cls = "italic text-[var(--text-muted)]";
    } else if (
      tok.startsWith('"') ||
      tok.startsWith("'") ||
      tok.startsWith("`")
    ) {
      cls = "text-[var(--tone-emerald)]";
    } else if (/^\d/.test(tok)) {
      cls = "text-[var(--tone-amber)]";
    } else {
      cls = "text-[var(--tone-violet)]";
    }
    nodes.push(
      <span key={`k-${seq++}`} className={cls}>
        {tok}
      </span>
    );
    lastIdx = idx + tok.length;
  }
  if (lastIdx < lineText.length) {
    nodes.push(<Fragment key={`t-${seq}`}>{lineText.slice(lastIdx)}</Fragment>);
  }
  return nodes;
}

export function ProjectFilesSidebar({
  sessionId,
  projectRoot,
  open,
  width,
  refreshKey,
  themeMode = "dark",
  requestedFile,
  onToggleOpen,
  onResizeWidth,
  onFileSaved,
}: ProjectFilesSidebarProps) {
  const [dirEntries, setDirEntries] = useState<Record<string, ProjectFileEntry[]>>({});
  const [expandedDirs, setExpandedDirs] = useState<Record<string, boolean>>({});
  const [loadingDirs, setLoadingDirs] = useState<Record<string, boolean>>({});
  const [treeCollapsed, setTreeCollapsed] = useState(false);

  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<ProjectFileEntry[] | null>(null);
  const [searching, setSearching] = useState(false);

  const [selectedDir, setSelectedDir] = useState(".");
  const [creatingKind, setCreatingKind] = useState<"file" | "dir" | null>(null);
  const [createDraftName, setCreateDraftName] = useState("");
  const [createBusy, setCreateBusy] = useState(false);

  const [activeFilePath, setActiveFilePath] = useState<string | null>(null);
  const [savedContent, setSavedContent] = useState("");
  const [draftContent, setDraftContent] = useState("");
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [fileTruncated, setFileTruncated] = useState(false);
  const [totalLines, setTotalLines] = useState(0);

  const [viewMode, setViewMode] = useState<
    "preview" | "code" | "edit" | "split" | "diff"
  >("preview");
  const [highlightedLines, setHighlightedLines] = useState<{
    start: number;
    end: number;
  } | null>(null);
  const [pendingDiscardAction, setPendingDiscardAction] = useState<{
    label: string;
    apply: () => void;
  } | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveFeedback, setSaveFeedback] = useState<string | null>(null);
  const [copiedPath, setCopiedPath] = useState(false);

  const editorRef = useRef<HTMLTextAreaElement | null>(null);
  const codeScrollRef = useRef<HTMLDivElement | null>(null);

  const isDirty = activeFilePath !== null && draftContent !== savedContent;
  const isMarkup = activeFilePath ? isMarkupFile(activeFilePath) : false;

  const loadDirectory = useCallback(
    async (dirPath: string) => {
      if (!sessionId) return;
      setLoadingDirs((prev) => ({ ...prev, [dirPath]: true }));
      try {
        const res = await api.listSessionFiles(sessionId, dirPath);
        setDirEntries((prev) => ({ ...prev, [dirPath]: res.entries }));
      } catch {
        setDirEntries((prev) => ({ ...prev, [dirPath]: prev[dirPath] ?? [] }));
      } finally {
        setLoadingDirs((prev) => ({ ...prev, [dirPath]: false }));
      }
    },
    [sessionId]
  );

  // Reset & load root when session changes
  useEffect(() => {
    setDirEntries({});
    setExpandedDirs({});
    setSearchQuery("");
    setSearchResults(null);
    setSelectedDir(".");
    setActiveFilePath(null);
    setSavedContent("");
    setDraftContent("");
    setFileError(null);
    if (sessionId && open) {
      void loadDirectory(".");
    }
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  // Refresh expanded folders when sidebar opens or workspace changes (run completes/proposals)
  useEffect(() => {
    if (!sessionId || !open) return;
    const dirsToRefresh = [
      ".",
      ...Object.keys(expandedDirs).filter((k) => expandedDirs[k]),
    ];
    for (const d of dirsToRefresh) {
      void loadDirectory(d);
    }
  }, [open, sessionId, refreshKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // Recursive search query (debounced)
  useEffect(() => {
    if (!sessionId || !open) return;
    const q = searchQuery.trim();
    if (!q) {
      setSearchResults(null);
      setSearching(false);
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timer = window.setTimeout(() => {
      api
        .listSessionFiles(sessionId, ".", q)
        .then((res) => {
          if (!cancelled) setSearchResults(res.entries);
        })
        .catch(() => {
          if (!cancelled) setSearchResults([]);
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [searchQuery, sessionId, open]);

  const scrollToLine = useCallback((lineNumber: number) => {
    window.requestAnimationFrame(() => {
      const targetEl = codeScrollRef.current?.querySelector<HTMLElement>(
        `[data-line="${lineNumber}"]`
      );
      if (targetEl && typeof targetEl.scrollIntoView === "function") {
        targetEl.scrollIntoView({ block: "center" });
      }
    });
  }, []);

  const openFile = useCallback(
    async (
      relPath: string,
      preferEdit = false,
      opts?: { startLine?: number; endLine?: number; force?: boolean }
    ) => {
      if (!sessionId) return;
      const lineRange =
        opts?.startLine !== undefined
          ? { start: opts.startLine, end: opts.endLine ?? opts.startLine }
          : null;

      if (relPath === activeFilePath && !opts?.force) {
        if (lineRange) {
          setHighlightedLines(lineRange);
          if (!preferEdit) setViewMode("code");
          scrollToLine(lineRange.start);
        }
        return;
      }

      if (isDirty && !opts?.force) {
        setPendingDiscardAction({
          label: `open ${relPath}`,
          apply: () => {
            setPendingDiscardAction(null);
            void openFile(relPath, preferEdit, { ...opts, force: true });
          },
        });
        return;
      }

      setPendingDiscardAction(null);
      setActiveFilePath(relPath);
      setHighlightedLines(lineRange);
      setFileLoading(true);
      setFileError(null);
      setSaveFeedback(null);
      const markup = isMarkupFile(relPath);
      setViewMode(
        preferEdit ? "edit" : lineRange ? "code" : markup ? "preview" : "code"
      );
      if (relPath.includes("/")) {
        setSelectedDir(relPath.slice(0, relPath.lastIndexOf("/")));
      } else {
        setSelectedDir(".");
      }
      try {
        const res = await api.readSessionFile(sessionId, relPath, undefined, undefined, true);
        const text =
          res.content ?? res.lines.map((entry) => entry.text).join("\n");
        setSavedContent(text);
        setDraftContent(text);
        setTotalLines(res.total_lines);
        setFileTruncated(res.truncated);
        if (lineRange && !preferEdit) {
          scrollToLine(lineRange.start);
        }
      } catch (err) {
        setSavedContent("");
        setDraftContent("");
        setFileError(err instanceof Error ? err.message : "Failed to load file.");
      } finally {
        setFileLoading(false);
      }
    },
    [sessionId, activeFilePath, isDirty, scrollToLine]
  );

  // External open request (e.g., clicking file link or Command Palette)
  useEffect(() => {
    if (!requestedFile || !sessionId) return;
    void openFile(requestedFile.path, Boolean(requestedFile.edit), {
      startLine: requestedFile.startLine,
      endLine: requestedFile.endLine,
    });
  }, [requestedFile, sessionId, openFile]);

  const handleToggleDir = (dirPath: string) => {
    setSelectedDir(dirPath);
    setExpandedDirs((prev) => {
      const nextOpen = !prev[dirPath];
      if (nextOpen && !dirEntries[dirPath]) {
        void loadDirectory(dirPath);
      }
      return { ...prev, [dirPath]: nextOpen };
    });
  };

  const handleSave = useCallback(async () => {
    if (!sessionId || !activeFilePath || saving) return;
    setSaving(true);
    setFileError(null);
    try {
      const res = await api.saveSessionFile(sessionId, activeFilePath, draftContent);
      setSavedContent(draftContent);
      setTotalLines(res.total_lines);
      setFileTruncated(false);
      setSaveFeedback("Saved");
      window.setTimeout(() => setSaveFeedback(null), 1800);
      onFileSaved?.(res.path);
    } catch (err) {
      setFileError(err instanceof Error ? err.message : "Failed to save file.");
    } finally {
      setSaving(false);
    }
  }, [sessionId, activeFilePath, draftContent, saving, onFileSaved]);

  const handleCreateEntry = async () => {
    if (!sessionId || createBusy) return;
    const raw = createDraftName.trim().replace(/^[/\\]+/, "");
    if (!raw) return;
    const baseDir = selectedDir === "." ? "" : `${selectedDir}/`;
    const targetPath = raw.includes("/") ? raw : `${baseDir}${raw}`;
    setCreateBusy(true);
    setFileError(null);
    try {
      if (creatingKind === "dir") {
        await api.mkdirSessionDir(sessionId, targetPath);
        setExpandedDirs((prev) => ({ ...prev, [selectedDir]: true, [targetPath]: true }));
        await loadDirectory(selectedDir);
        await loadDirectory(targetPath);
      } else {
        const starter = isMarkupFile(targetPath)
          ? `# ${targetPath.split("/").pop()?.replace(/\.[^.]+$/, "") || "Notes"}\n\n`
          : "";
        await api.saveSessionFile(sessionId, targetPath, starter);
        setExpandedDirs((prev) => ({ ...prev, [selectedDir]: true }));
        await loadDirectory(selectedDir);
        await openFile(targetPath, true);
      }
      setCreatingKind(null);
      setCreateDraftName("");
      onFileSaved?.(targetPath);
    } catch (err) {
      setFileError(err instanceof Error ? err.message : "Failed to create item.");
    } finally {
      setCreateBusy(false);
    }
  };

  const applyMarkupSnippet = (
    prefix: string,
    suffix = "",
    placeholder = "text"
  ) => {
    const el = editorRef.current;
    if (!el) {
      setDraftContent((prev) => `${prev}${prefix}${placeholder}${suffix}`);
      return;
    }
    const start = el.selectionStart ?? draftContent.length;
    const end = el.selectionEnd ?? start;
    const selected = draftContent.slice(start, end) || placeholder;
    const next =
      draftContent.slice(0, start) +
      prefix +
      selected +
      suffix +
      draftContent.slice(end);
    setDraftContent(next);
    window.requestAnimationFrame(() => {
      el.focus();
      const cursorStart = start + prefix.length;
      const cursorEnd = cursorStart + selected.length;
      el.setSelectionRange(cursorStart, cursorEnd);
    });
  };

  const handleEditorKeyDown = (e: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      void handleSave();
      return;
    }
    if (e.key === "Tab") {
      e.preventDefault();
      const el = e.currentTarget;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const next = `${draftContent.slice(0, start)}  ${draftContent.slice(end)}`;
      setDraftContent(next);
      window.requestAnimationFrame(() => {
        el.selectionStart = el.selectionEnd = start + 2;
      });
    }
  };

  const handleOpenLinkInPreview = (target: FileLinkTarget) => {
    const lineOpts =
      target.startLine !== undefined
        ? { startLine: target.startLine, endLine: target.endLine ?? target.startLine }
        : undefined;
    if (!activeFilePath) {
      void openFile(target.path, false, lineOpts);
      return;
    }
    const resolved = resolveRelativeLink(activeFilePath, target.path);
    if (resolved) {
      void openFile(resolved, false, lineOpts);
    }
  };

  const handleRequestCloseFile = () => {
    const closeNow = () => {
      setPendingDiscardAction(null);
      setActiveFilePath(null);
      setHighlightedLines(null);
      setTreeCollapsed(false);
    };
    if (isDirty) {
      setPendingDiscardAction({ label: "close this file", apply: closeNow });
      return;
    }
    closeNow();
  };

  const rootName = useMemo(() => {
    if (!projectRoot) return "Workspace";
    const parts = projectRoot.replace(/\\+/g, "/").split("/").filter(Boolean);
    return parts[parts.length - 1] ?? projectRoot;
  }, [projectRoot]);

  const codeLines = useMemo(() => draftContent.split("\n"), [draftContent]);

  if (!open) {
    return (
      <div
        aria-label="Collapsed file browser"
        className="hidden w-9 shrink-0 flex-col items-center gap-3 border-l border-[var(--border-hairline)] bg-[var(--bg-panel)] py-3 md:flex"
      >
        <button
          type="button"
          onClick={onToggleOpen}
          aria-label="Expand file browser"
          title="Open file browser"
          className="orr-btn-secondary h-7 w-7 p-0 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
        >
          <PanelRightOpen className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          onClick={onToggleOpen}
          className="mt-2 select-none text-[10.5px] font-semibold uppercase tracking-[0.14em] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          style={{ writingMode: "vertical-rl" }}
        >
          Files
        </button>
      </div>
    );
  }

  const renderTreeLevel = (dirPath: string, depth: number): ReactNode => {
    const items = dirEntries[dirPath] ?? [];
    if (loadingDirs[dirPath] && items.length === 0) {
      return (
        <div
          style={{ paddingLeft: `${depth * 14 + 12}px` }}
          className="flex items-center gap-1.5 py-1 text-[11px] text-[var(--text-muted)]"
        >
          <Loader2 className="h-3 w-3 animate-spin" />
          <span>Loading...</span>
        </div>
      );
    }
    if (items.length === 0) {
      if (dirPath === ".") {
        return (
          <div className="px-3 py-4 text-center text-[11.5px] text-[var(--text-muted)]">
            Empty directory.
          </div>
        );
      }
      return (
        <div
          style={{ paddingLeft: `${depth * 14 + 24}px` }}
          className="py-1 text-[11px] italic text-[var(--text-muted)]"
        >
          Empty
        </div>
      );
    }

    return items.map((entry) => {
      const isDir = entry.kind === "dir";
      const isExpanded = Boolean(expandedDirs[entry.path]);
      const isActive = !isDir && activeFilePath === entry.path;
      const isMd = !isDir && isMarkupFile(entry.name);

      return (
        <div key={entry.path}>
          <button
            type="button"
            onClick={() =>
              isDir ? handleToggleDir(entry.path) : void openFile(entry.path)
            }
            style={{ paddingLeft: `${depth * 14 + 8}px` }}
            className={`group flex w-full items-center gap-1.5 py-1 pr-2.5 text-left text-[12px] transition-colors ${
              isActive
                ? "bg-[var(--accent-soft)] font-medium text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            }`}
          >
            {isDir ? (
              isExpanded ? (
                <ChevronDown className="h-3 w-3 shrink-0 text-[var(--text-muted)]" />
              ) : (
                <ChevronRight className="h-3 w-3 shrink-0 text-[var(--text-muted)]" />
              )
            ) : (
              <span className="w-3 shrink-0" />
            )}

            {isDir ? (
              isExpanded ? (
                <FolderOpen className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
              ) : (
                <Folder className="h-3.5 w-3.5 shrink-0 text-[var(--tone-amber)]" />
              )
            ) : isMd ? (
              <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--signal-teal)]" />
            ) : (
              <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[var(--tone-sky)]" />
            )}

            <span className="min-w-0 flex-1 truncate">{entry.name}</span>

            {!isDir && (
              <span className="mono hidden shrink-0 text-[10px] text-[var(--text-muted)] group-hover:inline">
                {formatBytes(entry.size_bytes)}
              </span>
            )}
          </button>
          {isDir && isExpanded && renderTreeLevel(entry.path, depth + 1)}
        </div>
      );
    });
  };

  return (
    <>
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize project files sidebar"
        onMouseDown={(e) => {
          e.preventDefault();
          const startX = e.clientX;
          const startW = width;
          const onMove = (moveEvt: MouseEvent) => {
            const next = Math.min(760, Math.max(260, startW + (startX - moveEvt.clientX)));
            onResizeWidth(next);
          };
          const onUp = () => {
            window.removeEventListener("mousemove", onMove);
            window.removeEventListener("mouseup", onUp);
          };
          window.addEventListener("mousemove", onMove);
          window.addEventListener("mouseup", onUp);
        }}
        className="hidden w-1 shrink-0 cursor-col-resize bg-transparent transition-colors hover:bg-[var(--accent)]/40 md:block"
      />

      <aside
        aria-label="Workspace file browser"
        data-testid="project-files-sidebar"
        style={{ "--orr-files-w": `${width}px` } as CSSProperties}
        className="flex h-[48vh] w-full shrink-0 flex-col border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] md:h-full md:w-[var(--orr-files-w)] md:border-l md:border-t-0"
      >
        {/* Header */}
        <div className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3">
          <div className="flex min-w-0 items-center gap-1.5">
            <FolderTree className="h-3.5 w-3.5 shrink-0 text-[var(--signal-teal)]" />
            <span className="truncate text-[12px] font-semibold text-[var(--text-primary)]">
              Workspace Files
            </span>
            <span className="mono truncate rounded bg-[var(--bg-canvas)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]">
              {rootName}
            </span>
          </div>

          <div className="flex items-center gap-0.5">
            <button
              type="button"
              disabled={!sessionId}
              onClick={() => {
                setCreatingKind("file");
                setCreateDraftName("");
              }}
              aria-label="New workspace file"
              title="New file"
              className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-40"
            >
              <FilePlus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              disabled={!sessionId}
              onClick={() => {
                setCreatingKind("dir");
                setCreateDraftName("");
              }}
              aria-label="New workspace folder"
              title="New folder"
              className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-40"
            >
              <FolderPlus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              disabled={!sessionId}
              onClick={() => {
                const dirs = [
                  ".",
                  ...Object.keys(expandedDirs).filter((k) => expandedDirs[k]),
                ];
                for (const d of dirs) void loadDirectory(d);
                if (activeFilePath && !isDirty) void openFile(activeFilePath);
              }}
              aria-label="Refresh workspace files"
              title="Refresh files"
              className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-40"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => onResizeWidth(width >= 540 ? 340 : 600)}
              aria-label={width >= 540 ? "Narrow file sidebar" : "Widen file sidebar"}
              title={width >= 540 ? "Compact width" : "Widen for editing"}
              className="hidden rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] md:inline-flex"
            >
              {width >= 540 ? (
                <Minimize2 className="h-3.5 w-3.5" />
              ) : (
                <Maximize2 className="h-3.5 w-3.5" />
              )}
            </button>
            <button
              type="button"
              onClick={onToggleOpen}
              aria-label="Collapse file browser"
              title="Collapse file browser"
              className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <PanelRightClose className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* Inline create file / folder row */}
        {creatingKind && (
          <div className="flex items-center gap-1.5 border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-2">
            <input
              type="text"
              autoFocus
              value={createDraftName}
              onChange={(e) => setCreateDraftName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleCreateEntry();
                if (e.key === "Escape") setCreatingKind(null);
              }}
              placeholder={
                creatingKind === "dir"
                  ? `New folder in ${selectedDir}...`
                  : `New file (e.g. notes.md) in ${selectedDir}...`
              }
              aria-label="New entry name"
              className="orr-input h-7 flex-1 px-2 text-[11.5px]"
            />
            <button
              type="button"
              disabled={createBusy}
              onClick={() => void handleCreateEntry()}
              className="orr-btn-primary h-7 px-2 text-[11px]"
            >
              Create
            </button>
            <button
              type="button"
              onClick={() => setCreatingKind(null)}
              className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {/* Filter / Search Box */}
        <div className="shrink-0 border-b border-[var(--border-hairline)] px-2.5 py-1.5">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Find file in project..."
              aria-label="Search project files"
              className="orr-input h-7 w-full pl-7 pr-6 text-[11.5px]"
            />
            {searchQuery && (
              <button
                type="button"
                aria-label="Clear file search"
                onClick={() => setSearchQuery("")}
                className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        {!sessionId ? (
          <div className="flex flex-1 items-center justify-center px-6 text-center text-[12px] text-[var(--text-muted)]">
            Select or create a session to browse project files.
          </div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col">
            {/* Collapsible Directory Tree */}
            <div
              className={`min-h-0 overflow-y-auto bg-[var(--bg-panel)] py-1 ${
                activeFilePath
                  ? treeCollapsed
                    ? "hidden"
                    : "max-h-[34%] min-h-[120px] shrink-0 border-b border-[var(--border-hairline)]"
                  : "flex-1"
              }`}
            >
              {searchResults !== null ? (
                searching ? (
                  <div className="flex items-center gap-2 px-3 py-3 text-[11.5px] text-[var(--text-muted)]">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--signal-teal)]" />
                    <span>Searching files...</span>
                  </div>
                ) : searchResults.length === 0 ? (
                  <div className="px-3 py-4 text-center text-[11.5px] text-[var(--text-muted)]">
                    No matching files found.
                  </div>
                ) : (
                  searchResults.map((entry) => {
                    const isActive = activeFilePath === entry.path;
                    const isMd = isMarkupFile(entry.name);
                    return (
                      <button
                        key={entry.path}
                        type="button"
                        onClick={() => void openFile(entry.path)}
                        className={`flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12px] ${
                          isActive
                            ? "bg-[var(--accent-soft)] font-medium text-[var(--text-primary)]"
                            : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        {isMd ? (
                          <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--signal-teal)]" />
                        ) : (
                          <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[var(--tone-sky)]" />
                        )}
                        <span className="min-w-0 flex-1 truncate">{entry.path}</span>
                      </button>
                    );
                  })
                )
              ) : (
                renderTreeLevel(".", 0)
              )}
            </div>

            {/* Active File Viewer / Editor Pane */}
            {activeFilePath && (
              <div
                data-testid="project-file-editor-pane"
                className="flex min-h-0 flex-1 flex-col bg-[var(--bg-canvas)]"
              >
                {/* File Title & Actions */}
                <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-2.5 py-1.5">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setTreeCollapsed((v) => !v)}
                      aria-label={treeCollapsed ? "Show file tree" : "Hide file tree"}
                      title={treeCollapsed ? "Show tree" : "Focus editor"}
                      className="rounded p-0.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    >
                      {treeCollapsed ? (
                        <ChevronRight className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                    </button>
                    <span
                      title={activeFilePath}
                      className="mono truncate text-[11.5px] font-medium text-[var(--text-primary)]"
                    >
                      {activeFilePath}
                    </span>
                    {isDirty && (
                      <span
                        title="Unsaved changes"
                        className="h-2 w-2 shrink-0 rounded-full bg-[var(--tone-amber)]"
                      />
                    )}
                    {saveFeedback && (
                      <span className="mono shrink-0 text-[10px] text-[var(--status-ok)]">
                        {saveFeedback}
                      </span>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard
                          ?.writeText(activeFilePath)
                          .then(() => {
                            setCopiedPath(true);
                            window.setTimeout(() => setCopiedPath(false), 1200);
                          });
                      }}
                      title="Copy relative path"
                      className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    >
                      {copiedPath ? (
                        <Check className="h-3 w-3 text-[var(--status-ok)]" />
                      ) : (
                        <Copy className="h-3 w-3" />
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={handleRequestCloseFile}
                      aria-label="Close active file"
                      title="Close file"
                      className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                </div>

                {/* Mode Tabs + Save / Revert */}
                <div className="flex shrink-0 flex-wrap items-center justify-between gap-1.5 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]/70 px-2.5 py-1">
                  <div className="flex items-center gap-0.5 rounded-md bg-[var(--bg-canvas)] p-0.5">
                    {isMarkup && (
                      <button
                        type="button"
                        onClick={() => setViewMode("preview")}
                        className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                          viewMode === "preview"
                            ? "bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                            : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        <Eye className="h-3 w-3" />
                        <span>Preview</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setViewMode("code")}
                      className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                        viewMode === "code"
                          ? "bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <Code2 className="h-3 w-3" />
                      <span>{isMarkup ? "Raw" : "View"}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setViewMode("edit")}
                      className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                        viewMode === "edit"
                          ? "bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <Pencil className="h-3 w-3" />
                      <span>Edit</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setViewMode("diff")}
                      className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                        viewMode === "diff"
                          ? "bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <GitCompareArrows className="h-3 w-3" />
                      <span>Diff</span>
                      {isDirty && (
                        <span className="h-1.5 w-1.5 rounded-full bg-[var(--tone-amber)]" />
                      )}
                    </button>
                    {isMarkup && (
                      <button
                        type="button"
                        onClick={() => setViewMode("split")}
                        className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                          viewMode === "split"
                            ? "bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                            : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        }`}
                      >
                        <Columns2 className="h-3 w-3" />
                        <span>Split</span>
                      </button>
                    )}
                  </div>

                  <div className="flex items-center gap-1">
                    {isDirty && (
                      <button
                        type="button"
                        onClick={() => setDraftContent(savedContent)}
                        title="Revert unsaved edits"
                        className="orr-btn-secondary h-6 gap-1 px-2 text-[10.5px]"
                      >
                        <RotateCcw className="h-2.5 w-2.5" />
                        <span>Revert</span>
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={!isDirty || saving}
                      onClick={() => void handleSave()}
                      aria-label="Save project file"
                      className="orr-btn-primary h-6 gap-1 px-2 text-[10.5px] disabled:opacity-40"
                    >
                      <Save className="h-2.5 w-2.5" />
                      <span>{saving ? "Saving..." : "Save"}</span>
                    </button>
                  </div>
                </div>

                {/* Markup Toolbar when editing Markdown/Markup */}
                {isMarkup && (viewMode === "edit" || viewMode === "split") && (
                  <div
                    aria-label="Markdown formatting toolbar"
                    className="flex shrink-0 flex-wrap items-center gap-0.5 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]/50 px-2 py-1"
                  >
                    {[
                      {
                        label: "Heading",
                        icon: Heading2,
                        run: () => applyMarkupSnippet("## ", "", "Heading"),
                      },
                      {
                        label: "Bold",
                        icon: Bold,
                        run: () => applyMarkupSnippet("**", "**", "bold"),
                      },
                      {
                        label: "Italic",
                        icon: Italic,
                        run: () => applyMarkupSnippet("*", "*", "italic"),
                      },
                      {
                        label: "Highlight",
                        icon: Highlighter,
                        run: () => applyMarkupSnippet("<mark>", "</mark>", "highlight"),
                      },
                      {
                        label: "Inline Code",
                        icon: Code2,
                        run: () => applyMarkupSnippet("`", "`", "code"),
                      },
                      {
                        label: "Link",
                        icon: Link2,
                        run: () => applyMarkupSnippet("[", "](path.md)", "label"),
                      },
                      {
                        label: "Checklist",
                        icon: CheckSquare,
                        run: () => applyMarkupSnippet("- [ ] ", "", "Task item"),
                      },
                      {
                        label: "Callout Note",
                        icon: Quote,
                        run: () => applyMarkupSnippet("> [!NOTE]\n> ", "", "Note text"),
                      },
                      {
                        label: "Table",
                        icon: Table2,
                        run: () =>
                          applyMarkupSnippet(
                            "\n| Column A | Column B |\n| --- | --- |\n| Value 1 | Value 2 |\n",
                            "",
                            ""
                          ),
                      },
                    ].map((btn) => {
                      const Icon = btn.icon;
                      return (
                        <button
                          key={btn.label}
                          type="button"
                          onClick={btn.run}
                          title={btn.label}
                          aria-label={btn.label}
                          className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                        >
                          <Icon className="h-3 w-3" />
                        </button>
                      );
                    })}
                  </div>
                )}

                {pendingDiscardAction && (
                  <div
                    role="alert"
                    className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--tone-amber)]/35 bg-[var(--tone-amber)]/10 px-3 py-1.5 text-[11px]"
                  >
                    <span className="text-[var(--text-primary)]">
                      Unsaved edits in{" "}
                      <span className="mono font-semibold">{activeFilePath}</span>.{" "}
                      Save before {pendingDiscardAction.label}?
                    </span>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={async () => {
                          const act = pendingDiscardAction.apply;
                          await handleSave();
                          act();
                        }}
                        className="orr-btn-primary h-6 px-2 text-[10.5px]"
                      >
                        Save & Continue
                      </button>
                      <button
                        type="button"
                        onClick={() => pendingDiscardAction.apply()}
                        className="orr-btn-secondary h-6 px-2 text-[10.5px] text-[var(--status-error)]"
                      >
                        Discard
                      </button>
                      <button
                        type="button"
                        onClick={() => setPendingDiscardAction(null)}
                        className="orr-btn-secondary h-6 px-2 text-[10.5px]"
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                )}

                {fileError && (
                  <div className="shrink-0 border-b border-[var(--status-error)]/30 bg-[var(--status-error)]/10 px-3 py-1.5 text-[11.5px] text-[var(--status-error)]">
                    {fileError}
                  </div>
                )}

                {fileLoading ? (
                  <div className="flex flex-1 items-center justify-center gap-2 text-[12px] text-[var(--text-secondary)]">
                    <Loader2 className="h-4 w-4 animate-spin text-[var(--signal-teal)]" />
                    <span>Loading {activeFilePath}...</span>
                  </div>
                ) : (
                  <div
                    className={`min-h-0 flex-1 ${
                      viewMode === "split"
                        ? width >= 540
                          ? "grid grid-cols-2 divide-x divide-[var(--border-hairline)]"
                          : "grid grid-rows-2 divide-y divide-[var(--border-hairline)]"
                        : "flex flex-col"
                    }`}
                  >
                    {/* Editor Pane */}
                    {(viewMode === "edit" || viewMode === "split") && (
                      <div className="flex min-h-0 flex-1 flex-col">
                        <textarea
                          ref={editorRef}
                          aria-label="Project file editor"
                          value={draftContent}
                          onChange={(e) => setDraftContent(e.target.value)}
                          onKeyDown={handleEditorKeyDown}
                          spellCheck={false}
                          className="mono min-h-0 w-full flex-1 resize-none bg-[var(--bg-canvas)] p-3 text-[12px] leading-relaxed text-[var(--text-primary)] focus:outline-none"
                        />
                        <div className="mono flex shrink-0 items-center justify-between border-t border-[var(--border-hairline)] bg-[var(--bg-panel)]/50 px-3 py-1 text-[10px] text-[var(--text-muted)]">
                          <span>{codeLines.length} lines</span>
                          <span>Ctrl+S to save</span>
                        </div>
                      </div>
                    )}

                    {/* Rendered Markdown / Markup Preview */}
                    {(viewMode === "preview" || viewMode === "split") && (
                      <div
                        data-testid="project-file-markup-preview"
                        className="min-h-0 flex-1 overflow-auto p-3.5"
                      >
                        <RichMarkup
                          content={draftContent}
                          onOpenFile={handleOpenLinkInPreview}
                        />
                      </div>
                    )}

                    {/* Line-Numbered Syntax View */}
                    {viewMode === "code" && (
                      <div
                        ref={codeScrollRef}
                        className="mono min-h-0 flex-1 overflow-auto py-2 text-[11.5px] leading-relaxed"
                      >
                        {codeLines.map((lineText, idx) => {
                          const lineNo = idx + 1;
                          const highlighted =
                            highlightedLines !== null &&
                            lineNo >= highlightedLines.start &&
                            lineNo <= highlightedLines.end;
                          return (
                            <div
                              key={idx}
                              data-line={lineNo}
                              className={`flex px-3 ${
                                highlighted
                                  ? "border-l-2 border-[var(--signal-teal)] bg-[var(--signal-teal)]/15"
                                  : "hover:bg-[var(--bg-hover)]/35"
                              }`}
                            >
                              <span
                                className={`tabular w-10 shrink-0 select-none pr-3 text-right ${
                                  highlighted
                                    ? "font-semibold text-[var(--signal-teal)]"
                                    : "text-[var(--text-muted)]"
                                }`}
                              >
                                {lineNo}
                              </span>
                              <span className="whitespace-pre text-[var(--text-primary)]">
                                {highlightCodeLine(lineText)}
                              </span>
                            </div>
                          );
                        })}
                        {fileTruncated && (
                          <div className="border-t border-[var(--border-hairline)] px-3 py-2 text-[11px] text-[var(--text-muted)]">
                            Truncated view ({totalLines} total lines).
                          </div>
                        )}
                      </div>
                    )}

                    {/* Live Diff Preview of Saved vs Unsaved Draft */}
                    {viewMode === "diff" && (
                      <div className="flex min-h-0 flex-1 flex-col">
                        {!isDirty ? (
                          <div className="border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]/50 px-3 py-1.5 text-[11px] text-[var(--text-muted)]">
                            Working draft matches saved file on disk. Edit in the Edit tab to preview changes here.
                          </div>
                        ) : (
                          <div className="border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]/50 px-3 py-1 text-[10.5px] text-[var(--text-secondary)]">
                            Comparing saved disk file vs unsaved draft
                          </div>
                        )}
                        <div className="min-h-0 flex-1">
                          <SafeDiffEditor
                            original={savedContent}
                            modified={draftContent}
                            language={detectLanguageFromPath(activeFilePath)}
                            theme={themeMode === "light" ? "light" : "vs-dark"}
                            options={{
                              readOnly: true,
                              minimap: { enabled: false },
                              renderSideBySide: width >= 540,
                              fontSize: 12,
                              scrollBeyondLastLine: false,
                            }}
                          />
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </aside>
    </>
  );
}
