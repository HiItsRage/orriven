export type NavSection =
  | "overview"
  | "simulation"
  | "tasks"
  | "agents"
  | "changes"
  | "memory"
  | "skills"
  | "telemetry"
  | "metrics"
  | "settings";

export type ThemeMode = "dark" | "light";

export type PermissionProfileId = "full" | "coding" | "strict" | "custom";

export interface SetupStateInfo {
  completed: boolean;
  completed_at: string | null;
  completed_via: "cli" | "web" | null;
  permission_profile: PermissionProfileId;
  acknowledged_risk: boolean;
}

export interface PermissionProfileInfo {
  id: PermissionProfileId;
  label: string;
  description: string;
  default_autonomy: "auto" | "guarded" | "copilot";
  sandbox: Partial<SandboxSettingsInfo>;
}

export interface EnvironmentChecksInfo {
  llm_ready: boolean;
  configured_providers: string[];
  git_available: boolean;
  git_path: string | null;
  docker_available: boolean;
  docker_path: string | null;
  mcp_sdk: boolean;
  github_auth: boolean;
  config_exists: boolean;
  env_exists: boolean;
}

export interface SetupStatusPayload extends SetupStateInfo {
  needs_onboarding: boolean;
  permission_profiles: PermissionProfileInfo[];
  checks: EnvironmentChecksInfo;
}

export interface HealthInfo {
  status: string;
  version: string;
  schema_version: number;
  default_project_root: string;
  configured_providers: string[];
  architect_model: string;
  default_autonomy?: "auto" | "guarded" | "copilot";
  sandbox_mode?: "local" | "docker";
  needs_onboarding?: boolean;
  setup?: SetupStateInfo;
}

export interface TaskRunItem {
  task_run_id: string;
  goal: string;
  domain: string;
  project_root: string;
  workspace_mode: string;
  autonomy: string;
  status: string;
  budget_usd: number;
  spent_usd: number;
  total_tokens: number;
  created_at: string;
}

export interface TaskNodeItem {
  node_id: string;
  title: string;
  category: string;
  description: string;
  depends_on?: string[];
  expected_artifacts?: string[];
  acceptance_criteria?: string[];
  assigned_instance_id: string | null;
  assigned_group_id?: string | null;
  status: string;
}

export interface AgentBlueprintItem {
  blueprint_id: string;
  name: string;
  chosen_name: string;
  identity_statement: string;
  version: number;
  parent_blueprint_id: string | null;
  category: string;
  tags: string[];
  lifecycle_state: string;
  pinned: boolean;
  runs_count: number;
  ema_score: number;
  bayesian_rating: number;
  calibration_score: number;
}

export interface AgentGroupItem {
  group_id: string;
  name: string;
  category: string;
  topology: string;
  member_instance_ids: string[];
}

export interface AgentInstanceItem {
  instance_id: string;
  blueprint_id: string;
  group_id: string | null;
  display_name: string;
  category: string;
  access_tier?: string;
  model_tier?: string;
  role_label?: string;
  shared_folders?: string[];
  workspace_path: string;
  status: string;
}

export interface FolderGrantItem {
  grant_id: string;
  task_run_id: string;
  owner_agent_id: string;
  target_id: string;
  rel_path: string;
  permission: "read" | "write";
  granted_by: string;
  created_at: string;
}

export interface ReassignmentItem {
  request_id: string;
  source_instance_id: string;
  source_node_id: string;
  request_type: string;
  reason: string;
  recommended_category: string | null;
  status: string;
}

export interface CognitiveStateItem {
  instance_id: string;
  chosen_name: string;
  current_phase: string;
  working_beliefs: string[];
  epistemic_confidence: number;
  role_fit_score: number;
  cognitive_load: number;
  drift_count: number;
  identified_gaps?: string[];
  updated_at?: string;
}

export interface MessageItem {
  message_id: string;
  sender_id: string;
  recipient_id: string;
  sender_name?: string | null;
  recipient_name?: string | null;
  kind: string;
  summary: string;
  body: string;
  timestamp: string;
}

export interface FileDeltaItem {
  path: string;
  change_type: string;
  additions: number;
  deletions: number;
}

