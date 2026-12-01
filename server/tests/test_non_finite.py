"""Non-finite numbers in a bridge reply."""

from __future__ import annotations

import pytest

from battlemap_mcp.bridge_client import BridgeClient
from battlemap_mcp.errors import BridgeProtocolError


@pytest.fixture
def client(tmp_path, monkeypatch, fake_bridge):
    token = tmp_path / "mcp_bridge_token"
    token.write_text("t", encoding="utf-8")
    monkeypatch.setenv("BATTLEMAP_MCP_TOKEN_FILE", str(token))
    return BridgeClient(port=fake_bridge.port)


@pytest.mark.parametrize("token", [b"inf", b"-inf", b"nan"])
def test_an_older_bridges_bare_token_is_a_protocol_error_sent_once(client, fake_bridge, token):
    fake_bridge.raw_payload = b'{"ok":true,"result":{"kind":"light","energy":' + token + b"}}"
    with pytest.raises(BridgeProtocolError, match="Invalid authenticated response"):
        client.request("get_element", id=1)
    assert len(fake_bridge.received) == 1, "a command that may have run was sent again"


def test_the_bridges_null_reaches_the_caller_as_none(client, fake_bridge):
    fake_bridge.raw_payload = (
        b'{"ok":true,"result":{"kind":"light","energy":null,"range":1,"color":"#ffe6b2"}}'
    )
    light = client.request("get_element", id=1)
    assert light == {"kind": "light", "energy": None, "range": 1, "color": "#ffe6b2"}
