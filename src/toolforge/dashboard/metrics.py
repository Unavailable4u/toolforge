"""`/metrics`: what ToolForge is doing, as Prometheus text, written by hand (P31).

Security properties, each proved in `tests/test_dashboard_metrics.py` with hostile tool names, descriptions and search text in the
registry:

* **No author text is ever a label or a value.** Every label value comes from a closed list that is defined in code (`CALL_STATUSES`,
  `lifecycle.STATUSES`, `GATE_INFO`, `GATE_STATUSES`, `PHASES`, the manifest `KINDS`); anything else is counted as `other` and its text
  is dropped. A tool name, a query, a path or an error message is not an input to this module at all. So the series set is fixed and a
  hostile author cannot make it grow.
* **It only reads.** The registry is read through its read-only connections and the ledger folders are read, never written, never
  followed through a link. A scrape starts no sandbox and writes no ledger event.
* **A scrape has a ceiling.** Ledger files are read at most `MAX_SCAN_BYTES` per scrape and a file that did not change since the last
  scrape is not read again, so a large history converges over a few scrapes instead of stalling one.

A missing measurement is absent, never zero: a call without phase timings (P27) is in no phase histogram, and the builder token counters
exist only once a build has reported its usage. The ledger-derived counters count what is in the ledger files on disk (they are never
deleted), and `toolforge_ledger_scan_complete` says whether the last scrape got through all of them.

The route is in `dashboard/app.py`: loopback listener and the dashboard bearer token only.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import stat
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from toolforge import __version__
from toolforge import ledger as ledger_io
from toolforge.models.package import KINDS
from toolforge.phases import PHASES
from toolforge.registry import lifecycle
from toolforge.registry.db import GATE_STATUSES
from toolforge.verify.pipeline import GATE_INFO

if TYPE_CHECKING:
    from toolforge.config import Settings
    from toolforge.registry import Registry

log = logging.getLogger(__name__)

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
CALL_STATUSES = ("ok", "error")
GATE_IDS = tuple(info.id for info in GATE_INFO)
OTHER = "other"
# Upper bounds in milliseconds; the `le` label is written in seconds. Fixed, so the series set never depends on the data.
GATE_BUCKETS_MS = (100, 500, 1_000, 2_500, 5_000, 10_000, 30_000, 60_000, 120_000, 300_000, 600_000)
PHASE_BUCKETS_MS = (50, 100, 250, 500, 1_000, 2_500, 5_000, 10_000, 30_000, 60_000)
MAX_SCAN_FILES = 50_000
MAX_SCAN_BYTES = 64 * 1024 * 1024  # read from ledger files in one scrape
MAX_TOKENS = 10**12
BUILDS_DIR = "_builds"
EGRESS_EVENT = "egress.reconfigured"
BUILD_EVENT = "forge.build.finished"

Labels = tuple[tuple[str, str], ...]


def closed(value: object, allowed: Iterable[str]) -> str:
    """`value` when it is one of `allowed`, else `other`. The only way a label value is made from data."""
    return value if isinstance(value, str) and value in tuple(allowed) else OTHER


# --- the text format ---------------------------------------------------------------------------------------------------------


def _number(value: float) -> str:
    if isinstance(value, int):
        return str(value)
    return format(value, ".6g")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _line(name: str, labels: Labels, value: float) -> str:
    shown = "{" + ",".join(f'{key}="{_escape(text)}"' for key, text in labels) + "}" if labels else ""
    return f"{name}{shown} {_number(value)}"


class Exposition:
    """Collects metric families and renders them. A family's help and type are fixed text written in this file."""

    def __init__(self) -> None:
        self._lines: list[str] = []

    def family(
        self, name: str, kind: str, help_text: str, samples: Sequence[tuple[str, Labels, float]]
    ) -> None:
        self._lines.append(f"# HELP {name} {help_text}")
        self._lines.append(f"# TYPE {name} {kind}")
        self._lines += [_line(name + suffix, labels, value) for suffix, labels, value in samples]

    def histogram(
        self,
        name: str,
        help_text: str,
        buckets_ms: Sequence[int],
        series: Mapping[str, tuple[int, int, Sequence[int]]],
        label: str,
    ) -> None:
        """`series[value] = (count, sum of milliseconds, count at or under each bound)`; the sum is written in seconds."""
        samples: list[tuple[str, Labels, float]] = []
        for value, (count, total_ms, under) in series.items():
            base: Labels = ((label, value),)
            for bound, hits in zip(buckets_ms, under, strict=True):
                samples.append(("_bucket", (*base, ("le", _number(bound / 1000))), hits))
            samples.append(("_bucket", (*base, ("le", "+Inf")), count))
            samples.append(("_sum", base, total_ms / 1000))
            samples.append(("_count", base, count))
        self.family(name, "histogram", help_text, samples)

    def text(self) -> str:
        return "\n".join(self._lines) + "\n"


