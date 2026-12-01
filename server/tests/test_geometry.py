"""The plane geometry the analysis modules share. Pure; never touches the socket."""

from __future__ import annotations

import pytest

from battlemap_mcp import floorplan, geometry, layout, placement, shared_walls, snapping
from battlemap_mcp.geometry import Segment, point_in_polygon, rotate, wall_segments

SQUARE = [[0, 0], [100, 0], [100, 100], [0, 100]]


def test_a_loop_of_three_or_more_points_gets_its_closing_edge():
    segments = wall_segments([{"id": 4, "loop": True, "points": SQUARE}])
    assert [index for _, index in segments] == [0, 1, 2, 3]
    assert segments[-1][0] == Segment(0.0, 100.0, 0.0, 0.0, 4)


def test_an_open_run_has_no_closing_edge():
    segments = wall_segments([{"id": 4, "loop": False, "points": SQUARE}])
    assert len(segments) == 3


def test_a_two_point_loop_is_one_segment_not_a_doubled_wall():
    """Its closing edge would be the same segment run backwards."""
    segments = wall_segments([{"id": 4, "loop": True, "points": [[0, 0], [100, 0]]}])
    assert segments == [(Segment(0.0, 0.0, 100.0, 0.0, 4), 0)]


def test_short_and_missing_point_lists_give_nothing():
    walls = [{"id": 1, "loop": True, "points": [[5, 5]]}, {"id": 2}, {"id": 3, "points": None}]
    assert wall_segments(walls) == []


def test_zero_length_segments_are_kept_for_callers_that_tolerate_them():
    segments = wall_segments([{"id": 1, "points": [[0, 0], [0, 0], [10, 0]]}])
    assert len(segments) == 2
    # layout divides by length, so it drops them itself.
    assert len(layout.wall_segments([{"id": 1, "points": [[0, 0], [0, 0], [10, 0]]}])) == 1


def test_every_module_flattens_walls_with_the_same_rule():
    walls = [
        {"id": 1, "loop": True, "points": SQUARE},
        {"id": 2, "loop": True, "points": [[0, 0], [100, 0]]},
        {"id": 3, "loop": False, "points": [[0, 0], [50, 50], [100, 0]]},
    ]
    expected = [s for s, _ in wall_segments(walls)]
    assert placement._segments(walls) == expected
    assert [s for s, _ in layout.wall_segments(walls)] == expected
    assert shared_walls.segments_of(walls) == [((s.x0, s.y0), (s.x1, s.y1)) for s in expected]


def test_rotate_turns_clockwise_on_screen():
    assert rotate(1.0, 0.0, 90.0) == pytest.approx((0.0, 1.0))
    assert rotate(0.0, 1.0, 90.0) == pytest.approx((-1.0, 0.0))
    assert rotate(3.0, 4.0, 0.0) == (3.0, 4.0)


def test_point_in_polygon():
    assert point_in_polygon(50, 50, SQUARE)
    assert not point_in_polygon(150, 50, SQUARE)
    # A concave L: the notch is outside.
    ell = [[0, 0], [100, 0], [100, 40], [40, 40], [40, 100], [0, 100]]
    assert point_in_polygon(20, 80, ell)
    assert not point_in_polygon(80, 80, ell)


def test_the_tile_is_defined_once():
    assert geometry.WOXELS_PER_TILE == 256
    assert floorplan.WOXELS_PER_TILE is geometry.WOXELS_PER_TILE
    assert snapping.TILE == 256.0 and snapping.HALF_TILE == 128.0
