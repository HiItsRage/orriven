import type {
  AgentBlueprintItem,
  AgentGroupItem,
  AgentInstanceItem,
  MessageItem,
} from "../types/orriven";

export type MessageTargetScope = "general" | "direct" | "coordinator";

export interface ResolvedMessageRoute {
  senderName: string;
  recipientName: string;
  scope: MessageTargetScope;
  scopeLabel: string;
}

const BROADCAST_TARGETS = new Set([
  "all",
  "team",
  "everyone",
  "broadcast",
  "general",
  "peers",
  "*",
]);

export function isBroadcastRecipient(rawRecipientId: string): boolean {
  const cleaned = rawRecipientId.trim().toLowerCase();
  return BROADCAST_TARGETS.has(cleaned) || cleaned.startsWith("group:");
}

export function resolveActorName(
  actorId: string,
  instances: AgentInstanceItem[],
  blueprints: AgentBlueprintItem[] = [],
  groups: AgentGroupItem[] = [],
  explicitName?: string | null
): string {
  const cleanedExplicit = explicitName?.trim();
  if (cleanedExplicit) return cleanedExplicit;

  const trimmed = actorId.trim();
  const lower = trimmed.toLowerCase();
  if (!trimmed) return "Unknown";
  if (lower === "orriven") return "Orriven";
  if (lower === "user") return "You";
  if (lower === "system") return "System";
  if (BROADCAST_TARGETS.has(lower)) return "All agents";

  if (trimmed.startsWith("group:")) {
    const gid = trimmed.slice(6);
    const grp = groups.find((g) => g.group_id === gid);
    return grp?.name || "Team group";
  }

  const inst = instances.find((i) => i.instance_id === trimmed);
  if (inst) {
    if (inst.display_name?.trim()) return inst.display_name.trim();
    const bp = blueprints.find((b) => b.blueprint_id === inst.blueprint_id);
    if (bp?.chosen_name?.trim()) return bp.chosen_name.trim();
  }

  const bp = blueprints.find((b) => b.blueprint_id === trimmed);
  if (bp?.chosen_name?.trim()) return bp.chosen_name.trim();

  if (trimmed.length > 16 && trimmed.startsWith("agt_")) {
    return trimmed.slice(0, 10);
  }
  return trimmed;
}

export function describeMessageTarget(
  msg: MessageItem,
  instances: AgentInstanceItem[],
  blueprints: AgentBlueprintItem[] = [],
  groups: AgentGroupItem[] = []
): ResolvedMessageRoute {
  const senderName = resolveActorName(
    msg.sender_id,
    instances,
    blueprints,
    groups,
    msg.sender_name
  );
  const recipientLower = msg.recipient_id.trim().toLowerCase();

  if (isBroadcastRecipient(msg.recipient_id)) {
    const recipientName = resolveActorName(
      msg.recipient_id,
      instances,
      blueprints,
      groups,
      msg.recipient_name
    );
    return {
      senderName,
      recipientName,
      scope: "general",
      scopeLabel: recipientLower.startsWith("group:") ? "Group" : "General",
    };
  }

  if (recipientLower === "orriven") {
    return {
      senderName,
      recipientName: "Orriven",
      scope: "coordinator",
      scopeLabel: "Orriven",
    };
  }

  const recipientName = resolveActorName(
    msg.recipient_id,
    instances,
    blueprints,
    groups,
    msg.recipient_name
  );
  return {
    senderName,
    recipientName,
    scope: "direct",
    scopeLabel: "Direct",
  };
}
