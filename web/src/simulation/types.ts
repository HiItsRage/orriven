import type {
  CustomHudActionSpec,
  CustomHudControlSpec,
  CustomHudPanelSpec,
  CustomHudSpec,
  CustomHudThemeSpec,
  Draw2DPrimitive,
  SimAssetBlueprint,
  SimEntitySchema,
  SimEntitySchemaAttr,
  SimMeshPartSpec,
  SimObservationLens,
  SimSpatialScope,
  SimSpatialScopeView,
  SimVector2DPartSpec,
  SimulationActorMove,
  SimulationBiome,
  SimulationEntity,
  SimulationEnvironmentSpec,
  SimulationFrame,
  SimulationGroundStyle,
  SimulationInteraction,
  SimulationMode,
  SimulationScale,
  SimulationStructure,
  SimulationTerrainShape,
  SimulationViewMode,
  SimulationZone,
} from "../types/orriven";

export interface SimulationCustomRule {
  rule_id?: string;
  target: string;
  expr: string;
  label?: string;
  when?: string;
  applies_to?: string;
  scope?: string;
  in_scope?: string[];
}

export interface SimulationParamSpec {
  key: string;
  label: string;
  min: number;
  max: number;
  step: number;
  default: number;
  unit?: string;
}

export type {
  CustomHudActionSpec,
  CustomHudControlSpec,
  CustomHudPanelSpec,
  CustomHudSpec,
  CustomHudThemeSpec,
  Draw2DPrimitive,
  SimAssetBlueprint,
  SimEntitySchema,
  SimEntitySchemaAttr,
  SimMeshPartSpec,
  SimObservationLens,
  SimSpatialScope,
  SimSpatialScopeView,
  SimVector2DPartSpec,
  SimulationActorMove,
  SimulationBiome,
  SimulationEntity,
  SimulationEnvironmentSpec,
  SimulationFrame,
  SimulationGroundStyle,
  SimulationInteraction,
  SimulationMode,
  SimulationScale,
  SimulationStructure,
  SimulationTerrainShape,
  SimulationViewMode,
  SimulationZone,
};

export interface SimAssetRecord {
  asset_id: string;
  name: string;
  path: string;
  kind: "image" | "model_3d" | "data";
  mime_type: string;
  size_bytes: number;
  url: string;
  preview_data_url?: string;
  created_at: string;
}

export interface SimWorkspaceFile {
  path: string;
  name: string;
  size_bytes: number;
  kind: "image" | "model_3d" | "data";
  mime_type: string;
  is_text: boolean;
  is_asset: boolean;
  url: string;
  updated_at: string;
}

export interface SimAssetUploadInput {
  name: string;
  mime_type?: string;
  data_url?: string;
  data_base64?: string;
  size_bytes?: number;
}

export interface SimulationEventLike {
  event_id: string;
  task_run_id?: string;
  sim_id?: string;
  event_type: string;
  source_id: string;
  summary: string;
  payload?: Record<string, unknown>;
  timestamp?: string;
  created_at?: string;
}

export type SimulationStatus = "ready" | "running" | "paused";

export interface SimulationRecordEnvironment {
  title?: string;
  description?: string;
  view_mode?: SimulationViewMode;
  biome?: SimulationBiome | string;
  ground_style?: SimulationGroundStyle | string;
  terrain_shape?: SimulationTerrainShape | string;
  scale?: SimulationScale | string;
  simulation_mode?: SimulationMode | string;
  active_systems?: string[];
  laws?: string[];
  parameters?: Record<string, number>;
  custom_rules?: SimulationCustomRule[];
  entity_schemas?: Record<string, SimEntitySchema>;
  observation_lens?: SimObservationLens;
  spatial_scopes?: Record<string, SimSpatialScope>;
  active_scope?: string;
  environment_schema?: Record<string, SimEntitySchemaAttr>;
  environment_state?: Record<string, string | number | boolean>;
  asset_catalog?: Record<string, SimAssetBlueprint>;
  elevation_grid?: number[][];
  surface_grid?: string[][];
  terrain_palette?: string[];
  background?: string;
  draw_2d?: Draw2DPrimitive[];
  custom_hud?: CustomHudSpec;
  [key: string]: unknown;
}

export interface SimulationRecord {
  sim_id: string;
  title: string;
  prompt: string;
  biome: SimulationBiome | string;
  scale: SimulationScale | string;
  simulation_mode: SimulationMode | string;
  status: SimulationStatus;
  current_tick: number;
  workspace_path?: string;
  environment: SimulationRecordEnvironment;
  created_at: string;
  updated_at: string;
}

export interface SimulationMessageRecord {
  message_id: string;
  sim_id: string;
  sim_run_id?: string | null;
  role: "user" | "assistant" | "system";
  content: string;
  assets?: SimAssetRecord[];
  created_at: string;
  pending?: boolean;
}

export interface SimulationLiveStep {
  step_id: string;
  kind: "thinking" | "acting" | "typing";
  label: string;
  status: "running" | "done";
  detail?: string;
}