export interface ChangeProposalItem {
  proposal_id: string;
  task_run_id: string;
  task_node_id: string;
  author_agent_id: string;
  summary: string;
  files_changed: FileDeltaItem[];
  verification_claims: string[];
  patch_text: string;
  status: string;
  reviewer_notes: string | null;
}

export interface EvaluationItem {
  eval_id: string;
  task_node_id: string;
  agent_instance_id: string;
  blueprint_id?: string;
  deterministic_score?: number | null;
  judge_score?: number;
  governance_score?: number;
  efficiency_score?: number;
  composite_score: number;
  verdict: string;
  evidence: string[];
  failure_tags?: string[];
  created_at: string;
}

export interface EventItem {
  event_id: string;
  task_run_id: string;
  event_type: string;
  source_id: string;
  summary: string;
  payload?: Record<string, unknown>;
  timestamp: string;
}

export interface NeuroSignalItem {
  target_scope?: "global" | "group" | "instance";
  target_id?: string | null;
  exploration_gain: number;
  precision_rigor: number;
  attention_priority: number;
  inhibitory_damping: number;
  directive_note: string | null;
}

export interface RunDetailPayload {
  run: TaskRunItem;
  nodes: TaskNodeItem[];
  groups: AgentGroupItem[];
  instances: AgentInstanceItem[];
  cognitive_states: CognitiveStateItem[];
  messages: MessageItem[];
  proposals: ChangeProposalItem[];
  evaluations: EvaluationItem[];
  reassignments: ReassignmentItem[];
  folder_grants?: FolderGrantItem[];
  events: EventItem[];
  neuro_signal: NeuroSignalItem;
  group_signals?: Record<string, NeuroSignalItem>;
  instance_signals?: Record<string, NeuroSignalItem>;
}

export interface WorkspaceStackProfile {
  detected_stacks: string[];
  detected_tags: string[];
  verification_hints: string[];
  sample_files: string[];
}

export interface SkillSpecItem {
  skill_id: string;
  name: string;
  description: string;
  domains: string[];
  categories: string[];
  tags: string[];
  priority: number;
  source: "builtin" | "user" | "workspace";
  enabled: boolean;
  planner_guidance: string[];
  craft_principles: string[];
  anti_slop_rules: string[];
  verification_checklist: string[];
  body: string;
  file_path: string | null;
}

export interface SkillsPayload {
  skills: SkillSpecItem[];
  stack: WorkspaceStackProfile;
  user_skills_dir: string;
  workspace_skills_dir: string;
}

export interface MemoryPayload {
  recipes: {
    recipe_id: string;
    domain: string;
    category: string;
    title: string;
    trigger_pattern?: string;
    steps?: string[];
    pitfalls_to_avoid?: string[];
    verification_checks?: string[];
    confidence: number;
    success_count: number;
    failure_count?: number;
    last_used_at?: string;
  }[];
  episodes: {
    episode_id: string;
    domain: string;
    goal_summary: string;
    composite_score: number;
    total_cost_usd: number;
  }[];
  antipatterns: {
    antipattern_id: string;
    domain: string;
    category: string;
    title: string;
    failure_tags?: string[];
    avoidance_rule?: string;
    occurrences: number;
    created_at?: string;
  }[];
}

export type SessionSourceType = "local" | "github";

export interface SessionItem {
  session_id: string;
  title: string;
  source_type: SessionSourceType;
  project_root: string;
  focus_file: string | null;
  github_url: string | null;
  github_branch: string | null;
  autonomy: string;
  created_at: string;
  updated_at: string;
  active_run_status?: string | null;
  is_running?: boolean;
}

export interface ChatAttachmentItem {
  attachment_id: string;
  name: string;
  mime_type: string;
  kind: "image" | "text" | "binary";
  size_bytes: number;
  rel_path: string;
  url: string;
  extracted_preview?: string;
  preview_data_url?: string;
}

export interface AttachmentUploadInput {
  name: string;
  mime_type: string;
  data_url: string;
  size_bytes: number;
}

export interface SessionMessageItem {
  message_id: string;
  session_id: string;
  task_run_id: string | null;
  role: "user" | "orriven" | "system";
  content: string;
  attachments?: ChatAttachmentItem[];
  prompt_tokens?: number;
  completion_tokens?: number;
  cost_usd?: number;
  latency_ms?: number;
  model_used?: string;
  is_compacted?: boolean;
  metadata?: Record<string, unknown>;
  created_at: string;
  pending?: boolean;
}

