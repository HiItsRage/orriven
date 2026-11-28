"""SQLite DDL schema definitions and migrations for Orriven."""

from __future__ import annotations

SCHEMA_VERSION = 11

CORE_TABLES_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'local',
    project_root TEXT NOT NULL,
    focus_file TEXT,
    github_url TEXT,
    github_branch TEXT,
    autonomy TEXT NOT NULL DEFAULT 'auto',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    task_run_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    latency_ms REAL NOT NULL DEFAULT 0.0,
    model_used TEXT NOT NULL DEFAULT '',
    is_compacted INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_usage_stats (
    model TEXT NOT NULL,
    date TEXT NOT NULL,
    calls INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    total_latency_ms REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY (model, date)
);

CREATE TABLE IF NOT EXISTS llm_requests (
    request_id TEXT PRIMARY KEY,
    session_id TEXT,
    task_run_id TEXT,
    purpose TEXT NOT NULL DEFAULT 'general',
    tier TEXT NOT NULL DEFAULT 'specialist',
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    latency_ms REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'ok',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_llm_requests_ts ON llm_requests(created_at);
CREATE INDEX IF NOT EXISTS idx_llm_requests_ses ON llm_requests(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_requests_run ON llm_requests(task_run_id, created_at);

CREATE TABLE IF NOT EXISTS benchmark_runs (
    benchmark_id TEXT PRIMARY KEY,
    prompt TEXT NOT NULL,
    system_prompt TEXT NOT NULL DEFAULT '',
    expected_substring TEXT,
    models_json TEXT NOT NULL DEFAULT '[]',
    results_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_session_messages_ts ON session_messages(session_id, created_at);

CREATE TABLE IF NOT EXISTS task_runs (
    task_run_id TEXT PRIMARY KEY,
    session_id TEXT,
    goal TEXT NOT NULL,
    domain TEXT NOT NULL,
    project_root TEXT NOT NULL,
    workspace_mode TEXT NOT NULL,
    autonomy TEXT NOT NULL,
    status TEXT NOT NULL,
    budget_usd REAL NOT NULL,
    spent_usd REAL NOT NULL DEFAULT 0.0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    replan_cycles INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_nodes (
    node_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    expected_artifacts_json TEXT NOT NULL DEFAULT '[]',
    acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
    assigned_instance_id TEXT,
    assigned_group_id TEXT,
    status TEXT NOT NULL,
    reassignment_count INTEGER NOT NULL DEFAULT 0,
    max_tokens INTEGER NOT NULL DEFAULT 32000,
    timeout_s REAL NOT NULL DEFAULT 300.0
);

CREATE TABLE IF NOT EXISTS agent_blueprints (
    blueprint_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    chosen_name TEXT NOT NULL,
    identity_statement TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    parent_blueprint_id TEXT,
    category TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    domains_json TEXT NOT NULL DEFAULT '["general"]',
    system_prompt TEXT NOT NULL,
    operating_rules_json TEXT NOT NULL DEFAULT '[]',
    allowed_tools_json TEXT NOT NULL DEFAULT '[]',
    model_tier TEXT NOT NULL,
    temperature REAL NOT NULL DEFAULT 0.25,
    lifecycle_state TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    runs_count INTEGER NOT NULL DEFAULT 0,
    accept_count INTEGER NOT NULL DEFAULT 0,
    reject_count INTEGER NOT NULL DEFAULT 0,
    ema_score REAL NOT NULL DEFAULT 0.50,
    bayesian_rating REAL NOT NULL DEFAULT 0.55,
    calibration_score REAL NOT NULL DEFAULT 0.50,
    avg_token_cost REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_groups (
    group_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    topology TEXT NOT NULL,
    member_instance_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_instances (
    instance_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    blueprint_id TEXT NOT NULL REFERENCES agent_blueprints(blueprint_id),
    group_id TEXT,
    display_name TEXT NOT NULL,
    category TEXT NOT NULL,
    access_tier TEXT NOT NULL DEFAULT 'contributor',
    model_tier TEXT NOT NULL DEFAULT 'specialist',
    role_label TEXT NOT NULL DEFAULT '',
    shared_folders_json TEXT NOT NULL DEFAULT '[]',
    workspace_path TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS folder_grants (
    grant_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    owner_agent_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    permission TEXT NOT NULL DEFAULT 'read',
    granted_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_folder_grants_run ON folder_grants(task_run_id, owner_agent_id);

CREATE TABLE IF NOT EXISTS cognitive_states (
    instance_id TEXT PRIMARY KEY REFERENCES agent_instances(instance_id) ON DELETE CASCADE,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    chosen_name TEXT NOT NULL,
    current_phase TEXT NOT NULL,
    working_beliefs_json TEXT NOT NULL DEFAULT '[]',
    epistemic_confidence REAL NOT NULL DEFAULT 0.70,
    role_fit_score REAL NOT NULL DEFAULT 0.80,
    cognitive_load REAL NOT NULL DEFAULT 0.10,
    drift_count INTEGER NOT NULL DEFAULT 0,
    identified_gaps_json TEXT NOT NULL DEFAULT '[]',
    active_neuro_signal_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reassignment_requests (
    request_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    source_instance_id TEXT NOT NULL,
    source_node_id TEXT NOT NULL,
    request_type TEXT NOT NULL,
    reason TEXT NOT NULL,
    recommended_category TEXT,
    recommended_tags_json TEXT NOT NULL DEFAULT '[]',
    target_node_id TEXT,
    handoff_notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS neuro_signals (
    signal_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    target_scope TEXT NOT NULL,
    target_id TEXT,
    exploration_gain REAL NOT NULL,
    precision_rigor REAL NOT NULL,
    attention_priority REAL NOT NULL,
    inhibitory_damping REAL NOT NULL,
    tier_override TEXT,
    directive_note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evaluations (
    eval_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    task_node_id TEXT NOT NULL REFERENCES task_nodes(node_id) ON DELETE CASCADE,
    agent_instance_id TEXT NOT NULL,
    blueprint_id TEXT NOT NULL,
    deterministic_score REAL,
    judge_score REAL NOT NULL,
    governance_score REAL NOT NULL,
    efficiency_score REAL NOT NULL,
    calibration_score REAL,
    human_score REAL,
    composite_score REAL NOT NULL,
    verdict TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    failure_tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proposals (
    proposal_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    task_node_id TEXT NOT NULL REFERENCES task_nodes(node_id) ON DELETE CASCADE,
    author_agent_id TEXT NOT NULL,
    target_scope TEXT NOT NULL,
    base_revision TEXT NOT NULL,
    summary TEXT NOT NULL,
    files_changed_json TEXT NOT NULL DEFAULT '[]',
    verification_claims_json TEXT NOT NULL DEFAULT '[]',
    patch_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    reviewer_notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL REFERENCES task_runs(task_run_id) ON DELETE CASCADE,
    thread_id TEXT NOT NULL,
    sender_id TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    body TEXT NOT NULL,
    referenced_files_json TEXT NOT NULL DEFAULT '[]',
    hop_count INTEGER NOT NULL DEFAULT 1,
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_run_ts ON events(task_run_id, timestamp);

CREATE TABLE IF NOT EXISTS episodes (
    episode_id TEXT PRIMARY KEY,
    task_run_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    goal_summary TEXT NOT NULL,
    dag_template_summary TEXT NOT NULL,
    group_topology TEXT NOT NULL,
    winning_blueprint_ids_json TEXT NOT NULL DEFAULT '[]',
    composite_score REAL NOT NULL,
    duration_s REAL NOT NULL,
    total_cost_usd REAL NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recipes (
    recipe_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    trigger_pattern TEXT NOT NULL,
    recommended_tags_json TEXT NOT NULL DEFAULT '[]',
    steps_json TEXT NOT NULL DEFAULT '[]',
    pitfalls_json TEXT NOT NULL DEFAULT '[]',
    checks_json TEXT NOT NULL DEFAULT '[]',
    success_count INTEGER NOT NULL DEFAULT 1,
    failure_count INTEGER NOT NULL DEFAULT 0,
    confidence REAL NOT NULL DEFAULT 0.80,
    last_used_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS recipes_fts USING fts5(
    recipe_id UNINDEXED,
    title,
    trigger_pattern,
    steps_text
);

CREATE TABLE IF NOT EXISTS antipatterns (
    antipattern_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    failure_tags_json TEXT NOT NULL DEFAULT '[]',
    avoidance_rule TEXT NOT NULL,
    occurrences INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recipe_embeddings (
    recipe_id TEXT PRIMARY KEY REFERENCES recipes(recipe_id) ON DELETE CASCADE,
    vector_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS simulations (
    sim_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL DEFAULT '',
    biome TEXT NOT NULL DEFAULT 'research_lab',
    scale TEXT NOT NULL DEFAULT 'human_scale',
    simulation_mode TEXT NOT NULL DEFAULT 'physics',
    status TEXT NOT NULL DEFAULT 'ready',
    current_tick INTEGER NOT NULL DEFAULT 0,
    workspace_path TEXT NOT NULL DEFAULT '',
    environment_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS simulation_events (
    event_id TEXT PRIMARY KEY,
    sim_id TEXT NOT NULL REFERENCES simulations(sim_id) ON DELETE CASCADE,
    tick INTEGER NOT NULL DEFAULT 0,
    event_type TEXT NOT NULL,
    source_id TEXT NOT NULL DEFAULT 'engine',
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_simulation_events_sim ON simulation_events(sim_id, created_at);

CREATE TABLE IF NOT EXISTS sim_messages (
    message_id TEXT PRIMARY KEY,
    sim_id TEXT NOT NULL REFERENCES simulations(sim_id) ON DELETE CASCADE,
    sim_run_id TEXT,
    role TEXT NOT NULL DEFAULT 'user',
    content TEXT NOT NULL,
    assets_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sim_messages_sim ON sim_messages(sim_id, created_at);

CREATE TABLE IF NOT EXISTS sim_runs (
    sim_run_id TEXT PRIMARY KEY,
    sim_id TEXT NOT NULL REFERENCES simulations(sim_id) ON DELETE CASCADE,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    active_systems_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sim_runs_sim ON sim_runs(sim_id, started_at DESC);
"""
