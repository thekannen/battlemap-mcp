"""Characters outside the Basic Multilingual Plane (emoji) on the wire.

Godot 3.4.2 stores a String as wchar_t: 16 bits on Windows, 32 elsewhere.
`String::utf8()` encodes each unit on its own and never joins a surrogate
pair, so on Windows an emoji leaves as two 3-byte sequences (CESU-8) and the
mod's response MAC covers those bytes. Its JSON parser stores each `\\uXXXX`
on its own too, so an escaped pair arrives as two lone units on every
platform (Godot source, read 2026-11-29). The pairs below are built with
chr() so no editor or formatter can fold them into the real character.
"""

from __future__ import annotations

import json

import pydantic_core
import pytest

from battlemap_mcp.bridge_client import BridgeClient
from battlemap_mcp.errors import BridgePeerUntrustedError

HIGH, LOW = chr(0xD83D), chr(0xDE00)
GRIN = chr(0x1F600)
# What Godot's utf8() writes for the pair on Windows: ED A0 BD ED B8 80.
CESU = (HIGH + LOW).encode("utf-8", "surrogatepass")


@pytest.fixture
def client(tmp_path, monkeypatch, fake_bridge):
    token = tmp_path / "mcp_bridge_token"
    token.write_text("t", encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token))
    return BridgeClient(port=fake_bridge.port)


def text_reply(text: bytes) -> bytes:
    return b'{"ok":true,"result":{"kind":"text","text":"a' + text + b'b"}}'


def test_cesu_8_from_a_windows_bridge_verifies_and_reads_as_the_character(client, fake_bridge):
    assert CESU == b"\xed\xa0\xbd\xed\xb8\x80"
    fake_bridge.raw_payload = text_reply(CESU)
    assert client.request("get_element", id=1)["text"] == "a" + GRIN + "b"


def test_well_formed_utf_8_still_verifies_byte_for_byte(client, fake_bridge):
    fake_bridge.raw_payload = text_reply(GRIN.encode("utf-8"))
    assert client.request("get_element", id=1)["text"] == "a" + GRIN + "b"


def test_a_lone_surrogate_cannot_reach_the_model(client, fake_bridge):
    fake_bridge.raw_payload = text_reply(HIGH.encode("utf-8", "surrogatepass"))
    result = client.request("get_element", id=1)
    assert result["text"] == "a�b"
    # The MCP boundary serialises to UTF-8; a lone surrogate would raise there.
    pydantic_core.to_json(result).decode("utf-8")


def test_escaped_units_are_joined_or_replaced_in_keys_and_values(client, fake_bridge):
    fake_bridge.raw_payload = (
        b'{"ok":true,"result":{"pair":"\\ud83d\\ude00","lone":["\\ude00"],"\\ud83dk":1}}'
    )
    result = client.request("list_elements", kind="texts")
    assert result == {"pair": GRIN, "lone": ["�"], "�k": 1}


def test_a_changed_cesu_byte_still_fails_authentication(client, fake_bridge, monkeypatch):
    fake_bridge.raw_payload = text_reply(CESU)
    original = BridgeClient._message_proof

    def proof_over_other_bytes(token, role, cn, sn, payload):
        if role == "response":
            payload = payload.replace(LOW, chr(0xDE01))
        return original(token, role, cn, sn, payload)

    monkeypatch.setattr(BridgeClient, "_message_proof", staticmethod(proof_over_other_bytes))
    with pytest.raises(BridgePeerUntrustedError):
        client.request("get_element", id=1)


def test_a_request_carries_the_character_raw_so_the_bridge_macs_the_same_bytes(client, fake_bridge):
    """The bridge MACs `to_utf8()` of the payload String it parsed out of the
    envelope. Escaped as \\ud83d\\ude00 there, it parsed into two lone units
    and re-encoded as 6 bytes against the client's 4, so the request was
    refused as unauthenticated."""
    client.request("add_text", text="a" + GRIN + "b")
    assert GRIN.encode("utf-8") in fake_bridge.raw
    assert b"\\ud83d" not in fake_bridge.raw.lower()
    assert json.loads(fake_bridge.envelopes[-1]["payload"])["text"] == "a" + GRIN + "b"
