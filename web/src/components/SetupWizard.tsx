import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Check,
  Cpu,
  Eye,
  EyeOff,
  Plug,
  RefreshCw,
  Rocket,
  ShieldCheck,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type {
  DiscoveredModelItem,
  MCPListPayload,
  PermissionProfileId,
  SandboxSettingsInfo,
  SettingsPayload,
} from "../types/orriven";
import { SelectMenu } from "./ui/SelectMenu";
import {
  PERMISSION_TOGGLES,
  buildModelSelectOptions,
} from "./ui/modelOptions";

type PermissionProfile = PermissionProfileId;

type WizardStep = 0 | 1 | 2 | 3 | 4;

const STEPS: { id: WizardStep; label: string; subtitle: string; icon: typeof ShieldCheck }[] = [
  {
    id: 0,
    label: "Permissions",
    subtitle: "Sandbox & host capabilities",
    icon: ShieldCheck,
  },
  {
    id: 1,
    label: "Provider",
    subtitle: "LLM backend & credentials",
    icon: Cpu,
  },
  {
    id: 2,
    label: "Models & Defaults",
    subtitle: "Tier routing & autonomy",
    icon: SlidersHorizontal,
  },
  {
    id: 3,
    label: "MCP & GitHub",
    subtitle: "Optional tools & repo auth",
    icon: Plug,
  },
  {
    id: 4,
    label: "Review & Launch",
    subtitle: "Sync CLI + Web runtime",
    icon: Rocket,
  },
];

interface SetupWizardProps {
  open: boolean;
  autoOpened: boolean;
  onCompleted: () => Promise<void> | void;
  onDismiss: () => void;
}

