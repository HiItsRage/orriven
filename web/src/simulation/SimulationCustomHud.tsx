import { ChevronDown, ChevronRight } from "lucide-react";
import { useState, type CSSProperties } from "react";
import { SelectMenu } from "../components/ui/SelectMenu";
import type {
  CustomHudActionSpec,
  CustomHudControlSpec,
  CustomHudPanelSpec,
  CustomHudSpec,
  CustomHudThemeSpec,
  SimControlPayload,
  SimulationEntity,
} from "./types";

function themePanelStyle(theme?: CustomHudThemeSpec): CSSProperties {
  const preset = theme?.preset ?? "workbench";
  const presets: Record<string, CSSProperties> = {
    workbench: {
      background: "var(--bg-panel)",
      borderColor: "var(--border-subtle)",
      color: "var(--text-primary)",
    },
    glass: {
      background: "rgba(15, 23, 34, 0.62)",
      borderColor: "rgba(148, 163, 184, 0.28)",
      color: "#f8fafc",
      backdropFilter: "blur(12px)",
    },
    tactical: {
      background: "rgba(9, 18, 22, 0.88)",
      borderColor: "rgba(46, 196, 182, 0.45)",
      color: "#d1fae5",
      fontFamily: "ui-monospace, monospace",
    },
    parchment: {
      background: "rgba(247, 240, 224, 0.94)",
      borderColor: "rgba(146, 64, 14, 0.35)",
      color: "#292018",
      fontFamily: "Georgia, serif",
    },
    cyber: {
      background: "rgba(18, 12, 32, 0.86)",
      borderColor: "rgba(236, 72, 153, 0.48)",
      color: "#f5d0fe",
      fontFamily: "ui-monospace, monospace",
    },
    minimal: {
      background: "rgba(15, 20, 28, 0.48)",
      borderColor: "rgba(255, 255, 255, 0.14)",
      color: "var(--text-primary)",
    },
  };
  const base = { ...(presets[preset] ?? presets.workbench) };
  if (theme?.surface_bg) base.background = theme.surface_bg;
  if (theme?.border_color) base.borderColor = theme.border_color;
  if (theme?.text_color) base.color = theme.text_color;
  if (theme?.font_family === "mono") base.fontFamily = "ui-monospace, monospace";
  if (theme?.font_family === "serif") base.fontFamily = "Georgia, serif";
  return base;
}

const ANCHOR_ORDER = ["top-left", "top-right", "bottom-left", "bottom-right"] as const;
type HudAnchor = (typeof ANCHOR_ORDER)[number];

function anchorContainerClass(anchor: HudAnchor, hideDefaultChrome: boolean): string {
  switch (anchor) {
    case "top-left":
      return hideDefaultChrome
        ? "left-3 top-3 flex-col"
        : "left-3 bottom-24 flex-col";
    case "bottom-left":
      return "left-3 bottom-3 flex-col-reverse";
    case "bottom-right":
      return "right-3 bottom-14 flex-col-reverse";
    case "top-right":
    default:
      return "right-3 top-3 flex-col";
  }
}

const TOP_LEVEL_ENTITY_FIELDS = new Set([
  "x",
  "y",
  "z",
  "vx",
  "vy",
  "vz",
  "mass",
  "charge",
  "scale",
  "rotation_y",
  "color",
  "label",
  "asset_id",
  "model_url",
  "sprite_url",
  "texture_url",
  "asset",
  "parent_id",
  "scope_id",
]);

function coerceNumericField(val: unknown): number | undefined {
  return typeof val === "number" && Number.isFinite(val) ? val : undefined;
}

