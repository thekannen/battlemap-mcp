"""Two questions a render can raise but not answer: is there ground, and why is it lit.

Both come from one build, and both cost several rounds of "that looks wrong,
try again" because the only instrument was an opinion about a picture.

- **Ground.** An inn had grass painted only under the spots its trees touched.
  Every element count was correct and every call had succeeded; the building
  simply stood on ground nobody had chosen. Terrain is the one part of a map
  that has no element count at all, so nothing in the usual reporting could
  have shown it.
- **Light.** The same map had six lights and five of them had nothing emitting
  them — a bar glowing with no candle on it, an oven throwing light with no
  fire in it, a doorway lit by nothing. A viewer reads that instantly as wrong
  without being able to say why.

Neither check is clever. They are here because the expensive part was noticing,
not fixing.
"""

from __future__ import annotations

import math
import re

from .floorplan import CELL_WOXELS, edge_cell, structure_cells
from .geometry import WOXELS_PER_TILE

# How close an emitter has to be for a light to count as coming from it. One
# tile: a light is meant to sit ON its source, and anything further apart is
# worth a second look even when it turns out to be deliberate.
DEFAULT_EMITTER_REACH = float(WOXELS_PER_TILE)

NEW_MAP_TERRAIN = frozenset({"res://textures/terrain/terrain_limestone.png"})

EMITTER_STEMS = (
    "fire",  # fire_02, fireplace_03, forge_fire
    "campfire",
    "bonfire",
    "flame",
    "candle",
    "lantern",
    "lamp",
    "torch",
    "brazier",
    "sconce",
    "hearth",
    "chandelier",
    "candelabr",
    "oven",
    "furnace",
    "stove",
    "kiln",
    "forge",
    "pyre",
    "coals",
    "ember",
    "glow",
    "portal",
    "crystal",
    "lava",
    "orb",
)

# Tokens that mean "this is a part or an accessory, not the source itself".
# forge_lever and the forge's hammer and sword molds share the word `forge`
# with the forge; firewood shares `fire` with a fire.
NOT_A_SOURCE = frozenset({"mold", "lever", "firewood"})

SOURCE_FOLDERS = frozenset({"lightsources", "light_sources"})

# A sample is ground when a CHOSEN texture carries more than this much of its
# weight. A blended edge between a chosen material and the default is ground.
PAINTED_EPSILON = 0.02


def _asset_name(element: dict) -> str:
    return str(element.get("asset", "")).rsplit("/", 1)[-1]


def _tokens(name: str) -> list[str]:
    stem = name.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    return re.findall(r"[a-z]+", stem)


def is_emitter(asset: str) -> bool:
    """Whether an asset's name or folder marks it as something that could give off light."""
    tokens = _tokens(asset)
    if NOT_A_SOURCE.intersection(tokens):
        return False
    folders = {part.lower() for part in asset.split("/")[:-1]}
    if folders & SOURCE_FOLDERS:
        return True
    return any(token.startswith(stem) for token in tokens for stem in EMITTER_STEMS)


def _slot_values(point: object, count: int) -> list[float]:
    """A sample's first `count` weights, padded with zeros."""
    values = [float(v) for v in list(point)[:count]] if isinstance(point, list | tuple) else []
    return values + [0.0] * (count - len(values))


