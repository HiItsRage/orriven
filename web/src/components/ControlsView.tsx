import * as Slider from "@radix-ui/react-slider";
import { SlidersHorizontal } from "lucide-react";
import { useState } from "react";
import type {
  AgentGroupItem,
  AgentInstanceItem,
  EvaluationItem,
  NeuroSignalItem,
  ReassignmentItem,
} from "../types/orriven";
import { StatusIndicator } from "./StatusIndicator";
import { TelemetryCharts } from "./TelemetryCharts";
import { SelectMenu } from "./ui/SelectMenu";

interface ControlsViewProps {
  signal: NeuroSignalItem;
  groupSignals?: Record<string, NeuroSignalItem>;
  instanceSignals?: Record<string, NeuroSignalItem>;
  groups: AgentGroupItem[];
  instances: AgentInstanceItem[];
  evaluations: EvaluationItem[];
  reassignments: ReassignmentItem[];
  hasActiveRun: boolean;
  onUpdate: (next: NeuroSignalItem) => void;
  onFeedback?: (evalId: string, score: number) => void;
  onDecideReassignment?: (requestId: string, approved: boolean) => void;
}

const CONTROL_ITEMS: {
  key: keyof Pick<
    NeuroSignalItem,
    "exploration_gain" | "precision_rigor" | "attention_priority" | "inhibitory_damping"
  >;
  label: string;
  description: string;
}[] = [
  {
    key: "exploration_gain",
    label: "Creativity",
    description: "Controls exploration vs. conservative execution across agents.",
  },
  {
    key: "precision_rigor",
    label: "Verification strictness",
    description: "Controls check strictness before accepting change requests.",
  },
  {
    key: "attention_priority",
    label: "Priority focus",
    description: "Allocates higher reasoning tiers and token budgets to bottlenecks.",
  },
  {
    key: "inhibitory_damping",
    label: "Rate limit",
    description: "Slows down parallel chatter and speculative edits when raised.",
  },
];

