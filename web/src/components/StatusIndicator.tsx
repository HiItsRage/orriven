const DOT_COLORS: Record<string, string> = {
  running: "var(--status-ok)",
  completed: "var(--status-ok)",
  approved: "var(--status-ok)",
  merged: "var(--status-ok)",
  proven: "var(--status-ok)",
  elite: "var(--accent)",
  idle: "var(--accent)",
  planning: "var(--accent)",
  candidate: "var(--accent)",
  waiting: "var(--status-warn)",
  awaiting_review: "var(--status-warn)",
  pending_checks: "var(--status-warn)",
  changes_requested: "var(--status-warn)",
  probation: "var(--status-warn)",
  pending: "var(--text-muted)",
  ready: "var(--accent)",
  terminated: "var(--text-muted)",
  destructed: "var(--text-muted)",
  cancelled: "var(--text-muted)",
  failed: "var(--status-error)",
  rejected: "var(--status-error)",
  reverted: "var(--status-warn)",
  conflicted: "var(--status-error)",
};

const LABELS: Record<string, string> = {
  running: "Running",
  planning: "Planning",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  approved: "Approved",
  merged: "Merged",
  idle: "Idle",
  waiting: "Waiting",
  awaiting_review: "Waiting review",
  pending_checks: "Running checks",
  changes_requested: "Needs changes",
  conflicted: "Conflicted",
  pending: "Pending",
  ready: "Ready",
  terminated: "Stopped",
  rejected: "Rejected",
  reverted: "Reverted",
  candidate: "New",
  proven: "Verified",
  elite: "Top performer",
  probation: "Under review",
  destructed: "Retired",
};

export function StatusIndicator({ status }: { status: string }) {
  const color = DOT_COLORS[status] ?? "var(--text-muted)";
  const label = LABELS[status] ?? status;

  return (
    <span className="inline-flex items-center gap-2 text-[13px] text-[var(--text-primary)]">
      <span
        className="h-1.5 w-1.5 shrink-0 rounded-full"
        style={{ backgroundColor: color }}
      />
      <span>{label}</span>
    </span>
  );
}
