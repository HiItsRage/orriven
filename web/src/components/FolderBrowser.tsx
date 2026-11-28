import {
  ArrowUp,
  ChevronRight,
  FileCode2,
  Folder,
  FolderPlus,
  Search,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { FsEntryItem, FsListPayload } from "../types/orriven";

interface FolderBrowserProps {
  initialPath: string;
  selectedPath: string;
  onSelectPath: (path: string) => void;
  onConfirmPath?: (path: string) => void;
}

export function FolderBrowser({
  initialPath,
  selectedPath,
  onSelectPath,
  onConfirmPath,
}: FolderBrowserProps) {
  const [listing, setListing] = useState<FsListPayload | null>(null);
  const [browseDir, setBrowseDir] = useState(initialPath);
  const [filterQuery, setFilterQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");

  const loadDirectory = useCallback(async (targetPath: string, query: string) => {
    setLoading(true);
    setError(null);
    try {
      const payload = await api.listFs(targetPath || undefined, query);
      setListing(payload);
      setBrowseDir(payload.current_path);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to list directory.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDirectory(browseDir, filterQuery);
  }, [browseDir, filterQuery, loadDirectory]);

  const handleEnterDirectory = (dirPath: string) => {
    setFilterQuery("");
    setBrowseDir(dirPath);
    onSelectPath(dirPath);
  };

  const handleEntryClick = (entry: FsEntryItem) => {
    onSelectPath(entry.path);
  };

  const handleEntryDoubleClick = (entry: FsEntryItem) => {
    if (entry.kind === "dir") {
      handleEnterDirectory(entry.path);
    } else if (onConfirmPath) {
      onSelectPath(entry.path);
      onConfirmPath(entry.path);
    }
  };

  const handleCreateFolder = async () => {
    const cleaned = newFolderName.trim();
    if (!cleaned || !listing) return;
    try {
      const created = await api.mkdirFs(listing.current_path, cleaned);
      setNewFolderName("");
      setNewFolderOpen(false);
      handleEnterDirectory(created.path);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create folder.");
    }
  };

  return (
    <div className="space-y-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-2.5">
      {/* Quick Root / Drive Shortcuts */}
      {listing && listing.roots.length > 0 && (
        <div className="flex flex-wrap items-center gap-1">
          {listing.roots.map((root) => {
            const isActive = listing.current_path === root.path;
            return (
              <button
                key={root.path}
                type="button"
                onClick={() => handleEnterDirectory(root.path)}
                className={`rounded-md border px-2 py-0.5 text-[11px] transition-colors ${
                  isActive
                    ? "border-[var(--accent-border)] bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                    : "border-[var(--border-hairline)] bg-[var(--bg-panel)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                }`}
              >
                {root.label}
              </button>
            );
          })}
        </div>
      )}

      {/* Navigation, Search & Create Folder Bar */}
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          aria-label="Parent folder"
          title="Up one folder"
          disabled={!listing?.parent_path || loading}
          onClick={() =>
            listing?.parent_path && handleEnterDirectory(listing.parent_path)
          }
          className="orr-btn-secondary h-7 w-7 shrink-0 p-0"
        >
          <ArrowUp className="h-3.5 w-3.5" />
        </button>

        <div className="relative min-w-0 flex-1">
          <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-[var(--text-muted)]" />
          <input
            type="text"
            aria-label="Filter folders and files"
            value={filterQuery}
            onChange={(e) => setFilterQuery(e.target.value)}
            placeholder="Filter current folder..."
            className="orr-input h-7 w-full pl-6 pr-2 text-[11px]"
          />
        </div>

        <button
          type="button"
          aria-label="New folder"
          title="Create new folder"
          onClick={() => setNewFolderOpen((v) => !v)}
          className="orr-btn-secondary h-7 shrink-0 px-2 text-[11px]"
        >
          <FolderPlus className="h-3.5 w-3.5 text-[var(--accent)]" />
          <span>New folder</span>
        </button>
      </div>

      {newFolderOpen && (
        <div className="flex items-center gap-1.5">
          <input
            type="text"
            value={newFolderName}
            onChange={(e) => setNewFolderName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                e.stopPropagation();
                void handleCreateFolder();
              }
            }}
            placeholder="Folder name..."
            className="orr-input h-7 min-w-0 flex-1 px-2 text-[11px]"
          />
          <button
            type="button"
            disabled={!newFolderName.trim()}
            onClick={() => void handleCreateFolder()}
            className="orr-btn-primary h-7 px-2.5 text-[11px]"
          >
            Create
          </button>
        </div>
      )}

      {/* Current Directory Header */}
      {listing && (
        <div className="flex items-center justify-between gap-2 px-1 text-[10px]">
          <span
            className="mono truncate text-[var(--text-muted)]"
            title={listing.current_path}
          >
            {listing.current_path}
          </span>
          <button
            type="button"
            onClick={() => onSelectPath(listing.current_path)}
            className="shrink-0 font-medium text-[var(--accent)] hover:underline"
          >
            Select folder
          </button>
        </div>
      )}

      {error && (
        <div className="rounded-md bg-[var(--status-error)]/10 px-2 py-1 text-[11px] text-[var(--status-error)]">
          {error}
        </div>
      )}

      {/* Directory Entries */}
      <div className="h-[200px] divide-y divide-[var(--border-hairline)]/40 overflow-y-auto rounded-md border border-[var(--border-hairline)] bg-[var(--bg-panel)]">
        {loading && !listing ? (
          <div className="flex h-full items-center justify-center text-[11px] text-[var(--text-muted)]">
            Loading directory...
          </div>
        ) : !listing || listing.entries.length === 0 ? (
          <div className="flex h-full items-center justify-center text-[11px] text-[var(--text-muted)]">
            No matching folders or files.
          </div>
        ) : (
          listing.entries.map((entry) => {
            const isSelected = selectedPath === entry.path;
            const isDir = entry.kind === "dir";
            return (
              <div
                key={entry.path}
                className={`group flex items-center justify-between gap-2 px-2.5 py-1.5 text-[12px] transition-colors ${
                  isSelected
                    ? "bg-[var(--accent-soft)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                }`}
              >
                <button
                  type="button"
                  onClick={() => handleEntryClick(entry)}
                  onDoubleClick={() => handleEntryDoubleClick(entry)}
                  className="flex min-w-0 flex-1 items-center gap-2 text-left"
                >
                  {isDir ? (
                    <Folder
                      className={`h-3.5 w-3.5 shrink-0 ${
                        isSelected ? "text-[var(--accent)]" : "text-[var(--text-muted)]"
                      }`}
                    />
                  ) : (
                    <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[var(--signal-teal)]" />
                  )}
                  <span className="truncate">{entry.name}</span>
                  {entry.is_git_repo && (
                    <span className="mono shrink-0 rounded bg-[var(--accent-soft)] px-1 py-0.25 text-[9px] font-medium text-[var(--accent)]">
                      git
                    </span>
                  )}
                </button>
                {isDir && (
                  <button
                    type="button"
                    aria-label={`Open ${entry.name}`}
                    onClick={() => handleEnterDirectory(entry.path)}
                    className="rounded p-0.5 text-[var(--text-muted)] opacity-60 hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)] group-hover:opacity-100"
                  >
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
