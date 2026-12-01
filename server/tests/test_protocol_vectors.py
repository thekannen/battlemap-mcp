"""Protocol 25 MAC format, pinned on both sides independently.

The fake bridge in conftest computes its expected MACs with the client's own
``_message_proof``, so a change to the format on the client side alone passed
every offline test while breaking every real connection. These vectors come
from docs/PROTOCOL.md, not from the client:

    hello proof:  dd-mcp/25|server|<client nonce>|<mod nonce>
    request MAC:  dd-mcp/25|request|<client nonce>|<mod nonce>|1|<payload>
    response MAC: dd-mcp/25|response|<client nonce>|<mod nonce>|1|<payload>

HMAC-SHA256, UTF-8 token as key, lowercase hex. The hex digests below were
computed with ``openssl dgst -sha256 -hmac`` over those strings, so neither
Python's ``hmac`` nor the client's code produced them. The mod's half is
checked by rendering the format strings read from ``mcp_bridge.gd`` itself.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import socket
import threading
from pathlib import Path

from battlemap_mcp.bridge_client import PROTOCOL_VERSION, BridgeClient

TOKEN = "golden-token-ünï"
CLIENT_NONCE = "00112233445566778899aabbccddeeff"
SERVER_NONCE = "ffeeddccbbaa99887766554433221100"
REQUEST_PAYLOAD = '{"cmd": "ping", "label": "café 😀"}'
RESPONSE_PAYLOAD = '{"ok":true,"result":{"pong":true}}'

HELLO_PROOF = "e9711b072e935608e7cadb3a31348d24bee102ab7b668be6b859a987022b4401"
REQUEST_MAC = "1d78a3265fc29adf49c85e9bb0d043e823aa6488e6845f7ca70e67ad123d0300"
RESPONSE_MAC = "56dfcee71ca80a9f9388cc4192e9cdc152adf45142a72c619285784db9277912"

MOD = (
    Path(__file__).resolve().parents[2]
    / "mod"
    / "battlemap-mcp-bridge"
    / "scripts"
    / "tools"
    / "mcp_bridge.gd"
)


def test_protocol_is_25():
    assert PROTOCOL_VERSION == 25


def test_client_hello_proof_matches_the_documented_vector():
    assert BridgeClient._proof(TOKEN, "server", CLIENT_NONCE, SERVER_NONCE) == HELLO_PROOF


def test_client_request_mac_matches_the_documented_vector():
    got = BridgeClient._message_proof(TOKEN, "request", CLIENT_NONCE, SERVER_NONCE, REQUEST_PAYLOAD)
    assert got == REQUEST_MAC


def test_client_response_mac_matches_the_documented_vector():
    got = BridgeClient._message_proof(
        TOKEN, "response", CLIENT_NONCE, SERVER_NONCE, RESPONSE_PAYLOAD
    )
    assert got == RESPONSE_MAC


def _mod_format(function: str) -> tuple[str, list[str]]:
    """The format string and argument names one mod proof function uses."""
    source = MOD.read_text(encoding="utf-8")
    match = re.search(
        rf"^func {function}\(.*?\).*?:\n\tvar message = \"([^\"]+)\" % \[(.+)\]$",
        source,
        re.MULTILINE,
    )
    assert match, f"{function} no longer builds its message the way this test reads it"
    names = [name.strip() for name in match.group(2).split(",")]
    return match.group(1), names


def _render(function: str, values: dict[str, object]) -> str:
    template, names = _mod_format(function)
    args = tuple(values[name] for name in names)
    # GDScript's % uses the same %d / %s directives as Python's here.
    assert set(re.findall(r"%.", template)) <= {"%d", "%s"}, template
    return template % args


def _mod_version() -> int:
    match = re.search(
        r"^const PROTOCOL_VERSION\s*:?=\s*(\d+)", MOD.read_text(encoding="utf-8"), re.MULTILINE
    )
    assert match, "the mod's PROTOCOL_VERSION constant moved"
    return int(match.group(1))


def _hmac_hex(message: str) -> str:
    return hmac.new(TOKEN.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def test_mod_protocol_version_matches_the_client():
    assert _mod_version() == PROTOCOL_VERSION


def test_mod_hello_proof_format_matches_the_documented_vector():
    message = _render(
        "_proof",
        {
            "PROTOCOL_VERSION": _mod_version(),
            "role": "server",
            "cnonce": CLIENT_NONCE,
            "snonce": SERVER_NONCE,
        },
    )
    assert _hmac_hex(message) == HELLO_PROOF


def test_mod_message_mac_format_matches_the_documented_vectors():
    for role, payload, expected in (
        ("request", REQUEST_PAYLOAD, REQUEST_MAC),
        ("response", RESPONSE_PAYLOAD, RESPONSE_MAC),
    ):
        message = _render(
            "_message_proof",
            {
                "PROTOCOL_VERSION": _mod_version(),
                "role": role,
                'c["cnonce"]': CLIENT_NONCE,
                'c["snonce"]': SERVER_NONCE,
                "payload": payload,
            },
        )
        assert _hmac_hex(message) == expected, role


def _documented_mac(role: str, cnonce: str, snonce: str, payload: str) -> str:
    """The PROTOCOL.md format written out here, never the client's function."""
    return _hmac_hex(f"dd-mcp/25|{role}|{cnonce}|{snonce}|1|{payload}")


def test_client_speaks_the_documented_format_on_the_wire():
    """A one-connection bridge that signs and checks by the documented format."""
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(10)
    port = listener.getsockname()[1]
    seen: dict[str, object] = {}

    def serve() -> None:
        conn, _ = listener.accept()
        conn.settimeout(10)
        with conn, conn.makefile("rwb") as stream:
            hello = json.loads(stream.readline())
            cnonce = hello["nonce"]
            proof = _hmac_hex(f"dd-mcp/25|server|{cnonce}|{SERVER_NONCE}")
            reply = {"ok": True, "result": {"protocol": 25, "nonce": SERVER_NONCE, "proof": proof}}
            stream.write((json.dumps(reply) + "\n").encode())
            stream.flush()
            envelope = json.loads(stream.readline())
            seen["request_ok"] = envelope["auth"] == _documented_mac(
                "request", cnonce, SERVER_NONCE, envelope["payload"]
            )
            body = '{"ok":true,"result":{"pong":"é😀"}}'
            response = {
                "seq": 1,
                "payload": body,
                "auth": _documented_mac("response", cnonce, SERVER_NONCE, body),
            }
            stream.write((json.dumps(response) + "\n").encode())
            stream.flush()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        result = BridgeClient(port=port, token=TOKEN, timeout=5.0).request("ping", label="😀")
    finally:
        thread.join(timeout=5)
        listener.close()
    assert seen["request_ok"] is True, "the client's request MAC is not the documented format"
    assert result == {"pong": "é😀"}
