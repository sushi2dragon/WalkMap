"""Check inferred depth scale against same-packet ARCore depth observations."""

import argparse
import hashlib
import json
import math
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path
from uuid import UUID

import numpy as np
from scipy.spatial.transform import Rotation

MAX_NPZ_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 64 * 1024
MIN_PAIRS = 30
MIN_RAW_CONFIDENCE = .4
INPUT_ARRAYS = ("depth", "conf", "extrinsics", "intrinsics")
METHOD = "raw_depth_scale_calibrated_inferred"


def artifact_digest(path, maximum):
    with path.open("rb") as stream:
        stream.seek(0, 2)
        if stream.tell() > maximum:
            raise ValueError(f"{path.name} exceeds the artifact size limit")
        stream.seek(0)
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def verify_artifact_binding(prediction, frames):
    report = prediction.with_name("inference-report.json")
    try:
        with report.open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
    except FileNotFoundError as exc:
        raise ValueError("Prediction requires a sibling inference-report.json") from exc
    if len(data) > 1024 * 1024:
        raise ValueError("Inference report exceeds 1 MiB")
    expected = json.loads(data)
    expected = expected.get("artifact_sha256") if isinstance(expected, dict) else None
    if not isinstance(expected, dict):
        raise ValueError("Inference report lacks prediction and frame digests")
    verified = {}
    for name, path, limit in (
        ("prediction.npz", prediction, MAX_NPZ_BYTES),
        ("frames.json", frames, MAX_MANIFEST_BYTES),
    ):
        digest = artifact_digest(path, limit)
        if digest != expected.get(name):
            raise ValueError(f"{name} digest does not match inference-report.json")
        verified[name] = digest
    return verified


def read_prediction(path):
    if path.stat().st_size > MAX_NPZ_BYTES:
        raise ValueError("Prediction archive exceeds 256 MiB")
    with zipfile.ZipFile(path) as archive:
        files = archive.infolist()
        if sum(entry.file_size for entry in files) > MAX_NPZ_BYTES:
            raise ValueError("Uncompressed prediction archive exceeds 256 MiB")
        if len({entry.filename for entry in files}) != len(files):
            raise ValueError("Prediction archive has duplicate entries")
        for key in INPUT_ARRAYS + ("processed_images",):
            if key + ".npy" not in archive.namelist():
                if key in INPUT_ARRAYS:
                    raise ValueError(f"Missing prediction array: {key}")
                continue
            entry = archive.getinfo(key + ".npy")
            with archive.open(entry) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                elif version == (2, 0):
                    shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
                else:
                    raise ValueError("Unsupported prediction array header")
                if dtype.kind not in "fiu" or math.prod(shape) * dtype.itemsize != entry.file_size - stream.tell():
                    raise ValueError("Prediction array shape or datatype disagrees with archive")
    with np.load(path, allow_pickle=False) as prediction:
        arrays = {key: prediction[key] for key in INPUT_ARRAYS + ("processed_images",) if key in prediction}
    depth = arrays["depth"]
    if depth.ndim != 3:
        raise ValueError("Depth must have shape (frames, rows, columns)")
    count, height, width = depth.shape
    if not (2 <= count <= 32 and 2 <= height <= 1024 and 2 <= width <= 1024):
        raise ValueError("Depth dimensions are outside the bounded prediction contract")
    if arrays["conf"].shape != depth.shape or arrays["extrinsics"].shape != (count, 3, 4) or (
        arrays["intrinsics"].shape != (count, 3, 3)
    ):
        raise ValueError("Prediction arrays do not share the same frame indexing")
    return arrays


def read_manifest(path, count):
    if path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("Frame metadata exceeds 64 KiB")
    frames = json.loads(path.read_text(encoding="utf-8"))["frames"]
    if not isinstance(frames, list) or len(frames) != count:
        raise ValueError("Frame metadata row count disagrees with prediction")
    sequences = [frame["sequence"] for frame in frames]
    if any(type(value) is not int or not 0 <= value <= 2**53 - 1 for value in sequences) or len(set(sequences)) != count:
        raise ValueError("Frame metadata has invalid or duplicate packet sequence")
    return frames


