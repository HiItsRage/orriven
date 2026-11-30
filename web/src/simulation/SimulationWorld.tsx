import { Line } from "@react-three/drei";
import { useFrame, type ThreeEvent } from "@react-three/fiber";
import { useEffect, useMemo, useRef, type MutableRefObject } from "react";
import * as THREE from "three";
import {
  ProceduralBlueprintMesh,
  resolveVisualSpec,
  SimulationCustomModel,
  SimulationSpriteEntity,
} from "./SimulationAssetMeshes";
import {
  buildObstacleEntities,
  createTerrainSurfaceGeometry,
  createYukaActorRig,
  isVolumetricEnvironment,
  sampleTerrainElevation,
  type YukaActorRig,
} from "./terrain";
export {
  buildObstacleEntities,
  createTerrainSurfaceGeometry,
  createYukaActorRig,
  isVolumetricEnvironment,
  sampleTerrainElevation,
  type YukaActorRig,
};
import type {
  AgentInstanceItem,
  ThemeMode,
} from "../types/orriven";
import type {
  SimAssetBlueprint,
  SimulationActorMove,
  SimulationBiome,
  SimulationEntity,
  SimulationEnvironmentSpec,
  SimulationEventLike,
  SimulationFrame,
  SimulationInteraction,
  SimulationMode,
  SimulationScale,
  SimulationStructure,
  SimulationZone,
} from "./types";

export interface SimulationMetricSeriesResult {
  ticks: string[];
  series: { name: string; data: (number | null)[] }[];
}

export function extractSimulationMetricSeries(
  events: SimulationEventLike[]
): SimulationMetricSeriesResult {
  const byTick = new Map<number, Record<string, number>>();
  const keyOrder: string[] = [];

  for (const ev of events) {
    if (
      ev.event_type !== "simulation_step" &&
      ev.event_type !== "simulation_finding"
    ) {
      continue;
    }
    const p = (ev.payload ?? {}) as Record<string, unknown>;
    const rawMetrics = p.metrics;
    if (!rawMetrics || typeof rawMetrics !== "object") continue;
    const numericEntries = Object.entries(rawMetrics as Record<string, unknown>).filter(
      ([, v]) => typeof v === "number" && Number.isFinite(v)
    ) as [string, number][];
    if (numericEntries.length === 0) continue;

    const tick = typeof p.tick === "number" ? p.tick : byTick.size + 1;
    const bucket = byTick.get(tick) ?? {};
    for (const [k, v] of numericEntries) {
      bucket[k] = v;
      if (!keyOrder.includes(k)) keyOrder.push(k);
    }
    byTick.set(tick, bucket);
  }

  const sortedTicks = Array.from(byTick.keys()).sort((a, b) => a - b);
  return {
    ticks: sortedTicks.map((t) => `T${t}`),
    series: keyOrder.slice(0, 6).map((name) => ({
      name,
      data: sortedTicks.map((t) => {
        const val = byTick.get(t)?.[name];
        return val !== undefined ? val : null;
      }),
    })),
  };
}

export interface DerivedSimulationState {
  environment: SimulationEnvironmentSpec | null;
  frames: SimulationFrame[];
  latestFieldGrid: number[][] | null;
}

export function deriveSimulationState(
  events: SimulationEventLike[]
): DerivedSimulationState {
  let environment: SimulationEnvironmentSpec | null = null;
  let frames: SimulationFrame[] = [];
  let latestFieldGrid: number[][] | null = null;

  for (const ev of events) {
    const p = ev.payload ?? {};
    if (ev.event_type === "simulation_environment") {
      if (p.reset === true) {
        frames = [];
      } else if (typeof p.forked_at_tick === "number") {
        const cutTick = Number(p.forked_at_tick);
        frames = frames.filter((f) => f.tick <= cutTick);
      }
      if (Array.isArray(p.field_grid)) {
        latestFieldGrid = p.field_grid as number[][];
      }
      const floorRadius = Number(p.floor_radius ?? 6.5);
      const biome = (p.biome as SimulationBiome) ?? "research_lab";
      const waterSurround = Boolean(p.water_surround ?? biome === "island");
      const resolvedGroundStyle = p.ground_style
        ? (p.ground_style as SimulationEnvironmentSpec["ground_style"])
        : waterSurround
          ? "ocean_island"
          : biome === "orbital_space"
            ? "space_void"
            : biome === "urban_grid"
              ? "urban_pavement"
              : biome === "research_lab" ||
                  biome === "warehouse_swarm" ||
                  biome === "cyber_network"
                ? "grid_floor"
                : "terrain";
      environment = {
        title: String(p.title ?? "Simulation Environment"),
        biome,
        description: typeof p.description === "string" ? p.description : "",
        floor_radius: floorRadius,
        scene_rx: p.scene_rx !== undefined ? Number(p.scene_rx) : floorRadius,
        scene_rz: p.scene_rz !== undefined ? Number(p.scene_rz) : floorRadius,
        width: p.width !== undefined && p.width !== null ? Number(p.width) : null,
        depth: p.depth !== undefined && p.depth !== null ? Number(p.depth) : null,
        dimensions_label:
          typeof p.dimensions_label === "string" ? p.dimensions_label : null,
        water_surround: waterSurround,
        ground_style: resolvedGroundStyle,
        terrain_shape:
          (p.terrain_shape as SimulationEnvironmentSpec["terrain_shape"]) ??
          (resolvedGroundStyle === "space_void" || resolvedGroundStyle === "quantum_field"
            ? "sphere"
            : resolvedGroundStyle === "grid_floor" ||
                resolvedGroundStyle === "urban_pavement" ||
                resolvedGroundStyle === "reaction_vessel"
              ? "rectangle"
              : "circle"),
        terrain_seed: typeof p.terrain_seed === "number" ? p.terrain_seed : undefined,
        terrain_roughness:
          typeof p.terrain_roughness === "number" ? p.terrain_roughness : undefined,
        scale: (p.scale as SimulationScale) ?? undefined,
        simulation_mode: (p.simulation_mode as SimulationMode) ?? undefined,
        active_systems: Array.isArray(p.active_systems)
          ? p.active_systems.map((s) => String(s))
          : undefined,
        laws: Array.isArray(p.laws) ? p.laws.map((l) => String(l)) : undefined,
        parameters:
          p.parameters && typeof p.parameters === "object"
            ? (p.parameters as Record<string, number>)
            : undefined,
        param_specs: Array.isArray(p.param_specs)
          ? (p.param_specs as SimulationEnvironmentSpec["param_specs"])
          : undefined,
        custom_rules: Array.isArray(p.custom_rules)
          ? (p.custom_rules as SimulationEnvironmentSpec["custom_rules"])
          : undefined,
        entity_schemas:
          p.entity_schemas && typeof p.entity_schemas === "object"
            ? (p.entity_schemas as SimulationEnvironmentSpec["entity_schemas"])
            : undefined,
        observation_lens:
          p.observation_lens && typeof p.observation_lens === "object"
            ? (p.observation_lens as SimulationEnvironmentSpec["observation_lens"])
            : undefined,
        spatial_scopes:
          p.spatial_scopes && typeof p.spatial_scopes === "object"
            ? (p.spatial_scopes as SimulationEnvironmentSpec["spatial_scopes"])
            : undefined,
        active_scope: typeof p.active_scope === "string" ? p.active_scope : undefined,
        environment_schema:
          p.environment_schema && typeof p.environment_schema === "object"
            ? (p.environment_schema as SimulationEnvironmentSpec["environment_schema"])
            : undefined,
        environment_state:
          p.environment_state && typeof p.environment_state === "object"
            ? (p.environment_state as Record<string, string | number | boolean>)
            : undefined,
        asset_catalog:
          p.asset_catalog && typeof p.asset_catalog === "object"
            ? (p.asset_catalog as SimulationEnvironmentSpec["asset_catalog"])
            : undefined,
        elevation_grid: Array.isArray(p.elevation_grid)
          ? (p.elevation_grid as number[][])
          : undefined,
        surface_grid: Array.isArray(p.surface_grid)
          ? (p.surface_grid as string[][])
          : undefined,
        terrain_palette: Array.isArray(p.terrain_palette)
          ? (p.terrain_palette as string[])
          : undefined,
        background: typeof p.background === "string" ? p.background : undefined,
        field_grid: Array.isArray(p.field_grid) ? (p.field_grid as number[][]) : undefined,
        view_mode:
          p.view_mode === "2d" || p.view_mode === "3d" || p.view_mode === "hybrid"
            ? p.view_mode
            : undefined,
        draw_2d: Array.isArray(p.draw_2d)
          ? (p.draw_2d as SimulationEnvironmentSpec["draw_2d"])
          : undefined,
        custom_hud:
          p.custom_hud && typeof p.custom_hud === "object"
            ? (p.custom_hud as SimulationEnvironmentSpec["custom_hud"])
            : undefined,
        default_actor_kind:
          typeof p.default_actor_kind === "string" ? p.default_actor_kind : undefined,
        ground_color: typeof p.ground_color === "string" ? p.ground_color : null,
        accent_color: String(p.accent_color ?? "#2ec4b6"),
        ambient_color: String(p.ambient_color ?? "#0f1722"),
        orriven_mode:
          (p.orriven_mode as "roam" | "inspect" | "orbit" | "anchor") ?? "anchor",
        zones: Array.isArray(p.zones) ? (p.zones as SimulationZone[]) : [],
        structures: Array.isArray(p.structures)
          ? (p.structures as SimulationStructure[])
          : [],
      };
    } else if (ev.event_type === "simulation_step") {
      const fGrid = Array.isArray(p.field_grid) ? (p.field_grid as number[][]) : undefined;
      if (fGrid) {
        latestFieldGrid = fGrid;
      }
      const envPatch =
        p.environment_patch && typeof p.environment_patch === "object"
          ? (p.environment_patch as Record<string, string | number | boolean>)
          : undefined;
      const envState =
        p.environment_state && typeof p.environment_state === "object"
          ? (p.environment_state as Record<string, string | number | boolean>)
          : undefined;
      const scopeEnvs =
        p.scope_environments && typeof p.scope_environments === "object"
          ? (p.scope_environments as Record<string, Record<string, string | number | boolean>>)
          : undefined;
      const stepAssetCatalog =
        p.asset_catalog && typeof p.asset_catalog === "object"
          ? (p.asset_catalog as SimulationEnvironmentSpec["asset_catalog"])
          : undefined;
      const stepStructures = Array.isArray(p.structures)
        ? (p.structures as SimulationStructure[])
        : undefined;
      const stepZones = Array.isArray(p.zones) ? (p.zones as SimulationZone[]) : undefined;
      const stepElevationGrid = Array.isArray(p.elevation_grid)
        ? (p.elevation_grid as number[][])
        : undefined;
      const stepSurfaceGrid = Array.isArray(p.surface_grid)
        ? (p.surface_grid as string[][])
        : undefined;
      const stepTerrainPalette = Array.isArray(p.terrain_palette)
        ? (p.terrain_palette as string[])
        : undefined;
      const stepCustomHud =
        p.custom_hud && typeof p.custom_hud === "object"
          ? (p.custom_hud as SimulationEnvironmentSpec["custom_hud"])
          : undefined;
      const stepSpatialScopes =
        p.spatial_scopes && typeof p.spatial_scopes === "object"
          ? (p.spatial_scopes as SimulationEnvironmentSpec["spatial_scopes"])
          : undefined;

      if (environment !== null) {
        let nextEnv: SimulationEnvironmentSpec = environment;
        if (envPatch) {
          nextEnv = {
            ...nextEnv,
            ...(envPatch as Partial<SimulationEnvironmentSpec>),
          };
        }
        if (envState) {
          nextEnv = { ...nextEnv, environment_state: envState };
        }
        if (stepAssetCatalog) {
          nextEnv = { ...nextEnv, asset_catalog: stepAssetCatalog };
        }
        if (stepStructures) {
          nextEnv = { ...nextEnv, structures: stepStructures };
        }
        if (stepZones) {
          nextEnv = { ...nextEnv, zones: stepZones };
        }
        if (stepElevationGrid) {
          nextEnv = { ...nextEnv, elevation_grid: stepElevationGrid };
        }
        if (stepSurfaceGrid) {
          nextEnv = { ...nextEnv, surface_grid: stepSurfaceGrid };
        }
        if (stepTerrainPalette) {
          nextEnv = { ...nextEnv, terrain_palette: stepTerrainPalette };
        }
        if (stepCustomHud) {
          nextEnv = { ...nextEnv, custom_hud: stepCustomHud };
        }
        if (stepSpatialScopes) {
          nextEnv = {
            ...nextEnv,
            spatial_scopes: {
              ...(nextEnv.spatial_scopes ?? {}),
              ...stepSpatialScopes,
            },
          };
        }
        if (scopeEnvs && nextEnv.spatial_scopes) {
          const prevScopes = nextEnv.spatial_scopes;
          const updatedScopes: NonNullable<SimulationEnvironmentSpec["spatial_scopes"]> = {
            ...prevScopes,
          };
          for (const [sid, senv] of Object.entries(scopeEnvs)) {
            if (updatedScopes[sid]) {
              updatedScopes[sid] = { ...updatedScopes[sid], environment: senv };
            }
          }
          nextEnv = { ...nextEnv, spatial_scopes: updatedScopes };
        }
        environment = nextEnv;
      }

      frames.push({
        tick: Number(p.tick ?? frames.length + 1),
        summary: String(p.summary ?? ev.summary),
        actor_moves: Array.isArray(p.actor_moves)
          ? (p.actor_moves as SimulationActorMove[])
          : [],
        entities: Array.isArray(p.entities)
          ? (p.entities as SimulationEntity[])
          : [],
        interactions: Array.isArray(p.interactions)
          ? (p.interactions as SimulationInteraction[])
          : [],
        metrics:
          p.metrics && typeof p.metrics === "object"
            ? (p.metrics as Record<string, string | number | boolean>)
            : {},
        field_grid: fGrid,
        draw_2d: Array.isArray(p.draw_2d)
          ? (p.draw_2d as SimulationFrame["draw_2d"])
          : undefined,
        environment_state: envState,
        environment_patch: envPatch,
        scope_environments: scopeEnvs,
        asset_catalog: stepAssetCatalog,
        structures: stepStructures,
        zones: stepZones,
        elevation_grid: stepElevationGrid,
        surface_grid: stepSurfaceGrid,
        terrain_palette: stepTerrainPalette,
        env_snapshot: environment ? { ...environment } : undefined,
      });
    }
  }

  return { environment, frames, latestFieldGrid };
}

