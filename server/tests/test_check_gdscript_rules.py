"""One failing input per rule of check_gdscript, and the legal forms beside it.

Godot 3.4.2 rejects each failing input when the mod loads (the dict ternary was
seen live; the rest follow its parser), or, for the string-named references,
skips the call at run time.
"""

from __future__ import annotations

import check_gdscript
import pytest

# Two functions the snippets below may call.
HEAD = "func _f(a, b = 1):\n\treturn a\n\nfunc _h():\n\tpass\n\n"


def _problems(snippet: str) -> list[str]:
    return check_gdscript.check(HEAD + snippet)


def _lines(snippet: str, text: str) -> list[int]:
    """The snippet's own line numbers reported with `text` in the message."""
    offset = HEAD.count("\n")
    return [int(p.split(":")[1]) - offset for p in _problems(snippet) if text in p]


MID = "breaks inside a { or [ with no ( open"


@pytest.mark.parametrize(
    "snippet,line",
    [
        # the shape that killed the mod at launch, and its variants
        ('func _g(c):\n\tvar out := {\n\t\t"k": "a" if c\n\t\t\telse "b",\n\t}\n\treturn out\n', 3),
        ('func _g(c):\n\tvar out := {\n\t\t"k": "a"\n\t\t\tif c else "b",\n\t}\n\treturn out\n', 3),
        ('func _g(c):\n\tvar out := {\n\t\t"k": "a" if c else\n\t\t\t"b",\n\t}\n\treturn out\n', 3),
        ('func _g(c):\n\treturn {\n\t\t"k": "a" if c\n\t\t\telse "b",\n\t}\n', 3),
        # the same break in a bare array, an operator in a bare dict, and a
        # value on the line after its key
        ('func _g(c):\n\tvar out = [\n\t\t"a" if c\n\t\t\telse "b",\n\t]\n\treturn out\n', 3),
        ('func _g(a, b):\n\tvar x = {\n\t\t"k": a or\n\t\t\tb,\n\t}\n\treturn x\n', 3),
        ('func _g(a):\n\tvar x = {\n\t\t"k": "a" +\n\t\t"b",\n\t}\n\treturn x\n', 3),
        ('func _g(a):\n\tvar x = [\n\t\t"a" +\n\t\t"b",\n\t]\n\treturn x\n', 3),
        ('func _g(a):\n\tvar x = {\n\t\t"k":\n\t\t\ta,\n\t}\n\treturn x\n', 3),
    ],
)
def test_an_expression_broken_inside_a_bare_dict_or_array_is_flagged(snippet, line):
    assert _lines(snippet, MID) == [line], _problems(snippet)


@pytest.mark.parametrize(
    "snippet",
    [
        # inside any open parenthesis Godot skips the newline
        'func _g(c):\n\treturn _f({\n\t\t"k": "a" if c\n\t\t\telse "b",\n\t})\n',
        'func _g(c):\n\treturn ({\n\t\t"k": "a" if c\n\t\t\telse "b",\n\t})\n',
        'func _g(c):\n\treturn {\n\t\t"k": ("a" if c\n\t\t\telse "b"),\n\t}\n',
        # a backslash continues a line anywhere
        "func _g(a):\n\tvar x = [\n\t\ta and \\\n\t\ta,\n\t]\n\treturn x\n",
        # breaks between elements, with comments and blank lines among them
        'func _g(c):\n\tvar x = {\n\t\t"k": 1,  # one\n\n\t\t# two\n'
        '\t\t"j": [\n\t\t\tc\n\t\t]\n\t}\n\treturn x\n',
    ],
)
def test_legal_wrapped_collections_are_accepted(snippet):
    assert _problems(snippet) == []


