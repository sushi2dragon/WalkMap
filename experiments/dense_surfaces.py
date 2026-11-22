"""Postprocess pose-conditioned depth into inferred meshes and open plan evidence."""

import json
import zipfile
from dataclasses import asdict, dataclass
from io import BytesIO
from math import prod
from pathlib import Path

import numpy as np
from PIL import Image

from server.textured_mesh import _calibration, _write_assets

SOURCE = "da3_inferred"
MAX_FRAMES = 32
MAX_VERTICES = 100_000
MAX_TRIANGLES = 200_000
MAX_ARRAY_BYTES = 256 * 1024 * 1024
MAX_TEXTURE_BYTES = 512 * 1024
MAX_FIT_POINTS = 20_000
CV_FROM_GL = np.diag([1, -1, -1])


@dataclass(frozen=True)
class DenseSettings:
    confidence_percentile: float = 25
    max_depth_metres: float = 8
    max_edge_metres: float = .18
    max_depth_jump_metres: float = .12
    plane_tolerance_metres: float = .08
    plane_gap_metres: float = .30
    min_plane_height_metres: float = .55

    def __post_init__(self):
        if not all((
            0 <= self.confidence_percentile < 100,
            .15 < self.max_depth_metres <= 20,
            .01 <= self.max_edge_metres <= .5,
            .01 <= self.max_depth_jump_metres <= .5,
            .01 <= self.plane_tolerance_metres <= .25,
            .05 <= self.plane_gap_metres <= 1,
            .1 <= self.min_plane_height_metres <= 2,
        )):
            raise ValueError("Invalid bounded dense-surface settings")


def _parameters(npz_path):
    keys = ("depth", "conf", "extrinsics", "intrinsics")
    if Path(npz_path).stat().st_size > MAX_ARRAY_BYTES:
        raise ValueError("Dense NPZ exceeds its byte budget")
    with zipfile.ZipFile(npz_path) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_ARRAY_BYTES:
            raise ValueError("Dense NPZ exceeds its uncompressed byte budget")
        for key in keys:
            info = archive.getinfo(key + ".npy")
            with archive.open(info) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                elif version == (2, 0):
                    shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
                else:
                    raise ValueError("Unsupported dense NPY version")
                if dtype.kind not in "fiu" or prod(shape) * dtype.itemsize != info.file_size - stream.tell():
                    raise ValueError("Invalid dense NPY array byte count or datatype")
    with np.load(npz_path, allow_pickle=False) as data:
        depth, confidence, extrinsics, intrinsics = (np.asarray(data[key]) for key in keys)
    if depth.ndim != 3:
        raise ValueError("Depth must have shape (frames, rows, columns)")
    n, h, w = depth.shape
    if not (1 <= n <= MAX_FRAMES and 2 <= h <= 1024 and 2 <= w <= 1024) or confidence.shape != depth.shape:
        raise ValueError("Invalid dense depth/confidence dimensions")
    if (
        extrinsics.shape != (n, 3, 4) or intrinsics.shape != (n, 3, 3)
        or not np.isfinite(extrinsics).all() or not np.isfinite(intrinsics).all()
        or not np.all(intrinsics[:, 0, 0] >= .001) or not np.all(intrinsics[:, 1, 1] >= .001)
        or not np.allclose(intrinsics[:, 2], (0, 0, 1))
        or not np.allclose(intrinsics[:, [0, 1], [1, 0]], 0)
        or np.any(intrinsics[:, 0, 2] < 0) or np.any(intrinsics[:, 0, 2] >= w)
        or np.any(intrinsics[:, 1, 2] < 0) or np.any(intrinsics[:, 1, 2] >= h)
    ):
        raise ValueError("Invalid OpenCV extrinsics or processed intrinsics")
    return depth, confidence, extrinsics, intrinsics


def _read_frames(path, expected_count):
    if path.stat().st_size > 64 * 1024:
        raise ValueError("Frame metadata exceeds 64 KiB")
    frames = json.loads(path.read_text(encoding="utf-8"))["frames"]
    if not isinstance(frames, list) or len(frames) != expected_count:
        raise ValueError("Frame metadata must align with NPZ rows")
    sequence = [frame["sequence"] for frame in frames]
    if any(type(value) is not int or not 0 <= value <= 2**53 - 1 for value in sequence) or len(set(sequence)) != len(sequence):
        raise ValueError("Invalid or repeated source packet sequence")
    return frames


