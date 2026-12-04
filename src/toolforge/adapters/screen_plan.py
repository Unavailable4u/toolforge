"""Screen plans (S05): a forged tool that drives a graphical program is **data, not code**.

A tool of `kind: "screen_plan"` is one JSON file, `plan.json`: a list of steps from a closed vocabulary (`launch`, `wait_window`,
`read_tree`, `click`, `focus`, `type`, `read_text`, `close`). A plan starts one program from `PROGRAMS`, a list this module owns and
the desktop image installs, and acts on it through the program's **accessibility tree**: a control is named by its role and its
accessible name. There is no pixel position, no drag, no screenshot, no script and no command line.

A `{{arg}}` template can put the caller's text in one place only: the `text` of a `type` step, which must be exactly one template,
so an author cannot choose what is typed. A program, a window title, a role, a control name, a key and a field name are always fixed
in the plan, and typed text holds no line break, tab or other control character, so it cannot press a key that is not in `KEYS`.

This module is plain Python with no display and no Docker: the vocabulary and its limits (`STEPS`, `LIMITS`), `validate_plan`,
`render_plan` (templates), and `run_steps`, which drives anything with a `call(action, params) -> dict` method: the recorded
`FixtureScreen` that gate G3 uses, or the accessibility backend inside the sandbox (`sandbox/assets/screen_driver.py`). The driver
copies this file into the sandbox and imports it, so **only the standard library may be imported at module level**.

The credential check is a heuristic on names, as for browser plans. What holds regardless: a screen plan declares no network and no
secret, and runs in a sandbox with no route out.

Proven by `tests/test_screen_plan.py` (every rule, template injection attempts, the executor against recorded screens).
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Protocol

PLAN_KIND = "screen_plan"
PLAN_FILE = "plan.json"


class Program(NamedTuple):
    """One program a plan may start. `command` is the whole command line: a plan adds nothing to it."""

    command: tuple[str, ...]
    window: str  # text its main window's title holds
    package: str  # the Ubuntu package images/desktop installs
    summary: str


# The one list of programs. `images/desktop/Dockerfile` installs every `package` (drift-tested) and `docs/screen-plans.md` names each.
# Do not add a program that can run commands (a terminal, a file manager with "open with", an editor with a shell tool), that needs a
# network, or that has not been driven reliably through its accessibility tree.
PROGRAMS: dict[str, Program] = {
    "calculator": Program(("/usr/bin/galculator",), "galculator", "galculator", "galculator, a calculator"),
    "editor": Program(
        ("/usr/bin/mousepad", "--disable-server"), "Mousepad", "mousepad", "Mousepad, a plain text editor"
    ),
}

# The roles a step may name, as the accessibility tree reports them. There is no terminal and no password role here.
ROLES: tuple[str, ...] = (
    "push button",
    "toggle button",
    "check box",
    "radio button",
    "menu",
    "menu item",
    "check menu item",
    "radio menu item",
    "page tab",
    "combo box",
    "list item",
    "table cell",
    "label",
    "text",
    "entry",
    "status bar",
)

# The keys a `type` step may press after its text, and their X keysyms. No modifier exists, so there is no key chord.
KEYS: dict[str, int] = {"enter": 0xFF0D, "tab": 0xFF09, "escape": 0xFF1B, "backspace": 0xFF08}

# Every number, length and count. A step name is the most steps of that kind one plan may have.
LIMITS: dict[str, int] = {
    "launch": 1,
    "wait_window": 5,
    "read_tree": 2,
    "click": 20,
    "focus": 5,
    "type": 8,
    "read_text": 10,
    "close": 1,
    "plan_bytes": 16384,
    "steps": 40,
    "fields": 10,
    "programs": 1,
    "title_chars": 80,
    "name_chars": 80,
    "typed_chars": 200,
    "text_chars": 2000,
    "tree_chars": 4000,
    "window_wait_ms": 10000,
    "control_wait_ms": 3000,
    "settle_ms": 350,
    "tree_nodes": 3000,
    "tree_depth": 40,
}

NAME = re.compile(r"[a-z][a-z0-9_]{0,30}")
TEMPLATE = re.compile(r"\{\{\s*([a-z][a-z0-9_]{0,30})\s*\}\}")
TITLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()-]*")  # the fixed shape of a window title
_CREDENTIAL = re.compile(
    r"passw|passcode|(?<![a-z])pwd(?![a-z])|secret|token|(?<![a-z])otp(?![a-z])|one-time-code|credential|api[-_]?key",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Spec:
    """One argument of a step. Only `typed` may hold a template."""

    kind: str  # program, title, role, name, key, typed, field, int
    required: bool = False
    high: int = 0


STEPS: dict[str, dict[str, Spec]] = {
    "launch": {"program": Spec("program", True)},
    "wait_window": {"title": Spec("title", True)},
    "read_tree": {"field": Spec("field", True), "max_chars": Spec("int", high=LIMITS["tree_chars"])},
    "click": {"role": Spec("role", True), "name": Spec("name", True)},
    "focus": {"role": Spec("role", True), "name": Spec("name", True)},
    "type": {
        "role": Spec("role", True),
        "name": Spec("name", True),
        "text": Spec("typed"),
        "key": Spec("key"),
    },
    "read_text": {
        "field": Spec("field", True),
        "role": Spec("role", True),
        "name": Spec("name", True),
        "max_chars": Spec("int", high=LIMITS["text_chars"]),
    },
    "close": {},
}
EXTRACTING = ("read_tree", "read_text")


@dataclass(frozen=True)
class PlanIssue:
    path: str  # `steps[2].role`
    message: str


class PlanError(ValueError):
    """A plan cannot be run with these arguments. `code` is stable: `missing_arg`, `bad_arg`, `too_long`."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PlanFailure(Exception):
    """A step failed while running. `kind` is `program` (the program did not start or stopped), `screen` (a window or control was
    not there, or refused the action), `desktop` (the virtual display could not be set up: the operator's problem) or `timeout`."""

    def __init__(self, kind: str, message: str, step: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.step = step


# --- Reading and validating ------------------------------------------------------------------------------------------------


def parse_plan(text: str) -> tuple[Any, list[PlanIssue]]:
    """`(plan, issues)` from the text of `plan.json`. A file that is not JSON, or is too large, gives `(None, issues)`."""
    if len(text.encode("utf-8")) > LIMITS["plan_bytes"]:
        return None, [PlanIssue("plan.json", f"the plan is larger than {LIMITS['plan_bytes'] // 1024} KB")]
    try:
        return json.loads(text), []
    except (ValueError, RecursionError):
        return None, [PlanIssue("plan.json", "the plan is not valid JSON")]


def _has_hidden(text: str) -> bool:
    """A control, invisible, surrogate, unassigned or line-separator character."""
    return any(unicodedata.category(char)[0] == "C" or char in "\u2028\u2029" for char in text)


def _check_value(spec: Spec, value: Any, arg_names: Collection[str], programs: Collection[str]) -> str | None:
    kind = spec.kind
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            return "must be a whole number"
        return None if 1 <= value <= spec.high else f"must be 1 to {spec.high}"
    if not isinstance(value, str):
        return "must be text"
    if kind == "program":
        if value not in PROGRAMS:
            return f"must be one of the programs in the desktop image ({', '.join(PROGRAMS)}), never a path"
        return None if value in programs else "is not named in permissions.programs"
    if kind == "role":
        return None if value in ROLES else f"must be one of: {', '.join(ROLES)}"
    if kind == "key":
        return None if value in KEYS else f"must be one of: {', '.join(KEYS)} (there are no key chords)"
    if kind == "field":
        if NAME.fullmatch(value):
            return None
        return "must be a lower-case name like result (letters, digits, underscores)"
    if kind == "typed":
        found = TEMPLATE.fullmatch(value)
        if not found:
            return "must be exactly one {{argument}}: a plan types only what the caller sent"
        name = found.group(1)
        if name not in arg_names:
            return f"names {{{{{name}}}}}, which is not a property of input_schema"
        if _CREDENTIAL.search(name):
            return f"types the argument {name!r}; a plan never carries a credential"
        return None
    # title and name: fixed text
    limit = LIMITS["title_chars" if kind == "title" else "name_chars"]
    if len(value) > limit:
        return f"is longer than {limit} characters"
    if "{{" in value or "}}" in value:
        return "must be fixed in the plan: an argument never chooses a window or a control"
    if _has_hidden(value):
        return "contains a control or invisible character"
    if kind == "title":
        return None if TITLE.fullmatch(value) else "must be plain words (letters, digits, space . _ ( ) -)"
    if value != value.strip():
        return "must not start or end with a space"
    if _CREDENTIAL.search(value):
        return "names a credential field; a plan never touches one"
    return None


def validate_plan(plan: object, *, programs: Sequence[str], arg_names: Collection[str]) -> list[PlanIssue]:
    """Every problem with `plan`, at once. `programs` are the manifest's `permissions.programs`; `arg_names` the input properties."""
    if not isinstance(plan, dict) or set(plan) != {"steps"} or not isinstance(plan["steps"], list):
        return [PlanIssue("plan", 'the plan is an object with one key, "steps", holding a list of steps')]
    steps = plan["steps"]
    if not 1 <= len(steps) <= LIMITS["steps"]:
        return [PlanIssue("steps", f"a plan has 1 to {LIMITS['steps']} steps, not {len(steps)}")]
    issues: list[PlanIssue] = []
    names: list[str] = []
    counts: dict[str, int] = {}
    fields: set[str] = set()
    launched: set[str] = set()
    for index, step in enumerate(steps):
        where = f"steps[{index}]"
        if not isinstance(step, dict) or not isinstance(step.get("step"), str):
            issues.append(PlanIssue(where, 'every step is an object with a "step" name'))
            names.append("")
            continue
        name = step["step"]
        names.append(name)
        if name not in STEPS:
            issues.append(PlanIssue(where, f"unknown step {name[:30]!r}; the steps are: {', '.join(STEPS)}"))
            continue
        specs = STEPS[name]
        for key in step:
            if key != "step" and key not in specs:
                issues.append(PlanIssue(f"{where}.{key[:30]}", f"{name} has no argument {key[:30]!r}"))
        for key, spec in specs.items():
            if key not in step:
                if spec.required:
                    issues.append(PlanIssue(f"{where}.{key}", f"{name} needs {key}"))
                continue
            problem = _check_value(spec, step[key], arg_names, programs)
            if problem:
                issues.append(PlanIssue(f"{where}.{key}", f"{key} {problem}"))
        counts[name] = counts.get(name, 0) + 1
        if name == "type" and "text" not in step and "key" not in step:
            issues.append(PlanIssue(where, "type needs text, a key or both"))
        if name == "launch" and isinstance(step.get("program"), str):
            launched.add(step["program"])
        if name in EXTRACTING and isinstance(step.get("field"), str):
            if step["field"] in fields:
                issues.append(PlanIssue(f"{where}.field", f"the field {step['field']!r} is named twice"))
            fields.add(step["field"])
    for name in STEPS:
        if counts.get(name, 0) > LIMITS[name]:
            issues.append(
                PlanIssue("steps", f"a plan has at most {LIMITS[name]} {name} steps, not {counts[name]}")
            )
    if names[:2] != ["launch", "wait_window"]:
        issues.append(PlanIssue("steps", "a plan starts with a launch step and then a wait_window step"))
    if "close" in names[:-1]:
        issues.append(PlanIssue("steps", "close can only be the last step"))
    for program in sorted(set(programs) - launched):
        issues.append(
            PlanIssue(
                "permissions.programs",
                f"{program[:30]!r} is asked for and never launched; ask only for what the plan uses",
            )
        )
    if not fields:
        issues.append(
            PlanIssue("steps", "a plan needs at least one read_text or read_tree step: that is its output")
        )
    if len(fields) > LIMITS["fields"]:
        issues.append(PlanIssue("steps", f"a plan has at most {LIMITS['fields']} output fields"))
    return issues


def template_args(plan: Mapping[str, Any]) -> list[str]:
    """The argument names the plan's templates use (sorted, no repeats)."""
    names: set[str] = set()
    for step in plan.get("steps", []):
        if step.get("step") == "type" and isinstance(step.get("text"), str):
            names.update(TEMPLATE.findall(step["text"]))
    return sorted(names)


def output_fields(steps: Sequence[Mapping[str, Any]]) -> list[str]:
    return [s["field"] for s in steps if s.get("step") in EXTRACTING and "field" in s]


def program_of(steps: Sequence[Mapping[str, Any]]) -> str:
    """The program a validated plan starts."""
    return str(next(s["program"] for s in steps if s.get("step") == "launch"))


# --- Rendering -------------------------------------------------------------------------------------------------------------


def _argument(args: Mapping[str, Any], name: str) -> str:
    if name not in args:
        raise PlanError("missing_arg", f"the plan needs the argument {name!r}")
    value = args[name]
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise PlanError("bad_arg", f"the argument {name!r} must be text or a number to be typed")
    try:
        text = str(value)
    except ValueError:  # an integer too long to write out
        raise PlanError("too_long", f"the argument {name!r} is too long") from None
    if len(text) > LIMITS["typed_chars"]:
        raise PlanError(
            "too_long", f"the argument {name!r} is longer than {LIMITS['typed_chars']} characters"
        )
    if _has_hidden(text):
        raise PlanError(
            "bad_arg",
            f"the argument {name!r} holds a line break, tab or other control or invisible character",
        )
    return text


def render_plan(plan: Mapping[str, Any], args: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The steps with every template filled in from `args`. Raises `PlanError`.

    Only the `text` of a `type` step changes, it is filled once (a value that looks like a template stays as it is), and every other
    key of every step is copied, so no argument can add a step, pick a program or a control, or press a key.
    """
    rendered: list[dict[str, Any]] = []
    for step in plan["steps"]:
        out = dict(step)
        if out.get("step") == "type" and "text" in out:
            found = TEMPLATE.fullmatch(str(out["text"]))
            if not found:
                raise PlanError("bad_arg", "a type step's text is not one {{argument}}")
            out["text"] = _argument(args, found.group(1))
        rendered.append(out)
    return rendered


# --- Running ---------------------------------------------------------------------------------------------------------------


class Screen(Protocol):
    def call(self, action: str, params: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class StepsResult:
    fields: dict[str, str] = field(default_factory=dict)
    steps_run: int = 0


def tree_line(depth: int, role: str, name: str, text: str) -> str:
    """One line of `read_tree`: the same form for a recorded screen and a real one."""
    line = "  " * depth + role
    if name:
        line += " " + json.dumps(name, ensure_ascii=False)
    if text:
        line += ": " + json.dumps(text, ensure_ascii=False)
    return line


def clean(value: str, limit: int) -> str:
    """Text from a program is untrusted: cleaned and clipped on the host (imported here: this module must load in the sandbox)."""
    from toolforge import textsafety

    return textsafety.sanitize(value, max_chars=max(limit, textsafety.MIN_MAX_CHARS))[:limit]


def clip(value: str, limit: int) -> str:
    """What the driver inside the sandbox uses: only a length cap, because the host cleans what comes back."""
    return value[:limit]


def run_steps(
    steps: Sequence[Mapping[str, Any]], screen: Screen, *, cleaner: Callable[[str, int], str] = clean
) -> StepsResult:
    """Run rendered steps against `screen`. Raises `PlanFailure`. Returns the fields the read steps named."""
    result = StepsResult()
    for index, step in enumerate(steps):
        name = step["step"]
        params = {key: value for key, value in step.items() if key not in ("step", "field", "max_chars")}
        if name == "read_tree":
            limit = step.get("max_chars", LIMITS["tree_chars"])
            reply = _ask(screen, "tree", {"max_chars": limit}, index)
            result.fields[step["field"]] = cleaner(str(reply.get("text", "")), limit)
        elif name == "read_text":
            limit = step.get("max_chars", LIMITS["text_chars"])
            reply = _ask(screen, "text", params, index)
            result.fields[step["field"]] = cleaner(str(reply.get("text", "")), limit)
        elif name in STEPS:
            _ask(screen, name, params, index)
        else:
            raise PlanFailure("screen", f"unknown step {str(name)[:30]!r}", index)
        result.steps_run += 1
    return result


def _ask(screen: Screen, action: str, params: dict[str, Any], index: int) -> dict[str, Any]:
    reply = screen.call(action, params)
    if not isinstance(reply, dict) or not reply.get("ok"):
        why = reply.get("error") if isinstance(reply, dict) else None
        kind = reply.get("kind", "screen") if isinstance(reply, dict) else "screen"
        raise PlanFailure(kind, f"step {index + 1} ({action}) failed: {str(why or 'no reply')[:200]}", index)
    return reply


__all__ = [
    "EXTRACTING",
    "KEYS",
    "LIMITS",
    "PLAN_FILE",
    "PLAN_KIND",
    "PROGRAMS",
    "ROLES",
    "STEPS",
    "PlanError",
    "PlanFailure",
    "PlanIssue",
    "Program",
    "StepsResult",
    "clean",
    "clip",
    "output_fields",
    "parse_plan",
    "program_of",
    "render_plan",
    "run_steps",
    "template_args",
    "tree_line",
    "validate_plan",
]
