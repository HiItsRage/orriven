import {
  FileCode2,
  FolderOpen,
  GitBranch,
  GitCommit,
  GitPullRequest,
  History,
  RefreshCw,
  Search,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type {
  ChangeProposalItem,
  GitCommitDetail,
  GitCommitInfo,
  GitDiffInfo,
  GitStatusInfo,
  ThemeMode,
} from "../types/orriven";
import { DiffInspector } from "./DiffInspector";
import { StatusIndicator } from "./StatusIndicator";
import {
  PatchHunkPreview,
  SafeDiffEditor,
  detectLanguageFromPath,
  formatCommitRelativeTime,
  formatFileStats,
  getGitStatusMeta,
  splitRepoPath,
} from "./gitHelpers";

export type ChangesSubTab = "working" | "history" | "proposals";

interface GitChangesViewProps {
  sessionId: string | null;
  gitStatus: GitStatusInfo | null;
  proposals: ChangeProposalItem[];
  selectedProposalId: string | null;
  onSelectProposalId: (id: string) => void;
  onApproveProposal: (id: string) => void;
  onRejectProposal: (id: string) => void;
  onRevertProposal?: (id: string) => void;
  onRefreshGit: () => Promise<void>;
  themeMode: ThemeMode;
  requestedTab?: ChangesSubTab | null;
  requestedFile?: string | null;
  requestedCommitSha?: string | null;
  onClearRequest?: () => void;
}

export function GitChangesView({
  sessionId,
  gitStatus,
  proposals,
  selectedProposalId,
  onSelectProposalId,
  onApproveProposal,
  onRejectProposal,
  onRevertProposal,
  onRefreshGit,
  themeMode,
  requestedTab,
  requestedFile,
  requestedCommitSha,
  onClearRequest,
}: GitChangesViewProps) {
  const fileChanges = gitStatus?.file_changes ?? [];
  const hasGit = Boolean(gitStatus?.is_git_repo);

  const defaultTab: ChangesSubTab = hasGit
    ? fileChanges.length > 0
      ? "working"
      : proposals.length > 0
        ? "proposals"
        : "history"
    : "proposals";

  const [activeTab, setActiveTab] = useState<ChangesSubTab>(defaultTab);
  const [userPickedTab, setUserPickedTab] = useState(false);
  const [statusFilter, setStatusFilter] = useState<
    "all" | "staged" | "unstaged" | "untracked"
  >("all");
  const [fileQuery, setFileQuery] = useState("");
  const [renderSideBySide, setRenderSideBySide] = useState(true);

  const [selectedWorkingPath, setSelectedWorkingPath] = useState<string | null>(null);
  const [workingDiff, setWorkingDiff] = useState<GitDiffInfo | null>(null);
  const [workingDiffLoading, setWorkingDiffLoading] = useState(false);
  const [diffNonce, setDiffNonce] = useState(0);

  const [commits, setCommits] = useState<GitCommitInfo[]>([]);
  const [commitsHasMore, setCommitsHasMore] = useState(false);
  const [commitsLoading, setCommitsLoading] = useState(false);
  const [selectedCommitSha, setSelectedCommitSha] = useState<string | null>(null);
  const [commitDetail, setCommitDetail] = useState<GitCommitDetail | null>(null);
  const [commitDetailLoading, setCommitDetailLoading] = useState(false);
  const [selectedCommitFile, setSelectedCommitFile] = useState<string | null>(null);
  const [commitFileDiff, setCommitFileDiff] = useState<GitDiffInfo | null>(null);

  useEffect(() => {
    setUserPickedTab(false);
  }, [sessionId]);

  useEffect(() => {
    if (!requestedTab) return;
    setActiveTab(requestedTab);
    setUserPickedTab(true);
    if (requestedFile && requestedTab === "working") {
      setSelectedWorkingPath(requestedFile);
    }
    if (requestedCommitSha && requestedTab === "history") {
      setSelectedCommitSha(requestedCommitSha);
    }
    onClearRequest?.();
  }, [requestedTab, requestedFile, requestedCommitSha, onClearRequest]);

  useEffect(() => {
    if (!hasGit && activeTab !== "proposals") {
      setActiveTab("proposals");
      return;
    }
    if (hasGit && !userPickedTab && !requestedTab) {
      setActiveTab(
        fileChanges.length > 0 ? "working" : proposals.length > 0 ? "proposals" : "history"
      );
    }
  }, [hasGit, activeTab, userPickedTab, requestedTab, fileChanges.length, proposals.length]);

  const recentCommitsKey = (gitStatus?.recent_commits ?? [])
    .map((c) => c.sha)
    .join(",");

  // Seed initial commit list from gitStatus without unnecessary array churn
  useEffect(() => {
    const incoming = gitStatus?.recent_commits;
    if (!incoming) {
      setCommits([]);
      setCommitsHasMore(false);
      return;
    }
    setCommits((prev) => {
      if (
        prev.length > incoming.length ||
        (prev.length === incoming.length &&
          prev.map((c) => c.sha).join(",") === recentCommitsKey)
      ) {
        return prev;
      }
      return incoming;
    });
    if (incoming.length >= 15) {
      setCommitsHasMore(true);
    }
  }, [recentCommitsKey, sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  const loadFullHistory = useCallback(
    async (skip = 0, append = false) => {
      if (!sessionId || !hasGit) return;
      setCommitsLoading(true);
      try {
        const res = await api.getSessionGitLog(sessionId, 30, skip);
        setCommits((prev) => (append ? [...prev, ...res.commits] : res.commits));
        setCommitsHasMore(res.has_more);
      } finally {
        setCommitsLoading(false);
      }
    },
    [sessionId, hasGit]
  );

  useEffect(() => {
    if (activeTab === "history" && sessionId && hasGit && commits.length === 0) {
      void loadFullHistory(0, false);
    }
  }, [activeTab, sessionId, hasGit, commits.length, loadFullHistory]);

  const filteredFiles = useMemo(() => {
    return fileChanges.filter((fc) => {
      if (statusFilter === "staged" && !fc.staged) return false;
      if (statusFilter === "unstaged" && (!fc.unstaged || fc.status === "untracked")) {
        return false;
      }
      if (statusFilter === "untracked" && fc.status !== "untracked") return false;
      if (fileQuery.trim()) {
        return fc.path.toLowerCase().includes(fileQuery.trim().toLowerCase());
      }
      return true;
    });
  }, [fileChanges, statusFilter, fileQuery]);

  // Ensure a valid file selection in Working Changes
  useEffect(() => {
    if (fileChanges.length === 0) {
      setSelectedWorkingPath(null);
      setWorkingDiff(null);
      return;
    }
    if (!selectedWorkingPath || !fileChanges.some((f) => f.path === selectedWorkingPath)) {
      setSelectedWorkingPath(fileChanges[0]?.path ?? null);
    }
  }, [fileChanges, selectedWorkingPath]);

  const selectedWorkingMeta =
    fileChanges.find((fc) => fc.path === selectedWorkingPath) ?? null;

  const selectedWorkingSig = selectedWorkingMeta
    ? `${selectedWorkingMeta.path}|${selectedWorkingMeta.status_code}|${selectedWorkingMeta.additions ?? ""}|${selectedWorkingMeta.deletions ?? ""}|${gitStatus?.branch ?? ""}`
    : `${selectedWorkingPath ?? ""}|${gitStatus?.branch ?? ""}`;

  useEffect(() => {
    if (activeTab !== "working" || !sessionId || !selectedWorkingPath) return;
    let cancelled = false;
    setWorkingDiffLoading((prev) =>
      workingDiff && workingDiff.path === selectedWorkingPath ? prev : true
    );
    api
      .getSessionGitDiff(sessionId, selectedWorkingPath)
      .then((diff) => {
        if (!cancelled) setWorkingDiff(diff);
      })
      .catch(() => {
        if (!cancelled) setWorkingDiff(null);
      })
      .finally(() => {
        if (!cancelled) setWorkingDiffLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // Only re-fetch when the selected path's status/stat signature changes or manual refresh is clicked
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, sessionId, selectedWorkingPath, selectedWorkingSig, diffNonce]);

  // Ensure a commit selection in History
  useEffect(() => {
    if (commits.length === 0) {
      setSelectedCommitSha(null);
      setCommitDetail(null);
      return;
    }
    if (!selectedCommitSha || !commits.some((c) => c.sha === selectedCommitSha)) {
      setSelectedCommitSha(commits[0]?.sha ?? null);
    }
  }, [commits, selectedCommitSha]);

  useEffect(() => {
    if (activeTab !== "history" || !sessionId || !selectedCommitSha) return;
    let cancelled = false;
    setCommitDetailLoading(true);
    setSelectedCommitFile(null);
    setCommitFileDiff(null);
    api
      .getSessionGitCommitDetail(sessionId, selectedCommitSha)
      .then((detail) => {
        if (cancelled) return;
        setCommitDetail(detail);
        if (detail.files.length > 0) {
          setSelectedCommitFile(detail.files[0]?.path ?? null);
        }
      })
      .catch(() => {
        if (!cancelled) setCommitDetail(null);
      })
      .finally(() => {
        if (!cancelled) setCommitDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeTab, sessionId, selectedCommitSha]);

  useEffect(() => {
    if (
      activeTab !== "history" ||
      !sessionId ||
      !selectedCommitSha ||
      !selectedCommitFile
    ) {
      return;
    }
    let cancelled = false;
    api
      .getSessionGitDiff(sessionId, selectedCommitFile, selectedCommitSha)
      .then((diff) => {
        if (!cancelled) setCommitFileDiff(diff);
      })
      .catch(() => {
        if (!cancelled) setCommitFileDiff(null);
      });
    return () => {
      cancelled = true;
    };
  }, [activeTab, sessionId, selectedCommitSha, selectedCommitFile]);

  const activeProposal =
    proposals.find((p) => p.proposal_id === selectedProposalId) ?? proposals[0] ?? null;

  return (
    <div className="flex h-full flex-col bg-[var(--bg-canvas)]">
      {/* Sub-view Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-2">
        <div className="flex items-center gap-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-0.5">
          {hasGit && (
            <button
              type="button"
              onClick={() => {
                setUserPickedTab(true);
                setActiveTab("working");
              }}
              className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors ${
                activeTab === "working"
                  ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              <FileCode2 className="h-3.5 w-3.5 text-[var(--accent)]" />
              <span>Working Changes</span>
              <span className="mono tabular rounded-full bg-[var(--bg-hover)] px-1.5 py-0.25 text-[10px] text-[var(--text-secondary)]">
                {fileChanges.length}
              </span>
            </button>
          )}
          {hasGit && (
            <button
              type="button"
              onClick={() => {
                setUserPickedTab(true);
                setActiveTab("history");
              }}
              className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors ${
                activeTab === "history"
                  ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              <History className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
              <span>Commit History</span>
              <span className="mono tabular rounded-full bg-[var(--bg-hover)] px-1.5 py-0.25 text-[10px] text-[var(--text-secondary)]">
                {commits.length}
              </span>
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setUserPickedTab(true);
              setActiveTab("proposals");
            }}
            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors ${
              activeTab === "proposals"
                ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            <GitPullRequest className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
            <span>Agent Proposals</span>
            {proposals.length > 0 && (
              <span className="mono tabular rounded-full bg-[var(--accent-soft)] px-1.5 py-0.25 text-[10px] text-[var(--accent)]">
                {proposals.length}
              </span>
            )}
          </button>
        </div>

        {hasGit && activeTab !== "proposals" && (
          <div className="flex items-center gap-2 text-[11px] text-[var(--text-secondary)]">
            <span className="mono inline-flex items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-0.5">
              <GitBranch className="h-3 w-3 text-[var(--accent)]" />
              {gitStatus?.branch}
            </span>
            {activeTab === "working" && fileChanges.length > 0 && (
              <span className="mono tabular flex items-center gap-1.5">
                <span className="text-[var(--status-ok)]">
                  +{gitStatus?.total_additions ?? 0}
                </span>
                <span className="text-[var(--status-error)]">
                  -{gitStatus?.total_deletions ?? 0}
                </span>
              </span>
            )}
            <button
              type="button"
              onClick={() => setRenderSideBySide((v) => !v)}
              className="orr-btn-secondary h-7 px-2.5 text-[11px]"
            >
              {renderSideBySide ? "Side-by-side" : "Inline diff"}
            </button>
            <button
              type="button"
              aria-label="Refresh changes"
              onClick={() => {
                setDiffNonce((n) => n + 1);
                void onRefreshGit();
                if (activeTab === "history") void loadFullHistory(0, false);
              }}
              className="orr-btn-secondary h-7 w-7 p-0"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* Mode 1: Working Tree Changes */}
      {activeTab === "working" && (
        <div className="flex min-h-0 flex-1">
          <aside className="flex w-[310px] shrink-0 flex-col border-r border-[var(--border-hairline)] bg-[var(--bg-panel)]">
            <div className="space-y-2 border-b border-[var(--border-hairline)] p-3">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                <input
                  type="text"
                  value={fileQuery}
                  onChange={(e) => setFileQuery(e.target.value)}
                  placeholder="Filter changed files..."
                  className="orr-input h-7 w-full pl-8 pr-2 text-[11px]"
                />
              </div>

              <div className="flex flex-wrap gap-1 text-[10px]">
                {(
                  [
                    ["all", `All (${fileChanges.length})`],
                    ["staged", `Staged (${gitStatus?.staged_count ?? 0})`],
                    ["unstaged", `Modified (${gitStatus?.unstaged_count ?? 0})`],
                    ["untracked", `Untracked (${gitStatus?.untracked_count ?? 0})`],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setStatusFilter(key)}
                    className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                      statusFilter === key
                        ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                        : "bg-[var(--bg-canvas)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)]/60 overflow-y-auto">
              {filteredFiles.length === 0 ? (
                <div className="flex h-full items-center justify-center p-4 text-center text-[12px] text-[var(--text-muted)]">
                  {fileChanges.length === 0
                    ? "Working tree is clean — no uncommitted edits."
                    : "No changed files match your filter."}
                </div>
              ) : (
                filteredFiles.map((fc) => {
                  const meta = getGitStatusMeta(fc);
                  const stats = formatFileStats(fc);
                  const { dir, name } = splitRepoPath(fc.path);
                  const active = fc.path === selectedWorkingPath;
                  return (
                    <button
                      key={fc.path}
                      type="button"
                      onClick={() => setSelectedWorkingPath(fc.path)}
                      className={`flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition-colors ${
                        active
                          ? "bg-[var(--accent-soft)]"
                          : "hover:bg-[var(--bg-hover)]/60"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span
                          title={meta.label}
                          className="mono inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-[10px] font-semibold"
                          style={{ color: meta.color, backgroundColor: meta.bg }}
                        >
                          {meta.short}
                        </span>
                        <div className="min-w-0">
                          <div className="truncate text-[12px] font-medium text-[var(--text-primary)]">
                            {name}
                          </div>
                          {dir && (
                            <div className="mono truncate text-[10px] text-[var(--text-muted)]">
                              {dir}
                            </div>
                          )}
                          {fc.old_path && (
                            <div className="mono truncate text-[10px] text-[var(--signal-teal)]">
                              from {fc.old_path}
                            </div>
                          )}
                        </div>
                      </div>

                      <div className="mono tabular flex shrink-0 flex-col items-end gap-0.5 text-[10px]">
                        <div className="flex items-center gap-1">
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
                            <span className="text-[var(--text-muted)]">{stats.note}</span>
                          )}
                        </div>
                        {fc.staged && (
                          <span className="rounded bg-[var(--signal-teal-soft)] px-1 text-[9px] text-[var(--signal-teal)]">
                            staged
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </aside>

          <div className="flex min-w-0 flex-1 flex-col">
            {!selectedWorkingPath ? (
              <div className="flex h-full items-center justify-center text-[13px] text-[var(--text-muted)]">
                Select a changed file to inspect its diff.
              </div>
            ) : (
              <>
                <div className="flex items-center justify-between border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-2.5">
                  <div className="flex min-w-0 items-center gap-2.5">
                    {selectedWorkingMeta && (
                      <span
                        className="mono rounded px-1.5 py-0.5 text-[10px] font-semibold"
                        style={{
                          color: getGitStatusMeta(selectedWorkingMeta).color,
                          backgroundColor: getGitStatusMeta(selectedWorkingMeta).bg,
                        }}
                      >
                        {getGitStatusMeta(selectedWorkingMeta).label}
                      </span>
                    )}
                    <span className="mono truncate text-[12px] font-medium text-[var(--text-primary)]">
                      {selectedWorkingPath}
                    </span>
                    {selectedWorkingMeta?.staged && (
                      <span className="rounded bg-[var(--signal-teal-soft)] px-1.5 py-0.5 text-[10px] text-[var(--signal-teal)]">
                        Staged
                      </span>
                    )}
                    {selectedWorkingMeta?.unstaged &&
                      selectedWorkingMeta.status !== "untracked" && (
                        <span className="rounded bg-[var(--bg-hover)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                          Unstaged edits
                        </span>
                      )}
                  </div>
                  {workingDiff && (
                    <div className="mono tabular flex shrink-0 items-center gap-2 text-[11px]">
                      <span className="text-[var(--status-ok)]">
                        +{workingDiff.additions}
                      </span>
                      <span className="text-[var(--status-error)]">
                        -{workingDiff.deletions}
                      </span>
                    </div>
                  )}
                </div>

                <div className="min-h-0 flex-1 overflow-auto">
                  {workingDiffLoading ? (
                    <div className="flex h-full items-center justify-center text-[12px] text-[var(--text-muted)]">
                      Loading diff...
                    </div>
                  ) : !workingDiff ? (
                    <div className="flex h-full items-center justify-center text-[12px] text-[var(--text-muted)]">
                      Could not load diff for {selectedWorkingPath}.
                    </div>
                  ) : workingDiff.binary ? (
                    <div className="flex h-full items-center justify-center text-[12px] text-[var(--text-muted)]">
                      Binary file changed ({workingDiff.path}).
                    </div>
                  ) : workingDiff.is_dir ? (
                    <div className="p-4">
                      <div className="mb-2 flex items-center gap-2 text-[12px] font-medium text-[var(--text-primary)]">
                        <FolderOpen className="h-4 w-4 text-[var(--accent)]" />
                        <span>Untracked folder contents ({workingDiff.additions} files)</span>
                      </div>
                      <PatchHunkPreview patch={workingDiff.patch} maxLines={120} />
                    </div>
                  ) : (
                    <SafeDiffEditor
                      original={workingDiff.original}
                      modified={workingDiff.modified}
                      language={detectLanguageFromPath(workingDiff.path)}
                      theme={themeMode === "light" ? "light" : "vs-dark"}
                      options={{
                        readOnly: true,
                        minimap: { enabled: false },
                        fontSize: 12,
                        renderSideBySide,
                        scrollBeyondLastLine: false,
                      }}
                    />
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* Mode 2: Commit History */}
      {activeTab === "history" && (
        <div className="flex min-h-0 flex-1">
          <aside className="flex w-[340px] shrink-0 flex-col border-r border-[var(--border-hairline)] bg-[var(--bg-panel)]">
            <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)]/60 overflow-y-auto">
              {commits.length === 0 ? (
                <div className="flex h-full items-center justify-center p-4 text-center text-[12px] text-[var(--text-muted)]">
                  {commitsLoading ? "Loading commit history..." : "No commits recorded yet."}
                </div>
              ) : (
                commits.map((commit) => {
                  const active = commit.sha === selectedCommitSha;
                  return (
                    <button
                      key={commit.sha}
                      type="button"
                      onClick={() => setSelectedCommitSha(commit.sha)}
                      className={`block w-full px-3.5 py-2.5 text-left transition-colors ${
                        active
                          ? "bg-[var(--accent-soft)]"
                          : "hover:bg-[var(--bg-hover)]/60"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <GitCommit className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                          <span className="mono rounded bg-[var(--bg-canvas)] px-1.5 py-0.25 text-[10px] font-medium text-[var(--text-secondary)]">
                            {commit.short_sha}
                          </span>
                          {commit.refs.slice(0, 2).map((ref) => (
                            <span
                              key={ref}
                              className="mono truncate rounded bg-[var(--signal-teal-soft)] px-1.5 py-0.25 text-[9.5px] font-medium text-[var(--signal-teal)]"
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

                      <div className="mt-1 truncate text-[12px] font-medium text-[var(--text-primary)]">
                        {commit.subject}
                      </div>

                      <div className="mt-1 flex items-center justify-between gap-2 text-[10.5px] text-[var(--text-muted)]">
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
                  );
                })
              )}
              {commitsHasMore && (
                <div className="p-2.5 text-center">
                  <button
                    type="button"
                    disabled={commitsLoading}
                    onClick={() => void loadFullHistory(commits.length, true)}
                    className="orr-btn-secondary h-7 w-full text-[11px]"
                  >
                    {commitsLoading ? "Loading..." : "Load older commits"}
                  </button>
                </div>
              )}
            </div>
          </aside>

          <div className="flex min-w-0 flex-1 flex-col">
            {commitDetailLoading ? (
              <div className="flex h-full items-center justify-center text-[12px] text-[var(--text-muted)]">
                Loading commit details...
              </div>
            ) : !commitDetail ? (
              <div className="flex h-full items-center justify-center text-[12px] text-[var(--text-muted)]">
                Select a commit from history to inspect its changes.
              </div>
            ) : (
              <>
                <div className="border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h2 className="text-[14px] font-semibold text-[var(--text-primary)]">
                        {commitDetail.commit.subject}
                      </h2>
                      {commitDetail.commit.body && (
                        <p className="mt-1 whitespace-pre-wrap text-[12px] text-[var(--text-secondary)]">
                          {commitDetail.commit.body}
                        </p>
                      )}
                    </div>
                    <span className="mono shrink-0 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)]">
                      {commitDetail.commit.sha.slice(0, 12)}
                    </span>
                  </div>

                  <div className="mt-2 flex flex-wrap items-center gap-3 text-[11px] text-[var(--text-muted)]">
                    <span>
                      {commitDetail.commit.author_name}{" "}
                      {commitDetail.commit.author_email
                        ? `<${commitDetail.commit.author_email}>`
                        : ""}
                    </span>
                    <span>·</span>
                    <span>{new Date(commitDetail.commit.authored_at).toLocaleString()}</span>
                    <span>·</span>
                    <span className="mono tabular">
                      {commitDetail.files.length} file(s),{" "}
                      <span className="text-[var(--status-ok)]">
                        +{commitDetail.commit.insertions}
                      </span>{" "}
                      <span className="text-[var(--status-error)]">
                        -{commitDetail.commit.deletions}
                      </span>
                    </span>
                  </div>
                </div>

                <div className="flex min-h-0 flex-1">
                  {/* Files touched by this commit */}
                  <div className="w-[260px] shrink-0 divide-y divide-[var(--border-hairline)]/60 overflow-y-auto border-r border-[var(--border-hairline)] bg-[var(--bg-panel)]/60">
                    {commitDetail.files.map((fc) => {
                      const meta = getGitStatusMeta(fc);
                      const stats = formatFileStats(fc);
                      const { dir, name } = splitRepoPath(fc.path);
                      const active = fc.path === selectedCommitFile;
                      return (
                        <button
                          key={fc.path}
                          type="button"
                          onClick={() => setSelectedCommitFile(fc.path)}
                          className={`flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition-colors ${
                            active
                              ? "bg-[var(--accent-soft)]"
                              : "hover:bg-[var(--bg-hover)]/60"
                          }`}
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <span
                              title={meta.label}
                              className="mono inline-flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded text-[9.5px] font-semibold"
                              style={{ color: meta.color, backgroundColor: meta.bg }}
                            >
                              {meta.short}
                            </span>
                            <div className="min-w-0">
                              <div className="truncate text-[11.5px] font-medium text-[var(--text-primary)]">
                                {name}
                              </div>
                              {dir && (
                                <div className="mono truncate text-[9.5px] text-[var(--text-muted)]">
                                  {dir}
                                </div>
                              )}
                            </div>
                          </div>
                          <span className="mono tabular shrink-0 text-[10px]">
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
                            {stats.note && (
                              <span className="text-[var(--text-muted)]">{stats.note}</span>
                            )}
                          </span>
                        </button>
                      );
                    })}
                  </div>

                  {/* Monaco Diff for Selected Commit File */}
                  <div className="min-w-0 flex-1 overflow-auto">
                    {commitFileDiff ? (
                      commitFileDiff.binary ? (
                        <div className="flex h-full items-center justify-center text-[12px] text-[var(--text-muted)]">
                          Binary file changed ({commitFileDiff.path}).
                        </div>
                      ) : (
                        <SafeDiffEditor
                          original={commitFileDiff.original}
                          modified={commitFileDiff.modified}
                          language={detectLanguageFromPath(commitFileDiff.path)}
                          theme={themeMode === "light" ? "light" : "vs-dark"}
                          options={{
                            readOnly: true,
                            minimap: { enabled: false },
                            fontSize: 12,
                            renderSideBySide,
                            scrollBeyondLastLine: false,
                          }}
                        />
                      )
                    ) : (
                      <PatchHunkPreview patch={commitDetail.patch} maxLines={250} />
                    )}
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* Mode 3: Agent Proposals */}
      {activeTab === "proposals" &&
        (activeProposal ? (
          <div className="flex min-h-0 flex-1">
            <div className="w-[260px] shrink-0 divide-y divide-[var(--border-hairline)] overflow-y-auto border-r border-[var(--border-hairline)] bg-[var(--bg-panel)]">
              {proposals.map((item) => (
                <button
                  key={item.proposal_id}
                  type="button"
                  onClick={() => onSelectProposalId(item.proposal_id)}
                  className={`block w-full px-4 py-3 text-left transition-colors ${
                    item.proposal_id === activeProposal.proposal_id
                      ? "bg-[var(--accent-soft)]"
                      : "hover:bg-[var(--bg-hover)]/60"
                  }`}
                >
                  <div className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                    {item.summary}
                  </div>
                  <div className="mt-1 flex items-center justify-between text-[12px] text-[var(--text-secondary)]">
                    <span>{item.files_changed.length} file(s)</span>
                    <StatusIndicator status={item.status} />
                  </div>
                </button>
              ))}
            </div>
            <div className="min-w-0 flex-1">
              <DiffInspector
                proposal={activeProposal}
                themeMode={themeMode}
                onApprove={onApproveProposal}
                onReject={onRejectProposal}
                onRevert={onRevertProposal}
              />
            </div>
          </div>
        ) : (
          <div className="flex h-full items-center justify-center bg-[var(--bg-canvas)] text-[13px] text-[var(--text-muted)]">
            No agent change proposals submitted for this run yet.
          </div>
        ))}
    </div>
  );
}
