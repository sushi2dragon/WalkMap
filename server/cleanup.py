"""Filter fused observations without changing their coordinates or confidence."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import product
from math import floor

MAX_CLEANUP_POINTS = 50_000
DEFAULT_CONFIDENCE = 0.4
DEFAULT_RADIUS_METRES = 0.15
DEFAULT_MIN_NEIGHBORS = 2
OFFSETS = tuple(offset for offset in product(range(-2, 3), repeat=3) if offset != (0, 0, 0))


@dataclass(frozen=True)
class CleanupSettings:
    confidence: float = DEFAULT_CONFIDENCE
    radius_metres: float = DEFAULT_RADIUS_METRES
    min_neighbors: int = DEFAULT_MIN_NEIGHBORS


def clean_points(points, settings):
    confident = [point for point in points if point[3] >= settings.confidence]
    # The cell diagonal is within the radius, so every other point in the
    # same cell counts. Any nearby point must lie within two cells per axis.
    width = settings.radius_metres * 0.55
    radius_squared = settings.radius_metres**2
    cells = [tuple(floor(value / width) for value in point[:3]) for point in confident]
    buckets = defaultdict(list)
    for cell, point in zip(cells, confident):
        buckets[cell].append(point)

    retained = []
    for (i, j, k), point in zip(cells, confident):
        count = len(buckets[i, j, k]) - 1
        if count < settings.min_neighbors:
            x, y, z = point[:3]
            for di, dj, dk in OFFSETS:
                for neighbor in buckets.get((i + di, j + dj, k + dk), ()):
                    a, b, c = neighbor[:3]
                    if (a - x)**2 + (b - y)**2 + (c - z)**2 <= radius_squared:
                        count += 1
                        if count >= settings.min_neighbors:
                            break
                if count >= settings.min_neighbors:
                    break
        if count >= settings.min_neighbors:
            retained.append(point)

    counts = {
        "input_points": len(points),
        "removed_low_confidence": len(points) - len(confident),
        "removed_isolated": len(confident) - len(retained),
        "retained_points": len(retained),
    }
    return retained, counts


def cleaned_ply(points):
    yield ("ply\nformat ascii 1.0\ncomment WalkMap filtered fused visual observations in metres\n"
           f"element vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\n"
           "property float confidence\nend_header\n")
    for start in range(0, len(points), 1024):
        yield "".join(" ".join(f"{value:.8g}" for value in point[:4]) + "\n" for point in points[start:start + 1024])
