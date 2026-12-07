"""export_dd2vtt writes one file the caller named, whole, and only a VTT file."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest
from PIL import Image

from battlemap_mcp import server
from battlemap_mcp.errors import (
    BridgeCommandError,
    BridgeProtocolError,
    ValidationError,
)


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 32), "grey").save(buffer, "PNG")
    return buffer.getvalue()


class _Bridge:
    """A 10x8-tile map with one wall, answering the export as a completed render."""

    def __init__(self, captures, map_file="", walls_total=None, state="completed"):
        self.captures = captures
        self.map_file = map_file
        self.walls_total = walls_total
        self.state = state
        self.calls: list[str] = []

    def request(self, cmd, **params):
        self.calls.append(cmd)
        if cmd == "get_status":
            return {"map_open": True, "map_size_woxels": [2560, 2048], "map_file": self.map_file}
        if cmd == "list_elements":
            if params["kind"] == "walls":
                wall = {"id": 1, "kind": "wall", "points": [[0, 0], [512, 0]]}
                elements = [wall] if params["offset"] == 0 else []
                return {"elements": elements, "total": self.walls_total or 1}
            return {"elements": [], "total": 0}
        if cmd == "export_map":
            path = self.captures / params["name"]
            path.write_bytes(_png())
            self.path = path
            return {"operation_id": "op1"}
        if cmd == "get_operation":
            if self.state != "completed":
                return {"state": self.state, "operation_id": "op1", "error": "the renderer gave up"}
            return {"state": "completed", "path": str(self.path)}
        raise AssertionError(cmd)


@pytest.fixture
def captures(tmp_path, monkeypatch):
    root = tmp_path / "captures"
    root.mkdir()
    monkeypatch.setattr(server, "_capture_root", lambda: root)
    return root


@pytest.fixture
def fake(captures, monkeypatch):
    bridge = _Bridge(captures)
    monkeypatch.setattr(server.bridge, "request", bridge.request)
    return bridge


def test_an_export_is_written_where_asked(tmp_path, fake):
    result = server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    written = json.loads((tmp_path / "room.dd2vtt").read_text())
    assert written["line_of_sight"] and result["path"] == str(tmp_path / "room.dd2vtt")


def test_a_json_path_cannot_replace_a_json_file(tmp_path, fake):
    """`.json` was kept as given, so overwrite=true could replace any config file."""
    config = tmp_path / "settings.json"
    config.write_text('{"keep": true}')
    result = server.export_dd2vtt(path=str(config), overwrite=True)
    assert config.read_text() == '{"keep": true}'
    assert result["path"] == str(tmp_path / "settings.dd2vtt")


def test_a_missing_folder_is_refused_not_created(tmp_path, fake):
    """Parent folders were created anywhere the user could write."""
    target = tmp_path / "new" / "deeper" / "room.dd2vtt"
    with pytest.raises(ValidationError, match="folder"):
        server.export_dd2vtt(path=str(target))
    assert not (tmp_path / "new").exists()
    assert "export_map" not in fake.calls


def test_an_overwrite_replaces_the_file_rather_than_rewriting_it(tmp_path, fake):
    """write_text truncated the old export in place, so an interrupted
    write left neither file. A hard link to the old file shows which happened:
    an in-place rewrite changes what the link reads, a rename does not."""
    target = tmp_path / "room.dd2vtt"
    target.write_text("previous export")
    old = tmp_path / "old-inode"
    os.link(target, old)
    server.export_dd2vtt(path=str(target), overwrite=True)
    assert old.read_text() == "previous export"
    assert json.loads(target.read_text())["line_of_sight"]
    leftovers = {p.name for p in tmp_path.iterdir()} - {"captures", "room.dd2vtt", "old-inode"}
    assert not leftovers


def test_an_existing_file_is_still_refused_without_overwrite(tmp_path, fake):
    target = tmp_path / "room.dd2vtt"
    target.write_text("previous export")
    with pytest.raises(ValidationError, match="overwrite"):
        server.export_dd2vtt(path=str(target))
    assert target.read_text() == "previous export"


def test_a_partly_read_map_is_not_exported(tmp_path, fake, monkeypatch):
    """A truncated read made a VTT file with missing sight lines and a normal reply."""
    fake.walls_total = 5
    monkeypatch.setattr(server, "ELEMENT_READ_BUDGET", 1)
    with pytest.raises(ValidationError, match="walls 1 of 5"):
        server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    assert not (tmp_path / "room.dd2vtt").exists()
    assert "export_map" not in fake.calls


def test_an_unsaved_map_on_an_old_bridge_is_not_named_null(fake):
    """An older bridge reports an unsaved map's file as the literal \"Null\"."""
    fake.map_file = "Null"
    with pytest.raises(ValidationError, match="not saved yet"):
        server.export_dd2vtt()


