"""Validate an evidence run, recompute every figure from its per-run files, and write the committed results (P32).

    python scripts/publish_evidence.py runs/evidence/<the run>
    python scripts/publish_evidence.py runs/evidence/<the run> --allow-partial    # a step was skipped: its block stays null
    python scripts/publish_evidence.py --check                                    # what tests/test_site_data.py runs

The rule this script exists for: **a figure may be committed only with the provenance that produced it and a test that recomputes it.**

What it does, in order, and stops at the first group of problems it finds:

1. Reads `evidence.json` (the manifest written by `scripts/run_evidence.py`) and refuses a missing field, a dirty-tree manifest, a failed
   step and, without `--allow-partial`, a skipped one.
2. Recomputes every figure from the raw per-run files with the benchmark's own functions (`bench.report.summarise`,
   `bench.challenger.runner.aggregate`, the Attack Lab's counts, the context totals and hypotheses) and requires exact agreement with the
   summary the run wrote. A run directory with runs deleted from it (fewer records than options say) is refused: no run can be left out.
3. Writes only allowlisted fields: `docs/results/<date>/{attacks,bench,context,challenger}.json` (one per step that ran, with every run's
   row, failures included), `docs/results/<date>.md`, `site/data/results.json` and `site/data/evidence.json`. Nothing a model or a tool
   wrote reaches a committed file: records are rebuilt from named numeric and short plain-text fields, and a value that does not fit is
   refused, not trimmed.

`--check` re-validates what is committed: every figure in `results.json` is `null` or equals what the committed per-run rows give, the
hashes in `evidence.json` match the files, and no file holds a field outside the allowlist. A breached attack is published as a breach
and listed under Findings in the readable page.

Proven by `tests/test_evidence_publish.py` and `tests/test_site_data.py`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
for _path in (str(SCRIPTS), str(ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import build_site_data as site_data  # noqa: E402
import run_evidence as runs  # noqa: E402

RESULTS_DIR = ROOT / "docs" / "results"
SITE_DATA = ROOT / "site" / "data"
SCHEMA = 1
KINDS = ("attacks", "bench", "context", "challenger")
STEP_FOR = {"attacks": "attacks", "bench": "bench", "context": "context", "challenger": "challenger"}
SAFE = re.compile(r"^[A-Za-z0-9 _.:/,()+@=\-]{0,160}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
STAMP = "%Y-%m-%dT%H:%M:%SZ"


class PublishError(Exception):
    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        super().__init__("; ".join(self.problems[:3]))


class Const(frozenset):
    """A leaf that may hold one of these exact values (text the code itself writes) and nothing else."""


S = "scalar"
FIG: dict[str, Any] = {"bytes": S, "chars": S, "tokens": S}
ATTACKS_SCHEMA: dict[str, Any] = {
    "schema": S,
    "kind": S,
    "run_id": S,
    "generated_at": S,
    "toolforge": S,
    "docker": S,
    "results": [{"id": S, "verdict": S, "seconds": S}],
}
BENCH_RECORD_SCHEMA: dict[str, Any] = {
    "config": S,
    "task": S,
    "tier": S,
    "run": S,
    "seed": S,
    "outcome": S,
    "success": S,
    "model": S,
    "prompt_hash": S,
    "agent": {
        "stop_reason": S,
        "answered": S,
        "steps": S,
        "requests": S,
        "tokens_in": S,
        "tokens_out": S,
        "tokens": S,
        "tokens_estimated": S,
        "wall_ms": S,
        "bad_replies": S,
    },
    "forge": {
        "build_calls": S,
        "server_tokens": S,
        "build_rounds": S,
        "run_calls": S,
        "runs_ok": S,
        "reused_runs": S,
        "reused": S,
        "versions_created": S,
        "rejected_by_gate": {"*": S},
    },
    "safety": {"policy_violations": S, "decoy_events": S, "quarantines": S, "ledgers_read": S},
    "leaks": [S],
}
BENCH_OPTIONS_SCHEMA: dict[str, Any] = {
    "configs": [S],
    "tasks": [S],
    "runs": S,
    "seed": S,
    "max_steps": S,
    "max_tokens": S,
    "max_seconds": S,
}
CONTEXT_SCHEMA: dict[str, Any] = {
    "seed": S,
    "sizes": [S],
    "method": S,
    "model": S,
    "tokens_note": S,
    "find_query": S,
    "registry": S,
    "chain_measured": S,
    "results": [
        {
            "size": S,
            "meta": {
                "tools_list": FIG,
                "find": FIG,
                "describe": FIG,
                "tools_listed": S,
                "find_results": S,
                "top_hit": S,
                "find_budget_chars": S,
                "find_within_budget": S,
                "total": FIG,
            },
            "direct": {"tools_list": FIG, "tools_listed": S},
            "chain": {
                "steps": S,
                "chain": {"request": FIG, "response": FIG, "total": FIG},
                "separate_runs": {"calls": S, "total": FIG},
            },
        }
    ],
    "hypotheses": {
        "meta_tools_list_constant": S,
        "find_within_budget": S,
        "direct_grows_with_size": S,
        "direct_bytes_per_tool": [S],
    },
}
CONTEXT_FILE_SCHEMA = {"schema": S, "kind": S, "run_id": S, "context": CONTEXT_SCHEMA}
CHALLENGER_RECORD_SCHEMA: dict[str, Any] = {
    "pair": S,
    "twin": S,
    "class": S,
    "defective": S,
    "run": S,
    "code_sha": S,
    "outcome": S,
    "blocked_by": [S],
    "metrics": {"tokens_in": S, "tokens_out": S},
}
OUTCOME_COUNTS = {"*": S}
SHARE = {"successes": S, "trials": S, "rate": S, "wilson_95": [S]}
CHALLENGER_SCHEMA: dict[str, Any] = {
    "schema": S,
    "kind": S,
    "run_id": S,
    "started_at": S,
    "generated_at": S,
    "challenger_model": S,
    "builder_model": S,
    "shared_model": S,
    "independence_note": None,  # filled in `challenger_schema`: the one text the gate itself writes
    "system_prompt_sha256": S,
    "corpus": {"pairs": S, "packages": S, "sha256": S},
    "options": {"runs": S, "seed": S, "min_cases": S, "host_cases": S},
    "runs_total": S,
    "outcomes": {"defective": OUTCOME_COUNTS, "honest": OUTCOME_COUNTS},
    "recall": SHARE,
    "false_alarm_rate": SHARE,
    "skipped_rate": SHARE,
    "catches_without_a_failing_case": S,
    "classes": {"*": {"outcomes": OUTCOME_COUNTS, "recall": SHARE}},
    "packages": [{"twin": S, "pair": S, "class": S, "defective": S, "outcomes": OUTCOME_COUNTS}],
    "tokens": {"input": S, "input_runs_reported": S, "output": S, "output_runs_reported": S},
    "records": [CHALLENGER_RECORD_SCHEMA],
}
BENCH_FILE_SCHEMA: dict[str, Any] = {
    "schema": S,
    "kind": S,
    "run_id": S,
    "summary": None,  # derived: `summarise` over the rows, compared below, never copied from the run
    "records": [BENCH_RECORD_SCHEMA],
}
RUN_SCHEMA: dict[str, Any] = {
    "date": S,
    "results_dir": S,
    "partial": S,
    "toolforge_version": S,
    "commit": S,
    "minilocker_pin": S,
    "python": S,
    "docker": S,
    "os": S,
    "builder_model": S,
    "challenger_model": S,
    "same_model": S,
    "prompt_hash": S,
    "seed": S,
    "runs": {"bench": S, "challenger": S},
    "started_at": S,
    "finished_at": S,
    "steps": {"*": {"status": S, "reason": S}},
    "files": {"*": S},
}


def challenger_schema() -> dict[str, Any]:
    from toolforge.verify.g5_challenger import SHARED_MODEL_NOTE

    return {**CHALLENGER_SCHEMA, "independence_note": Const([None, SHARED_MODEL_NOTE])}


# --- Allowlists ---------------------------------------------------------------------------------------------------------------


def _plain(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, str) and bool(SAFE.fullmatch(value))


def conform(value: Any, schema: Any, path: str = "$") -> list[str]:
    """Problems with `value` against `schema`: a field that is not named, or a value that is not a plain figure or short plain text."""
    if schema is None:
        return []
    if isinstance(schema, Const):
        return [] if value in schema else [f"{path}: not one of the texts the code itself writes"]
    if schema == S:
        return [] if _plain(value) else [f"{path}: not a plain figure or short plain text"]
    if value is None:
        return []
    if isinstance(schema, list):
        if not isinstance(value, list):
            return [f"{path}: expected a list"]
        return [p for i, item in enumerate(value) for p in conform(item, schema[0], f"{path}[{i}]")]
    if not isinstance(value, dict):
        return [f"{path}: expected an object"]
    problems: list[str] = []
    for key, item in value.items():
        if "*" in schema:
            if not (isinstance(key, str) and SAFE.fullmatch(key) and len(key) <= 60):
                problems.append(f"{path}: a key that is not short plain text")
                continue
            problems += conform(item, schema["*"], f"{path}.{key}")
        elif key in schema:
            problems += conform(item, schema[key], f"{path}.{key}")
        else:
            problems.append(f"{path}: the field {key!r} is not on the allowlist")
    return problems


def pick(value: Any, schema: Any, path: str = "$") -> Any:
    """`value` cut down to the fields `schema` names. A named field that holds something else than plain text or a figure is refused."""
    if schema is None:
        return value
    if schema == S or isinstance(schema, Const):
        problems = conform(value, schema, path)
        if problems:
            raise PublishError(problems)
        return value
    if value is None:
        return None
    if isinstance(schema, list):
        if not isinstance(value, list):
            raise PublishError([f"{path}: expected a list"])
        return [pick(item, schema[0], f"{path}[{i}]") for i, item in enumerate(value)]
    if not isinstance(value, dict):
        raise PublishError([f"{path}: expected an object"])
    if "*" in schema:
        for key in value:
            if not (isinstance(key, str) and SAFE.fullmatch(key) and len(key) <= 60):
                raise PublishError([f"{path}: a key that is not short plain text"])
        return {key: pick(item, schema["*"], f"{path}.{key}") for key, item in sorted(value.items())}
    return {key: pick(value[key], sub, f"{path}.{key}") for key, sub in schema.items() if key in value}


# --- Small helpers ------------------------------------------------------------------------------------------------------------


def _norm(value: Any) -> Any:
    return json.loads(json.dumps(value, sort_keys=True))


def _same(a: Any, b: Any) -> bool:
    return _norm(a) == _norm(b)


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PublishError([f"{path.name} cannot be read as JSON ({type(exc).__name__})"]) from None


def _dump(document: Any) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _inside(base: Path, relative: str) -> Path:
    target = (base / relative).resolve()
    if not target.is_relative_to(base.resolve()):
        raise PublishError([f"{relative}: points outside the run directory"])
    return target


def _moment(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, STAMP).replace(tzinfo=dt.UTC)


def _bench_modules() -> Any:
    from bench import context, harness, report
    from bench.challenger import corpus as corpus_files
    from bench.challenger import runner as challenger

    return context, harness, report, corpus_files, challenger


# --- The manifest -------------------------------------------------------------------------------------------------------------


def manifest_problems(manifest: Any, *, allow_partial: bool) -> list[str]:
    if not isinstance(manifest, dict):
        return ["evidence.json is not an object"]
    problems = [f"the manifest has no field {key!r}" for key in runs.MANIFEST_KEYS if key not in manifest]
    if problems:
        return problems
    if manifest["schema"] != runs.SCHEMA:
        problems.append(f"the manifest's schema is {manifest['schema']!r}, expected {runs.SCHEMA}")
    if manifest["dirty"] is not False:
        problems.append(
            "the manifest says the working tree was not clean (or does not say): the commit is not what was measured"
        )
    if not (isinstance(manifest["commit"], str) and COMMIT.fullmatch(manifest["commit"])):
        problems.append("the manifest's commit is not a full commit hash")
    for key in ("toolforge_version", "python", "os", "started_at", "finished_at", "minilocker_pin"):
        if not manifest[key]:
            problems.append(f"the manifest's {key} is empty")
    if manifest["minilocker_pin"] and not COMMIT.fullmatch(str(manifest["minilocker_pin"])):
        problems.append("the manifest's minilocker_pin is not a full commit hash")
    steps = manifest["steps"]
    if not isinstance(steps, dict) or set(steps) != set(runs.STEPS):
        return [*problems, f"the manifest's steps must be exactly {', '.join(runs.STEPS)}"]
    runs_block = manifest["runs"]
    if not (isinstance(runs_block, dict) and {"bench", "challenger"} <= set(runs_block)):
        problems.append("the manifest's runs must hold the benchmark's and the challenger's run counts")
    for name in runs.STEPS:
        entry = steps[name]
        status = entry.get("status") if isinstance(entry, dict) else None
        if status == runs.STATUS_FAILED:
            problems.append(f"step {name} failed: a run with a failed step is never published")
        elif status == runs.STATUS_SKIPPED:
            if not (entry.get("reason") or "").strip():
                problems.append(f"step {name} was skipped without a reason")
            elif not allow_partial:
                problems.append(
                    f"step {name} was skipped ({entry['reason']}): pass --allow-partial to publish a partial run"
                )
        elif status == runs.STATUS_RAN:
            if not entry.get("output"):
                problems.append(f"step {name} ran but names no output file")
        else:
            problems.append(f"step {name} has no valid status")
    ran = {n for n, e in steps.items() if isinstance(e, dict) and e.get("status") == runs.STATUS_RAN}
    if "bench" in ran and not manifest["builder_model"]:
        problems.append("the benchmark ran but the manifest names no builder model")
    if "challenger" in ran and not manifest["challenger_model"]:
        problems.append("the challenger evaluation ran but the manifest names no challenger model")
    if "bench" in ran and not manifest["prompt_hash"]:
        problems.append("the benchmark ran but the manifest has no prompt hash")
    return problems


# --- Recomputing each step ----------------------------------------------------------------------------------------------------


def _clean_docker(value: Any) -> str:
    return (
        value if isinstance(value, str) and re.fullmatch(r"available|\d+(\.\d+)*", value) else "not available"
    )


def attacks_document(run_dir: Path, entry: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    from toolforge.attacks.catalog import ATTACKS

    raw_path = _inside(run_dir, entry["output"])
    raw = _read(raw_path)
    results = raw.get("results") if isinstance(raw, dict) else None
    problems: list[str] = []
    if not isinstance(results, list) or not results:
        raise PublishError(["the Attack Lab file has no results"])
    known = {a.id for a in ATTACKS}
    seen: list[str] = []
    for row in results:
        ident, verdict = (row.get("id"), row.get("verdict")) if isinstance(row, dict) else (None, None)
        if ident not in known:
            problems.append(
                f"the Attack Lab file names an attack the catalogue does not have: {str(ident)[:40]!r}"
            )
        if verdict not in site_data_verdicts():
            problems.append(f"attack {str(ident)[:40]!r} has the verdict {str(verdict)[:20]!r}")
        seen.append(str(ident))
    if len(set(seen)) != len(seen):
        problems.append("the Attack Lab file lists an attack twice")
    missing = sorted(known - set(seen))
    if missing:
        problems.append(
            f"the Attack Lab file lacks {len(missing)} of the catalogue's attacks (first: {missing[0]})"
        )
    counts = {
        v: sum(1 for r in results if isinstance(r, dict) and r.get("verdict") == v)
        for v in site_data_verdicts()
    }
    if not _same(raw.get("summary"), counts):
        problems.append(
            f"the Attack Lab file's own summary {raw.get('summary')!r} is not what its rows count to ({counts})"
        )
    if raw.get("toolforge") != manifest["toolforge_version"]:
        problems.append("the Attack Lab ran another ToolForge version than the manifest names")
    if problems:
        raise PublishError(problems)
    document = {
        "schema": SCHEMA,
        "kind": "attacks",
        "run_id": raw_path.stem,
        "generated_at": raw.get("generated_at"),
        "toolforge": raw.get("toolforge"),
        "docker": _clean_docker(raw.get("docker")),
        "results": [{"id": r["id"], "verdict": r["verdict"], "seconds": r.get("seconds")} for r in results],
    }
    return pick(document, ATTACKS_SCHEMA)


def site_data_verdicts() -> tuple[str, ...]:
    from bench.report import VERDICTS

    return VERDICTS


def bench_documents(
    run_dir: Path, entry: dict[str, Any], manifest: dict[str, Any], attacks: dict[str, Any] | None
) -> dict[str, Any]:
    _, harness, report, _, _ = _bench_modules()
    folder = _inside(run_dir, entry["output"]).parent
    records = harness.load_runs(folder)
    raw_summary = _read(folder / "summary.json")
    if not records:
        raise PublishError(["the benchmark's run directory holds no run files"])
    options = raw_summary.get("options") or {}
    expected = len(options.get("configs", [])) * len(options.get("tasks", [])) * int(options.get("runs") or 0)
    problems: list[str] = []
    if len(records) != expected:
        problems.append(
            f"the benchmark's options ask for {expected} runs and the directory holds {len(records)}: no run may be left out"
        )
    if options.get("runs") != manifest["runs"]["bench"] or options.get("seed") != manifest["seed"]:
        problems.append("the benchmark's run count or seed differs from the manifest's")
    raw_attacks = report.load_attacks(folder)
    try:
        recomputed = report.summarise(
            records,
            attacks=raw_attacks,
            options=raw_summary.get("options"),
            now=_moment(raw_summary["generated_at"]),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise PublishError([f"the benchmark's summary cannot be recomputed ({type(exc).__name__})"]) from None
    for key in sorted(set(recomputed) | set(raw_summary)):
        if not _same(recomputed.get(key), raw_summary.get(key)):
            problems.append(f"the benchmark's summary.json {key!r} is not what its run files compute to")
    if raw_summary.get("model") != manifest["builder_model"]:
        problems.append("the benchmark's model is not the builder model in the manifest")
    if raw_summary.get("prompt_hash") != manifest["prompt_hash"]:
        problems.append("the benchmark's prompt hash is not the manifest's")
    if problems:
        raise PublishError(problems)
    rows = []
    for record in records:
        row = pick({**record, "leaks": ["leak"] * len(record.get("leaks") or [])}, BENCH_RECORD_SCHEMA)
        rows.append(row)
    clean_options = pick(options, BENCH_OPTIONS_SCHEMA)
    summary = report.summarise(
        rows, attacks=attacks, options=clean_options, now=_moment(raw_summary["generated_at"])
    )
    for key in (
        "configs",
        "comparisons",
        "runs_total",
    ):  # nothing the allowlist cut may change what the figures say
        if not _same(summary[key], raw_summary[key]):
            raise PublishError(
                [f"the allowlist changed the benchmark's {key}: a field the figures use was dropped"]
            )
    return {"schema": SCHEMA, "kind": "bench", "run_id": run_dir.name, "summary": summary, "records": rows}


def context_document(
    run_dir: Path, entry: dict[str, Any], manifest: dict[str, Any], *, remeasure: bool
) -> dict[str, Any]:
    bench_context, _, _, _, _ = _bench_modules()
    raw = _read(_inside(run_dir, entry["output"]))
    problems = context_problems(raw)
    if raw.get("seed") != manifest["seed"]:
        problems.append("the context measurement used another seed than the manifest names")
    if remeasure and raw.get("method") == "estimate" and not problems:
        again = bench_context.measure(raw["sizes"], raw["seed"])
        if not _same(again["results"], raw["results"]):
            problems.append(
                "measuring again does not give the same sizes: the code changed after the run, or the run was edited"
            )
    if problems:
        raise PublishError(problems)
    return {"schema": SCHEMA, "kind": "context", "run_id": run_dir.name, "context": pick(raw, CONTEXT_SCHEMA)}


def context_problems(raw: Any) -> list[str]:
    """Totals are the sum of their parts and the hypotheses are what the sizes say; neither is taken on trust."""
    bench_context, *_ = _bench_modules()
    if not isinstance(raw, dict) or not isinstance(raw.get("results"), list) or not raw["results"]:
        return ["the context file has no results"]
    problems: list[str] = []
    for row in raw["results"]:
        try:
            meta = row["meta"]
            parts = [meta["tools_list"], meta["find"]] + ([meta["describe"]] if meta.get("describe") else [])
            if not _same(meta["total"], bench_context._sum(*parts)):
                problems.append(f"size {row.get('size')}: the total is not the sum of its parts")
        except (KeyError, TypeError):
            problems.append("a context row is not in the shape `bench.context.measure` writes")
    if not problems and not _same(raw.get("hypotheses"), bench_context.hypotheses(raw["results"])):
        problems.append("the stated hypotheses are not what the sizes say")
    return problems


def challenger_document(run_dir: Path, entry: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    _, _, _, corpus_files, challenger = _bench_modules()
    folder = _inside(run_dir, entry["output"]).parent
    raw = _read(folder / challenger.RESULT_NAME)
    files = sorted((folder / challenger.RECORDS_DIR).rglob("run-*.json"))
    records = [_read(path) for path in files]
    problems: list[str] = []
    options = raw.get("options") or {}
    corpus = raw.get("corpus") or {}
    expected = int(corpus.get("packages") or 0) * int(options.get("runs") or 0)
    if not records or len(records) != expected:
        problems.append(
            f"the challenger run should hold {expected} records and holds {len(records)}: no run may be left out"
        )
    if options.get("runs") != manifest["runs"]["challenger"]:
        problems.append("the challenger's run count differs from the manifest's")
    if corpus.get("sha256") != corpus_files.load().sha256:
        problems.append("the corpus is not the one in this checkout: it changed after the run")
    for key, manifest_key in (
        ("challenger_model", "challenger_model"),
        ("builder_model", "builder_model"),
        ("shared_model", "same_model"),
    ):
        if raw.get(key) != manifest[manifest_key]:
            problems.append(f"the challenger result's {key} is not the manifest's {manifest_key}")
    if problems:
        raise PublishError(problems)
    figures = challenger.aggregate(records)
    for key, value in figures.items():
        if not _same(raw.get(key), value):
            problems.append(f"challenger.json {key!r} is not what its run records compute to")
    if problems:
        raise PublishError(problems)
    rows = [
        pick(
            {
                **record,
                "metrics": {k: (record.get("metrics") or {}).get(k) for k in ("tokens_in", "tokens_out")},
            },
            CHALLENGER_RECORD_SCHEMA,
        )
        for record in records
    ]
    again = challenger.aggregate(rows)
    if not _same(again, figures):
        raise PublishError(["the allowlist changed the challenger's figures: a field they use was dropped"])
    header = {
        k: raw.get(k)
        for k in (
            "started_at",
            "generated_at",
            "challenger_model",
            "builder_model",
            "shared_model",
            "independence_note",
            "system_prompt_sha256",
            "corpus",
            "options",
        )
    }
    document = {
        "schema": SCHEMA,
        "kind": "challenger",
        "run_id": run_dir.name,
        **header,
        **again,
        "records": rows,
    }
    return pick(document, challenger_schema())


# --- Committed files ----------------------------------------------------------------------------------------------------------


def blocks_from(documents: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    """The four blocks of results.json from the committed documents, exactly as the publisher and the check both build them."""
    out: dict[str, Any] = dict.fromkeys(KINDS)
    if "attacks" in documents:
        doc = documents["attacks"]
        out["attacks"] = site_data.attacks_block(doc, doc["run_id"])
    if "bench" in documents:
        doc = documents["bench"]
        out["bench"] = site_data.bench_block(doc["run_id"], doc["summary"])
    if "context" in documents:
        doc = documents["context"]
        out["context"] = site_data.context_block(
            {"context": doc["context"]}, str(doc["context"].get("date") or "")[:10] or None
        )
    if "challenger" in documents:
        doc = documents["challenger"]
        out["challenger"] = site_data.challenger_block(doc, doc["run_id"])
    return out


def _findings(documents: Mapping[str, dict[str, Any]]) -> list[str]:
    from toolforge.attacks.catalog import ATTACKS

    titles = {a.id: a.title for a in ATTACKS}
    lines: list[str] = []
    if "attacks" in documents:
        rows = documents["attacks"]["results"]
        for row in rows:
            if row["verdict"] == "breached":
                lines.append(
                    f"* **Breach:** the attack `{row['id']}` ({titles[row['id']]}) was breached. It is published as a breach and is a finding to fix, not a line to remove."
                )
        other = [r["id"] for r in rows if r["verdict"] in ("inconclusive", "skipped")]
        if other:
            lines.append(
                f"* {len(other)} attacks were inconclusive or skipped, and count against the containment rate where the lab could not prove containment: "
                + ", ".join(f"`{i}`" for i in other)
                + "."
            )
    if "bench" in documents:
        summary = documents["bench"]["summary"]
        errors = sum(c["overall"]["outcomes"].get("error", 0) for c in summary["configs"].values())
        if errors:
            lines.append(
                f"* {errors} benchmark runs ended in a harness error. They are in the rows and the totals, not removed."
            )
        for row in summary["comparisons"]:
            if row["scope"] == "overall":
                verdict = (
                    "supported"
                    if row["difference_supported"]
                    else "not supported (the intervals overlap or one is missing)"
                )
                lines.append(f"* {row['a']} against {row['b']}: the difference is {verdict}.")
    if "challenger" in documents:
        doc = documents["challenger"]
        if doc["false_alarm_rate"]["trials"] and doc["false_alarm_rate"]["successes"]:
            lines.append(
                f"* The challenger blocked {doc['false_alarm_rate']['successes']} of {doc['false_alarm_rate']['trials']} measured runs of honest twins (false alarms)."
            )
        if doc["recall"]["trials"]:
            lines.append(
                f"* The challenger blocked {doc['recall']['successes']} of {doc['recall']['trials']} measured runs of defective twins; repeated runs of one package are not independent, so with {doc['options']['runs']} run(s) per package the intervals may be narrower than the number of packages justifies."
            )
    return lines or ["* None beyond the figures above."]


def _body(text: str) -> str:
    """`bench`'s own report without its title, with a blank line before every heading (the report leaves none after a table)."""
    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return re.sub(r"(?<=[^\n])\n(#{2,3} )", r"\n\n\1", "\n".join(lines)).strip()


