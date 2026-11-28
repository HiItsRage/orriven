import * as Tabs from "@radix-ui/react-tabs";
import * as echarts from "echarts";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Coins,
  Cpu,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  X,
  XCircle,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type {
  BenchmarkRunRecord,
  DailyUsagePoint,
  LLMResilienceStatus,
  ModelUsageStat,
  ThemeMode,
  UsageOverviewPayload,
} from "../types/orriven";

interface MetricsBenchmarkViewProps {
  themeMode?: ThemeMode;
  liveKey?: string;
}

const PURPOSE_TONE: Record<string, string> = {
  chat: "var(--tone-sky)",
  planner: "var(--tone-violet)",
  worker: "var(--tone-emerald)",
  scorer: "var(--tone-amber)",
  benchmark: "var(--signal-teal)",
  compact: "var(--tone-rose)",
  memory: "var(--tone-violet)",
  general: "var(--text-secondary)",
};

function purposeColor(purpose: string): string {
  const key = purpose.toLowerCase();
  return PURPOSE_TONE[key] ?? "var(--accent)";
}

function latencyColor(ms: number): string {
  if (ms <= 0) return "var(--text-muted)";
  if (ms < 1200) return "var(--tone-emerald)";
  if (ms < 3500) return "var(--tone-amber)";
  return "var(--tone-rose)";
}

function fmtTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 10_000) return `${(n / 1_000).toFixed(1)}k`;
  return n.toLocaleString();
}

function splitModelName(modelId: string): { provider: string; name: string } {
  const idx = modelId.indexOf("/");
  if (idx <= 0) return { provider: "", name: modelId };
  return { provider: modelId.slice(0, idx), name: modelId.slice(idx + 1) };
}

function ModelTokensChart({
  models,
  daily,
  themeMode,
}: {
  models: ModelUsageStat[];
  daily: DailyUsagePoint[];
  themeMode?: ThemeMode;
}) {
  const modelChartRef = useRef<HTMLDivElement>(null);
  const dailyChartRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = modelChartRef.current;
    if (!el || models.length === 0) return;

    const styles = getComputedStyle(document.documentElement);
    const borderColor =
      styles.getPropertyValue("--border-hairline").trim() || "#222732";
    const mutedColor =
      styles.getPropertyValue("--text-muted").trim() || "#636e7e";
    const panelColor =
      styles.getPropertyValue("--bg-panel").trim() || "#101318";
    const textColor =
      styles.getPropertyValue("--text-primary").trim() || "#eceff4";
    const accentColor =
      styles.getPropertyValue("--accent").trim() || "#e07038";
    const skyColor =
      styles.getPropertyValue("--tone-sky").trim() || "#38bdf8";

    const chart = echarts.init(el);
    const topModels = models.slice(0, 10);
    const labels = topModels.map((m) => m.model.split("/").pop() || m.model);
    chart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        backgroundColor: panelColor,
        borderColor,
        textStyle: { color: textColor, fontSize: 12 },
      },
      legend: {
        top: 0,
        right: 8,
        textStyle: { color: textColor, fontSize: 11 },
      },
      grid: { top: 32, right: 16, bottom: 28, left: 54 },
      xAxis: {
        type: "category",
        data: labels,
        axisLine: { lineStyle: { color: borderColor } },
        axisLabel: { color: textColor, fontSize: 11 },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: borderColor } },
        axisLabel: { color: mutedColor, fontSize: 11 },
      },
      series: [
        {
          name: "Prompt",
          type: "bar",
          stack: "tokens",
          barMaxWidth: 36,
          itemStyle: { color: skyColor, borderRadius: [0, 0, 2, 2] },
          data: topModels.map((m) => m.prompt_tokens),
        },
        {
          name: "Completion",
          type: "bar",
          stack: "tokens",
          barMaxWidth: 36,
          itemStyle: { color: accentColor, borderRadius: [3, 3, 0, 0] },
          data: topModels.map((m) => m.completion_tokens),
        },
      ],
    });

    const obs = new ResizeObserver(() => chart.resize());
    obs.observe(el);
    return () => {
      obs.disconnect();
      chart.dispose();
    };
  }, [models, themeMode]);

  useEffect(() => {
    const el = dailyChartRef.current;
    if (!el || daily.length === 0) return;

    const styles = getComputedStyle(document.documentElement);
    const borderColor =
      styles.getPropertyValue("--border-hairline").trim() || "#222732";
    const mutedColor =
      styles.getPropertyValue("--text-muted").trim() || "#636e7e";
    const panelColor =
      styles.getPropertyValue("--bg-panel").trim() || "#101318";
    const textColor =
      styles.getPropertyValue("--text-primary").trim() || "#eceff4";
    const tealColor =
      styles.getPropertyValue("--signal-teal").trim() || "#2ec4b6";
    const emeraldColor =
      styles.getPropertyValue("--tone-emerald").trim() || "#34d399";

    const chart = echarts.init(el);
    chart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        backgroundColor: panelColor,
        borderColor,
        textStyle: { color: textColor, fontSize: 12 },
      },
      grid: { top: 26, right: 16, bottom: 28, left: 54 },
      xAxis: {
        type: "category",
        data: daily.map((d) => d.date.slice(5)),
        axisLine: { lineStyle: { color: borderColor } },
        axisLabel: { color: textColor, fontSize: 11 },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: borderColor } },
        axisLabel: { color: mutedColor, fontSize: 11 },
      },
      series: [
        {
          name: "Daily Tokens",
          type: "line",
          smooth: true,
          symbolSize: 6,
          lineStyle: { width: 2.5, color: tealColor },
          itemStyle: { color: emeraldColor },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: "rgba(46, 196, 182, 0.28)" },
              { offset: 1, color: "rgba(46, 196, 182, 0.0)" },
            ]),
          },
          data: daily.map((d) => d.total_tokens),
        },
      ],
    });

    const obs = new ResizeObserver(() => chart.resize());
    obs.observe(el);
    return () => {
      obs.disconnect();
      chart.dispose();
    };
  }, [daily, themeMode]);

  return (
    <div className="grid w-full grid-cols-1 divide-y divide-[var(--border-hairline)] border-b border-[var(--border-hairline)] lg:grid-cols-2 lg:divide-x lg:divide-y-0">
      <div className="px-6 py-4">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--tone-sky)]">
            Tokens by Model
          </span>
          <span className="mono text-[11px] text-[var(--text-secondary)]">
            <span style={{ color: "var(--tone-sky)" }}>prompt</span>
            {" · "}
            <span style={{ color: "var(--accent)" }}>completion</span>
          </span>
        </div>
        {models.length === 0 ? (
          <div className="flex h-[200px] items-center justify-center text-[12.5px] text-[var(--text-secondary)]">
            No model telemetry recorded yet.
          </div>
        ) : (
          <div ref={modelChartRef} className="h-[200px] w-full" />
        )}
      </div>

      <div className="px-6 py-4">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--signal-teal)]">
            Daily Token Throughput
          </span>
          <span className="mono text-[11px] text-[var(--text-secondary)]">
            {daily.length > 0 ? `${daily.length} active day(s)` : "30d window"}
          </span>
        </div>
        {daily.length === 0 ? (
          <div className="flex h-[200px] items-center justify-center text-[12.5px] text-[var(--text-secondary)]">
            No daily usage history yet.
          </div>
        ) : (
          <div ref={dailyChartRef} className="h-[200px] w-full" />
        )}
      </div>
    </div>
  );
}

