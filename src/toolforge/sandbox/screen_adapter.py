"""Runs a screen plan in a desktop sandbox (S05).

A plan is data (`adapters/screen_plan.py`). For one run this adapter opens an ordinary sandbox through the `SandboxRunner` seam, on
the desktop image and **with no network**, so every run has the same hardening, decoys, ledger events and audit as a code tool. It
copies in the driver (`sandbox/assets/screen_driver.py`) and the plan vocabulary, runs the rendered steps, and closes the sandbox.
No MiniLocker module is imported here.

What comes back is untrusted: it was produced beside a program that handled the caller's text. Only the fields the plan's read steps
name are accepted, each must be text, and each is cleaned and clipped before it leaves this module.

If the desktop image is not built, `available()` says so and `run` never pretends a plan ran.

Proven by `tests/test_screen_adapter.py` (a stand-in sandbox: the spec, the files, every way an answer can be wrong) and
`tests/docker/test_screen_plans.py` (the real image and programs).
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from toolforge import textsafety
from toolforge.adapters import screen_plan
from toolforge.config import Settings
from toolforge.errors import SandboxError
from toolforge.sandbox.base import AuditSummary, RunOutput, SandboxRunner, SandboxSpec
from toolforge.sandbox.image_info import image_id as read_image_id

log = logging.getLogger(__name__)

SANDBOX_DIR = "/tmp/tf_screen"  # noqa: S108 (a path inside the sandbox)
DRIVER_NAME = "screen_driver.py"
DRIVER_SOURCE = Path(__file__).resolve().parent / "assets" / DRIVER_NAME
PLAN_SOURCE = Path(screen_plan.__file__)
PYTHON = "/usr/bin/python3"  # the system Python of the image: the one that has the accessibility bindings
PIDS = 256  # a display, two buses, a window manager and a program, each with threads
MIN_TIMEOUT_S = 5
STARTUP_GRACE_S = 25  # starting and stopping the desktop, on top of the plan's own time
MAX_OUTPUT_BYTES = 256 * 1024
BUILD_HINT = "toolforge images build --context images/desktop --tag {image}"


@dataclass(frozen=True)
class ScreenOutcome:
    """What one run of a screen plan produced.

    `error_type` is None on success, else one of `ScreenUnavailable` (nothing ran: the operator's problem), `PlanFailed` (the
    program, a window or a control was not as the plan expects), `Timeout` or `SandboxCrashed`. `summary` is the sandbox's audit,
    None when no sandbox was closed cleanly.
    """

    ok: bool
    fields: dict[str, str] | None = None
    error_type: str | None = None
    message: str = ""
    steps_run: int = 0
    duration_ms: int = 0
    summary: AuditSummary | None = None


class ScreenRunner(Protocol):
    """What the tool runner and gate G6 need: tests pass a scripted one, production passes `ScreenAdapter`."""

    @property
    def image(self) -> str: ...

    def available(self) -> tuple[bool, str]: ...

    def run(
        self,
        steps: Sequence[Mapping[str, Any]],
        *,
        timeout_s: int,
        memory_mb: int,
        ledger_path: str | None,
        label: str,
        decoys: bool,
    ) -> ScreenOutcome: ...


class ScreenAdapter:
    """`ScreenRunner` on a `SandboxRunner`."""

    def __init__(
        self,
        settings: Settings,
        runner: SandboxRunner,
        *,
        lookup: Callable[[str], str | None] = read_image_id,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._runner = runner
        self._lookup = lookup
        self._clock = clock

    @property
    def image(self) -> str:
        return self._settings.desktop_image

    def available(self) -> tuple[bool, str]:
        if self._lookup(self.image) is not None:
            return True, ""
        return False, (
            f"the desktop image {self.image} is not available (not built, or Docker does not answer); build it with: "
            f"{BUILD_HINT.format(image=self.image)}"
        )

    def run(
        self,
        steps: Sequence[Mapping[str, Any]],
        *,
        timeout_s: int,
        memory_mb: int,
        ledger_path: str | None,
        label: str,
        decoys: bool,
    ) -> ScreenOutcome:
        """Raises `SandboxUnavailable` when a sandbox cannot be opened."""
        ok, why = self.available()
        if not ok:
            return ScreenOutcome(False, error_type="ScreenUnavailable", message=why)
        allowed = max(MIN_TIMEOUT_S, timeout_s)
        nonce = secrets.token_hex(16)
        request = {"steps": list(steps), "deadline_s": allowed}
        spec = SandboxSpec(
            image=self.image,
            network="none",  # a screen plan declares no host and never gets a route out
            memory_mb=memory_mb,
            pids=PIDS,
            decoys=decoys,
            ledger_path=ledger_path,
            label=label,
        )
        started = self._clock()
        handle = self._runner.open(spec)
        output: RunOutput | None = None
        summary: AuditSummary | None = None
        try:
            handle.put(f"{SANDBOX_DIR}/{DRIVER_NAME}", DRIVER_SOURCE.read_bytes())
            handle.put(f"{SANDBOX_DIR}/screen_plan.py", PLAN_SOURCE.read_bytes())
            handle.put(f"{SANDBOX_DIR}/request.json", json.dumps(request).encode("utf-8"))
            try:
                output = handle.run(
                    [PYTHON, "-I", f"{SANDBOX_DIR}/{DRIVER_NAME}", nonce],
                    allowed + STARTUP_GRACE_S,
                    MAX_OUTPUT_BYTES,
                )
            except SandboxError:  # the container went away under the plan
                output = None
        finally:
            try:
                summary = handle.close()
            except (
                Exception
            ):  # the outcome stands; a container that would not go is for `toolforge doctor --clean`
                log.exception("a desktop sandbox could not be closed cleanly")
        duration_ms = max(0, round((self._clock() - started) * 1000))
        outcome = read_answer(output, nonce, steps)
        return ScreenOutcome(**outcome, duration_ms=duration_ms, summary=summary)


def _failed(error_type: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error_type": error_type, "message": textsafety.sanitize(message, max_chars=400)}


def read_answer(output: RunOutput | None, nonce: str, steps: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The driver's line as `ScreenOutcome` arguments. Anything unexpected is a failure, never a partial result."""
    if output is None:
        return _failed("SandboxCrashed", "the sandbox stopped working while the plan was running")
    if output.timed_out:
        return _failed("Timeout", "the plan did not finish in time and the sandbox was stopped")
    answer: Any = None
    for line in reversed(output.stdout.decode("utf-8", "replace").split("\n")):
        if line.startswith(nonce + " "):
            try:
                answer = json.loads(line[len(nonce) + 1 :])
            except (ValueError, RecursionError):
                answer = None
            break
    if not isinstance(answer, dict):
        guess = " (most likely it used more than limits.memory_mb)" if output.exit_code in (137, -9) else ""
        return _failed("SandboxCrashed", f"the plan ended without an answer (exit {output.exit_code}){guess}")
    if answer.get("ok") is not True:
        kind = answer.get("kind")
        error_type = {"desktop": "ScreenUnavailable", "timeout": "Timeout"}.get(str(kind), "PlanFailed")
        return _failed(error_type, str(answer.get("message") or "the plan failed"))
    got = answer.get("fields")
    limits = {
        s["field"]: s.get(
            "max_chars", screen_plan.LIMITS["tree_chars" if s["step"] == "read_tree" else "text_chars"]
        )
        for s in steps
        if s.get("step") in screen_plan.EXTRACTING
    }
    if (
        not isinstance(got, dict)
        or set(got) != set(limits)
        or not all(isinstance(v, str) for v in got.values())
    ):
        return _failed("SandboxCrashed", "the answer did not hold exactly the plan's fields as text")
    fields = {name: screen_plan.clean(got[name][:limit], limit) for name, limit in limits.items()}
    return {"ok": True, "fields": fields, "steps_run": len(steps)}


def screen_for(runner: Any, settings: Settings) -> ScreenAdapter | None:
    """The screen that goes with a sandbox runner: a real one for `MiniLockerRunner`, none otherwise (as `browser_for`)."""
    from toolforge.sandbox.minilocker_runner import MiniLockerRunner

    return ScreenAdapter(settings, runner) if isinstance(runner, MiniLockerRunner) else None


__all__ = ["ScreenAdapter", "ScreenOutcome", "ScreenRunner", "read_answer", "screen_for"]
