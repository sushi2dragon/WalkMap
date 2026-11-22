"""Exercise timed gyro/pose calibration and explicit abstention."""

import importlib.util
import unittest

AVAILABLE = all(importlib.util.find_spec(name) for name in ("numpy", "scipy"))
if AVAILABLE:
    import numpy as np
    from scipy.spatial.transform import Rotation

    from experiments.imu_alignment import fit_alignment, gravity_constraint


@unittest.skipUnless(AVAILABLE, "Install experiment dependencies for IMU checks")
class ImuAlignmentTests(unittest.TestCase):
    @staticmethod
    def fixture():
        gyro_times = np.arange(0., 42., .01)
        image_times = np.arange(1., 41., .23)

        def native_pose(time):
            return Rotation.from_euler("xyz", np.column_stack((
                .55 * np.sin(.9 * time), .48 * np.cos(1.3 * time), .4 * np.sin(.57 * time))))

        epsilon = 1e-4
        angular_velocity = (native_pose(gyro_times - epsilon).inv() *
                            native_pose(gyro_times + epsilon)).as_rotvec() / (2 * epsilon)
        sensor_to_camera = Rotation.from_euler("xyz", [12, -8, 86], degrees=True)
        camera = native_pose(image_times) * sensor_to_camera.inv()
        return gyro_times, angular_velocity, image_times, camera, sensor_to_camera

    def test_recovers_axis_rotation_and_training_offset_on_heldout_motion(self):
        t, gyro, image_times, camera, expected = self.fixture()
        capture = image_times + .085
        fit = fit_alignment(t, gyro, camera, capture, capture)
        self.assertEqual(fit["status"], "validated")
        self.assertEqual(fit["offset_add_to_camera_timestamp_ms"], -85)
        actual = Rotation.from_matrix(fit["R_sensor_to_camera"])
        self.assertLess(np.degrees((actual.inv() * expected).magnitude()), .15)
        self.assertGreater(fit["heldout_segments"], 35)
        self.assertLess(fit["heldout_residual_deg"]["p95"], .08)

    def test_abstains_on_bad_clock_or_insufficient_motion(self):
        t, gyro, image_times, camera, _ = self.fixture()
        self.assertEqual(fit_alignment(t, gyro, camera, image_times + 10_000, image_times)["status"],
                         "clock_outside_gyro_range")
        clock = image_times.copy()
        clock[13] = clock[12]
        self.assertEqual(fit_alignment(t, gyro, camera, clock, image_times)["status"], "invalid_clock")
        stationary = Rotation.identity(len(camera))
        self.assertEqual(fit_alignment(t, gyro, stationary, image_times, image_times)["status"],
                         "insufficient_motion")

    def test_estimates_specific_force_direction_in_anchor_space(self):
        t = np.arange(0., 12., .02)
        image_t = np.arange(.25, 11.5, .23)
        mapping = Rotation.from_euler("z", 82, degrees=True)
        camera = Rotation.from_euler("yx", [17, 13], degrees=True)
        target = np.array([.06, .996, -.04])
        target /= np.linalg.norm(target)
        sensor_force = mapping.inv().apply(camera.inv().apply(target)) * 9.80665
        model = {"R_sensor_to_camera": mapping.as_matrix().tolist(),
                 "offset_add_to_camera_timestamp_ms": 0}
        result = gravity_constraint(t, np.tile(sensor_force, (len(t), 1)), t,
                                    np.zeros((len(t), 3)), Rotation.concatenate([camera] * len(image_t)),
                                    image_t, image_t, model)
        self.assertEqual(result["status"], "validated")
        np.testing.assert_allclose(result["anchor_up_vector"], target, atol=1e-7)
        self.assertLess(result["angular_dispersion_deg"]["p95"], 1e-4)


if __name__ == "__main__":
    unittest.main()
