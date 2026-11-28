import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SessionChatPanel } from "./SessionChatPanel";
import type { RunDetailPayload, SessionItem } from "../types/orriven";

describe("SessionChatPanel live background operations", () => {
  it("renders expanded phase, active agents, task pipeline, and full activity stream", () => {
    const nowIso = new Date().toISOString();
    const session: SessionItem = {
      session_id: "ses_live",
      title: "Relativity Research",
      source_type: "local",
      project_root: "E:/Projects/orriven",
      focus_file: null,
      github_url: null,
      github_branch: null,
      autonomy: "auto",
      created_at: nowIso,
      updated_at: nowIso,
      is_running: true,
    };

    const runDetail: RunDetailPayload = {
      run: {
        task_run_id: "run_live_1",
        goal: "Research relativity",
        domain: "research",
        project_root: "E:/Projects/orriven",
        workspace_mode: "git",
        autonomy: "auto",
        status: "running",
        budget_usd: 5,
        spent_usd: 0.02,
        total_tokens: 1420,
        created_at: nowIso,
      },
      groups: [
        {
          group_id: "grp_res",
          name: "Research Analysis Group",
          category: "research_analysis",
          topology: "parallel_swarm",
          member_instance_ids: ["agt_lyra"],
        },
      ],
      instances: [
        {
          instance_id: "agt_lyra",
          blueprint_id: "bp_lyra",
          group_id: "grp_res",
          display_name: "Lyra·01",
          category: "research_analysis",
          access_tier: "contributor",
          model_tier: "specialist",
          workspace_path: "E:/Projects/orriven",
          status: "running",
        },
      ],
      cognitive_states: [
        {
          instance_id: "agt_lyra",
          chosen_name: "Lyra",
          current_phase: "act",
          working_beliefs: ["Synthesizing 1905 annus mirabilis papers"],
          epistemic_confidence: 0.87,
          role_fit_score: 0.9,
          cognitive_load: 0.35,
          drift_count: 0,
        },
      ],
      nodes: [
        {
          node_id: "n1",
          task_run_id: "run_live_1",
          title: "Collect key papers and dates",
          category: "research_analysis",
          description: "",
          depends_on: [],
          expected_artifacts: [],
          acceptance_criteria: [],
          assigned_instance_id: "agt_lyra",
          status: "running",
        } as unknown as RunDetailPayload["nodes"][number],
      ],
      messages: [],
      proposals: [],
      evaluations: [],
      reassignments: [],
      events: [
        {
          event_id: "ev1",
          task_run_id: "run_live_1",
          event_type: "group_updated",
          source_id: "orriven",
          summary: "Formed Research Analysis Group (parallel swarm).",
          timestamp: nowIso,
        },
        {
          event_id: "ev2",
          task_run_id: "run_live_1",
          event_type: "agent_spawned",
          source_id: "agt_lyra",
          summary: "Lyra started 'Collect key papers and dates'.",
          timestamp: nowIso,
        },
      ],
      neuro_signal: {
        exploration_gain: 0.35,
        precision_rigor: 0.7,
        attention_priority: 0.5,
        inhibitory_damping: 0,
        directive_note: null,
      },
    };

    const html = renderToStaticMarkup(
      createElement(SessionChatPanel, {
        session,
        messages: [],
        activeRun: runDetail.run,
        runDetail,
        recentRunEvents: runDetail.events,
        liveTurn: null,
        turnStepsByMsgId: {},
        isRunning: true,
        onCancelRun: async () => undefined,
        onCollapseChat: () => undefined,
        onSendMessage: async () => undefined,
      })
    );

    expect(html).toContain('data-role="orriven-background-run"');
    expect(html).toContain("Stop run");
    expect(html).toContain("Cancel");
    expect(html).toContain("Steer");
    expect(html).toContain("flex-nowrap");
    expect(html).toContain("Orchestrating 1 specialist");
    expect(html).toContain("Lyra·01");
    expect(html).toContain("87% conf");
    expect(html).toContain("Synthesizing 1905 annus mirabilis papers");
    expect(html).toContain("Collect key papers and dates");
    expect(html).toContain("Formed Research Analysis Group (parallel swarm).");
  });

  it("formats high session usage tokens compactly while keeping composer single-row", () => {
    const nowIso = new Date().toISOString();
    const html = renderToStaticMarkup(
      createElement(SessionChatPanel, {
        session: {
          session_id: "ses_tok",
          title: "Token Bar",
          source_type: "local",
          project_root: "E:/Projects/orriven",
          focus_file: null,
          github_url: null,
          github_branch: null,
          autonomy: "auto",
          created_at: nowIso,
          updated_at: nowIso,
        },
        messages: [],
        activeRun: null,
        sessionUsage: {
          session_id: "ses_tok",
          prompt_tokens: 55000,
          completion_tokens: 20258,
          total_tokens: 75258,
          cost_usd: 0.1234,
          requests: 4,
          messages: 2,
          runs: 1,
          run_tokens: 0,
          run_cost_usd: 0,
        },
        liveTurn: null,
        turnStepsByMsgId: {},
        isRunning: true,
        onCancelRun: async () => undefined,
        onSendMessage: async () => undefined,
      })
    );

    expect(html).toContain("75.3k tok");
    expect(html).toContain("flex-nowrap");
    expect(html).toContain("Cancel");
    expect(html).toContain("Steer");
  });

  it("renders failed-run Retry controls and transcript Export button", () => {
    const nowIso = new Date().toISOString();
    const html = renderToStaticMarkup(
      createElement(SessionChatPanel, {
        session: {
          session_id: "ses_fail",
          title: "Retry Test",
          source_type: "local",
          project_root: "E:/Projects/orriven",
          focus_file: null,
          github_url: null,
          github_branch: null,
          autonomy: "auto",
          created_at: nowIso,
          updated_at: nowIso,
        },
        messages: [
          {
            message_id: "m_err",
            session_id: "ses_fail",
            task_run_id: "run_fail",
            role: "orriven",
            content: "Run failed: test error",
            created_at: nowIso,
          },
        ],
        activeRun: {
          task_run_id: "run_fail",
          goal: "Build thing",
          domain: "coding",
          project_root: "E:/Projects/orriven",
          workspace_mode: "git",
          autonomy: "auto",
          status: "failed",
          budget_usd: 5,
          spent_usd: 0,
          total_tokens: 0,
          created_at: nowIso,
        },
        liveTurn: null,
        turnStepsByMsgId: {},
        isRunning: false,
        onRetryRun: async () => undefined,
        onSendMessage: async () => undefined,
      })
    );

    expect(html).toContain("Export transcript");
    expect(html).toContain("Retry failed task");
    expect(html).toContain("Retry last run");
  });

  it("groups completed thinking steps and softens secondary telemetry in chat", () => {
    const nowIso = new Date().toISOString();
    const html = renderToStaticMarkup(
      createElement(SessionChatPanel, {
        session: {
          session_id: "ses_steps",
          title: "Step Grouping",
          source_type: "local",
          project_root: "E:/Projects/orriven",
          focus_file: null,
          github_url: null,
          github_branch: null,
          autonomy: "auto",
          created_at: nowIso,
          updated_at: nowIso,
        },
        messages: [
          {
            message_id: "m_direct",
            session_id: "ses_steps",
            task_run_id: null,
            role: "orriven",
            content: "Special relativity links space and time.",
            model_used: "openai/gpt-4o",
            prompt_tokens: 120,
            completion_tokens: 35,
            created_at: nowIso,
          },
        ],
        activeRun: null,
        liveTurn: null,
        turnStepsByMsgId: {
          m_direct: [
            { step_id: "s1", kind: "tool", label: "Inspect workspace", status: "done" },
            { step_id: "s2", kind: "tool", label: "Read physics.md", status: "done" },
            { step_id: "s3", kind: "thinking", label: "Synthesize summary", status: "done" },
          ],
        },
        isRunning: false,
        onSendMessage: async () => undefined,
      })
    );

    expect(html).toContain("Thought · 3 steps");
    expect(html).not.toContain("Read physics.md");
    expect(html).toContain(`${(155).toLocaleString()} tok (120↑ 35↓)`);
    expect(html).toContain("opacity-45");
    expect(html).toContain("gpt-4o");
  });

  it("collapses liveTurn steps behind headline pill and batches routine background events", () => {
    const nowIso = new Date().toISOString();
    const events = [
      {
        event_id: "e1",
        task_run_id: "run_grp",
        event_type: "group_updated",
        source_id: "orriven",
        summary: "Formed Research Analysis Group.",
        timestamp: nowIso,
      },
      {
        event_id: "e2",
        task_run_id: "run_grp",
        event_type: "log_line",
        source_id: "agt_1",
        summary: "Scanned references batch A.",
        timestamp: nowIso,
      },
      {
        event_id: "e3",
        task_run_id: "run_grp",
        event_type: "blackboard_updated",
        source_id: "agt_1",
        summary: "Updated shared findings table.",
        timestamp: nowIso,
      },
    ];

    const html = renderToStaticMarkup(
      createElement(SessionChatPanel, {
        session: {
          session_id: "ses_batch",
          title: "Batch Test",
          source_type: "local",
          project_root: "E:/Projects/orriven",
          focus_file: null,
          github_url: null,
          github_branch: null,
          autonomy: "auto",
          created_at: nowIso,
          updated_at: nowIso,
        },
        messages: [],
        activeRun: {
          task_run_id: "run_grp",
          goal: "Research",
          domain: "research",
          project_root: "E:/Projects/orriven",
          workspace_mode: "git",
          autonomy: "auto",
          status: "running",
          budget_usd: 5,
          spent_usd: 0,
          total_tokens: 100,
          created_at: nowIso,
        },
        recentRunEvents: events,
        liveTurn: {
          sessionId: "ses_batch",
          status: "thinking",
          steps: [
            { step_id: "st1", kind: "tool", label: "Inspecting files", status: "done" },
            { step_id: "st2", kind: "thinking", label: "Checking Lorentz transform", status: "running" },
          ],
          draftReply: "Working on it",
        },
        turnStepsByMsgId: {},
        isRunning: true,
        onSendMessage: async () => undefined,
      })
    );

    expect(html).toContain("Checking Lorentz transform");
    expect(html).toContain("· 2 steps");
    expect(html).not.toContain("Inspecting files");
    expect(html).toContain("+2 updates");
    expect(html).toContain("Formed Research Analysis Group.");
    expect(html).not.toContain("Scanned references batch A.");
  });
});
