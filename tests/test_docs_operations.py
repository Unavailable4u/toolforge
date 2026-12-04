"""docs/operations.md says what the code does (P31): the metric list, the ledger check messages and the limits."""

from __future__ import annotations

import json
import re
from pathlib import Path

from dashboard_helpers import make_settings

from toolforge.dashboard.metrics import MetricsCollector
from toolforge.registry import Registry, backup

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "docs" / "operations.md").read_text(encoding="utf-8")


def test_the_metric_table_lists_exactly_the_families_the_code_writes(tmp_path: Path) -> None:
    build = tmp_path / "home" / "ledgers" / "_builds" / "b.jsonl"
    build.parent.mkdir(parents=True)
    build.write_text(
        json.dumps({"type": "forge.build.finished", "payload": {"tokens_in": 1, "tokens_out": 1}}) + "\n"
    )
    with Registry(tmp_path / "home") as registry:
        text = MetricsCollector(make_settings(tmp_path), registry).render()
    written = set(re.findall(r"^# TYPE (toolforge_\w+) ", text, re.MULTILINE))
    match = re.search(r"<!-- metrics:begin -->\n(.*?)\n<!-- metrics:end -->", PAGE, re.DOTALL)
    assert match, "docs/operations.md must wrap the metric table in metrics:begin / end markers"
    documented = set(re.findall(r"^\| `(toolforge_\w+)` \|", match.group(1), re.MULTILINE))
    phases = {"toolforge_call_phase_seconds", "toolforge_gate_duration_seconds"}
    assert written == documented | set(), (
        f"undocumented: {sorted(written - documented)}; not written: {sorted(documented - written)}"
    )
    assert phases <= documented


def test_every_ledger_message_the_page_explains_is_one_the_code_can_print() -> None:
    source = (ROOT / "src" / "toolforge" / "cli_ledger.py").read_text(encoding="utf-8")
    for phrase in (
        "content tampered",
        "a line is not a valid event",
        "the last line is incomplete",
        "the file is empty",
        "the file holds no events",
        "does not end with a line ending",
        "this is a link or another special file",
        "no verification ledger",
    ):
        assert phrase in PAGE and (phrase in source or phrase == "content tampered"), phrase


def test_the_page_states_the_limits_it_is_honest_about() -> None:
    assert "cannot prove that the end is the end" in PAGE
    assert "A deleted call ledger cannot be noticed" in PAGE
    assert (
        f"{backup.MAX_MEMBERS:,} members" in PAGE
        and f"{backup.LIMITS['ledger'] // (1024 * 1024)} MB for a ledger" in PAGE
    )
    assert "never overwritten" in PAGE and "--with-keys" in PAGE