export function SimulationCustomHud({
  customHud,
  parameters,
  metrics,
  environmentState,
  selectedEntity = null,
  controlBusy = false,
  onRunSimControl,
}: {
  customHud?: CustomHudSpec;
  parameters: Record<string, number>;
  metrics: Record<string, string | number | boolean>;
  environmentState?: Record<string, string | number | boolean>;
  selectedEntity?: SimulationEntity | null;
  controlBusy?: boolean;
  onRunSimControl: (payload: SimControlPayload) => void;
}) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [submenus, setSubmenus] = useState<Record<string, boolean>>({});
  const [inputDrafts, setInputDrafts] = useState<Record<string, string>>({});

  const panels = customHud?.panels ?? [];
  if (panels.length === 0) return null;

  const panelStyle = themePanelStyle(customHud?.theme);
  const accent = customHud?.theme?.accent_color || "var(--signal-teal)";
  const hideDefaultChrome = Boolean(customHud?.chrome?.hide_default_chrome);

  const readBoundValue = (ctrl: CustomHudControlSpec): unknown => {
    if (ctrl.env_key && environmentState && environmentState[ctrl.env_key] !== undefined) {
      return environmentState[ctrl.env_key];
    }
    if (ctrl.param_key && typeof parameters[ctrl.param_key] === "number") {
      return parameters[ctrl.param_key];
    }
    if (ctrl.entity_attr && selectedEntity) {
      if (selectedEntity.state && selectedEntity.state[ctrl.entity_attr] !== undefined) {
        return selectedEntity.state[ctrl.entity_attr];
      }
      const raw = (selectedEntity as unknown as Record<string, unknown>)[ctrl.entity_attr];
      if (raw !== undefined) return raw;
    }
    if (ctrl.metric_key && metrics[ctrl.metric_key] !== undefined) {
      return metrics[ctrl.metric_key];
    }
    return ctrl.default;
  };

  const dispatchAction = (
    action: CustomHudActionSpec | undefined,
    ctrl: CustomHudControlSpec,
    nextVal?: unknown
  ) => {
    if (action?.kind === "step") {
      onRunSimControl({ action: "step", ticks: action.ticks ?? 4 });
      return;
    }
    if (action?.kind === "set_view_mode" && action.view_mode) {
      onRunSimControl({ action: "set_view_mode", view_mode: action.view_mode });
      return;
    }
    if (action?.kind === "set_scope") {
      const sid = action.scope_id || (typeof nextVal === "string" ? nextVal : "");
      if (sid) {
        onRunSimControl({ action: "set_scope", scope_id: sid });
      }
      return;
    }
    if (action?.kind === "set_lens") {
      if (action.observation_lens) {
        onRunSimControl({ action: "set_lens", observation_lens: action.observation_lens });
      }
      return;
    }
    if (action?.kind === "evolve_asset" && action.base_asset_id) {
      onRunSimControl({
        action: "evolve_asset",
        base_asset_id: action.base_asset_id,
        new_asset_id: action.new_asset_id || action.base_asset_id,
        mutations: action.mutations,
        rebind_kind: action.rebind_kind,
        rebind_ids: action.rebind_ids,
      });
      return;
    }
    if (action?.kind === "update_assets" && action.asset_catalog) {
      onRunSimControl({
        action: "update_assets",
        asset_catalog: action.asset_catalog,
        rebind_kind: action.rebind_kind,
        new_asset_id: action.new_asset_id,
      });
      return;
    }
    if (action?.kind === "update_rules") {
      if (action.rule_id) {
        onRunSimControl({ action: "remove_rule", rule_id: action.rule_id });
      } else if (action.custom_rule) {
        onRunSimControl({
          action: "update_params",
          custom_rule: action.custom_rule,
          step_after: action.step_after ?? true,
        });
      }
      return;
    }
    if (action?.kind === "remove_entity") {
      const targetId = action.entity_id || selectedEntity?.id;
      if (targetId) {
        onRunSimControl({ action: "remove_entity", entity_id: targetId });
      }
      return;
    }
    if (action?.kind === "update_entity") {
      const targetId = action.entity_id || selectedEntity?.id;
      if (targetId) {
        const entPatch = (action.entity ?? {}) as Record<string, unknown>;
        const statePatch =
          ctrl.entity_attr && nextVal !== undefined && !TOP_LEVEL_ENTITY_FIELDS.has(ctrl.entity_attr)
            ? { ...(typeof entPatch.state === "object" && entPatch.state ? (entPatch.state as Record<string, string | number | boolean>) : {}), [ctrl.entity_attr]: nextVal as string | number | boolean }
            : (entPatch.state as Record<string, string | number | boolean> | undefined);
        const topPatch =
          ctrl.entity_attr && nextVal !== undefined && TOP_LEVEL_ENTITY_FIELDS.has(ctrl.entity_attr)
            ? { [ctrl.entity_attr]: nextVal }
            : {};
        onRunSimControl({
          action: "update_entity",
          entity_id: targetId,
          ...(entPatch as Partial<SimControlPayload>),
          ...topPatch,
          ...(statePatch ? { state: statePatch } : {}),
        });
      }
      return;
    }
    if (action?.kind === "perturb") {
      onRunSimControl({
        action: "custom_action",
        action_id: action.action_id || ctrl.id,
        value: nextVal,
      });
      return;
    }
    if (action?.kind === "spawn") {
      const ent = action.entity ?? {};
      onRunSimControl({
        action: "spawn",
        entity_id:
          typeof ent.entity_id === "string"
            ? ent.entity_id
            : typeof ent.id === "string"
              ? ent.id
              : undefined,
        kind: String(ent.kind ?? "unit"),
        label: typeof ent.label === "string" ? ent.label : ctrl.label,
        x: coerceNumericField(ent.x) ?? 0,
        y: coerceNumericField(ent.y),
        z: coerceNumericField(ent.z) ?? 0,
        color: typeof ent.color === "string" ? ent.color : undefined,
        scale: coerceNumericField(ent.scale),
        rotation_y: coerceNumericField(ent.rotation_y),
        asset: typeof ent.asset === "string" ? ent.asset : undefined,
        asset_id: typeof ent.asset_id === "string" ? ent.asset_id : undefined,
        model_url: typeof ent.model_url === "string" ? ent.model_url : undefined,
        sprite_url: typeof ent.sprite_url === "string" ? ent.sprite_url : undefined,
        texture_url: typeof ent.texture_url === "string" ? ent.texture_url : undefined,
        mesh_parts: Array.isArray(ent.mesh_parts) ? (ent.mesh_parts as SimControlPayload["mesh_parts"]) : undefined,
        vector_2d: Array.isArray(ent.vector_2d) ? (ent.vector_2d as SimControlPayload["vector_2d"]) : undefined,
        locked: typeof ent.locked === "boolean" ? ent.locked : undefined,
        scope_id: typeof ent.scope_id === "string" ? ent.scope_id : undefined,
        state:
          ent.state && typeof ent.state === "object"
            ? (ent.state as Record<string, string | number | boolean>)
            : undefined,
      });
      return;
    }
    if (action?.kind === "run_hook") {
      onRunSimControl({
        action: "custom_action",
        action_id: action.action_id || action.hook || ctrl.id,
        hook: action.hook,
        value: nextVal ?? action.value,
      });
      return;
    }
    if (action?.kind === "update_env") {
      const patch = {
        ...(action.environment_state ?? {}),
        ...(ctrl.env_key && nextVal !== undefined
          ? { [ctrl.env_key]: nextVal as string | number | boolean }
          : {}),
      };
      if (Object.keys(patch).length > 0) {
        onRunSimControl({
          action: "update_params",
          scope_id: action.target_scope,
          environment_state: patch,
          step_after: ctrl.step_after ?? action.step_after ?? false,
        });
      }
      return;
    }
    if (ctrl.env_key && nextVal !== undefined) {
      onRunSimControl({
        action: "update_params",
        scope_id: action?.target_scope,
        environment_state: { [ctrl.env_key]: nextVal as string | number | boolean },
        step_after: ctrl.step_after ?? action?.step_after ?? false,
      });
      return;
    }
    if (ctrl.entity_attr && selectedEntity && nextVal !== undefined) {
      const isTop = TOP_LEVEL_ENTITY_FIELDS.has(ctrl.entity_attr);
      onRunSimControl({
        action: "update_entity",
        entity_id: selectedEntity.id,
        ...(isTop ? { [ctrl.entity_attr]: nextVal } : {}),
        ...(!isTop ? { state: { [ctrl.entity_attr]: nextVal as string | number | boolean } } : {}),
      });
      return;
    }
    if (ctrl.param_key && (typeof nextVal === "number" || typeof nextVal === "boolean")) {
      const numVal = typeof nextVal === "boolean" ? (nextVal ? 1 : 0) : nextVal;
      onRunSimControl({
        action: "update_params",
        parameters: { [ctrl.param_key]: numVal, ...(action?.parameters ?? {}) },
        step_after: ctrl.step_after ?? action?.step_after ?? false,
      });
      return;
    }
    if (action?.kind === "update_params" && action.parameters) {
      onRunSimControl({
        action: "update_params",
        parameters: action.parameters,
        step_after: action.step_after ?? true,
      });
      return;
    }
    onRunSimControl({
      action: "custom_action",
      action_id: ctrl.id,
      value: nextVal,
    });
  };

  const renderControl = (ctrl: CustomHudControlSpec) => {
    if (ctrl.type === "button") {
      const cls =
        ctrl.variant === "primary"
          ? "orr-btn-primary h-7 w-full justify-start gap-1.5 px-2.5 text-[11px]"
          : ctrl.variant === "danger"
            ? "orr-btn-secondary h-7 w-full justify-start gap-1.5 border-[var(--status-error)]/40 px-2.5 text-[11px] text-[var(--status-error)]"
            : "orr-btn-secondary h-7 w-full justify-start gap-1.5 px-2.5 text-[11px]";
      return (
        <button
          key={ctrl.id}
          type="button"
          disabled={controlBusy}
          onClick={() => dispatchAction(ctrl.action, ctrl)}
          className={cls}
        >
          {ctrl.icon_asset && (
            <img src={ctrl.icon_asset} alt="" className="h-3.5 w-3.5 rounded object-contain" />
          )}
          <span className="truncate">{ctrl.label || ctrl.id}</span>
        </button>
      );
    }

    if (ctrl.type === "slider") {
      const bound = readBoundValue(ctrl);
      const val = typeof bound === "number" ? bound : Number(bound ?? ctrl.min ?? 0) || 0;
      const min = ctrl.min ?? 0;
      const max = ctrl.max ?? 1;
      const step = ctrl.step ?? 0.05;
      return (
        <label key={ctrl.id} className="block space-y-1">
          <div className="flex items-center justify-between text-[10.5px] opacity-85">
            <span>{ctrl.label || ctrl.env_key || ctrl.param_key || ctrl.entity_attr}</span>
            <span className="mono tabular" style={{ color: accent }}>
              {Number(val).toFixed(step < 0.1 ? 2 : 1)}
              {ctrl.unit ? ` ${ctrl.unit}` : ""}
            </span>
          </div>
          <input
            type="range"
            min={min}
            max={max}
            step={step}
            value={val}
            onChange={(e) => dispatchAction(ctrl.action, ctrl, Number(e.target.value))}
            className="h-1.5 w-full accent-[var(--signal-teal)]"
          />
        </label>
      );
    }

    if (ctrl.type === "toggle") {
      const bound = readBoundValue(ctrl);
      const cur = typeof bound === "number" ? bound > 0.5 : Boolean(bound);
      return (
        <button
          key={ctrl.id}
          type="button"
          onClick={() => dispatchAction(ctrl.action, ctrl, !cur)}
          className="flex w-full items-center justify-between rounded-md border border-current/15 px-2.5 py-1.5 text-[11px] hover:border-current/35"
        >
          <span>{ctrl.label || ctrl.env_key || ctrl.id}</span>
          <span
            className="mono rounded px-1.5 py-0.5 text-[9.5px] font-semibold"
            style={{
              backgroundColor: cur ? accent : "transparent",
              color: cur ? "#091016" : "inherit",
            }}
          >
            {cur ? "ON" : "OFF"}
          </span>
        </button>
      );
    }

    if (ctrl.type === "select" && ctrl.options && ctrl.options.length > 0) {
      const bound = readBoundValue(ctrl);
      const cur =
        bound !== undefined ? String(bound) : String(ctrl.options[0].value);
      return (
        <div key={ctrl.id} className="space-y-1">
          {ctrl.label && <div className="text-[10.5px] opacity-80">{ctrl.label}</div>}
          <SelectMenu
            ariaLabel={ctrl.label || ctrl.id}
            value={cur}
            options={ctrl.options}
            onChange={(val) => {
              const maybeNum = Number(val);
              const parsed =
                !ctrl.env_key &&
                ctrl.action?.kind !== "set_scope" &&
                ctrl.action?.kind !== "update_env" &&
                Number.isFinite(maybeNum) &&
                val.trim() !== ""
                  ? maybeNum
                  : val;
              dispatchAction(ctrl.action, ctrl, parsed);
            }}
            triggerClassName="h-7 w-full justify-between px-2.5 text-[11px]"
          />
        </div>
      );
    }

    if (ctrl.type === "input") {
      const bound = readBoundValue(ctrl);
      const draft =
        inputDrafts[ctrl.id] !== undefined
          ? inputDrafts[ctrl.id]
          : bound !== undefined
            ? String(bound)
            : "";
      const inputKind = ctrl.input_type ?? "text";
      const commitDraft = () => {
        const val =
          inputKind === "number"
            ? Number(draft)
            : draft;
        if (inputKind === "number" && !Number.isFinite(val as number)) return;
        dispatchAction(ctrl.action, ctrl, val);
      };
      return (
        <form
          key={ctrl.id}
          onSubmit={(e) => {
            e.preventDefault();
            commitDraft();
          }}
          className="space-y-1"
        >
          {ctrl.label && <div className="text-[10.5px] opacity-80">{ctrl.label}</div>}
          <div className="flex items-center gap-1">
            <input
              type={inputKind}
              value={draft}
              placeholder={ctrl.placeholder}
              onChange={(e) => {
                const next = e.target.value;
                setInputDrafts((prev) => ({ ...prev, [ctrl.id]: next }));
                if (inputKind === "color") {
                  dispatchAction(ctrl.action, ctrl, next);
                }
              }}
              className="min-w-0 flex-1 rounded border border-current/20 bg-black/15 px-2 py-1 text-[10.5px] outline-none focus:border-current/45"
            />
            {inputKind !== "color" && (
              <button
                type="submit"
                disabled={controlBusy}
                className="orr-btn-secondary h-6 shrink-0 px-2 text-[10px]"
              >
                Set
              </button>
            )}
          </div>
        </form>
      );
    }

    if (ctrl.type === "metric") {
      const rawVal = readBoundValue(ctrl);
      return (
        <div
          key={ctrl.id}
          className="flex items-center justify-between rounded border border-current/12 px-2 py-1 text-[10.5px]"
        >
          <span className="opacity-75">{ctrl.label || ctrl.metric_key || ctrl.env_key}</span>
          <span className="mono tabular font-semibold" style={{ color: ctrl.color || accent }}>
            {rawVal !== undefined ? String(rawVal) : "—"}
            {ctrl.unit ? ` ${ctrl.unit}` : ""}
          </span>
        </div>
      );
    }

    if (ctrl.type === "badge") {
      const rawVal = readBoundValue(ctrl);
      const display = rawVal !== undefined ? String(rawVal) : ctrl.content || "";
      return (
        <div
          key={ctrl.id}
          className="flex items-center justify-between gap-1.5 text-[10.5px]"
        >
          {ctrl.label && <span className="opacity-75">{ctrl.label}</span>}
          <span
            className="mono rounded-full border border-current/20 px-2 py-0.5 text-[9.5px] font-semibold"
            style={{ color: ctrl.color || accent }}
          >
            {display || ctrl.id}
          </span>
        </div>
      );
    }

    if (ctrl.type === "image" && ctrl.asset_url) {
      return (
        <img
          key={ctrl.id}
          src={ctrl.asset_url}
          alt={ctrl.label || "HUD visual"}
          className="max-h-24 w-full rounded-md border border-current/15 object-contain"
        />
      );
    }

    if (ctrl.type === "table") {
      const bound = readBoundValue(ctrl);
      let rawRows: unknown = ctrl.rows ?? bound;
      if (typeof rawRows === "string") {
        try {
          rawRows = JSON.parse(rawRows);
        } catch {
          rawRows = [];
        }
      }
      const rowList = Array.isArray(rawRows) ? rawRows : [];
      const firstObj = rowList.find(
        (r) => r && typeof r === "object" && !Array.isArray(r)
      ) as Record<string, unknown> | undefined;
      const cols =
        ctrl.columns && ctrl.columns.length > 0
          ? ctrl.columns
          : firstObj
            ? Object.keys(firstObj)
            : [];
      const isOpen =
        submenus[ctrl.id] !== undefined
          ? submenus[ctrl.id]
          : ctrl.open_by_default !== false;

      return (
        <div key={ctrl.id} className="rounded-md border border-current/15 p-1.5">
          <button
            type="button"
            onClick={() => setSubmenus((prev) => ({ ...prev, [ctrl.id]: !isOpen }))}
            className="flex w-full items-center justify-between gap-1.5 text-left text-[11px] font-medium"
          >
            <span className="truncate">{ctrl.label || ctrl.id}</span>
            <span className="flex shrink-0 items-center gap-1 opacity-75">
              <span className="mono tabular text-[9.5px]">{rowList.length}</span>
              {ctrl.collapsible !== false &&
                (isOpen ? (
                  <ChevronDown className="h-3 w-3" />
                ) : (
                  <ChevronRight className="h-3 w-3" />
                ))}
            </span>
          </button>
          {isOpen && (
            <div className="mt-1.5 max-h-44 overflow-auto border-t border-current/10 pt-1">
              {rowList.length === 0 ? (
                <div className="py-1 text-[10px] opacity-60">No rows yet.</div>
              ) : (
                <table className="w-full border-collapse text-left text-[10px]">
                  {cols.length > 0 && (
                    <thead>
                      <tr className="border-b border-current/15 opacity-75">
                        {cols.map((col) => (
                          <th key={col} className="px-1 py-0.5 font-semibold whitespace-nowrap">
                            {col}
                          </th>
                        ))}
                      </tr>
                    </thead>
                  )}
                  <tbody className="divide-y divide-current/8">
                    {rowList.slice(0, 60).map((row, rIdx) => {
                      const cells = Array.isArray(row)
                        ? row
                        : row && typeof row === "object"
                          ? cols.map((c) => (row as Record<string, unknown>)[c])
                          : [row];
                      return (
                        <tr key={rIdx} className="hover:bg-white/5">
                          {cells.map((cell, cIdx) => (
                            <td key={cIdx} className="mono px-1 py-0.5 whitespace-nowrap">
                              {cell !== undefined && cell !== null ? String(cell) : "—"}
                            </td>
                          ))}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </div>
      );
    }

    if (ctrl.type === "submenu") {
      const open = Boolean(submenus[ctrl.id]);
      return (
        <div key={ctrl.id} className="rounded-md border border-current/15 p-1.5">
          <button
            type="button"
            onClick={() => setSubmenus((prev) => ({ ...prev, [ctrl.id]: !open }))}
            className="flex w-full items-center justify-between text-[11px] font-medium"
          >
            <span className="flex items-center gap-1.5">
              {ctrl.icon_asset && (
                <img src={ctrl.icon_asset} alt="" className="h-3.5 w-3.5 object-contain" />
              )}
              {ctrl.label || ctrl.id}
            </span>
            {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
          </button>
          {open && ctrl.controls && (
            <div className="mt-1.5 space-y-1.5 border-t border-current/10 pt-1.5">
              {ctrl.controls.map(renderControl)}
            </div>
          )}
        </div>
      );
    }

    return (
      <div key={ctrl.id} className="text-[11px] leading-snug opacity-85">
        {ctrl.content || ctrl.label}
      </div>
    );
  };

  const panelsByAnchor: Record<HudAnchor, CustomHudPanelSpec[]> = {
    "top-left": [],
    "top-right": [],
    "bottom-left": [],
    "bottom-right": [],
  };
  for (const p of panels) {
    const a: HudAnchor = ANCHOR_ORDER.includes(p.anchor as HudAnchor)
      ? (p.anchor as HudAnchor)
      : "top-right";
    panelsByAnchor[a].push(p);
  }

  return (
    <>
      {ANCHOR_ORDER.map((anchor) => {
        const group = panelsByAnchor[anchor];
        if (group.length === 0) return null;
        const hasTable = group.some((p) =>
          p.controls.some(
            (c) =>
              c.type === "table" ||
              (c.type === "submenu" && c.controls?.some((sub) => sub.type === "table"))
          )
        );
        return (
          <div
            key={anchor}
            className={`pointer-events-none absolute z-20 flex max-h-[82%] ${
              hasTable ? "w-[332px] max-w-[48vw]" : "w-[238px] max-w-[44vw]"
            } gap-2 overflow-y-auto ${anchorContainerClass(
              anchor,
              hideDefaultChrome
            )}`}
          >
            {group.map((panel) => {
              const isClosed =
                collapsed[panel.id] !== undefined
                  ? collapsed[panel.id]
                  : panel.open_by_default === false;
              return (
                <div
                  key={panel.id}
                  data-testid={`custom-hud-panel-${panel.id}`}
                  style={panelStyle}
                  className="pointer-events-auto shrink-0 rounded-xl border p-2.5 shadow-lg transition-all"
                >
                  <button
                    type="button"
                    onClick={() => setCollapsed((prev) => ({ ...prev, [panel.id]: !isClosed }))}
                    className="flex w-full items-center justify-between gap-2 text-left text-[11.5px] font-semibold"
                  >
                    <span className="flex min-w-0 items-center gap-1.5">
                      {panel.icon_asset && (
                        <img
                          src={panel.icon_asset}
                          alt=""
                          className="h-4 w-4 shrink-0 rounded object-contain"
                        />
                      )}
                      <span className="truncate">{panel.title}</span>
                    </span>
                    {panel.collapsible !== false &&
                      (isClosed ? (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0 opacity-70" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-70" />
                      ))}
                  </button>
                  {!isClosed && panel.controls.length > 0 && (
                    <div className="mt-2 space-y-2 border-t border-current/12 pt-2">
                      {panel.controls.map(renderControl)}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        );
      })}
    </>
  );
}
