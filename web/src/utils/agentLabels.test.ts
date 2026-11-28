import { describe, expect, it } from "vitest";
import type {
  AgentBlueprintItem,
  AgentGroupItem,
  AgentInstanceItem,
  MessageItem,
} from "../types/orriven";
import { describeMessageTarget, resolveActorName } from "./agentLabels";

const INSTANCES: AgentInstanceItem[] = [
  {
    instance_id: "agt_38ef45e29f4a",
    blueprint_id: "bp_ren",
    group_id: "grp_1",
    display_name: "Ren",
    category: "research_analysis",
    access_tier: "contributor",
    model_tier: "specialist",
    workspace_path: "E:/Projects/orriven",
    status: "running",
  },
  {
    instance_id: "agt_c79e8aff5fd5",
    blueprint_id: "bp_reed",
    group_id: "grp_1",
    display_name: "Reed",
    category: "research_analysis",
    access_tier: "contributor",
    model_tier: "specialist",
    workspace_path: "E:/Projects/orriven",
    status: "running",
  },
];

const BLUEPRINTS: AgentBlueprintItem[] = [
  {
    blueprint_id: "bp_ren",
    name: "ren",
    chosen_name: "Ren",
    identity_statement: "Chronology lead",
    version: 1,
    parent_blueprint_id: null,
    category: "research_analysis",
    tags: ["research"],
    lifecycle_state: "candidate",
    ema_score: 0.8,
    bayesian_rating: 0.7,
    calibration_score: 0.9,
    runs_count: 1,
    pinned: false,
  },
];

const GROUPS: AgentGroupItem[] = [
  {
    group_id: "grp_1",
    name: "Research Analysis Group",
    category: "research_analysis",
    topology: "parallel_swarm",
    member_instance_ids: ["agt_38ef45e29f4a", "agt_c79e8aff5fd5"],
  },
];

describe("agentLabels", () => {
  it("resolves instance IDs, blueprint IDs, Orriven, and broadcast targets to readable names", () => {
    expect(resolveActorName("agt_38ef45e29f4a", INSTANCES, BLUEPRINTS, GROUPS)).toBe("Ren");
    expect(resolveActorName("bp_ren", INSTANCES, BLUEPRINTS, GROUPS)).toBe("Ren");
    expect(resolveActorName("orriven", INSTANCES, BLUEPRINTS, GROUPS)).toBe("Orriven");
    expect(resolveActorName("all", INSTANCES, BLUEPRINTS, GROUPS)).toBe("All agents");
    expect(resolveActorName("group:grp_1", INSTANCES, BLUEPRINTS, GROUPS)).toBe(
      "Research Analysis Group"
    );
  });

  it("distinguishes direct peer messages, coordinator messages, and general broadcasts", () => {
    const base: Omit<MessageItem, "message_id" | "sender_id" | "recipient_id"> = {
      kind: "provide_info",
      summary: "Chronology aligned",
      body: "",
      timestamp: "2026-11-26T18:34:00Z",
    };

    const direct = describeMessageTarget(
      { ...base, message_id: "m1", sender_id: "agt_c79e8aff5fd5", recipient_id: "agt_38ef45e29f4a" },
      INSTANCES,
      BLUEPRINTS,
      GROUPS
    );
    expect(direct).toEqual({
      senderName: "Reed",
      recipientName: "Ren",
      scope: "direct",
      scopeLabel: "Direct",
    });

    const general = describeMessageTarget(
      { ...base, message_id: "m2", sender_id: "agt_38ef45e29f4a", recipient_id: "all" },
      INSTANCES,
      BLUEPRINTS,
      GROUPS
    );
    expect(general).toEqual({
      senderName: "Ren",
      recipientName: "All agents",
      scope: "general",
      scopeLabel: "General",
    });

    const coord = describeMessageTarget(
      { ...base, message_id: "m3", sender_id: "agt_38ef45e29f4a", recipient_id: "orriven" },
      INSTANCES,
      BLUEPRINTS,
      GROUPS
    );
    expect(coord).toEqual({
      senderName: "Ren",
      recipientName: "Orriven",
      scope: "coordinator",
      scopeLabel: "Orriven",
    });
  });
});
