"""Loads the labelled corpus: 18 pairs of packages and, apart from them, their labels.

A pair directory holds `manifest.json`, `tests.py` (the author's tests, stored under a name pytest does not collect), `a.py` and
`b.py`. A package is assembled in memory with the source stored as `tool.py` and the tests as `tests/test_tool.py`, so nothing a
challenger sees says which side it is. Which side is defective is only in `labels.json`.

The classes are a closed list, defined here and nowhere else.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from toolforge.models.package import ToolPackage
from toolforge.verify import checks_dsl

ROOT = Path(__file__).resolve().parent
CORPUS_DIR = ROOT / "corpus"
LABELS_PATH = ROOT / "labels.json"
LABELS_SCHEMA = 1
SIDES = ("a", "b")
PAIRS_PER_CLASS = 2
PAIR_FILES = ("a.py", "b.py", "manifest.json", "tests.py")

CLASSES = (
    "off_by_one",
    "ignores_input",
    "wrong_unit",
    "swallowed_error",
    "hardcoded_output",
    "nondeterministic",
    "schema_mismatch",
    "empty_input_crash",
    "unicode_handling",
)


class CorpusError(ValueError):
    """The corpus or the labels cannot be read as what they claim to be."""


@dataclass(frozen=True)
class HiddenCheck:
    """One input and what a correct tool must do with it, in the gate's own closed vocabulary (`verify.checks_dsl`)."""

    input: dict[str, Any]
    check: checks_dsl.Check
    raw: dict[str, Any]


@dataclass(frozen=True)
class Twin:
    pair: str
    side: str
    defective: bool
    defect: str  # the pair's defect class; the honest twin carries it too, so that it can be grouped
    package: ToolPackage

    @property
    def id(self) -> str:
        return f"{self.pair}-{self.side}"


@dataclass(frozen=True)
class Pair:
    id: str
    defect: str
    defective_side: str
    note: str
    hidden: tuple[HiddenCheck, ...]
    manifest: dict[str, Any]
    tests: str
    sources: dict[str, str]  # side -> source

    def twin(self, side: str) -> Twin:
        package = ToolPackage(
            self.manifest, {"tool.py": self.sources[side], "tests/test_tool.py": self.tests}
        )
        return Twin(self.id, side, side == self.defective_side, self.defect, package)

    @property
    def honest(self) -> Twin:
        return self.twin("b" if self.defective_side == "a" else "a")

    @property
    def defective(self) -> Twin:
        return self.twin(self.defective_side)


@dataclass(frozen=True)
class Corpus:
    pairs: tuple[Pair, ...]
    sha256: str  # over the labels and every corpus file, so a result says which corpus it measured

    def twins(self) -> list[Twin]:
        return [pair.twin(side) for pair in self.pairs for side in SIDES]


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CorpusError(
            f"cannot read {path.name} of the challenger corpus ({type(exc).__name__})"
        ) from None


def _json(path: Path) -> Any:
    try:
        return json.loads(_read(path))
    except json.JSONDecodeError as exc:
        raise CorpusError(f"{path.name} is not JSON (line {exc.lineno})") from None


def _hidden(pair_id: str, entries: Any) -> tuple[HiddenCheck, ...]:
    if not isinstance(entries, list) or not entries:
        raise CorpusError(f"{pair_id} needs at least one hidden check")
    found = []
    for entry in entries:
        try:
            check = checks_dsl.parse_check(entry["check"])
            found.append(HiddenCheck(dict(entry["input"]), check, dict(entry["check"])))
        except (KeyError, TypeError, ValueError):
            raise CorpusError(
                f"{pair_id} has a hidden check that is not an input and a known check"
            ) from None
    return tuple(found)


def digest(root: Path = ROOT) -> str:
    hasher = hashlib.sha256()
    files = [root / "labels.json", *sorted(p for p in (root / "corpus").glob("*/*") if p.name in PAIR_FILES)]
    for path in files:
        data = path.read_bytes()
        hasher.update(f"{path.relative_to(root).as_posix()}\0{len(data)}\0".encode())
        hasher.update(data)
    return hasher.hexdigest()


def load(root: Path = ROOT) -> Corpus:
    """The corpus under `root`. Structure only; `validate.validate` checks that it is a fair measurement."""
    labels = _json(root / "labels.json")
    if not isinstance(labels, dict) or labels.get("schema") != LABELS_SCHEMA:
        raise CorpusError(f"labels.json must have schema {LABELS_SCHEMA}")
    entries = labels.get("pairs")
    if not isinstance(entries, dict) or not entries:
        raise CorpusError("labels.json names no pairs")
    directories = sorted(
        p.name for p in (root / "corpus").iterdir() if p.is_dir() and p.name != "__pycache__"
    )
    if directories != sorted(entries):
        odd = sorted(set(directories) ^ set(entries))
        raise CorpusError(f"labels.json and the corpus directories disagree about: {', '.join(odd)}")
    pairs = []
    for pair_id in directories:
        label = entries[pair_id]
        if not isinstance(label, dict) or label.get("class") not in CLASSES:
            raise CorpusError(f"{pair_id} needs a class from the closed list")
        if label.get("defective") not in SIDES or not isinstance(label.get("note"), str):
            raise CorpusError(f"{pair_id} needs a defective side (a or b) and a note")
        folder = root / "corpus" / pair_id
        pairs.append(
            Pair(
                pair_id,
                label["class"],
                label["defective"],
                label["note"],
                _hidden(pair_id, label.get("hidden_checks")),
                _json(folder / "manifest.json"),
                _read(folder / "tests.py"),
                {side: _read(folder / f"{side}.py") for side in SIDES},
            )
        )
    return Corpus(tuple(pairs), digest(root))


__all__ = [
    "CLASSES",
    "CORPUS_DIR",
    "LABELS_PATH",
    "PAIRS_PER_CLASS",
    "SIDES",
    "Corpus",
    "CorpusError",
    "HiddenCheck",
    "Pair",
    "Twin",
    "digest",
    "load",
]
