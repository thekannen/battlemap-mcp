"""Lights with their objects, batched lights, scatter keep-outs, true-scale previews."""

from __future__ import annotations

import io
import json

import pytest
from PIL import Image as PILImage

from battlemap_mcp import server
from battlemap_mcp.errors import ValidationError


@pytest.fixture
def calls(monkeypatch):
    sent: list[tuple[str, dict]] = []

    def request(command, **params):
        sent.append((command, params))
        return {"ok": True}

    monkeypatch.setattr(server.bridge, "request", request)
    return sent


def test_place_object_sends_its_light_in_engine_units(calls):
    server.place_object("res://lantern.png", x=100, y=200, light={"color": "#ffcc88", "range": 3})

    [(command, params)] = calls
    assert command == "place_object"
    assert params["light"] == {"energy": 1.0, "range": 1.5, "shadows": True, "color": "#ffcc88"}


def test_place_objects_entries_carry_lights(calls):
    server.place_objects(
        [
            {"asset": "res://a.png", "x": 1, "y": 2, "light": {"energy": 0.5}},
            {"asset": "res://b.png"},
        ]
    )

    [(_, params)] = calls
    assert params["objects"][0]["light"] == {"energy": 0.5, "range": 1.0, "shadows": True}
    assert "light" not in params["objects"][1]


def test_a_bad_light_colour_is_refused_before_the_bridge(calls):
    with pytest.raises(ValidationError, match=r"objects\[0\]\.light\.color"):
        server.place_objects([{"asset": "res://a.png", "light": {"color": "orange"}}])
    assert calls == []


def test_a_light_on_an_object_has_no_position_of_its_own(calls):
    with pytest.raises(ValidationError, match="light"):
        server.place_object("res://a.png", light={"x": 5})
    assert calls == []


def test_add_light_batch_is_one_request(calls):
    server.add_light(
        lights=[{"x": 10, "y": 20, "color": "#ff0000"}, {"x": 30, "y": 40, "range": 4}]
    )

    [(command, params)] = calls
    assert command == "add_light"
    assert params == {
        "lights": [
            {
                "energy": 1.0,
                "range": 1.0,
                "shadows": True,
                "color": "#ff0000",
                "x": 10.0,
                "y": 20.0,
            },
            {"energy": 1.0, "range": 2.0, "shadows": True, "x": 30.0, "y": 40.0},
        ]
    }


@pytest.mark.parametrize("lights", [[], [{"x": 0, "y": 0}] * 101])
def test_add_light_batch_bounds(calls, lights):
    with pytest.raises(ValidationError):
        server.add_light(lights=lights)
    assert calls == []


def test_modify_object_sends_light_range_in_engine_units(monkeypatch):
    sent = {}

    def request(command, **params):
        sent.update(params)
        return {"kind": "light", "range": 2.0}

    monkeypatch.setattr(server.bridge, "request", request)
    result = server.modify_object(7, color="#112233", energy=2.0, range=4.0, shadows=False)
    assert sent == {"id": 7, "color": "#112233", "energy": 2.0, "range": 2.0, "shadows": False}
    assert result["range"] == 4.0


def test_scatter_sends_keep_outs(calls):
    server.scatter_objects(
        ["res://tree.png"], [0, 0, 1024, 1024], wall_margin=32, avoid_rects=[[100, 100, 50, 50]]
    )

    [(_, params)] = calls
    assert params["wall_margin"] == 32
    assert params["avoid_rects"] == [[100, 100, 50, 50]]


def test_scatter_without_keep_outs_sends_none(calls):
    server.scatter_objects(["res://tree.png"], [0, 0, 1024, 1024])

    [(_, params)] = calls
    assert "wall_margin" not in params
    assert "avoid_rects" not in params


@pytest.mark.parametrize(
    "kwargs",
    [
        {"wall_margin": -1},
        {"avoid_rects": [[0, 0, 0, 10]]},
        {"avoid_rects": [[0, 0, 10]]},
        {"avoid_rects": [[0, 0, 10, 10]] * 33},
    ],
)
def test_scatter_refuses_bad_keep_outs(calls, kwargs):
    with pytest.raises(ValidationError):
        server.scatter_objects(["res://tree.png"], [0, 0, 1024, 1024], **kwargs)
    assert calls == []


def test_preview_returns_sizes_as_data(monkeypatch, tmp_path):
    monkeypatch.setenv("BATTLEMAP_MCP_CAPTURE_DIR", str(tmp_path))
    buffer = io.BytesIO()
    PILImage.new("RGB", (4, 3), "red").save(buffer, format="PNG")
    png = buffer.getvalue()
    seen = {}

    def request(command, **params):
        seen.update(params)
        path = server._capture_root() / params["name"]
        path.write_bytes(png)
        return {
            "path": str(path),
            "columns": 4,
            "sizes": [[256, 512], None],
            "drawn": [[10, 20, 200, 400], None],
            "woxels_per_cell": 512,
            "missing": ["res://gone.png"],
        }

    monkeypatch.setattr(server.bridge, "request", request)
    image, text = server.preview_assets(["res://a.png", "res://gone.png"], true_scale=True)

    assert seen["true_scale"] is True
    assert image.data == png
    facts = json.loads(text)
    assert facts["sizes"] == [[256, 512], None]
    assert facts["drawn"][0] == [10, 20, 200, 400]
    assert facts["woxels_per_cell"] == 512
    assert facts["assets"] == ["res://a.png", "res://gone.png"]


def test_modify_object_sends_text_edits(monkeypatch):
    sent = {}

    def request(command, **params):
        sent.update(params)
        return {"kind": "text", "text": "Inn", "size": 48}

    monkeypatch.setattr(server.bridge, "request", request)
    server.modify_object(9, text="Inn", size=48, color="#aa2200", font="Libre Baskerville")
    assert sent == {
        "id": 9,
        "text": "Inn",
        "size": 48,
        "color": "#aa2200",
        "font": "Libre Baskerville",
    }


@pytest.mark.parametrize(
    "edit", [{"text": "  "}, {"size": 0}, {"size": 513}, {"size": True}, {"font": ""}]
)
def test_modify_object_refuses_bad_text_edits(calls, edit):
    with pytest.raises(ValidationError):
        server.modify_object(9, **edit)
    assert calls == []
