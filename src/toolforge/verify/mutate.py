"""Test strength by mutation, a step of gate G3: change the tool's own code in small ways and see whether its tests notice.

G3's stub check shows that the tests are not empty. This measures how good they are: each **mutant** is the entrypoint module with exactly
one node changed (the closed list `KINDS`), and the package's tests run against it. A mutant the tests fail on is *killed*; one they all
still pass on *survived*. Only the entrypoint module is changed, never the tests, never `.deps`.

Making mutants. The source is read with `ast`, never imported or run on the host (`compile` only checks that a changed text is still
valid Python). The change is spliced into the author's text at the node's own position and padded to the same number of lines, so every
line number means the same as before. At most `mutants_per_tool` are tried, picked and ordered by SHA-256 of the package's `code_sha` and
the place of the change, so a re-run tries the same ones in the same order and a run that stops early has tried a spread of them.

Running them. In the sandbox G3 already has open (no network), through the same harness (`--tests`), one harness process per mutant with
its own deadline, inside a total budget. Before the first mutant and after the last one the unchanged tool's tests run again: tests that
leave something behind in the workspace could otherwise make every later mutant look killed.

What counts. A mutant is killed only when the harness reports a test that failed or errored. No usable report, a sandbox that died, or a
run cut off by its own deadline with nothing but time-outs to show is *undecided*: it is not counted either way and the result says
`incomplete`. A score that could not be measured is `None`, never 0.

Limits, also in `docs/verification.md`: a hostile test file can read the source, notice a change and fail on purpose, so a high score is
evidence and not proof; G6 and the container stay the boundary. Some mutants cannot change behaviour (they are *equivalent*) and survive
however good the tests are.

Proven by `tests/test_mutate.py` and `tests/test_g3_mutation.py`.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import math
import warnings
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from toolforge.errors import SandboxError
from toolforge.models.package import entry_file
from toolforge.sandbox import harness
from toolforge.services.runner import sdk_source
from toolforge.verify import sandboxrun
from toolforge.verify.pipeline import GateContext, clip

BUDGET_S = 120  # the whole step: both control runs and every mutant
CONTROL_DEADLINE_S = 60  # one run of the unchanged tool's tests
MIN_TEST_TIMEOUT_S = 3  # one test under a mutant, at least this long whatever the unchanged tests took
MIN_RUN_S = 2  # a mutant is not started with less than this left for it
SOURCE_LINE_CHARS = 160  # how much of one source line a model is shown

# The closed list of kinds of change, and the closed list of changes of each kind. The words are ToolForge's own, never the author's code.
COMPARISON, ARITHMETIC, BOOLEAN = "comparison", "arithmetic", "boolean"
REMOVE_NOT, INTEGER, RETURN_NONE, REMOVE_STATEMENT = (
    "remove_not",
    "integer",
    "return_none",
    "remove_statement",
)

_COMPARISONS: dict[type[ast.cmpop], tuple[type[ast.cmpop], str]] = {
    ast.Eq: (ast.NotEq, "`==` to `!=`"),
    ast.NotEq: (ast.Eq, "`!=` to `==`"),
    ast.Lt: (ast.LtE, "`<` to `<=`"),
    ast.LtE: (ast.Lt, "`<=` to `<`"),
    ast.Gt: (ast.GtE, "`>` to `>=`"),
    ast.GtE: (ast.Gt, "`>=` to `>`"),
}
_ARITHMETIC: dict[type[ast.operator], tuple[type[ast.operator], str]] = {
    ast.Add: (ast.Sub, "`+` to `-`"),
    ast.Sub: (ast.Add, "`-` to `+`"),
    ast.Mult: (ast.Div, "`*` to `/`"),
    ast.Div: (ast.Mult, "`/` to `*`"),
}
_BOOLEANS: dict[type[ast.boolop], tuple[type[ast.boolop], str]] = {
    ast.And: (ast.Or, "`and` to `or`"),
    ast.Or: (ast.And, "`or` to `and`"),
}
NOT_REMOVED = "`not` removed"
PLUS_ONE, MINUS_ONE = "integer plus one", "integer minus one"
VALUE_TO_NONE = "returned value to `None`"
STATEMENT_REMOVED = "statement removed"

KINDS: dict[str, tuple[str, ...]] = {
    COMPARISON: tuple(change for _, change in _COMPARISONS.values()),
    ARITHMETIC: tuple(change for _, change in _ARITHMETIC.values()),
    BOOLEAN: tuple(change for _, change in _BOOLEANS.values()),
    REMOVE_NOT: (NOT_REMOVED,),
    INTEGER: (PLUS_ONE, MINUS_ONE),
    RETURN_NONE: (VALUE_TO_NONE,),
    REMOVE_STATEMENT: (STATEMENT_REMOVED,),
}


def kinds_markdown() -> str:
    """The closed list as a Markdown table. `docs/verification.md` embeds exactly this text (drift-tested)."""
    rows = ["| Kind | Changes |", "| --- | --- |"]
    rows += [f"| `{kind}` | {', '.join(changes)} |" for kind, changes in KINDS.items()]
    return "\n".join(rows)


_REMOVABLE = (
    ast.Assign,
    ast.AugAssign,
    ast.AnnAssign,
    ast.Expr,
    ast.Raise,
    ast.Delete,
    ast.Break,
    ast.Continue,
)
_TIMED_OUT = "timed out after "  # how the harness words a test that ran out of time


@dataclass(frozen=True)
class Site:
    """One possible change: where it is, what it is, and the text that replaces the node."""

    line: int
    column: int
    end_line: int
    end_column: int
    kind: str
    change: str
    ordinal: int  # tells apart changes of one kind on one node (the operators of `a < b < c`)
    replacement: str

    @property
    def key(self) -> str:
        return f"{self.line}:{self.column}:{self.end_line}:{self.end_column}:{self.kind}:{self.change}:{self.ordinal}"


@dataclass(frozen=True)
class Mutant:
    line: int
    kind: str
    change: str
    source: str  # the whole module with this one change


# --- Making mutants -------------------------------------------------------------------------------------------------------


def normalise(source: str) -> str:
    """The text as Python reads it: no byte order mark, `\\n` line ends."""
    return source.removeprefix("﻿").replace("\r\n", "\n").replace("\r", "\n")


def _parses(source: str) -> bool:
    """True when `source` is still a valid module. `compile` builds a code object; nothing is executed."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(source, "<mutant>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError, TypeError, RecursionError, MemoryError, OverflowError):
        return False
    return True


