"""P33: the dashboard's pictures. The gate logic is fed scripted and real event summaries, the Blast Radius picture is fed reports built by
`report/blast_radius.py` from hash-chained ledgers, and the interval plot is checked against its documented position formula."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from dashboard_helpers import make_settings
from test_blast_radius import LABEL, SECRETS, STATS, sandbox_events, verification_ledger, write_ledger
from verify_helpers import scripted_gates, valid_package
from viz_helpers import tags, viz, walk, words

from toolforge import cli_run as _cli_run
from toolforge.config import Settings
from toolforge.dashboard import views
from toolforge.dashboard.events import EventFeed, run_of, summarize_event
from toolforge.registry import Registry
from toolforge.report import blast_radius as br
from toolforge.services.forge import Forge
from toolforge.verify.pipeline import GATE_INFO

NAMES = {g.id: g.name for g in GATE_INFO}
HOSTILE = '<img src=x onerror="alert(1)">'


# --- The run id on the stream -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "run"),
    [
        ("verify-0a1b2c3d4e5f.jsonl", "0a1b2c3d4e5f"),
        ("operator.jsonl", None),
        ("call-1.jsonl", None),
        ("verify-.jsonl", None),
        ("verify-<b>.jsonl", None),
        ("verify-" + "a" * 65 + ".jsonl", None),
    ],
)
def test_the_run_id_comes_only_from_a_verification_ledgers_name(name: str, run: str | None) -> None:
    assert run_of(name) == run


def test_a_payload_cannot_choose_its_run() -> None:
    event = {"type": "forge.gate.started", "payload": {"gate": "G1", "run": "forged", "run_id": "forged"}}
    assert "run" not in summarize_event(event, "t@1")["fields"]
    assert summarize_event(event, "t@1", "abc")["fields"]["run"] == "abc"


# --- Gate states --------------------------------------------------------------------------------------------------------------


def ev(type: str, run: str | None = "r1", label: str = "t@1", **fields: Any) -> dict[str, Any]:
    if run is not None:
        fields["run"] = run
    return {"kind": "ledger", "type": type, "label": label, "fields": fields}


def gate(gate_id: str, result: str | None = "passed", ms: int = 5, **kw: Any) -> list[dict[str, Any]]:
    started = ev("forge.gate.started", gate=gate_id, **kw)
    return (
        [started]
        if result is None
        else [started, ev(f"forge.gate.{result}", gate=gate_id, duration_ms=ms, **kw)]
    )


def states(events: list[dict[str, Any]]) -> list[str]:
    return [c["state"] for c in viz(("gateStates", [events]))[0]]


SIX = [f"G{n}" for n in range(1, 7)]


def clean_run() -> list[dict[str, Any]]:
    events = [ev("forge.submitted")]
    for index, gate_id in enumerate(SIX):
        events += gate(gate_id, ms=10 + index)
    return [*events, ev("forge.verified", to="verified")]


def test_the_gate_list_in_the_script_is_gate_info() -> None:
    assert viz(("constant", ["GATE_IDS"]))[0] == [g.id for g in GATE_INFO]


def test_a_clean_run_passes_six_gates_and_leaves_approval_pending() -> None:
    cells = viz(("gateStates", [clean_run()]))[0]
    assert [c["state"] for c in cells] == ["passed"] * 6 + ["pending"]
    assert [c["duration_ms"] for c in cells] == [10, 11, 12, 13, 14, 15, None]
    assert viz(("runOutcome", [clean_run()]))[0] == "verified"


def test_a_run_in_progress_shows_the_running_gate() -> None:
    events = [ev("forge.submitted"), *gate("G1"), *gate("G2", None)]
    assert states(events) == ["passed", "running"] + ["pending"] * 5
    assert viz(("runOutcome", [events]))[0] == "in progress"


def test_a_failed_gate_leaves_the_rest_pending_and_not_run() -> None:
    events = [ev("forge.submitted"), *gate("G1"), *gate("G2"), *gate("G3", "failed"), ev("forge.rejected")]
    cells = viz(("gateStates", [events]))[0]
    assert [c["state"] for c in cells] == ["passed", "passed", "failed"] + ["pending"] * 4
    assert [c["note"] for c in cells[3:6]] == ["not run"] * 3
    assert viz(("runOutcome", [events]))[0] == "rejected"


def test_a_skipped_g5_is_drawn_dashed_and_the_version_stays_verified_basic() -> None:
    events = [ev("forge.submitted")]
    for gate_id in SIX:
        events += [ev("forge.gate.skipped", gate="G5", duration_ms=0)] if gate_id == "G5" else gate(gate_id)
    events.append(ev("forge.verified", to="verified_basic"))
    cells, outcome = viz(("gateStates", [events]), ("runOutcome", [events]))
    assert cells[4]["state"] == "skipped" and outcome == "verified_basic"
    strip = viz(("gateStrip", [cells, NAMES, "t"]))[0]
    cell = next(n for n in walk(strip) if n["attrs"].get("data-gate") == "G5")
    assert "v-skipped" in cell["cls"] and "skipped" in words(cell)
    css = (Path(br.__file__).parents[1] / "dashboard" / "static" / "style.css").read_text(encoding="utf-8")
    assert re.search(r"\.v-skipped \.v-box[^{]*\{[^}]*stroke-dasharray", css)


def test_an_aborted_run_marks_the_gate_it_stopped_on_and_is_never_drawn_as_passed() -> None:
    events = [
        ev("forge.submitted"),
        *gate("G1"),
        *gate("G2", None),
        ev("forge.verification.aborted", gate="G2"),
    ]
    cells = viz(("gateStates", [events]))[0]
    assert [c["state"] for c in cells] == ["passed", "unknown"] + ["pending"] * 5
    assert cells[1]["note"] == "run aborted"
    assert viz(("runOutcome", [events]))[0] == "aborted"


def test_gates_the_feed_did_not_show_are_unknown_not_passed() -> None:
    assert states(gate("G4", None)) == ["unknown"] * 3 + ["running"] + ["pending"] * 3
    assert states([ev("forge.verified", to="verified")]) == ["unknown"] * 6 + ["pending"]


def test_late_and_repeated_events_change_nothing_they_should_not() -> None:
    events = clean_run()
    again = [*events, ev("forge.gate.started", gate="G2"), ev("forge.gate.passed", gate="G1", duration_ms=10)]
    assert states(again) == states(events)
    assert states(list(reversed(events))) == states(events)
    failed = [*gate("G1", "failed"), ev("forge.gate.passed", gate="G1"), ev("forge.gate.started", gate="G1")]
    assert states(failed)[0] == "failed"


def test_a_gate_outside_g1_to_g7_is_ignored() -> None:
    events = [*gate("G1"), *gate("G8"), *gate("G0", "failed"), ev("forge.gate.passed", gate=HOSTILE)]
    assert states(events) == ["passed"] + ["pending"] * 6


def test_two_interleaved_runs_stay_apart() -> None:
    one = [ev("forge.submitted", run="a", label="x@1"), *gate("G1", run="a", label="x@1")]
    two = [ev("forge.submitted", run="b", label="y@1"), *gate("G1", "failed", run="b", label="y@1")]
    mixed = [one[0], two[0], one[1], two[1], one[2], two[2]]
    runs = viz(("groupRuns", [mixed]))[0]
    assert [(r["label"], r["run"]) for r in runs] == [("y@1", "b"), ("x@1", "a")]
    assert states(runs[0]["events"])[0] == "failed" and states(runs[1]["events"])[0] == "passed"


def test_the_approval_moves_g7_by_its_request_id() -> None:
    events = [
        *clean_run(),
        ev("forge.approval.requested", approval_id=7),
    ]
    waiting = viz(("groupRuns", [events]))[0][0]["events"]
    cells = viz(("gateStates", [waiting]))[0]
    assert cells[6]["state"] == "pending" and cells[6]["note"] == "waiting"
    other = ev("forge.approval.granted", run=None, approval_id=8)
    mine = ev("forge.approval.granted", run=None, approval_id=7)
    elsewhere = ev("forge.approval.denied", run=None, label="z@1", approval_id=7)
    run = viz(("groupRuns", [[*events, other, elsewhere, mine]]))[0]
    assert len(run) == 1 and states(run[0]["events"])[6] == "passed"


def test_events_that_belong_to_no_run_start_none() -> None:
    events = [
        ev("forge.promoted", run=None),
        ev("forge.approval.requested", approval_id=1),
        ev("sandbox.created"),
    ]
    assert viz(("groupRuns", [events]))[0] == []


def test_a_real_pipeline_run_draws_from_the_real_stream(tmp_path: Path, minilocker: None) -> None:
    """The event types and fields are the ones the pipeline writes, read back through the dashboard's own feed."""
    settings = make_settings(tmp_path)
    with Registry(settings.home) as registry:
        feed = EventFeed(settings, registry)
        cursor = feed.cursor()
        forge = Forge(settings, registry, None, gates=scripted_gates(), ledger_factory=_cli_run.make_ledger)
        report = forge.submit_package(valid_package(), "agent")
        runs = viz(("groupRuns", [feed.poll(cursor)]))[0]
        assert [(r["label"], r["run"]) for r in runs] == [("my_tool@0.1.0", report.run_id)]
        cells, outcome = viz(("gateStates", [runs[0]["events"]]), ("runOutcome", [runs[0]["events"]]))
        assert [c["state"] for c in cells] == ["passed"] * 4 + ["skipped"] * 2 + ["pending"]
        assert all(isinstance(c["duration_ms"], int) for c in cells[:4]) and outcome == "verified_basic"
        detail = views.version_detail(registry, registry.find_version("my_tool", "0.1.0"))
        stored = viz(("gateStatesFromRows", [detail["gates"], detail["approval"], detail["needs_approval"]]))[
            0
        ]
        assert [c["state"] for c in stored[:6]] == [c["state"] for c in cells[:6]], (
            "the same picture without a feed"
        )
        assert (stored[6]["state"], stored[6]["note"]) == ("skipped", "not needed")


