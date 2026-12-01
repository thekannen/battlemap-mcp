"""Tools that edit by earlier readings, when another map is opened part-way.

A map load starts a new bridge instance. A tool that reads first and edits
later pins its requests to the instance it read (`BridgeClient.pinned`); the
bridge refuses a pinned request from any other instance before running it.
These tests drive the server against a fake that refuses the same way, and
the client against a socket fake, so each fails if the pin is not sent or not
honoured.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from battlemap_mcp import server, uvtt
from battlemap_mcp.bridge_client import MAP_REPLACED_PREFIX, BridgeClient
from battlemap_mcp.errors import (
    BridgeCommandError,
    MapReplacedError,
    ValidationError,
)
from tests.test_bridge_instance import FakeBridge
from tests.test_bridge_instance import bridge as bridge  # noqa: F401  (fixture)
from tests.test_uvtt import _export, _Map

# --- The client ---------------------------------------------------------------


@pytest.fixture
def token(tmp_path, monkeypatch):
    path = tmp_path / "mcp_bridge_token"
    path.write_text("t", encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(path))


def test_a_pinned_request_names_its_instance_as_text(token, fake_bridge):
    fake_bridge.handler = lambda req: {"ok": True, "result": {}, "bridge_instance": 7}
    client = BridgeClient(port=fake_bridge.port)
    client.request("ping")
    with client.pinned(12345678901):
        client.request("get_status")
    client.request("get_status")
    sent = [r.get("expect_instance") for r in fake_bridge.received]
    # A string: Godot reads a JSON number as a double.
    assert sent == [None, "12345678901", None]


def test_the_bridges_refusal_becomes_map_replaced(token, fake_bridge):
    fake_bridge.handler = lambda req: {
        "ok": False,
        "error": f"{MAP_REPLACED_PREFIX} a different map is open now",
        "bridge_instance": 9,
    }
    client = BridgeClient(port=fake_bridge.port)
    with client.pinned(8), pytest.raises(MapReplacedError):
        client.request("set_map_size", width=10, height=10)


def test_a_pin_is_per_thread_and_restored(token, fake_bridge):
    client = BridgeClient(port=fake_bridge.port)
    seen = []
    with client.pinned(5):
        with client.pinned(None):
            seen.append(client.pinned_instance)
        seen.append(client.pinned_instance)
        worker = threading.Thread(target=lambda: seen.append(client.pinned_instance))
        worker.start()
        worker.join()
    seen.append(client.pinned_instance)
    assert seen == [None, 5, None, None]


# --- The server ---------------------------------------------------------------


class PinnedBridge(FakeBridge):
    """A 1.5.0 bridge that also refuses requests pinned to another instance."""

    def __init__(self, save_dir):
        super().__init__(save_dir)
        self.refused: list[str] = []
        self.size = [20, 20]
        self.deleted: list[int] = []

    def request(self, cmd, **params):
        pin = server.bridge.pinned_instance
        if pin is not None and pin != self.instance:
            self.refused.append(cmd)
            server.bridge._note_instance({"bridge_instance": self.instance})
            raise MapReplacedError(f"{MAP_REPLACED_PREFIX} a different map is open", cmd=cmd)
        return super().request(cmd, **params)

    def _answer(self, cmd, params):
        if cmd == "get_status":
            status = super()._answer(cmd, params)
            return {**status, "map_size_woxels": [v * 256 for v in self.size]}
        if cmd == "list_elements":
            elements = [{"id": 5, "position": [100, 100]}] if params["kind"] == "objects" else []
            return {"elements": elements, "total": len(elements)}
        if cmd == "list_levels":
            return {"levels": [{"id": 0}]}
        if cmd == "set_map_size":
            self.size = [params["width"], params["height"]]
            return {"width": params["width"]}
        if cmd == "delete_elements":
            self.deleted.extend(params["ids"])
            return {"deleted": len(params["ids"])}
        return super()._answer(cmd, params)


@pytest.fixture
def pinned(bridge, monkeypatch, tmp_path):  # noqa: F811
    fake = PinnedBridge(tmp_path)
    monkeypatch.setattr(server.bridge, "request", fake.request)
    monkeypatch.setattr(server, "_UNFINISHED_CROPS", {})
    return fake


def _map_file(tmp_path: Path) -> str:
    path = tmp_path / "work.dungeondraft_map"
    path.write_text("{}")
    return str(path)


def test_crop_sends_nothing_to_a_map_opened_after_its_backup(pinned, tmp_path, monkeypatch):
    """Before: B was resized and had A's ids deleted, and the reply said A was cropped."""
    pinned.map_file = _map_file(tmp_path)
    real_copy = server.shutil.copy2

    def copy_then_user_opens(source, destination):
        real_copy(source, destination)
        pinned.user_opens_another_map()

    monkeypatch.setattr(server.shutil, "copy2", copy_then_user_opens)
    result = server.crop_map([5, 0, 10, 10], confirm=True)
    assert result["changed"] is False and "refused" in result
    assert Path(result["backup"]).exists(), "the backup is kept and named"
    assert pinned.size == [20, 20] and pinned.deleted == []
    assert "set_map_size" in pinned.refused


