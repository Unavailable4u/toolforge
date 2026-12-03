"""EgressPool (P25): the proxy runs exactly the set of the runs using it, nothing carries over, a different set waits its turn.

A stub factory stands in for MiniLocker's proxy and a fake clock for time, so nothing here sleeps. A thread that must wait is held
in the pool's own wait (`WatchedPool._wait` tells the test when it is parked, with the lock held), so the order of events is exact.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest

from toolforge.errors import SandboxUnavailable
from toolforge.sandbox.minilocker_runner import EgressLease, EgressPool

A, B, C, D = "a.example.com", "b.example.com", "c.example.com", "d.example.com"
JOIN_S = 10  # a ceiling for a test that would otherwise hang; a passing test never waits for it


class StubManager:
    def __init__(self, hosts: list[str], broker: dict[str, Any] | None = None) -> None:
        self.hosts = hosts
        self.broker = broker
        self.stopped = 0

    def stop(self) -> None:
        self.stopped += 1


class Factory:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.managers: list[StubManager] = []
        self.fail_next = False

    def __call__(self, hosts: list[str], broker: dict[str, Any] | None = None) -> StubManager:
        self.calls.append(list(hosts))
        if self.fail_next:
            self.fail_next = False
            raise SandboxUnavailable("proxy would not start")
        self.managers.append(StubManager(list(hosts), broker))
        return self.managers[-1]


def loader(names: Any) -> dict[str, dict[str, Any]]:
    return {name: {"host": f"{name}.example.com", "token": "not-a-real-token"} for name in names}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class WatchedPool(EgressPool):
    """Lets a test know that a named thread is parked in `_wait` (the lock is held at that moment, so the thread is queued)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.parked: dict[str, threading.Event] = {}

    def _wait(self, timeout: float) -> None:
        event = self.parked.get(threading.current_thread().name)
        if event is not None:
            event.set()
        super()._wait(timeout)


class Waiter:
    """A thread that asks the pool for a set and records what it got, in the order it was served."""

    def __init__(
        self, pool: WatchedPool, served: list[str], hosts: list[str], name: str, services: Any = ()
    ) -> None:
        self.name = name
        self.outcome: Any = None
        self.parked = pool.parked[name] = threading.Event()

        def work() -> None:
            try:
                self.outcome = pool.lease(hosts, services)
                served.append(name)
            except BaseException as exc:  # noqa: BLE001 (the test records whatever was raised and asserts on it)
                self.outcome = exc

        self.thread = threading.Thread(target=work, name=name)

    def start_and_wait_until_parked(self) -> Waiter:
        self.thread.start()
        assert self.parked.wait(JOIN_S), f"{self.name} never parked"
        return self

    def finish(self) -> Any:
        self.thread.join(JOIN_S)
        assert not self.thread.is_alive(), f"{self.name} did not finish"
        return self.outcome


# -- the exact set -----------------------------------------------------------------------------------------------------------------


def test_first_acquire_starts_the_proxy_with_sorted_lowercase_hosts() -> None:
    factory = Factory()
    pool = EgressPool(factory)
    manager = pool.acquire(["B.example.com", "a.example.com"])
    assert factory.calls == [[A, B]] and manager.hosts == factory.calls[0]
    assert pool.users == 1 and pool.allowed == {A, B}


def test_an_identical_request_shares_the_running_proxy() -> None:
    factory = Factory()
    pool = EgressPool(factory)
    first = pool.lease([A, B])
    second = pool.lease(["B.example.com", A])
    assert second.manager is first.manager and second.reconfigured is None
    assert len(factory.calls) == 1 and pool.users == 2


def test_the_union_is_gone_when_idle_the_next_run_gets_exactly_its_own_hosts() -> None:
    factory = Factory()
    pool = EgressPool(factory)
    first = pool.acquire([A])
    pool.release()
    second = pool.acquire([C])
    assert factory.calls == [[A], [C]]
    assert second is not first and pool.users == 1 and pool.allowed == {C}  # A is not carried over


def test_the_allowlist_shrinks_when_idle() -> None:
    pool = EgressPool(Factory())
    pool.acquire([A, B])
    pool.release()
    pool.acquire([A])
    assert pool.allowed == {A}
    pool.release()
    pool.acquire([B, C, D])
    assert pool.allowed == {B, C, D}


def test_an_identical_request_reuses_an_idle_proxy_without_a_restart() -> None:
    factory = Factory()
    pool = EgressPool(factory)
    first = pool.lease([A])
    pool.release()
    again = pool.lease([A])
    assert again.manager is first.manager and again.reconfigured is None and len(factory.calls) == 1


