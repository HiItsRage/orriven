import { createNoise2D } from "simplex-noise";
import * as THREE from "three";
import { MeshBVH } from "three-mesh-bvh";
import * as YUKA from "yuka";
import type {
  SimulationEnvironmentSpec,
  SimulationStructure,
} from "../types/orriven";

const VOLUMETRIC_GROUND_STYLES = new Set([
  "quantum_field",
  "reaction_vessel",
  "space_void",
]);
const VOLUMETRIC_SCALES = new Set([
  "quantum",
  "atomic",
  "molecular",
  "planetary",
  "cosmic",
]);

export function isVolumetricEnvironment(
  env?: SimulationEnvironmentSpec | null
): boolean {
  if (!env) return false;
  return (
    VOLUMETRIC_GROUND_STYLES.has(env.ground_style ?? "") ||
    env.terrain_shape === "sphere" ||
    VOLUMETRIC_SCALES.has(env.scale ?? "")
  );
}

export function sampleElevationGrid(
  grid: number[][],
  x: number,
  z: number,
  sceneRx = 6.5,
  sceneRz = 6.5
): number {
  const rows = grid.length;
  const cols = rows > 0 && Array.isArray(grid[0]) ? grid[0].length : 0;
  if (rows < 2 || cols < 2) return 0;
  const rx = Math.max(0.5, sceneRx);
  const rz = Math.max(0.5, sceneRz);
  const u = Math.max(0, Math.min(1, (x / rx) * 0.5 + 0.5)) * (cols - 1);
  const v = Math.max(0, Math.min(1, (z / rz) * 0.5 + 0.5)) * (rows - 1);
  const c0 = Math.min(cols - 2, Math.floor(u));
  const r0 = Math.min(rows - 2, Math.floor(v));
  const fc = u - c0;
  const fr = v - r0;
  const h00 = Number(grid[r0]?.[c0] ?? 0);
  const h10 = Number(grid[r0]?.[c0 + 1] ?? 0);
  const h01 = Number(grid[r0 + 1]?.[c0] ?? 0);
  const h11 = Number(grid[r0 + 1]?.[c0 + 1] ?? 0);
  return (h00 * (1 - fc) + h10 * fc) * (1 - fr) + (h01 * (1 - fc) + h11 * fc) * fr;
}

export function sampleTerrainElevation(
  env: SimulationEnvironmentSpec | null | undefined,
  x: number,
  z: number
): number {
  if (!env || isVolumetricEnvironment(env)) return 0;
  if (Array.isArray(env.elevation_grid) && env.elevation_grid.length >= 2) {
    return sampleElevationGrid(
      env.elevation_grid,
      x,
      z,
      env.scene_rx ?? env.floor_radius ?? 6.5,
      env.scene_rz ?? env.floor_radius ?? 6.5
    );
  }
  const gs = env.ground_style ?? (env.biome === "island" || env.water_surround ? "ocean_island" : "terrain");
  if (
    gs === "grid_floor" ||
    gs === "urban_pavement" ||
    gs === "quantum_field" ||
    gs === "reaction_vessel" ||
    gs === "space_void"
  ) {
    return 0;
  }
  const rx = env.scene_rx ?? env.floor_radius ?? 6.5;
  const rz = env.scene_rz ?? env.floor_radius ?? 6.5;
  const seed = env.terrain_seed ?? 42;
  const rough = env.terrain_roughness ?? 0.32;
  const nxc = x / Math.max(1, rx);
  const nzc = z / Math.max(1, rz);
  const phase = (seed % 97) * 0.17;
  const ridge =
    Math.sin(nxc * 3.1 + phase) * Math.cos(nzc * 2.7 - phase * 0.5) * 0.45 +
    Math.sin((nxc + nzc) * 4.8 + phase * 1.3) * 0.22 +
    Math.cos(nxc * 2.1 - nzc * 3.4 + phase * 0.7) * 0.14;
  if (gs === "ocean_island") {
    const r = Math.hypot(nxc, nzc);
    const islandDome = Math.max(-0.18, (1.0 - r * r * 1.15) * 0.55);
    return Math.max(-0.18, islandDome + ridge * rough * 0.65);
  }
  if (gs === "water_basin") {
    const r = Math.hypot(nxc, nzc);
    return -0.22 * Math.max(0, 1.0 - r * r) + ridge * 0.06;
  }
  return ridge * rough;
}

