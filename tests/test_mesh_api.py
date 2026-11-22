"""Textured surfaces must survive the real authenticated storage/export seam."""

import base64
import json
import shutil
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from server.app import create_app
from test_textured_mesh import packet


class MeshApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.client = TestClient(create_app(self.directory, "mesh-api-test-token"))
        self.addCleanup(self.client.close)
        self.auth = {"Authorization": "Bearer mesh-api-test-token"}
        response = self.client.post("/api/sessions", json={"device": {}}, headers=self.auth)
        self.root = "/api/sessions/" + response.json()["id"]
        self.base = self.root + "/mesh/depth"

    def capture(self, source="arcore_depth"):
        data = packet([(20, 15, 2, .9), (30, 15, 2, .9), (20, 25, 2, .9), (30, 25, 2, .9)], sequence=0)
        data.update(timestamp_ns=1000, source=source)
        data["camera_frame"]["capture_timestamp_ns"] = 999
        result = self.client.post(self.root + "/packets", json=data, headers=self.auth)
        self.assertEqual(result.status_code, 200, result.text)
        return data

    def finish(self):
        self.assertEqual(self.client.post(self.root + "/finish", headers=self.auth).status_code, 200)

    def test_authenticated_model_bundle_preserves_native_texture_and_geometry(self):
        data = self.capture()
        self.assertEqual(self.client.post(self.base, headers=self.auth).status_code, 409)
        self.finish()
        for suffix in ("", "/assets/model.zip", "/assets/mesh.json", "/assets/texture-0.jpg"):
            self.assertEqual(self.client.get(self.base + suffix).status_code, 401)
        result = self.client.post(self.base, headers=self.auth)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["status"], "ready")
        manifest = self.client.get(self.base + "/assets/mesh.json", headers=self.auth).json()
        self.assertEqual(manifest["report"]["geometry_source"], "arcore_depth")
        geometry = manifest["patches"][0]
        self.assertEqual(len(geometry["triangles"]) // 3, 2)
        self.assertEqual(set(tuple(geometry["vertices"][i:i+3]) for i in range(0, len(geometry["vertices"]), 3)),
                         set(tuple(point[:3]) for point in data["points"]))
        archive = self.client.get(self.base + "/assets/model.zip", headers=self.auth)
        self.assertEqual(archive.status_code, 200)
        with zipfile.ZipFile(BytesIO(archive.content)) as bundle:
            self.assertEqual(set(bundle.namelist()), {"mesh.json", "model.obj", "model.mtl", "texture-0.jpg"})
            self.assertEqual(bundle.read("texture-0.jpg"), base64.b64decode(data["camera_frame"]["jpeg_base64"]))
            self.assertIn(b"map_Kd texture-0.jpg", bundle.read("model.mtl"))
        # Every asset read shares a validated summary; it must not reparse the full geometry.
        with patch("server.mesh_routes.json") as manifest_json:
            manifest_json.loads.side_effect = AssertionError("manifest reparsed")
            self.assertEqual(self.client.get(self.base + "/assets/texture-0.jpg", headers=self.auth).status_code, 200)
        folder = self.directory / "mesh-cache" / (self.root.rsplit("/", 1)[1] + "-depth-v1")
        (folder / "texture-999.jpg").write_bytes(b"not declared")
        self.assertEqual(self.client.get(self.base + "/assets/texture-999.jpg", headers=self.auth).status_code, 404)
        (folder / "texture-0.jpg").unlink()
        self.assertEqual(self.client.get(self.base + "/assets/texture-0.jpg", headers=self.auth).status_code, 404)
        self.assertEqual(self.client.get(self.base, headers=self.auth).json()["status"], "not_built")
        self.assertEqual(self.client.post(self.base, headers=self.auth).status_code, 409)
        self.assertEqual(self.client.get(self.root + "/frames/0", headers=self.auth).content,
                         base64.b64decode(data["camera_frame"]["jpeg_base64"]))

    def test_no_surface_is_explicit_and_video_is_not_relabelled_as_depth(self):
        self.capture(source="arcore_sparse")
        self.finish()
        result = self.client.post(self.base, headers=self.auth)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["status"], "no_supported_surface")
        self.assertEqual(self.client.get(self.base + "/assets/model.zip", headers=self.auth).status_code, 409)
        self.assertEqual(self.client.post(self.root + "/mesh/video", headers=self.auth).status_code, 409)
        self.assertEqual(self.client.get(self.root + "/mesh/unknown", headers=self.auth).status_code, 422)

    def test_prepared_dense_assets_are_private_and_never_trigger_inference(self):
        self.capture()
        self.finish()
        endpoint = self.root + "/mesh/dense"
        with patch("server.mesh_routes.build_textured_mesh", side_effect=AssertionError("unexpected mesh build")):
            state = self.client.get(endpoint, headers=self.auth).json()
            self.assertEqual(state["status"], "not_built")
            self.assertFalse(state["can_build"])
            self.assertEqual(self.client.post(endpoint, headers=self.auth).status_code, 409)
        self.assertEqual(self.client.post(self.base, headers=self.auth).json()["status"], "ready")

        session = self.root.rsplit("/", 1)[1]
        cache = self.directory / "mesh-cache"
        folder = cache / (session + "-dense-v1")
        shutil.copytree(cache / (session + "-depth-v1"), folder)
        self.assertEqual(self.client.get(endpoint, headers=self.auth).status_code, 422)
        manifest = folder / "mesh.json"
        description = json.loads(manifest.read_text(encoding="utf-8"))
        description["report"]["geometry_source"] = "da3_inferred"
        manifest.write_text(json.dumps(description), encoding="utf-8")
        self.assertEqual(self.client.get(endpoint, headers=self.auth).json()["status"], "not_built")

        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="12"/>'
        (folder / "floorplan.svg").write_bytes(svg)
        (folder / "floorplan.json").write_text('{"status":"incomplete"}', encoding="utf-8")
        (folder / "floorplan-other.svg").write_bytes(svg)
        with zipfile.ZipFile(folder / "model.zip", "w") as bundle:
            for name in ("floorplan.svg", "floorplan.json", "model.obj"):
                bundle.write(folder / name, name)

        for path in ("", "/assets/floorplan.svg", "/assets/floorplan.json", "/assets/model.zip"):
            self.assertEqual(self.client.get(endpoint + path).status_code, 401)
        result = self.client.get(endpoint, headers=self.auth).json()
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["report"]["geometry_source"], "da3_inferred")
        self.assertEqual(self.client.post(endpoint, headers=self.auth).status_code, 409)
        preview = self.client.get(endpoint + "/assets/floorplan.svg", headers=self.auth)
        self.assertEqual(preview.headers["content-type"], "image/svg+xml")
        self.assertIn("attachment", preview.headers["content-disposition"])
        self.assertEqual(preview.content, svg)
        self.assertEqual(self.client.get(endpoint + "/assets/floorplan.json", headers=self.auth).json(),
                         {"status": "incomplete"})
        self.assertEqual(self.client.get(endpoint + "/assets/floorplan-other.svg", headers=self.auth).status_code, 404)
        self.assertEqual(self.client.get(self.base + "/assets/floorplan.svg", headers=self.auth).status_code, 404)
        archive = self.client.get(endpoint + "/assets/model.zip", headers=self.auth)
        with zipfile.ZipFile(BytesIO(archive.content)) as bundle:
            self.assertEqual(bundle.read("floorplan.svg"), svg)
        with patch("server.mesh_routes.MAX_PLAN_BYTES", 1):
            self.assertEqual(self.client.get(endpoint + "/assets/floorplan.svg", headers=self.auth).status_code, 404)

    def test_budget_failure_leaves_no_cache_or_changed_capture(self):
        self.capture()
        self.finish()
        for limit, expected in (("MAX_CACHE_BYTES", 507), ("MAX_SCAN_BYTES", 422)):
            with patch("server.mesh_routes." + limit, 1):
                self.assertEqual(self.client.post(self.base, headers=self.auth).status_code, expected)
            self.assertEqual(list((self.directory / "mesh-cache").iterdir()), [])
            self.assertEqual(self.client.get(self.root, headers=self.auth).json()["recorded_frames"], 1)
        self.assertEqual(self.client.post(self.base, headers=self.auth).json()["status"], "ready")