def test_a_restart_reports_what_changed_by_name() -> None:
    pool = EgressPool(Factory(), broker_loader=loader)
    first = pool.lease([A], ["github"])
    assert first.reconfigured is not None
    assert first.reconfigured.payload() == {
        "hosts_before": [],
        "hosts_after": [A],
        "services_before": [],
        "services_after": ["github"],
    }
    pool.release()
    second = pool.lease([B, C], ["slack"])
    assert second.reconfigured is not None
    assert second.reconfigured.payload() == {
        "hosts_before": [A],
        "hosts_after": [B, C],
        "services_before": ["github"],
        "services_after": ["slack"],
    }
    assert "token" not in repr(second.reconfigured)  # names only


def test_acquire_is_the_manager_of_a_lease() -> None:
    pool = EgressPool(Factory())
    lease = pool.lease([A])
    assert isinstance(lease, EgressLease) and lease.manager is pool.acquire([A])


def test_brokered_services_are_exact_too() -> None:
    factory = Factory()
    pool = EgressPool(factory, broker_loader=loader)
    pool.acquire([], ["github"])
    pool.release()
    second = pool.acquire([], ["Slack"])
    assert pool.services == {"slack"} and sorted(second.broker) == ["slack"]  # github is not carried over
    pool.release()
    third = pool.acquire([], [])
    assert pool.services == frozenset() and third.broker is None


def test_the_same_hosts_with_other_services_is_a_different_set() -> None:
    factory = Factory()
    pool = EgressPool(factory, broker_loader=loader)
    pool.acquire([A], ["github"])
    pool.release()
    same = pool.acquire([A], ["github"])
    pool.release()
    other = pool.acquire([A], ["slack"])
    assert same is factory.managers[0] and other is not same and len(factory.calls) == 2
    assert pool.services == {"slack"} and pool.allowed == {A}


def test_a_request_for_a_subset_of_the_running_set_is_a_different_set() -> None:
    factory = Factory()
    pool = EgressPool(factory)  # wait_s 0: nobody waits
    pool.acquire([A, B])
    with pytest.raises(SandboxUnavailable, match="egress is busy"):
        pool.acquire([A])  # it would be handed B too, so it may not share
    assert pool.allowed == {A, B} and pool.users == 1


# -- no waiting (wait_s 0, the default of the pool itself) -----------------------------------------------------------------------


def test_with_no_wait_a_different_set_is_refused_at_once_and_nothing_changes() -> None:
    factory = Factory()
    pool = EgressPool(factory)
    pool.acquire([A])
    pool._wait = lambda timeout: pytest.fail("a pool told not to wait must not wait")  # type: ignore[method-assign]
    with pytest.raises(SandboxUnavailable, match="egress is busy") as caught:
        pool.acquire([A, C])
    assert "retry" in (caught.value.hint or "") and "waited" not in str(caught.value)
    assert len(factory.calls) == 1 and pool.users == 1 and pool.allowed == {A} and pool.waiting == 0


# -- failures --------------------------------------------------------------------------------------------------------------------


def test_a_failed_start_leaves_nothing_behind_and_counts_no_user() -> None:
    factory = Factory()
    pool = EgressPool(factory)
    pool.acquire([A])
    pool.release()
    factory.fail_next = True
    with pytest.raises(SandboxUnavailable, match="would not start"):
        pool.acquire([B])
    # Starting a proxy removes the previous one first, so the old manager is gone and must not be handed out again.
    assert pool.users == 0 and pool.allowed == frozenset() and pool.waiting == 0
    pool.acquire([A])
    assert factory.calls[-1] == [A]


def test_a_service_nobody_configured_leaves_the_running_proxy_alone() -> None:
    def refusing(names: Any) -> dict[str, dict[str, Any]]:
        raise SandboxUnavailable(f"no credential broker service is configured for: {', '.join(names)}")

    factory = Factory()
    pool = EgressPool(factory, broker_loader=refusing)
    running = pool.acquire([A])
    pool.release()
    with pytest.raises(SandboxUnavailable, match="no credential broker"):
        pool.acquire([B], ["github"])
    # The proxy that was running is still running and still known, so it can be reused and shut down.
    assert pool.users == 0 and pool.allowed == {A} and len(factory.calls) == 1
    assert pool.acquire([A]) is running
    pool.release()
    assert pool.shutdown() is True and running.stopped == 1


def test_release_never_goes_below_zero() -> None:
    pool = EgressPool(Factory())
    pool.release()
    pool.release()
    assert pool.users == 0
    pool.acquire([A])
    assert pool.users == 1


def test_shutdown_refuses_while_in_use_and_stops_the_proxy_when_idle() -> None:
    pool = EgressPool(Factory())
    manager = pool.acquire([A])
    assert pool.shutdown() is False and manager.stopped == 0 and pool.users == 1
    pool.release()
    assert pool.shutdown() is True and manager.stopped == 1 and pool.allowed == frozenset()
    assert pool.shutdown() is True and manager.stopped == 1  # nothing is running now


