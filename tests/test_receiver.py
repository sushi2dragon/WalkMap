"""Exercise the same authenticated routes Android and the dashboard use."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from fastapi.testclient import TestClient

from server.app import create_app
from server.protocol import MAX_BODY

TOKEN = "local-test-token-for-receiver"
AUTH = {"Authorization": "Bearer " + TOKEN}


def wifi(levels, start=1):
    return [
        {"bssid_hash": f"{index:064x}", "rssi": level, "frequency": 2412, "age_ms": 70}
        for index, level in enumerate(levels, start=start)
    ]


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.client = TestClient(create_app(self.directory, TOKEN))
        self.addCleanup(self.client.close)
        result = self.client.post("/api/sessions", headers=AUTH, json={
            "device": {"model": "fixture", "wifi": {"status": "permission_denied"}},
        })
        self.assertEqual(result.status_code, 201, result.text)
        self.session = "/api/sessions/" + result.json()["id"]

    def get(self, suffix=""):
        return self.client.get(self.session + suffix, headers=AUTH)

    def post(self, suffix, data):
        return self.client.post(self.session + suffix, headers=AUTH, json=data)

    def ingest(self, sequence, **data):
        return self.post("/packets", {"sequence": sequence, "timestamp_ns": 1234567 + sequence, **data})

    def test_auth_and_streaming_body_limits(self):
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok", "protocol": 1})
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            self.assertEqual(self.client.get(self.session, headers=headers).status_code, 401)
            self.assertEqual(self.client.post(self.session + "/packets", headers=headers, json={}).status_code, 401)
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(TOKEN, page.text)
        self.assertIn("/dashboard.js", page.text)
        self.assertEqual(self.client.get("/dashboard.js").status_code, 200)
        url = self.session + "/packets"
        headers = {**AUTH, "Content-Type": "application/json"}
        for options in (
            {"headers": {**headers, "Content-Length": str(MAX_BODY + 1)}, "content": b"{}"},
            {"headers": headers, "content": (b" " * (1024 * 1024) for _ in range(9))},
        ):
            with self.subTest(options=tuple(options["headers"])):
                self.assertEqual(self.client.post(url, **options).status_code, 413)
        self.assertEqual(self.get().json()["packets"], 0)

    def test_contiguous_retries_durable_across_restart_and_finish(self):
        self.assertEqual(self.ingest(1).status_code, 409)
        packet = {"sequence": 0, "timestamp_ns": 1234567, "wifi": wifi([-45, -50, -60])}
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: self.post("/packets", packet), range(2)))
        self.assertEqual([response.status_code for response in responses], [200, 200])
        self.assertEqual(sorted(response.json()["duplicate"] for response in responses), [False, True])
        self.assertEqual(self.ingest(0, wifi=wifi([-46, -50, -60])).status_code, 409)
        self.assertEqual(self.client.post(self.session + "/finish", headers=AUTH).status_code, 200)
        with TestClient(create_app(self.directory, TOKEN)) as restarted:
            self.assertTrue(restarted.post(self.session + "/packets", headers=AUTH, json=packet).json()["duplicate"])
            self.assertEqual(restarted.post(self.session + "/packets", headers=AUTH,
                                            json={"sequence": 1, "timestamp_ns": 1234568}).status_code, 409)
            summary = restarted.get(self.session, headers=AUTH).json()
            self.assertTrue(summary["finished"])
            self.assertEqual(summary["packets"], 1)
            self.assertEqual(summary["wifi_observations"], 3)
            self.assertEqual(summary["device"]["wifi"]["status"], "permission_denied")

    def test_radio_only_never_produces_geometry(self):
        response = self.ingest(0, wifi=wifi([-45, -50, -55]), sensors=[
            {"type": "accelerometer", "timestamp_ns": 123, "values": [0, 9.81, 0]},
        ])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.ingest(1, tracking="TRACKING", points=[[1, 2, 3, 1]]).status_code, 422)
        self.assertEqual(self.ingest(1, frame_timestamp_ns=100).status_code, 422)
        self.assertEqual(self.ingest(1, coordinate_system="anchor_y_up").status_code, 422)
        self.assertEqual(self.ingest(1, timestamp_ns=2**53).status_code, 422)
        self.assertEqual(self.ingest(1, source="arcore_sparse", points=[[1, 2, 3, 1.1]]).status_code, 422)
        self.assertEqual(self.ingest(1, wifi=[{"bssid_hash": "00:11:22:33:44:55",
                                              "rssi": -40, "frequency": 2400}]).status_code, 422)
        self.assertEqual(self.get().json()["geometry"], "no_geometric_observations")
        self.assertEqual(self.get().json()["sensor_samples"], 1)
        self.assertEqual(self.get("/points").json()["points"], [])
        self.assertEqual(self.get("/radio").json()["observations"][0]["wifi"], wifi([-45, -50, -55]))
        for format in ("ply", "obj", "svg"):
            self.assertEqual(self.get("/export?format=" + format).status_code, 409)

    def test_tracked_world_points_fuse_and_parse_in_all_exports(self):
        paused = self.ingest(0, source="arcore_depth", tracking="PAUSED", points=[[99, 99, 99, 1]])
        self.assertEqual(paused.status_code, 200, paused.text)
        visual = self.ingest(1, source="arcore_depth", tracking="TRACKING", pose=[0, 0, 0, 0, 0, 0, 1],
                             frame_timestamp_ns=7_000_999, depth_timestamp_ns=7_000_999,
                             coordinate_system="anchor_y_up",
                             points=[[.01, .02, .03, .5], [.03, .02, .03, .9], [.07, .02, .03, 1]])
        self.assertEqual(visual.status_code, 200, visual.text)
        summary = self.get().json()
        self.assertEqual(summary["visual_packets"], 2)
        self.assertEqual(summary["measured_points"], 3)
        self.assertEqual(summary["fused_points"], 2)
        points = self.get("/points?limit=1").json()
        self.assertTrue(points["truncated"])
        self.assertEqual(points["points"], [[.02, .02, .03, .7]])
        ply = self.get("/export?format=ply")
        self.assertEqual(ply.status_code, 200, ply.text)
        self.assertIn("element vertex 2\n", ply.text)
        self.assertEqual([list(map(float, line.split())) for line in ply.text.split("end_header\n")[1].splitlines()],
                         [[.02, .02, .03, .7], [.07, .02, .03, 1]])
        obj = self.get("/export?format=obj")
        vertices = 0
        faces = 0
        for line in obj.text.splitlines():
            if line.startswith("v "):
                self.assertEqual(len([float(value) for value in line.split()[1:]]), 3)
                vertices += 1
            if line.startswith("f "):
                indices = [int(value) for value in line.split()[1:]]
                self.assertEqual(len(set(indices)), 4)
                self.assertTrue(all(0 < index <= vertices for index in indices))
                faces += 1
        self.assertEqual((vertices, faces), (12, 10))
        svg = ElementTree.fromstring(self.get("/export?format=svg").text)
        self.assertEqual(len(svg.findall(".//{http://www.w3.org/2000/svg}circle")), 2)

    def test_same_session_reference_matching_reports_signal_uncertainty(self):
        self.assertEqual(self.ingest(0, wifi=wifi([-45, -55, -60])).status_code, 200)
        self.assertEqual(self.ingest(1, wifi=wifi([-70, -80, -90])).status_code, 200)
        self.assertEqual(self.ingest(2, wifi=wifi([-47, -54, -63])).status_code, 200)
        self.assertEqual(self.post("/radio/references", {"sequence": 0, "xyz": [1, 2, 3]}).status_code, 201)
        self.assertEqual(self.post("/radio/references", {"sequence": 1, "xyz": [7, 8, 9]}).status_code, 201)
        self.assertEqual(self.post("/radio/references", {"sequence": 1, "xyz": [7, 8, 10]}).status_code, 409)
        self.assertEqual(self.post("/radio/query", {"sequence": 0}).status_code, 422)
        held_out = self.post("/radio/query", {"sequence": 2})
        self.assertEqual(held_out.status_code, 200, held_out.text)
        self.assertEqual(held_out.json()["reference_sequence"], 0)
        result = self.post("/radio/query", {"wifi": wifi([-47, -54, -63])})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["reference_xyz"], [1, 2, 3])
        self.assertEqual(result.json()["reference_sequence"], 0)
        self.assertEqual(result.json()["overlap"], 3)
        self.assertEqual(result.json()["rssi_rmse_db"], 2.16)
        self.assertGreater(result.json()["next_match_margin_db"], 20)
        self.assertIsNone(result.json()["position_error_metres"])
        self.assertEqual(self.post("/radio/query", {"wifi": wifi([-45, -50], start=2)}).status_code, 422)
        self.assertEqual(self.post("/radio/query", {"wifi": wifi([-45, -50, -55], start=100)}).status_code, 422)
        self.assertEqual(self.post("/radio/query", {"wifi": wifi([-120, -122, -127])}).status_code, 422)
        stale = [{**item, "age_ms": 15001} for item in wifi([-45, -55, -60])]
        self.assertEqual(self.ingest(3, wifi=stale).status_code, 200)
        self.assertEqual(self.post("/radio/references", {"sequence": 3, "xyz": [1, 2, 3]}).status_code, 422)
        self.assertEqual(self.post("/radio/query", {"wifi": stale}).status_code, 422)
        falsely_fresh = [{**item, "timestamp_ns": 1} for item in wifi([-45, -55, -60])]
        self.assertEqual(self.ingest(4, timestamp_ns=1_000_000_000_000, wifi=falsely_fresh).status_code, 200)
        self.assertEqual(self.post("/radio/references", {"sequence": 4, "xyz": [1, 2, 3]}).status_code, 422)
        self.assertEqual(self.post("/radio/query", {"sequence": 4}).status_code, 422)
        self.assertEqual(self.ingest(5, wifi=wifi([-48, -54, -63])).status_code, 200)
        self.assertEqual(self.post("/radio/references", {"sequence": 5, "xyz": [4, 5, 6]}).status_code, 201)
        ambiguous = self.post("/radio/query", {"wifi": wifi([-47, -54, -63])})
        self.assertEqual(ambiguous.status_code, 422)
        self.assertIn("Ambiguous", ambiguous.json()["detail"])
        other = self.client.post("/api/sessions", headers=AUTH, json={"device": {}}).json()["id"]
        self.assertEqual(self.client.post(f"/api/sessions/{other}/radio/query", headers=AUTH,
                                          json={"wifi": wifi([-47, -54, -63])}).status_code, 422)
        self.assertEqual(self.get("/points").json()["points"], [])


if __name__ == "__main__":
    unittest.main()
