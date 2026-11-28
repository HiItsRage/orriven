# Contributing to Orriven

Thanks for helping improve Orriven. This guide covers the codebase layout, local development setup, tests, and design conventions.

## Architecture Overview

### Backend (`src/orriven/`)

- `src/orriven/core/` — `Orchestrator` orchestration loop (`orchestrator.py`), DAG task decomposer/replanner (`planner.py`), multi-signal evaluation scorer (`scorer.py`), session memory compaction (`compactor.py`), settings/env loading (`config.py`), events, and subprocess utilities.
- `src/orriven/agents/` — 5-stage agent cognition loop (`cognition.py`), `WorkspaceACLManager` tiers, `.orriven/scratch/` workspaces, dynamic grouping & cross-agent grants (`collective.py`), blueprint lifecycle (`evolution.py`), and `CommsBus` / blackboard comms (`comms.py`).
- `src/orriven/simulation/` — Zero-hardcode interactive simulation system:
  - `engine.py` — `SimulationKernel` physics/chem/bio/social/logistics/field solvers, swept segment colliders, dynamic spatial scopes, and declarative lifecycle rule evaluation (`despawn`, `spawn_kind`, `spawn_scope`).
  - `schema.py` — Dynamic entity/environment schemas, dotted `scope.attr` / `env.attr` / `parent.attr` AST rule compilation, and cross-scope entity aggregates.
  - `assets.py` — Procedural PBR embedded `.gltf` compiler, sanitized `.svg` writer, `.obj` writer, multi-part 3D/2D blueprint evolution (`clone_and_mutate_asset`), elevation/surface grid sampling, and optional LiteLLM external sprite generation.
  - `controller.py` — `SimulationController` managing world state, checkpoints, `fork`/`reset`, rule/asset/HUD mutations, and `rehydrate_from_events`.
  - `runner.py` — Conversational AI director (`sim_design_world`, `sim_step`, `sim_tune_systems`, `sim_author_asset`, `sim_draw_2d`, `sim_build_hud`, workspace editing tools).
  - `manager.py`, `bundle.py`, `workspace.py`, `profiles.py`, `models.py` — Standalone persistence, `.orrsim.zip`/`.orrsim.json` export/import, sandboxed `sim_model.py` (`on_step`, `on_action`) hook execution, and domain profiles.
- `src/orriven/skills/` — Built-in, user, and workspace `SKILL.md` discovery and registry (`catalog.py`, `registry.py`, `models.py`).
- `src/orriven/llm/` — LiteLLM multi-tier router, retry/rate-limit circuit breakers (`router.py`), 26-provider catalog, and live model discovery (`models.py`).
- `src/orriven/memory/` — SQLite FTS5 + vector RRF recall, recipe decay, and post-run consolidation.
- `src/orriven/workspace/` — Hybrid Git worktree & staging snapshot providers, `ChangeProposal` review flow, `PathJail`, folder browsing, and Git operations.
- `src/orriven/tools/` — Jailed file/command tools & PowerShell/sandbox result tracking (`executor.py`), multimodal attachments & chunk RAG (`attachments.py`), concurrent benchmarking (`benchmark.py`), MCP bridge (`mcp_bridge.py`), host Chromium CDP / Mozilla BiDi browser hub (`pc_browser.py`), desktop control (`pc_desktop.py`), and web research (`web_research.py`).
- `src/orriven/db/` — Async SQLite persistence (`database.py`, `schema.py`, currently `SCHEMA_VERSION = 11`) with migrations for sessions, agents, usage telemetry, benchmarks, and standalone simulations.
- `src/orriven/server/` & `src/orriven/cli/` — FastAPI app, REST/SSE/NDJSON/WebSocket routes (`app.py`, `sim_routes.py`, `export.py`, `schemas.py`), Textual TUI (`tui.py`, `tui_widgets.py`, `markup.py`), and Typer CLI (`main.py`).

### Frontend (`web/src/`)

React 19, TypeScript, Vite, Tailwind CSS v4, Three.js (`@react-three/fiber` / `drei` / `three-mesh-bvh` / `yuka`), ECharts, and Monaco Editor:

