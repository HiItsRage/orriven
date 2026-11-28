import { describe, expect, it } from "vitest";
import {
  buildObstacleEntities,
  createTerrainSurfaceGeometry,
  createYukaActorRig,
  deriveSimulationState,
  extractSimulationMetricSeries,
  isVolumetricEnvironment,
  resolveFrameSnapshot,
  sampleTerrainElevation,
} from "./SimulationWorld";
import type { AgentInstanceItem, EventItem } from "../types/orriven";
import { resolveVisualSpec } from "./SimulationAssetMeshes";
import type { SimulationEventLike } from "./types";

const makeAgent = (id: string, name: string): AgentInstanceItem => ({
  instance_id: id,
  blueprint_id: "bp_sim",
  group_id: "grp_sim",
  display_name: name,
  category: "research",
  workspace_path: "/tmp/sim",
  status: "running",
});

const makeEvent = (
  event_id: string,
  event_type: string,
  source_id: string,
  summary: string,
  payload: Record<string, unknown>,
  timestamp: string
): EventItem => ({
  event_id,
  task_run_id: "run_1",
  event_type,
  source_id,
  summary,
  payload,
  timestamp,
});

describe("SimulationWorld state derivation", () => {
  it("returns null environment when only sanctum events are present", () => {
    const events: EventItem[] = [
      makeEvent("e1", "agent_spawned", "orriven", "Spawned agent", {}, "2026-11-26T12:00:00Z"),
    ];
    const derived = deriveSimulationState(events);
    expect(derived.environment).toBeNull();
    expect(derived.frames).toEqual([]);
  });

  it("extracts simulation environment and scrubs multi-tick frames cleanly", () => {
    const events: EventItem[] = [
      makeEvent(
        "e1",
        "simulation_environment",
        "orriven",
        "Created 3D ecosystem",
        {
          title: "Alpine Meadow",
          biome: "ecosystem",
          description: "Predator-prey valley",
          floor_radius: 7.0,
          accent_color: "#34d399",
          ambient_color: "#0d1a14",
          orriven_mode: "roam",
          zones: [
            { id: "meadow", label: "Meadow", x: -3.0, y: 0, z: 1.5, radius: 1.5 },
            { id: "stream", label: "Stream", x: 2.8, y: 0, z: 2.0, radius: 1.4 },
          ],
          structures: [
            { id: "pine", shape: "tree", label: "Pine", x: -3.5, y: 0, z: -2.0, scale: 1.2 },
          ],
        },
        "2026-11-26T12:00:01Z"
      ),
      makeEvent(
        "e2",
        "simulation_step",
        "agt_1",
        "Tick 1: initial foraging",
        {
          tick: 1,
          summary: "Rabbits grazing in meadow",
          actor_moves: [
            { actor_id: "agt_1", x: -3.0, y: 0.08, z: 1.5, behavior: "patrol", speed: 1.6 },
          ],
          entities: [
            {
              id: "r1",
              label: "Rabbit",
              kind: "prey",
              x: -2.6,
              y: 0.1,
              z: 1.4,
              scale: 0.9,
              color: "#6ee7b7",
            },
          ],
          interactions: [
            {
              from_id: "agt_1",
              to_id: "orriven",
              label: "Telemetry",
              color: "#34d399",
            },
          ],
          metrics: { prey: 40, predators: 8 },
        },
        "2026-11-26T12:00:02Z"
      ),
      makeEvent(
        "e3",
        "simulation_step",
        "orriven",
        "Tick 2: Orriven surveys stream",
        {
          tick: 2,
          summary: "Orriven inspects water basin",
          actor_moves: [
            { actor_id: "orriven", x: 2.8, y: 0.25, z: 2.0, behavior: "orbit", speed: 1.8 },
          ],
          entities: [
            {
              id: "f1",
              label: "Lynx",
              kind: "predator",
              x: 2.1,
              y: 0.1,
              z: 1.9,
              scale: 1.1,
              color: "#f97316",
            },
          ],
          interactions: [],
          metrics: { prey: 36, predators: 10 },
        },
        "2026-11-26T12:00:03Z"
      ),
    ];

    const derived = deriveSimulationState(events);
    expect(derived.environment?.biome).toBe("ecosystem");
    expect(derived.environment?.title).toBe("Alpine Meadow");
    expect(derived.frames).toHaveLength(2);

    const agents = [makeAgent("agt_1", "Sylvia")];
    const base = new Map<string, [number, number, number]>([["agt_1", [2.4, 0.05, 0]]]);

    const snap0 = resolveFrameSnapshot(derived, 0, agents, base);
    expect(snap0.currentFrame?.tick).toBe(1);
    expect(snap0.actorTargets.get("agt_1")?.behavior).toBe("patrol");
    expect(snap0.actorTargets.get("orriven")?.behavior).toBe("patrol");
    expect(snap0.entities.map((e) => e.id)).toEqual(["r1"]);
    expect(snap0.metrics.prey).toBe(40);
    expect(snap0.interactions).toHaveLength(1);

    const snap1 = resolveFrameSnapshot(derived, 1, agents, base);
    expect(snap1.currentFrame?.tick).toBe(2);
    expect(snap1.actorTargets.get("agt_1")?.x).toBe(-3.0);
    expect(snap1.actorTargets.get("orriven")?.behavior).toBe("orbit");
    expect(snap1.actorTargets.get("orriven")?.x).toBe(2.8);
    expect(snap1.entities.map((e) => e.id)).toEqual(["f1"]);
    expect(snap1.metrics.predators).toBe(10);
  });

  it("keeps Orriven anchored at origin when orriven_mode is anchor and no move overrides it", () => {
    const events: EventItem[] = [
      makeEvent(
        "e1",
        "simulation_environment",
        "orriven",
        "Anchored custom arena",
        {
          title: "Static Reactor",
          biome: "custom",
          orriven_mode: "anchor",
          zones: [{ id: "core", label: "Core", x: 1.5, y: 0, z: -1.2, radius: 1.2 }],
          structures: [],
        },
        "2026-11-26T12:00:01Z"
      ),
    ];
    const derived = deriveSimulationState(events);
    const snap = resolveFrameSnapshot(derived, 0, [makeAgent("agt_1", "Rowan")], new Map());
    expect(snap.actorTargets.has("orriven")).toBe(false);
    expect(snap.actorTargets.get("agt_1")?.x).toBe(1.5);
  });

  it("derives island dimensions and defaults unspecified orriven_mode to anchor", () => {
    const events: EventItem[] = [
      makeEvent(
        "e_island",
        "simulation_environment",
        "orriven",
        "Island Arena",
        {
          title: "Castaway Atoll",
          biome: "island",
          floor_radius: 9.0,
          scene_rx: 9.0,
          scene_rz: 6.0,
          width: 60,
          depth: 40,
          dimensions_label: "60m × 40m",
          water_surround: true,
          zones: [{ id: "cove", label: "Landing Cove", x: -3.4, y: 0, z: 2.5, radius: 1.3 }],
          structures: [{ id: "p1", shape: "palm", label: "Palm", x: -3.9, y: 0, z: 1.9, scale: 1.2 }],
        },
        "2026-11-26T12:00:01Z"
      ),
    ];

    const derived = deriveSimulationState(events);
    expect(derived.environment?.biome).toBe("island");
    expect(derived.environment?.orriven_mode).toBe("anchor");
    expect(derived.environment?.scene_rx).toBe(9.0);
    expect(derived.environment?.scene_rz).toBe(6.0);
    expect(derived.environment?.dimensions_label).toBe("60m × 40m");
    expect(derived.environment?.water_surround).toBe(true);

    const snap = resolveFrameSnapshot(derived, 0, [makeAgent("agt_1", "Mira")], new Map());
    expect(snap.actorTargets.has("orriven")).toBe(false);
    expect(snap.actorTargets.get("agt_1")?.x).toBe(-3.4);
  });

  it("supports rectangular grid_floor arenas and incremental environment merges", () => {
    const events: EventItem[] = [
      makeEvent(
        "e_fac_1",
        "simulation_environment",
        "agt_env",
        "Created robotics facility",
        {
          title: "Robotics Assembly Floor",
          biome: "warehouse_swarm",
          floor_radius: 9.0,
          scene_rx: 9.0,
          scene_rz: 5.0,
          width: 45,
          depth: 25,
          dimensions_label: "45m × 25m",
          ground_style: "grid_floor",
          terrain_shape: "rectangle",
          orriven_mode: "anchor",
          zones: [{ id: "bay_a", label: "Bay A", x: -4.0, y: 0, z: 0, radius: 1.5 }],
          structures: [
            { id: "wall_n", shape: "wall", x: -6.0, y: 0, z: -4.0, end_x: 6.0, end_z: -4.0 },
          ],
        },
        "2026-11-26T12:00:01Z"
      ),
      makeEvent(
        "e_fac_2",
        "simulation_environment",
        "agt_1",
        "Updated robotics facility with charger",
        {
          title: "Robotics Assembly Floor",
          biome: "warehouse_swarm",
          floor_radius: 9.0,
          scene_rx: 9.0,
          scene_rz: 5.0,
          width: 45,
          depth: 25,
          dimensions_label: "45m × 25m",
          ground_style: "grid_floor",
          terrain_shape: "rectangle",
          orriven_mode: "anchor",
          zones: [
            { id: "bay_a", label: "Bay A", x: -4.0, y: 0, z: 0, radius: 1.5 },
            { id: "charge", label: "Charging Station", x: 4.5, y: 0, z: 2.0, radius: 1.2 },
          ],
          structures: [
            { id: "wall_n", shape: "wall", x: -6.0, y: 0, z: -4.0, end_x: 6.0, end_z: -4.0 },
            { id: "beacon_1", shape: "beacon", x: 4.5, y: 0, z: 2.0, scale: 1.0 },
          ],
        },
        "2026-11-26T12:00:05Z"
      ),
    ];

    const derived = deriveSimulationState(events);
    expect(derived.environment?.ground_style).toBe("grid_floor");
    expect(derived.environment?.terrain_shape).toBe("rectangle");
    expect(derived.environment?.zones).toHaveLength(2);
    expect(derived.environment?.structures).toHaveLength(2);
    expect(derived.environment?.structures[0].end_x).toBe(6.0);
  });

  it("derives volumetric quantum/chemistry scale, laws, target_y, actor_kind, and chemical bonds", () => {
    const events: EventItem[] = [
      makeEvent(
        "e_chem_env",
        "simulation_environment",
        "orriven",
        "Created reaction vessel",
        {
          title: "H2O Reaction Vessel",
          biome: "custom",
          ground_style: "reaction_vessel",
          terrain_shape: "rectangle",
          scale: "molecular",
          simulation_mode: "chemistry",
          laws: ["conservation_of_mass", "stoichiometry"],
          default_actor_kind: "molecule",
          orriven_mode: "anchor",
          zones: [],
          structures: [],
        },
        "2026-11-26T12:00:01Z"
      ),
      makeEvent(
        "e_chem_step",
        "simulation_step",
        "agt_chem",
        "Covalent O-H bond formed",
        {
          tick: 1,
          summary: "Covalent O-H bond formed in 3D",
          actor_moves: [
            {
              actor_id: "agt_chem",
              actor_kind: "molecule",
              x: 1.2,
              y: 2.8,
              z: -0.9,
              behavior: "orbit",
              speed: 1.5,
            },
          ],
          entities: [
            {
              id: "o_1",
              kind: "atom",
              x: 0,
              y: -2.4,
              z: 0,
              target_y: 3.1,
              color: "#ef4444",
            },
            {
              id: "h_1",
              kind: "atom",
              x: 0.7,
              y: -1.9,
              z: 0.5,
              color: "#e2e8f0",
            },
          ],
          interactions: [
            {
              from_id: "o_1",
              to_id: "h_1",
              kind: "bond",
              label: "O-H covalent bond",
              color: "#38bdf8",
            },
          ],
          metrics: { enthalpy_kj: -285.8 },
        },
        "2026-11-26T12:00:02Z"
      ),
    ];

    const derived = deriveSimulationState(events);
    expect(derived.environment?.scale).toBe("molecular");
    expect(derived.environment?.simulation_mode).toBe("chemistry");
    expect(derived.environment?.laws).toEqual(["conservation_of_mass", "stoichiometry"]);
    expect(derived.environment?.default_actor_kind).toBe("molecule");
    expect(isVolumetricEnvironment(derived.environment)).toBe(true);

    const snap = resolveFrameSnapshot(
      derived,
      0,
      [makeAgent("agt_chem", "Nadia")],
      new Map()
    );
    expect(snap.actorTargets.get("agt_chem")?.actor_kind).toBe("molecule");
    expect(snap.actorTargets.get("agt_chem")?.y).toBe(2.8);
    expect(snap.entities[0]?.target_y).toBe(3.1);
    expect(snap.interactions[0]?.kind).toBe("bond");
  });

  it("defaults simulation actors to organic roam exploration", () => {
    const events: EventItem[] = [
      makeEvent(
        "e_roam_env",
        "simulation_environment",
        "orriven",
        "Island Roam Arena",
        {
          title: "Human Island Observation",
          biome: "island",
          default_actor_kind: "humanoid",
          orriven_mode: "anchor",
          zones: [{ id: "beach", label: "Beach", x: 1.0, y: 0, z: 1.0, radius: 1.2 }],
          structures: [],
        },
        "2026-11-27T02:00:00Z"
      ),
    ];
    const derived = deriveSimulationState(events);
    const snap = resolveFrameSnapshot(derived, 0, [makeAgent("agt_1", "Drift")], new Map());
    expect(snap.actorTargets.get("agt_1")?.behavior).toBe("roam");
    expect(snap.actorTargets.get("agt_1")?.actor_kind).toBe("humanoid");
    expect(snap.actorTargets.has("orriven")).toBe(false);
  });

  it("extracts ordered multi-series numeric telemetry across simulation ticks", () => {
    const events: EventItem[] = [
      makeEvent(
        "s1",
        "simulation_step",
        "agt_1",
        "Tick 1",
        { tick: 1, metrics: { prey: 42, predators: 8, label: "stable" } },
        "2026-11-27T02:10:00Z"
      ),
      makeEvent(
        "s2",
        "simulation_finding",
        "orriven",
        "Perturbation",
        { kind: "overseer", metrics: { prey: 35, temp_c: 29 } },
        "2026-11-27T02:10:05Z"
      ),
    ];
    const extracted = extractSimulationMetricSeries(events);
    expect(extracted.ticks).toEqual(["T1", "T2"]);
    expect(extracted.series.map((s) => s.name)).toEqual(["prey", "predators", "temp_c"]);
    expect(extracted.series[0]?.data).toEqual([42, 35]);
    expect(extracted.series[1]?.data).toEqual([8, null]);
  });

  it("generates displaced terrain geometry with BVH, Yuka obstacle steering, and scalar field grids", () => {
    const islandEnv = {
      title: "Terrain Isle",
      biome: "island" as const,
      ground_style: "ocean_island" as const,
      floor_radius: 7.0,
      terrain_seed: 77,
      terrain_roughness: 0.45,
      accent_color: "#2ec4b6",
      ambient_color: "#1a3b2b",
      orriven_mode: "anchor" as const,
      zones: [],
      structures: [{ id: "r1", shape: "rock", x: 1.0, y: 0, z: 0.0, scale: 1.4, color: "#64748b" }],
    };

    expect(sampleTerrainElevation(islandEnv, 0, 0)).toBeGreaterThan(
      sampleTerrainElevation(islandEnv, 6.0, 6.0)
    );
    expect(
      sampleTerrainElevation({ ...islandEnv, ground_style: "grid_floor" }, 1.2, 2.4)
    ).toBe(0);

    const geo = createTerrainSurfaceGeometry(islandEnv, false);
    expect((geo as unknown as { boundsTree?: unknown }).boundsTree).toBeDefined();
    geo.dispose();

    const obstacles = buildObstacleEntities(islandEnv.structures);
    expect(obstacles).toHaveLength(1);
    const rig = createYukaActorRig([0, 0, 0], obstacles, 1);
    rig.arrive.target.set(3.0, 0, 0);
    rig.vehicle.update(0.05);
    expect(rig.vehicle.position.length()).toBeGreaterThan(0);

    const fieldEvents: EventItem[] = [
      makeEvent(
        "fe_1",
        "simulation_step",
        "orriven",
        "Field tick",
        {
          tick: 1,
          field_grid: [
            [0.2, 0.8],
            [0.4, 0.6],
          ],
          metrics: { mean_fertility: 0.5 },
        },
        "2026-11-28T10:00:00Z"
      ),
    ];
    const derived = deriveSimulationState(fieldEvents);
    const snap = resolveFrameSnapshot(derived, 0, [], new Map());
    expect(snap.fieldGrid).toEqual([
      [0.2, 0.8],
      [0.4, 0.6],
    ]);
  });

  it("supports standalone SimulationEventRecord events using created_at without chat instances", () => {
    const standaloneEvents: SimulationEventLike[] = [
      {
        event_id: "se_1",
        sim_id: "sim_abc",
        event_type: "simulation_environment",
        source_id: "simulation",
        summary: "Orbital 3-body chamber",
        payload: {
          title: "Three-Body Orbit",
          biome: "orbital_space",
          ground_style: "space_void",
          terrain_shape: "sphere",
          scale: "planetary",
          simulation_mode: "nbody",
          accent_color: "#38bdf8",
          ambient_color: "#05070e",
          orriven_mode: "anchor",
          zones: [],
          structures: [],
        },
        created_at: "2026-11-28T17:00:00Z",
      },
      {
        event_id: "se_2",
        sim_id: "sim_abc",
        event_type: "simulation_step",
        source_id: "simulation",
        summary: "Tick 1 orbital integration",
        payload: {
          tick: 1,
          entities: [
            { id: "star_a", label: "Alpha", kind: "star", x: -2, y: 0, z: 0, vx: 0, vy: 0, vz: 0.9 },
            { id: "star_b", label: "Beta", kind: "planet", x: 2, y: 0, z: 0, vx: 0, vy: 0, vz: -0.9 },
          ],
          metrics: { total_energy: -0.42, active_entities: 2 },
        },
        created_at: "2026-11-28T17:00:01Z",
      },
    ];
    const derived = deriveSimulationState(standaloneEvents);
    expect(derived.environment?.biome).toBe("orbital_space");
    expect(derived.frames).toHaveLength(1);
    const snap = resolveFrameSnapshot(derived, 0);
    expect(snap.entities).toHaveLength(2);
    const chartData = extractSimulationMetricSeries(standaloneEvents);
    expect(chartData.ticks).toEqual(["T1"]);
    expect(chartData.series[0]?.name).toBe("total_energy");
  });

  it("propagates view_mode, draw_2d primitives, custom_hud, and entity asset bindings", () => {
    const events: EventItem[] = [
      makeEvent(
        "se_hud",
        "simulation_environment",
        "orriven",
        "Hybrid workspace built",
        {
          title: "Hybrid Reactor",
          biome: "custom",
          view_mode: "hybrid",
          draw_2d: [{ type: "circle", x: 0, y: 0, r: 1.5, color: "#38bdf8" }],
          custom_hud: {
            theme: { preset: "cyber" },
            panels: [
              {
                id: "deck",
                title: "Reactor Menu",
                anchor: "top-right",
                controls: [{ id: "pulse", type: "button", label: "Trigger Pulse" }],
              },
            ],
          },
          orriven_mode: "anchor",
          zones: [],
          structures: [],
        },
        "2026-11-28T18:00:00Z"
      ),
      makeEvent(
        "se_step",
        "simulation_step",
        "orriven",
        "Tick 1",
        {
          tick: 1,
          draw_2d: [{ type: "arrow", x: 0, y: 0, x2: 1.2, y2: 0.4, stroke: "#2ec4b6" }],
          entities: [
            {
              id: "drone_1",
              kind: "drone",
              x: 1,
              y: 0,
              z: -1,
              color: "#2ec4b6",
              scale: 1,
              model_url: "/api/simulations/sim_x/assets/drone.glb",
            },
          ],
          metrics: { flux: 2.5 },
        },
        "2026-11-28T18:00:01Z"
      ),
    ];

    const derived = deriveSimulationState(events);
    expect(derived.environment?.view_mode).toBe("hybrid");
    expect(derived.environment?.draw_2d).toHaveLength(1);
    expect(derived.environment?.custom_hud?.panels?.[0]?.title).toBe("Reactor Menu");
    expect(derived.frames[0]?.draw_2d).toHaveLength(1);
    expect(derived.frames[0]?.entities[0]?.model_url).toContain("drone.glb");
  });

  it("propagates spatial_scopes, entity_schemas, rule env patches, and filters entities by active_scope", () => {
    const events: EventItem[] = [
      makeEvent(
        "se_sc1",
        "simulation_environment",
        "orriven",
        "Layered world",
        {
          title: "Primordial World",
          biome: "custom",
          active_scope: "cellular",
          background: "#04121c",
          entity_schemas: {
            cell: {
              kind: "cell",
              attributes: [{ name: "integrity", type: "number", min: 0, max: 100 }],
            },
          },
          spatial_scopes: {
            molecular: {
              scope_id: "molecular",
              label: "Primordial Soup",
              scale_unit: "nm",
              entity_kinds: ["molecule"],
              environment: { temperature: 85, medium: "liquid" },
            },
            cellular: {
              scope_id: "cellular",
              label: "Membrane Colony",
              parent_scope: "molecular",
              scale_unit: "um",
              entity_kinds: ["cell"],
              environment: { nutrients: 0.9, medium: "membrane" },
            },
          },
          orriven_mode: "anchor",
          zones: [],
          structures: [],
        },
        "2026-11-28T20:00:00Z"
      ),
      makeEvent(
        "se_sc_step",
        "simulation_step",
        "orriven",
        "Tick 1",
        {
          tick: 1,
          environment_patch: { ambient_color: "#220a0a" },
          scope_environments: {
            molecular: { temperature: 112, medium: "steam" },
            cellular: { nutrients: 0.85, medium: "membrane" },
          },
          entities: [
            { id: "m1", kind: "molecule", scope_id: "molecular", x: 0, y: 0, z: 0, color: "#38bdf8", scale: 0.8 },
            { id: "c1", kind: "cell", scope_id: "cellular", x: 1, y: 0, z: 1, color: "#34d399", scale: 1.0 },
          ],
          interactions: [
            { from_id: "m1", to_id: "m1", kind: "bond", color: "#38bdf8" },
            { from_id: "c1", to_id: "c1", kind: "reaction", color: "#34d399" },
          ],
          metrics: { entity_count: 1 },
        },
        "2026-11-28T20:00:01Z"
      ),
    ];

    const derived = deriveSimulationState(events);
    expect(derived.environment?.active_scope).toBe("cellular");
    expect(derived.environment?.background).toBe("#04121c");
    expect(derived.environment?.ambient_color).toBe("#220a0a");
    expect(derived.environment?.entity_schemas?.cell?.kind).toBe("cell");
    expect(derived.environment?.spatial_scopes?.molecular?.environment.medium).toBe("steam");

    const snap = resolveFrameSnapshot(derived, 0);
    expect(snap.entities.map((e) => e.id)).toEqual(["c1"]);
    expect(snap.interactions).toHaveLength(1);
    expect(snap.interactions[0]?.from_id).toBe("c1");
  });
});

