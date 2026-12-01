import {
  Check,
  ChevronDown,
  ChevronRight,
  Download,
  FileText,
  GitBranch,
  Layers,
  Loader2,
  PanelLeftClose,
  Paperclip,
  RotateCcw,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  Terminal,
  X,
} from "lucide-react";
import { motion } from "motion/react";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import type {
  AttachmentUploadInput,
  EventItem,
  RunDetailPayload,
  SandboxCommandPayload,
  SessionItem,
  SessionMemoryStatus,
  SessionMessageItem,
  SessionUsageSummary,
  TaskRunItem,
  ThinkingStepItem,
} from "../types/orriven";
import { RichMarkup, type FileLinkTarget } from "./RichMarkup";
import { StatusIndicator } from "./StatusIndicator";
import { WorkspaceFileModal } from "./WorkspaceFileModal";
import { SelectMenu, type SelectOption } from "./ui/SelectMenu";

const MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024;
const MAX_ATTACHMENTS = 8;

interface StagedAttachment extends AttachmentUploadInput {
  id: string;
  isImage: boolean;
}

function formatElapsed(createdAt?: string, nowMs?: number): string {
  if (!createdAt || !nowMs) return "0s";
  const parsed = Date.parse(createdAt);
  if (Number.isNaN(parsed)) return "0s";
  const sec = Math.max(0, Math.floor((nowMs - parsed) / 1000));
  if (sec < 60) return `${sec}s`;
  const mins = Math.floor(sec / 60);
  const rem = sec % 60;
  return `${mins}m ${rem}s`;
}

function eventSemanticColor(eventType: string): string {
  if (eventType === "node_completed" || eventType === "run_completed" || eventType === "proposal_merged" || eventType === "agent_promoted") {
    return "var(--status-ok)";
  }
  if (eventType === "llm_retry" || eventType === "reassignment_requested") {
    return "var(--status-warn)";
  }
  if (eventType === "node_failed" || eventType === "run_failed" || eventType === "agent_destructed") {
    return "var(--status-error)";
  }
  if (eventType === "agent_spawned" || eventType === "node_started" || eventType === "cognitive_state_updated") {
    return "var(--signal-teal)";
  }
  return "var(--accent)";
}

function phaseBadgeTone(phase: string): string {
  if (phase === "act") return "text-[var(--signal-teal)] border-[var(--signal-teal)]/35 bg-[var(--signal-teal-soft)]";
  if (phase === "appraise" || phase === "reflect") return "text-[var(--status-ok)] border-[var(--status-ok)]/35 bg-[var(--status-ok)]/10";
  if (phase === "plan") return "text-[var(--accent)] border-[var(--accent)]/35 bg-[var(--accent-soft)]";
  return "text-[var(--text-secondary)] border-[var(--border-subtle)] bg-[var(--bg-canvas)]/70";
}

function deriveOrchestratorHeadline(
  activeRun: TaskRunItem | null,
  runDetail: RunDetailPayload | null | undefined,
  events: EventItem[]
): string {
  const activeInstances = (runDetail?.instances ?? []).filter((i) => i.status === "running");
  if (activeInstances.length > 0) {
    return `Orchestrating ${activeInstances.length} specialist${activeInstances.length === 1 ? "" : "s"}`;
  }
  const latestNonCog = [...events]
    .reverse()
    .find((e) => e.event_type !== "cognitive_state_updated");
  if (latestNonCog?.event_type === "group_updated") return "Organizing agent teams";
  if (latestNonCog?.event_type === "node_started") return "Assigning specialists";
  if (latestNonCog?.summary) {
    const clean = latestNonCog.summary.replace(/^Started run:\s*/i, "");
    if (latestNonCog.summary.includes("Planning")) return "Planning task graph";
    if (latestNonCog.summary.includes("Recalling")) return "Recalling memory & recipes";
    if (latestNonCog.summary.includes("MCP")) return "Connecting MCP tools";
    if (latestNonCog.summary.includes("workspace")) return "Preparing workspace";
    return clean.length > 52 ? `${clean.slice(0, 49)}...` : clean;
  }
  if (activeRun?.status === "planning") return "Planning task graph";
  return "Operating in background";
}

