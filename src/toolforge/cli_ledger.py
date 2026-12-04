"""`toolforge ledger check`: prove that the hash chain of every ledger file still holds (P31).

A ledger is MiniLocker's hash chain: every event carries the hash of the one before it, so an event that was edited, removed from the
middle or moved shows up as a broken link. `check_ledgers` reads every `*.jsonl` file under `$TOOLFORGE_HOME/ledgers/` (or one
version's folder) through `toolforge.ledger` (`read_ledger`, `verify_chain`: the code the dashboard, the Blast Radius report and bundle
import already use) and reports, for each file that fails, the first broken link by line. It reads only: nothing is repaired, moved or
written, and no sandbox is started.

What it can and cannot tell you (`tests/test_cli_ledger.py` builds each case):

* An edited line, a deleted or reordered event, an unreadable line, a file cut off in the middle of a line, an empty file and a file whose
  last line has no line ending are all reported.
* A file cut off exactly after a complete event still verifies. A hash chain proves that nothing in it was changed or taken out of the
  middle; it cannot prove that the end is the end. `--json` prints each file's last hash (`head`) so a person can keep it and compare later.
* A version that has gate results in the registry but no verification ledger is reported as missing. A deleted call ledger cannot be
  noticed, because the registry does not record call ledger names.
* A run that is writing right now can look like a cut-off last line for a moment; run the check again.

Exit code 0 when every file verifies and nothing is missing, 1 otherwise. Without MiniLocker (`git submodule update --init`) it cannot
verify anything and says so.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import stat
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from toolforge import ledger as ledger_io
from toolforge import textsafety
from toolforge.config import load_settings
from toolforge.errors import ToolForgeError

LEDGERS_DIR = "ledgers"
VERIFY_PREFIX = "verify-"
SUFFIX = ".jsonl"
MAX_FILES = 100_000  # more than this is not a ledger folder; the check says it stopped rather than claim it covered everything
DB_NAME = "registry.sqlite3"

_PART = r"[A-Za-z0-9][A-Za-z0-9._+-]{0,119}"
_TARGET = re.compile(rf"^{_PART}@{_PART}$")
_UNPARSEABLE = re.compile(r"^line (\d+): unparseable$")
_EVENT_INDEX = re.compile(r"^event (\d+):")
_SHOWN = 160


def _plain(value: object, limit: int = _SHOWN) -> str:
    return textsafety.sanitize(value, max_chars=limit)


@dataclass(frozen=True)
class FileCheck:
    """One ledger file. `line` is the 1-based line of the first problem; `head` is the hash of the last event when the chain holds."""

    file: str  # relative to `ledgers/`, with `/` separators
    events: int
    ok: bool
    line: int | None = None
    problem: str | None = None
    head: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "events": self.events,
            "ok": self.ok,
            "line": self.line,
            "problem": self.problem,
            "head": self.head,
        }


@dataclass
class LedgerReport:
    files: list[FileCheck] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # versions that should have a ledger and have none
    notes: list[str] = field(default_factory=list)  # what was not checked, and why
    complete: bool = True  # False when the file limit stopped the walk

    @property
    def failed(self) -> list[FileCheck]:
        return [f for f in self.files if not f.ok]

    @property
    def verified(self) -> int:
        return sum(1 for f in self.files if f.ok)

    @property
    def ok(self) -> bool:
        return not self.failed and not self.missing and self.complete

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "files_checked": len(self.files),
            "verified": self.verified,
            "failed": len(self.failed),
            "missing": list(self.missing),
            "complete": self.complete,
            "notes": list(self.notes),
            "files": [f.as_dict() for f in self.files],
        }

    def text(self) -> str:
        lines: list[str] = []
        for item in self.failed:
            where = f" line {item.line}" if item.line is not None else ""
            lines.append(f"FAILED   {_plain(item.file)}{where}: {item.problem}")
        lines += [f"MISSING  {_plain(entry)}" for entry in self.missing]
        if not self.complete:
            lines.append(f"STOPPED  more than {MAX_FILES} ledger files; the rest were not checked")
        lines += [f"note: {note}" for note in self.notes]
        count = len(self.files)
        summary = (
            f"{count} ledger file{'s' if count != 1 else ''} checked: {self.verified} verified, "
            f"{len(self.failed)} failed, {len(self.missing)} missing"
        )
        lines.append(summary if self.ok else f"{summary}\nthe check did not pass; see docs/operations.md")
        return "\n".join(lines)


def check_target(target: str) -> str:
    """`NAME@VERSION` as the folder name it names, or `ToolForgeError`. Nothing else can reach outside `ledgers/`."""
    if not _TARGET.fullmatch(target):
        raise ToolForgeError(
            f"{_plain(target, 60)!r} is not a tool version",
            code="invalid_target",
            hint="write it as word_count@1.0.0",
        )
    return target


# --- one file ----------------------------------------------------------------------------------------------------------------


def _data_lines(path: Path) -> list[int]:
    """The 1-based line numbers of the lines that are not blank: the numbering of MiniLocker's event index."""
    numbers: list[int] = []
    with open(path, "rb") as handle:
        for number, raw in enumerate(handle, start=1):
            if raw.strip():
                numbers.append(number)
    return numbers


