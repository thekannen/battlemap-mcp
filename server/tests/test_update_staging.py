"""Everything runs against fake bundles in temporary folders and a fake release
host on localhost; nothing here touches an installed companion.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from battlemap_mcp import safe_fetch
from battlemap_mcp import signed_manifest as sm
from battlemap_mcp import update_staging as us
from tests.fake_release_server import fake_host
from tests.signing_helpers import entry, manifest, new_key, signed

NOW = datetime(2026, 11, 30, tzinfo=UTC)
STARTED = {us.HANDOVER_ENV: us.HANDOVER_START}
LOCAL = safe_fetch.Source(allowed_hosts=frozenset({"127.0.0.1"}), insecure_localhost=True)
PRODUCT = sm.PRODUCT
POSIX_ONLY = pytest.mark.skipif(sys.platform.startswith("win"), reason="shell-script fake bundle")


@pytest.fixture
def key():
    return new_key()


@pytest.fixture(autouse=True)
def private_floor(monkeypatch, tmp_path):
    monkeypatch.setattr(sm, "floor_path", lambda: tmp_path / "floor.json")
    monkeypatch.delenv(us.HANDOVER_ENV, raising=False)


def bundle_files(version="1.5.1", windows=False, extra_unlisted=None, launcher=b"LAUNCHER"):
    """A companion bundle as release.py lays it out, with its INVENTORY.json."""
    if windows:
        files = {
            f"{PRODUCT}.exe": launcher,
            f"{PRODUCT}.pkg": f"payload {version}".encode(),
            "_internal/lib.pyd": b"lib",
        }
    else:
        files = {
            PRODUCT: f"#!/bin/sh\necho '{PRODUCT} {version}'\necho 'official project'\n".encode(),
            "_internal/lib.so": b"lib",
            "Connect Codex.command": b"#!/bin/sh\n",
        }
    inventory = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    files["INVENTORY.json"] = json.dumps(inventory, indent=2).encode()
    files.update(extra_unlisted or {})
    return files


def tarball(files: dict[str, bytes], top=PRODUCT) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(f"{top}/{name}")
            info.size = len(data)
            info.mode = 0o755 if name in {PRODUCT, "Connect Codex.command"} else 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def zipball(files: dict[str, bytes], top=PRODUCT) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(f"{top}/{name}", data)
    return buffer.getvalue()


def archive_name(version, system="Darwin", machine="arm64"):
    return us.archive_name(version, system=system, machine=machine)


def release(private, archives: dict[str, bytes], *, version="1.5.1", sequence=7):
    value = manifest(
        version=version,
        sequence=sequence,
        files=[entry(name, data) for name, data in archives.items()]
        + [entry("SHA256SUMS", b"sums")],
    )
    return signed(value, private)


def running_install(tmp_path, windows=False) -> Path:
    """A folder that looks like an unpacked 1.5.0 companion."""
    root = tmp_path / "install" / PRODUCT
    root.mkdir(parents=True)
    exe = root / (f"{PRODUCT}.exe" if windows else PRODUCT)
    exe.write_bytes(b"LAUNCHER" if windows else b"#!/bin/sh\necho old\n")
    exe.chmod(0o755)
    (root / "_internal").mkdir()
    (root / "_internal/lib.so").write_bytes(b"old lib")
    return exe


def snapshot(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and "versions" not in p.relative_to(root).parts
    }


def verified(raw, signature, public):
    return sm.verify(raw, signature, kind="release", trusted_keys=(public,), now=NOW)


def stage(exe, man, host, **kwargs):
    kwargs.setdefault("running_version", "1.5.0")
    kwargs.setdefault("system", "Darwin")
    kwargs.setdefault("machine", "arm64")
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("channel", "download")
    kwargs.setdefault("frozen", True)
    return us.stage(man, executable=exe, base_url=host.base, source=LOCAL, **kwargs)


def refused(call, *args, **kwargs) -> str:
    with pytest.raises(us.StageError) as caught:
        call(*args, **kwargs)
    return caught.value.reason


# Install types: updates.install_channel decides, staging only follows it


def test_only_a_frozen_download_is_staged(tmp_path, key):
    exe = running_install(tmp_path)
    private, public = key
    man = verified(*release(private, {"a.zip": b"a"}), public)
    channels = [
        "pip",
        "pipx",
        "uv-tool",
        "uvx",
        "deb",
        "claude-code-plugin",
        "claude-desktop-extension",
    ]
    with fake_host() as host:
        for channel in channels:
            assert refused(stage, exe, man, host, channel=channel) == f"not_stageable:{channel}"
        # A source checkout is a "download" that is not frozen.
        assert refused(stage, exe, man, host, frozen=False) == "not_stageable:download"
        assert host.requests == []


def test_advice_is_the_update_notices_own_wording():
    for channel in ("pip", "pipx", "uv-tool", "uvx"):
        assert us.updates.upgrade_instruction(channel) in us.advice(channel, "9.9.9")
    assert "apt install" in us.advice("deb", "9.9.9")
    assert "/plugin" in us.advice("claude-code-plugin", "9.9.9")
    assert ".mcpb" in us.advice("claude-desktop-extension", "9.9.9")
    assert us.advice("download", "9.9.9", frozen=False) == (
        "This companion runs from a source checkout: pull the new version with git."
    )


def test_the_install_root_is_found_from_a_staged_version_too(tmp_path):
    root = tmp_path / "install" / PRODUCT
    assert us.install_root(root / PRODUCT) == root
    staged = root / "versions" / "1.5.1" / PRODUCT / PRODUCT
    assert us.install_root(staged) == root
    assert us.is_staged_copy(staged)
    assert not us.is_staged_copy(root / PRODUCT)


@pytest.mark.parametrize(
    "parts",
    [
        ("1.5.0", PRODUCT, PRODUCT),  # unpacked by hand into a folder named like a version
        ("versions", "latest", PRODUCT, "x"),
        ("versions", "1.5.1", "other", "x"),
    ],
)
def test_only_the_staging_layout_counts_as_a_staged_copy(tmp_path, parts):
    executable = tmp_path.joinpath(*parts)
    assert not us.is_staged_copy(executable)
    assert us.install_root(executable) == executable.parent


def test_archive_names_follow_the_release_build():
    assert archive_name("1.5.1") == f"{PRODUCT}-companion-1.5.1-macos-arm64.tar.gz"
    assert us.archive_name("1.5.1", system="Windows", machine="AMD64") == (
        f"{PRODUCT}-companion-1.5.1-windows-x64.zip"
    )
    assert us.archive_name("1.5.1", system="Linux", machine="aarch64") is None


# Fetching the release manifest


def test_the_release_manifest_is_fetched_from_the_versions_tag(key):
    private, public = key
    raw, signature = release(private, {"a.zip": b"a"})
    with fake_host() as host:
        host.add(f"/v1.5.1/{us.MANIFEST_NAME}", raw)
        host.add(f"/v1.5.1/{us.SIGNATURE_NAME}", signature)
        man = us.fetch_release_manifest(
            "1.5.1", base_url=host.base, source=LOCAL, trusted_keys=(public,), now=NOW
        )
    assert man.version == "1.5.1"


def test_a_manifest_for_another_version_is_refused(key):
    private, public = key
    raw, signature = release(private, {"a.zip": b"a"}, version="1.5.0")
    with fake_host() as host:
        host.add(f"/v1.5.1/{us.MANIFEST_NAME}", raw)
        host.add(f"/v1.5.1/{us.SIGNATURE_NAME}", signature)
        with pytest.raises(sm.NotVerified) as caught:
            us.fetch_release_manifest(
                "1.5.1", base_url=host.base, source=LOCAL, trusted_keys=(public,), now=NOW
            )
    assert caught.value.reason == "version_mismatch"


def test_an_old_release_manifest_is_a_rollback(key):
    private, public = key
    sm.atomic_write(sm.floor_path(), sm.canonical_bytes({"release": 9}))
    raw, signature = release(private, {"a.zip": b"a"}, sequence=7)
    with fake_host() as host:
        host.add(f"/v1.5.1/{us.MANIFEST_NAME}", raw)
        host.add(f"/v1.5.1/{us.SIGNATURE_NAME}", signature)
        with pytest.raises(sm.NotVerified) as caught:
            us.fetch_release_manifest(
                "1.5.1", base_url=host.base, source=LOCAL, trusted_keys=(public,), now=NOW
            )
    assert caught.value.reason == "rollback"


def test_no_production_key_means_no_manifest(key, no_trusted_keys):
    with fake_host() as host:
        with pytest.raises(sm.NotVerified) as caught:
            us.fetch_release_manifest("1.5.1", base_url=host.base, source=LOCAL, now=NOW)
        assert host.requests == []
    assert caught.value.reason == "no_production_key"


# Staging


@POSIX_ONLY
def test_a_release_is_staged_beside_the_running_install(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    root = exe.parent
    before = snapshot(root)
    archive = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
        result = stage(exe, man, host)
    staged = root / "versions" / "1.5.1" / PRODUCT / PRODUCT
    assert result.version == "1.5.1"
    assert result.executable == staged
    assert staged.is_file() and os.access(staged, os.X_OK)
    assert snapshot(root) == before  # nothing running was touched
    pointer = json.loads((root / "versions" / us.POINTER).read_text())
    assert pointer["version"] == "1.5.1"
    assert pointer["state"] == "pending"
    assert pointer["attempts"] == 0
    assert pointer["previous"] == "1.5.0"
    assert pointer["sha256"] == hashlib.sha256(staged.read_bytes()).hexdigest()
    assert sm.floor("release") == 7
    assert not list((root / "versions").glob(".staging-*"))
    with sm.exclusive_lock(root / "versions" / us.LOCK, wait=0):
        pass  # released again


def test_a_release_not_newer_than_the_running_one_is_refused(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    man = verified(*release(private, {archive_name("1.5.0"): b"a"}, version="1.5.0"), public)
    with fake_host() as host:
        assert refused(stage, exe, man, host) == "not_newer"


def test_no_archive_for_this_platform_is_refused(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    man = verified(*release(private, {archive_name("1.5.1", "Windows", "AMD64"): b"a"}), public)
    with fake_host() as host:
        assert refused(stage, exe, man, host) == "no_archive_for_platform"
        assert refused(stage, exe, man, host, system="Linux", machine="aarch64") == (
            "unsupported_platform"
        )


@pytest.mark.parametrize(
    ("archive", "expected"),
    [
        (lambda: tarball(bundle_files(), top="someone-else"), "wrong_product"),
        (
            lambda: tarball({k: v for k, v in bundle_files().items() if k != PRODUCT}),
            "missing_file",
        ),
        (
            lambda: tarball(bundle_files(extra_unlisted={"_internal/evil.so": b"x"})),
            "unexpected_file",
        ),
        (lambda: tarball({**bundle_files(), "INVENTORY.json": b"not json"}), "bad_inventory"),
        (lambda: zipball(bundle_files()), "wrong_format"),
    ],
)
def test_a_bad_archive_leaves_no_trace(tmp_path, key, archive, expected):
    private, public = key
    exe = running_install(tmp_path)
    data = archive()
    man = verified(*release(private, {archive_name("1.5.1"): data}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", data)
        assert refused(stage, exe, man, host, check=lambda *_: None) == expected
    versions = exe.parent / "versions"
    assert not (versions / us.POINTER).exists()
    assert not (versions / "1.5.1").exists()
    assert not list(versions.glob(".staging-*"))


def test_a_tampered_download_is_refused(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    good = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): good}), public)
    with fake_host() as host:
        # The same length as the signed archive, so only the hash can tell.
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", bytes([good[0] ^ 1]) + good[1:])
        assert refused(stage, exe, man, host) == "hash_mismatch"
    assert not (exe.parent / "versions" / us.POINTER).exists()


@pytest.mark.parametrize(
    ("code", "out"),
    [
        (0, f"{PRODUCT} 9.9.9\n"),  # starts, names another version
        (3, f"{PRODUCT} 1.5.1\n"),  # names the right version, exits badly
        (0, ""),
    ],
)
def test_the_self_check_needs_the_right_version_and_a_clean_exit(tmp_path, monkeypatch, code, out):
    monkeypatch.setattr(
        us.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, code, out, ""),
    )
    assert refused(us.self_check, tmp_path / "exe", "1.5.1") == "self_check_failed"


def test_a_self_check_that_hangs_is_a_failure(tmp_path, monkeypatch):
    def hang(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 60)

    monkeypatch.setattr(us.subprocess, "run", hang)
    assert refused(us.self_check, tmp_path / "exe", "1.5.1") == "self_check_failed"


def test_the_self_check_passes_a_start_that_names_its_version(tmp_path, monkeypatch):
    monkeypatch.setattr(
        us.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, f"{PRODUCT} 1.5.1\n", ""),
    )
    us.self_check(tmp_path / "exe", "1.5.1")


@POSIX_ONLY
def test_a_staged_copy_that_does_not_start_is_not_pointed_at(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    files = bundle_files()
    files[PRODUCT] = b"#!/bin/sh\necho 'something else'\nexit 3\n"
    files["INVENTORY.json"] = json.dumps(
        {k: hashlib.sha256(v).hexdigest() for k, v in files.items() if k != "INVENTORY.json"}
    ).encode()
    archive = tarball(files)
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
        assert refused(stage, exe, man, host) == "self_check_failed"
    assert not (exe.parent / "versions" / us.POINTER).exists()
    assert not (exe.parent / "versions" / "1.5.1").exists()


def test_two_companions_cannot_stage_at_once(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    versions.mkdir()
    man = verified(*release(private, {archive_name("1.5.1"): b"a"}), public)
    with fake_host() as host, sm.exclusive_lock(versions / us.LOCK, wait=0):
        assert refused(stage, exe, man, host) == "busy"


@POSIX_ONLY
def test_a_lock_file_nobody_holds_and_crashed_staging_are_cleared(tmp_path, key):
    """A crash leaves the lock file, but the OS released the lock with the process."""
    private, public = key
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    crashed = versions / ".staging-crashed"
    crashed.mkdir(parents=True)  # young: only the lock says nobody is staging
    (versions / us.LOCK).write_text("12345")
    archive = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
        stage(exe, man, host)
    assert not crashed.exists()
    assert (versions / us.POINTER).exists()


@POSIX_ONLY
def test_a_slow_stage_keeps_its_lock_and_folder(tmp_path, key, monkeypatch):
    """No age limit: a download longer than any timeout is never taken over."""
    private, public = key
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"
    archive = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)
    seen = {}
    real_fetch = safe_fetch.fetch_file

    def slow_fetch(url, target, **kwargs):
        # Pretend hours passed: age the lock and the staging folder.
        old = time.time() - 5 * 3600
        os.utime(versions / us.LOCK, (old, old))
        os.utime(target.parent, (old, old))
        seen["second"] = failure_reason(lambda: stage(exe, man, host))
        return real_fetch(url, target, **kwargs)

    def failure_reason(call):
        try:
            call()
        except us.StageError as error:
            return error.reason
        return None

    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
        monkeypatch.setattr(safe_fetch, "fetch_file", slow_fetch)
        result = stage(exe, man, host)
    assert seen["second"] == "busy"
    assert result.executable.is_file()


@POSIX_ONLY
def test_staging_the_same_version_twice_reuses_the_verified_copy(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    archive = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
        stage(exe, man, host)
        count = len(host.requests)
        second = stage(exe, man, host)
        assert len(host.requests) == count
    assert second.reused


@POSIX_ONLY
def test_staging_a_version_again_keeps_what_its_starts_recorded(tmp_path, key):
    """update_companion stages again when asked to install the mod as well: a
    chat started in between must stay confirmed, and a count must not reset."""
    private, public = key
    exe = running_install(tmp_path)
    archive = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
        first = stage(exe, man, host)
        assert launch(exe).target == first.executable
        assert read_pointer(exe.parent)["attempts"] == 1
        assert stage(exe, man, host).reused
        assert read_pointer(exe.parent)["attempts"] == 1
        us.confirm_started(executable=first.executable, version="1.5.1", environ=STARTED)
        before = (exe.parent / "versions" / us.POINTER).read_bytes()
        again = stage(exe, man, host)
    assert again.reused and again.executable == first.executable
    assert (exe.parent / "versions" / us.POINTER).read_bytes() == before
    assert read_pointer(exe.parent)["state"] == "confirmed"


@pytest.mark.parametrize(
    ("launcher", "expected"), [(b"LAUNCHER", None), (b"NEW", "launcher_changed")]
)
def test_windows_keeps_the_pinned_launcher(tmp_path, key, launcher, expected):
    private, public = key
    exe = running_install(tmp_path, windows=True)
    name = archive_name("1.5.1", "Windows", "AMD64")
    data = zipball(bundle_files(windows=True, launcher=launcher))
    man = verified(*release(private, {name: data}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{name}", data)
        kwargs = dict(system="Windows", machine="AMD64", check=lambda *_: None)
        if expected:
            assert refused(stage, exe, man, host, **kwargs) == expected
            assert not (exe.parent / "versions" / "1.5.1").exists()
            return
        result = stage(exe, man, host, **kwargs)
    assert result.executable.name == f"{PRODUCT}.exe"
    payload = result.executable.parent / f"{PRODUCT}.pkg"
    assert payload.read_bytes() == b"payload 1.5.1"
    # The whole Python payload is the .pkg: staging records its hash, so a swap is caught.
    pointer = read_pointer(exe.parent)
    assert pointer["payload_sha256"] == hashlib.sha256(b"payload 1.5.1").hexdigest()
    payload.write_bytes(b"swapped")
    assert launch(exe).reason == "staged_copy_changed"


# Which version starts next


def make_pointer(root: Path, version="1.5.1", **fields) -> Path:
    staged = root / "versions" / version / PRODUCT / PRODUCT
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_bytes(b"#!/bin/sh\n")
    (staged.parent / "INVENTORY.json").write_text("{}")
    pointer = {
        "schema": 1,
        "version": version,
        "sha256": hashlib.sha256(staged.read_bytes()).hexdigest(),
        "inventory_sha256": hashlib.sha256(b"{}").hexdigest(),
        "payload_sha256": None,
        "state": "pending",
        "attempts": 0,
        "previous": "1.5.0",
        "staged": "2026-11-30T00:00:00+00:00",
        "sequence": 7,
        "last_good": None,
        "failed": [],
    }
    pointer.update(fields)
    (root / "versions" / us.POINTER).write_text(json.dumps(pointer))
    return staged


def read_pointer(root: Path) -> dict:
    return json.loads((root / "versions" / us.POINTER).read_text())


def launch(exe, environ=None, version="1.5.0"):
    return us.resolve_launch(executable=exe, running_version=version, environ=environ or {})


def test_no_pointer_runs_this_copy(tmp_path):
    exe = running_install(tmp_path)
    assert launch(exe).target is None


def test_a_pending_pointer_hands_over_and_counts_attempts(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    decision = launch(exe)
    assert decision.target == staged
    assert read_pointer(exe.parent)["attempts"] == 1


def test_a_stage_finishing_during_a_start_keeps_its_pointer(tmp_path, monkeypatch):
    """The start read the old pointer, then a stage wrote a new one: not overwritten."""
    exe = running_install(tmp_path)
    make_pointer(exe.parent)
    settled = us._settled_check

    def stage_finishes(*args, **kwargs):
        result = settled(*args, **kwargs)
        pointer = read_pointer(exe.parent)
        pointer["sha256"] = "f" * 64
        pointer["attempts"] = 0
        written.append(sm.canonical_bytes(pointer))
        (exe.parent / "versions" / us.POINTER).write_bytes(written[0])
        return result

    written: list[bytes] = []
    monkeypatch.setattr(us, "_settled_check", stage_finishes)
    launch(exe)
    assert (exe.parent / "versions" / us.POINTER).read_bytes() == written[0]


def test_a_running_stage_makes_a_start_skip_its_pointer_write(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    versions = exe.parent / "versions"
    before = (versions / us.POINTER).read_bytes()
    with sm.exclusive_lock(versions / us.LOCK, wait=0):
        began = time.monotonic()
        decision = launch(exe)
        waited = time.monotonic() - began
    assert decision.target == staged  # the decision stands; only the count is skipped
    assert waited < 2.0
    assert (versions / us.POINTER).read_bytes() == before


def test_three_unconfirmed_starts_roll_back(tmp_path):
    exe = running_install(tmp_path)
    make_pointer(exe.parent)
    for _ in range(us.MAX_ATTEMPTS):
        assert launch(exe).target is not None
    decision = launch(exe)
    assert decision.target is None
    assert decision.reason == "rolled_back"
    assert read_pointer(exe.parent)["state"] == "failed"
    assert launch(exe).target is None  # and stays rolled back
    # Later starts keep the reason it was set aside.
    assert read_pointer(exe.parent)["failure"] == "rolled_back"


def test_a_confirmed_version_keeps_starting(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    assert launch(exe).target == staged
    assert read_pointer(exe.parent)["attempts"] == 1
    us.confirm_started(executable=staged, version="1.5.1", environ=STARTED)
    assert read_pointer(exe.parent)["state"] == "confirmed"
    # Confirming clears the count of unconfirmed starts.
    assert read_pointer(exe.parent)["attempts"] == 0
    for _ in range(5):
        assert launch(exe).target == staged
    assert read_pointer(exe.parent)["attempts"] == 0


def test_confirming_another_version_changes_nothing(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    us.confirm_started(executable=staged, version="1.5.2", environ=STARTED)
    assert read_pointer(exe.parent)["state"] == "pending"


def test_a_changed_staged_executable_is_never_started(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    staged.write_bytes(b"#!/bin/sh\necho tampered\n")
    decision = launch(exe)
    assert (decision.target, decision.reason) == (None, "staged_copy_changed")
    assert read_pointer(exe.parent)["state"] == "failed"


def test_a_missing_staged_copy_falls_back(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    staged.unlink()
    assert launch(exe).target is None


@pytest.mark.parametrize("version", ["1.4.9", "1.5.0"])
@pytest.mark.parametrize("state", ["pending", "confirmed"])
def test_a_staged_copy_not_newer_than_this_one_is_never_started(tmp_path, version, state):
    exe = running_install(tmp_path)
    make_pointer(exe.parent, version=version, state=state)  # an intact copy at that version
    pointer_file = exe.parent / "versions" / us.POINTER
    before = pointer_file.read_bytes()
    assert launch(exe) == us.Launch(None, "not_newer")
    peeked = us.peek_launch(executable=exe, running_version="1.5.0", environ={})
    assert peeked == us.Launch(None, "not_newer")
    assert pointer_file.read_bytes() == before


def test_a_failed_pointer_is_never_started(tmp_path):
    exe = running_install(tmp_path)
    make_pointer(exe.parent, state="failed")
    assert launch(exe) == us.Launch(None, "failed")


ODD_POINTERS = [
    {"version": "../../evil"},
    {"schema": 2},
    {"attempts": "x"},
    {"attempts": True},
    {"state": "weird"},
    {"last_good": {"version": "../x"}},
    {"failed": [{}]},
    {"failed": "x"},
]


@pytest.mark.parametrize("fields", ODD_POINTERS)
def test_an_odd_pointer_is_ignored(tmp_path, fields):
    exe = running_install(tmp_path)
    make_pointer(exe.parent)
    pointer = read_pointer(exe.parent)
    pointer.update(fields)
    (exe.parent / "versions" / us.POINTER).write_text(json.dumps(pointer))
    assert us._read_pointer(exe.parent / "versions") is None
    assert launch(exe) == us.Launch(None, "no_pointer")
    peeked = us.peek_launch(executable=exe, running_version="1.5.0", environ={})
    assert peeked == us.Launch(None, "no_pointer")


@POSIX_ONLY
@pytest.mark.parametrize("fields", ODD_POINTERS)
def test_a_stage_over_an_odd_pointer_still_succeeds(tmp_path, key, fields):
    private, public = key
    exe = running_install(tmp_path)
    make_pointer(exe.parent, version="1.4.0")
    pointer = read_pointer(exe.parent)
    pointer.update(fields)
    (exe.parent / "versions" / us.POINTER).write_text(json.dumps(pointer))
    with fake_host() as host:
        man = publish_version(host, private, public, "1.5.1", 7)
        stage(exe, man, host)
    assert read_pointer(exe.parent)["version"] == "1.5.1"
    assert (exe.parent / "versions" / "1.4.0").is_dir()  # unreadable: nothing removed


def test_an_unreadable_pointer_is_ignored(tmp_path):
    exe = running_install(tmp_path)
    (exe.parent / "versions").mkdir()
    (exe.parent / "versions" / us.POINTER).write_text("garbage")
    assert launch(exe).target is None


def test_a_handed_over_process_never_hands_over_again(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    assert launch(exe, environ={us.HANDOVER_ENV: "1"}).target is None
    # A staged copy never redirects, whatever the pointer says.
    assert launch(staged, version="1.5.1").target is None
    # Not even to a newer, intact copy the pointer names.
    newer = make_pointer(exe.parent, version="1.5.2")
    assert newer.is_file()
    assert launch(staged, version="1.5.1") == us.Launch(None, "staged_copy")
    peeked = us.peek_launch(executable=staged, running_version="1.5.1", environ={})
    assert peeked == us.Launch(None, "staged_copy")


@POSIX_ONLY
def test_hand_over_keeps_arguments_and_exit_code(tmp_path):
    target = tmp_path / "staged"
    target.write_text('#!/bin/sh\necho "args:$*"\necho "env:$BATTLEMAP_MCP_HANDED_OVER"\nexit 7\n')
    target.chmod(0o755)
    env_name = us.HANDOVER_ENV
    script = (
        "import sys\n"
        "from battlemap_mcp import update_staging as us\n"
        f"us.hand_over({str(target)!r}, ['doctor', '--brief'])\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        env={k: v for k, v in os.environ.items() if k != env_name},
        timeout=30,
    )
    assert result.returncode == 7
    assert "args:doctor --brief" in result.stdout
    assert "env:start" in result.stdout


def _release_builder():
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "tools" / "release.py"
    spec = importlib.util.spec_from_file_location("release_builder_for_staging", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@POSIX_ONLY
def test_an_archive_written_by_the_release_build_stages(tmp_path, key):
    """Inventory and tarball from release.py itself, with a macOS-style framework link."""
    release_builder = _release_builder()
    private, public = key
    bundle = tmp_path / "build" / PRODUCT
    (bundle / "_internal" / "Python.framework" / "Versions" / "3.11").mkdir(parents=True)
    (bundle / "_internal" / "Python.framework" / "Versions" / "3.11" / "Python").write_bytes(b"py")
    os.symlink("3.11", bundle / "_internal" / "Python.framework" / "Versions" / "Current")
    os.symlink("Python.framework/Versions/Current/Python", bundle / "_internal" / "Python")
    exe = bundle / PRODUCT
    exe.write_text(f"#!/bin/sh\necho '{PRODUCT} 1.5.1'\n")
    exe.chmod(0o755)
    release_builder.write_inventory(bundle)
    archive_path = tmp_path / archive_name("1.5.1")
    release_builder.write_tarball(archive_path, bundle)
    data = archive_path.read_bytes()

    running = running_install(tmp_path)
    man = verified(*release(private, {archive_path.name: data}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_path.name}", data)
        result = stage(running, man, host)
    staged_root = result.executable.parent
    assert (staged_root / "_internal" / "Python").read_bytes() == b"py"
    assert (staged_root / "_internal" / "Python").is_symlink()


# Rollback keeps the last version that worked


def publish_version(host, private, public, version, sequence):
    archive = tarball(bundle_files(version=version))
    name = archive_name(version)
    host.add(f"/v{version}/{name}", archive)
    return verified(*release(private, {name: archive}, version=version, sequence=sequence), public)


@POSIX_ONLY
def test_a_failed_version_rolls_back_to_the_last_confirmed_one(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        good = publish_version(host, private, public, "1.5.1", 7)
        bad = publish_version(host, private, public, "1.6.0", 8)
        first = stage(exe, good, host)
        assert launch(exe).target == first.executable
        us.confirm_started(executable=first.executable, version="1.5.1", environ=STARTED)
        second = stage(exe, bad, host, running_version="1.5.0")
    assert read_pointer(exe.parent)["last_good"]["version"] == "1.5.1"
    for _ in range(us.MAX_ATTEMPTS):
        assert launch(exe).target == second.executable  # 1.6.0 never confirms
    decision = launch(exe)
    assert (decision.target, decision.reason) == (first.executable, "rolled_back")
    pointer = read_pointer(exe.parent)
    assert (pointer["version"], pointer["state"]) == ("1.5.1", "confirmed")
    assert [f["version"] for f in pointer["failed"]] == ["1.6.0"]
    assert launch(exe).target == first.executable  # and stays on 1.5.1
    # The floor stays at 1.6.0's sequence: the fallback is local, not a re-download.
    assert sm.floor("release") == 8


@POSIX_ONLY
def test_a_build_that_failed_is_never_pointed_at_again(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        bad = publish_version(host, private, public, "1.6.0", 8)
        stage(exe, bad, host)
        for _ in range(us.MAX_ATTEMPTS + 1):
            launch(exe)
        assert read_pointer(exe.parent)["state"] == "failed"
        assert refused(stage, exe, bad, host) == "previously_failed"
    assert read_pointer(exe.parent)["state"] == "failed"


def test_without_a_last_good_version_the_registered_copy_runs(tmp_path):
    exe = running_install(tmp_path)
    make_pointer(
        exe.parent,
        last_good={
            "version": "1.4.0",
            "sha256": "0" * 64,
            "inventory_sha256": "0" * 64,
            "payload_sha256": None,
        },
    )
    for _ in range(us.MAX_ATTEMPTS):
        launch(exe)
    assert launch(exe).target is None  # 1.4.0 is older than the running 1.5.0


@POSIX_ONLY
def test_a_reused_folder_must_match_the_inventory_recorded_from_the_archive(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        man = publish_version(host, private, public, "1.5.1", 7)
        stage(exe, man, host)
        bundle = exe.parent / "versions" / "1.5.1" / PRODUCT
        # Change a library and rewrite the folder's own inventory to match it.
        (bundle / "_internal/lib.so").write_bytes(b"swapped")
        inventory = json.loads((bundle / "INVENTORY.json").read_text())
        inventory["_internal/lib.so"] = hashlib.sha256(b"swapped").hexdigest()
        (bundle / "INVENTORY.json").write_text(json.dumps(inventory))
        count = len(host.requests)
        again = stage(exe, man, host)
        assert len(host.requests) > count  # not reused: fetched again
    assert not again.reused
    assert (bundle / "_internal/lib.so").read_bytes() == b"lib"


def test_the_windows_payload_is_checked_at_every_start(tmp_path):
    exe = running_install(tmp_path, windows=True)
    staged = make_pointer(exe.parent)
    windows_exe = staged.with_name(f"{PRODUCT}.exe")
    staged.rename(windows_exe)
    payload = windows_exe.with_suffix(".pkg")
    payload.write_bytes(b"payload")
    pointer = read_pointer(exe.parent)
    pointer["payload_sha256"] = hashlib.sha256(b"payload").hexdigest()
    (exe.parent / "versions" / us.POINTER).write_text(json.dumps(pointer))
    assert launch(exe).target == windows_exe
    payload.write_bytes(b"swapped")
    assert launch(exe).reason == "staged_copy_changed"


# The environment a new version starts with


def test_the_child_environment_drops_pyinstaller_state_and_resets():
    env = us.child_environment(
        {
            "_PYI_ARCHIVE_FILE": "/old/x",
            "_PYI_PARENT_PROCESS_LEVEL": "1",
            "_MEIPASS2": "/m",
            "LANG": "C.UTF-8",
        },
        frozen=True,
        meipass="/old/_internal",
    )
    assert not [k for k in env if k.startswith("_PYI_") or k == "_MEIPASS2"]
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert env[us.HANDOVER_ENV] == "1"
    assert env["LANG"] == "C.UTF-8"


def test_a_frozen_linux_parent_restores_the_users_library_path():
    env = us.child_environment(
        {
            "LD_LIBRARY_PATH": "/old/_internal:/usr/local/lib",
            "LD_LIBRARY_PATH_ORIG": "/usr/local/lib",
        },
        frozen=True,
        meipass="/old/_internal",
        system="linux",
    )
    assert env["LD_LIBRARY_PATH"] == "/usr/local/lib"
    assert "LD_LIBRARY_PATH_ORIG" not in env
    # No _ORIG means the user had none: the bootloader's value goes.
    env = us.child_environment(
        {"LD_LIBRARY_PATH": "/old/_internal"},
        frozen=True,
        meipass="/old/_internal",
        system="linux",
    )
    assert "LD_LIBRARY_PATH" not in env


def test_a_frozen_macos_parent_keeps_the_users_library_path():
    """Measured on a real frozen build: the macOS bootloader leaves
    LD_LIBRARY_PATH alone and sets no _ORIG, so the user's value must pass."""
    env = us.child_environment(
        {"LD_LIBRARY_PATH": "/opt/user-ld", "DYLD_FALLBACK_LIBRARY_PATH": "/opt/mine"},
        frozen=True,
        meipass="/old/_internal",
        system="darwin",
    )
    assert env["LD_LIBRARY_PATH"] == "/opt/user-ld"
    assert env["DYLD_FALLBACK_LIBRARY_PATH"] == "/opt/mine"