describe("SimulationWorld dynamic assets & procedural terrain", () => {
  it("derives environment and step-level asset_catalog, zones, structures, elevation_grid, surface_grid", () => {
    const events: SimulationEventLike[] = [
      {
        event_id: "e1",
        event_type: "simulation_environment",
        source_id: "orriven",
        summary: "Dynamic world",
        payload: {
          title: "Dynamic Kingdoms",
          biome: "ecosystem",
          floor_radius: 6,
          scene_rx: 6,
          scene_rz: 6,
          asset_catalog: {
            knight_v1: {
              asset_id: "knight_v1",
              color: "#38bdf8",
              scale: 1.1,
              mesh_parts: [{ id: "body", shape: "capsule", args: [0.14, 0.3] }],
              vector_2d: [{ shape: "star", r: 0.4, fill: "#38bdf8" }],
            },
          },
          zones: [{ id: "z1", label: "North", x: 0, y: 0, z: -2, radius: 2, color: "#38bdf8" }],
          structures: [{ id: "s1", shape: "tower", x: 1, y: 0, z: 1, scale: 1, color: "#94a3b8" }],
        },
        timestamp: "2026-11-28T10:00:00Z",
      },
      {
        event_id: "e2",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "Tick 1 border & species shift",
        payload: {
          tick: 1,
          entities: [
            { id: "u1", kind: "unit", asset_id: "knight_v2", x: 0, y: 0, z: 0, color: "#f97316", scale: 1.2, rotation_y: 0.7 },
          ],
          asset_catalog: {
            knight_v1: {
              asset_id: "knight_v1",
              color: "#38bdf8",
              mesh_parts: [{ id: "body", shape: "capsule", args: [0.14, 0.3] }],
            },
            knight_v2: {
              asset_id: "knight_v2",
              parent_asset_id: "knight_v1",
              color: "#f97316",
              scale: 1.4,
              mesh_parts: [{ id: "body", shape: "octahedron", args: [0.24] }],
            },
          },
          zones: [
            {
              id: "z1",
              label: "Expanded North",
              x: 0,
              y: 0,
              z: -2,
              radius: 2.5,
              color: "#f97316",
              points: [[-2, -4], [2, -4], [2.5, 0], [-2.5, 0]],
              border_style: "dashed",
              fill_opacity: 0.25,
            },
          ],
          structures: [
            { id: "s1", shape: "tower", x: 1, y: 0, z: 1, scale: 1.5, color: "#f97316" },
            { id: "s2", shape: "wall", x: 0, y: 0, z: 0, points: [[-2, 0], [0, 0.5], [2, 0]], scale: 1, color: "#cbd5e1" },
          ],
          elevation_grid: [
            [0, 0, 0],
            [0, 1.2, 0],
            [0, 0, 0],
          ],
          surface_grid: [
            ["#112233", "#112233"],
            ["#445566", "#778899"],
          ],
          terrain_palette: ["#102030", "#305070", "#90b0d0"],
        },
        timestamp: "2026-11-28T10:00:05Z",
      },
    ];

    const derived = deriveSimulationState(events);
    expect(derived.environment?.asset_catalog?.knight_v2?.color).toBe("#f97316");
    expect(derived.environment?.zones[0].points).toHaveLength(4);
    expect(derived.environment?.structures).toHaveLength(2);
    expect(derived.environment?.elevation_grid?.[1][1]).toBe(1.2);
    expect(derived.environment?.surface_grid?.[1][1]).toBe("#778899");
    expect(derived.environment?.terrain_palette).toEqual(["#102030", "#305070", "#90b0d0"]);
    expect(derived.frames[0]?.asset_catalog?.knight_v2).toBeDefined();
    expect(derived.frames[0]?.entities[0]?.rotation_y).toBeCloseTo(0.7);
  });

  it("samples custom elevation_grid bilinearly and applies surface_grid vertex colors", () => {
    const env = {
      title: "Custom Heightfield",
      biome: "ecosystem" as const,
      floor_radius: 4,
      scene_rx: 4,
      scene_rz: 4,
      accent_color: "#2ec4b6",
      ambient_color: "#0f1722",
      orriven_mode: "anchor" as const,
      zones: [],
      structures: [],
      elevation_grid: [
        [0, 0, 0],
        [0, 2, 0],
        [0, 0, 0],
      ],
      surface_grid: [
        ["#ff0000", "#ff0000"],
        ["#ff0000", "#ff0000"],
      ],
    };

    expect(sampleTerrainElevation(env, 0, 0)).toBeCloseTo(2, 3);
    expect(sampleTerrainElevation(env, 2, 0)).toBeCloseTo(1, 3);
    expect(sampleTerrainElevation(env, -4, -4)).toBeCloseTo(0, 3);

    const geo = createTerrainSurfaceGeometry(env, false);
    const colAttr = geo.attributes.color;
    expect(colAttr.count).toBeGreaterThan(10);
    // Custom pure-red surface_grid should drive red channel >> blue/green across surface vertices
    let sumR = 0;
    let sumG = 0;
    for (let i = 0; i < Math.min(20, colAttr.count); i += 1) {
      sumR += colAttr.getX(i);
      sumG += colAttr.getY(i);
    }
    expect(sumR).toBeGreaterThan(sumG * 4);
    geo.dispose();
  });

  it("resolves catalog blueprints vs uploaded models cleanly in resolveVisualSpec", () => {
    const catalog = {
      species_a: {
        asset_id: "species_a",
        color: "#10b981",
        scale: 1.5,
        mesh_parts: [{ id: "wing", shape: "box" as const, animate: "flap_l" as const }],
        vector_2d: [{ shape: "polygon" as const, points: [[0, -0.5], [0.5, 0.5], [-0.5, 0.5]] }],
      },
    };
    const resolvedFromCatalog = resolveVisualSpec({ asset_id: "species_a", scale: 1 }, catalog);
    expect(resolvedFromCatalog.color).toBe("#10b981");
    expect(resolvedFromCatalog.scale).toBe(1.5);
    expect(resolvedFromCatalog.meshParts?.[0].animate).toBe("flap_l");
    expect(resolvedFromCatalog.vector2d).toHaveLength(1);

    const resolvedUploaded = resolveVisualSpec(
      { asset_id: "species_a", model_url: "/api/simulations/s1/assets/user.glb", color: "#ffffff", scale: 2 },
      catalog
    );
    expect(resolvedUploaded.modelUrl).toBe("/api/simulations/s1/assets/user.glb");
    expect(resolvedUploaded.scale).toBe(2);
    expect(resolvedUploaded.color).toBe("#ffffff");
  });
});

