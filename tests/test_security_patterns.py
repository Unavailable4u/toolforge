"""Patterns that must not appear in the code under `src/` (P22, work item 2), checked on the syntax tree rather than the text.

Ruff's `S` rules cover much of this, but a rule can be silenced on a line and these cannot. The checker is `violations`; every rule has bad
snippets below that it must report, so a checker that stopped working cannot pass silently. The answers to the outside review that asked
for this are in `docs/SECURITY_REVIEWS.md`.

What it does not see: code held in a string (the attack catalogue's hostile tools, which only ever run in a sandbox), and a name reached
by `getattr` or `__import__`. The harness string is covered through its copy in `sandbox/assets/harness.py`.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from toolforge.errors import RegistryError
from toolforge.models.package import ToolPackage
from toolforge.registry import Registry, sessions

ROOT = Path(__file__).resolve().parent.parent
SOURCES = sorted((ROOT / "src").rglob("*.py"))
CATALOGUE = "src/toolforge/attacks/catalog.py"

RULES = (
    "shell-true",
    "bare-except",
    "mktemp",
    "yaml-load",
    "tar-extract",
    "eval-exec",
    "pickle-marshal",
    "text-encoding",
)
CATALOGUE_MAY = ("eval-exec", "pickle-marshal")  # the attack catalogue, and nothing else

SAFE_LOADERS = {"yaml.SafeLoader", "yaml.CSafeLoader"}
UNSAFE_YAML = {"yaml.unsafe_load", "yaml.unsafe_load_all", "yaml.full_load", "yaml.full_load_all"}
SERIALISERS = {"pickle", "cPickle", "_pickle", "marshal"}
BUILTIN_OPENS = {"open", "io.open", "builtins.open", "os.fdopen"}  # (file, mode, buffering, encoding)
COMPRESSED_OPENS = {"gzip.open", "bz2.open", "lzma.open"}  # binary unless the mode says "t"
OTHER_OPENS = {"os.open", "tarfile.open"}  # no text mode
MODE = re.compile(r"[rwaxbt+]{1,4}")


def _aliases(tree: ast.AST) -> dict[str, str]:
    """Local name to dotted name for every import, so `from tempfile import mktemp as m` is still `tempfile.mktemp`."""
    found: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                found[name.asname or name.name.split(".")[0]] = (
                    name.name if name.asname else name.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for name in node.names:
                found[name.asname or name.name] = f"{node.module}.{name.name}"
    return found


def _dotted(node: ast.AST, aliases: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value, aliases)}.{node.attr}"
    return "?"


def _argument(call: ast.Call, position: int, name: str) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    return call.args[position] if len(call.args) > position else None


def _text(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _given(node: ast.expr | None) -> bool:
    return node is not None and not (isinstance(node, ast.Constant) and node.value is None)


def _lacks_encoding(call: ast.Call, name: str) -> bool:
    """True for a call that reads or writes text without saying in which encoding. A mode that is not a literal counts as text."""
    method = call.func.attr if isinstance(call.func, ast.Attribute) else ""
    if method == "read_text":
        return not _given(_argument(call, 0, "encoding"))
    if method == "write_text":
        return not _given(_argument(call, 1, "encoding"))
    if name in BUILTIN_OPENS:
        mode = _argument(call, 1, "mode")
        if "b" in (_text(mode) or ""):
            return False
        return not _given(_argument(call, 3, "encoding"))
    if name in COMPRESSED_OPENS:
        return "t" in (_text(_argument(call, 1, "mode")) or "") and not _given(_argument(call, 3, "encoding"))
    if method == "open" and name not in OTHER_OPENS:
        # `path.open(...)`. Other objects have an `open` too, so only a call shaped like a file's is judged: no argument, or a mode.
        if not call.args and not call.keywords:
            return True
        mode = _text(_argument(call, 0, "mode"))
        if mode is None or not MODE.fullmatch(mode) or "b" in mode:
            return False
        return not _given(_argument(call, 2, "encoding"))
    return False


def violations(source: str, path: str = "src/toolforge/example.py") -> list[tuple[int, str]]:
    """`(line, rule)` for everything in `source` that a rule forbids. `path` decides only whether the catalogue's exemption applies."""
    tree = ast.parse(source)
    aliases = _aliases(tree)
    uses_tarfile = "tarfile" in {value.split(".")[0] for value in aliases.values()}
    found: set[tuple[int, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            found.add((node.lineno, "bare-except"))
        elif isinstance(node, ast.Import):
            if any(name.name.split(".")[0] in SERIALISERS for name in node.names):
                found.add((node.lineno, "pickle-marshal"))
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] in SERIALISERS and not node.level:
                found.add((node.lineno, "pickle-marshal"))
            if node.module == "tempfile" and any(name.name == "mktemp" for name in node.names):
                found.add((node.lineno, "mktemp"))
        elif isinstance(node, ast.Attribute) and _dotted(node, aliases) == "tempfile.mktemp":
            found.add((node.lineno, "mktemp"))
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func, aliases)
        method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        for keyword in node.keywords:
            if keyword.arg == "shell" and not (
                isinstance(keyword.value, ast.Constant) and keyword.value.value is False
            ):
                found.add((node.lineno, "shell-true"))
        if name in UNSAFE_YAML:
            found.add((node.lineno, "yaml-load"))
        if name in {"yaml.load", "yaml.load_all"}:
            loader = _argument(node, 1, "Loader")
            if loader is None or _dotted(loader, aliases) not in SAFE_LOADERS:
                found.add((node.lineno, "yaml-load"))
        if method == "extractall" or (method == "extract" and uses_tarfile):
            found.add((node.lineno, "tar-extract"))
        if name in {"eval", "exec", "builtins.eval", "builtins.exec"}:
            found.add((node.lineno, "eval-exec"))
        if _lacks_encoding(node, name):
            found.add((node.lineno, "text-encoding"))
    if path == CATALOGUE:
        found = {item for item in found if item[1] not in CATALOGUE_MAY}
    return sorted(found)


