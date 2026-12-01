"""Warn before a pack's first load, which can crash Dungeondraft.

Measured 2026-11-29 (macOS, Dungeondraft 1.2.0.1): Dungeondraft builds a 64 px
thumbnail, `user://.thumbnails/<md5 of the res:// path>.png`, for every pack
image it has not cached, and while it does so for a pack that profile has
never loaded it crashed with heap corruption in 12 of 14 fresh processes; with
the cache complete, 0 of 11. The companion counts what is missing and says so.
It only lists the folder: it never writes into Dungeondraft's own folder.
The names were checked against a real warm cache: every listed image of four
packs (2MT Medieval Building, 2MT Furniture, 2M Forest Fungi, Crosshead's
Ghibli Pack) had its md5 there, 255 of 255 for Medieval Building, and the
pack images Dungeondraft does not list (wall end caps, preview.png, patterns
outside patterns/normal) had none.
"""

from __future__ import annotations

import hashlib

import pytest

from battlemap_mcp import pack_contents, server
from tests.test_pack_contents import ART, furniture, write_pack


@pytest.fixture(autouse=True)
def fresh_cache():
    pack_contents._cache.clear()
    yield
    pack_contents._cache.clear()


def md5(path: str) -> str:
    return hashlib.md5(path.encode()).hexdigest()


BED = "res://packs/FURN0001/textures/objects/Bed - Oak.webp"


def listed(pack) -> list[str]:
    return [path for rows in pack.assets.values() for path, _ in rows]


def test_a_thumbnail_is_named_by_the_md5_of_the_res_path():
    assert pack_contents.thumbnail_name(BED) == md5(BED)


def test_only_listed_images_without_a_cached_thumbnail_are_counted(tmp_path):
    pack = pack_contents.load_pack(furniture(tmp_path))
    paths = listed(pack)
    # Wall end caps and preview.png are pack images Dungeondraft never lists.
    assert BED in paths and not any(p.endswith(("_end.png", "preview.png")) for p in paths)
    thumbs = tmp_path / "user" / ".thumbnails"
    thumbs.mkdir(parents=True)
    (thumbs / f"{md5(BED)}.png").write_bytes(ART)
    (thumbs / "not-a-thumbnail.txt").write_bytes(b"")
    cached = pack_contents.cached_thumbnails(thumbs)
    assert pack_contents.images_without_thumbnail(pack, cached) == len(paths) - 1


def test_a_profile_with_no_thumbnails_folder_has_none_cached(tmp_path):
    assert pack_contents.cached_thumbnails(tmp_path / "missing") == set()


def test_a_pack_that_opted_out_is_not_counted(tmp_path):
    pack = pack_contents.load_pack(
        write_pack(
            tmp_path / "Closed.dungeondraft_pack",
            "CLOSED01",
            {"textures/objects/Bed - Secret.webp": ART},
            {pack_contents.OPT_OUT: False},
        )
    )
    assert pack_contents.images_without_thumbnail(pack, set()) is None


@pytest.fixture
def profile(tmp_path, monkeypatch):
    """A pack folder holding FURN0001 and an opted-out pack, and a user folder."""
    packs = tmp_path / "packs"
    packs.mkdir()
    furniture(packs)
    write_pack(
        packs / "Closed.dungeondraft_pack",
        "CLOSED01",
        {"textures/objects/Bed - Secret.webp": ART},
        {"name": "Closed Pack", pack_contents.OPT_OUT: False},
    )
    monkeypatch.setattr(pack_contents, "assets_directory", lambda: packs)
    thumbs = tmp_path / "user" / ".thumbnails"
    thumbs.mkdir(parents=True)
    return thumbs


def answer(thumbs, included, *, with_dir=True):
    reply = {
        "installed": [
            {"id": "FURN0001", "name": "Pack FURN0001", "version": "1.0"},
            {"id": "CLOSED01", "name": "Closed Pack", "version": "1.0"},
        ],
        "included_in_this_map": [{"id": i} for i in included],
        "installed_but_not_in_this_map": [],
    }
    if with_dir:
        reply["thumbnails_dir"] = str(thumbs)
    return reply


def test_list_asset_packs_counts_and_warns_for_an_uncached_pack(profile, monkeypatch):
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **_: answer(profile, ["FURN0001"]))
    before = sorted(profile.iterdir())
    result = server.list_asset_packs()
    entry = result["included_in_this_map"][0]
    assert entry["images_without_thumbnail"] > 0
    warning = result["thumbnail_warning"]
    assert "Pack FURN0001" in warning and "crash" in warning and "nothing is lost" in warning
    # The folder belongs to Dungeondraft: listed, never written, and its path
    # (which names the user) is not handed to the model.
    assert sorted(profile.iterdir()) == before
    assert "thumbnails_dir" not in result


