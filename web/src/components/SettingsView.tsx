import {
  Check,
  ChevronDown,
  Cpu,
  Eye,
  EyeOff,
  KeyRound,
  Plug,
  Plus,
  RefreshCw,
  Rocket,
  Search,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { type ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type {
  CoordinatorSettingsInfo,
  DiscoveredModelItem,
  DiscoveredProviderStatus,
  MCPListPayload,
  ProviderSpecItem,
  SandboxSettingsInfo,
  SettingsPayload,
} from "../types/orriven";
import { SelectMenu } from "./ui/SelectMenu";
import {
  PERMISSION_TOGGLES,
  buildModelSelectOptions,
} from "./ui/modelOptions";

type SettingsTab =
  | "providers"
  | "keys"
  | "permissions"
  | "coordinator"
  | "mcp";

const NAV_GROUPS: {
  heading: string;
  items: { id: SettingsTab; label: string; icon: typeof Cpu }[];
}[] = [
  {
    heading: "Model Routing",
    items: [
      { id: "providers", label: "Providers & Models", icon: Cpu },
      { id: "keys", label: "API Keys", icon: KeyRound },
    ],
  },
  {
    heading: "Workspace & Safety",
    items: [
      { id: "permissions", label: "Permissions & Sandbox", icon: ShieldCheck },
      { id: "coordinator", label: "Coordinator & Budgets", icon: SlidersHorizontal },
    ],
  },
  {
    heading: "Ecosystem",
    items: [{ id: "mcp", label: "MCP Integrations", icon: Plug }],
  },
];

const COORDINATOR_NUMERIC_FIELDS: {
  key: Exclude<keyof CoordinatorSettingsInfo, "autonomy">;
  label: string;
  hint: string;
  min: number;
  max?: number;
  step: number;
}[] = [
  {
    key: "default_budget_usd",
    label: "Default Run Budget (USD)",
    hint: "Soft spending ceiling per orchestration run.",
    min: 0,
    step: 0.5,
  },
  {
    key: "exploration_rate",
    label: "Exploration Rate",
    hint: "Experimental agent sampling ratio (0.0 - 1.0).",
    min: 0,
    max: 1,
    step: 0.05,
  },
  {
    key: "max_comms_hops",
    label: "Max Agent Comms Hops",
    hint: "Maximum peer relay depth per cognitive wave.",
    min: 1,
    step: 1,
  },
  {
    key: "max_total_nodes",
    label: "Max DAG Nodes",
    hint: "Upper limit on decomposed subtasks per run.",
    min: 1,
    step: 1,
  },
  {
    key: "max_replan_cycles",
    label: "Max Replan Cycles",
    hint: "Maximum executive replanning rounds before halting.",
    min: 0,
    step: 1,
  },
];

const FIELD_CLASS = "orr-input h-9 w-full px-3 text-[12.5px]";

function parseKeyValueLines(raw: string): Record<string, string> {
  const result: Record<string, string> = {};
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const eqIndex = trimmed.indexOf("=");
    if (eqIndex <= 0) continue;
    const key = trimmed.slice(0, eqIndex).trim();
    const val = trimmed.slice(eqIndex + 1).trim();
    if (key) result[key] = val;
  }
  return result;
}

function PaneHeader({
  title,
  subtitle,
  right,
}: {
  title: string;
  subtitle: string;
  right?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-hairline)] px-6 py-4">
      <div className="min-w-0">
        <h3 className="text-[15px] font-semibold tracking-tight text-[var(--text-primary)]">
          {title}
        </h3>
        <p className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
          {subtitle}
        </p>
      </div>
      {right}
    </div>
  );
}