# --- The repository ------------------------------------------------------------------------------------------------------------


def _report(rule: str) -> list[str]:
    out = []
    for file in SOURCES:
        path = file.relative_to(ROOT).as_posix()
        out += [
            f"{path}:{line}"
            for line, found in violations(file.read_text(encoding="utf-8"), path)
            if found == rule
        ]
    return out


def test_the_walk_sees_the_source_tree() -> None:
    names = {file.relative_to(ROOT).as_posix() for file in SOURCES}
    assert len(names) >= 80
    assert {
        CATALOGUE,
        "src/toolforge/sandbox/assets/harness.py",
        "src/toolforge/sandbox/minilocker_runner.py",
    } <= names


@pytest.mark.parametrize("rule", RULES)
def test_nothing_under_src_breaks_the_rule(rule: str) -> None:
    assert _report(rule) == []


# --- The checker itself --------------------------------------------------------------------------------------------------------

BAD: dict[str, tuple[str, ...]] = {
    "shell-true": (
        "import subprocess\nsubprocess.run('ls', shell=True)\n",
        "import subprocess\nsubprocess.Popen(cmd, shell=flag)\n",
    ),
    "bare-except": ("try:\n    pass\nexcept:\n    pass\n",),
    "mktemp": (
        "import tempfile\ntempfile.mktemp()\n",
        "from tempfile import mktemp as make\nmake()\n",
        "import tempfile as t\nname = t.mktemp\n",
    ),
    "yaml-load": (
        "import yaml\nyaml.load(text)\n",
        "import yaml\nyaml.load(text, Loader=yaml.Loader)\n",
        "import yaml\nyaml.unsafe_load(text)\n",
        "from yaml import load\nload(text)\n",
    ),
    "tar-extract": (
        "import tarfile\ntarfile.open(p).extractall('/x')\n",
        "import tarfile\nwith tarfile.open(p) as a:\n    a.extract(m)\n",
    ),
    "eval-exec": ("eval(text)\n", "exec(text, {})\n", "import builtins\nbuiltins.exec(text)\n"),
    "pickle-marshal": ("import pickle\n", "from marshal import loads\n", "import cPickle as p\n"),
    "text-encoding": (
        "open(p)\n",
        "open(p, 'w')\n",
        "open(p, mode)\n",
        "open(p, encoding=None)\n",
        "import os\nos.fdopen(fd, 'w')\n",
        "import gzip\ngzip.open(p, 'rt')\n",
        "path.read_text()\n",
        "path.write_text(body)\n",
        "path.open()\n",
        "path.open('a')\n",
    ),
}

