import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AgentsTable, MemoryTable, TasksTable } from "./DataTables";
import type { AgentBlueprintItem, MemoryPayload, TaskNodeItem } from "../types/orriven";

describe("DataTables UX upgrades", () => {
  it("renders TasksTable filter bar, dependency links, and Dependency Flow switch", () => {
    const tasks: TaskNodeItem[] = [
      {
        node_id: "n1",
        title: "Explore module layout",
        category: "research_analysis",
        description: "Inspect source",
        depends_on: [],
        assigned_instance_id: "agt_1",
        status: "completed",
      },
      {
        node_id: "n2",
        title: "Write final report",
        category: "research_analysis",
        description: "Summarize findings",
        depends_on: ["n1"],
        assigned_instance_id: null,
        status: "pending",
      },
    ];

    const html = renderToStaticMarkup(
      createElement(TasksTable, {
        tasks,
        instances: [
          {
            instance_id: "agt_1",
            blueprint_id: "bp_1",
            group_id: null,
            display_name: "Rowan·01",
            category: "research_analysis",
            workspace_path: ".",
            status: "completed",
          },
        ],
      })
    );

    expect(html).toContain("Filter tasks");
    expect(html).toContain("Dependency Flow");
    expect(html).toContain("1 upstream");
    expect(html).toContain("Rowan·01");
  });

  it("renders MemoryTable search input and category filter pills", () => {
    const memory: MemoryPayload = {
      recipes: [
        {
          recipe_id: "rec_1",
          domain: "coding",
          category: "engineering_build",
          title: "Verify TypeScript build",
          confidence: 0.92,
          success_count: 4,
        },
      ],
      episodes: [],
      antipatterns: [],
    };

    const html = renderToStaticMarkup(createElement(MemoryTable, { memory }));
    expect(html).toContain("Search memory");
    expect(html).toContain("Saved workflows");
    expect(html).toContain("Verify TypeScript build");
  });

  it("renders AgentsTable with all active run specialist instances alongside saved blueprints", () => {
    const blueprints: AgentBlueprintItem[] = [
      {
        blueprint_id: "bp_aria",
        name: "researcher",
        chosen_name: "Kepler",
        identity_statement: "Researches special relativity",
        version: 1,
        parent_blueprint_id: null,
        category: "research_analysis",
        tags: ["relativity"],
        lifecycle_state: "candidate",
        pinned: false,
        runs_count: 1,
        ema_score: 0.9,
        bayesian_rating: 0.72,
        calibration_score: 0.95,
      },
    ];
    const html = renderToStaticMarkup(
      createElement(AgentsTable, {
        agents: blueprints,
        instances: [
          {
            instance_id: "agt_1",
            blueprint_id: "bp_aria",
            group_id: "grp_1",
            display_name: "Kepler·01",
            category: "research_analysis",
            workspace_path: ".",
            status: "running",
          },
          {
            instance_id: "agt_2",
            blueprint_id: "bp_noether",
            group_id: "grp_1",
            display_name: "Noether·01",
            category: "research_analysis",
            workspace_path: ".",
            status: "running",
          },
        ],
        groups: [
          {
            group_id: "grp_1",
            name: "Research Analysis Group",
            category: "research_analysis",
            topology: "parallel_swarm",
            member_instance_ids: ["agt_1", "agt_2"],
          },
        ],
        onSelectAgent: () => undefined,
      })
    );

    expect(html).toContain("Active Run Specialists (2)");
    expect(html).toContain("Kepler·01");
    expect(html).toContain("Noether·01");
    expect(html).toContain("Saved Agent Blueprints (1)");
  });

  it("renders MemoryTable add-rule controls and TasksTable retry-failed button", () => {
    const memHtml = renderToStaticMarkup(
      createElement(MemoryTable, {
        memory: {
          recipes: [
            {
              recipe_id: "rcp_1",
              domain: "coding",
              category: "engineering_build",
              title: "Clean API build",
              confidence: 0.9,
              success_count: 3,
            },
          ],
          episodes: [],
          antipatterns: [],
        },
        onCreateAntipattern: async () => undefined,
        onUpdateRecipe: async () => undefined,
        onDeleteRecipe: async () => undefined,
      })
    );
    expect(memHtml).toContain("Add Rule");
    expect(memHtml).toContain("Clean API build");

    const taskHtml = renderToStaticMarkup(
      createElement(TasksTable, {
        tasks: [
          {
            node_id: "node_1",
            title: "Build",
            category: "engineering_build",
            description: "Build pkg",
            status: "completed",
            assigned_instance_id: null,
          },
          {
            node_id: "node_2",
            title: "Test",
            category: "verification",
            description: "Run tests",
            status: "failed",
            assigned_instance_id: null,
          },
        ],
        onRetryFailedNodes: () => undefined,
      })
    );
    expect(taskHtml).toContain("Retry failed nodes");
  });
});
