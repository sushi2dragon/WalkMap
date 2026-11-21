"""Exercise the production cleanup route and downloads with visual packets."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from server.app import create_app

TOKEN = "local-cleanup-fixture-token"


def ply_points(text):
    header, data = text.split("end_header\n")
    rows = [tuple(map(float, row.split())) for row in data.splitlines()]
    assert f"element vertex {len(rows)}\n" in header
    return rows


class CleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.client = TestClient(create_app(Path(temporary.name), TOKEN), headers={
            "Authorization": "Bearer " + TOKEN,
        })
        self.addCleanup(self.client.close)
        created = self.client.post("/api/sessions", json={"device": {"model": "cleanup fixture"}})
        self.assertEqual(created.status_code, 201, created.text)
        self.path = "/api/sessions/" + created.json()["id"]

    def add_points(self, sequence, points):
        response = self.client.post(self.path + "/packets", json={
            "sequence": sequence, "timestamp_ns": 1_000_000_000 + sequence,
            "source": "arcore_depth", "tracking": "TRACKING", "points": points,
        })
        self.assertEqual(response.status_code, 200, response.text)

    def test_cleanup_keeps_exact_planar_centroids_and_preserves_raw_export(self):
        plane = [
            (-.06, .4, -.06, .8), (-.06, .4, .02, .9),
            (.02, .4, -.06, .7), (.02, .4, .02, .85),
        ]
        isolated = [(2, 2, 2, .99), (-2, 1, 3, .8)]
        weak = [(.15, .4, .04, .32), (-2, 1, 3.06, .1), (-2, 1, 2.94, .35)]
        self.add_points(0, plane + isolated + weak)
        before = self.client.get(self.path + "/export?format=ply")
        raw_obj = self.client.get(self.path + "/export?format=obj")
        self.assertEqual(set(ply_points(before.text)), set(plane + isolated + weak))

        result = self.client.get(self.path + "/cleanup")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {
            "input_points": 9, "removed_low_confidence": 3, "removed_isolated": 2, "retained_points": 4,
            "parameters": {"confidence": .4, "radius_metres": .15, "min_neighbors": 2},
        })
        preview = self.client.get(self.path + "/cleanup?include_points=true")
        self.assertEqual(preview.json()["filtered_points"], [list(point) for point in plane])
        download = self.client.get(self.path + "/export?format=cleaned_ply")
        self.assertEqual(download.status_code, 200, download.text)
        self.assertTrue(download.headers["content-disposition"].endswith('-cleaned.ply"'))
        self.assertEqual(ply_points(download.text), plane)
        self.assertEqual(self.client.get(self.path + "/export").content, before.content)
        self.assertEqual(self.client.get(self.path).json()["fused_points"], 9)
        self.assertEqual(self.client.get(self.path + "/export?format=cleaned_ply").content, download.content)
        model = self.client.get(self.path + "/export?format=cleaned_obj")
        self.assertEqual(model.status_code, 200, model.text)
        self.assertTrue(model.headers["content-disposition"].endswith('-cleaned.obj"'))
        vertices = [tuple(map(float, line.split()[1:])) for line in model.text.splitlines() if line.startswith("v ")]
        self.assertEqual(len(vertices), 32)
        self.assertTrue(all(-.1 <= x <= .05 and .4 <= y <= .45 and -.1 <= z <= .05 for x, y, z in vertices))
        self.assertEqual(self.client.get(self.path + "/export?format=obj").content, raw_obj.content)

        relaxed = self.client.get(self.path + "/export?format=cleaned_ply&confidence=.3&radius_metres=.15&min_neighbors=1")
        self.assertEqual(relaxed.status_code, 200, relaxed.text)
        self.assertIn(weak[0], ply_points(relaxed.text))
        for query in ("confidence=nan", "confidence=1.1", "radius_metres=.301", "min_neighbors=0", "min_neighbors=17"):
            self.assertEqual(self.client.get(self.path + "/cleanup?" + query).status_code, 422)

    def test_no_geometry_and_all_filtered_are_distinct(self):
        packet = self.client.post(self.path + "/packets", json={
            "sequence": 0, "timestamp_ns": 100, "source": "sensor_only",
            "sensors": [{"type": "accelerometer", "timestamp_ns": 12, "values": [0, 9.8, 0]}],
        })
        self.assertEqual(packet.status_code, 200, packet.text)
        for suffix in ("/cleanup", "/export?format=cleaned_ply"):
            rejected = self.client.get(self.path + suffix)
            self.assertEqual(rejected.status_code, 409)
            self.assertIn("No geometric observations", rejected.json()["detail"])
        self.add_points(1, [(10, 0, 0, .9)])
        summary = self.client.get(self.path + "/cleanup").json()
        self.assertEqual(summary["retained_points"], 0)
        self.assertEqual(summary["removed_isolated"], 1)
        rejected = self.client.get(self.path + "/export?format=cleaned_ply")
        self.assertEqual(rejected.status_code, 409)
        self.assertIn("retained no points", rejected.json()["detail"])

    def test_adjacent_grid_cells_do_not_substitute_for_radial_distance(self):
        self.add_points(0, [(0, 0, 0, .9), (.14, .14, 0, .9)])
        response = self.client.get(self.path + "/cleanup?radius_metres=.15&min_neighbors=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["removed_isolated"], 2)
        self.assertEqual(response.json()["retained_points"], 0)

    def test_cleanup_rejects_large_sessions_without_returning_partial_results(self):
        self.add_points(0, [(index % 250, index // 250, 0, .9) for index in range(50_000)])
        self.add_points(1, [(0, 0, 1, .9)])
        for suffix in ("/cleanup", "/export?format=cleaned_ply"):
            rejected = self.client.get(self.path + suffix)
            self.assertEqual(rejected.status_code, 422)
            self.assertIn("50,000", rejected.json()["detail"])
        self.assertEqual(self.client.get(self.path).json()["fused_points"], 50_001)


if __name__ == "__main__":
    unittest.main()