GOOD = (
    "import subprocess\nsubprocess.run(['ls'], shell=False)\n",
    "try:\n    pass\nexcept ValueError:\n    pass\n",
    "import tempfile\ntempfile.mkstemp()\ntempfile.mkdtemp()\n",
    "import yaml\nyaml.safe_load(text)\nyaml.load(text, Loader=yaml.SafeLoader)\nyaml.load(text, yaml.CSafeLoader)\n",
    "import tarfile\nwith tarfile.open(p) as a:\n    a.extractfile(m)\n",
    "model.eval_set()\nrunner.exec_module(m)\n",
    "import json\njson.loads(text)\n",
    "open(p, 'rb')\nopen(p, mode='wb')\nopen(p, encoding='utf-8')\nopen(p, 'w', -1, 'utf-8')\n",
    "import gzip, os\ngzip.open(p, 'rb')\ngzip.open(p, 'rt', encoding='utf-8')\nos.open(p, 0)\nos.fdopen(fd, 'wb')\n",
    "path.read_text(encoding='utf-8')\npath.read_text('utf-8')\npath.write_text(b, encoding='utf-8')\n",
    "path.open('rb')\npath.open(encoding='utf-8')\nrunner.open(spec)\nopener.open(request, timeout=3)\n",
)


def test_every_rule_has_a_bad_snippet() -> None:
    assert set(BAD) == set(RULES)


@pytest.mark.parametrize(("rule", "snippet"), [(rule, s) for rule, snippets in BAD.items() for s in snippets])
def test_the_checker_trips_on_a_bad_snippet(rule: str, snippet: str) -> None:
    assert rule in {found for _, found in violations(snippet)}


@pytest.mark.parametrize("snippet", GOOD)
def test_the_checker_passes_a_good_snippet(snippet: str) -> None:
    assert violations(snippet) == []


@pytest.mark.parametrize("rule", RULES)
def test_only_the_catalogue_is_exempt_and_only_from_two_rules(rule: str) -> None:
    for snippet in BAD[rule]:
        reported = rule in {found for _, found in violations(snippet, CATALOGUE)}
        assert reported is (rule not in CATALOGUE_MAY)


# --- SQL: the queries that are built from pieces still bind every value (work item 4) ----------------------------------------------

HOSTILE = "x' OR '1'='1"


def _queries(registry: Registry) -> Iterator[Callable[[], object]]:
    yield lambda: registry.list_versions(name=HOSTILE)
    yield lambda: registry.list_versions(status=HOSTILE)
    yield lambda: registry.problem_reports(name=HOSTILE)
    yield lambda: registry.problem_reports(version_id=HOSTILE)  # type: ignore[arg-type]
    yield lambda: [None] * sessions.count_open(registry.db, owner=HOSTILE)


def test_a_hostile_filter_value_is_bound_and_matches_nothing(
    tmp_path: Path, make_package: Callable[..., ToolPackage]
) -> None:
    with Registry(tmp_path / "home") as registry:
        record = registry.add_version(make_package("word_count", "1.0.0"), created_by="agent")
        registry.add_problem_report(record.id, "agent", "wrong answer")
        assert len(registry.list_versions()) == 1
        assert len(registry.problem_reports()) == 1
        for query in _queries(registry):
            assert query() == []
        with pytest.raises(RegistryError):
            registry.list_sessions(state=HOSTILE)
        assert len(registry.list_versions()) == 1


# --- The record of the review --------------------------------------------------------------------------------------------------

REVIEWS = (ROOT / "docs" / "SECURITY_REVIEWS.md").read_text(encoding="utf-8")
CITED = sorted(set(re.findall(r"`(tests/[\w/]+\.py)::(\w+)`", REVIEWS)))


@pytest.mark.parametrize(("path", "name"), CITED, ids=[f"{p}::{n}" for p, n in CITED])
def test_every_test_the_review_page_cites_exists(path: str, name: str) -> None:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    assert name in {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}


def test_the_review_page_answers_every_claim_with_a_known_verdict_and_is_linked() -> None:
    rows = re.findall(r"^\| (\d+) \|.*?\| E\d+:[^|]*\| ([^|]+?) \|", REVIEWS, re.MULTILINE)
    assert [int(number) for number, _ in rows] == list(range(1, 12))
    assert {verdict for _, verdict in rows} <= {"valid", "not reproduced", "by design", "already planned"}
    assert "docs/SECURITY_REVIEWS.md" in (ROOT / "SECURITY.md").read_text(encoding="utf-8")
