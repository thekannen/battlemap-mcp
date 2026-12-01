"""Bridge payload discovery for Dungeondraft installation support."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime
from importlib import resources
from pathlib import Path
from shutil import copy2, copytree, move, rmtree
from typing import Any

from .bridge_client import PROTOCOL_VERSION, BridgeClient
from .errors import BridgeError, BridgeHandshakeUntrustedError
from .signed_manifest import parse_version


class InstallConflictError(RuntimeError):
    """Raised when an existing bridge would be overwritten without consent."""


@dataclass(frozen=True)
class InstallPlan:
    """A write-free description of a requested bridge installation."""

    destination: Path
    actions: tuple[str, ...]
    requires_force: bool
    now: datetime
    records_path: Path
    # Bridges already in the folder under another name, left in place.
    other_copies: tuple[Path, ...] = ()


@dataclass(frozen=True)
class InstallResult:
    """The filesystem outcome of an applied installation plan."""

    changed: bool
    destination: Path
    backup_destination: Path | None
    # Other bridge copies moved out of the mods folder: (original, backup).
    moved_copies: tuple[tuple[Path, Path], ...] = ()


@dataclass(frozen=True)
class CodexSkillsInstallPlan:
    """A write-free description of an included Codex skill installation."""

    destination: Path
    source_directories: tuple[Path, ...]
    now: datetime


@dataclass(frozen=True)
class CodexSkillsInstallResult:
    """The filesystem outcome of installing the included Codex skills."""

    destination: Path
    installed: tuple[Path, ...]
    backups: tuple[Path, ...]
    # Existing skills left in place (no --force) that differ from this version.
    kept: tuple[Path, ...] = ()


@dataclass(frozen=True)
class DoctorReport:
    """A non-mutating health report for an installed bridge."""

    destination: Path
    status: str
    recommended_action: str
    # Further Battlemap MCP Bridge copies in the same folder, under any name.
    other_copies: tuple[Path, ...] = ()


@dataclass(frozen=True)
class LogEvidence:
    """Historical evidence only; never correlated with a running process."""

    status: str
    path: Path | None = None
    mod_path: str | None = None
    protocol: int | None = None
    mod_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class LiveIdentity:
    """Result of an explicitly requested authenticated, read-only ping."""

    status: str
    detail: str
    bridge_root: str | None = None
    process_id: int | None = None
    bridge_sha256: str | None = None


def latest_log_evidence(data_dir: Path) -> LogEvidence:
    """Inspect at most the newest log's final 256 KiB without trusting old successes."""
    logs = data_dir / "logs"
    try:
        candidates = [
            (path.stat().st_mtime_ns, path)
            for path in logs.iterdir()
            if path.is_file() and path.suffix.lower() == ".log"
        ]
        if not candidates:
            return LogEvidence("no logs")
        _, newest = max(candidates, key=lambda item: (item[0], str(item[1])))
    except OSError:
        return LogEvidence("logs unavailable")
    try:
        with newest.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - 256 * 1024))
            text = stream.read(256 * 1024).decode("utf-8", errors="replace")
    except OSError:
        return LogEvidence("unreadable", path=newest)
    mod_path = None
    protocol = None
    mod_paths: list[str] = []
    for line in text.splitlines():
        if line.strip() == "Mods refreshed.":
            mod_paths.clear()
            mod_path = None
            protocol = None
        found = re.search(r"Battlemap MCP Bridge mod found in (.+)", line)
        if found:
            if protocol is not None:
                mod_paths.clear()
            mod_path = found.group(1).strip()
            if mod_path not in mod_paths:
                mod_paths.append(mod_path)
            # A later mod load invalidates any earlier listening message.
            protocol = None
        listening = re.search(r"\[mcp-bridge\] listening on [^\r\n]+ \(protocol v(\d+)\)", line)
        if listening:
            value = listening.group(1)
            protocol = int(value) if len(value) <= 6 else None
    ambiguous = len(mod_paths) > 1
    return LogEvidence(
        "ambiguous discovery"
        if ambiguous
        else ("historical" if mod_path and protocol is not None else "missing evidence"),
        newest,
        None if ambiguous else mod_path,
        protocol,
        tuple(mod_paths),
    )


