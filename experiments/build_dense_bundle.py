"""Build an explicitly inferred, calibrated surface bundle from a saved dense run."""

import argparse
import json
import shutil
import zipfile
from pathlib import Path
from uuid import UUID, uuid4

import numpy as np

from experiments.depth_evidence import run as assess_depth, read_paired_sources
from experiments.dense_surfaces import build_dense_surfaces


def gravity_constraint(report, session):
    if report.get("session") != session:
        raise ValueError("IMU report belongs to another capture")
    gravity = report.get("gravity", {})
    if (gravity.get("status") != "validated" or gravity.get("heldout_low_motion_frames", 0) < 5
            or not 0 <= gravity["angular_dispersion_deg"]["p95"] <= 2
            or not 0 <= gravity["angle_to_anchor_y_deg"] <= 5):
        raise ValueError("IMU gravity constraint failed consistency limits")
    up = np.asarray(gravity["anchor_up_vector"], dtype=float)
    if up.shape != (3,) or not np.isfinite(up).all() or abs(np.linalg.norm(up) - 1) > .01:
        raise ValueError("Invalid IMU gravity vector")
    # Recompute tilt rather than trusting only the supplied summary statistic.
    if np.degrees(np.arccos(np.clip(up[1] / np.linalg.norm(up), -1, 1))) > 5:
        raise ValueError("IMU gravity differs excessively from the recorded anchor")
    return up


def build(database, session, run_dir, imu_path, output):
    if output.exists():
        raise FileExistsError(output)
    inference = json.loads((run_dir / "inference-report.json").read_text())
    imu = json.loads(imu_path.read_text())
    if inference.get("session") != session:
        raise ValueError("Inference run belongs to another capture")
    up = gravity_constraint(imu, session)
    assessment_dir = run_dir / ("bundle-depth-evidence-" + uuid4().hex[:8])
    assessment = assess_depth(database, session, run_dir / "prediction.npz", run_dir / "frames.json",
                              assessment_dir, True)
    if assessment["calibration"]["status"] != "recommended":
        raise ValueError("No supported depth scale: preserve the raw experiment without a metric bundle")
    frames = json.loads((run_dir / "frames.json").read_text())["frames"]
    points = []
    for _, _, _, raw in read_paired_sources(database, session, frames):
        points.extend([point[:3] for point in raw if point[3] >= .4])
    report = build_dense_surfaces(assessment_dir / "calibrated.npz", run_dir / "frames.json", output,
                                 anchor_up=up, measured_points=np.asarray(points).reshape(-1, 3))
    report.update(
        inference_model=inference["model"]["repo"],
        calibration=assessment["calibration"],
        gravity_constraint={"scope": "same-session IMU consistency; orientation only", **imu["gravity"]},
        limitations="Estimated surfaces, not a measured floor plan. Depth checks cover one correlated local reference. Unseen boundaries remain unknown.",
    )
    manifest = json.loads((output / "mesh.json").read_text())
    manifest["report"] = report
    (output / "mesh.json").write_text(json.dumps(manifest, separators=(",", ":"), allow_nan=False))
    for source, name in ((run_dir / "inference-report.json", "inference-report.json"),
                         (assessment_dir / "depth-evidence.json", "depth-evidence.json"),
                         (imu_path, "imu-alignment.json")):
        shutil.copyfile(source, output / name)
    assets = list(output.iterdir())
    if sum(path.stat().st_size for path in assets) > 60 * 1024**2:
        raise ValueError("Dense bundle exceeds the receiver export budget")
    with zipfile.ZipFile(output / "model.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in assets:
            archive.write(path, path.name)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--session", type=UUID, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--imu-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = build(args.database, str(args.session), args.run, args.imu_report, args.output)
    print(json.dumps({key: report[key] for key in ("vertices", "triangles", "vertical_candidates", "inference_model")}))


if __name__ == "__main__":
    main()
