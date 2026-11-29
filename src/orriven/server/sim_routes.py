"""FastAPI router for the independent conversational Simulation Lab module."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

from orriven.server.schemas import (
    CreateSimulationRequest,
    SimAssetBatchRequest,
    SimControlRequest,
    SimFileWriteRequest,
    SimMessageRequest,
    SimPerturbRequest,
    UpdateSimulationRequest,
)
from orriven.simulation.manager import SimulationManager
from orriven.simulation.runner import SimulationRunner
from orriven.simulation.workspace import guess_mime_type, list_sim_assets, list_workspace_files


def create_sim_router(
    sim_manager: SimulationManager,
    sim_runner: SimulationRunner,
) -> APIRouter:
    """Build dedicated HTTP & SSE endpoints for standalone simulations under /api/simulations."""
    router = APIRouter(prefix="/api/simulations", tags=["simulation"])

    @router.get("/presets")
    async def list_presets() -> dict[str, Any]:
        return {"presets": sim_manager.list_presets()}

    @router.get("")
    async def list_simulations(limit: int = 50) -> list[dict[str, Any]]:
        return await sim_manager.list_simulations(limit=max(1, min(limit, 200)))

    @router.post("")
    async def create_simulation(
        req: CreateSimulationRequest | None = None,
    ) -> dict[str, Any]:
        r = req or CreateSimulationRequest(blank=True)
        return await sim_manager.create_simulation(
            title=r.title,
            prompt=r.prompt,
            preset_id=r.preset_id,
            biome=r.biome,
            scale=r.scale,
            simulation_mode=r.simulation_mode,
            ground_style=r.ground_style,
            terrain_shape=r.terrain_shape,
            view_mode=r.view_mode,
            active_systems=r.active_systems,
            laws=r.laws,
            parameters=r.parameters,
            entity_schemas=r.entity_schemas,
            observation_lens=r.observation_lens,
            spatial_scopes=r.spatial_scopes,
            active_scope=r.active_scope,
            environment_state=r.environment_state,
            environment_schema=r.environment_schema,
            asset_catalog=r.asset_catalog,
            elevation_grid=r.elevation_grid,
            surface_grid=r.surface_grid,
            terrain_palette=r.terrain_palette,
            width=r.width,
            depth=r.depth,
            dimensions_label=r.dimensions_label,
            default_actor_kind=r.default_actor_kind,
            seed_entities=r.seed_entities,
            blank=r.blank,
        )

    @router.post("/import")
    async def import_simulation(request: Request) -> dict[str, Any]:
        """Import a portable `.orrsim.zip` or `.orrsim.json` simulation bundle."""
        ctype = str(request.headers.get("content-type") or "").lower()
        raw_bytes = b""
        if "multipart/form-data" in ctype:
            form = await request.form()
            up = form.get("file")
            if up is None or not hasattr(up, "read"):
                raise HTTPException(status_code=400, detail="Missing 'file' upload in form.")
            raw_bytes = await up.read()  # type: ignore[union-attr]
        elif "application/json" in ctype:
            body = await request.json()
            if isinstance(body, dict) and isinstance(body.get("zip_base64"), str):
                b64 = body["zip_base64"]
                if "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                raw_bytes = base64.b64decode(b64)
            elif isinstance(body, dict) and isinstance(body.get("bundle"), dict):
                raw_bytes = json.dumps(body["bundle"]).encode("utf-8")
            elif isinstance(body, dict) and "simulation" in body:
                raw_bytes = json.dumps(body).encode("utf-8")
            else:
                raise HTTPException(status_code=400, detail="Invalid simulation bundle JSON.")
        else:
            raw_bytes = await request.body()

        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Empty simulation import payload.")
        try:
            return await sim_manager.import_simulation_bundle(raw_bytes)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/{sim_id}")
    async def get_simulation(sim_id: str) -> dict[str, Any]:
        detail = await sim_manager.get_simulation_detail(sim_id)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        return detail

    @router.patch("/{sim_id}")
    async def update_simulation(sim_id: str, req: UpdateSimulationRequest) -> dict[str, Any]:
        detail = await sim_manager.update_simulation_meta(sim_id, title=req.title)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        return detail

    @router.delete("/{sim_id}")
    async def delete_simulation(sim_id: str) -> dict[str, Any]:
        await sim_runner.cancel_run(sim_id)
        deleted = await sim_manager.delete_simulation(sim_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        return {"status": "deleted", "sim_id": sim_id}

    @router.get("/{sim_id}/export")
    async def export_simulation(
        sim_id: str,
        export_format: Annotated[str, Query(alias="format")] = "zip",
    ) -> Response:
        fmt = export_format.strip().lower()
        if fmt not in ("zip", "json"):
            raise HTTPException(status_code=400, detail="Unsupported format. Use 'zip' or 'json'.")
        exported = await sim_manager.export_simulation_bundle(sim_id, fmt=fmt)
        if exported is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        payload, media_type, filename = exported
        return Response(
            content=payload,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.post("/{sim_id}/assets")
    async def upload_simulation_assets(
        sim_id: str, req: SimAssetBatchRequest
    ) -> dict[str, Any]:
        if not req.attachments:
            raise HTTPException(status_code=400, detail="At least one attachment is required.")
        try:
            stored = await sim_manager.ingest_assets(
                sim_id, [a.model_dump() for a in req.attachments]
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if stored is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        sim_dir = sim_manager.get_sim_dir(sim_id)
        return {
            "uploaded": stored,
            "assets": [a.model_dump(mode="json") for a in list_sim_assets(sim_dir, sim_id)],
            "files": list_workspace_files(sim_dir, sim_id),
        }

    @router.get("/{sim_id}/assets/{asset_path:path}")
    async def get_simulation_asset(sim_id: str, asset_path: str) -> FileResponse:
        try:
            target = await sim_manager.resolve_asset_file(sim_id, asset_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if target is None:
            raise HTTPException(status_code=404, detail="Simulation asset not found.")
        return FileResponse(path=target, media_type=guess_mime_type(target), filename=target.name)

    @router.get("/{sim_id}/files")
    async def list_simulation_files(sim_id: str) -> dict[str, Any]:
        detail = await sim_manager.get_simulation_detail(sim_id)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        return {
            "workspace_path": detail["simulation"].get("workspace_path") or "",
            "files": detail["files"],
            "assets": detail["assets"],
        }

    @router.get("/{sim_id}/files/{file_path:path}", response_model=None)
    async def get_simulation_file(
        sim_id: str, file_path: str, download: bool = False
    ) -> dict[str, Any] | FileResponse:
        try:
            if download:
                raw_target = await sim_manager.resolve_workspace_file(sim_id, file_path)
                if raw_target is None:
                    raise HTTPException(status_code=404, detail="Simulation file not found.")
                return FileResponse(
                    path=raw_target,
                    media_type=guess_mime_type(raw_target),
                    filename=raw_target.name,
                )
            info = await sim_manager.read_workspace_text(sim_id, file_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if info is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        return info

    @router.put("/{sim_id}/files/{file_path:path}")
    async def put_simulation_file(
        sim_id: str, file_path: str, req: SimFileWriteRequest
    ) -> dict[str, Any]:
        try:
            updated = await sim_manager.write_workspace_text(sim_id, file_path, req.content)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        return updated

    @router.post("/{sim_id}/message")
    async def send_simulation_message(
        sim_id: str, req: SimMessageRequest
    ) -> dict[str, Any]:
        if not req.content.strip() and not req.attachments:
            raise HTTPException(status_code=400, detail="Message content or attachment is required.")
        try:
            return await sim_runner.process_message(
                sim_id,
                req.content,
                attachments=[a.model_dump() for a in req.attachments] if req.attachments else None,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/{sim_id}/message/stream")
    async def stream_simulation_message(
        sim_id: str, req: SimMessageRequest
    ) -> StreamingResponse:
        if not req.content.strip() and not req.attachments:
            raise HTTPException(status_code=400, detail="Message content or attachment is required.")
        detail = await sim_manager.get_simulation_detail(sim_id)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")

        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        attach_payload = [a.model_dump() for a in req.attachments] if req.attachments else None

        async def _emit(evt: dict[str, Any]) -> None:
            await queue.put(evt)

        async def _worker() -> None:
            try:
                await sim_runner.process_message(
                    sim_id,
                    req.content,
                    attachments=attach_payload,
                    emit=_emit,
                )
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                await queue.put({"type": "error", "detail": str(exc)})
            finally:
                await queue.put(None)

        task = asyncio.create_task(_worker())

        async def _event_gen() -> AsyncIterator[str]:
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield f"data: {json.dumps(item)}\n\n"
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/{sim_id}/cancel")
    async def cancel_simulation_run(sim_id: str) -> dict[str, Any]:
        cancelled = await sim_runner.cancel_run(sim_id)
        return {"status": "cancelled" if cancelled else "idle", "sim_id": sim_id}

    @router.post("/{sim_id}/control")
    async def control_simulation(sim_id: str, req: SimControlRequest) -> dict[str, Any]:
        try:
            res = await sim_manager.control_simulation(
                sim_id,
                action=req.action,
                payload=req.model_dump(exclude={"action"}, exclude_none=True),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if res is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        return res

    @router.post("/{sim_id}/perturb")
    async def perturb_simulation(sim_id: str, req: SimPerturbRequest) -> dict[str, Any]:
        if not req.summary.strip():
            raise HTTPException(status_code=400, detail="Perturbation summary is required.")
        res = await sim_manager.perturb_simulation(
            sim_id,
            summary=req.summary.strip(),
            zone=req.zone,
            details=req.details,
            structures=req.structures,
            remove_ids=req.remove_ids,
            metrics=req.metrics,
        )
        if res is None:
            raise HTTPException(status_code=404, detail=f"Simulation not found: {sim_id}")
        return res

    return router