def test_search_paths_inside_the_old_bundle_are_removed():
    env = us.child_environment(
        {
            "PATH": os.pathsep.join(["/old/_internal", "/usr/bin", "/old/_internal/bin"]),
            "DYLD_LIBRARY_PATH": "/old/_internal",
        },
        frozen=True,
        meipass="/old/_internal",
    )
    assert env["PATH"] == "/usr/bin"
    assert "DYLD_LIBRARY_PATH" not in env


def test_an_unfrozen_parent_leaves_the_library_path_alone():
    env = us.child_environment(
        {"LD_LIBRARY_PATH": "/mine", "PATH": "/usr/bin"}, frozen=False, meipass=None
    )
    assert env["LD_LIBRARY_PATH"] == "/mine"
    assert env["PATH"] == "/usr/bin"


def test_self_check_starts_the_new_version_with_the_child_environment(tmp_path, monkeypatch):
    seen = {}

    def fake_run(command, **kwargs):
        seen.update(kwargs["env"])
        return subprocess.CompletedProcess(command, 0, f"{PRODUCT} 1.5.1\n", "")

    monkeypatch.setenv("_PYI_ARCHIVE_FILE", "/old/x")
    monkeypatch.setattr(us.subprocess, "run", fake_run)
    us.self_check(tmp_path / "exe", "1.5.1")
    assert "_PYI_ARCHIVE_FILE" not in seen
    assert seen["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


@POSIX_ONLY
def test_hand_over_uses_the_child_environment(tmp_path):
    target = tmp_path / "staged"
    target.write_text(
        '#!/bin/sh\necho "pyi:${_PYI_ARCHIVE_FILE:-none} reset:$PYINSTALLER_RESET_ENVIRONMENT"\n'
    )
    target.chmod(0o755)
    script = f"from battlemap_mcp import update_staging as us\nus.hand_over({str(target)!r}, [])\n"
    env = {k: v for k, v in os.environ.items() if k != us.HANDOVER_ENV}
    env["_PYI_ARCHIVE_FILE"] = "/old/x"
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        timeout=30,
    )
    assert "pyi:none reset:1" in result.stdout


