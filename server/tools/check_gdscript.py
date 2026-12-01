#!/usr/bin/env python3
"""Check bridge source for common GDScript syntax and consistency errors.

Run this offline check before starting Dungeondraft with an edited bridge."""

from __future__ import annotations

import pathlib
import re
import sys
from dataclasses import dataclass

# GDScript's own reserved words, as its tokenizer sees them. A local `var tool`
# happens to parse (this mod has several), but a PARAMETER named `tool` is a hard
# parse error — "The identifier "tool" isn't declared in the current scope" —
# which takes down Dungeondraft's entire mod subsystem for the session. That
# asymmetry is exactly why it is easy to write: the same word is fine one line
# up. Checked on parameters only, because that is the form that actually fails.
RESERVED = {
    "and",
    "as",
    "assert",
    "break",
    "breakpoint",
    "case",
    "class",
    "class_name",
    "const",
    "continue",
    "do",
    "elif",
    "else",
    "enum",
    "export",
    "extends",
    "false",
    "for",
    "func",
    "if",
    "in",
    "is",
    "master",
    "mastersync",
    "match",
    "not",
    "null",
    "onready",
    "or",
    "pass",
    "preload",
    "puppet",
    "puppetsync",
    "remote",
    "remotesync",
    "return",
    "self",
    "setget",
    "signal",
    "slave",
    "static",
    "switch",
    "sync",
    "tool",
    "true",
    "var",
    "void",
    "while",
    "yield",
}

ROOT = pathlib.Path(__file__).resolve().parents[2]
MOD = ROOT / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"
# Every .gd file in the mod is parsed by Dungeondraft at launch, and a failure in
# any one of them takes the whole mod down — not just that script. So they all
# get checked, not only the bridge.
MOD_DIR = ROOT / "mod/battlemap-mcp-bridge/scripts"


def _mask(src: str, strings: bool = True) -> str:
    """Blank out strings and comments, keeping every offset and newline.

    With `strings=False` the strings are kept and only comments are blanked.
    """
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == "#":
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
        elif c in "\"'":
            q = c
            out.append(q)
            i += 1
            while i < n and src[i] != q:
                if src[i] == "\\" and i + 1 < n:
                    out.append("  " if strings else src[i : i + 2])
                    i += 2
                    continue
                out.append("\n" if src[i] == "\n" else " " if strings else src[i])
                i += 1
            if i < n:
                out.append(q)
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def matches(pattern: str, code: str, masked: str):
    """Matches in comment-free `code` that do not start inside a string.

    `code` is _mask(src, strings=False) and `masked` is _mask(src): the same
    offsets, differing only where `code` still holds a string's contents.
    """
    for m in re.finditer(pattern, code):
        if masked[m.start()] == code[m.start()]:
            yield m


def _split_args(text: str) -> list[str]:
    """Split on top-level commas; an empty or blank list means no arguments."""
    parts: list[str] = []
    depth, start = 0, 0
    for i, c in enumerate(text):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [p for p in parts if p.strip()]


def _balanced(masked: str, open_at: int) -> int | None:
    """Index of the ')' closing the '(' at open_at, or None."""
    depth = 0
    for i in range(open_at, len(masked)):
        if masked[i] in "([{":
            depth += 1
        elif masked[i] in ")]}":
            depth -= 1
            if depth == 0:
                return i
    return None


@dataclass
class Statement:
    """One logical line of masked source: wrapped lines joined into one."""

    line: int
    indent: str
    text: str


# A block opener that must carry its ':' on the same logical line.
_NEEDS_COLON = re.compile(r"(?:static\s+)?(?:if|elif|else|for|while|match|func|class)\b")
# A statement cannot end on any of these, nor start with the second set.
_TRAILING_OPERATOR = re.compile(r"(?:[-+*/%&|=<>!,^]|(?<!\d)\.|\b(?:and|or|not|in|is|if|else))$")
_LEADING_OPERATOR = re.compile(r"(?:(?:and|or|in|is)\b|[+*/%&|^<>]|==|!=)")
_PAIRS = {")": "(", "]": "[", "}": "{"}


def _top_level_colon(text: str) -> int:
    """Index of the first ':' outside every bracket, or -1."""
    depth = 0
    for i, c in enumerate(text):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == ":" and depth == 0:
            return i
    return -1


