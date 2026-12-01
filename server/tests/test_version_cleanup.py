"""Old staged versions are removed at the next stage, and only those.

A stage keeps the pointer's target, `last_good`, the version it is staging,
every build still listed in `failed`, the folder this process runs from and
any folder a running chat holds. Everything else in `versions/` that is a
version folder goes; nothing else is touched.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from battlemap_mcp import companion_update
from battlemap_mcp import signed_manifest as sm
from battlemap_mcp import update_staging as us
from tests.fake_release_server import fake_host
from tests.signing_helpers import new_key
from tests.test_update_staging import (
    PRODUCT,
    archive_name,
    bundle_files,
    refused,
    release,
    running_install,
    stage,
    tarball,
    verified,
)

POSIX_ONLY = pytest.mark.skipif(sys.platform.startswith("win"), reason="symlinks need privileges")


def no_check(executable, version):
    """The self-check runs a real executable; these fake bundles are not one."""


@pytest.fixture
def key():
    return new_key()


@pytest.fixture(autouse=True)
def nothing_held(monkeypatch, tmp_path):
    """A private rollback floor; this process is not a staged copy and holds no folder."""
    monkeypatch.setattr(sm, "floor_path", lambda: tmp_path / "floor.json")
    monkeypatch.delenv(us.HANDOVER_ENV, raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    yield
    us._release_in_use()


def version_folder(versions: Path, version: str, size: int = 1000) -> dict:
    """A staged bundle on disk, and the record a pointer keeps for it."""
    bundle = versions / version / PRODUCT
    bundle.mkdir(parents=True)
    (bundle / PRODUCT).write_bytes(f"#!/bin/sh\necho {version}\n".encode())
    (bundle / "INVENTORY.json").write_text("{}")
    (bundle / "_internal").mkdir()
    (bundle / "_internal" / "lib.so").write_bytes(b"x" * size)
    return us._record(bundle, PRODUCT, version)


def write_pointer(versions: Path, current: dict, *, state="confirmed", last_good=None, failed=()):
    pointer = {
        "schema": 1,
        **current,
        "state": state,
        "attempts": 0,
        "previous": "1.5.0",
        "staged": "2026-11-30T00:00:00+00:00",
        "sequence": 7,
        "last_good": last_good,
        "failed": list(failed),
    }
    (versions / us.POINTER).write_text(json.dumps(pointer))


def read_pointer(versions: Path) -> dict:
    return json.loads((versions / us.POINTER).read_text())


def stage_version(exe, host, key_pair, version, sequence, **kwargs):
    private, public = key_pair
    archive = tarball(bundle_files(version=version))
    name = archive_name(version)
    host.add(f"/v{version}/{name}", archive)
    man = verified(*release(private, {name: archive}, version=version, sequence=sequence), public)
    kwargs.setdefault("check", no_check)
    return stage(exe, man, host, **kwargs)


def names(versions: Path) -> set[str]:
    return {p.name for p in versions.iterdir()}


# What is kept


def test_each_kept_category_survives_and_only_old_versions_go(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    old = version_folder(versions, "1.4.0", size=2_500_000)
    good = version_folder(versions, "1.5.1")
    current = version_folder(versions, "1.5.3")
    failed = version_folder(versions, "1.5.4")
    write_pointer(versions, current, last_good=good, failed=[failed])
    # Not version folders: never touched.
    (versions / "notes.txt").write_text("mine")
    (versions / "backup").mkdir()
    (versions / "backup" / "1.4.0").mkdir()
    (versions / "1.4.0-copy").mkdir()
    (versions / "01.4.0").mkdir()
    with fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
    assert names(versions) == {
        "1.5.1",
        "1.5.3",
        "1.5.4",
        "1.6.0",
        us.POINTER,
        us.LOCK,
        "notes.txt",
        "backup",
        "1.4.0-copy",
        "01.4.0",
    }
    assert (versions / "notes.txt").read_text() == "mine"
    assert (versions / "backup" / "1.4.0").is_dir()
    assert result.cleanup.removed == ("1.4.0",)
    assert result.cleanup.freed_bytes >= 2_500_000
    words = companion_update.cleanup_words(result.cleanup)
    assert "1.4.0" in words and "2.5 MB" in words
    assert result.cleanup.freed_mb == 2.5
    assert old["version"] == "1.4.0"


def test_a_failed_build_keeps_its_folder_until_a_newer_version_is_confirmed(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    good = version_folder(versions, "1.5.1")
    failed = version_folder(versions, "1.5.2")
    current = version_folder(versions, "1.5.3")
    write_pointer(versions, current, last_good=good, failed=[failed])
    with fake_host() as host:
        first = stage_version(exe, host, key, "1.6.0", 8)
        # Kept while listed; dropped from the list now that 1.5.3, newer, started.
        assert {"1.5.1", "1.5.2", "1.5.3", "1.6.0"} <= names(versions)
        assert first.cleanup.removed == ()
        pointer = read_pointer(versions)
        assert pointer["failed"] == []
        assert pointer["last_good"]["version"] == "1.5.3"
        # 1.6.0 starts; the next stage removes what nothing names any more.
        write_pointer(versions, {k: pointer[k] for k in us._RECORD_FIELDS}, last_good=current)
        second = stage_version(exe, host, key, "1.7.0", 9)
    assert set(second.cleanup.removed) == {"1.5.1", "1.5.2"}
    assert {"1.5.3", "1.6.0", "1.7.0"} <= names(versions)
    assert not {"1.5.1", "1.5.2"} & names(versions)


def test_a_failed_build_newer_than_anything_confirmed_stays_listed(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    good = version_folder(versions, "1.5.1")
    failed = version_folder(versions, "1.5.4")
    write_pointer(versions, good, failed=[failed])
    with fake_host() as host:
        stage_version(exe, host, key, "1.6.0", 8)
    assert [f["version"] for f in read_pointer(versions)["failed"]] == ["1.5.4"]
    assert (versions / "1.5.4").is_dir()


@POSIX_ONLY
def test_a_symlink_in_versions_is_never_followed_or_removed(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    versions.mkdir()
    outside = tmp_path / "precious"
    (outside / PRODUCT).mkdir(parents=True)
    (outside / PRODUCT / "keep.txt").write_text("keep")
    (versions / "1.4.0").symlink_to(outside, target_is_directory=True)
    (versions / "1.4.1").symlink_to(outside / PRODUCT / "keep.txt")
    with fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
    assert (versions / "1.4.0").is_symlink() and (versions / "1.4.1").is_symlink()
    assert (outside / PRODUCT / "keep.txt").read_text() == "keep"
    assert result.cleanup.removed == ()


def test_the_running_version_is_kept_with_no_pointer(tmp_path, key, monkeypatch):
    install = running_install(tmp_path)
    versions = install.parent / "versions"
    version_folder(versions, "1.5.1")
    version_folder(versions, "1.4.9")
    version_folder(versions, "1.4.0")
    running = versions / "1.5.1" / PRODUCT / PRODUCT
    # The bootloader's folder is checked as well as the executable.
    monkeypatch.setattr(
        sys, "_MEIPASS", str(versions / "1.4.9" / PRODUCT / "_internal"), raising=False
    )
    assert not (versions / us.POINTER).exists()
    with fake_host() as host:
        result = stage_version(running, host, key, "1.6.0", 8, running_version="1.5.1")
    assert {"1.5.1", "1.4.9", "1.6.0"} <= names(versions)
    assert result.cleanup.removed == ("1.4.0",)


def test_a_corrupt_pointer_removes_nothing(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    version_folder(versions, "1.5.1")
    (versions / us.POINTER).write_text("{not json")
    with fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
    assert {"1.4.0", "1.5.1", "1.6.0"} <= names(versions)
    assert result.cleanup.removed == ()


def test_a_folder_a_running_chat_holds_is_kept_and_said(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    version_folder(versions, "1.4.1")
    us.hold_in_use(executable=versions / "1.4.0" / PRODUCT / PRODUCT)
    with fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
        assert (versions / "1.4.0").is_dir()
        assert result.cleanup.removed == ("1.4.1",)
        assert result.cleanup.in_use == ("1.4.0",)
        assert "1.4.0" in companion_update.cleanup_words(
            result.cleanup
        ) and "still" in companion_update.cleanup_words(result.cleanup)
        # Once that chat ends, its folder goes at the next stage.
        us._release_in_use()
        later = stage_version(exe, host, key, "1.7.0", 9)
    assert later.cleanup.removed == ("1.4.0",)


def test_a_chat_holding_its_folder_exits_without_a_traceback(tmp_path):
    """The held marker is released before shutdown, not by the garbage collector.

    Released during interpreter teardown, its unlock imported fcntl after the
    import system was gone, and every staged chat ended by printing
    "ImportError: sys.meta_path is None" to its client's log.
    """
    exe = tmp_path / "versions" / "1.5.1" / PRODUCT / PRODUCT
    exe.parent.mkdir(parents=True)
    code = (
        "import sys; from pathlib import Path; from battlemap_mcp import update_staging as us; "
        "us.hold_in_use(executable=Path(sys.argv[1]))"
    )
    root = Path(__file__).resolve().parents[1]
    run = subprocess.run(
        [sys.executable, "-c", code, str(exe)],
        capture_output=True,
        text=True,
        cwd=root,
        timeout=60,
    )
    assert run.stderr == "", run.stderr
    assert run.returncode == 0
    assert any(p.name.startswith(us.IN_USE) for p in exe.parents[1].iterdir())


def test_only_a_staged_copy_marks_its_folder(tmp_path):
    exe = running_install(tmp_path)
    us.hold_in_use(executable=exe)
    assert not (exe.parent / "versions").exists()


# Failures never fail the update


def test_a_folder_that_cannot_be_removed_is_a_note_not_a_failure(tmp_path, key, monkeypatch):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")

    def in_use(source, target):
        raise PermissionError(13, "in use by another process")

    monkeypatch.setattr(us, "_set_aside_folder", in_use)
    with fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
    assert result.version == "1.6.0" and read_pointer(versions)["version"] == "1.6.0"
    assert (versions / "1.4.0").is_dir()
    assert result.cleanup.removed == () and result.cleanup.not_removed == ("1.4.0",)
    assert "1.4.0" in companion_update.cleanup_words(result.cleanup)


def test_a_half_removed_folder_is_finished_by_the_next_stage(tmp_path, key, monkeypatch):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    real = us.shutil.rmtree

    def stuck(path, *args, **kwargs):
        if Path(path).name.startswith(".removing-") and not kwargs.get("ignore_errors"):
            raise PermissionError(13, "a file is in use")
        return real(path, *args, **kwargs)

    with fake_host() as host:
        monkeypatch.setattr(us.shutil, "rmtree", stuck)
        result = stage_version(exe, host, key, "1.6.0", 8)
        assert result.cleanup.not_removed == ("1.4.0",)
        assert "1.4.0" not in names(versions)
        assert [n for n in names(versions) if n.startswith(".removing-")]
        monkeypatch.setattr(us.shutil, "rmtree", real)
        stage_version(exe, host, key, "1.7.0", 9)
    assert not [n for n in names(versions) if n.startswith(".removing-")]


def test_a_crash_mid_cleanup_leaves_the_pointer_and_kept_versions(tmp_path, key, monkeypatch):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    version_folder(versions, "1.4.1")
    good = version_folder(versions, "1.5.1")
    current = version_folder(versions, "1.5.3")
    write_pointer(versions, current, last_good=good)
    pointer_before = (versions / us.POINTER).read_bytes()
    kept_before = {
        p.relative_to(versions).as_posix(): p.read_bytes()
        for v in ("1.5.1", "1.5.3")
        for p in (versions / v).rglob("*")
        if p.is_file()
    }
    real = us._set_aside_folder
    calls = []

    def crash(source, target):
        calls.append(source.name)
        if len(calls) == 2:
            raise SystemExit("killed")
        real(source, target)

    monkeypatch.setattr(us, "_set_aside_folder", crash)
    with fake_host() as host, pytest.raises(SystemExit):
        stage_version(exe, host, key, "1.6.0", 8)
    assert (versions / us.POINTER).read_bytes() == pointer_before
    assert {
        p.relative_to(versions).as_posix(): p.read_bytes()
        for v in ("1.5.1", "1.5.3")
        for p in (versions / v).rglob("*")
        if p.is_file()
    } == kept_before
    # The launch decision still works from what is left.
    assert us.resolve_launch(executable=exe, running_version="1.5.0", environ={}).target == (
        versions / "1.5.3" / PRODUCT / PRODUCT
    )


# Cleanup happens only while the stage lock is held


def test_cleanup_runs_only_inside_the_stage_lock(tmp_path, key, monkeypatch):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    real = us._remove_old_versions
    seen = []

    def inside(versions_dir, *args, **kwargs):
        with pytest.raises(TimeoutError):
            with sm.exclusive_lock(versions_dir / us.LOCK, wait=0):
                pass
        seen.append(True)
        return real(versions_dir, *args, **kwargs)

    monkeypatch.setattr(us, "_remove_old_versions", inside)
    with fake_host() as host:
        stage_version(exe, host, key, "1.6.0", 8)
    assert seen == [True]


def test_a_second_companion_staging_removes_nothing(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    with fake_host() as host, sm.exclusive_lock(versions / us.LOCK, wait=0):
        private, public = key
        man = verified(*release(private, {archive_name("1.6.0"): b"a"}, version="1.6.0"), public)
        assert refused(stage, exe, man, host) == "busy"
    assert (versions / "1.4.0").is_dir()


def test_markers_of_ended_chats_are_deleted_even_in_kept_folders(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    current = version_folder(versions, "1.5.1")
    write_pointer(versions, current)
    for n in range(3):
        (versions / "1.5.1" / f"{us.IN_USE}{n}-dead").write_bytes(b"")
    us.hold_in_use(executable=versions / "1.5.1" / PRODUCT / PRODUCT)
    with fake_host() as host:
        stage_version(exe, host, key, "1.6.0", 8)
    left = [p.name for p in (versions / "1.5.1").glob(f"{us.IN_USE}*")]
    assert len(left) == 1 and not left[0].endswith("-dead")  # only the live one


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX: a held file can be deleted")
def test_a_marker_deleted_before_its_process_locked_it_is_replaced(tmp_path, monkeypatch):
    # A stage judging the folder deleted the new marker between its creation
    # and the starting process's lock: that process must hold another one.
    from contextlib import contextmanager

    folder = tmp_path / "versions" / "1.5.1"
    (folder / PRODUCT).mkdir(parents=True)
    real = sm.exclusive_lock
    calls = []

    @contextmanager
    def raced(path, *, wait):
        calls.append(path)
        with real(path, wait=wait):
            if len(calls) == 1:
                path.unlink()  # what the cleaner did just before this lock
            yield

    monkeypatch.setattr(us.signed_manifest, "exclusive_lock", raced)
    try:
        us.hold_in_use(executable=folder / PRODUCT / PRODUCT)
        monkeypatch.setattr(us.signed_manifest, "exclusive_lock", real)
        markers = list(folder.glob(f"{us.IN_USE}*"))
        assert len(calls) == 2 and markers == [calls[1]]
        assert us._held(folder) is True
    finally:
        us._release_in_use()
    assert us._held(folder) is False


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX: a held file can be deleted")
def test_a_dead_marker_is_deleted_only_while_the_cleaner_holds_it(tmp_path, monkeypatch):
    from contextlib import contextmanager

    folder = tmp_path / "versions" / "1.4.0"
    folder.mkdir(parents=True)
    marker = folder / f"{us.IN_USE}1-dead"
    marker.write_bytes(b"")
    real = sm.exclusive_lock
    holding = []
    deleted_while_held = []

    @contextmanager
    def watched(path, *, wait):
        with real(path, wait=wait):
            holding.append(True)
            try:
                yield
            finally:
                holding.pop()

    original_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        if self == marker:
            deleted_while_held.append(bool(holding))
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(us.signed_manifest, "exclusive_lock", watched)
    monkeypatch.setattr(Path, "unlink", unlink)
    assert us._held(folder) is False
    assert not marker.exists() and deleted_while_held == [True]


def test_a_failed_build_no_newer_than_the_confirmed_one_leaves_the_list():
    good = {"version": "1.5.1"}
    failed = [{"version": "1.5.0"}, {"version": "1.5.1"}, {"version": "1.5.2"}]
    assert us._still_failed(failed, good) == [{"version": "1.5.2"}]
    assert us._still_failed(failed, None) == failed


# What counts as a version folder, and what counts as a marker


def test_the_registered_copy_marks_nothing_anywhere(tmp_path):
    exe = running_install(tmp_path)
    before = sorted(tmp_path.rglob("*"))
    us.hold_in_use(executable=exe)
    assert sorted(tmp_path.rglob("*")) == before


@POSIX_ONLY
def test_a_directory_or_a_link_is_not_a_marker_of_a_running_chat(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    version_folder(versions, "1.4.1")
    (versions / "1.4.0" / f"{us.IN_USE}dir").mkdir()
    held_elsewhere = tmp_path / "held"
    held_elsewhere.write_bytes(b"")
    (versions / "1.4.1" / f"{us.IN_USE}link").symlink_to(held_elsewhere)
    with sm.exclusive_lock(held_elsewhere, wait=0), fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
    assert result.cleanup.in_use == ()
    assert set(result.cleanup.removed) == {"1.4.0", "1.4.1"}
    assert held_elsewhere.exists()  # the link's target was never touched


def test_a_plain_file_named_like_a_version_is_left_alone_and_not_reported(tmp_path, key):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    versions.mkdir()
    (versions / "1.4.0").write_text("mine")
    with fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
    assert (versions / "1.4.0").read_text() == "mine"
    assert result.cleanup == us.Cleanup()


def test_a_folder_that_is_a_link_or_junction_is_not_removed(tmp_path, key, monkeypatch):
    """On Windows a junction is a directory that is_symlink does not report."""
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    version_folder(versions, "1.4.1")
    monkeypatch.setattr(us.installer, "_is_link", lambda path: path.name == "1.4.0")
    with fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
    assert (versions / "1.4.0").is_dir()
    assert result.cleanup.removed == ("1.4.1",)


def test_a_marker_that_cannot_be_deleted_is_not_a_failure(tmp_path, key, monkeypatch):
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    version_folder(versions, "1.4.0")
    kept = version_folder(versions, "1.5.1")
    write_pointer(versions, kept)
    (versions / "1.4.0" / f"{us.IN_USE}0-dead").write_bytes(b"")
    (versions / "1.5.1" / f"{us.IN_USE}1-dead").write_bytes(b"")
    real = Path.unlink

    def stuck(self, *args, **kwargs):
        if self.name.startswith(us.IN_USE):
            raise PermissionError(13, "opened again meanwhile")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", stuck)
    with fake_host() as host:
        result = stage_version(exe, host, key, "1.6.0", 8)
    assert result.cleanup.in_use == ()  # a dead marker does not hold its folder
    assert result.cleanup.removed == ("1.4.0",)
    assert (versions / "1.5.1" / f"{us.IN_USE}1-dead").exists()
