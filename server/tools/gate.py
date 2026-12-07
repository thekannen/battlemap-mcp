#!/usr/bin/env python3
"""Run all offline checks, returning nonzero when any check fails.

Use python tools/gate.py --quick to skip slower checks while iterating.
Checks against a running Dungeondraft are not part of this gate."""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

SERVER = pathlib.Path(__file__).resolve().parents[1]
REPO = SERVER.parent
# The interpreter running this script, unless a server/.venv exists next to it.
# Everything else goes through `PYTHON -m <tool>`: hardcoding a venv's bin/
# directory assumes one particular layout, and developer-installation.md creates
# the virtualenv at the REPOSITORY root, while Windows uses Scripts/ rather than
# bin/ — either of which made this die with FileNotFoundError before a single
# check ran.
_LOCAL = SERVER / ".venv" / "bin" / "python"
PYTHON = str(_LOCAL) if _LOCAL.exists() else sys.executable

# (label, argv, cwd, slow). Ordered cheapest-first so a typo fails in a second
# rather than after the test suite.
# Root tools/ is linted whole: release, packaging and repository checks.
RELEASE_TOOLS = [str(REPO / "tools")]

# ci.yml runs `python tools/gate.py` and nothing else, so this list is the only
# definition of "green". Add a check here, never as a separate CI step.
CHECKS: list[tuple[str, list[str], pathlib.Path, bool]] = [
    ("release versions", [PYTHON, str(REPO / "tools" / "release.py"), "check"], SERVER, False),
    ("ruff release tools", [PYTHON, "-m", "ruff", "check", *RELEASE_TOOLS], SERVER, False),
    (
        "ruff format release tools",
        [PYTHON, "-m", "ruff", "format", "--check", *RELEASE_TOOLS],
        SERVER,
        False,
    ),
    ("ruff format", [PYTHON, "-m", "ruff", "format", "--check", "."], SERVER, False),
    ("ruff lint", [PYTHON, "-m", "ruff", "check", "."], SERVER, False),
    ("gdscript", [PYTHON, "tools/check_gdscript.py"], SERVER, False),
    # Skips unless GODOT_3_4_2 names a stock Godot 3.4.2 binary.
    ("gdscript compile", [PYTHON, "tools/check_gdscript_compile.py"], SERVER, False),
    ("command contract", [PYTHON, "tools/check_command_contract.py"], SERVER, False),
    ("tool lifecycle", [PYTHON, "tools/check_tool_lifecycle.py"], SERVER, False),
    ("engine guards", [PYTHON, "tools/check_engine_guards.py"], SERVER, False),
    ("skills", [PYTHON, str(REPO / "tools" / "check_skills.py"), str(REPO)], SERVER, False),
    ("agent docs", [PYTHON, str(REPO / "tools" / "check_agent_docs.py")], SERVER, False),
    ("types", [PYTHON, "-m", "mypy", "battlemap_mcp"], SERVER, True),
    ("tests", [PYTHON, "-m", "pytest", "-q"], SERVER, True),
]
# A failed check that rewrote a committed file, mapped to that file: the gate
# restores it so a failure leaves the tree as it was found.
RESTORE_ON_FAILURE: dict[str, str] = {}


# The runtime a release ships. A gate run on other versions still says
# something, but not that the release's own runtime passes.
CONSTRAINTS = REPO / "packaging" / "constraints.txt"
PINNED = ("mcp", "pillow", "pydantic", "cryptography")


def release_pins(text: str) -> dict[str, str]:
    """The version of each PINNED package the constraints give this machine."""
    from packaging.markers import Marker

    pins = {}
    for line in text.splitlines():
        found = re.match(r"([A-Za-z0-9._-]+)==([^\s;\\]+)\s*(?:;([^\\]*))?", line)
        if not found or found[1].lower() not in PINNED:
            continue
        if found[3] is None or Marker(found[3].strip()).evaluate():
            pins[found[1].lower()] = found[2]
    return pins


def installed_versions() -> dict[str, str]:
    """What the interpreter the checks run under has of each PINNED package."""
    code = (
        "import json, sys\n"
        "from importlib.metadata import PackageNotFoundError, version\n"
        "found = {}\n"
        "for name in sys.argv[1:]:\n"
        "    try:\n"
        "        found[name] = version(name)\n"
        "    except PackageNotFoundError:\n"
        "        pass\n"
        "print(json.dumps(found))\n"
    )
    result = subprocess.run(
        [PYTHON, "-c", code, *PINNED], capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


def environment_warning() -> str:
    """ "" when the interpreter matches the release's pins, else what differs."""
    try:
        pins = release_pins(CONSTRAINTS.read_text(encoding="utf-8"))
        installed = installed_versions()
    except (ImportError, OSError, ValueError, subprocess.CalledProcessError) as error:
        return f"WARNING: could not compare this Python with the release pins: {error!r}"
    differs = [
        f"  {name}: {installed.get(name, 'not installed')} here, "
        f"{pins.get(name, 'no pin found')} in the release"
        for name in PINNED
        if name not in pins or installed.get(name) != pins[name]
    ]
    if not differs:
        return ""
    return "\n".join(
        [
            f"WARNING: this Python ({PYTHON}) is not the release's pinned runtime "
            f"(packaging/constraints.txt); these checks did not test it:",
            *differs,
        ]
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="skip the slow checks")
    args = parser.parse_args()

    failures: list[tuple[str, str]] = []
    skipped: list[str] = []
    for label, argv, cwd, slow in CHECKS:
        if slow and args.quick:
            print(f"  skip  {label}")
            continue
        result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)
        if result.returncode == 0:
            # A check that skips itself exits 0; say so rather than show a pass.
            reason = next(
                (line for line in (result.stdout or "").splitlines() if line.startswith("SKIPPED")),
                None,
            )
            if reason:
                print(f"  ok    {label}  {reason}")
                skipped.append(label)
            else:
                print(f"  ok    {label}")
            continue
        print(f"  FAIL  {label}")
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        restore = RESTORE_ON_FAILURE.get(label)
        if restore:
            # To keep the new text, rerun the step that wrote it and commit it.
            subprocess.run(["git", "checkout", "--", restore], cwd=REPO, check=False)
            output += "\n(restored; rerun the step that wrote it and commit the file to fix)"
        failures.append((label, output))

    warning = environment_warning()
    if warning:
        # Not a failure: it says what a pass here does and does not show.
        print(f"\n{warning}")

    if skipped:
        print(f"\nSKIPPED (passed without running): {', '.join(skipped)}")
    if not failures:
        print("\nall checks passed")
        return 0

    # Print the reasons AFTER the summary: the whole point is that a failure
    # must be the last thing on screen, not something scrolled past.
    for label, output in failures:
        print(f"\n===== {label} =====")
        print("\n".join(output.splitlines()[-25:]))
    print(f"\n{len(failures)} check(s) FAILED: {', '.join(label for label, _ in failures)}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