def statements(masked: str) -> tuple[list[Statement], list[tuple[int, str]]]:
    """The file as logical lines, plus the bracket and line-break problems.

    Godot 3.4.2 skips a newline only inside parentheses and between the elements
    of an array or dictionary. A value broken across lines inside a `{` or `[`
    with no `(` open is a parse error, and it killed the mod on launch.
    """
    out: list[Statement] = []
    problems: list[tuple[int, str]] = []
    lines = masked.split("\n")
    stack: list[tuple[str, int]] = []
    open_statement: Statement | None = None

    def unclosed() -> None:
        char, line = stack[0]
        problems.append((line, f"'{char}' is never closed"))
        stack.clear()

    for index, line in enumerate(lines):
        n = index + 1
        code = line.rstrip()
        # A new function at column 0 ends whatever an unclosed bracket swallowed.
        if stack and re.match(r"(?:static\s+)?func\s", code):
            unclosed()
            if open_statement:
                out.append(open_statement)
                open_statement = None
        if not code.strip():
            continue
        if open_statement is None:
            indent = code[: len(code) - len(code.lstrip(" \t"))]
            open_statement = Statement(n, indent, "")
        for char in code:
            if char in "([{":
                stack.append((char, n))
            elif char in _PAIRS:
                if stack and stack[-1][0] == _PAIRS[char]:
                    stack.pop()
                else:
                    problems.append((n, f"'{char}' closes nothing, or the wrong bracket"))
        continued = code.endswith("\\")
        open_statement.text += " " + code.removesuffix("\\").strip()
        if stack and not continued and all(char != "(" for char, _ in stack):
            following = next((x.strip() for x in lines[index + 1 :] if x.strip()), "")
            if not code.endswith((",", "{", "[")) and not following.startswith(("}", "]", ")")):
                problems.append(
                    (
                        n,
                        "an expression breaks inside a { or [ with no ( open — Godot "
                        "will not continue it. Wrap the value in parentheses.",
                    )
                )
        if not stack and not continued:
            open_statement.text = open_statement.text.strip()
            out.append(open_statement)
            open_statement = None
    if stack:
        unclosed()
    if open_statement:
        open_statement.text = open_statement.text.strip()
        out.append(open_statement)
    return out, problems


def check_structure(masked: str) -> tuple[list[Statement], list[tuple[int, str]]]:
    """Layout rules over logical lines: blocks, continuations, colons."""
    stmts, problems = statements(masked)
    uses_tabs = any("\t" in st.indent for st in stmts)
    constants = set(re.findall(r"^const\s+(\w+)", masked, re.M))
    levels = [""]
    previous: Statement | None = None
    for st in stmts:
        text, n = st.text, st.line
        if uses_tabs and " " in st.indent and "\t" not in st.indent:
            problems.append((n, "indented with spaces in a tab-indented file"))
        opens = previous is not None and previous.text.endswith(":")
        outer = levels[-1]
        if opens:
            if len(st.indent) > len(outer):
                levels.append(st.indent)
            else:
                problems.append((previous.line, "a line ending ':' has no body"))
        elif len(st.indent) > len(outer):
            problems.append(
                (
                    n,
                    "indented under a line that opens no block — GDScript continues "
                    "a statement only inside brackets or after a \\",
                )
            )
        if len(st.indent) < len(levels[-1]):
            while len(st.indent) < len(levels[-1]):
                levels.pop()
            if st.indent != levels[-1]:
                problems.append((n, "this dedent matches no enclosing block"))
        previous = st

        if _TRAILING_OPERATOR.search(text):
            problems.append(
                (
                    n,
                    "line ends with an operator outside any ( or [ — GDScript will "
                    "not continue it onto the next line, and a { does not count. "
                    "Wrap the expression in parentheses.",
                )
            )
        if _LEADING_OPERATOR.match(text):
            problems.append((n, "statement starts with an operator"))
        colon = _top_level_colon(text)
        if _NEEDS_COLON.match(text) and colon < 0:
            problems.append((n, "this line needs a ':'"))
        if re.match(r"(?:if|elif|while)\b", text):
            head = text if colon < 0 else text[:colon]
            if re.search(r"(?<![=!<>+\-*/%&|^:])=(?!=)", head):
                problems.append((n, "assignment in a condition"))
        target = re.match(r"(\w+)\s*(?:[-+*/%&|^]|<<|>>)?=(?!=)", text)
        if target and target.group(1) in constants:
            problems.append((n, f"assigns to the constant {target.group(1)}"))
    if previous is not None and previous.text.endswith(":"):
        problems.append((previous.line, "a line ending ':' has no body"))
    return stmts, problems


