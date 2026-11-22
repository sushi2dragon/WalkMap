import unittest
from experiments.build_dense_bundle import gravity_constraint


class DenseBundleTests(unittest.TestCase):
    def test_gravity_guard_rejects_foreign_or_inconsistent_constraint(self):
        report = {"session": "capture", "gravity": {"status": "validated", "heldout_low_motion_frames": 20,
                  "angular_dispersion_deg": {"p95": .8}, "angle_to_anchor_y_deg": .6,
                  "anchor_up_vector": [0, 1, 0]}}
        self.assertEqual(gravity_constraint(report, "capture").tolist(), [0, 1, 0])
        with self.assertRaises(ValueError):
            gravity_constraint(report, "different")
        report["gravity"]["anchor_up_vector"] = [1, 0, 0]
        with self.assertRaises(ValueError):
            gravity_constraint(report, "capture")
        report["gravity"]["anchor_up_vector"] = [0, 1, 0]
        report["gravity"]["angular_dispersion_deg"]["p95"] = 20
        with self.assertRaises(ValueError):
            gravity_constraint(report, "capture")