@pytest.mark.parametrize(
    ("approval", "needs", "state", "note"),
    [
        ({"status": "pending"}, True, "pending", "waiting"),
        ({"status": "approved"}, True, "passed", ""),
        ({"status": "denied"}, True, "failed", ""),
        (None, True, "pending", ""),
        (None, False, "skipped", "not needed"),
    ],
)
def test_g7_from_the_stored_approval(approval: Any, needs: bool, state: str, note: str) -> None:
    cell = viz(("gateStatesFromRows", [[], approval, needs]))[0][6]
    assert (cell["state"], cell["note"]) == (state, note)


def test_stored_rows_after_a_failure_are_not_drawn() -> None:
    rows = [
        {"id": "G1", "status": "passed"},
        {"id": "G2", "status": "failed"},
        {"id": "G3", "status": "passed"},  # a row left over from an earlier, aborted run
    ]
    cells = viz(("gateStatesFromRows", [rows, None, True]))[0]
    assert [c["state"] for c in cells[:3]] == ["passed", "failed", "pending"] and cells[2][
        "note"
    ] == "not run"


def test_the_strip_says_every_state_in_words_and_in_its_description() -> None:
    cells = viz(("gateStates", [[*gate("G1"), *gate("G2", None)]]))[0]
    strip = viz(("gateStrip", [cells, NAMES, "Run of t@1"]))[0]
    (svg,) = tags(strip, "svg")
    assert svg["attrs"]["role"] == "img" and len(svg["attrs"]["aria-labelledby"].split()) == 2
    (title,), (desc,) = tags(strip, "title"), tags(strip, "desc")
    assert title["text"] == "Run of t@1"
    for cell in cells:
        assert f"{cell['gate']} {NAMES[cell['gate']]}: {cell['state']}" in desc["text"]
    drawn = [n for n in walk(strip) if "data-gate" in n["attrs"]]
    assert [n["attrs"]["data-gate"] for n in drawn] == list(NAMES)
    assert "5 ms" in words(drawn[0]) and "running" in words(drawn[1])


