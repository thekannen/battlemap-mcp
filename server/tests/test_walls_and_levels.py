"""Wall merge and reshape, and level tools: boundary validation; geometry is exercised live."""

import pytest

from battlemap_mcp import server
from battlemap_mcp.errors import ValidationError


@pytest.mark.parametrize("ids", [[], [1], [1, 1], [1, 2, 3], [-1, 2], [True, 2], [1.5, 2]])
def test_invalid_wall_pairs_never_reach_bridge(monkeypatch, ids):
    calls = []
    monkeypatch.setattr(server.bridge, "request", lambda *a, **kw: calls.append((a, kw)))
    with pytest.raises(ValidationError):
        server.merge_walls(ids)
    assert calls == []


def test_survivor_order_is_preserved(monkeypatch):
    calls = []
    monkeypatch.setattr(server.bridge, "request", lambda *a, **kw: calls.append((a, kw)))
    server.merge_walls([8, 3])
    assert calls == [(("merge_walls",), {"ids": [8, 3]})]


def test_reshape_wall_sends_the_new_points(monkeypatch):
    calls = []
    monkeypatch.setattr(server.bridge, "request", lambda *a, **kw: calls.append((a, kw)) or {})
    server.reshape_wall(7, [[0, 0], [512, 0], [512, 768]], snap="none")
    assert calls == [(("reshape_wall",), {"id": 7, "points": [[0, 0], [512, 0], [512, 768]]})]


@pytest.mark.parametrize(
    "points",
    [[], [[0, 0]], [[0, 0], [1]], [[0, 0], [float("nan"), 1]], [[i, 0] for i in range(513)]],
)
def test_bad_reshape_points_never_reach_bridge(monkeypatch, points):
    calls = []
    monkeypatch.setattr(server.bridge, "request", lambda *a, **kw: calls.append((a, kw)))
    with pytest.raises(ValidationError):
        server.reshape_wall(7, points, snap="none")
    assert calls == []


def test_level_tools_send_ids_and_trimmed_labels(monkeypatch):
    calls = []
    monkeypatch.setattr(server.bridge, "request", lambda *a, **kw: calls.append((a, kw)) or {})
    server.rename_level(3, "  Cellar ")
    server.clone_level(3, "Cellar copy")
    server.reorder_levels([2, 0, 3])
    assert calls == [
        (("rename_level",), {"id": 3, "label": "Cellar"}),
        (("clone_level",), {"id": 3, "label": "Cellar copy"}),
        (("reorder_levels",), {"ids": [2, 0, 3]}),
    ]


@pytest.mark.parametrize(
    "call",
    [
        lambda: server.rename_level(1, " "),
        lambda: server.clone_level(1, "x" * 65),
        lambda: server.reorder_levels([1, 1]),
    ],
)
def test_bad_level_requests_never_reach_bridge(monkeypatch, call):
    calls = []
    monkeypatch.setattr(server.bridge, "request", lambda *a, **kw: calls.append((a, kw)))
    with pytest.raises(ValidationError):
        call()
    assert calls == []
