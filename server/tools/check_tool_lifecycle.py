#!/usr/bin/env python3
"""Check that bridge tool operations enable and release tools safely.

Validate lifecycle helper usage and reject direct disabling of UI-owned tools."""

from __future__ import annotations

import pathlib
import re

from check_gdscript import _mask

ROOT = pathlib.Path(__file__).resolve().parents[2]
MOD = ROOT / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"

# handler -> why its lifecycle deviates from Enable/…/Disable
DELIBERATE = {
    "_select_elements": (
        "selection must survive for a following tool_action; _detach_node "
        "deselects before removing so it can never outlive its elements"
    ),
    "_prefab_controls": "helper; its callers enable the tool",
    "_wall_color": "read-only property access, verified working without Enable",
    "_add_text": "verified working without Enable",
    "_paint_text": (
        "the code _add_text used, moved out for modify_object; checked against Dungeondraft "
        "without Enable for add_text, edits and undo"
    ),
    "_clear_selection": "only calls DeselectAll",
    "_describe": "read-only GetSelectableType",
    "_prop_detach_error": "read-only GetSelectableType, same classification as _describe",
    "_movable_group": "read-only GetSelectableType, same classification as _describe",
    "_set_soft_shadow": "read-only GetSelectableType, same classification as _describe",
    "_set_animated_door": "read-only GetSelectableType, to name a refused element's kind",
    "_cave_mesh": "helper; enables for its caller, which disables",
    "_set_wizard_design": (
        "presses the wizard's radio and calls OnDesignChange, which sets a "
        "field rather than touching Preview/mesh/selection state; exercised "
        "many times live, verified by generating both designs"
    ),
    "_generator_options": (
        "reads the wizard panel's own controls; only holds a Generator "
        "reference to refuse the picker path. The pickers that DO need the "
        "tool enabled are applied by _generate_dungeon, inside its Enable"
    ),
    "_dig_cave": "_cave_mesh enables CaveBrush for it; its error path disables",
    "_place_pattern": (
        "sets properties on PatternShapeTool and adds shapes through the level, "
        "never touching tool state that needs enabling; passes live on every run"
    ),
    "_detach_node": (
        "only calls DeselectAll, to stop a selection outliving its elements; never enables the tool"
    ),
}


# Disable() however it is spelled: called, or called by name.
BARE_DISABLE = (
    r"""\.Disable\s*\(\s*\)|\bcall(?:v|_deferred)?\(\s*["']Disable["']"""
    r"""|\bfuncref\(\s*\w+\s*,\s*["']Disable["']"""
)
_ENABLE = r"\.Enable\(\)|(?<!func )\b_enable_tool\("
_DISABLE = rf"{BARE_DISABLE}|(?<!func )\b_release_tool(?:_named)?\("


def early_returns(masked: str) -> list[str]:
    """Returns between an enable and the first release that leave the tool on."""
    enable = re.search(_ENABLE, masked)
    if not enable:
        return []
    release = re.compile(_DISABLE).search(masked, enable.end())
    if not release:
        return []
    return [
        line.strip()
        for line in masked[enable.end() : release.start()].split("\n")[:-1]
        if re.search(r"\breturn\b", line)
    ]


def release_is_guarded(masked: str) -> bool:
    """_release_tool returns before its Disable when the UI holds the tool."""
    disable = re.search(r"\.Disable\(", masked)
    guard = re.search(r"\bif was_active\s*:\s*return\b", masked)
    return disable is None or (guard is not None and guard.end() < disable.start())


def main() -> int:
    src = MOD.read_text(encoding="utf-8")
    rows = []
    raw = []
    offset = 1
    for block in re.split(r"\n(?=func )", src):
        first_line, offset = offset, offset + block.count("\n") + 1
        code, masked = _mask(block, strings=False), _mask(block)
        m = re.match(r"func (\w+)", block)
        name = m.group(1) if m else ""

        # A bare Disable() outside _release_tool is the crash, not a style point.
        if name != "_release_tool":
            for found in re.finditer(BARE_DISABLE, code):
                line = first_line + code.count("\n", 0, found.start())
                raw.append((line, src.split("\n")[line - 1].strip()))
        elif not release_is_guarded(masked):
            line = first_line
            raw.append((line, "_release_tool must return when was_active, before Disable()"))

        if not name or name.startswith("_debug_"):
            continue
        tools = sorted(set(re.findall(r'Tools\["(\w+)"\]', code)))
        # A tool fetched by .get or by a variable matters once it is enabled.
        # The one ActiveToolName names is the UI's own, which must stay enabled.
        if not tools and re.search(_ENABLE, masked) and "ActiveToolName" not in masked:
            if re.search(r"\bTools(?:\[|\.get\()", masked):
                tools = ["a tool fetched at run time"]
        if not tools:
            continue
        # Match the CALL, not the substring. "Enable" also matches
        # EnableTransformBox, which is how _select_elements passed this check
        # while never enabling SelectTool at all — and calling
        # EnableTransformBox on a cold tool crashes Dungeondraft.
        # _enable_tool/_release_tool ARE the Enable/Disable pair: they wrap the
        # engine calls so the "is the UI still holding this tool?" rule lives in
        # one place. Count them as such.
        has_enable = re.search(_ENABLE, masked) is not None
        has_disable = re.search(_DISABLE, code) is not None
        if name in DELIBERATE:
            continue
        if has_enable and has_disable:
            left_on = early_returns(masked)
            if left_on:
                rows.append((name, tools, "returns before releasing the tool"))
            continue
        state = "no Enable()" if not has_enable else "no Disable() — leaves the tool active"
        rows.append((name, tools, state))

    for lineno, text in raw:
        print(f"{MOD.name}:{lineno}: bare Disable() — use _release_tool: {text}")
    if raw:
        print(
            f"\n{len(raw)} bare Disable() call(s). Disabling the tool the UI has "
            f"selected crashes Dungeondraft every frame; route it through "
            f"_release_tool so the ActiveToolName check cannot be skipped."
        )
        return 1

    for name, tools, state in rows:
        print(f"{MOD.name}: {name} drives {','.join(tools)} — {state}")
    if rows:
        print(
            f"\n{len(rows)} handler(s) to review. Either fix the lifecycle, or add "
            f"an entry to DELIBERATE explaining why it is correct."
        )
        return 1
    print("tool lifecycles: every handler either pairs Enable/Disable or is a reviewed exception")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
