"""Run with python -m experiments.known_pose_stereo over a finalized recording."""

import argparse
import base64
import itertools
import json
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from uuid import UUID

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

from server.textured_mesh import MAX_PATCHES, build_textured_mesh

CV_AXES = np.diag([1., -1., -1.])
MAX_RECORDING_FRAMES = 3000
MAX_IMAGES = 120
MAX_PAIRS = 200


def camera_model(pose, intrinsics):
    fx, fy, cx, cy = intrinsics
    calibration = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.]])
    center = np.array(pose[:3])
    rotation = CV_AXES @ Rotation.from_quat(pose[3:]).as_matrix().T
    projection = calibration @ np.column_stack((rotation, -rotation @ center))
    return {"center": center, "r": rotation, "p": projection}


def prepare(packet, detector):
    frame = packet["camera_frame"]
    jpg = np.frombuffer(base64.b64decode(frame["jpeg_base64"]), dtype=np.uint8)
    image = cv2.imdecode(jpg, cv2.IMREAD_COLOR)
    if image is None or image.shape[:2] != (frame["height"], frame["width"]):
        raise ValueError("Stored JPEG disagrees with the source camera dimensions")
    points, descriptors = detector.detectAndCompute(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), None)
    xy = np.array([point.pt for point in points]).reshape(-1, 2)
    return {"sequence": packet["sequence"], **camera_model(packet["pose"], frame["intrinsics"]),
            "xy": xy, "descriptor": descriptors, "rgb": image[:, :, ::-1]}


def angle_between(left, right):
    return np.degrees(np.arccos(np.clip(np.einsum("...i,...i->...", left, right) /
                                       (np.linalg.norm(left, axis=-1) * np.linalg.norm(right, axis=-1)), -1., 1.)))


def pairs(frames, limit):
    eligible = []
    for i, j in itertools.combinations(range(len(frames)), 2):
        a, b = frames[i], frames[j]
        baseline = b["center"] - a["center"]
        facing = np.degrees(np.arccos(np.clip(a["r"][2] @ b["r"][2], -1., 1.)))
        lateral = np.linalg.norm(np.cross(baseline, a["r"][2]))
        if lateral >= .025 and facing <= 38:
            eligible.append((float(lateral), float(facing), i, j))
    degree = Counter()
    selected = []
    candidate_count = len(eligible)
    while eligible and len(selected) < limit:
        best = max(eligible, key=lambda row: row[0] * (1 - row[1] / 80) /
                   (1 + .2 * (degree[row[2]] + degree[row[3]])))
        eligible.remove(best)
        selected.append(best)
        degree[best[2]] += 1
        degree[best[3]] += 1
    return candidate_count, selected


def project(points, frame):
    hom = points @ frame["p"][:, :3].T + frame["p"][:, 3]
    with np.errstate(divide="ignore", invalid="ignore"):
        projected = hom[:, :2] / hom[:, 2:3]
    return projected, hom[:, 2]


def mutual_matches(a, b, matcher):
    def ratio(left, right):
        if left is None or right is None or len(right) < 2:
            return {}
        return {m.queryIdx: m.trainIdx for m, n in matcher.knnMatch(left, right, k=2)
                if m.distance < .72 * n.distance}
    forward = ratio(a["descriptor"], b["descriptor"])
    reverse = ratio(b["descriptor"], a["descriptor"])
    return [(left, right) for left, right in forward.items() if reverse.get(right) == left]


def solve_pair(a, b, matches):
    if not matches:
        return np.empty((0, 3)), np.array([], dtype=bool), {}
    indexes = np.array(matches)
    left, right = a["xy"][indexes[:, 0]], b["xy"][indexes[:, 1]]
    hom = cv2.triangulatePoints(a["p"], b["p"], left.T.copy(), right.T.copy()).T
    with np.errstate(divide="ignore", invalid="ignore"):
        xyz = hom[:, :3] / hom[:, 3:4]
    reproj_a, depth_a = project(xyz, a)
    reproj_b, depth_b = project(xyz, b)
    errors = np.maximum(np.linalg.norm(reproj_a - left, axis=1), np.linalg.norm(reproj_b - right, axis=1))
    angles = angle_between(xyz - a["center"], xyz - b["center"])
    positive = (depth_a >= .35) & (depth_b >= .35) & (depth_a <= 8) & (depth_b <= 8)
    reprojection = positive & (errors <= 2.0)
    parallax = reprojection & (angles >= .75)
    return xyz, parallax, {"depth_ok": int(positive.sum()), "reprojection_ok": int(reprojection.sum()),
                           "parallax_ok": int(parallax.sum())}


def tracks_from(edges):
    links = defaultdict(set)
    for a, b in edges:
        links[a].add(b)
        links[b].add(a)
    remaining = set(links)
    while remaining:
        stack = [min(remaining)]
        members = set()
        while stack:
            member = stack.pop()
            if member in members:
                continue
            remaining.discard(member)
            members.add(member)
            stack.extend(links[member] - members)
        if len(members) >= 3 and len({i for i, _ in members}) == len(members):
            yield sorted(members)


