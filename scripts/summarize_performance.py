#!/usr/bin/env python3
"""Summarise the timings in a recorded demo run as the tables in `docs/PERFORMANCE.md` (P21, work item 8).

    python scripts/summarize_performance.py [demo/recordings/main/events.json] [--check docs/PERFORMANCE.md]

A recording's events carry `duration_ms` for every gate that ran and for every call and session step. This groups them and prints the
count, the shortest, the median and the longest for each. A call's `duration_ms` is the harness run alone; opening the sandbox, restoring the package, seeding decoys, the audit and closing are
outside it, so the same calls are also given as the span from their first event to their last. A call recorded since P27 also carries `phase_ms`
(open, seed, restore, harness, audit, destroy) and `total_ms`; each phase gets a row with the number of calls that had it, and a phase a call did
not have is not counted for it. A recording made before that says "not in this recording" and the command to make one, rather than a row of
zeros. It reports only what the events hold: a gate that was skipped has no duration
and is not counted, and nothing here estimates cold start or memory, which the events do not record. With `--check` it compares the
tables with the ones between the `performance:begin` and `performance:end` markers of the page and exits 1 when they differ, which is how
`tests/test_performance_doc.py` keeps the page from drifting from the recording it cites.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "demo" / "recordings" / "main" / "events.json"
BEGIN, END = "<!-- performance:begin -->", "<!-- performance:end -->"
GATE_ORDER = ("G1", "G2", "G3", "G4", "G5", "G6", "G7")
# The phases of a call, in the order they happen, with what each is. `tests/test_call_phases.py` compares the names with `toolforge.phases`
# (this script reads no ToolForge code, so it can run on a recording alone).
PHASES = (
    ("open", "the sandbox is created"),
    ("seed", "decoy credentials are planted"),
    ("restore", "the package and files are copied in"),
    ("harness", "the tool runs; this is `duration_ms`"),
    ("audit", "the sandbox is read for what it did"),
    ("destroy", "the container is removed"),
)
RERECORD = (
    "To measure them, make a recording on a machine with Docker: `toolforge images build`, then "
    "`python demo/run_demo.py --replay demo/transcripts/ --record runs/perf-check/`, then "
    "`python scripts/summarize_performance.py runs/perf-check/events.json`."
)


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _row(label: str, values: list[int]) -> str:
    return f"| {label} | {len(values)} | {min(values)} | {round(statistics.median(values))} | {max(values)} |"


def tables(events_path: Path) -> str:
    events = json.loads(events_path.read_text(encoding="utf-8"))["events"]
    gates: dict[str, list[int]] = {}
    skipped: dict[str, int] = {}
    calls: list[int] = []
    steps: list[int] = []
    phases: dict[str, list[int]] = {}  # phase name -> milliseconds, one per call that had the phase
    totals: list[int] = []
    spans: list[int] = []  # milliseconds from a call's first event to its last, for the calls that ran
    started: dict[str, list[float]] = {}
    for event in events:
        facts = event.get("facts", {})
        kind = event["type"]
        if kind in ("forge.gate.passed", "forge.gate.failed") and isinstance(facts.get("duration_ms"), int):
            gates.setdefault(str(facts.get("gate")), []).append(facts["duration_ms"])
        elif kind == "forge.gate.skipped":
            skipped[str(facts.get("gate"))] = skipped.get(str(facts.get("gate")), 0) + 1
        elif kind == "forge.call.started":
            started.setdefault(str(event.get("tool")), []).append(float(event["t"]))
        elif kind == "forge.call.finished":
            begun = started.get(str(event.get("tool")), [])
            recorded = facts.get("phase_ms")
            if isinstance(recorded, dict) and _whole(facts.get("total_ms")):
                totals.append(facts["total_ms"])
                for name, _ in PHASES:
                    if _whole(recorded.get(name)):
                        phases.setdefault(name, []).append(recorded[name])
            if begun and isinstance(facts.get("duration_ms"), int):
                spans.append(round((float(event["t"]) - begun.pop(0)) * 1000))
                calls.append(facts["duration_ms"])
            elif begun:
                begun.pop(0)
        elif kind == "forge.session.step" and isinstance(facts.get("duration_ms"), int):
            steps.append(facts["duration_ms"])
    head = "| {} | Runs | Shortest (ms) | Median (ms) | Longest (ms) |\n| --- | --- | --- | --- | --- |"
    out = [head.format("Gate")]
    for gate in sorted(gates, key=lambda g: GATE_ORDER.index(g) if g in GATE_ORDER else 99):
        out.append(_row(gate, gates[gate]))
    out.append("")
    out.append(head.format("Call"))
    if calls:
        out.append(_row("`forge_run`: the harness run (`duration_ms`)", calls))
        out.append(_row("`forge_run`: first event to last event of the call", spans))
    if steps:
        out.append(_row("session step", steps))
    out.append("")
    if totals:
        out.append(head.format("Phase of a call"))
        for name, what in PHASES:
            if name in phases:
                out.append(_row(f"`{name}`: {what}", phases[name]))
        out.append(_row("`total_ms`: the sandbox open to closed", totals))
        out.append("")
        out.append(
            "A phase a call did not have is not counted in its row, so the rows can have fewer runs than the total. The phases can add up to "
            "less than `total_ms`: a sandbox that cannot split its close leaves that time in the total only."
        )
    else:
        out.append(
            "Phases of a call: not in this recording. It was made before a call's finished event carried them. "
            + RERECORD
        )
    if skipped:
        out.append("")
        out.append(
            "Skipped, so without a duration: "
            + ", ".join(f"{g} ({n})" for g, n in sorted(skipped.items()))
            + "."
        )
    return "\n".join(out)


def between_markers(page: str) -> str:
    return page.split(BEGIN, 1)[1].split(END, 1)[0].strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarise recorded timings as markdown tables.")
    parser.add_argument("events", nargs="?", type=Path, default=DEFAULT)
    parser.add_argument(
        "--check", type=Path, help="compare with the tables in this page and exit 1 when they differ"
    )
    args = parser.parse_args(argv)
    text = tables(args.events)
    if args.check is None:
        print(text)
        return 0
    page = args.check.read_text(encoding="utf-8")
    if BEGIN not in page or END not in page:
        print(f"{args.check} has no {BEGIN} ... {END} block", file=sys.stderr)
        return 1
    if between_markers(page) != text.strip():
        print(
            "the tables in the page differ from the recording; run this script without --check and paste the output",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
