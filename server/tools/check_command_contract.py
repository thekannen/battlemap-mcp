#!/usr/bin/env python3
"""Check that Python tool request keys match their GDScript handlers.

Report unused request keys and required keys that callers can omit."""

from __future__ import annotations

import ast
import pathlib
import re

from check_gdscript import _mask, matches

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVER = ROOT / "server/battlemap_mcp/server.py"
MOD = ROOT / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"

# Injected by BridgeClient.request, never by a tool.
IMPLICIT = {"cmd", "token"}


# Each says whether a key was sent before anything reads it.
GUARD_HELPERS = ("_color_requested",)


def sent_keys(always: dict[str, set[str]] | None = None) -> dict[str, set[str]]:
    """cmd -> keys the Python side can send.

    `always`, when given, is filled with the keys every call site sends whatever
    its arguments: keywords and the splatted dict's literal.
    """
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    out: dict[str, set[str]] = {}
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef):
            continue
        # Which local dict is splatted into bridge.request(**...)? Only that one
        # holds params. Collecting every subscript assignment instead swept up
        # writes to the RESPONSE — `result["after"] = ...` — and reported them
        # as parameters the handler fails to read.
        splatted = {
            kw.value.id
            for node in ast.walk(fn)
            if isinstance(node, ast.Call)
            for kw in node.keywords
            if kw.arg is None and isinstance(kw.value, ast.Name)
        }

        # Keys accumulated into that params dict inside this function, and the
        # ones its literal starts with, which are there on every path.
        bag: set[str] = set()
        literal: set[str] = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign):
                tgt = node.targets[0]
                if (
                    isinstance(tgt, ast.Name)
                    and tgt.id in splatted
                    and isinstance(node.value, ast.Dict)
                ):
                    literal |= {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
                    bag |= literal
                elif (
                    isinstance(tgt, ast.Subscript)
                    and isinstance(tgt.value, ast.Name)
                    and tgt.value.id in splatted
                    and isinstance(tgt.slice, ast.Constant)
                ):
                    bag.add(tgt.slice.value)
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if not (isinstance(f, ast.Attribute) and f.attr == "request"):
                continue
            if not (node.args and isinstance(node.args[0], ast.Constant)):
                continue
            cmd = node.args[0].value
            keys = {kw.arg for kw in node.keywords if kw.arg}
            sure = set(keys)
            if any(kw.arg is None for kw in node.keywords):
                keys |= bag
                sure |= literal
            if always is not None:
                always[cmd] = always[cmd] & sure if cmd in always else sure
            out.setdefault(cmd, set()).update(keys)
    return out


def read_keys() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """cmd -> (all keys read, keys read unguarded via req["k"])."""
    src = MOD.read_text(encoding="utf-8")
    # Only the `match cmd:` block, so a `!= "yes":` guard followed by a return
    # on the next line cannot be mistaken for a dispatch entry.
    body = src.split("\tmatch cmd:\n", 1)[1].split("\nfunc ", 1)[0]
    dispatch = dispatch_entries(body)

    bodies: dict[str, str] = {}
    for block in re.split(r"\n(?=func )", src):
        m = re.match(r"func (_\w+)", block)
        if m:
            bodies[m.group(1)] = block

    def keys_in(handler: str, seen: set[str]) -> tuple[set[str], set[str]]:
        if handler in seen or handler not in bodies:
            return set(), set()
        seen.add(handler)
        code = _mask(bodies[handler], strings=False)
        masked = _mask(bodies[handler])

        def found(pattern: str) -> list[str]:
            # Not in a string, and not the tail of another name (light_req).
            return [m.group(1) for m in matches(rf"(?<!\w){pattern}", code, masked)]

        request = r"req(?:uest)?"
        hard = set(found(rf'{request}\["(\w+)"\]'))
        got = set(found(rf'{request}\.get\("(\w+)"'))
        # req.key, but not a Dictionary method such as req.size().
        dotted = set(found(rf"{request}\.(\w+)\b(?!\s*\()"))
        guarded = got | set(found(rf'{request}\.has\("(\w+)"\)'))
        for helper in GUARD_HELPERS:
            guarded |= set(found(rf'{helper}\(\s*{request}\s*,\s*"(\w+)"'))
        # has() alone reads nothing, so it never makes a sent key "read".
        allk = hard | got | dotted
        # Helpers that take req and read more keys out of it.
        for helper in re.findall(r"(_\w+)\([^()\n]*\breq\b", masked):
            a, h = keys_in(helper, seen)
            allk |= a
            hard |= h
        return allk, hard - guarded

    read: dict[str, set[str]] = {}
    unguarded: dict[str, set[str]] = {}
    for cmd, handlers in dispatch.items():
        read[cmd], unguarded[cmd] = set(), set()
        for handler in handlers:
            a, h = keys_in(handler, set())
            read[cmd] |= a
            unguarded[cmd] |= h
    return read, unguarded


def dispatch_entries(body: str) -> dict[str, list[str]]:
    """cmd -> the handlers its match arm calls, however the arm is written."""
    entries: dict[str, list[str]] = {}
    current: list[str] = []
    for line in _mask(body, strings=False).split("\n"):
        arm = re.match(r'\t\t((?:"\w+"\s*,\s*)*"\w+")\s*:(.*)$', line)
        if arm:
            current = re.findall(r'"(\w+)"', arm.group(1))
            for cmd in current:
                entries[cmd] = []
            line = arm.group(2)
        elif not line.startswith("\t\t\t"):
            if line.strip():
                current = []
            continue
        for cmd in current:
            entries[cmd] += re.findall(r"(?<![\w.])(_\w+)\(", line)
    return entries


def main() -> int:
    always: dict[str, set[str]] = {}
    sent = sent_keys(always)
    read, unguarded = read_keys()
    problems = []

    for cmd, keys in sorted(sent.items()):
        if cmd not in read:
            problems.append(f"UNKNOWN {cmd} — a tool sends it and the mod does not dispatch it")
            continue
        for k in sorted(keys - read[cmd] - IMPLICIT):
            problems.append(f"UNREAD  {cmd}.{k} — tool sends it, handler never reads it")
        for k in sorted(unguarded[cmd] - always[cmd] - IMPLICIT):
            how = "only sometimes sends it" if k in keys else "never sends it"
            problems.append(f'MISSING {cmd}.{k} — handler reads req["{k}"] unguarded, tool {how}')

    for cmd in sorted(set(read) - set(sent)):
        if cmd.startswith("debug_"):
            continue  # deliberately not exposed as tools; see the debug_ handlers
        problems.append(f"UNREACHABLE {cmd} — handler exists, no MCP tool calls it")

    for p in problems:
        print(p)
    if problems:
        print(f"\n{len(problems)} command-contract problem(s).")
        return 1
    print(
        f"command contract: {len(sent)} commands, every key sent is read and every "
        f"unguarded key is sent"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
