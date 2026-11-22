"""Report DA3's pre-alignment trajectory and shared-input fit quality."""

import numpy as np


def _summary(values):
    median, p95, maximum = np.percentile(values, [50, 95, 100])
    return {"median": float(median), "p95": float(p95), "max": float(maximum)}


def _camera_centers(extrinsics):
    rotations = extrinsics[:, :3, :3]
    return -np.einsum("nji,nj->ni", rotations, extrinsics[:, :3, 3])


def instrument_da3(base_class, align_poses_umeyama):
    """Wrap the reviewed hook and repeat its deterministic fit for diagnostics only."""

    class InstrumentedDA3(base_class):
        alignment_diagnostics = None

        def _align_to_input_extrinsics_intrinsics(
            self, extrinsics, intrinsics, prediction, align_to_input_ext_scale=True, ransac_view_thresh=10,
        ):
            self.alignment_diagnostics = None
            predicted = np.array(prediction.extrinsics, copy=True) if extrinsics is not None else None
            result = super()._align_to_input_extrinsics_intrinsics(
                extrinsics, intrinsics, prediction, align_to_input_ext_scale, ransac_view_thresh,
            )
            if extrinsics is None:
                return result

            supplied = extrinsics.numpy()
            ransac = len(supplied) >= ransac_view_thresh
            _, _, scale, aligned = align_poses_umeyama(
                predicted, supplied, ransac=ransac, return_aligned=True, random_state=42,
            )
            # The official fit maps the supplied trajectory into the predicted frame.
            center_errors = np.linalg.norm(_camera_centers(aligned) - _camera_centers(predicted), axis=1)
            rotation_traces = np.einsum("nij,nij->n", aligned[:, :3, :3], predicted[:, :3, :3])
            angle_errors = np.degrees(np.arccos(np.clip((rotation_traces - 1) / 2, -1, 1)))
            scale = float(scale)
            report = {
                "scope": "shared-input trajectory consistency, not independent metric validation",
                "ransac": ransac,
                "pre_alignment_world_to_camera": predicted.tolist(),
            }
            if np.isfinite(scale) and scale > 0 and np.isfinite(center_errors).all() and np.isfinite(angle_errors).all():
                report.update(
                    status="fit_reported",
                    supplied_to_predicted_scale=scale,
                    depth_multiplier_applied=1 / scale if align_to_input_ext_scale else 1.0,
                    center_residual_input_metres=_summary(center_errors / scale),
                    rotation_residual_degrees=_summary(angle_errors),
                )
            else:
                report = {"status": "nonfinite_or_invalid_fit", "scope": report["scope"]}
            self.alignment_diagnostics = report
            return result

    return InstrumentedDA3
