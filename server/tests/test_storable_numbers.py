"""Numbers Dungeondraft cannot store as given are refused before sending.

Dungeondraft keeps positions, scales, angles and a light's energy and range in
32-bit floats. Measured on 1.2.0.1 (macOS): `modify_object(scale=1e308)` and
`add_light(energy=1e39)` passed the old finite check and were stored as
infinity, which the saved map wrote as a bare `inf`; 16777217 comes back as
16777216; a scale under 1e-05 comes back as 1e-05; an element id is a 32-bit
int, so `get_element(id=287 + 2**32)` answered with element 287.
"""

from __future__ import annotations

import pytest

from battlemap_mcp import server
from battlemap_mcp.errors import ValidationError
from battlemap_mcp.validation import (
    ELEMENT_ID_LIMIT,
    FLOAT32_MAX,
    FLOAT32_SMALLEST,
    FLOAT32_WHOLE_LIMIT,
    JSON_WHOLE_LIMIT,
    ROTATION_LIMIT,
    SMALLEST_SCALE,
    require_finite,
    require_points,
    require_positive,
    require_rect,
    require_storable_payload,
)

ASSET = "res://textures/objects/barrel.png"


# Just inside each limit: accepted.
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("x", FLOAT32_WHOLE_LIMIT),
        ("x", -FLOAT32_WHOLE_LIMIT),
        ("energy", float(FLOAT32_WHOLE_LIMIT)),
        ("energy", 0.0),
        ("energy", FLOAT32_SMALLEST),
        ("rotation", ROTATION_LIMIT),
        ("rotation", -ROTATION_LIMIT),
        ("objects[2].rotation", 359.5),
        ("scale", SMALLEST_SCALE),
        ("range", SMALLEST_SCALE),
        ("lights[0].range", 2.0),
    ],
)
def test_a_value_just_inside_its_limit_passes(field, value):
    require_finite(value, field)


# Just outside each limit, and the values measured live: refused, naming the
# argument and the largest value accepted.
@pytest.mark.parametrize(
    ("field", "value", "names"),
    [
        ("x", FLOAT32_WHOLE_LIMIT + 1, "16777216"),
        ("y", -FLOAT32_WHOLE_LIMIT - 0.5, "16777216"),
        ("energy", 1e39, "16777216"),
        ("energy", 1e308, "16777216"),
        ("range", 1e308, "16777216"),
        ("energy", FLOAT32_MAX, "16777216"),
        ("rotation", ROTATION_LIMIT + 0.01, "100000"),
        ("rotation", 1e30, "100000"),
        ("rotation_max", -1e39, "100000"),
        ("objects[2].rotation", 1e6, "100000"),
        ("scale", 9.99e-06, "1e-05"),
        ("range", 0.0, "1e-05"),
        ("lights[0].range", 1e-46, "1e-05"),
        ("energy", 1e-39, "1.17549"),
        ("energy", -1e-40, "1.17549"),
    ],
)
def test_a_value_just_outside_its_limit_is_refused(field, value, names):
    with pytest.raises(ValidationError) as caught:
        require_finite(value, field)
    assert field in str(caught.value)
    assert names in str(caught.value)


def test_require_positive_keeps_its_zero_rule_and_gains_the_limits():
    require_positive(FLOAT32_WHOLE_LIMIT, "width")
    with pytest.raises(ValidationError, match="greater than 0"):
        require_positive(0, "scale")
    with pytest.raises(ValidationError, match="scale must be between"):
        require_positive(1e308, "scale")
    with pytest.raises(ValidationError, match="at least 1e-05"):
        require_positive(1e-06, "scale")


def test_points_and_rects_hold_coordinates_to_the_32_bit_limit():
    require_points([[0, 0], [FLOAT32_WHOLE_LIMIT, -FLOAT32_WHOLE_LIMIT]])
    require_rect([0, 0, FLOAT32_WHOLE_LIMIT, 1])
    with pytest.raises(ValidationError, match=r"points\[1\] x must be between"):
        require_points([[0, 0], [1e30, 0]])
    with pytest.raises(ValidationError, match="rect w must be between"):
        require_rect([0, 0, 1e39, 256])


def _refuse_sending(monkeypatch):
    def never(cmd, **_):
        raise AssertionError(f"{cmd} reached the bridge")

    monkeypatch.setattr(server.bridge, "request", never)


