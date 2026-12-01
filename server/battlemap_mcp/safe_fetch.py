"""Download release files from the built-in host, and unpack archives safely.

Two jobs that the signed-update code needs and that are easy to get subtly
wrong, kept in one place:

No URL here ever comes from a tool argument; callers build them from
constants.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import posixpath
import re
import shutil
import socket
import stat
import tarfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from . import signed_manifest
from .signed_manifest import sha256_file

ALLOWED_HOSTS = frozenset(
    {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
)
MAX_REDIRECTS = 5
TIMEOUT = 30.0  # per socket operation
# One overall limit per download, however slowly the other end sends.
MANIFEST_DEADLINE = 60.0
ARCHIVE_DEADLINE = 15 * 60.0
CHUNK = 1 << 16
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# Characters Windows refuses in a name, and control characters anywhere.
_BAD_CHARACTERS = re.compile(r'[\x00-\x1f\x7f\\:<>"|?*]')


class FetchError(Exception):
    """A download or unpack that must not be used. `reason` is for logs."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Source:
    """Where downloads may come from. Only tests pass anything but the default."""

    allowed_hosts: frozenset[str] = ALLOWED_HOSTS
    # Plain HTTP to 127.0.0.1 / localhost, for tests against a local server.
    insecure_localhost: bool = False


DEFAULT_SOURCE = Source()


