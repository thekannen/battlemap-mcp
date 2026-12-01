"""The client must read the token file and fail loudly when it is absent."""

import pathlib
import socket
import sys

import pytest

from battlemap_mcp import bridge_client
from battlemap_mcp.bridge_client import BridgeClient, _state_file
from battlemap_mcp.errors import (
    BridgeCommandError,
    BridgePeerUntrustedError,
    BridgeUnavailableError,
)


def test_explicit_token_is_used():
    client = BridgeClient(token="abc123")
    assert client.token == "abc123"


def test_token_read_from_file(tmp_path, monkeypatch):
    token_file = tmp_path / "mcp_bridge_token"
    token_file.write_text("deadbeef" * 8)
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token_file))
    assert BridgeClient().token == "deadbeef" * 8


def test_missing_token_file_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(tmp_path / "absent"))
    with pytest.raises(BridgeUnavailableError) as exc:
        _ = BridgeClient().token
    assert "token" in str(exc.value).lower()
    assert str(tmp_path / "absent") in str(exc.value)


def test_empty_token_file_fails_loudly(tmp_path, monkeypatch):
    """A zero-byte token file is a distinct failure mode from a missing one
    (e.g. the mod crashed mid-write) and must raise the same specific type,
    not the base — see errors.py's split rationale."""
    token_file = tmp_path / "mcp_bridge_token"
    token_file.write_text("")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token_file))
    with pytest.raises(BridgeUnavailableError) as exc:
        _ = BridgeClient().token
    assert str(token_file) in str(exc.value)


def test_construction_does_not_require_token_file(tmp_path, monkeypatch):
    """Regression check: importing/building the MCP server must not touch the
    filesystem before the mod has written the token file — the normal state
    when an MCP client starts the server before Dungeondraft is running."""
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(tmp_path / "absent"))
    client = BridgeClient()  # must not raise
    assert client is not None


def _fake_home(monkeypatch, home: pathlib.Path) -> None:
    monkeypatch.setattr(pathlib.Path, "home", lambda: home)


def test_default_token_file_on_windows_prefers_localappdata(tmp_path, monkeypatch):
    """A hardcoded macOS-only path is the exact regression this guards against
    (Task 15): fake the platform rather than reading the host OS, or this
    would happily pass on a Mac while Windows stayed broken."""
    fake_home = tmp_path / "home"
    appdata = tmp_path / "local"
    _fake_home(monkeypatch, fake_home)
    monkeypatch.setenv("LOCALAPPDATA", str(appdata))

    path = _state_file("mcp_bridge_token", _platform="win32")

    assert path == appdata / "battlemap-mcp" / "mcp_bridge_token"


def test_default_token_file_on_windows_falls_back_without_localappdata(tmp_path, monkeypatch):
    """If %LOCALAPPDATA% is unset (unusual, but happens on stripped-down runners or
    service accounts), fall back to the conventional Local profile layout
    under the home directory rather than refusing to resolve a path."""
    fake_home = tmp_path / "home"
    _fake_home(monkeypatch, fake_home)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)

    path = _state_file("mcp_bridge_token", _platform="win32")

    assert path == fake_home / "AppData" / "Local" / "battlemap-mcp" / "mcp_bridge_token"


def test_default_token_file_on_macos(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    _fake_home(monkeypatch, fake_home)

    path = _state_file("mcp_bridge_token", _platform="darwin")

    assert (
        path == fake_home / "Library" / "Application Support" / "battlemap-mcp" / "mcp_bridge_token"
    )


def test_default_token_file_on_linux(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    _fake_home(monkeypatch, fake_home)

    path = _state_file("mcp_bridge_token", _platform="linux")

    assert path == fake_home / ".local" / "state" / "battlemap-mcp" / "mcp_bridge_token"


def test_env_override_takes_precedence_over_platform_default(tmp_path, monkeypatch):
    """BATTLEMAP_MCP_TOKEN_FILE is the escape hatch for a non-standard
    install and must win regardless of platform."""
    token_file = tmp_path / "mcp_bridge_token"
    token_file.write_text("cafef00d" * 8)
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token_file))
    monkeypatch.setattr(sys, "platform", "win32")

    assert BridgeClient().token == "cafef00d" * 8


def test_missing_token_error_names_platform_specific_path(tmp_path, monkeypatch):
    """The error for a missing token must name the path actually searched on
    the running platform, not always the macOS one."""
    monkeypatch.delenv("BATTLEMAP_MCP_TOKEN_FILE", raising=False)
    fake_home = tmp_path / "home"
    _fake_home(monkeypatch, fake_home)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(sys, "platform", "win32")

    with pytest.raises(BridgeUnavailableError) as exc:
        _ = BridgeClient().token

    expected = tmp_path / "local" / "battlemap-mcp" / "mcp_bridge_token"
    assert str(expected) in str(exc.value)


