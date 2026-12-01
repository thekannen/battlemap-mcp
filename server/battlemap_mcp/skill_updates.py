"""Skills are instructions the model follows, so a downloaded one is high-risk
input. A set is fetched in the background at most once a day, from a location
built into the companion, and only becomes visible once its signed manifest
verifies, every file matches its hash, and the content policy below passes.
`choose()` then picks, without touching the network, the newest downloaded
set this companion and bridge can actually run, or the packed copy.

Governed by the same \"Check for updates\" setting as the release check
(`updates.enabled()`); nothing here reads or writes the settings file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from . import safe_fetch, signed_manifest, updates
from .signed_manifest import NotVerified, atomic_write
from .skills import _key
from .state_paths import state_dir

SKILLS_BASE_URL = f"{updates.PROJECT_URL}/releases/download/skills"
MANIFEST_NAME = "skills-manifest.json"
SIGNATURE_NAME = f"{MANIFEST_NAME}.sig"
INDEX = "skill-index.json"
SHARED = "_shared"
PACKED_SEQUENCE_FILE = "skills-sequence.json"
CHECK_INTERVAL = timedelta(hours=24)
FETCH_LOCK = ".fetch.lock"
# Only the newest set is ever served, so only it is kept.
KEEP_SETS = 1
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_FILE_BYTES = 256 * 1024
MAX_SET_BYTES = 2 * 1024 * 1024
MAX_FILES = 64

_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_TOOL = re.compile(r"[a-z][a-z0-9_]{0,63}")
_SHARED_FILE = re.compile(r"_shared/[a-z0-9][a-z0-9-]{0,63}\.md")
_ENTRY_FIELDS = {"name", "path", "triggers", "requires", "minimum_protocol", "uses"}
# Skill text is printable ASCII, newline and tab, plus these typographic marks
# (the packed skills use the first five). Anything else is refused: so no
# letter outside ASCII (no homoglyphs such as a Cyrillic "s"), no fullwidth
# punctuation, and nothing invisible or reordering (format, private-use,
# unassigned, line and paragraph separators, tags, variation selectors, fillers).
ALLOWED_TYPOGRAPHY = frozenset(
    "\u00d7\u00f7\u2013\u2014\u2019\u2018\u201c\u201d\u2026\u2192\u2190\u2264\u2265\u00b1\u00b0\u00b7\u2022"
)
_DISALLOWED = re.compile("[^\n\t\x20-\x7e" + "".join(sorted(ALLOWED_TYPOGRAPHY)) + "]")
# Godot's res:// and user:// are paths the skills talk about; any other scheme is a URL,
# as are www. hosts, a dotted host followed by a path, and script or data schemes.
_URL = re.compile(
    r"\b(?!res://|user://)[a-z][a-z0-9+.-]*://|\bwww\.|\b(?:[a-z0-9-]+\.)+[a-z]{2,}/"
    r"|\b(?:data|javascript|vbscript|blob|file|mailto):",
    re.IGNORECASE,
)
_ENTITY = re.compile(r"&(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]*);", re.IGNORECASE)
_HTML = re.compile(
    r"<!--|</?(?:script|style|iframe|img|a|object|embed|link|meta|base|svg|math|details|"
    r"summary|div|span|picture|source|video|audio|form|input|button|textarea)\b",
    re.IGNORECASE,
)
_CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1", re.DOTALL)
_LINK = re.compile(r"\]\(([^)]*)\)")
_LINK_DEFINITION = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(\S+)", re.MULTILINE)

_lock = threading.Lock()
_started = False


class SkillsRejected(Exception):
    """A downloaded skill set that must not be served. `reason` is for logs."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


@dataclass(frozen=True)
class CheckedSet:
    """A skill set that passed the content policy."""

    names: tuple[str, ...]
    uses: dict[str, set[str]]
    protocols: dict[str, int]