export interface SandboxCommandPayload {
  kind?: string;
  message_id?: string;
  command: string;
  shell: string;
  cwd: string;
  sandbox_mode: string;
  status: "running" | "done" | "blocked";
  exit_code?: number;
  duration_ms?: number;
  stdout?: string;
  stderr?: string;
  timed_out?: boolean;
  agent_name?: string;
}

export interface LLMResilienceStatus {
  cooldowns: {
    model: string;
    kind: string;
    reason: string;
    failures: number;
    remaining_s: number;
    retry_at: string;
  }[];
  recent_events: Record<string, unknown>[];
}

export interface SessionMemoryStatus {
  message_count: number;
  total_chars: number;
  estimated_tokens: number;
  context_window_tokens: number;
  compaction_threshold_tokens: number;
  budget_utilization_pct: number;
  context_utilization_pct: number;
  has_compacted_summary: boolean;
  needs_compaction: boolean;
}

export interface SessionUsageSummary {
  session_id: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  requests: number;
  messages: number;
  runs: number;
  run_tokens: number;
  run_cost_usd: number;
}

export interface ThinkingStepItem {
  step_id: string;
  kind: "thinking" | "tool" | "typing" | "delegating";
  label: string;
  status: "running" | "done";
  detail?: string;
}

export type SessionStreamEvent =
  | { type: "user_saved"; message: SessionMessageItem }
  | {
      type: "compacted";
      compacted_count: number;
      summary_message: SessionMessageItem;
      messages?: SessionMessageItem[];
    }
  | {
      type: "step";
      step_id: string;
      kind: "thinking" | "tool" | "typing" | "delegating";
      label: string;
      status: "running" | "done";
      detail?: string;
    }
  | { type: "typing_delta"; delta: string }
  | ({
      type: "sandbox_command";
      message?: SessionMessageItem;
    } & SandboxCommandPayload)
  | {
      type: "done";
      mode: "chat" | "started" | "steered" | "sandbox_command";
      task_run_id: string | null;
      reply?: string;
      domain?: string;
      message?: SessionMessageItem;
      session_usage?: SessionUsageSummary;
      memory_status?: SessionMemoryStatus;
    }
  | { type: "error"; detail: string };

export interface GitFileChange {
  path: string;
  old_path: string | null;
  index_status: string;
  worktree_status: string;
  status: string;
  status_code: string;
  staged: boolean;
  unstaged: boolean;
  additions: number | null;
  deletions: number | null;
  binary: boolean;
  is_dir: boolean;
}

export interface GitCommitInfo {
  sha: string;
  short_sha: string;
  subject: string;
  body: string;
  author_name: string;
  author_email: string;
  authored_at: string;
  parents: string[];
  refs: string[];
  files_changed: number;
  insertions: number;
  deletions: number;
}

export interface GitStatusInfo {
  is_git_repo: boolean;
  repo_root: string;
  branch: string;
  remote_url: string | null;
  ahead: number;
  behind: number;
  changed_files: string[];
  file_changes: GitFileChange[];
  total_additions: number;
  total_deletions: number;
  staged_count: number;
  unstaged_count: number;
  untracked_count: number;
  recent_commits: GitCommitInfo[];
  branches: string[];
  clean: boolean;
}

export interface GitDiffInfo {
  path: string;
  patch: string;
  original: string;
  modified: string;
  additions: number;
  deletions: number;
  has_staged: boolean;
  has_unstaged: boolean;
  is_untracked: boolean;
  binary: boolean;
  is_dir: boolean;
  truncated: boolean;
}

export interface GitCommitDetail {
  commit: GitCommitInfo;
  files: GitFileChange[];
  patch: string;
  truncated: boolean;
}

export interface GitAuthStatus {
  token_configured: boolean;
  gh_cli_available: boolean;
}

export interface SessionDetailPayload {
  session: SessionItem;
  messages: SessionMessageItem[];
  runs: TaskRunItem[];
  active_run_detail: RunDetailPayload | null;
  git_status: GitStatusInfo;
  session_usage?: SessionUsageSummary;
  memory_status?: SessionMemoryStatus;
}

