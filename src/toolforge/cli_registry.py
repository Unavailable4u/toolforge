"""`toolforge registry list`, `show`, `gc`, `backup` and `restore`.

`list` and `show` are read-only views: they change nothing and run no tool code. `gc` (P21) removes blob files only, never rows or ledgers,
and is a dry run unless told otherwise (`registry/gc.py` says exactly what it may remove). `backup` and `restore` (P31) copy the data
directory to one archive and back (`registry/backup.py` says what is in it and how a hostile archive is refused); `backup` changes nothing
in the data directory and `restore` writes only into a new or empty folder. Text that came from a tool author (description, when_to_use) is shown with
control characters replaced, so a hostile manifest cannot move the operator's cursor or hide text. A missing measurement is shown
as "not measured", never as 0.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from toolforge import cli_ledger
from toolforge.config import load_settings
from toolforge.errors import ToolForgeError
from toolforge.registry import Registry, VersionRecord
from toolforge.registry import backup as registry_backup
from toolforge.registry import gc as registry_gc
from toolforge.registry.db import STATS_MIN_CALLS, Stats

_LIST_HINT = "see what exists with `toolforge registry list`"


def _plain(value: object, limit: int = 300) -> str:
    text = str(value)
    return "".join(char if char.isprintable() else "?" for char in text)[:limit]


def _rate(stats: Stats) -> str:
    if stats.success_rate is None:
        return "not measured"
    return f"{stats.success_rate * 100:.0f}% of last {stats.recent_calls}"


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows)) if rows else len(headers[i])
        for i in range(len(headers))
    ]
    lines = ["  ".join(headers[i].ljust(widths[i]) for i in range(len(headers))).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    lines += ["  ".join(row[i].ljust(widths[i]) for i in range(len(headers))).rstrip() for row in rows]
    return "\n".join(lines)


def _version_json(registry: Registry, record: VersionRecord) -> dict[str, Any]:
    stats = registry.stats(record.id)
    return {
        "id": record.id,
        "name": record.name,
        "version": record.version,
        "status": record.status,
        "code_sha": record.code_sha,
        "blob_sha": record.blob_sha,
        "created_by": record.created_by,
        "parent_version": record.parent_version,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "uses": stats.uses,
        "success_rate": stats.success_rate,  # null means not measured
    }


def _versions_table(registry: Registry, records: Sequence[VersionRecord]) -> str:
    rows = []
    for record in records:
        stats = registry.stats(record.id)
        rows.append(
            [
                _plain(record.name),
                _plain(record.version),
                record.status,
                str(stats.uses),
                _rate(stats),
                _plain(record.created_at),
            ]
        )
    return _table(["NAME", "VERSION", "STATUS", "USES", "SUCCESS RATE", "CREATED"], rows)


def _cmd_list(args: argparse.Namespace) -> int:
    with Registry.from_settings(load_settings()) as registry:
        records = registry.list_versions()
        if args.json:
            print(json.dumps({"versions": [_version_json(registry, r) for r in records]}, indent=2))
            return 0
        print(_versions_table(registry, records))
        print(f"\n{len(records)} version{'s' if len(records) != 1 else ''}")
    return 0


def _split_target(target: str) -> tuple[str, str | None]:
    name, at, version = target.partition("@")
    if not name or (at and not version):
        raise ToolForgeError(
            f"{_plain(target, 80)!r} is not a tool name or name@version",
            code="invalid_target",
            hint="write it as word_count or word_count@1.0.0",
        )
    return name, (version if at else None)


def _cmd_show(args: argparse.Namespace) -> int:
    name, version = _split_target(args.target)
    with Registry.from_settings(load_settings()) as registry:
        if version is None:
            return _show_tool(registry, name, as_json=args.json)
        record = registry.find_version(name, version)
        if record is None:
            raise ToolForgeError(
                f"no version {_plain(name, 60)}@{_plain(version, 40)}",
                code="unknown_version",
                hint=_LIST_HINT,
            )
        return _show_version(registry, record, as_json=args.json)


def _show_tool(registry: Registry, name: str, *, as_json: bool) -> int:
    tool = registry.get_tool(name)
    if tool is None:
        raise ToolForgeError(f"no tool called {_plain(name, 60)!r}", code="unknown_tool", hint=_LIST_HINT)
    records = registry.list_versions(name=name)
    if as_json:
        payload = {
            "name": tool.name,
            "active_version": tool.active_version,
            "created_at": tool.created_at,
            "versions": [_version_json(registry, r) for r in records],
        }
        print(json.dumps(payload, indent=2))
        return 0
    print(f"tool: {_plain(tool.name)}")
    print(f"active version: {_plain(tool.active_version) if tool.active_version else 'none'}")
    print(f"registered: {_plain(tool.created_at)}\n")
    print(_versions_table(registry, records))
    print(f"\ndetails of one version: toolforge registry show {_plain(tool.name)}@<version>")
    return 0


def _permissions_line(record: VersionRecord) -> str:
    permissions = record.permissions
    network = ", ".join(_plain(h, 80) for h in permissions.get("network", [])) or "none"
    secrets = ", ".join(_plain(s, 40) for s in permissions.get("secrets", [])) or "none"
    return f"network: {network}; secrets: {secrets}; caller files: {'yes' if permissions.get('inputs') else 'no'}"


def _show_version(registry: Registry, record: VersionRecord, *, as_json: bool) -> int:
    gates = registry.gate_results(record.id)
    approvals = [a for a in registry.list_approvals() if a.version_id == record.id]
    if as_json:
        payload = _version_json(registry, record)
        payload["manifest"] = record.manifest
        payload["gates"] = [
            {
                "gate": g.gate,
                "status": g.status,
                "detail": g.detail,
                "started_at": g.started_at,
                "finished_at": g.finished_at,
            }
            for g in gates
        ]
        payload["approvals"] = [
            {
                "id": a.id,
                "status": a.status,
                "requested": a.requested,
                "decided_by": a.decided_by,
                "decided_at": a.decided_at,
            }
            for a in approvals
        ]
        print(json.dumps(payload, indent=2))
        return 0
    stats = registry.stats(record.id)
    manifest = record.manifest
    print(f"{_plain(record.name)} {_plain(record.version)}  [{record.status}]")
    print(f"  description:  {_plain(manifest.get('description', ''), 600)}")
    print(f"  when to use:  {_plain(manifest.get('when_to_use', '')) or '(not given)'}")
    print(f"  permissions:  {_permissions_line(record)}")
    print(f"  code sha:     {record.code_sha}")
    print(f"  blob sha:     {record.blob_sha or 'not frozen yet'}")
    print(f"  parent:       {_plain(record.parent_version) if record.parent_version else 'none'}")
    print(
        f"  created:      {_plain(record.created_at)} by {_plain(record.created_by)}; updated {_plain(record.updated_at)}"
    )
    note = f" (needs {STATS_MIN_CALLS} calls)" if stats.success_rate is None else ""
    print(f"  calls:        {stats.uses} used; success rate {_rate(stats)}{note}")
    print("\ngates:")
    if gates:
        print(
            _table(
                ["GATE", "STATUS", "FINISHED"],
                [[_plain(g.gate, 20), g.status, _plain(g.finished_at)] for g in gates],
            )
        )
    else:
        print("  none recorded yet")
    if approvals:
        print("\napprovals:")
        print(
            _table(
                ["ID", "STATUS", "DECIDED BY"],
                [[str(a.id), a.status, _plain(a.decided_by or "-", 80)] for a in approvals],
            )
        )
    return 0


def _megabytes(count: int) -> str:
    return f"{count / 1_000_000:.2f} MB" if count >= 10_000 else f"{count} bytes"


_GC_KINDS = {
    "rejected_version": "rejected, older than the threshold",
    "unreferenced": "named by no version",
    "stray_temp_file": "left by an interrupted write",
}


def _cmd_gc(args: argparse.Namespace) -> int:
    if args.older_than < 0:
        raise ToolForgeError(
            "--older-than cannot be negative", code="invalid_value", hint="give a number of days such as 30"
        )
    with Registry.from_settings(load_settings()) as registry:
        report = registry_gc.collect(registry, older_than_days=args.older_than, dry_run=args.dry_run)
    if args.json:
        print(
            json.dumps(
                {
                    "dry_run": report.dry_run,
                    "older_than_days": report.older_than_days,
                    "bytes": report.bytes,
                    "removals": [
                        {
                            "kind": r.kind,
                            "blob_sha": r.blob_sha,
                            "bytes": r.bytes,
                            "versions": list(r.versions),
                        }
                        for r in report.removals
                    ],
                    "kept_shared": report.kept_shared,
                    "kept_missing": report.kept_missing,
                },
                indent=2,
            )
        )
        return 0
    verb = "would remove" if report.dry_run else "removed"
    for removal in report.removals:
        what = _plain(removal.blob_sha[:12]) if removal.blob_sha else "temporary file"
        labels = f" ({', '.join(_plain(v, 80) for v in removal.versions)})" if removal.versions else ""
        print(f"{verb} {what}{labels}: {_GC_KINDS[removal.kind]}, {_megabytes(removal.bytes)}")
    if report.kept_shared:
        print(f"kept {len(report.kept_shared)} blob(s) that a version still in use also names")
    count = len(report.removals)
    print(f"\n{verb} {count} file{'s' if count != 1 else ''}, {_megabytes(report.bytes)}")
    print("rows, ledgers and approvals are never touched")
    if report.dry_run:
        print("this was a dry run; add --no-dry-run to remove them")
    return 0


_KEY_WARNING = (
    "warning: this archive holds your private signing key (keys/signing.key). Anyone who can read the file can sign tools as you.\n"
    "         Keep it as private as the key itself; do not put it anywhere shared or synced."
)


def _cmd_backup(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.with_keys:
        print(_KEY_WARNING, file=sys.stderr)
    result = registry_backup.backup(
        settings.home, args.out, with_ledgers=not args.no_ledgers, with_keys=args.with_keys
    )
    if args.json:
        print(json.dumps(result.as_dict(), indent=2))
        return 0
    print(result.text())
    if not args.with_keys:
        print("signing keys are not in it; add --with-keys if you want them (see docs/operations.md)")
    return 0


def _cmd_restore(args: argparse.Namespace) -> int:
    result = registry_backup.restore(args.archive, args.into)
    check = None
    if result.ledgers:
        try:
            check = cli_ledger.check_ledgers(args.into)
        except ToolForgeError as exc:  # MiniLocker is not installed: the restore is done, the check is not
            check = exc
    if args.json:
        payload = result.as_dict()
        if isinstance(check, cli_ledger.LedgerReport):
            payload["ledger_check"] = {
                "ok": check.ok,
                "verified": check.verified,
                "failed": len(check.failed),
            }
        print(json.dumps(payload, indent=2))
        return 0
    print(result.text())
    if isinstance(check, cli_ledger.LedgerReport):
        if check.ok:
            print(f"ledger check: all {check.verified} restored ledger files verify")
        else:
            print(
                f"warning: {len(check.failed)} restored ledger file(s) do not verify (they were already damaged in the backup); "
                "run `toolforge ledger check` against the restored folder for the details",
                file=sys.stderr,
            )
    elif check is not None:
        print(
            "ledger check: not run here; run `toolforge ledger check` against the restored folder",
            file=sys.stderr,
        )
    print("to use it: set TOOLFORGE_HOME to the restored folder")
    return 0


def _cmd_help(args: argparse.Namespace) -> int:
    args.registry_parser.print_help()
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    registry = subparsers.add_parser(
        "registry",
        help="look at registered tools and their versions",
        description="Look at the registry in $TOOLFORGE_HOME, remove blobs that nothing can run again (gc), or copy it to one archive "
        "and back (backup, restore).",
    )
    registry.set_defaults(handler=_cmd_help, registry_parser=registry)
    commands = registry.add_subparsers(dest="registry_command", metavar="<command>")

    listing = commands.add_parser("list", help="list every version with its status and call statistics")
    listing.add_argument("--json", action="store_true", help="print JSON instead of a table")
    listing.set_defaults(handler=_cmd_list)

    show = commands.add_parser(
        "show",
        help="show one tool (its versions) or one version (manifest summary, gates, approvals, statistics)",
        description="Show a tool by name, or one version as name@version.",
    )
    show.add_argument("target", help="a tool name such as word_count, or a version such as word_count@1.0.0")
    show.add_argument("--json", action="store_true", help="print JSON instead of text")
    show.set_defaults(handler=_cmd_show)

    collect = commands.add_parser(
        "gc",
        help="remove blobs of old rejected versions and blobs no version names (a dry run unless --no-dry-run)",
        description="Remove blob files only. Registry rows, ledgers and approvals are never touched, so every version keeps its "
        "code_sha and its history. A blob that a version in use also names is kept.",
    )
    collect.add_argument(
        "--dry-run",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="report what would be removed and remove nothing (the default); --no-dry-run removes it",
    )
    collect.add_argument(
        "--older-than",
        type=int,
        default=registry_gc.DEFAULT_OLDER_THAN_DAYS,
        metavar="DAYS",
        help=f"a rejected version counts as old after this many days (default {registry_gc.DEFAULT_OLDER_THAN_DAYS})",
    )
    collect.add_argument("--json", action="store_true", help="print JSON instead of text")
    collect.set_defaults(handler=_cmd_gc)

    save = commands.add_parser(
        "backup",
        help="write the registry, blobs and ledgers to one archive (signing keys only with --with-keys)",
        description="Write OUT.tar: a consistent copy of the SQLite file (made with SQLite's own backup call), the blobs, the ledgers, "
        "and meta.json with the SHA-256 of every member. OUT.tar must not exist and must be outside $TOOLFORGE_HOME. "
        "Nothing in $TOOLFORGE_HOME is changed.",
    )
    save.add_argument("out", metavar="OUT.tar", help="the archive to write; it is never overwritten")
    save.add_argument(
        "--no-ledgers",
        action="store_true",
        help="leave the ledgers out (the history cannot be proved after a restore)",
    )
    save.add_argument(
        "--with-keys",
        action="store_true",
        help="also include keys/ (your PRIVATE signing key; the archive then needs the care the key does)",
    )
    save.add_argument("--json", action="store_true", help="print JSON instead of text")
    save.set_defaults(handler=_cmd_backup)

    load = commands.add_parser(
        "restore",
        help="restore a backup into a new or empty folder, checking every hash first",
        description="Restore IN.tar into DIR. DIR must not exist or must be empty. The archive is checked as hostile input before "
        "anything is written: plain files only, safe names, size limits, every SHA-256 matched, and a registry newer than this "
        "ToolForge is refused. An older registry is migrated. Then point TOOLFORGE_HOME at DIR.",
    )
    load.add_argument("archive", metavar="IN.tar", help="a backup made by `toolforge registry backup`")
    load.add_argument(
        "--into", required=True, metavar="DIR", help="a folder that does not exist yet, or an empty one"
    )
    load.add_argument("--json", action="store_true", help="print JSON instead of text")
    load.set_defaults(handler=_cmd_restore)


__all__ = ["register"]
