"""`toolforge registry gc` (P21): what it removes, what it never touches, and that a dry run changes nothing.

The registry's clock and the file clock are injected, so nothing here sleeps.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from toolforge.cli import main
from toolforge.models.package import ToolPackage
from toolforge.registry import Registry, VersionRecord, gc, lifecycle

Make = Callable[..., ToolPackage]


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 7, 1, 9, 0, 0, tzinfo=UTC)

    def __call__(self) -> str:
        return self.now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)

    def epoch(self) -> float:
        return self.now.timestamp()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def registry(tmp_path: Path, clock: Clock) -> Iterator[Registry]:
    with Registry(tmp_path / "home", clock=clock) as reg:
        yield reg


def frozen(registry: Registry, make_package: Make, name: str, version: str = "1.0.0") -> VersionRecord:
    record = registry.add_version(make_package(name, version), created_by="agent")
    registry.attach_blob(record.id, registry.blobs.put(f"bytes of {name} {version}".encode()))
    found = registry.get_version(record.id)
    assert found is not None
    return found


def reject(registry: Registry, record: VersionRecord) -> None:
    registry.transition(record.id, lifecycle.VERIFYING, actor="pipeline")
    registry.transition(record.id, lifecycle.REJECTED, actor="pipeline")


def age_file(registry: Registry, sha: str, clock: Clock, seconds: float) -> None:
    path = registry.blobs.root / f"{sha}.tar.gz"
    stamp = clock.epoch() - seconds
    os.utime(path, (stamp, stamp))


def run(registry: Registry, clock: Clock, **kwargs: object) -> gc.GcReport:
    return gc.collect(registry, file_clock=clock.epoch, **kwargs)  # type: ignore[arg-type]


def test_an_old_rejected_version_loses_its_blob_and_keeps_its_row(
    registry: Registry, make_package: Make, clock: Clock
) -> None:
    record = frozen(registry, make_package, "word_count")
    reject(registry, record)
    clock.advance(days=31)

    report = run(registry, clock, older_than_days=30, dry_run=False)

    assert [r.kind for r in report.removals] == ["rejected_version"]
    assert not registry.blobs.exists(record.blob_sha or "")
    row = registry.get_version(record.id)
    assert row is not None
    assert row.status == "rejected" and row.code_sha == record.code_sha and row.blob_sha == record.blob_sha


def test_a_rejected_version_younger_than_the_threshold_keeps_its_blob(
    registry: Registry, make_package: Make, clock: Clock
) -> None:
    record = frozen(registry, make_package, "word_count")
    reject(registry, record)
    clock.advance(days=29)

    report = run(registry, clock, older_than_days=30, dry_run=False)

    assert report.removals == []
    assert registry.blobs.exists(record.blob_sha or "")


def test_the_threshold_is_the_one_asked_for(registry: Registry, make_package: Make, clock: Clock) -> None:
    record = frozen(registry, make_package, "word_count")
    reject(registry, record)
    clock.advance(days=8)

    assert run(registry, clock, older_than_days=30).removals == []
    assert len(run(registry, clock, older_than_days=7).removals) == 1


@pytest.mark.parametrize(
    "path",
    [
        (),
        (lifecycle.VERIFYING,),
        (lifecycle.VERIFYING, lifecycle.VERIFIED_BASIC),
        (lifecycle.VERIFYING, lifecycle.VERIFIED, lifecycle.ACTIVE),
        (lifecycle.VERIFYING, lifecycle.VERIFIED, lifecycle.ACTIVE, lifecycle.QUARANTINED),
    ],
)
def test_a_version_in_any_other_status_never_loses_its_blob(
    registry: Registry, make_package: Make, clock: Clock, path: tuple[str, ...]
) -> None:
    record = frozen(registry, make_package, "word_count")
    for status in path:
        edge = lifecycle.EDGES[(registry.get_version(record.id).status, status)]  # type: ignore[union-attr]
        registry.transition(
            record.id,
            status,
            actor=lifecycle.OPERATOR if edge.operator_only else "pipeline",
            reason="because" if edge.reason_required else None,
        )
    age_file(registry, record.blob_sha or "", clock, 400 * 86400)
    clock.advance(days=400)

    report = run(registry, clock, older_than_days=0, dry_run=False)

    assert report.removals == []
    assert registry.blobs.exists(record.blob_sha or "")


def test_a_blob_shared_with_a_version_in_use_is_kept(
    registry: Registry, make_package: Make, clock: Clock
) -> None:
    """Blobs are content addressed: two versions with the same bytes share one file. Rejecting one must not break the other."""
    shared = registry.blobs.put(b"the same frozen package")
    rejected = registry.add_version(make_package("word_count", "1.0.0"), created_by="agent")
    live = registry.add_version(make_package("word_count", "1.1.0"), created_by="agent")
    registry.attach_blob(rejected.id, shared)
    registry.attach_blob(live.id, shared)
    reject(registry, rejected)
    clock.advance(days=60)

    report = run(registry, clock, older_than_days=30, dry_run=False)

    assert report.removals == [] and report.kept_shared == [shared]
    assert registry.blobs.exists(shared)


def test_a_blob_that_no_version_names_goes_once_it_is_past_the_grace_period(
    registry: Registry, make_package: Make, clock: Clock
) -> None:
    orphan = registry.blobs.put(b"left behind by a crash")
    age_file(registry, orphan, clock, gc.ORPHAN_GRACE_S + 60)

    report = run(registry, clock, dry_run=False)

    assert [(r.kind, r.blob_sha) for r in report.removals] == [("unreferenced", orphan)]
    assert not registry.blobs.exists(orphan)


def test_a_fresh_unreferenced_blob_is_left_alone_because_a_package_may_be_mid_freeze(
    registry: Registry, make_package: Make, clock: Clock
) -> None:
    fresh = registry.blobs.put(b"just stored, not attached yet")
    age_file(registry, fresh, clock, 30)

    report = run(registry, clock, dry_run=False)

    assert report.removals == []
    assert registry.blobs.exists(fresh)


def test_stray_temporary_files_go_only_when_old(registry: Registry, clock: Clock) -> None:
    old, new = registry.blobs.root / ".tmp-old", registry.blobs.root / ".tmp-new"
    old.write_bytes(b"x" * 10)
    new.write_bytes(b"y")
    os.utime(old, (clock.epoch() - gc.ORPHAN_GRACE_S - 5,) * 2)
    os.utime(new, (clock.epoch() - 5,) * 2)

    report = run(registry, clock, dry_run=False)

    assert [r.kind for r in report.removals] == ["stray_temp_file"]
    assert not old.exists() and new.exists()


def test_a_dry_run_is_the_default_and_changes_nothing(
    registry: Registry, make_package: Make, clock: Clock
) -> None:
    record = frozen(registry, make_package, "word_count")
    reject(registry, record)
    orphan = registry.blobs.put(b"orphan")
    age_file(registry, orphan, clock, gc.ORPHAN_GRACE_S + 60)
    clock.advance(days=31)
    before = sorted(p.name for p in registry.blobs.root.iterdir())

    report = run(registry, clock)

    assert report.dry_run and len(report.removals) == 2 and report.bytes > 0
    assert sorted(p.name for p in registry.blobs.root.iterdir()) == before


def test_gc_never_touches_rows_or_ledgers(
    registry: Registry, make_package: Make, clock: Clock, tmp_path: Path
) -> None:
    record = frozen(registry, make_package, "word_count")
    reject(registry, record)
    ledgers = registry.home / "ledgers" / "word_count@1.0.0"
    ledgers.mkdir(parents=True)
    ledger = ledgers / "run-1.jsonl"
    ledger.write_text('{"type": "forge.rejected"}\n', encoding="utf-8")
    clock.advance(days=45)
    rows_before = [(v.id, v.status, v.code_sha, v.blob_sha) for v in registry.list_versions()]

    run(registry, clock, older_than_days=30, dry_run=False)

    assert [(v.id, v.status, v.code_sha, v.blob_sha) for v in registry.list_versions()] == rows_before
    assert ledger.read_text(encoding="utf-8") == '{"type": "forge.rejected"}\n'


def test_a_rejected_version_whose_blob_is_already_gone_is_counted_not_an_error(
    registry: Registry, make_package: Make, clock: Clock
) -> None:
    record = frozen(registry, make_package, "word_count")
    reject(registry, record)
    registry.blobs.delete(record.blob_sha or "")
    clock.advance(days=40)

    report = run(registry, clock, older_than_days=30, dry_run=False)

    assert report.removals == [] and report.kept_missing == 1


def test_a_negative_threshold_is_refused(registry: Registry) -> None:
    with pytest.raises(ValueError):
        gc.collect(registry, older_than_days=-1)


# --- the command ------------------------------------------------------------------------------------------------------


@pytest.fixture
def home_registry(tmp_home: Path, make_package: Make) -> Iterator[tuple[Registry, VersionRecord]]:
    """A registry in the directory the CLI opens, with one rejected version whose rejection is far in the past."""
    clock = Clock()
    clock.advance(days=-90)
    with Registry(tmp_home, clock=clock) as reg:
        record = frozen(reg, make_package, "word_count")
        reject(reg, record)
        yield reg, record


def test_the_command_is_a_dry_run_unless_told_otherwise(
    home_registry: tuple[Registry, VersionRecord], capsys: pytest.CaptureFixture[str]
) -> None:
    registry, record = home_registry

    assert main(["registry", "gc"]) == 0
    out = capsys.readouterr().out

    assert "would remove" in out and "dry run" in out and "word_count@1.0.0" in out
    assert registry.blobs.exists(record.blob_sha or "")


def test_the_command_removes_with_no_dry_run(
    home_registry: tuple[Registry, VersionRecord], capsys: pytest.CaptureFixture[str]
) -> None:
    registry, record = home_registry

    assert main(["registry", "gc", "--no-dry-run", "--older-than", "30"]) == 0
    out = capsys.readouterr().out

    assert "removed" in out and "never touched" in out and "dry run" not in out
    assert not registry.blobs.exists(record.blob_sha or "")
    assert registry.find_version("word_count", "1.0.0") is not None


def test_the_command_json_says_what_it_did(
    home_registry: tuple[Registry, VersionRecord], capsys: pytest.CaptureFixture[str]
) -> None:
    _, record = home_registry

    assert main(["registry", "gc", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert payload["dry_run"] is True and payload["older_than_days"] == 30
    assert payload["removals"] == [
        {
            "kind": "rejected_version",
            "blob_sha": record.blob_sha,
            "bytes": payload["bytes"],
            "versions": ["word_count@1.0.0"],
        }
    ]


def test_a_negative_age_on_the_command_line_says_what_to_do(
    tmp_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["registry", "gc", "--older-than", "-3"]) == 1
    assert "cannot be negative" in capsys.readouterr().err
