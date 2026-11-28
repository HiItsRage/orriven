import { Line, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame } from "@react-three/fiber";
import {
  useEffect,
  useMemo,
  useRef,
  type MutableRefObject,
} from "react";
import * as THREE from "three";
import type {
  AgentBlueprintItem,
  AgentGroupItem,
  AgentInstanceItem,
  CognitiveStateItem,
  EvaluationItem,
  EventItem,
  MessageItem,
  TaskNodeItem,
  ThemeMode,
} from "../types/orriven";

const STATUS_COLOR: Record<string, string> = {
  running: "#2ec4b6",
  waiting: "#f59e0b",
  idle: "#e07038",
  completed: "#34d399",
  terminated: "#6c7587",
};

const MESSAGE_COLOR: Record<string, string> = {
  handoff: "#2ec4b6",
  provide_info: "#2ec4b6",
  request_info: "#f59e0b",
  review_feedback: "#f59e0b",
  reassignment_request: "#fb7185",
  escalation: "#fb7185",
  volunteer_offer: "#34d399",
  neuro_signal: "#e07038",
  broadcast_decision: "#e07038",
};

interface CollectiveSceneProps {
  groups: AgentGroupItem[];
  instances: AgentInstanceItem[];
  nodes?: TaskNodeItem[];
  messages: MessageItem[];
  cognitions?: CognitiveStateItem[];
  blueprints?: AgentBlueprintItem[];
  events?: EventItem[];
  evaluations?: EvaluationItem[];
  selectedId: string | null;
  showLabels: boolean;
  themeMode: ThemeMode;
  onSelect: (id: string | null) => void;
}

type AgentArchetype = "forge" | "probe" | "sentinel" | "weaver";

interface LabelTarget {
  id: string;
  actorId?: string;
  yOffset?: number;
  anchorOffset?: [number, number, number];
  priority?: number;
  position: [number, number, number];
}

interface WorkspaceNode {
  path: string;
  kind: "dir" | "file";
  agentId: string;
}

interface BlackboardShard {
  key: string;
  agentId: string;
}

function resolveArchetype(category: string): AgentArchetype {
  const c = category.toLowerCase();
  if (
    c.includes("research") ||
    c.includes("analy") ||
    c.includes("explor") ||
    c.includes("search")
  ) {
    return "probe";
  }
  if (
    c.includes("qa") ||
    c.includes("test") ||
    c.includes("review") ||
    c.includes("security") ||
    c.includes("verify") ||
    c.includes("judge")
  ) {
    return "sentinel";
  }
  if (
    c.includes("web") ||
    c.includes("design") ||
    c.includes("ui") ||
    c.includes("novel") ||
    c.includes("writ") ||
    c.includes("game")
  ) {
    return "weaver";
  }
  return "forge";
}

function createGlowTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const size = 128;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  const grad = ctx.createRadialGradient(
    size / 2,
    size / 2,
    0,
    size / 2,
    size / 2,
    size / 2
  );
  grad.addColorStop(0, "rgba(255, 255, 255, 0.95)");
  grad.addColorStop(0.28, "rgba(255, 255, 255, 0.55)");
  grad.addColorStop(0.62, "rgba(255, 255, 255, 0.12)");
  grad.addColorStop(1, "rgba(255, 255, 255, 0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);

  const texture = new THREE.CanvasTexture(canvas);
  texture.needsUpdate = true;
  return texture;
}

