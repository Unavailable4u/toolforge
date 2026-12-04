"""Backup and restore of a ToolForge data directory (P31): the registry, the blobs, the ledgers and, only when asked, the signing keys.

A backup is one uncompressed tar archive:

```
registry.sqlite3                       a consistent copy made with SQLite's own backup call (never a file copy of a database in use)
blobs/<sha256>.tar.gz                  the frozen packages, each re-hashed while it is read
ledgers/<folder>/.../<name>.jsonl      the hash-chained ledgers (left out by --no-ledgers)
keys/signing.key, signing.pub, trusted/<fp>.pub     only with --with-keys
meta.json                              format, ToolForge version, registry schema version, and the SHA-256 and size of every member above
```

Not in it: Blast Radius reports (derived; `toolforge report` rebuilds them from the ledgers), approval and session files (the registry holds
their rows), and anything else in the folder. Session rows that were open at backup time describe sandboxes that no longer exist; the
registry marks them lost on its next sweep.

Restore treats the archive as hostile, because the person restoring may be recovering from the very accident that damaged it. Security
properties, each proved in `tests/test_registry_backup.py`:

* Nothing is extracted. The archive is read member by member in two passes. The first writes nothing: it accepts only plain files whose
  names match a fixed list of shapes (no link, folder, device, `..`, absolute or backslash path, no name that differs from another only by
  case), each once, within a per-kind size limit and an overall count and size limit, and it hashes every member and compares it with
  `meta.json`, which must name exactly the members that are there. A newer format or registry schema than this ToolForge knows is refused.
  The second pass writes into a fresh folder next to the destination, hashing again as it writes, and it creates every file itself
  (`O_EXCL`, no links followed, mode 0600).
* A header that asks to be read as a very large block (a hostile extension header) is refused before it is read, so a small file cannot
  use up memory.
* The destination must not exist or be an empty folder. The staged copy is checked (SQLite's integrity check, the schema version) and an
  older schema is migrated before the folder is moved into place; on any failure the destination is left as it was.
* The signing keys are not in a backup unless `--with-keys` was given. A key file is restored with mode 0600.

What a backup does not promise: a ledger that is being written while the backup runs may be cut off in its last line, which is the same
cut-off write `toolforge ledger check` reports and readers ignore. Blobs and ledgers are copied after the registry snapshot, so they can
be newer than it; never older.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import tarfile
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from toolforge import __version__
from toolforge.errors import RegistryError, brief
from toolforge.registry.db import MIGRATIONS, Database

FORMAT = 1
META_NAME = "meta.json"
DB_NAME = "registry.sqlite3"
BLOBS_DIR = "blobs"
LEDGERS_DIR = "ledgers"
KEYS_DIR = "keys"

KIB, MIB, GIB = 1024, 1024 * 1024, 1024**3
MAX_MEMBERS = 100_000
MAX_META_BYTES = 32 * MIB
MAX_TOTAL_BYTES = 16 * GIB
LIMITS = {"db": 2 * GIB, "blob": 512 * MIB, "ledger": 64 * MIB, "key": 64 * KIB}
CHUNK = MIB
MAX_HEADER_READ = (
    4 * MIB
)  # tarfile reads an extension header in one piece; nothing legitimate here is larger than a path

_SEGMENT = r"[A-Za-z0-9_][A-Za-z0-9._@+-]{0,119}"
_SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("db", re.compile(re.escape(DB_NAME))),
    ("blob", re.compile(rf"{BLOBS_DIR}/[0-9a-f]{{64}}\.tar\.gz")),
    (
        "ledger",
        re.compile(rf"{LEDGERS_DIR}/(?:{_SEGMENT}/){{1,3}}[A-Za-z0-9_][A-Za-z0-9._@+-]{{0,110}}\.jsonl"),
    ),
    ("key", re.compile(rf"{KEYS_DIR}/(?:signing\.key|signing\.pub|trusted/[A-Za-z0-9._-]{{1,80}}\.pub)")),
)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_STAGE_PREFIX = ".toolforge-"
_NO_FOLLOW = getattr(os, "O_NOFOLLOW", 0)


def classify(name: str) -> str | None:
    """`db`, `blob`, `ledger` or `key` for a member name of the fixed shapes; None for anything else (which a restore refuses)."""
    if not isinstance(name, str) or len(name) > 600:
        return None
    for kind, shape in _SHAPES:
        if shape.fullmatch(name):
            return kind
    return None


def _megabytes(count: int) -> str:
    return f"{count / 1_000_000:.2f} MB" if count >= 10_000 else f"{count} bytes"


# --- results -----------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class BackupResult:
    bytes: int
    blobs: int
    ledgers: int
    keys: int
    schema_version: int
    with_ledgers: bool
    with_keys: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "bytes": self.bytes,
            "blobs": self.blobs,
            "ledgers": self.ledgers,
            "keys": self.keys,
            "schema_version": self.schema_version,
            "with_ledgers": self.with_ledgers,
            "with_keys": self.with_keys,
        }

    def text(self) -> str:
        ledgers = (
            f"{self.ledgers} ledger file{'s' if self.ledgers != 1 else ''}"
            if self.with_ledgers
            else "no ledgers (--no-ledgers)"
        )
        keys = f"{self.keys} key file{'s' if self.keys != 1 else ''}" if self.with_keys else "no signing keys"
        return (
            f"backup written, {_megabytes(self.bytes)}: the registry (schema version {self.schema_version}), "
            f"{self.blobs} blob{'s' if self.blobs != 1 else ''}, {ledgers}, {keys}"
        )


@dataclass(frozen=True)
class RestoreResult:
    members: int
    bytes: int
    blobs: int
    ledgers: int
    keys: int
    schema_from: int
    schema_to: int
    migrated: tuple[int, ...] = ()
    created_by: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "members": self.members,
            "bytes": self.bytes,
            "blobs": self.blobs,
            "ledgers": self.ledgers,
            "keys": self.keys,
            "schema_from": self.schema_from,
            "schema_to": self.schema_to,
            "migrated": list(self.migrated),
            "created_by": self.created_by,
        }

    def text(self) -> str:
        migrated = (
            f"; the registry was migrated from schema version {self.schema_from} to {self.schema_to}"
            if self.migrated
            else ""
        )
        return (
            f"restored {self.members} files, {_megabytes(self.bytes)}: {self.blobs} blob(s), {self.ledgers} ledger file(s), "
            f"{self.keys} key file(s); every hash matched{migrated}"
        )


# --- writing a backup --------------------------------------------------------------------------------------------------------


class _Hashing:
    """A read-only view of exactly `size` bytes of an open file that hashes what passes through it (what `tarfile.addfile` reads)."""

    def __init__(self, handle: BinaryIO, size: int) -> None:
        self._handle, self._left = handle, size
        self.digest = hashlib.sha256()

    def read(self, count: int = -1) -> bytes:
        if count < 0 or count > self._left:
            count = self._left
        data = self._handle.read(count)
        self._left -= len(data)
        self.digest.update(data)
        return data


def _plan(home: Path, staged_db: Path, *, with_ledgers: bool, with_keys: bool) -> list[tuple[str, Path, str]]:
    """`(member name, source file, kind)`, sorted by name. Listed after the registry snapshot was taken."""
    plan: list[tuple[str, Path, str]] = [(DB_NAME, staged_db, "db")]
    blobs = home / BLOBS_DIR
    if blobs.is_dir():
        for entry in sorted(blobs.iterdir()):
            name = f"{BLOBS_DIR}/{entry.name}"
            if classify(name) == "blob":
                plan.append(
                    (name, entry, "blob")
                )  # temporary files and anything else in the folder are not blobs
    if with_ledgers:
        root = home / LEDGERS_DIR
        for current, dirs, names in os.walk(root, followlinks=False):
            dirs.sort()
            for entry_name in sorted(names):
                if not entry_name.endswith(".jsonl"):
                    continue  # reports and other derived files
                path = Path(current) / entry_name
                member = f"{LEDGERS_DIR}/{path.relative_to(root).as_posix()}"
                if classify(member) != "ledger":
                    raise RegistryError(
                        f"the ledger file {entry_name[:60]!r} has a name or depth that a backup cannot carry",
                        code="backup_unsafe_entry",
                        hint="ledger names are made by ToolForge; move the file out of ledgers/ and run the backup again",
                    )
                plan.append((member, path, "ledger"))
    if with_keys:
        keys = home / KEYS_DIR
        for candidate in (keys / "signing.key", keys / "signing.pub"):
            if candidate.exists() or candidate.is_symlink():
                plan.append((f"{KEYS_DIR}/{candidate.name}", candidate, "key"))
        trusted = keys / "trusted"
        if trusted.is_dir():
            for entry in sorted(trusted.iterdir()):
                member = f"{KEYS_DIR}/trusted/{entry.name}"
                if classify(member) == "key":
                    plan.append((member, entry, "key"))
    return sorted(plan, key=lambda item: item[0])


def _snapshot_database(source: Path, target: Path) -> int:
    """Copy the registry with SQLite's backup call into `target` and return its schema version. Raises when the copy is not sound."""
    src = dst = None
    try:
        src = sqlite3.connect(str(source), timeout=5, isolation_level=None)
        src.execute("PRAGMA query_only = ON")
        dst = sqlite3.connect(str(target), isolation_level=None)
        src.backup(
            dst
        )  # one step: the copy is one consistent point in time, and writers are not blocked (WAL)
        dst.execute(
            "PRAGMA journal_mode = DELETE"
        )  # the copy is one self-contained file, with no -wal beside it
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RegistryError(
                "the registry database failed SQLite's integrity check, so it was not backed up",
                code="backup_database_damaged",
                hint="restore the registry from an earlier backup; do not overwrite that backup with this one",
            )
        row = dst.execute("SELECT MAX(version) FROM schema_version").fetchone()
        return int(row[0] or 0)
    except sqlite3.Error as exc:
        raise RegistryError(
            f"the registry database could not be copied ({brief(exc, 120)})",
            code="backup_database_unreadable",
            hint="if another ToolForge process holds a long write, run the backup again in a moment",
        ) from None
    finally:
        for conn in (dst, src):
            if conn is not None:
                conn.close()