# Godot 4 and Python spellings, none of which Godot 3.4.2 parses.
FOREIGN_SYNTAX: list[tuple[str, str]] = [
    (r"\bfunc\s*\(", "a lambda"),
    (r"\bawait\b", "await"),
    (r"\bArray\s*\[", "a typed array"),
    (r"\bsuper\b", "super"),
    (r"^\s*@\w+", "an @ annotation"),
    (r"\bstatic\s+var\b", "static var"),
    (r"\bnot\s+in\b", "'not in'"),
    (r"\bis\s+not\b", "'is not'"),
    (r"&[\"']", "a StringName literal"),
    (r"\b[fr][\"']", "a string prefix"),
    (r"\bfor\s+\w+\s*:\s*\w+\s+in\b", "a typed for variable"),
    (r"\belse\s+if\b", "'else if'"),
    (r"^\s*(?:try|except|finally)\s*:", "try/except"),
    (r"\w\[[^\[\]{}\"'?]*(?<![\s\[]):[^\[\]{}\"'=]*\]", "a slice"),
    (r"\b(?:if|elif|while)\b.*\(\s*\w+\s*:=", "a walrus"),
    (r"\?", "a ? : conditional"),
]


def check_foreign_syntax(masked: str) -> list[tuple[int, str]]:
    problems = []
    for n, line in enumerate(masked.split("\n"), 1):
        for pattern, what in FOREIGN_SYNTAX:
            if re.search(pattern, line):
                problems.append((n, f"{what} is not Godot 3.4 syntax"))
    for m in re.finditer(r",\s*\)", masked):
        problems.append(
            (
                masked.count("\n", 0, m.start()) + 1,
                "comma before ) — Godot 3 allows a trailing comma only before ] or }",
            )
        )
    # Quotes survive masking in pairs, so an odd one is a string left open.
    for n, line in enumerate(masked.split("\n"), 1):
        if line.count('"') % 2 or line.count("'") % 2:
            problems.append((n, "a string runs past the end of its line"))
            break
    return problems


@dataclass
class Function:
    name: str
    line: int
    params: list[str]
    required: int


def functions(masked: str) -> list[Function]:
    """Every func in the file, with its parameter names, however it is wrapped."""
    found = []
    line, counted = 1, 0
    for m in re.finditer(r"^[ \t]*(?:static\s+)?func\s+(\w+)\s*\(", masked, re.M):
        line, counted = line + masked.count("\n", counted, m.start()), m.start()
        end = _balanced(masked, m.end() - 1)
        if end is None:
            continue
        parts = _split_args(masked[m.end() : end])
        found.append(
            Function(
                m.group(1),
                line,
                [re.split(r"[:=]", part)[0].strip() for part in parts],
                sum(1 for part in parts if "=" not in part),
            )
        )
    return found


def _literal(src: str, start: int, end: int) -> str | None:
    """The text of an argument that is one string literal, else None."""
    text = src[start:end].strip()
    m = re.fullmatch(r"([\"'])(\w+)\1", text)
    return m.group(2) if m else None


def _arguments(masked: str, open_at: int, close_at: int) -> list[tuple[int, int]]:
    """(start, end) of each top-level argument between two parentheses."""
    spans, start = [], open_at + 1
    for part in _split_args(masked[open_at + 1 : close_at]):
        at = masked.index(part, start)
        spans.append((at, at + len(part)))
        start = at + len(part)
    return spans


