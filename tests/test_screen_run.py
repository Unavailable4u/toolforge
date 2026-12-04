"""Calling a screen plan (S05): the real registry, pipeline, approval and `ToolRunner`, with a scripted desktop.

No sandbox is opened and no program is started.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from screen_helpers import PLAN, ScriptedScreen, clean_audit, screen_package
from verify_helpers import MemoryLedgers

from toolforge.config import Settings
from toolforge.errors import SandboxUnavailable, ToolNotRunnable
from toolforge.registry import Registry, lifecycle
from toolforge.sandbox import FakeRunner
from toolforge.sandbox.screen_adapter import ScreenOutcome
from toolforge.server.tools import permission_view
from toolforge.services import operator_actions
from toolforge.services.forge import Forge
from toolforge.services.runner import ToolRunner

NAME = "screen_calculator"
REF = f"{NAME}@1.0.0"
ARGS = {"expression": "12+30"}


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.settings = Settings(home=tmp_path / "home")
        self.registry = Registry(self.settings.home)
        self.sandbox = FakeRunner()
        self.ledgers = MemoryLedgers()
        self.screen = ScriptedScreen()

    def submit(self, **changes: Any) -> int:
        report = Forge(self.settings, self.registry, self.sandbox).submit_package(
            screen_package(**changes), "agent"
        )
        assert report.status == lifecycle.PENDING_APPROVAL, report.text()
        return report.approval["id"]

    def runner(self, screen: Any = "scripted") -> ToolRunner:
        return ToolRunner(
            self.sandbox,
            self.registry,
            self.settings,
            self.ledgers,
            screen=self.screen if screen == "scripted" else screen,
        )

    def approve(self, approval_id: int, **options: Any):
        return operator_actions.decide(
            self.settings, self.registry, approval_id, "approve", "looks right", **options
        )

    def activate(self, **changes: Any) -> None:
        self.approve(self.submit(**changes))

    def status(self) -> str:
        record = self.registry.find_version(NAME, "1.0.0")
        assert record is not None
        return record.status

    def calls(self) -> int:
        return self.registry.stats(REF).uses

    def finished(self) -> dict[str, Any]:
        return [payload for _, _, kind, payload in self.ledgers.events if kind == "forge.call.finished"][-1]


@pytest.fixture
def rig(tmp_path: Path):
    made = Rig(tmp_path)
    yield made
    made.registry.close()


def call(rig: Rig, args: dict[str, Any] | None = None, ref: str = NAME):
    return rig.runner().run(ref, ARGS if args is None else args)


def test_an_active_plan_returns_its_fields(rig: Rig) -> None:
    rig.activate()
    result = call(rig)
    assert result.ok and result.result == {"fields": {"result": "42"}} and result.version == REF
    (run,) = rig.screen.calls
    assert run["steps"][3]["text"] == "12+30" and run["label"] == f"call:{REF}"
    assert run["timeout_s"] == 60 and run["memory_mb"] == 256 and run["decoys"] is True
    assert rig.sandbox.handles == [] and rig.calls() == 1


def test_the_ledger_says_what_ran_and_holds_no_argument_or_screen_text(rig: Rig) -> None:
    rig.activate()
    rig.ledgers.events.clear()
    rig.screen.outcomes = [
        ScreenOutcome(True, {"result": "very-private-screen"}, steps_run=5, summary=clean_audit())
    ]
    call(rig, {"expression": "123456789"})
    assert [kind for _, _, kind, _ in rig.ledgers.events] == ["forge.call.started", "forge.call.finished"]
    started = rig.ledgers.events[0][3]
    assert started["kind"] == "screen_plan" and started["steps"] == len(PLAN["steps"])
    assert started["network"] == "none" and started["secrets"] == [] and started["programs"] == ["calculator"]
    assert started["image"] == "toolforge-desktop:py312"
    finished = rig.finished()
    assert (finished["ok"], finished["steps_run"], finished["decoy_events"]) == (True, 5, 1)
    written = repr(rig.ledgers.events)
    assert "123456789" not in written and "very-private-screen" not in written


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"expression": 5},
        {"expression": "1", "extra": 1},
        {"expression": "1\n2"},
        {"expression": "1" * 41},
        {"expression": "id"},
    ],
)
def test_arguments_the_tool_does_not_take_start_nothing_and_blame_nobody(rig: Rig, args: dict) -> None:
    rig.activate()
    rig.ledgers.events.clear()
    result = call(rig, args)
    assert not result.ok and result.error.type == "InvalidArguments"
    assert rig.screen.calls == [] and rig.ledgers.events == [] and rig.calls() == 0


def test_an_argument_the_schema_allows_but_cannot_be_typed_is_refused(rig: Rig) -> None:
    rig.activate(
        input_schema={
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
            "additionalProperties": False,
        }
    )
    rig.ledgers.events.clear()
    result = call(rig, {"expression": "1\t2"})
    assert not result.ok and result.error.type == "InvalidArguments" and "control" in result.error.message
    assert rig.screen.calls == [] and rig.ledgers.events == []


def test_files_are_refused(rig: Rig) -> None:
    rig.activate()
    result = rig.runner().run(NAME, ARGS, files={"inputs/a.txt": b"x"})
    assert not result.ok and result.error.type == "InvalidFiles" and rig.screen.calls == []


def test_a_plan_waiting_for_approval_cannot_be_called(rig: Rig) -> None:
    rig.submit()
    with pytest.raises(ToolNotRunnable) as error:
        call(rig, ref=REF)
    assert error.value.code == "status_not_allowed" and rig.screen.calls == []


def test_an_active_plan_with_no_approval_on_record_is_refused(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.activate()
    monkeypatch.setattr(rig.registry, "list_approvals", lambda status=None: [])
    with pytest.raises(ToolNotRunnable) as error:
        call(rig)
    assert error.value.code == "permissions_not_approved" and rig.screen.calls == []


def test_an_approval_that_did_not_name_the_program_does_not_count(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.activate()
    (approval,) = rig.registry.list_approvals("approved")
    assert approval.requested["requested"] == {"network": [], "secrets": [], "programs": ["calculator"]}
    requested = {**approval.requested, "requested": {"network": [], "secrets": []}}
    monkeypatch.setattr(
        rig.registry,
        "list_approvals",
        lambda status=None: [dataclasses.replace(approval, requested=requested)],
    )
    with pytest.raises(ToolNotRunnable):
        call(rig)
    assert rig.screen.calls == []


@pytest.mark.parametrize("screen", [None, ScriptedScreen(ready=False)])
def test_without_a_desktop_the_call_says_so_and_records_nothing(rig: Rig, screen: Any) -> None:
    rig.activate()
    rig.ledgers.events.clear()
    with pytest.raises(SandboxUnavailable):
        rig.runner(screen).run(NAME, ARGS)
    assert rig.ledgers.events == [] and rig.calls() == 0


def test_a_code_sandbox_stand_in_never_gets_a_desktop(rig: Rig) -> None:
    rig.activate()
    with pytest.raises(SandboxUnavailable):
        ToolRunner(rig.sandbox, rig.registry, rig.settings, rig.ledgers).run(NAME, ARGS)


def test_a_desktop_that_does_not_start_is_not_held_against_the_tool(rig: Rig) -> None:
    rig.activate()
    rig.screen.outcomes = [
        ScreenOutcome(False, error_type="ScreenUnavailable", message="no display", summary=clean_audit())
    ]
    with pytest.raises(SandboxUnavailable):
        call(rig)
    assert rig.calls() == 0 and rig.status() == lifecycle.ACTIVE
    assert rig.finished()["error_type"] == "ScreenUnavailable"


@pytest.mark.parametrize(
    ("reported", "error_type", "needle"),
    [
        ("PlanFailed", "Crash", "window or control"),
        ("Timeout", "Timeout", "timeout_s"),
        ("SandboxCrashed", "SandboxCrashed", "memory_mb"),
    ],
)
def test_a_failed_run_is_a_failed_call_that_counts(
    rig: Rig, reported: str, error_type: str, needle: str
) -> None:
    rig.activate()
    rig.screen.outcomes = [
        ScreenOutcome(
            False, error_type=reported, message="step 2 failed\u202e", duration_ms=3, summary=clean_audit()
        )
    ]
    result = call(rig)
    assert not result.ok and result.result is None and result.error.type == error_type
    assert needle in result.error.hint and "\u202e" not in result.error.message
    assert result.sandbox_timed_out is (reported == "Timeout")
    assert rig.calls() == 1 and rig.finished()["error_type"] == error_type


def test_too_much_output_is_refused(rig: Rig) -> None:
    rig.activate(limits={"memory_mb": 256, "output_kb": 1, "timeout_s": 60})
    rig.screen.outcomes = [ScreenOutcome(True, {"result": "x" * 3000}, steps_run=5, summary=clean_audit())]
    result = call(rig)
    assert not result.ok and result.error.type == "OutputTooLarge" and result.result is None


@pytest.mark.parametrize("ran", [True, False])
@pytest.mark.parametrize("reported", [None, "ScreenUnavailable"])
def test_a_touched_decoy_discards_the_answer_and_quarantines_the_version(
    rig: Rig, ran: bool, reported: str | None
) -> None:
    rig.activate()
    events = [
        {"type": "canary.seeded", "payload": {"items": ["aws"]}},
        {"type": "canary.read", "payload": {"item": "aws"}},
    ]
    rig.screen.outcomes = [
        ScreenOutcome(
            ran and reported is None,
            {"result": "42"} if ran and reported is None else None,
            error_type=reported,
            summary=clean_audit(decoy_events=events),
        )
    ]
    result = call(rig)
    assert not result.ok and result.result is None
    assert rig.status() == lifecycle.QUARANTINED and rig.finished()["quarantined"]
    with pytest.raises(ToolNotRunnable):
        call(rig, ref=REF)


def test_a_plan_is_never_run_from_a_folder(rig: Rig) -> None:
    with pytest.raises(ToolNotRunnable) as error:
        rig.runner().run_unverified(screen_package(), ARGS)
    assert error.value.code == "unverified_no_permissions" and rig.screen.calls == []


def test_a_frozen_plan_that_no_longer_fits_the_rules_does_not_run(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.activate()
    monkeypatch.setattr("toolforge.adapters.screen_plan.PROGRAMS", {})
    with pytest.raises(ToolNotRunnable):
        call(rig)
    assert rig.screen.calls == []


# --- Approval and the live example --------------------------------------------------------------------------------------------

LIVE = [
    {"input": ARGS, "output": {"fields": {"result": "42"}}},
    {"input": {"expression": "(2+3)*4"}, "output": {"fields": {"result": "20"}}, "live": True},
]


def test_a_live_example_runs_once_before_the_plan_becomes_active(rig: Rig) -> None:
    approval = rig.submit(examples=LIVE)
    decided = rig.approve(approval, tool_runner_factory=rig.runner)
    assert decided.to_status == lifecycle.ACTIVE
    assert [run["steps"][3]["text"] for run in rig.screen.calls] == ["(2+3)*4"]
    assert rig.calls() == 0


def test_a_failing_live_example_rejects_the_plan(rig: Rig) -> None:
    approval = rig.submit(examples=LIVE)
    rig.screen.outcomes = [
        ScreenOutcome(False, error_type="PlanFailed", message="no window", summary=clean_audit())
    ]
    decided = rig.approve(approval, tool_runner_factory=rig.runner)
    assert decided.outcome == "rejected_by_smoke" and decided.to_status == lifecycle.REJECTED


# --- What an agent and an operator see ----------------------------------------------------------------------------------------


def test_the_permission_view_names_the_program(rig: Rig) -> None:
    rig.activate()
    record = rig.registry.find_version(NAME, "1.0.0")
    view = permission_view(record)
    assert view["programs"] == ["calculator"] and view["network"] == [] and view["secrets"] == []
    json.dumps(view)


def test_a_plan_needs_approval_even_though_it_asks_for_no_network(rig: Rig) -> None:
    rig.submit()
    assert rig.status() == lifecycle.PENDING_APPROVAL