# --- ledger totals -----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _FileTotals:
    egress: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    builds_reported: int = 0
    builds_unreported: int = 0


@dataclass(frozen=True)
class LedgerTotals:
    egress: int
    tokens_in: int
    tokens_out: int
    builds_reported: int
    builds_unreported: int
    complete: bool


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_TOKENS:
        return None
    return value


def _scan_file(path: Path, in_builds: bool) -> _FileTotals:
    egress = tokens_in = tokens_out = reported = unreported = 0
    with open(path, "rb") as handle:
        for raw in handle:
            if EGRESS_EVENT.encode() not in raw and not (in_builds and BUILD_EVENT.encode() in raw):
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get(
                "type"
            )  # the event's own type, which ToolForge chose; text inside a payload cannot set it
            if kind == EGRESS_EVENT:
                egress += 1
            elif kind == BUILD_EVENT and in_builds:
                payload = event.get("payload")
                payload = payload if isinstance(payload, dict) else {}
                tin, tout = _count(payload.get("tokens_in")), _count(payload.get("tokens_out"))
                if tin is None and tout is None:
                    unreported += 1
                else:
                    reported += 1
                    tokens_in += tin or 0
                    tokens_out += tout or 0
    return _FileTotals(egress, tokens_in, tokens_out, reported, unreported)


class LedgerScan:
    """Sums two things out of the ledger files: egress reconfigurations (P25) and the builder's token use. Caches per file."""

    def __init__(self, home: Path) -> None:
        self._root = Path(home) / "ledgers"
        self._cache: dict[str, tuple[int, int, _FileTotals]] = {}
        self._lock = threading.Lock()

    def totals(self) -> LedgerTotals:
        with self._lock:
            return self._totals()

    def _totals(self) -> LedgerTotals:
        seen: dict[str, tuple[int, int, _FileTotals]] = {}
        complete, budget, files = True, MAX_SCAN_BYTES, 0
        for current, dirs, names in os.walk(self._root, followlinks=False):
            dirs.sort()
            for name in sorted(names):
                if not name.endswith(".jsonl"):
                    continue
                files += 1
                path = Path(current) / name
                key = str(path)
                try:
                    info = path.lstat()
                except OSError:
                    complete = False
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue  # a link is never followed
                if files > MAX_SCAN_FILES or info.st_size > ledger_io.MAX_LEDGER_BYTES:
                    complete = False
                    continue
                cached = self._cache.get(key)
                if cached is not None and cached[0] == info.st_size and cached[1] == info.st_mtime_ns:
                    seen[key] = cached
                    continue
                if info.st_size > budget:
                    complete = False
                    if cached is not None:
                        seen[key] = cached  # stale but real; the next scrape refreshes it
                    continue
                budget -= info.st_size
                in_builds = path.parent.name == BUILDS_DIR and path.parent.parent == self._root
                try:
                    seen[key] = (info.st_size, info.st_mtime_ns, _scan_file(path, in_builds))
                except OSError:
                    complete = False
        self._cache = seen
        values = [entry[2] for entry in seen.values()]
        return LedgerTotals(
            sum(v.egress for v in values),
            sum(v.tokens_in for v in values),
            sum(v.tokens_out for v in values),
            sum(v.builds_reported for v in values),
            sum(v.builds_unreported for v in values),
            complete,
        )


# --- the collector -----------------------------------------------------------------------------------------------------------


