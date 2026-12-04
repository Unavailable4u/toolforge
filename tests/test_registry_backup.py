"""Backup and restore (P31): the round trip, the keys rule, the migration rules and every hostile archive, refused before anything is written."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import tarfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from toolforge.cli import main
from toolforge.cli_ledger import check_ledgers
from toolforge.errors import RegistryError
from toolforge.ledger import ToolforgeLedger
from toolforge.registry import Registry, backup
from toolforge.registry import db as registry_db

pytestmark = pytest.mark.usefixtures("minilocker")

LABEL = "word_count@1.0.0"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tables(path: Path) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(path)
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'tool_search%'"
            )
        ]
        return {
            name: sorted(conn.execute(f"SELECT * FROM {name}").fetchall(), key=repr)  # noqa: S608 (table names from sqlite_master)
            for name in sorted(names)
        }
    finally:
        conn.close()


def blob_map(home: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in (home / "blobs").glob("*.tar.gz")}


def ledger_map(home: Path) -> dict[str, bytes]:
    return {p.relative_to(home).as_posix(): p.read_bytes() for p in (home / "ledgers").rglob("*.jsonl")}


@pytest.fixture
def home(tmp_path: Path, make_package: Callable[..., Any]) -> Iterator[Path]:
    """A data directory with versions in several states, blobs, calls with and without phases, ledgers and keys."""
    root = tmp_path / "source-home"
    with Registry(root) as registry:
        for version in ("1.0.0", "1.1.0"):
            record = registry.add_version(make_package("word_count", version), created_by="agent")
            blob = registry.blobs.put(f"frozen package {version}".encode())
            registry.attach_blob(record.id, blob)
            registry.record_gate(record.id, "G1", "passed", {"ok": True})
            registry.record_call(record.id, True, 12, phase_ms={"open": 100, "harness": 12}, total_ms=130)
            registry.record_call(record.id, False, 7, "TimeoutError")
    for rel, count in (
        (f"{LABEL}/verify-a.jsonl", 5),
        ("word_count@1.1.0/verify-b.jsonl", 3),
        (f"{LABEL}/sessions/s1.jsonl", 2),
        ("_builds/b1.jsonl", 1),
    ):
        path = root / "ledgers" / rel
        ledger = ToolforgeLedger(path, path.stem)
        for index in range(count):
            ledger.append("forge", f"forge.step.{index}", {"n": index})
    (root / "ledgers" / LABEL / "blast-radius.json").write_text("{}")  # derived: not part of a backup
    keys = root / "keys"
    (keys / "trusted").mkdir(parents=True)
    (keys / "signing.key").write_text("PRIVATE-KEY-MATERIAL\n")
    (keys / "signing.pub").write_text("public\n")
    (keys / "trusted" / "abcd.pub").write_text("trusted\n")
    yield root


def names(archive: Path) -> list[str]:
    with tarfile.open(archive) as tar:
        return [m.name for m in tar.getmembers()]


# --- the round trip ----------------------------------------------------------------------------------------------------------


def test_backup_then_restore_gives_the_same_rows_blobs_and_verifying_ledgers(
    home: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out" / "backup.tar"
    made = backup.backup(home, out)
    assert out.is_file() and made.blobs == 2 and made.ledgers == 4 and made.keys == 0 and made.with_ledgers
    restored = tmp_path / "restored"
    result = backup.restore(out, restored)
    assert (
        result.blobs == 2
        and result.ledgers == 4
        and result.schema_from == result.schema_to
        and result.migrated == ()
    )
    assert tables(restored / "registry.sqlite3") == tables(home / "registry.sqlite3")
    assert blob_map(restored) == blob_map(home)
    assert ledger_map(restored) == ledger_map(home)
    report = check_ledgers(restored)
    assert report.ok and report.verified == 4
    with Registry(restored) as registry:  # the restored directory is a working registry
        assert [r.version for r in registry.list_versions()] == ["1.0.0", "1.1.0"]
        assert registry.blobs.get(registry.list_versions()[0].blob_sha or "") == b"frozen package 1.0.0"


def test_the_archive_has_no_wal_file_and_the_meta_lists_every_member(home: Path, tmp_path: Path) -> None:
    out = tmp_path / "b.tar"
    backup.backup(home, out)
    listed = names(out)
    assert listed[-1] == "meta.json" and not any(n.endswith(("-wal", "-shm")) for n in listed)
    assert "ledgers/" + LABEL + "/blast-radius.json" not in listed
    with tarfile.open(out) as tar:
        meta = json.loads(tar.extractfile("meta.json").read())  # type: ignore[union-attr]
        assert meta["format"] == 1 and meta["schema_version"] == registry_db.MIGRATIONS[-1].version
        assert set(meta["members"]) == set(listed) - {"meta.json"}
        for name, entry in meta["members"].items():
            assert entry["sha256"] == sha(tar.extractfile(name).read())  # type: ignore[union-attr]
            assert entry["size"] == tar.getmember(name).size


def test_a_backup_made_while_a_registry_is_open_is_a_sound_database(home: Path, tmp_path: Path) -> None:
    with Registry(home) as registry:
        record = registry.list_versions()[0]
        for _ in range(50):
            registry.record_call(record.id, True, 3)
        out = tmp_path / "b.tar"
        backup.backup(home, out)
    result = backup.restore(out, tmp_path / "r")
    assert result.members >= 3


def test_no_ledgers_leaves_them_out(home: Path, tmp_path: Path) -> None:
    out = tmp_path / "b.tar"
    made = backup.backup(home, out, with_ledgers=False)
    assert made.ledgers == 0 and not any(n.startswith("ledgers/") for n in names(out))
    restored = tmp_path / "r"
    backup.restore(out, restored)
    assert (restored / "ledgers").is_dir() and not list((restored / "ledgers").rglob("*.jsonl"))


# --- keys --------------------------------------------------------------------------------------------------------------------


def test_signing_keys_are_absent_by_default(home: Path, tmp_path: Path) -> None:
    out = tmp_path / "b.tar"
    backup.backup(home, out)
    assert not any(n.startswith("keys/") for n in names(out))
    assert b"PRIVATE-KEY-MATERIAL" not in out.read_bytes()
    restored = tmp_path / "r"
    backup.restore(out, restored)
    assert not (restored / "keys").exists()


def test_with_keys_includes_them_and_restores_them_private(home: Path, tmp_path: Path) -> None:
    out = tmp_path / "b.tar"
    made = backup.backup(home, out, with_keys=True)
    assert made.keys == 3 and {"keys/signing.key", "keys/signing.pub", "keys/trusted/abcd.pub"} <= set(
        names(out)
    )
    restored = tmp_path / "r"
    backup.restore(out, restored)
    key = restored / "keys" / "signing.key"
    assert key.read_text() == "PRIVATE-KEY-MATERIAL\n"
    if os.name == "posix":
        assert key.stat().st_mode & 0o777 == 0o600
        assert (restored / "keys").stat().st_mode & 0o777 == 0o700 and (
            restored / "keys" / "trusted"
        ).stat().st_mode & 0o777 == 0o700
        assert restored.stat().st_mode & 0o777 == 0o700


# --- what a backup refuses ---------------------------------------------------------------------------------------------------


def test_a_backup_never_overwrites_and_never_goes_inside_the_home(home: Path, tmp_path: Path) -> None:
    out = tmp_path / "b.tar"
    backup.backup(home, out)
    with pytest.raises(RegistryError) as caught:
        backup.backup(home, out)
    assert caught.value.code == "backup_exists"
    with pytest.raises(RegistryError) as caught:
        backup.backup(home, home / "ledgers" / "b.tar")
    assert caught.value.code == "backup_inside_home" and not (home / "ledgers" / "b.tar").exists()


def test_a_home_without_a_registry_is_refused_and_nothing_is_created(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    with pytest.raises(RegistryError) as caught:
        backup.backup(tmp_path / "empty", tmp_path / "b.tar")
    assert caught.value.code == "no_registry" and not (tmp_path / "b.tar").exists()


def test_a_corrupt_blob_stops_the_backup_and_leaves_no_partial_archive(home: Path, tmp_path: Path) -> None:
    victim = next((home / "blobs").glob("*.tar.gz"))
    victim.write_bytes(b"flipped")
    out = tmp_path / "b.tar"
    with pytest.raises(RegistryError) as caught:
        backup.backup(home, out)
    assert caught.value.code == "blob_corrupt" and not out.exists()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".toolforge-")] == []


def test_a_linked_ledger_stops_the_backup(home: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.jsonl"
    outside.write_text("x\n")
    try:
        (home / "ledgers" / LABEL / "verify-link.jsonl").symlink_to(outside)
    except OSError:
        pytest.skip("symbolic links are not available here")
    with pytest.raises(RegistryError) as caught:
        backup.backup(home, tmp_path / "b.tar")
    assert caught.value.code == "backup_unsafe_entry" and not (tmp_path / "b.tar").exists()


def test_a_ledger_with_a_name_a_restore_would_refuse_stops_the_backup(home: Path, tmp_path: Path) -> None:
    (home / "ledgers" / LABEL / "has space.jsonl").write_text("x\n")
    with pytest.raises(RegistryError) as caught:
        backup.backup(home, tmp_path / "b.tar")
    assert caught.value.code == "backup_unsafe_entry"


# --- hostile archives --------------------------------------------------------------------------------------------------------


def members_of(archive: Path) -> dict[str, bytes]:
    with tarfile.open(archive) as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.name != "meta.json"}  # type: ignore[union-attr]


def craft(
    path: Path,
    members: dict[str, bytes],
    *,
    meta: dict[str, Any] | None = None,
    extra: Callable[[tarfile.TarFile], None] | None = None,
    base_meta: dict[str, Any] | None = None,
) -> Path:
    """Write an archive with a `meta.json` that matches `members` unless `meta` overrides parts of it."""
    document: dict[str, Any] = {
        "format": 1,
        "toolforge_version": "0.1.0",
        "schema_version": registry_db.MIGRATIONS[-1].version,
        "created_at": "2026-12-04T00:00:00Z",
        "with_ledgers": any(n.startswith("ledgers/") for n in members),
        "with_keys": any(n.startswith("keys/") for n in members),
        "members": {n: {"size": len(b), "sha256": sha(b)} for n, b in members.items()},
        **(base_meta or {}),
    }
    document.update(meta or {})
    with tarfile.open(path, "w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if extra:
            extra(tar)
        body = json.dumps(document).encode()
        info = tarfile.TarInfo("meta.json")
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
    return path


@pytest.fixture
def good(home: Path, tmp_path: Path) -> tuple[Path, dict[str, bytes]]:
    out = tmp_path / "good.tar"
    backup.backup(home, out)
    return out, members_of(out)


def refuse(archive: Path, dest: Path, code: str) -> None:
    with pytest.raises(RegistryError) as caught:
        backup.restore(archive, dest)
    assert caught.value.code == code, caught.value
    assert not dest.exists() or not any(dest.iterdir())  # nothing written into the destination
    assert [
        p.name for p in dest.parent.iterdir() if p.name.startswith(".toolforge-")
    ] == []  # and no staging left behind


def add_raw(name: str, data: bytes = b"x", **fields: Any) -> Callable[[tarfile.TarFile], None]:
    def add(tar: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name)
        info.size = len(data) if fields.get("type") in (None, tarfile.REGTYPE) else 0
        for key, value in fields.items():
            setattr(info, key, value)
        tar.addfile(info, io.BytesIO(data) if info.size else None)

    return add


@pytest.mark.parametrize(
    "name",
    [
        "../escape.jsonl",
        "/etc/passwd",
        "ledgers/../../escape.jsonl",
        "ledgers\\x\\y.jsonl",
        "blobs/short.tar.gz",
        "notes.txt",
        "keys/other.key",
        "ledgers/a/b/c/d/e.jsonl",
        ".hidden",
    ],
)
def test_an_unsafe_or_unknown_member_name_is_refused(good: tuple, tmp_path: Path, name: str) -> None:
    _, members = good
    archive = craft(tmp_path / "bad.tar", members, extra=add_raw(name))
    refuse(archive, tmp_path / "dest", "backup_member_unsafe")


@pytest.mark.parametrize(
    "kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.DIRTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE]
)
def test_a_link_folder_or_device_is_refused(good: tuple, tmp_path: Path, kind: bytes) -> None:
    _, members = good
    archive = craft(
        tmp_path / "bad.tar",
        members,
        extra=add_raw("ledgers/x@1/verify-z.jsonl", type=kind, linkname="/etc/passwd"),
    )
    refuse(archive, tmp_path / "dest", "backup_member_unsafe")


def test_a_member_twice_is_refused(good: tuple, tmp_path: Path) -> None:
    _, members = good
    name = next(n for n in members if n.startswith("blobs/"))
    archive = craft(tmp_path / "bad.tar", members, extra=add_raw(name, members[name]))
    refuse(archive, tmp_path / "dest", "backup_member_duplicate")


def test_two_names_that_differ_only_by_case_are_refused(good: tuple, tmp_path: Path) -> None:
    _, members = good
    name = next(n for n in members if n.startswith("ledgers/"))
    archive = craft(
        tmp_path / "bad.tar",
        members,
        extra=add_raw(name.upper().replace("LEDGERS/", "ledgers/").replace(".JSONL", ".jsonl")),
    )
    refuse(archive, tmp_path / "dest", "backup_member_duplicate")


def test_an_oversized_member_is_refused_by_its_header_before_it_is_read(
    good: tuple, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, members = good
    monkeypatch.setitem(backup.LIMITS, "ledger", 10)
    refuse(craft(tmp_path / "bad.tar", members), tmp_path / "dest", "backup_member_too_large")


def test_too_many_members_are_refused(good: tuple, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, members = good
    monkeypatch.setattr(backup, "MAX_MEMBERS", 2)
    refuse(craft(tmp_path / "bad.tar", members), tmp_path / "dest", "backup_too_many_members")


def test_a_changed_byte_is_a_hash_mismatch(good: tuple, tmp_path: Path) -> None:
    _, members = good
    name = next(n for n in members if n.startswith("ledgers/"))
    changed = {**members, name: members[name].replace(b"forge", b"fargo", 1)}
    honest = craft(tmp_path / "honest.tar", members)
    archive = craft(tmp_path / "bad.tar", changed, base_meta=json.loads(members_meta(honest)))
    refuse(archive, tmp_path / "dest", "backup_hash_mismatch")


def members_meta(archive: Path) -> str:
    with tarfile.open(archive) as tar:
        meta = json.loads(tar.extractfile("meta.json").read())  # type: ignore[union-attr]
    return json.dumps({"members": meta["members"]})


def test_a_member_the_meta_does_not_list_is_refused(good: tuple, tmp_path: Path) -> None:
    _, members = good
    archive = craft(
        tmp_path / "bad.tar", members, extra=add_raw("blobs/" + "a" * 64 + ".tar.gz", b"smuggled")
    )
    refuse(archive, tmp_path / "dest", "backup_incomplete")


def test_a_member_the_meta_lists_but_the_archive_lacks_is_refused(good: tuple, tmp_path: Path) -> None:
    _, members = good
    name = next(n for n in members if n.startswith("blobs/"))
    listed = {n: {"size": len(b), "sha256": sha(b)} for n, b in members.items()}
    archive = craft(
        tmp_path / "bad.tar", {n: b for n, b in members.items() if n != name}, meta={"members": listed}
    )
    refuse(archive, tmp_path / "dest", "backup_incomplete")


def test_a_missing_or_malformed_meta_is_refused(good: tuple, tmp_path: Path) -> None:
    _, members = good
    no_meta = tmp_path / "nometa.tar"
    with tarfile.open(no_meta, "w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    refuse(no_meta, tmp_path / "d1", "backup_meta_missing")
    refuse(
        craft(tmp_path / "m1.tar", members, meta={"format": "one"}), tmp_path / "d2", "backup_meta_invalid"
    )
    refuse(
        craft(tmp_path / "m2.tar", members, meta={"schema_version": True}),
        tmp_path / "d3",
        "backup_meta_invalid",
    )
    refuse(
        craft(tmp_path / "m3.tar", members, meta={"with_ledgers": False}),
        tmp_path / "d4",
        "backup_meta_invalid",
    )


def test_a_registry_schema_newer_than_this_toolforge_is_refused_from_the_meta(
    good: tuple, tmp_path: Path
) -> None:
    _, members = good
    archive = craft(tmp_path / "bad.tar", members, meta={"schema_version": 999})
    refuse(archive, tmp_path / "dest", "registry_too_new")


def test_a_newer_format_is_refused(good: tuple, tmp_path: Path) -> None:
    _, members = good
    refuse(craft(tmp_path / "bad.tar", members, meta={"format": 2}), tmp_path / "dest", "backup_too_new")


def test_a_database_newer_than_its_meta_admits_is_refused_and_the_destination_is_untouched(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    future = registry_db.Migration(len(registry_db.MIGRATIONS) + 1, "future", ("CREATE TABLE future (x)",))
    newer_home = tmp_path / "newer"
    with monkeypatch.context() as patch:
        patch.setattr(registry_db, "MIGRATIONS", [*registry_db.MIGRATIONS, future])
        Registry(newer_home).close()
    out = tmp_path / "newer.tar"
    # the real backup of a registry this ToolForge cannot read is refused by the meta it records, honestly
    with monkeypatch.context() as patch:
        patch.setattr(registry_db, "MIGRATIONS", [*registry_db.MIGRATIONS, future])
        backup.backup(newer_home, out)
    refuse(out, tmp_path / "dest", "registry_too_new")
    # and a meta that lies about it is caught from the database itself
    lying = craft(
        tmp_path / "lying.tar", members_of(out), meta={"schema_version": registry_db.MIGRATIONS[-1].version}
    )
    refuse(lying, tmp_path / "dest2", "registry_too_new")


def test_an_older_schema_is_migrated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old_home = tmp_path / "old"
    with monkeypatch.context() as patch:
        patch.setattr(registry_db, "MIGRATIONS", registry_db.MIGRATIONS[:5])
        Registry(old_home).close()
    out = tmp_path / "old.tar"
    made = backup.backup(old_home, out)
    assert made.schema_version == 5
    result = backup.restore(out, tmp_path / "restored")
    assert (
        result.schema_from == 5
        and result.schema_to == registry_db.MIGRATIONS[-1].version
        and result.migrated == (6,)
    )
    with Registry(tmp_path / "restored") as registry:
        assert registry.db.schema_version() == registry_db.MIGRATIONS[-1].version


def test_a_damaged_database_is_refused(good: tuple, tmp_path: Path) -> None:
    _, members = good
    broken = {**members, "registry.sqlite3": b"SQLite format 3\x00" + b"\x00" * 4000}
    refuse(craft(tmp_path / "bad.tar", broken), tmp_path / "dest", "backup_database_damaged")


def test_a_huge_extension_header_is_refused_without_being_read(good: tuple, tmp_path: Path) -> None:
    _, members = good

    def bomb(tar: tarfile.TarFile) -> None:
        info = tarfile.TarInfo("ledgers/x@1/verify-z.jsonl")
        info.pax_headers = {"comment": "x" * (5 * 1024 * 1024)}
        tar.addfile(info)

    refuse(craft(tmp_path / "bad.tar", members, extra=bomb), tmp_path / "dest", "backup_member_unsafe")


def test_a_cut_off_archive_a_gzip_and_a_non_archive_are_refused(good: tuple, tmp_path: Path) -> None:
    archive, _ = good
    data = archive.read_bytes()
    cut = tmp_path / "cut.tar"
    cut.write_bytes(data[: len(data) // 2])
    refuse(cut, tmp_path / "d1", "backup_unreadable")
    import gzip

    zipped = tmp_path / "z.tar"
    zipped.write_bytes(gzip.compress(data))
    refuse(zipped, tmp_path / "d2", "backup_unreadable")
    junk = tmp_path / "junk.tar"
    junk.write_bytes(b"not an archive" * 100)
    refuse(junk, tmp_path / "d3", "backup_unreadable")
    refuse(tmp_path / "absent.tar", tmp_path / "d4", "backup_missing")


def test_an_archive_that_is_a_link_is_refused(good: tuple, tmp_path: Path) -> None:
    archive, _ = good
    link = tmp_path / "link.tar"
    try:
        link.symlink_to(archive)
    except OSError:
        pytest.skip("symbolic links are not available here")
    refuse(link, tmp_path / "dest", "backup_unreadable")


def test_an_archive_that_changes_between_the_two_passes_is_refused(
    good: tuple, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive, _ = good
    real = backup._scan

    def lying_scan(path: Path) -> backup._Scan:
        scan = real(path)
        name = next(n for n, (_s, _d, kind) in scan.members.items() if kind == "blob")
        size, _digest, kind = scan.members[name]
        scan.members[name] = (size, "0" * 64, kind)
        return scan

    monkeypatch.setattr(backup, "_scan", lying_scan)
    refuse(archive, tmp_path / "dest", "backup_hash_mismatch")


# --- the destination ---------------------------------------------------------------------------------------------------------


def test_a_non_empty_destination_is_refused_untouched(good: tuple, tmp_path: Path) -> None:
    archive, _ = good
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "keep.txt").write_text("mine")
    with pytest.raises(RegistryError) as caught:
        backup.restore(archive, dest)
    assert caught.value.code == "restore_destination_not_empty" and (dest / "keep.txt").read_text() == "mine"
    assert sorted(p.name for p in dest.iterdir()) == ["keep.txt"]


def test_an_empty_existing_destination_is_accepted(good: tuple, tmp_path: Path) -> None:
    archive, _ = good
    dest = tmp_path / "dest"
    dest.mkdir()
    backup.restore(archive, dest)
    assert (dest / "registry.sqlite3").is_file()


def test_a_destination_that_is_a_link_or_a_file_is_refused(good: tuple, tmp_path: Path) -> None:
    archive, _ = good
    a_file = tmp_path / "file"
    a_file.write_text("x")
    with pytest.raises(RegistryError) as caught:
        backup.restore(archive, a_file)
    assert caught.value.code == "restore_destination_unsafe"
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are not available here")
    with pytest.raises(RegistryError) as caught:
        backup.restore(archive, link)
    assert caught.value.code == "restore_destination_unsafe" and not any(target.iterdir())


def test_the_source_home_is_not_changed_by_a_backup(home: Path, tmp_path: Path) -> None:
    before = {
        p.relative_to(home).as_posix(): p.read_bytes()
        for p in home.rglob("*")
        if p.is_file() and not p.name.endswith(("-wal", "-shm"))
    }
    backup.backup(home, tmp_path / "b.tar", with_keys=True)
    after = {
        p.relative_to(home).as_posix(): p.read_bytes()
        for p in home.rglob("*")
        if p.is_file() and not p.name.endswith(("-wal", "-shm"))
    }
    assert {k: v for k, v in before.items() if k != "registry.sqlite3"} == {
        k: v for k, v in after.items() if k != "registry.sqlite3"
    }


# --- the commands ------------------------------------------------------------------------------------------------------------


def test_the_commands_round_trip_and_the_restore_runs_the_ledger_check(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TOOLFORGE_HOME", str(home))
    out = tmp_path / "runs" / "backup.tar"
    assert main(["registry", "backup", str(out)]) == 0
    text = capsys.readouterr()
    assert (
        "backup written" in text.out
        and "signing keys are not in it" in text.out
        and "private signing key" not in text.err
    )
    restored = tmp_path / "runs" / "restored"
    assert main(["registry", "restore", str(out), "--into", str(restored)]) == 0
    text = capsys.readouterr()
    assert "every hash matched" in text.out and "all 4 restored ledger files verify" in text.out
    monkeypatch.setenv("TOOLFORGE_HOME", str(restored))
    assert main(["ledger", "check"]) == 0


def test_with_keys_warns_plainly(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TOOLFORGE_HOME", str(home))
    assert main(["registry", "backup", str(tmp_path / "k.tar"), "--with-keys", "--json"]) == 0
    captured = capsys.readouterr()
    assert "private signing key" in captured.err and json.loads(captured.out)["keys"] == 3
    assert "PRIVATE-KEY-MATERIAL" not in captured.out + captured.err


def test_the_restore_command_reports_a_refusal_and_exits_one(
    good: tuple, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, members = good
    monkeypatch.setenv("TOOLFORGE_HOME", str(tmp_path / "unused"))
    archive = craft(tmp_path / "bad.tar", members, meta={"schema_version": 999})
    assert main(["registry", "restore", str(archive), "--into", str(tmp_path / "dest")]) == 1
    err = capsys.readouterr().err
    assert "registry_too_new" in err and not (tmp_path / "dest").exists()


def test_a_damaged_restored_ledger_is_warned_about(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = home / "ledgers" / LABEL / "verify-a.jsonl"
    path.write_text(path.read_text().replace('"n":1', '"n":7'))
    monkeypatch.setenv("TOOLFORGE_HOME", str(home))
    out = tmp_path / "b.tar"
    assert main(["registry", "backup", str(out)]) == 0
    capsys.readouterr()
    assert main(["registry", "restore", str(out), "--into", str(tmp_path / "r")]) == 0
    assert "do not verify" in capsys.readouterr().err


def test_relative_paths_work_for_backup_restore_and_the_check(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOOLFORGE_HOME", "source-home")
    assert main(["registry", "backup", "runs/backup.tar"]) == 0
    assert main(["registry", "restore", "runs/backup.tar", "--into", "runs/restored"]) == 0
    assert "all 4 restored ledger files verify" in capsys.readouterr().out
    monkeypatch.setenv("TOOLFORGE_HOME", "runs/restored")
    assert main(["ledger", "check"]) == 0
