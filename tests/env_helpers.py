"""One definition of "the developer's own settings are not visible to a test" (P21 follow-up).

The autouse fixture in `conftest.py` applies it to every test. A fixture with a wider scope than a function (`scope="module"`) is built
before that fixture runs, so it has to apply the same scrub itself; `tests/test_demo_run.py` does, because the scripted demo starts a real
server whose gates call a challenger model if the shell has one configured.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

TESTS = Path(__file__).parent


def scrub_toolforge_environment(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Remove every `TOOLFORGE_*` variable and move out of the repository root (a stray `.env` there is not read).

    Returns the names it removed, so a caller can say what it hid. Undone when `monkeypatch` is.
    """
    removed = sorted(name for name in os.environ if name.startswith("TOOLFORGE_"))
    for name in removed:
        monkeypatch.delenv(name)
    monkeypatch.chdir(TESTS)
    return removed
