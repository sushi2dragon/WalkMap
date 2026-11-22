"""Read-only capture inspection, including older recordings without images."""

import base64
import json

from fastapi import HTTPException


class Inspection:
    def __init__(self, store):
        self.store = store

    def packet(self, session_id, sequence, *, image_bytes=False):
        with self.store.connection() as db:
            self.store.session(db, session_id)
            row = db.execute("SELECT body FROM packets WHERE session_id=? AND sequence=?", (session_id, sequence)).fetchone()
        if row is None:
            raise HTTPException(404, "Unknown packet")
        packet = json.loads(row[0])
        frame = packet.get("camera_frame")
        if image_bytes:
            if frame is None:
                raise HTTPException(404, "This packet has no recorded camera image")
            return base64.b64decode(frame["jpeg_base64"], validate=True)
        if frame:
            frame.pop("jpeg_base64", None)
        return packet

    def timeline(self, session_id, offset, limit):
        samples, scanned, more = [], 0, False
        with self.store.connection() as db:
            self.store.session(db, session_id)
            rows = db.execute("SELECT sequence, body FROM packets WHERE session_id=? AND sequence>=? ORDER BY sequence LIMIT ?", (session_id, offset, limit + 1))
            for row in rows:
                if len(samples) >= limit or (samples and scanned + len(row["body"]) > 32 * 1024 * 1024):
                    more = True
                    break
                scanned += len(row["body"])
                p = json.loads(row["body"])
                stats = {}
                for sensor in p.get("sensors", []):
                    name = sensor["type"]
                    if name not in stats and len(stats) >= 32:
                        continue
                    item = stats.setdefault(name, {"count": 0, "mean": [0.0] * len(sensor["values"])})
                    if len(item["mean"]) != len(sensor["values"]):
                        continue
                    item["count"] += 1
                    for i, value in enumerate(sensor["values"]):
                        item["mean"][i] += (value - item["mean"][i]) / item["count"]
                frame = p.get("camera_frame")
                wifi = p.get("wifi", [])
                samples.append({
                    "sequence": p["sequence"], "timestamp_ns": p["timestamp_ns"],
                    "capture_timestamp_ns": frame["capture_timestamp_ns"] if frame else None,
                    "frame_timestamp_ns": p.get("frame_timestamp_ns"), "pose": p.get("pose"),
                    "tracking": p.get("tracking", "NOT_AVAILABLE"), "source": p.get("source", "sensor_only"),
                    "point_count": len(p.get("points", [])), "has_image": frame is not None,
                    "sensor_stats": stats, "wifi": wifi[:64], "wifi_count": len(wifi),
                    "wifi_truncated": len(wifi) > 64,
                })
        return {"samples": samples, "has_more": more, "next_sequence": samples[-1]["sequence"] + 1 if samples else offset}

    def frame_rows(self, session_id, limit=3001):
        with self.store.connection() as db:
            self.store.session(db, session_id)
            return [dict(row) for row in db.execute(
                "SELECT sequence,capture_timestamp_ns,jpeg_bytes FROM camera_frames WHERE session_id=? ORDER BY sequence LIMIT ?",
                (session_id, limit),
            )]