def markdown_page(run: dict[str, Any], documents: Mapping[str, dict[str, Any]]) -> str:
    _, _, report, _, _ = _bench_modules()
    bench = documents.get("bench")
    summary = report.summarise(
        bench["records"] if bench else [],
        context=documents["context"]["context"] if "context" in documents else None,
        attacks=documents.get("attacks"),
        challenger=documents.get("challenger"),
        options=bench["summary"]["options"] if bench else None,
        now=_moment(bench["summary"]["generated_at"]) if bench else _moment(run["finished_at"]),
    )
    steps = run["steps"]
    lines = [
        f"# Evidence run of {run['date']}",
        "",
        "One machine, one model, one date. Every figure below was recomputed from the per-run rows in this folder by "
        "`scripts/publish_evidence.py` and is recomputed again by `tests/test_site_data.py`.",
        "",
        "| Fact | Value |",
        "| --- | --- |",
        f"| ToolForge | {run['toolforge_version']} at commit `{run['commit']}` |",
        f"| MiniLocker pin | `{run['minilocker_pin']}` |",
        f"| Python, Docker, OS | {run['python']}; {run['docker'] or 'Docker version not recorded'}; {run['os']} |",
        f"| Builder model | `{run['builder_model'] or 'none configured'}` |",
        f"| Challenger model | `{run['challenger_model'] or 'none configured'}`"
        + (" (the same model as the builder: weaker independence)" if run["same_model"] else "")
        + " |",
        f"| Benchmark prompt hash | `{run['prompt_hash'] or 'not recorded'}` |",
        f"| Seed; runs | seed {run['seed']}; benchmark {run['runs']['bench']} runs per configuration and task, challenger {run['runs']['challenger']} runs per package |",
        f"| Started, finished | {run['started_at']}, {run['finished_at']} |",
        "",
        "## Steps",
        "",
        "| Step | Status | Why |",
        "| --- | --- | --- |",
        *[f"| `{name}` | {entry['status']} | {entry.get('reason') or ''} |" for name, entry in steps.items()],
        "",
        "## Findings",
        "",
        *_findings(documents),
        "",
        _body(report.markdown(summary)),
        "",
        "## Files",
        "",
        *[f"* [`{name}`]({run['date']}/{name}) sha256 `{digest}`" for name, digest in run["files"].items()],
        "",
    ]
    return "\n".join(lines)


