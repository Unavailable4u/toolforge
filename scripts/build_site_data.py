"""Write `site/data/results.json`: the only numbers the website may show (P19, P32).

    python scripts/build_site_data.py                      # reads runs/ and demo/recordings/main/, writes site/data/results.json
    python scripts/build_site_data.py --runs DIR --out FILE --generated-at 2026-11-28

It reads, newest first and never anything else:

* `runs/attacks/attacks-*.json`          the Attack Lab (P15, `toolforge attacks run --json`)
* `runs/bench/*/summary.json`            the benchmark (P16, `python -m bench`) and its context figures
* `runs/challenger/*/challenger.json`    gate G5 against planted defects (P28, `python -m bench challenger`)
* `demo/recordings/main/recording.json`  metadata of the recorded demo (P18)

**This is for previewing a local run, not for committing figures.** A figure may be committed only with the provenance that produced it:
`scripts/publish_evidence.py` writes the committed `site/data/results.json` and `site/data/evidence.json` from a validated evidence run
(`scripts/run_evidence.py`), and `tests/test_site_data.py` recomputes every committed figure. A `results.json` written by this script from
local runs fails that test, on purpose. The block makers below (`attacks_block`, `bench_block`, `context_block`, `challenger_block`) are
shared with the publisher, so a preview and a publication shape their figures alike.

A source that is missing, unreadable or not in the shape this script knows becomes `null` and the page draws its hatched "Not measured
yet" state. A number is never replaced by zero. Only the standard library is needed to run it; when the repository's own `demo.recording`
can be imported, the recording is validated with it before its metadata is used.

Proven by `tests/test_site_data.py`.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RUNS = ROOT / "runs"
DEFAULT_OUT = ROOT / "site" / "data" / "results.json"
DEMO_DIR = ROOT / "demo" / "recordings" / "main"
SCHEMA = 1
CONFIG_ORDER = ("baseline", "forge_cold", "forge_warm")
RATE_KEYS = ("runs", "successes", "success_rate", "wilson_95", "not_measured")
BLOCKS = ("attacks", "bench", "context", "challenger", "demo")


def _read_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _newest(paths: list[Path]) -> list[Path]:
    """Newest first. The names carry a UTC timestamp, so a name sort is a time sort and needs no clock."""
    return sorted(paths, key=lambda p: p.as_posix(), reverse=True)


def _number(value: Any) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _rates(block: Any) -> dict[str, Any] | None:
    """The figures of one success block, kept as the run wrote them (`None` stays `None`)."""
    if not isinstance(block, dict) or _number(block.get("runs")) is None:
        return None
    return {key: block.get(key) for key in RATE_KEYS}


# --- Attack Lab ---------------------------------------------------------------------------------------------------------------


def attacks_block(doc: Any, run_id: str) -> dict[str, Any] | None:
    """The `attacks` block of results.json from one Attack Lab document; `None` when it is not in the shape this script knows."""
    results = doc.get("results") if isinstance(doc, dict) else None
    if not isinstance(results, list) or not results:
        return None
    per_attack: dict[str, str] = {}
    for row in results:
        if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("verdict"), str):
            per_attack[row["id"]] = row["verdict"]
    if len(per_attack) != len(results):
        return None
    counts = {v: sum(1 for x in per_attack.values() if x == v) for v in set(per_attack.values())}
    return {
        "containment": _containment(counts),
        "run_id": run_id,
        "generated_at": doc.get("generated_at"),
        "toolforge": doc.get("toolforge"),
        "docker": doc.get("docker"),
        "contained": counts.get("contained", 0),
        "breached": counts.get("breached", 0),
        "inconclusive": counts.get("inconclusive", 0),
        "skipped": counts.get("skipped", 0),
        "total": len(per_attack),
        "per_attack": dict(sorted(per_attack.items())),
        "footer": doc.get("footer"),
    }


def _containment(counts: dict[str, int]) -> dict[str, Any]:
    """The containment rate with its Wilson interval (P33), by `bench.report.attack_lab`'s rule: contained over attempted, where a
    skipped attack was not attempted. `bench/stats.py` does the arithmetic. A verdict outside the four leaves every figure `None`."""
    sys.path.insert(0, str(ROOT))
    try:
        from bench import stats
    finally:
        sys.path.remove(str(ROOT))
    if set(counts) - {"contained", "breached", "inconclusive", "skipped"}:
        return {"successes": None, "trials": None, "rate": None, "wilson_95": None}
    contained = counts.get("contained", 0)
    attempted = contained + counts.get("breached", 0) + counts.get("inconclusive", 0)
    interval = stats.wilson(contained, attempted)
    return {
        "successes": contained,
        "trials": attempted,
        "rate": stats.rate(contained, attempted),
        "wilson_95": list(interval) if interval else None,
    }


def load_attacks(runs: Path) -> dict[str, Any] | None:
    for path in _newest(list((runs / "attacks").glob("attacks-*.json"))):
        if (block := attacks_block(_read_json(path), path.stem)) is not None:
            return block
    return None


# --- Benchmark and context ----------------------------------------------------------------------------------------------------


def bench_block(run_id: str, summary: dict[str, Any]) -> dict[str, Any] | None:
    configs_in = summary.get("configs")
    if not isinstance(configs_in, dict) or not configs_in:
        return None
    configs: dict[str, Any] = {}
    for name in sorted(configs_in, key=lambda n: (CONFIG_ORDER.index(n) if n in CONFIG_ORDER else 99, n)):
        config = configs_in[name]
        overall = _rates(config.get("overall")) if isinstance(config, dict) else None
        if overall is None:
            continue
        tiers = {}
        for tier, block in sorted((config.get("tiers") or {}).items()):
            if (rates := _rates(block)) is not None:
                tiers[str(tier)] = rates
        configs[name] = {"overall": overall, "tiers": tiers}
    if not configs:
        return None
    comparisons = []
    for row in summary.get("comparisons") or []:
        if isinstance(row, dict) and row.get("scope") == "overall":
            comparisons.append(
                {
                    key: row.get(key)
                    for key in ("a", "b", "scope", "intervals_overlap", "difference_supported")
                    if key in row
                }
            )
    return {
        "run_id": run_id,
        "date": summary.get("date"),
        "model": summary.get("model"),
        "runs": max(c["overall"]["runs"] for c in configs.values()),
        "runs_total": summary.get("runs_total"),
        "configs": configs,
        "comparisons": comparisons,
    }


def _figure(block: Any) -> dict[str, Any] | None:
    if not isinstance(block, dict) or _number(block.get("bytes")) is None:
        return None
    return {"bytes": block["bytes"], "tokens": block.get("tokens")}


def context_block(summary: dict[str, Any], date: Any) -> dict[str, Any] | None:
    """The `context` block from a summary that holds a context measurement (or a document that holds it under `context`)."""
    context = summary.get("context")
    if not isinstance(context, dict) or context.get("method") not in ("estimate", "measured"):
        return None
    sizes: dict[str, Any] = {}
    for row in context.get("results") or []:
        if not isinstance(row, dict) or not isinstance(row.get("size"), int):
            continue
        meta, direct = row.get("meta") or {}, row.get("direct") or {}
        total, listing = _figure(meta.get("total")), _figure(direct.get("tools_list"))
        if total is None or listing is None:
            continue
        sizes[str(row["size"])] = {"meta": total, "direct": listing}
    if not sizes:
        return None
    return {"method": context["method"], "model": context.get("model"), "date": date, "sizes": sizes}


def load_bench_and_context(runs: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The newest run that has a benchmark, and the newest context figures from any run (they are made by a separate command)."""
    bench: dict[str, Any] | None = None
    context: dict[str, Any] | None = None
    for path in _newest(list((runs / "bench").glob("*/summary.json"))):
        summary = _read_json(path)
        if not isinstance(summary, dict) or summary.get("schema") != 1:
            continue
        if bench is None:
            bench = bench_block(path.parent.name, summary)
        if context is None:
            context = context_block(summary, summary.get("date"))
        if bench is not None and context is not None:
            break
    return bench, context