@pytest.mark.parametrize(
    "snippet,text",
    [
        # bare statements continued without a backslash
        ("func _g(a, b):\n\tvar x = a and\n\t\tb\n\treturn x\n", "ends with an operator"),
        ("func _g(a, b):\n\tif a <\n\t\tb:\n\t\treturn 1\n\treturn 0\n", "ends with an operator"),
        ("func _g(a):\n\tvar x =\n\ta\n\treturn x\n", "ends with an operator"),
        ("func _g(a):\n\tvar x = a.\n\tsize()\n\treturn x\n", "ends with an operator"),
        ("func _g(a, b):\n\tvar x = a\n\t\tand b\n\treturn x\n", "opens no block"),
        ('func _g(c):\n\tvar out = "a" if c\n\t\telse "b"\n\treturn out\n', "opens no block"),
        ('func _g(a):\n\tvar x = "a"\n\t\t+ "b"\n\treturn x\n', "opens no block"),
        ("func _g(a, b):\n\tvar x = a\n\tor b\n\treturn x\n", "starts with an operator"),
        # a trailing comma before a closing parenthesis
        ("func _g(a, b,):\n\treturn a\n", "comma before )"),
        ("func _g(a, b):\n\treturn _f(a, b,)\n", "comma before )"),
        ("func _g(a, b):\n\treturn _f(\n\t\ta,\n\t\tb,\n\t)\n", "comma before )"),
        # Godot 4 and Python
        ("func _g(a):\n\tvar f = func(x): return x\n\treturn f\n", "lambda"),
        ("func _g(a):\n\tawait a.done\n\treturn 1\n", "await"),
        ("func _g(a):\n\tvar x : Array[int] = []\n\treturn x\n", "typed array"),
        ("func _g(a):\n\tsuper._g(a)\n\treturn 1\n", "super"),
        ("@export var speed = 1\n", "annotation"),
        ("static var n = 1\n", "static var"),
        ("func _g(a, b):\n\treturn a not in b\n", "not in"),
        ("func _g(a):\n\treturn a is not Node\n", "is not"),
        ('func _g(a):\n\treturn &"name"\n', "StringName"),
        ('func _g(a):\n\treturn f"x {a}"\n', "string prefix"),
        ("func _g(a):\n\tfor i: int in a:\n\t\tpass\n", "typed for"),
        ("func _g(a):\n\tif a:\n\t\tpass\n\telse if a == 2:\n\t\tpass\n", "else if"),
        ("func _g(a):\n\ttry:\n\t\tpass\n\texcept:\n\t\tpass\n", "try/except"),
        ("func _g(a):\n\treturn a[1:3]\n", "slice"),
        ("func _g(a):\n\tif (n := a):\n\t\tpass\n", "walrus"),
        ("func _g(a):\n\treturn a ? 1 : 2\n", "? :"),
        # redeclarations
        ("func _g(a):\n\tvar a = 2\n\treturn a\n", "already in scope"),
        ("func _g(a, a):\n\treturn a\n", "named twice"),
        ("const K = 1\nconst K = 2\n", "declared twice"),
        ("static func _s(a):\n\treturn a\n\nfunc _s(a):\n\treturn a\n", "already defined"),
        ("var m = 1\nvar m = 2\n", "declared twice"),
        ("func _g(a):\n\tvar x = 1; var x = 2\n\treturn x\n", "already in scope"),
        ("func _g(a):\n\tvar x = 1\n\tif a: var x = 2\n\treturn x\n", "already in scope"),
        ("func _g(a):\n\tvar x = 1\n\tvar x := 2\n\treturn x\n", "already in scope"),
        # structure
        ('func _g(a):\n\tvar x = "abc\n\treturn x\n', "string"),
        ("func _g(a):\n\tvar x = _f(a\n\treturn x\n", "never closed"),
        ("func _g(a):\n\tvar x = [1, 2\n", "never closed"),
        ("func _g(a):\n\tvar x = _f(a))\n\treturn x\n", "closes nothing"),
        ("func _g(a):\n\tvar x = [_f(a])\n\treturn x\n", "closes nothing"),
        ("func _g(a):\n\tif a\n\t\treturn 1\n\treturn 0\n", "needs a ':'"),
        ("func _g(a)\n\treturn 1\n", "needs a ':'"),
        ("func _g(a):\n\tif a:\n\treturn 0\n", "has no body"),
        ("func _g(a):\n\tif a:\n", "has no body"),
        ("func _g(a):\n\t\tvar x = 1\n\treturn x\n", "matches no enclosing block"),
        ("func _g(a):\n\tif a:\n        return 1\n\treturn 0\n", "indented with spaces"),
        ("func _g(a):\n\tif a = 1:\n\t\treturn 1\n\treturn 0\n", "assignment in a condition"),
        ("const K = 1\nfunc _g(a):\n\tK = 2\n\treturn K\n", "assigns to the constant"),
        # a reserved word in places other than a one-line signature
        ("func _g(a,\n\t\ttool):\n\treturn a\n", "reserved word"),
        ("static func _g2(tool):\n\treturn tool\n", "reserved word"),
        ("func _g(a, tool = _f(1, 2)) -> int:\n\treturn a\n", "reserved word"),
        ("func _g(a):\n\tvar class = 1\n\treturn class\n", "reserved word"),
        ("func _g(a):\n\tfor signal in a:\n\t\tpass\n", "reserved word"),
        ("func match(a):\n\treturn a\n", "reserved word"),
        # undeclared identifiers, in every form
        ('func _g(a):\n\tout["k"] = 1\n\treturn a\n', "'out' is not declared"),
        ("func _g(a):\n\tout.append(1)\n\treturn a\n", "'out' is not declared"),
        ("func _g(a):\n\treturn undeclared_thing\n", "'undeclared_thing' is not declared"),
        ("func _g(a):\n\treturn MAX_NOPE\n", "'MAX_NOPE' is not declared"),
        ("func _g(a):\n\tif a:\n\t\tvar x = 1\n\tx[0] = 2\n", "'x' is not declared"),
        ("func _g(a):\n\tfor i in a:\n\t\tpass\n\treturn i\n", "'i' is not declared"),
        ("func _g(a):\n\tx = 1\n\tvar x = 2\n\treturn x\n", "'x' is not declared"),
        ("func _g(a):\n\treturn helper(a)\n", "'helper' is not declared"),
        ("func _g(a):\n\treturn a == None\n", "'None' is not declared"),
        ("func _g(a):\n\treturn a == True\n", "'True' is not declared"),
        ("def _g(a):\n\treturn 1\n", "'def' is not declared"),
        # own functions reached through self or by name
        ("func _g(a):\n\treturn self._h(a)\n", "argument(s)"),
        ('func _g(a):\n\tcall_deferred("_f", 1, 2, 3)\n', "argument(s)"),
        ('func _g(a):\n\treturn call("_f")\n', "argument(s)"),
        ('func _g(a):\n\tself.call_deferred("_gone")\n', "names no function"),
        ('func _g(a):\n\treturn funcref(self, "_gone")\n', "names no function"),
        ('func _g(a):\n\ta.connect("pressed", self, "_gone")\n', "names no function"),
        ('func _g(a):\n\ta.connect("pressed", self, "_h", [1, 2])\n', "binds"),
        ("func helper(a):\n\treturn a\n\nfunc _g(a):\n\treturn helper()\n", "argument(s)"),
        # %% binds to the last literal, in either quote style
        ("func _g(a):\n\treturn 'a %d ' + 'b %s' % [a, a]\n", "last string"),
        # mixed indentation inside one line
        ("func _g(a):\n\t return a\n", "mixed tab/space"),
    ],
)
def test_each_rule_flags_its_input(snippet, text):
    assert any(text in p for p in _problems(snippet)), _problems(snippet)


