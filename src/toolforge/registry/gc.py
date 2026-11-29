"""Registry garbage collection: remove blobs that nothing can run again, and nothing else.

`toolforge registry gc` calls `collect`. What it may remove:

* the blob of a version whose status is `rejected` and whose last change (`updated_at`, the moment it was rejected) is older than the
  threshold, **unless any other version that is not rejected-and-old still names the same blob** (blobs are content addressed, so
  two versions of identical content share one file);
* a blob that no version names at all (left by a crash between `put` and `attach_blob`), once the file is older than a grace period,
  so a package that is being frozen at this moment is never taken;
* stray `.tmp-*` files in the blob directory, under the same grace period.

What it never touches: registry rows (a version keeps its `code_sha`, its `blob_sha`, its gate results and its status, so history stays
intact), ledgers, approvals, call statistics, and the blob of a version in any other status. A rejected version can never be called
(`ToolNotRunnable`), so losing its blob loses nothing that ran.

`dry_run` is the default everywhere. A dry run reports what would go and removes nothing. Both clocks are injected (`now` for the
rows, `file_clock` for the files), so the tests do not sleep. Proved in `tests/test_registry_gc.py`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from toolforge.registry import Registry, lifecycle

DEFAULT_OLDER_THAN_DAYS = 30
ORPHAN_GRACE_S = (
    3600  # an unreferenced blob younger than this may be a package that is being frozen right now
)


@dataclass(frozen=True)
class Removal:
    """One thing gc removed (or would remove)."""

    kind: str  # "rejected_version", "unreferenced", "stray_temp_file"
    blob_sha: str | None
    bytes: int
    versions: tuple[str, ...] = ()  # name@version labels that named the blob
    path: Path | None = None  # set for a stray temporary file, which has no address


@dataclass
class GcReport:
    dry_run: bool
    older_than_days: int
    removals: list[Removal] = field(default_factory=list)
    kept_shared: list[str] = field(
        default_factory=list
    )  # blobs of old rejected versions that a live version also names
    kept_missing: int = 0  # rejected and old, but the blob was already gone

    @property
    def bytes(self) -> int:
        return sum(r.bytes for r in self.removals)


def _moment(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def collect(
    registry: Registry,
    *,
    older_than_days: int = DEFAULT_OLDER_THAN_DAYS,
    dry_run: bool = True,
    file_clock: Callable[[], float] = time.time,
) -> GcReport:
    """Find (and, unless `dry_run`, remove) the blobs described in the module docstring. The registry's own clock decides what is old."""
    if older_than_days < 0:
        raise ValueError("older_than_days cannot be negative")
    report = GcReport(dry_run=dry_run, older_than_days=older_than_days)
    cutoff = _moment(registry.db.now()) - timedelta(days=older_than_days)
    versions = registry.list_versions()

    named_by_live: set[str] = set()  # blobs a version that is not (rejected and old) still names
    old_rejected: dict[str, list[str]] = {}
    for record in versions:
        if not record.blob_sha:
            continue
        if record.status == lifecycle.REJECTED and _moment(record.updated_at) <= cutoff:
            old_rejected.setdefault(record.blob_sha, []).append(record.label)
        else:
            named_by_live.add(record.blob_sha)

    for sha, labels in sorted(old_rejected.items()):
        if sha in named_by_live:
            report.kept_shared.append(sha)
            continue
        if not registry.blobs.exists(sha):
            report.kept_missing += 1
            continue
        size = registry.blobs.size(sha)
        report.removals.append(Removal("rejected_version", sha, size, tuple(labels)))

    named = named_by_live | set(old_rejected)
    now = file_clock()
    for sha in registry.blobs.addresses():
        if sha in named:
            continue
        if now - registry.blobs.modified_at(sha) < ORPHAN_GRACE_S:
            continue
        report.removals.append(Removal("unreferenced", sha, registry.blobs.size(sha)))
    for path in registry.blobs.stray_files():
        if now - path.stat().st_mtime >= ORPHAN_GRACE_S:
            report.removals.append(Removal("stray_temp_file", None, path.stat().st_size, path=path))

    if not dry_run:
        _apply(registry, report)
    return report


def _apply(registry: Registry, report: GcReport) -> None:
    for removal in report.removals:
        if removal.blob_sha is not None:
            registry.blobs.delete(removal.blob_sha)
        elif removal.path is not None:
            removal.path.unlink(missing_ok=True)
