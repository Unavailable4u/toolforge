"""`SECURITY.md` makes promises and names the test that proves each one (P21, work item 1). This file checks that the tests exist, so a
renamed or deleted test cannot leave a promise with no proof.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
CITED = sorted(set(re.findall(r"`(tests/[\w/]+\.py)::(\w+)`", PAGE)))


def test_the_page_cites_a_proof_for_a_good_number_of_promises() -> None:
    assert len(CITED) >= 30


@pytest.mark.parametrize(("path", "name"), CITED, ids=[f"{p}::{n}" for p, n in CITED])
def test_every_cited_test_exists(path: str, name: str) -> None:
    file = ROOT / path
    assert file.is_file(), f"SECURITY.md cites {path}, which does not exist"
    tree = ast.parse(file.read_text(encoding="utf-8"))
    names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert name in names, f"SECURITY.md cites {path}::{name}, which does not exist"


def test_every_promise_row_has_a_proof() -> None:
    table = PAGE.split("## Guarantees", 1)[1].split("What the container boundary provides", 1)[0]
    rows = [
        line
        for line in table.splitlines()
        if line.startswith("| ") and not line.startswith(("| Promise", "| ---"))
    ]
    assert len(rows) >= 15
    for row in rows:
        assert re.search(r"`tests/[\w/]+\.py::\w+`", row), f"a promise with no proof: {row[:80]}"


def test_the_docker_marked_proofs_are_marked_in_the_page() -> None:
    for path, name in CITED:
        if path.startswith(("tests/docker/", "tests/attacks/")):
            row = next(line for line in PAGE.splitlines() if f"{path}::{name}" in line)
            assert "(Docker)" in row, f"{path}::{name} needs Docker; say so in SECURITY.md"


def test_the_page_has_the_sections_the_plan_asks_for() -> None:
    for heading in (
        "What is protected",
        "Who it defends against",
        "Guarantees",
        "What is not guaranteed",
        "Reporting a problem",
    ):
        assert f"## {heading}" in PAGE
    for word in (
        "host",
        "credentials",
        "registry integrity",
        "context",
        "challenger",
        "regular expression",
        "allowlist",
        "timing",
    ):
        assert word.lower() in PAGE.lower(), word
