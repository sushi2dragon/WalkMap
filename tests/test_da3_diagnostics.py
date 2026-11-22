"""Test the diagnostics hook against the overwrite that can hide a poor fit."""

from types import SimpleNamespace
import unittest

import numpy as np

from experiments.da3_diagnostics import instrument_da3


def extrinsics(x_positions):
    result = np.repeat(np.eye(4)[None], len(x_positions), axis=0)
    result[:, 0, 3] = -np.array(x_positions)
    return result


class ArrayInput:
    def __init__(self, values):
        self.values = values

    def numpy(self):
        return self.values


class DA3DiagnosticsTests(unittest.TestCase):
    def test_good_and_bad_fits_preserve_base_output(self):
        supplied = extrinsics([0, 1, 2])
        aligned = extrinsics([0, 2, 4])
        options = []

        def fit(raw, reference, **kwargs):
            np.testing.assert_array_equal(reference, supplied)
            options.append(kwargs)
            return np.eye(3), np.zeros(3), 2, aligned

        class Model:
            def _align_to_input_extrinsics_intrinsics(
                self, poses, intrinsics, prediction, align_to_input_ext_scale=True, ransac_view_thresh=10,
            ):
                _, _, scale, _ = fit(prediction.extrinsics, poses.numpy(), return_aligned=True,
                                     ransac=len(poses.numpy()) >= ransac_view_thresh, random_state=42)
                prediction.extrinsics = poses.numpy()[:, :3]
                prediction.depth /= scale
                return prediction

        model = instrument_da3(Model, fit)()
        for centers, expected in (([0, 2, 4], 0), ([0, 2, 10], 3)):
            raw = extrinsics(centers)
            prediction = SimpleNamespace(extrinsics=raw.copy(), depth=np.array([6.0]))
            returned = model._align_to_input_extrinsics_intrinsics(ArrayInput(supplied), None, prediction,
                                                                   ransac_view_thresh=3)
            self.assertIs(returned, prediction)
            np.testing.assert_array_equal(returned.extrinsics, supplied[:, :3])
            np.testing.assert_array_equal(returned.depth, [3.0])
            report = model.alignment_diagnostics
            self.assertEqual(report["status"], "fit_reported")
            self.assertEqual(report["center_residual_input_metres"]["max"], expected)
            self.assertEqual(report["supplied_to_predicted_scale"], 2)
            self.assertEqual(report["depth_multiplier_applied"], .5)
            np.testing.assert_array_equal(report["pre_alignment_world_to_camera"], raw)

        self.assertEqual(options, [{"return_aligned": True, "ransac": True, "random_state": 42}] * 4)


if __name__ == "__main__":
    unittest.main()
