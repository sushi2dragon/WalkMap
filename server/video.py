"""Bounded local preview video from durable, timestamped camera images."""

import json
import math
import os
import shutil
import subprocess
import threading
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from fastapi import HTTPException
from PIL import Image

MAX_VIDEO_BYTES = 64 * 1024 * 1024
MAX_CACHE_BYTES = 1024 * 1024 * 1024
MAX_TEMP_BYTES = 256 * 1024 * 1024
MAX_FRAMES = 3000
MAX_DURATION_SECONDS = 600


class VideoJobs:
    def __init__(self, store, inspection):
        self.store, self.inspection = store, inspection
        self.directory = store.path.parent / "video-cache"
        self.directory.mkdir(exist_ok=True)
        self.lock = threading.Lock()
        self.states = {}
        self.busy = False

    def paths(self, session_id):
        key = str(UUID(session_id))
        return self.directory / (key + ".mp4"), self.directory / (key + ".json")

    def status(self, session_id):
        summary = self.store.detail(session_id)
        count = summary["recorded_frames"]
        if not count:
            return {"status": "unavailable", "frame_count": 0, "reason": "No camera images were recorded in this capture"}
        video, timeline = self.paths(session_id)
        if video.is_file() and timeline.is_file():
            return {"status": "ready", "frame_count": count, "bytes": video.stat().st_size}
        with self.lock:
            if session_id in self.states and self.states[session_id]["status"] != "ready":
                return {**self.states[session_id], "frame_count": count}
        return {"status": "not_built", "frame_count": count,
                "reason": "Finish capture before building" if not summary["finished"] else "Sampled preview video can be built locally"}

    def start(self, session_id):
        state = self.status(session_id)
        if state["status"] in ("ready", "building"):
            return state
        if state["status"] == "unavailable":
            raise HTTPException(409, state["reason"])
        if not self.store.detail(session_id)["finished"]:
            raise HTTPException(409, "Finish capture before building video")
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise HTTPException(503, "Install FFmpeg and ffprobe on this receiver to build MP4; recorded JPEG frames remain viewable")
        with self.lock:
            if self.busy:
                raise HTTPException(409, "Another video build is running")
            self.busy = True
            self.states[session_id] = {"status": "building"}
        try:
            threading.Thread(target=self._run, args=(session_id,), daemon=True, name="walkmap-video").start()
        except RuntimeError as exc:
            with self.lock:
                self.busy = False
                self.states.pop(session_id, None)
            raise HTTPException(503, "Video worker could not start; retry the build") from exc
        return {"status": "building", "frame_count": state["frame_count"]}

    @staticmethod
    def command(args, timeout):
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise ValueError("Local video encoder failed; original images are preserved")
        return result.stdout

    def _run(self, session_id):
        try:
            self.build(session_id)
            state = {"status": "ready"}
        except (OSError, ValueError, subprocess.SubprocessError, HTTPException) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "Video build failed or timed out; recorded images are preserved"
            state = {"status": "error", "reason": reason}
        except Exception:
            state = {"status": "error", "reason": "Video build failed; recorded images are preserved"}
        finally:
            with self.lock:
                self.states[session_id] = state
                self.busy = False

    def build(self, session_id):
        rows = self.inspection.frame_rows(session_id)
        if not rows or len(rows) > MAX_FRAMES:
            raise ValueError("Preview supports 1–3000 recorded frames; individual images remain available")
        start = rows[0]["capture_timestamp_ns"]
        span = (rows[-1]["capture_timestamp_ns"] - start) / 1e9
        if span > MAX_DURATION_SECONDS or span < 0:
            raise ValueError("Preview supports at most 10 minutes of capture time")
        existing = sum(path.stat().st_size for path in self.directory.rglob("*") if path.is_file())
        if existing + MAX_TEMP_BYTES + MAX_VIDEO_BYTES > MAX_CACHE_BYTES:
            raise ValueError("Video cache quota reached; preserve or relocate existing previews before building more")
        if sum(row["jpeg_bytes"] for row in rows) > MAX_TEMP_BYTES:
            raise ValueError("Preview image input exceeds the 256 MiB temporary budget")
        target, sidecar = self.paths(session_id)
        with TemporaryDirectory(prefix="build-", dir=self.directory) as scratch:
            folder = Path(scratch)
            lines = ["ffconcat version 1.0"]
            shape, total = None, 0
            for index, row in enumerate(rows):
                packet = self.inspection.packet(session_id, row["sequence"])
                meta = packet["camera_frame"]
                current = (meta["width"], meta["height"], meta["rotation_degrees"])
                if shape is not None and shape != current:
                    raise ValueError("Image size or display rotation changed; inspect individual frames")
                shape = current
                image_path = folder / f"frame-{index:06d}.jpg"
                raw = self.inspection.packet(session_id, row["sequence"], image_bytes=True)
                with Image.open(BytesIO(raw)) as image:
                    rotated = image.rotate(-meta["rotation_degrees"], expand=True)
                    rotated.save(image_path, format="JPEG", quality=90)
                    rotated.close()
                total += image_path.stat().st_size
                if total > MAX_TEMP_BYTES:
                    raise ValueError("Rotated preview images exceed the temporary storage budget")
                duration = ((rows[index + 1]["capture_timestamp_ns"] - row["capture_timestamp_ns"]) / 1e9
                            if index + 1 < len(rows) else 0.2)
                if duration <= 0:
                    raise ValueError("Camera acquisition timestamps must increase")
                lines.extend([f"file '{image_path.name}'", "option framerate 1000", f"duration {duration:.9f}"])
            lines.extend([f"file 'frame-{len(rows)-1:06d}.jpg'", "option framerate 1000"])
            concat = folder / "frames.txt"
            concat.write_text("\n".join(lines) + "\n", encoding="utf-8")
            output = folder / "preview.mp4"
            self.command([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0",
                          "-i", str(concat), "-an", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-fps_mode", "vfr",
                          "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
                          "-video_track_timescale", "1000000", "-movflags", "+faststart", "-fs", str(MAX_VIDEO_BYTES), str(output)], 120)
            if not output.is_file() or output.stat().st_size >= MAX_VIDEO_BYTES:
                raise ValueError("Preview exceeds 64 MiB; individual frames remain viewable")
            probe = json.loads(self.command([shutil.which("ffprobe"), "-v", "error", "-select_streams", "v:0",
                                            "-show_entries", "frame=best_effort_timestamp_time", "-show_entries", "format=duration",
                                            "-of", "json", str(output)], 30))
            times = [float(frame["best_effort_timestamp_time"]) for frame in probe["frames"]]
            if len(times) != len(rows) + 1 or any(not math.isfinite(t) for t in times) or any(b <= a for a, b in zip(times, times[1:])):
                raise ValueError("Encoded frame order/count could not be verified; preview not published")
            entries = []
            for index, time in enumerate(times):
                row = rows[min(index, len(rows) - 1)]
                expected = (row["capture_timestamp_ns"] - start) / 1e9 if index < len(rows) else span + 0.2
                if abs(time - expected) > 0.01:
                    raise ValueError("Video presentation timing differs from recorded capture gaps")
                entries.append({"time_seconds": time, "sequence": row["sequence"], "capture_timestamp_ns": row["capture_timestamp_ns"]})
            manifest = {"frames": entries, "duration_seconds": float(probe["format"]["duration"]),
                        "rotation_applied": True, "sampled_preview": True, "source_frame_count": len(rows)}
            manifest_path = folder / "timeline.json"
            manifest_path.write_text(json.dumps(manifest, allow_nan=False), encoding="utf-8")
            os.replace(output, target)
            os.replace(manifest_path, sidecar)
