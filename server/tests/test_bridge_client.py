"""BridgeClient behaviour against a real socket speaking the real protocol."""

import json

import pytest

from battlemap_mcp.bridge_client import COMPANION_TOOLS, BridgeClient
from battlemap_mcp.errors import (
    BridgeCommandError,
    BridgePeerUntrustedError,
    BridgeProtocolError,
    BridgeUnavailableError,
)


def client(fake_bridge, **kw):
    return BridgeClient(port=fake_bridge.port, timeout=5.0, token="t", **kw)


def test_successful_request_returns_result(fake_bridge):
    fake_bridge.responses["ping"] = {"ok": True, "result": {"pong": True}}
    assert client(fake_bridge).request("ping") == {"pong": True}


def test_the_token_is_never_sent(fake_bridge):
    """Protocol 24. It used to go in the first message, to whatever answered."""
    fake_bridge.token = "sekrit-token-value"
    BridgeClient(port=fake_bridge.port, timeout=5.0, token="sekrit-token-value").request("ping")

    assert b"sekrit-token-value" not in fake_bridge.raw, "the token went onto the wire"
    sent = fake_bridge.envelopes[0]
    assert "token" not in sent

    hello = json.loads(fake_bridge.raw.split(b"\n")[0])
    assert hello["cmd"] == "hello" and len(hello["nonce"]) == 32
    expected = BridgeClient._message_proof(
        "sekrit-token-value",
        "request",
        hello["nonce"],
        fake_bridge.sent_hello["result"]["nonce"],
        sent["payload"],
    )
    assert sent["auth"] == expected


def test_a_peer_that_cannot_prove_the_token_gets_nothing(fake_bridge):
    """An impostor on the port must not be handed anything to replay."""
    fake_bridge.mode = "impostor"
    with pytest.raises(BridgePeerUntrustedError, match="could not prove"):
        client(fake_bridge).request("place_object", asset="a.png")
    assert fake_bridge.received == [], "a command was sent to an unverified peer"
    assert b"place_object" not in fake_bridge.raw


def test_an_impostor_is_not_retried(fake_bridge):
    fake_bridge.mode = "impostor"
    with pytest.raises(BridgePeerUntrustedError):
        client(fake_bridge).request("ping")
    hellos = [row for row in fake_bridge.raw.split(b"\n") if b"hello" in row]
    assert len(hellos) == 1, f"retried a peer that failed the challenge: {len(hellos)}"


def test_a_pre_24_mod_is_named_as_the_problem(fake_bridge):
    """An old mod answers hello with 'bad or missing token', which is a
    confusing thing to report as an auth failure."""
    fake_bridge.mode = "old_mod"
    with pytest.raises(BridgeProtocolError, match="older than this package"):
        client(fake_bridge).request("ping")


def test_params_are_forwarded(fake_bridge):
    client(fake_bridge).request("place_object", asset="a.png", x=1, y=2)
    sent = fake_bridge.received[0]
    assert sent["asset"] == "a.png"
    assert sent["x"] == 1


def test_command_error_raises_with_cmd_and_params(fake_bridge):
    fake_bridge.responses["place_object"] = {"ok": False, "error": "no map open"}
    with pytest.raises(BridgeCommandError) as exc:
        client(fake_bridge).request("place_object", asset="a.png")
    assert "no map open" in str(exc.value)
    assert exc.value.cmd == "place_object"
    assert exc.value.params["asset"] == "a.png"


def test_a_companion_tool_sent_to_the_bridge_says_where_it_lives(fake_bridge):
    fake_bridge.responses["validate_placements"] = {
        "ok": False,
        "error": "unknown cmd: validate_placements",
    }
    with pytest.raises(BridgeCommandError) as exc:
        client(fake_bridge).request("validate_placements")
    assert "battlemap_mcp.server.validate_placements()" in str(exc.value)
    assert "not stale" in str(exc.value)


def test_companion_tools_are_exactly_the_tools_the_bridge_lacks():
    import asyncio
    import re
    from pathlib import Path

    from battlemap_mcp import server

    tools = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    source = (
        Path(__file__).resolve().parents[2] / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"
    ).read_text(encoding="utf-8")
    start = source.index("\tmatch cmd:")
    end = source.index('_: return _err("unknown cmd', start)
    commands = set(re.findall(r'^\t\t"([a-z_0-9]+)"', source[start:end], re.M))
    assert tools - commands == COMPANION_TOOLS


def test_malformed_response_raises_protocol_error(fake_bridge):
    fake_bridge.mode = "malformed"
    with pytest.raises(BridgeProtocolError):
        client(fake_bridge).request("ping")


def test_empty_response_raises_protocol_error(fake_bridge):
    fake_bridge.mode = "empty"
    with pytest.raises(BridgeProtocolError):
        client(fake_bridge).request("ping")


def test_death_mid_request_names_the_last_command(fake_bridge):
    fake_bridge.mode = "die"
    with pytest.raises(BridgeUnavailableError) as exc:
        client(fake_bridge).request("draw_wall", points=[[0, 0], [1, 1]])
    assert exc.value.last_command is not None
    assert exc.value.last_command["cmd"] == "draw_wall"
    assert "draw_wall" in str(exc.value)


