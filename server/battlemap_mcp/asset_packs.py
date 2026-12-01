"""Give a map the asset packs it is allowed to use.

The manifest is written into the map FILE rather than onto the live map:
Dungeondraft's own documentation calls `Header` safe to read and dangerous to
modify, so nothing here touches a running editor. The map is prepared on disk
and then opened, which is the same path Dungeondraft takes when it loads any
map someone else made.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import mapfile

# Fields a manifest entry carries. Read off maps Dungeondraft itself wrote:
# every entry has the first four, and packs that ship colour overrides add the
# fifth. Anything else in pack.json is not part of a map's manifest.
ENTRY_FIELDS = ("name", "id", "version", "author")
OPTIONAL_FIELDS = ("keywords", "allow_3rd_party_mapping_software_to_read", "custom_color_overrides")


def manifest_entry(pack: dict[str, Any]) -> dict[str, Any]:
    """One asset_manifest entry from a pack's own pack.json metadata."""
    entry: dict[str, Any] = {field: pack.get(field, "") for field in ENTRY_FIELDS}
    for field in OPTIONAL_FIELDS:
        if field in pack:
            entry[field] = pack[field]
    return entry


def build_manifest(packs: list[dict[str, Any]], wanted: list[str] | None = None) -> list[dict]:
    """Manifest entries for `wanted` pack ids, or for every pack when None.

    Order follows the installed list so a prepared map is reproducible, and an
    id is never included twice — a duplicate entry is how a map ends up with the
    same pack listed under two versions.
    """
    chosen = []
    seen: set[str] = set()
    for pack in packs:
        pack_id = str(pack.get("id", ""))
        if not pack_id or pack_id in seen:
            continue
        if wanted is not None and pack_id not in wanted:
            continue
        seen.add(pack_id)
        chosen.append(manifest_entry(pack))
    return chosen


def unknown_ids(packs: list[dict[str, Any]], wanted: list[str]) -> list[str]:
    """Requested ids that are not installed — asking for one is a caller error."""
    installed = {str(pack.get("id", "")) for pack in packs}
    return [pack_id for pack_id in wanted if pack_id not in installed]


def merge_manifest(existing: list[dict], adding: list[dict]) -> list[dict]:
    """The packs a prepared map should include: what it already had, plus new ones."""
    merged = [dict(entry) for entry in existing if isinstance(entry, dict)]
    have = {str(entry.get("id", "")) for entry in merged}
    for entry in adding:
        if str(entry.get("id", "")) not in have:
            have.add(str(entry.get("id", "")))
            merged.append(dict(entry))
    return merged


def publish_new_file(temporary: Path, destination: Path) -> None:
    """Give a finished temporary file the new name `destination`.

    Raises FileExistsError, and changes nothing, if that name is taken, even
    by a file that appeared a moment ago: `os.rename` (Windows) and a hard
    link (POSIX) both fail on an existing name, where `os.replace` would not.
    Where the filesystem has no hard links (exFAT, some network shares) the
    link raises some other OSError (EPERM, ENOTSUP, EXDEV); then the
    destination is created O_CREAT | O_EXCL (refusing an existing name or a
    planted symlink, as the link would), copied into, and given the
    temporary's permission bits. A copy that fails is removed, so a failure
    leaves no partial file under the final name.

    The caller still removes `temporary`: only a rename consumes it.
    """
    if sys.platform == "win32":
        os.rename(temporary, destination)
        return
    try:
        os.link(temporary, destination, follow_symlinks=False)
        return
    except FileExistsError:
        raise
    except OSError:
        pass
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(destination, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle, temporary.open("rb") as data:
            # A filesystem without permission bits may refuse this.
            with contextlib.suppress(OSError):
                os.fchmod(handle.fileno(), stat.S_IMODE(temporary.stat().st_mode))
            shutil.copyfileobj(data, handle)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def _publish_new_file(destination: Path, payload: bytes, *, like: Path) -> None:
    """Create `destination` holding `payload`, never replacing a file.

    Save directories can be shared, so anyone who can write there can plant
    names in advance. A predictable temporary ("<name>.preparing") written with
    `write_text` follows a symlink planted at that name and truncates whatever
    it points at, before any rename happens. So the temporary is created with
    `mkstemp` — an unpredictable name opened O_CREAT|O_EXCL, which refuses an
    existing entry, symlinks included — and written through that descriptor,
    never reopened by path.

    `publish_new_file` then gives it the final name without clobbering. The
    copy takes the source map's permission bits, so a map shared with other
    users stays readable by them.
    """
    fd, temporary = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}.", suffix=".preparing"
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), stat.S_IMODE(like.stat().st_mode))
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            publish_new_file(Path(temporary), destination)
        except FileExistsError as exc:
            raise ValueError(f"{destination.name} already exists; refusing to replace it") from exc
    finally:
        # Only the file mkstemp created. After a successful hard link this
        # removes the extra name; after a successful rename it is already gone.
        if os.path.lexists(temporary):
            os.unlink(temporary)


