"""Dense model inputs must preserve native calibrated camera geometry."""

import unittest
import numpy as np
from experiments.dense_reconstruct import camera_matrices


class DenseInputTests(unittest.TestCase):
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