export function isEntityVisibleInScopeAndLens(
  ent: SimulationEntity,
  env: SimulationEnvironmentSpec | null
): boolean {
  if (!env) return true;
  if (env.spatial_scopes && env.active_scope && env.spatial_scopes[env.active_scope]) {
    const activeSc = env.spatial_scopes[env.active_scope];
    if (ent.scope_id) {
      if (ent.scope_id !== env.active_scope) return false;
    } else if (activeSc.entity_kinds && activeSc.entity_kinds.length > 0) {
      const kNorm = ent.kind.trim().toLowerCase().replace(/[\s-]+/g, "_");
      const matchesKind = activeSc.entity_kinds.some(
        (ek) => ek.trim().toLowerCase().replace(/[\s-]+/g, "_") === kNorm
      );
      if (!matchesKind) return false;
    }
  }
  const visibleKinds = env.observation_lens?.visible_kinds;
  if (visibleKinds && visibleKinds.length > 0) {
    const kNorm = ent.kind.trim().toLowerCase().replace(/[\s-]+/g, "_");
    const allowed = visibleKinds.some(
      (vk) => vk.trim().toLowerCase().replace(/[\s-]+/g, "_") === kNorm
    );
    if (!allowed) return false;
  }
  return true;
}

export function resolveFrameSnapshot(
  simState: DerivedSimulationState,
  frameIdx: number,
  instances: AgentInstanceItem[] = [],
  basePositions: Map<string, [number, number, number]> = new Map()
): {
  actorTargets: Map<string, SimulationActorMove>;
  entities: SimulationEntity[];
  interactions: SimulationInteraction[];
  metrics: Record<string, string | number | boolean>;
  currentFrame: SimulationFrame | null;
  fieldGrid: number[][] | null;
  environment: SimulationEnvironmentSpec | null;
} {
  const actorTargets = new Map<string, SimulationActorMove>();
  const env = simState.environment;
  const volumetric = isVolumetricEnvironment(env);
  const defaultKind = env?.default_actor_kind ?? undefined;

  // Initialize defaults when a simulation world exists (Orriven & agents patrol zones dynamically)
  if (env && env.biome !== "sanctum") {
    const zones = env.zones;
    if (env.orriven_mode !== "anchor") {
      const oWaypoints: [number, number, number][] =
        zones.length > 0
          ? zones.map((z) => [z.x, (z.y || 0) + (volumetric ? 0.35 : 0.14), z.z])
          : [
              [0, 0.2, 0],
              [2.2, 0.2, -1.6],
              [-2.0, 0.2, 1.8],
              [1.8, 0.2, 2.0],
            ];
      actorTargets.set("orriven", {
        actor_id: "orriven",
        x: oWaypoints[0][0],
        y: oWaypoints[0][1],
        z: oWaypoints[0][2],
        behavior: env.orriven_mode === "orbit" ? "orbit" : "patrol",
        speed: 1.25,
        waypoints: oWaypoints,
      });
    }

    instances.forEach((inst, idx) => {
      const base = basePositions.get(inst.instance_id) ?? [2.45, 0.05, 0];
      const z0 = zones.length > 0 ? zones[idx % zones.length] : null;
      const z1 = zones.length > 1 ? zones[(idx + 1) % zones.length] : null;
      const yBase0 = volumetric ? z0?.y ?? base[1] : 0.08;
      const yBase1 = volumetric ? z1?.y ?? base[1] : 0.08;
      const wps: [number, number, number][] | undefined = z0
        ? z1
          ? [
              [z0.x + Math.cos(idx) * 0.45, yBase0, z0.z + Math.sin(idx) * 0.45],
              [z1.x - Math.cos(idx) * 0.45, yBase1, z1.z - Math.sin(idx) * 0.45],
            ]
          : [[z0.x, yBase0, z0.z]]
        : undefined;
      actorTargets.set(inst.instance_id, {
        actor_id: inst.instance_id,
        actor_kind: defaultKind,
        x: z0 ? z0.x : base[0],
        y: yBase0,
        z: z0 ? z0.z : base[2],
        behavior: "roam",
        speed: 0.95 + (idx % 3) * 0.14,
        waypoints: wps,
      });
    });
  }

  const clampedIdx =
    simState.frames.length > 0
      ? Math.max(0, Math.min(frameIdx, simState.frames.length - 1))
      : -1;

  for (let i = 0; i <= clampedIdx; i++) {
    const f = simState.frames[i];
    for (const mv of f.actor_moves) {
      const prev = actorTargets.get(mv.actor_id);
      actorTargets.set(mv.actor_id, {
        ...mv,
        actor_kind: mv.actor_kind ?? prev?.actor_kind ?? defaultKind,
      });
    }
  }

  const currentFrame = clampedIdx >= 0 ? simState.frames[clampedIdx] : null;
  const effectiveEnv = currentFrame?.env_snapshot ?? env;
  const rawEntities = currentFrame?.entities ?? [];
  const visibleEntities =
    effectiveEnv &&
    ((effectiveEnv.spatial_scopes && effectiveEnv.active_scope) ||
      (effectiveEnv.observation_lens?.visible_kinds?.length ?? 0) > 0)
      ? rawEntities.filter((e) => isEntityVisibleInScopeAndLens(e, effectiveEnv))
      : rawEntities;
  const visibleIds = new Set(visibleEntities.map((e) => e.id));
  const rawInteractions = currentFrame?.interactions ?? [];
  const visibleInteractions =
    visibleEntities.length === rawEntities.length
      ? rawInteractions
      : rawInteractions.filter(
          (inter) =>
            (!inter.from_id || visibleIds.has(inter.from_id)) &&
            (!inter.to_id || visibleIds.has(inter.to_id))
        );
  return {
    actorTargets,
    entities: visibleEntities,
    interactions: visibleInteractions,
    metrics: currentFrame?.metrics ?? {},
    currentFrame,
    fieldGrid: currentFrame?.field_grid ?? simState.latestFieldGrid ?? null,
    environment: effectiveEnv,
  };
}

