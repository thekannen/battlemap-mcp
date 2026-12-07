"""One-step update of the companion, for the update_companion tool and `update` command.

"Ask, then stage": a preview says what is available and asks nothing of the
network beyond the daily release check and the release's signed manifest.
Only `confirm=True` downloads, verifies and unpacks the new version beside
this one (`update_staging.stage`). Nothing running is replaced: the new
version starts with the next chat, and the mod with the next Dungeondraft
restart. Every location is built in (`updates.PROJECT_URL`); nothing here
takes a URL, a version or a path from its caller.

Each reply carries `tell_user`, the plain words the assistant should pass on,
and `next`, what the assistant does after that.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__, installer, signed_manifest, update_staging, updates
from .bridge_client import PROTOCOL_VERSION
from .safe_fetch import FetchError
from .signed_manifest import NotVerified

BRIDGE_TIMEOUT = 60.0  # the install preview
# A real install copies the mod; cut off half way it would leave a broken one.
BRIDGE_INSTALL_TIMEOUT = 300.0

# "Ask, then stage", enforced in this process: a confirm is accepted only for
# a version whose preview this process returned, and a bridge install only
# for a staged version whose install preview it returned. Otherwise the
# preview comes back instead, so the flow carries on with the user asked.
_previewed: set[str] = set()
_bridge_previewed: set[str] = set()

_KEEP = "Nothing was installed, and the version you have keeps working."

# What the user is told when a stage is refused, by reason.
_REFUSED = {
    "bad_signature": (
        "The update's signed list of files did not pass its signature check. "
        f"{_KEEP} Do not download this release by hand from the same place; "
        "please report it to the project."
    ),
    "rollback": (
        "The release offered is older than one this computer has already verified, "
        f"which is what replaying an old release looks like. {_KEEP}"
    ),
    "version_mismatch": (
        "The release's signed list of files names a different version than the "
        f"release itself. {_KEEP} Please report it to the project."
    ),
    "hash_mismatch": (
        "The downloaded file did not match the size or checksum in the signed list "
        f"of files, so it was deleted. {_KEEP} Try again later; if it happens again, "
        "please report it to the project."
    ),
    "too_large": f"The download was larger than the signed list of files allows. {_KEEP}",
    **dict.fromkeys(
        # The connection, not the files: closed early, or sent somewhere unexpected.
        ("network_error", "http_error", "truncated", "too_many_redirects", "url_not_allowed"),
        f"The update could not be downloaded. {_KEEP} Try again later.",
    ),
    "launcher_changed": (
        "This release replaces the program that starts the companion on Windows, which "
        f"an update from here never does. {_KEEP} To get this release, download it "
        f"from {updates.RELEASES_URL} and replace the companion folder by hand, this once."
    ),
    "busy": "Another chat is installing this update right now. Try again in a minute.",
    "floor_busy": "Another chat is installing an update right now. Try again in a minute.",
    "floor_unreadable": (
        "The record of updates this computer has already verified could not be read, so "
        f"nothing new can be checked against it. {_KEEP}"
    ),
    "previously_failed": (
        "This version was installed before and did not start, so it will not be "
        "installed again. The version you have keeps working; wait for a fixed release."
    ),
    "self_check_failed": (
        "The new version did not start in a test run, so it was removed. " + _KEEP
    ),
    "no_archive_for_platform": (f"This release has no download for this computer. {_KEEP}"),
    "unsupported_platform": f"No release is built for this computer. {_KEEP}",
    "not_newer": "This computer already has this version or a newer one.",
    "disk_full": f"The disk is full, so the update could not be unpacked. {_KEEP}",
    "not_writable": (
        "The companion's folder cannot be written to, so the update could not be set "
        f"up beside it. {_KEEP} Moving the companion folder somewhere you own, such as "
        "your home folder, and running its Connect file again lets updates work."
    ),
    "io_error": f"The update could not be written to disk. {_KEEP} Try again later.",
    "no_production_key": _KEEP,
    "created_in_future": (
        "The update's signed list of files is dated more than a day ahead of this "
        f"computer's clock, which usually means the clock is wrong. {_KEEP} Check the "
        "date and time, then try again."
    ),
    "no_trusted_signature": (
        "The update's signed list of files was not signed with a key this version "
        f"knows. {_KEEP} That happens when this version is several releases old: "
        f"download the latest release by hand from {updates.RELEASES_URL}. If you "
        "updated recently, please report it to the project."
    ),
    **dict.fromkeys(
        # Something on this computer, not in the release.
        ("internal_error", "bad_trusted_key", "target_exists"),
        f"The update could not be checked on this computer. {_KEEP} Try again later; "
        f"if it keeps happening, download the release by hand from {updates.RELEASES_URL}.",
    ),
    "staged_copy_changed": (
        "This version is already set up here, but its files no longer match what was "
        f"checked when it was downloaded, so it was left alone. {_KEEP} To get it, "
        f"download the release by hand from {updates.RELEASES_URL}."
    ),
}
# A version set aside because its staged files went, not because it failed to start.
_FILES_WENT = {
    "staged_copy_missing": "gone missing",
    "staged_copy_changed": "have changed",
}
_MALFORMED = (
    "The update's files were not what the signed list describes. "
    f"{_KEEP} Please report it to the project."
)


def _refused(reason: str) -> str:
    for prefix, text in _REFUSED.items():
        if reason == prefix or reason.startswith(f"{prefix}:"):
            return text
    return _MALFORMED


# Why a staged version was set aside, in the user's words.
_SET_ASIDE = {
    "rolled_back": "it did not finish starting after three tries",
    "staged_copy_changed": "its files changed after it was set up",
    "staged_copy_missing": "its files are missing",
}


def _previous(pointer: dict[str, Any] | None) -> str | None:
    """A staged version that never started, said plainly."""
    if not pointer or "failure" not in pointer:
        return None
    why = _SET_ASIDE.get(pointer["failure"], "it did not start properly")
    said = (
        f"An earlier update to {pointer.get('set_aside', pointer['version'])} was set aside "
        f"because {why}; this chat runs {__version__}."
    )
    newer_mod = _installed_newer_bridge()
    if newer_mod:
        said += (
            f" The Dungeondraft mod from {newer_mod} is still installed. It speaks this "
            "version's protocol, so it keeps working; to go back to this version's own "
            "mod, ask me to install the bridge, which will say it is a downgrade."
        )
    return said


def _installed_newer_bridge() -> str | None:
    """The installed mod's version when it is newer than this companion, else None."""
    mods_dir, _ = _bridge_target()
    return installer.newer_installed_bridge(mods_dir / installer.BRIDGE_DIR_NAME, __version__)


