import { Check, Copy, FileCode2, Loader2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { SessionFilePayload } from "../types/orriven";
import type { FileLinkTarget } from "./RichMarkup";

interface WorkspaceFileModalProps {
  sessionId: string | null;
  target: FileLinkTarget | null;
  onOpenInSidebar?: (target: FileLinkTarget) => void;
  onClose: () => void;
}

export function WorkspaceFileModal({
  sessionId,
  target,
  onOpenInSidebar,
  onClose,
}: WorkspaceFileModalProps) {
  const [data, setData] = useState<SessionFilePayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!sessionId || !target) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .readSessionFile(sessionId, target.path, target.startLine, target.endLine)
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setData(null);
          setError(err instanceof Error ? err.message : "Failed to load file.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId, target]);

  useEffect(() => {
    if (!target) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [target, onClose]);

  if (!target) return null;

  const handleCopyPath = () => {
    void navigator.clipboard?.writeText(data?.path ?? target.path).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1400);
    });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-label="Workspace file preview"
        data-testid="file-preview-dialog"
        className="flex max-h-[82vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--bg-panel)] shadow-2xl"
      >
        <div className="flex items-center justify-between gap-3 border-b border-[var(--border-hairline)] px-4 py-3">
          <div className="flex min-w-0 items-center gap-2">
            <FileCode2 className="h-4 w-4 shrink-0 text-[var(--tone-sky)]" />
            <span className="mono truncate text-[12.5px] font-semibold text-[var(--text-primary)]">
              {data?.path ?? target.path}
            </span>
            {target.startLine !== undefined && (
              <span className="mono rounded bg-[var(--signal-teal-soft)] px-1.5 py-0.5 text-[10.5px] text-[var(--signal-teal)]">
                L{target.startLine}
                {target.endLine && target.endLine !== target.startLine
                  ? `–L${target.endLine}`
                  : ""}
              </span>
            )}
          </div>
          <div className="flex items-center gap-1.5">
            {onOpenInSidebar && (
              <button
                type="button"
                onClick={() => {
                  onOpenInSidebar({
                    ...target,
                    path: data?.path ?? target.path,
                  });
                  onClose();
                }}
                className="orr-btn-secondary h-7 px-2.5 text-[11px] text-[var(--signal-teal)]"
              >
                <span>
                  {target.startLine !== undefined
                    ? `Jump to L${target.startLine} in Editor`
                    : "Open in Editor"}
                </span>
              </button>
            )}
            <button
              type="button"
              onClick={handleCopyPath}
              className="orr-btn-secondary h-7 px-2.5 text-[11px]"
            >
              {copied ? <Check className="h-3 w-3 text-[var(--status-ok)]" /> : <Copy className="h-3 w-3" />}
              <span>{copied ? "Copied" : "Copy path"}</span>
            </button>
            <button
              type="button"
              aria-label="Close file preview"
              onClick={onClose}
              className="rounded-md p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="min-h-[180px] flex-1 overflow-auto bg-[var(--bg-canvas)]">
          {loading ? (
            <div className="flex h-44 items-center justify-center gap-2 text-[12px] text-[var(--text-secondary)]">
              <Loader2 className="h-4 w-4 animate-spin text-[var(--signal-teal)]" />
              <span>Loading file contents...</span>
            </div>
          ) : error ? (
            <div className="p-6 text-[12.5px] text-[var(--status-error)]">{error}</div>
          ) : data ? (
            <div className="mono py-2 text-[11.5px] leading-relaxed">
              {data.lines.map((entry) => {
                const highlighted =
                  target.startLine !== undefined &&
                  entry.line >= target.startLine &&
                  entry.line <= (target.endLine ?? target.startLine);
                return (
                  <div
                    key={entry.line}
                    className={`flex px-4 ${
                      highlighted ? "bg-[var(--signal-teal-soft)]" : "hover:bg-[var(--bg-hover)]/35"
                    }`}
                  >
                    <span
                      className={`tabular w-12 shrink-0 select-none pr-3 text-right ${
                        highlighted
                          ? "font-semibold text-[var(--signal-teal)]"
                          : "text-[var(--text-muted)]"
                      }`}
                    >
                      {entry.line}
                    </span>
                    <span className="whitespace-pre text-[var(--text-primary)]">
                      {entry.text || " "}
                    </span>
                  </div>
                );
              })}
              {data.truncated && (
                <div className="border-t border-[var(--border-hairline)] px-4 py-2 text-[11px] text-[var(--text-muted)]">
                  Showing lines {data.view_start}–{data.view_end} of {data.total_lines}.
                </div>
              )}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
