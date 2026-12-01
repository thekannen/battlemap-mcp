"""Which copy of the skills get_skill serves, seen through a real MCP client."""

from __future__ import annotations

import asyncio
import json
import socket
import urllib.request
from pathlib import Path

import pytest
from mcp.client import Client

from battlemap_mcp import installer, server, skill_updates, skills, updates
from battlemap_mcp import signed_manifest as sm
from battlemap_mcp.errors import ValidationError
from tests.signing_helpers import new_key
from tests.test_skill_updates import plant, skill_files

PACKED = installer.skills_payload_root()


def _call(name: str, arguments: dict) -> str:
    async def run():
        async with Client(server.mcp) as client:
            return await client.call_tool(name, arguments)

    result = asyncio.run(run())
    assert not result.is_error, result.content[0].text
    return result.content[0].text


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("BATTLEMAP_MCP_UPDATE_CHECK", "1")
    monkeypatch.setattr(sm, "floor_path", lambda: tmp_path / "floor.json")
    monkeypatch.setattr(skill_updates, "default_cache_root", lambda: tmp_path / "cache")
    monkeypatch.setattr(server, "_bridge_protocol", None)
    monkeypatch.setattr(server, "_skill_fallback", None)
    monkeypatch.setattr(server, "_skill_choice", None)


