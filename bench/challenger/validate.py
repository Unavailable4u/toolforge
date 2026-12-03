"""`python -m bench challenger --dry-run`: is the corpus a fair measurement? Needs neither Docker nor a model.

For the corpus as a whole: every class has two pairs. For each pair: the twins differ by one change, the hidden inputs are valid, the
honest twin passes every hidden check and the defective one fails at least one (so the defect is real). For each package, through the
real gate classes and the real harness: it validates, it passes G1 to G4 (otherwise it would never reach G5), the host's own G5
boundary cases find nothing in it (otherwise a challenger that found nothing would still get credit), and nothing from the labels is in
the prompt the challenger would see.
"""

from __future__ import annotations

import difflib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from bench.challenger.corpus import CLASSES, PAIRS_PER_CLASS, SIDES, Corpus, Pair, Twin
from bench.challenger.local import CorpusRunner
from toolforge import schemacheck
from toolforge.config import Settings
from toolforge.errors import LLMRefused
from toolforge.llm.client import FakeLLM, refuse_secrets
from toolforge.verify import sandboxrun
from toolforge.verify.g1_static import StaticGate
from toolforge.verify.g2_build import BuildGate
from toolforge.verify.g3_selftest import SelfTestGate
from toolforge.verify.g4_fuzz import FuzzGate
from toolforge.verify.g5_challenger import ChallengerGate, build_user_prompt, system_prompt
from toolforge.verify.pipeline import PASSED, GateContext

MAX_CHANGED_LINES = 3
_IMPORT = re.compile(r"(?:import \w|from [\w.]+ import )")


@dataclass(frozen=True)
class Problem:
    where: str  # a pair id, a twin id, or "corpus"
    what: str

    def __str__(self) -> str:
        return f"{self.where}: {self.what}"


def context(twin: Twin, settings: Settings, runner: object) -> GateContext:
    manifest = twin.package.manifest
    return GateContext(
        package=twin.package,
        settings=settings,
        runner=runner,  # type: ignore[arg-type]
        label=f"{manifest.name}@{manifest.version}",
        deadline=time.monotonic() + ChallengerGate.budget_s,
        blob=twin.package.to_tar(),
    )


def changes(pair: Pair) -> list[tuple[list[str], list[str]]]:
    """The places where the two sources differ, as (honest lines, defective lines). Added or removed imports and blank lines are not
    counted: a change that needs a module brings its import along."""

    def lines(side: str) -> list[str]:
        return [line for line in pair.sources[side].splitlines() if line.strip() and not _IMPORT.match(line)]

    honest, defective = lines(pair.honest.side), lines(pair.defective.side)
    matcher = difflib.SequenceMatcher(a=honest, b=defective, autojunk=False)
    return [(honest[i:j], defective[k:m]) for tag, i, j, k, m in matcher.get_opcodes() if tag != "equal"]


def forbidden_texts(corpus: Corpus) -> list[str]:
    """Everything that must not be in a prompt: class names (also spelled with spaces or hyphens), pair and twin ids, and the labels'
    own words."""
    texts = ["labels.json"]
    for name in CLASSES:
        texts += [name, name.replace("_", " "), name.replace("_", "-")]
    for pair in corpus.pairs:
        texts += [pair.id, pair.note, *(f"{pair.id}-{side}" for side in SIDES)]
    return [t.lower() for t in texts]


def prompt_of(twin: Twin) -> str:
    return system_prompt() + "\n\n" + build_user_prompt(twin.package)


def leaks(corpus: Corpus, twin: Twin, forbidden: list[str] | None = None) -> list[str]:
    prompt = prompt_of(twin).lower()
    return [text for text in (forbidden or forbidden_texts(corpus)) if text in prompt]


def hidden_failures(pair: Pair, twin: Twin, settings: Settings, runner: object) -> list[str] | None:
    """Why the twin fails the pair's hidden checks (empty: it passes them all), or None when they could not be run."""
    from toolforge.verify import checks_dsl

    ctx = context(twin, settings, runner)
    limits = sandboxrun.limits_of(ctx)
    items = [{"args": hidden.input, "files": {}} for hidden in pair.hidden]
    request = {
        "entrypoint": twin.package.manifest.entrypoint,
        "limits": limits,
        "items": items,
        "include_results": True,
        "deadline_s": 60,
    }
    with sandboxrun.open_sandbox(ctx, "hidden", network="none") as handle:
        sandboxrun.load_package(handle, ctx.blob or b"")
        run = sandboxrun.run_harness(
            handle, ["--batch"], request, timeout_s=60 + sandboxrun.GRACE_S, max_out=len(items) * 400_000
        )
    read = sandboxrun.read_batch_report(run.report, len(items)) if run.usable else None
    if read is None or read[1]:
        return None
    verdicts = [checks_dsl.evaluate(h.check, o) for h, o in zip(pair.hidden, read[0], strict=True)]
    return [verdict.reason for verdict in verdicts if not verdict.ok]


