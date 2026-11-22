"""Synthetic checks for calibrated image-only triangulation."""

import importlib.util
import json
import math
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

AVAILABLE = all(importlib.util.find_spec(name) for name in ("cv2", "numpy", "scipy"))
if AVAILABLE:
    import numpy as np

    from experiments.known_pose_stereo import camera_model, read_sample, solve_pair, fit_track


@unittest.skipUnless(AVAILABLE, "Install experiment dependencies for video geometry tests")
class VideoGeometryTests(unittest.TestCase):
    def test_multiview_fit_checks_the_third_observation(self):
        frames = []
        for x, y in ((0, 0), (.12, 0), (.04, .10)):
            frame = camera_model([x, y, 0, 0, 0, 0, 1], [400, 400, 320, 240])
            frame["xy"] = np.array([[320 + 400 * (.1 - x) / 2, 240 - 400 * (.05 - y) / 2]])
            frame["rgb"] = np.zeros((480, 640, 3), dtype=np.uint8)
            frames.append(frame)
        members = [(0, 0), (1, 0), (2, 0)]
        result = fit_track(frames, members)
        self.assertIsNotNone(result)
        np.testing.assert_allclose(result[0], [.1, .05, -2], atol=1e-9)
        frames[2]["xy"] += [0, 30]
        self.assertIsNone(fit_track(frames, members))

    def test_nonidentity_pose_triangulates_known_point_and_rejects_mismatch(self):
        theta = math.radians(12)
        center = (.1, .2, .3)
        a = camera_model([*center, 0, math.sin(theta / 2), 0, math.cos(theta / 2)], [550, 550, 320, 240])
        b = camera_model([.27, .21, .3, 0, 0, 0, 1], [550, 550, 320, 240])
        x, y, z = (.2, .25, -2.)
        depth = -(math.sin(theta) * (x - .1) + math.cos(theta) * (z - .3))
        horizontal = math.cos(theta) * (x - .1) - math.sin(theta) * (z - .3)
        a["xy"] = np.array([[320 + 550 * horizontal / depth, 240 - 550 * (y - .2) / depth]])
        b["xy"] = np.array([[320 + 550 * (x - .27) / 2.3, 240 - 550 * (y - .21) / 2.3]])
        points, accepted, _ = solve_pair(a, b, [(0, 0)])
        self.assertTrue(accepted[0])
        np.testing.assert_allclose(points[0], [x, y, z], atol=1e-9)
        b["xy"] += [0, 35.]
        self.assertFalse(solve_pair(a, b, [(0, 0)])[1][0])

    def test_small_parallax_rejects_geometrically_perfect_match(self):
        intrinsics = [500, 500, 320, 240]
        a = camera_model([0, 0, 0, 0, 0, 0, 1], intrinsics)
        b = camera_model([.005, 0, 0, 0, 0, 0, 1], intrinsics)
        a["xy"] = np.array([[320., 240.]])
        b["xy"] = np.array([[318.75, 240.]])
        points, accepted, gates = solve_pair(a, b, [(0, 0)])
        np.testing.assert_allclose(points[0], [0, 0, -2.], atol=1e-9)
        self.assertEqual(gates["reprojection_ok"], 1)
        self.assertFalse(accepted[0])

    def test_database_read_excludes_depth_and_sparse_points(self):
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "capture.sqlite3"
            with closing(sqlite3.connect(db_path)) as writer, writer:
                writer.executescript("""
                    CREATE TABLE sessions(id TEXT, finished INTEGER);
                    INSERT INTO sessions VALUES ('fixture', 1);
                    CREATE TABLE camera_frames(session_id TEXT, sequence INTEGER);
                    CREATE TABLE packets(session_id TEXT, sequence INTEGER, timestamp_ns INTEGER, body BLOB);
                """)
                for i in range(3):
                    writer.execute("INSERT INTO camera_frames VALUES ('fixture',?)", (i,))
                    payload = json.dumps({"tracking": "TRACKING", "coordinate_system": "anchor_y_up",
                                          "pose": [0, 0, 0, 0, 0, 0, 1], "camera_frame": {"width": 640},
                                          "frame_timestamp_ns": i + 10, "points": [[19, 25, 900, 1]],
                                          "source": "arcore_depth", "depth_timestamp_ns": i + 20}).encode()
                    writer.execute("INSERT INTO packets VALUES ('fixture',?,?,?)", (i, i + 30, payload))
            count, packets = read_sample(db_path, "fixture", 3)
            self.assertEqual(count, 3)
            self.assertEqual([p["sequence"] for p in packets], [0, 1, 2])
            self.assertTrue(all("points" not in p and "depth_timestamp_ns" not in p and "source" not in p
                                for p in packets))


if __name__ == "__main__":
    unittest.main()