@pytest.fixture
def no_network(monkeypatch):
    calls: list[str] = []

    def refuse(*args, **_kwargs):
        calls.append(repr(args[:2]))
        raise AssertionError("get_skill must never touch the network")

    real_connect = socket.socket.connect

    def connect(sock, address, *args):
        # Windows asyncio builds its event loop's self-pipe over loopback.
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return real_connect(sock, address, *args)
        return refuse(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    return calls


def packed_copy(tmp_path: Path, sequence: int) -> Path:
    """The real packed skills, with a sequence as a release build records one."""
    root = tmp_path / "packed"
    for key in skills.files():
        (root / key).parent.mkdir(parents=True, exist_ok=True)
        (root / key).write_text(skills.Library(PACKED).text(key), encoding="utf-8")
    (root / "skill-index.json").write_bytes(PACKED.joinpath("skill-index.json").read_bytes())
    (root / "skills-sequence.json").write_text(json.dumps({"sequence": sequence}))
    return root


def downloaded_files() -> dict[str, bytes]:
    """A downloaded set that only uses tools and arguments the companion has."""
    return skill_files(uses={"get_status": [], "build_room": ["rect"]})


# No production key: exactly today's behaviour


def test_without_a_key_every_file_is_the_packed_text_and_nothing_is_fetched(
    tmp_path, no_network, no_trusted_keys
):
    # A validly signed, newer set in the cache must make no difference.
    private, _ = new_key()
    plant(tmp_path / "cache", private, downloaded_files(), sequence=99)

    listing = json.loads(_call("get_skill", {}))
    assert listing["served"] == {"source": "packed", "reason": "no production key configured"}
    before = skills.listing()
    assert {k: v for k, v in listing.items() if k != "served"} == before
    library = skills.Library(PACKED)
    for key in skills.files():
        served = _call("get_skill", {"file": key})
        body = served.rsplit("\n\n---\n[", 1)[0]
        assert body == library.text(key).replace("\r\n", "\n").rstrip("\n"), key
    for entry_ in before["skills"]:
        assert _call("get_skill", {"name": entry_["name"]}) == skills.read(name=entry_["name"])
    assert no_network == []


def test_the_listing_without_a_key_only_gains_the_served_field(no_trusted_keys):
    listing = server.get_skill()
    assert set(listing) == {"skills", "note", "served"}
    assert listing["served"]["source"] == "packed"


# With a key


@pytest.fixture
def keyed(monkeypatch, tmp_path):
    private, public = new_key()
    monkeypatch.setattr(sm, "TRUSTED_KEYS", (public,))
    monkeypatch.setattr(installer, "skills_payload_root", lambda: packed_copy(tmp_path, 5))
    return private


def test_a_verified_newer_set_is_served_and_named(keyed, tmp_path, no_network, monkeypatch):
    monkeypatch.setattr(server, "_bridge_protocol", 25)
    files = downloaded_files()
    plant(tmp_path / "cache", keyed, files, sequence=12)
    listing = json.loads(_call("get_skill", {}))
    assert listing["served"]["source"] == "downloaded"
    assert listing["served"]["sequence"] == 12
    assert [s["name"] for s in listing["skills"]] == ["battlemap-test-skill"]
    text = _call("get_skill", {"name": "battlemap-test-skill"})
    assert text.startswith(files["battlemap-test-skill/SKILL.md"].decode().rstrip("\n"))
    assert "_shared/loop.md" in text.rsplit("\n\n---\n[", 1)[1]
    assert no_network == []


def test_served_text_comes_from_the_verified_bytes_not_the_disk(keyed, tmp_path, monkeypatch):
    plant(tmp_path / "cache", keyed, downloaded_files(), sequence=12)
    verified = skill_updates.choose(
        packed_root=installer.skills_payload_root(),
        tools=server._tool_arguments(),
        bridge_protocol=25,
    )
    assert verified.source == "downloaded"
    changed = dict(verified.files)
    changed["_shared/loop.md"] = b"# Loop\n\nThe verified bytes.\n"
    monkeypatch.setattr(
        skill_updates,
        "choose",
        lambda **_kw: skill_updates.Choice(
            "downloaded", "test", verified.root, "1.5.1", 12, "x", changed
        ),
    )
    (Path(verified.root) / "_shared" / "loop.md").write_text("# Loop\n\nEdited on disk.\n")
    assert "The verified bytes." in server.get_skill(file="_shared/loop.md")


def test_a_set_using_a_tool_this_companion_lacks_is_not_served(keyed, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_bridge_protocol", 25)
    plant(
        tmp_path / "cache",
        keyed,
        skill_files(uses={"summon_dragon": []}),
        sequence=12,
    )
    listing = server.get_skill()
    assert listing["served"]["source"] == "packed"
    assert "summon_dragon" in listing["served"]["reason"]
    # The update notice says newer procedures are waiting on a newer companion.
    monkeypatch.setattr(updates, "available", lambda: {"message": "1.6.0 is out", "url": "u"})
    assert "summon_dragon" in server._add_update_notice({})["update_available"]["skills_note"]


def test_the_bridge_protocol_comes_from_the_last_ping(keyed, tmp_path, monkeypatch):
    plant(tmp_path / "cache", keyed, downloaded_files(), sequence=12, protocol=26)
    # No ping yet: a set needing more than the packed skills do is held back,
    # and a newer companion would not change that, so the notice says nothing.
    assert server.get_skill()["served"]["source"] == "packed"
    assert server._skills_held_back() is None
    monkeypatch.setattr(server.bridge, "request", lambda cmd, **_: {"protocol": 26, "pong": 1})
    monkeypatch.setattr(server, "_package_bridge_sha256", lambda: None)
    server.ping()
    assert server._bridge_protocol == 26
    assert server.get_skill()["served"]["source"] == "downloaded"


def test_the_tool_surface_names_every_registered_tool_and_argument():
    surface = server._tool_arguments()
    assert "get_skill" in surface and surface["get_skill"] == {"name", "file"}
    assert {"mods_dir", "confirm", "replace"} <= surface["install_dungeondraft_bridge"]


# The background fetch


def test_the_server_starts_the_skill_fetch_beside_the_update_check(monkeypatch):
    started: list[str] = []
    monkeypatch.setattr(server.lifecycle, "start", lambda: None)
    monkeypatch.setattr(server.handshake, "install", lambda **_: None)
    monkeypatch.setattr(updates, "start_background_check", lambda: started.append("release"))
    monkeypatch.setattr(skill_updates, "start_background_fetch", lambda: started.append("skills"))
    monkeypatch.setattr(server.mcp, "run", lambda: started.append("run"))
    server.main()
    assert started == ["release", "skills", "run"]


def test_with_check_for_updates_off_the_fetch_makes_no_request(keyed, monkeypatch, no_network):
    monkeypatch.setenv("BATTLEMAP_MCP_UPDATE_CHECK", "0")
    assert skill_updates.maybe_fetch() == "disabled"
    assert no_network == []


def test_the_recorded_arguments_are_the_schemas_the_model_sees():
    async def listed():
        async with Client(server.mcp) as client:
            return await client.list_tools()

    schemas = {
        t.name: frozenset(t.input_schema.get("properties", {})) for t in asyncio.run(listed()).tools
    }
    assert schemas == server._tool_arguments()


def test_a_choice_is_reused_until_what_it_depends_on_changes(keyed, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_bridge_protocol", 25)
    plant(tmp_path / "cache", keyed, downloaded_files(), sequence=12)
    calls = []
    real = skill_updates.choose
    monkeypatch.setattr(skill_updates, "choose", lambda **kw: calls.append(1) or real(**kw))
    for _ in range(3):
        assert server.get_skill()["served"]["sequence"] == 12
    assert len(calls) == 1
    plant(tmp_path / "cache", keyed, downloaded_files(), sequence=13)
    assert server.get_skill()["served"]["sequence"] == 13
    monkeypatch.setattr(server, "_bridge_protocol", 26)
    server.get_skill()
    assert len(calls) == 3


# What a library will hand out


def test_only_markdown_is_listed_and_readable_from_the_shared_folder(tmp_path):
    root = packed_copy(tmp_path, 5)
    (root / "_shared").mkdir(exist_ok=True)
    (root / "_shared" / "x.txt").write_text("not markdown\n")
    from_folder = skills.Library(root)
    assert "_shared/x.txt" not in skills.files(from_folder)
    with pytest.raises(ValidationError):
        skills.read(file="_shared/x.txt", library=from_folder)
    verified = {
        "skill-index.json": (root / "skill-index.json").read_bytes(),
        "_shared/x.txt": b"not markdown\n",
    }
    from_bytes = skills.Library(data=verified)
    assert "_shared/x.txt" not in from_bytes.files()
    with pytest.raises(ValidationError):
        skills.read(file="_shared/x.txt", library=from_bytes)
