#!/usr/bin/env python3
"""Check color validation, tool restoration after level changes, and saveable nodes.

Run python tools/check_engine_guards.py before testing bridge changes live."""

from __future__ import annotations

import pathlib
import re

from check_gdscript import _mask, matches

ROOT = pathlib.Path(__file__).resolve().parents[2]
MOD = ROOT / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"

# Reads a colour from the request but is validated somewhere else.
COLOUR_DELIBERATE = {
    "_wall_color": "helper; _draw_wall validates before calling it",
    "_place_object_tinted": "reached only through _place_object, which validates",
}

# Frees or rebuilds the current level's node tree.
LEVEL_TEARDOWN = re.compile(r"\.(DeleteLevel|CreateLevel|SetLevel)\(")
# Creates a node on the map. Excluded: levels, and the bridge's own settings panel.
_CREATE_NAMES = (
    r"Create(?!Level\b|ModTool\b|Label\b)\w+|Add[A-Z]\w*|Draw[A-Z]\w*"
    r"|GetOrMake\w+|EmbedObject|Confirm"
)
# Called directly, or by name through call().
CREATES_MAP_NODE = (
    rf"""\.(?:({_CREATE_NAMES})\(|call(?:_deferred)?\(\s*["']({_CREATE_NAMES})["'])"""
)
# Calls the pattern above matches that create nothing on the map.
NOT_A_CREATE = {
    "AddToSearchTable": "registers an existing prop for selection",
    "AddAccessRule": "PowerShell text inside the token-storage script string",
}
ENGINE_SAVEABLE = {
    "AddWall": "Walls.AddWall (draw_wall, build_room)",
    "AddPortal": "Wall.AddPortal (add_portal on a wall)",
    "DrawRect": "pattern, floor and water shape tools",
    "DrawPolygon": "pattern, floor and water shape tools",
    "GetOrMakeMaterialMesh": "a level's material mesh (paint_material)",
    "Confirm": "ObjectTool/PrefabTool place as the user's click does",
    "EmbedObject": "ObjectTool.EmbedObject (import_image)",
}
# Group 1 or 2 is the node that was marked.
SAVEABLE_MARK = r'\b(\w+)\.set_meta\("preview"|\b_mark_saveable\(\s*([\w.]+)'
SAVEABLE_DELIBERATE: dict[str, str] = {
    # The bridge's own panel in Dungeondraft's Settings tools. CreateButton,
    # CreateCheckButton, CreateSeparator and the rest build UI controls in the
    # tool panel, never a node on the map, so there is nothing to save.
    "_register_tool": "ToolPanel Create* calls build panel UI, not map nodes",
}

# function -> (how many sort() calls were reviewed, what the arrays hold)
SORTS_SCALARS: dict[str, tuple[int, str]] = {
    "_log_args": (1, "formatted 'key=value' strings"),
    "_manifest_signature": (1, "pack id strings"),
    "_fill_region": (1, "float crossing positions"),
    "_layers_supported": (1, "tool name strings"),
    "_list_tool_controls": (1, "formatted control description strings"),
}

REARM_DELIBERATE = {
    "_open_map": "ForceOpenMap rebuilds the editor; verified the tool survives",
}


def functions(src: str):
    """(name, body) for every func in the file."""
    for block in re.split(r"\n(?=func )", src):
        m = re.match(r"func (\w+)", block)
        if m:
            yield m.group(1), block


# A refusal assigned to a name that is tested at once and returned.
_GATE = r'var (\w+) = {call}\n\s*if \1 != "": return _err\(\1\)\n'
# function -> (the gate, the first change it must come before)
PREFLIGHT = {
    "_do_undo": (
        _GATE.format(call=r"_history_refusal\(_undo_stack\.back\(\), true\)"),
        "_undo_stack.pop_back()",
    ),
    "_do_redo": (
        _GATE.format(call=r"_history_refusal\(_redo_stack\.back\(\), false\)"),
        "_redo_stack.pop_back()",
    ),
    "_delete_element": (_GATE.format(call=r"_prop_detach_error\(.*\)"), "_detach_node("),
    "_delete_elements": (_GATE.format(call=r"_prop_detach_error\(.*\)"), "_detach_node("),
}


def preflight_problems(name: str, code: str) -> list[str]:
    if name == "_history_refusal":
        if re.search(r"blocked = _prop_detach_history_error\(", code) and "return blocked" in code:
            return []
        return [f"{name} no longer returns the prop preflight's refusal"]
    if name not in PREFLIGHT:
        return []
    gate, change = PREFLIGHT[name]
    asked = re.search(gate, code)
    first = code.find(change)
    if asked is None or first < asked.end():
        return [f"{name}: the preflight must be returned on refusal before {change}"]
    # A batch detaches in a later loop, so every entry has been asked by then.
    if name == "_delete_elements" and not re.search(r"^\tfor ", code[asked.end() : first], re.M):
        return [f"{name}: the preflight loop must finish before the loop that detaches"]
    return []