def test_refused_connection_reports_unavailable():
    c = BridgeClient(port=1, timeout=1.0, token="t")
    with pytest.raises(BridgeUnavailableError):
        c.request("ping")


def test_a_silent_listener_is_reported_as_a_busy_editor_not_a_missing_one():
    """Telling the user to check whether Dungeondraft is running sent them the
    wrong way; it was running, and the window was what needed looking at.
    """
    import socket

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        c = BridgeClient(port=listener.getsockname()[1], timeout=0.3, token="t")
        with pytest.raises(BridgeUnavailableError) as exc:
            c.request("ping")
    message = str(exc.value)
    assert "not answering" in message
    assert "Is Dungeondraft running" not in message


def _token_folders(tmp_path, monkeypatch, *, newer_sibling: bool):
    import os

    from battlemap_mcp import bridge_client

    # Neutral names: the public export renames this package's state folder.
    mine = tmp_path / "release-state" / "mcp_bridge_token"
    mine.parent.mkdir()
    mine.write_text("old")
    os.utime(mine, (1_000_000, 1_000_000))
    other = tmp_path / "dev-state" / "mcp_bridge_token"
    other.parent.mkdir()
    other.write_text("new")
    stamp = 2_000_000 if newer_sibling else 500_000
    os.utime(other, (stamp, stamp))
    monkeypatch.delenv("BATTLEMAP_MCP_TOKEN_FILE", raising=False)
    monkeypatch.setattr(bridge_client, "_token_path", lambda: mine)
    return mine, other


def test_a_token_mismatch_names_a_newer_token_elsewhere(tmp_path, monkeypatch):
    from battlemap_mcp.bridge_client import token_mismatch_hint

    mine, other = _token_folders(tmp_path, monkeypatch, newer_sibling=True)
    hint = token_mismatch_hint()
    assert str(mine) in hint
    assert f"A newer token is at {other}" in hint


def test_an_older_sibling_token_is_not_blamed(tmp_path, monkeypatch):
    from battlemap_mcp.bridge_client import token_mismatch_hint

    _token_folders(tmp_path, monkeypatch, newer_sibling=False)
    hint = token_mismatch_hint()
    assert "newer token" not in hint
    assert "different copy of the bridge" in hint


def test_an_impostor_error_says_where_the_token_came_from(fake_bridge):
    fake_bridge.mode = "impostor"
    with pytest.raises(BridgePeerUntrustedError, match="read its token from"):
        client(fake_bridge).request("ping")


def test_a_dead_bridge_error_does_not_leak_the_token():
    from battlemap_mcp.errors import BridgeUnavailableError

    exc = BridgeUnavailableError(
        "The bridge accepted the connection but sent no response.",
        last_command={"cmd": "place_object", "token": "s3cret-token-value", "asset": "x.png"},
    )
    assert "s3cret-token-value" not in str(exc)
    assert "s3cret-token-value" not in repr(exc.last_command)
    assert exc.last_command["token"] == "<redacted>"
    # the diagnostic value is kept: you can still see which command died
    assert "place_object" in str(exc)


class _DeadSocket:
    """Connects, accepts the write, then goes away without replying."""

    def __init__(self):
        self.sent = b""

    def settimeout(self, _timeout):
        pass

    def sendall(self, data):
        self.sent += data

    def recv(self, _n):
        return b""

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_a_connect_failure_re_resolves_a_moved_port(monkeypatch):
    from battlemap_mcp import bridge_client as bc
    from battlemap_mcp.errors import BridgeUnavailableError

    ports = iter([12345, 23456])
    monkeypatch.setattr(bc, "_resolve_port", lambda: next(ports))
    client = bc.BridgeClient(token="t")

    tried: list[int] = []

    def refuse(address, timeout=None):
        tried.append(address[1])
        raise OSError("connection refused")

    monkeypatch.setattr(bc.socket, "create_connection", refuse)
    with pytest.raises(BridgeUnavailableError):
        client.request("ping")
    assert tried == [12345, 23456], "it must re-resolve and try the new port once"


def test_a_failure_after_the_request_was_sent_is_never_replayed(monkeypatch):
    from battlemap_mcp import bridge_client as bc
    from battlemap_mcp.errors import BridgeUnavailableError

    resolves: list[int] = []

    def resolve():
        resolves.append(1)
        return 12345

    monkeypatch.setattr(bc, "_resolve_port", resolve)
    client = bc.BridgeClient(token="t")
    connects: list[int] = []

    def connect(address, timeout=None):
        connects.append(address[1])
        return _DeadSocket()

    monkeypatch.setattr(bc.socket, "create_connection", connect)
    with pytest.raises(BridgeUnavailableError):
        client.request("place_object", asset="x.png")
    assert len(connects) == 1, "a command already on the wire must not be sent twice"


