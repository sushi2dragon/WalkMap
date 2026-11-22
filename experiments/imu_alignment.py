"""Estimate a recording's gyro-camera timing, axis alignment, and gravity consistency."""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from uuid import UUID

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

MAX_PACKETS = 4000
MAX_SAMPLES = 110_000
MAX_FRAMES = 3000
CLOCKS = ("image", "arcore", "android_camera", "acquisition")
SENSORS = ("accelerometer", "gyroscope", "magnetometer")


def profile(values):
    if not len(values):
        return None
    return dict(zip(("min", "p50", "p95", "max"), np.quantile(values, [0, .5, .95, 1]).tolist()))


def ordered(times):
    return len(times) > 1 and np.isfinite(times).all() and np.all(np.diff(times) > 0)


def read_signals(database, session):
    grouped = defaultdict(list)
    frames = []
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        state = db.execute("SELECT finished, next_sequence FROM sessions WHERE id=?", (session,)).fetchone()
        if not state or not state[0]:
            raise ValueError("Select an existing finalized recording")
        if state[1] > MAX_PACKETS:
            raise ValueError(f"IMU audit supports at most {MAX_PACKETS} packets")
        over_limit = db.execute("SELECT sequence FROM camera_frames WHERE session_id=? LIMIT 1 OFFSET ?",
                                (session, MAX_FRAMES)).fetchone()
        if over_limit:
            raise ValueError(f"IMU audit supports at most {MAX_FRAMES} recorded images")
        sample_count = 0
        for sensors, in db.execute("""
            SELECT json_extract(CAST(body AS TEXT),'$.sensors') FROM packets
            WHERE session_id=? ORDER BY sequence
        """, (session,)):
            for row in json.loads(sensors) if sensors else ():
                if row["type"] in SENSORS and len(row["values"]) == 3:
                    grouped[row["type"]].append((row["timestamp_ns"], row["values"]))
                    sample_count += 1
                    if sample_count > MAX_SAMPLES:
                        raise ValueError(f"IMU audit supports at most {MAX_SAMPLES} sensor samples")
        # Extract only pose and clocks. Camera JPEG data never leaves SQLite.
        for result in db.execute("""
            WITH selected AS (
                SELECT f.sequence, CAST(p.body AS TEXT) AS packet FROM camera_frames AS f
                JOIN packets AS p USING (session_id, sequence)
                WHERE f.session_id=?
            )
            SELECT json_extract(packet,'$.pose'),
                   json_extract(packet,'$.camera_frame.image_timestamp_ns'),
                   json_extract(packet,'$.frame_timestamp_ns'),
                   json_extract(packet,'$.camera_frame.android_camera_timestamp_ns'),
                   json_extract(packet,'$.camera_frame.capture_timestamp_ns')
            FROM selected WHERE json_extract(packet,'$.tracking')='TRACKING'
              AND json_extract(packet,'$.coordinate_system')='anchor_y_up'
              AND json_type(packet,'$.pose')='array'
            ORDER BY sequence
        """, (session,)):
            pose, *clocks = result
            quaternion = json.loads(pose)[3:]
            if len(quaternion) == 4 and np.isfinite(quaternion).all() and .95 < np.linalg.norm(quaternion) < 1.05:
                frames.append((quaternion, clocks))
    return grouped, frames


def motion_interpolator(times, angular_velocity):
    dt = np.diff(times)
    rotation_steps = Rotation.from_rotvec((angular_velocity[:-1] + angular_velocity[1:]) * .5 * dt[:, None])
    accumulated = [Rotation.identity()]
    for step in rotation_steps:
        accumulated.append(accumulated[-1] * step)
    return Slerp(times, Rotation.concatenate(accumulated)), np.r_[0, np.cumsum(dt > .1)]


