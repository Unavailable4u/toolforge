"""`toolforge operators add|list|revoke` (S04)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from toolforge import operators
from toolforge.cli import main


def run(capsys, *argv: str) -> tuple[int, str, str]:
    code = main(["operators", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_add_prints_the_token_once_and_stores_only_its_hash(tmp_home: Path, capsys) -> None:
    code, out, _ = run(capsys, "add", "alice", "--role", "viewer")
    assert code == 0 and "added alice (viewer)" in out
    token = next(line for line in out.splitlines() if line.startswith(operators.TOKEN_PREFIX))
    path = tmp_home / operators.STORE_FILE
    assert token not in path.read_text() and operators.hash_token(token) in path.read_text()
    code, listed, _ = run(capsys, "list")
    assert code == 0 and "alice" in listed and "viewer" in listed and token not in listed
    assert operators.hash_token(token) not in listed
    _, as_json, _ = run(capsys, "list", "--json")
    rows = json.loads(as_json)["operators"]
    assert rows[0].keys() == {"name", "role", "created", "revoked"} and token not in as_json


@pytest.mark.skipif(os.name == "nt", reason="file modes are a POSIX notion")
def test_the_file_is_private(tmp_home: Path, capsys) -> None:
    run(capsys, "add", "alice")
    assert stat.S_IMODE((tmp_home / operators.STORE_FILE).stat().st_mode) == 0o600


def test_the_default_role_is_the_least_one(tmp_home: Path, capsys) -> None:
    _, out, _ = run(capsys, "add", "alice")
    assert "(viewer)" in out and "cannot approve" in out
    assert operators.OperatorStore(tmp_home).operators()[0].role == "viewer"


def test_revoke_ends_the_token_and_keeps_the_name_taken(tmp_home: Path, capsys) -> None:
    _, out, _ = run(capsys, "add", "alice", "--role", "admin")
    token = next(line for line in out.splitlines() if line.startswith(operators.TOKEN_PREFIX))
    code, out, _ = run(capsys, "revoke", "alice")
    assert code == 0 and "revoked alice" in out
    assert operators.OperatorStore(tmp_home).lookup(token) is None
    _, listed, _ = run(capsys, "list")
    assert "revoked" in listed
    assert run(capsys, "add", "alice")[0] != 0
    assert run(capsys, "revoke", "alice")[0] != 0
    assert run(capsys, "revoke", "nobody")[0] != 0


@pytest.mark.parametrize("name", ["Alice", "legacy", "local", "1x", "a b"])
def test_a_bad_or_reserved_name_is_refused_and_nothing_is_written(tmp_home: Path, capsys, name) -> None:
    code, out, err = run(capsys, "add", name)
    assert code != 0 and operators.TOKEN_PREFIX not in out + err
    assert not (tmp_home / operators.STORE_FILE).exists()


def test_a_role_must_be_admin_or_viewer(tmp_home: Path, capsys) -> None:
    with pytest.raises(SystemExit):
        main(["operators", "add", "alice", "--role", "root"])
    capsys.readouterr()


def test_list_with_none_says_what_the_dashboard_does_then(tmp_home: Path, capsys) -> None:
    code, out, _ = run(capsys, "list")
    assert code == 0 and "no operators" in out and "TOOLFORGE_DASHBOARD_TOKEN" in out


def test_a_damaged_file_is_reported_not_overwritten(tmp_home: Path, capsys) -> None:
    (tmp_home / operators.STORE_FILE).write_text("{ nope", encoding="utf-8")
    assert run(capsys, "list")[0] != 0 and run(capsys, "add", "alice")[0] != 0
    assert (tmp_home / operators.STORE_FILE).read_text() == "{ nope"