def test_only_a_start_through_the_registered_executable_confirms(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    launch(exe)
    # The self-check and the bridge install run the staged copy with "1".
    for environ in ({}, {us.HANDOVER_ENV: "1"}):
        us.confirm_started(executable=staged, version="1.5.1", environ=environ)
        assert read_pointer(exe.parent)["state"] == "pending"
    us.confirm_started(executable=staged, version="1.5.1", environ=STARTED)
    assert read_pointer(exe.parent)["state"] == "confirmed"


# Command lines never count or confirm; an unreadable copy is not a failure


def test_peeking_never_changes_the_pointer(tmp_path):
    exe = running_install(tmp_path)
    make_pointer(exe.parent)
    before = read_pointer(exe.parent)
    for _ in range(5):
        assert us.peek_launch(executable=exe, running_version="1.5.0", environ={}).target is None
    assert read_pointer(exe.parent) == before  # three failed doctors cannot roll back


def test_a_command_runs_in_a_staged_version_only_once_confirmed(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    peek = us.peek_launch(executable=exe, running_version="1.5.0", environ={})
    assert (peek.target, peek.reason) == (None, "pending")
    launch(exe)
    us.confirm_started(executable=staged, version="1.5.1", environ=STARTED)
    before = read_pointer(exe.parent)
    assert us.peek_launch(executable=exe, running_version="1.5.0", environ={}).target == staged
    assert read_pointer(exe.parent) == before


def test_an_unreadable_staged_copy_runs_the_registered_one_without_a_failure(tmp_path, monkeypatch):
    exe = running_install(tmp_path)
    make_pointer(exe.parent)
    real = us.sha256_file
    calls = []

    def locked(path):
        calls.append(path)
        raise PermissionError(13, "in use by a scanner")

    monkeypatch.setattr(us, "sha256_file", locked)
    monkeypatch.setattr(us, "UNREADABLE_WAIT", 0)
    decision = launch(exe)
    assert (decision.target, decision.reason) == (None, us.UNREADABLE)
    assert len(calls) == us.UNREADABLE_RETRIES
    pointer = read_pointer(exe.parent)
    assert pointer["state"] == "pending" and pointer["failed"] == []
    monkeypatch.setattr(us, "sha256_file", real)
    assert launch(exe).target is not None  # the next start uses it


def test_a_copy_readable_on_a_retry_starts(tmp_path, monkeypatch):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    real = us.sha256_file
    misses = [1]

    def flaky(path):
        if misses:
            misses.pop()
            raise PermissionError(13, "in use")
        return real(path)

    monkeypatch.setattr(us, "sha256_file", flaky)
    monkeypatch.setattr(us, "UNREADABLE_WAIT", 0)
    assert launch(exe).target == staged


# A folder that cannot be written, or a full disk, is a refusal, never a traceback


@POSIX_ONLY
def test_a_read_only_install_folder_is_refused_in_words(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    archive = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)
    exe.parent.chmod(0o555)
    try:
        if os.access(exe.parent, os.W_OK):
            pytest.skip("running as a user who can write anywhere")
        with fake_host() as host:
            host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
            assert refused(stage, exe, man, host) == "not_writable"
    finally:
        exe.parent.chmod(0o755)
    assert not (exe.parent / "versions").exists()


def test_a_full_disk_while_unpacking_is_refused_in_words(tmp_path, key, monkeypatch):
    import errno

    private, public = key
    exe = running_install(tmp_path)
    archive = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(us.safe_fetch, "extract_archive", full)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
        assert refused(stage, exe, man, host) == "disk_full"
    assert not list((exe.parent / "versions").glob(".staging-*"))
    assert not (exe.parent / "versions" / "1.5.1").exists()


@POSIX_ONLY
def test_a_floor_that_cannot_be_raised_stages_nothing(tmp_path, key, monkeypatch):
    private, public = key
    exe = running_install(tmp_path)
    archive = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): archive}), public)

    def busy(manifest, **_):
        raise sm.NotVerified("floor_busy")

    monkeypatch.setattr(sm, "raise_floor", busy)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", archive)
        assert refused(stage, exe, man, host) == "floor_busy"
    versions = exe.parent / "versions"
    assert not (versions / us.POINTER).exists()
    assert not (versions / "1.5.1").exists()


