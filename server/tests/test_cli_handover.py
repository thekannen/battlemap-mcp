"""The start-up hand-over to a staged update, and confirming that it started.

A hand-over failure must never stop the registered version from starting, and
a staged version is confirmed only once it has really answered: MCP
`initialize`, or a command line that succeeded.
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

from battlemap_mcp import cli, handshake, server, update_staging


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)


@pytest.fixture
def started(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(server, "main", lambda: calls.append("server"))
    monkeypatch.setattr(update_staging, "confirm_started", lambda **_: calls.append("confirm"))
    return calls


def launch_to(monkeypatch, target, *, hand_over=None):
    monkeypatch.setattr(
        update_staging, "resolve_launch", lambda **_: update_staging.Launch(target, "pending")
    )
    if hand_over is not None:
        monkeypatch.setattr(update_staging, "hand_over", hand_over)


def test_the_server_start_hands_over(monkeypatch, frozen, started):
    seen = []
    launch_to(monkeypatch, Path("/v/1.5.1/x"), hand_over=lambda t, a: seen.append((t, a)) or 7)
    monkeypatch.setattr(update_staging, "peek_launch", lambda **_: pytest.fail("a start counts"))
    monkeypatch.setattr(sys, "argv", ["battlemap-mcp"])
    assert cli.main() == 7
    assert seen == [(Path("/v/1.5.1/x"), [])]
    assert started == []


def test_a_command_line_never_counts_a_start(monkeypatch, frozen, started):
    """doctor, setup, --version: only peek_launch, which never writes the pointer."""
    seen = []
    monkeypatch.setattr(
        update_staging, "resolve_launch", lambda **_: pytest.fail("a command is not a start")
    )
    monkeypatch.setattr(
        update_staging,
        "peek_launch",
        lambda **_: update_staging.Launch(Path("/v/1.5.1/x"), "confirmed"),
    )
    monkeypatch.setattr(update_staging, "hand_over", lambda t, a: seen.append((t, a)) or 0)
    monkeypatch.setattr(sys, "argv", ["battlemap-mcp", "doctor", "--brief"])
    assert cli.main() == 0
    assert seen == [(Path("/v/1.5.1/x"), ["doctor", "--brief"])]


def test_a_command_with_an_update_pending_runs_here_and_says_so(
    monkeypatch, frozen, started, capsys
):
    monkeypatch.setattr(
        update_staging, "peek_launch", lambda **_: update_staging.Launch(None, "pending")
    )
    monkeypatch.setattr(update_staging, "hand_over", lambda *a: pytest.fail("not confirmed"))
    monkeypatch.setattr(cli, "dispatch_installer", lambda args: 0)
    monkeypatch.setattr(sys, "argv", ["battlemap-mcp", "doctor"])
    assert cli.main() == 0
    assert "an update is staged and starts with your next chat" in capsys.readouterr().err
    assert started == []


def test_nothing_staged_runs_this_copy(monkeypatch, frozen, started):
    launch_to(monkeypatch, None, hand_over=lambda *a: pytest.fail("no hand-over"))
    monkeypatch.setattr(sys, "argv", ["battlemap-mcp"])
    assert cli.main() == 0
    assert started == ["server"]


def test_an_unreadable_pointer_still_starts_this_copy(monkeypatch, frozen, started, capsys):
    def broken(**_):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(update_staging, "resolve_launch", broken)
    monkeypatch.setattr(sys, "argv", ["battlemap-mcp"])
    assert cli.main() == 0
    assert started == ["server"]
    captured = capsys.readouterr()
    assert captured.out == ""  # stdout is the MCP wire
    assert "staged update skipped" in captured.err


def test_a_staged_copy_that_cannot_be_started_still_starts_this_copy(
    monkeypatch, frozen, started, capsys
):
    def refuse(target, arguments):
        raise OSError(8, "Exec format error")

    launch_to(monkeypatch, Path("/v/1.5.1/x"), hand_over=refuse)
    monkeypatch.setattr(sys, "argv", ["battlemap-mcp"])
    assert cli.main() == 0
    assert started == ["server"]
    assert capsys.readouterr().out == ""


def test_only_a_frozen_companion_looks_for_a_staged_copy(monkeypatch, started):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(
        update_staging, "resolve_launch", lambda **_: pytest.fail("not frozen: no pointer read")
    )
    monkeypatch.setattr(sys, "argv", ["battlemap-mcp"])
    assert cli.main() == 0


def test_an_explicit_argv_is_a_call_not_a_start(monkeypatch, frozen, started):
    monkeypatch.setattr(
        update_staging, "resolve_launch", lambda **_: pytest.fail("tests call main directly")
    )
    assert cli.main([]) == 0


# Confirming: only a server start whose client got its initialize answer


@pytest.mark.parametrize(
    "argv", [["--version"], ["--help"], ["doctor"], ["setup", "--client", "codex"]]
)
def test_no_command_line_confirms(monkeypatch, frozen, started, argv):
    monkeypatch.setattr(cli, "dispatch_installer", lambda args: 0)
    try:
        cli.main(argv)
    except SystemExit as exit_:
        assert exit_.code in (0, None)
    assert "confirm" not in started


def test_the_server_confirms_once_the_client_has_its_initialize_answer(monkeypatch, frozen):
    calls: list[str] = []
    monkeypatch.setattr(update_staging, "confirm_started", lambda **_: calls.append("confirm"))
    hooks = []
    monkeypatch.setattr(server.lifecycle, "start", lambda: None)
    monkeypatch.setattr(server.handshake, "install", lambda **kw: hooks.append(kw))
    monkeypatch.setattr(server.updates, "start_background_check", lambda: None)
    monkeypatch.setattr(server.skill_updates, "start_background_fetch", lambda: None)
    monkeypatch.setattr(server.mcp, "run", lambda: None)
    server.main()
    [installed] = hooks
    installed["on_initialized"]()
    assert calls == ["confirm"]


def _lines(*messages: dict) -> bytes:
    return b"".join(json.dumps(m).encode() + b"\n" for m in messages)


def test_the_relay_reports_initialized_once_and_only_after_it_arrives():
    calls: list[int] = []
    forwarded: list[bytes] = []
    initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    tools = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}

    def forward(line: bytes) -> None:
        forwarded.append(line)
        if b"initialized" in line and len(forwarded) == 2:
            assert calls == [], "the hook ran before the notification was passed on"

    stream = io.BytesIO(_lines(initialize, initialized, tools, initialized))
    handshake.relay(stream, forward, lambda _: None, lambda: calls.append(len(forwarded)))
    assert calls == [2]
    assert len(forwarded) == 4


def test_a_failing_hook_never_stops_the_relay():
    forwarded: list[bytes] = []

    def broken() -> None:
        raise OSError("read-only")

    stream = io.BytesIO(
        _lines(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
    )
    handshake.relay(stream, forwarded.append, lambda _: None, broken)
    assert len(forwarded) == 3


# Windows: what can be checked off Windows


def test_a_windows_child_gets_this_processs_own_standard_handles():
    assert update_staging._standard_handles() == {"stdin": 0, "stdout": 1, "stderr": 2}


def test_a_closed_standard_descriptor_is_left_out(monkeypatch):
    real = os.fstat

    def fstat(fd):
        if fd == 0:
            raise OSError(9, "Bad file descriptor")
        return real(fd)

    monkeypatch.setattr(os, "fstat", fstat)
    assert update_staging._standard_handles() == {"stdout": 1, "stderr": 2}


def windows(monkeypatch, events, *, resume_error=None, job_error=None):
    from battlemap_mcp import lifecycle

    class Child:
        _handle = 1234

        def __init__(self, command, env, creationflags=0, **handles):
            events.append(
                (
                    "popen",
                    command,
                    {k: v for k, v in handles.items() if v is not None},
                    env["BATTLEMAP_MCP_HANDED_OVER"],
                    creationflags,
                )
            )

        def kill(self):
            events.append("kill")

        def wait(self):
            events.append("wait")
            return 3

    def resume(handle):
        events.append(("resume", handle))
        if resume_error:
            raise resume_error

    monkeypatch.setattr(update_staging.os, "name", "nt")
    monkeypatch.setattr(update_staging.subprocess, "Popen", Child)
    monkeypatch.setattr(lifecycle, "start", lambda: events.append("watch client"))

    def contain(handle):
        events.append(("job", handle))
        if job_error:
            raise job_error

    monkeypatch.setattr(lifecycle, "contain_child", contain)
    monkeypatch.setattr(lifecycle, "resume_process", resume)
    monkeypatch.setattr(update_staging, "_reset_dll_directory", lambda: events.append("dll"))


def test_windows_starts_the_child_suspended_in_its_job_then_resumes_it(monkeypatch):
    events: list[object] = []
    windows(monkeypatch, events)
    assert update_staging.hand_over("C:/v/1.5.1/x.exe", ["--version"]) == 3
    assert events == [
        "dll",
        "watch client",
        (
            "popen",
            ["C:/v/1.5.1/x.exe", "--version"],
            {"stdin": 0, "stdout": 1, "stderr": 2},
            "start",
            update_staging.CREATE_SUSPENDED,
        ),
        ("job", 1234),
        ("resume", 1234),
        "wait",
    ]


def test_a_child_that_cannot_join_the_job_still_runs_and_its_exit_code_returns(monkeypatch):
    events: list[object] = []
    windows(monkeypatch, events, job_error=OSError("AssignProcessToJobObject failed"))
    assert update_staging.hand_over("C:/v/1.5.1/x.exe", []) == 3
    assert events[-3:] == [("job", 1234), ("resume", 1234), "wait"]
    assert "kill" not in events


def test_a_child_that_cannot_be_resumed_is_killed_not_left_suspended(monkeypatch):
    events: list[object] = []
    windows(monkeypatch, events, resume_error=OSError("NtResumeProcess failed"))
    with pytest.raises(OSError):
        update_staging.hand_over("C:/v/1.5.1/x.exe", [])
    assert events[-2:] == [("resume", 1234), "kill"]


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows stub")
def test_job_objects_are_refused_off_windows():
    from battlemap_mcp import lifecycle

    with pytest.raises(OSError):
        lifecycle.contain_child(1)


# A staged copy registers the executable the user unpacked


def staged_layout(tmp_path):
    registered = tmp_path / "Companion" / "battlemap-mcp" / "battlemap-mcp"
    staged = registered.parent / "versions" / "1.5.1" / "battlemap-mcp" / registered.name
    return registered, staged


def test_a_staged_copy_maps_back_to_the_registered_executable(tmp_path, monkeypatch, frozen):
    registered, staged = staged_layout(tmp_path)
    monkeypatch.setattr(sys, "executable", str(staged))
    assert cli._launcher(None) == registered
    assert update_staging.registered_executable(registered) == registered
    # An explicit --server-executable is still the user's choice.
    other = tmp_path / "other"
    assert cli._launcher(other) == other


def test_connect_from_a_staged_copy_registers_the_registered_path(tmp_path, monkeypatch, frozen):
    from battlemap_mcp import client_config

    registered, staged = staged_layout(tmp_path)
    monkeypatch.setattr(sys, "executable", str(staged))
    seen = []
    monkeypatch.setattr(cli, "_install_skills", lambda *a, **k: None)
    monkeypatch.setattr(
        client_config,
        "register_client",
        lambda client, executable: (
            seen.append(executable)
            or client_config.ClientRegistrationResult(registered=True, manual_command=None)
        ),
    )
    cli.main(["setup", "--client", "codex", "--yes"])
    assert seen == [registered]


def test_a_frozen_start_that_runs_here_marks_its_folder_in_use(monkeypatch, frozen, started):
    """A staged copy that runs holds its folder, so a later update keeps it."""
    held = []
    launch_to(monkeypatch, None, hand_over=lambda *a: pytest.fail("runs here"))
    monkeypatch.setattr(update_staging, "hold_in_use", lambda: held.append(True))
    monkeypatch.setattr(sys, "argv", ["battlemap-mcp"])
    assert cli.main() == 0
    assert held == [True] and started == ["server"]
