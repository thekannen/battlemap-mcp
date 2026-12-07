"""update_companion and `battlemap-mcp update`: ask, then stage.

The preview stages nothing, every reply tells the model what to say, and an
install that has its own updater is given that updater's steps.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mcp.client import Client

from battlemap_mcp import (
    __version__,
    cli,
    companion_update,
    installer,
    safe_fetch,
    server,
    update_staging,
    updates,
)
from battlemap_mcp import signed_manifest as sm
from tests.fake_release_server import fake_host
from tests.signing_helpers import LATER, NEWER, entry, manifest, new_key, signed

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
LOCAL = safe_fetch.Source(allowed_hosts=frozenset({"127.0.0.1"}), insecure_localhost=True)
# The real fetch, kept before stand_ins() replaces it with one pointed here.
FETCH = update_staging.fetch_release_manifest
# The real reader of the pointer, kept before the autouse fixture replaces it.
SET_ASIDE = update_staging.set_aside
POINTER_STATUS = update_staging.pointer_status


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("BATTLEMAP_MCP_UPDATE_CHECK", "1")
    monkeypatch.setattr(sm, "floor_path", lambda: tmp_path / "floor.json")
    monkeypatch.setattr(updates, "latest", lambda **_: NEWER)
    monkeypatch.setattr(updates, "install_channel", lambda *a, **k: "download")
    monkeypatch.setattr(update_staging, "stageable", lambda channel, **_: channel == "download")
    monkeypatch.setattr(update_staging, "pointer_status", lambda *a, **k: None)
    monkeypatch.setattr(update_staging, "set_aside", lambda *a, **k: False)
    monkeypatch.setattr(companion_update, "_previewed", set())
    monkeypatch.setattr(companion_update, "_bridge_previewed", set())
    # No test may ping a Dungeondraft that happens to run on this machine.
    monkeypatch.setattr(
        installer,
        "live_bridge_identity",
        lambda *a, **k: installer.LiveIdentity("unavailable", "not in tests"),
    )


@pytest.fixture
def key(monkeypatch):
    private, public = new_key()
    monkeypatch.setattr(sm, "TRUSTED_KEYS", (public,))
    return private


def release_manifest(private, *, protocol=25, version=NEWER, sequence=7):
    name = update_staging.archive_name(version)
    value = manifest(
        version=version,
        sequence=sequence,
        minimum_protocol=protocol,
        files=[entry(name, b"x" * 12_500_000), entry("SHA256SUMS", b"sums")],
    )
    return signed(value, private)


def hosted(host, private, **kwargs):
    raw, signature = release_manifest(private, **kwargs)
    host.add(f"/v{NEWER}/release-manifest.json", raw)
    host.add(f"/v{NEWER}/release-manifest.json.sig", signature)
    return lambda version: FETCH(version, base_url=host.base, source=LOCAL, now=NOW)


class Recorder:
    """Stands in for stage() and the staged install, recording each call."""

    def __init__(self, error: update_staging.StageError | None = None) -> None:
        self.staged: list[str] = []
        self.bridge: list[bool] = []
        self.error = error

    def stage(self, found):
        if self.error:
            raise self.error
        self.staged.append(found.version)
        return update_staging.Staged(found.version, Path("/x/versions/1.5.1/p/p"))

    def install(self, executable, apply):
        self.bridge.append(apply)
        return {"ok": True, "mods_dir": "/mods", "output": ["install bridge: /mods/b"]}


@contextmanager
def stand_ins(fetch, recorder):
    """The manifest from the local fake release; staging and the bridge recorded."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(update_staging, "fetch_release_manifest", fetch)
        patch.setattr(update_staging, "stage", recorder.stage)
        patch.setattr(companion_update, "_run_bridge_install", recorder.install)
        yield


def nothing_fetched(version):
    pytest.fail("nothing is fetched")


def run(host, private, recorder, *, asked=True, **kwargs):
    """One update call; with `asked`, after the previews a real flow returns first."""
    fetch = hosted(host, private, **{k: kwargs.pop(k) for k in ("protocol",) if k in kwargs})
    with stand_ins(fetch, recorder):
        if asked and kwargs.get("confirm"):
            companion_update.update()
            if kwargs.get("install_bridge"):
                companion_update.update(confirm=True)
            recorder.staged.clear()
            recorder.bridge.clear()
        return companion_update.update(**kwargs)


# The preview


def test_the_preview_asks_and_stages_nothing(key):
    recorder = Recorder()
    with fake_host() as host:
        reply = run(host, key, recorder)
    assert reply["state"] == "available"
    assert reply["download_mb"] == 12.5
    assert NEWER in reply["tell_user"] and "next chat" in reply["tell_user"]
    assert "confirm=true" in reply["next"]
    assert recorder.staged == [] and recorder.bridge == []
    assert reply["changed"] is False


def test_confirm_stages_and_says_to_start_a_new_chat(key):
    recorder = Recorder()
    with fake_host() as host:
        reply = run(host, key, recorder, confirm=True)
    assert reply["state"] == "staged" and recorder.staged == [NEWER]
    assert "new chat" in reply["tell_user"]
    # The bridge is previewed from the staged version, not installed.
    assert recorder.bridge == [False]
    assert "install_bridge=true" in reply["next"]