# Which copy a rollback may land on


def start_and_confirm(exe, staged, version):
    assert launch(exe).target == staged.executable
    us.confirm_started(executable=staged.executable, version=version, environ=STARTED)


def exhaust(exe, version="1.5.0"):
    for _ in range(us.MAX_ATTEMPTS):
        assert launch(exe, version=version).target is not None
    return launch(exe, version=version)


@POSIX_ONLY
def test_a_version_that_never_started_is_not_kept_to_fall_back_to(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        stage(exe, publish_version(host, private, public, "1.5.1", 7), host)
        stage(exe, publish_version(host, private, public, "1.5.2", 8), host)
    assert read_pointer(exe.parent)["last_good"] is None
    # Nor does it become one later, when 1.5.2 has failed.
    decision = exhaust(exe)
    assert (decision.target, decision.reason) == (None, "rolled_back")
    pointer = read_pointer(exe.parent)
    assert pointer["state"] == "failed" and pointer["version"] == "1.5.2"


@POSIX_ONLY
def test_a_confirmed_version_whose_files_changed_is_not_kept_to_fall_back_to(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        first = stage(exe, publish_version(host, private, public, "1.5.1", 7), host)
        start_and_confirm(exe, first, "1.5.1")
        first.executable.write_bytes(b"#!/bin/sh\necho tampered\n")
        stage(exe, publish_version(host, private, public, "1.5.2", 8), host)
    assert read_pointer(exe.parent)["last_good"] is None


@POSIX_ONLY
def test_staging_the_confirmed_version_again_does_not_make_it_its_own_fallback(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        man = publish_version(host, private, public, "1.5.1", 7)
        first = stage(exe, man, host)
        start_and_confirm(exe, first, "1.5.1")
        stage(exe, man, host)
    pointer = read_pointer(exe.parent)
    # Still confirmed: the same build staged again keeps its pointer.
    assert (pointer["version"], pointer["state"], pointer["last_good"]) == (
        "1.5.1",
        "confirmed",
        None,
    )


@POSIX_ONLY
def test_a_fallback_whose_files_changed_is_not_started(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        first = stage(exe, publish_version(host, private, public, "1.5.1", 7), host)
        start_and_confirm(exe, first, "1.5.1")
        stage(exe, publish_version(host, private, public, "1.6.0", 8), host)
    assert read_pointer(exe.parent)["last_good"]["version"] == "1.5.1"
    first.executable.write_bytes(b"#!/bin/sh\necho tampered\n")
    decision = exhaust(exe)
    assert (decision.target, decision.reason) == (None, "rolled_back")
    pointer = read_pointer(exe.parent)
    assert (pointer["version"], pointer["state"]) == ("1.6.0", "failed")


@POSIX_ONLY
def test_a_fallback_no_newer_than_the_running_copy_is_not_started(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        first = stage(exe, publish_version(host, private, public, "1.5.1", 7), host)
        start_and_confirm(exe, first, "1.5.1")
        stage(exe, publish_version(host, private, public, "1.6.0", 8), host)
    decision = exhaust(exe, version="1.5.1")
    assert (decision.target, decision.reason) == (None, "rolled_back")
    assert read_pointer(exe.parent)["state"] == "failed"


@POSIX_ONLY
def test_only_a_version_that_started_is_ever_kept_as_a_fallback(tmp_path, key):
    """A random walk of stages, starts, confirmations and rollbacks: whatever is
    kept as a fallback, or marked confirmed, was confirmed by a real start."""
    import random

    private, public = key
    exe = running_install(tmp_path)
    rng = random.Random(5)
    confirmed: set[str] = set()
    published = {}
    kept = 0
    with fake_host() as host:
        for step in range(60):
            action = rng.choice(["stage", "stage", "start", "start", "confirm", "exhaust"])
            if action == "stage":
                version = f"1.5.{rng.randint(1, 6)}"
                sequence = 100 + step
                man = published.get(version) or publish_version(
                    host, private, public, version, sequence
                )
                published[version] = man
                try:
                    stage(exe, man, host)
                except us.StageError:
                    pass
            elif action == "start":
                launch(exe)
            elif action == "confirm":
                decision = launch(exe)
                if decision.target and decision.reason == "pending":
                    version = decision.target.parents[1].name
                    us.confirm_started(executable=decision.target, version=version, environ=STARTED)
                    confirmed.add(version)
            else:
                for _ in range(us.MAX_ATTEMPTS + 1):
                    launch(exe)
            pointer = us._read_pointer(exe.parent / "versions")
            if pointer is None:
                continue
            if pointer["state"] == "confirmed":
                assert pointer["version"] in confirmed, (step, pointer)
            if pointer["last_good"]:
                assert pointer["last_good"]["version"] in confirmed, (step, pointer)
                kept += 1
    assert len(confirmed) >= 2 and kept >= 3  # the walk did reach the interesting states


# A staged folder is checked again when it is reused


@POSIX_ONLY
def test_a_reused_folder_is_checked_against_its_inventory_again(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    with fake_host() as host:
        man = publish_version(host, private, public, "1.5.1", 7)
        stage(exe, man, host)
        bundle = exe.parent / "versions" / "1.5.1" / PRODUCT
        (bundle / "_internal/lib.so").write_bytes(b"changed afterwards")  # inventory untouched
        before = read_pointer(exe.parent)
        count = len(host.requests)
        assert refused(stage, exe, man, host) == "staged_copy_changed"
        assert len(host.requests) == count
    assert read_pointer(exe.parent) == before


@POSIX_ONLY
def test_a_failed_check_on_a_reused_folder_keeps_it_and_the_pointer(tmp_path, key):
    private, public = key
    exe = running_install(tmp_path)
    versions = exe.parent / "versions"

    def hangs(executable, version):
        raise us.StageError("self_check_failed", "TimeoutExpired")

    with fake_host() as host:
        man = publish_version(host, private, public, "1.5.1", 7)
        stage(exe, man, host)
        pointer_bytes = (versions / us.POINTER).read_bytes()
        files = snapshot_tree(versions / "1.5.1")
        assert refused(stage, exe, man, host, check=hangs) == "self_check_failed"
    assert (versions / us.POINTER).read_bytes() == pointer_bytes
    assert snapshot_tree(versions / "1.5.1") == files


def snapshot_tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# What stage hands the archive unpacker


def windows_zip(extra: dict[str, bytes]) -> bytes:
    files = bundle_files(windows=True)
    files.pop("INVENTORY.json")
    files.update(extra)
    inventory = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    files["INVENTORY.json"] = json.dumps(inventory).encode()
    return zipball(files)


def stage_windows(tmp_path, key, data):
    private, public = key
    exe = running_install(tmp_path, windows=True)
    name = archive_name("1.5.1", "Windows", "AMD64")
    man = verified(*release(private, {name: data}), public)
    with fake_host() as host:
        host.add(f"/v1.5.1/{name}", data)
        reason = refused(
            stage, exe, man, host, system="Windows", machine="AMD64", check=lambda *_: None
        )
    versions = exe.parent / "versions"
    assert not (versions / "1.5.1").exists()
    assert not (versions / us.POINTER).exists()
    assert not list(versions.glob(".staging-*"))
    return reason


def test_a_windows_zip_with_a_device_name_is_refused(tmp_path, key):
    assert stage_windows(tmp_path, key, windows_zip({"_internal/aux.py": b"x"})) == (
        "unsafe_member"
    )


def test_a_windows_zip_with_a_symlink_is_refused(tmp_path, key):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in bundle_files(windows=True).items():
            archive.writestr(f"{PRODUCT}/{name}", data)
        link = zipfile.ZipInfo(f"{PRODUCT}/_internal/link")
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        archive.writestr(link, "lib.pyd")
    assert stage_windows(tmp_path, key, buffer.getvalue()) == "unsafe_member"


@POSIX_ONLY
def test_an_archive_with_too_many_entries_is_refused(tmp_path, key, monkeypatch):
    private, public = key
    exe = running_install(tmp_path)
    data = tarball(bundle_files())
    man = verified(*release(private, {archive_name("1.5.1"): data}), public)
    monkeypatch.setattr(us, "MAX_ENTRIES", 2)
    with fake_host() as host:
        host.add(f"/v1.5.1/{archive_name('1.5.1')}", data)
        assert refused(stage, exe, man, host) == "too_many_entries"
    assert not (exe.parent / "versions" / "1.5.1").exists()


# Smaller refusals


@pytest.mark.parametrize("version", ["1.5", "1.5.1/../x", "v1.5.1", ""])
def test_a_bad_version_asks_the_release_host_nothing(key, version):
    private, public = key
    with fake_host() as host:
        with pytest.raises(sm.NotVerified) as caught:
            us.fetch_release_manifest(
                version, base_url=host.base, source=LOCAL, trusted_keys=(public,), now=NOW
            )
        assert host.requests == []
    assert caught.value.reason == "bad_field:version"


def test_an_archive_over_the_size_cap_is_refused_before_any_request(tmp_path, key, monkeypatch):
    private, public = key
    exe = running_install(tmp_path)
    man = verified(*release(private, {archive_name("1.5.1"): b"x" * 100}), public)
    monkeypatch.setattr(us, "MAX_ARCHIVE_BYTES", 10)
    with fake_host() as host:
        assert refused(stage, exe, man, host) == "too_large"
        assert host.requests == []


def test_a_changed_inventory_is_never_started(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    (staged.parent / "INVENTORY.json").write_text('{"extra": "x"}')
    assert launch(exe) == us.Launch(None, "staged_copy_changed")
    assert read_pointer(exe.parent)["state"] == "failed"


@POSIX_ONLY
def test_a_staged_executable_replaced_by_a_link_is_never_started(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent)
    real = tmp_path / "elsewhere"
    real.write_bytes(staged.read_bytes())  # the very same bytes
    staged.unlink()
    staged.symlink_to(real)
    assert launch(exe) == us.Launch(None, "staged_copy_missing")


def test_a_start_cannot_confirm_a_build_already_set_aside(tmp_path):
    exe = running_install(tmp_path)
    staged = make_pointer(exe.parent, state="failed", failure="rolled_back")
    pointer_file = exe.parent / "versions" / us.POINTER
    before = pointer_file.read_bytes()
    us.confirm_started(executable=staged, version="1.5.1", environ=STARTED)
    assert pointer_file.read_bytes() == before


# Windows: the bootloader's DLL directory


def test_a_frozen_windows_start_resets_the_dll_directory(monkeypatch):
    import ctypes

    calls = []

    class Kernel:
        def SetDllDirectoryW(self, value):  # noqa: N802 - the Win32 name
            calls.append(value)

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"kernel32": Kernel()}), raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with monkeypatch.context() as patch:
        patch.setattr(us.sys, "platform", "win32")
        us._reset_dll_directory()
    assert calls == [None]
    monkeypatch.setattr(sys, "frozen", False)
    with monkeypatch.context() as patch:
        patch.setattr(us.sys, "platform", "win32")
        us._reset_dll_directory()
    assert calls == [None]  # not frozen: left alone
