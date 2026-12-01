"""The gate says when its Python is not the runtime a release ships."""

from __future__ import annotations

import gate
import pytest

CONSTRAINTS = """\
mcp==2.2.0 \\
    --hash=sha256:aa
mcp-types==9.9.9 \\
    --hash=sha256:bb
cryptography==50.0.2 ; python_version >= '3' \\
    --hash=sha256:dd
cryptography==1.0.0 ; python_version < '3' \\
    --hash=sha256:cc
pillow==13.0.0
pydantic==2.14.4
"""
PINS = {"mcp": "2.2.0", "cryptography": "50.0.2", "pillow": "13.0.0", "pydantic": "2.14.4"}


@pytest.fixture
def pinned(monkeypatch, tmp_path):
    path = tmp_path / "constraints.txt"
    path.write_text(CONSTRAINTS)
    monkeypatch.setattr(gate, "CONSTRAINTS", path)


def test_the_pin_for_this_machine_is_the_one_its_marker_selects():
    assert gate.release_pins(CONSTRAINTS) == PINS


def test_the_real_constraints_pin_all_four():
    assert set(gate.release_pins(gate.CONSTRAINTS.read_text())) == set(gate.PINNED)


def test_the_versions_are_read_from_the_interpreter_the_checks_use():
    from importlib.metadata import version

    assert gate.installed_versions()["pydantic"] == version("pydantic")


def test_a_matching_runtime_says_nothing(monkeypatch, pinned):
    monkeypatch.setattr(gate, "installed_versions", lambda: dict(PINS))
    assert gate.environment_warning() == ""


def test_each_difference_is_named(monkeypatch, pinned):
    installed = dict(PINS, mcp="2.1.1")
    del installed["pillow"]
    monkeypatch.setattr(gate, "installed_versions", lambda: installed)
    warning = gate.environment_warning()
    assert "mcp: 2.1.1 here, 2.2.0 in the release" in warning
    assert "pillow: not installed here, 13.0.0 in the release" in warning
    assert "pydantic" not in warning


def test_a_pin_that_cannot_be_found_is_not_a_match(monkeypatch, pinned):
    gate.CONSTRAINTS.write_text(CONSTRAINTS.replace("pydantic==2.14.4\n", ""))
    monkeypatch.setattr(gate, "installed_versions", lambda: dict(PINS))
    assert "no pin found" in gate.environment_warning()


def test_missing_constraints_are_said_not_skipped(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "CONSTRAINTS", tmp_path / "gone.txt")
    assert "could not compare" in gate.environment_warning()


@pytest.mark.parametrize("failing", [False, True])
def test_the_gate_prints_the_warning_without_changing_its_result(monkeypatch, capsys, failing):
    code = f"raise SystemExit({int(failing)})"
    monkeypatch.setattr(gate, "CHECKS", [("one", [gate.PYTHON, "-c", code], gate.SERVER, False)])
    monkeypatch.setattr(gate, "environment_warning", lambda: "WARNING: other runtime")
    monkeypatch.setattr("sys.argv", ["gate.py"])
    assert gate.main() == int(failing)
    out = capsys.readouterr().out
    assert "WARNING: other runtime" in out
    # A failure stays the last thing on screen.
    assert out.rstrip().endswith("check(s) FAILED: one" if failing else "all checks passed")
