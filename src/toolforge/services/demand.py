"""Demand signals: which tools agents ask for and do not find (P30).

A `forge_find` that returns nothing, or whose best match has `low` confidence, says something about a missing capability. `DemandRecorder`
counts those searches in the registry's `demand` table so that the operator can see them (`toolforge wanted`, the dashboard's Wanted page)
and decide what to build. Nothing here builds anything: the page and the command only suggest `toolforge build "<goal>"`, which still goes
through every gate and approval.

What is stored, and why it is the least that is useful (stated for the operator in `docs/registry.md`):

* **One row per need, not per search.** `key` is the SHA-256 of the query's words, lower-cased, lightly stemmed (`search.stem`), de-duplicated
  and sorted, so "count words in a file" and "words in a file, count" are one row. A query with no word in it is not recorded.
* **The query is agent text.** It is cleaned (`textsafety.sanitize`: no invisible or control characters), its whitespace is collapsed and it
  is capped at `MAX_QUERY_CHARS`. Before anything is stored, the raw and the cleaned text are scanned with `secretscan`; a query that looks
  like it holds a secret is not stored at all, not even its count. Only the first phrasing of a need is kept; later ones raise the count.
* **No caller identity.** No session, client or agent id is stored: a row is a count and two times.
* **It is pruned.** On every recording, rows not seen for `demand_retention_days` are deleted, then the table is cut to `demand_max_rows`
  (the rows last seen on the oldest day go first, and among those the rarest). With a retention of 0 nothing is stored and every row is
  deleted at the next miss. `list_wanted` also hides rows past retention, so turning retention down takes effect on the page at once.

**Agents can never read this table.** A query is one agent's text, and showing it to another agent would open a channel between them.
`list_wanted` is in `toolforge.server.tools.OPERATOR_ONLY`, so the server package can never import it, no meta tool reads the table, and the
`forge_find` reply is the same whether or not a recording was made. A recording failure is logged and swallowed: it never changes what the
agent is told.

Proven by `tests/test_demand.py` (keys, cleaning, the secret rule, failure isolation, retention and the cap with an injected clock),
`tests/test_server_demand.py` (through `forge_find`) and `tests/test_server_tools.py::test_server_never_imports_operator_actions`.
"""

from __future__ import annotations

import hashlib
import logging
import re
import shlex
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from toolforge.config import Settings
from toolforge.registry.db import Database
from toolforge.registry.search import stem
from toolforge.textsafety import sanitize
from toolforge.verify import secretscan

log = logging.getLogger(__name__)

MAX_QUERY_CHARS = 200
MAX_LIST = 500
# `best_confidence` values, worst first. A search with no result at all is `none`; one whose best match is `low` is `low`.
CONFIDENCES = ("none", "low")
_WORD = re.compile(r"[^\W_]+")
_SPACE = re.compile(r"\s+")


def _iso(moment: datetime) -> str:
    """The registry's timestamp format (`db.utc_now`): UTC, milliseconds, ending in `Z`, so that strings compare like times."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _now() -> datetime:
    return datetime.now(UTC)


def clean_query(query: Any) -> str:
    """The query as it may be stored: no invisible or control characters, whitespace collapsed, at most `MAX_QUERY_CHARS`."""
    text = sanitize(query if isinstance(query, str) else "", max_chars=4 * MAX_QUERY_CHARS)
    text = _SPACE.sub(" ", text).strip()
    return text[:MAX_QUERY_CHARS].rstrip()


def demand_key(query: str) -> str | None:
    """SHA-256 of the sorted, normalised words of `query`, or None when it has no word. Word order and repeats do not matter."""
    words = sorted({stem(word) for word in _WORD.findall(query.lower())})
    if not words:
        return None
    return hashlib.sha256(" ".join(words).encode("utf-8")).hexdigest()


def holds_secret(*texts: str) -> bool:
    """True when `secretscan` finds anything secret-shaped in any of the texts."""
    return any(secretscan.scan(text, "query") for text in texts if text)


def miss_confidence(results: Sequence[Any]) -> str | None:
    """`none` for no result, `low` when the best result has low confidence, None when the search found something usable."""
    if not results:
        return "none"
    first = results[0]
    level = first.get("confidence") if isinstance(first, dict) else getattr(first, "confidence", None)
    return "low" if level == "low" else None


@dataclass(frozen=True)
class Wanted:
    """One row of the operator's view. `query` is agent text that has been cleaned, still to be shown as text, never as markup."""

    query: str
    count: int
    first_seen: str
    last_seen: str
    best_confidence: str
    build_command: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_command(query: str) -> str:
    """`toolforge build '<goal>'`, shell-quoted so that pasting it can never run anything else. A goal that starts with `-` is put after `--`
    so that it is not read as an option."""
    goal = query.strip()
    return "toolforge build " + ("-- " if goal.startswith("-") else "") + shlex.quote(goal)


