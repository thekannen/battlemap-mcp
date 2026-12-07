"""Tell the user when a newer release has been published.

At most once a day, this asks GitHub's API for the latest published release:
drafts and prereleases never count, and a version number is the only thing
read from the reply. GitHub sees the request's IP address; no version,
identifier or map data is sent. This check downloads and runs nothing; only
the user's yes to update_companion does (`companion_update.py`).

Set BATTLEMAP_MCP_UPDATE_CHECK=0 to turn it off. Every failure is silent:
offline, rate-limited or blocked, the companion behaves as if no update exists.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import threading
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__, client_config, installer, signed_manifest, state_paths, user_settings

REPOSITORY = "thekannen/battlemap-mcp"
PROJECT_URL = f"https://github.com/{REPOSITORY}"
RELEASES_URL = f"{PROJECT_URL}/releases/latest"
OFFICIAL_PROJECT = f"Battlemap MCP - official project: {PROJECT_URL}"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
OPT_OUT = "BATTLEMAP_MCP_UPDATE_CHECK"
CHECK_INTERVAL = timedelta(hours=24)
TIMEOUT = 3.0
# The .deb puts this file beside its executable (tools/release.py).
DEB_MARKER = "DEB-PACKAGE"
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")

_lock = threading.Lock()
_result: dict | None = None
_started = False


def enabled() -> bool:
    """The environment variable if set, else the Dungeondraft panel's setting."""
    return user_settings.update_check(OPT_OUT)


def disabled_by() -> str | None:
    """None while checks are on; else "environment" or "panel", whichever turned them off."""
    if enabled():
        return None
    return "environment" if user_settings.update_check_source(OPT_OUT) == "environment" else "panel"


def cache_path() -> Path:
    return installer.default_state_dir() / "battlemap-mcp" / "update-check.json"


def parse(version: str) -> tuple[int, int, int] | None:
    match = _VERSION.fullmatch(version.strip())
    return tuple(int(part) for part in match.groups()) if match else None  # type: ignore[return-value]


def fetch_latest(timeout: float = TIMEOUT) -> str | None:
    """The latest published version, or None when GitHub cannot say."""
    request = urllib.request.Request(
        API_URL,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "battlemap-mcp"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            tag = json.load(response).get("tag_name", "")
    except Exception:  # noqa: BLE001 - any failure means "no news", never an error
        return None
    version = str(tag).removeprefix("v")
    return version if parse(version) else None


def latest(now: datetime | None = None, *, fetch=fetch_latest, fresh: bool = False) -> str | None:
    """The latest version, from a cache younger than a day or from GitHub.

    The cache keeps the unasked notice to one request a day. `fresh` is for a
    user who asked to update: a release out since the last check must not be
    reported as missing, so GitHub is asked now, and the cache is refreshed.
    """
    now = now or datetime.now(UTC)
    path = cache_path()
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if not fresh and now - datetime.fromisoformat(cached["checked"]) < CHECK_INTERVAL:
            return cached.get("latest")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    version = fetch()
    if version is not None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"checked": now.isoformat(), "latest": version}) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass
    return version


def _asset_base(version: str) -> str:
    return f"{PROJECT_URL}/releases/download/v{version}"


def deb_name(version: str) -> str:
    """A release's Debian package, built for 64-bit Intel/AMD only."""
    return f"battlemap-mcp_{version}_amd64.deb"


def deb_url(version: str) -> str:
    return f"{_asset_base(version)}/{deb_name(version)}"


def downloads(version: str, system: str | None = None, machine: str | None = None) -> dict:
    """Direct links to one release's files for this computer.

    Release assets are named by version and platform, so the links follow
    from the version alone; nothing more is asked of GitHub. Missing
    `companion` means a platform no release is built for.
    """
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    name = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}.get(system)
    base = _asset_base(version)
    links = {
        "mod": f"{base}/battlemap-mcp-mod-{version}.zip",
        "checksums": f"{base}/SHA256SUMS",
    }
    if name and arch and not (name != "macos" and arch == "arm64"):
        extension = "zip" if name == "windows" else "tar.gz"
        links["companion"] = f"{base}/battlemap-mcp-companion-{version}-{name}-{arch}.{extension}"
    return links


def install_channel(
    executable: str | None = None, *, package: Path | None = None, prefix: Path | None = None
) -> str:
    """How this server was installed, from where it runs.

    A Claude Code plugin unpacks its bundle into `.mcpb-cache` under the plugin,
    and Claude Desktop keeps extensions under `Claude Extensions`. Both update
    through their own app, so a download link would be the wrong advice. So
    would one for a Python package: the tool that installed it upgrades it.
    `package` is this module's file and `prefix` its Python environment; a
    source checkout, outside site-packages, counts as a download.
    """
    parts = Path(executable or sys.executable).parts
    if ".mcpb-cache" in parts:
        return "claude-code-plugin"
    if "Claude Extensions" in parts:
        return "claude-desktop-extension"
    if getattr(sys, "frozen", False):
        # /usr/bin holds a link to the installed folder, so follow it.
        folder = Path(executable or sys.executable).resolve().parent
        return "deb" if (folder / DEB_MARKER).is_file() else "download"
    if not {"site-packages", "dist-packages"} & set(Path(package or __file__).parts):
        return "download"
    prefix = Path(prefix or sys.prefix)
    # Each tool leaves its own record in the environment it manages.
    if (prefix / "uv-receipt.toml").is_file():
        return "uv-tool"
    if (prefix / "pipx_metadata.json").is_file():
        return "pipx"
    if client_config.in_uv_cache(prefix.resolve()):
        return "uvx"
    return "pip"


