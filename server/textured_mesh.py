"""Triangulate same-packet depth observations and texture them with native JPEGs."""

import base64
import binascii
import json
from collections import Counter
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial import Delaunay, QhullError, cKDTree

MAX_PATCHES = 32
MAX_INPUT_POINTS = 100_000
MAX_PACKET_POINTS = 50_000
MAX_PACKETS = 10_000
MAX_JPEG_BYTES = 512 * 1024
MIN_TRIANGLE_AREA_METRES2 = 1e-7


class MeshLimitError(ValueError):
    """A bounded build operation exceeded its declared input budget."""


@dataclass(frozen=True)
class MeshSettings:
    min_confidence: float = 0.4
    min_depth_metres: float = 0.15
    max_depth_metres: float = 8.0
    max_edge_metres: float = 0.20
    max_depth_jump_metres: float = 0.12
    max_pixel_edge: float = 36.0
    spacing_multiplier: float = 3.0

    def __post_init__(self):
        if not all((
            0 <= self.min_confidence <= 1,
            0.01 <= self.min_depth_metres < self.max_depth_metres <= 20,
            0.01 <= self.max_edge_metres <= 0.5,
            0.01 <= self.max_depth_jump_metres <= 0.5,
            2 <= self.max_pixel_edge <= 100,
            1 <= self.spacing_multiplier <= 5,
        )):
            raise ValueError("Invalid bounded mesh settings")


def _calibration(packet):
    frame = packet["camera_frame"]
    width, height = frame["width"], frame["height"]
    if type(width) is not int or type(height) is not int or not (
        2 <= width <= 1280 and 2 <= height <= 1280 and width * height <= 1_228_800
    ):
        raise ValueError("Invalid recorded image size")
    intrinsics = np.asarray(frame["intrinsics"], dtype=np.float64)
    pose = np.asarray(packet["pose"], dtype=np.float64)
    if intrinsics.shape != (4,) or not np.isfinite(intrinsics).all():
        raise ValueError("Invalid recorded intrinsics")
    fx, fy, cx, cy = intrinsics
    if not (0 < fx <= 10000 and 0 < fy <= 10000 and 0 <= cx < width and 0 <= cy < height):
        raise ValueError("Invalid recorded intrinsics")
    if pose.shape != (7,) or not np.isfinite(pose).all() or np.any(np.abs(pose[:3]) > 10000):
        raise ValueError("Invalid recorded camera pose")
    quaternion = pose[3:]
    norm = np.linalg.norm(quaternion)
    if abs(norm - 1) > 0.01:
        raise ValueError("Camera orientation is not a unit quaternion")
    x, y, z, w = quaternion / norm
    rotation = np.array((
        (1 - 2 * (y*y + z*z), 2 * (x*y - w*z), 2 * (x*z + w*y)),
        (2 * (x*y + w*z), 1 - 2 * (x*x + z*z), 2 * (y*z - w*x)),
        (2 * (x*z - w*y), 2 * (y*z + w*x), 1 - 2 * (x*x + y*y)),
    ))
    return width, height, intrinsics, pose[:3], rotation


def _native_jpeg(frame, width, height):
    encoded = frame["jpeg_base64"]
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_JPEG_BYTES + 2) // 3):
        raise ValueError("Invalid recorded JPEG payload size")
    jpeg = base64.b64decode(encoded, validate=True)
    if len(jpeg) > MAX_JPEG_BYTES:
        raise ValueError("Recorded JPEG exceeds 512 KiB")
    with Image.open(BytesIO(jpeg)) as image:
        if (
            image.format != "JPEG" or image.size != (width, height) or image.mode not in ("RGB", "L")
            or image.getexif().get(274, 1) != 1
        ):
            raise ValueError("Recorded JPEG disagrees with image metadata")
        image.load()
    return jpeg


