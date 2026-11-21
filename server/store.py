"""Transactional local storage for packet acknowledgement and derived data."""

import hashlib
import json
import math
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

VOXEL_METRES = 0.05
MIN_WIFI_OVERLAP = 3
MAX_WIFI_AGE_MS = 15000
MAX_RSSI_RMSE_DB = 15
MIN_MATCH_MARGIN_DB = 3


class Store:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "captures.sqlite3"
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, device TEXT NOT NULL,
                    finished INTEGER NOT NULL DEFAULT 0, next_sequence INTEGER NOT NULL DEFAULT 0,
                    sensor_samples INTEGER NOT NULL DEFAULT 0,
                    wifi_observations INTEGER NOT NULL DEFAULT 0,
                    visual_packets INTEGER NOT NULL DEFAULT 0,
                    measured_points INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS packets (
                    session_id TEXT NOT NULL REFERENCES sessions(id), sequence INTEGER NOT NULL,
                    digest BLOB NOT NULL, body BLOB NOT NULL, wifi TEXT NOT NULL, timestamp_ns INTEGER NOT NULL,
                    PRIMARY KEY (session_id, sequence)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS voxels (
                    session_id TEXT NOT NULL REFERENCES sessions(id),
                    i INTEGER NOT NULL, j INTEGER NOT NULL, k INTEGER NOT NULL,
                    x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL,
                    confidence REAL NOT NULL, hits INTEGER NOT NULL,
                    PRIMARY KEY (session_id, i, j, k)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS packets_with_wifi ON packets (session_id, sequence) WHERE wifi <> '[]';
                CREATE TABLE IF NOT EXISTS camera_frames (
                    session_id TEXT NOT NULL, sequence INTEGER NOT NULL,
                    capture_timestamp_ns INTEGER NOT NULL, jpeg_bytes INTEGER NOT NULL,
                    PRIMARY KEY (session_id, sequence),
                    FOREIGN KEY (session_id, sequence) REFERENCES packets(session_id, sequence)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS radio_references (
                    session_id TEXT NOT NULL, sequence INTEGER NOT NULL,
                    x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL,
                    PRIMARY KEY (session_id, sequence),
                    FOREIGN KEY (session_id, sequence) REFERENCES packets(session_id, sequence)
                ) WITHOUT ROWID;
            """)

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=10, check_same_thread=False)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA max_page_count = 1310720")  # 5 GiB with SQLite's new-file 4 KiB pages.
            with db:
                yield db

    def create(self, device):
        session_id = str(uuid4())
        with self.connection() as db:
            db.execute("INSERT INTO sessions (id, created_at, device) VALUES (?,?,?)", (
                session_id, datetime.now(timezone.utc).isoformat(), json.dumps(device, allow_nan=False),
            ))
        return session_id

    @staticmethod
    def session(db, session_id):
        row = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Unknown capture session")
        return row

    @staticmethod
    def summary(db, row):
        session_id = row["id"]
        point_count = db.execute("SELECT count(*) FROM voxels WHERE session_id = ?", (session_id,)).fetchone()[0]
        reference_count = db.execute(
            "SELECT count(*) FROM radio_references WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        frames = db.execute("SELECT count(*), coalesce(sum(jpeg_bytes),0) FROM camera_frames WHERE session_id=?", (session_id,)).fetchone()
        return {
            **dict(row),
            "device": json.loads(row["device"]),
            "finished": bool(row["finished"]),
            "packets": row["next_sequence"],
            "fused_points": point_count,
            "radio_references": reference_count,
            "recorded_frames": frames[0],
            "recorded_jpeg_bytes": frames[1],
            "geometry": "measured_visual_fallback" if point_count else "no_geometric_observations",
        }

    def sessions(self):
        with self.connection() as db:
            return [self.summary(db, row) for row in db.execute(
                "SELECT * FROM sessions ORDER BY created_at DESC LIMIT 100"
            )]

    def detail(self, session_id):
        with self.connection() as db:
            return self.summary(db, self.session(db, session_id))

    def accept(self, session_id, packet, body):
        digest = hashlib.sha256(body).digest()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self.session(db, session_id)
            sequence = packet.sequence
            if sequence < session["next_sequence"]:
                existing = db.execute(
                    "SELECT digest, body FROM packets WHERE session_id = ? AND sequence = ?",
                    (session_id, sequence),
                ).fetchone()
                if existing["digest"] != digest or existing["body"] != body:
                    raise HTTPException(409, "Conflicting retry")
                return True
            if session["finished"]:
                raise HTTPException(409, "Session is finished")
            if sequence != session["next_sequence"]:
                raise HTTPException(409, {"message": "Sequence gap", "expected_sequence": session["next_sequence"]})
            if packet.camera_frame is not None:
                latest = db.execute("SELECT capture_timestamp_ns FROM camera_frames WHERE session_id=? ORDER BY sequence DESC LIMIT 1", (session_id,)).fetchone()
                if latest and packet.camera_frame.capture_timestamp_ns <= latest[0]:
                    raise HTTPException(409, "Camera acquisition times must increase within a session")
            wifi = [observation.model_dump(exclude_none=True) for observation in packet.wifi]
            for observation in wifi:
                stamp = observation.get("timestamp_ns")
                if stamp is not None:
                    age_at_packet = (packet.timestamp_ns - stamp) // 1_000_000
                    observation["age_ms"] = max(age_at_packet, observation.get("age_ms", 0))
            db.execute("INSERT INTO packets VALUES (?,?,?,?,?,?)", (
                session_id, sequence, digest, body, json.dumps(wifi), packet.timestamp_ns,
            ))
            if packet.camera_frame is not None:
                encoded = packet.camera_frame.jpeg_base64
                jpeg_size = len(encoded) * 3 // 4 - len(encoded) + len(encoded.rstrip("="))
                db.execute("INSERT INTO camera_frames VALUES (?,?,?,?)", (
                    session_id, sequence, packet.camera_frame.capture_timestamp_ns, jpeg_size,
                ))
            visual = packet.source != "sensor_only"
            points = packet.points if visual and packet.tracking == "TRACKING" else []
            db.executemany("""
                INSERT INTO voxels VALUES (?,?,?,?,?,?,?,?,1)
                ON CONFLICT (session_id, i, j, k) DO UPDATE SET
                    x = voxels.x + excluded.x, y = voxels.y + excluded.y,
                    z = voxels.z + excluded.z, confidence = voxels.confidence + excluded.confidence,
                    hits = voxels.hits + 1
            """, (
                (session_id, *(math.floor(value / VOXEL_METRES) for value in point[:3]), *point)
                for point in points
            ))
            db.execute("""
                UPDATE sessions SET next_sequence = next_sequence + 1,
                    sensor_samples = sensor_samples + ?, wifi_observations = wifi_observations + ?,
                    visual_packets = visual_packets + ?, measured_points = measured_points + ?
                WHERE id = ?
            """, (len(packet.sensors), len(packet.wifi), int(visual), len(points), session_id))
        return False

    def finish(self, session_id):
        with self.connection() as db:
            if not db.execute("UPDATE sessions SET finished = 1 WHERE id = ?", (session_id,)).rowcount:
                raise HTTPException(404, "Unknown capture session")

    def points(self, session_id, limit, *, include_cells=False):
        with self.connection() as db:
            session = self.session(db, session_id)
            points = db.execute("""
                SELECT x / hits, y / hits, z / hits, confidence / hits, i, j, k FROM voxels
                WHERE session_id = ? ORDER BY i, j, k LIMIT ?
            """, (session_id, limit)).fetchall()
        length = 7 if include_cells else 4
        return [tuple(point)[:length] for point in points], session["measured_points"]

    def ply(self, session_id):
        with self.connection() as db:
            db.execute("BEGIN")
            rows = db.execute("SELECT count(*) FROM voxels WHERE session_id = ?", (session_id,))
            count = rows.fetchone()[0]
            yield (
                "ply\nformat ascii 1.0\ncomment WalkMap fused visual measurements in metres\n"
                f"element vertex {count}\n"
                "property float x\nproperty float y\nproperty float z\n"
                "property float confidence\nend_header\n"
            )
            rows = db.execute("""
                SELECT x / hits, y / hits, z / hits, confidence / hits FROM voxels
                WHERE session_id = ? ORDER BY i, j, k
            """, (session_id,))
            while batch := rows.fetchmany(1024):
                yield "".join(" ".join(f"{value:.8g}" for value in row) + "\n" for row in batch)

    def voxel_cells(self, session_id, limit):
        with self.connection() as db:
            return [tuple(row) for row in db.execute("""
                SELECT i, j, k FROM voxels WHERE session_id = ? ORDER BY i, j, k LIMIT ?
            """, (session_id, limit))]

    def radio_observations(self, session_id, offset, limit):
        with self.connection() as db:
            self.session(db, session_id)
            rows = db.execute("""
                SELECT sequence, timestamp_ns, wifi FROM packets
                WHERE session_id = ? AND sequence >= ? AND wifi <> '[]'
                ORDER BY sequence LIMIT ?
            """, (session_id, offset, limit + 1)).fetchall()
        observations = []
        for row in rows[:limit]:
            wifi = json.loads(row["wifi"])
            observations.append({"sequence": row["sequence"], "timestamp_ns": row["timestamp_ns"], "wifi": wifi})
        return {"observations": observations, "has_more": len(rows) > limit,
                "next_sequence": observations[-1]["sequence"] + 1 if observations else offset}

    def add_reference(self, session_id, reference):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self.session(db, session_id)
            row = db.execute("SELECT wifi FROM packets WHERE session_id = ? AND sequence = ?", (
                session_id, reference.sequence,
            )).fetchone()
            if row is None:
                raise HTTPException(404, "Unknown capture packet")
            if len(radio_levels(json.loads(row["wifi"]))) < MIN_WIFI_OVERLAP:
                raise HTTPException(422, "A reference needs three distinct Wi-Fi observations aged at most 15 seconds")
            count = db.execute("SELECT count(*) FROM radio_references WHERE session_id = ?", (session_id,)).fetchone()[0]
            existing = db.execute("SELECT x, y, z FROM radio_references WHERE session_id = ? AND sequence = ?", (
                session_id, reference.sequence,
            )).fetchone()
            if existing is not None:
                if tuple(existing) != reference.xyz:
                    raise HTTPException(409, "Reference packet already has another known position")
                return
            if count >= 256:
                raise HTTPException(409, "Session reference limit reached")
            db.execute("INSERT INTO radio_references VALUES (?,?,?,?,?)", (
                session_id, reference.sequence, *reference.xyz,
            ))

    def locate(self, session_id, query):
        matches = []
        with self.connection() as db:
            db.execute("BEGIN")
            self.session(db, session_id)
            if query.sequence is None:
                query_wifi = [observation.model_dump() for observation in query.wifi]
            else:
                registered = db.execute("SELECT 1 FROM radio_references WHERE session_id = ? AND sequence = ?", (
                    session_id, query.sequence,
                )).fetchone()
                if registered:
                    raise HTTPException(422, "Use an observation packet outside the reference set")
                packet = db.execute("SELECT wifi FROM packets WHERE session_id = ? AND sequence = ?", (
                    session_id, query.sequence,
                )).fetchone()
                if packet is None:
                    raise HTTPException(404, "Unknown query packet")
                query_wifi = json.loads(packet["wifi"])
            query_levels = radio_levels(query_wifi)
            rows = db.execute("""
                SELECT sequence, x, y, z, wifi FROM radio_references JOIN packets USING (session_id, sequence)
                WHERE session_id = ?
            """, (session_id,))
            for row in rows:
                levels = radio_levels(json.loads(row["wifi"]))
                overlap = query_levels.keys() & levels.keys()
                if len(overlap) < MIN_WIFI_OVERLAP or len(overlap) * 2 < len(query_levels.keys() | levels.keys()):
                    continue
                rmse = math.sqrt(sum((query_levels[key] - levels[key])**2 for key in overlap) / len(overlap))
                matches.append((rmse, -len(overlap), row["sequence"], [row[key] for key in "xyz"]))
        if not matches:
            raise HTTPException(422, "Insufficient recent Wi-Fi overlap with same-session references")
        matches.sort()
        rmse, overlap, sequence, xyz = matches[0]
        margin = matches[1][0] - rmse if len(matches) > 1 else None
        if rmse > MAX_RSSI_RMSE_DB:
            raise HTTPException(422, "No reference passes the 15 dB RSSI error threshold")
        if margin is not None and margin < MIN_MATCH_MARGIN_DB:
            raise HTTPException(422, "Ambiguous match: the two best references are within 3 dB RSSI error")
        return {"reference_sequence": sequence, "reference_xyz": xyz, "overlap": -overlap,
                "rssi_rmse_db": round(rmse, 2), "eligible_references": len(matches),
                "next_match_margin_db": round(margin, 2) if margin is not None else None,
                "position_error_metres": None, "method": "same_session_wifi_reference_match"}


def radio_levels(observations):
    strongest = {}
    for observation in observations:
        age = observation.get("age_ms")
        if age is None or age > MAX_WIFI_AGE_MS:
            continue
        key, rssi = observation["bssid_hash"], observation["rssi"]
        strongest[key] = max(rssi, strongest.get(key, -127))
    return strongest
