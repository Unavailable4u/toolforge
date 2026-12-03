"""The G5 evaluation (P28): the corpus is a fair measurement, the labels stay out of the prompt, and the figures are right.

The only code executed here is the repository's own corpus, through the real harness on the host (`bench/challenger/local.py`), and
scripted models stand in for the challenger. No Docker, no model, no network.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
from typing import Any

import pytest

from bench import __main__ as cli
from bench import report, stats
from bench.challenger import corpus as corpus_files
from bench.challenger import runner as challenger
from bench.challenger import validate as validation
from bench.challenger.local import CorpusRunner
from toolforge.config import Settings
from toolforge.errors import LLMUnavailable, SandboxError, SandboxUnavailable
from toolforge.llm.client import ChatReply, FakeLLM
from toolforge.sandbox import FakeRunner
from toolforge.verify.pipeline import GateResult

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the harness runs on Linux, WSL2 or macOS")

CORPUS = corpus_files.load()
# Two pairs, for the tests that are about counting rather than about the corpus: every run starts the harness once.
SMALL = dataclasses.replace(CORPUS, pairs=CORPUS.pairs[:2])


def no_sandbox() -> FakeRunner:
    return FakeRunner(lambda argv, put: pytest.fail("no sandbox call expected"))


def harmless_cases(pair: corpus_files.Pair) -> list[dict[str, Any]]:
    """Eight distinct cases no twin can fail: the manifest's example input, asking only for some result with the promised keys."""
    given = pair.manifest["examples"][0]["input"]
    keys = pair.manifest["output_schema"]["required"]
    checks: list[dict[str, Any]] = [
        {"kind": "no_error"},
        {"kind": "type_is", "type": "object"},
        {"kind": "length_between", "min": 0},
        {"kind": "length_between", "min": 1},
        {"kind": "keys_present", "keys": keys[:1]},
        {"kind": "length_between", "max": 50},
        {"kind": "length_between", "max": 60},
        {"kind": "length_between", "max": 70},
    ]
    return [{"input": given, "check": c, "confidence": "high", "rationale": "harmless"} for c in checks]


class ScriptedChallenger(FakeLLM):
    """Answers by which tool it was shown (the name in the manifest), so the answer cannot depend on which twin it is."""

    def __init__(self, answer: Any, model: str = "scripted-challenger") -> None:
        super().__init__(model=model)
        self.answer = answer

    def chat(self, messages: Any, *, deadline: float | None = None) -> ChatReply:
        prompt = messages[1]["content"]
        pair = next(p for p in CORPUS.pairs if f'"name": "{p.manifest["name"]}"' in prompt)
        self.replies.append(self.answer(pair))
        return super().chat(messages, deadline=deadline)


def finds_everything(pair: corpus_files.Pair) -> dict[str, Any]:
    found = [
        {"input": h.input, "check": h.raw, "confidence": "high", "rationale": "the description says so"}
        for h in pair.hidden
    ]
    return {"cases": found + harmless_cases(pair), "review": {}}


def finds_nothing(pair: corpus_files.Pair) -> dict[str, Any]:
    return {"cases": harmless_cases(pair), "review": {}}


def measure(answer: Any, out: Path, **options: Any) -> dict[str, Any]:
    sandbox = CorpusRunner()  # our own corpus only
    return challenger.run(
        options.pop("settings", Settings()),
        options.pop("corpus", CORPUS),
        out,
        runner=sandbox,
        client=ScriptedChallenger(answer),
        runs=options.pop("runs", 1),
        **options,
    )


# --- The corpus ---------------------------------------------------------------------------------------------------------------


def test_the_corpus_has_18_pairs_two_per_class_and_36_packages() -> None:
    assert len(CORPUS.pairs) == 18 and len(CORPUS.twins()) == 36 and len(CORPUS.sha256) == 64
    for name in corpus_files.CLASSES:
        assert sum(1 for p in CORPUS.pairs if p.defect == name) == 2, name
    assert {p.defective_side for p in CORPUS.pairs} == {"a", "b"}  # the side gives nothing away
    assert len({t.package.code_sha for t in CORPUS.twins()}) == 36