def test_a_complete_cache_gives_no_warning(profile, monkeypatch):
    pack = pack_contents.load_pack(next(profile.parent.parent.glob("packs/Furniture*")))
    for path in listed(pack):
        (profile / f"{md5(path)}.png").write_bytes(ART)
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **_: answer(profile, ["FURN0001"]))
    result = server.list_asset_packs()
    assert result["included_in_this_map"][0]["images_without_thumbnail"] == 0
    assert "thumbnail_warning" not in result


def test_an_opted_out_pack_is_named_but_not_counted(profile, monkeypatch):
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **_: answer(profile, ["CLOSED01"]))
    result = server.list_asset_packs()
    assert result["included_in_this_map"][0]["images_without_thumbnail"] is None
    assert "thumbnail_warning" not in result


def test_an_older_bridge_gets_no_count_and_no_warning(profile, monkeypatch):
    monkeypatch.setattr(
        server.bridge,
        "request",
        lambda cmd, **_: answer(profile, ["FURN0001"], with_dir=False),
    )
    result = server.list_asset_packs()
    assert "images_without_thumbnail" not in result["included_in_this_map"][0]
    assert "thumbnail_warning" not in result


def test_an_unreadable_pack_folder_gives_no_count(profile, monkeypatch):
    def no_folder():
        raise server.ValidationError("no asset pack folder")

    monkeypatch.setattr(pack_contents, "assets_directory", no_folder)
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **_: answer(profile, ["FURN0001"]))
    result = server.list_asset_packs()
    assert "images_without_thumbnail" not in result["included_in_this_map"][0]
    assert "thumbnail_warning" not in result


def test_prepare_map_with_packs_warns_for_a_requested_pack(profile, monkeypatch, tmp_path):
    source = tmp_path / "work.dungeondraft_map"
    source.write_text("{}")
    saves = tmp_path / "saves"
    saves.mkdir()
    state = {"instance": 1, "map": str(source), "saves": 0}

    def request(cmd, **params):
        if cmd == "list_asset_packs":
            return answer(profile, [])
        if cmd == "get_status":
            return {
                "map_open": True,
                "map_file": state["map"],
                "bridge_instance": state["instance"],
                "map_size_woxels": [2048, 2048],
                "saving": {
                    "in_flight": False,
                    "saves_seen": state["saves"],
                    "last_saved": state["map"] if state["saves"] else "",
                    "tracked": True,
                    "unsaved_edits": 0,
                },
            }
        if cmd == "get_save_directory":
            return {"effective": str(saves)}
        if cmd == "save_map":
            state["saves"] += 1
            return {"started": True, "path": state["map"]}
        if cmd == "open_map":
            state["map"], state["instance"] = params["path"], state["instance"] + 1
            return {"opening": params["path"], "async": True}
        raise AssertionError(f"unscripted {cmd}")

    monkeypatch.setattr(server.bridge, "request", request)
    monkeypatch.setattr(server.time, "sleep", lambda _s: None)
    monkeypatch.setattr(server, "prepare_map_file", lambda source, destination, manifest: {})
    report = server.prepare_map_with_packs("copy", packs=["FURN0001"])
    assert report["thumbnails"][0]["id"] == "FURN0001"
    assert report["thumbnails"][0]["images_without_thumbnail"] > 0
    warning = report["thumbnail_warning"]
    assert "crash" in warning and "saved first" in warning and "reopen" in warning


def test_counting_works_on_a_python_whose_md5_is_refused_for_security(profile, monkeypatch):
    """A FIPS-mode OpenSSL refuses md5 unless the caller says it is not for security."""
    real = hashlib.md5

    def fips_md5(data=b"", *, usedforsecurity=True):
        if usedforsecurity:
            raise ValueError("[digital envelope routines] unsupported")
        return real(data, usedforsecurity=False)

    monkeypatch.setattr(pack_contents.hashlib, "md5", fips_md5)
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **_: answer(profile, ["FURN0001"]))
    result = server.list_asset_packs()
    assert result["included_in_this_map"][0]["images_without_thumbnail"] > 0


def test_a_pack_folder_that_cannot_be_listed_gives_no_count(profile, monkeypatch):
    def unreadable(folder, mounted):
        raise PermissionError("denied")

    monkeypatch.setattr(pack_contents, "discover", unreadable)
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **_: answer(profile, ["FURN0001"]))
    result = server.list_asset_packs()
    assert "images_without_thumbnail" not in result["included_in_this_map"][0]
    assert "thumbnail_warning" not in result


def test_an_included_pack_with_no_file_on_disk_is_not_counted(profile, monkeypatch):
    monkeypatch.setattr(
        server.bridge, "request", lambda cmd, **_: answer(profile, ["FURN0001", "GONE0001"])
    )
    result = server.list_asset_packs()
    entries = {e["id"]: e for e in result["included_in_this_map"]}
    assert entries["FURN0001"]["images_without_thumbnail"] > 0
    assert entries["GONE0001"].get("images_without_thumbnail") is None
    assert "GONE0001" not in result["thumbnail_warning"]