function exportSessionMarkdown(title: string, msgs: SessionMessageItem[]): void {
  const lines = [`# ${title || "Orriven Session Transcript"}`, ""];
  for (const m of msgs) {
    const who = m.role === "user" ? "User" : m.role === "system" ? "System" : "Orriven";
    lines.push(`## ${who} (${m.created_at.slice(11, 19)})`);
    lines.push(m.content || "");
    lines.push("");
  }
  const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${(title || "orriven-session").toLowerCase().replace(/[^a-z0-9_-]+/g, "-")}.md`;
  a.click();
  URL.revokeObjectURL(url);
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error || new Error("Failed to read file"));
    reader.readAsDataURL(file);
  });
}

export interface LiveTurnState {
  sessionId: string;
  status: "thinking" | "typing" | "delegating";
  steps: ThinkingStepItem[];
  draftReply: string;
  liveCommand?: SandboxCommandPayload | null;
}

interface SessionChatPanelProps {
  session: SessionItem | null;
  messages: SessionMessageItem[];
  activeRun: TaskRunItem | null;
  runDetail?: RunDetailPayload | null;
  recentRunEvents?: EventItem[];
  liveTurn: LiveTurnState | null;
  turnStepsByMsgId: Record<string, ThinkingStepItem[]>;
  isRunning: boolean;
  sessionUsage?: SessionUsageSummary | null;
  memoryStatus?: SessionMemoryStatus | null;
  compacting?: boolean;
  cancellingRun?: boolean;
  onCompactMemory?: () => Promise<void>;
  onSelectAgent?: (agentId: string) => void;
  onCancelRun?: () => Promise<void>;
  onRetryRun?: () => Promise<void>;
  onAbortTurn?: () => void;
  onCollapseChat?: () => void;
  onOpenSidebarFile?: (target: FileLinkTarget) => void;
  onSendMessage: (payload: {
    content: string;
    autonomy: string;
    attachments?: AttachmentUploadInput[];
  }) => Promise<void>;
}

const AUTONOMY_OPTIONS: SelectOption[] = [
  {
    value: "auto",
    label: "Auto apply",
    description: "Verify checks then apply directly",
    dotColor: "var(--status-ok)",
  },
  {
    value: "guarded",
    label: "Review edits",
    description: "Stage diffs for approval before merge",
    dotColor: "var(--accent)",
  },
  {
    value: "copilot",
    label: "Interactive review",
    description: "Pause for step-by-step confirmation",
    dotColor: "var(--signal-teal)",
  },
];

const STARTER_PROMPTS = [
  "Map out how this codebase fits together",
  "Hunt for edge cases and missing tests",
  "Simplify the core workflow",
];

type StepCategory = "Reasoning" | "Inspection" | "Actions" | "Steps";

interface GroupedStepBucket {
  id: string;
  category: StepCategory;
  steps: ThinkingStepItem[];
  hasRunning: boolean;
}

function classifyStepCategory(label: string): StepCategory {
  const lower = label.trim().toLowerCase();
  if (/^(think|reason|plan|analy[sz]|reflect|synthe|evaluat|summar|decid|review)/.test(lower)) {
    return "Reasoning";
  }
  if (/^(read|search|find|list|inspect|look|browse|fetch|check|query|scan|view|open)/.test(lower)) {
    return "Inspection";
  }
  if (/^(writ|edit|creat|updat|run|exec|build|test|spawn|assign|delegat|form|sync|send|compil)/.test(lower)) {
    return "Actions";
  }
  return "Steps";
}

function groupThinkingSteps(steps: ThinkingStepItem[]): GroupedStepBucket[] {
  const buckets: GroupedStepBucket[] = [];
  for (const step of steps) {
    const category = classifyStepCategory(step.label);
    const running = step.status === "running";
    const last = buckets[buckets.length - 1];
    if (last && last.category === category) {
      last.steps.push(step);
      last.hasRunning = last.hasRunning || running;
    } else {
      buckets.push({
        id: `${category}-${step.step_id}`,
        category,
        steps: [step],
        hasRunning: running,
      });
    }
  }
  return buckets;
}

function StepRowItem({ step }: { step: ThinkingStepItem }) {
  const running = step.status === "running";
  const showDetail = step.step_id === "llm_retry" && Boolean(step.detail);
  return (
    <div
      className={`py-0.5 text-[10.5px] leading-snug transition-opacity ${
        running
          ? "text-[var(--text-secondary)]"
          : "text-[var(--text-muted)] opacity-65 hover:opacity-100"
      }`}
    >
      <div className="flex items-center gap-2">
        {running ? (
          <Loader2 className="h-2.5 w-2.5 shrink-0 animate-spin text-[var(--signal-teal)]" />
        ) : (
          <Check className="h-2.5 w-2.5 shrink-0 text-[var(--text-muted)] opacity-70" />
        )}
        <span className="truncate">{step.label}</span>
      </div>
      {showDetail && (
        <div className="mono mt-0.5 truncate pl-4 text-[10px] text-[var(--status-warn)] opacity-90">
          {step.detail}
        </div>
      )}
    </div>
  );
}

function ThinkingStepGroup({
  bucket,
  defaultExpanded,
}: {
  bucket: GroupedStepBucket;
  defaultExpanded: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const latest = bucket.steps[bucket.steps.length - 1];

  if (bucket.steps.length === 1) {
    return <StepRowItem step={bucket.steps[0]} />;
  }

  return (
    <div className="space-y-0.5">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center gap-1.5 py-0.5 text-left text-[10.5px] text-[var(--text-secondary)] opacity-80 transition-opacity hover:opacity-100"
      >
        {expanded ? (
          <ChevronDown className="h-2.5 w-2.5 shrink-0 text-[var(--text-muted)]" />
        ) : (
          <ChevronRight className="h-2.5 w-2.5 shrink-0 text-[var(--text-muted)]" />
        )}
        {bucket.hasRunning && (
          <Loader2 className="h-2.5 w-2.5 shrink-0 animate-spin text-[var(--signal-teal)]" />
        )}
        <span className="font-medium">{bucket.category}</span>
        <span className="mono tabular rounded bg-[var(--bg-hover)]/60 px-1 text-[9.5px] text-[var(--text-muted)] opacity-75">
          {bucket.steps.length}
        </span>
        {!expanded && latest && (
          <span className="min-w-0 truncate text-[10px] text-[var(--text-muted)] opacity-55">
            · {latest.label}
          </span>
        )}
      </button>
      {expanded && (
        <div className="ml-1.5 space-y-0.5 border-l border-[var(--border-hairline)] pl-2.5">
          {bucket.steps.map((step) => (
            <StepRowItem key={step.step_id} step={step} />
          ))}
        </div>
      )}
    </div>
  );
}

function ThinkingStepsList({ steps }: { steps: ThinkingStepItem[] }) {
  const buckets = useMemo(() => groupThinkingSteps(steps), [steps]);

  if (buckets.length <= 1 && steps.length <= 4) {
    return (
      <div className="space-y-0.5 border-l border-[var(--border-hairline)] pl-2.5">
        {steps.map((step) => (
          <StepRowItem key={step.step_id} step={step} />
        ))}
      </div>
    );
  }

  return (
    <div className="space-y-1 border-l border-[var(--border-hairline)] pl-2.5">
      {buckets.map((bucket) => (
        <ThinkingStepGroup
          key={bucket.id}
          bucket={bucket}
          defaultExpanded={bucket.hasRunning || buckets.length === 1}
        />
      ))}
    </div>
  );
}

function SandboxCommandCard({
  cmd,
  compact = false,
}: {
  cmd: SandboxCommandPayload;
  compact?: boolean;
}) {
  const [expanded, setExpanded] = useState(!compact);
  const isRunning = cmd.status === "running";
  const isBlocked = cmd.status === "blocked";
  const ok = !isRunning && !isBlocked && (cmd.exit_code ?? 0) === 0 && !cmd.timed_out;
  const outputText = [cmd.stdout?.trim(), cmd.stderr?.trim()]
    .filter(Boolean)
    .join("\n")
    .trim();

  return (
    <motion.div
      initial={{ opacity: 0, y: 3 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.14 }}
      data-role="sandbox-command-card"
      className="overflow-hidden rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/55 text-[11px]"
    >
      <div className="flex flex-wrap items-center gap-1.5 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]/55 px-2.5 py-1.5">
        <Terminal className="h-3 w-3 shrink-0 text-[var(--signal-teal)] opacity-80" />
        <span className="mono text-[10.5px] font-medium text-[var(--signal-teal)]">
          {cmd.shell || "shell"}
        </span>
        <span className="rounded bg-[var(--bg-hover)]/65 px-1.5 py-0 text-[9.5px] text-[var(--text-muted)] opacity-75">
          sandbox: {cmd.sandbox_mode || "host"}
        </span>
        {cmd.agent_name && (
          <span className="text-[10px] text-[var(--text-muted)] opacity-70">
            · {cmd.agent_name}
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          {cmd.duration_ms !== undefined && !isRunning && (
            <span className="mono tabular text-[9.5px] text-[var(--text-muted)] opacity-55">
              {Math.round(cmd.duration_ms)}ms
            </span>
          )}
          <span
            className={`mono tabular rounded px-1.5 py-0 text-[9.5px] font-medium opacity-85 ${
              isRunning
                ? "bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                : ok
                  ? "bg-emerald-500/15 text-[var(--status-ok)]"
                  : "bg-rose-500/15 text-[var(--status-error)]"
            }`}
          >
            {isRunning
              ? "Running"
              : isBlocked
                ? "Blocked"
                : cmd.timed_out
                  ? "Timed out"
                  : `Exit ${cmd.exit_code ?? 0}`}
          </span>
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="rounded p-0.5 text-[var(--text-muted)] opacity-70 hover:text-[var(--text-primary)] hover:opacity-100"
            aria-label={expanded ? "Collapse terminal output" : "Expand terminal output"}
          >
            {expanded ? (
              <ChevronDown className="h-3 w-3" />
            ) : (
              <ChevronRight className="h-3 w-3" />
            )}
          </button>
        </div>
      </div>

      <div className="px-2.5 py-1.5">
        <div className="mono break-all text-[11px] font-medium text-[var(--text-primary)] opacity-90">
          <span className="mr-1.5 text-[var(--accent)] opacity-80">$</span>
          {cmd.command}
        </div>
        {cmd.cwd && (
          <div className="mono mt-0.5 truncate text-[9.5px] text-[var(--text-muted)] opacity-55">
            cwd: {cmd.cwd}
          </div>
        )}
        {expanded && (
          <pre className="mono mt-1.5 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md border border-[var(--border-hairline)] bg-[var(--bg-panel)]/55 p-2 text-[10.5px] leading-relaxed text-[var(--text-secondary)]">
            {isRunning ? "Executing command inside sandbox..." : outputText || "(no output)"}
          </pre>
        )}
      </div>
    </motion.div>
  );
}

function CompactedMemoryNotice({
  msg,
  onOpenFile,
}: {
  msg: SessionMessageItem;
  onOpenFile?: (target: FileLinkTarget) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const firstBreak = msg.content.indexOf("\n");
  const header =
    firstBreak >= 0 ? msg.content.slice(0, firstBreak) : msg.content;
  const body = firstBreak >= 0 ? msg.content.slice(firstBreak + 1) : "";

  return (
    <div
      data-role="compacted-memory"
      className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/45 px-2.5 py-1.5 text-[10.5px] opacity-75 transition-opacity hover:opacity-100"
    >
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center gap-2 text-left text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
      >
        <Layers className="h-3 w-3 shrink-0 text-[var(--signal-teal)] opacity-75" />
        <span className="truncate font-medium">{header}</span>
        <span className="mono tabular ml-auto shrink-0 text-[9.5px] text-[var(--text-muted)] opacity-55">
          {expanded ? "hide" : "view"}
        </span>
      </button>
      {expanded && body && (
        <div className="mt-2 border-t border-[var(--border-hairline)] pt-2 text-[11.5px] text-[var(--text-secondary)]">
          <RichMarkup content={body} onOpenFile={onOpenFile} />
        </div>
      )}
    </div>
  );
}

const MILESTONE_ACTIVITY_TYPES = new Set([
  "command_executed",
  "llm_retry",
  "node_failed",
  "run_failed",
  "agent_spawned",
  "node_completed",
  "group_updated",
  "group_formed",
  "approval_required",
  "run_completed",
]);

type ActivityFeedEntry =
  | { kind: "single"; id: string; event: EventItem }
  | { kind: "batch"; id: string; events: EventItem[] };

function groupActivityEvents(events: EventItem[]): ActivityFeedEntry[] {
  const result: ActivityFeedEntry[] = [];
  let pendingBatch: EventItem[] = [];

  const flushBatch = () => {
    if (pendingBatch.length === 1) {
      result.push({
        kind: "single",
        id: pendingBatch[0].event_id,
        event: pendingBatch[0],
      });
    } else if (pendingBatch.length > 1) {
      result.push({
        kind: "batch",
        id: `batch-${pendingBatch[0].event_id}`,
        events: pendingBatch,
      });
    }
    pendingBatch = [];
  };

  for (const ev of events) {
    if (MILESTONE_ACTIVITY_TYPES.has(ev.event_type)) {
      flushBatch();
      result.push({ kind: "single", id: ev.event_id, event: ev });
    } else {
      pendingBatch.push(ev);
    }
  }
  flushBatch();
  return result;
}

function RunSectionDrawer({
  testId,
  title,
  badge,
  summaryHint,
  accentBorder = false,
  defaultExpanded = true,
  rightAction,
  children,
}: {
  testId?: string;
  title: string;
  badge?: ReactNode;
  summaryHint?: ReactNode;
  accentBorder?: boolean;
  defaultExpanded?: boolean;
  rightAction?: ReactNode;
  children: ReactNode;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  return (
    <div
      data-testid={testId}
      className={`space-y-1 pl-2.5 ${
        accentBorder
          ? "border-l border-[var(--signal-teal)]/35"
          : "border-l border-[var(--border-hairline)]"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="group/sec flex min-w-0 items-center gap-1.5 py-0.5 text-left"
        >
          {expanded ? (
            <ChevronDown className="h-2.5 w-2.5 shrink-0 text-[var(--text-muted)] opacity-60 group-hover/sec:opacity-100" />
          ) : (
            <ChevronRight className="h-2.5 w-2.5 shrink-0 text-[var(--text-muted)] opacity-60 group-hover/sec:opacity-100" />
          )}
          <span className="mono text-[9.5px] font-medium uppercase tracking-[0.08em] text-[var(--text-muted)] opacity-75 transition-opacity group-hover/sec:opacity-100">
            {title}
          </span>
          {badge !== undefined && (
            <span className="mono tabular rounded bg-[var(--bg-hover)]/55 px-1 text-[9px] text-[var(--text-muted)] opacity-70">
              {badge}
            </span>
          )}
          {!expanded && summaryHint && (
            <span className="min-w-0 truncate text-[10px] text-[var(--text-muted)] opacity-55">
              · {summaryHint}
            </span>
          )}
        </button>
        {rightAction && <div className="shrink-0">{rightAction}</div>}
      </div>
      {expanded && <div className="space-y-1">{children}</div>}
    </div>
  );
}