function SettingRow({
  label,
  description,
  meta,
  children,
}: {
  label: string;
  description?: string;
  meta?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="grid grid-cols-1 gap-3 px-6 py-4 @xl:grid-cols-[200px_minmax(0,1fr)] @xl:items-start @xl:gap-6">
      <div className="pt-0.5">
        <div className="text-[13px] font-medium text-[var(--text-primary)]">
          {label}
        </div>
        {meta && <div className="mt-0.5">{meta}</div>}
        {description && (
          <p className="mt-1 text-[11.5px] leading-relaxed text-[var(--text-secondary)]">
            {description}
          </p>
        )}
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

function SwitchRow({
  label,
  description,
  checked,
  disabled = false,
  onChange,
}: {
  label: string;
  description: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-6 px-6 py-3.5">
      <div className="min-w-0">
        <div className="text-[13px] font-medium text-[var(--text-primary)]">
          {label}
        </div>
        <p className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
          {description}
        </p>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors ${
          checked
            ? "border-[var(--accent)] bg-[var(--accent)]"
            : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
        } ${disabled ? "cursor-not-allowed opacity-45" : "cursor-pointer"}`}
      >
        <span
          className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform ${
            checked ? "translate-x-[18px]" : "translate-x-[2px]"
          }`}
        />
      </button>
    </div>
  );
}

interface SettingsViewProps {
  activeProjectRoot: string | null;
  onSettingsSaved?: () => void;
  onOpenSetupWizard?: () => void;
}

export function SettingsView({
  activeProjectRoot,
  onSettingsSaved,
  onOpenSetupWizard,
}: SettingsViewProps) {
  const [tab, setTab] = useState<SettingsTab>("providers");
  const [settings, setSettings] = useState<SettingsPayload | null>(null);
  const [mcpData, setMcpData] = useState<MCPListPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<{
    kind: "ok" | "error";
    text: string;
  } | null>(null);

  // Providers state
  const [selectedProviderId, setSelectedProviderId] = useState("");
  const [providerApiKey, setProviderApiKey] = useState("");
  const [showProviderKey, setShowProviderKey] = useState(false);
  const [providerApiBase, setProviderApiBase] = useState("");
  const [providerApiVersion, setProviderApiVersion] = useState("");
  const [architectModel, setArchitectModel] = useState("");
  const [specialistModel, setSpecialistModel] = useState("");
  const [fastModel, setFastModel] = useState("");
  const [embeddingModel, setEmbeddingModel] = useState("");
  const [discoveredModels, setDiscoveredModels] = useState<
    DiscoveredModelItem[]
  >([]);
  const [modelProviders, setModelProviders] = useState<
    DiscoveredProviderStatus[]
  >([]);
  const [modelsLoading, setModelsLoading] = useState(false);

  // API Keys vault state
  const [keyFilter, setKeyFilter] = useState("");
  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({});
  const [revealedKeys, setRevealedKeys] = useState<Record<string, boolean>>({});

  // Permissions & Coordinator drafts
  const [sandboxDraft, setSandboxDraft] = useState<SandboxSettingsInfo | null>(
    null
  );
  const [coordDraft, setCoordDraft] = useState<CoordinatorSettingsInfo | null>(
    null
  );
  const [llmTimeoutDraft, setLlmTimeoutDraft] = useState<number>(120);
  const [crossTierFailoverDraft, setCrossTierFailoverDraft] = useState(false);
  const [showTierAdvanced, setShowTierAdvanced] = useState(false);
  const [tierTuning, setTierTuning] = useState<{
    architect: { temperature: number; max_tokens: number };
    specialist: { temperature: number; max_tokens: number };
    fast_worker: { temperature: number; max_tokens: number };
  }>({
    architect: { temperature: 0.2, max_tokens: 8192 },
    specialist: { temperature: 0.25, max_tokens: 8192 },
    fast_worker: { temperature: 0.1, max_tokens: 2048 },
  });

  // MCP add form state
  const [mcpMode, setMcpMode] = useState<"preset" | "custom">("preset");
  const [mcpScope, setMcpScope] = useState<"global" | "project">("global");
  const [selectedPresetId, setSelectedPresetId] = useState("");
  const [mcpServerName, setMcpServerName] = useState("");
  const [mcpTransport, setMcpTransport] = useState<
    "stdio" | "streamable_http" | "sse"
  >("stdio");
  const [mcpCommand, setMcpCommand] = useState("");
  const [mcpArgsText, setMcpArgsText] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpEnvText, setMcpEnvText] = useState("");
  const [mcpHeadersText, setMcpHeadersText] = useState("");

  const syncFormDrafts = useCallback((payload: SettingsPayload) => {
    setSandboxDraft(payload.sandbox);
    setCoordDraft(payload.coordinator);
    setLlmTimeoutDraft(payload.llm.request_timeout_s);
    setCrossTierFailoverDraft(Boolean(payload.llm.cross_tier_failover));
    setArchitectModel(payload.llm.architect.model);
    setSpecialistModel(payload.llm.specialist.model);
    setFastModel(payload.llm.fast_worker.model);
    setEmbeddingModel(payload.llm.embedding_model);
    setProviderApiBase(payload.llm.architect.api_base ?? "");
    setProviderApiVersion(payload.llm.architect.api_version ?? "");
    setTierTuning({
      architect: {
        temperature: payload.llm.architect.temperature,
        max_tokens: payload.llm.architect.max_tokens,
      },
      specialist: {
        temperature: payload.llm.specialist.temperature,
        max_tokens: payload.llm.specialist.max_tokens,
      },
      fast_worker: {
        temperature: payload.llm.fast_worker.temperature,
        max_tokens: payload.llm.fast_worker.max_tokens,
      },
    });

    setSelectedProviderId((prev) => {
      if (prev && payload.providers.some((p) => p.id === prev)) return prev;
      const archModel = payload.llm.architect.model;
      const prefix = archModel.includes("/") ? archModel.split("/")[0] : "";
      const matched =
        payload.providers.find((p) => p.id === prefix) ??
        payload.providers.find((p) => p.configured) ??
        payload.providers[0];
      return matched?.id ?? "";
    });
  }, []);

  const fetchProviderModels = useCallback(
    async (
      target?: {
        provider?: string;
        api_key?: string;
        api_base?: string;
        live_only?: boolean;
        verify_working?: boolean;
      },
      notifyOnResult = false
    ) => {
      setModelsLoading(true);
      try {
        const res = await api.listProviderModels({ live_only: true, ...target });
        if (!target?.provider) {
          setDiscoveredModels(res.models);
          setModelProviders(res.providers);
        } else {
          const targetId = target.provider;
          setDiscoveredModels((prev) => {
            const retained = prev.filter((m) => m.provider !== targetId);
            const merged = [...res.models, ...retained];
            const seen = new Set<string>();
            return merged.filter((m) => {
              if (seen.has(m.id)) return false;
              seen.add(m.id);
              return true;
            });
          });
          setModelProviders((prev) => {
            const retained = prev.filter((p) => p.provider !== targetId);
            return [...res.providers, ...retained];
          });
        }
        if (notifyOnResult) {
          const liveCount = res.models.filter((m) => m.source === "live").length;
          const workingProviders = res.providers.filter((p) => p.connected && p.count > 0).length;
          const firstErr = res.providers.find((p) => p.error)?.error;
          if (liveCount === 0 && firstErr) {
            setBanner({
              kind: "error",
              text: `Model discovery error: ${firstErr}`,
            });
          } else {
            const actionLabel = target?.verify_working
              ? `Verified ${liveCount} working live model${liveCount === 1 ? "" : "s"}`
              : `Retrieved ${liveCount} live model${liveCount === 1 ? "" : "s"} across ${workingProviders} working provider${workingProviders === 1 ? "" : "s"}`;
            setBanner({
              kind: "ok",
              text:
                liveCount > 0
                  ? `${actionLabel}.`
                  : "No live models returned from working providers — enter a custom model ID manually.",
            });
          }
        }
      } catch (err) {
        if (notifyOnResult) {
          setBanner({
            kind: "error",
            text:
              err instanceof Error ? err.message : "Failed to retrieve models.",
          });
        }
      } finally {
        setModelsLoading(false);
      }
    },
    []
  );

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [nextSettings, nextMcp, nextModels] = await Promise.all([
        api.getSettings(),
        api.listMcp(activeProjectRoot ?? undefined),
        api.listProviderModels().catch(() => ({ models: [], providers: [] })),
      ]);
      setSettings(nextSettings);
      syncFormDrafts(nextSettings);
      setMcpData(nextMcp);
      setDiscoveredModels(nextModels.models);
      setModelProviders(nextModels.providers);
      setSelectedPresetId((prev) => {
        if (prev && nextMcp.presets.some((p) => p.id === prev)) return prev;
        return nextMcp.presets[0]?.id ?? "";
      });
      setMcpServerName((prev) => prev || nextMcp.presets[0]?.id || "");
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to load settings.",
      });
    } finally {
      setLoading(false);
    }
  }, [activeProjectRoot, syncFormDrafts]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const selectedProvider: ProviderSpecItem | null = useMemo(
    () => settings?.providers.find((p) => p.id === selectedProviderId) ?? null,
    [settings, selectedProviderId]
  );

  const selectedProviderKeyStatus = useMemo(() => {
    if (!settings || !selectedProvider?.api_key_env) return null;
    return (
      settings.api_keys.find(
        (k) => k.env_var === selectedProvider.api_key_env
      ) ?? null
    );
  }, [settings, selectedProvider]);

  const handleSelectProvider = (providerId: string) => {
    setSelectedProviderId(providerId);
    setProviderApiKey("");
    const spec = settings?.providers.find((p) => p.id === providerId);
    if (!spec) return;
    setProviderApiBase(spec.default_api_base ?? "");
    setProviderApiVersion("");
    if (spec.configured || spec.category === "local") {
      void fetchProviderModels({
        provider: providerId,
        api_base: spec.default_api_base ?? undefined,
      });
    }
  };

  const handleSaveProvider = async () => {
    if (!selectedProviderId) return;
    setBusyAction("provider");
    setBanner(null);
    try {
      await api.setupProvider({
        provider: selectedProviderId,
        api_key: providerApiKey.trim() || undefined,
        api_base: providerApiBase.trim() || undefined,
        api_version: providerApiVersion.trim() || undefined,
        architect_model: architectModel.trim() || undefined,
        specialist_model: specialistModel.trim() || undefined,
        fast_model: fastModel.trim() || undefined,
        embedding_model: embeddingModel.trim() || undefined,
      });
      setProviderApiKey("");
      const afterSetup = await api.getSettings();
      const mergedSettings = await api.updateSettings({
        llm: {
          ...afterSetup.llm,
          architect: {
            ...afterSetup.llm.architect,
            temperature: tierTuning.architect.temperature,
            max_tokens: Math.max(128, Math.round(tierTuning.architect.max_tokens)),
          },
          specialist: {
            ...afterSetup.llm.specialist,
            temperature: tierTuning.specialist.temperature,
            max_tokens: Math.max(128, Math.round(tierTuning.specialist.max_tokens)),
          },
          fast_worker: {
            ...afterSetup.llm.fast_worker,
            temperature: tierTuning.fast_worker.temperature,
            max_tokens: Math.max(128, Math.round(tierTuning.fast_worker.max_tokens)),
          },
        },
      });
      setSettings(mergedSettings);
      syncFormDrafts(mergedSettings);
      void fetchProviderModels();
      onSettingsSaved?.();
      setBanner({
        kind: "ok",
        text: `Activated ${selectedProvider?.label ?? selectedProviderId} and persisted configuration.`,
      });
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to save provider.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveVaultKey = async (envVar: string, value: string) => {
    setBusyAction(`key:${envVar}`);
    setBanner(null);
    try {
      const res = await api.updateApiKey(envVar, value);
      setKeyDrafts((prev) => ({ ...prev, [envVar]: "" }));
      const refreshed = await api.getSettings();
      setSettings(refreshed);
      void fetchProviderModels();
      onSettingsSaved?.();
      setBanner({
        kind: "ok",
        text:
          res.status === "cleared"
            ? `Cleared ${envVar} from ~/.orriven/.env.`
            : `Saved ${envVar} (${res.masked ?? "configured"}).`,
      });
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : `Failed to update ${envVar}.`,
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSavePermissions = async () => {
    if (!sandboxDraft) return;
    setBusyAction("permissions");
    setBanner(null);
    try {
      const updated = await api.updateSettings({ sandbox: sandboxDraft });
      setSettings(updated);
      syncFormDrafts(updated);
      onSettingsSaved?.();
      setBanner({
        kind: "ok",
        text: "Permissions & sandbox settings saved.",
      });
    } catch (err) {
      setBanner({
        kind: "error",
        text:
          err instanceof Error ? err.message : "Failed to save permissions.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveCoordinator = async () => {
    if (!coordDraft || !settings) return;
    setBusyAction("coordinator");
    setBanner(null);
    try {
      const updated = await api.updateSettings({
        coordinator: coordDraft,
        llm: {
          ...settings.llm,
          request_timeout_s: Math.max(10, Number(llmTimeoutDraft) || 120),
          cross_tier_failover: crossTierFailoverDraft,
        },
      });
      setSettings(updated);
      syncFormDrafts(updated);
      onSettingsSaved?.();
      setBanner({
        kind: "ok",
        text: "Coordinator defaults & budgets saved.",
      });
    } catch (err) {
      setBanner({
        kind: "error",
        text:
          err instanceof Error
            ? err.message
            : "Failed to save coordinator defaults.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleUpsertMcp = async () => {
    const cleanName = mcpServerName.trim();
    if (!cleanName) {
      setBanner({ kind: "error", text: "Provide an MCP server name." });
      return;
    }
    setBusyAction("mcp-add");
    setBanner(null);
    const scopeRoot =
      mcpScope === "project" && activeProjectRoot ? activeProjectRoot : undefined;
    const env = parseKeyValueLines(mcpEnvText);
    const headers = parseKeyValueLines(mcpHeadersText);
    try {
      if (mcpMode === "preset") {
        await api.upsertMcpServer({
          name: cleanName,
          preset: selectedPresetId,
          env: Object.keys(env).length > 0 ? env : undefined,
          headers: Object.keys(headers).length > 0 ? headers : undefined,
          project_root: scopeRoot,
        });
      } else {
        const args = mcpArgsText
          .split(/\s+/)
          .map((s) => s.trim())
          .filter(Boolean);
        await api.upsertMcpServer({
          name: cleanName,
          transport: mcpTransport,
          command: mcpTransport === "stdio" ? mcpCommand.trim() : undefined,
          args: mcpTransport === "stdio" ? args : undefined,
          url: mcpTransport !== "stdio" ? mcpUrl.trim() : undefined,
          env: Object.keys(env).length > 0 ? env : undefined,
          headers: Object.keys(headers).length > 0 ? headers : undefined,
          project_root: scopeRoot,
        });
      }
      const nextMcp = await api.listMcp(activeProjectRoot ?? undefined);
      setMcpData(nextMcp);
      setMcpEnvText("");
      setMcpHeadersText("");
      onSettingsSaved?.();
      setBanner({
        kind: "ok",
        text: `MCP server '${cleanName}' saved (${mcpScope}).`,
      });
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to save MCP server.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleToggleMcp = async (name: string, nextDisabled: boolean) => {
    setBusyAction(`mcp-toggle:${name}`);
    setBanner(null);
    try {
      await api.toggleMcpServer(name, nextDisabled, activeProjectRoot ?? undefined);
      const nextMcp = await api.listMcp(activeProjectRoot ?? undefined);
      setMcpData(nextMcp);
      onSettingsSaved?.();
      setBanner({
        kind: "ok",
        text: `${nextDisabled ? "Disabled" : "Enabled"} MCP server '${name}'.`,
      });
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : `Failed to update '${name}'.`,
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteMcp = async (name: string) => {
    setBusyAction(`mcp-del:${name}`);
    setBanner(null);
    try {
      await api.deleteMcpServer(name, activeProjectRoot ?? undefined);
      const nextMcp = await api.listMcp(activeProjectRoot ?? undefined);
      setMcpData(nextMcp);
      onSettingsSaved?.();
      setBanner({ kind: "ok", text: `Removed MCP server '${name}'.` });
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : `Failed to remove '${name}'.`,
      });
    } finally {
      setBusyAction(null);
    }
  };

  const filteredKeys = useMemo(() => {
    if (!settings) return [];
    const q = keyFilter.trim().toLowerCase();
    if (!q) return settings.api_keys;
    return settings.api_keys.filter(
      (k) =>
        k.env_var.toLowerCase().includes(q) ||
        k.label.toLowerCase().includes(q)
    );
  }, [settings, keyFilter]);

  const configuredKeyCount = useMemo(
    () => settings?.api_keys.filter((k) => k.configured).length ?? 0,
    [settings]
  );

  const buildModelOptions = useCallback(
    (kind: "chat" | "embedding", currentValue: string) =>
      buildModelSelectOptions(
        discoveredModels,
        selectedProviderId,
        kind,
        currentValue
      ),
    [discoveredModels, selectedProviderId]
  );

  const liveModelCount = useMemo(
    () => discoveredModels.filter((m) => m.source === "live").length,
    [discoveredModels]
  );

  const connectedModelProvidersCount = useMemo(
    () => modelProviders.filter((p) => p.connected).length,
    [modelProviders]
  );

  const tabMeta = (id: SettingsTab): string => {
    if (!settings) return "";
    if (id === "providers") return `${settings.providers.length}`;
    if (id === "keys") return `${configuredKeyCount}/${settings.api_keys.length}`;
    if (id === "permissions") return settings.sandbox.mode;
    if (id === "coordinator") return settings.coordinator.autonomy;
    return `${mcpData?.servers.length ?? 0}`;
  };

  if (loading && !settings) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--bg-canvas)] text-[13px] text-[var(--text-secondary)]">
        Loading configuration...
      </div>
    );
  }

  return (
    <div className="@container h-full min-h-0 w-full bg-[var(--bg-canvas)]">
      <div className="flex h-full min-h-0 flex-col bg-[var(--bg-canvas)] @2xl:flex-row">
        {/* Left Studio Settings Navigation Rail */}
        <aside className="flex shrink-0 flex-col border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] @2xl:w-[236px] @2xl:border-b-0 @2xl:border-r">
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-4 py-3.5">
          <div>
            <h2 className="text-[14px] font-semibold tracking-tight text-[var(--text-primary)]">
              Settings & Integrations
            </h2>
            <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
              Live runtime & local vault
            </p>
          </div>
          <button
            type="button"
            aria-label="Reload settings"
            title="Reload from disk"
            disabled={loading}
            onClick={() => void loadAll()}
            className="orr-btn-secondary h-7 w-7 p-0"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>

        <nav
          role="tablist"
          aria-label="Settings sections"
          aria-orientation="vertical"
          className="flex flex-1 gap-1 overflow-x-auto p-2.5 @2xl:flex-col @2xl:gap-4 @2xl:overflow-y-auto @2xl:px-3 @2xl:py-4"
        >
          {NAV_GROUPS.map((group) => (
            <div key={group.heading} className="flex shrink-0 gap-1 @2xl:flex-col">
              <div className="hidden px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)] @2xl:block">
                {group.heading}
              </div>
              {group.items.map((item) => {
                const Icon = item.icon;
                const active = tab === item.id;
                const badge = tabMeta(item.id);
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setTab(item.id)}
                    className={`group flex shrink-0 items-center justify-between gap-2.5 rounded-lg px-2.5 py-2 text-left text-[12.5px] transition-colors ${
                      active
                        ? "bg-[var(--accent-soft)] font-medium text-[var(--text-primary)] ring-1 ring-inset ring-[var(--accent-border)]"
                        : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      <Icon
                        className={`h-4 w-4 shrink-0 ${
                          active ? "text-[var(--accent)]" : "text-[var(--text-muted)] group-hover:text-[var(--text-secondary)]"
                        }`}
                      />
                      <span className="truncate whitespace-nowrap @2xl:whitespace-normal">{item.label}</span>
                    </span>
                    {badge && (
                      <span
                        className={`mono tabular hidden shrink-0 rounded px-1.5 py-0.5 text-[10px] @2xl:inline-block ${
                          active
                            ? "text-[var(--accent)]"
                            : "text-[var(--text-muted)]"
                        }`}
                      >
                        {badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>

        {settings && (
          <div className="hidden space-y-2.5 border-t border-[var(--border-hairline)] px-4 py-3 @2xl:block">
            <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
              <span>Active Architect</span>
              <span className="flex items-center gap-1.5">
                <span
                  className="h-1.5 w-1.5 rounded-full"
                  style={{
                    backgroundColor:
                      settings.configured_providers.length > 0
                        ? "var(--status-ok)"
                        : "var(--status-warn)",
                  }}
                />
                {settings.configured_providers.length} ready
              </span>
            </div>
            <div className="mono truncate text-[11.5px] text-[var(--text-primary)]">
              {settings.llm.architect.model}
            </div>
            {settings.setup && (
              <div className="mono truncate text-[10.5px] text-[var(--text-muted)]">
                Setup:{" "}
                {settings.needs_onboarding
                  ? "pending"
                  : `${settings.setup.permission_profile} · via ${settings.setup.completed_via ?? "config"}`}
              </div>
            )}
            {onOpenSetupWizard && (
              <button
                type="button"
                onClick={onOpenSetupWizard}
                className="orr-btn-secondary h-8 w-full px-2.5 text-[11.5px]"
              >
                <Rocket className="h-3.5 w-3.5 text-[var(--accent)]" />
                Run Setup Wizard
              </button>
            )}
          </div>
        )}
        </aside>

        {/* Main Full-Bleed Workspace */}
        <div className="@container flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto @2xl:overflow-hidden">
        {banner && (
          <div
            className={`flex shrink-0 items-center justify-between gap-3 border-b px-6 py-2.5 text-[12px] ${
              banner.kind === "error"
                ? "border-[var(--status-error)]/30 bg-[var(--status-error)]/10 text-[var(--status-error)]"
                : "border-[var(--status-ok)]/30 bg-[var(--status-ok)]/10 text-[var(--status-ok)]"
            }`}
          >
            <span>{banner.text}</span>
            <button
              type="button"
              aria-label="Dismiss notification"
              onClick={() => setBanner(null)}
              className="rounded p-0.5 opacity-80 hover:opacity-100"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {/* TAB 1: PROVIDERS & MODELS */}
        {tab === "providers" && settings && (
          <div className="grid grid-cols-1 divide-y divide-[var(--border-hairline)] @2xl:min-h-0 @2xl:flex-1 @2xl:grid-cols-[minmax(0,1fr)_320px] @2xl:divide-x @2xl:divide-y-0">
            <div className="@container flex min-h-0 flex-col">
              <PaneHeader
                title="Provider & Tier Routing"
                subtitle="Providers, keys, and model routing."
                right={
                  selectedProvider && (
                    <span className="mono rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-2.5 py-1 text-[11px] uppercase tracking-wider text-[var(--text-secondary)]">
                      {selectedProvider.category}
                    </span>
                  )
                }
              />

              <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
                <SettingRow
                  label="LLM Provider"
                >
                  <SelectMenu
                    value={selectedProviderId}
                    onChange={handleSelectProvider}
                    ariaLabel="Select LLM provider"
                    triggerClassName="w-full h-9"
                    menuWidthClass="w-full"
                    options={settings.providers.map((p) => ({
                      value: p.id,
                      label: `${p.label} (${p.id})`,
                      description: `${p.category} · ${
                        p.configured
                          ? "Configured"
                          : p.requires_api_key
                            ? p.api_key_env ?? "Needs key"
                            : "Local / keyless"
                      }`,
                      dotColor: p.configured
                        ? "var(--status-ok)"
                        : "var(--border-subtle)",
                    }))}
                  />
                  {selectedProvider?.notes && (
                    <p className="mt-2 text-[11.5px] text-[var(--text-muted)]">
                      {selectedProvider.notes}
                    </p>
                  )}
                </SettingRow>

                {selectedProvider?.requires_api_key && (
                  <SettingRow
                    label="API Key"
                    meta={
                      selectedProvider.api_key_env && (
                        <span className="mono text-[11px] text-[var(--text-muted)]">
                          {selectedProvider.api_key_env}
                        </span>
                      )
                    }
                    description="Saved directly to ~/.orriven/.env. Existing keys stay intact if left blank."
                  >
                    <div className="flex items-center gap-2">
                      <input
                        type="text"
                        autoComplete="off"
                        name={`provider_secret_${selectedProviderId}`}
                        data-1p-ignore="true"
                        data-lpignore="true"
                        spellCheck={false}
                        value={providerApiKey}
                        onChange={(e) => setProviderApiKey(e.target.value)}
                        placeholder={
                          selectedProviderKeyStatus?.configured
                            ? `Stored (${selectedProviderKeyStatus.masked}) — paste new key to rotate`
                            : `Paste ${selectedProvider.api_key_env ?? "API key"}`
                        }
                        className={`${FIELD_CLASS} mono ${
                          !showProviderKey && providerApiKey ? "orr-secret-masked" : ""
                        }`}
                      />
                      <button
                        type="button"
                        aria-label="Toggle provider API key visibility"
                        onClick={() => setShowProviderKey((v) => !v)}
                        className="orr-btn-secondary h-9 w-9 shrink-0 p-0"
                      >
                        {showProviderKey ? (
                          <EyeOff className="h-4 w-4" />
                        ) : (
                          <Eye className="h-4 w-4" />
                        )}
                      </button>
                      <button
                        type="button"
                        disabled={modelsLoading || !selectedProviderId}
                        aria-label="Test provider connection"
                        onClick={() =>
                          void fetchProviderModels(
                            {
                              provider: selectedProviderId || undefined,
                              api_key: providerApiKey.trim() || undefined,
                              api_base: providerApiBase.trim() || undefined,
                            },
                            true
                          )
                        }
                        className="orr-btn-secondary h-9 shrink-0 px-3 text-[11.5px]"
                      >
                        {modelsLoading ? "Testing..." : "Test Connection"}
                      </button>
                    </div>
                  </SettingRow>
                )}

                <SettingRow
                  label={
                    selectedProviderId === "azure"
                      ? "Endpoint & API Version"
                      : "Custom API Base URL"
                  }
                  description="Override the default API base URL for self-hosted gateways, proxies, or custom regions."
                >
                  <div
                    className={`grid gap-3 ${
                      selectedProviderId === "azure"
                        ? "grid-cols-1 sm:grid-cols-2"
                        : "grid-cols-1"
                    }`}
                  >
                    <input
                      type="text"
                      value={providerApiBase}
                      onChange={(e) => setProviderApiBase(e.target.value)}
                      placeholder={
                        selectedProvider?.default_api_base ??
                        "https://api.example.com/v1"
                      }
                      className={`${FIELD_CLASS} mono`}
                    />
                    {selectedProviderId === "azure" && (
                      <input
                        type="text"
                        value={providerApiVersion}
                        onChange={(e) => setProviderApiVersion(e.target.value)}
                        placeholder="Azure API Version (e.g. 2024-10-21)"
                        className={`${FIELD_CLASS} mono`}
                      />
                    )}
                  </div>
                  {!selectedProvider?.requires_api_key && selectedProviderId && (
                    <div className="mt-2 flex items-center gap-2">
                      <button
                        type="button"
                        disabled={modelsLoading}
                        aria-label="Test local provider connection"
                        onClick={() =>
                          void fetchProviderModels(
                            {
                              provider: selectedProviderId,
                              api_base: providerApiBase.trim() || undefined,
                            },
                            true
                          )
                        }
                        className="orr-btn-secondary h-8 px-3 text-[11.5px]"
                      >
                        {modelsLoading ? "Testing..." : "Test Endpoint Connection"}
                      </button>
                    </div>
                  )}
                </SettingRow>

                <SettingRow
                  label="Tier Model Routing"
                  description="Pick models from connected providers or enter a custom ID."
                >
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <span className="mono text-[11px] text-[var(--text-muted)]">
                      {liveModelCount} live · {connectedModelProvidersCount} working provider
                      {connectedModelProvidersCount === 1 ? "" : "s"}
                    </span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        disabled={modelsLoading}
                        onClick={() =>
                          void fetchProviderModels({ live_only: true }, true)
                        }
                        title="Fetch live models across all connected/working providers"
                        className="orr-btn-secondary h-7 px-2.5 text-[11.5px]"
                      >
                        <RefreshCw
                          className={`h-3 w-3 ${modelsLoading ? "animate-spin" : ""}`}
                        />
                        Fetch Live Models
                      </button>
                      <button
                        type="button"
                        disabled={modelsLoading}
                        onClick={() =>
                          void fetchProviderModels(
                            { live_only: true, verify_working: true },
                            true
                          )
                        }
                        title="Probe retrieved live chat models and keep only those responding HTTP 200"
                        className="orr-btn-secondary h-7 px-2.5 text-[11.5px] text-[var(--signal-teal)]"
                      >
                        <Check className="h-3 w-3" />
                        Verify Working Models
                      </button>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 gap-3.5 @sm:grid-cols-2">
                    {[
                      {
                        label: "Architect Model",
                        ariaLabel: "Architect model",
                        kind: "chat" as const,
                        value: architectModel,
                        onChange: setArchitectModel,
                      },
                      {
                        label: "Specialist Model",
                        ariaLabel: "Specialist model",
                        kind: "chat" as const,
                        value: specialistModel,
                        onChange: setSpecialistModel,
                      },
                      {
                        label: "Fast Worker Model",
                        ariaLabel: "Fast worker model",
                        kind: "chat" as const,
                        value: fastModel,
                        onChange: setFastModel,
                      },
                      {
                        label: "Embedding Model",
                        ariaLabel: "Embedding model",
                        kind: "embedding" as const,
                        value: embeddingModel,
                        onChange: setEmbeddingModel,
                      },
                    ].map((tier, idx) => (
                      <div key={tier.label} className="min-w-0">
                        <label className="mb-1.5 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                          {tier.label}
                        </label>
                        <SelectMenu
                          value={tier.value}
                          onChange={tier.onChange}
                          ariaLabel={tier.ariaLabel}
                          placeholder="Select live model or type ID..."
                          emptyLabel="No live models loaded — click Fetch Live Models or type a model ID above"
                          placement="top"
                          align={idx % 2 === 1 ? "right" : "left"}
                          searchable
                          allowCustomValue
                          searchPlaceholder="Filter retrieved models or type custom ID..."
                          triggerClassName="w-full h-9 mono"
                          menuWidthClass="min-w-[320px] max-w-[min(420px,80vw)]"
                          options={buildModelOptions(tier.kind, tier.value)}
                        />
                      </div>
                    ))}
                  </div>

                  <div className="mt-4 border-t border-[var(--border-hairline)] pt-3">
                    <button
                      type="button"
                      onClick={() => setShowTierAdvanced((v) => !v)}
                      className="flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    >
                      <ChevronDown
                        className={`h-3.5 w-3.5 transition-transform ${
                          showTierAdvanced ? "rotate-180" : ""
                        }`}
                      />
                      Advanced tier parameters (Temperature, Max Tokens)
                    </button>

                    {showTierAdvanced && (
                      <div className="mt-3 space-y-3">
                        {(
                          [
                            ["architect", "Architect"],
                            ["specialist", "Specialist"],
                            ["fast_worker", "Fast Worker"],
                          ] as const
                        ).map(([key, label]) => (
                          <div
                            key={key}
                            className="grid grid-cols-1 gap-2.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-panel)] p-3 sm:grid-cols-12"
                          >
                            <div className="flex items-center text-[11.5px] font-medium text-[var(--text-primary)] sm:col-span-4">
                              {label}
                            </div>
                            <div className="sm:col-span-4">
                              <label className="mb-1 block text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                                Temp
                              </label>
                              <input
                                type="number"
                                min={0}
                                max={2}
                                step={0.05}
                                value={tierTuning[key].temperature}
                                onChange={(e) => {
                                  const val = Number(e.target.value);
                                  setTierTuning((prev) => ({
                                    ...prev,
                                    [key]: {
                                      ...prev[key],
                                      temperature: Number.isFinite(val)
                                        ? Math.max(0, Math.min(2, val))
                                        : prev[key].temperature,
                                    },
                                  }));
                                }}
                                className="orr-input tabular h-8 w-full px-2 text-[12px]"
                              />
                            </div>
                            <div className="sm:col-span-4">
                              <label className="mb-1 block text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                                Max Tokens
                              </label>
                              <input
                                type="number"
                                min={128}
                                step={256}
                                value={tierTuning[key].max_tokens}
                                onChange={(e) => {
                                  const val = Number(e.target.value);
                                  setTierTuning((prev) => ({
                                    ...prev,
                                    [key]: {
                                      ...prev[key],
                                      max_tokens: Number.isFinite(val)
                                        ? val
                                        : prev[key].max_tokens,
                                    },
                                  }));
                                }}
                                className="orr-input tabular h-8 w-full px-2 text-[12px]"
                              />
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </SettingRow>
              </div>

              <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] px-6 py-3.5">
                <span className="text-[12px] text-[var(--text-muted)]">
                  Writes directly to <span className="mono">config.toml</span> &{" "}
                  <span className="mono">.env</span> for live runs.
                </span>
                <button
                  type="button"
                  disabled={busyAction === "provider"}
                  onClick={() => void handleSaveProvider()}
                  className="orr-btn-primary h-9 shrink-0 whitespace-nowrap px-4 text-[12.5px]"
                >
                  <Check className="h-3.5 w-3.5" />
                  {busyAction === "provider"
                    ? "Saving..."
                    : "Save & Activate Provider"}
                </button>
              </div>
            </div>

            {/* Right Active Runtime Inspector */}
            <aside className="flex min-h-0 flex-col bg-[var(--bg-panel)]">
              <PaneHeader
                title="Current Active Runtime"
                subtitle="Live model snapshot applied to the next wave."
              />
              <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
                {[
                  { tier: "Architect", profile: settings.llm.architect },
                  { tier: "Specialist", profile: settings.llm.specialist },
                  { tier: "Fast Worker", profile: settings.llm.fast_worker },
                ].map((row) => (
                  <div key={row.tier} className="px-5 py-3.5">
                    <div className="flex items-center justify-between text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
                      <span>{row.tier}</span>
                      <span className="mono tabular font-normal">
                        T={row.profile.temperature} · {row.profile.max_tokens} tok
                      </span>
                    </div>
                    <div className="mono mt-1 truncate text-[12.5px] text-[var(--text-primary)]">
                      {row.profile.model}
                    </div>
                    {row.profile.api_base && (
                      <div className="mono mt-0.5 truncate text-[11px] text-[var(--text-muted)]">
                        {row.profile.api_base}
                      </div>
                    )}
                  </div>
                ))}

                <div className="px-5 py-3.5">
                  <div className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
                    Memory Embeddings
                  </div>
                  <div className="mono mt-1 truncate text-[12.5px] text-[var(--text-primary)]">
                    {settings.llm.embedding_model}
                  </div>
                </div>

                <div className="px-5 py-4">
                  <div className="mb-2.5 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
                    Detected Credentials ({settings.configured_providers.length})
                  </div>
                  {settings.configured_providers.length === 0 ? (
                    <p className="text-[12px] text-[var(--text-secondary)]">
                      No remote provider keys set yet. Add a key directly or open the{" "}
                      <button
                        type="button"
                        onClick={() => setTab("keys")}
                        className="text-[var(--accent)] underline-offset-2 hover:underline"
                      >
                        API Keys
                      </button>{" "}
                      vault.
                    </p>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {settings.configured_providers.map((id) => (
                        <button
                          key={id}
                          type="button"
                          onClick={() => handleSelectProvider(id)}
                          className="mono flex items-center gap-1.5 rounded-md border border-[var(--status-ok)]/30 bg-[var(--status-ok)]/10 px-2.5 py-1 text-[11px] text-[var(--status-ok)] transition-colors hover:bg-[var(--status-ok)]/15"
                        >
                          <span className="h-1.5 w-1.5 rounded-full bg-[var(--status-ok)]" />
                          {id}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </aside>
          </div>
        )}

        {/* TAB 2: API KEYS */}
        {tab === "keys" && settings && (
          <div className="flex min-h-0 flex-1 flex-col">
            <PaneHeader
              title="API Keys & Tokens Vault"
              subtitle="Stored locally in ~/.orriven/.env. Raw secrets never return to the browser."
              right={
                <div className="flex items-center gap-3">
                  <span className="mono tabular text-[11.5px] text-[var(--text-secondary)]">
                    {configuredKeyCount} / {settings.api_keys.length} configured
                  </span>
                  <div className="relative w-64">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                    <input
                      type="text"
                      value={keyFilter}
                      onChange={(e) => setKeyFilter(e.target.value)}
                      placeholder="Filter keys or ENV_VAR..."
                      className="orr-input h-8 w-full pl-8 pr-3 text-[12px]"
                    />
                  </div>
                </div>
              }
            />

            <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
              {filteredKeys.length === 0 ? (
                <div className="px-6 py-12 text-center text-[12.5px] text-[var(--text-muted)]">
                  No credentials match "{keyFilter}".
                </div>
              ) : (
                filteredKeys.map((item) => {
                  const draft = keyDrafts[item.env_var] ?? "";
                  const revealed = Boolean(revealedKeys[item.env_var]);
                  const rowBusy = busyAction === `key:${item.env_var}`;
                  return (
                    <div
                      key={item.env_var}
                      className="grid grid-cols-1 gap-3 px-6 py-3 @2xl:grid-cols-[280px_minmax(0,1fr)] @2xl:items-center @2xl:gap-6"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span
                            className="h-2 w-2 shrink-0 rounded-full"
                            style={{
                              backgroundColor: item.configured
                                ? "var(--status-ok)"
                                : "var(--border-strong)",
                            }}
                          />
                          <span className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                            {item.label}
                          </span>
                        </div>
                        <div className="mt-0.5 flex items-center gap-2.5 pl-4">
                          <span className="mono text-[11px] text-[var(--text-muted)]">
                            {item.env_var}
                          </span>
                          {item.masked ? (
                            <span className="mono text-[11px] text-[var(--status-ok)]">
                              {item.masked}
                            </span>
                          ) : (
                            <span className="text-[11px] text-[var(--text-muted)]">
                              Not set
                            </span>
                          )}
                        </div>
                      </div>

                      <div className="flex items-center gap-2">
                        <input
                          type="text"
                          autoComplete="off"
                          name={`vault_${item.env_var}`}
                          data-1p-ignore="true"
                          data-lpignore="true"
                          spellCheck={false}
                          value={draft}
                          onChange={(e) =>
                            setKeyDrafts((prev) => ({
                              ...prev,
                              [item.env_var]: e.target.value,
                            }))
                          }
                          placeholder={
                            item.configured
                              ? "Enter new secret to rotate..."
                              : "Paste secret..."
                          }
                          aria-label={`Secret value for ${item.env_var}`}
                          className={`${FIELD_CLASS} mono flex-1 ${
                            !revealed && draft ? "orr-secret-masked" : ""
                          }`}
                        />
                        <button
                          type="button"
                          aria-label={`Toggle visibility for ${item.env_var}`}
                          onClick={() =>
                            setRevealedKeys((prev) => ({
                              ...prev,
                              [item.env_var]: !prev[item.env_var],
                            }))
                          }
                          className="orr-btn-secondary h-9 w-9 shrink-0 p-0"
                        >
                          {revealed ? (
                            <EyeOff className="h-4 w-4" />
                          ) : (
                            <Eye className="h-4 w-4" />
                          )}
                        </button>
                        <button
                          type="button"
                          disabled={!draft.trim() || rowBusy}
                          onClick={() =>
                            void handleSaveVaultKey(item.env_var, draft)
                          }
                          className="orr-btn-primary h-9 px-3.5 text-[12px]"
                        >
                          Save
                        </button>
                        {item.configured && (
                          <button
                            type="button"
                            disabled={rowBusy}
                            onClick={() =>
                              void handleSaveVaultKey(item.env_var, "")
                            }
                            className="orr-btn-secondary h-9 px-3 text-[12px] text-[var(--status-error)]"
                          >
                            Clear
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}

        {/* TAB 3: PERMISSIONS & SANDBOX */}
        {tab === "permissions" && sandboxDraft && (
          <div className="grid grid-cols-1 divide-y divide-[var(--border-hairline)] @2xl:min-h-0 @2xl:flex-1 @2xl:grid-cols-[minmax(0,1fr)_380px] @2xl:divide-x @2xl:divide-y-0">
            <div className="@container flex min-h-0 flex-col">
              <PaneHeader
                title="Permissions & Host Access"
                subtitle="Define how agents interact with your PC, live desktop GUI, browsers, and MCP tools."
              />

              <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
                {sandboxDraft.mode === "docker" && (
                  <div className="flex items-start gap-2.5 bg-[var(--status-warn)]/10 px-6 py-3 text-[12px] text-[var(--status-warn)]">
                    <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>
                      Docker isolation mode enforces container boundaries and disables host PC inspection, desktop control, and local browser collaboration at runtime.
                    </span>
                  </div>
                )}

                <SettingRow
                  label="Execution Sandbox Mode"
                  description="Run directly in a path-jailed local workspace with optional host tools, or isolate every command inside Docker."
                >
                  <SelectMenu
                    value={sandboxDraft.mode}
                    onChange={(value) =>
                      setSandboxDraft((prev) =>
                        prev
                          ? { ...prev, mode: value as "local" | "docker" }
                          : prev
                      )
                    }
                    ariaLabel="Execution sandbox mode"
                    triggerClassName="w-full h-9"
                    menuWidthClass="w-full"
                    options={[
                      {
                        value: "local",
                        label: "Local Workspace + PC Collaboration",
                        description:
                          "Path-jailed project writes with configurable host PC, desktop, and browser tools.",
                        dotColor: "var(--status-ok)",
                      },
                      {
                        value: "docker",
                        label: "Docker Container Sandbox",
                        description:
                          "Isolated container filesystem; disables host PC and local desktop access.",
                        dotColor: "var(--status-warn)",
                      },
                    ]}
                  />
                </SettingRow>

                {PERMISSION_TOGGLES.filter((t) => t.category !== "docker").map(
                  (toggle) => (
                    <SwitchRow
                      key={toggle.key}
                      label={toggle.label}
                      description={toggle.description}
                      checked={Boolean(sandboxDraft[toggle.key])}
                      disabled={
                        sandboxDraft.mode === "docker" &&
                        toggle.key !== "allow_mcp"
                      }
                      onChange={(next) =>
                        setSandboxDraft((prev) =>
                          prev ? { ...prev, [toggle.key]: next } : prev
                        )
                      }
                    />
                  )
                )}
              </div>
            </div>

            <aside className="flex min-h-0 flex-col bg-[var(--bg-panel)]">
              <PaneHeader
                title="Browser & Container Runtime"
                subtitle="Engine preferences, endpoint overrides, and timeouts."
              />

              <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
                <div className="space-y-4 px-6 py-4">
                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Browser Engine Preference
                    </label>
                    <SelectMenu
                      value={sandboxDraft.browser_engine}
                      onChange={(value) =>
                        setSandboxDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                browser_engine: value as
                                  | "auto"
                                  | "chromium"
                                  | "mozilla",
                              }
                            : prev
                        )
                      }
                      ariaLabel="Browser engine preference"
                      triggerClassName="w-full h-9"
                      menuWidthClass="w-full"
                      options={[
                        {
                          value: "auto",
                          label: "Auto (OS Default Browser)",
                          description:
                            "Follow OS default Chromium or Mozilla browser.",
                        },
                        {
                          value: "chromium",
                          label: "Chromium (CDP)",
                          description: "Chrome, Edge, Brave, Vivaldi, or Opera.",
                        },
                        {
                          value: "mozilla",
                          label: "Mozilla (WebDriver BiDi)",
                          description: "Firefox, Zen, LibreWolf, Waterfox, Floorp.",
                        },
                      ]}
                    />
                  </div>

                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Controlled Window Input Lock Mode
                    </label>
                    <SelectMenu
                      value={sandboxDraft.browser_lock_mode ?? "auto"}
                      onChange={(value) =>
                        setSandboxDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                browser_lock_mode: value as
                                  | "auto"
                                  | "full"
                                  | "page"
                                  | "off",
                              }
                            : prev
                        )
                      }
                      ariaLabel="Controlled window input lock mode"
                      triggerClassName="w-full h-9"
                      menuWidthClass="w-full"
                      options={[
                        {
                          value: "auto",
                          label: "Auto (OS Window + Page Shield)",
                          description:
                            "Lock Orriven-owned windows via OS window guard + in-page overlay.",
                        },
                        {
                          value: "full",
                          label: "Full (Strict OS + Page Lock)",
                          description:
                            "Block all user clicks/keys across the entire Orriven window frame.",
                        },
                        {
                          value: "page",
                          label: "Page Shield Only",
                          description:
                            "Lock viewport clicks/keys in DOM while letting user move or resize windows.",
                        },
                        {
                          value: "off",
                          label: "Off (Unlocked)",
                          description:
                            "Allow simultaneous user and agent interaction.",
                        },
                      ]}
                    />
                  </div>

                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Remote Browser Endpoint Override
                    </label>
                    <input
                      type="text"
                      value={sandboxDraft.browser_remote_url ?? ""}
                      onChange={(e) =>
                        setSandboxDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                browser_remote_url: e.target.value.trim() || null,
                              }
                            : prev
                        )
                      }
                      placeholder="http://127.0.0.1:9222"
                      className={`${FIELD_CLASS} mono`}
                    />
                  </div>

                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Browser Executable Override
                    </label>
                    <input
                      type="text"
                      value={sandboxDraft.browser_executable ?? ""}
                      onChange={(e) =>
                        setSandboxDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                browser_executable: e.target.value.trim() || null,
                              }
                            : prev
                        )
                      }
                      placeholder="Auto-detected from OS default"
                      className={`${FIELD_CLASS} mono`}
                    />
                  </div>

                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Browser Profile Directory Override
                    </label>
                    <input
                      type="text"
                      value={sandboxDraft.browser_profile_dir ?? ""}
                      onChange={(e) =>
                        setSandboxDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                browser_profile_dir: e.target.value.trim() || null,
                              }
                            : prev
                        )
                      }
                      placeholder="Default ~/.orriven/browser-profiles"
                      className={`${FIELD_CLASS} mono`}
                    />
                  </div>

                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Close Browser on Run Exit
                    </label>
                    <SelectMenu
                      value={
                        sandboxDraft.browser_close_on_exit === null
                          ? "auto"
                          : sandboxDraft.browser_close_on_exit
                            ? "always"
                            : "keep"
                      }
                      onChange={(val) =>
                        setSandboxDraft((prev) =>
                          prev
                            ? {
                                ...prev,
                                browser_close_on_exit:
                                  val === "auto" ? null : val === "always",
                              }
                            : prev
                        )
                      }
                      ariaLabel="Close browser on run exit"
                      triggerClassName="w-full h-9"
                      menuWidthClass="w-full"
                      options={[
                        {
                          value: "auto",
                          label: "Auto (Close only when headless)",
                          description:
                            "Leave visible collaborative browser sessions open after task completion.",
                        },
                        {
                          value: "always",
                          label: "Always Close",
                          description: "Shut down launched browser handles at run end.",
                        },
                        {
                          value: "keep",
                          label: "Always Keep Open",
                          description: "Preserve browser window even if launched headless.",
                        },
                      ]}
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-3.5">
                    <div>
                      <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                        Command Timeout (s)
                      </label>
                      <input
                        type="number"
                        min={5}
                        value={sandboxDraft.command_timeout_s}
                        onChange={(e) =>
                          setSandboxDraft((prev) =>
                            prev
                              ? {
                                  ...prev,
                                  command_timeout_s: Math.max(
                                    5,
                                    Number(e.target.value) || 60
                                  ),
                                }
                              : prev
                          )
                        }
                        className={`${FIELD_CLASS} tabular`}
                      />
                    </div>
                    <div>
                      <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                        Max Output (bytes)
                      </label>
                      <input
                        type="number"
                        min={4096}
                        step={4096}
                        value={sandboxDraft.max_output_bytes}
                        onChange={(e) =>
                          setSandboxDraft((prev) =>
                            prev
                              ? {
                                  ...prev,
                                  max_output_bytes: Math.max(
                                    4096,
                                    Number(e.target.value) || 65536
                                  ),
                                }
                              : prev
                          )
                        }
                        className={`${FIELD_CLASS} tabular`}
                      />
                    </div>
                  </div>

                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Docker Image
                    </label>
                    <input
                      type="text"
                      value={sandboxDraft.docker_image}
                      onChange={(e) =>
                        setSandboxDraft((prev) =>
                          prev ? { ...prev, docker_image: e.target.value } : prev
                        )
                      }
                      className={`${FIELD_CLASS} mono`}
                    />
                  </div>
                </div>

                {PERMISSION_TOGGLES.filter((t) => t.category === "docker").map(
                  (toggle) => (
                    <SwitchRow
                      key={toggle.key}
                      label={toggle.label}
                      description={toggle.description}
                      checked={Boolean(sandboxDraft[toggle.key])}
                      onChange={(next) =>
                        setSandboxDraft((prev) =>
                          prev ? { ...prev, [toggle.key]: next } : prev
                        )
                      }
                    />
                  )
                )}
              </div>

              <div className="flex shrink-0 items-center justify-end border-t border-[var(--border-hairline)] px-6 py-3.5">
                <button
                  type="button"
                  disabled={busyAction === "permissions"}
                  onClick={() => void handleSavePermissions()}
                  className="orr-btn-primary h-9 px-4 text-[12.5px]"
                >
                  <Check className="h-3.5 w-3.5" />
                  {busyAction === "permissions"
                    ? "Saving..."
                    : "Save Permissions"}
                </button>
              </div>
            </aside>
          </div>
        )}

        {/* TAB 4: COORDINATOR & BUDGETS */}
        {tab === "coordinator" && coordDraft && settings && (
          <div className="grid grid-cols-1 divide-y divide-[var(--border-hairline)] @2xl:min-h-0 @2xl:flex-1 @2xl:grid-cols-[minmax(0,1fr)_340px] @2xl:divide-x @2xl:divide-y-0">
            <div className="@container flex min-h-0 flex-col">
              <PaneHeader
                title="Coordinator Defaults & Run Budgets"
                subtitle="Autonomy defaults, run limits, and timeouts."
              />

              <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
                <SettingRow
                  label="Default Autonomy Mode"
                  description="Applied to new sessions unless overridden in the task composer."
                >
                  <SelectMenu
                    value={coordDraft.autonomy}
                    onChange={(value) =>
                      setCoordDraft((prev) =>
                        prev
                          ? {
                              ...prev,
                              autonomy: value as "auto" | "guarded" | "copilot",
                            }
                          : prev
                      )
                    }
                    ariaLabel="Default autonomy mode"
                    triggerClassName="w-full h-9"
                    menuWidthClass="w-full"
                    options={[
                      {
                        value: "auto",
                        label: "Auto",
                        description:
                          "Execute verified steps automatically within budget and safety bounds.",
                        dotColor: "var(--status-ok)",
                      },
                      {
                        value: "guarded",
                        label: "Guarded (Default)",
                        description:
                          "Pause risky or low-confidence operations for operator review.",
                        dotColor: "var(--accent)",
                      },
                      {
                        value: "copilot",
                        label: "Copilot",
                        description:
                          "Require explicit approval via Pull/Push queue before mutating repo state.",
                        dotColor: "var(--signal-teal)",
                      },
                    ]}
                  />
                </SettingRow>

                <SettingRow
                  label="Budgets & Orchestration Caps"
                  description="Fine-tune cost ceilings, exploration heuristics, node bounds, and completion timeouts."
                >
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    {COORDINATOR_NUMERIC_FIELDS.map((field) => (
                      <div key={field.key}>
                        <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                          {field.label}
                        </label>
                        <input
                          type="number"
                          min={field.min}
                          max={field.max}
                          step={field.step}
                          value={coordDraft[field.key]}
                          onChange={(e) => {
                            const parsed = Number(e.target.value);
                            setCoordDraft((prev) =>
                              prev
                                ? {
                                    ...prev,
                                    [field.key]: Number.isFinite(parsed)
                                      ? parsed
                                      : prev[field.key],
                                  }
                                : prev
                            );
                          }}
                          className={`${FIELD_CLASS} tabular`}
                        />
                        <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                          {field.hint}
                        </p>
                      </div>
                    ))}

                    <div>
                      <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                        LLM Request Timeout (s)
                      </label>
                      <input
                        type="number"
                        min={10}
                        step={5}
                        value={llmTimeoutDraft}
                        onChange={(e) =>
                          setLlmTimeoutDraft(
                            Math.max(10, Number(e.target.value) || 120)
                          )
                        }
                        className={`${FIELD_CLASS} tabular`}
                      />
                      <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                        Per-turn LiteLLM HTTP completion timeout.
                      </p>
                    </div>
                  </div>
                </SettingRow>

                <SwitchRow
                  label="Cross-Tier Model Failover"
                  description="Switch to backup models if the primary hits rate limits or errors."
                  checked={crossTierFailoverDraft}
                  onChange={setCrossTierFailoverDraft}
                />
              </div>

              <div className="flex shrink-0 items-center justify-end border-t border-[var(--border-hairline)] bg-[var(--bg-panel)] px-6 py-3.5">
                <button
                  type="button"
                  disabled={busyAction === "coordinator"}
                  onClick={() => void handleSaveCoordinator()}
                  className="orr-btn-primary h-9 px-4 text-[12.5px]"
                >
                  <Check className="h-3.5 w-3.5" />
                  {busyAction === "coordinator"
                    ? "Saving..."
                    : "Save Coordinator & Limits"}
                </button>
              </div>
            </div>

            <aside className="flex min-h-0 flex-col bg-[var(--bg-panel)]">
              <PaneHeader
                title="Runtime Paths & Server"
                subtitle="Resolved local files and workbench binding."
              />
              <dl className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
                {[
                  ["Home Directory", settings.paths.home_dir],
                  ["Config TOML", settings.paths.config_path],
                  ["SQLite State DB", settings.paths.db_path],
                  ["Default Project Root", settings.paths.default_project_root],
                  [
                    "Workbench Address",
                    `http://${settings.server.host}:${settings.server.port}`,
                  ],
                ].map(([label, val]) => (
                  <div key={label} className="px-5 py-3.5">
                    <dt className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
                      {label}
                    </dt>
                    <dd className="mono mt-1 break-all text-[12px] text-[var(--text-primary)]">
                      {val}
                    </dd>
                  </div>
                ))}
              </dl>
            </aside>
          </div>
        )}

        {/* TAB 5: MCP INTEGRATIONS */}
        {tab === "mcp" && mcpData && (
          <div className="grid grid-cols-1 divide-y divide-[var(--border-hairline)] @2xl:min-h-0 @2xl:flex-1 @2xl:grid-cols-2 @2xl:divide-x @2xl:divide-y-0">
            <div className="flex min-h-0 flex-col">
              <PaneHeader
                title="Configured MCP Servers"
                subtitle={
                  activeProjectRoot
                    ? `Merged ~/.orriven/mcp.json + project (${activeProjectRoot})`
                    : "Global ~/.orriven/mcp.json integrations"
                }
                right={
                  <span
                    className={`mono rounded-md border px-2.5 py-1 text-[11px] ${
                      mcpData.sdk_available
                        ? "border-[var(--status-ok)]/30 bg-[var(--status-ok)]/10 text-[var(--status-ok)]"
                        : "border-[var(--status-warn)]/30 bg-[var(--status-warn)]/10 text-[var(--status-warn)]"
                    }`}
                  >
                    {mcpData.sdk_available ? "MCP SDK ready" : "MCP SDK missing"}
                  </span>
                }
              />

              <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
                {mcpData.servers.length === 0 ? (
                  <div className="flex h-full items-center justify-center px-8 py-12 text-center text-[12.5px] text-[var(--text-muted)]">
                    No MCP servers yet — add a preset or custom server on the right.
                  </div>
                ) : (
                  mcpData.servers.map((srv) => (
                    <div
                      key={srv.name}
                      className="flex items-start justify-between gap-4 px-6 py-4"
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="mono text-[13px] font-medium text-[var(--text-primary)]">
                            {srv.name}
                          </span>
                          <span className="mono rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                            {srv.transport}
                          </span>
                          <span className="text-[11px] text-[var(--text-muted)]">
                            {srv.category}
                          </span>
                          {srv.disabled && (
                            <span className="mono text-[10.5px] text-[var(--status-warn)]">
                              disabled
                            </span>
                          )}
                        </div>
                        {srv.command && (
                          <div className="mono mt-1 truncate text-[11.5px] text-[var(--text-secondary)]">
                            {srv.command} {srv.args.join(" ")}
                          </div>
                        )}
                        {srv.url && (
                          <div className="mono mt-1 truncate text-[11.5px] text-[var(--text-secondary)]">
                            {srv.url}
                          </div>
                        )}
                        {(srv.env_keys.length > 0 ||
                          srv.header_keys.length > 0) && (
                          <div className="mono mt-1 text-[11px] text-[var(--text-muted)]">
                            Keys:{" "}
                            {[...srv.env_keys, ...srv.header_keys].join(", ")}
                          </div>
                        )}
                        {srv.notes && (
                          <p className="mt-1 text-[11.5px] text-[var(--text-muted)]">
                            {srv.notes}
                          </p>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-2.5">
                        <button
                          type="button"
                          role="switch"
                          aria-checked={!srv.disabled}
                          aria-label={`Toggle MCP server ${srv.name}`}
                          disabled={busyAction === `mcp-toggle:${srv.name}`}
                          onClick={() =>
                            void handleToggleMcp(srv.name, !srv.disabled)
                          }
                          className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors ${
                            !srv.disabled
                              ? "border-[var(--accent)] bg-[var(--accent)]"
                              : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
                          }`}
                        >
                          <span
                            className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform ${
                              !srv.disabled
                                ? "translate-x-[18px]"
                                : "translate-x-[2px]"
                            }`}
                          />
                        </button>
                        <button
                          type="button"
                          disabled={busyAction === `mcp-del:${srv.name}`}
                          onClick={() => void handleDeleteMcp(srv.name)}
                          aria-label={`Remove MCP server ${srv.name}`}
                          className="orr-btn-secondary h-8 w-8 shrink-0 p-0 text-[var(--status-error)]"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="flex min-h-0 flex-col bg-[var(--bg-panel)]">
              <PaneHeader
                title="Add MCP Integration"
                subtitle="Install ecosystem presets (Godot, Unity, Unreal, Blender, Figma, DBs) or custom servers."
              />

              <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 py-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-0.5 text-[12px]">
                    <button
                      type="button"
                      onClick={() => setMcpMode("preset")}
                      className={`rounded-md px-3 py-1 transition-colors ${
                        mcpMode === "preset"
                          ? "bg-[var(--bg-elevated)] font-medium text-[var(--text-primary)]"
                          : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]"
                      }`}
                    >
                      From Preset
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setMcpMode("custom");
                        setMcpServerName((prev) =>
                          prev === selectedPresetId ? "" : prev
                        );
                      }}
                      className={`rounded-md px-3 py-1 transition-colors ${
                        mcpMode === "custom"
                          ? "bg-[var(--bg-elevated)] font-medium text-[var(--text-primary)]"
                          : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]"
                      }`}
                    >
                      Custom Server
                    </button>
                  </div>

                  {activeProjectRoot && (
                    <div className="inline-flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-0.5 text-[12px]">
                      <button
                        type="button"
                        onClick={() => setMcpScope("global")}
                        className={`rounded-md px-3 py-1 transition-colors ${
                          mcpScope === "global"
                            ? "bg-[var(--bg-elevated)] font-medium text-[var(--text-primary)]"
                            : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]"
                        }`}
                      >
                        Global
                      </button>
                      <button
                        type="button"
                        onClick={() => setMcpScope("project")}
                        className={`rounded-md px-3 py-1 transition-colors ${
                          mcpScope === "project"
                            ? "bg-[var(--bg-elevated)] font-medium text-[var(--text-primary)]"
                            : "text-[var(--text-muted)] hover:text-[var(--text-secondary)]"
                        }`}
                      >
                        Project .mcp.json
                      </button>
                    </div>
                  )}
                </div>

                {mcpMode === "preset" && (
                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Built-in Preset ({mcpData.presets.length} available)
                    </label>
                    <SelectMenu
                      value={selectedPresetId}
                      onChange={(value) => {
                        setSelectedPresetId(value);
                        setMcpServerName(value);
                      }}
                      ariaLabel="Select MCP preset"
                      triggerClassName="w-full h-9"
                      menuWidthClass="w-full"
                      options={mcpData.presets.map((p) => ({
                        value: p.id,
                        label: `${p.label} (${p.id})`,
                        description: `${p.category} · ${p.transport} — ${p.notes}`,
                      }))}
                    />
                  </div>
                )}

                <div>
                  <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                    Server Name
                  </label>
                  <input
                    type="text"
                    value={mcpServerName}
                    onChange={(e) => setMcpServerName(e.target.value)}
                    placeholder="e.g. blender, postgres, godot"
                    className={`${FIELD_CLASS} mono`}
                  />
                </div>

                {mcpMode === "custom" && (
                  <>
                    <div>
                      <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                        Transport
                      </label>
                      <SelectMenu
                        value={mcpTransport}
                        onChange={(val) =>
                          setMcpTransport(
                            val as "stdio" | "streamable_http" | "sse"
                          )
                        }
                        ariaLabel="Select MCP transport"
                        triggerClassName="w-full h-9"
                        menuWidthClass="w-full"
                        options={[
                          {
                            value: "stdio",
                            label: "stdio (Local subprocess)",
                            description: "Launch npx, uvx, python, node, etc.",
                          },
                          {
                            value: "streamable_http",
                            label: "Streamable HTTP",
                            description: "Modern HTTP MCP endpoint (/mcp).",
                          },
                          {
                            value: "sse",
                            label: "SSE (Server-Sent Events)",
                            description: "Legacy HTTP/SSE MCP endpoint.",
                          },
                        ]}
                      />
                    </div>

                    {mcpTransport === "stdio" ? (
                      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                        <div>
                          <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                            Command
                          </label>
                          <input
                            type="text"
                            value={mcpCommand}
                            onChange={(e) => setMcpCommand(e.target.value)}
                            placeholder="npx or uvx or python"
                            className={`${FIELD_CLASS} mono`}
                          />
                        </div>
                        <div>
                          <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                            Arguments (space-separated)
                          </label>
                          <input
                            type="text"
                            value={mcpArgsText}
                            onChange={(e) => setMcpArgsText(e.target.value)}
                            placeholder="-y @modelcontextprotocol/server-..."
                            className={`${FIELD_CLASS} mono`}
                          />
                        </div>
                      </div>
                    ) : (
                      <div>
                        <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                          Endpoint URL
                        </label>
                        <input
                          type="text"
                          value={mcpUrl}
                          onChange={(e) => setMcpUrl(e.target.value)}
                          placeholder="http://127.0.0.1:8080/mcp"
                          className={`${FIELD_CLASS} mono`}
                        />
                      </div>
                    )}
                  </>
                )}

                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      Env Variables (KEY=VALUE)
                    </label>
                    <textarea
                      rows={3}
                      value={mcpEnvText}
                      onChange={(e) => setMcpEnvText(e.target.value)}
                      placeholder="API_TOKEN=..."
                      className="orr-input mono w-full resize-y px-3 py-2 text-[12px]"
                    />
                  </div>
                  <div>
                    <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                      HTTP Headers (Key=Value)
                    </label>
                    <textarea
                      rows={3}
                      value={mcpHeadersText}
                      onChange={(e) => setMcpHeadersText(e.target.value)}
                      placeholder="Authorization=Bearer ..."
                      className="orr-input mono w-full resize-y px-3 py-2 text-[12px]"
                    />
                  </div>
                </div>
              </div>

              <div className="flex shrink-0 items-center justify-end border-t border-[var(--border-hairline)] px-6 py-3.5">
                <button
                  type="button"
                  disabled={busyAction === "mcp-add"}
                  onClick={() => void handleUpsertMcp()}
                  className="orr-btn-primary h-9 px-4 text-[12.5px]"
                >
                  <Plus className="h-3.5 w-3.5" />
                  {busyAction === "mcp-add"
                    ? "Saving..."
                    : mcpMode === "preset"
                      ? "Add Preset Server"
                      : "Save Custom Server"}
                </button>
              </div>
            </div>
          </div>
        )}
        </div>
      </div>
    </div>
  );
}



