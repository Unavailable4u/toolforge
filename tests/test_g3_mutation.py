"""Gate G3's mutation step (P29): against the real harness through the stand-in sandbox, and against a scripted one for every way it can
go wrong.

The stand-in (`local_sandbox.LocalRunner`) isolates nothing and runs only the small packages written in this file.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from local_sandbox import LocalRunner
from sandbox_scripts import envelope, mode_of, suite_report
from verify_helpers import valid_package

from toolforge.config import Settings
from toolforge.errors import ConfigError, SandboxError
from toolforge.models.package import ToolPackage
from toolforge.sandbox import FakeRunner, RunOutput
from toolforge.verify import mutate, sandboxrun
from toolforge.verify.g3_selftest import TEST_TIMEOUT_S, SelfTestGate
from toolforge.verify.pipeline import GateContext, GateResult

needs_posix = pytest.mark.skipif(os.name != "posix", reason="the harness runs in a Linux container")

SIZE_TOOL = """def run(args):
    size = len(args["text"])
    if size > 10:
        return {"size": "big"}
    return {"size": "small"}
"""
STRONG = """from tool import run


def test_at_the_limit_is_small():
    assert run({"text": "x" * 10}) == {"size": "small"}


def test_above_the_limit_is_big():
    assert run({"text": "x" * 11}) == {"size": "big"}
"""
WEAK = """from tool import run


def test_a_long_text_has_a_size():
    assert run({"text": "x" * 50})["size"]
