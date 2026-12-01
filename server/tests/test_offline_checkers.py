"""Each offline mod checker must FAIL on the defect it guards against.

A checker whose regex stops matching after a refactor turns silently green.
These feed every rule a small bad snippet (non-zero result) and a fixed one
(zero), by pointing the checker's module-level MOD / SERVER at a temp file.
`check_gdscript` is covered in test_check_gdscript.py.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import check_command_contract
import check_engine_guards
import check_tool_lifecycle
import pytest


def _run(module, monkeypatch, tmp_path, src: str, capsys, **extra) -> tuple[int, str]:
    mod = tmp_path / "mcp_bridge.gd"
    mod.write_text(src, encoding="utf-8")
    monkeypatch.setattr(module, "MOD", mod)
    for name, value in extra.items():
        monkeypatch.setattr(module, name, value)
    code = module.main()
    return code, capsys.readouterr().out


# ---- check_tool_lifecycle: a bare .Disable() -------------------------------

# The one place allowed to call .Disable(), with its guard.
RELEASE = (
    "func _release_tool(editor_tool, was_active : bool) -> void:\n"
    "\tif was_active:\n\t\treturn\n\teditor_tool.Disable()\n"
)
ENABLED = '\nfunc _foo(req):\n\tvar t = Global.Editor.Tools["ObjectTool"]\n\t_enable_tool(t)\n'
PAIRED = ENABLED + "\t_release_tool(t, false)\n"


def test_a_bare_disable_fails_the_lifecycle_check(monkeypatch, tmp_path, capsys):
    src = RELEASE + PAIRED + "\tt.Disable()\n"
    code, out = _run(check_tool_lifecycle, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "bare Disable()" in out


def test_release_tool_alone_passes_the_lifecycle_check(monkeypatch, tmp_path, capsys):
    src = (
        RELEASE
        + '\nfunc _foo(req):\n\tvar t = Global.Editor.Tools["ObjectTool"]\n'
        + "\t_enable_tool(t)\n\t_release_tool(t, false)\n"
    )
    code, _ = _run(check_tool_lifecycle, monkeypatch, tmp_path, src, capsys)
    assert code == 0


def test_an_unpaired_tool_handler_fails_the_lifecycle_check(monkeypatch, tmp_path, capsys):
    src = RELEASE + '\nfunc _foo(req):\n\tvar t = Global.Editor.Tools["ObjectTool"]\n\tt.Enable()\n'
    code, out = _run(check_tool_lifecycle, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "_foo" in out


# ---- check_engine_guards ---------------------------------------------------


def test_a_create_without_a_saveable_mark_fails(monkeypatch, tmp_path, capsys):
    src = "func _add_thing(req):\n\tvar n = level.Lights.CreateLight(1)\n\treturn n\n"
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "saveable" in out


def test_a_marked_create_passes(monkeypatch, tmp_path, capsys):
    src = (
        "func _add_thing(req):\n\tvar n = level.Lights.CreateLight(1)\n"
        "\t_mark_saveable(n)\n\treturn n\n"
    )
    code, _ = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 0


@pytest.mark.parametrize(
    "body",
    [
        "\tvar pairs = []\n\tpairs.append([1, 'a'])\n\tpairs.sort()\n",
        "\tvar pair = [1, 'a']\n\tvar pairs = [pair]\n\tpairs.sort()\n",
        "\tvar pairs = [[2, 'b'], [1, 'a']]\n\tpairs.sort()\n",
        "\tvar q = _make()\n\tq.sort()\n",
        "\td['k'].sort()\n",
    ],
)
def test_a_sort_nobody_reviewed_fails_however_the_array_was_built(
    monkeypatch, tmp_path, capsys, body
):
    code, out = _run(
        check_engine_guards, monkeypatch, tmp_path, "func _prune(req):\n" + body, capsys
    )
    assert code == 1 and "sort() call" in out


def test_a_reviewed_sort_passes_and_a_second_one_beside_it_fails(monkeypatch, tmp_path, capsys):
    one = "func _log_args(req):\n\tvar parts = []\n\tparts.sort()\n"
    assert _run(check_engine_guards, monkeypatch, tmp_path, one, capsys)[0] == 0
    two = one + "\tparts.sort()\n"
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, two, capsys)
    assert code == 1 and "2 sort() call(s) and 1 reviewed" in out


def test_every_reviewed_sort_is_still_there():
    """An entry whose function lost its sort() would wave the next one through."""
    source = check_engine_guards.MOD.read_text(encoding="utf-8")
    found = {name: body.count(".sort()") for name, body in check_engine_guards.functions(source)}
    for name, (count, why) in check_engine_guards.SORTS_SCALARS.items():
        assert found.get(name) == count and why, name


def test_an_unvalidated_request_colour_fails(monkeypatch, tmp_path, capsys):
    src = 'func _add_light(req):\n\tvar c = _color(req["color"])\n\treturn c\n'
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "without validating" in out


def test_a_level_teardown_without_rearm_fails(monkeypatch, tmp_path, capsys):
    src = "func _drop(req):\n\tGlobal.World.DeleteLevel(1)\n"
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "_rearm_active_tool" in out


def test_one_mark_does_not_cover_a_second_create(monkeypatch, tmp_path, capsys):
    src = (
        "func _add_things(req):\n\tvar a = level.Lights.CreateLight(1)\n\t_mark_saveable(a)\n"
        "\tvar b = level.Objects.CreateObject(2)\n\treturn [a, b]\n"
    )
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "2 creates" in out and "1 saveable mark" in out


def test_an_unclassified_add_or_draw_call_is_a_create(monkeypatch, tmp_path, capsys):
    # Add*, Draw*, GetOrMake*, EmbedObject and a tool's Confirm create nodes
    # too. A new one must be marked or classified, not passed unseen.
    for call in ("level.Walls.AddThing(pts)", "shapes.DrawCircle(c)", "x.GetOrMakeMesh(1)"):
        src = f"func _add_thing(req):\n\tvar n = {call}\n\treturn n\n"
        code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
        assert code == 1 and "saveable" in out, call


def test_an_engine_saveable_call_needs_no_mark(monkeypatch, tmp_path, capsys):
    src = "func _add_thing(req):\n\tvar n = level.Walls.AddWall(pts)\n\treturn n\n"
    code, _ = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 0


def test_an_engine_saveable_call_does_not_cover_a_create(monkeypatch, tmp_path, capsys):
    src = (
        "func _add_things(req):\n\tvar w = level.Walls.AddWall(pts)\n"
        "\tvar b = level.Objects.CreateObject(2)\n\treturn [w, b]\n"
    )
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "1 creates" in out


def test_a_mark_named_only_in_a_comment_does_not_count(monkeypatch, tmp_path, capsys):
    src = (
        "func _add_thing(req):\n\tvar n = level.Lights.CreateLight(1)\n"
        "\t# _mark_saveable(n) would go here\n\treturn n\n"
    )
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "saveable" in out


# The history preflight: undo, redo and delete ask first whether a prop can
# leave the map, and stop with nothing changed when it cannot.
UNDO = (
    "func _do_undo():\n"
    "\tvar blocked = _history_refusal(_undo_stack.back(), true)\n"
    '\tif blocked != "": return _err(blocked)\n'
    "\tvar op = _undo_stack.pop_back()\n"
)
DELETE_MANY = (
    "func _delete_elements(req):\n"
    "\tfor entry in order:\n"
    '\t\tvar blocked = _prop_detach_error(entry["node"])\n'
    '\t\tif blocked != "": return _err(blocked)\n'
    "\tfor entry in order:\n"
    '\t\t_detach_node(entry["node"], 1)\n'
)


@pytest.mark.parametrize("src", [UNDO, DELETE_MANY])
def test_a_gated_preflight_passes(monkeypatch, tmp_path, capsys, src):
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 0, out


@pytest.mark.parametrize(
    "src,old,new",
    [
        # asked, and the answer ignored
        (UNDO, '\tif blocked != "": return _err(blocked)\n', ""),
        # asked about the other stack, or the other direction
        (UNDO, "_history_refusal(_undo_stack.back()", "_history_refusal(_redo_stack.back()"),
        (UNDO, "back(), true)", "back(), false)"),
        # the op leaves the stack before anyone asks
        (
            UNDO,
            "\tvar blocked",
            "\tvar early = _undo_stack.pop_back()\n\tvar blocked",
        ),
        (DELETE_MANY, '\t\tif blocked != "": return _err(blocked)\n', ""),
        # one loop: an earlier entry is detached before a later one is checked
        (DELETE_MANY, "\tfor entry in order:\n\t\t_detach", "\t\t_detach"),
    ],
)
def test_a_preflight_that_does_not_gate_the_detach_fails(
    monkeypatch, tmp_path, capsys, src, old, new
):
    assert src.count(old) == 1
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src.replace(old, new), capsys)
    assert code == 1 and "preflight" in out


def test_a_history_refusal_without_the_prop_check_fails(monkeypatch, tmp_path, capsys):
    src = (
        "func _history_refusal(op, undoing):\n"
        "\tvar blocked = _cave_history_error(op)\n\treturn blocked\n"
    )
    code, out = _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)
    assert code == 1 and "preflight" in out


def test_every_preflight_rule_has_its_function_in_the_real_mod():
    """The rules apply to functions by name; a rename must not retire one."""
    source = check_engine_guards.MOD.read_text(encoding="utf-8")
    names = {name for name, _ in check_engine_guards.functions(source)}
    assert set(check_engine_guards.PREFLIGHT) | {"_history_refusal"} <= names


# ---- check_engine_guards: spellings that used to get past -----------------


def _guard(monkeypatch, tmp_path, capsys, src: str) -> tuple[int, str]:
    return _run(check_engine_guards, monkeypatch, tmp_path, src, capsys)


@pytest.mark.parametrize(
    "body",
    [
        '\tvar c = _color(req["color"])\n',
        '\tvar c = _color(req.get("color", ""))\n',
        "\tvar c = _color(req['color'])\n",
        "\tvar c = _color(req.color)\n",
        '\tvar c = Color(req["color"])\n',
        '\tvar raw = req["color"]\n\tvar c = _color(raw)\n',
        '\tfor entry in req["objects"]:\n\t\tvar c = _color(entry["color"])\n',
        '\t# _color_requested(req, "color") is checked by the caller\n'
        '\tvar c = _color(req["color"])\n',
        # the guard names another dictionary
        '\tif _bad_color(req, ["color"]) != "": return\n\tvar c = _color(entry["color"])\n',
    ],
)
def test_each_unvalidated_colour_read_fails(monkeypatch, tmp_path, capsys, body):
    code, out = _guard(monkeypatch, tmp_path, capsys, "func _a(req):\n" + body)
    assert code == 1 and "without validating" in out


@pytest.mark.parametrize(
    "guard",
    [
        '\tif _bad_color(req, ["color"]) != "": return\n',
        '\tif _color_requested(req, "color"): pass\n',
    ],
)
def test_a_validated_colour_passes(monkeypatch, tmp_path, capsys, guard):
    src = "func _a(req):\n" + guard + '\tvar c = _color(req["color"])\n'
    assert _guard(monkeypatch, tmp_path, capsys, src)[0] == 0


CREATE = "\tvar n = level.Lights.CreateLight(1)\n"


@pytest.mark.parametrize(
    "body",
    [
        "\tvar n = level.Lights.CreateLight(1) # _mark_saveable(n) todo\n",
        CREATE + '\tprint("_mark_saveable(n) skipped")\n',
        CREATE + "\tif req.has('x'): _mark_saveable(n)\n",
        CREATE + "\tif req.has('x'):\n\t\t_mark_saveable(n)\n",
        CREATE + "\t_mark_saveable(n)\n\t_mark_saveable(n)\n"
        "\tvar b = level.Objects.CreateObject(2)\n",
        CREATE + "\tvar b = level.Objects.CreateObject(2)\n"
        "\t_mark_saveable(n)\n\t_mark_saveable(n)\n",
        '\tvar n = level.Lights.call("CreateLight", 1)\n',
        "\tvar n = Light2D.new()\n\tlevel.Lights.add_child(n)\n",
        "\tvar n = src.duplicate()\n\tsrc.get_parent().add_child(n)\n",
        '\tvar n = scene.instance()\n\tlevel.Objects.call_deferred("add_child", n)\n',
    ],
)
def test_each_unsaveable_node_fails(monkeypatch, tmp_path, capsys, body):
    code, out = _guard(monkeypatch, tmp_path, capsys, "func _a(req):\n" + body)
    assert code == 1 and "saveable" in out, out


@pytest.mark.parametrize(
    "body",
    [
        CREATE + "\tif n != null:\n\t\t_mark_saveable(n)\n",
        CREATE + '\tn.set_meta("preview", false)\n',
        # a second mark of one node does not use up the other create's turn
        CREATE + "\tvar b = level.Objects.CreateObject(2)\n"
        "\t_mark_saveable(n)\n\t_mark_saveable(n)\n\t_mark_saveable(b)\n",
        # an existing node going back into the tree is not a new one
        '\tparent.call_deferred("add_child", node)\n',
    ],
)
def test_a_node_that_is_always_marked_passes(monkeypatch, tmp_path, capsys, body):
    code, out = _guard(monkeypatch, tmp_path, capsys, "func _a(req):\n" + body)
    assert code == 0, out


def test_a_create_in_a_function_without_an_underscore_fails(monkeypatch, tmp_path, capsys):
    code, out = _guard(monkeypatch, tmp_path, capsys, "func add_thing(req):\n" + CREATE)
    assert code == 1 and "add_thing has 1 creates" in out


@pytest.mark.parametrize(
    "body",
    [
        "\tvar w = Global.World\n\tw.DeleteLevel(1)\n",
        "\tGlobal.World.SetLevel(1, false)\n\t# _rearm_active_tool() not needed\n",
        "\t_rearm_active_tool()\n\tGlobal.World.DeleteLevel(1)\n",
        "\tGlobal.World.DeleteLevel(1)\n\tif req.has('x'): return 1\n\t_rearm_active_tool()\n",
        # the null that is tested is not the teardown's own result
        "\tvar lv = Global.World.CreateLevel('a')\n\tif other == null: return 1\n"
        "\t_rearm_active_tool()\n",
    ],
)
def test_each_teardown_without_a_rearm_on_every_path_fails(monkeypatch, tmp_path, capsys, body):
    code, out = _guard(monkeypatch, tmp_path, capsys, "func _d(req):\n" + body)
    assert code == 1 and "_rearm_active_tool" in out


def test_returning_when_the_teardown_made_nothing_passes(monkeypatch, tmp_path, capsys):
    src = (
        "func _d(req):\n\tvar lv = Global.World.CreateLevel('a')\n"
        "\tif lv == null:\n\t\treturn 1\n\t_rearm_active_tool()\n"
    )
    assert _guard(monkeypatch, tmp_path, capsys, src)[0] == 0


@pytest.mark.parametrize(
    "src",
    [
        "func _resume(req):\n\t_paused = false\n",
        "func _resume(req):\n\tif req.has('x'): _paused = false\n",
        "func _resume(req):\n\tself._paused = false\n",
        'func _resume(req):\n\tset("_paused", false)\n',
        "func _resume(req):\n\t_on_panel_pause(false)\n",
        'func _resume(req):\n\tcall("_on_panel_pause", false)\n',
        "func _on_panel_resume_cmd(req):\n\t_paused = false\n",
    ],
)
def test_only_the_panel_can_change_pause(monkeypatch, tmp_path, capsys, src):
    code, out = _guard(monkeypatch, tmp_path, capsys, src)
    assert code == 1 and ("Pause" in out or "panel may drive" in out), out


@pytest.mark.parametrize(
    "body",
    [
        '\t_panel_write_setting("check_updates", false)\n',
        "\tvar f = File.new()\n\tf.open(_settings_path(), File.WRITE)\n",
        "\t_write_json_file(_settings_path(), {})\n",
        "\tvar f = File.new()\n\tf.open(base + SETTINGS_FILE, mode)\n\tf.store_string('{}')\n",
    ],
)
def test_no_command_writes_the_panel_settings(monkeypatch, tmp_path, capsys, body):
    code, out = _guard(monkeypatch, tmp_path, capsys, "func _resume(req):\n" + body)
    assert code == 1 and "settings file" in out


def test_the_panel_and_a_reader_of_its_settings_pass(monkeypatch, tmp_path, capsys):
    src = (
        "var _paused := false\n\nfunc _on_panel_pause(pressed):\n\t_paused = pressed\n"
        '\t_panel_write_setting("a", pressed)\n\n'
        "func _panel_settings():\n\treturn _read_json_file(_settings_path())\n\n"
        "func _panel_write_setting(k, v):\n\t_write_json_file(_settings_path(), {k: v})\n"
    )
    code, out = _guard(monkeypatch, tmp_path, capsys, src)
    assert code == 0, out


@pytest.mark.parametrize(
    "line",
    [
        "var l = level.Layers",
        "Global.Camera.MouseZoom(-1)",
        "water_mesh.CreateMesh()",
        'Global.Editor.Toolset.GetToolPanel("a")',
    ],
)
def test_each_forbidden_call_fails(monkeypatch, tmp_path, capsys, line):
    code, _ = _guard(monkeypatch, tmp_path, capsys, f"func _a(req):\n\t{line}\n")
    assert code == 1


# one failing input for each gated function, and the list of them
DELETE_ONE = (
    "func _delete_element(req):\n"
    "\tvar blocked = _prop_detach_error(node)\n"
    '\tif blocked != "": return _err(blocked)\n'
    "\t_detach_node(node, 1)\n"
)
REDO = (
    "func _do_redo():\n"
    "\tvar blocked = _history_refusal(_redo_stack.back(), false)\n"
    '\tif blocked != "": return _err(blocked)\n'
    "\tvar op = _redo_stack.pop_back()\n"
)


@pytest.mark.parametrize("src", [DELETE_ONE, REDO])
def test_redo_and_single_delete_are_gated_too(monkeypatch, tmp_path, capsys, src):
    assert _guard(monkeypatch, tmp_path, capsys, src)[0] == 0
    ignored = src.replace('\tif blocked != "": return _err(blocked)\n', "")
    code, out = _guard(monkeypatch, tmp_path, capsys, ignored)
    assert code == 1 and "preflight" in out


def test_the_preflight_covers_these_four_functions():
    assert set(check_engine_guards.PREFLIGHT) == {
        "_do_undo",
        "_do_redo",
        "_delete_element",
        "_delete_elements",
    }


# ---- check_tool_lifecycle: spellings that used to get past -----------------


def _lifecycle(monkeypatch, tmp_path, capsys, src: str) -> tuple[int, str]:
    return _run(check_tool_lifecycle, monkeypatch, tmp_path, src, capsys)


@pytest.mark.parametrize(
    "line",
    [
        "t.Disable ()",
        "t.Disable( )",
        't.call("Disable")',
        't.callv("Disable", [])',
        't.call_deferred("Disable")',
        'funcref(t, "Disable").call_func()',
    ],
)
def test_each_spelling_of_a_bare_disable_fails(monkeypatch, tmp_path, capsys, line):
    code, out = _lifecycle(monkeypatch, tmp_path, capsys, RELEASE + PAIRED + f"\t{line}\n")
    assert code == 1 and "bare Disable()" in out


def test_a_disable_named_in_a_comment_passes(monkeypatch, tmp_path, capsys):
    src = RELEASE + PAIRED + "\t# never call t.Disable() here\n"
    assert _lifecycle(monkeypatch, tmp_path, capsys, src)[0] == 0


def test_release_tool_without_its_guard_fails(monkeypatch, tmp_path, capsys):
    unguarded = RELEASE.replace("\tif was_active:\n\t\treturn\n", "")
    code, out = _lifecycle(monkeypatch, tmp_path, capsys, unguarded + PAIRED)
    assert code == 1 and "return when was_active" in out


@pytest.mark.parametrize(
    "body",
    [
        # EnableTransformBox is not Enable
        '\tvar t = Global.Editor.Tools["SelectTool"]\n\tt.EnableTransformBox(true)\n'
        "\t_release_tool(t, false)\n",
        '\tvar t = Global.Editor.Tools["ObjectTool"]\n\t_enable_tool(t)\n'
        "\t# _release_tool(t, false) later\n",
        '\tvar t = Global.Editor.Tools[req["tool"]]\n\tt.Enable()\n',
        '\tvar t = Global.Editor.Tools.get("ObjectTool")\n\tt.Enable()\n',
    ],
)
def test_each_unpaired_handler_fails(monkeypatch, tmp_path, capsys, body):
    code, out = _lifecycle(monkeypatch, tmp_path, capsys, RELEASE + "\nfunc _foo(req):\n" + body)
    assert code == 1 and "_foo drives" in out, out


def test_a_return_that_leaves_the_tool_enabled_fails(monkeypatch, tmp_path, capsys):
    src = RELEASE + ENABLED + '\tif not req.has("x"): return _err("x")\n\t_release_tool(t, false)\n'
    code, out = _lifecycle(monkeypatch, tmp_path, capsys, src)
    assert code == 1 and "returns before releasing" in out


# ---- every checker, run the way the gate runs it ---------------------------

BAD_MOD = "\tmatch cmd:\n\nfunc _a(req):\n\tGlobal.World.DeleteLevel(_gone())\n" + (
    '\nfunc _b(req):\n\tvar t = Global.Editor.Tools["ObjectTool"]\n\tt.Disable()\n'
)
CHECKERS = [
    "tools/check_gdscript.py",
    "tools/check_command_contract.py",
    "tools/check_tool_lifecycle.py",
    "tools/check_engine_guards.py",
]


@pytest.mark.parametrize("script", CHECKERS)
def test_the_gate_turns_red_on_each_checkers_finding(script, tmp_path, monkeypatch, capsys):
    """The gate reads only the exit status, from the command in its own list."""
    import gate

    server = Path(__file__).resolve().parents[1]
    tree = tmp_path / "server"
    (tree / "tools").mkdir(parents=True)
    (tree / "battlemap_mcp").mkdir()
    for name in CHECKERS:
        shutil.copy(server / name, tree / name)
    (tree / "battlemap_mcp/server.py").write_text(
        'def thing(a):\n    return bridge.request("thing", a=a)\n', encoding="utf-8"
    )
    mod = tmp_path / "mod/battlemap-mcp-bridge/scripts/tools/mcp_bridge.gd"
    mod.parent.mkdir(parents=True)
    mod.write_text(BAD_MOD, encoding="utf-8")
    entries = [entry for entry in gate.CHECKS if script in entry[1]]
    assert len(entries) == 1, f"the gate does not run {script}"
    label, argv, _cwd, slow = entries[0]
    assert slow is False
    monkeypatch.setattr(gate, "CHECKS", [(label, argv, tree, slow)])
    monkeypatch.setattr("sys.argv", ["gate.py", "--quick"])

    assert gate.main() == 1
    assert f"FAIL  {label}" in capsys.readouterr().out


# ---- check_command_contract ------------------------------------------------

SERVER_SRC = """
def thing(a: int, extra: int = 0):
    return bridge.request("thing", a=a, extra=extra)
