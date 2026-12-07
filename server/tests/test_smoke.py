"""Proves the pytest harness runs with Dungeondraft closed."""

import asyncio

import pytest

from battlemap_mcp import server
from battlemap_mcp.errors import ValidationError


def test_package_imports_without_a_bridge():
    from battlemap_mcp import bridge_client

    assert bridge_client.BridgeClient(port=1, token="test").port == 1


def test_server_module_imports_and_registers_all_tools():
    """Safe with Dungeondraft closed: `BridgeClient.token` is a lazy
    `cached_property` (see bridge_client.py), so building the module-level
    `bridge` object never touches the filesystem or the socket.
    """
    from battlemap_mcp import server

    tools = asyncio.run(server.mcp.list_tools())
    tool_names = {t.name for t in tools}

    assert len(tools) >= 64
    # Spot-check a handful spanning read, create, and async-render tools
    # rather than trust the count alone.
    for expected in (
        "ping",
        "get_status",
        "get_composition_snapshot",
        "place_object",
        "draw_wall",
        "export_map",
        "scatter_objects",
        "inspect_dungeondraft_installation",
        "install_dungeondraft_bridge",
    ):
        assert expected in tool_names, f"tool {expected!r} did not register"


def test_composition_snapshot_forwards_a_read_only_request(monkeypatch):
    """The aesthetics workflow needs a compact map fact summary, not a score."""
    expected = {
        "map_size_woxels": [2048, 1536],
        "grid": {"columns": 3, "rows": 3},
        "by_kind": {"objects": {"count": 2, "bounds": [100, 200, 400, 500]}},
    }
    seen = {}

    def request(command, **params):
        seen["command"] = command
        seen["params"] = params
        return expected

    monkeypatch.setattr(server.bridge, "request", request)

    assert server.get_composition_snapshot() == expected
    assert seen == {"command": "get_composition_snapshot", "params": {}}


def test_list_assets_can_request_only_vanilla_assets(monkeypatch):
    """Large custom libraries must not crowd vanilla assets out of a colour scan."""
    from battlemap_mcp import server

    seen = {}

    def request(command, **params):
        seen["command"] = command
        seen["params"] = params
        return {"assets": []}

    monkeypatch.setattr(server.bridge, "request", request)

    assert server.list_assets("Objects", "chair", 200, vanilla_only=True) == {"assets": []}
    assert seen == {
        "command": "list_assets",
        "params": {
            "category": "Objects",
            "search": "chair",
            "limit": 200,
            "vanilla_only": True,
        },
    }


def test_render_timeout_raises_bridge_unavailable(tmp_path):
    """export_map's wait for the async render (server.py) must surface as the
    specific `BridgeUnavailableError`, not the bare base — the same class of
    bug fixed for the token-file reads in bridge_client.py."""
    from battlemap_mcp.errors import BridgeUnavailableError
    from battlemap_mcp.server import _wait_for_file

    with pytest.raises(BridgeUnavailableError):
        _wait_for_file(str(tmp_path / "never-appears.png"), timeout=0.05)


def test_server_instructions_cover_the_traps():
    """The server-level `instructions` string is the only cross-cutting guidance
    a model gets — per-tool docstrings cannot tell it that floors come in four
    systems, or that guessing an asset path is what to avoid. Each rule below
    corresponds to a mistake actually made against this bridge, so if one is
    dropped the guidance has regressed.
    """
    from battlemap_mcp.server import INSTRUCTIONS

    for rule in (
        "NEVER GUESS",  # a bad asset path destabilised the app
        "256 woxels",  # coordinate system
        "scatter_objects",  # the furnished-vs-placed distinction
        "screenshot",  # build, look, adjust
        "shadow",  # supports visual depth along relevant structure
        # After another client undid a rock, Claude said it was still there
        # without a tool call, reasoning that it had made no edits itself.
        "never answer from memory",
        "y grows DOWN",  # Codex called y=390 the lower-left corner
        "saved file path",  # The image reached the model, never the user
        "get_skill",
    ):
        assert rule in INSTRUCTIONS, f"guidance lost its {rule!r} rule"


