"""An unraisable exception fails the run (P24, work item 3).

Something that is garbage collected without being closed (a socket, a transport, a file) raises inside its finalizer, where no `try`
can catch it. Python prints it and moves on; pytest turns it into `PytestUnraisableExceptionWarning` and blames whichever test was
running at the time. P24 found that report once, in `test_context_budget`, and made it an error in `pyproject.toml` so a leak cannot
come back unnoticed. The test below proves the filter is in force by running a real pytest in a subprocess.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILTER = "error::pytest.PytestUnraisableExceptionWarning"

LEAKY = '''
class Leaky:
    """Stands in for an object that was never closed: its finalizer fails, as urllib3's did."""

    def __del__(self) -> None:
        raise RuntimeError("never closed")


def test_the_leak_is_finalized_while_this_test_runs() -> None:
    Leaky()
'''


def _pytest_on_the_leaky_test(tmp_path: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    test = tmp_path / "test_leaky.py"
    test.write_text(LEAKY, encoding="utf-8")
    command = [sys.executable, "-m", "pytest", "-c", str(ROOT / "pyproject.toml"), "--rootdir", str(tmp_path)]
    command += ["-p", "no:cacheprovider", str(test), *extra]
    return subprocess.run(command, capture_output=True, text=True, cwd=tmp_path, check=False, timeout=120)  # noqa: S603 (our own interpreter)


def test_pyproject_makes_an_unraisable_exception_an_error() -> None:
    options = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"][
        "ini_options"
    ]
    assert FILTER in options["filterwarnings"]


def test_the_stand_in_leak_is_reported_when_the_filter_is_relaxed(tmp_path: Path) -> None:
    """The control: without it, the next test could not tell a working filter from a leak that never happens."""
    done = _pytest_on_the_leaky_test(tmp_path, "-W", "always::pytest.PytestUnraisableExceptionWarning")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "PytestUnraisableExceptionWarning" in done.stdout and "never closed" in done.stdout


def test_an_unraisable_exception_fails_the_run_under_the_projects_settings(tmp_path: Path) -> None:
    done = _pytest_on_the_leaky_test(tmp_path)
    assert done.returncode != 0, done.stdout + done.stderr
    assert "PytestUnraisableExceptionWarning" in done.stdout and "never closed" in done.stdout