export function buildObstacleEntities(structures: SimulationStructure[]): YUKA.GameEntity[] {
  const out: YUKA.GameEntity[] = [];
  for (const st of structures) {
    const sh = (st.shape || "").toLowerCase();
    if (["rock", "mountain", "wall", "building", "fire", "shelter", "pod", "rack"].includes(sh)) {
      const ent = new YUKA.GameEntity();
      ent.position.set(st.x, 0, st.z);
      ent.boundingRadius = Math.max(0.32, 0.48 * (st.scale || 1));
      out.push(ent);
    }
  }
  return out;
}

export interface YukaActorRig {
  vehicle: YUKA.Vehicle;
  arrive: YUKA.ArriveBehavior;
  wander: YUKA.WanderBehavior;
  avoid: YUKA.ObstacleAvoidanceBehavior;
}

export function createYukaActorRig(
  startPos: [number, number, number],
  obstacles: YUKA.GameEntity[],
  seed: number
): YukaActorRig {
  const vehicle = new YUKA.Vehicle();
  vehicle.position.set(startPos[0], 0, startPos[2]);
  vehicle.boundingRadius = 0.26;
  vehicle.maxSpeed = 1.65 + (seed % 3) * 0.15;
  vehicle.maxForce = 4.2;

  const arrive = new YUKA.ArriveBehavior(new YUKA.Vector3(startPos[0], 0, startPos[2]), 1.8, 0.12);
  const wander = new YUKA.WanderBehavior(0.95, 2.2, 2.6);
  const avoid = new YUKA.ObstacleAvoidanceBehavior(obstacles);
  avoid.dBoxMinLength = 1.6;
  avoid.brakingWeight = 0.3;
  avoid.weight = 2.4;

  vehicle.steering.add(avoid);
  vehicle.steering.add(arrive);
  vehicle.steering.add(wander);
  return { vehicle, arrive, wander, avoid };
}