export interface CompactSessionPayload {
  compacted: boolean;
  compacted_count: number;
  tokens_before: number;
  tokens_after: number;
  used_fallback: boolean;
  messages: SessionMessageItem[];
  memory_status: SessionMemoryStatus;
  session_usage: SessionUsageSummary;
}

export interface SessionFilePayload {
  path: string;
  abs_path: string;
  total_lines: number;
  start_line: number | null;
  end_line: number | null;
  view_start: number;
  view_end: number;
  truncated: boolean;
  lines: { line: number; text: string }[];
  content?: string | null;
}

export interface ProjectFileEntry {
  name: string;
  path: string;
  kind: "dir" | "file";
  size_bytes: number;
  ext: string;
}

export interface ProjectFilesPayload {
  root: string;
  path: string;
  entries: ProjectFileEntry[];
}

export interface ModelUsageStat {
  model: string;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  avg_latency_ms: number;
  avg_tokens_per_sec: number;
}

export interface DailyUsagePoint {
  date: string;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
}

export interface PurposeUsageStat {
  purpose: string;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  avg_latency_ms: number;
}

export interface LLMRequestLogItem {
  request_id: string;
  session_id: string | null;
  task_run_id: string | null;
  purpose: string;
  tier: string;
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  latency_ms: number;
  status: string;
  error: string;
  created_at: string;
}

export interface UsageOverviewPayload {
  days: number;
  totals: {
    calls: number;
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    cost_usd: number;
    avg_latency_ms: number;
    avg_tokens_per_sec: number;
  };
  models: ModelUsageStat[];
  daily: DailyUsagePoint[];
  by_purpose: PurposeUsageStat[];
  top_runs: {
    task_run_id: string;
    session_id: string | null;
    goal: string;
    domain: string;
    status: string;
    total_tokens: number;
    spent_usd: number;
    budget_usd: number;
    created_at: string;
  }[];
  recent_requests: LLMRequestLogItem[];
}

export interface BenchmarkModelResult {
  model: string;
  status: "ok" | "error" | "timeout";
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  latency_ms: number;
  tokens_per_sec: number;
  output: string;
  matched_expected: boolean | null;
  error: string | null;
}

export interface BenchmarkRunRecord {
  benchmark_id: string;
  prompt: string;
  system_prompt: string;
  expected_substring: string | null;
  models: string[];
  results: BenchmarkModelResult[];
  fastest_model: string | null;
  cheapest_model: string | null;
  passed_count: number;
  total_models: number;
  created_at: string;
}

export interface BenchmarkHistoryPayload {
  default_models: string[];
  recent: BenchmarkRunRecord[];
}

export interface FsRootItem {
  label: string;
  path: string;
}

export interface FsEntryItem {
  name: string;
  path: string;
  kind: "dir" | "file";
  is_git_repo: boolean;
}

export interface FsListPayload {
  current_path: string;
  parent_path: string | null;
  roots: FsRootItem[];
  entries: FsEntryItem[];
}

export interface ProviderSpecItem {
  id: string;
  label: string;
  category: "cloud" | "inference" | "enterprise" | "local" | "custom";
  aliases: string[];
  api_key_env: string | null;
  alias_key_envs: string[];
  api_base_env: string | null;
  default_api_base: string | null;
  requires_api_key: boolean;
  architect_model: string;
  specialist_model: string;
  fast_model: string;
  configured: boolean;
  notes: string;
}

export interface TierModelProfileItem {
  model: string;
  temperature: number;
  max_tokens: number;
  api_base: string | null;
  api_key_env: string | null;
  api_version: string | null;
}

export interface LLMSettingsInfo {
  architect: TierModelProfileItem;
  specialist: TierModelProfileItem;
  fast_worker: TierModelProfileItem;
  embedding_model: string;
  request_timeout_s: number;
  cross_tier_failover?: boolean;
}