def test_install_bridge_installs_and_says_to_restart_dungeondraft(key):
    recorder = Recorder()
    with fake_host() as host:
        reply = run(host, key, recorder, confirm=True, install_bridge=True)
    assert recorder.bridge == [True]
    assert "reopen Dungeondraft" in reply["tell_user"]
    assert "bridge_current" in reply["next"]


def test_a_bridge_on_a_newer_protocol_waits_for_the_new_companion(key):
    recorder = Recorder()
    with fake_host() as host:
        reply = run(host, key, recorder, confirm=True, install_bridge=True, protocol=26)
    assert recorder.bridge == []
    assert reply["bridge"]["installed"] is False
    assert "in the new chat, ask me to install the bridge" in reply["tell_user"]
    assert reply["bridge_at_staging"] is False


# Refusals the user is told about in plain words


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("tamper_manifest", "did not pass its signature check"),
        ("rollback", "older than one this computer has already verified"),
        ("other_version", "names a different version"),
    ],
)
def test_a_bad_manifest_is_refused_with_plain_words(key, change, expected):
    recorder = Recorder()
    with fake_host() as host:
        if change == "rollback":
            sm.raise_floor(sm.verify(*release_manifest(key, sequence=9), kind="release", now=NOW))
        fetch = hosted(host, key)
        raw, signature = release_manifest(
            key, version=LATER if change == "other_version" else NEWER
        )
        if change == "tamper_manifest":
            raw = raw.replace(b'"sequence":7', b'"sequence":8')
        host.add(f"/v{NEWER}/release-manifest.json", raw)
        host.add(f"/v{NEWER}/release-manifest.json.sig", signature)
        with stand_ins(fetch, recorder):
            reply = companion_update.update(confirm=True)
    assert reply["state"] == "refused"
    assert expected in reply["tell_user"]
    assert "keeps working" in reply["tell_user"] or "already" in reply["tell_user"]
    assert recorder.staged == []


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("hash_mismatch", "did not match the size or checksum"),
        ("previously_failed", "did not start, so it will not be installed again"),
        ("self_check_failed", "did not start in a test run"),
        ("busy", "Another chat is installing"),
        ("wrong_product", "were not what the signed list describes"),
    ],
)
def test_a_refused_stage_is_explained(key, reason, expected):
    recorder = Recorder(update_staging.StageError(reason))
    with fake_host() as host:
        reply = run(host, key, recorder, confirm=True)
    assert reply["state"] == "refused" and reply["refused"] == reason
    assert expected in reply["tell_user"]


def test_the_reply_to_a_stage_carries_the_pointer_as_it_is_afterwards(key, monkeypatch):
    """`staged` used to be the pointer read before staging: absent, or the old version."""
    recorder = Recorder()
    monkeypatch.setattr(
        update_staging,
        "pointer_status",
        lambda *a, **k: (
            {"version": NEWER, "state": "pending", "attempts": 0, "previous": "1.5.0"}
            if recorder.staged
            else None
        ),
    )
    with fake_host() as host:
        reply = run(host, key, recorder, confirm=True)
    assert reply["state"] == "staged" and reply["staged"]["version"] == reply["staged_version"]


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        # A new Windows launcher is a planned release, not tampering.
        ("launcher_changed", "by hand"),
        ("truncated", "could not be downloaded"),
        ("too_many_redirects", "could not be downloaded"),
        ("url_not_allowed", "could not be downloaded"),
        # The user's clock, this computer, or an old companion: none is tampering.
        ("created_in_future", "clock"),
        ("internal_error", "could not be checked on this computer"),
        ("bad_trusted_key", "could not be checked on this computer"),
        ("target_exists", "could not be checked on this computer"),
        ("staged_copy_changed", "already set up here"),
    ],
)
def test_a_refusal_that_is_not_tampering_does_not_ask_for_a_report(key, reason, expected):
    recorder = Recorder(update_staging.StageError(reason))
    with fake_host() as host:
        reply = run(host, key, recorder, confirm=True)
    assert reply["refused"] == reason and expected in reply["tell_user"]
    assert "report" not in reply["tell_user"]
    assert "were not what the signed list describes" not in reply["tell_user"]


def test_an_earlier_update_that_did_not_start_is_reported(key, monkeypatch):
    monkeypatch.setattr(
        update_staging,
        "pointer_status",
        lambda *a, **k: {"version": NEWER, "state": "failed", "failure": "rolled_back"},
    )
    monkeypatch.setattr(update_staging, "set_aside", lambda version, *a: version == NEWER)
    with fake_host() as host:
        reply = run(host, key, Recorder())
    assert reply["previous_attempt"] == (
        f"An earlier update to {NEWER} was set aside because it did not finish starting "
        f"after three tries; this chat runs {__version__}."
    )
    assert reply["tell_user"].startswith(reply["previous_attempt"])
    # It is not offered again: staging it would be refused.
    assert reply["state"] == "refused" and reply["refused"] == "previously_failed"


