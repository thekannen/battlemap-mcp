"""What a release build and the owner's signing step get from tools/release.py.

A tagged build carries two trusted keys; skills cannot name a tool or argument
that does not exist; the skill set and the release files are checked before
they are signed.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

from battlemap_mcp import bridge_client, installer, server, skill_updates
from battlemap_mcp import signed_manifest as sm
from tests.signing_helpers import new_key

ROOT = Path(__file__).resolve().parents[2]


def _release():
    spec = importlib.util.spec_from_file_location("release_builder", ROOT / "tools/release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = _release()


def checkout_with_keys(tmp_path: Path, keys: tuple[str, ...]) -> Path:
    """A checkout holding only the trusted list, which the key check reads."""
    root = tmp_path / "checkout"
    source = root / release.SIGNED_MANIFEST_SOURCE
    source.parent.mkdir(parents=True)
    source.write_text(f"TRUSTED_KEYS: tuple[str, ...] = {keys!r}\n")
    return root


def key(seed: int) -> str:
    return base64.b64encode(bytes([seed]) * 32).decode()


# Trusted keys


def test_this_checkout_can_tag_with_its_two_keys():
    assert release.check_release_keys(ROOT) == sm.TRUSTED_KEYS
    assert len(sm.TRUSTED_KEYS) == release.MIN_TRUSTED_KEYS == 2


def test_a_tagged_build_is_refused_before_anything_is_built(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "check_versions", lambda root, tag: "1.5.0")
    monkeypatch.setattr(release, "build_mod", lambda *a: pytest.fail("built before checking keys"))
    with pytest.raises(ValueError, match="TRUSTED_KEYS holds 1"):
        release.build(checkout_with_keys(tmp_path, (key(1),)), tmp_path / "out", tag="v1.5.0")


def real_key() -> str:
    return new_key()[1]


@pytest.mark.parametrize(
    ("keys", "message"),
    [
        ((), "holds 0"),
        ((key(1),), "holds 1"),
        (("REAL", "not base64!"), "not a base64 32-byte key"),
        (("REAL", base64.b64encode(b"short").decode()), "not a base64 32-byte key"),
        (("REAL", "SAME"), "same key twice"),
        # Placeholders and test seeds: all zeros, one repeated byte.
        (("REAL", key(0)), "placeholder pattern"),
        (("REAL", key(7)), "placeholder pattern"),
        # 32 bytes that are not a point on the curve.
        (("REAL", base64.b64encode(b"\x02" + b"\x00" * 31).decode()), "not on the curve"),
        # A point of order 8 (the encoding of 0 with the sign bit set).
        (
            ("REAL", base64.b64encode(b"\x00" * 31 + b"\x80").decode()),
            "small order",
        ),
    ],
)
def test_keys_that_would_strand_users_are_refused(tmp_path, keys, message):
    one = real_key()
    keys = tuple(one if k in ("REAL", "SAME") else k for k in keys)
    with pytest.raises(ValueError, match=message):
        release.check_release_keys(checkout_with_keys(tmp_path, keys))


def test_two_real_keys_pass(tmp_path):
    keys = (real_key(), real_key())
    assert release.check_release_keys(checkout_with_keys(tmp_path, keys)) == keys


def test_a_key_that_appears_in_the_tests_is_refused(tmp_path):
    keys = (real_key(), real_key())
    root = checkout_with_keys(tmp_path, keys)
    (root / "server/tests").mkdir(parents=True)
    (root / "server/tests/fixture.py").write_text(f"PUBLIC = {keys[1]!r}\n")
    with pytest.raises(ValueError, match="test key"):
        release.check_release_keys(root)


def test_every_real_key_is_a_valid_point_and_known_bad_ones_are_not():
    for _ in range(20):
        assert release.ed25519_public_key_problem(base64.b64decode(real_key())) is None
    # The eight small-order points include the identity, encoded as y = 1.
    assert release.ed25519_public_key_problem((1).to_bytes(32, "little")) == "small order"


def test_the_manifests_protocol_is_the_bridges():
    assert release.bridge_protocol(ROOT) == bridge_client.PROTOCOL_VERSION


# Skills


SURFACE = {"build_room": {"rect", "wall"}, "screenshot": set(), "list_assets": {"search"}}


def test_uses_come_from_calls_named_tools_and_prose():
    text = "Call `build_room(rect=[0, 0, 1, 1])`, then `screenshot`, then list_assets."
    assert release.skill_uses(text, SURFACE) == (
        {"build_room": {"rect"}, "screenshot": set(), "list_assets": set()},
        [],
    )


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("Call `summon_dragon(size=3)`.", "summon_dragon() is not a tool"),
        (
            "Call `build_room(opacity=0.5)`.",
            "build_room(opacity=) is not an argument of build_room",
        ),
        # Nested parentheses neither hide an argument nor invent one.
        (
            "`build_room(rect=[f(1), 2], wall=g(x=1), bogus=2)`",
            "build_room(bogus=) is not an argument of build_room",
        ),
        # A misspelt call without an underscore.
        ("then screenshott() it", "screenshott() is not a tool"),
        ("then `pingg()`", "pingg() is not a tool"),
        # A misspelt backticked name.
        ("use `buld_room` first", "`buld_room` looks like a tool but is not one"),
        ("use `list_asset` first", "`list_asset` looks like a tool but is not one"),
    ],
)
def test_a_skill_cannot_name_a_tool_or_argument_that_does_not_exist(text, problem):
    assert problem in release.skill_uses(text, SURFACE)[1]


def test_nested_arguments_are_not_the_calls_own():
    uses, problems = release.skill_uses("`build_room(rect=dict(wall=1))`", SURFACE)
    assert uses["build_room"] == {"rect"}
    assert problems == ["dict() is not a tool"]  # every call must be a tool


def test_backticked_words_that_are_not_tool_like_pass():
    assert release.skill_uses("read `opaque_bounds` and `wall_color`", SURFACE) == ({}, [])
    for word in release.NON_TOOL_WORDS:
        assert release.skill_uses(f"`{word}`", SURFACE)[1] == []


def test_the_build_refuses_a_skill_naming_a_missing_tool(tmp_path):
    skills = tmp_path / "skills"
    shutil.copytree(ROOT / "skills", skills)
    path = skills / "battlemap-interiors/SKILL.md"
    path.write_text(path.read_text() + "\nThen call `summon_dragon(size=3)`.\n")
    with pytest.raises(ValueError, match="summon_dragon"):
        release.skills_index_with_uses(skills, release.tool_surface(ROOT))


def test_every_released_skill_uses_only_what_this_companion_has():
    index = release.skills_index_with_uses(ROOT / "skills", release.tool_surface(ROOT))
    live = server._tool_arguments()
    for entry in index["skills"]:
        assert entry["uses"], entry["name"]
        for tool, arguments in entry["uses"].items():
            assert set(arguments) <= live[tool], (entry["name"], tool)


def test_the_skill_set_passes_the_companions_content_policy(tmp_path):
    out = tmp_path / "set"
    names = release.write_skills_set(ROOT, out)
    assert release.SKILLS_SEQUENCE not in names
    files = {name: (out / name).read_bytes() for name in names}
    checked = skill_updates.check_set(files)
    assert set(checked.names) == {
        e["name"] for e in json.loads(files["skill-index.json"])["skills"]
    }
    assert "build_room" in checked.uses


def test_the_skill_set_needs_an_empty_folder(tmp_path):
    (tmp_path / "set").mkdir()
    (tmp_path / "set/old.md").write_text("x")
    with pytest.raises(ValueError, match="not empty"):
        release.write_skills_set(ROOT, tmp_path / "set")


def test_the_packed_sequence_is_recorded_and_read_by_the_companion():
    sequence = release.packed_skills_sequence(ROOT)
    assert sequence >= 1
    assert skill_updates.packed_sequence(installer.skills_payload_root()) == sequence


@pytest.mark.parametrize(
    "text", ["", "{}", '{"sequence": 0}', '{"sequence": true}', '{"sequence": 1, "x": 2}']
)
def test_a_malformed_packed_sequence_is_refused(tmp_path, text):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / release.SKILLS_SEQUENCE).write_text(text)
    with pytest.raises(ValueError):
        release.packed_skills_sequence(tmp_path)


# The files the owner signs


def draft(tmp_path: Path, version="1.5.0") -> Path:
    directory = tmp_path / "draft"
    directory.mkdir()
    sums = []
    for name in sorted(release.release_asset_names(version) - {"SHA256SUMS"}):
        data = name.encode()
        (directory / name).write_bytes(data)
        sums.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
    (directory / "SHA256SUMS").write_text("".join(sums))
    return directory


def test_a_complete_draft_lists_every_file_once(tmp_path):
    entries = release.check_manifest_inputs(draft(tmp_path), "1.5.0")
    assert {name for name, _, _ in entries} == release.release_asset_names("1.5.0")
    assert "battlemap-mcp-1.5.0.mcpb" in {name for name, _, _ in entries}


def test_a_draft_missing_a_file_is_refused(tmp_path):
    directory = draft(tmp_path)
    (directory / "battlemap-mcp-1.5.0.mcpb").unlink()
    with pytest.raises(ValueError, match="missing"):
        release.check_manifest_inputs(directory, "1.5.0")


def test_a_draft_with_a_stray_file_is_refused(tmp_path):
    directory = draft(tmp_path)
    (directory / "notes.md").write_text("x")
    with pytest.raises(ValueError, match="unexpected"):
        release.check_manifest_inputs(directory, "1.5.0")


def test_a_file_that_differs_from_its_checksum_is_refused(tmp_path):
    directory = draft(tmp_path)
    (directory / "battlemap-mcp-mod-1.5.0.zip").write_bytes(b"changed")
    with pytest.raises(ValueError, match="does not match SHA256SUMS"):
        release.check_manifest_inputs(directory, "1.5.0")


def test_a_signed_manifest_already_beside_the_files_is_allowed(tmp_path):
    directory = draft(tmp_path)
    (directory / "release-manifest.json").write_text("{}")
    (directory / "release-manifest.json.sig").write_text("{}")
    assert len(release.check_manifest_inputs(directory, "1.5.0")) == len(
        release.release_asset_names("1.5.0")
    )


# The production workflow's check of a published release


def signed_release(tmp_path, private, *, version="1.5.0", tamper=None):
    from tests.signing_helpers import entry, manifest, signed

    directory = tmp_path / "published"
    directory.mkdir()
    files = {"battlemap_mcp-1.5.0.tar.gz": b"sdist", "SHA256SUMS": b"sums"}
    for name, data in files.items():
        (directory / name).write_bytes(data)
    raw, signature = signed(
        manifest(version=version, files=[entry(n, d) for n, d in files.items()]), private
    )
    if tamper == "signature":
        signature = b""
    (directory / "release-manifest.json").write_bytes(raw)
    (directory / "release-manifest.json.sig").write_bytes(signature)
    assert sm.PRODUCT == "battlemap-mcp"
    return directory, raw


@pytest.fixture
def trusted(monkeypatch):
    private, public = new_key()
    monkeypatch.setattr(sm, "TRUSTED_KEYS", (public,))
    return private


def test_a_signed_release_verifies_and_names_its_manifest(tmp_path, trusted):
    directory, raw = signed_release(tmp_path, trusted)
    assert release.verify_signed(directory, "1.5.0") == hashlib.sha256(raw).hexdigest()


def test_an_empty_signature_is_refused(tmp_path, trusted):
    directory, _ = signed_release(tmp_path, trusted, tamper="signature")
    with pytest.raises(ValueError, match="not verified"):
        release.verify_signed(directory, "1.5.0")


def test_a_release_signed_by_another_key_is_refused(tmp_path, trusted):
    directory, _ = signed_release(tmp_path, new_key()[0])
    with pytest.raises(ValueError, match="not verified"):
        release.verify_signed(directory, "1.5.0")


def test_a_swapped_package_is_refused(tmp_path, trusted):
    directory, _ = signed_release(tmp_path, trusted)
    (directory / "battlemap_mcp-1.5.0.tar.gz").write_bytes(b"other")
    with pytest.raises(ValueError, match="not the file the signed manifest lists"):
        release.verify_signed(directory, "1.5.0")


def test_a_manifest_for_another_version_is_refused(tmp_path, trusted):
    directory, _ = signed_release(tmp_path, trusted, version="1.4.9")
    with pytest.raises(ValueError, match="not 1.5.0"):
        release.verify_signed(directory, "1.5.0")


def test_a_key_encoded_two_ways_is_refused_in_the_second():
    # y = p + 1 decodes to the same point as y = 1, which is not canonical.
    encoded = (release._P + 1).to_bytes(32, "little")
    assert release.ed25519_public_key_problem(encoded) == "not canonical"


def test_every_other_file_must_be_in_the_checksums(tmp_path):
    directory = draft(tmp_path)
    sums = directory / "SHA256SUMS"
    sums.write_text("".join(sums.read_text().splitlines(keepends=True)[1:]))
    with pytest.raises(ValueError, match="SHA256SUMS lists"):
        release.check_manifest_inputs(directory, "1.5.0")


def test_a_linked_release_file_is_refused(tmp_path):
    directory = draft(tmp_path)
    target = directory / "battlemap-mcp-mod-1.5.0.zip"
    elsewhere = tmp_path / "elsewhere"
    target.rename(elsewhere)
    try:
        target.symlink_to(elsewhere)
    except OSError:
        pytest.skip("this system does not let the test make a link")
    with pytest.raises(ValueError, match="not a regular file"):
        release.check_manifest_inputs(directory, "1.5.0")


def test_a_skills_uses_cover_the_shared_files_it_links(tmp_path):
    """`uses` decides whether a downloaded skill is served, so an argument that
    only a shared file passes must be in it."""
    skills = tmp_path / "skills"
    (skills / "one").mkdir(parents=True)
    (skills / "_shared").mkdir()
    (skills / "skill-index.json").write_text(json.dumps({"skills": [{"name": "one"}]}))
    (skills / "one/SKILL.md").write_text("`build_room()` then [loop](../_shared/loop.md)")
    (skills / "_shared/loop.md").write_text("`build_room(wall='keep')`")
    index = release.skills_index_with_uses(skills, SURFACE)
    assert index["skills"][0]["uses"] == {"build_room": ["wall"]}


@pytest.mark.parametrize(
    "text,uses",
    [
        # the inner call's argument stays with the inner call
        ("`build_room(rect=list_assets(1, wall=2))`", {"build_room": {"rect"}}),
        # a comma, an equals sign and a bracket inside quotes are text
        ('`build_room(wall="a, rect=c)")`', {"build_room": {"wall"}}),
    ],
)
def test_only_a_calls_own_arguments_are_counted(text, uses):
    found, _ = release.skill_uses(text, SURFACE)
    assert found["build_room"] == uses["build_room"]
