"""Demand signals (P30): the `demand` table, what `DemandRecorder` stores, what it refuses to store, and how rows are pruned."""

from __future__ import annotations

import shlex
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from toolforge.config import Settings
from toolforge.registry.db import MIGRATIONS, Database
from toolforge.services import demand
from toolforge.services.demand import DemandRecorder, build_command, clean_query, demand_key, list_wanted

START = datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC)
LOW = [{"name": "x", "confidence": "low"}]
GOOD = [{"name": "x", "confidence": "high"}]


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, at: datetime = START) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **delta: float) -> None:
        self.at += timedelta(**delta)


@pytest.fixture
def db(tmp_path: Path):
    database = Database(tmp_path / "r.sqlite3")
    yield database
    database.close()


def settings(tmp_path: Path, **overrides) -> Settings:
    return Settings(home=tmp_path / "home", **overrides)


def rows(db: Database) -> list[dict]:
    return [dict(r) for r in db.query("SELECT * FROM demand ORDER BY first_seen, key")]


# --- the migration ---------------------------------------------------------------------------------------------------------


def test_the_migration_is_appended_and_creates_the_table(db: Database) -> None:
    migration = next(
        m for m in MIGRATIONS if m.name == "demand signals"
    )  # later patches append after it, so not `[-1]`
    assert migration.version == 5 and MIGRATIONS.index(migration) == 4
    columns = [r["name"] for r in db.query("PRAGMA table_info(demand)")]
    assert columns == ["key", "query", "count", "first_seen", "last_seen", "best_confidence"]


def test_an_older_database_gains_the_table_on_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from toolforge.registry import db as db_module

    path = tmp_path / "old.sqlite3"
    monkeypatch.setattr(
        db_module, "MIGRATIONS", MIGRATIONS[:4]
    )  # what a database had before this table (versions 1 to 4)
    old = Database(path)
    assert old.schema_version() == 4 and not old.query("SELECT name FROM sqlite_master WHERE name = 'demand'")
    old.close()
    monkeypatch.undo()
    new = Database(path)
    assert new.schema_version() == MIGRATIONS[-1].version >= 5 and new.query(
        "SELECT name FROM sqlite_master WHERE name = 'demand'"
    )
    new.close()


# --- keys and cleaning -----------------------------------------------------------------------------------------------------


def test_two_phrasings_of_one_need_share_a_key() -> None:
    assert demand_key("count words in a file") == demand_key("words in a file, count")
    assert demand_key("Count WORDS in a file!") == demand_key("count words in a file")
    assert demand_key("counting words in texts") == demand_key("count word in text")  # the registry's stemmer
    assert demand_key("count words in a file") != demand_key("count lines in a file")
    assert demand_key("!!! ...") is None


def test_two_phrasings_share_one_row_and_count_twice(tmp_path: Path, db: Database) -> None:
    clock = Clock()
    recorder = DemandRecorder(db, settings(tmp_path), clock=clock)
    assert recorder.record("count words in a file", [])
    clock.advance(minutes=5)
    assert recorder.record("words in a file, count", LOW)
    [row] = rows(db)
    assert row["count"] == 2 and row["query"] == "count words in a file"  # the first phrasing is kept
    assert row["first_seen"] == "2026-11-01T12:00:00.000Z" and row["last_seen"] == "2026-11-01T12:05:00.000Z"
    assert row["best_confidence"] == "low"  # the best seen: one search found a low match


def test_best_confidence_never_goes_back_down(tmp_path: Path, db: Database) -> None:
    recorder = DemandRecorder(db, settings(tmp_path), clock=Clock())
    recorder.record("render a gantt chart", LOW)
    recorder.record("render a gantt chart", [])
    assert rows(db)[0]["best_confidence"] == "low"


def test_a_hostile_query_is_stored_cleaned_and_capped(tmp_path: Path, db: Database) -> None:
    hostile = "find​ the‮ word\x00s\x1b[31m in\n\n\ta   file " + "pad " * 100
    recorder = DemandRecorder(db, settings(tmp_path), clock=Clock())
    assert recorder.record(hostile, [])
    stored = rows(db)[0]["query"]
    assert len(stored) <= demand.MAX_QUERY_CHARS
    assert stored.startswith("find the words[31m in a file pad")
    assert not any(ch in stored for ch in ("​", "‮", "\x00", "\x1b", "\n", "\t"))
    assert "  " not in stored
    assert clean_query(None) == "" and clean_query(42) == ""


def test_a_query_that_looks_like_it_holds_a_secret_is_not_stored(tmp_path: Path, db: Database) -> None:
    recorder = DemandRecorder(db, settings(tmp_path), clock=Clock())
    aws = "AKIA" + "QWERTYUIOP" + "ASDFGH"
    github = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2
    for query in (
        f"call s3 with key {aws}",
        f"use token {github} to list my repos",
        f'auth with api_key="{github}"',
    ):
        assert recorder.record(query, []) is False
    # Hidden by an invisible character in the raw text, found once it is cleaned.
    assert recorder.record("key AKIA​" + "QWERTYUIOP" + "ASDFGH", []) is False
    assert rows(db) == []