def test_shutdown_of_a_pool_that_never_started_is_fine() -> None:
    assert EgressPool(Factory()).shutdown() is True


# -- concurrency without waiting ---------------------------------------------------------------------------------------------------


def test_concurrent_acquires_of_one_set_start_exactly_one_proxy() -> None:
    factory = Factory()
    pool = EgressPool(factory)
    managers: list[StubManager] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(20)

    def work() -> None:
        try:
            barrier.wait()
            managers.append(pool.acquire([A]))
        except BaseException as exc:  # noqa: BLE001 (the test records whatever was raised and asserts on it)
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(factory.calls) == 1 and pool.users == 20
    assert len({id(m) for m in managers}) == 1


def test_concurrent_conflicting_requests_never_restart_a_proxy_under_a_user() -> None:
    factory = Factory()
    pool = EgressPool(factory)
    pool.acquire([A])
    results: list[str] = []

    def work(host: str) -> None:
        try:
            pool.acquire([host])
            results.append("ok")
        except SandboxUnavailable:
            results.append("busy")

    threads = [threading.Thread(target=work, args=(f"h{i}.example.com",)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["busy"] * 10 and len(factory.calls) == 1 and pool.users == 1


# -- waiting -----------------------------------------------------------------------------------------------------------------------


def test_a_different_set_waits_for_the_runs_to_finish_and_is_then_served() -> None:
    factory = Factory()
    pool = WatchedPool(factory, wait_s=20)
    pool.acquire([A])
    served: list[str] = []
    waiter = Waiter(pool, served, [B], "b").start_and_wait_until_parked()
    assert served == [] and pool.waiting == 1 and pool.allowed == {A}  # it did not change what A's run has
    pool.release()
    lease = waiter.finish()
    assert served == ["b"] and lease.reconfigured is not None and lease.reconfigured.hosts_before == (A,)
    assert factory.calls == [[A], [B]] and pool.allowed == {B} and pool.users == 1 and pool.waiting == 0


def test_waiters_with_different_sets_are_served_in_the_order_they_came() -> None:
    factory = Factory()
    pool = WatchedPool(factory, wait_s=20)
    pool.acquire([A])
    served: list[str] = []
    first = Waiter(pool, served, [B], "b").start_and_wait_until_parked()
    second = Waiter(pool, served, [C], "c").start_and_wait_until_parked()
    third = Waiter(pool, served, [D], "d").start_and_wait_until_parked()
    assert pool.waiting == 3
    pool.release()  # A's run ends: B is next, and only B
    first.finish()
    assert served == ["b"] and pool.allowed == {B} and pool.waiting == 2
    pool.release()
    second.finish()
    assert served == ["b", "c"] and pool.allowed == {C}
    pool.release()
    third.finish()
    assert served == ["b", "c", "d"] and pool.allowed == {D}
    assert factory.calls == [[A], [B], [C], [D]]  # one restart per set, none carried over


def test_waiters_with_the_same_set_are_served_together_by_one_restart() -> None:
    factory = Factory()
    pool = WatchedPool(factory, wait_s=20)
    pool.acquire([A])
    served: list[str] = []
    first = Waiter(pool, served, [B], "b1").start_and_wait_until_parked()
    second = Waiter(pool, served, [B], "b2").start_and_wait_until_parked()
    pool.release()
    first.finish()
    second.finish()
    assert sorted(served) == ["b1", "b2"] and factory.calls == [[A], [B]] and pool.users == 2


def test_waiters_are_told_apart_by_service_too() -> None:
    factory = Factory()
    pool = WatchedPool(factory, wait_s=20, broker_loader=loader)
    pool.acquire([A], ["github"])
    served: list[str] = []
    waiter = Waiter(pool, served, [A], "slack-user", ["slack"]).start_and_wait_until_parked()
    assert pool.services == {"github"} and served == []  # same hosts, but not the same set
    pool.release()
    lease = waiter.finish()
    assert pool.services == {"slack"} and sorted(lease.manager.broker) == ["slack"]


def test_two_waiters_with_different_sets_do_not_deadlock() -> None:
    """B and C both wait for A. B goes first; C must be served when B's run ends, not left waiting for A again."""
    factory = Factory()
    pool = WatchedPool(factory, wait_s=20)
    pool.acquire([A])
    served: list[str] = []
    b = Waiter(pool, served, [B], "b").start_and_wait_until_parked()
    c = Waiter(pool, served, [C], "c").start_and_wait_until_parked()
    pool.release()
    b.finish()
    assert c.thread.is_alive() and pool.waiting == 1  # C waits for B's run, which does not wait for anyone
    pool.release()
    c.finish()
    assert served == ["b", "c"] and pool.users == 1 and pool.waiting == 0


def test_a_caller_with_the_identical_set_joins_without_waiting_even_when_others_wait() -> None:
    pool = WatchedPool(Factory(), wait_s=20)
    first = pool.acquire([A])
    served: list[str] = []
    waiter = Waiter(pool, served, [B], "b").start_and_wait_until_parked()
    pool._wait = lambda timeout: pytest.fail("an identical set must not wait")  # type: ignore[method-assign]
    assert pool.acquire([A]) is first and pool.users == 2
    del pool._wait  # the waiter must be able to wait again
    pool.release()
    assert waiter.thread.is_alive()  # one run is still using the proxy with A
    pool.release()
    waiter.finish()
    assert served == ["b"]


def test_a_newcomer_does_not_jump_the_queue_when_the_proxy_goes_idle() -> None:
    pool = WatchedPool(Factory(), wait_s=20)
    pool.acquire([A])
    served: list[str] = []
    waiter = Waiter(pool, served, [B], "b").start_and_wait_until_parked()
    newcomer = (frozenset({C}), frozenset())
    with pool._lock:  # the moment after the last run ended and before the waiter has woken
        pool._users = 0
        assert pool._serve(newcomer, None) is None  # someone is ahead of it
        pool._cond.notify_all()  # what the last release does
    waiter.finish()  # the one that was ahead is served, with exactly its own set
    assert served == ["b"] and pool.allowed == {B}


# -- timeouts, on a fake clock ---------------------------------------------------------------------------------------------------


def clocked(wait_s: float) -> tuple[EgressPool, Clock, Factory]:
    clock, factory = Clock(), Factory()
    pool = EgressPool(factory, wait_s=wait_s, clock=clock)
    pool._wait = lambda timeout: setattr(clock, "now", clock.now + timeout)  # type: ignore[method-assign]
    return pool, clock, factory


def test_a_caller_that_waits_too_long_is_refused_and_told_how_long_it_waited() -> None:
    pool, clock, factory = clocked(20)
    pool.acquire([A, "secret-partner.example.com"])
    with pytest.raises(SandboxUnavailable, match=r"egress is busy: waited 20\.0 s") as caught:
        pool.acquire([B])
    text = f"{caught.value} {caught.value.hint}"
    assert A not in text and "secret-partner" not in text  # never the other run's hosts
    assert clock.now == 1020.0 and len(factory.calls) == 1 and pool.users == 1 and pool.waiting == 0
    assert "TOOLFORGE_EGRESS_WAIT_S" in (caught.value.hint or "")


def test_a_timeout_leaves_the_pool_usable() -> None:
    pool, _, factory = clocked(5)
    pool.acquire([A])
    with pytest.raises(SandboxUnavailable):
        pool.acquire([B])
    pool.release()
    assert pool.acquire([B]).hosts == [B] and factory.calls == [[A], [B]]


def test_a_waiter_that_gives_up_lets_the_next_one_go_first() -> None:
    clock, factory = Clock(), Factory()
    pool = WatchedPool(factory, wait_s=20, clock=clock)
    pool.acquire([A])
    served: list[str] = []
    gives_up = Waiter(pool, served, [B], "b").start_and_wait_until_parked()
    clock.now += 15
    stays = Waiter(
        pool, served, [C], "c"
    ).start_and_wait_until_parked()  # arrives later, so its deadline is later
    clock.now += 6  # B has waited 21 s, C only 6 s
    with pool._cond:
        pool._cond.notify_all()
    outcome = gives_up.finish()
    assert isinstance(outcome, SandboxUnavailable) and "waited" in str(outcome) and pool.waiting == 1
    pool.release()
    stays.finish()
    assert served == ["c"] and pool.allowed == {C}


def test_a_failed_start_for_the_first_in_line_does_not_strand_the_next() -> None:
    factory = Factory()
    pool = WatchedPool(factory, wait_s=20)
    pool.acquire([A])
    served: list[str] = []
    first = Waiter(pool, served, [B], "b").start_and_wait_until_parked()
    second = Waiter(pool, served, [C], "c").start_and_wait_until_parked()
    factory.fail_next = True
    pool.release()
    assert isinstance(first.finish(), SandboxUnavailable)  # B's proxy would not start
    second.finish()
    assert served == ["c"] and pool.allowed == {C} and pool.users == 1 and pool.waiting == 0


def test_the_pool_does_not_hold_its_lock_while_a_caller_waits() -> None:
    pool = WatchedPool(Factory(), wait_s=20)
    pool.acquire([A])
    served: list[str] = []
    waiter = Waiter(pool, served, [B], "b").start_and_wait_until_parked()
    # These all take the pool's lock; they would block forever behind a waiter that held it.
    assert pool.users == 1 and pool.allowed == {A} and pool.waiting == 1 and pool.services == frozenset()
    assert pool.shutdown() is False
    pool.release()
    waiter.finish()