- `web/src/simulation/` — Standalone `SimulationStudio`, split 3D/2D `SimulationViewport`, Three.js `SimulationWorld` (`ProceduralBlueprintMesh`, `SimulationCustomModel`, `SimulationSpriteEntity`, `terrain.ts` heightfields/palettes), 2D Canvas renderer (`Simulation2DCanvas`), user-tailored `SimulationCustomHud` + chrome controls (`SimulationHud`), workspace drawer (`SimulationWorkspaceDrawer`), and unit tests (`SimulationWorld.test.ts`).
- `web/src/components/` — Workbench views (`SessionChatPanel`, `RichMarkup`, `GitChangesView`, `InspectorDrawer`, `MetricsBenchmarkView`, `SkillsView`, `ControlsView`, `BrowserWindowsTab`, `SetupWizard`, `CommandPalette`, `WorkspaceFileModal`, etc.).
- `web/src/theme/tokens.css` — Shared design tokens for dark (`Obsidian`) and light (`Daylight`) themes.

---

## Development Setup

### Prerequisites

- **Python 3.12+** and **`uv`**
- **Node.js 22+** and **`npm`**
- **Git** (optional **Docker** if testing container sandboxes)

### Backend Setup & Checks

```bash
uv sync --all-extras --dev
uv run ruff check src tests scripts
uv run pytest -v --tb=short
```

Optional standalone binary packaging check:

```bash
uv sync --all-extras --group package
uv run python scripts/sync_static_ui.py
uv run --group package pyinstaller --noconfirm --clean scripts/orriven.spec
uv run python scripts/build_bundles.py
```

Optional strict type-checking (point Pyright at the active `.venv` interpreter):

```bash
# Linux / macOS
uv run pyright --pythonpath .venv/bin/python src
# Windows
uv run pyright --pythonpath .venv/Scripts/python.exe src
```

### Frontend Setup & Checks

```bash
cd web
npm install
npm test
npm run lint
npm run build
cd ..
```

Whenever you modify files under `web/src/` and want `orriven ui` to serve the updated bundle, sync the static assets into `src/orriven/server/static/`:

```bash
uv run python scripts/sync_static_ui.py
```

### Hot-Reload Dev Workflow & End-to-End Tests

Run FastAPI with reload alongside Vite HMR during UI work:

```bash
# Terminal 1 (API server on :7420)
uv run uvicorn orriven.server.app:create_app --factory --reload --reload-dir src --host 127.0.0.1 --port 7420

# Terminal 2 (Vite dev server on :5173)
npm --prefix web run dev
```

To run Playwright browser end-to-end tests:

```bash
uv run python scripts/sync_static_ui.py
npm --prefix web run e2e
```

---

## Contribution Guidelines

- **Keep simulations zero-hardcode:** Avoid baking domain-specific entity kinds, fixed rule targets, or mandatory UI inspectors into core engine/rendering paths. Let schemas, scoped rules, `asset_catalog`, `sim_model.py`, and user-requested `custom_hud` layouts define domain behavior.
- **Respect workspace & asset safety:**
  - Route file writes/reads cleanly through containment helpers (`PathJail` / `safe_workspace_path`) and never leak LLM API keys into subprocess environments.
  - Preserve user-owned assets (`locked: true` or uploaded `model_url`/`sprite_url`) and strip unsafe SVG scripts/handlers (`sanitize_svg_markup`).
  - Dispose dynamically allocated Three.js geometries/textures in `useEffect` cleanups to avoid WebGL leaks.
- **Follow style & check standards:**
  - Python: `ruff` rules in `pyproject.toml` (`E`, `F`, `I`, `UP`, `B`, `SIM`, `PIE`, `RUF`, `FAST`, `ASYNC`, `PT`), `line-length = 100`.
  - Frontend: pass `npm test` (`vitest run src`), `npm run lint`, and `npm run build` (`tsc && vite build`); keep layout crisp and consistent with `web/src/theme/tokens.css`.
  - E2E tests: keep `web/e2e/workbench.spec.ts` sequential since the Playwright harness shares one local server instance on port `7421`.