class _SocketThatFailsAfterSending:
    """Handshakes successfully, accepts the command, then fails on the reply.

    Protocol 24 puts a challenge round trip in front of every command, so a
    fake that fails on the first recv never lets the command out — which is a
    different scenario (see the handshake-failure test below). This one answers
    hello correctly with token "t" so the command really does reach the wire.
    """

    def __init__(self, failure):
        self.failure = failure
        self.sent = b""
        self._replies: list[bytes] = []

    def settimeout(self, _timeout):
        pass

    def sendall(self, data):
        import hashlib
        import hmac
        import json

        self.sent += data
        for line in data.split(b"\n"):
            if not line:
                continue
            request = json.loads(line)
            if request.get("cmd") != "hello":
                continue
            server_nonce = "b" * 32
            message = f"dd-mcp/25|server|{request['nonce']}|{server_nonce}"
            proof = hmac.new(b"t", message.encode(), hashlib.sha256).hexdigest()
            self._replies.append(
                json.dumps(
                    {"ok": True, "result": {"protocol": 25, "nonce": server_nonce, "proof": proof}}
                ).encode()
                + b"\n"
            )

    def recv(self, _n):
        if self._replies:
            return self._replies.pop(0)
        raise self.failure

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


@pytest.mark.parametrize(
    "failure",
    [TimeoutError("timed out"), ConnectionResetError("reset by peer"), OSError("broken pipe")],
    ids=["timeout", "reset", "oserror"],
)
def test_a_mutation_is_never_replayed_when_the_reply_fails(monkeypatch, failure):
    """The connect and the conversation were wrapped in ONE `except OSError`, so
    a recv timeout looked like a connect failure, the port was re-resolved and
    the command was SENT AGAIN. place_object ran twice."""
    from battlemap_mcp import bridge_client as bc
    from battlemap_mcp.errors import BridgeUnavailableError

    ports = iter([12345, 23456])
    monkeypatch.setattr(bc, "_resolve_port", lambda: next(ports))
    client = bc.BridgeClient(token="t")
    sockets: list[_SocketThatFailsAfterSending] = []

    def connect(_address, timeout=None):
        sockets.append(_SocketThatFailsAfterSending(failure))
        return sockets[-1]

    monkeypatch.setattr(bc.socket, "create_connection", connect)
    with pytest.raises(BridgeUnavailableError) as excinfo:
        client.request("place_object", asset="barrel.png", x=1, y=2)

    assert len(sockets) == 1, "the request must not be sent a second time"
    sent_once = sum(1 for sock in sockets if b"place_object" in sock.sent)
    assert sent_once == 1
    assert excinfo.value.last_command is not None, (
        "a failure after sending must carry last_command; that is what stops the replay"
    )
    assert "token" not in excinfo.value.last_command, "protocol 24 sends no token"


def test_a_handshake_failure_is_safe_to_retry(monkeypatch):
    """The mirror of the test above. If the connection dies during the
    challenge, the command never went out, so re-resolving the port and trying
    again cannot run a mutation twice — and must not be forbidden as if it
    could."""
    from battlemap_mcp import bridge_client as bc
    from battlemap_mcp.errors import BridgeUnavailableError

    ports = iter([12345, 23456])
    monkeypatch.setattr(bc, "_resolve_port", lambda: next(ports))
    client = bc.BridgeClient(token="t")
    sockets: list[_SocketThatFailsAfterSending] = []

    class _DiesDuringHandshake(_SocketThatFailsAfterSending):
        def sendall(self, data):
            self.sent += data  # never answers hello

    def connect(_address, timeout=None):
        sockets.append(_DiesDuringHandshake(ConnectionResetError("reset")))
        return sockets[-1]

    monkeypatch.setattr(bc.socket, "create_connection", connect)
    with pytest.raises(BridgeUnavailableError, match="never sent"):
        client.request("place_object", asset="barrel.png", x=1, y=2)

    assert len(sockets) == 2, "a failure before the command was sent should retry"
    assert not any(b"place_object" in sock.sent for sock in sockets), (
        "the mutation must never reach the wire when the handshake failed"
    )


def test_a_failure_while_sending_is_also_never_replayed(monkeypatch):
    from battlemap_mcp import bridge_client as bc
    from battlemap_mcp.errors import BridgeUnavailableError

    # Two different ports, so the old code WOULD have re-resolved and retried:
    # pinning one port hides the bug, because the retry is skipped when the
    # re-resolved port is unchanged.
    ports = iter([12345, 23456])
    monkeypatch.setattr(bc, "_resolve_port", lambda: next(ports))
    client = bc.BridgeClient(token="t")
    attempts = []

    class _RefusesTheWrite(_SocketThatFailsAfterSending):
        """Completes the challenge, then refuses the write that carries the
        command — which is the write whose outcome is unknowable."""

        def sendall(self, data):
            if b'"hello"' in data:
                super().sendall(data)
                return
            raise BrokenPipeError("gone")

    def connect(_address, timeout=None):
        attempts.append(1)
        return _RefusesTheWrite(OSError("unused"))

    monkeypatch.setattr(bc.socket, "create_connection", connect)
    with pytest.raises(BridgeUnavailableError):
        client.request("delete_element", id=7)
    assert len(attempts) == 1