def check_own_call_arity(src: str) -> list[str]:
    """Calls to this script's own functions that cannot work.

    Godot skips a wrong argument count without a parse error:
    `_clear_selection({})` against `func _clear_selection()` ran as a silent
    no-op and cost a fix its effect. A function named by string, for
    call_deferred, call, funcref or connect, fails the same quiet way.
    """
    masked = _mask(src)
    arity = {f.name: (f.required, len(f.params)) for f in functions(masked)}
    problems: list[str] = []

    def report(at: int, text: str) -> None:
        problems.append(f"{MOD.name}:{masked.count(chr(10), 0, at) + 1}: {text}")

    def fits(at: int, name: str, given: int) -> None:
        low, high = arity[name]
        if not low <= given <= high:
            want = str(low) if low == high else f"{low}-{high}"
            report(at, f"{name}() called with {given} argument(s), its definition takes {want}")

    for m in re.finditer(r"(?:(?<![\w.])|(?<=\bself\.))([A-Za-z_]\w*)\s*\(", masked):
        name = m.group(1)
        if name not in arity or re.search(
            r"\bfunc\s+$", masked[max(0, m.start() - 40) : m.start()]
        ):
            continue
        end = _balanced(masked, m.end() - 1)
        if end is not None:
            fits(m.start(), name, len(_split_args(masked[m.end() : end])))

    for m in re.finditer(r"\b(call_deferred|call|funcref|connect)\s*\(", masked):
        kind = m.group(1)
        end = _balanced(masked, m.end() - 1)
        if end is None:
            continue
        spans = _arguments(masked, m.end() - 1, end)
        words = [src[a:b].strip() for a, b in spans]
        receiver = re.search(r"([\w\])]*)\.$", masked[max(0, m.start() - 80) : m.start()])
        by_name = kind in ("call_deferred", "call")
        position = {"funcref": 1, "connect": 2}.get(kind, 0)
        if by_name:
            if receiver and receiver.group(1) != "self":
                continue
        elif words[position - 1 : position] != ["self"]:
            continue
        if len(spans) <= position:
            continue
        name = _literal(src, *spans[position])
        if name is None:
            continue
        if name not in arity:
            # An engine method called by name ("add_child") is not ours to check.
            if name.startswith("_") or kind in ("funcref", "connect"):
                report(m.start(), f"{kind} names no function of this script: {name}()")
        elif by_name:
            fits(m.start(), name, len(spans) - 1)
        elif kind == "connect" and len(words) > 3 and words[3].startswith("["):
            binds = len(_split_args(words[3][1:-1]))
            if binds > arity[name][1]:
                report(m.start(), f"connect binds {binds} values, {name}() takes {arity[name][1]}")
    return problems


# Reserved as a parameter name (RESERVED) is wider than as any other name: a
# local `var tool` parses, and the mod has several.
NEVER_A_NAME = RESERVED - {
    "case",
    "do",
    "master",
    "mastersync",
    "puppet",
    "puppetsync",
    "remote",
    "remotesync",
    "slave",
    "switch",
    "sync",
    "tool",
    "void",
}

# Dungeondraft prepends `var Global` and `var Script` to every mod it compiles.
HEADER_GLOBALS = {"Global", "Script"}
# The engine's own names the mod uses. A new one belongs here once the mod has
# loaded with it; anything else bare and undeclared is a parse error.
GODOT_GLOBALS = set(
    """
    Array BaseButton BitMap CanvasItem CheckBox ClassDB Color Control Dictionary
    Directory ERR_FILE_UNRECOGNIZED Engine File Geometry INF Image ImageTexture ItemList
    JSON Label Marshalls Node2D OK OS Performance Polygon2D PoolByteArray
    PoolStringArray PoolVector2Array ProjectSettings RandomNumberGenerator Range Rect2 RegEx
    ShaderMaterial Sprite StreamPeerTCP String TCP_Server TYPE_ARRAY TYPE_BOOL
    TYPE_COLOR TYPE_DICTIONARY TYPE_INT TYPE_NIL TYPE_OBJECT TYPE_RAW_ARRAY TYPE_REAL
    TYPE_REAL_ARRAY TYPE_STRING TYPE_VECTOR2 Texture Transform2D Vector2 abs bool
    call_deferred ceil clamp deg2rad emit_signal float floor funcref get_script int
    is_inf is_instance_valid is_nan load log max min rad2deg range round stepify str
    typeof weakref
    """.split()
)


