"""paint_material refuses brush sizes the engine cannot paint (above 6)."""

import re
from pathlib import Path

import pytest

from battlemap_mcp import server
from battlemap_mcp.errors import ValidationError

MOD = Path(__file__).resolve().parents[2] / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"


def test_tool_limit_matches_the_bridge():
    match = re.search(r"^const MAX_MATERIAL_SIZE := (\d+)$", MOD.read_text(encoding="utf-8"), re.M)
    assert match and int(match.group(1)) == 6


@pytest.mark.parametrize("size", [7, 20, 0])
def test_sizes_outside_one_to_six_are_refused(size):
    with pytest.raises(ValidationError):
        server.paint_material(points=[[100, 100]], asset="res://x", size=size)
