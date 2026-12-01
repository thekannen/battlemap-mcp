"""Server halves of fixes whose other half landed in another module. No socket."""

import errno
import json
import os
import shutil

import pytest

from battlemap_mcp import bridge_client, server
from battlemap_mcp.errors import (
    BridgeCommandError,
    BridgeHandshakeUntrustedError,
    ValidationError,
)
from tests.test_pack_contents import library  # noqa: F401  (fixture)

GRASS = "res://textures/terrain/terrain_grass.png"
STONE = "res://textures/terrain/terrain_limestone.png"  # the new-map default


# --- Slots 4-7 are ground, not bare ----------------------------------


def test_validate_scene_reads_slots_four_to_seven(monkeypatch):
    """Ground painted wholly in slot 4 read [0,0,0,0] and was called bare."""
    side = 4
    zeros = [[[0.0, 0.0, 0.0, 0.0] for _ in range(side)] for _ in range(side)]
    slot4 = [[[1.0, 0.0, 0.0, 0.0] for _ in range(side)] for _ in range(side)]

    def request(cmd, **params):
        if cmd == "get_status":
            return {"map_open": True, "level_id": 0, "map_size_woxels": [4096, 4096]}
        if cmd == "get_terrain":
            return {
                "weights": zeros,
                "weights2": slot4,
                "slots": [STONE, STONE, STONE, STONE, GRASS, STONE, STONE, STONE],
            }
        raise AssertionError(cmd)

    def read_all(kind, **_):
        return [], {"kind": kind, "total": 0, "read": 0, "complete": True}

    monkeypatch.setattr(server.bridge, "request", request)
    monkeypatch.setattr(server, "_read_all", read_all)
    ground = server.validate_scene(samples=side)["bare_ground"]
    assert ground["bare"] == 0, ground
    assert ground["ok"] is True


# --- One host and port resolver ------------------------------


def test_a_bad_port_variable_no_longer_stops_the_server_at_import(monkeypatch, load_fresh):
    """`DD_BRIDGE_PORT=auto` raised ValueError at import: the server never started."""
    monkeypatch.setenv("DD_BRIDGE_PORT", "auto")
    fresh = load_fresh(server)
    with pytest.raises(bridge_client.BridgeUnavailableError, match="DD_BRIDGE_PORT"):
        _ = fresh.bridge.port


def test_live_inspection_uses_the_servers_client(monkeypatch):
    seen = []

    def identity(client=None):
        seen.append(client)
        return server.installer.LiveIdentity("unverified", "test")

    monkeypatch.setattr(server.installer, "live_bridge_identity", identity)
    server.inspect_dungeondraft_installation(live=True)
    assert seen == [server.bridge]


# --- The model's mods_dir is checked ---------------------------------


@pytest.mark.parametrize("given", ["relative/mods", "/no/such/place/anywhere"])
def test_install_refuses_a_folder_that_is_not_a_mods_folder(given, monkeypatch, tmp_path):
    monkeypatch.setattr(server.installer, "default_state_dir", lambda: tmp_path / "state")
    monkeypatch.setattr(server.installer, "candidate_mods_dirs", lambda: [tmp_path / "mods"])
    for confirm in (False, True):
        reply = server.install_dungeondraft_bridge(given, confirm=confirm)
        assert reply["changed"] is False
        assert "refused" in reply and reply["candidates"] == [str(tmp_path / "mods")]
    assert not (tmp_path / "state").exists()


# --- An untrusted or older bridge is as good as an absent one --------


@pytest.mark.parametrize("error", [BridgeHandshakeUntrustedError, BridgeCommandError])
def test_search_pack_contents_survives_an_untrusted_bridge(library, monkeypatch, error):  # noqa: F811
    def refuse(cmd, **params):
        raise error("token mismatch")

    monkeypatch.setattr(server.bridge, "request", refuse)
    result = server.search_pack_contents(searches=["table"])
    assert result["packs_found"]["FURN0001"]["included_in_this_map"] is None
    assert "token mismatch" in result["note"]


def test_open_map_status_survives_an_untrusted_bridge(monkeypatch):
    def refuse(cmd, **params):
        raise BridgeHandshakeUntrustedError("token mismatch")

    monkeypatch.setattr(server.bridge, "request", refuse)
    assert server._status_before_open() == {}


# --- Slow commands get a longer deadline -------------------------------


