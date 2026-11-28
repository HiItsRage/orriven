import type {
  AgentBlueprintItem,
  AttachmentUploadInput,
  BenchmarkHistoryPayload,
  BenchmarkRunRecord,
  BrowserStatePayload,
  BrowserWindowItem,
  ChangeProposalItem,
  CompactSessionPayload,
  CoordinatorSettingsInfo,
  EvaluationItem,
  EventItem,
  FsListPayload,
  GitAuthStatus,
  GitCommitDetail,
  GitCommitInfo,
  GitDiffInfo,
  GitStatusInfo,
  HealthInfo,
  LLMResilienceStatus,
  LLMSettingsInfo,
  MCPListPayload,
  MemoryPayload,
  NeuroSignalItem,
  ProjectFilesPayload,
  ProviderModelsPayload,
  RunDetailPayload,
  SandboxSettingsInfo,
  SessionDetailPayload,
  SessionFilePayload,
  SessionItem,
  SessionMessageItem,
  SessionSourceType,
  SessionStreamEvent,
  SessionUsageSummary,
  SettingsPayload,
  SetupStatusPayload,
  SkillSpecItem,
  SkillsPayload,
  TaskRunItem,
  UsageOverviewPayload,
} from "../types/orriven";

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!resp.ok) {
    const msg = await resp.text();
    throw new Error(msg || `Request failed (${resp.status})`);
  }
  return (await resp.json()) as T;
}

