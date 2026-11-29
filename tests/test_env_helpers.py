"""The shared environment scrub (tests/env_helpers.py)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from env_helpers import TESTS, scrub_toolforge_environment


def test_it_removes_toolforge_variables_and_only_those_and_restores_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TOOLFORGE_CHALLENGER_MODEL", "some-model")
    monkeypatch.setenv("TOOLFORGE_LLM_API_KEY", "secret")
    monkeypatch.setenv("UNRELATED_SETTING", "kept")
    before = Path.cwd()

    with pytest.MonkeyPatch.context() as inner:
        removed = scrub_toolforge_environment(inner)
        assert {"TOOLFORGE_CHALLENGER_MODEL", "TOOLFORGE_LLM_API_KEY"} <= set(removed)
        assert not [n for n in os.environ if n.startswith("TOOLFORGE_")]
        assert os.environ["UNRELATED_SETTING"] == "kept"
        assert Path.cwd() == TESTS

    assert os.environ["TOOLFORGE_CHALLENGER_MODEL"] == "some-model" and Path.cwd() == before


def test_the_names_it_returns_never_include_a_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOOLFORGE_LLM_API_KEY", "sk-do-not-print")
    with pytest.MonkeyPatch.context() as inner:
        assert "sk-do-not-print" not in repr(scrub_toolforge_environment(inner))