def _ends_with_newline(path: Path) -> bool:
    with open(path, "rb") as handle:
        handle.seek(-1, os.SEEK_END)
        return handle.read(1) == b"\n"


def _bad(rel: str, problem: str, *, events: int = 0, line: int | None = None) -> FileCheck:
    return FileCheck(rel, events, False, line, problem)


def check_file(path: Path, rel: str) -> FileCheck:
    """Verify one ledger file. Never raises for a bad file; a missing MiniLocker raises `SandboxUnavailable`."""
    try:
        info = path.lstat()
    except OSError:
        return _bad(rel, "the file cannot be read")
    if not stat.S_ISREG(info.st_mode):
        return _bad(
            rel, "this is a link or another special file; ledger files are plain files and are not followed"
        )
    if info.st_size == 0:
        return _bad(
            rel, "the file is empty; a ledger always holds an event, so it was cut off or never finished"
        )
    try:
        events, problem = ledger_io.read_ledger(path)
    except ValueError:  # MiniLocker's reader decodes the file as text; bytes that are not UTF-8 are a damaged file, not a crash
        return _bad(rel, "the file is not valid text (an edit or damage changed its bytes)")
    try:
        numbers = _data_lines(path)
    except OSError:
        return _bad(rel, "the file cannot be read", events=len(events))
    if problem is not None:
        match = _UNPARSEABLE.match(problem)
        if match:
            index = int(match.group(1))
            line = numbers[index] if index < len(numbers) else None
            return _bad(
                rel,
                f"a line is not a valid event (the file was edited or damaged here); {len(events)} events before it parse",
                events=len(events),
                line=line,
            )
        return _bad(rel, problem, events=len(events))
    if not events:
        return _bad(rel, "the file holds no events", events=0)
    if len(numbers) > len(
        events
    ):  # MiniLocker's reader ignores a last line that does not parse, which is a cut-off write
        return _bad(
            rel,
            "the last line is incomplete (the file was cut off, or a run is writing to it right now)",
            events=len(events),
            line=numbers[len(events)],
        )
    ok, message = ledger_io.verify_chain(events)
    if not ok:
        match = _EVENT_INDEX.match(message)
        index = int(match.group(1)) if match else None
        line = numbers[index] if index is not None and index < len(numbers) else None
        return _bad(
            rel, f"{_plain(message, 120)}; this is the first broken link", events=len(events), line=line
        )
    try:
        terminated = _ends_with_newline(path)
    except OSError:
        terminated = True
    if not terminated:
        return _bad(
            rel,
            "the file does not end with a line ending (it was cut off; the next event would be glued to this line)",
            events=len(events),
            line=numbers[-1],
        )
    head = events[-1].get("hash")
    return FileCheck(rel, len(events), True, head=head if isinstance(head, str) else None)


# --- the walk ----------------------------------------------------------------------------------------------------------------