def _base(channel: str) -> dict[str, Any]:
    reply: dict[str, Any] = {"installed": __version__, "channel": channel, "changed": False}
    pointer = update_staging.pointer_status()
    if pointer:
        reply["staged"] = pointer
        previous = _previous(pointer)
        if previous:
            reply["previous_attempt"] = previous
    return reply


def _say(reply: dict[str, Any], state: str, tell_user: str, next_step: str) -> dict[str, Any]:
    before = [reply.get(k) for k in ("asked_anyway", "previous_attempt")]
    reply["state"] = state
    reply["tell_user"] = " ".join([*(b for b in before if b), tell_user])
    reply["next"] = next_step
    return reply


def _refuse(reply: dict[str, Any], reason: str) -> dict[str, Any]:
    reply["refused"] = reason
    return _say(reply, "refused", _refused(reason), "Pass this on.")


def cleanup_words(cleanup: update_staging.Cleanup) -> str | None:
    """Old versions a stage removed or had to leave, in the user's words."""
    said = []
    if cleanup.removed:
        plural = "s" if len(cleanup.removed) > 1 else ""
        said.append(
            f"I also removed {len(cleanup.removed)} older downloaded version{plural} "
            f"({', '.join(cleanup.removed)}) that nothing uses any more, freeing about "
            f"{max(cleanup.freed_mb, 0.1):.1f} MB."
        )
    if cleanup.left:
        said.append(
            f"Older version {', '.join(cleanup.left)} could not be removed yet, most likely "
            "because a chat is still using it; it is removed at a later update."
        )
    return " ".join(said) or None