def find_bare_ground(
    map_size_woxels: tuple[float, float],
    weights: list[list[list[float]]],
    walls: list[dict],
    *,
    slots: list[str] | None = None,
    weights2: list[list[list[float]]] | None = None,
    cell: int = CELL_WOXELS,
    max_points: int = 12,
) -> dict:
    """Report open ground still covered by the new-map default terrain.

    `weights` is get_terrain's grid, row-major from the map's top-left, each
    point [slot0, slot1, slot2, slot3]. `weights2` is get_terrain's grid of the
    same shape for slots 4-7, empty or None when the bridge reports none: all
    eight weights are one blend, so ground painted in slot 4 reads [0, 0, 0, 0]
    in `weights` alone. `slots` is get_terrain's texture for each slot. Without
    it nothing can be judged: the weights say how much of each slot is present,
    not what the slot is.

    Cells occupied or enclosed by walls are skipped. An interior is floored
    with patterns, not terrain, and would read as bare on a finished map.
    """
    rows = len(weights)
    columns = len(weights[0]) if rows else 0
    if rows < 2 or columns < 2:
        return {
            "judged": True,
            "sampled": 0,
            "bare": 0,
            "fraction": 0.0,
            "points": [],
            "materials": {},
            "ok": True,
        }

    if slots is None:
        return {
            "judged": False,
            "sampled": 0,
            "bare": 0,
            "fraction": 0.0,
            "points": [],
            "materials": {},
            "ok": True,
            "note": (
                "not judged: the bridge did not report which texture each slot "
                "holds, and without that painted ground and untouched ground "
                "read identically. Update the bridge."
            ),
        }

    # Slots 4-7 weigh nothing unless the bridge sent a grid of the same shape.
    second = weights2 if weights2 and len(weights2) == rows else None
    textures = [str(s or "") for s in list(slots)[:8]]
    textures += [""] * (8 - len(textures))
    chosen = [bool(t) and t not in NEW_MAP_TERRAIN for t in textures]

    inside, grid_columns, grid_rows = structure_cells(map_size_woxels, walls, cell=cell)
    width, height = float(map_size_woxels[0]), float(map_size_woxels[1])

    sampled = 0
    bare_points: list[list[float]] = []
    dominant: dict[str, int] = {}
    for j, row in enumerate(weights):
        for i, point in enumerate(row):
            wx = width * (i / (columns - 1))
            wy = height * (j / (rows - 1))
            # The last sample sits ON the far edge, one past the grid: read it
            # from the edge cell, or a room on that edge never covers it.
            position = (edge_cell(wx, cell, grid_columns), edge_cell(wy, cell, grid_rows))
            if position in inside:
                continue
            sampled += 1
            extra = second[j][i] if second is not None and i < len(second[j]) else []
            values = _slot_values(point, 4) + _slot_values(extra, 4)
            top = max(range(8), key=lambda s: values[s])
            name = textures[top].rsplit("/", 1)[-1] or f"slot {top} (no texture)"
            dominant[name] = dominant.get(name, 0) + 1
            if sum(v for v, keep in zip(values, chosen, strict=True) if keep) <= PAINTED_EPSILON:
                bare_points.append([round(wx), round(wy)])

    bare = len(bare_points)
    # Spread the reported points across the findings rather than returning the
    # first dozen, which would all sit in the same corner and read as one spot.
    step = max(1, bare // max_points)
    report = {
        "judged": True,
        "sampled": sampled,
        "bare": bare,
        "fraction": round(bare / sampled, 3) if sampled else 0.0,
        "points": bare_points[::step][:max_points],
        "materials": {
            name: round(count / sampled, 3)
            for name, count in sorted(dominant.items(), key=lambda kv: -kv[1])
        }
        if sampled
        else {},
        "ok": bare == 0,
    }
    if bare:
        report["note"] = (
            "these points are still the terrain Dungeondraft gives a new map "
            f"({', '.join(sorted(n.rsplit('/', 1)[-1] for n in NEW_MAP_TERRAIN))}). "
            "If that material is a deliberate choice for this ground, ignore this."
        )
    return report


def find_unexplained_lights(
    lights: list[dict],
    objects: list[dict],
    *,
    reach: float = DEFAULT_EMITTER_REACH,
) -> dict:
    """Report lights with nothing nearby that could be emitting them."""
    emitters = [(o, _asset_name(o)) for o in objects if is_emitter(str(o.get("asset", "")))]

    explained: list[dict] = []
    unexplained: list[dict] = []
    for source in lights:
        position = source.get("position") or [0, 0]
        lx, ly = float(position[0]), float(position[1])
        best = None
        for element, name in emitters:
            pos = element.get("position") or [0, 0]
            distance = math.hypot(float(pos[0]) - lx, float(pos[1]) - ly)
            if distance <= reach and (best is None or distance < best[0]):
                best = (distance, name)
        entry = {"id": int(source.get("id", -1)), "position": [lx, ly]}
        if best is None:
            unexplained.append(entry)
        else:
            explained.append({**entry, "by": best[1], "distance": round(best[0])})

    return {
        "lights": len(lights),
        "explained": explained,
        "unexplained": unexplained,
        "ok": not unexplained,
        "note": (
            "Emitters are matched on asset NAME, so this is a prompt to look, "
            "not a verdict: an unusually named source reads as unexplained, and "
            "an unlit lantern sitting as decor reads as an explanation. Judge "
            "each finding."
        ),
    }


# --- which art family a map is actually drawn in ----------------------------

_PACK_PATH = re.compile(r"^res://packs/([^/]+)/")

# What an asset outside any pack is counted under: Dungeondraft's own library.
CORE_ASSETS = "core"


def pack_of(asset: str) -> str:
    """The pack id an asset path comes from, or CORE_ASSETS for the stock library."""
    match = _PACK_PATH.match(asset or "")
    return match.group(1) if match else CORE_ASSETS


def pack_census(assets_by_kind: dict[str, list[str]]) -> dict:
    """Count assets per pack, per kind: objects, terrain slots, patterns, paths.

    Packs are drawn in different styles, and a map mixing them reads as a
    collage however well each piece is placed. This is the cheap check for it:
    every count outside the pack family the plan chose is a finding. The pack
    ids are the ones `list_asset_packs` names.
    """
    by_pack: dict[str, dict[str, int]] = {}
    for kind, assets in assets_by_kind.items():
        for asset in assets:
            if not asset:
                continue
            counts = by_pack.setdefault(pack_of(asset), {})
            counts[kind] = counts.get(kind, 0) + 1
    ordered = sorted(by_pack.items(), key=lambda item: -sum(item[1].values()))
    return {
        "packs": [{"pack": pack, "counts": counts} for pack, counts in ordered],
        "pack_count": len(ordered),
    }