# The words a line at column 0 may start with.
TOP_LEVEL = set(
    """
    class class_name const enum export extends func master onready puppet remote
    remotesync mastersync puppetsync signal static sync tool var
    """.split()
)


def check_names(masked: str, stmts: list[Statement]) -> list[tuple[int, str]]:
    """Declarations: reserved words, duplicates, shadowing and undeclared names."""
    problems: list[tuple[int, str]] = []
    funcs = {f.line: f for f in functions(masked)}
    top: dict[str, int] = {}
    members: set[str] = {f.name for f in funcs.values()}
    for st in stmts:
        if st.indent:
            continue
        m = re.match(r"(?:(?:onready|export(?:\s*\([^)]*\))?)\s+)?(?:var|const)\s+(\w+)", st.text)
        if m:
            if m.group(1) in top:
                problems.append(
                    (st.line, f"{m.group(1)} is declared twice (first at line {top[m.group(1)]})")
                )
            top[m.group(1)] = st.line
        other = re.match(r"(?:signal|enum|class|class_name)\s+(\w+)", st.text)
        if other:
            members.add(other.group(1))
    members |= set(top)
    for function in funcs.values():
        if function.name in NEVER_A_NAME:
            problems.append((function.line, f"'{function.name}' is a GDScript reserved word"))
        for position, param in enumerate(function.params):
            if param in RESERVED:
                problems.append(
                    (
                        function.line,
                        f"parameter named '{param}' is a GDScript reserved word — "
                        f"the script will not parse",
                    )
                )
            if param in function.params[:position]:
                problems.append((function.line, f"parameter {param} is named twice"))

    # "_" is a match's wildcard; print is the one builtin the names below lack.
    known = RESERVED | {"_", "print"} | HEADER_GLOBALS | GODOT_GLOBALS | members
    for st in stmts:
        word = re.match(r"[A-Za-z_]\w*", st.text)
        if not st.indent and word and word.group(0) not in TOP_LEVEL:
            problems.append(
                (st.line, f"'{word.group(0)}' is not declared here: not a top-level declaration")
            )

    # Scope is per BLOCK: `var peer` in a `while` and again in a later `for` is
    # legal, because the first left scope with its block. Each entry is
    # (indent, name, line); parameters sit below every indent.
    scope: list[tuple[int, str, int]] = []
    inside: Function | None = None
    for st in stmts:
        indent = len(st.indent)
        header = re.match(r"(?:static\s+)?func\s", st.text)
        if header:
            inside = funcs.get(st.line)
            scope = [(-1, p, st.line) for p in inside.params] if inside else []
        elif indent == 0:
            inside, scope = None, []
        scope = [entry for entry in scope if entry[0] <= indent]
        if inside is None:
            continue
        text = st.text
        earlier: set[str] = set()
        if header:
            colon = _top_level_colon(text[text.rfind(")") :])
            if colon < 0:
                continue
            text = text[text.rfind(")") + colon + 1 :]
        for m in re.finditer(r"(?:^|;|:)\s*(?:var|const)\s+(\w+)", text):
            name = m.group(1)
            if name in NEVER_A_NAME:
                problems.append((st.line, f"'{name}' is a GDScript reserved word"))
            prior = next((entry for entry in scope if entry[1] == name), None)
            if prior is None and name in earlier:
                prior = (indent, name, st.line)
            earlier.add(name)
            if prior:
                problems.append(
                    (
                        st.line,
                        f"var {name} is already in scope from line {prior[2]} — "
                        f"GDScript rejects this at parse time and the mod will not load",
                    )
                )
        loops = re.findall(r"\bfor\s+(\w+)\s+in\b", text)
        for name in loops:
            if name in NEVER_A_NAME:
                problems.append((st.line, f"'{name}' is a GDScript reserved word"))
        local = {entry[1] for entry in scope}.union(loops)
        declared_here: set[str] = set()
        # Names are read left to right, so a name is not yet declared on a use
        # that comes before its `var` on the same line.
        for m in re.finditer(r"(?<![\w.$@])(?:(var|const)\s+)?([A-Za-z_]\w*)", text):
            keyword, name = m.group(1), m.group(2)
            if keyword:
                declared_here.add(name)
                continue
            if name in known or name in local or name in declared_here:
                continue
            if name.startswith("_") and text[m.end() :].lstrip().startswith("("):
                continue  # reported as a call to an undefined function
            problems.append(
                (
                    st.line,
                    f"'{name}' is not declared here (a typo, used before its var, "
                    f"or its block has ended)",
                )
            )
        for name in declared_here:
            scope.append((indent, name, st.line))
        for name in loops:
            scope.append((indent + 1, name, st.line))
    return problems


