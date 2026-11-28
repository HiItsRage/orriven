import { AnimatePresence, motion } from "motion/react";
import {
  Activity,
  Brain,
  FileCode2,
  FolderKey,
  Layers,
  Shield,
  Terminal,
  X,
} from "lucide-react";
import type {
  AgentBlueprintItem,
  AgentGroupItem,
  AgentInstanceItem,
  ChangeProposalItem,
  CognitiveStateItem,
  EvaluationItem,
  EventItem,
  FolderGrantItem,
  MessageItem,
  TaskNodeItem,
} from "../types/orriven";
import { describeMessageTarget, isBroadcastRecipient } from "../utils/agentLabels";
import { StatusIndicator } from "./StatusIndicator";

interface InspectorDrawerProps {
  selectedId: string | null;
  instances: AgentInstanceItem[];
  blueprints: AgentBlueprintItem[];
  cognitions: CognitiveStateItem[];
  messages: MessageItem[];
  groups?: AgentGroupItem[];
  nodes?: TaskNodeItem[];
  evaluations?: EvaluationItem[];
  proposals?: ChangeProposalItem[];
  events?: EventItem[];
  folderGrants?: FolderGrantItem[];
  onPinBlueprint: (blueprintId: string) => void;
  onRetireBlueprint: (blueprintId: string) => void;
  onClose: () => void;
}

const COGNITIVE_STAGES = ["perceive", "appraise", "plan", "act", "reflect"] as const;

