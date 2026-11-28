import {
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from "@tanstack/react-table";
import {
  AlertCircle,
  CheckCircle2,
  GitBranch,
  Loader2,
  Pencil,
  Plus,
  Search,
  Trash2,
  User,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type {
  AgentBlueprintItem,
  AgentGroupItem,
  AgentInstanceItem,
  CognitiveStateItem,
  MemoryPayload,
  TaskNodeItem,
} from "../types/orriven";
import { StatusIndicator } from "./StatusIndicator";

interface FlatTableProps<T> {
  data: T[];
  columns: ColumnDef<T, unknown>[];
  emptyText: string;
  onRowClick?: (row: T) => void;
  fullHeight?: boolean;
}

function FlatTable<T>({
  data,
  columns,
  emptyText,
  onRowClick,
  fullHeight = true,
}: FlatTableProps<T>) {
  const [sorting, setSorting] = useState<SortingState>([]);

  const table = useReactTable({
    data,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  if (data.length === 0) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--bg-canvas)] text-[13px] text-[var(--text-muted)]">
        {emptyText}
      </div>
    );
  }

  return (
    <div
      className={
        fullHeight
          ? "h-full w-full overflow-auto bg-[var(--bg-canvas)]"
          : "w-full overflow-x-auto bg-[var(--bg-canvas)]"
      }
    >
      <table className="w-full border-collapse text-left">
        <thead className="sticky top-0 z-10 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]">
          {table.getHeaderGroups().map((headerGroup) => (
            <tr key={headerGroup.id}>
              {headerGroup.headers.map((header) => (
                <th
                  key={header.id}
                  onClick={header.column.getToggleSortingHandler()}
                  className="cursor-pointer select-none px-4 py-2.5 text-[11px] font-medium text-[var(--text-secondary)]"
                >
                  {flexRender(
                    header.column.columnDef.header,
                    header.getContext()
                  )}
                </th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody className="divide-y divide-[var(--border-hairline)]">
          {table.getRowModel().rows.map((row) => (
            <tr
              key={row.id}
              onClick={() => onRowClick?.(row.original)}
              className={
                onRowClick
                  ? "cursor-pointer hover:bg-[var(--bg-hover)]"
                  : "hover:bg-[var(--bg-hover)]"
              }
            >
              {row.getVisibleCells().map((cell) => (
                <td
                  key={cell.id}
                  className="px-4 py-2.5 text-[13px] text-[var(--text-primary)]"
                >
                  {flexRender(cell.column.columnDef.cell, cell.getContext())}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const baseTaskColumns = (
  instanceNameById: Map<string, string>,
  onSelectAgent?: (id: string) => void
): ColumnDef<TaskNodeItem, unknown>[] => [
  { accessorKey: "title", header: "Task" },
  {
    accessorKey: "category",
    header: "Category",
    cell: ({ getValue }) => (
      <span className="text-[var(--text-secondary)]">
        {String(getValue()).replaceAll("_", " ")}
      </span>
    ),
  },
  {
    accessorKey: "depends_on",
    header: "Depends On",
    cell: ({ getValue }) => {
      const deps = (getValue() as string[] | undefined) ?? [];
      return (
        <span className="mono text-[11.5px] text-[var(--text-muted)]">
          {deps.length > 0 ? `${deps.length} upstream` : "Root"}
        </span>
      );
    },
  },
  {
    accessorKey: "assigned_instance_id",
    header: "Assigned",
    cell: ({ getValue }) => {
      const id = getValue() as string | null;
      if (!id) {
        return <span className="mono text-[12px] text-[var(--text-muted)]">--</span>;
      }
      const label = instanceNameById.get(id) ?? id;
      if (onSelectAgent) {
        return (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onSelectAgent(id);
            }}
            className="mono inline-flex items-center gap-1 text-[12px] text-[var(--accent)] hover:underline"
          >
            <User className="h-3 w-3" />
            <span>{label}</span>
          </button>
        );
      }
      return (
        <span className="mono text-[12px] text-[var(--text-secondary)]">
          {label}
        </span>
      );
    },
  },
  {
    accessorKey: "status",
    header: "Status",
    cell: ({ getValue }) => <StatusIndicator status={String(getValue())} />,
  },
];

const agentColumns: ColumnDef<AgentBlueprintItem, unknown>[] = [
  { accessorKey: "chosen_name", header: "Name" },
  {
    accessorKey: "category",
    header: "Category",
    cell: ({ getValue }) => (
      <span className="text-[var(--text-secondary)]">{String(getValue())}</span>
    ),
  },
  {
    accessorKey: "lifecycle_state",
    header: "Standing",
    cell: ({ getValue }) => <StatusIndicator status={String(getValue())} />,
  },
  {
    accessorKey: "bayesian_rating",
    header: "Avg Score",
    cell: ({ getValue }) => (
      <span className="mono tabular">{Number(getValue()).toFixed(2)}</span>
    ),
  },
  {
    accessorKey: "calibration_score",
    header: "Calibration",
    cell: ({ getValue }) => (
      <span className="mono tabular">
        {Math.round(Number(getValue()) * 100)}%
      </span>
    ),
  },
  {
    accessorKey: "runs_count",
    header: "Runs",
    cell: ({ getValue }) => (
      <span className="mono tabular text-[var(--text-secondary)]">
        {String(getValue())}
      </span>
    ),
  },
];

interface FlattenedMemoryRow {
  id: string;
  kind: string;
  domain: string;
  title: string;
  detail: string;
  extra: string[];
  rawRecipe?: MemoryPayload["recipes"][number];
  rawAntipattern?: MemoryPayload["antipatterns"][number];
}

const memoryColumns: ColumnDef<FlattenedMemoryRow, unknown>[] = [
  {
    accessorKey: "kind",
    header: "Type",
    cell: ({ getValue }) => (
      <span className="text-[var(--text-secondary)]">{String(getValue())}</span>
    ),
  },
  {
    accessorKey: "domain",
    header: "Domain",
    cell: ({ getValue }) => (
      <span className="text-[var(--text-secondary)]">{String(getValue())}</span>
    ),
  },
  { accessorKey: "title", header: "Summary" },
  {
    accessorKey: "detail",
    header: "Metric",
    cell: ({ getValue }) => (
      <span className="mono tabular text-[var(--text-secondary)]">
        {String(getValue())}
      </span>
    ),
  },
];

function computeTaskWaves(tasks: TaskNodeItem[]): TaskNodeItem[][] {
  const byId = new Map(tasks.map((t) => [t.node_id, t]));
  const depthMap = new Map<string, number>();

  const resolveDepth = (id: string, visiting = new Set<string>()): number => {
    const cached = depthMap.get(id);
    if (cached !== undefined) return cached;
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const node = byId.get(id);
    const deps = (node?.depends_on ?? []).filter((d) => byId.has(d));
    const d =
      deps.length === 0
        ? 0
        : Math.max(...deps.map((depId) => resolveDepth(depId, new Set(visiting)))) + 1;
    depthMap.set(id, d);
    return d;
  };

  const waves: TaskNodeItem[][] = [];
  for (const t of tasks) {
    const d = resolveDepth(t.node_id);
    while (waves.length <= d) waves.push([]);
    waves[d].push(t);
  }
  return waves;
}

export function TasksTable({
  tasks,
  groups = [],
  instances = [],
  onSelectAgent,
  onRetryFailedNodes,
  retryingFailed = false,
}: {
  tasks: TaskNodeItem[];
  groups?: AgentGroupItem[];
  instances?: AgentInstanceItem[];
  onSelectAgent?: (agentId: string) => void;
  onRetryFailedNodes?: () => void;
  retryingFailed?: boolean;
}) {
  const [viewMode, setViewMode] = useState<"table" | "dag">("table");
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);

  const instanceNameById = useMemo(
    () => new Map(instances.map((i) => [i.instance_id, i.display_name])),
    [instances]
  );
  const groupNameById = useMemo(
    () => new Map(groups.map((g) => [g.group_id, g.name])),
    [groups]
  );
  const taskTitleById = useMemo(
    () => new Map(tasks.map((t) => [t.node_id, t.title])),
    [tasks]
  );

  const filteredTasks = useMemo(() => {
    const q = query.trim().toLowerCase();
    return tasks.filter((t) => {
      if (statusFilter !== "all" && t.status !== statusFilter) return false;
      if (
        q &&
        !t.title.toLowerCase().includes(q) &&
        !t.category.toLowerCase().includes(q) &&
        !t.description.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [tasks, query, statusFilter]);

  const columns = useMemo(
    () => baseTaskColumns(instanceNameById, onSelectAgent),
    [instanceNameById, onSelectAgent]
  );

  const waves = useMemo(() => computeTaskWaves(filteredTasks), [filteredTasks]);
  const selectedTask =
    filteredTasks.find((t) => t.node_id === selectedTaskId) ??
    tasks.find((t) => t.node_id === selectedTaskId) ??
    null;

  return (
    <div className="flex h-full min-h-0 flex-col bg-[var(--bg-canvas)]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter tasks..."
              aria-label="Filter tasks"
              className="orr-input h-8 w-48 pl-8 pr-2.5 text-[12px]"
            />
          </div>
          <div className="flex items-center gap-1">
            {["all", "running", "completed", "failed", "pending"].map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => setStatusFilter(st)}
                className={`rounded-md px-2 py-1 text-[11px] capitalize transition-colors ${
                  statusFilter === st
                    ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                }`}
              >
                {st}
              </button>
            ))}
          </div>
          {onRetryFailedNodes && tasks.some((t) => t.status === "failed") && (
            <button
              type="button"
              disabled={retryingFailed}
              onClick={onRetryFailedNodes}
              className="orr-btn-secondary h-7 gap-1 px-2.5 text-[11px] text-[var(--accent)]"
            >
              {retryingFailed ? "Retrying..." : "Retry failed nodes"}
            </button>
          )}
        </div>

        <div className="flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-0.5">
          <button
            type="button"
            onClick={() => setViewMode("table")}
            className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
              viewMode === "table"
                ? "bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            List
          </button>
          <button
            type="button"
            onClick={() => setViewMode("dag")}
            className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
              viewMode === "dag"
                ? "bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            <GitBranch className="h-3 w-3" />
            Dependency Flow
          </button>
        </div>
      </div>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="min-h-0 flex-1 overflow-auto">
          {viewMode === "table" ? (
            <FlatTable
              data={filteredTasks}
              columns={columns}
              emptyText="No tasks match this view."
              onRowClick={(t) =>
                setSelectedTaskId((prev) =>
                  prev === t.node_id ? null : t.node_id
                )
              }
            />
          ) : filteredTasks.length === 0 ? (
            <div className="flex h-full items-center justify-center text-[13px] text-[var(--text-muted)]">
              No tasks in this run yet.
            </div>
          ) : (
            <div className="space-y-4 p-4">
              {waves.map((wave, waveIdx) => (
                <div key={waveIdx} className="space-y-2">
                  <div className="mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
                    Stage {waveIdx + 1} · {wave.length} parallel task
                    {wave.length === 1 ? "" : "s"}
                  </div>
                  <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2 xl:grid-cols-3">
                    {wave.map((task) => {
                      const isSel = selectedTaskId === task.node_id;
                      const agentName = task.assigned_instance_id
                        ? instanceNameById.get(task.assigned_instance_id) ??
                          task.assigned_instance_id
                        : null;
                      return (
                        <button
                          key={task.node_id}
                          type="button"
                          onClick={() =>
                            setSelectedTaskId((prev) =>
                              prev === task.node_id ? null : task.node_id
                            )
                          }
                          className={`flex flex-col gap-1.5 rounded-xl border p-3 text-left transition-colors ${
                            isSel
                              ? "border-[var(--accent-border)] bg-[var(--accent-soft)]"
                              : "border-[var(--border-subtle)] bg-[var(--bg-panel)]/70 hover:border-[var(--border-strong)]"
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <span className="text-[12.5px] font-medium text-[var(--text-primary)]">
                              {task.title}
                            </span>
                            <StatusIndicator status={task.status} />
                          </div>
                          <div className="mono flex flex-wrap items-center gap-2 text-[10.5px] text-[var(--text-muted)]">
                            <span>{task.category.replaceAll("_", " ")}</span>
                            {agentName && (
                              <span className="text-[var(--signal-teal)]">
                                · {agentName}
                              </span>
                            )}
                          </div>
                          {task.depends_on && task.depends_on.length > 0 && (
                            <div className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
                              After:{" "}
                              {task.depends_on
                                .map((id) => taskTitleById.get(id) ?? id)
                                .join(", ")}
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {selectedTask && (
          <aside className="w-full shrink-0 overflow-y-auto border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] p-4 lg:w-[340px] lg:border-l lg:border-t-0">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                  {selectedTask.category.replaceAll("_", " ")}
                </div>
                <h3 className="mt-0.5 text-[14px] font-semibold text-[var(--text-primary)]">
                  {selectedTask.title}
                </h3>
              </div>
              <StatusIndicator status={selectedTask.status} />
            </div>

            {selectedTask.description && (
              <p className="mt-3 text-[12.5px] leading-relaxed text-[var(--text-secondary)]">
                {selectedTask.description}
              </p>
            )}

            {selectedTask.assigned_group_id && (
              <div className="mt-3 text-[11.5px] text-[var(--text-secondary)]">
                Team:{" "}
                <span className="font-medium text-[var(--text-primary)]">
                  {groupNameById.get(selectedTask.assigned_group_id) ??
                    selectedTask.assigned_group_id}
                </span>
              </div>
            )}

            {selectedTask.assigned_instance_id && (
              <div className="mt-2">
                <button
                  type="button"
                  onClick={() => onSelectAgent?.(selectedTask.assigned_instance_id!)}
                  className="orr-btn-secondary h-7 px-2.5 text-[11.5px]"
                >
                  <User className="h-3 w-3 text-[var(--signal-teal)]" />
                  <span>
                    Inspect{" "}
                    {instanceNameById.get(selectedTask.assigned_instance_id) ??
                      selectedTask.assigned_instance_id}
                  </span>
                </button>
              </div>
            )}

            {selectedTask.expected_artifacts &&
              selectedTask.expected_artifacts.length > 0 && (
                <div className="mt-4 space-y-1">
                  <div className="mono text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                    Expected outputs
                  </div>
                  {selectedTask.expected_artifacts.map((art) => (
                    <div
                      key={art}
                      className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-1 text-[11px] text-[var(--text-secondary)]"
                    >
                      {art}
                    </div>
                  ))}
                </div>
              )}

            {selectedTask.acceptance_criteria &&
              selectedTask.acceptance_criteria.length > 0 && (
                <div className="mt-4 space-y-1">
                  <div className="mono text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                    Acceptance criteria
                  </div>
                  <ul className="space-y-1 text-[11.5px] text-[var(--text-secondary)]">
                    {selectedTask.acceptance_criteria.map((c, idx) => (
                      <li key={idx} className="flex items-start gap-1.5">
                        <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-[var(--status-ok)]" />
                        <span>{c}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
          </aside>
        )}
      </div>
    </div>
  );
}

interface ActiveInstanceRow {
  instance_id: string;
  display_name: string;
  category: string;
  task_title: string;
  group_name: string;
  phase_label: string;
  latest_thought: string;
  tier_label: string;
  status: string;
}

const activeInstanceColumns: ColumnDef<ActiveInstanceRow, unknown>[] = [
  {
    accessorKey: "display_name",
    header: "Specialist",
    cell: ({ getValue }) => (
      <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)]">
        <User className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
        <span>{String(getValue())}</span>
      </span>
    ),
  },
  {
    accessorKey: "task_title",
    header: "Assigned Task",
    cell: ({ getValue }) => (
      <span className="text-[var(--text-secondary)]">{String(getValue())}</span>
    ),
  },
  {
    accessorKey: "group_name",
    header: "Group",
    cell: ({ getValue }) => (
      <span className="text-[var(--text-secondary)]">{String(getValue())}</span>
    ),
  },
  {
    accessorKey: "phase_label",
    header: "Cognition",
    cell: ({ getValue }) => (
      <span className="mono text-[12px] text-[var(--text-secondary)]">
        {String(getValue())}
      </span>
    ),
  },
  {
    accessorKey: "latest_thought",
    header: "Latest Thought / Behavior",
    cell: ({ getValue }) => {
      const val = String(getValue() || "—");
      return (
        <span
          title={val}
          className="block max-w-[260px] truncate text-[12px] text-[var(--text-muted)]"
        >
          {val}
        </span>
      );
    },
  },
  {
    accessorKey: "tier_label",
    header: "Tier",
    cell: ({ getValue }) => (
      <span className="mono text-[11.5px] text-[var(--text-muted)]">
        {String(getValue())}
      </span>
    ),
  },
  {
    accessorKey: "status",
    header: "Status",
    cell: ({ getValue }) => <StatusIndicator status={String(getValue())} />,
  },
];

export function AgentsTable({
  agents,
  instances = [],
  groups = [],
  cognitions = [],
  nodes = [],
  onSelectAgent,
}: {
  agents: AgentBlueprintItem[];
  instances?: AgentInstanceItem[];
  groups?: AgentGroupItem[];
  cognitions?: CognitiveStateItem[];
  nodes?: TaskNodeItem[];
  onSelectAgent: (id: string) => void;
}) {
  const groupNameById = useMemo(
    () => new Map(groups.map((g) => [g.group_id, g.name])),
    [groups]
  );
  const cognitionByInst = useMemo(
    () => new Map(cognitions.map((c) => [c.instance_id, c])),
    [cognitions]
  );
  const taskByInst = useMemo(() => {
    const map = new Map<string, string>();
    for (const n of nodes) {
      if (n.assigned_instance_id) map.set(n.assigned_instance_id, n.title);
    }
    return map;
  }, [nodes]);

  const activeRows = useMemo<ActiveInstanceRow[]>(
    () =>
      instances.map((inst) => {
        const cog = cognitionByInst.get(inst.instance_id);
        const phase = cog
          ? `${cog.current_phase} ${Math.round(cog.epistemic_confidence * 100)}%`
          : inst.status;
        const latestThought = cog?.working_beliefs?.at(-1) ?? "";
        return {
          instance_id: inst.instance_id,
          display_name: inst.display_name,
          category: inst.category,
          task_title:
            taskByInst.get(inst.instance_id) ??
            inst.role_label ??
            inst.category.replaceAll("_", " "),
          group_name: inst.group_id
            ? groupNameById.get(inst.group_id) ?? inst.group_id
            : "Unassigned",
          phase_label: phase,
          latest_thought: latestThought,
          tier_label: `${inst.access_tier ?? "contributor"} · ${inst.model_tier ?? "specialist"}`,
          status: inst.status,
        };
      }),
    [instances, cognitionByInst, taskByInst, groupNameById]
  );

  if (activeRows.length === 0) {
    return (
      <FlatTable
        data={agents}
        columns={agentColumns}
        emptyText="No saved agents yet."
        onRowClick={(agent) => onSelectAgent(agent.blueprint_id)}
      />
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col overflow-auto bg-[var(--bg-canvas)]">
      <div className="border-b border-[var(--border-hairline)]">
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-2">
          <span className="text-[11.5px] font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
            Active Run Specialists ({activeRows.length})
          </span>
        </div>
        <FlatTable
          data={activeRows}
          columns={activeInstanceColumns}
          emptyText="No active run instances."
          onRowClick={(row) => onSelectAgent(row.instance_id)}
          fullHeight={false}
        />
      </div>

      {agents.length > 0 && (
        <div>
          <div className="flex items-center justify-between border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-2">
            <span className="text-[11.5px] font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
              Saved Agent Blueprints ({agents.length})
            </span>
          </div>
          <FlatTable
            data={agents}
            columns={agentColumns}
            emptyText="No saved blueprints yet."
            onRowClick={(agent) => onSelectAgent(agent.blueprint_id)}
            fullHeight={false}
          />
        </div>
      )}
    </div>
  );
}

export function MemoryTable({
  memory,
  onSearchMemory,
  onUpdateRecipe,
  onDeleteRecipe,
  onCreateAntipattern,
  onUpdateAntipattern,
  onDeleteAntipattern,
}: {
  memory: MemoryPayload;
  onSearchMemory?: (query: string) => void;
  onUpdateRecipe?: (
    recipeId: string,
    payload: {
      title?: string;
      domain?: string;
      category?: string;
      trigger_pattern?: string;
      steps?: string[];
      confidence?: number;
    }
  ) => Promise<void>;
  onDeleteRecipe?: (recipeId: string) => Promise<void>;
  onCreateAntipattern?: (payload: {
    domain: string;
    category?: string;
    title: string;
    avoidance_rule: string;
  }) => Promise<void>;
  onUpdateAntipattern?: (
    antipatternId: string,
    payload: {
      domain?: string;
      category?: string;
      title?: string;
      avoidance_rule?: string;
    }
  ) => Promise<void>;
  onDeleteAntipattern?: (antipatternId: string) => Promise<void>;
}) {
  const [query, setQuery] = useState("");
  const [kindFilter, setKindFilter] = useState<string>("all");
  const [selectedRowId, setSelectedRowId] = useState<string | null>(null);
  const [creatingRule, setCreatingRule] = useState(false);
  const [newRuleTitle, setNewRuleTitle] = useState("");
  const [newRuleDomain, setNewRuleDomain] = useState("general");
  const [newRuleCategory, setNewRuleCategory] = useState("general");
  const [newRuleAvoidance, setNewRuleAvoidance] = useState("");
  const [editingRowId, setEditingRowId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editDomain, setEditDomain] = useState("");
  const [editRuleOrSteps, setEditRuleOrSteps] = useState("");
  const [editConfidence, setEditConfidence] = useState("80");
  const [busyId, setBusyId] = useState<string | null>(null);

  useEffect(() => {
    if (!onSearchMemory) return;
    const handle = window.setTimeout(() => {
      onSearchMemory(query.trim());
    }, 220);
    return () => window.clearTimeout(handle);
  }, [query, onSearchMemory]);

  const rows = useMemo<FlattenedMemoryRow[]>(() => {
    const all: FlattenedMemoryRow[] = [
      ...memory.recipes.map((r) => ({
        id: r.recipe_id,
        kind: "Saved workflow",
        domain: r.domain,
        title: r.title,
        detail: `${Math.round(r.confidence * 100)}% · ${r.success_count} uses`,
        extra: [
          `Category: ${r.category}`,
          `Confidence: ${Math.round(r.confidence * 100)}%`,
          `Success count: ${r.success_count}`,
          ...(r.trigger_pattern ? [`Trigger: ${r.trigger_pattern}`] : []),
          ...(r.steps && r.steps.length > 0
            ? [`Steps: ${r.steps.join(" → ")}`]
            : []),
        ],
        rawRecipe: r,
      })),
      ...memory.episodes.map((e) => ({
        id: e.episode_id,
        kind: "Past run",
        domain: e.domain,
        title: e.goal_summary,
        detail: `Score ${e.composite_score.toFixed(2)}`,
        extra: [
          `Composite score: ${e.composite_score.toFixed(2)}`,
          `Cost: $${e.total_cost_usd.toFixed(4)}`,
        ],
      })),
      ...memory.antipatterns.map((a) => ({
        id: a.antipattern_id,
        kind: "Known issue",
        domain: a.domain,
        title: a.title,
        detail: `${a.occurrences}x`,
        extra: [
          `Category: ${a.category}`,
          `Occurrences: ${a.occurrences}`,
          ...(a.avoidance_rule ? [`Rule: ${a.avoidance_rule}`] : []),
        ],
        rawAntipattern: a,
      })),
    ];

    const q = query.trim().toLowerCase();
    return all.filter((row) => {
      if (kindFilter !== "all" && row.kind !== kindFilter) return false;
      if (
        q &&
        !row.title.toLowerCase().includes(q) &&
        !row.domain.toLowerCase().includes(q) &&
        !row.kind.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [memory, query, kindFilter]);

  const selectedRow = rows.find((r) => r.id === selectedRowId) ?? null;

  const beginEdit = (row: FlattenedMemoryRow) => {
    setEditingRowId(row.id);
    setEditTitle(row.title);
    setEditDomain(row.domain);
    if (row.rawRecipe) {
      setEditConfidence(String(Math.round(row.rawRecipe.confidence * 100)));
      setEditRuleOrSteps((row.rawRecipe.steps ?? []).join("\n"));
    } else if (row.rawAntipattern) {
      setEditRuleOrSteps(row.rawAntipattern.avoidance_rule ?? "");
    }
  };

  const handleSaveEdit = async () => {
    if (!selectedRow) return;
    setBusyId(selectedRow.id);
    try {
      if (selectedRow.rawRecipe && onUpdateRecipe) {
        const confNum = Math.max(0, Math.min(100, Number(editConfidence) || 80));
        await onUpdateRecipe(selectedRow.rawRecipe.recipe_id, {
          title: editTitle.trim(),
          domain: editDomain.trim() || selectedRow.domain,
          confidence: Number((confNum / 100).toFixed(2)),
          steps: editRuleOrSteps
            .split(/\r?\n/)
            .map((s) => s.trim())
            .filter(Boolean),
        });
      } else if (selectedRow.rawAntipattern && onUpdateAntipattern) {
        await onUpdateAntipattern(selectedRow.rawAntipattern.antipattern_id, {
          title: editTitle.trim(),
          domain: editDomain.trim() || selectedRow.domain,
          avoidance_rule: editRuleOrSteps.trim(),
        });
      }
      setEditingRowId(null);
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteSelected = async () => {
    if (!selectedRow) return;
    setBusyId(selectedRow.id);
    try {
      if (selectedRow.rawRecipe && onDeleteRecipe) {
        await onDeleteRecipe(selectedRow.rawRecipe.recipe_id);
        setSelectedRowId(null);
      } else if (selectedRow.rawAntipattern && onDeleteAntipattern) {
        await onDeleteAntipattern(selectedRow.rawAntipattern.antipattern_id);
        setSelectedRowId(null);
      }
      setEditingRowId(null);
    } finally {
      setBusyId(null);
    }
  };

  const handleCreateRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!onCreateAntipattern || !newRuleTitle.trim() || !newRuleAvoidance.trim()) {
      return;
    }
    setBusyId("create-rule");
    try {
      await onCreateAntipattern({
        title: newRuleTitle.trim(),
        domain: newRuleDomain.trim() || "general",
        category: newRuleCategory.trim() || "general",
        avoidance_rule: newRuleAvoidance.trim(),
      });
      setNewRuleTitle("");
      setNewRuleAvoidance("");
      setCreatingRule(false);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-[var(--bg-canvas)]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-2.5">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search workflows, episodes, issues..."
            aria-label="Search memory"
            className="orr-input h-8 w-64 pl-8 pr-2.5 text-[12px]"
          />
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {["all", "Saved workflow", "Past run", "Known issue"].map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => setKindFilter(k)}
              className={`rounded-md px-2.5 py-1 text-[11px] transition-colors ${
                kindFilter === k
                  ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
              }`}
            >
              {k === "all" ? "All" : `${k}s`}
            </button>
          ))}
          {onCreateAntipattern && (
            <button
              type="button"
              onClick={() => setCreatingRule((v) => !v)}
              className="orr-btn-secondary ml-1 h-7 gap-1 px-2.5 text-[11px] text-[var(--signal-teal)]"
            >
              <Plus className="h-3 w-3" />
              <span>Add Rule</span>
            </button>
          )}
        </div>
      </div>

      {creatingRule && onCreateAntipattern && (
        <form
          onSubmit={(e) => void handleCreateRule(e)}
          className="border-b border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-4 py-3"
        >
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[11.5px] font-semibold text-[var(--text-primary)]">
              Add Known Issue / Avoidance Rule
            </span>
            <button
              type="button"
              aria-label="Close new rule form"
              onClick={() => setCreatingRule(false)}
              className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <input
              type="text"
              value={newRuleTitle}
              onChange={(e) => setNewRuleTitle(e.target.value)}
              placeholder="Issue title (e.g. Skip slow glob on node_modules)"
              required
              className="orr-input h-8 px-2.5 text-[12px] sm:col-span-2"
            />
            <div className="grid grid-cols-2 gap-2">
              <input
                type="text"
                value={newRuleDomain}
                onChange={(e) => setNewRuleDomain(e.target.value)}
                placeholder="Domain"
                className="orr-input h-8 px-2.5 text-[12px]"
              />
              <input
                type="text"
                value={newRuleCategory}
                onChange={(e) => setNewRuleCategory(e.target.value)}
                placeholder="Category"
                className="orr-input h-8 px-2.5 text-[12px]"
              />
            </div>
          </div>
          <div className="mt-2 flex items-center gap-2">
            <input
              type="text"
              value={newRuleAvoidance}
              onChange={(e) => setNewRuleAvoidance(e.target.value)}
              placeholder="Avoidance rule injected into future planning..."
              required
              className="orr-input h-8 flex-1 px-2.5 text-[12px]"
            />
            <button
              type="submit"
              disabled={busyId === "create-rule"}
              className="orr-btn-primary h-8 px-3 text-[11.5px]"
            >
              Save Rule
            </button>
          </div>
        </form>
      )}

      <div className="min-h-0 flex-1 overflow-auto">
        <FlatTable
          data={rows}
          columns={memoryColumns}
          emptyText="No matching workflows, episodes, or known issues."
          onRowClick={(r) => {
            setEditingRowId(null);
            setSelectedRowId((prev) => (prev === r.id ? null : r.id));
          }}
        />
      </div>

      {selectedRow && (
        <div className="border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-3 text-[12px]">
          {editingRowId === selectedRow.id ? (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  aria-label="Edit memory title"
                  className="orr-input h-8 flex-1 px-2.5 text-[12px]"
                />
                <input
                  type="text"
                  value={editDomain}
                  onChange={(e) => setEditDomain(e.target.value)}
                  aria-label="Edit memory domain"
                  className="orr-input h-8 w-28 px-2.5 text-[12px]"
                />
                {selectedRow.rawRecipe && (
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={editConfidence}
                    onChange={(e) => setEditConfidence(e.target.value)}
                    aria-label="Edit workflow confidence percent"
                    className="orr-input h-8 w-20 px-2.5 text-[12px]"
                  />
                )}
              </div>
              <textarea
                rows={2}
                value={editRuleOrSteps}
                onChange={(e) => setEditRuleOrSteps(e.target.value)}
                placeholder={
                  selectedRow.rawRecipe
                    ? "Workflow steps (one per line)"
                    : "Avoidance rule"
                }
                className="orr-input w-full px-2.5 py-1.5 text-[12px]"
              />
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setEditingRowId(null)}
                  className="orr-btn-secondary h-7 px-2.5 text-[11px]"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={busyId === selectedRow.id}
                  onClick={() => void handleSaveEdit()}
                  className="orr-btn-primary h-7 px-3 text-[11px]"
                >
                  Save Changes
                </button>
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0 flex-1 space-y-1">
                <div>
                  <span className="mono mr-2 text-[10.5px] uppercase text-[var(--accent)]">
                    {selectedRow.kind} · {selectedRow.domain}
                  </span>
                  <span className="font-medium text-[var(--text-primary)]">
                    {selectedRow.title}
                  </span>
                </div>
                <div className="mono flex flex-wrap items-center gap-3 text-[11px] text-[var(--text-secondary)]">
                  {selectedRow.extra.map((item) => (
                    <span key={item}>{item}</span>
                  ))}
                </div>
              </div>
              {(selectedRow.rawRecipe || selectedRow.rawAntipattern) && (
                <div className="flex shrink-0 items-center gap-1.5">
                  {((selectedRow.rawRecipe && onUpdateRecipe) ||
                    (selectedRow.rawAntipattern && onUpdateAntipattern)) && (
                    <button
                      type="button"
                      aria-label="Edit memory entry"
                      onClick={() => beginEdit(selectedRow)}
                      className="orr-btn-secondary h-7 gap-1 px-2 text-[11px]"
                    >
                      <Pencil className="h-3 w-3" />
                      <span>Edit</span>
                    </button>
                  )}
                  {((selectedRow.rawRecipe && onDeleteRecipe) ||
                    (selectedRow.rawAntipattern && onDeleteAntipattern)) && (
                    <button
                      type="button"
                      disabled={busyId === selectedRow.id}
                      aria-label="Delete memory entry"
                      onClick={() => void handleDeleteSelected()}
                      className="orr-btn-secondary h-7 gap-1 px-2 text-[11px] text-[var(--status-error)]"
                    >
                      <Trash2 className="h-3 w-3" />
                      <span>Delete</span>
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

void AlertCircle;
void Loader2;
