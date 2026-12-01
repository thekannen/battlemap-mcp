"""The user unpacked the companion into a folder and registered its executable,
by absolute path, with each client. That path must keep working, and other
chats are running from that folder, so nothing in it is replaced. Instead:

Only frozen downloads are staged (`updates.install_channel` decides); pip,
pipx, uv, uvx, the .deb, the Claude Code plugin and the Claude Desktop
extension update through their own tools (`advice()`).
Nothing here runs automatically.
"""

from __future__ import annotations

import atexit
import contextlib
import errno
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__, installer, safe_fetch, signed_manifest, updates
from .safe_fetch import FetchError
from .signed_manifest import (
    PRODUCT,
    VERSION_PATTERN,
    Manifest,
    NotVerified,
    atomic_write,
    parse_version,
    sha256_file,
)

RELEASE_BASE_URL = f"{updates.PROJECT_URL}/releases/download"
MANIFEST_NAME = "release-manifest.json"
SIGNATURE_NAME = f"{MANIFEST_NAME}.sig"
VERSIONS = "versions"
POINTER = "current.json"
LOCK = ".stage.lock"
INVENTORY = "INVENTORY.json"
HANDOVER_ENV = "BATTLEMAP_MCP_HANDED_OVER"
# HANDOVER_ENV's value in a staged version started by the registered one. Its
# self-check and its bridge install run with "1", so they never confirm a start.
HANDOVER_START = "start"
HANDOVER_CHECK = "1"
CREATE_SUSPENDED = 0x00000004
MAX_ATTEMPTS = 3
MAX_ARCHIVE_BYTES = 600 * 1024 * 1024
MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024
MAX_ENTRIES = 20_000
SELF_CHECK_TIMEOUT = 60.0
_STATES = ("pending", "confirmed", "failed")


class StageError(Exception):
    """A stage that did not happen. `reason` is for logs and the user."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Cleanup:
    """Old staged versions a stage removed, and those it had to leave."""

    removed: tuple[str, ...] = ()
    freed_bytes: int = 0
    in_use: tuple[str, ...] = ()
    not_removed: tuple[str, ...] = ()

    @property
    def left(self) -> tuple[str, ...]:
        """Every old version still on disk: in use, or failed to go."""
        return (*self.in_use, *self.not_removed)

    @property
    def freed_mb(self) -> float:
        return round(self.freed_bytes / 1_000_000, 1)


@dataclass(frozen=True)
class Staged:
    version: str
    executable: Path
    reused: bool = False
    cleanup: Cleanup = Cleanup()


@dataclass(frozen=True)
class Launch:
    """Whether to hand over: `target` is the staged executable, or None for this one."""

    target: Path | None
    reason: str


# Install types


def stageable(channel: str, *, frozen: bool | None = None) -> bool:
    """Only a frozen companion the user unpacked is staged here.

    Every other channel (`updates.install_channel`) has its own updater:
    pip, pipx, uv, uvx, apt for the .deb, Claude Code and Claude Desktop.
    """
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    return channel == "download" and frozen


def advice(
    channel: str, version: str, *, installed: str = __version__, frozen: bool | None = None
) -> str:
    """What to tell a user whose install is not staged: the update notice's own words."""
    if channel == "download" and not stageable(channel, frozen=frozen):
        return "This companion runs from a source checkout: pull the new version with git."
    found = updates.notice(installed, version, channel)
    return found["message"] if found else f"See {updates.RELEASES_URL}."


def archive_name(
    version: str, *, system: str | None = None, machine: str | None = None
) -> str | None:
    """This computer's companion archive, named as the release build names it."""
    link = updates.downloads(version, system, machine).get("companion")
    return link.rsplit("/", 1)[-1] if link else None


def is_staged_copy(executable: Path) -> bool:
    parts = executable.parts
    return (
        len(parts) >= 4
        and parts[-2] == PRODUCT
        and bool(VERSION_PATTERN.fullmatch(parts[-3]))
        and parts[-4] == VERSIONS
    )


def install_root(executable: Path | None = None) -> Path:
    """The folder the user unpacked: the executable's, or above a staged copy."""
    executable = Path(executable or sys.executable)
    return executable.parents[3] if is_staged_copy(executable) else executable.parent


# The release manifest


