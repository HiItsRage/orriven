import * as Tabs from "@radix-ui/react-tabs";
import {
  Activity,
  BarChart3,
  ChevronDown,
  ChevronUp,
  Eye,
  EyeOff,
  FlaskConical,
  FolderCode,
  History,
  Layers,
  MessageSquare,
  Plus,
  RotateCcw,
  Share2,
  Trash2,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { SelectMenu } from "../components/ui/SelectMenu";
import type { SimulationViewMode, ThemeMode } from "../types/orriven";
import { simApi } from "./api";
import { SimulationChatPanel } from "./SimulationChatPanel";
import { SimulationMetricsChart } from "./SimulationMetricsChart";
import { SimulationViewport } from "./SimulationViewport";
import { SimulationWorkspaceDrawer } from "./SimulationWorkspaceDrawer";
import type {
  SimAssetRecord,
  SimAssetUploadInput,
  SimControlPayload,
  SimPerturbPayload,
  SimWorkspaceFile,
  SimulationEventRecord,
  SimulationLiveStep,
  SimulationLiveTurnState,
  SimulationMessageRecord,
  SimulationRecord,
  SimulationRunRecord,
} from "./types";

export interface SimulationStudioProps {
  themeMode: ThemeMode;
  showLabels?: boolean;
}

export function SimulationStudio({
  themeMode,
  showLabels: initialShowLabels = true,
}: SimulationStudioProps) {
  const [simulations, setSimulations] = useState<SimulationRecord[]>([]);
  const [activeSim, setActiveSim] = useState<SimulationRecord | null>(null);
  const [events, setEvents] = useState<SimulationEventRecord[]>([]);
  const [messages, setMessages] = useState<SimulationMessageRecord[]>([]);
  const [pendingMessages, setPendingMessages] = useState<SimulationMessageRecord[]>([]);
  const [runs, setRuns] = useState<SimulationRunRecord[]>([]);
  const [assets, setAssets] = useState<SimAssetRecord[]>([]);
  const [files, setFiles] = useState<SimWorkspaceFile[]>([]);
  const [loading, setLoading] = useState(true);
  const [chatCollapsed, setChatCollapsed] = useState(false);
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [showLabels, setShowLabels] = useState(initialShowLabels);
  const [bottomOpen, setBottomOpen] = useState(false);
  const [runBusy, setRunBusy] = useState(false);
  const [controlBusy, setControlBusy] = useState(false);
  const [viewMode, setViewMode] = useState<SimulationViewMode>("3d");
  const [liveTurn, setLiveTurn] = useState<SimulationLiveTurnState | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [shareNote, setShareNote] = useState<string | null>(null);
  const activeSimIdRef = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const importInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    activeSimIdRef.current = activeSim?.sim_id ?? null;
  }, [activeSim?.sim_id]);

  // Sync view mode from server record when switching simulations, but keep
  // it as local-only state so the toggle never triggers an API call.
  useEffect(() => {
    const sv = activeSim?.environment?.view_mode;
    if (sv === "2d" || sv === "3d" || sv === "hybrid") {
      setViewMode(sv);
    }
  }, [activeSim?.environment?.view_mode]);

  const applyDetail = useCallback(
    (detail: {
      simulation: SimulationRecord;
      events: SimulationEventRecord[];
      messages?: SimulationMessageRecord[];
      runs?: SimulationRunRecord[];
      assets?: SimAssetRecord[];
      files?: SimWorkspaceFile[];
    }) => {
      activeSimIdRef.current = detail.simulation.sim_id;
      setActiveSim(detail.simulation);
      setEvents(detail.events);
      if (detail.messages) setMessages(detail.messages);
      if (detail.runs) setRuns(detail.runs);
      if (detail.assets) setAssets(detail.assets);
      if (detail.files) setFiles(detail.files);
      setSimulations((prev) => {
        const exists = prev.some((s) => s.sim_id === detail.simulation.sim_id);
        return exists
          ? prev.map((s) =>
              s.sim_id === detail.simulation.sim_id ? detail.simulation : s
            )
          : [detail.simulation, ...prev];
      });
    },
    []
  );

  const selectSimulation = useCallback(
    async (simId: string) => {
      setErrorMsg(null);
      abortRef.current?.abort();
      setPendingMessages([]);
      setLiveTurn(null);
      setRunBusy(false);
      try {
        const detail = await simApi.getSimulation(simId);
        applyDetail(detail);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Failed to load simulation");
      }
    },
    [applyDetail]
  );

  const createNewSimulation = useCallback(async () => {
    setErrorMsg(null);
    try {
      const detail = await simApi.createSimulation({ blank: true });
      applyDetail(detail);
      setChatCollapsed(false);
      return detail.simulation;
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to create simulation");
      return null;
    }
  }, [applyDetail]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    simApi
      .listSimulations()
      .then(async (list) => {
        if (!active || activeSimIdRef.current) return;
        setSimulations(list);
        if (list.length > 0) {
          const detail = await simApi.getSimulation(list[0].sim_id);
          if (active && !activeSimIdRef.current) applyDetail(detail);
        } else {
          const created = await simApi.createSimulation({ blank: true });
          if (active && !activeSimIdRef.current) applyDetail(created);
        }
      })
      .catch((err) => {
        if (active) {
          setErrorMsg(err instanceof Error ? err.message : "Failed to load simulations");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [applyDetail]);

  const handleSendMessage = async (
    content: string,
    attachments?: SimAssetUploadInput[]
  ) => {
    const displayText =
      content ||
      (attachments?.length
        ? `Uploaded asset(s): ${attachments.map((a) => a.name).join(", ")}`
        : "");
    const optimisticId = `local_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    const nowIso = new Date().toISOString();
    const optimisticAssets: SimAssetRecord[] | undefined = attachments?.length
      ? attachments.map((att, idx) => {
          const lower = att.name.toLowerCase();
          const kind: SimAssetRecord["kind"] =
            att.mime_type?.startsWith("image/") || /\.(png|jpe?g|webp|gif|svg)$/i.test(lower)
              ? "image"
              : /\.(glb|gltf|obj|stl|mtl)$/i.test(lower)
                ? "model_3d"
                : "data";
          return {
            asset_id: `local_ast_${idx}_${Date.now()}`,
            name: att.name,
            path: att.name,
            kind,
            mime_type: att.mime_type ?? "application/octet-stream",
            size_bytes: att.size_bytes ?? 0,
            url: att.data_url ?? "",
            preview_data_url: att.data_url,
            created_at: nowIso,
          };
        })
      : undefined;

    let targetSimId = activeSim?.sim_id ?? activeSimIdRef.current;
    const optimisticSimId = targetSimId ?? "__pending__";
    const optimisticUser: SimulationMessageRecord = {
      message_id: optimisticId,
      sim_id: optimisticSimId,
      role: "user",
      content: displayText,
      assets: optimisticAssets,
      created_at: nowIso,
      pending: true,
    };

    // Show the user bubble and live assistant thinking state on the very first frame.
    setErrorMsg(null);
    setRunBusy(true);
    setPendingMessages((prev) => [...prev, optimisticUser]);
    setLiveTurn({
      simId: optimisticSimId,
      status: "thinking",
      steps: [],
      draftReply: "",
    });

    if (!targetSimId) {
      const created = await createNewSimulation();
      if (!created) {
        setPendingMessages((prev) => prev.filter((m) => m.message_id !== optimisticId));
        setLiveTurn(null);
        setRunBusy(false);
        return;
      }
      targetSimId = created.sim_id;
      setPendingMessages((prev) =>
        prev.map((m) => (m.message_id === optimisticId ? { ...m, sim_id: targetSimId! } : m))
      );
      setLiveTurn((prev) => (prev ? { ...prev, simId: targetSimId! } : null));
    }

    const activeTargetId = targetSimId;
    const controller = new AbortController();
    abortRef.current = controller;
    let recordedSteps: SimulationLiveStep[] = [];
    try {
      await simApi.streamMessage(
        activeTargetId,
        content,
        {
          onUserSaved: (savedMsg) => {
            setPendingMessages((prev) => prev.filter((m) => m.message_id !== optimisticId));
            if (activeSimIdRef.current === activeTargetId) {
              setMessages((prev) =>
                prev.some((m) => m.message_id === savedMsg.message_id)
                  ? prev
                  : [...prev, savedMsg]
              );
            }
          },
          onStep: (incoming) => {
            const idx = recordedSteps.findIndex((s) => s.step_id === incoming.step_id);
            recordedSteps =
              idx >= 0
                ? recordedSteps.map((s, i) => (i === idx ? incoming : s))
                : [...recordedSteps, incoming];
            if (activeSimIdRef.current !== activeTargetId) return;
            setLiveTurn((prev) => {
              if (!prev) return prev;
              return {
                ...prev,
                status: incoming.kind,
                steps: recordedSteps,
              };
            });
          },
          onTypingDelta: (delta) => {
            if (activeSimIdRef.current !== activeTargetId) return;
            setLiveTurn((prev) => {
              if (!prev) return prev;
              return {
                ...prev,
                status: "typing",
                draftReply: prev.draftReply + delta,
              };
            });
          },
          onTypingReset: () => {
            if (activeSimIdRef.current !== activeTargetId) return;
            setLiveTurn((prev) => (prev ? { ...prev, draftReply: "" } : prev));
          },
          onEvents: ({ simulation, events: newEvs }) => {
            if (activeSimIdRef.current !== simulation.sim_id) return;
            setActiveSim(simulation);
            setSimulations((prev) =>
              prev.map((s) => (s.sim_id === simulation.sim_id ? simulation : s))
            );
            setEvents((prev) => [...prev, ...newEvs]);
          },
          onDone: (payload) => {
            setPendingMessages((prev) => prev.filter((m) => m.message_id !== optimisticId));
            setLiveTurn(null);
            if (payload.simulation && activeSimIdRef.current === activeTargetId) {
              applyDetail(payload);
            } else if (payload.message && activeSimIdRef.current === activeTargetId) {
              const savedReply = payload.message;
              setMessages((prev) =>
                prev.some((m) => m.message_id === savedReply.message_id)
                  ? prev
                  : [...prev, savedReply]
              );
            }
          },
          onError: (detail) => {
            setErrorMsg(detail);
          },
        },
        controller.signal,
        attachments
      );
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        setErrorMsg(err instanceof Error ? err.message : "Simulation run failed");
      }
    } finally {
      abortRef.current = null;
      setPendingMessages((prev) => prev.filter((m) => m.message_id !== optimisticId));
      setLiveTurn((prev) => (prev?.simId === activeTargetId ? null : prev));
      setRunBusy(false);
    }
  };

  const handleCancelRun = async () => {
    abortRef.current?.abort();
    if (activeSim) {
      await simApi.cancelRun(activeSim.sim_id).catch(() => undefined);
    }
    setPendingMessages([]);
    setLiveTurn(null);
    setRunBusy(false);
  };

  const handleControl = async (payload: SimControlPayload) => {
    if (!activeSim) return;
    setControlBusy(true);
    setErrorMsg(null);
    try {
      const res = await simApi.controlSimulation(activeSim.sim_id, payload);
      setActiveSim(res.simulation);
      setSimulations((prev) =>
        prev.map((s) => (s.sim_id === res.simulation.sim_id ? res.simulation : s))
      );
      if (payload.action === "reset") {
        setEvents(res.events);
      } else {
        setEvents((prev) => [...prev, ...res.events]);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Simulation control failed");
    } finally {
      setControlBusy(false);
    }
  };

  const handlePerturb = async (payload: SimPerturbPayload) => {
    if (!activeSim) return;
    setControlBusy(true);
    setErrorMsg(null);
    try {
      const res = await simApi.perturbSimulation(activeSim.sim_id, payload);
      setActiveSim(res.simulation);
      setEvents((prev) => [...prev, ...res.events]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Simulation perturbation failed");
    } finally {
      setControlBusy(false);
    }
  };

  const handleDeleteCurrent = async () => {
    if (!activeSim) return;
    setErrorMsg(null);
    try {
      const deletingId = activeSim.sim_id;
      await simApi.deleteSimulation(deletingId);
      const remaining = simulations.filter((s) => s.sim_id !== deletingId);
      setSimulations(remaining);
      if (remaining.length > 0) {
        await selectSimulation(remaining[0].sim_id);
      } else {
        await createNewSimulation();
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to delete simulation");
    }
  };

  const handleImportFile = async (file: File | null) => {
    if (!file) return;
    setErrorMsg(null);
    try {
      const detail = await simApi.importSimulationFile(file);
      applyDetail(detail);
      setShareNote(`Imported "${detail.simulation.title}"`);
      setTimeout(() => setShareNote(null), 3500);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to import simulation bundle");
    }
  };

  const handleShareOrExport = async (choice: string) => {
    if (!activeSim) return;
    setErrorMsg(null);
    if (choice === "zip" || choice === "json") {
      const url = simApi.getExportUrl(activeSim.sim_id, choice);
      const link = document.createElement("a");
      link.href = url;
      link.download = "";
      document.body.appendChild(link);
      link.click();
      link.remove();
      setShareNote(`Exported .orrsim.${choice} bundle`);
      setTimeout(() => setShareNote(null), 3000);
      return;
    }
    if (choice === "copy_json") {
      try {
        const res = await fetch(simApi.getExportUrl(activeSim.sim_id, "json"));
        const text = await res.text();
        await navigator.clipboard.writeText(text);
        setShareNote("Copied portable simulation JSON to clipboard");
        setTimeout(() => setShareNote(null), 3000);
      } catch {
        setErrorMsg("Could not copy bundle JSON to clipboard");
      }
    }
  };

  const simOptions = useMemo(
    () =>
      simulations.map((s) => ({
        value: s.sim_id,
        label: s.title,
        description: `Tick ${s.current_tick} · ${s.biome.replaceAll("_", " ")}`,
        dotColor: s.current_tick > 0 ? "var(--signal-teal)" : "var(--text-muted)",
      })),
    [simulations]
  );

  const runOptions = useMemo(
    () =>
      runs.map((r) => ({
        value: r.sim_run_id,
        label: r.prompt.slice(0, 44),
        description: `${r.status} · ${r.active_systems.slice(0, 3).join(", ")}`,
        dotColor:
          r.status === "completed"
            ? "var(--status-ok)"
            : r.status === "running"
              ? "var(--signal-teal)"
              : "var(--status-error)",
      })),
    [runs]
  );

  const displayedMessages = useMemo(() => {
    const activeId = activeSim?.sim_id;
    const scopedPending = pendingMessages.filter(
      (m) => m.sim_id === "__pending__" || !activeId || m.sim_id === activeId
    );
    return scopedPending.length > 0 ? [...messages, ...scopedPending] : messages;
  }, [activeSim?.sim_id, messages, pendingMessages]);
  const activeSystems = activeSim?.environment?.active_systems ?? [];
  const activeLaws = activeSim?.environment?.laws ?? [];
  const activeParams = activeSim?.environment?.parameters ?? {};
  const customRules = activeSim?.environment?.custom_rules ?? [];
  // True only when the LLM has actually run at least one tick — prevents the
  // ghost canvas that appears when a blank sim pre-seeds an environment event.
  const hasSimSteps = events.some((e) => e.event_type === "simulation_step");

  return (
    <div
      data-testid="simulation-studio"
      className="flex h-full w-full min-h-0 flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]"
    >
      {/* Compact Simulation Bar */}
      <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)]/65 px-4">
        <div className="flex min-w-0 items-center gap-2">
          {simOptions.length > 0 ? (
            <SelectMenu
              ariaLabel="Simulation session"
              value={activeSim?.sim_id ?? ""}
              options={simOptions}
              prefixIcon={<FlaskConical className="h-3.5 w-3.5 text-[var(--signal-teal)]" />}
              onChange={(id) => void selectSimulation(id)}
              triggerClassName="max-w-[260px]"
              menuWidthClass="min-w-[290px]"
            />
          ) : (
            <div className="flex items-center gap-2 text-[13px] font-semibold">
              <FlaskConical className="h-4 w-4 text-[var(--signal-teal)]" />
              <span>Simulation Lab</span>
            </div>
          )}

          <button
            type="button"
            disabled={runBusy}
            onClick={() => void createNewSimulation()}
            className="orr-btn-secondary h-8 gap-1 px-2.5 text-[11.5px]"
          >
            <Plus className="h-3.5 w-3.5 text-[var(--accent)]" />
            <span>New</span>
          </button>

          {runOptions.length > 0 && (
            <SelectMenu
              ariaLabel="Simulation run history"
              value={runs[0]?.sim_run_id ?? ""}
              options={runOptions}
              prefixIcon={<History className="h-3.5 w-3.5" />}
              onChange={() => setBottomOpen(true)}
              triggerClassName="hidden max-w-[220px] xl:inline-flex"
              menuWidthClass="min-w-[280px]"
            />
          )}

          {chatCollapsed && (
            <button
              type="button"
              onClick={() => setChatCollapsed(false)}
              className="orr-btn-secondary h-8 gap-1 px-2.5 text-[11.5px]"
            >
              <MessageSquare className="h-3.5 w-3.5 text-[var(--accent)]" />
              <span>Chat</span>
            </button>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {/* 2D / 3D / Hybrid Switcher */}
          {activeSim && (
            <div
              role="group"
              aria-label="Simulation view mode"
              className="hidden items-center rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-0.5 sm:flex"
            >
              {(
                [
                  { id: "2d", label: "2D" },
                  { id: "3d", label: "3D" },
                  { id: "hybrid", label: "2D+3D" },
                ] as const
              ).map((modeOpt) => (
                <button
                  key={modeOpt.id}
                  type="button"
                  disabled={controlBusy}
                  onClick={() => setViewMode(modeOpt.id)}
                  className={`rounded px-2 py-0.5 text-[10.5px] font-medium transition-colors ${
                    viewMode === modeOpt.id
                      ? "bg-[var(--bg-panel)] text-[var(--signal-teal)] shadow-2xs"
                      : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {modeOpt.label}
                </button>
              ))}
            </div>
          )}

          {activeSim && (
            <button
              type="button"
              onClick={() => setWorkspaceOpen((v) => !v)}
              className={`orr-btn-secondary h-8 gap-1 px-2.5 text-[11.5px] ${
                workspaceOpen
                  ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text-primary)]"
                  : ""
              }`}
            >
              <FolderCode className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
              <span className="hidden md:inline">Workspace</span>
            </button>
          )}

          <input
            ref={importInputRef}
            type="file"
            accept=".zip,.json,.orrsim"
            className="hidden"
            onChange={(e) => {
              void handleImportFile(e.target.files?.[0] ?? null);
              e.target.value = "";
            }}
          />
          <button
            type="button"
            onClick={() => importInputRef.current?.click()}
            className="orr-btn-secondary h-8 gap-1 px-2.5 text-[11.5px]"
          >
            <Upload className="h-3.5 w-3.5" />
            <span className="hidden md:inline">Import</span>
          </button>

          {activeSim && (
            <SelectMenu
              ariaLabel="Share or export simulation"
              value="share"
              options={[
                { value: "share", label: "Share", description: "Export or copy this world" },
                { value: "zip", label: "Export .zip", description: "Code, assets & state" },
                { value: "json", label: "Export .json", description: "Single JSON snapshot" },
                { value: "copy_json", label: "Copy JSON", description: "Copy to clipboard" },
              ]}
              prefixIcon={<Share2 className="h-3.5 w-3.5 text-[var(--accent)]" />}
              onChange={(val) => {
                if (val !== "share") void handleShareOrExport(val);
              }}
              triggerClassName="h-8 px-2.5 text-[11.5px]"
              menuWidthClass="min-w-[230px]"
            />
          )}

          <button
            type="button"
            onClick={() => setShowLabels((v) => !v)}
            className="orr-btn-secondary hidden h-8 gap-1.5 px-2.5 text-[11.5px] lg:inline-flex"
          >
            {showLabels ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            <span>{showLabels ? "Hide labels" : "Show labels"}</span>
          </button>

          {activeSim && hasSimSteps && (
            <button
              type="button"
              disabled={controlBusy || runBusy}
              onClick={() => void handleControl({ action: "reset" })}
              className="orr-btn-secondary h-8 gap-1 px-2.5 text-[11.5px]"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span className="hidden xl:inline">Reset</span>
            </button>
          )}

          {activeSim && (
            <button
              type="button"
              disabled={runBusy}
              aria-label="Delete simulation session"
              title="Delete simulation session"
              onClick={() => void handleDeleteCurrent()}
              className="orr-btn-secondary h-8 w-8 p-0 text-[var(--text-muted)] hover:text-[var(--status-error)]"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {errorMsg && (
        <div className="border-b border-[var(--status-error)]/30 bg-[var(--status-error)]/10 px-4 py-1.5 text-[12px] text-[var(--status-error)]">
          {errorMsg}
        </div>
      )}
      {shareNote && !errorMsg && (
        <div className="border-b border-[var(--signal-teal)]/30 bg-[var(--signal-teal-soft)] px-4 py-1 text-[11.5px] text-[var(--signal-teal)]">
          {shareNote}
        </div>
      )}

      {/* Split Workspace */}
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        {!chatCollapsed && (
          <div className="h-[46vh] w-full shrink-0 md:h-full md:w-[390px] lg:w-[410px]">
            <SimulationChatPanel
              simulation={activeSim}
              messages={displayedMessages}
              runs={runs}
              liveTurn={liveTurn}
              busy={runBusy}
              onSendMessage={handleSendMessage}
              onCancelRun={handleCancelRun}
              onCollapse={() => setChatCollapsed(true)}
            />
          </div>
        )}

        <main className="flex min-w-0 flex-1 flex-col">
          <div className="orr-canvas-atmosphere relative min-h-0 flex-1">
            {loading ? (
              <div className="flex h-full items-center justify-center text-[12.5px] text-[var(--text-muted)]">
                Loading Simulation Lab...
              </div>
            ) : hasSimSteps ? (
              <SimulationViewport
                events={events}
                themeMode={themeMode}
                viewModeOverride={viewMode}
                showLabels={showLabels}
                controlBusy={controlBusy}
                runBusy={runBusy}
                onControlSimulation={handleControl}
                onPerturbSimulation={handlePerturb}
              />
            ) : (
              <div className="flex h-full flex-col items-center justify-center px-6 text-center">
                <FlaskConical className="mb-3 h-7 w-7 text-[var(--signal-teal)] opacity-75" />
                <div className="text-[14px] font-medium text-[var(--text-primary)]">
                  Empty world
                </div>
                <p className="mt-1 max-w-xs text-[12px] text-[var(--text-muted)]">
                  Pitch a scenario in chat and watch it play out here.
                </p>
              </div>
            )}
          </div>

          {activeSim && hasSimSteps && (
            <section
              className={`flex shrink-0 flex-col border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] transition-[height] duration-150 ${
                bottomOpen ? "h-[200px]" : "h-9"
              }`}
            >
              <Tabs.Root defaultValue="timeline" className="flex h-full flex-col">
                <div className="flex h-9 shrink-0 items-center justify-between border-b border-[var(--border-hairline)] px-4">
                  <Tabs.List className="flex h-full items-center gap-1">
                    <Tabs.Trigger
                      value="timeline"
                      onClick={() => !bottomOpen && setBottomOpen(true)}
                      className="flex h-full items-center gap-1.5 border-b-2 border-transparent px-3 text-[12px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
                    >
                      <Activity className="h-3.5 w-3.5" />
                      <span>Timeline ({events.length})</span>
                    </Tabs.Trigger>
                    <Tabs.Trigger
                      value="charts"
                      onClick={() => !bottomOpen && setBottomOpen(true)}
                      className="flex h-full items-center gap-1.5 border-b-2 border-transparent px-3 text-[12px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
                    >
                      <BarChart3 className="h-3.5 w-3.5" />
                      <span>Metrics Telemetry</span>
                    </Tabs.Trigger>
                    <Tabs.Trigger
                      value="systems"
                      onClick={() => !bottomOpen && setBottomOpen(true)}
                      className="flex h-full items-center gap-1.5 border-b-2 border-transparent px-3 text-[12px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
                    >
                      <Layers className="h-3.5 w-3.5" />
                      <span>Composed Systems ({activeSystems.length})</span>
                    </Tabs.Trigger>
                  </Tabs.List>

                  <button
                    type="button"
                    aria-label={
                      bottomOpen ? "Minimize simulation diagnostics" : "Expand simulation diagnostics"
                    }
                    onClick={() => setBottomOpen((v) => !v)}
                    className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  >
                    {bottomOpen ? (
                      <ChevronDown className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronUp className="h-3.5 w-3.5" />
                    )}
                  </button>
                </div>

                {bottomOpen && (
                  <>
                    <Tabs.Content
                      value="timeline"
                      className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)]/60 overflow-auto bg-[var(--bg-canvas)] text-[11.5px]"
                    >
                      {[...events].reverse().map((ev) => (
                        <div
                          key={ev.event_id}
                          className="flex items-center justify-between gap-3 px-4 py-1.5 hover:bg-[var(--bg-hover)]"
                        >
                          <div className="flex min-w-0 items-center gap-2.5">
                            <span className="mono shrink-0 text-[10px] text-[var(--signal-teal)]">
                              T{ev.tick}
                            </span>
                            <span className="truncate text-[var(--text-primary)]">
                              {ev.summary}
                            </span>
                          </div>
                          <span className="mono shrink-0 text-[10px] text-[var(--text-muted)]">
                            {ev.created_at.slice(11, 19)}
                          </span>
                        </div>
                      ))}
                    </Tabs.Content>

                    <Tabs.Content value="charts" className="min-h-0 flex-1 p-2">
                      <SimulationMetricsChart events={events} themeMode={themeMode} />
                    </Tabs.Content>

                    <Tabs.Content
                      value="systems"
                      className="min-h-0 flex-1 space-y-2.5 overflow-auto bg-[var(--bg-canvas)] px-4 py-3 text-[11.5px]"
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[10.5px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                          Active Solvers:
                        </span>
                        {activeSystems.map((sys) => (
                          <span
                            key={sys}
                            className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-panel)] px-2 py-0.5 text-[10.5px] text-[var(--signal-teal)]"
                          >
                            {sys}
                          </span>
                        ))}
                      </div>
                      {activeLaws.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[10.5px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                            Laws:
                          </span>
                          {activeLaws.map((law) => (
                            <span
                              key={law}
                              className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-panel)] px-2 py-0.5 text-[10.5px] text-[var(--text-secondary)]"
                            >
                              {law}
                            </span>
                          ))}
                        </div>
                      )}
                      <div className="mono flex flex-wrap items-center gap-2 text-[10.5px] text-[var(--text-muted)]">
                        {Object.entries(activeParams).map(([k, v]) => (
                          <span key={k}>
                            {k}={String(v)}
                          </span>
                        ))}
                        {customRules.map((r, i) => (
                          <span key={i} className="text-[var(--accent)]">
                            {r.target} = {r.expr}
                          </span>
                        ))}
                      </div>
                    </Tabs.Content>
                  </>
                )}
              </Tabs.Root>
            </section>
          )}
        </main>

        {workspaceOpen && activeSim && (
          <SimulationWorkspaceDrawer
            simId={activeSim.sim_id}
            workspacePath={activeSim.workspace_path}
            files={files}
            assets={assets}
            onClose={() => setWorkspaceOpen(false)}
            onFilesUpdated={({ files: nextFiles, assets: nextAssets }) => {
              setFiles(nextFiles);
              setAssets(nextAssets);
            }}
          />
        )}
      </div>
    </div>
  );
}
