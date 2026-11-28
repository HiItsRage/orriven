import type {
  DiscoveredModelItem,
  SandboxSettingsInfo,
} from "../../types/orriven";
import type { SelectOption } from "./SelectMenu";

export type PermissionBoolKey =
  | "allow_pc_access"
  | "allow_pc_exec"
  | "allow_pc_desktop"
  | "allow_mcp"
  | "internet_enabled"
  | "browser_enabled"
  | "browser_headless"
  | "browser_lock_user_input"
  | "docker_network_disabled";

export const PERMISSION_TOGGLES: {
  key: PermissionBoolKey;
  label: string;
  description: string;
  category: "pc" | "browser" | "docker";
}[] = [
  {
    key: "allow_pc_access",
    label: "Host PC Inspect & Search",
    description:
      "Read local system state, running processes, open ports, and host files outside repo.",
    category: "pc",
  },
  {
    key: "allow_pc_exec",
    label: "Host Commands & App Launch",
    description:
      "Run unsandboxed host commands, launch applications, or terminate owned processes.",
    category: "pc",
  },
  {
    key: "allow_pc_desktop",
    label: "Live Desktop GUI Control",
    description:
      "Inspect open windows, capture desktop screenshots, send clicks/keystrokes, and use clipboard.",
    category: "pc",
  },
  {
    key: "allow_mcp",
    label: "MCP Tool & Resource Access",
    description:
      "Allow agents to connect to configured Model Context Protocol servers.",
    category: "pc",
  },
  {
    key: "internet_enabled",
    label: "Fast Internet Research (HTTP)",
    description:
      "Allow browserless web_search and web_fetch HTTP lookups without opening GUI windows.",
    category: "pc",
  },
  {
    key: "browser_enabled",
    label: "Multi-Window Browser Control",
    description:
      "Allow agents to open dedicated windows/tabs, inspect DOM state, and automate websites.",
    category: "browser",
  },
  {
    key: "browser_lock_user_input",
    label: "Lock User Input on Orriven Windows",
    description:
      "Prevent accidental clicks or keystrokes inside Orriven-controlled browser windows (leaving other apps free).",
    category: "browser",
  },
  {
    key: "browser_headless",
    label: "Run Browser Headless",
    description:
      "Launch new browser sessions invisibly without showing a foreground window.",
    category: "browser",
  },
  {
    key: "docker_network_disabled",
    label: "Disable Docker Container Network",
    description:
      "Block outbound network connections inside Docker sandbox containers.",
    category: "docker",
  },
];

export function buildModelSelectOptions(
  discoveredModels: DiscoveredModelItem[],
  selectedProviderId: string,
  kind: "chat" | "embedding",
  currentValue: string
): SelectOption[] {
  const liveMatchingKind = discoveredModels.filter(
    (m) => m.kind === kind && m.source === "live"
  );
  const orderedLive = [
    ...liveMatchingKind.filter((m) => m.provider === selectedProviderId),
    ...liveMatchingKind.filter((m) => m.provider !== selectedProviderId),
  ];

  const options: SelectOption[] = [];
  const seen = new Set<string>();

  for (const m of orderedLive) {
    const clean = m.id.trim();
    if (!clean || seen.has(clean)) continue;
    seen.add(clean);
    const latSuffix =
      typeof m.latency_ms === "number" && m.latency_ms > 0
        ? ` · ${Math.round(m.latency_ms)}ms OK`
        : "";
    options.push({
      value: clean,
      label: clean,
      description: `${m.provider_label} · Live model${latSuffix}`,
      dotColor: "var(--status-ok)",
    });
  }

  if (currentValue.trim() && !seen.has(currentValue.trim())) {
    options.unshift({
      value: currentValue.trim(),
      label: currentValue.trim(),
      description: "Currently selected model",
      dotColor: "var(--accent)",
    });
  }

  return options;
}

export function applyProfileSandboxPatch(
  prev: SandboxSettingsInfo,
  patch: Partial<SandboxSettingsInfo>
): SandboxSettingsInfo {
  return { ...prev, ...patch };
}