function ActivitySingleRow({ ev }: { ev: EventItem }) {
  const dotColor = eventSemanticColor(ev.event_type);
  return (
    <div className="group/ev flex items-start gap-2 py-0.5 text-[10.5px] leading-snug">
      <span
        className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full opacity-75"
        style={{ backgroundColor: dotColor }}
      />
      <div className="min-w-0 flex-1 break-words">
        <span
          className={
            ev.event_type === "llm_retry" || ev.event_type === "node_failed"
              ? "text-[var(--status-warn)]"
              : ev.event_type === "agent_spawned" || ev.event_type === "node_completed"
                ? "text-[var(--text-secondary)]"
                : "text-[var(--text-muted)] opacity-80"
          }
        >
          {ev.summary}
        </span>
      </div>
      <span className="mono tabular shrink-0 text-[9px] text-[var(--text-muted)] opacity-40 transition-opacity group-hover/ev:opacity-85">
        {ev.timestamp ? ev.timestamp.slice(11, 19) : ""}
      </span>
    </div>
  );
}

function ActivityBatchRow({ events }: { events: EventItem[] }) {
  const [expanded, setExpanded] = useState(false);
  const latest = events[events.length - 1];

  return (
    <div className="space-y-0.5">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center gap-1.5 py-0.5 text-left text-[10px] text-[var(--text-muted)] opacity-60 transition-opacity hover:opacity-100"
      >
        {expanded ? (
          <ChevronDown className="h-2.5 w-2.5 shrink-0" />
        ) : (
          <ChevronRight className="h-2.5 w-2.5 shrink-0" />
        )}
        <span className="mono tabular rounded bg-[var(--bg-hover)]/50 px-1 text-[9px]">
          +{events.length} updates
        </span>
        {!expanded && latest && (
          <span className="min-w-0 truncate opacity-75">{latest.summary}</span>
        )}
      </button>
      {expanded && (
        <div className="ml-1.5 space-y-0.5 border-l border-[var(--border-hairline)] pl-2">
          {events.map((ev) => (
            <ActivitySingleRow key={ev.event_id} ev={ev} />
          ))}
        </div>
      )}
    </div>
  );
}