# The exact cases found live, through the tools themselves.
LIVE_CASES = [
    ("modify_object scale=1e308", lambda: server.modify_object(1, scale=1e308)),
    ("modify_object scale=1e39", lambda: server.modify_object(1, scale=1e39)),
    ("modify_object rotation=1e30", lambda: server.modify_object(1, rotation=1e30)),
    ("modify_object energy=1e39", lambda: server.modify_object(1, energy=1e39)),
    ("modify_object range=1e308", lambda: server.modify_object(1, range=1e308)),
    ("modify_object scale=1e-46", lambda: server.modify_object(1, scale=1e-46)),
    ("add_light energy=1e39", lambda: server.add_light(x=0, y=0, energy=1e39)),
    ("add_light range=1e308", lambda: server.add_light(x=0, y=0, range=1e308)),
    ("place_object x=1e30", lambda: server.place_object(ASSET, x=1e30, y=0)),
    ("place_object x=FLT_MAX", lambda: server.place_object(ASSET, x=FLOAT32_MAX, y=0)),
    ("place_object scale=1e39", lambda: server.place_object(ASSET, x=0, y=0, scale=1e39)),
    ("move_element x=1e9", lambda: server.move_element(1, 1e9, 0)),
    ("set_camera x=1e39", lambda: server.set_camera(x=1e39)),
    ("draw_wall point=1e30", lambda: server.draw_wall([[0, 0], [1e30, 0]])),
    ("place_prefab x=1e30", lambda: server.place_prefab("Well", x=1e30, y=0)),
    ("place_prefab rotation=1e30", lambda: server.place_prefab("Well", x=0, y=0, rotation=1e30)),
    ("focus_element zoom=1e39", lambda: server.focus_element(1, zoom=1e39)),
]


@pytest.mark.parametrize(("label", "call"), LIVE_CASES, ids=[label for label, _ in LIVE_CASES])
def test_the_values_measured_live_never_reach_the_bridge(monkeypatch, label, call):
    _refuse_sending(monkeypatch)
    with pytest.raises(ValidationError, match="between|at least"):
        call()


def test_values_at_the_limits_still_reach_the_bridge(monkeypatch):
    sent = []

    def record(cmd, **params):
        sent.append((cmd, params))
        return {"id": 1}

    monkeypatch.setattr(server.bridge, "request", record)
    server.modify_object(1, scale=SMALLEST_SCALE, rotation=-ROTATION_LIMIT)
    server.move_element(1, FLOAT32_WHOLE_LIMIT, 0, snap="none")
    assert [cmd for cmd, _ in sent] == ["modify_object", "move_element"]


# The whole-payload rule, for arguments no tool validates.
def test_a_payload_within_range_passes():
    require_storable_payload(
        {
            "id": ELEMENT_ID_LIMIT,
            "ids": [1, 2, ELEMENT_ID_LIMIT],
            "limit": JSON_WHOLE_LIMIT,
            "seed": -JSON_WHOLE_LIMIT,
            "zoom": FLOAT32_MAX,
            "points": [[0.5, -0.5]],
            "settings": {"radius": 12.0, "on": True, "name": "x"},
            "omitted": None,
        }
    )


@pytest.mark.parametrize(
    ("payload", "names"),
    [
        ({"id": 287 + 2**32}, "id must be between -2147483647 and 2147483647"),
        ({"ids": [1, 2**31]}, r"ids\[1\]"),
        ({"wall_id": 2**40}, "wall_id"),
        ({"limit": JSON_WHOLE_LIMIT + 1}, str(JSON_WHOLE_LIMIT)),
        ({"seed": 10**20}, "seed"),
        ({"zoom": 1e39}, "infinity"),
        ({"radius": float("inf")}, "finite"),
        ({"points": [[0, 0], [0, float("nan")]]}, r"points\[1\]\[1\]"),
        ({"settings": {"radius": 1e308}}, r"settings\.radius"),
        # Negative past each limit: stored as -inf, or a wrapped id.
        ({"x": -3.5e38}, "infinity"),
        ({"id": -(2**31)}, "id must be between"),
        ({"wall_id": -(2**40)}, "wall_id"),
        ({"seed": -(2**53) - 1}, "seed"),
        ({"seed": 2**53 + 1}, "seed"),
    ],
)
def test_a_payload_number_dungeondraft_cannot_take_is_refused(payload, names):
    with pytest.raises(ValidationError, match=names):
        require_storable_payload(payload)


@pytest.mark.parametrize(
    "payload",
    [{"seed": 2**53}, {"seed": -(2**53)}, {"id": 2**31 - 1}, {"x": -3.4e38}],
)
def test_a_payload_number_at_its_limit_passes(payload):
    require_storable_payload(payload)


def test_every_request_is_checked_before_it_is_sent(monkeypatch):
    """The server's own client refuses an unchecked argument, whatever the tool."""
    sent = []
    client = server._ServerBridge()
    monkeypatch.setattr(client, "request_within", lambda timeout, cmd, **p: sent.append(cmd) or {})
    with pytest.raises(ValidationError, match="id must be between"):
        client.request("get_element", id=287 + 2**32)
    with pytest.raises(ValidationError, match="seed"):
        client.request("scatter_objects", seed=10**20)
    client.request("get_element", id=287)
    assert sent == ["get_element"]