# Rules that belong to one tool live in that tool's description, where the
# model reads them when it is about to make that call. The instructions carry
# only what applies before or without a call: the session contract, routing,
# and the shared-map warning. Claude Code defers MCP tools until a schema is
# fetched, so the instructions also serve as the index of which tools exist.
RULES_ON_TOOLS = {
    "place_object": (
        "baked at placement",
        "modulate",
        "flat red",
        # Dungeondraft's default colour is named as a fallback, never applied.
        "#6b3834",
        "if nothing fits better",
    ),
    "place_objects": ("#6b3834", "if nothing fits better"),
    # The mod samples the texture: a red mask takes the floor tint too.
    "place_pattern": ("red colour mask", "texture_red_mask"),
    "build_room": ("floor_color", "red colour mask"),
    "set_grid": ("View menu", "not saved"),
    "get_snap_settings": ("only when the user asks for exact",),
    "open_map": ("discard_unsaved",),
    "redo": ("skipped",),
    "rollback_checkpoint": ("skipped",),
    "modify_object": ("color is REFUSED", "modulate"),
    "scatter_objects": ("baked at placement",),
    "undo": ("terrain / cave", "1000 steps", "skipped"),
    "delete_element": ("undo()", "cannot be deleted"),
    "set_camera": ("LARGER = zoomed OUT",),
    "fit_elements": ("woxels-per-pixel",),
    "save_map": ("DROPS edits",),
    "get_status": ("saving.in_flight",),
    "export_map": ("Universal VTT",),
    "screenshot": ("give them that",),
    "set_ambient_light": ("look at a render", "has to read"),
}


def test_tool_specific_rules_live_on_their_tool():
    """Moving a rule out of the instructions must not lose it."""
    # Line breaks are folded, so a rule may wrap in the description.
    # A hard limit belongs in the parameter schema, so its descriptions count too.
    tools = {
        t.name: " ".join(
            " ".join(
                [
                    t.description or "",
                    *(
                        str(p.get("description") or "")
                        for p in (t.input_schema.get("properties") or {}).values()
                    ),
                ]
            ).split()
        ).lower()
        for t in asyncio.run(server.mcp.list_tools())
    }
    missing = [
        f"{name}: {rule!r}"
        for name, rules in RULES_ON_TOOLS.items()
        for rule in rules
        if rule.lower() not in tools[name]
    ]
    assert not missing, missing


def test_server_instructions_fit_the_client_budget():
    """A client was observed cutting instructions at 2048 characters, mid-word.

    Everything past that point — colour, saving, undo, the working order — never
    reached the model, so the guidance above only counts if it arrives whole.
    This is a project compatibility target, not an MCP protocol limit: detail
    belongs in the tool descriptions and skills, which load on their own.
    """
    from battlemap_mcp.server import INSTRUCTIONS

    # Headroom below the 2,048 cut, so a rule added later is not the one lost.
    assert len(INSTRUCTIONS) <= 1950, f"instructions are {len(INSTRUCTIONS)} characters"


def test_list_assets_substring_mode_is_a_single_unchanged_call(monkeypatch):
    """The default path must not gain a round trip or change its params."""
    from battlemap_mcp import server

    calls = []

    def request(command, **params):
        calls.append(params)
        return {"assets": ["res://textures/portals/door_01.png"], "colorable": []}

    monkeypatch.setattr(server.bridge, "request", request)
    server.list_assets(category="Portals", search="door", limit=5)

    assert len(calls) == 1, "substring mode must not survey the whole category"
    assert calls[0] == {"category": "Portals", "search": "door", "limit": 5}


def test_list_assets_ranked_mode_filters_then_asks_for_the_winners(monkeypatch):
    """Ranking scores CANDIDATES the bridge filtered, then re-queries the winners.

    It used to pull the whole category across to rank it here, which on a
    141,197-asset library crossed the bridge's own buffer cap: the connection
    was dropped mid-response and every ranked search failed. The filter is what
    keeps the transfer bounded; the second call is what keeps `colorable`
    populated for the handful the caller chooses between, because colour is
    baked at placement.
    """
    from battlemap_mcp import server

    library = [
        "res://textures/objects/furniture/tables/round_table_01.png",
        "res://textures/objects/furniture/chairs/bar_chair.png",
    ]
    calls = []

    def request(command, **params):
        calls.append(params)
        if "only" in params:
            return {
                "assets": params["only"],
                "colorable": ["res://textures/objects/furniture/tables/round_table_01.png"],
                "colorable_scanned": True,
                "note": "scanned",
            }
        return {"assets": library, "total": len(library)}

    monkeypatch.setattr(server.bridge, "request", request)
    result = server.list_assets(category="Objects", search="table round", match_mode="tokens")

    assert len(calls) == 2, "expected a candidate call and a by-name detail call"
    assert calls[0]["terms"] == ["table", "round"], "the bridge must do the filtering"
    assert calls[0]["limit"] == server.RANK_CANDIDATE_LIMIT
    assert "search" not in calls[0], "a ranked search filters by terms, not substring"
    assert calls[1]["only"] == result["assets"]
    # word order ignored, and the chair is not dragged in by a partial hit
    assert result["assets"] == ["res://textures/objects/furniture/tables/round_table_01.png"]
    assert result["match_mode"] == "tokens"
    assert result["scores"] and result["colorable_scanned"] is True


