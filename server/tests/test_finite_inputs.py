"""Numbers that reach a node must be finite, and sizes positive, before sending.

GDScript does not raise on nan or inf: it lands in a node's position or size and
makes an element nobody can see, select or frame. Other tools refused these
already; these forwarded them unchecked.
"""

from __future__ import annotations

import math

import pytest

from battlemap_mcp import server

NAN = math.nan
INF = math.inf
ASSET = "res://textures/portals/door_00.png"

CALLS = [
    ("add_portal x", lambda: server.add_portal(ASSET, x=NAN, y=0)),
    ("add_portal radius", lambda: server.add_portal(ASSET, x=0, y=0, radius=0)),
    ("add_portal snap_max", lambda: server.add_portal(ASSET, x=0, y=0, snap_max=INF)),
    ("add_portal rotation", lambda: server.add_portal(ASSET, x=0, y=0, rotation=NAN)),
    ("move_element", lambda: server.move_element(1, INF, 0)),
    ("duplicate_object", lambda: server.duplicate_object(1, dx=NAN)),
    ("add_text", lambda: server.add_text("hi", x=NAN, y=0)),
    ("draw_path width", lambda: server.draw_path([[0, 0], [256, 0]], "res://p.png", width=0)),
    (
        "draw_path smoothness",
        lambda: server.draw_path([[0, 0], [256, 0]], "res://p.png", smoothness=NAN),
    ),
    ("scatter min_gap", lambda: server.scatter_objects([0, 0, 512, 512], ["a"], min_gap=NAN)),
    (
        "scatter rotation",
        lambda: server.scatter_objects([0, 0, 512, 512], ["a"], rotation_max=INF),
    ),
    ("paint_terrain radius", lambda: server.paint_terrain(x=0, y=0, radius=0)),
    ("paint_terrain rate", lambda: server.paint_terrain(x=0, y=0, rate=NAN)),
    ("paint_terrain x", lambda: server.paint_terrain(x=INF, y=0)),
    ("modify_object scale", lambda: server.modify_object(1, scale=0)),
    ("modify_object rotation", lambda: server.modify_object(1, rotation=NAN)),
    ("set_camera x", lambda: server.set_camera(x=NAN)),
    ("set_camera zoom", lambda: server.set_camera(zoom=0)),
    ("add_roof width", lambda: server.add_roof([[0, 0], [256, 0]], "res://r.png", width=-1)),
    ("add_roof sun", lambda: server.add_roof([[0, 0], [256, 0]], "res://r.png", sun_angle=NAN)),
]


@pytest.mark.parametrize(("label", "call"), CALLS, ids=[label for label, _ in CALLS])
def test_a_non_finite_or_empty_size_is_refused_before_sending(monkeypatch, label, call):
    def never(cmd, **_):
        raise AssertionError(f"{label}: {cmd} reached the bridge")

    monkeypatch.setattr(server.bridge, "request", never)
    with pytest.raises(server.ValidationError, match="finite|greater than 0"):
        call()