def _is_main_guard(node: ast.AST) -> bool:
    if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
        return False
    left, others = node.test.left, node.test.comparators
    if not isinstance(left, ast.Name) or left.id != "__name__" or len(others) != 1:
        return False
    return isinstance(others[0], ast.Constant) and others[0].value == "__main__"


def _walk(tree: ast.Module) -> Iterator[ast.AST]:
    """Every node that is run when the tool is called or imported: annotations, patterns and the `__main__` block are left out."""
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        yield node
        for name, value in ast.iter_fields(node):
            if name in ("annotation", "returns", "type_params"):
                continue
            for child in value if isinstance(value, list) else [value]:
                if (
                    isinstance(child, ast.AST)
                    and not isinstance(child, ast.pattern)
                    and not _is_main_guard(child)
                ):
                    stack.append(child)


def _unparsed(node: ast.AST) -> str | None:
    try:
        return ast.unparse(ast.fix_missing_locations(node))
    except (ValueError, TypeError, RecursionError):
        return None


def _removable(node: ast.AST) -> bool:
    if not isinstance(node, _REMOVABLE):
        return False
    if isinstance(node, ast.AnnAssign) and node.value is None:
        return False  # a bare annotation does nothing
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
        return False  # a docstring or `...`: removing it changes nothing
    return True


def _changes(node: ast.AST) -> Iterator[tuple[ast.AST, str, str, int, str | None]]:
    """`(node to replace, kind, change, ordinal, new text)` for every change the closed list allows at `node`."""
    if isinstance(node, ast.Compare):
        for index, op in enumerate(node.ops):
            swap = _COMPARISONS.get(type(op))
            if swap is not None:
                new = copy.deepcopy(node)
                new.ops[index] = swap[0]()
                yield node, COMPARISON, swap[1], index, _bracketed(_unparsed(new))
    if isinstance(node, (ast.BinOp, ast.AugAssign)):
        swap_op = _ARITHMETIC.get(type(node.op))
        if swap_op is not None:
            changed = copy.deepcopy(node)
            changed.op = swap_op[0]()
            text = _unparsed(changed)
            yield (
                node,
                ARITHMETIC,
                swap_op[1],
                0,
                text if isinstance(node, ast.AugAssign) else _bracketed(text),
            )
    if isinstance(node, ast.BoolOp):
        swap_bool = _BOOLEANS[type(node.op)]
        other = copy.deepcopy(node)
        other.op = swap_bool[0]()
        yield node, BOOLEAN, swap_bool[1], 0, _bracketed(_unparsed(other))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        yield node, REMOVE_NOT, NOT_REMOVED, 0, _bracketed(_unparsed(copy.deepcopy(node.operand)))
    if isinstance(node, ast.Constant) and type(node.value) is int:
        for ordinal, (step, change) in enumerate(((1, PLUS_ONE), (-1, MINUS_ONE))):
            yield node, INTEGER, change, ordinal, _bracketed(_unparsed(ast.Constant(value=node.value + step)))
    if isinstance(node, ast.Return) and node.value is not None:
        if not (isinstance(node.value, ast.Constant) and node.value.value is None):
            yield node.value, RETURN_NONE, VALUE_TO_NONE, 0, "(None)"
    if _removable(node):
        yield node, REMOVE_STATEMENT, STATEMENT_REMOVED, 0, "pass"


def _bracketed(text: str | None) -> str | None:
    return None if text is None else f"({text})"


def sites(source: str) -> list[Site]:
    """Every possible change of `source`, in source order. An unreadable module has none."""
    text = normalise(source)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    found: list[Site] = []
    for node in _walk(tree):
        for target, kind, change, ordinal, new in _changes(node):
            line, end_line = getattr(target, "lineno", None), getattr(target, "end_lineno", None)
            if new is None or line is None or end_line is None:
                continue
            found.append(
                Site(line, target.col_offset, end_line, target.end_col_offset, kind, change, ordinal, new)  # type: ignore[attr-defined]
            )
    return sorted(
        found, key=lambda s: (s.line, s.column, s.end_line, s.end_column, s.kind, s.ordinal, s.change)
    )


def apply(source: str, site: Site) -> str | None:
    """`source` with the one change of `site`, on the same number of lines; None when the result is not valid Python.

    `ast` counts columns in UTF-8 bytes, so the splice is done on bytes.
    """
    data = normalise(source).encode("utf-8", "surrogatepass")
    starts = [0]
    for line in data.split(b"\n"):
        starts.append(starts[-1] + len(line) + 1)
    if site.end_line >= len(starts):
        return None
    begin, end = starts[site.line - 1] + site.column, starts[site.end_line - 1] + site.end_column
    extra = site.end_line - site.line
    new = site.replacement
    if new.startswith("(") and new.endswith(")"):
        new = new[:-1] + "\n" * extra + ")"  # line breaks inside brackets are free
    else:
        new = new + " \\\n" * extra  # a statement: carry the line on to where the removed one ended
    spliced = data[:begin] + new.encode("utf-8", "surrogatepass") + data[end:]
    try:
        result = spliced.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return result if _parses(result) else None


def _rank(code_sha: str, site: Site) -> str:
    return hashlib.sha256(f"{code_sha}:{site.key}".encode()).hexdigest()


def select(source: str, code_sha: str, cap: int) -> list[Mutant]:
    """At most `cap` mutants of `source`, picked and ordered by `code_sha`: the same package always gets the same ones."""
    if cap <= 0:
        return []
    original = normalise(source)
    chosen: list[Mutant] = []
    seen: set[str] = {original}
    for site in sorted(sites(original), key=lambda s: _rank(code_sha, s)):
        changed = apply(original, site)
        if changed is None or changed in seen:
            continue
        seen.add(changed)
        chosen.append(Mutant(site.line, site.kind, site.change, changed))
        if len(chosen) >= cap:
            break
    return chosen


# --- The result ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Survivor:
    file: str
    line: int
    kind: str
    change: str

    def as_dict(self) -> dict[str, Any]:
        return {"file": self.file, "line": self.line, "kind": self.kind, "change": self.change}

    def sentence(self) -> str:
        return f"{self.file} line {self.line}: {self.change} was not noticed by any test"