def test_crop_refuses_when_the_save_meets_another_map(pinned, tmp_path):
    pinned.map_file = _map_file(tmp_path)
    pinned.after["save_map"] = pinned.user_opens_another_map
    result = server.crop_map([5, 0, 10, 10], confirm=True)
    assert result["changed"] is False and "did not save" in result["refused"]
    assert "backup" not in result and pinned.size == [20, 20]


def test_crop_reads_refuse_once_another_map_is_open(pinned, tmp_path):
    pinned.map_file = _map_file(tmp_path)
    pinned.after["get_status"] = pinned.user_opens_another_map
    with pytest.raises(MapReplacedError):
        server.crop_map([5, 0, 10, 10])
    assert pinned.refused == ["list_elements"]


def test_a_refused_resize_after_the_backup_names_the_backup(pinned, tmp_path, monkeypatch):
    pinned.map_file = _map_file(tmp_path)
    original = pinned.request

    def refuse(cmd, **params):
        if cmd == "set_map_size":
            raise BridgeCommandError("AI edits are paused", cmd=cmd)
        return original(cmd, **params)

    monkeypatch.setattr(server.bridge, "request", refuse)
    result = server.crop_map([5, 0, 10, 10], confirm=True)
    assert result["changed"] is False and "paused" in result["refused"]
    assert Path(result["backup"]).exists()


def test_a_resize_that_fails_after_changing_the_map_is_not_called_refused(
    pinned, tmp_path, monkeypatch
):
    """The bridge reports some failures only after resizing (stale terrain)."""
    pinned.map_file = _map_file(tmp_path)
    original = pinned.request

    def resize_then_fail(cmd, **params):
        if cmd == "set_map_size":
            original(cmd, **params)
            raise BridgeCommandError(
                "the map is 10x10 but the terrain of level(s) [0] was not resized "
                "with it; do not save this map",
                cmd=cmd,
            )
        return original(cmd, **params)

    monkeypatch.setattr(server.bridge, "request", resize_then_fail)
    result = server.crop_map([5, 0, 10, 10], confirm=True)
    assert result["changed"] == "partial" and "refused" not in result
    assert "do not save" in result["error"]
    assert Path(result["backup"]).exists()
    assert result["remaining_outside"] == {"objects": [5]} and pinned.deleted == []
    assert "nothing was cropped" not in str(result)


class RoomBridge(PinnedBridge):
    """Also answers what build_room and arrange_objects read and send."""

    def _answer(self, cmd, params):
        if cmd == "list_elements":
            wall = {"id": 7, "points": [[0, 0], [2304, 0]], "loop": False, "width": 67}
            listed = [wall] if params["kind"] == "walls" else []
            return {"elements": listed, "total": len(listed)}
        if cmd == "list_assets":
            paths = params["only"]
            return {
                "assets": paths,
                "sizes": [[512, 256]] * len(paths),
                "drawn": [[52, 44, 409, 169]] * len(paths),
            }
        if cmd in ("build_room", "place_objects"):
            self.built.append(cmd)
            return {"ids": [100], "objects": [{"id": 100}], "wall_ids": [100], "points": []}
        if cmd == "get_snap_settings":
            return {}
        return super()._answer(cmd, params)


@pytest.fixture
def room(bridge, monkeypatch, tmp_path):  # noqa: F811
    fake = RoomBridge(tmp_path)
    fake.built = []
    monkeypatch.setattr(server.bridge, "request", fake.request)
    return fake


def test_build_room_does_not_build_on_a_map_opened_after_it_read_the_walls(room):
    """Before: the room, sized against map A's walls, was built on map B."""
    room.after["list_elements"] = room.user_opens_another_map
    with pytest.raises(MapReplacedError):
        server.build_room(rect=[0, 0, 1024, 1024], floor="none")
    assert room.built == [] and room.refused == ["build_room"]