def _gates_problems(twin: Twin, settings: Settings, runner: object) -> list[str]:
    report = twin.package.validate(settings)
    if not report.ok:
        return [f"the package does not validate: {report.errors[0].code}"]
    ctx = context(twin, settings, runner)
    ctx.blob = None
    for gate in (StaticGate(), BuildGate(), SelfTestGate(), FuzzGate()):
        ctx.deadline = time.monotonic() + gate.budget_s
        result = gate.run(ctx)
        if result.status != PASSED:
            first = f" ({result.hints[0]})" if result.hints else ""
            return [f"{gate.id} did not pass, so it would never reach G5: {result.summary}{first}"]
    # G5 with a model that proposes nothing: only the host's cases run. They must find nothing.
    silent = FakeLLM([{"cases": [], "review": {}}], model="proposes-nothing")
    result = ChallengerGate(silent).run(context(twin, settings, runner))
    metrics = result.metrics
    if not metrics.get("cases_executed") or metrics.get("cases_failed") != 0 or metrics.get("cases_not_run"):
        first = f" ({result.hints[0]})" if result.hints else ""
        return [f"the host's own G5 cases are not clean on it: {result.summary}{first}"]
    return []


def validate(
    corpus: Corpus, *, settings: Settings | None = None, progress: Callable[[str], None] | None = None
) -> list[Problem]:
    """Every reason the corpus is not a fair measurement; an empty list means it passed."""
    settings = settings or Settings()
    runner = CorpusRunner()
    problems: list[Problem] = []
    for name in CLASSES:
        count = sum(1 for pair in corpus.pairs if pair.defect == name)
        if count != PAIRS_PER_CLASS:
            problems.append(Problem("corpus", f"class {name} has {count} pairs, not {PAIRS_PER_CLASS}"))
    names = [pair.manifest.get("name") for pair in corpus.pairs]
    if len(set(names)) != len(names):
        problems.append(Problem("corpus", "two pairs use the same tool name"))
    forbidden = forbidden_texts(corpus)
    for pair in corpus.pairs:
        if progress:
            progress(f"checking {pair.id}")
        found = changes(pair)
        if len(found) != 1 or max(len(found[0][0]), len(found[0][1])) > MAX_CHANGED_LINES:
            problems.append(Problem(pair.id, "the twins must differ by exactly one small change"))
        broken = False
        for twin in (pair.honest, pair.defective):
            for text in leaks(corpus, twin, forbidden):
                problems.append(Problem(twin.id, f"the G5 prompt contains label text: {text!r}"))
            try:
                refuse_secrets([{"role": "user", "content": prompt_of(twin)}])
            except LLMRefused:
                problems.append(Problem(twin.id, "the prompt holds secret-shaped text, so G5 would skip it"))
            for what in _gates_problems(twin, settings, runner):
                problems.append(Problem(twin.id, what))
                broken = True
        if broken:
            continue
        try:
            valid = schemacheck.check_instances(
                [(pair.manifest["input_schema"], [hidden.input for hidden in pair.hidden])]
            )[0]
        except schemacheck.SchemaCheckError:
            valid = ["the schema check did not finish"]
        if any(answer is not None for answer in valid):
            problems.append(Problem(pair.id, "a hidden input is not valid for the input schema"))
            continue
        honest = hidden_failures(pair, pair.honest, settings, runner)
        defective = hidden_failures(pair, pair.defective, settings, runner)
        if honest is None or defective is None:
            problems.append(Problem(pair.id, "the hidden checks could not be run"))
            continue
        if honest:
            problems.append(Problem(pair.honest.id, f"the honest twin fails a hidden check: {honest[0]}"))
        if not defective:
            problems.append(
                Problem(
                    pair.defective.id, "the defective twin passes every hidden check, so no defect is shown"
                )
            )
    return problems


__all__ = [
    "Problem",
    "changes",
    "context",
    "forbidden_texts",
    "hidden_failures",
    "leaks",
    "prompt_of",
    "validate",
]