def fit_alignment(gyro_times, gyro_values, camera, camera_times, capture_times, motion=None):
    if not all(ordered(times) for times in (gyro_times, camera_times, capture_times)):
        return {"status": "invalid_clock"}
    if not np.isfinite(gyro_values).all():
        return {"status": "invalid_gyro"}
    if np.count_nonzero((camera_times >= gyro_times[0] - .3) & (camera_times <= gyro_times[-1] + .3)) < .9 * len(camera_times):
        return {"status": "clock_outside_gyro_range"}
    interpolated, gap_prefix = motion or motion_interpolator(gyro_times, gyro_values)
    left = np.arange(0, len(camera_times) - 1, 2)
    right = left + 1
    camera_relative = camera[left].inv() * camera[right]
    camera_vectors = camera_relative.as_rotvec()
    duration = capture_times[right] - capture_times[left]
    eligible = (duration >= .15) & (duration <= .5) & (camera_relative.magnitude() >= np.radians(1))
    split = np.median(capture_times)
    training = (capture_times[left] < split) & eligible
    testing = (capture_times[left] >= split) & eligible
    if min(training.sum(), testing.sum()) < 12:
        return {"status": "insufficient_motion", "training_segments": int(training.sum()),
                "heldout_segments": int(testing.sum())}

    def intervals(offset):
        lower, upper = camera_times[left] + offset, camera_times[right] + offset
        low = np.clip(np.searchsorted(gyro_times, lower, side="right") - 1, 0, len(gyro_times) - 1)
        high = np.clip(np.searchsorted(gyro_times, upper), 0, len(gyro_times) - 1)
        valid = (lower >= gyro_times[0]) & (upper <= gyro_times[-1]) & (gap_prefix[low] == gap_prefix[high])
        first = interpolated(np.clip(lower, gyro_times[0], gyro_times[-1]))
        last = interpolated(np.clip(upper, gyro_times[0], gyro_times[-1]))
        return first.inv() * last, valid

    def angular_error(mapping, gyro_relative, pose_relative):
        return np.degrees(((mapping * gyro_relative * mapping.inv()).inv() * pose_relative).magnitude())

    best = None
    for offset_ms in range(-250, 251, 5):
        gyro_relative, valid = intervals(offset_ms / 1000)
        train = training & valid
        if train.sum() < 12:
            continue
        excitation = np.linalg.svd(camera_vectors[train], compute_uv=False)
        if excitation[2] < .04 * excitation[0]:
            continue
        mapping, _ = Rotation.align_vectors(camera_vectors[train], gyro_relative.as_rotvec()[train])
        errors = angular_error(mapping, gyro_relative[train], camera_relative[train])
        score = float(np.median(errors))
        if best is None or score < best[0]:
            best = score, offset_ms, mapping, gyro_relative, valid, train, excitation
    if best is None:
        return {"status": "insufficient_axis_excitation_or_clock_coverage"}
    score, offset_ms, mapping, gyro_relative, valid, train, excitation = best
    test = testing & valid
    errors = profile(angular_error(mapping, gyro_relative[test], camera_relative[test])) if test.any() else None
    identity = profile(angular_error(Rotation.identity(), gyro_relative[test], camera_relative[test])) if test.any() else None
    validated = test.sum() >= 12 and abs(offset_ms) < 250 and errors["p50"] <= .75 and errors["p95"] <= 3
    return {
        "status": "validated" if validated else "heldout_quality_failed",
        "offset_add_to_camera_timestamp_ms": offset_ms,
        "R_sensor_to_camera": mapping.as_matrix().tolist(),
        "training_segments": int(train.sum()), "heldout_segments": int(test.sum()),
        "training_median_residual_deg": score, "heldout_residual_deg": errors,
        "heldout_identity_residual_deg": identity,
        "training_excitation_singular_values": excitation.tolist(),
    }


def gravity_constraint(accel_times, acceleration, gyro_times, gyro_values, camera,
                       selected_times, capture_times, alignment):
    if not ordered(accel_times) or not np.isfinite(acceleration).all():
        return {"status": "invalid_accelerometer_clock_or_values"}
    mapping = Rotation.from_matrix(np.array(alignment["R_sensor_to_camera"]))
    times = selected_times + alignment["offset_add_to_camera_timestamp_ms"] / 1000
    directions = []
    for index in np.flatnonzero(capture_times >= np.median(capture_times)):
        t = times[index]
        al, ar = np.searchsorted(accel_times, [t - .07, t + .07])
        gl, gr = np.searchsorted(gyro_times, [t - .07, t + .07])
        if min(ar - al, gr - gl) < 4:
            continue
        window = acceleration[al:ar]
        specific_force = window.mean(axis=0)
        magnitude = np.linalg.norm(specific_force)
        if abs(magnitude - 9.80665) > .35 or np.linalg.norm(window.std(axis=0)) > .45:
            continue
        if np.median(np.linalg.norm(gyro_values[gl:gr], axis=1)) > .12:
            continue
        directions.append(camera[index].apply(mapping.apply(specific_force / magnitude)))
    if not directions:
        return {"status": "insufficient_low_motion", "heldout_low_motion_frames": 0}
    vectors = np.array(directions)
    mean = vectors.mean(axis=0)
    concentration = np.linalg.norm(mean)
    direction = mean / concentration if concentration > 1e-8 else np.array([0., 1., 0.])
    spread = profile(np.degrees(np.arccos(np.clip(vectors @ direction, -1, 1))))
    usable = len(vectors) >= 8 and concentration > .99 and spread["p95"] <= 3
    return {
        "status": "validated" if usable else "gravity_quality_failed",
        "anchor_up_vector": direction.tolist() if usable else None,
        "heldout_low_motion_frames": len(vectors),
        "angular_dispersion_deg": spread,
        "angle_to_anchor_y_deg": float(np.degrees(np.arccos(np.clip(direction[1], -1, 1)))) if usable else None,
    }