def check(src: str) -> list[str]:
    problems: list[str] = []
    lines = src.splitlines()

    defined = set(re.findall(r"^(?:static\s+)?func\s+(\w+)", src, re.M))

    # A redefined function is a parse error that kills the whole mod at load:
    # "The function X already exists in this class". GDScript has no overloading,
    # and a real GDScript parser will not catch it either — it is a semantic
    # error, not a syntax one. This file is ~3600 lines with many small helpers,
    # so adding a helper whose name is already taken is easy and costs a full
    # Dungeondraft restart to discover.
    seen: dict[str, int] = {}
    for n, line in enumerate(lines, 1):
        m = re.match(r"^(?:static\s+)?func\s+(\w+)", line)
        if not m:
            continue
        if m.group(1) in seen:
            problems.append(
                f"{MOD.name}:{n}: func {m.group(1)}() is already defined at line "
                f"{seen[m.group(1)]} — the mod will not load"
            )
        else:
            seen[m.group(1)] = n
    # Bare calls to snake_case names are script-local functions. Anything after
    # a dot is a method on some object and is a runtime concern, not a parse one.
    for n, line in enumerate(lines, 1):
        code = line.split("#", 1)[0]
        for name in re.findall(r"(?<![\w.\"'])(_[a-z]\w*)\s*\(", code):
            if name not in defined:
                problems.append(f"{MOD.name}:{n}: calls undefined function {name}()")

    problems.extend(check_own_call_arity(src))

    # Dispatch entries must have a handler behind them.
    for n, line in enumerate(lines, 1):
        m = re.match(r'\s*"([\w]+)":\s*return\s+(\w+)\(', line)
        if m and m.group(2) not in defined:
            problems.append(
                f"{MOD.name}:{n}: command '{m.group(1)}' dispatches to undefined {m.group(2)}()"
            )

    masked = _mask(src)
    stmts, structure = check_structure(masked)
    for n, text in structure + check_foreign_syntax(masked) + check_names(masked, stmts):
        problems.append(f"{MOD.name}:{n}: {text}")

    # `%` binds tighter than `+`, so in `"a %d " + "b %s" % [x, y]` the format
    # applies to the LAST literal alone. That parses, then raises "not all
    # arguments converted" when the line runs — and error messages are exactly
    # the lines that only run once something has already gone wrong.
    for m in re.finditer(
        r"""\+\s*(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*%\s*[\[A-Za-z_]""", src
    ):
        n = src.count("\n", 0, m.start()) + 1
        problems.append(
            f"{MOD.name}:{n}: `%` formats only the last string of a `+` "
            f"concatenation. Parenthesise the whole concatenation before `%`."
        )

    # Mixed indentation inside one line breaks Godot's parser.
    for n, line in enumerate(lines, 1):
        indent = line[: len(line) - len(line.lstrip())]
        if " " in indent and "\t" in indent:
            problems.append(f"{MOD.name}:{n}: mixed tab/space indentation")

    return problems


def main() -> int:
    if not MOD.exists():
        print(f"mod not found at {MOD}", file=sys.stderr)
        return 2
    scripts = sorted(MOD_DIR.rglob("*.gd"))
    problems: list[str] = []
    for script in scripts:
        for problem in check(script.read_text(encoding="utf-8")):
            problems.append(problem.replace(MOD.name, script.name, 1))
    for p in problems:
        print(p)
    if problems:
        print(f"\n{len(problems)} problem(s) — the mod would fail to load.")
        return 1
    print(
        f"{len(scripts)} script(s): no undefined calls, no reserved-word "
        f"parameters, own-function calls match their arity, no function or "
        f"variable redefinitions, "
        f"dispatch entries resolve, no dangling line continuations, "
        f"indentation consistent"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
