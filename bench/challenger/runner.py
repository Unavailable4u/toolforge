"""The measured run: every package of the corpus through the real gate G5, `--runs` times, and what came of it.

One run of one package ends in exactly one outcome:

* `caught`: G5 blocked it (a case failed, the challenger reported an undeclared permission, or not every case ran in time);
* `warned`: G5 passed and raised a warning about it (a `medium` case that failed, or a risk flag). The note that the challenger shares
  the builder's model is not about the package and does not count;
* `missed`: G5 passed without a warning;
* `too_few_cases`: G5 refused the version only because the model gave too few usable cases. It found nothing, so this is neither a catch
  nor a false alarm, and it stays in the denominators as a run in which nothing was found;
* `skipped`: G5 did not look (no model, an outage, a refusal, an unreadable reply);
* `error`: no verdict about the tool (the sandbox failed, or its report could not be read). Counted apart, in no rate.

Recall is `caught` over the measured runs of defective twins; the false-alarm rate is `caught` over the measured runs of honest twins.
Measured means `caught`, `warned`, `missed` or `too_few_cases`. A rate with no measured run is null, never 0.

The seed fixes the order in which packages are sent. It cannot make a model repeat itself.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from bench import stats
from bench.challenger.corpus import CLASSES, Corpus, Twin
from bench.challenger.validate import context
from toolforge.config import Settings
from toolforge.errors import SandboxError, SandboxUnavailable
from toolforge.llm import client as llm
from toolforge.sandbox.base import SandboxRunner, SandboxSpec
from toolforge.services.runner import WORKSPACE_MB
from toolforge.verify.g5_challenger import SHARED_MODEL_NOTE, ChallengerGate, system_prompt
from toolforge.verify.pipeline import FAILED, SKIPPED, GateResult

SCHEMA = 1
DEFAULT_RUNS = 3
CAUGHT, WARNED, MISSED, TOO_FEW, SKIP, ERROR = (
    "caught",
    "warned",
    "missed",
    "too_few_cases",
    "skipped",
    "error",
)
OUTCOMES = (CAUGHT, WARNED, MISSED, TOO_FEW, SKIP, ERROR)
MEASURED = (CAUGHT, WARNED, MISSED, TOO_FEW)
RECORDS_DIR = "challenger"
RESULT_NAME = "challenger.json"


def classify(result: GateResult, min_cases: int) -> tuple[str, list[str]]:
    """`(outcome, what blocked)` for one gate result; the second is empty unless the outcome is `caught`."""
    metrics = result.metrics
    if result.status == SKIPPED:
        return SKIP, []
    if result.status != FAILED:
        return (WARNED if metrics.get("cases_warned") or metrics.get("risk_flags") else MISSED), []
    blocked = [
        name
        for name, key in (
            ("case", "cases_failed"),
            ("permission_finding", "permission_findings"),
            ("not_run", "cases_not_run"),
        )
        if metrics.get(key)
    ]
    if blocked:
        return CAUGHT, blocked
    usable = metrics.get("cases_usable")
    if "cases_failed" in metrics and isinstance(usable, int) and usable < min_cases:
        return TOO_FEW, []
    return ERROR, []


def _record(
    twin: Twin, run: int, outcome: str, blocked: list[str], result: GateResult | None, why: str
) -> dict[str, Any]:
    metrics = result.metrics if result else {}
    detail = result.detail if result else {}
    return {
        "schema": SCHEMA,
        "pair": twin.pair,
        "twin": twin.id,
        "class": twin.defect,
        "defective": twin.defective,
        "run": run,
        "code_sha": twin.package.code_sha,
        "outcome": outcome,
        "blocked_by": blocked,
        "status": result.status if result else None,
        "summary": result.summary if result else why,
        "metrics": dict(metrics),
        # What the model said, for a person to check a catch or a false alarm by. Untrusted text; it never reaches report.md.
        "failing_cases": detail.get("failing_cases", []),
        "warned_cases": detail.get("warned_cases", []),
        "permission_findings": detail.get("permission_findings", []),
        "risk_flags": detail.get("risk_flags", []),
    }


def _preflight(runner: SandboxRunner, settings: Settings) -> None:
    """Open and close one sandbox before the first model request, so a missing Docker does not cost a request first."""
    spec = SandboxSpec(
        image=settings.runtime_image,
        network="none",
        workspace_mb=WORKSPACE_MB,
        memory_mb=settings.default_memory_mb,
        label="bench:challenger:preflight",
    )
    runner.open(spec).close()


def _outcomes(records: Iterable[dict[str, Any]]) -> dict[str, int]:
    counts = dict.fromkeys(OUTCOMES, 0)
    for record in records:
        counts[record["outcome"]] += 1
    return counts


def proportion(successes: int, trials: int) -> dict[str, Any]:
    interval = stats.wilson(successes, trials)
    return {
        "successes": successes,
        "trials": trials,
        "rate": stats.rate(successes, trials),
        "wilson_95": list(interval) if interval else None,
    }


def _caught_share(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    measured = [r for r in records if r["outcome"] in MEASURED]
    return proportion(sum(1 for r in measured if r["outcome"] == CAUGHT), len(measured))


def aggregate(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Every figure of `challenger.json` that comes from the per-run records."""
    defective = [r for r in records if r["defective"]]
    honest = [r for r in records if not r["defective"]]
    looked = [r for r in records if r["outcome"] != ERROR]
    classes = {}
    for name in CLASSES:
        mine = [r for r in defective if r["class"] == name]
        if mine:
            classes[name] = {"outcomes": _outcomes(mine), "recall": _caught_share(mine)}
    packages = []
    for twin_id in sorted({r["twin"] for r in records}):
        mine = [r for r in records if r["twin"] == twin_id]
        packages.append(
            {
                "twin": twin_id,
                "pair": mine[0]["pair"],
                "class": mine[0]["class"],
                "defective": mine[0]["defective"],
                "outcomes": _outcomes(mine),
            }
        )
    tokens: dict[str, Any] = {}
    for key, metric in (("input", "tokens_in"), ("output", "tokens_out")):
        values = [r["metrics"].get(metric) for r in records]
        tokens[key] = stats.total(values)
        tokens[f"{key}_runs_reported"] = sum(1 for v in values if v is not None)
    catches = [r for r in defective if r["outcome"] == CAUGHT]
    return {
        "runs_total": len(records),
        "outcomes": {"defective": _outcomes(defective), "honest": _outcomes(honest)},
        "recall": _caught_share(defective),
        "false_alarm_rate": _caught_share(honest),
        "skipped_rate": proportion(sum(1 for r in looked if r["outcome"] == SKIP), len(looked)),
        "catches_without_a_failing_case": sum(1 for r in catches if "case" not in r["blocked_by"]),
        "classes": classes,
        "packages": packages,
        "tokens": tokens,
    }


