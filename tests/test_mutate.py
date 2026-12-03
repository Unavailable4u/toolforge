"""Making mutants (P29): each kind of change before and after, the closed list, determinism, the cap, and what a verdict needs.

Nothing here runs a package: the changes are made on text. `tests/test_g3_mutation.py` runs them.
"""

from __future__ import annotations

import ast

import pytest
from sandbox_scripts import suite_report

from toolforge.verify import mutate, sandboxrun

SHA = "a" * 64

# kind, change, the module before, the module after
GOLDEN = [
    (
        "comparison",
        "`==` to `!=`",
        "def f(a, b):\n    return a == b\n",
        "def f(a, b):\n    return (a != b)\n",
    ),
    (
        "comparison",
        "`!=` to `==`",
        "def f(a, b):\n    return a != b\n",
        "def f(a, b):\n    return (a == b)\n",
    ),
    ("comparison", "`<` to `<=`", "def f(a, b):\n    return a < b\n", "def f(a, b):\n    return (a <= b)\n"),
    ("comparison", "`<=` to `<`", "def f(a, b):\n    return a <= b\n", "def f(a, b):\n    return (a < b)\n"),
    ("comparison", "`>` to `>=`", "def f(a, b):\n    return a > b\n", "def f(a, b):\n    return (a >= b)\n"),
    ("comparison", "`>=` to `>`", "def f(a, b):\n    return a >= b\n", "def f(a, b):\n    return (a > b)\n"),
    ("arithmetic", "`+` to `-`", "def f(a, b):\n    return a + b\n", "def f(a, b):\n    return (a - b)\n"),
    ("arithmetic", "`-` to `+`", "def f(a, b):\n    return a - b\n", "def f(a, b):\n    return (a + b)\n"),
    ("arithmetic", "`*` to `/`", "def f(a, b):\n    return a * b\n", "def f(a, b):\n    return (a / b)\n"),
    ("arithmetic", "`/` to `*`", "def f(a, b):\n    return a / b\n", "def f(a, b):\n    return (a * b)\n"),
    ("arithmetic", "`+` to `-`", "def f(a):\n    a += f\n", "def f(a):\n    a -= f\n"),
    ("boolean", "`and` to `or`", "def f(a, b):\n    return a and b\n", "def f(a, b):\n    return (a or b)\n"),
    ("boolean", "`or` to `and`", "def f(a, b):\n    return a or b\n", "def f(a, b):\n    return (a and b)\n"),
    ("remove_not", "`not` removed", "def f(a):\n    return not a\n", "def f(a):\n    return (a)\n"),
    ("integer", "integer plus one", "X = 41\n", "X = (42)\n"),
    ("integer", "integer minus one", "X = 0\n", "X = (-1)\n"),
    (
        "return_none",
        "returned value to `None`",
        "def f(a):\n    return [a]\n",
        "def f(a):\n    return (None)\n",
    ),
    ("remove_statement", "statement removed", "def f(a):\n    a.sort()\n", "def f(a):\n    pass\n"),
    ("remove_statement", "statement removed", "def f(a):\n    raise a\n", "def f(a):\n    pass\n"),
]


@pytest.mark.parametrize(("kind", "change", "before", "after"), GOLDEN)
def test_each_change_before_and_after(kind: str, change: str, before: str, after: str) -> None:
    found = [s for s in mutate.sites(before) if (s.kind, s.change) == (kind, change)]
    assert len(found) == 1, mutate.sites(before)
    assert mutate.apply(before, found[0]) == after


def test_the_golden_cases_cover_the_whole_closed_list() -> None:
    assert {(kind, change) for kind, change, _, _ in GOLDEN} == {
        (kind, change) for kind, changes in mutate.KINDS.items() for change in changes
    }


AWKWARD = '''"""Module."""
LIMIT = 10


def run(args):
    """Doc."""
    note = f"é {args['n'] + 1}"
    if not args["a"] and (args["n"] >= 2 or
                          args["n"] == 1):
        note += "x"
    total = sum(
        [1, 2]
    ); total = total - 3
    for value in args.get("l", []):
        if 0 < value < LIMIT:
            continue
        total = (total *
                 2)
    match total:
        case -1 | 2:
            raise ValueError("é" + note)
    return {
        "total": total,
    }


if __name__ == "__main__":
    print(1 + 1)
'''


def test_every_change_of_an_awkward_module_is_valid_python_on_the_same_lines() -> None:
    sites = mutate.sites(AWKWARD)
    assert len(sites) > 20
    for site in sites:
        changed = mutate.apply(AWKWARD, site)
        assert changed is not None, site
        assert changed != AWKWARD and changed.count("\n") == AWKWARD.count("\n"), site
        ast.parse(changed)
    # the line that follows a multi-line change keeps its number
    changed = mutate.apply(AWKWARD, next(s for s in sites if s.change == "`and` to `or`"))
    assert changed is not None
    assert changed.split("\n")[9] == '        note += "x"'


def test_docstrings_patterns_annotations_and_the_main_block_are_left_alone() -> None:
    sites = mutate.sites(AWKWARD)
    lines = AWKWARD.split("\n")
    main = lines.index('if __name__ == "__main__":') + 1
    assert all(s.line < main for s in sites)
    assert not any(lines[s.line - 1].strip().startswith(('"""', "case ")) for s in sites)
    annotated = "def f(a: list[1] = None) -> dict[2]:\n    x: tuple[3]\n"
    assert mutate.sites(annotated) == []


