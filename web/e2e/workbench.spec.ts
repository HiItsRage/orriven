import { expect, test } from "@playwright/test";

test("modernized workbench dropdowns, popovers, sessions, views, and theme work cleanly", async ({
  page,
}) => {
  test.setTimeout(60_000);
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));

  await page.goto("/");
  await expect(page.getByText("Orriven", { exact: true }).first()).toBeVisible();

  // First-run onboarding wizard appears cleanly on a fresh workspace
  const wizardDialog = page.getByRole("dialog", { name: "Orriven Initial Setup" });
  await expect(wizardDialog).toBeVisible();
  await wizardDialog
    .getByRole("checkbox", {
      name: /I understand these capabilities/,
    })
    .check();
  await wizardDialog.getByRole("button", { name: /Guarded Coding Sandbox/ }).click();
  await wizardDialog.getByRole("button", { name: "Next" }).click();

  await wizardDialog.getByRole("button", { name: "Wizard LLM provider" }).click();
  await page.getByRole("option", { name: /Ollama \(Local\)/ }).click();
  await wizardDialog.getByRole("button", { name: "Next" }).click();

  await expect(wizardDialog.getByRole("button", { name: "Wizard architect model" })).toBeVisible();
  await wizardDialog.getByRole("button", { name: "Next" }).click();

  await expect(wizardDialog.getByText("Starter MCP Presets")).toBeVisible();
  await wizardDialog.getByRole("button", { name: "Next" }).click();

  await wizardDialog.getByRole("button", { name: "Complete Setup" }).click();
  await expect(wizardDialog).toHaveCount(0, { timeout: 15_000 });

  // Reloading after onboarding stays inside the initialized workbench without re-prompting
  await page.reload();
  await expect(page.getByRole("dialog", { name: "Orriven Initial Setup" })).toHaveCount(0);

  // Default session bootstraps automatically with unified chat & task composer
  await expect(
    page.getByPlaceholder("Ask Orriven anything, paste screenshots, or drop files...")
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Task domain" })).toHaveCount(0);

  // Sending a chat message shows user bubble immediately, keeps composer enabled,
  // displays live background thinking state, and renders Orriven directly on background
  await page.route("**/api/sessions/*/message/stream", async (route) => {
    await page.waitForTimeout(350);
    const ts = new Date().toISOString();
    const lines = [
      JSON.stringify({
        type: "user_saved",
        message: {
          message_id: "msg_u1",
          session_id: "ses_1",
          task_run_id: null,
          role: "user",
          content: "Summarize this repo",
          created_at: ts,
        },
      }),
      JSON.stringify({
        type: "step",
        step_id: "tool_1",
        kind: "tool",
        label: "Reading README.md",
        status: "done",
      }),
      JSON.stringify({
        type: "done",
        mode: "chat",
        task_run_id: null,
        reply: "Orriven is a multi-agent AI workbench.",
        domain: "general",
        message: {
          message_id: "msg_o1",
          session_id: "ses_1",
          task_run_id: null,
          role: "orriven",
          content: "Orriven is a multi-agent AI workbench.",
          created_at: ts,
        },
      }),
    ].join("\n");
    await route.fulfill({
      status: 200,
      contentType: "application/x-ndjson",
      body: `${lines}\n`,
    });
  });

  const composer = page.getByPlaceholder(
    "Ask Orriven anything, paste screenshots, or drop files..."
  );
  await composer.fill("Summarize this repo");
  await composer.press("Enter");

  await expect(page.locator('[data-role="user-bubble"]').last()).toContainText(
    "Summarize this repo"
  );
  await expect(composer).toBeEnabled();
  await expect(page.locator('[data-role="orriven-live"]')).toBeVisible();

  await expect(page.locator('[data-role="orriven-direct"]').last()).toContainText(
    "Orriven is a multi-agent AI workbench."
  );
  const directBg = await page
    .locator('[data-role="orriven-direct"]')
    .last()
    .evaluate((el) => getComputedStyle(el).backgroundColor);
  expect(directBg).toBe("rgba(0, 0, 0, 0)");
  await page.getByRole("button", { name: /1 step/ }).click();
  await expect(page.getByText("Reading README.md")).toBeVisible();
  await page.unroute("**/api/sessions/*/message/stream");

  // Exercise Merge autonomy SelectMenu dropdown in the composer
  await page.getByRole("button", { name: "Merge autonomy" }).click();
  await page.getByRole("option", { name: /Review edits/ }).click();
  await expect(page.getByRole("button", { name: "Merge autonomy" })).toContainText(
    "Review edits"
  );

  // Create a second session linked directly to its own distinct folder
  await page.getByRole("button", { name: "New session" }).click();
  const newSessionDialog = page.getByRole("dialog", { name: "New session" });
  await expect(newSessionDialog).toBeVisible();
  await expect(newSessionDialog.getByPlaceholder("Filter current folder...")).toBeVisible();
  await newSessionDialog.getByRole("button", { name: "New folder" }).click();
  await newSessionDialog.getByPlaceholder("Folder name...").fill("e2e-second-folder");
  await newSessionDialog.getByRole("button", { name: "Create", exact: true }).click();
  await expect(newSessionDialog.getByText(/e2e-second-folder/)).toBeVisible();
  await newSessionDialog.getByLabel("Session title").fill("Session 2");
  await newSessionDialog.getByRole("button", { name: "Create session" }).click();
  await expect(newSessionDialog).toHaveCount(0);
  await expect(page.getByText("Session 2").first()).toBeVisible();
  await expect(page.getByText("e2e-second-folder").first()).toBeVisible();

  // Open floating Workspace Target popover and test Folder Browser + GitHub token toggle
  await page.getByRole("button", { name: "Workspace target" }).click();
  await expect(page.getByRole("button", { name: "Browse local folders" })).toBeVisible();
  await page.getByRole("button", { name: "Browse local folders" }).click();
  await expect(page.getByRole("button", { name: "Project" })).toBeVisible();
  await expect(page.getByPlaceholder("Filter current folder...")).toBeVisible();

  await expect(page.getByRole("button", { name: "GitHub repo" })).toBeVisible();
  await page.getByRole("button", { name: "GitHub repo" }).click();
  await expect(
    page.getByPlaceholder("owner/repo or https://github.com/owner/repo")
  ).toBeVisible();
  await page
    .getByRole("button", { name: /Private repo token|GitHub token set/ })
    .click();
  await expect(page.getByPlaceholder(/ghp_\.\.\./)).toBeVisible();
  await page.keyboard.press("Escape");

  // Rename created session and clean up
  await page.getByRole("button", { name: "Rename Session 2" }).click();
  const titleInput = page.getByLabel("Session title");
  await titleInput.fill("Playwright Feature");
  await titleInput.press("Enter");
  await expect(page.getByText("Playwright Feature").first()).toBeVisible();

  await page
    .getByRole("button", { name: "Delete Playwright Feature" })
    .click();
  await expect(page.getByText("Playwright Feature").first()).toBeVisible();
  await page
    .getByRole("button", { name: "Confirm delete Playwright Feature" })
    .click();
  await expect(page.getByText("Playwright Feature")).toHaveCount(0);

  // Exercise canvas overlay & workspace views
  await page.getByRole("button", { name: "Hide labels" }).click();
  await page.getByRole("button", { name: "2D Table" }).click();
  await page.getByRole("button", { name: "3D View" }).click();
  await page.getByRole("button", { name: "Tasks" }).click();
  await page.getByRole("button", { name: "Dependency Flow" }).click();
  await page.getByRole("button", { name: "List" }).click();
  await page.getByRole("button", { name: "Agents" }).click();
  await page.getByRole("button", { name: "Changes" }).click();
  await expect(page.getByRole("button", { name: /Agent Proposals/ })).toBeVisible();

  // Verify idle Changes view does not continuously re-poll session or diff endpoints
  await page.waitForTimeout(900);
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(300);
  const idleApiRequests: string[] = [];
  const onReq = (req: { url: () => string }) => {
    if (req.url().includes("/api/")) idleApiRequests.push(req.url());
  };
  page.on("request", onReq);
  await page.waitForTimeout(3400);
  page.off("request", onReq);
  expect(idleApiRequests).toEqual([]);

  // Exercise Git popover rich changes & commit history when repo is attached
  const gitButton = page.locator("header").getByRole("button", { name: /^Git(\s+\d+)?$/ });
  if ((await gitButton.count()) > 0) {
    await gitButton.click();
    const gitDialog = page.getByRole("dialog", { name: "Repository Sync" });
    await expect(gitDialog).toBeVisible();
    await expect(gitDialog.getByText("ONTRIBUTING.md", { exact: true })).toHaveCount(0);
    await gitDialog.getByRole("button", { name: /^Commit History/ }).click();
    await expect(gitDialog.getByText("Initial Commit").first()).toBeVisible();
    await gitDialog.getByText("Initial Commit").first().click();
    await expect(
      gitDialog.getByRole("button", { name: /Inspect commit diff in Changes view/ })
    ).toBeVisible();
    await page.keyboard.press("Escape");
  }
  await page.getByRole("button", { name: "Memory", exact: true }).click();
  await expect(page.getByLabel("Search memory")).toBeVisible();
  await page.getByRole("button", { name: "Open command palette" }).click();
  const cmdDialog = page.getByRole("dialog", { name: "Command Palette" });
  await expect(cmdDialog).toBeVisible();
  await cmdDialog.getByRole("button", { name: /Go to Controls/ }).click();
  await expect(page.getByText("Coordinator Controls")).toBeVisible();

  // Test ControlsView custom SelectMenu dropdown
  await page.getByRole("button", { name: "Coordinator control target" }).click();
  await page.getByRole("option", { name: "All agents" }).click();

  // Navigate to Settings & Integrations and verify all 5 configuration tabs
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await expect(page.getByText("Settings & Integrations")).toBeVisible();
  await expect(page.getByText("Provider & Tier Routing")).toBeVisible();
  await expect(page.getByRole("button", { name: "Fetch Live Models" })).toBeVisible();

  // Exercise searchable Architect model dropdown & advanced tier parameters
  await page.getByRole("button", { name: "Architect model" }).click();
  await expect(
    page.getByPlaceholder("Filter retrieved models or type custom ID...")
  ).toBeVisible();
  await expect(page.getByText(/Catalog preset|Tier default/)).toHaveCount(0);
  await page.keyboard.press("Escape");
  await page
    .getByRole("button", {
      name: /Advanced tier parameters/,
    })
    .click();
  await expect(page.getByText("Max Tokens").first()).toBeVisible();
  await expect(page.getByText(/Fallback Models/i)).toHaveCount(0);

  await page.getByRole("tab", { name: "API Keys" }).click();
  await expect(page.getByText("API Keys & Tokens Vault")).toBeVisible();

  await page.getByRole("tab", { name: "Permissions & Sandbox" }).click();
  await expect(page.getByText("Permissions & Host Access")).toBeVisible();
  await expect(page.getByRole("button", { name: "Close browser on run exit" })).toBeVisible();
  const desktopSwitch = page.getByRole("switch", {
    name: "Live Desktop GUI Control",
  });
  const wasChecked = await desktopSwitch.getAttribute("aria-checked");
  await desktopSwitch.click();
  await expect(desktopSwitch).toHaveAttribute(
    "aria-checked",
    wasChecked === "true" ? "false" : "true"
  );

  await page.getByRole("tab", { name: "Coordinator & Budgets" }).click();
  await expect(page.getByText("Coordinator Defaults & Run Budgets")).toBeVisible();

  await page.getByRole("tab", { name: /MCP Integrations/ }).click();
  await expect(page.getByText("Configured MCP Servers")).toBeVisible();

  // Re-opening Setup Wizard from Settings works on demand
  await page.getByRole("button", { name: "Run Setup Wizard" }).click();
  await expect(
    page.getByRole("dialog", { name: "Orriven Initial Setup" })
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("dialog", { name: "Orriven Initial Setup" })
  ).toHaveCount(0);

  // Clicking a session in the left rail automatically navigates back to its Overview tab
  await page.getByRole("button", { name: /^Workspace (?!target)/ }).click();
  await expect(
    page.getByPlaceholder("Ask Orriven anything, paste screenshots, or drop files...")
  ).toBeVisible();

  await page.getByRole("button", { name: "Toggle color theme" }).click();
  const themeAttr = await page.evaluate(
    () => document.documentElement.dataset.theme
  );
  expect(themeAttr).toBe("light");

  // Exercise collapsible primary sidebar
  const sidebarNav = page.getByRole("navigation", { name: "Primary sidebar" });
  const expandedBox = await sidebarNav.boundingBox();
  expect(expandedBox?.width).toBeGreaterThan(200);
  await page.getByRole("button", { name: "Collapse sidebar" }).click();
  await page.waitForTimeout(220);
  const collapsedBox = await sidebarNav.boundingBox();
  expect(collapsedBox?.width).toBeLessThan(80);
  await page.getByRole("button", { name: "Expand sidebar" }).click();
  await page.waitForTimeout(220);
  const reExpandedBox = await sidebarNav.boundingBox();
  expect(reExpandedBox?.width).toBeGreaterThan(200);

  expect(errors).toEqual([]);
});

