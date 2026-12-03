"""P27: where a call's time goes. Each phase is timed with the runner's injected clock, the finished event and the call row agree, and
`duration_ms` still means the harness run alone.

The sandbox is scripted: each step moves the rig's clock by a stated amount, so every number below is exact, not a measurement.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from dashboard_helpers import make_settings, submit
from test_tool_runner import Rig, envelope_bytes, out

from toolforge import phases
from toolforge.errors import SandboxError, SandboxUnavailable
from toolforge.registry import Registry
from toolforge.sandbox import RunOutput
from toolforge.services import runner as runner_module


@pytest.fixture
def rig(tmp_path: Path, make_payload: Any, monkeypatch: pytest.MonkeyPatch) -> Rig:
    monkeypatch.setattr(
        runner_module, "ARG_CHECK_ISOLATED", False
    )  # in-process schema check, as in test_tool_runner
    r = Rig(tmp_path, make_payload)
    r.register()
    r.succeeds()
    return r


def slow(
    rig: Rig,
    *,
    open_s: float = 0.0,
    restore_s: float = 0.0,
    harness_s: float = 0.0,
    close_s: float = 0.0,
    seam: dict[str, Any] | None = None,
    open_fails: bool = False,
    thaw_fails: bool = False,
) -> None:
    """Make every step of a call take a stated time on the rig's clock, and let the handle say what it timed itself (`seam`)."""
    fake = rig.fake
    original_open = fake.open

    def open_(spec):  # type: ignore[no-untyped-def]
        rig.now += open_s
        if open_fails:
            raise SandboxUnavailable("no docker here")
        handle = original_open(spec)
        handle.phase_ms = dict(seam or {})
        original_thaw, original_close = handle.thaw, handle.close

        def thaw(blob: bytes) -> None:
            rig.now += restore_s
            if thaw_fails:
                raise SandboxError("could not restore")
            original_thaw(blob)

        def close():  # type: ignore[no-untyped-def]
            rig.now += close_s
            return original_close()

        handle.thaw, handle.close = thaw, close  # type: ignore[method-assign]
        return handle

    fake.open = open_  # type: ignore[method-assign]

    def run(nonce: str) -> RunOutput:
        rig.now += harness_s
        return out(envelope_bytes(nonce, result={"words": 2}))

    rig.answers(run)


def finished(rig: Rig) -> dict[str, Any]:
    return [e for e in rig.events if e["type"] == "forge.call.finished"][-1]["payload"]


FULL_SEAM = {"seed": 200, "audit": 150, "destroy": 350}


# --- Each phase is timed -------------------------------------------------------------------------------------------------------------


def test_every_phase_is_timed_and_they_add_up_to_the_total(rig: Rig) -> None:
    # open takes 0.5 s of which the sandbox says 0.2 s was planting decoys; the close takes 0.5 s: 0.15 audit, 0.35 destroy
    slow(rig, open_s=0.5, restore_s=0.4, harness_s=1.25, close_s=0.5, seam=FULL_SEAM)
    result = rig.run()
    fields = finished(rig)
    assert fields["phase_ms"] == {
        "open": 300,
        "seed": 200,
        "restore": 400,
        "harness": 1250,
        "audit": 150,
        "destroy": 350,
    }
    assert fields["total_ms"] == 2650
    assert sum(fields["phase_ms"].values()) == fields["total_ms"]
    assert list(fields["phase_ms"]) == [
        p for p in phases.PHASES if p in fields["phase_ms"]
    ]  # chronological order
    assert result.duration_ms == fields["phase_ms"]["harness"] == fields["duration_ms"] == 1250


def test_duration_ms_is_still_the_harness_run_alone(rig: Rig) -> None:
    slow(rig, open_s=3.0, restore_s=2.0, harness_s=0.5, close_s=4.0, seam=FULL_SEAM)
    result = rig.run()
    assert result.duration_ms == 500
    assert rig.registry.calls[0][2] == 500
    assert finished(rig)["total_ms"] > 9000  # the part `duration_ms` leaves out is now said, beside it


def test_the_phases_add_up_to_the_total_within_the_clocks_step(rig: Rig) -> None:
    # awkward lengths: each outer stretch is rounded to whole milliseconds on its own, so the sum may differ from the total by rounding
    slow(
        rig,
        open_s=0.1234,
        restore_s=0.0567,
        harness_s=0.0891,
        close_s=0.0432,
        seam={"destroy": 20, "audit": 23},
    )
    rig.run()
    fields = finished(rig)
    assert abs(sum(fields["phase_ms"].values()) - fields["total_ms"]) <= 3


def test_the_finished_event_and_the_row_agree(rig: Rig) -> None:
    slow(rig, open_s=0.5, restore_s=0.4, harness_s=1.25, close_s=0.5, seam=FULL_SEAM)
    rig.run()
    fields = finished(rig)
    assert rig.registry.timings == [(fields["phase_ms"], fields["total_ms"])]


# --- What did not happen is absent, not zero ------------------------------------------------------------------------------------------


