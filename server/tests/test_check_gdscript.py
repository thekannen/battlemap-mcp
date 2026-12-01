"""check_gdscript catches format-precedence mistakes that only fail at runtime."""

import check_gdscript


def _format_problems(src: str) -> list[str]:
    return [p for p in check_gdscript.check(src) if "last string" in p]


def test_unparenthesised_concatenation_before_format_is_flagged():
    src = 'func f(a, b):\n\treturn ("x %d " +\n\t\t"y %s" % [a, b])\n'
    assert len(_format_problems(src)) == 1


def test_parenthesised_concatenation_is_accepted():
    src = 'func f(a, b):\n\treturn (("x %d " +\n\t\t"y %s") % [a, b])\n'
    assert _format_problems(src) == []


def test_single_literal_format_is_accepted():
    src = 'func f(a):\n\treturn "x %d" % [a]\n'
    assert _format_problems(src) == []


def test_a_reserved_word_as_a_parameter_name_is_flagged():
    """`func f(tool)` is a parse error that takes the whole mod subsystem down."""
    problems = check_gdscript.check("func _f(tool):\n\treturn tool\n")
    assert any("tool" in p for p in problems)


def test_an_ordinary_parameter_name_is_accepted():
    assert check_gdscript.check("func _f(editor_tool):\n\treturn editor_tool\n") == []


def test_a_call_to_an_undefined_local_function_is_flagged():
    problems = check_gdscript.check("func _f():\n\treturn _missing()\n")
    assert any("undefined function _missing" in p for p in problems)


def test_a_duplicate_function_is_flagged():
    problems = check_gdscript.check("func _f():\n\tpass\n\nfunc _f():\n\tpass\n")
    assert any("already defined" in p for p in problems)


def _arity_problems(src: str) -> list[str]:
    return [p for p in check_gdscript.check(src) if "argument(s)" in p]


def test_a_call_with_too_many_arguments_is_flagged():
    """`_clear_selection({})` against `func _clear_selection()` was skipped silently."""
    src = "func _clear_selection():\n\tpass\n\nfunc _a():\n\t_clear_selection({})\n"
    assert len(_arity_problems(src)) == 1


def test_a_call_missing_a_required_argument_is_flagged():
    src = "func _f(a, b = 2):\n\tpass\n\nfunc _g():\n\t_f()\n"
    assert len(_arity_problems(src)) == 1


def test_calls_that_fit_the_definition_are_accepted():
    src = (
        "func _f(a, b : int = 2, c := Vector2(1, 2)):\n\tpass\n\n"
        'func _g():\n\t_f(1)\n\t_f(1, 2)\n\t_f({"x": [1, 2]}, 2, Vector2(0, 0))\n'
        '\tprint("_f(1, 2, 3, 4)")  # _f(9, 9, 9, 9)\n'
        "\t_f(\n\t\t1,\n\t\t2)\n"
    )
    assert _arity_problems(src) == []