test("3D scene renders clusters, shared blackboard shards, cognitive badges, and built folders", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));

  await page.route("**/api/agents*", async (route) => {
    await route.fulfill({
      json: [
        {
          blueprint_id: "bp_1",
          name: "forge-dev",
          chosen_name: "Kestrel",
          identity_statement: "Builds modules cleanly",
          version: 1,
          parent_blueprint_id: null,
          category: "engineering_build",
          tags: ["python"],
          lifecycle_state: "elite",
          pinned: false,
          runs_count: 9,
          ema_score: 0.92,
          bayesian_rating: 0.85,
          calibration_score: 0.9,
        },
      ],
    });
  });

  await page.route("**/api/sessions/ses_*", async (route) => {
    if (
      route.request().url().includes("/git/") ||
      route.request().url().includes("/message")
    ) {
      return route.continue();
    }
    const resp = await route.fetch();
    const data = await resp.json();
    data.runs = [
      {
        task_run_id: "run_live",
        goal: "Organize modules and verify suite",
        domain: "coding",
        project_root: data.session.project_root,
        workspace_mode: "git",
        autonomy: "auto",
        status: "running",
        budget_usd: 5.0,
        spent_usd: 0.08,
        total_tokens: 900,
        created_at: "2026-11-25T20:10:00Z",
      },
    ];
    data.active_run_detail = {
      run: data.runs[0],
      nodes: [],
      groups: [
        {
          group_id: "grp_eng",
          name: "Engineering Group",
          category: "engineering_build",
          topology: "parallel_swarm",
          member_instance_ids: ["agt_kestrel"],
        },
      ],
      instances: [
        {
          instance_id: "agt_kestrel",
          blueprint_id: "bp_1",
          group_id: "grp_eng",
          display_name: "Kestrel",
          category: "engineering_build",
          workspace_path: data.session.project_root,
          status: "running",
        },
      ],
      cognitive_states: [
        {
          instance_id: "agt_kestrel",
          chosen_name: "Kestrel",
          current_phase: "act",
          working_beliefs: ["Structuring src_env/ cleanly"],
          epistemic_confidence: 0.91,
          role_fit_score: 0.93,
          cognitive_load: 0.4,
          drift_count: 0,
        },
      ],
      messages: [
        {
          message_id: "m_1",
          sender_id: "orriven",
          recipient_id: "agt_kestrel",
          kind: "broadcast_decision",
          summary: "Prioritize verified module boundaries",
          body: "Keep clean modules",
          timestamp: "2026-11-25T20:10:02Z",
        },
        {
          message_id: "m_2",
          sender_id: "agt_kestrel",
          recipient_id: "all",
          kind: "provide_info",
          summary: "Shared module boundaries ready for peers",
          body: "Updated shared contract",
          timestamp: "2026-11-25T20:10:05Z",
        },
      ],
      proposals: [],
      evaluations: [
        {
          eval_id: "ev_1",
          task_node_id: "n1",
          agent_instance_id: "agt_kestrel",
          composite_score: 0.92,
          verdict: "accept",
          evidence: ["tests passed"],
          created_at: "2026-11-25T20:10:08Z",
        },
      ],
      reassignments: [],
      events: [
        {
          event_id: "e_dir",
          task_run_id: "run_live",
          event_type: "workspace_updated",
          source_id: "agt_kestrel",
          summary: "Kestrel created folder src_env.",
          payload: { kind: "dir", path: "src_env", agent_id: "agt_kestrel" },
          timestamp: "2026-11-25T20:10:04Z",
        },
        {
          event_id: "e_bb",
          task_run_id: "run_live",
          event_type: "blackboard_updated",
          source_id: "agt_kestrel",
          summary: "Kestrel shared info 'module_layout'.",
          payload: { key: "module_layout", preview: "src_env/" },
          timestamp: "2026-11-25T20:10:05Z",
        },
      ],
      neuro_signal: {
        target_scope: "global",
        target_id: null,
        exploration_gain: 0.35,
        precision_rigor: 0.7,
        attention_priority: 0.5,
        inhibitory_damping: 0.0,
        directive_note: null,
      },
    };
    await route.fulfill({ response: resp, json: data });
  });

  await page.goto("/");
  await expect(page.getByText("ORRIVEN", { exact: true })).toBeVisible();
  await expect(page.getByText("· 1 shared")).toBeVisible();
  await expect(page.getByText(/Engineering Group/)).toBeVisible();
  await expect(page.getByText("Kestrel").first()).toBeVisible();
  await expect(page.getByText(/act 91%/)).toBeVisible();
  await expect(page.getByText("· src_env/")).toBeVisible();
  await expect(page.getByTestId("background-live-agents")).toContainText("91% conf");
  await expect(page.getByText("Folders / Orriven")).toBeVisible();

  await page.getByRole("tab", { name: "Messages" }).click();
  const msgRows = page.locator('[data-testid="inter-agent-message-row"]');
  await expect(msgRows).toHaveCount(2);
  await expect(msgRows.nth(0)).toContainText("Direct");
  await expect(msgRows.nth(0)).toContainText("Orriven");
  await expect(msgRows.nth(0)).toContainText("Kestrel");
  await expect(msgRows.nth(0)).not.toContainText("agt_kestrel");
  await expect(msgRows.nth(1)).toContainText("General");
  await expect(msgRows.nth(1)).toContainText("Kestrel");
  await expect(msgRows.nth(1)).toContainText("All agents");

  expect(errors).toEqual([]);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("independent Simulation mode renders biome environment, controls HUD, and tick scrubber", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));

  const simRecord = {
    sim_id: "sim_eco_e2e",
    title: "Alpine Predator-Prey Biome",
    prompt: "Simulate predator-prey ecosystem dynamics in a 3D habitat",
    biome: "ecosystem",
    scale: "human_scale",
    simulation_mode: "swarm_boids",
    status: "ready",
    current_tick: 2,
    environment: {
      title: "Alpine Predator-Prey Biome",
      biome: "ecosystem",
      description: "Meadow, water basin, and north canopy simulation.",
      floor_radius: 7.0,
      accent_color: "#34d399",
      ambient_color: "#0d1a14",
      orriven_mode: "anchor",
      view_mode: "3d",
      active_systems: ["ecology_trophic", "social_trust", "scalar_field"],
      laws: ["predator_prey_trophic_flow"],
      parameters: { prey_birth: 0.45 },
      param_specs: [
        { key: "prey_birth", label: "Prey Growth", min: 0.1, max: 1.0, step: 0.05, default: 0.45 },
      ],
      custom_hud: {
        theme: { preset: "tactical", accent_color: "#34d399" },
        panels: [
          {
            id: "command_menu",
            title: "Alpine Command Menu",
            anchor: "top-right",
            controls: [
              { id: "step_btn", type: "button", label: "Advance Season", variant: "primary", action: { kind: "step", ticks: 2 } },
            ],
          },
        ],
      },
      custom_rules: [],
      zones: [
        { id: "meadow", label: "Foraging Meadow", x: -3.1, y: 0, z: 1.8, radius: 1.6, color: "#34d399" },
        { id: "stream", label: "Water Basin", x: 2.6, y: 0, z: 2.2, radius: 1.4, color: "#38bdf8" },
      ],
      structures: [
        { id: "tree_1", shape: "tree", label: "Ancient Pine", x: -3.8, y: 0, z: -1.8, scale: 1.25, color: "#34d399" },
      ],
    },
    created_at: "2026-11-28T12:00:00Z",
    updated_at: "2026-11-28T12:00:03Z",
  };

  const simEvents = [
    {
      event_id: "sim_env_1",
      sim_id: "sim_eco_e2e",
      tick: 0,
      event_type: "simulation_environment",
      source_id: "simulation",
      summary: "Created 3D ecosystem environment 'Alpine Predator-Prey Biome'.",
      payload: simRecord.environment,
      created_at: "2026-11-28T12:00:01Z",
    },
    {
      event_id: "sim_step_1",
      sim_id: "sim_eco_e2e",
      tick: 1,
      event_type: "simulation_step",
      source_id: "simulation",
      summary: "Tick 1: Rabbit herd grazing",
      payload: {
        tick: 1,
        summary: "Rabbit herd foraging in meadow",
        actor_moves: [],
        entities: [
          { id: "rabbit_1", kind: "prey", label: "Rabbit", x: -2.9, y: 0, z: 1.5, color: "#34d399", scale: 0.9 },
        ],
        interactions: [],
        metrics: { prey: 48, predators: 7 },
      },
      created_at: "2026-11-28T12:00:02Z",
    },
    {
      event_id: "sim_step_2",
      sim_id: "sim_eco_e2e",
      tick: 2,
      event_type: "simulation_step",
      source_id: "simulation",
      summary: "Tick 2: Predator patrol around Water Basin",
      payload: {
        tick: 2,
        summary: "Predators patrol Water Basin sector",
        actor_moves: [],
        entities: [
          { id: "fox_1", kind: "predator", label: "Fox", x: 2.1, y: 0, z: 2.0, color: "#f97316", scale: 1.1 },
        ],
        interactions: [],
        metrics: { prey: 41, predators: 11 },
      },
      created_at: "2026-11-28T12:00:03Z",
    },
  ];

  const simRecordTick3 = { ...simRecord, current_tick: 3, updated_at: "2026-11-28T12:00:08Z" };
  const step3Event = {
    event_id: "sim_step_3",
    sim_id: "sim_eco_e2e",
    tick: 3,
    event_type: "simulation_step",
    source_id: "simulation",
    summary: "Tick 3: Frost wave reduced alpine forage",
    payload: {
      tick: 3,
      summary: "Frost shock lowered forage across meadow",
      actor_moves: [],
      entities: [
        { id: "fox_1", kind: "predator", label: "Fox", x: 1.6, y: 0, z: 1.8, color: "#f97316", scale: 1.1 },
      ],
      interactions: [],
      metrics: { prey: 36, predators: 10 },
    },
    created_at: "2026-11-28T12:00:08Z",
  };

  await page.route("**/api/simulations**", async (route) => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname.endsWith("/api/simulations")) {
      await route.fulfill({ json: [simRecord] });
      return;
    }
    if (pathname.endsWith("/api/simulations/sim_eco_e2e")) {
      await route.fulfill({
        json: {
          simulation: simRecord,
          events: simEvents,
          messages: [],
          runs: [],
          assets: [],
          files: [
            {
              path: "sim_model.py",
              name: "sim_model.py",
              size_bytes: 120,
              kind: "data",
              mime_type: "text/x-python",
              is_text: true,
              is_asset: false,
              url: "/api/simulations/sim_eco_e2e/files/sim_model.py",
              updated_at: "2026-11-28T12:00:00Z",
            },
          ],
        },
      });
      return;
    }
    if (pathname.endsWith("/api/simulations/sim_eco_e2e/files/sim_model.py")) {
      await route.fulfill({
        json: {
          path: "sim_model.py",
          binary: false,
          mime_type: "text/x-python",
          size_bytes: 48,
          content: "def on_step(state):\n    return {}\n",
        },
      });
      return;
    }
    if (pathname.endsWith("/api/simulations/sim_eco_e2e/control")) {
      const body = route.request().postDataJSON() as { view_mode?: string };
      const vm = body.view_mode ?? "3d";
      const updatedEnv = { ...simRecord.environment, view_mode: vm };
      const updatedSim = { ...simRecord, environment: updatedEnv };
      await route.fulfill({
        json: {
          status: "applied",
          simulation: updatedSim,
          events: [
            {
              event_id: `sim_vm_${vm}`,
              sim_id: "sim_eco_e2e",
              tick: 2,
              event_type: "simulation_environment",
              source_id: "simulation",
              summary: `Switched viewport to ${vm.toUpperCase()} mode.`,
              payload: updatedEnv,
              created_at: "2026-11-28T12:00:04Z",
            },
          ],
        },
      });
      return;
    }
    if (pathname.endsWith("/api/simulations/sim_eco_e2e/message/stream")) {
      const messagesPayload = [
        {
          message_id: "sm_user_1",
          sim_id: "sim_eco_e2e",
          sim_run_id: "simrun_e2e_1",
          role: "user",
          content: "Inject a frost shock and advance survival",
          created_at: "2026-11-28T12:00:06Z",
        },
        {
          message_id: "sm_asst_1",
          sim_id: "sim_eco_e2e",
          sim_run_id: "simrun_e2e_1",
          role: "assistant",
          content: "Frost shock stepped through Tick 3.",
          created_at: "2026-11-28T12:00:08Z",
        },
      ];
      const runsPayload = [
        {
          sim_run_id: "simrun_e2e_1",
          sim_id: "sim_eco_e2e",
          prompt: "Inject a frost shock and advance survival",
          status: "completed",
          active_systems: ["ecology_trophic", "social_trust", "scalar_field"],
          summary: "Frost shock stepped through Tick 3.",
          steps: [{ tool: "sim_step", summary: "Frost wave reduced alpine forage" }],
          started_at: "2026-11-28T12:00:06Z",
          finished_at: "2026-11-28T12:00:08Z",
        },
      ];
      const sseBody = [
        `data: ${JSON.stringify({ type: "run_started", run: runsPayload[0] })}`,
        `data: ${JSON.stringify({ type: "step", label: "sim_step: Frost wave reduced alpine forage" })}`,
        `data: ${JSON.stringify({ type: "events", simulation: simRecordTick3, events: [step3Event] })}`,
        `data: ${JSON.stringify({
          type: "done",
          simulation: simRecordTick3,
          events: [...simEvents, step3Event],
          messages: messagesPayload,
          runs: runsPayload,
        })}`,
      ].join("\n\n") + "\n\n";
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: sseBody,
      });
      return;
    }
    await route.continue();
  });

  await page.goto("/");
  await page.getByRole("button", { name: "Simulation", exact: true }).click();

  const studio = page.getByTestId("simulation-studio");
  await expect(studio).toBeVisible();
  await expect(studio.locator("select")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Simulation session", exact: true })
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Share or export simulation", exact: true })
  ).toBeVisible();
  await expect(
    studio.getByRole("button", { name: "Attach simulation assets or files", exact: true })
  ).toBeVisible();
  await expect(page.getByTestId("custom-hud-panel-command_menu")).toBeVisible();

  // Switch seamlessly between 2D, 2D+3D Hybrid, and back to 3D
  await studio.getByRole("button", { name: "2D", exact: true }).click();
  await expect(page.getByTestId("simulation-2d-canvas")).toBeVisible();
  await studio.getByRole("button", { name: "2D+3D", exact: true }).click();
  await expect(page.getByTestId("simulation-2d-canvas")).toBeVisible();
  await studio.getByRole("button", { name: "3D", exact: true }).click();

  // Inspect local coded simulation workspace drawer
  await studio.getByRole("button", { name: "Workspace" }).click();
  const drawer = page.getByTestId("simulation-workspace-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText("sim_model.py").first()).toBeVisible();
  await drawer.getByRole("button", { name: "Close workspace drawer", exact: true }).click();

  const hud = page.locator('[data-role="simulation-hud"]');
  await expect(hud).toBeVisible();
  await expect(hud.getByText("Alpine Predator-Prey Biome")).toBeVisible();
  await expect(hud.getByText("ecosystem", { exact: true })).toBeVisible();
  await expect(hud.getByText("Tick 2", { exact: true })).toBeVisible();
  await expect(page.getByText("prey:")).toBeVisible();
  await expect(page.getByText("41", { exact: true })).toBeVisible();
  await expect(page.getByText("Orriven Overseer", { exact: true })).toBeVisible();
  await expect(page.getByText("Foraging Meadow")).toBeVisible();

  // Open Rules drawer inside HUD and verify custom SelectMenu dropdowns (zero native <select>)
  await hud.getByRole("button", { name: "Toggle live laws and parameters", exact: true }).click();
  await expect(
    hud.getByRole("button", { name: "Custom rule target attribute", exact: true })
  ).toBeVisible();
  await expect(studio.locator("select")).toHaveCount(0);

  // Send conversational simulation instruction and confirm SSE updates chat + viewport tick
  await studio
    .getByPlaceholder("Describe a world, twist the rules, or drop files...")
    .fill("Inject a frost shock and advance survival");
  await studio.getByRole("button", { name: "Simulate", exact: true }).click();
  await expect(studio.getByText("Frost shock stepped through Tick 3.")).toBeVisible();
  await expect(hud.getByText("Tick 3", { exact: true })).toBeVisible();
  await expect(page.getByText("36", { exact: true })).toBeVisible();

  await hud.getByRole("button", { name: "Pause simulation" }).click();
  await expect(hud.getByRole("button", { name: "Play simulation" })).toBeVisible();

  const followBtn = hud.getByRole("button", { name: "Follow Orriven" });
  await followBtn.click();

  const scrubber = hud.getByRole("slider", { name: "Simulation tick scrubber" });
  await scrubber.fill("0");
  await expect(hud.getByText("Tick 1", { exact: true })).toBeVisible();
  await expect(page.getByText("48", { exact: true })).toBeVisible();

  expect(errors).toEqual([]);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("chat composer supports attaching images & files, previews, and sending vision payloads", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));

  await page.goto("/");
  // Wait for a real session to be active before staging files.
  // The composer textarea is disabled until activeSessionId is set; once it
  // becomes enabled we know the session ID won't change and clear our staged list.
  await expect(
    page.getByPlaceholder("Ask Orriven anything, paste screenshots, or drop files...")
  ).toBeEnabled();
  await expect(
    page.getByRole("button", { name: "Attach files or images" })
  ).toBeVisible();

  const tinyPng = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
    "base64"
  );
  const fileInput = page.getByLabel("Attach files input");
  await fileInput.setInputFiles([
    {
      name: "diagram.png",
      mimeType: "image/png",
      buffer: tinyPng,
    },
    {
      name: "design-notes.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("# Architecture Notes\n\nEmbedding search checks these sections.\n"),
    },
  ]);

  const staged = page.locator('[data-testid="staged-attachments"]');
  await expect(staged).toBeVisible();
  await expect(staged.getByText("diagram.png")).toBeVisible();
  await expect(staged.getByText("design-notes.md")).toBeVisible();
  await expect(staged.locator("img")).toHaveCount(1);

  // Removing and re-staging verifies attachment management before send
  await staged.getByRole("button", { name: "Remove design-notes.md" }).click();
  await expect(staged.getByText("design-notes.md")).toHaveCount(0);
  await fileInput.setInputFiles({
    name: "design-notes.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# Architecture Notes\n\nEmbedding search checks these sections.\n"),
  });
  await expect(staged.getByText("design-notes.md")).toBeVisible();
  // Allow FileReader async DataURL encoding to fully settle in React state
  // before we register the route and click Send, so attachments are present.
  await page.waitForTimeout(300);

  let capturedRequest: {
    content?: string;
    attachments?: Array<{ name: string; mime_type: string; data_url: string }>;
  } = {};

  await page.route("**/api/sessions/*/message/stream", async (route) => {
    capturedRequest = route.request().postDataJSON() as typeof capturedRequest;
    const ts = new Date().toISOString();
    const savedAtts = (capturedRequest.attachments ?? []).map((att, idx) => ({
      attachment_id: `att_e2e_${idx}`,
      name: att.name,
      mime_type: att.mime_type,
      kind: att.mime_type.startsWith("image/") ? "image" : "text",
      size_bytes: att.data_url.length,
      rel_path: `.orriven/attachments/att_e2e_${idx}_${att.name}`,
      url: att.data_url,
    }));
    const lines = [
      JSON.stringify({
        type: "user_saved",
        message: {
          message_id: "msg_att_u1",
          session_id: "ses_1",
          task_run_id: null,
          role: "user",
          content: capturedRequest.content ?? "",
          attachments: savedAtts,
          created_at: ts,
        },
      }),
      JSON.stringify({
        type: "done",
        mode: "chat",
        task_run_id: null,
        reply: "Inspected `diagram.png` and `design-notes.md`.",
        domain: "general",
        message: {
          message_id: "msg_att_o1",
          session_id: "ses_1",
          task_run_id: null,
          role: "orriven",
          content: "Inspected `diagram.png` and `design-notes.md`.",
          created_at: ts,
        },
      }),
    ].join("\n");
    await route.fulfill({
      status: 200,
      contentType: "application/x-ndjson",
      body: `${lines}\n`,
    });
  });

  const composer = page.getByPlaceholder(
    "Ask Orriven anything, paste screenshots, or drop files..."
  );
  await composer.fill("Inspect this diagram and doc");
  await page.getByRole("button", { name: "Send" }).click();

  await expect(staged).toHaveCount(0);
  await expect(page.locator('[data-role="orriven-direct"]').last()).toContainText(
    "Inspected diagram.png and design-notes.md."
  );
  expect(
    capturedRequest.attachments?.length,
    `captured=${JSON.stringify({ keys: Object.keys(capturedRequest), len: capturedRequest.attachments?.length })}`
  ).toBe(2);

  const lastBubble = page.locator('[data-role="user-bubble"]').last();
  await expect(lastBubble).toContainText("Inspect this diagram and doc");
  await expect(lastBubble).toContainText("diagram.png");
  await expect(lastBubble).toContainText("design-notes.md");
  await expect(lastBubble.locator("img")).toHaveCount(1);
  expect(capturedRequest.attachments?.[0]?.name).toBe("diagram.png");
  expect(capturedRequest.attachments?.[0]?.data_url).toMatch(/^data:image\/png;base64,/);
  expect(capturedRequest.attachments?.[1]?.name).toBe("design-notes.md");

  expect(errors).toEqual([]);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("token badges, memory compaction, and metrics benchmark lab work cleanly", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));

  await page.goto("/");
  await expect(
    page.getByPlaceholder("Ask Orriven anything, paste screenshots, or drop files...")
  ).toBeEnabled();

  let turnNum = 0;
  await page.route("**/api/sessions/*/message/stream", async (route) => {
    turnNum += 1;
    const body = route.request().postDataJSON() as { content?: string };
    const ts = new Date().toISOString();
    const lines = [
      JSON.stringify({
        type: "user_saved",
        message: {
          message_id: `msg_tok_u_${turnNum}`,
          session_id: "ses_1",
          task_run_id: null,
          role: "user",
          content: body.content ?? "",
          created_at: ts,
        },
      }),
      JSON.stringify({
        type: "done",
        mode: "chat",
        task_run_id: null,
        reply: `Answer #${turnNum} with telemetry.`,
        domain: "general",
        message: {
          message_id: `msg_tok_o_${turnNum}`,
          session_id: "ses_1",
          task_run_id: null,
          role: "orriven",
          content: `Answer #${turnNum} with telemetry.`,
          prompt_tokens: 120,
          completion_tokens: 35,
          cost_usd: 0.0014,
          latency_ms: 210,
          model_used: "openai/gpt-4.1",
          created_at: ts,
        },
        session_usage: {
          session_id: "ses_1",
          prompt_tokens: 120 * turnNum,
          completion_tokens: 35 * turnNum,
          total_tokens: 155 * turnNum,
          cost_usd: 0.0014 * turnNum,
          requests: turnNum,
          messages: turnNum,
          runs: 0,
          run_tokens: 0,
          run_cost_usd: 0,
        },
        memory_status: {
          message_count: turnNum * 2,
          total_chars: 400 * turnNum,
          estimated_tokens: 100 * turnNum,
          context_window_tokens: 128000,
          compaction_threshold_tokens: 10000,
          budget_utilization_pct: turnNum * 2.5,
          context_utilization_pct: 0.2,
          has_compacted_summary: false,
          needs_compaction: false,
        },
      }),
    ].join("\n");
    await route.fulfill({
      status: 200,
      contentType: "application/x-ndjson",
      body: `${lines}\n`,
    });
  });

  const composer = page.getByPlaceholder(
    "Ask Orriven anything, paste screenshots, or drop files..."
  );
  await composer.fill("Turn one prompt");
  await composer.press("Enter");
  await expect(page.locator('[data-testid="message-token-badge"]').last()).toContainText(
    "155 tok (120↑ 35↓)"
  );
  await expect(page.locator('[data-testid="session-token-counter"]')).toContainText("155 tok");

  await composer.fill("Turn two prompt");
  await composer.press("Enter");
  await expect(page.locator('[data-testid="session-token-counter"]')).toContainText("310 tok");
  await expect(page.getByRole("button", { name: /^ctx / })).toBeVisible();

  // Verify composer controls and token/context indicators fit cleanly on a single row
  const attachBox = await page.getByRole("button", { name: "Attach files or images" }).boundingBox();
  const autonomyBox = await page.getByRole("button", { name: "Merge autonomy" }).boundingBox();
  const tokBox = await page.locator('[data-testid="session-token-counter"]').boundingBox();
  const ctxBox = await page.getByRole("button", { name: /^ctx / }).boundingBox();
  const sendBox = await page.getByRole("button", { name: "Send" }).boundingBox();
  expect(attachBox && autonomyBox && tokBox && ctxBox && sendBox).toBeTruthy();
  const midY = (b: { y: number; height: number }) => b.y + b.height / 2;
  expect(Math.abs(midY(attachBox!) - midY(sendBox!))).toBeLessThan(6);
  expect(Math.abs(midY(autonomyBox!) - midY(sendBox!))).toBeLessThan(6);
  expect(Math.abs(midY(tokBox!) - midY(sendBox!))).toBeLessThan(6);
  expect(Math.abs(midY(ctxBox!) - midY(sendBox!))).toBeLessThan(6);

  await page.unroute("**/api/sessions/*/message/stream");

  await page.route("**/api/sessions/*/compact", async (route) => {
    const ts = new Date().toISOString();
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        compacted: true,
        compacted_count: 2,
        tokens_before: 200,
        tokens_after: 40,
        used_fallback: false,
        messages: [
          {
            message_id: "smsg_cmp_1",
            session_id: "ses_1",
            task_run_id: null,
            role: "system",
            content: "[Compacted summary of 2 earlier message(s)]\nPreserved key context.",
            created_at: ts,
          },
        ],
        memory_status: {
          message_count: 1,
          total_chars: 60,
          estimated_tokens: 40,
          context_window_tokens: 128000,
          compaction_threshold_tokens: 10000,
          budget_utilization_pct: 0.4,
          context_utilization_pct: 0.03,
          has_compacted_summary: true,
          needs_compaction: false,
        },
        session_usage: {
          session_id: "ses_1",
          prompt_tokens: 240,
          completion_tokens: 70,
          total_tokens: 310,
          cost_usd: 0.0028,
          requests: 2,
          messages: 2,
          runs: 0,
          run_tokens: 0,
          run_cost_usd: 0,
        },
      }),
    });
  });

  await page.getByRole("button", { name: /^ctx / }).click();
  await expect(page.locator('[data-role="compacted-memory"]')).toContainText(
    "Compacted summary of 2 earlier message(s)"
  );
  await page.locator('[data-role="compacted-memory"] button').click();
  await expect(page.locator('[data-role="compacted-memory"]')).toContainText(
    "Preserved key context."
  );

  await page.route("**/api/benchmark", async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          benchmark_id: "bench_e2e",
          prompt: "Compare speed",
          system_prompt: "Be concise.",
          expected_substring: null,
          models: ["gemini/gemini-2.5-flash", "openai/gpt-4.1"],
          results: [
            {
              model: "gemini/gemini-2.5-flash",
              status: "ok",
              prompt_tokens: 45,
              completion_tokens: 25,
              total_tokens: 70,
              cost_usd: 0.0002,
              latency_ms: 82,
              tokens_per_sec: 304.9,
              output: "Flash fast answer.",
              matched_expected: null,
              error: null,
            },
            {
              model: "openai/gpt-4.1",
              status: "ok",
              prompt_tokens: 45,
              completion_tokens: 28,
              total_tokens: 73,
              cost_usd: 0.0018,
              latency_ms: 240,
              tokens_per_sec: 116.7,
              output: "GPT-4.1 detailed answer.",
              matched_expected: null,
              error: null,
            },
          ],
          fastest_model: "gemini/gemini-2.5-flash",
          cheapest_model: "gemini/gemini-2.5-flash",
          passed_count: 2,
          total_models: 2,
          created_at: new Date().toISOString(),
        }),
      });
      return;
    }
    await route.continue();
  });

  await page.getByRole("button", { name: "Metrics", exact: true }).click();
  await expect(page.getByText("Token Metrics & Model Benchmark Lab")).toBeVisible();
  await expect(page.getByTestId("metrics-live-badge")).toContainText("Live");
  await expect(page.getByText("Per-Model Breakdown")).toBeVisible();

  await page.getByRole("tab", { name: "Benchmark & Compare Models" }).click();
  await page.getByRole("button", { name: "Run Benchmark" }).click();
  await expect(page.getByText("Fastest: gemini/gemini-2.5-flash")).toBeVisible();
  await expect(page.getByText("Flash fast answer.")).toBeVisible();
  await expect(page.getByText("GPT-4.1 detailed answer.")).toBeVisible();

  // Verify live sandbox command card (!command) renders in chat & InspectorDrawer shows agent cognition + contributions
  await page.request.patch("/api/settings", {
    data: { sandbox: { allow_pc_exec: true } },
  });
  await page.getByRole("button", { name: /^Overview$/ }).click();
  const promptInput = page.getByPlaceholder(
    "Ask Orriven anything, paste screenshots, or drop files..."
  );
  await promptInput.fill("!echo e2e-sandbox-ok");
  await promptInput.press("Enter");
  await expect(page.locator('[data-role="sandbox-command-card"]').first()).toContainText(
    "e2e-sandbox-ok"
  );
  await page.request.patch("/api/settings", {
    data: { sandbox: { allow_pc_exec: false } },
  });

  // Verify rich markup rendering (titles, colors, sizes, tables, menus & clickable workspace file links)
  await page.route("**/api/sessions/*/message/stream", async (route) => {
    const ts = new Date().toISOString();
    const richReply = [
      "# Markup Walkthrough",
      "",
      'Status: <span style="color: #2ec4b6; font-size: 16px">Healthy</span> with **bold** and *italic*.',
      "",
      "Check [package.json](package.json#L1-L6) directly.",
      "",
      "| Area | State |",
      "| :--- | ---: |",
      "| Markup | Ready |",
      "",
      "<details><summary>Options Menu</summary>Inside expandable menu.</details>",
    ].join("\n");
    const lines = [
      JSON.stringify({
        type: "user_saved",
        message: {
          message_id: "msg_mk_u1",
          session_id: "ses_1",
          task_run_id: null,
          role: "user",
          content: "Show markup",
          created_at: ts,
        },
      }),
      JSON.stringify({
        type: "done",
        mode: "chat",
        task_run_id: null,
        reply: richReply,
        domain: "general",
        message: {
          message_id: "msg_mk_o1",
          session_id: "ses_1",
          task_run_id: null,
          role: "orriven",
          content: richReply,
          created_at: ts,
        },
      }),
    ].join("\n");
    await route.fulfill({
      status: 200,
      contentType: "application/x-ndjson",
      body: `${lines}\n`,
    });
  });

  await promptInput.fill("Show markup");
  await promptInput.press("Enter");
  const orrivenMsg = page.locator('[data-role="orriven-direct"]').last();
  await expect(orrivenMsg.getByRole("heading", { name: "Markup Walkthrough" })).toBeVisible();
  await expect(orrivenMsg.locator("table")).toContainText("Markup");
  await expect(orrivenMsg.getByText("Healthy")).toBeVisible();
  await orrivenMsg.locator('[data-role="markup-menu"] button').click();
  await expect(orrivenMsg).toContainText("Inside expandable menu.");
  await orrivenMsg.locator('[data-role="file-link"]').first().click();
  const fileDialog = page.getByTestId("file-preview-dialog");
  await expect(fileDialog).toBeVisible();
  await expect(fileDialog).toContainText("orriven-workbench");
  await page.getByRole("button", { name: "Close file preview" }).click();
  await expect(fileDialog).toHaveCount(0);
  await page.unroute("**/api/sessions/*/message/stream");

  // Exercise collapsible right-side Workspace File Browser: view code, edit Markdown with markup toolbar, and collapse/expand
  const filesSidebar = page.getByTestId("project-files-sidebar");
  await expect(filesSidebar).toBeVisible();
  await filesSidebar.getByPlaceholder("Find file in project...").fill("package.json");
  await filesSidebar.getByRole("button", { name: /package\.json/ }).first().click();

  const editorPane = page.getByTestId("project-file-editor-pane");
  await expect(editorPane).toBeVisible();
  await expect(editorPane.getByRole("button", { name: "View" })).toBeVisible();
  await expect(editorPane.getByText("orriven-workbench").first()).toBeVisible();

  await filesSidebar.getByLabel("Clear file search").click();

  // Route a Markdown file read & save so we test markup Preview/Split/Edit cleanly without dirtying disk
  const filesRoutePattern = /\/api\/sessions\/[^/]+\/files(?:\?|$)/;
  const fileRoutePattern = /\/api\/sessions\/[^/]+\/file(?:\?|$)/;
  await page.route(filesRoutePattern, async (route) => {
    const url = route.request().url();
    if (url.includes("q=guide.md")) {
      await route.fulfill({
        json: {
          root: "web",
          path: ".",
          entries: [
            { name: "guide.md", path: "guide.md", kind: "file", size_bytes: 42, ext: ".md" },
          ],
        },
      });
      return;
    }
    await route.continue();
  });
  await page.route(fileRoutePattern, async (route) => {
    const req = route.request();
    if (req.method() === "PUT") {
      const reqBody = req.postDataJSON() as { path?: string; content?: string };
      await route.fulfill({
        json: {
          path: reqBody.path ?? "guide.md",
          abs_path: "guide.md",
          size_bytes: (reqBody.content ?? "").length,
          total_lines: (reqBody.content ?? "").split("\n").length,
        },
      });
      return;
    }
    if (req.url().includes("path=guide.md")) {
      await route.fulfill({
        json: {
          path: "guide.md",
          abs_path: "guide.md",
          total_lines: 3,
          start_line: null,
          end_line: null,
          view_start: 1,
          view_end: 3,
          truncated: false,
          lines: [
            { line: 1, text: "# Guide" },
            { line: 2, text: "" },
            { line: 3, text: "**Initial** markup." },
          ],
          content: "# Guide\n\n**Initial** markup.",
        },
      });
      return;
    }
    await route.continue();
  });

  await filesSidebar.getByPlaceholder("Find file in project...").fill("guide.md");
  await filesSidebar.getByRole("button", { name: /guide\.md/ }).first().click();
  await expect(page.getByTestId("project-file-markup-preview")).toContainText("Initial");

  await editorPane.getByRole("button", { name: "Split" }).click();
  await expect(editorPane.getByRole("button", { name: "Heading" })).toBeVisible();
  await expect(editorPane.getByRole("button", { name: "Bold" })).toBeVisible();
  const textarea = editorPane.getByLabel("Project file editor");
  await expect(textarea).toBeVisible();
  await textarea.fill("# Guide\n\n## Live Sidebar Edit\n**Verified** markup preview.");
  await expect(page.getByTestId("project-file-markup-preview")).toContainText("Live Sidebar Edit");
  await editorPane.getByRole("button", { name: "Save project file" }).click();
  await expect(editorPane.getByText("Saved", { exact: true })).toBeVisible();
  await page.unroute(fileRoutePattern);
  await page.unroute(filesRoutePattern);

  // Collapse & re-expand right file browser sidebar
  await page.getByRole("button", { name: "Collapse file browser" }).click();
  await expect(filesSidebar).toHaveCount(0);
  await page.getByRole("button", { name: "Expand file browser" }).click();
  await expect(page.getByTestId("project-files-sidebar")).toBeVisible();

  // Switch to Agents view and click an agent row to verify rich cognition/contribution InspectorDrawer
  await page.route("**/api/agents*", async (route) => {
    await route.fulfill({
      json: [
        {
          blueprint_id: "bp_e2e_ins",
          name: "forge-dev",
          chosen_name: "Kestrel",
          identity_statement: "Builds modules cleanly",
          version: 1,
          parent_blueprint_id: null,
          category: "engineering_build",
          tags: ["python"],
          lifecycle_state: "elite",
          pinned: false,
          runs_count: 9,
          ema_score: 0.92,
          bayesian_rating: 0.85,
          calibration_score: 0.9,
        },
      ],
    });
  });
  await page.reload();
  await page.getByRole("button", { name: "Agents", exact: true }).click();
  await page.getByText("Kestrel").first().click();
  const inspector = page.locator('[data-testid="agent-inspector-drawer"]');
  await expect(inspector).toBeVisible();
  await expect(
    inspector.locator('[data-testid="agent-cognition-section"]')
  ).toContainText("Thinking & Cognition Summary");
  await expect(
    inspector.locator('[data-testid="agent-contributions-section"]')
  ).toContainText("Latest Contributions");

  expect(errors).toEqual([]);
  await page.unrouteAll({ behavior: "ignoreErrors" });
});
