"""Who did it (S04): the events of `operator.jsonl` carry `by` and `claimed`, and the command line's name is a claim."""

from __future__ import annotations

from pathlib import Path

import pytest
from dashboard_helpers import NETWORK, make_settings, submit
from verify_helpers import MemoryLedgers

from toolforge import operators
from toolforge.registry import Registry
from toolforge.services import operator_actions


@pytest.fixture
def registry(tmp_path: Path):
    with Registry(tmp_path / "home") as reg:
        yield reg


def test_a_command_line_action_records_the_os_user_as_a_claim(tmp_path, registry, monkeypatch) -> None:
    monkeypatch.setattr(operators.getpass, "getuser", lambda: "ci-user")
    settings = make_settings(tmp_path)
    submit(settings, registry)
    submit(settings, registry, version="0.2.0", parent_version="0.1.0")
    ledgers = MemoryLedgers()
    operator_actions.promote(settings, registry, "my_tool@0.1.0", "first", ledger_factory=ledgers)
    operator_actions.promote(settings, registry, "my_tool@0.2.0", "better", ledger_factory=ledgers)
    operator_actions.quarantine(settings, registry, "my_tool@0.2.0", "odd", ledger_factory=ledgers)
    operator_actions.release(settings, registry, "my_tool@0.2.0", "ok", ledger_factory=ledgers)
    operator_actions.rollback(settings, registry, "my_tool", "0.1.0", "back", ledger_factory=ledgers)
    assert len(ledgers.events) >= 6  # the deprecations the actions caused are events too
    for _, actor, _, payload in ledgers.events:
        assert actor == "operator" and payload["by"] == "ci-user" and payload["claimed"] is True


def test_a_named_identity_is_recorded_as_proved_and_reaches_the_deprecation_it_caused(
    tmp_path, registry
) -> None:
    settings = make_settings(tmp_path)
    submit(settings, registry)
    submit(settings, registry, version="0.2.0", parent_version="0.1.0")
    ledgers = MemoryLedgers()
    alice = operators.Identity("alice", operators.ADMIN, False)
    operator_actions.promote(settings, registry, "my_tool@0.1.0", "first", ledger_factory=ledgers, by=alice)
    operator_actions.promote(settings, registry, "my_tool@0.2.0", "better", ledger_factory=ledgers, by=alice)
    assert {"forge.promoted", "forge.deprecated"} <= set(ledgers.types)
    assert {(p["by"], p["claimed"]) for *_, p in ledgers.events} == {("alice", False)}


def test_a_denial_and_an_approval_carry_the_name(tmp_path, registry) -> None:
    settings = make_settings(tmp_path)
    submit(settings, registry, name="net_tool", permissions=NETWORK)
    submit(settings, registry, name="other_net", permissions=NETWORK)
    ledgers = MemoryLedgers()
    bob = operators.Identity("bob", operators.ADMIN, False)
    operator_actions.decide(settings, registry, 1, "deny", "no", ledger_factory=ledgers, by=bob)
    operator_actions.decide(settings, registry, 2, "approve", "yes", ledger_factory=ledgers, by=bob)
    assert ledgers.events and {(p["by"], p["claimed"]) for *_, p in ledgers.events} == {("bob", False)}
