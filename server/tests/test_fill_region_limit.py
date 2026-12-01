"""fill_region's point cap is the bridge's, and it reaches the model in the schema."""

import asyncio
import re
from pathlib import Path

from battlemap_mcp import server

ROOT = Path(__file__).resolve().parents[2]
MOD = ROOT / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"


def test_fill_region_points_cap_matches_the_bridge():
    match = re.search(r"^const MAX_FILL_POINTS := (\d+)$", MOD.read_text(encoding="utf-8"), re.M)
    assert match, "the bridge no longer declares MAX_FILL_POINTS"
    cap = int(match.group(1))
    tool = next(t for t in asyncio.run(server.mcp.list_tools()) if t.name == "fill_region")
    schema = tool.input_schema["properties"]["points"]
    [array] = [branch for branch in schema.get("anyOf", [schema]) if branch.get("type") == "array"]
    assert array["maxItems"] == cap
    assert f"3 to {cap} points" in (tool.description or "")