class _NativeBridge(_Bridge):
    """Dungeondraft writes the Universal VTT file itself (export mode 3)."""

    def request(self, cmd, **params):
        if cmd == "export_map":
            assert params["format"] == "dd2vtt" and params["name"].endswith(".dd2vtt")
            self.path = self.captures / params["name"]
            native = {
                "format": 0.3,
                "resolution": {"map_size": {"x": 10, "y": 8}, "pixels_per_grid": 50},
                "line_of_sight": [[{"x": 0, "y": 0}, {"x": 2, "y": 0}]],
                "objects_line_of_sight": [[{"x": 1, "y": 1}, {"x": 2, "y": 1}]],
                "portals": [],
                "lights": [],
                "environment": {"ambient_light": "ffffffff"},
                "image": "",
            }
            self.path.write_text(json.dumps(native))
            self.calls.append(cmd)
            return {"operation_id": "op1"}
        return super().request(cmd, **params)


def test_native_writes_dungeondrafts_own_file(tmp_path, captures, monkeypatch):
    bridge = _NativeBridge(captures)
    monkeypatch.setattr(server.bridge, "request", bridge.request)
    result = server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"), ppi=50, native=True)
    written = json.loads((tmp_path / "room.dd2vtt").read_text())
    assert written["objects_line_of_sight"] == [[{"x": 1, "y": 1}, {"x": 2, "y": 1}]]
    assert result["objects_line_of_sight"] == 1 and result["pixels_per_grid"] == 50
    assert "list_elements" not in bridge.calls


OUTLINE = [{"x": 1.0, "y": 1.0}, {"x": 2.0, "y": 1.0}, {"x": 2.0, "y": 2.0}, {"x": 1.0, "y": 1.0}]


class _BlockerBridge(_Bridge):
    """One light-blocking object; vtt_object_outlines answers `outlines` or raises `refusal`."""

    def __init__(self, captures, outlines=None, refusal=None, state="completed"):
        super().__init__(captures, state=state)
        self.outlines = outlines
        self.refusal = refusal
        self.bounds_reads = 0

    def request(self, cmd, **params):
        if cmd == "list_elements" and params["kind"] == "objects":
            self.calls.append(cmd)
            self.bounds_reads += bool(params.get("include_bounds"))
            obj = {
                "id": 5,
                "kind": "object",
                "block_light": True,
                "position": [1280, 1024],
                "texture_size": [256, 256],
                "scale": 1,
                "rotation": 0,
            }
            return {"elements": [obj] if params["offset"] == 0 else [], "total": 1}
        if cmd == "vtt_object_outlines":
            self.calls.append(cmd)
            if self.refusal:
                raise BridgeCommandError(self.refusal, cmd)
            return {"outlines": self.outlines}
        return super().request(cmd, **params)


def _blockers(captures, monkeypatch, **kwargs):
    bridge = _BlockerBridge(captures, **kwargs)
    monkeypatch.setattr(server.bridge, "request", bridge.request)
    return bridge