export const api = {
  health: () => jsonRequest<HealthInfo>("/api/health"),
  listFs: (path?: string, q = "") => {
    const params = new URLSearchParams();
    if (path) params.set("path", path);
    if (q) params.set("q", q);
    const qs = params.toString();
    return jsonRequest<FsListPayload>(`/api/fs/list${qs ? `?${qs}` : ""}`);
  },
  mkdirFs: (parent_path: string, name: string) =>
    jsonRequest<{ path: string }>("/api/fs/mkdir", {
      method: "POST",
      body: JSON.stringify({ parent_path, name }),
    }),
  listRuns: () => jsonRequest<TaskRunItem[]>("/api/runs"),
  startRun: (payload: {
    goal: string;
    project_root?: string;
    domain?: string;
    autonomy?: string;
  }) =>
    jsonRequest<{ task_run_id: string; status: string }>("/api/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getRunDetail: (runId: string) => jsonRequest<RunDetailPayload>(`/api/runs/${runId}`),
  updateNeuro: (runId: string, signal: NeuroSignalItem) =>
    jsonRequest<NeuroSignalItem>(`/api/runs/${runId}/neuro`, {
      method: "POST",
      body: JSON.stringify(signal),
    }),
  submitFeedback: (runId: string, evalId: string, humanScore: number) =>
    jsonRequest<EvaluationItem>(`/api/runs/${runId}/feedback`, {
      method: "POST",
      body: JSON.stringify({ eval_id: evalId, human_score: humanScore }),
    }),
  listAgents: (includeRetired = false) =>
    jsonRequest<AgentBlueprintItem[]>(
      `/api/agents?include_retired=${includeRetired ? "true" : "false"}`
    ),
  pinAgent: (blueprintId: string) =>
    jsonRequest<AgentBlueprintItem>(`/api/agents/${blueprintId}/pin`, { method: "POST" }),
  retireAgent: (blueprintId: string) =>
    jsonRequest<AgentBlueprintItem>(`/api/agents/${blueprintId}/retire`, {
      method: "POST",
    }),
  approveProposal: (proposalId: string) =>
    jsonRequest<ChangeProposalItem>(`/api/proposals/${proposalId}/approve`, {
      method: "POST",
    }),
  rejectProposal: (proposalId: string, notes?: string) =>
    jsonRequest<ChangeProposalItem>(`/api/proposals/${proposalId}/reject`, {
      method: "POST",
      body: JSON.stringify({ notes }),
    }),
  revertProposal: (proposalId: string, notes?: string) =>
    jsonRequest<ChangeProposalItem>(
      `/api/proposals/${encodeURIComponent(proposalId)}/revert`,
      {
        method: "POST",
        body: JSON.stringify({ notes }),
      }
    ),
  decideReassignment: (requestId: string, approved: boolean) =>
    jsonRequest<{ request_id: string; status: string }>(
      `/api/reassignments/${requestId}/decide`,
      {
        method: "POST",
        body: JSON.stringify({ approved }),
      }
    ),
  getMemory: (q = "") =>
    jsonRequest<MemoryPayload>(`/api/memory?q=${encodeURIComponent(q)}`),
  updateRecipe: (
    recipeId: string,
    payload: {
      title?: string;
      domain?: string;
      category?: string;
      trigger_pattern?: string;
      steps?: string[];
      pitfalls_to_avoid?: string[];
      verification_checks?: string[];
      confidence?: number;
    }
  ) =>
    jsonRequest<MemoryPayload["recipes"][number]>(
      `/api/memory/recipes/${encodeURIComponent(recipeId)}`,
      { method: "PATCH", body: JSON.stringify(payload) }
    ),
  deleteRecipe: (recipeId: string) =>
    jsonRequest<{ status: string; recipe_id: string }>(
      `/api/memory/recipes/${encodeURIComponent(recipeId)}`,
      { method: "DELETE" }
    ),
  createAntipattern: (payload: {
    domain: string;
    category?: string;
    title: string;
    avoidance_rule: string;
    failure_tags?: string[];
  }) =>
    jsonRequest<MemoryPayload["antipatterns"][number]>(
      "/api/memory/antipatterns",
      { method: "POST", body: JSON.stringify(payload) }
    ),
  updateAntipattern: (
    antipatternId: string,
    payload: {
      domain?: string;
      category?: string;
      title?: string;
      avoidance_rule?: string;
      failure_tags?: string[];
    }
  ) =>
    jsonRequest<MemoryPayload["antipatterns"][number]>(
      `/api/memory/antipatterns/${encodeURIComponent(antipatternId)}`,
      { method: "PATCH", body: JSON.stringify(payload) }
    ),
  deleteAntipattern: (antipatternId: string) =>
    jsonRequest<{ status: string; antipattern_id: string }>(
      `/api/memory/antipatterns/${encodeURIComponent(antipatternId)}`,
      { method: "DELETE" }
    ),

  listSkills: (sessionId?: string, domain?: string) => {
    const params = new URLSearchParams();
    if (sessionId) params.set("session_id", sessionId);
    if (domain && domain !== "all") params.set("domain", domain);
    const qs = params.toString();
    return jsonRequest<SkillsPayload>(`/api/skills${qs ? `?${qs}` : ""}`);
  },
  getSkill: (skillId: string, sessionId?: string) => {
    const qs = sessionId
      ? `?session_id=${encodeURIComponent(sessionId)}`
      : "";
    return jsonRequest<SkillSpecItem>(
      `/api/skills/${encodeURIComponent(skillId)}${qs}`
    );
  },
  saveSkill: (payload: {
    skill_id: string;
    name: string;
    description?: string;
    domains?: string[];
    categories?: string[];
    tags?: string[];
    priority?: number;
    enabled?: boolean;
    planner_guidance?: string[];
    craft_principles?: string[];
    anti_slop_rules?: string[];
    verification_checklist?: string[];
    body?: string;
    scope?: "user" | "workspace";
    session_id?: string;
  }) =>
    jsonRequest<SkillSpecItem>("/api/skills", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  toggleSkill: (skillId: string, enabled: boolean, sessionId?: string) =>
    jsonRequest<SkillSpecItem>(`/api/skills/${encodeURIComponent(skillId)}`, {
      method: "PATCH",
      body: JSON.stringify({ enabled, session_id: sessionId }),
    }),
  deleteSkill: (skillId: string, sessionId?: string) => {
    const qs = sessionId
      ? `?session_id=${encodeURIComponent(sessionId)}`
      : "";
    return jsonRequest<{ status: string; skill_id: string }>(
      `/api/skills/${encodeURIComponent(skillId)}${qs}`,
      { method: "DELETE" }
    );
  },

  listSessions: () => jsonRequest<SessionItem[]>("/api/sessions"),
  createSession: (payload: {
    title?: string;
    source_type?: SessionSourceType;
    local_path?: string;
    github_url?: string;
    github_branch?: string;
    autonomy?: string;
  }) =>
    jsonRequest<SessionItem>("/api/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getSessionDetail: (sessionId: string) =>
    jsonRequest<SessionDetailPayload>(`/api/sessions/${sessionId}`),
  updateSession: (
    sessionId: string,
    payload: {
      title?: string;
      source_type?: SessionSourceType;
      local_path?: string;
      github_url?: string;
      github_branch?: string;
      autonomy?: string;
    }
  ) =>
    jsonRequest<SessionItem>(`/api/sessions/${sessionId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteSession: (sessionId: string) =>
    jsonRequest<{ deleted: boolean }>(`/api/sessions/${sessionId}`, {
      method: "DELETE",
    }),
  sendSessionMessage: (
    sessionId: string,
    payload: {
      content: string;
      domain?: string;
      mode?: "auto" | "chat" | "task" | "steer";
      autonomy?: string;
      budget_usd?: number;
      attachments?: AttachmentUploadInput[];
    }
  ) =>
    jsonRequest<{
      mode: "chat" | "started" | "steered";
      task_run_id: string | null;
      reply?: string;
      domain?: string;
      message?: SessionMessageItem;
    }>(
      `/api/sessions/${sessionId}/message`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
  sendSessionMessageStream: async (
    sessionId: string,
    payload: {
      content: string;
      domain?: string;
      mode?: "auto" | "chat" | "task" | "steer";
      autonomy?: string;
      budget_usd?: number;
      attachments?: AttachmentUploadInput[];
    },
    onEvent: (event: SessionStreamEvent) => void,
    signal?: AbortSignal
  ): Promise<void> => {
    const resp = await fetch(`/api/sessions/${sessionId}/message/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal,
    });
    if (!resp.ok) {
      const msg = await resp.text();
      throw new Error(msg || `Request failed (${resp.status})`);
    }
    if (!resp.body) {
      const fallback = await jsonRequest<{
        mode: "chat" | "started" | "steered";
        task_run_id: string | null;
        reply?: string;
        domain?: string;
        message?: SessionMessageItem;
      }>(`/api/sessions/${sessionId}/message`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onEvent({ type: "done", ...fallback });
      return;
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    const emitLine = (raw: string) => {
      const trimmed = raw.trim();
      if (!trimmed) return;
      const parsed = JSON.parse(trimmed) as SessionStreamEvent;
      onEvent(parsed);
      if (parsed.type === "error") {
        throw new Error(parsed.detail || "Stream error");
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        emitLine(line);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) {
      emitLine(buffer);
    }
  },

  listSessionFiles: (sessionId: string, path = ".", query = "") => {
    const params = new URLSearchParams({ path });
    if (query.trim()) params.set("q", query.trim());
    return jsonRequest<ProjectFilesPayload>(
      `/api/sessions/${sessionId}/files?${params.toString()}`
    );
  },

  readSessionFile: (
    sessionId: string,
    path: string,
    startLine?: number,
    endLine?: number,
    full = false
  ) => {
    const params = new URLSearchParams({ path });
    if (startLine !== undefined) params.set("start_line", String(startLine));
    if (endLine !== undefined) params.set("end_line", String(endLine));
    if (full) params.set("full", "true");
    return jsonRequest<SessionFilePayload>(
      `/api/sessions/${sessionId}/file?${params.toString()}`
    );
  },

  saveSessionFile: (sessionId: string, path: string, content: string) =>
    jsonRequest<{
      path: string;
      abs_path: string;
      size_bytes: number;
      total_lines: number;
    }>(`/api/sessions/${sessionId}/file`, {
      method: "PUT",
      body: JSON.stringify({ path, content }),
    }),

  mkdirSessionDir: (sessionId: string, path: string) =>
    jsonRequest<{ path: string; abs_path: string }>(
      `/api/sessions/${sessionId}/mkdir`,
      {
        method: "POST",
        body: JSON.stringify({ path }),
      }
    ),

  getGitAuth: () => jsonRequest<GitAuthStatus>("/api/git/auth"),
  setGitAuth: (token: string) =>
    jsonRequest<GitAuthStatus>("/api/git/auth", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
  getSessionGitStatus: (sessionId: string) =>
    jsonRequest<GitStatusInfo>(`/api/sessions/${sessionId}/git/status`),
  getSessionGitLog: (sessionId: string, limit = 30, skip = 0) => {
    const params = new URLSearchParams({
      limit: String(limit),
      skip: String(skip),
    });
    return jsonRequest<{ commits: GitCommitInfo[]; has_more: boolean }>(
      `/api/sessions/${sessionId}/git/log?${params.toString()}`
    );
  },
  getSessionGitDiff: (sessionId: string, path: string, commitSha?: string) => {
    const params = new URLSearchParams({ path });
    if (commitSha) params.set("commit_sha", commitSha);
    return jsonRequest<GitDiffInfo>(
      `/api/sessions/${sessionId}/git/diff?${params.toString()}`
    );
  },
  getSessionGitCommitDetail: (sessionId: string, sha: string) =>
    jsonRequest<GitCommitDetail>(
      `/api/sessions/${sessionId}/git/commits/${encodeURIComponent(sha)}`
    ),
  cloneSessionRepo: (sessionId: string) =>
    jsonRequest<GitStatusInfo>(`/api/sessions/${sessionId}/git/clone`, {
      method: "POST",
    }),
  checkoutSessionBranch: (sessionId: string, branch: string, create = false) =>
    jsonRequest<GitStatusInfo>(`/api/sessions/${sessionId}/git/checkout`, {
      method: "POST",
      body: JSON.stringify({ branch, create }),
    }),
  pullSessionRepo: (sessionId: string) =>
    jsonRequest<{ message: string; status: GitStatusInfo }>(
      `/api/sessions/${sessionId}/git/pull`,
      { method: "POST" }
    ),
  commitSessionRepo: (sessionId: string, message: string) =>
    jsonRequest<{ message: string; status: GitStatusInfo }>(
      `/api/sessions/${sessionId}/git/commit`,
      {
        method: "POST",
        body: JSON.stringify({ message }),
      }
    ),
  pushSessionRepo: (sessionId: string, branch?: string) =>
    jsonRequest<{ message: string; status: GitStatusInfo }>(
      `/api/sessions/${sessionId}/git/push`,
      {
        method: "POST",
        body: JSON.stringify(branch ? { branch } : {}),
      }
    ),

  getSettings: () => jsonRequest<SettingsPayload>("/api/settings"),
  getSetupStatus: () => jsonRequest<SetupStatusPayload>("/api/setup"),
  completeSetup: (payload: {
    acknowledged_risk?: boolean;
    permission_profile?: "full" | "coding" | "strict" | "custom";
    sandbox?: Partial<SandboxSettingsInfo>;
    autonomy?: "auto" | "guarded" | "copilot";
    default_budget_usd?: number;
    provider?: string;
    api_key?: string;
    api_base?: string;
    api_version?: string;
    architect_model?: string;
    specialist_model?: string;
    fast_model?: string;
    embedding_model?: string;
    github_token?: string;
    mcp_presets?: string[];
    skip?: boolean;
  }) =>
    jsonRequest<{
      status: string;
      setup: SetupStatusPayload;
      settings: SettingsPayload;
    }>("/api/setup", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  resetSetup: () =>
    jsonRequest<SetupStatusPayload>("/api/setup/reset", { method: "POST" }),
  updateSettings: (payload: {
    sandbox?: Partial<SandboxSettingsInfo>;
    coordinator?: Partial<CoordinatorSettingsInfo>;
    llm?: Partial<LLMSettingsInfo>;
  }) =>
    jsonRequest<SettingsPayload>("/api/settings", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  updateApiKey: (env_var: string, value: string) =>
    jsonRequest<{
      status: string;
      env_var: string;
      configured: boolean;
      masked: string | null;
      configured_providers: string[];
    }>("/api/settings/keys", {
      method: "POST",
      body: JSON.stringify({ env_var, value }),
    }),
  setupProvider: (payload: {
    provider: string;
    api_key?: string;
    api_base?: string;
    api_version?: string;
    architect_model?: string;
    specialist_model?: string;
    fast_model?: string;
    embedding_model?: string;
  }) =>
    jsonRequest<{
      status: string;
      provider: string;
      configured_providers: string[];
    }>("/api/providers/setup", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listProviderModels: (payload?: {
    provider?: string;
    api_key?: string;
    api_base?: string;
    live_only?: boolean;
    verify_working?: boolean;
  }) =>
    payload
      ? jsonRequest<ProviderModelsPayload>("/api/providers/models", {
          method: "POST",
          body: JSON.stringify({ live_only: true, ...payload }),
        })
      : jsonRequest<ProviderModelsPayload>("/api/providers/models?live_only=true"),
  listMcp: (projectRoot?: string) => {
    const qs = projectRoot
      ? `?project_root=${encodeURIComponent(projectRoot)}`
      : "";
    return jsonRequest<MCPListPayload>(`/api/mcp${qs}`);
  },
  upsertMcpServer: (payload: {
    name: string;
    preset?: string;
    transport?: string;
    command?: string;
    args?: string[];
    url?: string;
    env?: Record<string, string>;
    headers?: Record<string, string>;
    disabled?: boolean;
    project_root?: string;
  }) =>
    jsonRequest<{ status: string; name: string; transport: string }>(
      "/api/mcp/servers",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
  deleteMcpServer: (name: string, projectRoot?: string) => {
    const qs = projectRoot
      ? `?project_root=${encodeURIComponent(projectRoot)}`
      : "";
    return jsonRequest<{ status: string; name: string }>(
      `/api/mcp/servers/${encodeURIComponent(name)}${qs}`,
      { method: "DELETE" }
    );
  },
  toggleMcpServer: (name: string, disabled: boolean, projectRoot?: string) =>
    jsonRequest<{ status: string; name: string; disabled: boolean }>(
      `/api/mcp/servers/${encodeURIComponent(name)}`,
      {
        method: "PATCH",
        body: JSON.stringify({
          disabled,
          project_root: projectRoot,
        }),
      }
    ),
  compactSession: (sessionId: string, force = true) =>
    jsonRequest<CompactSessionPayload>(`/api/sessions/${sessionId}/compact`, {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  getSessionExportUrl: (sessionId: string, format: "md" | "json" = "md") =>
    `/api/sessions/${encodeURIComponent(sessionId)}/export?format=${format}`,
  getRunExportUrl: (runId: string, format: "md" | "json" = "md") =>
    `/api/runs/${encodeURIComponent(runId)}/export?format=${format}`,
  downloadExport: async (url: string, fallbackFilename: string): Promise<string> => {
    const resp = await fetch(url);
    if (!resp.ok) {
      const msg = await resp.text();
      throw new Error(msg || `Export failed (${resp.status})`);
    }
    const text = await resp.text();
    const disp = resp.headers.get("Content-Disposition") ?? "";
    const match = /filename="([^"]+)"/.exec(disp);
    const filename = match?.[1] ?? fallbackFilename;
    if (typeof document !== "undefined" && typeof URL !== "undefined") {
      const blob = new Blob([text], {
        type: resp.headers.get("Content-Type") ?? "text/plain;charset=utf-8",
      });
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(objUrl);
    }
    return filename;
  },
  cancelRun: (runId: string) =>
    jsonRequest<{ status: string }>(`/api/runs/${runId}/cancel`, {
      method: "POST",
    }),
  retryFailedRun: (runId: string) =>
    jsonRequest<{
      task_run_id: string;
      resumed_from: string;
      retried_nodes: number;
      preserved_nodes: number;
      status: string;
    }>(`/api/runs/${encodeURIComponent(runId)}/retry-failed`, {
      method: "POST",
    }),
  getRunEvents: (runId: string, afterEventId?: string, limit = 200) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (afterEventId) params.set("after_event_id", afterEventId);
    return jsonRequest<{
      task_run_id: string;
      events: EventItem[];
      next_cursor: string | null;
      has_more: boolean;
    }>(`/api/runs/${runId}/events?${params.toString()}`);
  },
  getRunDag: (runId: string) =>
    jsonRequest<{ nodes: unknown[]; edges: { from: string; to: string }[] }>(
      `/api/runs/${runId}/dag`
    ),
  getUsageOverview: (days = 30) =>
    jsonRequest<UsageOverviewPayload>(`/api/usage/overview?days=${days}`),
  getSessionUsage: (sessionId: string) =>
    jsonRequest<SessionUsageSummary>(`/api/usage/session/${sessionId}`),
  getResilienceStatus: () =>
    jsonRequest<LLMResilienceStatus>("/api/llm/resilience"),
  listBenchmarks: () => jsonRequest<BenchmarkHistoryPayload>("/api/benchmark"),
  runBenchmark: (payload: {
    prompt: string;
    models?: string[];
    system_prompt?: string;
    temperature?: number;
    max_tokens?: number;
    expected_substring?: string | null;
  }) =>
    jsonRequest<BenchmarkRunRecord>("/api/benchmark", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getBrowserState: () => jsonRequest<BrowserStatePayload>("/api/browser/state"),
  setBrowserWindowLock: (
    windowId: string,
    locked: boolean,
    mode?: "auto" | "full" | "page" | "unlocked"
  ) =>
    jsonRequest<BrowserWindowItem>(
      `/api/browser/windows/${encodeURIComponent(windowId)}/lock`,
      {
        method: "POST",
        body: JSON.stringify({ locked, ...(mode ? { mode } : {}) }),
      }
    ),
  unlockAllBrowserWindows: () =>
    jsonRequest<{ unlocked: number }>("/api/browser/unlock-all", {
      method: "POST",
    }),
  focusBrowserWindow: (windowId: string) =>
    jsonRequest<BrowserWindowItem>(
      `/api/browser/windows/${encodeURIComponent(windowId)}/focus`,
      { method: "POST" }
    ),
  tileBrowserWindows: () =>
    jsonRequest<{ windows: BrowserWindowItem[] }>("/api/browser/tile", {
      method: "POST",
    }),
  closeBrowserWindow: (windowId: string) =>
    jsonRequest<{ status: string; window_id: string }>(
      `/api/browser/windows/${encodeURIComponent(windowId)}/close`,
      { method: "POST" }
    ),
};

export interface ParsedFileDiff {
  filePath: string;
  original: string;
  modified: string;
}

export function parseMultiFilePatch(patchText: string): ParsedFileDiff[] {
  if (!patchText.trim()) {
    return [];
  }

  const sections: { filePath: string; lines: string[] }[] = [];
  let currentPath = "patch.diff";
  let currentLines: string[] = [];

  const flush = () => {
    if (currentLines.length > 0) {
      sections.push({ filePath: currentPath, lines: currentLines });
      currentLines = [];
    }
  };

  for (const line of patchText.split("\n")) {
    if (line.startsWith("diff --git ")) {
      flush();
      const parts = line.split(" b/");
      currentPath = parts[1] ?? "patch.diff";
      continue;
    }
    if (line.startsWith("--- ")) {
      if (currentLines.length > 0 && !currentLines.some((l) => l.startsWith("+++ "))) {
        flush();
      }
      continue;
    }
    if (line.startsWith("+++ ")) {
      const cleaned = line.slice(4).trim();
      if (cleaned !== "/dev/null") {
        currentPath = cleaned.startsWith("b/") ? cleaned.slice(2) : cleaned;
      }
      continue;
    }
    if (line.startsWith("index ") || line.startsWith("@@")) {
      continue;
    }
    currentLines.push(line);
  }
  flush();

  return sections.map((sec) => {
    const orig: string[] = [];
    const mod: string[] = [];
    for (const line of sec.lines) {
      if (line.startsWith("-")) {
        orig.push(line.slice(1));
      } else if (line.startsWith("+")) {
        mod.push(line.slice(1));
      } else if (line.startsWith(" ")) {
        const clean = line.slice(1);
        orig.push(clean);
        mod.push(clean);
      } else {
        orig.push(line);
        mod.push(line);
      }
    }
    return {
      filePath: sec.filePath,
      original: orig.join("\n"),
      modified: mod.join("\n"),
    };
  });
}
