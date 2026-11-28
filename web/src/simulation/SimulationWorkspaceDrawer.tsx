import { Box, Download, FileCode, Image as ImageIcon, Plus, Save, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { simApi } from "./api";
import type { SimAssetRecord, SimAssetUploadInput, SimWorkspaceFile } from "./types";

export interface SimulationWorkspaceDrawerProps {
  simId: string;
  workspacePath?: string;
  files: SimWorkspaceFile[];
  assets: SimAssetRecord[];
  onClose: () => void;
  onFilesUpdated: (next: { files: SimWorkspaceFile[]; assets: SimAssetRecord[] }) => void;
}

export function SimulationWorkspaceDrawer({
  simId,
  workspacePath,
  files,
  assets,
  onClose,
  onFilesUpdated,
}: SimulationWorkspaceDrawerProps) {
  const [selectedPath, setSelectedPath] = useState<string>("sim_model.py");
  const [fileContent, setFileContent] = useState<string>("");
  const [isBinary, setIsBinary] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const uploadInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!simId || !selectedPath) return;
    let active = true;
    setLoadingFile(true);
    setStatusMsg(null);
    simApi
      .readFile(simId, selectedPath)
      .then((res) => {
        if (!active) return;
        setIsBinary(res.binary);
        setFileContent(res.content ?? "");
      })
      .catch(() => {
        if (!active) return;
        setIsBinary(false);
        setFileContent("");
      })
      .finally(() => {
        if (active) setLoadingFile(false);
      });
    return () => {
      active = false;
    };
  }, [simId, selectedPath]);

  const handleSave = async () => {
    if (!selectedPath || isBinary) return;
    setSaving(true);
    setStatusMsg(null);
    try {
      const res = await simApi.writeFile(simId, selectedPath, fileContent);
      onFilesUpdated({ files: res.files, assets });
      setStatusMsg(`Saved ${selectedPath}`);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Failed to save file");
    } finally {
      setSaving(false);
    }
  };

  const handleUploadFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    setStatusMsg(null);
    const uploads: SimAssetUploadInput[] = [];
    for (const file of Array.from(fileList).slice(0, 8)) {
      const dataUrl = await new Promise<string>((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result ?? ""));
        reader.onerror = () => resolve("");
        reader.readAsDataURL(file);
      });
      if (dataUrl) {
        uploads.push({
          name: file.name,
          mime_type: file.type || undefined,
          data_url: dataUrl,
          size_bytes: file.size,
        });
      }
    }
    if (uploads.length === 0) return;
    try {
      const res = await simApi.uploadAssets(simId, uploads);
      onFilesUpdated({ files: res.files, assets: res.assets });
      if (res.uploaded[0]?.path) {
        setSelectedPath(res.uploaded[0].path);
      }
      setStatusMsg(`Uploaded ${res.uploaded.length} asset(s)`);
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Asset upload failed");
    }
  };

  const selectedAsset = assets.find((a) => a.path === selectedPath);

  return (
    <aside
      data-testid="simulation-workspace-drawer"
      className="flex h-full w-[380px] max-w-[92vw] shrink-0 flex-col border-l border-[var(--border-hairline)] bg-[var(--bg-panel)]"
    >
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-[var(--border-hairline)] px-3.5">
        <div className="min-w-0">
          <div className="text-[12px] font-semibold text-[var(--text-primary)]">
            Workspace
          </div>
          {workspacePath && (
            <div className="mono truncate text-[9.5px] text-[var(--text-muted)]" title={workspacePath}>
              {workspacePath}
            </div>
          )}
        </div>
        <button
          type="button"
          aria-label="Close workspace drawer"
          onClick={onClose}
          className="rounded p-1 text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-3.5 py-2">
        <span className="text-[11px] font-medium text-[var(--text-secondary)]">
          {files.length} file{files.length === 1 ? "" : "s"} · {assets.length} asset{assets.length === 1 ? "" : "s"}
        </span>
        <input
          ref={uploadInputRef}
          type="file"
          multiple
          className="hidden"
          onChange={(e) => {
            void handleUploadFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <button
          type="button"
          onClick={() => uploadInputRef.current?.click()}
          className="orr-btn-secondary h-7 gap-1 px-2 text-[10.5px]"
        >
          <Plus className="h-3 w-3 text-[var(--accent)]" />
          <span>Add Asset</span>
        </button>
      </div>

      <div className="max-h-44 shrink-0 space-y-0.5 overflow-y-auto border-b border-[var(--border-hairline)] p-2">
        {files.map((f) => {
          const isSel = f.path === selectedPath;
          return (
            <div
              key={f.path}
              className={`flex items-center justify-between gap-2 rounded-md px-2 py-1 text-[11px] ${
                isSel
                  ? "bg-[var(--accent-soft)] text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
              }`}
            >
              <button
                type="button"
                onClick={() => setSelectedPath(f.path)}
                className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
              >
                {f.kind === "image" ? (
                  <ImageIcon className="h-3.5 w-3.5 shrink-0 text-[var(--signal-teal)]" />
                ) : f.kind === "model_3d" ? (
                  <Box className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                ) : (
                  <FileCode className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                )}
                <span className="mono truncate">{f.path}</span>
              </button>
              <a
                href={simApi.getFileDownloadUrl(simId, f.path)}
                download={f.name}
                title={`Download ${f.name}`}
                className="rounded p-1 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                <Download className="h-3 w-3" />
              </a>
            </div>
          );
        })}
      </div>

      <div className="flex min-h-0 flex-1 flex-col p-3">
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <span className="mono truncate text-[11px] font-medium text-[var(--text-primary)]">
            {selectedPath}
          </span>
          {!isBinary && (
            <button
              type="button"
              disabled={saving || loadingFile}
              onClick={() => void handleSave()}
              className="orr-btn-primary h-6 gap-1 px-2 text-[10.5px]"
            >
              <Save className="h-3 w-3" />
              <span>{saving ? "Saving..." : "Save"}</span>
            </button>
          )}
        </div>

        {statusMsg && (
          <div className="mb-2 rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-1 text-[10.5px] text-[var(--signal-teal)]">
            {statusMsg}
          </div>
        )}

        {loadingFile ? (
          <div className="flex flex-1 items-center justify-center text-[11.5px] text-[var(--text-muted)]">
            Reading file...
          </div>
        ) : isBinary ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4 text-center">
            {selectedAsset?.kind === "image" ? (
              <img
                src={selectedAsset.url}
                alt={selectedAsset.name}
                className="max-h-44 rounded object-contain"
              />
            ) : (
              <Box className="h-8 w-8 text-[var(--accent)]" />
            )}
            <div className="mono text-[11px] text-[var(--text-secondary)]">
              {selectedAsset ? `${selectedAsset.kind} · ${selectedAsset.url}` : selectedPath}
            </div>
            <a
              href={simApi.getFileDownloadUrl(simId, selectedPath)}
              download
              className="orr-btn-secondary h-7 gap-1 px-2.5 text-[11px]"
            >
              <Download className="h-3 w-3" />
              <span>Download</span>
            </a>
          </div>
        ) : (
          <textarea
            value={fileContent}
            onChange={(e) => setFileContent(e.target.value)}
            spellCheck={false}
            className="mono min-h-0 flex-1 resize-none rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-2.5 text-[11px] leading-relaxed text-[var(--text-primary)] outline-none focus:border-[var(--accent)]"
          />
        )}
      </div>
    </aside>
  );
}