def _native_photo(frame, root, extrinsics):
    path = (root / frame["jpeg_path"]).resolve()
    if not path.is_relative_to(root) or path.stat().st_size > MAX_TEXTURE_BYTES:
        raise ValueError("Native JPEG path is outside the frame directory or exceeds its byte budget")
    jpeg = path.read_bytes()
    with Image.open(BytesIO(jpeg)) as image:
        if (image.format != "JPEG" or image.mode not in ("RGB", "L")
                or image.getexif().get(274, 1) != 1 or image.width * image.height > 1_228_800
                or max(image.size) > 1280):
            raise ValueError("Expected an unrotated native JPEG")
        width, height = image.size
        image.load()
    calibration = _calibration({
        "camera_frame": {"width": width, "height": height, "intrinsics": frame["intrinsics"]},
        "pose": frame["pose"],
    })
    translation, camera_to_anchor = calibration[3:]
    rotation = CV_FROM_GL @ camera_to_anchor.T
    expected = np.column_stack((rotation, -rotation @ translation))
    if not np.allclose(extrinsics, expected, rtol=1e-5, atol=1e-4):
        raise ValueError("Prediction pose differs from the declared recorded anchor pose")
    return jpeg, calibration


def _grid_stride(shape):
    count, height, width = shape
    stride = 1
    while count * ((height - 1)//stride + 1) * ((width - 1)//stride + 1) > MAX_VERTICES:
        stride += 1
    return stride


def _triangle_indices(shape):
    dense = np.arange(np.prod(shape)).reshape(shape)
    a, b, c, d = (part.ravel() for part in (dense[:-1, :-1], dense[:-1, 1:], dense[1:, :-1], dense[1:, 1:]))
    # With OpenCV camera Y-down/Z-forward, this winding faces the camera.
    return np.concatenate((np.column_stack((a, c, b)), np.column_stack((b, c, d))))


def _frame_mesh(depth, confidence, extrinsics, intrinsics, calibration, stride, settings):
    width, height, (fx, fy, cx, cy), _, _ = calibration
    rows, cols = np.mgrid[:depth.shape[0]:stride, :depth.shape[1]:stride]
    z = depth[rows, cols].ravel().astype(np.float64)
    reliability = confidence[rows, cols].ravel()
    eligible = np.isfinite(reliability) & (reliability > 0)
    if not eligible.any():
        return None, {"candidates": 0, "rejected": 0, "low_confidence_samples": len(z)}
    minimum = np.percentile(reliability[eligible], settings.confidence_percentile)
    confidence_ok = eligible & (reliability >= minimum)
    depth_ok = np.isfinite(z) & (z >= .15) & (z <= settings.max_depth_metres)
    safe_z = np.where(depth_ok, z, 1)
    x = (cols.ravel() - intrinsics[0, 2]) / intrinsics[0, 0] * safe_z
    y = (rows.ravel() - intrinsics[1, 2]) / intrinsics[1, 1] * safe_z
    camera = np.column_stack((x, y, safe_z))
    world = (camera - extrinsics[:, 3]) @ extrinsics[:, :3]
    # The known pose is identical for processed and native views. Reproject
    # the camera-space coordinates with native K, even if DA3 resized/cropped.
    u = fx * x / safe_z + cx
    v = fy * y / safe_z + cy
    inside = (u >= -.5) & (u < width - .5) & (v >= -.5) & (v < height - .5)
    faces = _triangle_indices(rows.shape)
    count = len(faces)
    supported = np.all((confidence_ok & depth_ok & inside)[faces], axis=1)
    if stride > 1 and count:
        # A downsampled face cannot jump across an invalid or discontinuous
        # depth strip between retained vertices.
        windows = np.lib.stride_tricks.sliding_window_view(depth, (stride + 1, stride + 1))[::stride, ::stride]
        stable_cells = (
            np.isfinite(windows).all(axis=(-2, -1))
            & (np.min(windows, axis=(-2, -1)) >= .15)
            & (np.max(windows, axis=(-2, -1)) <= settings.max_depth_metres)
            & (np.ptp(windows, axis=(-2, -1)) <= settings.max_depth_jump_metres)
        ).ravel()
        supported &= np.tile(stable_cells, 2)
    faces = faces[supported]
    corners = world[faces]
    edges = corners - np.roll(corners, 1, axis=1)
    area = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
    faces = faces[
        np.all(np.sum(edges**2, axis=2) <= settings.max_edge_metres**2, axis=1)
        & (np.ptp(safe_z[faces], axis=1) <= settings.max_depth_jump_metres)
        & (area > 2e-7)
    ]
    counts = {"candidates": count, "rejected": count - len(faces),
              "low_confidence_samples": np.count_nonzero(~confidence_ok).item()}
    if not len(faces):
        return None, counts
    vertices, mapping = np.unique(faces, return_inverse=True)
    uv = np.column_stack(((u[vertices] + .5) / width, 1 - (v[vertices] + .5) / height))
    return {"vertices": world[vertices].ravel().tolist(), "uvs": uv.ravel().tolist(),
            "triangles": mapping.ravel().tolist()}, counts


def _plan_axes(anchor_up):
    up = np.asarray(anchor_up, dtype=np.float64)
    if up.shape != (3,) or not np.isfinite(up).all() or not .01 <= np.linalg.norm(up) <= 100:
        raise ValueError("Expected a finite nonzero anchor-up direction")
    up = up / np.linalg.norm(up)
    reference = np.eye(3)[0 if abs(up[0]) < .9 else 2]
    east = reference - (reference @ up) * up
    east /= np.linalg.norm(east)
    return np.column_stack((east, np.cross(east, up), up))


def _vertical_samples(patches, bases):
    centers, normals, views = [], [], []
    for index, patch in enumerate(patches):
        xyz = np.asarray(patch["vertices"]).reshape(-1, 3) @ bases
        faces = np.asarray(patch["triangles"]).reshape(-1, 3)
        corners = xyz[faces]
        normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        length = np.linalg.norm(normal, axis=1)
        vertical = (length > 0) & (np.abs(normal[:, 2]) <= length * .342)
        if not vertical.any():
            continue
        centers.append(corners[vertical].mean(axis=1))
        horizontal = normal[vertical, :2]
        normals.append(horizontal / np.linalg.norm(horizontal, axis=1, keepdims=True))
        views.append(np.full(np.count_nonzero(vertical), index, dtype=int))
    if not centers:
        return np.empty((0, 3)), np.empty((0, 2)), np.empty(0, dtype=int)
    xyz, normals, views = np.concatenate(centers), np.concatenate(normals), np.concatenate(views)
    # Each view gets one vote per small spatial cell, irrespective of image resolution.
    _, order = np.unique(np.column_stack((np.floor(xyz / .045), views)), axis=0, return_index=True)
    if len(order) > MAX_FIT_POINTS:
        order = order[np.linspace(0, len(order)-1, MAX_FIT_POINTS, dtype=int)]
    return xyz[order], normals[order], views[order]


def _continuous_spans(projected, heights, views, separate, settings):
    along_step = min(.15, settings.plane_gap_metres / 2)
    height_step = .15
    bands_needed = int(np.ceil(settings.min_plane_height_metres / height_step)) + 1
    along = np.floor(projected / along_step).astype(int)
    height = np.floor(heights / height_step).astype(int)
    cells, views_at_cell = {}, {}
    for x, y, view in np.unique(np.column_stack((along, height, views)), axis=0):
        views_at_cell.setdefault((x, y), []).append(view)
    for (x, y), contributors in views_at_cell.items():
        if separate[np.ix_(contributors, contributors)].any():
            cells.setdefault(y, set()).add(x)

    rectangles = []
    for first in sorted(cells):
        common = cells[first].intersection(*(cells.get(y, ()) for y in range(first+1, first+bands_needed)))
        if not common:
            continue
        ordered = np.array(sorted(common))
        for run in np.split(ordered, np.flatnonzero(np.diff(ordered) > 1) + 1):
            if len(run) * along_step >= .35:
                rectangles.append((len(run), int(run[0]), int(run[-1]), first))
    occupied = set()
    intervals = []
    for _, lo, hi, first in sorted(rectangles, reverse=True):
        columns = set(range(lo, hi+1))
        if occupied & columns:
            continue
        close = (along >= lo) & (along <= hi) & (height >= first) & (height < first+bands_needed)
        start, end = np.percentile(projected[close], (2, 98))
        lower, upper = np.percentile(heights[close], (5, 95))
        if end-start >= .35 and upper-lower >= settings.min_plane_height_metres:
            occupied.update(columns)
            intervals.append((start, end, upper-lower, np.count_nonzero(close).item(), len(set(views[close]))))
    return intervals


def _vertical_candidates(patches, camera_positions, bases, settings):
    samples, normals, views = _vertical_samples(patches, bases)
    if len(camera_positions) < 2:
        return []
    translations = np.asarray(camera_positions)
    separate = np.linalg.norm(translations[:, None] - translations[None, :], axis=2) >= .05
    if not separate.any():
        return []
    found = []
    rng = np.random.default_rng(42)
    for _ in range(8):
        if len(samples) < 24:
            break
        best_indices = np.empty(0, dtype=int)
        for index in rng.choice(len(samples), size=min(192, len(samples)), replace=False):
            normal = normals[index]
            position = samples[index, :2]
            distances = np.abs((samples[:, 0] - position[0])*normal[0] + (samples[:, 1] - position[1])*normal[1])
            normal_agrees = np.abs(normals[:, 0]*normal[0] + normals[:, 1]*normal[1]) >= .94
            indices = np.flatnonzero((distances <= settings.plane_tolerance_metres) & normal_agrees)
            if len(indices) > len(best_indices):
                best_indices = indices
                reference = normal
        if len(best_indices) < 24:
            break
        matching = samples[best_indices]
        matching_normals = normals[best_indices]
        signs = np.where(matching_normals @ reference < 0, -1, 1)
        normal = np.median(matching_normals * signs[:, None], axis=0)
        normal /= np.linalg.norm(normal)
        direction = np.array((-normal[1], normal[0]))
        origin = np.median(matching[:, :2] @ normal) * normal
        projected = (matching[:, :2] - origin) @ direction
        for start, end, height, support, view_count in _continuous_spans(
            projected, matching[:, 2], views[best_indices], separate, settings,
        ):
            found.append({
                "source": SOURCE, "start_metres": (origin+start*direction).tolist(),
                "end_metres": (origin+end*direction).tolist(), "height_span_metres": float(height),
                "support_voxels": support, "support_views": view_count,
            })
        keep = np.ones(len(samples), dtype=bool)
        keep[best_indices] = False
        samples, normals, views = samples[keep], normals[keep], views[keep]
    return found


def _measured_plan(points, bases):
    if points is None:
        return np.empty((0, 2))
    if len(points) > 100000:
        raise ValueError("Measured support accepts at most 100,000 independent points")
    points = np.asarray(points, dtype=np.float64)
    if not points.size:
        return np.empty((0, 2))
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all() or np.any(np.abs(points) > 10000):
        raise ValueError("Measured support must have shape (N, 3) and finite coordinates")
    return (points @ bases)[:, :2]


def _floorplan_svg(segments, local, measured):
    cloud = local[:, :2]
    endpoints = np.array([segment[key] for segment in segments for key in ("start_metres", "end_metres")]).reshape(-1, 2)
    evidence = np.concatenate((cloud, measured, endpoints))
    if len(evidence):
        low, high = evidence.min(axis=0), evidence.max(axis=0)
        x_scale = 796 / max(high[0]-low[0], .5)
        y_scale = 520 / max(high[1]-low[1], .5)
        scale = min(x_scale, y_scale)
    else:
        low, scale = np.zeros(2), 1.0

    def position(point):
        x, y = (point-low)*scale
        return 52+x, 140+y

    def dots(points):
        if len(points) > 6000:
            points = points[np.linspace(0, len(points)-1, 6000, dtype=int)]
        return "".join(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="1.3"/>' for x, y in map(position, points))

    lines = []
    for segment in segments:
        a, b = map(position, (segment["start_metres"], segment["end_metres"]))
        lines.append(f'<line x1="{a[0]:.2f}" y1="{a[1]:.2f}" x2="{b[0]:.2f}" y2="{b[1]:.2f}"/>')
    status = "Open model-inferred vertical surface segments" if segments else "No supported vertical-plane segments"
    measured_label = "Blue dots: recorded depth reference" if len(measured) else "Recorded depth reference unavailable"
    scale_metres = max((length for length in (.1, .25, .5, 1, 2, 5, 10, 25, 50) if length * scale <= 180), default=.1)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 720" role="img">'
        '<title>WalkMap open plan evidence</title><rect width="900" height="720" fill="#f5f8f8"/>'
        '<g fill="#172c34" font-family="sans-serif"><text x="52" y="37" font-size="24">Open plan evidence</text>'
        f'<text x="52" y="66">{status}. Unobserved boundaries remain unknown.</text>'
        f'<text x="52" y="90">{measured_label}. Gray dots: inferred depth projection.</text>'
        '<text x="52" y="111">Floor and ceiling are unclassified. Plan axes use the declared up direction.</text>'
        f'<text x="52" y="705">{scale_metres:g} m in anchor scale</text></g>'
        f'<g fill="#789198" opacity=".44">{dots(cloud)}</g>'
        f'<g fill="#2867cc" opacity=".72">{dots(measured)}</g>'
        f'<g stroke="#0d7f6a" stroke-width="4" stroke-dasharray="10 5">{"".join(lines)}</g>'
        f'<rect x="52" y="681" width="{scale_metres*scale:.2f}" height="3" fill="#172c34"/></svg>'
    )


def build_dense_surfaces(npz_path, frames_path, output_dir, settings=None, *, anchor_up=(0, 1, 0), measured_points=None):
    """Produce inferred model assets without changing recorded poses or observations."""
    frames_path, output_dir = Path(frames_path).resolve(), Path(output_dir)
    if output_dir.exists():
        raise FileExistsError(output_dir)
    settings = settings or DenseSettings()
    bases = _plan_axes(anchor_up)
    measured = _measured_plan(measured_points, bases)
    depth, confidence, ext, k = _parameters(npz_path)
    frames = _read_frames(frames_path, len(depth))
    stride = _grid_stride(depth.shape)
    patches, textures, per_frame, camera_positions = [], [], [], []
    for index, frame in enumerate(frames):
        jpeg, calibration = _native_photo(frame, frames_path.parent, ext[index])
        patch, counts = _frame_mesh(depth[index], confidence[index], ext[index], k[index], calibration, stride, settings)
        sequence = frame["sequence"]
        per_frame.append({"sequence": sequence, "native_image_size": list(calibration[:2]), **counts})
        if patch is None:
            continue
        patches.append({**patch, "sequence": sequence, "texture": f"texture-{sequence}.jpg"})
        textures.append(jpeg)
        camera_positions.append(frame["pose"][:3])
    vertices = sum(len(patch["vertices"])//3 for patch in patches)
    triangles = sum(len(patch["triangles"])//3 for patch in patches)
    if vertices > MAX_VERTICES or triangles > MAX_TRIANGLES:
        raise ValueError("Dense model exceeds the mesh output limits")
    cloud = np.array([value for patch in patches for value in patch["vertices"]]).reshape(-1, 3)
    segments = _vertical_candidates(patches, camera_positions, bases, settings)
    local = cloud @ bases
    plan = {"geometry_source": SOURCE, "segments": segments, "anchor_up": bases[:, 2].tolist(),
            "horizontal_axes": bases[:, :2].T.tolist(), "recorded_depth_reference_points": len(measured),
            "unobserved_boundaries": "unknown", "floor": "unclassified", "ceiling": "unclassified"}
    report = {
        "status": "ready" if patches else "no_supported_surface", "method": "pose_conditioned_dense_inference",
        "geometry_source": SOURCE, "frames": len(depth), "patches": len(patches), "stride": stride,
        "vertices": vertices, "triangles": triangles, "vertical_candidates": len(segments),
        "settings": asdict(settings), "provenance": per_frame,
    }
    _write_assets(output_dir, patches, textures, report)
    (output_dir / "floorplan.json").write_text(json.dumps(plan, allow_nan=False), encoding="utf-8")
    (output_dir / "floorplan.svg").write_text(_floorplan_svg(segments, local, measured), encoding="utf-8")
    return report
