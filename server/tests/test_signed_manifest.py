"""The signed-manifest verifier refuses everything it is not sure of."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

import pytest

from battlemap_mcp import signed_manifest as sm
from tests.signing_helpers import NEWER, content, entry, manifest, new_key, signed

NOW = datetime(2026, 11, 30, tzinfo=UTC)


@pytest.fixture
def key():
    return new_key()


def verify(raw, signature, keys, **kwargs):
    kwargs.setdefault("kind", "release")
    kwargs.setdefault("now", NOW)
    return sm.verify(raw, signature, trusted_keys=keys, **kwargs)


def reason(raw, signature, keys, **kwargs) -> str:
    with pytest.raises(sm.NotVerified) as caught:
        verify(raw, signature, keys, **kwargs)
    return caught.value.reason


def test_a_valid_manifest_verifies_and_reports_its_fields(key):
    private, public = key
    raw, signature = signed(manifest(files=[entry("b.zip", b"bb"), entry("a.zip", b"a")]), private)
    result = verify(raw, signature, (public,))
    assert result.kind == "release"
    assert result.version == NEWER
    assert result.version_tuple == tuple(int(part) for part in NEWER.split("."))
    assert result.sequence == 7
    assert result.minimum_protocol == 25
    assert [f.name for f in result.files] == ["a.zip", "b.zip"]
    assert result.file("b.zip").size == 2
    assert result.file("missing") is None
    assert result.key_id == sm.key_id(base64.b64decode(public))


def test_the_built_in_keys_are_the_signing_key_and_its_backup():
    # Pinned by id: the keys themselves may not appear under tests (release.py
    # refuses that as a test key). Changing the list is a rotation: change both.
    raw = [base64.b64decode(k, validate=True) for k in sm.TRUSTED_KEYS]
    assert [len(r) for r in raw] == [32, 32]
    ids = ["4e3d9407427d2639", "f01455d1131a1969"]
    assert [sm.key_id(r) for r in raw] == ids
    assert list(sm._trusted(sm.TRUSTED_KEYS)) == ids  # both load as ed25519
    assert sm.production_key_configured()


def test_the_built_in_keys_refuse_a_manifest_another_key_signed(key):
    private, _ = key
    raw, signature = signed(manifest(), private)
    with pytest.raises(sm.NotVerified) as caught:
        sm.verify(raw, signature, kind="release", now=NOW)
    assert caught.value.reason == "no_trusted_signature"


def test_no_production_key_refuses_everything(key, no_trusted_keys):
    private, _ = key
    raw, signature = signed(manifest(), private)
    assert not sm.production_key_configured()
    with pytest.raises(sm.NotVerified) as caught:
        sm.verify(raw, signature, kind="release", now=NOW)
    assert caught.value.reason == "no_production_key"


def test_one_changed_byte_in_the_manifest_fails(key):
    private, public = key
    raw, signature = signed(manifest(), private)
    tampered = raw.replace(b'"sequence":7', b'"sequence":8')
    assert tampered != raw
    assert reason(tampered, signature, (public,)) == "bad_signature"


def test_a_tampered_signature_fails(key):
    private, public = key
    raw, signature = signed(manifest(), private)
    data = json.loads(signature)
    sig = bytearray(base64.b64decode(data["signatures"][0]["signature"]))
    sig[0] ^= 1
    data["signatures"][0]["signature"] = base64.b64encode(bytes(sig)).decode()
    assert reason(raw, sm.canonical_bytes(data), (public,)) == "bad_signature"


def test_a_signature_by_an_untrusted_key_fails(key):
    private, _ = key
    _, other = new_key()
    raw, signature = signed(manifest(), private)
    assert reason(raw, signature, (other,)) == "no_trusted_signature"


def test_rotation_any_trusted_signature_is_enough(key):
    old_private, old_public = key
    new_private, new_public = new_key()
    raw, signature = signed(manifest(), old_private, new_private)
    assert verify(raw, signature, (new_public,)).key_id == sm.key_id(base64.b64decode(new_public))
    assert verify(raw, signature, (old_public,))
    stranger_private, _ = new_key()
    raw, signature = signed(manifest(), stranger_private, new_private)
    assert verify(raw, signature, (new_public,))


def test_a_bad_signature_by_a_trusted_key_fails_even_beside_a_good_one(key):
    private, public = key
    other_private, other_public = new_key()
    raw, signature = signed(manifest(), private, other_private)
    data = json.loads(signature)
    data["signatures"][1]["signature"] = base64.b64encode(b"\0" * 64).decode()
    assert reason(raw, sm.canonical_bytes(data), (public, other_public)) == "bad_signature"


def test_signature_over_other_bytes_without_the_domain_prefix_fails(key):
    private, public = key
    raw = sm.canonical_bytes(manifest())
    bare = private.sign(raw)  # no domain prefix
    signature = sm.canonical_bytes(
        {
            "schema": 1,
            "signatures": [
                {
                    "key_id": sm.key_id(base64.b64decode(public)),
                    "signature": base64.b64encode(bare).decode(),
                }
            ],
        }
    )
    assert reason(raw, signature, (public,)) == "bad_signature"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw.rstrip(b"\n"),  # no trailing newline
        lambda raw: raw + b"\n",  # trailing data
        lambda raw: b"\xef\xbb\xbf" + raw,  # byte-order mark
        lambda raw: raw.replace(b",", b", ", 1),  # whitespace
        lambda raw: raw.replace(b'"schema":1', b'"schema":1,"schema":1'),  # duplicate key
        lambda raw: raw.replace(b'"minimum_protocol":25', b'"minimum_protocol":25.0'),
    ],
)
def test_non_canonical_bytes_are_refused_even_when_signed(key, mutate):
    private, public = key
    raw = mutate(sm.canonical_bytes(manifest()))
    signature = sm.sign_manifest(raw, [private])
    assert reason(raw, signature, (public,)) in {"not_canonical", "malformed"}


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"schema": 2}, "bad_field:schema"),
        ({"kind": "plugin"}, "bad_field:kind"),
        ({"product": "someone-else"}, "wrong_product"),
        ({"version": "1.5"}, "bad_field:version"),
        ({"version": "01.5.1"}, "bad_field:version"),
        ({"version": "1.5.1-rc1"}, "bad_field:version"),
        ({"sequence": 0}, "bad_field:sequence"),
        ({"sequence": True}, "bad_field:sequence"),
        ({"sequence": 2**53 + 1}, "bad_field:sequence"),
        ({"created": "2026-11-29T12:00:00+00:00"}, "bad_field:created"),
        ({"created": "2026-13-29T12:00:00Z"}, "bad_field:created"),
        ({"created": "2026-12-02T00:00:00Z"}, "created_in_future"),
        ({"minimum_protocol": 0}, "bad_field:minimum_protocol"),
        ({"minimum_protocol": "25"}, "bad_field:minimum_protocol"),
        ({"extra": 1}, "unexpected_fields"),
        ({"files": []}, "bad_field:files"),
    ],
)
def test_every_field_is_checked(key, change, expected):
    private, public = key
    value = manifest()
    value.update(change)
    raw, signature = signed(value, private)
    assert reason(raw, signature, (public,)) == expected


def test_a_missing_field_is_refused(key):
    private, public = key
    value = manifest()
    del value["created"]
    raw, signature = signed(value, private)
    assert reason(raw, signature, (public,)) == "missing_fields"


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "../evil.zip", "size": 1, "sha256": "0" * 64},
        {"name": "dir/a.zip", "size": 1, "sha256": "0" * 64},
        {"name": ".hidden", "size": 1, "sha256": "0" * 64},
        {"name": "a.zip.", "size": 1, "sha256": "0" * 64},
        {"name": "a" * 129, "size": 1, "sha256": "0" * 64},
        {"name": "a.zip", "size": -1, "sha256": "0" * 64},
        {"name": "a.zip", "size": 1.0, "sha256": "0" * 64},
        {"name": "a.zip", "size": 1, "sha256": "A" * 64},
        {"name": "a.zip", "size": 1, "sha256": "0" * 63},
        {"name": "a.zip", "size": 1, "sha256": "0" * 64, "url": "https://x"},
        {"name": "a.zip", "size": 1},
        {"name": "CON", "size": 1, "sha256": "0" * 64},
        {"name": "nul.zip", "size": 1, "sha256": "0" * 64},
    ],
)
def test_file_entries_are_strict(key, bad):
    private, public = key
    value = manifest()
    value["files"] = [bad]
    raw, signature = signed(value, private)
    # A float is refused while parsing, before the field checks.
    assert reason(raw, signature, (public,)) in {"bad_field:files", "malformed"}


def test_files_must_be_sorted_and_unique(key):
    private, public = key
    value = manifest()
    value["files"] = [entry("b.zip", b"b"), entry("a.zip", b"a")]  # unsorted
    raw = sm.canonical_bytes(value)
    signature = sm.sign_manifest(raw, [private])
    assert reason(raw, signature, (public,)) == "bad_field:files"
    value["files"] = [entry("A.zip", b"a"), entry("a.zip", b"a")]  # same name, folded
    raw = sm.canonical_bytes(value)
    signature = sm.sign_manifest(raw, [private])
    assert reason(raw, signature, (public,)) == "bad_field:files"


def test_a_manifest_of_one_kind_never_verifies_as_the_other(key):
    private, public = key
    raw, signature = signed(manifest(kind="release"), private)
    assert reason(raw, signature, (public,), kind="skills") == "wrong_kind"
    raw, signature = signed(
        manifest(kind="skills", contents=[content("skill-index.json", b"{}")]), private
    )
    assert reason(raw, signature, (public,), kind="release") == "wrong_kind"


def test_skills_contents_are_strict_paths(key):
    private, public = key
    good = manifest(
        kind="skills",
        contents=[content("skill-index.json", b"{}"), content("a-skill/SKILL.md", b"x")],
    )
    raw, signature = signed(good, private)
    assert [c.path for c in verify(raw, signature, (public,), kind="skills").contents] == [
        "a-skill/SKILL.md",
        "skill-index.json",
    ]
    for path in (
        "../x.md",
        "/abs.md",
        "a\\b.md",
        "a//b.md",
        "C:/x.md",
        "a/./b.md",
        "a/b/c/d/e.md",
        "aux/SKILL.md",
        "a/com1.md",
        "a./SKILL.md",
        "a/b.md.",
    ):
        value = manifest(kind="skills", contents=[content(path, b"x")])
        raw, signature = signed(value, private)
        assert reason(raw, signature, (public,), kind="skills") == "bad_field:contents", path


@pytest.mark.parametrize("part", ["aux .txt", "AUX ", "nul.tar.gz", "com\u00b2", "CONOUT$"])
def test_windows_reserved_names_are_found_with_spaces_and_extensions(part):
    assert sm.windows_reserved(part)


@pytest.mark.parametrize("part", ["auxiliary", "com10", "a.aux", "console.py"])
def test_names_that_only_resemble_reserved_ones_are_not(part):
    assert not sm.windows_reserved(part)


def test_release_manifests_carry_no_contents(key):
    private, public = key
    value = manifest()
    value["contents"] = []
    raw, signature = signed(value, private)
    assert reason(raw, signature, (public,)) == "unexpected_fields"


def test_oversized_inputs_are_refused_before_parsing(key):
    _, public = key
    assert reason(b"{" * (sm.MAX_MANIFEST_BYTES + 1), b"{}", (public,)) == "too_large"
    raw = sm.canonical_bytes(manifest())
    assert reason(raw, b" " * (sm.MAX_SIGNATURE_BYTES + 1), (public,)) == "too_large"


@pytest.mark.parametrize("signature", [b"", b"not json", b"[]\n", b'{"schema":1.5}\n'])
def test_unparsable_signature_files_are_refused(key, signature):
    private, public = key
    raw, _ = signed(manifest(), private)
    assert reason(raw, signature, (public,)) in {"malformed_signature", "not_canonical"}


def _altered_signature(private, alter) -> tuple[bytes, bytes]:
    """A manifest and a signature file built around a REAL trusted signature, then altered."""
    raw = sm.canonical_bytes(manifest())
    data = json.loads(sm.sign_manifest(raw, [private]))
    alter(data)
    return raw, sm.canonical_bytes(data)


def _add_top_level(data):
    data["extra"] = 1


def _wrong_schema(data):
    data["schema"] = 2


def _empty_list(data):
    data["signatures"] = []


def _not_a_list(data):
    data["signatures"] = {}


def _item_extra_key(data):
    data["signatures"][0]["note"] = "x"


def _second_bad_key_id(data):
    data["signatures"].append({"key_id": "zz", "signature": data["signatures"][0]["signature"]})


def _short_signature(data):
    data["signatures"][0]["signature"] = base64.b64encode(b"\0" * 63).decode()


def _bad_base64(data):
    data["signatures"][0]["signature"] = "!!"


@pytest.mark.parametrize(
    "alter",
    [
        _add_top_level,
        _wrong_schema,
        _empty_list,
        _not_a_list,
        _item_extra_key,
        _second_bad_key_id,
        _short_signature,
        _bad_base64,
    ],
)
def test_a_trusted_signature_in_a_malformed_file_is_refused_as_malformed(key, alter):
    private, public = key
    raw, signature = _altered_signature(private, alter)
    assert reason(raw, signature, (public,)) == "malformed_signature"


def test_more_than_four_signatures_are_refused(key):
    private, public = key
    raw = sm.canonical_bytes(manifest())
    keys = [private] + [new_key()[0] for _ in range(4)]
    assert reason(raw, sm.sign_manifest(raw, keys), (public,)) == "malformed_signature"


def test_bad_trusted_key_lists_are_not_trusted(key):
    private, _ = key
    raw, signature = signed(manifest(), private)
    assert reason(raw, signature, ("not base64!",)) == "bad_trusted_key"
    assert reason(raw, signature, (base64.b64encode(b"short").decode(),)) == "bad_trusted_key"


def test_unexpected_internal_errors_become_not_verified(key, monkeypatch):
    private, public = key
    raw, signature = signed(manifest(), private)

    def boom(*_args, **_kwargs):
        raise RuntimeError("surprise")

    monkeypatch.setattr(sm, "_check_fields", boom)
    assert reason(raw, signature, (public,)).startswith("internal_error")


def test_the_floor_refuses_rollback_and_only_rises(key, tmp_path):
    private, public = key
    floor = tmp_path / "floor.json"
    newer = verify(*signed(manifest(sequence=9), private), (public,))
    older = verify(*signed(manifest(sequence=8), private), (public,))
    sm.check_floor(newer, path=floor)
    sm.raise_floor(newer, path=floor)
    assert sm.floor("release", path=floor) == 9
    sm.check_floor(newer, path=floor)  # the same manifest again is fine
    with pytest.raises(sm.NotVerified) as caught:
        sm.check_floor(older, path=floor)
    assert caught.value.reason == "rollback"
    sm.raise_floor(older, path=floor)
    assert sm.floor("release", path=floor) == 9
    assert sm.floor("skills", path=floor) == 0


def test_an_unreadable_floor_file_refuses_instead_of_forgetting(key, tmp_path):
    private, public = key
    floor = tmp_path / "floor.json"
    floor.write_text("garbage", encoding="utf-8")
    result = verify(*signed(manifest(), private), (public,))
    with pytest.raises(sm.NotVerified) as caught:
        sm.check_floor(result, path=floor)
    assert caught.value.reason == "floor_unreadable"


def test_key_id_is_sha256_prefix():
    import hashlib

    raw = bytes(range(32))
    assert sm.key_id(raw) == hashlib.sha256(raw).hexdigest()[:16]


def test_two_floors_raised_at_once_both_survive(key, tmp_path, monkeypatch):
    """A release and a skill fetch raising their floors together must not lose one."""
    import threading
    import time

    private, public = key
    floor = tmp_path / "floor.json"
    release = verify(*signed(manifest(kind="release", sequence=7), private), (public,))
    skills = verify(
        *signed(
            manifest(kind="skills", sequence=3, contents=[content("a/SKILL.md", b"x")]), private
        ),
        (public,),
        kind="skills",
    )
    real_read = sm._read_floor

    def slow_read(path):
        value = real_read(path)
        time.sleep(0.05)  # both writers read the old file before either writes
        return value

    monkeypatch.setattr(sm, "_read_floor", slow_read)
    threads = [
        threading.Thread(target=sm.raise_floor, args=(m,), kwargs={"path": floor})
        for m in (release, skills)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sm.floor("release", path=floor) == 7
    assert sm.floor("skills", path=floor) == 3


def test_the_lock_is_exclusive_and_released(tmp_path):
    lock = tmp_path / "x.lock"
    with sm.exclusive_lock(lock, wait=0):
        with pytest.raises(TimeoutError):
            with sm.exclusive_lock(lock, wait=0.1):
                pass
    with sm.exclusive_lock(lock, wait=0):
        pass


def test_five_trusted_keys_are_too_many(key):
    private, _ = key
    raw, signature = signed(manifest(), private)
    keys = [new_key()[1] for _ in range(sm.MAX_KEYS + 1)]
    assert reason(raw, signature, keys) == "bad_trusted_key"
    keys = [new_key()[1] for _ in range(sm.MAX_KEYS)]
    assert reason(raw, signature, keys) == "no_trusted_signature"  # four are accepted


def test_an_explicit_empty_key_list_never_falls_back_to_the_built_in_keys(key):
    private, _ = key
    raw, signature = signed(manifest(), private)
    assert reason(raw, signature, ()) == "no_production_key"
    assert sm.keys_available(())


def test_the_first_trusted_key_is_the_one_reported(key):
    first_private, first_public = key
    second_private, second_public = new_key()
    raw, signature = signed(manifest(), first_private, second_private)
    result = verify(raw, signature, (second_public, first_public))
    assert result.key_id == sm.key_id(base64.b64decode(first_public))
    raw, signature = signed(manifest(), second_private, first_private)
    result = verify(raw, signature, (second_public, first_public))
    assert result.key_id == sm.key_id(base64.b64decode(second_public))


def test_the_file_count_is_bounded(key):
    private, public = key
    many = [entry(f"f{n:04d}.zip", b"x") for n in range(sm.MAX_FILES)]
    raw, signature = signed(manifest(files=many), private)
    assert len(verify(raw, signature, (public,)).files) == sm.MAX_FILES
    many.append(entry("f9999.zip", b"x"))
    raw, signature = signed(manifest(files=many), private)
    assert reason(raw, signature, (public,)) == "bad_field:files"


def test_a_file_size_is_bounded_at_two_to_the_fortieth(key):
    private, public = key
    big = {"name": "a.zip", "size": 2**40, "sha256": "0" * 64}
    raw, signature = signed(manifest(files=[big]), private)
    assert verify(raw, signature, (public,)).files[0].size == 2**40
    big["size"] = 2**40 + 1
    raw, signature = signed(manifest(files=[big]), private)
    assert reason(raw, signature, (public,)) == "bad_field:files"


@pytest.mark.parametrize(
    "created", ["2026-1-9T12:00:00Z", "2026-11-29T1:00:00Z", " 2026-11-29T12:00:00Z"]
)
def test_created_must_have_the_exact_padded_form(key, created):
    private, public = key
    raw, signature = signed(manifest(created=created), private)
    assert reason(raw, signature, (public,)) == "bad_field:created"


def _verified(key, **kwargs):
    private, public = key
    return verify(*signed(manifest(**kwargs), private), (public,))


def test_an_unreadable_floor_file_is_not_the_same_as_no_floor(key, tmp_path):
    result = _verified(key)
    directory = tmp_path / "floor.json"
    directory.mkdir()  # reading it raises an OSError other than FileNotFoundError
    for call in (sm.check_floor, sm.raise_floor):
        with pytest.raises(sm.NotVerified) as caught:
            call(result, path=directory)
        assert caught.value.reason == "floor_unreadable"
    with pytest.raises(sm.NotVerified) as caught:
        sm.floor("release", path=directory)
    assert caught.value.reason == "floor_unreadable"


@pytest.mark.parametrize(
    "content_",
    [
        '{"plugin":1}',  # not a known kind
        '{"release":true}',  # a bool is not a sequence
        '{"release":-1}',
        '{"release":9007199254740993}',  # 2**53 + 1
        "[1]",
    ],
)
def test_a_floor_file_with_unknown_kinds_or_odd_values_is_refused(tmp_path, content_):
    floor = tmp_path / "floor.json"
    floor.write_text(content_, encoding="utf-8")
    with pytest.raises(sm.NotVerified) as caught:
        sm.floor("release", path=floor)
    assert caught.value.reason == "floor_unreadable"


class _Handle:
    def __init__(self):
        self.calls = []

    def seek(self, offset):
        self.calls.append(("seek", offset))

    def fileno(self):
        return 7


@pytest.fixture
def fake_windows(monkeypatch):
    """A fake msvcrt, and Windows' `sys.platform` inside signed_manifest only."""
    import sys
    import types

    handle = _Handle()
    locking = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0, fail=False, calls=[])

    def lock(fd, mode, size):
        handle.calls.append(("locking", fd, mode, size))
        locking.calls.append((fd, mode, size))
        if locking.fail:
            raise OSError("locked")

    module = types.ModuleType("msvcrt")
    module.locking = lock
    module.LK_NBLCK = locking.LK_NBLCK
    module.LK_UNLCK = locking.LK_UNLCK
    monkeypatch.setitem(sys.modules, "msvcrt", module)
    monkeypatch.setattr(sm, "sys", types.SimpleNamespace(platform="win32"))
    return handle, locking


def test_the_windows_lock_seeks_to_the_start_then_locks_one_byte(fake_windows):
    handle, locking = fake_windows
    sm._lock(handle)
    assert handle.calls == [("seek", 0), ("locking", 7, locking.LK_NBLCK, 1)]
    handle.calls.clear()
    sm._unlock(handle)
    assert handle.calls == [("seek", 0), ("locking", 7, locking.LK_UNLCK, 1)]


def test_the_windows_lock_is_released_when_the_block_ends(fake_windows, tmp_path):
    _, locking = fake_windows
    with sm.exclusive_lock(tmp_path / "w.lock", wait=0):
        assert [mode for _, mode, _ in locking.calls] == [locking.LK_NBLCK]
    assert [mode for _, mode, _ in locking.calls] == [locking.LK_NBLCK, locking.LK_UNLCK]


def test_a_windows_lock_that_cannot_be_taken_times_out(fake_windows, tmp_path):
    handle, locking = fake_windows
    locking.fail = True
    # `sm.os` is a stub here, so only the lock call itself sees "nt".
    with pytest.raises(OSError):
        sm._lock(handle)
    handle.calls.clear()
    with pytest.raises(TimeoutError):
        with sm.exclusive_lock(tmp_path / "w.lock", wait=0):
            pass