export interface SandboxSettingsInfo {
  mode: "local" | "docker";
  command_timeout_s: number;
  max_output_bytes: number;
  docker_image: string;
  docker_network_disabled: boolean;
  allow_pc_access: boolean;
  allow_pc_exec: boolean;
  allow_pc_desktop: boolean;
  allow_mcp: boolean;
  internet_enabled?: boolean;
  browser_enabled: boolean;
  browser_engine: "auto" | "chromium" | "mozilla";
  browser_remote_url: string | null;
  browser_headless: boolean;
  browser_lock_user_input?: boolean;
  browser_lock_mode?: "auto" | "full" | "page" | "off";
  browser_executable: string | null;
  browser_profile_dir: string | null;
  browser_close_on_exit: boolean | null;
}

export interface BrowserTabItem {
  tab_id: string;
  window_id?: string;
  title: string;
  url: string;
  owner_id?: string;
  owner_name: string;
  note: string;
  exclusive?: boolean;
  user_locked?: boolean;
  task_run_id?: string;
}

export interface BrowserWindowItem {
  window_id: string;
  title: string;
  browser: string;
  engine: string;
  owned_by_orriven: boolean;
  user_locked: boolean;
  lock_mode: string;
  owner_id: string;
  owner_name: string;
  note: string;
  bounds: Record<string, unknown>;
  tab_ids: string[];
  active_tab_id: string;
  tabs: BrowserTabItem[];
  task_run_id?: string;
}

export interface BrowserStatePayload {
  connected: boolean;
  browser: string;
  engine: string;
  windows: BrowserWindowItem[];
  tabs: BrowserTabItem[];
  locked_count: number;
}

export interface CoordinatorSettingsInfo {
  autonomy: "auto" | "guarded" | "copilot";
  max_replan_cycles: number;
  max_total_nodes: number;
  max_comms_hops: number;
  exploration_rate: number;
  default_budget_usd: number;
}

export interface ApiKeyStatusItem {
  env_var: string;
  label: string;
  configured: boolean;
  masked: string | null;
}

export interface SettingsPayload {
  llm: LLMSettingsInfo;
  sandbox: SandboxSettingsInfo;
  coordinator: CoordinatorSettingsInfo;
  server: { host: string; port: number };
  setup?: SetupStateInfo;
  needs_onboarding?: boolean;
  permission_profiles?: PermissionProfileInfo[];
  checks?: EnvironmentChecksInfo;
  paths: {
    home_dir: string;
    config_path: string;
    db_path: string;
    default_project_root: string;
  };
  providers: ProviderSpecItem[];
  configured_providers: string[];
  api_keys: ApiKeyStatusItem[];
}

export interface MCPServerItem {
  name: string;
  transport: "stdio" | "streamable_http" | "sse";
  command: string | null;
  args: string[];
  url: string | null;
  env_keys: string[];
  header_keys: string[];
  disabled: boolean;
  category: string;
  notes: string;
}

export interface MCPPresetItem {
  id: string;
  label: string;
  category: string;
  transport: "stdio" | "streamable_http" | "sse";
  notes: string;
}

export interface MCPListPayload {
  sdk_available: boolean;
  servers: MCPServerItem[];
  presets: MCPPresetItem[];
}

export interface DiscoveredModelItem {
  id: string;
  raw_id: string;
  provider: string;
  provider_label: string;
  kind: "chat" | "embedding";
  source: "live" | "preset";
  latency_ms?: number | null;
}

export interface DiscoveredProviderStatus {
  provider: string;
  label: string;
  connected: boolean;
  source: "live" | "preset" | "offline";
  count: number;
  error: string | null;
}

export interface ProviderModelsPayload {
  models: DiscoveredModelItem[];
  providers: DiscoveredProviderStatus[];
}

export type SimulationBiome =
  | "sanctum"
  | "island"
  | "research_lab"
  | "ecosystem"
  | "urban_grid"
  | "cyber_network"
  | "orbital_space"
  | "warehouse_swarm"
  | "custom";

export type SimulationGroundStyle =
  | "terrain"
  | "ocean_island"
  | "grid_floor"
  | "urban_pavement"
  | "space_void"
  | "water_basin"
  | "quantum_field"
  | "reaction_vessel";

export type SimulationTerrainShape = "circle" | "rectangle" | "rounded_rect" | "sphere";

export type SimulationScale =
  | "quantum"
  | "atomic"
  | "molecular"
  | "cellular"
  | "organism"
  | "human_scale"
  | "planetary"
  | "cosmic"
  | "abstract";