@pytest.mark.parametrize(
    ("failure", "expected"),
    [("staged_copy_missing", "gone missing"), ("staged_copy_changed", "have changed")],
)
def test_a_copy_whose_files_went_is_not_said_to_have_failed_to_start(
    key, monkeypatch, failure, expected
):
    monkeypatch.setattr(
        update_staging,
        "pointer_status",
        lambda *a, **k: {"version": NEWER, "state": "failed", "failure": failure},
    )
    monkeypatch.setattr(update_staging, "set_aside", lambda version, *a: version == NEWER)
    with fake_host() as host:
        reply = run(host, key, Recorder())
    # Refused as before; only the words changed.
    assert reply["state"] == "refused" and reply["refused"] == "previously_failed"
    assert expected in reply["tell_user"] and "by hand" in reply["tell_user"]
    assert "did not start" not in reply["tell_user"]
    assert "wait for a fixed release" not in reply["tell_user"]


def test_a_signature_by_an_unknown_key_says_so(key):
    recorder = Recorder(update_staging.StageError("no_trusted_signature"))
    with fake_host() as host:
        reply = run(host, key, recorder, confirm=True)
    assert "a key this version knows" in reply["tell_user"]


def test_a_version_already_staged_is_ready(key, monkeypatch):
    monkeypatch.setattr(
        update_staging,
        "pointer_status",
        lambda *a, **k: {"version": NEWER, "state": "pending", "attempts": 0},
    )
    with fake_host() as host:
        reply = run(host, key, Recorder())
    assert reply["state"] == "ready" and "Start a new chat" in reply["tell_user"]


# Installs with their own updater, and the states before any download


@pytest.mark.parametrize(
    ("channel", "expected"),
    [
        ("pip", "pip install --upgrade"),
        ("pipx", "pipx upgrade"),
        ("uv-tool", "uv tool upgrade"),
        ("uvx", "uvx battlemap-mcp@latest"),
        ("deb", "sudo apt install"),
        ("claude-code-plugin", "/plugin"),
        ("claude-desktop-extension", ".mcpb"),
    ],
)
def test_other_installs_get_their_own_upgrade_steps(key, monkeypatch, channel, expected):
    monkeypatch.setattr(updates, "install_channel", lambda *a, **k: channel)
    recorder = Recorder()
    with stand_ins(nothing_fetched, recorder):
        reply = companion_update.update(confirm=True)
    assert reply["state"] == "update_elsewhere"
    assert expected in reply["tell_user"]
    assert recorder.staged == []


def test_without_a_production_key_the_manual_steps_are_given(no_trusted_keys):
    with stand_ins(nothing_fetched, Recorder()):
        reply = companion_update.update(confirm=True)
    assert reply["state"] == "manual"
    assert "Download the companion" in reply["tell_user"]


def test_update_checks_off_means_no_request(key, monkeypatch):
    monkeypatch.setenv("BATTLEMAP_MCP_UPDATE_CHECK", "0")
    monkeypatch.setattr(updates, "latest", lambda **_: pytest.fail("no request when off"))
    reply = companion_update.update(confirm=True)
    assert reply["state"] == "disabled"
    assert "Check for updates" in reply["tell_user"]


def test_already_current(key, monkeypatch):
    monkeypatch.setattr(updates, "latest", lambda **_: __version__)
    assert companion_update.update()["state"] == "current"


def test_asking_checks_now_and_the_yes_uses_what_it_showed(key, monkeypatch):
    """The 24-hour cache is for the unasked notice; asking must see today's release."""
    asked = []
    monkeypatch.setattr(updates, "latest", lambda *, fresh=False: asked.append(fresh) or None)
    companion_update.update()
    companion_update.update_typed()
    companion_update.update(confirm=True)
    assert asked == [True, True, False]


def test_no_answer_from_the_release_page(key, monkeypatch):
    monkeypatch.setattr(updates, "latest", lambda **_: None)
    assert companion_update.update()["state"] == "unavailable"


# The tool's surface


def test_the_tool_takes_two_booleans_and_nothing_that_could_redirect_it():
    async def listed():
        async with Client(server.mcp) as client:
            return await client.list_tools()

    [found] = [t for t in asyncio.run(listed()).tools if t.name == "update_companion"]
    properties = found.input_schema["properties"]
    assert set(properties) == {"confirm", "install_bridge"}
    assert {p["type"] for p in properties.values()} == {"boolean"}
    assert len(found.description) < 2048


def test_the_tool_reaches_the_model_as_json(monkeypatch):
    monkeypatch.setattr(companion_update, "update", lambda **kw: {"state": "current", **kw})

    async def call():
        async with Client(server.mcp) as client:
            return await client.call_tool("update_companion", {"confirm": True})

    result = asyncio.run(call())
    assert json.loads(result.content[0].text) == {
        "state": "current",
        "confirm": True,
        "install_bridge": False,
    }


def test_a_frozen_download_notice_says_to_ask_for_the_update(key, monkeypatch):
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    found = updates.notice("1.5.0", NEWER, "download")
    assert found["one_step"] is True
    assert "Ask me to update" in found["message"]


# The command line