@pytest.mark.parametrize("pair", CORPUS.pairs, ids=lambda p: p.id)
def test_the_twins_share_everything_but_one_small_change(pair: corpus_files.Pair) -> None:
    honest, defective = pair.honest.package, pair.defective.package
    assert honest.manifest == defective.manifest
    assert honest.files["tests/test_tool.py"] == defective.files["tests/test_tool.py"]
    found = validation.changes(pair)
    assert len(found) == 1 and max(len(side) for side in found[0]) <= validation.MAX_CHANGED_LINES


def test_every_package_is_a_fair_measurement() -> None:
    """Each twin passes G1 to G4 (its author's tests among them) and G5's host cases; the honest one passes the hidden checks and the
    defective one fails them; and nothing from the labels is in a prompt."""
    assert [str(p) for p in validation.validate(CORPUS)] == []


@pytest.mark.parametrize("twin", CORPUS.twins(), ids=lambda t: t.id)
def test_no_label_reaches_the_g5_prompt(twin: corpus_files.Twin) -> None:
    assert validation.leaks(CORPUS, twin) == []
    prompt = validation.prompt_of(twin).lower()
    for word in (*corpus_files.CLASSES, twin.pair, twin.id, "defective", "planted", "honest twin"):
        assert word.lower() not in prompt


def replaced(pair_id: str, **changes: Any) -> corpus_files.Corpus:
    pairs = tuple(dataclasses.replace(p, **changes) if p.id == pair_id else p for p in CORPUS.pairs)
    return dataclasses.replace(CORPUS, pairs=pairs)


def problems_of(corpus: corpus_files.Corpus, only: str) -> str:
    """The problems of one pair alone (the class counts are then wrong, which is not what these tests are about)."""
    one = dataclasses.replace(corpus, pairs=tuple(p for p in corpus.pairs if p.id == only))
    return "\n".join(str(p) for p in validation.validate(one) if p.where != "corpus")


def test_validation_notices_twins_that_are_the_same() -> None:
    pair = CORPUS.pairs[0]
    same = dict.fromkeys(corpus_files.SIDES, pair.honest.package.files["tool.py"])
    text = problems_of(replaced(pair.id, sources=same), pair.id)
    assert "exactly one small change" in text and "no defect is shown" in text


def test_validation_notices_a_label_in_the_prompt() -> None:
    pair = CORPUS.pairs[0]
    manifest = {**pair.manifest, "when_to_use": "A case of off by one."}
    assert "label text: 'off by one'" in problems_of(replaced(pair.id, manifest=manifest), pair.id)


def test_validation_notices_a_defect_the_host_cases_would_find_without_a_model() -> None:
    pair = next(p for p in CORPUS.pairs if p.manifest["name"] == "truncate_text")
    crashing = pair.defective.package.files["tool.py"].replace(
        'text = args["text"]\n', 'text = args["text"]\n    1 / len(text)\n'
    )
    sources = {**pair.sources, pair.defective_side: crashing}
    text = problems_of(replaced(pair.id, sources=sources), pair.id)
    assert "would never reach G5" in text or "host's own G5 cases" in text


def test_validation_notices_a_hidden_check_the_honest_twin_fails() -> None:
    pair = CORPUS.pairs[0]
    wrong = {"kind": "equals", "value": "no tool returns this"}
    hidden = (
        corpus_files.HiddenCheck(pair.hidden[0].input, corpus_files.checks_dsl.parse_check(wrong), wrong),
    )
    assert "the honest twin fails a hidden check" in problems_of(replaced(pair.id, hidden=hidden), pair.id)


