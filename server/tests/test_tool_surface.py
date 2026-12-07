"""Add, never break: no tool or argument a released skill can name may disappear.

Downloaded skills are written against the tool surface of some released
companion, and served only when every tool and argument they use exists here.
A removed or renamed tool would make every such skill fall back to the packed
copy at best, so tools and arguments are only ever added; a rename keeps the
old name as an alias (AGENTS.md, "Tool compatibility").

A changed default is a break too, so the record holds each optional argument's
default; an argument without one there is required.

`docs/tool-surface.json` is the record: every released name stays in it.
Regenerate it after ADDING a tool or argument, from server/:

    python -m tests.test_tool_surface
"""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path

import pytest

from battlemap_mcp import server

ROOT = Path(__file__).resolve().parents[2]
RECORD = ROOT / "docs" / "tool-surface.json"
# The developer-only tools that the public export removes, listed by the
# exporter where it exists; the public tree has neither the file nor the tools.
EXPORTER = ROOT / "tools" / "public_export_runtime.py"


def _developer_only() -> set[str]:
    if not EXPORTER.is_file():
        return set()
    for node in ast.parse(EXPORTER.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(
            getattr(t, "id", None) == "DEVELOPER_COMMANDS" for t in node.targets
        ):
            return set(ast.literal_eval(node.value))
    raise AssertionError("the exporter no longer lists its developer-only tools")


def live_surface() -> dict[str, frozenset[str]]:
    """The tools a released companion registers."""
    hidden = _developer_only()
    return {k: v for k, v in server._tool_arguments().items() if k not in hidden}


def live_defaults(surface: dict[str, frozenset[str]]) -> dict[str, dict[str, object]]:
    """Each optional argument's default, as JSON would carry it."""
    found = {}
    for name in surface:
        parameters = inspect.signature(getattr(server, name)).parameters.values()
        found[name] = {
            p.name: json.loads(json.dumps(p.default))
            for p in parameters
            if p.default is not inspect.Parameter.empty
        }
    return found


def surface_text(
    surface: dict[str, frozenset[str] | list[str]], defaults: dict[str, dict[str, object]]
) -> str:
    def block(values: dict[str, object]) -> str:
        lines = [
            f"  {json.dumps(n)}: {json.dumps(values[n], sort_keys=True)}" for n in sorted(values)
        ]
        return "{\n" + ",\n".join(lines) + "\n}"

    tools = {name: sorted(arguments) for name, arguments in surface.items()}
    return f'{{"schema": 1, "tools": {block(tools)}, "defaults": {block(defaults)}}}\n'


def recorded() -> dict[str, list[str]]:
    return json.loads(RECORD.read_text(encoding="utf-8"))["tools"]


def recorded_defaults() -> dict[str, dict[str, object]]:
    return json.loads(RECORD.read_text(encoding="utf-8"))["defaults"]


def changed_defaults(old: dict, new: dict, arguments: dict) -> list[str]:
    """Recorded arguments whose default changed, or that became required.

    A required argument that gains a default breaks no caller.
    """
    changed = []
    for tool, names in arguments.items():
        for name in names:
            if name not in old.get(tool, {}):
                continue
            now = new.get(tool, {})
            # Compared as text, so True is not 1 and 1 is not 1.0.
            if name not in now:
                changed.append(f"{tool}({name}=) is now required")
            elif json.dumps(now[name], sort_keys=True) != json.dumps(
                old[tool][name], sort_keys=True
            ):
                changed.append(f"{tool}({name}=) was {old[tool][name]!r}, now {now[name]!r}")
    return sorted(changed)


def lost_names(old: dict, new: dict) -> list[str]:
    """Tools and arguments an earlier surface has and a later one lacks."""
    lost = []
    for tool, arguments in old.items():
        if tool not in new:
            lost.append(tool)
        else:
            lost += [f"{tool}({a}=)" for a in sorted(set(arguments) - set(new[tool]))]
    return lost


def test_a_dropped_name_is_reported():
    assert lost_names({"a": ["x", "y"], "b": []}, {"a": ["x"]}) == ["a(y=)", "b"]


def test_no_recorded_tool_or_argument_was_removed():
    lost = lost_names(recorded(), live_surface())
    assert not lost, f"removed (keep the old name as an alias): {lost}"


def test_no_recorded_default_changed():
    broken = changed_defaults(recorded_defaults(), live_defaults(live_surface()), recorded())
    assert not broken, f"a changed default is a break (add a new argument instead): {broken}"


@pytest.mark.parametrize(
    "new,problem",
    [
        ({"t": {"a": True}}, "was False, now True"),
        ({"t": {"a": 0}}, "was False, now 0"),
        ({"t": {}}, "now required"),
    ],
)
def test_a_changed_default_is_reported(new, problem):
    (found,) = changed_defaults({"t": {"a": False}}, new, {"t": ["a", "b"]})
    assert problem in found


def test_a_required_argument_may_gain_a_default():
    assert changed_defaults({"t": {}}, {"t": {"a": 1}}, {"t": ["a"]}) == []


def test_the_record_lists_every_tool_and_argument_there_is():
    live = live_surface()
    assert RECORD.read_text(encoding="utf-8") == surface_text(live, live_defaults(live)), (
        "a tool or argument was added: regenerate docs/tool-surface.json with "
        "`python -m tests.test_tool_surface` from server/"
    )


def regenerated(record: dict, surface: dict, defaults: dict) -> str:
    """The record with new names added. A recorded default is never rewritten,
    so regenerating cannot accept a changed one."""
    tools = {name: set(args) for name, args in record["tools"].items()}
    for name, arguments in surface.items():
        tools.setdefault(name, set()).update(arguments)
    kept = {name: dict(values) for name, values in defaults.items()}
    for name, values in record.get("defaults", {}).items():
        kept.setdefault(name, {}).update(values)
    return surface_text(tools, kept)  # type: ignore[arg-type]


def test_regenerating_adds_names_and_keeps_recorded_defaults():
    record = {"tools": {"t": ["a"]}, "defaults": {"t": {"a": 1}}}
    text = regenerated(record, {"t": frozenset({"a", "b"})}, {"t": {"a": 2, "b": 3}})
    assert json.loads(text) == {
        "schema": 1,
        "tools": {"t": ["a", "b"]},
        "defaults": {"t": {"a": 1, "b": 3}},
    }


if __name__ == "__main__":
    # Only ever adds: a removed name fails the test above before this is needed.
    live = live_surface()
    current = json.loads(RECORD.read_text(encoding="utf-8"))
    RECORD.write_text(
        regenerated(current, live, live_defaults(live)), encoding="utf-8", newline="\n"
    )
    print(f"wrote {RECORD} ({len(recorded())} tools)")