def upgrade_instruction(channel: str) -> str | None:
    """How to upgrade a Python-package install, or None for any other channel."""
    return {
        # Plain `uvx battlemap-mcp` goes on running the version it cached.
        "uvx": (
            "make sure its server command is `uvx battlemap-mcp@latest`, which runs "
            "the newest release,"
        ),
        "uv-tool": "run `uv tool upgrade battlemap-mcp`",
        "pipx": "run `pipx upgrade battlemap-mcp`",
        "pip": f'run `"{sys.executable}" -m pip install --upgrade battlemap-mcp`',
    }.get(channel)


def notice(installed: str, newest: str | None, channel: str | None = None) -> dict | None:
    """What to tell the user, or None when the installed version is current."""
    current, available = parse(installed), parse(newest or "")
    if current is None or available is None or available <= current:
        return None
    channel = channel or install_channel()
    result: dict = {"installed": installed, "latest": newest, "url": RELEASES_URL}
    upgrade = upgrade_instruction(channel)
    if channel == "claude-code-plugin":
        how = (
            "In Claude Code, run /plugin, update the battlemap-mcp plugin, and "
            "restart Claude Code. Then ask me to install the bridge, and restart "
            "Dungeondraft."
        )
    elif channel == "claude-desktop-extension":
        how = (
            f"Download battlemap-mcp-{newest}.mcpb from {RELEASES_URL}, open it "
            "to update the extension in Claude Desktop, then ask me to install the "
            "bridge and restart Dungeondraft."
        )
    elif channel == "deb":
        version = str(newest)
        install = f"sudo apt install ./{deb_name(version)}"
        how = (
            f"Download {deb_url(version)} (checksums: {_asset_base(version)}/SHA256SUMS). "
            f"Quit your AI client, run `{install}` in the folder you saved it to, and "
            "reopen the client. Then ask me to install the bridge, which replaces the "
            "Dungeondraft mod with the new one, and restart Dungeondraft."
        )
    elif upgrade:
        how = (
            f"Quit your AI client, {upgrade} and reopen the client. Then ask me to "
            "install the bridge, which replaces the Dungeondraft mod with the new "
            "one, and restart Dungeondraft."
        )
    elif getattr(sys, "frozen", False) and signed_manifest.production_key_configured():
        how = (
            "Ask me to update: I download it, check its signature and set it up "
            "beside this version, after you agree. It starts with your next chat, "
            "and its Dungeondraft mod with the next Dungeondraft restart."
        )
        result["one_step"] = True
    else:
        files = result["downloads"] = downloads(str(newest))
        companion = files.get("companion", f"the one for your computer from {RELEASES_URL}")
        how = (
            f"Download the companion, {companion}, and the mod ZIP, {files['mod']} "
            f"(checksums: {files['checksums']}). Replace the whole companion folder "
            "with the new one and run its Connect file again; replace the mod folder "
            "and restart Dungeondraft."
        )
    result["message"] = f"battlemap-mcp {newest} is available (this is {installed}). {how}"
    return result


def check_now() -> dict | None:
    """Blocking check for the command line; None when disabled or current."""
    if not enabled():
        return None
    return notice(__version__, latest())


def start_background_check() -> None:
    """Check once per process without delaying startup or any tool call."""
    global _started
    with _lock:
        if _started or not enabled():
            return
        _started = True

    def run() -> None:
        global _result
        newest = latest()
        result = notice(__version__, newest)
        with _lock:
            _result = result
        if newest is not None:
            share_with_panel(result)

    threading.Thread(target=run, name="update-check", daemon=True).start()


NOTICE_FILE = "update-notice.json"


def notice_path() -> Path:
    """Beside the token, where the bridge reads it (state_paths.state_dir)."""
    return state_paths.state_dir() / NOTICE_FILE


def share_with_panel(found: dict | None) -> None:
    """Tell Dungeondraft's Battlemap MCP Bridge panel what the check found.

    The panel only reads this file, to show "ask your AI assistant to update";
    the bridge downloads nothing. Removed when the check finds no newer release.
    """
    path = notice_path()
    try:
        if found is None:
            path.unlink(missing_ok=True)
            return
        value = {"schema": 1, "latest": found["latest"], "installed": found["installed"]}
        data = (json.dumps(value) + "\n").encode("utf-8")
        # Every chat's companion runs this check; most find the file current.
        if not path.is_file() or path.read_bytes() != data:
            signed_manifest.atomic_write(path, data)
    except OSError:
        pass  # the panel just shows nothing


def available() -> dict | None:
    """The background check's notice, once it has finished; never blocks.

    Re-reads the setting, so turning the check off in Dungeondraft's panel
    also hides a notice found earlier in the session.
    """
    if not enabled():
        return None
    with _lock:
        return _result
