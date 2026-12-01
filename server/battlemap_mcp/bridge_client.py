"""Thin TCP client for the Dungeondraft MCP bridge mod.

Each request opens a short-lived connection, verifies a challenge, then sends
one authenticated request and verifies its response. See PROTOCOL.md.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import hmac
import json
import os
import pathlib
import re
import secrets
import socket
import sys
import threading
import time
from collections.abc import Iterator
from typing import Any

from . import timing
from .errors import (
    BridgeCommandError,
    BridgeError,
    BridgeHandshakeUntrustedError,
    BridgePeerUntrustedError,
    BridgeProtocolError,
    BridgeUnavailableError,
    MapReplacedError,
)
from .state_paths import state_dir

# Protocol 25 authenticates complete messages, not just connection nonces.
PROTOCOL_VERSION = 25
MAX_HELLO_BYTES = 16384
MAX_RESPONSE_BYTES = 32 * 1024 * 1024

# The mod binds this first and walks upward only if it is taken; see _resolve_port.
DEFAULT_PORT = 8787

COMPANION_TOOLS = frozenset(
    {
        "arrange_objects",
        "clear_captures",
        "create_image_pack",
        "crop_map",
        "export_dd2vtt",
        "get_export",
        "get_skill",
        "import_dd2vtt",
        "inspect_dungeondraft_installation",
        "inspect_map_file",
        "install_dungeondraft_bridge",
        "prepare_map_with_packs",
        "sample_colors",
        "search_pack_contents",
        "update_companion",
        "validate_floorplan",
        "validate_placements",
        "validate_scene",
    }
)

# Godot 3.4.2 never joins a UTF-16 surrogate pair: on Windows `utf8()` writes
# each half of one as its own 3-byte sequence (CESU-8), and its JSON parser
# keeps each `\uXXXX` separate. Both reach Python as lone surrogates.
_SURROGATE = re.compile("[\ud800-\udfff]")
# A half as sent raw, or as an escape json.loads may leave unpaired.
_HALF_OR_ESCAPE = re.compile("[\ud800-\udfff]|\\\\u[dD][89a-fA-F]")


def _joined(value: Any) -> Any:
    """`value` with surrogate pairs joined into their characters, recursively.

    A lone half becomes U+FFFD: the MCP boundary serialises results to UTF-8,
    which cannot encode one.
    """
    if isinstance(value, str):
        if not _SURROGATE.search(value):
            return value
        return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, dict):
        return {_joined(k): _joined(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_joined(v) for v in value]
    return value


__all__ = [
    "BridgeClient",
    "BridgeError",
    "BridgeCommandError",
    "BridgePeerUntrustedError",
    "BridgeProtocolError",
    "BridgeUnavailableError",
]


def _state_file(name: str, *, _platform: str | None = None) -> pathlib.Path:
    """Integration-owned state; never fall back to Dungeondraft's shared root."""
    return state_dir(_platform=_platform if _platform is not None else sys.platform) / name


def _token_path() -> pathlib.Path:
    override = os.environ.get("BATTLEMAP_MCP_TOKEN_FILE")
    return pathlib.Path(override) if override else _state_file("mcp_bridge_token")