def test_native_outlines_are_written_and_boxes_are_not_read(tmp_path, captures, monkeypatch):
    bridge = _blockers(captures, monkeypatch, outlines=[OUTLINE])
    server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    written = json.loads((tmp_path / "room.dd2vtt").read_text())
    assert written["objects_line_of_sight"] == [OUTLINE]
    assert bridge.bounds_reads == 0


def test_an_old_bridge_without_outlines_falls_back_to_boxes(tmp_path, captures, monkeypatch):
    bridge = _blockers(captures, monkeypatch, refusal="unknown cmd: vtt_object_outlines")
    result = server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    written = json.loads((tmp_path / "room.dd2vtt").read_text())
    assert len(written["objects_line_of_sight"]) == 1 and bridge.bounds_reads == 1
    assert "note" not in result


@pytest.mark.parametrize(
    "refusal",
    [
        "Paused in Dungeondraft: the user has paused AI edits from the Battlemap MCP Bridge panel.",
        "Dungeondraft is saving a.dungeondraft_map right now, and edits made during a save",
        "export op9 is still rendering (3 chunks so far), and it renders by moving the camera",
    ],
)
def test_a_busy_bridge_gets_boxes_and_a_note(tmp_path, captures, monkeypatch, refusal):
    bridge = _blockers(captures, monkeypatch, refusal=refusal)
    result = server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    written = json.loads((tmp_path / "room.dd2vtt").read_text())
    assert len(written["objects_line_of_sight"]) == 1 and bridge.bounds_reads == 1
    assert "drawn-area box" in result["note"]


@pytest.mark.parametrize("outlines", [[[{"x": "a"}]], [[{"x": float("nan"), "y": 1.0}]]])
def test_malformed_outlines_write_nothing(tmp_path, captures, monkeypatch, outlines):
    _blockers(captures, monkeypatch, outlines=outlines)
    with pytest.raises(BridgeProtocolError):
        server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    assert not (tmp_path / "room.dd2vtt").exists()


def test_another_outline_error_propagates_and_writes_nothing(tmp_path, captures, monkeypatch):
    _blockers(captures, monkeypatch, refusal="no level is current")
    with pytest.raises(BridgeCommandError, match="no level"):
        server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    assert not (tmp_path / "room.dd2vtt").exists()


def test_a_failed_render_raises_the_bridges_reason(tmp_path, captures, monkeypatch):
    _blockers(captures, monkeypatch, outlines=[OUTLINE], state="failed")
    with pytest.raises(ValidationError, match="renderer gave up"):
        server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"))
    assert not (tmp_path / "room.dd2vtt").exists()


def test_a_failed_native_export_raises_the_bridges_reason(tmp_path, captures, monkeypatch):
    bridge = _NativeBridge(captures, state="failed")
    monkeypatch.setattr(server.bridge, "request", bridge.request)
    with pytest.raises(ValidationError, match="renderer gave up"):
        server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"), native=True)


def test_every_outline_needle_is_still_in_the_bridge_source():
    """A rewording of a bridge refusal would silently turn the fallback into an error."""
    source = (
        Path(__file__).resolve().parents[2] / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"
    ).read_text()
    for needle, _reason in server._OUTLINE_REFUSALS:
        assert needle in source, needle


def test_native_on_an_old_bridge_says_to_install_the_new_one(tmp_path, captures, monkeypatch):
    bridge = _Bridge(captures)

    def request(cmd, **params):
        if cmd == "export_map":
            raise BridgeCommandError("unknown format 'dd2vtt'; use png, jpg or webp.", cmd)
        return bridge.request(cmd, **params)

    monkeypatch.setattr(server.bridge, "request", request)
    with pytest.raises(ValidationError, match="1.5.1 bridge"):
        server.export_dd2vtt(path=str(tmp_path / "room.dd2vtt"), native=True)
