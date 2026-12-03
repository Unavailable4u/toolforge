"""`docs/PERFORMANCE.md` (P21, work item 8): its tables are the recording's numbers, and it does not claim what the recording lacks."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "summarize_performance", ROOT / "scripts" / "summarize_performance.py"
)
assert SPEC and SPEC.loader
perf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(perf)
PAGE = ROOT / "docs" / "PERFORMANCE.md"


def test_the_tables_are_the_recordings_numbers() -> None:
    assert perf.main([str(perf.DEFAULT), "--check", str(PAGE)]) == 0


def test_a_changed_number_is_caught(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(PAGE.read_text(encoding="utf-8").replace("| G1 | 5 |", "| G1 | 6 |"), encoding="utf-8")
    assert perf.main([str(perf.DEFAULT), "--check", str(page)]) == 1


def test_a_page_without_the_block_is_an_error(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text("no tables here", encoding="utf-8")
    assert perf.main([str(perf.DEFAULT), "--check", str(page)]) == 1


def test_a_skipped_gate_has_no_duration_row(tmp_path: Path) -> None:
    events = {
        "schema": 1,
        "events": [
            {
                "type": "forge.gate.skipped",
                "tool": "t@1",
                "t": 1.0,
                "facts": {"gate": "G5", "duration_ms": 0},
            },
            {
                "type": "forge.gate.passed",
                "tool": "t@1",
                "t": 2.0,
                "facts": {"gate": "G1", "duration_ms": 10},
            },
        ],
    }
    path = tmp_path / "events.json"
    path.write_text(json.dumps(events), encoding="utf-8")
    text = perf.tables(path)
    assert "| G1 | 1 | 10 | 10 | 10 |" in text and "| G5 |" not in text and "G5 (1)" in text


def test_the_call_span_only_counts_calls_that_ran(tmp_path: Path) -> None:
    def event(kind: str, t: float, **facts: object) -> dict:
        return {"type": kind, "tool": "t@1", "t": t, "facts": facts}

    events = {
        "schema": 1,
        "events": [
            event("forge.call.started", 0.0),
            event("forge.call.finished", 5.0, duration_ms=800),
            event("forge.call.started", 10.0),
            event("forge.call.finished", 10.1),  # refused: no run, no duration
        ],
    }
    path = tmp_path / "events.json"
    path.write_text(json.dumps(events), encoding="utf-8")
    text = perf.tables(path)
    assert "(`duration_ms`) | 1 | 800 | 800 | 800 |" in text
    assert "last event of the call | 1 | 5000 | 5000 | 5000 |" in text


@pytest.mark.parametrize("claim", ["Memory.", "Cold start per call, as its own number.", "It is not built."])
def test_the_page_says_what_it_does_not_have(claim: str) -> None:
    assert claim in PAGE.read_text(encoding="utf-8")


def test_the_page_says_where_the_numbers_come_from() -> None:
    text = PAGE.read_text(encoding="utf-8")
    assert (
        "one recorded run" in text
        and "demo/recordings/main/events.json" in text
        and "scripts/summarize_performance.py" in text
    )


# --- the phases of a call (P27) ------------------------------------------------------------------------------------------------------


def _call_events(tmp_path: Path, finished: list[dict]) -> Path:
    events: list[dict] = []
    for index, facts in enumerate(finished):
        events.append({"type": "forge.call.started", "tool": "t@1", "t": index * 10.0, "facts": {}})
        events.append({"type": "forge.call.finished", "tool": "t@1", "t": index * 10.0 + 5, "facts": facts})
    path = tmp_path / "events.json"
    path.write_text(json.dumps({"schema": 1, "events": events}), encoding="utf-8")
    return path


def test_a_recording_with_phases_gets_a_row_per_phase(tmp_path: Path) -> None:
    path = _call_events(
        tmp_path,
        [
            {
                "duration_ms": 800,
                "total_ms": 2000,
                "phase_ms": {"open": 500, "seed": 100, "harness": 800, "destroy": 300},
            },
            {
                "duration_ms": 900,
                "total_ms": 3000,
                "phase_ms": {"open": 700, "seed": 300, "harness": 900, "destroy": 500},
            },
            {"duration_ms": 700, "total_ms": 1500, "phase_ms": {"open": 600, "harness": 700, "destroy": 100}},
        ],
    )
    text = perf.tables(path)
    assert "| `open`: the sandbox is created | 3 | 500 | 600 | 700 |" in text
    assert (
        "| `seed`: decoy credentials are planted | 2 | 100 | 200 | 300 |" in text
    )  # the call without decoys is not counted
    assert "| `harness`: the tool runs; this is `duration_ms` | 3 | 700 | 800 | 900 |" in text
    assert "| `total_ms`: the sandbox open to closed | 3 | 1500 | 2000 | 3000 |" in text
    assert "not in this recording" not in text
    assert (
        "| `restore`" not in text and "| `audit`" not in text
    )  # a phase no call had has no row, not a row of zeros


def test_a_recording_without_phases_says_so_and_gives_the_command(tmp_path: Path) -> None:
    text = perf.tables(_call_events(tmp_path, [{"duration_ms": 800}]))
    assert "Phases of a call: not in this recording." in text
    assert "--record runs/perf-check/" in text and "toolforge images build" in text
    assert "| `open`" not in text and "`total_ms`" not in text


@pytest.mark.parametrize(
    "facts",
    [
        {"duration_ms": 1, "phase_ms": {"open": 5}},  # no total: not a timed call
        {"duration_ms": 1, "total_ms": 5, "phase_ms": "open: 5"},
        {"duration_ms": 1, "total_ms": True, "phase_ms": {"open": 5}},
    ],
)
def test_a_damaged_phase_record_is_not_counted(tmp_path: Path, facts: dict) -> None:
    assert "not in this recording" in perf.tables(_call_events(tmp_path, [facts]))


def test_a_phase_with_a_bad_value_is_left_out_of_its_row(tmp_path: Path) -> None:
    text = perf.tables(
        _call_events(
            tmp_path,
            [{"duration_ms": 1, "total_ms": 9, "phase_ms": {"open": 4, "harness": True, "audit": -1}}],
        )
    )
    assert (
        "| `open`: the sandbox is created | 1 | 4 | 4 | 4 |" in text
        and "| `harness`" not in text
        and "| `audit`" not in text
    )


def test_the_scripts_phase_names_are_the_softwares() -> None:
    from toolforge import phases

    assert tuple(name for name, _ in perf.PHASES) == phases.PHASES
