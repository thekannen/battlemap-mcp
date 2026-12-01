"""All three are server-side conveniences over commands the bridge already has:
`pack` becomes one more AND-ed bridge term, a blank search is retried under
words that name the same thing, and an aimed screenshot is set_camera then
screenshot. Ideas from immortalBan's fork, re-implemented here.
"""

from __future__ import annotations

import asyncio
import io
import math

import pytest
from PIL import Image

from battlemap_mcp import server
from battlemap_mcp.asset_search import EQUIVALENT_WORDS, equivalent_queries
from battlemap_mcp.errors import ValidationError

CATALOGUE = [
    "res://textures/objects/furniture/carpet_red_01.png",
    "res://textures/objects/furniture/table_01.png",
    "res://packs/AbCd1234/textures/objects/carpet_blue.png",
    "res://packs/AbCd1234/textures/objects/barrel_02.png",
    "res://packs/Zz990000/textures/objects/barrel_03.png",
]
PACKS = {
    "included_in_this_map": [
        {"id": "AbCd1234", "name": "Tavern Things"},
        {"id": "Zz990000", "name": "Harbour Goods"},
    ],
    "installed_but_not_in_this_map": [{"id": "Qq111111", "name": "Forest Floor"}],
}


@pytest.fixture
def bridge(monkeypatch):
    sent: list[dict] = []

    def request(command, **params):
        sent.append({"cmd": command, **params})
        if command == "list_asset_packs":
            return PACKS
        if params.get("only"):
            return {"assets": params["only"], "colorable": [], "colorable_scanned": True}
        search = str(params.get("search", "")).lower()
        terms = [str(term).lower() for term in params.get("terms", [])]
        hits = [
            path
            for path in CATALOGUE
            if search in path.lower() and all(term in path.lower() for term in terms)
        ]
        return {
            "assets": hits[: params.get("limit", 100)],
            "matched": len(hits),
            "returned": len(hits),
            "total": len(CATALOGUE),
            "colorable": [],
            "colorable_scanned": True,
        }

    monkeypatch.setattr(server.bridge, "request", request)
    return sent


# --- pack= -----------------------------------------------------------------


@pytest.mark.parametrize("ref", ["AbCd1234", "abcd1234", "Tavern Things", "tavern"])
def test_pack_resolves_by_id_or_name_and_filters_in_the_bridge(bridge, ref):
    result = server.list_assets(search="carpet", pack=ref)

    assert result["pack"] == {"id": "AbCd1234", "name": "Tavern Things"}
    assert result["assets"] == ["res://packs/AbCd1234/textures/objects/carpet_blue.png"]
    assert bridge[-1]["terms"] == ["packs/abcd1234/"]


def test_pack_scopes_every_term_of_a_multi_search(bridge):
    result = server.list_assets(searches=["barrel", "carpet"], pack="Harbour")

    assert result["results"]["barrel"]["assets"] == [
        "res://packs/Zz990000/textures/objects/barrel_03.png"
    ]
    assert result["results"]["carpet"]["assets"] == []


def test_pack_scopes_ranked_candidates(bridge):
    server.list_assets(search="barrel", pack="Zz990000", match_mode="tokens")

    candidates = next(sent for sent in bridge if sent.get("terms") and not sent.get("only"))
    assert candidates["terms"] == ["barrel", "packs/zz990000/"]


def test_an_unknown_pack_is_refused_with_the_choices(bridge):
    with pytest.raises(ValidationError) as refused:
        server.list_assets(pack="Dungeon Bits")

    message = str(refused.value)
    assert "AbCd1234 (Tavern Things)" in message
    assert "Zz990000 (Harbour Goods)" in message
    assert not [sent for sent in bridge if sent["cmd"] == "list_assets"]


def test_an_installed_but_unincluded_pack_points_at_prepare_map_with_packs(bridge):
    with pytest.raises(ValidationError, match="prepare_map_with_packs"):
        server.list_assets(pack="Forest Floor")