def test_a_sandbox_that_cannot_split_its_open_and_close_gives_only_what_the_runner_saw(rig: Rig) -> None:
    slow(rig, open_s=0.5, restore_s=0.4, harness_s=1.0, close_s=0.5, seam={})
    rig.run()
    fields = finished(rig)
    assert fields["phase_ms"] == {
        "open": 500,
        "restore": 400,
        "harness": 1000,
    }  # no seed, no audit, no destroy: not zero
    assert fields["total_ms"] == 2400  # the unsplit close is still in the total


def test_a_sandbox_without_decoys_has_no_seed_phase(rig: Rig) -> None:
    slow(rig, open_s=0.1, harness_s=0.1, close_s=0.1, seam={"audit": 40, "destroy": 60})
    rig.run()
    assert "seed" not in finished(rig)["phase_ms"]


def test_a_failed_open_still_records_what_ran(rig: Rig) -> None:
    slow(rig, open_s=0.75, open_fails=True)
    with pytest.raises(SandboxUnavailable):
        rig.run()
    fields = finished(rig)
    assert fields["error_type"] == "SandboxUnavailable"
    assert fields["phase_ms"] == {"open": 750} and fields["total_ms"] == 750
    assert rig.registry.calls == [] and rig.registry.timings == []  # nothing ran, so no row, as before


def test_a_failed_restore_records_the_restore_and_no_harness(rig: Rig) -> None:
    slow(rig, open_s=0.2, restore_s=0.3, close_s=0.5, seam={"audit": 100, "destroy": 400}, thaw_fails=True)
    with pytest.raises(SandboxError):
        rig.run()
    fields = finished(rig)
    assert fields["phase_ms"] == {"open": 200, "restore": 300, "audit": 100, "destroy": 400}
    assert "harness" not in fields["phase_ms"] and fields["total_ms"] == 1000


def test_a_call_that_is_refused_before_a_sandbox_opens_has_no_timings(rig: Rig) -> None:
    result = rig.run(args={"text": 5})  # not what the tool's schema allows
    assert result.ok is False
    assert rig.events == [] and rig.registry.timings == []


# --- A garbled or hostile report from the sandbox -------------------------------------------------------------------------------------


def test_a_seam_that_claims_more_than_the_runner_saw_is_cut_to_what_it_saw(rig: Rig) -> None:
    slow(rig, open_s=0.1, harness_s=0.1, close_s=0.1, seam={"seed": 5000, "audit": 5000, "destroy": 5000})
    rig.run()
    fields = finished(rig)
    assert fields["phase_ms"]["seed"] == 100 and fields["phase_ms"]["open"] == 0
    assert fields["phase_ms"]["destroy"] == 100 and fields["phase_ms"]["audit"] == 0
    assert sum(fields["phase_ms"].values()) <= fields["total_ms"]


@pytest.mark.parametrize("bad", [-5, True, "12", 1.5, None, 10**12, [1]])
def test_a_garbled_seam_value_makes_the_phase_go_missing_and_nothing_else(rig: Rig, bad: Any) -> None:
    slow(rig, open_s=0.1, harness_s=0.1, close_s=0.1, seam={"seed": bad, "audit": bad, "destroy": bad})
    rig.run()
    assert set(finished(rig)["phase_ms"]) == {"open", "restore", "harness"}


def test_a_name_the_seam_invents_is_not_a_phase(rig: Rig) -> None:
    slow(rig, open_s=0.1, harness_s=0.1, close_s=0.1, seam={"password": 5, "open": 99, "harness": 99})
    rig.run()
    assert set(finished(rig)["phase_ms"]) <= set(phases.PHASES)
    assert finished(rig)["phase_ms"]["harness"] == 100  # the runner's own reading, not the seam's claim


def test_a_clock_that_goes_backwards_gives_zero_never_a_negative(rig: Rig) -> None:
    def rewind(nonce: str) -> RunOutput:
        rig.now -= 5
        return out(envelope_bytes(nonce))

    rig.answers(rewind)
    rig.run()
    fields = finished(rig)
    assert all(v >= 0 for v in fields["phase_ms"].values()) and fields["total_ms"] >= 0


def test_a_phase_event_carries_only_names_and_whole_numbers(rig: Rig) -> None:
    slow(rig, open_s=0.5, restore_s=0.4, harness_s=1.25, close_s=0.5, seam=FULL_SEAM)
    rig.run()
    fields = finished(rig)
    json.dumps(fields)  # it is a plain JSON value
    assert set(fields["phase_ms"]) <= set(phases.PHASES)
    assert all(isinstance(v, int) and not isinstance(v, bool) for v in fields["phase_ms"].values())
    assert isinstance(fields["total_ms"], int)


# --- The shared definition --------------------------------------------------------------------------------------------------------------


def test_the_phase_list_is_chronological_and_the_seam_ones_are_a_subset() -> None:
    assert phases.PHASES == ("open", "seed", "restore", "harness", "audit", "destroy")
    assert set(phases.SEAM_PHASES) <= set(phases.PHASES)