def fetch_release_manifest(
    version: str,
    *,
    base_url: str = RELEASE_BASE_URL,
    source: safe_fetch.Source = safe_fetch.DEFAULT_SOURCE,
    trusted_keys: Iterable[str] | None = None,
    now: datetime | None = None,
) -> Manifest:
    if not signed_manifest.keys_available(trusted_keys):
        raise NotVerified("no_production_key")
    if parse_version(version) is None:
        raise NotVerified("bad_field:version")
    manifest, _, _ = safe_fetch.fetch_signed_manifest(
        f"{base_url}/v{version}",
        MANIFEST_NAME,
        kind="release",
        source=source,
        trusted_keys=trusted_keys,
        now=now,
    )
    if manifest.version != version:
        # An old, validly signed manifest served under a new tag.
        raise NotVerified("version_mismatch", manifest.version)
    return manifest


# Staging


def _clean_staging(versions: Path) -> None:
    """Remove unfinished stages and removals. Only the holder of the stage lock
    calls this, and only it stages or removes, so every one left crashed."""
    for pattern in (".staging-*", f"{REMOVING}*"):
        for stale in versions.glob(pattern):
            if not stale.is_symlink():
                shutil.rmtree(stale, ignore_errors=True)


# Old versions. A stage keeps the pointer's target, last_good, the version it
# is staging and every build listed in `failed`; a failed build leaves the
# list once a newer version has started (_still_failed), and its folder goes
# at the stage after that. Each step is one rename or one atomic write, so a
# crash leaves the pointer and every kept folder as they were.

REMOVING = ".removing-"
IN_USE = ".running-"
_in_use_held = ExitStack()
# Released at exit, while imports still work: left to the garbage collector,
# the unlock ran during interpreter teardown and printed an ImportError
# (fcntl, or msvcrt in a frozen Windows build) after every command.
atexit.register(_in_use_held.close)


def hold_in_use(executable: Path | None = None) -> None:
    """Mark this process's staged version folder as in use, until it exits.

    A lock file held by the running process, released by the OS when it
    ends, crash included, so cleanup never moves a folder a chat still runs
    from (on macOS and Linux a running program's files can be removed under
    it). Does nothing outside a staged copy; never raises.
    """
    executable = Path(executable or sys.executable)
    if not is_staged_copy(executable):
        return
    for _ in range(3):
        marker = executable.parents[1] / f"{IN_USE}{os.getpid()}-{secrets.token_hex(4)}"
        try:
            # A cleaner may hold it for a moment while judging it; wait for that.
            _in_use_held.enter_context(signed_manifest.exclusive_lock(marker, wait=1.0))
        except (OSError, TimeoutError):
            return  # a read-only folder: the executable checks below still apply
        if marker.is_file():
            return  # held, and named: a cleaner deletes a marker only while holding it
        # A cleaner deleted it between its creation and our lock: hold a new one.


def _release_in_use() -> None:
    """For tests: what this process's exit does."""
    _in_use_held.close()


def _held(folder: Path) -> bool:
    """Whether a running process holds an in-use marker in `folder`.

    A marker nobody holds belonged to a process that has ended, and its
    random name is never used again, so it is deleted: one per running
    process is all that ever remains.
    """
    held = False
    for marker in folder.glob(f"{IN_USE}*"):
        if marker.is_symlink() or not marker.is_file():
            continue
        try:
            with signed_manifest.exclusive_lock(marker, wait=0):
                if os.name != "nt":
                    # Deleted while held, so a process that opened it meanwhile
                    # finds it gone once it gets the lock, and makes another.
                    with contextlib.suppress(OSError):
                        marker.unlink(missing_ok=True)
        except (OSError, TimeoutError):
            held = True
            continue
        if os.name == "nt":
            # Windows cannot delete a file it holds open; if it was opened again
            # meanwhile, the next stage tries again.
            with contextlib.suppress(OSError):
                marker.unlink()
    return held


def _running_from(executable: Path) -> list[Path]:
    """The folders this process runs from: its executable and the bootloader's.

    Checked as well as the markers, because a marker cannot be written in a
    read-only folder and this process must never remove its own files.
    """
    found = {executable, Path(sys.executable)}
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str):
        found.add(Path(meipass))
    resolved = []
    for path in found:
        try:
            resolved.append(path.resolve())
        except OSError:
            continue
    return resolved


