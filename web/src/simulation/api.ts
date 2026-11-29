import type {
  CreateSimulationPayload,
  SimAssetRecord,
  SimAssetUploadInput,
  SimControlPayload,
  SimPerturbPayload,
  SimWorkspaceFile,
  SimulationControlResponse,
  SimulationDetailResponse,
  SimulationEventRecord,
  SimulationLiveStep,
  SimulationMessageRecord,
  SimulationPreset,
  SimulationRecord,
  SimulationRunRecord,
  UpdateSimulationPayload,
} from "./types";

async function simJsonRequest<T>(
  url: string,
  options?: RequestInit
): Promise<T> {
  const res = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(options?.headers ?? {}),
    },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    throw new Error(text || `HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

export interface SimStreamCallbacks {
  onUserSaved?: (message: SimulationMessageRecord) => void;
  onRunStarted?: (run: SimulationRunRecord) => void;
  onStep?: (step: SimulationLiveStep) => void;
  onTypingDelta?: (delta: string) => void;
  onTypingReset?: () => void;
  onEvents?: (payload: {
    simulation: SimulationRecord;
    events: SimulationEventRecord[];
  }) => void;
  onDone?: (
    payload: SimulationDetailResponse & {
      message?: SimulationMessageRecord;
      run?: SimulationRunRecord;
    }
  ) => void;
  onError?: (detail: string) => void;
}

export const simApi = {
  listPresets: () =>
    simJsonRequest<{ presets: SimulationPreset[] }>("/api/simulations/presets"),

  listSimulations: () =>
    simJsonRequest<SimulationRecord[]>("/api/simulations"),

  createSimulation: (payload: CreateSimulationPayload = { blank: true }) =>
    simJsonRequest<SimulationDetailResponse>("/api/simulations", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getSimulation: (simId: string) =>
    simJsonRequest<SimulationDetailResponse>(
      `/api/simulations/${encodeURIComponent(simId)}`
    ),

  updateSimulation: (simId: string, payload: UpdateSimulationPayload) =>
    simJsonRequest<SimulationDetailResponse>(
      `/api/simulations/${encodeURIComponent(simId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),

  deleteSimulation: (simId: string) =>
    simJsonRequest<{ status: string; sim_id: string }>(
      `/api/simulations/${encodeURIComponent(simId)}`,
      { method: "DELETE" }
    ),

  sendMessage: (
    simId: string,
    content: string,
    attachments?: SimAssetUploadInput[]
  ) =>
    simJsonRequest<
      SimulationDetailResponse & {
        message: SimulationMessageRecord;
        run: SimulationRunRecord;
      }
    >(`/api/simulations/${encodeURIComponent(simId)}/message`, {
      method: "POST",
      body: JSON.stringify({ content, ...(attachments ? { attachments } : {}) }),
    }),

  streamMessage: async (
    simId: string,
    content: string,
    callbacks: SimStreamCallbacks,
    signal?: AbortSignal,
    attachments?: SimAssetUploadInput[]
  ): Promise<void> => {
    const res = await fetch(
      `/api/simulations/${encodeURIComponent(simId)}/message/stream`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, ...(attachments ? { attachments } : {}) }),
        signal,
      }
    );
    if (!res.ok) {
      const errText = await res.text().catch(() => res.statusText);
      throw new Error(errText || `HTTP ${res.status}`);
    }
    const reader = res.body?.getReader();
    if (!reader) return;

    const decoder = new TextDecoder();
    let buffer = "";
    let stepSeq = 0;

    const dispatchBlock = (block: string) => {
      for (const line of block.split(/\r?\n/)) {
        if (!line.startsWith("data: ")) continue;
        const rawJson = line.slice(6).trim();
        if (!rawJson) continue;
        let evt: Record<string, unknown>;
        try {
          evt = JSON.parse(rawJson) as Record<string, unknown>;
        } catch {
          continue;
        }
        const t = String(evt.type ?? "");
        if (t === "user_saved" && evt.message) {
          callbacks.onUserSaved?.(evt.message as SimulationMessageRecord);
        } else if (t === "run_started" && evt.run) {
          callbacks.onRunStarted?.(evt.run as SimulationRunRecord);
        } else if (t === "step" && typeof evt.label === "string") {
          stepSeq += 1;
          const kindRaw = String(evt.kind ?? "thinking");
          const kind: SimulationLiveStep["kind"] =
            kindRaw === "acting" || kindRaw === "typing" ? kindRaw : "thinking";
          const status: SimulationLiveStep["status"] =
            evt.status === "done" ? "done" : "running";
          callbacks.onStep?.({
            step_id:
              typeof evt.step_id === "string" && evt.step_id
                ? evt.step_id
                : `step_${stepSeq}`,
            kind,
            label: evt.label,
            status,
            detail: typeof evt.detail === "string" ? evt.detail : undefined,
          });
        } else if (t === "typing_delta" && typeof evt.delta === "string") {
          callbacks.onTypingDelta?.(evt.delta);
        } else if (t === "typing_reset") {
          callbacks.onTypingReset?.();
        } else if (t === "events" && evt.simulation && Array.isArray(evt.events)) {
          callbacks.onEvents?.({
            simulation: evt.simulation as SimulationRecord,
            events: evt.events as SimulationEventRecord[],
          });
        } else if (t === "done") {
          callbacks.onDone?.(
            evt as unknown as SimulationDetailResponse & {
              message?: SimulationMessageRecord;
              run?: SimulationRunRecord;
            }
          );
        } else if (t === "error") {
          callbacks.onError?.(String(evt.detail ?? "Simulation turn failed"));
        }
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        dispatchBlock(block);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) {
      for (const block of buffer.split(/\r?\n\r?\n/)) {
        dispatchBlock(block);
      }
    }
  },

  cancelRun: (simId: string) =>
    simJsonRequest<{ status: string; sim_id: string }>(
      `/api/simulations/${encodeURIComponent(simId)}/cancel`,
      { method: "POST" }
    ),

  controlSimulation: (simId: string, payload: SimControlPayload) =>
    simJsonRequest<SimulationControlResponse>(
      `/api/simulations/${encodeURIComponent(simId)}/control`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  perturbSimulation: (simId: string, payload: SimPerturbPayload) =>
    simJsonRequest<SimulationControlResponse>(
      `/api/simulations/${encodeURIComponent(simId)}/perturb`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  uploadAssets: (simId: string, attachments: SimAssetUploadInput[]) =>
    simJsonRequest<{
      uploaded: SimAssetRecord[];
      assets: SimAssetRecord[];
      files: SimWorkspaceFile[];
    }>(`/api/simulations/${encodeURIComponent(simId)}/assets`, {
      method: "POST",
      body: JSON.stringify({ attachments }),
    }),

  listFiles: (simId: string) =>
    simJsonRequest<{
      workspace_path: string;
      files: SimWorkspaceFile[];
      assets: SimAssetRecord[];
    }>(`/api/simulations/${encodeURIComponent(simId)}/files`),

  readFile: (simId: string, relPath: string) =>
    simJsonRequest<{
      path: string;
      binary: boolean;
      mime_type: string;
      size_bytes: number;
      truncated?: boolean;
      content: string | null;
    }>(`/api/simulations/${encodeURIComponent(simId)}/files/${encodeURI(relPath)}`),

  writeFile: (simId: string, relPath: string, content: string) =>
    simJsonRequest<{ path: string; files: SimWorkspaceFile[] }>(
      `/api/simulations/${encodeURIComponent(simId)}/files/${encodeURI(relPath)}`,
      {
        method: "PUT",
        body: JSON.stringify({ content }),
      }
    ),

  getFileDownloadUrl: (simId: string, relPath: string) =>
    `/api/simulations/${encodeURIComponent(simId)}/files/${encodeURI(relPath)}?download=true`,

  getExportUrl: (simId: string, format: "zip" | "json" = "zip") =>
    `/api/simulations/${encodeURIComponent(simId)}/export?format=${format}`,

  importSimulationFile: async (file: File): Promise<SimulationDetailResponse> => {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/simulations/import", { method: "POST", body: fd });
    if (!res.ok) {
      const text = await res.text().catch(() => res.statusText);
      throw new Error(text || `Import failed (${res.status})`);
    }
    return (await res.json()) as SimulationDetailResponse;
  },
};
