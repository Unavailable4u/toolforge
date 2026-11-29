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