def fit_track(frames, members):
    matrix = []
    centers, observations = [], []
    for image, feature in members:
        frame = frames[image]
        x, y = frame["xy"][feature]
        p = frame["p"]
        matrix.extend([x * p[2] - p[0], y * p[2] - p[1]])
        centers.append(frame["center"])
        observations.append((frame, np.array([x, y])))
    _, _, v = np.linalg.svd(matrix)
    if abs(v[-1, 3]) < 1e-12:
        return
    point = v[-1, :3] / v[-1, 3]
    errors = []
    for frame, xy in observations:
        projected, depth = project(point[None, :], frame)
        error = np.linalg.norm(projected[0] - xy)
        if not .35 <= depth[0] <= 8 or error > 2.:
            return
        errors.append(error)
    ray_dirs = point - np.array(centers)
    max_parallax = max(angle_between(a, b) for a, b in itertools.combinations(ray_dirs, 2))
    if max_parallax < .75:
        return
    frame, xy = observations[0]
    x, y = np.rint(xy).astype(int)
    height, width = frame["rgb"].shape[:2]
    color = frame["rgb"][np.clip(y, 0, height - 1), np.clip(x, 0, width - 1)]
    return point, color, float(max(errors)), float(max_parallax), members


def peak_memory_mib():
    import ctypes
    import sys
    if sys.platform == "win32":
        from ctypes import wintypes
        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("peak_working_set", "working_set",
                    "quota_peak_paged_pool", "quota_paged_pool", "quota_peak_nonpaged_pool",
                    "quota_nonpaged_pool", "pagefile", "peak_pagefile")]
        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        process = ctypes.windll.kernel32.GetCurrentProcess()
        read_memory = ctypes.windll.psapi.GetProcessMemoryInfo
        read_memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD]
        read_memory.restype = wintypes.BOOL
        if read_memory(process, ctypes.byref(counters), counters.cb):
            return counters.peak_working_set / 2**20
        return None
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (2**20 if sys.platform == "darwin" else 2**10)


def read_sample(database, session, frame_limit):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        state = db.execute("SELECT finished FROM sessions WHERE id=?", (session,)).fetchone()
        if not state or not state[0]:
            raise ValueError("Select an existing finalized recording")
        indexed = db.execute(
            "SELECT sequence FROM camera_frames WHERE session_id=? ORDER BY sequence LIMIT ?",
            (session, MAX_RECORDING_FRAMES + 1),
        ).fetchall()
        if len(indexed) > MAX_RECORDING_FRAMES:
            raise ValueError(f"Experiment supports up to {MAX_RECORDING_FRAMES} recorded images per session")
        sequences = [sequence for sequence, in db.execute("""
            SELECT f.sequence FROM camera_frames AS f
            JOIN packets AS p USING (session_id, sequence)
            WHERE f.session_id=? AND json_extract(CAST(p.body AS TEXT), '$.tracking')='TRACKING'
              AND json_extract(CAST(p.body AS TEXT), '$.coordinate_system')='anchor_y_up'
              AND json_type(CAST(p.body AS TEXT), '$.pose')='array'
            ORDER BY f.sequence
        """, (session,))]
        if len(sequences) < 3:
            raise ValueError("At least three recorded images with tracked anchored poses are required")
        selection = np.linspace(0, len(sequences) - 1, min(len(sequences), frame_limit)).round().astype(int)
        chosen = [sequences[index] for index in selection]
        packets = [json.loads(row[0]) for row in db.execute(f"""
            SELECT json_object(
                'sequence', sequence, 'timestamp_ns', timestamp_ns,
                'frame_timestamp_ns', json_extract(CAST(body AS TEXT), '$.frame_timestamp_ns'),
                'pose', json_extract(CAST(body AS TEXT), '$.pose'),
                'tracking', json_extract(CAST(body AS TEXT), '$.tracking'),
                'coordinate_system', json_extract(CAST(body AS TEXT), '$.coordinate_system'),
                'camera_frame', json_extract(CAST(body AS TEXT), '$.camera_frame')
            ) FROM packets
            WHERE session_id=? AND sequence IN ({','.join('?' for _ in chosen)})
            ORDER BY sequence
        """, [session, *chosen])]
        return len(sequences), packets