@pytest.mark.parametrize(
    "snippet",
    [
        "func _g(a, b):\n\tvar x = a and \\\n\t\tb\n\treturn x\n",
        "func _g(a, b):\n\treturn _f(a,\n\t\tb)\n",
        "func _g(a):\n\tvar x = [\n\t\ta,\n\t]\n\treturn x\n",
        "func _g(a):\n\tif a: return 1\n\telif a == 2:\n\t\treturn 2\n\telse:\n\t\treturn 3\n",
        "func _g(a):\n\tmatch a:\n\t\t1: return 2\n\t\t_:\n\t\t\treturn 3\n",
        "func _g(a):\n\tfor i in a:\n\t\tvar x = i\n\t\tprint(x)\n\tfor i in a: print(i)\n"
        "\tvar x = 1\n\treturn x\n",
        "func _g(a):\n\tif a:\n\t\tvar y = 1\n\t\treturn y\n"
        "\twhile a:\n\t\tvar y = 2\n\t\treturn y\n",
        "const K = 1\nvar _m = {}\nsignal done\nenum Mode { ONE, TWO }\n\n"
        'func _g(a):\n\t_m[a] = K + Mode.ONE\n\temit_signal("done")\n\treturn Global.World\n',
        "var member = 1\n\nfunc _g(a):\n\tvar member = 2\n\treturn member\n",
        'func _g(a):\n\ta.connect("pressed", self, "_h")\n\ta.call_deferred("add_child", a)\n'
        '\tcall_deferred("_f", 1)\n\ta.call("_theirs", 1, 2)\n\treturn funcref(self, "_h")\n',
        "func _g(a):\n\tvar x : int = 1\n\tvar y := Vector2(1.5, 2.)\n\treturn [x, y]\n",
        "func _g(a) -> void:\n\tvar tool = a\n\tprint(tool)\n",
    ],
)
def test_legal_forms_are_accepted(snippet):
    assert _problems(snippet) == []


def test_the_real_mod_is_accepted(capsys):
    assert check_gdscript.main() == 0, capsys.readouterr().out


def _main(monkeypatch, tmp_path, capsys, extra: str | None) -> tuple[int, str]:
    mod = tmp_path / "tools" / "mcp_bridge.gd"
    mod.parent.mkdir(exist_ok=True)
    mod.write_text(HEAD, encoding="utf-8")
    if extra is not None:
        (tmp_path / "other.gd").write_text(extra, encoding="utf-8")
    monkeypatch.setattr(check_gdscript, "MOD", mod)
    monkeypatch.setattr(check_gdscript, "MOD_DIR", tmp_path)
    return check_gdscript.main(), capsys.readouterr().out


def test_main_passes_a_clean_mod(monkeypatch, tmp_path, capsys):
    assert _main(monkeypatch, tmp_path, capsys, None)[0] == 0


def test_main_fails_on_a_problem_in_any_script_and_names_it(monkeypatch, tmp_path, capsys):
    code, out = _main(monkeypatch, tmp_path, capsys, "func _g():\n\treturn _missing()\n")
    assert code == 1
    assert "other.gd:2: calls undefined function _missing()" in out


def test_a_dispatch_entry_without_a_handler_is_flagged():
    src = 'func _d(cmd, req):\n\tmatch cmd:\n\t\t"a": return gone(req)\n'
    assert any("dispatches to undefined gone()" in p for p in check_gdscript.check(src))