def backup(
    home: str | os.PathLike[str],
    out: str | os.PathLike[str],
    *,
    with_ledgers: bool = True,
    with_keys: bool = False,
) -> BackupResult:
    """Write the archive `out` (which must not exist). Nothing is changed in `home`, and `out` appears only when it is complete."""
    base = Path(os.path.abspath(home))
    target = Path(os.path.realpath(out))
    db = base / DB_NAME
    if not db.is_file():
        raise RegistryError(
            "there is no registry in the data directory, so there is nothing to back up",
            code="no_registry",
            hint="check TOOLFORGE_HOME; `toolforge registry list` shows what is there",
        )
    if os.path.lexists(target):
        raise RegistryError(
            f"{target.name!r} already exists",
            code="backup_exists",
            hint="choose a new file name; a backup is never overwritten",
        )
    try:
        target.relative_to(base.resolve())
    except ValueError:
        pass  # outside the data directory, which is what is wanted
    else:
        raise RegistryError(
            "the backup would be written inside the data directory it copies",
            code="backup_inside_home",
            hint="write it somewhere else, ideally on another disk",
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f"{_STAGE_PREFIX}backup-", dir=target.parent))
    partial = stage / "archive.tar"
    try:
        staged_db = stage / DB_NAME
        schema = _snapshot_database(db, staged_db)
        plan = _plan(base, staged_db, with_ledgers=with_ledgers, with_keys=with_keys)
        members: dict[str, dict[str, Any]] = {}
        counts = {"blob": 0, "ledger": 0, "key": 0, "db": 0}
        total = 0
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as archive_file:
            with tarfile.open(fileobj=archive_file, mode="w:", format=tarfile.PAX_FORMAT) as tar:
                for name, source, kind in plan:
                    added = _add_member(tar, name, source, kind)
                    if added is None:
                        continue  # the file went away while the backup ran (a blob that `registry gc` removed)
                    members[name] = added
                    counts[kind] += 1
                    total += added["size"]
                    if total > MAX_TOTAL_BYTES or len(members) >= MAX_MEMBERS:
                        raise RegistryError(
                            "the data directory is larger than a backup can carry",
                            code="backup_too_large",
                            hint=f"a backup holds at most {MAX_MEMBERS} files and {MAX_TOTAL_BYTES // GIB} GB",
                        )
                meta = {
                    "format": FORMAT,
                    "toolforge_version": __version__,
                    "schema_version": schema,
                    "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "with_ledgers": with_ledgers,
                    "with_keys": with_keys,
                    "members": members,
                }
                body = json.dumps(meta, indent=2, sort_keys=True).encode("utf-8")
                tar.addfile(_info(META_NAME, len(body)), io.BytesIO(body))
            archive_file.flush()  # the end-of-archive blocks are written when the tar closes; only then is the file complete
            os.fsync(archive_file.fileno())
        size = partial.stat().st_size
        os.replace(partial, target)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return BackupResult(
        size, counts["blob"], counts["ledger"], counts["key"], schema, with_ledgers, with_keys
    )


