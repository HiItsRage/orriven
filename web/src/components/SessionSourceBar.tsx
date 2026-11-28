import {
  ChevronDown,
  ChevronRight,
  DownloadCloud,
  ExternalLink,
  FileCode2,
  Folder,
  GitBranch,
  GitCommit,
  Globe,
  History,
  Plus,
  RefreshCw,
  UploadCloud,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type {
  GitAuthStatus,
  GitCommitDetail,
  GitDiffInfo,
  GitStatusInfo,
  SessionItem,
  SessionSourceType,
} from "../types/orriven";
import type { ChangesSubTab } from "./GitChangesView";
import { WorkspaceTargetForm } from "./WorkspaceTargetForm";
import {
  PatchHunkPreview,
  formatCommitRelativeTime,
  formatFileStats,
  getGitStatusMeta,
  splitRepoPath,
} from "./gitHelpers";
import { SelectMenu } from "./ui/SelectMenu";

interface SessionSourceBarProps {
  session: SessionItem | null;
  defaultProjectRoot: string;
  gitStatus: GitStatusInfo | null;
  gitAuth: GitAuthStatus | null;
  busy: boolean;
  onUpdateSource: (payload: {
    source_type: SessionSourceType;
    local_path?: string;
    github_url?: string;
    github_branch?: string;
  }) => Promise<void>;
  onSaveGitToken: (token: string) => Promise<void>;
  onGitClone: () => Promise<void>;
  onGitCheckout: (branch: string, create: boolean) => Promise<void>;
  onGitPull: () => Promise<void>;
  onGitCommit: (message: string) => Promise<void>;
  onGitPush: () => Promise<void>;
  onRefreshGit: () => Promise<void>;
  onInspectChanges?: (opts: {
    tab: ChangesSubTab;
    filePath?: string;
    commitSha?: string;
  }) => void;
}

export function SessionSourceBar({
  session,
  defaultProjectRoot,
  gitStatus,
  gitAuth,
  busy,
  onUpdateSource,
  onSaveGitToken,
  onGitClone,
  onGitCheckout,
  onGitPull,
  onGitCommit,
  onGitPush,
  onRefreshGit,
  onInspectChanges,
}: SessionSourceBarProps) {
  const [sourcePopoverOpen, setSourcePopoverOpen] = useState(false);
  const [gitPopoverOpen, setGitPopoverOpen] = useState(false);
  const [browserOpen, setBrowserOpen] = useState(false);
  const [gitTab, setGitTab] = useState<"changes" | "history">("changes");
  const [expandedFile, setExpandedFile] = useState<string | null>(null);
  const [fileDiffCache, setFileDiffCache] = useState<Record<string, GitDiffInfo>>({});
  const [loadingFileDiff, setLoadingFileDiff] = useState<string | null>(null);
  const [expandedCommitSha, setExpandedCommitSha] = useState<string | null>(null);
  const [commitDetailCache, setCommitDetailCache] = useState<
    Record<string, GitCommitDetail>
  >({});
  const [loadingCommitSha, setLoadingCommitSha] = useState<string | null>(null);

  const [sourceType, setSourceType] = useState<SessionSourceType>(
    session?.source_type ?? "local"
  );
  const [localPath, setLocalPath] = useState(session?.project_root ?? "");
  const [githubUrl, setGithubUrl] = useState(session?.github_url ?? "");
  const [githubBranch, setGithubBranch] = useState(session?.github_branch ?? "");
  const [newBranch, setNewBranch] = useState("");
  const [commitMsg, setCommitMsg] = useState("");

  const sourceRef = useRef<HTMLDivElement>(null);
  const gitRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setSourceType(session?.source_type ?? "local");
    setLocalPath(
      session
        ? session.focus_file
          ? `${session.project_root}/${session.focus_file}`
          : session.project_root
        : ""
    );
    setGithubUrl(session?.github_url ?? "");
    setGithubBranch(session?.github_branch ?? "");
  }, [
    session?.session_id,
    session?.source_type,
    session?.project_root,
    session?.focus_file,
    session?.github_url,
    session?.github_branch,
  ]);

  useEffect(() => {
    if (!sourcePopoverOpen && !gitPopoverOpen) return;
    const handleOutside = (e: MouseEvent) => {
      if (
        sourcePopoverOpen &&
        sourceRef.current &&
        !sourceRef.current.contains(e.target as Node)
      ) {
        setSourcePopoverOpen(false);
      }
      if (
        gitPopoverOpen &&
        gitRef.current &&
        !gitRef.current.contains(e.target as Node)
      ) {
        setGitPopoverOpen(false);
      }
    };
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setSourcePopoverOpen(false);
        setGitPopoverOpen(false);
      }
    };
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleEsc);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleEsc);
    };
  }, [sourcePopoverOpen, gitPopoverOpen]);

  useEffect(() => {
    setFileDiffCache({});
    setExpandedFile(null);
  }, [gitStatus?.changed_files.length, gitStatus?.branch, session?.session_id]);

  useEffect(() => {
    setCommitDetailCache({});
    setExpandedCommitSha(null);
  }, [session?.session_id]);

  if (!session) return null;

  const handleApplySource = async (e: React.FormEvent) => {
    e.preventDefault();
    if (sourceType === "local") {
      await onUpdateSource({
        source_type: "local",
        local_path: localPath.trim() || defaultProjectRoot,
      });
    } else {
      await onUpdateSource({
        source_type: "github",
        github_url: githubUrl.trim(),
        github_branch: githubBranch.trim() || undefined,
      });
    }
    setSourcePopoverOpen(false);
  };

  const handleCreateBranch = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newBranch.trim();
    if (!trimmed) return;
    await onGitCheckout(trimmed, true);
    setNewBranch("");
  };

  const handleCommit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = commitMsg.trim();
    if (!trimmed) return;
    await onGitCommit(trimmed);
    setCommitMsg("");
  };

  const sourceTargetLabel = session.focus_file
    ? session.focus_file
    : session.source_type === "github" && session.github_url
      ? session.github_url
          .replace("https://github.com/", "")
          .replace(/\.git$/, "")
      : session.project_root.split(/[\\/]/).filter(Boolean).pop() || "Workspace";

  const branchOptions = (gitStatus?.branches ?? []).map((br) => ({
    value: br,
    label: br,
    icon: <GitBranch className="h-3.5 w-3.5" />,
  }));

  const fileChanges = gitStatus?.file_changes ?? [];
  const changedCount =
    fileChanges.length > 0 ? fileChanges.length : (gitStatus?.changed_files.length ?? 0);
  const recentCommits = gitStatus?.recent_commits ?? [];

  const handleToggleFilePreview = async (filePath: string) => {
    if (expandedFile === filePath) {
      setExpandedFile(null);
      return;
    }
    setExpandedFile(filePath);
    if (fileDiffCache[filePath]) return;
    setLoadingFileDiff(filePath);
    try {
      const diff = await api.getSessionGitDiff(session.session_id, filePath);
      setFileDiffCache((prev) => ({ ...prev, [filePath]: diff }));
    } catch {
      // Leave cache empty on failure
    } finally {
      setLoadingFileDiff(null);
    }
  };

  const handleToggleCommitPreview = async (sha: string) => {
    if (expandedCommitSha === sha) {
      setExpandedCommitSha(null);
      return;
    }
    setExpandedCommitSha(sha);
    if (commitDetailCache[sha]) return;
    setLoadingCommitSha(sha);
    try {
      const detail = await api.getSessionGitCommitDetail(session.session_id, sha);
      setCommitDetailCache((prev) => ({ ...prev, [sha]: detail }));
    } catch {
      // Leave cache empty on failure
    } finally {
      setLoadingCommitSha(null);
    }
  };

  return (
    <div className="flex items-center gap-2">
      {/* Workspace Target Selector Popover */}
      <div ref={sourceRef} className="relative">
        <button
          type="button"
          aria-label="Workspace target"
          onClick={() => {
            setSourcePopoverOpen((v) => !v);
            setGitPopoverOpen(false);
          }}
          className={`orr-btn-secondary h-8 px-2.5 text-[12px] ${
            sourcePopoverOpen
              ? "border-[var(--accent-border)] bg-[var(--bg-hover)] text-[var(--text-primary)]"
              : ""
          }`}
        >
          {session.source_type === "github" ? (
            <Globe className="h-3.5 w-3.5 text-[var(--accent)]" />
          ) : session.focus_file ? (
            <FileCode2 className="h-3.5 w-3.5 text-[var(--accent)]" />
          ) : (
            <Folder className="h-3.5 w-3.5 text-[var(--accent)]" />
          )}
          <span className="max-w-[160px] truncate text-[var(--text-primary)]">
            {sourceTargetLabel}
          </span>
          <ChevronDown
            className={`h-3.5 w-3.5 text-[var(--text-muted)] transition-transform ${
              sourcePopoverOpen ? "rotate-180" : ""
            }`}
          />
        </button>

        <AnimatePresence>
          {sourcePopoverOpen && (
            <motion.div
              initial={{ opacity: 0, y: -5, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -4, scale: 0.98 }}
              transition={{ duration: 0.14 }}
              style={{ boxShadow: "var(--shadow-popover)" }}
              className={`absolute right-0 top-full z-50 mt-2 max-w-[92vw] rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-popover)] p-4 transition-[width] duration-150 ${
                browserOpen && sourceType === "local" ? "w-[490px]" : "w-[440px]"
              }`}
            >
              <div className="mb-3 flex items-center justify-between">
                <div>
                  <h3 className="text-[13px] font-semibold text-[var(--text-primary)]">
                    Session Workspace Target
                  </h3>
                  <p className="text-[11px] text-[var(--text-muted)]">
                    Link a local folder, a specific file, or a GitHub repository.
                  </p>
                </div>
              </div>

              <WorkspaceTargetForm
                sourceType={sourceType}
                onSourceTypeChange={setSourceType}
                localPath={localPath}
                onLocalPathChange={setLocalPath}
                githubUrl={githubUrl}
                onGithubUrlChange={setGithubUrl}
                githubBranch={githubBranch}
                onGithubBranchChange={setGithubBranch}
                defaultProjectRoot={defaultProjectRoot}
                gitAuth={gitAuth}
                browserOpen={browserOpen}
                onToggleBrowser={() => setBrowserOpen((v) => !v)}
                onConfirmBrowserPath={(chosen) => {
                  setLocalPath(chosen);
                  void onUpdateSource({
                    source_type: "local",
                    local_path: chosen,
                  });
                  setSourcePopoverOpen(false);
                }}
                onSaveGitToken={onSaveGitToken}
                onSubmit={handleApplySource}
                submitLabel="Link target"
                busy={busy}
              />
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      {/* Git Controls: Clone CTA OR Branch Selector + Git Sync Popover */}
      {session.source_type === "github" &&
      session.github_url &&
      !gitStatus?.is_git_repo ? (
        <button
          type="button"
          disabled={busy}
          onClick={() => void onGitClone()}
          className="orr-btn-primary h-8 px-3 text-[12px]"
        >
          <DownloadCloud className="h-3.5 w-3.5" />
          <span>Clone repo</span>
        </button>
      ) : gitStatus?.is_git_repo ? (
        <>
          <SelectMenu
            ariaLabel="Git branch"
            value={gitStatus.branch}
            options={branchOptions}
            disabled={busy}
            align="right"
            onChange={(br) => void onGitCheckout(br, false)}
            triggerClassName="h-8 px-2.5 max-w-[160px]"
            menuWidthClass="min-w-[240px]"
            footerSlot={
              <form onSubmit={handleCreateBranch} className="flex gap-1.5">
                <input
                  type="text"
                  value={newBranch}
                  onChange={(e) => setNewBranch(e.target.value)}
                  placeholder="New branch..."
                  className="orr-input mono min-w-0 flex-1 px-2 py-1 text-[11px]"
                />
                <button
                  type="submit"
                  disabled={busy || !newBranch.trim()}
                  className="orr-btn-secondary h-7 px-2 text-[11px]"
                >
                  <Plus className="h-3 w-3" />
                  <span>Create</span>
                </button>
              </form>
            }
          />

          <div ref={gitRef} className="relative">
            <button
              type="button"
              onClick={() => {
                setGitPopoverOpen((v) => !v);
                setSourcePopoverOpen(false);
              }}
              className={`orr-btn-secondary h-8 px-2.5 text-[12px] ${
                gitPopoverOpen
                  ? "border-[var(--accent-border)] bg-[var(--bg-hover)] text-[var(--text-primary)]"
                  : ""
              }`}
            >
              <GitCommit className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
              <span>Git</span>
              {changedCount > 0 && (
                <span className="mono tabular inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-[var(--accent-soft)] px-1 text-[10px] font-semibold text-[var(--accent)]">
                  {changedCount}
                </span>
              )}
            </button>

            <AnimatePresence>
              {gitPopoverOpen && (
                <motion.div
                  role="dialog"
                  aria-label="Repository Sync"
                  initial={{ opacity: 0, y: -5, scale: 0.98 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: -4, scale: 0.98 }}
                  transition={{ duration: 0.14 }}
                  style={{ boxShadow: "var(--shadow-popover)" }}
                  className="absolute right-0 top-full z-50 mt-2 w-[470px] max-w-[94vw] rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-popover)] p-4"
                >
                  <div className="mb-3 flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h3 className="text-[13px] font-semibold text-[var(--text-primary)]">
                        Repository Sync · {gitStatus.branch}
                      </h3>
                      <div className="mono mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-muted)]">
                        <span>
                          {gitStatus.clean
                            ? "Working tree clean"
                            : `${changedCount} changed file(s)`}
                        </span>
                        {!gitStatus.clean && (
                          <span className="tabular flex items-center gap-1.5">
                            <span className="text-[var(--status-ok)]">
                              +{gitStatus.total_additions ?? 0}
                            </span>
                            <span className="text-[var(--status-error)]">
                              -{gitStatus.total_deletions ?? 0}
                            </span>
                          </span>
                        )}
                        {(gitStatus.staged_count ?? 0) > 0 && (
                          <span className="rounded bg-[var(--signal-teal-soft)] px-1.5 py-0.25 text-[10px] text-[var(--signal-teal)]">
                            {gitStatus.staged_count} staged
                          </span>
                        )}
                        {(gitStatus.ahead > 0 || gitStatus.behind > 0) && (
                          <span>
                            ↑{gitStatus.ahead} ↓{gitStatus.behind}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {onInspectChanges && (
                        <button
                          type="button"
                          onClick={() => {
                            onInspectChanges({
                              tab: gitTab === "history" ? "history" : "working",
                              filePath: expandedFile ?? undefined,
                              commitSha: expandedCommitSha ?? undefined,
                            });
                            setGitPopoverOpen(false);
                          }}
                          className="orr-btn-secondary h-7 px-2 text-[11px]"
                        >
                          <ExternalLink className="h-3 w-3" />
                          <span>Full diff</span>
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={busy}
                        aria-label="Refresh git status"
                        onClick={() => void onRefreshGit()}
                        className="orr-btn-secondary h-7 w-7 p-0"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Changes vs Commit History Tabs */}
                  <div className="mb-3 grid grid-cols-2 gap-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-1">
                    <button
                      type="button"
                      onClick={() => setGitTab("changes")}
                      className={`inline-flex items-center justify-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors ${
                        gitTab === "changes"
                          ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
                          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <FileCode2 className="h-3.5 w-3.5 text-[var(--accent)]" />
                      <span>Changes</span>
                      {changedCount > 0 && (
                        <span className="mono tabular rounded-full bg-[var(--bg-hover)] px-1.5 text-[10px]">
                          {changedCount}
                        </span>
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => setGitTab("history")}
                      className={`inline-flex items-center justify-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors ${
                        gitTab === "history"
                          ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
                          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <History className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
                      <span>Commit History</span>
                      {recentCommits.length > 0 && (
                        <span className="mono tabular rounded-full bg-[var(--bg-hover)] px-1.5 text-[10px]">
                          {recentCommits.length}
                        </span>
                      )}
                    </button>
                  </div>

                  {gitTab === "changes" ? (
                    <>
                      {changedCount > 0 ? (
                        <div className="mb-3 max-h-60 divide-y divide-[var(--border-hairline)]/60 overflow-y-auto rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]">
                          {(fileChanges.length > 0
                            ? fileChanges
                            : gitStatus.changed_files.map((p) => ({
                                path: p,
                                old_path: null,
                                index_status: " ",
                                worktree_status: "M",
                                status: "modified",
                                status_code: "M",
                                staged: false,
                                unstaged: true,
                                additions: null,
                                deletions: null,
                                binary: false,
                                is_dir: false,
                              }))
                          ).map((fc) => {
                            const meta = getGitStatusMeta(fc);
                            const stats = formatFileStats(fc);
                            const { dir, name } = splitRepoPath(fc.path);
                            const isExpanded = expandedFile === fc.path;
                            const cachedDiff = fileDiffCache[fc.path];
                            return (
                              <div key={fc.path}>
                                <button
                                  type="button"
                                  title={fc.path}
                                  onClick={() => void handleToggleFilePreview(fc.path)}
                                  className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left transition-colors hover:bg-[var(--bg-hover)]/60"
                                >
                                  <div className="flex min-w-0 items-center gap-2">
                                    <ChevronRight
                                      className={`h-3 w-3 shrink-0 text-[var(--text-muted)] transition-transform ${
                                        isExpanded ? "rotate-90" : ""
                                      }`}
                                    />
                                    <span
                                      title={meta.label}
                                      className="mono inline-flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded text-[9.5px] font-semibold"
                                      style={{
                                        color: meta.color,
                                        backgroundColor: meta.bg,
                                      }}
                                    >
                                      {meta.short}
                                    </span>
                                    <div className="min-w-0">
                                      <div className="flex items-center gap-1.5">
                                        <span className="mono truncate text-[11.5px] font-medium text-[var(--text-primary)]">
                                          {name}
                                        </span>
                                        {fc.staged && (
                                          <span className="shrink-0 rounded bg-[var(--signal-teal-soft)] px-1 text-[9px] text-[var(--signal-teal)]">
                                            staged
                                          </span>
                                        )}
                                      </div>
                                      {dir && (
                                        <div className="mono truncate text-[10px] text-[var(--text-muted)]">
                                          {dir}
                                        </div>
                                      )}
                                    </div>
                                  </div>

                                  <div className="mono tabular flex shrink-0 items-center gap-1.5 text-[10.5px]">
                                    {stats.addLabel && (
                                      <span className="text-[var(--status-ok)]">
                                        {stats.addLabel}
                                      </span>
                                    )}
                                    {stats.delLabel && (
                                      <span className="text-[var(--status-error)]">
                                        {stats.delLabel}
                                      </span>
                                    )}
                                    {stats.note && (
                                      <span className="text-[var(--text-muted)]">
                                        {stats.note}
                                      </span>
                                    )}
                                  </div>
                                </button>

                                {isExpanded && (
                                  <div className="border-t border-[var(--border-hairline)]/60 bg-[var(--bg-panel)]">
                                    <div className="flex items-center justify-between border-b border-[var(--border-hairline)]/60 px-2.5 py-1 text-[10px] text-[var(--text-muted)]">
                                      <span>
                                        {meta.label} ·{" "}
                                        {fc.staged && fc.unstaged
                                          ? "Staged & modified"
                                          : fc.staged
                                            ? "Staged for commit"
                                            : fc.status === "untracked"
                                              ? "New untracked path"
                                              : "Working tree modification"}
                                      </span>
                                      {onInspectChanges && (
                                        <button
                                          type="button"
                                          onClick={() => {
                                            onInspectChanges({
                                              tab: "working",
                                              filePath: fc.path,
                                            });
                                            setGitPopoverOpen(false);
                                          }}
                                          className="font-medium text-[var(--accent)] hover:underline"
                                        >
                                          Side-by-side diff
                                        </button>
                                      )}
                                    </div>
                                    <div className="max-h-36 overflow-y-auto">
                                      {loadingFileDiff === fc.path ? (
                                        <div className="px-2.5 py-2 text-[11px] text-[var(--text-muted)]">
                                          Loading diff...
                                        </div>
                                      ) : cachedDiff ? (
                                        cachedDiff.binary ? (
                                          <div className="px-2.5 py-2 text-[11px] text-[var(--text-muted)]">
                                            Binary file changed.
                                          </div>
                                        ) : (
                                          <PatchHunkPreview
                                            patch={cachedDiff.patch}
                                            maxLines={36}
                                          />
                                        )
                                      ) : (
                                        <div className="px-2.5 py-2 text-[11px] text-[var(--text-muted)]">
                                          Diff unavailable.
                                        </div>
                                      )}
                                    </div>
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      ) : (
                        <div className="mb-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2.5 text-[11.5px] text-[var(--text-muted)]">
                          Working tree clean — all edits committed.
                        </div>
                      )}

                      <form onSubmit={handleCommit} className="space-y-2.5">
                        <input
                          type="text"
                          value={commitMsg}
                          onChange={(e) => setCommitMsg(e.target.value)}
                          placeholder="Commit message..."
                          className="orr-input w-full px-3 py-2 text-[12px]"
                        />
                        <div className="grid grid-cols-3 gap-2">
                          <button
                            type="submit"
                            disabled={busy || !commitMsg.trim()}
                            className="orr-btn-primary h-8 text-[12px]"
                          >
                            <GitCommit className="h-3.5 w-3.5" />
                            <span>Commit</span>
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onGitPull()}
                            className="orr-btn-secondary h-8 text-[12px]"
                          >
                            <DownloadCloud className="h-3.5 w-3.5" />
                            <span>Pull</span>
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onGitPush()}
                            className="orr-btn-secondary h-8 text-[12px]"
                          >
                            <UploadCloud className="h-3.5 w-3.5" />
                            <span>Push</span>
                          </button>
                        </div>
                      </form>
                    </>
                  ) : (
                    <div className="space-y-2.5">
                      <div className="max-h-68 divide-y divide-[var(--border-hairline)]/60 overflow-y-auto rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]">
                        {recentCommits.length === 0 ? (
                          <div className="px-3 py-4 text-center text-[11.5px] text-[var(--text-muted)]">
                            No commits recorded in this repository yet.
                          </div>
                        ) : (
                          recentCommits.map((commit) => {
                            const isExpanded = expandedCommitSha === commit.sha;
                            const detail = commitDetailCache[commit.sha];
                            return (
                              <div key={commit.sha}>
                                <button
                                  type="button"
                                  onClick={() => void handleToggleCommitPreview(commit.sha)}
                                  className="block w-full px-2.5 py-2 text-left transition-colors hover:bg-[var(--bg-hover)]/60"
                                >
                                  <div className="flex items-center justify-between gap-2">
                                    <div className="flex min-w-0 items-center gap-1.5">
                                      <ChevronRight
                                        className={`h-3 w-3 shrink-0 text-[var(--text-muted)] transition-transform ${
                                          isExpanded ? "rotate-90" : ""
                                        }`}
                                      />
                                      <span className="mono rounded bg-[var(--bg-panel)] px-1.5 py-0.25 text-[10px] font-medium text-[var(--text-secondary)]">
                                        {commit.short_sha}
                                      </span>
                                      {commit.refs.slice(0, 2).map((ref) => (
                                        <span
                                          key={ref}
                                          className="mono truncate rounded bg-[var(--signal-teal-soft)] px-1.5 py-0.25 text-[9.5px] text-[var(--signal-teal)]"
                                        >
                                          {ref}
                                        </span>
                                      ))}
                                    </div>
                                    <span
                                      className="shrink-0 text-[10px] text-[var(--text-muted)]"
                                      title={commit.authored_at}
                                    >
                                      {formatCommitRelativeTime(commit.authored_at)}
                                    </span>
                                  </div>
                                  <div className="mt-1 truncate pl-4 text-[11.5px] font-medium text-[var(--text-primary)]">
                                    {commit.subject}
                                  </div>
                                  <div className="mt-0.5 flex items-center justify-between pl-4 text-[10px] text-[var(--text-muted)]">
                                    <span className="truncate">{commit.author_name}</span>
                                    <span className="mono tabular shrink-0">
                                      {commit.files_changed}f ·{" "}
                                      <span className="text-[var(--status-ok)]">
                                        +{commit.insertions}
                                      </span>{" "}
                                      <span className="text-[var(--status-error)]">
                                        -{commit.deletions}
                                      </span>
                                    </span>
                                  </div>
                                </button>

                                {isExpanded && (
                                  <div className="border-t border-[var(--border-hairline)]/60 bg-[var(--bg-panel)] px-3 py-2">
                                    {loadingCommitSha === commit.sha ? (
                                      <div className="text-[11px] text-[var(--text-muted)]">
                                        Loading commit files...
                                      </div>
                                    ) : detail ? (
                                      <div className="space-y-1.5">
                                        {detail.commit.body && (
                                          <p className="whitespace-pre-wrap text-[11px] text-[var(--text-secondary)]">
                                            {detail.commit.body}
                                          </p>
                                        )}
                                        <div className="max-h-28 space-y-1 overflow-y-auto">
                                          {detail.files.map((df) => {
                                            const meta = getGitStatusMeta(df);
                                            const stats = formatFileStats(df);
                                            return (
                                              <div
                                                key={df.path}
                                                className="mono flex items-center justify-between gap-2 text-[10px]"
                                              >
                                                <div className="flex min-w-0 items-center gap-1.5">
                                                  <span
                                                    className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded text-[9px] font-semibold"
                                                    style={{
                                                      color: meta.color,
                                                      backgroundColor: meta.bg,
                                                    }}
                                                  >
                                                    {meta.short}
                                                  </span>
                                                  <span className="truncate text-[var(--text-secondary)]">
                                                    {df.path}
                                                  </span>
                                                </div>
                                                <span className="tabular shrink-0">
                                                  {stats.addLabel && (
                                                    <span className="text-[var(--status-ok)]">
                                                      {stats.addLabel}{" "}
                                                    </span>
                                                  )}
                                                  {stats.delLabel && (
                                                    <span className="text-[var(--status-error)]">
                                                      {stats.delLabel}
                                                    </span>
                                                  )}
                                                </span>
                                              </div>
                                            );
                                          })}
                                        </div>
                                        {onInspectChanges && (
                                          <button
                                            type="button"
                                            onClick={() => {
                                              onInspectChanges({
                                                tab: "history",
                                                commitSha: commit.sha,
                                              });
                                              setGitPopoverOpen(false);
                                            }}
                                            className="text-[10.5px] font-medium text-[var(--accent)] hover:underline"
                                          >
                                            Inspect commit diff in Changes view →
                                          </button>
                                        )}
                                      </div>
                                    ) : null}
                                  </div>
                                )}
                              </div>
                            );
                          })
                        )}
                      </div>

                      <div className="grid grid-cols-3 gap-2">
                        {onInspectChanges ? (
                          <button
                            type="button"
                            onClick={() => {
                              onInspectChanges({ tab: "history" });
                              setGitPopoverOpen(false);
                            }}
                            className="orr-btn-secondary h-8 text-[11.5px]"
                          >
                            <History className="h-3.5 w-3.5" />
                            <span>All history</span>
                          </button>
                        ) : (
                          <span />
                        )}
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void onGitPull()}
                          className="orr-btn-secondary h-8 text-[12px]"
                        >
                          <DownloadCloud className="h-3.5 w-3.5" />
                          <span>Pull</span>
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void onGitPush()}
                          className="orr-btn-secondary h-8 text-[12px]"
                        >
                          <UploadCloud className="h-3.5 w-3.5" />
                          <span>Push</span>
                        </button>
                      </div>
                    </div>
                  )}
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </>
      ) : null}
    </div>
  );
}
