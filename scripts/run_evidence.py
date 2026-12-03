"""Run every measurement in one go and write `runs/evidence/<UTC time>/` with an `evidence.json` manifest (P32).

    python scripts/run_evidence.py                       # needs Docker and a model: run by the person
    python scripts/run_evidence.py --bench-runs 5 --challenger-runs 3 --seed 1
    python scripts/run_evidence.py --skip bench --skip-reason "no budget for the benchmark today"

The steps run in this order, each once: `toolforge doctor`, `toolforge attacks run --json`, `python -m bench context`, the benchmark
(`python -m bench`) and `python -m bench challenger`. There is no retry option and no way to keep only the good runs: a step either ran,
was skipped (with its reason) or failed, and the manifest says which. The script refuses a working tree with uncommitted changes, so that
the commit in the manifest is the code that was measured.

A step is skipped for a reason it can name: the person asked (`--skip`), or a model it needs is not configured. A failed `doctor` stops
the run: the steps after it are skipped with that reason. A breached attack is a result, not a failure of the step.

`scripts/publish_evidence.py` is the only thing that turns a run directory into committed files. `runs/` stays out of git.
Proven by `tests/test_evidence_run.py`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = 1
STEPS = ("doctor", "attacks", "context", "bench", "challenger")
STATUS_RAN, STATUS_SKIPPED, STATUS_FAILED = "ran", "skipped", "failed"
DEFAULT_BENCH_RUNS = 5
DEFAULT_CHALLENGER_RUNS = 3
DEFAULT_SEED = 1
CONTEXT_SIZES = "10,100,1000"
MANIFEST_NAME = "evidence.json"
ATTACK_EXIT_CODES = (0, 1, 2)  # contained, breached, inconclusive or skipped: all are results
MANIFEST_KEYS = (
    "schema",
    "toolforge_version",
    "commit",
    "dirty",
    "minilocker_pin",
    "python",
    "docker",
    "os",
    "builder_model",
    "challenger_model",
    "same_model",
    "prompt_hash",
    "seed",
    "runs",
    "started_at",
    "finished_at",
    "steps",
)


class EvidenceError(Exception):
    """The run cannot start (or cannot continue) and says why in one line."""


@dataclass
class Completed:
    returncode: int
    output: str = ""


Runner = Callable[[Sequence[str], Path, Path], Completed]
Probe = Callable[[Sequence[str]], str | None]


def _now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def subprocess_runner(argv: Sequence[str], cwd: Path, log: Path) -> Completed:
    """Run one command, show its output as it comes and keep all of it in `log`."""
    log.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    with subprocess.Popen(  # noqa: S603 (an argument list built here, never a shell string)
        list(argv),
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    ) as process:
        assert process.stdout is not None  # noqa: S101 (PIPE was requested above)
        for line in process.stdout:
            sys.stdout.write(line)
            lines.append(line)
        code = process.wait()
    log.write_text("".join(lines), encoding="utf-8")
    return Completed(code, "".join(lines))


def subprocess_probe(argv: Sequence[str]) -> str | None:
    """The first line a command prints, or `None` when it is missing, fails or takes too long."""
    try:
        done = subprocess.run(  # noqa: S603 (an argument list built here, never a shell string)
            list(argv), capture_output=True, text=True, encoding="utf-8", timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = done.stdout.strip()
    return text.splitlines()[0].strip() if done.returncode == 0 and text else None


# --- The tree and the machine -------------------------------------------------------------------------------------------------


def dirty_paths(root: Path, probe_lines: Callable[[Sequence[str]], list[str] | None]) -> list[str]:
    found = probe_lines(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=normal"])
    if found is None:
        raise EvidenceError("this is not a git checkout (or git is missing): the run needs a commit to name")
    return [line[3:] if len(line) > 3 else line for line in found if line.strip()]


def _git_lines(argv: Sequence[str]) -> list[str] | None:
    try:
        done = subprocess.run(  # noqa: S603 (an argument list built here, never a shell string)
            list(argv), capture_output=True, text=True, encoding="utf-8", timeout=60, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.splitlines() if done.returncode == 0 else None


def environment(root: Path, probe: Probe, settings: Any) -> dict[str, Any]:
    """The facts about the code and the machine that go into the manifest. A fact that cannot be found is `None`, never a guess."""
    from toolforge import __version__

    builder = settings.llm_model
    challenger = settings.effective_challenger_model
    same = None if not builder or not challenger else builder.strip().lower() == challenger.strip().lower()
    prompt = None
    sys.path.insert(0, str(root))
    try:
        from bench.agent import prompt_hash

        prompt = prompt_hash()
    except ImportError:
        prompt = None
    finally:
        sys.path.remove(str(root))
    pin = probe(["git", "-C", str(root), "rev-parse", "HEAD:third_party/minilocker"])
    return {
        "toolforge_version": __version__,
        "commit": probe(["git", "-C", str(root), "rev-parse", "HEAD"]),
        "minilocker_pin": pin,
        "python": platform.python_version(),
        "docker": probe(["docker", "version", "--format", "{{.Server.Version}}"]),
        "os": platform.platform(),
        "builder_model": builder or None,
        "challenger_model": challenger or None,
        "same_model": same,
        "prompt_hash": prompt,
    }


# --- Steps --------------------------------------------------------------------------------------------------------------------


def _py(*args: str) -> list[str]:
    return [sys.executable, *args]


def _toolforge(*args: str) -> list[str]:
    return _py("-m", "toolforge.cli", *args)


def precondition(step: str, settings: Any, skips: Mapping[str, str]) -> str | None:
    """Why `step` must not run, or `None` when it may."""
    if step in skips:
        return skips[step]
    if step == "bench" and not (settings.llm_base_url and settings.llm_model):
        return "no builder model is configured (TOOLFORGE_LLM_BASE_URL and TOOLFORGE_LLM_MODEL), so the agent cannot run"
    if step == "challenger" and not (
        settings.effective_challenger_base_url and settings.effective_challenger_model
    ):
        return "no challenger model is configured (TOOLFORGE_CHALLENGER_* or TOOLFORGE_LLM_*), so gate G5 would be skipped in every run"
    return None


def _entry(status: str, reason: str | None = None, **more: Any) -> dict[str, Any]:
    return {"status": status, "reason": reason, "started_at": None, "finished_at": None, **more}


def run_step(
    step: str, out: Path, args: argparse.Namespace, run: Runner, root: Path, attacks_file: Path | None
) -> dict[str, Any]:
    """Run one step and describe what happened. Files go under `out`; paths in the entry are relative to it."""
    started = _now()
    entry: dict[str, Any]
    if step == "doctor":
        done = run(_toolforge("doctor"), root, out / "doctor.txt")
        entry = _entry(
            STATUS_RAN if done.returncode == 0 else STATUS_FAILED,
            None,
            exit_code=done.returncode,
            output="doctor.txt",
        )
        if done.returncode:
            entry["reason"] = "toolforge doctor reported a failure (see doctor.txt)"
    elif step == "attacks":
        folder = root / "runs" / "attacks"
        before = {p.name for p in folder.glob("attacks-*.json")} if folder.is_dir() else set()
        done = run(_toolforge("attacks", "run", "--json"), root, out / "attacks.txt")
        made = (
            sorted(p for p in folder.glob("attacks-*.json") if p.name not in before)
            if folder.is_dir()
            else []
        )
        if done.returncode in ATTACK_EXIT_CODES and made:
            target = out / "attacks" / made[-1].name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(made[-1], target)
            entry = _entry(STATUS_RAN, None, exit_code=done.returncode, output=f"attacks/{target.name}")
        else:
            entry = _entry(
                STATUS_FAILED,
                "the Attack Lab wrote no result file (see attacks.txt)",
                exit_code=done.returncode,
                output="attacks.txt",
            )
    elif step == "context":
        done = run(
            _py(
                "-m",
                "bench",
                "context",
                "--sizes",
                CONTEXT_SIZES,
                "--seed",
                str(args.seed),
                "--out",
                str(out / "context"),
            ),
            root,
            out / "context.txt",
        )
        ok = done.returncode == 0 and (out / "context" / "context.json").is_file()
        entry = _entry(
            STATUS_RAN if ok else STATUS_FAILED,
            None if ok else "the context measurement wrote no result (see context.txt)",
            exit_code=done.returncode,
            output="context/context.json",
        )
    elif step == "bench":
        argv = _py(
            "-m",
            "bench",
            "--config",
            "all",
            "--runs",
            str(args.bench_runs),
            "--seed",
            str(args.seed),
            "--out",
            str(out / "bench"),
        )
        if attacks_file is not None:
            argv += ["--attacks", str(attacks_file)]
        if args.fixture_host:
            argv += ["--fixture-host", args.fixture_host]
        done = run(argv, root, out / "bench.txt")
        ok = done.returncode == 0 and (out / "bench" / "summary.json").is_file()
        entry = _entry(
            STATUS_RAN if ok else STATUS_FAILED,
            None if ok else "the benchmark did not finish (see bench.txt)",
            exit_code=done.returncode,
            output="bench/summary.json",
        )
    elif step == "challenger":
        argv = _py(
            "-m",
            "bench",
            "challenger",
            "--runs",
            str(args.challenger_runs),
            "--seed",
            str(args.seed),
            "--out",
            str(out / "challenger"),
        )
        done = run(argv, root, out / "challenger.txt")
        ok = done.returncode == 0 and (out / "challenger" / "challenger.json").is_file()
        entry = _entry(
            STATUS_RAN if ok else STATUS_FAILED,
            None if ok else "the challenger evaluation did not finish (see challenger.txt)",
            exit_code=done.returncode,
            output="challenger/challenger.json",
        )
    else:  # pragma: no cover (STEPS is closed)
        raise EvidenceError(f"unknown step {step}")
    entry["started_at"], entry["finished_at"] = started, _now()
    return entry


# --- The run ------------------------------------------------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run every measurement and write runs/evidence/<time>/ (P32)."
    )
    parser.add_argument(
        "--bench-runs", type=int, default=DEFAULT_BENCH_RUNS, help="benchmark runs per configuration and task"
    )
    parser.add_argument(
        "--challenger-runs",
        type=int,
        default=DEFAULT_CHALLENGER_RUNS,
        help="times each corpus package goes through G5",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="the seed for the benchmark, the context sizes and the challenger order",
    )
    parser.add_argument(
        "--fixture-host",
        default=None,
        help="the host name that reaches the benchmark's fixture server from the sandbox",
    )
    parser.add_argument(
        "--skip",
        action="append",
        default=[],
        choices=STEPS,
        metavar="STEP",
        help=f"leave a step out, one of {', '.join(STEPS)}; needs --skip-reason",
    )
    parser.add_argument(
        "--skip-reason",
        default=None,
        help="why the --skip steps were left out; it is written into the manifest",
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="the run directory (default runs/evidence/<UTC time>/)"
    )
    args = parser.parse_args(argv)
    if args.bench_runs < 1 or args.challenger_runs < 1:
        parser.error("run counts must be at least 1")
    if args.skip and not (args.skip_reason or "").strip():
        parser.error(
            "--skip needs --skip-reason: a skipped step is written into the manifest with its reason"
        )
    return args


def write_manifest(out: Path, manifest: dict[str, Any]) -> None:
    (out / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def execute(
    args: argparse.Namespace,
    *,
    root: Path = ROOT,
    settings: Any = None,
    run: Runner = subprocess_runner,
    probe: Probe = subprocess_probe,
    probe_lines: Callable[[Sequence[str]], list[str] | None] = _git_lines,
    clock: Callable[[], str] = _now,
) -> tuple[Path, dict[str, Any]]:
    """Check the tree, run the steps and write the manifest after each one. Returns the directory and the manifest."""
    if settings is None:
        from toolforge.config import load_settings

        settings = load_settings()
    changed = dirty_paths(root, probe_lines)
    if changed:
        shown = ", ".join(changed[:8]) + (f" and {len(changed) - 8} more" if len(changed) > 8 else "")
        raise EvidenceError(
            f"refusing to run with uncommitted changes ({shown}): commit or stash them, so the commit in the manifest is what was measured"
        )
    started = clock()
    out = args.out or root / "runs" / "evidence" / started.replace("-", "").replace(":", "")
    if out.exists() and any(out.iterdir()):
        raise EvidenceError(f"{out} already holds files: every evidence run gets a new directory")
    out.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        **environment(root, probe, settings),
        "dirty": False,
        "seed": args.seed,
        "runs": {"bench": args.bench_runs, "challenger": args.challenger_runs},
        "started_at": started,
        "finished_at": None,
        "steps": {step: _entry(STATUS_SKIPPED, "not reached") for step in STEPS},
    }
    skips = {step: args.skip_reason.strip() for step in args.skip} if args.skip else {}
    stopped: str | None = None
    attacks_file: Path | None = None
    for step in STEPS:
        reason = stopped or precondition(step, settings, skips)
        if reason:
            manifest["steps"][step] = _entry(STATUS_SKIPPED, reason)
            write_manifest(out, manifest)
            print(f"== {step}: skipped ({reason})")
            continue
        print(f"== {step}")
        entry = run_step(step, out, args, run, root, attacks_file)
        manifest["steps"][step] = entry
        if step == "attacks" and entry["status"] == STATUS_RAN:
            attacks_file = out / entry["output"]
        if step == "doctor" and entry["status"] == STATUS_FAILED:
            stopped = "stopped: toolforge doctor reported a failure, so nothing after it was run"
        write_manifest(out, manifest)
        print(f"== {step}: {entry['status']}")
    manifest["finished_at"] = clock()
    write_manifest(out, manifest)
    return out, manifest


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        out, manifest = execute(args)
    except EvidenceError as exc:
        print(f"run_evidence: {exc}", file=sys.stderr)
        return 1
    states = {step: entry["status"] for step, entry in manifest["steps"].items()}
    print(f"\nrun_evidence: wrote {out / MANIFEST_NAME}")
    print("run_evidence: " + ", ".join(f"{step} {state}" for step, state in states.items()))
    if STATUS_FAILED in states.values():
        print(
            "run_evidence: a step failed; scripts/publish_evidence.py will refuse this run", file=sys.stderr
        )
        return 1
    if STATUS_SKIPPED in states.values():
        print("run_evidence: partial run; publish it only with --allow-partial", file=sys.stderr)
        return 2
    print(f"next: python scripts/publish_evidence.py {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