def _tree_size(folder: Path) -> int:
    total = 0
    for parent, _, files in os.walk(folder):  # never follows a link
        for name in files:
            try:
                total += os.lstat(os.path.join(parent, name)).st_size
            except OSError:
                pass
    return total


def _set_aside_folder(source: Path, target: Path) -> None:
    """One rename takes a version out of `versions/<version>` (patched in tests).

    On Windows it fails while any file in the folder is open."""
    os.rename(source, target)


def _still_failed(
    failed: Iterable[Mapping[str, Any]], last_good: Mapping[str, Any] | None
) -> list[Mapping[str, Any]]:
    """`failed`, without builds no newer than a version that has since started.

    Such a build can never be staged again (not newer, and the rollback
    floor refuses its manifest), so its entry has done its job.
    """
    confirmed = parse_version(last_good["version"]) if last_good else None
    return [
        f
        for f in failed
        if confirmed is None or (parse_version(f["version"]) or (0, 0, 0)) > confirmed
    ][-MAX_FAILED:]


def _remove_old_versions(
    versions: Path, pointer: Mapping[str, Any] | None, staging: str, running: list[Path]
) -> Cleanup:
    """Remove version folders nothing names. Called only with the stage lock held."""
    if pointer is None and (versions / POINTER).exists():
        return Cleanup()  # unreadable: what it names cannot be known, so keep all
    keep = {staging}
    if pointer is not None:
        keep.add(pointer["version"])
        keep.update(f["version"] for f in pointer["failed"])
        if pointer["last_good"]:
            keep.add(pointer["last_good"]["version"])
    try:
        root = versions.resolve()
        entries = sorted(os.scandir(versions), key=lambda e: e.name)
    except OSError:
        return Cleanup()
    removed, in_use, not_removed, freed = [], [], [], 0
    for entry in entries:
        if (
            not VERSION_PATTERN.fullmatch(entry.name)
            or installer._is_link(Path(entry.path))
            or not entry.is_dir(follow_symlinks=False)
        ):
            continue
        folder = root / entry.name
        held = _held(folder)  # also deletes markers of ended processes, kept folders too
        if entry.name in keep:
            continue
        if held or any(path.is_relative_to(folder) for path in running):
            in_use.append(entry.name)
            continue
        gone = versions / f"{REMOVING}{secrets.token_hex(8)}"
        try:
            _set_aside_folder(folder, gone)
        except OSError:
            not_removed.append(entry.name)
            continue
        size = _tree_size(gone)
        try:
            shutil.rmtree(gone)
        except OSError:
            not_removed.append(entry.name)  # the next stage finishes it
            continue
        removed.append(entry.name)
        freed += size
    return Cleanup(tuple(removed), freed, tuple(in_use), tuple(not_removed))