def _project(packet, calibration, settings, counts):
    width, height, (fx, fy, cx, cy), translation, rotation = calibration
    observations = np.asarray(packet["points"], dtype=np.float64)
    if (
        observations.ndim != 2 or observations.shape[1] != 4
        or not np.isfinite(observations).all()
        or np.any(np.abs(observations[:, :3]) > 10000)
        or np.any((observations[:, 3] < 0) | (observations[:, 3] > 1))
    ):
        raise ValueError("Invalid depth points")
    xyz = observations[observations[:, 3] >= settings.min_confidence, :3]
    counts["points_below_confidence"] += len(observations) - len(xyz)
    camera = (xyz - translation) @ rotation
    depth = -camera[:, 2]
    visible = (depth >= settings.min_depth_metres) & (depth <= settings.max_depth_metres)
    counts["points_outside_depth_range"] += np.count_nonzero(~visible).item()
    xyz, camera, depth = xyz[visible], camera[visible], depth[visible]
    pixels = np.column_stack((cx + fx * camera[:, 0] / depth, cy - fy * camera[:, 1] / depth))
    inside = ((pixels[:, 0] >= -0.5) & (pixels[:, 0] < width - 0.5)
              & (pixels[:, 1] >= -0.5) & (pixels[:, 1] < height - 0.5))
    counts["points_outside_image"] += np.count_nonzero(~inside).item()
    xyz, pixels, depth = xyz[inside], pixels[inside], depth[inside]
    near_first = np.argsort(depth, kind="stable")
    # At most one observation per texel. An opaque JPEG can only color its nearest depth.
    texels = np.floor(pixels[near_first] + 0.5).astype(np.int32)
    _, first = np.unique(texels, axis=0, return_index=True)
    chosen = near_first[first]
    counts["points_sharing_texel"] += len(depth) - len(chosen)
    return xyz[chosen], pixels[chosen], depth[chosen]


def _triangulate(xyz, pixels, depth, settings, counts):
    if len(xyz) < 3:
        return np.empty((0, 3), dtype=np.int32)
    try:
        faces = Delaunay(pixels).simplices.copy()
    except QhullError:
        counts["untriangulable_patches"] += 1
        return np.empty((0, 3), dtype=np.int32)
    nearest, _ = cKDTree(pixels).query(pixels, k=2)
    pixel_limit = min(settings.max_pixel_edge, max(3.0, float(np.median(nearest[:, 1])) * settings.spacing_multiplier))
    counts["candidate_triangles"] += len(faces)
    for points, limit, name in (
        (pixels, pixel_limit, "triangles_exceeding_pixel_gap"),
        (xyz, settings.max_edge_metres, "triangles_exceeding_world_edge"),
        (depth[:, None], settings.max_depth_jump_metres, "triangles_crossing_depth_jump"),
    ):
        corners = points[faces]
        edges = corners - np.roll(corners, 1, axis=1)
        keep = np.all(np.sum(edges**2, axis=2) <= limit**2, axis=1)
        counts[name] += np.count_nonzero(~keep).item()
        faces = faces[keep]
    corners = xyz[faces]
    area = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1) / 2
    image_corners = pixels[faces]
    edge1, edge2 = image_corners[:, 1] - image_corners[:, 0], image_corners[:, 2] - image_corners[:, 0]
    signed_area = edge1[:, 0] * edge2[:, 1] - edge1[:, 1] * edge2[:, 0]
    keep = (area >= MIN_TRIANGLE_AREA_METRES2) & (np.abs(signed_area) >= .1)
    counts["degenerate_triangles"] += np.count_nonzero(~keep).item()
    faces = faces[keep]
    # Image Y points down. Reverse image-CCW faces so front faces face the camera.
    reverse = signed_area[keep] > 0
    faces[reverse] = faces[reverse][:, [0, 2, 1]]
    return faces


def _write_assets(output_dir, patches, textures, report):
    output_dir.mkdir(exist_ok=False)
    with (output_dir / "model.obj").open("w", encoding="ascii") as obj, (
        output_dir / "model.mtl"
    ).open("w", encoding="ascii") as mtl:
        obj.write(f"# WalkMap {report['method']} textured patches in metres\nmtllib model.mtl\n")
        start = 1
        for patch, jpeg in zip(patches, textures):
            material = "packet_" + str(patch["sequence"])
            texture = patch["texture"]
            (output_dir / texture).write_bytes(jpeg)
            mtl.write(f"newmtl {material}\nKd 1 1 1\nmap_Kd {texture}\n\n")
            obj.write(f"g {material}\nusemtl {material}\n")
            for row in np.reshape(patch["vertices"], (-1, 3)):
                obj.write("v " + " ".join(f"{value:.10g}" for value in row) + "\n")
            for row in np.reshape(patch["uvs"], (-1, 2)):
                obj.write("vt " + " ".join(f"{value:.10g}" for value in row) + "\n")
            for face in np.reshape(patch["triangles"], (-1, 3)):
                obj.write("f " + " ".join(f"{index + start}/{index + start}" for index in face) + "\n")
            start += len(patch["vertices"]) // 3
    (output_dir / "mesh.json").write_text(
        json.dumps({"patches": patches, "report": report}, separators=(",", ":"), allow_nan=False),
        encoding="utf-8",
    )