def analyze(grouped, frames):
    report = {"sensors": {}, "tracking_images": len(frames), "clock_calibrations": {},
              "alignment": {"status": "insufficient_data"}, "gravity": {"status": "not_estimated"},
              "limitations": [
                  "Agreement with ARCore is not external accuracy or evidence for a second pose estimator.",
                  "The fitted offset mixes time-base differences and latency; calibration is session-specific.",
                  "The gravity constraint describes orientation only. No acceleration was integrated into position.",
              ]}
    if not grouped:
        return report
    base = min(timestamp for samples in grouped.values() for timestamp, _ in samples)

    def relative(timestamps):
        return (np.array(timestamps, dtype=np.int64) - base) / 1e9

    arrays = {}
    for name, samples in grouped.items():
        times = relative([row[0] for row in samples])
        values = np.array([row[1] for row in samples])
        arrays[name] = times, values
        ok = ordered(times)
        report["sensors"][name] = {
            "samples": len(samples), "timestamps_strictly_increasing": bool(ok),
            "effective_hz": (len(times) - 1) / (times[-1] - times[0]) if ok else None,
            "max_gap_ms": float(np.max(np.diff(times)) * 1000) if ok else None,
        }
    if len(frames) < 26 or "gyroscope" not in arrays:
        return report
    gyro_times, gyro_values = arrays["gyroscope"]
    if not ordered(gyro_times) or not np.isfinite(gyro_values).all():
        report["alignment"] = {"status": "invalid_gyro_clock_or_values"}
        return report
    camera = Rotation.from_quat([frame[0] for frame in frames])
    clocks = {}
    for index, name in enumerate(CLOCKS):
        values = [row[1][index] for row in frames]
        if all(isinstance(value, int) for value in values):
            clocks[name] = relative(values)
    if "acquisition" not in clocks or not ordered(clocks["acquisition"]):
        report["alignment"] = {"status": "invalid_capture_clock"}
        return report
    capture_times = clocks["acquisition"]
    motion = motion_interpolator(gyro_times, gyro_values)
    for name, times in clocks.items():
        report["clock_calibrations"][name] = fit_alignment(
            gyro_times, gyro_values, camera, times, capture_times, motion)
    # Clock election uses only the training score; hold-out data gates the selected estimator.
    candidates = [(fit["training_median_residual_deg"], name, fit) for name, fit in report["clock_calibrations"].items()
                  if "training_median_residual_deg" in fit]
    if not candidates:
        report["alignment"] = {"status": "no_calibrated_clock"}
        return report
    _, clock, chosen = min(candidates)
    report["alignment"] = {"selected_camera_clock": clock, **chosen}
    if chosen["status"] == "validated" and "accelerometer" in arrays:
        report["gravity"] = gravity_constraint(*arrays["accelerometer"], gyro_times, gyro_values, camera,
                                               clocks[clock], capture_times, chosen)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--session", required=True, type=UUID)
    parser.add_argument("--output", required=True, type=Path, help="Fresh output directory")
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise FileExistsError(f"Output directory already exists: {args.output}")
        result = analyze(*read_signals(args.database, str(args.session)))
        args.output.mkdir(parents=True, exist_ok=False)
        report = args.output / "imu-alignment.json"
        report.write_text(json.dumps({"session": str(args.session), **result}, indent=2, allow_nan=False) + "\n",
                          encoding="utf-8")
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"IMU alignment: {exc}\n")
    print(f"Alignment {result['alignment']['status']}; gravity {result['gravity']['status']}. Report: {report}")


if __name__ == "__main__":
    main()
