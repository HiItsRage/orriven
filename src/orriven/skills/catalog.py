"""Built-in high-craft domain skills eliminating generic LLM boilerplate."""

from __future__ import annotations

from orriven.skills.models import SkillSpec

BUILTIN_SKILLS: list[SkillSpec] = [
    SkillSpec(
        skill_id="software-engineering",
        name="Software Engineering Craft",
        description=(
            "Contract-first architecture, clean modular helpers, strict edge-case handling, "
            "and real post-edit build/test verification."
        ),
        domains=["coding", "apps", "hybrid"],
        categories=[
            "engineering_build",
            "backend_architecture",
            "api_engineering",
            "cli_tooling",
            "refactoring",
        ],
        tags=[
            "python",
            "typescript",
            "javascript",
            "rust",
            "go",
            "fastapi",
            "cli",
            "api",
            "backend",
            "module",
            "package",
            "refactor",
        ],
        priority=80,
        planner_guidance=[
            "Separate core domain logic / shared schemas (n1) from entrypoints/UI (n2) "
            "and deterministic verification tests (n3) with disjoint file ownership.",
            "Preserve existing public symbols and inspect existing utilities before creating "
            "parallel helpers.",
        ],
        craft_principles=[
            "Read existing callers, types, and neighboring modules before editing anything.",
            "Keep functions cohesive and single-purpose with shallow nesting and early returns.",
            "Extract shared helpers or data tables rather than copy-pasting variant branches.",
            "Validate boundaries cleanly (paths, inputs, bounds) and surface clear typed errors.",
        ],
        anti_slop_rules=[
            "NEVER leave placeholder stubs, `# TODO`, `// TODO`, `NotImplementedError`, empty "
            "`pass` handlers, or fake hardcoded return values in shipped code.",
            "NEVER silence exceptions blindly (`except Exception: pass`) or hide broken logic.",
            "NEVER weaken, delete, or skip failing tests just to manufacture a green run.",
        ],
        verification_checklist=[
            "Re-check all modified imports, signatures, and serialization field names.",
            "Run the repository's real linter/typecheck/test suite via `run_command` AFTER "
            "the final edit (e.g., `pytest -q`, `ruff`, `pyright`, `tsc --noEmit`, `npm test`).",
        ],
        body=(
            "### Execution Sequence\n"
            "1. **Survey First**: Use `list_dir` and `search_files` to find existing helpers, "
            "models, config loaders, and test fixtures. Reuse repo conventions.\n"
            "2. **Design Contracts**: Define exact types, schemas, and error modes before "
            "writing implementation files.\n"
            "3. **Minimal Cohesive Diffs**: Keep unrelated comments/docstrings intact; write "
            "concise docstrings for public classes and functions and brief 'why' comments.\n"
            "4. **Verify After Last Edit**: Always re-run compile/lint/unit tests after the "
            "final file write before calling `submit_work`."
        ),
    ),
    SkillSpec(
        skill_id="game-development",
        name="Game Systems & Playable Craft",
        description=(
            "Cross-language & multi-engine gameplay architecture: decoupled simulation cores, "
            "fixed/clamped delta-time loops, state machines, input buffering, and build tests."
        ),
        domains=["games", "hybrid"],
        categories=[
            "game_design",
            "gameplay_systems",
            "game_engine",
            "graphics_audio",
            "engineering_build",
        ],
        tags=[
            "game",
            "gamedev",
            "canvas",
            "webgl",
            "three",
            "arcade",
            "platformer",
            "shooter",
            "rpg",
            "puzzle",
            "roguelike",
            "multiplayer",
            "audio",
        ],
        priority=94,
        planner_guidance=[
            "Build REAL game source files, scenes, configs, shaders, and tests on disk in the "
            "requested language/engine — NEVER use Orriven's `sim_*` viewport tools for games.",
            "Decompose games cleanly: (1) pure deterministic gameplay/physics/state-machine "
            "core + headless unit tests; (2) engine/renderer/input/audio integration; "
            "(3) automated build + playtest verification.",
        ],
        craft_principles=[
            "Keep pure gameplay math, inventory, combat formulas, and state machines decoupled "
            "from engine scene/rendering classes so logic is fast to compile and unit-test.",
            "Run physics/collision on fixed-step or clamped delta-time (`dt <= 0.05s`) so frame "
            "hitches never tunnel bodies or corrupt timers.",
            "Implement explicit finite state machines (`Boot/Menu -> Playing -> Paused -> "
            "GameOver -> Restart`) that reset timers, entities, pools, and score cleanly.",
            "Preallocate object pools for high-frequency spawns (projectiles, particles, enemies) "
            "and deliver responsive game feel (input buffering, coyote time, hitstop, SFX/UI).",
        ],
        anti_slop_rules=[
            "NEVER confuse building a video game with Orriven's internal `sim_*` 3D viewer — "
            "always write real engine/language project files.",
            "NEVER reference nonexistent textures, audio clips, prefabs, or scenes.",
            "NEVER couple movement/physics speed directly to frame count instead of "
            "`dt`/fixed step.",
            "NEVER ship stub `// TODO` combat handlers or unwinnable/broken restart loops.",
        ],
        verification_checklist=[
            "Compile or typecheck the game code in the target toolchain (`dotnet`, `cargo`, "
            "`godot --headless --quit`, `tsc`, `pytest`, `cmake`, `npm run build`).",
            "Run automated tests on core damage/collision/scoring/state-transition rules.",
        ],
        body=(
            "### Playable Game Architecture Checklist\n"
            "- Load your target engine skill when applicable: `unity-csharp-craft`, "
            "`godot-engine-craft`, `unreal-cpp-craft`, or `indie-and-systems-game-craft`.\n"
            "- Separate pure state/math (`GameState`, combat, physics, AI) from thin engine "
            "adapters (`MonoBehaviour`, Godot `Node`, Unreal `Actor`, Bevy `System`, Pygame "
            "`Surface`, Canvas/WebGL).\n"
            "- Never hardcode frame-dependent magic velocities without time units."
        ),
    ),
    SkillSpec(
        skill_id="unity-csharp-craft",
        name="Unity Engine & C# Game Engineering",
        description=(
            "Production Unity C# patterns: decoupled pure C# systems, ScriptableObject configs, "
            ".asmdef boundaries, FixedUpdate physics, Input System, pooling & EditMode tests."
        ),
        domains=["games", "hybrid"],
        categories=["game_design", "gameplay_systems", "game_engine", "engineering_build"],
        tags=[
            "unity",
            "unity3d",
            "csharp",
            "c#",
            "monobehaviour",
            "scriptableobject",
            "prefab",
            "asmdef",
            "inputsystem",
            "shader",
            "hlsl",
            "game",
        ],
        priority=97,
        planner_guidance=[
            "Organize Unity code under `Assets/Scripts/Core/` (pure C# domain logic testable "
            "without UnityEngine runtime), `Assets/Scripts/Runtime/` (MonoBehaviour & Scriptable"
            "Object bindings + `.asmdef`), and `Assets/Tests/EditMode/`.",
            "If `unity` MCP server (`mcp_*`) is connected, inspect/wire GameObjects & scenes "
            "directly alongside writing `.cs` scripts.",
        ],
        craft_principles=[
            "Place gameplay math, state machines, inventories, and wave/AI logic in plain C# "
            "classes so EditMode NUnit tests run instantaneously without scene overhead.",
            "Use `[SerializeField] private` fields instead of public mutable inspector fields, "
            "`ScriptableObject` for weapon/enemy/level balance configs, and `.asmdef` assemblies.",
            "Keep `Rigidbody`/`Rigidbody2D` movement and forces strictly in `FixedUpdate()`, "
            "and capture Input System callbacks or camera smoothing in "
            "`Update()`/`LateUpdate()`.",
            "Cache component references and `Camera.main` in `Awake()`/`OnEnable()`, use C# "
            "`UnityEngine.Pool.ObjectPool<T>` for projectiles/VFX, and unsubscribe events in "
            "`OnDisable()`/`OnDestroy()` to prevent leaks.",
        ],
        anti_slop_rules=[
            "NEVER call `GameObject.Find`, `FindObjectOfType`, `GetComponent`, or allocate LINQ/"
            "`new WaitForSeconds` collections inside hot `Update()` / `FixedUpdate()` loops.",
            "NEVER use Orriven `sim_*` viewport tools for Unity tasks.",
            "NEVER emit `throw new NotImplementedException()`, empty `Update()` stubs, or broken "
            "namespaces/mismatched MonoBehaviour class-to-filename names.",
        ],
        verification_checklist=[
            "Ensure every MonoBehaviour filename matches its public C# class name cleanly.",
            "Verify syntax/compilation and EditMode NUnit tests via `run_command` or Unity MCP.",
        ],
        body=(
            "### Unity Project Layout & C# Standards\n"
            "- `Assets/Scripts/Core/`: Pure C# models & deterministic logic (`HealthModel`, "
            "`InventorySystem`, `WaveScheduler`).\n"
            "- `Assets/Scripts/Runtime/`: Thin `MonoBehaviour` views & controllers reading "
            "`ScriptableObject` stats via `[SerializeField]`.\n"
            "- Always handle `OnEnable`/`OnDisable` event subscriptions symmetrically."
        ),
    ),
    SkillSpec(
        skill_id="godot-engine-craft",
        name="Godot 4 & GDScript / C# Engineering",
        description=(
            "Godot 4 scene composition, Call-Down / Signal-Up decoupling, typed GDScript 2.0, "
            "Resource data assets, _physics_process movement, and headless CLI checks."
        ),
        domains=["games", "hybrid"],
        categories=["game_design", "gameplay_systems", "game_engine", "engineering_build"],
        tags=[
            "godot",
            "gdscript",
            "tscn",
            "tres",
            "shader",
            "2d",
            "3d",
            "csharp",
            "characterbody",
            "game",
        ],
        priority=97,
        planner_guidance=[
            "Structure Godot projects into reusable scenes (`scenes/`), typed scripts "
            "(`scripts/`), custom `Resource` definitions (`resources/`), and unit/scene tests.",
            "Use connected `godot` MCP tools (`mcp_*`) or `godot --headless` CLI checks cleanly.",
        ],
        craft_principles=[
            "Follow **Call Down, Signal Up**: parent nodes invoke methods on child nodes, while "
            "children emit strongly typed `signal` events instead of mutating `get_parent()`.",
            "Use Godot 4 typed GDScript 2.0 (`class_name`, typed vars `-> void`, `@export`, "
            "`@onready`, custom `Resource` configs) instead of untyped dictionaries everywhere.",
            "Run `CharacterBody2D` / `CharacterBody3D` `move_and_slide()` and physics queries "
            "strictly in `_physics_process(delta)`, never `_process(delta)`.",
            "Bind controls through `InputMap` action names rather than hardcoded `KEY_*` codes.",
        ],
        anti_slop_rules=[
            "NEVER couple siblings via fragile deep node paths (`../../../HUD/Label`); use "
            "`@export` Node references, groups, or signals cleanly.",
            "NEVER leave broken `res://` preload paths pointing to nonexistent scenes/textures.",
            "NEVER use Orriven `sim_*` viewport tools when building a Godot game.",
        ],
        verification_checklist=[
            "Check GDScript syntax/scenes via `godot --headless --quit --path .` if installed.",
            "Verify `project.godot`, `.tscn` paths, and signal connections match script names.",
        ],
        body=(
            "### Godot 4 Scene & Script Checklist\n"
            "- Prefer modular scenes (e.g., `HealthComponent`, `HitboxComponent`, `Hurtbox"
            "Component`) wired cleanly in `.tscn`.\n"
            "- Guard async timers and `queue_free()` calls with `is_instance_valid()` checks."
        ),
    ),
    SkillSpec(
        skill_id="unreal-cpp-craft",
        name="Unreal Engine 5 & C++ Gameplay Engineering",
        description=(
            "Clean UE5 C++ architecture: UCLASS/UPROPERTY hygiene, GameMode/Controller/"
            "Character/Component roles, Enhanced Input, Gameplay Tags, and Build.cs discipline."
        ),
        domains=["games", "hybrid"],
        categories=["game_design", "gameplay_systems", "game_engine", "engineering_build"],
        tags=[
            "unreal",
            "ue5",
            "ue4",
            "uproject",
            "cpp",
            "c++",
            "uobject",
            "actor",
            "gas",
            "enhancedinput",
            "game",
        ],
        priority=97,
        planner_guidance=[
            "Inspect `.uproject` and `Source/<Module>/<Module>.Build.cs` dependencies first, "
            "then split clean `.h`/`.cpp` headers with minimal includes & forward declarations.",
            "Use `unreal` MCP tools (`mcp_*`) when connected for live Blueprint/Actor wiring.",
        ],
        craft_principles=[
            "Separate responsibilities strictly: `AGameModeBase` (rules/spawning), "
            "`APlayerController` (input/HUD/camera target), `APawn`/`ACharacter` (embodied "
            "movement), `UActorComponent` (modular abilities/health/inventory), `UDataAsset`.",
            "Use `UPROPERTY(EditDefaultsOnly, BlueprintReadOnly)`, `TObjectPtr<>` for UObject "
            "members, `TWeakObjectPtr<>` for async callbacks, and check `IsValid(Ptr)` cleanly.",
            "Bind actions through UE5 `EnhancedInputComponent` + `UInputMappingContext` rather "
            "than legacy axis mappings, and use `FGameplayTag` over fragile magic strings.",
            "Enable Actor `PrimaryActorTick.bCanEverTick = false` on classes that work cleanly "
            "via timers or event delegates instead of ticking every frame.",
        ],
        anti_slop_rules=[
            "NEVER omit `GENERATED_BODY()`, `UCLASS()`, `.generated.h` ordering rules, or module "
            "`*_API` export macros in public UE headers.",
            "NEVER call `GetAllActorsOfClass` or synchronous `LoadSynchronous()` inside `Tick()`.",
            "NEVER use Orriven `sim_*` viewport tools when building an Unreal Engine project.",
        ],
        verification_checklist=[
            "Audit header includes (`.generated.h` MUST be the last include), `Build.cs` module "
            "dependencies (e.g., `EnhancedInput`, `GameplayTags`), and null/lifecycle guards.",
        ],
        body=(
            "### UE5 Header & Component Conventions\n"
            "- Header order: `#pragma once` -> `CoreMinimal.h` -> parent/interface headers -> "
            "`MyClass.generated.h` LAST.\n"
            "- Keep heavy `#include`s inside `.cpp` via forward declarations in `.h`."
        ),
    ),
    SkillSpec(
        skill_id="indie-and-systems-game-craft",
        name="Code-First Engines (Bevy/Rust, C++/Raylib/SDL, Pygame, LÖVE, Web)",
        description=(
            "Code-driven game architecture for Rust/Bevy ECS, C++ Raylib/SDL2, Python/Pygame, "
            "Lua/LÖVE2D, and TypeScript/Phaser/Three.js with deterministic headless testing."
        ),
        domains=["games", "hybrid"],
        categories=["game_design", "gameplay_systems", "game_engine", "graphics_audio"],
        tags=[
            "bevy",
            "rust",
            "pygame",
            "pyarcade",
            "panda3d",
            "raylib",
            "sdl2",
            "sfml",
            "cpp-game",
            "monogame",
            "love2d",
            "lua",
            "phaser",
            "pixi",
            "cpp",
            "python",
            "game",
        ],
        priority=93,
        planner_guidance=[
            "Design code-first games around a testable simulation module + lightweight renderer/"
            "input harness + automated headless test command.",
        ],
        craft_principles=[
            "In **Rust/Bevy**: organize features into composable `Plugin` structs, use `States<S>` "
            "+ `OnEnter`/`OnExit` cleanup, run physics in `FixedUpdate`, and avoid `.unwrap()` "
            "in frame systems (use `.get()`/`Single`/`Option` early returns).",
            "In **C++/Raylib or SDL2**: wrap textures, fonts, audio streams, and windows in RAII "
            "lifetimes, use `GetFrameTime()`/`std::clamp(dt, 0.f, 0.05f)` or fixed accumulators.",
            "In **Python/Pygame**: isolate pure `World`/`Simulation` dataclasses from `pygame` "
            "surfaces so `SDL_VIDEODRIVER=dummy pytest` can step combat/collisions fast in CI.",
            "In **TypeScript/Phaser/Three.js/Canvas**: keep `step(state, input, dt)` pure, unlock "
            "WebAudio on first gesture, prevent Arrow/Space page scroll, and test live in browser.",
        ],
        anti_slop_rules=[
            "NEVER leave `todo!()` / `unimplemented!()`, blocking `sleep()` inside the "
            "render loop, or frame-count physics speeds.",
            "NEVER load/decode textures or audio files inside the per-frame draw function.",
            "NEVER use Orriven `sim_*` tools instead of writing real language/engine code.",
        ],
        verification_checklist=[
            "Run real language build & tests (`cargo test`, `cmake --build`, `pytest`, "
            "`npm run build` + `vitest` / `browser_interact` smoke playtest).",
        ],
        body=(
            "### Code-First Engine Reference\n"
            "- **Bevy**: `app.add_plugins(CombatPlugin)` -> `Update` + `FixedUpdate`.\n"
            "- **Pygame**: pre-convert assets (`.convert_alpha()`), cap FPS (`clock.tick(60)`).\n"
            "- **Web/TS**: pure step module + Vitest + live `browser_interact` playtest."
        ),
    ),
    SkillSpec(
        skill_id="frontend-web-craft",
        name="Frontend UI & Visual Engineering",
        description=(
            "Intentional typography & color tokens, responsive layouts without overflow, ARIA "
            "semantics, and live state wiring free of generic boilerplate."
        ),
        domains=["websites", "apps", "games", "hybrid"],
        categories=[
            "frontend_design",
            "ui_ux",
            "web_development",
            "engineering_build",
        ],
        tags=[
            "react",
            "tsx",
            "css",
            "tailwind",
            "html",
            "ui",
            "frontend",
            "landing",
            "dashboard",
            "website",
            "responsive",
            "vite",
            "next",
        ],
        priority=85,
        planner_guidance=[
            "Design cohesive visual tokens & layout grid before building leaf components; "
            "pair every interactive UI view with real state transitions and responsive checks.",
        ],
        craft_principles=[
            "Establish an intentional aesthetic direction using CSS variables/tokens (`--bg-*`, "
            "`--text-*`, accent hierarchy), purposeful spacing scale, and high contrast.",
            "Implement complete interactive state machines: loading skeletons, helpful empty "
            "states, inline form validation, error banners, and accessible keyboard focus.",
            "Ensure responsive layout integrity across desktop and narrow viewports with zero "
            "clipped text or horizontal overflow (`min-w-0`, flex/grid wrapping).",
        ],
        anti_slop_rules=[
            "NEVER emit `Lorem ipsum` filler text, placeholder avatar links, or hardcoded fake "
            "statistics cards wired to dead buttons.",
            "NEVER default to cliché neon purple-cyan glassmorphism blobs over weak hierarchy.",
            "NEVER leave unstyled raw HTML inputs or unlabeled icon-only buttons without "
            "`aria-label`.",
        ],
        verification_checklist=[
            "Run TypeScript typecheck and production bundle (`tsc && vite build` or equivalent).",
            "Check component unit tests and inspect rendered layout in browser if available "
            "(zero console errors, all primary buttons wired to real handlers).",
        ],
        body=(
            "### UI Craft Standards\n"
            "- **Hierarchy First**: Primary action stands out cleanly; metadata stays scannable.\n"
            "- **Accessibility**: Semantic `<button>`, `<header>`, `<nav>`, `<main>`, `<label>` "
            "controls, `aria-label` on icon buttons, and visible focus rings.\n"
            "- **Motion Restraint**: Subtle 150-250ms transitions on interactive state only."
        ),
    ),
    SkillSpec(
        skill_id="app-architecture",
        name="Full-Stack Application Craft",
        description=(
            "End-to-end persisted data flow across API client, storage layer, validation, "
            "error recovery, and clean component boundaries."
        ),
        domains=["apps", "coding", "hybrid"],
        categories=[
            "fullstack",
            "backend_architecture",
            "frontend_design",
            "desktop_app",
            "engineering_build",
        ],
        tags=[
            "app",
            "fullstack",
            "fastapi",
            "react",
            "sqlite",
            "postgres",
            "electron",
            "tauri",
            "crud",
            "auth",
            "storage",
        ],
        priority=82,
        planner_guidance=[
            "Split app delivery into clear vertical slices: (1) storage schema + CRUD service "
            "& API endpoints, (2) typed API client + stateful UI views, (3) integration tests.",
        ],
        craft_principles=[
            "Keep client types synchronized tightly with backend Pydantic/DTO schemas.",
            "Persist genuine state cleanly (SQLite/JSON/indexed storage) and handle async "
            "updates with clear loading, retry, and error feedback.",
            "Enforce explicit input validation and clean 4xx/5xx error messages end-to-end.",
        ],
        anti_slop_rules=[
            "NEVER mock persistence with ephemeral React state when the app promises saved data.",
            "NEVER hardcode localhost URLs or secrets when relative API paths / env config fit.",
        ],
        verification_checklist=[
            "Exercise real create -> read -> update -> delete HTTP/storage round-trips in tests.",
            "Verify both backend suite and frontend `tsc && vite build` succeed cleanly.",
        ],
        body=(
            "### Full-Stack Wiring Pattern\n"
            "Schema/DB -> Service -> FastAPI/HTTP Route -> Typed Client -> Stateful UI."
        ),
    ),
    SkillSpec(
        skill_id="database-and-api-craft",
        name="Database Schema & API Contract Craft",
        description=(
            "Parameterized SQL, idempotent migrations, indexed queries, strict DTO boundaries, "
            "and bounded payloads."
        ),
        domains=["coding", "apps", "hybrid"],
        categories=["backend_architecture", "api_engineering", "database_schema"],
        tags=[
            "sql",
            "sqlite",
            "postgres",
            "database",
            "schema",
            "migration",
            "api",
            "rest",
            "fastapi",
            "pydantic",
        ],
        priority=75,
        planner_guidance=[
            "Design schema tables, indexes, and parameterized query methods before HTTP routes.",
        ],
        craft_principles=[
            "Use parameterized `?` / `$1` placeholders everywhere; never interpolate user strings "
            "into SQL queries or filters.",
            "Add appropriate foreign keys (`ON DELETE CASCADE`), indexes on lookup columns, and "
            "deterministic ordering (`ORDER BY col, rowid`).",
            "Bound query limits (`min(1000, max(1, limit))`) and validate non-empty string fields.",
        ],
        anti_slop_rules=[
            "NEVER commit string-formatted SQL values (`f\"WHERE name = '{x}'\"`).",
            "NEVER return raw unhandled database exceptions (500) for expected 400/404 cases.",
        ],
        verification_checklist=[
            "Test schema creation on a clean database, CRUD round-trips, and missing-ID 404s.",
        ],
        body=(
            "### SQL & API Guardrails\n"
            "Commit writes atomically, return normalized DTO models, and validate path/query "
            "parameters explicitly."
        ),
    ),
    SkillSpec(
        skill_id="deep-research-rigor",
        name="Evidence-Backed Technical Research",
        description=(
            "Primary-source codebase/document inspection, quantitative Python checks, clear "
            "epistemic separation, and concrete citation discipline."
        ),
        domains=["research", "hybrid", "general"],
        categories=["research_analysis", "literature_review", "architecture_review"],
        tags=[
            "research",
            "analysis",
            "report",
            "compare",
            "benchmark",
            "audit",
            "architecture",
            "paper",
            "docs",
            "citation",
            "evidence",
        ],
        priority=88,
        planner_guidance=[
            "Divide broad research into parallel investigation tracks (primary sources / local "
            "evidence + quantitative comparison + synthesis/deliverable) finishing with citation "
            "verification.",
        ],
        craft_principles=[
            "For online research, ALWAYS prefer fast browserless `web_search` + `web_fetch` FIRST "
            "(parallel queries/URLs, zero browser window overhead) before falling back to "
            "`browser_tabs` / `browser_interact` for interactive JS/login sites.",
            "Inspect actual workspace files, logs, or retrieved docs BEFORE summarizing claims.",
            "Explicitly separate: (1) Directly Observed Facts (`file:line` or retrieved text), "
            "(2) Quantitative Calculations (computed via Python `run_command`), and (3) Open "
            "Uncertainties or Tradeoffs.",
            "Present concrete comparison matrices (criteria, pros/cons, failure modes, costs) "
            "rather than high-level prose fluff.",
        ],
        anti_slop_rules=[
            "NEVER invent paper citations, benchmark percentages, URLs, statistics, or symbol "
            "names you did not directly read or compute.",
            "NEVER pad research reports with generic Wikipedia-style background definitions.",
            "Explicitly state 'Not observed / unverified' whenever primary data is absent.",
        ],
        verification_checklist=[
            "Check every file path, line range, URL, and statistic in deliverables against direct "
            "tool outputs collected during execution.",
        ],
        body=(
            "### Deliverable Structure\n"
            "1. **Executive Findings** (direct answers & key metrics)\n"
            "2. **Evidence & Tradeoff Comparison** (structured Markdown tables + sources)\n"
            "3. **Gaps & Recommendations** (concrete next steps with constraints noted)."
        ),
    ),
    SkillSpec(
        skill_id="verification-qa-craft",
        name="Verification, Testing & Security QA",
        description=(
            "Deterministic behavioral tests covering boundary inputs, error paths, security "
            "invariants, and real post-fix validation."
        ),
        domains=["coding", "apps", "games", "websites", "hybrid"],
        categories=["verification_qa", "testing", "security_audit", "qa"],
        tags=[
            "test",
            "pytest",
            "vitest",
            "playwright",
            "e2e",
            "qa",
            "verify",
            "security",
            "audit",
            "lint",
            "pyright",
        ],
        priority=84,
        planner_guidance=[
            "Pair verification tasks explicitly with modified modules and run both automated unit "
            "checks and end-to-end integration smoke verification.",
        ],
        craft_principles=[
            "Test observable behavior (HTTP status codes, persisted DB state, rendered markup, "
            "file contents) using isolated temp directories and real transports where feasible.",
            "Cover empty/boundary inputs, invalid parameters, duplicate/idempotency cases, and "
            "path-traversal / permission boundaries.",
        ],
        anti_slop_rules=[
            "NEVER write tautological tests (`assert mock.called` while mocking the unit under "
            "test) or relax assertions to hide regressions.",
            "NEVER leave temporary test artifacts in the project repository root.",
        ],
        verification_checklist=[
            "Execute all targeted new tests AND existing related suites after final edits.",
            "Inspect git status / file listing to confirm clean workspace with zero stray files.",
        ],
        body=(
            "### High-Signal Test Pattern\n"
            "Arrange realistic temp fixtures -> Act via public API/UI -> Assert persisted state "
            "& response contracts -> Verify error cases return clean 4xx/typed errors."
        ),
    ),
    SkillSpec(
        skill_id="debugging-and-root-cause",
        name="Root-Cause Debugging Discipline",
        description=(
            "Reproduce first, bisect upstream data producers vs crashing consumers, apply minimal "
            "surgical fixes, and lock in regression tests."
        ),
        domains=["coding", "apps", "games", "websites", "hybrid"],
        categories=["debugging", "bugfix", "engineering_build"],
        tags=[
            "fix",
            "bug",
            "debug",
            "error",
            "crash",
            "traceback",
            "exception",
            "broken",
            "issue",
            "regression",
        ],
        priority=86,
        planner_guidance=[
            "Diagnose & reproduce the failure minimally before rewriting downstream handlers.",
        ],
        craft_principles=[
            "Reproduce the bug cleanly with a failing test or targeted command first.",
            "Trace data flow back to the upstream producer creating invalid state rather than "
            "masking symptoms downstream with null-checks or silent catch blocks.",
            "Keep fixes surgical and add a permanent regression test proving the fix.",
        ],
        anti_slop_rules=[
            "NEVER swallow errors silently just to stop a traceback while corrupting state.",
            "NEVER rewrite an entire working module to fix a 5-line root cause.",
        ],
        verification_checklist=[
            "Confirm the regression test fails before the fix (conceptually/verified) and passes "
            "with zero regressions in existing suites afterwards.",
        ],
        body=(
            "### Diagnosis Loop\n"
            "Reproduce -> Read failing lines & callers -> Fix root producer -> Run full checks."
        ),
    ),
    SkillSpec(
        skill_id="narrative-craft",
        name="Long-Form Narrative & Prose Craft",
        description=(
            "Scene-level dramatic tension, character voice continuity, concrete sensory grounding, "
            "and strict elimination of AI prose clichés."
        ),
        domains=["novel_writing", "hybrid"],
        categories=["creative_writing", "worldbuilding", "editing"],
        tags=[
            "story",
            "novel",
            "chapter",
            "fiction",
            "narrative",
            "dialogue",
            "character",
            "worldbuilding",
            "lore",
            "writing",
            "prose",
        ],
        priority=85,
        planner_guidance=[
            "Align outline & character/lore continuity on the shared Blackboard before parallel "
            "scene drafting, then run a dedicated continuity/prose polish pass.",
        ],
        craft_principles=[
            "Anchor every scene in concrete sensory detail, clear spatial blocking, and active "
            "conflict/subtext where something shifts by scene end.",
            "Preserve distinct character speech cadences, motivations, and continuity facts via "
            "`write_blackboard` across collaborating writers.",
        ],
        anti_slop_rules=[
            "STRICTLY BAN purple-prose AI clichés: 'symphony of', 'tapestry of', 'testament to', "
            "'sent a shiver down her spine', 'a stark reminder', 'more than just X, it was Y', "
            "and neat moralizing closing paragraphs.",
            "Avoid filtering verbs ('she noticed/felt/watched X happen')—render the perception "
            "directly.",
        ],
        verification_checklist=[
            "Read drafted prose for continuity consistency, cliché phrasing, and crisp formatting.",
        ],
        body=(
            "### Scene Beat Discipline\n"
            "Goal -> Friction/Complication -> Decision/Turn -> Consequence. Trust subtext."
        ),
    ),
]