def build_textured_mesh(packets, output_dir, settings=None, *, source="arcore_depth"):
    """Build bounded independent patches from one declared geometry source."""
    output_dir = Path(output_dir)
    if output_dir.exists():
        raise FileExistsError(output_dir)
    methods = {
        "arcore_depth": "same_packet_anchored_depth_jpeg",
        "video_multiview": "multiview_geometry_with_source_jpeg",
    }
    if source not in methods:
        raise ValueError("Unsupported mesh geometry source")
    settings = settings or MeshSettings()
    counts = Counter(dict.fromkeys((
        "packets_considered", "eligible_packets", "invalid_packets", "input_points",
        "points_below_confidence", "points_outside_depth_range", "points_outside_image",
        "points_sharing_texel", "untriangulable_patches", "candidate_triangles",
        "triangles_exceeding_pixel_gap", "triangles_exceeding_world_edge",
        "triangles_crossing_depth_jump", "degenerate_triangles", "triangles_duplicate", "vertices", "triangles",
    ), 0))
    patches, textures, provenance = [], [], []
    seen = set()
    supported_triangles = set()
    for packet in packets:
        counts["packets_considered"] += 1
        if counts["packets_considered"] > MAX_PACKETS:
            raise MeshLimitError("Mesh build accepts at most 10,000 packets")
        if (
            packet.get("source") != source or packet.get("tracking") != "TRACKING"
            or packet.get("coordinate_system") != "anchor_y_up" or not packet.get("camera_frame")
            or not packet.get("points")
        ):
            continue
        counts["eligible_packets"] += 1
        points = len(packet["points"])
        counts["input_points"] += points
        if counts["eligible_packets"] > MAX_PATCHES or points > MAX_PACKET_POINTS or counts["input_points"] > MAX_INPUT_POINTS:
            raise MeshLimitError("Mesh accepts 32 eligible packets, 50,000 points per packet and 100,000 points total")
        try:
            sequence = packet["sequence"]
            if type(sequence) is not int or not 0 <= sequence <= 2**53 - 1 or sequence in seen:
                raise ValueError("Invalid or duplicate mesh packet sequence")
            calibration = _calibration(packet)
            width, height = calibration[:2]
            jpeg = _native_jpeg(packet["camera_frame"], width, height)
            xyz, pixels, depth = _project(packet, calibration, settings, counts)
        except (KeyError, TypeError, ValueError, OSError, binascii.Error, Image.DecompressionBombError):
            counts["invalid_packets"] += 1
            continue
        seen.add(sequence)
        faces = _triangulate(xyz, pixels, depth, settings, counts)
        first_faces = []
        for face in faces:
            # Ignore winding and local indices. Keep the first supported texture
            # for an exact face without snapping nearby observations together.
            key = frozenset(map(tuple, xyz[face].tolist()))
            if key in supported_triangles:
                counts["triangles_duplicate"] += 1
            else:
                supported_triangles.add(key)
                first_faces.append(face)
        if not first_faces:
            continue
        vertices, mapping = np.unique(first_faces, return_inverse=True)
        uvs = (pixels[vertices] + 0.5) / (width, height)
        uvs[:, 1] = 1 - uvs[:, 1]
        patches.append({
            "sequence": sequence,
            "texture": f"texture-{sequence}.jpg",
            "vertices": xyz[vertices].ravel().tolist(),
            "uvs": uvs.ravel().tolist(),
            "triangles": mapping.ravel().tolist(),
        })
        textures.append(jpeg)
        counts["vertices"] += len(vertices)
        counts["triangles"] += len(first_faces)
        provenance.append({
            "sequence": sequence, "width": width, "height": height,
            "frame_timestamp_ns": packet.get("frame_timestamp_ns"),
            "depth_timestamp_ns": packet.get("depth_timestamp_ns"),
            "image_timestamp_ns": packet["camera_frame"].get("image_timestamp_ns"),
        })
    report = {
        "status": "ready" if patches else "no_supported_surface",
        "method": methods[source],
        "geometry_source": source,
        "settings": asdict(settings),
        **counts,
        "patches": len(patches),
        "provenance": provenance,
    }
    _write_assets(output_dir, patches, textures, report)
    return report