# --- Challenger ---------------------------------------------------------------------------------------------------------------

SHARE_KEYS = ("successes", "trials", "rate", "wilson_95")


def _share(block: Any) -> dict[str, Any] | None:
    if not isinstance(block, dict) or _number(block.get("trials")) is None:
        return None
    return {key: block.get(key) for key in SHARE_KEYS}


def challenger_block(doc: Any, run_id: str) -> dict[str, Any] | None:
    """The `challenger` block from a `challenger.json` (P28): the three rates with their intervals, per-class recall and the counts.

    A rate with no trials stays as written (its `rate` and interval are `null`), so the page draws it as not measured.
    """
    if not isinstance(doc, dict) or doc.get("schema") != 1:
        return None
    recall, alarms, skipped = (_share(doc.get(key)) for key in ("recall", "false_alarm_rate", "skipped_rate"))
    options = doc.get("options") if isinstance(doc.get("options"), dict) else {}
    corpus = doc.get("corpus") if isinstance(doc.get("corpus"), dict) else {}
    if recall is None or alarms is None or skipped is None or _number(options.get("runs")) is None:
        return None
    classes = {}
    for name, row in sorted((doc.get("classes") or {}).items()):
        if isinstance(row, dict) and (share := _share(row.get("recall"))) is not None:
            classes[str(name)] = {"recall": share, "outcomes": row.get("outcomes")}
    outcomes = doc.get("outcomes") or {}
    return {
        "run_id": run_id,
        "date": str(doc.get("generated_at") or "")[:10] or None,
        "challenger_model": doc.get("challenger_model"),
        "builder_model": doc.get("builder_model"),
        "shared_model": doc.get("shared_model"),
        "runs": options["runs"],
        "pairs": corpus.get("pairs"),
        "packages": corpus.get("packages"),
        "recall": recall,
        "false_alarm_rate": alarms,
        "skipped_rate": skipped,
        "outcomes": {"defective": outcomes.get("defective"), "honest": outcomes.get("honest")},
        "classes": classes,
        "tokens": doc.get("tokens"),
    }


