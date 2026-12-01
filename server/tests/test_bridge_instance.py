"""Every authenticated reply names the bridge instance that sent it (1.5.0).

The field sits beside ok/result/error in the MAC'd payload, so it can never
collide with a command's own keys. A map load or mod reload starts a new
instance; the server uses the field to notice one under it without asking
get_status again. A bridge older than 1.5.0 omits it, and every path below
then behaves as it did before.
"""

from __future__ import annotations

import itertools
import threading

import pytest

from battlemap_mcp import server
from battlemap_mcp.bridge_client import BridgeClient
from battlemap_mcp.errors import BridgeCommandError, ValidationError

SOURCE = "/maps/work.dungeondraft_map"


# --- The client ---------------------------------------------------------------


@pytest.fixture
def token(tmp_path, monkeypatch):
    path = tmp_path / "mcp_bridge_token"
    path.write_text("t", encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(path))


def test_the_instance_is_recorded_and_kept_out_of_the_result(token, fake_bridge):
    fake_bridge.handler = lambda req: {"ok": True, "result": {"a": 1}, "bridge_instance": 7}
    client = BridgeClient(port=fake_bridge.port)
    assert client.request("list_levels") == {"a": 1}
    assert client.last_instance == 7
    assert client.reports_instance is True


def test_an_error_reply_names_its_instance_too(token, fake_bridge):
    fake_bridge.handler = lambda req: {"ok": False, "error": "nope", "bridge_instance": 8}
    client = BridgeClient(port=fake_bridge.port)
    with pytest.raises(BridgeCommandError):
        client.request("get_element", id=1)
    assert client.last_instance == 8


@pytest.mark.parametrize("value", [None, True, "12", 1.5])
def test_an_older_or_odd_reply_records_no_instance(token, fake_bridge, value):
    reply: dict = {"ok": True, "result": {}}
    if value is not None:
        reply["bridge_instance"] = value
    fake_bridge.handler = lambda req: reply
    client = BridgeClient(port=fake_bridge.port)
    client._note_instance({"bridge_instance": 3})  # a previous reply's
    client.request("ping")
    assert client.last_instance is None
    assert client.reports_instance is False


def test_each_thread_sees_only_its_own_reply(token, fake_bridge):
    fake_bridge.handler = lambda req: {"ok": True, "result": {}, "bridge_instance": 9}
    client = BridgeClient(port=fake_bridge.port)
    client.request("ping")
    seen = []
    worker = threading.Thread(target=lambda: seen.append(client.last_instance))
    worker.start()
    worker.join()
    assert seen == [None] and client.last_instance == 9


# --- The server ---------------------------------------------------------------