"""


def _contract(monkeypatch, tmp_path, capsys, gd: str, server: str = SERVER_SRC):
    srv = tmp_path / "server.py"
    srv.write_text(server, encoding="utf-8")
    return _run(check_command_contract, monkeypatch, tmp_path, gd, capsys, SERVER=srv)


def _gd(body: str) -> str:
    return '\tmatch cmd:\n\t\t"thing": return _thing(req)\n\nfunc _thing(req):\n' + body


def test_a_key_sent_but_never_read_fails(monkeypatch, tmp_path, capsys):
    code, out = _contract(monkeypatch, tmp_path, capsys, _gd('\treturn req["a"]\n'))
    assert code == 1 and "UNREAD  thing.extra" in out


def test_a_key_read_unguarded_but_never_sent_fails(monkeypatch, tmp_path, capsys):
    gd = _gd('\treturn [req["a"], req["extra"], req["ghost"]]\n')
    code, out = _contract(monkeypatch, tmp_path, capsys, gd)
    assert code == 1 and "MISSING thing.ghost" in out


def test_matching_keys_pass_the_contract_check(monkeypatch, tmp_path, capsys):
    code, _ = _contract(monkeypatch, tmp_path, capsys, _gd('\treturn [req["a"], req["extra"]]\n'))
    assert code == 0


@pytest.mark.parametrize(
    "body",
    [
        '\t# req["extra"] is not used yet\n\treturn req["a"]\n',
        '\tif false: return _err("req.extra is unsupported")\n\treturn req["a"]\n',
        '\tif req.has("extra"): pass\n\treturn req["a"]\n',
        '\tlight_req["extra"] = 1\n\treturn req["a"]\n',
    ],
)
def test_a_key_only_mentioned_is_not_read(monkeypatch, tmp_path, capsys, body):
    code, out = _contract(monkeypatch, tmp_path, capsys, _gd(body))
    assert code == 1 and "UNREAD  thing.extra" in out


def test_a_key_spelled_like_a_dictionary_method_is_not_read_by_it(monkeypatch, tmp_path, capsys):
    server = SERVER_SRC.replace("extra", "size")
    gd = _gd('\tif req.size() > 0: pass\n\treturn req["a"]\n')
    code, out = _contract(monkeypatch, tmp_path, capsys, gd, server)
    assert code == 1 and "UNREAD  thing.size" in out


SOMETIMES = """
def thing(a, extra=None):
    params = {"a": a}
    if extra is not None:
        params["extra"] = extra
    return bridge.request("thing", **params)