def test_two_pictures_never_share_an_id() -> None:
    cells = viz(("gateStates", [[]]))[0]
    first, second = viz(("gateStrip", [cells, NAMES, "a"]), ("gateStrip", [cells, NAMES, "b"]))
    ids = [n["attrs"]["id"] for s in (first, second) for n in walk(s) if "id" in n["attrs"]]
    assert len(ids) == len(set(ids)) == 6


# --- The Blast Radius picture -------------------------------------------------------------------------------------------------


def built(tmp_path: Path, **kw: Any) -> dict[str, Any]:
    """The JSON the report route returns, from a report generated off real ledger files."""
    settings = Settings(home=tmp_path)
    verification_ledger(settings, sandbox_events(**kw))
    br.generate(settings, *LABEL.split("@"))
    return served(settings)


def served(settings: Settings) -> dict[str, Any]:
    document, _ = br.load_stored(settings, LABEL)
    assert document is not None
    return {"stored": True, "summary": br.summarize(document), "document": document}


def rows(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["name"] or r["label"]: r for r in viz(("blastModel", [report]))[0]["rows"]}


def test_a_clean_report_has_one_row_per_dimension_and_egress_is_not_applicable(
    tmp_path: Path, minilocker: None
) -> None:
    got = rows(built(tmp_path))
    assert list(got) == list(br.DIMENSIONS), "one row per dimension of the report, in its order"
    assert got["network"]["state"] == "not_applicable"
    assert {got[n]["state"] for n in ("filesystem", "secrets", "compute", "persistence")} == {"clean"}


