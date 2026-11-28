import { Folder, FolderOpen, Globe, KeyRound } from "lucide-react";
import { useState, type ReactNode } from "react";
import type { GitAuthStatus, SessionSourceType } from "../types/orriven";
import { FolderBrowser } from "./FolderBrowser";

interface WorkspaceTargetFormProps {
  sourceType: SessionSourceType;
  onSourceTypeChange: (mode: SessionSourceType) => void;
  localPath: string;
  onLocalPathChange: (path: string) => void;
  githubUrl: string;
  onGithubUrlChange: (url: string) => void;
  githubBranch: string;
  onGithubBranchChange: (branch: string) => void;
  defaultProjectRoot: string;
  gitAuth: GitAuthStatus | null;
  browserOpen: boolean;
  onToggleBrowser: () => void;
  onConfirmBrowserPath: (chosenPath: string) => void;
  onSaveGitToken: (token: string) => Promise<void>;
  onSubmit: (e: React.FormEvent) => Promise<void> | void;
  submitLabel: string;
  busy: boolean;
  showTitleField?: boolean;
  titleValue?: string;
  onTitleChange?: (value: string) => void;
  titlePlaceholder?: string;
  footerLeftExtra?: ReactNode;
}

export function WorkspaceTargetForm({
  sourceType,
  onSourceTypeChange,
  localPath,
  onLocalPathChange,
  githubUrl,
  onGithubUrlChange,
  githubBranch,
  onGithubBranchChange,
  defaultProjectRoot,
  gitAuth,
  browserOpen,
  onToggleBrowser,
  onConfirmBrowserPath,
  onSaveGitToken,
  onSubmit,
  submitLabel,
  busy,
  showTitleField = false,
  titleValue = "",
  onTitleChange,
  titlePlaceholder = "Optional — auto-named from folder",
  footerLeftExtra,
}: WorkspaceTargetFormProps) {
  const [tokenOpen, setTokenOpen] = useState(false);
  const [tokenInput, setTokenInput] = useState("");

  const handleSaveToken = async (e: React.FormEvent) => {
    e.preventDefault();
    await onSaveGitToken(tokenInput);
    setTokenInput("");
    setTokenOpen(false);
  };

  return (
    <div>
      <div className="mb-3 grid grid-cols-2 gap-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-1">
        <button
          type="button"
          onClick={() => onSourceTypeChange("local")}
          className={`inline-flex items-center justify-center gap-1.5 rounded-md px-2.5 py-1.5 text-[12px] font-medium transition-colors ${
            sourceType === "local"
              ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
              : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          }`}
        >
          <Folder className="h-3.5 w-3.5" />
          <span>Local path</span>
        </button>
        <button
          type="button"
          onClick={() => onSourceTypeChange("github")}
          className={`inline-flex items-center justify-center gap-1.5 rounded-md px-2.5 py-1.5 text-[12px] font-medium transition-colors ${
            sourceType === "github"
              ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
              : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          }`}
        >
          <Globe className="h-3.5 w-3.5" />
          <span>GitHub repo</span>
        </button>
      </div>

      <form onSubmit={onSubmit} className="space-y-3">
        {showTitleField && (
          <div>
            <label
              htmlFor="new-session-title-input"
              className="mb-1 block text-[11px] font-medium text-[var(--text-secondary)]"
            >
              Session title
            </label>
            <input
              id="new-session-title-input"
              type="text"
              value={titleValue}
              onChange={(e) => onTitleChange?.(e.target.value)}
              placeholder={titlePlaceholder}
              className="orr-input w-full px-3 py-2 text-[12px]"
            />
          </div>
        )}

        {sourceType === "local" ? (
          <div className="space-y-2.5">
            <div>
              <label className="mb-1 block text-[11px] font-medium text-[var(--text-secondary)]">
                Folder or single file path
              </label>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={localPath}
                  onChange={(e) => onLocalPathChange(e.target.value)}
                  placeholder={defaultProjectRoot || "Folder or single file path"}
                  className="orr-input mono min-w-0 flex-1 px-3 py-2 text-[12px]"
                />
                <button
                  type="button"
                  aria-label="Browse local folders"
                  onClick={onToggleBrowser}
                  className={`orr-btn-secondary h-[34px] shrink-0 px-2.5 text-[12px] ${
                    browserOpen
                      ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                      : ""
                  }`}
                >
                  <FolderOpen className="h-3.5 w-3.5" />
                  <span>Browse</span>
                </button>
              </div>
            </div>

            {browserOpen && (
              <FolderBrowser
                initialPath={localPath || defaultProjectRoot}
                selectedPath={localPath}
                onSelectPath={onLocalPathChange}
                onConfirmPath={onConfirmBrowserPath}
              />
            )}
          </div>
        ) : (
          <div className="space-y-2.5">
            <div>
              <label className="mb-1 block text-[11px] font-medium text-[var(--text-secondary)]">
                Repository URL or owner/repo
              </label>
              <input
                type="text"
                value={githubUrl}
                onChange={(e) => onGithubUrlChange(e.target.value)}
                placeholder="owner/repo or https://github.com/owner/repo"
                className="orr-input mono w-full px-3 py-2 text-[12px]"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-[var(--text-secondary)]">
                Branch (optional)
              </label>
              <input
                type="text"
                value={githubBranch}
                onChange={(e) => onGithubBranchChange(e.target.value)}
                placeholder="main"
                className="orr-input mono w-full px-3 py-2 text-[12px]"
              />
            </div>
          </div>
        )}

        <div className="flex items-center justify-between gap-2 pt-1">
          <div className="flex items-center gap-2">
            {sourceType === "github" && (
              <button
                type="button"
                onClick={() => setTokenOpen((v) => !v)}
                className="orr-btn-secondary h-8 px-2.5 text-[12px]"
              >
                <KeyRound className="h-3.5 w-3.5 text-[var(--accent)]" />
                <span>
                  {gitAuth?.token_configured ? "GitHub token set" : "Private repo token"}
                </span>
              </button>
            )}
            {footerLeftExtra}
          </div>

          <button
            type="submit"
            disabled={busy || (sourceType === "github" && !githubUrl.trim())}
            className="orr-btn-primary h-8 px-3.5 text-[12px]"
          >
            {submitLabel}
          </button>
        </div>
      </form>

      {tokenOpen && sourceType === "github" && (
        <form
          onSubmit={handleSaveToken}
          className="mt-3 space-y-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3"
        >
          <p className="text-[11px] text-[var(--text-secondary)]">
            Saved securely to <code className="mono">~/.orriven/.env</code> and never written to{" "}
            <code className="mono">.git/config</code>.
          </p>
          <div className="flex gap-2">
            <input
              type="password"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              placeholder="ghp_... (leave blank to clear)"
              className="orr-input mono min-w-0 flex-1 px-2.5 py-1.5 text-[12px]"
            />
            <button
              type="submit"
              disabled={busy}
              className="orr-btn-secondary h-8 px-3 text-[12px]"
            >
              {tokenInput.trim() ? "Save" : "Clear"}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