export function createTerrainSurfaceGeometry(
  env: SimulationEnvironmentSpec,
  isLight: boolean
): THREE.BufferGeometry {
  const rx = env.scene_rx ?? env.floor_radius ?? 6.5;
  const rz = env.scene_rz ?? env.floor_radius ?? 6.5;
  const gs = env.ground_style ?? (env.biome === "island" || env.water_surround ? "ocean_island" : "terrain");
  const isCircle = (env.terrain_shape ?? "circle") === "circle" || gs === "ocean_island";
  const segs = 52;
  const geo = new THREE.PlaneGeometry(rx * 2.06, rz * 2.06, segs, segs);
  geo.rotateX(-Math.PI / 2);

  const seedNum = env.terrain_seed ?? 42;
  const noise2D = createNoise2D(() => {
    const x = Math.sin(seedNum * 12.9898) * 43758.5453;
    return x - Math.floor(x);
  });

  const posAttr = geo.attributes.position as THREE.BufferAttribute;
  const colors = new Float32Array(posAttr.count * 3);
  const palette = Array.isArray(env.terrain_palette) && env.terrain_palette.length >= 2
    ? env.terrain_palette
    : null;
  const cLow = new THREE.Color(
    palette ? palette[0] : (isLight ? "#dec9a4" : gs === "water_basin" ? "#0d3047" : "#6c5d43")
  );
  const cMid = new THREE.Color(
    palette ? palette[Math.min(1, palette.length - 1)] : (env.ground_color || (isLight ? "#5e7d50" : "#1a3b2b"))
  );
  const cHigh = new THREE.Color(
    palette ? palette[palette.length - 1] : (isLight ? "#6c7684" : "#2f473e")
  );
  const paletteColors = palette && palette.length > 3 ? palette.map((c) => new THREE.Color(c)) : null;
  const surfaceGrid =
    Array.isArray(env.surface_grid) && env.surface_grid.length >= 2 ? env.surface_grid : null;
  const surfRows = surfaceGrid ? surfaceGrid.length : 0;
  const surfCols = surfaceGrid && Array.isArray(surfaceGrid[0]) ? surfaceGrid[0].length : 0;
  const surfRx = Math.max(0.5, env.scene_rx ?? env.floor_radius ?? 6.5);
  const surfRz = Math.max(0.5, env.scene_rz ?? env.floor_radius ?? 6.5);
  const surfColorCache = new Map<string, THREE.Color>();
  const getSurfColor = (hex: string): THREE.Color => {
    let cached = surfColorCache.get(hex);
    if (!cached) {
      cached = new THREE.Color(hex || "#1a3b2b");
      surfColorCache.set(hex, cached);
    }
    return cached;
  };
  const tmpColor = new THREE.Color();
  const tmpB = new THREE.Color();

  for (let i = 0; i < posAttr.count; i++) {
    let x = posAttr.getX(i);
    let z = posAttr.getZ(i);
    if (isCircle) {
      const rNorm = Math.hypot(x / Math.max(0.5, rx), z / Math.max(0.5, rz));
      if (rNorm > 1.0) {
        x /= rNorm;
        z /= rNorm;
        posAttr.setX(i, x);
        posAttr.setZ(i, z);
      }
    }
    const baseY = sampleTerrainElevation(env, x, z);
    const hasCustomElevation = Array.isArray(env.elevation_grid) && env.elevation_grid.length >= 2;
    const micro = hasCustomElevation
      ? 0
      : noise2D(x * 0.55, z * 0.55) * 0.035 * (env.terrain_roughness ?? 0.32);
    const y = baseY + micro;
    posAttr.setY(i, -0.82 + y);

    if (surfaceGrid && surfRows >= 2 && surfCols >= 2) {
      const u = Math.max(0, Math.min(1, (x / surfRx) * 0.5 + 0.5)) * (surfCols - 1);
      const v = Math.max(0, Math.min(1, (z / surfRz) * 0.5 + 0.5)) * (surfRows - 1);
      const c0 = Math.min(surfCols - 2, Math.floor(u));
      const r0 = Math.min(surfRows - 2, Math.floor(v));
      const fc = u - c0;
      const fr = v - r0;
      tmpColor.copy(getSurfColor(surfaceGrid[r0]?.[c0] ?? "#1a3b2b")).lerp(
        getSurfColor(surfaceGrid[r0]?.[c0 + 1] ?? "#1a3b2b"),
        fc
      );
      tmpB.copy(getSurfColor(surfaceGrid[r0 + 1]?.[c0] ?? "#1a3b2b")).lerp(
        getSurfColor(surfaceGrid[r0 + 1]?.[c0 + 1] ?? "#1a3b2b"),
        fc
      );
      tmpColor.lerp(tmpB, fr);
    } else if (paletteColors && paletteColors.length >= 2) {
      const normY = Math.max(0, Math.min(1, (y + 0.25) / 1.1));
      const scaled = normY * (paletteColors.length - 1);
      const idx = Math.min(paletteColors.length - 2, Math.floor(scaled));
      tmpColor.copy(paletteColors[idx]).lerp(paletteColors[idx + 1], scaled - idx);
    } else if (y < 0.08) {
      tmpColor.copy(cLow).lerp(cMid, Math.max(0, (y + 0.15) / 0.25));
    } else {
      tmpColor.copy(cMid).lerp(cHigh, Math.min(1, (y - 0.08) / 0.48));
    }
    colors[i * 3] = tmpColor.r;
    colors[i * 3 + 1] = tmpColor.g;
    colors[i * 3 + 2] = tmpColor.b;
  }

  geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  geo.computeVertexNormals();
  (geo as unknown as { boundsTree?: MeshBVH }).boundsTree = new MeshBVH(geo);
  return geo;
}