def test_port_is_read_from_the_file_the_mod_publishes(tmp_path, monkeypatch):
    """Opening a map moves the bridge to the next free port; the client follows.

    Before protocol 19 the port was a constant, so the client kept knocking on
    a socket orphaned by the previous map's mod instance and timed out.
    """
    port_file = tmp_path / "mcp_bridge_port"
    port_file.write_text("8791", encoding="utf-8")
    monkeypatch.setattr(bridge_client, "_state_file", lambda name, **kw: tmp_path / name)
    monkeypatch.delenv("BATTLEMAP_MCP_PORT", raising=False)

    assert BridgeClient().port == 8791


def test_port_falls_back_to_the_default_when_unpublished(tmp_path, monkeypatch):
    """A missing file is the normal case for one map and for pre-19 mods, so it
    must not be an error."""
    monkeypatch.setattr(bridge_client, "_state_file", lambda name, **kw: tmp_path / name)
    monkeypatch.delenv("BATTLEMAP_MCP_PORT", raising=False)

    assert BridgeClient().port == bridge_client.DEFAULT_PORT


def test_explicit_port_beats_the_published_one(tmp_path, monkeypatch):
    """An explicit port is a caller's deliberate choice and is never overridden."""
    (tmp_path / "mcp_bridge_port").write_text("8791", encoding="utf-8")
    monkeypatch.setattr(bridge_client, "_state_file", lambda name, **kw: tmp_path / name)

    assert BridgeClient(port=9999).port == 9999


def test_a_signed_error_naming_the_token_is_never_re_sent(tmp_path, monkeypatch, fake_bridge):
    """Once a command is on the wire it is never sent again.

    Under protocol 25 a real token mismatch fails the hello proof before any
    command is sent (the handshake tests below). A signed command error that
    merely contains \"bad or missing token\" (an asset path, a control name) came
    from a bridge that authenticated and ran the command, so re-sending it
    would run it twice.
    """
    token_file = tmp_path / "mcp_bridge_token"
    token_file.write_text("t", encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token_file))
    fake_bridge.handler = lambda req: {
        "ok": False,
        "error": "no asset 'bad or missing token.png'",
    }
    client = BridgeClient(port=fake_bridge.port)

    with pytest.raises(BridgeCommandError, match="bad or missing token"):
        client.request("place_object", asset="bad or missing token.png")
    assert len(fake_bridge.received) == 1, "the command was sent twice"


def test_a_handshake_rejection_refreshes_a_changed_file_token_once(
    tmp_path, monkeypatch, fake_bridge
):
    stale = "stale" * 8
    fresh = "fresh" * 8
    token_file = tmp_path / "mcp_bridge_token"
    token_file.write_text(stale, encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token_file))
    fake_bridge.token = stale
    client = BridgeClient(port=fake_bridge.port)
    assert client.token == stale

    token_file.write_text(fresh, encoding="utf-8")
    fake_bridge.token = fresh

    assert client.request("ping") == {}
    assert len(fake_bridge.handshakes) == 2
    assert len(fake_bridge.received) == 1


@pytest.mark.parametrize("explicit_port", [True, False])
def test_a_handshake_rejection_with_unchanged_local_settings_is_not_retried(
    tmp_path, monkeypatch, fake_bridge, explicit_port
):
    token_file = tmp_path / "mcp_bridge_token"
    token_file.write_text("t" * 40, encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token_file))
    monkeypatch.setattr(bridge_client, "_resolve_port", lambda: fake_bridge.port)
    fake_bridge.mode = "impostor"

    with pytest.raises(BridgePeerUntrustedError):
        BridgeClient(port=fake_bridge.port if explicit_port else None).request("ping")
    assert len(fake_bridge.handshakes) == 1


def test_a_response_authentication_failure_is_not_retried_after_token_rotation(
    tmp_path, monkeypatch, fake_bridge
):
    stale = "stale" * 8
    fresh = "fresh" * 8
    token_file = tmp_path / "mcp_bridge_token"
    token_file.write_text(stale, encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token_file))
    fake_bridge.token = stale

    def rotate_after_dispatch(_request):
        token_file.write_text(fresh, encoding="utf-8")
        fake_bridge.token = fresh
        return {"ok": True, "result": {}}

    fake_bridge.handler = rotate_after_dispatch
    fake_bridge.mode = "bad_response_auth"

    with pytest.raises(BridgePeerUntrustedError, match="response authentication failed"):
        BridgeClient(port=fake_bridge.port).request("synthetic_mutation")
    assert len(fake_bridge.received) == 1


def test_changed_port_recovers_from_another_bridge_without_sending_it_commands(
    monkeypatch, fake_bridge
):
    from tests.conftest import FakeBridge

    other = FakeBridge()
    other.token = "another-instance"
    try:
        monkeypatch.setattr(bridge_client, "_resolve_port", lambda: other.port)
        client = BridgeClient(token=fake_bridge.token)
        assert client.port == other.port
        monkeypatch.setattr(bridge_client, "_resolve_port", lambda: fake_bridge.port)

        assert client.request("synthetic_mutation") == {}
        assert len(other.handshakes) == 1
        assert other.received == []
        assert len(fake_bridge.received) == 1
    finally:
        other.close()


