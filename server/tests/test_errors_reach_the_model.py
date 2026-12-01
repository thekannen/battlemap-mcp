"""Every error this package raises must reach the model, not just the log.

The MCP SDK sends a ToolError's message to the caller and treats anything else
as a crash: it logs the traceback server-side and tells the model only
"Error executing tool <name>". These classes subclassed plain Exception, so
every refusal the package writes was discarded at that boundary.

Measured before the fix: across hundreds of logged MCP calls, every failure
returned the bare string. A model that guessed an asset path was never told the
path was bad, so it guessed again, and again.
"""

from __future__ import annotations

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from battlemap_mcp.errors import (
    BridgeCommandError,
    BridgeError,
    BridgeProtocolError,
    BridgeUnavailableError,
    DungeondraftMCPError,
    ValidationError,
)

EVERY_ERROR = (
    DungeondraftMCPError,
    ValidationError,
    BridgeUnavailableError,
    BridgeProtocolError,
    BridgeCommandError,
)


@pytest.mark.parametrize("cls", EVERY_ERROR)
def test_is_a_tool_error(cls):
    assert issubclass(cls, ToolError), (
        f"{cls.__name__} is not a ToolError, so the SDK treats it as a crash "
        f"and the model is told only 'Error executing tool <name>'"
    )


@pytest.mark.parametrize("cls", EVERY_ERROR)
def test_keeps_its_message(cls):
    assert "known ids: [0]" in str(cls("no level with id 4242; known ids: [0]"))


@pytest.mark.parametrize("cls", EVERY_ERROR)
def test_all_derive_from_base(cls):
    assert issubclass(cls, DungeondraftMCPError)


def test_bridge_error_is_the_base_alias():
    assert BridgeError is DungeondraftMCPError


def test_unavailable_carries_the_last_command():
    err = BridgeUnavailableError("gone", last_command={"cmd": "draw_wall", "points": []})
    assert err.last_command["cmd"] == "draw_wall"
    assert "draw_wall" in str(err)


def test_unavailable_without_a_last_command():
    err = BridgeUnavailableError("never connected")
    assert err.last_command is None
    assert str(err) == "never connected"


def test_command_error_carries_cmd_and_params():
    err = BridgeCommandError("no map open", cmd="place_object", params={"x": 1})
    assert err.cmd == "place_object"
    assert err.params == {"x": 1}