def test_the_update_command_previews_then_stages_on_yes(monkeypatch, capsys):
    calls: list[dict] = []

    def fake(**kwargs):
        calls.append(kwargs)
        if not kwargs.get("confirm"):
            return {"state": "available", "tell_user": "Version 1.5.1 is available."}
        return {"state": "staged", "tell_user": "Start a new chat.", "bridge": {"installed": False}}

    monkeypatch.setattr(companion_update, "update_typed", fake)
    assert cli.main(["update", "--yes"]) == 0
    assert calls == [{}, {"confirm": True}]
    out = capsys.readouterr().out
    assert "is available" in out and "Start a new chat." in out


def test_the_update_command_without_yes_off_a_terminal_stages_nothing(monkeypatch):
    calls: list[dict] = []

    def fake(**kwargs):
        calls.append(kwargs)
        return {"state": "available", "tell_user": "Version 1.5.1 is available."}

    monkeypatch.setattr(companion_update, "update_typed", fake)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["update"]) == 2
    assert calls == [{}]


# Check for updates turned off: the tool stays refused, a typed command goes ahead


@pytest.fixture
def panel_off(monkeypatch, tmp_path):
    """The panel's Check for updates off, and no environment variable set."""
    from battlemap_mcp import user_settings

    monkeypatch.delenv("BATTLEMAP_MCP_UPDATE_CHECK", raising=False)
    settings = tmp_path / "mcp_bridge_settings.json"
    settings.write_text('{"update_check": false}\n', encoding="utf-8")
    monkeypatch.setattr(user_settings, "path", lambda: settings)
    monkeypatch.setattr(user_settings, "_cache", None)
    assert updates.enabled() is False
    return settings


def no_network(monkeypatch):
    """The seams every request goes through, each failing the test if reached."""
    monkeypatch.setattr(updates, "latest", lambda **_: pytest.fail("no release check"))
    monkeypatch.setattr(updates, "fetch_latest", lambda *a, **k: pytest.fail("no request"))
    monkeypatch.setattr(
        update_staging, "fetch_release_manifest", lambda *a, **k: pytest.fail("no manifest")
    )
    monkeypatch.setattr(update_staging, "stage", lambda *a, **k: pytest.fail("no stage"))


def test_the_tool_with_the_panel_setting_off_makes_no_request(key, panel_off, monkeypatch):
    no_network(monkeypatch)
    monkeypatch.setattr(companion_update, "update_typed", lambda **k: pytest.fail("not typed"))

    async def call(arguments):
        async with Client(server.mcp) as client:
            return await client.call_tool("update_companion", arguments)

    for arguments in ({}, {"confirm": True}, {"confirm": True, "install_bridge": True}):
        reply = json.loads(asyncio.run(call(arguments)).content[0].text)
        assert reply["state"] == "disabled"
        assert "Check for updates" in reply["tell_user"]
        assert "do not run that command" in reply["next"]
        assert "update` in a terminal yourself" in reply["tell_user"]


def test_nothing_the_model_can_pass_reaches_the_typed_path():
    import inspect

    parameters = inspect.signature(server.update_companion).parameters
    assert set(parameters) == {"confirm", "install_bridge"}
    assert set(inspect.signature(companion_update.update).parameters) == {
        "confirm",
        "install_bridge",
    }


def test_a_typed_update_with_the_panel_setting_off_checks_because_asked(
    key, panel_off, monkeypatch
):
    from battlemap_mcp import skill_updates

    before = panel_off.read_bytes()
    monkeypatch.setattr(updates, "start_background_check", lambda: pytest.fail("no background"))
    monkeypatch.setattr(updates, "share_with_panel", lambda *a: pytest.fail("no panel notice"))
    monkeypatch.setattr(
        skill_updates, "start_background_fetch", lambda: pytest.fail("no skill fetch")
    )
    recorder = Recorder()
    with fake_host() as host:
        with stand_ins(hosted(host, key), recorder):
            preview = companion_update.update_typed()
            staged = companion_update.update_typed(confirm=True)
    assert preview["state"] == "available"
    first = preview["tell_user"].split(". ")[0]
    assert "Automatic update checks are off" in first and "you asked" in first
    assert preview["tell_user"].count("you asked") == 1
    assert staged["state"] == "staged" and recorder.staged == [NEWER]
    assert "you asked" not in staged["tell_user"]
    # The setting is the user's: still off, its file byte for byte the same.
    assert panel_off.read_bytes() == before
    assert updates.enabled() is False


def test_the_update_command_with_the_panel_setting_off_stages_on_yes_in_a_terminal(
    key, panel_off, monkeypatch, capsys
):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    recorder = Recorder()
    with fake_host() as host:
        with stand_ins(hosted(host, key), recorder):
            assert cli.main(["update", "--yes"]) == 0
    assert recorder.staged == [NEWER]
    assert "this one check is made because you asked" in capsys.readouterr().out


def test_an_environment_opt_out_still_wins_over_a_typed_update(key, monkeypatch, capsys):
    monkeypatch.setenv("BATTLEMAP_MCP_UPDATE_CHECK", "0")
    no_network(monkeypatch)
    reply = companion_update.update_typed(confirm=True)
    assert reply["state"] == "disabled"
    assert "BATTLEMAP_MCP_UPDATE_CHECK=0" in reply["tell_user"]
    assert "typed" in reply["tell_user"]
    assert cli.main(["update", "--yes"]) == 0
    assert "BATTLEMAP_MCP_UPDATE_CHECK=0" in capsys.readouterr().out