def test_other_command_errors_are_not_retried(tmp_path, monkeypatch, fake_bridge):
    """Only auth failures retry. Retrying a real error would run the command twice."""
    (tmp_path / "mcp_bridge_token").write_text("t" * 40, encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(tmp_path / "mcp_bridge_token"))
    fake_bridge.token = "t" * 40
    fake_bridge.handler = lambda req: {"ok": False, "error": "no element with id 7"}

    with pytest.raises(BridgeCommandError):
        BridgeClient(port=fake_bridge.port).request("get_element", id=7)
    assert len(fake_bridge.received) == 1


def test_the_mcp_server_does_not_pin_the_port(monkeypatch, load_fresh):
    """The server module must let the client discover the published port.

    Constructing it with an explicit port silently defeats port discovery:
    every map load moves the bridge to the next port, and the server keeps
    knocking on an orphaned listener that accepts connections and answers none
    — which reads as a hang, not a misconfiguration.
    """
    from battlemap_mcp import server

    monkeypatch.delenv("DD_BRIDGE_PORT", raising=False)
    assert load_fresh(server).bridge._explicit_port is None


def test_an_explicit_port_env_var_still_wins(monkeypatch, load_fresh):
    from battlemap_mcp import server

    monkeypatch.setenv("DD_BRIDGE_PORT", "9001")
    fresh = load_fresh(server)
    # Resolved by bridge_client on first use, not pinned at import.
    assert fresh.bridge._explicit_port is None
    assert fresh.bridge.port == 9001


# --- One resolver for host and port -------------------
#
# Precedence, highest first: an explicit BridgeClient(port=...) argument,
# DD_BRIDGE_PORT, BATTLEMAP_MCP_PORT, the port file the mod publishes, 8787.
# Host: an explicit argument, DD_BRIDGE_HOST, 127.0.0.1.


@pytest.fixture
def no_port_env(tmp_path, monkeypatch):
    for name in ("DD_BRIDGE_PORT", "BATTLEMAP_MCP_PORT", "DD_BRIDGE_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(bridge_client, "_state_file", lambda name, **kw: tmp_path / name)
    (tmp_path / "mcp_bridge_port").write_text("8791", encoding="utf-8")
    return monkeypatch


def test_a_bare_client_honours_dd_bridge_port(no_port_env):
    """doctor --live built a bare client that ignored the server's variable."""
    no_port_env.setenv("DD_BRIDGE_PORT", "8788")
    assert BridgeClient().port == 8788


def test_dd_bridge_port_wins_over_battlemap_mcp_port(no_port_env):
    no_port_env.setenv("BATTLEMAP_MCP_PORT", "8790")
    assert BridgeClient().port == 8790
    no_port_env.setenv("DD_BRIDGE_PORT", "8788")
    assert BridgeClient().port == 8788


def test_an_environment_port_wins_over_the_published_file(no_port_env):
    assert BridgeClient().port == 8791
    no_port_env.setenv("BATTLEMAP_MCP_PORT", "8790")
    assert BridgeClient().port == 8790


@pytest.mark.parametrize("name", ["DD_BRIDGE_PORT", "BATTLEMAP_MCP_PORT"])
@pytest.mark.parametrize("value", ["auto", "8788'", "0", "70000", "-1"])
def test_a_bad_port_variable_is_named(no_port_env, name, value):
    """A non-numeric value raised a bare ValueError."""
    no_port_env.setenv(name, value)
    with pytest.raises(BridgeUnavailableError, match=name):
        bridge_client.configured_port()
    with pytest.raises(BridgeUnavailableError, match=name):
        _ = BridgeClient().port


def test_surrounding_whitespace_in_a_port_variable_is_tolerated(no_port_env):
    no_port_env.setenv("DD_BRIDGE_PORT", " 8788 ")
    assert BridgeClient().port == 8788


def test_host_comes_from_dd_bridge_host(no_port_env):
    assert BridgeClient().host == "127.0.0.1"
    no_port_env.setenv("DD_BRIDGE_HOST", "localhost")
    assert BridgeClient().host == "localhost"
    assert BridgeClient("127.0.0.2").host == "127.0.0.2"


def test_live_identity_uses_the_given_client(monkeypatch):
    """The server can hand doctor the client it already uses."""
    from battlemap_mcp import installer

    class Answer:
        def request(self, cmd):
            assert cmd == "ping"
            return {"pong": True, "protocol": 1}

    assert installer.live_bridge_identity(Answer()).status == "mismatch"


def test_a_per_command_timeout_is_applied_and_not_sent(fake_bridge, monkeypatch):
    """A caller may give one command a longer deadline."""
    seen = []
    real = socket.create_connection

    def spy(address, timeout=None):
        seen.append(timeout)
        return real(address, timeout=timeout)

    monkeypatch.setattr(bridge_client.socket, "create_connection", spy)
    client = BridgeClient(port=fake_bridge.port, token="t", timeout=5.0)
    client.request_within(42.0, "set_map_size", width=10, timeout="a param")
    client.request("ping")
    assert seen == [42.0, 5.0]
    assert fake_bridge.received[0]["timeout"] == "a param"
    assert fake_bridge.received[0]["width"] == 10
    assert client.timeout == 5.0
