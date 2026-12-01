"""Verify the signed manifests that releases and skill sets are published with.

A manifest names every published file with its size and SHA-256, and is
signed with an ed25519 key the owner keeps offline. The public half is built
in (`TRUSTED_KEYS`), so files from the release page are trusted only when a
built-in key signed the list that names them. A GitHub login alone cannot
produce that signature."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .state_paths import make_private_dirs, state_dir

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )

# The public keys a manifest may be signed with, base64 of the raw 32 bytes.
# With an empty list nothing fetched from the network is trusted and every copy
# comes from the package.
TRUSTED_KEYS: tuple[str, ...] = (
    # Key A, id 4e3d9407427d2639: signs.
    "9c6MXN+rQvCYYScbrHqxfx4LuOjuDvsAKgNL+QZ2/Yg=",
    # Key B, id f01455d1131a1969: backup, used only if A is lost.
    "45/7E4jCTkHd9YuHyiyldQylKb73Mqz3sxBMo/zYr3s=",
)

PRODUCT = "battlemap-mcp"
KINDS = ("release", "skills")
SCHEMA = 1
# Signed bytes are this prefix plus the manifest, so a manifest signature can
# never be mistaken for a signature over anything else the key signs.
DOMAIN = b"signed-manifest-v1\x00"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_SIGNATURE_BYTES = 8 * 1024
MAX_FILES = 256
MAX_SIGNATURES = 4
MAX_KEYS = 4
MAX_SEQUENCE = 2**53
MAX_PROTOCOL = 9999
FUTURE_SKEW = timedelta(days=1)
FLOOR_FILE = "signed-floor.json"
FLOOR_LOCK_WAIT = 10.0

_FIELDS = {
    "schema",
    "kind",
    "product",
    "version",
    "sequence",
    "created",
    "minimum_protocol",
    "files",
}
VERSION_PATTERN = re.compile(r"(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})")
_CREATED = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,63}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_KEY_ID = re.compile(r"[0-9a-f]{16}")
MAX_PATH_SEGMENTS = 4


class NotVerified(Exception):
    """A manifest, signature or file that must not be trusted. `reason` is for logs."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class FileEntry:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class ContentEntry:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Manifest:
    kind: str
    product: str
    version: str
    version_tuple: tuple[int, int, int]
    sequence: int
    created: datetime
    minimum_protocol: int
    files: tuple[FileEntry, ...]
    contents: tuple[ContentEntry, ...]
    key_id: str
    raw: bytes

    def file(self, name: str) -> FileEntry | None:
        return next((f for f in self.files if f.name == name), None)


def production_key_configured() -> bool:
    return bool(TRUSTED_KEYS)


def keys_available(trusted_keys: Iterable[str] | None) -> bool:
    """Whether anything can verify: the caller's keys, else the built-in list."""
    return trusted_keys is not None or production_key_configured()


def parse_version(text: str) -> tuple[int, int, int] | None:
    """An X.Y.Z version in the strict form manifests use, else None."""
    match = VERSION_PATTERN.fullmatch(text)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def key_id(raw_public_key: bytes) -> str:
    return hashlib.sha256(raw_public_key).hexdigest()[:16]


def canonical_bytes(value: Any) -> bytes:
    """The one byte string a manifest or signature file may have."""
    text = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    return text.encode("ascii") + b"\n"


def signed_message(manifest_bytes: bytes) -> bytes:
    return DOMAIN + manifest_bytes


def sign_manifest(manifest_bytes: bytes, private_keys: Sequence[Ed25519PrivateKey]) -> bytes:
    """A signature file over these exact bytes, one signature per key."""
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    signatures = []
    for private in private_keys:
        raw = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        signature = private.sign(signed_message(manifest_bytes))
        signatures.append(
            {"key_id": key_id(raw), "signature": base64.b64encode(signature).decode("ascii")}
        )
    return canonical_bytes({"schema": SCHEMA, "signatures": signatures})


def _load_canonical(data: bytes, limit: int, malformed: str) -> Any:
    if len(data) > limit:
        raise NotVerified("too_large", f"{len(data)} bytes")
    try:
        value = json.loads(data.decode("ascii"), parse_float=_no_float, parse_constant=_no_float)
    except (UnicodeDecodeError, ValueError) as error:
        raise NotVerified(malformed, type(error).__name__) from None
    try:
        canonical = canonical_bytes(value)
    except ValueError:
        raise NotVerified(malformed) from None
    if canonical != data:
        raise NotVerified("not_canonical")
    return value


def _no_float(text: str) -> Any:
    raise ValueError(f"non-integer number {text!r}")


def _int(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _trusted(trusted_keys: Iterable[str]) -> dict[str, Ed25519PublicKey]:
    # Imported here: resolve_launch runs at every start and needs none of it.
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    keys: dict[str, Ed25519PublicKey] = {}
    listed = list(trusted_keys)
    if len(listed) > MAX_KEYS:
        raise NotVerified("bad_trusted_key", "too many keys")
    for text in listed:
        try:
            raw = base64.b64decode(text, validate=True)
            keys[key_id(raw)] = Ed25519PublicKey.from_public_bytes(raw)
        except (binascii.Error, ValueError, TypeError):
            raise NotVerified("bad_trusted_key") from None
    return keys


def _check_signatures(manifest_bytes: bytes, signature_bytes: bytes, keys: dict) -> str:
    from cryptography.exceptions import InvalidSignature

    value = _load_canonical(signature_bytes, MAX_SIGNATURE_BYTES, "malformed_signature")
    if (
        not isinstance(value, dict)
        or set(value) != {"schema", "signatures"}
        or value["schema"] != SCHEMA
    ):
        raise NotVerified("malformed_signature")
    signatures = value["signatures"]
    if not isinstance(signatures, list) or not 1 <= len(signatures) <= MAX_SIGNATURES:
        raise NotVerified("malformed_signature")
    decoded = []
    for item in signatures:
        if not isinstance(item, dict) or set(item) != {"key_id", "signature"}:
            raise NotVerified("malformed_signature")
        if not isinstance(item["key_id"], str) or not _KEY_ID.fullmatch(item["key_id"]):
            raise NotVerified("malformed_signature")
        try:
            signature = base64.b64decode(item["signature"], validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise NotVerified("malformed_signature") from None
        if len(signature) != 64:
            raise NotVerified("malformed_signature")
        decoded.append((item["key_id"], signature))
    message = signed_message(manifest_bytes)
    good = None
    for identity, signature in decoded:
        public = keys.get(identity)
        if public is None:
            continue
        try:
            public.verify(signature, message)
        except InvalidSignature:
            # A trusted key never signs wrong bytes by accident: this is tampering.
            raise NotVerified("bad_signature", identity) from None
        good = good or identity
    if good is None:
        raise NotVerified("no_trusted_signature")
    return good


# Names Windows maps to devices, with or without an extension (`nul.txt` is NUL).
_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{d}{n}" for d in ("COM", "LPT") for n in [*"123456789", "\u00b9", "\u00b2", "\u00b3"]}
)


def windows_reserved(part: str) -> bool:
    """Whether Windows would open a device instead of a file named `part`."""
    return part.split(".", 1)[0].rstrip(" ").upper() in _RESERVED


def _safe_path(path: Any) -> bool:
    if not isinstance(path, str):
        return False
    parts = path.split("/")
    return 1 <= len(parts) <= MAX_PATH_SEGMENTS and all(
        _SEGMENT.fullmatch(part)
        and part not in {".", ".."}
        and not part.endswith(".")
        and not windows_reserved(part)
        for part in parts
    )


def _entries(value: Any, key: tuple[str, str], check_key: Callable[[Any], bool]) -> list[dict]:
    if not isinstance(value, list) or len(value) > MAX_FILES:
        raise NotVerified(f"bad_field:{key[0]}")
    names = []
    for item in value:
        if (
            not isinstance(item, dict)
            or set(item) != {key[1], "size", "sha256"}
            or not check_key(item[key[1]])
            or not _int(item["size"], 0, 2**40)
            or not isinstance(item["sha256"], str)
            or not _SHA256.fullmatch(item["sha256"])
        ):
            raise NotVerified(f"bad_field:{key[0]}")
        names.append(item[key[1]])
    # Sorted and unique, compared case-insensitively too: Windows and macOS
    # would write two names that differ only in case to the same file.
    folded = [name.lower() for name in names]
    if names != sorted(names) or len(set(folded)) != len(folded):
        raise NotVerified(f"bad_field:{key[0]}")
    return value


def _flat_name(name: Any) -> bool:
    return (
        isinstance(name, str)
        and bool(_NAME.fullmatch(name))
        and not name.endswith(".")
        and not windows_reserved(name)
    )


def _check_fields(value: Any, kind: str, product: str, now: datetime) -> dict:
    if not isinstance(value, dict):
        raise NotVerified("malformed")
    expected = _FIELDS | ({"contents"} if value.get("kind") == "skills" else set())
    if not expected <= set(value):
        raise NotVerified("missing_fields", ", ".join(sorted(expected - set(value))))
    if set(value) - expected:
        raise NotVerified("unexpected_fields", ", ".join(sorted(set(value) - expected)))
    if value["schema"] != SCHEMA or isinstance(value["schema"], bool):
        raise NotVerified("bad_field:schema")
    if value["kind"] not in KINDS:
        raise NotVerified("bad_field:kind")
    if value["kind"] != kind:
        raise NotVerified("wrong_kind", str(value["kind"]))
    if not isinstance(value["product"], str) or value["product"] != product:
        raise NotVerified("wrong_product", str(value["product"])[:64])
    if not isinstance(value["version"], str) or not VERSION_PATTERN.fullmatch(value["version"]):
        raise NotVerified("bad_field:version")
    if not _int(value["sequence"], 1, MAX_SEQUENCE):
        raise NotVerified("bad_field:sequence")
    created = value["created"]
    try:
        if not isinstance(created, str) or not _CREATED.fullmatch(created):
            raise ValueError
        when = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise NotVerified("bad_field:created") from None
    if when > now + FUTURE_SKEW:
        raise NotVerified("created_in_future", created)
    if not _int(value["minimum_protocol"], 1, MAX_PROTOCOL):
        raise NotVerified("bad_field:minimum_protocol")
    files = _entries(value["files"], ("files", "name"), _flat_name)
    if not files:
        raise NotVerified("bad_field:files")
    if kind == "skills":
        _entries(value["contents"], ("contents", "path"), _safe_path)
    return value


def verify(
    manifest_bytes: bytes,
    signature_bytes: bytes,
    *,
    kind: str,
    trusted_keys: Iterable[str] | None = None,
    product: str = PRODUCT,
    now: datetime | None = None,
) -> Manifest:
    try:
        return _verify(manifest_bytes, signature_bytes, kind, trusted_keys, product, now)
    except NotVerified:
        raise
    except Exception as error:
        raise NotVerified("internal_error", type(error).__name__) from None


def _verify(manifest_bytes, signature_bytes, kind, trusted_keys, product, now) -> Manifest:
    keys = _trusted(TRUSTED_KEYS if trusted_keys is None else trusted_keys)
    if not keys:
        raise NotVerified("no_production_key")
    if not isinstance(manifest_bytes, bytes) or not isinstance(signature_bytes, bytes):
        raise NotVerified("malformed")
    if len(manifest_bytes) > MAX_MANIFEST_BYTES or len(signature_bytes) > MAX_SIGNATURE_BYTES:
        raise NotVerified("too_large")
    # The signature first: nothing in an unsigned manifest is even parsed for meaning.
    identity = _check_signatures(manifest_bytes, signature_bytes, keys)
    value = _check_fields(
        _load_canonical(manifest_bytes, MAX_MANIFEST_BYTES, "malformed"),
        kind,
        product,
        now or datetime.now(UTC),
    )
    major, minor, patch = parse_version(value["version"]) or (0, 0, 0)
    return Manifest(
        kind=value["kind"],
        product=value["product"],
        version=value["version"],
        version_tuple=(major, minor, patch),
        sequence=value["sequence"],
        created=datetime.strptime(value["created"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC),
        minimum_protocol=value["minimum_protocol"],
        files=tuple(FileEntry(f["name"], f["size"], f["sha256"]) for f in value["files"]),
        contents=tuple(
            ContentEntry(c["path"], c["size"], c["sha256"]) for c in value.get("contents", [])
        ),
        key_id=identity,
        raw=manifest_bytes,
    )


def floor_path() -> Path:
    return state_dir() / FLOOR_FILE


def _read_floor(path: Path) -> dict[str, int]:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise NotVerified("floor_unreadable", type(error).__name__) from None
    try:
        value = json.loads(data)
    except ValueError:
        value = None
    if not isinstance(value, dict) or not all(
        k in KINDS and _int(v, 0, MAX_SEQUENCE) for k, v in value.items()
    ):
        # Forgetting the floor would re-open rollback, so refuse instead. The
        # file is only ever written by an atomic replace; delete it to reset.
        raise NotVerified("floor_unreadable", str(path))
    return value


def floor(kind: str, *, path: Path | None = None) -> int:
    return _read_floor(path or floor_path()).get(kind, 0)


def check_floor(manifest: Manifest, *, path: Path | None = None) -> None:
    if manifest.sequence < floor(manifest.kind, path=path):
        raise NotVerified("rollback", f"sequence {manifest.sequence}")


def raise_floor(manifest: Manifest, *, path: Path | None = None) -> None:
    """Record this manifest's sequence; the floor never goes down.

    Read, change and write under an exclusive lock, so a release stage and a
    skill fetch (or two companions) raising different kinds keep both.
    """
    path = path or floor_path()
    try:
        with exclusive_lock(path.with_name(path.name + ".lock"), wait=FLOOR_LOCK_WAIT):
            current = _read_floor(path)
            if manifest.sequence <= current.get(manifest.kind, 0):
                return
            current[manifest.kind] = manifest.sequence
            atomic_write(path, canonical_bytes(current))
    except TimeoutError:
        raise NotVerified("floor_busy") from None


@contextmanager
def exclusive_lock(path: Path, *, wait: float) -> Iterator[None]:
    """Hold an OS lock on `path` (flock, or msvcrt on Windows); TimeoutError after `wait`.

    The operating system releases it when the process ends, crash included, so
    there is no age after which a lock counts as stale and nothing to clean up.
    The lock file itself is left in place: removing it would race a new holder.
    """
    make_private_dirs(path.parent)
    deadline = time.monotonic() + wait
    with path.open("a+b") as handle:
        while True:
            try:
                _lock(handle)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(str(path)) from None
                time.sleep(0.02)
        try:
            yield
        finally:
            _unlock(handle)


def _lock(handle: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def atomic_write(path: Path, data: bytes) -> None:
    """Write a whole file or nothing: readers see the old bytes or the new."""
    make_private_dirs(path.parent)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()
