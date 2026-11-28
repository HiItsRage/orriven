"""Markdown report formatters for exported sessions and task runs."""

from __future__ import annotations

from typing import Any


def format_session_export_markdown(
    session: dict[str, Any],
    usage: dict[str, Any],
    runs: list[dict[str, Any]],
    messages: list[dict[str, Any]],
) -> str:
    """Format a complete session transcript, usage summary, and run list as Markdown."""
    lines = [
        f"# Session Report: {session.get('title') or session.get('session_id')}",
        "",
        f"- **Session ID**: `{session.get('session_id')}`",
        f"- **Source**: `{session.get('source_type')}`",
        f"- **Workspace**: `{session.get('project_root')}`",
        f"- **Autonomy**: `{session.get('autonomy')}`",
        (
            f"- **Usage**: {int(usage.get('requests') or 0)} requests · "
            f"{int(usage.get('total_tokens') or 0):,} tokens · "
            f"${float(usage.get('cost_usd') or 0.0):.4f}"
        ),
        "",
    ]
    if runs:
        lines.extend(["## Task Runs", ""])
        for r in runs:
            lines.append(
                f"- `{r.get('task_run_id')}` [{r.get('status')}] ({r.get('domain')}): "
                f"{r.get('goal') or ''}"
            )
        lines.append("")
    lines.extend(["## Transcript", ""])
    for msg in messages:
        role = str(msg.get("role") or "unknown").upper()
        ts = str(msg.get("created_at") or "")[:19]
        model = str(msg.get("model_used") or "")
        meta = f" · `{model}`" if model else ""
        lines.extend([f"### {role} ({ts}{meta})", "", str(msg.get("content") or ""), ""])
    return "\n".join(lines).rstrip() + "\n"


def format_run_export_markdown(detail: dict[str, Any]) -> str:
    """Format a TaskRun detail bundle (DAG, agents, proposals, events) as Markdown."""
    run = detail.get("run") or {}
    nodes = detail.get("nodes") or []
    instances = detail.get("instances") or []
    proposals = detail.get("proposals") or []
    events = detail.get("events") or []
    lines = [
        f"# Task Run Report: {run.get('task_run_id')}",
        "",
        f"- **Goal**: {run.get('goal') or ''}",
        f"- **Domain / Status**: `{run.get('domain')}` · `{run.get('status')}`",
        f"- **Workspace**: `{run.get('project_root')}` ({run.get('workspace_mode')})",
        (
            f"- **Spend / Tokens**: ${float(run.get('spent_usd') or 0.0):.4f} / "
            f"${float(run.get('budget_usd') or 0.0):.2f} · "
            f"{int(run.get('total_tokens') or 0):,} tokens"
        ),
        "",
    ]
    if nodes:
        lines.extend(["## Task DAG Nodes", ""])
        for n in nodes:
            lines.append(
                f"- `{n.get('node_id')}` [{n.get('status')}] "
                f"**{n.get('title')}** ({n.get('category')})"
            )
        lines.append("")
    if instances:
        lines.extend(["## Agents", ""])
        for inst in instances:
            lines.append(
                f"- **{inst.get('display_name')}** (`{inst.get('category')}`, "
                f"tier={inst.get('model_tier')}, status={inst.get('status')})"
            )
        lines.append("")
    if proposals:
        lines.extend(["## Change Proposals", ""])
        for prop in proposals:
            lines.append(
                f"- `{prop.get('proposal_id')}` [{prop.get('status')}]: "
                f"{prop.get('summary')}"
            )
        lines.append("")
    if events:
        lines.extend(["## Event Log", ""])
        for ev in events[-100:]:
            ts = str(ev.get("timestamp") or "")[:19]
            lines.append(
                f"- `{ts}` `{ev.get('event_type')}` ({ev.get('source_id')}): "
                f"{ev.get('summary')}"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