def check_url(url: str, source: Source) -> None:
    """Refuse any URL that is not HTTPS (or test-only local HTTP) to an allowed host."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise FetchError("url_not_allowed", "unparsable") from None
    host = (parts.hostname or "").lower()
    local_http = source.insecure_localhost and parts.scheme == "http" and host in _LOCAL_HOSTS
    if (
        parts.username is not None
        or parts.password is not None
        or host not in source.allowed_hosts
        or not (parts.scheme == "https" and port in (None, 443) or local_http)
    ):
        raise FetchError("url_not_allowed", f"{parts.scheme}://{host}")


class _Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def __init__(self, source: Source) -> None:
        super().__init__()
        self.source = source

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.source)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Deadline:
    """An overall time limit: at expiry, every connection opened under it is shut.

    A per-read timeout does not bound a download: a buffered read waits for
    a whole chunk, and headers are read line by line, so one byte every few
    seconds keeps it alive for hours. Shutting the socket ends any read.
    """

    def __init__(self, seconds: float) -> None:
        self._lock = threading.Lock()
        self._sockets: list[socket.socket] = []
        self.expired = False
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True

    def __enter__(self) -> _Deadline:
        self._timer.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._timer.cancel()

    def watch(self, sock: socket.socket) -> socket.socket:
        with self._lock:
            self._sockets.append(sock)
            expired = self.expired
        if expired:
            _shut(sock)
        return sock

    def _expire(self) -> None:
        with self._lock:
            self.expired = True
            sockets = list(self._sockets)
        for sock in sockets:
            _shut(sock)


def _shut(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _watched(
    base: type[http.client.HTTPConnection], deadline: _Deadline
) -> type[http.client.HTTPConnection]:
    """`base` (an HTTP(S) connection class) whose raw sockets `deadline` can shut."""

    class Watched(base):  # type: ignore[valid-type, misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            create = self._create_connection  # type: ignore[has-type]
            self._create_connection = lambda *a, **k: deadline.watch(create(*a, **k))

    return Watched


def _handlers(deadline: _Deadline) -> list[Any]:
    plain = _watched(http.client.HTTPConnection, deadline)
    secure = _watched(http.client.HTTPSConnection, deadline)

    class PlainHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(plain, req)

    class SecureHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(secure, req, context=self._context)

    return [PlainHandler(), SecureHandler()]


def _open(url: str, source: Source, timeout: float, deadline: _Deadline) -> Any:
    check_url(url, source)
    opener = urllib.request.build_opener(_Redirects(source), *_handlers(deadline))
    request = urllib.request.Request(
        url,
        # The product name only, as the release check sends: no version (PRIVACY.md).
        headers={"User-Agent": "battlemap-mcp", "Accept-Encoding": "identity"},
    )
    try:
        response = opener.open(request, timeout=timeout)
    except FetchError:
        raise
    except urllib.error.HTTPError as error:
        if error.code in (301, 302, 303, 307, 308):
            raise FetchError("too_many_redirects") from None
        raise FetchError("http_error", str(error.code)) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
        # HTTPException: a malformed status line or headers, which is not an OSError.
        raise FetchError("network_error", type(error).__name__) from None
    # The final URL after redirects, checked again for certainty.
    check_url(response.geturl(), source)
    return response


def _stream(response: Any, sink: IO[bytes] | None, limit: int, digest: Any) -> bytes:
    """Read the body under `limit` bytes; to `sink` if given, else returned."""
    declared = response.headers.get("Content-Length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise FetchError("too_large", declared)
    chunks: list[bytes] = []
    total = 0
    try:
        while chunk := response.read(CHUNK):
            total += len(chunk)
            if total > limit:
                raise FetchError("too_large", f"over {limit}")
            digest.update(chunk)
            if sink is None:
                chunks.append(chunk)
            else:
                sink.write(chunk)
    except FetchError:
        raise
    except Exception as error:  # noqa: BLE001 - a broken stream is a failed download
        raise FetchError("network_error", type(error).__name__) from None
    return b"".join(chunks)


@contextmanager
def _response(url: str, source: Source, timeout: float, seconds: float) -> Iterator[Any]:
    """The open response, under one overall deadline of `seconds`."""
    with _Deadline(seconds) as deadline:
        try:
            with _open(url, source, timeout, deadline) as response:
                yield response
        except FetchError:
            if deadline.expired:
                raise FetchError("network_error", "deadline") from None
            raise
        if deadline.expired:
            raise FetchError("network_error", "deadline")


def fetch_bytes(
    url: str,
    *,
    limit: int,
    source: Source = DEFAULT_SOURCE,
    timeout: float = TIMEOUT,
    deadline: float = MANIFEST_DEADLINE,
) -> bytes:
    """A small file (a manifest or signature), never more than `limit` bytes."""
    with _response(url, source, timeout, deadline) as response:
        return _stream(response, None, limit, hashlib.sha256())


def fetch_file(
    url: str,
    target: Path,
    *,
    size: int,
    sha256: str,
    source: Source = DEFAULT_SOURCE,
    timeout: float = TIMEOUT,
    deadline: float = ARCHIVE_DEADLINE,
) -> None:
    """Download to `target` only if exactly `size` bytes hash to `sha256`."""
    if target.exists() or target.is_symlink():
        raise FetchError("target_exists", target.name)
    partial = target.with_name(target.name + ".part")
    try:
        sink = partial.open("xb")
    except FileExistsError:
        raise FetchError("target_exists", partial.name) from None
    digest = hashlib.sha256()
    try:
        with sink, _response(url, source, timeout, deadline) as response:
            _stream(response, sink, size, digest)
            sink.flush()
            os.fsync(sink.fileno())
            written = sink.tell()
        if written != size:
            raise FetchError("truncated", f"{written} of {size} bytes")
        if digest.hexdigest() != sha256:
            raise FetchError("hash_mismatch", target.name)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


# Archives


def safe_member_name(name: str, *, windows_names: bool = True) -> bool:
    """A relative POSIX path that lands where it says on every supported OS.

    `windows_names=False` allows device names such as `aux.py`, for a bundle
    that is only ever unpacked on macOS or Linux.
    """
    if not name or len(name) > 1024 or name.startswith("/") or _BAD_CHARACTERS.search(name):
        return False
    parts = name.split("/")
    return all(
        part not in {"", ".", ".."}
        and not part.endswith((".", " "))
        and not (windows_names and signed_manifest.windows_reserved(part))
        for part in parts
    )


@dataclass
class _Member:
    name: str
    kind: str  # file, dir, symlink
    size: int
    mode: int
    target: str
    handle: Any


def _symlink_target_ok(name: str, target: str) -> bool:
    # Relative, with ".." only at the front, and lexically inside: a target
    # like "x/up/../.." can climb out through another link.
    if not target or target.startswith("/") or _BAD_CHARACTERS.search(target):
        return False
    parts = target.split("/")
    leading = 0
    while leading < len(parts) and parts[leading] == "..":
        leading += 1
    rest = parts[leading:]
    if not rest or any(part in {"", ".", ".."} for part in rest):
        return False
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
    return joined != ".." and not joined.startswith("../") and not joined.startswith("/")


def _zip_members(archive: zipfile.ZipFile) -> list[_Member]:
    members = []
    for info in archive.infolist():
        mode = info.external_attr >> 16
        if info.flag_bits & 0x1 or stat.S_ISLNK(mode):
            # Encrypted, or a symlink: no zip we publish has either.
            raise FetchError("unsafe_member", info.filename)
        if info.is_dir():
            members.append(_Member(info.filename.rstrip("/"), "dir", 0, 0, "", info))
        elif stat.S_IFMT(mode) in (0, stat.S_IFREG):
            members.append(_Member(info.filename, "file", info.file_size, mode, "", info))
        else:
            raise FetchError("unsafe_member", info.filename)
    return members


def _tar_members(archive: tarfile.TarFile, allow_symlinks: bool) -> list[_Member]:
    members = []
    for info in archive.getmembers():
        name = info.name.rstrip("/") if info.isdir() else info.name
        if info.isreg():
            members.append(_Member(name, "file", info.size, info.mode, "", info))
        elif info.isdir():
            members.append(_Member(name, "dir", 0, 0, "", info))
        elif info.issym() and allow_symlinks:
            members.append(_Member(name, "symlink", 0, 0, info.linkname, info))
        else:
            raise FetchError("unsafe_member", name)
    return members


def _validate(
    members: list[_Member], max_entries: int, max_bytes: int, windows_names: bool
) -> None:
    if len(members) > max_entries:
        raise FetchError("too_many_entries", str(len(members)))
    seen: dict[str, str] = {}
    for member in members:
        if not safe_member_name(member.name, windows_names=windows_names):
            raise FetchError("unsafe_member", repr(member.name))
        if member.kind == "symlink" and not _symlink_target_ok(member.name, member.target):
            raise FetchError("unsafe_member", repr(member.name))
        folded = member.name.casefold()
        if folded in seen and not (member.kind == "dir" and seen[folded] == "dir"):
            raise FetchError("duplicate_member", member.name)
        seen[folded] = member.kind
    # A link may not sit where a file or folder of the archive goes beneath it.
    links = {m.name.casefold() for m in members if m.kind == "symlink"}
    for member in members:
        parts = member.name.casefold().split("/")
        if any("/".join(parts[:n]) in links for n in range(1, len(parts))):
            raise FetchError("unsafe_member", member.name)
    if sum(m.size for m in members) > max_bytes:
        raise FetchError("too_large", "declared sizes")


def _write(source: IO[bytes], path: Path, budget: list[int], executable: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as sink:
        while chunk := source.read(CHUNK):
            budget[0] -= len(chunk)
            if budget[0] < 0:
                raise FetchError("too_large", "written bytes")
            sink.write(chunk)
    path.chmod(0o755 if executable else 0o644)


def extract_archive(
    archive: Path,
    destination: Path,
    *,
    max_entries: int,
    max_bytes: int,
    allow_symlinks: bool = False,
    windows_names: bool = True,
) -> list[str]:
    """Unpack into a new `destination`; returns the regular files written.

    Everything is checked before the first byte is written, symlinks are made
    last (so no write can pass through one), and on any failure the
    destination is removed.
    """
    if destination.exists() or destination.is_symlink():
        raise FetchError("target_exists", destination.name)
    with archive.open("rb") as stream:
        magic = stream.read(4)
    opener: Callable[[Path], Any]
    lister: Callable[[Any], list[_Member]]
    if magic.startswith(b"PK\x03\x04"):
        opener, lister = _open_zip, _zip_members
    elif magic.startswith(b"\x1f\x8b"):
        opener = _open_tar
        lister = lambda tar: _tar_members(tar, allow_symlinks)  # noqa: E731
    else:
        raise FetchError("unknown_format")
    destination.mkdir(parents=True)
    try:
        with opener(archive) as handle:
            members = lister(handle)
            _validate(members, max_entries, max_bytes, windows_names)
            budget = [max_bytes]
            written = []
            for member in members:
                path = destination.joinpath(*member.name.split("/"))
                if member.kind == "dir":
                    path.mkdir(parents=True, exist_ok=True)
                elif member.kind == "file":
                    source = _member_stream(handle, member)
                    with source:
                        _write(source, path, budget, bool(member.mode & 0o111))
                    written.append(member.name)
            root = destination.resolve()
            for member in members:
                if member.kind != "symlink":
                    continue
                path = destination.joinpath(*member.name.split("/"))
                path.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(member.target, path)
            for member in members:
                if member.kind == "symlink":
                    resolved = destination.joinpath(*member.name.split("/")).resolve()
                    if not resolved.is_relative_to(root) or not resolved.exists():
                        raise FetchError("unsafe_member", member.name)
        return written
    except FetchError:
        _remove(destination)
        raise
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError, ValueError) as error:
        _remove(destination)
        raise FetchError("corrupt_archive", type(error).__name__) from None
    except BaseException:
        _remove(destination)
        raise


def _open_zip(path: Path) -> Any:
    try:
        return zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise FetchError("corrupt_archive") from None


def _open_tar(path: Path) -> Any:
    return tarfile.open(path, "r:gz")


def _member_stream(handle: Any, member: _Member) -> Any:
    if isinstance(handle, zipfile.ZipFile):
        return handle.open(member.handle)
    stream = handle.extractfile(member.handle)
    if stream is None:
        raise FetchError("unsafe_member", member.name)
    return stream


def _remove(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def verify_tree(root: Path, expected: Mapping[str, tuple[int | None, str]]) -> None:
    """Every regular file under `root` is listed, and every listed one matches.

    `expected` maps POSIX relative paths to (size or None, sha256). Symlinks are not
    listed and are skipped; extract_archive already confined them.
    """
    found = {
        path.relative_to(root).as_posix(): path
        for path in root.rglob("*")
        if path.is_file() and not path.is_symlink()
    }
    extra = sorted(set(found) - set(expected))
    if extra:
        raise FetchError("unexpected_file", extra[0])
    for name, (size, sha256) in expected.items():
        path = found.get(name)
        if path is None:
            raise FetchError("missing_file", name)
        if (size is not None and path.stat().st_size != size) or sha256_file(path) != sha256:
            raise FetchError("hash_mismatch", name)


def fetch_signed_manifest(
    base_url: str,
    manifest_name: str,
    *,
    kind: str,
    source: Source,
    trusted_keys: Iterable[str] | None,
    now: datetime | None,
) -> tuple[signed_manifest.Manifest, bytes, bytes]:
    """Fetch `<name>` and `<name>.sig`, verify them, and refuse a rollback.

    Returns the manifest and both raw byte strings, for a caller that keeps them.
    """
    manifest_bytes = fetch_bytes(
        f"{base_url}/{manifest_name}", limit=signed_manifest.MAX_MANIFEST_BYTES, source=source
    )
    signature_bytes = fetch_bytes(
        f"{base_url}/{manifest_name}.sig", limit=signed_manifest.MAX_SIGNATURE_BYTES, source=source
    )
    manifest = signed_manifest.verify(
        manifest_bytes, signature_bytes, kind=kind, trusted_keys=trusted_keys, now=now
    )
    signed_manifest.check_floor(manifest)
    return manifest, manifest_bytes, signature_bytes