describe("SimulationWorld historical snapshots and fork branching", () => {
  it("reconstructs per-frame environment snapshots when scrubbing timeline", () => {
    const events: SimulationEventLike[] = [
      {
        event_id: "e1",
        event_type: "simulation_environment",
        source_id: "orriven",
        summary: "Realm T0",
        payload: {
          title: "Morphing Realm",
          biome: "ecosystem",
          floor_radius: 5,
          zones: [{ id: "z1", label: "Zone A", x: 0, y: 0, z: 0, radius: 1.2, color: "#38bdf8" }],
          elevation_grid: [
            [0, 0],
            [0, 0],
          ],
        },
        timestamp: "2026-11-28T11:00:00Z",
      },
      {
        event_id: "e2",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "Tick 1",
        payload: {
          tick: 1,
          entities: [{ id: "a1", kind: "unit", x: 0, y: 0, z: 0, color: "#38bdf8", scale: 1 }],
          zones: [{ id: "z1", label: "Zone Tick 1", x: 0, y: 0, z: 0, radius: 1.5, color: "#38bdf8" }],
        },
        timestamp: "2026-11-28T11:00:02Z",
      },
      {
        event_id: "e3",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "Tick 2",
        payload: {
          tick: 2,
          entities: [{ id: "a1", kind: "unit", x: 1, y: 0, z: 1, color: "#f97316", scale: 1.3 }],
          zones: [{ id: "z1", label: "Zone Tick 2", x: 0, y: 0, z: 0, radius: 3.0, color: "#f97316" }],
        },
        timestamp: "2026-11-28T11:00:04Z",
      },
    ];

    const derived = deriveSimulationState(events);
    const snap0 = resolveFrameSnapshot(derived, 0);
    const snap1 = resolveFrameSnapshot(derived, 1);

    expect(snap0.environment?.zones[0].label).toBe("Zone Tick 1");
    expect(snap0.environment?.zones[0].radius).toBe(1.5);
    expect(snap1.environment?.zones[0].label).toBe("Zone Tick 2");
    expect(snap1.environment?.zones[0].radius).toBe(3.0);
  });

  it("truncates future frames cleanly on forked_at_tick simulation_environment events", () => {
    const events: SimulationEventLike[] = [
      {
        event_id: "f0",
        event_type: "simulation_environment",
        source_id: "orriven",
        summary: "Init",
        payload: { title: "Branching World", biome: "custom", floor_radius: 5 },
        timestamp: "2026-11-28T12:00:00Z",
      },
      {
        event_id: "f1",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "T1",
        payload: { tick: 1, entities: [] },
        timestamp: "2026-11-28T12:00:01Z",
      },
      {
        event_id: "f2",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "T2 old",
        payload: { tick: 2, entities: [] },
        timestamp: "2026-11-28T12:00:02Z",
      },
      {
        event_id: "f3",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "T3 old",
        payload: { tick: 3, entities: [] },
        timestamp: "2026-11-28T12:00:03Z",
      },
      {
        event_id: "f4",
        event_type: "simulation_environment",
        source_id: "orriven",
        summary: "Forked at T1",
        payload: { title: "Branching World", biome: "custom", floor_radius: 5, forked_at_tick: 1 },
        timestamp: "2026-11-28T12:00:04Z",
      },
      {
        event_id: "f5",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "T2 new branch",
        payload: { tick: 2, entities: [] },
        timestamp: "2026-11-28T12:00:05Z",
      },
    ];

    const derived = deriveSimulationState(events);
    expect(derived.frames.map((f) => `${f.tick}:${f.summary}`)).toEqual([
      "1:T1",
      "2:T2 new branch",
    ]);
  });
});