function LiveThinkingBar({
  status,
  steps,
}: {
  status: string;
  steps: ThinkingStepItem[];
}) {
  const [expanded, setExpanded] = useState(false);
  const runningStep = [...steps].reverse().find((s) => s.status === "running");
  const latestStep = runningStep ?? steps[steps.length - 1];
  const headline =
    latestStep?.label ??
    (status === "typing"
      ? "Drafting response..."
      : status === "delegating"
        ? "Delegating in background..."
        : "Thinking...");

  return (
    <div className="space-y-1.5">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/45 px-2.5 py-0.5 text-[10.5px] text-[var(--text-muted)] opacity-80 transition-all hover:border-[var(--border-subtle)] hover:text-[var(--text-secondary)] hover:opacity-100"
      >
        {expanded ? (
          <ChevronDown className="h-2.5 w-2.5 shrink-0 opacity-75" />
        ) : (
          <ChevronRight className="h-2.5 w-2.5 shrink-0 opacity-75" />
        )}
        <span className="truncate">{headline}</span>
        <span className="mono tabular shrink-0 text-[9.5px] opacity-60">
          · {steps.length} step{steps.length === 1 ? "" : "s"}
        </span>
      </button>
      {expanded && (
        <div className="ml-1">
          <ThinkingStepsList steps={steps} />
        </div>
      )}
    </div>
  );
}

function OrrivenDirectEntry({
  msg,
  steps,
  onOpenFile,
  onRetryRun,
  canRetryFailed,
}: {
  msg: SessionMessageItem;
  steps?: ThinkingStepItem[];
  onOpenFile?: (target: FileLinkTarget) => void;
  onRetryRun?: () => Promise<void>;
  canRetryFailed?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const pTok = msg.prompt_tokens ?? 0;
  const cTok = msg.completion_tokens ?? 0;
  const totTok = pTok + cTok;
  const cost = msg.cost_usd ?? 0;
  const latMs = msg.latency_ms ?? 0;
  const modelShort = msg.model_used ? msg.model_used.split("/").pop() : "";
  const hasTelemetry = totTok > 0 || cost > 0;
  const stepBuckets = useMemo(
    () => (steps && steps.length > 0 ? groupThinkingSteps(steps) : []),
    [steps],
  );
  const stepsSummary =
    stepBuckets.length === 1 && stepBuckets[0].category !== "Steps"
      ? `${stepBuckets[0].category} · ${steps!.length} step${steps!.length === 1 ? "" : "s"}`
      : `Thought · ${steps?.length ?? 0} step${steps?.length === 1 ? "" : "s"}`;

  return (
    <motion.div
      initial={{ opacity: 0, y: 3 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.14 }}
      data-role="orriven-direct"
      className="group/msg w-full py-1.5 text-[13.5px] leading-[1.6] text-[var(--text-primary)]"
    >
      <div className="mb-1.5 flex items-center justify-between gap-4">
        <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--signal-teal)]">
          <span className="h-1.5 w-1.5 rounded-full bg-[var(--signal-teal)]/85" />
          Orriven
          {modelShort && (
            <span className="mono font-normal text-[9.5px] text-[var(--text-muted)] opacity-55 transition-opacity group-hover/msg:opacity-90">
              · {modelShort}
            </span>
          )}
        </span>
        <span className="mono tabular text-[9.5px] text-[var(--text-muted)] opacity-45 transition-opacity group-hover/msg:opacity-85">
          {msg.created_at.slice(11, 19)}
        </span>
      </div>

      {steps && steps.length > 0 && (
        <div className="mb-2">
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/45 px-2.5 py-0.5 text-[10.5px] text-[var(--text-muted)] opacity-75 transition-all hover:border-[var(--border-subtle)] hover:text-[var(--text-secondary)] hover:opacity-100"
          >
            {expanded ? (
              <ChevronDown className="h-2.5 w-2.5 opacity-75" />
            ) : (
              <ChevronRight className="h-2.5 w-2.5 opacity-75" />
            )}
            <span>{stepsSummary}</span>
          </button>
          {expanded && (
            <div className="mt-2 ml-1">
              <ThinkingStepsList steps={steps} />
            </div>
          )}
        </div>
      )}

      <RichMarkup content={msg.content} onOpenFile={onOpenFile} />

      {canRetryFailed &&
        onRetryRun &&
        msg.content.startsWith("Run failed:") && (
          <div className="mt-2">
            <button
              type="button"
              onClick={() => void onRetryRun()}
              className="orr-btn-secondary h-7 gap-1.5 px-2.5 text-[11px] text-[var(--accent)]"
            >
              <RotateCcw className="h-3 w-3" />
              <span>Retry failed task</span>
            </button>
          </div>
        )}

      {hasTelemetry && (
        <div
          data-testid="message-token-badge"
          className="mono tabular mt-2 flex flex-wrap items-center gap-1.5 text-[9.5px] text-[var(--text-muted)] opacity-45 transition-opacity group-hover/msg:opacity-90"
        >
          {totTok > 0 && (
            <span>
              {totTok.toLocaleString()} tok ({pTok}↑ {cTok}↓)
            </span>
          )}
          {cost > 0 && <span>· ${cost.toFixed(4)}</span>}
          {latMs > 0 && <span>· {Math.round(latMs)}ms</span>}
        </div>
      )}
    </motion.div>
  );
}

function formatCompactTokens(total: number): string {
  if (total < 10_000) return `${total.toLocaleString()} tok`;
  const scaled = total >= 100_000 ? (total / 1000).toFixed(0) : (total / 1000).toFixed(1);
  return `${scaled.replace(/\.0$/, "")}k tok`;
}

