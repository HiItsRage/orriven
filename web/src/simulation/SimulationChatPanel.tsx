import {
  Box,
  Check,
  ChevronDown,
  ChevronRight,
  FileCode,
  Loader2,
  PanelLeftClose,
  Paperclip,
  Send,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import {
  useEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { RichMarkup } from "../components/RichMarkup";
import { StatusIndicator } from "../components/StatusIndicator";
import type {
  SimAssetUploadInput,
  SimulationLiveTurnState,
  SimulationMessageRecord,
  SimulationRecord,
  SimulationRunRecord,
} from "./types";

const MAX_SIM_ATTACHMENT_BYTES = 25 * 1024 * 1024;
const MAX_SIM_ATTACHMENTS = 8;

interface StagedSimAsset extends SimAssetUploadInput {
  local_id: string;
  previewKind: "image" | "model_3d" | "data";
}

const EXAMPLE_PROMPTS = [
  "Slingshot a probe between twin stars — fight the gravity pull",
  "Volcanic winter hits a coastal harbor — rationing, rumors, and panic spread",
  "Drop apex predators into a lush basin — see who adapts over decades",
  "Siege at the eastern gate — supplies dwindle while factions plot inside",
];

function classifyClientFile(file: File): "image" | "model_3d" | "data" {
  const lower = file.name.toLowerCase();
  if (file.type.startsWith("image/") || /\.(png|jpe?g|webp|gif|svg)$/i.test(lower)) {
    return "image";
  }
  if (/\.(glb|gltf|obj|stl|mtl)$/i.test(lower)) {
    return "model_3d";
  }
  return "data";
}

function readAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(new Error(`Could not read ${file.name}`));
    reader.readAsDataURL(file);
  });
}

export interface SimulationChatPanelProps {
  simulation: SimulationRecord | null;
  messages: SimulationMessageRecord[];
  runs: SimulationRunRecord[];
  liveTurn: SimulationLiveTurnState | null;
  busy: boolean;
  onSendMessage: (
    content: string,
    attachments?: SimAssetUploadInput[]
  ) => Promise<void> | void;
  onCancelRun: () => Promise<void> | void;
  onCollapse?: () => void;
}