def read_paired_sources(database, session, frames):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        state = db.execute("SELECT finished FROM sessions WHERE id=?", (session,)).fetchone()
        if not state or not state[0]:
            raise ValueError("Select an existing finalized recording")
        for index, frame in enumerate(frames):
            sequence = frame["sequence"]
            raw = db.execute("""
                WITH packet AS (SELECT CAST(body AS TEXT) AS body FROM packets WHERE session_id=? AND sequence=?)
                SELECT json_extract(body, '$.pose'), json_extract(body, '$.points'),
                       json_extract(body, '$.frame_timestamp_ns'),
                       json_extract(body, '$.camera_frame.image_timestamp_ns')
                FROM packet
                WHERE json_extract(body, '$.source')='arcore_depth'
                  AND json_extract(body, '$.tracking')='TRACKING'
                  AND json_extract(body, '$.coordinate_system')='anchor_y_up'
                  AND json_extract(body, '$.depth_timestamp_ns') IS NOT NULL
                  AND json_type(body,'$.camera_frame')='object'
            """, (session, sequence)).fetchone()
            if raw is None:
                continue
            raw_pose, raw_points, frame_time, image_time = raw
            recorded_pose = np.asarray(json.loads(raw_pose), dtype=np.float64)
            if (recorded_pose.shape != (7,) or not np.allclose(recorded_pose, frame["pose"], atol=1e-6, rtol=0)
                    or frame_time != frame["frame_timestamp_ns"] or image_time != frame["image_timestamp_ns"]):
                raise ValueError(f"Frame {sequence} does not match the original packet pose and timestamps")
            points = np.asarray(json.loads(raw_points), dtype=np.float64).reshape(-1, 4)
            yield index, sequence, recorded_pose, points


def verify_camera(pose, extrinsics, intrinsics):
    # Recorded cameras are ARCore C2W with Y-up and -Z forward. Predictions use OpenCV W2C.
    change_axes = np.diag([1., -1., -1.])
    rotation = change_axes @ Rotation.from_quat(pose[3:]).as_matrix().T
    expected = np.column_stack((rotation, -rotation @ pose[:3]))
    if not np.allclose(extrinsics, expected, rtol=1e-5, atol=1e-4):
        raise ValueError("Prediction extrinsics differ from the recorded anchor pose")
    if (not np.isfinite(intrinsics).all() or not np.allclose(intrinsics[2], (0, 0, 1))
            or np.any(intrinsics.diagonal()[:2] <= 0)):
        raise ValueError("Invalid processed camera intrinsics")


def compare_frame(raw_points, depth, extrinsics, intrinsics):
    points = raw_points[np.isfinite(raw_points).all(axis=1) & (raw_points[:, 3] >= MIN_RAW_CONFIDENCE)]
    camera = points[:, :3] @ extrinsics[:, :3].T + extrinsics[:, 3]
    camera = camera[camera[:, 2] > 0]
    height, width = depth.shape
    projected = camera @ intrinsics.T
    uv = projected[:, :2] / projected[:, 2:3]
    inside = np.isfinite(uv).all(axis=1) & (uv[:, 0] >= 0) & (uv[:, 1] >= 0) & (
        uv[:, 0] < width - 1) & (uv[:, 1] < height - 1)
    x, y = uv[inside].T
    expected = camera[inside, 2]
    col, row = x.astype(int), y.astype(int)
    # Use the nearest measured sample if multiple observations share the same pixel cell.
    order = np.argsort(expected, kind="stable")
    _, unique = np.unique((row * width + col)[order], return_index=True)
    selected = order[unique]
    x, y, col, row, expected = (values[selected] for values in (x, y, col, row, expected))
    neighbors = depth[row[:, None] + [0, 0, 1, 1], col[:, None] + [0, 1, 0, 1]]
    valid = np.isfinite(neighbors).all(axis=1) & (neighbors > 0).all(axis=1)
    dx, dy = x[valid] - col[valid], y[valid] - row[valid]
    weights = np.column_stack(((1 - dx) * (1 - dy), dx * (1 - dy), (1 - dx) * dy, dx * dy))
    inferred = np.einsum("ij,ij->i", weights, neighbors[valid])
    return expected[valid], inferred, {
        "raw_points": len(raw_points), "confidence_passed": len(points),
        "in_front": len(camera), "inside_raster": int(inside.sum()),
        "distinct_pixel_cells": len(selected), "comparisons": len(inferred),
    }


def metrics(evidence, scale):
    measured, inferred = evidence
    if not len(measured):
        return None
    relative = np.abs(inferred * scale - measured) / measured
    ratio = measured / inferred
    q10, median, q90 = np.quantile(ratio, [.1, .5, .9])
    return {
        "comparisons": len(measured),
        "median_relative_error": float(np.median(relative)),
        "p90_relative_error": float(np.quantile(relative, .9)),
        "median_measured_to_inferred_ratio": float(median),
        "p10_p90_ratio_relative_spread": float((q90 - q10) / median),
    }