class MetricsCollector:
    """One per dashboard process. `render()` reads the registry and the ledgers and returns the exposition text."""

    def __init__(self, settings: Settings, registry: Registry) -> None:
        self._registry = registry
        self._ledgers = LedgerScan(Path(settings.home))
        self._kinds: dict[
            int, str
        ] = {}  # version id -> manifest kind; a version is immutable, so this is read once
        self._json = True  # whether this SQLite has the JSON functions (phase timings need them)

    # -- reads ---------------------------------------------------------------------------------------------------------------

    def _rows(self, sql: str, params: Sequence[object] = ()) -> list[sqlite3.Row]:
        return self._registry.db.query(sql, params)

    def _scalar(self, sql: str) -> int:
        row = self._registry.db.query_one(sql)
        return int(row[0] or 0) if row else 0

    def _kind_of(self, version_id: int, manifest_json: str) -> str:
        cached = self._kinds.get(version_id)
        if cached is None:
            try:
                manifest = json.loads(manifest_json)
                kind = manifest.get("kind") if isinstance(manifest, dict) else None
            except ValueError:
                kind = None
            cached = self._kinds[version_id] = closed(kind, KINDS)
        return cached

    def _calls(self, out: Exposition) -> None:
        manifests = {
            int(r["id"]): r["manifest_json"] for r in self._rows("SELECT id, manifest_json FROM versions")
        }
        counts: dict[tuple[str, str], int] = {}
        for row in self._rows("SELECT version_id, ok, COUNT(*) AS n FROM calls GROUP BY version_id, ok"):
            version_id = int(row["version_id"])
            kind = self._kind_of(version_id, manifests.get(version_id, "null"))
            status = CALL_STATUSES[0] if row["ok"] else CALL_STATUSES[1]
            counts[(status, kind)] = counts.get((status, kind), 0) + int(row["n"])
        samples = [
            ("", (("status", status), ("kind", kind)), counts.get((status, kind), 0))
            for status in CALL_STATUSES
            for kind in (*KINDS, OTHER)
        ]
        out.family("toolforge_calls_total", "counter", "Finished calls by outcome and tool kind.", samples)

    def _gates(self, out: Exposition) -> None:
        counts: dict[tuple[str, str], int] = {}
        for row in self._rows("SELECT gate, status, COUNT(*) AS n FROM gate_results GROUP BY gate, status"):
            key = (closed(row["gate"], GATE_IDS), closed(row["status"], GATE_STATUSES))
            counts[key] = counts.get(key, 0) + int(row["n"])
        samples = [
            ("", (("gate", gate), ("status", status)), counts.get((gate, status), 0))
            for gate in (*GATE_IDS, OTHER)
            for status in (*GATE_STATUSES, OTHER)
        ]
        out.family("toolforge_gate_runs_total", "counter", "Gate runs by gate and result.", samples)
        marks = ", ".join("SUM(d <= ?)" for _ in GATE_BUCKETS_MS)
        duration = "CAST(ROUND((julianday(finished_at) - julianday(started_at)) * 86400000.0) AS INTEGER)"
        sql = (
            f"SELECT gate, COUNT(*) AS n, COALESCE(SUM(d), 0) AS total, {marks} FROM "  # noqa: S608 (only ? marks and a constant, never data)
            f"(SELECT gate, {duration} AS d FROM gate_results) WHERE d IS NOT NULL AND d >= 0 GROUP BY gate"
        )
        series: dict[str, tuple[int, int, list[int]]] = {}
        for row in self._rows(sql, GATE_BUCKETS_MS):
            gate = closed(row["gate"], GATE_IDS)
            count, total, under = series.get(gate, (0, 0, [0] * len(GATE_BUCKETS_MS)))
            series[gate] = (
                count + int(row["n"]),
                total + int(row["total"]),
                [a + int(b or 0) for a, b in zip(under, tuple(row)[3:], strict=True)],
            )
        out.histogram(
            "toolforge_gate_duration_seconds",
            "How long gate runs took.",
            GATE_BUCKETS_MS,
            {gate: series[gate] for gate in (*GATE_IDS, OTHER) if gate in series},
            "gate",
        )

    def _phases(self, out: Exposition) -> None:
        if not self._json:
            return
        marks = ", ".join("SUM(v <= ?)" for _ in PHASE_BUCKETS_MS)
        sql = (
            f"SELECT COUNT(v), COALESCE(SUM(v), 0), {marks} FROM (SELECT json_extract(phase_ms_json, ?) AS v "  # noqa: S608 (only ? marks, never data)
            "FROM calls WHERE phase_ms_json IS NOT NULL) WHERE typeof(v) = 'integer'"
        )
        series: dict[str, tuple[int, int, list[int]]] = {}
        try:
            for phase in PHASES:
                row = self._rows(sql, (*PHASE_BUCKETS_MS, f"$.{phase}"))[0]
                if int(row[0]):  # a phase no call recorded has no series: not measured, never zero
                    series[phase] = (int(row[0]), int(row[1]), [int(x or 0) for x in tuple(row)[2:]])
        except sqlite3.OperationalError:
            self._json = False
            log.warning("this SQLite has no JSON functions; call phase timings are left out of /metrics")
            return
        out.histogram(
            "toolforge_call_phase_seconds",
            "How long each phase of a call took (calls recorded before phase timings are not in it).",
            PHASE_BUCKETS_MS,
            series,
            "phase",
        )

    def _state(self, out: Exposition) -> None:
        by_status = {
            str(r["status"]): int(r["n"])
            for r in self._rows("SELECT status, COUNT(*) AS n FROM versions GROUP BY status")
        }
        known = {status: by_status.get(status, 0) for status in lifecycle.STATUSES}
        known[OTHER] = sum(n for status, n in by_status.items() if status not in lifecycle.STATUSES)
        out.family(
            "toolforge_versions",
            "gauge",
            "Tool versions by lifecycle status.",
            [("", (("status", status),), n) for status, n in known.items()],
        )
        for name, help_text, sql in (
            (
                "toolforge_approvals_pending",
                "Approval requests waiting for the operator.",
                "SELECT COUNT(*) FROM approvals WHERE status = 'pending'",
            ),
            (
                "toolforge_sessions_open",
                "Sessions recorded as open.",
                "SELECT COUNT(*) FROM sessions WHERE state = 'open'",
            ),
            (
                "toolforge_wanted_rows",
                "Distinct unmet searches kept as demand signals.",
                "SELECT COUNT(*) FROM demand",
            ),
        ):
            out.family(name, "gauge", help_text, [("", (), self._scalar(sql))])

    def _ledgers_section(self, out: Exposition) -> None:
        totals = self._ledgers.totals()
        out.family(
            "toolforge_egress_reconfigurations_total",
            "counter",
            "Egress proxy restarts recorded in the ledgers.",
            [("", (), totals.egress)],
        )
        out.family(
            "toolforge_builds_total",
            "counter",
            "Finished builds in the build ledgers, by whether the provider reported token use.",
            [
                ("", (("usage", "reported"),), totals.builds_reported),
                ("", (("usage", "not_reported"),), totals.builds_unreported),
            ],
        )
        if (
            totals.builds_reported
        ):  # tokens are measured only for builds that reported them; with none, there is nothing to say
            out.family(
                "toolforge_builder_tokens_total",
                "counter",
                "Model tokens the builder spent, from builds that reported usage.",
                [
                    ("", (("direction", "in"),), totals.tokens_in),
                    ("", (("direction", "out"),), totals.tokens_out),
                ],
            )
        out.family(
            "toolforge_ledger_scan_complete",
            "gauge",
            "1 when the last scrape read every ledger file, 0 when a limit stopped it (the ledger counters are then lower bounds).",
            [("", (), 1 if totals.complete else 0)],
        )

    def render(self) -> str:
        out = Exposition()
        out.family(
            "toolforge_info",
            "gauge",
            "The ToolForge version that is running.",
            [("", (("version", __version__),), 1)],
        )
        out.family(
            "toolforge_registry_schema_version",
            "gauge",
            "The registry database schema version.",
            [("", (), self._registry.db.schema_version())],
        )
        self._state(out)
        self._calls(out)
        self._gates(out)
        self._phases(out)
        self._ledgers_section(out)
        return out.text()


__all__ = ["CONTENT_TYPE", "Exposition", "LedgerScan", "MetricsCollector", "closed"]