def _info(name: str, size: int) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = size, 0o600, 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def _add_member(tar: tarfile.TarFile, name: str, source: Path, kind: str) -> dict[str, Any] | None:
    try:
        descriptor = os.open(source, os.O_RDONLY | _NO_FOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        raise RegistryError(
            f"{source.name!r} could not be opened without following a link",
            code="backup_unsafe_entry",
            hint="ToolForge writes plain files only; move it out of the data directory and run the backup again",
        ) from None
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise RegistryError(
                f"{source.name!r} is not a plain file",
                code="backup_unsafe_entry",
                hint="move it out of the data directory",
            )
        if info.st_size > LIMITS[kind]:
            raise RegistryError(
                f"{source.name!r} is larger than a backup carries for a {kind} ({LIMITS[kind] // MIB} MB)",
                code="backup_too_large",
                hint="move the file aside and run the backup again",
            )
        reader = _Hashing(
            handle, info.st_size
        )  # the size is fixed now, so a ledger that grows meanwhile is copied up to this point
        tar.addfile(_info(name, info.st_size), reader)
        digest = reader.digest.hexdigest()
    if kind == "blob" and digest != PurePosixPath(name).name.removesuffix(".tar.gz"):
        raise RegistryError(
            f"blob {PurePosixPath(name).name[:12]} is corrupt: its content no longer matches its name",
            code="blob_corrupt",
            hint="restore the blob from an earlier backup, or submit the tool again, then run this backup again",
        )
    return {"size": info.st_size, "sha256": digest}


# --- reading a backup --------------------------------------------------------------------------------------------------------


class _HeaderTooLarge(OSError):
    pass


class _Bounded:
    """The archive file as `tarfile` sees it. A read larger than `MAX_HEADER_READ` can only be an extension header, which is refused."""

    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle

    def read(self, count: int | None = -1) -> bytes:
        if count is None or count < 0 or count > MAX_HEADER_READ:
            raise _HeaderTooLarge("an extension header asks to be read as a very large block")
        return self._handle.read(count)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._handle.seek(offset, whence)

    def tell(self) -> int:
        return self._handle.tell()

    def close(self) -> None:
        self._handle.close()


def _refuse(message: str, code: str, hint: str | None = None) -> RegistryError:
    return RegistryError(message, code=code, hint=hint)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("a key appears twice")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")


@dataclass
class _Scan:
    members: dict[str, tuple[int, str, str]] = field(default_factory=dict)  # name -> (size, sha256, kind)
    meta: dict[str, Any] = field(default_factory=dict)
    total: int = 0


def _open_archive(path: Path) -> tuple[tarfile.TarFile, BinaryIO]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise _refuse(
            "the backup file does not exist", "backup_missing", "check the path of the .tar file"
        ) from None
    except OSError as exc:
        raise _refuse(
            f"the backup file cannot be read ({exc.strerror or 'an operating system error'})",
            "backup_unreadable",
        ) from None
    if not stat.S_ISREG(info.st_mode):
        raise _refuse(
            "the backup is not a regular file (it is a link, a folder or a device)", "backup_unreadable"
        )
    try:
        handle = open(path, "rb")  # closed by the caller, after the archive
    except OSError:
        raise _refuse("the backup file cannot be opened", "backup_unreadable") from None
    try:
        archive = tarfile.open(fileobj=_Bounded(handle), mode="r:")  # "r:" is an uncompressed tar only
    except (tarfile.TarError, EOFError, OSError, ValueError):
        handle.close()
        raise _refuse(
            "the file is not a ToolForge backup: it is not a readable, uncompressed tar archive",
            "backup_unreadable",
            "backups come from `toolforge registry backup`",
        ) from None
    return archive, handle


def _members(archive: tarfile.TarFile) -> Iterator[tarfile.TarInfo]:
    count = 0
    for member in archive:
        count += 1
        if count > MAX_MEMBERS + 1:
            raise _refuse(
                f"the backup holds more than {MAX_MEMBERS} files",
                "backup_too_many_members",
                "do not restore this archive",
            )
        yield member


def _check_member(member: tarfile.TarInfo) -> tuple[str, str | None]:
    """`(name, kind)`; kind is None for `meta.json`. Raises for a name, a type or a size that a backup never holds."""
    name = member.name
    shown = brief(name, 40)
    kind = None if name == META_NAME else classify(name)
    if name != META_NAME and kind is None:
        raise _refuse(
            f"the backup holds a member that is not part of the format ({shown!r})",
            "backup_member_unsafe",
            "a backup holds the registry, blobs, ledgers and keys under fixed names and nothing else; do not restore it",
        )
    if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or not member.isreg() or member.issparse():
        raise _refuse(
            f"{shown!r} is not a plain file (it is a link, a folder, a device or a sparse file)",
            "backup_member_unsafe",
            "do not restore this archive",
        )
    limit = MAX_META_BYTES if kind is None else LIMITS[kind]
    if member.size < 0 or member.size > limit:
        raise _refuse(
            f"{shown!r} is larger than its limit of {limit // KIB} KB",
            "backup_member_too_large",
            "do not restore this archive",
        )
    return name, kind


def _stream(archive: tarfile.TarFile, member: tarfile.TarInfo, sink: Callable[[bytes], None]) -> int:
    handle = archive.extractfile(member)
    if handle is None:
        raise _refuse("a member of the backup could not be read", "backup_unreadable")
    seen = 0
    while block := handle.read(CHUNK):
        seen += len(block)
        sink(block)
    return seen


def _hash_member(archive: tarfile.TarFile, member: tarfile.TarInfo, *, keep: bool) -> tuple[int, str, bytes]:
    """`(bytes read, SHA-256, the bytes when `keep`)`. Only `meta.json` is kept in memory."""
    digest = hashlib.sha256()
    kept: list[bytes] = []

    def sink(block: bytes) -> None:
        digest.update(block)
        if keep:
            kept.append(block)

    return _stream(archive, member, sink), digest.hexdigest(), b"".join(kept)


def _scan(path: Path) -> _Scan:
    """Pass one: read and hash every member and check the archive against `meta.json`. Writes nothing anywhere."""
    scan = _Scan()
    folded_names: set[str] = set()
    meta_body: bytes | None = None
    archive, handle = _open_archive(path)
    try:
        with archive:
            for member in _members(archive):
                name, kind = _check_member(member)
                if name.casefold() in folded_names:
                    raise _refuse(
                        f"the backup holds {brief(name, 40)!r} twice (or two names that differ only by case)",
                        "backup_member_duplicate",
                        "do not restore this archive",
                    )
                folded_names.add(name.casefold())
                size, digest, body = _hash_member(archive, member, keep=kind is None)
                if size != member.size:
                    raise _refuse(
                        f"{brief(name, 40)!r} is shorter than its header says",
                        "backup_unreadable",
                        "the archive is cut off",
                    )
                if kind is None:
                    meta_body = body
                    continue
                scan.members[name] = (size, digest, kind)
                scan.total += size
                if scan.total > MAX_TOTAL_BYTES:
                    raise _refuse(
                        f"the backup holds more than {MAX_TOTAL_BYTES // GIB} GB",
                        "backup_member_too_large",
                        "do not restore it",
                    )
    except _HeaderTooLarge:
        raise _refuse(
            "the backup holds a header that asks to be read as a very large block",
            "backup_member_unsafe",
            "do not restore this archive",
        ) from None
    except (tarfile.TarError, EOFError, OSError, ValueError, UnicodeError):
        raise _refuse(
            "the backup is damaged or cut off and cannot be read to the end",
            "backup_unreadable",
            "use an earlier backup",
        ) from None
    finally:
        handle.close()
    scan.meta = _read_meta(meta_body, scan)
    return scan


def _read_meta(body: bytes | None, scan: _Scan) -> dict[str, Any]:
    if body is None:
        raise _refuse(
            f"the backup has no {META_NAME}",
            "backup_meta_missing",
            "it is incomplete or was not made by `toolforge registry backup`",
        )
    try:
        meta = json.loads(
            body.decode("utf-8"), object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant
        )
    except (ValueError, UnicodeError):
        raise _refuse(
            f"{META_NAME} is not valid JSON", "backup_meta_invalid", "do not restore this archive"
        ) from None
    if not isinstance(meta, dict):
        raise _refuse(
            f"{META_NAME} is not a JSON object", "backup_meta_invalid", "do not restore this archive"
        )
    fmt = meta.get("format")
    if isinstance(fmt, int) and not isinstance(fmt, bool) and fmt > FORMAT:
        raise _refuse(
            "the backup was made by a newer ToolForge and has a format this one does not know",
            "backup_too_new",
            "upgrade ToolForge, then restore it",
        )
    schema = meta.get("schema_version")
    newest = max(m.version for m in MIGRATIONS)
    if not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
        raise _refuse(
            f"{META_NAME} has no valid schema_version", "backup_meta_invalid", "do not restore this archive"
        )
    if schema > newest:
        raise _refuse(
            f"the backup's registry is at schema version {schema}, newer than this ToolForge knows ({newest})",
            "registry_too_new",
            "upgrade ToolForge, then restore it",
        )
    listed = meta.get("members")
    flags_ok = isinstance(meta.get("with_ledgers"), bool) and isinstance(meta.get("with_keys"), bool)
    version = meta.get("toolforge_version")
    if (
        fmt != FORMAT
        or not isinstance(listed, dict)
        or not flags_ok
        or not isinstance(version, str)
        or len(version) > 40
    ):
        raise _refuse(
            f"{META_NAME} is not the shape of a ToolForge backup",
            "backup_meta_invalid",
            "do not restore this archive",
        )
    if set(listed) != set(scan.members):
        unlisted = len(set(scan.members) - set(listed))
        absent = len(set(listed) - set(scan.members))
        raise _refuse(
            f"the members of the backup are not the ones {META_NAME} lists ({unlisted} not listed, {absent} missing)",
            "backup_incomplete",
            "the archive was changed or cut off; do not restore it",
        )
    for name, (size, digest, _kind) in scan.members.items():
        entry = listed[name]
        recorded = entry.get("sha256") if isinstance(entry, dict) else None
        if not isinstance(recorded, str) or not _SHA256.fullmatch(recorded) or entry.get("size") != size:
            raise _refuse(
                f"{META_NAME} describes {brief(name, 40)!r} wrongly",
                "backup_meta_invalid",
                "do not restore this archive",
            )
        if recorded != digest:
            raise _refuse(
                f"{brief(name, 40)!r} does not match its recorded SHA-256; the archive was changed or damaged",
                "backup_hash_mismatch",
                "do not restore this archive; use an earlier backup",
            )
    kinds = {kind for _size, _digest, kind in scan.members.values()}
    if DB_NAME not in scan.members:
        raise _refuse(
            "the backup holds no registry database", "backup_incomplete", "do not restore this archive"
        )
    if ("ledger" in kinds and not meta["with_ledgers"]) or ("key" in kinds and not meta["with_keys"]):
        raise _refuse(
            f"{META_NAME} disagrees with what the backup holds",
            "backup_meta_invalid",
            "do not restore this archive",
        )
    return meta


# --- restoring ---------------------------------------------------------------------------------------------------------------


def _check_destination(dest: Path) -> None:
    if dest.is_symlink():
        raise _refuse(
            "the destination is a link",
            "restore_destination_unsafe",
            "give a folder that does not exist yet, or an empty one",
        )
    if not os.path.lexists(dest):
        return
    if not dest.is_dir():
        raise _refuse(
            "the destination exists and is not a folder",
            "restore_destination_unsafe",
            "give a new or empty folder",
        )
    if any(dest.iterdir()):
        raise _refuse(
            "the destination folder is not empty, so nothing was restored",
            "restore_destination_not_empty",
            "restore into a new or empty folder; an existing data directory is never merged or overwritten",
        )


def _write_member(
    root: Path, name: str, archive: tarfile.TarFile, member: tarfile.TarInfo, expect: tuple[int, str, str]
) -> None:
    """Create one file under `root` ourselves, hashing again as it is written, and refuse it if it is not what pass one saw."""
    target = root.joinpath(*PurePosixPath(name).parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.parent.resolve().relative_to(root.resolve())
    except ValueError:
        raise _refuse(
            "a member would be written outside the destination", "backup_member_unsafe", "nothing was kept"
        ) from None
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NO_FOLLOW, 0o600)
    digest = hashlib.sha256()
    with os.fdopen(descriptor, "wb") as out:

        def sink(block: bytes) -> None:
            digest.update(block)
            out.write(block)

        size = _stream(archive, member, sink)
    if size != expect[0] or digest.hexdigest() != expect[1]:
        raise _refuse(
            f"{brief(name, 40)!r} changed while it was being restored",
            "backup_hash_mismatch",
            "the archive was modified during the restore; nothing was kept",
        )


def _extract(source: Path, stage: Path, scan: _Scan) -> None:
    """Pass two: write every member into `stage`, which nobody else can see yet."""
    archive, handle = _open_archive(source)
    written = 0
    try:
        with archive:
            for member in _members(archive):
                name, kind = _check_member(member)
                if kind is None:
                    continue
                expected = scan.members.get(name)
                if expected is None:
                    raise _refuse(
                        "the backup changed while it was being restored",
                        "backup_hash_mismatch",
                        "nothing was kept",
                    )
                _write_member(stage, name, archive, member, expected)
                written += 1
    except _HeaderTooLarge:
        raise _refuse(
            "the backup changed while it was being restored", "backup_hash_mismatch", "nothing was kept"
        ) from None
    except (tarfile.TarError, EOFError, ValueError, UnicodeError):
        raise _refuse(
            "the backup could not be read to the end while restoring", "backup_unreadable", "nothing was kept"
        ) from None
    except OSError as exc:
        raise _refuse(
            f"the restore could not write its files ({exc.strerror or 'an operating system error'})",
            "restore_failed",
            "check free space and permissions; nothing was kept",
        ) from None
    finally:
        handle.close()
    if written != len(scan.members):
        raise _refuse(
            "the backup changed while it was being restored", "backup_hash_mismatch", "nothing was kept"
        )


def _database_version(path: Path) -> int:
    """The schema version of a database file, read without opening it for writing, after SQLite's integrity check."""
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        raise _refuse(
            "the registry database in the backup cannot be read",
            "backup_database_damaged",
            "use an earlier backup",
        ) from None
    if not ok:
        raise _refuse(
            "the registry database in the backup failed SQLite's integrity check",
            "backup_database_damaged",
            "use an earlier backup",
        )
    return int(row[0] or 0)


def restore(archive_path: str | os.PathLike[str], into: str | os.PathLike[str]) -> RestoreResult:
    """Restore `archive_path` into the new or empty folder `into`. On any failure `into` is exactly as it was."""
    dest = Path(os.path.abspath(into))
    source = Path(archive_path)
    _check_destination(dest)
    scan = _scan(source)  # pass one: writes nothing
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f"{_STAGE_PREFIX}restore-", dir=dest.parent))
    moved = False
    try:
        _extract(source, stage, scan)
        for folder in (BLOBS_DIR, LEDGERS_DIR):
            (stage / folder).mkdir(exist_ok=True)
        for current, dirs, _names in os.walk(stage):
            Path(current).chmod(0o700)  # a folder made on the way to a file gets the default mode otherwise
            dirs.sort()
        staged_db = stage / DB_NAME
        found = _database_version(staged_db)
        newest = max(m.version for m in MIGRATIONS)
        if found > newest:  # whatever the meta said: the database itself decides
            raise _refuse(
                f"the registry in the backup is at schema version {found}, newer than this ToolForge knows ({newest})",
                "registry_too_new",
                "upgrade ToolForge, then restore it",
            )
        if found != scan.meta["schema_version"]:
            raise _refuse(
                f"{META_NAME} says schema version {scan.meta['schema_version']} but the database is at {found}",
                "backup_meta_invalid",
                "do not restore this archive",
            )
        db = Database(staged_db)  # opening applies the migrations an older registry still needs
        try:
            schema_to = db.schema_version()
        finally:
            db.close()
        for leftover in (staged_db.with_name(DB_NAME + "-wal"), staged_db.with_name(DB_NAME + "-shm")):
            with contextlib.suppress(FileNotFoundError):
                leftover.unlink()
        if dest.is_dir():
            dest.rmdir()  # empty: checked above
        os.replace(stage, dest)
        moved = True
    finally:
        if not moved:
            shutil.rmtree(stage, ignore_errors=True)
    counts = {"blob": 0, "ledger": 0, "key": 0, "db": 0}
    for _size, _digest, kind in scan.members.values():
        counts[kind] += 1
    return RestoreResult(
        members=len(scan.members),
        bytes=scan.total,
        blobs=counts["blob"],
        ledgers=counts["ledger"],
        keys=counts["key"],
        schema_from=found,
        schema_to=schema_to,
        migrated=tuple(range(found + 1, schema_to + 1)),
        created_by=str(scan.meta["toolforge_version"]),
    )


__all__ = ["BackupResult", "RestoreResult", "backup", "classify", "restore"]
