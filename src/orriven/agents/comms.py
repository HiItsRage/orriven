"""Typed inter-agent communication bus and shared run Blackboard."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from orriven.agents.models import AgentMessage, MessageKind
from orriven.core.events import EventBus, OrrivenEvent
from orriven.db.database import Database

BROADCAST_RECIPIENT_ALIASES = frozenset(
    {"all", "team", "everyone", "broadcast", "general", "peers", "*"}
)


def normalize_recipient_id(raw: str) -> str:
    """Normalize broadcast and coordinator recipient aliases cleanly."""
    cleaned = raw.strip()
    lower = cleaned.lower()
    if lower in BROADCAST_RECIPIENT_ALIASES:
        return "all"
    if lower == "orriven":
        return "orriven"
    return cleaned or "orriven"


class Blackboard:
    """Shared canonical fact store scoped to a single TaskRun."""

    def __init__(self, task_run_id: str, persist_path: Path | None = None) -> None:
        self.task_run_id = task_run_id
        self.persist_path = persist_path
        self._facts: dict[str, str] = {}
        if persist_path and persist_path.is_file():
            self._facts = json.loads(persist_path.read_text(encoding="utf-8"))

    def set(self, key: str, value: str) -> None:
        """Write or update a shared fact and persist to disk if configured."""
        self._facts[key] = value
        if self.persist_path:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            self.persist_path.write_text(
                json.dumps(self._facts, indent=2, sort_keys=True),
                encoding="utf-8",
            )

    def get(self, key: str, default: str | None = None) -> str | None:
        """Retrieve a single fact by key."""
        return self._facts.get(key, default)

    def snapshot(self) -> dict[str, str]:
        """Return a shallow copy of all shared facts."""
        return dict(self._facts)


class CommsBus:
    """Audited message router enforcing hop limits and persistence."""

    def __init__(
        self,
        *,
        db: Database,
        event_bus: EventBus,
        max_hops: int = 6,
    ) -> None:
        self.db = db
        self.event_bus = event_bus
        self.max_hops = max_hops
        self._inboxes: dict[str, list[AgentMessage]] = defaultdict(list)
        self._thread_hops: dict[str, int] = defaultdict(int)

    async def send(
        self,
        *,
        task_run_id: str,
        sender_id: str,
        recipient_id: str,
        kind: MessageKind,
        summary: str,
        body: str,
        referenced_files: list[str] | None = None,
        thread_id: str | None = None,
        sender_name: str | None = None,
        recipient_name: str | None = None,
        broadcast_targets: list[str] | None = None,
    ) -> AgentMessage:
        """Deliver a typed message if within hop bounds, else escalate."""
        msg_kwargs: dict[str, object] = {}
        if thread_id:
            msg_kwargs["thread_id"] = thread_id

        normalized_recipient = normalize_recipient_id(recipient_id)
        resolved_sender_name = sender_name or (
            "Orriven" if sender_id == "orriven" else "You" if sender_id == "user" else None
        )
        resolved_recipient_name = recipient_name or (
            "All agents"
            if normalized_recipient == "all"
            else "Orriven"
            if normalized_recipient == "orriven"
            else None
        )

        candidate = AgentMessage(
            task_run_id=task_run_id,
            sender_id=sender_id,
            recipient_id=normalized_recipient,
            sender_name=resolved_sender_name,
            recipient_name=resolved_recipient_name,
            kind=kind,
            summary=summary[:160],
            body=body,
            referenced_files=referenced_files or [],
            **msg_kwargs,  # type: ignore[arg-type]
        )
        next_hop = self._thread_hops[candidate.thread_id] + 1
        candidate.hop_count = next_hop
        self._thread_hops[candidate.thread_id] = next_hop

        if next_hop > self.max_hops and normalized_recipient != "orriven":
            candidate.recipient_id = "orriven"
            candidate.recipient_name = "Orriven"
            candidate.kind = "escalation"
            candidate.summary = f"Thread hop limit reached ({self.max_hops}): {summary[:100]}"

        await self.db.insert_message(candidate)
        if candidate.recipient_id == "all":
            targets = [
                tid
                for tid in dict.fromkeys(broadcast_targets or ())
                if tid and tid != sender_id
            ]
            if targets:
                for tid in targets:
                    self._inboxes[tid].append(candidate)
            else:
                self._inboxes["all"].append(candidate)
        else:
            self._inboxes[candidate.recipient_id].append(candidate)
        sender_label = candidate.sender_name or sender_id
        recipient_label = candidate.recipient_name or candidate.recipient_id
        await self.event_bus.publish(
            OrrivenEvent(
                task_run_id=task_run_id,
                event_type="message_sent",
                source_id=sender_id,
                summary=f"{sender_label} -> {recipient_label}: {candidate.summary}",
                payload=candidate.model_dump(mode="json"),
            )
        )
        return candidate

    def peek_inbox(self, recipient_id: str) -> list[AgentMessage]:
        """Inspect unread messages waiting for an agent without draining them."""
        return list(self._inboxes.get(recipient_id, ()))

    def drain_inbox(self, recipient_id: str) -> list[AgentMessage]:
        """Pop all unread messages waiting for an agent."""
        msgs = list(self._inboxes.get(recipient_id, ()))
        self._inboxes[recipient_id] = []
        return msgs