def load_challenger(runs: Path) -> dict[str, Any] | None:
    for path in _newest(list((runs / "challenger").glob("*/challenger.json"))):
        if (block := challenger_block(_read_json(path), path.parent.name)) is not None:
            return block
    return None


# --- Demo ---------------------------------------------------------------------------------------------------------------------


def _validate_recording(directory: Path) -> list[str]:
    """Problems found by the repository's own check, or none when it cannot be imported (this script has no dependency of its own)."""
    sys.path.insert(0, str(ROOT))
    try:
        from demo import recording

        return list(recording.validate(directory))
    except ImportError:
        return []
    finally:
        sys.path.remove(str(ROOT))


def load_demo(directory: Path = DEMO_DIR) -> dict[str, Any] | None:
    meta = _read_json(directory / "recording.json")
    if not isinstance(meta, dict) or not meta.get("recorded_at") or not meta.get("toolforge_version"):
        return None
    problems = _validate_recording(directory)
    if problems:
        print(f"build_site_data: the demo recording is not used: {problems[0]}", file=sys.stderr)
        return None
    return {
        "recorded_at": meta["recorded_at"],
        "toolforge_version": meta["toolforge_version"],
        "mode": meta.get("mode"),
        "agent": meta.get("agent"),
        "sandbox": meta.get("sandbox"),
        "isolated": meta.get("isolated"),
    }


# --- The file -----------------------------------------------------------------------------------------------------------------


def build(runs: Path, generated_at: str, demo_dir: Path = DEMO_DIR) -> dict[str, Any]:
    bench, context = load_bench_and_context(runs)
    return {
        "schema": SCHEMA,
        "generated_at": generated_at,
        "attacks": load_attacks(runs),
        "bench": bench,
        "context": context,
        "challenger": load_challenger(runs),
        "demo": load_demo(demo_dir),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write site/data/results.json from runs/ and the demo recording."
    )
    parser.add_argument(
        "--runs",
        type=Path,
        default=DEFAULT_RUNS,
        help="directory holding attacks/, bench/ and challenger/ (default: runs/)",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--demo", type=Path, default=DEMO_DIR, help="the recording directory")
    parser.add_argument("--generated-at", default=None, help="a date, YYYY-MM-DD (default: today, UTC)")
    args = parser.parse_args(argv)
    generated_at = args.generated_at or datetime.now(UTC).strftime("%Y-%m-%d")
    document = build(args.runs, generated_at, args.demo)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    present = [key for key in BLOCKS if document[key] is not None]
    missing = [key for key in BLOCKS if document[key] is None]
    print(
        f"wrote {args.out}: found {', '.join(present) or 'nothing'}; not measured yet: {', '.join(missing) or 'nothing'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