export function ControlsView({
  signal,
  groupSignals,
  instanceSignals,
  groups,
  instances,
  evaluations,
  reassignments,
  hasActiveRun,
  onUpdate,
  onFeedback,
  onDecideReassignment,
}: ControlsViewProps) {
  const [targetValue, setTargetValue] = useState("global");

  const resolvedSignal: NeuroSignalItem = (() => {
    if (targetValue.startsWith("group:")) {
      const gid = targetValue.slice(6);
      return (
        groupSignals?.[gid] ?? { ...signal, target_scope: "group", target_id: gid }
      );
    }
    if (targetValue.startsWith("instance:")) {
      const iid = targetValue.slice(9);
      return (
        instanceSignals?.[iid] ?? {
          ...signal,
          target_scope: "instance",
          target_id: iid,
        }
      );
    }
    return { ...signal, target_scope: "global", target_id: null };
  })();

  return (
    <div className="grid h-full grid-cols-1 divide-y divide-[var(--border-hairline)] lg:grid-cols-2 lg:divide-x lg:divide-y-0">
      <div className="overflow-y-auto">
        <div className="flex items-center justify-between gap-4 border-b border-[var(--border-hairline)] px-4 py-3">
          <div>
            <div className="text-[15px] font-medium text-[var(--text-primary)]">
              Coordinator Controls
            </div>
            <div className="text-[12px] text-[var(--text-secondary)]">
              {hasActiveRun
                ? "Adjust speed, checks, and focus globally or per group."
                : "Select or start a run to apply live coordinator settings."}
            </div>
          </div>

          <SelectMenu
            ariaLabel="Coordinator control target"
            value={targetValue}
            align="right"
            prefixIcon={<SlidersHorizontal className="h-3.5 w-3.5" />}
            onChange={setTargetValue}
            options={[
              { value: "global", label: "All agents" },
              ...groups.map((g) => ({
                value: `group:${g.group_id}`,
                label: `Group: ${g.name}`,
              })),
              ...instances.map((i) => ({
                value: `instance:${i.instance_id}`,
                label: `Agent: ${i.display_name}`,
              })),
            ]}
          />
        </div>

        <div className="divide-y divide-[var(--border-hairline)]">
          {CONTROL_ITEMS.map((item) => {
            const pct = Math.round(resolvedSignal[item.key] * 100);
            return (
              <div key={item.key} className="px-4 py-4">
                <div className="flex items-center justify-between">
                  <span className="text-[13px] font-medium text-[var(--text-primary)]">
                    {item.label}
                  </span>
                  <span className="mono tabular text-[12px] text-[var(--text-secondary)]">
                    {pct}%
                  </span>
                </div>
                <p className="mb-3 mt-1 text-[12px] text-[var(--text-secondary)]">
                  {item.description}
                </p>
                <Slider.Root
                  className="relative flex h-4 w-full touch-none select-none items-center"
                  value={[pct]}
                  max={100}
                  step={5}
                  disabled={!hasActiveRun}
                  onValueChange={([value]) =>
                    onUpdate({ ...resolvedSignal, [item.key]: value / 100 })
                  }
                >
                  <Slider.Track className="relative h-1.5 grow rounded-full bg-[var(--border-subtle)]">
                    <Slider.Range className="absolute h-full rounded-full bg-[var(--accent)]" />
                  </Slider.Track>
                  <Slider.Thumb className="block h-4 w-4 rounded-full border-2 border-[var(--accent)] bg-[var(--bg-panel)] shadow-sm focus:outline-none" />
                </Slider.Root>
              </div>
            );
          })}
        </div>

        {reassignments.length > 0 && (
          <div className="border-t border-[var(--border-hairline)]">
            <div className="border-b border-[var(--border-hairline)] px-4 py-2.5 text-[13px] font-medium text-[var(--text-primary)]">
              Reassignment Requests
            </div>
            <div className="divide-y divide-[var(--border-hairline)]">
              {reassignments.map((req) => (
                <div
                  key={req.request_id}
                  className="flex items-center justify-between gap-3 px-4 py-2.5 text-[12px]"
                >
                  <div className="min-w-0">
                    <div className="truncate text-[var(--text-primary)]">{req.reason}</div>
                    <div className="text-[var(--text-muted)]">
                      {req.source_instance_id} · {req.request_type}
                    </div>
                  </div>
                  {req.status === "pending" && onDecideReassignment ? (
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onDecideReassignment(req.request_id, false)}
                        className="orr-btn-secondary h-7 px-2.5 text-[11px]"
                      >
                        Deny
                      </button>
                      <button
                        type="button"
                        onClick={() => onDecideReassignment(req.request_id, true)}
                        className="orr-btn-primary h-7 px-2.5 text-[11px]"
                      >
                        Approve
                      </button>
                    </div>
                  ) : (
                    <StatusIndicator status={req.status} />
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="flex flex-col">
        <div className="border-b border-[var(--border-hairline)] px-4 py-3">
          <div className="text-[15px] font-medium text-[var(--text-primary)]">
            Telemetry
          </div>
          <div className="text-[12px] text-[var(--text-secondary)]">
            Recorded evaluation scores across tasks in this run.
          </div>
        </div>
        <div className="flex-1 p-4">
          <TelemetryCharts evaluations={evaluations} />
        </div>
        {evaluations.length > 0 && onFeedback && (
          <div className="divide-y divide-[var(--border-hairline)] border-t border-[var(--border-hairline)]">
            {evaluations.slice(-4).map((ev) => (
              <div
                key={ev.eval_id}
                className="flex items-center justify-between px-4 py-2 text-[12px]"
              >
                <span className="truncate text-[var(--text-secondary)]">
                  {ev.task_node_id} ·{" "}
                  <span className="mono tabular text-[var(--text-primary)]">
                    {ev.composite_score.toFixed(2)}
                  </span>
                </span>
                <div className="flex items-center gap-1">
                  {[1, 2, 3, 4, 5].map((stars) => (
                    <button
                      key={stars}
                      type="button"
                      onClick={() => onFeedback(ev.eval_id, stars / 5)}
                      className="mono rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent-border)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    >
                      {stars}
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
