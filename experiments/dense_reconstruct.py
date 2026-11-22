"""Pose-conditioned dense depth experiment; run in the isolated DA3 environment."""

import argparse
import base64
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from uuid import UUID

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation

UPSTREAM_REVISION = "3d835ec1a5802d64a8b8b15f817a1ab54809bfe4"


def rotate_calibration(extrinsic, intrinsic, width, height, clockwise_degrees):
    """Rotate raster and camera axes together, preserving every world ray."""
    if clockwise_degrees not in (0, 90, 180, 270):
        raise ValueError("Camera display rotation must be a quarter turn")
    extrinsic, intrinsic = np.array(extrinsic, copy=True), np.array(intrinsic, copy=True)
    axes = np.array([[0., -1, 0], [1, 0, 0], [0, 0, 1]])
    for _ in range(clockwise_degrees // 90):
        extrinsic[:3] = axes @ extrinsic[:3]
        fx, fy, cx, cy = intrinsic[0, 0], intrinsic[1, 1], intrinsic[0, 2], intrinsic[1, 2]
        intrinsic = np.array([[fy, 0, height - 1 - cy], [0, fx, cx], [0, 0, 1.]])
        width, height = height, width
    return extrinsic, intrinsic


def native_prediction(prediction, rotations):
    """Restore model rasters/calibration to native JPEG camera coordinates."""
    for index, rotation in enumerate(rotations):
        height, width = prediction.depth[index].shape
        prediction.extrinsics[index], prediction.intrinsics[index] = rotate_calibration(
            prediction.extrinsics[index], prediction.intrinsics[index], width, height, (-rotation) % 360)
    for name in ("depth", "conf", "processed_images"):
        values = getattr(prediction, name, None)
        if values is not None:
            setattr(prediction, name, np.stack([np.rot90(value, rotation // 90, axes=(0, 1))
                                               for value, rotation in zip(values, rotations)]))
    return prediction


def camera_matrices(pose, intrinsics):
    pose = np.asarray(pose, dtype=float)
    if pose.shape != (7,) or not np.isfinite(pose).all() or abs(np.linalg.norm(pose[3:]) - 1) > .01:
        raise ValueError("Invalid camera pose")
    rotation = Rotation.from_quat(pose[3:]).as_matrix()
    w2c = np.eye(4)
    w2c[:3, :3] = np.diag([1., -1., -1.]) @ rotation.T
    w2c[:3, 3] = -w2c[:3, :3] @ pose[:3]
    fx, fy, cx, cy = intrinsics
    calibration = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.]])
    return w2c, calibration


def select_frames(sequences, paired_sequences, count):
    """Cover the video while retaining two frames for held-out depth checks."""
    count = min(count, len(sequences))
    selected = set(paired_sequences[:2]) & set(sequences)
    # Farthest-index sampling fills coverage around the reserved evidence views.
    positions = {sequence: index for index, sequence in enumerate(sequences)}
    for sequence in (sequences[0], sequences[-1]):
        if len(selected) < count:
            selected.add(sequence)
    while len(selected) < count:
        selected.add(max((s for s in sequences if s not in selected),
                         key=lambda s: min(abs(positions[s] - positions[t]) for t in selected)))
    return sorted(selected)


def read_frames(database, session, count):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        finished = db.execute("SELECT finished FROM sessions WHERE id=?", (session,)).fetchone()
        if not finished or not finished[0]:
            raise ValueError("Dense reconstruction requires a finalized recording")
        rows = db.execute("""SELECT p.sequence,
            json_extract(CAST(body AS TEXT),'$.source')='arcore_depth'
            AND json_array_length(json_extract(CAST(body AS TEXT),'$.points'))>0
            FROM camera_frames f JOIN packets p USING(session_id,sequence)
            WHERE p.session_id=? AND json_extract(CAST(body AS TEXT),'$.tracking')='TRACKING'
            AND json_extract(CAST(body AS TEXT),'$.coordinate_system')='anchor_y_up'
            ORDER BY p.sequence LIMIT 3001""", (session,)).fetchall()
        if not 4 <= len(rows) <= 3000:
            raise ValueError("Need 4–3000 recorded tracked images")
        selected = select_frames([row[0] for row in rows], [row[0] for row in rows if row[1]], count)
        result = []
        for sequence in selected:
            row = db.execute("SELECT body FROM packets WHERE session_id=? AND sequence=?", (session, sequence)).fetchone()
            if len(row[0]) > 2 * 1024 * 1024:
                raise ValueError("Packet exceeds extraction budget")
            packet = json.loads(row[0])
            result.append({key: packet[key] for key in ("sequence", "pose", "camera_frame", "frame_timestamp_ns")})
        return result