def evaluate(training, heldout):
    before_train, before_holdout = metrics(training, 1), metrics(heldout, 1)
    result = {"status": "not_recommended", "recommended_scale": None,
              "training_before": before_train, "heldout_before": before_holdout}
    if min(len(training[0]), len(heldout[0])) < MIN_PAIRS:
        return {**result, "reason": "insufficient_paired_samples"}
    scale = before_train["median_measured_to_inferred_ratio"]
    train, test = metrics(training, scale), metrics(heldout, scale)
    result.update(candidate_scale=scale, training_after=train, heldout_after=test)
    before = before_holdout["median_relative_error"]
    after = test["median_relative_error"]
    if not .2 <= scale <= 5:
        return {**result, "reason": "scale_outside_supported_range"}
    if max(train["p10_p90_ratio_relative_spread"], test["p10_p90_ratio_relative_spread"]) > .45:
        return {**result, "reason": "depth_ratio_too_variable_for_one_scale"}
    # A single scale must materially improve the held-out median without hiding a bad error tail.
    if (before - after < .03 or after > .8 * before or after > .2
            or test["p90_relative_error"] > min(.35, before_holdout["p90_relative_error"])):
        return {**result, "reason": "heldout_error_does_not_support_scale"}
    return {**result, "status": "recommended", "recommended_scale": scale, "method": METHOD}


def run(database, session, npz_path, frames_path, output, write_calibrated):
    if output.exists():
        raise FileExistsError(f"Output directory already exists: {output}")
    digests = verify_artifact_binding(npz_path, frames_path)
    arrays = read_prediction(npz_path)
    frames = read_manifest(frames_path, len(arrays["depth"]))
    evidence, details = [], []
    for index, sequence, pose, raw_points in read_paired_sources(database, session, frames):
        matrix, camera = arrays["extrinsics"][index], arrays["intrinsics"][index]
        verify_camera(pose, matrix, camera)
        measured, inferred, counts = compare_frame(raw_points, arrays["depth"][index], matrix, camera)
        evidence.append((measured, inferred))
        details.append({"sequence": sequence, "npz_row": index, **counts})
        if len(evidence) == 2:
            break
    calibration = (evaluate(*evidence) if len(evidence) == 2 else
                   {"status": "not_recommended", "recommended_scale": None, "reason": "requires_two_paired_frames"})
    report = {
        "session": session, "paired_frames": details, "calibration": calibration,
        "artifact_sha256": digests,
        "limits": {
            "min_samples_per_frame": MIN_PAIRS, "min_raw_depth_confidence": MIN_RAW_CONFIDENCE,
            "fit": "Train on first paired frame in manifest order, validate on second only.",
            "interpretation": "ARCore depth is a correlated reference. Agreement is not independent room-scale accuracy.",
        },
    }
    output.mkdir(parents=True, exist_ok=False)
    if write_calibrated and calibration["status"] == "recommended":
        # Preserve the original archive and every non-depth array.
        depth = arrays["depth"]
        converted = depth.astype(np.result_type(depth.dtype, np.float32)) * calibration["recommended_scale"]
        if not np.isfinite(converted[np.isfinite(depth)]).all():
            raise ValueError("Scaled depth exceeds the numeric range")
        calibrated = output / "calibrated.npz"
        np.savez_compressed(calibrated, **{**arrays, "depth": converted})
        digests["calibrated.npz"] = artifact_digest(calibrated, MAX_NPZ_BYTES)
        report["calibrated_npz"] = "calibrated.npz"
    (output / "depth-evidence.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--session", required=True, type=UUID)
    parser.add_argument("--prediction", required=True, type=Path)
    parser.add_argument("--frames", required=True, type=Path, help="frames.json in NPZ row order")
    parser.add_argument("--output", required=True, type=Path, help="Fresh output directory")
    parser.add_argument("--write-calibrated", action="store_true", help="Write an additional NPZ only if recommended")
    args = parser.parse_args()
    try:
        report = run(args.database, str(args.session), args.prediction, args.frames, args.output, args.write_calibrated)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, sqlite3.Error) as exc:
        parser.exit(1, f"Depth evidence: {exc}\n")
    print(f"Calibration {report['calibration']['status']}. Report: {args.output / 'depth-evidence.json'}")


if __name__ == "__main__":
    main()