def test_arrange_objects_does_not_place_on_a_map_opened_after_it_read_the_walls(room):
    room.after["list_assets"] = room.user_opens_another_map
    with pytest.raises(MapReplacedError):
        server.arrange_objects(
            mode="along_wall", assets=["shelf.webp"], along=[[0, 0], [2304, 0]], count=2
        )
    assert room.built == []


def test_export_dd2vtt_does_not_read_a_map_opened_after_its_first_read(room, tmp_path):
    room.after["list_elements"] = room.user_opens_another_map
    with pytest.raises(MapReplacedError):
        server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    assert room.refused == ["list_elements"]
    assert not (tmp_path / "room.dd2vtt").exists()


def test_a_tool_kept_to_one_map_leaves_no_pin_behind(room):
    server.build_room(rect=[0, 0, 1024, 1024], floor="none")
    assert room.built == ["build_room"] and server.bridge.pinned_instance is None


class OldBridge:
    """A bridge before 1.5.0: its instance only inside ping and get_status."""

    def __init__(self):
        self.instance = 4
        self.sent: list[str] = []

    def __call__(self, deadline, cmd, **params):
        self.sent.append(cmd)
        if cmd == "ping":
            return {"pong": True, "bridge_instance": self.instance}
        return {"deleted": 1}


def test_an_older_bridge_is_asked_which_map_it_serves_before_a_pinned_edit(monkeypatch):
    """It ignores expect_instance, so the companion checks instead of trusting it."""
    client = server._ServerBridge(port=1)
    old = OldBridge()
    monkeypatch.setattr(client, "request_within", old)
    with client.pinned(4):
        client.request("delete_elements", ids=[1])
        old.instance = 5  # the user opened another map
        with pytest.raises(MapReplacedError, match="older than 1.5.0"):
            client.request("delete_elements", ids=[2])
    assert old.sent == ["ping", "delete_elements", "ping"]
    client.reports_instance = True  # a 1.5.0 bridge refuses for itself: no extra ping
    with client.pinned(4):
        client.request("delete_elements", ids=[3])
    assert old.sent[-2:] == ["ping", "delete_elements"]


def test_save_map_says_when_it_saved_a_newly_opened_map(bridge):  # noqa: F811
    bridge.after["get_status"] = bridge.user_opens_another_map
    result = server.save_map()
    assert result["map_replaced"] is True
    assert "/maps/other.dungeondraft_map" in result["map_replaced_note"]


def test_save_map_says_nothing_when_the_map_stayed(bridge):  # noqa: F811
    assert "map_replaced" not in server.save_map()


def test_prepare_does_not_open_over_a_map_opened_after_the_copy(pinned, monkeypatch):
    """Before: the copy replaced whatever map had been opened meanwhile."""
    real = server.prepare_map_file

    def copy_then_user_opens(source, destination, manifest):
        pinned.user_opens_another_map()
        return real(source, destination, manifest)

    monkeypatch.setattr(server, "prepare_map_file", copy_then_user_opens)
    report = server.prepare_map_with_packs("copy", packs=["PACK0001"])
    assert report["opened"] is False and "NOT opened" in report["note"]
    assert pinned.refused == ["open_map"]
    assert pinned.map_file == "/maps/other.dungeondraft_map"


def test_prepare_refuses_when_the_save_meets_another_map(pinned):
    pinned.after["get_save_directory"] = pinned.user_opens_another_map
    with pytest.raises(ValidationError, match="unchanged"):
        server.prepare_map_with_packs("copy", packs=["PACK0001"])
    assert pinned.refused == ["save_map"]


def test_prepare_still_opens_when_nothing_changed(pinned):
    report = server.prepare_map_with_packs("copy", packs=["PACK0001"])
    assert report["opened"] is True and pinned.refused == []


# --- rollback_checkpoint ------------------------------------------------------


def test_a_rollback_refused_on_a_later_pass_reports_what_was_undone(monkeypatch):
    """Before: the refusal escaped and said nothing was changed after pass 1 undid a step."""
    replies = iter(
        [
            {"kinds": ["delete"], "continue": True, "not_reversible": ["add_water"]},
            BridgeCommandError("another session made 1 of the 2 edits; nothing was changed"),
        ]
    )

    def answer(cmd, **params):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(server.bridge, "request", answer)
    monkeypatch.setattr(server.time, "sleep", lambda _s: None)
    result = server.rollback_checkpoint("x")
    assert result["rolled_back"] == 1 and result["kinds"] == ["delete"]
    assert result["changed"] == "partial"
    assert "another session" in result["stopped"] and "1 step" in result["stopped"]
    assert result["not_reversible"] == ["add_water"]
    assert "continue" not in result


