"""A fake bridge that speaks the real wire protocol over a real socket.

Mocking the socket away would leave the framing and buffering code — the part
most likely to be wrong — untested. This runs a real TCP server on an ephemeral
port so tests exercise the actual read path with Dungeondraft closed.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import queue
import secrets
import socket
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

from battlemap_mcp.bridge_client import PROTOCOL_VERSION, BridgeClient

# server/tools holds standalone scripts
# that import each other by bare name. Put it on sys.path once for the whole
# session, so no test file depends on another having patched the path first.
TOOLS_DIR = str(Path(__file__).resolve().parents[1] / "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)


def _create_file_symlink_or_skip(
    link: Path, target: Path | str, *, target_is_directory: bool = False
) -> None:
    """Create a link or skip only when Windows denies that capability."""
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows symlink creation requires Developer Mode or elevated privileges")
        raise


@pytest.fixture(autouse=True)
def _no_update_check(monkeypatch):
    """Tests never reach GitHub; test_updates.py turns the check back on."""
    monkeypatch.setenv("BATTLEMAP_MCP_UPDATE_CHECK", "0")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """Fail a test during which a host other than this machine is looked up.

    The update check and skill fetch swallow every failure, so a leaked request
    would otherwise pass silently. Proxies are off: through a local one, the
    only lookup would be of this machine.
    """
    attempts: list[str] = []
    resolve = socket.getaddrinfo

    def loopback_only(host, *args, **kwargs):
        if host not in (None, "localhost", "127.0.0.1", "::1"):
            attempts.append(str(host))
            raise socket.gaierror(socket.EAI_NONAME, "tests are offline")
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", loopback_only)
    monkeypatch.setattr(urllib.request, "getproxies", dict)
    yield
    assert not attempts, f"the test tried to reach the network: {attempts}"


@pytest.fixture
def no_trusted_keys(monkeypatch):
    """A build with an empty trusted list: nothing downloaded is trusted."""
    from battlemap_mcp import signed_manifest

    monkeypatch.setattr(signed_manifest, "TRUSTED_KEYS", ())


@pytest.fixture(autouse=True)
def _isolated_user_files(monkeypatch, tmp_path_factory):
    """No test reads or writes a real user file.

    Anything derived from the home directory (Claude Code and Desktop config,
    Dungeondraft's config.ini, the bridge's state folder) resolves under
    a throwaway directory. Tests that need a specific location still override it themselves.
    """
    # A separate directory, so a test's own tmp_path/"home" cannot collide.
    home = tmp_path_factory.mktemp("isolated_home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)  # fall back under HOME
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)  # fall back under HOME
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)  # fall back under HOME
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("BATTLEMAP_MCP_ASSETS_DIR", str(home / "assets"))
    monkeypatch.delenv("BATTLEMAP_MCP_TOKEN_FILE", raising=False)  # tests set their own


@pytest.fixture(autouse=True)
def _isolated_panel_settings(monkeypatch, tmp_path):
    """Never read the real Dungeondraft panel's settings from a test."""
    from battlemap_mcp import user_settings

    monkeypatch.setattr(user_settings, "path", lambda: tmp_path / "panel-settings.json")
    monkeypatch.setattr(user_settings, "_cache", None)


@pytest.fixture
def read_line():
    """One line from a child's pipe, or a failure: never a hung suite."""

    def read(stream, timeout: float = 30.0):
        got: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: got.put(stream.readline()), daemon=True).start()
        try:
            return got.get(timeout=timeout)
        except queue.Empty:
            pytest.fail(f"the child wrote no line within {timeout}s")

    return read


@pytest.fixture
def load_fresh(monkeypatch):
    """Run a module's import again under another name.

    `importlib.reload` would rebuild the shared module's globals (its bridge
    client among them) for every later test in the session.
    """

    def load(module):
        package, _, name = module.__name__.rpartition(".")
        alias = f"{package}.{name}_fresh" if package else f"{name}_fresh"
        spec = importlib.util.spec_from_file_location(alias, module.__file__)
        fresh = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, alias, fresh)
        spec.loader.exec_module(fresh)
        return fresh

    return load


@pytest.fixture
def create_file_symlink_or_skip():
    return _create_file_symlink_or_skip


