"""An element whose numbers came back null does not stop a whole-level tool.

The bridge sends null for a value JSON cannot carry: an infinite position or
point, set by a raw client or an older companion. One such element used to
stop crop_map, build_room and the validators with a TypeError that named
nothing. Now each tool leaves it out and names it, with the reason.
"""

from __future__ import annotations

import pytest

from battlemap_mcp import server
from battlemap_mcp.errors import ValidationError

BROKEN_OBJECT = {"id": 7, "kind": "object", "position": [None, 512], "scale": [1, 1]}
BROKEN_WALL = {"id": 8, "kind": "wall", "points": [[0, 0], [None, 0]]}
GOOD_OBJECT = {"id": 9, "kind": "object", "position": [300, 300], "scale": [1, 1]}
GOOD_WALL = {"id": 10, "kind": "wall", "points": [[0, 0], [2560, 0]]}


@pytest.fixture
def level(monkeypatch):
    elements = {"objects": [BROKEN_OBJECT, GOOD_OBJECT], "walls": [BROKEN_WALL, GOOD_WALL]}
    sent: list[str] = []

    def request(cmd, **params):
        sent.append(cmd)
        if cmd == "get_status":
            return {
                "map_open": True,
                "map_size_woxels": [5120, 5120],
                "map_file": "/maps/work.dungeondraft_map",
            }
        if cmd == "list_elements":
            listed = [dict(e) for e in elements.get(params["kind"], [])]
            page = listed[params.get("offset", 0) :][: params["limit"]]
            return {"elements": page, "total": len(listed), "count": len(page)}
        if cmd == "list_levels":
            return {"levels": [{"id": 0}]}
        if cmd == "build_room":
            return {"wall_ids": [100], "points": []}
        return {}

    monkeypatch.setattr(server.bridge, "request", request)
    return sent


def test_crop_preview_names_the_element_it_could_not_place(level):
    preview = server.crop_map([0, 0, 10, 10])
    assert [e["id"] for e in preview["unreadable_elements"]] == [7, 8]
    assert "position" in preview["unreadable_elements"][0]["reason"]
    assert 9 not in preview["outside"].get("objects", [])


def test_build_room_borrows_walls_past_one_with_a_null_point(level):
    result = server.build_room(rect=[0, 0, 1024, 1024], floor="none")
    assert [e["id"] for e in result["unreadable_elements"]] == [8]
    assert result["shared_edges"], "the readable wall along the top is still shared"


def test_a_validator_reports_the_element_and_still_answers(level):
    report = server.validate_placements()
    assert {e["id"] for e in report["unreadable_elements"]} == {7, 8}


def test_export_dd2vtt_refuses_naming_the_element(level, tmp_path):
    with pytest.raises(ValidationError, match="object 7"):
        server.export_dd2vtt(path=str(tmp_path / "out.dd2vtt"))
    assert "export_map" not in level


# As the bridge describes a placed object: with its texture's size, which is
# what sends it through the bounds arithmetic.
REAL_BROKEN = {
    "id": 7,
    "kind": "object",
    "position": [None, 512],
    "rotation": 0.0,
    "scale": 1.0,
    "texture_size": [256, 256],
    "opaque_rect": [0, 0, 256, 256],
}


@pytest.fixture
def real_level(level, monkeypatch):
    plain = server.bridge.request

    def request(cmd, **params):
        if cmd == "list_elements" and params["kind"] == "objects":
            return {"elements": [dict(REAL_BROKEN), dict(GOOD_OBJECT)], "total": 2, "count": 2}
        if cmd == "get_element":
            return dict(REAL_BROKEN)
        return plain(cmd, **params)

    monkeypatch.setattr(server.bridge, "request", request)


def test_an_object_with_a_texture_and_a_null_position_is_still_set_aside(real_level):
    """Its bounds were computed first, and float(None) stopped the tool."""
    preview = server.crop_map([0, 0, 10, 10])
    assert 7 in [e["id"] for e in preview["unreadable_elements"]]


def test_reading_such_an_object_answers_without_bounds(real_level):
    listed = server.list_elements("objects", include_bounds=True)["elements"]
    assert "bounds" not in listed[0] and listed[0]["position"] == [None, 512]
    assert "bounds" not in server.get_element(7)