def test_a_rollback_refused_on_its_first_pass_still_raises(monkeypatch):
    def refuse(cmd, **params):
        raise BridgeCommandError("no checkpoint 'x'")

    monkeypatch.setattr(server.bridge, "request", refuse)
    with pytest.raises(BridgeCommandError):
        server.rollback_checkpoint("x")


# --- import_dd2vtt --------------------------------------------------------------


@pytest.fixture
def fake_map(monkeypatch, tmp_path):
    fake = _Map()
    monkeypatch.setattr(server.bridge, "request", fake.request)
    monkeypatch.setenv("BATTLEMAP_MCP_CAPTURE_DIR", str(tmp_path / "captures"))
    return fake


def _walls(count: int) -> list:
    return [[{"x": 1, "y": 1 + i * 0.05}, {"x": 2, "y": 1 + i * 0.05}] for i in range(count)]


@pytest.mark.parametrize(
    "refusal",
    [
        "Dungeondraft is saving; edits made now would be dropped from the file. Retry",
        "AI edits are paused in Dungeondraft",
    ],
)
def test_an_import_refused_part_way_counts_what_was_not_built(
    tmp_path, fake_map, monkeypatch, refusal
):
    """Before: past the listed failures the reply was a plain `changed: True`."""
    original = fake_map.request
    walls = 0

    def refuse_after_three(cmd, **params):
        nonlocal walls
        if cmd == "draw_wall":
            walls += 1
            if walls > 3:
                raise BridgeCommandError(refusal, cmd=cmd)
        return original(cmd, **params)

    monkeypatch.setattr(server.bridge, "request", refuse_after_three)
    many = server.DD2VTT_LIST_LIMIT + 10
    path = _export(tmp_path, line_of_sight=_walls(many), portals=[])
    result = server.import_dd2vtt(str(path), confirm=True, trace=False)
    assert result["walls"] > server.DD2VTT_LIST_LIMIT + 3
    assert result["changed"] == "partial"
    assert result["failure_counts"]["wall"] == result["walls"] - 3
    assert len(result["failures"]) == server.DD2VTT_LIST_LIMIT
    assert server.DD2VTT_CHECKPOINT in result["next"]


def test_an_import_stops_when_another_map_is_opened(tmp_path, fake_map, monkeypatch):
    original = fake_map.request

    def replaced_after_walls(cmd, **params):
        if cmd == "add_light":
            raise MapReplacedError(f"{MAP_REPLACED_PREFIX} a different map is open", cmd=cmd)
        return original(cmd, **params)

    monkeypatch.setattr(server.bridge, "request", replaced_after_walls)
    lights = [{"position": {"x": 5, "y": 4}, "range": 6}] * 3
    result = server.import_dd2vtt(str(_export(tmp_path, lights=lights)), confirm=True, trace=False)
    assert result["changed"] == "partial" and result["stopped"].startswith("light:")
    assert len(fake_map.sent("add_light")) == 0
    assert "set_ambient_light" not in [c for c, _ in fake_map.calls]


def test_lights_without_a_range_are_counted_not_failed(tmp_path, fake_map):
    """Before: each failed at add_light, while the preview counted it as built."""
    lights = [
        {"position": {"x": 5, "y": 4}, "range": 0},
        {"position": {"x": 5, "y": 5}, "range": -2},
        {"position": {"x": 6, "y": 4}, "range": 6},
    ]
    path = _export(tmp_path, lights=lights)
    preview = server.import_dd2vtt(str(path))
    assert preview["lights"] == 1
    assert preview["lights_not_built"]["count"] == 2
    assert "range" in preview["lights_not_built"]["reason"]
    result = server.import_dd2vtt(str(path), confirm=True, trace=False)
    assert result["lights_not_built"]["count"] == 2
    assert result["failures"] == [] and len(result["light_ids"]) == 1


def test_the_plan_keeps_lights_without_a_range_out_of_the_outside_count(tmp_path):
    export = uvtt.read(_export(tmp_path, lights=[{"position": {"x": 5, "y": 4}, "range": 0}]))
    planned = uvtt.plan(export)
    assert planned.lights == [] and planned.lights_without_range == 1
    assert planned.skipped["lights"] == 0