export function SetupWizard({
  open,
  autoOpened,
  onCompleted,
  onDismiss,
}: SetupWizardProps) {
  const [step, setStep] = useState<WizardStep>(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [settings, setSettings] = useState<SettingsPayload | null>(null);
  const [mcpData, setMcpData] = useState<MCPListPayload | null>(null);
  const [gitTokenConfigured, setGitTokenConfigured] = useState(false);

  // Step 1: Security & Permissions
  const [acknowledgedRisk, setAcknowledgedRisk] = useState(true);
  const [profileId, setProfileId] = useState<PermissionProfile>("full");
  const [sandbox, setSandbox] = useState<SandboxSettingsInfo | null>(null);

  // Step 2: Provider & Key
  const [providerId, setProviderId] = useState("gemini");
  const [apiKey, setApiKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [apiBase, setApiBase] = useState("");
  const [apiVersion, setApiVersion] = useState("");

  // Step 3: Models & Coordinator Defaults
  const [architectModel, setArchitectModel] = useState("");
  const [specialistModel, setSpecialistModel] = useState("");
  const [fastModel, setFastModel] = useState("");
  const [embeddingModel, setEmbeddingModel] = useState("");
  const [autonomy, setAutonomy] = useState<"auto" | "guarded" | "copilot">("auto");
  const [budgetUsd, setBudgetUsd] = useState<number>(5);
  const [discoveredModels, setDiscoveredModels] = useState<DiscoveredModelItem[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelFetchNote, setModelFetchNote] = useState<string | null>(null);

  // Step 4: Optional MCP presets & GitHub PAT
  const [selectedPresets, setSelectedPresets] = useState<string[]>([]);
  const [githubToken, setGithubToken] = useState("");
  const [showGithubToken, setShowGithubToken] = useState(false);

  const loadInitialState = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [s, mcp, gh] = await Promise.all([
        api.getSettings(),
        api.listMcp().catch(() => null),
        api.getGitAuth().catch(() => ({ token_configured: false, gh_cli_available: false })),
      ]);
      setSettings(s);
      setMcpData(mcp);
      setGitTokenConfigured(gh.token_configured);
      setSandbox(s.sandbox);
      setProfileId(s.setup?.permission_profile ?? "full");
      setAcknowledgedRisk(s.setup?.acknowledged_risk ?? true);
      setAutonomy(s.coordinator.autonomy);
      setBudgetUsd(s.coordinator.default_budget_usd);
      setArchitectModel(s.llm.architect.model);
      setSpecialistModel(s.llm.specialist.model);
      setFastModel(s.llm.fast_worker.model);
      setEmbeddingModel(s.llm.embedding_model);
      setApiBase(s.llm.architect.api_base ?? "");
      setApiVersion(s.llm.architect.api_version ?? "");

      const archPrefix = s.llm.architect.model.includes("/")
        ? s.llm.architect.model.split("/")[0]
        : "";
      const initialProvider =
        s.providers.find((p) => p.id === archPrefix)?.id ??
        s.providers.find((p) => p.configured)?.id ??
        "gemini";
      setProviderId(initialProvider);
      setStep(0);
      setApiKey("");
      setGithubToken("");
      setSelectedPresets([]);
      setModelFetchNote(null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to inspect configuration.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void loadInitialState();
    }
  }, [open, loadInitialState]);

  useEffect(() => {
    if (!open || autoOpened) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !saving) onDismiss();
    };
    document.addEventListener("keydown", onEsc);
    return () => document.removeEventListener("keydown", onEsc);
  }, [open, autoOpened, saving, onDismiss]);

  const selectedProvider = useMemo(
    () => settings?.providers.find((p) => p.id === providerId) ?? null,
    [settings, providerId]
  );

  const selectedProviderKeyStatus = useMemo(() => {
    if (!settings || !selectedProvider?.api_key_env) return null;
    return (
      settings.api_keys.find((k) => k.env_var === selectedProvider.api_key_env) ??
      null
    );
  }, [settings, selectedProvider]);

  const fetchModelsForSelection = useCallback(
    async (pid: string, keyVal: string, baseVal: string, notify = false) => {
      setModelsLoading(true);
      try {
        const res = await api.listProviderModels({
          provider: pid || undefined,
          api_key: keyVal.trim() || undefined,
          api_base: baseVal.trim() || undefined,
          live_only: true,
        });
        setDiscoveredModels(res.models);
        const liveCount = res.models.filter((m) => m.source === "live").length;
        const firstErr = res.providers.find((p) => p.error)?.error;
        if (notify) {
          setModelFetchNote(
            liveCount > 0
              ? `Retrieved ${liveCount} live model${liveCount === 1 ? "" : "s"}.`
              : firstErr
                ? `Could not fetch live models (${firstErr}) — type any custom model ID manually.`
                : "No live models returned — enter any custom model ID manually."
          );
        }
      } catch {
        if (notify) {
          setModelFetchNote("Could not reach endpoint; type a custom model ID manually.");
        }
      } finally {
        setModelsLoading(false);
      }
    },
    []
  );

  const handleChooseProfile = (nextId: PermissionProfile) => {
    setProfileId(nextId);
    const prof = settings?.permission_profiles?.find((p) => p.id === nextId);
    if (prof && sandbox) {
      setSandbox({ ...sandbox, ...prof.sandbox });
      setAutonomy(prof.default_autonomy);
    }
  };

  const handleChooseProvider = (nextId: string) => {
    setProviderId(nextId);
    setApiKey("");
    setModelFetchNote(null);
    const spec = settings?.providers.find((p) => p.id === nextId);
    if (!spec) return;
    setApiBase(spec.default_api_base ?? "");
    setApiVersion("");
    setArchitectModel("");
    setSpecialistModel("");
    setFastModel("");
  };

  const handleAdvanceStep = (targetStep: WizardStep) => {
    if (targetStep === 2 && providerId) {
      void fetchModelsForSelection(providerId, apiKey, apiBase, false);
    }
    setStep(targetStep);
  };

  const handleSubmit = async (skip = false) => {
    setSaving(true);
    setErrorMsg(null);
    try {
      await api.completeSetup({
        acknowledged_risk: acknowledgedRisk || skip,
        permission_profile: profileId,
        sandbox: sandbox ?? undefined,
        autonomy,
        default_budget_usd: Math.max(0, Number(budgetUsd) || 5),
        provider: skip ? undefined : providerId,
        api_key: skip ? undefined : apiKey.trim() || undefined,
        api_base: skip ? undefined : apiBase.trim() || undefined,
        api_version: skip ? undefined : apiVersion.trim() || undefined,
        architect_model: skip ? undefined : architectModel.trim() || undefined,
        specialist_model: skip ? undefined : specialistModel.trim() || undefined,
        fast_model: skip ? undefined : fastModel.trim() || undefined,
        embedding_model: skip ? undefined : embeddingModel.trim() || undefined,
        github_token: githubToken.trim() || undefined,
        mcp_presets: selectedPresets.length > 0 ? selectedPresets : undefined,
        skip,
      });
      await onCompleted();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save initial setup.");
    } finally {
      setSaving(false);
    }
  };

  if (!open) return null;

  const installedMcpNames = new Set((mcpData?.servers ?? []).map((s) => s.name));
  const starterPresets = (mcpData?.presets ?? []).slice(0, 10);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Orriven Initial Setup"
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
    >
      <div className="flex h-[min(680px,92vh)] w-full max-w-[960px] flex-col overflow-hidden rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-panel)] shadow-2xl">
        {/* Top Header */}
        <header className="flex shrink-0 items-center justify-between gap-4 border-b border-[var(--border-hairline)] px-6 py-4">
          <div className="flex items-center gap-3">
            <img
              src="/orriven-logo.png"
              alt=""
              aria-hidden="true"
              width={26}
              height={26}
              className="h-[26px] w-[26px] shrink-0 object-contain"
            />
            <div>
              <h2 className="text-[15px] font-semibold tracking-tight text-[var(--text-primary)]">
                Orriven Initial Setup
              </h2>
              <p className="text-[11.5px] text-[var(--text-secondary)]">
                Pick your permissions, provider, and models.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {autoOpened ? (
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleSubmit(true)}
                className="orr-btn-secondary h-8 px-3 text-[12px]"
              >
                Skip for now
              </button>
            ) : (
              <button
                type="button"
                aria-label="Close setup wizard"
                disabled={saving}
                onClick={onDismiss}
                className="orr-btn-secondary h-8 w-8 p-0"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
        </header>

        {/* Body */}
        <div className="grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[240px_minmax(0,1fr)]">
          {/* Left Step Rail */}
          <aside className="flex shrink-0 flex-row gap-1 overflow-x-auto border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3 md:flex-col md:border-b-0 md:border-r md:p-4">
            {STEPS.map((item) => {
              const Icon = item.icon;
              const active = step === item.id;
              const completed = step > item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => handleAdvanceStep(item.id)}
                  className={`flex shrink-0 items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors ${
                    active
                      ? "bg-[var(--accent-soft)] text-[var(--text-primary)] ring-1 ring-inset ring-[var(--accent-border)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <div
                    className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-lg text-[11px] font-semibold ${
                      active
                        ? "bg-[var(--accent)] text-white"
                        : completed
                          ? "bg-[var(--status-ok)]/15 text-[var(--status-ok)]"
                          : "bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                    }`}
                  >
                    {completed ? <Check className="h-3.5 w-3.5" /> : <Icon className="h-3.5 w-3.5" />}
                  </div>
                  <div className="min-w-0">
                    <div className="whitespace-nowrap text-[12.5px] font-medium">
                      {item.label}
                    </div>
                    <div className="hidden truncate text-[11px] text-[var(--text-muted)] md:block">
                      {item.subtitle}
                    </div>
                  </div>
                </button>
              );
            })}

            {settings && (
              <div className="mt-auto hidden rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-panel)] p-3 text-[11px] text-[var(--text-secondary)] md:block">
                <div className="font-semibold uppercase tracking-[0.06em] text-[var(--text-muted)]">
                  Shared Vault
                </div>
                <div className="mono mt-1 truncate text-[10.5px] text-[var(--text-primary)]">
                  {settings.paths.home_dir}
                </div>
                <div className="mt-1 text-[10.5px] text-[var(--text-muted)]">
                  Reads & writes <span className="mono">config.toml</span> +{" "}
                  <span className="mono">.env</span> for both CLI and Web UI.
                </div>
              </div>
            )}
          </aside>

          {/* Right Step Content */}
          <div className="min-h-0 overflow-y-auto p-6">
            {loading || !settings || !sandbox ? (
              <div className="flex h-full items-center justify-center text-[13px] text-[var(--text-secondary)]">
                Loading setup state...
              </div>
            ) : (
              <div className="space-y-5">
                {errorMsg && (
                  <div className="flex items-center justify-between gap-2 rounded-lg border border-[var(--status-error)]/30 bg-[var(--status-error)]/10 px-4 py-2.5 text-[12px] text-[var(--status-error)]">
                    <span>{errorMsg}</span>
                    <button
                      type="button"
                      onClick={() => setErrorMsg(null)}
                      className="rounded p-0.5 opacity-80 hover:opacity-100"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}

                {/* STEP 0: PERMISSIONS */}
                {step === 0 && (
                  <div className="space-y-5">
                    <div className="rounded-xl border border-[var(--status-warn)]/30 bg-[var(--status-warn)]/10 p-4">
                      <div className="flex items-start gap-3">
                        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--status-warn)]" />
                        <div className="space-y-2 text-[12px] text-[var(--text-secondary)]">
                          <div className="font-semibold text-[var(--text-primary)]">
                            Capabilities & Sandbox Briefing
                          </div>
                          <p>
                            Orriven orchestrates autonomous agents that can modify files in your workspace, execute shell commands, open browser tabs, control your desktop GUI when permitted, and call configured MCP integrations.
                          </p>
                          <label className="flex cursor-pointer items-center gap-2 pt-1 text-[12px] font-medium text-[var(--text-primary)]">
                            <input
                              type="checkbox"
                              checked={acknowledgedRisk}
                              onChange={(e) => setAcknowledgedRisk(e.target.checked)}
                              className="h-4 w-4 rounded accent-[var(--accent)]"
                            />
                            I understand these capabilities and want to choose my permission posture.
                          </label>
                        </div>
                      </div>
                    </div>

                    <div>
                      <h3 className="mb-2.5 text-[13px] font-semibold text-[var(--text-primary)]">
                        Choose Permission Profile
                      </h3>
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        {(settings.permission_profiles ?? []).map((prof) => {
                          const selected = profileId === prof.id;
                          return (
                            <button
                              key={prof.id}
                              type="button"
                              onClick={() => handleChooseProfile(prof.id)}
                              className={`flex flex-col rounded-xl border p-3.5 text-left transition-colors ${
                                selected
                                  ? "border-[var(--accent)] bg-[var(--accent-soft)]"
                                  : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:border-[var(--border-strong)]"
                              }`}
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                                  {prof.label}
                                </span>
                                <span className="mono rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-1.5 py-0.5 text-[10px] uppercase text-[var(--text-secondary)]">
                                  {prof.default_autonomy}
                                </span>
                              </div>
                              <p className="mt-1.5 text-[11.5px] leading-relaxed text-[var(--text-secondary)]">
                                {prof.description}
                              </p>
                            </button>
                          );
                        })}

                        <button
                          type="button"
                          onClick={() => setProfileId("custom")}
                          className={`flex flex-col rounded-xl border p-3.5 text-left transition-colors ${
                            profileId === "custom"
                              ? "border-[var(--accent)] bg-[var(--accent-soft)]"
                              : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:border-[var(--border-strong)]"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[13px] font-semibold text-[var(--text-primary)]">
                              Custom Permissions
                            </span>
                            <span className="mono rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)] px-1.5 py-0.5 text-[10px] uppercase text-[var(--text-secondary)]">
                              {sandbox.mode}
                            </span>
                          </div>
                          <p className="mt-1.5 text-[11.5px] leading-relaxed text-[var(--text-secondary)]">
                            Set each permission individually.
                          </p>
                        </button>
                      </div>
                    </div>

                    {profileId === "custom" && (
                      <div className="divide-y divide-[var(--border-hairline)] rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)]">
                        <div className="flex items-center justify-between gap-4 px-4 py-3">
                          <div>
                            <div className="text-[12.5px] font-medium text-[var(--text-primary)]">
                              Sandbox Mode
                            </div>
                            <div className="text-[11px] text-[var(--text-secondary)]">
                              Local workspace or isolated Docker container
                            </div>
                          </div>
                          <div className="w-48">
                            <SelectMenu
                              value={sandbox.mode}
                              onChange={(v) =>
                                setSandbox((prev) =>
                                  prev ? { ...prev, mode: v as "local" | "docker" } : prev
                                )
                              }
                              ariaLabel="Wizard sandbox mode"
                              triggerClassName="w-full h-8"
                              menuWidthClass="w-full"
                              options={[
                                { value: "local", label: "Local Workspace" },
                                { value: "docker", label: "Docker Container" },
                              ]}
                            />
                          </div>
                        </div>

                        {PERMISSION_TOGGLES.filter((t) => t.category !== "docker").map(
                          (toggle) => (
                            <div
                              key={toggle.key}
                              className="flex items-center justify-between gap-4 px-4 py-3"
                            >
                              <div className="min-w-0">
                                <div className="text-[12.5px] font-medium text-[var(--text-primary)]">
                                  {toggle.label}
                                </div>
                                <div className="text-[11px] text-[var(--text-secondary)]">
                                  {toggle.description}
                                </div>
                              </div>
                              <input
                                type="checkbox"
                                aria-label={toggle.label}
                                disabled={sandbox.mode === "docker" && toggle.key !== "allow_mcp"}
                                checked={Boolean(sandbox[toggle.key])}
                                onChange={(e) =>
                                  setSandbox((prev) =>
                                    prev ? { ...prev, [toggle.key]: e.target.checked } : prev
                                  )
                                }
                                className="h-4 w-4 shrink-0 accent-[var(--accent)]"
                              />
                            </div>
                          )
                        )}
                      </div>
                    )}
                  </div>
                )}

                {/* STEP 1: PROVIDER & CREDENTIALS */}
                {step === 1 && (
                  <div className="space-y-4">
                    <div>
                      <h3 className="text-[14px] font-semibold text-[var(--text-primary)]">
                        Choose Your Primary LLM Provider
                      </h3>
                      <p className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
                        Cloud, local, or inference APIs. Keys stay in <span className="mono">~/.orriven/.env</span>.
                      </p>
                    </div>

                    <div>
                      <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                        LLM Provider
                      </label>
                      <SelectMenu
                        value={providerId}
                        onChange={handleChooseProvider}
                        ariaLabel="Wizard LLM provider"
                        triggerClassName="w-full h-9"
                        menuWidthClass="w-full"
                        options={settings.providers.map((p) => ({
                          value: p.id,
                          label: `${p.label} (${p.id})`,
                          description: `${p.category} · ${
                            p.configured
                              ? "Key/endpoint already configured"
                              : p.requires_api_key
                                ? p.api_key_env ?? "Requires API key"
                                : "Local / keyless"
                          }`,
                          dotColor: p.configured
                            ? "var(--status-ok)"
                            : "var(--border-subtle)",
                        }))}
                      />
                    </div>

                    {selectedProvider?.requires_api_key && (
                      <div>
                        <div className="mb-1.5 flex items-center justify-between">
                          <label className="text-[12px] font-medium text-[var(--text-primary)]">
                            API Key ({selectedProvider.api_key_env})
                          </label>
                          {selectedProviderKeyStatus?.configured && (
                            <span className="mono text-[11px] text-[var(--status-ok)]">
                              Stored ({selectedProviderKeyStatus.masked})
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2">
                          <input
                            type="text"
                            autoComplete="off"
                            spellCheck={false}
                            value={apiKey}
                            onChange={(e) => setApiKey(e.target.value)}
                            placeholder={
                              selectedProviderKeyStatus?.configured
                                ? "Leave blank to keep existing key, or paste new key"
                                : `Paste ${selectedProvider.api_key_env ?? "API key"}`
                            }
                            className={`orr-input mono h-9 flex-1 px-3 text-[12.5px] ${
                              !showKey && apiKey ? "orr-secret-masked" : ""
                            }`}
                          />
                          <button
                            type="button"
                            aria-label="Toggle setup API key visibility"
                            onClick={() => setShowKey((v) => !v)}
                            className="orr-btn-secondary h-9 w-9 shrink-0 p-0"
                          >
                            {showKey ? (
                              <EyeOff className="h-4 w-4" />
                            ) : (
                              <Eye className="h-4 w-4" />
                            )}
                          </button>
                        </div>
                      </div>
                    )}

                    <div
                      className={`grid gap-3 ${
                        providerId === "azure"
                          ? "grid-cols-1 sm:grid-cols-2"
                          : "grid-cols-1"
                      }`}
                    >
                      <div>
                        <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                          API Base URL (Optional Override)
                        </label>
                        <input
                          type="text"
                          value={apiBase}
                          onChange={(e) => setApiBase(e.target.value)}
                          placeholder={
                            selectedProvider?.default_api_base ??
                            "Default provider endpoint"
                          }
                          className="orr-input mono h-9 w-full px-3 text-[12.5px]"
                        />
                      </div>
                      {providerId === "azure" && (
                        <div>
                          <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                            Azure API Version
                          </label>
                          <input
                            type="text"
                            value={apiVersion}
                            onChange={(e) => setApiVersion(e.target.value)}
                            placeholder="2024-10-21"
                            className="orr-input mono h-9 w-full px-3 text-[12.5px]"
                          />
                        </div>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-4 py-3">
                      <span className="text-[11.5px] text-[var(--text-secondary)]">
                        {modelFetchNote ??
                          "Optionally verify connectivity and retrieve live model IDs now."}
                      </span>
                      <button
                        type="button"
                        disabled={modelsLoading}
                        onClick={() =>
                          void fetchModelsForSelection(providerId, apiKey, apiBase, true)
                        }
                        className="orr-btn-secondary h-8 px-3 text-[12px]"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${modelsLoading ? "animate-spin" : ""}`}
                        />
                        Fetch Live Models
                      </button>
                    </div>
                  </div>
                )}

                {/* STEP 2: MODELS & COORDINATOR */}
                {step === 2 && (
                  <div className="space-y-5">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <h3 className="text-[14px] font-semibold text-[var(--text-primary)]">
                          Role Models & Coordinator Defaults
                        </h3>
                        <p className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
                          Pick models from connected providers or type any ID.
                        </p>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={modelsLoading}
                          onClick={() =>
                            void fetchModelsForSelection(providerId, apiKey, apiBase, true)
                          }
                          className="orr-btn-secondary h-8 px-3 text-[12px]"
                        >
                          <RefreshCw
                            className={`h-3.5 w-3.5 ${modelsLoading ? "animate-spin" : ""}`}
                          />
                          Refresh Models
                        </button>
                        <button
                          type="button"
                          disabled={modelsLoading}
                          onClick={() => void fetchModelsForSelection("", "", "", true)}
                          className="orr-btn-secondary h-8 px-3 text-[12px]"
                        >
                          Fetch All Working
                        </button>
                      </div>
                    </div>

                    {modelFetchNote && (
                      <div className="mono rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-2 text-[11px] text-[var(--text-secondary)]">
                        {modelFetchNote}
                      </div>
                    )}

                    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                      {[
                        {
                          label: "Architect Model",
                          ariaLabel: "Wizard architect model",
                          kind: "chat" as const,
                          value: architectModel,
                          onChange: setArchitectModel,
                        },
                        {
                          label: "Specialist Model",
                          ariaLabel: "Wizard specialist model",
                          kind: "chat" as const,
                          value: specialistModel,
                          onChange: setSpecialistModel,
                        },
                        {
                          label: "Fast Worker Model",
                          ariaLabel: "Wizard fast worker model",
                          kind: "chat" as const,
                          value: fastModel,
                          onChange: setFastModel,
                        },
                        {
                          label: "Embedding Model",
                          ariaLabel: "Wizard embedding model",
                          kind: "embedding" as const,
                          value: embeddingModel,
                          onChange: setEmbeddingModel,
                        },
                      ].map((tier, idx) => (
                        <div key={tier.label}>
                          <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                            {tier.label}
                          </label>
                          <SelectMenu
                            value={tier.value}
                            onChange={tier.onChange}
                            ariaLabel={tier.ariaLabel}
                            placeholder="Select live model or type ID..."
                            emptyLabel="No live models loaded — click Refresh Models or type a model ID above"
                            align={idx % 2 === 1 ? "right" : "left"}
                            searchable
                            allowCustomValue
                            searchPlaceholder="Filter models or type custom ID..."
                            triggerClassName="w-full h-9 mono"
                            menuWidthClass="min-w-[300px] max-w-[min(400px,78vw)]"
                            options={buildModelSelectOptions(
                              discoveredModels,
                              providerId,
                              tier.kind,
                              tier.value
                            )}
                          />
                        </div>
                      ))}
                    </div>

                    <div className="grid grid-cols-1 gap-4 border-t border-[var(--border-hairline)] pt-4 sm:grid-cols-2">
                      <div>
                        <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                          Default Autonomy Mode
                        </label>
                        <SelectMenu
                          value={autonomy}
                          onChange={(v) =>
                            setAutonomy(v as "auto" | "guarded" | "copilot")
                          }
                          ariaLabel="Wizard default autonomy"
                          placement="top"
                          triggerClassName="w-full h-9"
                          menuWidthClass="w-full"
                          options={[
                            {
                              value: "auto",
                              label: "Auto Apply",
                              description: "Run and apply verified changes automatically.",
                            },
                            {
                              value: "guarded",
                              label: "Guarded Review",
                              description: "Stage major edits and deletions for review.",
                            },
                            {
                              value: "copilot",
                              label: "Copilot Step-by-Step",
                              description: "Require approval before repo mutations.",
                            },
                          ]}
                        />
                      </div>

                      <div>
                        <label className="mb-1.5 block text-[12px] font-medium text-[var(--text-primary)]">
                          Default Run Budget (USD)
                        </label>
                        <input
                          type="number"
                          min={0}
                          step={0.5}
                          value={budgetUsd}
                          onChange={(e) =>
                            setBudgetUsd(Math.max(0, Number(e.target.value) || 0))
                          }
                          className="orr-input tabular h-9 w-full px-3 text-[12.5px]"
                        />
                      </div>
                    </div>
                  </div>
                )}

                {/* STEP 3: MCP & GITHUB */}
                {step === 3 && (
                  <div className="space-y-5">
                    <div>
                      <h3 className="text-[14px] font-semibold text-[var(--text-primary)]">
                        Optional Ecosystem Integrations
                      </h3>
                      <p className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
                        Optional MCP servers and GitHub access — editable anytime in Settings.
                      </p>
                    </div>

                    {starterPresets.length > 0 && (
                      <div>
                        <div className="mb-2 text-[12px] font-medium text-[var(--text-primary)]">
                          Starter MCP Presets
                        </div>
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                          {starterPresets.map((preset) => {
                            const alreadyInstalled = installedMcpNames.has(preset.id);
                            const checked =
                              alreadyInstalled || selectedPresets.includes(preset.id);
                            return (
                              <label
                                key={preset.id}
                                className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors ${
                                  checked
                                    ? "border-[var(--accent)] bg-[var(--accent-soft)]"
                                    : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:border-[var(--border-strong)]"
                                }`}
                              >
                                <input
                                  type="checkbox"
                                  disabled={alreadyInstalled}
                                  checked={checked}
                                  onChange={(e) =>
                                    setSelectedPresets((prev) =>
                                      e.target.checked
                                        ? [...prev, preset.id]
                                        : prev.filter((id) => id !== preset.id)
                                    )
                                  }
                                  className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--accent)]"
                                />
                                <div className="min-w-0">
                                  <div className="flex items-center gap-1.5">
                                    <span className="text-[12.5px] font-medium text-[var(--text-primary)]">
                                      {preset.label}
                                    </span>
                                    {alreadyInstalled && (
                                      <span className="mono text-[10px] text-[var(--status-ok)]">
                                        installed
                                      </span>
                                    )}
                                  </div>
                                  <div className="truncate text-[11px] text-[var(--text-muted)]">
                                    {preset.category} · {preset.notes}
                                  </div>
                                </div>
                              </label>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    <div className="border-t border-[var(--border-hairline)] pt-4">
                      <div className="mb-1.5 flex items-center justify-between">
                        <label className="text-[12px] font-medium text-[var(--text-primary)]">
                          GitHub Personal Access Token (Optional)
                        </label>
                        {gitTokenConfigured && (
                          <span className="mono text-[11px] text-[var(--status-ok)]">
                            Already set in ~/.orriven/.env
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-2">
                        <input
                          type="text"
                          autoComplete="off"
                          spellCheck={false}
                          value={githubToken}
                          onChange={(e) => setGithubToken(e.target.value)}
                          placeholder={
                            gitTokenConfigured
                              ? "Leave blank to keep stored GITHUB_TOKEN"
                              : "ghp_... (only needed for private GitHub clones/pushes)"
                          }
                          className={`orr-input mono h-9 flex-1 px-3 text-[12.5px] ${
                            !showGithubToken && githubToken ? "orr-secret-masked" : ""
                          }`}
                        />
                        <button
                          type="button"
                          aria-label="Toggle GitHub token visibility"
                          onClick={() => setShowGithubToken((v) => !v)}
                          className="orr-btn-secondary h-9 w-9 shrink-0 p-0"
                        >
                          {showGithubToken ? (
                            <EyeOff className="h-4 w-4" />
                          ) : (
                            <Eye className="h-4 w-4" />
                          )}
                        </button>
                      </div>
                    </div>
                  </div>
                )}

                {/* STEP 4: REVIEW & LAUNCH */}
                {step === 4 && (
                  <div className="space-y-4">
                    <div>
                      <h3 className="text-[14px] font-semibold text-[var(--text-primary)]">
                        Ready to Save & Launch
                      </h3>
                      <p className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
                        Writes directly to <span className="mono">{settings.paths.config_path}</span> for both CLI and Web UI.
                      </p>
                    </div>

                    <div className="divide-y divide-[var(--border-hairline)] rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] text-[12px]">
                      <div className="flex items-center justify-between px-4 py-2.5">
                        <span className="text-[var(--text-secondary)]">Permission Profile</span>
                        <span className="mono font-medium text-[var(--text-primary)]">
                          {profileId} ({sandbox.mode} · pc={String(sandbox.allow_pc_access)} · exec={String(sandbox.allow_pc_exec)} · gui={String(sandbox.allow_pc_desktop)})
                        </span>
                      </div>
                      <div className="flex items-center justify-between px-4 py-2.5">
                        <span className="text-[var(--text-secondary)]">Provider & Architect</span>
                        <span className="mono font-medium text-[var(--text-primary)]">
                          {selectedProvider?.label ?? providerId} · {architectModel}
                        </span>
                      </div>
                      <div className="flex items-center justify-between px-4 py-2.5">
                        <span className="text-[var(--text-secondary)]">Autonomy & Budget</span>
                        <span className="mono font-medium text-[var(--text-primary)]">
                          {autonomy} · ${budgetUsd.toFixed(2)}
                        </span>
                      </div>
                      <div className="flex items-center justify-between px-4 py-2.5">
                        <span className="text-[var(--text-secondary)]">MCP Presets</span>
                        <span className="mono text-[var(--text-primary)]">
                          {selectedPresets.length > 0
                            ? selectedPresets.join(", ")
                            : `${mcpData?.servers.length ?? 0} existing`}
                        </span>
                      </div>
                      {settings.checks && (
                        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
                          <span className="text-[var(--text-secondary)]">Host Environment</span>
                          <span className="mono text-[11px] text-[var(--text-secondary)]">
                            Git: {settings.checks.git_available ? "ready" : "missing"} · Docker:{" "}
                            {settings.checks.docker_available ? "ready" : "optional"} · MCP SDK:{" "}
                            {settings.checks.mcp_sdk ? "ready" : "optional"}
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Footer Controls */}
        <footer className="flex shrink-0 items-center justify-between gap-3 border-t border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-6 py-3.5">
          <div className="text-[11.5px] text-[var(--text-muted)]">
            {step === 0 && !acknowledgedRisk
              ? "Check the capabilities acknowledgment above to continue."
              : `Step ${step + 1} of ${STEPS.length}`}
          </div>

          <div className="flex items-center gap-2">
            {step > 0 && (
              <button
                type="button"
                disabled={saving}
                onClick={() => handleAdvanceStep((step - 1) as WizardStep)}
                className="orr-btn-secondary h-9 px-3.5 text-[12.5px]"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                Back
              </button>
            )}

            {step < 4 ? (
              <button
                type="button"
                disabled={loading || (step === 0 && !acknowledgedRisk)}
                onClick={() => handleAdvanceStep((step + 1) as WizardStep)}
                className="orr-btn-primary h-9 px-4 text-[12.5px]"
              >
                Next
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            ) : (
              <button
                type="button"
                disabled={saving || loading || !acknowledgedRisk}
                onClick={() => void handleSubmit(false)}
                className="orr-btn-primary h-9 px-4 text-[12.5px]"
              >
                <Check className="h-3.5 w-3.5" />
                {saving ? "Saving..." : "Complete Setup"}
              </button>
            )}
          </div>
        </footer>
      </div>
    </div>
  );
}
