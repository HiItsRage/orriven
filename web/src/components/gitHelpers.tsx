import { DiffEditor, type DiffOnMount } from "@monaco-editor/react";
import { useEffect, useRef } from "react";
import type { GitFileChange } from "../types/orriven";

export interface GitStatusPresentation {
  short: string;
  label: string;
  color: string;
  bg: string;
}

const STATUS_STYLE_MAP: Record<string, GitStatusPresentation> = {
  modified: {
    short: "M",
    label: "Modified",
    color: "var(--status-warn)",
    bg: "rgba(245, 158, 11, 0.14)",
  },
  added: {
    short: "A",
    label: "Added",
    color: "var(--status-ok)",
    bg: "rgba(52, 211, 153, 0.14)",
  },
  deleted: {
    short: "D",
    label: "Deleted",
    color: "var(--status-error)",
    bg: "rgba(239, 68, 68, 0.14)",
  },
  renamed: {
    short: "R",
    label: "Renamed",
    color: "var(--signal-teal)",
    bg: "var(--signal-teal-soft)",
  },
  copied: {
    short: "C",
    label: "Copied",
    color: "var(--signal-teal)",
    bg: "var(--signal-teal-soft)",
  },
  untracked: {
    short: "??",
    label: "Untracked",
    color: "var(--accent)",
    bg: "var(--accent-soft)",
  },
  conflicted: {
    short: "U",
    label: "Conflicted",
    color: "var(--status-error)",
    bg: "rgba(239, 68, 68, 0.18)",
  },
};

export function getGitStatusMeta(change: GitFileChange): GitStatusPresentation {
  return (
    STATUS_STYLE_MAP[change.status] ?? {
      short: change.status_code || "M",
      label: change.status || "Changed",
      color: "var(--text-secondary)",
      bg: "var(--bg-hover)",
    }
  );
}

export function splitRepoPath(filePath: string): { dir: string; name: string } {
  const clean = filePath.replace(/\/$/, "");
  const slashIdx = clean.lastIndexOf("/");
  if (slashIdx < 0) {
    return { dir: "", name: filePath };
  }
  return {
    dir: filePath.slice(0, slashIdx + 1),
    name: filePath.slice(slashIdx + 1),
  };
}

export function formatCommitRelativeTime(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  const diffSec = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86_400) return `${Math.floor(diffSec / 3600)}h ago`;
  if (diffSec < 2_592_000) return `${Math.floor(diffSec / 86_400)}d ago`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

export function detectLanguageFromPath(filePath: string): string {
  const lower = filePath.toLowerCase();
  if (lower.endsWith(".py")) return "python";
  if (lower.endsWith(".ts") || lower.endsWith(".tsx")) return "typescript";
  if (lower.endsWith(".js") || lower.endsWith(".jsx") || lower.endsWith(".mjs")) return "javascript";
  if (lower.endsWith(".json")) return "json";
  if (lower.endsWith(".md")) return "markdown";
  if (lower.endsWith(".css")) return "css";
  if (lower.endsWith(".html") || lower.endsWith(".htm")) return "html";
  if (lower.endsWith(".yml") || lower.endsWith(".yaml")) return "yaml";
  if (lower.endsWith(".toml") || lower.endsWith(".ini")) return "ini";
  if (lower.endsWith(".sh")) return "shell";
  return "plaintext";
}

export function formatFileStats(change: GitFileChange): {
  addLabel: string | null;
  delLabel: string | null;
  note: string | null;
} {
  if (change.is_dir) {
    return { addLabel: null, delLabel: null, note: "dir" };
  }
  if (change.binary) {
    return { addLabel: null, delLabel: null, note: "bin" };
  }
  return {
    addLabel:
      change.additions !== null && change.additions > 0 ? `+${change.additions}` : null,
    delLabel:
      change.deletions !== null && change.deletions > 0 ? `-${change.deletions}` : null,
    note:
      change.additions === 0 && change.deletions === 0 ? "0" : null,
  };
}

export function PatchHunkPreview({
  patch,
  maxLines = 80,
}: {
  patch: string;
  maxLines?: number;
}) {
  if (!patch.trim()) {
    return (
      <div className="px-2.5 py-2 text-[11px] text-[var(--text-muted)]">
        No textual diff available.
      </div>
    );
  }

  const allLines = patch.split("\n");
  const lines = allLines.slice(0, maxLines);

  return (
    <div className="mono overflow-x-auto bg-[var(--bg-canvas)] text-[10.5px] leading-[1.45]">
      {lines.map((line, idx) => {
        const isHunk = line.startsWith("@@");
        const isMeta =
          line.startsWith("diff --git") ||
          line.startsWith("index ") ||
          line.startsWith("---") ||
          line.startsWith("+++");
        const isAdd = !isMeta && line.startsWith("+");
        const isDel = !isMeta && line.startsWith("-");

        return (
          <div
            key={idx}
            className={`whitespace-pre px-2.5 py-[1px] ${
              isAdd
                ? "bg-[rgba(52,211,153,0.12)] text-[var(--status-ok)]"
                : isDel
                  ? "bg-[rgba(239,68,68,0.12)] text-[var(--status-error)]"
                  : isHunk
                    ? "bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                    : isMeta
                      ? "text-[var(--text-muted)]"
                      : "text-[var(--text-secondary)]"
            }`}
          >
            {line || " "}
          </div>
        );
      })}
      {allLines.length > maxLines && (
        <div className="border-t border-[var(--border-hairline)] px-2.5 py-1 text-[10px] text-[var(--text-muted)]">
          Showing {maxLines} of {allLines.length} lines...
        </div>
      )}
    </div>
  );
}

type DiffEditorInstance = Parameters<DiffOnMount>[0];
type DiffModelPair = ReturnType<DiffEditorInstance["getModel"]>;

export function SafeDiffEditor({
  original,
  modified,
  language,
  theme,
  options,
}: {
  original: string;
  modified: string;
  language: string;
  theme: string;
  options?: Record<string, unknown>;
}) {
  const modelsRef = useRef<DiffModelPair>(null);

  useEffect(() => {
    return () => {
      const pair = modelsRef.current;
      modelsRef.current = null;
      if (!pair) return;
      queueMicrotask(() => {
        pair.original?.dispose();
        pair.modified?.dispose();
      });
    };
  }, []);

  return (
    <DiffEditor
      original={original}
      modified={modified}
      language={language}
      theme={theme}
      keepCurrentOriginalModel
      keepCurrentModifiedModel
      onMount={(editor) => {
        modelsRef.current = editor.getModel();
      }}
      options={options}
    />
  );
}
