"""Colourable objects: name Dungeondraft's default colour, but never apply it unasked.

Applying #6b3834 to every uncoloured colourable placement logged an
ArgumentNullException per object (and measured twice as slow for 100 on
Windows, though not on macOS), and it took away the model's cue to choose a
fitting colour.
"""

from __future__ import annotations

from battlemap_mcp import server


def test_place_object_sends_no_colour_unasked(monkeypatch):
    sent: list[dict] = []

    def request(command, **params):
        sent.append(params)
        return {"id": 1}

    monkeypatch.setattr(server.bridge, "request", request)
    server.place_object(asset="res://textures/objects/decor/floor/carpet_01.png", x=0, y=0)
    assert all("color" not in params for params in sent), sent
