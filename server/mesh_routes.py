"""Bounded, local textured depth-patch reconstruction and private exports."""

import json
import re
import threading
import zipfile
from collections import OrderedDict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse

from .textured_mesh import build_textured_mesh

MAX_SCAN_BYTES = 64 * 1024 * 1024
MAX_MODEL_BYTES = 64 * 1024 * 1024
MAX_CACHE_BYTES = 512 * 1024 * 1024
MAX_PLAN_BYTES = 4 * 1024 * 1024
ASSET = re.compile(r"^(mesh\.json|model\.(obj|mtl|zip)|texture-[0-9]+\.jpg|floorplan\.(json|svg))$")
PLAN_ASSETS = {"floorplan.json", "floorplan.svg"}
MeshMethod = Literal["depth", "video", "dense"]
GEOMETRY_SOURCE = {"depth": "arcore_depth", "video": "video_multiview", "dense": "da3_inferred"}
PREPARED_REASON = {
    "video": "No video reconstruction has been prepared for this capture",
    "dense": "No dense estimated surfaces have been prepared for this capture",
}


def available_asset(path):
    limit = MAX_PLAN_BYTES if path.name in PLAN_ASSETS else MAX_MODEL_BYTES
    try:
        return not path.is_symlink() and path.is_file() and path.stat().st_size <= limit
    except FileNotFoundError:
        return False


