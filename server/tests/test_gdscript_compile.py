"""check_gdscript_compile's pure parts, offline: no Godot binary is needed."""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess

TOOL = pathlib.Path(__file__).resolve().parents[1] / "tools" / "check_gdscript_compile.py"
spec = importlib.util.spec_from_file_location("check_gdscript_compile", TOOL)
assert spec and spec.loader
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def test_prepare_keeps_line_numbers_and_only_relaxes_inferred_declarations():
    source = "var a := 1\nconst B := 2\nvar c: int = 3\nfunc f():\n\tvar d := a\n\tx := y\n"
    prepared = checker.prepare(source)
    assert prepared.startswith(checker.PREAMBLE)
    body = prepared[len(checker.PREAMBLE) :]
    assert body.count("\n") == source.count("\n")
    assert body == "var a = 1\nconst B = 2\nvar c: int = 3\nfunc f():\n\tvar d = a\n\tx := y\n"


def test_require_fails_when_no_godot_is_set(monkeypatch, capsys):
    monkeypatch.delenv("GODOT_3_4_2", raising=False)
    assert checker.main(["--require"]) == 2
    assert checker.main([]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("SKIPPED") for line in lines)


def test_an_error_line_is_mapped_back_to_the_scripts_own_line(monkeypatch, tmp_path):
    script = tmp_path / "s.gd"
    script.write_text("extends Node\nvar x = oops\n", encoding="utf-8")
    line = checker.PREAMBLE_LINES + 2
    output = f"SCRIPT ERROR: Parse Error: bad\n   At: built-in:{line}.\nGDCHECK result 43\n"
    monkeypatch.setattr(
        checker,
        "run_godot",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=output, stderr=""),
    )
    problems = checker.compile_one(pathlib.Path("godot"), script, tmp_path)
    assert any("Parse Error" in p for p in problems)
    assert any(p.endswith(f"{script}:2") for p in problems)