export type SimulationMode =
  | "physics"
  | "chemistry"
  | "biological"
  | "ecological"
  | "social"
  | "historical"
  | "economic"
  | "observational"
  | "fictional";

export interface SimParamSpec {
  key: string;
  label: string;
  min: number;
  max: number;
  step: number;
  default: number;
  unit?: string;
}

export interface SimCustomRuleSpec {
  id?: string;
  rule_id?: string;
  target: string;
  expr: string;
  label?: string;
  when?: string;
  applies_to?: string;
  scope?: string;
  in_scope?: string[];
}

export type SimulationActorBehavior =
  | "goto"
  | "patrol"
  | "orbit"
  | "wander"
  | "roam"
  | "idle";

export type SimulationViewMode = "3d" | "2d" | "hybrid";

export interface Draw2DPrimitive {
  type:
    | "rect"
    | "circle"
    | "ellipse"
    | "line"
    | "polyline"
    | "polygon"
    | "arc"
    | "arrow"
    | "text"
    | "badge"
    | "grid"
    | "heatmap"
    | "trail"
    | "sprite";
  x?: number;
  y?: number;
  x2?: number;
  y2?: number;
  r?: number;
  rx?: number;
  ry?: number;
  w?: number;
  h?: number;
  start_angle?: number;
  end_angle?: number;
  color?: string;
  fill?: string;
  stroke?: string;
  line_width?: number;
  opacity?: number;
  label?: string;
  text?: string;
  font_size?: number;
  points?: number[][];
  grid?: number[][];
  sprite_url?: string;
  asset?: string;
  rotation?: number;
}

export interface CustomHudThemeSpec {
  preset?: "workbench" | "glass" | "tactical" | "parchment" | "cyber" | "minimal";
  accent_color?: string;
  surface_bg?: string;
  border_color?: string;
  text_color?: string;
  font_family?: "sans" | "mono" | "serif";
  border_radius?: "none" | "sm" | "md" | "lg" | "full";
  backdrop_blur?: boolean;
}

export interface CustomHudChromeSpec {
  hide_default_chrome?: boolean;
  show_playback?: boolean;
  show_rules?: boolean;
  show_sandbox?: boolean;
  show_metrics?: boolean;
  show_inspector?: boolean;
  auto_step?: boolean;
  step_interval_ms?: number;
  step_ticks?: number;
}

export interface CustomHudActionSpec {
  kind:
    | "step"
    | "update_params"
    | "update_env"
    | "perturb"
    | "spawn"
    | "update_entity"
    | "remove_entity"
    | "set_view_mode"
    | "set_scope"
    | "set_lens"
    | "evolve_asset"
    | "update_assets"
    | "update_rules"
    | "run_hook";
  ticks?: number;
  parameters?: Record<string, number>;
  environment_state?: Record<string, string | number | boolean>;
  target_scope?: string;
  observation_lens?: SimObservationLens;
  summary?: string;
  zone?: string;
  view_mode?: SimulationViewMode;
  scope_id?: string;
  hook?: string;
  action_id?: string;
  value?: unknown;
  entity?: Record<string, unknown>;
  entity_id?: string;
  base_asset_id?: string;
  new_asset_id?: string;
  mutations?: Record<string, unknown>;
  rebind_kind?: string;
  rebind_ids?: string[];
  asset_catalog?: Record<string, SimAssetBlueprint>;
  custom_rule?: { target?: string; expr: string; when?: string; applies_to?: string; scope?: string; label?: string };
  rule_id?: string;
  step_after?: boolean;
}

export interface CustomHudControlSpec {
  id: string;
  type:
    | "button"
    | "slider"
    | "toggle"
    | "select"
    | "input"
    | "metric"
    | "badge"
    | "image"
    | "text"
    | "submenu"
    | "table";
  label?: string;
  variant?: "primary" | "secondary" | "danger" | "ghost";
  param_key?: string;
  env_key?: string;
  entity_attr?: string;
  metric_key?: string;
  input_type?: "text" | "number" | "color";
  placeholder?: string;
  step_after?: boolean;
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  default?: number | boolean | string;
  options?: { value: string; label: string; description?: string }[];
  columns?: string[];
  rows?: (
    | string
    | number
    | boolean
    | (string | number | boolean | null)[]
    | Record<string, unknown>
  )[];
  collapsible?: boolean;
  open_by_default?: boolean;
  content?: string;
  asset_url?: string;
  icon_asset?: string;
  color?: string;
  action?: CustomHudActionSpec;
  controls?: CustomHudControlSpec[];
}

