"""Exercise durable camera packets and sampled previews through authenticated routes."""

import base64
import copy
import json
import shutil
import subprocess
import time
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from server.app import create_app
from server.video import VideoJobs

TOKEN = "local-recording-fixture-token"
AUTH = {"Authorization": "Bearer " + TOKEN}
SECOND = 1_000_000_000
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def image_bytes(color, kind="JPEG"):
    result = BytesIO()
    with Image.new("RGB", (32, 20), color) as image:
        image.save(result, format=kind)
    return result.getvalue()


def camera_packet(sequence, captured, image, *, assembly=None):
    return {
        "sequence": sequence, "timestamp_ns": captured + 23 if assembly is None else assembly,
        "tracking": "TRACKING", "source": "arcore_sparse", "coordinate_system": "anchor_y_up",
        "pose": [sequence, 0, 0, 0, 0, 0, 1],
        "points": [[1, 2, -3, .8]] if sequence == 0 else [],
        "frame_timestamp_ns": 14_000 + sequence,
        "camera_frame": {
            "jpeg_base64": base64.b64encode(image).decode("ascii"),
            "width": 32, "height": 20, "intrinsics": [24, 26, 16, 10],
            "image_timestamp_ns": 80_000 + sequence, "capture_timestamp_ns": captured,
            "android_camera_timestamp_ns": 16_000 + sequence, "rotation_degrees": 90,
        },
    }


class RecordingTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.client = TestClient(create_app(self.directory, TOKEN), headers=AUTH)
        self.addCleanup(self.client.close)
        session = self.client.post("/api/sessions", json={"device": {"camera_recording": True}})
        self.assertEqual(session.status_code, 201, session.text)
        self.path = "/api/sessions/" + session.json()["id"]
        self.jpeg = image_bytes((250, 12, 12))

    def ingest(self, packet, *, code=200):
        response = self.client.post(self.path + "/packets", json=packet)
        self.assertEqual(response.status_code, code, response.text)
        return response.json()

    def finish(self):
        response = self.client.post(self.path + "/finish")
        self.assertEqual(response.status_code, 200, response.text)

    def video_state(self, desired):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            response = self.client.get(self.path + "/video")
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            if result["status"] != "building":
                self.assertEqual(result["status"], desired, result)
                return result
            time.sleep(.05)
        self.fail(f"Video did not reach {desired!r} after 25 seconds")

    def test_exact_image_packet_and_paginated_timeline(self):
        packet = camera_packet(0, SECOND, self.jpeg)
        packet["sensors"] = [
            {"type": "accelerometer", "timestamp_ns": 12, "values": [0, 9, 2]},
            {"type": "accelerometer", "timestamp_ns": 13, "values": [2, 11, 4]},
        ]
        packet["wifi"] = [{"bssid_hash": "a" * 64, "rssi": -42, "frequency": 2412, "age_ms": 5}]
        self.ingest(packet)
        self.ingest({"sequence": 1, "timestamp_ns": SECOND + 30})
        self.assertEqual(self.client.get(self.path + "/frames/0").content, self.jpeg)
        self.assertEqual(self.client.get(self.path + "/frames/0").headers["content-type"], "image/jpeg")
        self.assertEqual(self.client.get(self.path + "/frames/1").status_code, 404)
        self.assertEqual(self.client.get(self.path + "/packets/2").status_code, 404)
        expected = copy.deepcopy(packet)
        del expected["camera_frame"]["jpeg_base64"]
        self.assertEqual(self.client.get(self.path + "/packets/0").json(), expected)
        first = self.client.get(self.path + "/timeline?limit=1").json()
        self.assertTrue(first["has_more"])
        self.assertEqual(first["next_sequence"], 1)
        sample = first["samples"][0]
        self.assertEqual(
            {key: sample[key] for key in ("sequence", "timestamp_ns", "frame_timestamp_ns",
                                          "pose", "tracking", "source", "wifi")},
            {key: packet[key] for key in ("sequence", "timestamp_ns", "frame_timestamp_ns",
                                          "pose", "tracking", "source", "wifi")},
        )
        self.assertEqual(sample["capture_timestamp_ns"], SECOND)
        self.assertEqual(sample["point_count"], 1)
        self.assertTrue(sample["has_image"])
        self.assertEqual(sample["sensor_stats"], {"accelerometer": {"count": 2, "mean": [1, 10, 3]}})
        second = self.client.get(self.path + "/timeline?offset=1&limit=1").json()
        self.assertFalse(second["has_more"])
        self.assertEqual(second["next_sequence"], 2)
        self.assertFalse(second["samples"][0]["has_image"])

    def test_auth_and_older_capture_no_video(self):
        routes = [("GET", path) for path in ("/timeline", "/packets/0", "/frames/0", "/video",
                                              "/video/file", "/video/timeline")]
        routes.append(("POST", "/video"))
        with TestClient(create_app(self.directory, TOKEN)) as anonymous:
            for method, suffix in routes:
                with self.subTest(method=method, route=suffix):
                    self.assertEqual(anonymous.request(method, self.path + suffix).status_code, 401)
                    wrong = anonymous.request(method, self.path + suffix, headers={
                        "Authorization": "Bearer wrong",
                    })
                    self.assertEqual(wrong.status_code, 401)
        self.ingest({"sequence": 0, "timestamp_ns": SECOND})
        self.finish()
        result = self.client.get(self.path + "/video").json()
        self.assertEqual((result["status"], result["frame_count"]), ("unavailable", 0))
        self.assertEqual(self.client.post(self.path + "/video").status_code, 409)
        self.assertEqual(self.client.get(self.path + "/video/file").status_code, 409)

    def test_invalid_images_provenance_and_future_acquisition_do_not_consume_sequence(self):
        valid = camera_packet(0, SECOND, self.jpeg)
        invalid = {
            "bad base64": {"jpeg_base64": "not/base64!"},
            "non JPEG": {"jpeg_base64": base64.b64encode(image_bytes("red", "PNG")).decode("ascii")},
            "truncated JPEG": {"jpeg_base64": base64.b64encode(self.jpeg[:-20]).decode("ascii")},
            "dimension mismatch": {"width": 31},
            "future acquisition": {"capture_timestamp_ns": valid["timestamp_ns"] + 1},
            "intrinsics outside image": {"intrinsics": [24, 26, 32, 10]},
        }
        for label, overrides in invalid.items():
            with self.subTest(label=label):
                self.ingest({**valid, "camera_frame": {**valid["camera_frame"], **overrides}}, code=422)
        self.ingest({"source": "sensor_only", "sequence": 0, "timestamp_ns": SECOND + 23,
                     "camera_frame": valid["camera_frame"]}, code=422)
        self.ingest({**valid, "pose": None}, code=422)
        self.ingest({**valid, "frame_timestamp_ns": None}, code=422)
        self.assertEqual(self.client.get(self.path).json()["packets"], 0)
        self.ingest(valid)

    def test_retries_preserve_one_durable_index_and_monotonic_acquisition(self):
        packet = camera_packet(0, SECOND, self.jpeg)
        body = json.dumps(packet, separators=(",", ":")).encode()
        endpoint = self.path + "/packets"
        content_type = {"Content-Type": "application/json"}
        result = self.client.post(endpoint, content=body, headers=content_type)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["duplicate"])

        with TestClient(create_app(self.directory, TOKEN), headers=AUTH) as restarted:
            retry = restarted.post(endpoint, content=body, headers=content_type)
            self.assertEqual(retry.status_code, 200, retry.text)
            self.assertTrue(retry.json()["duplicate"])
            reencoded = restarted.post(endpoint, content=body + b" ", headers=content_type)
            self.assertEqual(reencoded.status_code, 409, reencoded.text)
            state = restarted.get(self.path).json()
            self.assertEqual((state["recorded_frames"], state["recorded_jpeg_bytes"]), (1, len(self.jpeg)))
            self.assertEqual(restarted.get(self.path + "/frames/0").content, self.jpeg)
        for old_time in (SECOND - 1, SECOND):
            self.ingest(camera_packet(1, old_time, self.jpeg), code=409)
        paused = camera_packet(1, SECOND + 1, self.jpeg)
        paused.update(tracking="PAUSED", pose=None)
        self.ingest(paused)
        state = self.client.get(self.path).json()
        self.assertEqual((state["recorded_frames"], state["recorded_jpeg_bytes"]), (2, 2 * len(self.jpeg)))
        self.assertIsNone(self.client.get(self.path + "/timeline").json()["samples"][1]["pose"])

    @unittest.skipUnless(FFMPEG and FFPROBE, "Real preview proof requires FFmpeg and ffprobe")
    def test_real_preview_preserves_acquisition_gaps_order_and_rotation(self):
        colors = [(245, 10, 10), (10, 245, 10), (10, 10, 245)]
        captures = [SECOND, SECOND + 127_000_000, SECOND + 683_000_000]
        # Assembly delay intentionally changes the gaps to expose use of the wrong clock.
        assemblies = [2 * SECOND, 2 * SECOND + 213_000_000, 2 * SECOND + 367_000_000]
        self.ingest(camera_packet(0, captures[0], image_bytes(colors[0]), assembly=assemblies[0]))
        self.ingest({"sequence": 1, "timestamp_ns": 2 * SECOND + 1})
        for sequence, capture, color, assembly in zip((2, 3), captures[1:], colors[1:], assemblies[1:]):
            self.ingest(camera_packet(sequence, capture, image_bytes(color), assembly=assembly))
        self.assertEqual(self.client.post(self.path + "/video").status_code, 409)
        self.finish()
        launched = self.client.post(self.path + "/video")
        self.assertEqual(launched.status_code, 202, launched.text)
        self.assertEqual(self.video_state("ready")["frame_count"], 3)
        response = self.client.get(self.path + "/video/file")
        self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "")
        self.assertEqual(response.headers["content-type"], "video/mp4")
        output = self.directory / "test-preview.mp4"
        output.write_bytes(response.content)
        probe = json.loads(subprocess.check_output([
            FFPROBE, "-v", "error", "-show_streams", "-show_frames", "-show_format",
            "-of", "json", str(output),
        ], timeout=20))
        self.assertEqual([stream["codec_type"] for stream in probe["streams"]], ["video"])
        stream = probe["streams"][0]
        self.assertEqual((stream["width"], stream["height"]), (20, 32))
        presentation = [float(frame["best_effort_timestamp_time"]) for frame in probe["frames"]]
        sidecar = self.client.get(self.path + "/video/timeline").json()
        self.assertEqual([frame["time_seconds"] for frame in sidecar["frames"]], presentation)
        self.assertEqual(sidecar["duration_seconds"], float(probe["format"]["duration"]))
        self.assertEqual([frame["sequence"] for frame in sidecar["frames"]], [0, 2, 3, 3])
        self.assertEqual([frame["capture_timestamp_ns"] for frame in sidecar["frames"]], captures + captures[-1:])
        for observed, expected in zip(presentation, (0, .127, .683, .883), strict=True):
            self.assertAlmostEqual(observed, expected, delta=.01)
        decoded = subprocess.check_output([
            FFMPEG, "-v", "error", "-i", str(output), "-fps_mode", "passthrough",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ], timeout=20)
        frame_bytes = 20 * 32 * 3
        self.assertEqual(len(decoded), 4 * frame_bytes)
        dominant = [max(range(3), key=lambda channel: decoded[base + channel])
                    for base in range(0, len(decoded), frame_bytes)]
        self.assertEqual(dominant, [0, 1, 2, 2])
        self.assertEqual(self.client.get(self.path + "/frames/0").content, image_bytes(colors[0]))

    @unittest.skipUnless(FFMPEG and FFPROBE, "Encoder path requires FFmpeg and ffprobe")
    def test_missing_cache_rebuilds_and_worker_start_failure_releases_slot(self):
        self.ingest(camera_packet(0, SECOND, self.jpeg))
        self.finish()
        with patch("server.video.threading.Thread") as worker:
            worker.return_value.start.side_effect = RuntimeError("thread unavailable")
            self.assertEqual(self.client.post(self.path + "/video").status_code, 503)
        self.assertEqual(self.client.post(self.path + "/video").status_code, 202)
        self.video_state("ready")
        # Cache relocation must not leave the in-memory ready state authoritative.
        for cached in (self.directory / "video-cache").iterdir():
            cached.unlink()
        self.assertEqual(self.client.get(self.path + "/video").json()["status"], "not_built")
        self.assertEqual(self.client.get(self.path + "/video/file").status_code, 409)
        self.assertEqual(self.client.get(self.path + "/video/timeline").status_code, 409)
        self.assertEqual(self.client.post(self.path + "/video").status_code, 202)
        self.video_state("ready")
        self.assertEqual(self.client.get(self.path + "/frames/0").content, self.jpeg)

    @unittest.skipUnless(FFMPEG and FFPROBE, "Encoder path requires FFmpeg and ffprobe")
    def test_encoder_failure_and_cache_quota_keep_durable_jpeg(self):
        self.ingest(camera_packet(0, SECOND, self.jpeg))
        self.finish()
        cases = (
            (patch.object(VideoJobs, "command", side_effect=ValueError("Local video encoder failed")),
             "Local video encoder failed"),
            (patch("server.video.MAX_CACHE_BYTES", 1), "quota"),
        )
        for failure, reason in cases:
            with self.subTest(reason=reason), failure:
                launched = self.client.post(self.path + "/video")
                self.assertEqual(launched.status_code, 202, launched.text)
                result = self.video_state("error")
                self.assertIn(reason, result["reason"])
                self.assertLess(len(result["reason"]), 300)
                self.assertEqual(self.client.get(self.path + "/frames/0").content, self.jpeg)
                self.assertEqual(self.client.get(self.path + "/video/file").status_code, 409)
                self.assertEqual(list((self.directory / "video-cache").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