_DECODER = json.JSONDecoder()
# A string or a bracket: enough to find where an object or array ends
# without decoding it, which would build the whole `world` a second time.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[{}\[\]]')


def _skip(text: str, at: int) -> int:
    """The first index at or after `at` that is not JSON whitespace."""
    while at < len(text) and text[at] in " \t\n\r":
        at += 1
    return at


def _value_end(text: str, at: int) -> int:
    """Where the JSON value starting at `at` ends."""
    if text[at] not in "{[":
        return _DECODER.raw_decode(text, at)[1]
    depth = 0
    for token in _TOKEN.finditer(text, at):
        mark = token.group()
        if mark in "{[":
            depth += 1
        elif mark in "}]":
            depth -= 1
            if depth == 0:
                return token.end()
    raise ValueError("unterminated JSON value")


def _members(text: str, start: int) -> list[tuple[str, int, int]]:
    """(key, value start, value end) of each member of the object at `start`.

    Only called on text json.loads has already accepted, so the layout is
    known to be valid JSON.
    """
    members: list[tuple[str, int, int]] = []
    at = _skip(text, start + 1)
    while text[at] != "}":
        key, at = _DECODER.raw_decode(text, at)
        at = _skip(text, at) + 1  # past ':'
        at = _skip(text, at)
        end = _value_end(text, at)
        members.append((key, at, end))
        at = _skip(text, end)
        if text[at] == ",":
            at = _skip(text, at + 1)
    return members


def _with_manifest(text: str, manifest: list[dict]) -> str:
    """`text` with only the header's asset_manifest value replaced.

    Re-serialising the whole map changed bytes the caller never asked to
    change: line endings, number spellings, and every non-ASCII character,
    an emoji becoming a surrogate-pair escape Godot 3.4 does not recombine.
    The last of duplicate keys is edited, as json.loads reads the last.
    """
    top = _skip(text, 0)
    header = [m for m in _members(text, top) if m[0] == "header"][-1]
    found = [m for m in _members(text, header[1]) if m[0] == "asset_manifest"]
    value = json.dumps(manifest, ensure_ascii=False)
    if found:
        _key, start, end = found[-1]
        return text[:start] + value + text[end:]
    opening = header[1] + 1
    separator = "" if text[_skip(text, opening)] == "}" else ", "
    return text[:opening] + f'"asset_manifest": {value}{separator}' + text[opening:]


def prepare_map_file(source: Path, destination: Path, manifest: list[dict]) -> dict[str, Any]:
    """Write a copy of `source` whose header includes `manifest`.

    Only the header's asset_manifest changes; every other byte of the map is
    carried across untouched, so the geometry, terrain and objects of the map
    being copied are preserved exactly."""
    if source.resolve() == destination.resolve():
        raise ValueError(
            f"refusing to write the prepared map onto its own source ({source.name}); "
            "this prepares a COPY — choose a different filename"
        )
    # Bytes, not read_text: universal newlines would turn CRLF into LF.
    text = source.read_bytes().decode("utf-8")
    data = mapfile.loads(text)
    header = data.get("header") if isinstance(data, dict) else None
    if not isinstance(header, dict):
        raise ValueError(f"{source.name} has no header object; is it a Dungeondraft map?")
    existing = [e for e in (header.get("asset_manifest") or []) if isinstance(e, dict)]
    final = merge_manifest(existing, manifest)

    _publish_new_file(destination, _with_manifest(text, final).encode("utf-8"), like=source)

    kept = [str(e.get("id", "")) for e in existing]
    return {
        "source": str(source),
        "path": str(destination),
        "packs_before": len(existing),
        "packs_after": len(final),
        "pack_ids": [entry["id"] for entry in final],
        "kept_from_source": kept,
        "added": [str(e["id"]) for e in final if str(e.get("id", "")) not in set(kept)],
    }