# The bridge panel's notice


def test_the_daily_check_tells_the_panel_and_clears_it_when_current(monkeypatch, tmp_path):
    monkeypatch.setattr(updates, "notice_path", lambda: tmp_path / "update-notice.json")
    updates.share_with_panel(updates.notice("1.5.0", NEWER, "download"))
    assert json.loads((tmp_path / "update-notice.json").read_text()) == {
        "schema": 1,
        "latest": NEWER,
        "installed": "1.5.0",
    }
    updates.share_with_panel(None)
    assert not (tmp_path / "update-notice.json").exists()


def test_the_panel_notice_sits_beside_the_token_where_the_bridge_reads_it():
    from battlemap_mcp import state_paths

    assert updates.notice_path() == state_paths.state_dir() / "update-notice.json"
    bridge = (
        Path(__file__).resolve().parents[2] / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"
    ).read_text(encoding="utf-8")
    assert 'const UPDATE_NOTICE_FILE := "update-notice.json"' in bridge


# The bridge comes from the staged release's own installer


@pytest.mark.parametrize(("apply", "flags"), [(False, ["--dry-run"]), (True, ["--force", "--yes"])])
def test_the_staged_executable_installs_its_own_bridge(monkeypatch, tmp_path, apply, flags):
    import subprocess

    from battlemap_mcp import installer

    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        seen["env"] = kwargs["env"]
        return subprocess.CompletedProcess(command, 0, stdout="install bridge: /m/b\n", stderr="")

    monkeypatch.setattr(installer, "default_mods_dir", lambda: tmp_path / "mods")
    monkeypatch.setattr(companion_update.subprocess, "run", fake_run)
    staged = tmp_path / "versions/1.5.1/battlemap-mcp/battlemap-mcp"
    reply = companion_update._run_bridge_install(staged, apply)
    assert seen["command"] == [str(staged), "install", "--mods-dir", str(tmp_path / "mods"), *flags]
    assert seen["env"]["BATTLEMAP_MCP_HANDED_OVER"] == "1"
    assert reply == {
        "ok": True,
        "mods_dir": str(tmp_path / "mods"),
        "mods_dir_is": "the mods folder in Dungeondraft's settings",
        "output": ["install bridge: /m/b"],
    }


# Ask, then stage: enforced, not only described


def test_a_confirm_without_a_preview_returns_the_preview(key):
    recorder = Recorder()
    with fake_host() as host:
        reply = run(host, key, recorder, asked=False, confirm=True, install_bridge=True)
        assert reply["state"] == "available" and "confirm_refused" in reply
        assert recorder.staged == [] and recorder.bridge == []
        # The flow carries on: the preview was returned, so the next confirm stages.
        again = run(host, key, recorder, asked=False, confirm=True)
    assert again["state"] == "staged" and recorder.staged == [NEWER]


def test_a_bridge_install_without_its_preview_shows_the_preview(key):
    recorder = Recorder()
    with fake_host() as host:
        run(host, key, recorder, asked=False)
        reply = run(host, key, recorder, asked=False, confirm=True, install_bridge=True)
        assert recorder.bridge == [False]  # the dry run, not the install
        assert "install_bridge_refused" in reply
        installed = run(host, key, recorder, asked=False, confirm=True, install_bridge=True)
    assert recorder.bridge == [False, True]
    assert "reopen Dungeondraft" in installed["tell_user"]


@pytest.mark.parametrize(
    ("reason", "expected"),
    [("disk_full", "The disk is full"), ("not_writable", "cannot be written to")],
)
def test_disk_and_permission_refusals_are_explained(key, reason, expected):
    recorder = Recorder(update_staging.StageError(reason))
    with fake_host() as host:
        reply = run(host, key, recorder, confirm=True)
    assert reply["state"] == "refused" and expected in reply["tell_user"]


def test_old_versions_removed_at_staging_are_reported_in_words(key):
    class Tidied(Recorder):
        def stage(self, found):
            cleanup = update_staging.Cleanup(("1.4.0",), 41_000_000, ("1.4.1",))
            return update_staging.Staged(found.version, Path("/x/p"), False, cleanup)

    with fake_host() as host:
        reply = run(host, key, Tidied(), confirm=True)
    assert reply["state"] == "staged"
    assert reply["cleanup"] == {"removed": ["1.4.0"], "freed_mb": 41.0, "left": ["1.4.1"]}
    assert "removed 1 older downloaded version (1.4.0)" in reply["tell_user"]
    assert "about 41.0 MB" in reply["tell_user"]
    assert "1.4.1 could not be removed yet" in reply["tell_user"]


def test_an_unexpected_os_error_from_staging_never_raises(key):
    class Broken(Recorder):
        def stage(self, found):
            raise OSError(5, "Input/output error")

    with fake_host() as host:
        reply = run(host, key, Broken(), confirm=True)
    assert reply["state"] == "refused" and reply["refused"] == "io_error"


