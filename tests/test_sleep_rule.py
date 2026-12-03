"""Unit tests do not sleep on the wall clock (P24, work item 5; `docs/guide/01-conventions.md`, "Test markers").

A test without a `docker`, `llm`, `attacks` or `browser` marker uses fakes and injected clocks. A real sleep makes the suite slow and, on a
loaded CI machine, flaky. This file finds every call to `time.sleep`, `asyncio.sleep`, `anyio.sleep` or `trio.sleep` in the unmarked test
modules (`tests/*.py`; the `docker`, `attacks`, `browser` and `fixtures` folders are marked or are not tests) by reading the syntax tree,
so a sleep that is only text inside a script a test hands to a sandbox is not counted.

Sleeps that remain are listed in `ALLOWED` with the reason each one cannot be replaced by a fake clock. The list may only get shorter:
a new entry needs a reason a reviewer accepts, and an entry whose sleep is gone fails the stale-entry test.
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parent
MARKERS = {"docker", "llm", "attacks", "browser"}
SLEEPING_MODULES = {"time", "asyncio", "anyio", "trio"}

# "<file>::<the test, helper or Class.method that holds the call>": why a real wait is needed there.
ALLOWED: dict[str, str] = {
    "test_attacks_runner.py::test_an_attack_past_its_deadline_is_inconclusive_and_does_not_block_the_run": (
        "the slow driver is the thing under test: a 5 s sleep must be cut off at a 0.3 s deadline, so the test takes well under a second"
    ),
    "test_cli_sessions.py::test_closing_a_live_session_asks_its_server_and_waits_for_it": (
        "a thread plays the server process and polls the registry file every 20 ms (at most 200 times) for the close request"
    ),
    "test_harness_modes.py::test_processes_a_call_started_do_not_outlive_it": (
        "polls in 200 ms steps, up to 5 s, for a real child process to disappear from `ps`; there is no clock to inject"
    ),
    "test_server_direct.py::wait_for": (
        "polls every 20 ms, under `anyio.fail_after`, for an event that another thread delivers; the helper ends as soon as it arrives"
    ),
    "test_server_direct.py::test_a_promotion_by_another_process_notifies_a_subscribed_client": (
        "lets the registry watcher thread take its first reading before the change, so the test proves a change is noticed, not a start"
    ),
    "test_server_http.py::Listener.__enter__": (
        "waits up to 10 s, in 20 ms steps, for a real uvicorn listener on a real port to report that it has started"
    ),
}


def _marks(node: ast.AST) -> set[str]:
    """The names `X` in every `pytest.mark.X` inside `node`."""
    found: set[str] = set()
    for child in ast.walk(node):
        if (
            isinstance(child, ast.Attribute)
            and isinstance(child.value, ast.Attribute)
            and child.value.attr == "mark"
            and isinstance(child.value.value, ast.Name)
            and child.value.value.id == "pytest"
        ):
            found.add(child.attr)
    return found


def _imported_sleeps(tree: ast.Module) -> set[str]:
    """Local names bound by `from time import sleep` (or `as nap`) and the like."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in SLEEPING_MODULES:
            names.update(alias.asname or alias.name for alias in node.names if alias.name == "sleep")
    return names


def sleeping_calls(source: str) -> list[tuple[str, int]]:
    """`(where, line)` for each wall-clock sleep outside a marked test; `where` is the outermost function, as `Class.method` in a class."""
    tree = ast.parse(source)
    if any(
        isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)
        and _marks(node.value) & MARKERS
        for node in tree.body
    ):
        return []
    bare = _imported_sleeps(tree)
    found: list[tuple[str, int]] = []

    def visit(node: ast.AST, scope: list[str], inside_function: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                if any(_marks(d) & MARKERS for d in child.decorator_list):
                    continue
                visit(
                    child,
                    scope if inside_function else [*scope, child.name],
                    inside_function or not isinstance(child, ast.ClassDef),
                )
                continue
            if isinstance(child, ast.Call):
                func = child.func
                is_module_sleep = (
                    isinstance(func, ast.Attribute)
                    and func.attr == "sleep"
                    and isinstance(func.value, ast.Name)
                    and func.value.id in SLEEPING_MODULES
                )
                if is_module_sleep or (isinstance(func, ast.Name) and func.id in bare):
                    found.append((".".join(scope) or "<module>", child.lineno))
            visit(child, scope, inside_function)

    visit(tree, [], False)
    return found


def _found_in_the_suite() -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for path in sorted(TESTS.glob("*.py")):
        for where, line in sleeping_calls(path.read_text(encoding="utf-8")):
            found.setdefault(f"{path.name}::{where}", []).append(line)
    return found


def test_the_scanner_finds_each_way_of_sleeping_and_skips_what_is_marked_or_only_text() -> None:
    source = (
        "import time, asyncio, anyio\n"
        "from time import sleep as nap\n"
        "def test_a():\n    time.sleep(1)\n"
        "async def test_b():\n    await asyncio.sleep(1)\n    await anyio.sleep(1)\n"
        "class Helper:\n    def wait(self):\n        def inner():\n            nap(1)\n        inner()\n"
        "def test_c():\n    script = 'import time\\ntime.sleep(60)'\n    assert script\n"
        "import pytest\n"
        "@pytest.mark.docker\ndef test_d():\n    time.sleep(1)\n"
    )
    assert sleeping_calls(source) == [("test_a", 4), ("test_b", 6), ("test_b", 7), ("Helper.wait", 11)]
    assert (
        sleeping_calls(
            "import pytest, time\npytestmark = pytest.mark.docker\ndef test_x():\n    time.sleep(1)\n"
        )
        == []
    )


def test_unit_tests_do_not_sleep_on_the_wall_clock() -> None:
    new = {key: lines for key, lines in _found_in_the_suite().items() if key not in ALLOWED}
    assert not new, (
        "a test without a docker, llm, attacks or browser marker sleeps (use a fake clock or an event, or add the marker): "
        + "; ".join(f"{key} at line {', '.join(map(str, lines))}" for key, lines in new.items())
    )


def test_every_allowed_sleep_is_still_there_and_has_a_reason() -> None:
    present = _found_in_the_suite()
    stale = sorted(set(ALLOWED) - set(present))
    assert not stale, f"these sleeps are gone, so remove them from ALLOWED: {stale}"
    short = [key for key, reason in ALLOWED.items() if len(reason.split()) < 6]
    assert not short, f"say why a real wait is needed: {short}"