@dataclass(frozen=True)
class MutationResult:
    killed: int = 0
    survivors: tuple[Survivor, ...] = ()
    incomplete: bool = False
    note: str = ""  # why something was not measured; ToolForge's own words

    @property
    def survived(self) -> int:
        return len(self.survivors)

    @property
    def tried(self) -> int:
        return self.killed + self.survived

    @property
    def score(self) -> float | None:
        """Killed over tried, or None when nothing was tried: not measured is never 0."""
        return None if self.tried == 0 else self.killed / self.tried

    def metrics(self) -> dict[str, Any]:
        score = self.score
        return {
            "mutation": {
                "tried": self.tried,
                "killed": self.killed,
                "survived": self.survived,
                "score": None if score is None else round(score, 3),
                "incomplete": self.incomplete,
            },
            "mutation_survivors": [s.as_dict() for s in self.survivors],
        }

    def phrase(self) -> str:
        """A few words for the gate's summary."""
        partial = ", incomplete" if self.incomplete else ""
        if self.score is None:
            return f"mutation score not measured{partial}"
        return f"mutation score {self.score:.2f} ({self.killed} of {self.tried} changes noticed{partial})"


def survivor_lines(metrics: Mapping[str, Any] | None, files: Mapping[str, str], limit: int = 20) -> list[str]:
    """For a model that is asked to write better tests: each survivor with the author's own line, from a gate's stored metrics.

    The metrics are read defensively (they may come from the registry), and only changes from the closed list are repeated. The line
    text is the author's, so the caller must fence what this returns.
    """
    listed = metrics.get("mutation_survivors") if isinstance(metrics, Mapping) else None
    if not isinstance(listed, list):
        return []
    entries: list[tuple[int, str, str]] = []
    for item in listed:
        if not isinstance(item, Mapping):
            continue
        path, line, kind, change = (item.get(key) for key in ("file", "line", "kind", "change"))
        if not isinstance(path, str) or type(line) is not int or line < 1 or not isinstance(kind, str):
            continue
        if change not in KINDS.get(kind, ()):
            continue
        entries.append((line, clip(path, 120), change))
    out: list[str] = []
    for line, path, change in sorted(entries)[:limit]:
        text = f"{path} line {line}: {change} was not noticed by any test"
        body = files.get(path)
        if isinstance(body, str):
            rows = normalise(body).split("\n")
            if line <= len(rows) and rows[line - 1].strip():
                text += f"\n    the line: {clip(rows[line - 1].strip(), SOURCE_LINE_CHARS)}"
        out.append(text)
    return out


# --- Running mutants -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _TestRun:
    report: sandboxrun.TestReport | None
    elapsed_s: float
    sandbox_lost: bool


def _run_tests(
    ctx: GateContext,
    handle: Any,
    base: dict[str, Any],
    path: str,
    source: str,
    *,
    test_timeout_s: int,
    deadline_s: int,
) -> _TestRun:
    """The package's tests with `source` as the entrypoint module. The harness and the SDK are put back each time."""
    began = ctx.clock()
    try:
        handle.put(harness.HARNESS_PATH, harness.HARNESS_SOURCE.encode("utf-8"))
        handle.put(harness.SDK_PATH, sdk_source())
        handle.put(f"{harness.WORKSPACE}/pkg/{path}", source.encode("utf-8"))
        run = sandboxrun.run_harness(
            handle,
            ["--tests"],
            {**base, "test_timeout_s": test_timeout_s, "deadline_s": deadline_s},
            timeout_s=deadline_s + sandboxrun.GRACE_S,
            max_out=128 * 1024,
        )
    except SandboxError:
        # The main checks are already done. A mutant that took the sandbox down must not undo them: stop, and say it is incomplete.
        return _TestRun(None, ctx.clock() - began, True)
    report = sandboxrun.read_test_report(run.report) if run.usable else None
    return _TestRun(report, ctx.clock() - began, run.kind == "timeout")


def verdict(report: sandboxrun.TestReport | None, elapsed_s: float, deadline_s: int) -> str:
    """`killed`, `survived` or `undecided`, from what the harness said about one mutant."""
    if report is None:
        return "undecided"
    problems = report.failed_count + report.error_count
    if problems:
        listed = (*report.failed, *report.errors)
        if elapsed_s >= deadline_s and listed and all(item.error.startswith(_TIMED_OUT) for item in listed):
            return (
                "undecided"  # the run's own deadline may have cut a test short; that is not the test noticing
            )
        return "killed"
    if report.not_run or report.ran == 0:
        return "undecided"
    return "survived"


