"""Georeferenced mesh and exported texture coordinates on controlled frames."""

import base64
import copy
import json
import math
import unittest
from io import BytesIO
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from server.textured_mesh import MeshLimitError, MeshSettings, build_textured_mesh


def packet(pixels, *, width=64, height=48, focal=300, rotated=False, sequence=4):
    cx, cy = width / 2, height / 2
    image = Image.new("RGB", (width, height))
    for y, x in product(range(height), range(width)):
        image.putpixel((x, y), (x * 255 // width, y * 255 // height, 120))
    buffer = BytesIO()
    image.save(buffer, "JPEG")
    tx, ty, tz = (1.2, -0.3, 2.1) if rotated else (0, 0, 0)
    pose = [tx, ty, tz, 0, math.sqrt(0.5) if rotated else 0, 0, math.sqrt(0.5) if rotated else 1]
    points = []
    for u, v, depth, confidence in pixels:
        x, y, z = (u - cx) * depth / focal, (cy - v) * depth / focal, -depth
        if rotated:
            x, z = z, -x
        points.append([x + tx, y + ty, z + tz, confidence])
    return {
        "sequence": sequence, "source": "arcore_depth", "tracking": "TRACKING",
        "coordinate_system": "anchor_y_up", "pose": pose,
        "frame_timestamp_ns": 201, "depth_timestamp_ns": 199,
        "points": points, "camera_frame": {
            "jpeg_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
            "width": width, "height": height, "intrinsics": [focal, focal, cx, cy],
            "rotation_degrees": 90, "image_timestamp_ns": 200,
        },
    }


def rows(flat, count):
    return [flat[index:index + count] for index in range(0, len(flat), count)]


class TexturedMeshTests(unittest.TestCase):
    def test_obj_indices_and_materials_reference_correct_patch(self):
        first = packet([(20, 15, 2, .9), (30, 15, 2, .9), (20, 25, 2, .9)], sequence=7)
        second = packet([(20, 15, 2, .9), (30, 15, 2, .9), (20, 25, 2, .9)], sequence=9, rotated=True)
        with TemporaryDirectory() as directory:
            output = Path(directory) / "mesh"
            build_textured_mesh([first, second], output)
            data = json.loads((output / "mesh.json").read_text())
            xyz, uv, faces = [], [], {}
            material = None
            for line in (output / "model.obj").read_text().splitlines():
                fields = line.split()
                if not fields:
                    continue
                if fields[0] == "v":
                    xyz.append(tuple(map(float, fields[1:])))
                elif fields[0] == "vt":
                    uv.append(tuple(map(float, fields[1:])))
                elif fields[0] == "usemtl":
                    material = fields[1]
                elif fields[0] == "f":
                    faces.setdefault(material, []).append([tuple(map(int, part.split("/"))) for part in fields[1:]])
            self.assertEqual(set(faces), {"packet_7", "packet_9"})
            for part in data["patches"]:
                expected_xyz = rows(part["vertices"], 3)
                expected_uv = rows(part["uvs"], 2)
                actual = faces["packet_" + str(part["sequence"])]
                for face, local in zip(actual, rows(part["triangles"], 3), strict=True):
                    for (vertex, texel), index in zip(face, local, strict=True):
                        for value, expected in zip(xyz[vertex - 1], expected_xyz[index], strict=True):
                            self.assertAlmostEqual(value, expected, places=8)
                        for value, expected in zip(uv[texel - 1], expected_uv[index], strict=True):
                            self.assertAlmostEqual(value, expected, places=8)

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def mesh(self, observations, settings=None, folder="mesh", **kwargs):
        output = self.directory / folder
        report = build_textured_mesh(observations, output, settings, **kwargs)
        data = json.loads((output / "mesh.json").read_text(encoding="utf-8"))
        self.assertEqual(data["report"], report)
        return output, data["patches"], report

    def test_exact_uv_for_native_corners_with_rotated_translated_pose(self):
        pixels = [(0, 0, 1, .9), (15, 0, 1, .9), (0, 15, 1, .9), (15, 15, 1, .9)]
        sample = packet(pixels, width=16, height=16, focal=200, rotated=True)
        before = copy.deepcopy(sample)
        output, patches, report = self.mesh([sample])
        self.assertEqual(sample, before)
        self.assertEqual((report["patches"], report["vertices"], report["triangles"]), (1, 4, 2))
        [patch] = patches
        self.assertEqual(patch["sequence"], 4)
        verts, uvs = rows(patch["vertices"], 3), rows(patch["uvs"], 2)
        self.assertEqual({tuple(vertex) for vertex in verts}, {tuple(point[:3]) for point in sample["points"]})
        for vertex, uv in zip(verts, uvs):
            u, v, *_ = pixels[[p[:3] for p in sample["points"]].index(vertex)]
            self.assertAlmostEqual(uv[0], (u + .5) / 16)
            self.assertAlmostEqual(uv[1], 1 - (v + .5) / 16)
        for face in rows(patch["triangles"], 3):
            a, b, c = (verts[index] for index in face)
            # A camera pointing along world -X sees faces with positive X normals.
            normal_x = (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1])
            self.assertGreater(normal_x, 0)
        self.assertEqual((output / patch["texture"]).read_bytes(), base64.b64decode(sample["camera_frame"]["jpeg_base64"]))
        obj = (output / "model.obj").read_text()
        mtl = (output / "model.mtl").read_text()
        self.assertIn("mtllib model.mtl", obj)
        self.assertIn("usemtl packet_4", obj)
        self.assertIn("map_Kd texture-4.jpg", mtl)
        for obj_line, face in zip((line for line in obj.splitlines() if line.startswith("f ")), rows(patch["triangles"], 3)):
            self.assertEqual(obj_line[2:].split(), [f"{index+1}/{index+1}" for index in face])

    def test_no_delaunay_bridge_across_unsampled_pixels(self):
        pixels = [(x, y, 1, .9) for x, y in product([6, 8, 10, 35, 37, 39], [18, 20, 22])]
        sample = packet(pixels)
        _, [patch], report = self.mesh([sample])
        self.assertGreater(report["triangles_exceeding_pixel_gap"], 0)
        self.assertEqual(report["triangles"], 16)
        uvs = rows(patch["uvs"], 2)
        for face in rows(patch["triangles"], 3):
            self.assertEqual(len({uvs[index][0] < .4 for index in face}), 1)

    def test_depth_edges_and_confidence_exclude_bad_triangles(self):
        pixels = [(x, y, 1 if x < 31 else 1.16, .9) for x, y in product(range(26, 37, 2), [18, 20, 22])]
        sample = packet(pixels + [(1, 1, 1, .1)])
        _, [patch], report = self.mesh([sample])
        self.assertEqual(report["points_below_confidence"], 1)
        self.assertGreater(report["triangles_crossing_depth_jump"], 0)
        vertices = rows(patch["vertices"], 3)
        for face in rows(patch["triangles"], 3):
            self.assertEqual(len({vertices[index][2] for index in face}), 1)
        wide_points = packet([(18, 18, 1, .9), (20, 18, 1, .9), (18, 20, 1, .9)], focal=40)
        _, patches, report = self.mesh([wide_points], MeshSettings(max_edge_metres=0.025), folder="wide")
        self.assertEqual(patches, [])
        self.assertEqual(report["triangles_exceeding_world_edge"], 1)

    def test_invalid_or_unpaired_calibration_does_not_export_texture(self):
        sample = packet([(10, 10, 1, .9), (14, 10, 1, .9), (10, 14, 1, .9)])
        absent = {**sample, "camera_frame": None}
        invalid = {**sample, "pose": [0, 0, 0, 0, 0, 0, .5]}
        invalid_intrinsics = {**sample, "camera_frame": {**sample["camera_frame"], "intrinsics": [0, 100, 32, 24]}}
        output, patches, report = self.mesh([absent, invalid, invalid_intrinsics])
        self.assertEqual(patches, [])
        self.assertEqual(report["status"], "no_supported_surface")
        self.assertEqual(report["invalid_packets"], 2)
        self.assertEqual(list(output.glob("*.jpg")), [])
        with self.assertRaises(FileExistsError):
            build_textured_mesh([sample], output)

    def test_packet_budget_refuses_partial_surface(self):
        sample = packet([(10, 10, 1, .9), (14, 10, 1, .9), (10, 14, 1, .9)])
        output = self.directory / "over-budget"
        with self.assertRaises(MeshLimitError):
            build_textured_mesh(({**sample, "sequence": n} for n in range(33)), output)
        self.assertFalse(output.exists())

    def test_depth_and_video_geometry_remain_separate(self):
        sample = packet([(10, 10, 1, .9), (14, 10, 1, .9), (10, 14, 1, .9)])
        video = {**sample, "source": "video_multiview", "sequence": 5, "depth_timestamp_ns": None}
        _, patches, report = self.mesh([sample, video])
        self.assertEqual([patch["sequence"] for patch in patches], [4])
        self.assertEqual(report["geometry_source"], "arcore_depth")
        _, patches, report = self.mesh([sample, video], folder="video", source="video_multiview")
        self.assertEqual([patch["sequence"] for patch in patches], [5])
        self.assertEqual(report["geometry_source"], "video_multiview")
        self.assertIsNone(report["provenance"][0]["depth_timestamp_ns"])

    def test_exact_duplicate_faces_keep_first_texture_without_merging_nearby_faces(self):
        first_pixels = [(10, 10, 1, .9), (14, 10, 1, .9), (10, 14, 1, .9)]
        other_pixels = [(46, 30, 1, .9), (50, 30, 1, .9), (46, 34, 1, .9)]
        first = packet(first_pixels, sequence=4)
        second = packet(other_pixels + first_pixels[::-1], sequence=5)
        buffer = BytesIO()
        Image.new("RGB", (64, 48), "blue").save(buffer, "JPEG")
        second["camera_frame"]["jpeg_base64"] = base64.b64encode(buffer.getvalue()).decode("ascii")
        nearby = packet([(u, v, 1.00001, confidence) for u, v, _, confidence in first_pixels], sequence=6)
        output, patches, report = self.mesh([first, second, nearby])
        self.assertEqual(report["triangles_duplicate"], 1)
        self.assertEqual((report["triangles"], report["vertices"]), (3, 9))
        self.assertEqual([patch["sequence"] for patch in patches], [4, 5, 6])
        for patch, expected in zip(patches, (first["points"], second["points"][:3], nearby["points"])):
            self.assertEqual(set(patch["triangles"]), {0, 1, 2})
            self.assertEqual({tuple(vertex) for vertex in rows(patch["vertices"], 3)},
                             {tuple(point[:3]) for point in expected})
        self.assertEqual((output / "texture-4.jpg").read_bytes(),
                         base64.b64decode(first["camera_frame"]["jpeg_base64"]))
        self.assertEqual((output / "texture-5.jpg").read_bytes(), buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