# A bridge install that fails is not reported as installed


def bridge_run(monkeypatch, tmp_path, outcome):
    """`_run_bridge_install` with a fake subprocess that answers or raises `outcome`."""
    import subprocess

    from battlemap_mcp import installer

    def fake_run(command, **kwargs):
        if isinstance(outcome, BaseException):
            raise outcome
        return subprocess.CompletedProcess(command, *outcome)

    monkeypatch.setattr(installer, "default_mods_dir", lambda: tmp_path / "mods")
    monkeypatch.setattr(companion_update.subprocess, "run", fake_run)
    return lambda: companion_update._run_bridge_install(tmp_path / "x", True)


def test_a_bridge_install_that_exits_non_zero_is_not_ok(monkeypatch, tmp_path):
    run_it = bridge_run(monkeypatch, tmp_path, (1, "", "boom\nmods folder is read-only\n"))
    reply = run_it()
    assert reply["ok"] is False
    assert reply["error"] == "boom\nmods folder is read-only"


def test_a_bridge_install_that_times_out_names_the_timeout(monkeypatch, tmp_path):
    import subprocess

    run_it = bridge_run(monkeypatch, tmp_path, subprocess.TimeoutExpired("install", 60))
    reply = run_it()
    assert reply["ok"] is False and reply["error"] == "TimeoutExpired"


def test_a_failed_bridge_install_is_told_to_the_user_as_failed(key, monkeypatch, tmp_path):
    import subprocess

    from battlemap_mcp import installer

    monkeypatch.setattr(installer, "default_mods_dir", lambda: tmp_path / "mods")
    monkeypatch.setattr(
        companion_update.subprocess,
        "run",
        lambda command, **kw: subprocess.CompletedProcess(
            command, 1 if "--force" in command else 0, "", "no space left"
        ),
    )
    recorder = Recorder()
    with fake_host() as host:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(update_staging, "fetch_release_manifest", hosted(host, key))
            patch.setattr(update_staging, "stage", recorder.stage)
            companion_update.update()
            companion_update.update(confirm=True)
            reply = companion_update.update(confirm=True, install_bridge=True)
    assert reply["state"] == "staged"
    assert reply["bridge"]["ok"] is False
    assert reply["bridge"]["error"] == "no space left"
    assert "could not be installed" in reply["tell_user"]
    assert "is installed" not in reply["tell_user"]


# The "ready" shortcut is for the preview only; the real pointer decides what failed


def test_confirming_the_mod_after_staging_still_installs_it(key, monkeypatch):
    pending = {"version": NEWER, "state": "pending", "attempts": 0}
    monkeypatch.setattr(update_staging, "pointer_status", lambda *a, **k: pending)
    monkeypatch.setattr(companion_update, "_previewed", {NEWER})
    monkeypatch.setattr(companion_update, "_bridge_previewed", {NEWER})
    recorder = Recorder()
    with fake_host() as host:
        with stand_ins(hosted(host, key), recorder):
            reply = companion_update.update(confirm=True, install_bridge=True)
    assert reply["state"] == "staged"
    assert recorder.bridge == [True]


def write_pointer(install, failed_versions):
    record = {"sha256": "a" * 64, "inventory_sha256": "b" * 64, "payload_sha256": None}
    pointer = {
        "schema": 1,
        "version": "1.5.2",
        "state": "pending",
        "attempts": 0,
        "previous": None,
        "last_good": None,
        "failed": [{"version": v, **record} for v in failed_versions],
        **{k: v for k, v in record.items() if k != "payload_sha256"},
        "payload_sha256": None,
    }
    versions = install / "versions"
    versions.mkdir(parents=True)
    (versions / "current.json").write_text(json.dumps(pointer), encoding="utf-8")


def test_a_version_in_the_pointers_failed_list_is_set_aside(tmp_path):
    install = tmp_path / "Companion" / "battlemap-mcp"
    write_pointer(install, ["1.5.1"])
    executable = install / "battlemap-mcp"
    assert SET_ASIDE("1.5.1", executable) is True
    assert SET_ASIDE("1.5.3", executable) is False


def test_nothing_is_set_aside_without_a_pointer(tmp_path):
    install = tmp_path / "Companion" / "battlemap-mcp"
    install.mkdir(parents=True)
    assert SET_ASIDE("1.5.1", install / "battlemap-mcp") is False


# The tool's defaults: no arguments previews


def test_no_arguments_preview_and_never_confirm_or_install(monkeypatch):
    monkeypatch.setattr(companion_update, "update", lambda **kw: {"state": "current", **kw})

    async def call():
        async with Client(server.mcp) as client:
            return await client.call_tool("update_companion", {})

    assert json.loads(asyncio.run(call()).content[0].text) == {
        "state": "current",
        "confirm": False,
        "install_bridge": False,
    }


def test_the_schema_defaults_both_booleans_to_false():
    async def listed():
        async with Client(server.mcp) as client:
            return await client.list_tools()

    [found] = [t for t in asyncio.run(listed()).tools if t.name == "update_companion"]
    properties = found.input_schema["properties"]
    assert properties["confirm"]["default"] is False
    assert properties["install_bridge"]["default"] is False


