"""Independent Simulation lifecycle manager, local workspaces, bundles, and live controls."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import TYPE_CHECKING, Any

from orriven.core.models import new_id, utc_now
from orriven.simulation.bundle import (
    export_simulation_json,
    export_simulation_zip,
    materialize_imported_workspace,
    parse_imported_bundle,
    rewrite_imported_bundle_ids,
)
from orriven.simulation.controller import SimulationController
from orriven.simulation.models import (
    SimulationEventRecord,
    SimulationMessageRecord,
    SimulationRecord,
    SimulationRunRecord,
)
from orriven.simulation.profiles import (
    SIMULATION_PRESETS,
    extract_goal_dimensions,
    infer_simulation_profile,
)
from orriven.simulation.workspace import (
    delete_sim_workspace,
    edit_workspace_file,
    ensure_sim_workspace,
    ingest_sim_asset,
    list_sim_assets,
    list_workspace_files,
    read_workspace_file,
    resolve_sim_dir,
    safe_workspace_path,
    sync_workspace_state,
    write_workspace_file,
)

if TYPE_CHECKING:
    from orriven.db.database import Database


class SimulationManager:
    """Manages standalone persisted simulations, local code/assets workspaces, and bundles."""

    def __init__(self, db: Database, *, simulations_dir: Path | None = None) -> None:
        self.db = db
        self.simulations_dir = simulations_dir or (db.db_path.parent / "simulations")
        self._controllers: dict[str, SimulationController] = {}
        self._presets_by_id: dict[str, dict[str, Any]] = {
            p["preset_id"]: p for p in SIMULATION_PRESETS
        }

    def get_sim_dir(self, sim_id: str) -> Path:
        """Return resolved local workspace directory for `sim_id`."""
        return resolve_sim_dir(self.simulations_dir, sim_id)

    def ensure_workspace(self, sim_id: str, *, title: str = "New Simulation") -> Path:
        """Ensure the local workspace folder and starter `sim_model.py` exist on disk."""
        return ensure_sim_workspace(self.get_sim_dir(sim_id), title=title)

    def list_presets(self) -> list[dict[str, Any]]:
        """Return curated multi-domain simulation starter presets."""
        return [copy.deepcopy(p) for p in SIMULATION_PRESETS]

    def _cache_controller(self, sim_id: str, ctrl: SimulationController) -> None:
        ctrl.workspace_dir = self.get_sim_dir(sim_id)
        self._controllers[sim_id] = ctrl
        if len(self._controllers) > 24:
            oldest = next(iter(self._controllers))
            if oldest != sim_id:
                self._controllers.pop(oldest, None)

    async def resolve_controller(self, sim_id: str) -> SimulationController | None:
        """Return cached SimulationController or rehydrate it cleanly from persisted events."""
        sim_dir = self.ensure_workspace(sim_id)
        if sim_id in self._controllers:
            self._controllers[sim_id].workspace_dir = sim_dir
            return self._controllers[sim_id]
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        events = await self.db.list_simulation_events(sim_id, limit=500)
        ctrl = SimulationController()
        ctrl.workspace_dir = sim_dir
        if events:
            ctrl.rehydrate_from_events([e.model_dump(mode="json") for e in events])
        elif record.environment:
            ctrl.build_environment_event(record.environment)
        ctrl.tick = max(ctrl.tick, record.current_tick)
        self._cache_controller(sim_id, ctrl)
        return ctrl

    async def persist_emitted(
        self,
        record: SimulationRecord,
        ctrl: SimulationController,
        emitted: list[tuple[str, str, dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        """Persist emitted simulation events and update simulation snapshot & local workspace."""
        return await self._persist_emitted(record, ctrl, emitted)

    async def _persist_emitted(
        self,
        record: SimulationRecord,
        ctrl: SimulationController,
        emitted: list[tuple[str, str, dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        records_json: list[dict[str, Any]] = []
        for ev_type, ev_summary, ev_payload in emitted:
            tick_val = ev_payload.get("tick")
            sev = SimulationEventRecord(
                sim_id=record.sim_id,
                tick=int(tick_val) if isinstance(tick_val, int) else ctrl.tick,
                event_type=ev_type,
                source_id="simulation",
                summary=ev_summary,
                payload=ev_payload,
            )
            await self.db.append_simulation_event(sev)
            records_json.append(sev.model_dump(mode="json"))

        if ctrl.environment is not None:
            env_copy = copy.deepcopy(ctrl.environment)
            env_copy["view_mode"] = ctrl.view_mode
            if ctrl.draw_2d:
                env_copy["draw_2d"] = list(ctrl.draw_2d)
            if ctrl.custom_hud:
                env_copy["custom_hud"] = copy.deepcopy(ctrl.custom_hud)
            ctrl.environment = env_copy
            record.environment = env_copy
            record.biome = str(env_copy.get("biome") or record.biome)
            record.scale = str(env_copy.get("scale") or record.scale)
            record.simulation_mode = str(env_copy.get("simulation_mode") or record.simulation_mode)
        sim_dir = self.ensure_workspace(record.sim_id, title=record.title)
        if not record.workspace_path:
            record.workspace_path = str(sim_dir)
        record.current_tick = ctrl.tick
        record.updated_at = utc_now()
        await self.db.update_simulation(record)
        sync_workspace_state(
            sim_dir,
            record_dict=record.model_dump(mode="json"),
            hud_spec=ctrl.custom_hud or None,
        )
        return records_json

    async def create_simulation(
        self,
        *,
        title: str | None = None,
        prompt: str = "",
        preset_id: str | None = None,
        biome: str | None = None,
        scale: str | None = None,
        simulation_mode: str | None = None,
        ground_style: str | None = None,
        terrain_shape: str | None = None,
        view_mode: str | None = None,
        active_systems: list[str] | None = None,
        laws: list[str] | None = None,
        parameters: dict[str, float] | None = None,
        entity_schemas: dict[str, Any] | list[dict[str, Any]] | None = None,
        observation_lens: dict[str, Any] | None = None,
        spatial_scopes: dict[str, Any] | list[dict[str, Any]] | None = None,
        active_scope: str | None = None,
        environment_state: dict[str, Any] | None = None,
        environment_schema: dict[str, Any] | list[dict[str, Any]] | None = None,
        asset_catalog: dict[str, Any] | list[dict[str, Any]] | None = None,
        elevation_grid: list[list[float]] | None = None,
        surface_grid: list[list[str]] | None = None,
        terrain_palette: list[str] | None = None,
        width: float | None = None,
        depth: float | None = None,
        dimensions_label: str | None = None,
        default_actor_kind: str | None = None,
        seed_entities: bool = True,
        blank: bool = False,
    ) -> dict[str, Any]:
        """Create a conversational simulation session (blank or immediately initialized)."""
        has_world_spec = bool(
            (prompt or "").strip()
            or preset_id
            or biome
            or simulation_mode
            or active_systems
            or spatial_scopes
            or entity_schemas
        )
        if blank or not has_world_spec:
            resolved_blank_title = (title or "").strip() or "New Simulation"
            ctrl = SimulationController()
            record = SimulationRecord(
                title=resolved_blank_title,
                prompt="",
                biome="custom",
                scale="human_scale",
                simulation_mode="observational",
                status="ready",
                current_tick=0,
                environment={"view_mode": view_mode} if view_mode else {},
            )
            sim_dir = self.ensure_workspace(record.sim_id, title=resolved_blank_title)
            record.workspace_path = str(sim_dir)
            if view_mode:
                ctrl.view_mode = view_mode
            await self.db.create_simulation(record)
            self._cache_controller(record.sim_id, ctrl)
            sync_workspace_state(sim_dir, record_dict=record.model_dump(mode="json"))
            return await self.get_simulation_detail(record.sim_id)  # type: ignore[return-value]

        preset = self._presets_by_id.get(preset_id or "") if preset_id else None
        inferred = infer_simulation_profile(prompt) if prompt.strip() else {}
        dims = extract_goal_dimensions(prompt) if prompt.strip() else None

        resolved_title = (
            (title or "").strip()
            or (str(preset["title"]) if preset else "")
            or (prompt.strip()[:64] if prompt.strip() else "New Simulation")
        )
        env_args: dict[str, Any] = {
            "title": resolved_title,
            "description": prompt.strip()[:240]
            or (str(preset.get("description") or "") if preset else ""),
            "biome": (
                biome
                or (preset["biome"] if preset else inferred.get("biome", "research_lab"))
            ),
            "ground_style": ground_style
            or (preset["ground_style"] if preset else inferred.get("ground_style")),
            "terrain_shape": terrain_shape
            or (preset["terrain_shape"] if preset else inferred.get("terrain_shape")),
            "scale": scale or (preset["scale"] if preset else inferred.get("scale", "human_scale")),
            "simulation_mode": simulation_mode
            or (
                preset["simulation_mode"]
                if preset
                else inferred.get("simulation_mode", "physics")
            ),
            "view_mode": view_mode or "3d",
            "active_systems": (
                active_systems
                if active_systems is not None
                else (
                    preset.get("active_systems")
                    if preset
                    else inferred.get("active_systems")
                )
            ),
            "laws": (
                laws
                if laws is not None
                else (preset["laws"] if preset else inferred.get("laws", []))
            ),
            "default_actor_kind": default_actor_kind
            or (
                preset.get("default_actor_kind")
                if preset
                else inferred.get("default_actor_kind", "drone")
            ),
            "orriven_mode": "anchor",
            "seed_entities": seed_entities,
        }
        merged_params: dict[str, float] = {}
        if preset and isinstance(preset.get("parameters"), dict):
            merged_params.update({str(k): float(v) for k, v in preset["parameters"].items()})
        if parameters:
            merged_params.update({str(k): float(v) for k, v in parameters.items()})
        if merged_params:
            env_args["parameters"] = merged_params
        if entity_schemas is not None:
            env_args["entity_schemas"] = entity_schemas
        if observation_lens is not None:
            env_args["observation_lens"] = observation_lens
        if spatial_scopes is not None:
            env_args["spatial_scopes"] = spatial_scopes
        if active_scope is not None:
            env_args["active_scope"] = active_scope
        if environment_state is not None:
            env_args["environment_state"] = environment_state
        if environment_schema is not None:
            env_args["environment_schema"] = environment_schema
        if asset_catalog is not None:
            env_args["asset_catalog"] = asset_catalog
        if elevation_grid is not None:
            env_args["elevation_grid"] = elevation_grid
        if surface_grid is not None:
            env_args["surface_grid"] = surface_grid
        if terrain_palette is not None:
            env_args["terrain_palette"] = terrain_palette
        if width is not None and depth is not None:
            env_args["width"] = width
            env_args["depth"] = depth
            env_args["dimensions_label"] = dimensions_label or f"{width:g} × {depth:g}"
        elif dims is not None:
            env_args["width"] = dims[0]
            env_args["depth"] = dims[1]
            env_args["dimensions_label"] = dimensions_label or dims[2]

        record = SimulationRecord(
            title=resolved_title,
            prompt=prompt.strip(),
            status="ready",
        )
        sim_dir = self.ensure_workspace(record.sim_id, title=resolved_title)
        record.workspace_path = str(sim_dir)

        ctrl = SimulationController()
        ctrl.workspace_dir = sim_dir
        env_ev = ctrl.build_environment_event(
            env_args, source_id="simulation", actor_name="Simulation Engine"
        )
        step_evs = ctrl.advance_kernel(
            substeps=2, summary="Initial simulation state calibrated", auto_seed=seed_entities
        )
        record.biome = str(env_ev[2].get("biome") or "research_lab")
        record.scale = str(env_ev[2].get("scale") or "human_scale")
        record.simulation_mode = str(env_ev[2].get("simulation_mode") or "physics")
        record.current_tick = ctrl.tick
        record.environment = copy.deepcopy(ctrl.environment or {})

        await self.db.create_simulation(record)
        self._cache_controller(record.sim_id, ctrl)
        await self._persist_emitted(record, ctrl, [env_ev, *step_evs])
        return await self.get_simulation_detail(record.sim_id)  # type: ignore[return-value]

    async def list_simulations(self, limit: int = 50) -> list[dict[str, Any]]:
        """List standalone simulations sorted by most recently updated."""
        items = await self.db.list_simulations(limit=limit)
        return [s.model_dump(mode="json") for s in items]

    async def get_simulation_detail(self, sim_id: str) -> dict[str, Any] | None:
        """Return full simulation record, environment, events, messages, runs, files & assets."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        sim_dir = self.ensure_workspace(sim_id, title=record.title)
        if not record.workspace_path:
            record.workspace_path = str(sim_dir)
        events = await self.db.list_simulation_events(sim_id, limit=500)
        messages = await self.db.list_sim_messages(sim_id, limit=200)
        runs = await self.db.list_sim_runs(sim_id, limit=50)
        assets = [a.model_dump(mode="json") for a in list_sim_assets(sim_dir, sim_id)]
        files = list_workspace_files(sim_dir, sim_id)
        return {
            "simulation": record.model_dump(mode="json"),
            "events": [e.model_dump(mode="json") for e in events],
            "messages": [m.model_dump(mode="json") for m in messages],
            "runs": [r.model_dump(mode="json") for r in runs],
            "assets": assets,
            "files": files,
        }

    async def update_simulation_meta(
        self, sim_id: str, *, title: str | None = None
    ) -> dict[str, Any] | None:
        """Rename a standalone simulation."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        if title is not None and title.strip():
            record.title = title.strip()[:100]
            if isinstance(record.environment, dict):
                record.environment["title"] = record.title
        await self.db.update_simulation(record)
        return await self.get_simulation_detail(sim_id)

    async def delete_simulation(self, sim_id: str) -> bool:
        """Delete a standalone simulation, evict controller, and remove its local workspace."""
        self._controllers.pop(sim_id, None)
        deleted = await self.db.delete_simulation(sim_id)
        delete_sim_workspace(self.get_sim_dir(sim_id))
        return deleted

    async def ingest_assets(
        self, sim_id: str, uploads: list[dict[str, Any]]
    ) -> list[dict[str, Any]] | None:
        """Upload one or more PNG/3D/file assets into the simulation workspace."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        sim_dir = self.ensure_workspace(sim_id, title=record.title)
        stored = [ingest_sim_asset(sim_dir, sim_id, up).model_dump(mode="json") for up in uploads]
        return stored

    async def resolve_asset_file(self, sim_id: str, asset_rel: str) -> Path | None:
        """Resolve a persisted simulation asset path cleanly for FileResponse."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        sim_dir = self.get_sim_dir(sim_id)
        target = safe_workspace_path(sim_dir, f"assets/{asset_rel.lstrip('/')}")
        return target if target.is_file() else None

    async def resolve_workspace_file(self, sim_id: str, rel_path: str) -> Path | None:
        """Resolve any local simulation workspace file safely for download/preview."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        sim_dir = self.get_sim_dir(sim_id)
        target = safe_workspace_path(sim_dir, rel_path)
        return target if target.is_file() else None

    async def read_workspace_text(self, sim_id: str, rel_path: str) -> dict[str, Any] | None:
        """Read text contents (or binary info) for a local simulation file."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        sim_dir = self.ensure_workspace(sim_id, title=record.title)
        return read_workspace_file(sim_dir, rel_path)

    async def write_workspace_text(
        self, sim_id: str, rel_path: str, content: str
    ) -> dict[str, Any] | None:
        """Write/update a file inside the simulation's local workspace."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        sim_dir = self.ensure_workspace(sim_id, title=record.title)
        write_workspace_file(sim_dir, rel_path, content)
        return {"path": rel_path, "files": list_workspace_files(sim_dir, sim_id)}

    async def edit_workspace_text(
        self, sim_id: str, rel_path: str, *, target_text: str, replacement: str
    ) -> dict[str, Any] | None:
        """Apply a targeted replacement to a simulation workspace file."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        sim_dir = self.ensure_workspace(sim_id, title=record.title)
        edit_workspace_file(sim_dir, rel_path, target_text=target_text, replacement=replacement)
        return {"path": rel_path, "files": list_workspace_files(sim_dir, sim_id)}

    async def export_simulation_bundle(
        self, sim_id: str, *, fmt: str = "zip"
    ) -> tuple[bytes, str, str] | None:
        """Export simulation code, assets, HUD, events, and messages as `.zip` or `.json`."""
        detail = await self.get_simulation_detail(sim_id)
        if detail is None:
            return None
        sim_dir = self.get_sim_dir(sim_id)
        slug = "".join(
            ch if ch.isalnum() or ch in ("-", "_") else "-"
            for ch in str(detail["simulation"].get("title") or sim_id).lower()
        ).strip("-")[:48] or sim_id
        clean_fmt = fmt.strip().lower()
        if clean_fmt == "json":
            import json

            payload = json.dumps(export_simulation_json(detail, sim_dir), indent=2).encode("utf-8")
            return payload, "application/json", f"{slug}.orrsim.json"
        payload = export_simulation_zip(detail, sim_dir)
        return payload, "application/zip", f"{slug}.orrsim.zip"

    async def import_simulation_bundle(self, raw_bytes: bytes) -> dict[str, Any]:
        """Restore a portable `.orrsim.zip` or `.orrsim.json` bundle as a new simulation."""
        parsed = parse_imported_bundle(raw_bytes)
        src_sim = dict(parsed["simulation"])
        old_id = str(src_sim.get("sim_id") or "")
        new_sim_id = new_id("sim")
        rewritten = rewrite_imported_bundle_ids(parsed, old_sim_id=old_id, new_sim_id=new_sim_id)

        sim_dir = self.get_sim_dir(new_sim_id)
        materialize_imported_workspace(
            sim_dir,
            old_sim_id=old_id,
            new_sim_id=new_sim_id,
            workspace_files=parsed["workspace_files"],
        )
        self.ensure_workspace(sim_dir.name, title=str(rewritten["simulation"].get("title") or ""))

        sim_data = dict(rewritten["simulation"])
        sim_data["sim_id"] = new_sim_id
        sim_data["workspace_path"] = str(sim_dir)
        sim_data["created_at"] = utc_now().isoformat()
        sim_data["updated_at"] = utc_now().isoformat()
        record = SimulationRecord.model_validate(sim_data)
        await self.db.create_simulation(record)

        for raw_ev in rewritten["events"]:
            ev_copy = dict(raw_ev)
            ev_copy["event_id"] = new_id("sev")
            ev_copy["sim_id"] = new_sim_id
            await self.db.append_simulation_event(SimulationEventRecord.model_validate(ev_copy))

        run_id_map: dict[str, str] = {}
        for raw_run in rewritten["runs"]:
            r_copy = dict(raw_run)
            old_rid = str(r_copy.get("sim_run_id") or "")
            new_rid = new_id("srun")
            if old_rid:
                run_id_map[old_rid] = new_rid
            r_copy["sim_run_id"] = new_rid
            r_copy["sim_id"] = new_sim_id
            await self.db.create_sim_run(SimulationRunRecord.model_validate(r_copy))

        for raw_msg in rewritten["messages"]:
            m_copy = dict(raw_msg)
            m_copy["message_id"] = new_id("smsg")
            m_copy["sim_id"] = new_sim_id
            old_ref = m_copy.get("sim_run_id")
            if isinstance(old_ref, str) and old_ref in run_id_map:
                m_copy["sim_run_id"] = run_id_map[old_ref]
            await self.db.add_sim_message(SimulationMessageRecord.model_validate(m_copy))

        await self.resolve_controller(new_sim_id)
        return await self.get_simulation_detail(new_sim_id)  # type: ignore[return-value]

    async def control_simulation(
        self, sim_id: str, *, action: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Execute live solver, HUD, 2D draw, view_mode, or custom script action."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        ctrl = await self.resolve_controller(sim_id)
        if ctrl is None:
            return None
        if action.strip().lower() == "reset":
            base_env = copy.deepcopy(record.environment or {})
            base_env["seed_entities"] = True
            new_ctrl = SimulationController()
            new_ctrl.workspace_dir = self.get_sim_dir(sim_id)
            env_ev = new_ctrl.build_environment_event(
                base_env, source_id="simulation", actor_name="Simulation Engine"
            )
            env_ev = (env_ev[0], env_ev[1], {**env_ev[2], "reset": True})
            step_evs = new_ctrl.advance_kernel(
                substeps=2, summary="Simulation reset to tick 2", auto_seed=True
            )
            self._cache_controller(sim_id, new_ctrl)
            await self.db.clear_simulation_events(sim_id)
            emitted_records = await self._persist_emitted(record, new_ctrl, [env_ev, *step_evs])
            return {
                "status": "applied",
                "simulation": record.model_dump(mode="json"),
                "events": emitted_records,
            }

        emitted = ctrl.apply_control(action, payload)
        if action.strip().lower() == "fork":
            fork_tick = next(
                (
                    int(ep["forked_at_tick"])
                    for et, _, ep in emitted
                    if et == "simulation_environment" and isinstance(ep.get("forked_at_tick"), int)
                ),
                None,
            )
            if fork_tick is not None:
                await self.db.prune_simulation_events_after(sim_id, fork_tick)
        emitted_records = await self._persist_emitted(record, ctrl, emitted)
        return {
            "status": "applied",
            "simulation": record.model_dump(mode="json"),
            "events": emitted_records,
        }

    async def perturb_simulation(
        self,
        sim_id: str,
        *,
        summary: str,
        zone: str | None = None,
        details: str | None = None,
        structures: list[dict[str, Any]] | None = None,
        remove_ids: list[str] | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Inject a world perturbation event into a standalone simulation."""
        record = await self.db.get_simulation(sim_id)
        if record is None:
            return None
        ctrl = await self.resolve_controller(sim_id)
        if ctrl is None:
            return None
        ev_list = ctrl.apply_perturbation(
            {
                "summary": summary,
                "zone": zone or "",
                "details": details or "",
                "structures": structures or [],
                "remove_ids": remove_ids or [],
                "metrics": metrics,
            },
            source_id="director",
            actor_name="Simulation Director",
        )
        emitted_records = await self._persist_emitted(record, ctrl, ev_list)
        return {
            "status": "applied",
            "simulation": record.model_dump(mode="json"),
            "events": emitted_records,
        }