export function SessionChatPanel({
  session,
  messages,
  activeRun,
  runDetail,
  recentRunEvents = [],
  liveTurn,
  turnStepsByMsgId,
  isRunning,
  sessionUsage,
  memoryStatus,
  compacting = false,
  cancellingRun = false,
  onCompactMemory,
  onSelectAgent,
  onCancelRun,
  onRetryRun,
  onAbortTurn,
  onCollapseChat,
  onOpenSidebarFile,
  onSendMessage,
}: SessionChatPanelProps) {
  const [draft, setDraft] = useState("");
  const [autonomy, setAutonomy] = useState(session?.autonomy ?? "auto");
  const [previewFile, setPreviewFile] = useState<FileLinkTarget | null>(null);
  const [stagedAttachments, setStagedAttachments] = useState<StagedAttachment[]>([]);
  const [attachError, setAttachError] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [showAllRunEvents, setShowAllRunEvents] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const listEndRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!isRunning) return;
    setNowMs(Date.now());
    const tick = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(tick);
  }, [isRunning, activeRun?.task_run_id]);

  useEffect(() => {
    if (session?.autonomy) {
      setAutonomy(session.autonomy);
    }
  }, [session?.session_id, session?.autonomy]);

  useEffect(() => {
    setStagedAttachments([]);
    setAttachError(null);
  }, [session?.session_id]);

  useEffect(() => {
    listEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [
    messages.length,
    liveTurn?.steps.length,
    liveTurn?.draftReply,
    recentRunEvents.length,
    runDetail?.events?.length,
  ]);

  const stageFiles = async (files: FileList | File[]) => {
    const incoming = Array.from(files);
    if (incoming.length === 0) return;
    setAttachError(null);

    const remainingSlots = MAX_ATTACHMENTS - stagedAttachments.length;
    if (remainingSlots <= 0) {
      setAttachError(`Max ${MAX_ATTACHMENTS} attachments per message.`);
      return;
    }

    const accepted = incoming.slice(0, remainingSlots);
    if (incoming.length > remainingSlots) {
      setAttachError(`Only first ${remainingSlots} file(s) staged (max ${MAX_ATTACHMENTS}).`);
    }

    const added: StagedAttachment[] = [];
    for (const file of accepted) {
      if (file.size > MAX_ATTACHMENT_BYTES) {
        setAttachError(`"${file.name}" exceeds the 15 MB attachment limit.`);
        continue;
      }
      try {
        const dataUrl = await readFileAsDataUrl(file);
        const mime = file.type || "application/octet-stream";
        const isImg =
          mime.startsWith("image/") && mime !== "image/svg+xml";
        added.push({
          id: `${file.name}_${file.size}_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          name: file.name || "pasted-file",
          mime_type: mime,
          data_url: dataUrl,
          size_bytes: file.size,
          isImage: isImg,
        });
      } catch {
        setAttachError(`Could not read "${file.name}".`);
      }
    }

    if (added.length > 0) {
      setStagedAttachments((prev) => [...prev, ...added]);
    }
  };

  const handleSubmit = (e?: React.FormEvent) => {
    e?.preventDefault();
    const cleaned = draft.trim();
    if (!session || (!cleaned && stagedAttachments.length === 0)) return;
    const uploads: AttachmentUploadInput[] | undefined =
      stagedAttachments.length > 0
        ? stagedAttachments.map(({ name, mime_type, data_url, size_bytes }) => ({
            name,
            mime_type,
            data_url,
            size_bytes,
          }))
        : undefined;
    setDraft("");
    setStagedAttachments([]);
    setAttachError(null);
    textareaRef.current?.focus();
    void onSendMessage({ content: cleaned, autonomy, attachments: uploads });
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const pastedFiles = e.clipboardData?.files;
    if (pastedFiles && pastedFiles.length > 0) {
      const plainText = e.clipboardData.getData("text/plain");
      if (!plainText) {
        e.preventDefault();
      }
      void stageFiles(pastedFiles);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const targetSummary = session
    ? session.focus_file
      ? `${session.focus_file} · ${session.project_root}`
      : session.github_url
        ? `${session.github_url.replace("https://github.com/", "").replace(/\.git$/, "")}${
            session.github_branch ? ` (${session.github_branch})` : ""
          }`
        : session.project_root
    : "No session selected";

  const showEmpty = messages.length === 0 && !liveTurn && !isRunning;
  const effectiveEvents = runDetail?.events?.length ? runDetail.events : recentRunEvents;
  const timelineEvents = effectiveEvents.filter(
    (ev) => ev.event_type !== "cognitive_state_updated"
  );
  const visibleBackgroundEvents = showAllRunEvents
    ? timelineEvents
    : timelineEvents.slice(-8);
  const liveNodes = (runDetail?.nodes ?? []).filter((n) => n.status !== "reassigned");
  const completedNodesCount = liveNodes.filter((n) => n.status === "completed").length;
  const failedNodesCount = liveNodes.filter((n) => n.status === "failed").length;
  const progressPct =
    liveNodes.length > 0
      ? Math.round(((completedNodesCount + failedNodesCount) / liveNodes.length) * 100)
      : 0;
  const cognitionByAgent = new Map(
    (runDetail?.cognitive_states ?? []).map((c) => [c.instance_id, c])
  );
  const liveInstances = runDetail?.instances ?? [];
  const headlinePhase = deriveOrchestratorHeadline(activeRun, runDetail, effectiveEvents);

  return (
    <section className="flex h-full min-h-0 flex-col border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] md:border-b-0 md:border-r">
      <div className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-4">
        <span
          className="mono truncate text-[11px] text-[var(--text-secondary)]"
          title={targetSummary}
        >
          {targetSummary}
        </span>
        <div className="flex shrink-0 items-center gap-1.5">
          {liveTurn ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--signal-teal)]/30 bg-[var(--signal-teal-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--signal-teal)]">
              <Loader2 className="h-3 w-3 animate-spin" />
              {liveTurn.status === "typing"
                ? "Typing"
                : liveTurn.status === "delegating"
                  ? "Delegating"
                  : "Thinking"}
            </span>
          ) : isRunning ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--signal-teal)]/30 bg-[var(--signal-teal-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--signal-teal)]">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--signal-teal)]" />
              Operating in background
            </span>
          ) : (
            <StatusIndicator status={activeRun?.status ?? "ready"} />
          )}

          {messages.length > 0 && (
            <button
              type="button"
              aria-label="Export transcript"
              title="Export chat transcript (.md)"
              onClick={() => exportSessionMarkdown(session?.title ?? "orriven", messages)}
              className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <Download className="h-3.5 w-3.5" />
            </button>
          )}
          {onCollapseChat && (
            <button
              type="button"
              aria-label="Collapse chat panel"
              title="Collapse chat panel"
              onClick={onCollapseChat}
              className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <PanelLeftClose className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5">
        {showEmpty ? (
          <div className="flex h-full flex-col items-center justify-center px-4 text-center">
            <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]">
              <Sparkles className="h-5 w-5" />
            </div>
            <h2 className="text-[14px] font-semibold tracking-tight text-[var(--text-primary)]">
              Ready when you are
            </h2>
            <p className="mt-1 max-w-[320px] text-[12px] leading-relaxed text-[var(--text-secondary)] opacity-85">
              Ask a question, drop files, or hand off a task.
            </p>
            <div className="mt-4 flex w-full max-w-[340px] flex-col gap-1.5">
              {STARTER_PROMPTS.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  disabled={!session}
                  onClick={() => setDraft(suggestion)}
                  className="orr-btn-secondary justify-start px-3 py-2 text-left text-[12px] text-[var(--text-secondary)] opacity-85 hover:opacity-100"
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-5">
            {messages.map((msg) => {
              if (msg.role === "system") {
                const meta = msg.metadata as Record<string, unknown> | undefined;
                if (meta && meta.kind === "sandbox_command") {
                  return (
                    <SandboxCommandCard
                      key={msg.message_id}
                      cmd={meta as unknown as SandboxCommandPayload}
                    />
                  );
                }
                if (msg.content.startsWith("[Compacted summary")) {
                  return (
                    <CompactedMemoryNotice
                      key={msg.message_id}
                      msg={msg}
                      onOpenFile={setPreviewFile}
                    />
                  );
                }
                return (
                  <div
                    key={msg.message_id}
                    className="group/sys flex items-center gap-2 px-1 py-0.5 text-[10px] text-[var(--text-muted)] opacity-55 transition-opacity hover:opacity-95"
                  >
                    <GitBranch className="h-2.5 w-2.5 shrink-0 text-[var(--accent)] opacity-80" />
                    <span className="truncate">{msg.content}</span>
                    <span className="mono tabular ml-auto shrink-0 text-[9px] opacity-65 group-hover/sys:opacity-100">
                      {msg.created_at.slice(11, 19)}
                    </span>
                  </div>
                );
              }

              if (msg.role === "user") {
                return (
                  <motion.div
                    key={msg.message_id}
                    initial={{ opacity: 0, y: 3 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.12 }}
                    data-role="user-bubble"
                    className="group/user flex flex-col items-end"
                  >
                    <div className="max-w-[86%] rounded-2xl rounded-br-md border border-[var(--accent-border)]/70 bg-[var(--accent-soft)]/80 px-3.5 py-2 text-[13px] text-[var(--text-primary)]">
                      {msg.attachments && msg.attachments.length > 0 && (
                        <div
                          data-testid="user-message-attachments"
                          className={`flex flex-wrap gap-2 ${msg.content ? "mb-2" : ""}`}
                        >
                          {msg.attachments.map((att) => {
                            const imgSrc = att.preview_data_url || att.url;
                            if (att.kind === "image" && imgSrc) {
                              return (
                                <a
                                  key={att.attachment_id}
                                  href={att.url || imgSrc}
                                  target="_blank"
                                  rel="noreferrer"
                                  title={`${att.name} (${formatBytes(att.size_bytes)})`}
                                  className="group relative overflow-hidden rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)]"
                                >
                                  <img
                                    src={imgSrc}
                                    alt={att.name}
                                    className="max-h-36 max-w-[200px] object-cover transition-transform group-hover:scale-[1.02]"
                                  />
                                  <span className="block max-w-[200px] truncate border-t border-[var(--border-hairline)] bg-[var(--bg-panel)]/85 px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                                    {att.name}
                                  </span>
                                </a>
                              );
                            }
                            return (
                              <span
                                key={att.attachment_id}
                                className="inline-flex max-w-[220px] items-center gap-1.5 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-canvas)]/75 px-2 py-1 text-[10.5px] text-[var(--text-primary)]"
                              >
                                <FileText className="h-3 w-3 shrink-0 text-[var(--accent)]" />
                                <span className="truncate font-medium">{att.name}</span>
                                <span className="mono shrink-0 text-[9.5px] text-[var(--text-muted)] opacity-75">
                                  {formatBytes(att.size_bytes)}
                                </span>
                              </span>
                            );
                          })}
                        </div>
                      )}
                      {msg.content && (
                        <div className="whitespace-pre-wrap leading-relaxed">
                          {msg.content}
                        </div>
                      )}
                      <div className="mt-1 flex items-center justify-end gap-1.5 text-[9.5px] text-[var(--text-muted)] opacity-45 transition-opacity group-hover/user:opacity-90">
                        {msg.pending ? (
                          <span className="mono">Sending...</span>
                        ) : (
                          <span className="mono tabular">
                            {msg.created_at.slice(11, 19)}
                          </span>
                        )}
                      </div>
                    </div>
                  </motion.div>
                );
              }

              return (
                <OrrivenDirectEntry
                  key={msg.message_id}
                  msg={msg}
                  steps={turnStepsByMsgId[msg.message_id]}
                  onOpenFile={setPreviewFile}
                  onRetryRun={onRetryRun}
                  canRetryFailed={
                    !isRunning &&
                    !liveTurn &&
                    (activeRun?.status === "failed" || activeRun?.status === "cancelled")
                  }
                />
              );
            })}

            {/* Live Orriven Thinking / Inspection / Typing Stream — Direct on Background */}
            {liveTurn && (
              <div
                data-role="orriven-live"
                className="w-full space-y-2 py-1 text-[13.5px] leading-[1.6]"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-[11.5px]">
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--signal-teal)]" />
                    <span className="font-medium text-[var(--signal-teal)]">
                      Orriven
                    </span>
                    <span className="mono text-[10px] text-[var(--text-muted)] opacity-65">
                      {liveTurn.status === "typing"
                        ? "typing..."
                        : liveTurn.status === "delegating"
                          ? "delegating in background..."
                          : "thinking..."}
                    </span>
                  </div>
                  {onAbortTurn && (
                    <button
                      type="button"
                      onClick={onAbortTurn}
                      aria-label="Stop response generation"
                      className="orr-btn-secondary h-[22px] gap-1 px-2 text-[10px] text-[var(--status-error)] opacity-80 hover:opacity-100"
                    >
                      <Square className="h-2.5 w-2.5 fill-current" />
                      <span>Stop</span>
                    </button>
                  )}
                </div>

                {liveTurn.steps.length > 0 && (
                  <LiveThinkingBar
                    status={liveTurn.status}
                    steps={liveTurn.steps}
                  />
                )}

                {liveTurn.liveCommand && (
                  <SandboxCommandCard cmd={liveTurn.liveCommand} />
                )}

                {liveTurn.draftReply ? (
                  <div className="space-y-1">
                    <RichMarkup
                      content={liveTurn.draftReply}
                      onOpenFile={setPreviewFile}
                    />
                    <span className="inline-block h-3.5 w-[2px] animate-pulse bg-[var(--signal-teal)]" />
                  </div>
                ) : (
                  <div className="flex items-center gap-1 pt-0.5 opacity-75">
                    <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-[var(--signal-teal)] [animation-delay:-0.3s]" />
                    <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-[var(--signal-teal)] [animation-delay:-0.15s]" />
                    <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-[var(--signal-teal)]" />
                  </div>
                )}
              </div>
            )}

            {/* Active Background TaskRun Operations — Calm Collapsible Grouped Drawer */}
            {isRunning && (
              <div
                data-role="orriven-background-run"
                className="w-full space-y-2.5 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/40 px-3 py-2.5 text-[11px]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <Loader2 className="h-3 w-3 shrink-0 animate-spin text-[var(--signal-teal)]" />
                    <span className="text-[11px] font-medium text-[var(--signal-teal)]">
                      {headlinePhase}
                    </span>
                    {activeRun && (
                      <span className="mono text-[9.5px] text-[var(--accent)] opacity-70">
                        · {activeRun.domain}
                      </span>
                    )}
                  </div>
                  <div className="mono flex shrink-0 items-center gap-2 text-[9.5px] text-[var(--text-muted)] opacity-75">
                    {liveNodes.length > 0 && (
                      <span className="text-[var(--text-secondary)]">
                        {completedNodesCount}/{liveNodes.length} tasks
                      </span>
                    )}
                    {activeRun && activeRun.total_tokens > 0 && (
                      <span>{activeRun.total_tokens.toLocaleString()} tok</span>
                    )}
                    <span>{formatElapsed(activeRun?.created_at, nowMs)}</span>
                    {onCancelRun && (
                      <button
                        type="button"
                        disabled={cancellingRun}
                        onClick={() => void onCancelRun()}
                        aria-label="Stop active run"
                        className="orr-btn-secondary h-5 gap-1 px-2 font-sans text-[10px] text-[var(--status-error)] opacity-85 hover:opacity-100"
                      >
                        <Square className="h-2 w-2 fill-current" />
                        <span>{cancellingRun ? "Stopping..." : "Stop run"}</span>
                      </button>
                    )}
                  </div>
                </div>

                {/* Ultra-thin progress rule */}
                <div className="h-[1.5px] w-full overflow-hidden rounded-full bg-[var(--border-hairline)]">
                  {liveNodes.length > 0 ? (
                    <div
                      className="h-full bg-[var(--signal-teal)]/85 transition-all duration-300"
                      style={{ width: `${Math.max(8, progressPct)}%` }}
                    />
                  ) : (
                    <div className="h-full w-1/3 animate-pulse rounded-full bg-[var(--signal-teal)]/80" />
                  )}
                </div>

                {/* Collapsible Specialists Group */}
                {liveInstances.length > 0 && (
                  <RunSectionDrawer
                    testId="background-live-agents"
                    title="Agents"
                    badge={liveInstances.length}
                    accentBorder
                    defaultExpanded
                    summaryHint={liveInstances
                      .slice(-2)
                      .map((inst) => inst.display_name)
                      .join(", ")}
                  >
                    <div className="space-y-0.5">
                      {liveInstances.slice(-6).map((inst) => {
                        const cog = cognitionByAgent.get(inst.instance_id);
                        const latestBelief = cog?.working_beliefs?.at(-1);
                        const phase = cog?.current_phase ?? inst.status;
                        return (
                          <button
                            key={inst.instance_id}
                            type="button"
                            onClick={() => onSelectAgent?.(inst.instance_id)}
                            className="group flex w-full flex-col gap-0.5 rounded-md px-1.5 py-1 text-left transition-colors hover:bg-[var(--bg-hover)]/65"
                          >
                            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                              <span
                                className="h-1.5 w-1.5 shrink-0 rounded-full"
                                style={{
                                  backgroundColor:
                                    inst.status === "completed"
                                      ? "var(--status-ok)"
                                      : inst.status === "terminated"
                                        ? "var(--text-muted)"
                                        : "var(--signal-teal)",
                                }}
                              />
                              <span className="font-medium text-[var(--text-primary)] group-hover:text-[var(--accent)]">
                                {inst.display_name}
                              </span>
                              <span className="mono text-[9.5px] text-[var(--text-muted)] opacity-55">
                                {inst.category.replaceAll("_", " ")}
                              </span>
                              <span
                                className={`mono rounded border px-1 py-0 text-[9px] uppercase opacity-80 ${phaseBadgeTone(phase)}`}
                              >
                                {phase}
                              </span>
                              {cog && (
                                <span className="mono ml-auto text-[9.5px] text-[var(--text-muted)] opacity-65">
                                  {Math.round(cog.epistemic_confidence * 100)}% conf
                                </span>
                              )}
                            </div>
                            {latestBelief && (
                              <div className="line-clamp-2 pl-3 text-[10px] leading-snug text-[var(--text-muted)] opacity-75">
                                {latestBelief}
                              </div>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  </RunSectionDrawer>
                )}

                {/* Collapsible Planned Task Queue */}
                {liveNodes.length > 0 && (
                  <RunSectionDrawer
                    testId="background-task-queue"
                    title="Task pipeline"
                    badge={`${completedNodesCount}/${liveNodes.length}`}
                    defaultExpanded
                    summaryHint={
                      liveNodes.find((n) => n.status === "running")?.title ??
                      `${liveNodes.length} tasks`
                    }
                  >
                    <div className="space-y-0.5 text-[10.5px]">
                      {liveNodes.map((node) => {
                        const isDone = node.status === "completed";
                        const isErr = node.status === "failed";
                        const isActive = node.status === "running";
                        return (
                          <div
                            key={node.node_id}
                            className={`flex items-start gap-1.5 py-0.5 leading-snug transition-opacity ${
                              isDone ? "opacity-45 hover:opacity-85" : ""
                            }`}
                          >
                            {isActive ? (
                              <Loader2 className="mt-0.5 h-2.5 w-2.5 shrink-0 animate-spin text-[var(--signal-teal)]" />
                            ) : (
                              <span
                                className="mt-1.5 h-1 w-1 shrink-0 rounded-full"
                                style={{
                                  backgroundColor: isDone
                                    ? "var(--status-ok)"
                                    : isErr
                                      ? "var(--status-error)"
                                      : "var(--text-muted)",
                                }}
                              />
                            )}
                            <span
                              className={
                                isDone
                                  ? "text-[var(--text-muted)] line-through"
                                  : isErr
                                    ? "text-[var(--status-error)]"
                                    : isActive
                                      ? "font-medium text-[var(--text-primary)]"
                                      : "text-[var(--text-secondary)] opacity-80"
                              }
                            >
                              {node.title}
                            </span>
                            <span className="mono ml-auto shrink-0 text-[9px] text-[var(--text-muted)] opacity-45">
                              {node.status}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </RunSectionDrawer>
                )}

                {/* Collapsible Grouped Operations Feed */}
                {visibleBackgroundEvents.length > 0 && (
                  <RunSectionDrawer
                    testId="background-activity-feed"
                    title="Activity"
                    badge={timelineEvents.length}
                    defaultExpanded
                    summaryHint={visibleBackgroundEvents[visibleBackgroundEvents.length - 1]?.summary}
                    rightAction={
                      timelineEvents.length > 8 ? (
                        <button
                          type="button"
                          onClick={() => setShowAllRunEvents((v) => !v)}
                          className="mono text-[9.5px] text-[var(--accent)] opacity-75 hover:underline hover:opacity-100"
                        >
                          {showAllRunEvents ? "Latest 8" : `Show all ${timelineEvents.length}`}
                        </button>
                      ) : undefined
                    }
                  >
                    {groupActivityEvents(visibleBackgroundEvents).map((entry) => {
                      if (entry.kind === "batch") {
                        return (
                          <ActivityBatchRow key={entry.id} events={entry.events} />
                        );
                      }
                      const ev = entry.event;
                      if (ev.event_type === "command_executed" && ev.payload) {
                        const cmdMeta = ev.payload as unknown as SandboxCommandPayload;
                        return (
                          <SandboxCommandCard
                            key={ev.event_id}
                            cmd={{ ...cmdMeta, status: "done" }}
                            compact
                          />
                        );
                      }
                      return <ActivitySingleRow key={ev.event_id} ev={ev} />;
                    })}
                  </RunSectionDrawer>
                )}
              </div>
            )}
          </div>
        )}
        <div ref={listEndRef} />
      </div>

      <form onSubmit={handleSubmit} className="shrink-0 p-3 pt-0">
        <div
          onDragOver={(e) => {
            if (!session) return;
            if (e.dataTransfer?.types?.includes("Files")) {
              e.preventDefault();
              setDragActive(true);
            }
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            if (session && e.dataTransfer?.files?.length) {
              void stageFiles(e.dataTransfer.files);
            }
          }}
          className={`rounded-xl border bg-[var(--bg-elevated)] p-2.5 transition-colors focus-within:border-[var(--accent)] focus-within:ring-2 focus-within:ring-[var(--accent-soft)] ${
            dragActive
              ? "border-[var(--accent)] ring-2 ring-[var(--accent-soft)]"
              : "border-[var(--border-strong)]"
          }`}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept="image/*,.txt,.md,.markdown,.py,.ts,.tsx,.js,.jsx,.json,.yaml,.yml,.toml,.csv,.tsv,.html,.css,.sql,.xml,.svg,.log,.pdf"
            aria-label="Attach files input"
            className="hidden"
            onChange={(e) => {
              if (e.target.files?.length) {
                void stageFiles(e.target.files);
              }
              e.target.value = "";
            }}
          />

          {stagedAttachments.length > 0 && (
            <div
              data-testid="staged-attachments"
              className="mb-2 flex flex-wrap gap-1.5 border-b border-[var(--border-hairline)] pb-2"
            >
              {stagedAttachments.map((att) => (
                <div
                  key={att.id}
                  className="flex max-w-[200px] items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-1 pr-1.5 text-[11px]"
                >
                  {att.isImage ? (
                    <img
                      src={att.data_url}
                      alt={att.name}
                      className="h-8 w-8 shrink-0 rounded object-cover"
                    />
                  ) : (
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded bg-[var(--accent-soft)] text-[var(--accent)]">
                      <FileText className="h-3.5 w-3.5" />
                    </span>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium text-[var(--text-primary)]">
                      {att.name}
                    </div>
                    <div className="mono text-[10px] text-[var(--text-muted)]">
                      {formatBytes(att.size_bytes)}
                    </div>
                  </div>
                  <button
                    type="button"
                    aria-label={`Remove ${att.name}`}
                    onClick={() =>
                      setStagedAttachments((prev) =>
                        prev.filter((item) => item.id !== att.id)
                      )
                    }
                    className="rounded p-0.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              ))}
            </div>
          )}

          {attachError && (
            <div className="mb-1.5 flex items-center justify-between rounded-md bg-[var(--status-error)]/10 px-2 py-1 text-[11px] text-[var(--status-error)]">
              <span>{attachError}</span>
              <button
                type="button"
                aria-label="Dismiss attachment warning"
                onClick={() => setAttachError(null)}
                className="rounded p-0.5 hover:bg-[var(--bg-hover)]"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          )}

          <textarea
            ref={textareaRef}
            rows={3}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            disabled={!session}
            placeholder={
              !session
                ? "Create or select a session to begin..."
                : dragActive
                  ? "Drop images, code, or docs to attach..."
                  : isRunning
                    ? "Ask a question, steer agents, or say 'also ...' to run in parallel..."
                    : "Ask Orriven anything, paste screenshots, or drop files..."
            }
            className="w-full resize-none border-0 bg-transparent px-1 py-1 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none disabled:opacity-50"
          />

          <div className="mt-2 flex flex-nowrap items-center justify-between gap-1.5 border-t border-[var(--border-hairline)] pt-2">
            <div className="flex min-w-0 flex-1 flex-nowrap items-center gap-1">
              <button
                type="button"
                aria-label="Attach files or images"
                title="Attach images, code, or documents (or paste / drop)"
                disabled={!session}
                onClick={() => fileInputRef.current?.click()}
                className="orr-btn-secondary h-7 w-7 shrink-0 p-0 text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <Paperclip className="h-3.5 w-3.5" />
              </button>

              <SelectMenu
                ariaLabel="Merge autonomy"
                value={autonomy}
                options={AUTONOMY_OPTIONS}
                disabled={isRunning}
                placement="top"
                prefixIcon={<ShieldCheck className="h-3 w-3" />}
                onChange={setAutonomy}
                triggerClassName="h-7 shrink-0 gap-1 px-2 text-[11px]"
                menuWidthClass="min-w-[240px]"
              />

              {sessionUsage && sessionUsage.total_tokens > 0 && (
                <span
                  data-testid="session-token-counter"
                  title={`${sessionUsage.total_tokens.toLocaleString()} total (${sessionUsage.prompt_tokens.toLocaleString()} prompt + ${sessionUsage.completion_tokens.toLocaleString()} completion across ${sessionUsage.requests} call(s))${sessionUsage.cost_usd > 0 ? ` · $${sessionUsage.cost_usd.toFixed(4)}` : ""}`}
                  className="mono tabular inline-flex h-7 shrink-0 items-center whitespace-nowrap rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-1.5 text-[10px] text-[var(--text-secondary)]"
                >
                  {formatCompactTokens(sessionUsage.total_tokens)}
                </span>
              )}

              {memoryStatus && memoryStatus.message_count >= 3 && onCompactMemory && (
                <button
                  type="button"
                  disabled={compacting || isRunning}
                  onClick={() => void onCompactMemory()}
                  title={`Chat memory ${memoryStatus.estimated_tokens.toLocaleString()} / ${memoryStatus.compaction_threshold_tokens.toLocaleString()} est tok (${memoryStatus.budget_utilization_pct}%). Click to compact older messages.`}
                  className="orr-btn-secondary mono tabular h-7 shrink-0 gap-1 whitespace-nowrap px-1.5 text-[10px] text-[var(--text-secondary)]"
                >
                  <Layers className="h-3 w-3 text-[var(--signal-teal)]" />
                  <span>
                    {compacting
                      ? "Compacting"
                      : `ctx ${Math.round(memoryStatus.budget_utilization_pct)}%`}
                  </span>
                </button>
              )}
            </div>

            <div className="flex shrink-0 flex-nowrap items-center gap-1">
              {liveTurn && onAbortTurn && (
                <button
                  type="button"
                  onClick={onAbortTurn}
                  aria-label="Stop generating"
                  title="Stop current response"
                  className="orr-btn-secondary h-7 shrink-0 gap-1 whitespace-nowrap px-2 text-[11px] text-[var(--status-error)]"
                >
                  <Square className="h-2.5 w-2.5 fill-current" />
                  <span>Stop</span>
                </button>
              )}
              {isRunning && onCancelRun && (
                <button
                  type="button"
                  disabled={cancellingRun}
                  onClick={() => void onCancelRun()}
                  aria-label="Cancel background run"
                  title="Cancel active swarm run"
                  className="orr-btn-secondary h-7 shrink-0 gap-1 whitespace-nowrap px-2 text-[11px] text-[var(--status-error)]"
                >
                  <Square className="h-2.5 w-2.5 fill-current" />
                  <span>{cancellingRun ? "Stopping" : "Cancel"}</span>
                </button>
              )}
              {!isRunning &&
                !liveTurn &&
                (activeRun?.status === "failed" || activeRun?.status === "cancelled") &&
                onRetryRun && (
                  <button
                    type="button"
                    onClick={() => void onRetryRun()}
                    aria-label="Retry last run"
                    title="Retry failed or cancelled run"
                    className="orr-btn-secondary h-7 shrink-0 gap-1 whitespace-nowrap px-2 text-[11px] text-[var(--accent)]"
                  >
                    <RotateCcw className="h-3 w-3" />
                    <span>Retry</span>
                  </button>
                )}
              <button
                type="submit"
                disabled={!session || (!draft.trim() && stagedAttachments.length === 0)}
                title={isRunning ? "Send steering guidance to running swarm" : "Send message"}
                className="orr-btn-primary h-7 shrink-0 gap-1 whitespace-nowrap px-2.5 text-[11.5px]"
              >
                <Send className="h-3 w-3" />
                <span>{isRunning ? "Steer" : "Send"}</span>
              </button>
            </div>
          </div>
        </div>
      </form>

      <WorkspaceFileModal
        sessionId={session?.session_id ?? null}
        target={previewFile}
        onOpenInSidebar={onOpenSidebarFile}
        onClose={() => setPreviewFile(null)}
      />
    </section>
  );
}