export function SimulationChatPanel({
  simulation,
  messages,
  runs,
  liveTurn,
  busy,
  onSendMessage,
  onCancelRun,
  onCollapse,
}: SimulationChatPanelProps) {
  const [draft, setDraft] = useState("");
  const [stagedAssets, setStagedAssets] = useState<StagedSimAsset[]>([]);
  const [attachError, setAttachError] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [expandedRuns, setExpandedRuns] = useState<Record<string, boolean>>({});
  const listRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const el = listRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [messages.length, liveTurn?.steps.length, liveTurn?.draftReply, busy]);

  useEffect(() => {
    setStagedAssets([]);
    setAttachError(null);
  }, [simulation?.sim_id]);

  const stageFiles = async (rawFiles: FileList | File[] | null) => {
    if (!rawFiles || rawFiles.length === 0) return;
    setAttachError(null);
    const list = Array.from(rawFiles);
    const slotsLeft = MAX_SIM_ATTACHMENTS - stagedAssets.length;
    if (slotsLeft <= 0) {
      setAttachError(`Max ${MAX_SIM_ATTACHMENTS} assets per message.`);
      return;
    }
    const added: StagedSimAsset[] = [];
    for (const file of list.slice(0, slotsLeft)) {
      if (file.size > MAX_SIM_ATTACHMENT_BYTES) {
        setAttachError(`"${file.name}" exceeds the 25 MB limit.`);
        continue;
      }
      try {
        const dataUrl = await readAsDataUrl(file);
        added.push({
          local_id: `${file.name}_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          name: file.name,
          mime_type: file.type || undefined,
          data_url: dataUrl,
          size_bytes: file.size,
          previewKind: classifyClientFile(file),
        });
      } catch {
        setAttachError(`Could not read "${file.name}".`);
      }
    }
    if (added.length > 0) {
      setStagedAssets((prev) => [...prev, ...added]);
    }
  };

  const runsById = new Map(runs.map((r) => [r.sim_run_id, r]));
  const activeSystems = simulation?.environment?.active_systems ?? [];

  const submitDraft = async () => {
    const trimmed = draft.trim();
    if ((!trimmed && stagedAssets.length === 0) || busy) return;
    const uploads: SimAssetUploadInput[] | undefined =
      stagedAssets.length > 0
        ? stagedAssets.map(({ name, mime_type, data_url, size_bytes }) => ({
            name,
            mime_type,
            data_url,
            size_bytes,
          }))
        : undefined;
    setDraft("");
    setStagedAssets([]);
    setAttachError(null);
    await onSendMessage(trimmed, uploads);
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submitDraft();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitDraft();
    }
  };

  const handlePaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const files = e.clipboardData?.files;
    if (files && files.length > 0) {
      e.preventDefault();
      void stageFiles(files);
    }
  };

  const handleDrop = (e: DragEvent<HTMLFormElement>) => {
    e.preventDefault();
    setDragActive(false);
    void stageFiles(e.dataTransfer?.files ?? null);
  };

  return (
    <section className="flex h-full w-full flex-col border-r border-[var(--border-hairline)] bg-[var(--bg-panel)]">
      {/* Calm Conversation Header matching SessionChatPanel */}
      <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-4">
        <div className="flex min-w-0 items-center gap-2">
          <Sparkles className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
          <span className="truncate text-[12.5px] font-semibold text-[var(--text-primary)]">
            Orriven Simulation
          </span>
          {activeSystems.length > 0 && (
            <span className="mono hidden rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-1.5 py-0.5 text-[9.5px] text-[var(--signal-teal)] sm:inline-block">
              {activeSystems.length} systems
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {busy ? (
            <StatusIndicator status="running" />
          ) : simulation && simulation.current_tick > 0 ? (
            <span className="mono tabular text-[10.5px] text-[var(--text-muted)]">
              Tick {simulation.current_tick}
            </span>
          ) : null}
          {onCollapse && (
            <button
              type="button"
              aria-label="Hide simulation chat"
              title="Collapse chat panel"
              onClick={onCollapse}
              className="rounded-md p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
            >
              <PanelLeftClose className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Scrollable Conversation Timeline */}
      <div ref={listRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4">
        {messages.length === 0 && !busy && !liveTurn ? (
          <div className="space-y-5 py-6">
            <div className="space-y-1">
              <div className="text-[14.5px] font-semibold tracking-tight text-[var(--text-primary)]">
                Spin up a world
              </div>
              <p className="text-[12.5px] leading-relaxed text-[var(--text-secondary)]">
                Invent rules, spark chaos, or toss in your own visuals — change anything mid-flight.
              </p>
            </div>
            <div className="space-y-1.5">
              <div className="text-[10.5px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Sparks
              </div>
              <div className="flex flex-col gap-1.5">
                {EXAMPLE_PROMPTS.map((example) => (
                  <button
                    key={example}
                    type="button"
                    onClick={() => void onSendMessage(example)}
                    className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/55 px-3 py-2 text-left text-[12px] leading-snug text-[var(--text-secondary)] transition-colors hover:border-[var(--accent-border)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  >
                    {example}
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          messages.map((msg) => {
            if (msg.role === "user") {
              return (
                <div
                  key={msg.message_id}
                  data-role="user-bubble"
                  className="group/user flex justify-end"
                >
                  <div className="max-w-[85%] rounded-2xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3.5 py-2.5 text-[13px] text-[var(--text-primary)]">
                    {msg.assets && msg.assets.length > 0 && (
                      <div className="mb-2 flex flex-wrap gap-1.5">
                        {msg.assets.map((ast) => {
                          const imgSrc = ast.preview_data_url || ast.url;
                          return (
                            <div
                              key={ast.asset_id}
                              className="flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-panel)]/85 px-2 py-1 text-[10.5px]"
                            >
                              {ast.kind === "image" && imgSrc ? (
                                <img
                                  src={imgSrc}
                                  alt={ast.name}
                                  className="h-5 w-5 rounded object-cover"
                                />
                              ) : ast.kind === "model_3d" ? (
                                <Box className="h-3.5 w-3.5 text-[var(--accent)]" />
                              ) : (
                                <FileCode className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
                              )}
                              <span className="mono max-w-[140px] truncate">{ast.name}</span>
                            </div>
                          );
                        })}
                      </div>
                    )}
                    <div className="whitespace-pre-wrap leading-relaxed">{msg.content}</div>
                    <div className="mt-1 flex justify-end text-[9.5px] text-[var(--text-muted)] opacity-55">
                      {msg.pending ? (
                        <span className="mono">Sending...</span>
                      ) : (
                        <span className="mono tabular">{msg.created_at.slice(11, 19)}</span>
                      )}
                    </div>
                  </div>
                </div>
              );
            }

            const linkedRun = msg.sim_run_id ? runsById.get(msg.sim_run_id) : undefined;
            const steps = linkedRun?.steps ?? [];
            const isOpen = Boolean(expandedRuns[msg.message_id]);

            return (
              <div key={msg.message_id} className="space-y-1.5 py-0.5 text-[13.5px] leading-[1.6]">
                <div className="flex items-center justify-between gap-2 text-[11.5px]">
                  <div className="flex items-center gap-2">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--signal-teal)]" />
                    <span className="font-medium text-[var(--signal-teal)]">Orriven</span>
                    {steps.length > 0 && (
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedRuns((prev) => ({
                            ...prev,
                            [msg.message_id]: !prev[msg.message_id],
                          }))
                        }
                        className="mono inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                      >
                        {isOpen ? (
                          <ChevronDown className="h-3 w-3" />
                        ) : (
                          <ChevronRight className="h-3 w-3" />
                        )}
                        <span>
                          {steps.length} action{steps.length === 1 ? "" : "s"}
                        </span>
                      </button>
                    )}
                  </div>
                  <span className="mono text-[9.5px] text-[var(--text-muted)]">
                    {msg.created_at.slice(11, 19)}
                  </span>
                </div>

                {isOpen && steps.length > 0 && (
                  <div className="ml-3 space-y-1 border-l border-[var(--border-subtle)] pl-3 text-[11px] text-[var(--text-secondary)]">
                    {steps.map((st, idx) => (
                      <div key={idx} className="flex items-baseline gap-2">
                        <span className="mono text-[10px] text-[var(--signal-teal)]">
                          {st.tool}
                        </span>
                        <span className="truncate">{st.summary}</span>
                      </div>
                    ))}
                  </div>
                )}

                <RichMarkup content={msg.content} />
              </div>
            );
          })
        )}

        {(busy || liveTurn) && (
          <div data-role="orriven-sim-live" className="space-y-2 py-1 text-[13px] leading-[1.6]">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-[11.5px]">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--signal-teal)]" />
                <span className="font-medium text-[var(--signal-teal)]">Orriven</span>
                <span className="mono text-[10px] text-[var(--text-muted)]">
                  {liveTurn?.status === "typing"
                    ? "typing..."
                    : liveTurn?.status === "acting"
                      ? "building..."
                      : "thinking..."}
                </span>
              </div>
              <button
                type="button"
                onClick={() => void onCancelRun()}
                aria-label="Stop simulation run"
                className="orr-btn-secondary h-[22px] gap-1 px-2 text-[10px] text-[var(--status-error)]"
              >
                <Square className="h-2.5 w-2.5 fill-current" />
                <span>Stop</span>
              </button>
            </div>
            {liveTurn && liveTurn.steps.length > 0 && (
              <div className="ml-1 space-y-0.5 border-l border-[var(--border-hairline)] pl-2.5">
                {liveTurn.steps.slice(-8).map((step) => {
                  const running = step.status === "running";
                  return (
                    <div
                      key={step.step_id}
                      className={`py-0.5 text-[10.5px] leading-snug ${
                        running
                          ? "text-[var(--text-secondary)]"
                          : "text-[var(--text-muted)] opacity-65"
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        {running ? (
                          <Loader2 className="h-2.5 w-2.5 shrink-0 animate-spin text-[var(--signal-teal)]" />
                        ) : (
                          <Check className="h-2.5 w-2.5 shrink-0 text-[var(--text-muted)] opacity-70" />
                        )}
                        <span className="mono truncate">{step.label}</span>
                      </div>
                      {step.step_id === "llm_retry" && step.detail && (
                        <div className="mono mt-0.5 truncate pl-4 text-[10px] text-[var(--status-warn)] opacity-90">
                          {step.detail}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
            {liveTurn?.draftReply ? (
              <div className="space-y-1">
                <RichMarkup content={liveTurn.draftReply} />
                <span className="inline-block h-3.5 w-[2px] animate-pulse bg-[var(--signal-teal)]" />
              </div>
            ) : (
              <div className="flex items-center gap-1 pt-0.5 opacity-75">
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-[var(--signal-teal)] [animation-delay:-0.3s]" />
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-[var(--signal-teal)] [animation-delay:-0.15s]" />
                <span className="h-1.5 w-1.5 animate-bounce rounded-full bg-[var(--signal-teal)]" />
              </div>
            )}
          </div>
        )}
      </div>

      {/* Floating Rounded Composer with PNG / 3D / Code Asset Drop */}
      <form
        onSubmit={handleSubmit}
        onDragOver={(e) => {
          e.preventDefault();
          setDragActive(true);
        }}
        onDragLeave={() => setDragActive(false)}
        onDrop={handleDrop}
        className="shrink-0 p-3 pt-1"
      >
        <input
          ref={fileInputRef}
          type="file"
          aria-label="Attach simulation assets input"
          multiple
          className="hidden"
          onChange={(e) => {
            void stageFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <div
          className={`rounded-xl border bg-[var(--bg-elevated)] p-2.5 transition-colors ${
            dragActive
              ? "border-[var(--signal-teal)] bg-[var(--bg-panel)]"
              : "border-[var(--border-strong)] focus-within:border-[var(--accent)]"
          }`}
        >
          {stagedAssets.length > 0 && (
            <div data-testid="sim-staged-assets" className="mb-2 flex flex-wrap gap-1.5">
              {stagedAssets.map((att) => (
                <div
                  key={att.local_id}
                  className="flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-1 text-[10.5px]"
                >
                  {att.previewKind === "image" && att.data_url ? (
                    <img
                      src={att.data_url}
                      alt={att.name}
                      className="h-5 w-5 rounded object-cover"
                    />
                  ) : att.previewKind === "model_3d" ? (
                    <Box className="h-3.5 w-3.5 text-[var(--accent)]" />
                  ) : (
                    <FileCode className="h-3.5 w-3.5 text-[var(--signal-teal)]" />
                  )}
                  <span className="mono max-w-[120px] truncate">{att.name}</span>
                  <button
                    type="button"
                    aria-label={`Remove ${att.name}`}
                    onClick={() =>
                      setStagedAssets((prev) =>
                        prev.filter((item) => item.local_id !== att.local_id)
                      )
                    }
                    className="rounded p-0.5 text-[var(--text-muted)] hover:text-[var(--status-error)]"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              ))}
            </div>
          )}

          {attachError && (
            <div className="mb-1.5 flex items-center justify-between rounded border border-[var(--status-error)]/30 bg-[var(--status-error)]/10 px-2 py-1 text-[10.5px] text-[var(--status-error)]">
              <span>{attachError}</span>
              <button type="button" onClick={() => setAttachError(null)}>
                <X className="h-3 w-3" />
              </button>
            </div>
          )}

          <textarea
            rows={3}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            disabled={busy}
            placeholder={
              dragActive
                ? "Drop sprites, models, or files to bring them in..."
                : "Describe a world, twist the rules, or drop files..."
            }
            className="w-full resize-none border-0 bg-transparent px-1 py-1 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none disabled:opacity-50"
          />
          <div className="mt-2 flex items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-2">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                aria-label="Attach simulation assets or files"
                title="Attach sprites, 3D models, or files"
                onClick={() => fileInputRef.current?.click()}
                className="rounded-md p-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
              >
                <Paperclip className="h-3.5 w-3.5" />
              </button>
            </div>
            {busy ? (
              <button
                type="button"
                onClick={() => void onCancelRun()}
                className="orr-btn-secondary h-7 gap-1 px-2.5 text-[11px] text-[var(--status-error)]"
              >
                <Square className="h-2.5 w-2.5 fill-current" />
                <span>Stop</span>
              </button>
            ) : (
              <button
                type="submit"
                disabled={!draft.trim() && stagedAssets.length === 0}
                className="orr-btn-primary h-7 gap-1 px-3 text-[11.5px]"
              >
                <Send className="h-3 w-3" />
                <span>Send</span>
              </button>
            )}
          </div>
        </div>
      </form>
    </section>
  );
}