def test_list_assets_ranked_miss_explains_itself_without_a_second_call(monkeypatch):
    """An empty ranked result should say why, not look like an empty category."""
    from battlemap_mcp import server

    calls = []

    def request(command, **params):
        calls.append(params)
        return {"assets": ["res://textures/portals/door_01.png"], "total": 1}

    monkeypatch.setattr(server.bridge, "request", request)
    result = server.list_assets(search="bougainvillea", match_mode="fuzzy", min_score=0.9)

    assert len(calls) == 1, "nothing to re-query, so no second round trip"
    assert result["assets"] == []
    assert "string matching, not meaning" in result["note"]


def test_list_assets_rejects_an_unknown_match_mode():
    from battlemap_mcp import server

    with pytest.raises(ValidationError):
        server.list_assets(search="door", match_mode="semantic")


def test_list_assets_rejects_an_out_of_range_min_score():
    from battlemap_mcp import server

    with pytest.raises(ValidationError):
        server.list_assets(search="door", match_mode="fuzzy", min_score=1.4)


def test_read_all_pages_until_it_has_every_element(monkeypatch):
    """The validators asked for a flat 1000 and used whatever came back."""
    from battlemap_mcp import server

    library = [{"id": i} for i in range(1200)]
    offsets: list[int] = []

    def request(command, **params):
        assert command == "list_elements", command
        offset, limit = params["offset"], params["limit"]
        offsets.append(offset)
        batch = library[offset : offset + limit]
        return {"elements": batch, "count": len(batch), "total": len(library)}

    monkeypatch.setattr(server.bridge, "request", request)
    elements, coverage = server._read_all("objects")
    assert len(elements) == 1200
    assert coverage == {"kind": "objects", "total": 1200, "read": 1200, "complete": True}
    assert len(offsets) > 1, "it has to actually page, not ask once"


def test_a_partly_read_map_is_never_reported_clean():
    from battlemap_mcp import server

    report = server._with_coverage(
        {"ok": True}, [{"kind": "objects", "total": 5000, "read": 1000, "complete": False}]
    )
    assert report["ok"] is False, "an unread remainder cannot be a clean verdict"
    assert report["complete"] is False
    assert "INCOMPLETE" in report["note"]
    assert "objects 1000 of 5000" in report["note"]


def test_incomplete_coverage_keeps_the_reports_own_note():
    from battlemap_mcp import server

    report = server._with_coverage(
        {"ok": True, "note": "these points are still the default terrain"},
        [{"kind": "walls", "total": 9, "read": 2, "complete": False}],
    )
    assert "these points are still the default terrain" in report["note"]
    assert "INCOMPLETE" in report["note"]


def test_a_complete_read_leaves_the_verdict_untouched():
    from battlemap_mcp import server

    report = server._with_coverage(
        {"ok": True}, [{"kind": "objects", "total": 12, "read": 12, "complete": True}]
    )
    assert report["ok"] is True
    assert report["complete"] is True
    assert "note" not in report


def test_ranked_search_says_when_it_scored_only_part_of_what_matched(monkeypatch):
    """A match past the candidate cap returned "nothing scored", advising a
    broader search that could not possibly have helped."""
    from battlemap_mcp import server

    def request(command, **params):
        if params.get("terms"):
            return {
                "assets": [f"res://textures/objects/thing_{i}.png" for i in range(10)],
                "matched": 140000,
                "total": 140000,
            }
        return {"assets": [], "colorable": [], "colorable_scanned": True}

    monkeypatch.setattr(server.bridge, "request", request)
    result = server.list_assets(
        category="Objects", search="bougainvillea", match_mode="fuzzy", min_score=0.9
    )
    assert result["survey_complete"] is False
    assert result["surveyed"] == 10
    assert "NOT a reliable" in result["note"]


def test_a_fuzzy_search_filters_on_prefixes_so_a_typo_still_reaches_the_asset(monkeypatch):
    """ "barrle" cannot filter for itself; "bar" can, and fuzzy scoring does the rest."""
    from battlemap_mcp import server

    seen = {}

    def request(command, **params):
        if params.get("terms"):
            seen["terms"] = params["terms"]
            return {"assets": ["res://textures/objects/barrel_01.png"], "matched": 1}
        return {"assets": params.get("only", []), "colorable": [], "colorable_scanned": True}

    monkeypatch.setattr(server.bridge, "request", request)
    result = server.list_assets(category="Objects", search="barrle", match_mode="fuzzy")

    assert seen["terms"] == ["bar"]
    assert result["assets"] == ["res://textures/objects/barrel_01.png"]


