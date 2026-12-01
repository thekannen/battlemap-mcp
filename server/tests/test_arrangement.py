"""Arrangement advice: rigid placement and a small footprint are noted, never failed."""

from __future__ import annotations

import pytest

from battlemap_mcp import arrangement, server


@pytest.mark.parametrize(
    ("scale", "rotation", "rigid"),
    [
        (1.0, 0.0, True),
        (1.0, 90.0, True),
        (1.0, -90.0, True),
        (1.0, 270.5, True),
        (1.0, 359.6, True),
        (1.0, 7.0, False),
        (0.93, 0.0, False),
        (None, None, True),
    ],
)
def test_rigid_means_default_scale_on_a_quarter_turn(scale, rotation, rigid):
    assert arrangement.is_rigid(scale, rotation) is rigid


def _batch(n, varied=0):
    rigid = [{"scale": 1.0, "rotation": 90.0}] * (n - varied)
    return rigid + [{"scale": 1.08, "rotation": 4.0}] * varied


def test_a_rigid_batch_gets_a_note():
    note = arrangement.batch_note(_batch(8))
    assert note and "8 objects" in note and "modify_object" in note


def test_a_varied_or_small_batch_gets_none():
    assert arrangement.batch_note(_batch(8, varied=2)) is None
    assert arrangement.batch_note(_batch(5)) is None


def test_place_objects_attaches_the_note(monkeypatch):
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **p: {"ids": [1, 2, 3, 4, 5, 6]})
    entries = [{"asset": "res://x.png", "x": i * 100, "y": 0} for i in range(6)]
    assert "arrangement_note" in server.place_objects(entries)
    varied = [{**e, "rotation": 3.0 * i + 2, "scale": 1.05} for i, e in enumerate(entries)]
    assert "arrangement_note" not in server.place_objects(varied)


def _objects(n, rigid=True, x0=4000, y0=2400):
    scale, rotation = (1.0, 0.0) if rigid else (1.1, 5.0)
    return [{"position": [x0 + i * 50, y0], "scale": scale, "rotation": rotation} for i in range(n)]


def test_review_notes_rigid_placement_and_a_small_footprint():
    result = arrangement.review((8960, 5120), _objects(12), [], [])
    assert result["rigid_share"] == 1.0
    assert result["footprint_share"] < 0.4
    assert len(result["notes"]) == 2


def test_review_is_quiet_for_a_varied_scene_that_fills_the_map():
    walls = [{"points": [[256, 256], [8704, 256], [8704, 4864], [256, 4864]]}]
    result = arrangement.review((8960, 5120), _objects(12, rigid=False), walls, [])
    assert result["notes"] == []
    assert result["footprint_share"] > 0.8


def test_review_of_an_empty_map_says_nothing():
    result = arrangement.review((8960, 5120), [], [], [])
    assert result == {"rigid_share": 0.0, "objects": 0, "footprint_share": None, "notes": []}