export interface CustomHudPanelSpec {
  id: string;
  title: string;
  anchor?: "top-left" | "top-right" | "bottom-left" | "bottom-right";
  icon_asset?: string;
  collapsible?: boolean;
  open_by_default?: boolean;
  controls: CustomHudControlSpec[];
}

export interface CustomHudSpec {
  theme?: CustomHudThemeSpec;
  chrome?: CustomHudChromeSpec;
  panels?: CustomHudPanelSpec[];
}

export interface SimMeshPartSpec {
  id?: string;
  shape:
    | "box"
    | "sphere"
    | "cylinder"
    | "cone"
    | "torus"
    | "octahedron"
    | "dodecahedron"
    | "icosahedron"
    | "ring"
    | "capsule"
    | "plane"
    | "polygon"
    | "tube";
  pos?: [number, number, number];
  rot?: [number, number, number];
  scale?: [number, number, number] | number;
  args?: number[];
  points?: number[][];
  depth?: number;
  radius?: number;
  color?: string;
  emissive?: string;
  emissive_intensity?: number;
  opacity?: number;
  roughness?: number;
  metalness?: number;
  wireframe?: boolean;
  double_side?: boolean;
  texture_url?: string;
  animate?:
    | "none"
    | "spin_y"
    | "spin_x"
    | "spin_z"
    | "bob"
    | "pulse"
    | "flap_l"
    | "flap_r"
    | "stride_l"
    | "stride_r"
    | "orbit";
  anim_speed?: number;
}

export interface SimVector2DPartSpec {
  shape: "circle" | "ellipse" | "rect" | "polygon" | "polyline" | "ring" | "arc" | "star" | "text";
  x?: number;
  y?: number;
  r?: number;
  rx?: number;
  ry?: number;
  w?: number;
  h?: number;
  points?: number[][];
  fill?: string;
  stroke?: string;
  color?: string;
  line_width?: number;
  opacity?: number;
  dash?: number[];
  text?: string;
  font_size?: number;
  rotation?: number;
  start_angle?: number;
  end_angle?: number;
}

export interface SimAssetBlueprint {
  asset_id: string;
  label?: string;
  kind?: string;
  description?: string;
  parent_asset_id?: string;
  color?: string;
  scale?: number;
  locked?: boolean;
  model_url?: string;
  sprite_url?: string;
  texture_url?: string;
  mesh_parts?: SimMeshPartSpec[];
  vector_2d?: SimVector2DPartSpec[];
}

export interface SimulationZone {
  id: string;
  label: string;
  x: number;
  y: number;
  z: number;
  radius: number;
  color: string;
  points?: [number, number][];
  fill_opacity?: number;
  border_width?: number;
  border_style?: "solid" | "dashed";
  height?: number;
  locked?: boolean;
}

export interface SimulationStructure {
  id: string;
  shape: string;
  label?: string;
  x: number;
  y: number;
  z: number;
  end_x?: number | null;
  end_z?: number | null;
  points?: number[][];
  width?: number | null;
  height?: number | null;
  depth?: number | null;
  extrude_height?: number;
  opacity?: number;
  scale: number;
  color: string;
  rotation_y?: number;
  animate?: string;
  asset?: string;
  asset_id?: string;
  model_url?: string;
  sprite_url?: string;
  texture_url?: string;
  mesh_parts?: SimMeshPartSpec[];
  vector_2d?: SimVector2DPartSpec[];
  locked?: boolean;
}

export interface SimEntitySchemaAttr {
  name: string;
  type: "number" | "text" | "boolean" | "enum";
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  description?: string;
  default?: number | string | boolean;
  options?: string[];
}

export interface SimEntitySchema {
  kind: string;
  attributes: SimEntitySchemaAttr[];
  description?: string;
  color?: string;
  parent_kinds?: string[];
}

