"""Exercise same-frame projected depth evidence and held-out scale decisions."""

import hashlib
import importlib.util
import json
import math
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

AVAILABLE = all(importlib.util.find_spec(name) for name in ("numpy", "scipy"))
if AVAILABLE:
    import numpy as np

    from experiments.depth_evidence import compare_frame, evaluate, run, verify_camera


@unittest.skipUnless(AVAILABLE, "Install experiment dependencies for depth evidence")
class DepthEvidenceTests(unittest.TestCase):
    @staticmethod
    def transformed_fixture():
        shift = np.array([2, 1, -3])
        half_sqrt = math.sqrt(.5)
        pose = [*shift, 0., half_sqrt, 0., half_sqrt]
        rotation = np.array([[0., 0., -1.], [0., -1., 0.], [-1., 0., 0.]])
        extrinsics = np.column_stack((rotation, -rotation @ shift))
        intrinsics = np.array([[80., 0., 20.], [0., 80., 18.], [0., 0., 1.]])
        x, y = np.meshgrid(np.arange(6) * 3 + 8.25, np.arange(6) * 3 + 6.75)
        viewing_depth = 4.
        # A +90° ARCore yaw maps CV (x,y,z) to world (-z,-y,-x) before translation.
        world = np.column_stack((np.full(x.size, shift[0] - viewing_depth),
                                 shift[1] - (y.ravel() - 18) * viewing_depth / 80,
                                 shift[2] - (x.ravel() - 20) * viewing_depth / 80,
                                 np.full(x.size, .9)))
        return pose, extrinsics, intrinsics, x, y, world

    def test_transformed_pose_and_bilinear_depth(self):
        pose, matrix, intrinsics, x, y, points = self.transformed_fixture()
        verify_camera(np.array(pose), matrix, intrinsics)
        with self.assertRaisesRegex(ValueError, "anchor pose"):
            verify_camera(np.array(pose), np.eye(3, 4), intrinsics)
        rows, columns = np.mgrid[:48, :64]
        depth = 1 + .02 * columns + .03 * rows
        measured, inferred, counts = compare_frame(points, depth, matrix, intrinsics)
        self.assertEqual(counts["comparisons"], 36)
        np.testing.assert_allclose(measured, 4.)
        np.testing.assert_allclose(inferred, (1 + .02 * x + .03 * y).ravel(), atol=1e-10)

    def test_scale_recommended_only_when_second_frame_improves(self):
        truth = np.linspace(.8, 4.5, 40)
        training = (truth, truth * .5)
        good = evaluate(training, (truth, truth * .51))
        self.assertEqual(good["status"], "recommended")
        self.assertEqual(good["recommended_scale"], 2.)
        self.assertLess(good["heldout_after"]["median_relative_error"], .03)
        bad = evaluate(training, (truth, truth))
        self.assertEqual(bad["status"], "not_recommended")
        self.assertEqual(bad["candidate_scale"], 2.)
        self.assertIsNone(bad["recommended_scale"])
        self.assertGreater(bad["heldout_after"]["median_relative_error"],
                           bad["heldout_before"]["median_relative_error"])
        short = evaluate(training, (truth[:29], truth[:29] * .5))
        self.assertEqual(short["reason"], "insufficient_paired_samples")

    def test_read_only_same_packet_cli_keeps_original_and_writes_opt_in_copy(self):
        pose, matrix, intrinsics, _, _, points = self.transformed_fixture()
        pose = np.asarray(pose).tolist()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            database, prediction, manifest = [root / name for name in ("capture.sqlite3", "input.npz", "frames.json")]
            sequences = [6, 7, 8]
            metadata = []
            with closing(sqlite3.connect(database)) as writer, writer:
                writer.executescript("""
                    CREATE TABLE sessions(id TEXT, finished INTEGER);
                    INSERT INTO sessions VALUES ('fixture', 1);
                    CREATE TABLE packets(session_id TEXT, sequence INTEGER, body BLOB);
                """)
                for sequence in sequences:
                    frame = {"pose": pose, "frame_timestamp_ns": sequence + 20,
                             "camera_frame": {"image_timestamp_ns": sequence + 10}}
                    packet = {**frame, "points": points.tolist(), "depth_timestamp_ns": sequence + 21,
                              "source": "arcore_sparse" if sequence == 6 else "arcore_depth",
                              "tracking": "TRACKING", "coordinate_system": "anchor_y_up"}
                    writer.execute("INSERT INTO packets VALUES ('fixture',?,?)",
                                   (sequence, json.dumps(packet).encode()))
                    metadata.append({"sequence": sequence, "pose": pose, "frame_timestamp_ns": sequence + 20,
                                     "image_timestamp_ns": sequence + 10})
            manifest.write_text(json.dumps({"frames": metadata}))
            depth = np.stack([np.full((48, 64), z) for z in (9., 2., 2.04)])
            confidence = np.ones(depth.shape)
            np.savez_compressed(prediction, depth=depth, conf=confidence,
                                extrinsics=np.stack([matrix] * 3), intrinsics=np.stack([intrinsics] * 3))
            original_db, original_npz = database.read_bytes(), prediction.read_bytes()
            output = root / "calibration"
            with self.assertRaisesRegex(ValueError, "requires a sibling inference-report.json"):
                run(database, "fixture", prediction, manifest, output, True)
            self.assertFalse(output.exists())

            def digest(path):
                return hashlib.sha256(path.read_bytes()).hexdigest()

            source_hashes = {"prediction.npz": digest(prediction), "frames.json": digest(manifest)}
            (root / "inference-report.json").write_text(json.dumps({"artifact_sha256": source_hashes}))
            other_prediction = root / "other.npz"
            np.savez_compressed(other_prediction, depth=depth + .1, conf=confidence,
                                extrinsics=np.stack([matrix] * 3), intrinsics=np.stack([intrinsics] * 3))
            with self.assertRaisesRegex(ValueError, "prediction.npz digest does not match"):
                run(database, "fixture", other_prediction, manifest, output, True)
            self.assertFalse(output.exists())
            other_manifest = root / "other-frames.json"
            other_manifest.write_text(json.dumps({"frames": metadata[::-1]}))
            with self.assertRaisesRegex(ValueError, "frames.json digest does not match"):
                run(database, "fixture", prediction, other_manifest, output, True)
            self.assertFalse(output.exists())

            report = run(database, "fixture", prediction, manifest, output, True)
            self.assertEqual([frame["sequence"] for frame in report["paired_frames"]], [7, 8])
            self.assertEqual(report["calibration"]["method"], "raw_depth_scale_calibrated_inferred")
            with np.load(output / "calibrated.npz") as calibrated:
                np.testing.assert_array_equal(calibrated["conf"], confidence)
                np.testing.assert_allclose(calibrated["depth"], depth * 2.)
            self.assertEqual(report["artifact_sha256"], {
                **source_hashes, "calibrated.npz": digest(output / "calibrated.npz"),
            })
            self.assertEqual(database.read_bytes(), original_db)
            self.assertEqual(prediction.read_bytes(), original_npz)
            with self.assertRaises(FileExistsError):
                run(database, "fixture", prediction, manifest, output, True)


if __name__ == "__main__":
    unittest.main()
