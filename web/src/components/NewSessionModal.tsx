import { FolderPlus, X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState } from "react";
import type { GitAuthStatus, SessionSourceType } from "../types/orriven";
import { WorkspaceTargetForm } from "./WorkspaceTargetForm";

interface NewSessionModalProps {
  open: boolean;
  defaultProjectRoot: string;
  gitAuth: GitAuthStatus | null;
  busy: boolean;
  onClose: () => void;
  onCreate: (payload: {
    title?: string;
    source_type: SessionSourceType;
    local_path?: string;
    github_url?: string;
    github_branch?: string;
  }) => Promise<void>;
  onSaveGitToken: (token: string) => Promise<void>;
}

export function NewSessionModal({
  open,
  defaultProjectRoot,
  gitAuth,
  busy,
  onClose,
  onCreate,
  onSaveGitToken,
}: NewSessionModalProps) {
  const [title, setTitle] = useState("");
  const [sourceType, setSourceType] = useState<SessionSourceType>("local");
  const [localPath, setLocalPath] = useState(defaultProjectRoot);
  const [githubUrl, setGithubUrl] = useState("");
  const [githubBranch, setGithubBranch] = useState("");
  const [browserOpen, setBrowserOpen] = useState(true);

  useEffect(() => {
    if (!open) return;
    setTitle("");
    setSourceType("local");
    setLocalPath(defaultProjectRoot);
    setGithubUrl("");
    setGithubBranch("");
    setBrowserOpen(true);
  }, [open, defaultProjectRoot]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const submitSession = async (chosenLocal?: string) => {
    const trimmedTitle = title.trim();
    if (sourceType === "local") {
      await onCreate({
        ...(trimmedTitle ? { title: trimmedTitle } : {}),
        source_type: "local",
        local_path: (chosenLocal ?? localPath).trim() || defaultProjectRoot,
      });
    } else {
      await onCreate({
        ...(trimmedTitle ? { title: trimmedTitle } : {}),
        source_type: "github",
        github_url: githubUrl.trim(),
        github_branch: githubBranch.trim() || undefined,
      });
    }
    onClose();
  };

  const derivedFolder =
    localPath.trim().split(/[\\/]/).filter(Boolean).pop() || "Workspace";

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-xs"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) onClose();
          }}
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="New session"
            initial={{ opacity: 0, y: 8, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 6, scale: 0.98 }}
            transition={{ duration: 0.15 }}
            style={{ boxShadow: "var(--shadow-popover)" }}
            className="w-full max-w-[540px] rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-popover)] p-5"
          >
            <div className="mb-4 flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]">
                  <FolderPlus className="h-4 w-4" />
                </div>
                <div>
                  <h2 className="text-[14px] font-semibold text-[var(--text-primary)]">
                    New Session Workspace
                  </h2>
                  <p className="text-[11px] text-[var(--text-muted)]">
                    Pick a folder, file, or GitHub repo.
                  </p>
                </div>
              </div>
              <button
                type="button"
                aria-label="Close new session dialog"
                onClick={onClose}
                className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <X className="h-4 w-4" />
              </button>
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
                void submitSession(chosen);
              }}
              onSaveGitToken={onSaveGitToken}
              onSubmit={(e) => {
                e.preventDefault();
                void submitSession();
              }}
              submitLabel={busy ? "Creating..." : "Create session"}
              busy={busy}
              showTitleField
              titleValue={title}
              onTitleChange={setTitle}
              titlePlaceholder={`Auto (${derivedFolder}) or custom title...`}
              footerLeftExtra={
                <button
                  type="button"
                  onClick={onClose}
                  className="orr-btn-secondary h-8 px-3 text-[12px]"
                >
                  Cancel
                </button>
              }
            />
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