def bridge_compatible(manifest: signed_manifest.Manifest) -> bool:
    """Whether chats still on this companion can talk to the new release's bridge.

    The bridge accepts exactly one protocol, so the new bridge may go in at
    staging only when it speaks this companion's.
    """
    return manifest.minimum_protocol == PROTOCOL_VERSION


def _bridge_target() -> tuple[Path, str]:
    """Where the new mod goes, and how that folder was chosen, in the user's words.

    The folder the running bridge was loaded from (its authenticated ping's
    `bridge_root`) when Dungeondraft is running with it; otherwise the mods
    folder in Dungeondraft's settings. The two differ when a copy is loaded
    from elsewhere, and installing beside it would leave the old one loading.
    """
    identity = installer.live_bridge_identity()
    if identity.bridge_root:
        return (
            Path(identity.bridge_root).parent,
            "the folder the running mod was loaded from",
        )
    return installer.default_mods_dir(), "the mods folder in Dungeondraft's settings"


def _run_bridge_install(executable: Path, apply: bool) -> dict[str, Any]:
    """The staged version's own `install`, so the bridge comes from the same release.

    A real install is guarded: the current mod is copied first, and if the
    install fails or is cut off, the folder is put back as it was.
    """
    mods_dir, chosen = _bridge_target()
    reply: dict[str, Any] = {"mods_dir": str(mods_dir), "mods_dir_is": chosen}
    command = [str(executable), "install", "--mods-dir", str(mods_dir)]
    command += ["--force", "--yes"] if apply else ["--dry-run"]
    snapshot = None
    if apply:
        try:
            snapshot = installer.snapshot_bridge(mods_dir)
        except (OSError, installer.InstallConflictError) as error:
            return {
                **reply,
                "ok": False,
                "mod": "unchanged",
                "error": f"the current mod could not be backed up first ({type(error).__name__})",
            }
    update_staging._reset_dll_directory()
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=BRIDGE_INSTALL_TIMEOUT if apply else BRIDGE_TIMEOUT,
            env=update_staging.child_environment(),
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as error:
        reply.update(ok=False, error=type(error).__name__)
    else:
        lines = [line for line in (result.stdout or "").splitlines() if line.strip()]
        reply.update(ok=result.returncode == 0, output=lines[-20:])
        if result.returncode != 0:
            reply["error"] = (result.stderr or "").strip()[-500:] or f"exit {result.returncode}"
    if snapshot is None:
        return reply
    if not reply["ok"]:
        try:
            reply["mod"] = installer.put_back(snapshot)
        except OSError:
            reply["mod"] = "damaged"
    if reply.get("mod") == "damaged" and snapshot.copy is not None:
        reply["previous_mod_copy"] = str(snapshot.copy)  # kept for the user
    else:
        installer.discard_snapshot(snapshot)
    return reply


_MOD_STATE = {
    "unchanged": "The mod folder is unchanged, so the current mod keeps loading.",
    "restored": "The mod folder was put back exactly as it was before.",
}


def _mod_failure(bridge: dict[str, Any]) -> str:
    said = f"The Dungeondraft mod could not be installed: {bridge.get('error')}."
    state = bridge.get("mod")
    if state in _MOD_STATE:
        return f"{said} {_MOD_STATE[state]}"
    copy = bridge.get("previous_mod_copy")
    return (
        f"{said} The mod folder in {bridge.get('mods_dir')} may be incomplete. Before "
        "starting Dungeondraft again, delete its battlemap-mcp-bridge folder"
        + (f" and copy back the previous mod from {copy}" if copy else "")
        + "."
    )


