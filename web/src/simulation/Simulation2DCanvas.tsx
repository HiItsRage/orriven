import { Maximize2, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ThemeMode } from "../types/orriven";
import { resolveVisualSpec } from "./SimulationAssetMeshes";
import type {
  Draw2DPrimitive,
  SimVector2DPartSpec,
  SimulationEntity,
  SimulationEnvironmentSpec,
  SimulationInteraction,
} from "./types";

export interface Simulation2DCanvasProps {
  themeMode: ThemeMode;
  env: SimulationEnvironmentSpec | null;
  entities: SimulationEntity[];
  interactions: SimulationInteraction[];
  fieldGrid?: number[][] | null;
  frameDraw2D?: Draw2DPrimitive[];
  arenaRx: number;
  arenaRz: number;
  playing: boolean;
  showLabels?: boolean;
  selectedEntityId?: string | null;
  sandboxTool?: "inspect" | "spawn" | "pulse";
  onSelectEntity?: (entityId: string) => void;
  onCanvasClickWorld?: (wx: number, wz: number) => void;
}

const IMAGE_CACHE = new Map<string, HTMLImageElement>();

function getCachedImage(url: string, onLoad: () => void): HTMLImageElement | null {
  if (!url) return null;
  const cached = IMAGE_CACHE.get(url);
  if (cached) {
    return cached.complete && cached.naturalWidth > 0 ? cached : null;
  }
  const img = new Image();
  img.crossOrigin = "anonymous";
  img.onload = onLoad;
  img.src = url;
  IMAGE_CACHE.set(url, img);
  return null;
}

