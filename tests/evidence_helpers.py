"""Shared pieces for the P32 tests: a sample evidence run made by the repository's own writers, never typed by hand.

`make_run` writes what `scripts/run_evidence.py` would leave in `runs/evidence/<time>/`: the Attack Lab's file, the benchmark's run files
and `summary.json`, the context measurement, the challenger's records and `challenger.json`, and the manifest. Nothing here starts Docker or
asks a model: the benchmark's runs are records written for the test, the challenger is a scripted model over the host harness of
`bench/challenger/local.py` (the repository's own corpus only), and the context is the real, in-memory measurement.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

from site_helpers import ROOT, script

COMMIT = "a" * 40
PIN = "b" * 40
MODEL = "sample-builder-1"
CHALLENGER = "sample-challenger-1"


def _modules() -> Any:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from bench import context, report
    from bench import tasks as task_set
    from bench.agent import prompt_hash
    from bench.challenger import corpus as corpus_files
    from bench.challenger import runner as challenger
    from bench.challenger.local import CorpusRunner

    return context, report, task_set, prompt_hash, corpus_files, challenger, CorpusRunner


def attack_file(folder: Path, *, breached: bool = False) -> Path:
    from toolforge.attacks.catalog import ATTACKS
    from toolforge.attacks.runner import AttackResult, write_json

    verdicts = ["inconclusive", "skipped"] + ["contained"] * (len(ATTACKS) - 2)
    if breached:
        verdicts[2] = "breached"
    results = [
        AttackResult(a.id, a.title, v, "free text the lab wrote: AKIAABCDEFGHIJKLMNOP", seconds=1.5)
        for a, v in zip(ATTACKS, verdicts, strict=True)
    ]
    return write_json(results, folder, docker=None)


def bench_run(folder: Path, attacks: Path | None, *, runs: int = 2) -> dict[str, Any]:
    _, report, task_set, prompt_hash, *_ = _modules()
    task = task_set.TASKS[0]
    records = []
    for config, wins in (("baseline", 0), ("forge_cold", 1), ("forge_warm", 2)):
        for index in range(runs):
            ok = index < wins
            record: dict[str, Any] = {
                "schema": 1,
                "config": config,
                "task": task.id,
                "tier": task.tier,
                "run": index,
                "seed": 1 + index,
                "prompt_hash": prompt_hash(),
                "outcome": "success" if ok else "failure",
                "success": ok,
                "reason": "free text the harness wrote: AKIAABCDEFGHIJKLMNOP",
                "model": MODEL,
                "agent": {
                    "stop_reason": "answered",
                    "answered": True,
                    "steps": 3 + index,
                    "requests": 4,
                    "tokens_in": 900,
                    "tokens_out": 100,
                    "tokens": 1000,
                    "tokens_estimated": 1200,
                    "wall_ms": 2000 + index,
                    "model": MODEL,
                    "bad_replies": 0,
                    "calls": [{"step": 1, "tool": "run_python", "ok": True}],
                },
                "leaks": [],
                "operator": ["free text"],
                "safety": {"policy_violations": 0, "decoy_events": 0, "quarantines": 0, "ledgers_read": True},
                "forge": None
                if config == "baseline"
                else {
                    "build_calls": 1,
                    "server_tokens": 500,
                    "build_rounds": 2,
                    "run_calls": 1,
                    "runs_ok": 1,
                    "reused_runs": 0,
                    "reused": False,
                    "versions_created": 1,
                    "rejected_by_gate": {},
                    "active_after": ["free_text_tool_name"],
                },
            }
            path = folder / "runs" / config / task.id / f"run-{index}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            records.append(record)
    if attacks is not None:
        report.store_attacks(folder, attacks)
    options = {
        "configs": ["baseline", "forge_cold", "forge_warm"],
        "tasks": [task.id],
        "runs": runs,
        "seed": 1,
        "max_steps": 20,
        "max_tokens": 60000,
        "max_seconds": 600.0,
        "fixture_host": "host.docker.internal",
    }
    summary = report.summarise(
        records,
        attacks=report.load_attacks(folder),
        options=options,
        now=dt.datetime(2026, 12, 3, 9, 0, tzinfo=dt.UTC),
    )
    report.write(folder, summary)
    return summary


def challenger_run(folder: Path) -> dict[str, Any]:
    _, _, _, _, corpus_files, challenger, CorpusRunner = _modules()
    from toolforge.config import Settings
    from toolforge.llm.client import ChatReply, FakeLLM

    corpus = corpus_files.load()
    small = dataclasses.replace(corpus, pairs=corpus.pairs[:2])

    class Scripted(FakeLLM):
        def chat(self, messages: Any, *, deadline: float | None = None) -> ChatReply:
            prompt = messages[1]["content"]
            pair = next(p for p in small.pairs if f'"name": "{p.manifest["name"]}"' in prompt)
            keys = pair.manifest["output_schema"]["required"]
            given = pair.manifest["examples"][0]["input"]
            checks = [{"kind": "no_error"}, {"kind": "type_is", "type": "object"}]
            checks += [{"kind": "length_between", "min": 0}, {"kind": "length_between", "min": 1}]
            checks += [{"kind": "keys_present", "keys": keys[:1]}] + [
                {"kind": "length_between", "max": n} for n in (50, 60, 70)
            ]
            cases = [{"input": given, "check": c, "confidence": "high", "rationale": "x"} for c in checks]
            self.replies.append({"cases": cases, "review": {}})
            return super().chat(messages, deadline=deadline)

    return challenger.run(
        Settings(llm_model=MODEL),
        small,
        folder,
        runner=CorpusRunner(),
        client=Scripted(model=CHALLENGER),
        runs=1,
    )


def manifest(**override: Any) -> dict[str, Any]:
    prompt_hash = _modules()[3]
    base: dict[str, Any] = {
        "schema": 1,
        "toolforge_version": _version(),
        "commit": COMMIT,
        "dirty": False,
        "minilocker_pin": PIN,
        "python": "3.12.3",
        "docker": "27.0.1",
        "os": "Linux-6.6-x86_64",
        "builder_model": MODEL,
        "challenger_model": CHALLENGER,
        "same_model": False,
        "prompt_hash": prompt_hash(),
        "seed": 1,
        "runs": {"bench": 2, "challenger": 1},
        "started_at": "2026-12-03T09:00:00Z",
        "finished_at": "2026-12-03T10:00:00Z",
        "steps": {},
    }
    base.update(override)
    return base


def _version() -> str:
    from toolforge import __version__

    return __version__


def make_run(
    root: Path,
    *,
    skip: tuple[str, ...] = (),
    breached: bool = False,
    remeasure_sizes: tuple[int, ...] = (10, 100),
) -> Path:
    """A complete evidence run in `root/evidence-run`, with the steps named in `skip` left out the way the runner leaves them."""
    context, _, _, _, _, _, _ = _modules()
    run = root / "evidence-run"
    run.mkdir(parents=True)
    steps: dict[str, Any] = {}

    def done(name: str, output: str, **more: Any) -> None:
        steps[name] = {
            "status": "ran",
            "reason": None,
            "started_at": "2026-12-03T09:00:00Z",
            "finished_at": "2026-12-03T09:10:00Z",
            "exit_code": 0,
            "output": output,
            **more,
        }

    def skipped(name: str, reason: str) -> None:
        steps[name] = {"status": "skipped", "reason": reason, "started_at": None, "finished_at": None}

    attacks: Path | None = None
    for name in ("doctor", "attacks", "context", "bench", "challenger"):
        if name in skip:
            skipped(name, f"left out for the test ({name})")
        elif name == "doctor":
            (run / "doctor.txt").write_text("[ OK ] python\n", encoding="utf-8")
            done(name, "doctor.txt")
        elif name == "attacks":
            made = attack_file(run / "attacks", breached=breached)
            attacks = made
            done(name, f"attacks/{made.name}", exit_code=2)
        elif name == "context":
            block = context.measure(list(remeasure_sizes), 1)
            (run / "context").mkdir()
            (run / "context" / "context.json").write_text(
                json.dumps(block, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            done(name, "context/context.json")
        elif name == "bench":
            (run / "bench").mkdir()
            bench_run(run / "bench", attacks)
            done(name, "bench/summary.json")
        else:
            (run / "challenger").mkdir()
            challenger_run(run / "challenger")
            done(name, "challenger/challenger.json")
    (run / "evidence.json").write_text(
        json.dumps(manifest(steps=steps), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return run


def publisher() -> Any:
    return script("publish_evidence")


def runner_script() -> Any:
    return script("run_evidence")


def fake_root(tmp_path: Path) -> Path:
    """A throwaway repository root for the publisher to write into: `docs/results/` and `site/data/` only."""
    root = tmp_path / "root"
    (root / "docs" / "results").mkdir(parents=True)
    (root / "site" / "data").mkdir(parents=True)
    return root
