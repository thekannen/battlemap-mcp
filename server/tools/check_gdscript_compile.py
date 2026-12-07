#!/usr/bin/env python3
"""Compile the mod with a stock Godot 3.4.2, the way Dungeondraft loads it.

check_gdscript.py is a hand-written linter: it catches the mistakes we have
already made. This asks Godot's own GDScript parser, which catches the ones we
have not, before a restart turns a parse error into a dead mod subsystem.

Dungeondraft does not load a mod from its file. It reads the text, puts its own
two lines in front (`var Global = {}` / `var Script=null`) and compiles the
result, so this does the same, then maps Godot's line number back to the file.

One relaxation, keeping every line where it is: `var x := value` becomes
`var x = value`. A stock 3.4.2 binary runs the static type pass that
Dungeondraft's build does not, and that pass refuses an inferred declaration
whose value has no static type (`op["entries"].size() - 1`), which Dungeondraft
compiles and runs.

    python tools/check_gdscript_compile.py              # skips without a binary
    python tools/check_gdscript_compile.py --require    # fails without one

The binary comes from --godot or the GODOT_3_4_2 environment variable: the
official 3.4.2-stable build for the platform (the Windows build is run with
--no-window). Exit 0 compiled or skipped, 1 a parse error, 2 could not run.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

SERVER = pathlib.Path(__file__).resolve().parents[1]
REPO = SERVER.parent
# The scripts check_gdscript.py lints: Dungeondraft compiles each one.
MOD_DIR = REPO / "mod/battlemap-mcp-bridge/scripts"
MOD_SCRIPTS = sorted(MOD_DIR.rglob("*.gd"))
WANT_VERSION = "3.4.2.stable"
# The two lines Dungeondraft puts in front of every mod script. The bridge keeps
# them as DD_SCRIPT_HEADER, so they are read from there, never written twice.
_HEADER = re.search(
    r'^const DD_SCRIPT_HEADER := "(.*)"$',
    (MOD_DIR / "tools/mcp_bridge.gd").read_text(encoding="utf-8"),
    re.MULTILINE,
)
if _HEADER is None:
    raise SystemExit("check_gdscript_compile: DD_SCRIPT_HEADER is missing from mcp_bridge.gd")
PREAMBLE = json.loads(f'"{_HEADER.group(1)}"')
PREAMBLE_LINES = PREAMBLE.count("\n")

INFERRED = re.compile(r"^(\s*(?:var|const)\s+[A-Za-z_][A-Za-z_0-9]*\s*):=", re.MULTILINE)

CHECKER = """extends SceneTree
func _init():
\tvar args = OS.get_cmdline_args()
\tvar f = File.new()
\tvar path = args[args.size() - 1]
\tif f.open(path, File.READ) != OK:
\t\tprint("GDCHECK unreadable")
\t\tquit(2)
\t\treturn
\tvar s = GDScript.new()
\ts.source_code = f.get_as_text()
\tf.close()
\tvar err = s.reload()
\tprint("GDCHECK result %d" % err)
\tquit(0 if err == OK else 1)
"""

ERROR_AT = re.compile(r"built-in:(\d+)")


def prepare(source: str) -> str:
    """The text Dungeondraft compiles, with inferred declarations relaxed."""
    return PREAMBLE + INFERRED.sub(r"\1=", source)


def godot_binary(given: str | None) -> pathlib.Path | None:
    value = given or os.environ.get("GODOT_3_4_2", "")
    return pathlib.Path(value).resolve() if value else None


def run_godot(binary: pathlib.Path, args: list[str], timeout: float) -> subprocess.CompletedProcess:
    flags = ["--no-window"] if sys.platform == "win32" else []
    return subprocess.run(
        [str(binary), *flags, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def compile_one(binary: pathlib.Path, script: pathlib.Path, work: pathlib.Path) -> list[str]:
    """Godot's complaints about one script, with file line numbers; [] if it compiles."""
    prepared = work / "under_test.gd.txt"
    prepared.write_text(prepare(script.read_text(encoding="utf-8")), encoding="utf-8")
    result = run_godot(binary, ["--path", str(work), "-s", "check.gd", str(prepared)], 180)
    output = result.stdout + result.stderr
    if "GDCHECK result 0" in output and result.returncode == 0:
        return []
    if "GDCHECK result" not in output:
        raise RuntimeError(f"Godot did not run the check (exit {result.returncode}):\n{output}")
    problems = []
    for line in output.splitlines():
        if "SCRIPT ERROR" in line or "Parse Error" in line:
            problems.append(line.strip())
        found = ERROR_AT.search(line)
        if found:
            number = int(found[1]) - PREAMBLE_LINES
            shown = script.relative_to(REPO) if script.is_relative_to(REPO) else script
            problems.append(f"  at {shown}:{number}")
    return problems or [output.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--godot", help="path to a stock Godot 3.4.2-stable binary")
    parser.add_argument("--require", action="store_true", help="fail when no binary is set")
    parser.add_argument("scripts", nargs="*", type=pathlib.Path, help="default: every mod script")
    args = parser.parse_args(argv)

    binary = godot_binary(args.godot)
    if binary is None:
        print("SKIPPED: gdscript compile has no Godot 3.4.2 (set GODOT_3_4_2 or pass --godot)")
        return 2 if args.require else 0
    if not binary.is_file():
        print(f"gdscript compile: no file at {binary}")
        return 2
    version = run_godot(binary, ["--version"], 60).stdout.strip()
    if not version.startswith(WANT_VERSION):
        print(f"gdscript compile: {binary} is {version or 'unknown'}, not {WANT_VERSION}")
        return 2

    scripts = [p.resolve() for p in args.scripts] or MOD_SCRIPTS
    failed = False
    with tempfile.TemporaryDirectory(prefix="gdcheck-") as tmp:
        work = pathlib.Path(tmp)
        (work / "project.godot").write_text(
            'config_version=4\n[application]\nconfig/name="gdcheck"\n', encoding="utf-8"
        )
        (work / "check.gd").write_text(CHECKER, encoding="utf-8")
        for script in scripts:
            try:
                problems = compile_one(binary, script, work)
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                print(f"gdscript compile: could not check {script.name}: {error}")
                return 2
            if problems:
                failed = True
                print(f"{script.name}: Godot {WANT_VERSION} refuses it")
                for problem in problems:
                    print(f"  {problem}")
    if failed:
        return 1
    print(f"gdscript compile: {len(scripts)} script(s) compile under Godot {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
