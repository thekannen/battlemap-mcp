"""What scatter_objects placed stays loose only on the map it was placed on."""

from __future__ import annotations

import pytest

from battlemap_mcp import server, user_settings


@pytest.fixture
def bridge(monkeypatch):
    state = {"instance": "first", "sent": []}

    def request(command, **params):
        if command == "ping":
            return {"pong": True, "bridge_instance": state["instance"]}
        if command == "get_snap_settings":
            return {"vanilla_snapping": True, "mod_loaded": False, "settings": None}
        state["sent"].append((command, params))
        if command == "scatter_objects":
            return {"placed": 1, "ids": [40]}
        return {"id": 40}

    monkeypatch.setattr(server.bridge, "request", request)
    monkeypatch.setattr(server, "_SCATTERED", set())
    monkeypatch.setattr(server, "_scattered_on", None)
    monkeypatch.setattr(user_settings, "snap_default", lambda: "grid")
    return state


def test_a_scattered_id_on_another_map_follows_the_panels_default(bridge):
    """Ids are per map: a deliberate piece on a newly opened map shared one."""
    server.scatter_objects(["res://rubble.png"], rect=[0, 0, 500, 500], count=1)
    bridge["instance"] = "second"  # the user opened another map in Dungeondraft
    result = server.move_element(40, x=130, y=70)
    assert "scatter" not in str(result.get("snap"))
    assert bridge["sent"][-1][1]["x"] != 130


def test_on_the_same_map_it_still_stays_loose(bridge):
    server.scatter_objects(["res://rubble.png"], rect=[0, 0, 500, 500], count=1)
    result = server.move_element(40, x=130, y=70)
    assert "scatter" in result["snap"]["reason"]
    assert bridge["sent"][-1][1]["x"] == 130
