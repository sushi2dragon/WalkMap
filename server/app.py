"""WalkMap's local HTTP API and browser dashboard."""

import hmac
import os
import sqlite3
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.staticfiles import StaticFiles

from .cleanup import (
    DEFAULT_CONFIDENCE, DEFAULT_MIN_NEIGHBORS, DEFAULT_RADIUS_METRES, MAX_CLEANUP_POINTS,
    CleanupSettings, clean_points, cleaned_ply,
)
from .exports import projection_svg, voxel_obj
from .protocol import MAX_BODY, FingerprintQuery, Packet, Reference, SessionCreate
from .store import Store
from .inspection import Inspection
from .inspection_routes import add_inspection_routes
from .video import VideoJobs
from .mesh_routes import add_mesh_routes

STATIC = Path(__file__).with_name("static")
DEFAULT_DATA = Path(__file__).resolve().parents[1] / "data"


async def read_json(request, schema, maximum=MAX_BODY):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "Expected application/json")
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdecimal() or len(length) > 10:
            raise HTTPException(400, "Invalid Content-Length")
        if int(length) > maximum:
            raise HTTPException(413, "Request body too large")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > maximum:
            raise HTTPException(413, "Request body too large")
        body.extend(chunk)
    raw = bytes(body)
    try:
        parsed = await run_in_threadpool(schema.model_validate_json, raw)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_context=False, include_input=False)[0]
        raise HTTPException(422, first) from None
    return parsed, raw