def _discover(root: Path) -> tuple[list[tuple[str, Path]], bool]:
    """`(name relative to root, path)` of every `*.jsonl` entry under `root`, sorted, and whether the walk finished. Links are listed, not followed."""
    found: list[tuple[str, Path]] = []
    if not root.is_dir():
        return found, True
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            if not name.endswith(SUFFIX):
                continue
            if len(found) >= MAX_FILES:
                return found, False
            path = Path(current) / name
            found.append((path.relative_to(root).as_posix(), path))
    return found, True


def _versions_with_gate_results(home: Path) -> tuple[set[str] | None, str | None]:
    """The labels (`name@version`) that have gate results, read without migrating or writing. `(None, why)` when it cannot be read."""
    db = home / DB_NAME
    if not db.is_file():
        return None, "there is no registry here, so versions that lost their ledgers were not looked for"
    try:
        conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            rows = conn.execute(
                "SELECT DISTINCT v.name || '@' || v.version FROM versions v JOIN gate_results g ON g.version_id = v.id"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return None, "the registry could not be read, so versions that lost their ledgers were not looked for"
    return {str(row[0]) for row in rows}, None


def check_ledgers(home: str | os.PathLike[str], *, tool: str | None = None) -> LedgerReport:
    """Verify every ledger under `home` (or only `tool`, a `NAME@VERSION`). Reads only."""
    base = Path(
        os.path.abspath(home)
    )  # absolute: a relative TOOLFORGE_HOME must work, and a file URI needs it
    label = check_target(tool) if tool is not None else None
    root = base / LEDGERS_DIR / label if label else base / LEDGERS_DIR
    report = LedgerReport()
    entries, report.complete = _discover(root)
    for rel, path in entries:
        report.files.append(check_file(path, rel if label is None else f"{label}/{rel}"))
    labels, why = _versions_with_gate_results(base)
    if why:
        report.notes.append(why)
    expected: list[str] = []
    if labels is not None:
        expected = sorted(labels) if label is None else ([label] if label in labels else [])
    for name in expected:
        folder = base / LEDGERS_DIR / name
        try:
            has_verification = any(
                p.name.startswith(VERIFY_PREFIX) and p.name.endswith(SUFFIX)
                for p in folder.iterdir()
                if p.is_file()
            )
        except OSError:
            has_verification = False
        if not has_verification:
            report.missing.append(f"{name}: it has gate results but no verification ledger")
    if label is not None and not entries and not report.missing:
        report.missing.append(f"{label}: there are no ledger files for it on this machine")
    return report


# --- the command -------------------------------------------------------------------------------------------------------------


def _cmd_check(args: argparse.Namespace) -> int:
    settings = load_settings()
    report = check_ledgers(settings.home, tool=args.tool)
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        print(report.text())
    return 0 if report.ok else 1


def _cmd_help(args: argparse.Namespace) -> int:
    args.ledger_parser.print_help()
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    ledger = subparsers.add_parser(
        "ledger",
        help="check that the hash-chained ledgers have not been edited",
        description="Read the ledgers under $TOOLFORGE_HOME and prove that their hash chains hold. Nothing is changed.",
    )
    ledger.set_defaults(handler=_cmd_help, ledger_parser=ledger)
    commands = ledger.add_subparsers(dest="ledger_command", metavar="<command>")
    check = commands.add_parser(
        "check",
        help="verify every ledger file (or one version's) and report the first broken link of each failure",
        description="Verify the hash chain of every ledger file under $TOOLFORGE_HOME/ledgers, or of one version's folder. "
        "Exit code 0 when every file verifies and no version has lost its ledger, 1 otherwise. "
        "A file cut off exactly after a complete event still verifies; see docs/operations.md.",
    )
    check.add_argument(
        "--tool", metavar="NAME@VERSION", help="check only this version's ledgers, such as word_count@1.0.0"
    )
    check.add_argument(
        "--json", action="store_true", help="print JSON (with each file's last hash) instead of text"
    )
    check.set_defaults(handler=_cmd_check)


__all__: Sequence[str] = ["FileCheck", "LedgerReport", "check_file", "check_ledgers", "register"]