def test_ranked_search_counts_matches_not_just_what_it_returned(monkeypatch):
    """`matched` was assigned after the limit, so it echoed `returned`."""
    from battlemap_mcp import server

    library = [f"res://textures/objects/round_table_{i:02d}.png" for i in range(12)]

    def request(command, **params):
        if params.get("terms"):
            return {"assets": library, "matched": len(library), "total": len(library)}
        return {"assets": params.get("only", []), "colorable": [], "colorable_scanned": True}

    monkeypatch.setattr(server.bridge, "request", request)
    result = server.list_assets(
        category="Objects", search="round table", limit=3, match_mode="tokens"
    )
    assert result["returned"] == 3
    assert result["matched"] == 12, "12 assets match; only 3 were returned"
    assert result["survey_complete"] is True


def test_dig_cave_accepts_a_single_chamber_point(monkeypatch):
    """Its own docstring says ">= 1. A single point digs one circular chamber",
    and the mod implements it — a validator requiring two broke it before it
    reached the bridge."""
    from battlemap_mcp import server

    seen = {}

    def request(command, **params):
        seen["command"] = command
        seen["points"] = params.get("points")
        return {"ok": True}

    monkeypatch.setattr(server.bridge, "request", request)
    server.dig_cave(points=[[256, 256]], radius=128)
    assert seen["command"] == "dig_cave"
    assert seen["points"] == [[256, 256]]


def test_dig_cave_fills_rock_back_in_with_dig_false(monkeypatch):
    """The cave recipe told the model to pass `erase` / `value: false`. Neither
    is a parameter of this tool, and an unknown argument is dropped at the
    boundary — so the request reached the bridge as an ordinary dig and carved
    MORE rock instead of filling it."""
    from battlemap_mcp import server

    seen = {}

    def request(command, **params):
        seen.update({"command": command, **params})
        return {"ok": True}

    monkeypatch.setattr(server.bridge, "request", request)
    server.dig_cave(points=[[256, 256]], radius=128, dig=False)
    assert seen["command"] == "dig_cave"
    assert seen["dig"] is False, "filling rock back in is dig=False"


def test_the_cave_recipe_names_parameters_this_tool_actually_has():
    """A skill that names a parameter which does not exist fails SILENTLY, so
    the prose has to be checked against the real signature."""
    import inspect
    import pathlib
    import re

    from battlemap_mcp import server

    names = set(inspect.signature(server.dig_cave).parameters)
    repo = pathlib.Path(__file__).resolve().parents[2]
    prose = (repo / "skills" / "battlemap-environments" / "SKILL.md").read_text()
    # the recipe's own section, not the whole file
    section = prose.split("## Caves are carved")[1].split("\n## ")[0]
    assert "`dig=False`" in section, "the recipe must name the real parameter"
    # Every backticked ASSIGNMENT in the section has to name a real parameter.
    # Prose may still MENTION a wrong name to warn against it ("the parameter is
    # `dig`, not `erase`"), which is why this checks assignments rather than
    # words — the original defect was an instruction to pass `erase`, and an
    # unknown argument is dropped silently at the boundary.
    assignments = {m.group(1) for m in re.finditer(r"`(\w+)\s*=", section)}
    unknown = sorted(assignments - names)
    assert not unknown, f"the recipe tells the model to pass {unknown}, which dig_cave has no"


def test_colourability_survives_the_bridge_reporting_it_as_indices(monkeypatch):
    """The bridge reports `colorable` as indices into `assets` — repeating the
    paths was 47% of a listing's bytes. Older bridges reported paths."""
    from battlemap_mcp import server

    assets = ["res://a.png", "res://b.png", "res://c.png"]
    assert server._colorable_paths({"assets": assets, "colorable": [0, 2]}) == [
        "res://a.png",
        "res://c.png",
    ]
    assert server._colorable_paths({"assets": assets, "colorable": ["res://b.png"]}) == [
        "res://b.png"
    ]
    assert server._colorable_paths({"assets": assets, "colorable": [9]}) == []
    assert server._colorable_paths({"assets": assets}) == []


@pytest.mark.parametrize("slot", [4, 7])
def test_terrain_slots_4_to_7_reach_the_bridge(monkeypatch, slot):
    sent = {}
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **params: sent.update(params) or {})
    server.paint_terrain(slot=slot, x=0, y=0)
    assert sent["slot"] == slot