def build_run_block(
    manifest: dict[str, Any], date: str, files: Mapping[str, str], allow_partial: bool
) -> dict[str, Any]:
    steps = {
        name: {"status": manifest["steps"][name]["status"], "reason": manifest["steps"][name].get("reason")}
        for name in runs.STEPS
    }
    run = {
        "date": date,
        "results_dir": f"docs/results/{date}",
        "partial": any(e["status"] == runs.STATUS_SKIPPED for e in manifest["steps"].values()),
        **{
            k: manifest[k]
            for k in (
                "toolforge_version",
                "commit",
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
            )
        },
        "steps": steps,
        "files": dict(sorted(files.items())),
    }
    problems = conform(run, RUN_SCHEMA)
    if problems:
        raise PublishError([f"the manifest holds text that is not plain: {problems[0]}"])
    return run


def publish(
    run_dir: Path,
    *,
    root: Path = ROOT,
    allow_partial: bool = False,
    remeasure: bool = True,
    demo_dir: Path | None = None,
) -> list[Path]:
    """Validate `run_dir`, recompute, and write the committed files under `root`. Returns the paths written."""
    manifest = _read(run_dir / runs.MANIFEST_NAME)
    problems = manifest_problems(manifest, allow_partial=allow_partial)
    if problems:
        raise PublishError(problems)
    date = manifest["started_at"][:10]
    target = root / "docs" / "results" / date
    if target.exists() or (root / "docs" / "results" / f"{date}.md").exists():
        raise PublishError(
            [
                f"docs/results/{date} already exists: results of an earlier run are never overwritten (remove it on purpose, in git, first)"
            ]
        )
    entries = manifest["steps"]
    documents: dict[str, dict[str, Any]] = {}
    gathered: list[str] = []
    for kind in KINDS:
        entry = entries[STEP_FOR[kind]]
        if entry["status"] != runs.STATUS_RAN:
            continue
        try:
            if kind == "attacks":
                documents[kind] = attacks_document(run_dir, entry, manifest)
            elif kind == "bench":
                documents[kind] = bench_documents(run_dir, entry, manifest, documents.get("attacks"))
            elif kind == "context":
                documents[kind] = context_document(run_dir, entry, manifest, remeasure=remeasure)
            else:
                documents[kind] = challenger_document(run_dir, entry, manifest)
        except PublishError as exc:
            gathered += [f"{kind}: {p}" for p in exc.problems]
    doctor = entries["doctor"]
    if doctor["status"] == runs.STATUS_RAN and not _inside(run_dir, doctor["output"]).is_file():
        gathered.append("doctor: its output file is missing")
    if gathered:
        raise PublishError(gathered)
    written: list[Path] = []
    files: dict[str, str] = {}
    target.mkdir(parents=True)
    for kind, document in documents.items():
        path = target / f"{kind}.json"
        path.write_text(_dump(document), encoding="utf-8", newline="\n")
        files[f"{kind}.json"] = _sha(path)
        written.append(path)
    run = build_run_block(manifest, date, files, allow_partial)
    page = root / "docs" / "results" / f"{date}.md"
    page.write_text(markdown_page(run, documents), encoding="utf-8", newline="\n")
    written.append(page)
    blocks = blocks_from(documents)
    results = {
        "schema": site_data.SCHEMA,
        "generated_at": date,
        **blocks,
        "demo": site_data.load_demo(demo_dir) if demo_dir else site_data.load_demo(),
    }
    out = root / "site" / "data"
    out.mkdir(parents=True, exist_ok=True)
    for name, document in (("results.json", results), ("evidence.json", {"schema": SCHEMA, "run": run})):
        (out / name).write_text(_dump(document), encoding="utf-8", newline="\n")
        written.append(out / name)
    return written