@pytest.mark.parametrize(
    "bad",
    [
        {"nap": 1},
        {"open": -1},
        {"open": True},
        {"open": 1.5},
        {"open": "1"},
        [("open", 1)],
        None,
        {"open": 10**12},
    ],
)
def test_a_bad_record_is_refused(bad: Any) -> None:
    with pytest.raises(ValueError):
        phases.check_phase_ms(bad)


def test_a_good_record_comes_back_in_chronological_order() -> None:
    assert list(phases.check_phase_ms({"destroy": 1, "open": 2, "harness": 3})) == [
        "open",
        "harness",
        "destroy",
    ]


# --- The call row (the real registry) --------------------------------------------------------------------------------------------------


def make_version(registry: Registry, tmp_path: Path) -> int:
    submit(make_settings(tmp_path), registry)
    return registry.find_version("my_tool", "0.1.0").id


def test_a_row_keeps_what_it_was_given_and_an_old_call_reads_as_not_measured(tmp_path: Path) -> None:
    with Registry(tmp_path / "home") as registry:
        vid = make_version(registry, tmp_path)
        registry.record_call(vid, True, 800)  # a session step, a browser plan, or a call from before P27
        registry.record_call(
            vid, True, 800, phase_ms={"destroy": 5, "open": 10, "harness": 800}, total_ms=900
        )
        newest, oldest = registry.recent_calls(vid)
        assert newest.phase_ms == {"open": 10, "harness": 800, "destroy": 5} and newest.total_ms == 900
        assert (
            oldest.phase_ms is None and oldest.total_ms is None
        )  # not measured, never an empty dictionary or a zero
        assert registry.get_call(vid, newest.id) == newest and registry.get_call(vid, 9999) is None


@pytest.mark.parametrize(
    "phase_ms, total_ms", [({"nap": 1}, 5), ({"open": -1}, 5), ({"open": 1}, -5), ({"open": 1}, True)]
)
def test_the_registry_refuses_a_bad_timing(tmp_path: Path, phase_ms: Any, total_ms: Any) -> None:
    from toolforge.errors import RegistryError

    with Registry(tmp_path / "home") as registry:
        vid = make_version(registry, tmp_path)
        with pytest.raises(RegistryError):
            registry.record_call(vid, True, 1, phase_ms=phase_ms, total_ms=total_ms)
        assert registry.recent_calls(vid) == []


def test_a_row_whose_stored_timing_is_damaged_reads_as_not_measured(tmp_path: Path) -> None:
    with Registry(tmp_path / "home") as registry:
        vid = make_version(registry, tmp_path)
        registry.record_call(vid, True, 1, phase_ms={"open": 1}, total_ms=1)
        with registry.db.transaction() as conn:
            conn.execute("UPDATE calls SET phase_ms_json = '{\"nap\": 3}'")
        (row,) = registry.recent_calls(vid)
        assert row.phase_ms is None and row.total_ms is None and row.duration_ms == 1


def test_a_database_from_before_the_migration_gains_the_columns_and_keeps_its_calls(tmp_path: Path) -> None:
    import sqlite3

    from toolforge.registry import db as db_module

    home = tmp_path / "home"
    with Registry(home) as registry:
        vid = make_version(registry, tmp_path)
        path = registry.db.path if hasattr(registry.db, "path") else home / "registry.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE calls DROP COLUMN total_ms")
    conn.execute("ALTER TABLE calls DROP COLUMN phase_ms_json")
    conn.execute(
        "INSERT INTO calls (version_id, ok, duration_ms, error_class, session_id, ts) VALUES (?, 1, 7, NULL, NULL, 't')",
        (vid,),
    )
    conn.execute("DELETE FROM schema_version WHERE version = ?", (db_module.MIGRATIONS[-1].version,))
    conn.commit()
    conn.close()
    with Registry(home) as registry:
        assert registry.db.schema_version() == db_module.MIGRATIONS[-1].version
        (row,) = registry.recent_calls(vid)
        assert row.duration_ms == 7 and row.phase_ms is None and row.total_ms is None


# --- End to end: a real registry and a real runner ---------------------------------------------------------------------------------------


def test_the_stored_row_and_the_ledger_event_hold_the_same_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from chain_helpers import ChainRig

    rig = ChainRig(tmp_path, monkeypatch)
    try:
        record = rig.add_tool("producer")
        rig.answers["producer"] = {"rows": [1]}
        result = rig.runner.run("producer", {"text": "hi"})
        assert result.ok is True
        (row,) = rig.registry.recent_calls(record.id)
        (event,) = rig.events("forge.call.finished")
        assert row.phase_ms == event["phase_ms"] and row.total_ms == event["total_ms"]
        assert set(row.phase_ms) <= set(phases.PHASES) and {"open", "restore", "harness"} <= set(row.phase_ms)
        assert row.phase_ms["harness"] == row.duration_ms == event["duration_ms"]
        assert (
            "seed" not in row.phase_ms and "audit" not in row.phase_ms
        )  # the scripted sandbox timed nothing itself
    finally:
        rig.close()