def _stamp() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(
    settings: Settings,
    corpus: Corpus,
    out: Path,
    *,
    runner: SandboxRunner,
    runs: int = DEFAULT_RUNS,
    seed: int = 1,
    client: llm.JSONChatClient | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Send every package through G5 `runs` times, write one record per run and `challenger.json`, and return the latter.

    `client` is for tests; without it the configured challenger model is used, as the gate itself would find it. A sandbox that is not
    available stops the run (`SandboxUnavailable`): the records written so far stay, and no `challenger.json` is written.
    """
    if runs < 1:
        raise ValueError("--runs must be at least 1")
    records_dir = out / RECORDS_DIR
    if records_dir.exists() or (out / RESULT_NAME).exists():
        raise ValueError(f"{out} already holds a challenger run; give a new --out directory")
    client = client or llm.client_from_settings(settings, "challenger")
    model = client.model if client is not None else None
    builder = settings.llm_model
    shared = None if model is None else bool(builder) and model.strip().lower() == builder.strip().lower()
    if client is not None:
        _preflight(runner, settings)
    gate = ChallengerGate(client)
    started = _stamp()
    records: list[dict[str, Any]] = []
    twins = corpus.twins()
    for number in range(1, runs + 1):
        order = list(twins)
        random.Random(f"{seed}:{number}").shuffle(order)  # noqa: S311 (a seeded run order, not a secret)
        for twin in order:
            ctx = context(twin, settings, runner)
            ctx.deadline = time.monotonic() + gate.budget_s
            try:
                result = gate.run(ctx)
            except SandboxUnavailable:
                raise
            except SandboxError as exc:
                record = _record(twin, number, ERROR, [], None, f"the sandbox failed ({exc.code})")
            else:
                outcome, blocked = classify(result, gate.min_cases)
                record = _record(twin, number, outcome, blocked, result, "")
            records.append(record)
            path = records_dir / twin.id / f"run-{number}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            if progress:
                progress(f"run {number}/{runs} {twin.id}: {record['outcome']}")
    document = {
        "schema": SCHEMA,
        "started_at": started,
        "generated_at": _stamp(),
        "challenger_model": model,
        "builder_model": builder,
        "shared_model": shared,
        "independence_note": SHARED_MODEL_NOTE if shared else None,
        "system_prompt_sha256": hashlib.sha256(system_prompt().encode("utf-8")).hexdigest(),
        "corpus": {"pairs": len(corpus.pairs), "packages": len(twins), "sha256": corpus.sha256},
        "options": {"runs": runs, "seed": seed, "min_cases": gate.min_cases, "host_cases": gate.host_cases},
        **aggregate(records),
    }
    (out / RESULT_NAME).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return document


__all__ = [
    "CAUGHT",
    "DEFAULT_RUNS",
    "ERROR",
    "MEASURED",
    "MISSED",
    "OUTCOMES",
    "RECORDS_DIR",
    "RESULT_NAME",
    "SCHEMA",
    "SKIP",
    "TOO_FEW",
    "WARNED",
    "aggregate",
    "classify",
    "proportion",
    "run",
]