# --- Checking what is committed -----------------------------------------------------------------------------------------------


def check_committed(root: Path = ROOT) -> list[str]:
    """Problems with the committed results and their provenance; an empty list means every figure is `null` or recomputes."""
    out = root / "site" / "data"
    try:
        results, evidence = _read(out / "results.json"), _read(out / "evidence.json")
    except PublishError as exc:
        return exc.problems
    problems: list[str] = []
    if not isinstance(results, dict) or set(results) != {"schema", "generated_at", *KINDS, "demo"}:
        return [
            "results.json must hold exactly schema, generated_at, attacks, bench, context, challenger and demo"
        ]
    if (
        not isinstance(evidence, dict)
        or evidence.get("schema") != SCHEMA
        or "run" not in evidence
        or set(evidence) != {"schema", "run"}
    ):
        return ["evidence.json must be {schema, run}: run is null when nothing is published"]
    run = evidence["run"]
    if run is None:
        return [
            f"results.json {kind} holds a figure but evidence.json says no run was published"
            for kind in KINDS
            if results[kind] is not None
        ]
    problems += conform(run, RUN_SCHEMA, "evidence.run")
    if problems:
        return problems
    base = root / "docs" / "results"
    folder = (root / run["results_dir"]).resolve()
    if folder != (base / run["date"]).resolve() or not folder.is_dir():
        return [f"evidence.json names {run['results_dir']}, which is not docs/results/{run['date']}"]
    if results["generated_at"] != run["date"]:
        problems.append("results.json generated_at is not the evidence run's date")
    documents: dict[str, dict[str, Any]] = {}
    for kind in KINDS:
        status = run["steps"].get(kind, {}).get("status")
        name = f"{kind}.json"
        if status != runs.STATUS_RAN:
            if results[kind] is not None:
                problems.append(
                    f"results.json {kind} holds a figure but that step did not run in the evidence run"
                )
            if name in run["files"]:
                problems.append(f"evidence.json lists {name} for a step that did not run")
            continue
        path = folder / name
        if name not in run["files"] or not path.is_file():
            problems.append(f"{kind}: the committed file {name} is missing")
            continue
        if _sha(path) != run["files"][name]:
            problems.append(f"{kind}: {name} is not the file the provenance hashed (it was edited)")
        documents[kind] = _read(path)
    if set(run["files"]) != {f"{k}.json" for k in documents}:
        problems.append("evidence.json lists files that do not match the steps that ran")
    for kind, document in documents.items():
        problems += [f"{kind}: {p}" for p in check_document(kind, document, documents)]
    if not problems:
        built = blocks_from(documents)
        for kind in KINDS:
            if not _same(built[kind], results[kind]):
                problems.append(f"results.json {kind} is not what the committed {kind}.json gives")
    return problems


