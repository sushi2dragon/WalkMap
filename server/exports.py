"""Exploratory exports derived exclusively from visual measurements."""

from .store import VOXEL_METRES

# Faces are wound counterclockwise when viewed from outside an occupied cell.
FACES = (
    ((-1, 0, 0), ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0))),
    ((1, 0, 0), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))),
    ((0, -1, 0), ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))),
    ((0, 1, 0), ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0))),
    ((0, 0, -1), ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0))),
    ((0, 0, 1), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))),
)


def voxel_obj(cells):
    occupied = set(cells)
    vertices = {}
    yield "# WalkMap exposed occupied voxel faces. Exploratory view in metres.\n"
    for x, y, z in cells:
        lines = []
        for (dx, dy, dz), corners in FACES:
            if (x + dx, y + dy, z + dz) in occupied:
                continue
            face = []
            for vx, vy, vz in corners:
                vertex = x + vx, y + vy, z + vz
                if vertex not in vertices:
                    vertices[vertex] = len(vertices) + 1
                    lines.append("v " + " ".join(f"{value * VOXEL_METRES:.8g}" for value in vertex))
                face.append(str(vertices[vertex]))
            lines.append("f " + " ".join(face))
        if lines:
            yield "\n".join(lines) + "\n"


def projection_svg(points):
    x0, x1 = min(point[0] for point in points), max(point[0] for point in points)
    z0, z1 = min(point[2] for point in points), max(point[2] for point in points)
    scale = 760 / max(x1 - x0, z1 - z0, 0.05)
    circles = "".join(
        f'<circle cx="{20 + (x - x0) * scale:.2f}" cy="{58 + (z - z0) * scale:.2f}" r="1.6"/>'
        for x, _, z, _ in points
    )
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 840" role="img">'
            '<title>WalkMap exploratory x-z projection</title>'
            '<rect width="800" height="840" fill="#f4f6f8"/>'
            '<text x="20" y="28" font-family="sans-serif" fill="#152d37">'
            'Exploratory x-z projection of visual observations</text>'
            f'<g fill="#007c77" opacity=".7">{circles}</g></svg>')