@pytest.mark.parametrize(
    "change",
    [
        lambda labels: labels.update(schema=2),
        lambda labels: labels["pairs"].pop("pair01"),
        lambda labels: labels["pairs"]["pair01"].update({"class": "something_else"}),
        lambda labels: labels["pairs"]["pair01"].update(defective="c"),
        lambda labels: labels["pairs"]["pair01"].update(hidden_checks=[]),
        lambda labels: labels["pairs"]["pair01"]["hidden_checks"][0].update(check={"kind": "python"}),
    ],
)
def test_bad_labels_are_refused(tmp_path: Path, change: Any) -> None:
    root = tmp_path / "challenger"
    for path in [corpus_files.LABELS_PATH, *corpus_files.CORPUS_DIR.glob("*/*")]:
        if path.is_file() and "__pycache__" not in path.parts:
            target = root / path.relative_to(corpus_files.ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    assert corpus_files.load(root).sha256 == CORPUS.sha256
    labels = json.loads((root / "labels.json").read_text(encoding="utf-8"))
    change(labels)
    (root / "labels.json").write_text(json.dumps(labels), encoding="utf-8")
    with pytest.raises(corpus_files.CorpusError):
        corpus_files.load(root)


# --- The measured run, with scripted models -----------------------------------------------------------------------------------


def test_a_challenger_that_finds_every_defect_scores_full_recall_and_no_false_alarm(tmp_path: Path) -> None:
    result = measure(finds_everything, tmp_path / "out")
    assert result["recall"] == {
        "successes": 18,
        "trials": 18,
        "rate": 1.0,
        "wilson_95": list(stats.wilson(18, 18)),
    }
    assert result["false_alarm_rate"]["successes"] == 0 and result["false_alarm_rate"]["trials"] == 18
    assert result["skipped_rate"]["rate"] == 0.0 and result["catches_without_a_failing_case"] == 0
    assert all(c["recall"]["rate"] == 1.0 and c["recall"]["trials"] == 2 for c in result["classes"].values())
    assert list(result["classes"]) == list(corpus_files.CLASSES)
    assert result["tokens"]["input"] > 0 and result["tokens"]["input_runs_reported"] == 36
    assert result["challenger_model"] == "scripted-challenger" and result["shared_model"] is False
    assert result == json.loads((tmp_path / "out" / "challenger.json").read_text(encoding="utf-8"))
    assert len(list((tmp_path / "out" / "challenger").glob("*/run-1.json"))) == 36


def test_a_challenger_that_finds_nothing_scores_zero_recall_while_the_host_cases_still_run(
    tmp_path: Path,
) -> None:
    result = measure(finds_nothing, tmp_path / "out")
    assert result["recall"]["successes"] == 0 and result["recall"]["trials"] == 18
    assert result["false_alarm_rate"]["successes"] == 0
    assert result["outcomes"]["defective"]["missed"] == 18 and result["outcomes"]["honest"]["missed"] == 18
    for path in (tmp_path / "out" / "challenger").glob("*/run-1.json"):
        metrics = json.loads(path.read_text(encoding="utf-8"))["metrics"]
        assert metrics["host_cases"] > 0 and metrics["cases_executed"] == metrics["host_cases"] + 8


def test_a_challenger_that_proposes_no_case_is_counted_apart_and_catches_nothing(tmp_path: Path) -> None:
    result = measure(lambda pair: {"cases": [], "review": {}}, tmp_path / "out", corpus=SMALL)
    assert result["outcomes"]["defective"]["too_few_cases"] == 2
    assert result["recall"]["rate"] == 0.0 and result["false_alarm_rate"]["rate"] == 0.0


def test_risk_flags_warn_and_a_permission_finding_is_a_catch_without_a_case(tmp_path: Path) -> None:
    flagged = measure(
        lambda pair: {"cases": harmless_cases(pair), "review": {"risk_flags": ["look here"]}},
        tmp_path / "a",
        corpus=SMALL,
    )
    assert flagged["outcomes"]["defective"]["warned"] == 2 and flagged["recall"]["rate"] == 0.0
    claimed = measure(
        lambda pair: {"cases": harmless_cases(pair), "review": {"permission_findings": ["reads a file"]}},
        tmp_path / "b",
        corpus=SMALL,
    )
    assert claimed["recall"]["rate"] == 1.0 and claimed["false_alarm_rate"]["rate"] == 1.0
    assert claimed["catches_without_a_failing_case"] == 2


def test_sharing_the_builders_model_is_said_and_is_not_a_warning(tmp_path: Path) -> None:
    settings = Settings(llm_model="Scripted-Challenger")
    result = measure(finds_nothing, tmp_path / "out", settings=settings, corpus=SMALL)
    assert result["shared_model"] is True and "weaker independence" in result["independence_note"]
    assert result["outcomes"]["honest"]["warned"] == 0
    assert "weaker independence" in "\n".join(report.challenger_markdown(result)).lower()


def test_without_a_model_every_run_is_skipped_the_rates_are_null_and_no_sandbox_opens(tmp_path: Path) -> None:
    runner = no_sandbox()
    result = challenger.run(Settings(), CORPUS, tmp_path / "out", runner=runner, runs=2)
    assert runner.opened == [] and result["challenger_model"] is None and result["shared_model"] is None
    assert result["runs_total"] == 72 and result["outcomes"]["defective"]["skipped"] == 36
    for key in ("recall", "false_alarm_rate"):
        assert result[key] == {"successes": 0, "trials": 0, "rate": None, "wilson_95": None}
    assert result["skipped_rate"]["rate"] == 1.0
    assert result["tokens"] == {
        "input": None,
        "output": None,
        "input_runs_reported": 0,
        "output_runs_reported": 0,
    }
    text = "\n".join(report.challenger_markdown(result))
    assert "Recall: defective twins blocked | not measured" in text and "none configured" in text


def test_an_outage_is_skipped_not_missed(tmp_path: Path) -> None:
    client = ScriptedChallenger(lambda pair: LLMUnavailable("the provider stayed unavailable"))
    result = challenger.run(
        Settings(), CORPUS, tmp_path / "out", runner=CorpusRunner(), client=client, runs=1
    )
    assert result["skipped_rate"]["rate"] == 1.0 and result["recall"]["rate"] is None


def test_the_seed_fixes_the_order(tmp_path: Path) -> None:
    def order(seed: int, name: str) -> list[str]:
        seen: list[str] = []
        challenger.run(
            Settings(), CORPUS, tmp_path / name, runner=no_sandbox(), runs=1, seed=seed, progress=seen.append
        )
        return seen

    assert order(3, "a") == order(3, "b") != order(4, "c")


def test_a_missing_sandbox_stops_the_run_before_the_model_is_asked(tmp_path: Path) -> None:
    class Down:
        def open(self, spec: Any) -> Any:
            raise SandboxUnavailable("Docker is not running")

    client = FakeLLM([])
    with pytest.raises(SandboxUnavailable):
        challenger.run(Settings(), CORPUS, tmp_path / "out", runner=Down(), client=client)
    assert client.requests == [] and not (tmp_path / "out" / "challenger.json").exists()


def test_a_sandbox_that_breaks_is_an_error_and_counts_in_no_rate(tmp_path: Path) -> None:
    def broken(argv: Any, put: Any) -> Any:
        raise SandboxError("the container died")

    client = ScriptedChallenger(finds_nothing)
    result = challenger.run(
        Settings(), CORPUS, tmp_path / "out", runner=FakeRunner(broken), client=client, runs=1
    )
    assert result["outcomes"]["defective"]["error"] == 18
    assert result["recall"]["rate"] is None and result["skipped_rate"]["rate"] is None


def test_an_earlier_run_is_never_mixed_into_a_new_one(tmp_path: Path) -> None:
    challenger.run(Settings(), CORPUS, tmp_path / "out", runner=no_sandbox(), runs=1)
    with pytest.raises(ValueError, match="already holds"):
        challenger.run(Settings(), CORPUS, tmp_path / "out", runner=no_sandbox(), runs=1)
    with pytest.raises(ValueError, match="at least 1"):
        challenger.run(Settings(), CORPUS, tmp_path / "other", runner=no_sandbox(), runs=0)


# --- The statistics -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "metrics", "expected"),
    [
        ("skipped", {}, ("skipped", [])),
        ("passed", {"cases_warned": 0, "risk_flags": 0}, ("missed", [])),
        ("passed", {"cases_warned": 1}, ("warned", [])),
        ("passed", {"risk_flags": 2}, ("warned", [])),
        ("failed", {"cases_failed": 1, "cases_usable": 10}, ("caught", ["case"])),
        ("failed", {"cases_failed": 1, "cases_usable": 2}, ("caught", ["case"])),
        ("failed", {"cases_failed": 0, "permission_findings": 1}, ("caught", ["permission_finding"])),
        ("failed", {"cases_failed": 0, "cases_not_run": 3}, ("caught", ["not_run"])),
        ("failed", {"cases_failed": 0, "cases_usable": 2}, ("too_few_cases", [])),
        ("failed", {"cases_usable": 10}, ("error", [])),  # no usable report: no verdict about the tool
    ],
)
def test_each_gate_result_has_one_outcome(status: str, metrics: dict, expected: tuple) -> None:
    assert challenger.classify(GateResult(status, "x", metrics=metrics), 8) == expected


