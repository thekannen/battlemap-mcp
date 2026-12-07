"""The companion must say when a newer release exists, and how this install updates."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from battlemap_mcp import cli, server, updates


@pytest.fixture
def state(monkeypatch, tmp_path):
    monkeypatch.setenv(updates.OPT_OUT, "1")
    monkeypatch.setattr(updates.installer, "default_state_dir", lambda: tmp_path)
    return tmp_path / "battlemap-mcp" / "update-check.json"


@pytest.mark.parametrize(
    ("installed", "newest", "expected"),
    [
        ("1.0.1", "1.0.2", True),
        ("1.0.1", "1.1.0", True),
        ("1.0.9", "1.0.10", True),  # numeric, not string, comparison
        ("1.0.1", "1.0.1", False),
        ("1.0.2", "1.0.1", False),  # a local build ahead of the release
        ("1.0.1", None, False),
        ("1.0.1", "not-a-version", False),
    ],
)
def test_notice_only_for_a_newer_release(installed, newest, expected):
    notice = updates.notice(installed, newest)
    assert (notice is not None) is expected
    if notice:
        assert notice["url"] == updates.RELEASES_URL
        assert newest in notice["message"] and "mod ZIP" in notice["message"]


def test_github_is_asked_at_most_once_a_day(state):
    calls = []

    def fetch():
        calls.append(1)
        return "1.0.2"

    now = datetime(2026, 9, 23, tzinfo=UTC)
    assert updates.latest(now, fetch=fetch) == "1.0.2"
    assert updates.latest(now + timedelta(hours=23), fetch=fetch) == "1.0.2"
    assert len(calls) == 1
    assert json.loads(state.read_text())["latest"] == "1.0.2"
    assert updates.latest(now + timedelta(hours=25), fetch=fetch) == "1.0.2"
    assert len(calls) == 2


def test_an_asked_for_check_ignores_the_cache_and_refreshes_it(state):
    """A release published since the daily check must not be reported missing."""
    now = datetime(2026, 12, 1, 13, tzinfo=UTC)
    assert updates.latest(now, fetch=lambda: "1.4.3") == "1.4.3"
    later = now + timedelta(hours=6)
    assert updates.latest(later, fetch=lambda: "1.5.0", fresh=True) == "1.5.0"
    assert updates.latest(later, fetch=lambda: pytest.fail("cached")) == "1.5.0"


def test_an_asked_for_check_that_fails_keeps_the_cache(state):
    now = datetime(2026, 12, 1, 13, tzinfo=UTC)
    updates.latest(now, fetch=lambda: "1.4.3")
    assert updates.latest(now, fetch=lambda: None, fresh=True) is None
    assert json.loads(state.read_text())["latest"] == "1.4.3"


def test_a_failed_check_is_silent_and_not_cached(state):
    assert updates.latest(fetch=lambda: None) is None
    assert not state.exists()


def test_a_corrupt_cache_is_ignored(state):
    state.parent.mkdir(parents=True)
    state.write_text("{not json")
    assert updates.latest(fetch=lambda: "1.0.2") == "1.0.2"


def test_fetch_failure_returns_none(monkeypatch):
    def fail(*_args, **_kwargs):
        raise OSError("offline")

    monkeypatch.setattr(updates.urllib.request, "urlopen", fail)
    assert updates.fetch_latest() is None


def test_opt_out_makes_no_request(monkeypatch):
    monkeypatch.setenv(updates.OPT_OUT, "0")
    monkeypatch.setattr(updates, "latest", lambda *a, **k: pytest.fail("checked while opted out"))
    assert updates.check_now() is None


def test_background_notice_reaches_ping_and_get_status(monkeypatch, state):
    monkeypatch.setattr(updates, "_started", False)
    monkeypatch.setattr(updates, "_result", None)
    monkeypatch.setattr(updates, "latest", lambda: "99.0.0")
    monkeypatch.setattr(updates, "share_with_panel", lambda found: None)
    updates.start_background_check()
    deadline = time.monotonic() + 10
    while not updates.available() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert updates.available(), "the background check did not finish within 10s"
    status = server._add_update_notice({"map_open": True})
    assert status["update_available"]["latest"] == "99.0.0"
    assert server._add_update_notice("not a dict") == "not a dict"


def test_no_notice_until_the_check_finishes(monkeypatch):
    monkeypatch.setattr(updates, "_result", None)
    assert "update_available" not in server._add_update_notice({"map_open": True})


def test_check_connection_says_so_loudly(monkeypatch, capsys, state):
    monkeypatch.setattr(updates, "latest", lambda: "99.0.0")
    cli._report_update()
    output = capsys.readouterr().out
    assert "UPDATE AVAILABLE" in output and "99.0.0" in output
    assert updates.RELEASES_URL in output


def test_check_connection_is_quiet_when_current(monkeypatch, capsys, state):
    monkeypatch.setattr(updates, "latest", lambda: updates.__version__)
    cli._report_update()
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "system, machine, companion",
    [
        ("Windows", "AMD64", "battlemap-mcp-companion-1.2.0-windows-x64.zip"),
        ("Darwin", "arm64", "battlemap-mcp-companion-1.2.0-macos-arm64.tar.gz"),
        ("Darwin", "x86_64", "battlemap-mcp-companion-1.2.0-macos-x64.tar.gz"),
        ("Linux", "x86_64", "battlemap-mcp-companion-1.2.0-linux-x64.tar.gz"),
        ("Linux", "aarch64", None),
    ],
)
def test_the_notice_links_this_computers_files(system, machine, companion):
    base = "https://github.com/thekannen/battlemap-mcp/releases/download/v1.2.0/"
    links = updates.downloads("1.2.0", system, machine)
    assert links["mod"] == base + "battlemap-mcp-mod-1.2.0.zip"
    assert links["checksums"] == base + "SHA256SUMS"
    assert links.get("companion") == (base + companion if companion else None)


def test_the_notice_message_names_the_files(monkeypatch):
    monkeypatch.setattr(updates.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(updates.platform, "machine", lambda: "arm64")
    message = updates.notice("1.1.1", "1.2.0")["message"]
    assert "macos-arm64.tar.gz" in message and "SHA256SUMS" in message
    assert "battlemap-mcp-mod-1.2.0.zip" in message


@pytest.mark.parametrize(
    "path, channel",
    [
        (
            "/opt/fixture/.claude/plugins/cache/x/battlemap-mcp/1.2.0/.mcpb-cache/b/server/macos-arm64/battlemap-mcp",
            "claude-code-plugin",
        ),
        (
            "/opt/fixture/Library/Application Support/Claude/Claude Extensions/ant.dir.x/"
            "server/macos-arm64/battlemap-mcp",
            "claude-desktop-extension",
        ),
        ("/opt/fixture/Apps/battlemap-mcp/battlemap-mcp", "download"),
    ],
)
def test_the_notice_follows_how_it_was_installed(path, channel):
    assert updates.install_channel(path) == channel
    message = updates.notice("1.1.1", "1.2.0", channel)["message"]
    if channel == "claude-code-plugin":
        assert "/plugin" in message and ".tar.gz" not in message
    elif channel == "claude-desktop-extension":
        assert "battlemap-mcp-1.2.0.mcpb" in message
    else:
        assert "companion" in message


def python_install(tmp_path, *prefix_parts, marker=None, site="site-packages"):
    """A package installed into a Python environment, as pip and uv lay it out."""
    prefix = tmp_path.joinpath(*prefix_parts)
    package = prefix / "lib" / "python3.12" / site / "battlemap_mcp"
    package.mkdir(parents=True)
    if marker:
        (prefix / marker).write_text("")
    return {
        "executable": str(prefix / "bin" / "python"),
        "package": package / "updates.py",
        "prefix": prefix,
    }


@pytest.mark.parametrize(
    "parts, marker, channel, command, site",
    [
        (("venv",), None, "pip", "-m pip install --upgrade battlemap-mcp", "site-packages"),
        (("system",), None, "pip", "-m pip install --upgrade battlemap-mcp", "dist-packages"),
        (
            ("cache", "archive-v0", "AbC"),
            None,
            "uvx",
            "uvx battlemap-mcp@latest",
            "site-packages",
        ),
        (
            ("tools", "battlemap-mcp"),
            "uv-receipt.toml",
            "uv-tool",
            "uv tool upgrade battlemap-mcp",
            "site-packages",
        ),
        (
            ("venvs", "x"),
            "pipx_metadata.json",
            "pipx",
            "pipx upgrade battlemap-mcp",
            "site-packages",
        ),
    ],
)
def test_a_python_install_is_told_to_upgrade_with_its_own_tool(
    monkeypatch, tmp_path, parts, marker, channel, command, site
):
    """Someone who installed from PyPI has no companion folder to replace."""
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    install = python_install(tmp_path, *parts, marker=marker, site=site)
    assert updates.install_channel(**install) == channel
    notice = updates.notice("1.5.0", "1.6.0", channel)
    message = notice["message"]
    assert command in message
    # The mod comes from the new package, and still has to be installed.
    assert "install the bridge" in message and "Dungeondraft" in message
    assert "companion" not in message and ".tar.gz" not in message
    assert "mod ZIP" not in message and "downloads" not in notice


def test_a_relocated_uv_cache_is_still_uvx(monkeypatch, tmp_path):
    install = python_install(tmp_path, "elsewhere", "environment")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "elsewhere"))
    assert updates.install_channel(**install) == "uvx"


def test_a_source_checkout_is_not_a_python_install(tmp_path):
    channel = updates.install_channel(
        str(tmp_path / "venv" / "bin" / "python"),
        package=tmp_path / "checkout" / "server" / "battlemap_mcp" / "updates.py",
        prefix=tmp_path / "venv",
    )
    assert channel == "download"


def test_a_frozen_companion_is_a_download_whatever_its_folder(monkeypatch, tmp_path):
    install = python_install(tmp_path, "venv")
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    assert updates.install_channel(**install) == "download"


def test_check_connection_gives_a_pip_user_the_pip_command(monkeypatch, capsys, state):
    monkeypatch.setattr(updates, "latest", lambda: "99.0.0")
    monkeypatch.setattr(updates, "install_channel", lambda: "uv-tool")
    cli._report_update()
    output = capsys.readouterr().out
    assert "UPDATE AVAILABLE" in output and updates.RELEASES_URL in output
    assert "uv tool upgrade battlemap-mcp" in " ".join(output.split())
    assert "companion" not in output and "mod ZIP" not in output


def test_check_connection_prints_a_downloads_links_whole(monkeypatch, capsys, state):
    monkeypatch.setattr(updates, "latest", lambda: "99.0.0")
    monkeypatch.setattr(updates, "install_channel", lambda: "download")
    cli._report_update()
    words = capsys.readouterr().out.split()
    assert any(word.startswith(updates.downloads("99.0.0")["mod"]) for word in words)


def test_a_deb_started_through_its_usr_bin_link_is_still_a_deb(
    monkeypatch, tmp_path, create_file_symlink_or_skip
):
    folder = tmp_path / "opt" / "battlemap-mcp"
    folder.mkdir(parents=True)
    (folder / "battlemap-mcp").write_text("")
    (folder / updates.DEB_MARKER).write_text("")
    link = tmp_path / "usr" / "bin" / "battlemap-mcp"
    link.parent.mkdir(parents=True)
    create_file_symlink_or_skip(link, folder / "battlemap-mcp")
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    assert updates.install_channel(str(link)) == "deb"


def test_a_frozen_build_without_a_production_key_gets_download_links(monkeypatch, no_trusted_keys):
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    found = updates.notice("1.5.0", "1.6.0", "download")
    assert "one_step" not in found
    assert "downloads" in found and "Ask me to update" not in found["message"]


def test_a_failed_daily_check_leaves_the_panels_notice_alone(monkeypatch, tmp_path):
    notice_file = tmp_path / "update-notice.json"
    notice_file.write_text("old notice")
    monkeypatch.setenv(updates.OPT_OUT, "1")
    monkeypatch.setattr(updates, "notice_path", lambda: notice_file)
    monkeypatch.setattr(updates, "_started", False)
    monkeypatch.setattr(updates, "_result", None)
    monkeypatch.setattr(updates, "latest", lambda: None)
    updates.start_background_check()
    for thread in threading.enumerate():
        if thread.name == "update-check":
            thread.join(10)
    assert notice_file.read_text() == "old notice"