def test_an_ambiguous_name_is_refused_rather_than_guessed(bridge, monkeypatch):
    PACKS_TWO = {
        "included_in_this_map": [
            {"id": "A1", "name": "Dungeon Walls"},
            {"id": "B2", "name": "Dungeon Props"},
        ]
    }
    monkeypatch.setattr(server.bridge, "request", lambda command, **params: PACKS_TWO)
    with pytest.raises(ValidationError, match="more than one"):
        server.list_assets(pack="dungeon")


def test_pack_and_vanilla_only_are_exclusive(bridge):
    with pytest.raises(ValidationError, match="not both"):
        server.list_assets(pack="AbCd1234", vanilla_only=True)


def test_pack_length_is_capped_in_the_schema():
    tool = next(t for t in asyncio.run(server.mcp.list_tools()) if t.name == "list_assets")
    assert tool.input_schema["properties"]["pack"]["maxLength"] == server.MAX_PACK_REF


# --- equivalent words --------------------------------------------------------


def test_equivalents_swap_one_word_in_place():
    assert equivalent_queries("rug") == ["carpet"]
    assert equivalent_queries("rug_red") == ["carpet_red"]
    assert equivalent_queries("rugs") == ["carpet"]
    assert equivalent_queries("Grey Column") == ["gray column", "grey pillar"]
    assert equivalent_queries("table") == []


@pytest.mark.parametrize(
    "different",
    [
        ("desk", "table"),
        ("gate", "door"),
        ("sconce", "lantern"),
        ("lantern", "lamp"),
        ("torch", "brazier"),
        ("letter", "paper"),
        ("mug", "tankard"),
        ("coffin", "sarcophagus"),
        ("chest", "trunk"),
        ("box", "crate"),
    ],
)
def test_related_but_different_words_are_never_equivalents(different):
    first, second = different
    assert second not in equivalent_queries(first)
    assert first not in equivalent_queries(second)


def test_each_word_belongs_to_one_group():
    words = [word for group in EQUIVALENT_WORDS for word in group]
    assert len(words) == len(set(words))


def test_a_blank_search_is_retried_and_labelled(bridge):
    result = server.list_assets(search="rug")

    assert result["matched_with"] == "carpet"
    assert "names the same thing" in result["note"]
    assert "res://textures/objects/furniture/carpet_red_01.png" in result["assets"]


def test_a_search_that_finds_something_is_never_reworded(bridge):
    result = server.list_assets(search="carpet")

    assert "matched_with" not in result
    assert [sent["search"] for sent in bridge] == ["carpet"]


def test_a_blank_with_no_equivalent_hit_lists_what_was_tried(bridge):
    result = server.list_assets(search="couch")

    assert result["assets"] == []
    assert result["also_tried"] == ["sofa"]


def test_multi_search_retries_each_blank_term_and_reports_it(bridge):
    result = server.list_assets(searches=["table", "rug", "desk"])

    assert "matched_with" not in result["results"]["table"]
    assert result["results"]["rug"]["matched_with"] == "carpet"
    assert result["results"]["desk"]["assets"] == []
    assert result["equivalents_used"] == {"rug": "carpet"}
    assert "desk" in result["note"]


def test_the_retry_keeps_the_pack_scope(bridge):
    result = server.list_assets(search="rug", pack="Tavern Things")

    assert result["assets"] == ["res://packs/AbCd1234/textures/objects/carpet_blue.png"]