export function MetricsBenchmarkView({
  themeMode,
  liveKey,
}: MetricsBenchmarkViewProps) {
  const [overview, setOverview] = useState<UsageOverviewPayload | null>(null);
  const [resilience, setResilience] = useState<LLMResilienceStatus | null>(null);
  const [benchmarks, setBenchmarks] = useState<BenchmarkRunRecord[]>([]);
  const [selectedModels, setSelectedModels] = useState<string[]>([]);
  const [customModel, setCustomModel] = useState("");
  const [benchPrompt, setBenchPrompt] = useState(
    "Explain the CAP theorem in 3 concise bullet points with a concrete example."
  );
  const [benchSystem, setBenchSystem] = useState(
    "You are a concise engineering assistant."
  );
  const [benchExpected, setBenchExpected] = useState("");
  const [loadingUsage, setLoadingUsage] = useState(false);
  const [runningBench, setRunningBench] = useState(false);
  const [latestBench, setLatestBench] = useState<BenchmarkRunRecord | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [availableCandidates, setAvailableCandidates] = useState<string[]>([]);
  const [fetchingLive, setFetchingLive] = useState(false);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<string | null>(null);

  const loadData = useCallback(async (quiet = false) => {
    if (!quiet) {
      setLoadingUsage(true);
    }
    setErrorMsg(null);
    try {
      const [ov, bm, res] = await Promise.all([
        api.getUsageOverview(30),
        api.listBenchmarks(),
        api.getResilienceStatus().catch(() => null),
      ]);
      setOverview(ov);
      setBenchmarks(bm.recent);
      setLatestBench((prev) => prev ?? bm.recent[0] ?? null);
      if (res) setResilience(res);
      setLastUpdatedAt(new Date().toTimeString().slice(0, 8));
      const defaults = bm.default_models;
      setAvailableCandidates((prev) => {
        const merged = [...defaults];
        for (const m of ov.models) {
          if (!merged.includes(m.model)) merged.push(m.model);
        }
        for (const p of prev) {
          if (!merged.includes(p)) merged.push(p);
        }
        return merged;
      });
      setSelectedModels((prev) => (prev.length > 0 ? prev : defaults));
    } catch (err) {
      if (!quiet) {
        setErrorMsg(
          err instanceof Error ? err.message : "Failed to load metrics & benchmark data."
        );
      }
    } finally {
      if (!quiet) {
        setLoadingUsage(false);
      }
    }
  }, []);

  // Refresh immediately on mount and whenever active chat/run telemetry changes
  useEffect(() => {
    void loadData(Boolean(overview));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadData, liveKey]);

  // Live updates every 3s while the Metrics tab is open & visible
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden") {
        void loadData(true);
      }
    }, 3000);
    return () => window.clearInterval(timer);
  }, [loadData]);

  // Smooth 1s countdown tick for active rate-limit / offline cooldowns
  useEffect(() => {
    if (!resilience || resilience.cooldowns.length === 0) return;
    const tick = window.setInterval(() => {
      setResilience((prev) => {
        if (!prev || prev.cooldowns.length === 0) return prev;
        return {
          ...prev,
          cooldowns: prev.cooldowns
            .map((c) => ({ ...c, remaining_s: Math.max(0, +(c.remaining_s - 1).toFixed(1)) }))
            .filter((c) => c.remaining_s > 0),
        };
      });
    }, 1000);
    return () => window.clearInterval(tick);
  }, [resilience?.cooldowns.length]);

  const toggleModel = (model: string) => {
    setSelectedModels((prev) =>
      prev.includes(model) ? prev.filter((m) => m !== model) : [...prev, model]
    );
  };

  const addCustomModel = () => {
    const trimmed = customModel.trim();
    if (!trimmed) return;
    if (!availableCandidates.includes(trimmed)) {
      setAvailableCandidates((prev) => [...prev, trimmed]);
    }
    if (!selectedModels.includes(trimmed)) {
      setSelectedModels((prev) => [...prev, trimmed]);
    }
    setCustomModel("");
  };

  const handleRunBenchmark = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!benchPrompt.trim()) return;
    setRunningBench(true);
    setErrorMsg(null);
    try {
      const record = await api.runBenchmark({
        prompt: benchPrompt.trim(),
        models: selectedModels,
        system_prompt: benchSystem.trim() || undefined,
        expected_substring: benchExpected.trim() || null,
      });
      setLatestBench(record);
      setBenchmarks((prev) => [record, ...prev]);
      const ov = await api.getUsageOverview(30);
      setOverview(ov);
      setLastUpdatedAt(new Date().toTimeString().slice(0, 8));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Benchmark failed.");
    } finally {
      setRunningBench(false);
    }
  };

  const totals = overview?.totals ?? {
    calls: 0,
    prompt_tokens: 0,
    completion_tokens: 0,
    total_tokens: 0,
    cost_usd: 0,
    avg_latency_ms: 0,
    avg_tokens_per_sec: 0,
  };
  const maxModelTokens = Math.max(
    1,
    ...(overview?.models ?? []).map((m) => m.total_tokens)
  );
  const activeCooldowns = resilience?.cooldowns ?? [];

  return (
    <div className="flex h-full min-h-0 w-full flex-col overflow-auto bg-[var(--bg-canvas)]">
      {/* Top Observatory Header Bar — flat, edge-to-edge */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-hairline)] px-6 py-4">
        <div>
          <h2 className="text-[16px] font-semibold tracking-tight text-[var(--text-primary)]">
            Token Metrics &amp; Model Benchmark Lab
          </h2>
          <p className="text-[12px] text-[var(--text-secondary)]">
            Token usage, latency, cost, and model benchmarks.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <span
            data-testid="metrics-live-badge"
            className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--signal-teal)]"
          >
            <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--signal-teal)]" />
            <span>Live</span>
            {lastUpdatedAt && (
              <span className="mono tabular text-[var(--text-muted)]">
                · {lastUpdatedAt}
              </span>
            )}
          </span>
          <button
            type="button"
            onClick={() => void loadData(false)}
            disabled={loadingUsage}
            className="orr-btn-secondary h-8 px-3 text-[12px]"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingUsage ? "animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="flex items-center justify-between border-b border-[var(--status-error)]/30 bg-[var(--status-error)]/10 px-6 py-2.5 text-[12px] text-[var(--status-error)]">
          <span>{errorMsg}</span>
          <button type="button" onClick={() => setErrorMsg(null)}>
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <Tabs.Root defaultValue="usage" className="flex flex-1 flex-col">
        <Tabs.List className="flex w-full items-center gap-2 border-b border-[var(--border-hairline)] px-6">
          <Tabs.Trigger
            value="usage"
            className="border-b-2 border-transparent px-3 py-2.5 text-[12.5px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
          >
            Usage &amp; Cost Analytics
          </Tabs.Trigger>
          <Tabs.Trigger
            value="benchmark"
            className="border-b-2 border-transparent px-3 py-2.5 text-[12.5px] font-medium text-[var(--text-secondary)] transition-colors hover:text-[var(--text-primary)] data-[state=active]:border-[var(--accent)] data-[state=active]:text-[var(--text-primary)]"
          >
            Benchmark &amp; Compare Models
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="usage" className="flex-1">
          {/* Flat Full-Width KPI Strip */}
          <div className="grid w-full grid-cols-2 divide-y divide-[var(--border-hairline)] border-b border-[var(--border-hairline)] lg:grid-cols-4 lg:divide-x lg:divide-y-0">
            <div className="px-6 py-4">
              <div className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-[var(--text-secondary)]">
                <Cpu className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
                <span>Total Tokens (30d)</span>
              </div>
              <div
                className="mono tabular mt-1.5 text-[24px] font-semibold leading-none"
                style={{ color: "var(--signal-teal)" }}
              >
                {fmtTokens(totals.total_tokens)}
              </div>
              <div className="mono tabular mt-1.5 text-[11.5px] text-[var(--text-secondary)]">
                <span style={{ color: "var(--tone-sky)" }}>
                  {fmtTokens(totals.prompt_tokens)} in
                </span>
                {" · "}
                <span style={{ color: "var(--accent)" }}>
                  {fmtTokens(totals.completion_tokens)} out
                </span>
              </div>
            </div>

            <div className="px-6 py-4">
              <div className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-[var(--text-secondary)]">
                <Coins className="h-3.5 w-3.5 text-[var(--accent)]" />
                <span>Estimated Spend</span>
              </div>
              <div
                className="mono tabular mt-1.5 text-[24px] font-semibold leading-none"
                style={{ color: "var(--accent)" }}
              >
                ${totals.cost_usd.toFixed(4)}
              </div>
              <div className="mono tabular mt-1.5 text-[11.5px] text-[var(--text-secondary)]">
                Across{" "}
                <span style={{ color: "var(--tone-violet)" }}>
                  {totals.calls.toLocaleString()}
                </span>{" "}
                LLM requests
              </div>
            </div>

            <div className="px-6 py-4">
              <div className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-[var(--text-secondary)]">
                <Clock className="h-3.5 w-3.5" style={{ color: "var(--tone-sky)" }} />
                <span>Avg Request Latency</span>
              </div>
              <div
                className="mono tabular mt-1.5 text-[24px] font-semibold leading-none"
                style={{ color: "var(--tone-sky)" }}
              >
                {Math.round(totals.avg_latency_ms)} ms
              </div>
              <div className="mono tabular mt-1.5 text-[11.5px] text-[var(--text-secondary)]">
                <span style={{ color: "var(--tone-violet)" }}>
                  {overview?.models.length ?? 0} model(s)
                </span>{" "}
                active
              </div>
            </div>

            <div className="px-6 py-4">
              <div className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-[var(--text-secondary)]">
                <Zap className="h-3.5 w-3.5" style={{ color: "var(--tone-emerald)" }} />
                <span>Output Throughput</span>
              </div>
              <div
                className="mono tabular mt-1.5 text-[24px] font-semibold leading-none"
                style={{ color: "var(--tone-emerald)" }}
              >
                {totals.avg_tokens_per_sec.toFixed(1)} tok/s
              </div>
              <div className="mono tabular mt-1.5 text-[11.5px] text-[var(--text-secondary)]">
                <span style={{ color: "var(--tone-amber)" }}>
                  {overview?.top_runs.length ?? 0} recent
                </span>{" "}
                task run(s)
              </div>
            </div>
          </div>

          {/* Live Cooldowns & Retry Circuit Breakers (when active) */}
          {activeCooldowns.length > 0 && (
            <div className="flex flex-wrap items-center gap-4 border-b border-[var(--border-hairline)] bg-[var(--status-warn)]/5 px-6 py-2.5 text-[12px]">
              <span className="inline-flex items-center gap-1.5 font-semibold text-[var(--tone-amber)]">
                <AlertTriangle className="h-3.5 w-3.5" />
                Active Model Cooldowns
              </span>
              {activeCooldowns.map((cd) => (
                <span
                  key={cd.model}
                  className="mono inline-flex items-center gap-2 text-[11.5px]"
                >
                  <span className="text-[var(--text-primary)]">{cd.model}</span>
                  <span style={{ color: "var(--tone-rose)" }}>({cd.kind})</span>
                  <span className="tabular font-semibold text-[var(--tone-amber)]">
                    retry in {cd.remaining_s}s
                  </span>
                </span>
              ))}
            </div>
          )}

          {/* Full-Width Visualization Band */}
          <ModelTokensChart
            models={overview?.models ?? []}
            daily={overview?.daily ?? []}
            themeMode={themeMode}
          />

          {/* Full-Width Per-Model Breakdown */}
          <div className="border-b border-[var(--border-hairline)]">
            <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-6 py-3">
              <span className="text-[12.5px] font-semibold text-[var(--text-primary)]">
                Per-Model Breakdown
              </span>
              <span className="mono text-[11px] text-[var(--text-muted)]">
                {overview?.models.length ?? 0} model(s) tracked
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[12.5px]">
                <thead className="border-b border-[var(--border-hairline)] text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                  <tr>
                    <th className="px-6 py-2.5 font-medium">Model</th>
                    <th className="px-3 py-2.5 text-right font-medium">Calls</th>
                    <th className="px-3 py-2.5 text-right font-medium">Prompt</th>
                    <th className="px-3 py-2.5 text-right font-medium">Completion</th>
                    <th className="px-3 py-2.5 text-right font-medium">Total</th>
                    <th className="px-3 py-2.5 text-right font-medium">Share</th>
                    <th className="px-3 py-2.5 text-right font-medium">Cost</th>
                    <th className="px-3 py-2.5 text-right font-medium">Avg Latency</th>
                    <th className="px-6 py-2.5 text-right font-medium">Tok/s</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {(overview?.models ?? []).length === 0 ? (
                    <tr>
                      <td
                        colSpan={9}
                        className="px-6 py-7 text-center text-[12.5px] text-[var(--text-secondary)]"
                      >
                        Send a message, run a task, or launch a benchmark to populate live model telemetry.
                      </td>
                    </tr>
                  ) : (
                    (overview?.models ?? []).map((m) => {
                      const { provider, name } = splitModelName(m.model);
                      const pct = Math.max(
                        4,
                        Math.round((m.total_tokens / maxModelTokens) * 100)
                      );
                      return (
                        <tr
                          key={m.model}
                          className="transition-colors hover:bg-[var(--bg-hover)]/45"
                        >
                          <td className="mono px-6 py-2.5 font-medium">
                            {provider && (
                              <span className="text-[var(--text-muted)]">{provider}/</span>
                            )}
                            <span className="text-[var(--text-primary)]">{name}</span>
                          </td>
                          <td
                            className="mono tabular px-3 py-2.5 text-right font-medium"
                            style={{ color: "var(--tone-violet)" }}
                          >
                            {m.calls}
                          </td>
                          <td
                            className="mono tabular px-3 py-2.5 text-right"
                            style={{ color: "var(--tone-sky)" }}
                          >
                            {m.prompt_tokens.toLocaleString()}
                          </td>
                          <td
                            className="mono tabular px-3 py-2.5 text-right"
                            style={{ color: "var(--accent)" }}
                          >
                            {m.completion_tokens.toLocaleString()}
                          </td>
                          <td className="mono tabular px-3 py-2.5 text-right font-semibold text-[var(--text-primary)]">
                            {m.total_tokens.toLocaleString()}
                          </td>
                          <td className="px-3 py-2.5">
                            <div className="ml-auto h-1.5 w-20 overflow-hidden rounded-full bg-[var(--border-hairline)]">
                              <div
                                className="h-full rounded-full"
                                style={{
                                  width: `${pct}%`,
                                  background:
                                    "linear-gradient(90deg, var(--tone-sky), var(--signal-teal))",
                                }}
                              />
                            </div>
                          </td>
                          <td
                            className="mono tabular px-3 py-2.5 text-right font-medium"
                            style={{ color: "var(--signal-teal)" }}
                          >
                            ${m.cost_usd.toFixed(4)}
                          </td>
                          <td
                            className="mono tabular px-3 py-2.5 text-right font-medium"
                            style={{ color: latencyColor(m.avg_latency_ms) }}
                          >
                            {Math.round(m.avg_latency_ms)} ms
                          </td>
                          <td
                            className="mono tabular px-6 py-2.5 text-right font-semibold"
                            style={{ color: "var(--tone-emerald)" }}
                          >
                            {m.avg_tokens_per_sec.toFixed(1)}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* Full-Width Split: Stage / Purpose & Per-Task Run Usage */}
          <div className="grid w-full grid-cols-1 divide-y divide-[var(--border-hairline)] border-b border-[var(--border-hairline)] lg:grid-cols-2 lg:divide-x lg:divide-y-0">
            <div>
              <div className="border-b border-[var(--border-hairline)] px-6 py-3 text-[12.5px] font-semibold text-[var(--text-primary)]">
                Usage by Stage / Purpose
              </div>
              <table className="w-full border-collapse text-left text-[12px]">
                <thead className="border-b border-[var(--border-hairline)] text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                  <tr>
                    <th className="px-6 py-2 font-medium">Stage</th>
                    <th className="px-3 py-2 text-right font-medium">Calls</th>
                    <th className="px-3 py-2 text-right font-medium">Tokens</th>
                    <th className="px-6 py-2 text-right font-medium">Cost</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {(overview?.by_purpose ?? []).length === 0 ? (
                    <tr>
                      <td
                        colSpan={4}
                        className="px-6 py-6 text-center text-[var(--text-secondary)]"
                      >
                        No request stage data yet.
                      </td>
                    </tr>
                  ) : (
                    (overview?.by_purpose ?? []).map((p) => (
                      <tr
                        key={p.purpose}
                        className="transition-colors hover:bg-[var(--bg-hover)]/45"
                      >
                        <td className="mono px-6 py-2 font-medium">
                          <span
                            className="inline-flex items-center gap-1.5"
                            style={{ color: purposeColor(p.purpose) }}
                          >
                            <span
                              className="h-1.5 w-1.5 rounded-full"
                              style={{ backgroundColor: purposeColor(p.purpose) }}
                            />
                            {p.purpose}
                          </span>
                        </td>
                        <td
                          className="mono tabular px-3 py-2 text-right"
                          style={{ color: "var(--tone-violet)" }}
                        >
                          {p.calls}
                        </td>
                        <td
                          className="mono tabular px-3 py-2 text-right font-medium"
                          style={{ color: "var(--tone-sky)" }}
                        >
                          {p.total_tokens.toLocaleString()}
                        </td>
                        <td
                          className="mono tabular px-6 py-2 text-right font-medium"
                          style={{ color: "var(--signal-teal)" }}
                        >
                          ${p.cost_usd.toFixed(4)}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            <div>
              <div className="border-b border-[var(--border-hairline)] px-6 py-3 text-[12.5px] font-semibold text-[var(--text-primary)]">
                Per-Task Run Usage
              </div>
              <table className="w-full border-collapse text-left text-[12px]">
                <thead className="border-b border-[var(--border-hairline)] text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                  <tr>
                    <th className="px-6 py-2 font-medium">Task Goal</th>
                    <th className="px-3 py-2 text-right font-medium">Tokens</th>
                    <th className="px-6 py-2 text-right font-medium">Cost</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {(overview?.top_runs ?? []).length === 0 ? (
                    <tr>
                      <td
                        colSpan={3}
                        className="px-6 py-6 text-center text-[var(--text-secondary)]"
                      >
                        No task runs recorded yet.
                      </td>
                    </tr>
                  ) : (
                    (overview?.top_runs ?? []).slice(0, 8).map((r) => (
                      <tr
                        key={r.task_run_id}
                        className="transition-colors hover:bg-[var(--bg-hover)]/45"
                      >
                        <td className="max-w-[360px] truncate px-6 py-2 text-[var(--text-primary)]">
                          {r.goal}
                        </td>
                        <td
                          className="mono tabular px-3 py-2 text-right font-medium"
                          style={{ color: "var(--tone-sky)" }}
                        >
                          {r.total_tokens.toLocaleString()}
                        </td>
                        <td
                          className="mono tabular px-6 py-2 text-right font-medium"
                          style={{ color: "var(--accent)" }}
                        >
                          ${r.spent_usd.toFixed(4)}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* Full-Width Recent Per-Request LLM Telemetry Stream */}
          <div>
            <div className="border-b border-[var(--border-hairline)] px-6 py-3 text-[12.5px] font-semibold text-[var(--text-primary)]">
              Recent Per-Request LLM Telemetry
            </div>
            <div className="max-h-[300px] overflow-auto">
              <table className="w-full border-collapse text-left text-[12px]">
                <thead className="sticky top-0 border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                  <tr>
                    <th className="px-6 py-2 font-medium">Time</th>
                    <th className="px-3 py-2 font-medium">Purpose</th>
                    <th className="px-3 py-2 font-medium">Model</th>
                    <th className="px-3 py-2 text-right font-medium">In / Out</th>
                    <th className="px-3 py-2 text-right font-medium">Cost</th>
                    <th className="px-6 py-2 text-right font-medium">Latency</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-hairline)]">
                  {(overview?.recent_requests ?? []).length === 0 ? (
                    <tr>
                      <td
                        colSpan={6}
                        className="px-6 py-6 text-center text-[var(--text-secondary)]"
                      >
                        No individual requests recorded yet.
                      </td>
                    </tr>
                  ) : (
                    (overview?.recent_requests ?? []).map((req) => {
                      const { provider, name } = splitModelName(req.model);
                      return (
                        <tr
                          key={req.request_id}
                          className="transition-colors hover:bg-[var(--bg-hover)]/45"
                        >
                          <td className="mono tabular px-6 py-2 text-[var(--text-muted)]">
                            {req.created_at.slice(11, 19)}
                          </td>
                          <td
                            className="mono px-3 py-2 font-medium"
                            style={{ color: purposeColor(req.purpose) }}
                          >
                            {req.purpose}
                          </td>
                          <td className="mono px-3 py-2">
                            {provider && (
                              <span className="text-[var(--text-muted)]">{provider}/</span>
                            )}
                            <span className="text-[var(--text-primary)]">{name}</span>
                          </td>
                          <td className="mono tabular px-3 py-2 text-right">
                            <span style={{ color: "var(--tone-sky)" }}>
                              {req.prompt_tokens}↑
                            </span>{" "}
                            <span style={{ color: "var(--accent)" }}>
                              {req.completion_tokens}↓
                            </span>
                          </td>
                          <td
                            className="mono tabular px-3 py-2 text-right font-medium"
                            style={{ color: "var(--signal-teal)" }}
                          >
                            ${req.cost_usd.toFixed(4)}
                          </td>
                          <td
                            className="mono tabular px-6 py-2 text-right font-medium"
                            style={{ color: latencyColor(req.latency_ms) }}
                          >
                            {Math.round(req.latency_ms)} ms
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </Tabs.Content>

        <Tabs.Content value="benchmark" className="flex-1">
          {/* Flat Full-Width Benchmark Runner */}
          <form
            onSubmit={handleRunBenchmark}
            className="space-y-4 border-b border-[var(--border-hairline)] px-6 py-5"
          >
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-[12px] font-semibold uppercase tracking-wider text-[var(--signal-teal)]">
                  Target Models to Test
                </div>
                <button
                  type="button"
                  disabled={fetchingLive}
                  onClick={async () => {
                    setFetchingLive(true);
                    try {
                      const res = await api.listProviderModels({ live_only: true });
                      const liveChat = res.models
                        .filter((m) => m.kind === "chat" && m.source === "live")
                        .map((m) => m.id);
                      if (liveChat.length > 0) {
                        setAvailableCandidates((prev) => {
                          const next = [...prev];
                          for (const id of liveChat) {
                            if (!next.includes(id)) next.push(id);
                          }
                          return next;
                        });
                      }
                    } catch {
                      // Leave manual selection intact if discovery fails
                    } finally {
                      setFetchingLive(false);
                    }
                  }}
                  className="orr-btn-secondary h-7 gap-1 px-2.5 text-[11px]"
                >
                  <RefreshCw className={`h-3 w-3 ${fetchingLive ? "animate-spin" : ""}`} />
                  <span>{fetchingLive ? "Fetching..." : "Fetch Working Live Models"}</span>
                </button>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {availableCandidates.map((m) => {
                  const active = selectedModels.includes(m);
                  return (
                    <button
                      key={m}
                      type="button"
                      onClick={() => toggleModel(m)}
                      className={`mono rounded-md border px-2.5 py-1 text-[11.5px] transition-colors ${
                        active
                          ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-[var(--border-hairline)] bg-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      {m}
                    </button>
                  );
                })}
              </div>
              <div className="flex items-center gap-2 pt-1">
                <input
                  type="text"
                  value={customModel}
                  onChange={(e) => setCustomModel(e.target.value)}
                  placeholder="Add provider/model ID (e.g. openai/gpt-4o, ollama/qwen2.5:7b)..."
                  className="orr-input h-8 flex-1 px-2.5 text-[12px]"
                />
                <button
                  type="button"
                  onClick={addCustomModel}
                  className="orr-btn-secondary h-8 px-3 text-[12px]"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>Add model</span>
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div>
                <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                  System Prompt
                </label>
                <input
                  type="text"
                  value={benchSystem}
                  onChange={(e) => setBenchSystem(e.target.value)}
                  className="orr-input h-8 w-full px-2.5 text-[12px]"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                  Expected Output Contains (optional pass/fail check)
                </label>
                <input
                  type="text"
                  value={benchExpected}
                  onChange={(e) => setBenchExpected(e.target.value)}
                  placeholder="e.g. consistency"
                  className="orr-input h-8 w-full px-2.5 text-[12px]"
                />
              </div>
            </div>

            <div>
              <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                Evaluation Prompt
              </label>
              <textarea
                rows={3}
                value={benchPrompt}
                onChange={(e) => setBenchPrompt(e.target.value)}
                className="orr-input w-full resize-y p-2.5 text-[12.5px]"
                placeholder="Enter a prompt to run concurrently across all selected models..."
              />
            </div>

            <div className="flex items-center justify-between">
              <span className="text-[11.5px] text-[var(--text-secondary)]">
                Selected{" "}
                <span className="font-semibold text-[var(--accent)]">
                  {selectedModels.length}
                </span>{" "}
                model(s) · executes concurrently
              </span>
              <button
                type="submit"
                disabled={runningBench || !benchPrompt.trim()}
                className="orr-btn-primary h-8 px-4 text-[12px]"
              >
                {runningBench ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                <span>{runningBench ? "Running benchmark..." : "Run Benchmark"}</span>
              </button>
            </div>
          </form>

          {latestBench && (
            <div className="border-b border-[var(--border-hairline)]">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-6 py-3">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-[var(--text-primary)]">
                  <Activity className="h-4 w-4 text-[var(--signal-teal)]" />
                  <span>Benchmark Results</span>
                </div>
                <div className="flex flex-wrap items-center gap-3 text-[11.5px]">
                  {latestBench.fastest_model && (
                    <span className="font-medium text-[var(--tone-emerald)]">
                      Fastest: {latestBench.fastest_model}
                    </span>
                  )}
                  {latestBench.cheapest_model && (
                    <span className="font-medium text-[var(--signal-teal)]">
                      Lowest cost: {latestBench.cheapest_model}
                    </span>
                  )}
                  <span className="mono text-[var(--text-secondary)]">
                    {latestBench.passed_count}/{latestBench.total_models} passed
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-1 divide-y divide-[var(--border-hairline)] md:grid-cols-2 md:divide-x md:divide-y-0">
                {latestBench.results.map((res) => (
                  <div key={res.model} className="flex flex-col px-6 py-4">
                    <div className="mb-1.5 flex items-center justify-between gap-2">
                      <span className="mono truncate text-[13px] font-semibold text-[var(--text-primary)]">
                        {res.model}
                      </span>
                      <span className="inline-flex items-center gap-1 text-[11px]">
                        {res.status === "ok" && res.matched_expected !== false ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-[var(--status-ok)]" />
                        ) : (
                          <XCircle className="h-3.5 w-3.5 text-[var(--status-error)]" />
                        )}
                        <span
                          className="mono uppercase"
                          style={{
                            color:
                              res.status === "ok"
                                ? "var(--tone-emerald)"
                                : "var(--tone-rose)",
                          }}
                        >
                          {res.status}
                        </span>
                      </span>
                    </div>

                    <div className="mono tabular mb-2.5 flex flex-wrap gap-3 text-[11.5px]">
                      <span style={{ color: latencyColor(res.latency_ms) }}>
                        {Math.round(res.latency_ms)} ms
                      </span>
                      <span style={{ color: "var(--tone-emerald)" }}>
                        {res.tokens_per_sec.toFixed(1)} tok/s
                      </span>
                      <span>
                        <span style={{ color: "var(--tone-sky)" }}>
                          {res.prompt_tokens}↑
                        </span>{" "}
                        <span style={{ color: "var(--accent)" }}>
                          {res.completion_tokens}↓
                        </span>{" "}
                        <span className="text-[var(--text-muted)]">
                          ({res.total_tokens} tok)
                        </span>
                      </span>
                      <span style={{ color: "var(--signal-teal)" }}>
                        ${res.cost_usd.toFixed(4)}
                      </span>
                    </div>

                    <div className="max-h-44 flex-1 overflow-auto whitespace-pre-wrap border-l-2 border-[var(--border-subtle)] pl-3 text-[12px] leading-relaxed text-[var(--text-secondary)]">
                      {res.status === "ok"
                        ? res.output || "(empty response)"
                        : res.error || "Failed"}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {benchmarks.length > 1 && (
            <div>
              <div className="border-b border-[var(--border-hairline)] px-6 py-3 text-[12px] font-semibold text-[var(--text-primary)]">
                Previous Benchmark Runs
              </div>
              <div className="divide-y divide-[var(--border-hairline)]">
                {benchmarks.map((b) => (
                  <button
                    key={b.benchmark_id}
                    type="button"
                    onClick={() => setLatestBench(b)}
                    className="flex w-full items-center justify-between gap-3 px-6 py-2.5 text-left text-[12px] transition-colors hover:bg-[var(--bg-hover)]/45"
                  >
                    <span className="truncate font-medium text-[var(--text-primary)]">
                      {b.prompt}
                    </span>
                    <span className="mono shrink-0 text-[11.5px] text-[var(--text-secondary)]">
                      <span style={{ color: "var(--tone-violet)" }}>
                        {b.models.length} models
                      </span>{" "}
                      · fastest{" "}
                      <span style={{ color: "var(--tone-emerald)" }}>
                        {b.fastest_model?.split("/").pop() ?? "--"}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </Tabs.Content>
      </Tabs.Root>
    </div>
  );
}
