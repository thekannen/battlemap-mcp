"""arrange_objects reports an asset whose art cannot be fitted as a refusal."""

from __future__ import annotations

import pytest

from battlemap_mcp import server


def test_a_zero_sized_drawn_area_is_a_validation_error(monkeypatch):
    """layout.art_from raised a plain ValueError, which the adapter called a companion bug."""
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **_: {})
    monkeypatch.setattr(
        server, "_sizes_by_path", lambda answer: {"blank.png": ([256, 256], [0, 0, 0, 0])}
    )
    with pytest.raises(server.ValidationError, match="No changes were made"):
        server._arrange_art(["blank.png"], 1.0)