def _deadlines_seen(monkeypatch, status: dict | Exception) -> list:
    seen = []

    def within(timeout, cmd, /, **params):
        if cmd != "get_status":
            seen.append((cmd, timeout))
            return {}
        assert timeout is None
        if isinstance(status, Exception):
            raise status
        return status

    monkeypatch.setattr(server.bridge, "request_within", within)
    return seen


def _tiles_status(w: int, h: int) -> dict:
    return {"map_size_woxels": [w * 256, h * 256]}


def test_slow_commands_get_a_longer_deadline_and_reads_keep_the_default(monkeypatch):
    seen = _deadlines_seen(monkeypatch, _tiles_status(35, 20))
    server.bridge.request("fill_region")
    server.bridge.request("undo")
    assert seen == [("fill_region", 30.0), ("undo", None)]
    assert all(v > server.bridge.timeout for v in server.COMMAND_DEADLINES.values())


def test_area_deadlines_grow_with_the_map(monkeypatch):
    seen = _deadlines_seen(monkeypatch, _tiles_status(35, 20))
    server.bridge.request("set_map_size", width=36, height=20)
    server.bridge.request("generate_dungeon")
    assert seen == [("set_map_size", 90.0), ("generate_dungeon", 70.0)]

    seen = _deadlines_seen(monkeypatch, _tiles_status(200, 200))
    server.bridge.request("generate_dungeon")
    assert seen == [("generate_dungeon", 280.0)]


def test_a_resize_deadline_uses_the_larger_of_the_old_and_new_map(monkeypatch):
    # A crop shrinks the map, but the work scales with the map it starts from.
    seen = _deadlines_seen(monkeypatch, _tiles_status(200, 200))
    server.bridge.request("set_map_size", width=100, height=100, left=-50, top=-50)
    assert seen == [("set_map_size", 440.0)]

    seen = _deadlines_seen(monkeypatch, _tiles_status(35, 20))
    server.bridge.request("set_map_size", width=200, height=200)
    assert seen == [("set_map_size", 440.0)]


def test_an_unreadable_size_takes_the_largest_map_and_is_not_reported_as_the_command(
    monkeypatch,
):
    # crop_map reads last_command to decide whether set_map_size was sent, so
    # a failed size read must never surface in its place.
    seen = _deadlines_seen(monkeypatch, server.BridgeUnavailableError("down"))
    server.bridge.request("set_map_size", width=10, height=10)
    server.bridge.request("generate_dungeon")
    assert seen == [("set_map_size", 440.0), ("generate_dungeon", 280.0)]


# Worst round trips in seconds from the comment above COMMAND_DEADLINES:
# 200x200 with the Unofficial Patch on Windows, and WSL2's 128x128 rollback.
WORST_MEASURED_SECONDS = {
    "fill_region": 1.7,
    "paint_terrain": 2.0,
    "scatter_objects": 1.7,
    "rollback_checkpoint": 2.3,
}

# (command, map tiles, worst seconds) for the commands that scale with area:
# macOS, Windows and WSL2 at 128x128, Windows at 200x200. save_map: macOS,
# Windows 11 and WSL2 (D3D12), 2026-11-30, 128x128 with six res-8 Better
# Terrain Tool layers of random noise (a 140 MB map), the request after a
# resize.
WORST_MEASURED_BY_AREA = [
    ("set_map_size", 128 * 128, 27.0),
    ("set_map_size", 128 * 128, 21.0),
    ("set_map_size", 128 * 128, 44.9),
    ("set_map_size", 200 * 200, 142.2),
    ("generate_dungeon", 128 * 128, 21.6),
    ("generate_dungeon", 128 * 128, 21.1),
    ("generate_dungeon", 128 * 128, 25.3),
    ("generate_dungeon", 200 * 200, 90.9),
    ("save_map", 128 * 128, 3.40),
    ("save_map", 128 * 128, 7.28),
    ("save_map", 128 * 128, 10.74),
]


def test_every_deadline_is_three_times_its_worst_measured_round_trip():
    assert set(WORST_MEASURED_SECONDS) == set(server.COMMAND_DEADLINES)
    for cmd, worst in WORST_MEASURED_SECONDS.items():
        assert server.COMMAND_DEADLINES[cmd] >= 3 * worst, cmd
    assert {cmd for cmd, _, _ in WORST_MEASURED_BY_AREA} == set(server.AREA_DEADLINES)
    for cmd, tiles, worst in WORST_MEASURED_BY_AREA:
        assert server.area_deadline(cmd, tiles) >= 3 * worst, (cmd, tiles)