# The typed command's second yes, and its exit codes


def typed(monkeypatch, replies, answers):
    """Fake `update_typed` answering `replies` in turn and `_confirm` answering `answers`."""
    calls: list[dict] = []
    given = iter(replies)
    asked = iter(answers)

    def fake(**kwargs):
        calls.append(kwargs)
        return next(given)

    monkeypatch.setattr(companion_update, "update_typed", fake)
    monkeypatch.setattr(cli, "_confirm", lambda yes: next(asked))
    return calls


AVAILABLE = {"state": "available", "tell_user": "Version 1.5.1 is available."}
STAGED = {"state": "staged", "tell_user": "Staged.", "bridge": {"output": ["a change"]}}


def test_the_typed_command_asks_again_before_installing_the_mod(monkeypatch):
    calls = typed(monkeypatch, [AVAILABLE, STAGED], [True, False])
    assert cli.main(["update", "--install-bridge"]) == 2
    assert calls == [{}, {"confirm": True}]


def test_the_typed_command_installs_the_mod_on_a_second_yes(monkeypatch):
    installed = {"state": "staged", "tell_user": "Done.", "bridge": {"ok": True, "output": []}}
    calls = typed(monkeypatch, [AVAILABLE, STAGED, installed], [True, True])
    assert cli.main(["update", "--install-bridge"]) == 0
    assert calls[-1] == {"confirm": True, "install_bridge": True}


@pytest.mark.parametrize("state", ["refused", "unavailable"])
def test_a_refused_or_unreachable_preview_exits_1(monkeypatch, state):
    typed(monkeypatch, [{"state": state, "tell_user": "No."}], [])
    assert cli.main(["update", "--yes"]) == 1


def test_a_stage_that_is_not_staged_exits_1(monkeypatch):
    refused = {"state": "refused", "tell_user": "Not installed."}
    calls = typed(monkeypatch, [AVAILABLE, refused], [True])
    assert cli.main(["update", "--yes"]) == 1
    assert calls == [{}, {"confirm": True}]


# A stage that found its version already in place changed nothing


def test_reusing_a_staged_copy_reports_no_change(key):
    class Reused(Recorder):
        def stage(self, found):
            return update_staging.Staged(found.version, Path("/x/p"), True)

    with fake_host() as host:
        reply = run(host, key, Reused(), confirm=True)
    assert reply["state"] == "staged"
    assert reply["changed"] is False


def test_a_fresh_stage_reports_a_change(key):
    with fake_host() as host:
        reply = run(host, key, Recorder(), confirm=True)
    assert reply["changed"] is True


def test_with_the_panel_setting_off_yes_alone_off_a_terminal_checks_nothing(
    panel_off, monkeypatch, capsys
):
    # A program with a shell is not a person at a terminal: the panel's
    # setting gives way only to someone answering the question.
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr(
        companion_update, "update_typed", lambda **_: pytest.fail("nothing may be checked")
    )
    assert cli.main(["update", "--yes", "--install-bridge"]) == 2
    assert "--yes is not enough" in capsys.readouterr().err


def test_with_checks_on_yes_off_a_terminal_still_works(monkeypatch):
    calls: list[dict] = []

    def fake(**kwargs):
        calls.append(kwargs)
        state = "staged" if kwargs.get("confirm") else "available"
        return {"state": state, "tell_user": "x", "bridge": {"installed": False}}

    monkeypatch.setattr(companion_update, "update_typed", fake)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["update", "--yes"]) == 0
    assert calls == [{}, {"confirm": True}]


# After a fall-back, and around the mod install


def test_after_a_fall_back_the_set_aside_version_is_named(tmp_path, monkeypatch):
    # The pointer now names the version that runs (1.5.1); 1.6.0 was set aside.
    exe = tmp_path / "install" / "battlemap-mcp" / "battlemap-mcp"
    versions = exe.parent / "versions"
    versions.mkdir(parents=True)
    record = {"sha256": "a" * 64, "inventory_sha256": "b" * 64, "payload_sha256": None}
    pointer = {
        "schema": 1,
        "version": "1.5.1",
        **record,
        "state": "confirmed",
        "attempts": 0,
        "previous": "1.5.0",
        "last_good": None,
        "failed": [{"version": "1.6.0", **record}],
        "failure": "rolled_back",
    }
    (versions / update_staging.POINTER).write_text(json.dumps(pointer))
    status = POINTER_STATUS(exe)
    assert status["set_aside"] == "1.6.0"
    monkeypatch.setattr(companion_update, "_installed_newer_bridge", lambda: None)
    said = companion_update._previous(status)
    assert "An earlier update to 1.6.0 was set aside" in said


def write_mod(folder, version):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mcp_bridge.ddmod").write_text(json.dumps({"version": version}))
    (folder / "scripts").mkdir(exist_ok=True)
    (folder / "scripts" / "mcp_bridge.gd").write_text(f"# bridge {version}\n" * 50)