class FakeBridge:
    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self._sock.settimeout(0.05)
        self.port: int = self._sock.getsockname()[1]
        self.responses: dict[str, dict] = {}
        # Set a callable taking the request dict to vary the reply per call —
        # `responses` alone cannot express "fail the first attempt, succeed the
        # retry", which is what the auth-retry path needs.
        self.handler = None
        self.received: list[dict] = []
        self.envelopes: list[dict] = []
        self.mode: str = "normal"
        # Exact payload bytes to answer with, framed the way Godot frames
        # them: written raw inside the envelope, never \u-escaped, with the
        # MAC over those bytes. For encodings json.dumps cannot produce.
        self.raw_payload: bytes | None = None
        # The shared secret this fake proves it knows. Tests that want an
        # impostor set mode="impostor" (answers hello with a wrong proof) or
        # mode="old_mod" (refuses hello, like a pre-24 bridge).
        self.token: str = "t"
        # Every byte the client ever sent, so a test can assert the token was
        # not among them.
        self.raw: bytes = b""
        # The hello reply this fake sent, so a test can recompute the expected proof.
        self.sent_hello: dict = {}
        # One entry per handshake: the nonces and the token used for it.
        self.handshakes: list[dict] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                # Either the accept-loop timeout expired (harmless — loop
                # around and check _stop again) or close() tore the socket
                # down from under us. Either way this is not a real failure.
                continue
            conn.settimeout(10)  # a silent client must not hold the thread
            with conn:
                buf = b""
                authenticated = False
                while True:
                    while b"\n" not in buf:
                        try:
                            chunk = conn.recv(4096)
                        except TimeoutError:
                            chunk = b""
                        if not chunk:
                            break
                        self.raw += chunk
                        buf += chunk
                    if b"\n" not in buf:
                        break
                    line, _, buf = buf.partition(b"\n")
                    try:
                        req = json.loads(line)
                    except json.JSONDecodeError:
                        break
                    if req.get("cmd") == "hello":
                        reply = self._hello(req)
                        authenticated = reply.get("ok", False)
                        conn.sendall((json.dumps(reply) + "\n").encode())
                        if not authenticated:
                            break
                        continue
                    self.envelopes.append(req)
                    session = self.handshakes[-1]
                    expected = BridgeClient._message_proof(
                        session["token"],
                        "request",
                        session["client_nonce"],
                        session["server_nonce"],
                        req.get("payload", ""),
                    )
                    if req.get("seq") != 1 or not hmac.compare_digest(
                        req.get("auth", ""), expected
                    ):
                        break
                    req = json.loads(req["payload"])
                    self.received.append(req)
                    if not self._reply(conn, req):
                        break
                    break

    def _hello(self, req: dict) -> dict:
        """Protocol 25: prove we know the token, over both nonces."""
        if self.mode == "old_mod":
            return {"ok": False, "error": "bad or missing token"}
        server_nonce = secrets.token_hex(16)
        proof = self.proof("server", req.get("nonce", ""), server_nonce)
        if self.mode == "impostor":
            proof = "0" * 64
        self.handshakes.append(
            {
                "client_nonce": req.get("nonce", ""),
                "server_nonce": server_nonce,
                "token": self.token,
            }
        )
        self.sent_hello = {
            "ok": True,
            "result": {"protocol": PROTOCOL_VERSION, "nonce": server_nonce, "proof": proof},
        }
        return self.sent_hello

    def proof(self, role: str, client_nonce: str, server_nonce: str) -> str:
        message = f"dd-mcp/{PROTOCOL_VERSION}|{role}|{client_nonce}|{server_nonce}"
        return hmac.new(self.token.encode(), message.encode(), hashlib.sha256).hexdigest()

    def _reply(self, conn, req: dict) -> bool:

        if self.mode == "die":
            return False  # close without replying
        if self.mode == "empty":
            conn.sendall(b"\n")
            return False
        if self.mode == "malformed":
            conn.sendall(b"{not json\n")
            return False

        session = self.handshakes[-1]
        if self.raw_payload is not None:
            prefix = (
                f"dd-mcp/{PROTOCOL_VERSION}|response|"
                f"{session['client_nonce']}|{session['server_nonce']}|1|"
            ).encode()
            auth = hmac.new(
                session["token"].encode(), prefix + self.raw_payload, hashlib.sha256
            ).hexdigest()
            quoted = self.raw_payload.replace(b"\\", b"\\\\").replace(b'"', b'\\"')
            conn.sendall(b'{"auth":"' + auth.encode() + b'","payload":"' + quoted + b'","seq":1}\n')
            return True
        if self.handler is not None:
            body = self.handler(req)
        else:
            body = self.responses.get(req.get("cmd", ""), {"ok": True, "result": {}})
        payload = json.dumps(body)
        envelope = {
            "seq": 1,
            "payload": payload,
            "auth": BridgeClient._message_proof(
                session["token"],
                "response",
                session["client_nonce"],
                session["server_nonce"],
                payload,
            ),
        }
        if self.mode == "bad_response_auth":
            envelope["auth"] = "0" * 64
        conn.sendall((json.dumps(envelope) + "\n").encode())
        return True

    def close(self) -> None:
        self._stop.set()
        self._sock.close()
        self._thread.join(timeout=2.0)


@pytest.fixture
def fake_bridge():
    bridge = FakeBridge()
    yield bridge
    bridge.close()
