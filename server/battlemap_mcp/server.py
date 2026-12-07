"""MCP server exposing Dungeondraft map operations for AI-assisted map building.

Runs over stdio (the standard transport for Claude Desktop / Claude Code) and
forwards each tool call to the in-app bridge mod over localhost TCP.

Coordinates are in world "woxel" (pixel) space. Call get_status() for the map
size and center. Elements are referenced by integer `id` (returned by create
and list calls). Discover asset paths with list_asset_categories() +
list_assets(category, search=...).
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import inspect
import io
import json
import logging
import math
import os
import random
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, TypeVar
from uuid import uuid4

import pydantic_core
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError

from . import (
    __version__,
    arrangement,
    client_config,
    colors,
    companion_update,
    cropping,
    handshake,
    image_import,
    installer,
    layout,
    lifecycle,
    mapfile,
    pack_contents,
    signed_manifest,
    skill_updates,
    skills,
    snapping,
    timing,
    update_staging,
    updates,
    user_settings,
    uvtt,
)
from .asset_packs import build_manifest, prepare_map_file, publish_new_file, unknown_ids
from .asset_search import DEFAULT_MIN_SCORE, MATCH_MODES, equivalent_queries, rank_assets
from .bridge_client import MAP_REPLACED_PREFIX, BridgeClient, BridgeUnavailableError, _state_file
from .errors import (
    BridgeCommandError,
    BridgeProtocolError,
    DungeondraftMCPError,
    MapReplacedError,
    ValidationError,
)
from .floorplan import WOXELS_PER_TILE, analyse, portal_role, vtt_closed
from .placement import (
    DEFAULT_TOLERANCE,
    Box,
    add_bounds,
    find_adrift_fixtures,
    find_intrusions,
    find_lone_kit_parts,
    find_stacks,
    find_surface_overflow,
    opaque_box_for,
)
from .scene import (
    DEFAULT_EMITTER_REACH,
    find_bare_ground,
    find_unexplained_lights,
    pack_census,
)
from .shared_walls import segments_of, split_boundary
from .validation import (
    reject_smart_tiles,
    require_bare_filename,
    require_choice,
    require_finite,
    require_hex_color,
    require_one_of,
    require_points,
    require_positive,
    require_rect,
    require_storable_payload,
    require_within,
)

# How long to let Dungeondraft settle after an operation it finishes
# asynchronously. Generation is the only one so far; walls keep changing for
# about a second after Generate() returns.
SETTLE_SECONDS = 2.0

# Seconds the bridge gets for commands that can outlast the client's 5 s
# default. Too short reports "may or may not have been executed" for
# an edit that went on to finish; too long only delays noticing a hung
# editor. Never re-sent. Each is a round number at least 3x the worst round
# trip measured, never below 5 s; a command whose worst case stayed under
# 1.5 s keeps the default.
#
# Measured 2026-11-24, macOS, Dungeondraft 1.2.0.1, vanilla (bridge only),
# at the bridge client, >= 3 runs each, on 35x20 and 128x128 tiles (the
# vanilla maximum). Worst cases, ms:
#   set_map_size  80-107 plain; a left/top trim of 128x128: 222-553 bare,
#                 12,752-23,622 after a Cave generation, 27,000 with 4
#                 levels, 142 cave walls and 3,600 objects
#   generate_dungeon  Dungeon 390-780, Cave 11,014-21,589 (128x128)
#   fill_region   rect over the whole map 2,269; a polygon costs ~0.33 us
#                 per point per splat pixel: 100 points 10,770, 500 points
#                 44,466 (unbounded; see below)
#   rollback_checkpoint  100 steps of 100 objects 2,048; 990 steps 176
#   scatter_objects  500 coloured 1,882, uncoloured 451
#   paint_terrain  whole-map brush 1,618 (128x128), 122 (35x20)
# Under 1.5 s, so left at the default: place_objects (1,000 from a file
# 1,093; 100 coloured 445), paint_path at the work budget 1,417, dig_cave
# 865, undo 299, redo 456, delete_elements 152, place_prefab 121,
# preview_assets (32) 109, import_image (4000x4000 PNG) 257, build_room 71,
# paint_material 68, fill_terrain 54, repair_terrain 56, clear_caves 63,
# move_elements (1,000) 139, export_map start 150. Reads on 128x128 with
# 13,600 objects stayed under 440 (get_composition_snapshot).
#
# Measured 2026-11-28, Windows 11, Dungeondraft 1.2.0.1, at the bridge
# client, 3 runs each. 128x128 vanilla: set_map_size left/top trim
# 17,862-20,976 (after a Cave and 3 extra levels), generate_dungeon Cave
# 15,882-21,027, fill_region rect 703 and 2,000-point polygon 804,
# paint_terrain 845, scatter_objects 500 coloured 1,500, rollback 1,717.
# 200x200 with the Unofficial Patch 1.7.4, the largest map it allows:
# set_map_size trim 103,910-142,204, generate_dungeon Cave 41,867-90,878,
# fill_region rect 1,672 and polygon 1,632, paint_terrain 1,960,
# scatter_objects coloured 1,634, rollback 2,099. WSL2 Ubuntu 24.04
# (llvmpipe), 128x128 vanilla: trim 38,655-44,878, Cave 14,586-25,238,
# fill_region rect 615 and polygon 770, paint_terrain 741, scatter_objects
# coloured 1,650, rollback 2,323. test_server_followup.py holds every
# deadline at 3x its worst figure here.
# Not bounded by these figures: a fill_region polygon has no work budget.
# macOS took 44 s for 500 points on 2026-11-24; Windows took 1.6 s for
# 2,000 on 2026-11-28. The difference is unexplained and the macOS figure was not re-run.
COMMAND_DEADLINES: dict[str, float] = {
    "fill_region": 30.0,
    "rollback_checkpoint": 10.0,
    "scatter_objects": 10.0,
    # 3x is 4.9 s; 10 s because the brush scales with map area (see above).
    "paint_terrain": 10.0,
}

# The two that scale with map area: (floor seconds, seconds per tile), of the
# larger of the map before and after the command. A fixed deadline big
# enough for 200x200 made a hung editor take 7.5 minutes to surface on any
# map. Worst per tile above: trim 3.56 ms (200x200, Windows), Cave 2.27 ms
# (200x200, Windows), so 3x is 10.7 and 6.8 ms. The floors are the fixed
# deadlines these replaced, which held on every map up to 128x128 except
# WSL2's 45 s trim.
#
# save_map flushes Better Terrain Tool's masks first, PNG-encoding each dirty
# layer on the editor's thread (2026-11-30): after a resize, six noisy res-8
# layers on 128x128 took 3.40 s at worst on macOS, 7.28 s on Windows 11 and
# 10.74 s on WSL2 (a plain save 0.03 s on macOS). 3x the WSL2 figure is
# 1.97 ms per tile, rounded up to 2 ms; the floor is the 5 s default.
AREA_DEADLINES: dict[str, tuple[float, float]] = {
    "set_map_size": (90.0, 0.011),
    "generate_dungeon": (70.0, 0.007),
    "save_map": (5.0, 0.002),
}


def area_deadline(cmd: str, tiles: int) -> float:
    """Seconds for an AREA_DEADLINES command on a map of `tiles` tiles."""
    floor, per_tile = AREA_DEADLINES[cmd]
    return float(max(floor, math.ceil(per_tile * tiles)))


class _ServerBridge(BridgeClient):
    """The client with COMMAND_DEADLINES and AREA_DEADLINES applied by name.

    Host and port come from bridge_client's own resolver (DD_BRIDGE_HOST,
    DD_BRIDGE_PORT, BATTLEMAP_MCP_PORT, the published port file), resolved
    on first use, so a bad port variable is named on the first call instead of
    stopping the server at import.
    """

    def request(self, cmd: str, /, **params: Any) -> dict:
        # Every number, including the ids, seeds and limits no tool checks,
        # must survive the trip into the engine's 32-bit fields.
        require_storable_payload(params)
        self._check_older_bridge(cmd)
        if cmd in AREA_DEADLINES:
            return self.request_within(area_deadline(cmd, self._map_tiles(params)), cmd, **params)
        return self.request_within(COMMAND_DEADLINES.get(cmd), cmd, **params)

    def _check_older_bridge(self, cmd: str) -> None:
        """Stand in for the pin on a bridge that cannot honour it.

        A bridge older than 1.5.0 ignores `expect_instance` and names its
        instance only inside ping and get_status, so a pinned request would
        reach whatever map is open. Ask it which map it serves first: a check
        just before the request, not the bridge's own refusal, so a map opened
        in the instant between the two is still not caught.
        """
        pin = self.pinned_instance
        if self.reports_instance or cmd == "ping" or (pin is None and not self.keeping_one_map):
            return
        with self.pinned(None):
            serving = self.request_within(None, "ping").get("bridge_instance")
        if not isinstance(serving, int) or isinstance(serving, bool):
            return
        if pin is None:
            # one_map() on an older bridge: this ping is its first reply.
            if not self.reports_instance:
                self._replies.pin = serving
        elif serving != pin:
            raise MapReplacedError(
                f"{MAP_REPLACED_PREFIX} a different map is open in Dungeondraft now, so "
                f"{cmd} was not sent (checked by the companion: this bridge is older than "
                "1.5.0 and cannot refuse it itself)",
                cmd=cmd,
            )

    def _map_tiles(self, params: dict) -> int:
        """Tiles of the larger of the open map and a requested width x height.

        A failed read takes the largest map rather than raising: crop_map
        reads `last_command` to tell whether set_map_size was sent, so this
        read must never fail in its place. The command then reports its own
        error.
        """
        try:
            w, h = self.request("get_status")["map_size_woxels"]
            tiles = round(w / WOXELS_PER_TILE) * round(h / WOXELS_PER_TILE)
            if "width" in params and "height" in params:
                tiles = max(tiles, int(params["width"]) * int(params["height"]))
        except (DungeondraftMCPError, KeyError, TypeError, ValueError):
            return PATCH_MAP_TILES_MAX * PATCH_MAP_TILES_MAX
        return tiles


INSTRUCTIONS = """\
Build maps in a live Dungeondraft. Call ping, then get_status: most tools need
an open map; get_status gives map_center and map_size_woxels. If ping
fails, Dungeondraft needs a map open and the bridge mod
(install_dungeondraft_bridge); don't retry blindly.

The map is shared and changes between turns: re-read it before saying
what's on it; never answer from memory.

Coordinates are woxels: 256 woxels = 1 tile, origin top-left, y grows DOWN.
Rects: [x, y, w, h]. Rotation: degrees.

NEVER GUESS an asset path. Pass back one list_assets returned, verbatim.
A map sees only its packs; search_pack_contents searches them all.

Order: build_room (walls + floor) -> add_portal -> floors, terrain ->
place_prefab / place_objects -> scatter_objects -> add_light -> look ->
save_map, after each stage.

Batch: place_objects, delete_elements take many in one undo step;
list_assets takes `searches`. checkpoint(label) before multi-step
work; rollback_checkpoint(label) undoes it.

Hex/custom grid? get_snap_settings; snap='auto' follows it.

Floors: place_pattern tiles; fill_region / paint_terrain blend ground;
paint_material an edged patch; dig_cave caves.
Resize/crop: set_map_size, crop_map.

scatter_objects for incidental detail; arrange_objects to line walls and
seat tables. Hand-placed rows read as a grid; run shadow paths along walls.

get_skill() lists map-making procedures; read the fitting one before
building or reviewing.

Only draw_wall walls, add_portal doors and add_light lights reach a VTT
(export_dd2vtt writes one, import_dd2vtt reads one).

Look: fit_elements(), screenshot. The user does not see your images:
if they ask for one, give them its saved file path.

No dedicated tool? list_tool_controls, tool_action, set_tool_option.

If ping or get_status has update_available, tell the user its message
once a session; on a yes, update_companion. If they say paused, the user
paused you: tell them; edit nothing until resumed.
"""

mcp = MCPServer("battlemap", instructions=INSTRUCTIONS)
bridge = _ServerBridge()

_log = logging.getLogger(__name__)

_Tool = TypeVar("_Tool", bound=Callable[..., Any])


def _model_text(result: Any) -> Any:
    """What a tool result looks like to the model: JSON results sent compact.

    The SDK serialises a returned dict with `indent=2`, which puts every number
    of a nested array on its own line: a 16x16 get_terrain came to 15,900
    characters where 2,857 carry the same data. Same serialiser, same
    fallbacks, no indentation. Images and strings pass through untouched.
    """
    if isinstance(result, list) and any(isinstance(item, Image) for item in result):
        # Image plus caption: content blocks for the client, not a JSON string.
        return result
    if isinstance(result, dict | list):
        return pydantic_core.to_json(result, fallback=str).decode()
    return result


def _result_size(row: dict, sent: Any) -> None:
    blocks = sent if isinstance(sent, list) else [sent]
    chars = sum(len(b) for b in blocks if isinstance(b, str))
    image_bytes = sum(len(b.data) for b in blocks if isinstance(b, Image) and b.data is not None)
    if chars:
        row["result_chars"] = chars
    if image_bytes:
        row["result_image_bytes"] = image_bytes


_UNEXPECTED_DETAIL_CHARS = 300


def _unexpected(name: str, exc: Exception) -> DungeondraftMCPError:
    """A ToolError naming an exception this package did not anticipate."""
    _log.error("%s raised %s", name, type(exc).__name__, exc_info=exc)
    detail = str(exc).strip() or "no message"
    if len(detail) > _UNEXPECTED_DETAIL_CHARS:
        detail = detail[:_UNEXPECTED_DETAIL_CHARS] + "..."
    return DungeondraftMCPError(
        f"{name} failed unexpectedly: {type(exc).__name__}: {detail}. "
        "This is a bug in the companion, not in your request; retrying the same call "
        "is unlikely to help. Restarting the MCP client restarts the companion."
    )


def _after_send(name: str, exc: BridgeUnavailableError) -> BridgeUnavailableError:
    """The same failure, plus how to find out whether the command ran.

    Past the send the client correctly never replays a command, but the
    model's natural next move was to call the tool again, which repeats an
    edit that did run. Dungeondraft may also still be finishing it.
    """
    told = BridgeUnavailableError(
        f"{exc} Do not repeat it blind: Dungeondraft may still be finishing it. Call "
        "get_status (undo_depth, counts, saving) and get_recent_nodes to see whether it "
        f"took effect before calling {name} again."
    )
    told.last_command = exc.last_command
    return told


# Every registered tool's argument names, recorded as each is registered: what
# downloaded skills are checked against (skill_updates.choose).
_TOOL_ARGUMENTS: dict[str, frozenset[str]] = {}


def one_map(fn: _Tool) -> _Tool:
    """Keep a tool that reads the map, then edits by what it read, on one map.

    Its requests are pinned to the bridge instance that answers its first
    one; a map opened part-way starts another instance, which refuses the
    rest (MapReplacedError). Goes under @tool().
    """

    @functools.wraps(fn)
    def kept(*args: Any, **kwargs: Any) -> Any:
        with bridge.one_map():
            return fn(*args, **kwargs)

    return kept  # type: ignore[return-value]


# MCP tool annotations (readOnlyHint, destructiveHint, idempotentHint,
# openWorldHint). Clients and directories read them: Glama's tool scores
# (2026-12-01) marked every tool down for having none. Every tool is in
# exactly one group; registering an unlisted tool fails at import. A tool that
# never ships names itself read-only at its own decorator, `@tool(read_only=True)`,
# so the public export, which removes it, has no name left to strip here.
# Read-only: changes nothing in Dungeondraft, the map or the user's files
# (log lines and the server's own caches aside).
READ_ONLY_TOOLS = frozenset(
    {
        "get_camera",
        "get_cave",
        "get_composition_snapshot",
        "get_element",
        "get_export",
        "get_map_style",
        "get_operation",
        "get_recent_nodes",
        "get_save_directory",
        "get_skill",
        "get_snap_settings",
        "get_status",
        "get_terrain",
        "get_tool_layer",
        "inspect_dungeondraft_installation",
        "inspect_map_file",
        "list_asset_categories",
        "list_asset_packs",
        "list_assets",
        "list_checkpoints",
        "list_elements",
        "list_levels",
        "list_prefabs",
        "list_tool_controls",
        "ping",
        "preview_assets",
        "sample_colors",
        "search_pack_contents",
        "validate_floorplan",
        "validate_placements",
        "validate_scene",
    }
)
# Destructive: can remove or replace existing work or files (elements, levels,
# painted ground, a map file, the installed mod), or discard unsaved edits.
DESTRUCTIVE_TOOLS = frozenset(
    {
        "clear_captures",
        "clear_caves",
        "crop_map",
        "delete_element",
        "delete_elements",
        "delete_level",
        "export_dd2vtt",
        "fill_terrain",
        "generate_dungeon",
        "import_dd2vtt",
        "install_dungeondraft_bridge",
        "merge_walls",
        "open_map",
        "repair_terrain",
        "rollback_checkpoint",
        "save_map",
        "set_map_size",
        "tool_action",
    }
)
# Setters: change state, but the same call twice leaves it as the first did.
IDEMPOTENT_TOOLS = frozenset(
    {
        "checkpoint",
        "clear_selection",
        "fit_elements",
        "focus_element",
        "generator_options",
        "modify_object",
        "move_element",
        "rename_level",
        "reorder_levels",
        "reshape_wall",
        "select_elements",
        "select_tool",
        "set_ambient_light",
        "set_animated_door",
        "set_camera",
        "set_cave_entrance",
        "set_grid",
        "set_level",
        "set_map_style",
        "set_save_directory",
        "set_soft_shadow",
        "set_terrain_blending",
        "set_terrain_slot",
        "set_tool_layer",
        "set_tool_option",
        "set_trace_image",
        "set_verbose",
        "set_water_style",
    }
)
# Everything else adds to the map or writes new files without replacing work:
# placing, drawing, painting, undo/redo, captures, imports of images.
ADDITIVE_TOOLS = frozenset(
    {
        "add_floor",
        "add_level",
        "clone_level",
        "add_light",
        "add_portal",
        "add_roof",
        "add_text",
        "add_water",
        "arrange_objects",
        "build_room",
        "create_image_pack",
        "dig_cave",
        "draw_path",
        "draw_wall",
        "duplicate_object",
        "export_map",
        "fill_region",
        "import_image",
        "log_marker",
        "move_elements",
        "paint_material",
        "paint_path",
        "paint_terrain",
        "place_object",
        "place_objects",
        "place_pattern",
        "place_prefab",
        "prepare_map_with_packs",
        "redo",
        "scatter_objects",
        "screenshot",
        "undo",
        "update_companion",
    }
)
# Only update_companion reaches beyond this computer (GitHub's releases).
OPEN_WORLD_TOOLS = frozenset({"update_companion"})


def _annotations(name: str) -> ToolAnnotations:
    """The MCP hints for one tool, from the groups above."""
    groups = [
        group
        for group in (READ_ONLY_TOOLS, DESTRUCTIVE_TOOLS, IDEMPOTENT_TOOLS, ADDITIVE_TOOLS)
        if name in group
    ]
    if len(groups) != 1:
        raise RuntimeError(f"tool {name!r} must be in exactly one annotation group")
    read_only = name in READ_ONLY_TOOLS
    return ToolAnnotations(
        read_only_hint=read_only,
        destructive_hint=None if read_only else name in DESTRUCTIVE_TOOLS,
        idempotent_hint=read_only or name in IDEMPOTENT_TOOLS,
        open_world_hint=name in OPEN_WORLD_TOOLS,
    )


# Tools that declared themselves read-only at their decorator.
_DECLARED_READ_ONLY: set[str] = set()


def tool(*, read_only: bool = False) -> Callable[[_Tool], _Tool]:
    """Register a tool, returning the function itself unchanged.

    Python callers and tests keep getting dicts; only the MCP boundary sees
    the compact text. `structured_output=False` pins today's wire contract —
    one text block, no structuredContent — so an SDK that starts deriving
    schemas from `-> dict` cannot silently start sending every result twice.
    """

    def register(fn: _Tool) -> _Tool:
        @functools.wraps(fn)
        def for_the_model(*args: Any, **kwargs: Any) -> Any:
            with timing.tool_call(fn.__name__) as row:
                try:
                    sent = _model_text(fn(*args, **kwargs))
                except BridgeUnavailableError as exc:
                    if exc.last_command is None:
                        raise
                    raise _after_send(fn.__name__, exc) from exc
                except (ToolError, MCPError):
                    raise
                except Exception as exc:
                    raise _unexpected(fn.__name__, exc) from exc
                if row:
                    _result_size(row, sent)
                return sent

        if read_only:
            _DECLARED_READ_ONLY.add(fn.__name__)
            hints = ToolAnnotations(
                read_only_hint=True, idempotent_hint=True, open_world_hint=False
            )
        else:
            hints = _annotations(fn.__name__)
        mcp.add_tool(for_the_model, annotations=hints, structured_output=False)
        _TOOL_ARGUMENTS[fn.__name__] = frozenset(inspect.signature(fn).parameters)
        return fn

    return register


# Every name the server asks the bridge to write. A capture path is only read
# when it is one of these, directly inside the output directory.
_CAPTURE_NAME = re.compile(
    r"(?:screenshot-[0-9a-f]{32}\.png|export-[0-9a-f]{32}\.(?:png|jpg|jpeg|webp|dd2vtt)|asset_preview\.png)\Z"
)
CAPTURE_RETENTION_ENV = "BATTLEMAP_MCP_CAPTURE_RETENTION"

_TRACE_NAME = re.compile(
    r"trace-(?:[0-9a-f]{16}\.(?:png|jpg|jpeg|webp|bmp)|[A-Za-z0-9_-]{1,60}-\d{1,5}x\d{1,5}\.jpg)\Z"
)
TRACE_KEEP = 3


def _capture_keep() -> int:
    """The environment variable if set, else the Dungeondraft panel, else 20."""
    return user_settings.capture_retention(CAPTURE_RETENTION_ENV)


def _capture_root() -> Path:
    """Resolve capture containment locally, independently of credential overrides."""
    override = os.environ.get("BATTLEMAP_MCP_CAPTURE_DIR")
    if override:
        path = Path(override)
        if not path.is_absolute():
            raise BridgeProtocolError("BATTLEMAP_MCP_CAPTURE_DIR must be absolute")
        return path
    return _state_file("mcp_output")


def _generated_capture_files(pattern: re.Pattern[str] = _CAPTURE_NAME) -> list[Path]:
    """Regular capture files this server is permitted to remove, newest first.

    A matching name is necessary but not sufficient: the bridge never writes
    directories or symlinks, so leave either alone even if a user gives one a
    capture-shaped name.  `unlink` below never follows a symlink, but excluding
    it here also keeps user-created links intact.
    """
    captures: list[tuple[int, Path]] = []
    try:
        for path in _capture_root().iterdir():
            if not pattern.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                continue
            captures.append((path.stat().st_mtime_ns, path))
    except OSError:
        # Retention must not turn a completed capture into an error if another
        # process changes the output directory while we inspect it.
        pass
    return [
        path
        for _, path in sorted(
            captures, key=lambda capture: (capture[0], capture[1].name), reverse=True
        )
    ]


def _remove_captures(captures: list[Path]) -> int:
    """Delete the listed regular capture files, tolerating concurrent cleanup."""
    removed = 0
    for path in captures:
        try:
            path.unlink()
        except OSError:
            continue
        removed += 1
    return removed


def _prune_captures(keep: int | None = None, returning: str | None = None) -> int:
    """Keep the newest configured number of captures in mcp_output, per pool.

    Exports are deliverables, so they are counted apart from screenshots and
    previews: twenty look-arounds no longer delete the render the user was
    handed. `returning` is the file the caller is about to name in
    its reply; it is never removed, so a retention of 0 cannot hand over a path
    that was just deleted.
    """
    keep = _capture_keep() if keep is None else keep
    spare = Path(returning).name if returning else None
    pools: dict[bool, list[Path]] = {True: [], False: []}
    for path in _generated_capture_files():
        pools[path.name.startswith("export-")].append(path)
    return _remove_captures(
        [path for pool in pools.values() for path in pool[keep:] if path.name != spare]
    )


def _prune_traces(keep: int = TRACE_KEEP) -> int:
    """Keep the newest trace images the server wrote; the open map's is newest."""
    return _remove_captures(_generated_capture_files(_TRACE_NAME)[keep:])


def _capture_path(reported: object, expected_name: str | None = None) -> str:
    """`reported`, provided it is a capture file this server could have asked for."""
    root = _capture_root().resolve()
    candidate = Path(str(reported))
    resolved = candidate.resolve()
    inside = candidate.is_absolute() and os.path.normcase(str(resolved.parent)) == os.path.normcase(
        str(root)
    )
    named = (
        resolved.name == expected_name
        if expected_name is not None
        else bool(_CAPTURE_NAME.match(resolved.name))
    )
    if not (inside and named):
        raise BridgeProtocolError(
            f"the bridge reported a capture at {reported!r}, which is not a file it was "
            f"asked to write in {root}; refusing to read it. If Dungeondraft is running, "
            "something else may be listening on the bridge port."
        )
    return str(resolved)


def _pil_image():
    """Pillow's Image module, imported on first use, with the shared pixel limit.

    Only captures need it, and every client session runs its own companion.
    Deferring it saves each idle one about 1.6 MB (macOS, median peak RSS of
    seven runs: 70.8 -> 69.2 MB). Almost all of the rest is the MCP SDK, which
    imports cryptography (~4 MB) and its HTTP stack (~18 MB) at module load
    even for stdio.
    """
    return image_import.pillow()


def _downscale(data: bytes, max_px: int | None, fmt: str) -> bytes:
    """Shrink a capture's LONG EDGE to `max_px`, or return it untouched.

    The default is untouched on purpose: how small an image can get before a
    material or a scale mistake stops being visible is a question about the map,
    not about tokens, and nobody has measured it here. This is the knob for a
    caller who has — a progress check does not need delivery resolution — and
    never an upscale.
    """
    if not max_px:
        return data
    PILImage = _pil_image()
    with PILImage.open(io.BytesIO(data), formats=image_import.EXPORT_FORMATS) as rendered:
        width, height = rendered.size
        if max(width, height) <= max_px:
            return data
        scale = max_px / float(max(width, height))
        resized = rendered.convert("RGB") if fmt in ("jpeg", "jpg") else rendered.copy()
        resized = resized.resize(
            (max(1, round(width * scale)), max(1, round(height * scale))),
            PILImage.Resampling.LANCZOS,
        )
        buffer = io.BytesIO()
        resized.save(buffer, format="JPEG" if fmt in ("jpeg", "jpg") else fmt.upper())
        return buffer.getvalue()


def _require_max_px(max_px: int | None) -> None:
    if max_px is None:
        return
    if isinstance(max_px, bool) or not isinstance(max_px, int) or max_px < 64:
        raise ValidationError("max_px must be an integer of at least 64, or omitted")


def _wait_for_file(path: str, timeout: float = 60.0) -> bytes:
    """Wait for a verifiable, fully decodable image and return those exact bytes.

    A writer can pause indefinitely mid-file. Equal sizes alone prove nothing;
    validate the container and decode pixels from the same immutable snapshot.
    """
    PILImage = _pil_image()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            data = Path(path).read_bytes()
            with PILImage.open(io.BytesIO(data), formats=image_import.EXPORT_FORMATS) as rendered:
                rendered.verify()
            with PILImage.open(io.BytesIO(data), formats=image_import.EXPORT_FORMATS) as rendered:
                rendered.load()
            return data
        except PILImage.DecompressionBombError as exc:
            # Complete on disk, just past the decode limit; waiting cannot help.
            raise ValidationError(
                f"the render at {path} is too large to decode ({exc}); the file is "
                "saved, but use a lower ppi to see it here"
            ) from exc
        except (OSError, ValueError, SyntaxError):
            # Missing/partial files are normal while the engine writes.
            pass
        time.sleep(min(0.3, max(0.0, deadline - time.monotonic())))
    raise BridgeUnavailableError(f"render did not complete within {timeout:.0f}s ({path})")


def _wait_for_json(path: str, timeout: float = 60.0) -> dict[str, Any]:
    """Wait for a whole JSON object Dungeondraft is writing, and return it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            found = json.loads(Path(path).read_bytes())
            if isinstance(found, dict):
                return found
        except (OSError, ValueError):
            pass  # missing or still being written
        time.sleep(min(0.3, max(0.0, deadline - time.monotonic())))
    raise BridgeUnavailableError(f"export did not complete within {timeout:.0f}s ({path})")


# --------------------------------------------------------------------------
# Read / query
# --------------------------------------------------------------------------


def _package_bridge_sha256() -> str | None:
    """This package's bridge source hash (installer.package_bridge_sha256)."""
    return installer.package_bridge_sha256()


@tool()
def ping() -> dict:
    """Check the bridge is up, and whether it is the bridge in this package.

    `bridge_current` compares a hash of the source Dungeondraft is actually
    RUNNING with this package's mcp_bridge.gd. It is the only reliable answer to
    "is Dungeondraft on the latest bridge?", because Dungeondraft loads mods from
    a folder the user chooses and a file check can look in the wrong one.

    False: Dungeondraft is running other code. Restart it to load a change, or
    reinstall into the folder it loads (inspect_dungeondraft_installation).
    None: the running bridge is too old to report its source.
    New bridges also report bridge_root (Dungeondraft's Global.Root for the
    executing mod) and process_id. These identify the running copy and process;
    they do not imply that files subsequently changed on disk are already loaded.

    `companion_version` is this server's release; `bridge_version` is the one
    in the running bridge's .ddmod (absent from bridges before 1.4). When they
    differ, `version_note` says which to update.

    `update_available` appears when a newer release has been published: pass
    its message to the user. On their yes, update_companion updates a
    downloaded companion; other installs get their own steps in the message.
    `duplicate_installs` appears when Claude has this server installed more
    than one way: pass its message to the user too.
    """
    result = bridge.request("ping")
    if not isinstance(result, dict):
        return result
    _remember_bridge_protocol(result)
    _add_update_notice(result)
    try:
        installs = client_config.claude_installs()
    except Exception:  # other apps' files; never let them break ping
        installs = []
    note = client_config.duplicate_note(installs, updates.install_channel())
    if note is not None:
        result["duplicate_installs"] = note
    running = result.get("bridge_sha256") or None
    expected = _package_bridge_sha256()
    if running is None or expected is None:
        result["bridge_current"] = None
    else:
        result["bridge_current"] = running == expected
        if running != expected:
            result["bridge_note"] = (
                "Dungeondraft is running a different bridge from this package. "
                "Restart Dungeondraft to load the current one; if that does not "
                "change this, the mods folder it loads holds an old copy — see "
                "inspect_dungeondraft_installation."
            )
    _add_versions(result)
    return result


def _add_versions(result: dict) -> None:
    result["companion_version"] = __version__
    running = result.get("bridge_version")
    if not running:
        result.pop("bridge_version", None)
        return
    if running == __version__:
        return
    bridge_release, companion_release = updates.parse(str(running)), updates.parse(__version__)
    if bridge_release and companion_release and bridge_release > companion_release:
        # The mod was updated and this chat still runs the older companion:
        # installing its bridge would put an older one over the newer.
        result["version_note"] = (
            f"Dungeondraft is running bridge {running}, newer than this companion "
            f"({__version__}): the bridge was updated. Start a new chat to use the "
            "updated companion. Do not install the bridge from this one; that would "
            "put an older bridge over the newer."
        )
        return
    result["version_note"] = (
        f"Dungeondraft is running bridge {running}, and this companion is "
        f"{__version__}. Install the bridge from this companion "
        "(install_dungeondraft_bridge) and restart Dungeondraft, or update "
        "whichever is older."
    )


@tool()
def get_status() -> dict:
    """Report the current map: whether one is open, its size and center in woxels,
    per-type element counts, and level info.

    Call this first — map_center is the default placement point, and counts
    tell you what's already on the map.

    `map_file` is the path the map was loaded from, "" if it has never been
    saved. open_map replaces what is loaded, so read this before opening
    another map if you mean to come back.

    `saving.in_flight` is true while Dungeondraft is writing the file. Writes
    are refused during that window because edits made mid-save are dropped from
    it — wait and retry rather than treating the refusal as an error.

    `paused` true means the user paused AI edits in Dungeondraft's Battlemap MCP Bridge
    panel: reads still work, edits are refused. Say so and wait for them.
    `settings` is what they chose there (update check, capture retention,
    default snap) and whether an environment variable overrides it.

    `unofficial_patch` says whether Moulk's Unofficial Patch mod is loaded and
    its version. When it is, layer 1100 and maps up to 200 tiles are
    available. `dialog_open` true means a popup is holding Dungeondraft's
    input: if an edit seems ignored, ask the user to close it.
    """
    result = _add_update_notice(bridge.request("get_status"))
    if isinstance(result, dict):
        result["settings"] = user_settings.sources(updates.OPT_OUT, CAPTURE_RETENTION_ENV)
    return result


def _add_update_notice(result: Any) -> Any:
    """Carry a newer published release to the model, which tells the user."""
    notice = updates.available()
    if notice is not None and isinstance(result, dict):
        notice = dict(notice)
        held_back = _skills_held_back()
        if held_back:
            notice["skills_note"] = held_back
        result["update_available"] = notice
    return result


# The bridge protocol from the last ping, for choosing skills; None before any.
_bridge_protocol: int | None = None
# Why get_skill last held a downloaded set back for a tool this companion
# lacks, or None.
_skill_fallback: str | None = None


def _remember_bridge_protocol(result: dict) -> None:
    global _bridge_protocol
    protocol = result.get("protocol")
    if isinstance(protocol, int) and not isinstance(protocol, bool):
        _bridge_protocol = protocol


def _tool_arguments() -> dict[str, frozenset[str]]:
    """Every tool this companion registers, with its argument names."""
    return dict(_TOOL_ARGUMENTS)


# The last choice, with what it depended on. A cached set never changes once
# it appears (a newer fetch adds another folder), so a choice stands until the
# bridge protocol, the newest set or the trusted keys change.
_skill_choice: tuple[tuple, skill_updates.Choice] | None = None


def _choose_skills() -> skill_updates.Choice:
    global _skill_choice
    cache = skill_updates.default_cache_root()
    key = (_bridge_protocol, cache, skill_updates.newest_set(cache), signed_manifest.TRUSTED_KEYS)
    if _skill_choice is None or _skill_choice[0] != key:
        choice = skill_updates.choose(
            packed_root=installer.skills_payload_root(),
            cache_root=cache,
            tools=_tool_arguments(),
            bridge_protocol=_bridge_protocol,
        )
        _skill_choice = (key, choice)
    return _skill_choice[1]


def _skill_library() -> tuple[skills.Library, dict]:
    """The skills to serve now, and which copy that is. Never touches the network."""
    global _skill_fallback
    choice = _choose_skills()
    _skill_fallback = choice.reason if choice.needs_companion else None
    if choice.source == "downloaded":
        return skills.Library(data=choice.files), choice.describe()
    return skills.Library(choice.root), choice.describe()


def _skills_held_back() -> str | None:
    """Downloaded skills kept back because this companion lacks a tool they use."""
    if _skill_fallback is None:
        return None
    return (
        "Newer map-making procedures are downloaded but need a newer companion "
        f"({_skill_fallback}); updating the companion lets get_skill serve them."
    )


@tool()
def list_asset_categories() -> dict:
    """List asset categories, with how many assets each actually holds.

    Read `populated` — a category can exist and be empty. "Patterns" ships empty
    in a vanilla Dungeondraft and fills from asset packs, so choosing it by name
    gets you nothing and no explanation. `counts` gives the full picture.

    Counts depend on which packs THIS MAP includes, not on what is installed.
    On a map that includes none, every category is core-only. See
    list_asset_packs.
    """
    return bridge.request("list_asset_categories")


@tool()
def list_asset_packs() -> dict:
    """Which asset packs are installed, and which this map can actually use.

    Dungeondraft scopes packs per MAP: a map includes a set of packs, chosen when
    it was created, and `list_assets` only ever offers assets from those. A map
    that includes none sees roughly 1800 core assets however large the user's
    library is — which is easy to miss, because nothing fails. It just quietly
    builds everything from vanilla.

    Check `installed_but_not_in_this_map` at preflight. If it is non-empty, say
    so before building: those assets are unreachable here, and anything placed
    from one would not survive a reload. `get_status.asset_packs` carries the
    same signal as two numbers.

    To choose between them by what they contain, not by name, use
    search_pack_contents. To USE them, the map has to include them — see
    prepare_map_with_packs, which writes a copy of the open map that includes
    the packs and opens it.
    """
    listed = bridge.request("list_asset_packs")
    included = listed.get("included_in_this_map") or []
    counts = _thumbnail_counts(listed, [str(p.get("id", "")) for p in included])
    if counts is not None:
        for pack in included:
            pack["images_without_thumbnail"] = counts.get(str(pack.get("id", "")))
        warning = _thumbnail_warning(listed, counts, "")
        if warning:
            listed["thumbnail_warning"] = warning
    return _bounded(listed)


# A pack's first load in a profile can crash Dungeondraft while it builds the
# pack's thumbnails (measured 2026-11-29, macOS: 12 of 14 fresh processes with
# none cached, 0 of 11 with the cache complete; a crashed launch keeps what it
# wrote, and one relaunch completed it). The companion only counts: it never
# writes into Dungeondraft's own folder.
def _thumbnail_counts(listed: dict, ids: list[str]) -> dict[str, int | None] | None:
    """Images without a cached thumbnail, per pack id; None when it cannot tell.

    The bridge names the cache folder (`thumbnails_dir`, taken out of the
    reply because the path names the user); an older bridge does not, and an
    unreadable pack folder leaves the counts unknown too. A pack that opted
    out of third-party reading counts as None.
    """
    folder = listed.pop("thumbnails_dir", None)
    if not folder or not ids:
        return None
    try:
        mounted = {
            str(p.get("id")): str(p.get("version", "")) for p in listed.get("installed") or []
        }
        found = pack_contents.discover(pack_contents.assets_directory(), mounted)["packs"]
    except (ValidationError, OSError):
        return None
    cached = pack_contents.cached_thumbnails(Path(folder))
    return {
        pack_id: pack_contents.images_without_thumbnail(found[pack_id], cached)
        for pack_id in ids
        if pack_id in found
    }


def _thumbnail_warning(listed: dict, counts: dict[str, int | None], saved: str) -> str:
    names = {
        str(p.get("id")): str(p.get("name") or p.get("id")) for p in listed.get("installed") or []
    }
    short = {pack_id: n for pack_id, n in counts.items() if n}
    if not short:
        return ""
    packs = ", ".join(f"{names.get(pack_id, pack_id)} ({n})" for pack_id, n in short.items())
    return (
        f"Dungeondraft has not yet made thumbnails for some images of: {packs}. The first "
        "time it loads such a pack it builds them, and that can crash it (seen on Windows, "
        f"macOS and Linux). {saved}If it closes, start it again and reopen the map: the next "
        "load finishes the thumbnails, and nothing is lost."
    )


@tool()
def prepare_map_with_packs(
    filename: Annotated[
        str,
        Field(
            description=(
                "Bare name for the new map copy, saved in the configured save "
                "directory; must not already exist."
            )
        ),
    ],
    packs: Annotated[
        list[str] | None,
        Field(
            description=(
                "Required: pack ids to include (from list_asset_packs or "
                "search_pack_contents). The copy keeps the open map's packs and "
                "adds these."
            )
        ),
    ] = None,
) -> dict:
    """Copy the open map into one that INCLUDES asset packs, and open it.

    Dungeondraft scopes packs per map and a map's set is fixed when it is
    created, so a map made without packs can never reach them — list_assets on
    it returns only the ~1800 core assets. This writes a copy whose header
    includes the packs and opens that copy, which is how a map gets a library.

    Do this BEFORE building. The copy carries the open map across untouched, so
    running it on an empty scratch map costs nothing, while running it on a
    finished map means continuing in the copy from here on.

    Choose `packs` by what the brief needs: including every installed pack is
    costly on a large library, and one pack can dominate the catalogue. Adding
    more later means preparing another copy.

    The open map is saved first so the copy is current. Assets from a pack the
    map does not include are not merely hidden: placing one produces an object
    Dungeondraft erases on load, so include the packs rather than reaching past
    them. A pack's first load can crash Dungeondraft until its thumbnails are
    made: pass any `thumbnail_warning` on.
    """
    name = require_bare_filename(filename)
    if not name.endswith(".dungeondraft_map"):
        name += ".dungeondraft_map"

    listed = bridge.request("list_asset_packs")
    installed = listed["installed"]
    if not installed:
        raise ValidationError(
            "no asset packs are installed, so there is nothing to include; "
            "install packs in Dungeondraft first"
        )
    if packs is None:
        catalogue = "\n".join(
            f"  {p.get('id')}  {p.get('name') or '(name unavailable)'}"
            for p in sorted(installed, key=lambda p: str(p.get("name") or p.get("id")))
        )
        raise ValidationError(
            "choose which packs this map includes. Omitting them used to mean "
            "every installed pack, which is wrong for a large library: a map's "
            "set is fixed at creation, and one pack alone can carry 129,098 of "
            "141,197 objects. Pick the ones whose subject matches what you are "
            f"building:\n{catalogue}"
        )
    else:
        missing = unknown_ids(installed, packs)
        if missing:
            available = ", ".join(sorted(p["id"] for p in installed))
            raise ValidationError(f"not installed: {missing}. Installed ids: {available}")
    manifest = build_manifest(installed, packs)
    thumbnail_ids = [str(entry.get("id", "")) for entry in manifest]
    thumbnail_counts = _thumbnail_counts(listed, thumbnail_ids)

    status = bridge.request("get_status")
    if not status.get("map_open"):
        raise ValidationError("no map open to copy")
    # Every step below must reach the bridge that read `source`; a map the
    # user opens part-way through starts another instance.
    copying = status.get("bridge_instance")
    source = map_file_path(status)
    if not source:
        raise ValidationError(
            "this map has never been saved, so there is no file to copy; "
            "save_map(filename=...) first"
        )

    save_directory = Path(bridge.request("get_save_directory")["effective"])
    destination = require_within(save_directory, save_directory / name)
    if destination == Path(source).resolve():
        raise ValidationError(
            f"{name} IS the open map. This saves the open map to its own file, "
            "then writes the copy under a new name — choose a different filename"
        )
    if destination.exists():
        raise ValidationError(f"{name} already exists; choose another name")

    before = int((status.get("saving") or {}).get("saves_seen", 0))
    # Pinned from the save to the open: a map opened in between refuses both,
    # so neither the save nor the open can reach it.
    with bridge.pinned(copying):
        try:
            saved = bridge.request("save_map")
        except MapReplacedError as exc:
            raise ValidationError(_copy_replaced(source)) from exc
        return _copy_and_open(
            saved, before, copying, source, destination, manifest, listed, thumbnail_counts
        )


def _copy_replaced(source: str) -> str:
    return (
        "another map was opened in Dungeondraft while preparing the copy, so nothing "
        f"was copied. {source} is unchanged; open it and call prepare_map_with_packs again"
    )


def _copy_and_open(
    saved: dict,
    before: int,
    copying: int | None,
    source: str,
    destination: Path,
    manifest: list,
    listed: dict,
    thumbnail_counts: dict[str, int | None] | None,
) -> dict:
    """prepare_map_with_packs once the save has started: wait, copy, open."""
    if _replaced(copying, bridge.last_instance):
        raise ValidationError(_copy_replaced(source))
    if saved.get("started") is False:
        raise ValidationError("could not save the open map before copying it")
    _wait_for_save(
        expected_path=str(saved.get("path") or ""), saves_before=before, instance=copying
    )

    report = prepare_map_file(Path(source), destination, manifest)
    if thumbnail_counts is not None:
        report["thumbnails"] = [
            {"id": pack_id, "images_without_thumbnail": n}
            for pack_id, n in thumbnail_counts.items()
        ]
        warning = _thumbnail_warning(
            listed, thumbnail_counts, "The open map was saved first, so it is safe. "
        )
        if warning:
            report["thumbnail_warning"] = warning
    # The instance the open has to see replaced. A bridge too old to report
    # one in get_status gets the reading it always had.
    answering = {"bridge_instance": copying} if copying is not None else _status_before_open()
    try:
        _send_open(str(destination))
    except UnsavedEditsError as exc:
        # The save above emptied the bridge's count, so an edit landed between
        # it and the open (another session). Keep it: never discard for them.
        report["opened"] = False
        report["note"] = f"the prepared copy {destination} was written but NOT opened: {exc}"
        return report
    except MapReplacedError:
        # The pin refused it: opening over that map would replace it unasked.
        report["opened"] = False
        report["note"] = (
            f"the prepared copy {destination} was written but NOT opened: another map "
            "was opened in Dungeondraft meanwhile, and it was left as it is. Ask the "
            "user before opening the copy over it"
        )
        return report
    _forget_scattered()
    # This used to report opened: True the moment the command was sent, so a
    # placement made straight afterwards could reach the map being replaced.
    arrived = _wait_for_map(str(destination), previous=_opened_by(answering))
    report["opened"] = arrived["opened"]
    report["note"] = (
        "the prepared copy is now the open map; list_assets here offers every "
        "asset from the included packs"
        if arrived["opened"]
        else arrived["note"]
    )
    return report


ELEMENT_READ_BUDGET = 20000

# Most cells validate_floorplan will flood-fill. Past this the analysis is not
# slow but unbounded, and it runs in this process rather than the editor's.
MAX_ANALYSIS_CELLS = 400_000


# The fields of a listed element that analysis does arithmetic on. The bridge
# sends null for a value JSON cannot carry (an infinite position, set by a raw
# client or an older companion), and one such element used to stop a whole
# tool with a TypeError that named nothing.
_NUMBER_FIELDS = ("position", "points", "scale", "rotation")


def _has_null(value: Any) -> bool:
    if value is None:
        return True
    return isinstance(value, list) and any(_has_null(v) for v in value)


def _set_aside_unreadable(elements: list) -> tuple[list, list[dict]]:
    """The elements analysis can use, and the rest with why, by id."""
    usable: list = []
    unreadable: list[dict] = []
    for element in elements:
        bad = [k for k in _NUMBER_FIELDS if k in element and _has_null(element[k])]
        if not bad:
            usable.append(element)
            continue
        unreadable.append(
            {
                "id": element.get("id"),
                "kind": element.get("kind"),
                "reason": f"its {', '.join(bad)} holds a value Dungeondraft cannot store "
                "(infinite or not a number), so it was left out; delete it or give it a "
                "real position",
            }
        )
    return usable, unreadable


def _unreadable_in(covers: list[dict]) -> list[dict]:
    """Every element _read_all set aside, across the kinds read."""
    return [e for cover in covers for e in cover.get("unreadable", [])]


def _read_all(
    kind: str,
    *,
    include_points: bool = False,
    include_bounds: bool = False,
    budget: int = ELEMENT_READ_BUDGET,
) -> tuple[list, dict]:
    """Every element of one kind, paged, plus how much it actually covered."""
    elements: list = []
    total = 0
    offset = 0
    while True:
        page = bridge.request(
            "list_elements",
            kind=kind,
            limit=500,
            offset=offset,
            include_points=include_points,
            **({"include_bounds": True} if include_bounds else {}),
        )
        batch = list(page.get("elements", []))
        total = int(page.get("total", len(batch)))
        elements.extend(batch)
        offset += len(batch)
        if not batch or offset >= total or len(elements) >= budget:
            break
    read = len(elements)
    elements, unreadable = _set_aside_unreadable(elements)
    cover = {"kind": kind, "total": total, "read": read, "complete": read >= total}
    if unreadable:
        cover["unreadable"] = unreadable
    return elements, cover


def _coverage_shortfall(coverages: list[dict]) -> str:
    """ "walls 500 of 900, ..." for each kind not read in full, else ""."""
    return ", ".join(
        f"{c['kind']} {c['read']} of {c['total']}" for c in coverages if not c["complete"]
    )


def _with_coverage(report: dict, coverages: list[dict]) -> dict:
    """Attach read coverage, and refuse to call a partly-read map clean."""
    report["coverage"] = {
        cover["kind"]: {k: cover[k] for k in ("total", "read", "complete")} for cover in coverages
    }
    unreadable = _unreadable_in(coverages)
    if unreadable:
        report["unreadable_elements"] = unreadable
    short = _coverage_shortfall(coverages)
    report["complete"] = not short
    if short:
        report["ok"] = False
        warning = (
            f"INCOMPLETE: only {short} could be read, so this verdict does not cover "
            "the whole map and is NOT a clean result."
        )
        report["note"] = f"{warning} {report['note']}" if report.get("note") else warning
    return report


def map_file_path(status: dict) -> str:
    """The map's file path, or \"\" when it has never been saved."""
    value = str(status.get("map_file") or "").strip()
    return "" if value in ("", "Null", "null", "<null>") else value


def _wait_for_save(
    expected_path: str = "",
    saves_before: int = -1,
    timeout: float = 60.0,
    strict: bool = True,
    instance: int | None = None,
) -> dict:
    """Block until Dungeondraft has DEMONSTRABLY finished writing the map.

    What settles it is `last_saved`, the path Dungeondraft reports it finished
    writing: a backup goes to `user://backups/...` and will not match.

    `strict` chooses what an unconfirmed save means. A caller about to COPY the
    file (prepare_map_with_packs) must not proceed on a maybe, so it raises. A
    caller that merely waited for its own save gets `{\"completed\": False}` and
    the reason: the save may still be running, and the one thing that must not
    follow an uncertain save is another save.

    `instance` is the bridge that started the save. A map opened during the
    wait starts another one, whose counters begin again and never show this
    save, so that ends the wait at once instead of after `timeout`.
    """
    deadline = time.monotonic() + timeout
    state: dict = {}
    while time.monotonic() < deadline:
        # Unpinned: a replaced map is an answer here, not a refusal.
        with bridge.pinned(None):
            status = bridge.request("get_status")
        state = status["saving"]
        if _replaced(instance, status.get("bridge_instance")):
            replaced = "another map was opened in Dungeondraft before this save could be confirmed"
            if strict:
                raise ValidationError(f"{replaced}, so the file must not be copied")
            return {
                "path": expected_path,
                "completed": False,
                "reason": "map_replaced",
                "note": f"{replaced}, so whether the file was written is unknown; check its "
                "timestamp. The open map is now a different one.",
            }
        if (
            expected_path
            and not state.get("in_flight")
            and state.get("last_failed") == expected_path
        ):
            # Began and never finished, and nothing is saving now: waiting
            # longer cannot help. Measured with the Unofficial Patch, whose
            # recovery wrote a backup after the wedge, so the stale marker was
            # gone and this reported "still saving" until the timeout.
            if strict:
                raise ValidationError(
                    f"Dungeondraft started saving {expected_path} and never finished, "
                    "so the file was not written and must not be copied"
                )
            # The state describes the LAST save, here another file (the patch's
            # rescue backup): its path and last_saved would read as this map's.
            # Name the file that was asked for, and the other one for what it is.
            failed = {
                k: v for k, v in state.items() if k not in ("path", "last_saved", "is_backup")
            }
            other = str(state.get("last_saved") or "")
            if other and other != expected_path:
                failed["other_file_saved"] = other
            return {
                **failed,
                "path": expected_path,
                "completed": False,
                "reason": "failed",
                "note": (
                    "Dungeondraft started writing this file and never finished, so it "
                    "was NOT written; its log usually shows an exception under World.Save. "
                    "Nothing is saving now, so call save_map again. If that reports that "
                    "no save started, Dungeondraft's saving is wedged until a restart."
                ),
            }
        if state.get("last_result") == "stale":
            raise ValidationError(
                f"Dungeondraft started saving {state.get('stale_path') or 'the map'} "
                f"and never reported finishing it, so the file is probably incomplete "
                f"and must not be copied. {state.get('note') or ''}"
            )
        if not state.get("in_flight"):
            settled = int(state.get("saves_seen", 0)) > saves_before
            if expected_path:
                settled = settled and str(state.get("last_saved") or "") == expected_path
            if settled:
                return {**state, "completed": True}
            if not state.get("tracked"):
                if strict:
                    raise ValidationError(
                        "this Dungeondraft is not reporting save events, so a finished "
                        "save cannot be confirmed; the file must not be treated as written"
                    )
                return {
                    **state,
                    "completed": False,
                    "reason": "untracked",
                    "note": (
                        "this Dungeondraft is not reporting save events, so the save "
                        "cannot be confirmed from here. Check the file's timestamp before "
                        "relying on it; do not assume it was not written."
                    ),
                }
        time.sleep(0.5)
    if strict:
        raise ValidationError(
            f"the map did not finish saving within {timeout}s "
            f"(last_saved={state.get('last_saved')!r}, saves_seen={state.get('saves_seen')!r}); "
            "not copying a file that may be partial"
        )
    return {
        **state,
        "completed": False,
        "reason": "still_saving",
        "note": (
            f"the save had not finished after {timeout:.0f}s. It is probably still "
            "running — do NOT call save_map again, which would start a second write of "
            "the same file. Poll get_status until saving.in_flight is false and "
            "saving.last_saved names this path."
        ),
    }


# Dungeondraft's Change Map Size window clamps each side to this range, measured
# on 1.2: 129 tiles stopped at 128 and 1 at 8. The bridge refuses the same.
MAP_TILES_MIN = 8
MAP_TILES_MAX = 128
# The Unofficial Patch widens its resize to 1..500 and calls 200 safe. The
# schema allows that range; the bridge applies the vanilla one without the patch.
PATCH_MAP_TILES_MIN = 1
PATCH_MAP_TILES_MAX = 200

# Layer VALUES a placement may use. 1100 is the Unofficial Patch's Above Lights
# layer; the bridge refuses it when the patch is not loaded.
OBJECT_LAYERS = [*range(-500, 1000, 100), 1100]

MAX_SEARCHES = 8
# Longest pack id or name list_assets(pack=) accepts. Ids are 8 characters;
# names are a pack author's title.
MAX_PACK_REF = 120
# A theme for list_assets: the bridge refuses longer input and searches at most
# MAX_SEARCHES of the theme's words.
MAX_THEME_CHARS = 64
# The most assets one multi-term call returns in total. A term's own `limit`
# still applies; this is what stops several generous terms compounding into one
# enormous result. Measured: four terms at limit=40 returned 160 paths in a
# single 25,700-character block — compact, and still more than a caller
# choosing between assets can use. A search is for picking a handful.
MAX_MULTI_RESULTS = 80


# How many candidate paths a ranked search pulls back to score locally. The
# whole category used to come across so the server could rank it, which on a
# 141,197-asset library exceeded the bridge's own buffer cap: it dropped the
# connection mid-response and every tokens/fuzzy search failed outright
# (measured 2026-09-14). The bridge now filters to candidates first.
RANK_CANDIDATE_LIMIT = 2000
# Fuzzy has to tolerate a typo, and a misspelt term cannot be its own filter.
# A prefix can: "barrle" prefixed to "bar" still reaches barrel. Short terms
# are sent whole.
FUZZY_PREFIX = 3


def _candidate_terms(query: str, mode: str) -> list[str]:
    """What the bridge filters on for this query, given how it will be scored."""
    words = [word for word in re.split(r"[^A-Za-z0-9]+", query.lower()) if word]
    if mode == "fuzzy":
        return [word[:FUZZY_PREFIX] for word in words]
    return words


def _candidates(category: str, query: str, mode: str, vanilla_only: bool, scope: list[str]) -> dict:
    """Paths worth scoring for this query, filtered in the bridge."""
    request: dict = {
        "category": category,
        "terms": [*_candidate_terms(query, mode), *scope],
        "limit": RANK_CANDIDATE_LIMIT,
    }
    if vanilla_only:
        request["vanilla_only"] = True
    return bridge.request("list_assets", **request)


def _colorable_indices(assets: list[str], colourable: set[str]) -> list[int]:
    """Which of `assets` carry a colour mask, as positions rather than paths.

    Repeating the paths is what made `colorable` 47% of a listing. The caller
    already has the list; an index into it says the same thing in three
    characters.
    """
    return [index for index, path in enumerate(assets) if path in colourable]


def _colorable_paths(answer: dict) -> list[str]:
    """`colorable` as paths, whichever way the bridge reported it.

    The bridge reports indices into `assets` — repeating the paths was 47% of a
    listing's bytes. Older bridges reported the paths themselves, and a mixed
    pair is exactly what a partial upgrade looks like.
    """
    assets = list(answer.get("assets", []))
    out = []
    for entry in answer.get("colorable", []):
        if isinstance(entry, int) and not isinstance(entry, bool):
            if 0 <= entry < len(assets):
                out.append(assets[entry])
        else:
            out.append(str(entry))
    return out


def _sizes_by_path(answer: dict) -> dict[str, tuple[list, list]]:
    """Each listed asset's canvas size and drawn rect, keyed by its path.

    The bridge reports them parallel to its own `assets`. A ranked search
    reorders the paths it asked for by name, so they are carried by path, never
    by position. Empty when the bridge skipped the scan or predates it.
    """
    sizes = answer.get("sizes")
    drawn = answer.get("drawn")
    if not isinstance(sizes, list) or not isinstance(drawn, list):
        return {}
    return {
        str(path): (size, rect)
        for path, size, rect in zip(answer.get("assets", []), sizes, drawn, strict=False)
    }


def _size_fields(assets: list[str], by_path: dict[str, tuple[list, list]]) -> dict:
    """`sizes` and `drawn` parallel to `assets`, or nothing when none were read."""
    if not by_path:
        return {}
    return {
        "sizes": [by_path.get(path, ([], []))[0] for path in assets],
        "drawn": [by_path.get(path, ([], []))[1] for path in assets],
    }


def _distinct_terms(searches: list[str]) -> list[str]:
    """The terms as given, minus blanks and repeats, order preserved."""
    seen: set[str] = set()
    terms: list[str] = []
    for raw in searches:
        term = str(raw).strip()
        if not term or term.lower() in seen:
            continue
        seen.add(term.lower())
        terms.append(term)
    return terms


def _list_assets_many(
    category: str,
    searches: list[str],
    search: str,
    limit: int,
    vanilla_only: bool,
    match_mode: str,
    min_score: float,
    scope: list[str],
) -> dict:
    """Several searches in one call, surveying the category at most once.

    The saving is a round trip per term for the model, and — in the ranked
    modes — one whole-category survey instead of one per term for the editor,
    which is the expensive half. Every term still reports its own matches,
    because merging them would hide which term found nothing.
    """
    if search:
        raise ValidationError(
            "pass either search or searches, not both — searches already takes a list"
        )
    terms = _distinct_terms(searches)
    if not terms:
        raise ValidationError("searches must hold at least one non-empty term")
    if len(terms) > MAX_SEARCHES:
        raise ValidationError(
            f"{len(terms)} searches is past the {MAX_SEARCHES} one call runs; "
            "split them, or search a broader term and read the listing"
        )
    require_positive(limit, "limit")
    per_term = min(limit, max(1, MAX_MULTI_RESULTS // len(terms)))

    out: dict = {"category": category, "match_mode": match_mode, "terms": terms}
    results: dict[str, dict] = {}

    if match_mode == "substring":
        # The bridge filters substrings over the whole category, so each term is
        # its own cheap request; there is nothing to reuse between them.
        for term in terms:
            params = {"category": category, "search": term, "limit": per_term}
            if vanilla_only:
                params["vanilla_only"] = True
            if scope:
                params["terms"] = scope
            answer = bridge.request("list_assets", **params)
            results[term] = {
                "matched": answer.get("matched", 0),
                "returned": answer.get("returned", 0),
                "assets": answer.get("assets", []),
                "colorable": _colorable_indices(
                    list(answer.get("assets", [])), set(_colorable_paths(answer))
                ),
                "colorable_scanned": answer.get("colorable_scanned", False),
                **_size_fields(list(answer.get("assets", [])), _sizes_by_path(answer)),
            }
            for shared in ("total", "total_unfiltered", "hidden_unusable"):
                out.setdefault(shared, answer.get(shared, 0))
    else:
        # One candidate filter per term, each bounded, instead of one transfer
        # of the whole category for the call: the category is the thing that
        # does not fit.
        survey_complete = True
        chosen: list[str] = []
        for term in terms:
            everything = _candidates(category, term, match_mode, vanilla_only, scope)
            surveyed = list(everything.get("assets", []))
            for shared in ("total", "total_unfiltered", "hidden_unusable"):
                out.setdefault(shared, everything.get(shared, 0))
            if int(everything.get("matched", len(surveyed))) > len(surveyed):
                survey_complete = False
            matches = rank_assets(surveyed, term, mode=match_mode, min_score=min_score)
            ranked = matches[:per_term]
            results[term] = {
                "matched": len(matches),
                "returned": len(ranked),
                "assets": [match.path for match in ranked],
                "scores": [round(match.score, 3) for match in ranked],
            }
            chosen.extend(path for path in results[term]["assets"] if path not in chosen)

        # One colour-mask scan for every winner, not one per term: the same asset
        # can win for two terms, and the mask is a property of the asset.
        colorable: set[str] = set()
        by_path: dict[str, tuple[list, list]] = {}
        scanned = True
        if chosen:
            detail = bridge.request(
                "list_assets", category=category, only=chosen, limit=len(chosen)
            )
            colorable = set(_colorable_paths(detail))
            scanned = bool(detail.get("colorable_scanned", False))
            by_path = _sizes_by_path(detail)
        for entry in results.values():
            entry["colorable"] = _colorable_indices(entry["assets"], colorable)
            entry["colorable_scanned"] = scanned
            entry.update(_size_fields(entry["assets"], by_path))

        out["survey_complete"] = survey_complete
        if not survey_complete:
            out["note"] = (
                f"at least one term matched more than the {RANK_CANDIDATE_LIMIT} "
                "candidates a ranked search scores, so better matches may exist that "
                "were never scored. A term with no matches here is NOT a reliable "
                "'not found' — use match_mode='substring', which filters in the bridge "
                "over the whole category."
            )

    for term, found in results.items():
        if found["assets"]:
            continue
        retried = _retry_with_equivalents(
            found,
            term,
            lambda query: _list_assets_one(
                category, query, per_term, vanilla_only, match_mode, min_score, scope
            ),
        )
        results[term] = {key: retried[key] for key in TERM_RESULT_KEYS if key in retried}

    out["results"] = results
    out["colorable_are"] = "indices into that term's assets"
    out["per_term_limit"] = per_term
    swapped = {
        term: found["matched_with"] for term, found in results.items() if "matched_with" in found
    }
    if swapped:
        out["equivalents_used"] = swapped
    empty = [term for term, found in results.items() if not found["assets"]]
    if empty:
        shortfall = (
            f"no asset matched {empty}. This is string matching, not meaning: widen the "
            "term, or list the category to see what vocabulary it uses."
        )
        out["note"] = f"{out['note']} {shortfall}" if out.get("note") else shortfall
    return out


@tool()
def list_assets(
    category: Annotated[
        str,
        Field(
            description=(
                "Asset category, e.g. 'Objects', 'Walls', 'Paths', 'Terrain', "
                "'Lights', 'Portals', 'Roofs'; see list_asset_categories."
            )
        ),
    ] = "Objects",
    search: Annotated[
        str,
        Field(
            description=(
                "Case-insensitive term matched against asset paths ('chair', "
                "'door', 'grass'); empty lists the category."
            )
        ),
    ] = "",
    limit: Annotated[
        int, Field(description="Most asset paths returned in one call (default 100).")
    ] = 100,
    vanilla_only: Annotated[
        bool,
        Field(
            description=(
                "Only core Dungeondraft assets, so pack assets cannot crowd them out of a page."
            )
        ),
    ] = False,
    match_mode: Annotated[
        str,
        Field(
            description=(
                "'substring' (default, contiguous), 'tokens' (every word, any "
                "order) or 'fuzzy' (tokens plus resemblance, ranked)."
            )
        ),
    ] = "substring",
    min_score: Annotated[
        float,
        Field(
            description=(
                "Lowest similarity score, 0 to 1, kept when match_mode is 'fuzzy' "
                "(default 0.55); other modes ignore it."
            )
        ),
    ] = DEFAULT_MIN_SCORE,
    searches: Annotated[
        list[str] | None,
        Field(
            max_length=MAX_SEARCHES,
            description=(
                f"Up to {MAX_SEARCHES} terms looked up in one call, instead of `search`. "
                "They share one budget of results, so more terms means fewer each."
            ),
        ),
    ] = None,
    pack: Annotated[
        str,
        Field(
            max_length=MAX_PACK_REF,
            description="Id or name of a pack this map includes; limits results to it.",
        ),
    ] = "",
    theme: Annotated[
        str,
        Field(
            max_length=MAX_THEME_CHARS,
            description=(
                "A theme ('kitchen', 'tavern', 'forest') instead of search terms: the "
                f"Theme Search mod names its words and up to {MAX_SEARCHES} are searched, "
                "with results under `results` as for `searches`. Objects only. "
                "Refused without the mod."
            ),
        ),
    ] = "",
) -> dict:
    """List asset paths in a category, optionally filtered by a case-insensitive substring.

    Pass a returned path, verbatim, as the 'asset' of the create tools.

    With `searches` (up to 8 terms; more is refused, so split the call) results
    come under `results`, keyed by term, sharing a budget of 80 paths
    (`per_term_limit`): for choosing a handful, not reading the catalogue.

    Results depend on the packs THIS MAP includes: none gives the ~1800 core
    assets, a full library over a hundred thousand. If a search comes up thin,
    search_pack_contents before concluding an asset does not exist.

    `colorable` lists INDEXES into `assets` of assets with a colour mask: they
    take `color` at placement, and the mask shows red without one. Colour
    cannot be changed afterwards — check before choosing.

    `sizes` [w, h] is each asset's canvas and `drawn` [x, y, w, h] the part its
    art covers, in woxels at scale 1, parallel to `assets`. Pack art often fills
    under half its canvas, so fit spacing, rugs and shadows to `drawn`.
    `colorable_scanned` false: too many to scan for colour or size; narrow it.

    match_mode: 'substring' (default, contiguous); 'tokens' (every word, any
    order: "table round" finds round_table_01); 'fuzzy' (tokens plus
    resemblance, so "barrle" lands; ranked, with `scores`, cut at min_score).
    None understand meaning: "mug" will not find a tankard. A blank term is
    retried only under words naming the same thing (rug/carpet, armour/armor);
    `matched_with` says which matched, `also_tried` lists misses.

    A `pack` this map does not include is refused, naming the choices.
    """
    require_choice(match_mode, list(MATCH_MODES), "match_mode")
    if not 0.0 <= min_score <= 1.0:
        raise ValidationError(f"min_score must be between 0 and 1, got {min_score}")
    scope: list[str] = []
    chosen_pack: dict | None = None
    if pack.strip():
        if vanilla_only:
            raise ValidationError(
                "pass pack or vanilla_only, not both — core assets belong to no pack"
            )
        chosen_pack = _resolve_included_pack(pack)
        scope = [f"packs/{chosen_pack['id']}/".lower()]
    theme_info: dict | None = None
    if theme.strip():
        if search or searches is not None:
            raise ValidationError("pass theme, search or searches, not more than one")
        if category != "Objects":
            raise ValidationError("theme searches Objects only")
        theme_info = bridge.request("theme_terms", theme=theme.strip())
        # A word Theme Search does not know is searched as itself, as the mod does.
        searches = list(theme_info.get("terms") or [theme.strip().lower()])
    if searches is not None:
        result = _list_assets_many(
            category, searches, search, limit, vanilla_only, match_mode, min_score, scope
        )
    else:
        result = _list_assets_one(
            category, search, limit, vanilla_only, match_mode, min_score, scope
        )
        if search and not result.get("assets"):
            result = _retry_with_equivalents(
                result,
                search,
                lambda query: _list_assets_one(
                    category, query, limit, vanilla_only, match_mode, min_score, scope
                ),
            )
    if chosen_pack is not None:
        result["pack"] = chosen_pack
    if theme_info is not None:
        result["theme"] = {
            key: theme_info.get(key)
            for key in ("theme", "found", "terms", "words_in_index", "related_themes")
        }
    return result


# What one term of a multi-search carries back, out of a full single search.
TERM_RESULT_KEYS = (
    "matched",
    "returned",
    "assets",
    "scores",
    "colorable",
    "colorable_scanned",
    "sizes",
    "drawn",
    "matched_with",
    "also_tried",
)


def _retry_with_equivalents(empty: dict, query: str, search: Callable[[str], dict]) -> dict:
    """A blank search retried under words that name the same thing.

    Only true equivalents are tried (rug/carpet, armor/armour; see
    asset_search.EQUIVALENT_WORDS), and a hit says which wording matched, so
    the caller is never handed a substitute it did not see being made.
    """
    tried: list[str] = []
    for reworded in equivalent_queries(query):
        found = search(reworded)
        if found.get("assets"):
            found["matched_with"] = reworded
            found["note"] = (
                f"nothing matched {query!r}; these matched {reworded!r}, which names "
                f"the same thing. {found.get('note') or ''}"
            ).strip()
            return found
        tried.append(reworded)
    if tried:
        empty["also_tried"] = tried
    return empty


def _resolve_included_pack(wanted: str) -> dict:
    """The included pack `wanted` names, by id or name, or a refusal listing them.

    Only packs THIS MAP includes resolve: assets from any other are hidden from
    list_assets and would not survive a reload, so a filter on one could only
    ever come back empty.
    """
    listed = bridge.request("list_asset_packs")
    included = [
        {"id": str(p.get("id") or ""), "name": str(p.get("name") or "")}
        for p in listed.get("included_in_this_map", [])
        if p.get("id")
    ]
    key = wanted.strip().lower()
    for field in ("id", "name"):
        exact = [p for p in included if p[field].lower() == key]
        if len(exact) == 1:
            return exact[0]
    partial = [p for p in included if key in p["name"].lower()]
    if len(partial) == 1:
        return partial[0]
    choices = ", ".join(f"{p['id']} ({p['name'] or 'unnamed'})" for p in included)
    if len(partial) > 1:
        raise ValidationError(f"pack {wanted!r} matches more than one included pack: {choices}")
    elsewhere = [
        p
        for p in listed.get("installed_but_not_in_this_map", [])
        if key in (str(p.get("id") or "").lower(), str(p.get("name") or "").lower())
    ]
    if elsewhere:
        raise ValidationError(
            f"pack {wanted!r} is installed but this map does not include it, so its "
            "assets cannot be used here; prepare_map_with_packs makes a copy that does. "
            f"Included packs: {choices or 'none'}"
        )
    if not included:
        raise ValidationError(
            f"this map includes no asset packs, so pack {wanted!r} cannot match; "
            "list_asset_packs shows what is installed"
        )
    raise ValidationError(f"no included pack is {wanted!r}. Choose one of: {choices}")


def _list_assets_one(
    category: str,
    search: str,
    limit: int,
    vanilla_only: bool,
    match_mode: str,
    min_score: float,
    scope: list[str],
) -> dict:
    """One search: filtered in the bridge, or ranked here over its candidates."""
    if match_mode == "substring" or not search:
        params = {"category": category, "search": search, "limit": limit}
        if vanilla_only:
            params["vanilla_only"] = True
        if scope:
            params["terms"] = scope
        answer = bridge.request("list_assets", **params)
        # A skipped scan sends nulls; say nothing rather than null.
        for unread in ("sizes", "drawn"):
            if answer.get(unread) is None:
                answer.pop(unread, None)
        return answer

    # Ranked modes need the whole category to rank over, which is more than the
    # colour-mask scan will cover — so pull the paths, rank here, then ask for
    # the winners BY NAME. That second call is what keeps `colorable` populated
    # for the handful the caller actually chooses between, which matters
    # because colour is baked at placement and cannot be fixed afterwards.
    everything = _candidates(category, search, match_mode, vanilla_only, scope)
    surveyed = list(everything.get("assets", []))
    survey_complete = int(everything.get("matched", len(surveyed))) <= len(surveyed)

    all_matches = rank_assets(surveyed, search, mode=match_mode, min_score=min_score)
    ranked = all_matches[:limit]

    result: dict = {
        "category": category,
        "match_mode": match_mode,
        "total": everything.get("total", 0),
        "total_unfiltered": everything.get("total_unfiltered", 0),
        "hidden_unusable": everything.get("hidden_unusable", 0),
        "surveyed": len(surveyed),
        "survey_complete": survey_complete,
        "matched": len(all_matches),
        "returned": len(ranked),
        "assets": [match.path for match in ranked],
        "scores": [round(match.score, 3) for match in ranked],
        "matched_terms": [list(match.matched) for match in ranked],
    }
    if not ranked:
        result["colorable"] = []
        result["colorable_scanned"] = True
        if not survey_complete:
            # Never advise broadening a search that was never scored in full:
            # the missing match may simply be past the candidate cap.
            result["note"] = (
                f"no asset scored at or above {min_score} for {search!r}, but only "
                f"{len(surveyed)} of {everything.get('matched')} candidate paths in "
                f"{category} were scored (the cap is {RANK_CANDIDATE_LIMIT}). This is "
                "NOT a reliable 'not found' — narrow the search, or use "
                "match_mode='substring', which filters in the bridge over the whole "
                "category."
            )
            return result
        result["note"] = (
            f"no asset scored at or above {min_score} for {search!r} in {category}. "
            "This is string matching, not meaning — try a broader term, or list "
            "the category without a search to see what vocabulary it uses."
        )
        return result

    detail = bridge.request(
        "list_assets", category=category, only=result["assets"], limit=len(ranked)
    )
    result["colorable"] = _colorable_indices(result["assets"], set(_colorable_paths(detail)))
    result["colorable_are"] = "indices into assets"
    result["colorable_scanned"] = detail.get("colorable_scanned", False)
    result.update(_size_fields(result["assets"], _sizes_by_path(detail)))
    result["note"] = detail.get("note", "")
    if not survey_complete:
        incomplete = (
            f"only {len(surveyed)} of {everything.get('matched')} candidate paths in "
            f"{category} were scored (the cap is {RANK_CANDIDATE_LIMIT}), so better "
            "matches may exist that were never scored."
        )
        result["note"] = f"{incomplete} {result['note']}".strip()
    return result


@tool()
def get_skill(
    name: Annotated[
        str,
        Field(
            description=("Name of a procedure from the listing; omit both arguments to list them.")
        ),
    ] = "",
    file: Annotated[
        str,
        Field(
            description=(
                "Path of a linked reference file that a skill named, read in place of a skill."
            )
        ),
    ] = "",
) -> dict | str:
    """Step-by-step map-making procedures: interiors, outdoor scenes, lighting,
    materials, composition, visual review and rebuilding from a .dd2vtt.

    Call with no arguments to list them, each with when to use it. Before
    building or reviewing a map, read the one that fits the request:
    get_skill(name=\"...\"). It ends with the files it links to (shared
    references, other skills); read those with get_skill(file=\"...\") when it
    tells you to. Plain markdown comes back."""
    library, served = _skill_library()
    if not name and not file:
        return skills.listing(library, served)
    return skills.read(name=name, file=file, library=library)


@tool()
def search_pack_contents(
    searches: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=MAX_SEARCHES,
            description=f"1 to {MAX_SEARCHES} terms, e.g. ['pergola', 'well', 'hay bale'].",
        ),
    ],
    category: Annotated[
        str, Field(description="Asset category to search (default 'Objects').")
    ] = "Objects",
    packs: Annotated[
        list[str] | None,
        Field(
            description=("Limit the search to these pack ids; omit to search every installed pack.")
        ),
    ] = None,
    match_mode: Annotated[
        str, Field(description="'tokens' (default; every word, any order) or 'substring'.")
    ] = "tokens",
    limit: Annotated[
        int,
        Field(
            description=(
                "Top paths returned per term (default 20; at most 80 shared across all terms)."
            )
        ),
    ] = 20,
) -> dict:
    """Search INSIDE every installed asset pack, including packs this map lacks.

    list_assets sees only the packs this map includes, and list_asset_packs
    only names the rest. Use this at preflight, or when list_assets comes up
    thin, to choose packs by what they contain. Read-only; Dungeondraft need not
    be running.

    Terms match asset paths and the pack's own tags. Not synonyms: "mug" will
    not find a tankard.

    Per term, `matched_by_pack` counts every match in each pack, and `best`
    holds the top paths (`limit` per term, 80 shared), grouped by pack.
    `packs_found` says, for each pack with a match, whether this map includes
    it and whether the running Dungeondraft has it loaded.

    Packs whose authors opted out of third-party tools reading them are not
    searched; they are listed under `not_searched`.

    A path from a pack the map does not include cannot be placed here. To use
    it: preview_assets to look, then prepare_map_with_packs(filename,
    packs=[ids]), which keeps the map's current packs and adds these. A pack
    Dungeondraft has not loaded cannot be included until it is.
    """
    require_choice(match_mode, ["tokens", "substring"], "match_mode")
    require_choice(category, list(pack_contents.CATEGORIES), "category")
    require_positive(limit, "limit")
    terms = _distinct_terms(searches)
    if not terms:
        raise ValidationError("searches must hold at least one non-empty term")
    if len(terms) > MAX_SEARCHES:
        raise ValidationError(f"{len(terms)} searches is past the {MAX_SEARCHES} one call runs")
    per_term = min(limit, max(1, MAX_MULTI_RESULTS // len(terms)))

    folder = pack_contents.assets_directory()
    # The bridge knows which packs THIS map includes and which versions are
    # mounted. Without it the search still works; inclusion is just unknown.
    mounted: dict[str, str] | None = None
    included: set[str] | None = None
    bridge_note = ""
    try:
        listed = bridge.request("list_asset_packs")
        mounted = {str(p.get("id")): str(p.get("version", "")) for p in listed.get("installed", [])}
        included = {str(p.get("id")) for p in listed.get("included_in_this_map", [])}
    except DungeondraftMCPError as exc:
        # Unreachable, untrusted (another release's token) or an older bridge:
        # all leave the file search intact.
        bridge_note = (
            "Dungeondraft is not reachable or could not answer, so whether it has "
            "each pack loaded and whether the open map includes it are unknown "
            f"(null): {exc}"
        )
    found = pack_contents.discover(folder, mounted)
    available = found["packs"]
    if packs is not None:
        unknown = sorted(set(packs) - set(available))
        if unknown:
            raise ValidationError(
                f"no installed pack has id {unknown}. Ids here: {sorted(available)}"
            )
        available = {pack_id: available[pack_id] for pack_id in packs}

    results = pack_contents.search(available, terms, category, mode=match_mode, limit=per_term)
    hit = sorted({pack_id for r in results.values() for pack_id in r["matched_by_pack"]})
    packs_found = {
        pack_id: {
            "name": available[pack_id].name,
            "author": str(available[pack_id].info.get("author", "")),
            "version": str(available[pack_id].info.get("version", "")),
            "included_in_this_map": None if included is None else pack_id in included,
            "loaded_in_dungeondraft": None if mounted is None else pack_id in mounted,
        }
        for pack_id in hit
    }
    not_searched = [
        {
            "id": pack_id,
            "name": pack.name,
            "reason": "its author opted out of third-party tools reading the pack",
        }
        for pack_id, pack in available.items()
        if pack.restricted
    ] + [{"file": entry["file"], "reason": entry["reason"]} for entry in found["unreadable"]]
    result: dict[str, Any] = {
        "category": category,
        "match_mode": match_mode,
        "per_term_limit": per_term,
        "packs_searched": sum(1 for pack in available.values() if not pack.restricted),
        "results": results,
        "packs_found": packs_found,
    }
    if not_searched:
        result["not_searched"] = not_searched
    duplicates = {k: v for k, v in found["duplicates"].items() if k in available}
    if duplicates:
        result["duplicate_pack_files"] = duplicates
    if bridge_note:
        result["note"] = bridge_note
    return _bounded(result)


PREVIEW_ASSETS_LIMIT = 32


@tool()
def preview_assets(
    assets: Annotated[
        list[str],
        Field(
            max_length=PREVIEW_ASSETS_LIMIT,
            description=(
                "Asset paths from list_assets or search_pack_contents, at most "
                f"{PREVIEW_ASSETS_LIMIT}; cells are laid out in this order."
            ),
        ),
    ],
    category: Annotated[
        str,
        Field(
            description=("Asset category the paths belong to; must match them (default 'Objects').")
        ),
    ] = "Objects",
    columns: Annotated[
        int, Field(description="Columns in the contact sheet, 1 to 8 (default 4).")
    ] = 4,
    cell_px: Annotated[
        int, Field(description="Pixel size each asset is fitted into, 32 to 256 (default 128).")
    ] = 128,
    true_scale: Annotated[
        bool,
        Field(
            description=(
                "Draw every asset at one scale, set by the largest, so relative "
                "sizes show; default fits each to its cell."
            )
        ),
    ] = False,
) -> list[Image | str]:
    """LOOK at candidate assets before committing to one. Read-only.

    Asset names are not reliable descriptions: `bench_01` is a stone bench, and
    that is easy to miss until it is placed in a timber tavern.

    Returns ONE contact sheet, so comparing N candidates costs one image. Cells are laid out
    row-major **in the order you passed them**, so you already know which is
    which — pass the candidates in a deliberate order.

    Assets drawn on a BLUE-GREY ground are colourable: what you are seeing is
    the unpainted red mask, not the asset's real colour. It will render in
    whatever `color` you pass at placement, and flat red if you pass none.
    Everything else sits on neutral grey and is showing its actual art.

    Use this when CHOOSING a material family — the structural, supporting and
    accent families a map commits to — not before every placement. A map uses
    few distinct assets and repeats each many times, so the decisions worth
    looking at are a handful per map.

    A thumbnail on a plain ground will not tell you how something reads against
    your floor under your lighting. It catches the gross mistake (stone where
    you wanted wood); the map render still settles the subtle one.

    With true_scale, `woxels_per_cell` says what a cell spans.

    Returns the sheet and JSON: per asset, in order, `sizes` [w, h] woxels at
    scale 1 and `drawn` [x, y, w, h], the opaque part (Objects only).
    """
    if not assets:
        raise ValidationError("assets must not be empty — pass paths from list_assets")
    if len(assets) > PREVIEW_ASSETS_LIMIT:
        raise ValidationError(
            f"{len(assets)} assets is more than one sheet can show usefully "
            f"(max {PREVIEW_ASSETS_LIMIT}). "
            "Narrow the candidates with list_assets first — the point is to choose "
            "between a few, not to browse the library."
        )
    require_choice(columns, list(range(1, 9)), "columns")
    if not 32 <= cell_px <= 256:
        raise ValidationError(f"cell_px must be between 32 and 256, got {cell_px}")
    result = bridge.request(
        "preview_assets",
        category=category,
        assets=list(assets),
        columns=columns,
        cell_px=cell_px,
        true_scale=true_scale,
        name="asset_preview.png",
    )
    # Read and decoded here, not handed to Image(path=...), which base64s any
    # file at all without looking at it.
    preview = _capture_path(result.get("path"), "asset_preview.png")
    data = _wait_for_file(preview, timeout=10.0)
    _prune_captures(returning=preview)
    # The sizes go back as data beside the image: a caption gets ignored (S3).
    facts: dict = {"assets": list(assets), "columns": result.get("columns", columns)}
    for key in ("sizes", "drawn", "woxels_per_cell", "colorable", "missing"):
        if result.get(key) is not None:
            facts[key] = result[key]
    return [Image(data=data, format="png"), json.dumps(facts, separators=(",", ":"))]


@tool()
def repair_terrain(
    force: Annotated[
        bool,
        Field(
            description=(
                "Blank a splat that is already usable, throwing away working "
                "terrain; off by default."
            )
        ),
    ] = False,
) -> dict:
    """Rebuild a level's terrain splat when the engine dropped it. Destructive.

    Only needed on a map whose terrain has already been lost. Symptom: every
    terrain call answers "the terrain splat image is empty", and Dungeondraft's
    log carries `Expected data size of N bytes in Image::create()` at load.

    That happens when a map was resized while its terrain was not. The splat
    keeps the pixel dimensions it was created with, the mismatch is silent
    until the map is next opened, and Godot then refuses the image and drops
    every painted stroke — while the save that produced it reported success.
    set_map_size now resizes the rasters with the map, so new maps do not reach
    this state; this repairs one that already did.

    It does not recover anything. The painted terrain is gone before this runs;
    all it restores is a usable surface to paint on, so the terrain has to be
    laid down again afterwards. Nothing else on the map is touched.

    """
    status = bridge.request("get_status")
    if not status.get("map_open"):
        raise ValidationError("no map open")
    return bridge.request("repair_terrain", force=force)


@tool()
def validate_scene(
    samples: Annotated[
        int,
        Field(
            description=(
                "Grid resolution per side for the terrain read, 2 to 64 (default "
                "48); higher is slower and finds smaller gaps."
            )
        ),
    ] = 48,
    emitter_reach: Annotated[
        float,
        Field(
            description=(
                "How close, in woxels, an emitter must be to account for a light "
                "(default 256, one tile)."
            )
        ),
    ] = DEFAULT_EMITTER_REACH,
) -> dict:
    """Check that the map has ground and that its light has causes. Read-only.

    Two failures that a render shows but cannot diagnose, and that no element
    count can show at all:

      bare_ground   open ground with no terrain painted on it. Terrain is the
                    one part of a map with no element count, so a building
                    standing in an unpainted void reports as a complete,
                    correct map everywhere else. Cells occupied or enclosed by
                    walls are skipped — an interior is floored with patterns,
                    not terrain, and would otherwise read as bare on a
                    perfectly finished map.
      lights        every light, split into `explained` (something nearby could
                    be emitting it) and `unexplained` (nothing could). A pool
                    of warm light on bare boards with no candle, hearth or
                    lantern reads as a mistake immediately, and a viewer
                    notices before they can say why.

    Lights match emitters by asset NAME, so read it as a prompt: an oddly named
    source reads as unexplained. `explained` names the asset it credited.

    `arrangement` is advice and never affects `ok`: how many objects sit at
    scale 1.0 on quarter turns, and how much of the map the build covers.
    `art_families` is advice too: objects, walls and terrain slots counted per
    pack (`core` is the stock library). Packs are drawn in different styles,
    so counts outside the family the plan chose are worth a look.

    Outdoors, remember the global condition is itself a source. Under daylight
    the open ground needs no local sources at all; at night it wants the light
    to come from things that are in the scene.

    A light is meant to sit on its source, so `emitter_reach` defaults to one
    tile.
    """
    if samples < 2 or samples > 64:
        raise ValidationError("samples must be between 2 and 64")
    if emitter_reach <= 0:
        raise ValidationError("emitter_reach must be positive")
    status = bridge.request("get_status")
    if not status.get("map_open"):
        raise ValidationError("no map open")
    map_size = tuple(status.get("map_size_woxels", [0, 0]))

    wall_list, wall_cover = _read_all("walls", include_points=True)
    terrain = bridge.request("get_terrain", samples=samples)
    object_list, object_cover = _read_all("objects")
    light_list, light_cover = _read_all("lights")

    ground = find_bare_ground(
        map_size,
        list(terrain.get("weights", [])),
        wall_list,
        slots=terrain.get("slots"),
        weights2=terrain.get("weights2"),
    )
    lit = find_unexplained_lights(light_list, object_list, reach=emitter_reach)
    return _with_coverage(
        {
            "bare_ground": ground,
            "lights": lit,
            "arrangement": arrangement.review(map_size, object_list, wall_list, light_list),
            "art_families": pack_census(
                {
                    "objects": [str(o.get("asset", "")) for o in object_list],
                    "walls": [str(w.get("asset", "")) for w in wall_list],
                    "terrain": [str(t) for t in terrain.get("slots") or [] if t],
                }
            ),
            "ok": ground["ok"] and lit["ok"],
            "level_id": status.get("level_id"),
        },
        [wall_cover, object_cover, light_cover],
    )


@tool()
def validate_floorplan(
    cell_woxels: Annotated[
        int,
        Field(
            description=(
                "Analysis resolution in woxels (default 64, a quarter tile); "
                "smaller is more exact and slower, and a value above a door's width"
                " can seal doorways."
            )
        ),
    ] = 64,
    min_room_tiles: Annotated[
        float,
        Field(
            description=(
                "Ignore enclosed areas smaller than this many tiles (default 1.0), "
                "so slivers between near-touching walls are not rooms."
            )
        ),
    ] = 1.0,
) -> dict:
    """Check a floorplan's structure BEFORE furnishing it. Read-only.

    Answers the questions element counts cannot: is every room reachable, does
    every door open onto something, and is there a way in from outside. A sealed
    room and a connected one have identical counts.

    Returns the enclosed regions with their area and bounds, which portals each
    touches, and `findings`:

      sealed_regions         enclosed areas with no route from outside, even
                             with every door treated as open. Usually a missing
                             door, or one that missed its wall.
      portals_not_in_a_wall  a door touching no wall — what a failed wall-mount
                             looks like. It cuts no opening in anything.
      portals_to_nowhere     a door whose two sides are the same region, so it
                             connects nothing.
      exterior_openings      portals connecting a region to the outside. A
                             window counts too, so a building listed here may
                             still have no way IN. Check the assets.
      vtt_reversed_portals   a door with closed=false or a window with
                             closed=true: in a VTT export it acts as the other.
                             Delete it and add_portal again without `closed`.

    `ok` is true when nothing in the first three lists appeared. Treat it as a
    gate: no furniture, foliage or dressing until it passes, because repairing
    structure after furnishing means moving everything twice.

    Doors are analysed as openings regardless of their `closed` flag — that
    controls light, not movement.
    """
    require_positive(cell_woxels, "cell_woxels")
    if cell_woxels > WOXELS_PER_TILE:
        raise ValidationError(
            f"cell_woxels={cell_woxels} is coarser than one tile ({WOXELS_PER_TILE}); "
            "a doorway would be sealed by rounding and every room would read as "
            "unreachable. Use 128 or less."
        )
    status = bridge.request("get_status")
    if not status.get("map_open"):
        raise ValidationError("no map open")
    size = list(status.get("map_size_woxels") or [0, 0])
    cells = (float(size[0]) / cell_woxels) * (float(size[1]) / cell_woxels)
    if cells > MAX_ANALYSIS_CELLS:
        raise ValidationError(
            f"cell_woxels={cell_woxels} divides this {int(size[0])}x{int(size[1])} map into "
            f"{int(cells):,} cells, past the {MAX_ANALYSIS_CELLS:,} this analysis will "
            "attempt. Use a larger cell; 64 (a quarter tile) is the default and is "
            "finer than any doorway."
        )
    wall_list, wall_cover = _read_all("walls", include_points=True)
    portal_list, portal_cover = _read_all("portals")
    report = analyse(
        tuple(status.get("map_size_woxels", [0, 0])),
        wall_list,
        portal_list,
        cell=cell_woxels,
        min_room_tiles=min_room_tiles,
    )
    report["level_id"] = status.get("level_id")
    report["level_count"] = status.get("level_count")
    return _with_coverage(report, [wall_cover, portal_cover])


@tool()
def validate_placements(
    tolerance_woxels: Annotated[
        float,
        Field(
            description=(
                "How far past a wall's centre line, in woxels, an object may reach "
                "on both sides before it counts as crossing (default 24, not "
                "negative)."
            )
        ),
    ] = DEFAULT_TOLERANCE,
) -> dict:
    """Find objects that intrude on the architecture. Read-only.

    Use it after furnishing, before judging the render by eye. These defects
    look correct in every element count and placement response.

      crossing_walls    real footprint on BOTH sides of a wall. Flush against
                        a wall is correct and never reported.
      wall_caps         posts and beams on layer 700+ over a wall or a wall
                        join: the caps the skills ask for. Advice.
      wall_mounted      paintings, wall lanterns, curtains on their wall;
                        faces_room false = turned around.
      blocking_portals  an object in a doorway or across a window.
      unmeasurable      no texture_size, so not checked: not the same as clean.
      stacked           two LARGE objects in one place on one layer (crates in
                        crates). Deliberate pairs land here too. Advice.
      adrift_fixtures   torches, tapestries, hearths away from any wall.
                        Matched by name: read the distance and decide.
      surface_overflow  dressing reaching past the table, desk or counter it
                        stands on. A draped cloth lands here too. Advice.
      lone_kit_parts    one part of a multi-piece fixture without its sibling:
                        bedding without a frame, a hearth base without its
                        chimney, a curtain without its rod. Advice.

    A tankard on a table is NOT reported: it is on a higher layer. Footprints
    are rotation-aware. A finding is evidence, not a verdict: a hearth set INTO
    a thick wall is deliberate and will be reported.

    The default `tolerance_woxels` (24) keeps flush furniture quiet.
    """
    if tolerance_woxels < 0:
        raise ValidationError("tolerance_woxels cannot be negative")
    status = bridge.request("get_status")
    if not status.get("map_open"):
        raise ValidationError("no map open")
    object_list, object_cover = _read_all("objects")
    wall_list, wall_cover = _read_all("walls", include_points=True)
    portal_list, portal_cover = _read_all("portals")
    report = find_intrusions(
        object_list,
        wall_list,
        portal_list,
        tolerance=tolerance_woxels,
    )
    report["stacked"] = find_stacks(object_list)
    report["adrift_fixtures"] = find_adrift_fixtures(object_list, wall_list)
    report["surface_overflow"] = find_surface_overflow(object_list)
    report["lone_kit_parts"] = find_lone_kit_parts(object_list)
    report["level_id"] = status.get("level_id")
    return _with_coverage(report, [object_cover, wall_cover, portal_cover])


@tool()
def list_elements(
    kind: Annotated[
        str,
        Field(
            description=(
                "One of 'objects' (default), 'walls', 'lights', 'paths', 'portals',"
                " 'roofs' or 'texts'."
            )
        ),
    ] = "objects",
    limit: Annotated[
        int,
        Field(
            description=(
                "Most elements returned (default 200); read `total` and `truncated` for the rest."
            )
        ),
    ] = 200,
    include_points: Annotated[
        bool,
        Field(
            description=(
                "Also return each wall's and path's polyline (default false; large on big maps)."
            )
        ),
    ] = False,
    offset: Annotated[
        int, Field(description="Skip this many elements first, for paging through a large map.")
    ] = 0,
    include_bounds: Annotated[
        bool,
        Field(
            description=(
                "Give objects `opaque_bounds` too; reads every texture's pixels "
                "once, so ask only when fitting something."
            )
        ),
    ] = False,
) -> dict:
    """List elements currently on the map with their ids, positions, rotation, scale and asset.

    Use the returned ids with move_element / modify_object / delete_element / select_elements.

    Walls and paths are shapes, not points: without include_points they report
    a meaningless single position (a real hand-built map lists every wall at
    [0, 0]); get_element always includes the polyline for one element. Use
    `offset` to page through a large map.

    Objects carry `bounds`, [x0, y0, x1, y1] in woxels after scale and
    rotation: where the canvas reaches.

    `total` is how many elements of this kind exist, `count` how many came back,
    and `truncated` says plainly that there are more. Read `total`, not `count`,
    before concluding anything about the whole map.
    """
    params: dict[str, Any] = {
        "kind": kind,
        "limit": limit,
        "include_points": include_points,
        "offset": offset,
    }
    if include_bounds:
        params["include_bounds"] = True
    result = bridge.request("list_elements", **params)
    for element in result.get("elements", []):
        add_bounds(element)
        _light_in_editor_units(element)
    return result


@tool()
def get_composition_snapshot() -> dict:
    """Describe the current map's spatial structure for generation or review.

    Returns map bounds, a fixed 3-by-3 grid, every kind's element count,
    occupied grid cells, and geometric bounds. It is a compact factual summary
    of the map currently open in Dungeondraft, not an aesthetic score or a
    substitute for a whole-map export and focused screenshot.
    """
    return bridge.request("get_composition_snapshot")


@tool()
def get_element(
    id: Annotated[
        int, Field(description="Element id from a create call, list_elements or get_recent_nodes.")
    ],
) -> dict:
    """Get details (kind, position, rotation, scale, asset) for a single element by id.

    Objects carry `bounds` and `opaque_bounds`, [x0, y0, x1, y1] in woxels after
    scale and rotation. `bounds` is the asset's whole canvas; `opaque_bounds`
    is the part its art actually covers. Fit a bed, rug or shadow to the
    opaque bounds of the objects it goes under, not to their positions.
    """
    return _light_in_editor_units(add_bounds(bridge.request("get_element", id=id)))


@tool()
def list_levels() -> dict:
    """List the map's levels (floors) with their index, id and label, plus the current index."""
    return bridge.request("list_levels")


# --------------------------------------------------------------------------
# Create
# --------------------------------------------------------------------------


# A placement that passes no snap follows the user's Dungeondraft panel.
SNAP_MODES = ["none", "grid", "auto"]


def _mod_grid(state: dict) -> snapping.SnapGrid | None:
    """The snap mod's grid from a bridge get_snap_settings reply, or None.

    An isometric grid is checked against the mod itself: v1.2.5 snaps it as
    horizontal hex and v1.1.2 not at all, so the mod's own answer decides.
    """
    if not state.get("mod_loaded"):
        return None
    grid = snapping.grid_from_settings(state.get("settings") or {})
    if grid is not None and grid.geometry == "isometric":
        answers = bridge.request("get_snap_settings", points=snapping.ISOMETRIC_PROBES)
        if snapping.isometric_matches_hex(grid, answers.get("mod_snapped")):
            grid = dataclasses.replace(grid, isometric_as_hex=True)
    return grid


def _snap_grid(
    mode: str, vanilla: snapping.SnapGrid = snapping.VANILLA_HALF
) -> tuple[snapping.SnapGrid | None, dict]:
    """The grid `mode` asks for right now, and what to tell the caller about it.

    `vanilla` is what Dungeondraft's own tool for this job snaps to without
    the mod: see snapping.VANILLA_TILE / VANILLA_HALF.
    """
    if mode == "":
        mode = user_settings.snap_default()
    require_choice(mode, SNAP_MODES, "snap")
    if mode == "none":
        return None, {}
    state = bridge.request("get_snap_settings")
    settings = state.get("settings") or {}
    mod_grid = _mod_grid(state)
    mod_on = mod_grid is not None and bool(settings.get("custom_snap_enabled"))
    info: dict = {"mode": mode, "applied": False}
    if mode == "auto":
        if not state.get("vanilla_snapping"):
            info["reason"] = "snapping is off in Dungeondraft (its S key), so nothing was snapped"
            return None, info
        if not mod_on or mod_grid is None:
            info["reason"] = "the Custom Snap Mod is not loaded or not enabled"
            return None, info
        grid = mod_grid
    else:
        grid = mod_grid if mod_on and mod_grid is not None else vanilla
    if not grid.supported:
        info["reason"] = (
            f"this version of the snap mod does not snap its {grid.geometry} grid "
            "in a way the bridge knows"
        )
        return None, info
    info.update(applied=True, grid=grid.describe())
    return grid, info


def _snap_xy(grid: snapping.SnapGrid | None, x: float | None, y: float | None):
    if grid is None or x is None or y is None:
        return x, y
    snapped = snapping.snap(grid, x, y)
    return snapped if snapped is not None else (x, y)


def _snap_delta(grid: snapping.SnapGrid | None, dx: float, dy: float) -> tuple[float, float]:
    if grid is None:
        return dx, dy
    snapped = snapping.snap_delta(grid, dx, dy)
    return snapped if snapped is not None else (dx, dy)


def _snap_points(grid: snapping.SnapGrid | None, points: list[list[float]]) -> list[list[float]]:
    if grid is None:
        return points
    return [list(_snap_xy(grid, float(p[0]), float(p[1]))) for p in points]


# Ids scatter_objects placed, so moving loose detail does not pick up the
# panel's snap default: with 'Snap to my grid', a session nudged a scattered
# rubble piece and it landed on a hex point (Windows, 2026-09-24). Kept for this
# server process only, and forgotten when a map opens, since ids are per map.
_SCATTERED: set[int] = set()
# The bridge instance those ids belong to. Ids are per map, and the user can
# open another map in Dungeondraft without this server knowing.
_scattered_on: object = None


def _forget_scattered() -> None:
    _SCATTERED.clear()


def _scattered(answered_by: int | None = None) -> set[int]:
    """The scattered ids, emptied first if the bridge is now serving another map.

    `answered_by` is the instance behind a reply the caller already has. Without
    one this asks ping, not get_status: it reports `bridge_instance` and walks
    nothing.
    """
    global _scattered_on
    instance = answered_by
    if instance is None:
        reply = bridge.request("ping")
        instance = reply.get("bridge_instance") if isinstance(reply, dict) else None
    if instance != _scattered_on:
        _forget_scattered()
        _scattered_on = instance
    return _SCATTERED


def _move_snap(
    snap: str, ids: list[int], vanilla: snapping.SnapGrid
) -> tuple[snapping.SnapGrid | None, dict]:
    """_snap_grid for a move: an omitted snap leaves scattered detail loose."""
    if (
        snap == ""
        and ids
        and all(int(i) in _SCATTERED for i in ids)
        and all(int(i) in _scattered() for i in ids)
    ):
        if user_settings.snap_default() == "none":
            return None, {}
        return None, {
            "mode": "none",
            "applied": False,
            "reason": "placed by scatter_objects, so it stays loose: the panel's "
            "snap default does not apply; pass snap to snap it anyway",
        }
    return _snap_grid(snap, vanilla)


def _with_snap(result: dict, info: dict) -> dict:
    if info and isinstance(result, dict):
        result["snap"] = info
    return result


@tool()
def get_snap_settings() -> dict:
    """Report the grid the user snaps to. Read-only.

    Dungeondraft's snapping (and the Custom Snap Mod's square or hex grid)
    moves the MOUSE, so coordinates you pass are placed exactly as given.
    Placement tools take `snap` to match the user's grid instead:

      'none'  place exactly where asked. Pass it only when the user asks for
              exact coordinates; otherwise leave snap out, and the user's
              Placements choice in Dungeondraft's Battlemap MCP Bridge panel applies.
      'auto'  snap to the Custom Snap Mod's grid when the user has snapping
              on and the mod enabled - where their own cursor would land.
              Otherwise nothing moves, and the reply says why.
      'grid'  snap to the mod's grid if it is enabled, else to the grid
              Dungeondraft's own tool uses: the tile (256) for walls, rooms,
              lights, moves and prefabs, the half tile (128) for objects,
              doors and windows, paths and copies. Ignores the S toggle.

    Returns vanilla_snapping, mod_loaded, mod_enabled, preset, `placements`
    (the panel's default for an omitted snap, with a note on using it) and `grid`
    (geometry square/hex_h/hex_v/isometric, interval, offset, radial mode).
    Isometric snaps as horizontal hex where the mod does (snaps_like), and is
    otherwise reported and never applied.
    On a hex map, build on that lattice and say so. Never change the user's
    snap settings; they are theirs.
    """
    state = bridge.request("get_snap_settings")
    settings = state.get("settings") or {}
    grid = _mod_grid(state)
    out = {
        "vanilla_snapping": state.get("vanilla_snapping"),
        "mod_loaded": bool(state.get("mod_loaded")),
        "mod_enabled": bool(settings.get("custom_snap_enabled")) and grid is not None,
        "preset": state.get("preset"),
        "grid": grid.describe() if grid is not None else None,
    }
    if state.get("unreadable"):
        out["note"] = (
            f"this version of the snap mod has no '{state['unreadable']}' setting, "
            "so its grid could not be read"
        )
    auto_grid, auto = _snap_grid("auto")
    out["auto_snaps"] = auto_grid is not None
    if not out["auto_snaps"]:
        out["auto_reason"] = auto.get("reason")
    placements = {
        "value": user_settings.snap_default(),
        "source": "panel" if "snap_default" in user_settings.load() else "default",
    }
    out["placements"] = placements
    if placements["value"] == "auto":
        out["placements_note"] = (
            "The user chose 'Snap to my grid' in Dungeondraft's Battlemap MCP Bridge panel: "
            "leave snap out and placements follow their grid. Pass snap='none' "
            "only when the user asks for exact coordinates."
        )
    elif out["auto_snaps"]:
        out["placements_note"] = (
            "Placements land exactly where asked unless you pass snap. Pass "
            "snap='auto' for walls, furniture and lights to follow the user's "
            "grid; leave scatter and loose detail unsnapped."
        )
    else:
        out["placements_note"] = "Placements land exactly where asked."
    return out


class LightSpec(BaseModel):
    """A light's settings, as add_light takes them."""

    model_config = ConfigDict(extra="forbid")

    color: str = ""
    energy: float = 1.0
    range: float = 2.0
    shadows: bool = True
    asset: str = ""


class PlacedLight(LightSpec):
    """One entry of add_light(lights=[...]): a light and where it goes."""

    x: float | None = None
    y: float | None = None


def _light_params(spec: object, where: str, model: type[LightSpec] = LightSpec) -> dict:
    """A light entry, validated and turned into bridge params."""
    if isinstance(spec, model):
        item = spec
    else:
        try:
            item = model.model_validate(spec)
        except PydanticValidationError as invalid:
            raise ValidationError(f"{where}: {invalid.errors()[0]['msg']}") from invalid
    require_hex_color(item.color, f"{where}.color")
    require_finite(item.energy, f"{where}.energy")
    require_finite(item.range, f"{where}.range")
    params: dict = {
        "energy": item.energy,
        "range": item.range / EDITOR_RANGE_PER_SCALE,
        "shadows": item.shadows,
    }
    if item.color:
        params["color"] = item.color
    if item.asset:
        params["asset"] = item.asset
    if isinstance(item, PlacedLight):
        require_finite(item.x, f"{where}.x")
        require_finite(item.y, f"{where}.y")
        if item.x is not None:
            params["x"] = item.x
        if item.y is not None:
            params["y"] = item.y
    return params


@tool()
def import_image(
    path: Annotated[
        str,
        Field(
            description=(
                "Absolute path to a local PNG the user named (at most 32 MiB, 8192 "
                "px per side, 16 million pixels)."
            )
        ),
    ],
    x: Annotated[float, Field(description="Centre X in woxels (256 per tile).")],
    y: Annotated[float, Field(description="Centre Y in woxels (256 per tile, y grows down).")],
    width: Annotated[
        float, Field(description="Unrotated width in woxels, transparent margins included.")
    ],
    height: Annotated[
        float | None,
        Field(
            description=(
                "Unrotated height in woxels, margins included; omit to keep the aspect ratio."
            )
        ),
    ] = None,
    rotation: Annotated[float, Field(description="Rotation in degrees (default 0).")] = 0.0,
    sorting: Annotated[
        int, Field(description="0 draws over, 1 under, other objects on the same layer.")
    ] = 0,
    layer: Annotated[
        int,
        Field(
            description=(
                "Layer VALUE, a multiple of 100 from -500 to 900 (also 1100 with "
                "the Unofficial Patch), not a menu index. Higher draws above. "
                "Default 100."
            )
        ),
    ] = 100,
    block_light: Annotated[
        bool, Field(description="Whether the image stops light passing through it (default false).")
    ] = False,
    snap: Annotated[
        str,
        Field(
            description=(
                "'none' places exactly as given; 'grid' snaps to the grid; 'auto' "
                "follows the user's Custom Snap grid. Omit to use their Placements "
                "setting. See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Place a local PNG on the map as an object, as dragging it in would.

    Never guess a path: use one the user named. Alpha is kept.
    The saved map holds the image, so it reopens without the file. The
    returned id works with move, modify, duplicate, delete, undo and
    checkpoints. The image does not join the asset library, so list_assets
    will not find it. Reimporting changed bytes makes a new texture.
    PNG only.
    For a reusable tagged library entry, use create_image_pack instead.
    """
    source = Path(path).expanduser()
    if not source.is_absolute() or not source.is_file():
        raise ValidationError("path must be an absolute path to a local PNG file")
    if source.suffix.lower() != ".png":
        raise ValidationError("only PNG images are supported")
    if source.stat().st_size > image_import.MAX_BYTES:
        raise ValidationError("PNG must not exceed 32 MiB")
    require_finite(x, "x")
    require_finite(y, "y")
    require_positive(width, "width")
    if height is not None:
        require_positive(height, "height")
    require_finite(rotation, "rotation")
    require_choice(sorting, [0, 1], "sorting")
    require_choice(layer, OBJECT_LAYERS, "layer")
    image_import.read_png(str(source))
    grid, snap_info = _snap_grid(snap)
    x, y = _snap_xy(grid, x, y)
    params: dict[str, Any] = dict(
        path=source.resolve().as_posix(),
        x=x,
        y=y,
        width=width,
        rotation=rotation,
        sorting=sorting,
        layer=layer,
        block_light=block_light,
    )
    if height is not None:
        params["height"] = height
    return _with_snap(bridge.request("import_image", **params), snap_info)


class PackImage(BaseModel):
    """A PNG and its searchable library name and tags."""

    model_config = ConfigDict(extra="forbid")
    path: str
    name: str
    tags: list[str]


@tool()
def create_image_pack(
    filename: Annotated[
        str,
        Field(
            description=(
                "Bare name for the NEW .dungeondraft_pack, written into "
                "Dungeondraft's configured asset folder; existing files are never "
                "overwritten."
            )
        ),
    ],
    name: Annotated[str, Field(description="Title of the pack, related to the map or project.")],
    images: Annotated[
        list[PackImage],
        Field(
            description=(
                "Images to include, each {path: absolute PNG path, name: library "
                "name, tags: list of descriptive tags such as ['furniture', "
                "'oak']}."
            )
        ),
    ],
    pack_id: Annotated[
        str,
        Field(
            description=(
                "Optional eight alphanumeric characters; generated when omitted. "
                "Prefer a new id during a live session."
            )
        ),
    ] = "",
    author: Annotated[
        str,
        Field(description=("Optional author name for the pack, at most 120 printable characters.")),
    ] = "",
) -> dict:
    """Build a native, reusable .dungeondraft_pack of named, tagged PNG objects.

    Writes only into Dungeondraft's configured asset folder (Settings > Assets),
    never to an arbitrary path, and never over an existing file. PNG alpha is
    kept.

    This creates a complete pack; it does not edit third-party archives. To
    extend a collection, rebuild from the full image list under a new filename.
    Prefer a new id during a live session; Dungeondraft caches loaded pack ids.

    After writing, ask the user to restart Dungeondraft so it mounts the pack
    (an Assets window rescan is untested), then prepare_map_with_packs with the
    returned id. This tool does not refresh
    the editor or change the open map's included packs. search_pack_contents can
    already list the new archive from disk. Embedded import_image objects stay
    map-local; these pack assets become searchable library entries once included.
    """
    entries = [PackImage.model_validate(item).model_dump() for item in images]
    return image_import.build_pack(filename, name, entries, pack_id, author)


@tool()
def place_object(
    asset: Annotated[
        str,
        Field(
            description=("An Objects asset path, verbatim from list_assets(category='Objects').")
        ),
    ],
    x: Annotated[
        float | None,
        Field(
            description=("X position in woxels (256 per tile); omit x and y for the map center.")
        ),
    ] = None,
    y: Annotated[
        float | None,
        Field(
            description=(
                "Y position in woxels (256 per tile, y grows down); omit x and y "
                "for the map center."
            )
        ),
    ] = None,
    scale: Annotated[
        float, Field(description="Size multiplier, greater than 0 (default 1.0).")
    ] = 1.0,
    rotation: Annotated[float, Field(description="Rotation in degrees (default 0).")] = 0.0,
    sorting: Annotated[
        int, Field(description="0 draws over, 1 under, other objects on the same layer.")
    ] = 0,
    layer: Annotated[
        int,
        Field(
            description=(
                "Layer VALUE, a multiple of 100 from -500 to 900 (also 1100 with "
                "the Unofficial Patch), not a menu index. Higher draws above. "
                "Default 100; raise it to put something on a surface."
            )
        ),
    ] = 100,
    color: Annotated[
        str,
        Field(
            description=(
                "'#rrggbb' hex colour for a colourable asset (list_assets "
                "`colorable`), baked at placement and never changeable afterwards; "
                "empty places it uncoloured."
            )
        ),
    ] = "",
    modulate: Annotated[
        str,
        Field(
            description=(
                "Retained for compatibility; any nonempty value is refused because "
                "the tint does not survive saving."
            )
        ),
    ] = "",
    block_light: Annotated[
        bool | None,
        Field(
            description=(
                "Whether the object stops light passing through it; omit to leave "
                "the engine default."
            )
        ),
    ] = None,
    snap: Annotated[
        str,
        Field(
            description=(
                "'none' places exactly as given; 'grid' snaps to the grid; 'auto' "
                "follows the user's Custom Snap grid. Omit to use their Placements "
                "setting. See get_snap_settings."
            )
        ),
    ] = "",
    light: Annotated[
        LightSpec | None,
        Field(
            description=(
                "Light made at the object's position in the same undo step: {color,"
                " energy, range, shadows, asset} as for add_light. The reply "
                "carries light_id."
            )
        ),
    ] = None,
) -> dict:
    """Place an object (prop) on the current map. Returns the new element id.

    If you place a colourable asset WITHOUT a colour, the response comes back
    with `colorable: true` and `mask_fraction`, and its note says whether the
    object is a flat red shape or just has red accents.
    Colour is baked at placement, so the fix is to delete it and place it
    again with `color`. Choose one that suits the object (a blue banner, a
    green tablecloth); if nothing fits better, Dungeondraft's own default is
    #6b3834.

    Two different tints, do not confuse them: `color` is Dungeondraft's own
    colourable-asset colour, the same thing the app's colour picker sets. Only
    assets carrying the colourable attribute respond to it (including colorable
    carpets and crystals); on any other asset it is stored and never renders.
    `modulate` is refused.

    Layer 100 is where most objects belong. Raise `layer` to put something ON a
    surface: a floor pattern sits on 100, so a mug placed on 100 can be buried
    by it, while 200 puts the mug above. `sorting` only reorders siblings within
    one layer and cannot do this. The response reports the layer the object
    actually landed on.

    `light` makes a lantern and its glow in one undo step; the reply carries
    `light_id`.
    """
    require_positive(scale, "scale")
    require_choice(sorting, [0, 1], "sorting")
    require_choice(layer, OBJECT_LAYERS, "layer")
    require_finite(x, "x")
    require_finite(y, "y")
    require_finite(rotation, "rotation")
    require_hex_color(color, "color")
    require_hex_color(modulate, "modulate")
    if modulate:
        raise ValidationError(
            "modulate is unavailable because Dungeondraft does not preserve it when saving "
            "and reopening. No changes were made."
        )
    grid, snap_info = _snap_grid(snap)
    x, y = _snap_xy(grid, x, y)
    params = {
        "asset": asset,
        "scale": scale,
        "rotation": rotation,
        "sorting": sorting,
        "layer": layer,
    }
    if x is not None:
        params["x"] = x
    if y is not None:
        params["y"] = y
    if color:
        params["color"] = color
    if block_light is not None:
        params["block_light"] = block_light
    if light is not None:
        params["light"] = _light_params(light, "light")
    return _with_snap(bridge.request("place_object", **params), snap_info)


BATCH_LIMIT = 100


class PlacedObject(BaseModel):
    """One entry of a place_objects batch: place_object's arguments for one object."""

    model_config = ConfigDict(extra="forbid")

    asset: str
    x: float | None = None
    y: float | None = None
    scale: float = 1.0
    rotation: float = 0.0
    sorting: int = 0
    layer: int = 100
    color: str = ""
    modulate: str = ""
    block_light: bool | None = None
    light: LightSpec | None = None


@tool()
def place_objects(
    objects: Annotated[
        list[PlacedObject] | None,
        Field(
            max_length=BATCH_LIMIT,
            description=(
                f"Up to {BATCH_LIMIT} entries, each with place_object's arguments "
                "(asset, x, y, scale, rotation, sorting, layer, color, block_light,"
                " light). All-or-nothing. Give objects or file, not both."
            ),
        ),
    ] = None,
    file: Annotated[
        str,
        Field(
            description=(
                "Absolute path to a JSON file of up to 1000 entries (a list, or "
                "{'objects': [...]}), instead of objects."
            )
        ),
    ] = "",
    snap: Annotated[
        str,
        Field(
            description=(
                "Snap mode applied to every entry that has an x and y. 'none' "
                "places exactly as given; 'grid' snaps to the grid; 'auto' follows "
                "the user's Custom Snap grid. Omit to use their Placements setting."
                " See get_snap_settings."
            )
        ),
    ] = "",
    defaults: Annotated[
        dict | None,
        Field(
            description=(
                "Fields merged under every entry (e.g. color, layer, scale); a "
                "field an entry sets wins. Not asset, x or y. A file may carry "
                "its own as {'defaults': {...}, 'objects': [...]}; this argument "
                "wins over the file's, key by key."
            )
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        Field(
            description=(
                "Place nothing; report every bad entry (first 20), how many would "
                "place, and how many lie off the map. Needs a 1.5.1 bridge."
            )
        ),
    ] = False,
) -> dict:
    """Place many objects at chosen positions in ONE call and ONE undo step.

    Use it whenever you know where several things go: a row of tables, the
    dressing on a bar, eight trees ringing a clearing. Each entry takes the
    same arguments as place_object and behaves identically.

    `scatter_objects` is for RANDOM arrangement over an area; this is for
    deliberate positions.

    Up to 100 entries in `objects`. Every asset is checked before anything is
    placed, and if one entry fails the whole batch is rolled back, so the map
    never holds a half-finished batch whose ids you were not told.

    Use `file` when a script computed the positions: write the file and pass
    its path instead of copying hundreds of entries into the call. The reply is
    then compact: `placed`, `id_ranges` ([first, last] runs of ids) and
    `colorable_without_color`.

    Fields every entry shares (a palette's color, a layer) go in `defaults`
    once. Check a large batch with `dry_run` first: it lists every bad entry,
    where a real call stops at the first.

    Returns `objects`: one {id, position, layer} per entry, in the order you
    passed them (with `light_id` for an entry that has a `light`), plus `ids`.
    Entries placed from a colourable asset with no color are listed in the
    note: those are flat red, and colour cannot be added afterwards. Give each
    one a color that suits it; if nothing fits better, Dungeondraft's own
    default is #6b3834.

    One undo() reverses the whole batch while it is the latest operation.
    A batch placed entirely at scale 1.0 on quarter turns comes back with an
    `arrangement_note`: most placements read better with slight variation.
    """
    if file and objects:
        raise ValidationError("give objects or file, not both")
    file_defaults: dict = {}
    if file:
        entries, file_defaults = _batch_file(file)
        limit = FILE_BATCH_LIMIT
    else:
        entries = list(objects or [])
        limit = BATCH_LIMIT
    if not entries:
        raise ValidationError("objects must not be empty")
    if len(entries) > limit:
        raise ValidationError(
            f"{len(entries)} objects is past the {limit} one call places; "
            "split it, or use scatter_objects for incidental detail"
        )
    entries = _merged_entries(entries, {**file_defaults, **(defaults or {})})
    if dry_run:
        return _check_entries(entries, snap)
    items = [_batch_params(entry, f"objects[{index}]") for index, entry in enumerate(entries)]
    grid, snap_info = _snap_grid(snap)
    for item in items:
        if "x" in item and "y" in item:
            item["x"], item["y"] = _snap_xy(grid, item["x"], item["y"])
    if file:
        result = bridge.request("place_objects", objects=items, compact=True)
    else:
        result = bridge.request("place_objects", objects=items)
    note = arrangement.batch_note(items)
    if note and isinstance(result, dict):
        result["arrangement_note"] = note
    return _with_snap(result, snap_info)


FILE_BATCH_LIMIT = 1000
FILE_BATCH_BYTES = 4 * 1024 * 1024


_WINDOWS_DRIVE = re.compile(r"([A-Za-z]):[\\/](.*)\Z", re.DOTALL)


def _wsl_hint(file: str) -> str:
    """How a Windows drive path reads to a server under WSL, or "".

    Only reached when the path is not absolute here, i.e. on a POSIX server:
    `C:/...` was refused from WSL and the same file loaded as `/mnt/c/...`
    (measured 2026-09-24).
    """
    match = _WINDOWS_DRIVE.match(file)
    if not match:
        return ""
    rest = match.group(2).replace("\\", "/")
    return (
        f". This server runs on Linux or macOS, where {file} is not a path; "
        f"if it runs under WSL, the same file is /mnt/{match.group(1).lower()}/{rest}"
    )


DRY_RUN_PROBLEMS_SHOWN = 20


def _check_entries(entries: list, snap: str) -> dict:
    """place_objects(dry_run=True): every problem in the batch, placing nothing.

    The bridge's check is a command of its own, check_objects, never a flag on
    place_objects: a bridge too old to know it refuses the command, where it
    would have ignored a flag and placed the batch.
    """
    problems: list[tuple[int, str]] = []
    kept: list[int] = []
    items: list[dict] = []
    for index, entry in enumerate(entries):
        try:
            items.append(_batch_params(entry, f"objects[{index}]"))
        except ValidationError as refused:
            problems.append((index, str(refused)))
            continue
        kept.append(index)
    grid, snap_info = _snap_grid(snap)
    for item in items:
        if "x" in item and "y" in item:
            item["x"], item["y"] = _snap_xy(grid, item["x"], item["y"])
    try:
        checked = bridge.request("check_objects", objects=items) if items else None
    except BridgeCommandError as exc:
        if not str(exc).startswith("unknown cmd"):
            raise
        raise BridgeCommandError(
            "The Dungeondraft bridge predates dry_run, so it could not check the batch; "
            "nothing was placed. Install the bridge from this companion "
            "(install_dungeondraft_bridge) and restart Dungeondraft."
        ) from exc
    return _with_snap(_dry_run_reply(problems, kept, checked), snap_info)


def _dry_run_reply(
    server_problems: list[tuple[int, str]], kept: list[int], checked: dict | None
) -> dict:
    """One dry-run reply from the problems found here and the bridge's check.

    The bridge saw only the entries in `kept`, so its index i is entry kept[i];
    its `error` is the text that follows "objects[i]".
    """
    problems = list(server_problems)
    refused: set[int] = set()
    for found in (checked or {}).get("problems", []):
        index = kept[int(found["index"])]
        refused.add(index)
        problems.append((index, f"objects[{index}]{found['error']}"))
    problems.sort(key=lambda problem: problem[0])
    return {
        "dry_run": True,
        "would_place": len(kept) - len(refused),
        "problems": [message for _, message in problems[:DRY_RUN_PROBLEMS_SHOWN]],
        "problem_count": len(problems),
        "out_of_bounds": int((checked or {}).get("out_of_bounds", 0)),
    }


_PER_ENTRY_FIELDS = ("asset", "x", "y")


def _merged_entries(entries: list, defaults: dict) -> list:
    """Each entry laid over `defaults`; fields an entry sets itself win.

    A PlacedObject counts only the fields its caller set, so a model's own
    defaults (layer 100, no color) never override `defaults`. Anything that is
    neither a dict nor a PlacedObject passes through for _batch_params to refuse.
    """
    for key in _PER_ENTRY_FIELDS:
        if key in defaults:
            raise ValidationError(f"defaults may not set {key}: give asset, x and y on each entry")
    for key in defaults:
        if key not in PlacedObject.model_fields:
            fields = ", ".join(f for f in PlacedObject.model_fields if f not in _PER_ENTRY_FIELDS)
            raise ValidationError(f"defaults has no field {key!r}; it may set {fields}")
    if not defaults:
        return entries
    merged: list = []
    for entry in entries:
        if isinstance(entry, PlacedObject):
            entry = entry.model_dump(exclude_unset=True)
        merged.append({**defaults, **entry} if isinstance(entry, dict) else entry)
    return merged


def _batch_file(file: str) -> tuple[list, dict]:
    """A place_objects batch file's entries and its defaults ({} when it has none),
    or a ValidationError saying why not."""
    path = Path(file)
    if not path.is_absolute():
        raise ValidationError("file must be an absolute path to a .json file" + _wsl_hint(file))
    if path.suffix.lower() != ".json":
        raise ValidationError("file must be a .json file of place_objects entries")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ValidationError(f"cannot read {file}: {exc.strerror or exc}") from exc
    if size > FILE_BATCH_BYTES:
        raise ValidationError(f"{file} is {size} bytes; batch files are capped at 4 MB")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"{file} is not readable JSON: {exc}") from exc
    file_defaults: object = {}
    if isinstance(data, dict):
        file_defaults = data.get("defaults", {})
        data = data.get("objects")
    if not isinstance(data, list):
        raise ValidationError(f'{file} must hold a list of entries, or {{"objects": [...]}}')
    if not isinstance(file_defaults, dict):
        raise ValidationError(f"{file}: defaults must be an object of entry fields")
    return data, file_defaults


def _batch_params(entry: object, where: str) -> dict:
    """One place_objects entry, validated and turned into bridge params."""
    # An MCP caller's entries arrive validated; a Python caller's and a file's
    # are plain dicts, and all of them have to behave the same way.
    if isinstance(entry, PlacedObject):
        item = entry
    else:
        try:
            item = PlacedObject.model_validate(entry)
        except PydanticValidationError as invalid:
            raise ValidationError(f"{where}: {invalid.errors()[0]['msg']}") from invalid
    if not item.asset:
        raise ValidationError(f"{where} needs an asset path from list_assets")
    require_positive(item.scale, f"{where}.scale")
    require_choice(item.sorting, [0, 1], f"{where}.sorting")
    require_choice(item.layer, OBJECT_LAYERS, f"{where}.layer")
    require_finite(item.x, f"{where}.x")
    require_finite(item.y, f"{where}.y")
    require_finite(item.rotation, f"{where}.rotation")
    require_hex_color(item.color, f"{where}.color")
    require_hex_color(item.modulate, f"{where}.modulate")
    if item.modulate:
        raise ValidationError(
            f"{where}.modulate is unavailable because Dungeondraft does not preserve it "
            "when saving and reopening. No changes were made."
        )
    params: dict = {
        "asset": item.asset,
        "scale": item.scale,
        "rotation": item.rotation,
        "sorting": item.sorting,
        "layer": item.layer,
    }
    if item.x is not None:
        params["x"] = item.x
    if item.y is not None:
        params["y"] = item.y
    if item.color:
        params["color"] = item.color
    if item.block_light is not None:
        params["block_light"] = item.block_light
    if item.light is not None:
        params["light"] = _light_params(item.light, f"{where}.light")
    return params


ARRANGE_MODES = ["along_wall", "around", "on_surface"]
ARRANGE_SHAPES = ["auto", "round", "rect"]
MAX_ARRANGE_ASSETS = 8
# The inset an on_surface item keeps from its surface's drawn edge, and the
# clearance along_wall keeps from corners and doors.
SURFACE_MARGIN = 12.0
WALL_MARGIN = 32.0


def _arrange_art(assets: list[str], scale: float) -> list[layout.Art]:
    """Each asset's drawn area, from list_assets. Never its canvas."""
    answer = bridge.request(
        "list_assets", category="Objects", only=list(dict.fromkeys(assets)), limit=len(assets)
    )
    by_path = _sizes_by_path(answer)
    arts = []
    for asset in assets:
        size, drawn = by_path.get(asset, (None, None))
        if not size or not drawn:
            raise ValidationError(
                f"no drawn area for {asset}: it is not one of this map's Objects, or the "
                "bridge predates list_assets sizes. arrange_objects fits drawn art, never "
                "the canvas. No changes were made."
            )
        try:
            arts.append(layout.art_from(asset, size, drawn, scale))
        except layout.LayoutError as refused:
            # A ValueError, not a ToolError: outside a handler it reached the
            # model as "a bug in the companion".
            raise ValidationError(f"{refused}. No changes were made.") from refused
    return arts


def _wall_half_thickness(wall: dict) -> float:
    size = wall.get("texture_size")
    if size and len(size) >= 2 and float(size[1]) > 0:
        return float(size[1]) / 2.0
    return layout.DEFAULT_WALL_HALF_THICKNESS


def _arrange_target(target_id: int | None, mode: str) -> tuple[dict, Box]:
    if target_id is None:
        raise ValidationError(f"mode {mode!r} needs target_id, the table or surface's id")
    element = bridge.request("get_element", id=target_id)
    if element.get("kind") != "object":
        raise ValidationError(f"element {target_id} is a {element.get('kind')}, not an object")
    box = opaque_box_for(element)
    if box is None:
        raise ValidationError(
            f"object {target_id} reported no drawn area (opaque_rect), and arrange_objects "
            "never fits to the canvas. No changes were made."
        )
    return element, box


@tool()
@one_map
def arrange_objects(
    mode: Annotated[
        str,
        Field(
            description=(
                "'along_wall' (a row against a wall), 'around' (seats around a "
                "table) or 'on_surface' (items on a table or shelf)."
            )
        ),
    ],
    assets: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=MAX_ARRANGE_ASSETS,
            description=(
                f"1 to {MAX_ARRANGE_ASSETS} Objects asset paths from list_assets, "
                "used in turn and repeated up to count."
            ),
        ),
    ],
    count: Annotated[
        int | None,
        Field(
            ge=1,
            le=layout.MAX_ARRANGED,
            description=(
                f"How many objects to place, 1 to {layout.MAX_ARRANGED}. Omitted: "
                "along_wall fills the stretch, around uses 4, on_surface 3."
            ),
        ),
    ] = None,
    along: Annotated[
        list[list[float]] | None,
        Field(
            min_length=2,
            max_length=2,
            description=(
                "along_wall: the stretch of wall to line, [[x0, y0], [x1, y1]] in woxels."
            ),
        ),
    ] = None,
    wall_id: Annotated[
        int | None,
        Field(
            description=(
                "along_wall: id of the wall to use, when more than one lies close to `along`."
            )
        ),
    ] = None,
    toward: Annotated[
        list[float] | None,
        Field(
            min_length=2,
            max_length=2,
            description=(
                "along_wall: an [x, y] point on the room side; needed when the wall is not a loop."
            ),
        ),
    ] = None,
    target_id: Annotated[
        int | None, Field(description="around / on_surface: id of the table or surface object.")
    ] = None,
    facing: Annotated[
        str,
        Field(
            description=(
                "Where each asset's front points at rotation 0: 'down' (default, "
                "how Dungeondraft draws furniture), 'up', 'left' or 'right'."
            )
        ),
    ] = "down",
    shape: Annotated[
        str,
        Field(
            description=(
                "around: 'auto' (default; round if the table's name says round), 'round' or 'rect'."
            )
        ),
    ] = "auto",
    gap: Annotated[
        float | None,
        Field(
            ge=0,
            le=2048,
            description=(
                "along_wall: fixed spacing between objects in woxels, 0 to 2048; "
                "omitted, spare room is shared evenly."
            ),
        ),
    ] = None,
    margin: Annotated[
        float | None,
        Field(
            ge=0,
            le=1024,
            description=(
                "Clear space in woxels, 0 to 1024: from corners and portals "
                "(along_wall, default 32) or from the surface edge (on_surface, "
                "default 12)."
            ),
        ),
    ] = None,
    clearance: Annotated[
        float,
        Field(
            ge=-256,
            le=1024,
            description=(
                "around: gap in woxels from the table's drawn edge, -256 to 1024; "
                "negative tucks under (default -16)."
            ),
        ),
    ] = -16.0,
    scale: Annotated[
        float,
        Field(
            gt=0,
            le=10,
            description=(
                "Size multiplier for each placed asset, greater than 0 and at most "
                "10 (default 1.0)."
            ),
        ),
    ] = 1.0,
    layer: Annotated[
        int | None,
        Field(
            description=(
                "Layer VALUE (multiple of 100, -500 to 900); omitted, on_surface "
                "goes one layer above the surface."
            )
        ),
    ] = None,
    color: Annotated[
        str,
        Field(
            description=(
                "'#rrggbb' hex colour baked at placement for colourable assets; "
                "empty places them uncoloured."
            )
        ),
    ] = "",
    jitter: Annotated[
        bool,
        Field(
            description=(
                "around: add a few degrees and woxels of variation so the seating "
                "does not read as a grid (default true)."
            )
        ),
    ] = True,
    seed: Annotated[
        int | None,
        Field(
            description=(
                "Fixes the random variation so a run is reproducible; the reply "
                "reports the seed used."
            )
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        Field(
            description=("Plan only: return the layout without placing anything (default false).")
        ),
    ] = False,
) -> dict:
    """Lay furniture out against a wall, around a table, or on a surface, in ONE undo step.

    Fitted to each asset's DRAWN area (list_assets `drawn`, the target's
    opaque bounds), never its canvas, so a shelf sits flush to its wall.
    `assets` are used in turn, repeated to `count`.

    mode='along_wall': backs a row against a wall, fronts into the room.
      along: [[x0, y0], [x1, y1]], the stretch of wall to line. The nearest
      parallel wall within 96 woxels is used and reported; `warnings` names
      any other wall that close (a double wall where two build_room rooms
      meet: pass wall_id). Corners and portals are kept `margin` (32) clear.
      toward: a point on the room side; needed when the wall is not a loop.
      count omitted fills the stretch. gap: fixed spacing, centred; omitted,
      spare room is shared evenly.
    mode='around': seats `count` (4) assets around target_id, each facing it.
      shape 'auto' is round when the table's name says round, else rect
      (seats per side by length). clearance: gap from the table's drawn edge,
      negative tucks under (-16). jitter adds a few degrees and woxels so the
      table does not read as a grid.
    mode='on_surface': sets `count` (3) items inside target_id's drawn area,
      `margin` (12) from its edge, turned a little, not overlapping. Layer
      defaults to one above the surface: 1100 over a 900 surface only with the
      Unofficial Patch, else refused.

    Pack art may face differently from Dungeondraft's own furniture, so look,
    and pass the `facing` it has. The reply says which was used.

    dry_run: plan only, place nothing. Returns `objects` (with ids when
    placed), `skipped` for items with no room, and `seed`. One undo() reverses
    it; color is baked at placement, as in place_object.
    """
    require_choice(mode, ARRANGE_MODES, "mode")
    require_choice(facing, list(layout.FACINGS), "facing")
    require_choice(shape, ARRANGE_SHAPES, "shape")
    require_hex_color(color, "color")
    if layer is not None:
        require_choice(layer, OBJECT_LAYERS, "layer")
    if not assets or len(assets) > MAX_ARRANGE_ASSETS:
        raise ValidationError(f"assets must hold 1 to {MAX_ARRANGE_ASSETS} paths")
    if count is not None and not 1 <= count <= layout.MAX_ARRANGED:
        raise ValidationError(f"count must be 1 to {layout.MAX_ARRANGED}")
    require_positive(scale, "scale")
    if seed is None:
        seed = random.randrange(2**31)
    rng = random.Random(seed)
    arts = _arrange_art(assets, scale)
    result: dict[str, Any] = {"mode": mode, "facing": facing}
    if mode != "along_wall":
        result["seed"] = seed
    warnings: list[str] = []
    try:
        if mode == "along_wall":
            if not along or len(along) != 2:
                raise ValidationError("mode 'along_wall' needs along: [[x0, y0], [x1, y1]]")
            for index, point in enumerate([*along, *([toward] if toward else [])]):
                if len(point) != 2:
                    raise ValidationError("along and toward take [x, y] points")
                require_finite(point[0], f"point {index} x")
                require_finite(point[1], f"point {index} y")
            walls, wall_cover = _read_all("walls", include_points=True)
            portals, portal_cover = _read_all("portals")
            warnings.extend(
                f"{e['kind'] or 'element'} {e['id']} left out: {e['reason']}"
                for e in _unreadable_in([wall_cover, portal_cover])
            )
            choice = layout.choose_wall(walls, along, wall_id)
            wall = next(w for w in walls if int(w.get("id", -1)) == choice.segment.wall_id)
            half = _wall_half_thickness(wall)
            normal = layout.inward_normal(choice.segment, wall, toward, half + 64.0)
            intervals, kept_clear = layout.free_intervals(
                choice.segment,
                along,
                portals,
                half_thickness=half,
                margin=WALL_MARGIN if margin is None else margin,
            )
            entries, skipped = layout.plan_along_wall(
                arts,
                choice.segment,
                normal,
                intervals,
                count=count,
                facing=facing,
                half_thickness=half,
                gap=gap,
            )
            result["wall"] = {
                "id": choice.segment.wall_id,
                "segment": choice.index,
                "points": [
                    [choice.segment.x0, choice.segment.y0],
                    [choice.segment.x1, choice.segment.y1],
                ],
                "half_thickness": half,
                "portals_kept_clear": kept_clear,
            }
            if choice.others:
                warnings.append(
                    f"walls {list(choice.others)} also run along this line, a double wall: "
                    f"wall {choice.segment.wall_id} was used. A door cuts only one of them; "
                    "pass wall_id to choose."
                )
            if not intervals:
                warnings.append("no free stretch of this wall once corners and doors are cleared")
            item_layer = 100 if layer is None else layer
        else:
            target, box = _arrange_target(target_id, mode)
            if mode == "around":
                used = (
                    layout.table_shape(str(target.get("asset", ""))) if shape == "auto" else shape
                )
                entries, skipped = layout.plan_around(
                    box,
                    arts,
                    count or 4,
                    shape=used,
                    facing=facing,
                    clearance=clearance,
                    jitter=jitter,
                    rng=rng,
                )
                result["shape"] = used
                item_layer = 100 if layer is None else layer
            else:
                patch = bridge.request("get_status").get("unofficial_patch") or {}
                item_layer = layout.dressing_layer(
                    int(target.get("layer", 100) or 0), layer, bool(patch.get("loaded"))
                )
                entries, skipped = layout.plan_on_surface(
                    box,
                    arts,
                    count or 3,
                    margin=SURFACE_MARGIN if margin is None else margin,
                    rng=rng,
                )
            result["target"] = {"id": target_id, "asset": target.get("asset")}
    except layout.LayoutError as refused:
        raise ValidationError(f"{refused}. No changes were made.") from refused
    warnings.extend(layout.orientation_notes(arts, facing, mode))
    for entry in entries:
        entry["layer"] = item_layer
        if color:
            entry["color"] = color
    result["layer"] = item_layer
    result["skipped"] = skipped
    if warnings:
        result["warnings"] = warnings
    if not entries:
        result["objects"] = []
        result["placed"] = 0
        return result
    items = [_batch_params(entry, f"objects[{index}]") for index, entry in enumerate(entries)]
    if dry_run:
        result["dry_run"] = True
        result["objects"] = items
        return result
    placed = bridge.request("place_objects", objects=items)
    for item, answer in zip(items, placed.get("objects", []), strict=False):
        item["id"] = answer.get("id")
    result["objects"] = items
    result["ids"] = placed.get("ids", [item.get("id") for item in items])
    result["placed"] = len(items)
    for key in ("note", "colorable_without_color", "save_warning"):
        if key in placed:
            result[key] = placed[key]
    return result


@tool()
def draw_wall(
    points: Annotated[
        list[list[float]],
        Field(description="Wall path [[x, y], ...] in woxels, at least 2 points."),
    ],
    asset: Annotated[
        str,
        Field(
            description=(
                "A Walls asset path from list_assets(category='Walls'); omit for the default wall."
            )
        ),
    ] = "",
    loop: Annotated[
        bool, Field(description="Close the path into a loop, e.g. a room (default false).")
    ] = False,
    shadow: Annotated[bool, Field(description="Draw the wall's shadow (default true).")] = True,
    type: Annotated[int, Field(description="Wall type: 0 auto (default), 1 manual, 2 cave.")] = 0,
    joint: Annotated[
        int, Field(description="Corner joint: 0 sharp, 1 bevel (default), 2 round.")
    ] = 1,
    color: Annotated[
        str, Field(description="'#rrggbb' hex colour tint for the wall; empty keeps the default.")
    ] = "",
    snap: Annotated[
        str,
        Field(
            description=(
                "'none' places exactly as given; 'grid' snaps to the grid; 'auto' "
                "follows the user's Custom Snap grid. Omit to use their Placements "
                "setting. See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Draw a wall through a list of [x, y] woxel points. Returns the new element id.

    Adds one wall element to the current level; it is undoable (one undo step)
    and the id works with move_element, delete_element and add_portal's
    wall-mounting. Only walls drawn this way carry line of sight into a VTT
    export (a wall-textured path does not). To draw walls and a matching floor
    for a room in one call use build_room, which also shares edges with
    neighbouring rooms; to join two open walls use merge_walls; to move its
    points and keep its doors use reshape_wall. Manual walls
    (type=1) can be merged, automatic ones (the default) cannot.
    """
    require_points(points, minimum=2)
    require_choice(type, [0, 1, 2], "type")
    require_choice(joint, [0, 1, 2], "joint")
    require_hex_color(color, "color")
    grid, snap_info = _snap_grid(snap, snapping.VANILLA_TILE)
    result = bridge.request(
        "draw_wall",
        points=_snap_points(grid, points),
        asset=asset,
        loop=loop,
        shadow=shadow,
        type=type,
        joint=joint,
        color=color,
    )
    return _with_snap(result, snap_info)


@tool()
def merge_walls(
    ids: Annotated[
        list[int],
        Field(
            description=(
                "Exactly two distinct wall ids (from draw_wall or list_elements); "
                "the first survives and absorbs the second."
            )
        ),
    ],
) -> dict:
    """Join two matching open walls sharing one endpoint, in ONE undo step.

    The first ID survives; the second is removed. Mounted doors/windows retain
    their IDs, appearance and positions. Returns id, removed_ids, portal_ids,
    point_count. Supports automatic/manual wall runs and corners. Both walls
    must be on the current level with matching styles. Rejects loops, cave walls,
    T-junctions, overlaps and self-intersections before changing the map.
    Each input wall may contain up to 512 points. Undo restores both original
    walls and portal attachments; switch to their level before undo/redo.
    """
    if len(ids) != 2 or len(set(ids)) != 2:
        raise ValidationError("ids must contain exactly two distinct wall IDs")
    if any(isinstance(ident, bool) or not isinstance(ident, int) or ident < 0 for ident in ids):
        raise ValidationError("wall IDs must be nonnegative integers")
    return bridge.request("merge_walls", ids=list(ids))


# The bridge's MAX_WALL_POINTS: the most points merge_walls and reshape_wall take.
MAX_WALL_POINTS = 512


@tool()
def reshape_wall(
    id: Annotated[int, Field(description="The wall's id (from draw_wall or list_elements).")],
    points: Annotated[
        list[list[float]],
        Field(
            description=(
                "The wall's new [[x, y], ...] in woxels, 2 to 512 points (3 for a looped "
                "wall). A wall with doors or windows keeps its point count."
            ),
            min_length=2,
            max_length=MAX_WALL_POINTS,
        ),
    ],
    snap: Annotated[
        str,
        Field(
            description=(
                "'none' places exactly as given; 'grid' snaps to the grid; 'auto' "
                "follows the user's Custom Snap grid. Omit to use their Placements "
                "setting. See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Move a wall's points and keep its mounted doors and windows, in ONE undo step.

    Each door stays on its own segment at the same fraction along it and turns
    with that segment; ids, assets and open state are kept. Use it to drag a
    corner, straighten a run or stretch a room. Moving the whole wall is
    move_element; deleting and redrawing would lose its doors. Refused, with
    nothing changed, for cave walls, a changed point count on a wall with
    doors, a run that crosses itself, or a segment too short for its door.
    Returns id, point_count, loop and each portal's id and new position.
    """
    require_points(points, minimum=2)
    if len(points) > MAX_WALL_POINTS:
        raise ValidationError(f"points: a wall takes at most {MAX_WALL_POINTS} points")
    grid, snap_info = _snap_grid(snap, snapping.VANILLA_TILE)
    result = bridge.request("reshape_wall", id=id, points=_snap_points(grid, points))
    return _with_snap(result, snap_info)


@tool()
def draw_path(
    points: Annotated[
        list[list[float]], Field(description="Path [[x, y], ...] in woxels, at least 2 points.")
    ],
    asset: Annotated[
        str, Field(description="A Paths asset path from list_assets(category='Paths').")
    ],
    layer: Annotated[
        int, Field(description="Layer VALUE, a multiple of 100 from -500 to 900 (default 0).")
    ] = 0,
    sorting: Annotated[
        int, Field(description="0 draws over, 1 under, other objects on the same layer.")
    ] = 0,
    smoothness: Annotated[
        float | None, Field(description="Curve smoothing; omit for the default.")
    ] = None,
    width: Annotated[
        float | None,
        Field(
            description=("Width multiplier, greater than 0; omit for the asset's default width.")
        ),
    ] = None,
    fade_in: Annotated[
        bool,
        Field(
            description=(
                "Fade the path's opacity in at its start, so a trail disappears into undergrowth."
            )
        ),
    ] = False,
    fade_out: Annotated[bool, Field(description="Fade the path's opacity out at its end.")] = False,
    grow: Annotated[bool, Field(description="Taper the path's width up from its start.")] = False,
    shrink: Annotated[
        bool, Field(description="Taper the path's width down toward its end.")
    ] = False,
    snap: Annotated[
        str,
        Field(
            description=(
                "'none' places exactly as given; 'grid' snaps to the grid; 'auto' "
                "follows the user's Custom Snap grid. Omit to use their Placements "
                "setting. See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Draw a path/road/river through a list of [x, y] woxel points. Returns the new element id.

    A wall-textured path looks like a wall but carries no line of sight into a
    VTT export. Where vision matters, run a real draw_wall along it too.

    End treatments, which are what make a path read as part of the world rather
    than a strip laid on top of it:

    fade_in / fade_out: the path's opacity fades at its start / end. Use where a
      trail should disappear into undergrowth or run off the map edge, instead
      of stopping at a hard rectangular cut.
    grow / shrink: the path's WIDTH tapers at its start / end. A stream that
      narrows upstream, a track that widens as it approaches a gate.

    Set these per path, here: changing the PathTool's own options beforehand
    does not affect what this draws.
    """
    require_finite(smoothness, "smoothness")
    if width is not None:
        require_positive(width, "width")
    require_points(points, minimum=2)
    require_choice(sorting, [0, 1], "sorting")
    grid, snap_info = _snap_grid(snap)
    params = {
        "points": _snap_points(grid, points),
        "asset": asset,
        "layer": layer,
        "sorting": sorting,
        "fade_in": fade_in,
        "fade_out": fade_out,
        "grow": grow,
        "shrink": shrink,
    }
    if smoothness is not None:
        params["smoothness"] = smoothness
    if width is not None:
        params["width"] = width
    return _with_snap(bridge.request("draw_path", **params), snap_info)


EDITOR_RANGE_PER_SCALE = 2.0


def _light_in_editor_units(element: Any) -> Any:
    """Report a light's range as the editor shows it, not as texture_scale."""
    if isinstance(element, dict) and element.get("kind") == "light":
        reach = element.get("range")
        if isinstance(reach, int | float) and not isinstance(reach, bool):
            element["range"] = round(reach * EDITOR_RANGE_PER_SCALE, 4)
    return element


@tool()
def add_light(
    x: Annotated[
        float | None,
        Field(
            description=("X position in woxels (256 per tile); omit x and y for the map center.")
        ),
    ] = None,
    y: Annotated[
        float | None,
        Field(
            description=(
                "Y position in woxels (256 per tile, y grows down); omit x and y "
                "for the map center."
            )
        ),
    ] = None,
    color: Annotated[
        str, Field(description="'#rrggbb' hex colour; empty uses the default warm light.")
    ] = "",
    energy: Annotated[float, Field(description="Brightness (default 1.0).")] = 1.0,
    range: Annotated[
        float,
        Field(
            description=(
                "Reach of the light in the units Dungeondraft's Light tool shows (default 2.0)."
            )
        ),
    ] = 2.0,
    shadows: Annotated[
        bool, Field(description="Whether the light casts shadows (default true).")
    ] = True,
    asset: Annotated[
        str,
        Field(
            description=(
                "Optional Lights gradient or cookie texture path from "
                "list_assets(category='Lights')."
            )
        ),
    ] = "",
    snap: Annotated[
        str,
        Field(
            description=(
                "'none' places exactly as given; 'grid' snaps to the grid; 'auto' "
                "follows the user's Custom Snap grid. Omit to use their Placements "
                "setting. See get_snap_settings."
            )
        ),
    ] = "",
    lights: Annotated[
        list[PlacedLight] | None,
        Field(
            max_length=BATCH_LIMIT,
            description=(
                f"Up to {BATCH_LIMIT} entries, each with x, y, color, energy, range, "
                "shadows and asset, added as one all-or-nothing undo step; the "
                "other arguments are then ignored."
            ),
        ),
    ] = None,
) -> dict:
    """Add a light at a woxel position. Returns the new element id.

    `range` is the Range Dungeondraft's own Light tool shows, which its saved
    map and a VTT export record too; get_element and list_elements report it in
    the same units.

    With `lights` the call returns `ids`. A light for an object:
    place_object(light=...). modify_object changes a placed light's color,
    energy, range and shadows.
    """
    if lights is not None:
        if not lights:
            raise ValidationError("lights must not be empty")
        if len(lights) > BATCH_LIMIT:
            raise ValidationError(f"{len(lights)} lights is past the {BATCH_LIMIT} one call adds")
        grid, snap_info = _snap_grid(snap, snapping.VANILLA_TILE)
        entries = []
        for index, entry in enumerate(lights):
            item = _light_params(entry, f"lights[{index}]", PlacedLight)
            if "x" in item and "y" in item:
                item["x"], item["y"] = _snap_xy(grid, item["x"], item["y"])
            entries.append(item)
        return _with_snap(bridge.request("add_light", lights=entries), snap_info)
    require_hex_color(color, "color")
    require_finite(x, "x")
    require_finite(y, "y")
    require_finite(energy, "energy")
    require_finite(range, "range")
    grid, snap_info = _snap_grid(snap, snapping.VANILLA_TILE)
    x, y = _snap_xy(grid, x, y)
    params = {
        "color": color,
        "energy": energy,
        "range": range / EDITOR_RANGE_PER_SCALE,
        "shadows": shadows,
        "asset": asset,
    }
    if x is not None:
        params["x"] = x
    if y is not None:
        params["y"] = y
    return _with_snap(bridge.request("add_light", **params), snap_info)


@tool()
def add_portal(
    asset: Annotated[
        str, Field(description="A Portals asset path from list_assets(category='Portals').")
    ],
    x: Annotated[
        float | None,
        Field(
            description=("X position in woxels (256 per tile); omit x and y for the map center.")
        ),
    ] = None,
    y: Annotated[
        float | None,
        Field(
            description=(
                "Y position in woxels (256 per tile, y grows down); omit x and y "
                "for the map center."
            )
        ),
    ] = None,
    closed: Annotated[
        bool | None,
        Field(
            description=(
                "Whether it blocks sight in a VTT export: true is an openable door,"
                " false a window. Omit to infer it from the asset (doors true, "
                "windows false)."
            )
        ),
    ] = None,
    radius: Annotated[
        float,
        Field(
            description=(
                "Half-width in woxels (default 64): about 128 for a one-tile door, "
                "256 for two tiles."
            )
        ),
    ] = 64.0,
    mount: Annotated[
        str,
        Field(
            description=(
                "'wall' (default) mounts on the nearest wall and cuts a gap in it; "
                "'free' places a freestanding portal."
            )
        ),
    ] = "wall",
    snap_max: Annotated[
        float,
        Field(
            description=(
                "Furthest a wall may be, in woxels (default 256), and still capture the portal."
            )
        ),
    ] = 256.0,
    flip: Annotated[
        bool, Field(description="Reverse the portal's facing (default false).")
    ] = False,
    fallback_free: Annotated[
        bool,
        Field(
            description=(
                "With mount='wall' and no wall within snap_max, place a "
                "freestanding portal instead of erroring (default true)."
            )
        ),
    ] = True,
    rotation: Annotated[
        float,
        Field(
            description=(
                "Rotation in degrees for a freestanding portal; ignored when it mounts on a wall."
            )
        ),
    ] = 0.0,
    snap: Annotated[
        str,
        Field(
            description=(
                "Grid snap for x and y before mounting (not snap_max). 'none' "
                "places exactly as given; 'grid' snaps to the grid; 'auto' follows "
                "the user's Custom Snap grid. Omit to use their Placements setting."
                " See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Add a door or window portal at a woxel position. Returns the new element id.

    By default the portal MOUNTS on the nearest wall within `snap_max` and the
    wall cuts a gap around it, as placing a door by hand does. A mounted portal
    reports kind 'wall_portal', its `wall_id` and `snap_distance`; with no wall
    in reach it falls back to a freestanding portal (kind 'portal') unless
    fallback_free is false, in which case it errors. It adds one element to the
    current level and is undoable as a create. Prefer this over place_object
    for doors and windows: only portals reach a VTT export.

    `closed` is Dungeondraft's "block light", and the ONLY thing a VTT export
    says about a portal: true imports as an openable door that blocks sight,
    false as a window that cannot be opened and that sight passes. Omit it:
    doors get true, windows and empty frames false (the reply's `closed_from`
    says so). Reversing it makes a VTT's doors act as windows;
    validate_floorplan reports such portals.
    """
    require_finite(x, "x")
    require_finite(y, "y")
    require_positive(radius, "radius")
    require_positive(snap_max, "snap_max")
    require_finite(rotation, "rotation")
    require_choice(mount, ["wall", "free"], "mount")
    chosen = closed if closed is not None else vtt_closed(asset)
    grid, snap_info = _snap_grid(snap)
    x, y = _snap_xy(grid, x, y)
    params = {
        "asset": asset,
        "closed": chosen,
        "radius": radius,
        "mount": mount,
        "snap_max": snap_max,
        "flip": flip,
        "fallback_free": fallback_free,
        "rotation": rotation,
    }
    if x is not None:
        params["x"] = x
    if y is not None:
        params["y"] = y
    result = _with_snap(bridge.request("add_portal", **params), snap_info)
    if isinstance(result, dict):
        result["closed"] = chosen
        if closed is None:
            result["closed_from"] = f"asset ({portal_role(asset)})"
    frame_note = _frame_only_portal_note(asset)
    if frame_note and isinstance(result, dict):
        result["warning"] = frame_note
    return result


_FRAME_ONLY_PORTAL = re.compile(r"(?i)/window_frames/|[/_]door_frame")


def _frame_only_portal_note(asset: str) -> str:
    if not _FRAME_ONLY_PORTAL.search(asset):
        return ""
    return (
        "this is a frame-only portal asset: on its own it renders as a near-empty "
        "gap in the wall. Pair it with the matching leaf (a Window_Sill_* glass "
        "pane, or a door) placed at the same spot, or pick a complete window or door."
    )


@tool()
def add_roof(
    points: Annotated[
        list[list[float]],
        Field(
            description=(
                "The roof's RIDGE line [[x, y], ...] in woxels, at least 2 points; "
                "not a footprint to trace."
            )
        ),
    ],
    asset: Annotated[
        str, Field(description="A Roofs asset path from list_assets(category='Roofs').")
    ],
    width: Annotated[
        float,
        Field(
            description=(
                "Woxels the roof slopes down on each side of the ridge (default "
                "256); the footprint is the ridge's box grown by this."
            )
        ),
    ] = 256.0,
    type: Annotated[int, Field(description="Roof shape: 0 gable (default), 1 hip, 2 dormer.")] = 0,
    sorting: Annotated[
        int, Field(description="0 draws over, 1 under, other objects on the same layer.")
    ] = 0,
    sunlight: Annotated[
        bool | None,
        Field(
            description=(
                "Shade the roof's faces from a sun direction so it reads as a solid"
                " volume; omit to leave the tool's setting."
            )
        ),
    ] = None,
    sun_angle: Annotated[
        float,
        Field(
            description=(
                "Degrees the light comes FROM (default 315); use one angle for every roof on a map."
            )
        ),
    ] = 315.0,
    sun_contrast: Annotated[
        float,
        Field(
            description=("How stark the shading is: 0 is flat, higher is starker (default 0.25).")
        ),
    ] = 0.25,
) -> dict:
    """Add a roof from its RIDGE LINE. Returns the new element id.

    Set `sunlight` on any exterior building: it makes a roof read as a solid
    volume rather than a flat patch of tiles. Use ONE sun_angle for every roof
    on a map: two buildings lit from different directions read as a mistake
    immediately.

    IMPORTANT: `points` is the roof's ridge (the peak line), NOT a footprint to
    trace. DD builds a complete, self-closing roof that slopes down `width`
    woxels perpendicular to each side of the ridge, with hips/gables off the
    ridge ends. The footprint covered = the ridge's bounding box expanded by
    `width` on every side.

    To roof a building W x H: put the ridge along the LONG axis, centered, and
    set width = half the SHORT dimension so the eaves reach the side walls. The
    ridge should be shorter than the long wall by ~width at each end (so the end
    hips land on the short walls). Two points that are close together give a
    near-pyramid (a square hip roof).

    Roofs render above everything (z 800). Undoable as a create.
    """
    require_positive(width, "width")
    require_finite(sun_angle, "sun_angle")
    require_finite(sun_contrast, "sun_contrast")
    require_points(points, minimum=2)
    require_choice(type, [0, 1, 2], "type")
    require_choice(sorting, [0, 1], "sorting")
    return bridge.request(
        "add_roof",
        points=points,
        asset=asset,
        width=width,
        type=type,
        sorting=sorting,
        **(
            {"sunlight": sunlight, "sun_angle": sun_angle, "sun_contrast": sun_contrast}
            if sunlight is not None
            else {}
        ),
    )


@tool()
def place_pattern(
    asset: Annotated[
        str,
        Field(
            description=("A pattern asset path from list_assets, in the bank named by category.")
        ),
    ],
    rect: Annotated[
        list[float] | None,
        Field(
            description=(
                "[x, y, w, h] axis-aligned rectangle in woxels. Give rect or points, not both."
            )
        ),
    ] = None,
    points: Annotated[
        list[list[float]] | None,
        Field(
            description=(
                "Polygon outline [[x, y], ...] in woxels, at least 3 points. Give "
                "rect or points, not both."
            )
        ),
    ] = None,
    category: Annotated[
        str,
        Field(
            description=(
                "Asset bank: 'Patterns' (default), 'Patterns Colorable', "
                "'Materials', 'Simple Tiles' or 'Smart Tiles'."
            )
        ),
    ] = "Patterns",
    color: Annotated[
        str,
        Field(
            description=(
                "'#rrggbb' hex colour tint; omit and a greyscale or red-mask "
                "texture gets a neutral brown while one with its own colours stays "
                "untinted."
            )
        ),
    ] = "",
    rotation: Annotated[float | None, Field(description="Pattern rotation in degrees.")] = None,
    z: Annotated[
        int,
        Field(
            description=(
                "Layer VALUE, a multiple of 100 from -500 to 900 (default -100, below objects)."
            )
        ),
    ] = -100,
) -> dict:
    """Place a tiled floor/pattern shape (the Building Tool's "Floor" / Pattern Shape).

    Draws an actual tiled floor (wood planks, tile, brick, ...) that renders
    BELOW objects, distinct from terrain. Provide ONE of:
      rect: [x, y, w, h] axis-aligned rectangle, or
      points: [[x,y], ...] a polygon (>= 3 points), all in woxels.
    Untinted, a greyscale texture or one drawn as a red colour mask
    (tileset_diamond, _ornate, _wood_damaged) gets a neutral brown, while one
    with its own colours (marble, painted tile) is left as is; the reply's
    texture_greyscale and texture_red_mask say which. Arbitrary z offsets cannot
    survive saving.
    """
    if points is not None:
        require_points(points, minimum=3)
    if rect is not None:
        require_rect(rect)
    require_one_of(rect=rect, points=points)
    require_choice(z, list(range(-500, 901, 100)), "z")
    require_hex_color(color, "color")
    reject_smart_tiles(category)
    params: dict = {"asset": asset, "category": category, "z": z}
    if rect is not None:
        params["rect"] = rect
    if points is not None:
        params["points"] = points
    if color:
        params["color"] = color
    if rotation is not None:
        params["rotation"] = rotation
    return bridge.request("place_pattern", **params)


@tool()
@one_map
def build_room(
    rect: Annotated[
        list[float] | None,
        Field(
            description=(
                "[x, y, w, h] axis-aligned rectangle in woxels. Give rect or points, not both."
            )
        ),
    ] = None,
    points: Annotated[
        list[list[float]] | None,
        Field(
            description=(
                "Polygon [[x, y], ...] in woxels, at least 3 points: the wall "
                "centerline. Give rect or points, not both."
            )
        ),
    ] = None,
    wall_asset: Annotated[
        str, Field(description="A Walls asset path; omit for the default wall.")
    ] = "",
    floor: Annotated[
        str,
        Field(
            description=(
                "'pattern' (default; a tiled floor), 'terrain' (paints terrain into"
                " floor_slot) or 'none' (walls only)."
            )
        ),
    ] = "pattern",
    floor_asset: Annotated[
        str,
        Field(
            description=(
                "Floor texture: a pattern asset (see floor_category), or the "
                "Terrain asset to assign to floor_slot."
            )
        ),
    ] = "",
    floor_category: Annotated[
        str,
        Field(
            description=(
                "Pattern bank for floor='pattern' (default 'Simple Tiles'), e.g. "
                "'Smart Tiles', 'Materials'."
            )
        ),
    ] = "Simple Tiles",
    floor_color: Annotated[
        str,
        Field(
            description=(
                "'#rrggbb' hex colour tint for a pattern floor; omitted, greyscale "
                "or red-mask textures get a neutral brown."
            )
        ),
    ] = "",
    floor_slot: Annotated[
        int, Field(description="Terrain slot painted when floor='terrain' (default 1).")
    ] = 1,
    wall_type: Annotated[
        int, Field(description="Wall type: 0 auto (default), 1 manual, 2 cave.")
    ] = 0,
    wall_joint: Annotated[
        int, Field(description="Corner joint: 0 sharp, 1 bevel (default), 2 round.")
    ] = 1,
    snap: Annotated[
        str,
        Field(
            description=(
                "'none' places exactly as given; 'grid' snaps to the grid; 'auto' "
                "follows the user's Custom Snap grid. Omit to use their Placements "
                "setting. See get_snap_settings. A rect gets all four corners on "
                "the grid."
            )
        ),
    ] = "",
    shared_walls: Annotated[
        str,
        Field(
            description=(
                "'split' (default) leaves out boundary an existing same-type wall "
                "already covers, so adjoining rooms share one wall and a door opens"
                " in a VTT export; 'keep' always draws the full loop."
            )
        ),
    ] = "split",
) -> dict:
    """Build a room in one call: a looped wall AND a matching floor on the SAME path.

    Because the wall and floor share the boundary, the floor meets the wall
    exactly (no gap) — like the UI's combined wall+floor trace. Provide ONE of:
      rect: [x, y, w, h] axis-aligned rectangle, or
      points: [[x,y], ...] a polygon (>= 3 points), all in woxels (the wall
      centerline; the wall covers the floor's outer edge).
    With snap, a rect gets all four corners on the grid (on hex, the far one
    may shift). Without floor_color, a greyscale or red colour mask pattern
    gets a neutral brown, as in place_pattern.

    shared_walls='split' (default) leaves out the parts of the boundary an
      existing wall on this level already covers, so two rooms side by side
      share ONE wall and a door placed on it opens in a VTT export. Only a
      wall of the same wall_type (and of wall_asset, when given) is shared.
      A boundary walled all round gets only its floor (refused with
      floor='none'). The shared wall belongs to the room built first:
      deleting it later leaves this room open on that side. 'keep' always
      draws the full loop.

    Returns { wall_id, floor_id?, points }, or, when walls were shared,
    { wall_ids, shared_edges, floor_id?, points } (wall_ids may be empty).
    On a map with more walls than one read covers, walls_considered and
    shared_walls_note say how many were checked for sharing.
    """
    if points is not None:
        require_points(points, minimum=3)
    if rect is not None:
        require_rect(rect)
    require_choice(shared_walls, ["split", "keep"], "shared_walls")
    require_choice(floor, ["pattern", "terrain", "none"], "floor")
    if floor == "pattern" and not floor_asset:
        raise ValidationError(
            "floor='pattern' needs a floor_asset — without one the walls are "
            "built and the floor is silently skipped. Pass one from "
            "list_assets(category=floor_category), or use floor='terrain'/'none'."
        )
    if floor == "pattern":
        reject_smart_tiles(floor_category, "floor_category")
    require_one_of(rect=rect, points=points)
    require_choice(wall_type, [0, 1, 2], "wall_type")
    require_choice(wall_joint, [0, 1, 2], "wall_joint")
    require_choice(floor, ["pattern", "terrain", "none"], "floor")
    require_hex_color(floor_color, "floor_color")
    params: dict = {
        "floor": floor,
        "floor_category": floor_category,
        "floor_slot": floor_slot,
        "wall_type": wall_type,
        "wall_joint": wall_joint,
    }
    grid, snap_info = _snap_grid(snap, snapping.VANILLA_TILE)
    if rect is not None:
        if grid is not None:
            corners = snapping.snap_rect(
                grid, rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]
            )
            if corners is None:
                raise ValidationError(
                    f"rect {rect} collapses to nothing on the snap grid; make it larger"
                )
            x0, y0, x1, y1 = corners
            rect = [x0, y0, x1 - x0, y1 - y0]
        params["rect"] = rect
    if points is not None:
        params["points"] = _snap_points(grid, points)
    if wall_asset:
        params["wall_asset"] = wall_asset
    if floor_asset:
        params["floor_asset"] = floor_asset
    if floor_color:
        params["floor_color"] = floor_color
    shared: list = []
    coverage: dict = {"complete": True}
    if shared_walls == "split":
        if rect is not None:
            x, y, w, h = (float(v) for v in rect)
            boundary = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
        else:
            boundary = params["points"]
        walls, coverage = _read_all("walls", include_points=True)
        # Borrow only a wall that looks like this room's own: same type, and
        # the same asset when one was named (the default is resolved in
        # Dungeondraft, so an unnamed asset matches any).
        alike = [
            w
            for w in walls
            if w.get("wall_type", wall_type) == wall_type
            and not (wall_asset and w.get("asset") and w["asset"] != wall_asset)
        ]
        runs, shared = split_boundary(boundary, segments_of(alike))
        if shared and not runs and floor == "none":
            raise ValidationError(
                "existing walls already cover this room's whole boundary, so with "
                "floor='none' there is nothing to build. Pass shared_walls='keep' "
                "to draw a second wall loop anyway."
            )
        if shared:
            params["wall_runs"] = runs
    result = bridge.request("build_room", **params)
    if shared:
        result = {**result, "shared_edges": shared}
    if coverage.get("unreadable"):
        result = {**result, "unreadable_elements": coverage["unreadable"]}
    if not coverage["complete"]:
        unread = coverage["total"] - coverage["read"]
        result = {
            **result,
            "walls_considered": {k: coverage[k] for k in ("total", "read", "complete")},
            "shared_walls_note": (
                f"only the first {coverage['read']} of {coverage['total']} walls were "
                f"checked for sharing; {unread} were not, so this room may double a "
                "wall among them"
            ),
        }
    return _with_snap(result, snap_info)


MAX_AVOID_RECTS = 32


@tool()
def scatter_objects(
    assets: Annotated[
        list[str],
        Field(
            description=(
                "One or more Objects asset paths from list_assets; each placement "
                "picks one at random."
            )
        ),
    ],
    rect: Annotated[
        list[float],
        Field(
            description=("[x, y, w, h] area in woxels (256 per tile) the objects' centres fall in.")
        ),
    ],
    count: Annotated[
        int,
        Field(
            description=(
                "How many to place, 1 to 500 (default 12); fewer if min_gap leaves "
                "no room, and the reply says so."
            )
        ),
    ] = 12,
    scale_min: Annotated[
        float, Field(description="Smallest random scale per object, greater than 0 (default 0.9).")
    ] = 0.9,
    scale_max: Annotated[
        float,
        Field(description="Largest random scale per object, at least scale_min (default 1.1)."),
    ] = 1.1,
    rotation_min: Annotated[
        float, Field(description="Smallest random rotation in degrees (default 0).")
    ] = 0.0,
    rotation_max: Annotated[
        float,
        Field(
            description=("Largest random rotation in degrees, at least rotation_min (default 360).")
        ),
    ] = 360.0,
    min_gap: Annotated[
        float,
        Field(
            description=(
                "Minimum distance in woxels between placements, to stop clumping (default 0)."
            )
        ),
    ] = 0.0,
    color: Annotated[
        str,
        Field(
            description=(
                "'#rrggbb' hex colour applied to every placement, baked and never "
                "changeable; only colourable assets respond."
            )
        ),
    ] = "",
    sorting: Annotated[
        int, Field(description="0 draws over, 1 under, other objects on the same layer.")
    ] = 0,
    layer: Annotated[
        int,
        Field(
            description=(
                "Layer VALUE, a multiple of 100 from -500 to 900 (also 1100 with "
                "the Unofficial Patch), not a menu index. Higher draws above. "
                "Default 100."
            )
        ),
    ] = 100,
    seed: Annotated[
        int | None,
        Field(
            description=(
                "Fixes the arrangement so a run is reproducible; omit for a "
                "different one each time."
            )
        ),
    ] = None,
    wall_margin: Annotated[
        float | None,
        Field(
            description=(
                "Keep each object's drawn art at least this many woxels off every "
                "wall (0 = may touch, never cross); 0 or more."
            )
        ),
    ] = None,
    avoid_rects: Annotated[
        list[list[float]] | None,
        Field(
            max_length=MAX_AVOID_RECTS,
            description=(
                f"Up to {MAX_AVOID_RECTS} [x, y, w, h] areas no object's art may "
                "reach into: a path, a doorway, a building."
            ),
        ),
    ] = None,
) -> dict:
    """Scatter objects randomly over a rectangular area, with jittered scale and rotation.

    This is the tool to reach for when a space should look furnished or lived-in
    rather than placed-at-coordinates: foliage, rubble, crates, clutter, debris.
    Placing twenty objects individually reads as a grid; this does not.

    `color` is baked at placement and never changeable afterwards, and only
    colourable assets respond (see place_object). Pass a few related assets for
    variety. Pass a `seed` when you want to
    adjust a single parameter and compare, rather than reshuffling everything.
    The rect bounds only centres, so without `wall_margin` a tree's crown lands
    over a wall. With wall_margin or avoid_rects the reply counts `kept_out`
    attempts.

    Returns the ids placed, how many attempts it took, and a note if it could not
    fit the requested count.
    """
    require_finite(min_gap, "min_gap")
    require_finite(rotation_min, "rotation_min")
    require_finite(rotation_max, "rotation_max")
    require_rect(rect)
    if not assets:
        raise ValidationError("assets must not be empty")
    require_positive(scale_min, "scale_min")
    require_positive(scale_max, "scale_max")
    if scale_max < scale_min:
        raise ValidationError("scale_max must be >= scale_min")
    if rotation_max < rotation_min:
        raise ValidationError("rotation_max must be >= rotation_min")
    if not 1 <= count <= 500:
        raise ValidationError("count must be between 1 and 500")
    require_hex_color(color, "color")
    require_choice(sorting, [0, 1], "sorting")
    require_choice(layer, OBJECT_LAYERS, "layer")
    params: dict = {
        "assets": assets,
        "rect": rect,
        "count": count,
        "scale_min": scale_min,
        "scale_max": scale_max,
        "rotation_min": rotation_min,
        "rotation_max": rotation_max,
        "min_gap": min_gap,
        "sorting": sorting,
        "layer": layer,
    }
    if color:
        params["color"] = color
    if seed is not None:
        params["seed"] = seed
    if wall_margin is not None:
        require_finite(wall_margin, "wall_margin")
        if wall_margin < 0:
            raise ValidationError("wall_margin must be 0 or more")
        params["wall_margin"] = wall_margin
    if avoid_rects:
        if len(avoid_rects) > MAX_AVOID_RECTS:
            raise ValidationError(f"avoid_rects is capped at {MAX_AVOID_RECTS} rects")
        for index, avoid in enumerate(avoid_rects):
            require_rect(avoid, f"avoid_rects[{index}]")
        params["avoid_rects"] = avoid_rects
    result = bridge.request("scatter_objects", **params)
    if isinstance(result, dict) and result.get("ids"):
        _scattered(bridge.last_instance).update(int(i) for i in result["ids"])
    return result


@tool()
def add_text(
    text: Annotated[
        str,
        Field(
            description=(
                "The label text. On Windows leave out emoji (characters above "
                "U+FFFF); the request is refused."
            )
        ),
    ],
    x: Annotated[
        float | None,
        Field(
            description=("X position in woxels (256 per tile); omit x and y for the map center.")
        ),
    ] = None,
    y: Annotated[
        float | None,
        Field(
            description=(
                "Y position in woxels (256 per tile, y grows down); omit x and y "
                "for the map center."
            )
        ),
    ] = None,
    size: Annotated[
        int | None, Field(description="Font size in points, 1 to 512 (default 32).")
    ] = None,
    color: Annotated[
        str, Field(description="'#rrggbb' hex colour text colour (default black).")
    ] = "",
    font: Annotated[
        str, Field(description="A Dungeondraft font name; omit to keep the default font.")
    ] = "",
) -> dict:
    """Add a text label at a woxel position. Returns the new element id and size.

    On Windows, leave out emoji such as 😀 (anything above U+FFFF): the
    request is refused and nothing is added, even though the error says it
    may have run. Symbols such as ⚔ go through; the font may not draw them.
    """
    require_finite(x, "x")
    require_finite(y, "y")
    require_hex_color(color, "color")
    params: dict = {"text": text}
    if x is not None:
        params["x"] = x
    if y is not None:
        params["y"] = y
    if size is not None:
        params["size"] = size
    if color:
        params["color"] = color
    if font:
        params["font"] = font
    return bridge.request("add_text", **params)


# --------------------------------------------------------------------------
# Terrain
# --------------------------------------------------------------------------


@tool()
def generator_options(
    name: Annotated[
        str,
        Field(
            description=(
                "Dial to set: Boundary, Complexity or Density. Omit name and value "
                "to list every dial."
            )
        ),
    ] = "",
    value: Annotated[
        float | None,
        Field(description="New value, within the dial's min..max; required with name."),
    ] = None,
) -> dict:
    """Read or set the Map Wizard's generator dials.

    Call with no arguments to list them: each dial's current value, min, max and
    step, plus which design is selected. Only dials the current design actually
    shows are listed — a cave has Boundary, Complexity and Density; a dungeon
    adds the Floor and Wall pickers — so list them AFTER choosing the design.

    name + value sets a "number" dial — Boundary, Complexity and Density —
    to a value inside its min..max. The response reports what it became.

    "list" dials (Floor and Wall) are reported here but set through
    generate_dungeon's floor= and wall= arguments, not here. Enabling the
    generator resets the wizard's pickers, so a selection made beforehand is
    discarded.

    Effects, strongest first: Complexity and Density transform a cave; on a
    dungeon both raise room and corridor count substantially; Boundary trades
    map coverage for compactness.

    Set these before generate_dungeon; they are the difference between a
    sprawling open cavern and a tight warren.
    """
    params: dict = {}
    if name:
        params["name"] = name
        if value is None:
            raise ValidationError("value is required when setting a dial")
        params["value"] = value
    return bridge.request("generator_options", **params)


@tool()
def generate_dungeon(
    design: Annotated[
        str,
        Field(
            description=(
                "'Dungeon' (rooms and corridors) or 'Cave' (organic caverns); omit "
                "to use what the Map Wizard has selected."
            )
        ),
    ] = "",
    floor: Annotated[
        int | None,
        Field(
            description=(
                "Floor texture index from generator_options; applied only here, "
                "because enabling the generator resets it."
            )
        ),
    ] = None,
    wall: Annotated[
        int | None,
        Field(
            description=(
                "Wall texture index from generator_options; applied only here, "
                "because enabling the generator resets it."
            )
        ),
    ] = None,
) -> dict:
    """Run Dungeondraft's own procedural generator: a whole layout in one call.

    floor / wall must be passed HERE rather than set beforehand: enabling the
    generator resets the wizard's pickers, so a choice made earlier is
    discarded. Set the numeric dials with generator_options first; those do
    survive.

    The response reports the design actually generated, read back from the
    wizard — not the one requested.

    This REPLACES the level's layout, so run it FIRST, on an empty map, after
    set_map_size and before placing anything by hand. Re-generating works, but
    Dungeondraft's own UI does not offer it: treat it as a do-over on an
    undecorated map, not a way to iterate on work.

    It gives structure, not a finished map. Character comes from scatter,
    shadow paths along the walls, floor shapes and terrain.
    """
    if design and design not in ("Dungeon", "Cave"):
        raise ValidationError("design must be 'Dungeon' or 'Cave'")
    params: dict = {"design": design} if design else {}
    if floor is not None:
        params["floor"] = floor
    if wall is not None:
        params["wall"] = wall
    result = bridge.request("generate_dungeon", **params)

    # The generator finalises walls asynchronously: counts read immediately
    # after it returns catch it mid-settle (30 walls one moment, 3 the next).
    # Wait, then report what the map actually ended up with, so the caller is
    # not handed a number that is about to change under them.
    time.sleep(SETTLE_SECONDS)
    status = bridge.request("get_status")
    result["after"] = status["counts"]
    result["layers"] = status["layers"]
    return result


def _shape_params(rect: list[float] | None, points: list[list[float]] | None, invert: bool) -> dict:
    """add_floor's and add_water's outline: exactly one of rect or points."""
    if points is not None:
        require_points(points, minimum=3)
    if rect is not None:
        require_rect(rect)
    require_one_of(rect=rect, points=points)
    shape = {"rect": rect} if rect is not None else {"points": points}
    return {"invert": invert, **shape}


@tool()
def add_floor(
    rect: Annotated[
        list[float] | None,
        Field(description="[x, y, w, h] rectangle in woxels. Give rect or points, not both."),
    ] = None,
    points: Annotated[
        list[list[float]] | None,
        Field(
            description=(
                "Outline [[x, y], ...] in woxels, for any shape. Give rect or points, not both."
            )
        ),
    ] = None,
    invert: Annotated[
        bool,
        Field(
            description=("Cut a hole in existing floor instead of adding to it (default false).")
        ),
    ] = False,
    smart_tile_id: Annotated[
        int | None,
        Field(
            description=(
                "Floor style id (not a name), from "
                "list_tool_controls('FloorShapeTool'); omit to keep the tool's "
                "current one."
            )
        ),
    ] = None,
    wall_asset: Annotated[
        str,
        Field(
            description=(
                "A Walls asset path for this floor's own border wall; omit to keep "
                "the tool's current one."
            )
        ),
    ] = "",
    wall_color: Annotated[
        str, Field(description="'#rrggbb' hex colour tint for the floor's border wall.")
    ] = "",
    bevel: Annotated[
        bool | None,
        Field(description="Bevel the border wall's corners; omit to keep the tool's setting."),
    ] = None,
) -> dict:
    """Draw a solid floor shape — the bordered room floors a built map is made of.

    This is a different system from terrain and from patterns. Terrain is the
    painted ground beneath everything; a pattern is a tiled surface; a floor
    shape is a solid slab with an outlined edge, which is what makes a room read
    as a built interior rather than a patch of ground. Reach for it when walling
    a room, and paint terrain outside it.

    Like terrain and water it is a layer, not an object: there is nothing to
    select or delete, so use invert to take one back.

    A native floor is not a pattern: it carries its own border WALL and can use
    Dungeondraft's smart tiles. Unset options keep whatever the tool holds.
    """
    params = _shape_params(rect, points, invert)
    if smart_tile_id is not None:
        params["smart_tile_id"] = smart_tile_id
    if wall_asset:
        params["wall_asset"] = wall_asset
    if wall_color:
        params["wall_color"] = wall_color
    if bevel is not None:
        params["bevel"] = bevel
    return bridge.request("add_floor", **params)


@tool()
def set_verbose(
    on: Annotated[
        bool,
        Field(
            description=(
                "true logs each command before and after it runs; false stops. "
                "Session only (default true)."
            )
        ),
    ] = True,
) -> dict:
    """Turn per-command log bracketing on or off inside Dungeondraft.

    When on, the mod writes `>>> cmd {args}` before each command and
    `<<< cmd ok|ERR ...` after. Godot writes engine errors to the same log with
    no indication of what provoked them, so this is what lets an error line be
    attributed to the command that caused it. Use it when auditing or
    debugging; leave it off otherwise.
    """
    return bridge.request("set_verbose", on=on)


@tool()
def log_marker(
    text: Annotated[str, Field(description="The line to write into Dungeondraft's log.")],
) -> dict:
    """Write a line into Dungeondraft's log to separate phases of a test run.

    Pairs with set_verbose: mark a phase, run some commands, then read the log
    between markers to see exactly what the engine reported for that phase.
    """
    return bridge.request("log_marker", text=text)


@tool()
def paint_material(
    points: Annotated[
        list[list[float]],
        Field(description=("The brush stroke [[x, y], ...] in woxels; one point is a single dab.")),
    ],
    asset: Annotated[
        str, Field(description="A Materials asset path from list_assets(category='Materials').")
    ],
    size: Annotated[
        int,
        Field(
            description=(
                "Brush radius in mesh cells, 1 to 6 (default 2); a cell is about "
                "one tile. Larger is refused."
            )
        ),
    ] = 2,
    layer: Annotated[
        int,
        Field(
            description=(
                "Material layer VALUE, a multiple of 100 from -500 to 900 (default "
                "-400). -300 and below draw under floors; over a floor use -200 or "
                "above."
            )
        ),
    ] = -400,
    smooth: Annotated[
        bool,
        Field(
            description=(
                "Smooth the patch's edge instead of following the material's own "
                "texture (default true)."
            )
        ),
    ] = True,
    erase: Annotated[
        bool,
        Field(
            description=(
                "Remove this material along the stroke instead of adding it (default false)."
            )
        ),
    ] = False,
) -> dict:
    """Paint a MATERIAL patch along a brush stroke. Returns what it painted.

    Materials are their own system — irregular patches of stone, earth, lava or
    moss with their own borders — and they are not terrain and not patterns.
    A Materials asset passed to place_pattern makes a PATTERN, not a material.

    Choose between them deliberately:
      terrain   ground that must BLEND into neighbouring ground
      pattern   a tiled floor inside a building
      material  a sculpted patch with its own edge, sitting on top of ground
      water     actual water

    `size` above 6 is refused (the engine throws and paints nothing). A cell is
    typically one tile, so size 6 paints roughly twelve tiles across PER DAB:
    start at 1-2 and look. Materials on different layers stack rather than
    merge; -300 and below draw UNDER floors (add_floor, build_room), so on a
    floor paint at -200 or above.

    The response reports `cell_size_woxels` and `covered_woxels` so the brush
    size can be reasoned about on the ground. There is no "did it land" flag,
    because the engine offers no reliable one: verify a stroke by looking at it.
    Each call is one undo step.
    """
    require_points(points, minimum=1)
    if size < 1 or size > 6:
        raise ValidationError(f"size must be between 1 and 6 cells, got {size}")
    require_choice(layer, list(range(-500, 1000, 100)), "layer")
    return bridge.request(
        "paint_material",
        points=points,
        asset=asset,
        size=size,
        layer=layer,
        smooth=smooth,
        erase=erase,
    )


@tool()
def set_trace_image(
    path: Annotated[
        str, Field(description="Absolute path to an image on the machine running Dungeondraft.")
    ] = "",
    scale: Annotated[
        float | None,
        Field(
            description=(
                "Size multiplier for the image; set it so a known distance matches the grid."
            )
        ),
    ] = None,
    opacity: Annotated[
        float | None,
        Field(
            description=(
                "0 invisible to 1 opaque; about 0.3 to 0.5 is usually enough to trace over."
            )
        ),
    ] = None,
    center: Annotated[
        bool, Field(description="Centre the image on the map (default false).")
    ] = False,
    clear: Annotated[
        bool,
        Field(
            description=(
                "Remove the trace image (default false); do this before the final save_map."
            )
        ),
    ] = False,
    position: Annotated[
        list[float] | None,
        Field(
            description=(
                "[x, y] woxels where the image's centre sits, applied after center and scale."
            )
        ),
    ] = None,
) -> dict:
    """Put a reference image under the map to trace over. Returns what applied.

    For reconstructing an approved sketch, a published floor plan, or a
    hand-drawn dungeon. Load it, size it against the grid, drop its opacity so
    your own work reads over it, then build on top — and hide it before the
    final render, because it is a guide, not part of the map.

    Set `scale` so a known distance on the image matches the grid; guessing
    here is what makes a traced plan come out the wrong size.

    `position` is applied after center and scale. Centre it, read the reply's
      `position`, then set a position that puts a grid line drawn on the image
      on a map grid line. It sets rather than nudges, so repeating the call is
      harmless. A later center moves the image back to the map's centre and
      discards it.

    Loading an image shows it and clear hides it. `visible` says whether it is
    drawn now and `image_size` is null if the image did not load. Exports never
    include it.

    The trace SAVES with the map: its absolute path, scale, opacity and position
    go into the file and it reloads next time. Anyone else who opens the map gets
    a path that doesn't exist on their machine, and a large reference makes every
    open slow. Call set_trace_image(clear=true) before the final save_map.

    A path Windows can't open (260+ characters, typical of agent temp folders)
    is copied to a short path in the bridge's output folder first; the response
    says so under `copied_from`.
    """
    if opacity is not None and not 0.0 <= opacity <= 1.0:
        raise ValidationError(f"opacity must be between 0 and 1, got {opacity}")
    if scale is not None:
        require_positive(scale, "scale")
    if position is not None and (
        len(position) != 2 or not all(math.isfinite(float(v)) for v in position)
    ):
        raise ValidationError(f"position must be [x, y], two finite woxel values, got {position}")
    params: dict = {}
    copied_from = None
    if path:
        params["path"], copied_from = _short_trace_path(path)
    if scale is not None:
        params["scale"] = scale
    if opacity is not None:
        params["opacity"] = opacity
    if center:
        params["center"] = True
    if clear:
        params["clear"] = True
    if position is not None:
        params["position"] = [float(v) for v in position]
    if not params:
        raise ValidationError(
            "give at least one of path, scale, opacity, center, position or clear"
        )
    result = bridge.request("set_trace_image", **params)
    if copied_from is not None:
        result["copied_from"] = copied_from
    return result


TRACE_PATH_LIMIT = 240
TRACE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _short_trace_path(path: str) -> tuple[str, str | None]:
    """`path`, or a copy of it at a short path when Dungeondraft couldn't open it.

    Only images are copied, only when the path is too long, and only when this
    process can read the file. A server that can't see it (another machine,
    WSL) passes the path through and lets the bridge report it.
    """
    source = Path(path)
    if len(path) < TRACE_PATH_LIMIT or source.suffix.lower() not in TRACE_SUFFIXES:
        return path, None
    try:
        data = source.read_bytes()
    except OSError:
        return path, None
    root = _capture_root()
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()[:16]
    target = root / f"trace-{digest}{source.suffix.lower()}"
    if target.exists():
        target.touch()
    else:
        target.write_bytes(data)
    _prune_traces()
    return str(target), path


DD2VTT_DOOR = "res://textures/portals/door_01.png"
DD2VTT_WINDOW = "res://textures/portals/window_02.png"
DD2VTT_CHECKPOINT = "import_dd2vtt"
# The bridge's history cap (MAX_UNDO), for a bridge that does not report max_undo.
DEFAULT_MAX_UNDO = 1000
# Items listed back in full; past this the reply gives counts.
DD2VTT_LIST_LIMIT = 100


@tool()
def inspect_map_file(
    path: Annotated[
        str,
        Field(
            description=(
                "Absolute path to a .dungeondraft_map file; Dungeondraft need not be running."
            )
        ),
    ],
    compare_to: Annotated[
        str,
        Field(
            description=("Path to a second map to compare with, e.g. a rebuild and its original.")
        ),
    ] = "",
) -> dict:
    """Summarise a .dungeondraft_map file without opening it. Read-only.

    Works with Dungeondraft closed, and on maps the user downloaded or was
    sent. Reports what a render cannot show:
    - `packs`: each pack the map includes, whether it is installed and how
      many textures use it. `packs_missing` are not installed: those
      elements will be missing when the map opens. Check this before opening
      someone else's map.
    - `packs_used_but_not_included`: elements Dungeondraft drops on load.
    - per level: element counts, ambient light, terrain slot shares,
      materials by layer and coverage, paths by texture, width and layer,
      the most used objects with their scales, lights (range in the editor's
      units) and portals, with `vtt_reversed`: doors left open or windows
      closed, which swap roles in a VTT export.
    - `warnings`: each of the above that will cause a visible problem, and
      why `installed` is null if the pack folder could not be read.

    With compare_to, `comparison` lists count changes, objects and paths only in
      one map, scale and terrain share changes.

    Lists stop at 25 entries per kind; counts are complete.
    """
    # Only the installed check needs the pack folder; a machine without one
    # set still gets the rest of the summary.
    installed: dict[str, str] | None = None
    unchecked = ""
    try:
        folder = pack_contents.assets_directory()
    except ValidationError as exc:
        unchecked = str(exc)
    else:
        installed = {
            pack_id: str(pack.info.get("name") or pack_id)
            for pack_id, pack in pack_contents.discover(folder)["packs"].items()
        }

    def read(file: str) -> dict:
        target = Path(file).expanduser()
        try:
            return mapfile.summarise(mapfile.load(target), installed, target)
        except mapfile.MapFileError as exc:
            raise ValidationError(str(exc)) from exc

    summary = read(path)
    if unchecked and summary["packs"]:
        summary["warnings"].append(f"could not check which packs are installed: {unchecked}")
    if compare_to:
        summary["comparison"] = mapfile.compare(summary, read(compare_to))
    return _bounded(summary)


# Strings a pack or a map file's author chose, which reach the model as data:
# names, authors, keywords, level labels. A 4 KB "name", or a line break and
# then instructions, came back verbatim. Paths are never shortened,
# since an asset path has to round-trip exactly; only control and bidi
# characters are removed from every string.
UNTRUSTED_TEXT_LIMIT = 120
UNTRUSTED_KEYS = frozenset({"name", "author", "keywords", "label", "version", "built_with"})
_BREAKS = re.compile(r"[\t\n\r]+")
_UNSHOWN = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]")


def _bounded(value: Any, key: str | None = None) -> Any:
    """`value` with control characters removed, and named fields cut to length."""
    if isinstance(value, dict):
        return {k: _bounded(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_bounded(v, key) for v in value]
    if not isinstance(value, str):
        return value
    text = _UNSHOWN.sub("", _BREAKS.sub(" ", value))
    if key in UNTRUSTED_KEYS and len(text) > UNTRUSTED_TEXT_LIMIT:
        text = text[: UNTRUSTED_TEXT_LIMIT - 1] + "\u2026"
    return text


def _light_blockers(objects: list) -> list[dict]:
    """The objects that block light, each with the box its VTT outline is drawn from."""
    return [add_bounds(dict(o)) for o in objects if o.get("block_light")]


# Substrings of the bridge's _edit_refusal texts. Since 1.5.1 it refuses
# vtt_object_outlines (it stages a level) while edits are paused, a save is in
# flight or an export renders; none of those says anything is wrong with the
# map, so the export falls back to boxes instead of failing. A test checks each
# needle still appears in the bridge source.
_OUTLINE_REFUSALS = (
    ("Paused in Dungeondraft", "AI edits were paused in Dungeondraft"),
    ("Dungeondraft is saving", "Dungeondraft was saving"),
    ("is still rendering", "another export was rendering"),
)


def _native_object_outlines() -> tuple[list[list[dict[str, float]]] | None, str]:
    """Dungeondraft's own outlines of the current level's light blockers, and a note.

    Outlines are None from a bridge older than the command or one that refused
    it just now (paused, saving, exporting): the export then draws each
    blocker's opaque box instead. The note says why, for the refused case.
    """
    try:
        found = bridge.request("vtt_object_outlines")
    except BridgeCommandError as error:
        message = str(error)
        if message.startswith("unknown cmd"):
            return None, ""
        for needle, reason in _OUTLINE_REFUSALS:
            if needle in message:
                return None, (
                    f"Object outlines are each object's drawn-area box, not Dungeondraft's "
                    f"own, because {reason}. Export again when it is free for the exact outlines."
                )
        raise
    outlines = found.get("outlines")
    if not isinstance(outlines, list) or not all(
        isinstance(outline, list)
        and all(
            isinstance(p, dict)
            and all(
                isinstance(p.get(axis), (int, float))
                and not isinstance(p.get(axis), bool)
                and math.isfinite(p[axis])
                for axis in ("x", "y")
            )
            for p in outline
        )
        for outline in outlines
    ):
        raise BridgeProtocolError("vtt_object_outlines returned malformed outlines")
    return outlines, ""


VTT_SUFFIXES = (".dd2vtt", ".uvtt")


def _write_json_whole(target: Path, document: Any, overwrite: bool) -> int:
    """Write `document` as compact JSON at `target` in one step; return its size.

    The temporary is an unpredictable O_EXCL name in the same folder, written
    through its descriptor, so a planted name or symlink is never followed.
    Without `overwrite`, a file that appeared since the caller checked is
    refused, not replaced, and a failed write leaves nothing under the final
    name: see `asset_packs.publish_new_file`.
    Streamed with json.dump: the document carries the whole render in base64.
    """
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(document, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
            size = handle.tell()
        if overwrite:
            os.replace(temporary, target)
        else:
            try:
                publish_new_file(Path(temporary), target)
            except FileExistsError as exc:
                refused = f"{target} exists; pass overwrite=true to replace it"
                raise ValidationError(refused) from exc
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)
    return size


@tool()
@one_map
def export_dd2vtt(
    path: Annotated[
        str,
        Field(
            description=(
                "Absolute .dd2vtt or .uvtt file to write, in a folder that exists; "
                "omitted, it goes beside the saved map. An existing file is refused"
                " unless overwrite=true."
            )
        ),
    ] = "",
    ppi: Annotated[
        int,
        Field(
            description=(
                "Pixels per grid square in the image, 10 to 512 (default 100, Foundry's default)."
            )
        ),
    ] = 100,
    grid: Annotated[
        bool,
        Field(
            description=(
                "Draw the grid into the image (default false; VTTs usually draw their own)."
            )
        ),
    ] = False,
    overwrite: Annotated[
        bool, Field(description="Replace an existing file at path (default false).")
    ] = False,
    timeout: Annotated[
        float, Field(description="Seconds to wait for the render, up to 600 (default 120).")
    ] = 120.0,
    native: Annotated[
        bool,
        Field(
            description=(
                "true has Dungeondraft write the file itself, as its Export window "
                "does (default false: built here from the same walls, doors, lights "
                "and outlines)."
            )
        ),
    ] = False,
) -> dict:
    """Write the open map as a Universal VTT file (.dd2vtt) for Foundry, Roll20,
    Arkenforge and other VTTs. Read-only for the map.

    Contains the map image (rendered like export_map), its walls as sight
    lines broken at each door and window, every portal (closed = an openable
    door, open = a window, which is all a VTT can tell), lights, the ambient
    light, and an outline for each object that blocks light.

    Any extension other than .dd2vtt or .uvtt becomes .dd2vtt; omitted, `path`
    is beside the saved map, named after it.

    Object outlines are Dungeondraft's own; an older bridge without
    vtt_object_outlines falls back to each object's drawn-area box.
    native=true has Dungeondraft write the whole file, as its Export window
    does; the reply is the same.
    Check `vtt_reversed_portals` from
    validate_floorplan first: a door left open arrives as a window.
    """
    if isinstance(ppi, bool) or not isinstance(ppi, int) or not 10 <= ppi <= 512:
        raise ValidationError("ppi must be an integer from 10 to 512")
    _require_wait(timeout)
    status = bridge.request("get_status")
    if not status.get("map_open"):
        raise ValidationError("no map open")
    if path:
        target = Path(path).expanduser()
        if not target.is_absolute():
            raise ValidationError("path must be absolute")
    else:
        saved = map_file_path(status)
        if not saved:
            raise ValidationError("the map is not saved yet: save_map first, or pass path")
        target = Path(saved).with_suffix(".dd2vtt")
    # Only VTT names: `.json` was kept as given, so overwrite=true could
    # replace any JSON file the user can write, a client's config included.
    if target.suffix.lower() not in VTT_SUFFIXES:
        target = target.with_suffix(".dd2vtt")
    if not target.parent.is_dir():
        raise ValidationError(f"{target.parent} is not a folder that exists; create it first")
    if target.is_dir() or (target.exists() and not overwrite):
        raise ValidationError(f"{target} exists; pass overwrite=true to replace it")
    if native:
        try:
            started = bridge.request(
                "export_map",
                name=f"export-{uuid4().hex}.dd2vtt",
                ppi=ppi,
                format="dd2vtt",
                grid=grid,
            )
        except BridgeCommandError as error:
            if "unknown format" in str(error).lower():
                raise ValidationError(
                    "this bridge predates native export (it does not know the dd2vtt "
                    "format): install the 1.5.1 bridge, or export with native=false"
                ) from error
            raise
        settled = _wait_for_operation(str(started["operation_id"]), timeout)
        _require_completed(settled)
        native_doc = _wait_for_json(_capture_path(settled.get("path")), timeout=10.0)
        return _vtt_summary(target, native_doc, _write_json_whole(target, native_doc, overwrite))
    width, height = (int(v) for v in status.get("map_size_woxels") or [0, 0])

    # A truncated read would make a file with missing sight lines and a normal
    # reply, so every kind must be read whole before anything renders.
    walls, wall_cover = _read_all("walls", include_points=True)
    portals, portal_cover = _read_all("portals")
    lights, light_cover = _read_all("lights")
    objects, object_cover = _read_all("objects")
    # Dungeondraft's own outlines need no per-object bounds, which cost the
    # bridge an image decode per texture; only an older bridge's boxes do.
    outlines = None
    outline_note = ""
    if any(o.get("block_light") for o in objects):
        outlines, outline_note = _native_object_outlines()
        if outlines is None:
            objects, object_cover = _read_all("objects", include_bounds=True)
    covers = [wall_cover, portal_cover, light_cover, object_cover]
    short = _coverage_shortfall(covers)
    if short:
        raise ValidationError(f"only {short} could be read, so the export would be incomplete")
    unreadable = _unreadable_in(covers)
    if unreadable:
        named = ", ".join(f"{e['kind'] or 'element'} {e['id']}" for e in unreadable[:10])
        raise ValidationError(
            f"{len(unreadable)} element(s) hold a value Dungeondraft cannot store "
            f"(infinite or not a number): {named}. Delete them or give them a real "
            "position, then export again"
        )
    for light in lights:
        _light_in_editor_units(light)
    blockers = _light_blockers(objects) if outlines is None else []

    started = bridge.request(
        "export_map",
        name=f"export-{uuid4().hex}.png",
        ppi=ppi,
        format="png",
        quality=90,
        grid=grid,
    )
    settled = _wait_for_operation(str(started["operation_id"]), timeout)
    _require_completed(settled)
    image = _wait_for_file(_capture_path(settled.get("path")), timeout=10.0)
    document = uvtt.build(
        size_tiles=(width / uvtt.WOXELS_PER_GRID, height / uvtt.WOXELS_PER_GRID),
        pixels_per_grid=ppi,
        walls=walls,
        portals=portals,
        lights=lights,
        blockers=blockers,
        ambient=status.get("ambient_light"),
        image_png=image,
        object_outlines=outlines,
    )
    summary = _vtt_summary(target, document, _write_json_whole(target, document, overwrite))
    if outline_note:
        summary["note"] = outline_note
    return summary


def _require_completed(settled: dict) -> None:
    """Refuse an export that settled without a file, with the bridge's reason."""
    if settled.get("state") != "completed":
        raise ValidationError(
            f"export {settled.get('operation_id')} {settled.get('state')}: "
            f"{settled.get('error') or 'no reason reported'}"
        )


def _vtt_summary(target: Path, document: dict[str, Any], size: int) -> dict[str, Any]:
    """What export_dd2vtt reports about the file it wrote."""
    resolution = document.get("resolution") or {}
    return {
        "path": str(target),
        "bytes": size,
        "map_size_tiles": resolution.get("map_size"),
        "pixels_per_grid": resolution.get("pixels_per_grid"),
        "line_of_sight": len(document.get("line_of_sight") or []),
        "portals": len(document.get("portals") or []),
        "lights": len(document.get("lights") or []),
        "objects_line_of_sight": len(document.get("objects_line_of_sight") or []),
        "ambient_light": (document.get("environment") or {}).get("ambient_light"),
    }


def _latest_export(name: str) -> Path:
    """The export capture to sample: one named, or the newest."""
    exports = [
        p
        for p in _generated_capture_files()
        if p.name.startswith("export-") and p.suffix != ".dd2vtt"
    ]
    if name and name != "latest":
        exports = [p for p in exports if p.name == name]
        if not exports:
            raise ValidationError(f"no export capture named {name!r}; pass 'latest'")
    if not exports:
        raise ValidationError("no export to sample yet: call export_map first")
    return exports[0]


@tool()
def sample_colors(
    points: Annotated[
        list[list[float]],
        Field(
            max_length=colors.MAX_POINTS,
            description=(
                f"Up to {colors.MAX_POINTS} [x, y] map positions in woxels to read, "
                "on the surfaces you want to compare."
            ),
        ),
    ],
    dd2vtt: Annotated[
        str,
        Field(
            description=(
                "Path to the Universal VTT export the map was rebuilt from; its "
                "image is the source."
            )
        ),
    ] = "",
    export: Annotated[
        str,
        Field(
            description=(
                "'latest' (default) samples your newest export_map render; or name "
                "an export file; '' skips it."
            )
        ),
    ] = "latest",
    radius: Annotated[
        float,
        Field(
            description=(
                "Half-width in woxels of the square averaged around each point "
                "(default 32); keep it inside one surface."
            )
        ),
    ] = 32.0,
) -> dict:
    """Read the mean colour at map points, to match tints by number, not by eye.

    For a rebuild: compare the source image with your build at the same
    points (a floor patch, a wall, each rug) and adjust tints until max_diff
    is a few levels. Tints judged by eye came out 10-20% too saturated.

    The dd2vtt image is the source, aligned as import_dd2vtt placed it. Export
    with grid=False at the source's pixels-per-grid (source_ppg in the reply),
    after each tint change: with the grid drawn, identical floors differed by
    up to 22 levels.

    Returns each point's colour per source and, with both, diff_rgb (export
    minus source, per channel: positive is lighter or more of that channel)
    and max_diff. Both images include lighting; compare like with like.
    """
    colors.validate(points, radius)
    source_ppg = None
    if not dd2vtt and not export:
        raise ValidationError("give dd2vtt, export, or both")
    sources: dict[str, tuple[Any, float]] = {}
    if dd2vtt:
        try:
            parsed = uvtt.read(Path(dd2vtt).expanduser())
            image = uvtt.decoded_image(parsed)
        except uvtt.UvttError as exc:
            raise ValidationError(str(exc)) from exc
        sources["source"] = (image, parsed.pixels_per_grid / WOXELS_PER_TILE)
        source_ppg = parsed.pixels_per_grid
    used = None
    export_ppi = None
    if export:
        PILImage = _pil_image()
        used = _latest_export(export)
        width_woxels, height_woxels = bridge.request("get_status").get("map_size_woxels") or [0, 0]
        try:
            image = PILImage.open(used, formats=image_import.EXPORT_FORMATS)
            image.load()
        except (OSError, ValueError, PILImage.DecompressionBombError) as exc:
            raise ValidationError(f"cannot read {used.name}: {exc}") from exc
        if not width_woxels or not height_woxels:
            raise ValidationError("open a map first")
        if abs(image.width / image.height - width_woxels / height_woxels) > 0.01:
            raise ValidationError(
                f"{used.name} is not a render of this map's size; call export_map again"
            )
        sources["export"] = (image, image.width / width_woxels)
        export_ppi = round(image.width / width_woxels * WOXELS_PER_TILE, 1)
    result: dict[str, Any] = {
        "radius": radius,
        "samples": colors.sample(points, radius, sources),
    }
    if source_ppg is not None:
        result["source_ppg"] = source_ppg
    if used is not None:
        result["export_file"] = used.name
        result["export_ppi"] = export_ppi
        result["export_age_seconds"] = round(time.time() - used.stat().st_mtime)
        if (
            source_ppg is not None
            and export_ppi is not None
            and abs(export_ppi - source_ppg) > 0.05 * source_ppg
        ):
            result["note"] = (
                f"export_map(ppi={source_ppg:g}, grid=False) to compare like with "
                "like: at another ppi, the same surface reads a few levels apart."
            )
    return result


@tool()
def import_dd2vtt(
    path: Annotated[str, Field(description="Absolute path to a .dd2vtt Universal VTT file.")],
    confirm: Annotated[
        bool,
        Field(
            description=(
                "false (default) only reads the file and reports what would happen;"
                " true rebuilds it on the open map."
            )
        ),
    ] = False,
    resize: Annotated[
        bool, Field(description="Resize the open map to the export's size first (default false).")
    ] = False,
    trace: Annotated[
        bool, Field(description="Place the export's image as a trace under the map (default true).")
    ] = True,
    walls: Annotated[bool, Field(description="Rebuild the export's walls (default true).")] = True,
    portals: Annotated[
        bool, Field(description="Rebuild the export's doors and windows (default true).")
    ] = True,
    lights: Annotated[
        bool, Field(description="Rebuild the export's lights (default true).")
    ] = True,
    ambient: Annotated[
        bool, Field(description="Set the ambient light from the export (default true).")
    ] = True,
    wall_asset: Annotated[
        str, Field(description="A Walls asset path for rebuilt walls; empty uses the default wall.")
    ] = "",
    wall_color: Annotated[
        str,
        Field(
            description=(
                "'#rrggbb' hex colour tint for the walls, matched to the trace; "
                "empty takes Dungeondraft's default dark grey."
            )
        ),
    ] = "",
    portal_asset: Annotated[
        str,
        Field(
            description=(
                "Portals asset path for closed (door) portals; defaults to Dungeondraft's door_01."
            )
        ),
    ] = DD2VTT_DOOR,
    window_asset: Annotated[
        str,
        Field(
            description=(
                "Portals asset path for open (window) portals; defaults to "
                "Dungeondraft's window_02."
            )
        ),
    ] = DD2VTT_WINDOW,
) -> dict:
    """Rebuild a Universal VTT export (.dd2vtt) on the open map.

    Without confirm it only reads the file and reports what it would do.
    Show the user, then call again with confirm=true. It recreates:
    - walls from line_of_sight, rejoined through each doorway so doors mount;
    - portals at their exported width: closed ones (a VTT's doors) as
      portal_asset, open ones (its windows) as window_asset. The export has
      no door/window field, so a map that had them reversed comes in
      reversed; compare with the trace;
    - lights (colour, range, intensity, shadows) and the ambient light;
    - the export's image as a trace under the map (trace=false to skip).

    It never picks art: `blockers` lists each sight-blocking object outline
    (objects_line_of_sight) as center, rotation, length and width in
    woxels. Place a matching blocking object on each with place_objects.

    The map must be the export's size (`tiles`); resize=true resizes it
    first. A region export is cropped to its region. Build on a new map:
    portals mount on the nearest wall, existing walls included.

    Set `wall_color` here: left empty it is Dungeondraft's dark grey, so light
    walls such as sandstone come out dark, and changing it later means
    redrawing the walls and re-adding their doors.

    One checkpoint, "import_dd2vtt", precedes the edits:
    rollback_checkpoint("import_dd2vtt") undoes them, except a resize, the
    ambient light and the trace. Hide the trace with
    set_trace_image(clear=true) before the final save_map.
    """
    require_hex_color(wall_color, "wall_color")
    try:
        export = uvtt.read(Path(path).expanduser())
    except uvtt.UvttError as exc:
        raise ValidationError(str(exc)) from exc
    planned = uvtt.plan(export, walls=walls, portals=portals, lights=lights, ambient=ambient)
    status = bridge.request("get_status")
    if not status.get("map_open"):
        raise ValidationError("open a map first; the import builds on the open map")
    tiles = list(export.tiles)
    current = [round(v / WOXELS_PER_TILE) for v in status.get("map_size_woxels") or [0, 0]]
    preview: dict[str, Any] = {
        "changed": False,
        "tiles": tiles,
        "map_tiles": current,
        "size_matches": current == tiles,
        "region_origin": list(export.origin),
        "walls": len(planned.walls),
        "wall_color": wall_color or "Dungeondraft's default (dark grey)",
        "doorways_joined": planned.joined_doorways,
        "portals": len(planned.portals),
        "lights": len(planned.lights),
        "ambient": planned.ambient,
        "trace": trace and export.image_span is not None,
        "blockers": planned.blockers[:DD2VTT_LIST_LIMIT],
        "blocker_count": len(planned.blockers),
        "outside_region": {k: v for k, v in planned.skipped.items() if v},
    }
    if planned.lights_without_range:
        preview["lights_not_built"] = {
            "count": planned.lights_without_range,
            "reason": "range 0 or below in the export; Dungeondraft cannot draw a light "
            "without a range. Add them with add_light if the user wants them",
        }
    # One history step per wall, portal and light. Past max_undo the oldest,
    # the import's own checkpoint among them, would be evicted.
    steps = len(planned.walls) + len(planned.portals) + len(planned.lights) + bool(planned.ambient)
    max_undo = int(status.get("max_undo") or DEFAULT_MAX_UNDO)
    preview["undo_steps"] = steps
    too_many = None
    if steps > max_undo:
        too_many = (
            f"this import is {steps} undo steps, past the {max_undo} history keeps, so "
            "rollback_checkpoint could not undo it; import it in parts with walls=false, "
            "portals=false or lights=false"
        )
        preview["undo_steps_warning"] = too_many
    counts = status.get("counts") or {}
    if any(counts.get(kind) for kind in ("walls", "portals", "lights", "objects")):
        preview["warning"] = (
            "this map already has content; imported doors mount on the nearest "
            "wall, which may be an existing one. A new map is safer."
        )
    if not confirm:
        preview["next"] = "show the user this plan, then call again with confirm=true"
        return preview
    if too_many:
        return {**preview, "refused": too_many}
    # Every edit must reach the map read above; a map opened part-way starts
    # another bridge instance, which refuses pinned requests.
    with bridge.pinned(status.get("bridge_instance")):
        # Before the resize, so a refused checkpoint leaves the map as it was.
        bridge.request("checkpoint", label=DD2VTT_CHECKPOINT)
        if current != tiles:
            if not resize:
                return {
                    **preview,
                    "conflict": f"the map is {current[0]}x{current[1]} tiles and the export "
                    f"{tiles[0]}x{tiles[1]}; pass resize=true or open a map of that size",
                }
            set_map_size(tiles[0], tiles[1])
            preview.update(resized_from=current, map_tiles=tiles, size_matches=True)

        failures: list[str] = []
        failure_counts: dict[str, int] = {}
        stopped = ""

        def attempt(kind: str, call: Callable[..., dict], *args: Any, **kwargs: Any) -> int | None:
            nonlocal stopped
            if stopped:
                return None
            try:
                created = call(*args, **kwargs)
            except (BridgeUnavailableError, MapReplacedError) as exc:
                # Without the bridge, or with another map open, nothing else
                # can be built here; report what was.
                stopped = f"{kind}: {exc}"
                return None
            except (BridgeCommandError, ValidationError) as exc:
                failure_counts[kind] = failure_counts.get(kind, 0) + 1
                if len(failures) < DD2VTT_LIST_LIMIT:
                    failures.append(f"{kind}: {exc}")
                return None
            return created.get("id") if isinstance(created, dict) else None

        wall_ids = [
            attempt(
                "wall",
                draw_wall,
                w["points"],
                asset=wall_asset,
                loop=w["loop"],
                color=wall_color,
                snap="none",
            )
            for w in planned.walls
        ]
        portal_ids = [
            attempt(
                "portal",
                add_portal,
                portal_asset if p["closed"] else window_asset,
                x=p["position"][0],
                y=p["position"][1],
                closed=p["closed"],
                radius=p["radius"],
                mount="free" if p["freestanding"] else "wall",
                snap_max=64.0,
                rotation=p["rotation"],
                snap="none",
            )
            for p in planned.portals
        ]
        light_ids = [
            attempt(
                "light",
                add_light,
                x=light["position"][0],
                y=light["position"][1],
                color=light["color"],
                energy=light["energy"],
                range=light["range"],
                shadows=light["shadows"],
                snap="none",
            )
            for light in planned.lights
        ]
        if planned.ambient:
            attempt("ambient", set_ambient_light, planned.ambient)
        result: dict[str, Any] = {
            **preview,
            "changed": True,
            "checkpoint": DD2VTT_CHECKPOINT,
            "wall_ids": [i for i in wall_ids if i is not None],
            "portal_ids": [i for i in portal_ids if i is not None],
            "light_ids": [i for i in light_ids if i is not None],
            "failures": failures,
        }
        if failure_counts:
            # The list stops at DD2VTT_LIST_LIMIT; a pause or a save refuses
            # every item left, so say how many of each kind were not built.
            result["failure_counts"] = failure_counts
            result["changed"] = "partial"
            result["next"] = (
                f"{sum(failure_counts.values())} item(s) were refused and are not on the "
                f"map; read `failures`. rollback_checkpoint('{DD2VTT_CHECKPOINT}') removes "
                "what was built, so the import can be run again once the cause is gone."
            )
        if stopped:
            result["changed"] = "partial"
            result["stopped"] = stopped
            result["next"] = (
                "the import stopped part-way: the bridge stopped answering, or another map "
                "was opened (read `stopped`). Call get_status to see which map is open and "
                f"what is on it; on the import's map, rollback_checkpoint('{DD2VTT_CHECKPOINT}') "
                "removes what was built. Do not import again on top of it."
            )
        elif trace and export.image_span is not None:
            try:
                image, scale = uvtt.write_trace_image(export, _capture_root())
                _prune_traces()
                result["trace"] = set_trace_image(str(image), scale=scale, opacity=0.5, center=True)
            except (uvtt.UvttError, DungeondraftMCPError) as exc:
                # Every edit has been made; losing their ids would invite a re-import.
                result["trace"] = {"error": str(exc)}
        return result


@tool()
def get_map_style() -> dict:
    """Read map-wide building wear and grid style from the world's actual textures.

    Returns canonical names, texture paths, and available choices. A custom
    texture with no built-in name is reported as null with its path retained.
    Grid style chooses the line pattern; it does not toggle grid visibility.
    """
    return bridge.request("get_map_style")


@tool()
def set_map_style(
    building_wear: Annotated[
        str | None,
        Field(
            description=(
                "Wear effect on building floors and walls across every level: none,"
                " dust, grime, noise or scratched; omit to keep the current one."
            )
        ),
    ] = None,
    grid_style: Annotated[
        str | None,
        Field(
            description=(
                "Grid line pattern: dashes, dotted, narrow_line or thick_line; omit"
                " to keep the current one. Does not toggle grid visibility."
            )
        ),
    ] = None,
) -> dict:
    """Set optional finishing effects across the map, as one undoable edit.

    Building wear applies across every level; use it only when that global
    effect fits.

    Omitted fields keep their current values. Both fields are validated before
    editing, and the response reads actual world textures. Use get_map_style
    before changing a map and inspect a screenshot/export afterwards. Undo and
    redo restore both values together, even after switching levels.
    """
    params: dict = {}
    if building_wear is not None:
        require_choice(
            building_wear, ["none", "dust", "grime", "noise", "scratched"], "building_wear"
        )
        params["building_wear"] = building_wear
    if grid_style is not None:
        require_choice(grid_style, ["dashes", "dotted", "narrow_line", "thick_line"], "grid_style")
        params["grid_style"] = grid_style
    if not params:
        raise ValidationError("give at least one of building_wear or grid_style")
    return bridge.request("set_map_style", **params)


@tool()
def set_water_style(
    deep_color: Annotated[
        str,
        Field(
            description=(
                "'#rrggbb' hex colour for the body of the water, e.g. '#12304f'; "
                "empty leaves it unchanged."
            )
        ),
    ] = "",
    shallow_color: Annotated[
        str,
        Field(
            description=("'#rrggbb' hex colour for the water's edge; empty leaves it unchanged.")
        ),
    ] = "",
    blend_distance: Annotated[
        float | None,
        Field(
            description=(
                "How far in woxels the shallow colour reaches from the shoreline, 0"
                " or more; omit to leave it unchanged."
            )
        ),
    ] = None,
    border: Annotated[
        bool | None, Field(description="Draw the shoreline border; omit to leave it unchanged.")
    ] = None,
) -> dict:
    """Style this level's water: what KIND of water it is. Returns the result.

    Geometry first (add_water), then this. A muddy river, a clear shallow, a
    peat swamp and a deep cold pool are the same mesh with different colour.

    Deep is the body and shallow the edge; the gap between them is most of the
    character. A small blend_distance is an abrupt drop-off, a large one a
    gradual wade. Turning off the border suits a swamp or a flooded floor.

    Per LEVEL: every body of water on this level is restyled, and water drawn
    later on a level whose bodies share one style takes that style too. The
    response reads the style back off the water bodies, which are what the map
    saves; `bodies` is how many there are, and `mixed_styles` means they differ.
    """
    require_hex_color(deep_color, "deep_color")
    require_hex_color(shallow_color, "shallow_color")
    if blend_distance is not None:
        require_finite(blend_distance, "blend_distance")
        if blend_distance < 0:
            raise ValidationError("blend_distance cannot be negative")
    params: dict = {}
    if deep_color:
        params["deep_color"] = deep_color
    if shallow_color:
        params["shallow_color"] = shallow_color
    if blend_distance is not None:
        params["blend_distance"] = blend_distance
    if border is not None:
        params["border"] = border
    if not params:
        raise ValidationError(
            "give at least one of deep_color, shallow_color, blend_distance or border"
        )
    return bridge.request("set_water_style", **params)


@tool()
def set_terrain_blending(
    enabled: Annotated[
        bool,
        Field(
            description=(
                "true for smooth blending between slots, false for textured "
                "blending that follows the material's own texture."
            )
        ),
    ],
) -> dict:
    """Choose how terrain slots blend into one another on this level.

    Smooth blending fades slots into each other; textured follows the
    material's own texture, giving a grainier, more natural seam.

    This is a per-level setting that affects every terrain edge already painted,
    not just the next one, so choose it before painting rather than after.

    get_terrain reports the current value as `smooth_blending`.
    """
    return bridge.request("set_terrain_blending", enabled=bool(enabled))


@tool()
def get_terrain(
    rect: Annotated[
        list[float] | None,
        Field(description="[x, y, w, h] area in woxels to sample; omit for the whole map."),
    ] = None,
    samples: Annotated[
        int,
        Field(description=("Grid resolution per side, 2 to 64 (default 16, which is 256 points).")),
    ] = 16,
    render: Annotated[
        bool,
        Field(
            description=(
                "Also report how the GPU draws it (shader, bound textures, and CPU "
                "and GPU weights at `at`); default false."
            )
        ),
    ] = False,
    at: Annotated[
        list[float] | None,
        Field(
            description=(
                "[x, y] woxel point whose CPU and GPU weights are reported when render is true."
            )
        ),
    ] = None,
) -> dict:
    """Read the terrain back: sample the painted terrain on a grid.

    Returns a `weights` grid, row-major from the rect's top-left. Each point is
    [slot0, slot1, slot2, slot3], read directly from the splat image's RGBA
    channels and summing to ~1, and `slots`: the texture each of those four
    slots holds.

    Slot 0 is the BASE: whatever slots 1-3 leave unclaimed shows slot 0's
    texture. So [1, 0, 0, 0] means "all slot 0" — and what that looks like
    depends entirely on `slots[0]`. On a new map every slot holds limestone, so
    it is ground nobody chose; after fill_terrain(asset=grass) it is grass. The
    weights cannot tell those apart, which is why `slots` is reported.
    paint_terrain(slot=0) is accepted by the engine but never raises slot 0's
    weight; fill_terrain(slot=0) replaces the base instead.

    Slots 4-7 live in a second splat image, reported as weights2. All eight
    weights are one blend: painting any slot takes weight from the other
    seven. A slot 4-7 needs a texture (set_terrain_slot) before it is painted.

    This is the only way to check terrain without a screenshot — use it to
    confirm a fill or paint landed where you meant, and to see what ground you
    inherited on a map you did not build.

    Use `render` for ground that reads wrong.
    """
    if rect is not None:
        require_rect(rect)
    params: dict = {"samples": samples}
    if rect is not None:
        params["rect"] = rect
    if render:
        params["render"] = True
        if at is not None:
            require_points([at], minimum=1)
            params["at"] = at
    return bridge.request("get_terrain", **params)


@tool()
def set_terrain_slot(
    asset: Annotated[
        str, Field(description="A Terrain asset path from list_assets(category='Terrain').")
    ],
    slot: Annotated[
        int,
        Field(
            description=(
                "Terrain slot to assign, 0 to 7 (default 0); slot 0 is the base and"
                " slots 4-7 are expanded automatically."
            )
        ),
    ] = 0,
) -> dict:
    """Assign a Terrain texture to one of the level's eight terrain slots (0-7).

    Replaces whatever texture the slot held, so ground already painted with that
    slot changes look at once; the painted weights do not move. Slot 0 is the
    base that shows wherever slots 1-3 leave ground unclaimed. Slots 4-7 are
    expanded on demand: assigning to one switches the level to the eight-slot
    blend, and they must hold a texture before they can be painted.

    It paints nothing itself. Use it to prepare a slot for paint_terrain,
    paint_path or fill_region; to set the base ground use
    fill_terrain(asset=...), and to paint with a texture in one step pass
    asset= to fill_region, paint_terrain or paint_path, which assign it first.
    It is not undoable (the reply says undoable: false), so note what the slot
    held (get_terrain reports `slots`) before replacing it. Returns the slot.
    """
    require_choice(slot, list(range(8)), "slot")
    return bridge.request("set_terrain_slot", asset=asset, slot=slot)


@tool()
def fill_terrain(
    slot: Annotated[
        int,
        Field(
            description=(
                "Terrain slot 0 to 7 (default 0). Slot 0 is the base; slots 4-7 "
                "need a texture first (asset= or set_terrain_slot)."
            )
        ),
    ] = 0,
    asset: Annotated[
        str,
        Field(
            description=(
                "Terrain asset path to assign to the slot first; omit to use the "
                "slot's current texture."
            )
        ),
    ] = "",
) -> dict:
    """Flood-fill the whole current level with a terrain slot.

    If asset is given, it is assigned to the slot first.

    The usual first ground call is fill_terrain(asset=<base material>) on the
    default slot 0: that replaces the base under everything and leaves slots
    1-3 free for roads, yards and worn edges painted on top with fill_region.
    """
    require_choice(slot, list(range(8)), "slot")
    params: dict = {"slot": slot}
    if asset:
        params["asset"] = asset
    return bridge.request("fill_terrain", **params)


@tool()
def fill_region(
    rect: Annotated[
        list[float] | None,
        Field(description="[x, y, w, h] rectangle in woxels. Give rect or points, not both."),
    ] = None,
    points: Annotated[
        list[list[float]] | None,
        Field(
            max_length=2000,
            description=(
                "Polygon [[x, y], ...] in woxels, 3 to 2000 points; split a larger "
                "outline into polygons that share edges. Give rect or points, not "
                "both."
            ),
        ),
    ] = None,
    slot: Annotated[
        int,
        Field(
            description=(
                "Terrain slot 0 to 7 (default 0). Slot 0 is the base; slots 4-7 "
                "need a texture first (asset= or set_terrain_slot)."
            )
        ),
    ] = 0,
    asset: Annotated[
        str,
        Field(
            description=(
                "Terrain asset path to assign to the slot first; omit to use its current texture."
            )
        ),
    ] = "",
    rate: Annotated[
        float,
        Field(description="Paint strength 0 to 1 (default 1, fully replacing what is there)."),
    ] = 1.0,
) -> dict:
    """Fill only a region with a terrain slot (e.g. floor a single room), in woxel coords.

    Unlike fill_terrain (whole level), this paints inside a shape: give rect or
    points (a polygon of 3 to 2000 points). Split a larger outline into
    polygons that share edges; a shared edge paints each pixel once. Undoable
    via undo().
    """
    if points is not None:
        require_points(points, minimum=3)
    if rect is not None:
        require_rect(rect)
    require_choice(slot, list(range(8)), "slot")
    require_one_of(rect=rect, points=points)
    params: dict = {"slot": slot, "rate": rate}
    if rect is not None:
        params["rect"] = rect
    if points is not None:
        params["points"] = points
    if asset:
        params["asset"] = asset
    return bridge.request("fill_region", **params)


@tool()
def paint_terrain(
    slot: Annotated[
        int,
        Field(
            description=(
                "Terrain slot 0 to 7 (default 0). Slot 0 is the base; slots 4-7 "
                "need a texture first (asset= or set_terrain_slot)."
            )
        ),
    ] = 0,
    x: Annotated[
        float | None,
        Field(description="Brush centre X in woxels; omit x and y for the map center."),
    ] = None,
    y: Annotated[
        float | None,
        Field(description="Brush centre Y in woxels; omit x and y for the map center."),
    ] = None,
    radius: Annotated[
        float, Field(description="Brush radius in woxels (default 64), greater than 0.")
    ] = 64.0,
    rate: Annotated[
        float,
        Field(
            description=(
                "Peak strength 0 to 1 at the centre, falling off smoothly to the rim (default 1)."
            )
        ),
    ] = 1.0,
    asset: Annotated[
        str,
        Field(
            description=(
                "Terrain asset path to assign to the slot first; omit to use its current texture."
            )
        ),
    ] = "",
) -> dict:
    """Paint a soft circular terrain brush of a slot at a woxel position.

    Strokes blend because strength falls off smoothly to the rim. Without
    `asset`, set the slot's texture with set_terrain_slot. Undoable.
    For a hard-edged region instead of a brush, use fill_region.
    """
    require_finite(x, "x")
    require_finite(y, "y")
    require_positive(radius, "radius")
    require_finite(rate, "rate")
    require_choice(slot, list(range(8)), "slot")
    params: dict = {"slot": slot, "radius": radius, "rate": rate}
    if x is not None:
        params["x"] = x
    if y is not None:
        params["y"] = y
    if asset:
        params["asset"] = asset
    return bridge.request("paint_terrain", **params)


@tool()
def paint_path(
    points: Annotated[
        list[list[float]],
        Field(
            description=(
                "Corners [[x, y], ...] in woxels the stroke runs through, at least 2 points."
            )
        ),
    ],
    slot: Annotated[
        int,
        Field(
            description=(
                "Terrain slot 0 to 7 (default 0). Slot 0 is the base; slots 4-7 "
                "need a texture first (asset= or set_terrain_slot)."
            )
        ),
    ] = 0,
    radius: Annotated[
        float, Field(description="Half-width of the stroke in woxels (default 96).")
    ] = 96.0,
    rate: Annotated[
        float,
        Field(description="Peak strength 0 to 1 with a soft falloff to the edges (default 1)."),
    ] = 1.0,
    asset: Annotated[
        str,
        Field(
            description=(
                "A TERRAIN asset path (not a Paths one) to assign to the slot "
                "first; omit to use its current texture."
            )
        ),
    ] = "",
) -> dict:
    """Paint a continuous terrain stroke (a road/trail) along a polyline in one call.

    asset is a TERRAIN asset, not a Paths one — this paints ground, it does not
    lay a Paths element. Use draw_path for that.

    The bridge rasterizes a uniform ribbon of constant width by measuring each
    pixel's distance to the nearest segment, so the route comes out smooth with
    clean edges — no gaps or double-painted overlaps. Prefer this over stamping
    many paint_terrain dabs for any line/road.

    Without `asset`, set the slot's texture with set_terrain_slot. Undoable.
    """
    require_points(points, minimum=2)
    require_choice(slot, list(range(8)), "slot")
    params = {"points": points, "slot": slot, "radius": radius, "rate": rate}
    if asset:
        params["asset"] = asset
    return bridge.request("paint_path", **params)


@tool()
def get_cave() -> dict:
    """Read the selected level's cave floor/entrance cell counts and actual colours.

    Read-only. Returns the level id, `bitmap_size`, `cell_size_woxels`,
    `floor_cells`, `entrance_cells`, and `ground_color` and `wall_color` as
    '#rrggbb'. Use it to check what dig_cave, clear_caves or set_cave_entrance
    did (a cell count in place of a screenshot) and to read tints before
    changing them. It refuses a level with no cave mesh.

    Entrances are a separate blast mask that removes rocky borders; they do not
    carve floor. Counts describe bitmap cells, not distinct rooms or openings.
    """
    return bridge.request("get_cave")


@tool()
def set_cave_entrance(
    x: Annotated[
        float, Field(description="Centre X in woxels, at an existing cave edge and inside the map.")
    ],
    y: Annotated[
        float, Field(description="Centre Y in woxels, at an existing cave edge and inside the map.")
    ],
    radius: Annotated[
        float,
        Field(
            description=(
                "Half-width in woxels, greater than 0 and at most 2048 (default "
                "256); rounded to cave cells."
            )
        ),
    ] = 256.0,
    open: Annotated[
        bool,
        Field(
            description=(
                "true (default) opens the border; false restores it by removing the blast mask."
            )
        ),
    ] = True,
) -> dict:
    """Open or restore a circular section of cave border, as one undoable edit.

    Place the centre at an existing cave edge in woxels. radius is the half-width
    (0 < radius <= 2048), rounded to cave cells. open=False removes the blast
    mask, restoring the border; neither mode digs or fills cave floor. Dig the
    approach first with dig_cave, then inspect a screenshot of the mouth.
    The edit belongs to the selected level. Undo requires that same level and
    unchanged bitmap dimensions. Returns the actual number of changed cells.
    """
    require_finite(x, "x")
    require_finite(y, "y")
    require_positive(radius, "radius")
    if radius > 2048:
        raise ValidationError("radius must be at most 2048 woxels")
    return bridge.request("set_cave_entrance", x=x, y=y, radius=radius, open=open)


@tool()
def dig_cave(
    points: Annotated[
        list[list[float]],
        Field(
            description=(
                "Path [[x, y], ...] in woxels, at least 1 point; one point digs a "
                "chamber, several a connected tunnel."
            )
        ),
    ],
    radius: Annotated[
        float, Field(description="Half-width in woxels (default 256, about a tile).")
    ] = 256.0,
    dig: Annotated[
        bool, Field(description="true (default) carves open cave; false fills it back to rock.")
    ] = True,
    ground_color: Annotated[
        str,
        Field(description=("'#rrggbb' hex colour for the cave floor; empty leaves it unchanged.")),
    ] = "",
    wall_color: Annotated[
        str, Field(description="'#rrggbb' hex colour for the cave wall; empty leaves it unchanged.")
    ] = "",
    texture: Annotated[
        str, Field(description="Caves floor asset path, from list_assets(category='Caves').")
    ] = "",
) -> dict:
    """Carve a cave along a path with the Cave Brush (the dig/blast tool).

    Dungeondraft caves are a separate layer: you dig open floor out of solid
    rock, and DD auto-generates the rocky wall border + debris around the opening.

    A single point digs one circular chamber; multiple points dig a connected
    tunnel (rasterized as a constant-width ribbon, like paint_path). The mesh
    rebuilds automatically.
    """
    # One point is a single circular chamber — documented three lines above,
    # implemented in the mod, and broken by requiring two.
    require_points(points, minimum=1)
    require_hex_color(ground_color, "ground_color")
    require_hex_color(wall_color, "wall_color")
    params = {"points": points, "radius": radius, "dig": dig}
    if ground_color:
        params["ground_color"] = ground_color
    if wall_color:
        params["wall_color"] = wall_color
    if texture:
        params["texture"] = texture
    return bridge.request("dig_cave", **params)


@tool()
def add_water(
    rect: Annotated[
        list[float] | None,
        Field(
            description=(
                "[x, y, w, h] rectangle in woxels, for a pool. Give rect or points, not both."
            )
        ),
    ] = None,
    points: Annotated[
        list[list[float]] | None,
        Field(
            description=(
                "Shoreline outline [[x, y], ...] in woxels, at least 3 points; it "
                "closes automatically. Give rect or points, not both."
            )
        ),
    ] = None,
    invert: Annotated[
        bool,
        Field(description=("Erase water inside the outline instead of adding it (default false).")),
    ] = False,
) -> dict:
    """Add a body of water — a pond, pool, river bend, moat, or flooded room.

    Water is a polygon layer, not a brush stroke: you give it a closed outline
    (rect or points) and the whole enclosed area becomes water. It is a layer,
    not an object, so there is nothing to select and delete: `invert` is how you
    take a pond back or cut an island out of one.

    Call it repeatedly to build up several separate bodies of water. When the
    level's existing water shares one style (set_water_style), new water takes
    it too and the response says `matched_level_style`.
    """
    return bridge.request("add_water", **_shape_params(rect, points, invert))


@tool()
def set_ambient_light(
    color: Annotated[str, Field(description="'#rrggbb' ambient light colour for the whole map.")],
) -> dict:
    """Set the map's ambient light colour — the single biggest lever on mood.

    A cold blue-grey reads as night or a dungeon; warm amber reads as lamplight
    or dusk; a neutral grey lets the placed sources carry the colour. A fresh
    map's white is flat glare rather than daylight, so decide rather than leave
    it. Whatever you pick, look at a render afterwards: the mood is yours, but
    every zone that hosts play has to read at the table. This is map-wide, not
    a placed light source (use add_light for those).

    It is also functional, not just cosmetic: Universal VTT exports carry
    lighting into Foundry and similar tools, so this affects the map at its
    destination.
    """
    require_hex_color(color, "color")
    if not color:
        raise ValidationError("color is required")
    return bridge.request("set_ambient_light", color=color)


@tool()
def list_prefabs(
    set: Annotated[
        str,
        Field(
            description=(
                "Prefab set to switch to before listing (see `sets` in the "
                "response); omit to list the current one."
            )
        ),
    ] = "",
) -> dict:
    """List Dungeondraft's pre-composed prefabs — furnished groups, ready to place.

    Prefabs are whole assemblies rather than single objects: a market stall, a
    set of tavern tables, a stack of crates, a well. Placing one is usually far
    better than composing the same thing from a dozen `place_object` calls, and
    it looks composed because a human composed it.

    Returns the available `sets`, the `current_set`, and the `prefabs` in it.
    """
    params = {"set": set} if set else {}
    return bridge.request("list_prefabs", **params)


@tool()
def place_prefab(
    name: Annotated[str, Field(description="Exact prefab name from list_prefabs.")],
    set: Annotated[
        str, Field(description="Prefab set to switch to first; omit to use the current one.")
    ] = "",
    x: Annotated[
        float | None,
        Field(
            description=(
                "X woxel to centre the prefab on; pass x and y together. Without "
                "them it lands where its author saved it."
            )
        ),
    ] = None,
    y: Annotated[
        float | None, Field(description="Y woxel to centre the prefab on; pass x and y together.")
    ] = None,
    rotation: Annotated[
        float, Field(description="Degrees to turn the whole prefab about its centre (default 0).")
    ] = 0.0,
    snap: Annotated[
        str,
        Field(
            description=(
                "Snap for the centre x, y. 'none' places exactly as given; 'grid' "
                "snaps to the grid; 'auto' follows the user's Custom Snap grid. "
                "Omit to use their Placements setting. See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Place one of Dungeondraft's pre-composed prefabs by name.

    Call list_prefabs first to see what exists — names must match exactly.

    Reach for this before hand-composing a common furnished unit. A tavern's
    tables, a market stall, a smithing setup or a well already exist as prefabs
    and will look better assembled than placed piece by piece.

    ALWAYS pass x and y. A prefab otherwise lands wherever its author saved it,
    usually near the map's top-left corner. With x and y the prefab's centre
    lands there, and `placement` in the response reports what moved. If it
    still lands wrong, undo() removes the whole prefab in one step while it is
    the latest operation.

    Placement transforms walls with their mounted portals, paths, roofs,
    patterns, objects, lights, freestanding portals, and text anchors (labels
    stay upright). Cave-generated walls and unsupported elements are listed
    in placement.skipped with reasons in placement.unsupported. Inspect those
    and the footprint before repeating. To shift or rotate the group afterwards,
    use move_elements with the returned ids — one call, one undo step.
    """
    if not name:
        raise ValidationError("name is required; call list_prefabs first")
    if (x is None) != (y is None):
        raise ValidationError("pass both x and y, or neither")
    require_finite(x, "x")
    require_finite(y, "y")
    require_finite(rotation, "rotation")
    grid, snap_info = _snap_grid(snap, snapping.VANILLA_TILE)
    x, y = _snap_xy(grid, x, y)
    params: dict = {"name": name}
    if set:
        params["set"] = set
    if x is not None and y is not None:
        params["x"] = x
        params["y"] = y
    if rotation:
        params["rotation"] = rotation
    return _with_snap(bridge.request("place_prefab", **params), snap_info)


@tool()
def list_tool_controls(
    tool: Annotated[
        str,
        Field(
            description=(
                "Dungeondraft tool name, e.g. 'SelectTool', 'PrefabTool', "
                "'FloorShapeTool', 'MaterialBrush', 'MapSettings', 'Environment', "
                "'LightTool', 'TraceImage'."
            )
        ),
    ],
) -> dict:
    """List a Dungeondraft tool's UI controls — its real, operable surface.

    Every tool exposes its buttons, dropdowns, toggles and colour pickers as
    named controls. This shows their ids and types, which is what `tool_action`
    and `set_tool_option` operate on.
    """
    if not tool:
        raise ValidationError("tool is required")
    return bridge.request("list_tool_controls", tool=tool)


@tool()
def tool_action(
    tool: Annotated[
        str, Field(description="Dungeondraft tool name, e.g. 'SelectTool'; see list_tool_controls.")
    ],
    control: Annotated[
        str,
        Field(
            description=(
                "Id of the button control to press (e.g. 'Copy', 'Mirror', 'Delete'"
                " on SelectTool), from list_tool_controls."
            )
        ),
    ],
) -> dict:
    """Press a button control on a Dungeondraft tool.

    This is the escape hatch for capabilities with no dedicated tool. Notably
    SelectTool's batch operations, which act on the current selection (use
    select_elements first): 'Copy', 'Paste', 'Mirror', 'Lock', 'Separate',
    'Merge Walls', 'Make Prefab', 'Delete'.

    Prefer a purpose-built tool where one exists — they validate input and
    return ids. Call list_tool_controls to see what a tool offers.

    Buttons that need a selection will report being disabled rather than
    silently doing nothing.

    Merge Walls can join compatible manual walls (draw_wall type=1). Walls
    with mounted doors/windows are refused because native merging deletes
    portals on absorbed walls. Generic actions do not enter bridge undo history.
    """
    if not tool or not control:
        raise ValidationError("tool and control are both required")
    return bridge.request("tool_action", tool=tool, control=control)


@tool()
def set_tool_option(
    tool: Annotated[
        str,
        Field(
            description=("Dungeondraft tool name, e.g. 'FloorShapeTool'; see list_tool_controls.")
        ),
    ],
    control: Annotated[
        str, Field(description="Id of the control to set, from list_tool_controls.")
    ],
    item: Annotated[
        str,
        Field(
            description=(
                "Visible text of an entry in an OptionButton or ItemList. Pass "
                "exactly one of item, item_index, item_metadata, color, pressed or "
                "value."
            )
        ),
    ] = "",
    color: Annotated[str, Field(description="'#rrggbb' for a colour picker control.")] = "",
    pressed: Annotated[
        bool | None,
        Field(description="true or false for a toggle control, e.g. 'Bevel' or 'Shadow'."),
    ] = None,
    value: Annotated[float | None, Field(description="A number for a slider control.")] = None,
    item_index: Annotated[
        int | None,
        Field(
            description=(
                "Position of an entry, for menus with blank labels such as texture selectors."
            )
        ),
    ] = None,
    item_metadata: Annotated[
        str,
        Field(
            description=(
                "Substring of an entry's metadata; a texture entry holds its asset "
                "path there, so this picks a texture by path."
            )
        ),
    ] = "",
) -> dict:
    """Set a value on a Dungeondraft tool's control.

    Pass exactly one of:
      item          text of an entry in an OptionButton or ItemList, by its
                    visible name
      item_index    that entry's POSITION instead. Texture selectors and
                    FloorShapeTool's SmartTileId have blank labels, so they
                    cannot be named by text at all
      item_metadata substring of an entry's metadata. A texture menu item holds
                    its ASSET PATH there, so this picks a texture by path —
                    which is usually what you actually mean
      color         '#rrggbb' for a colour picker. Some colour controls wrap the
                    picker in a container; this reaches through it
      pressed       true/false for a toggle, e.g. 'Bevel', 'Shadow'
      value         a number for a slider

    Call list_tool_controls first — control ids and types vary per tool, and the
    value kind must match the control.

    This is the DIAGNOSTIC surface, for controls with no typed tool of their
    own. Where a typed tool exists, use it: it validates, reads its result back
    and is undoable, none of which this is.
    """
    given = [
        x for x in (item, color, pressed, value, item_index, item_metadata) if x not in ("", None)
    ]
    if len(given) != 1:
        raise ValidationError(
            "pass exactly one of item, item_index, item_metadata, color, pressed or value"
        )
    if color:
        require_hex_color(color, "color")
    params: dict = {"tool": tool, "control": control}
    if item:
        params["item"] = item
    if color:
        params["color"] = color
    if pressed is not None:
        params["pressed"] = pressed
    if value is not None:
        params["value"] = value
    if item_index is not None:
        params["item_index"] = item_index
    if item_metadata:
        params["item_metadata"] = item_metadata
    return bridge.request("set_tool_option", **params)


@tool()
def save_map(
    filename: Annotated[
        str,
        Field(
            description=(
                "Bare name (.dungeondraft_map is added) written into the save "
                "directory; omit to save over the open map. A never-saved map needs"
                " one."
            )
        ),
    ] = "",
    overwrite: Annotated[
        bool,
        Field(
            description=(
                "Replace an existing file that is not the open map (default false);"
                " only when the user asked to."
            )
        ),
    ] = False,
    wait: Annotated[
        bool,
        Field(
            description=(
                "Wait until Dungeondraft reports it finished writing this path "
                "(default true); false returns once the save starts."
            )
        ),
    ] = True,
) -> dict:
    """Save the map. Use this often — it is how work survives a crash.

    filename: a bare name (".dungeondraft_map" is added if missing), written
      into the configured save directory — see get_save_directory. Omit it to
      save over the map already open.

    The map you have open can always be overwritten; that is the point, and it
    is how you check in progress as you go. A file that EXISTS and is not your
    open map is refused, so a plausible-sounding name cannot destroy someone
    else's map. Pass overwrite=True only when the user has actually asked to
    replace that file.

    A map that has never been saved has no path, so saving it needs a filename:
    without one Dungeondraft opens a modal Save As dialog, and a modal freezes
    this bridge until a human closes it.

    Writing is asynchronous, so by default this waits until Dungeondraft
    reports it finished writing THIS path and returns `completed: true`. While
    a save is in flight Dungeondraft DROPS edits from the file, so the bridge
    refuses to change the map until it lands.

    `completed: false` means the save did not confirm in time. It is probably
    still running: read `note`, poll get_status, and do NOT call save_map
    again — a second write of the same file is the one thing that cannot help.

    wait=False returns as soon as the save starts, for a caller that tracks
    `saving.in_flight` itself.

    If Dungeondraft does not start a save at all, this raises instead of
    replying. Read the message, because the two causes need opposite action:
    busy (retry in a few seconds), or wedged after a save crashed inside
    Dungeondraft — then nothing can be written this session, a restart is the
    only way out and it loses unsaved work, so stop building and tell the user.
    Any edit made while a save is unfinished also carries a `save_warning`.
    """
    params: dict = {"overwrite": overwrite}
    if filename:
        name = require_bare_filename(filename)
        if not name.lower().endswith(".dungeondraft_map"):
            require_bare_filename(f"{name}.dungeondraft_map")
        params["filename"] = name
    # Read the counter BEFORE saving: an autosave firing during the wait also
    # raises saves_seen, so the number this save has to beat is the one that
    # was true when it started.
    saves_before = -1
    saving: int | None = None
    if wait:
        status = bridge.request("get_status")
        saves_before = int((status.get("saving") or {}).get("saves_seen", 0))
        saving = status.get("bridge_instance")
    started = bridge.request("save_map", **params)
    if not wait or started.get("started") is False:
        return started
    replaced = _replaced(saving, bridge.last_instance)
    if replaced:
        # The user opened another map between the two calls and the save went
        # to it. That bridge counts its own saves, from zero.
        saves_before, saving = 0, bridge.last_instance
    settled = _wait_for_save(
        expected_path=str(started.get("path") or ""),
        saves_before=saves_before,
        strict=False,
        instance=saving,
    )
    reply = {**started, **settled, "in_flight": bool(settled.get("in_flight"))}
    if replaced:
        reply["map_replaced"] = True
        reply["map_replaced_note"] = (
            "another map was opened in Dungeondraft just before this save, so THAT map "
            f"was saved ({started.get('path') or 'its own file'}); the map open before it "
            "was not saved by this call. Tell the user, and check get_status before editing."
        )
    return reply


@tool()
def get_save_directory() -> dict:
    """Where save_map writes, and whether that directory exists.

    `configured` is the user's setting (may be empty); `effective` is what will
    actually be used, and `exists` describes THAT one. With no setting, it is a
    `battlemap-mcp` folder inside Dungeondraft's own map directory — created
    on demand, so this works with no setup and keeps generated maps separate
    from hand-made ones.

    `configured_missing` means the setting points at a directory that is gone.
    Saving falls back to the default rather than failing, and `note` says so;
    clear the setting with set_save_directory("") or point it somewhere real.
    """
    return bridge.request("get_save_directory")


@tool()
def set_save_directory(
    path: Annotated[
        str,
        Field(
            description=(
                "Absolute path of an existing directory for save_map to write into;"
                " '' clears the setting."
            )
        ),
    ],
) -> dict:
    """Set the directory save_map writes into. Pass "" to clear it.

    Persisted per install, so it survives restarts — a directory inside a
    temporary folder keeps being the answer long after the folder is gone.
    The directory must already exist; this will not create one. If it
    disappears later, saving falls back to Dungeondraft's own map directory
    and both get_save_directory and the save reply say so.
    """
    return bridge.request("set_save_directory", path=path)


class UnsavedEditsError(BridgeCommandError):
    """open_map was refused: the open map has bridge edits since its last save."""


UNSAVED_ADVICE = (
    "This is the user's decision, not yours: tell them those edits would be "
    "lost. Call save_map first to keep them, or call open_map again with "
    "discard_unsaved=true only if the user agrees to lose them."
)


def _send_open(path: str, discard_unsaved: bool = False) -> dict:
    """Ask the bridge to open `path`; never discard unsaved edits unasked.

    The bridge refuses while the open map has edits made through it since the
    last finished save, unless `discard_unsaved` is sent. That refusal comes
    back as UnsavedEditsError with what to do next; nothing is saved or
    discarded here.
    """
    params: dict[str, Any] = {"path": path}
    if discard_unsaved:
        params["discard_unsaved"] = True
    try:
        return bridge.request("open_map", **params)
    except BridgeCommandError as exc:
        if "discard_unsaved" not in str(exc):
            raise
        raise UnsavedEditsError(f"{exc} {UNSAVED_ADVICE}", cmd=exc.cmd, params=exc.params) from exc


@tool()
def open_map(
    path: Annotated[str, Field(description="Absolute path to a .dungeondraft_map file.")],
    wait: Annotated[
        bool,
        Field(
            description=(
                "Wait until Dungeondraft reports that map open (default true); "
                "false returns once the command is accepted."
            )
        ),
    ] = True,
    discard_unsaved: Annotated[
        bool,
        Field(
            description=(
                "Open even though edits made through the bridge are unsaved, losing"
                " them (default false); only with the user's agreement."
            )
        ),
    ] = False,
) -> dict:
    """Open a .dungeondraft_map file, replacing whatever is currently open.

    Refused while the open map has edits made through the bridge since its
    last save; the error says so. Then save_map first, or, only after the user
    agrees to lose those edits, pass discard_unsaved=true. Edits made by hand
    in Dungeondraft are not counted, so ask before opening over their work.

    Loading is asynchronous AND it restarts the bridge: mods load after the map
    does, so the bridge briefly stops answering and can come back on another
    port. By default this waits until the map Dungeondraft reports open is the
    one you asked for, and returns its size and level.

    `opened: false` means that had not happened in time. The load may still be
    running: read `note` and poll get_status rather than opening again.

    """
    if not path:
        raise ValidationError("path is required")
    # A bridge that names itself on every reply makes the reading before the
    # open unnecessary: the open's own reply says which instance to outlast.
    before = _status_before_open() if wait and not bridge.reports_instance else {}
    accepted = _send_open(path, discard_unsaved)
    _forget_scattered()
    if not wait:
        return accepted
    return {**accepted, **_wait_for_map(path, previous=_opened_by(before))}


def _status_before_open() -> dict:
    """The bridge answering now, so the wait can tell its replacement apart."""
    try:
        return bridge.request("get_status")
    except DungeondraftMCPError:
        # Unreachable or untrusted alike: open_map's own request says which.
        return {}


def _opened_by(before: dict) -> dict:
    """`before`, or the instance that just accepted an open, when it said.

    The accepting reply is the better witness: a map the user opened between
    an earlier reading and the open would otherwise pass for the new one.
    """
    accepted_by = bridge.last_instance
    return before if accepted_by is None else {**before, "bridge_instance": accepted_by}


def _replaced(pinned: int | None, now: int | None) -> bool:
    """Did a different bridge instance answer than the one `pinned` names?

    Every map load and mod reload starts a new instance. Unknown on either
    side (a bridge older than 1.5.0 reports it only in ping and get_status)
    is never a change.
    """
    return pinned is not None and now is not None and now != pinned


def _is_fresh_instance(status: dict, previous: dict) -> bool:
    """Did this reading come from the bridge that the new map started?

    Every map load starts a new bridge instance, and for a moment the old one
    still answers with the NEW map_file but the OLD map's counts and size —
    twice measured building live test fixtures (2026-09-20): a blank map reported
    `walls: 7`, and later 50 objects and 9 portals, while get_status a moment
    later showed zeros. So the file path cannot settle it. The instance can.
    """
    was, now = previous.get("bridge_instance"), status.get("bridge_instance")
    if was is not None and now is not None:
        return _replaced(was, now)
    # A bridge too old to report its instance: a freshly loaded one has made no
    # edits, so a reading that carries history belongs to the one being replaced.
    return not (status.get("undo_depth") or status.get("redo_depth"))


def _same_map_file(reported: str, requested: str) -> bool:
    """Is the open map the file that was asked for?

    `map_open: true` on its own still describes the PREVIOUS map for as long as
    the new one is loading, so identity is what settles it. Compared as resolved
    paths, falling back to the file name when a path cannot be resolved (the two
    sides are the same machine, but not necessarily the same spelling of it).
    """
    if not reported:
        return False
    try:
        return Path(reported).resolve() == Path(requested).resolve()
    except OSError:
        return Path(reported).name == Path(requested).name


def _wait_for_map(path: str, timeout: float = 60.0, previous: dict | None = None) -> dict:
    """Block until the requested map is open in a NEW bridge instance.

    Tolerates the reconnect. `previous` is the status read before the open was
    sent; see _is_fresh_instance for why the path alone is not enough.
    """
    previous = previous or {}
    deadline = time.monotonic() + timeout
    status: dict = {}
    unreachable: str = ""
    while time.monotonic() < deadline:
        try:
            # Unpinned, as in _wait_for_save: the new map's bridge answers this.
            with bridge.pinned(None):
                status = bridge.request("get_status")
        except BridgeUnavailableError as exc:
            # Expected: the bridge goes away with the old map and comes back
            # with the new one, possibly on another port. BridgeClient
            # re-resolves the port on a connect failure.
            unreachable = str(exc)
        else:
            unreachable = ""
            if (
                status.get("map_open")
                and _same_map_file(map_file_path(status), path)
                and _is_fresh_instance(status, previous)
            ):
                return {
                    "opened": True,
                    "map_file": map_file_path(status),
                    "map_size_woxels": status.get("map_size_woxels"),
                    "map_center": status.get("map_center"),
                    "level_id": status.get("level_id"),
                    "counts": status.get("counts"),
                }
        time.sleep(0.5)
    return {
        "opened": False,
        "map_file": map_file_path(status),
        "note": (
            f"{path} was not the open map after {timeout:.0f}s"
            + (f"; the bridge was unreachable ({unreachable})" if unreachable else "")
            + ". Dungeondraft may still be loading it, or may have refused the file. "
            "Poll get_status rather than opening it again, and check the map is not "
            "waiting on a dialog."
        ),
    }


@tool()
def clear_caves() -> dict:
    """Wipe the entire cave layer back to solid rock.

    Removes all carved caves at once (the whole cave system), rebuilding the
    mesh. Undoable like dig_cave. Use this instead of filling regions back with
    dig_cave(dig=False) when you want to reset all caves.
    """
    return bridge.request("clear_caves")


# --------------------------------------------------------------------------
# Modify / delete
# --------------------------------------------------------------------------


@tool()
def move_element(
    id: Annotated[
        int, Field(description="Id of the element to move, from a create call or list_elements.")
    ],
    x: Annotated[float, Field(description="Destination X in woxels (256 per tile).")],
    y: Annotated[float, Field(description="Destination Y in woxels (256 per tile, y grows down).")],
    snap: Annotated[
        str,
        Field(
            description=(
                "'none', 'grid' or 'auto', applied to the destination. Omit to use "
                "the user's Placements setting. See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Move any element (object, wall, light, path, portal, roof, text) by id.

    x, y are the destination, in woxels. Undoable: one undo() restores the old
    position while it is the latest operation. To move several elements
    together, or rotate them, use move_elements (one call, one undo step). A
    wall is moved by rewriting its points, and a door mounted on a wall cannot
    be moved on its own. Detail placed by scatter_objects stays loose unless you
    pass snap. Returns the element's new position.
    """
    require_finite(x, "x")
    require_finite(y, "y")
    grid, snap_info = _move_snap(snap, [id], snapping.VANILLA_TILE)
    x, y = _snap_xy(grid, x, y)
    return _with_snap(bridge.request("move_element", id=id, x=x, y=y), snap_info)


MOVE_ELEMENTS_LIMIT = 1000


@tool()
def move_elements(
    ids: Annotated[
        list[int],
        Field(
            max_length=MOVE_ELEMENTS_LIMIT,
            description=(
                f"Element ids to move, up to {MOVE_ELEMENTS_LIMIT}; duplicates move once."
            ),
        ),
    ],
    dx: Annotated[float, Field(description="Offset along x in woxels (256 per tile).")],
    dy: Annotated[
        float, Field(description="Offset along y in woxels (256 per tile, y grows down).")
    ],
    rotation: Annotated[
        float,
        Field(
            description=(
                "Degrees to rotate the group about its bounding-box centre, or "
                "about pivot_x/pivot_y (default 0)."
            )
        ),
    ] = 0.0,
    pivot_x: Annotated[
        float | None, Field(description="X woxel of the rotation pivot; pass with pivot_y.")
    ] = None,
    pivot_y: Annotated[
        float | None, Field(description="Y woxel of the rotation pivot; pass with pivot_x.")
    ] = None,
    snap: Annotated[
        str,
        Field(
            description=(
                "'none', 'grid' or 'auto': rounds dx, dy to whole grid steps. Omit "
                "to use the user's Placements setting. See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Move many elements by the same offset, in one call and ONE undo step.

    Use it for anything that moves as a group: a prefab (its `ids` come back
    from place_prefab), a scattered cluster, a furnished corner. Moving them one
    at a time costs a call and an undo slot each.

    Rotation turns the group about its geometry's bounding-box centre, or about
    pivot_x/pivot_y when both are supplied; translation follows.
    Walls keep their saved geometry and carry mounted doors/windows with them.
    Duplicate ids move once. Text anchors move while labels stay upright.
    Cave-generated walls and mounted portals without their wall are reported
    in `unsupported`, with reasons. Returns `moved`, `missing`, `unsupported`,
    the applied offset/rotation and pivot. Inspect these before repeating a prefab.
    A group of only scatter_objects detail stays loose unless you pass snap.
    """
    if not ids:
        raise ValidationError("ids must not be empty")
    if len(ids) > MOVE_ELEMENTS_LIMIT:
        raise ValidationError(f"ids is capped at {MOVE_ELEMENTS_LIMIT} per call")
    for field, value in [
        ("dx", dx),
        ("dy", dy),
        ("rotation", rotation),
        ("pivot_x", pivot_x),
        ("pivot_y", pivot_y),
    ]:
        require_finite(value, field)
    if (pivot_x is None) != (pivot_y is None):
        raise ValidationError("provide both pivot_x and pivot_y")
    grid, snap_info = _move_snap(snap, list(ids), snapping.VANILLA_TILE)
    dx, dy = _snap_delta(grid, dx, dy)
    params: dict = {"ids": list(ids), "dx": dx, "dy": dy}
    if rotation:
        params["rotation"] = rotation
    if pivot_x is not None:
        params["pivot_x"] = pivot_x
        params["pivot_y"] = pivot_y
    return _with_snap(bridge.request("move_elements", **params), snap_info)


@tool()
def modify_object(
    id: Annotated[int, Field(description="Id of the object, light or text to change.")],
    scale: Annotated[
        float | None, Field(description="New size multiplier, greater than 0.")
    ] = None,
    rotation: Annotated[float | None, Field(description="New rotation in degrees.")] = None,
    color: Annotated[
        str,
        Field(
            description=(
                "'#rrggbb' for a light or a text. Refused for an object: its colour is "
                "baked at placement."
            )
        ),
    ] = "",
    modulate: Annotated[
        str,
        Field(
            description=(
                "Refused for any nonempty value, because the tint does not survive saving."
            )
        ),
    ] = "",
    shadow: Annotated[
        bool | None, Field(description="Whether the object draws its shadow.")
    ] = None,
    layer: Annotated[
        int | None,
        Field(
            description=(
                "Layer VALUE, a multiple of 100 from -500 to 900 (also 1100 with "
                "the Unofficial Patch), not a menu index. Higher draws above."
            )
        ),
    ] = None,
    block_light: Annotated[
        bool | None, Field(description="Whether the object stops light passing through it.")
    ] = None,
    energy: Annotated[float | None, Field(description="Lights only: new brightness.")] = None,
    range: Annotated[
        float | None, Field(description="Lights only: new reach, in the units add_light uses.")
    ] = None,
    shadows: Annotated[
        bool | None, Field(description="Lights only: whether the light casts shadows.")
    ] = None,
    text: Annotated[str | None, Field(description="Texts only: new wording, not empty.")] = None,
    size: Annotated[
        int | None, Field(ge=1, le=512, description="Texts only: font size in points, 1 to 512.")
    ] = None,
    font: Annotated[str | None, Field(description="Texts only: a Dungeondraft font name.")] = None,
) -> dict:
    """Modify an existing object's scale, rotation (degrees), color, shadow
    and/or light-blocking by id.

    block_light: whether this object STOPS light passing through it. A drawn
      shadow and a light block are different things — a crate stack with a
      shadow but no block still lets a lantern light the room through it. Set
      it on anything solid enough to stand behind: crates, bookcases, screens,
      a wagon. get_element reports it back.

    color is REFUSED: colour is baked at placement and cannot be changed
    afterwards, here or in Dungeondraft's own UI. Set it in place_object.

    `modulate` is refused too: the tint does not survive saving and reopening.
    Unlike colour, `layer` IS changeable after placement, and it is how a map
    built before layers were assigned correctly gets repaired.

    A LIGHT takes color, energy, range and shadows (as add_light), and they do
    change after placement; nothing else applies to it.

    A TEXT takes text, size, color and font (as add_text); move it with
    move_element. One undo step restores all four.
    """
    if scale is not None:
        require_positive(scale, "scale")
    require_finite(rotation, "rotation")
    require_hex_color(color, "color")
    require_finite(energy, "energy")
    require_finite(range, "range")
    require_hex_color(modulate, "modulate")
    if modulate:
        raise ValidationError(
            "modulate is unavailable because Dungeondraft does not preserve it when saving "
            "and reopening. No changes were made."
        )
    if layer is not None:
        require_choice(layer, OBJECT_LAYERS, "layer")
    params: dict = {"id": id}
    if scale is not None:
        params["scale"] = scale
    if rotation is not None:
        params["rotation"] = rotation
    if color:
        params["color"] = color
    if shadow is not None:
        params["shadow"] = shadow
    if layer is not None:
        params["layer"] = layer
    if block_light is not None:
        params["block_light"] = block_light
    if energy is not None:
        params["energy"] = energy
    if range is not None:
        params["range"] = range / EDITOR_RANGE_PER_SCALE
    if shadows is not None:
        params["shadows"] = shadows
    if text is not None:
        if not text.strip():
            raise ValidationError("text must not be empty: an empty label is invisible")
        params["text"] = text
    if size is not None:
        if isinstance(size, bool) or not 1 <= size <= 512:
            raise ValidationError("size must be a font size from 1 to 512")
        params["size"] = size
    if font is not None:
        if not font:
            raise ValidationError("font must be a font name")
        params["font"] = font
    return _light_in_editor_units(bridge.request("modify_object", **params))


def _require_element_ids(ids: list[int]) -> None:
    """One batch of element ids: 1 to BATCH_LIMIT nonnegative integers."""
    if not ids or len(ids) > BATCH_LIMIT:
        raise ValidationError(f"ids must list 1 to {BATCH_LIMIT} elements")
    for ident in ids:
        if isinstance(ident, bool) or not isinstance(ident, int) or ident < 0:
            raise ValidationError(f"element ids must be nonnegative integers, got {ident!r}")


@tool()
def set_soft_shadow(
    ids: Annotated[
        list[int],
        Field(
            max_length=BATCH_LIMIT,
            description=f"Ids of the objects, walls or paths to change, up to {BATCH_LIMIT}.",
        ),
    ],
    enabled: Annotated[
        bool,
        Field(
            description=(
                "false removes the shadow; true (default) adds or keeps it, "
                "starting from the mod's defaults for that kind."
            )
        ),
    ] = True,
    opacity: Annotated[
        float | None,
        Field(
            ge=0,
            le=2,
            description=(
                "Shadow opacity, 0 to 2 (above 1 darkens the blurred edge); omit to keep it."
            ),
        ),
    ] = None,
    offset: Annotated[
        list[float] | None,
        Field(
            min_length=2,
            max_length=2,
            description="[x, y] woxels the shadow falls by; a modest 20 to 60 reads well.",
        ),
    ] = None,
    color: Annotated[str | None, Field(description="'#rrggbb' shadow colour.")] = None,
    settings: Annotated[
        dict[str, Any] | None,
        Field(
            description=(
                "Other keys of that element's shadow, such as blur for objects or "
                "softness and spread for walls and paths; unknown keys are refused."
            )
        ),
    ] = None,
) -> dict:
    """Add, change or remove Moulk's Soft Shadows on objects, walls and paths.

    Needs the Soft Shadows mod (ping reports soft_shadows); refused without
    it. One undo step for all ids; all are checked before any changes.
    An element without a shadow starts from the mod's current defaults for its
    kind; one with a shadow keeps its other settings. get_element(id) lists an
    element's soft_shadow keys once it has one, for `settings`. Prefer a modest
    offset (20-60) and opacity (0.4-0.8).
    """
    _require_element_ids(ids)
    if color is not None:
        require_hex_color(color, "color")
        if not color:  # "" means a default elsewhere; a shadow has none to name
            raise ValidationError("color must be '#rrggbb', got ''")
    if offset is not None:
        require_finite(offset[0], "offset[0]")
        require_finite(offset[1], "offset[1]")
    params: dict[str, Any] = {"ids": ids, "enabled": enabled}
    if opacity is not None:
        require_finite(opacity, "opacity")
        params["opacity"] = opacity
    if offset is not None:
        params["offset"] = list(offset)
    if color is not None:
        params["color"] = color
    if settings:
        params["settings"] = settings
    return bridge.request("set_soft_shadow", **params)


@tool()
def set_animated_door(
    ids: Annotated[
        list[int],
        Field(
            max_length=BATCH_LIMIT,
            description=(
                "Ids of objects or free-standing portals on the current level, up "
                f"to {BATCH_LIMIT}; a wall-mounted door cannot be one."
            ),
        ),
    ],
    enabled: Annotated[
        bool | None,
        Field(
            description=(
                "true declares a door, using the mod's defaults for anything not "
                "given; false removes it and takes no other setting."
            )
        ),
    ] = None,
    hinge: Annotated[
        str | None,
        Field(
            description=(
                "'a' or 'b': the end it turns on ('a' is the left or top edge of "
                "the unrotated image)."
            )
        ),
    ] = None,
    swing: Annotated[str | None, Field(description="'left' or 'right'.")] = None,
    axis: Annotated[
        str | None, Field(description="'width' or 'height': the image axis along the door.")
    ] = None,
    door_type: Annotated[str | None, Field(description="'door', 'secret' or 'window'.")] = None,
    animation: Annotated[
        str | None, Field(description="One of swing, slide, swivel, ascend or descend.")
    ] = None,
    state: Annotated[
        str | None,
        Field(
            description=(
                "Exported start state: 'closed', 'open' or 'locked'; the art does not move."
            )
        ),
    ] = None,
    double_door: Annotated[
        bool | None, Field(description="Whether the door has two leaves.")
    ] = None,
    extension: Annotated[
        int | None,
        Field(
            ge=0, le=180, description="Opening extent in degrees, 0 to 180; 90 is normal strength."
        ),
    ] = None,
    hinge_offset_a: Annotated[
        float | None, Field(ge=0, description="Woxels to crop inward from end a, 0 or more.")
    ] = None,
    hinge_offset_b: Annotated[
        float | None, Field(ge=0, description="Woxels to crop inward from end b, 0 or more.")
    ] = None,
) -> dict:
    """Mark objects or free-standing portals as CePeU's Animated Doors, or change them.

    Needs the Animated Doors mod (ping reports animated_doors); refused
    without it. Its own Export window writes the animated Universal VTT;
    export_dd2vtt does not carry the animation.
    Only objects and free-standing portals on the current level can be doors.
    A wall-mounted door cannot: an opening door would show the wall under it.
    Leave a gap in the wall and place the door in it with
    add_portal(mount='free', rotation=...) or place_object.
    Other settings change declared doors only.
    One undo step for all ids; all are checked before any changes.
    get_element(id) reports animated_door. duplicate_object copies it.
    """
    _require_element_ids(ids)
    params: dict[str, Any] = {"ids": ids}
    for name, value, allowed in (
        ("hinge", hinge, ["a", "b"]),
        ("swing", swing, ["left", "right"]),
        ("axis", axis, ["width", "height"]),
        ("door_type", door_type, ["door", "secret", "window"]),
        ("animation", animation, ["swing", "slide", "swivel", "ascend", "descend"]),
        ("state", state, ["closed", "open", "locked"]),
    ):
        if value is not None:
            require_choice(value, allowed, name)
            params[name] = value
    if extension is not None:
        if isinstance(extension, bool) or not 0 <= extension <= 180:
            raise ValidationError("extension must be a whole number from 0 to 180")
        params["extension"] = extension
    for name, number in (("hinge_offset_a", hinge_offset_a), ("hinge_offset_b", hinge_offset_b)):
        if number is not None:
            require_finite(number, name)
            if number < 0:
                raise ValidationError(f"{name} must be 0 or more")
            params[name] = number
    if double_door is not None:
        params["double_door"] = double_door
    if enabled is not None:
        if enabled is False and len(params) > 1:
            raise ValidationError("enabled=False removes the door; it takes no other settings")
        params["enabled"] = enabled
    if len(params) == 1:
        raise ValidationError("nothing to change: pass enabled or a door setting")
    return bridge.request("set_animated_door", **params)


@tool()
def duplicate_object(
    id: Annotated[int, Field(description="Id of the object to copy; objects only.")],
    dx: Annotated[
        float, Field(description="Offset of the copy along x, in woxels (default 64).")
    ] = 64.0,
    dy: Annotated[
        float, Field(description="Offset of the copy along y, in woxels (default 0; y grows down).")
    ] = 0.0,
    snap: Annotated[
        str,
        Field(
            description=(
                "'none', 'grid' or 'auto': rounds dx, dy to whole grid steps. Omit "
                "to use the user's Placements setting. See get_snap_settings."
            )
        ),
    ] = "",
) -> dict:
    """Duplicate an object by id, offset by (dx, dy) woxels. Returns the new element id.

    Copies objects only (not walls, paths, lights or portals; those are refused
    with no change), carrying over scale, rotation, shadow, and the Unofficial
    Patch, Soft Shadows and Animated Doors settings. The copy lands on the same
    layer as the original. Colour is baked at placement and cannot be copied: a
    duplicate of a colourable object comes out untinted, so place_object again
    with `color` instead. One undo() removes the copy while it is the latest
    operation. For many copies at chosen spots use place_objects; for random
    spread use scatter_objects.
    """
    require_finite(dx, "dx")
    require_finite(dy, "dy")
    grid, snap_info = _snap_grid(snap)
    dx, dy = _snap_delta(grid, dx, dy)
    return _with_snap(bridge.request("duplicate_object", id=id, dx=dx, dy=dy), snap_info)


@tool()
def delete_element(
    id: Annotated[
        int, Field(description="Id of the element to delete, from a create call or list_elements.")
    ],
) -> dict:
    """Delete any element from the map by id. Reversible with undo().

    The element is detached rather than destroyed, so undo() puts it back
    exactly where it was, with its id intact.

    To take back what a place_prefab, scatter_objects or build_room just made,
    call undo() once instead of deleting its pieces: each of those is ONE undo
    step, but only while it is still the latest undoable operation. Anything
    done since has to be undone first, which may not be what you want.

    It leaves the map on the NEXT frame, so a get_status immediately after may
    still count it. Read the count back a moment later, not in the same breath.

    Terrain, water and floor shapes are layers, not elements: they have no id
    and cannot be deleted. Paint over them, or draw them again with invert.
    """
    return bridge.request("delete_element", id=id)


@tool()
def delete_elements(
    ids: Annotated[
        list[int],
        Field(
            max_length=BATCH_LIMIT,
            description=(
                f"Ids of the elements to delete, up to {BATCH_LIMIT}; if one is "
                "unknown, nothing is deleted."
            ),
        ),
    ],
) -> dict:
    """Delete many elements in ONE call and ONE undo step. Reversible with undo().

    Deleting one at a time costs a call and an undo slot each, and a large group
    can push everything built before it out of the history's reach.

    Before reaching for this on something you just created: a place_prefab,
    scatter_objects, place_objects or build_room call is already a single undo
    step, so undo() takes the whole thing back while it is the latest
    operation. Use this for elements from different calls, or older work.

    Every id is resolved before anything is deleted: if one is
    unknown the batch changes nothing and names it, rather than leaving you to
    work out how far it got.
    """
    _require_element_ids(ids)
    return bridge.request("delete_elements", ids=list(ids))


# --------------------------------------------------------------------------
# Levels
# --------------------------------------------------------------------------


@tool()
def add_level(
    label: Annotated[str, Field(description="Name for the new level (default 'Level').")] = "Level",
) -> dict:
    """Add a new level (floor) to the map. Returns its id and label.

    The new level starts empty and is NOT selected: call set_level(id) before
    drawing on it, or everything still lands on the current level. Levels are
    ordered by index but addressed by id (list_levels shows both). It is not
    undoable (the reply says undoable: false); delete_level removes it again,
    which is not undoable either. Returns `id`, `label`, `level_count` and
    `current_level_id`.
    """
    return bridge.request("add_level", label=label)


def _level_label(label: str) -> str:
    label = label.strip()
    if not 1 <= len(label) <= 64:
        raise ValidationError("label: a level name of 1 to 64 characters")
    return label


@tool()
def rename_level(
    id: Annotated[int, Field(description="The level's id (from list_levels, not its index).")],
    label: Annotated[str, Field(description="The new name, 1 to 64 characters.")],
) -> dict:
    """Rename a level (floor). Returns id, label and the old name as `was`.

    The editor's level menu shows the new name at once and it is saved with
    the map. Not undoable (the reply says undoable: false); rename it back.
    """
    return bridge.request("rename_level", id=id, label=_level_label(label))


@tool()
def clone_level(
    id: Annotated[int, Field(description="The level to copy (an id from list_levels).")],
    label: Annotated[str, Field(description="Name for the copy, 1 to 64 characters.")],
) -> dict:
    """Copy a level with everything on it into a new level. Returns the copy's id.

    Use it for floors that repeat (a tower's storeys, a ship's decks), then
    change what differs. The copy goes FIRST in the level order and is NOT
    selected: call set_level(id) before drawing on it, and reorder_levels to
    move it. Not undoable (undoable: false); delete_level removes it, which
    clears undo history. Returns `id`, `label`, `source_id`, `level_count`,
    `position` and `current_level_id`.
    """
    return bridge.request("clone_level", id=id, label=_level_label(label))


@tool()
def reorder_levels(
    ids: Annotated[
        list[int],
        Field(
            description=(
                "Every level id once, in the new order (list_levels gives the ids); "
                "the first is the top of the level menu."
            )
        ),
    ],
) -> dict:
    """Put the map's levels in a new order. Returns the ids in their new order.

    The current level stays selected and keeps its id; only positions move.
    Ids are renumbered by position when the map is next opened, so read
    list_levels again after a reopen. Not undoable (undoable: false); call it
    again with the old order.
    """
    if len(set(ids)) != len(ids):
        raise ValidationError("ids: list each level once")
    return bridge.request("reorder_levels", ids=list(ids))


@tool()
def set_grid(
    visible: Annotated[bool, Field(description="true shows the editor grid, false hides it.")],
) -> dict:
    """Show or hide the grid in the editor view. Returns {grid_visible, grid_toggle}.

    It works the View menu's own grid checkbox, so the menu and the screen
    agree; grid_toggle is that checkbox's state. This changes only what the
    editor (and so screenshot) shows. Exports keep their own `grid` option and
    put the editor grid back afterwards.

    It is not saved: neither the map file nor Dungeondraft's settings keep it,
    so opening a map or restarting Dungeondraft shows the grid again.
    """
    if not isinstance(visible, bool):
        raise ValidationError(f"visible must be true or false, got {visible!r}")
    return bridge.request("set_grid", visible=visible)


@tool()
def set_map_size(
    width: Annotated[
        int,
        Field(
            ge=PATCH_MAP_TILES_MIN,
            le=PATCH_MAP_TILES_MAX,
            description=(
                "New width in tiles (256 woxels each): 8 to 128, or "
                f"{PATCH_MAP_TILES_MIN} to {PATCH_MAP_TILES_MAX} with the Unofficial"
                " Patch loaded."
            ),
        ),
    ],
    height: Annotated[
        int,
        Field(
            ge=PATCH_MAP_TILES_MIN,
            le=PATCH_MAP_TILES_MAX,
            description=(
                "New height in tiles (256 woxels each): 8 to 128, or "
                f"{PATCH_MAP_TILES_MIN} to {PATCH_MAP_TILES_MAX} with the Unofficial"
                " Patch loaded."
            ),
        ),
    ],
) -> dict:
    """Resize the current map, in TILES (a tile is 256 woxels).

    Uses Dungeondraft's own Change Map Size resize, so every level's terrain,
    cave and floor-tile rasters are resized and the saved map reopens. Each
    side must be 8 to 128 tiles, or 1 to 200 with the Unofficial Patch loaded
    (get_status.unofficial_patch). The top-left origin is kept: the map grows or
    shrinks on the right and bottom, nothing placed is moved, and shrinking
    does not delete what ends up outside. Set the size before laying out.
    To trim from the top or left too, use crop_map.
    """
    return bridge.request("set_map_size", width=width, height=height)


def _all_elements(kind: str) -> tuple[list[dict], list[dict]]:
    """Every element of one kind on the current level, across list_elements pages,
    and those set aside because a number of theirs came back null."""
    found: list[dict] = []
    while True:
        page = list_elements(
            kind=kind, limit=500, offset=len(found), include_points=True, include_bounds=True
        )
        found.extend(page.get("elements", []))
        if not page.get("truncated") or not page.get("elements"):
            return _set_aside_unreadable(found)


# How long crop_map waits for the bridge to answer get_status after a resize
# it sent went unanswered. A shifting resize re-cuts every level's rasters.
CROP_SETTLE_SECONDS = 30.0
# Crops this process started and did not see through, by map file. A retry of
# the same window on a map already at its size is refused.
_UNFINISHED_CROPS: dict[str, dict] = {}


@tool()
def crop_map(
    rect: Annotated[
        list[int],
        Field(
            min_length=4,
            max_length=4,
            description=(
                "[x, y, w, h] window in whole TILES (not woxels); the tile at (x, "
                "y) becomes the new top-left."
            ),
        ),
    ],
    confirm: Annotated[
        bool,
        Field(
            description=(
                "false (default) only previews; true saves a backup copy and crops,"
                " which cannot be undone."
            )
        ),
    ] = False,
) -> dict:
    """Crop the map to a window of TILES, rect=[x, y, w, h], from any side.

    The tile at (x, y) becomes the new top-left and everything moves with it.
    Choose the window with the user first: keep the focal area, routes and
    whole rooms (get_composition_snapshot, then screenshot or fit_elements).

    Without confirm this only previews: the new size, and per kind the ids of
    what lies wholly outside (`outside`, deleted on confirm) and what crosses
    the edge (`crossing`, kept as it is: a wall or path running off the map
    is not cut, so mention it, and delete or redraw it if the user wants).
    Patterns cannot be listed, so a pattern outside stays, off the map.

    confirm=true saves the map and copies the file beside it (`backup`), since
    a crop cannot be undone, then crops through Dungeondraft's own resize and
    deletes what was outside, one undo step per 100 (`undo_steps`). Earlier
    undo history is cleared, because every element moved. If a step fails the
    reply says `changed: "partial"` or `"unknown"` with what is left: follow
    its `next`, never just call crop_map again. Only the current level is
    cleaned of what lies outside; every level is cropped.
    """
    if any(isinstance(v, bool) for v in rect):
        raise ValidationError("rect is [x, y, w, h] in whole tiles")
    status = get_status()
    # Every reading and edit below must reach the map read here: a map opened
    # part-way starts another bridge instance, which refuses pinned requests.
    with bridge.pinned(status.get("bridge_instance")):
        return _crop_map(rect, confirm, status)


def _crop_map(rect: list[int], confirm: bool, status: dict) -> dict:
    x, y, w, h = (int(v) for v in rect)
    width, height = (int(v) // cropping.WOXELS_PER_TILE for v in status["map_size_woxels"])
    earlier = _UNFINISHED_CROPS.get(map_file_path(status))
    if earlier and earlier["rect"] == [x, y, w, h] and [width, height] == earlier["size_tiles"]:
        # The natural retry after a timeout. Checked against the cropped map,
        # the same window either no longer fits (a puzzling refusal) or, at
        # the origin, does nothing; neither tells the model the crop applied.
        return {
            "changed": False,
            "refused": (
                f"this map is already {width}x{height} tiles: the earlier crop to {rect} "
                "applied. Delete what it left outside with delete_elements instead; to crop "
                "this smaller map further, pass a different rect"
            ),
            "earlier": earlier,
        }
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        raise ValidationError(
            f"rect {rect} must lie inside the {width}x{height}-tile map, with w and h above 0"
        )
    patch = bool((status.get("unofficial_patch") or {}).get("loaded"))
    low, high = (
        (PATCH_MAP_TILES_MIN, PATCH_MAP_TILES_MAX) if patch else (MAP_TILES_MIN, MAP_TILES_MAX)
    )
    if not (low <= w <= high and low <= h <= high):
        raise ValidationError(f"the cropped map must be {low} to {high} tiles on each side")
    window = cropping.window_woxels((x, y, w, h))
    read = {kind: _all_elements(kind) for kind in cropping.KINDS}
    found = cropping.classify({kind: usable for kind, (usable, _) in read.items()}, window)
    unreadable = [e for _, aside in read.values() for e in aside]
    outside = [i for ids in found["outside"].values() for i in ids]
    levels = list_levels().get("levels", [])
    preview = {
        "changed": False,
        "size_tiles": [w, h],
        "previous_tiles": [width, height],
        "content_shift_woxels": [-x * cropping.WOXELS_PER_TILE, -y * cropping.WOXELS_PER_TILE],
        **found,
    }
    if unreadable:
        # Not classified, so neither deleted nor kept knowingly: say so.
        preview["unreadable_elements"] = unreadable
    if len(levels) > 1:
        preview["levels_note"] = (
            "every level is cropped; only the current level is cleaned of what lies outside"
        )
    if not confirm:
        preview["next"] = "show the user this window; with their agreement, call with confirm=true"
        return preview

    map_file = map_file_path(status)
    if not map_file:
        return {**preview, "refused": "save the map first (save_map with a filename)"}
    _UNFINISHED_CROPS.pop(map_file, None)
    saved = save_map()
    if not saved.get("completed"):
        return {**preview, "refused": "the map did not save, so nothing was cropped", "save": saved}
    source = Path(map_file)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup = source.with_name(f"{source.stem}.before-crop-{stamp}{source.suffix}")
    shutil.copy2(source, backup)
    preview["backup"] = str(backup)
    shown = {k: v for k, v in preview.items() if k != "outside"}

    def unfinished(reply: dict, remaining: dict) -> dict:
        """Remember a crop that did not see itself through, and report it."""
        _UNFINISHED_CROPS[map_file] = {
            "rect": [x, y, w, h],
            "size_tiles": [w, h],
            "backup": str(backup),
            "remaining_outside": remaining,
        }
        return {**reply, "remaining_outside": remaining}

    try:
        resized = bridge.request("set_map_size", width=w, height=h, left=-x, top=-y)
    except BridgeUnavailableError as exc:
        if exc.last_command is None:
            raise
        # Sent, then no answer: Dungeondraft may still be resizing. Ask what
        # size the map is now rather than guessing, and never send it again.
        now = _settled_map_tiles(CROP_SETTLE_SECONDS)
        if now == [width, height]:
            return {
                **preview,
                "refused": f"the resize did not answer and the map did not change ({exc})",
            }
        if now != [w, h]:
            return unfinished(
                {
                    **shown,
                    "changed": "unknown",
                    "error": str(exc),
                    "next": (
                        "the resize was sent but not confirmed. Call get_status: if map_size "
                        f"is {w}x{h} tiles the crop applied, so delete remaining_outside with "
                        "delete_elements; if it is unchanged, nothing was cropped. Do not call "
                        "crop_map again with this rect until you have checked."
                    ),
                },
                found["outside"],
            )
        resized = {"confirmed_by": "get_status", "error": str(exc)}
    except BridgeCommandError as exc:
        # A pause, a save in flight or another map opened since the save is
        # refused before anything runs. The bridge also reports two failures
        # only after resizing (the size did not take; a level's terrain did
        # not follow), so ask what size the map is before saying nothing changed.
        replaced = isinstance(exc, MapReplacedError)
        now = None if replaced else _settled_map_tiles(CROP_SETTLE_SECONDS)
        if replaced or now == [width, height]:
            # The backup stays, named.
            return {**preview, "refused": f"the resize was refused, so nothing was cropped: {exc}"}
        return unfinished(
            {
                **shown,
                "changed": "unknown" if now is None else "partial",
                "error": str(exc),
                "next": (
                    "the resize failed after it had started, so the map may be part-way "
                    "cropped (read `error`; get_status has its size now). Nothing outside "
                    "the window was deleted. Tell the user, and do not save over the map's "
                    f"file: {backup} is the map as it was before the crop, and reopening it "
                    "starts again."
                ),
            },
            found["outside"],
        )
    deleted: list[int] = []
    error = None
    try:
        for start in range(0, len(outside), BATCH_LIMIT):
            chunk = outside[start : start + BATCH_LIMIT]
            delete_elements(chunk)
            deleted.extend(chunk)
    except DungeondraftMCPError as exc:
        error = str(exc)
    reply = {
        **shown,
        "changed": True,
        "resize": resized,
        "deleted": len(deleted),
        "undo_steps": -(-len(deleted) // BATCH_LIMIT),
        "deleted_ids": found["outside"],
    }
    if error is None:
        return reply
    # The crop itself stands; say exactly what is still left outside.
    gone = set(deleted)
    remaining = {
        kind: left
        for kind, ids in found["outside"].items()
        if (left := [i for i in ids if i not in gone])
    }
    reply.update(changed="partial", error=error, deleted_ids=deleted)
    return unfinished(reply, remaining)


def _settled_map_tiles(seconds: float) -> list[int] | None:
    """The map's size in tiles once the bridge answers again, or None."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            size = get_status().get("map_size_woxels") or []
            return [int(v) // cropping.WOXELS_PER_TILE for v in size]
        except MapReplacedError:
            # Another map is open: this one's size can no longer be read.
            return None
        except BridgeUnavailableError:
            if time.monotonic() >= deadline:
                return None
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))


@tool()
def delete_level(
    id: Annotated[int, Field(description="Level id from list_levels (not its index).")],
) -> dict:
    """Delete a level (floor) by its id (see list_levels). Not undoable.

    Refused when it would remove the map's only level.
    """
    return bridge.request("delete_level", id=id)


@tool()
def set_level(
    id: Annotated[int, Field(description="Level id from list_levels; use `id`, not `index`.")],
) -> dict:
    """Switch the active level (floor) by its **id** (see list_levels).

    Use the `id` field, not `index`: they are different numbers. Adding a level
    puts it at index 0 with a higher id, and deletions leave gaps in the ids.
    """
    return bridge.request("set_level", id=id)


# --------------------------------------------------------------------------
# Capture — let the model see its own work
# --------------------------------------------------------------------------


def _shown(image: Image, path: str, what: str) -> list[Image | str]:
    """The image for the model, and where the file is for the person.

    A client shows an MCP image to the model but typically folds it inside the
    tool call, so \"show me\" is answered by a description the user cannot check
    unless they expand the call. Naming the saved file lets the model hand it
    over.
    """
    return [
        image,
        f"{what} saved: {path}\nYou can see this image; the user cannot unless they "
        "open that file. If they asked to see it, give them this path.",
    ]


# Widest view screenshot(tiles_across=) aims for. The Unofficial Patch allows
# 200-tile maps (500 with a warning), and nothing wider is worth one image.
MAX_TILES_ACROSS = 500


def _aim_camera(
    rect: list[float] | None, center: list[float] | None, tiles_across: float | None
) -> dict | None:
    """Point the camera where a screenshot asked to look, through set_camera.

    set_camera is the only zoom path the Unofficial Patch leaves alone, and the
    bridge refuses it while an export renders, which is what keeps an aimed
    screenshot from corrupting one. Returns the camera it left, or None when
    nothing was asked for.
    """
    if rect is None and center is None and tiles_across is None:
        return None
    if rect is not None and (center is not None or tiles_across is not None):
        raise ValidationError("pass rect, or center and tiles_across, not both")
    for value in [*(rect or []), *(center or []), tiles_across]:
        if value is not None:
            require_finite(value, "screenshot framing")
    viewport = bridge.request("get_camera").get("viewport_size") or [0, 0]
    width, height = (max(float(side), 1.0) for side in viewport)
    params: dict[str, float] = {}
    if rect is not None:
        x, y, w, h = rect
        require_positive(w, "rect width")
        require_positive(h, "rect height")
        params = {"x": x + w / 2, "y": y + h / 2, "zoom": max(w / width, h / height)}
    else:
        if center is not None:
            params["x"], params["y"] = center
        if tiles_across is not None:
            params["zoom"] = tiles_across * WOXELS_PER_TILE / width
    moved = bridge.request("set_camera", **params)
    needed = params.get("zoom")
    if needed is None:
        return moved
    # Dungeondraft zooms in fixed levels, and set_camera takes the nearest one,
    # which can be closer in than asked. Ask a little wider until the whole
    # area fits; the cap ends it where even the widest level does not.
    asked = needed
    while moved.get("zoom", needed) < needed * 0.999 and asked < needed * _WIDEST_ASK:
        asked *= _WIDER_STEP
        moved = bridge.request("set_camera", **{**params, "zoom": asked})
    return moved


# Each step is smaller than the gap between the points where the nearest level
# changes, so no level is passed over. Three times covers a gap of 9x between
# neighbouring levels; Dungeondraft's widest is 2.5x.
_WIDER_STEP = 1.15
_WIDEST_ASK = 3.0


@tool()
def screenshot(
    max_px: Annotated[
        int | None,
        Field(
            description=(
                "Shrink the returned image's long edge to this many pixels (at "
                "least 64); the saved file keeps full resolution."
            )
        ),
    ] = None,
    rect: Annotated[
        list[float] | None,
        Field(
            min_length=4,
            max_length=4,
            description="[x, y, w, h] in woxels to frame before the capture.",
        ),
    ] = None,
    center: Annotated[
        list[float] | None,
        Field(min_length=2, max_length=2, description="[x, y] in woxels to center on."),
    ] = None,
    tiles_across: Annotated[
        float | None,
        Field(gt=0, le=MAX_TILES_ACROSS, description="Tiles the view spans left to right."),
    ] = None,
) -> list[Image | str]:
    """Capture the current Dungeondraft window (the on-screen view) and return it as an image.

    Fast; shows exactly what's visible including the current camera framing —
    so AIM FIRST, or you photograph whatever the last call left on screen:
    focus_element(id) for one thing, fit_elements() for the whole map. For a
    clean full-map render without UI, use export_map.

    Or aim in the same call: rect=[x, y, w, h] frames that area (woxels; the
    longer side fits), or center=[x, y] with tiles_across=N looks at N tiles
    of width around a point. Either alone keeps the other's current value.
    Zoom moves in fixed steps, so the view may show more than asked, not less
    (up to the widest zoom). The camera stays there afterwards.

    max_px: shrink the image's long edge to this before returning it. Omit for
      the full capture. Worth setting when you are checking placement or
      coverage rather than judging materials and detail — a smaller image is a
      cheaper thing to look at, and every image stays in the conversation.

    The result also names the saved file, at full resolution. The user does not
    see the image you receive, so when they ask to see the map, give them that
    path. Captures are kept until newer ones replace them (20 by default;
    exports are counted separately).
    """
    _require_max_px(max_px)
    aimed = _aim_camera(rect, center, tiles_across)
    name = f"screenshot-{uuid4().hex}.png"
    res = bridge.request("screenshot", name=name)
    path = _capture_path(res.get("path"), name)
    data = _wait_for_file(path)
    _prune_captures(returning=path)
    shown = _shown(
        Image(data=_downscale(data, max_px, "png"), format="png"), str(path), "Screenshot"
    )
    if aimed is not None:
        shown.append(
            f"Camera: center {aimed.get('position')}, zoom {aimed.get('zoom')}, "
            f"viewport {aimed.get('viewport_size')}."
        )
    return shown


@tool()
def clear_captures() -> dict:
    """Remove every server-generated screenshot, export, and asset preview,
    and every trace image it wrote but the newest.

    This only deletes regular files directly in Dungeondraft's `mcp_output`
    directory whose names the server generates. It never recurses into the
    directory or removes other files a user has placed there. The newest trace
    is kept because the open map probably uses it; a map whose trace file is
    gone still opens, without its trace.
    """
    traces = _generated_capture_files(_TRACE_NAME)
    return {
        "cleared": _remove_captures(_generated_capture_files()),
        "traces_cleared": _remove_captures(traces[1:]),
        "kept_trace": traces[0].name if traces else None,
    }


EXPORT_WAIT_DEFAULT = 120.0
EXPORT_WAIT_MAX = 600.0


def _wait_for_operation(operation_id: str, timeout: float) -> dict:
    """Poll the bridge until an export settles, and return its final status.

    Polling is a read, so a poll that times out is simply retried: the final
    stitch and encode block Dungeondraft's main thread for seconds at large
    sizes, and the socket is served on that thread.
    """
    deadline = time.monotonic() + timeout
    status: dict = {}
    unreachable: BridgeUnavailableError | None = None
    while time.monotonic() < deadline:
        try:
            status = bridge.request("get_operation", operation_id=operation_id)
        except BridgeUnavailableError as exc:
            unreachable = exc
        else:
            unreachable = None
            if status.get("state") != "rendering":
                return status
            if status.get("overdue"):
                # Waiting longer cannot help: the bridge will not release the
                # lock until it sees the exporter stop, and it has not.
                raise ValidationError(f"export {operation_id} is {status.get('recovery')}")
        time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
    if unreachable is not None:
        raise BridgeUnavailableError(
            f"lost the bridge while export {operation_id} was rendering: {unreachable}"
        )
    raise ValidationError(
        f"export {operation_id} is still rendering after {timeout:.0f}s "
        f"({status.get('chunks_rendered', '?')} chunks so far). Nothing is lost: "
        f"call get_export(operation_id={operation_id!r}) to keep waiting for the image, "
        "or get_operation to check on it. Edits are refused until it settles."
    )


def _export_image(status: dict, max_px: int | None = None) -> list[Image | str]:
    _require_completed(status)
    ext = str(status.get("format") or "png")
    # The bridge settles an export when its file appears, and Dungeondraft writes
    # it within one blocking frame; decoding still proves the bytes are whole.
    path = _capture_path(status.get("path"))
    data = _wait_for_file(path, timeout=10.0)
    _prune_captures(returning=path)
    fmt = "jpeg" if ext in ("jpg", "jpeg") else ext
    # The file on disk keeps the resolution that was asked for; only the copy
    # handed to the model is shrunk, so a delivery render stays deliverable.
    return _shown(Image(data=_downscale(data, max_px, fmt), format=fmt), str(path), "Export")


def _require_wait(timeout: float) -> None:
    require_finite(timeout, "timeout")
    if not 0 < timeout <= EXPORT_WAIT_MAX:
        raise ValidationError(f"timeout must be in (0, {EXPORT_WAIT_MAX:.0f}] seconds")


@tool()
def export_map(
    ppi: Annotated[
        int,
        Field(
            description=(
                "Pixels per grid square (default 40); exports over 16384 px on "
                "either side are refused."
            )
        ),
    ] = 40,
    format: Annotated[str, Field(description="'png' (default), 'jpg' or 'webp'.")] = "png",
    timeout: Annotated[
        float,
        Field(
            description=(
                "Seconds to wait for the render, up to 600 (default 120); on expiry"
                " collect it with get_export."
            )
        ),
    ] = EXPORT_WAIT_DEFAULT,
    max_px: Annotated[
        int | None,
        Field(
            description=(
                "Shrink the returned image's long edge to this many pixels (at "
                "least 64); the file on disk keeps the full ppi."
            )
        ),
    ] = None,
    quality: Annotated[
        int,
        Field(
            ge=1, le=100, description="Compression quality 1 to 100 for jpg and webp (default 90)."
        ),
    ] = 90,
    grid: Annotated[
        bool | None,
        Field(
            description=(
                "false for a gridless image, true to force the grid on; omit to match the editor."
            )
        ),
    ] = None,
) -> list[Image | str]:
    """Render the entire current map to a clean image (no UI) and return it.

    Higher `ppi` is sharper but larger and slower. Dungeondraft abandons any
    export wider or taller than 16384 px without a word, so one that large is
    refused up front with the highest ppi this map allows.

    `grid=False` gives a gridless image, the usual deliverable for sharing and
    for VTTs that draw their own grid. The editor's grid is put back afterwards.

    The render is a tracked operation: this waits up to `timeout` seconds
    (max 600). If that runs out, the error names the operation; collect the
    image with get_export rather than exporting again. While an export renders,
    edits, camera moves and screenshots are refused — the exporter renders by
    moving the camera, and any of those would corrupt the image.

    `max_px` shrinks only the copy returned to you; the file on disk keeps the
    resolution `ppi` asked for. `ppi` is the knob that makes the render itself
    faster.

    For a Universal VTT file (.dd2vtt) with walls, doors and lights, use
    export_dd2vtt.
    """
    require_choice(format.lower(), ["png", "jpg", "jpeg", "webp"], "format")
    if isinstance(ppi, bool) or not isinstance(ppi, int) or ppi < 1:
        raise ValidationError("ppi must be a positive integer")
    _require_wait(timeout)
    _require_max_px(max_px)
    ext = "jpg" if format.lower() == "jpeg" else format.lower()
    params: dict[str, Any] = {
        "name": f"export-{uuid4().hex}.{ext}",
        "ppi": ppi,
        "format": ext,
        "quality": quality,
    }
    if grid is not None:
        params["grid"] = grid
    started = bridge.request("export_map", **params)
    return _export_image(_wait_for_operation(str(started["operation_id"]), timeout), max_px)


@tool()
def get_export(
    operation_id: Annotated[str, Field(description="Operation id returned by export_map.")],
    timeout: Annotated[
        float, Field(description="Seconds to wait for the render, up to 600 (default 120).")
    ] = EXPORT_WAIT_DEFAULT,
    max_px: Annotated[
        int | None,
        Field(
            description=(
                "Shrink the returned image's long edge to this many pixels (at "
                "least 64); the file keeps full resolution."
            )
        ),
    ] = None,
) -> list[Image | str]:
    """Wait for an export that export_map started, and return its image.

    Read-only: it changes nothing on the map and starts no render. Use it when
    export_map ran out of time: the render carries on in Dungeondraft, and
    exporting again would only be refused until it finishes. Returns the image
    (shrunk to `max_px` if given) with the path of the full-resolution file
    on disk, or raises if the export failed, with the reason. For progress
    without waiting, use get_operation.
    """
    _require_wait(timeout)
    _require_max_px(max_px)
    return _export_image(_wait_for_operation(operation_id, timeout), max_px)


@tool()
def get_operation(
    operation_id: Annotated[
        str,
        Field(
            description=(
                "Export operation id; omit to get the current export and the recent settled ones."
            )
        ),
    ] = "",
) -> dict:
    """Status of an export: `state` is rendering, completed or failed.

    Also reports `chunks_rendered`, `elapsed_ms`, the output `path`, the
    `pixels` it renders to and, on failure, `error`. Without an id, returns the
    `current` export (or null) and the `recent` settled ones. The bridge keeps
    the last 16 and forgets them when a map is opened or Dungeondraft restarts.
    """
    if operation_id:
        return bridge.request("get_operation", operation_id=operation_id)
    return bridge.request("get_operation")


# --------------------------------------------------------------------------
# Camera
# --------------------------------------------------------------------------


@tool()
def get_camera() -> dict:
    """Report the editor camera: world-center position [x,y], zoom, and viewport size.

    zoom is a Camera2D factor where LARGER = zoomed OUT (zoom 0.5 magnifies 2x,
    zoom 2.0 shows twice as much). Use this to read the view before adjusting it.
    zoom_label is the real zoom as a percentage. If Dungeondraft's own zoom menu
    shows something else (it opens maps at 80% labelled 100%), zoom_menu says
    what the user sees there.
    """
    return bridge.request("get_camera")


@tool()
def set_camera(
    x: Annotated[
        float | None,
        Field(
            description=("World X in woxels to centre the view on; omit to keep the current one.")
        ),
    ] = None,
    y: Annotated[
        float | None,
        Field(
            description=("World Y in woxels to centre the view on; omit to keep the current one.")
        ),
    ] = None,
    zoom: Annotated[
        float | None,
        Field(
            description=(
                "Camera2D factor, LARGER = zoomed OUT; snaps to the nearest "
                "Dungeondraft zoom level (4 / percent: 4 = 100%)."
            )
        ),
    ] = None,
) -> dict:
    """Pan and/or zoom the editor camera. Returns the resulting camera state.

    Zoom is a Camera2D factor (LARGER = zoomed OUT). It lands on the nearest of
    Dungeondraft's own zoom levels, 4 / percent: 0.5 = 800%, 4 = 100%, 40 = 10%.
    zoom_label in the reply is the zoom the editor's zoom menu then shows.
    Follow with screenshot() to see the framed view.
    """
    require_finite(x, "x")
    require_finite(y, "y")
    if zoom is not None:
        require_positive(zoom, "zoom")
    params: dict = {}
    if x is not None:
        params["x"] = x
    if y is not None:
        params["y"] = y
    if zoom is not None:
        params["zoom"] = zoom
    return bridge.request("set_camera", **params)


@tool()
def focus_element(
    id: Annotated[
        int, Field(description="Id of the element to centre on (any kind, including text).")
    ],
    zoom: Annotated[
        float | None,
        Field(
            description=(
                "Camera2D factor, LARGER = zoomed OUT; snaps to the nearest "
                "Dungeondraft zoom level."
            )
        ),
    ] = None,
) -> dict:
    """Center the camera on an element by id (works for any kind, including text).

    Zoom lands on the nearest Dungeondraft zoom level, as in set_camera. Follow with
    screenshot() to verify a specific element (e.g. a door cut into a wall).
    """
    params: dict = {"id": id}
    if zoom is not None:
        require_positive(zoom, "zoom")
        params["zoom"] = zoom
    return bridge.request("focus_element", **params)


@tool()
def fit_elements(
    ids: Annotated[
        list[int] | None, Field(description="Element ids to frame; omit to frame the entire map.")
    ] = None,
    pad: Annotated[
        float,
        Field(description=("Extra margin as a fraction of the framed area (default 0.15 = 15%).")),
    ] = 0.15,
) -> dict:
    """Frame the whole map, or a group of elements, then screenshot() to see it.

    With no ids this frames the entire map, the normal way to look at your
    work; ids without a position are skipped and listed in `missing`. The zoom
    is the closest Dungeondraft zoom level that still fits, at most 800%.

    Prefer this over set_camera: it computes the zoom for you, and set_camera's
    zoom is woxels-per-pixel, which runs backwards from the intuition that a
    bigger number means closer.
    """
    return bridge.request("fit_elements", ids=ids or [], pad=pad)


# --------------------------------------------------------------------------
# Selection
# --------------------------------------------------------------------------


@tool()
def select_elements(
    ids: Annotated[
        list[int],
        Field(
            description=(
                "Ids of the elements to select in Dungeondraft's UI; ids that no "
                "longer exist are reported under `missing`."
            )
        ),
    ],
) -> dict:
    """Select the given element ids in Dungeondraft's UI (replaces the current selection).

    Lets the user see them highlighted, and prepares SelectTool's batch actions
    (tool_action 'Copy', 'Mirror', 'Merge Walls', 'Delete' and the like, which
    act on the current selection). It changes no element, is not recorded in
    undo history and does not discard redo. Returns `selected` (how many were
    found) and `missing` (ids that no longer exist, which are skipped). To
    move, change or delete elements by id, call move_elements, modify_object or
    delete_elements directly: they need no selection. clear_selection empties
    it again.
    """
    return bridge.request("select_elements", ids=ids)


@tool()
def clear_selection() -> dict:
    """Clear the current selection in Dungeondraft.

    Deselects whatever select_elements (or the user) selected; it deletes and
    changes nothing on the map, is not recorded in undo history and does not
    discard redo. Returns `cleared: true`, or `cleared: false` with a `reason`
    when nothing has been selected through this bridge yet. Use it before
    leaving the editor so the person who takes over does not find stale
    selection handles; use select_elements to replace a selection instead.
    """
    return bridge.request("clear_selection")


# --------------------------------------------------------------------------
# History
# --------------------------------------------------------------------------


@tool()
def checkpoint(
    label: Annotated[
        str, Field(description="Name for the mark; reusing a label moves the mark to now.")
    ],
) -> dict:
    """Mark the start of a request, so all of it can be undone in one call.

    Call it before a multi-step change (a room, a set piece, a pass of
    lighting). rollback_checkpoint(label) then undoes every edit THIS session
    made since, newest first, and reports what it reversed. Reusing a label
    moves the mark to now.
    """
    if not label.strip():
        raise ValidationError("label must not be empty")
    return bridge.request("checkpoint", label=label)


@tool()
def rollback_checkpoint(
    label: Annotated[str, Field(description="Label of a checkpoint made earlier in this session.")],
) -> dict:
    """Undo every edit this session made since checkpoint(label), in one call.

    Refuses and changes nothing when another session (a second chat, another
    assistant) edited after the mark, or when history, which keeps 1000 steps
    and 64 MB of terrain snapshots, no longer reaches it. Edits outside history, such
    as tool_action, water or a map resize, cannot be reversed; the reply lists
    them under `not_reversible`; steps whose elements were already gone are
    dropped and listed under `skipped`, and steps an undo since the mark took
    away come back, under `redone`. Tell the user what was and was not undone.
    Edit replies carry `checkpoint_warning` as the mark nears the history
    limit: save_map then.
    """
    if not label.strip():
        raise ValidationError("label must not be empty")
    # The bridge stops when a step acts on an object that an earlier step of
    # this rollback is still putting back (that happens on the next frame),
    # and says `continue`. Each pass re-checks other sessions and history.
    # Each pass reports only its own steps; the reply covers all of them.
    totals: dict[str, list] = {"kinds": [], "skipped": [], "redone": []}
    result: dict = {}
    for passes in range(ROLLBACK_PASSES):
        try:
            result = bridge.request("rollback_checkpoint", label=label)
        except DungeondraftMCPError as exc:
            if not passes:
                raise
            # A later pass was refused (another session edited in between)
            # or went unanswered. The earlier passes' undos stand: say so,
            # never "nothing was changed".
            done = len(totals["kinds"])
            result.pop("continue", None)
            return {
                **result,
                **totals,
                "rolled_back": done,
                "changed": "partial",
                "stopped": (
                    f"{done} step(s) were undone before this rollback stopped: {exc}. "
                    "Tell the user the rollback is incomplete; read get_status before "
                    "calling rollback_checkpoint again"
                ),
            }
        for key, seen in totals.items():
            seen.extend(result.get(key, []))
        if not result.get("continue"):
            break
        time.sleep(0.05)
    else:
        result["stopped"] = (
            f"still unfinished after {ROLLBACK_PASSES} passes; call rollback_checkpoint again"
        )
    result.update(totals)
    result["rolled_back"] = len(totals["kinds"])
    result.pop("continue", None)
    return result


# Each pass is one Dungeondraft frame; this bounds a rollback that keeps
# alternating deletes and restores of the same objects.
ROLLBACK_PASSES = 200


@tool()
def list_checkpoints() -> dict:
    """List open checkpoints (read-only): label, whose, steps since, and whether rollback reaches.

    Checkpoints are marks made with checkpoint(label); this changes nothing and
    shows every session's marks, so another assistant's labels appear too. A
    mark that rollback_checkpoint can no longer reach (history dropped a step
    after it, or the 1000-step limit passed it) says so: the work is still on
    the map but cannot be rolled back as one request. Call it before
    rollback_checkpoint to see what is reachable, or to find a label you made
    earlier.
    """
    return bridge.request("list_checkpoints")


@tool()
def undo() -> dict:
    """Reverse the LATEST undoable edit (create / delete / move / modify / terrain / cave).

    The bridge keeps its own undo/redo stack of 1000 steps, independent of
    Dungeondraft's Ctrl+Z. A whole place_prefab, scatter_objects, build_room or
    move_elements call is one step, so one undo reverses all of it — provided
    nothing undoable has happened since. Undo always takes the newest step; it
    cannot target an older one.

    `undone: false` with `skipped` (the step's kind) means that step's
    elements were already gone (deleted in Dungeondraft, or a level removed):
    it was dropped, not reversed. Call undo again for the step before it.
    """
    return bridge.request("undo")


@tool()
def redo() -> dict:
    """Re-apply the last edit reversed by undo().

    `redone: false` with `skipped` means that step's elements were already
    gone: it was dropped, not re-applied. Call redo again for the next one.
    """
    return bridge.request("redo")


# --------------------------------------------------------------------------
# Dungeondraft 1.2 hooks
# --------------------------------------------------------------------------


@tool()
def get_recent_nodes(
    since: Annotated[
        int,
        Field(
            description=(
                "Return assignments after this sequence number; pass a previous "
                "`next_since` (default 0 = everything held)."
            )
        ),
    ] = 0,
    limit: Annotated[int, Field(description="Most rows returned (default 200).")] = 200,
) -> dict:
    """List the ids Dungeondraft has assigned to nodes it created, newest last.

    Use this to learn the ids of things you did NOT place one at a time —
    the contents of a prefab, everything a generated dungeon produced. Without
    it those can only be counted, not moved, modified or deleted.

    Pass `since` from a previous call's `next_since` to get only what is new.
    `dropped_older` means the log wrapped and some ids were lost — read it more
    often, or take the ids straight off `place_prefab` / `generate_dungeon`,
    which report their own.
    """
    return bridge.request("get_recent_nodes", since=since, limit=limit)


@tool()
def get_tool_layer(
    tool: Annotated[
        str,
        Field(
            description=(
                "Tool name with layers, e.g. 'ObjectTool', 'PathTool', "
                "'PatternShapeTool'; a tool without layers is refused."
            )
        ),
    ],
) -> dict:
    """Read which layer a tool draws on, and the range of layers that exist.

    Layers stack: lower numbers sit under higher ones. Values run from -500 to
    900 in steps of 100 (`min`, `max` and `step` in the response), plus
    `extra_layers` such as the Unofficial Patch's 1100 when present. 100 is the
    default for every tool except MaterialBrush, which starts at -400 so floors
    sit under everything.

    A tool without layers is refused, and the error lists the ones that have
    them.
    """
    return bridge.request("get_tool_layer", tool=tool)


@tool()
def set_tool_layer(
    tool: Annotated[
        str,
        Field(
            description=(
                "Tool name with layers, e.g. 'ObjectTool', 'PathTool', 'PatternShapeTool'."
            )
        ),
    ],
    layer: Annotated[
        int,
        Field(
            description=(
                "Layer VALUE, a multiple of 100 from -500 to 900 (1100 with the "
                "Unofficial Patch), not a menu index."
            )
        ),
    ],
) -> dict:
    """Set which layer a tool draws on, for everything it places afterwards.

    Use it to put a rug under furniture, a bridge over water, or roots below
    the ground. Call get_tool_layer first to see the current layer and the
    range.

    Check `applied` in the response: Dungeondraft silently keeps its current
    layer if it will not accept the one you asked for, and the response reports
    what the tool actually holds rather than what you requested.
    """
    return bridge.request("set_tool_layer", tool=tool, layer=layer)


@tool()
def select_tool(
    tool: Annotated[
        str, Field(description="Exact tool name, e.g. 'ObjectTool', 'SelectTool', 'WallTool'.")
    ],
) -> dict:
    """Select a tool in Dungeondraft's UI, as clicking its button would.

    Changes only which tool the editor shows as active: no map element, layer
    or setting changes, and it takes no part in undo history (it does not
    discard redo). Mostly useful for leaving the editor on a sensible tool when
    you are done, so the person who takes over is not looking at whichever tool
    your last call happened to need. Returns `tool` (the active tool now), `was`
    (the one before) and `applied`, which is false if the editor kept another
    tool. An unknown name is refused; list_tool_controls takes the same names.
    Do not use it to prepare a drawing: the typed tools (draw_wall,
    place_object and the like) select what they need themselves.
    """
    return bridge.request("select_tool", tool=tool)


@tool()
def inspect_dungeondraft_installation(
    live: Annotated[
        bool,
        Field(
            description=(
                "Also authenticate a read-only ping to report the running mod's "
                "root, process id and source identity (default false: no "
                "connection)."
            )
        ),
    ] = False,
) -> dict:
    """Report bridge-install health; by default, no token or live connection is used.

    Check the folder recorded as `[Mods] mods_directory` in config.ini, or the
    platform default when none is set. Dungeondraft can also discover built-in
    mods, so `other_copies` must not be assumed inactive; one whose status is
    `duplicate` sits beside the bridge in the loaded folder. A bridge is found
    by its manifest under any folder name. Multiple discovery
    paths in a log are ambiguous; their order does not identify the loaded copy.

    status: healthy | outdated (unmodified, but older than this package) |
    modified | unknown | missing.

    This compares files on disk and reports historical evidence from the latest
    editor log. Log evidence is not proof of the current process. To learn which
    bridge Dungeondraft is actually
    RUNNING, call ping: its `bridge_current` hashes the live source. This check
    never launches Dungeondraft. With live=True, authenticate a read-only ping
    to report the executing mod's root, process ID and source identity separately
    from historical log evidence. Older bridges may not report their location.
    """
    state_dir = installer.default_state_dir()
    configured = installer.configured_mods_dir(installer.dungeondraft_data_dir() / "config.ini")
    candidates = installer.candidate_mods_dirs()
    loaded = (
        configured
        if configured is not None
        else next((path for path in candidates if path.is_dir()), candidates[0])
    )
    report = installer.doctor(loaded, state_dir=state_dir)
    # Matched by manifest, not folder name: Dungeondraft loads a bridge under
    # any name, so a name check called a dev-named copy missing.
    others = [{"destination": str(path), "status": "duplicate"} for path in report.other_copies]
    for path in candidates:
        if path == loaded or not installer.bridge_copies(path):
            continue
        other = installer.doctor(path, state_dir=state_dir)
        for copy in (other.destination, *other.other_copies):
            others.append({"destination": str(copy), "status": other.status})
    evidence = installer.latest_log_evidence(installer.dungeondraft_data_dir())
    return {
        "destination": str(report.destination),
        "status": report.status,
        "recommended_action": report.recommended_action,
        "mods_directory": str(loaded),
        "mods_directory_source": (
            "Dungeondraft config.ini" if configured is not None else "platform default"
        ),
        "other_copies": others,
        "live_identity": (
            vars(installer.live_bridge_identity(bridge)) if live else {"status": "not checked"}
        ),
        "latest_log": {
            "status": evidence.status,
            "path": str(evidence.path) if evidence.path is not None else None,
            "mod_path": evidence.mod_path,
            "discovered_mod_paths": list(evidence.mod_paths),
            "protocol": evidence.protocol,
            "live_verified": False,
        },
    }


@tool()
def install_dungeondraft_bridge(
    mods_dir: Annotated[
        str,
        Field(
            description=(
                "Dungeondraft mods folder to install into; omit to list candidate folders."
            )
        ),
    ] = "",
    confirm: Annotated[
        bool,
        Field(
            description=("true performs the install; false (default) only previews the actions.")
        ),
    ] = False,
    replace: Annotated[
        bool,
        Field(
            description=(
                "Replace a bridge already there; the old one is moved to a backup, "
                "never deleted (default false)."
            )
        ),
    ] = False,
    move_other_copies: Annotated[
        bool,
        Field(
            description=(
                "Also back up other bridge copies found in that folder (default "
                "false); only with the user's agreement."
            )
        ),
    ] = False,
) -> dict:
    """Install or update the bundled bridge mod in Dungeondraft's mods folder.

    This is how a Claude Desktop extension or Claude Code plugin user gets
    the mod, and how they update it after updating the companion.

    1. Call with no mods_dir: `candidates` lists the folders Dungeondraft
       loads, the one it is configured to use first.
    2. Call with mods_dir to preview: show the user `actions`.
       `requires_force` true means a bridge is already there.
    3. Once the user agrees, call again with confirm=true, and replace=true
       if a bridge is already there. The old one is moved to a backup outside
       the mods folder, never deleted.

    `other_copies` are further bridges in that folder under other names (an
    older install, a fork with the same mod id); Dungeondraft would load
    them too. With the user's agreement, add move_other_copies=true and each
    is backed up beside the replaced one (`other_copy_backups` in the
    preview), never deleted and never inside the mods folder. Do not move
    them by hand.

    It never starts Dungeondraft or changes a map. The user must then fully
    quit and reopen Dungeondraft and open a map; ping's `bridge_current`
    confirms the new bridge is the one running.
    """
    if not mods_dir:
        return {
            "changed": False,
            "requires_mods_dir": True,
            "candidates": [str(path) for path in installer.candidate_mods_dirs()],
        }

    problem = installer.mods_dir_problem(Path(mods_dir))
    if problem:
        return {
            "changed": False,
            "refused": problem,
            "candidates": [str(path) for path in installer.candidate_mods_dirs()],
        }
    plan = installer.plan_install(
        Path(mods_dir),
        datetime.now(UTC),
        state_dir=installer.default_state_dir(),
    )
    preview = {
        "changed": False,
        "destination": str(plan.destination),
        "actions": list(plan.actions),
        "requires_force": plan.requires_force,
    }
    if plan.other_copies:
        preview["other_copies"] = [str(path) for path in plan.other_copies]
        preview["other_copy_backups"] = {
            str(original): str(backup) for original, backup in installer.other_copy_backups(plan)
        }
        if not move_other_copies:
            preview["other_copies_note"] = (
                "Dungeondraft would load these too; with the user's agreement, pass "
                "move_other_copies=true to back each up outside the mods folder"
            )
    if plan.requires_force:
        preview["note"] = (
            "a bridge is already installed here; with the user's agreement, call "
            "again with confirm=true and replace=true to back it up and replace it"
        )
    if not confirm:
        return preview
    if plan.requires_force and not replace:
        return {**preview, "conflict": "a bridge is already installed; pass replace=true"}

    try:
        result = installer.apply_install(plan, force=replace, move_other_copies=move_other_copies)
    except installer.InstallConflictError as exc:
        return {**preview, "conflict": str(exc)}
    reply = {
        "changed": result.changed,
        "destination": str(result.destination),
        "backup_destination": (
            str(result.backup_destination) if result.backup_destination else None
        ),
        "next": "fully quit and reopen Dungeondraft, open a map, then call ping",
    }
    if result.moved_copies:
        reply["moved_copies"] = {
            str(original): str(backup) for original, backup in result.moved_copies
        }
    elif plan.other_copies:
        reply["other_copies"] = preview["other_copies"]
        reply["other_copies_note"] = preview.get("other_copies_note")
    return reply


@tool()
def update_companion(
    confirm: Annotated[
        bool, Field(description="false previews; true downloads and stages, on the user's yes")
    ] = False,
    install_bridge: Annotated[
        bool,
        Field(description="with confirm: also install the new release's Dungeondraft mod"),
    ] = False,
) -> dict:
    """Update this companion to the latest release, when the user asks for it.

    1. Call with no arguments to preview. Pass `tell_user` to the user in
       your own words and ask them. confirm=true is refused until this
       server has returned that preview; the user's say is their answer to
       you and their client's approval of the call.
    2. Only on their yes, call again with confirm=true. It downloads this
       computer's release, checks it against the release's signed list of
       files, and sets it up beside this version. Nothing running is
       replaced; the new version starts with the user's next chat.
    3. When the reply's `next` says so, show the user `bridge.output` and,
       on their yes, call with confirm=true and install_bridge=true. The
       new mod loads when they fully quit and reopen Dungeondraft.

    Always pass `tell_user` on: it says when to restart the chat or
    Dungeondraft, and reports an earlier update that did not start
    (`previous_attempt`). `state` is current, available, ready, staged,
    refused, manual, update_elsewhere, disabled or unavailable. For a Python
    package, the .deb, a Claude Code plugin or a Claude Desktop extension,
    `tell_user` gives the steps for that install instead, and nothing is
    downloaded here. There is no way to choose another source or version.
    """
    return companion_update.update(confirm=confirm, install_bridge=install_bridge)


def main() -> None:
    lifecycle.start()
    # A staged update that answered initialize has started: rollback ends.
    handshake.install(on_initialized=update_staging.confirm_started)
    updates.start_background_check()
    skill_updates.start_background_fetch()
    mcp.run()


if __name__ == "__main__":
    main()
