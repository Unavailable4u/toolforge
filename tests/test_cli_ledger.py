"""`toolforge ledger check`: a good chain, an edited line, a truncated file, a missing file, and what it cannot see (P31)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from toolforge.cli import main
from toolforge.cli_ledger import check_ledgers
from toolforge.errors import ToolForgeError
from toolforge.ledger import ToolforgeLedger
from toolforge.registry import Registry

pytestmark = pytest.mark.usefixtures("minilocker")

LABEL = "word_count@1.0.0"


def make_ledger(home: Path, rel: str, events: int = 4) -> Path:
    path = home / "ledgers" / rel
    ledger = ToolforgeLedger(path, path.stem)
    for index in range(events):
        ledger.append("forge", f"forge.step.{index}", {"n": index})
    return path


def check(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict]:
    code = main(["ledger", "check", "--json", *args])
    return code, json.loads(capsys.readouterr().out)


def test_good_chains_pass_and_report_their_heads(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    make_ledger(tmp_home, f"{LABEL}/sessions/s1.jsonl", events=2)
    make_ledger(tmp_home, "_builds/b1.jsonl", events=1)
    code, report = check(capsys)
    assert code == 0 and report["ok"] is True
    assert report["files_checked"] == 3 and report["verified"] == 3 and report["failed"] == 0
    assert all(f["ok"] and len(f["head"]) == 64 for f in report["files"])
    assert {f["file"] for f in report["files"]} == {
        f"{LABEL}/verify-a.jsonl",
        f"{LABEL}/sessions/s1.jsonl",
        "_builds/b1.jsonl",
    }


def test_the_text_report_for_a_clean_home(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    assert main(["ledger", "check"]) == 0
    assert "1 ledger file checked: 1 verified, 0 failed, 0 missing" in capsys.readouterr().out


def test_no_ledgers_at_all_is_not_a_failure(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, report = check(capsys)
    assert code == 0 and report["files_checked"] == 0


def test_an_edited_line_is_found_by_file_and_line(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    lines = path.read_text().splitlines()
    lines[2] = lines[2].replace('"n":2', '"n":99')
    path.write_text("\n".join(lines) + "\n")
    code, report = check(capsys)
    bad = report["files"][0]
    assert code == 1 and report["ok"] is False and bad["ok"] is False
    assert bad["line"] == 3 and "event 2" in bad["problem"] and "first broken link" in bad["problem"]


def test_a_deleted_middle_event_is_found(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    lines = path.read_text().splitlines()
    del lines[1]
    path.write_text("\n".join(lines) + "\n")
    code, report = check(capsys)
    assert code == 1 and report["files"][0]["line"] == 2


def test_an_unparseable_line_in_the_middle_is_found(
    tmp_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    lines = path.read_text().splitlines()
    lines[1] = lines[1][:20]
    path.write_text("\n".join(lines) + "\n")
    code, report = check(capsys)
    assert (
        code == 1 and report["files"][0]["line"] == 2 and "not a valid event" in report["files"][0]["problem"]
    )


def test_a_file_cut_off_in_the_middle_of_its_last_line_is_found(
    tmp_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    data = path.read_bytes()
    path.write_bytes(data[: len(data) - 30])
    code, report = check(capsys)
    bad = report["files"][0]
    assert code == 1 and bad["line"] == 4 and "incomplete" in bad["problem"]


def test_an_empty_file_is_found(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    path.write_bytes(b"")
    code, report = check(capsys)
    assert code == 1 and "empty" in report["files"][0]["problem"]


def test_a_missing_final_line_ending_is_found(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    code, report = check(capsys)
    assert code == 1 and "line ending" in report["files"][0]["problem"]


def test_bytes_that_are_not_text_are_a_failure_not_a_crash(
    tmp_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    path.write_bytes(path.read_bytes() + b"\xff\xfe\n")
    code, report = check(capsys)
    assert code == 1 and report["files"][0]["ok"] is False


def test_a_link_is_reported_and_not_followed(
    tmp_home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = make_ledger(tmp_path / "elsewhere", "x/real.jsonl")
    folder = tmp_home / "ledgers" / LABEL
    folder.mkdir(parents=True)
    try:
        (folder / "verify-link.jsonl").symlink_to(outside)
    except OSError:
        pytest.skip("symbolic links are not available here")
    code, report = check(capsys)
    assert code == 1 and "link" in report["files"][0]["problem"]


def test_cutting_a_file_after_a_whole_event_still_verifies_and_that_is_said(tmp_home: Path) -> None:
    """The limit of a hash chain: nothing in it changed, so it verifies. The docs say so (docs/operations.md)."""
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:2]) + "\n")
    report = check_ledgers(tmp_home)
    assert report.ok and report.files[0].events == 2


def test_one_version_can_be_checked_alone(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    bad = make_ledger(tmp_home, "other_tool@2.0.0/verify-b.jsonl")
    bad.write_bytes(b"")
    code, report = check(capsys, "--tool", LABEL)
    assert code == 0 and [f["file"] for f in report["files"]] == [f"{LABEL}/verify-a.jsonl"]
    code, report = check(capsys, "--tool", "other_tool@2.0.0")
    assert code == 1


def test_a_version_with_no_ledger_files_is_missing(
    tmp_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, report = check(capsys, "--tool", LABEL)
    assert code == 1 and any(LABEL in entry for entry in report["missing"])


def test_a_verified_version_without_its_verification_ledger_is_missing(
    tmp_home: Path, make_package, capsys: pytest.CaptureFixture[str]
) -> None:
    with Registry(tmp_home) as registry:
        record = registry.add_version(make_package("word_count", "1.0.0"), created_by="agent")
        registry.record_gate(record.id, "G1", "passed")
        other = registry.add_version(
            make_package("word_count", "2.0.0"), created_by="agent"
        )  # never verified: no ledger expected
        assert other.id != record.id
    code, report = check(capsys)
    assert code == 1 and report["missing"] == [f"{LABEL}: it has gate results but no verification ledger"]
    make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    code, report = check(capsys)
    assert code == 0 and report["missing"] == []


def test_a_home_without_a_registry_says_what_it_did_not_check(
    tmp_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    code, report = check(capsys)
    assert code == 0 and any("no registry" in note for note in report["notes"])
    assert not (tmp_home / "registry.sqlite3").exists()  # checking creates nothing


def test_checking_changes_nothing(tmp_home: Path) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    path.write_bytes(path.read_bytes()[:-10])
    before = {p: p.read_bytes() for p in (tmp_home / "ledgers").rglob("*") if p.is_file()}
    check_ledgers(tmp_home)
    after = {p: p.read_bytes() for p in (tmp_home / "ledgers").rglob("*") if p.is_file()}
    assert before == after


@pytest.mark.parametrize(
    "target", ["../../etc@1", "a/b@1", "word_count", "word_count@", "@1.0.0", "a@../b", "a b@1"]
)
def test_a_target_that_is_not_a_version_is_refused_before_any_path_is_built(
    tmp_home: Path, target: str
) -> None:
    with pytest.raises(ToolForgeError) as caught:
        check_ledgers(tmp_home, tool=target)
    assert caught.value.code == "invalid_target"


def test_the_command_prints_failures_and_exits_one(
    tmp_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = make_ledger(tmp_home, f"{LABEL}/verify-a.jsonl")
    path.write_bytes(b"")
    assert main(["ledger", "check"]) == 1
    out = capsys.readouterr().out
    assert f"FAILED   {LABEL}/verify-a.jsonl" in out and "the check did not pass" in out


def test_a_hostile_file_name_cannot_move_the_cursor(
    tmp_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_home / "ledgers" / LABEL
    folder.mkdir(parents=True)
    name = "verify-\x1b[2Jx.jsonl"
    try:
        (folder / name).write_bytes(b"")
    except OSError:
        pytest.skip("this file system refuses the name")
    assert main(["ledger", "check"]) == 1
    assert "\x1b" not in capsys.readouterr().out
    assert os.path.exists(folder / name)