@dataclass(frozen=True)
class Choice:
    """Which copy of the skills to serve, and why."""

    source: str  # "packed" or "downloaded"
    reason: str
    root: Path | Traversable
    version: str | None = None
    sequence: int | None = None
    created: str | None = None
    files: Mapping[str, bytes] = field(default_factory=dict)
    # The packed copy was served because the newest set uses a tool or
    # argument this companion lacks: a newer companion would serve it.
    needs_companion: bool = False

    def describe(self) -> dict[str, Any]:
        if self.source == "packed":
            return {"source": "packed", "reason": self.reason}
        return {
            "source": "downloaded",
            "version": self.version,
            "sequence": self.sequence,
            "created": self.created,
            "reason": self.reason,
        }


def default_cache_root() -> Path:
    return state_dir() / "skills-cache"


# The content policy


def _reject(reason: str, detail: str = "") -> SkillsRejected:
    return SkillsRejected(reason, detail)


def _text(path: str, data: bytes) -> str:
    if len(data) > MAX_FILE_BYTES:
        raise _reject("file_too_large", path)
    if data.startswith(b"\xef\xbb\xbf"):
        raise _reject("byte_order_mark", path)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _reject("not_utf8", path) from None
    found = _DISALLOWED.search(text)
    if found:
        raise _reject("disallowed_character", f"{path}: U+{ord(found.group()):04X}")
    return text


def _check_markdown(path: str, text: str, known: set[str]) -> None:
    if _URL.search(text):
        raise _reject("url", path)
    if _ENTITY.search(text):
        raise _reject("html_entity", path)
    # Code spans may hold placeholders such as `toward=<a point>`; they render
    # as literal text, so only prose is checked for tags. Comments hide
    # anywhere, so the whole text is checked for those.
    if "<!--" in text or _HTML.search(_CODE_SPAN.sub("", text)):
        raise _reject("html", path)
    if "![" in text:
        raise _reject("image", path)
    for target in [*_LINK.findall(text), *_LINK_DEFINITION.findall(text)]:
        target = target.strip().split("#", 1)[0]
        if ":" in target or not target.endswith(".md"):
            raise _reject("link", f"{path} -> {target[:80]}")
        if target.startswith("/") or _key(target, path) not in known:
            raise _reject("link", f"{path} -> {target[:80]}")
        # A link may not climb above the skills folder, even to a known name.
        depth = len(path.split("/")) - 1
        if target.split("/").count("..") > depth:
            raise _reject("link", f"{path} -> {target[:80]}")


def _string_list(value: Any, limit: int, item: re.Pattern[str] | None = None) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= limit
        and all(
            isinstance(v, str)
            and 0 < len(v) <= 80
            and (item is None or item.fullmatch(v))
            # JSON escapes such as \u202e decode past the raw-text check: check again.
            and not (_DISALLOWED.search(v) or _URL.search(v) or _ENTITY.search(v) or "<" in v)
            for v in value
        )
    )