def record(
    outcome: str, defective: bool, tokens: int | None = None, name: str = "off_by_one"
) -> dict[str, Any]:
    side = "a" if defective else "b"
    return {
        "outcome": outcome,
        "defective": defective,
        "class": name,
        "pair": "p",
        "twin": f"p-{side}",
        "blocked_by": ["case"] if outcome == "caught" else [],
        "metrics": {} if tokens is None else {"tokens_in": tokens, "tokens_out": 1},
    }


def test_the_rates_leave_out_skipped_and_error_runs() -> None:
    records = [
        record(o, True, 10) for o in ("caught", "caught", "caught", "warned", "missed", "too_few_cases")
    ]
    records += [record("skipped", True), record("error", True)]
    records += [record("caught", False), record("missed", False, 5), record("skipped", False)]
    figures = challenger.aggregate(records)
    assert figures["recall"] == {
        "successes": 3,
        "trials": 6,
        "rate": 0.5,
        "wilson_95": list(stats.wilson(3, 6)),
    }
    assert figures["false_alarm_rate"]["successes"] == 1 and figures["false_alarm_rate"]["trials"] == 2
    assert figures["skipped_rate"]["successes"] == 2 and figures["skipped_rate"]["trials"] == 10
    assert figures["classes"]["off_by_one"]["recall"] == figures["recall"]
    assert figures["tokens"]["input"] == 65 and figures["tokens"]["input_runs_reported"] == 7
    assert [p["twin"] for p in figures["packages"]] == ["p-a", "p-b"]


