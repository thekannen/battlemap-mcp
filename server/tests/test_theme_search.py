"""list_assets(theme=): a theme searched as the words Theme Search gives it.

Moulk's Theme Search maps a theme to the words its assets are named with. The
bridge asks the mod (`theme_terms`), keeps the words Dungeondraft's object
index holds, at most MAX_SEARCHES of them, and the server searches those as
an ordinary multi-search, so the search cost stays bounded whatever the theme.
"""

from __future__ import annotations

import pytest

from battlemap_mcp import server
from battlemap_mcp.errors import ValidationError

CATALOGUE = [
    "res://textures/objects/furniture/table_long_02.png",
    "res://textures/objects/kitchen/stove_01.png",
    "res://textures/objects/containers/barrel_01.png",
]


def _bridge(monkeypatch, theme_answer):
    sent: list[dict] = []

    def request(command, **params):
        sent.append({"cmd": command, **params})
        if command == "theme_terms":
            return theme_answer
        search = params.get("search", "")
        hits = [path for path in CATALOGUE if search in path]
        return {
            "assets": hits,
            "matched": len(hits),
            "returned": len(hits),
            "total": len(CATALOGUE),
            "colorable": [],
            "colorable_scanned": True,
        }

    monkeypatch.setattr(server.bridge, "request", request)
    return sent


def test_a_theme_searches_the_words_the_mod_gives(monkeypatch):
    sent = _bridge(
        monkeypatch,
        {
            "theme": "kitchen",
            "found": True,
            "terms": ["stove", "table"],
            "terms_from_mod": 161,
            "words_in_index": 57,
            "related_themes": [],
        },
    )
    result = server.list_assets(theme=" kitchen ")
    assert sent[0] == {"cmd": "theme_terms", "theme": "kitchen"}
    assert [m["search"] for m in sent[1:]] == ["stove", "table"]
    assert list(result["results"]) == ["stove", "table"]
    assert result["theme"] == {
        "theme": "kitchen",
        "found": True,
        "terms": ["stove", "table"],
        "words_in_index": 57,
        "related_themes": [],
    }


def test_a_word_with_no_indexed_terms_is_searched_as_itself(monkeypatch):
    sent = _bridge(
        monkeypatch,
        {"theme": "Barrel", "found": False, "terms": [], "words_in_index": 0},
    )
    result = server.list_assets(theme="Barrel")
    assert [m["search"] for m in sent[1:]] == ["barrel"]
    assert result["theme"]["found"] is False
    assert result["results"]["barrel"]["returned"] == 1


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"theme": "kitchen", "search": "stove"}, "not more than one"),
        ({"theme": "kitchen", "searches": ["stove"]}, "not more than one"),
        ({"theme": "kitchen", "category": "Walls"}, "Objects only"),
    ],
)
def test_a_theme_with_other_terms_or_another_category_is_refused(monkeypatch, kwargs, message):
    def never(cmd, **_):
        raise AssertionError(f"{cmd} reached the bridge")

    monkeypatch.setattr(server.bridge, "request", never)
    with pytest.raises(ValidationError, match=message):
        server.list_assets(**kwargs)


def test_the_schema_bounds_the_theme():
    schema = server.mcp._tool_manager.get_tool("list_assets").parameters["properties"]["theme"]
    assert schema["maxLength"] == server.MAX_THEME_CHARS == 64
    assert "Theme Search" in schema["description"]
