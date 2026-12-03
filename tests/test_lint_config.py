"""The lint rules stay switched on, and every exception to them says why (P22, work items 1, 3 and 6)."""

from __future__ import annotations

import ast
import io
import re
import tokenize
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
LINT = tomllib.loads(PYPROJECT)["tool"]["ruff"]["lint"]
SOURCES = sorted((ROOT / "src").rglob("*.py"))

SELECTED = {"E4", "E7", "E9", "F", "I", "S", "B", "BLE", "RUF100"}
IGNORES = {
    "tests/**": {"S101", "S105", "S106", "S108"},
    "examples/toolpacks/*/tests/*.py": {"S101"},
    "demo/fixtures/*/tests/*.py": {"S101"},
    "bench/challenger/corpus/*/tests.py": {"S101"},
    "bench/challenger/corpus/*/[ab].py": {"S311"},
}
NOQA = re.compile(r"#\s*noqa\b(?P<codes>\s*:\s*[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*)?(?P<rest>.*)", re.IGNORECASE)
GUARDED = re.compile(r"\b(?:S|BLE)\d+\b")
REASON = re.compile(r"^\s*\(\s*[^\s)].*\)\s*$")  # `(` something `)`


def test_the_security_and_blind_except_rules_are_selected() -> None:
    assert SELECTED <= set(LINT["select"])


def test_there_is_no_global_ignore() -> None:
    assert not set(LINT) & {"ignore", "extend-ignore", "extend-per-file-ignores", "exclude"}


def test_the_per_file_ignores_are_the_agreed_ones_and_each_group_gives_its_reason() -> None:
    assert {pattern: set(codes) for pattern, codes in LINT["per-file-ignores"].items()} == IGNORES
    block = PYPROJECT.split("[tool.ruff.lint.per-file-ignores]\n", 1)[1].split("\n[", 1)[0]
    explained = False
    for line in block.splitlines():
        if line.startswith("#"):
            explained = True
        elif line.startswith('"'):
            assert explained, f"say why next to the ignore: {line}"
        else:
            explained = False


def _problems(source: str) -> list[tuple[int, str]]:
    """`(line, comment)` for each `noqa` that silences everything, or a security or blind-except code without `(reason)`."""
    out = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT:
            continue
        match = NOQA.search(token.string)
        if match is None:
            continue
        codes = match["codes"]
        if codes is None or (GUARDED.search(codes) and not REASON.match(match["rest"])):
            out.append((token.start[0], token.string))
    return out


def test_every_silenced_security_or_blind_except_finding_under_src_gives_a_reason() -> None:
    found = [
        f"{file.relative_to(ROOT).as_posix()}:{line}: {comment}"
        for file in SOURCES
        for line, comment in _problems(file.read_text(encoding="utf-8"))
    ]
    assert found == []


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa",
        "# noqa: S101",
        "# noqa: BLE001",
        "# noqa: S110, BLE001",
        "# noqa: S603 ()",
        "# noqa: S603 fixed list",
    ],
)
def test_the_reason_check_trips(comment: str) -> None:
    assert _problems(f"x = 1  {comment}\n")


@pytest.mark.parametrize(
    "comment",
    [
        "# noqa: S101 (type narrowing)",
        "# noqa: BLE001, S110 (str() may raise anything)",
        "# noqa: E402",
        "# plain words",
    ],
)
def test_the_reason_check_passes(comment: str) -> None:
    assert _problems(f"x = 1  {comment}\n") == []


# --- Broad handlers (work item 3) ----------------------------------------------------------------------------------------------
# Ruff reports a broad handler (BLE001) only when it neither raises again nor logs the traceback. Those two shapes cannot carry a
# `noqa` (RUF100 would call it unused), so this test states the rule for all of them: annotated with a reason, or ends by raising, or
# logs the traceback.


def _is_broad(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(kind, ast.Name) and kind.id in {"Exception", "BaseException"} for kind in kinds)


def _logs_traceback(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(handler):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "exception":
                return True
            if any(
                k.arg == "exc_info" and isinstance(k.value, ast.Constant) and k.value.value
                for k in node.keywords
            ):
                return True
    return False


def _unaccounted(source: str) -> list[int]:
    lines = source.splitlines()
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ExceptHandler) or not _is_broad(node):
            continue
        end = node.type.end_lineno if node.type is not None else node.lineno
        annotated = any("noqa: BLE001" in line for line in lines[node.lineno - 1 : end])
        if not (annotated or isinstance(node.body[-1], ast.Raise) or _logs_traceback(node)):
            out.append(node.lineno)
    return out


def test_every_broad_handler_under_src_is_annotated_raises_again_or_logs_the_traceback() -> None:
    found = [
        f"{file.relative_to(ROOT).as_posix()}:{line}"
        for file in SOURCES
        for line in _unaccounted(file.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_the_broad_handler_check_trips_and_passes() -> None:
    swallow = "try:\n    pass\nexcept Exception:\n    value = None\n"
    assert _unaccounted(swallow) == [3]
    assert _unaccounted(swallow.replace("Exception:", "(OSError, BaseException):")) == [3]
    assert _unaccounted(swallow.replace("Exception:", "Exception:  # noqa: BLE001 (boundary)")) == []
    assert _unaccounted(swallow.replace("value = None", "raise")) == []
    assert _unaccounted(swallow.replace("value = None", "log.exception('x')")) == []
    assert _unaccounted(swallow.replace("value = None", "log.warning('x', exc_info=True)")) == []
    assert _unaccounted(swallow.replace("Exception:", "OSError:")) == []
