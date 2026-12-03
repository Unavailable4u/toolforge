"""The Python versions ToolForge claims to work on are the ones CI runs (P24, work items 1 and 6).

`requires-python` says what the package allows; the `fast` job in `.github/workflows/ci.yml` says what is tested; the README and the
WSL2 page say both in one sentence. This file keeps the three from drifting apart, so that no document names a Python version CI does
not run. The `full` job stays on the runtime image's Python on purpose.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
PAGES_WITH_THE_SENTENCE = ("README.md", "docs/guide/06-wsl2-setup.md")


def _job(name: str) -> str:
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \w+:\n|\Z)", CI, re.MULTILINE | re.DOTALL)
    assert match, f"ci.yml has no job {name}"
    return match.group(1)


def matrix_versions() -> list[str]:
    """The `python-version` list of the `fast` job's matrix, in the order written."""
    match = re.search(r"^\s+python-version:\s*\[([^\]]*)\]", _job("fast"), re.MULTILINE)
    assert match, "the fast job has no `python-version: [...]` matrix"
    return re.findall(r"\"(\d+\.\d+)\"", match.group(1))


def minimum_version() -> str:
    allowed = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "requires-python"
    ]
    match = re.fullmatch(r">=(\d+\.\d+)", allowed)
    assert match, f"requires-python is {allowed!r}: this test reads a plain lower bound"
    return match.group(1)


def sentence(minimum: str, versions: list[str]) -> str:
    """`3.12 or newer; CI runs 3.12, 3.13 and 3.14`: what the README and the WSL2 page must say, built from the two sources."""
    listed = versions[0] if len(versions) == 1 else ", ".join(versions[:-1]) + " and " + versions[-1]
    return f"{minimum} or newer; CI runs {listed}"


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def test_the_sentence_is_built_the_way_the_documents_write_it() -> None:
    assert sentence("3.12", ["3.12", "3.13", "3.14"]) == "3.12 or newer; CI runs 3.12, 3.13 and 3.14"
    assert sentence("3.12", ["3.12", "3.13"]) == "3.12 or newer; CI runs 3.12 and 3.13"
    assert sentence("3.12", ["3.12"]) == "3.12 or newer; CI runs 3.12"


def test_the_fast_job_runs_the_matrix_on_the_version_it_names() -> None:
    fast = _job("fast")
    assert "python-version: ${{ matrix.python-version }}" in fast
    assert "fail-fast: false" in fast, "one failing Python must not hide the result on the others"
    versions = matrix_versions()
    assert len(versions) == len(set(versions)) and versions == sorted(versions, key=_key)


def test_the_matrix_starts_at_the_lowest_version_the_package_allows() -> None:
    assert matrix_versions()[0] == minimum_version(), "requires-python allows a version that CI does not run"


def test_the_full_job_stays_on_the_runtime_images_python() -> None:
    full = _job("full")
    assert 'python-version: "3.12"' in full and "matrix" not in full
    for dockerfile in ("images/runtime/Dockerfile", "deploy/Dockerfile"):
        assert re.search(
            r"^FROM python:3\.12-slim", (ROOT / dockerfile).read_text(encoding="utf-8"), re.MULTILINE
        ), dockerfile


def test_the_readme_and_the_wsl2_page_say_exactly_what_ci_runs() -> None:
    expected = sentence(minimum_version(), matrix_versions())
    for name in PAGES_WITH_THE_SENTENCE:
        text = (ROOT / name).read_text(encoding="utf-8")
        assert expected in text, f"{name} must contain: {expected}"
        claimed = set(re.findall(r"CI runs ([\d., and]+\d)", text))
        assert claimed == {expected.split("CI runs ")[1]}, (
            f"{name} names a different set of versions: {claimed}"
        )