"""
VACUOUS = "def test_true():\n    assert True\n"
SECRET_WORD = "zebra_marker"


def package(tool: str = SIZE_TOOL, tests: str = STRONG, **manifest: Any) -> ToolPackage:
    manifest.setdefault("examples", [{"input": {"text": "x"}}])
    manifest.setdefault("output_schema", None)
    return valid_package(tool=tool, tests=tests, **manifest)


@pytest.fixture
def local() -> Iterator[LocalRunner]:
    runner = LocalRunner()
    yield runner
    runner.cleanup()


def context(
    pkg: ToolPackage,
    runner: Any,
    *,
    clock: Callable[[], float] | None = None,
    deadline: float = 1e12,
    **settings: Any,
) -> GateContext:
    extra = {"clock": clock} if clock is not None else {}
    return GateContext(
        package=pkg, settings=Settings(**settings), runner=runner, label="my_tool@0.1.0", deadline=deadline,
        blob=pkg.to_tar(), **extra,
    )  # fmt: skip


def gate(pkg: ToolPackage, runner: Any, **options: Any) -> GateResult:
    return SelfTestGate().run(context(pkg, runner, **options))


def mutate_only(pkg: ToolPackage, runner: Any, cap: int = 100, **options: Any) -> mutate.MutationResult:
    ctx = context(pkg, runner, **options)
    with sandboxrun.open_sandbox(ctx, "G3", network="none") as handle:
        sandboxrun.load_package(handle, ctx.blob or b"")
        base = {"entrypoint": pkg.manifest.entrypoint, "limits": sandboxrun.limits_of(ctx)}
        return mutate.run(ctx, handle, base, cap=cap, test_timeout_s=TEST_TIMEOUT_S)


# --- Against the real harness ------------------------------------------------------------------------------------------------


@needs_posix
def test_strong_tests_kill_every_mutant(local: LocalRunner) -> None:
    result = gate(package(), local)
    assert result.status == "passed", result.hints
    score = result.metrics["mutation"]
    assert (
        score["tried"] > 4
        and score["survived"] == 0
        and score["score"] == 1.0
        and score["incomplete"] is False
    )
    assert result.metrics["mutation_survivors"] == [] and result.hints == []
    assert "mutation score 1.00" in result.summary


@needs_posix
def test_weak_tests_let_mutants_survive_and_the_gate_still_passes(local: LocalRunner) -> None:
    result = gate(package(tests=WEAK), local)
    assert result.status == "passed", result.hints
    score = result.metrics["mutation"]
    assert score["survived"] > 0 and score["killed"] > 0 and 0 < score["score"] < 1
    survivors = result.metrics["mutation_survivors"]
    assert len(survivors) == score["survived"]
    assert {"file": "tool.py", "line": 3, "kind": "comparison", "change": "`>` to `>=`"} in survivors
    assert any("tool.py line 3: `>` to `>=` was not noticed" in hint for hint in result.hints)


@needs_posix
def test_survivors_are_listed_without_any_code_text(local: LocalRunner) -> None:
    tool = (
        f"def run(args):\n    {SECRET_WORD} = len(args['text']) + 7\n    return {{'size': {SECRET_WORD}}}\n"
    )
    tests = "from tool import run\n\ndef test_it():\n    assert run({'text': ''})['size'] is not None\n"
    result = gate(package(tool, tests), local)
    assert result.metrics["mutation"]["survived"] > 0
    assert SECRET_WORD not in json.dumps([result.summary, result.hints, result.metrics, result.detail])


@needs_posix
def test_assert_true_is_stopped_by_the_stub_check_before_any_mutant(local: LocalRunner) -> None:
    result = gate(package(tests=VACUOUS), local)
    assert result.status == "failed" and "do not constrain behaviour" in result.summary
    assert "mutation" not in result.metrics and len(local.handles[0].runs) == 2  # the tests and the stub run


@needs_posix
def test_assert_true_lets_every_mutant_survive(local: LocalRunner) -> None:
    outcome = mutate_only(package(tests=VACUOUS), local)
    assert outcome.tried > 4 and outcome.killed == 0 and outcome.score == 0.0 and not outcome.incomplete


@needs_posix
def test_an_equivalent_mutant_is_reported_as_survived_not_failed(local: LocalRunner) -> None:
    tool = "def run(args):\n    n = len(args['text'])\n    return {'n': n if n > 0 else 0}\n"
    tests = (
        "from tool import run\n\ndef test_empty():\n    assert run({'text': ''}) == {'n': 0}\n\n"
        "def test_three():\n    assert run({'text': 'abc'}) == {'n': 3}\n"
    )
    result = gate(package(tool, tests), local)
    assert result.status == "passed", result.hints
    assert {"file": "tool.py", "line": 3, "kind": "comparison", "change": "`>` to `>=`"} in result.metrics[
        "mutation_survivors"
    ]


@needs_posix
def test_the_same_package_gives_the_same_result_twice(local: LocalRunner) -> None:
    pkg = package(tests=WEAK)
    first, second = gate(pkg, local, mutants_per_tool=4), gate(pkg, local, mutants_per_tool=4)
    assert first.metrics == second.metrics and first.metrics["mutation"]["tried"] == 4


@needs_posix
def test_a_mutant_that_hangs_is_killed_because_the_harness_times_its_test_out(local: LocalRunner) -> None:
    tool = (
        "def run(args):\n    i = 0\n    while i < len(args['text']):\n        i += 1\n    return {'n': i}\n"
    )
    tests = "from tool import run\n\ndef test_it():\n    assert run({'text': 'ab'}) == {'n': 2}\n"
    pkg = package(tool, tests)
    removed = next(
        m
        for m in mutate.select(pkg.files["tool.py"], pkg.code_sha, 100)
        if m.line == 4 and m.kind == "remove_statement"
    )
    assert "pass" in removed.source.split("\n")[3]
    outcome = mutate_only(pkg, local)
    assert not any(s.line == 4 and s.kind == "remove_statement" for s in outcome.survivors)
    assert outcome.killed > 0 and not outcome.incomplete, outcome.note


@needs_posix
def test_tests_that_only_pass_on_a_clean_workspace_give_no_score(local: LocalRunner) -> None:
    once = (
        "import os\nfrom tool import run\n\ndef test_once():\n"
        "    assert not os.path.exists('marker')\n    open('marker', 'w').close()\n"
        "    assert run({'text': ''}) == {'size': 'small'}\n"
    )
    result = gate(package(tests=once), local)
    assert result.status == "passed", result.hints
    assert result.metrics["mutation"] == {
        "tried": 0,
        "killed": 0,
        "survived": 0,
        "score": None,
        "incomplete": True,
    }
    assert any("second time" in warning for warning in result.detail["warnings"])


@needs_posix
def test_a_required_score_fails_weak_tests_and_names_the_lines(local: LocalRunner) -> None:
    result = gate(package(tests=WEAK), local, min_mutation_score=0.9)
    assert result.status == "failed" and "below the required 0.90" in result.summary
    assert any("tool.py line" in hint and "was not noticed by any test" in hint for hint in result.hints)
    assert result.metrics["mutation"]["score"] < 0.9


@needs_posix
def test_a_required_score_that_is_met_passes(local: LocalRunner) -> None:
    assert gate(package(), local, min_mutation_score=1.0).status == "passed"


# --- Off ---------------------------------------------------------------------------------------------------------------------


def scripted(
    mutant: Callable[[int], Any] | Any = None,
    *,
    control: Callable[[int], Any] | None = None,
    step: Callable[[], None] | None = None,
    tool: str = SIZE_TOOL,
):
    """A sandbox for the size tool: the unchanged tool passes, a changed one answers `mutant` (default: a test failed)."""
    seen = {"control": 0, "mutant": 0, "requests": []}
    failing = suite_report(passed=3, failed_count=1, failed=[{"id": "t", "error": "AssertionError"}])

    def respond(argv: list[str], put: Any) -> RunOutput:
        mode = mode_of(argv)
        if mode == "stub":
            answer: Any = {**failing, "stub": True}
        elif put.get("/workspace/pkg/tool.py", b"").decode() in ("", tool):
            seen["control"] += 1
            if step:
                step()
            answer = control(seen["control"]) if control else suite_report()
        else:
            seen["mutant"] += 1
            seen["requests"].append(json.loads(put["/workspace/.tf/in.json"]))
            if step:
                step()
            answer = mutant(seen["mutant"]) if callable(mutant) else (mutant or failing)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, RunOutput):
            return answer
        return RunOutput(0, envelope(argv[2], answer), b"", False, False)

    return FakeRunner(respond), seen


def test_the_setting_at_zero_leaves_g3_exactly_as_before() -> None:
    runner, seen = scripted()
    result = gate(package(), runner, mutants_per_tool=0)
    assert [mode_of(c.argv) for c in runner.handles[0].calls] == ["tests", "stub"]
    assert result.status == "passed" and result.hints == [] and result.detail == {}
    assert (
        result.summary
        == "4 tests passed, the examples matched, and 1 of 4 tests notice when the tool returns nothing"
    )
    assert not any(key.startswith("mutation") for key in result.metrics) and seen["mutant"] == 0


def test_one_sandbox_with_no_network_and_one_harness_run_per_mutant() -> None:
    runner, seen = scripted()
    result = gate(package(), runner, mutants_per_tool=3)
    assert result.status == "passed" and len(runner.opened) == 1 and runner.opened[0].network == "none"
    # the real run, the stub run, the unchanged tool, three mutants, the unchanged tool again
    assert [mode_of(c.argv) for c in runner.handles[0].calls] == ["tests", "stub", *["tests"] * 5]
    assert seen["control"] == 3 and seen["mutant"] == 3
    assert all(r["deadline_s"] > r["test_timeout_s"] >= mutate.MIN_TEST_TIMEOUT_S for r in seen["requests"])
    assert result.metrics["mutation"] == {
        "tried": 3,
        "killed": 3,
        "survived": 0,
        "score": 1.0,
        "incomplete": False,
    }


def test_an_exhausted_budget_gives_a_partial_result_marked_incomplete() -> None:
    now = [0.0]
    runner, seen = scripted(step=lambda: now.__setitem__(0, now[0] + 20.0))
    result = gate(package(), runner, clock=lambda: now[0])
    score = result.metrics["mutation"]
    assert result.status == "passed" and score["incomplete"] is True
    assert (
        0 < score["tried"] < len(mutate.select(SIZE_TOOL, package().code_sha, 24))
        and score["tried"] == seen["mutant"]
    )
    assert "incomplete" in result.summary and any("time budget" in w for w in result.detail["warnings"])
    assert now[0] <= mutate.BUDGET_S + 40  # the first real run and the stub run are not part of the step


def test_the_step_stays_inside_what_is_left_of_the_gate() -> None:
    runner, seen = scripted()
    result = gate(package(), runner, clock=lambda: 100.0, deadline=102.0)
    assert result.status == "passed" and seen["control"] == 1 and seen["mutant"] == 0  # the gate's own run
    assert result.metrics["mutation"] == {
        "tried": 0,
        "killed": 0,
        "survived": 0,
        "score": None,
        "incomplete": True,
    }
    assert "not measured" in result.summary


def test_a_sandbox_timeout_under_a_mutant_is_not_counted_and_stops_the_step() -> None:
    runner, seen = scripted(RunOutput(-1, b"", b"", True, False))
    result = gate(package(), runner)
    assert result.status == "passed" and seen["mutant"] == 1 and runner.handles[0].closed
    assert result.metrics["mutation"] == {
        "tried": 0,
        "killed": 0,
        "survived": 0,
        "score": None,
        "incomplete": True,
    }


def test_a_sandbox_that_breaks_under_a_mutant_keeps_the_verdicts_so_far() -> None:
    failing = suite_report(passed=3, failed_count=1, failed=[{"id": "t", "error": "AssertionError"}])
    runner, seen = scripted(lambda n: SandboxError("gone") if n == 3 else failing)
    result = gate(package(), runner)
    assert result.status == "passed" and seen["mutant"] == 3
    assert result.metrics["mutation"]["killed"] == 2 and result.metrics["mutation"]["incomplete"] is True


def test_a_run_that_gives_no_report_is_not_a_kill() -> None:
    failing = suite_report(passed=3, failed_count=1, failed=[{"id": "t", "error": "AssertionError"}])
    runner, seen = scripted(lambda n: RunOutput(137, b"", b"Killed", False, False) if n == 1 else failing)
    result = gate(package(), runner, mutants_per_tool=3)
    assert seen["mutant"] == 3
    assert result.metrics["mutation"] == {
        "tried": 2,
        "killed": 2,
        "survived": 0,
        "score": 1.0,
        "incomplete": True,
    }


def test_verdicts_are_thrown_away_when_the_unchanged_tool_stops_passing() -> None:
    broken = suite_report(passed=3, failed_count=1, failed=[{"id": "t", "error": "AssertionError"}])
    runner, _ = scripted(
        control=lambda n: broken if n == 3 else suite_report()
    )  # 1: the gate's own run, 2: before, 3: after
    result = gate(package(), runner, mutants_per_tool=3)
    assert result.status == "passed"
    assert result.metrics["mutation"] == {
        "tried": 0,
        "killed": 0,
        "survived": 0,
        "score": None,
        "incomplete": True,
    }
    assert any("can be trusted" in w for w in result.detail["warnings"])


def test_a_required_score_that_cannot_be_measured_fails_the_gate() -> None:
    runner, _ = scripted(RunOutput(-1, b"", b"", True, False))
    result = gate(package(), runner, min_mutation_score=0.5)
    assert result.status == "failed" and "could not be measured" in result.summary


def test_a_tool_with_nothing_to_change_is_not_measured_and_passes_even_with_a_minimum() -> None:
    nothing = "def run(args):\n    pass\n"
    runner, seen = scripted(tool=nothing)
    result = gate(package(nothing), runner, min_mutation_score=0.5)
    assert result.status == "passed" and seen["mutant"] == 0
    assert result.metrics["mutation"]["score"] is None and result.metrics["mutation"]["incomplete"] is False


def test_the_gate_budget_has_room_for_the_step() -> None:
    assert SelfTestGate.budget_s == 360 + mutate.BUDGET_S


# --- Settings ----------------------------------------------------------------------------------------------------------------


def test_the_settings_and_their_ranges(monkeypatch: pytest.MonkeyPatch) -> None:
    from toolforge.config import load_settings

    assert (load_settings().mutants_per_tool, load_settings().min_mutation_score) == (24, 0.0)
    monkeypatch.setenv("TOOLFORGE_MUTANTS_PER_TOOL", "100")
    monkeypatch.setenv("TOOLFORGE_MIN_MUTATION_SCORE", "0.75")
    assert (load_settings().mutants_per_tool, load_settings().min_mutation_score) == (100, 0.75)
    for name, value in (
        ("MUTANTS_PER_TOOL", "101"),
        ("MUTANTS_PER_TOOL", "-1"),
        ("MIN_MUTATION_SCORE", "1.5"),
    ):
        with pytest.raises(ConfigError):
            load_settings(**{name.lower(): value})


def test_a_minimum_with_the_step_off_is_refused() -> None:
    from toolforge.config import load_settings

    with pytest.raises(ConfigError, match="TOOLFORGE_MIN_MUTATION_SCORE"):
        load_settings(mutants_per_tool=0, min_mutation_score=0.5)
    assert load_settings(mutants_per_tool=0).min_mutation_score == 0.0