def package_bridge_sha256() -> str | None:
    """SHA-256 of this package's bridge source, prepared the way the bridge hashes itself.

    Dungeondraft compiles a mod from its text with a header of its own
    prepended; the bridge hashes what was compiled minus that header, which is
    this file's text. Carriage returns are dropped on both sides so a CRLF
    checkout agrees. None when the source cannot be read.
    """
    script = Path(str(payload_root())) / "scripts" / "tools" / "mcp_bridge.gd"
    try:
        text = script.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        return None
    return hashlib.sha256(text.replace("\r", "").encode("utf-8")).hexdigest()


def live_bridge_identity(client: Any = None) -> LiveIdentity:
    """Compare authenticated running source with this package, independent of logs.

    Pass the caller's own client so ping and this check describe one process;
    a bare client resolves host and port the same way (bridge_client).
    """
    expected = package_bridge_sha256()
    if expected is None:
        return LiveIdentity("unverified", "Packaged bridge source could not be read.")
    try:
        result = (client if client is not None else BridgeClient()).request("ping")
    except BridgeHandshakeUntrustedError as exc:
        return LiveIdentity("untrusted", str(exc))
    except (BridgeError, OSError, ValueError) as exc:
        return LiveIdentity("unavailable", f"Authenticated ping failed ({type(exc).__name__}).")
    if not isinstance(result, dict) or result.get("pong") is not True:
        return LiveIdentity("unverified", "Ping did not return the expected pong response.")
    root = result.get("bridge_root")
    pid = result.get("process_id")
    digest = result.get("bridge_sha256")
    identity = LiveIdentity(
        "unverified",
        "Running bridge did not report a valid source identity.",
        root if isinstance(root, str) and Path(root).is_absolute() else None,
        pid if type(pid) is int and pid > 0 else None,
        digest if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) else None,
    )
    if result.get("protocol") != PROTOCOL_VERSION:
        return replace(
            identity, status="mismatch", detail="Running protocol differs from this package."
        )
    if identity.bridge_sha256 is None:
        return identity
    if digest != expected:
        return replace(
            identity,
            status="mismatch",
            detail="Running source differs from this package; reinstall and restart Dungeondraft.",
        )
    return replace(
        identity,
        status="current",
        detail="Authenticated running source and protocol match this package.",
    )


def payload_root():
    """Return the bridge payload from a package or authoritative source tree."""
    packaged = resources.files("battlemap_mcp").joinpath("bridge_payload/battlemap-mcp-bridge")
    if packaged.is_dir():
        return packaged

    return Path(__file__).resolve().parents[2] / "mod" / "battlemap-mcp-bridge"


def skills_payload_root():
    """Return the bundled Codex skill directories and shared references."""
    packaged = resources.files("battlemap_mcp").joinpath("skills_payload")
    if packaged.is_dir():
        return packaged

    return Path(__file__).resolve().parents[2] / "skills"


def default_state_dir() -> Path:
    """Return the platform configuration root, outside Dungeondraft's data."""
    home = Path.home()
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    if sys.platform == "darwin":
        return home / "Library" / "Application Support"
    return Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))


def dungeondraft_data_dir(
    *,
    _platform: str | None = None,
    _home: Path | None = None,
    _appdata: Path | None = None,
) -> Path:
    """Where Dungeondraft keeps its config.ini, its user data and its default mods folder."""
    platform_name = _platform if _platform is not None else sys.platform
    home = _home if _home is not None else Path.home()
    if platform_name.startswith("win"):
        appdata = _appdata or Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        return appdata / "Dungeondraft"
    if platform_name == "darwin":
        return home / "Library" / "Application Support" / "Dungeondraft"
    return home / ".local" / "share" / "Dungeondraft"


def _config_value(config_path: Path, section: str, key: str) -> str | None:
    """One raw value from Dungeondraft's config.ini, or None.

    The file is Godot's ConfigFile format: values are Godot literals, and other
    sections hold multi-line dictionaries that configparser rejects outright,
    so only the one key is read, by hand.
    """
    try:
        text = config_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    current = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]") and "=" not in line:
            current = line[1:-1].strip()
            continue
        if current != section:
            continue
        match = re.match(rf"{re.escape(key)}\s*=\s*(.*)$", line)
        if match:
            return match.group(1).strip()
    return None


def _godot_strings(literal: str) -> list[str]:
    """Every quoted string in a Godot literal, unescaped, in order."""
    return [re.sub(r"\\(.)", r"\1", value) for value in re.findall(r'"((?:[^"\\]|\\.)*)"', literal)]