"""


def test_a_key_sent_only_sometimes_and_read_unguarded_fails(monkeypatch, tmp_path, capsys):
    gd = _gd('\treturn [req["a"], req["extra"]]\n')
    code, out = _contract(monkeypatch, tmp_path, capsys, gd, SOMETIMES)
    assert code == 1 and "MISSING thing.extra" in out and "only sometimes" in out


def test_one_call_site_that_leaves_a_key_out_makes_it_optional(monkeypatch, tmp_path, capsys):
    server = SERVER_SRC + '\ndef other(a):\n    return bridge.request("thing", a=a)\n'
    gd = _gd('\treturn [req["a"], req["extra"]]\n')
    code, out = _contract(monkeypatch, tmp_path, capsys, gd, server)
    assert code == 1 and "MISSING thing.extra" in out


@pytest.mark.parametrize(
    "guard",
    ['if req.has("extra"):', 'if _color_requested(req, "extra"):'],
)
def test_a_guarded_optional_key_passes(monkeypatch, tmp_path, capsys, guard):
    gd = _gd(f'\t{guard} print(req["extra"])\n\treturn req["a"]\n')
    code, out = _contract(monkeypatch, tmp_path, capsys, gd, SOMETIMES)
    assert code == 0, out


def test_a_command_the_mod_does_not_dispatch_fails(monkeypatch, tmp_path, capsys):
    server = SERVER_SRC + '\ndef other():\n    return bridge.request("no_such_cmd", z=1)\n'
    gd = _gd('\treturn [req["a"], req["extra"]]\n')
    code, out = _contract(monkeypatch, tmp_path, capsys, gd, server)
    assert code == 1 and "UNKNOWN no_such_cmd" in out


@pytest.mark.parametrize(
    "arm",
    [
        '\t\t"thing":\n\t\t\treturn _thing(req)\n',
        '\t\t"thing", "thing2": return _thing(req)\n',
        '\t\t"thing": result = _thing(req)\n',
    ],
)
def test_every_shape_of_dispatch_arm_is_checked(monkeypatch, tmp_path, capsys, arm):
    gd = "\tmatch cmd:\n" + arm + '\nfunc _thing(req):\n\treturn req["a"]\n'
    code, out = _contract(monkeypatch, tmp_path, capsys, gd)
    assert code == 1 and "UNREAD  thing.extra" in out
    assert "thing.a " not in out  # the arm's handler was found, so it reads a


@pytest.mark.parametrize("cmd,code_wanted", [("ghost", 1), ("debug_ghost", 0)])
def test_a_handler_no_tool_calls_is_unreachable(monkeypatch, tmp_path, capsys, cmd, code_wanted):
    gd = (
        f'\tmatch cmd:\n\t\t"thing": return _thing(req)\n\t\t"{cmd}": return _g(req)\n\n'
        'func _thing(req):\n\treturn [req["a"], req["extra"]]\n\nfunc _g(req):\n\treturn 1\n'
    )
    code, out = _contract(monkeypatch, tmp_path, capsys, gd)
    assert code == code_wanted
    assert (f"UNREACHABLE {cmd}" in out) == bool(code_wanted)


@pytest.mark.parametrize(
    "module", [check_command_contract, check_engine_guards, check_tool_lifecycle]
)
def test_checkers_accept_the_real_mod(module):
    """The shipped mod is the known-good case; a checker that rejects it is broken."""
    assert module.main() == 0