def update(*, confirm: bool = False, install_bridge: bool = False) -> dict[str, Any]:
    """The update_companion tool: preview, or with `confirm`, stage the latest release.

    With Check for updates off it makes no request at all: a model must not
    cause network traffic the user turned off. Never raises for a refusal.
    """
    return _update(confirm, install_bridge, typed=False)


def update_typed(*, confirm: bool = False, install_bridge: bool = False) -> dict[str, Any]:
    """The `update` command the user typed in a terminal (`cli._update`).

    Typing it is the user's own explicit act, so it goes ahead while the
    panel's Check for updates is off, once, saying so; it changes no setting
    and starts no background check. An explicitly set environment variable
    still wins, as it does for every setting (`user_settings`). Only the
    command line calls this; no tool argument reaches it.
    """
    return _update(confirm, install_bridge, typed=True)


def _update(confirm: bool, install_bridge: bool, *, typed: bool) -> dict[str, Any]:
    channel = updates.install_channel()
    reply = _base(channel)
    off = updates.disabled_by()
    if off and (not typed or off == "environment"):
        if typed:
            words = (
                f"Update checks are turned off by {updates.OPT_OUT}=0 in this environment, "
                "which applies to typed commands too, so I did not look for a new "
                f"version. Unset {updates.OPT_OUT} to update this way."
            )
        else:
            words = (
                "Update checks are turned off (the Check for updates setting in "
                f"Dungeondraft's Battlemap MCP Bridge panel, or {updates.OPT_OUT}=0), so I cannot "
                "look for a new version. Turn it on to update this way, or type "
                f"`{signed_manifest.PRODUCT} update` in a terminal yourself."
            )
        return _say(
            reply,
            "disabled",
            words,
            "Pass this on; do not run that command or try another way to download yourself.",
        )
    if off and not confirm:
        # Said once, with the preview; the yes that follows needs no repeat.
        reply["asked_anyway"] = (
            "Automatic update checks are off (the Check for updates setting), so this "
            "one check is made because you asked; the setting stays off."
        )
    # A preview is the user asking: check now. The yes that follows reuses the
    # version the preview just cached, which is the one it showed them.
    latest = updates.latest(fresh=not confirm)
    if latest is None:
        return _say(
            reply,
            "unavailable",
            "I could not reach the release page to look for a new version. "
            "Nothing changed; try again later.",
            "Pass this on.",
        )
    reply["latest"] = latest
    found = updates.notice(__version__, latest, channel)
    if found is None:
        return _say(
            reply, "current", f"You have the latest version ({__version__}).", "Pass this on."
        )
    if update_staging.set_aside(latest):
        went = _FILES_WENT.get((reply.get("staged") or {}).get("failure", ""))
        if went is None:
            return _refuse(reply, "previously_failed")
        # Refused the same way; only "did not start" would be untrue.
        reply["refused"] = "previously_failed"
        return _say(
            reply,
            "refused",
            f"Its files in the companion's versions folder {went} since it was set up "
            "(antivirus or a cleanup can do that), so it is not installed again from "
            f"here. {_KEEP} To get version {latest}, download it by hand from "
            f"{updates.RELEASES_URL} and replace the companion folder, or update "
            "when the next release is out.",
            "Pass this on.",
        )
    if not confirm and (reply.get("staged") or {}).get("version") == latest:
        return _say(
            reply,
            "ready",
            f"Version {latest} is already downloaded and ready. Start a new chat (or "
            "restart your AI client) to use it.",
            "Pass this on.",
        )
    if not update_staging.stageable(channel):
        return _say(
            reply,
            "update_elsewhere",
            update_staging.advice(channel, latest),
            "Pass these steps on; this install updates through its own tool, not here.",
        )
    if not signed_manifest.production_key_configured():
        return _say(
            reply,
            "manual",
            found["message"],
            "Pass these steps on: this build cannot verify a download itself.",
        )
    try:
        manifest = update_staging.fetch_release_manifest(latest)
    except (NotVerified, FetchError) as error:
        return _refuse(reply, error.reason)
    name = update_staging.archive_name(manifest.version)
    archive = manifest.file(name) if name else None
    if archive is not None:
        reply["download_mb"] = round(archive.size / 1_000_000, 1)
    reply["bridge_at_staging"] = compatible = bridge_compatible(manifest)
    if confirm and latest not in _previewed:
        reply["confirm_refused"] = "the user has not been shown the preview yet"
        confirm = False
    if not confirm:
        _previewed.add(latest)
        size = f" (about {reply['download_mb']} MB)" if archive is not None else ""
        return _say(
            reply,
            "available",
            f"Version {latest} is available; you have {__version__}. If you agree, I "
            f"will download it{size}, check its signature, and set it up beside this "
            "version. Nothing running is replaced, and it starts with your next chat.",
            "Ask the user. Only on their yes, call update_companion(confirm=true).",
        )
    try:
        staged = update_staging.stage(manifest)
    except update_staging.StageError as error:
        return _refuse(reply, error.reason)
    except OSError:
        # stage() turns its own into StageError; this is only the last line.
        return _refuse(reply, "io_error")
    reply["changed"] = not staged.reused
    reply["staged_version"] = staged.version
    # As it is now: `_base` read it before this stage.
    pointer = update_staging.pointer_status()
    if pointer:
        reply["staged"] = pointer
    tidied = cleanup_words(staged.cleanup)
    if tidied:
        reply["cleanup"] = {
            "removed": list(staged.cleanup.removed),
            "freed_mb": staged.cleanup.freed_mb,
            "left": list(staged.cleanup.left),
        }
    if not compatible:
        reply["bridge"] = {"installed": False, "when": "after the new version starts"}
        mod, next_step = (
            "Its Dungeondraft mod speaks a newer protocol, so keep the current mod until "
            "then: in the new chat, ask me to install the bridge, then restart Dungeondraft.",
            "Pass this on. Do not install the bridge from this chat.",
        )
    else:
        if install_bridge and staged.version not in _bridge_previewed:
            reply["install_bridge_refused"] = "the user has not been shown the mod's changes yet"
            install_bridge = False
        reply["bridge"] = bridge = _run_bridge_install(staged.executable, install_bridge)
        if not install_bridge and not bridge.get("ok"):
            mod, next_step = (
                "Its Dungeondraft mod cannot be installed from here: checking the change "
                f"failed ({bridge.get('error')}). Nothing in the mods folder changed.",
                "Pass this on; in the new chat, install_dungeondraft_bridge can try again.",
            )
        elif not install_bridge:
            _bridge_previewed.add(staged.version)
            mod, next_step = (
                "Its Dungeondraft mod can be installed now too, into "
                f"{bridge.get('mods_dir')} ({bridge.get('mods_dir_is')}); the list of changes is "
                "below. Dungeondraft loads it only after you fully quit and reopen it, "
                "so save your map before that.",
                "Show the user bridge.output. Only on their yes, call "
                "update_companion(confirm=true, install_bridge=true).",
            )
        elif not bridge.get("ok"):
            mod, next_step = (
                _mod_failure(bridge),
                "Pass this on; in the new chat, install_dungeondraft_bridge can try again.",
            )
        else:
            mod, next_step = (
                "The new Dungeondraft mod is installed: fully quit and reopen Dungeondraft "
                "to load it (save your map first).",
                "Pass this on. After the restart, ping's bridge_current confirms the new mod.",
            )
    return _say(
        reply,
        "staged",
        f"Version {staged.version} is downloaded, verified and ready. Start a new chat "
        f"(or restart your AI client) to use it; this chat stays on {__version__}. {mod}"
        + (f" {tidied}" if tidied else ""),
        next_step,
    )


def print_reply(reply: dict[str, Any], stream: Any = None) -> None:
    """The command line's view of a reply."""
    stream = stream or sys.stdout
    print(reply["tell_user"], file=stream)
    bridge = reply.get("bridge")
    for line in bridge.get("output", []) if isinstance(bridge, dict) else []:
        print(f"  {line}", file=stream)