def run(args):
    if not 4 <= args.frames <= 32 or args.resolution not in (252, 378, 504):
        raise ValueError("Use 4–32 frames and resolution 252, 378 or 504")
    if args.output.exists():
        raise FileExistsError("Use a fresh output directory")
    revision = subprocess.check_output(["git", "-C", str(args.source_root), "rev-parse", "HEAD"], text=True).strip()
    if revision != UPSTREAM_REVISION:
        raise ValueError("DA3 checkout does not match the reviewed revision")
    provenance = json.loads((args.model_dir / "provenance.json").read_text())
    for record in provenance["files"]:
        path = args.model_dir / record["name"]
        if path.stat().st_size != record["bytes"] or hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError("Checkpoint verification failed")
    packets = read_frames(args.database, str(args.session), args.frames)
    centers = np.array([packet["pose"][:3] for packet in packets])
    singular = np.linalg.svd(centers - centers.mean(axis=0), compute_uv=False)
    if singular[1] < .001:
        raise ValueError("Camera centers are too close to a line for stable trajectory scale alignment")
    args.output.mkdir(parents=True)
    images = args.output / "images"
    images.mkdir()
    frames, extrinsics, intrinsics, native_extrinsics, model_paths, rotations = [], [], [], [], [], []
    for packet in packets:
        source = packet["camera_frame"]
        image = images / (str(packet["sequence"]) + ".jpg")
        image.write_bytes(base64.b64decode(source["jpeg_base64"], validate=True))
        w2c, calibration = camera_matrices(packet["pose"], source["intrinsics"])
        native_extrinsics.append(w2c.copy())
        rotation = source["rotation_degrees"]
        rotations.append(rotation)
        with Image.open(image) as photo:
            w2c, calibration = rotate_calibration(w2c, calibration, photo.width, photo.height, rotation)
            model_image = images / (str(packet["sequence"]) + "-upright.png")
            photo.rotate(-rotation, expand=True).save(model_image)
        model_paths.append(str(model_image))
        extrinsics.append(w2c)
        intrinsics.append(calibration)
        frames.append({"sequence": packet["sequence"], "jpeg_path": "images/" + image.name,
                       "pose": packet["pose"], "intrinsics": source["intrinsics"],
                       "image_timestamp_ns": source["image_timestamp_ns"],
                       "frame_timestamp_ns": packet["frame_timestamp_ns"]})
    (args.output / "frames.json").write_text(json.dumps({"frames": frames}, indent=2))
    sys.path.insert(0, str(args.source_root / "src"))
    import torch
    from depth_anything_3.api import DepthAnything3
    from depth_anything_3.utils.pose_align import align_poses_umeyama
    from experiments.da3_diagnostics import instrument_da3
    from experiments.known_pose_stereo import peak_memory_mib

    if args.device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable in dense reconstruction environment")
    free = 0
    if args.device == "cuda":
        free, total = torch.cuda.mem_get_info()
        if free < 2 * 1024**3:
            raise RuntimeError("Need at least 2 GiB free VRAM before starting")
        torch.cuda.set_per_process_memory_fraction(.80)
        torch.cuda.reset_peak_memory_stats()
    elif args.frames > 24:
        raise ValueError("CPU reconstruction is limited to 24 frames")
    torch.set_num_threads(4)
    started = time.perf_counter()
    model = instrument_da3(DepthAnything3, align_poses_umeyama).from_pretrained(str(args.model_dir)).to(args.device).eval()
    prediction = model.inference(
        model_paths,
        extrinsics=np.array(extrinsics, dtype=np.float32),
        intrinsics=np.array(intrinsics, dtype=np.float32),
        align_to_input_ext_scale=True, process_res=args.resolution, export_dir=None,
    )
    prediction = native_prediction(prediction, rotations)
    if not np.allclose(prediction.extrinsics, np.array(native_extrinsics)[:, :3, :], atol=1e-4):
        raise ValueError("Output coordinate container differs from the supplied anchor frame")
    if prediction.depth.shape[0] != len(frames) or not np.isfinite(prediction.depth).all():
        raise ValueError("Invalid predicted depth tensor")
    np.savez_compressed(args.output / "prediction.npz", depth=prediction.depth,
                        conf=prediction.conf, extrinsics=prediction.extrinsics,
                        intrinsics=prediction.intrinsics, processed_images=prediction.processed_images)
    report = {
        "session": str(args.session), "source": "da3_inferred", "model": provenance,
        "upstream_revision": revision, "frames": len(frames), "resolution": args.resolution,
        "depth_shape": list(prediction.depth.shape), "runtime_seconds": time.perf_counter() - started,
        "device": args.device,
        "peak_vram_mib": torch.cuda.max_memory_allocated() / 1024**2 if args.device == "cuda" else 0,
        "peak_process_memory_mib": peak_memory_mib(),
        "available_vram_mib_before_run": free / 1024**2,
        "camera_center_singular_values_m": singular.tolist(),
        "depth_percentiles_m": np.percentile(prediction.depth, [0, 5, 50, 95, 100]).tolist(),
        "confidence_percentiles": np.percentile(prediction.conf, [0, 25, 50, 75, 100]).tolist(),
        "pose_source": "ARCore visual-inertial anchored poses; input pose scale alignment",
        "pose_container_check": "Returned poses match supplied poses by API contract; this does not validate depth scale.",
        "trajectory_alignment": model.alignment_diagnostics,
        "model_image_rotation_degrees": rotations,
        "artifact_sha256": {name: hashlib.sha256((args.output / name).read_bytes()).hexdigest()
                            for name in ("prediction.npz", "frames.json")},
        "limitations": "Learned dense depth is inferred, not measured. Pose-derived scale and surface accuracy require independent checks.",
    }
    (args.output / "inference-report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps({key: report[key] for key in ("frames", "depth_shape", "runtime_seconds", "peak_vram_mib", "depth_percentiles_m")}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--session", type=UUID, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--frames", type=int, default=6)
    parser.add_argument("--resolution", type=int, default=252)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