function createSimulationGridGeometry(
  rx: number,
  rz: number,
  biome: SimulationBiome,
  waterSurround: boolean,
  terrainShape: "circle" | "rectangle" | "rounded_rect" | "sphere" = "circle"
): THREE.BufferGeometry {
  const positions: number[] = [];
  const floorY = waterSurround ? -0.785 : -0.79;
  const clipEllipse = terrainShape === "circle" || waterSurround;
  const gxLimit = waterSurround ? rx * 0.78 : rx;
  const gzLimit = waterSurround ? rz * 0.78 : rz;

  const step = biome === "urban_grid" ? 1.25 : 1.0;
  for (let d = -gzLimit; d <= gzLimit + 0.01; d += step) {
    const spanX = clipEllipse
      ? gxLimit * Math.sqrt(Math.max(0, 1 - Math.min(1, (d / Math.max(0.1, gzLimit * 1.08)) ** 2)))
      : gxLimit;
    if (spanX > 0.25) {
      positions.push(-spanX, floorY, d, spanX, floorY, d);
    }
  }
  for (let d = -gxLimit; d <= gxLimit + 0.01; d += step) {
    const spanZ = clipEllipse
      ? gzLimit * Math.sqrt(Math.max(0, 1 - Math.min(1, (d / Math.max(0.1, gxLimit * 1.08)) ** 2)))
      : gzLimit;
    if (spanZ > 0.25) {
      positions.push(d, floorY, -spanZ, d, floorY, spanZ);
    }
  }

  if (biome === "orbital_space") {
    const maxR = Math.max(rx, rz);
    for (const r of [1.8, 3.3, 4.9, maxR]) {
      const segs = 64;
      for (let i = 0; i < segs; i++) {
        const a0 = (i / segs) * Math.PI * 2;
        const a1 = ((i + 1) / segs) * Math.PI * 2;
        positions.push(
          Math.cos(a0) * r,
          floorY + 0.02,
          Math.sin(a0) * r,
          Math.cos(a1) * r,
          floorY + 0.02,
          Math.sin(a1) * r
        );
      }
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  return geo;
}

export function SimulationMorphologyMesh({
  kind,
  color,
  accentColor = "#1f2735",
  playing = true,
  scale = 1,
  isRetired = false,
}: {
  kind: string;
  color: string;
  accentColor?: string;
  playing?: boolean;
  scale?: number;
  isRetired?: boolean;
}) {
  const k = (kind || "drone").trim().toLowerCase();
  const orbitARef = useRef<THREE.Group>(null);
  const orbitBRef = useRef<THREE.Group>(null);
  const wingLRef = useRef<THREE.Mesh>(null);
  const wingRRef = useRef<THREE.Mesh>(null);
  const strideLRef = useRef<THREE.Mesh>(null);
  const strideRRef = useRef<THREE.Mesh>(null);
  const spinRef = useRef<THREE.Group>(null);

  useFrame((state, delta) => {
    const t = state.clock.elapsedTime;
    if (orbitARef.current) {
      orbitARef.current.rotation.y += delta * (playing ? 2.8 : 0.45);
      orbitARef.current.rotation.z = 0.52;
    }
    if (orbitBRef.current) {
      orbitBRef.current.rotation.x += delta * (playing ? 2.3 : 0.35);
      orbitBRef.current.rotation.y += delta * (playing ? 1.1 : 0.2);
    }
    if (wingLRef.current && wingRRef.current) {
      const flap = playing ? Math.sin(t * 7.2) * 0.48 : 0.14;
      wingLRef.current.rotation.z = flap;
      wingRRef.current.rotation.z = -flap;
    }
    if (strideLRef.current && strideRRef.current) {
      const step = playing ? Math.sin(t * 5.0) * 0.36 : 0;
      strideLRef.current.rotation.x = step;
      strideRRef.current.rotation.x = -step;
    }
    if (spinRef.current) {
      spinRef.current.rotation.y += delta * (playing ? 1.1 : 0.25);
    }
  });

  const emissiveIntensity = isRetired ? 0.08 : 0.58;

  if (["atom", "electron", "proton", "ion", "particle"].includes(k)) {
    const isTinyParticle = k === "electron" || k === "particle";
    return (
      <group scale={scale}>
        <mesh>
          <sphereGeometry args={[isTinyParticle ? 0.085 : 0.11, 16, 16]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={emissiveIntensity * 1.3}
            roughness={0.2}
          />
        </mesh>
        {!isTinyParticle && (
          <>
            <group ref={orbitARef}>
              <mesh rotation={[Math.PI / 2, 0, 0]}>
                <torusGeometry args={[0.24, 0.008, 6, 32]} />
                <meshBasicMaterial color={color} transparent opacity={0.72} />
              </mesh>
              <mesh position={[0.24, 0, 0]}>
                <sphereGeometry args={[0.026, 8, 8]} />
                <meshBasicMaterial color="#e0f2fe" />
              </mesh>
            </group>
            <group ref={orbitBRef}>
              <mesh rotation={[0, Math.PI / 2, 0.65]}>
                <torusGeometry args={[0.22, 0.007, 6, 32]} />
                <meshBasicMaterial color={accentColor} transparent opacity={0.62} />
              </mesh>
              <mesh position={[0, 0.22, 0]}>
                <sphereGeometry args={[0.024, 8, 8]} />
                <meshBasicMaterial color="#fef08a" />
              </mesh>
            </group>
          </>
        )}
      </group>
    );
  }

  if (k === "molecule" || k === "compound") {
    return (
      <group ref={spinRef} scale={scale}>
        <mesh>
          <sphereGeometry args={[0.105, 14, 14]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={emissiveIntensity}
            roughness={0.25}
          />
        </mesh>
        <mesh position={[-0.14, 0.09, 0]} rotation={[0, 0, 0.9]}>
          <cylinderGeometry args={[0.016, 0.016, 0.18, 6]} />
          <meshStandardMaterial color="#cbd5e1" roughness={0.4} />
        </mesh>
        <mesh position={[-0.19, 0.14, 0]}>
          <sphereGeometry args={[0.068, 12, 12]} />
          <meshStandardMaterial
            color={accentColor}
            emissive={color}
            emissiveIntensity={0.35}
          />
        </mesh>
        <mesh position={[0.14, 0.09, 0]} rotation={[0, 0, -0.9]}>
          <cylinderGeometry args={[0.016, 0.016, 0.18, 6]} />
          <meshStandardMaterial color="#cbd5e1" roughness={0.4} />
        </mesh>
        <mesh position={[0.19, 0.14, 0]}>
          <sphereGeometry args={[0.068, 12, 12]} />
          <meshStandardMaterial
            color={accentColor}
            emissive={color}
            emissiveIntensity={0.35}
          />
        </mesh>
      </group>
    );
  }

  if (["cell", "bacteria", "virus", "microbe"].includes(k)) {
    const spikes = k === "virus";
    return (
      <group ref={spinRef} scale={scale}>
        <mesh>
          <sphereGeometry args={[0.19, 18, 18]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={0.25}
            transparent
            opacity={0.45}
            roughness={0.2}
          />
        </mesh>
        <mesh>
          <sphereGeometry args={[0.085, 12, 12]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={emissiveIntensity * 1.15}
          />
        </mesh>
        {spikes &&
          [0, 1, 2, 3, 4, 5].map((i) => {
            const a = (i / 6) * Math.PI * 2;
            return (
              <mesh
                key={i}
                position={[Math.cos(a) * 0.21, 0, Math.sin(a) * 0.21]}
                rotation={[0, -a, Math.PI / 2]}
              >
                <cylinderGeometry args={[0.012, 0.022, 0.07, 6]} />
                <meshStandardMaterial color="#f59e0b" emissive="#f59e0b" emissiveIntensity={0.4} />
              </mesh>
            );
          })}
      </group>
    );
  }

  if (
    [
      "humanoid",
      "human",
      "person",
      "survivor",
      "villager",
      "citizen",
      "doctor",
      "patient",
      "soldier",
      "astronaut",
    ].includes(k)
  ) {
    return (
      <group scale={scale}>
        <mesh position={[0, 0.22, 0]}>
          <sphereGeometry args={[0.078, 14, 14]} />
          <meshStandardMaterial
            color={k === "astronaut" ? "#e2e8f0" : accentColor}
            emissive={color}
            emissiveIntensity={0.3}
            roughness={0.35}
          />
        </mesh>
        <mesh position={[0, 0.04, 0]}>
          <boxGeometry args={[0.15, 0.21, 0.095]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={emissiveIntensity * 0.65}
            roughness={0.4}
          />
        </mesh>
        <mesh ref={strideLRef} position={[-0.045, -0.14, 0]}>
          <boxGeometry args={[0.05, 0.17, 0.055]} />
          <meshStandardMaterial color={accentColor} roughness={0.55} />
        </mesh>
        <mesh ref={strideRRef} position={[0.045, -0.14, 0]}>
          <boxGeometry args={[0.05, 0.17, 0.055]} />
          <meshStandardMaterial color={accentColor} roughness={0.55} />
        </mesh>
        <mesh position={[-0.11, 0.05, 0]} rotation={[0, 0, 0.14]}>
          <boxGeometry args={[0.04, 0.17, 0.045]} />
          <meshStandardMaterial color={color} roughness={0.45} />
        </mesh>
        <mesh position={[0.11, 0.05, 0]} rotation={[0, 0, -0.14]}>
          <boxGeometry args={[0.04, 0.17, 0.045]} />
          <meshStandardMaterial color={color} roughness={0.45} />
        </mesh>
      </group>
    );
  }

  if (
    ["animal", "predator", "prey", "wolf", "fox", "deer", "quadruped", "creature"].includes(k)
  ) {
    return (
      <group scale={scale}>
        <mesh position={[0, 0.02, 0]}>
          <boxGeometry args={[0.14, 0.12, 0.28]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={emissiveIntensity * 0.5}
            roughness={0.55}
          />
        </mesh>
        <mesh position={[0, 0.11, 0.17]}>
          <boxGeometry args={[0.1, 0.095, 0.12]} />
          <meshStandardMaterial color={accentColor} emissive={color} emissiveIntensity={0.25} />
        </mesh>
        <mesh position={[0, 0.07, -0.17]} rotation={[0.6, 0, 0]}>
          <cylinderGeometry args={[0.015, 0.025, 0.13, 6]} />
          <meshStandardMaterial color={color} />
        </mesh>
        {[
          [-0.048, -0.1, 0.09],
          [0.048, -0.1, 0.09],
          [-0.048, -0.1, -0.09],
          [0.048, -0.1, -0.09],
        ].map(([lx, ly, lz], i) => (
          <mesh key={i} position={[lx, ly, lz]}>
            <cylinderGeometry args={[0.022, 0.018, 0.14, 6]} />
            <meshStandardMaterial color={accentColor} />
          </mesh>
        ))}
      </group>
    );
  }

  if (["bird", "avian", "dragon", "hawk"].includes(k)) {
    return (
      <group scale={scale}>
        <mesh rotation={[Math.PI / 2, 0, 0]}>
          <coneGeometry args={[0.07, 0.28, 6]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={emissiveIntensity * 0.75}
          />
        </mesh>
        <mesh ref={wingLRef} position={[-0.14, 0.03, 0]}>
          <boxGeometry args={[0.24, 0.018, 0.1]} />
          <meshStandardMaterial color={accentColor} emissive={color} emissiveIntensity={0.35} />
        </mesh>
        <mesh ref={wingRRef} position={[0.14, 0.03, 0]}>
          <boxGeometry args={[0.24, 0.018, 0.1]} />
          <meshStandardMaterial color={accentColor} emissive={color} emissiveIntensity={0.35} />
        </mesh>
      </group>
    );
  }

  if (["fish", "marine", "aquatic", "shark", "whale"].includes(k)) {
    return (
      <group scale={scale}>
        <mesh scale={[0.75, 0.9, 1.75]}>
          <sphereGeometry args={[0.1, 12, 12]} />
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={emissiveIntensity * 0.6}
          />
        </mesh>
        <mesh position={[0, 0, -0.21]} rotation={[0, Math.PI / 2, Math.PI / 4]}>
          <coneGeometry args={[0.08, 0.1, 3]} />
          <meshStandardMaterial color={accentColor} emissive={color} emissiveIntensity={0.35} />
        </mesh>
      </group>
    );
  }

  if (k === "star" || k === "sun" || k === "black_hole") {
    const isBh = k === "black_hole";
    return (
      <group ref={spinRef} scale={scale}>
        <mesh>
          <sphereGeometry args={[0.21, 20, 20]} />
          <meshStandardMaterial
            color={isBh ? "#05070b" : color}
            emissive={isBh ? "#0f172a" : color}
            emissiveIntensity={isBh ? 0.1 : 1.15}
            roughness={0.2}
          />
        </mesh>
        <mesh rotation={[Math.PI / 2.25, 0.2, 0]}>
          <torusGeometry args={[0.32, 0.025, 8, 40]} />
          <meshStandardMaterial
            color={isBh ? "#f97316" : color}
            emissive={isBh ? "#f97316" : color}
            emissiveIntensity={0.95}
          />
        </mesh>
      </group>
    );
  }

  if (["planet", "moon", "ringed_planet", "asteroid"].includes(k)) {
    return (
      <group ref={spinRef} scale={scale}>
        <mesh>
          {k === "asteroid" ? (
            <dodecahedronGeometry args={[0.14, 0]} />
          ) : (
            <sphereGeometry args={[0.17, 18, 18]} />
          )}
          <meshStandardMaterial
            color={color}
            emissive={color}
            emissiveIntensity={emissiveIntensity * 0.65}
            roughness={0.48}
          />
        </mesh>
        {k === "ringed_planet" && (
          <mesh rotation={[Math.PI / 2.6, 0.25, 0]}>
            <torusGeometry args={[0.27, 0.02, 6, 36]} />
            <meshBasicMaterial color="#e2e8f0" transparent opacity={0.75} />
          </mesh>
        )}
      </group>
    );
  }

  if (["rover", "vehicle", "truck", "car", "robot"].includes(k)) {
    return (
      <group scale={scale}>
        <mesh position={[0, 0.02, 0]}>
          <boxGeometry args={[0.22, 0.1, 0.28]} />
          <meshStandardMaterial
            color={accentColor}
            emissive={color}
            emissiveIntensity={0.35}
            metalness={0.3}
          />
        </mesh>
        <mesh position={[0, 0.12, 0.05]}>
          <cylinderGeometry args={[0.03, 0.03, 0.11, 8]} />
          <meshStandardMaterial color={color} emissive={color} emissiveIntensity={0.6} />
        </mesh>
        {[
          [-0.12, -0.05, 0.09],
          [0.12, -0.05, 0.09],
          [-0.12, -0.05, -0.09],
          [0.12, -0.05, -0.09],
        ].map(([wx, wy, wz], i) => (
          <mesh key={i} position={[wx, wy, wz]} rotation={[0, 0, Math.PI / 2]}>
            <cylinderGeometry args={[0.045, 0.045, 0.035, 10]} />
            <meshStandardMaterial color="#334155" />
          </mesh>
        ))}
      </group>
    );
  }

  if (["starship", "ship", "spacecraft", "rocket"].includes(k)) {
    return (
      <group scale={scale}>
        <mesh rotation={[Math.PI / 2, 0, 0]}>
          <coneGeometry args={[0.085, 0.34, 6]} />
          <meshStandardMaterial
            color={accentColor}
            emissive={color}
            emissiveIntensity={0.45}
            metalness={0.4}
          />
        </mesh>
        <mesh position={[0, -0.01, -0.06]}>
          <boxGeometry args={[0.32, 0.018, 0.11]} />
          <meshStandardMaterial color={color} emissive={color} emissiveIntensity={0.5} />
        </mesh>
      </group>
    );
  }

  if (["crystal", "portal", "anomaly", "artifact", "magic"].includes(k)) {
    return (
      <group ref={spinRef} scale={scale}>
        {k === "portal" ? (
          <mesh>
            <torusGeometry args={[0.2, 0.028, 8, 32]} />
            <meshStandardMaterial
              color={color}
              emissive={color}
              emissiveIntensity={1.0}
            />
          </mesh>
        ) : (
          <mesh>
            <octahedronGeometry args={[0.16, 0]} />
            <meshStandardMaterial
              color={color}
              emissive={color}
              emissiveIntensity={0.9}
              roughness={0.18}
            />
          </mesh>
        )}
      </group>
    );
  }

  return (
    <mesh scale={scale}>
      {k === "packet" || k === "drone" ? (
        <octahedronGeometry args={[0.14, 0]} />
      ) : (
        <sphereGeometry args={[0.13, 14, 14]} />
      )}
      <meshStandardMaterial
        color={color}
        emissive={color}
        emissiveIntensity={emissiveIntensity}
        roughness={0.25}
      />
    </mesh>
  );
}

function TerrainZoneOverlay({
  zone,
  env,
  isLight,
  isVolumetric,
  biomeAccent,
}: {
  zone: SimulationZone;
  env: SimulationEnvironmentSpec;
  isLight: boolean;
  isVolumetric: boolean;
  biomeAccent: string;
}) {
  const zColor = zone.color || biomeAccent;
  const centerElev = isVolumetric ? 0 : sampleTerrainElevation(env, zone.x, zone.z);
  const zoneY = isVolumetric ? zone.y || 0 : -0.79 + centerElev;
  const fillOpacity = zone.fill_opacity ?? (isLight ? 0.1 : 0.14);
  const polyPoints = Array.isArray(zone.points) && zone.points.length >= 3 ? zone.points : null;

  const { fillGeo, outlinePts, wallGeo } = useMemo(() => {
    if (!polyPoints) {
      return {
        fillGeo: null as THREE.BufferGeometry | null,
        outlinePts: null as [number, number, number][] | null,
        wallGeo: null as THREE.BufferGeometry | null,
      };
    }
    const shape = new THREE.Shape();
    shape.moveTo(polyPoints[0][0] - zone.x, -(polyPoints[0][1] - zone.z));
    for (let i = 1; i < polyPoints.length; i += 1) {
      shape.lineTo(polyPoints[i][0] - zone.x, -(polyPoints[i][1] - zone.z));
    }
    shape.closePath();

    const fg = new THREE.ShapeGeometry(shape);
    fg.rotateX(-Math.PI / 2);
    const pos = fg.attributes.position as THREE.BufferAttribute;
    for (let i = 0; i < pos.count; i += 1) {
      const wx = zone.x + pos.getX(i);
      const wz = zone.z + pos.getZ(i);
      const localElev = isVolumetric ? 0 : sampleTerrainElevation(env, wx, wz) - centerElev;
      pos.setY(i, localElev + 0.015);
    }
    pos.needsUpdate = true;
    fg.computeVertexNormals();

    const pts3d: [number, number, number][] = polyPoints.map((pt) => {
      const pElev = isVolumetric ? zone.y || 0 : -0.78 + sampleTerrainElevation(env, pt[0], pt[1]);
      return [pt[0], pElev, pt[1]];
    });
    pts3d.push(pts3d[0]);

    let wg: THREE.BufferGeometry | null = null;
    if ((zone.height ?? 0) > 0) {
      const h = zone.height ?? 0;
      const verts: number[] = [];
      for (let i = 0; i < polyPoints.length; i += 1) {
        const a = polyPoints[i];
        const b = polyPoints[(i + 1) % polyPoints.length];
        const ya = (isVolumetric ? zone.y || 0 : -0.79 + sampleTerrainElevation(env, a[0], a[1]));
        const yb = (isVolumetric ? zone.y || 0 : -0.79 + sampleTerrainElevation(env, b[0], b[1]));
        verts.push(a[0], ya, a[1], b[0], yb, b[1], b[0], yb + h, b[1]);
        verts.push(a[0], ya, a[1], b[0], yb + h, b[1], a[0], ya + h, a[1]);
      }
      wg = new THREE.BufferGeometry();
      wg.setAttribute("position", new THREE.Float32BufferAttribute(verts, 3));
      wg.computeVertexNormals();
    }
    return { fillGeo: fg, outlinePts: pts3d, wallGeo: wg };
  }, [polyPoints, zone.x, zone.y, zone.z, zone.height, env, isVolumetric, centerElev]);

  useEffect(() => {
    return () => {
      fillGeo?.dispose();
      wallGeo?.dispose();
    };
  }, [fillGeo, wallGeo]);

  if (polyPoints && fillGeo && outlinePts) {
    return (
      <group>
        <mesh position={[zone.x, zoneY, zone.z]} geometry={fillGeo} renderOrder={2}>
          <meshBasicMaterial
            color={zColor}
            transparent
            opacity={fillOpacity}
            side={THREE.DoubleSide}
            depthWrite={false}
          />
        </mesh>
        {wallGeo && (
          <mesh geometry={wallGeo} renderOrder={2}>
            <meshBasicMaterial
              color={zColor}
              transparent
              opacity={Math.min(0.42, fillOpacity + 0.08)}
              side={THREE.DoubleSide}
              depthWrite={false}
            />
          </mesh>
        )}
        <Line
          points={outlinePts}
          color={zColor}
          lineWidth={zone.border_width ?? 2}
          dashed={zone.border_style === "dashed"}
          dashSize={0.28}
          gapSize={0.16}
          transparent
          opacity={0.85}
        />
      </group>
    );
  }

  return (
    <group position={[zone.x, zoneY, zone.z]}>
      <mesh rotation={[-Math.PI / 2, 0, 0]}>
        <circleGeometry args={[zone.radius, 40]} />
        <meshBasicMaterial
          color={zColor}
          transparent
          opacity={fillOpacity}
          depthWrite={false}
        />
      </mesh>
      <mesh position={[0, 0.005, 0]} rotation={[-Math.PI / 2, 0, 0]}>
        <ringGeometry args={[zone.radius - 0.04, zone.radius, 48]} />
        <meshBasicMaterial
          color={zColor}
          side={THREE.DoubleSide}
          transparent
          opacity={0.75}
          depthWrite={false}
        />
      </mesh>
      {(zone.height ?? 0) > 0 && (
        <mesh position={[0, (zone.height ?? 0) * 0.5, 0]}>
          <cylinderGeometry args={[zone.radius, zone.radius, zone.height ?? 0.5, 40, 1, true]} />
          <meshBasicMaterial
            color={zColor}
            side={THREE.DoubleSide}
            transparent
            opacity={Math.min(0.28, fillOpacity + 0.05)}
            depthWrite={false}
          />
        </mesh>
      )}
    </group>
  );
}

function MultiPointStructureMesh({
  structure,
  env,
  hull,
  volumetric,
}: {
  structure: SimulationStructure;
  env: SimulationEnvironmentSpec | null;
  hull: string;
  volumetric: boolean;
}) {
  const pts = structure.points ?? [];
  const isWallLike = ["wall", "fence", "border", "barrier", "cliff"].includes(structure.shape);
  const isWater = structure.shape === "river" || structure.shape === "stream";
  const w = structure.width ?? (isWallLike ? 0.18 : 0.38);
  const h = structure.height ?? structure.extrude_height ?? (isWallLike ? 0.62 : 0.05);
  const color = isWater
    ? "#0ea5e9"
    : isWallLike
      ? structure.color || hull
      : structure.shape === "bridge"
        ? "#92623a"
        : structure.color || "#64748b";
  const opacity = structure.opacity ?? 1;

  return (
    <group>
      {pts.slice(0, -1).map((a, idx) => {
        const b = pts[idx + 1];
        const ax = Number(a[0]) || 0;
        const az = Number(a.length >= 3 ? a[2] : a[1]) || 0;
        const ay = Number(a.length >= 3 ? a[1] : structure.y || 0) || 0;
        const bx = Number(b[0]) || 0;
        const bz = Number(b.length >= 3 ? b[2] : b[1]) || 0;
        const by = Number(b.length >= 3 ? b[1] : structure.y || 0) || 0;
        const dx = bx - ax;
        const dz = bz - az;
        const length = Math.max(0.15, Math.hypot(dx, dz));
        const cx = (ax + bx) * 0.5;
        const cz = (az + bz) * 0.5;
        const elev = volumetric || !env ? 0 : sampleTerrainElevation(env, cx, cz);
        const midY = (volumetric ? (ay + by) * 0.5 : -0.82 + elev + (ay + by) * 0.5) + h * 0.5;
        const angle = Math.atan2(dx, dz);
        return (
          <mesh
            key={`${structure.id}_seg_${idx}`}
            position={[cx, midY, cz]}
            rotation={[0, angle, 0]}
            castShadow={isWallLike}
            receiveShadow
          >
            <boxGeometry args={[w, h, length + w * 0.35]} />
            <meshStandardMaterial
              color={color}
              emissive={isWater ? "#0284c7" : "#000000"}
              emissiveIntensity={isWater ? 0.25 : 0}
              roughness={isWater ? 0.15 : 0.85}
              opacity={opacity}
              transparent={opacity < 1}
            />
          </mesh>
        );
      })}
    </group>
  );
}

function ProceduralStructureMesh({
  structure,
  themeMode,
  volumetric = false,
  elevationY = 0,
  assetCatalog = null,
  env = null,
}: {
  structure: SimulationStructure;
  themeMode: ThemeMode;
  volumetric?: boolean;
  elevationY?: number;
  assetCatalog?: Record<string, SimAssetBlueprint> | null;
  env?: SimulationEnvironmentSpec | null;
}) {
  const ref = useRef<THREE.Group>(null);
  const visual = resolveVisualSpec(structure, assetCatalog);
  const s = visual.scale || 1;
  const isLight = themeMode === "light";
  const floorY = volumetric ? structure.y || 0 : -0.82 + (structure.y || 0) + elevationY;
  const hull = isLight ? "#3d3833" : "#1f2735";
  const accent = visual.color || "#2ec4b6";
  const hasEndpoints =
    structure.end_x !== undefined &&
    structure.end_x !== null &&
    structure.end_z !== undefined &&
    structure.end_z !== null;

  useFrame((state, delta) => {
    if (!ref.current) return;
    if (structure.animate === "spin") {
      ref.current.rotation.y += delta * 0.55;
    } else if (structure.shape === "fire") {
      ref.current.scale.y =
        s * (0.92 + Math.sin(state.clock.elapsedTime * 7.5 + structure.x) * 0.14);
    } else if (structure.animate === "hover" || structure.shape === "crystal") {
      ref.current.position.y =
        floorY + Math.sin(state.clock.elapsedTime * 1.6 + structure.x) * 0.12;
    } else if (structure.shape === "tree" || structure.shape === "palm" || structure.shape === "bush") {
      ref.current.rotation.z =
        Math.sin(state.clock.elapsedTime * 1.1 + structure.x) * 0.022;
    }
  });

  if (visual.modelUrl) {
    return (
      <group
        ref={ref}
        position={[structure.x, floorY, structure.z]}
        rotation={[0, structure.rotation_y ?? 0, 0]}
        scale={s}
      >
        <SimulationCustomModel url={visual.modelUrl} color={accent} scale={0.78} />
      </group>
    );
  }

  if (visual.spriteUrl) {
    return (
      <group
        ref={ref}
        position={[structure.x, floorY, structure.z]}
        rotation={[0, structure.rotation_y ?? 0, 0]}
        scale={s}
      >
        <SimulationSpriteEntity url={visual.spriteUrl} color={accent} scale={0.95} />
      </group>
    );
  }

  if (visual.meshParts && visual.meshParts.length > 0) {
    return (
      <group
        ref={ref}
        position={[structure.x, floorY, structure.z]}
        rotation={[0, structure.rotation_y ?? 0, 0]}
        scale={s}
      >
        <ProceduralBlueprintMesh parts={visual.meshParts} baseColor={accent} scale={1} playing />
      </group>
    );
  }

  if (Array.isArray(structure.points) && structure.points.length >= 2) {
    return (
      <MultiPointStructureMesh
        structure={structure}
        env={env}
        hull={hull}
        volumetric={volumetric}
      />
    );
  }

  // Span geometry for paths, roads, rivers, bridges, and walls
  if (
    hasEndpoints &&
    ["path", "road", "river", "bridge", "wall"].includes(structure.shape)
  ) {
    const ex = structure.end_x!;
    const ez = structure.end_z!;
    const dx = ex - structure.x;
    const dz = ez - structure.z;
    const length = Math.max(0.4, Math.hypot(dx, dz));
    const cx = (structure.x + ex) / 2;
    const cz = (structure.z + ez) / 2;
    const angle = Math.atan2(dx, dz);
    const w = structure.width ?? (structure.shape === "wall" ? 0.18 : 0.42);
    const h = structure.height ?? (structure.shape === "wall" ? 0.62 : 0.04);
    const isWall = structure.shape === "wall";
    const isWater = structure.shape === "river";
    return (
      <group position={[cx, floorY + (isWall ? h / 2 : 0.02), cz]} rotation={[0, angle, 0]}>
        <mesh>
          <boxGeometry args={[w, h, length]} />
          <meshStandardMaterial
            color={
              isWater
                ? "#0ea5e9"
                : isWall
                  ? hull
                  : structure.shape === "bridge"
                    ? "#92623a"
                    : structure.color || "#64748b"
            }
            emissive={isWater ? "#0284c7" : "#000000"}
            emissiveIntensity={isWater ? 0.25 : 0}
            roughness={isWater ? 0.15 : 0.85}
          />
        </mesh>
      </group>
    );
  }

  return (
    <group
      ref={ref}
      position={[structure.x, floorY, structure.z]}
      rotation={[0, structure.rotation_y ?? 0, 0]}
      scale={s}
    >
      {structure.shape === "tree" && (
        <group>
          <mesh position={[0, 0.25, 0]}>
            <cylinderGeometry args={[0.06, 0.09, 0.5, 8]} />
            <meshStandardMaterial color="#6b4423" roughness={0.85} />
          </mesh>
          <mesh position={[0, 0.62, 0]}>
            <coneGeometry args={[0.34, 0.52, 7]} />
            <meshStandardMaterial
              color="#15803d"
              emissive="#10b981"
              emissiveIntensity={0.14}
              roughness={0.7}
            />
          </mesh>
          <mesh position={[0, 0.9, 0]}>
            <coneGeometry args={[0.25, 0.42, 7]} />
            <meshStandardMaterial
              color="#22c55e"
              emissive="#34d399"
              emissiveIntensity={0.18}
              roughness={0.65}
            />
          </mesh>
        </group>
      )}

      {structure.shape === "palm" && (
        <group>
          <mesh position={[0.03, 0.42, 0]} rotation={[0.08, 0, -0.1]}>
            <cylinderGeometry args={[0.045, 0.08, 0.86, 8]} />
            <meshStandardMaterial color="#7c5432" roughness={0.88} />
          </mesh>
          {[0, 1, 2, 3, 4].map((idx) => {
            const ang = (idx / 5) * Math.PI * 2;
            return (
              <mesh
                key={idx}
                position={[
                  0.06 + Math.cos(ang) * 0.2,
                  0.82,
                  Math.sin(ang) * 0.2,
                ]}
                rotation={[Math.sin(ang) * 0.45, ang, Math.cos(ang) * 0.45]}
              >
                <coneGeometry args={[0.14, 0.46, 5]} />
                <meshStandardMaterial
                  color="#16a34a"
                  emissive="#22c55e"
                  emissiveIntensity={0.16}
                  roughness={0.68}
                />
              </mesh>
            );
          })}
        </group>
      )}

      {structure.shape === "bush" && (
        <group>
          <mesh position={[0, 0.14, 0]}>
            <dodecahedronGeometry args={[0.2, 0]} />
            <meshStandardMaterial color="#15803d" roughness={0.8} />
          </mesh>
          <mesh position={[0.14, 0.1, 0.08]}>
            <dodecahedronGeometry args={[0.13, 0]} />
            <meshStandardMaterial color="#22c55e" roughness={0.78} />
          </mesh>
        </group>
      )}

      {structure.shape === "shelter" && (
        <group>
          {[
            [-0.22, 0.22, -0.22],
            [0.22, 0.22, -0.22],
            [-0.22, 0.22, 0.22],
            [0.22, 0.22, 0.22],
          ].map((p, idx) => (
            <mesh key={idx} position={[p[0], p[1], p[2]]}>
              <cylinderGeometry args={[0.03, 0.035, 0.44, 6]} />
              <meshStandardMaterial color="#785334" roughness={0.85} />
            </mesh>
          ))}
          <mesh position={[0, 0.52, 0]} rotation={[0, Math.PI / 4, 0]}>
            <coneGeometry args={[0.45, 0.34, 4]} />
            <meshStandardMaterial
              color="#b47b45"
              emissive="#f59e0b"
              emissiveIntensity={0.12}
              roughness={0.78}
            />
          </mesh>
          <mesh position={[0, 0.05, 0]}>
            <boxGeometry args={[0.48, 0.08, 0.48]} />
            <meshStandardMaterial color="#59402b" roughness={0.9} />
          </mesh>
        </group>
      )}

      {structure.shape === "tent" && (
        <mesh position={[0, 0.24, 0]} rotation={[0, Math.PI / 4, 0]}>
          <coneGeometry args={[0.38, 0.48, 4]} />
          <meshStandardMaterial color={accent} roughness={0.75} />
        </mesh>
      )}

      {structure.shape === "dome" && (
        <group>
          <mesh position={[0, 0.02, 0]}>
            <cylinderGeometry args={[0.46, 0.5, 0.08, 24]} />
            <meshStandardMaterial color={hull} metalness={0.4} roughness={0.45} />
          </mesh>
          <mesh position={[0, 0.05, 0]}>
            <sphereGeometry args={[0.42, 20, 14, 0, Math.PI * 2, 0, Math.PI / 2]} />
            <meshStandardMaterial
              color={accent}
              transparent
              opacity={0.34}
              roughness={0.18}
              metalness={0.15}
            />
          </mesh>
        </group>
      )}

      {(structure.shape === "tower" || structure.shape === "beacon") && (
        <group>
          <mesh position={[0, 0.52, 0]}>
            <cylinderGeometry args={[0.09, 0.18, 1.04, 8]} />
            <meshStandardMaterial color={hull} metalness={0.45} roughness={0.35} />
          </mesh>
          <mesh position={[0, 1.1, 0]}>
            <octahedronGeometry args={[0.13, 0]} />
            <meshStandardMaterial
              color={accent}
              emissive={accent}
              emissiveIntensity={0.85}
            />
          </mesh>
        </group>
      )}

      {structure.shape === "station" && (
        <group>
          <mesh position={[0, 0.24, 0]}>
            <boxGeometry args={[0.78, 0.48, 0.46]} />
            <meshStandardMaterial color={hull} metalness={0.35} roughness={0.45} />
          </mesh>
          <mesh position={[0, 0.49, 0]}>
            <boxGeometry args={[0.82, 0.05, 0.5]} />
            <meshStandardMaterial color={accent} emissive={accent} emissiveIntensity={0.4} />
          </mesh>
        </group>
      )}

      {structure.shape === "vehicle" && (
        <group>
          <mesh position={[0, 0.16, 0]}>
            <boxGeometry args={[0.34, 0.16, 0.56]} />
            <meshStandardMaterial color={accent} metalness={0.4} roughness={0.35} />
          </mesh>
          <mesh position={[0, 0.28, -0.04]}>
            <boxGeometry args={[0.28, 0.12, 0.28]} />
            <meshStandardMaterial color={hull} metalness={0.3} roughness={0.3} />
          </mesh>
        </group>
      )}

      {(structure.shape === "wall" || structure.shape === "path" || structure.shape === "road" || structure.shape === "bridge" || structure.shape === "river") && (
        <mesh
          position={[
            0,
            structure.shape === "wall" ? (structure.height ?? 0.6) / 2 : 0.02,
            0,
          ]}
        >
          <boxGeometry
            args={[
              structure.width ?? (structure.shape === "wall" ? 0.2 : 0.45),
              structure.shape === "wall" ? structure.height ?? 0.6 : 0.04,
              structure.depth ?? 1.4,
            ]}
          />
          <meshStandardMaterial
            color={structure.shape === "river" ? "#0ea5e9" : structure.shape === "wall" ? hull : accent}
            roughness={0.8}
          />
        </mesh>
      )}

      {structure.shape === "rock" && (
        <group>
          <mesh position={[0, 0.16, 0]} rotation={[0.2, 0.4, 0.1]}>
            <dodecahedronGeometry args={[0.26, 0]} />
            <meshStandardMaterial color="#5c6675" roughness={0.9} metalness={0.08} />
          </mesh>
          <mesh position={[0.2, 0.1, 0.12]} rotation={[0.5, 0.2, 0.3]}>
            <dodecahedronGeometry args={[0.16, 0]} />
            <meshStandardMaterial color="#4b5563" roughness={0.92} />
          </mesh>
        </group>
      )}

      {structure.shape === "mountain" && (
        <group>
          <mesh position={[0, 0.55, 0]}>
            <coneGeometry args={[0.62, 1.1, 6]} />
            <meshStandardMaterial color="#475569" roughness={0.92} />
          </mesh>
          <mesh position={[0.35, 0.36, 0.18]}>
            <coneGeometry args={[0.38, 0.72, 6]} />
            <meshStandardMaterial color="#334155" roughness={0.94} />
          </mesh>
        </group>
      )}

      {structure.shape === "pond" && (
        <mesh position={[0, 0.015, 0]} rotation={[-Math.PI / 2, 0, 0]}>
          <circleGeometry args={[0.72, 28]} />
          <meshStandardMaterial
            color="#0ea5e9"
            emissive="#0284c7"
            emissiveIntensity={0.28}
            transparent
            opacity={0.82}
            roughness={0.15}
          />
        </mesh>
      )}

      {structure.shape === "fire" && (
        <group>
          {[0, 1, 2, 3, 4, 5].map((i) => {
            const a = (i / 6) * Math.PI * 2;
            return (
              <mesh key={i} position={[Math.cos(a) * 0.16, 0.04, Math.sin(a) * 0.16]}>
                <dodecahedronGeometry args={[0.06, 0]} />
                <meshStandardMaterial color="#475569" roughness={0.95} />
              </mesh>
            );
          })}
          <mesh position={[0, 0.15, 0]}>
            <coneGeometry args={[0.11, 0.28, 7]} />
            <meshStandardMaterial
              color="#f97316"
              emissive="#fb923c"
              emissiveIntensity={0.95}
              roughness={0.3}
            />
          </mesh>
        </group>
      )}

      {structure.shape === "hill" && (
        <mesh position={[0, 0.12, 0]} scale={[1.4, 0.55, 1.2]}>
          <sphereGeometry args={[0.55, 16, 12, 0, Math.PI * 2, 0, Math.PI / 2]} />
          <meshStandardMaterial color="#2a4f38" roughness={0.92} />
        </mesh>
      )}

      {structure.shape === "building" && (
        <group>
          <mesh position={[0, 0.55, 0]}>
            <boxGeometry args={[0.56, 1.1, 0.56]} />
            <meshStandardMaterial
              color={hull}
              metalness={0.35}
              roughness={0.45}
            />
          </mesh>
          {[0.28, 0.56, 0.84].map((wy) => (
            <mesh key={wy} position={[0, wy, 0]}>
              <boxGeometry args={[0.58, 0.05, 0.58]} />
              <meshStandardMaterial
                color={accent}
                emissive={accent}
                emissiveIntensity={0.45}
                roughness={0.3}
              />
            </mesh>
          ))}
          <mesh position={[0, 1.15, 0]}>
            <cylinderGeometry args={[0.04, 0.04, 0.14, 8]} />
            <meshStandardMaterial
              color={accent}
              emissive={accent}
              emissiveIntensity={0.75}
            />
          </mesh>
        </group>
      )}

      {(structure.shape === "rack" || structure.shape === "server") && (
        <group>
          <mesh position={[0, 0.45, 0]}>
            <boxGeometry args={[0.42, 0.9, 0.24]} />
            <meshStandardMaterial
              color={hull}
              metalness={0.4}
              roughness={0.35}
            />
          </mesh>
          <mesh position={[0, 0.45, 0.125]}>
            <boxGeometry args={[0.32, 0.72, 0.02]} />
            <meshStandardMaterial
              color={accent}
              emissive={accent}
              emissiveIntensity={0.4}
              roughness={0.3}
            />
          </mesh>
        </group>
      )}

      {structure.shape === "pod" && (
        <group>
          <mesh position={[0, 0.06, 0]}>
            <cylinderGeometry args={[0.32, 0.36, 0.12, 16]} />
            <meshStandardMaterial color={hull} metalness={0.4} roughness={0.4} />
          </mesh>
          <mesh position={[0, 0.42, 0]}>
            <cylinderGeometry args={[0.28, 0.28, 0.62, 16]} />
            <meshStandardMaterial
              color={accent}
              transparent
              opacity={0.22}
              roughness={0.15}
              metalness={0.1}
            />
          </mesh>
          <mesh position={[0, 0.42, 0]}>
            <octahedronGeometry args={[0.13, 0]} />
            <meshStandardMaterial
              color={accent}
              emissive={accent}
              emissiveIntensity={0.7}
            />
          </mesh>
        </group>
      )}

      {structure.shape === "sphere" && (
        <mesh position={[0, 0.55, 0]}>
          <sphereGeometry args={[0.45, 24, 24]} />
          <meshStandardMaterial
            color={accent}
            emissive={accent}
            emissiveIntensity={0.38}
            roughness={0.35}
          />
        </mesh>
      )}

      {structure.shape === "torus" && (
        <mesh position={[0, 0.48, 0]} rotation={[Math.PI / 3, 0, 0]}>
          <torusGeometry args={[0.36, 0.06, 12, 32]} />
          <meshStandardMaterial
            color={accent}
            emissive={accent}
            emissiveIntensity={0.5}
            metalness={0.35}
            roughness={0.3}
          />
        </mesh>
      )}

      {(structure.shape === "octahedron" || structure.shape === "crystal") && (
        <mesh position={[0, 0.48, 0]} scale={[0.8, structure.shape === "crystal" ? 1.4 : 1, 0.8]}>
          <octahedronGeometry args={[0.28, 0]} />
          <meshStandardMaterial
            color={accent}
            emissive={accent}
            emissiveIntensity={0.55}
          />
        </mesh>
      )}

      {structure.shape === "cone" && (
        <mesh position={[0, 0.42, 0]}>
          <coneGeometry args={[0.32, 0.84, 8]} />
          <meshStandardMaterial
            color={accent}
            emissive={accent}
            emissiveIntensity={0.3}
          />
        </mesh>
      )}

      {structure.shape === "cylinder" && (
        <mesh position={[0, 0.42, 0]}>
          <cylinderGeometry args={[0.25, 0.25, 0.84, 16]} />
          <meshStandardMaterial
            color={hull}
            emissive={accent}
            emissiveIntensity={0.25}
          />
        </mesh>
      )}

      {(structure.shape === "grass" ||
        structure.shape === "shrub" ||
        structure.shape === "fern") && (
        <group>
          {[
            [0, 0, 0, 1.0],
            [-0.14, 0, 0.1, 0.78],
            [0.13, 0, -0.09, 0.85],
          ].map(([gx, gy, gz, gs], idx) => (
            <mesh key={idx} position={[gx, gy + 0.14 * gs, gz]}>
              <coneGeometry args={[0.14 * gs, 0.34 * gs, 6]} />
              <meshStandardMaterial
                color={structure.color || (idx === 1 ? "#4ade80" : "#22c55e")}
                roughness={0.85}
              />
            </mesh>
          ))}
        </group>
      )}

      {(structure.shape === "pebble" ||
        structure.shape === "pebbles" ||
        structure.shape === "stones" ||
        structure.shape === "gravel") && (
        <group>
          {[
            [-0.12, 0.06, 0.06, 0.11],
            [0.1, 0.05, -0.08, 0.09],
            [0.02, 0.07, 0.12, 0.08],
          ].map(([px, py, pz, pr], idx) => (
            <mesh key={idx} position={[px, py, pz]} rotation={[idx, idx * 0.7, 0]}>
              <dodecahedronGeometry args={[pr, 0]} />
              <meshStandardMaterial color={isLight ? "#8b8579" : "#64748b"} roughness={0.95} />
            </mesh>
          ))}
        </group>
      )}

      {(structure.shape === "workbench" ||
        structure.shape === "table" ||
        structure.shape === "crate" ||
        structure.shape === "tool") && (
        <group>
          <mesh position={[0, 0.18, 0]}>
            <boxGeometry args={[0.46, 0.08, 0.32]} />
            <meshStandardMaterial color="#8b5a2b" roughness={0.88} />
          </mesh>
          <mesh position={[0, 0.08, 0]}>
            <boxGeometry args={[0.38, 0.14, 0.24]} />
            <meshStandardMaterial color="#5c3a1d" roughness={0.9} />
          </mesh>
        </group>
      )}

      {(structure.shape === "boat" || structure.shape === "raft") && (
        <group>
          <mesh position={[0, 0.05, 0]}>
            <boxGeometry args={[0.44, 0.08, 0.76]} />
            <meshStandardMaterial color="#8b5a2b" roughness={0.88} />
          </mesh>
          <mesh position={[0, 0.24, 0.08]}>
            <cylinderGeometry args={[0.02, 0.02, 0.38, 6]} />
            <meshStandardMaterial color="#cbd5e1" roughness={0.6} />
          </mesh>
        </group>
      )}

      {(structure.shape === "spring" || structure.shape === "stream") && (
        <mesh position={[0, 0.02, 0]}>
          <cylinderGeometry args={[0.52, 0.56, 0.04, 20]} />
          <meshStandardMaterial
            color="#0ea5e9"
            emissive="#0284c7"
            emissiveIntensity={0.28}
            transparent
            opacity={0.82}
            roughness={0.18}
          />
        </mesh>
      )}

      {structure.shape === "campfire" && (
        <group>
          <mesh position={[0, 0.05, 0]}>
            <torusGeometry args={[0.18, 0.05, 6, 12]} />
            <meshStandardMaterial color="#64748b" roughness={0.92} />
          </mesh>
          <mesh position={[0, 0.19, 0]}>
            <coneGeometry args={[0.13, 0.34, 6]} />
            <meshStandardMaterial color="#f97316" emissive="#fb923c" emissiveIntensity={1.0} />
          </mesh>
        </group>
      )}

      {["atom", "molecule", "cell", "virus", "humanoid", "animal", "bird", "fish", "planet", "star", "portal", "rover", "starship"].includes(
        structure.shape
      ) && (
        <group position={[0, volumetric ? 0 : 0.25, 0]}>
          <SimulationMorphologyMesh
            kind={structure.shape}
            color={accent}
            accentColor={hull}
            scale={1.15}
          />
        </group>
      )}

      {/* Default geometric block fallback for custom structural shapes */}
      {![
        "palm",
        "tree",
        "bush",
        "grass",
        "shrub",
        "fern",
        "pebble",
        "pebbles",
        "stones",
        "gravel",
        "workbench",
        "table",
        "crate",
        "tool",
        "boat",
        "raft",
        "spring",
        "stream",
        "campfire",
        "shelter",
        "tent",
        "dome",
        "tower",
        "beacon",
        "station",
        "vehicle",
        "wall",
        "path",
        "road",
        "bridge",
        "river",
        "rock",
        "mountain",
        "pond",
        "fire",
        "hill",
        "building",
        "rack",
        "server",
        "pod",
        "sphere",
        "torus",
        "octahedron",
        "crystal",
        "cone",
        "cylinder",
        "atom",
        "molecule",
        "cell",
        "virus",
        "humanoid",
        "animal",
        "bird",
        "fish",
        "planet",
        "star",
        "portal",
        "rover",
        "starship",
      ].includes(structure.shape) && (
        <mesh position={[0, (structure.height ?? structure.extrude_height ?? 0.7) * 0.5, 0]}>
          <boxGeometry
            args={[
              structure.width ?? 0.48,
              structure.height ?? structure.extrude_height ?? 0.7,
              structure.depth ?? 0.48,
            ]}
          />
          <meshStandardMaterial
            color={structure.color || hull}
            emissive={accent}
            emissiveIntensity={0.22}
            roughness={0.4}
            opacity={structure.opacity ?? 1}
            transparent={(structure.opacity ?? 1) < 1}
          />
        </mesh>
      )}
    </group>
  );
}

function createFieldHeatmapTexture(grid: number[][] | null | undefined): THREE.CanvasTexture | null {
  if (!grid || grid.length === 0 || typeof document === "undefined") return null;
  const rows = grid.length;
  const cols = grid[0]?.length ?? 0;
  if (cols === 0) return null;
  const canvas = document.createElement("canvas");
  canvas.width = cols;
  canvas.height = rows;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const img = ctx.createImageData(cols, rows);
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const v = Math.max(0, Math.min(1, Number(grid[r]?.[c] ?? 0)));
      const idx = (r * cols + c) * 4;
      // Smooth teal -> amber -> crimson scalar field ramp
      if (v < 0.5) {
        const k = v * 2.0;
        img.data[idx] = Math.round(46 * k + 14 * (1 - k));
        img.data[idx + 1] = Math.round(196 * k + 80 * (1 - k));
        img.data[idx + 2] = Math.round(182 * k + 110 * (1 - k));
      } else {
        const k = (v - 0.5) * 2.0;
        img.data[idx] = Math.round(245 * k + 46 * (1 - k));
        img.data[idx + 1] = Math.round(115 * k + 196 * (1 - k));
        img.data[idx + 2] = Math.round(68 * k + 182 * (1 - k));
      }
      img.data[idx + 3] = Math.round(Math.max(12, v * 170));
    }
  }
  ctx.putImageData(img, 0, 0);
  const tex = new THREE.CanvasTexture(canvas);
  tex.magFilter = THREE.LinearFilter;
  tex.minFilter = THREE.LinearFilter;
  tex.needsUpdate = true;
  return tex;
}

export function SimulationEnvironmentLayer({
  env,
  themeMode,
  glowTexture,
  fieldGrid = null,
  showHeatmap = true,
  onTerrainClick,
}: {
  env: SimulationEnvironmentSpec;
  themeMode: ThemeMode;
  glowTexture: THREE.CanvasTexture | null;
  fieldGrid?: number[][] | null;
  showHeatmap?: boolean;
  onTerrainClick?: (point: [number, number, number]) => void;
}) {
  const isLight = themeMode === "light";
  const rx = env.scene_rx ?? env.floor_radius;
  const rz = env.scene_rz ?? env.floor_radius;
  const isVolumetric = isVolumetricEnvironment(env);
  const ry = Math.max(4.5, Math.min(9.5, Math.max(rx, rz) * 0.85));
  const groundStyle =
    env.ground_style ??
    (env.biome === "island" || env.water_surround ? "ocean_island" : "terrain");
  const terrainShape =
    env.terrain_shape ??
    (groundStyle === "grid_floor" ||
    groundStyle === "urban_pavement" ||
    groundStyle === "reaction_vessel"
      ? "rectangle"
      : groundStyle === "quantum_field" || groundStyle === "space_void"
        ? "sphere"
        : "circle");
  const isIsland = !isVolumetric && (groundStyle === "ocean_island" || Boolean(env.water_surround));
  const usesHeightfield =
    !isVolumetric &&
    (isIsland ||
      groundStyle === "terrain" ||
      groundStyle === "water_basin" ||
      Boolean(env.elevation_grid || env.surface_grid));

  const gridGeo = useMemo(
    () => createSimulationGridGeometry(rx, rz, env.biome, isIsland, terrainShape),
    [rx, rz, env.biome, isIsland, terrainShape]
  );

  const terrainGeo = useMemo(
    () => (usesHeightfield ? createTerrainSurfaceGeometry(env, isLight) : null),
    [usesHeightfield, env, isLight]
  );

  const heatmapTex = useMemo(
    () => (showHeatmap ? createFieldHeatmapTexture(fieldGrid) : null),
    [fieldGrid, showHeatmap]
  );

  const starGeo = useMemo(() => {
    const count = 180;
    const pos = new Float32Array(count * 3);
    const maxD = Math.max(rx, rz, 6.5);
    for (let i = 0; i < count; i++) {
      const phi = Math.acos(1 - (2 * (i + 0.5)) / count);
      const theta = Math.PI * (1 + Math.sqrt(5)) * i;
      const rad = maxD * (1.2 + ((i * 29) % 100) / 80);
      pos[i * 3] = rad * Math.sin(phi) * Math.cos(theta);
      pos[i * 3 + 1] = rad * Math.cos(phi);
      pos[i * 3 + 2] = rad * Math.sin(phi) * Math.sin(theta);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    return g;
  }, [rx, rz]);

  useEffect(() => {
    return () => {
      gridGeo.dispose();
      starGeo.dispose();
      terrainGeo?.dispose();
    };
  }, [gridGeo, starGeo, terrainGeo]);

  useEffect(() => {
    return () => {
      heatmapTex?.dispose();
    };
  }, [heatmapTex]);

  const handleSurfaceClick = (e: ThreeEvent<MouseEvent>) => {
    if (!onTerrainClick) return;
    e.stopPropagation();
    onTerrainClick([e.point.x, e.point.y, e.point.z]);
  };

  const biomeAccent = env.accent_color || "#2ec4b6";
  const gridColor = isLight ? "#9a9486" : "#2b3648";
  const maxR = Math.max(rx, rz);
  const customFloorColor =
    env.ground_color ||
    (groundStyle === "water_basin"
      ? isLight
        ? "#67b7cf"
        : "#0d3047"
      : groundStyle === "urban_pavement"
        ? isLight
          ? "#d4cfc6"
          : "#161a24"
        : groundStyle === "grid_floor"
          ? isLight
            ? "#e4dfd7"
            : "#101723"
          : isLight
            ? "#dcd4c3"
            : env.ambient_color || "#17261f");

  return (
    <group>
      {/* Ocean / water surround */}
      {isIsland && (
        <>
          <mesh position={[0, -0.88, 0]} rotation={[-Math.PI / 2, 0, 0]} onClick={handleSurfaceClick}>
            <circleGeometry args={[maxR * 5.2, 64]} />
            <meshStandardMaterial
              color={isLight ? "#7db7cc" : "#0b2436"}
              emissive={isLight ? "#38bdf8" : "#061826"}
              emissiveIntensity={isLight ? 0.08 : 0.22}
              roughness={0.28}
              metalness={0.12}
            />
          </mesh>
          <mesh
            position={[0, -0.865, 0]}
            rotation={[-Math.PI / 2, 0, 0]}
            scale={[rx * 1.14, rz * 1.14, 1]}
          >
            <circleGeometry args={[1, 64]} />
            <meshBasicMaterial
              color={isLight ? "#a5d8e6" : "#155e75"}
              transparent
              opacity={isLight ? 0.55 : 0.42}
              depthWrite={false}
            />
          </mesh>
          {terrainGeo && (
            <mesh geometry={terrainGeo} onClick={handleSurfaceClick} receiveShadow>
              <meshStandardMaterial vertexColors roughness={0.88} metalness={0.04} />
            </mesh>
          )}
        </>
      )}

      {/* Volumetric 3D Worlds (Quantum Field, Reaction Vessel, Deep Space) */}
      {groundStyle === "quantum_field" && (
        <group>
          <mesh rotation={[Math.PI / 2, 0, 0]}>
            <torusGeometry args={[maxR * 0.92, 0.018, 8, 72]} />
            <meshBasicMaterial color={biomeAccent} transparent opacity={0.32} />
          </mesh>
          <mesh rotation={[0, 0, 0]}>
            <torusGeometry args={[maxR * 0.92, 0.014, 8, 72]} />
            <meshBasicMaterial color={biomeAccent} transparent opacity={0.22} />
          </mesh>
          <mesh rotation={[0, Math.PI / 2, 0]}>
            <torusGeometry args={[maxR * 0.92, 0.014, 8, 72]} />
            <meshBasicMaterial color="#818cf8" transparent opacity={0.22} />
          </mesh>
          {terrainShape === "sphere" && (
            <mesh>
              <sphereGeometry args={[maxR * 0.95, 20, 14]} />
              <meshBasicMaterial color={biomeAccent} wireframe transparent opacity={0.07} />
            </mesh>
          )}
        </group>
      )}

      {groundStyle === "reaction_vessel" && (
        <group>
          <lineSegments position={[0, 0, 0]}>
            <edgesGeometry args={[new THREE.BoxGeometry(rx * 2, ry * 1.4, rz * 2)]} />
            <lineBasicMaterial color={biomeAccent} transparent opacity={0.38} />
          </lineSegments>
          <mesh position={[0, -ry * 0.7, 0]}>
            <boxGeometry args={[rx * 2, 0.05, rz * 2]} />
            <meshStandardMaterial
              color={isLight ? "#cbd5e1" : "#0b1929"}
              transparent
              opacity={0.45}
              roughness={0.25}
            />
          </mesh>
        </group>
      )}

      {groundStyle === "space_void" && (
        <group>
          <points geometry={starGeo}>
            <pointsMaterial
              color={isLight ? "#475569" : "#e2e8f0"}
              size={0.06}
              transparent
              opacity={0.75}
              sizeAttenuation
            />
          </points>
          <mesh rotation={[Math.PI / 2, 0, 0]}>
            <torusGeometry args={[maxR * 0.85, 0.014, 6, 72]} />
            <meshBasicMaterial color={biomeAccent} transparent opacity={0.22} />
          </mesh>
        </group>
      )}

      {/* Procedural terrain heightfield or rectangular/circular substrate */}
      {!isVolumetric && !isIsland && terrainGeo && (
        <mesh geometry={terrainGeo} onClick={handleSurfaceClick} receiveShadow>
          <meshStandardMaterial vertexColors roughness={0.9} metalness={0.05} />
        </mesh>
      )}

      {!isVolumetric && !isIsland && !terrainGeo && terrainShape === "rectangle" && (
        <group>
          <mesh position={[0, -0.84, 0]} onClick={handleSurfaceClick}>
            <boxGeometry args={[rx * 2 + 0.6, 0.07, rz * 2 + 0.6]} />
            <meshStandardMaterial
              color={customFloorColor}
              roughness={0.9}
              metalness={groundStyle === "grid_floor" ? 0.14 : 0.04}
            />
          </mesh>
          <lineSegments position={[0, -0.798, 0]}>
            <edgesGeometry args={[new THREE.BoxGeometry(rx * 2 + 0.6, 0.01, rz * 2 + 0.6)]} />
            <lineBasicMaterial color={biomeAccent} transparent opacity={0.45} />
          </lineSegments>
        </group>
      )}

      {!isVolumetric && !isIsland && !terrainGeo && terrainShape !== "rectangle" && (
        <mesh
          position={[0, -0.84, 0]}
          rotation={[-Math.PI / 2, 0, 0]}
          scale={[rx + 0.5, rz + 0.5, 1]}
          onClick={handleSurfaceClick}
        >
          <circleGeometry args={[1, 64]} />
          <meshStandardMaterial color={customFloorColor} roughness={0.92} metalness={0.06} />
        </mesh>
      )}

      {/* Scalar Field Heatmap Overlay */}
      {!isVolumetric && heatmapTex && showHeatmap && (
        <mesh
          position={[0, usesHeightfield ? -0.52 : -0.785, 0]}
          rotation={[-Math.PI / 2, 0, 0]}
          renderOrder={3}
          onClick={handleSurfaceClick}
        >
          <planeGeometry args={[rx * 1.95, rz * 1.95]} />
          <meshBasicMaterial
            map={heatmapTex}
            transparent
            opacity={0.48}
            depthWrite={false}
          />
        </mesh>
      )}

      {/* Legacy ecosystem pond fallback only when world does not author custom terrain/ponds */}
      {!isVolumetric &&
        env.biome === "ecosystem" &&
        !env.elevation_grid &&
        !env.surface_grid &&
        !env.structures.some((s) => s.shape === "pond") && (
          <mesh position={[2.6, -0.815, 2.2]} rotation={[-Math.PI / 2, 0, 0]}>
            <circleGeometry args={[1.35, 36]} />
            <meshStandardMaterial
              color="#0ea5e9"
              emissive="#0284c7"
              emissiveIntensity={0.25}
              transparent
              opacity={0.75}
              roughness={0.18}
            />
          </mesh>
        )}

      {!isVolumetric && glowTexture && (
        <mesh position={[0, -0.795, 0]} rotation={[-Math.PI / 2, 0, 0]}>
          <planeGeometry args={[rx * 1.4, rz * 1.4]} />
          <meshBasicMaterial
            map={glowTexture}
            color={biomeAccent}
            transparent
            opacity={isLight ? 0.06 : 0.09}
            depthWrite={false}
          />
        </mesh>
      )}

      {!isVolumetric &&
        (groundStyle === "grid_floor" ||
          groundStyle === "urban_pavement" ||
          env.biome === "cyber_network" ||
          env.biome === "urban_grid" ||
          env.biome === "orbital_space") && (
          <lineSegments geometry={gridGeo}>
            <lineBasicMaterial
              color={gridColor}
              transparent
              opacity={
                env.biome === "cyber_network" || groundStyle === "grid_floor"
                  ? 0.52
                  : 0.28
              }
              depthWrite={false}
            />
          </lineSegments>
        )}

      {/* Named Simulation Zones (circular or custom polygon borders) */}
      {env.zones.map((z) => (
        <TerrainZoneOverlay
          key={z.id}
          zone={z}
          env={env}
          isLight={isLight}
          isVolumetric={isVolumetric}
          biomeAccent={biomeAccent}
        />
      ))}

      {/* Procedural Structures / Landmarks */}
      {env.structures.map((st) => (
        <ProceduralStructureMesh
          key={st.id}
          structure={st}
          themeMode={themeMode}
          volumetric={isVolumetric}
          elevationY={sampleTerrainElevation(env, st.x, st.z)}
          assetCatalog={env.asset_catalog}
          env={env}
        />
      ))}
    </group>
  );
}

function SimulationEntityActor({
  entity,
  env = null,
  playing,
  volumetric = false,
  arenaRx = 6.5,
  arenaRz = 6.5,
  selected = false,
  onSelect,
  actorLivePosRef,
}: {
  entity: SimulationEntity;
  env?: SimulationEnvironmentSpec | null;
  playing: boolean;
  volumetric?: boolean;
  arenaRx?: number;
  arenaRz?: number;
  selected?: boolean;
  onSelect?: (entityId: string) => void;
  actorLivePosRef?: MutableRefObject<Map<string, THREE.Vector3>>;
}) {
  const groupRef = useRef<THREE.Group>(null);
  const startElev = volumetric ? 0 : sampleTerrainElevation(env, entity.x, entity.z);
  const initialY = volumetric ? entity.y || 0 : -0.66 + startElev + (entity.y || 0) * 0.15;
  const posRef = useRef(new THREE.Vector3(entity.x, initialY, entity.z));
  const velRef = useRef(
    new THREE.Vector3(entity.vx ?? 0, entity.vy ?? 0, entity.vz ?? 0)
  );

  useEffect(() => {
    velRef.current.set(entity.vx ?? 0, entity.vy ?? 0, entity.vz ?? 0);
    if (!playing) {
      const groundY = volumetric
        ? entity.y || 0
        : -0.66 + sampleTerrainElevation(env, entity.x, entity.z);
      posRef.current.set(entity.x, groundY, entity.z);
    }
  }, [entity.x, entity.y, entity.z, entity.vx, entity.vy, entity.vz, env, playing, volumetric]);

  useFrame((state, delta) => {
    if (!groupRef.current) return;
    const t = state.clock.elapsedTime;
    const hasVel =
      Math.abs(velRef.current.x) > 0.001 ||
      Math.abs(velRef.current.y) > 0.001 ||
      Math.abs(velRef.current.z) > 0.001;

    if (playing && hasVel) {
      const dt = Math.min(0.05, delta);
      posRef.current.addScaledVector(velRef.current, dt);
      const maxX = Math.max(1.5, arenaRx * 0.9);
      const maxZ = Math.max(1.5, arenaRz * 0.9);
      if (Math.abs(posRef.current.x) > maxX) {
        posRef.current.x = Math.sign(posRef.current.x) * maxX;
        velRef.current.x *= -1;
      }
      if (Math.abs(posRef.current.z) > maxZ) {
        posRef.current.z = Math.sign(posRef.current.z) * maxZ;
        velRef.current.z *= -1;
      }
      if (volumetric) {
        const maxY = Math.max(3.0, Math.max(maxX, maxZ) * 0.8);
        if (Math.abs(posRef.current.y) > maxY) {
          posRef.current.y = Math.sign(posRef.current.y) * maxY;
          velRef.current.y *= -1;
        }
      } else {
        posRef.current.y = -0.66 + sampleTerrainElevation(env, posRef.current.x, posRef.current.z);
      }
    } else {
      const targetX = entity.target_x ?? entity.x;
      const targetZ = entity.target_z ?? entity.z;
      const rawTargetY = entity.target_y ?? entity.y ?? 0;
      const surfElev = volumetric ? 0 : sampleTerrainElevation(env, targetX, targetZ);
      const goalY = volumetric ? rawTargetY : -0.66 + surfElev;

      if (playing) {
        const wobbleScale = volumetric ? 0.05 : 0.08;
        const wobbleX = Math.sin(t * 1.4 + entity.x * 2.1) * wobbleScale;
        const wobbleZ = Math.cos(t * 1.2 + entity.z * 2.3) * wobbleScale;
        const wobbleY = volumetric ? Math.sin(t * 1.5 + entity.y * 1.9) * 0.04 : 0;
        const desired = new THREE.Vector3(targetX + wobbleX, goalY + wobbleY, targetZ + wobbleZ);
        posRef.current.lerp(desired, Math.min(1, delta * 2.4));
      } else {
        const staticDesired = new THREE.Vector3(targetX, goalY, targetZ);
        posRef.current.lerp(staticDesired, Math.min(1, delta * 4.0));
      }
    }
    groupRef.current.position.copy(posRef.current);

    // Rotation: explicit rotation_y wins; otherwise derive from velocity or
    // direction-of-travel so actors face the way they move.
    if (typeof entity.rotation_y === "number" && Number.isFinite(entity.rotation_y)) {
      groupRef.current.rotation.y = entity.rotation_y;
    } else if (hasVel) {
      const speed2D = Math.hypot(velRef.current.x, velRef.current.z);
      if (speed2D > 0.001) {
        groupRef.current.rotation.y = Math.atan2(velRef.current.x, velRef.current.z);
      }
    } else {
      // Face the waypoint/target when lerping toward it
      const dx = (entity.target_x ?? entity.x) - posRef.current.x;
      const dz = (entity.target_z ?? entity.z) - posRef.current.z;
      if (Math.hypot(dx, dz) > 0.1) {
        groupRef.current.rotation.y = Math.atan2(dx, dz);
      }
    }
    actorLivePosRef?.current.set(entity.id, posRef.current.clone());
  });

  const visual = resolveVisualSpec(entity, env?.asset_catalog);
  // Normalise entity size relative to world radius so actors are
  // visually proportional regardless of how large the arena is.
  // Reference: at floor_radius=6.5 the base scale of 0.68 looks right.
  const worldNorm = Math.min(1.0, Math.max(0.1, 6.5 / Math.max(1.5, arenaRx)));
  const meshScale = worldNorm * 0.68 * (visual.scale || 1);

  return (
    <group
      ref={groupRef}
      position={[entity.x, initialY, entity.z]}
      rotation={[0, entity.rotation_y ?? 0, 0]}
      onClick={(e) => {
        if (!onSelect) return;
        e.stopPropagation();
        onSelect(entity.id);
      }}
    >
      {visual.modelUrl ? (
        <SimulationCustomModel
          url={visual.modelUrl}
          color={visual.color}
          scale={meshScale}
        />
      ) : visual.spriteUrl ? (
        <SimulationSpriteEntity
          url={visual.spriteUrl}
          color={visual.color}
          scale={meshScale}
        />
      ) : visual.meshParts && visual.meshParts.length > 0 ? (
        <ProceduralBlueprintMesh
          parts={visual.meshParts}
          baseColor={visual.color}
          playing={playing}
          scale={meshScale}
        />
      ) : (
        <SimulationMorphologyMesh
          kind={entity.kind}
          color={visual.color}
          playing={playing}
          scale={meshScale}
        />
      )}
      {selected && (
        <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.08, 0]}>
          <ringGeometry args={[0.22 * meshScale + 0.08, 0.22 * meshScale + 0.12, 24]} />
          <meshBasicMaterial color="#e07038" side={THREE.DoubleSide} transparent opacity={0.9} />
        </mesh>
      )}
    </group>
  );
}

export function SimulationEntitiesLayer({
  entities,
  env = null,
  playing,
  volumetric = false,
  arenaRx = 6.5,
  arenaRz = 6.5,
  selectedEntityId = null,
  onSelectEntity,
  actorLivePosRef,
}: {
  entities: SimulationEntity[];
  env?: SimulationEnvironmentSpec | null;
  playing: boolean;
  volumetric?: boolean;
  arenaRx?: number;
  arenaRz?: number;
  selectedEntityId?: string | null;
  onSelectEntity?: (entityId: string) => void;
  actorLivePosRef?: MutableRefObject<Map<string, THREE.Vector3>>;
}) {
  if (entities.length === 0) return null;
  return (
    <group>
      {entities.map((ent) => (
        <SimulationEntityActor
          key={ent.id}
          entity={ent}
          env={env}
          playing={playing}
          volumetric={volumetric}
          arenaRx={arenaRx}
          arenaRz={arenaRz}
          selected={selectedEntityId === ent.id}
          onSelect={onSelectEntity}
          actorLivePosRef={actorLivePosRef}
        />
      ))}
    </group>
  );
}

export function SimulationInteractionBeams({
  interactions,
  actorLivePosRef: _actorLivePosRef,
  fallbackPositions,
}: {
  interactions: SimulationInteraction[];
  actorLivePosRef?: MutableRefObject<Map<string, THREE.Vector3>>;
  fallbackPositions: Map<string, [number, number, number]>;
}) {
  if (interactions.length === 0) return null;

  return (
    <group>
      {interactions.map((inter, idx) => {
        const fromArr = inter.from_id ? fallbackPositions.get(inter.from_id) : undefined;
        const toArr = inter.to_id ? fallbackPositions.get(inter.to_id) : undefined;
        if (!fromArr || !toArr) return null;
        const fromV = new THREE.Vector3(...fromArr);
        const toV = new THREE.Vector3(...toArr);

        const isDirect = inter.kind === "bond" || inter.kind === "force";
        if (isDirect) {
          return (
            <Line
              key={`${inter.from_id ?? ""}-${inter.to_id ?? ""}-${idx}`}
              points={[
                [fromV.x, fromV.y, fromV.z],
                [toV.x, toV.y, toV.z],
              ]}
              color={inter.color || "#38bdf8"}
              lineWidth={2}
              transparent
              opacity={0.9}
            />
          );
        }

        const mid = fromV.clone().lerp(toV, 0.5);
        mid.y += 0.55;
        return (
          <Line
            key={`${inter.from_id ?? ""}-${inter.to_id ?? ""}-${idx}`}
            points={[
              [fromV.x, fromV.y, fromV.z],
              [mid.x, mid.y, mid.z],
              [toV.x, toV.y, toV.z],
            ]}
            color={inter.color || "#f59e0b"}
            transparent
            opacity={0.78}
            lineWidth={1.6}
          />
        );
      })}
    </group>
  );
}
