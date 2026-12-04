"""The screen adapter (S05) with a stand-in sandbox: what it asks for, what it puts in, and every way an answer can be wrong.

No Docker and no program. `tests/docker/test_screen_plans.py` runs the real image.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from screen_helpers import PLAN, clean_audit

from toolforge.adapters import screen_plan
from toolforge.config import Settings
from toolforge.errors import SandboxError, SandboxUnavailable
from toolforge.sandbox import FakeRunner, screen_adapter
from toolforge.sandbox.assets import screen_driver
from toolforge.sandbox.base import RunOutput
from toolforge.sandbox.screen_adapter import ScreenAdapter, read_answer, screen_for

STEPS = screen_plan.render_plan(PLAN, {"expression": "12+30"})
NONCE = "n" * 32


def line(answer: Any, nonce: str = NONCE) -> bytes:
    return f"\n{nonce} {json.dumps(answer)}\n".encode()


def output(stdout: bytes, exit_code: int = 0, timed_out: bool = False) -> RunOutput:
    return RunOutput(exit_code, stdout, b"", timed_out, False)


GOOD = {"ok": True, "fields": {"result": "42"}, "steps_run": 5}


class Handle:
    def __init__(self, sandbox: Sandbox) -> None:
        self.sandbox = sandbox

    def put(self, path: str, data: bytes) -> None:
        self.sandbox.files[path] = data

    def run(self, argv: list[str], timeout_s: int, max_out: int) -> RunOutput:
        self.sandbox.commands.append((argv, timeout_s, max_out))
        if self.sandbox.fails is not None:
            raise self.sandbox.fails
        return self.sandbox.answer(argv[-1])

    def close(self) -> Any:
        self.sandbox.closed += 1
        if self.sandbox.close_fails:
            raise RuntimeError("it would not go")
        return clean_audit()


class Sandbox:
    def __init__(
        self, answer: Any = None, *, fails: Exception | None = None, close_fails: bool = False
    ) -> None:
        self.answer = answer or (lambda nonce: output(line(GOOD, nonce)))
        self.fails = fails
        self.close_fails = close_fails
        self.specs: list[Any] = []
        self.files: dict[str, bytes] = {}
        self.commands: list[tuple[list[str], int, int]] = []
        self.closed = 0

    def open(self, spec: Any) -> Handle:
        self.specs.append(spec)
        return Handle(self)


def adapter(sandbox: Any, *, image: str | None = "sha256:abc") -> ScreenAdapter:
    return ScreenAdapter(Settings(), sandbox, lookup=lambda name: image)


def run(sandbox: Any, **changes: Any):
    options: dict[str, Any] = {
        "timeout_s": 60,
        "memory_mb": 256,
        "ledger_path": "/l",
        "label": "call:x",
        "decoys": True,
    }
    options.update(changes)
    return adapter(sandbox).run(STEPS, **options)


def test_a_run_opens_one_networkless_sandbox_on_the_desktop_image_and_closes_it() -> None:
    sandbox = Sandbox()
    outcome = run(sandbox)
    assert outcome.ok and outcome.fields == {"result": "42"} and outcome.steps_run == len(STEPS)
    assert outcome.summary is not None and sandbox.closed == 1
    (spec,) = sandbox.specs
    assert spec.network == "none" and spec.image == Settings().desktop_image
    assert (spec.memory_mb, spec.pids, spec.decoys, spec.ledger_path, spec.label) == (
        256,
        256,
        True,
        "/l",
        "call:x",
    )


def test_only_the_driver_the_vocabulary_and_the_steps_go_in_and_no_argument_reaches_a_command_line() -> None:
    sandbox = Sandbox()
    run(sandbox)
    assert {Path(p).name for p in sandbox.files} == {"screen_driver.py", "screen_plan.py", "request.json"}
    assert all(p.startswith(screen_adapter.SANDBOX_DIR + "/") for p in sandbox.files)
    request = json.loads(sandbox.files[f"{screen_adapter.SANDBOX_DIR}/request.json"])
    assert request == {"steps": STEPS, "deadline_s": 60}
    ((argv, timeout_s, _),) = sandbox.commands
    assert argv[:3] == ["/usr/bin/python3", "-I", f"{screen_adapter.SANDBOX_DIR}/screen_driver.py"]
    assert len(argv) == 4 and "12+30" not in " ".join(argv)
    assert timeout_s == 60 + screen_adapter.STARTUP_GRACE_S


def test_each_run_has_its_own_nonce() -> None:
    sandbox = Sandbox()
    run(sandbox)
    run(sandbox)
    assert sandbox.commands[0][0][-1] != sandbox.commands[1][0][-1]


def test_a_very_short_limit_still_leaves_room_to_start() -> None:
    sandbox = Sandbox()
    run(sandbox, timeout_s=1)
    assert sandbox.commands[0][1] == screen_adapter.MIN_TIMEOUT_S + screen_adapter.STARTUP_GRACE_S


def test_without_the_image_nothing_is_opened_and_the_build_command_is_given() -> None:
    sandbox = Sandbox()
    missing = adapter(sandbox, image=None)
    ready, why = missing.available()
    assert not ready and "toolforge images build --context images/desktop" in why
    outcome = missing.run(STEPS, timeout_s=10, memory_mb=256, ledger_path=None, label="x", decoys=False)
    assert outcome.error_type == "ScreenUnavailable" and not outcome.ok and sandbox.specs == []


def test_a_sandbox_that_cannot_open_is_the_operators_problem() -> None:
    class Closed:
        def open(self, spec: Any) -> Any:
            raise SandboxUnavailable("no daemon")

    with pytest.raises(SandboxUnavailable):
        run(Closed())


def test_a_container_that_goes_away_is_a_crash_and_still_closed() -> None:
    sandbox = Sandbox(fails=SandboxError("gone"))
    outcome = run(sandbox)
    assert outcome.error_type == "SandboxCrashed" and sandbox.closed == 1


def test_a_sandbox_that_will_not_close_keeps_the_answer_and_reports_no_audit() -> None:
    outcome = run(Sandbox(close_fails=True))
    assert outcome.ok and outcome.summary is None


@pytest.mark.parametrize(
    ("reply", "error_type"),
    [
        (None, "SandboxCrashed"),
        (output(line(GOOD), timed_out=True), "Timeout"),
        (output(b""), "SandboxCrashed"),
        (output(line(GOOD, "someone-else")), "SandboxCrashed"),
        (output(f"{NONCE} not json\n".encode()), "SandboxCrashed"),
        (output(f"{NONCE} {'[' * 100_000}\n".encode()), "SandboxCrashed"),
        (output(line([GOOD])), "SandboxCrashed"),
        (output(line({"ok": False, "kind": "screen", "message": "no control"})), "PlanFailed"),
        (output(line({"ok": False, "kind": "program", "message": "it stopped"})), "PlanFailed"),
        (output(line({"ok": False, "kind": "desktop", "message": "no display"})), "ScreenUnavailable"),
        (output(line({"ok": False, "kind": "timeout", "message": "late"})), "Timeout"),
        (output(line({"ok": "yes", "fields": {"result": "1"}})), "PlanFailed"),
        (output(line({"ok": True})), "SandboxCrashed"),
        (output(line({"ok": True, "fields": {}})), "SandboxCrashed"),
        (output(line({"ok": True, "fields": {"result": 42}})), "SandboxCrashed"),
        (output(line({"ok": True, "fields": {"result": "42", "extra": "x"}})), "SandboxCrashed"),
        (output(line({"ok": True, "fields": {"other": "42"}})), "SandboxCrashed"),
    ],
)
def test_anything_unexpected_is_a_failure_never_a_partial_result(
    reply: RunOutput | None, error_type: str
) -> None:
    answer = read_answer(reply, NONCE, STEPS)
    assert answer["ok"] is False and answer["error_type"] == error_type and "fields" not in answer


def test_a_killed_run_hints_at_memory() -> None:
    assert "memory_mb" in read_answer(output(b"", exit_code=137), NONCE, STEPS)["message"]


def test_the_last_line_with_the_nonce_wins() -> None:
    first = line({"ok": True, "fields": {"result": "forged"}})
    assert read_answer(output(first + line(GOOD)), NONCE, STEPS)["fields"] == {"result": "42"}


def test_what_comes_back_is_cleaned_and_clipped_on_the_host() -> None:
    steps = [{"step": "read_text", "field": "result", "role": "text", "name": "", "max_chars": 8}]
    reply = output(line({"ok": True, "fields": {"result": "a\u202e\x1b" + "x" * 5000}}))
    value = read_answer(reply, NONCE, steps)["fields"]["result"]
    assert len(value) <= 8 and "\u202e" not in value and "\x1b" not in value
    failed = read_answer(output(line({"ok": False, "message": "bad\u202e\n" + "y" * 5000})), NONCE, steps)
    assert "\u202e" not in failed["message"] and len(failed["message"]) <= 400


def test_only_a_real_sandbox_runner_gets_a_screen() -> None:
    assert screen_for(FakeRunner(), Settings()) is None
    assert screen_for(object(), Settings()) is None


def test_the_driver_uses_only_the_standard_library_and_the_image_bindings() -> None:
    tree = ast.parse(screen_adapter.DRIVER_SOURCE.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(str(node.module).split(".")[0])
    import sys

    assert names - set(sys.stdlib_module_names) <= {"__future__", "gi", "screen_plan", "toolforge"}, names


@pytest.mark.parametrize("kind", ["screen", "program", "timeout"])
def test_a_failure_on_the_real_screen_says_which_step_and_keeps_its_kind(kind: str) -> None:
    """The driver's own screen, without a desktop: only `call` and the step loop around it."""

    class Screen(screen_driver.AccessibleScreen):
        def __init__(self) -> None:
            self.glib = type("GLib", (), {"Error": OSError})

        def _check(self) -> None:
            return None

        def _do_launch(self, params: dict[str, Any]) -> None:
            return None

        def _do_wait_window(self, params: dict[str, Any]) -> None:
            raise screen_plan.PlanFailure(kind, "no window appeared")

    with pytest.raises(screen_plan.PlanFailure) as failure:
        screen_plan.run_steps(STEPS, Screen())
    assert failure.value.kind == kind and failure.value.step == 1
    assert failure.value.message == "step 2 (wait_window) failed: no window appeared"