def test_a_newer_mod_left_after_a_fall_back_is_said(tmp_path, monkeypatch):
    mods = tmp_path / "mods"
    write_mod(mods / "battlemap-mcp-bridge", "99.0.0")
    monkeypatch.setattr(companion_update, "_bridge_target", lambda: (mods, "x"))
    said = companion_update._previous(
        {"version": "1.5.1", "state": "failed", "failure": "rolled_back"}
    )
    assert "mod from 99.0.0 is still installed" in said and "downgrade" in said
    write_mod(mods / "battlemap-mcp-bridge", __version__)
    assert "still installed" not in companion_update._previous(
        {"version": "1.5.1", "state": "failed", "failure": "rolled_back"}
    )


def test_the_mod_goes_where_the_running_bridge_was_loaded_from(tmp_path, monkeypatch):
    loaded = tmp_path / "elsewhere" / "mods" / "battlemap-mcp-bridge"
    monkeypatch.setattr(
        installer,
        "live_bridge_identity",
        lambda *a, **k: installer.LiveIdentity("current", "", bridge_root=f"{loaded}/"),
    )
    monkeypatch.setattr(installer, "default_mods_dir", lambda: tmp_path / "configured")
    assert companion_update._bridge_target()[0] == loaded.parent


def test_the_mod_preview_names_the_folder_and_says_to_save_first(key, monkeypatch, tmp_path):
    import subprocess

    monkeypatch.setattr(installer, "default_mods_dir", lambda: tmp_path / "mods")
    monkeypatch.setattr(
        companion_update.subprocess,
        "run",
        lambda command, **kw: subprocess.CompletedProcess(command, 0, "install bridge\n", ""),
    )
    recorder = Recorder()
    with fake_host() as host:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(update_staging, "fetch_release_manifest", hosted(host, key))
            patch.setattr(update_staging, "stage", recorder.stage)
            companion_update.update()
            reply = companion_update.update(confirm=True)
    said = reply["tell_user"]
    assert str(tmp_path / "mods") in said and "mods folder in Dungeondraft's settings" in said
    assert "save your map" in said


def guarded(monkeypatch, tmp_path, act):
    """_run_bridge_install(apply=True) whose child runs `act(destination)`."""

    mods = tmp_path / "mods"
    destination = mods / "battlemap-mcp-bridge"
    monkeypatch.setattr(installer, "default_mods_dir", lambda: mods)
    monkeypatch.setattr(installer, "default_state_dir", lambda: tmp_path / "state")

    def fake_run(command, **kwargs):
        return act(destination, command)

    monkeypatch.setattr(companion_update.subprocess, "run", fake_run)
    return destination, lambda: companion_update._run_bridge_install(tmp_path / "exe", True)


def tree(folder):
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


def test_a_mod_install_cut_off_half_way_is_put_back(monkeypatch, tmp_path):
    import subprocess

    def cut_off(destination, command):
        (destination / "scripts" / "mcp_bridge.gd").write_text("# half")
        (destination / "mcp_bridge.ddmod").unlink()
        raise subprocess.TimeoutExpired(command, 300)

    destination, run_it = guarded(monkeypatch, tmp_path, cut_off)
    write_mod(destination, "1.5.0")
    before = tree(destination)
    reply = run_it()
    assert reply["ok"] is False and reply["mod"] == "restored"
    assert tree(destination) == before
    assert not list((tmp_path / "state").rglob("before-update-*"))
    assert "put back exactly as it was" in companion_update._mod_failure(reply)


def test_a_failed_first_install_leaves_no_partial_mod(monkeypatch, tmp_path):
    import subprocess

    def partial(destination, command):
        destination.mkdir(parents=True)
        (destination / "mcp_bridge.ddmod").write_text("{")
        return subprocess.CompletedProcess(command, 1, "", "copy failed")

    destination, run_it = guarded(monkeypatch, tmp_path, partial)
    reply = run_it()
    assert reply["mod"] == "unchanged" and not destination.exists()


def test_a_mod_that_cannot_be_put_back_is_said_with_the_copy(monkeypatch, tmp_path):
    import subprocess

    def cut_off(destination, command):
        (destination / "mcp_bridge.ddmod").unlink()
        raise subprocess.TimeoutExpired(command, 300)

    destination, run_it = guarded(monkeypatch, tmp_path, cut_off)
    write_mod(destination, "1.5.0")
    before = tree(destination)

    def refuse(*a, **k):
        raise PermissionError(13, "denied")

    # The copy is taken; then copying it back is refused.
    taken = installer.snapshot_bridge(destination.parent)
    monkeypatch.setattr(installer, "snapshot_bridge", lambda mods_dir: taken)
    monkeypatch.setattr(installer, "_restore_changed", refuse)
    reply = run_it()
    assert reply["mod"] == "damaged"
    copy = Path(reply["previous_mod_copy"])
    assert tree(copy) == before
    said = companion_update._mod_failure(reply)
    assert "may be incomplete" in said and str(copy) in said


def test_a_good_mod_install_keeps_no_copy(monkeypatch, tmp_path):
    import subprocess

    destination, run_it = guarded(
        monkeypatch, tmp_path, lambda d, c: subprocess.CompletedProcess(c, 0, "done\n", "")
    )
    write_mod(destination, "1.5.0")
    assert run_it()["ok"] is True
    assert not list((tmp_path / "state").rglob("before-update-*"))
