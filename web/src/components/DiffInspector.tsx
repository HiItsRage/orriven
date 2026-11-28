import { useMemo, useState } from "react";
import { parseMultiFilePatch } from "../api/client";
import type { ChangeProposalItem, ThemeMode } from "../types/orriven";
import { SafeDiffEditor } from "./gitHelpers";
import { StatusIndicator } from "./StatusIndicator";

interface DiffInspectorProps {
  proposal: ChangeProposalItem;
  themeMode: ThemeMode;
  onApprove: (id: string) => void;
  onReject: (id: string) => void;
  onRevert?: (id: string) => void;
}

export function DiffInspector({
  proposal,
  themeMode,
  onApprove,
  onReject,
  onRevert,
}: DiffInspectorProps) {
  const parsedFiles = useMemo(
    () => parseMultiFilePatch(proposal.patch_text),
    [proposal.patch_text]
  );
  const [selectedFileIndex, setSelectedFileIndex] = useState(0);

  const activeFile = parsedFiles[selectedFileIndex] ?? parsedFiles[0] ?? null;
  const fallbackPath = proposal.files_changed[0]?.path ?? "patch.diff";
  const canAct =
    proposal.status === "awaiting_review" || proposal.status === "pending_checks";
  const canRevert =
    Boolean(onRevert) &&
    (proposal.status === "merged" || proposal.status === "approved") &&
    proposal.patch_text.trim().length > 0;

  return (
    <div className="flex h-full flex-col bg-[var(--bg-canvas)]">
      <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-4 py-3">
        <div className="min-w-0">
          <div className="truncate text-[15px] font-medium text-[var(--text-primary)]">
            {proposal.summary}
          </div>
          <div className="mt-1 flex items-center gap-3 text-[12px] text-[var(--text-secondary)]">
            <span>{proposal.author_agent_id}</span>
            <span className="text-[var(--text-muted)]">/</span>
            <span className="mono">{activeFile?.filePath ?? fallbackPath}</span>
            <span className="text-[var(--text-muted)]">/</span>
            <span>{proposal.files_changed.length} file(s)</span>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-3">
          <StatusIndicator status={proposal.status} />
          {canAct && (
            <>
              <button
                type="button"
                onClick={() => onReject(proposal.proposal_id)}
                className="orr-btn-secondary h-8 px-3 text-[12px]"
              >
                Request changes
              </button>
              <button
                type="button"
                onClick={() => onApprove(proposal.proposal_id)}
                className="orr-btn-primary h-8 px-3 text-[12px]"
              >
                Approve merge
              </button>
            </>
          )}
          {canRevert && onRevert && (
            <button
              type="button"
              onClick={() => onRevert(proposal.proposal_id)}
              className="orr-btn-secondary h-8 px-3 text-[12px] text-[var(--status-error)]"
            >
              Revert patch
            </button>
          )}
        </div>
      </div>

      {parsedFiles.length > 1 && (
        <div className="flex items-center gap-1 overflow-x-auto border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4">
          {parsedFiles.map((file, idx) => (
            <button
              key={`${file.filePath}-${idx}`}
              type="button"
              onClick={() => setSelectedFileIndex(idx)}
              className={`mono border-b-2 px-3 py-2 text-[12px] whitespace-nowrap ${
                idx === selectedFileIndex
                  ? "border-[var(--accent)] text-[var(--text-primary)]"
                  : "border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              {file.filePath}
            </button>
          ))}
        </div>
      )}

      <div className="min-h-0 flex-1">
        <SafeDiffEditor
          original={activeFile?.original ?? ""}
          modified={activeFile?.modified ?? ""}
          language="plaintext"
          theme={themeMode === "light" ? "light" : "vs-dark"}
          options={{
            readOnly: true,
            minimap: { enabled: false },
            fontSize: 12,
            renderSideBySide: true,
            scrollBeyondLastLine: false,
          }}
        />
      </div>
    </div>
  );
}