def run(
    ctx: GateContext,
    handle: Any,
    base: dict[str, Any],
    *,
    cap: int,
    test_timeout_s: int,
    reserve_s: float = 0.0,
    budget_s: float = BUDGET_S,
) -> MutationResult:
    """Try up to `cap` mutants in `handle`, which holds the loaded package and whose tests have just passed.

    `test_timeout_s` is what one test normally gets. `reserve_s` is gate time that must be left over afterwards. Never raises for
    anything a mutant did.
    """
    path = entry_file(ctx.package.manifest.entrypoint)
    source = ctx.package.files.get(path)
    if source is None:
        return MutationResult(incomplete=True, note="the entrypoint module is not one of the package's files")
    mutants = select(source, ctx.package.code_sha, cap)
    if not mutants:
        return MutationResult(note="the entrypoint module has nothing that the list of changes applies to")
    end = ctx.clock() + max(0.0, min(budget_s, ctx.remaining_s() - reserve_s))

    def left() -> float:
        return end - ctx.clock()

    def control(test_timeout_s: int) -> tuple[_TestRun, int] | None:
        deadline = min(CONTROL_DEADLINE_S, math.floor(left() - sandboxrun.GRACE_S))
        if deadline < 1:
            return None
        return (
            _run_tests(ctx, handle, base, path, source, test_timeout_s=test_timeout_s, deadline_s=deadline),
            deadline,
        )

    out_of_time = "the time budget ran out"
    first = control(test_timeout_s)
    if first is None:
        return MutationResult(incomplete=True, note=out_of_time)
    again = first[0].report
    if again is None or not again.clean or again.passed == 0:
        return MutationResult(
            incomplete=True,
            note="the unchanged tool did not pass its tests a second time, so changes to it could not be judged; "
            "make the tests independent of earlier runs",
        )
    baseline = first[0].elapsed_s
    per_test = max(MIN_TEST_TIMEOUT_S, min(test_timeout_s, math.ceil(2 * baseline) + MIN_TEST_TIMEOUT_S))
    wanted = per_test + 2 * math.ceil(baseline) + sandboxrun.GRACE_S
    after = baseline + 1  # kept back for the second control run
    enough = max(MIN_RUN_S, 1.5 * baseline + 1)

    killed = 0
    survivors: list[Survivor] = []
    decided = 0
    note = ""
    lost = False
    for mutant in mutants:
        available = left() - sandboxrun.GRACE_S - after
        if available < enough:
            note = out_of_time
            break
        deadline = min(wanted, math.floor(available))
        done = _run_tests(
            ctx, handle, base, path, mutant.source, test_timeout_s=per_test, deadline_s=deadline
        )
        outcome = verdict(done.report, done.elapsed_s, deadline)
        if outcome == "killed":
            killed += 1
            decided += 1
        elif outcome == "survived":
            survivors.append(Survivor(path, mutant.line, mutant.kind, mutant.change))
            decided += 1
        else:
            note = "at least one run under a change gave no usable verdict"
        if done.sandbox_lost:
            lost, note = True, "the sandbox stopped while a change was being tried"
            break

    if decided and not lost:
        last = control(per_test)
        report = last[0].report if last is not None else None
        if report is not None and report.failed_count + report.error_count:
            return MutationResult(
                incomplete=True,
                note="the unchanged tool stopped passing its tests after the changed ones ran, so none of the verdicts can be trusted",
            )
        if report is None or report.not_run:
            note = "the unchanged tool could not be run again afterwards"
    ordered = tuple(sorted(survivors, key=lambda s: (s.line, s.kind, s.change)))
    # `note` is set exactly when something that was meant to be measured was not.
    return MutationResult(killed, ordered, incomplete=bool(note) or decided < len(mutants), note=note)


__all__ = [
    "BUDGET_S",
    "KINDS",
    "Mutant",
    "MutationResult",
    "Site",
    "Survivor",
    "apply",
    "kinds_markdown",
    "normalise",
    "run",
    "select",
    "sites",
    "survivor_lines",
    "verdict",
]