# A dictionary that came from the request: it, one batch entry, or one spec.
_REQUEST_DICT = r"(?:request|req|entry|spec|\w+_req)"
_KEY = r"""(?:\[\s*["'](\w+)["']|\.get\(\s*["'](\w+)["']|\.(?!get\b)(\w+)\b(?!\s*\())"""


def colour_problems(name: str, code: str, masked: str) -> list[str]:
    """1. Every colour read from the request is validated first."""
    if name in COLOUR_DELIBERATE:
        return []
    # A local assigned straight from the request carries its dictionary and key.
    local = {
        m.group(1): (m.group(2), m.group(3) or m.group(4) or m.group(5))
        for m in matches(rf"\bvar\s+(\w+)\s*:?=\s*({_REQUEST_DICT}){_KEY}", code, masked)
    }
    read = set()
    for pattern in (
        rf"(?<![\w.])_color\(\s*(\w+){_KEY}",
        rf"(?<![\w.])Color\(\s*({_REQUEST_DICT}){_KEY}",
    ):
        for m in matches(pattern, code, masked):
            read.add((m.group(1), m.group(2) or m.group(3) or m.group(4)))
    for m in matches(r"(?<![\w.])_?[Cc]olor\(\s*(\w+)\s*[,)]", code, masked):
        if m.group(1) in local:
            read.add(local[m.group(1)])
    guarded = set()
    for m in matches(r"""\b_color_requested\(\s*(\w+)\s*,\s*["'](\w+)["']""", code, masked):
        guarded.add((m.group(1), m.group(2)))
    for m in matches(r"\b_bad_color\(\s*(\w+)\s*,\s*\[([^\]]*)\]", code, masked):
        guarded |= {(m.group(1), key) for key in re.findall(r"""["'](\w+)["']""", m.group(2))}
    if any(matches(r"\b_modulate_requested\(req\)", code, masked)):
        guarded.add(("req", "modulate"))
    return [
        f"{name} reads {source}['{key}'] as a colour without validating it — "
        f"_color() will silently substitute a default"
        for source, key in sorted(read - guarded)
    ]


def rearm_problems(name: str, masked: str) -> list[str]:
    """2. A level teardown is followed by a re-arm on every path."""
    teardowns = list(LEVEL_TEARDOWN.finditer(masked))
    if not teardowns or name in REARM_DELIBERATE:
        return []
    rest = masked[teardowns[-1].end() :]
    # When the call's own result is null nothing was torn down, so that return
    # needs no re-arm.
    line = masked[masked.rfind("\n", 0, teardowns[-1].start()) + 1 : teardowns[-1].start()]
    result = re.match(r"\s*var\s+(\w+)\s*:?=", line)
    if result:
        rest = re.sub(rf"\bif\s+{result.group(1)}\s*==\s*null\s*:\s*return\b", "", rest)
    rearm = rest.find("_rearm_active_tool()")
    if rearm >= 0 and not re.search(r"\breturn\b", rest[:rearm]):
        return []
    return [
        f"{name} calls {teardowns[-1].group(1)} without _rearm_active_tool() after "
        f"it on every path — the UI's tool keeps ticking against the freed level's Preview"
    ]


def _unconditional_marks(code: str, masked: str, create_at: list[int]) -> int:
    """Marks that run whenever their create does, one node counted once."""

    def indent_of(at: int) -> int:
        line = code[code.rfind("\n", 0, at) + 1 : at]
        return len(line) - len(line.lstrip("\t "))

    pending = 0
    events = [(at, None) for at in create_at]
    for m in matches(SAVEABLE_MARK, code, masked):
        events.append((m.start(), m.group(1) or m.group(2)))
    marked: set[str] = set()
    depth = 0
    for at, node in sorted(events):
        if node is None:
            pending += 1
            depth = indent_of(at)
            continue
        line = code[code.rfind("\n", 0, at) + 1 : at].strip()
        guard = re.match(r"(?:if|elif|else|while)\b(.*):", line)
        # "if node != null:" is no condition on a node that was just made.
        null_check = re.compile(rf"\s*{re.escape(node)}\s*(?:!=\s*null)?\s*")
        if guard and not null_check.fullmatch(guard.group(1)):
            continue
        if indent_of(at) > depth and pending:
            above = code[: code.rfind("\n", 0, at)].rstrip().rsplit("\n", 1)[-1].strip()
            opener = re.match(r"(?:if|elif)\b(.*):$", above)
            if opener and not null_check.fullmatch(opener.group(1)):
                continue
        if pending and node not in marked:
            pending -= 1
            marked.add(node)
    return len(marked)


