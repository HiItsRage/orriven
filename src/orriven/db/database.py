"""Async SQLite repository and lifecycle manager."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import aiosqlite

from orriven.agents.models import (
    AgentBlueprint,
    AgentGroup,
    AgentInstance,
    AgentMessage,
    CognitiveState,
    FolderAccessGrant,
    ReassignmentRequest,
)
from orriven.core.events import OrrivenEvent
from orriven.core.models import (
    EvaluationRecord,
    NeuroControlSignal,
    Session,
    SessionMessage,
    TaskNode,
    TaskRun,
    new_id,
    utc_now,
)
from orriven.db.schema import CORE_TABLES_SQL, SCHEMA_VERSION
from orriven.memory.models import AntiPatternRecord, EpisodeRecord, MicroTaskRecipe
from orriven.simulation.models import (
    SimulationEventRecord,
    SimulationMessageRecord,
    SimulationRecord,
    SimulationRunRecord,
)
from orriven.workspace.models import ChangeProposal, FileDelta, ProposalStatus


class Database:
    """Async SQLite connection wrapper and repository operations."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None
        self.vec_enabled: bool = False

    async def initialize(self) -> None:
        """Open SQLite connection, apply pragmas, and ensure schema migrations."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.db_path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute("PRAGMA busy_timeout=5000")
        self._conn = conn
        await self._try_load_sqlite_vec(conn)

        # Upgrade standalone FTS5 table if an earlier schema used content=''
        async with conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ) as cur:
            has_mig = await cur.fetchone()
        if has_mig:
            ver = await self.current_schema_version()
            if ver < 3:
                await conn.execute("DROP TABLE IF EXISTS recipes_fts")
            if ver < 5:
                async with conn.execute("PRAGMA table_info(task_runs)") as info_cur:
                    cols = {r[1] for r in await info_cur.fetchall()}
                if cols and "session_id" not in cols:
                    await conn.execute("ALTER TABLE task_runs ADD COLUMN session_id TEXT")
            if ver < 6:
                async with conn.execute("PRAGMA table_info(session_messages)") as msg_cur:
                    msg_cols = {r[1] for r in await msg_cur.fetchall()}
                if msg_cols and "attachments_json" not in msg_cols:
                    await conn.execute(
                        "ALTER TABLE session_messages "
                        "ADD COLUMN attachments_json TEXT NOT NULL DEFAULT '[]'"
                    )
                await conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (6, utc_now().isoformat()),
                )
            if ver < 7:
                async with conn.execute("PRAGMA table_info(session_messages)") as msg_cur:
                    msg_cols = {r[1] for r in await msg_cur.fetchall()}
                for col, typedef in [
                    ("prompt_tokens", "INTEGER NOT NULL DEFAULT 0"),
                    ("completion_tokens", "INTEGER NOT NULL DEFAULT 0"),
                    ("cost_usd", "REAL NOT NULL DEFAULT 0.0"),
                    ("latency_ms", "REAL NOT NULL DEFAULT 0.0"),
                    ("model_used", "TEXT NOT NULL DEFAULT ''"),
                    ("is_compacted", "INTEGER NOT NULL DEFAULT 0"),
                ]:
                    if msg_cols and col not in msg_cols:
                        await conn.execute(
                            f"ALTER TABLE session_messages ADD COLUMN {col} {typedef}"
                        )
                await conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (7, utc_now().isoformat()),
                )
            if ver < 8:
                async with conn.execute("PRAGMA table_info(session_messages)") as msg_cur:
                    msg_cols = {r[1] for r in await msg_cur.fetchall()}
                if msg_cols and "metadata_json" not in msg_cols:
                    await conn.execute(
                        "ALTER TABLE session_messages "
                        "ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
                    )
                async with conn.execute("PRAGMA table_info(agent_instances)") as inst_cur:
                    inst_cols = {r[1] for r in await inst_cur.fetchall()}
                for col, typedef in [
                    ("access_tier", "TEXT NOT NULL DEFAULT 'contributor'"),
                    ("model_tier", "TEXT NOT NULL DEFAULT 'specialist'"),
                    ("role_label", "TEXT NOT NULL DEFAULT ''"),
                    ("shared_folders_json", "TEXT NOT NULL DEFAULT '[]'"),
                ]:
                    if inst_cols and col not in inst_cols:
                        await conn.execute(
                            f"ALTER TABLE agent_instances ADD COLUMN {col} {typedef}"
                        )
                await conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (8, utc_now().isoformat()),
                )
            if ver < 11:
                async with conn.execute("PRAGMA table_info(simulations)") as sim_cur:
                    sim_cols = {r[1] for r in await sim_cur.fetchall()}
                if sim_cols and "workspace_path" not in sim_cols:
                    await conn.execute(
                        "ALTER TABLE simulations "
                        "ADD COLUMN workspace_path TEXT NOT NULL DEFAULT ''"
                    )
                async with conn.execute("PRAGMA table_info(sim_messages)") as sm_cur:
                    sm_cols = {r[1] for r in await sm_cur.fetchall()}
                if sm_cols and "assets_json" not in sm_cols:
                    await conn.execute(
                        "ALTER TABLE sim_messages "
                        "ADD COLUMN assets_json TEXT NOT NULL DEFAULT '[]'"
                    )

        await conn.executescript(CORE_TABLES_SQL)
        if has_mig:
            ver = await self.current_schema_version()
            if ver < SCHEMA_VERSION:
                await conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, utc_now().isoformat()),
                )
        await conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (SCHEMA_VERSION, utc_now().isoformat()),
        )
        await conn.commit()

    async def _try_load_sqlite_vec(self, conn: aiosqlite.Connection) -> None:
        """Load the optional sqlite-vec extension when installed."""
        import importlib

        try:
            sqlite_vec = importlib.import_module("sqlite_vec")
            await conn.enable_load_extension(True)
            await conn.load_extension(sqlite_vec.loadable_path())
            await conn.enable_load_extension(False)
            self.vec_enabled = True
        except Exception:
            self.vec_enabled = False

    async def close(self) -> None:
        """Close the active SQLite connection."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        """Return active SQLite connection or raise if uninitialized."""
        if self._conn is None:
            raise RuntimeError("Database is not initialized; call await db.initialize() first.")
        return self._conn

    async def current_schema_version(self) -> int:
        """Return latest applied schema migration version."""
        async with self.conn.execute("SELECT MAX(version) FROM schema_migrations") as cur:
            row = await cur.fetchone()
            return int(row[0]) if row and row[0] is not None else 0

    # --- Sessions & Session Chat ---

    async def create_session(self, session: Session) -> Session:
        """Persist a new workspace Session."""
        await self.conn.execute(
            """
            INSERT INTO sessions (
                session_id, title, source_type, project_root, focus_file,
                github_url, github_branch, autonomy, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session.session_id,
                session.title,
                session.source_type,
                session.project_root,
                session.focus_file,
                session.github_url,
                session.github_branch,
                session.autonomy,
                session.created_at.isoformat(),
                session.updated_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return session

    async def get_session(self, session_id: str) -> Session | None:
        """Fetch one Session by ID."""
        async with self.conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ) as cur:
            row = await cur.fetchone()
        return Session.model_validate(dict(row)) if row else None

    async def list_sessions(self, limit: int = 50) -> list[Session]:
        """List saved Sessions ordered most recently updated first."""
        async with self.conn.execute(
            "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
        return [Session.model_validate(dict(r)) for r in rows]

    async def update_session(self, session: Session) -> Session:
        """Update mutable title, link configuration, or autonomy of a Session."""
        session.updated_at = utc_now()
        await self.conn.execute(
            """
            UPDATE sessions SET
                title = ?, source_type = ?, project_root = ?, focus_file = ?,
                github_url = ?, github_branch = ?, autonomy = ?, updated_at = ?
            WHERE session_id = ?
            """,
            (
                session.title,
                session.source_type,
                session.project_root,
                session.focus_file,
                session.github_url,
                session.github_branch,
                session.autonomy,
                session.updated_at.isoformat(),
                session.session_id,
            ),
        )
        await self.conn.commit()
        return session

    async def delete_session(self, session_id: str) -> bool:
        """Delete a saved Session and its messages."""
        cur = await self.conn.execute(
            "DELETE FROM sessions WHERE session_id = ?", (session_id,)
        )
        await self.conn.commit()
        return (cur.rowcount or 0) > 0

    async def create_simulation(self, sim: SimulationRecord) -> SimulationRecord:
        """Persist a new standalone SimulationRecord independent of chat sessions."""
        await self.conn.execute(
            """
            INSERT INTO simulations (
                sim_id, title, prompt, biome, scale, simulation_mode, status,
                current_tick, workspace_path, environment_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sim.sim_id,
                sim.title,
                sim.prompt,
                sim.biome,
                sim.scale,
                sim.simulation_mode,
                sim.status,
                sim.current_tick,
                sim.workspace_path,
                json.dumps(sim.environment),
                sim.created_at.isoformat(),
                sim.updated_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return sim

    async def get_simulation(self, sim_id: str) -> SimulationRecord | None:
        """Fetch a standalone SimulationRecord by ID."""
        async with self.conn.execute(
            "SELECT * FROM simulations WHERE sim_id = ?", (sim_id,)
        ) as cur:
            row = await cur.fetchone()
        return _row_to_simulation(dict(row)) if row else None

    async def list_simulations(self, limit: int = 50) -> list[SimulationRecord]:
        """List saved standalone simulations ordered most recently updated first."""
        async with self.conn.execute(
            "SELECT * FROM simulations ORDER BY updated_at DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_simulation(dict(r)) for r in rows]

    async def update_simulation(self, sim: SimulationRecord) -> SimulationRecord:
        """Update mutable metadata, tick, or environment snapshot for a simulation."""
        sim.updated_at = utc_now()
        await self.conn.execute(
            """
            UPDATE simulations SET
                title = ?, prompt = ?, biome = ?, scale = ?, simulation_mode = ?,
                status = ?, current_tick = ?, workspace_path = ?, environment_json = ?,
                updated_at = ?
            WHERE sim_id = ?
            """,
            (
                sim.title,
                sim.prompt,
                sim.biome,
                sim.scale,
                sim.simulation_mode,
                sim.status,
                sim.current_tick,
                sim.workspace_path,
                json.dumps(sim.environment),
                sim.updated_at.isoformat(),
                sim.sim_id,
            ),
        )
        await self.conn.commit()
        return sim

    async def delete_simulation(self, sim_id: str) -> bool:
        """Delete a standalone simulation and its timeline events."""
        cur = await self.conn.execute(
            "DELETE FROM simulations WHERE sim_id = ?", (sim_id,)
        )
        await self.conn.commit()
        return (cur.rowcount or 0) > 0

    async def append_simulation_event(
        self, evt: SimulationEventRecord
    ) -> SimulationEventRecord:
        """Persist a single event in a simulation's independent timeline."""
        await self.conn.execute(
            """
            INSERT INTO simulation_events (
                event_id, sim_id, tick, event_type, source_id, summary, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                evt.event_id,
                evt.sim_id,
                evt.tick,
                evt.event_type,
                evt.source_id,
                evt.summary,
                json.dumps(evt.payload),
                evt.created_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return evt

    async def list_simulation_events(
        self, sim_id: str, limit: int = 500
    ) -> list[SimulationEventRecord]:
        """List chronological events for an independent simulation."""
        async with self.conn.execute(
            """
            SELECT event_id, sim_id, tick, event_type, source_id, summary, payload_json, created_at
            FROM (
                SELECT event_id, sim_id, tick, event_type, source_id, summary, payload_json,
                       created_at, rowid AS _rid
                FROM simulation_events WHERE sim_id = ?
                ORDER BY created_at DESC, _rid DESC LIMIT ?
            ) ORDER BY created_at ASC, _rid ASC
            """,
            (sim_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_simulation_event(dict(r)) for r in rows]

    async def clear_simulation_events(self, sim_id: str) -> int:
        """Delete all persisted timeline events for a simulation (e.g. on reset)."""
        cur = await self.conn.execute(
            "DELETE FROM simulation_events WHERE sim_id = ?", (sim_id,)
        )
        await self.conn.commit()
        return int(cur.rowcount or 0)

    async def prune_simulation_events_after(self, sim_id: str, tick: int) -> int:
        """Delete persisted timeline events strictly after `tick` (e.g. on timeline fork)."""
        cur = await self.conn.execute(
            "DELETE FROM simulation_events WHERE sim_id = ? AND tick > ?",
            (sim_id, int(tick)),
        )
        await self.conn.commit()
        return int(cur.rowcount or 0)

    async def add_sim_message(
        self, msg: SimulationMessageRecord
    ) -> SimulationMessageRecord:
        """Append a chat message between user and Orriven for one standalone simulation."""
        await self.conn.execute(
            """
            INSERT INTO sim_messages (
                message_id, sim_id, sim_run_id, role, content, assets_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg.message_id,
                msg.sim_id,
                msg.sim_run_id,
                msg.role,
                msg.content,
                json.dumps(msg.assets),
                msg.created_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return msg

    async def list_sim_messages(
        self, sim_id: str, limit: int = 200
    ) -> list[SimulationMessageRecord]:
        """List chronological conversation messages for a standalone simulation."""
        async with self.conn.execute(
            """
            SELECT message_id, sim_id, sim_run_id, role, content, assets_json, created_at
            FROM (
                SELECT message_id, sim_id, sim_run_id, role, content, assets_json, created_at,
                       rowid AS _rid
                FROM sim_messages WHERE sim_id = ?
                ORDER BY created_at DESC, _rid DESC LIMIT ?
            ) ORDER BY created_at ASC, _rid ASC
            """,
            (sim_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_sim_message(dict(r)) for r in rows]

    async def create_sim_run(self, srun: SimulationRunRecord) -> SimulationRunRecord:
        """Persist a new standalone simulation execution run."""
        await self.conn.execute(
            """
            INSERT INTO sim_runs (
                sim_run_id, sim_id, prompt, status, active_systems_json,
                summary, steps_json, started_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                srun.sim_run_id,
                srun.sim_id,
                srun.prompt,
                srun.status,
                json.dumps(srun.active_systems),
                srun.summary,
                json.dumps(srun.steps),
                srun.started_at.isoformat(),
                srun.finished_at.isoformat() if srun.finished_at else None,
            ),
        )
        await self.conn.commit()
        return srun

    async def update_sim_run(self, srun: SimulationRunRecord) -> SimulationRunRecord:
        """Update status, active systems, summary, or steps for a simulation run."""
        await self.conn.execute(
            """
            UPDATE sim_runs SET
                status = ?, active_systems_json = ?, summary = ?,
                steps_json = ?, finished_at = ?
            WHERE sim_run_id = ?
            """,
            (
                srun.status,
                json.dumps(srun.active_systems),
                srun.summary,
                json.dumps(srun.steps),
                srun.finished_at.isoformat() if srun.finished_at else None,
                srun.sim_run_id,
            ),
        )
        await self.conn.commit()
        return srun

    async def list_sim_runs(
        self, sim_id: str, limit: int = 50
    ) -> list[SimulationRunRecord]:
        """List recent agentic runs inside a standalone simulation."""
        async with self.conn.execute(
            """
            SELECT * FROM sim_runs WHERE sim_id = ?
            ORDER BY started_at DESC LIMIT ?
            """,
            (sim_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_sim_run(dict(r)) for r in rows]

    async def add_session_message(self, msg: SessionMessage) -> SessionMessage:
        """Append a message to a Session conversation timeline."""
        att_json = json.dumps([a.model_dump(mode="json") for a in msg.attachments])
        meta_json = json.dumps(msg.metadata)
        await self.conn.execute(
            """
            INSERT INTO session_messages (
                message_id, session_id, task_run_id, role, content, attachments_json,
                prompt_tokens, completion_tokens, cost_usd, latency_ms, model_used,
                is_compacted, metadata_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg.message_id,
                msg.session_id,
                msg.task_run_id,
                msg.role,
                msg.content,
                att_json,
                msg.prompt_tokens,
                msg.completion_tokens,
                msg.cost_usd,
                msg.latency_ms,
                msg.model_used,
                int(msg.is_compacted),
                meta_json,
                msg.created_at.isoformat(),
            ),
        )
        await self.conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE session_id = ?",
            (utc_now().isoformat(), msg.session_id),
        )
        await self.conn.commit()
        return msg

    async def list_session_messages(
        self, session_id: str, limit: int = 200
    ) -> list[SessionMessage]:
        """List chronological messages inside a Session, excluding compacted ones."""
        async with self.conn.execute(
            """
            SELECT * FROM session_messages
            WHERE session_id = ? AND is_compacted = 0
            ORDER BY created_at ASC LIMIT ?
            """,
            (session_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        out: list[SessionMessage] = []
        for row in rows:
            data = dict(row)
            raw_att = data.pop("attachments_json", None) or "[]"
            try:
                data["attachments"] = json.loads(raw_att) if isinstance(raw_att, str) else raw_att
            except json.JSONDecodeError:
                data["attachments"] = []
            raw_meta = data.pop("metadata_json", None) or "{}"
            try:
                data["metadata"] = (
                    json.loads(raw_meta) if isinstance(raw_meta, str) else raw_meta
                )
            except json.JSONDecodeError:
                data["metadata"] = {}
            # SQLite stores booleans as integers
            data["is_compacted"] = bool(data.get("is_compacted", 0))
            out.append(SessionMessage.model_validate(data))
        return out

    async def list_session_runs(self, session_id: str, limit: int = 50) -> list[TaskRun]:
        """List TaskRuns belonging to a specific Session newest first."""
        async with self.conn.execute(
            "SELECT * FROM task_runs WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
            (session_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [TaskRun.model_validate(dict(r)) for r in rows]

    # --- Usage, Requests, Compaction & Benchmarks ---

    async def mark_messages_compacted(self, message_ids: list[str]) -> None:
        """Mark historical session messages as compacted so they stay out of active context."""
        if not message_ids:
            return
        placeholders = ",".join("?" * len(message_ids))
        await self.conn.execute(
            f"UPDATE session_messages SET is_compacted = 1 WHERE message_id IN ({placeholders})",
            message_ids,
        )
        await self.conn.commit()

    async def upsert_model_usage(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
    ) -> None:
        """Increment the daily aggregated usage row for a model (upsert)."""
        today = utc_now().date().isoformat()
        await self.conn.execute(
            """
            INSERT INTO model_usage_stats
                (model, date, calls, prompt_tokens, completion_tokens, cost_usd, total_latency_ms)
            VALUES (?, ?, 1, ?, ?, ?, ?)
            ON CONFLICT(model, date) DO UPDATE SET
                calls = calls + 1,
                prompt_tokens = prompt_tokens + excluded.prompt_tokens,
                completion_tokens = completion_tokens + excluded.completion_tokens,
                cost_usd = cost_usd + excluded.cost_usd,
                total_latency_ms = total_latency_ms + excluded.total_latency_ms
            """,
            (model, today, prompt_tokens, completion_tokens, cost_usd, latency_ms),
        )
        await self.conn.commit()

    async def record_llm_request(
        self,
        *,
        model: str,
        tier: str = "specialist",
        purpose: str = "general",
        session_id: str | None = None,
        task_run_id: str | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: float = 0.0,
        status: str = "ok",
        error: str = "",
    ) -> str:
        """Persist an individual LLM request telemetry row and roll up daily model stats."""
        req_id = new_id("lreq")
        now_iso = utc_now().isoformat()
        today = now_iso[:10]
        resolved_total = total_tokens or (prompt_tokens + completion_tokens)
        await self.conn.execute(
            """
            INSERT INTO llm_requests (
                request_id, session_id, task_run_id, purpose, tier, model,
                prompt_tokens, completion_tokens, total_tokens, cost_usd,
                latency_ms, status, error, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                req_id,
                session_id,
                task_run_id,
                purpose,
                tier,
                model,
                prompt_tokens,
                completion_tokens,
                resolved_total,
                cost_usd,
                latency_ms,
                status,
                error[:400],
                now_iso,
            ),
        )
        await self.conn.execute(
            """
            INSERT INTO model_usage_stats
                (model, date, calls, prompt_tokens, completion_tokens, cost_usd, total_latency_ms)
            VALUES (?, ?, 1, ?, ?, ?, ?)
            ON CONFLICT(model, date) DO UPDATE SET
                calls = calls + 1,
                prompt_tokens = prompt_tokens + excluded.prompt_tokens,
                completion_tokens = completion_tokens + excluded.completion_tokens,
                cost_usd = cost_usd + excluded.cost_usd,
                total_latency_ms = total_latency_ms + excluded.total_latency_ms
            """,
            (model, today, prompt_tokens, completion_tokens, cost_usd, latency_ms),
        )
        await self.conn.commit()
        return req_id

    async def get_model_usage_stats(self, days: int = 30) -> list[dict[str, Any]]:
        """Return per-model aggregated usage for the past N days."""
        from datetime import timedelta

        since = (utc_now().date() - timedelta(days=days)).isoformat()
        async with self.conn.execute(
            """
            SELECT model,
                   SUM(calls) AS calls,
                   SUM(prompt_tokens) AS prompt_tokens,
                   SUM(completion_tokens) AS completion_tokens,
                   SUM(prompt_tokens + completion_tokens) AS total_tokens,
                   SUM(cost_usd) AS cost_usd,
                   SUM(total_latency_ms) AS total_latency_ms
            FROM model_usage_stats
            WHERE date >= ?
            GROUP BY model
            ORDER BY total_tokens DESC, cost_usd DESC
            """,
            (since,),
        ) as cur:
            rows = await cur.fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            calls = int(d.get("calls") or 0)
            p_tok = int(d.get("prompt_tokens") or 0)
            c_tok = int(d.get("completion_tokens") or 0)
            t_tok = int(d.get("total_tokens") or (p_tok + c_tok))
            lat = float(d.get("total_latency_ms") or 0.0)
            avg_lat = (lat / calls) if calls > 0 else 0.0
            tps = (c_tok / (lat / 1000.0)) if lat > 0 and c_tok > 0 else 0.0
            out.append(
                {
                    "model": d["model"],
                    "calls": calls,
                    "prompt_tokens": p_tok,
                    "completion_tokens": c_tok,
                    "total_tokens": t_tok,
                    "cost_usd": round(float(d.get("cost_usd") or 0.0), 6),
                    "avg_latency_ms": round(avg_lat, 2),
                    "avg_tokens_per_sec": round(tps, 2),
                }
            )
        return out

    async def get_daily_usage_timeseries(self, days: int = 14) -> list[dict[str, Any]]:
        """Return daily aggregated token, call, and cost totals for charting."""
        from datetime import timedelta

        since = (utc_now().date() - timedelta(days=days)).isoformat()
        async with self.conn.execute(
            """
            SELECT date,
                   SUM(calls) AS calls,
                   SUM(prompt_tokens) AS prompt_tokens,
                   SUM(completion_tokens) AS completion_tokens,
                   SUM(cost_usd) AS cost_usd
            FROM model_usage_stats
            WHERE date >= ?
            GROUP BY date
            ORDER BY date ASC
            """,
            (since,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "date": r["date"],
                "calls": int(r["calls"] or 0),
                "prompt_tokens": int(r["prompt_tokens"] or 0),
                "completion_tokens": int(r["completion_tokens"] or 0),
                "total_tokens": int(r["prompt_tokens"] or 0) + int(r["completion_tokens"] or 0),
                "cost_usd": round(float(r["cost_usd"] or 0.0), 6),
            }
            for r in rows
        ]

    async def list_llm_requests(
        self,
        *,
        session_id: str | None = None,
        task_run_id: str | None = None,
        limit: int = 60,
    ) -> list[dict[str, Any]]:
        """Return recent individual LLM request records filtered by session or run."""
        where: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            where.append("session_id = ?")
            params.append(session_id)
        if task_run_id is not None:
            where.append("task_run_id = ?")
            params.append(task_run_id)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        params.append(limit)
        async with self.conn.execute(
            f"SELECT * FROM llm_requests {clause} ORDER BY created_at DESC LIMIT ?",
            params,
        ) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def get_usage_overview(self, days: int = 30) -> dict[str, Any]:
        """Return holistic analytics across models, purposes, tasks, daily trends, and calls."""
        from datetime import timedelta

        since = (utc_now().date() - timedelta(days=days)).isoformat()
        models = await self.get_model_usage_stats(days=days)
        daily = await self.get_daily_usage_timeseries(days=min(days, 30))
        recent_requests = await self.list_llm_requests(limit=60)
        recent_runs = await self.list_task_runs(limit=25)

        async with self.conn.execute(
            """
            SELECT purpose,
                   COUNT(*) AS calls,
                   SUM(prompt_tokens) AS prompt_tokens,
                   SUM(completion_tokens) AS completion_tokens,
                   SUM(total_tokens) AS total_tokens,
                   SUM(cost_usd) AS cost_usd,
                   AVG(latency_ms) AS avg_latency_ms
            FROM llm_requests
            WHERE substr(created_at, 1, 10) >= ?
            GROUP BY purpose
            ORDER BY total_tokens DESC
            """,
            (since,),
        ) as cur:
            purpose_rows = await cur.fetchall()

        total_calls = sum(m["calls"] for m in models)
        total_prompt = sum(m["prompt_tokens"] for m in models)
        total_comp = sum(m["completion_tokens"] for m in models)
        total_tok = sum(m["total_tokens"] for m in models)
        total_cost = round(sum(m["cost_usd"] for m in models), 6)
        weighted_lat = sum(m["avg_latency_ms"] * m["calls"] for m in models)
        avg_lat = round(weighted_lat / total_calls, 2) if total_calls > 0 else 0.0
        total_tps = (
            round(total_comp / (weighted_lat / 1000.0), 2)
            if weighted_lat > 0 and total_comp > 0
            else 0.0
        )

        return {
            "days": days,
            "totals": {
                "calls": total_calls,
                "prompt_tokens": total_prompt,
                "completion_tokens": total_comp,
                "total_tokens": total_tok,
                "cost_usd": total_cost,
                "avg_latency_ms": avg_lat,
                "avg_tokens_per_sec": total_tps,
            },
            "models": models,
            "daily": daily,
            "by_purpose": [
                {
                    "purpose": r["purpose"],
                    "calls": int(r["calls"] or 0),
                    "prompt_tokens": int(r["prompt_tokens"] or 0),
                    "completion_tokens": int(r["completion_tokens"] or 0),
                    "total_tokens": int(r["total_tokens"] or 0),
                    "cost_usd": round(float(r["cost_usd"] or 0.0), 6),
                    "avg_latency_ms": round(float(r["avg_latency_ms"] or 0.0), 2),
                }
                for r in purpose_rows
            ],
            "top_runs": [
                {
                    "task_run_id": r.task_run_id,
                    "session_id": r.session_id,
                    "goal": r.goal,
                    "domain": r.domain,
                    "status": r.status,
                    "total_tokens": r.total_tokens,
                    "spent_usd": round(r.spent_usd, 6),
                    "budget_usd": r.budget_usd,
                    "created_at": r.created_at.isoformat(),
                }
                for r in recent_runs
            ],
            "recent_requests": recent_requests,
        }

    async def get_session_usage(self, session_id: str) -> dict[str, Any]:
        """Return token/cost breakdown for a session across chat messages, runs, and requests."""
        async with self.conn.execute(
            """
            SELECT
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                COUNT(*) AS messages
            FROM session_messages
            WHERE session_id = ? AND role = 'orriven'
            """,
            (session_id,),
        ) as cur:
            msg_row = await cur.fetchone()

        async with self.conn.execute(
            """
            SELECT
                COUNT(*) AS requests,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(cost_usd), 0.0) AS cost_usd
            FROM llm_requests
            WHERE session_id = ?
            """,
            (session_id,),
        ) as cur:
            req_row = await cur.fetchone()

        async with self.conn.execute(
            """
            SELECT
                COUNT(*) AS runs,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(spent_usd), 0.0) AS spent_usd
            FROM task_runs
            WHERE session_id = ?
            """,
            (session_id,),
        ) as cur:
            run_row = await cur.fetchone()

        msg_prompt = int(msg_row["prompt_tokens"] or 0) if msg_row else 0
        msg_comp = int(msg_row["completion_tokens"] or 0) if msg_row else 0
        msg_cost = float(msg_row["cost_usd"] or 0.0) if msg_row else 0.0

        req_prompt = int(req_row["prompt_tokens"] or 0) if req_row else 0
        req_comp = int(req_row["completion_tokens"] or 0) if req_row else 0
        req_total = int(req_row["total_tokens"] or 0) if req_row else 0
        req_cost = float(req_row["cost_usd"] or 0.0) if req_row else 0.0
        req_count = int(req_row["requests"] or 0) if req_row else 0

        run_tokens = int(run_row["total_tokens"] or 0) if run_row else 0
        run_cost = float(run_row["spent_usd"] or 0.0) if run_row else 0.0
        run_count = int(run_row["runs"] or 0) if run_row else 0

        # Prefer tracked llm_requests totals when populated, else combine messages + runs
        combined_tokens = req_total if req_total > 0 else (msg_prompt + msg_comp + run_tokens)
        combined_cost = req_cost if req_cost > 0 else (msg_cost + run_cost)
        combined_prompt = req_prompt if req_prompt > 0 else msg_prompt
        combined_comp = req_comp if req_comp > 0 else msg_comp

        return {
            "session_id": session_id,
            "prompt_tokens": combined_prompt,
            "completion_tokens": combined_comp,
            "total_tokens": combined_tokens,
            "cost_usd": round(combined_cost, 6),
            "requests": req_count,
            "messages": int(msg_row["messages"] or 0) if msg_row else 0,
            "runs": run_count,
            "run_tokens": run_tokens,
            "run_cost_usd": round(run_cost, 6),
        }

    async def save_benchmark_run(self, record: Any) -> None:
        """Persist a completed BenchmarkRunRecord for history browsing."""
        await self.conn.execute(
            """
            INSERT INTO benchmark_runs (
                benchmark_id, prompt, system_prompt, expected_substring,
                models_json, results_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.benchmark_id,
                record.prompt,
                record.system_prompt,
                record.expected_substring,
                json.dumps(record.models),
                json.dumps([r.model_dump(mode="json") for r in record.results]),
                record.created_at,
            ),
        )
        await self.conn.commit()

    async def list_benchmark_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        """List recent model benchmark runs newest first."""
        async with self.conn.execute(
            "SELECT * FROM benchmark_runs ORDER BY created_at DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            results = json.loads(r["results_json"] or "[]")
            models = json.loads(r["models_json"] or "[]")
            ok_runs = [item for item in results if item.get("status") == "ok"]
            fastest = (
                min(ok_runs, key=lambda x: x.get("latency_ms", 0)).get("model")
                if ok_runs
                else None
            )
            cheapest = (
                min(
                    ok_runs,
                    key=lambda x: (x.get("cost_usd", 0.0), x.get("total_tokens", 0)),
                ).get("model")
                if ok_runs
                else None
            )
            passed = sum(
                1
                for item in results
                if item.get("status") == "ok" and item.get("matched_expected") is not False
            )
            out.append(
                {
                    "benchmark_id": r["benchmark_id"],
                    "prompt": r["prompt"],
                    "system_prompt": r["system_prompt"],
                    "expected_substring": r["expected_substring"],
                    "models": models,
                    "results": results,
                    "fastest_model": fastest,
                    "cheapest_model": cheapest,
                    "passed_count": passed,
                    "total_models": len(models),
                    "created_at": r["created_at"],
                }
            )
        return out

    # --- Task Runs & Nodes ---

    async def create_task_run(self, run: TaskRun) -> TaskRun:
        """Persist a new TaskRun record."""
        await self.conn.execute(
            """
            INSERT INTO task_runs (
                task_run_id, session_id, goal, domain, project_root, workspace_mode,
                autonomy, status, budget_usd, spent_usd, total_tokens,
                replan_cycles, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run.task_run_id,
                run.session_id,
                run.goal,
                run.domain,
                run.project_root,
                run.workspace_mode,
                run.autonomy,
                run.status,
                run.budget_usd,
                run.spent_usd,
                run.total_tokens,
                run.replan_cycles,
                run.created_at.isoformat(),
                run.updated_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return run

    async def update_task_run(self, run: TaskRun) -> TaskRun:
        """Update mutable status and telemetry fields of an existing TaskRun."""
        run.updated_at = utc_now()
        await self.conn.execute(
            """
            UPDATE task_runs SET
                domain = ?, status = ?, spent_usd = ?, total_tokens = ?,
                replan_cycles = ?, updated_at = ?
            WHERE task_run_id = ?
            """,
            (
                run.domain,
                run.status,
                run.spent_usd,
                run.total_tokens,
                run.replan_cycles,
                run.updated_at.isoformat(),
                run.task_run_id,
            ),
        )
        await self.conn.commit()
        return run

    async def get_task_run(self, task_run_id: str) -> TaskRun | None:
        """Fetch one TaskRun by ID."""
        async with self.conn.execute(
            "SELECT * FROM task_runs WHERE task_run_id = ?", (task_run_id,)
        ) as cur:
            row = await cur.fetchone()
        return TaskRun.model_validate(dict(row)) if row else None

    async def list_task_runs(self, limit: int = 50) -> list[TaskRun]:
        """List recent TaskRuns ordered newest first."""
        async with self.conn.execute(
            "SELECT * FROM task_runs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [TaskRun.model_validate(dict(row)) for row in rows]

    async def upsert_task_node(self, node: TaskNode) -> TaskNode:
        """Insert or update a TaskNode inside a TaskRun."""
        await self.conn.execute(
            """
            INSERT INTO task_nodes (
                node_id, task_run_id, title, category, description,
                depends_on_json, expected_artifacts_json, acceptance_criteria_json,
                assigned_instance_id, assigned_group_id, status,
                reassignment_count, max_tokens, timeout_s
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
                title = excluded.title,
                category = excluded.category,
                description = excluded.description,
                depends_on_json = excluded.depends_on_json,
                expected_artifacts_json = excluded.expected_artifacts_json,
                acceptance_criteria_json = excluded.acceptance_criteria_json,
                assigned_instance_id = excluded.assigned_instance_id,
                assigned_group_id = excluded.assigned_group_id,
                status = excluded.status,
                reassignment_count = excluded.reassignment_count
            """,
            (
                node.node_id,
                node.task_run_id,
                node.title,
                node.category,
                node.description,
                json.dumps(node.depends_on),
                json.dumps(node.expected_artifacts),
                json.dumps(node.acceptance_criteria),
                node.assigned_instance_id,
                node.assigned_group_id,
                node.status,
                node.reassignment_count,
                node.max_tokens,
                node.timeout_s,
            ),
        )
        await self.conn.commit()
        return node

    async def list_task_nodes(self, task_run_id: str) -> list[TaskNode]:
        """Return all TaskNodes belonging to a TaskRun."""
        async with self.conn.execute(
            "SELECT * FROM task_nodes WHERE task_run_id = ?", (task_run_id,)
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_task_node(dict(r)) for r in rows]

    # --- Agent Blueprints, Groups, Instances & Cognition ---

    async def upsert_blueprint(self, bp: AgentBlueprint) -> AgentBlueprint:
        """Insert or update an AgentBlueprint in the persistent registry."""
        await self.conn.execute(
            """
            INSERT INTO agent_blueprints (
                blueprint_id, name, chosen_name, identity_statement, version,
                parent_blueprint_id, category, tags_json, domains_json,
                system_prompt, operating_rules_json, allowed_tools_json,
                model_tier, temperature, lifecycle_state, pinned,
                runs_count, accept_count, reject_count, ema_score,
                bayesian_rating, calibration_score, avg_token_cost,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(blueprint_id) DO UPDATE SET
                name = excluded.name,
                chosen_name = excluded.chosen_name,
                identity_statement = excluded.identity_statement,
                version = excluded.version,
                category = excluded.category,
                tags_json = excluded.tags_json,
                domains_json = excluded.domains_json,
                system_prompt = excluded.system_prompt,
                operating_rules_json = excluded.operating_rules_json,
                allowed_tools_json = excluded.allowed_tools_json,
                model_tier = excluded.model_tier,
                temperature = excluded.temperature,
                lifecycle_state = excluded.lifecycle_state,
                pinned = excluded.pinned,
                runs_count = excluded.runs_count,
                accept_count = excluded.accept_count,
                reject_count = excluded.reject_count,
                ema_score = excluded.ema_score,
                bayesian_rating = excluded.bayesian_rating,
                calibration_score = excluded.calibration_score,
                avg_token_cost = excluded.avg_token_cost,
                updated_at = excluded.updated_at
            """,
            (
                bp.blueprint_id,
                bp.name,
                bp.chosen_name,
                bp.identity_statement,
                bp.version,
                bp.parent_blueprint_id,
                bp.category,
                json.dumps(bp.tags),
                json.dumps(bp.domains),
                bp.system_prompt,
                json.dumps(bp.operating_rules),
                json.dumps(bp.allowed_tools),
                bp.model_tier,
                bp.temperature,
                bp.lifecycle_state,
                int(bp.pinned),
                bp.runs_count,
                bp.accept_count,
                bp.reject_count,
                bp.ema_score,
                bp.bayesian_rating,
                bp.calibration_score,
                bp.avg_token_cost,
                bp.created_at.isoformat(),
                bp.updated_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return bp

    async def get_blueprint(self, blueprint_id: str) -> AgentBlueprint | None:
        """Fetch one AgentBlueprint by ID."""
        async with self.conn.execute(
            "SELECT * FROM agent_blueprints WHERE blueprint_id = ?", (blueprint_id,)
        ) as cur:
            row = await cur.fetchone()
        return _row_to_blueprint(dict(row)) if row else None

    async def list_blueprints(self, *, include_destructed: bool = False) -> list[AgentBlueprint]:
        """Fetch saved AgentBlueprints ordered by Bayesian rating."""
        sql = (
            "SELECT * FROM agent_blueprints ORDER BY bayesian_rating DESC"
            if include_destructed
            else (
                "SELECT * FROM agent_blueprints WHERE lifecycle_state != 'destructed' "
                "ORDER BY bayesian_rating DESC"
            )
        )
        async with self.conn.execute(sql) as cur:
            rows = await cur.fetchall()
        return [_row_to_blueprint(dict(row)) for row in rows]

    async def purge_destructed_blueprints(self) -> int:
        """Delete retired/destructed blueprints that have no active instance references."""
        cur = await self.conn.execute(
            """
            DELETE FROM agent_blueprints
            WHERE lifecycle_state = 'destructed'
              AND blueprint_id NOT IN (SELECT DISTINCT blueprint_id FROM agent_instances)
            """
        )
        await self.conn.commit()
        return cur.rowcount or 0

    async def upsert_group(self, group: AgentGroup) -> AgentGroup:
        """Insert or update an AgentGroup."""
        await self.conn.execute(
            """
            INSERT INTO agent_groups (
                group_id, task_run_id, name, category, topology,
                member_instance_ids_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(group_id) DO UPDATE SET
                name = excluded.name,
                category = excluded.category,
                topology = excluded.topology,
                member_instance_ids_json = excluded.member_instance_ids_json
            """,
            (
                group.group_id,
                group.task_run_id,
                group.name,
                group.category,
                group.topology,
                json.dumps(group.member_instance_ids),
                group.created_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return group

    async def list_groups(self, task_run_id: str) -> list[AgentGroup]:
        """List AgentGroups for a TaskRun."""
        async with self.conn.execute(
            "SELECT * FROM agent_groups WHERE task_run_id = ?", (task_run_id,)
        ) as cur:
            rows = await cur.fetchall()
        return [
            AgentGroup(
                group_id=r["group_id"],
                task_run_id=r["task_run_id"],
                name=r["name"],
                category=r["category"],
                topology=r["topology"],
                member_instance_ids=json.loads(r["member_instance_ids_json"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def upsert_instance(self, instance: AgentInstance) -> AgentInstance:
        """Insert or update an AgentInstance."""
        await self.conn.execute(
            """
            INSERT INTO agent_instances (
                instance_id, task_run_id, blueprint_id, group_id,
                display_name, category, access_tier, model_tier, role_label,
                shared_folders_json, workspace_path, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(instance_id) DO UPDATE SET
                group_id = excluded.group_id,
                category = excluded.category,
                access_tier = excluded.access_tier,
                model_tier = excluded.model_tier,
                role_label = excluded.role_label,
                shared_folders_json = excluded.shared_folders_json,
                status = excluded.status
            """,
            (
                instance.instance_id,
                instance.task_run_id,
                instance.blueprint_id,
                instance.group_id,
                instance.display_name,
                instance.category,
                instance.access_tier,
                instance.model_tier,
                instance.role_label,
                json.dumps(instance.shared_folders),
                instance.workspace_path,
                instance.status,
                instance.created_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return instance

    async def list_instances(self, task_run_id: str) -> list[AgentInstance]:
        """List AgentInstances for a TaskRun."""
        async with self.conn.execute(
            "SELECT * FROM agent_instances WHERE task_run_id = ? ORDER BY created_at ASC",
            (task_run_id,),
        ) as cur:
            rows = await cur.fetchall()
        out: list[AgentInstance] = []
        for r in rows:
            d = dict(r)
            raw_shared = d.pop("shared_folders_json", None) or "[]"
            try:
                d["shared_folders"] = (
                    json.loads(raw_shared) if isinstance(raw_shared, str) else raw_shared
                )
            except json.JSONDecodeError:
                d["shared_folders"] = []
            out.append(AgentInstance.model_validate(d))
        return out

    async def upsert_folder_grant(self, grant: FolderAccessGrant) -> FolderAccessGrant:
        """Persist or update a cross-agent FolderAccessGrant."""
        await self.conn.execute(
            """
            INSERT INTO folder_grants (
                grant_id, task_run_id, owner_agent_id, target_id,
                rel_path, permission, granted_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(grant_id) DO UPDATE SET
                permission = excluded.permission
            """,
            (
                grant.grant_id,
                grant.task_run_id,
                grant.owner_agent_id,
                grant.target_id,
                grant.rel_path,
                grant.permission,
                grant.granted_by,
                grant.created_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return grant

    async def delete_folder_grant(
        self, task_run_id: str, owner_agent_id: str, target_id: str, rel_path: str
    ) -> int:
        """Revoke matching folder grant(s)."""
        cur = await self.conn.execute(
            """
            DELETE FROM folder_grants
            WHERE task_run_id = ? AND owner_agent_id = ? AND target_id = ? AND rel_path = ?
            """,
            (task_run_id, owner_agent_id, target_id, rel_path),
        )
        await self.conn.commit()
        return cur.rowcount or 0

    async def list_folder_grants(self, task_run_id: str) -> list[FolderAccessGrant]:
        """List active cross-agent folder access grants in a TaskRun."""
        async with self.conn.execute(
            "SELECT * FROM folder_grants WHERE task_run_id = ? ORDER BY created_at ASC",
            (task_run_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [FolderAccessGrant.model_validate(dict(r)) for r in rows]

    async def upsert_cognitive_state(self, task_run_id: str, state: CognitiveState) -> None:
        """Persist latest CognitiveState snapshot for an AgentInstance."""
        await self.conn.execute(
            """
            INSERT INTO cognitive_states (
                instance_id, task_run_id, chosen_name, current_phase,
                working_beliefs_json, epistemic_confidence, role_fit_score,
                cognitive_load, drift_count, identified_gaps_json,
                active_neuro_signal_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(instance_id) DO UPDATE SET
                current_phase = excluded.current_phase,
                working_beliefs_json = excluded.working_beliefs_json,
                epistemic_confidence = excluded.epistemic_confidence,
                role_fit_score = excluded.role_fit_score,
                cognitive_load = excluded.cognitive_load,
                drift_count = excluded.drift_count,
                identified_gaps_json = excluded.identified_gaps_json,
                active_neuro_signal_json = excluded.active_neuro_signal_json,
                updated_at = excluded.updated_at
            """,
            (
                state.instance_id,
                task_run_id,
                state.chosen_name,
                state.current_phase,
                json.dumps(state.working_beliefs),
                state.epistemic_confidence,
                state.role_fit_score,
                state.cognitive_load,
                state.drift_count,
                json.dumps(state.identified_gaps),
                state.active_neuro_signal.model_dump_json(),
                state.updated_at.isoformat(),
            ),
        )
        await self.conn.commit()

    async def list_cognitive_states(self, task_run_id: str) -> list[CognitiveState]:
        """Return latest CognitiveState snapshots for a TaskRun."""
        async with self.conn.execute(
            "SELECT * FROM cognitive_states WHERE task_run_id = ?", (task_run_id,)
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_cognitive_state(dict(r)) for r in rows]

    async def upsert_reassignment(self, req: ReassignmentRequest) -> None:
        """Persist a bottom-up ReassignmentRequest."""
        await self.conn.execute(
            """
            INSERT INTO reassignment_requests (
                request_id, task_run_id, source_instance_id, source_node_id,
                request_type, reason, recommended_category, recommended_tags_json,
                target_node_id, handoff_notes, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(request_id) DO UPDATE SET status = excluded.status
            """,
            (
                req.request_id,
                req.task_run_id,
                req.source_instance_id,
                req.source_node_id,
                req.request_type,
                req.reason,
                req.recommended_category,
                json.dumps(req.recommended_tags),
                req.target_node_id,
                req.handoff_notes,
                req.status,
                req.created_at.isoformat(),
            ),
        )
        await self.conn.commit()

    async def get_reassignment(self, request_id: str) -> ReassignmentRequest | None:
        """Fetch one ReassignmentRequest by ID."""
        async with self.conn.execute(
            "SELECT * FROM reassignment_requests WHERE request_id = ?", (request_id,)
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return None
        r = dict(row)
        return ReassignmentRequest(
            request_id=r["request_id"],
            task_run_id=r["task_run_id"],
            source_instance_id=r["source_instance_id"],
            source_node_id=r["source_node_id"],
            request_type=r["request_type"],
            reason=r["reason"],
            recommended_category=r["recommended_category"],
            recommended_tags=json.loads(r["recommended_tags_json"]),
            target_node_id=r["target_node_id"],
            handoff_notes=r["handoff_notes"],
            status=r["status"],
            created_at=r["created_at"],
        )

    async def list_reassignments(self, task_run_id: str) -> list[ReassignmentRequest]:
        """List ReassignmentRequests for a TaskRun."""
        async with self.conn.execute(
            "SELECT * FROM reassignment_requests WHERE task_run_id = ? ORDER BY created_at DESC",
            (task_run_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            ReassignmentRequest(
                request_id=r["request_id"],
                task_run_id=r["task_run_id"],
                source_instance_id=r["source_instance_id"],
                source_node_id=r["source_node_id"],
                request_type=r["request_type"],
                reason=r["reason"],
                recommended_category=r["recommended_category"],
                recommended_tags=json.loads(r["recommended_tags_json"]),
                target_node_id=r["target_node_id"],
                handoff_notes=r["handoff_notes"],
                status=r["status"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def insert_neuro_signal(self, task_run_id: str, signal: NeuroControlSignal) -> None:
        """Persist an issued NeuroControlSignal."""
        await self.conn.execute(
            """
            INSERT INTO neuro_signals (
                signal_id, task_run_id, target_scope, target_id,
                exploration_gain, precision_rigor, attention_priority,
                inhibitory_damping, tier_override, directive_note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                signal.signal_id,
                task_run_id,
                signal.target_scope,
                signal.target_id,
                signal.exploration_gain,
                signal.precision_rigor,
                signal.attention_priority,
                signal.inhibitory_damping,
                signal.tier_override,
                signal.directive_note,
                signal.created_at.isoformat(),
            ),
        )
        await self.conn.commit()

    async def latest_neuro_signal(self, task_run_id: str) -> NeuroControlSignal:
        """Return latest global NeuroControlSignal for a TaskRun or default."""
        async with self.conn.execute(
            "SELECT * FROM neuro_signals WHERE task_run_id = ? AND target_scope = 'global' "
            "ORDER BY created_at DESC LIMIT 1",
            (task_run_id,),
        ) as cur:
            row = await cur.fetchone()
        return NeuroControlSignal.model_validate(dict(row)) if row else NeuroControlSignal()

    # --- Evaluations, Proposals, Messages & Events ---

    async def insert_evaluation(self, record: EvaluationRecord) -> None:
        """Persist an EvaluationRecord produced by the Scorer."""
        await self.conn.execute(
            """
            INSERT INTO evaluations (
                eval_id, task_run_id, task_node_id, agent_instance_id, blueprint_id,
                deterministic_score, judge_score, governance_score, efficiency_score,
                calibration_score, human_score, composite_score, verdict,
                evidence_json, failure_tags_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.eval_id,
                record.task_run_id,
                record.task_node_id,
                record.agent_instance_id,
                record.blueprint_id,
                record.deterministic_score,
                record.judge_score,
                record.governance_score,
                record.efficiency_score,
                record.calibration_score,
                record.human_score,
                record.composite_score,
                record.verdict,
                json.dumps(record.evidence),
                json.dumps(record.failure_tags),
                record.created_at.isoformat(),
            ),
        )
        await self.conn.commit()

    @staticmethod
    def _row_to_evaluation(r: aiosqlite.Row) -> EvaluationRecord:
        return EvaluationRecord(
            eval_id=r["eval_id"],
            task_run_id=r["task_run_id"],
            task_node_id=r["task_node_id"],
            agent_instance_id=r["agent_instance_id"],
            blueprint_id=r["blueprint_id"],
            deterministic_score=r["deterministic_score"],
            judge_score=r["judge_score"],
            governance_score=r["governance_score"],
            efficiency_score=r["efficiency_score"],
            calibration_score=r["calibration_score"],
            human_score=r["human_score"],
            composite_score=r["composite_score"],
            verdict=r["verdict"],
            evidence=json.loads(r["evidence_json"]),
            failure_tags=json.loads(r["failure_tags_json"]),
            created_at=r["created_at"],
        )

    async def list_evaluations(self, task_run_id: str) -> list[EvaluationRecord]:
        """List EvaluationRecords for a TaskRun."""
        async with self.conn.execute(
            "SELECT * FROM evaluations WHERE task_run_id = ? ORDER BY created_at ASC",
            (task_run_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [self._row_to_evaluation(r) for r in rows]

    async def list_blueprint_evaluations(
        self, blueprint_id: str, limit: int = 5
    ) -> list[EvaluationRecord]:
        """List recent EvaluationRecords scored for one AgentBlueprint."""
        async with self.conn.execute(
            "SELECT * FROM evaluations WHERE blueprint_id = ? ORDER BY created_at DESC LIMIT ?",
            (blueprint_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [self._row_to_evaluation(r) for r in rows]

    async def get_evaluation(self, eval_id: str) -> EvaluationRecord | None:
        """Fetch a single EvaluationRecord by eval_id."""
        async with self.conn.execute(
            "SELECT * FROM evaluations WHERE eval_id = ?", (eval_id,)
        ) as cur:
            row = await cur.fetchone()
        return self._row_to_evaluation(row) if row else None

    async def apply_human_score(
        self, eval_id: str, human_score: float
    ) -> EvaluationRecord | None:
        """Update an EvaluationRecord with explicit human feedback."""
        async with self.conn.execute(
            "SELECT * FROM evaluations WHERE eval_id = ?", (eval_id,)
        ) as cur:
            row = await cur.fetchone()
        if not row:
            return None
        r = dict(row)
        blended = round(max(0.0, min(1.0, 0.5 * r["composite_score"] + 0.5 * human_score)), 4)
        verdict = "accept" if blended >= 0.75 else ("revise" if blended >= 0.45 else "reject")
        await self.conn.execute(
            "UPDATE evaluations SET human_score = ?, composite_score = ?, verdict = ? "
            "WHERE eval_id = ?",
            (human_score, blended, verdict, eval_id),
        )
        await self.conn.commit()
        return EvaluationRecord(
            eval_id=r["eval_id"],
            task_run_id=r["task_run_id"],
            task_node_id=r["task_node_id"],
            agent_instance_id=r["agent_instance_id"],
            blueprint_id=r["blueprint_id"],
            deterministic_score=r["deterministic_score"],
            judge_score=r["judge_score"],
            governance_score=r["governance_score"],
            efficiency_score=r["efficiency_score"],
            calibration_score=r["calibration_score"],
            human_score=human_score,
            composite_score=blended,
            verdict=verdict,  # type: ignore[arg-type]
            evidence=json.loads(r["evidence_json"]),
            failure_tags=json.loads(r["failure_tags_json"]),
            created_at=r["created_at"],
        )

    async def upsert_proposal(self, proposal: ChangeProposal) -> ChangeProposal:
        """Insert or update a ChangeProposal in the Pull/Push queue."""
        proposal.updated_at = utc_now()
        await self.conn.execute(
            """
            INSERT INTO proposals (
                proposal_id, task_run_id, task_node_id, author_agent_id,
                target_scope, base_revision, summary, files_changed_json,
                verification_claims_json, patch_text, status, reviewer_notes,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(proposal_id) DO UPDATE SET
                status = excluded.status,
                reviewer_notes = excluded.reviewer_notes,
                patch_text = excluded.patch_text,
                files_changed_json = excluded.files_changed_json,
                updated_at = excluded.updated_at
            """,
            (
                proposal.proposal_id,
                proposal.task_run_id,
                proposal.task_node_id,
                proposal.author_agent_id,
                proposal.target_scope,
                proposal.base_revision,
                proposal.summary,
                json.dumps([d.model_dump() for d in proposal.files_changed]),
                json.dumps(proposal.verification_claims),
                proposal.patch_text,
                proposal.status,
                proposal.reviewer_notes,
                proposal.created_at.isoformat(),
                proposal.updated_at.isoformat(),
            ),
        )
        await self.conn.commit()
        return proposal

    async def get_proposal(self, proposal_id: str) -> ChangeProposal | None:
        """Fetch a single ChangeProposal by ID."""
        async with self.conn.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
        ) as cur:
            row = await cur.fetchone()
        return _row_to_proposal(dict(row)) if row else None

    async def list_proposals(
        self,
        *,
        task_run_id: str | None = None,
        status: ProposalStatus | None = None,
    ) -> list[ChangeProposal]:
        """List ChangeProposals optionally filtered by TaskRun and status."""
        clauses: list[str] = []
        params: list[Any] = []
        if task_run_id:
            clauses.append("task_run_id = ?")
            params.append(task_run_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        async with self.conn.execute(
            f"SELECT * FROM proposals {where} ORDER BY created_at DESC",
            tuple(params),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_proposal(dict(r)) for r in rows]

    async def insert_message(self, msg: AgentMessage) -> None:
        """Persist an inter-agent message."""
        await self.conn.execute(
            """
            INSERT INTO messages (
                message_id, task_run_id, thread_id, sender_id, recipient_id,
                kind, summary, body, referenced_files_json, hop_count, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg.message_id,
                msg.task_run_id,
                msg.thread_id,
                msg.sender_id,
                msg.recipient_id,
                msg.kind,
                msg.summary,
                msg.body,
                json.dumps(msg.referenced_files),
                msg.hop_count,
                msg.timestamp.isoformat(),
            ),
        )
        await self.conn.commit()

    async def list_messages(self, task_run_id: str, limit: int = 200) -> list[AgentMessage]:
        """List chronological AgentMessages for a TaskRun."""
        async with self.conn.execute(
            "SELECT * FROM messages WHERE task_run_id = ? ORDER BY timestamp ASC LIMIT ?",
            (task_run_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [
            AgentMessage(
                message_id=r["message_id"],
                task_run_id=r["task_run_id"],
                thread_id=r["thread_id"],
                sender_id=r["sender_id"],
                recipient_id=r["recipient_id"],
                sender_name=(
                    "Orriven"
                    if r["sender_id"] == "orriven"
                    else "You"
                    if r["sender_id"] == "user"
                    else None
                ),
                recipient_name=(
                    "All agents"
                    if r["recipient_id"] == "all"
                    else "Orriven"
                    if r["recipient_id"] == "orriven"
                    else None
                ),
                kind=r["kind"],
                summary=r["summary"],
                body=r["body"],
                referenced_files=json.loads(r["referenced_files_json"]),
                hop_count=r["hop_count"],
                timestamp=r["timestamp"],
            )
            for r in rows
        ]

    async def insert_event(self, event: OrrivenEvent) -> None:
        """Persist an OrrivenEvent to the audit stream."""
        await self.conn.execute(
            """
            INSERT INTO events (
                event_id, task_run_id, event_type, source_id, summary, payload_json, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.task_run_id,
                event.event_type,
                event.source_id,
                event.summary,
                json.dumps(event.payload),
                event.timestamp.isoformat(),
            ),
        )
        await self.conn.commit()

    async def list_events(
        self,
        task_run_id: str,
        limit: int = 200,
        *,
        after_event_id: str | None = None,
    ) -> list[OrrivenEvent]:
        """List chronological audit events for one TaskRun, optionally after a cursor."""
        cursor_rowid: int | None = None
        if after_event_id:
            async with self.conn.execute(
                "SELECT rowid FROM events WHERE task_run_id = ? AND event_id = ?",
                (task_run_id, after_event_id),
            ) as cur:
                cursor_row = await cur.fetchone()
            if cursor_row is not None:
                cursor_rowid = int(cursor_row["rowid"])

        if cursor_rowid is not None:
            sql = (
                "SELECT * FROM events WHERE task_run_id = ? AND rowid > ? "
                "ORDER BY rowid ASC LIMIT ?"
            )
            params: tuple[Any, ...] = (task_run_id, cursor_rowid, limit)
        else:
            sql = (
                "SELECT * FROM events WHERE task_run_id = ? "
                "ORDER BY timestamp ASC, rowid ASC LIMIT ?"
            )
            params = (task_run_id, limit)

        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [
            OrrivenEvent(
                event_id=r["event_id"],
                task_run_id=r["task_run_id"],
                event_type=r["event_type"],
                source_id=r["source_id"],
                summary=r["summary"],
                payload=json.loads(r["payload_json"]),
                timestamp=r["timestamp"],
            )
            for r in rows
        ]

    # --- Memory: Recipes, Episodes & Antipatterns ---

    async def upsert_recipe(self, recipe: MicroTaskRecipe) -> None:
        """Persist a learned MicroTaskRecipe and refresh FTS5 index."""
        await self.conn.execute(
            """
            INSERT INTO recipes (
                recipe_id, domain, category, title, trigger_pattern,
                recommended_tags_json, steps_json, pitfalls_json, checks_json,
                success_count, failure_count, confidence, last_used_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(recipe_id) DO UPDATE SET
                domain = excluded.domain,
                category = excluded.category,
                title = excluded.title,
                trigger_pattern = excluded.trigger_pattern,
                recommended_tags_json = excluded.recommended_tags_json,
                steps_json = excluded.steps_json,
                pitfalls_json = excluded.pitfalls_json,
                checks_json = excluded.checks_json,
                success_count = excluded.success_count,
                failure_count = excluded.failure_count,
                confidence = excluded.confidence,
                last_used_at = excluded.last_used_at
            """,
            (
                recipe.recipe_id,
                recipe.domain,
                recipe.category,
                recipe.title,
                recipe.trigger_pattern,
                json.dumps(recipe.recommended_blueprint_tags),
                json.dumps(recipe.steps),
                json.dumps(recipe.pitfalls_to_avoid),
                json.dumps(recipe.verification_checks),
                recipe.success_count,
                recipe.failure_count,
                recipe.confidence,
                recipe.last_used_at.isoformat(),
            ),
        )
        await self.conn.execute(
            "DELETE FROM recipes_fts WHERE recipe_id = ?", (recipe.recipe_id,)
        )
        await self.conn.execute(
            "INSERT INTO recipes_fts (recipe_id, title, trigger_pattern, steps_text) "
            "VALUES (?, ?, ?, ?)",
            (
                recipe.recipe_id,
                recipe.title,
                recipe.trigger_pattern,
                " ".join(recipe.steps),
            ),
        )
        await self.conn.commit()

    async def upsert_recipe_embedding(self, recipe_id: str, vector: list[float]) -> None:
        """Store normalized dense embedding vector for semantic recipe ranking."""
        await self.conn.execute(
            """
            INSERT INTO recipe_embeddings (recipe_id, vector_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(recipe_id) DO UPDATE SET
                vector_json = excluded.vector_json,
                updated_at = excluded.updated_at
            """,
            (recipe_id, json.dumps(vector), utc_now().isoformat()),
        )
        await self.conn.commit()

    async def list_recipe_embeddings(self) -> dict[str, list[float]]:
        """Load stored embedding vectors keyed by recipe_id."""
        async with self.conn.execute(
            "SELECT recipe_id, vector_json FROM recipe_embeddings"
        ) as cur:
            rows = await cur.fetchall()
        return {r["recipe_id"]: json.loads(r["vector_json"]) for r in rows}

    async def prune_weak_recipes(self, min_confidence: float = 0.35) -> int:
        """Delete low-confidence recipes from persistent memory and FTS index."""
        async with self.conn.execute(
            "SELECT recipe_id FROM recipes WHERE confidence < ? AND failure_count >= 2",
            (min_confidence,),
        ) as cur:
            stale = [r["recipe_id"] for r in await cur.fetchall()]
        if not stale:
            return 0
        placeholders = ",".join("?" for _ in stale)
        await self.conn.execute(
            f"DELETE FROM recipes_fts WHERE recipe_id IN ({placeholders})", tuple(stale)
        )
        await self.conn.execute(
            f"DELETE FROM recipes WHERE recipe_id IN ({placeholders})", tuple(stale)
        )
        await self.conn.commit()
        return len(stale)

    async def list_recipes(
        self, *, domain: str | None = None, min_confidence: float = 0.0, limit: int = 50
    ) -> list[MicroTaskRecipe]:
        """List saved MicroTaskRecipes sorted by confidence."""
        clauses = ["confidence >= ?"]
        params: list[Any] = [min_confidence]
        if domain:
            clauses.append("domain = ?")
            params.append(domain)
        params.append(limit)
        async with self.conn.execute(
            f"SELECT * FROM recipes WHERE {' AND '.join(clauses)} "
            "ORDER BY confidence DESC, success_count DESC LIMIT ?",
            tuple(params),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_recipe(dict(r)) for r in rows]

    async def search_recipes_fts(self, query: str, limit: int = 10) -> list[MicroTaskRecipe]:
        """Search recipes using FTS5 BM25 ranking with LIKE fallback."""
        tokens = [tok.strip('"*()') for tok in query.split() if len(tok.strip('"*()')) >= 2]
        if not tokens:
            return await self.list_recipes(limit=limit)

        match_expr = " OR ".join(f'"{tok}"' for tok in tokens[:8])
        async with self.conn.execute(
            """
            SELECT r.* FROM recipes r
            JOIN recipes_fts f ON r.recipe_id = f.recipe_id
            WHERE recipes_fts MATCH ?
            ORDER BY bm25(recipes_fts), r.confidence DESC
            LIMIT ?
            """,
            (match_expr, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_recipe(dict(r)) for r in rows]

    async def insert_episode(self, episode: EpisodeRecord) -> None:
        """Persist a compressed TaskRun episode."""
        await self.conn.execute(
            """
            INSERT INTO episodes (
                episode_id, task_run_id, domain, goal_summary, dag_template_summary,
                group_topology, winning_blueprint_ids_json, composite_score,
                duration_s, total_cost_usd, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                episode.episode_id,
                episode.task_run_id,
                episode.domain,
                episode.goal_summary,
                episode.dag_template_summary,
                episode.group_topology,
                json.dumps(episode.winning_blueprint_ids),
                episode.composite_score,
                episode.duration_s,
                episode.total_cost_usd,
                episode.created_at.isoformat(),
            ),
        )
        await self.conn.commit()

    async def list_episodes(
        self, *, domain: str | None = None, limit: int = 30
    ) -> list[EpisodeRecord]:
        """List historical TaskRun episodes."""
        sql = (
            "SELECT * FROM episodes WHERE domain = ? ORDER BY created_at DESC LIMIT ?"
            if domain
            else "SELECT * FROM episodes ORDER BY created_at DESC LIMIT ?"
        )
        params = (domain, limit) if domain else (limit,)
        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [
            EpisodeRecord(
                episode_id=r["episode_id"],
                task_run_id=r["task_run_id"],
                domain=r["domain"],
                goal_summary=r["goal_summary"],
                dag_template_summary=r["dag_template_summary"],
                group_topology=r["group_topology"],
                winning_blueprint_ids=json.loads(r["winning_blueprint_ids_json"]),
                composite_score=r["composite_score"],
                duration_s=r["duration_s"],
                total_cost_usd=r["total_cost_usd"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def upsert_antipattern(self, anti: AntiPatternRecord) -> None:
        """Insert or increment an AntiPatternRecord."""
        await self.conn.execute(
            """
            INSERT INTO antipatterns (
                antipattern_id, domain, category, title, failure_tags_json,
                avoidance_rule, occurrences, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(antipattern_id) DO UPDATE SET
                occurrences = antipatterns.occurrences + 1,
                avoidance_rule = excluded.avoidance_rule
            """,
            (
                anti.antipattern_id,
                anti.domain,
                anti.category,
                anti.title,
                json.dumps(anti.failure_tags),
                anti.avoidance_rule,
                anti.occurrences,
                anti.created_at.isoformat(),
            ),
        )
        await self.conn.commit()

    async def get_recipe(self, recipe_id: str) -> MicroTaskRecipe | None:
        """Fetch a single saved MicroTaskRecipe by ID."""
        async with self.conn.execute(
            "SELECT * FROM recipes WHERE recipe_id = ?", (recipe_id,)
        ) as cur:
            row = await cur.fetchone()
        return _row_to_recipe(dict(row)) if row else None

    async def update_recipe(
        self, recipe_id: str, **updates: Any
    ) -> MicroTaskRecipe | None:
        """Update mutable fields on a MicroTaskRecipe and refresh FTS5."""
        existing = await self.get_recipe(recipe_id)
        if existing is None:
            return None
        clean_updates = {k: v for k, v in updates.items() if v is not None}
        if not clean_updates:
            return existing
        updated = existing.model_copy(update=clean_updates)
        await self.upsert_recipe(updated)
        return updated

    async def delete_recipe(self, recipe_id: str) -> bool:
        """Remove a recipe and its FTS5 index row."""
        await self.conn.execute(
            "DELETE FROM recipes_fts WHERE recipe_id = ?", (recipe_id,)
        )
        cur = await self.conn.execute(
            "DELETE FROM recipes WHERE recipe_id = ?", (recipe_id,)
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def list_antipatterns(
        self, *, domain: str | None = None, limit: int = 30
    ) -> list[AntiPatternRecord]:
        """List known failure modes / anti-patterns."""
        sql = (
            "SELECT * FROM antipatterns WHERE domain = ? ORDER BY occurrences DESC LIMIT ?"
            if domain
            else "SELECT * FROM antipatterns ORDER BY occurrences DESC LIMIT ?"
        )
        params = (domain, limit) if domain else (limit,)
        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [
            AntiPatternRecord(
                antipattern_id=r["antipattern_id"],
                domain=r["domain"],
                category=r["category"],
                title=r["title"],
                failure_tags=json.loads(r["failure_tags_json"]),
                avoidance_rule=r["avoidance_rule"],
                occurrences=r["occurrences"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def get_antipattern(self, antipattern_id: str) -> AntiPatternRecord | None:
        """Fetch a single AntiPatternRecord by ID."""
        async with self.conn.execute(
            "SELECT * FROM antipatterns WHERE antipattern_id = ?", (antipattern_id,)
        ) as cur:
            r = await cur.fetchone()
        if r is None:
            return None
        return AntiPatternRecord(
            antipattern_id=r["antipattern_id"],
            domain=r["domain"],
            category=r["category"],
            title=r["title"],
            failure_tags=json.loads(r["failure_tags_json"]),
            avoidance_rule=r["avoidance_rule"],
            occurrences=r["occurrences"],
            created_at=r["created_at"],
        )

    async def update_antipattern(
        self, antipattern_id: str, **updates: Any
    ) -> AntiPatternRecord | None:
        """Update editable fields on an existing AntiPatternRecord."""
        existing = await self.get_antipattern(antipattern_id)
        if existing is None:
            return None
        clean_updates = {k: v for k, v in updates.items() if v is not None}
        if not clean_updates:
            return existing
        updated = existing.model_copy(update=clean_updates)
        await self.conn.execute(
            """
            UPDATE antipatterns
            SET domain = ?, category = ?, title = ?, failure_tags_json = ?, avoidance_rule = ?
            WHERE antipattern_id = ?
            """,
            (
                updated.domain,
                updated.category,
                updated.title,
                json.dumps(updated.failure_tags),
                updated.avoidance_rule,
                antipattern_id,
            ),
        )
        await self.conn.commit()
        return updated

    async def delete_antipattern(self, antipattern_id: str) -> bool:
        """Remove a known anti-pattern rule by ID."""
        cur = await self.conn.execute(
            "DELETE FROM antipatterns WHERE antipattern_id = ?", (antipattern_id,)
        )
        await self.conn.commit()
        return cur.rowcount > 0


def _row_to_task_node(row: dict[str, Any]) -> TaskNode:
    return TaskNode(
        node_id=row["node_id"],
        task_run_id=row["task_run_id"],
        title=row["title"],
        category=row["category"],
        description=row["description"],
        depends_on=json.loads(row["depends_on_json"]),
        expected_artifacts=json.loads(row["expected_artifacts_json"]),
        acceptance_criteria=json.loads(row["acceptance_criteria_json"]),
        assigned_instance_id=row["assigned_instance_id"],
        assigned_group_id=row["assigned_group_id"],
        status=row["status"],
        reassignment_count=row["reassignment_count"],
        max_tokens=row["max_tokens"],
        timeout_s=row["timeout_s"],
    )


def _row_to_blueprint(row: dict[str, Any]) -> AgentBlueprint:
    return AgentBlueprint(
        blueprint_id=row["blueprint_id"],
        name=row["name"],
        chosen_name=row["chosen_name"],
        identity_statement=row["identity_statement"],
        version=row["version"],
        parent_blueprint_id=row["parent_blueprint_id"],
        category=row["category"],
        tags=json.loads(row["tags_json"]),
        domains=json.loads(row["domains_json"]),
        system_prompt=row["system_prompt"],
        operating_rules=json.loads(row["operating_rules_json"]),
        allowed_tools=json.loads(row["allowed_tools_json"]),
        model_tier=row["model_tier"],
        temperature=row["temperature"],
        lifecycle_state=row["lifecycle_state"],
        pinned=bool(row["pinned"]),
        runs_count=row["runs_count"],
        accept_count=row["accept_count"],
        reject_count=row["reject_count"],
        ema_score=row["ema_score"],
        bayesian_rating=row["bayesian_rating"],
        calibration_score=row["calibration_score"],
        avg_token_cost=row["avg_token_cost"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_cognitive_state(row: dict[str, Any]) -> CognitiveState:
    return CognitiveState(
        instance_id=row["instance_id"],
        chosen_name=row["chosen_name"],
        current_phase=row["current_phase"],
        working_beliefs=json.loads(row["working_beliefs_json"]),
        epistemic_confidence=row["epistemic_confidence"],
        role_fit_score=row["role_fit_score"],
        cognitive_load=row["cognitive_load"],
        drift_count=row["drift_count"],
        identified_gaps=json.loads(row["identified_gaps_json"]),
        active_neuro_signal=NeuroControlSignal.model_validate_json(
            row["active_neuro_signal_json"] or "{}"
        ),
        updated_at=row["updated_at"],
    )


def _row_to_proposal(row: dict[str, Any]) -> ChangeProposal:
    return ChangeProposal(
        proposal_id=row["proposal_id"],
        task_run_id=row["task_run_id"],
        task_node_id=row["task_node_id"],
        author_agent_id=row["author_agent_id"],
        target_scope=row["target_scope"],
        base_revision=row["base_revision"],
        summary=row["summary"],
        files_changed=[FileDelta.model_validate(d) for d in json.loads(row["files_changed_json"])],
        verification_claims=json.loads(row["verification_claims_json"]),
        patch_text=row["patch_text"],
        status=row["status"],
        reviewer_notes=row["reviewer_notes"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_recipe(row: dict[str, Any]) -> MicroTaskRecipe:
    return MicroTaskRecipe(
        recipe_id=row["recipe_id"],
        domain=row["domain"],
        category=row["category"],
        title=row["title"],
        trigger_pattern=row["trigger_pattern"],
        recommended_blueprint_tags=json.loads(row["recommended_tags_json"]),
        steps=json.loads(row["steps_json"]),
        pitfalls_to_avoid=json.loads(row["pitfalls_json"]),
        verification_checks=json.loads(row["checks_json"]),
        success_count=row["success_count"],
        failure_count=row["failure_count"],
        confidence=row["confidence"],
        last_used_at=row["last_used_at"],
    )


def _row_to_simulation(row: dict[str, Any]) -> SimulationRecord:
    return SimulationRecord(
        sim_id=row["sim_id"],
        title=row["title"],
        prompt=row["prompt"],
        biome=row["biome"],
        scale=row["scale"],
        simulation_mode=row["simulation_mode"],
        status=row["status"],
        current_tick=row["current_tick"],
        workspace_path=str(row.get("workspace_path") or ""),
        environment=json.loads(row["environment_json"] or "{}"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_simulation_event(row: dict[str, Any]) -> SimulationEventRecord:
    return SimulationEventRecord(
        event_id=row["event_id"],
        sim_id=row["sim_id"],
        tick=row["tick"],
        event_type=row["event_type"],
        source_id=row["source_id"],
        summary=row["summary"],
        payload=json.loads(row["payload_json"] or "{}"),
        created_at=row["created_at"],
    )


def _row_to_sim_message(row: dict[str, Any]) -> SimulationMessageRecord:
    return SimulationMessageRecord(
        message_id=row["message_id"],
        sim_id=row["sim_id"],
        sim_run_id=row["sim_run_id"],
        role=row["role"],
        content=row["content"],
        assets=json.loads(row.get("assets_json") or "[]"),
        created_at=row["created_at"],
    )


def _row_to_sim_run(row: dict[str, Any]) -> SimulationRunRecord:
    return SimulationRunRecord(
        sim_run_id=row["sim_run_id"],
        sim_id=row["sim_id"],
        prompt=row["prompt"],
        status=row["status"],
        active_systems=json.loads(row["active_systems_json"] or "[]"),
        summary=row["summary"],
        steps=json.loads(row["steps_json"] or "[]"),
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )
