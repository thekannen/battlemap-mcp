"""Throwaway keys and signed manifests for the signed-update tests.

Every key here is generated inside the test run and never written anywhere
outside a temporary directory.
"""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from battlemap_mcp import __version__, signed_manifest

# One patch release past this build, so a version bump never makes it "current".
_MAJOR, _MINOR, _PATCH = (int(part) for part in __version__.split("."))
NEWER = f"{_MAJOR}.{_MINOR}.{_PATCH + 1}"
# Another release, newer still: for a manifest naming the wrong version.
LATER = f"{_MAJOR}.{_MINOR}.{_PATCH + 2}"


def new_key() -> tuple[Ed25519PrivateKey, str]:
    """A fresh private key and its public key as the trusted-key list holds it."""
    private = Ed25519PrivateKey.generate()
    raw = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return private, base64.b64encode(raw).decode("ascii")


def entry(name: str, data: bytes) -> dict:
    return {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def content(path: str, data: bytes) -> dict:
    return {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def manifest(
    *,
    kind: str = "release",
    version: str = NEWER,
    sequence: int = 7,
    created: str = "2026-11-29T12:00:00Z",
    minimum_protocol: int = 25,
    files: list[dict] | None = None,
    contents: list[dict] | None = None,
    product: str = signed_manifest.PRODUCT,
) -> dict:
    value = {
        "schema": 1,
        "kind": kind,
        "product": product,
        "version": version,
        "sequence": sequence,
        "created": created,
        "minimum_protocol": minimum_protocol,
        "files": sorted(files or [entry("a.zip", b"a")], key=lambda f: f["name"]),
    }
    if kind == "skills":
        value["contents"] = sorted(contents or [], key=lambda f: f["path"])
    return value


def signed(value: dict, *keys: Ed25519PrivateKey) -> tuple[bytes, bytes]:
    raw = signed_manifest.canonical_bytes(value)
    return raw, signed_manifest.sign_manifest(raw, list(keys))


def write_signed(directory: Path, stem: str, value: dict, *keys: Ed25519PrivateKey) -> None:
    raw, signature = signed(value, *keys)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{stem}.json").write_bytes(raw)
    (directory / f"{stem}.json.sig").write_bytes(signature)
