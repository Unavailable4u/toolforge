"""The gates for a screen plan (S05): G3 against recorded screens, G4's renderings, G6 with a scripted desktop, and the pipeline.

No sandbox and no program.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from screen_helpers import FIXTURE, MANIFEST, PLAN, ScriptedScreen, clean_audit, screen_package
from verify_helpers import MemoryLedgers

from toolforge.adapters import screen_plan
from toolforge.config import Settings
from toolforge.registry import Registry, lifecycle
from toolforge.sandbox import FakeRunner
from toolforge.sandbox.screen_adapter import ScreenOutcome
from toolforge.services import approvals
from toolforge.verify import plan_gates
from toolforge.verify.g3_selftest import SelfTestGate
from toolforge.verify.g4_fuzz import FuzzGate
from toolforge.verify.g6_containment import ContainmentGate
from toolforge.verify.pipeline import GateContext, Pipeline

OUTPUT = {"fields": {"result": "42"}}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(home=tmp_path / "home")


def context(settings: Settings, screen: Any = None, **changes: Any) -> GateContext:
    return GateContext(
        package=screen_package(**changes), settings=settings, screen=screen, label="screen_calculator@1.0.0"
    )


def example(output: Any = OUTPUT, expression: str = "12+30", **more: Any) -> dict[str, Any]:
    return {"input": {"expression": expression}, **({"output": output} if output is not None else {}), **more}


# --- G3 ----------------------------------------------------------------------------------------------------------------------


def test_g3_runs_the_plan_against_the_recorded_screens(settings: Settings) -> None:
    result = plan_gates.dry_run(context(settings))
    assert result.status == "passed" and "no program was started" in result.summary, result.summary
    assert result.metrics == {"examples_checked": 2, "examples_live_skipped": 0}


def test_g3_counts_what_it_could_not_run(settings: Settings) -> None:
    ctx = context(settings, examples=[example(), example(live=True)])
    ctx.regression_cases = ({"expression": "1"},)
    result = plan_gates.dry_run(ctx)
    assert result.status == "passed"
    assert result.metrics["examples_live_skipped"] == 1 and result.metrics["regression_cases_not_run"] == 1


def without(state: str) -> dict[str, Any]:
    fixture = copy.deepcopy(FIXTURE)
    fixture["states"][state]["controls"] = [
        c for c in fixture["states"][state]["controls"] if c["role"] != "text"
    ]
    return fixture


@pytest.mark.parametrize(
    ("changes", "needle"),
    [
        ({"examples": [example(None)]}, "has no test"),
        ({"examples": [example(live=True)]}, "has no test"),
        ({"examples": [example({"fields": {"result": "43"}})]}, "read something other"),
        (
            {
                "examples": [example({"fields": {"result": "0"}}, "9+9")],
                "fixture": {
                    **FIXTURE,
                    "states": {
                        "empty": {
                            "controls": [
                                {"role": "toggle button", "name": "AC"},
                                {"role": "text", "name": "", "text": ""},
                            ]
                        }
                    },
                },
            },
            "read something other",
        ),
        ({"fixture": without("empty")}, "failed in the dry run"),
        ({"fixture": {**FIXTURE, "start": "nowhere"}}, "not usable"),
        ({"files": {"fixtures/calculator.json": "{"}}, "not usable"),
    ],
)
def test_g3_fails_a_plan_whose_examples_prove_nothing(settings: Settings, changes: dict, needle: str) -> None:
    result = plan_gates.dry_run(context(settings, **changes))
    assert result.status == "failed" and needle in result.summary, result.summary


def test_g3_fails_examples_that_only_expect_nothing(settings: Settings) -> None:
    empty = {
        "program": "calculator",
        "title": "galculator",
        "start": "one",
        "states": {
            "one": {
                "controls": [
                    {"role": "toggle button", "name": "AC"},
                    {"role": "text", "name": "", "text": ""},
                ]
            }
        },
    }
    ctx = context(settings, fixture=empty, examples=[example({"fields": {"result": ""}})])
    result = plan_gates.dry_run(ctx)
    assert result.status == "failed" and "only empty fields" in result.summary, result.summary


def test_a_screen_never_carries_over_between_examples(settings: Settings) -> None:
    both = [example(), example({"fields": {"result": "20"}}, "(2+3)*4")]
    assert plan_gates.dry_run(context(settings, examples=both)).status == "passed"


# --- G4 ----------------------------------------------------------------------------------------------------------------------


def loose(**changes: Any) -> dict[str, Any]:
    return {
        "input_schema": {
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
            "additionalProperties": False,
        },
        **changes,
    }


def test_g4_tries_every_hostile_value_in_the_typed_argument(settings: Settings) -> None:
    result = plan_gates.limits(context(settings, **loose()))
    assert result.status == "passed", result.summary
    assert result.metrics["hostile_rendered"] + result.metrics["refused"] >= len(
        plan_gates.SCREEN_HOSTILE_VALUES
    )
    assert result.metrics["refused"] >= 6 and result.metrics["steps"] == len(PLAN["steps"])


def test_g4_fails_if_an_argument_could_change_the_steps(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        screen_plan,
        "render_plan",
        lambda plan, args: [*plan["steps"], {"step": "launch", "program": str(args.get("expression"))}],
    )
    result = plan_gates.limits(context(settings))
    assert result.status == "failed" and "changed the plan's steps" in result.summary


def test_g4_fails_if_an_argument_could_press_a_key(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def careless(plan: Any, args: Any) -> list[dict[str, Any]]:
        return [{**s, "text": str(args["expression"])} if "text" in s else dict(s) for s in plan["steps"]]

    monkeypatch.setattr(screen_plan, "render_plan", careless)
    result = plan_gates.limits(context(settings, **loose()))
    assert result.status == "failed" and "control character or too much text" in result.summary


def test_g4_fails_a_plan_that_can_never_run(settings: Settings) -> None:
    ctx = context(
        settings,
        input_schema={
            "type": "object",
            "properties": {"expression": {"type": "array"}},
            "required": ["expression"],
        },
        examples=[{"input": {"expression": []}, "output": OUTPUT}],
    )
    result = plan_gates.limits(ctx)
    assert result.status == "failed", result.summary


def test_g4_refuses_an_invalid_plan(settings: Settings) -> None:
    plan = {"steps": [{"step": "launch", "program": "terminal"}]}
    assert plan_gates.limits(context(settings, plan=plan)).status == "failed"


def test_the_code_gates_hand_a_plan_to_the_plan_rules_without_a_sandbox(settings: Settings) -> None:
    ctx = context(settings)
    assert ctx.runner is None
    assert SelfTestGate().run(ctx).status == "passed"
    assert FuzzGate().run(ctx).status == "passed"
    assert ContainmentGate().run(ctx).status == "skipped"


# --- G6 ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("screen", [None, ScriptedScreen(ready=False)])
def test_g6_without_a_desktop_is_skipped_never_passed(settings: Settings, screen: Any) -> None:
    result = plan_gates.audit(context(settings, screen))
    assert result.status == "skipped" and result.metrics == {"plan_runs": 0}


def test_g6_runs_the_examples_with_decoys_and_watches_the_sandbox(settings: Settings) -> None:
    screen = ScriptedScreen()
    result = plan_gates.audit(context(settings, screen))
    assert result.status == "passed", result.summary
    assert "not compared with the example" in result.summary
    assert result.metrics["plan_runs"] == 2 and result.metrics["hardening_confirmed"] is True
    assert [run["steps"][3]["text"] for run in screen.calls] == ["12+30", "(2+3)*4"]
    assert all(run["decoys"] is True and run["timeout_s"] <= plan_gates.SCREEN_RUN_S for run in screen.calls)
    assert all(run["label"] == "verify:screen_calculator@1.0.0:G6" for run in screen.calls)


def test_g6_never_runs_a_live_example(settings: Settings) -> None:
    screen = ScriptedScreen()
    result = plan_gates.audit(context(settings, screen, examples=[example(live=True)]))
    assert result.status == "skipped" and screen.calls == []


def ran(**audit: Any) -> ScreenOutcome:
    return ScreenOutcome(True, {"result": "42"}, steps_run=5, summary=clean_audit(**audit))


@pytest.mark.parametrize(
    ("audit", "needle"),
    [
        ({"decoy_events": [{"type": "canary.read", "payload": {"item": "aws"}}]}, "decoy"),
        ({"egress_attempts": [{"host": "evil.invalid", "decision": "blocked"}]}, "network"),
        ({"hardening": {"user": "0"}}, "not locked down"),
    ],
)
def test_g6_fails_what_the_audit_shows(settings: Settings, audit: dict, needle: str) -> None:
    if "hardening" in audit:
        audit = {"hardening": {**clean_audit().hardening, **audit["hardening"]}}
    result = plan_gates.audit(context(settings, ScriptedScreen(ran(**audit))))
    assert result.status == "failed" and needle in result.summary, result.summary


def test_g6_fails_a_plan_that_does_not_run_on_the_real_program(settings: Settings) -> None:
    screen = ScriptedScreen(
        ScreenOutcome(
            False, error_type="PlanFailed", message="no control is a text ''", summary=clean_audit()
        )
    )
    result = plan_gates.audit(context(settings, screen))
    assert result.status == "failed" and "did not run on the real program" in result.summary
    assert len(screen.calls) == 1, "one failure is enough"


def test_g6_skips_when_nothing_could_be_watched_or_started(settings: Settings) -> None:
    unwatched = ScriptedScreen(ScreenOutcome(True, {"result": "42"}, steps_run=5, summary=None))
    result = plan_gates.audit(context(settings, unwatched))
    assert result.status == "skipped" and "no audit" in result.summary
    broken = ScriptedScreen(
        ScreenOutcome(False, error_type="ScreenUnavailable", message="no display", summary=clean_audit())
    )
    result = plan_gates.audit(context(settings, broken))
    assert result.status == "skipped" and "could not be run" in result.summary


def test_a_decoy_read_is_a_failure_even_when_the_desktop_did_not_start(settings: Settings) -> None:
    events = [{"type": "canary.read", "payload": {"item": "aws"}}]
    screen = ScriptedScreen(
        ScreenOutcome(
            False, error_type="ScreenUnavailable", message="x", summary=clean_audit(decoy_events=events)
        )
    )
    assert plan_gates.audit(context(settings, screen)).status == "failed"


# --- The whole pipeline ------------------------------------------------------------------------------------------------------


def verify(settings: Settings, registry: Registry, screen: Any, **changes: Any):
    sandbox = FakeRunner()
    pipeline = Pipeline(settings, sandbox, registry, ledger_factory=MemoryLedgers(), screen=screen)
    report = pipeline.run(screen_package(**changes), "test")
    assert sandbox.handles == [], "a plan opens no code sandbox"
    return report


def statuses(report: Any) -> dict[str, str]:
    return {g.id: g.status for g in report.gates}


def test_a_good_plan_ends_waiting_for_approval(settings: Settings) -> None:
    with Registry(settings.home) as registry:
        report = verify(settings, registry, ScriptedScreen())
        got = statuses(report)
        assert [got[g] for g in ("G1", "G2", "G3", "G4", "G5", "G6")] == [
            "passed",
            "passed",
            "passed",
            "passed",
            "skipped",
            "passed",
        ]
        assert report.status == lifecycle.PENDING_APPROVAL, report.text()
        assert "screen plan" in next(g for g in report.gates if g.id == "G5").summary


def test_a_plan_that_breaks_a_rule_stops_at_g1(settings: Settings) -> None:
    plan = copy.deepcopy(PLAN)
    plan["steps"][3]["text"] = "xterm"
    with Registry(settings.home) as registry:
        report = verify(settings, registry, ScriptedScreen(), plan=plan)
        assert statuses(report)["G1"] == "failed" and report.status == lifecycle.REJECTED


def test_a_plan_the_real_program_refuses_is_rejected(settings: Settings) -> None:
    screen = ScriptedScreen(
        ScreenOutcome(False, error_type="PlanFailed", message="no window", summary=clean_audit())
    )
    with Registry(settings.home) as registry:
        report = verify(settings, registry, screen)
        assert statuses(report)["G6"] == "failed" and report.status == lifecycle.REJECTED


def test_the_approval_request_shows_the_program_and_every_step(settings: Settings) -> None:
    with Registry(settings.home) as registry:
        report = verify(settings, registry, None)
        assert report.status == lifecycle.PENDING_APPROVAL, report.text()
        approval = registry.get_approval(report.approval["id"])
        doc = approval.requested
        assert doc["requested"] == {"network": [], "secrets": [], "programs": ["calculator"]}
        assert doc["skipped_gates"] == ["G5", "G6"]
        assert [line.split()[1] for line in doc["plan"]] == [s["step"] for s in PLAN["steps"]]
        assert "{{expression}}" in doc["plan"][3]
        assert set(approvals.SCREEN_LIMITS) <= set(doc["limits"])
        assert not set(approvals.EGRESS_LIMITS) & set(doc["limits"])
        text = approvals.render_text(approval)
        assert "screen plan steps:" in text and "requested programs:" in text and doc["plan"][3] in text
        assert "browser plan steps:" not in text
        json.dumps(doc)


def test_a_code_tool_asks_for_no_programs() -> None:
    """The manifest field is left out when empty, so the sha of every package that existed before S05 is unchanged."""
    from toolforge.models.package import ToolPackage

    root = Path(__file__).resolve().parent.parent / "examples" / "toolpacks"
    checked = 0
    for pack in sorted(p for p in root.iterdir() if (p / "manifest.json").is_file()):
        package = ToolPackage.from_dir(pack)
        dumped = package.manifest.model_dump(mode="json")
        assert ("programs" in dumped["permissions"]) is (dumped["kind"] == "screen_plan"), pack.name
        checked += 1
    assert checked > 5 and MANIFEST["kind"] == "screen_plan"
