"""Exercise bounded dense mesh and open-plan assets with known camera geometry."""

import json
import math
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

import numpy as np
from PIL import Image

from experiments.dense_surfaces import MAX_VERTICES, SOURCE, _grid_stride, build_dense_surfaces


class DenseSurfaceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        Image.new("RGB", (64, 64), "orange").save(self.directory / "native.jpg")

    def fixture(self, depth, confidence, ext=None, k=None, pose=None, native_k=None,
                other_confidence=None, repeat_pose=False):
        h, w = depth.shape
        cv_transform = np.diag([1, -1, -1])
        if ext is None:
            ext = np.column_stack((cv_transform, np.zeros(3)))
        if k is None:
            k = [[80, 0, w // 2], [0, 80, h // 2], [0, 0, 1]]
        if pose is None:
            pose = [0, 0, 0, 0, 0, 0, 1]
        if native_k is None:
            native_k = [40, 40, 32, 32]
        npz = self.directory / "prediction.npz"
        depths, confidences, extrinsics, intrinsics = [depth], [confidence], [ext], [k]
        frames = [{"sequence": 17, "jpeg_path": "native.jpg", "pose": pose, "intrinsics": native_k}]
        if other_confidence is not None:
            displacement = np.array([0 if repeat_pose else .10, 0, 0])
            other_ext = np.array(ext, dtype=float)
            other_ext[:, 3] -= other_ext[:, :3] @ displacement
            other_pose = [*(np.asarray(pose[:3]) + displacement).tolist(), *pose[3:]]
            depths.append(depth)
            confidences.append(other_confidence)
            extrinsics.append(other_ext)
            intrinsics.append(k)
            frames.append({**frames[0], "sequence": 18, "pose": other_pose})
        np.savez(npz, depth=depths, conf=confidences, extrinsics=extrinsics, intrinsics=intrinsics)
        metadata = self.directory / "frames.json"
        metadata.write_text(json.dumps({"frames": frames}))
        return npz, metadata

    def build(self, inputs, name="result", **kwargs):
        output = self.directory / name
        report = build_dense_surfaces(*inputs, output, **kwargs)
        mesh = json.loads((output / "mesh.json").read_text())
        self.assertEqual(mesh["report"], report)
        self.assertEqual(report["geometry_source"], SOURCE)
        plan = json.loads((output / "floorplan.json").read_text())
        return report, mesh["patches"], plan, output

    def test_native_uv_uses_recorded_calibration_and_keeps_anchor_world(self):
        depth = np.ones((9, 9))
        r = math.sqrt(.5)
        pose = [1.25, -.2, 3, 0, r, 0, r]
        # Camera GL +Z becomes anchor +X. Camera CV forward becomes anchor -X.
        orientation = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]])
        w2c = np.diag([1, -1, -1]) @ orientation.T
        ext = np.column_stack((w2c, -w2c @ pose[:3]))
        inputs = self.fixture(depth, depth, ext=ext, pose=pose, native_k=[160, 160, 27, 35])
        report, [patch], _, output = self.build(inputs)
        self.assertEqual((report["vertices"], report["triangles"]), (81, 128))
        self.assertEqual((output / patch["texture"]).read_bytes(), (self.directory / "native.jpg").read_bytes())
        vertices = np.reshape(patch["vertices"], (-1, 3))
        uvs = np.reshape(patch["uvs"], (-1, 2))
        np.testing.assert_allclose(vertices[:, 0], .25)
        for (_, world_y, world_z), (u, v) in zip(vertices, uvs):
            native_x = 27 - 160 * (world_z - 3)
            native_y = 35 - 160 * (world_y + .2)
            self.assertAlmostEqual(u, (native_x + .5) / 64)
            self.assertAlmostEqual(v, 1 - (native_y + .5) / 64)
        wrong = ext.copy()
        wrong[0, 3] += .1
        with self.assertRaisesRegex(ValueError, "anchor pose"):
            self.build(self.fixture(depth, depth, ext=wrong, pose=pose), "bad-pose")
        self.assertFalse((self.directory / "bad-pose").exists())

    def test_mesh_rejects_invalid_confidence_and_depth_discontinuities(self):
        depth = np.ones((12, 12))
        depth[:, 6:] = 1.16
        depth[4, 4] = np.nan
        confidence = np.ones(depth.shape)
        confidence[5, 8] = 0
        report, [patch], _, _ = self.build(self.fixture(depth, confidence))
        xyz = np.reshape(patch["vertices"], (-1, 3))
        faces = np.reshape(patch["triangles"], (-1, 3))
        self.assertTrue(np.isfinite(xyz).all())
        self.assertTrue(np.all(np.ptp(xyz[faces, 2], axis=1) <= .12))
        self.assertNotIn([2*1.16/80, 1.16/80, -1.16], xyz.tolist())
        [[source, rejected]] = [[row["low_confidence_samples"], row["rejected"]] for row in report["provenance"]]
        self.assertEqual(source, 1)
        self.assertGreater(rejected, 20)

    def test_stride_does_not_bridge_gap_between_retained_vertices(self):
        depth = np.ones((9, 9))
        depth[:, 3] = np.nan
        with patch("experiments.dense_surfaces.MAX_VERTICES", 25):
            report, [surface], _, _ = self.build(self.fixture(depth, np.ones_like(depth)))
        self.assertEqual(report["stride"], 2)
        xyz = np.reshape(surface["vertices"], (-1, 3))
        faces = np.reshape(surface["triangles"], (-1, 3))
        self.assertTrue(np.all((xyz[faces, 0] < -1/80).all(axis=1)
                               | (xyz[faces, 0] > -1/80).all(axis=1)))

    def test_plan_splits_supported_wall_and_leaves_unknown_boundaries_open(self):
        depth = np.full((81, 81), 2.0)
        confidence = np.ones(depth.shape)
        confidence[:, 30:51] = 0
        inputs = self.fixture(depth, confidence, other_confidence=confidence)
        gravity = np.array([0.0, 2.0, 0.0])
        _, patches, plan, output = self.build(inputs, anchor_up=gravity, measured_points=[[6, -1, 1]])
        np.testing.assert_allclose(gravity, [0, 2, 0])
        self.assertEqual(plan["anchor_up"], [0, 1, 0])
        self.assertEqual(plan["unobserved_boundaries"], "unknown")
        self.assertEqual((plan["floor"], plan["ceiling"]), ("unclassified", "unclassified"))
        self.assertEqual(plan["recorded_depth_reference_points"], 1)
        self.assertEqual(len(plan["segments"]), 2)
        for segment in plan["segments"]:
            a, b = segment["start_metres"], segment["end_metres"]
            self.assertGreater(a[0] * b[0], 0)
            self.assertAlmostEqual(a[1], -2)
            self.assertAlmostEqual(b[1], -2)
            self.assertEqual(segment["support_views"], 2)
        svg = (output / "floorplan.svg").read_text()
        self.assertIn("Blue dots: recorded depth reference", svg)
        tree = ElementTree.fromstring(svg)
        self.assertEqual(len(tree.findall(".//{http://www.w3.org/2000/svg}line")), 2)
        self.assertFalse(tree.findall(".//{http://www.w3.org/2000/svg}polygon"))
        _, different_up, changed, _ = self.build(inputs, "alternate", anchor_up=(0, 0, 1))
        self.assertEqual(different_up, patches)
        self.assertEqual(changed["segments"], [])

    def test_disconnected_high_low_support_does_not_form_a_wall(self):
        depth = np.full((81, 81), 2.0)
        high, low = np.zeros(depth.shape), np.zeros(depth.shape)
        high[:17] = 1
        low[-17:] = 1
        _, _, islands, _ = self.build(self.fixture(depth, high + low, other_confidence=high + low))
        self.assertEqual(islands["segments"], [])
        _, _, split_views, _ = self.build(self.fixture(depth, high, other_confidence=low), "views")
        self.assertEqual(split_views["segments"], [])

    def test_one_view_and_repeated_pose_do_not_propose_walls(self):
        depth = np.full((81, 81), 2.0)
        confidence = np.ones_like(depth)
        _, _, one, _ = self.build(self.fixture(depth, confidence))
        self.assertEqual(one["segments"], [])
        _, _, repeated, _ = self.build(
            self.fixture(depth, confidence, other_confidence=confidence, repeat_pose=True), "repeat",
        )
        self.assertEqual(repeated["segments"], [])

    def test_empty_confidence_reports_no_supported_surface_and_stride_is_bounded(self):
        depth = np.ones((5, 5))
        report, patches, plan, output = self.build(self.fixture(depth, np.zeros_like(depth)))
        self.assertEqual(report["status"], "no_supported_surface")
        self.assertEqual((patches, plan["segments"]), ([], []))
        self.assertFalse(list(output.glob("texture-*")))
        stride = _grid_stride((32, 1024, 1024))
        self.assertLessEqual(32 * (1023 // stride + 1)**2, MAX_VERTICES)

    def test_forged_array_size_refuses_before_loading(self):
        depth = np.ones((5, 5))
        npz, metadata = self.fixture(depth, depth)
        forged = BytesIO()
        np.lib.format.write_array_header_1_0(forged, {
            "descr": "<f8", "fortran_order": False, "shape": (1000000, 1000000, 1000000),
        })
        with zipfile.ZipFile(npz, "w") as archive:
            archive.writestr("depth.npy", forged.getvalue())
        with self.assertRaisesRegex(ValueError, "array byte count"):
            self.build((npz, metadata))
        self.assertFalse((self.directory / "result").exists())


if __name__ == "__main__":
    unittest.main()