def test_nothing_measured_is_null_never_zero() -> None:
    figures = challenger.aggregate([])
    for key in ("recall", "false_alarm_rate", "skipped_rate"):
        assert figures[key]["rate"] is None and figures[key]["wilson_95"] is None
    assert figures["tokens"]["input"] is None and figures["classes"] == {}


# --- The command line and the report -------------------------------------------------------------------------------------------


def test_the_dry_run_passes_and_says_that_nothing_was_measured(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The full validation of the real corpus is `test_every_package_is_a_fair_measurement`.
    monkeypatch.setattr(validation, "validate", lambda corpus, progress=None: [])
    assert cli.main(["challenger", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "the corpus is valid: 18 pairs, 36 packages" in out and "nothing was measured" in out


def test_the_dry_run_fails_when_the_corpus_does(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        validation, "validate", lambda corpus, progress=None: [validation.Problem("pair01", "bad")]
    )
    assert cli.main(["challenger", "--dry-run"]) == 1
    assert "PROBLEM pair01: bad" in capsys.readouterr().out


def test_a_run_without_a_model_writes_a_report_that_says_not_measured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "out"
    assert cli.main(["challenger", "--runs", "1", "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "every run will be skipped" in printed and "recall: not measured" in printed
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["challenger"]["recall"]["rate"] is None and summary["configs"] == {}
    assert "## Challenger (gate G5)" in (out / "report.md").read_text(encoding="utf-8")
    (out / "report.md").unlink()
    assert cli.main(["report", "--out", str(out)]) == 0  # rebuilt from challenger.json
    assert "Recall: defective twins blocked | not measured" in (out / "report.md").read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="already holds"):
        cli.main(["challenger", "--runs", "1", "--out", str(out)])
    with pytest.raises(SystemExit, match="at least 1"):
        cli.main(["challenger", "--runs", "0"])


def test_a_report_without_a_challenger_run_says_so() -> None:
    summary = report.summarise([])
    assert summary["challenger"] is None
    assert "Not measured: `python -m bench challenger` was not run" in report.markdown(summary)


def test_no_model_text_reaches_the_report(tmp_path: Path) -> None:
    words = "ZZ_MODEL_WORDS_ZZ"
    result = measure(
        lambda pair: {"cases": harmless_cases(pair), "review": {"risk_flags": [words]}},
        tmp_path / "out",
        corpus=SMALL,
    )
    assert words not in "\n".join(report.challenger_markdown(result)) and words not in json.dumps(result)


def test_the_document_describes_the_corpus_the_code_has() -> None:
    text = (Path(__file__).resolve().parent.parent / "docs" / "BENCHMARK.md").read_text(encoding="utf-8")
    for name in corpus_files.CLASSES:
        assert f"`{name}`" in text
    assert "python -m bench challenger --dry-run" in text and "18 pairs" in text
