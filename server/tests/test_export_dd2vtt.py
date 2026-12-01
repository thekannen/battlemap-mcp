"""export_dd2vtt writes one file the caller named, whole, and only a VTT file."""

from __future__ import annotations

import io
import json
import os

import pytest
from PIL import Image

from battlemap_mcp import server
from battlemap_mcp.errors import ValidationError


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 32), "grey").save(buffer, "PNG")
    return buffer.getvalue()


class _Bridge:
    """A 10x8-tile map with one wall, answering the export as a completed render."""

    def __init__(self, captures, map_file="", walls_total=None):
        self.captures = captures
        self.map_file = map_file
        self.walls_total = walls_total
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
