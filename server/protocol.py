"""Bounded types for the on-wire capture protocol."""

import json
import base64
import binascii
from io import BytesIO
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from PIL import Image, UnidentifiedImageError

MAX_BODY = 8 * 1024 * 1024
SafeInteger = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]
Coordinate = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=-10000, le=10000)]
UnitValue = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=-1, le=1)]
Confidence = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0, le=1)]
SensorValue = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=-1e9, le=1e9)]
Point = tuple[Coordinate, Coordinate, Coordinate, Confidence]
Position = tuple[Coordinate, Coordinate, Coordinate]
Pose = tuple[Coordinate, Coordinate, Coordinate, UnitValue, UnitValue, UnitValue, UnitValue]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SessionCreate(StrictModel):
    device: Annotated[dict, Field(max_length=80)]

    @model_validator(mode="after")
    def bound_inventory(self):
        if len(json.dumps(self.device, allow_nan=False).encode()) > 32768:
            raise ValueError("device inventory exceeds 32 KiB")
        return self


class Sensor(StrictModel):
    type: Annotated[str, Field(min_length=1, max_length=100)]
    timestamp_ns: SafeInteger
    values: Annotated[list[SensorValue], Field(min_length=1, max_length=16)]


class Wifi(StrictModel):
    bssid_hash: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    rssi: Annotated[int, Field(ge=-127, le=0)]
    frequency: Annotated[int, Field(ge=1, le=100000)]
    timestamp_ns: SafeInteger | None = None
    age_ms: SafeInteger | None = None


class CameraFrame(StrictModel):
    jpeg_base64: Annotated[str, Field(max_length=699052)]
    width: Annotated[int, Field(ge=2, le=1280)]
    height: Annotated[int, Field(ge=2, le=1280)]
    intrinsics: tuple[Coordinate, Coordinate, Coordinate, Coordinate]
    image_timestamp_ns: SafeInteger
    capture_timestamp_ns: SafeInteger
    android_camera_timestamp_ns: SafeInteger | None = None
    rotation_degrees: Literal[0, 90, 180, 270]

    @model_validator(mode="after")
    def valid_jpeg(self):
        fx, fy, cx, cy = self.intrinsics
        if self.width * self.height > 1228800 or fx <= 0 or fy <= 0 or not (
            0 <= cx < self.width and 0 <= cy < self.height
        ):
            raise ValueError("Invalid image dimensions or intrinsics")
        try:
            raw = base64.b64decode(self.jpeg_base64, validate=True)
            if len(raw) > 512 * 1024:
                raise ValueError("JPEG exceeds 512 KiB")
            with Image.open(BytesIO(raw)) as image:
                if image.format != "JPEG" or image.size != (self.width, self.height) or image.mode not in ("RGB", "L"):
                    raise ValueError("JPEG header disagrees with frame metadata")
                image.load()
        except (binascii.Error, OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise ValueError("Invalid JPEG frame") from exc
        return self


class Packet(StrictModel):
    sequence: SafeInteger
    timestamp_ns: SafeInteger
    tracking: Literal["TRACKING", "PAUSED", "STOPPED", "NOT_AVAILABLE"] = "NOT_AVAILABLE"
    frame_timestamp_ns: SafeInteger | None = None
    depth_timestamp_ns: SafeInteger | None = None
    pointcloud_timestamp_ns: SafeInteger | None = None
    coordinate_system: Literal["anchor_y_up"] | None = None
    camera_frame: CameraFrame | None = None
    pose: Pose | None = None
    points: Annotated[list[Point], Field(max_length=50000)] = Field(default_factory=list)
    sensors: Annotated[list[Sensor], Field(max_length=10000)] = Field(default_factory=list)
    wifi: Annotated[list[Wifi], Field(max_length=1024)] = Field(default_factory=list)
    source: Literal["sensor_only", "arcore_sparse", "arcore_depth"] = "sensor_only"

    @model_validator(mode="after")
    def geometry_provenance(self):
        visual_timestamps = (self.frame_timestamp_ns, self.depth_timestamp_ns, self.pointcloud_timestamp_ns)
        if self.source == "sensor_only" and (
            self.points or self.pose is not None or self.coordinate_system is not None
            or self.camera_frame is not None
            or any(stamp is not None for stamp in visual_timestamps)
        ):
            raise ValueError("sensor_only cannot carry visual observations or timestamps")
        if any(observation.timestamp_ns is not None and observation.timestamp_ns > self.timestamp_ns
               for observation in self.wifi):
            raise ValueError("scan timestamp cannot follow the packet timestamp")
        if self.camera_frame is not None:
            if self.frame_timestamp_ns is None or self.camera_frame.capture_timestamp_ns > self.timestamp_ns:
                raise ValueError("Camera frame requires source time and acquisition before assembly")
            if self.tracking == "TRACKING" and (self.pose is None or self.coordinate_system != "anchor_y_up"):
                raise ValueError("Tracked camera frame requires its anchored pose")
        return self


class Reference(StrictModel):
    sequence: SafeInteger
    xyz: Position


class FingerprintQuery(StrictModel):
    wifi: Annotated[list[Wifi], Field(min_length=1, max_length=1024)] | None = None
    sequence: SafeInteger | None = None

    @model_validator(mode="after")
    def one_query_source(self):
        if (self.wifi is None) == (self.sequence is None):
            raise ValueError("provide exactly one of wifi or sequence")
        return self