# --- screenshot framing --------------------------------------------------------


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def camera(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_capture_root", lambda: tmp_path)
    calls: list[tuple[str, dict]] = []
    data = _png()

    def request(command, **params):
        calls.append((command, params))
        if command == "get_camera":
            return {"position": [0, 0], "zoom": 1.0, "viewport_size": [1000, 500]}
        if command == "set_camera":
            return {"position": [params.get("x"), params.get("y")], "zoom": params.get("zoom")}
        path = tmp_path / params["name"]
        path.write_bytes(data)
        return {"path": str(path)}

    monkeypatch.setattr(server.bridge, "request", request)
    return calls


def test_rect_frames_its_longer_side_then_shoots(camera):
    shown = server.screenshot(rect=[1000, 2000, 4000, 1000])

    assert [command for command, _ in camera] == ["get_camera", "set_camera", "screenshot"]
    assert camera[1][1] == {"x": 3000.0, "y": 2500.0, "zoom": 4.0}
    assert "Camera: center [3000.0, 2500.0], zoom 4.0" in shown[-1]


def test_a_tall_rect_fits_its_height(camera):
    server.screenshot(rect=[0, 0, 1000, 2000])
    assert camera[1][1]["zoom"] == 4.0


def test_center_and_tiles_across_set_position_and_zoom(camera):
    server.screenshot(center=[512, 768], tiles_across=10)
    assert camera[1][1] == {"x": 512, "y": 768, "zoom": 10 * 256 / 1000}


def test_center_alone_keeps_the_zoom(camera):
    server.screenshot(center=[512, 768])
    assert camera[1][1] == {"x": 512, "y": 768}


def test_an_unaimed_screenshot_does_not_touch_the_camera(camera):
    shown = server.screenshot()
    assert [command for command, _ in camera] == ["screenshot"]
    assert len(shown) == 2


def test_rect_and_center_together_are_refused(camera):
    with pytest.raises(ValidationError, match="not both"):
        server.screenshot(rect=[0, 0, 10, 10], center=[5, 5])
    assert camera == []


def test_a_flat_rect_is_refused_before_the_camera_moves(camera):
    with pytest.raises(ValidationError):
        server.screenshot(rect=[0, 0, 0, 100])
    assert [command for command, _ in camera] == ["get_camera"]


@pytest.fixture
def snapping_camera(camera, monkeypatch):
    """set_camera as the bridge does it: the nearest of the editor's own zoom
    levels by ratio, which can be closer in than the zoom asked for."""
    plain = server.bridge.request
    levels = (1.0, 2.0, 4.0, 5.0, 16.0, 40.0)

    def request(command, **params):
        reply = plain(command, **params)
        if command == "set_camera" and "zoom" in params:
            asked = params["zoom"]
            reply["zoom"] = min(levels, key=lambda level: abs(math.log(level / asked)))
        return reply

    monkeypatch.setattr(server.bridge, "request", request)
    return camera


def moves(calls):
    return [params for command, params in calls if command == "set_camera"]


@pytest.mark.parametrize(
    "needed,level",
    [
        (4.4, 5.0),  # nearest is 4, which shows about 91% of the area
        (5.2, 16.0),  # a wide gap between levels
        (17.0, 40.0),
        (4.0, 4.0),
    ],
)
def test_a_framed_rect_is_never_left_closer_than_it_needs(snapping_camera, needed, level):
    shown = server.screenshot(rect=[0, 0, needed * 1000, 500])

    assert f"zoom {level}," in shown[-1]
    assert [command for command, _ in snapping_camera][-1] == "screenshot"
    for move in moves(snapping_camera):
        assert (move["x"], move["y"]) == (needed * 500, 250)


def test_tiles_across_shows_at_least_that_many_tiles(snapping_camera):
    shown = server.screenshot(center=[0, 0], tiles_across=4.4 * 1000 / 256)

    assert "zoom 5.0," in shown[-1]


def test_an_area_wider_than_the_widest_zoom_stops_asking(snapping_camera):
    shown = server.screenshot(rect=[0, 0, 500_000, 500])

    assert "zoom 40.0," in shown[-1]
    assert len(moves(snapping_camera)) <= 12


def test_a_level_that_already_fits_is_not_asked_for_twice(snapping_camera):
    server.screenshot(rect=[0, 0, 3600, 500])  # 3.6 snaps outward, to 4

    assert len(moves(snapping_camera)) == 1


def test_framing_limits_are_in_the_schema():
    tool = next(t for t in asyncio.run(server.mcp.list_tools()) if t.name == "screenshot")
    props = tool.input_schema["properties"]

    def array(prop):
        return next(branch for branch in prop["anyOf"] if branch.get("type") == "array")

    def number(prop):
        return next(branch for branch in prop["anyOf"] if branch.get("type") == "number")

    assert array(props["rect"])["minItems"] == array(props["rect"])["maxItems"] == 4
    assert array(props["center"])["minItems"] == array(props["center"])["maxItems"] == 2
    assert number(props["tiles_across"])["exclusiveMinimum"] == 0
    assert number(props["tiles_across"])["maximum"] == server.MAX_TILES_ACROSS