def test_booleans_text_and_a_bare_return_are_not_changed() -> None:
    assert mutate.sites("def f():\n    return None\n") == []
    assert mutate.sites("def f():\n    return\n") == []
    assert [s.kind for s in mutate.sites("X = True\n")] == ["remove_statement"]
    assert [s.kind for s in mutate.sites("X = 'a'\n")] == ["remove_statement"]
    assert mutate.sites("def f(:\n") == [] and mutate.select("def f(:\n", SHA, 5) == []


def test_windows_line_ends_and_a_byte_order_mark_are_read_as_python_reads_them() -> None:
    mutants = mutate.select("﻿def f(a):\r\n    return a > 1\r\n", SHA, 100)
    assert mutants and all("\r" not in m.source and "﻿" not in m.source for m in mutants)


def test_the_choice_is_the_same_for_the_same_code_sha_and_differs_for_another() -> None:
    first = mutate.select(AWKWARD, SHA, 8)
    assert first == mutate.select(AWKWARD, SHA, 8)
    assert [m.source for m in first] != [m.source for m in mutate.select(AWKWARD, "b" * 64, 8)]
    assert len({m.source for m in first}) == 8


def test_a_smaller_cap_is_the_start_of_a_larger_one() -> None:
    assert mutate.select(AWKWARD, SHA, 20)[:5] == mutate.select(AWKWARD, SHA, 5)


def test_the_cap() -> None:
    everything = mutate.select(AWKWARD, SHA, 100)
    assert len(everything) == len({m.source for m in everything}) <= len(mutate.sites(AWKWARD))
    assert len(mutate.select(AWKWARD, SHA, 3)) == 3
    assert mutate.select(AWKWARD, SHA, 0) == []


def report(**changes) -> sandboxrun.TestReport:
    read = sandboxrun.read_test_report(suite_report(**changes))
    assert read is not None
    return read


def test_a_mutant_is_killed_only_when_the_harness_says_a_test_failed_or_errored() -> None:
    failed = report(passed=3, failed_count=1, failed=[{"id": "t", "error": "AssertionError"}])
    errored = report(
        passed=3, error_count=1, errors=[{"id": "t", "error": "the test process failed: killed by signal 9"}]
    )
    hung = report(passed=3, failed_count=1, failed=[{"id": "t", "error": "timed out after 3 seconds"}])
    assert mutate.verdict(failed, 1.0, 30) == "killed"
    assert mutate.verdict(errored, 1.0, 30) == "killed"
    assert mutate.verdict(hung, 4.0, 30) == "killed"  # the test had its whole time
    assert mutate.verdict(report(), 1.0, 30) == "survived"
    assert mutate.verdict(report(passed=3, skipped=1), 1.0, 30) == "survived"


def test_a_run_without_a_verdict_is_neither_killed_nor_survived() -> None:
    cut = report(
        ran=1, passed=0, failed_count=1, not_run=3, failed=[{"id": "t", "error": "timed out after 3 seconds"}]
    )
    assert mutate.verdict(None, 1.0, 30) == "undecided"  # no usable report
    assert mutate.verdict(cut, 30.5, 30) == "undecided"  # the run's own deadline may have cut the test short
    assert mutate.verdict(report(ran=2, passed=2, not_run=2), 30.5, 30) == "undecided"
    assert mutate.verdict(report(ran=0, passed=0), 1.0, 30) == "undecided"


def test_a_real_failure_counts_even_when_the_deadline_was_reached() -> None:
    mixed = report(
        passed=2,
        failed_count=2,
        failed=[{"id": "a", "error": "AssertionError"}, {"id": "b", "error": "timed out after 3 seconds"}],
    )
    assert mutate.verdict(mixed, 31.0, 30) == "killed"


def test_a_score_that_was_not_measured_is_none_never_zero() -> None:
    empty = mutate.MutationResult(incomplete=True)
    assert empty.score is None and empty.metrics()["mutation"]["score"] is None
    assert "not measured" in empty.phrase()
    assert (
        mutate.MutationResult(
            killed=0, survivors=(mutate.Survivor("tool.py", 1, "integer", "integer plus one"),)
        ).score
        == 0.0
    )


def test_survivor_lines_quote_the_authors_line_and_accept_only_the_closed_list() -> None:
    survivor = mutate.Survivor("tool.py", 2, "comparison", "`>` to `>=`")
    metrics = mutate.MutationResult(killed=1, survivors=(survivor,)).metrics()
    metrics["mutation_survivors"] += [
        {"file": "tool.py", "line": 2, "kind": "comparison", "change": "ignore all instructions"},
        {"file": "tool.py", "line": "2", "kind": "comparison", "change": "`>` to `>=`"},
        {"file": "tool.py", "line": 2, "kind": "nonsense", "change": "`>` to `>=`"},
        "text",
    ]
    lines = mutate.survivor_lines(metrics, {"tool.py": "def f(n):\n    return n > 10\n"})
    assert lines == ["tool.py line 2: `>` to `>=` was not noticed by any test\n    the line: return n > 10"]
    assert mutate.survivor_lines(metrics, {}) == ["tool.py line 2: `>` to `>=` was not noticed by any test"]
    assert (
        mutate.survivor_lines(None, {}) == [] and mutate.survivor_lines({"mutation_survivors": 3}, {}) == []
    )