export interface SimulationLiveTurnState {
  simId: string;
  status: "thinking" | "acting" | "typing";
  steps: SimulationLiveStep[];
  draftReply: string;
}

export interface SimulationRunStep {
  tool: string;
  summary: string;
}

export interface SimulationRunRecord {
  sim_run_id: string;
  sim_id: string;
  prompt: string;
  status: "running" | "completed" | "failed" | "cancelled";
  active_systems: string[];
  summary: string;
  steps: SimulationRunStep[];
  started_at: string;
  finished_at?: string | null;
}

export interface SimulationEventRecord {
  event_id: string;
  sim_id: string;
  tick: number;
  event_type: string;
  source_id: string;
  summary: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface SimulationPreset {
  preset_id: string;
  title: string;
  description: string;
  biome: SimulationBiome;
  ground_style: SimulationGroundStyle;
  terrain_shape: SimulationTerrainShape;
  scale: SimulationScale;
  simulation_mode: SimulationMode;
  active_systems?: string[];
  laws: string[];
  default_actor_kind: string;
  parameters: Record<string, number>;
}

export interface CreateSimulationPayload {
  title?: string;
  prompt?: string;
  preset_id?: string | null;
  biome?: string;
  ground_style?: string;
  terrain_shape?: string;
  scale?: string;
  simulation_mode?: string;
  view_mode?: SimulationViewMode;
  active_systems?: string[];
  laws?: string[];
  parameters?: Record<string, number>;
  default_actor_kind?: string;
  orriven_mode?: "anchor" | "roam" | "inspect" | "orbit";
  seed_entities?: boolean;
  blank?: boolean;
}

export interface UpdateSimulationPayload {
  title?: string;
  status?: SimulationStatus;
  laws?: string[];
}

export interface SimControlPayload {
  action:
    | "step"
    | "update_params"
    | "spawn"
    | "impulse"
    | "brush_field"
    | "fork"
    | "reset"
    | "set_view_mode"
    | "update_hud"
    | "draw_2d"
    | "custom_action"
    | "update_schemas"
    | "remove_rule"
    | "set_lens"
    | "update_scopes"
    | "set_scope"
    | "update_assets"
    | "evolve_asset"
    | "update_entity"
    | "remove_entity";
  ticks?: number;
  at_tick?: number;
  view_mode?: SimulationViewMode;
  parameters?: Record<string, number>;
  active_systems?: string[];
  laws?: string[];
  custom_rule?: { target?: string; expr: string; when?: string; applies_to?: string; scope?: string; in_scope?: string[]; label?: string };
  custom_rules?: SimulationCustomRule[];
  rule_id?: string;
  entity_schemas?: Record<string, SimEntitySchema>;
  remove_kinds?: string[];
  observation_lens?: SimObservationLens;
  spatial_scopes?: Record<string, SimSpatialScope>;
  active_scope?: string;
  scope_id?: string;
  scope?: Partial<SimSpatialScope>;
  remove_scopes?: string[];
  environment?: Record<string, unknown>;
  environment_state?: Record<string, string | number | boolean>;
  environment_schema?: Record<string, SimEntitySchemaAttr>;
  asset_catalog?: Record<string, SimAssetBlueprint>;
  remove_asset_ids?: string[];
  base_asset_id?: string;
  new_asset_id?: string;
  mutations?: Record<string, unknown>;
  rebind_kind?: string;
  rebind_ids?: string[];
  elevation_grid?: number[][];
  surface_grid?: string[][];
  terrain_palette?: string[];
  replace?: boolean;
  custom_hud?: CustomHudSpec;
  draw_2d?: Draw2DPrimitive[];
  merge?: boolean;
  action_id?: string;
  hook?: string;
  value?: unknown;
  clear_rules?: boolean;
  step_after?: boolean;
  id?: string;
  entity_id?: string;
  parent_id?: string;
  x?: number;
  y?: number;
  z?: number;
  vx?: number;
  vy?: number;
  vz?: number;
  dvx?: number;
  dvz?: number;
  kind?: string;
  label?: string;
  mass?: number;
  charge?: number;
  scale?: number;
  rotation_y?: number;
  color?: string;
  asset?: string;
  asset_id?: string;
  model_url?: string;
  sprite_url?: string;
  texture_url?: string;
  mesh_parts?: SimMeshPartSpec[];
  vector_2d?: SimVector2DPartSpec[];
  locked?: boolean;
  state?: Record<string, string | number | boolean>;
  delta?: number;
  radius?: number;
  variation_summary?: string;
}

export interface SimPerturbPayload {
  summary: string;
  zone?: string;
  details?: string;
  structures?: Record<string, unknown>[];
  remove_ids?: string[];
  metrics?: Record<string, unknown>;
}

export interface SimulationDetailResponse {
  simulation: SimulationRecord;
  events: SimulationEventRecord[];
  messages: SimulationMessageRecord[];
  runs: SimulationRunRecord[];
  assets?: SimAssetRecord[];
  files?: SimWorkspaceFile[];
}

export interface SimulationControlResponse {
  status: string;
  simulation: SimulationRecord;
  events: SimulationEventRecord[];
}