export interface SimObservationLens {
  name?: string;
  focus?: string;
  domains?: string[];
  visible_kinds?: string[];
  scope_id?: string;
}

export interface SimSpatialScopeView {
  mode?: SimulationViewMode;
  ground_style?: SimulationGroundStyle;
  terrain_shape?: SimulationTerrainShape;
  biome?: SimulationBiome;
  scale?: SimulationScale;
  background?: string;
  ambient_color?: string;
  accent_color?: string;
  ground_color?: string;
  floor_radius?: number;
  water_surround?: boolean;
  terrain_roughness?: number;
}

export interface SimSpatialScope {
  scope_id: string;
  label: string;
  parent_scope?: string;
  environment: Record<string, string | number | boolean>;
  environment_schema?: Record<string, SimEntitySchemaAttr>;
  active_systems?: string[];
  entity_kinds?: string[];
  scale_unit?: string;
  time_unit?: string;
  description?: string;
  view?: SimSpatialScopeView;
}

export interface SimulationEnvironmentSpec {
  title: string;
  biome: SimulationBiome;
  description?: string;
  view_mode?: SimulationViewMode;
  floor_radius: number;
  scene_rx?: number;
  scene_rz?: number;
  width?: number | null;
  depth?: number | null;
  dimensions_label?: string | null;
  water_surround?: boolean;
  ground_style?: SimulationGroundStyle;
  terrain_shape?: SimulationTerrainShape;
  terrain_seed?: number;
  terrain_roughness?: number;
  ground_color?: string | null;
  background?: string;
  scale?: SimulationScale;
  simulation_mode?: SimulationMode;
  active_systems?: string[];
  laws?: string[];
  parameters?: Record<string, number>;
  param_specs?: SimParamSpec[];
  custom_rules?: SimCustomRuleSpec[];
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
  field_grid?: number[][];
  draw_2d?: Draw2DPrimitive[];
  custom_hud?: CustomHudSpec;
  default_actor_kind?: string;
  accent_color: string;
  ambient_color: string;
  orriven_mode: "roam" | "inspect" | "orbit" | "anchor";
  zones: SimulationZone[];
  structures: SimulationStructure[];
}

export interface SimulationActorMove {
  actor_id: string;
  x: number;
  y: number;
  z: number;
  behavior: SimulationActorBehavior;
  speed: number;
  actor_kind?: string;
  goal?: string;
  state?: Record<string, string | number | boolean>;
  zone?: string;
  status_note?: string;
  waypoints?: [number, number, number][];
}

export interface SimulationEntity {
  id: string;
  kind: string;
  label?: string;
  parent_id?: string;
  scope_id?: string;
  x: number;
  y: number;
  z: number;
  vx?: number;
  vy?: number;
  vz?: number;
  mass?: number;
  charge?: number;
  state?: Record<string, string | number | boolean>;
  target_x?: number;
  target_y?: number;
  target_z?: number;
  color: string;
  scale: number;
  rotation_y?: number;
  asset?: string;
  asset_id?: string;
  model_url?: string;
  sprite_url?: string;
  texture_url?: string;
  mesh_parts?: SimMeshPartSpec[];
  vector_2d?: SimVector2DPartSpec[];
  locked?: boolean;
}

export interface SimulationInteraction {
  from_id?: string;
  to_id?: string;
  kind?: "bond" | "force" | "orbit" | "reaction" | "message" | "flow";
  color: string;
  label?: string;
}

export interface SimulationFrame {
  tick: number;
  summary: string;
  actor_moves: SimulationActorMove[];
  entities: SimulationEntity[];
  interactions: SimulationInteraction[];
  metrics: Record<string, string | number | boolean>;
  field_grid?: number[][];
  draw_2d?: Draw2DPrimitive[];
  environment_state?: Record<string, string | number | boolean>;
  environment_patch?: Record<string, string | number | boolean>;
  scope_environments?: Record<string, Record<string, string | number | boolean>>;
  asset_catalog?: Record<string, SimAssetBlueprint>;
  structures?: SimulationStructure[];
  zones?: SimulationZone[];
  elevation_grid?: number[][];
  surface_grid?: string[][];
  terrain_palette?: string[];
  env_snapshot?: SimulationEnvironmentSpec;
}