describe("SimulationWorld reset and dynamic scope spawning", () => {
  it("clears prior frames on reset and merges dynamically spawned spatial_scopes from steps", () => {
    const events: SimulationEventLike[] = [
      {
        event_id: "r0",
        event_type: "simulation_environment",
        source_id: "orriven",
        summary: "Initial",
        payload: { title: "Dynamic Scope World", biome: "custom", floor_radius: 5 },
        timestamp: "2026-11-28T13:00:00Z",
      },
      {
        event_id: "r1",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "Old Tick 1",
        payload: { tick: 1, entities: [] },
        timestamp: "2026-11-28T13:00:01Z",
      },
      {
        event_id: "r2",
        event_type: "simulation_environment",
        source_id: "orriven",
        summary: "Reset World",
        payload: {
          title: "Dynamic Scope World",
          biome: "custom",
          floor_radius: 5,
          reset: true,
          spatial_scopes: {
            cell: { scope_id: "cell", label: "Cell", environment: {} },
          },
          active_scope: "cell",
        },
        timestamp: "2026-11-28T13:00:02Z",
      },
      {
        event_id: "r3",
        event_type: "simulation_step",
        source_id: "orriven",
        summary: "Reset Tick 1",
        payload: {
          tick: 1,
          entities: [],
          spatial_scopes: {
            cell: { scope_id: "cell", label: "Cell", environment: {} },
            organism: { scope_id: "organism", label: "Organism", parent_scope: "cell", environment: {} },
          },
        },
        timestamp: "2026-11-28T13:00:03Z",
      },
    ];

    const derived = deriveSimulationState(events);
    expect(derived.frames).toHaveLength(1);
    expect(derived.frames[0].summary).toBe("Reset Tick 1");
    expect(derived.environment?.spatial_scopes?.organism?.parent_scope).toBe("cell");
  });
});