function createStageGeometry(): THREE.BufferGeometry {
  const positions: number[] = [];
  const floorY = -0.82;

  const addCircle = (radius: number, segments: number) => {
    for (let i = 0; i < segments; i++) {
      const a0 = (i / segments) * Math.PI * 2;
      const a1 = ((i + 1) / segments) * Math.PI * 2;
      positions.push(
        Math.cos(a0) * radius,
        floorY,
        Math.sin(a0) * radius,
        Math.cos(a1) * radius,
        floorY,
        Math.sin(a1) * radius
      );
    }
  };

  addCircle(1.28, 64);
  addCircle(2.45, 96);
  addCircle(4.15, 96);

  for (let i = 0; i < 12; i++) {
    const a = (i / 12) * Math.PI * 2;
    const cos = Math.cos(a);
    const sin = Math.sin(a);
    const inner = i % 3 === 0 ? 0.95 : 2.05;
    positions.push(cos * inner, floorY, sin * inner, cos * 4.35, floorY, sin * 4.35);
  }

  for (let i = 0; i < 48; i++) {
    const a = (i / 48) * Math.PI * 2;
    const r0 = i % 4 === 0 ? 2.36 : 2.41;
    const r1 = 2.49;
    positions.push(
      Math.cos(a) * r0,
      floorY,
      Math.sin(a) * r0,
      Math.cos(a) * r1,
      floorY,
      Math.sin(a) * r1
    );
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  return geo;
}

function deriveWorkspaceActivity(events: EventItem[]): {
  nodesByAgent: Map<string, WorkspaceNode[]>;
  foldersByAgent: Map<string, string[]>;
  blackboardShards: BlackboardShard[];
} {
  const nodesByAgent = new Map<string, WorkspaceNode[]>();
  const seenPerAgent = new Map<string, Set<string>>();
  const foldersByAgent = new Map<string, string[]>();
  const blackboardShards: BlackboardShard[] = [];
  const seenKeys = new Set<string>();

  const registerNode = (agentId: string, relPath: string, kind: "dir" | "file") => {
    const cleaned = relPath.replace(/\\/g, "/").replace(/\/+$/, "").trim();
    if (!cleaned || !agentId) return;

    const seen = seenPerAgent.get(agentId) ?? new Set<string>();
    const list = nodesByAgent.get(agentId) ?? [];

    const parts = cleaned.split("/").filter(Boolean);
    if (parts.length > 1 || kind === "dir") {
      const topFolder = kind === "dir" ? cleaned : parts.slice(0, -1).join("/");
      if (topFolder && !seen.has(`dir:${topFolder}`)) {
        seen.add(`dir:${topFolder}`);
        list.push({ path: topFolder, kind: "dir", agentId });
        const fList = foldersByAgent.get(agentId) ?? [];
        if (!fList.includes(topFolder)) {
          fList.push(topFolder);
          foldersByAgent.set(agentId, fList);
        }
      }
    }

    if (kind === "file" && !seen.has(`file:${cleaned}`)) {
      seen.add(`file:${cleaned}`);
      list.push({ path: cleaned, kind: "file", agentId });
    }

    seenPerAgent.set(agentId, seen);
    nodesByAgent.set(agentId, list);
  };

  for (const ev of events) {
    if (ev.event_type === "workspace_updated") {
      const p = ev.payload ?? {};
      const rel = typeof p.path === "string" ? p.path : "";
      const kind = p.kind === "dir" ? "dir" : "file";
      registerNode(ev.source_id, rel, kind);
    } else if (ev.event_type === "log_line") {
      const folderMatch = /created folder ([^.\s]+)\.?$/i.exec(ev.summary);
      if (folderMatch) {
        registerNode(ev.source_id, folderMatch[1], "dir");
      }
      const fileMatch = /(?:wrote|edited) ([^.\s]+(?:\.[^.\s]+)?)\.?$/i.exec(ev.summary);
      if (fileMatch) {
        registerNode(ev.source_id, fileMatch[1], "file");
      }
    } else if (ev.event_type === "blackboard_updated") {
      const key =
        typeof ev.payload?.key === "string" ? ev.payload.key : ev.summary.slice(0, 24);
      if (!seenKeys.has(key)) {
        seenKeys.add(key);
        blackboardShards.push({ key, agentId: ev.source_id });
      }
    }
  }

  return { nodesByAgent, foldersByAgent, blackboardShards };
}

function LabelProjector({
  targets,
  labelRefs,
  actorLivePosRef,
}: {
  targets: LabelTarget[];
  labelRefs: MutableRefObject<Record<string, HTMLDivElement | null>>;
  actorLivePosRef: MutableRefObject<Map<string, THREE.Vector3>>;
}) {
  const vec = useMemo(() => new THREE.Vector3(), []);

  useFrame(({ camera, size }) => {

    interface PlacedLabel {
      el: HTMLDivElement;
      x: number;
      y: number;
      w: number;
      h: number;
      scale: number;
      priority: number;
    }

    const placed: PlacedLabel[] = [];
    for (const target of targets) {
      const el = labelRefs.current[target.id];
      if (!el) continue;
      const liveActor = target.actorId
        ? actorLivePosRef.current.get(target.actorId)
        : undefined;
      const [ox, oy, oz] = target.anchorOffset ?? [0, 0, 0];
      if (liveActor) {
        vec.set(liveActor.x + ox, liveActor.y + (target.yOffset ?? 0) + oy, liveActor.z + oz);
      } else {
        vec.set(target.position[0] + ox, target.position[1] + oy, target.position[2] + oz);
      }
      const dist = camera.position.distanceTo(vec);
      vec.project(camera);
      if (vec.z > 1 || vec.z < -1) {
        el.style.opacity = "0";
        continue;
      }
      const scale = Math.min(1, Math.max(0.76, 8.2 / Math.max(4.0, dist)));
      const baseW = el.offsetWidth || 108;
      const baseH = el.offsetHeight || 22;
      const w = baseW * scale;
      const h = baseH * scale;
      const rawX = (vec.x * 0.5 + 0.5) * size.width;
      const rawY = (-vec.y * 0.5 + 0.5) * size.height;
      const padX = Math.max(8, w / 2 + 6);
      const padY = Math.max(8, h / 2 + 6);
      const x = Math.min(Math.max(rawX, padX), Math.max(padX, size.width - padX));
      const y = Math.min(Math.max(rawY, padY), Math.max(padY, size.height - padY));
      placed.push({
        el,
        x,
        y,
        w,
        h,
        scale,
        priority: target.priority ?? 2,
      });
    }

    // Keep coordinator, selected nodes, and group headers anchored; gently de-overlap dense clusters.
    placed.sort((a, b) => a.priority - b.priority || a.y - b.y || a.x - b.x);
    const gapX = 6;
    const gapY = 5;
    for (let pass = 0; pass < 4; pass++) {
      for (let i = 0; i < placed.length; i++) {
        for (let j = i + 1; j < placed.length; j++) {
          const a = placed[i];
          const b = placed[j];
          const dx = b.x - a.x;
          const dy = b.y - a.y;
          const minDx = (a.w + b.w) * 0.5 + gapX;
          const minDy = (a.h + b.h) * 0.5 + gapY;
          const overlapX = minDx - Math.abs(dx);
          const overlapY = minDy - Math.abs(dy);
          if (overlapX > 0 && overlapY > 0) {
            const weightA = a.priority < b.priority ? 0.1 : 0.5;
            const weightB = 1 - weightA;
            if (overlapY <= overlapX * 1.45) {
              const signY = dy === 0 ? (j % 2 === 0 ? 1 : -1) : Math.sign(dy);
              a.y -= signY * overlapY * weightA;
              b.y += signY * overlapY * weightB;
            } else {
              const signX = dx === 0 ? (j % 2 === 0 ? 1 : -1) : Math.sign(dx);
              a.x -= signX * overlapX * weightA;
              b.x += signX * overlapX * weightB;
            }
          }
        }
      }
      for (const item of placed) {
        const padX = Math.max(8, item.w / 2 + 6);
        const padY = Math.max(8, item.h / 2 + 6);
        item.x = Math.min(Math.max(item.x, padX), Math.max(padX, size.width - padX));
        item.y = Math.min(Math.max(item.y, padY), Math.max(padY, size.height - padY));
      }
    }

    for (const item of placed) {
      item.el.style.opacity = "1";
      item.el.style.transform = `translate3d(${item.x.toFixed(1)}px, ${item.y.toFixed(1)}px, 0) translate(-50%, -50%) scale(${item.scale.toFixed(3)})`;
    }
  });

  return null;
}

function SpatialStage({
  themeMode,
  glowTexture,
}: {
  themeMode: ThemeMode;
  glowTexture: THREE.CanvasTexture | null;
}) {
  const dustRef = useRef<THREE.Points>(null);

  const stageGeo = useMemo(() => createStageGeometry(), []);
  const dustGeo = useMemo(() => {
    const count = 110;
    const pos = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) {
      const angle = i * 2.39996;
      const radius = 0.9 + Math.sqrt(i / count) * 4.6;
      pos[i * 3] = Math.cos(angle) * radius;
      pos[i * 3 + 1] = -0.55 + ((i * 37) % 100) * 0.022;
      pos[i * 3 + 2] = Math.sin(angle) * radius;
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    return g;
  }, []);

  useEffect(() => {
    return () => {
      stageGeo.dispose();
      dustGeo.dispose();
    };
  }, [stageGeo, dustGeo]);

  useFrame((_, delta) => {
    if (dustRef.current) {
      dustRef.current.rotation.y += delta * 0.03;
    }
  });

  const gridHex = themeMode === "light" ? "#b8b0a2" : "#28303e";
  const dustHex = themeMode === "light" ? "#c8561f" : "#e59a6e";

  return (
    <group>
      {glowTexture && (
        <mesh position={[0, -0.83, 0]} rotation={[-Math.PI / 2, 0, 0]} renderOrder={0}>
          <planeGeometry args={[3.2, 3.2]} />
          <meshBasicMaterial
            map={glowTexture}
            color="#e07038"
            transparent
            opacity={themeMode === "light" ? 0.12 : 0.14}
            depthWrite={false}
          />
        </mesh>
      )}

      <lineSegments geometry={stageGeo} renderOrder={2}>
        <lineBasicMaterial
          color={gridHex}
          transparent
          opacity={themeMode === "light" ? 0.55 : 0.45}
          depthWrite={false}
        />
      </lineSegments>

      <points ref={dustRef} geometry={dustGeo} renderOrder={3}>
        <pointsMaterial
          size={0.07}
          map={glowTexture ?? undefined}
          color={dustHex}
          transparent
          opacity={themeMode === "light" ? 0.35 : 0.45}
          depthWrite={false}
          blending={themeMode === "light" ? THREE.NormalBlending : THREE.AdditiveBlending}
        />
      </points>
    </group>
  );
}

function BlackboardOrbit({ shards }: { shards: BlackboardShard[] }) {
  const groupRef = useRef<THREE.Group>(null);

  useFrame((_, delta) => {
    if (groupRef.current) {
      groupRef.current.rotation.y += delta * 0.24;
    }
  });

  if (shards.length === 0) return null;

  return (
    <group ref={groupRef}>
      {shards.slice(0, 10).map((shard, idx) => {
        const angle = (idx / Math.max(1, Math.min(shards.length, 10))) * Math.PI * 2;
        const r = 1.28;
        return (
          <mesh
            key={shard.key}
            position={[Math.cos(angle) * r, -0.18 + (idx % 2) * 0.14, Math.sin(angle) * r]}
            rotation={[Math.PI / 6, angle, 0]}
          >
            <octahedronGeometry args={[0.068, 0]} />
            <meshStandardMaterial
              color="#f59e0b"
              emissive="#f59e0b"
              emissiveIntensity={0.65}
              roughness={0.25}
              metalness={0.25}
            />
          </mesh>
        );
      })}
    </group>
  );
}

function CentralCoordinator({
  selected,
  isActiveRun,
  basePosition = [0, 0.14, 0],
  actorLivePosRef,
  themeMode,
  glowTexture,
  onSelect,
}: {
  selected: boolean;
  isActiveRun: boolean;
  basePosition?: [number, number, number];
  actorLivePosRef: MutableRefObject<Map<string, THREE.Vector3>>;
  themeMode: ThemeMode;
  glowTexture: THREE.CanvasTexture | null;
  onSelect: () => void;
}) {
  const rootRef = useRef<THREE.Group>(null);
  const posRef = useRef(new THREE.Vector3(...basePosition));
  const shellRef = useRef<THREE.Group>(null);
  const outerRingRef = useRef<THREE.Mesh>(null);
  const innerRingRef = useRef<THREE.Mesh>(null);
  const crownRef = useRef<THREE.Group>(null);

  useFrame((_, delta) => {
    posRef.current.lerp(new THREE.Vector3(...basePosition), Math.min(1, delta * 6));
    if (rootRef.current) {
      rootRef.current.position.copy(posRef.current);
    }
    actorLivePosRef.current.set("orriven", posRef.current.clone());

    const speed = isActiveRun ? 1.45 : 0.7;
    if (shellRef.current) {
      shellRef.current.rotation.y += delta * 0.28 * speed;
    }
    if (outerRingRef.current) {
      outerRingRef.current.rotation.z += delta * 0.32 * speed;
    }
    if (innerRingRef.current) {
      innerRingRef.current.rotation.z -= delta * 0.48 * speed;
      innerRingRef.current.rotation.y += delta * 0.18 * speed;
    }
    if (crownRef.current) {
      crownRef.current.rotation.y -= delta * 0.42 * speed;
    }
  });

  const isLight = themeMode === "light";
  const hullColor = isLight ? "#36312d" : "#222836";
  const ringAccent = isLight ? "#c8561f" : "#e07038";
  const secondaryGlow = isLight ? "#0f9d90" : "#2ec4b6";
  const coreTint = isActiveRun ? secondaryGlow : ringAccent;

  const perchFloorOffset = -0.82 - basePosition[1];
  return (
    <group ref={rootRef} position={basePosition} scale={1.12}>
      <Line
        points={[
          [0, -0.36, 0],
          [0, perchFloorOffset, 0],
        ]}
        color={ringAccent}
        transparent
        opacity={0.34}
        lineWidth={1}
      />

      {glowTexture && !isLight && (
        <sprite scale={[2.25, 2.25, 1]} renderOrder={1}>
          <spriteMaterial
            map={glowTexture}
            color={ringAccent}
            transparent
            opacity={selected ? 0.34 : 0.24}
            blending={THREE.AdditiveBlending}
            depthWrite={false}
          />
        </sprite>
      )}

      <group
        ref={shellRef}
        onClick={(e) => {
          e.stopPropagation();
          onSelect();
        }}
      >
        <mesh>
          <icosahedronGeometry args={[0.21, 1]} />
          <meshStandardMaterial
            color={coreTint}
            emissive={coreTint}
            emissiveIntensity={selected ? 0.95 : 0.75}
            roughness={0.28}
            metalness={0.15}
          />
        </mesh>

        <mesh position={[0, 0.27, 0]}>
          <coneGeometry args={[0.25, 0.28, 4]} />
          <meshStandardMaterial
            color={hullColor}
            emissive={ringAccent}
            emissiveIntensity={selected ? 0.28 : 0.14}
            roughness={0.38}
            metalness={0.32}
          />
        </mesh>

        <mesh position={[0, -0.27, 0]} rotation={[Math.PI, 0, 0]}>
          <coneGeometry args={[0.25, 0.28, 4]} />
          <meshStandardMaterial
            color={hullColor}
            emissive={ringAccent}
            emissiveIntensity={selected ? 0.28 : 0.14}
            roughness={0.38}
            metalness={0.32}
          />
        </mesh>

        <mesh scale={1.12} renderOrder={4}>
          <octahedronGeometry args={[0.41, 0]} />
          <meshBasicMaterial
            color={ringAccent}
            wireframe
            transparent
            opacity={selected ? 0.85 : 0.45}
            depthWrite={false}
          />
        </mesh>
      </group>

      <mesh ref={outerRingRef} rotation={[0.45, 0.25, 0]}>
        <torusGeometry args={[0.78, 0.012, 8, 64]} />
        <meshStandardMaterial
          color={ringAccent}
          emissive={ringAccent}
          emissiveIntensity={0.42}
          metalness={0.3}
          roughness={0.35}
        />
      </mesh>

      <mesh ref={innerRingRef} rotation={[-0.65, 0.35, 0.2]}>
        <torusGeometry args={[0.6, 0.009, 8, 56]} />
        <meshStandardMaterial
          color={secondaryGlow}
          emissive={secondaryGlow}
          emissiveIntensity={isActiveRun ? 0.65 : 0.38}
          metalness={0.28}
          roughness={0.35}
        />
      </mesh>

      <group ref={crownRef}>
        {[0, 1, 2, 3].map((idx) => {
          const angle = (idx / 4) * Math.PI * 2;
          const color = idx % 2 === 0 ? ringAccent : secondaryGlow;
          return (
            <mesh
              key={idx}
              position={[Math.cos(angle) * 0.56, 0, Math.sin(angle) * 0.56]}
              rotation={[0, -angle, Math.PI / 4]}
            >
              <octahedronGeometry args={[0.048, 0]} />
              <meshStandardMaterial
                color={color}
                emissive={color}
                emissiveIntensity={0.55}
                metalness={0.3}
                roughness={0.3}
              />
            </mesh>
          );
        })}
      </group>
    </group>
  );
}

function GroupSanctuary({
  center,
  radius = 0.88,
  themeMode,
}: {
  center: [number, number, number];
  radius?: number;
  themeMode: ThemeMode;
}) {
  const isLight = themeMode === "light";
  const ringHex = isLight ? "#a89f91" : "#3a4354";

  return (
    <group position={[center[0], -0.81, center[2]]}>
      <mesh rotation={[-Math.PI / 2, 0, 0]} renderOrder={1}>
        <circleGeometry args={[radius, 48]} />
        <meshBasicMaterial
          color="#e07038"
          transparent
          opacity={isLight ? 0.05 : 0.045}
          depthWrite={false}
        />
      </mesh>
      <mesh position={[0, 0.005, 0]} rotation={[-Math.PI / 2, 0, 0]} renderOrder={2}>
        <ringGeometry args={[radius, radius + 0.03, 48]} />
        <meshBasicMaterial
          color={ringHex}
          side={THREE.DoubleSide}
          transparent
          opacity={0.65}
          depthWrite={false}
        />
      </mesh>
    </group>
  );
}

function AgentSculpture({
  archetype,
  hullColor,
  energyColor,
  isRunning,
  isRetired,
}: {
  archetype: AgentArchetype;
  hullColor: string;
  energyColor: string;
  isRunning: boolean;
  isRetired: boolean;
}) {
  const spinRef = useRef<THREE.Group>(null);
  const ringRef = useRef<THREE.Mesh>(null);

  useFrame((_, delta) => {
    if (isRetired) return;
    const rate = isRunning ? 1.35 : 0.45;
    if (spinRef.current) {
      spinRef.current.rotation.y += delta * rate;
    }
    if (ringRef.current) {
      ringRef.current.rotation.z -= delta * rate * 0.85;
    }
  });

  const emissiveMult = isRetired ? 0.1 : 1.0;

  if (archetype === "probe") {
    return (
      <group>
        <group ref={spinRef}>
          <mesh position={[0, 0.04, 0]} rotation={[Math.PI, 0, 0]}>
            <coneGeometry args={[0.17, 0.34, 6]} />
            <meshStandardMaterial
              color={hullColor}
              emissive={energyColor}
              emissiveIntensity={0.22 * emissiveMult}
              metalness={0.32}
              roughness={0.35}
            />
          </mesh>
          <mesh position={[0, 0.24, 0]}>
            <octahedronGeometry args={[0.075, 0]} />
            <meshStandardMaterial
              color={energyColor}
              emissive={energyColor}
              emissiveIntensity={0.8 * emissiveMult}
              roughness={0.25}
            />
          </mesh>
        </group>
        <mesh ref={ringRef} position={[0, 0.12, 0]} rotation={[Math.PI / 2 - 0.35, 0, 0]}>
          <torusGeometry args={[0.26, 0.011, 8, 36]} />
          <meshStandardMaterial
            color={energyColor}
            emissive={energyColor}
            emissiveIntensity={0.45 * emissiveMult}
            roughness={0.35}
          />
        </mesh>
      </group>
    );
  }

  if (archetype === "sentinel") {
    return (
      <group>
        <group ref={spinRef}>
          <mesh>
            <icosahedronGeometry args={[0.19, 0]} />
            <meshStandardMaterial
              color={hullColor}
              emissive={energyColor}
              emissiveIntensity={0.24 * emissiveMult}
              metalness={0.35}
              roughness={0.35}
            />
          </mesh>
          <mesh rotation={[0, 0, Math.PI / 4]}>
            <torusGeometry args={[0.27, 0.012, 8, 32]} />
            <meshStandardMaterial
              color={energyColor}
              emissive={energyColor}
              emissiveIntensity={0.55 * emissiveMult}
              roughness={0.32}
            />
          </mesh>
          <mesh rotation={[0, Math.PI / 2, -Math.PI / 4]}>
            <torusGeometry args={[0.27, 0.012, 8, 32]} />
            <meshStandardMaterial
              color={energyColor}
              emissive={energyColor}
              emissiveIntensity={0.4 * emissiveMult}
              roughness={0.32}
            />
          </mesh>
        </group>
      </group>
    );
  }

  if (archetype === "weaver") {
    return (
      <group>
        <group ref={spinRef}>
          <mesh scale={0.9}>
            <torusKnotGeometry args={[0.14, 0.04, 36, 8, 2, 3]} />
            <meshStandardMaterial
              color={hullColor}
              emissive={energyColor}
              emissiveIntensity={0.45 * emissiveMult}
              metalness={0.32}
              roughness={0.3}
            />
          </mesh>
        </group>
        <mesh ref={ringRef} rotation={[Math.PI / 2, 0.2, 0]}>
          <torusGeometry args={[0.28, 0.01, 8, 36]} />
          <meshStandardMaterial
            color={energyColor}
            emissive={energyColor}
            emissiveIntensity={0.45 * emissiveMult}
            roughness={0.35}
          />
        </mesh>
      </group>
    );
  }

  return (
    <group>
      <group ref={spinRef}>
        <mesh position={[0, 0.09, 0]}>
          <cylinderGeometry args={[0.04, 0.16, 0.18, 6]} />
          <meshStandardMaterial
            color={hullColor}
            emissive={energyColor}
            emissiveIntensity={0.22 * emissiveMult}
            metalness={0.35}
            roughness={0.35}
          />
        </mesh>
        <mesh position={[0, -0.09, 0]}>
          <cylinderGeometry args={[0.16, 0.04, 0.18, 6]} />
          <meshStandardMaterial
            color={hullColor}
            emissive={energyColor}
            emissiveIntensity={0.22 * emissiveMult}
            metalness={0.35}
            roughness={0.35}
          />
        </mesh>
        <mesh>
          <cylinderGeometry args={[0.17, 0.17, 0.045, 6]} />
          <meshStandardMaterial
            color={energyColor}
            emissive={energyColor}
            emissiveIntensity={0.75 * emissiveMult}
            roughness={0.25}
          />
        </mesh>
      </group>
      <mesh ref={ringRef} rotation={[Math.PI / 2.4, 0.25, 0]}>
        <torusGeometry args={[0.27, 0.011, 8, 36]} />
        <meshStandardMaterial
          color={energyColor}
          emissive={energyColor}
          emissiveIntensity={0.45 * emissiveMult}
          roughness={0.35}
        />
      </mesh>
    </group>
  );
}

function WorkspaceConstructs({
  agentPos,
  nodes,
  isBuilding,
  themeMode,
}: {
  agentPos: [number, number, number];
  nodes: WorkspaceNode[];
  isBuilding: boolean;
  themeMode: ThemeMode;
}) {
  if (nodes.length === 0) return null;

  const isLight = themeMode === "light";
  const dirColor = isLight ? "#c8561f" : "#e07038";
  const fileColor = isLight ? "#0f9d90" : "#2ec4b6";
  const baseFloorY = -0.8;
  const baseAngle = Math.atan2(agentPos[2], agentPos[0]);

  return (
    <group>
      {nodes.slice(0, 6).map((item, idx) => {
        const spread = baseAngle + (idx - 2.5) * 0.38;
        const dist = item.kind === "dir" ? 0.42 : 0.56;
        const bx = agentPos[0] + Math.cos(spread) * dist;
        const bz = agentPos[2] + Math.sin(spread) * dist;
        const height = item.kind === "dir" ? 0.14 : 0.09;

        return (
          <group key={`${item.kind}:${item.path}`}>
            <mesh position={[bx, baseFloorY + height / 2, bz]}>
              <boxGeometry
                args={
                  item.kind === "dir"
                    ? [0.13, height, 0.13]
                    : [0.075, height, 0.075]
                }
              />
              <meshStandardMaterial
                color={item.kind === "dir" ? dirColor : fileColor}
                emissive={item.kind === "dir" ? dirColor : fileColor}
                emissiveIntensity={0.35}
                roughness={0.35}
                metalness={0.25}
              />
            </mesh>
            {item.kind === "dir" && (
              <mesh position={[bx, baseFloorY + height / 2, bz]} renderOrder={4}>
                <boxGeometry args={[0.15, height + 0.02, 0.15]} />
                <meshBasicMaterial
                  color={dirColor}
                  wireframe
                  transparent
                  opacity={0.65}
                  depthWrite={false}
                />
              </mesh>
            )}
            {isBuilding && idx === nodes.slice(0, 6).length - 1 && (
              <Line
                points={[
                  [agentPos[0], agentPos[1] - 0.14, agentPos[2]],
                  [bx, baseFloorY + height, bz],
                ]}
                color={dirColor}
                transparent
                opacity={0.65}
                lineWidth={1.25}
              />
            )}
          </group>
        );
      })}
    </group>
  );
}

function AgentMarker({
  instance,
  position,
  index,
  actorLivePosRef,
  selected,
  standing,
  phase,
  verdict,
  themeMode,
  glowTexture,
  onSelect,
}: {
  instance: AgentInstanceItem;
  position: [number, number, number];
  index: number;
  actorLivePosRef: MutableRefObject<Map<string, THREE.Vector3>>;
  selected: boolean;
  standing: string;
  phase: string;
  verdict: string | null;
  themeMode: ThemeMode;
  glowTexture: THREE.CanvasTexture | null;
  onSelect: () => void;
}) {
  const rootRef = useRef<THREE.Group>(null);
  const posRef = useRef(new THREE.Vector3(...position));
  const floatRef = useRef<THREE.Group>(null);
  const isRetired = instance.status === "terminated" || standing === "destructed";
  const statusHex = isRetired
    ? "#6c7587"
    : STATUS_COLOR[instance.status] ?? "#e07038";
  const energyColor = selected ? "#e07038" : statusHex;
  const archetype = resolveArchetype(instance.category);
  const isRunning = instance.status === "running" && !isRetired;
  const isLight = themeMode === "light";
  const hullColor = isRetired
    ? "#4a5160"
    : isLight
      ? "#3d3833"
      : "#252b38";

  useFrame((state, delta) => {
    const t = state.clock.elapsedTime;
    posRef.current.lerp(new THREE.Vector3(...position), Math.min(1, delta * 6));

    if (rootRef.current) {
      rootRef.current.position.copy(posRef.current);
    }
    actorLivePosRef.current.set(instance.instance_id, posRef.current.clone());

    if (floatRef.current) {
      floatRef.current.position.y = isRetired
        ? -0.35
        : Math.sin(t * 2.2 + index * 1.3) * 0.04;
    }
  });

  const floorOffset = -0.82 - position[1];
  const isEliteOrProven = standing === "elite" || standing === "proven";
  const isProbation = standing === "probation";
  const isAppraising = phase === "appraise" || phase === "reflect";
  const padColor =
    verdict === "accept"
      ? "#34d399"
      : isProbation || verdict === "reject"
        ? "#f59e0b"
        : energyColor;

  return (
    <group ref={rootRef} position={position}>
      <Line
        points={[
          [0, isRetired ? -0.52 : -0.22, 0],
          [0, floorOffset, 0],
        ]}
        color={padColor}
        transparent
        opacity={isRetired ? 0.15 : 0.34}
        lineWidth={1}
      />
      <mesh
        position={[0, floorOffset + 0.01, 0]}
        rotation={[-Math.PI / 2, 0, 0]}
        renderOrder={2}
      >
        <ringGeometry args={[0.17, 0.21, 28]} />
        <meshBasicMaterial
          color={padColor}
          side={THREE.DoubleSide}
          transparent
          opacity={selected ? 0.92 : isProbation ? 0.85 : 0.55}
          depthWrite={false}
        />
      </mesh>

      <group
        ref={floatRef}
        onClick={(e) => {
          e.stopPropagation();
          onSelect();
        }}
      >
        {glowTexture && !isLight && !isRetired && (
          <sprite scale={[0.98, 0.98, 1]} renderOrder={1}>
            <spriteMaterial
              map={glowTexture}
              color={energyColor}
              transparent
              opacity={selected ? 0.36 : isRunning ? 0.26 : 0.16}
              blending={THREE.AdditiveBlending}
              depthWrite={false}
            />
          </sprite>
        )}

        <AgentSculpture
          archetype={archetype}
          hullColor={hullColor}
          energyColor={energyColor}
          isRunning={isRunning}
          isRetired={isRetired}
        />

        {isEliteOrProven && !isRetired && (
          <mesh position={[0, 0.35, 0]} rotation={[Math.PI / 2, 0, 0]}>
            <torusGeometry args={[0.14, 0.012, 8, 28]} />
            <meshStandardMaterial
              color="#f59e0b"
              emissive="#f59e0b"
              emissiveIntensity={0.6}
              roughness={0.25}
            />
          </mesh>
        )}

        {isAppraising && !isRetired && (
          <mesh position={[0, -0.26, 0]} rotation={[Math.PI / 2, 0, 0]}>
            <torusGeometry args={[0.24, 0.008, 6, 28]} />
            <meshStandardMaterial
              color="#f59e0b"
              emissive="#f59e0b"
              emissiveIntensity={0.5}
            />
          </mesh>
        )}
      </group>
    </group>
  );
}

function IdleRelayNodes({ themeMode }: { themeMode: ThemeMode }) {
  const isLight = themeMode === "light";
  const nodeColor = isLight ? "#8d8477" : "#495466";
  const arcColor = isLight ? "#c6beb0" : "#272f3d";

  return (
    <group>
      {[0, 1, 2, 3].map((idx) => {
        const a = (idx / 4) * Math.PI * 2 + Math.PI / 4;
        const pos: [number, number, number] = [
          Math.cos(a) * 2.45,
          -0.25,
          Math.sin(a) * 2.45,
        ];
        return (
          <group key={idx}>
            <group position={pos}>
              <mesh>
                <octahedronGeometry args={[0.085, 0]} />
                <meshStandardMaterial
                  color={nodeColor}
                  emissive="#e07038"
                  emissiveIntensity={0.22}
                  metalness={0.3}
                  roughness={0.4}
                />
              </mesh>
              <mesh position={[0, -0.56, 0]} rotation={[-Math.PI / 2, 0, 0]} renderOrder={2}>
                <ringGeometry args={[0.12, 0.145, 24]} />
                <meshBasicMaterial
                  color={nodeColor}
                  side={THREE.DoubleSide}
                  transparent
                  opacity={0.45}
                  depthWrite={false}
                />
              </mesh>
            </group>
            <Line
              points={[
                [0, 0.14, 0],
                [pos[0] * 0.5, 0.36, pos[2] * 0.5],
                pos,
              ]}
              color={arcColor}
              transparent
              opacity={0.45}
              lineWidth={1}
            />
          </group>
        );
      })}
    </group>
  );
}

function CommunicationPath({
  from,
  to,
  active,
  arcColor,
  idleColor,
  glowTexture,
}: {
  from: [number, number, number];
  to: [number, number, number];
  active: boolean;
  arcColor?: string;
  idleColor: string;
  glowTexture: THREE.CanvasTexture | null;
}) {
  const pulseRef = useRef<THREE.Mesh>(null);
  const spriteRef = useRef<THREE.Sprite>(null);
  const resolvedColor = arcColor ?? "#e07038";

  const { curve, points } = useMemo(() => {
    const start = new THREE.Vector3(...from);
    const end = new THREE.Vector3(...to);
    const mid = start.clone().lerp(end, 0.5);
    mid.y += 0.72;
    const c = new THREE.QuadraticBezierCurve3(start, mid, end);
    return { curve: c, points: c.getPoints(28) };
  }, [from, to]);

  useFrame((state) => {
    if (!active) return;
    const t = (state.clock.elapsedTime * 0.48) % 1;
    const pt = curve.getPointAt(t);
    if (pulseRef.current) pulseRef.current.position.copy(pt);
    if (spriteRef.current) spriteRef.current.position.copy(pt);
  });

  return (
    <group>
      <Line
        points={points}
        color={active ? resolvedColor : idleColor}
        lineWidth={active ? 1.75 : 1}
        transparent
        opacity={active ? 0.85 : 0.4}
      />
      {active && (
        <>
          <mesh ref={pulseRef}>
            <sphereGeometry args={[0.052, 10, 10]} />
            <meshBasicMaterial color="#fff3e0" />
          </mesh>
          {glowTexture && (
            <sprite ref={spriteRef} scale={[0.34, 0.34, 1]} renderOrder={5}>
              <spriteMaterial
                map={glowTexture}
                color={resolvedColor}
                transparent
                opacity={0.75}
                blending={THREE.AdditiveBlending}
                depthWrite={false}
              />
            </sprite>
          )}
        </>
      )}
    </group>
  );
}

function QueuedNodeBeacon({
  node,
  position,
  index,
  glowTexture,
  isLight,
}: {
  node: TaskNodeItem;
  position: [number, number, number];
  index: number;
  glowTexture: THREE.CanvasTexture | null;
  isLight: boolean;
}) {
  const spinRef = useRef<THREE.Mesh>(null);
  const failed = node.status === "failed";
  const waking = node.status === "running" || node.status === "ready";
  const colorHex = failed ? "#fb7185" : waking ? "#2ec4b6" : "#f59e0b";

  useFrame((state, delta) => {
    if (!spinRef.current) return;
    spinRef.current.rotation.y += delta * (waking ? 1.5 : 0.45);
    spinRef.current.position.y = Math.sin(state.clock.elapsedTime * 2.0 + index) * 0.035;
  });

  return (
    <group position={position}>
      <Line
        points={[
          [0, -0.18, 0],
          [0, -0.82 - position[1], 0],
        ]}
        color={colorHex}
        transparent
        opacity={0.28}
        lineWidth={1}
      />
      <mesh
        position={[0, -0.81 - position[1], 0]}
        rotation={[-Math.PI / 2, 0, 0]}
        renderOrder={2}
      >
        <ringGeometry args={[0.11, 0.14, 24]} />
        <meshBasicMaterial
          color={colorHex}
          side={THREE.DoubleSide}
          transparent
          opacity={waking ? 0.65 : 0.38}
          depthWrite={false}
        />
      </mesh>
      <mesh ref={spinRef}>
        <octahedronGeometry args={[0.13, 0]} />
        <meshStandardMaterial
          color={colorHex}
          emissive={colorHex}
          emissiveIntensity={waking ? 0.65 : 0.25}
          transparent
          opacity={waking ? 0.85 : 0.6}
          wireframe={!waking}
        />
      </mesh>
      {glowTexture && !isLight && waking && (
        <sprite scale={[0.62, 0.62, 1]} renderOrder={1}>
          <spriteMaterial
            map={glowTexture}
            color={colorHex}
            transparent
            opacity={0.22}
            blending={THREE.AdditiveBlending}
            depthWrite={false}
          />
        </sprite>
      )}
    </group>
  );
}

export function CollectiveScene({
  groups,
  instances,
  nodes = [],
  messages,
  cognitions = [],
  blueprints = [],
  events = [],
  evaluations = [],
  selectedId,
  showLabels,
  themeMode,
  onSelect,
}: CollectiveSceneProps) {
  const bgHex = themeMode === "light" ? "#f3f0e9" : "#0b0d11";
  const lineHex = themeMode === "light" ? "#d5cec0" : "#262d3b";

  const labelRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const actorLivePosRef = useRef<Map<string, THREE.Vector3>>(new Map());

  const glowTexture = useMemo(() => createGlowTexture(), []);
  useEffect(() => {
    return () => {
      glowTexture?.dispose();
    };
  }, [glowTexture]);

  const cognitionMap = useMemo(
    () => new Map(cognitions.map((c) => [c.instance_id, c])),
    [cognitions]
  );
  const blueprintMap = useMemo(
    () => new Map(blueprints.map((b) => [b.blueprint_id, b])),
    [blueprints]
  );
  const verdictMap = useMemo(() => {
    const map = new Map<string, EvaluationItem>();
    for (const ev of evaluations) {
      map.set(ev.agent_instance_id, ev);
    }
    return map;
  }, [evaluations]);

  const { nodesByAgent, foldersByAgent, blackboardShards } = useMemo(
    () => deriveWorkspaceActivity(events),
    [events]
  );

  const { positioned, groupCenters, clusterLinks, pendingBeacons, labelOffsets } = useMemo(() => {
    const map = new Map<string, [number, number, number]>();
    const offsetMap = new Map<string, [number, number, number]>();
    map.set("orriven", [0, 0.14, 0]);

    const centers: {
      group: AgentGroupItem;
      pos: [number, number, number];
      radius: number;
      memberCount: number;
    }[] = [];
    const peerLinks: { id: string; a: [number, number, number]; b: [number, number, number] }[] =
      [];
    const beacons: { node: TaskNodeItem; pos: [number, number, number] }[] = [];
    const instanceIds = new Set(instances.map((i) => i.instance_id));

    const clusterMemberRadius = (count: number): number => {
      if (count <= 1) return 0;
      if (count === 2) return 0.76;
      return Math.min(1.65, 0.72 + (count - 1) * 0.18);
    };

    if (groups.length > 0) {
      const maxSubR = groups.reduce((acc, grp) => {
        const count = instances.filter((i) => i.group_id === grp.group_id).length;
        return Math.max(acc, clusterMemberRadius(count));
      }, 0);
      const orbitR = Math.max(2.65, 2.3 + maxSubR * 0.82 + Math.max(0, groups.length - 3) * 0.25);
      groups.forEach((grp, gIdx) => {
        const gAngle = (gIdx / groups.length) * Math.PI * 2;
        const cx = Math.cos(gAngle) * orbitR;
        const cz = Math.sin(gAngle) * orbitR;
        const members = instances.filter((i) => i.group_id === grp.group_id);
        const subR = clusterMemberRadius(members.length);
        centers.push({
          group: grp,
          pos: [cx, 0, cz],
          radius: Math.max(0.88, subR + 0.42),
          memberCount: members.length,
        });

        const memberPositions: [number, number, number][] = [];
        members.forEach((inst, mIdx) => {
          const mAngle = (mIdx / Math.max(1, members.length)) * Math.PI * 2 + gAngle;
          const pt: [number, number, number] = [
            cx + Math.cos(mAngle) * subR,
            0.06 + ((mIdx % 3) - 1) * 0.14,
            cz + Math.sin(mAngle) * subR,
          ];
          map.set(inst.instance_id, pt);
          memberPositions.push(pt);

          if (members.length > 1) {
            offsetMap.set(inst.instance_id, [
              Math.cos(mAngle) * 0.36,
              ((mIdx % 2) === 0 ? 0.04 : -0.14),
              Math.sin(mAngle) * 0.36,
            ]);
          } else {
            offsetMap.set(inst.instance_id, [
              Math.cos(gAngle) * 0.18,
              0,
              Math.sin(gAngle) * 0.18,
            ]);
          }
        });

        // Show waking/queued specialist beacons inside groups before instances finish spawning.
        const unspawnedNodes = nodes.filter(
          (n) =>
            n.status !== "reassigned" &&
            n.category === grp.category &&
            (!n.assigned_instance_id || !instanceIds.has(n.assigned_instance_id))
        );
        if (members.length === 0 && unspawnedNodes.length > 0) {
          const shown = unspawnedNodes.slice(0, 4);
          shown.forEach((n, nIdx) => {
            const bAngle = (nIdx / Math.max(1, shown.length)) * Math.PI * 2;
            const bSubR = shown.length === 1 ? 0 : 0.62;
            beacons.push({
              node: n,
              pos: [cx + Math.cos(bAngle) * bSubR, 0.04, cz + Math.sin(bAngle) * bSubR],
            });
          });
        }

        for (let i = 0; i < memberPositions.length; i++) {
          for (let j = i + 1; j < memberPositions.length; j++) {
            peerLinks.push({
              id: `${grp.group_id}-${i}-${j}`,
              a: memberPositions[i],
              b: memberPositions[j],
            });
          }
        }
      });
    }

    const ungrouped = instances.filter((i) => !map.has(i.instance_id));
    ungrouped.forEach((inst, idx) => {
      const a = (idx / Math.max(1, ungrouped.length)) * Math.PI * 2;
      const r = ungrouped.length > 4 ? 2.95 : 2.6;
      map.set(inst.instance_id, [Math.cos(a) * r, 0.05, Math.sin(a) * r]);
      offsetMap.set(inst.instance_id, [Math.cos(a) * 0.24, 0, Math.sin(a) * 0.24]);
    });

    return {
      positioned: map,
      groupCenters: centers,
      clusterLinks: peerLinks,
      pendingBeacons: beacons,
      labelOffsets: offsetMap,
    };
  }, [groups, instances, nodes]);

  const isActiveRun = instances.some((i) => i.status === "running");
  const orrivenBasePos: [number, number, number] = [0, 0.14, 0];

  const labelTargets = useMemo<LabelTarget[]>(() => {
    const targets: LabelTarget[] = [
      {
        id: "orriven",
        actorId: "orriven",
        yOffset: -0.92,
        priority: 0,
        position: [0, 0.14 - 0.92, 0],
      },
    ];
    for (const { group, pos } of groupCenters) {
      targets.push({ id: `grp:${group.group_id}`, priority: 1, position: [pos[0], 0.94, pos[2]] });
    }
    for (const { node, pos } of pendingBeacons) {
      targets.push({
        id: `qnode:${node.node_id}`,
        priority: 3,
        position: [pos[0], pos[1] - 0.38, pos[2]],
      });
    }
    for (const inst of instances) {
      const pos = positioned.get(inst.instance_id) ?? [2.45, 0.05, 0];
      const radial = labelOffsets.get(inst.instance_id) ?? [0, 0, 0];
      targets.push({
        id: inst.instance_id,
        actorId: inst.instance_id,
        yOffset: -0.46,
        anchorOffset: radial,
        priority: selectedId === inst.instance_id ? 0 : 2,
        position: [pos[0], pos[1] - 0.46, pos[2]],
      });
    }
    return targets;
  }, [
    groupCenters,
    instances,
    labelOffsets,
    pendingBeacons,
    positioned,
    selectedId,
  ]);

  return (
    <div className="relative h-full w-full overflow-hidden bg-[var(--bg-canvas)]">
      <Canvas
        dpr={[1, 1.5]}
        gl={{
          antialias: true,
          powerPreference: "high-performance",
          alpha: false,
          toneMapping: THREE.NoToneMapping,
        }}
        camera={{ position: [5.3, 3.7, 6.1], fov: 42 }}
        onPointerMissed={() => onSelect(null)}
      >
        <color attach="background" args={[bgHex]} />
        <fog attach="fog" args={[bgHex, 11.5, 28]} />

        <ambientLight intensity={themeMode === "light" ? 1.15 : 1.05} />
        <hemisphereLight args={["#fff0e0", "#222836", themeMode === "light" ? 0.45 : 0.75]} />
        <directionalLight position={[5, 8, 5]} intensity={0.75} color="#fff4e8" />
        <pointLight
          position={[0, 0.5, 0]}
          intensity={0.85}
          decay={1.5}
          distance={9}
          color="#e07038"
        />

        <LabelProjector
          targets={labelTargets}
          labelRefs={labelRefs}
          actorLivePosRef={actorLivePosRef}
        />

        <SpatialStage themeMode={themeMode} glowTexture={glowTexture} />

        <BlackboardOrbit shards={blackboardShards} />

        {instances.length === 0 && groups.length === 0 && (
          <IdleRelayNodes themeMode={themeMode} />
        )}

        {groupCenters.map(({ group, pos, radius }) => (
          <GroupSanctuary
            key={group.group_id}
            center={pos}
            radius={radius}
            themeMode={themeMode}
          />
        ))}

        {clusterLinks.map((link) => (
          <Line
            key={link.id}
            points={[link.a, link.b]}
            color="#2ec4b6"
            transparent
            opacity={0.35}
            lineWidth={1}
          />
        ))}

        <CentralCoordinator
          selected={selectedId === "orriven"}
          isActiveRun={isActiveRun}
          basePosition={orrivenBasePos}
          actorLivePosRef={actorLivePosRef}
          themeMode={themeMode}
          glowTexture={glowTexture}
          onSelect={() => onSelect("orriven")}
        />

        {pendingBeacons.map(({ node, pos }, idx) => (
          <QueuedNodeBeacon
            key={node.node_id}
            node={node}
            position={pos}
            index={idx}
            glowTexture={glowTexture}
            isLight={themeMode === "light"}
          />
        ))}

        {instances.map((inst, idx) => {
          const pos = positioned.get(inst.instance_id) ?? [2.45, 0.05, 0];
          const cog = cognitionMap.get(inst.instance_id);
          const bp = blueprintMap.get(inst.blueprint_id);
          const ev = verdictMap.get(inst.instance_id);
          const builtNodes = nodesByAgent.get(inst.instance_id) ?? [];
          const phase = cog?.current_phase ?? "perceive";
          const standing = bp?.lifecycle_state ?? "candidate";
          const isRunning = inst.status === "running" && standing !== "destructed";

          return (
            <group key={inst.instance_id}>
              <AgentMarker
                instance={inst}
                position={pos}
                index={idx}
                actorLivePosRef={actorLivePosRef}
                selected={selectedId === inst.instance_id}
                standing={standing}
                phase={phase}
                verdict={ev?.verdict ?? null}
                themeMode={themeMode}
                glowTexture={glowTexture}
                onSelect={() => onSelect(inst.instance_id)}
              />
              <WorkspaceConstructs
                agentPos={pos}
                nodes={builtNodes}
                isBuilding={isRunning && phase === "act"}
                themeMode={themeMode}
              />
              {isRunning && (
                <CommunicationPath
                  from={[0, 0.14, 0]}
                  to={pos}
                  active
                  arcColor="#e07038"
                  idleColor={lineHex}
                  glowTexture={glowTexture}
                />
              )}
            </group>
          );
        })}

        {messages.slice(-12).flatMap((msg, idx) => {
          const from = positioned.get(msg.sender_id);
          if (!from) return [];
          const isRecent = idx >= Math.max(0, messages.slice(-12).length - 4);
          const color = MESSAGE_COLOR[msg.kind] ?? "#2ec4b6";
          const recLower = msg.recipient_id.trim().toLowerCase();
          if (recLower === "all" || recLower === "team" || recLower === "broadcast" || recLower === "*") {
            const peerTargets = instances
              .filter((i) => i.instance_id !== msg.sender_id)
              .map((i) => ({ id: i.instance_id, pos: positioned.get(i.instance_id) }))
              .filter((p): p is { id: string; pos: [number, number, number] } => Boolean(p.pos));
            if (peerTargets.length === 0) {
              const orr = positioned.get("orriven");
              if (!orr) return [];
              peerTargets.push({ id: "orriven", pos: orr });
            }
            return peerTargets.map((target) => (
              <CommunicationPath
                key={`${msg.message_id}:${target.id}`}
                from={from}
                to={target.pos}
                active={isRecent}
                arcColor={color}
                idleColor={lineHex}
                glowTexture={glowTexture}
              />
            ));
          }
          const to = positioned.get(msg.recipient_id);
          if (!to) return [];
          return [
            <CommunicationPath
              key={msg.message_id}
              from={from}
              to={to}
              active={isRecent}
              arcColor={color}
              idleColor={lineHex}
              glowTexture={glowTexture}
            />,
          ];
        })}

        <OrbitControls
          enableDamping
          dampingFactor={0.07}
          minDistance={2.6}
          maxDistance={18.5}
          maxPolarAngle={Math.PI * 0.48}
        />
      </Canvas>

      {/* Projected Screen-Space Identity, Cognition & Status Layer */}
      <div className="pointer-events-none absolute inset-0 z-10 overflow-hidden">
        {(showLabels || selectedId === "orriven") && (
          <div
            ref={(el) => {
              labelRefs.current.orriven = el;
            }}
            style={{ opacity: 0 }}
            className="absolute left-0 top-0 flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-panel)]/85 px-2.5 py-0.5 whitespace-nowrap backdrop-blur-sm"
          >
            <span
              className="h-1.5 w-1.5 rounded-full"
              style={{
                backgroundColor: isActiveRun ? "var(--signal-teal)" : "var(--accent)",
              }}
            />
            <span className="text-[10px] font-semibold tracking-[0.08em] text-[var(--text-primary)]">
              ORRIVEN
            </span>
            {blackboardShards.length > 0 && (
              <span className="mono text-[9px] text-[var(--status-warn)]">
                · {blackboardShards.length} shared
              </span>
            )}
          </div>
        )}

        {showLabels &&
          groupCenters.map(({ group, memberCount }) => (
            <div
              key={group.group_id}
              ref={(el) => {
                labelRefs.current[`grp:${group.group_id}`] = el;
              }}
              style={{ opacity: 0 }}
              className="mono absolute left-0 top-0 flex items-center gap-1.5 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-panel)]/88 px-2 py-0.5 text-[9.5px] font-medium uppercase tracking-wider text-[var(--text-secondary)] whitespace-nowrap backdrop-blur-xs"
            >
              <span>{group.name}</span>
              <span className="text-[var(--text-muted)]">
                · {group.topology.replaceAll("_", " ")}
              </span>
              {memberCount > 0 && (
                <span className="rounded bg-[var(--bg-canvas)] px-1 text-[9px] text-[var(--signal-teal)]">
                  {memberCount}
                </span>
              )}
            </div>
          ))}

        {showLabels &&
          pendingBeacons.map(({ node }) => (
            <div
              key={node.node_id}
              ref={(el) => {
                labelRefs.current[`qnode:${node.node_id}`] = el;
              }}
              style={{ opacity: 0 }}
              className="mono absolute left-0 top-0 max-w-[165px] truncate rounded border border-[var(--border-subtle)] bg-[var(--bg-panel)]/85 px-1.5 py-0.5 text-[9.5px] text-[var(--text-secondary)] backdrop-blur-xs"
            >
              {node.status === "failed"
                ? `failed · ${node.title}`
                : node.status === "running"
                  ? `waking · ${node.title}`
                  : `queued · ${node.title}`}
            </div>
          ))}

        {instances.map((inst) => {
          const isSelected = selectedId === inst.instance_id;
          if (!showLabels && !isSelected) return null;
          const cog = cognitionMap.get(inst.instance_id);
          const bp = blueprintMap.get(inst.blueprint_id);
          const folders = foldersByAgent.get(inst.instance_id) ?? [];
          const standing = bp?.lifecycle_state ?? "candidate";
          const isRetired = inst.status === "terminated" || standing === "destructed";
          const statusHex = isRetired
            ? "#6c7587"
            : STATUS_COLOR[inst.status] ?? "#e07038";
          const showFullDetails = isSelected || instances.length <= 2;
          const compactPhase = isRetired
            ? "destroyed"
            : `${cog?.current_phase ?? inst.status}${
                cog ? ` ${Math.round(cog.epistemic_confidence * 100)}%` : ""
              }`;

          return (
            <div
              key={inst.instance_id}
              ref={(el) => {
                labelRefs.current[inst.instance_id] = el;
              }}
              style={{ opacity: 0 }}
              onClick={() => onSelect(inst.instance_id)}
              className={`group pointer-events-auto absolute left-0 top-0 flex cursor-pointer flex-col items-center gap-0.5 whitespace-nowrap ${
                isSelected ? "z-30" : "z-10 hover:z-30"
              }`}
            >
              <div
                className={`flex items-center gap-1.5 rounded-md border px-2 py-0.5 backdrop-blur-sm transition-colors ${
                  isSelected
                    ? "border-[var(--accent)] bg-[var(--bg-panel)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-panel)]/92 group-hover:border-[var(--accent-border)]"
                }`}
              >
                <span
                  className="h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{ backgroundColor: statusHex }}
                />
                <span className="text-[10.5px] font-semibold text-[var(--text-primary)]">
                  {inst.display_name}
                </span>
                <span className="mono text-[9.5px] text-[var(--text-secondary)]">
                  · {compactPhase}
                </span>
              </div>
              <div
                className={`mono items-center gap-1.5 rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/90 px-1.5 py-0.5 text-[9px] text-[var(--text-secondary)] ${
                  showFullDetails ? "flex" : "hidden group-hover:flex"
                }`}
              >
                <span className="text-[var(--text-muted)]">
                  {inst.category.replaceAll("_", " ")}
                </span>
                <span
                  className={
                    standing === "elite" || standing === "proven"
                      ? "text-[var(--status-ok)]"
                      : standing === "probation"
                        ? "text-[var(--status-warn)]"
                        : standing === "destructed"
                          ? "text-[var(--status-error)]"
                          : "text-[var(--text-muted)]"
                  }
                >
                  · {standing}
                </span>
                {folders.length > 0 && (
                  <span className="text-[var(--accent)]">
                    · {folders.slice(0, 2).join(", ")}/
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {instances.length === 0 ? (
        <div className="pointer-events-none absolute bottom-4 left-4 z-10 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-panel)]/75 px-3 py-1.5 text-[11px] text-[var(--text-secondary)] backdrop-blur-sm">
          Idle · send a task to spin up agents
        </div>
      ) : (
        <div className="pointer-events-none absolute bottom-4 left-4 z-10 flex items-center gap-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-panel)]/80 px-3 py-1 text-[10px] text-[var(--text-secondary)] backdrop-blur-sm">
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#e07038]" />
            Folders / Orriven
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#2ec4b6]" />
            Files / Handoffs
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-1.5 w-1.5 rounded-full bg-[#f59e0b]" />
            Shared Info / Elite
          </span>
        </div>
      )}
    </div>
  );
}
