"""Dense model inputs must preserve native calibrated camera geometry."""

import unittest
import numpy as np
from experiments.dense_reconstruct import camera_matrices, select_frames, rotate_calibration, native_prediction
from types import SimpleNamespace


class DenseInputTests(unittest.TestCase):
    def test_upright_camera_preserves_pixel_projection_and_native_output(self):
        e, k = camera_matrices([1, 2, 3, 0, 0, 0, 1], [400, 500, 320, 240])
        point = np.array([1.2, 1.9, 1., 1.])
        native = k @ (e @ point)[:3]
        native = native[:2] / native[2]
        for angle in (0, 90, 180, 270):
            re, rk = rotate_calibration(e, k, 640, 480, angle)
            pixel = rk @ (re @ point)[:3]
            pixel = pixel[:2] / pixel[2]
            expected = native.copy()
            w, h = 640, 480
            for _ in range(angle // 90):
                expected = np.array([h - 1 - expected[1], expected[0]])
                w, h = h, w
            np.testing.assert_allclose(pixel, expected)
            raster = np.arange(480 * 640).reshape(480, 640)
            upright = np.rot90(raster, -angle // 90)
            prediction = SimpleNamespace(depth=upright[None], conf=upright[None],
                                         extrinsics=re[None, :3], intrinsics=rk[None])
            result = native_prediction(prediction, [angle])
            np.testing.assert_array_equal(result.depth[0], raster)
            np.testing.assert_allclose(result.extrinsics[0], e[:3])
            np.testing.assert_allclose(result.intrinsics[0], k)

    def test_reserve_evidence_frames_without_losing_endpoints(self):
        sequences = list(range(100))
        selected = select_frames(sequences, [57, 58], 6)
        self.assertEqual(len(selected), 6)
        self.assertTrue({0, 57, 58, 99}.issubset(selected))
        self.assertEqual(select_frames([1, 2, 3, 4], [], 6), [1, 2, 3, 4])

    def test_camera_axis_and_translation_match_independent_projection(self):
        # Camera turns +90 degrees about Y in the anchor frame.
        pose = [1, 2, 3, 0, np.sqrt(.5), 0, np.sqrt(.5)]
        extrinsics, intrinsics = camera_matrices(pose, [400, 500, 320, 240])
        point = np.array([-1, 2.2, 2.9, 1])
        camera = extrinsics @ point
        np.testing.assert_allclose(camera, [.1, -.2, 2, 1], atol=1e-12)
        image = intrinsics @ camera[:3]
        np.testing.assert_allclose(image[:2] / image[2], [340, 190], atol=1e-10)
        np.testing.assert_allclose(np.linalg.inv(extrinsics) @ camera, point, atol=1e-12)

    def test_invalid_pose_does_not_start_inference(self):
        for pose in ([0] * 7, [0, 0, float('nan'), 0, 0, 0, 1]):
            with self.assertRaises(ValueError):
                camera_matrices(pose, [400, 400, 320, 240])
