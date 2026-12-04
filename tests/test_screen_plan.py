"""The screen plan language (S05): its rules, rendering, the executor against recorded screens, and what the repository says about it.

No sandbox and no program: `tests/docker/test_screen_plans.py` runs the real ones.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
from screen_helpers import FIXTURE, MANIFEST, PACK, PLAN, PROGRAMS, screen_package

from toolforge.adapters import screen_fixture, screen_plan
from toolforge.config import Settings

ROOT = Path(__file__).resolve().parent.parent
ARGS = {"expression"}


def issues(plan: Any, *, programs: list[str] | None = None) -> str:
    found = screen_plan.validate_plan(
        plan, programs=PROGRAMS if programs is None else programs, arg_names=ARGS
    )
    return "; ".join(f"{i.path}: {i.message}" for i in found)


def changed(index: int, **values: Any) -> dict[str, Any]:
    plan = copy.deepcopy(PLAN)
    plan["steps"][index].update(values)
    return plan


def with_steps(*extra: dict[str, Any]) -> dict[str, Any]:
    return {"steps": [*copy.deepcopy(PLAN["steps"]), *extra]}


def test_the_reference_plan_is_valid() -> None:
    assert issues(PLAN) == ""
    assert screen_plan.template_args(PLAN) == ["expression"]
    assert screen_plan.output_fields(PLAN["steps"]) == ["result"]
    assert screen_plan.program_of(PLAN["steps"]) == "calculator"
    assert screen_package().validate(Settings()).ok


# --- The rules ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "plan",
    [None, [], {}, {"steps": "launch"}, {"steps": [], "env": {}}, {"steps": []}, {"steps": [5, "launch"]}],
)
def test_the_wrong_shape_is_refused(plan: Any) -> None:
    assert issues(plan)


@pytest.mark.parametrize(
    "step",
    [
        {"step": "run", "command": "id"},
        {"step": "exec"},
        {"step": "evaluate", "script": "1"},
        {"step": "screenshot"},
        {"step": "click_at", "x": 1, "y": 2},
        {"step": "drag"},
        {"step": "goto", "url": "https://a.example.com/"},
        {"step": "wait", "ms": 1_000_000},
    ],
)
def test_there_is_no_other_step(step: dict[str, Any]) -> None:
    assert "unknown step" in issues(with_steps(step))


@pytest.mark.parametrize("extra", ["command", "args", "env", "x", "y", "timeout_ms", "selector", "xpath"])
@pytest.mark.parametrize("index", range(len(PLAN["steps"])))
def test_no_step_takes_another_argument(index: int, extra: str) -> None:
    assert "has no argument" in issues(changed(index, **{extra: "1"}))


@pytest.mark.parametrize(
    "program", ["terminal", "xterm", "/bin/sh", "/usr/bin/galculator", "galculator", "", "{{expression}}"]
)
def test_a_program_comes_from_the_list_and_is_never_a_path(program: str) -> None:
    assert "must be one of the programs" in issues(changed(0, program=program), programs=[program])


def test_a_program_the_manifest_does_not_ask_for_is_refused() -> None:
    assert "not named in permissions.programs" in issues(changed(0, program="editor"))


def test_a_program_asked_for_and_not_launched_is_refused() -> None:
    assert "never launched" in issues(PLAN, programs=["calculator", "editor"])


@pytest.mark.parametrize(
    ("index", "key"),
    [(1, "title"), (2, "role"), (2, "name"), (3, "role"), (3, "name"), (3, "key"), (4, "field"), (4, "name")],
)
def test_only_typed_text_takes_an_argument(index: int, key: str) -> None:
    assert issues(changed(index, **{key: "{{expression}}"}))


@pytest.mark.parametrize(
    "text",
    [
        "1+1",
        "x {{expression}}",
        "{{expression}}\n",
        "{{expression}}{{expression}}",
        "{{ expression",
        "{expression}",
        "",
        5,
    ],
)
def test_typed_text_is_exactly_one_argument(text: Any) -> None:
    assert "steps[3].text" in issues(changed(3, text=text))


def test_a_template_must_name_an_input_property() -> None:
    assert "not a property of input_schema" in issues(changed(3, text="{{other}}"))


@pytest.mark.parametrize("name", ["password", "api_key", "token", "client_secret", "otp"])
def test_a_credential_is_never_typed_or_touched(name: str) -> None:
    typed = screen_plan.validate_plan(changed(3, text=f"{{{{{name}}}}}"), programs=PROGRAMS, arg_names={name})
    assert any("never carries a credential" in i.message for i in typed)
    assert "names a credential field" in issues(changed(3, name=name))


@pytest.mark.parametrize("key", ["ctrl+c", "ctrl", "alt+f2", "super", "f10", "Return", "delete"])
def test_there_are_no_key_chords(key: str) -> None:
    assert "no key chords" in issues(changed(3, key=key))


@pytest.mark.parametrize("role", ["terminal", "password text", "frame", "anything", "TEXT"])
def test_roles_are_a_closed_list(role: str) -> None:
    assert "role must be one of" in issues(changed(3, role=role))


@pytest.mark.parametrize("title", ["", " x", "a\nb", "a\u202eb", "galculator; id", "x" * 81])
def test_a_window_title_is_plain_words(title: str) -> None:
    assert "steps[1].title" in issues(changed(1, title=title))


@pytest.mark.parametrize("name", [" AC", "AC ", "a\u200bb", "a\x1bb", "x" * 81])
def test_a_control_name_holds_nothing_hidden(name: str) -> None:
    assert "steps[2].name" in issues(changed(2, name=name))


@pytest.mark.parametrize("value", [0, -1, 2001, 1.5, True, "10"])
def test_max_chars_is_a_whole_number_in_range(value: Any) -> None:
    assert "max_chars" in issues(changed(4, max_chars=value))


def test_the_order_of_a_plan_is_fixed() -> None:
    steps = PLAN["steps"]
    assert "starts with a launch step" in issues({"steps": [steps[1], steps[0], *steps[2:]]})
    assert "starts with a launch step" in issues({"steps": [steps[0], *steps[2:]]})
    assert "close can only be the last step" in issues({"steps": [*steps[:2], {"step": "close"}, *steps[2:]]})
    assert issues(with_steps({"step": "close"})) == ""
    assert "at least one read_text or read_tree" in issues({"steps": steps[:4]})
    assert "named twice" in issues(with_steps(steps[4]))
    assert "needs text, a key or both" in issues(with_steps({"step": "type", "role": "text", "name": ""}))
    assert "type needs name" in issues(with_steps({"step": "type", "role": "text", "key": "enter"}))


@pytest.mark.parametrize(
    "name", [n for n in screen_plan.STEPS if n not in ("launch", "wait_window", "close")]
)
def test_every_step_has_a_most(name: str) -> None:
    step = {
        "read_tree": {"step": "read_tree", "field": "f"},
        "click": {"step": "click", "role": "toggle button", "name": "AC"},
        "focus": {"step": "focus", "role": "text", "name": ""},
        "type": {"step": "type", "role": "text", "name": "", "key": "enter"},
        "read_text": {"step": "read_text", "field": "f", "role": "text", "name": ""},
    }[name]
    many = [
        {**step, "field": f"f{i}"} if "field" in step else step for i in range(screen_plan.LIMITS[name] + 1)
    ]
    assert f"at most {screen_plan.LIMITS[name]} {name} steps" in issues(with_steps(*many))


def test_a_plan_has_a_most_of_steps_and_bytes() -> None:
    step = {"step": "click", "role": "toggle button", "name": "AC"}
    assert "1 to 40 steps" in issues(with_steps(*([step] * 40)))
    plan, found = screen_plan.parse_plan(json.dumps(PLAN) + " " * screen_plan.LIMITS["plan_bytes"])
    assert plan is None and "larger than" in found[0].message
    for broken in ("{", "[" * 100_000):
        plan, found = screen_plan.parse_plan(broken)
        assert plan is None and found


# --- Rendering ---------------------------------------------------------------------------------------------------------------


def test_rendering_fills_only_the_typed_text() -> None:
    rendered = screen_plan.render_plan(PLAN, {"expression": "6*7", "unused": "x"})
    assert rendered[3]["text"] == "6*7"
    assert [{**s, "text": None} for s in rendered] == [
        {**s, "text": None} for s in screen_plan.render_plan(PLAN, {"expression": "1"})
    ]
    assert PLAN["steps"][3]["text"] == "{{expression}}", "the plan itself is not changed"


@pytest.mark.parametrize(
    "value",
    [
        '"}, {"step": "launch", "program": "editor"}, {"x": "',
        "{{expression}}",
        "$(id); `id` | sh",
        "<Control>q",
        "héllo ঢাকা 😀",
        "../../etc/passwd",
    ],
)
def test_a_value_stays_text_whatever_it_says(value: str) -> None:
    rendered = screen_plan.render_plan(PLAN, {"expression": value})
    assert (
        len(rendered) == len(PLAN["steps"]) and rendered[3]["text"] == value and rendered[3]["key"] == "enter"
    )


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("1\n2", "bad_arg"),
        ("1\r", "bad_arg"),
        ("1\t", "bad_arg"),
        ("\x1b[2J", "bad_arg"),
        ("\x00", "bad_arg"),
        ("a\u2028b", "bad_arg"),
        ("a\u202eb", "bad_arg"),
        ("\ud800", "bad_arg"),
        ("x" * 201, "too_long"),
        pytest.param(10**5000, "too_long", id="huge-int"),
        (True, "bad_arg"),
        (None, "bad_arg"),
        (["a"], "bad_arg"),
    ],
)
def test_a_value_that_could_act_as_a_key_or_is_not_text_is_refused(value: Any, code: str) -> None:
    with pytest.raises(screen_plan.PlanError) as error:
        screen_plan.render_plan(PLAN, {"expression": value})
    assert error.value.code == code


def test_a_missing_argument_is_said() -> None:
    with pytest.raises(screen_plan.PlanError) as error:
        screen_plan.render_plan(PLAN, {})
    assert error.value.code == "missing_arg"


def test_numbers_are_typed_as_written() -> None:
    assert screen_plan.render_plan(PLAN, {"expression": 42})[3]["text"] == "42"


# --- Running against a recorded screen ----------------------------------------------------------------------------------------


def recorded(fixture: Any = None) -> screen_fixture.FixtureScreen:
    screen, problems = screen_fixture.load_fixtures(
        {"fixtures/calculator.json": json.dumps(FIXTURE if fixture is None else fixture)}
    )
    assert screen is not None and not problems, problems
    return screen


def run(args: dict[str, Any], plan: Any = PLAN, screen: Any = None) -> screen_plan.StepsResult:
    return screen_plan.run_steps(screen_plan.render_plan(plan, args), screen or recorded())


@pytest.mark.parametrize("example", MANIFEST["examples"])
def test_the_reference_examples_run_on_the_recording(example: dict[str, Any]) -> None:
    result = run(example["input"])
    assert {"fields": result.fields} == example["output"] and result.steps_run == len(PLAN["steps"])


def test_text_the_recording_does_not_have_leaves_the_screen_as_it_was() -> None:
    assert run({"expression": "9+9"}).fields == {"result": "0"}


def test_read_tree_lists_the_recorded_controls() -> None:
    plan = {"steps": [*PLAN["steps"][:2], {"step": "read_tree", "field": "tree"}]}
    tree = run({}, plan).fields["tree"]
    assert 'frame "galculator"' in tree and 'toggle button "AC"' in tree and 'text: "0"' in tree


@pytest.mark.parametrize(
    ("index", "values", "kind", "needle"),
    [
        (1, {"title": "Mousepad"}, "screen", "no window"),
        (2, {"name": "C"}, "screen", "no control"),
        (4, {"role": "label"}, "screen", "no control"),
    ],
)
def test_a_step_that_finds_nothing_fails_by_number(index: int, values: dict, kind: str, needle: str) -> None:
    with pytest.raises(screen_plan.PlanFailure) as failure:
        run({"expression": "12+30"}, changed(index, **values))
    assert failure.value.kind == kind and failure.value.step == index and needle in failure.value.message


def test_two_controls_that_match_are_a_failure_not_a_guess() -> None:
    fixture = copy.deepcopy(FIXTURE)
    fixture["states"]["empty"]["controls"].append({"role": "toggle button", "name": "AC"})
    with pytest.raises(screen_plan.PlanFailure, match="more than one control"):
        run({"expression": "1"}, screen=recorded(fixture))


def test_a_program_that_was_not_recorded_does_not_start() -> None:
    steps = [{"step": "launch", "program": "editor"}]
    with pytest.raises(screen_plan.PlanFailure) as failure:
        screen_plan.run_steps(steps, recorded())
    assert failure.value.kind == "program"


def test_what_is_read_is_cleaned_and_clipped() -> None:
    fixture = copy.deepcopy(FIXTURE)
    fixture["states"]["empty"]["controls"][1]["text"] = "a\u202eb\x1b[31m" + "x" * 50
    read = run({"expression": "9"}, changed(4, max_chars=10), recorded(fixture)).fields["result"]
    assert len(read) <= 10 and "\u202e" not in read and "\x1b" not in read


@pytest.mark.parametrize("reply", [None, "ok", {"ok": False}, {"ok": 0}, {}])
def test_an_unclear_reply_is_a_failure(reply: Any) -> None:
    class Odd:
        def call(self, action: str, params: dict[str, Any]) -> Any:
            return reply

    with pytest.raises(screen_plan.PlanFailure):
        screen_plan.run_steps(PLAN["steps"], Odd())


@pytest.mark.parametrize(
    "change",
    [
        lambda f: f.pop("title"),
        lambda f: f.update(extra=1),
        lambda f: f.update(program="terminal"),
        lambda f: f.update(start="nowhere"),
        lambda f: f.update(start=["empty"]),
        lambda f: f.update(states={}),
        lambda f: f["states"]["sum"].update(controls=[{"role": "dragon"}]),
        lambda f: f["states"]["sum"].update(controls=[{"role": "text", "text": 5}]),
        lambda f: f["states"]["empty"]["on"][0].update(to="nowhere"),
        lambda f: f["states"]["empty"]["on"][0].update(action="drag"),
        lambda f: f["states"]["empty"].update(script="1"),
    ],
)
def test_a_broken_recording_is_reported_not_run(change: Any) -> None:
    fixture = copy.deepcopy(FIXTURE)
    change(fixture)
    screen, problems = screen_fixture.load_fixtures({"fixtures/a.json": json.dumps(fixture)})
    assert screen is None and problems


def test_no_recording_two_of_one_program_and_bad_json() -> None:
    assert screen_fixture.load_fixtures({"plan.json": "{}"}) == (None, [])
    twice = {"fixtures/a.json": json.dumps(FIXTURE), "fixtures/b.json": json.dumps(FIXTURE)}
    assert "more than once" in screen_fixture.load_fixtures(twice)[1][0]
    assert "not valid JSON" in screen_fixture.load_fixtures({"fixtures/a.json": "{"})[1][0]


# --- What the repository says about it ----------------------------------------------------------------------------------------


def test_the_vocabulary_module_imports_only_the_standard_library_at_load() -> None:
    """The driver copies it into the sandbox, where ToolForge is not installed."""
    tree = ast.parse(Path(screen_plan.__file__).read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for node in tree.body if isinstance(node, ast.Import) for a in node.names}
    names |= {str(node.module).split(".")[0] for node in tree.body if isinstance(node, ast.ImportFrom)}
    assert names <= set(sys.stdlib_module_names) | {"__future__"}, names


def test_the_desktop_image_installs_every_listed_program() -> None:
    text = (ROOT / "images" / "desktop" / "Dockerfile").read_text(encoding="utf-8")
    words = set(re.findall(r"[a-z0-9][a-z0-9.+-]+", text))
    for program in screen_plan.PROGRAMS.values():
        assert program.package in words, program.package
        assert program.command[0].startswith("/usr/bin/")


def test_the_guide_names_every_program_step_key_and_limit() -> None:
    text = (ROOT / "docs" / "screen-plans.md").read_text(encoding="utf-8")
    for word in [*screen_plan.PROGRAMS, *screen_plan.STEPS, *screen_plan.KEYS, *screen_plan.ROLES]:
        assert f"`{word}`" in text, word
    table = dict(re.findall(r"^\| `([a-z_]+)` \| (\d+) \|", text, re.MULTILINE))
    assert {name: int(value) for name, value in table.items()} == screen_plan.LIMITS


def test_the_reference_pack_says_what_it_is() -> None:
    assert (PACK / "README.md").is_file()
    assert MANIFEST["permissions"]["programs"] == PROGRAMS and MANIFEST["permissions"]["network"] == []


def test_a_screen_plan_that_names_no_program_is_refused_for_both_reasons() -> None:
    package = screen_package(permissions={**MANIFEST["permissions"], "programs": []})
    codes = {issue.code for issue in package.validate(Settings()).issues}
    assert codes == {"plan.permissions", "plan.invalid"}