def config_path_value(config_path: Path, section: str, key: str) -> Path | None:
    """A folder Dungeondraft records as a quoted string, or None when unset."""
    literal = _config_value(config_path, section, key)
    if literal is None or not re.fullmatch(r'"(?:[^"\\]|\\.)*"', literal):
        return None
    (value,) = _godot_strings(literal)
    value = value.strip()
    return Path(value) if value else None


def configured_mods_dir(config_path: Path) -> Path | None:
    """The mods folder Dungeondraft is set to load, read from its own config.ini."""
    return config_path_value(config_path, "Mods", "mods_directory")


def candidate_mods_dirs(
    *,
    _platform: str | None = None,
    _home: Path | None = None,
    _appdata: Path | None = None,
    _program_files: Path | None = None,
) -> list[Path]:
    """Suggest the active Dungeondraft mods directory without creating it.

    The folder Dungeondraft is configured to load always comes first; the
    platform conventions after it are only fallbacks for an unconfigured
    install.
    """
    platform_name = _platform if _platform is not None else sys.platform
    home = _home if _home is not None else Path.home()
    if platform_name.startswith("win"):
        program_files = _program_files or Path(
            os.environ.get("ProgramW6432", os.environ.get("ProgramFiles", r"C:\\Program Files"))
        )
        installed_mods = program_files / "Dungeondraft" / "mods"
        appdata = _appdata or Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        candidates = [appdata / "Dungeondraft" / "mods"]
        if installed_mods.is_dir():
            candidates.insert(0, installed_mods)
    elif platform_name == "darwin":
        candidates = [home / "Library" / "Application Support" / "Dungeondraft" / "mods"]
    else:
        candidates = [home / ".local" / "share" / "Dungeondraft" / "mods"]

    config = (
        dungeondraft_data_dir(_platform=platform_name, _home=home, _appdata=_appdata) / "config.ini"
    )
    configured = configured_mods_dir(config)
    if configured is not None:
        candidates = [configured] + [path for path in candidates if path != configured]
    return candidates


def mods_dir_problem(mods_dir: Path) -> str | None:
    """Why `mods_dir` is not a folder the bridge may be installed into, or None.

    For a caller that cannot vouch for the path, such as an MCP tool whose
    argument comes from the model. Accepted: one of
    candidate_mods_dirs() (it may not exist yet), or an existing folder named
    `mods` or already holding a mod (a folder with a .ddmod file). A relative
    path is always refused: it would resolve against the companion's working
    directory.
    """
    if not mods_dir.is_absolute():
        return f"{mods_dir} is not an absolute path; pass the full path to the mods folder"
    candidates = candidate_mods_dirs()
    if any(_same_path(mods_dir, candidate) for candidate in candidates):
        return None
    try:
        if mods_dir.is_dir() and (
            mods_dir.name.lower() == "mods" or any(mods_dir.glob("*/*.ddmod"))
        ):
            return None
    except OSError:
        pass
    return (
        f"{mods_dir} does not look like a Dungeondraft mods folder (not the configured "
        "one, not named 'mods', and holding no mod). Candidates: "
        + ", ".join(str(path) for path in candidates)
    )


def _same_path(first: Path, second: Path) -> bool:
    try:
        return first.resolve() == second.resolve()
    except (OSError, RuntimeError):
        return first == second


def default_mods_dir() -> Path:
    """Choose the configured directory, or an existing platform fallback."""
    configured = configured_mods_dir(dungeondraft_data_dir() / "config.ini")
    if configured is not None:
        return configured
    candidates = candidate_mods_dirs()
    return next((path for path in candidates if path.is_dir()), candidates[0])


BRIDGE_DIR_NAME = "battlemap-mcp-bridge"


