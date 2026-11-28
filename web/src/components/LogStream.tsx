import { useRef } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type {
  AgentBlueprintItem,
  AgentGroupItem,
  AgentInstanceItem,
  EventItem,
} from "../types/orriven";
import { resolveActorName } from "../utils/agentLabels";

export function LogStream({
  events,
  instances = [],
  blueprints = [],
  groups = [],
}: {
  events: EventItem[];
  instances?: AgentInstanceItem[];
  blueprints?: AgentBlueprintItem[];
  groups?: AgentGroupItem[];
}) {
  const parentRef = useRef<HTMLDivElement>(null);

  const virtualizer = useVirtualizer({
    count: events.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 28,
    overscan: 8,
  });

  if (events.length === 0) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--bg-canvas)] text-[12px] text-[var(--text-muted)]">
        No activity recorded for this run yet.
      </div>
    );
  }

  return (
    <div ref={parentRef} className="h-full w-full overflow-auto bg-[var(--bg-canvas)]">
      <div
        className="relative w-full"
        style={{ height: `${virtualizer.getTotalSize()}px` }}
      >
        {virtualizer.getVirtualItems().map((item) => {
          const entry = events[item.index];
          const ts = entry.timestamp.slice(11, 19) || entry.timestamp;
          const isError = entry.event_type.includes("failed");
          const sourceColor = isError
            ? "text-[var(--status-error)]"
            : "text-[var(--text-secondary)]";

          return (
            <div
              key={entry.event_id}
              className="absolute left-0 top-0 flex w-full items-center gap-4 border-b border-[var(--border-hairline)]/60 px-4 text-[12px] hover:bg-[var(--bg-hover)]"
              style={{
                height: `${item.size}px`,
                transform: `translateY(${item.start}px)`,
              }}
            >
              <span className="mono tabular w-16 shrink-0 text-[var(--text-muted)]">{ts}</span>
              <span className={`w-28 shrink-0 truncate font-medium ${sourceColor}`}>
                {resolveActorName(entry.source_id, instances, blueprints, groups)}
              </span>
              <span className="truncate text-[var(--text-primary)]">{entry.summary}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