def run(database, session, output, frame_limit, pair_limit):
    started = time.perf_counter()
    if not 3 <= frame_limit <= MAX_IMAGES or not 1 <= pair_limit <= MAX_PAIRS:
        raise ValueError("Frame or pair budget is outside the experiment limits")
    if output.exists():
        raise FileExistsError(f"Output directory already exists: {output}")
    cv2.setNumThreads(2)
    eligible_count, sampled_packets = read_sample(database, session, frame_limit)
    output.mkdir(parents=True, exist_ok=False)
    detector = cv2.SIFT_create(nfeatures=1200)
    frames = [prepare(packet, detector) for packet in sampled_packets]
    candidates, selected = pairs(frames, pair_limit)
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    two_view_count = 0
    edges, detail = [], []
    for baseline, facing, i, j in selected:
        a, b = frames[i], frames[j]
        matches = mutual_matches(a, b, matcher)
        _, valid, gates = solve_pair(a, b, matches)
        two_view_count += int(valid.sum())
        edges.extend(((i, x), (j, y)) for (x, y), accepted in zip(matches, valid) if accepted)
        detail.append({"sequences": [a["sequence"], b["sequence"]], "transverse_baseline_m": baseline,
                       "facing_difference_deg": facing, "mutual_matches": len(matches), **gates})
    tracks = list(tracks_from(edges))
    fitted = [result for members in tracks if (result := fit_track(frames, members)) is not None]
    stats = {
        "session": session,
        "method": "SIFT mutual 0.72 ratio, known anchored poses and CPU image intrinsics, no pose refitting",
        "gates": {"depth_m": [.35, 8], "max_reprojection_px": 2., "min_parallax_deg": .75,
                  "max_facing_difference_deg": 38, "min_transverse_baseline_m": .025},
        "eligible_frames": eligible_count, "sampled_frames": len(frames),
        "sampled_sequences": [f["sequence"] for f in frames], "eligible_pairs": candidates,
        "evaluated_pairs": len(selected), "mutual_matches": sum(p["mutual_matches"] for p in detail),
        "two_view_hypotheses": two_view_count, "three_plus_view_tracks": len(tracks),
        "verified_three_plus_view_points": len(fitted),
        "mesh": {"status": "no_supported_surface", "geometry_source": "video_multiview"},
        "pairs": detail,
    }
    if fitted:
        stats["multiview_max_reprojection_median_px"] = float(np.median([row[2] for row in fitted]))
        stats["multiview_max_parallax_median_deg"] = float(np.median([row[3] for row in fitted]))
        with (output / "image-derived-points.ply").open("w", encoding="ascii") as stream:
            stream.write(f"ply\nformat ascii 1.0\nelement vertex {len(fitted)}\n"
                         "property float x\nproperty float y\nproperty float z\n"
                         "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n")
            for point, color, _, _, _ in fitted:
                stream.write(" ".join([*(f"{v:.7g}" for v in point), *(str(v) for v in color)]) + "\n")
        groups = defaultdict(list)
        records = []
        for index, (point, color, error, parallax, members) in enumerate(fitted):
            confidence = .5 + .5 * (1 - error / 2) * min(1, parallax / 4)
            records.append({
                "track": index, "position": point.tolist(), "rgb": color.tolist(),
                "max_reprojection_px": error, "max_parallax_deg": parallax, "confidence": confidence,
                "observations": [
                    {"sequence": frames[i]["sequence"], "pixel": frames[i]["xy"][feature].tolist()}
                    for i, feature in members
                ],
            })
            for image, _ in members:
                groups[image].append([*point.tolist(), confidence])
        group_packets = []
        for index, points in sorted(groups.items()):
            packet = sampled_packets[index]
            group = {key: packet[key] for key in (
                "sequence", "timestamp_ns", "frame_timestamp_ns", "pose", "coordinate_system",
                "tracking", "camera_frame",
            )}
            group_packets.append({**group, "points": points, "source": "video_multiview"})
        write_json(output / "tracks.json", records)
        write_json(output / "texture-packets.json", group_packets)
        selected_groups = sorted(group_packets, key=lambda packet: (-len(packet["points"]), packet["sequence"]))[:MAX_PATCHES]
        stats["mesh"] = build_textured_mesh(
            sorted(selected_groups, key=lambda packet: packet["sequence"]),
            output / "mesh",
            source="video_multiview",
        )
        stats["texture_groups"] = len(groups)
        stats["mesh_input_points_including_shared_tracks"] = sum(map(len, groups.values()))
        stats["largest_texture_group_points"] = max(map(len, groups.values()))
        stats["confidence_note"] = "Heuristic only: .5 + .5 * (1 - worst_reproj_px / 2) * min(1, max_parallax_deg / 4)."
    stats["runtime_seconds"] = time.perf_counter() - started
    stats["peak_working_set_mib"] = peak_memory_mib()
    write_json(output / "report.json", stats)
    return stats


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path, help="Existing read-only captures.sqlite3")
    parser.add_argument("--session", required=True, type=UUID, help="Finalized session UUID")
    parser.add_argument("--output", required=True, type=Path, help="Fresh directory for private outputs")
    parser.add_argument("--frames", type=int, metavar="3..120", default=100)
    parser.add_argument("--pairs", type=int, metavar="1..200", default=150)
    args = parser.parse_args()
    if not 3 <= args.frames <= MAX_IMAGES:
        parser.error(f"--frames must be between 3 and {MAX_IMAGES}")
    if not 1 <= args.pairs <= MAX_PAIRS:
        parser.error(f"--pairs must be between 1 and {MAX_PAIRS}")
    try:
        report = run(args.database, str(args.session), args.output, args.frames, args.pairs)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Stereo experiment: {exc}\n")
    print(f"{report['verified_three_plus_view_points']} multiview points; "
          f"{report['mesh'].get('triangles', 0)} textured triangles. Report: {args.output / 'report.json'}")


if __name__ == "__main__":
    main()