def saveable_problems(name: str, code: str, masked: str) -> list[str]:
    """3. Every node the bridge creates is marked saveable."""
    if name in SAVEABLE_DELIBERATE:
        return []
    found = [
        (m.group(1) or m.group(2), m.start())
        for m in matches(CREATES_MAP_NODE, code, masked)
        if (m.group(1) or m.group(2)) not in NOT_A_CREATE
        and (m.group(1) or m.group(2)) not in ENGINE_SAVEABLE
    ]
    # A node made without an engine Create* and put into the tree.
    made = {
        m.group(1)
        for m in matches(
            r"\bvar\s+(\w+)\s*:?=\s*[\w.]+\.(?:new|instance|duplicate)\(", code, masked
        )
    }
    # Called directly, or by name through call() and call_deferred().
    added = r"""\badd_child\(\s*(\w+)|\bcall(?:_deferred)?\(\s*["']add_child["']\s*,\s*(\w+)"""
    for m in matches(added, code, masked):
        if (m.group(1) or m.group(2)) in made:
            found.append(("add_child", m.start()))
    if not found:
        return []
    marks = _unconditional_marks(code, masked, [at for _, at in found])
    if marks >= len(found):
        return []
    calls = ", ".join(call for call, _ in found)
    return [
        f"{name} has {len(found)} creates ({calls}) and {marks} saveable mark(s) that "
        f"always run; each result needs its own. Each collection's Save() reads its "
        f"`preview` metadata, and a node without it has broken "
        "saving more than once"
    ]


def panel_problems(name: str, code: str, masked: str) -> list[str]:
    problems = []
    panel = name.startswith("_on_panel_")
    if name != "_on_panel_pause":
        # The member's own declaration sits at column 0, between functions.
        assigned = any(
            not re.match(r"var\s+$", masked[masked.rfind("\n", 0, m.start()) + 1 : m.start()])
            for m in re.finditer(r"\b_paused\s*=(?!=)", masked)
        )
        by_name = any(matches(r"""\bset(?:_deferred)?\(\s*["']_paused["']""", code, masked))
        if assigned or by_name:
            problems.append(
                f"{name} changes Pause; only the panel's _on_panel_pause may, "
                f"so an assistant cannot unpause itself"
            )
    if not panel:
        called = re.search(r"(?<!func )\b(_on_panel_\w+)\(", masked)
        if called is None:
            by_string = r"""\bcall(?:v|_deferred)?\(\s*["'](_on_panel_\w+)["']"""
            called = next(matches(by_string, code, masked), None)
        if called:
            problems.append(
                f"{name} calls {called.group(1)}, which only the user's panel may drive"
            )
    if not panel and name != "_panel_write_setting":
        writes = re.search(r"\bFile\.WRITE|\.store_\w+\(|\b_write_json_file\(", masked)
        names_file = re.search(r"\b_settings_path\(\)|\bSETTINGS_FILE\b", masked)
        if "_panel_write_setting(" in masked or (writes and names_file):
            problems.append(
                f"{name} writes the panel's settings file; only _on_panel_* "
                f"handlers, which the user drives, may do that"
            )
    return problems


def sort_problems(name: str, masked: str) -> list[str]:
    """5. sort() only where the array is known to hold scalars."""
    found = len(re.findall(r"\.sort\(\s*\)", masked))
    reviewed, _why = SORTS_SCALARS.get(name, (0, ""))
    if found <= reviewed:
        return []
    return [
        f"{name} has {found} sort() call(s) and {reviewed} reviewed. Godot 3.4's "
        f"Array < Array is inconsistent and sort() on an array holding arrays "
        f"crashed Dungeondraft; if this array only ever holds strings or numbers, "
        f"add it to SORTS_SCALARS with what it holds"
    ]


# Calls the project guide forbids outright. None has a use in the mod today.
NEVER = {
    r"\bLevel\w*\.Layers\b|\blevel\w*\.Layers\b": "reads Level.Layers, which crashed Dungeondraft",
    r"\bMouseZoom\(": "calls Camera.MouseZoom, which is not a setter",
    r"\.CreateMesh\(": "calls CreateMesh, which emptied a live water mesh",
    r"\bGetToolPanel\(": "calls Toolset.GetToolPanel, which crashed Dungeondraft",
}


def never_problems(name: str, masked: str) -> list[str]:
    return [f"{name} {why}" for pattern, why in NEVER.items() if re.search(pattern, masked)]


def main() -> int:
    src = MOD.read_text(encoding="utf-8")
    problems: list[str] = []

    for name, body in functions(src):
        if name.startswith("_debug_"):
            continue  # throwaway probes, excluded like the lifecycle check does
        code, masked = _mask(body, strings=False), _mask(body)
        found = (
            preflight_problems(name, code)
            + colour_problems(name, code, masked)
            + rearm_problems(name, masked)
            + saveable_problems(name, code, masked)
            + panel_problems(name, code, masked)
            + sort_problems(name, masked)
            + never_problems(name, masked)
        )
        problems += [f"{MOD.name}: {p}" for p in found]

    for p in problems:
        print(p)
    if problems:
        print(
            f"\n{len(problems)} problem(s). Either add the guard, or add the "
            f"handler to COLOUR_DELIBERATE / REARM_DELIBERATE / "
            f"SAVEABLE_DELIBERATE with the reason."
        )
        return 1
    print(
        "engine guards: every request colour is validated before use, every "
        "level teardown re-arms the UI's tool, every created node is marked "
        "saveable or made through an engine path that marks it, the history "
        "preflight gates every detach, "
        "only the user's panel changes Pause or the panel settings, and no "
        "array of arrays is sorted"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
