import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Pencil,
  Plus,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { SkillSpecItem, SkillsPayload } from "../types/orriven";
import { RichMarkup } from "./RichMarkup";

const DOMAIN_FILTERS = [
  { id: "all", label: "All" },
  { id: "coding", label: "Coding" },
  { id: "games", label: "Game Dev" },
  { id: "websites", label: "Web UI" },
  { id: "apps", label: "Apps" },
  { id: "research", label: "Research" },
  { id: "simulation", label: "Simulation" },
  { id: "novel_writing", label: "Writing" },
];

function splitLines(raw: string): string[] {
  return raw
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function splitCommaTags(raw: string): string[] {
  return raw
    .split(",")
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
}

interface SkillDraft {
  skill_id: string;
  name: string;
  description: string;
  domainsText: string;
  categoriesText: string;
  tagsText: string;
  priority: number;
  scope: "user" | "workspace";
  plannerText: string;
  craftText: string;
  antiSlopText: string;
  checklistText: string;
  body: string;
}

function emptyDraft(): SkillDraft {
  return {
    skill_id: "",
    name: "",
    description: "",
    domainsText: "coding",
    categoriesText: "engineering_build",
    tagsText: "",
    priority: 75,
    scope: "workspace",
    plannerText: "",
    craftText: "",
    antiSlopText: "",
    checklistText: "",
    body: "### Playbook\n\nDescribe domain workflow, edge cases, and concrete checks here.",
  };
}

function draftFromSkill(skill: SkillSpecItem, forceNewScope?: "user" | "workspace"): SkillDraft {
  return {
    skill_id: skill.skill_id,
    name: skill.name,
    description: skill.description,
    domainsText: skill.domains.join(", "),
    categoriesText: skill.categories.join(", "),
    tagsText: skill.tags.join(", "),
    priority: skill.priority,
    scope:
      forceNewScope ??
      (skill.source === "workspace" ? "workspace" : "user"),
    plannerText: skill.planner_guidance.join("\n"),
    craftText: skill.craft_principles.join("\n"),
    antiSlopText: skill.anti_slop_rules.join("\n"),
    checklistText: skill.verification_checklist.join("\n"),
    body: skill.body,
  };
}

export function SkillsView({
  sessionId,
  initialPayload,
  onToast,
}: {
  sessionId: string | null;
  initialPayload?: SkillsPayload;
  onToast?: (text: string, kind?: "ok" | "info") => void;
}) {
  const [payload, setPayload] = useState<SkillsPayload | null>(
    initialPayload ?? null
  );
  const [loading, setLoading] = useState(!initialPayload);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [domainFilter, setDomainFilter] = useState("all");
  const [selectedId, setSelectedId] = useState<string | null>(
    initialPayload?.skills[0]?.skill_id ?? null
  );
  const [editingDraft, setEditingDraft] = useState<SkillDraft | null>(null);
  const [isCreating, setIsCreating] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);

  const loadSkills = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const next = await api.listSkills(sessionId ?? undefined);
      setPayload(next);
      setSelectedId((prev) =>
        prev && next.skills.some((s) => s.skill_id === prev)
          ? prev
          : next.skills[0]?.skill_id ?? null
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load skills.");
    } finally {
      setLoading(false);
    }
  }, [sessionId]);

  useEffect(() => {
    if (!initialPayload) {
      void loadSkills();
    }
  }, [loadSkills, initialPayload]);

  const filteredSkills = useMemo(() => {
    const items = payload?.skills ?? [];
    const q = query.trim().toLowerCase();
    return items.filter((s) => {
      if (domainFilter !== "all" && !s.domains.includes(domainFilter)) {
        return false;
      }
      if (!q) return true;
      return (
        s.name.toLowerCase().includes(q) ||
        s.skill_id.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.tags.some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [payload, query, domainFilter]);

  const selectedSkill =
    filteredSkills.find((s) => s.skill_id === selectedId) ??
    payload?.skills.find((s) => s.skill_id === selectedId) ??
    filteredSkills[0] ??
    null;

  const handleToggleEnabled = async (skill: SkillSpecItem) => {
    setBusyId(skill.skill_id);
    try {
      const updated = await api.toggleSkill(
        skill.skill_id,
        !skill.enabled,
        sessionId ?? undefined
      );
      setPayload((prev) =>
        prev
          ? {
              ...prev,
              skills: prev.skills.map((item) =>
                item.skill_id === updated.skill_id ? updated : item
              ),
            }
          : prev
      );
      onToast?.(
        `${updated.name} ${updated.enabled ? "enabled" : "disabled"}.`,
        "info"
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to toggle skill.");
    } finally {
      setBusyId(null);
    }
  };

  const handleSaveDraft = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingDraft) return;
    setBusyId("save");
    setError(null);
    try {
      const saved = await api.saveSkill({
        skill_id: editingDraft.skill_id.trim(),
        name: editingDraft.name.trim(),
        description: editingDraft.description.trim(),
        domains: splitCommaTags(editingDraft.domainsText) || ["general"],
        categories: splitCommaTags(editingDraft.categoriesText),
        tags: splitCommaTags(editingDraft.tagsText),
        priority: Math.max(0, Math.min(200, Number(editingDraft.priority) || 70)),
        enabled: true,
        planner_guidance: splitLines(editingDraft.plannerText),
        craft_principles: splitLines(editingDraft.craftText),
        anti_slop_rules: splitLines(editingDraft.antiSlopText),
        verification_checklist: splitLines(editingDraft.checklistText),
        body: editingDraft.body,
        scope: editingDraft.scope,
        session_id: sessionId ?? undefined,
      });
      await loadSkills();
      setSelectedId(saved.skill_id);
      setEditingDraft(null);
      setIsCreating(false);
      onToast?.(`Saved skill "${saved.name}" (${saved.source}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save skill.");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteCustom = async (skill: SkillSpecItem) => {
    setBusyId(skill.skill_id);
    setError(null);
    try {
      await api.deleteSkill(skill.skill_id, sessionId ?? undefined);
      await loadSkills();
      setEditingDraft(null);
      onToast?.(`Removed custom skill "${skill.name}".`, "info");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete skill.");
    } finally {
      setBusyId(null);
    }
  };

  const stack = payload?.stack;

  return (
    <div className="flex h-full min-h-0 flex-col bg-[var(--bg-canvas)]">
      {/* Top Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] px-4 py-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 shrink-0 text-[var(--signal-teal)]" />
            <h2 className="text-[14px] font-semibold text-[var(--text-primary)]">
              Domain Skills & Craft Playbooks
            </h2>
          </div>
          <p className="mt-0.5 text-[11.5px] text-[var(--text-secondary)]">
            Shared guides and standards agents follow automatically.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {stack && stack.detected_stacks.length > 0 && (
            <div className="hidden items-center gap-1.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-1 text-[11px] xl:flex">
              <span className="text-[var(--text-muted)]">Stack:</span>
              {stack.detected_stacks.map((st) => (
                <span
                  key={st}
                  className="mono rounded bg-[var(--signal-teal-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--signal-teal)]"
                >
                  {st}
                </span>
              ))}
            </div>
          )}
          <button
            type="button"
            onClick={() => {
              setIsCreating(true);
              setEditingDraft(emptyDraft());
            }}
            className="orr-btn-primary h-8 gap-1.5 px-3 text-[12px]"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>New Skill</span>
          </button>
        </div>
      </div>

      {error && (
        <div className="border-b border-[var(--status-error)]/35 bg-[var(--status-error)]/10 px-4 py-2 text-[12px] text-[var(--status-error)]">
          {error}
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* Left Sidebar: Filter + List */}
        <div className="flex max-h-[38vh] w-full shrink-0 flex-col border-b border-[var(--border-hairline)] bg-[var(--bg-panel)] lg:max-h-none lg:w-[340px] lg:border-b-0 lg:border-r">
          <div className="space-y-2 border-b border-[var(--border-hairline)] p-3">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search skills or tags..."
                aria-label="Search skills"
                className="orr-input h-8 w-full pl-8 pr-2.5 text-[12px]"
              />
            </div>
            <div className="flex flex-wrap gap-1">
              {DOMAIN_FILTERS.map((d) => (
                <button
                  key={d.id}
                  type="button"
                  onClick={() => setDomainFilter(d.id)}
                  className={`rounded-md px-2 py-0.5 text-[11px] transition-colors ${
                    domainFilter === d.id
                      ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  {d.label}
                </button>
              ))}
            </div>
          </div>

          <div className="min-h-0 flex-1 divide-y divide-[var(--border-hairline)] overflow-y-auto">
            {loading && !payload ? (
              <div className="p-4 text-[12px] text-[var(--text-muted)]">
                Loading skills...
              </div>
            ) : filteredSkills.length === 0 ? (
              <div className="p-4 text-[12px] text-[var(--text-muted)]">
                No matching skills.
              </div>
            ) : (
              filteredSkills.map((sk) => {
                const active =
                  !editingDraft && selectedSkill?.skill_id === sk.skill_id;
                return (
                  <div
                    key={sk.skill_id}
                    className={`flex items-start justify-between gap-2 px-3 py-2.5 transition-colors ${
                      active
                        ? "bg-[var(--accent-soft)]"
                        : "hover:bg-[var(--bg-hover)]/60"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setIsCreating(false);
                        setEditingDraft(null);
                        setSelectedId(sk.skill_id);
                      }}
                      className="min-w-0 flex-1 text-left"
                    >
                      <div className="flex items-center gap-1.5">
                        <span
                          className={`truncate text-[12.5px] font-medium ${
                            sk.enabled
                              ? "text-[var(--text-primary)]"
                              : "text-[var(--text-muted)] line-through"
                          }`}
                        >
                          {sk.name}
                        </span>
                        <span className="mono shrink-0 rounded border border-[var(--border-hairline)] px-1 py-0 text-[9.5px] uppercase text-[var(--text-muted)]">
                          {sk.source}
                        </span>
                      </div>
                      <p className="mt-0.5 line-clamp-2 text-[11px] text-[var(--text-secondary)]">
                        {sk.description}
                      </p>
                    </button>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={sk.enabled}
                      aria-label={`Toggle ${sk.name}`}
                      disabled={busyId === sk.skill_id}
                      onClick={() => void handleToggleEnabled(sk)}
                      className={`mt-0.5 h-4.5 w-8 shrink-0 rounded-full p-0.5 transition-colors ${
                        sk.enabled
                          ? "bg-[var(--signal-teal)]"
                          : "bg-[var(--border-strong)]"
                      }`}
                    >
                      <span
                        className={`block h-3.5 w-3.5 rounded-full bg-white transition-transform ${
                          sk.enabled ? "translate-x-3.5" : "translate-x-0"
                        }`}
                      />
                    </button>
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Right Detail / Editor Pane */}
        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {editingDraft ? (
            <form
              onSubmit={(e) => void handleSaveDraft(e)}
              className="mx-auto max-w-3xl space-y-4"
            >
              <div className="flex items-center justify-between">
                <h3 className="text-[15px] font-semibold text-[var(--text-primary)]">
                  {isCreating
                    ? "Create Custom SKILL.md"
                    : `Customize Skill: ${editingDraft.name}`}
                </h3>
                <button
                  type="button"
                  onClick={() => {
                    setEditingDraft(null);
                    setIsCreating(false);
                  }}
                  className="orr-btn-secondary h-7 gap-1 px-2.5 text-[11.5px]"
                >
                  <X className="h-3.5 w-3.5" />
                  <span>Cancel</span>
                </button>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Skill ID (slug)
                  </label>
                  <input
                    type="text"
                    value={editingDraft.skill_id}
                    disabled={!isCreating}
                    onChange={(e) =>
                      setEditingDraft({ ...editingDraft, skill_id: e.target.value })
                    }
                    placeholder="e.g. unity-shaders"
                    required
                    className="orr-input h-8.5 w-full px-2.5 text-[12px]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Display Name
                  </label>
                  <input
                    type="text"
                    value={editingDraft.name}
                    onChange={(e) =>
                      setEditingDraft({ ...editingDraft, name: e.target.value })
                    }
                    placeholder="Unity Shader Craft"
                    required
                    className="orr-input h-8.5 w-full px-2.5 text-[12px]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Save Scope
                  </label>
                  <select
                    value={editingDraft.scope}
                    onChange={(e) =>
                      setEditingDraft({
                        ...editingDraft,
                        scope: e.target.value as "user" | "workspace",
                      })
                    }
                    className="orr-input h-8.5 w-full px-2.5 text-[12px]"
                  >
                    <option value="workspace">Workspace (.orriven/skills)</option>
                    <option value="user">Global User (~/.orriven/skills)</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                  Summary
                </label>
                <input
                  type="text"
                  value={editingDraft.description}
                  onChange={(e) =>
                    setEditingDraft({ ...editingDraft, description: e.target.value })
                  }
                  placeholder="Concise summary of what this skill enforces..."
                  className="orr-input h-8.5 w-full px-2.5 text-[12px]"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Domains (comma-separated)
                  </label>
                  <input
                    type="text"
                    value={editingDraft.domainsText}
                    onChange={(e) =>
                      setEditingDraft({ ...editingDraft, domainsText: e.target.value })
                    }
                    className="orr-input h-8.5 w-full px-2.5 text-[12px]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Categories
                  </label>
                  <input
                    type="text"
                    value={editingDraft.categoriesText}
                    onChange={(e) =>
                      setEditingDraft({
                        ...editingDraft,
                        categoriesText: e.target.value,
                      })
                    }
                    className="orr-input h-8.5 w-full px-2.5 text-[12px]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Match Tags
                  </label>
                  <input
                    type="text"
                    value={editingDraft.tagsText}
                    onChange={(e) =>
                      setEditingDraft({ ...editingDraft, tagsText: e.target.value })
                    }
                    placeholder="react, canvas, pytest"
                    className="orr-input h-8.5 w-full px-2.5 text-[12px]"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Craft Principles (one per line)
                  </label>
                  <textarea
                    rows={4}
                    value={editingDraft.craftText}
                    onChange={(e) =>
                      setEditingDraft({ ...editingDraft, craftText: e.target.value })
                    }
                    className="orr-input w-full p-2.5 text-[12px]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Anti-Slop Prohibitions (one per line)
                  </label>
                  <textarea
                    rows={4}
                    value={editingDraft.antiSlopText}
                    onChange={(e) =>
                      setEditingDraft({ ...editingDraft, antiSlopText: e.target.value })
                    }
                    className="orr-input w-full p-2.5 text-[12px]"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Planner Guidance (one per line)
                  </label>
                  <textarea
                    rows={3}
                    value={editingDraft.plannerText}
                    onChange={(e) =>
                      setEditingDraft({ ...editingDraft, plannerText: e.target.value })
                    }
                    className="orr-input w-full p-2.5 text-[12px]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                    Verification Checklist (one per line)
                  </label>
                  <textarea
                    rows={3}
                    value={editingDraft.checklistText}
                    onChange={(e) =>
                      setEditingDraft({
                        ...editingDraft,
                        checklistText: e.target.value,
                      })
                    }
                    className="orr-input w-full p-2.5 text-[12px]"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-[11.5px] font-medium text-[var(--text-secondary)]">
                  Markdown Playbook
                </label>
                <textarea
                  rows={6}
                  value={editingDraft.body}
                  onChange={(e) =>
                    setEditingDraft({ ...editingDraft, body: e.target.value })
                  }
                  className="orr-input mono w-full p-2.5 text-[12px]"
                />
              </div>

              <div className="flex justify-end gap-2">
                <button
                  type="submit"
                  disabled={busyId === "save"}
                  className="orr-btn-primary h-9 px-4 text-[12.5px]"
                >
                  Save SKILL.md
                </button>
              </div>
            </form>
          ) : selectedSkill ? (
            <div className="mx-auto max-w-3xl space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-hairline)] pb-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-[17px] font-semibold tracking-tight text-[var(--text-primary)]">
                      {selectedSkill.name}
                    </h3>
                    <span className="mono rounded border border-[var(--border-hairline)] bg-[var(--bg-panel)] px-2 py-0.5 text-[10.5px] text-[var(--text-secondary)]">
                      {selectedSkill.skill_id}
                    </span>
                    <span className="mono rounded bg-[var(--accent-soft)] px-2 py-0.5 text-[10.5px] uppercase text-[var(--accent)]">
                      {selectedSkill.source}
                    </span>
                  </div>
                  <p className="mt-1 text-[13px] text-[var(--text-secondary)]">
                    {selectedSkill.description}
                  </p>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {selectedSkill.domains.map((dom) => (
                      <span
                        key={dom}
                        className="mono rounded border border-[var(--border-hairline)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]"
                      >
                        domain:{dom}
                      </span>
                    ))}
                    {selectedSkill.tags.map((tag) => (
                      <span
                        key={tag}
                        className="mono rounded bg-[var(--bg-panel)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]"
                      >
                        #{tag}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setIsCreating(false);
                      setEditingDraft(draftFromSkill(selectedSkill));
                    }}
                    className="orr-btn-secondary h-8 gap-1.5 px-3 text-[12px]"
                  >
                    <Pencil className="h-3.5 w-3.5" />
                    <span>
                      {selectedSkill.source === "builtin"
                        ? "Customize Copy"
                        : "Edit"}
                    </span>
                  </button>
                  {selectedSkill.source !== "builtin" && (
                    <button
                      type="button"
                      disabled={busyId === selectedSkill.skill_id}
                      onClick={() => void handleDeleteCustom(selectedSkill)}
                      className="orr-btn-secondary h-8 gap-1 px-2.5 text-[12px] text-[var(--status-error)]"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      <span>Delete</span>
                    </button>
                  )}
                </div>
              </div>

              {selectedSkill.craft_principles.length > 0 && (
                <section className="orr-surface space-y-2 p-4">
                  <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--signal-teal)]">
                    <CheckCircle2 className="h-4 w-4" />
                    <span>Craft Standards</span>
                  </div>
                  <ul className="space-y-1.5 text-[12.5px] text-[var(--text-primary)]">
                    {selectedSkill.craft_principles.map((rule) => (
                      <li key={rule} className="leading-relaxed">
                        • {rule}
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {selectedSkill.anti_slop_rules.length > 0 && (
                <section className="orr-surface space-y-2 border-[var(--status-warn)]/35 p-4">
                  <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--status-warn)]">
                    <AlertTriangle className="h-4 w-4" />
                    <span>Anti-Slop Prohibitions</span>
                  </div>
                  <ul className="space-y-1.5 text-[12.5px] text-[var(--text-primary)]">
                    {selectedSkill.anti_slop_rules.map((rule) => (
                      <li key={rule} className="leading-relaxed">
                        • {rule}
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {(selectedSkill.planner_guidance.length > 0 ||
                selectedSkill.verification_checklist.length > 0) && (
                <section className="orr-surface space-y-3 p-4">
                  <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--accent)]">
                    <ShieldCheck className="h-4 w-4" />
                    <span>Planning & Verification Gates</span>
                  </div>
                  {selectedSkill.planner_guidance.map((g) => (
                    <p
                      key={g}
                      className="text-[12px] leading-relaxed text-[var(--text-secondary)]"
                    >
                      Plan: {g}
                    </p>
                  ))}
                  {selectedSkill.verification_checklist.map((v) => (
                    <p
                      key={v}
                      className="text-[12px] leading-relaxed text-[var(--text-primary)]"
                    >
                      Verify: {v}
                    </p>
                  ))}
                </section>
              )}

              {selectedSkill.body && (
                <section className="orr-surface space-y-2 p-4">
                  <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--text-primary)]">
                    <BookOpen className="h-4 w-4 text-[var(--tone-sky)]" />
                    <span>Playbook</span>
                  </div>
                  <RichMarkup content={selectedSkill.body} />
                </section>
              )}
            </div>
          ) : (
            <div className="flex h-full items-center justify-center text-[13px] text-[var(--text-muted)]">
              Select a skill to inspect its standards and playbook.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
