import {
  Activity,
  ChevronDown,
  ChevronUp,
  FastForward,
  GitBranch,
  Layers,
  MousePointerClick,
  Pause,
  Play,
  Sliders,
  Video,
  Zap,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { SelectMenu } from "../components/ui/SelectMenu";
import type {
  AgentBlueprintItem,
  AgentGroupItem,
  AgentInstanceItem,
} from "../types/orriven";
import { resolveActorName } from "../utils/agentLabels";
import type { SimControlPayload, SimulationEnvironmentSpec, SimulationEventLike } from "./types";
import type {
  DerivedSimulationState,
  resolveFrameSnapshot,
} from "./SimulationWorld";

export interface SimulationHudProps {
  isSimulating: boolean;
  simState: DerivedSimulationState;
  environmentOverride?: SimulationEnvironmentSpec | null;
  frameSnapshot: ReturnType<typeof resolveFrameSnapshot>;
  activeFrameIdx: number;
  simFeedItems: SimulationEventLike[];
  instances?: AgentInstanceItem[];
  blueprints?: AgentBlueprintItem[];
  groups?: AgentGroupItem[];
  selectedId: string | null;
  playing: boolean;
  onTogglePlay: () => void;
  autoStep?: boolean;
  onToggleAutoStep?: () => void;
  isScrubbingHistory?: boolean;
  onJumpToLive?: () => void;
  followOrriven: boolean;
  onToggleFollow: () => void;
  simSpeed: number;
  onCycleSpeed: () => void;
  onScrubFrame: (idx: number) => void;
  showHeatmap: boolean;
  onToggleHeatmap: () => void;
  sandboxTool: "inspect" | "spawn" | "pulse";
  onCycleSandboxTool: () => void;
  controlBusy: boolean;
  onRunSimControl: (payload: SimControlPayload) => void;
  hasControlHandler: boolean;
  onPerturbSimulation?: (payload: {
    summary: string;
    zone?: string;
    details?: string;
  }) => Promise<void> | void;
}

export function SimulationHud({
  isSimulating,
  simState,
  environmentOverride,
  frameSnapshot,
  activeFrameIdx,
  simFeedItems,
  instances = [],
  blueprints = [],
  groups = [],
  selectedId,
  playing,
  onTogglePlay,
  autoStep = true,
  onToggleAutoStep,
  isScrubbingHistory = false,
  onJumpToLive,
  followOrriven,
  onToggleFollow,
  simSpeed,
  onCycleSpeed,
  onScrubFrame,
  showHeatmap,
  onToggleHeatmap,
  sandboxTool,
  onCycleSandboxTool,
  controlBusy,
  onRunSimControl,
  hasControlHandler,
  onPerturbSimulation,
}: SimulationHudProps) {
  const activeEnv = environmentOverride ?? simState.environment;
  const chrome = activeEnv?.custom_hud?.chrome;
  const hideChrome = Boolean(chrome?.hide_default_chrome);
  const showPlayback = !hideChrome && chrome?.show_playback !== false;
  const showRulesBtn = !hideChrome && chrome?.show_rules !== false;
  const showSandbox = !hideChrome && chrome?.show_sandbox !== false;
  const showMetrics = !hideChrome && chrome?.show_metrics !== false;
  const showInspector = chrome?.show_inspector !== undefined ? chrome.show_inspector : !hideChrome;
  const stepTicks = chrome?.step_ticks ?? 6;

  const [showSimLog, setShowSimLog] = useState(false);
  const [simLogFilter, setSimLogFilter] = useState<
    "all" | "finding" | "thinking" | "behavior" | "overseer"
  >("all");
  const [showPerturbBox, setShowPerturbBox] = useState(false);
  const [perturbDraft, setPerturbDraft] = useState("");
  const [perturbBusy, setPerturbBusy] = useState(false);
  const [showRulesPanel, setShowRulesPanel] = useState(false);
  const [paramDraft, setParamDraft] = useState<Record<string, number>>({});
  const [ruleTarget, setRuleTarget] = useState<string>("x");
  const [ruleExpr, setRuleExpr] = useState<string>("");

  const ruleTargetOptions = useMemo(() => {
    const keys = new Set<string>();
    for (const schema of Object.values(activeEnv?.entity_schemas ?? {})) {
      for (const attr of schema.attributes ?? []) {
        if (attr?.name) keys.add(attr.name);
      }
    }
    for (const k of Object.keys(activeEnv?.environment_schema ?? {})) {
      keys.add(`env.${k}`);
    }
    for (const ent of frameSnapshot.entities) {
      for (const sk of Object.keys(ent.state ?? {})) {
        keys.add(sk);
      }
    }
    for (const pk of Object.keys(activeEnv?.parameters ?? {})) {
      keys.add(pk);
    }
    for (const base of [
      "x",
      "y",
      "z",
      "vx",
      "vy",
      "vz",
      "mass",
      "charge",
      "scale",
      "rotation_y",
      "asset_id",
      "color",
      "label",
    ]) {
      keys.add(base);
    }
    return Array.from(keys).map((k) => ({ value: k, label: k }));
  }, [activeEnv?.entity_schemas, activeEnv?.environment_schema, activeEnv?.parameters, frameSnapshot.entities]);

  useEffect(() => {
    if (activeEnv?.parameters) {
      setParamDraft(activeEnv.parameters);
    }
  }, [activeEnv?.parameters]);

  const filteredSimFeedItems = useMemo(() => {
    if (simLogFilter === "all") return simFeedItems;
    return simFeedItems.filter((ev) => {
      if (ev.event_type === "simulation_finding") {
        const k = String((ev.payload as Record<string, unknown>)?.kind ?? "finding");
        return k === simLogFilter;
      }
      if (simLogFilter === "thinking") {
        return ev.event_type === "log_line";
      }
      return false;
    });
  }, [simFeedItems, simLogFilter]);

  const metricEntries = Object.entries(frameSnapshot.metrics);
  const selectedEntity =
    isSimulating && selectedId?.startsWith("entity:")
      ? frameSnapshot.entities.find((item) => item.id === selectedId.slice(7)) ?? null
      : null;

  return (
    <>
      {isSimulating && !hideChrome && (
        <div
          data-role="simulation-hud"
          className="absolute left-3 top-3 z-20 flex max-w-[min(450px,64%)] flex-col gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)]/88 px-3 py-2 backdrop-blur-md"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--signal-teal)]" />
            <span className="truncate text-[12px] font-semibold text-[var(--text-primary)]">
              {activeEnv?.title ?? "3D Simulation"}
            </span>
            {activeEnv && (
              <span className="mono rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-1.5 py-0.5 text-[10px] uppercase text-[var(--signal-teal)]">
                {activeEnv.biome.replaceAll("_", " ")}
              </span>
            )}
            {activeEnv?.scale && (
              <span className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 px-1.5 py-0.5 text-[10px] uppercase text-[var(--text-secondary)]">
                {activeEnv.scale.replaceAll("_", " ")}
                {activeEnv.active_systems &&
                activeEnv.active_systems.length > 0
                  ? ` · ${activeEnv.active_systems.slice(0, 3).map((s) => s.replaceAll("_", " ")).join(" + ")}`
                  : activeEnv.simulation_mode
                    ? ` · ${activeEnv.simulation_mode}`
                    : ""}
              </span>
            )}
            {activeEnv?.spatial_scopes &&
              Object.keys(activeEnv.spatial_scopes).length > 0 && (
                hasControlHandler ? (
                  <SelectMenu
                    ariaLabel="Active spatial scope"
                    value={activeEnv.active_scope ?? Object.keys(activeEnv.spatial_scopes)[0]}
                    options={Object.values(activeEnv.spatial_scopes).map((sc) => ({
                      value: sc.scope_id,
                      label: sc.scale_unit ? `${sc.label} (${sc.scale_unit})` : sc.label,
                    }))}
                    onChange={(nextSid) =>
                      onRunSimControl({ action: "set_scope", scope_id: nextSid })
                    }
                    triggerClassName="mono h-5 border-[var(--accent-border)] bg-[var(--bg-canvas)] px-1.5 py-0 text-[10px] text-[var(--accent)]"
                    menuWidthClass="min-w-[160px]"
                  />
                ) : (
                  activeEnv.active_scope && (
                    <span className="mono rounded border border-[var(--accent-border)] bg-[var(--bg-canvas)] px-1.5 py-0.5 text-[10px] text-[var(--accent)]">
                      {activeEnv.spatial_scopes[activeEnv.active_scope]?.label ??
                        activeEnv.active_scope}
                    </span>
                  )
                )
              )}
            {activeEnv?.observation_lens?.name && (
              <span className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                Lens: {activeEnv.observation_lens.name}
              </span>
            )}
            {activeEnv?.dimensions_label && (
              <span className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                {activeEnv.dimensions_label}
              </span>
            )}
            {frameSnapshot.currentFrame && (
              <span className="mono tabular text-[10.5px] text-[var(--text-muted)]">
                Tick {frameSnapshot.currentFrame.tick}
              </span>
            )}
          </div>

          {activeEnv?.laws && activeEnv.laws.length > 0 && (
            <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
              Laws:{" "}
              {activeEnv.laws
                .slice(0, 3)
                .map((l) => l.replaceAll("_", " "))
                .join(" · ")}
            </div>
          )}

          {frameSnapshot.currentFrame?.summary && (
            <div className="truncate text-[11px] text-[var(--text-secondary)]">
              {frameSnapshot.currentFrame.summary}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            {showPlayback && (
              <>
                <button
                  type="button"
                  aria-label={playing ? "Pause simulation" : "Play simulation"}
                  onClick={onTogglePlay}
                  className="orr-btn-secondary h-7 px-2 text-[11px]"
                >
                  {playing ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
                  <span>{playing ? "Pause" : "Play"}</span>
                </button>

                {onToggleAutoStep && hasControlHandler && (
                  <button
                    type="button"
                    aria-label={autoStep ? "Switch to manual step mode" : "Enable auto step playback"}
                    onClick={onToggleAutoStep}
                    className={`orr-btn-secondary mono h-7 px-2 text-[10.5px] ${
                      autoStep
                        ? "border-[var(--signal-teal)]/50 bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                        : ""
                    }`}
                  >
                    {autoStep ? "Auto" : "Manual"}
                  </button>
                )}

                <button
                  type="button"
                  aria-label="Follow Orriven"
                  onClick={onToggleFollow}
                  className={`orr-btn-secondary h-7 px-2 text-[11px] ${
                    followOrriven
                      ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text-primary)]"
                      : ""
                  }`}
                >
                  <Video className="h-3 w-3" />
                  <span>Follow Orriven</span>
                </button>

                <button
                  type="button"
                  aria-label="Simulation speed"
                  onClick={onCycleSpeed}
                  className="orr-btn-secondary mono h-7 px-2 text-[11px]"
                >
                  {simSpeed}x
                </button>

                {simState.frames.length > 1 && (
                  <input
                    type="range"
                    aria-label="Simulation tick scrubber"
                    min={0}
                    max={simState.frames.length - 1}
                    value={activeFrameIdx}
                    onChange={(e) => onScrubFrame(Number(e.target.value))}
                    className="h-1.5 w-24 accent-[var(--signal-teal)]"
                  />
                )}

                {isScrubbingHistory && onJumpToLive && (
                  <button
                    type="button"
                    aria-label="Jump to live tick"
                    onClick={onJumpToLive}
                    className="orr-btn-primary h-7 px-2 text-[10.5px]"
                  >
                    Live
                  </button>
                )}
              </>
            )}

            {simFeedItems.length > 0 && (
              <button
                type="button"
                aria-label="Toggle simulation activity log"
                onClick={() => setShowSimLog((v) => !v)}
                className={`orr-btn-secondary h-7 gap-1 px-2 text-[10.5px] ${
                  showSimLog
                    ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text-primary)]"
                    : ""
                }`}
              >
                <Activity className="h-3 w-3 text-[var(--signal-teal)]" />
                <span>Log ({simFeedItems.length})</span>
                {showSimLog ? (
                  <ChevronUp className="h-3 w-3 opacity-70" />
                ) : (
                  <ChevronDown className="h-3 w-3 opacity-70" />
                )}
              </button>
            )}

            {onPerturbSimulation && (
              <button
                type="button"
                aria-label="Inject overseer world event"
                onClick={() => setShowPerturbBox((v) => !v)}
                className={`orr-btn-secondary h-7 gap-1 px-2 text-[10.5px] ${
                  showPerturbBox
                    ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                    : ""
                }`}
              >
                <span>+ Event</span>
              </button>
            )}

            {hasControlHandler && (
              <>
                {showPlayback && (
                  <button
                    type="button"
                    aria-label="Step physics simulation"
                    disabled={controlBusy}
                    onClick={() => onRunSimControl({ action: "step", ticks: stepTicks })}
                    className="orr-btn-secondary h-7 gap-1 px-2 text-[10.5px] text-[var(--signal-teal)]"
                  >
                    <FastForward className="h-3 w-3" />
                    <span>Step +{stepTicks}</span>
                  </button>
                )}

                {showRulesBtn && (
                  <button
                    type="button"
                    aria-label="Toggle live laws and parameters"
                    onClick={() => setShowRulesPanel((v) => !v)}
                    className={`orr-btn-secondary h-7 gap-1 px-2 text-[10.5px] ${
                      showRulesPanel
                        ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text-primary)]"
                        : ""
                    }`}
                  >
                    <Sliders className="h-3 w-3" />
                    <span>Rules</span>
                  </button>
                )}

                {showSandbox && frameSnapshot.fieldGrid && (
                  <button
                    type="button"
                    aria-label="Toggle scalar heatmap overlay"
                    onClick={onToggleHeatmap}
                    className={`orr-btn-secondary h-7 gap-1 px-2 text-[10.5px] ${
                      showHeatmap
                        ? "border-[var(--signal-teal)]/50 bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                        : ""
                    }`}
                  >
                    <Layers className="h-3 w-3" />
                    <span>Heat</span>
                  </button>
                )}

                {showSandbox && (
                  <button
                    type="button"
                    aria-label="Cycle terrain sandbox click tool"
                    onClick={onCycleSandboxTool}
                    className={`orr-btn-secondary h-7 gap-1 px-2 text-[10.5px] ${
                      sandboxTool !== "inspect"
                        ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                        : ""
                    }`}
                  >
                    <MousePointerClick className="h-3 w-3" />
                    <span>
                      {sandboxTool === "inspect"
                        ? "Inspect"
                        : sandboxTool === "spawn"
                          ? "Click: +Body"
                          : "Click: +Pulse"}
                    </span>
                  </button>
                )}

                {showPlayback && frameSnapshot.currentFrame && (
                  <button
                    type="button"
                    aria-label="Fork timeline at current tick"
                    disabled={controlBusy}
                    onClick={() =>
                      onRunSimControl({
                        action: "fork",
                        at_tick: frameSnapshot.currentFrame?.tick,
                      })
                    }
                    className="orr-btn-secondary h-7 gap-1 px-2 text-[10.5px]"
                  >
                    <GitBranch className="h-3 w-3" />
                    <span>Fork</span>
                  </button>
                )}
              </>
            )}
          </div>

          {showRulesPanel && showRulesBtn && hasControlHandler && (
            <div
              data-testid="simulation-rules-drawer"
              className="mt-1.5 w-[min(420px,74vw)] space-y-2 border-t border-[var(--border-hairline)] pt-2 text-[11px]"
            >
              {(activeEnv?.param_specs ?? []).map((spec) => {
                const cur = paramDraft[spec.key] ?? spec.default;
                return (
                  <label key={spec.key} className="flex items-center justify-between gap-2">
                    <span className="min-w-[110px] text-[var(--text-secondary)]">
                      {spec.label}
                    </span>
                    <input
                      type="range"
                      min={spec.min}
                      max={spec.max}
                      step={spec.step}
                      value={cur}
                      onChange={(e) =>
                        setParamDraft((prev) => ({
                          ...prev,
                          [spec.key]: Number(e.target.value),
                        }))
                      }
                      className="h-1.5 flex-1 accent-[var(--signal-teal)]"
                    />
                    <span className="mono w-16 text-right text-[10px] text-[var(--signal-teal)]">
                      {Number(cur).toFixed(spec.step < 0.1 ? 2 : 1)}
                      {spec.unit ? ` ${spec.unit}` : ""}
                    </span>
                  </label>
                );
              })}

              {(activeEnv?.custom_rules ?? []).length > 0 && (
                <div className="max-h-24 space-y-1 overflow-y-auto">
                  {(activeEnv?.custom_rules ?? []).map((cr, idx) => {
                    const rid = cr.rule_id || cr.id;
                    return (
                      <div
                        key={rid || `${cr.target}_${idx}`}
                        className="mono flex items-center justify-between gap-2 rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 px-2 py-0.5 text-[10px]"
                      >
                        <span className="truncate text-[var(--text-secondary)]">
                          {cr.applies_to ? `[${cr.applies_to}] ` : ""}
                          {cr.when ? `if ${cr.when}: ` : ""}
                          {cr.target} = {cr.expr}
                        </span>
                        {rid && (
                          <button
                            type="button"
                            onClick={() =>
                              onRunSimControl({ action: "remove_rule", rule_id: rid })
                            }
                            className="shrink-0 text-[var(--text-muted)] hover:text-[var(--status-error)]"
                          >
                            Remove
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                <SelectMenu
                  ariaLabel="Custom rule target attribute"
                  value={ruleTargetOptions.some((o) => o.value === ruleTarget) ? ruleTarget : "__custom__"}
                  options={[...ruleTargetOptions, { value: "__custom__", label: "Custom…" }]}
                  onChange={(val) => {
                    if (val !== "__custom__") setRuleTarget(val);
                  }}
                  placement="top"
                  triggerClassName="h-7 px-2 text-[10.5px]"
                  menuWidthClass="min-w-[130px]"
                />
                <input
                  type="text"
                  value={ruleTarget}
                  onChange={(e) => setRuleTarget(e.target.value)}
                  placeholder="target attr"
                  className="mono w-24 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-1 text-[10.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                />
                <input
                  type="text"
                  value={ruleExpr}
                  onChange={(e) => setRuleExpr(e.target.value)}
                  placeholder="e.g. if stress > 7 then asset_id = 'evolved'"
                  className="min-w-0 flex-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-1 text-[10.5px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                />
                <button
                  type="button"
                  disabled={controlBusy}
                  onClick={() => {
                    const exprText = ruleExpr.trim();
                    const customRule = exprText
                      ? { target: ruleTarget.trim() || undefined, expr: exprText }
                      : undefined;
                    setRuleExpr("");
                    onRunSimControl({
                      action: "update_params",
                      parameters: paramDraft,
                      ...(customRule ? { custom_rule: customRule } : {}),
                      step_after: true,
                    });
                  }}
                  className="orr-btn-primary h-7 px-2.5 text-[10.5px]"
                >
                  Apply Rules
                </button>
              </div>
            </div>
          )}

          {showPerturbBox && onPerturbSimulation && (
            <div className="mt-1.5 space-y-1.5 border-t border-[var(--border-hairline)] pt-2">
              <div className="flex flex-wrap gap-1">
                {[
                  "Storm",
                  "Resource Spike",
                  "Heat Wave",
                  "Overseer Probe",
                ].map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    disabled={perturbBusy}
                    onClick={() => {
                      setPerturbBusy(true);
                      void Promise.resolve(onPerturbSimulation({ summary: preset })).finally(() => {
                        setPerturbBusy(false);
                        setShowPerturbBox(false);
                      });
                    }}
                    className="rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/80 px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)] hover:border-[var(--accent-border)] hover:text-[var(--text-primary)]"
                  >
                    {preset}
                  </button>
                ))}
              </div>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const text = perturbDraft.trim();
                  if (!text || perturbBusy) return;
                  setPerturbBusy(true);
                  void Promise.resolve(onPerturbSimulation({ summary: text })).finally(() => {
                    setPerturbDraft("");
                    setPerturbBusy(false);
                    setShowPerturbBox(false);
                  });
                }}
                className="flex items-center gap-1.5"
              >
                <input
                  type="text"
                  value={perturbDraft}
                  onChange={(e) => setPerturbDraft(e.target.value)}
                  placeholder="Trigger an event..."
                  className="min-w-0 flex-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-1 text-[11px] text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
                />
                <button
                  type="submit"
                  disabled={!perturbDraft.trim() || perturbBusy}
                  className="orr-btn-primary h-7 px-2.5 text-[10.5px]"
                >
                  Apply
                </button>
              </form>
            </div>
          )}

          {showSimLog && simFeedItems.length > 0 && (
            <div
              data-testid="simulation-hud-log"
              className="mt-1.5 w-[min(440px,76vw)] space-y-2 border-t border-[var(--border-hairline)] pt-2 text-[11px]"
            >
              <div className="flex flex-wrap items-center gap-1">
                {(
                  [
                    ["all", "All"],
                    ["finding", "Findings"],
                    ["thinking", "Thoughts"],
                    ["behavior", "Behaviors"],
                    ["overseer", "Overseer"],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setSimLogFilter(key)}
                    className={`rounded-md border px-1.5 py-0.5 text-[10px] transition-colors ${
                      simLogFilter === key
                        ? "border-[var(--signal-teal)]/50 bg-[var(--signal-teal-soft)] font-medium text-[var(--signal-teal)]"
                        : "border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div className="max-h-64 space-y-1.5 overflow-y-auto pr-1">
                {filteredSimFeedItems.map((ev) => {
                  const p = (ev.payload ?? {}) as Record<string, unknown>;
                  const kind =
                    ev.event_type === "simulation_finding"
                      ? String(p.kind ?? "finding")
                      : ev.event_type === "log_line"
                        ? "thinking"
                        : "step";
                  const actor =
                    String(p.actor_name ?? "") ||
                    resolveActorName(ev.source_id, instances, blueprints, groups);
                  const zone = typeof p.zone === "string" ? p.zone : "";
                  const details = typeof p.details === "string" ? p.details : "";
                  const text = String(p.summary ?? ev.summary);
                  const badgeCls =
                    kind === "overseer"
                      ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                      : kind === "thinking"
                        ? "bg-indigo-500/20 text-indigo-300"
                        : kind === "behavior"
                          ? "bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                          : kind === "finding" || kind === "hypothesis"
                            ? "bg-[var(--status-warn)]/20 text-[var(--status-warn)]"
                            : "bg-[var(--bg-hover)] text-[var(--text-muted)]";
                  return (
                    <div
                      key={ev.event_id}
                      className="space-y-0.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/70 px-2.5 py-1.5 leading-snug"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        <div className="flex items-center gap-1.5">
                          <span
                            className={`mono rounded px-1 py-0 text-[9px] font-medium uppercase ${badgeCls}`}
                          >
                            {kind}
                          </span>
                          <span className="font-semibold text-[var(--text-primary)]">{actor}</span>
                        </div>
                        <span className="mono text-[9.5px] text-[var(--text-muted)]">
                          {zone ? `@ ${zone} · ` : ""}
                          {(ev.created_at ?? ev.timestamp ?? "").slice(11, 19)}
                        </span>
                      </div>
                      <div className="text-[var(--text-primary)]">{text}</div>
                      {details && (
                        <div className="text-[10.5px] text-[var(--text-secondary)]">{details}</div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      {selectedEntity && showInspector && (
        <div className="pointer-events-auto absolute bottom-14 right-4 z-20 w-64 space-y-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--bg-panel)]/92 p-2.5 text-[11px] backdrop-blur-md">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold text-[var(--text-primary)]">
              {selectedEntity.label || selectedEntity.id}
            </span>
            <span className="mono rounded bg-[var(--bg-canvas)] px-1.5 py-0.5 text-[9.5px] uppercase text-[var(--signal-teal)]">
              {selectedEntity.kind}
            </span>
          </div>
          <div className="mono grid grid-cols-2 gap-1 text-[10px] text-[var(--text-secondary)]">
            <span>
              pos: ({selectedEntity.x.toFixed(1)}, {selectedEntity.z.toFixed(1)})
            </span>
            <span>mass: {(selectedEntity.mass ?? 1).toFixed(2)}</span>
            {selectedEntity.vx !== undefined && (
              <span>
                v: ({selectedEntity.vx.toFixed(2)}, {(selectedEntity.vz ?? 0).toFixed(2)})
              </span>
            )}
            {selectedEntity.charge !== undefined && selectedEntity.charge !== 0 && (
              <span>charge: {selectedEntity.charge}</span>
            )}
            {selectedEntity.scope_id && <span>scope: {selectedEntity.scope_id}</span>}
            {selectedEntity.parent_id && <span>parent: {selectedEntity.parent_id}</span>}
            {selectedEntity.asset_id && <span>asset: {selectedEntity.asset_id}</span>}
            {selectedEntity.locked && <span>locked: yes</span>}
          </div>
          {selectedEntity.state && (
            <div className="mono flex flex-wrap gap-1 text-[9.5px]">
              {Object.entries(selectedEntity.state).map(([sk, sv]) => (
                <span
                  key={sk}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-1 py-0.5 text-[var(--text-primary)]"
                >
                  {sk}={String(sv)}
                </span>
              ))}
            </div>
          )}
          {hasControlHandler && (
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={controlBusy}
                onClick={() =>
                  onRunSimControl({
                    action: "impulse",
                    entity_id: selectedEntity.id,
                    dvx: 1.4,
                    dvz: -1.1,
                  })
                }
                className="orr-btn-secondary h-6 flex-1 justify-center gap-1 text-[10px] text-[var(--accent)]"
              >
                <Zap className="h-3 w-3" />
                <span>Impulse</span>
              </button>
              <button
                type="button"
                disabled={controlBusy}
                onClick={() =>
                  onRunSimControl({
                    action: "remove_entity",
                    entity_id: selectedEntity.id,
                  })
                }
                className="orr-btn-secondary h-6 px-2 text-[10px] text-[var(--status-error)]"
              >
                Remove
              </button>
            </div>
          )}
        </div>
      )}

      {metricEntries.length > 0 && showMetrics && (
        <div className="pointer-events-none absolute bottom-4 right-4 z-10 flex flex-wrap justify-end gap-1.5">
          {metricEntries.slice(0, 6).map(([k, v]) => (
            <div
              key={k}
              className="mono rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)]/85 px-2.5 py-1 text-[10.5px] text-[var(--text-primary)] backdrop-blur-sm"
            >
              <span className="text-[var(--text-muted)]">{k}: </span>
              <span className="font-semibold text-[var(--signal-teal)]">{String(v)}</span>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