def test_a_touched_decoy_is_found_counted_and_emphasised(tmp_path: Path, minilocker: None) -> None:
    report = built(tmp_path, touched=("c1",))
    secrets = rows(report)["secrets"]
    assert (secrets["state"], secrets["count"], secrets["decoy"]) == ("found", 1, True)
    picture = viz(("blastRadius", [report]))[0]
    row = next(n for n in walk(picture) if n["attrs"].get("data-dimension") == "secrets")
    assert "v-decoy" in row["cls"] and "DECOY TOUCHED" in words(row) and "found: 1" in words(row)
    assert "violation seen" in words(picture) and "a decoy was touched" in tags(picture, "desc")[0]["text"]


def test_what_a_real_call_did_is_not_smoothed_over_by_a_clean_containment_run(
    tmp_path: Path, minilocker: None
) -> None:
    settings = Settings(home=tmp_path)
    verification_ledger(settings, sandbox_events())
    stats = {**STATS, "oom_killed": True}
    secrets = {**SECRETS, "found": ["K"], "found_where": {"K": ["env"]}}
    call = sandbox_events(name="c", touched=("c2",), stats=stats, secrets=secrets)
    write_ledger(Path(tmp_path) / "ledgers" / LABEL / "call-1.jsonl", call)
    br.generate(settings, *LABEL.split("@"))
    got = rows(served(settings))
    assert got["secrets"]["state"] == "found" and got["secrets"]["decoy"] is True
    assert got["compute"]["state"] == "found", (
        "an out-of-memory kill of a real call is only in the violations"
    )


def test_every_violation_sentence_of_the_report_has_a_row(tmp_path: Path, minilocker: None) -> None:
    """The picture reads the report's own sentences; if their wording changes this fails and `VIOLATIONS` in viz.js must follow."""
    dims = {
        "secrets": {"decoys_read": ["c1"], "real_secrets_found": {"K": ["env"]}},
        "filesystem": {"rootfs_changes": 2, "host_binds": ["/h"]},
        "compute": {"oom_killed": True},
        "network": {"status": "measured", "attempts": 1},
    }
    declared = {**dims, "network": {"status": "measured", "attempts": 1, "undeclared_hosts": ["x.test"]}}
    lines = br._violations(dims, "call ledger a") + br._violations(declared, "call ledger b")
    document = {
        "dimensions": {name: {} for name in br.DIMENSIONS},
        "ledger_verified": True,
        "verdict": {"status": "violation_seen", "violations": lines},
    }
    got = rows({"stored": True, "document": document})
    assert "Other" not in got
    assert [n for n in br.DIMENSIONS if got[n]["state"] == "found"] == [
        "network",
        "filesystem",
        "secrets",
        "compute",
    ]


def test_a_missing_measurement_is_hatched_and_never_clean(tmp_path: Path, minilocker: None) -> None:
    report = built(tmp_path, audit=False)
    got = rows(report)
    assert got["filesystem"]["state"] == got["compute"]["state"] == "not_measured"
    assert got["filesystem"]["count"] is None
    picture = viz(("blastRadius", [report]))[0]
    row = next(n for n in walk(picture) if n["attrs"].get("data-dimension") == "filesystem")
    assert tags(row, "rect")[0]["attrs"]["fill"].startswith("url(#") and "not measured" in words(row)


def test_a_broken_ledger_hatches_the_whole_picture_and_says_so(tmp_path: Path, minilocker: None) -> None:
    settings = Settings(home=tmp_path)
    path = verification_ledger(settings, sandbox_events(touched=("c1",)))
    path.write_text(path.read_text(encoding="utf-8").replace('"sb1"', '"sb2"', 1), encoding="utf-8")
    br.generate(settings, *LABEL.split("@"))
    report = served(settings)
    model = viz(("blastModel", [report]))[0]
    assert model["verified"] is False
    assert {r["state"] for r in model["rows"]} <= {"not_measured", "found"}, "nothing may read as clean"
    picture = viz(("blastRadius", [report]))[0]
    overlay = next(n for n in walk(picture) if n["cls"] == "v-broken")
    assert overlay["attrs"]["fill"].startswith("url(#")
    assert "ledger not verified" in words(picture) and "ledger verified: no" in words(picture)


