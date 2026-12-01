"""Opening a map never silently throws away the open map's edits (server half).

The mod refuses open_map while edits it made since the last finished save are
unsaved, unless the request carries discard_unsaved: true. The fake below
keeps that rule and its counter the way the mod does: every map edit adds one,
a finished save of the map's own file resets it.
"""

from __future__ import annotations

import itertools

import pytest

from battlemap_mcp import server
from battlemap_mcp.errors import BridgeCommandError

SOURCE = "/maps/work.dungeondraft_map"
REFUSAL = (
    "the open map has {n} edit(s) made through the bridge since it was last saved, "
    "and opening another map discards them. Call save_map first, or pass "
    "discard_unsaved=true to open anyway."
)


class FakeBridge:
    def __init__(self, unsaved: int, save_dir):
        self.unsaved = unsaved
        self.map_file = SOURCE
        self.instance = 1
        self.saves_seen = 0
        self.save_dir = save_dir
        self.sent: list[tuple[str, dict]] = []
        self.edit_after_save = False

    def request(self, cmd, **params):
        self.sent.append((cmd, params))
        if cmd == "get_status":
            return {
                "map_open": True,
                "map_file": self.map_file,
                "bridge_instance": self.instance,
                "map_size_woxels": [2048, 2048],
                "level_id": 0,
                "saving": {
                    "in_flight": False,
                    "saves_seen": self.saves_seen,
                    "last_saved": self.map_file if self.saves_seen else "",
                    "tracked": True,
                    "unsaved_edits": self.unsaved,
                },
            }
        if cmd == "list_asset_packs":
            return {"installed": [{"id": "PACK0001", "name": "Pack", "version": "1"}]}
        if cmd == "get_save_directory":
            return {"effective": str(self.save_dir)}
        if cmd == "save_map":
            self.saves_seen += 1
            self.unsaved = 1 if self.edit_after_save else 0
            return {"started": True, "path": self.map_file}
        if cmd == "open_map":
            if self.unsaved > 0 and params.get("discard_unsaved") is not True:
                raise BridgeCommandError(REFUSAL.format(n=self.unsaved), cmd=cmd, params=params)
            self.map_file, self.instance, self.unsaved = params["path"], self.instance + 1, 0
            return {"opening": params["path"], "async": True}
        raise AssertionError(f"unscripted command {cmd}")


@pytest.fixture
def fast_clock(monkeypatch):
    clock = itertools.count(0.0, 5.0)
    monkeypatch.setattr(server.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(server.time, "monotonic", lambda: next(clock))


def fake(monkeypatch, tmp_path, unsaved):
    bridge = FakeBridge(unsaved, tmp_path)
    monkeypatch.setattr(server.bridge, "request", bridge.request)
    return bridge


def opens(bridge):
    return [params for cmd, params in bridge.sent if cmd == "open_map"]


def test_open_map_sends_discard_unsaved_only_when_asked(monkeypatch, tmp_path, fast_clock):
    bridge = fake(monkeypatch, tmp_path, unsaved=0)
    assert server.open_map("/maps/next.dungeondraft_map")["opened"] is True
    assert opens(bridge) == [{"path": "/maps/next.dungeondraft_map"}]

    bridge = fake(monkeypatch, tmp_path, unsaved=2)
    result = server.open_map("/maps/next.dungeondraft_map", discard_unsaved=True)
    assert result["opened"] is True
    assert opens(bridge) == [{"path": "/maps/next.dungeondraft_map", "discard_unsaved": True}]


def test_a_refused_open_tells_the_model_to_ask_the_user(monkeypatch, tmp_path, fast_clock):
    bridge = fake(monkeypatch, tmp_path, unsaved=3)
    with pytest.raises(BridgeCommandError) as caught:
        server.open_map("/maps/next.dungeondraft_map")
    message = str(caught.value)
    assert "save_map" in message and "discard_unsaved=true" in message
    assert "user" in message
    # Neither saved nor discarded on the model's behalf.
    assert [cmd for cmd, _ in bridge.sent if cmd != "get_status"] == ["open_map"]
    assert bridge.map_file == SOURCE


def test_prepare_map_with_packs_saves_first_so_the_open_is_not_refused(
    monkeypatch, tmp_path, fast_clock
):
    bridge = fake(monkeypatch, tmp_path, unsaved=5)
    monkeypatch.setattr(server, "prepare_map_file", lambda source, destination, manifest: {})

    report = server.prepare_map_with_packs("copy", packs=["PACK0001"])

    assert report["opened"] is True
    commands = [cmd for cmd, _ in bridge.sent]
    assert commands.index("save_map") < commands.index("open_map")
    # The save emptied the count; nothing was discarded to get the open through.
    assert opens(bridge) == [{"path": str(tmp_path / "copy.dungeondraft_map")}]


def test_prepare_map_with_packs_reports_an_edit_that_slipped_in(monkeypatch, tmp_path, fast_clock):
    """An edit between its save and its open (another session) is not discarded."""
    bridge = fake(monkeypatch, tmp_path, unsaved=0)
    bridge.edit_after_save = True
    monkeypatch.setattr(server, "prepare_map_file", lambda source, destination, manifest: {})

    report = server.prepare_map_with_packs("copy", packs=["PACK0001"])

    assert report["opened"] is False
    destination = str(tmp_path / "copy.dungeondraft_map")
    assert destination in report["note"] and "save_map" in report["note"]
    assert bridge.map_file == SOURCE
    assert all("discard_unsaved" not in params for params in opens(bridge))
