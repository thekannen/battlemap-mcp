"""Plane geometry shared by the analysis modules.

Woxels throughout: 256 to a tile, origin top-left, y grows down. Pure
functions; nothing here talks to the bridge.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

# Dungeondraft's world unit: an 8960x5120 map is 35x20 tiles.
WOXELS_PER_TILE = 256


@dataclass(frozen=True)
class Segment:
    """One straight piece of a wall, and the wall it belongs to."""

    x0: float
    y0: float
    x1: float
    y1: float
    wall_id: int


def wall_segments(walls: list[dict]) -> list[tuple[Segment, int]]:
    """Each wall's segments, with each one's index along its wall.

    `walls` are list_elements walls with `points`. A wall marked `loop` gets
    its closing edge, last point back to the first, only when it has three
    or more points: a two-point loop's closing edge is its one segment run
    backwards, no new geometry, only a duplicate of every per-segment
    result. Zero-length segments are kept; a caller that divides by length
    drops them itself.
    """
    out: list[tuple[Segment, int]] = []
    for wall in walls:
        points = [(float(p[0]), float(p[1])) for p in wall.get("points") or []]
        wall_id = int(wall.get("id", -1))
        pairs = list(itertools.pairwise(points))
        if wall.get("loop") and len(points) > 2:
            pairs.append((points[-1], points[0]))
        for index, ((x0, y0), (x1, y1)) in enumerate(pairs):
            out.append((Segment(x0, y0, x1, y1, wall_id), index))
    return out


def rotate(dx: float, dy: float, degrees: float) -> tuple[float, float]:
    """(dx, dy) turned by `degrees`, clockwise on screen since y grows down."""
    return turn(dx, dy, *rotation(degrees))


def rotation(degrees: float) -> tuple[float, float]:
    """(cos, sin) of an angle in degrees, for turning many points by it."""
    theta = math.radians(degrees)
    return math.cos(theta), math.sin(theta)


def turn(dx: float, dy: float, cos_t: float, sin_t: float) -> tuple[float, float]:
    """`rotate` with the angle's (cos, sin) already worked out, for hot loops."""
    return dx * cos_t - dy * sin_t, dx * sin_t + dy * cos_t


def point_in_polygon(x: float, y: float, points: list) -> bool:
    """Even-odd ray cast: whether (x, y) lies inside the closed polygon `points`."""
    inside = False
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1], strict=False):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside
