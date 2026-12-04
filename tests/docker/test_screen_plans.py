"""Screen plans against real containers: the desktop image on MiniLocker's sandbox (S05).

Needs a Docker daemon and the desktop image (docs/screen-plans.md). Skipped, with the reason, when either is missing.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from toolforge.adapters import screen_plan
from toolforge.config import Settings
from toolforge.ledger import ToolforgeLedger
from toolforge.models.package import ToolPackage
from toolforge.sandbox.base import SandboxSpec
from toolforge.sandbox.minilocker_runner import MiniLockerRunner
from toolforge.sandbox.screen_adapter import ScreenAdapter, screen_for
from toolforge.verify.g6_containment import check_hardening

pytestmark = [pytest.mark.docker, pytest.mark.usefixtures("minilocker")]

PACK = Path(__file__).resolve().parent.parent.parent / "examples" / "toolpacks" / "screen_calculator"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(home=tmp_path / "home")


@pytest.fixture
def sandbox(settings: Settings) -> Iterator[MiniLockerRunner]:
    runner = MiniLockerRunner(settings=settings)
    yield runner
    runner.shutdown()


@pytest.fixture
def desktop(settings: Settings, sandbox: MiniLockerRunner) -> ScreenAdapter:
    adapter = screen_for(sandbox, settings)
    assert adapter is not None
    ready, why = adapter.available()
    if not ready:
        pytest.skip(why)
    return adapter


def run(desktop: ScreenAdapter, tmp_path: Path, steps: list[dict[str, Any]], label: str = "test"):
    ledger = str(tmp_path / f"{label}.jsonl")
    return desktop.run(steps, timeout_s=60, memory_mb=256, ledger_path=ledger, label=label, decoys=True)


def calculator(expression: str) -> list[dict[str, Any]]:
    plan, issues = screen_plan.parse_plan((PACK / "plan.json").read_text(encoding="utf-8"))
    assert plan is not None and not issues
    return screen_plan.render_plan(plan, {"expression": expression})


@pytest.mark.parametrize("example", ToolPackage.from_dir(PACK).manifest.examples, ids=["sum", "brackets"])
def test_the_reference_plan_reads_the_real_calculator(
    desktop: ScreenAdapter, tmp_path: Path, example: Any
) -> None:
    outcome = run(desktop, tmp_path, calculator(example.input["expression"]))
    assert outcome.ok, f"{outcome.error_type}: {outcome.message}"
    assert {"fields": outcome.fields} == example.output


def test_a_run_is_hardened_has_no_network_and_leaves_nothing(desktop: ScreenAdapter, tmp_path: Path) -> None:
    outcome = run(desktop, tmp_path, calculator("2*21"))
    assert outcome.ok, f"{outcome.error_type}: {outcome.message}"
    summary = outcome.summary
    assert summary is not None and summary.destroyed
    assert check_hardening(summary.hardening) == ([], [])
    assert summary.hardening["network_mode"] == "none" and not summary.egress_attempts
    types = [event["type"] for event in ToolforgeLedger(str(tmp_path / "test.jsonl"), "read").events]
    assert "canary.seeded" in types and types[-1] == "sandbox.destroyed"
    assert not [t for t in types if t.startswith("canary.") and t != "canary.seeded"]


def test_text_that_looks_like_a_command_is_only_typed(desktop: ScreenAdapter, tmp_path: Path) -> None:
    """The editor holds exactly what was typed, including shell syntax and characters outside the keyboard."""
    text = '$(id); `id` | sh && echo "héllo ঢাকা 😀"'
    steps = [
        {"step": "launch", "program": "editor"},
        {"step": "wait_window", "title": "Mousepad"},
        {"step": "type", "role": "text", "name": "", "text": text},
        {"step": "read_text", "field": "typed", "role": "text", "name": ""},
        {"step": "read_tree", "field": "tree"},
        {"step": "close"},
    ]
    outcome = run(desktop, tmp_path, steps)
    assert outcome.ok, f"{outcome.error_type}: {outcome.message}"
    assert outcome.fields["typed"] == text and "Mousepad" in outcome.fields["tree"]


def test_a_control_that_is_not_there_fails_by_step(desktop: ScreenAdapter, tmp_path: Path) -> None:
    steps = [*calculator("1+1")[:2], {"step": "click", "role": "push button", "name": "no such control"}]
    outcome = run(desktop, tmp_path, steps)
    assert not outcome.ok and outcome.error_type == "PlanFailed", outcome
    assert "step 3" in outcome.message


def test_the_image_holds_no_terminal_and_the_listed_programs(
    desktop: ScreenAdapter, sandbox: MiniLockerRunner, settings: Settings
) -> None:
    """The plan language cannot start anything else; this checks that there is also no terminal for a menu to open."""
    programs = [program.command[0] for program in screen_plan.PROGRAMS.values()]
    terminals = ["xterm", "x-terminal-emulator", "gnome-terminal", "xfce4-terminal", "lxterminal", "uxterm"]
    script = (
        "import os, shutil\n"
        f"print([p for p in {programs!r} if not os.access(p, os.X_OK)])\n"
        f"print([t for t in {terminals!r} if shutil.which(t)])\n"
    )
    spec = SandboxSpec(image=settings.desktop_image, network="none", label="test")
    handle = sandbox.open(spec)
    try:
        result = handle.run(["/usr/bin/python3", "-I", "-c", script], 30, 4096)
    finally:
        handle.close()
    assert result.exit_code == 0, result.stderr
    assert result.stdout.decode().split("\n")[:2] == ["[]", "[]"]