def create_app(data_dir: Path | None = None, token: str | None = None):
    token = token if token is not None else os.environ.get("WALKMAP_TOKEN", "")
    if len(token) < 16 or not token.isascii() or any(character.isspace() or not character.isprintable() for character in token):
        raise RuntimeError("Set WALKMAP_TOKEN to at least 16 printable ASCII characters without whitespace")
    expected = ("Bearer " + token).encode()
    directory = Path(data_dir if data_dir is not None else os.environ.get("WALKMAP_DATA", DEFAULT_DATA))
    store = Store(directory)
    inspection = Inspection(store)
    videos = VideoJobs(store, inspection)
    app = FastAPI(title="WalkMap", docs_url=None, redoc_url=None, openapi_url=None)

    def authenticate(request: Request):
        actual = request.headers.get("authorization", "").encode("latin1")
        scheme, _, value = actual.partition(b" ")
        if not hmac.compare_digest(scheme.lower() + b" " + value, expected[:7].lower() + expected[7:]):
            raise HTTPException(401, "A valid Bearer token is required", headers={"WWW-Authenticate": "Bearer"})

    api = APIRouter(prefix="/api", dependencies=[Depends(authenticate)])
    add_mesh_routes(api, store)

    @app.middleware("http")
    async def private_response(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' blob:; media-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(sqlite3.OperationalError)
    def database_error(_request, exc):
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
            return JSONResponse({"detail": "Local capture storage is full"}, status_code=507)
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
            return JSONResponse({"detail": "Local capture storage is busy"}, status_code=503)
        raise exc

    @app.get("/")
    def dashboard():
        return FileResponse(STATIC / "index.html")

    @app.get("/dashboard.js")
    def script():
        return FileResponse(STATIC / "dashboard.js", media_type="text/javascript")

    @app.get("/dashboard.css")
    def stylesheet():
        return FileResponse(STATIC / "dashboard.css", media_type="text/css")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "protocol": 1}

    @api.post("/sessions", status_code=201)
    async def create(request: Request):
        session, _ = await read_json(request, SessionCreate, 32768)
        return {"id": await run_in_threadpool(store.create, session.device)}

    @api.get("/sessions")
    def list_sessions():
        return {"sessions": store.sessions()}

    @api.get("/sessions/{session_id}")
    def session_detail(session_id: UUID):
        return store.detail(str(session_id))

    @api.post("/sessions/{session_id}/packets")
    async def ingest(session_id: UUID, request: Request):
        packet, raw = await read_json(request, Packet)
        duplicate = await run_in_threadpool(store.accept, str(session_id), packet, raw)
        return {"accepted": True, "sequence": packet.sequence, "duplicate": duplicate}

    @api.post("/sessions/{session_id}/finish")
    def finish(session_id: UUID):
        store.finish(str(session_id))
        return {"finished": True}

    @api.get("/sessions/{session_id}/points")
    def points(session_id: UUID, limit: int = Query(10000, ge=1, le=50000)):
        rows, measured = store.points(str(session_id), limit + 1)
        return {"points": rows[:limit], "truncated": len(rows) > limit, "measured_points": measured}

    @api.get("/sessions/{session_id}/radio")
    def radio(session_id: UUID, offset: int = Query(0, ge=0, le=2**53 - 1), limit: int = Query(10, ge=1, le=50)):
        return store.radio_observations(str(session_id), offset, limit)

    @api.post("/sessions/{session_id}/radio/references", status_code=201)
    async def radio_reference(session_id: UUID, request: Request):
        reference, _ = await read_json(request, Reference, 4096)
        await run_in_threadpool(store.add_reference, str(session_id), reference)
        return {"reference_sequence": reference.sequence, "reference_xyz": reference.xyz}

    @api.post("/sessions/{session_id}/radio/query")
    async def radio_query(session_id: UUID, request: Request):
        query, _ = await read_json(request, FingerprintQuery, 256 * 1024)
        return await run_in_threadpool(store.locate, str(session_id), query)

    def cleanup_settings(
        confidence: float = Query(DEFAULT_CONFIDENCE, ge=0, le=1),
        radius_metres: float = Query(DEFAULT_RADIUS_METRES, ge=0.05, le=0.30),
        min_neighbors: int = Query(DEFAULT_MIN_NEIGHBORS, ge=1, le=16),
    ):
        return CleanupSettings(confidence, radius_metres, min_neighbors)

    def cleanup_snapshot(session_id, settings):
        rows, _ = store.points(session_id, MAX_CLEANUP_POINTS + 1, include_cells=True)
        if not rows:
            raise HTTPException(409, "No geometric observations to clean")
        if len(rows) > MAX_CLEANUP_POINTS:
            raise HTTPException(422, "Cleanup is limited to 50,000 fused points")
        return clean_points(rows, settings)

    @api.get("/sessions/{session_id}/cleanup")
    def cleanup(
        session_id: UUID,
        include_points: bool = False,
        settings: CleanupSettings = Depends(cleanup_settings),
    ):
        retained, counts = cleanup_snapshot(str(session_id), settings)
        result = {**counts, "parameters": asdict(settings)}
        if include_points:
            result["filtered_points"] = [point[:4] for point in retained]
        return result

    @api.get("/sessions/{session_id}/export")
    def export(
        session_id: UUID,
        format: str = Query("ply", pattern="^(ply|obj|svg|cleaned_ply|cleaned_obj)$"),
        settings: CleanupSettings = Depends(cleanup_settings),
    ):
        key = str(session_id)
        if format in ("cleaned_ply", "cleaned_obj"):
            retained, _ = cleanup_snapshot(key, settings)
            if not retained:
                raise HTTPException(409, "Cleanup retained no points with these parameters")
            extension = format.removeprefix("cleaned_")
            headers = {"Content-Disposition": f'attachment; filename="walkmap-{key}-cleaned.{extension}"'}
            data = cleaned_ply(retained) if extension == "ply" else voxel_obj([point[4:] for point in retained])
            return StreamingResponse(data, media_type="application/octet-stream", headers=headers)
        summary = store.detail(key)
        if not summary["fused_points"]:
            raise HTTPException(409, "No geometric observations to export")
        headers = {"Content-Disposition": f'attachment; filename="walkmap-{key}.{format}"'}
        if format == "ply":
            return StreamingResponse(store.ply(key), media_type="application/octet-stream", headers=headers)
        if format == "obj":
            cells = store.voxel_cells(key, 50001)
            if len(cells) > 50000:
                raise HTTPException(422, "Coarse OBJ export is limited to 50,000 occupied cells")
            return StreamingResponse(voxel_obj(cells), media_type="application/octet-stream", headers=headers)
        visual, _ = store.points(key, 50001)
        if len(visual) > 50000:
            raise HTTPException(422, "Exploratory SVG export is limited to 50,000 occupied cells")
        return Response(projection_svg(visual), media_type="image/svg+xml", headers=headers)

    add_inspection_routes(api, inspection, videos, directory)
    app.include_router(api)
    if (STATIC / "viewer").is_dir():
        app.mount("/viewer", StaticFiles(directory=STATIC / "viewer"), name="viewer-assets")
    return app
