"""P32: `scripts/run_evidence.py` runs the five steps once each, refuses a dirty tree and writes an honest manifest.

No Docker, no model, no network: the commands are a recording stand-in that writes the files the real ones write.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from site_helpers import script

from toolforge.config import Settings

ev = script("run_evidence")
SHA = "c" * 40


class Recorder:
    """Stands in for the subprocess runner: remembers each command and writes what the real command would leave."""

    def __init__(
        self, root: Path, *, codes: dict[str, int] | None = None, no_attack_file: bool = False
    ) -> None:
        self.root, self.calls, self.codes, self.no_attack_file = root, [], codes or {}, no_attack_file

    def step_of(self, argv: list[str]) -> str:
        if "doctor" in argv:
            return "doctor"
        if "attacks" in argv:
            return "attacks"
        if "context" in argv:
            return "context"
        return "challenger" if "challenger" in argv else "bench"

    def __call__(self, argv: Any, cwd: Path, log: Path) -> Any:
        argv = list(argv)
        step = self.step_of(argv)
        self.calls.append((step, argv))
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f"{step}\n", encoding="utf-8")
        code = self.codes.get(step, 2 if step == "attacks" else 0)
        out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else None
        if step == "attacks" and not self.no_attack_file:
            folder = self.root / "runs" / "attacks"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"attacks-2026120309{len(self.calls):02d}00Z.json").write_text("{}", encoding="utf-8")
        elif step == "context" and out and code == 0:
            out.mkdir(parents=True, exist_ok=True)
            (out / "context.json").write_text("{}", encoding="utf-8")
        elif step == "bench" and out and code == 0:
            out.mkdir(parents=True, exist_ok=True)
            (out / "summary.json").write_text("{}", encoding="utf-8")
        elif step == "challenger" and out and code == 0:
            out.mkdir(parents=True, exist_ok=True)
            (out / "challenger.json").write_text("{}", encoding="utf-8")
        return ev.Completed(code, "")


def probe(argv: Any) -> str | None:
    argv = list(argv)
    if "rev-parse" in argv:
        return SHA
    return "27.0.1" if argv[0] == "docker" else None


def clean_tree(argv: Any) -> list[str]:
    return []


MODELS = Settings(llm_base_url="http://x/v1", llm_model="builder-1", challenger_model="challenger-1")


def run(
    tmp_path: Path, *argv: str, settings: Settings = MODELS, recorder: Recorder | None = None, **more: Any
):
    recorder = recorder or Recorder(tmp_path)
    args = ev.parse_args([*argv, "--out", str(tmp_path / "out")])
    result = ev.execute(
        args,
        root=tmp_path,
        settings=settings,
        run=recorder,
        probe=more.pop("probe", probe),
        probe_lines=more.pop("probe_lines", clean_tree),
        clock=iter(["2026-12-03T09:00:00Z", "2026-12-03T09:30:00Z"]).__next__,
    )
    return result, recorder


def test_the_five_steps_run_in_order_once_each_with_the_options_given(tmp_path: Path) -> None:
    (out, manifest), recorder = run(tmp_path, "--bench-runs", "4", "--challenger-runs", "2", "--seed", "7")
    assert [name for name, _ in recorder.calls] == list(ev.STEPS)
    calls = dict(recorder.calls)
    bench = calls["bench"]
    assert bench[bench.index("--runs") + 1] == "4" and bench[bench.index("--seed") + 1] == "7"
    assert "--attacks" in bench, "the benchmark's report takes the Attack Lab file of the same run"
    challenger = calls["challenger"]
    assert challenger[challenger.index("--runs") + 1] == "2"
    assert all(entry["status"] == "ran" for entry in manifest["steps"].values())
    assert json.loads((out / "evidence.json").read_text(encoding="utf-8")) == manifest


def test_the_manifest_names_the_code_the_machine_and_the_models(tmp_path: Path) -> None:
    (_, manifest), _ = run(tmp_path)
    assert set(ev.MANIFEST_KEYS) <= set(manifest)
    assert manifest["commit"] == SHA and manifest["dirty"] is False
    assert manifest["builder_model"] == "builder-1" and manifest["challenger_model"] == "challenger-1"
    assert manifest["same_model"] is False and manifest["docker"] == "27.0.1"
    assert manifest["seed"] == 1 and manifest["runs"] == {"bench": 5, "challenger": 3}
    assert manifest["prompt_hash"] and manifest["started_at"] < manifest["finished_at"]


def test_the_same_model_for_both_is_recorded(tmp_path: Path) -> None:
    (_, manifest), _ = run(tmp_path, settings=Settings(llm_base_url="http://x/v1", llm_model="One"))
    assert manifest["same_model"] is True and manifest["challenger_model"] == "One"


def test_a_dirty_tree_is_refused_before_anything_runs(tmp_path: Path) -> None:
    recorder = Recorder(tmp_path)
    with pytest.raises(ev.EvidenceError, match="uncommitted changes"):
        run(tmp_path, recorder=recorder, probe_lines=lambda argv: [" M src/toolforge/cli.py", "?? notes.txt"])
    assert recorder.calls == [] and not (tmp_path / "out").exists()


def test_something_that_is_not_a_checkout_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ev.EvidenceError, match="not a git checkout"):
        run(tmp_path, probe_lines=lambda argv: None)


def test_without_models_the_two_model_steps_are_skipped_with_their_reasons(tmp_path: Path) -> None:
    (_, manifest), recorder = run(tmp_path, settings=Settings())
    steps = manifest["steps"]
    assert steps["bench"]["status"] == steps["challenger"]["status"] == "skipped"
    assert (
        "no builder model" in steps["bench"]["reason"]
        and "no challenger model" in steps["challenger"]["reason"]
    )
    assert [n for n, _ in recorder.calls] == ["doctor", "attacks", "context"]
    assert manifest["builder_model"] is None and manifest["same_model"] is None


def test_a_step_can_be_left_out_only_with_a_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        ev.parse_args(["--skip", "bench"])
    assert "--skip-reason" in capsys.readouterr().err
    (_, manifest), recorder = run(tmp_path, "--skip", "bench", "--skip-reason", "no budget today")
    assert manifest["steps"]["bench"] == {
        **manifest["steps"]["bench"],
        "status": "skipped",
        "reason": "no budget today",
    }
    assert "bench" not in [n for n, _ in recorder.calls]
    assert "--attacks" not in dict(recorder.calls).get("bench", [])


def test_a_failed_doctor_stops_the_run(tmp_path: Path) -> None:
    recorder = Recorder(tmp_path, codes={"doctor": 1})
    (_, manifest), _ = run(tmp_path, recorder=recorder)
    steps = manifest["steps"]
    assert steps["doctor"]["status"] == "failed"
    assert [n for n, _ in recorder.calls] == ["doctor"]
    assert all(steps[n]["status"] == "skipped" and "doctor" in steps[n]["reason"] for n in ev.STEPS[1:])


def test_a_breached_attack_is_a_result_not_a_failed_step(tmp_path: Path) -> None:
    recorder = Recorder(tmp_path, codes={"attacks": 1})
    (out, manifest), _ = run(tmp_path, recorder=recorder)
    assert manifest["steps"]["attacks"]["status"] == "ran"
    assert (out / manifest["steps"]["attacks"]["output"]).is_file()


def test_an_attack_run_that_wrote_no_file_failed(tmp_path: Path) -> None:
    (_, manifest), _ = run(tmp_path, recorder=Recorder(tmp_path, codes={"attacks": 2}, no_attack_file=True))
    assert manifest["steps"]["attacks"]["status"] == "failed"


def test_a_failed_step_is_not_retried_and_later_steps_still_run(tmp_path: Path) -> None:
    recorder = Recorder(tmp_path, codes={"bench": 1})
    (_, manifest), _ = run(tmp_path, recorder=recorder)
    names = [n for n, _ in recorder.calls]
    assert names.count("bench") == 1 and names[-1] == "challenger"
    assert manifest["steps"]["bench"]["status"] == "failed"


@pytest.mark.parametrize("flag", ["--retry", "--until-green", "--keep-best", "--force"])
def test_there_is_no_way_to_retry_until_green(flag: str) -> None:
    with pytest.raises(SystemExit):
        ev.parse_args([flag])


def test_a_run_directory_is_never_reused(tmp_path: Path) -> None:
    run(tmp_path)
    with pytest.raises(ev.EvidenceError, match="already holds files"):
        run(tmp_path)


def test_a_run_count_below_one_is_refused() -> None:
    with pytest.raises(SystemExit):
        ev.parse_args(["--bench-runs", "0"])