class DemandRecorder:
    """Counts `forge_find` misses. One per server; it shares the registry's database and writes through its transactions."""

    def __init__(
        self, db: Database, settings: Settings, *, clock: Callable[[], datetime] | None = None
    ) -> None:
        self._db = db
        self._settings = settings
        self._clock = clock or _now

    def record(self, query: Any, results: Sequence[Any]) -> bool:
        """Count one search if it was a miss. Returns True when a row was written. Never raises: a failure is logged and ignored."""
        try:
            return self._record(query, results)
        except Exception:  # a recording problem must never reach the agent's answer
            log.warning("could not record a forge_find miss", exc_info=True)
            return False

    def _record(self, query: Any, results: Sequence[Any]) -> bool:
        level = miss_confidence(results)
        if level is None:
            return False
        retention = self._settings.demand_retention_days
        now = self._clock()
        if retention <= 0:
            self.prune(now)  # retention 0 keeps nothing: what is left from before goes too
            return False
        raw = query if isinstance(query, str) else ""
        cleaned = clean_query(raw)
        if not cleaned or holds_secret(raw, cleaned):
            return False
        key = demand_key(cleaned)
        if key is None:
            return False
        stamp = _iso(now)
        with self._db.transaction() as conn:
            row = conn.execute("SELECT best_confidence FROM demand WHERE key = ?", (key,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO demand (key, query, count, first_seen, last_seen, best_confidence) VALUES (?, ?, 1, ?, ?, ?)",
                    (key, cleaned, stamp, stamp, level),
                )
            else:
                best = max(row["best_confidence"], level, key=CONFIDENCES.index)
                conn.execute(
                    "UPDATE demand SET count = count + 1, last_seen = ?, best_confidence = ? WHERE key = ?",
                    (stamp, best, key),
                )
            self._prune(conn, now)
        return True

    def prune(self, now: datetime | None = None) -> int:
        """Apply retention and the row cap now. Returns how many rows were deleted."""
        with self._db.transaction() as conn:
            return self._prune(conn, now or self._clock())

    def _prune(self, conn: Any, now: datetime) -> int:
        retention = self._settings.demand_retention_days
        if retention <= 0:
            return conn.execute("DELETE FROM demand").rowcount
        cutoff = _iso(now - timedelta(days=retention))
        removed = conn.execute("DELETE FROM demand WHERE last_seen < ?", (cutoff,)).rowcount
        extra = (
            conn.execute("SELECT COUNT(*) AS n FROM demand").fetchone()["n"] - self._settings.demand_max_rows
        )
        if extra > 0:
            # The stalest day first, then the rarest on that day, then the stalest moment; `key` makes the order total.
            removed += conn.execute(
                "DELETE FROM demand WHERE key IN (SELECT key FROM demand "
                "ORDER BY substr(last_seen, 1, 10) ASC, count ASC, last_seen ASC, key ASC LIMIT ?)",
                (extra,),
            ).rowcount
        return removed


def list_wanted(
    db: Database,
    settings: Settings,
    *,
    min_count: int = 1,
    limit: int = 100,
    clock: Callable[[], datetime] | None = None,
) -> list[Wanted]:
    """The needs agents searched for and did not find, most asked first. Operator only: the server package may never import this."""
    retention = settings.demand_retention_days
    if retention <= 0:
        return []
    cutoff = _iso((clock or _now)() - timedelta(days=retention))
    rows = db.query(
        "SELECT query, count, first_seen, last_seen, best_confidence FROM demand "
        "WHERE count >= ? AND last_seen >= ? ORDER BY count DESC, last_seen DESC, key ASC LIMIT ?",
        (max(1, int(min_count)), cutoff, max(1, min(int(limit), MAX_LIST))),
    )
    out: list[Wanted] = []
    for row in rows:
        query = clean_query(
            row["query"]
        )  # cleaned again on the way out: the row may predate a stricter cleaner
        out.append(
            Wanted(
                query=query,
                count=int(row["count"]),
                first_seen=row["first_seen"],
                last_seen=row["last_seen"],
                best_confidence=row["best_confidence"],
                build_command=build_command(query),
            )
        )
    return out


__all__ = [
    "CONFIDENCES",
    "MAX_QUERY_CHARS",
    "DemandRecorder",
    "Wanted",
    "build_command",
    "clean_query",
    "demand_key",
    "holds_secret",
    "list_wanted",
    "miss_confidence",
]
