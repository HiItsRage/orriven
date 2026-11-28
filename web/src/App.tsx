import * as Tabs from "@radix-ui/react-tabs";
import {
  BarChart3,
  Box,
  Check,
  ChevronDown,
  ChevronUp,
  Command,
  Database,
  Download,
  Eye,
  EyeOff,
  FileCode2,
  FlaskConical,
  Folder,
  FolderTree,
  GitPullRequest,
  Globe,
  History,
  ListChecks,
  MessageSquare,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Plus,
  RotateCcw,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Square,
  Sun,
  Trash2,
  Unlock,
  Users,
  X,
} from "lucide-react";
import { motion } from "motion/react";
import { type CSSProperties, useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api/client";
import { BrowserWindowsTab, summarizeBrowserState } from "./components/BrowserWindowsTab";
import { ControlsView } from "./components/ControlsView";
import { CommandPalette } from "./components/CommandPalette";
import { AgentsTable, MemoryTable, TasksTable } from "./components/DataTables";
import { GitChangesView, type ChangesSubTab } from "./components/GitChangesView";
import { InspectorDrawer } from "./components/InspectorDrawer";
import { LogStream } from "./components/LogStream";
import { MetricsBenchmarkView } from "./components/MetricsBenchmarkView";
import { NewSessionModal } from "./components/NewSessionModal";
import {
  ProjectFilesSidebar,
  type SidebarFileRequest,
} from "./components/ProjectFilesSidebar";
import { describeMessageTarget } from "./utils/agentLabels";
import {
  SessionChatPanel,
  type LiveTurnState,
} from "./components/SessionChatPanel";
import { SessionSourceBar } from "./components/SessionSourceBar";
import { SettingsView } from "./components/SettingsView";
import { SkillsView } from "./components/SkillsView";
import { SetupWizard } from "./components/SetupWizard";
import { StatusIndicator } from "./components/StatusIndicator";
import { TelemetryCharts } from "./components/TelemetryCharts";
import { SelectMenu } from "./components/ui/SelectMenu";
import { CollectiveScene } from "./scene/CollectiveScene";
import { SimulationStudio } from "./simulation/SimulationStudio";
import type {
  AgentBlueprintItem,
  AgentGroupItem,
  AgentInstanceItem,
  AttachmentUploadInput,
  BrowserStatePayload,
  ChatAttachmentItem,
  CognitiveStateItem,
  EventItem,
  GitAuthStatus,
  GitStatusInfo,
  HealthInfo,
  MemoryPayload,
  NavSection,
  NeuroSignalItem,
  RunDetailPayload,
  SessionItem,
  SessionMemoryStatus,
  SessionMessageItem,
  SessionSourceType,
  SessionUsageSummary,
  TaskRunItem,
  ThemeMode,
  ThinkingStepItem,
} from "./types/orriven";

const NAV_ITEMS: {
  id: NavSection;
  label: string;
  icon: typeof Box;
}[] = [
  { id: "overview", label: "Overview", icon: Box },
  { id: "simulation", label: "Simulation", icon: FlaskConical },
  { id: "tasks", label: "Tasks", icon: ListChecks },
  { id: "agents", label: "Agents", icon: Users },
  { id: "changes", label: "Changes", icon: GitPullRequest },
  { id: "memory", label: "Memory", icon: Database },
  { id: "skills", label: "Skills", icon: Sparkles },
  { id: "telemetry", label: "Controls", icon: SlidersHorizontal },
  { id: "metrics", label: "Metrics", icon: BarChart3 },
  { id: "settings", label: "Settings", icon: Settings },
];

const STRUCTURAL_SYNC_EVENTS = new Set([
  "node_started",
  "node_completed",
  "node_failed",
  "task_node_created",
  "agent_spawned",
  "group_updated",
  "proposal_created",
  "score_recorded",
  "run_completed",
  "run_failed",
]);

function applyStreamEventToRunDetail(
  prev: RunDetailPayload | null,
  ev: EventItem
): RunDetailPayload | null {
  if (!prev || prev.run.task_run_id !== ev.task_run_id) return prev;
  if (prev.events.some((existing) => existing.event_id === ev.event_id)) {
    return prev;
  }
  const events = [...prev.events.slice(-499), ev];
  let groups = prev.groups;
  let instances = prev.instances;
  let cognitive_states = prev.cognitive_states;

  const p = (ev.payload ?? {}) as Record<string, unknown>;
  if (ev.event_type === "group_updated") {
    const incoming = Array.isArray(p.groups)
      ? (p.groups as AgentGroupItem[])
      : typeof p.group_id === "string"
        ? [p as unknown as AgentGroupItem]
        : [];
    if (incoming.length > 0) {
      const next = new Map(groups.map((g) => [g.group_id, g]));
      for (const g of incoming) next.set(g.group_id, g);
      groups = Array.from(next.values());
    }
  } else if (ev.event_type === "agent_spawned" && typeof p.instance_id === "string") {
    const spawned = p as unknown as AgentInstanceItem;
    const idx = instances.findIndex((i) => i.instance_id === spawned.instance_id);
    instances =
      idx >= 0
        ? instances.map((i, k) => (k === idx ? spawned : i))
        : [...instances, spawned];
  } else if (ev.event_type === "cognitive_state_updated" && typeof p.instance_id === "string") {
    const cog = p as unknown as CognitiveStateItem;
    const idx = cognitive_states.findIndex((c) => c.instance_id === cog.instance_id);
    cognitive_states =
      idx >= 0
        ? cognitive_states.map((c, k) => (k === idx ? cog : c))
        : [...cognitive_states, cog];
  }

  return { ...prev, events, groups, instances, cognitive_states };
}

const DEFAULT_NEURO: NeuroSignalItem = {
  target_scope: "global",
  target_id: null,
  exploration_gain: 0.35,
  precision_rigor: 0.7,
  attention_priority: 0.5,
  inhibitory_damping: 0.0,
  directive_note: null,
};

const RUN_DOT_COLORS: Record<string, string> = {
  running: "var(--signal-teal)",
  completed: "var(--status-ok)",
  failed: "var(--status-error)",
  pending: "var(--accent)",
};

function OrrivenMark() {
  return (
    <img
      src="/orriven-logo.png"
      alt=""
      aria-hidden="true"
      width={22}
      height={22}
      className="h-[22px] w-[22px] shrink-0 object-contain"
    />
  );
}

export function App() {
  const [section, setSection] = useState<NavSection>(() => {
    try {
      const tab = new URLSearchParams(window.location.search).get("tab");
      if (
        tab === "overview" ||
        tab === "simulation" ||
        tab === "changes" ||
        tab === "agents" ||
        tab === "skills" ||
        tab === "metrics" ||
        tab === "settings"
      ) {
        return tab;
      }
    } catch {
      // ignore unavailable URLSearchParams context
    }
    return "overview";
  });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [show3D, setShow3D] = useState(true);
  const [showLabels, setShowLabels] = useState(true);
  const [bottomOpen, setBottomOpen] = useState(true);
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("orriven.sidebarCollapsed") === "true";
    } catch {
      return false;
    }
  });
  const [themeMode, setThemeMode] = useState<ThemeMode>("dark");

  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [sessionMessages, setSessionMessages] = useState<SessionMessageItem[]>([]);
  const [sessionRuns, setSessionRuns] = useState<TaskRunItem[]>([]);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<RunDetailPayload | null>(null);
  const [gitStatus, setGitStatus] = useState<GitStatusInfo | null>(null);
  const [gitAuth, setGitAuth] = useState<GitAuthStatus | null>(null);
  const [blueprints, setBlueprints] = useState<AgentBlueprintItem[]>([]);
  const [memory, setMemory] = useState<MemoryPayload>({
    recipes: [],
    episodes: [],
    antipatterns: [],
  });
  const [selectedProposalId, setSelectedProposalId] = useState<string | null>(null);
  const [changesRequest, setChangesRequest] = useState<{
    tab: ChangesSubTab;
    filePath?: string;
    commitSha?: string;
  } | null>(null);

  const [editingSessionId, setEditingSessionId] = useState<string | null>(null);
  const [confirmDeleteSessionId, setConfirmDeleteSessionId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [pendingBySession, setPendingBySession] = useState<
    Record<string, SessionMessageItem[]>
  >({});
  const [liveTurnBySession, setLiveTurnBySession] = useState<
    Record<string, LiveTurnState | null>
  >({});
  const [turnStepsByMsgId, setTurnStepsByMsgId] = useState<
    Record<string, ThinkingStepItem[]>
  >({});
  const [gitBusy, setGitBusy] = useState(false);
  const [browserState, setBrowserState] = useState<BrowserStatePayload | null>(null);
  const [browserBusy, setBrowserBusy] = useState(false);
  const [cancellingRun, setCancellingRun] = useState(false);
  const [retryingFailed, setRetryingFailed] = useState(false);
  const [sessionUsage, setSessionUsage] = useState<SessionUsageSummary | null>(null);
  const [memoryStatus, setMemoryStatus] = useState<SessionMemoryStatus | null>(null);
  const [compactingMemory, setCompactingMemory] = useState(false);
  const [newSessionOpen, setNewSessionOpen] = useState(false);
  const [newSessionBusy, setNewSessionBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [toast, setToast] = useState<{ kind: "ok" | "info"; text: string } | null>(null);
  const [chatCollapsed, setChatCollapsed] = useState(false);
  const [chatWidth, setChatWidth] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem("orriven.chatWidth"));
      return Number.isFinite(saved) && saved >= 320 && saved <= 680 ? saved : 430;
    } catch {
      return 430;
    }
  });
  const [fileSidebarOpen, setFileSidebarOpen] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem("orriven.fileSidebarOpen");
      return saved === null ? true : saved === "true";
    } catch {
      return true;
    }
  });
  const [fileSidebarWidth, setFileSidebarWidth] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem("orriven.fileSidebarWidth"));
      return Number.isFinite(saved) && saved >= 260 && saved <= 760 ? saved : 340;
    } catch {
      return 340;
    }
  });
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [requestedSidebarFile, setRequestedSidebarFile] =
    useState<SidebarFileRequest | null>(null);
  const [bgRunsOpen, setBgRunsOpen] = useState(false);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [wizardAutoOpened, setWizardAutoOpened] = useState(false);

  const bootstrappedRef = useRef(false);
  const lastLoadedKeyRef = useRef<string | null>(null);
  const wizardHandledRef = useRef(false);
  const activeSessionRef = useRef<string | null>(null);
  const lastEventIdRef = useRef<string | null>(null);
  const sendChainRef = useRef<Record<string, Promise<void>>>({});
  const turnAbortRef = useRef<Record<string, AbortController>>({});
  const toastTimerRef = useRef<number | null>(null);
  activeSessionRef.current = activeSessionId;
  lastEventIdRef.current = runDetail?.events.at(-1)?.event_id ?? null;

  const showToast = useCallback((text: string, kind: "ok" | "info" = "ok") => {
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    setToast({ kind, text });
    toastTimerRef.current = window.setTimeout(() => {
      toastTimerRef.current = null;
      setToast(null);
    }, 3400);
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem("orriven.chatWidth", String(chatWidth));
    } catch {
      // Ignore storage errors
    }
  }, [chatWidth]);

  useEffect(() => {
    try {
      window.localStorage.setItem(
        "orriven.fileSidebarOpen",
        fileSidebarOpen ? "true" : "false"
      );
    } catch {
      // Ignore storage errors
    }
  }, [fileSidebarOpen]);

  useEffect(() => {
    try {
      window.localStorage.setItem("orriven.fileSidebarWidth", String(fileSidebarWidth));
    } catch {
      // Ignore storage errors
    }
  }, [fileSidebarWidth]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if (e.key === "Escape") {
        setPaletteOpen(false);
        setBgRunsOpen(false);
        setExportOpen(false);
        setConfirmDeleteSessionId(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = themeMode;
  }, [themeMode]);

  useEffect(() => {
    try {
      window.localStorage.setItem(
        "orriven.sidebarCollapsed",
        sidebarCollapsed ? "true" : "false"
      );
    } catch {
      // Ignore storage quota / privacy mode failures
    }
  }, [sidebarCollapsed]);

  const refreshBrowserState = useCallback(async () => {
    try {
      const next = await api.getBrowserState();
      setBrowserState(next);
    } catch {
      // Ignore if backend browser control endpoint unavailable
    }
  }, []);

  const handleToggleBrowserLock = useCallback(
    async (windowId: string, nextLocked: boolean) => {
      setBrowserBusy(true);
      try {
        await api.setBrowserWindowLock(windowId, nextLocked);
        await refreshBrowserState();
        showToast(
          nextLocked
            ? `Locked user input on ${windowId}.`
            : `Unlocked ${windowId} for direct control.`
        );
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : String(err));
      } finally {
        setBrowserBusy(false);
      }
    },
    [refreshBrowserState]
  );

  const handleUnlockAllBrowserWindows = useCallback(async () => {
    setBrowserBusy(true);
    try {
      const res = await api.unlockAllBrowserWindows();
      await refreshBrowserState();
      showToast(
        res.unlocked > 0
          ? `Unlocked ${res.unlocked} browser window(s).`
          : "All browser windows unlocked."
      );
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    } finally {
      setBrowserBusy(false);
    }
  }, [refreshBrowserState]);

  const handleTileBrowserWindows = useCallback(async () => {
    setBrowserBusy(true);
    try {
      await api.tileBrowserWindows();
      await refreshBrowserState();
      showToast("Tiled controlled browser windows.");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    } finally {
      setBrowserBusy(false);
    }
  }, [refreshBrowserState]);

  const handleFocusBrowserWindow = useCallback(
    async (windowId: string) => {
      setBrowserBusy(true);
      try {
        await api.focusBrowserWindow(windowId);
        await refreshBrowserState();
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : String(err));
      } finally {
        setBrowserBusy(false);
      }
    },
    [refreshBrowserState]
  );

  const handleCloseBrowserWindow = useCallback(
    async (windowId: string) => {
      setBrowserBusy(true);
      try {
        await api.closeBrowserWindow(windowId);
        await refreshBrowserState();
        showToast(`Closed browser window ${windowId}.`);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : String(err));
      } finally {
        setBrowserBusy(false);
      }
    },
    [refreshBrowserState]
  );

  const loadWorkspaceData = useCallback(
    async (targetSessionId?: string | null, targetRunId?: string | null) => {
      try {
        void refreshBrowserState();
        const [h, rawSessions, bpList, mem, gAuth] = await Promise.all([
          api.health(),
          api.listSessions(),
          api.listAgents(true),
          api.getMemory(),
          api.getGitAuth(),
        ]);

        let sessionList = rawSessions;
        if (sessionList.length === 0 && !bootstrappedRef.current) {
          bootstrappedRef.current = true;
          const initial = await api.createSession({
            title: "Workspace",
            source_type: "local",
          });
          sessionList = [initial];
        } else if (sessionList.length > 0) {
          bootstrappedRef.current = true;
        }

        setHealth(h);
        setSessions(sessionList);
        setBlueprints(bpList);
        setMemory(mem);
        setGitAuth(gAuth);

        if (h.needs_onboarding && !wizardHandledRef.current) {
          wizardHandledRef.current = true;
          setWizardAutoOpened(true);
          setWizardOpen(true);
        }

        const resolvedSessionId =
          targetSessionId && sessionList.some((s) => s.session_id === targetSessionId)
            ? targetSessionId
            : sessionList[0]?.session_id ?? null;

        if (!resolvedSessionId) {
          lastLoadedKeyRef.current = "::";
          setActiveSessionId(null);
          setSessionMessages([]);
          setSessionRuns([]);
          setActiveRunId(null);
          setRunDetail(null);
          setGitStatus(null);
          setSessionUsage(null);
          setMemoryStatus(null);
          setErrorBanner(null);
          return;
        }

        const detail = await api.getSessionDetail(resolvedSessionId);
        setSessionMessages(detail.messages);
        setSessionRuns(detail.runs);
        setGitStatus(detail.git_status);
        setSessionUsage(detail.session_usage ?? null);
        setMemoryStatus(detail.memory_status ?? null);

        const chosenRunId =
          targetRunId && detail.runs.some((r) => r.task_run_id === targetRunId)
            ? targetRunId
            : detail.runs[0]?.task_run_id ?? null;

        lastLoadedKeyRef.current = `${resolvedSessionId}::${chosenRunId ?? ""}`;
        setActiveSessionId(resolvedSessionId);
        setActiveRunId(chosenRunId);

        if (chosenRunId && chosenRunId !== detail.runs[0]?.task_run_id) {
          const specificRun = await api.getRunDetail(chosenRunId);
          setRunDetail(specificRun);
          setSelectedProposalId(
            (prev) => prev ?? specificRun.proposals[0]?.proposal_id ?? null
          );
        } else {
          setRunDetail(detail.active_run_detail);
          setSelectedProposalId(
            (prev) =>
              prev ?? detail.active_run_detail?.proposals[0]?.proposal_id ?? null
          );
        }

        setErrorBanner(null);
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : "Failed to reach API server.");
      }
    },
    []
  );

  const activeSession =
    sessions.find((s) => s.session_id === activeSessionId) ?? null;
  const activeRun =
    sessionRuns.find((r) => r.task_run_id === activeRunId) ??
    sessionRuns[0] ??
    null;
  const isRunning = Boolean(
    activeSession?.is_running ||
      activeRun?.status === "running" ||
      activeRun?.status === "planning" ||
      activeRun?.status === "pending"
  );
  const otherRunningSessions = sessions.filter(
    (s) => s.is_running && s.session_id !== activeSessionId
  );
  const anySessionRunning = sessions.some((s) => s.is_running);

  const refreshRunState = useCallback(
    async (targetSessionId: string | null, targetRunId: string) => {
      try {
        if (targetSessionId) {
          const detail = await api.getSessionDetail(targetSessionId);
          setSessionMessages(detail.messages);
          setSessionRuns(detail.runs);
          setGitStatus(detail.git_status);
          setSessionUsage(detail.session_usage ?? null);
          setMemoryStatus(detail.memory_status ?? null);
          if (targetRunId === detail.runs[0]?.task_run_id) {
            setRunDetail(detail.active_run_detail);
            return;
          }
        }
        const specificRun = await api.getRunDetail(targetRunId);
        setRunDetail(specificRun);
      } catch {
        // Keep streaming cleanly even if a transient poll misses
      }
    },
    []
  );

  useEffect(() => {
    const key = `${activeSessionId ?? ""}::${activeRunId ?? ""}`;
    if (lastLoadedKeyRef.current === key) return;
    void loadWorkspaceData(activeSessionId, activeRunId);
  }, [activeSessionId, activeRunId, loadWorkspaceData]);

  // Stream incremental WS run events and fall back only to a lightweight scoped poll if quiet.
  useEffect(() => {
    if (!activeRunId || !isRunning) return;

    let refreshTimer: number | null = null;
    let lastWsEventAt = Date.now();
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${protocol}//${window.location.host}/ws/runs/${activeRunId}`);

    ws.onmessage = (msgEvt) => {
      lastWsEventAt = Date.now();
      let parsed: EventItem | null;
      try {
        parsed = JSON.parse(String(msgEvt.data)) as EventItem;
      } catch {
        parsed = null;
      }

      if (parsed) {
        const incoming = parsed;
        setRunDetail((prev) => applyStreamEventToRunDetail(prev, incoming));
        if (incoming.event_type === "run_completed" || incoming.event_type === "run_failed") {
          if (refreshTimer !== null) {
            window.clearTimeout(refreshTimer);
            refreshTimer = null;
          }
          void loadWorkspaceData(activeSessionId, activeRunId);
          return;
        }
        const needsSync = STRUCTURAL_SYNC_EVENTS.has(incoming.event_type);
        if (incoming.event_type === "blackboard_updated") {
          void refreshBrowserState();
        }
        if (needsSync && refreshTimer === null) {
          refreshTimer = window.setTimeout(() => {
            refreshTimer = null;
            void refreshRunState(activeSessionId, activeRunId);
          }, 250);
        }
      }
    };

    const syncIncrementalEvents = async () => {
      try {
        const res = await api.getRunEvents(
          activeRunId,
          lastEventIdRef.current ?? undefined
        );
        if (res.events.length > 0) {
          setRunDetail((prev) =>
            res.events.reduce(
              (acc, ev) => applyStreamEventToRunDetail(acc, ev),
              prev
            )
          );
        }
        const hasTerminal = res.events.some(
          (ev) => ev.event_type === "run_completed" || ev.event_type === "run_failed"
        );
        if (hasTerminal) {
          await loadWorkspaceData(activeSessionId, activeRunId);
          return;
        }
        const hasStructural = res.events.some((ev) =>
          STRUCTURAL_SYNC_EVENTS.has(ev.event_type)
        );
        if (hasStructural || res.events.length === 0) {
          await refreshRunState(activeSessionId, activeRunId);
        }
      } catch {
        await refreshRunState(activeSessionId, activeRunId);
      }
    };

    const poll = window.setInterval(() => {
      if (
        document.visibilityState !== "hidden" &&
        Date.now() - lastWsEventAt > 4500
      ) {
        lastWsEventAt = Date.now();
        void syncIncrementalEvents();
      }
    }, 5000);

    return () => {
      if (refreshTimer !== null) window.clearTimeout(refreshTimer);
      ws.close();
      window.clearInterval(poll);
    };
  }, [activeSessionId, activeRunId, isRunning, loadWorkspaceData, refreshRunState]);

  useEffect(() => {
    if (!anySessionRunning) {
      setBgRunsOpen(false);
      return;
    }
    const timer = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      void api
        .listSessions()
        .then((next) => setSessions(next))
        .catch(() => {
          // Ignore transient poll errors
        });
    }, 6000);
    return () => window.clearInterval(timer);
  }, [anySessionRunning]);

  const handleCreateSession = async (payload: {
    title?: string;
    source_type: SessionItem["source_type"];
    local_path?: string;
    github_url?: string;
    github_branch?: string;
  }) => {
    setNewSessionBusy(true);
    try {
      const created = await api.createSession({
        ...payload,
        title: payload.title?.trim() || undefined,
      });
      setActiveRunId(null);
      setActiveSessionId(created.session_id);
      setSection("overview");
      await loadWorkspaceData(created.session_id, null);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to create session.");
      throw err;
    } finally {
      setNewSessionBusy(false);
    }
  };

  const handleSaveRename = async (sessionId: string) => {
    const trimmed = renameDraft.trim();
    if (!trimmed) {
      setEditingSessionId(null);
      return;
    }
    try {
      await api.updateSession(sessionId, { title: trimmed });
      setEditingSessionId(null);
      await loadWorkspaceData(activeSessionId, activeRunId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to rename session.");
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    try {
      await api.deleteSession(sessionId);
      setConfirmDeleteSessionId(null);
      const remaining = sessions.filter((s) => s.session_id !== sessionId);
      const nextId =
        activeSessionId === sessionId
          ? remaining[0]?.session_id ?? null
          : activeSessionId;
      if (activeSessionId === sessionId) {
        setActiveRunId(null);
      }
      setActiveSessionId(nextId);
      await loadWorkspaceData(nextId, null);
      showToast("Session deleted.", "info");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to delete session.");
    }
  };

  const handleSendMessage = async (payload: {
    content: string;
    autonomy: string;
    attachments?: AttachmentUploadInput[];
  }) => {
    const targetSessionId = activeSessionId;
    if (!targetSessionId) return;

    const optimisticId = `local_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
    const optimisticAttachments: ChatAttachmentItem[] | undefined =
      payload.attachments?.length
        ? payload.attachments.map((att, idx) => ({
            attachment_id: `local_att_${idx}_${Date.now()}`,
            name: att.name,
            mime_type: att.mime_type,
            kind: att.mime_type.startsWith("image/") ? "image" : "text",
            size_bytes: att.size_bytes,
            rel_path: att.name,
            url: "",
            preview_data_url: att.data_url,
          }))
        : undefined;
    const optimisticMsg: SessionMessageItem = {
      message_id: optimisticId,
      session_id: targetSessionId,
      task_run_id: null,
      role: "user",
      content: payload.content,
      attachments: optimisticAttachments,
      created_at: new Date().toISOString(),
      pending: true,
    };

    setPendingBySession((prev) => ({
      ...prev,
      [targetSessionId]: [...(prev[targetSessionId] ?? []), optimisticMsg],
    }));

    const prevChain = sendChainRef.current[targetSessionId] ?? Promise.resolve();
    const runPromise = prevChain
      .catch(() => undefined)
      .then(async () => {
        let recordedSteps: ThinkingStepItem[] = [];
        setLiveTurnBySession((prev) => ({
          ...prev,
          [targetSessionId]: {
            sessionId: targetSessionId,
            status: "thinking",
            steps: [
              {
                step_id: "boot",
                kind: "thinking",
                label: "Thinking...",
                status: "running",
              },
            ],
            draftReply: "",
          },
        }));

        try {
          let nextRunId: string | null = null;
          const abortCtrl = new AbortController();
          turnAbortRef.current[targetSessionId] = abortCtrl;
          await api.sendSessionMessageStream(
            targetSessionId,
            payload,
            (evt) => {
              if (evt.type === "user_saved") {
              setPendingBySession((prev) => ({
                ...prev,
                [targetSessionId]: (prev[targetSessionId] ?? []).filter(
                  (m) => m.message_id !== optimisticId
                ),
              }));
              if (activeSessionRef.current === targetSessionId) {
                setSessionMessages((prev) =>
                  prev.some((m) => m.message_id === evt.message.message_id)
                    ? prev
                    : [...prev, evt.message]
                );
              }
              return;
            }

            if (evt.type === "compacted") {
              if (activeSessionRef.current === targetSessionId) {
                if (evt.messages && evt.messages.length > 0) {
                  setSessionMessages(evt.messages);
                } else if (evt.summary_message) {
                  setSessionMessages((prev) => [evt.summary_message, ...prev.slice(-12)]);
                }
              }
              return;
            }

            if (evt.type === "step") {
              const incoming: ThinkingStepItem = {
                step_id: evt.step_id,
                kind: evt.kind,
                label: evt.label,
                status: evt.status,
                detail: evt.detail,
              };
              const base = recordedSteps.filter((s) => s.step_id !== "boot");
              const existingIdx = base.findIndex(
                (s) => s.step_id === incoming.step_id
              );
              recordedSteps =
                existingIdx >= 0
                  ? base.map((s, idx) => (idx === existingIdx ? incoming : s))
                  : [...base, incoming];

              setLiveTurnBySession((prev) => {
                const cur = prev[targetSessionId];
                if (!cur) return prev;
                return {
                  ...prev,
                  [targetSessionId]: {
                    ...cur,
                    status:
                      incoming.kind === "typing"
                        ? "typing"
                        : incoming.kind === "delegating"
                          ? "delegating"
                          : "thinking",
                    steps: recordedSteps,
                  },
                };
              });
              return;
            }

            if (evt.type === "typing_delta") {
              setLiveTurnBySession((prev) => {
                const cur = prev[targetSessionId];
                if (!cur) return prev;
                return {
                  ...prev,
                  [targetSessionId]: {
                    ...cur,
                    status: "typing",
                    draftReply: cur.draftReply + evt.delta,
                  },
                };
              });
              return;
            }

            if (evt.type === "sandbox_command") {
              if (evt.status === "running") {
                setLiveTurnBySession((prev) => {
                  const cur = prev[targetSessionId];
                  if (!cur) return prev;
                  return {
                    ...prev,
                    [targetSessionId]: {
                      ...cur,
                      status: "thinking",
                      liveCommand: evt,
                    },
                  };
                });
                return;
              }
              setLiveTurnBySession((prev) => {
                const cur = prev[targetSessionId];
                if (!cur) return prev;
                return { ...prev, [targetSessionId]: { ...cur, liveCommand: null } };
              });
              if (evt.message && activeSessionRef.current === targetSessionId) {
                const cmdMsg = evt.message;
                setSessionMessages((prev) =>
                  prev.some((m) => m.message_id === cmdMsg.message_id)
                    ? prev
                    : [...prev, cmdMsg]
                );
              }
              return;
            }

            if (evt.type === "done") {
              nextRunId = evt.task_run_id;
              if (activeSessionRef.current === targetSessionId) {
                if (evt.session_usage) setSessionUsage(evt.session_usage);
                if (evt.memory_status) setMemoryStatus(evt.memory_status);
              }
              const finalMsg = evt.message;
              if (finalMsg) {
                if (activeSessionRef.current === targetSessionId) {
                  setSessionMessages((prev) =>
                    prev.some((m) => m.message_id === finalMsg.message_id)
                      ? prev
                      : [...prev, finalMsg]
                  );
                }
                if (recordedSteps.length > 0) {
                  const finalSteps = recordedSteps.map((s) => ({
                    ...s,
                    status: "done" as const,
                  }));
                  const msgId = finalMsg.message_id;
                  setTurnStepsByMsgId((prev) => ({
                    ...prev,
                    [msgId]: finalSteps,
                  }));
                }
              }
            }
          },
          abortCtrl.signal
          );

          delete turnAbortRef.current[targetSessionId];
          setLiveTurnBySession((prev) => ({ ...prev, [targetSessionId]: null }));
          setPendingBySession((prev) => ({
            ...prev,
            [targetSessionId]: (prev[targetSessionId] ?? []).filter(
              (m) => m.message_id !== optimisticId
            ),
          }));

          if (nextRunId) {
            setActiveRunId(nextRunId);
            await loadWorkspaceData(targetSessionId, nextRunId);
          } else {
            api
              .listSessions()
              .then((updated) => setSessions(updated))
              .catch(() => undefined);
          }
        } catch (err) {
          delete turnAbortRef.current[targetSessionId];
          setLiveTurnBySession((prev) => ({ ...prev, [targetSessionId]: null }));
          setPendingBySession((prev) => ({
            ...prev,
            [targetSessionId]: (prev[targetSessionId] ?? []).filter(
              (m) => m.message_id !== optimisticId
            ),
          }));
          if (err instanceof Error && err.name === "AbortError") {
            showToast("Response generation stopped.", "info");
            return;
          }
          setErrorBanner(
            err instanceof Error ? err.message : "Failed to send message."
          );
          await loadWorkspaceData(targetSessionId, activeRunId);
        }
      });

    sendChainRef.current[targetSessionId] = runPromise;
    await runPromise;
  };

  const handleAbortLiveTurn = () => {
    if (!activeSessionId) return;
    turnAbortRef.current[activeSessionId]?.abort();
  };

  const handleCancelRun = async () => {
    const runIdToStop = activeRun?.task_run_id ?? activeRunId;
    if (!runIdToStop) return;
    setCancellingRun(true);
    try {
      await api.cancelRun(runIdToStop);
      showToast("Cancellation requested for active run.", "info");
      await refreshRunState(activeSessionId, runIdToStop);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to cancel run.");
    } finally {
      setCancellingRun(false);
    }
  };

  const handleRetryRun = async () => {
    if (!activeSessionId) return;
    await handleSendMessage({
      content: "retry",
      autonomy: activeSession?.autonomy ?? "auto",
    });
  };

  const handleRetryFailedNodes = async () => {
    if (!activeRunId || isRunning || retryingFailed) return;
    setRetryingFailed(true);
    try {
      const res = await api.retryFailedRun(activeRunId);
      setActiveRunId(res.task_run_id);
      await loadWorkspaceData(activeSessionId, res.task_run_id);
      showToast(
        `Retrying ${res.retried_nodes} node(s) while preserving ${res.preserved_nodes} completed node(s).`
      );
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to retry failed nodes."
      );
    } finally {
      setRetryingFailed(false);
    }
  };

  const handleSearchMemory = useCallback(async (q: string) => {
    try {
      const mem = await api.getMemory(q);
      setMemory(mem);
    } catch {
      // Keep client-filtered memory intact if server query fails
    }
  }, []);

  const refreshMemoryList = useCallback(async () => {
    const mem = await api.getMemory();
    setMemory(mem);
  }, []);

  const handleUpdateRecipe = async (
    recipeId: string,
    payload: {
      title?: string;
      domain?: string;
      category?: string;
      trigger_pattern?: string;
      steps?: string[];
      confidence?: number;
    }
  ) => {
    try {
      await api.updateRecipe(recipeId, payload);
      await refreshMemoryList();
      showToast("Saved workflow updated.");
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to update saved workflow."
      );
    }
  };

  const handleDeleteRecipe = async (recipeId: string) => {
    try {
      await api.deleteRecipe(recipeId);
      await refreshMemoryList();
      showToast("Saved workflow deleted.");
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to delete saved workflow."
      );
    }
  };

  const handleCreateAntipattern = async (payload: {
    domain: string;
    category?: string;
    title: string;
    avoidance_rule: string;
  }) => {
    try {
      await api.createAntipattern(payload);
      await refreshMemoryList();
      showToast("Avoidance rule saved to memory.");
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to create rule."
      );
    }
  };

  const handleUpdateAntipattern = async (
    antipatternId: string,
    payload: {
      domain?: string;
      category?: string;
      title?: string;
      avoidance_rule?: string;
    }
  ) => {
    try {
      await api.updateAntipattern(antipatternId, payload);
      await refreshMemoryList();
      showToast("Known issue rule updated.");
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to update rule."
      );
    }
  };

  const handleDeleteAntipattern = async (antipatternId: string) => {
    try {
      await api.deleteAntipattern(antipatternId);
      await refreshMemoryList();
      showToast("Known issue rule deleted.");
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to delete rule."
      );
    }
  };

  const openFileInSidebar = useCallback(
    (target: {
      path: string;
      startLine?: number;
      endLine?: number;
      edit?: boolean;
    }) => {
      setFileSidebarOpen(true);
      setRequestedSidebarFile({
        path: target.path,
        startLine: target.startLine,
        endLine: target.endLine,
        edit: target.edit,
        nonce: Date.now(),
      });
    },
    []
  );

  const handleCompactMemory = async () => {
    if (!activeSessionId) return;
    setCompactingMemory(true);
    try {
      const res = await api.compactSession(activeSessionId, true);
      setSessionMessages(res.messages);
      setMemoryStatus(res.memory_status);
      setSessionUsage(res.session_usage);
      showToast("Chat memory compacted.");
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to compact chat memory."
      );
    } finally {
      setCompactingMemory(false);
    }
  };

  const handleExportSession = async (format: "md" | "json") => {
    if (!activeSessionId) return;
    setExportOpen(false);
    try {
      const url = api.getSessionExportUrl(activeSessionId, format);
      const name = await api.downloadExport(
        url,
        `orriven-session-${activeSessionId}.${format}`
      );
      showToast(`Exported ${name}.`);
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to export session."
      );
    }
  };

  const handleExportRun = async (format: "md" | "json") => {
    if (!activeRunId) return;
    setExportOpen(false);
    try {
      const url = api.getRunExportUrl(activeRunId, format);
      const name = await api.downloadExport(
        url,
        `orriven-run-${activeRunId}.${format}`
      );
      showToast(`Exported ${name}.`);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to export run.");
    }
  };

  const runGitAction = async (fn: () => Promise<void>) => {
    setGitBusy(true);
    try {
      await fn();
      await loadWorkspaceData(activeSessionId, activeRunId);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Git operation failed.");
    } finally {
      setGitBusy(false);
    }
  };

  const handleUpdateSource = (payload: {
    source_type: SessionSourceType;
    local_path?: string;
    github_url?: string;
    github_branch?: string;
  }) =>
    runGitAction(async () => {
      if (!activeSessionId) return;
      await api.updateSession(activeSessionId, payload);
    });

  const handleSaveGitToken = (token: string) =>
    runGitAction(async () => {
      await api.setGitAuth(token);
    });

  const handleGitClone = () =>
    runGitAction(async () => {
      if (!activeSessionId) return;
      await api.cloneSessionRepo(activeSessionId);
    });

  const handleGitCheckout = (branch: string, create: boolean) =>
    runGitAction(async () => {
      if (!activeSessionId) return;
      await api.checkoutSessionBranch(activeSessionId, branch, create);
    });

  const handleGitPull = () =>
    runGitAction(async () => {
      if (!activeSessionId) return;
      await api.pullSessionRepo(activeSessionId);
    });

  const handleGitCommit = (message: string) =>
    runGitAction(async () => {
      if (!activeSessionId) return;
      await api.commitSessionRepo(activeSessionId, message);
    });

  const handleGitPush = () =>
    runGitAction(async () => {
      if (!activeSessionId) return;
      await api.pushSessionRepo(activeSessionId);
    });

  const handleRefreshGit = () =>
    runGitAction(async () => {
      if (!activeSessionId) return;
      const latest = await api.getSessionGitStatus(activeSessionId);
      setGitStatus(latest);
    });

  const handleNeuroUpdate = async (next: NeuroSignalItem) => {
    if (!activeRunId) return;
    try {
      await api.updateNeuro(activeRunId, next);
      await loadWorkspaceData(activeSessionId, activeRunId);
      showToast("Coordinator controls updated.");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed updating controls.");
    }
  };

  const handleApproveProposal = async (proposalId: string) => {
    await api.approveProposal(proposalId);
    await loadWorkspaceData(activeSessionId, activeRunId);
    showToast("Proposal approved and merged.");
  };

  const handleRejectProposal = async (proposalId: string) => {
    await api.rejectProposal(proposalId, "Changes requested via workbench");
    await loadWorkspaceData(activeSessionId, activeRunId);
    showToast("Changes requested on proposal.", "info");
  };

  const handleRevertProposal = async (proposalId: string) => {
    try {
      await api.revertProposal(proposalId, "Reverted via workbench");
      await Promise.all([
        loadWorkspaceData(activeSessionId, activeRunId),
        handleRefreshGit(),
      ]);
      showToast("Proposal patch reverted from workspace.");
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed to revert proposal patch."
      );
    }
  };

  const handlePinBlueprint = async (blueprintId: string) => {
    await api.pinAgent(blueprintId);
    await loadWorkspaceData(activeSessionId, activeRunId);
    showToast("Updated agent pin state.");
  };

  const handleRetireBlueprint = async (blueprintId: string) => {
    await api.retireAgent(blueprintId);
    await loadWorkspaceData(activeSessionId, activeRunId);
    showToast("Agent retired from active pool.", "info");
  };

  const handleFeedback = async (evalId: string, score: number) => {
    if (!activeRunId) return;
    await api.submitFeedback(activeRunId, evalId, score);
    await loadWorkspaceData(activeSessionId, activeRunId);
    showToast("Score feedback saved.");
  };

  const handleDecideReassignment = async (requestId: string, approved: boolean) => {
    await api.decideReassignment(requestId, approved);
    await loadWorkspaceData(activeSessionId, activeRunId);
    showToast(approved ? "Reassignment approved." : "Reassignment declined.", "info");
  };

  const proposals = runDetail?.proposals ?? [];
  const pendingProposalsCount = proposals.filter(
    (p) => p.status === "awaiting_review" || p.status === "pending"
  ).length;
  const pendingReassignmentsCount = (runDetail?.reassignments ?? []).filter(
    (r) => r.status === "pending"
  ).length;
  const liveNodesCount = (runDetail?.nodes ?? []).filter(
    (n) => n.status === "running"
  ).length;

  const runOptions = sessionRuns.map((r) => ({
    value: r.task_run_id,
    label: r.goal,
    description: `${r.domain} · $${r.spent_usd.toFixed(4)}`,
    dotColor: RUN_DOT_COLORS[r.status] ?? "var(--text-muted)",
  }));

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      {/* Left Studio Rail */}
      <nav
        aria-label="Primary sidebar"
        className={`flex shrink-0 flex-col border-r border-[var(--border-hairline)] bg-[var(--bg-panel)] transition-[width] duration-150 ease-out ${
          sidebarCollapsed ? "w-[58px]" : "w-[244px]"
        }`}
      >
        <div
          className={`flex h-13 shrink-0 items-center border-b border-[var(--border-hairline)] ${
            sidebarCollapsed ? "justify-center px-2" : "justify-between px-3.5"
          }`}
        >
          {!sidebarCollapsed && (
            <div className="flex min-w-0 items-center gap-2.5">
              <OrrivenMark />
              <span className="truncate text-[15px] font-semibold tracking-tight text-[var(--text-primary)]">
                Orriven
              </span>
            </div>
          )}
          <div className="flex items-center gap-1.5">
            {!sidebarCollapsed && (
              <button
                type="button"
                onClick={() => setNewSessionOpen(true)}
                aria-label="New session"
                title="New session"
                className="orr-btn-secondary h-7 px-2 text-[11px]"
              >
                <Plus className="h-3.5 w-3.5 text-[var(--accent)]" />
                <span>New</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setEditingSessionId(null);
                setSidebarCollapsed((v) => !v);
              }}
              aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="orr-btn-secondary h-7 w-7 p-0 text-[var(--text-secondary)]"
            >
              {sidebarCollapsed ? (
                <PanelLeftOpen className="h-3.5 w-3.5" />
              ) : (
                <PanelLeftClose className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
        </div>

        <div className="flex min-h-0 flex-1 flex-col border-b border-[var(--border-hairline)] py-2">
          {sidebarCollapsed ? (
            <div className="flex shrink-0 justify-center px-2 pb-1.5">
              <button
                type="button"
                onClick={() => setNewSessionOpen(true)}
                aria-label="New session"
                title="New session"
                className="orr-btn-secondary h-8 w-8 p-0"
              >
                <Plus className="h-3.5 w-3.5 text-[var(--accent)]" />
              </button>
            </div>
          ) : (
            <div className="shrink-0 px-4 pb-1.5 pt-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
              Sessions
            </div>
          )}
          <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2">
            {sessions.length === 0 ? (
              !sidebarCollapsed && (
                <div className="px-2 py-3 text-[12px] text-[var(--text-muted)]">
                  No saved sessions.
                </div>
              )
            ) : (
              sessions.map((item) => {
                const isSelected = item.session_id === activeSessionId;
                const isEditing = !sidebarCollapsed && editingSessionId === item.session_id;
                const SessionIcon =
                  item.source_type === "github"
                    ? Globe
                    : item.focus_file
                      ? FileCode2
                      : Folder;
                const fullTarget =
                  item.source_type === "github"
                    ? `${item.github_url ?? "github"} -> ${item.project_root}`
                    : item.focus_file
                      ? `${item.project_root}/${item.focus_file}`
                      : item.project_root;

                if (sidebarCollapsed) {
                  return (
                    <button
                      key={item.session_id}
                      type="button"
                      aria-label={item.title}
                      title={`${item.title} — ${fullTarget}`}
                      onClick={() => {
                        setActiveSessionId(item.session_id);
                        setActiveRunId(null);
                        setSection("overview");
                      }}
                      className={`relative mx-auto flex h-9 w-9 items-center justify-center rounded-lg border transition-colors ${
                        isSelected
                          ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-transparent text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <SessionIcon className="h-4 w-4 shrink-0" />
                      {item.is_running && (
                        <span className="absolute right-1.5 top-1.5 h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--signal-teal)]" />
                      )}
                    </button>
                  );
                }

                return (
                  <div
                    key={item.session_id}
                    className={`group flex items-center justify-between gap-1.5 rounded-lg border pr-2 text-[12px] transition-colors ${
                      isSelected
                        ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text-primary)]"
                        : "border-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {isEditing ? (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          void handleSaveRename(item.session_id);
                        }}
                        className="flex min-w-0 flex-1 items-center gap-1 py-2 pl-2.5"
                      >
                        <input
                          type="text"
                          autoFocus
                          aria-label="Session title"
                          value={renameDraft}
                          onChange={(e) => setRenameDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Escape") setEditingSessionId(null);
                          }}
                          className="orr-input min-w-0 flex-1 px-2 py-1 text-[12px]"
                        />
                        <button
                          type="submit"
                          aria-label="Confirm rename"
                          className="rounded-md p-1 text-[var(--status-ok)] hover:bg-[var(--bg-hover)]"
                        >
                          <Check className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label="Cancel rename"
                          onClick={() => setEditingSessionId(null)}
                          className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)]"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </form>
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setActiveSessionId(item.session_id);
                            setActiveRunId(null);
                            setSection("overview");
                          }}
                          className="flex min-w-0 flex-1 items-center gap-2 py-2 pl-2.5 text-left"
                        >
                          <SessionIcon
                            className={`h-3.5 w-3.5 shrink-0 ${
                              isSelected
                                ? "text-[var(--accent)]"
                                : "text-[var(--text-muted)]"
                            }`}
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <span className="truncate font-medium">
                                {item.title}
                              </span>
                              {item.is_running && (
                                <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-[var(--signal-teal)]" />
                              )}
                            </div>
                            <div
                              title={fullTarget}
                              className="mono truncate text-[10px] text-[var(--text-muted)]"
                            >
                              {item.source_type === "github"
                                ? item.github_url
                                    ?.replace("https://github.com/", "")
                                    .replace(/\.git$/, "") ?? "github"
                                : item.focus_file ??
                                  item.project_root.split(/[\\/]/).filter(Boolean).pop() ??
                                  item.project_root}
                            </div>
                          </div>
                        </button>

                        <div
                          className={`flex shrink-0 items-center gap-0.5 transition-opacity ${
                            isSelected || confirmDeleteSessionId === item.session_id
                              ? "opacity-100"
                              : "opacity-0 group-hover:opacity-100 focus-within:opacity-100"
                          }`}
                        >
                          {confirmDeleteSessionId === item.session_id ? (
                            <>
                              <button
                                type="button"
                                aria-label={`Confirm delete ${item.title}`}
                                title="Confirm delete session"
                                onClick={() => void handleDeleteSession(item.session_id)}
                                className="rounded-md bg-[var(--status-error)]/15 p-1 text-[var(--status-error)] hover:bg-[var(--status-error)]/25"
                              >
                                <Check className="h-3 w-3" />
                              </button>
                              <button
                                type="button"
                                aria-label={`Cancel delete ${item.title}`}
                                title="Cancel delete"
                                onClick={() => setConfirmDeleteSessionId(null)}
                                className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
                              >
                                <X className="h-3 w-3" />
                              </button>
                            </>
                          ) : (
                            <>
                              <button
                                type="button"
                                aria-label={`Rename ${item.title}`}
                                onClick={() => {
                                  setConfirmDeleteSessionId(null);
                                  setEditingSessionId(item.session_id);
                                  setRenameDraft(item.title);
                                }}
                                className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
                              >
                                <Pencil className="h-3 w-3" />
                              </button>
                              <button
                                type="button"
                                aria-label={`Delete ${item.title}`}
                                onClick={() => setConfirmDeleteSessionId(item.session_id)}
                                className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--status-error)]"
                              >
                                <Trash2 className="h-3 w-3" />
                              </button>
                            </>
                          )}
                        </div>
                      </>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Workspace Navigation Views */}
        <div className="shrink-0 space-y-0.5 p-2">
          {!sidebarCollapsed && (
            <div className="px-2 pb-1 pt-0.5 text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
              Views
            </div>
          )}
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = section === item.id;
            const badgeCount =
              item.id === "changes"
                ? pendingProposalsCount
                : item.id === "telemetry"
                  ? pendingReassignmentsCount
                  : item.id === "tasks"
                    ? liveNodesCount
                    : 0;
            return (
              <button
                key={item.id}
                type="button"
                aria-label={item.label}
                title={sidebarCollapsed ? item.label : undefined}
                onClick={() => setSection(item.id)}
                className={`relative flex w-full items-center rounded-lg py-2 transition-colors ${
                  sidebarCollapsed
                    ? "justify-center px-0"
                    : "gap-2.5 px-2.5 text-left text-[13px]"
                } ${
                  active
                    ? "bg-[var(--bg-hover)] font-medium text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]/60 hover:text-[var(--text-primary)]"
                }`}
              >
                {active && (
                  <motion.span
                    layoutId="orr-nav-accent"
                    className="absolute left-0 top-1.5 bottom-1.5 w-[3px] rounded-full bg-[var(--accent)]"
                  />
                )}
                <Icon
                  className={`h-4 w-4 shrink-0 ${
                    active ? "text-[var(--accent)]" : "text-[var(--text-muted)]"
                  }`}
                />
                {!sidebarCollapsed && <span className="flex-1 truncate">{item.label}</span>}
                {badgeCount > 0 &&
                  (sidebarCollapsed ? (
                    <span className="absolute right-2 top-1.5 h-1.5 w-1.5 rounded-full bg-[var(--accent)]" />
                  ) : (
                    <span className="mono rounded-full bg-[var(--accent-soft)] px-1.5 py-0 text-[10px] font-semibold text-[var(--accent)]">
                      {badgeCount}
                    </span>
                  ))}
              </button>
            );
          })}
        </div>

        {/* Studio Footer */}
        <div
          className={`shrink-0 border-t border-[var(--border-hairline)] text-[12px] text-[var(--text-secondary)] ${
            sidebarCollapsed ? "flex justify-center px-2 py-3" : "px-4 py-3"
          }`}
          title={
            sidebarCollapsed
              ? `${runDetail?.run.status ?? "idle"} · ${health?.configured_providers.length ?? 0} provider(s) ready`
              : undefined
          }
        >
          {sidebarCollapsed ? (
            <OrrivenMark />
          ) : (
            <>
              <StatusIndicator status={runDetail?.run.status ?? "idle"} />
              <div className="mono tabular mt-1 flex items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
                <span className="truncate">
                  {runDetail
                    ? `${runDetail.instances.length} agents · ${runDetail.run.total_tokens} tok`
                    : health
                      ? `${health.configured_providers.length || 0} provider(s) ready`
                      : "Connecting"}
                </span>
                {health && health.configured_providers.length === 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      setWizardAutoOpened(false);
                      setWizardOpen(true);
                    }}
                    className="shrink-0 font-sans text-[11px] font-medium text-[var(--accent)] hover:underline"
                  >
                    Setup
                  </button>
                )}
              </div>
            </>
          )}
        </div>
      </nav>

      {/* Main Studio Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Command Header */}
        <header className="flex h-13 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4">
          <div className="flex min-w-0 items-center gap-3">
            <h1 className="truncate text-[14px] font-semibold tracking-tight text-[var(--text-primary)]">
              {section === "simulation"
                ? "Simulation Lab"
                : activeSession
                  ? activeSession.title
                  : "Orriven Workspace"}
            </h1>

            {section !== "simulation" && sessionRuns.length > 0 && (
              <SelectMenu
                ariaLabel="Session task run"
                value={activeRunId ?? ""}
                options={runOptions}
                prefixIcon={<History className="h-3.5 w-3.5" />}
                onChange={(nextId) => {
                  setActiveRunId(nextId);
                  void loadWorkspaceData(activeSessionId, nextId);
                }}
                triggerClassName="max-w-[260px]"
                menuWidthClass="min-w-[280px]"
              />
            )}

            {section !== "simulation" && runDetail && (
              <span className="mono tabular hidden rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-0.5 text-[11px] text-[var(--text-secondary)] sm:inline-block">
                ${runDetail.run.spent_usd.toFixed(4)} / ${runDetail.run.budget_usd.toFixed(2)}
              </span>
            )}

            {section !== "simulation" && isRunning && activeRunId && (
              <button
                type="button"
                disabled={cancellingRun}
                onClick={() => void handleCancelRun()}
                aria-label="Stop active run"
                className="orr-btn-secondary h-7 gap-1 px-2 text-[11px] text-[var(--status-error)]"
              >
                <Square className="h-2.5 w-2.5 fill-current" />
                <span>{cancellingRun ? "Stopping" : "Stop"}</span>
              </button>
            )}

            {summarizeBrowserState(browserState).hasLockedWindows && (
              <button
                type="button"
                disabled={browserBusy}
                onClick={() => void handleUnlockAllBrowserWindows()}
                aria-label="Unlock all Orriven browser windows"
                className="orr-btn-secondary h-7 gap-1 border-amber-400/40 bg-amber-500/10 px-2 text-[11px] text-amber-300 hover:bg-amber-500/20"
              >
                <Unlock className="h-3 w-3" />
                <span>
                  Unlock Windows ({summarizeBrowserState(browserState).lockedCount})
                </span>
              </button>
            )}

            {!isRunning &&
              (activeRun?.status === "failed" || activeRun?.status === "cancelled") && (
                <button
                  type="button"
                  onClick={() => void handleRetryRun()}
                  aria-label="Retry failed run"
                  className="orr-btn-secondary h-7 gap-1 px-2 text-[11px] text-[var(--accent)]"
                >
                  <RotateCcw className="h-3 w-3" />
                  <span>Retry</span>
                </button>
              )}

            {otherRunningSessions.length > 0 && (
              <div className="relative">
                <button
                  type="button"
                  aria-label="Active background runs"
                  onClick={() => setBgRunsOpen((v) => !v)}
                  className="orr-btn-secondary h-7 gap-1.5 border-[var(--signal-teal)]/40 bg-[var(--signal-teal)]/10 px-2 text-[11px] text-[var(--signal-teal)]"
                >
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--signal-teal)]" />
                  <span className="mono tabular">
                    {otherRunningSessions.length} bg running
                  </span>
                </button>
                {bgRunsOpen && (
                  <div className="orr-surface absolute left-0 top-9 z-40 min-w-[240px] border border-[var(--border-strong)] p-1.5 shadow-xl">
                    <div className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                      Background Sessions Running
                    </div>
                    <div className="space-y-0.5">
                      {otherRunningSessions.map((ses) => (
                        <button
                          key={ses.session_id}
                          type="button"
                          onClick={() => {
                            setBgRunsOpen(false);
                            setActiveSessionId(ses.session_id);
                            setActiveRunId(null);
                            setSection("overview");
                            void loadWorkspaceData(ses.session_id, null);
                          }}
                          className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-[12px] text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                        >
                          <span className="flex min-w-0 items-center gap-1.5">
                            <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-[var(--signal-teal)]" />
                            <span className="truncate font-medium">{ses.title}</span>
                          </span>
                          <span className="mono shrink-0 text-[10px] text-[var(--text-muted)]">
                            switch
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            {section === "overview" && chatCollapsed && (
              <button
                type="button"
                onClick={() => setChatCollapsed(false)}
                aria-label="Show chat panel"
                className="orr-btn-secondary h-7 gap-1 px-2 text-[11px]"
              >
                <MessageSquare className="h-3 w-3 text-[var(--accent)]" />
                <span>Chat</span>
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            {section !== "simulation" && (
              <>
                <SessionSourceBar
                  session={activeSession}
                  defaultProjectRoot={health?.default_project_root ?? ""}
                  gitStatus={gitStatus}
                  gitAuth={gitAuth}
                  busy={gitBusy}
                  onUpdateSource={handleUpdateSource}
                  onSaveGitToken={handleSaveGitToken}
                  onGitClone={handleGitClone}
                  onGitCheckout={handleGitCheckout}
                  onGitPull={handleGitPull}
                  onGitCommit={handleGitCommit}
                  onGitPush={handleGitPush}
                  onRefreshGit={handleRefreshGit}
                  onInspectChanges={(opts) => {
                    setChangesRequest(opts);
                    setSection("changes");
                  }}
                />

                <button
                  type="button"
                  aria-label={fileSidebarOpen ? "Hide workspace files" : "Show workspace files"}
                  title={fileSidebarOpen ? "Hide workspace files" : "Show workspace files"}
                  onClick={() => setFileSidebarOpen((v) => !v)}
                  className={`orr-btn-secondary h-8 gap-1.5 px-2.5 text-[11.5px] ${
                    fileSidebarOpen
                      ? "border-[var(--signal-teal)]/45 text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)]"
                  }`}
                >
                  <FolderTree className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
                  <span className="hidden sm:inline">Files</span>
                </button>
              </>
            )}

            {section !== "simulation" && activeSessionId && (
              <div className="relative">
                <button
                  type="button"
                  aria-label="Export session or run"
                  title="Export report or JSON bundle"
                  onClick={() => setExportOpen((v) => !v)}
                  className="orr-btn-secondary hidden h-8 gap-1 px-2 text-[11px] text-[var(--text-secondary)] sm:inline-flex"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>Export</span>
                </button>
                {exportOpen && (
                  <div className="orr-surface absolute right-0 top-9 z-40 min-w-[210px] border border-[var(--border-strong)] p-1.5 shadow-xl">
                    <div className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                      Export Bundle
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleExportSession("md")}
                      className="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-[12px] text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                    >
                      <span>Session Report</span>
                      <span className="mono text-[10px] text-[var(--text-muted)]">.md</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleExportSession("json")}
                      className="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-[12px] text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                    >
                      <span>Session Trace</span>
                      <span className="mono text-[10px] text-[var(--text-muted)]">.json</span>
                    </button>
                    {activeRunId && (
                      <>
                        <div className="my-1 border-t border-[var(--border-hairline)]" />
                        <button
                          type="button"
                          onClick={() => void handleExportRun("md")}
                          className="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-[12px] text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                        >
                          <span>Active Run Report</span>
                          <span className="mono text-[10px] text-[var(--text-muted)]">.md</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleExportRun("json")}
                          className="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-[12px] text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                        >
                          <span>Active Run Trace</span>
                          <span className="mono text-[10px] text-[var(--text-muted)]">.json</span>
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>
            )}

            <button
              type="button"
              aria-label="Open command palette"
              title="Command palette (Ctrl+K)"
              onClick={() => setPaletteOpen(true)}
              className="orr-btn-secondary hidden h-8 gap-1 px-2 text-[11px] text-[var(--text-secondary)] sm:inline-flex"
            >
              <Command className="h-3 w-3" />
              <span className="mono">Ctrl+K</span>
            </button>

            <button
              type="button"
              aria-label="Toggle color theme"
              onClick={() => setThemeMode((m) => (m === "dark" ? "light" : "dark"))}
              className="orr-btn-secondary h-8 w-8 p-0 text-[var(--text-primary)]"
            >
              {themeMode === "dark" ? (
                <Sun className="h-3.5 w-3.5" />
              ) : (
                <Moon className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
        </header>

        {toast && (
          <div
            role="status"
            className="flex items-center justify-between border-b border-[var(--signal-teal)]/30 bg-[var(--signal-teal-soft)] px-4 py-1.5 text-[12px] text-[var(--signal-teal)]"
          >
            <span>{toast.text}</span>
            <button
              type="button"
              onClick={() => setToast(null)}
              className="rounded p-0.5 hover:bg-[var(--bg-hover)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {errorBanner && (
          <div className="flex items-center justify-between border-b border-[var(--status-error)]/30 bg-[var(--status-error)]/10 px-4 py-2 text-[12px] text-[var(--status-error)]">
            <span>{errorBanner}</span>
            <button
              type="button"
              onClick={() => setErrorBanner(null)}
              className="rounded p-0.5 hover:bg-[var(--bg-hover)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          {/* Responsive Resizable Chat & Steering Column in Overview */}
          {section === "overview" && !chatCollapsed && (
            <>
              <div
                style={{ "--orr-chat-w": `${chatWidth}px` } as CSSProperties}
                className="h-[46vh] w-full shrink-0 md:h-full md:w-[var(--orr-chat-w)]"
              >
                <SessionChatPanel
                  session={activeSession}
                  messages={
                    activeSessionId
                      ? [
                          ...sessionMessages,
                          ...(pendingBySession[activeSessionId] ?? []),
                        ]
                      : []
                  }
                  activeRun={activeRun}
                  runDetail={runDetail}
                  recentRunEvents={runDetail?.events ?? []}
                  liveTurn={
                    activeSessionId
                      ? (liveTurnBySession[activeSessionId] ?? null)
                      : null
                  }
                  turnStepsByMsgId={turnStepsByMsgId}
                  isRunning={isRunning}
                  sessionUsage={sessionUsage}
                  memoryStatus={memoryStatus}
                  compacting={compactingMemory}
                  cancellingRun={cancellingRun}
                  onCompactMemory={handleCompactMemory}
                  onSelectAgent={setSelectedId}
                  onCancelRun={handleCancelRun}
                  onRetryRun={handleRetryRun}
                  onAbortTurn={handleAbortLiveTurn}
                  onCollapseChat={() => setChatCollapsed(true)}
                  onOpenSidebarFile={openFileInSidebar}
                  onSendMessage={handleSendMessage}
                />
              </div>
              <div
                role="separator"
                aria-orientation="vertical"
                aria-label="Resize chat panel"
                onMouseDown={(e) => {
                  e.preventDefault();
                  const startX = e.clientX;
                  const startWidth = chatWidth;
                  const onMove = (moveEvt: MouseEvent) => {
                    const next = Math.min(
                      680,
                      Math.max(320, startWidth + (moveEvt.clientX - startX))
                    );
                    setChatWidth(next);
                  };
                  const onUp = () => {
                    window.removeEventListener("mousemove", onMove);
                    window.removeEventListener("mouseup", onUp);
                  };
                  window.addEventListener("mousemove", onMove);
                  window.addEventListener("mouseup", onUp);
                }}
                className="hidden w-1 shrink-0 cursor-col-resize bg-transparent transition-colors hover:bg-[var(--accent)]/40 md:block"
              />
            </>
          )}

          <main className="flex min-w-0 flex-1 flex-col">
            <div className="orr-canvas-atmosphere relative min-h-0 flex-1">
              {/* Floating Canvas Controls (Overview only) */}
              {section === "overview" && (
                <div className="absolute right-3 top-3 z-20 flex items-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-panel)]/85 p-1 backdrop-blur-md">
                  <div className="flex rounded-lg bg-[var(--bg-canvas)] p-0.5">
                    <button
                      type="button"
                      onClick={() => setShow3D(true)}
                      className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                        show3D
                          ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
                          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      3D View
                    </button>
                    <button
                      type="button"
                      onClick={() => setShow3D(false)}
                      className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                        !show3D
                          ? "bg-[var(--bg-elevated)] text-[var(--text-primary)] shadow-xs"
                          : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      2D Table
                    </button>
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowLabels((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  >
                    {showLabels ? (
                      <EyeOff className="h-3.5 w-3.5" />
                    ) : (
                      <Eye className="h-3.5 w-3.5" />
                    )}
                    <span>{showLabels ? "Hide labels" : "Show labels"}</span>
                  </button>
                </div>
              )}

              {/* Keep 3D WebGL scene mounted to avoid React 19 Drei Html unmount crashes */}
              <div
                className={
                  section === "overview" && show3D ? "h-full w-full" : "hidden"
                }
              >
                <CollectiveScene
                  groups={runDetail?.groups ?? []}
                  instances={runDetail?.instances ?? []}
                  nodes={runDetail?.nodes ?? []}
                  messages={runDetail?.messages ?? []}
                  cognitions={runDetail?.cognitive_states ?? []}
                  blueprints={blueprints}
                  events={runDetail?.events ?? []}
                  evaluations={runDetail?.evaluations ?? []}
                  selectedId={selectedId}
                  showLabels={showLabels}
                  themeMode={themeMode}
                  onSelect={setSelectedId}
                />
              </div>

              {section === "simulation" && (
                <SimulationStudio
                  themeMode={themeMode}
                  showLabels={showLabels}
                />
              )}

              {section === "overview" && !show3D && (
                <AgentsTable
                  agents={blueprints}
                  instances={runDetail?.instances ?? []}
                  groups={runDetail?.groups ?? []}
                  cognitions={runDetail?.cognitive_states ?? []}
                  nodes={runDetail?.nodes ?? []}
                  onSelectAgent={setSelectedId}
                />
              )}

              {section === "tasks" && (
                <TasksTable
                  tasks={runDetail?.nodes ?? []}
                  groups={runDetail?.groups ?? []}
                  instances={runDetail?.instances ?? []}
                  onSelectAgent={setSelectedId}
                  onRetryFailedNodes={() => void handleRetryFailedNodes()}
                  retryingFailed={retryingFailed}
                />
              )}

              {section === "agents" && (
                <AgentsTable
                  agents={blueprints}
                  instances={runDetail?.instances ?? []}
                  groups={runDetail?.groups ?? []}
                  cognitions={runDetail?.cognitive_states ?? []}
                  nodes={runDetail?.nodes ?? []}
                  onSelectAgent={setSelectedId}
                />
              )}

              {section === "changes" && (
                <GitChangesView
                  sessionId={activeSessionId}
                  gitStatus={gitStatus}
                  proposals={proposals}
                  selectedProposalId={selectedProposalId}
                  onSelectProposalId={setSelectedProposalId}
                  onApproveProposal={handleApproveProposal}
                  onRejectProposal={handleRejectProposal}
                  onRevertProposal={handleRevertProposal}
                  onRefreshGit={handleRefreshGit}
                  themeMode={themeMode}
                  requestedTab={changesRequest?.tab ?? null}
                  requestedFile={changesRequest?.filePath ?? null}
                  requestedCommitSha={changesRequest?.commitSha ?? null}
                  onClearRequest={() => setChangesRequest(null)}
                />
              )}

              {section === "memory" && (
                <MemoryTable
                  memory={memory}
                  onSearchMemory={handleSearchMemory}
                  onUpdateRecipe={handleUpdateRecipe}
                  onDeleteRecipe={handleDeleteRecipe}
                  onCreateAntipattern={handleCreateAntipattern}
                  onUpdateAntipattern={handleUpdateAntipattern}
                  onDeleteAntipattern={handleDeleteAntipattern}
                />
              )}

              {section === "skills" && (
                <SkillsView sessionId={activeSessionId} onToast={showToast} />
              )}

              {section === "telemetry" && (
                <ControlsView
                  signal={runDetail?.neuro_signal ?? DEFAULT_NEURO}
                  groupSignals={runDetail?.group_signals}
                  instanceSignals={runDetail?.instance_signals}
                  groups={runDetail?.groups ?? []}
                  instances={runDetail?.instances ?? []}
                  evaluations={runDetail?.evaluations ?? []}
                  reassignments={runDetail?.reassignments ?? []}
                  hasActiveRun={Boolean(activeRunId)}
                  onUpdate={handleNeuroUpdate}
                  onFeedback={handleFeedback}
                  onDecideReassignment={handleDecideReassignment}
                />
              )}

              {section === "metrics" && (
                <MetricsBenchmarkView
                  themeMode={themeMode}
                  liveKey={`${sessionUsage?.requests ?? 0}:${sessionUsage?.total_tokens ?? 0}:${runDetail?.events.length ?? 0}:${runDetail?.run.total_tokens ?? 0}:${activeRunId ?? ""}`}
                />
              )}

              {section === "settings" && (
                <SettingsView
                  activeProjectRoot={
                    gitStatus?.repo_root ?? activeSession?.project_root ?? null
                  }
                  onSettingsSaved={() => {
                    void loadWorkspaceData(activeSessionId, activeRunId);
                  }}
                  onOpenSetupWizard={() => {
                    setWizardAutoOpened(false);
                    setWizardOpen(true);
                  }}
                />
              )}
            </div>

            {/* Bottom Observatory Diagnostics Dock (hidden in full-bleed Simulation, Settings & Metrics workspaces) */}
            {section !== "settings" && section !== "metrics" && section !== "simulation" && (
              <section
                className={`flex shrink-0 flex-col border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] transition-[height] duration-150 ${
                  bottomOpen ? "h-[205px]" : "h-9"
                }`}
              >
                <Tabs.Root defaultValue="logs" className="flex h-full flex-col">
                  <div className="flex h-9 shrink-0 items-center justify-between border-b border-[var(--border-hairline)] px-4">
                    <Tabs.List className="flex h-full items-center gap-1">
                      <Tabs.Trigger
                        value="logs"
                        onClick={() => !bottomOpen && setBottomOpen(true)}
                        className="h-full border-b-2 border-transparent px-3 text-[12px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
                      >
                        Activity Logs
                      </Tabs.Trigger>
                      <Tabs.Trigger
                        value="messages"
                        onClick={() => !bottomOpen && setBottomOpen(true)}
                        className="h-full border-b-2 border-transparent px-3 text-[12px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
                      >
                        Messages
                      </Tabs.Trigger>
                      <Tabs.Trigger
                        value="charts"
                        onClick={() => !bottomOpen && setBottomOpen(true)}
                        className="h-full border-b-2 border-transparent px-3 text-[12px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
                      >
                        Telemetry
                      </Tabs.Trigger>
                      <Tabs.Trigger
                        value="browser"
                        onClick={() => {
                          if (!bottomOpen) setBottomOpen(true);
                          void refreshBrowserState();
                        }}
                        className="flex h-full items-center gap-1.5 border-b-2 border-transparent px-3 text-[12px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
                      >
                        <span>Browser Windows</span>
                        {(() => {
                          const bSum = summarizeBrowserState(browserState);
                          if (bSum.windowCount === 0) return null;
                          return (
                            <span
                              className={`mono rounded-full px-1.5 py-0 text-[10px] ${
                                bSum.hasLockedWindows
                                  ? "bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                                  : "bg-[var(--bg-canvas)] text-[var(--text-secondary)]"
                              }`}
                            >
                              {bSum.windowCount}
                              {bSum.hasLockedWindows ? " locked" : ""}
                            </span>
                          );
                        })()}
                      </Tabs.Trigger>
                    </Tabs.List>

                    <button
                      type="button"
                      aria-label={
                        bottomOpen ? "Minimize diagnostics" : "Expand diagnostics"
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
                      <Tabs.Content value="logs" className="min-h-0 flex-1">
                        <LogStream
                          events={runDetail?.events ?? []}
                          instances={runDetail?.instances ?? []}
                          blueprints={blueprints}
                          groups={runDetail?.groups ?? []}
                        />
                      </Tabs.Content>

                      <Tabs.Content
                        value="messages"
                        className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)]/60 overflow-auto bg-[var(--bg-canvas)]"
                      >
                        {(runDetail?.messages ?? []).length === 0 ? (
                          <div className="flex h-full items-center justify-center text-[12px] text-[var(--text-muted)]">
                            No inter-agent messages recorded yet.
                          </div>
                        ) : (
                          (runDetail?.messages ?? []).map((msg) => {
                            const route = describeMessageTarget(
                              msg,
                              runDetail?.instances ?? [],
                              blueprints,
                              runDetail?.groups ?? []
                            );
                            const scopeClass =
                              route.scope === "general"
                                ? "border-[var(--signal-teal)]/35 bg-[var(--signal-teal-soft)] text-[var(--signal-teal)]"
                                : route.scope === "direct"
                                  ? "border-[var(--accent)]/35 bg-[var(--accent-soft)] text-[var(--accent)]"
                                  : "border-[var(--border-subtle)] bg-[var(--bg-panel)] text-[var(--text-secondary)]";
                            const recipientClass =
                              route.scope === "general"
                                ? "text-[var(--signal-teal)]"
                                : route.scope === "direct"
                                  ? "text-[var(--accent)]"
                                  : "text-[var(--text-secondary)]";
                            return (
                              <div
                                key={msg.message_id}
                                data-testid="inter-agent-message-row"
                                title={msg.body || msg.summary}
                                className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-2 text-[12px] hover:bg-[var(--bg-hover)]"
                              >
                                <span className="mono tabular w-16 shrink-0 text-[11px] text-[var(--text-muted)]">
                                  {msg.timestamp.slice(11, 19)}
                                </span>
                                <span
                                  className={`mono shrink-0 rounded border px-1.5 py-0.25 text-[9.5px] font-medium uppercase tracking-wide ${scopeClass}`}
                                >
                                  {route.scopeLabel}
                                </span>
                                <span className="flex min-w-[160px] shrink-0 items-center gap-1.5 text-[12px]">
                                  <span className="font-semibold text-[var(--text-primary)]">
                                    {route.senderName}
                                  </span>
                                  <span className="text-[var(--text-muted)]">→</span>
                                  <span className={`font-medium ${recipientClass}`}>
                                    {route.recipientName}
                                  </span>
                                </span>
                                <span className="mono shrink-0 rounded border border-[var(--border-hairline)] bg-[var(--bg-panel)]/70 px-1.5 py-0.25 text-[9.5px] text-[var(--text-muted)]">
                                  {msg.kind.replaceAll("_", " ")}
                                </span>
                                <span className="min-w-0 flex-1 text-[var(--text-primary)]">
                                  {msg.summary}
                                </span>
                              </div>
                            );
                          })
                        )}
                      </Tabs.Content>

                      <Tabs.Content value="charts" className="min-h-0 flex-1 p-2">
                        <TelemetryCharts evaluations={runDetail?.evaluations ?? []} />
                      </Tabs.Content>

                      <Tabs.Content value="browser" className="min-h-0 flex-1">
                        <BrowserWindowsTab
                          state={browserState}
                          busy={browserBusy}
                          onRefresh={() => void refreshBrowserState()}
                          onToggleLock={(wid, next) => void handleToggleBrowserLock(wid, next)}
                          onUnlockAll={() => void handleUnlockAllBrowserWindows()}
                          onTileWindows={() => void handleTileBrowserWindows()}
                          onFocusWindow={(wid) => void handleFocusBrowserWindow(wid)}
                          onCloseWindow={(wid) => void handleCloseBrowserWindow(wid)}
                        />
                      </Tabs.Content>
                    </>
                  )}
                </Tabs.Root>
              </section>
            )}
          </main>

          {section !== "simulation" && (
            <>
              <ProjectFilesSidebar
                sessionId={activeSessionId}
                projectRoot={activeSession?.project_root ?? health?.default_project_root ?? null}
                open={fileSidebarOpen}
                width={fileSidebarWidth}
                refreshKey={`${activeRun?.status ?? ""}:${proposals.length}:${gitStatus?.file_changes.length ?? 0}`}
                themeMode={themeMode}
                requestedFile={requestedSidebarFile}
                onToggleOpen={() => setFileSidebarOpen((v) => !v)}
                onResizeWidth={setFileSidebarWidth}
                onFileSaved={(relPath) => {
                  showToast(`Saved ${relPath}.`);
                  void handleRefreshGit();
                }}
              />

              <InspectorDrawer
                selectedId={selectedId}
                instances={runDetail?.instances ?? []}
                blueprints={blueprints}
                cognitions={runDetail?.cognitive_states ?? []}
                messages={runDetail?.messages ?? []}
                groups={runDetail?.groups ?? []}
                nodes={runDetail?.nodes ?? []}
                evaluations={runDetail?.evaluations ?? []}
                proposals={proposals}
                events={runDetail?.events ?? []}
                folderGrants={runDetail?.folder_grants ?? []}
                onPinBlueprint={handlePinBlueprint}
                onRetireBlueprint={handleRetireBlueprint}
                onClose={() => setSelectedId(null)}
              />
            </>
          )}
        </div>
      </div>

      <NewSessionModal
        open={newSessionOpen}
        defaultProjectRoot={health?.default_project_root ?? ""}
        gitAuth={gitAuth}
        busy={newSessionBusy || gitBusy}
        onClose={() => setNewSessionOpen(false)}
        onCreate={handleCreateSession}
        onSaveGitToken={handleSaveGitToken}
      />

      <SetupWizard
        open={wizardOpen}
        autoOpened={wizardAutoOpened}
        onCompleted={async () => {
          wizardHandledRef.current = true;
          setWizardOpen(false);
          await loadWorkspaceData(activeSessionId, activeRunId);
        }}
        onDismiss={() => setWizardOpen(false)}
      />

      <CommandPalette
        open={paletteOpen}
        sessionId={activeSessionId}
        navItems={NAV_ITEMS}
        sessions={sessions}
        themeMode={themeMode}
        show3D={show3D}
        showLabels={showLabels}
        fileSidebarOpen={fileSidebarOpen}
        isRunning={isRunning}
        canRetryFailed={
          !isRunning &&
          Boolean(runDetail?.nodes.some((n) => n.status === "failed"))
        }
        canCompactMemory={
          Boolean(memoryStatus && memoryStatus.message_count >= 3 && !isRunning)
        }
        hasActiveSession={Boolean(activeSessionId)}
        hasActiveRun={Boolean(activeRunId)}
        onClose={() => setPaletteOpen(false)}
        onSelectNav={(id) => setSection(id)}
        onSwitchSession={(id) => {
          setActiveSessionId(id);
          setActiveRunId(null);
          setSection("overview");
          void loadWorkspaceData(id, null);
        }}
        onOpenFile={(filePath) => openFileInSidebar({ path: filePath })}
        onCreateSession={() => setNewSessionOpen(true)}
        onToggleTheme={() => setThemeMode((m) => (m === "dark" ? "light" : "dark"))}
        onToggleShow3D={() => setShow3D((v) => !v)}
        onToggleLabels={() => setShowLabels((v) => !v)}
        onToggleFiles={() => setFileSidebarOpen((v) => !v)}
        onCompactMemory={() => void handleCompactMemory()}
        onCancelRun={() => void handleCancelRun()}
        onRetryFailed={() => void handleRetryFailedNodes()}
        onExportSessionMd={() => void handleExportSession("md")}
        onExportSessionJson={() => void handleExportSession("json")}
        onExportRunMd={() => void handleExportRun("md")}
      />
    </div>
  );
}
