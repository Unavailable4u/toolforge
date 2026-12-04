"""A screen that replays a recording, for gate G3's dry run and for tests. It is not a program and runs nothing.

A package of kind `screen_plan` carries `fixtures/*.json`: for a program, the window title and the screens (**states**) the examples
go through. The dry run (G3) runs the plan against it and compares the fields with each example's `output`. That shows the plan is well
formed and reads what its author says; it cannot show the real program behaves like the recording (gate G6 runs the real program when
the desktop image is built, and does not compare the output).

```json
{"program": "calculator", "title": "galculator", "start": "empty",
 "states": {
   "empty": {"controls": [{"role": "text", "name": "", "text": "0"}],
             "on": [{"action": "type", "role": "text", "name": "", "text": "12+30", "key": "enter", "to": "sum"}]},
   "sum":   {"controls": [{"role": "text", "name": "", "text": "42"}]}}}
```

`on` lists what moves to another state: a `click` on a control, or a `type` with exactly this text and key. A control that is not in
the current state, or that is there more than once, fails the step as the real driver would. A click that is not listed does nothing.
A `type` with text that is not listed also does nothing, so an example whose recording lacks it reads the old text and fails.

Proven by `tests/test_screen_plan.py`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from toolforge.adapters import screen_plan

FIXTURE_PREFIX = "fixtures/"
MAX_STATES = 40
MAX_CONTROLS = 80
MAX_TRANSITIONS = 40
MAX_CONTROL_TEXT = screen_plan.LIMITS["text_chars"]
_FILE_KEYS = {"program", "title", "start", "states"}
_CONTROL_KEYS = {"role", "name", "text"}
_ON_KEYS = {"action", "role", "name", "text", "key", "to"}


class FixtureScreen:
    """Answers `call(action, params)` from the recordings. Nothing is running until `launch`."""

    def __init__(self, recordings: Mapping[str, dict[str, Any]]) -> None:
        self.recordings = dict(recordings)
        self.running: dict[str, Any] | None = None
        self.state = ""
        self.typed: list[str] = []

    def _controls(self) -> list[dict[str, str]]:
        assert self.running is not None  # noqa: S101 (call() checks it first; a recorded screen, not a security check)
        return self.running["states"][self.state].get("controls", [])

    def _find(self, params: Mapping[str, Any]) -> tuple[dict[str, str] | None, str]:
        matches = [
            c
            for c in self._controls()
            if c["role"] == params.get("role") and c.get("name", "") == params.get("name")
        ]
        if len(matches) == 1:
            return matches[0], ""
        what = f"{params.get('role')} {params.get('name')!r}"
        return None, f"no control is a {what}" if not matches else f"more than one control is a {what}"

    def _move(self, action: str, params: Mapping[str, Any]) -> None:
        assert self.running is not None  # noqa: S101 (as above)
        for move in self.running["states"][self.state].get("on", []):
            if (
                move["action"] == action
                and move["role"] == params.get("role")
                and move.get("name", "") == params.get("name")
                and move.get("text") == params.get("text")
                and move.get("key") == params.get("key")
            ):
                self.state = move["to"]
                return

    def call(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        if action == "launch":
            recording = self.recordings.get(str(params.get("program")))
            if recording is None:
                return {"ok": False, "kind": "program", "error": "no recording of that program"}
            self.running, self.state = recording, recording["start"]
            return {"ok": True}
        if self.running is None:
            return {"ok": False, "kind": "program", "error": "no program is running"}
        if action == "close":
            self.running = None
            return {"ok": True}
        if action == "wait_window":
            if str(params.get("title")) in self.running["title"]:
                return {"ok": True}
            return {"ok": False, "error": "no window with that title"}
        if action == "tree":
            lines = [screen_plan.tree_line(0, "frame", self.running["title"], "")]
            lines += [
                screen_plan.tree_line(1, c["role"], c.get("name", ""), c.get("text", ""))
                for c in self._controls()
            ]
            return {"ok": True, "text": "\n".join(lines)[: params.get("max_chars")]}
        control, why = self._find(params)
        if control is None:
            return {"ok": False, "error": why}
        if action == "text":
            return {"ok": True, "text": control.get("text") or control.get("name", "")}
        if action == "click":
            self._move("click", params)
            return {"ok": True}
        if action == "focus":
            return {"ok": True}
        if action == "type":
            if "text" in params:
                self.typed.append(str(params["text"]))
            self._move("type", params)
            return {"ok": True}
        return {"ok": False, "error": f"unknown action {action[:20]!r}"}


def _strings(item: object, allowed: set[str]) -> bool:
    return (
        isinstance(item, dict)
        and not set(item) - allowed
        and all(isinstance(v, str) and len(v) <= MAX_CONTROL_TEXT for v in item.values())
    )


def _state_problem(state: object, states: Mapping[str, Any], where: str) -> str | None:
    if not isinstance(state, dict) or set(state) - {"controls", "on"}:
        return f"{where} is an object with controls and, optionally, on"
    controls = state.get("controls", [])
    if not isinstance(controls, list) or len(controls) > MAX_CONTROLS:
        return f"{where}: controls is a list of at most {MAX_CONTROLS}"
    if not all(_strings(c, _CONTROL_KEYS) and c.get("role") in screen_plan.ROLES for c in controls):
        return (
            f"{where}: each control has a role from the plan's roles, and optionally name and text, all text"
        )
    moves = state.get("on", [])
    if not isinstance(moves, list) or len(moves) > MAX_TRANSITIONS:
        return f"{where}: on is a list of at most {MAX_TRANSITIONS}"
    for move in moves:
        if not _strings(move, _ON_KEYS) or move.get("action") not in ("click", "type") or "role" not in move:
            return f"{where}: each entry of on has action (click or type), role, name, to and for type text or key"
        if move.get("to") not in states:
            return f"{where}: on leads to a state that is not recorded"
    return None


def _recording_problem(data: object, where: str) -> str | None:
    if not isinstance(data, dict) or set(data) != _FILE_KEYS:
        return f"{where} is an object with exactly {', '.join(sorted(_FILE_KEYS))}"
    if data["program"] not in screen_plan.PROGRAMS:
        return f"{where}: program is one of {', '.join(screen_plan.PROGRAMS)}"
    if not isinstance(data["title"], str) or not data["title"]:
        return f"{where}: title is the window's title"
    states = data["states"]
    if not isinstance(states, dict) or not 1 <= len(states) <= MAX_STATES:
        return f"{where}: states holds 1 to {MAX_STATES} screens"
    if not isinstance(data["start"], str) or data["start"] not in states:
        return f"{where}: start names one of the states"
    for name, state in states.items():
        problem = _state_problem(state, states, f"{where} state {str(name)[:30]!r}")
        if problem:
            return problem
    return None


def load_fixtures(files: Mapping[str, str]) -> tuple[FixtureScreen | None, list[str]]:
    """`(screen, problems)` from the package's `fixtures/*.json`. No fixture files gives `(None, [])`."""
    recordings: dict[str, dict[str, Any]] = {}
    problems: list[str] = []
    for path in sorted(files):
        if not (path.startswith(FIXTURE_PREFIX) and path.endswith(".json")):
            continue
        try:
            data = json.loads(files[path])
        except (ValueError, RecursionError):
            problems.append(f"{path} is not valid JSON")
            continue
        problem = _recording_problem(data, path)
        if problem:
            problems.append(problem)
        elif data["program"] in recordings:
            problems.append(f"{path}: the program {data['program']!r} is recorded more than once")
        else:
            recordings[data["program"]] = data
    return (FixtureScreen(recordings) if recordings and not problems else None), problems


__all__ = ["FixtureScreen", "load_fixtures"]