function renderVector2DParts(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  unitPx: number,
  parts: SimVector2DPartSpec[],
  baseColor: string,
  rotation = 0
): void {
  ctx.save();
  ctx.translate(cx, cy);
  if (rotation) {
    ctx.rotate(rotation);
  }
  for (const part of parts) {
    ctx.save();
    ctx.globalAlpha = part.opacity ?? 1;
    const x = (part.x ?? 0) * unitPx;
    const y = (part.y ?? 0) * unitPx;
    if (part.rotation) {
      ctx.translate(x, y);
      ctx.rotate(part.rotation);
      ctx.translate(-x, -y);
    }
    const fill = part.fill || part.color || baseColor;
    const stroke = part.stroke;
    if (part.dash && part.dash.length > 0) {
      ctx.setLineDash(part.dash);
    }
    ctx.lineWidth = part.line_width ?? 1.5;

    if (part.shape === "circle") {
      const r = Math.max(1.5, (part.r ?? 0.35) * unitPx);
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      if (part.fill !== "none") {
        ctx.fillStyle = fill;
        ctx.fill();
      }
      if (stroke) {
        ctx.strokeStyle = stroke;
        ctx.stroke();
      }
    } else if (part.shape === "ellipse") {
      const rx = Math.max(1.5, (part.rx ?? 0.4) * unitPx);
      const ry = Math.max(1.5, (part.ry ?? 0.25) * unitPx);
      ctx.beginPath();
      ctx.ellipse(x, y, rx, ry, 0, 0, Math.PI * 2);
      ctx.fillStyle = fill;
      ctx.fill();
      if (stroke) {
        ctx.strokeStyle = stroke;
        ctx.stroke();
      }
    } else if (part.shape === "rect") {
      const w = (part.w ?? 0.6) * unitPx;
      const h = (part.h ?? 0.6) * unitPx;
      ctx.fillStyle = fill;
      ctx.fillRect(x - w / 2, y - h / 2, w, h);
      if (stroke) {
        ctx.strokeStyle = stroke;
        ctx.strokeRect(x - w / 2, y - h / 2, w, h);
      }
    } else if (part.shape === "ring") {
      const r = Math.max(2, (part.r ?? 0.45) * unitPx);
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.strokeStyle = stroke || fill;
      ctx.stroke();
    } else if (part.shape === "arc") {
      const r = Math.max(2, (part.r ?? 0.45) * unitPx);
      ctx.beginPath();
      ctx.arc(x, y, r, part.start_angle ?? 0, part.end_angle ?? Math.PI);
      if (part.fill) {
        ctx.fillStyle = fill;
        ctx.fill();
      }
      ctx.strokeStyle = stroke || fill;
      ctx.stroke();
    } else if ((part.shape === "polygon" || part.shape === "polyline") && Array.isArray(part.points) && part.points.length >= 2) {
      ctx.beginPath();
      part.points.forEach((pt, idx) => {
        const px = (Number(pt[0]) || 0) * unitPx;
        const py = (Number(pt[1]) || 0) * unitPx;
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      if (part.shape === "polygon") {
        ctx.closePath();
        ctx.fillStyle = fill;
        ctx.fill();
      }
      if (stroke || part.shape === "polyline") {
        ctx.strokeStyle = stroke || fill;
        ctx.stroke();
      }
    } else if (part.shape === "star") {
      const outer = Math.max(3, (part.r ?? 0.45) * unitPx);
      const inner = outer * 0.45;
      ctx.beginPath();
      for (let i = 0; i < 10; i += 1) {
        const r = i % 2 === 0 ? outer : inner;
        const a = (i * Math.PI) / 5 - Math.PI / 2;
        const px = x + Math.cos(a) * r;
        const py = y + Math.sin(a) * r;
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
      if (stroke) {
        ctx.strokeStyle = stroke;
        ctx.stroke();
      }
    } else if (part.shape === "text" && part.text) {
      ctx.fillStyle = fill;
      ctx.font = `${Math.max(8, Math.round(part.font_size ?? 10))}px ui-monospace, monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(part.text, x, y);
    }
    ctx.restore();
  }
  ctx.restore();
}

function renderKindSilhouette(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  radius: number,
  kind: string,
  color: string,
  heading = 0
): void {
  const k = kind.toLowerCase();
  ctx.save();
  ctx.translate(x, y);
  if (heading) ctx.rotate(heading);
  ctx.fillStyle = color;

  if (/(bird|jet|drone|ship|rocket|arrow|rover|vehicle|creature)/.test(k)) {
    ctx.beginPath();
    ctx.moveTo(0, -radius * 1.15);
    ctx.lineTo(radius * 0.85, radius * 0.85);
    ctx.lineTo(0, radius * 0.4);
    ctx.lineTo(-radius * 0.85, radius * 0.85);
    ctx.closePath();
    ctx.fill();
  } else if (/(predator|crystal|beacon|atom|virus|diamond)/.test(k)) {
    ctx.beginPath();
    ctx.moveTo(0, -radius * 1.1);
    ctx.lineTo(radius * 0.9, 0);
    ctx.lineTo(0, radius * 1.1);
    ctx.lineTo(-radius * 0.9, 0);
    ctx.closePath();
    ctx.fill();
  } else if (/(star|queen|leader|king|hero)/.test(k)) {
    ctx.beginPath();
    for (let i = 0; i < 10; i += 1) {
      const r = i % 2 === 0 ? radius * 1.15 : radius * 0.5;
      const a = (i * Math.PI) / 5 - Math.PI / 2;
      if (i === 0) ctx.moveTo(Math.cos(a) * r, Math.sin(a) * r);
      else ctx.lineTo(Math.cos(a) * r, Math.sin(a) * r);
    }
    ctx.closePath();
    ctx.fill();
  } else if (/(house|building|tower|fort|castle|base|wall|box)/.test(k)) {
    ctx.fillRect(-radius * 0.85, -radius * 0.85, radius * 1.7, radius * 1.7);
  } else {
    ctx.beginPath();
    ctx.arc(0, 0, radius, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

export function resolveEntitySpriteUrl(ent: {
  sprite_url?: string;
  texture_url?: string;
  asset?: string;
}): string | null {
  const raw = ent.sprite_url || ent.texture_url || ent.asset || "";
  if (!raw || /\.(glb|gltf|obj|stl|mtl)$/i.test(raw)) return null;
  return raw;
}

export function Simulation2DCanvas({
  themeMode,
  env,
  entities,
  interactions,
  fieldGrid = null,
  frameDraw2D = [],
  arenaRx,
  arenaRz,
  playing,
  showLabels = true,
  selectedEntityId = null,
  sandboxTool = "inspect",
  onSelectEntity,
  onCanvasClickWorld,
}: Simulation2DCanvasProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);
  const dragOriginRef = useRef<{ x: number; y: number; panX: number; panY: number; moved: boolean }>({
    x: 0,
    y: 0,
    panX: 0,
    panY: 0,
    moved: false,
  });
  const [imgVersion, setImgVersion] = useState(0);

  const combinedDraw2D = useMemo(
    () => (frameDraw2D && frameDraw2D.length > 0 ? frameDraw2D : env?.draw_2d ?? []),
    [frameDraw2D, env?.draw_2d]
  );

  const entityById = useMemo(
    () => new Map(entities.map((e) => [e.id, e])),
    [entities]
  );

  useEffect(() => {
    const canvas = canvasRef.current;
    const parent = containerRef.current;
    if (!canvas || !parent) return;

    const renderFrame = () => {
      const rect = parent.getBoundingClientRect();
      const width = Math.max(240, rect.width);
      const height = Math.max(180, rect.height);
      const dpr = window.devicePixelRatio || 1;
      if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);
      }
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      ctx.save();
      ctx.scale(dpr, dpr);

      const isLight = themeMode === "light";
      ctx.fillStyle = env?.background || (isLight ? "#f4efe6" : "#0b1118");
      ctx.fillRect(0, 0, width, height);

      const spanX = Math.max(2, arenaRx * 2.35);
      const spanZ = Math.max(2, arenaRz * 2.35);
      const pxPerUnit = Math.min(width / spanX, height / spanZ) * zoom;
      const cx = width / 2 + pan.x;
      const cy = height / 2 + pan.y;

      const toPx = (wx: number, wz: number): [number, number] => [
        cx + wx * pxPerUnit,
        cy + wz * pxPerUnit,
      ];

      // Custom authored surface color grid backdrop if present
      if (env?.surface_grid && env.surface_grid.length > 0) {
        const sRows = env.surface_grid.length;
        const sCols = env.surface_grid[0]?.length || 1;
        const cellW = (arenaRx * 2 * pxPerUnit) / sCols;
        const cellH = (arenaRz * 2 * pxPerUnit) / sRows;
        const startX = cx - arenaRx * pxPerUnit;
        const startY = cy - arenaRz * pxPerUnit;
        ctx.save();
        ctx.globalAlpha = 0.42;
        for (let r = 0; r < sRows; r++) {
          for (let c = 0; c < sCols; c++) {
            const cellColor = env.surface_grid[r]?.[c];
            if (!cellColor) continue;
            ctx.fillStyle = cellColor;
            ctx.fillRect(startX + c * cellW, startY + r * cellH, cellW + 0.6, cellH + 0.6);
          }
        }
        ctx.restore();
      }

      // Scalar field heatmap backdrop if present
      if (fieldGrid && fieldGrid.length > 0) {
        const rows = fieldGrid.length;
        const cols = fieldGrid[0]?.length || 1;
        const cellW = (arenaRx * 2 * pxPerUnit) / cols;
        const cellH = (arenaRz * 2 * pxPerUnit) / rows;
        const startX = cx - arenaRx * pxPerUnit;
        const startY = cy - arenaRz * pxPerUnit;
        for (let r = 0; r < rows; r++) {
          for (let c = 0; c < cols; c++) {
            const val = Math.max(0, Math.min(1, Number(fieldGrid[r]?.[c] ?? 0)));
            ctx.fillStyle = `rgba(46, 196, 182, ${(val * 0.28).toFixed(3)})`;
            ctx.fillRect(startX + c * cellW, startY + r * cellH, cellW + 0.5, cellH + 0.5);
          }
        }
      }

      // World boundary & reference grid
      ctx.strokeStyle = isLight ? "rgba(25,25,35,0.08)" : "rgba(148,163,184,0.09)";
      ctx.lineWidth = 1;
      const maxX = Math.ceil(arenaRx);
      const maxZ = Math.ceil(arenaRz);
      for (let gx = -maxX; gx <= maxX; gx += Math.max(1, Math.round(arenaRx / 4))) {
        const [px] = toPx(gx, 0);
        ctx.beginPath();
        ctx.moveTo(px, cy - arenaRz * pxPerUnit);
        ctx.lineTo(px, cy + arenaRz * pxPerUnit);
        ctx.stroke();
      }
      for (let gz = -maxZ; gz <= maxZ; gz += Math.max(1, Math.round(arenaRz / 4))) {
        const [, py] = toPx(0, gz);
        ctx.beginPath();
        ctx.moveTo(cx - arenaRx * pxPerUnit, py);
        ctx.lineTo(cx + arenaRx * pxPerUnit, py);
        ctx.stroke();
      }

      ctx.strokeStyle = env?.accent_color || "#2ec4b6";
      ctx.globalAlpha = 0.28;
      ctx.strokeRect(
        cx - arenaRx * pxPerUnit,
        cy - arenaRz * pxPerUnit,
        arenaRx * 2 * pxPerUnit,
        arenaRz * 2 * pxPerUnit
      );
      ctx.globalAlpha = 1;

      // Zones (circular or custom polygon borders)
      for (const z of env?.zones ?? []) {
        const zColor = z.color || "#2ec4b6";
        ctx.save();
        if (Array.isArray(z.points) && z.points.length >= 3) {
          let sumX = 0;
          let sumY = 0;
          ctx.beginPath();
          z.points.forEach((pt, idx) => {
            const [px, py] = toPx(pt[0], pt[1]);
            sumX += px;
            sumY += py;
            if (idx === 0) ctx.moveTo(px, py);
            else ctx.lineTo(px, py);
          });
          ctx.closePath();
          ctx.fillStyle = zColor;
          ctx.globalAlpha = z.fill_opacity ?? 0.14;
          ctx.fill();
          ctx.globalAlpha = 0.78;
          ctx.strokeStyle = zColor;
          ctx.lineWidth = z.border_width ?? 2;
          ctx.setLineDash(z.border_style === "dashed" ? [6, 4] : []);
          ctx.stroke();
          ctx.restore();
          if (showLabels && z.label) {
            ctx.fillStyle = isLight ? "#334155" : "#cbd5e1";
            ctx.font = "10px ui-monospace, monospace";
            ctx.fillText(z.label, sumX / z.points.length - 18, sumY / z.points.length);
          }
        } else {
          const [zx, zy] = toPx(z.x, z.z);
          const rad = Math.max(12, z.radius * pxPerUnit);
          ctx.fillStyle = zColor;
          ctx.globalAlpha = z.fill_opacity ?? 0.12;
          ctx.beginPath();
          ctx.arc(zx, zy, rad, 0, Math.PI * 2);
          ctx.fill();
          ctx.globalAlpha = 0.55;
          ctx.strokeStyle = zColor;
          ctx.lineWidth = z.border_width ?? 1.5;
          ctx.setLineDash(z.border_style === "solid" ? [] : [4, 4]);
          ctx.stroke();
          ctx.restore();
          if (showLabels && z.label) {
            ctx.fillStyle = isLight ? "#334155" : "#94a3b8";
            ctx.font = "10px ui-monospace, monospace";
            ctx.fillText(z.label, zx + 6, zy - rad + 12);
          }
        }
      }

      // Structures
      for (const st of env?.structures ?? []) {
        const visual = resolveVisualSpec(st, env?.asset_catalog);
        const [sx, sy] = toPx(st.x, st.z);
        const img = visual.spriteUrl
          ? getCachedImage(visual.spriteUrl, () => setImgVersion((v) => v + 1))
          : null;
        if (img) {
          const sz = Math.max(16, (visual.scale || 1) * pxPerUnit * 0.9);
          ctx.save();
          ctx.translate(sx, sy);
          if (st.rotation_y) ctx.rotate(st.rotation_y);
          ctx.drawImage(img, -sz / 2, -sz / 2, sz, sz);
          ctx.restore();
        } else if (visual.vector2d && visual.vector2d.length > 0) {
          renderVector2DParts(
            ctx,
            sx,
            sy,
            Math.max(10, pxPerUnit * (visual.scale || 1)),
            visual.vector2d,
            visual.color,
            st.rotation_y ?? 0
          );
        } else if (Array.isArray(st.points) && st.points.length >= 2) {
          ctx.save();
          ctx.strokeStyle = st.shape === "river" || st.shape === "stream" ? "#0ea5e9" : visual.color || "#64748b";
          ctx.lineWidth = Math.max(3, (st.width ?? 0.35) * pxPerUnit);
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          ctx.globalAlpha = st.opacity ?? 0.85;
          ctx.beginPath();
          st.points.forEach((pt, idx) => {
            const pxW = Number(pt[0]) || 0;
            const pzW = Number(pt.length >= 3 ? pt[2] : pt[1]) || 0;
            const [ppx, ppy] = toPx(pxW, pzW);
            if (idx === 0) ctx.moveTo(ppx, ppy);
            else ctx.lineTo(ppx, ppy);
          });
          ctx.stroke();
          ctx.restore();
        } else if (st.end_x != null && st.end_z != null) {
          const [ex, ey] = toPx(st.end_x, st.end_z);
          ctx.save();
          ctx.strokeStyle = st.shape === "river" ? "#0ea5e9" : visual.color || "#64748b";
          ctx.lineWidth = Math.max(3, (st.width ?? 0.35) * pxPerUnit);
          ctx.lineCap = "round";
          ctx.globalAlpha = st.opacity ?? 0.85;
          ctx.beginPath();
          ctx.moveTo(sx, sy);
          ctx.lineTo(ex, ey);
          ctx.stroke();
          ctx.restore();
        } else {
          ctx.save();
          ctx.globalAlpha = st.opacity ?? 0.8;
          renderKindSilhouette(
            ctx,
            sx,
            sy,
            Math.max(6, Math.max(st.width ?? 0.55, st.depth ?? 0.55) * pxPerUnit * 0.4),
            st.shape || "box",
            visual.color || "#64748b",
            st.rotation_y ?? 0
          );
          ctx.restore();
        }
        if (showLabels && st.label) {
          ctx.fillStyle = isLight ? "#334155" : "#cbd5e1";
          ctx.font = "9px ui-monospace, monospace";
          ctx.fillText(st.label, sx + 8, sy - 6);
        }
      }

      // Explicit Orriven / script draw_2d primitives
      for (const item of combinedDraw2D) {
        ctx.save();
        ctx.globalAlpha = item.opacity ?? 1;
        const fill = item.fill || item.color || "#2ec4b6";
        const stroke = item.stroke || item.color || "#38bdf8";
        ctx.lineWidth = item.line_width ?? 1.5;

        const [ix, iy] = toPx(item.x ?? 0, item.y ?? 0);
        if (item.type === "circle") {
          const r = Math.max(2, (item.r ?? 0.4) * pxPerUnit);
          ctx.beginPath();
          ctx.arc(ix, iy, r, 0, Math.PI * 2);
          if (item.fill || !item.stroke) {
            ctx.fillStyle = fill;
            ctx.fill();
          }
          if (item.stroke) {
            ctx.strokeStyle = stroke;
            ctx.stroke();
          }
        } else if (item.type === "rect") {
          const rw = (item.w ?? 1) * pxPerUnit;
          const rh = (item.h ?? 1) * pxPerUnit;
          ctx.fillStyle = fill;
          ctx.strokeStyle = stroke;
          ctx.fillRect(ix - rw / 2, iy - rh / 2, rw, rh);
          if (item.stroke) ctx.strokeRect(ix - rw / 2, iy - rh / 2, rw, rh);
        } else if (item.type === "ellipse") {
          ctx.beginPath();
          ctx.ellipse(
            ix,
            iy,
            Math.max(2, (item.rx ?? item.w ?? 0.8) * pxPerUnit),
            Math.max(2, (item.ry ?? item.h ?? 0.5) * pxPerUnit),
            item.rotation ?? 0,
            0,
            Math.PI * 2
          );
          ctx.fillStyle = fill;
          ctx.fill();
        } else if (item.type === "line" || item.type === "arrow") {
          const [ix2, iy2] = toPx(item.x2 ?? (item.x ?? 0) + 1, item.y2 ?? item.y ?? 0);
          ctx.strokeStyle = stroke;
          ctx.beginPath();
          ctx.moveTo(ix, iy);
          ctx.lineTo(ix2, iy2);
          ctx.stroke();
          if (item.type === "arrow") {
            const ang = Math.atan2(iy2 - iy, ix2 - ix);
            const head = 7;
            ctx.fillStyle = stroke;
            ctx.beginPath();
            ctx.moveTo(ix2, iy2);
            ctx.lineTo(ix2 - head * Math.cos(ang - 0.45), iy2 - head * Math.sin(ang - 0.45));
            ctx.lineTo(ix2 - head * Math.cos(ang + 0.45), iy2 - head * Math.sin(ang + 0.45));
            ctx.closePath();
            ctx.fill();
          }
        } else if (
          (item.type === "polyline" || item.type === "polygon" || item.type === "trail") &&
          Array.isArray(item.points) &&
          item.points.length >= 2
        ) {
          ctx.strokeStyle = stroke;
          ctx.beginPath();
          item.points.forEach((pt, idx) => {
            const [px, py] = toPx(Number(pt[0] ?? 0), Number(pt[1] ?? 0));
            if (idx === 0) ctx.moveTo(px, py);
            else ctx.lineTo(px, py);
          });
          if (item.type === "polygon") {
            ctx.closePath();
            ctx.fillStyle = fill;
            ctx.fill();
          }
          ctx.stroke();
        } else if (item.type === "arc") {
          ctx.strokeStyle = stroke;
          ctx.beginPath();
          ctx.arc(
            ix,
            iy,
            Math.max(2, (item.r ?? 1) * pxPerUnit),
            item.start_angle ?? 0,
            item.end_angle ?? Math.PI * 2
          );
          ctx.stroke();
        } else if (item.type === "heatmap" && Array.isArray(item.grid)) {
          const rows = item.grid.length;
          const cols = item.grid[0]?.length || 1;
          const cw = ((item.w ?? arenaRx * 2) * pxPerUnit) / cols;
          const ch = ((item.h ?? arenaRz * 2) * pxPerUnit) / rows;
          const ox = ix - ((item.w ?? arenaRx * 2) * pxPerUnit) / 2;
          const oy = iy - ((item.h ?? arenaRz * 2) * pxPerUnit) / 2;
          for (let r = 0; r < rows; r++) {
            for (let c = 0; c < cols; c++) {
              const v = Math.max(0, Math.min(1, Number(item.grid[r]?.[c] ?? 0)));
              ctx.fillStyle = fill;
              ctx.globalAlpha = v * (item.opacity ?? 0.6);
              ctx.fillRect(ox + c * cw, oy + r * ch, cw + 0.5, ch + 0.5);
            }
          }
        } else if (item.type === "sprite" && (item.sprite_url || item.asset)) {
          const img = getCachedImage(item.sprite_url || item.asset || "", () =>
            setImgVersion((v) => v + 1)
          );
          const sw = (item.w ?? 1.2) * pxPerUnit;
          const sh = (item.h ?? 1.2) * pxPerUnit;
          if (img) {
            ctx.drawImage(img, ix - sw / 2, iy - sh / 2, sw, sh);
          }
        } else if (item.type === "text" || item.type === "badge") {
          const labelTxt = item.text || item.label || "";
          ctx.font = `${item.font_size ?? 11}px ui-monospace, monospace`;
          if (item.type === "badge") {
            const metrics = ctx.measureText(labelTxt);
            ctx.fillStyle = fill;
            ctx.fillRect(ix - 4, iy - 12, metrics.width + 8, 16);
          }
          ctx.fillStyle = isLight ? "#0f172a" : item.color || "#e2e8f0";
          ctx.fillText(labelTxt, ix, iy);
        }
        ctx.restore();
      }

      // Interactions
      for (const inter of interactions) {
        const fromEnt = inter.from_id ? entityById.get(inter.from_id) : undefined;
        const toEnt = inter.to_id ? entityById.get(inter.to_id) : undefined;
        if (!fromEnt || !toEnt) continue;
        const [x1, y1] = toPx(fromEnt.x, fromEnt.z);
        const [x2, y2] = toPx(toEnt.x, toEnt.z);
        ctx.save();
        ctx.strokeStyle = inter.color || "#f59e0b";
        ctx.lineWidth = 1.4;
        ctx.setLineDash([4, 3]);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        ctx.restore();
      }

      // Entities + optional velocity vectors + uploaded/vector_2d/blueprint visuals
      for (const ent of entities) {
        const visual = resolveVisualSpec(ent, env?.asset_catalog);
        const [ex, ey] = toPx(ent.x, ent.z);
        const radius = Math.max(4.5, (visual.scale || 1) * 7.5);
        const vx = ent.vx ?? 0;
        const vz = ent.vz ?? 0;
        const heading =
          typeof ent.rotation_y === "number" && Number.isFinite(ent.rotation_y)
            ? ent.rotation_y
            : Math.hypot(vx, vz) > 0.08
              ? Math.atan2(vx, -vz)
              : 0;
        const img = visual.spriteUrl
          ? getCachedImage(visual.spriteUrl, () => setImgVersion((v) => v + 1))
          : null;

        if (img) {
          const sz = Math.max(18, (visual.scale || 1) * 26);
          ctx.save();
          ctx.translate(ex, ey);
          if (heading) ctx.rotate(heading);
          ctx.drawImage(img, -sz / 2, -sz / 2, sz, sz);
          ctx.restore();
        } else if (visual.vector2d && visual.vector2d.length > 0) {
          renderVector2DParts(
            ctx,
            ex,
            ey,
            Math.max(12, radius * 2.1),
            visual.vector2d,
            visual.color,
            heading
          );
        } else {
          renderKindSilhouette(
            ctx,
            ex,
            ey,
            radius,
            ent.kind,
            visual.color || "#2ec4b6",
            heading
          );
        }

        if (selectedEntityId === ent.id) {
          ctx.strokeStyle = "#e07038";
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(ex, ey, radius + 4, 0, Math.PI * 2);
          ctx.stroke();
        }

        if (Math.hypot(vx, vz) > 0.08) {
          ctx.strokeStyle = visual.color || "#38bdf8";
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.moveTo(ex, ey);
          ctx.lineTo(ex + vx * 10, ey + vz * 10);
          ctx.stroke();
        }

        if ((showLabels || selectedEntityId === ent.id) && ent.label) {
          ctx.fillStyle = isLight ? "#1e293b" : "#cbd5e1";
          ctx.font = "10px ui-monospace, monospace";
          ctx.fillText(ent.label, ex + radius + 5, ey + 3);
        }
      }

      ctx.restore();
    };

    renderFrame();
    const ro = new ResizeObserver(renderFrame);
    ro.observe(parent);
    return () => ro.disconnect();
  }, [
    themeMode,
    env,
    entities,
    interactions,
    fieldGrid,
    combinedDraw2D,
    arenaRx,
    arenaRz,
    zoom,
    pan,
    playing,
    showLabels,
    selectedEntityId,
    entityById,
    imgVersion,
  ]);

  const handleMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    setDragging(true);
    dragOriginRef.current = {
      x: e.clientX,
      y: e.clientY,
      panX: pan.x,
      panY: pan.y,
      moved: false,
    };
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (!dragging) return;
    const dx = e.clientX - dragOriginRef.current.x;
    const dy = e.clientY - dragOriginRef.current.y;
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
      dragOriginRef.current.moved = true;
      setPan({ x: dragOriginRef.current.panX + dx, y: dragOriginRef.current.panY + dy });
    }
  };

  const handleMouseUp = (e: React.MouseEvent<HTMLCanvasElement>) => {
    setDragging(false);
    if (dragOriginRef.current.moved) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const spanX = Math.max(2, arenaRx * 2.35);
    const spanZ = Math.max(2, arenaRz * 2.35);
    const pxPerUnit = Math.min(rect.width / spanX, rect.height / spanZ) * zoom;
    const wx = (e.clientX - rect.left - rect.width / 2 - pan.x) / pxPerUnit;
    const wz = (e.clientY - rect.top - rect.height / 2 - pan.y) / pxPerUnit;

    if (sandboxTool === "inspect") {
      let bestId: string | null = null;
      let bestDist = 0.9;
      for (const ent of entities) {
        const d = Math.hypot(ent.x - wx, ent.z - wz);
        if (d < bestDist) {
          bestDist = d;
          bestId = ent.id;
        }
      }
      if (bestId && onSelectEntity) {
        onSelectEntity(bestId);
        return;
      }
    }
    onCanvasClickWorld?.(wx, wz);
  };

  return (
    <div
      ref={containerRef}
      data-testid="simulation-2d-canvas"
      className="relative h-full w-full overflow-hidden"
    >
      <canvas
        ref={canvasRef}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={() => setDragging(false)}
        onWheel={(e) => {
          e.preventDefault();
          const factor = e.deltaY < 0 ? 1.12 : 0.89;
          setZoom((z) => Math.max(0.35, Math.min(4.5, Number((z * factor).toFixed(2)))));
        }}
        className="h-full w-full cursor-crosshair"
      />
      <div className="absolute right-3 bottom-3 z-10 flex items-center gap-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-panel)]/85 p-1 backdrop-blur-sm">
        <button
          type="button"
          aria-label="Zoom in 2D canvas"
          onClick={() => setZoom((z) => Math.min(4.5, Number((z * 1.2).toFixed(2))))}
          className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
        >
          <ZoomIn className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          aria-label="Zoom out 2D canvas"
          onClick={() => setZoom((z) => Math.max(0.35, Number((z * 0.83).toFixed(2))))}
          className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
        >
          <ZoomOut className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          aria-label="Reset 2D pan and zoom"
          onClick={() => {
            setZoom(1);
            setPan({ x: 0, y: 0 });
          }}
          className="rounded p-1 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
        >
          <Maximize2 className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}
