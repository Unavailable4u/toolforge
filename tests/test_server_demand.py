"""Demand signals through `forge_find` (P30): a miss is recorded, a good match is not, the reply never changes, and agents cannot read it."""

from __future__ import annotations

from pathlib import Path

import pytest
from server_helpers import Env, data, make_env

from toolforge.server import tools
from toolforge.services.demand import list_wanted


@pytest.fixture
def env(tmp_path: Path):
    environment = make_env(tmp_path)
    yield environment
    environment.registry.close()


def _demand_rows(env: Env) -> list[dict]:
    return [
        dict(r)
        for r in env.registry.db.query("SELECT query, count, best_confidence FROM demand ORDER BY key")
    ]


def test_a_find_with_no_result_is_recorded_for_the_operator(env: Env) -> None:
    data(env.call("forge_find", {"query": "translate a poem to klingon"}))
    data(env.call("forge_find", {"query": "To Klingon: translate a poem"}))
    assert _demand_rows(env) == [
        {"query": "translate a poem to klingon", "count": 2, "best_confidence": "none"}
    ]
    [row] = list_wanted(env.registry.db, env.settings)
    assert row.count == 2 and row.build_command == "toolforge build 'translate a poem to klingon'"


def test_a_find_whose_best_match_is_low_is_recorded(env: Env) -> None:
    env.add_tool(
        name="word_counter", description="Count the words in a piece of text and report how many there are."
    )
    out = data(env.call("forge_find", {"query": "count banana pipeline quantum rocket"}))
    assert out["results"] and out["results"][0]["confidence"] == "low"
    assert _demand_rows(env) == [
        {"query": "count banana pipeline quantum rocket", "count": 1, "best_confidence": "low"}
    ]


def test_a_find_with_a_good_match_records_nothing(env: Env) -> None:
    env.add_tool(
        name="word_counter", description="Count the words in a piece of text and report how many there are."
    )
    out = data(env.call("forge_find", {"query": "count the words in text"}))
    assert out["results"][0]["confidence"] in {"high", "medium"}
    assert _demand_rows(env) == []


def test_the_reply_is_the_same_whether_or_not_a_row_is_written(tmp_path: Path) -> None:
    on = make_env(tmp_path / "on")
    off = make_env(tmp_path / "off", demand_retention_days=0)
    try:
        first = data(on.call("forge_find", {"query": "translate a poem to klingon"}))
        second = data(off.call("forge_find", {"query": "translate a poem to klingon"}))
        assert first == second
        assert _demand_rows(on) and _demand_rows(off) == []
    finally:
        on.registry.close()
        off.registry.close()


class Exploding:
    def record(self, query, results):
        raise RuntimeError("the disk is on fire")


def test_a_recording_error_does_not_reach_the_agent(env: Env) -> None:
    expected = data(env.call("forge_find", {"query": "translate a poem to klingon"}))
    service = tools.ToolService(
        env.settings,
        env.registry,
        env.app.service._forge,
        env.runner,
        demand=Exploding(),  # type: ignore[arg-type]
    )
    assert service.find("translate a poem to klingon") == expected


def test_a_closed_database_does_not_reach_the_agent(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_transaction():
        raise RuntimeError("database is locked")

    expected = data(env.call("forge_find", {"query": "plot a sankey diagram"}))
    monkeypatch.setattr(env.registry.db, "transaction", broken_transaction)
    assert data(env.call("forge_find", {"query": "plot a sankey diagram"})) == expected


def test_reading_demand_is_operator_only() -> None:
    assert "list_wanted" in tools.OPERATOR_ONLY
    names = {t.name for t in tools.META_TOOLS}
    assert not [n for n in names if "want" in n or "demand" in n]