def _check_index(data: bytes) -> list[dict[str, Any]]:
    try:
        value = json.loads(_text(INDEX, data))
    except ValueError:
        raise _reject("index_malformed") from None
    if not isinstance(value, dict) or set(value) != {"schema", "skills"} or value["schema"] != 1:
        raise _reject("index_malformed", "top level")
    entries = value["skills"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_FILES:
        raise _reject("index_malformed", "skills")
    names = [e.get("name") for e in entries if isinstance(e, dict)]
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != _ENTRY_FIELDS:
            raise _reject("index_entry", "fields")
        name = entry["name"]
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise _reject("index_entry", "name")
        if entry["path"] != f"skills/{name}/SKILL.md":
            raise _reject("index_entry", f"path of {name}")
        if not _string_list(entry["triggers"], 16):
            raise _reject("index_entry", f"triggers of {name}")
        if not _string_list(entry["requires"], 16, _NAME) or not set(entry["requires"]) <= set(
            names
        ):
            raise _reject("index_entry", f"requires of {name}")
        protocol = entry["minimum_protocol"]
        if not isinstance(protocol, int) or isinstance(protocol, bool) or not 1 <= protocol <= 9999:
            raise _reject("index_entry", f"minimum_protocol of {name}")
        uses = entry["uses"]
        if not isinstance(uses, dict) or len(uses) > 128:
            raise _reject("index_entry", f"uses of {name}")
        for tool, arguments in uses.items():
            if not _TOOL.fullmatch(tool) or not _string_list(arguments, 64, _TOOL):
                raise _reject("index_entry", f"uses of {name}")
    if len(set(names)) != len(names):
        raise _reject("index_entry", "duplicate names")
    return entries


def check_set(files: Mapping[str, bytes]) -> CheckedSet:
    """Refuse a skill set that is anything but plain, self-contained markdown.

    The allowed files come from this code, never from the index: the index,
    one SKILL.md per skill it names, and markdown in _shared/.
    """
    if INDEX not in files:
        raise _reject("missing_index")
    if len(files) > MAX_FILES or sum(len(d) for d in files.values()) > MAX_SET_BYTES:
        raise _reject("set_too_large")
    entries = _check_index(files[INDEX])
    allowed = {INDEX} | {f"{e['name']}/SKILL.md" for e in entries}
    for path in files:
        if path not in allowed and not _SHARED_FILE.fullmatch(path):
            raise _reject("unexpected_file", path)
    missing = sorted(allowed - set(files))
    if missing:
        raise _reject("missing_file", missing[0])
    known = set(files)
    for path, data in files.items():
        if path != INDEX:
            _check_markdown(path, _text(path, data), known)
    uses: dict[str, set[str]] = {}
    for entry in entries:
        for tool, arguments in entry["uses"].items():
            uses.setdefault(tool, set()).update(arguments)
    return CheckedSet(
        names=tuple(e["name"] for e in entries),
        uses=uses,
        protocols={e["name"]: e["minimum_protocol"] for e in entries},
    )


# Loading a cached set


@dataclass(frozen=True)
class _Loaded:
    manifest: signed_manifest.Manifest
    checked: CheckedSet
    root: Path
    files: dict[str, bytes]


def _load_set(directory: Path, trusted_keys: Iterable[str] | None) -> _Loaded:
    """Re-verify a cached set completely: signature, every hash, the policy."""
    manifest = signed_manifest.verify(
        (directory / MANIFEST_NAME).read_bytes(),
        (directory / SIGNATURE_NAME).read_bytes(),
        kind="skills",
        trusted_keys=trusted_keys,
    )
    if directory.name != str(manifest.sequence):
        raise NotVerified("misplaced_set", directory.name)
    root = directory / "skills"
    expected = {c.path: (c.size, c.sha256) for c in manifest.contents}
    files = _read_verified(root, expected)
    return _Loaded(manifest, check_set(files), root, files)


def _read_verified(root: Path, expected: Mapping[str, tuple[int, str]]) -> dict[str, bytes]:
    """Read every listed file once, and check the bytes read, not the disk later."""
    present = {
        p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() or p.is_symlink()
    }
    if present != set(expected):
        raise NotVerified("set_files_changed")
    files = {}
    for path, (size, sha256) in expected.items():
        target = root.joinpath(*path.split("/"))
        if target.is_symlink():
            raise NotVerified("set_files_changed", path)
        data = target.read_bytes()
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha256:
            raise NotVerified("set_files_changed", path)
        files[path] = data
    return files


def _cached_sets(cache: Path) -> list[Path]:
    sets = cache / "sets"
    try:
        found = [p for p in sets.iterdir() if p.is_dir() and p.name.isdigit()]
    except OSError:
        return []
    return sorted(found, key=lambda p: int(p.name), reverse=True)


def newest_set(cache: Path | None = None) -> str | None:
    """The name of the newest cached set's folder, or None: one directory listing."""
    sets = _cached_sets(cache or default_cache_root())
    return sets[0].name if sets else None


def packed_sequence(packed_root: Path | Traversable) -> int | None:
    """The sequence of the skills packed in this release, if the build recorded one."""
    try:
        value = json.loads(packed_root.joinpath(PACKED_SEQUENCE_FILE).read_text(encoding="utf-8"))
        sequence = value["sequence"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return sequence if isinstance(sequence, int) and not isinstance(sequence, bool) else None


def _packed_protocols(packed_root: Path | Traversable) -> dict[str, int]:
    try:
        index = json.loads(packed_root.joinpath(INDEX).read_text(encoding="utf-8"))
        return {e["name"]: int(e["minimum_protocol"]) for e in index["skills"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _missing_tool(checked: CheckedSet, tools: Mapping[str, Iterable[str]]) -> str | None:
    """The first tool or argument the set uses that this companion lacks."""
    for tool, arguments in sorted(checked.uses.items()):
        if tool not in tools:
            return f"needs tool {tool}"
        missing = sorted(set(arguments) - set(tools[tool]))
        if missing:
            return f"needs {tool}({', '.join(missing)})"
    return None


def _unsatisfied(
    loaded: _Loaded,
    tools: Mapping[str, Iterable[str]],
    bridge_protocol: int | None,
    packed_protocols: Mapping[str, int],
) -> str | None:
    """Why this companion and bridge cannot run the set, or None if they can."""
    checked = loaded.checked
    needed = loaded.manifest.minimum_protocol
    if bridge_protocol is None:
        # No ping yet: no more than the packed skills already need.
        if not packed_protocols or needed > max(packed_protocols.values()):
            return f"needs bridge protocol {needed} (no ping yet)"
    elif needed > bridge_protocol:
        return f"needs bridge protocol {needed}"
    missing_tool = _missing_tool(checked, tools)
    if missing_tool:
        return missing_tool
    for name, protocol in sorted(checked.protocols.items()):
        if bridge_protocol is None:
            # No ping yet: assume the bridge is as old as the packed copy allows.
            if name not in packed_protocols or protocol > packed_protocols[name]:
                return f"{name} may need a newer bridge (no ping yet)"
        elif protocol > bridge_protocol:
            return f"{name} needs bridge protocol {protocol}"
    return None


def choose(
    *,
    packed_root: Path | Traversable,
    cache_root: Path | None = None,
    tools: Mapping[str, Iterable[str]],
    bridge_protocol: int | None,
    trusted_keys: Iterable[str] | None = None,
) -> Choice:
    """The skills to serve now. Pure apart from reading the cache; never fetches.

    `tools` maps each tool this companion registers to its argument names;
    `bridge_protocol` is from the last ping, or None before any.
    """
    keys = None if trusted_keys is None else tuple(trusted_keys)
    if not signed_manifest.keys_available(keys):
        return Choice("packed", "no production key configured", packed_root)
    packed_seq = packed_sequence(packed_root)
    if packed_seq is None:
        return Choice("packed", "packed skills carry no sequence", packed_root)
    try:
        newest_verified = signed_manifest.floor("skills")
    except NotVerified as error:
        return Choice("packed", f"rollback floor unreadable ({error.reason})", packed_root)
    sets = _cached_sets(cache_root or default_cache_root())
    if not sets:
        return Choice("packed", "no downloaded set", packed_root)
    # Only the newest set is a candidate: a newer one may withdraw a skill an
    # older one has, so falling back to an older download could serve it again.
    directory = sets[0]
    sequence = int(directory.name)
    if sequence < newest_verified:
        return Choice("packed", f"set {sequence} is superseded", packed_root)
    if sequence <= packed_seq:
        return Choice("packed", "packed copy is newer", packed_root)
    try:
        loaded = _load_set(directory, keys)
    except (NotVerified, SkillsRejected, OSError) as error:
        why = getattr(error, "reason", "io")
        return Choice("packed", f"set {sequence} failed verification ({why})", packed_root)
    unsatisfied = _unsatisfied(loaded, tools, bridge_protocol, _packed_protocols(packed_root))
    if unsatisfied:
        return Choice(
            "packed",
            f"set {sequence} {unsatisfied}",
            packed_root,
            needs_companion=_missing_tool(loaded.checked, tools) == unsatisfied,
        )
    manifest = loaded.manifest
    return Choice(
        "downloaded",
        "newest compatible downloaded set",
        loaded.root,
        version=manifest.version,
        sequence=manifest.sequence,
        created=manifest.created.strftime("%Y-%m-%dT%H:%M:%SZ"),
        files=loaded.files,
    )


# The daily fetch


def _last_check(cache: Path) -> datetime | None:
    try:
        value = json.loads((cache / "last-check.json").read_text(encoding="utf-8"))
        return datetime.fromisoformat(value["checked"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _clean(cache: Path) -> None:
    """Remove unfinished fetches and old sets. Called only under the fetch
    lock, so every `.incoming-*` left belongs to a fetch that died."""
    for stale in cache.glob(".incoming-*"):
        shutil.rmtree(stale, ignore_errors=True)
    for old in _cached_sets(cache)[KEEP_SETS:]:
        shutil.rmtree(old, ignore_errors=True)


def maybe_fetch(
    *,
    now: datetime | None = None,
    cache_root: Path | None = None,
    base_url: str = SKILLS_BASE_URL,
    source: safe_fetch.Source = safe_fetch.DEFAULT_SOURCE,
    trusted_keys: Iterable[str] | None = None,
) -> str:
    """`base_url` and `source` are for tests; production uses the built-in ones.
    Outcomes: disabled, no_production_key, checked_recently, busy (another
    companion is fetching), current, installed, or failed:<reason>.
    """
    now = now or datetime.now(UTC)
    cache = cache_root or default_cache_root()
    keys = None if trusted_keys is None else tuple(trusted_keys)
    if not updates.enabled():
        return "disabled"
    if not signed_manifest.keys_available(keys):
        return "no_production_key"
    last = _last_check(cache)
    if last is not None and timedelta(0) <= now - last < CHECK_INTERVAL:
        return "checked_recently"
    try:
        with signed_manifest.exclusive_lock(cache / FETCH_LOCK, wait=0):
            # Recorded before fetching, so a failure also waits a day.
            atomic_write(
                cache / "last-check.json", json.dumps({"checked": now.isoformat()}).encode()
            )
            _clean(cache)
            return _fetch(cache, now, base_url, source, keys)
    except TimeoutError:
        return "busy"
    except (safe_fetch.FetchError, NotVerified, SkillsRejected) as error:
        return f"failed:{error.reason}"
    except OSError as error:
        return f"failed:io_{type(error).__name__}"


def _fetch(
    cache: Path,
    now: datetime,
    base_url: str,
    source: safe_fetch.Source,
    keys: tuple[str, ...] | None,
) -> str:
    manifest, manifest_bytes, signature_bytes = safe_fetch.fetch_signed_manifest(
        base_url, MANIFEST_NAME, kind="skills", source=source, trusted_keys=keys, now=now
    )
    newest = _cached_sets(cache)
    if newest and int(newest[0].name) >= manifest.sequence:
        return "current"
    name = f"skills-{manifest.version}.zip"
    archive_entry = manifest.file(name)
    if archive_entry is None or len(manifest.files) != 1:
        raise NotVerified("unexpected_archive")
    if archive_entry.size > MAX_ARCHIVE_BYTES:
        raise NotVerified("too_large", name)
    incoming = cache / f".incoming-{secrets.token_hex(8)}"
    incoming.mkdir(parents=True)
    try:
        archive = incoming / name
        safe_fetch.fetch_file(
            f"{base_url}/{name}",
            archive,
            size=archive_entry.size,
            sha256=archive_entry.sha256,
            source=source,
        )
        root = incoming / "skills"
        safe_fetch.extract_archive(
            archive, root, max_entries=MAX_FILES * 2, max_bytes=MAX_SET_BYTES
        )
        archive.unlink()
        expected = {c.path: (c.size, c.sha256) for c in manifest.contents}
        check_set(_read_verified(root, expected))
        (incoming / MANIFEST_NAME).write_bytes(manifest_bytes)
        (incoming / SIGNATURE_NAME).write_bytes(signature_bytes)
        target = cache / "sets" / str(manifest.sequence)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            # The one step that makes the set visible, whole or not at all.
            os.replace(incoming, target)
        except OSError:
            if target.is_dir():
                return "current"  # another companion installed it first
            raise
        signed_manifest.raise_floor(manifest)
        _clean(cache)
        return "installed"
    finally:
        shutil.rmtree(incoming, ignore_errors=True)


def start_background_fetch() -> None:
    """Fetch once per process on a daemon thread; never delays a tool call."""
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_fetch_quietly, name="skill-fetch", daemon=True).start()


def _fetch_quietly() -> None:
    """The background fetch: any failure is logged, never a traceback on stderr."""
    try:
        outcome = maybe_fetch()
    except Exception as error:  # noqa: BLE001 - nothing here may reach the user
        outcome = f"failed:unexpected_{type(error).__name__}"
    logging.getLogger(__name__).info("skill fetch: %s", outcome)
