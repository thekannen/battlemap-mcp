"""ping's version_note when the bridge and this companion differ.

After update_companion installs a newer bridge, a chat still running the
older companion used to be told to install its own bridge, which would put
an older bridge over the newer one.
"""

from __future__ import annotations

from battlemap_mcp import server, updates


def _ping_with(monkeypatch, bridge_version: str) -> dict:
    reply = {"pong": True, "protocol": 25, "bridge_version": bridge_version}
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **p: dict(reply))
    return server.ping()


def _newer() -> str:
    major, minor, patch = updates.parse(server.__version__)
    return f"{major}.{minor}.{patch + 1}"


def test_a_newer_bridge_is_not_told_to_be_replaced(monkeypatch):
    note = _ping_with(monkeypatch, _newer())["version_note"]
    assert "Start a new chat" in note and "Do not install the bridge" in note
    assert "install_dungeondraft_bridge" not in note


def test_an_older_bridge_is_still_told_to_install_from_this_companion(monkeypatch):
    note = _ping_with(monkeypatch, "0.9.0")["version_note"]
    assert "install_dungeondraft_bridge" in note and "new chat" not in note


def test_an_unparsable_bridge_version_gets_the_install_advice(monkeypatch):
    note = _ping_with(monkeypatch, "dev-build")["version_note"]
    assert "install_dungeondraft_bridge" in note