def _bridge_unique_id() -> str | None:
    """The unique_id in this package's manifest, which names the mod to Dungeondraft."""
    try:
        manifest = json.loads(
            Path(str(payload_root())).joinpath("mcp_bridge.ddmod").read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    value = manifest.get("unique_id") if isinstance(manifest, dict) else None
    return value if isinstance(value, str) and value else None


def bridge_copies(mods_dir: Path) -> list[Path]:
    """Every folder directly in mods_dir that holds an Battlemap MCP Bridge, whatever its name.

    Dungeondraft identifies a mod by its manifest's unique_id, never by the
    folder. Looking only for this package's folder name called a bridge
    missing when it sat under a development name, and missed a second copy
    loading beside it. This package's folder name sorts first.
    """
    unique_id = _bridge_unique_id()
    found: list[Path] = []
    try:
        folders = sorted(path for path in mods_dir.iterdir() if path.is_dir())
    except OSError:
        folders = []
    for folder in folders:
        if folder.name == BRIDGE_DIR_NAME:
            found.append(folder)
            continue
        if unique_id is None:
            continue
        try:
            manifests = list(folder.glob("*.ddmod"))
        except OSError:
            continue
        for manifest in manifests:
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            if isinstance(data, dict) and data.get("unique_id") == unique_id:
                found.append(folder)
                break
    return sorted(found, key=lambda path: (path.name != BRIDGE_DIR_NAME, path.name))


def codex_skills_dir() -> Path:
    """Return Codex's user-scoped skill directory without creating it."""
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    return codex_home / "skills"


def opencode_skills_dir() -> Path:
    """Return OpenCode's user skills directory without creating it."""
    return Path.home() / ".config" / "opencode" / "skills"


def claude_code_skills_dir() -> Path:
    """Return Claude Code's user skills directory without creating it."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "skills"


def inspect_skills(destination: Path) -> dict[str, str]:
    """Compare every bundled file, including shared references, without writing."""
    source = Path(skills_payload_root())
    return {
        directory.name: _skill_state(directory, destination / directory.name)
        for directory in sorted(path for path in source.iterdir() if path.is_dir())
    }


def _skill_state(directory: Path, target: Path) -> str:
    """Compare one bundled skill folder with an installed copy."""
    try:
        files = [path for path in directory.rglob("*") if path.is_file()]
        if not target.is_dir() or any(
            not (target / path.relative_to(directory)).is_file() for path in files
        ):
            return "missing or incomplete"
        if any(
            _content_digest(path) != _content_digest(target / path.relative_to(directory))
            for path in files
        ):
            return "differs from bundled version"
        return "current"
    except OSError:
        return "unreadable"


def plan_install(mods_dir: Path, now: datetime, *, state_dir: Path) -> InstallPlan:
    """Describe a fresh bridge installation without touching the filesystem."""
    destination = mods_dir / BRIDGE_DIR_NAME
    requires_force = destination.exists()
    # Old in-folder backups are moved out by every install anyway.
    others = tuple(
        path
        for path in bridge_copies(mods_dir)
        if path != destination and not path.name.startswith(f"{BRIDGE_DIR_NAME}.backup-")
    )
    actions: tuple[str, ...] = (
        ("replace existing bridge",) if requires_force else ("install bridge",)
    )
    actions += tuple(
        f"another Battlemap MCP Bridge copy is at {path}: Dungeondraft loads it too unless moved"
        for path in others
    )
    older = downgrade(destination)
    if older:
        actions = (older, *actions)
    return InstallPlan(
        destination=destination,
        actions=actions,
        requires_force=requires_force,
        now=now,
        records_path=state_dir / "battlemap-mcp" / "installs.json",
        other_copies=others,
    )


def newer_installed_bridge(destination: Path, than: str) -> str | None:
    """The bridge version installed at `destination` when it is newer than `than`."""
    try:
        installed = _bridge_version(destination)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    found, own = parse_version(installed), parse_version(than)
    return installed if found and own and found > own else None


def downgrade(destination: Path) -> str | None:
    """Words for replacing a NEWER installed bridge with this package's, or None.

    An update can install the next release's mod while chats still run the
    older companion; that companion must never put its own older mod back
    without saying so.
    """
    try:
        own = _bridge_version(Path(str(payload_root())))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    installed = newer_installed_bridge(destination, own)
    if installed is None:
        return None
    return (
        f"DOWNGRADE: the installed bridge is version {installed}, newer than this "
        f"companion's {own}; this would replace it with the older one. If an update "
        "set up a newer companion, start a new chat to use it instead"
    )


def other_copy_backups(plan: InstallPlan) -> tuple[tuple[Path, Path], ...]:
    return tuple(
        (path, _free_path(_state_backups_dir(plan) / f"{path.name}.backup-{_stamp(plan)}"))
        for path in plan.other_copies
    )


def _free_path(path: Path) -> Path:
    candidate, n = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.name}-{n}")
        n += 1
    return candidate


def _can_remove(path: Path) -> bool:
    for folder in (path.parent, path):
        probe = folder / f".battlemap-mcp-probe-{secrets.token_hex(8)}"
        try:
            handle = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except OSError:
            return False
        os.close(handle)
        try:
            os.unlink(probe)
        except OSError:
            return False
    return True


def _restore_changed(backup: Path, original: Path) -> None:
    for source in sorted(backup.rglob("*")):
        target = original / source.relative_to(backup)
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif not target.is_file() or (
            hashlib.sha256(target.read_bytes()).digest()
            != hashlib.sha256(source.read_bytes()).digest()
        ):
            target.parent.mkdir(parents=True, exist_ok=True)
            copy2(source, target)


def _state_backups_dir(plan: InstallPlan) -> Path:
    return plan.records_path.parent / "backups" / _destination_token(plan.destination)


def _stamp(plan: InstallPlan | datetime) -> str:
    """The UTC stamp every backup and set-aside name carries."""
    now = plan if isinstance(plan, datetime) else plan.now
    return now.strftime("%Y%m%dT%H%M%SZ")


def _is_link(path: Path) -> bool:
    is_junction = getattr(path, "is_junction", None)
    return path.is_symlink() or bool(is_junction and is_junction())


def _refuse_linked_bridge(destination: Path) -> None:
    """Never replace or remove a bridge folder that is a link.

    A development checkout linked in as the bridge folder is deliberate, and
    rmtree on a link fails opaquely after the backup is made. Only the
    bridge folder's own path is checked: a mods folder that is itself a link
    installs normally.
    """
    if _is_link(destination):
        raise InstallConflictError(
            f"The bridge folder {destination} is a link (a development checkout?), "
            "which the installer does not replace or remove. Remove the link itself "
            "by hand if you want an installed copy; the folder it points to is not "
            "affected. Nothing was changed."
        )


def apply_install(
    plan: InstallPlan, *, force: bool, move_other_copies: bool = False
) -> InstallResult:
    """Copy the bridge payload while keeping backups outside Dungeondraft's mods folder.

    With move_other_copies, every other bridge copy the plan found is backed
    up beside the replaced one and removed from the mods folder in the same
    transaction, so Dungeondraft loads one bridge. Nothing is deleted.
    """
    _refuse_linked_bridge(plan.destination)
    backup_destination = None
    legacy_backups = tuple(
        sorted(plan.destination.parent.glob(f"{plan.destination.name}.backup-*"))
    )
    state_backups_dir = _state_backups_dir(plan)
    legacy_destinations = tuple(state_backups_dir / backup.name for backup in legacy_backups)
    if any(destination.exists() for destination in legacy_destinations):
        raise InstallConflictError(
            "A bridge backup already exists in the installer state directory"
        )
    moved = other_copy_backups(plan) if move_other_copies else ()
    links = [str(original) for original, _ in moved if _is_link(original)]
    if links:
        # Following a link would back up and delete the folder it points to.
        raise InstallConflictError(
            "These bridge copies are links, which the installer does not move: "
            + ", ".join(links)
            + ". Remove the link itself by hand; the folder it points to is not affected."
        )
    protected = [str(original) for original, _ in moved if not _can_remove(original)]
    if protected:
        raise InstallConflictError(
            "These bridge copies are in a folder this account cannot change, such as "
            "Program Files: " + ", ".join(protected) + ". Moving them needs an "
            "administrator: delete or move them by hand from an administrator "
            "prompt, or install without move_other_copies. Nothing was changed."
        )

    if plan.destination.exists():
        if not force:
            raise InstallConflictError("Existing bridge requires --force to replace")

        backup_destination = _free_path(
            state_backups_dir / f"{plan.destination.name}.backup-{_stamp(plan)}"
        )

    # Stage outside mod discovery before moving any existing installation.
    plan.records_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="bridge-stage-", dir=plan.records_path.parent
    ) as staging:
        staged = Path(staging) / "payload"
        copytree(Path(payload_root()), staged)
        restoring: list[tuple[Path, Path]] = []
        owned_backups: list[tuple[Path, Path]] = []
        source_mutation_started = False
        destination_removal_started = False
        destination_removed = False
        installed = False
        try:
            if legacy_backups or moved or backup_destination is not None:
                state_backups_dir.mkdir(parents=True, exist_ok=True)
            pairs = list(zip(legacy_backups, legacy_destinations, strict=True))
            pairs.extend(moved)
            if backup_destination is not None:
                pairs.append((plan.destination, backup_destination))
            # Verify every backup before deleting anything, including across volumes.
            for original, backup in pairs:
                backup.mkdir()
                owned_backups.append((original, backup))
                copytree(original, backup, dirs_exist_ok=True)
                if _file_hashes(original) != _file_hashes(backup):
                    raise OSError(f"Backup verification failed: {backup}")
            for original, backup in pairs:
                source_mutation_started = True
                if original == plan.destination:
                    destination_removal_started = True
                else:
                    restoring.append((original, backup))
                rmtree(original)
                if original == plan.destination:
                    destination_removed = True
            plan.destination.parent.mkdir(parents=True, exist_ok=True)
            # Only clean up a destination we exclusively created.
            plan.destination.mkdir()
            installed = True
            copytree(staged, plan.destination, dirs_exist_ok=True)
            _record_install(plan)
        except Exception as exc:
            if not source_mutation_started:
                # Only discard backups exclusively claimed by this transaction.
                for _, backup in reversed(owned_backups):
                    rmtree(backup)
                if installed and plan.destination.exists():
                    rmtree(plan.destination)
                raise
            if installed and plan.destination.exists():
                rmtree(plan.destination)
            if destination_removal_started and backup_destination is not None:
                if installed or not destination_removed or not plan.destination.exists():
                    _restore_changed(backup_destination, plan.destination)
            for original, backup in reversed(restoring):
                _restore_changed(backup, original)
            # Include prepared legacy copies whose removal was never reached.
            # A failed restore above leaves every recovery copy intact.
            for original, backup in reversed(owned_backups):
                if original == plan.destination and destination_removal_started:
                    continue
                if _file_hashes(original) != _file_hashes(backup):
                    raise OSError(f"Backup restoration verification failed: {backup}") from exc
                rmtree(backup)
            raise
    return InstallResult(
        changed=True,
        destination=plan.destination,
        backup_destination=backup_destination,
        moved_copies=moved,
    )


def plan_codex_skills_install(destination: Path, now: datetime) -> CodexSkillsInstallPlan:
    """Describe copying the complete bundled skill set without mutating Codex."""
    source_directories = tuple(
        sorted(path for path in Path(skills_payload_root()).iterdir() if path.is_dir())
    )
    return CodexSkillsInstallPlan(
        destination=destination,
        source_directories=source_directories,
        now=now,
    )


def apply_codex_skills_install(
    plan: CodexSkillsInstallPlan, *, force: bool
) -> CodexSkillsInstallResult:
    """Copy bundled skills, preserving replacements outside Codex's skill discovery path."""
    destinations = tuple(plan.destination / source.name for source in plan.source_directories)
    selected = tuple(
        (source, destination)
        for source, destination in zip(plan.source_directories, destinations, strict=True)
        if force or not destination.exists()
    )
    existing_destinations = tuple(
        destination for _, destination in selected if destination.exists()
    )
    backups_dir = plan.destination.parent / "backups" / "battlemap-mcp"
    backups = tuple(
        backups_dir / f"{destination.name}.backup-{_stamp(plan.now)}"
        for destination in existing_destinations
    )
    legacy_backups = tuple(
        backup
        for source in plan.source_directories
        for backup in sorted(plan.destination.glob(f"{source.name}.backup-*"))
    )
    legacy_destinations = tuple(backups_dir / backup.name for backup in legacy_backups)
    if any(backup.exists() for backup in (*backups, *legacy_destinations)):
        raise InstallConflictError("A skill backup already exists")

    if legacy_backups or backups:
        backups_dir.mkdir(parents=True, exist_ok=True)
    for legacy_backup, backup in zip(legacy_backups, legacy_destinations, strict=True):
        move(str(legacy_backup), str(backup))
    for destination, backup in zip(existing_destinations, backups, strict=True):
        move(str(destination), str(backup))
    for source, destination in selected:
        copytree(source, destination)

    kept = tuple(
        destination
        for source, destination in zip(plan.source_directories, destinations, strict=True)
        if (source, destination) not in selected and _skill_state(source, destination) != "current"
    )
    return CodexSkillsInstallResult(
        destination=plan.destination,
        installed=tuple(destination for _, destination in selected),
        backups=backups,
        kept=kept,
    )


def doctor(mods_dir: Path, *, state_dir: Path, _payload: Path | None = None) -> DoctorReport:
    """Report whether a bridge is present, current, and untouched.

    A copy under another folder name is still the bridge: Dungeondraft goes
    by the manifest's unique_id, and a dev checkout or a hand-extracted ZIP
    rarely carries this package's folder name.
    """
    copies = bridge_copies(mods_dir)
    if not copies:
        return DoctorReport(
            destination=mods_dir / BRIDGE_DIR_NAME,
            status="missing",
            recommended_action="Run battlemap-mcp install to install the bridge.",
        )
    report = _doctor_copy(copies[0], state_dir=state_dir, payload=_payload)
    if len(copies) == 1:
        return report
    others = tuple(copies[1:])
    return replace(
        report,
        other_copies=others,
        recommended_action=(
            f"{report.recommended_action} This folder holds {len(copies)} Battlemap MCP Bridge "
            f"copies ({', '.join(path.name for path in copies)}); keep only one, then "
            "restart Dungeondraft."
        ),
    )


def _doctor_copy(destination: Path, *, state_dir: Path, payload: Path | None) -> DoctorReport:
    """The health of one bridge folder: current, recorded, edited or older."""

    installed = _file_hashes(destination)
    # Line endings are ignored, as the live identity check does: v1.0.0's
    # Windows companion bundled a CRLF payload while the mod ZIP was LF.
    installed_content = _content_hashes(destination)
    expected_content = _content_hashes(
        Path(str(payload if payload is not None else payload_root()))
    )
    current = bool(expected_content) and all(
        installed_content.get(name) == digest for name, digest in expected_content.items()
    )

    records_path = state_dir / "battlemap-mcp" / "installs.json"
    records = _load_records(records_path)
    expected = next(
        (
            entry
            for entry in records["installs"]
            if entry.get("destination") == str(destination.resolve())
        ),
        None,
    )
    if expected is None:
        if current:
            # A copy this installer did not make but that IS this package's
            # bridge — a development checkout linked into the mods folder.
            return DoctorReport(
                destination=destination,
                status="healthy",
                recommended_action=(
                    "Matches this package (not installed by this tool). Restart "
                    "Dungeondraft to load any change."
                ),
            )
        return DoctorReport(
            destination=destination,
            status="unknown",
            recommended_action="Review the bridge, then rerun install with --force to replace it.",
        )

    if expected.get("files") == installed:
        if current:
            return DoctorReport(
                destination=destination,
                status="healthy",
                recommended_action="Start Dungeondraft, open a map, and enable the bridge mod.",
            )
        return DoctorReport(
            destination=destination,
            status="outdated",
            recommended_action=(
                "An unmodified install of an older bridge. Rerun battlemap-mcp "
                "install --force to update it, then restart Dungeondraft."
            ),
        )

    return DoctorReport(
        destination=destination,
        status="modified",
        recommended_action="Review local changes, then rerun install with --force to replace it.",
    )


def uninstall(mods_dir: Path, *, state_dir: Path) -> InstallResult:
    """Remove only an unchanged bridge directory recorded by this installer."""
    destination = mods_dir / BRIDGE_DIR_NAME
    _refuse_linked_bridge(destination)
    records_path = state_dir / "battlemap-mcp" / "installs.json"
    records = _load_records(records_path)
    destination_text = str(destination.resolve())
    expected = next(
        (entry for entry in records["installs"] if entry.get("destination") == destination_text),
        None,
    )
    if (
        not destination.is_dir()
        or expected is None
        or expected.get("files") != _file_hashes(destination)
    ):
        return InstallResult(False, destination, None)

    rmtree(destination)
    records["installs"] = [
        entry for entry in records["installs"] if entry.get("destination") != destination_text
    ]
    _write_records(records_path, records)
    return InstallResult(True, destination, None)


def _record_install(plan: InstallPlan) -> None:
    """Persist the payload identity outside Dungeondraft's mod directory."""
    records = _load_records(plan.records_path, set_aside=plan.now)
    entry = {
        "destination": str(plan.destination.resolve()),
        "bridge_version": _bridge_version(plan.destination),
        "protocol": PROTOCOL_VERSION,
        "files": _file_hashes(plan.destination),
    }
    installs = [
        saved for saved in records["installs"] if saved.get("destination") != entry["destination"]
    ]
    installs.append(entry)
    records["installs"] = installs

    _write_records(plan.records_path, records)


def _load_records(records_path: Path, *, set_aside: datetime | None = None) -> dict[str, Any]:
    """Load saved installation ownership records, or initialise their shape.

    A truncated or hand-edited file reads as no records: it used to
    roll back every install and make uninstall raise. Reading never changes
    it; a caller about to write passes `set_aside`, and the bad file is kept
    beside it as installs.json.corrupt-<stamp> rather than overwritten.
    """
    empty: dict[str, Any] = {"schema": 1, "installs": []}
    if not records_path.is_file():
        return empty
    try:
        records = json.loads(records_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        records = None
    if (
        isinstance(records, dict)
        and isinstance(records.get("installs"), list)
        and all(isinstance(entry, dict) for entry in records["installs"])
    ):
        return records
    if set_aside is not None:
        aside = _free_path(
            records_path.with_name(f"{records_path.name}.corrupt-{_stamp(set_aside)}")
        )
        records_path.replace(aside)
    return empty


def _write_records(records_path: Path, records: dict[str, Any]) -> None:
    """Write installer state after its target directory is known to be safe."""
    records_path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=records_path.parent, prefix=".installs-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(records, indent=2, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, records_path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _bridge_version(destination: Path) -> str:
    """Read the bridge version from its Dungeondraft manifest."""
    manifest = json.loads(destination.joinpath("mcp_bridge.ddmod").read_text(encoding="utf-8"))
    return str(manifest["version"])


def _file_hashes(directory: Path) -> dict[str, str]:
    """Return SHA-256 checksums keyed by safe, relative payload paths."""
    hashes: dict[str, str] = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            hashes[str(path.relative_to(directory))] = digest
    return hashes


def _content_digest(path: Path) -> str:
    """Hash a payload file without its CRs, so a CRLF copy matches its LF source."""
    return hashlib.sha256(path.read_bytes().replace(b"\r", b"")).hexdigest()


def _content_hashes(directory: Path) -> dict[str, str]:
    """Like _file_hashes, but line-ending-insensitive; for "same version?" only.

    Install records keep exact bytes, so an edit is still an edit.
    """
    return {
        str(path.relative_to(directory)): _content_digest(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _destination_token(destination: Path) -> str:
    """Return a stable identifier so different mod directories cannot collide in state."""
    return hashlib.sha256(str(destination.resolve()).encode("utf-8")).hexdigest()[:12]


# Around an install another process runs (an update's staged companion), which
# can be cut off half way: kept so the mod folder ends complete or as it was.


@dataclass(frozen=True)
class BridgeSnapshot:
    destination: Path
    copy: Path | None  # None: there was no bridge folder (or it is a link, never touched)
    hashes: dict[str, str]


def snapshot_bridge(mods_dir: Path) -> BridgeSnapshot:
    destination = mods_dir / BRIDGE_DIR_NAME
    if _is_link(destination) or not destination.is_dir():
        return BridgeSnapshot(destination, None, {})
    backups = default_state_dir() / "battlemap-mcp" / "backups" / _destination_token(destination)
    backups.mkdir(parents=True, exist_ok=True)
    copy = Path(tempfile.mkdtemp(prefix="before-update-", dir=backups)) / BRIDGE_DIR_NAME
    hashes = _file_hashes(destination)
    copytree(destination, copy)
    if _file_hashes(copy) != hashes:
        rmtree(copy.parent, ignore_errors=True)
        raise OSError("the copy of the current mod did not match it")
    return BridgeSnapshot(destination, copy, hashes)


def put_back(snapshot: BridgeSnapshot) -> str:
    """After an install that failed or was cut off: "unchanged", "restored" or "damaged"."""
    destination = snapshot.destination
    if _is_link(destination):
        return "unchanged"
    if snapshot.copy is None:
        # There was none: a partial new bridge would break Dungeondraft's next start.
        if destination.exists():
            rmtree(destination, ignore_errors=True)
        return "damaged" if destination.exists() else "unchanged"
    if destination.is_dir() and _file_hashes(destination) == snapshot.hashes:
        return "unchanged"
    # Only what changed is rewritten: a full rmtree failed on protected Windows files.
    _restore_changed(snapshot.copy, destination)
    for extra in sorted(destination.rglob("*"), reverse=True):
        if str(extra.relative_to(destination)) not in snapshot.hashes and extra.is_file():
            extra.unlink()
    return "restored" if _file_hashes(destination) == snapshot.hashes else "damaged"


def discard_snapshot(snapshot: BridgeSnapshot) -> None:
    if snapshot.copy is not None:
        rmtree(snapshot.copy.parent, ignore_errors=True)