def test_an_unknown_dimension_is_a_generic_row_and_markup_stays_text() -> None:
    document = {
        "dimensions": {
            HOSTILE: {"status": "measured"},
            "__proto__x": {},
            "constructor": {"violations": [1, 2]},
        },
        "ledger_verified": True,
        "verdict": {"status": "violation_seen", "summary": HOSTILE, "violations": [HOSTILE]},
    }
    report = {"stored": True, "document": document}
    got = rows(report)
    assert got[HOSTILE]["state"] == "not_measured", "an area the picture cannot read is never clean"
    assert got["constructor"]["state"] == "found" and got["constructor"]["count"] == 2
    picture = viz(("blastRadius", [report]))[0]
    assert {n["tag"] for n in walk(picture)} <= {
        "div",
        "svg",
        "title",
        "desc",
        "defs",
        "pattern",
        "line",
        "rect",
        "text",
        "path",
        "g",
        "p",
    }
    assert HOSTILE in words(picture)


def test_no_stored_report_draws_nothing() -> None:
    missing = {"stored": False, "summary": br.missing_summary(), "document": None}
    assert viz(("blastModel", [missing]), ("blastRadius", [missing])) == [None, None]


def test_hostile_labels_and_names_are_only_ever_text() -> None:
    cells = viz(("gateStates", [[]]))[0]
    strip, plot = viz(
        ("gateStrip", [cells, {"G1": HOSTILE}, HOSTILE]),
        ("intervalPlot", [[{"label": HOSTILE, "n": 3, "rate": 0.5, "interval": [0.1, 0.9]}], HOSTILE]),
    )
    for picture in (strip, plot):
        assert not tags(picture, "img") and HOSTILE in words(picture)
        assert HOSTILE not in json.dumps([n["attrs"] for n in walk(picture)])


# --- Interval plots -----------------------------------------------------------------------------------------------------------

ROWS = [
    {"label": "all", "n": 2, "rate": 1.0, "interval": [0.3424, 1.0]},
    {"label": "none", "n": 5, "rate": 0.0, "interval": [0.0, 0.4345]},
    {"label": "unmeasured", "n": 0, "rate": None, "interval": None},
    {"label": "no interval", "n": 3, "rate": 0.5, "interval": None},
]


def test_positions_follow_the_documented_formula() -> None:
    plot, model = viz(("constant", ["PLOT"]), ("plotModel", [ROWS]))
    at = lambda v: round(plot["left"] + v * plot["width"], 2)  # noqa: E731
    for row, drawn in zip(ROWS[:2], model[:2], strict=True):
        assert (drawn["x"], drawn["low"], drawn["high"]) == (
            at(row["rate"]),
            at(row["interval"][0]),
            at(row["interval"][1]),
        )
    assert model[0]["words"] == "100% (34% to 100%), n=2", "a small sample prints n and its wide interval"
    assert model[1]["words"] == "0% (0% to 43%), n=5"


def test_a_missing_value_is_a_hatched_row_that_says_so_and_has_no_dot() -> None:
    picture = viz(("intervalPlot", [ROWS, "Rates"]))[0]
    drawn = [n for n in walk(picture) if n["cls"] == "v-line"]
    assert [n["attrs"]["data-measured"] for n in drawn] == ["yes", "yes", "no", "no"]
    for row in drawn[2:]:
        assert not tags(row, "circle") and "Not measured yet" in words(row)
        assert tags(row, "rect")[0]["attrs"]["fill"].startswith("url(#")
    assert "n=3" in words(drawn[3])
    desc = tags(picture, "desc")[0]["text"]
    assert "all: 100% (34% to 100%), n=2" in desc and "unmeasured: Not measured yet, n=0" in desc


def test_a_plot_with_nothing_measured_has_no_axis() -> None:
    picture = viz(("intervalPlot", [ROWS[2:], "Rates"]))[0]
    assert not [n for n in walk(picture) if n["cls"] == "v-grid"] and not tags(picture, "circle")


def test_the_wilson_interval_is_the_benchmarks() -> None:
    from bench import stats

    cases = [(0, 1), (1, 1), (1, 5), (4, 5), (0, 18), (17, 18), (50, 100)]
    got = viz(*[("wilson", list(c)) for c in cases], ("wilson", [0, 0]))
    assert got[:-1] == [pytest.approx(list(stats.wilson(*c)), abs=1e-4) for c in cases]
    assert got[-1] is None