class FakeBridge:
    """Answers like a 1.5.0 bridge: every reply notes the instance serving it."""

    def __init__(self, save_dir):
        self.instance = 1
        self.map_file = SOURCE
        self.saves_seen = 0
        self.save_dir = save_dir
        self.sent: list[str] = []
        # Called with the command just answered; a test opens a map here.
        self.after: dict = {}

    def request(self, cmd, **params):
        self.sent.append(cmd)
        answering = self.instance  # an open is answered by the outgoing one
        reply = self._answer(cmd, params)
        server.bridge._note_instance({"bridge_instance": answering})
        hook = self.after.pop(cmd, None)
        if hook:
            hook()
        return reply

    def user_opens_another_map(self):
        self.instance += 1
        self.map_file = "/maps/other.dungeondraft_map"
        self.saves_seen = 0

    def _answer(self, cmd, params):
        if cmd == "get_status":
            return {
                "map_open": True,
                "map_file": self.map_file,
                "bridge_instance": self.instance,
                "saving": {
                    "in_flight": False,
                    "saves_seen": self.saves_seen,
                    "last_saved": self.map_file if self.saves_seen else "",
                    "tracked": True,
                    "unsaved_edits": 0,
                },
            }
        if cmd == "ping":
            return {"pong": True, "bridge_instance": self.instance}
        if cmd == "list_asset_packs":
            return {"installed": [{"id": "PACK0001", "name": "Pack", "version": "1"}]}
        if cmd == "get_save_directory":
            return {"effective": str(self.save_dir)}
        if cmd == "save_map":
            self.saves_seen += 1
            return {"started": True, "path": self.map_file}
        if cmd == "open_map":
            self.map_file, self.instance = params["path"], self.instance + 1
            return {"opening": params["path"]}
        if cmd == "scatter_objects":
            return {"placed": 1, "ids": [40]}
        raise AssertionError(f"unscripted command {cmd}")


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    fake = FakeBridge(tmp_path)
    monkeypatch.setattr(server.bridge, "request", fake.request)
    monkeypatch.setattr(server.bridge, "_replies", threading.local())
    monkeypatch.setattr(server.bridge, "reports_instance", True)
    monkeypatch.setattr(server, "prepare_map_file", lambda source, destination, manifest: {})
    clock = itertools.count(0.0, 5.0)
    monkeypatch.setattr(server.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(server.time, "monotonic", lambda: next(clock))
    return fake


def test_open_map_needs_no_reading_before_the_open(bridge):
    result = server.open_map("/maps/next.dungeondraft_map")
    assert result["opened"] is True
    assert bridge.sent[0] == "open_map"


def test_open_map_still_reads_first_from_a_bridge_that_does_not_say(bridge, monkeypatch):
    monkeypatch.setattr(server.bridge, "reports_instance", False)
    server.open_map("/maps/next.dungeondraft_map")
    assert bridge.sent[:2] == ["get_status", "open_map"]


def test_prepare_refuses_to_copy_when_the_save_reached_another_map(bridge, tmp_path):
    """Before, it copied the map it had read while the save went to the new one."""
    bridge.after["get_save_directory"] = bridge.user_opens_another_map
    with pytest.raises(ValidationError, match="another map was opened"):
        server.prepare_map_with_packs("copy", packs=["PACK0001"])
    assert "open_map" not in bridge.sent


def test_prepare_skips_the_extra_reading_before_its_open(bridge):
    report = server.prepare_map_with_packs("copy", packs=["PACK0001"])
    assert report["opened"] is True
    between = bridge.sent[bridge.sent.index("save_map") + 1 : bridge.sent.index("open_map")]
    assert between == ["get_status"], "only the save wait reads between save and open"


def test_a_save_wait_ends_at_once_when_the_map_is_replaced(bridge):
    bridge.after["save_map"] = bridge.user_opens_another_map
    bridge.request("save_map")
    bridge.sent.clear()

    result = server._wait_for_save(expected_path=SOURCE, saves_before=0, strict=False, instance=1)
    assert result["completed"] is False and result["reason"] == "map_replaced"
    assert bridge.sent == ["get_status"], "it used to poll for the full timeout"
    with pytest.raises(ValidationError, match="another map was opened"):
        server._wait_for_save(expected_path=SOURCE, saves_before=0, instance=1)


def test_save_map_follows_a_map_opened_between_its_two_calls(bridge):
    """The save went to the new map, whose save counter starts again at zero."""
    bridge.saves_seen = 4
    bridge.after["get_status"] = bridge.user_opens_another_map
    result = server.save_map()
    assert result["completed"] is True
    assert result["path"] == "/maps/other.dungeondraft_map"


def test_scatter_learns_its_instance_from_its_own_reply(bridge, monkeypatch):
    monkeypatch.setattr(server, "_SCATTERED", set())
    monkeypatch.setattr(server, "_scattered_on", None)
    server.scatter_objects(["res://rubble.png"], rect=[0, 0, 500, 500], count=1)
    assert bridge.sent == ["scatter_objects"], "no ping after the scatter"
    assert server._scattered_on == 1


class SlowLoad(FakeBridge):
    """The outgoing instance keeps answering for two readings after an open.

    It already reports the NEW map_file, with the OLD map's counts and no
    undo history: the race measured on 2026-09-20/21 and the reason the
    instance is reported at all.
    """

    def __init__(self, save_dir):
        super().__init__(save_dir)
        self.stale_readings = 0
        self.status_calls = 0

    def _answer(self, cmd, params):
        if cmd == "open_map":
            self.map_file = params["path"]
            self.stale_readings = 2
            return {"opening": params["path"]}
        if cmd == "get_status":
            self.status_calls += 1
            if self.stale_readings:
                stale = {**super()._answer(cmd, params), "counts": {"objects": 50}}
                self.stale_readings -= 1
                if not self.stale_readings:
                    self.instance += 1  # the new map's bridge answers next
                return stale
            return {**super()._answer(cmd, params), "counts": {"objects": 0}}
        return super()._answer(cmd, params)


@pytest.fixture
def slow(bridge, monkeypatch, tmp_path):
    fake = SlowLoad(tmp_path)
    monkeypatch.setattr(server.bridge, "request", fake.request)
    return fake


def test_open_map_waits_past_the_outgoing_instance_reporting_the_new_path(slow):
    result = server.open_map("/maps/next.dungeondraft_map")
    assert result["opened"] is True
    assert slow.status_calls == 3, "the two readings from the outgoing instance were not enough"


def test_prepare_waits_past_the_outgoing_instance_reporting_the_new_path(slow):
    report = server.prepare_map_with_packs("copy", packs=["PACK0001"])
    assert report["opened"] is True
    after_open = slow.sent[slow.sent.index("open_map") + 1 :]
    assert after_open.count("get_status") == 3


def test_prepare_names_the_unchanged_map_when_its_save_reached_another(bridge):
    bridge.after["get_save_directory"] = bridge.user_opens_another_map
    with pytest.raises(ValidationError, match=f"{SOURCE} is unchanged"):
        server.prepare_map_with_packs("copy", packs=["PACK0001"])


@pytest.mark.parametrize("value", [True, "25", 25.0])
def test_a_ping_protocol_that_is_not_a_whole_number_is_not_remembered(monkeypatch, value):
    monkeypatch.setattr(server, "_bridge_protocol", 24)
    server._remember_bridge_protocol({"protocol": value})
    assert server._bridge_protocol == 24
    server._remember_bridge_protocol({"protocol": 25})
    assert server._bridge_protocol == 25
