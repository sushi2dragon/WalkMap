"""Authenticated readback and bounded local video generation."""

import json
from uuid import UUID

from fastapi import HTTPException, Query
from fastapi.responses import FileResponse, Response


def add_inspection_routes(api, inspection, videos, directory):
    @api.get("/references")
    def references():
        path = directory / "reference-items.json"
        if not path.exists():
            return {"items": []}
        if path.stat().st_size > 32768:
            raise HTTPException(422, "Reference file exceeds 32 KiB")
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(result, dict) or not isinstance(result.get("items"), list):
                raise ValueError()
        except (ValueError, OSError):
            raise HTTPException(422, "Invalid local reference-items.json") from None
        return result

    @api.get("/sessions/{session_id}/timeline")
    def timeline(session_id: UUID, offset: int = Query(0, ge=0, le=2**53-1), limit: int = Query(500, ge=1, le=500)):
        return inspection.timeline(str(session_id), offset, limit)

    @api.get("/sessions/{session_id}/packets/{sequence}")
    def packet(session_id: UUID, sequence: int):
        if sequence < 0 or sequence > 2**53-1:
            raise HTTPException(422, "Invalid sequence")
        return inspection.packet(str(session_id), sequence)

    @api.get("/sessions/{session_id}/frames/{sequence}")
    def frame(session_id: UUID, sequence: int):
        if sequence < 0 or sequence > 2**53-1:
            raise HTTPException(422, "Invalid sequence")
        return Response(inspection.packet(str(session_id), sequence, image_bytes=True), media_type="image/jpeg")

    @api.get("/sessions/{session_id}/video")
    def video_status(session_id: UUID):
        return videos.status(str(session_id))

    @api.post("/sessions/{session_id}/video", status_code=202)
    def build_video(session_id: UUID):
        return videos.start(str(session_id))

    @api.get("/sessions/{session_id}/video/file")
    def video_file(session_id: UUID):
        if videos.status(str(session_id))["status"] != "ready":
            raise HTTPException(409, "Video is not ready")
        video, _ = videos.paths(str(session_id))
        return FileResponse(video, media_type="video/mp4", filename=f"walkmap-{session_id}.mp4")

    @api.get("/sessions/{session_id}/video/timeline")
    def video_timeline(session_id: UUID):
        if videos.status(str(session_id))["status"] != "ready":
            raise HTTPException(409, "Video is not ready")
        _, timeline = videos.paths(str(session_id))
        return FileResponse(timeline, media_type="application/json")