export function InspectorDrawer({
  selectedId,
  instances,
  blueprints,
  cognitions,
  messages,
  groups = [],
  nodes = [],
  evaluations = [],
  proposals = [],
  events = [],
  folderGrants = [],
  onPinBlueprint,
  onRetireBlueprint,
  onClose,
}: InspectorDrawerProps) {
  const isCoordinator = selectedId === "orriven";
  const instance =
    instances.find((i) => i.instance_id === selectedId) ??
    [...instances].reverse().find((i) => i.blueprint_id === selectedId);
  const blueprint =
    blueprints.find((b) => b.blueprint_id === selectedId) ??
    blueprints.find((b) => b.blueprint_id === instance?.blueprint_id);
  const parentBlueprint = blueprint?.parent_blueprint_id
    ? blueprints.find((b) => b.blueprint_id === blueprint.parent_blueprint_id)
    : undefined;
  const cognition = cognitions.find((c) => c.instance_id === instance?.instance_id);
  const group = instance?.group_id
    ? groups.find((g) => g.group_id === instance.group_id)
    : undefined;

  const visible = Boolean(
    selectedId && (isCoordinator || instance || blueprint)
  );
  const agentIds = new Set(
    [selectedId, instance?.instance_id, blueprint?.blueprint_id].filter(Boolean) as string[]
  );

  const assignedNodes = nodes.filter(
    (n) => n.assigned_instance_id && agentIds.has(n.assigned_instance_id)
  );
  const agentProposals = proposals.filter((p) => agentIds.has(p.author_agent_id));
  const agentEvals = evaluations.filter(
    (ev) =>
      agentIds.has(ev.agent_instance_id) ||
      (blueprint?.blueprint_id && ev.blueprint_id === blueprint.blueprint_id)
  );
  const agentCommands = events
    .filter((ev) => ev.event_type === "command_executed" && agentIds.has(ev.source_id))
    .slice(-5)
    .reverse();
  const findingEvents = events
    .filter(
      (ev) =>
        (ev.event_type === "blackboard_updated" || ev.event_type === "log_line") &&
        agentIds.has(ev.source_id)
    )
    .slice(-8)
    .reverse();
  const workspaceEvents = events
    .filter(
      (ev) =>
        (ev.event_type === "workspace_updated" ||
          ev.event_type === "task_node_created" ||
          ev.event_type === "folder_access_updated") &&
        agentIds.has(ev.source_id)
    )
    .slice(-6)
    .reverse();
  const agentGrants = folderGrants.filter(
    (g) =>
      agentIds.has(g.owner_agent_id) ||
      agentIds.has(g.target_id) ||
      g.target_id === "*" ||
      (group && g.target_id === `group:${group.group_id}`)
  );
  const relatedMessages = messages.filter(
    (m) =>
      agentIds.has(m.sender_id) ||
      agentIds.has(m.recipient_id) ||
      (!isCoordinator &&
        isBroadcastRecipient(m.recipient_id) &&
        (!m.recipient_id.startsWith("group:") || (group && m.recipient_id === `group:${group.group_id}`)))
  );

  const activeStageIdx = cognition
    ? Math.max(
        0,
        COGNITIVE_STAGES.indexOf(
          cognition.current_phase as (typeof COGNITIVE_STAGES)[number]
        )
      )
    : -1;

  const thinkingSummary = cognition
    ? `Stage: ${cognition.current_phase} · confidence ${Math.round(
        cognition.epistemic_confidence * 100
      )}% · role fit ${Math.round(cognition.role_fit_score * 100)}%` +
      (cognition.working_beliefs.length > 0
        ? ` — ${cognition.working_beliefs[cognition.working_beliefs.length - 1]}`
        : "")
    : instance
      ? `${instance.display_name} (${instance.role_label || instance.category}) is ${instance.status}.`
      : blueprint?.identity_statement ?? "";

  return (
    <AnimatePresence>
      {visible && (
        <motion.aside
          key={selectedId}
          initial={{ width: 0, opacity: 0 }}
          animate={{ width: 380, opacity: 1 }}
          exit={{ width: 0, opacity: 0 }}
          transition={{ duration: 0.18, ease: "easeOut" }}
          data-testid="agent-inspector-drawer"
          className="h-full shrink-0 overflow-hidden border-l border-[var(--border-hairline)] bg-[var(--bg-panel)]"
        >
          <div className="flex h-full w-[380px] flex-col overflow-y-auto">
            <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-4 py-3">
              <div className="min-w-0">
                <div className="truncate text-[15px] font-semibold text-[var(--text-primary)]">
                  {isCoordinator
                    ? "Orriven"
                    : instance?.display_name ?? blueprint?.chosen_name}
                </div>
                <div className="truncate text-[12px] text-[var(--text-secondary)]">
                  {isCoordinator
                    ? "Main coordinator & overseer"
                    : instance?.role_label || instance?.category || blueprint?.category}
                </div>
              </div>
              <button
                type="button"
                aria-label="Close inspector"
                onClick={onClose}
                className="rounded-md p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {isCoordinator ? (
              <div className="divide-y divide-[var(--border-hairline)]">
                <div className="space-y-2 px-4 py-3 text-[13px]">
                  <div className="flex justify-between">
                    <span className="text-[var(--text-secondary)]">Active agents</span>
                    <span className="tabular text-[var(--text-primary)]">{instances.length}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-[var(--text-secondary)]">Teams & groups</span>
                    <span className="tabular text-[var(--text-primary)]">{groups.length}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-[var(--text-secondary)]">Saved blueprints</span>
                    <span className="tabular text-[var(--text-primary)]">{blueprints.length}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-[var(--text-secondary)]">Folder ACL grants</span>
                    <span className="tabular text-[var(--text-primary)]">{folderGrants.length}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-[var(--text-secondary)]">Messages sent</span>
                    <span className="tabular text-[var(--text-primary)]">{messages.length}</span>
                  </div>
                </div>
              </div>
            ) : (
              <div className="divide-y divide-[var(--border-hairline)]">
                {/* Identity, Tier & Group Badges */}
                <div className="space-y-2.5 px-4 py-3 text-[13px]">
                  <div className="flex flex-wrap gap-1.5">
                    {instance?.access_tier && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--accent)]">
                        <Shield className="h-3 w-3" />
                        tier: {instance.access_tier}
                      </span>
                    )}
                    {group && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-[var(--signal-teal)]/35 bg-[var(--signal-teal-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--signal-teal)]">
                        <Layers className="h-3 w-3" />
                        {group.name} · {group.topology}
                      </span>
                    )}
                    {instance?.model_tier && (
                      <span className="mono rounded-full border border-[var(--border-strong)] px-2 py-0.5 text-[10.5px] text-[var(--text-secondary)]">
                        {instance.model_tier}
                      </span>
                    )}
                  </div>

                  {instance && (
                    <div className="flex items-center justify-between">
                      <span className="text-[var(--text-secondary)]">Runtime status</span>
                      <StatusIndicator status={instance.status} />
                    </div>
                  )}
                  {blueprint && (
                    <>
                      <div className="flex items-center justify-between">
                        <span className="text-[var(--text-secondary)]">Standing</span>
                        <StatusIndicator status={blueprint.lifecycle_state} />
                      </div>
                      <div className="flex justify-between">
                        <span className="text-[var(--text-secondary)]">Version / Rating</span>
                        <span className="mono tabular text-[var(--text-primary)]">
                          v{blueprint.version} · {blueprint.bayesian_rating.toFixed(2)} ({blueprint.runs_count} runs)
                        </span>
                      </div>
                      {parentBlueprint && (
                        <div className="flex justify-between">
                          <span className="text-[var(--text-secondary)]">Evolved from</span>
                          <span className="text-[var(--text-primary)]">
                            {parentBlueprint.chosen_name}
                          </span>
                        </div>
                      )}
                    </>
                  )}
                </div>

                {/* Thinking & Cognition Summary */}
                <div className="space-y-2.5 px-4 py-3" data-testid="agent-cognition-section">
                  <div className="flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-secondary)]">
                    <Brain className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
                    Thinking & Cognition Summary
                  </div>

                  <div className="grid grid-cols-5 gap-1">
                    {COGNITIVE_STAGES.map((stage, idx) => {
                      const active = idx === activeStageIdx;
                      const reached = activeStageIdx >= 0 && idx <= activeStageIdx;
                      return (
                        <div
                          key={stage}
                          className={`rounded px-1 py-1 text-center text-[10px] font-medium capitalize ${
                            active
                              ? "border border-[var(--signal-teal)] bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                              : reached
                                ? "bg-[var(--bg-hover)] text-[var(--text-primary)]"
                                : "bg-[var(--bg-canvas)] text-[var(--text-muted)]"
                          }`}
                        >
                          {stage}
                        </div>
                      );
                    })}
                  </div>

                  <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 p-2.5 text-[12px] leading-relaxed text-[var(--text-primary)]">
                    {thinkingSummary || "No active thinking trace yet."}
                  </div>

                  {cognition && (
                    <div className="grid grid-cols-3 gap-2 text-center text-[11px]">
                      <div className="rounded bg-[var(--bg-canvas)] px-2 py-1">
                        <div className="text-[var(--text-muted)]">Confidence</div>
                        <div className="mono tabular font-medium text-[var(--text-primary)]">
                          {Math.round(cognition.epistemic_confidence * 100)}%
                        </div>
                      </div>
                      <div className="rounded bg-[var(--bg-canvas)] px-2 py-1">
                        <div className="text-[var(--text-muted)]">Role Fit</div>
                        <div className="mono tabular font-medium text-[var(--text-primary)]">
                          {Math.round(cognition.role_fit_score * 100)}%
                        </div>
                      </div>
                      <div className="rounded bg-[var(--bg-canvas)] px-2 py-1">
                        <div className="text-[var(--text-muted)]">Load / Drift</div>
                        <div className="mono tabular font-medium text-[var(--text-primary)]">
                          {Math.round(cognition.cognitive_load * 100)}% / {cognition.drift_count}
                        </div>
                      </div>
                    </div>
                  )}

                  {cognition && cognition.working_beliefs.length > 0 && (
                    <div>
                      <div className="mb-1 text-[11px] font-medium text-[var(--text-secondary)]">
                        Thoughts, behaviors & findings
                      </div>
                      <ul className="space-y-1 text-[11.5px] text-[var(--text-primary)]">
                        {cognition.working_beliefs.map((belief, idx) => (
                          <li key={idx} className="leading-snug">
                            • {belief}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {cognition?.identified_gaps && cognition.identified_gaps.length > 0 && (
                    <div>
                      <div className="mb-1 text-[11px] font-medium text-[var(--status-warn)]">
                        Identified gaps
                      </div>
                      <ul className="space-y-1 text-[11.5px] text-[var(--text-secondary)]">
                        {cognition.identified_gaps.map((gap, idx) => (
                          <li key={idx}>• {gap}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>

                {/* Latest Contributions, Simulation Actions & Findings */}
                <div className="space-y-2 px-4 py-3" data-testid="agent-contributions-section">
                  <div className="flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-secondary)]">
                    <FileCode2 className="h-3.5 w-3.5 text-[var(--accent)]" />
                    Latest Contributions & Activity
                  </div>

                  {assignedNodes.map((n) => (
                    <div
                      key={n.node_id}
                      className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 px-2.5 py-2 text-[12px]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-medium text-[var(--text-primary)]">
                          {n.title}
                        </span>
                        <StatusIndicator status={n.status} />
                      </div>
                    </div>
                  ))}

                  {agentProposals.map((prop) => (
                    <div
                      key={prop.proposal_id}
                      className="space-y-1.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-2 text-[12px]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-[var(--text-primary)]">
                          {prop.summary}
                        </span>
                        <StatusIndicator status={prop.status} />
                      </div>
                      {prop.files_changed.length > 0 && (
                        <div className="space-y-0.5 text-[11px]">
                          {prop.files_changed.slice(0, 6).map((f) => (
                            <div
                              key={f.path}
                              className="mono flex items-center justify-between text-[var(--text-secondary)]"
                            >
                              <span className="truncate">{f.path}</span>
                              <span className="tabular shrink-0 pl-2">
                                <span className="text-[var(--status-ok)]">+{f.additions}</span>{" "}
                                <span className="text-[var(--status-error)]">-{f.deletions}</span>
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}

                  {findingEvents.length > 0 && (
                    <div className="space-y-1">
                      <div className="text-[10.5px] font-medium uppercase tracking-wider text-[var(--accent)]">
                        Logged findings & notes ({findingEvents.length})
                      </div>
                      <ul className="space-y-1 text-[11.5px] text-[var(--text-secondary)]">
                        {findingEvents.map((ev) => (
                          <li key={ev.event_id} className="leading-snug">
                            • {ev.summary}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {agentCommands.map((ev) => (
                    <div
                      key={ev.event_id}
                      className="flex items-start gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/60 px-2.5 py-1.5 text-[11.5px]"
                    >
                      <Terminal className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--signal-teal)]" />
                      <div className="min-w-0">
                        <div className="mono truncate text-[var(--text-primary)]">
                          {String((ev.payload as Record<string, unknown>)?.command ?? ev.summary)}
                        </div>
                        <div className="text-[10.5px] text-[var(--text-muted)]">
                          {ev.summary}
                        </div>
                      </div>
                    </div>
                  ))}

                  {workspaceEvents.length > 0 && agentProposals.length === 0 && (
                    <ul className="space-y-1 text-[11.5px] text-[var(--text-secondary)]">
                      {workspaceEvents.map((ev) => (
                        <li key={ev.event_id} className="truncate">
                          • {ev.summary}
                        </li>
                      ))}
                    </ul>
                  )}

                  {assignedNodes.length === 0 &&
                    agentProposals.length === 0 &&
                    agentCommands.length === 0 &&
                    findingEvents.length === 0 &&
                    workspaceEvents.length === 0 && (
                      <div className="text-[12px] text-[var(--text-muted)]">
                        No contributions recorded in the selected run yet.
                      </div>
                    )}
                </div>

                {/* Scorer Evaluations */}
                {agentEvals.length > 0 && (
                  <div className="space-y-2 px-4 py-3">
                    <div className="flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-secondary)]">
                      <Activity className="h-3.5 w-3.5 text-[var(--status-ok)]" />
                      Scorer Verdict & Breakdown
                    </div>
                    {agentEvals.slice(0, 3).map((ev) => (
                      <div
                        key={ev.eval_id}
                        className="space-y-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 p-2.5 text-[12px]"
                      >
                        <div className="flex items-center justify-between">
                          <span className="mono tabular font-semibold text-[var(--text-primary)]">
                            Composite {Math.round(ev.composite_score * 100)}%
                          </span>
                          <StatusIndicator status={ev.verdict} />
                        </div>
                        {ev.evidence.length > 0 && (
                          <div className="text-[11px] text-[var(--text-secondary)]">
                            {ev.evidence[0]}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {/* Shared Folders & ACL Grants */}
                {agentGrants.length > 0 && (
                  <div className="space-y-1.5 px-4 py-3">
                    <div className="flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-secondary)]">
                      <FolderKey className="h-3.5 w-3.5 text-[var(--accent)]" />
                      Folder Access Grants
                    </div>
                    {agentGrants.map((g) => (
                      <div
                        key={g.grant_id}
                        className="mono flex items-center justify-between text-[11px] text-[var(--text-secondary)]"
                      >
                        <span className="truncate">
                          {g.rel_path} → {g.target_id}
                        </span>
                        <span className="shrink-0 pl-2 text-[var(--signal-teal)]">
                          {g.permission}
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {blueprint && blueprint.lifecycle_state !== "destructed" && (
                  <div className="flex items-center gap-2 px-4 py-3">
                    <button
                      type="button"
                      onClick={() => onPinBlueprint(blueprint.blueprint_id)}
                      className="orr-btn-secondary h-8 flex-1 px-3 text-[12px]"
                    >
                      {blueprint.pinned ? "Unpin agent" : "Protect agent"}
                    </button>
                    <button
                      type="button"
                      onClick={() => onRetireBlueprint(blueprint.blueprint_id)}
                      className="orr-btn-secondary h-8 px-3 text-[12px] text-[var(--status-error)]"
                    >
                      Retire
                    </button>
                  </div>
                )}

                {relatedMessages.length > 0 && (
                  <div className="px-4 py-3">
                    <div className="mb-2 text-[12px] font-medium text-[var(--text-secondary)]">
                      Messages
                    </div>
                    <div className="space-y-2">
                      {relatedMessages.map((msg) => {
                        const route = describeMessageTarget(msg, instances, blueprints, groups);
                        const scopeClass =
                          route.scope === "general"
                            ? "border-[var(--signal-teal)]/35 bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                            : route.scope === "direct"
                              ? "border-[var(--accent)]/35 bg-[var(--accent-soft)] text-[var(--accent)]"
                              : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[var(--text-secondary)]";
                        return (
                          <div
                            key={msg.message_id}
                            className="space-y-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 p-2 text-[12px]"
                          >
                            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                              <span className="mono tabular text-[var(--text-muted)]">
                                {msg.timestamp.slice(11, 19)}
                              </span>
                              <span
                                className={`mono rounded border px-1.5 py-0.25 text-[9.5px] font-medium ${scopeClass}`}
                              >
                                {route.scopeLabel}
                              </span>
                              <span className="font-medium text-[var(--text-primary)]">
                                {route.senderName}
                              </span>
                              <span className="text-[var(--text-muted)]">→</span>
                              <span className="font-medium text-[var(--text-secondary)]">
                                {route.recipientName}
                              </span>
                            </div>
                            <div className="text-[var(--text-primary)]">{msg.summary}</div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}