def test_deadline_table_holds_only_the_measured_slow_commands():
    # Every other command's worst round trip stayed under 1.5 s (see the
    # comment above COMMAND_DEADLINES), so the 5 s default is 3x.
    assert server.COMMAND_DEADLINES == {
        "fill_region": 30.0,
        "rollback_checkpoint": 10.0,
        "scatter_objects": 10.0,
        "paint_terrain": 10.0,
    }
    assert server.AREA_DEADLINES == {
        "set_map_size": (90.0, 0.011),
        "generate_dungeon": (70.0, 0.007),
        "save_map": (5.0, 0.002),
    }
    # The area rule never gives a save less than the 5 s default.
    assert server.area_deadline("save_map", 8 * 8) == 5.0
    for value in server.COMMAND_DEADLINES.values():
        assert value >= 5.0 and value == round(value)


# --- Package A: rollback reports skipped and redone steps --------------------


def test_rollback_keeps_skipped_and_redone_from_every_pass(monkeypatch):
    passes = iter(
        [
            {"kinds": ["create"], "skipped": ["delete"], "redone": [], "continue": True},
            {"kinds": ["move"], "skipped": [], "redone": ["modify"], "continue": False},
        ]
    )
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **p: next(passes))
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    result = server.rollback_checkpoint("room")
    assert result["kinds"] == ["create", "move"]
    assert result["skipped"] == ["delete"]
    assert result["redone"] == ["modify"]
    assert "continue" not in result


# --- _write_json_whole without hard links ------------------------------------


def _no_links(*args, **kwargs):
    raise OSError(errno.EPERM, "Operation not permitted")


@pytest.mark.skipif(os.name == "nt", reason="Windows publishes by rename")
def test_a_new_export_is_written_where_hard_links_are_unsupported(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "link", _no_links)
    target = tmp_path / "map.dd2vtt"
    size = server._write_json_whole(target, {"a": 1}, overwrite=False)
    assert json.loads(target.read_text()) == {"a": 1}
    assert size == target.stat().st_size
    assert [p.name for p in tmp_path.iterdir()] == ["map.dd2vtt"]


@pytest.mark.skipif(os.name == "nt", reason="Windows publishes by rename")
def test_the_fallback_still_refuses_an_existing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "link", _no_links)
    target = tmp_path / "map.dd2vtt"
    target.write_text("keep")
    with pytest.raises(ValidationError, match="overwrite"):
        server._write_json_whole(target, {"a": 1}, overwrite=False)
    assert target.read_text() == "keep"
    assert [p.name for p in tmp_path.iterdir()] == ["map.dd2vtt"]


@pytest.mark.skipif(os.name == "nt", reason="Windows publishes by rename")
def test_a_failed_fallback_copy_leaves_no_partial_file(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "link", _no_links)

    def broken(source, destination, *a, **k):
        destination.write(b"half")
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copyfileobj", broken)
    target = tmp_path / "map.dd2vtt"
    with pytest.raises(OSError):
        server._write_json_whole(target, {"a": 1}, overwrite=False)
    assert list(tmp_path.iterdir()) == []


def test_a_save_reads_the_map_size_once_more_and_keeps_its_baseline(monkeypatch):
    """save_map's area deadline costs one get_status before the save is sent.

    That read comes after save_map's own baseline read and changes neither the
    `saves_seen` it waits to beat nor the instance it waits on.
    """
    sent: list[tuple[str, float | None]] = []
    saves = {"seen": 3}

    def request_within(timeout, cmd, **params):
        sent.append((cmd, timeout))
        if cmd == "get_status":
            return {
                "map_size_woxels": [35 * 256, 20 * 256],
                "bridge_instance": 1,
                "saving": {
                    "in_flight": False,
                    "saves_seen": saves["seen"],
                    "last_saved": "/maps/a.dungeondraft_map" if saves["seen"] > 3 else "",
                },
            }
        saves["seen"] += 1
        return {"started": True, "path": "/maps/a.dungeondraft_map"}

    client = server._ServerBridge()
    monkeypatch.setattr(client, "request_within", request_within)
    monkeypatch.setattr(server, "bridge", client)
    monkeypatch.setattr(server.time, "sleep", lambda _s: None)
    result = server.save_map()
    assert result["completed"] is True
    assert [cmd for cmd, _ in sent[:3]] == ["get_status", "get_status", "save_map"]
    assert sent[2][1] == 5.0, "a 35x20 map keeps the 5 s default"