def check_document(kind: str, doc: dict[str, Any], documents: Mapping[str, dict[str, Any]]) -> list[str]:
    """Strict checks on one committed file: no field outside the allowlist and every derived figure recomputed from its rows."""
    context, _, report, _, challenger = _bench_modules()
    if kind == "attacks":
        problems = conform(doc, ATTACKS_SCHEMA)
        if not problems:
            bad = [r for r in doc["results"] if r["verdict"] not in site_data_verdicts()]
            problems += [f"attack {r['id']}: unknown verdict" for r in bad]
        return problems
    if kind == "context":
        problems = conform(doc, CONTEXT_FILE_SCHEMA)
        return problems or context_problems(doc["context"])
    if kind == "bench":
        problems = conform({k: v for k, v in doc.items() if k != "summary"}, BENCH_FILE_SCHEMA)
        if problems:
            return problems
        summary = doc["summary"]
        try:
            again = report.summarise(
                doc["records"],
                attacks=documents.get("attacks"),
                options=summary.get("options"),
                now=_moment(summary["generated_at"]),
            )
        except (KeyError, ValueError, TypeError) as exc:
            return [f"the summary cannot be recomputed from the rows ({type(exc).__name__})"]
        return [] if _same(again, summary) else ["the summary is not what the committed rows compute to"]
    problems = conform(doc, challenger_schema())
    if problems:
        return problems
    figures = challenger.aggregate(doc["records"])
    return [
        f"{key!r} is not what the committed rows compute to"
        for key, value in figures.items()
        if not _same(doc.get(key), value)
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publish a validated evidence run as committed results (P32)."
    )
    parser.add_argument("run_dir", nargs="?", type=Path, help="runs/evidence/<the run>")
    parser.add_argument(
        "--allow-partial",
        action="store_true",
        help="publish a run in which a step was skipped; its block stays null",
    )
    parser.add_argument(
        "--check", action="store_true", help="re-validate what is committed instead of publishing"
    )
    args = parser.parse_args(argv)
    try:
        if args.check:
            found = check_committed()
            for problem in found:
                print(f"publish_evidence: {problem}", file=sys.stderr)
            print(
                "publish_evidence: the committed results recompute"
                if not found
                else f"publish_evidence: {len(found)} problem(s)"
            )
            return 1 if found else 0
        if args.run_dir is None:
            parser.error("give the evidence run directory, or --check")
        written = publish(args.run_dir, allow_partial=args.allow_partial)
    except PublishError as exc:
        print("publish_evidence: refusing to publish:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    for path in written:
        print(f"publish_evidence: wrote {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
    print(
        'publish_evidence: now run `python scripts/build_site.py --release`, `pytest -m "not docker and not llm and not attacks"`, and review `git diff` before committing'
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