class MeshService:
    def __init__(self, store):
        self.store = store
        self.directory = store.path.parent / "mesh-cache"
        self.directory.mkdir(exist_ok=True)
        self.lock = threading.Lock()
        self.active = None
        self.manifests = OrderedDict()
        self.manifest_lock = threading.Lock()

    def folder(self, session_id, method="depth"):
        if method not in GEOMETRY_SOURCE:
            raise HTTPException(422, "Unknown mesh method")
        return self.directory / (str(UUID(session_id)) + "-" + method + "-v1")

    def status(self, session_id, method="depth"):
        summary = self.store.detail(session_id)
        folder = self.folder(session_id, method)
        cached = self.manifest(session_id, method)
        if cached and all(available_asset(folder / name) for name in cached["assets"]):
            return {"status": "ready" if cached["patch_count"] else "no_supported_surface",
                    "method": method, "report": cached["report"]}
        if self.active == (session_id, method):
            return {"status": "building"}
        if not summary["recorded_frames"]:
            return {"status": "unavailable", "reason": "No camera images were recorded in this capture"}
        return {"status": "not_built", "finished": summary["finished"], "can_build": method == "depth",
                "reason": PREPARED_REASON.get(
                    method, "Experimental textured patches need depth and an image in the same tracked packet")}

    def manifest(self, session_id, method):
        folder = self.folder(session_id, method)
        path = folder / "mesh.json"
        if folder.is_symlink() or path.is_symlink() or not path.is_file() or not available_asset(folder / "model.zip"):
            return None
        info = path.stat()
        key = (str(path), info.st_mtime_ns, info.st_size)
        with self.manifest_lock:
            if key in self.manifests:
                self.manifests.move_to_end(key)
                return self.manifests[key]
            if info.st_size > 16 * 1024 * 1024:
                raise HTTPException(422, "Mesh manifest exceeds budget")
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                patches = data["patches"]
                textures = {patch["texture"] for patch in patches}
                expected = GEOMETRY_SOURCE[method]
                if len(patches) > 32 or data["report"]["geometry_source"] != expected or any(
                    not re.fullmatch(r"texture-[0-9]+\.jpg", name) for name in textures
                ):
                    raise ValueError()
                assets = textures | {"mesh.json", "model.obj", "model.mtl", "model.zip"}
                if method == "dense":
                    assets |= PLAN_ASSETS
                result = {"assets": assets,
                          "patch_count": len(patches), "report": data["report"]}
            except (ValueError, KeyError, TypeError):
                raise HTTPException(422, "Invalid mesh cache manifest") from None
            self.manifests[key] = result
            while len(self.manifests) > 16:
                self.manifests.popitem(last=False)
            return result

    def packets(self, session_id):
        scanned, images = 0, 0
        with self.store.connection() as db:
            rows = db.execute("""SELECT p.body FROM packets p JOIN camera_frames f
                ON p.session_id=f.session_id AND p.sequence=f.sequence
                WHERE p.session_id=? ORDER BY p.sequence""", (session_id,))
            for row in rows:
                scanned += len(row["body"])
                images += 1
                if scanned > MAX_SCAN_BYTES or images > 3000:
                    raise ValueError("Capture exceeds the mesh image scan budget (64 MiB / 3000 images)")
                packet = json.loads(row["body"])
                if packet.get("source") == "arcore_depth" and packet.get("points"):
                    yield packet

    def build(self, session_id, method="depth"):
        summary = self.store.detail(session_id)
        if method == "dense":
            raise HTTPException(409, "Dense estimated surfaces are prepared offline")
        if not summary["finished"]:
            raise HTTPException(409, "Finish capture before reconstructing")
        state = self.status(session_id, method)
        if state["status"] in ("ready", "no_supported_surface"):
            return state
        if state["status"] == "unavailable":
            raise HTTPException(409, state["reason"])
        if method != "depth":
            raise HTTPException(409, "Video reconstruction is an offline experiment for now")
        if not self.lock.acquire(blocking=False):
            raise HTTPException(409, "Another mesh build is running")
        try:
            self.active = (session_id, method)
            existing = sum(path.stat().st_size for path in self.directory.rglob("*") if path.is_file())
            if existing + MAX_MODEL_BYTES > MAX_CACHE_BYTES:
                raise HTTPException(507, "Mesh cache budget reached; original captures are preserved")
            target = self.folder(session_id, method)
            if target.exists():
                raise HTTPException(409, "Mesh cache is incomplete; move its folder aside before rebuilding")
            with TemporaryDirectory(prefix="build-", dir=self.directory) as temporary:
                output = Path(temporary) / "model"
                build_textured_mesh(self.packets(session_id), output)
                paths = list(output.iterdir())
                if sum(path.stat().st_size for path in paths) > MAX_MODEL_BYTES // 2:
                    raise ValueError("Mesh output exceeds export budget")
                with zipfile.ZipFile(output / "model.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for path in paths:
                        if not ASSET.fullmatch(path.name):
                            continue
                        archive.write(path, path.name)
                output.rename(target)
            return self.status(session_id, method)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        finally:
            self.active = None
            self.lock.release()

    def asset(self, session_id, name, method="depth"):
        if not ASSET.fullmatch(name):
            raise HTTPException(404, "Unknown mesh asset")
        self.store.detail(session_id)
        cached = self.manifest(session_id, method)
        if not cached or not cached["patch_count"]:
            raise HTTPException(409, "No supported textured surface is ready")
        if name not in cached["assets"]:
            raise HTTPException(404, "Unknown mesh asset")
        path = self.folder(session_id, method) / name
        if not available_asset(path):
            raise HTTPException(404, "Mesh asset unavailable")
        media = {".jpg": "image/jpeg", ".json": "application/json", ".zip": "application/zip",
                 ".svg": "image/svg+xml"}.get(path.suffix, "text/plain")
        return FileResponse(path, media_type=media, filename=name if path.suffix in (".zip", ".svg") else None)


def add_mesh_routes(api, store):
    meshes = MeshService(store)

    @api.get("/sessions/{session_id}/mesh/{method}")
    def status(session_id: UUID, method: MeshMethod):
        return meshes.status(str(session_id), method)

    @api.post("/sessions/{session_id}/mesh/{method}")
    def build(session_id: UUID, method: MeshMethod):
        return meshes.build(str(session_id), method)

    @api.get("/sessions/{session_id}/mesh/{method}/assets/{name}")
    def asset(session_id: UUID, method: MeshMethod, name: str):
        return meshes.asset(str(session_id), name, method)