def test_a_query_without_any_word_is_not_recorded(tmp_path: Path, db: Database) -> None:
    recorder = DemandRecorder(db, settings(tmp_path), clock=Clock())
    assert recorder.record("?!? ... ---", []) is False and rows(db) == []


def test_a_search_with_a_usable_match_records_nothing(tmp_path: Path, db: Database) -> None:
    recorder = DemandRecorder(db, settings(tmp_path), clock=Clock())
    assert recorder.record("count words", GOOD) is False
    assert recorder.record("count words", [{"confidence": "medium"}, {"confidence": "low"}]) is False
    assert rows(db) == []


def test_a_recording_failure_is_swallowed(tmp_path: Path, db: Database) -> None:
    recorder = DemandRecorder(db, settings(tmp_path), clock=Clock())
    db.close()  # every write now raises
    assert recorder.record("count words in a file", []) is False


# --- retention and the cap -------------------------------------------------------------------------------------------------


def test_rows_older_than_the_retention_are_pruned_when_a_row_is_recorded(
    tmp_path: Path, db: Database
) -> None:
    clock = Clock()
    recorder = DemandRecorder(db, settings(tmp_path, demand_retention_days=10), clock=clock)
    recorder.record("parse an ics calendar", [])
    clock.advance(days=9)
    recorder.record("convert heic to png", [])
    assert len(rows(db)) == 2
    clock.advance(days=2)  # the first is 11 days old now, the second 2
    recorder.record("resize a png", [])
    assert sorted(r["query"] for r in rows(db)) == ["convert heic to png", "resize a png"]


def test_list_wanted_hides_rows_past_retention_without_a_new_recording(tmp_path: Path, db: Database) -> None:
    clock = Clock()
    DemandRecorder(db, settings(tmp_path, demand_retention_days=10), clock=clock).record("parse ics", [])
    later = Clock(START + timedelta(days=11))
    assert list_wanted(db, settings(tmp_path, demand_retention_days=10), clock=later) == []
    assert len(list_wanted(db, settings(tmp_path, demand_retention_days=30), clock=later)) == 1


def test_retention_zero_keeps_nothing(tmp_path: Path, db: Database) -> None:
    clock = Clock()
    DemandRecorder(db, settings(tmp_path), clock=clock).record("parse an ics calendar", [])
    assert len(rows(db)) == 1
    off = settings(tmp_path, demand_retention_days=0)
    assert list_wanted(db, off, clock=clock) == []  # hidden at once
    assert DemandRecorder(db, off, clock=clock).record("convert heic to png", []) is False
    assert rows(db) == []  # and deleted at the next miss


def test_the_row_cap_drops_the_stalest_and_rarest_first(tmp_path: Path, db: Database) -> None:
    clock = Clock()
    recorder = DemandRecorder(db, settings(tmp_path, demand_max_rows=3), clock=clock)
    recorder.record("old and popular", [])
    recorder.record("old and popular", [])
    recorder.record("old and rare", [])
    clock.advance(days=1)
    recorder.record("newer and rare", [])
    assert len(rows(db)) == 3
    clock.advance(days=1)
    recorder.record("newest", [])  # four rows: one must go, from the oldest day, the rarer of the two
    assert sorted(r["query"] for r in rows(db)) == ["newer and rare", "newest", "old and popular"]
    clock.advance(days=1)
    recorder.record("brand new", [])  # the oldest day now holds only the popular one, so it goes
    assert sorted(r["query"] for r in rows(db)) == ["brand new", "newer and rare", "newest"]


def test_list_wanted_orders_by_count_and_filters_by_min_count(tmp_path: Path, db: Database) -> None:
    clock = Clock()
    cfg = settings(tmp_path)
    recorder = DemandRecorder(db, cfg, clock=clock)
    for query, times in (("convert heic to png", 3), ("parse ics calendar", 1), ("diff two pdfs", 2)):
        for _ in range(times):
            recorder.record(query, [])
    wanted = list_wanted(db, cfg, clock=clock)
    assert [(w.query, w.count) for w in wanted] == [
        ("convert heic to png", 3),
        ("diff two pdfs", 2),
        ("parse ics calendar", 1),
    ]
    assert [w.query for w in list_wanted(db, cfg, min_count=2, clock=clock)] == [
        "convert heic to png",
        "diff two pdfs",
    ]
    assert len(list_wanted(db, cfg, limit=1, clock=clock)) == 1


# --- the build command -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "count words in a file",
        "it's $(rm -rf ~) `id`; echo pwned",
        "--help me parse ics",
        "a 'quoted' \"goal\"",
    ],
)
def test_the_build_command_is_shell_quoted(query: str) -> None:
    command = build_command(query)
    parts = shlex.split(command)
    assert parts[:2] == ["toolforge", "build"]
    goal = parts[2:]
    if goal[0] == "--":
        goal = goal[1:]
    assert goal == [query]