def _written(path: pathlib.Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def token_mismatch_hint() -> str:
    """Where this companion's token came from, and whether a newer one exists."""
    path = _token_path()
    mine = _written(path)
    stamp = (
        "" if mine is None else f", written {time.strftime('%Y-%m-%d %H:%M', time.localtime(mine))}"
    )
    hint = f"This companion read its token from {path}{stamp}."
    newer: list[tuple[float, pathlib.Path]] = []
    if "BATTLEMAP_MCP_TOKEN_FILE" not in os.environ:
        try:
            for folder in path.parent.parent.iterdir():
                candidate = folder / path.name
                written = _written(candidate) if folder != path.parent else None
                if written is not None and (mine is None or written > mine):
                    newer.append((written, candidate))
        except OSError:
            pass
    if newer:
        newest = max(newer)[1]
        return (
            f"{hint} A newer token is at {newest}: Dungeondraft is probably running a "
            "different copy of the bridge (a development build or another release) that "
            "keeps its state there. Use the mod and companion from the same release, keep "
            "one bridge copy in the mods folder, and restart Dungeondraft."
        )
    return (
        f"{hint} Dungeondraft may be running a different copy of the bridge. Use the mod "
        "and companion from the same release, keep one bridge copy in the mods folder, "
        "and restart Dungeondraft."
    )


def _resolve_token() -> str:
    """Read the shared token the mod wrote at startup.

    A missing file is a loud failure, never a silent fall back to an
    unauthenticated request: the protection has to fail visibly or it quietly
    disappears the first time something moves.
    """
    path = _token_path()
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise BridgeUnavailableError(
            f"Could not read the bridge token at {path}. Start Dungeondraft with "
            f"the Battlemap MCP Bridge mod enabled — it writes this file at startup. ({exc})"
        ) from exc
    if not token:
        raise BridgeUnavailableError(f"Bridge token file is empty: {path}")
    return token


# Where to find the bridge, one resolver for every caller. Highest
# first: an explicit BridgeClient argument, then these variables in order, then
# (port only) the file the mod publishes, then the default. DD_BRIDGE_PORT
# leads because the MCP server has always honoured it over the rest; the
# BATTLEMAP_MCP_ name is what scripts and the docs use.
HOST_ENV = "DD_BRIDGE_HOST"
PORT_ENVS = ("DD_BRIDGE_PORT", "BATTLEMAP_MCP_PORT")
DEFAULT_HOST = "127.0.0.1"


def configured_host() -> str:
    """The bridge host: DD_BRIDGE_HOST when set, else loopback."""
    return os.environ.get(HOST_ENV, "").strip() or DEFAULT_HOST


def configured_port() -> int | None:
    """The port a variable names, or None. A bad value is named, never guessed.

    A port variable with a stray quote or `auto` in a client config used to
    stop the MCP server at import, or fail the first call with a bare
    ValueError.
    """
    for name in PORT_ENVS:
        value = os.environ.get(name, "").strip()
        if not value:
            continue
        port = int(value) if value.isdecimal() else 0
        if not 1 <= port <= 65535:
            raise BridgeUnavailableError(
                f"{name}={value!r} is not a port number (1-65535). Fix or unset it "
                "in the MCP client's configuration."
            )
        return port
    return None


def _resolve_port() -> int:
    """Find the port the live mod instance bound.

    Opening a map orphans the previous instance's listener on its port (see
    start() in the mod), so the newest instance walks to the next free one and
    writes it here. A missing or unreadable file is not an error — it just means
    the default, which is right for the common case of a single map opened since
    launch, and for any mod older than protocol 19.
    """
    override = configured_port()
    if override is not None:
        return override
    try:
        return int(_state_file("mcp_bridge_port").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return DEFAULT_PORT


MAP_REPLACED_PREFIX = "map_replaced:"

BUSY_HINT = (
    "Dungeondraft appears to be running but not answering: a map may still be "
    "loading, a dialog may be open in the editor, or a load may have hung. "
    "Check the Dungeondraft window before restarting it. "
)
# Kept at module level: nested in the request below, a longer bridge name
# pushed this line past the length limit.
NOT_RUNNING_HINT = (
    "Is Dungeondraft running with the Battlemap MCP Bridge mod enabled and a map open? "
)


class BridgeClient:
    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        timeout: float = 5.0,
        token: str | None = None,
    ):
        self.host = host if host is not None else configured_host()
        self._explicit_port = port
        self.timeout = timeout
        self._explicit_token = token
        # Names this client's edits in the bridge's history, so a checkpoint
        # rolls back only this session's work and never another client's.
        self.session = secrets.token_hex(6)
        # The bridge instance that sent this thread's last authenticated reply
        # (PROTOCOL.md, "Bridge instance"). Per thread, so tools running
        # side by side never read each other's.
        self._replies = threading.local()
        # Whether the newest reply carried the field at all: a bridge older
        # than 1.5.0 reports its instance only inside ping and get_status.
        self.reports_instance = False

    @property
    def last_instance(self) -> int | None:
        """The instance that answered this thread's last request, if it said."""
        return getattr(self._replies, "instance", None)

    @property
    def pinned_instance(self) -> int | None:
        """The instance this thread's requests are pinned to, if any."""
        return getattr(self._replies, "pin", None)

    @contextlib.contextmanager
    def pinned(self, instance: int | None) -> Iterator[None]:
        """Pin this thread's requests to one bridge instance while inside.

        Each request then carries `expect_instance`, and a bridge that is not
        that instance (another map was opened) refuses it before running
        anything, as MapReplacedError. A tool that edits by readings taken
        earlier uses this so its later edits cannot reach another map. None
        pins nothing; a bridge older than 1.5.0 ignores the field.
        """
        previous = self.pinned_instance
        self._replies.pin = instance
        try:
            yield
        finally:
            self._replies.pin = previous

    @property
    def keeping_one_map(self) -> bool:
        """Whether this thread is inside one_map() and not pinned yet."""
        return getattr(self._replies, "first", False) and self.pinned_instance is None

    @contextlib.contextmanager
    def one_map(self) -> Iterator[None]:
        """Pin this thread's requests to whichever instance answers the first one.

        For a tool that reads the map and then edits by what it read, without
        a status reading of its own to pin to. Inside an outer pin it changes
        nothing.
        """
        if self.pinned_instance is not None or getattr(self._replies, "first", False):
            yield
            return
        self._replies.first = True
        try:
            yield
        finally:
            self._replies.first = False
            self._replies.pin = None

    def _note_instance(self, resp: dict) -> None:
        instance = resp.get("bridge_instance")
        # bool is an int: never let a stray `true` pass for an instance.
        if not isinstance(instance, int) or isinstance(instance, bool):
            instance = None
        self._replies.instance = instance
        self.reports_instance = instance is not None
        if instance is not None and self.keeping_one_map:
            self._replies.pin = instance

    @functools.cached_property
    def port(self) -> int:
        """Resolve the port on first use, for the same reason as `token`: the
        MCP server constructs a client at import time, before the mod has
        written the file that says where it is listening."""
        return self._explicit_port if self._explicit_port is not None else _resolve_port()

    @functools.cached_property
    def token(self) -> str:
        """Resolve the bridge token on first use, not at construction time.

        Constructing a `BridgeClient` must never touch the filesystem: the MCP
        server builds one at module import time, before Dungeondraft (and the
        mod that writes the token file) has necessarily started. Deferring
        resolution to first access means the loud failure in `_resolve_token`
        still happens — just on first `request()` instead of on import.
        """
        return self._explicit_token if self._explicit_token is not None else _resolve_token()

    def request(self, cmd: str, /, **params: Any) -> dict:
        """Send one command within the client's own deadline (`self.timeout`)."""
        return self.request_within(None, cmd, **params)

    def request_within(self, timeout: float | None, cmd: str, /, **params: Any) -> dict:
        """Send one command; safely refresh changed local connection settings.

        The token and port are cached for the client's lifetime, and the MCP
        server holds one client for the life of the process. A token rewritten
        under it is caught while authenticating hello, before any command is
        sent, and is the only token refresh: once a command is on the wire it
        is never sent again, whatever the error says.

        `timeout` (seconds) replaces the client's deadline for this command
        only; None keeps `self.timeout`. It is never sent to the mod,
        and any keyword, `timeout` included, is a command parameter.
        """
        try:
            return self._request(cmd, timeout, **params)
        except BridgeHandshakeUntrustedError:
            changed = False
            if self._explicit_port is None:
                previous_port = self.__dict__.pop("port", None)
                changed = previous_port is not None and self.port != previous_port
            if self._explicit_token is None:
                previous_token = self.__dict__.pop("token", None)
                changed = (previous_token is not None and self.token != previous_token) or changed
            if not changed:
                raise
            return self._request(cmd, timeout, **params)
        except BridgeUnavailableError as exc:
            if self._explicit_port is not None or exc.last_command is not None:
                raise
            if "port" not in self.__dict__:
                raise
            stale = self.__dict__.pop("port")
            if self.port == stale:
                raise
            return self._request(cmd, timeout, **params)

    @staticmethod
    def _proof(token: str, role: str, client_nonce: str, server_nonce: str) -> str:
        message = f"{PROTOCOL_VERSION}|{role}|{client_nonce}|{server_nonce}"
        return hmac.new(
            token.encode("utf-8"), f"dd-mcp/{message}".encode(), hashlib.sha256
        ).hexdigest()

    @staticmethod
    def _message_proof(
        token: str, role: str, client_nonce: str, server_nonce: str, payload: str
    ) -> str:
        # One command per connection, sequence 1. The final field is the exact
        # serialized payload, so Python and Godot need no JSON canonicalizer.
        message = f"dd-mcp/{PROTOCOL_VERSION}|{role}|{client_nonce}|{server_nonce}|1|{payload}"
        # surrogatepass reproduces the exact bytes a Windows bridge sent (see
        # _SURROGATE); for well-formed text it is the plain UTF-8 encoding.
        return hmac.new(
            token.encode(), message.encode("utf-8", "surrogatepass"), hashlib.sha256
        ).hexdigest()

    @staticmethod
    def _remaining(sock: socket.socket, deadline: float) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("bridge request deadline exceeded")
        sock.settimeout(remaining)

    def _handshake(self, sock: socket.socket, deadline: float) -> tuple[str, str]:
        client_nonce = secrets.token_hex(16)
        hello = {"cmd": "hello", "protocol": PROTOCOL_VERSION, "nonce": client_nonce}
        self._remaining(sock, deadline)
        sock.sendall((json.dumps(hello) + "\n").encode())
        answer = self._read_line(sock, payload=None, deadline=deadline, limit=MAX_HELLO_BYTES)
        if not answer.get("ok"):
            raise BridgeProtocolError(
                f"The bridge refused the protocol {PROTOCOL_VERSION} handshake. "
                "The mod is probably older than this package — reinstall the "
                "bridge mod and restart Dungeondraft."
            )
        result = answer.get("result")
        if not isinstance(result, dict):
            raise BridgeProtocolError("Invalid bridge handshake result")
        server_nonce = result.get("nonce")
        proof = result.get("proof")
        if (
            result.get("protocol") != PROTOCOL_VERSION
            or not isinstance(server_nonce, str)
            or len(server_nonce) != 32
            or any(c not in "0123456789abcdef" for c in server_nonce)
            or not isinstance(proof, str)
            or not proof.isascii()
            or not hmac.compare_digest(
                proof, self._proof(self.token, "server", client_nonce, server_nonce)
            )
        ):
            raise BridgeHandshakeUntrustedError(
                "The peer could not prove it knows the bridge token; the command was not "
                f"sent. {token_mismatch_hint()}"
            )
        return client_nonce, server_nonce

    def _read_line(
        self,
        sock: socket.socket,
        payload: dict | None,
        *,
        deadline: float,
        limit: int = MAX_RESPONSE_BYTES,
    ) -> dict:
        buf = bytearray()
        while True:
            self._remaining(sock, deadline)
            chunk = sock.recv(min(65536, limit + 1 - len(buf)))
            if not chunk:
                if not buf:
                    raise BridgeUnavailableError(
                        "The bridge sent no response.", last_command=payload
                    )
                raise BridgeProtocolError("Bridge response ended before its newline")
            newline = chunk.find(b"\n")
            buf.extend(chunk if newline < 0 else chunk[:newline])
            if len(buf) > limit:
                raise BridgeProtocolError("Bridge response exceeded the byte limit")
            if newline >= 0:
                break
        try:
            result = json.loads(buf.decode("utf-8", "surrogatepass"))
        except (ValueError, UnicodeDecodeError, RecursionError) as exc:
            raise BridgeProtocolError("Unparseable response from bridge") from exc
        if not isinstance(result, dict):
            raise BridgeProtocolError("Bridge response must be a JSON object")
        return result

    def _verify_response(self, envelope: dict, nonces: tuple[str, str]) -> dict:
        body = envelope.get("payload")
        proof = envelope.get("auth")
        if (
            envelope.get("seq") != 1
            or not isinstance(body, str)
            or not isinstance(proof, str)
            or not proof.isascii()
            or not hmac.compare_digest(
                proof, self._message_proof(self.token, "response", *nonces, body)
            )
        ):
            raise BridgePeerUntrustedError(
                "Bridge response authentication failed; "
                "the command may have executed and was not retried."
            )
        try:
            result = json.loads(body)
            if _HALF_OR_ESCAPE.search(body):
                result = _joined(result)
        except (ValueError, RecursionError) as exc:
            raise BridgeProtocolError("Invalid authenticated response") from exc
        if not isinstance(result, dict):
            raise BridgeProtocolError("Authenticated response must be an object")
        return result

    def _request(self, cmd: str, timeout: float | None = None, /, **params: Any) -> dict:
        started = time.perf_counter()
        received = [0]
        try:
            return self._exchange(
                cmd, params, received, self.timeout if timeout is None else timeout
            )
        finally:
            timing.bridge_request(time.perf_counter() - started, received[0])

    def _exchange(
        self, cmd: str, params: dict[str, Any], received: list[int], timeout: float
    ) -> dict:
        payload = {"cmd": cmd, "session": self.session, **params}
        pin = self.pinned_instance
        if pin is not None:
            # A string: Godot parses JSON numbers as doubles.
            payload["expect_instance"] = str(pin)
        deadline = time.monotonic() + timeout

        # Connecting and talking are separated so the two failures stay
        # distinguishable. Wrapping both in one `except OSError` made every
        # socket error look like a connect failure, including a recv timeout or
        # a reset — and request() then re-resolved the port and SENT THE
        # COMMAND AGAIN. A mutation that may already have executed was replayed.
        try:
            sock = socket.create_connection((self.host, self.port), timeout=timeout)
        except OSError as exc:
            # Nothing was sent. Safe for request() to re-resolve and retry.
            raise BridgeUnavailableError(
                f"Could not reach the Dungeondraft MCP bridge on {self.host}:{self.port}. "
                + (BUSY_HINT if isinstance(exc, TimeoutError) else NOT_RUNNING_HINT)
                + f"({exc})"
            ) from exc

        # Set the moment the command could have reached the mod. A failure
        # before that point cannot have executed anything, so request() is free
        # to re-resolve the port and try again; after it, a replay could run a
        # mutation twice, and last_command is what forbids that.
        command_sent = False
        try:
            with sock:
                nonces = self._handshake(sock, deadline)
                body = json.dumps(payload, ensure_ascii=False)
                auth = self._message_proof(self.token, "request", *nonces, body)
                # Raw, not \u-escaped: the bridge MACs the payload String it
                # parses out of this line, and Godot parses an escaped pair
                # into two lone halves that re-encode as 6 bytes, not 4.
                envelope = {"payload": body, "seq": 1, "auth": auth}
                data = (json.dumps(envelope, ensure_ascii=False) + "\n").encode()
                self._remaining(sock, deadline)
                command_sent = True
                sock.sendall(data)
                envelope = self._read_line(sock, payload=payload, deadline=deadline)
                received[0] = len(str(envelope.get("payload", "")).encode("utf-8", "surrogatepass"))
                resp = self._verify_response(envelope, nonces)
        except OSError as exc:
            if not command_sent:
                raise BridgeUnavailableError(
                    f"The bridge stopped responding on {self.host}:{self.port} during the "
                    f"handshake ({exc}); the command was never sent. {BUSY_HINT}"
                ) from exc
            # The request is ALREADY on the wire. A timeout or a reset says
            # nothing about whether the mod ran it, so this carries
            # last_command, which is what stops request() replaying it.
            raise BridgeUnavailableError(
                f"The bridge stopped responding on {self.host}:{self.port} after the "
                f"request was sent ({exc}); it may or may not have been executed.",
                last_command=payload,
            ) from exc

        self._note_instance(resp)
        if not resp.get("ok"):
            message = resp.get("error", "unknown bridge error")
            if cmd in COMPANION_TOOLS and str(message).startswith("unknown cmd"):
                message = (
                    f"{message}. {cmd} is computed by the companion, not the bridge: "
                    f"call battlemap_mcp.server.{cmd}() instead. The bridge is not stale."
                )
            if pin is not None and str(message).startswith(MAP_REPLACED_PREFIX):
                raise MapReplacedError(message, cmd=cmd, params=params)
            raise BridgeCommandError(message, cmd=cmd, params=params)
        return resp.get("result", {})
