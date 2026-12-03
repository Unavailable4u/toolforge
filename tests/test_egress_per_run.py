"""P25 around the pool: what a run's own ledger says when it restarts the proxy, the setting, and what is never an egress attempt."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_runner_with_stand_in import Factory, FakeManager, spec

from toolforge import ledger as ledger_module
from toolforge.config import EGRESS_WAIT_DEFAULT_S, EGRESS_WAIT_MAX_S, Settings
from toolforge.errors import SandboxUnavailable
from toolforge.sandbox import minilocker_runner
from toolforge.sandbox.base import PROXY_EVENT_TYPES, split_events
from toolforge.sandbox.minilocker_runner import EgressPool, MiniLockerRunner

pytestmark = pytest.mark.usefixtures("minilocker")

ROOT = Path(__file__).resolve().parent.parent
A, B = "a.example.com", "b.example.org"


def runner_with(pool: EgressPool, factory: Factory | None = None) -> tuple[MiniLockerRunner, Factory]:
    factory = factory or Factory()
    return MiniLockerRunner(pool=pool, sandbox_factory=factory), factory


def ledger_types(path: Path) -> list[str]:
    events, problem = ledger_module.read_ledger(path)
    assert problem is None
    return [e["type"] for e in events]


def reconfigured(path: Path) -> list[dict]:
    events, _ = ledger_module.read_ledger(path)
    return [e["payload"] for e in events if e["type"] == "egress.reconfigured"]


# -- the run's own ledger ----------------------------------------------------------------------------------------------------


def test_a_run_that_restarts_the_proxy_says_so_in_its_own_ledger(tmp_path: Path) -> None:
    runner, _ = runner_with(EgressPool(FakeManager))
    first, second = tmp_path / "first.jsonl", tmp_path / "second.jsonl"
    runner.open(spec(tmp_path, network=(A,), ledger_path=str(first))).close()
    runner.open(spec(tmp_path, network=(B,), ledger_path=str(second))).close()
    assert reconfigured(first) == [
        {"hosts_before": [], "hosts_after": [A], "services_before": [], "services_after": []}
    ]
    assert reconfigured(second) == [
        {"hosts_before": [A], "hosts_after": [B], "services_before": [], "services_after": []}
    ]
    types = ledger_types(second)
    assert types.index("egress.reconfigured") < types.index(
        "sandbox.created"
    )  # recorded even if the box never came up


def test_a_run_with_the_same_hosts_as_the_proxy_runs_writes_no_event(tmp_path: Path) -> None:
    runner, _ = runner_with(EgressPool(FakeManager))
    runner.open(spec(tmp_path, network=(A,), ledger_path=str(tmp_path / "1.jsonl"))).close()
    runner.open(spec(tmp_path, network=(A,), ledger_path=str(tmp_path / "2.jsonl"))).close()
    assert reconfigured(tmp_path / "2.jsonl") == []


def test_the_restart_is_not_counted_as_an_egress_attempt(tmp_path: Path) -> None:
    runner, _ = runner_with(EgressPool(FakeManager))
    handle = runner.open(spec(tmp_path, network=(A,), ledger_path=str(tmp_path / "1.jsonl")))
    summary = handle.close()
    assert "egress.reconfigured" in ledger_types(tmp_path / "1.jsonl") and summary.egress_attempts == []


def test_the_second_run_cannot_have_the_first_runs_host_in_the_pool(tmp_path: Path) -> None:
    pool = EgressPool(FakeManager)
    runner, _ = runner_with(pool)
    runner.open(spec(tmp_path, network=(A,), ledger_path=str(tmp_path / "1.jsonl"))).close()
    handle = runner.open(spec(tmp_path, network=(B,), ledger_path=str(tmp_path / "2.jsonl")))
    assert pool.allowed == {B}
    handle.close()


def test_a_run_that_cannot_open_its_box_still_gives_the_proxy_back_and_keeps_the_event(
    tmp_path: Path,
) -> None:
    pool = EgressPool(FakeManager)
    runner, _ = runner_with(pool, Factory(error=OSError("socket closed")))
    path = tmp_path / "failed.jsonl"
    with pytest.raises(SandboxUnavailable):
        runner.open(spec(tmp_path, network=(A,), ledger_path=str(path)))
    assert pool.users == 0 and len(reconfigured(path)) == 1
    # and the next caller, with another set, is not made to wait for a run that is gone
    assert pool.acquire([B]) is not None and pool.allowed == {B}


def test_a_ledger_that_cannot_record_the_restart_gives_the_proxy_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = minilocker_runner.ToolforgeLedger.append

    def refuse(self, actor, type, payload=None):  # type: ignore[no-untyped-def]
        if type == "egress.reconfigured":
            raise OSError("disk full")
        return real(self, actor, type, payload)

    monkeypatch.setattr(minilocker_runner.ToolforgeLedger, "append", refuse)
    pool = EgressPool(FakeManager)
    runner, factory = runner_with(pool)
    with pytest.raises(OSError, match="disk full"):
        runner.open(spec(tmp_path, network=(A,)))
    assert pool.users == 0 and factory.boxes == []


def test_a_busy_proxy_refuses_before_any_box_exists(tmp_path: Path) -> None:
    pool = EgressPool(FakeManager)  # wait_s 0
    runner, factory = runner_with(pool)
    held = runner.open(spec(tmp_path, network=(A,), ledger_path=str(tmp_path / "1.jsonl")))
    with pytest.raises(SandboxUnavailable, match="egress is busy"):
        runner.open(spec(tmp_path, network=(B,), ledger_path=str(tmp_path / "2.jsonl")))
    assert len(factory.boxes) == 1 and pool.users == 1
    held.close()
    assert pool.users == 0


# -- split_events -------------------------------------------------------------------------------------------------------------


def test_a_proxy_event_is_never_an_egress_attempt_wherever_it_is_written() -> None:
    events = [
        {"type": "egress.reconfigured", "payload": {}},
        {"type": "egress.allowed", "payload": {"host": A}},
        {"type": "egress.blocked", "payload": {"host": B}},
        {"type": "canary.seeded", "payload": {}},
    ]
    decoys, egress = split_events(events)
    assert [e["type"] for e in egress] == ["egress.allowed", "egress.blocked"]
    assert [e["type"] for e in decoys] == ["canary.seeded"]
    assert PROXY_EVENT_TYPES == ("egress.reconfigured",)


# -- the setting --------------------------------------------------------------------------------------------------------------


def test_the_wait_defaults_to_twenty_seconds_and_accepts_zero_to_three_hundred() -> None:
    assert Settings(_env_file=None).egress_wait_s == EGRESS_WAIT_DEFAULT_S == 20
    assert Settings(_env_file=None, egress_wait_s=0).egress_wait_s == 0
    assert Settings(_env_file=None, egress_wait_s=EGRESS_WAIT_MAX_S).egress_wait_s == 300


@pytest.mark.parametrize("bad", [-1, 301])
def test_the_wait_outside_its_range_is_refused(bad: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, egress_wait_s=bad)


def test_the_wait_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOOLFORGE_EGRESS_WAIT_S", "7")
    assert Settings(_env_file=None).egress_wait_s == 7


def test_the_runner_hands_the_setting_to_its_pool() -> None:
    assert MiniLockerRunner(settings=Settings(_env_file=None, egress_wait_s=7)).pool.wait_s == 7
    assert MiniLockerRunner().pool.wait_s == EGRESS_WAIT_DEFAULT_S


def test_the_setting_is_documented() -> None:
    for name in (".env.example", "docs/approvals.md", "docs/clients.md"):
        assert "TOOLFORGE_EGRESS_WAIT_S" in (ROOT / name).read_text(encoding="utf-8"), name


def test_nothing_in_the_event_payload_can_hold_a_value() -> None:
    def loader(names):  # type: ignore[no-untyped-def]
        return {n: {"host": "h", "token": "SECRET"} for n in names}

    pool = EgressPool(lambda hosts, broker=None: FakeManager(hosts), broker_loader=loader)
    lease = pool.lease([A], ["github"])
    assert lease.reconfigured is not None
    assert "SECRET" not in json.dumps(lease.reconfigured.payload())