def _inventory(bundle: Path) -> dict[str, tuple[int | None, str]]:
    try:
        value = json.loads((bundle / INVENTORY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise StageError("bad_inventory") from None
    if not isinstance(value, dict) or not all(
        isinstance(k, str)
        and safe_fetch.safe_member_name(k, windows_names=os.name == "nt")
        and isinstance(v, str)
        and re.fullmatch(r"[0-9a-f]{64}", v)
        for k, v in value.items()
    ):
        raise StageError("bad_inventory")
    expected: dict[str, tuple[int | None, str]] = {k: (None, v) for k, v in value.items()}
    # The inventory is covered by the archive's signed hash; it lists everything else.
    expected[INVENTORY] = (None, sha256_file(bundle / INVENTORY))
    return expected


def _verify_bundle(bundle: Path, executable_name: str) -> Path:
    try:
        safe_fetch.verify_tree(bundle, _inventory(bundle))
    except FetchError as error:
        raise StageError(error.reason, error.detail) from None
    executable = bundle / executable_name
    if not executable.is_file() or executable.is_symlink():
        raise StageError("missing_file", executable_name)
    return executable


def child_environment(
    environ: Mapping[str, str] | None = None,
    *,
    frozen: bool | None = None,
    meipass: str | None = None,
    system: str | None = None,
) -> dict[str, str]:
    """The environment a staged version starts with, from PyInstaller 6.16's docs."""
    env = dict(os.environ if environ is None else environ)
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    meipass = getattr(sys, "_MEIPASS", None) if meipass is None and frozen else meipass
    for name in [k for k in env if k.startswith("_PYI_") or k == "_MEIPASS2"]:
        del env[name]
    system = system or sys.platform
    if frozen:
        # Only the Linux and AIX bootloaders rewrite these (and save _ORIG);
        # measured on macOS, the user's LD_LIBRARY_PATH arrives untouched.
        rewritten = {"linux": ("LD_LIBRARY_PATH",), "aix": ("LIBPATH",)}
        for name in next((v for k, v in rewritten.items() if system.startswith(k)), ()):
            original = env.pop(f"{name}_ORIG", None)
            if original is not None:
                env[name] = original
            else:
                env.pop(name, None)
        if meipass:
            inside = Path(meipass)
            for name in ("PATH", "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
                if name not in env:
                    continue
                kept = [
                    entry
                    for entry in env[name].split(os.pathsep)
                    if entry and not Path(entry).is_relative_to(inside)
                ]
                if kept:
                    env[name] = os.pathsep.join(kept)
                else:
                    del env[name]
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env[HANDOVER_ENV] = HANDOVER_CHECK
    return env


def _reset_dll_directory() -> None:
    """Windows: the bootloader's SetDllDirectoryW also applies to children; undo it."""
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)


def self_check(executable: Path, version: str) -> None:
    """Run the staged executable once; it must start and name the expected version."""
    environment = child_environment()
    _reset_dll_directory()
    try:
        result = subprocess.run(
            [str(executable), "--version"],
            capture_output=True,
            text=True,
            timeout=SELF_CHECK_TIMEOUT,
            env=environment,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise StageError("self_check_failed", type(error).__name__) from None
    first = (result.stdout or "").splitlines()[:1]
    if result.returncode != 0 or first != [f"{PRODUCT} {version}"]:
        raise StageError("self_check_failed", f"exit {result.returncode}")


def stage(
    manifest: Manifest,
    *,
    executable: Path | None = None,
    running_version: str = __version__,
    channel: str | None = None,
    frozen: bool | None = None,
    system: str | None = None,
    machine: str | None = None,
    base_url: str = RELEASE_BASE_URL,
    source: safe_fetch.Source = safe_fetch.DEFAULT_SOURCE,
    check: Callable[[Path, str], None] = self_check,
    now: datetime | None = None,
) -> Staged:
    """Download, verify and unpack `manifest`'s archive beside the running install.

    `manifest` must come from fetch_release_manifest. Raises StageError with a
    reason; on any failure nothing is pointed at and no partial copy remains.
    """
    executable = Path(executable or sys.executable)
    channel = channel or updates.install_channel(str(executable))
    if not stageable(channel, frozen=frozen):
        detail = advice(channel, manifest.version, installed=running_version, frozen=frozen)
        raise StageError(f"not_stageable:{channel}", detail)
    if manifest.kind != "release":
        raise StageError("wrong_kind")
    running = parse_version(running_version)
    if running is None or manifest.version_tuple <= running:
        raise StageError("not_newer", f"{manifest.version} is not newer than {running_version}")
    name = archive_name(manifest.version, system=system, machine=machine)
    if name is None:
        raise StageError("unsupported_platform")
    entry = manifest.file(name)
    if entry is None:
        raise StageError("no_archive_for_platform", name)
    if entry.size > MAX_ARCHIVE_BYTES:
        raise StageError("too_large", name)
    windows = name.endswith(".zip")
    root = install_root(executable)
    versions = root / VERSIONS
    try:
        versions.mkdir(exist_ok=True)
        with ExitStack() as held:
            try:
                held.enter_context(signed_manifest.exclusive_lock(versions / LOCK, wait=0))
            except TimeoutError:
                raise StageError("busy", "another companion is staging an update") from None
            _clean_staging(versions)
            target = versions / manifest.version
            bundle_exe = target / PRODUCT / executable.name
            existing = _read_pointer(versions)
            cleanup = _remove_old_versions(
                versions, existing, manifest.version, _running_from(executable)
            )
            reused = target.is_dir() and _reusable(target / PRODUCT, existing, manifest.version)
            if reused:
                # Staged before (perhaps by another chat), from this same signed
                # archive: check it again and fetch nothing.
                try:
                    _verify_bundle(target / PRODUCT, executable.name)
                except StageError as error:
                    # Nothing was downloaded: say what did happen. It stays as it is.
                    raise StageError("staged_copy_changed", error.reason) from None
            else:
                # Absent, or not provably from the signed archive: start again.
                shutil.rmtree(target, ignore_errors=True)
                _download_and_unpack(
                    manifest, entry, versions, target, windows, base_url, source, executable.name
                )
            record = _record(target / PRODUCT, executable.name, manifest.version)
            digest = record["sha256"]
            if existing and any(_same_build(record, failed) for failed in existing["failed"]):
                raise StageError("previously_failed", manifest.version)
            try:
                if windows and digest != sha256_file(executable):
                    # The pinned launcher carries one Microsoft clearance across
                    # releases; a new one needs its own scan and submission first.
                    raise StageError("launcher_changed")
                check(bundle_exe, manifest.version)
            except StageError:
                if not reused:
                    shutil.rmtree(target, ignore_errors=True)
                raise
            if reused and existing and existing["state"] != "failed":
                if _same_build(record, existing):
                    # Already what the next start runs (the tool stages again to
                    # install the mod): keep its counted starts and a chat's
                    # confirmation, which a new pointer would throw away.
                    return Staged(manifest.version, bundle_exe, reused, cleanup)
            pointer = {
                "schema": 1,
                **record,
                "state": "pending",
                "attempts": 0,
                "previous": running_version,
                "staged": (now or datetime.now(UTC)).isoformat(),
                "sequence": manifest.sequence,
            }
            pointer["last_good"] = good = _last_good(
                versions, existing, executable.name, manifest.version
            )
            pointer["failed"] = _still_failed(existing["failed"] if existing else [], good)
            # The floor first: once the pointer is written the update is staged,
            # so nothing after it may fail.
            try:
                signed_manifest.raise_floor(manifest)
            except NotVerified as error:
                if not reused:
                    shutil.rmtree(target, ignore_errors=True)
                raise StageError(error.reason, error.detail) from None
            atomic_write(versions / POINTER, signed_manifest.canonical_bytes(pointer))
            return Staged(manifest.version, bundle_exe, reused, cleanup)
    except OSError as error:
        # The install folder cannot be written, or the disk is full: say so,
        # never a traceback. Anything half-written was in .staging-*.
        raise StageError(_io_reason(error), type(error).__name__) from None


def _io_reason(error: OSError) -> str:
    if error.errno == errno.ENOSPC:
        return "disk_full"
    if error.errno in (errno.EACCES, errno.EPERM, errno.EROFS) or isinstance(
        error, PermissionError
    ):
        return "not_writable"
    return "io_error"


def _download_and_unpack(
    manifest: Manifest,
    entry: signed_manifest.FileEntry,
    versions: Path,
    target: Path,
    windows: bool,
    base_url: str,
    source: safe_fetch.Source,
    executable_name: str,
) -> None:
    staging = versions / f".staging-{secrets.token_hex(8)}"
    staging.mkdir()
    try:
        archive = staging / entry.name
        unpacked = staging / "unpacked"
        try:
            safe_fetch.fetch_file(
                f"{base_url}/v{manifest.version}/{entry.name}",
                archive,
                size=entry.size,
                sha256=entry.sha256,
                source=source,
            )
            with archive.open("rb") as stream:
                magic = stream.read(4)
            if magic.startswith(b"PK\x03\x04") != windows:
                raise StageError("wrong_format")
            safe_fetch.extract_archive(
                archive,
                unpacked,
                max_entries=MAX_ENTRIES,
                max_bytes=MAX_UNPACKED_BYTES,
                # The macOS bundle links into Python.framework; Windows zips have none.
                allow_symlinks=not windows,
                # Device names (aux.py) only matter where the bundle is unpacked on Windows.
                windows_names=windows or os.name == "nt",
            )
        except FetchError as error:
            raise StageError(error.reason, error.detail) from None
        archive.unlink()
        if [p.name for p in unpacked.iterdir()] != [PRODUCT] or not (unpacked / PRODUCT).is_dir():
            raise StageError("wrong_product")
        _verify_bundle(unpacked / PRODUCT, executable_name)
        # The one step that makes this version exist, complete or not at all.
        os.replace(unpacked, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# Starting the right version


_RECORD_FIELDS = ("version", "sha256", "inventory_sha256", "payload_sha256")
MAX_FAILED = 8


def _record(bundle: Path, executable_name: str, version: str) -> dict[str, Any]:
    """What a start checks: the executable, the inventory and, on Windows, the .pkg."""
    executable = bundle / executable_name
    payload = executable.with_suffix(".pkg")
    return {
        "version": version,
        "sha256": sha256_file(executable),
        "inventory_sha256": sha256_file(bundle / INVENTORY),
        "payload_sha256": sha256_file(payload) if payload.is_file() else None,
    }


def _valid_record(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("version"), str)
        and bool(VERSION_PATTERN.fullmatch(value["version"]))
        and all(isinstance(value.get(k), str) for k in ("sha256", "inventory_sha256"))
        and (value.get("payload_sha256") is None or isinstance(value["payload_sha256"], str))
    )


def _same_build(first: Mapping[str, Any], second: Mapping[str, Any]) -> bool:
    return all(first.get(k) == second.get(k) for k in _RECORD_FIELDS)


def _reusable(bundle: Path, pointer: Mapping[str, Any] | None, version: str) -> bool:
    """A folder is reused only if a record made from the archive vouches for it."""
    if pointer is None:
        return False
    records = [pointer, *([pointer["last_good"]] if pointer["last_good"] else [])]
    try:
        inventory = sha256_file(bundle / INVENTORY)
    except OSError:
        return False
    return any(r["version"] == version and r["inventory_sha256"] == inventory for r in records)


def _check_record(versions: Path, record: Mapping[str, Any], executable_name: str) -> str | None:
    """Why this staged copy must not start, or None. See the spec for what it proves."""
    bundle = versions / record["version"] / PRODUCT
    executable = bundle / executable_name
    try:
        if not executable.is_file() or executable.is_symlink():
            return "staged_copy_missing"
        if sha256_file(executable) != record["sha256"]:
            return "staged_copy_changed"
        if sha256_file(bundle / INVENTORY) != record["inventory_sha256"]:
            return "staged_copy_changed"
        payload = record["payload_sha256"]
        if payload is not None and sha256_file(executable.with_suffix(".pkg")) != payload:
            return "staged_copy_changed"
    except FileNotFoundError:
        return "staged_copy_missing"
    except OSError:
        # Present but unreadable for now: antivirus scanning it, say.
        return UNREADABLE
    return None


UNREADABLE = "staged_copy_unreadable"
UNREADABLE_RETRIES = 3
UNREADABLE_WAIT = 0.2


def _settled_check(versions: Path, record: Mapping[str, Any], executable_name: str) -> str | None:
    """_check_record, retried briefly while the copy is only unreadable."""
    for attempt in range(UNREADABLE_RETRIES):
        problem = _check_record(versions, record, executable_name)
        if problem != UNREADABLE:
            return problem
        if attempt + 1 < UNREADABLE_RETRIES:
            time.sleep(UNREADABLE_WAIT)
    return UNREADABLE


def _last_good(
    versions: Path, pointer: Mapping[str, Any] | None, executable_name: str, new_version: str
) -> dict[str, Any] | None:
    """The version to fall back to if the one being staged never starts."""
    if pointer is None:
        return None
    if (
        pointer["state"] == "confirmed"
        and pointer["version"] != new_version
        and _check_record(versions, pointer, executable_name) is None
    ):
        return {k: pointer[k] for k in _RECORD_FIELDS}
    return pointer["last_good"]


def _read_pointer(versions: Path) -> dict[str, Any] | None:
    try:
        value = json.loads((versions / POINTER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not _valid_record(value)
        or value.get("schema") != 1
        or value.get("state") not in _STATES
        or not isinstance(value.get("attempts"), int)
        or isinstance(value.get("attempts"), bool)
        or not (value.get("last_good") is None or _valid_record(value["last_good"]))
        or not isinstance(value.get("failed"), list)
        or not all(_valid_record(f) for f in value["failed"])
    ):
        return None
    return value


def _write_pointer(versions: Path, pointer: Mapping[str, Any]) -> None:
    try:
        atomic_write(versions / POINTER, signed_manifest.canonical_bytes(dict(pointer)))
    except OSError:
        pass  # a read-only folder: the decision for this start still stands


def _update_pointer(
    versions: Path, expected: Mapping[str, Any], changes: Mapping[str, Any]
) -> None:
    """Write `changes` over the pointer, only if it is still the one decided on.

    A stage may finish between a start's read and its write, and would be
    overwritten by the old pointer. Under the stage lock, re-read it; skip the
    write when a stage holds the lock or the pointer is no longer the same.
    """
    try:
        with signed_manifest.exclusive_lock(versions / LOCK, wait=0.5):
            current = _read_pointer(versions)
            same = ("state", "attempts", *_RECORD_FIELDS)
            if current and all(current.get(k) == expected.get(k) for k in same):
                _write_pointer(versions, {**current, **changes})
    except (TimeoutError, OSError):
        pass  # the launch decision already made stands


def resolve_launch(
    *,
    executable: Path | None = None,
    running_version: str = __version__,
    environ: Mapping[str, str] | None = None,
) -> Launch:
    """Whether this start should hand over to a staged version. Never raises.

    A staged version that is missing, changed, or never confirms a start is
    recorded as failed, and the last version that did start takes its place;
    without one, the registered copy runs.
    """
    environ = os.environ if environ is None else environ
    executable = Path(executable or sys.executable)
    if environ.get(HANDOVER_ENV):
        return Launch(None, "handed_over")
    if is_staged_copy(executable):
        return Launch(None, "staged_copy")
    versions = install_root(executable) / VERSIONS
    pointer = _read_pointer(versions)
    if pointer is None:
        return Launch(None, "no_pointer")
    running = parse_version(running_version)
    if running is None:
        return Launch(None, "not_newer")

    def newer(record: Mapping[str, Any]) -> bool:
        version = parse_version(record["version"])
        return version is not None and version > running

    def target(record: Mapping[str, Any]) -> Path:
        return versions / record["version"] / PRODUCT / executable.name

    def fall_back(reason: str) -> Launch:
        failed = [*pointer["failed"], {k: pointer[k] for k in _RECORD_FIELDS}][-MAX_FAILED:]
        good = pointer["last_good"]
        if good and newer(good) and _check_record(versions, good, executable.name) is None:
            _update_pointer(
                versions,
                pointer,
                {
                    **good,
                    "state": "confirmed",
                    "attempts": 0,
                    "failed": failed,
                    "failure": reason,
                    "last_good": None,
                },
            )
            return Launch(target(good), reason)
        _update_pointer(versions, pointer, {"state": "failed", "failed": failed, "failure": reason})
        return Launch(None, reason)

    if not newer(pointer):
        return Launch(None, "not_newer")
    if pointer["state"] == "failed":
        # Already set aside, and a newer last_good, if any, already took its place.
        return Launch(None, "failed")
    problem = _settled_check(versions, pointer, executable.name)
    if problem == UNREADABLE:
        # Not a failure of the build: run the registered copy this once.
        return Launch(None, UNREADABLE)
    if problem:
        return fall_back(problem)
    if pointer["state"] == "pending":
        if pointer["attempts"] >= MAX_ATTEMPTS:
            return fall_back("rolled_back")
        _update_pointer(versions, pointer, {"attempts": pointer["attempts"] + 1})
        return Launch(target(pointer), "pending")
    return Launch(target(pointer), "confirmed")


def peek_launch(
    *,
    executable: Path | None = None,
    running_version: str = __version__,
    environ: Mapping[str, str] | None = None,
) -> Launch:
    """For a command line: the staged copy only once a chat confirmed it. Never writes.

    Only the MCP server start counts attempts and confirms (resolve_launch):
    a command line says nothing about whether the server starts. So a
    command runs in a confirmed staged version, which chats are already
    using, and otherwise in the registered copy (reason "pending").
    """
    environ = os.environ if environ is None else environ
    executable = Path(executable or sys.executable)
    if environ.get(HANDOVER_ENV) or is_staged_copy(executable):
        return Launch(None, "staged_copy")
    versions = install_root(executable) / VERSIONS
    pointer = _read_pointer(versions)
    if pointer is None:
        return Launch(None, "no_pointer")
    staged, running = parse_version(pointer["version"]), parse_version(running_version)
    if staged is None or running is None or staged <= running:
        return Launch(None, "not_newer")
    if pointer["state"] != "confirmed":
        return Launch(None, pointer["state"])
    if _check_record(versions, pointer, executable.name) is not None:
        return Launch(None, "not_checked")
    return Launch(versions / pointer["version"] / PRODUCT / executable.name, "confirmed")


def registered_executable(executable: Path | None = None) -> Path:
    """The executable clients are registered with, even when a staged copy runs."""
    executable = Path(executable or sys.executable)
    if is_staged_copy(executable):
        return install_root(executable) / executable.name
    return executable


def confirm_started(
    *,
    executable: Path | None = None,
    version: str = __version__,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Called by a staged version once it has started properly; ends rollback.

    Only a start through the registered executable counts (hand_over): the
    self-check and the bridge install also run the staged copy, and their
    success says nothing about the start a user's client makes.
    """
    environ = os.environ if environ is None else environ
    if environ.get(HANDOVER_ENV) != HANDOVER_START:
        return
    versions = install_root(Path(executable or sys.executable)) / VERSIONS
    pointer = _read_pointer(versions)
    if pointer and pointer["version"] == version and pointer["state"] == "pending":
        _update_pointer(versions, pointer, {"state": "confirmed", "attempts": 0})


def _standard_handles() -> dict[str, int]:
    """This process's standard descriptors that exist, to give a child directly.

    Passed explicitly, a Windows child gets duplicates of the very pipe
    handles the client gave this process, so it reads and writes the client
    itself: nothing here relays, buffers or can deadlock between them.
    """
    found = {}
    for name, fd in (("stdin", 0), ("stdout", 1), ("stderr", 2)):
        try:
            os.fstat(fd)
        except OSError:
            continue
        found[name] = fd
    return found


def hand_over(target: Path | str, arguments: list[str]) -> int:
    """Run the staged executable in place of this one, with the same arguments.

    On macOS and Linux this process becomes it (exec), so the client keeps the
    same process and pipes. Windows has no exec: it runs as a child holding
    this process's standard handles, and its exit code is returned. The child
    must not outlive the client. This process keeps watching the client
    (lifecycle.start) and exits when it goes, and the child is in a
    kill-on-close Job Object, so it ends with this process; its own watchdog,
    which sees this process as its parent, is a third line.
    """
    environment = {**child_environment(), HANDOVER_ENV: HANDOVER_START}
    _reset_dll_directory()
    command = [str(target), *arguments]
    if os.name != "nt":
        os.execve(command[0], command, environment)
    from . import lifecycle

    lifecycle.start()
    handles = _standard_handles()
    # Suspended until it is in the job: a parent killed in between would
    # otherwise leave a running child outside it.
    child = subprocess.Popen(
        command,
        env=environment,
        stdin=handles.get("stdin"),
        stdout=handles.get("stdout"),
        stderr=handles.get("stderr"),
        creationflags=CREATE_SUSPENDED,
    )
    # Popen's process handle, which only exists on Windows.
    handle = int(getattr(child, "_handle"))  # noqa: B009
    try:
        lifecycle.contain_child(handle)
    except OSError:
        pass  # the watchdogs still end it
    try:
        lifecycle.resume_process(handle)
    except OSError:
        child.kill()  # never leave it suspended; the registered copy runs instead
        raise
    return child.wait()


def set_aside(version: str, executable: Path | None = None) -> bool:
    """Whether a build of `version` already failed here, so staging it is refused."""
    pointer = _read_pointer(install_root(Path(executable or sys.executable)) / VERSIONS)
    return pointer is not None and any(f["version"] == version for f in pointer["failed"])


def pointer_status(executable: Path | None = None) -> dict[str, Any] | None:
    """The pointer as the update notice reports it, or None."""
    pointer = _read_pointer(install_root(Path(executable or sys.executable)) / VERSIONS)
    if pointer is None:
        return None
    status = {k: pointer[k] for k in ("version", "state", "attempts", "previous")}
    if pointer["last_good"]:
        status["last_good"] = pointer["last_good"]["version"]
    if isinstance(pointer.get("failure"), str):
        status["failure"] = pointer["failure"]
        if pointer["failed"]:
            # After a fall-back to last_good, `version` is the one now running.
            status["set_aside"] = pointer["failed"][-1]["version"]
    return status
