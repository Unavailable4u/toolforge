"""`/metrics` (P31): the route's token and loopback rules, the text parses, the numbers are right, and no author text reaches it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from dashboard_helpers import TOKEN, auth, make_dashboard

from toolforge.dashboard import metrics
from toolforge.models.package import KINDS
from toolforge.phases import PHASES
from toolforge.registry import Registry, lifecycle
from toolforge.registry.db import GATE_STATUSES
from toolforge.verify.pipeline import GATE_INFO

SENTINEL = "HOSTILE-SENTINEL"
SAMPLE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(.*)\})? (\+Inf|-?[0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?)$"
)
LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


class Parsed:
    def __init__(self, text: str) -> None:
        self.types: dict[str, str] = {}
        self.helps: dict[str, str] = {}
        self.samples: list[tuple[str, dict[str, str], float]] = []
        assert text.endswith("\n") and "\n\n" not in text
        for line in text.splitlines():
            if line.startswith("# HELP "):
                name, _, help_text = line[7:].partition(" ")
                self.helps[name] = help_text
            elif line.startswith("# TYPE "):
                name, _, kind = line[7:].partition(" ")
                assert kind in {"counter", "gauge", "histogram"}
                self.types[name] = kind
            else:
                match = SAMPLE.match(line)
                assert match, f"not a sample line: {line!r}"
                name, raw, value = match.groups()
                labels = dict(LABEL.findall(raw or ""))
                assert (raw or "") == ",".join(
                    f'{k}="{v}"' for k, v in labels.items()
                )  # nothing the label pattern did not consume
                family = (
                    re.sub(r"_(bucket|sum|count)$", "", name)
                    if re.sub(r"_(bucket|sum|count)$", "", name) in self.types
                    else name
                )
                assert family in self.types, f"{name} has no TYPE line before it"
                self.samples.append((name, labels, float("inf") if value == "+Inf" else float(value)))

    def get(self, name: str, **labels: str) -> list[float]:
        return [
            v for n, lab, v in self.samples if n == name and all(lab.get(k) == x for k, x in labels.items())
        ]

    def one(self, name: str, **labels: str) -> float:
        found = self.get(name, **labels)
        assert len(found) == 1, (name, labels, found)
        return found[0]

    def label_values(self, name: str, label: str) -> set[str]:
        return {lab[label] for n, lab, _ in self.samples if n == name and label in lab}


@pytest.fixture
def registry(tmp_path: Path):
    with Registry(tmp_path / "home") as reg:
        yield reg


def scrape(client, token: str = TOKEN) -> Parsed:
    response = client.get("/metrics", headers=auth(token))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
    return Parsed(response.text)


def seed(registry: Registry, make_package) -> dict[str, int]:
    one = registry.add_version(make_package("word_count", "1.0.0"), created_by="agent")
    two = registry.add_version(make_package("pdf_text", "0.1.0"), created_by="agent")
    registry.record_call(one.id, True, 10, phase_ms={"open": 40, "harness": 10, "destroy": 300}, total_ms=350)
    registry.record_call(one.id, True, 12, phase_ms={"open": 200, "harness": 12}, total_ms=212)
    registry.record_call(one.id, False, 3, "TimeoutError")  # no phases: in no histogram
    registry.record_call(two.id, True, 5)
    registry.record_gate(
        one.id, "G1", "passed", started_at="2026-12-04T00:00:00.000Z", finished_at="2026-12-04T00:00:00.400Z"
    )
    registry.record_gate(
        one.id, "G3", "failed", started_at="2026-12-04T00:00:00.000Z", finished_at="2026-12-04T00:00:07.000Z"
    )
    registry.record_gate(
        two.id, "G1", "skipped", started_at="2026-12-04T00:00:00.000Z", finished_at="2026-12-04T00:00:00.000Z"
    )
    registry.add_approval(one.id, {"network": ["pypi.org"]})
    return {"one": one.id, "two": two.id}


# --- the route ---------------------------------------------------------------------------------------------------------------


def test_the_route_needs_the_token(tmp_path: Path, registry: Registry) -> None:
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers=auth("wrong")).status_code == 401
    assert client.get("/metrics", headers={"Authorization": f"Basic {TOKEN}"}).status_code == 401
    assert client.get("/metrics", headers=auth()).status_code == 200


def test_without_a_token_the_route_is_off_and_says_how_to_turn_it_on(
    tmp_path: Path, registry: Registry
) -> None:
    _, client, _ = make_dashboard(tmp_path, registry)
    response = client.get("/metrics")
    assert response.status_code == 404 and response.json()["error"]["code"] == "metrics_disabled"
    assert "TOOLFORGE_DASHBOARD_TOKEN" in response.json()["error"]["hint"]


def test_a_listener_that_is_not_loopback_does_not_serve_metrics_even_with_the_token(
    tmp_path: Path, registry: Registry
) -> None:
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN, dashboard_host="0.0.0.0")  # noqa: S104 (asserts a wildcard bind is refused; nothing listens)
    assert client.get("/metrics").status_code == 401  # the token is asked for first
    response = client.get("/metrics", headers=auth())
    assert response.status_code == 404 and response.json()["error"]["code"] == "metrics_disabled"
    assert (
        client.get("/api/meta", headers=auth()).status_code == 200
    )  # the rest of the dashboard is unaffected


def test_host_and_origin_are_checked_on_the_route_too(tmp_path: Path, registry: Registry) -> None:
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    assert client.get("/metrics", headers={**auth(), "Host": "evil.example"}).status_code == 403
    assert client.get("/metrics", headers={**auth(), "Origin": "https://evil.example"}).status_code == 403


def test_the_route_is_get_only_and_never_cached_or_framed(tmp_path: Path, registry: Registry) -> None:
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    assert client.post("/metrics", headers=auth()).status_code == 405
    response = client.get("/metrics", headers=auth())
    assert (
        response.headers["cache-control"] == "no-store"
        and "default-src 'none'" in response.headers["content-security-policy"]
    )
    assert response.headers["x-content-type-options"] == "nosniff"


# --- the numbers -------------------------------------------------------------------------------------------------------------


def test_the_text_parses_and_the_numbers_are_the_registry_s(
    tmp_path: Path, registry: Registry, make_package
) -> None:
    seed(registry, make_package)
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    p = scrape(client)
    assert p.one("toolforge_calls_total", status="ok", kind="stateless") == 3
    assert p.one("toolforge_calls_total", status="error", kind="stateless") == 1
    assert p.one("toolforge_calls_total", status="ok", kind="session") == 0
    assert p.one("toolforge_gate_runs_total", gate="G1", status="passed") == 1
    assert p.one("toolforge_gate_runs_total", gate="G1", status="skipped") == 1
    assert p.one("toolforge_gate_runs_total", gate="G3", status="failed") == 1
    assert (
        p.one("toolforge_versions", status="submitted") == 2
        and p.one("toolforge_versions", status="active") == 0
    )
    assert p.one("toolforge_approvals_pending") == 1
    assert p.one("toolforge_sessions_open") == 0 and p.one("toolforge_wanted_rows") == 0
    assert p.one("toolforge_registry_schema_version") == registry.db.schema_version()
    assert p.one("toolforge_info", version=metrics.__version__) == 1


def test_histograms_are_cumulative_in_fixed_buckets_and_missing_phases_have_no_series(
    tmp_path: Path, registry: Registry, make_package
) -> None:
    seed(registry, make_package)
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    p = scrape(client)
    # `open` was 40 ms and 200 ms; buckets are in seconds
    assert p.one("toolforge_call_phase_seconds_count", phase="open") == 2
    assert p.one("toolforge_call_phase_seconds_sum", phase="open") == pytest.approx(0.24)
    assert p.one("toolforge_call_phase_seconds_bucket", phase="open", le="0.05") == 1
    assert p.one("toolforge_call_phase_seconds_bucket", phase="open", le="0.25") == 2
    assert p.one("toolforge_call_phase_seconds_bucket", phase="open", le="+Inf") == 2
    assert p.one("toolforge_call_phase_seconds_count", phase="destroy") == 1
    assert p.label_values("toolforge_call_phase_seconds_count", "phase") == {
        "open",
        "harness",
        "destroy",
    }  # `seed`, `audit`, `restore`: none recorded
    assert p.one("toolforge_gate_duration_seconds_count", gate="G1") == 2
    assert p.one("toolforge_gate_duration_seconds_bucket", gate="G1", le="0.5") == 2
    assert p.one("toolforge_gate_duration_seconds_bucket", gate="G3", le="5") == 0
    assert p.one("toolforge_gate_duration_seconds_bucket", gate="G3", le="10") == 1
    for name, labels, _ in p.samples:
        if name.endswith("_bucket"):
            series = [
                (float(lab["le"]), v)
                for n, lab, v in p.samples
                if n == name
                and {k: x for k, x in lab.items() if k != "le"}
                == {k: x for k, x in labels.items() if k != "le"}
            ]
            assert [v for _, v in series] == sorted(v for _, v in series)  # cumulative


def test_a_registry_with_nothing_measured_has_no_histogram_series_and_no_token_counter(
    tmp_path: Path, registry: Registry
) -> None:
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    p = scrape(client)
    assert (
        p.get("toolforge_call_phase_seconds_count") == []
        and p.get("toolforge_gate_duration_seconds_count") == []
    )
    assert "toolforge_builder_tokens_total" not in p.types  # not measured is not zero
    assert (
        p.one("toolforge_egress_reconfigurations_total") == 0 and p.one("toolforge_ledger_scan_complete") == 1
    )


def test_sessions_and_wanted_rows_are_counted(tmp_path: Path, registry: Registry, make_package) -> None:
    ids = seed(registry, make_package)
    registry.open_session(
        public_id="pub1",
        secret_sha256="a" * 64,
        version_id=ids["one"],
        label="word_count@1.0.0",
        owner="o",
        box=None,
        now=1.0,
        ttl_s=60,
        max_s=600,
    )
    with registry.db.transaction() as conn:
        conn.execute(
            "INSERT INTO demand (key, query, count, first_seen, last_seen, best_confidence) VALUES ('k1', 'a thing nobody built', 3, 'x', 'y', 'none')"
        )
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    p = scrape(client)
    assert p.one("toolforge_sessions_open") == 1 and p.one("toolforge_wanted_rows") == 1
    assert (
        "a thing nobody built" not in client.get("/metrics", headers=auth()).text
    )  # the row is counted; its text is not shown


# --- ledger-derived counters -------------------------------------------------------------------------------------------------


def write_events(path: Path, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events))


def test_egress_restarts_and_builder_tokens_come_from_the_ledgers(tmp_path: Path, registry: Registry) -> None:
    home = tmp_path / "home" / "ledgers"
    write_events(
        home / "w@1.0.0" / "call-1.jsonl",
        [{"type": "egress.reconfigured", "payload": {}}, {"type": "forge.call.finished", "payload": {}}],
    )
    write_events(home / "w@1.0.0" / "call-2.jsonl", [{"type": "egress.reconfigured", "payload": {}}])
    write_events(
        home / "_builds" / "b1.jsonl",
        [{"type": "forge.build.finished", "payload": {"tokens_in": 100, "tokens_out": 40}}],
    )
    write_events(
        home / "_builds" / "b2.jsonl",
        [{"type": "forge.build.finished", "payload": {"tokens_in": None, "tokens_out": None}}],
    )
    write_events(
        home / "_builds" / "b3.jsonl",
        [{"type": "forge.build.finished", "payload": {"tokens_in": 7, "tokens_out": None}}],
    )
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    p = scrape(client)
    assert p.one("toolforge_egress_reconfigurations_total") == 2
    assert (
        p.one("toolforge_builder_tokens_total", direction="in") == 107
        and p.one("toolforge_builder_tokens_total", direction="out") == 40
    )
    assert (
        p.one("toolforge_builds_total", usage="reported") == 2
        and p.one("toolforge_builds_total", usage="not_reported") == 1
    )


def test_text_inside_a_payload_cannot_forge_a_count(tmp_path: Path, registry: Registry) -> None:
    home = tmp_path / "home" / "ledgers"
    write_events(
        home / "w@1.0.0" / "call-1.jsonl",
        [
            {
                "type": "forge.call.finished",
                "payload": {"error": 'a tool printed "type":"egress.reconfigured" and egress.reconfigured'},
            },
            {
                "type": "forge.build.finished",
                "payload": {"tokens_in": 10**9, "tokens_out": 10**9},
            },  # not in _builds: ignored
        ],
    )
    write_events(
        home / "_builds" / "b.jsonl",
        [{"type": "forge.build.finished", "payload": {"tokens_in": -5, "tokens_out": True}}],
    )
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    p = scrape(client)
    assert p.one("toolforge_egress_reconfigurations_total") == 0
    assert (
        p.one("toolforge_builds_total", usage="not_reported") == 1
        and "toolforge_builder_tokens_total" not in p.types
    )


def test_an_unchanged_ledger_is_not_read_again_and_a_changed_one_is(
    tmp_path: Path, registry: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home" / "ledgers"
    path = home / "w@1.0.0" / "call-1.jsonl"
    write_events(path, [{"type": "egress.reconfigured", "payload": {}}])
    reads: list[Path] = []
    real = metrics._scan_file
    monkeypatch.setattr(metrics, "_scan_file", lambda p, b: (reads.append(p), real(p, b))[1])
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    scrape(client)
    scrape(client)
    assert len(reads) == 1
    write_events(
        path, [{"type": "egress.reconfigured", "payload": {}}, {"type": "egress.reconfigured", "payload": {}}]
    )
    assert scrape(client).one("toolforge_egress_reconfigurations_total") == 2 and len(reads) == 2


def test_a_scrape_has_a_byte_ceiling_and_says_when_it_was_reached(
    tmp_path: Path, registry: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home" / "ledgers"
    for index in range(4):
        write_events(
            home / "w@1.0.0" / f"call-{index}.jsonl", [{"type": "egress.reconfigured", "payload": {}}]
        )
    size = (home / "w@1.0.0" / "call-0.jsonl").stat().st_size
    monkeypatch.setattr(metrics, "MAX_SCAN_BYTES", size * 2)
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    first = scrape(client)
    assert (
        first.one("toolforge_ledger_scan_complete") == 0
        and first.one("toolforge_egress_reconfigurations_total") == 2
    )
    second = scrape(client)  # the first two are cached, so this scrape reads the rest and the scan converges
    assert (
        second.one("toolforge_ledger_scan_complete") == 1
        and second.one("toolforge_egress_reconfigurations_total") == 4
    )


def test_a_linked_ledger_is_not_followed(tmp_path: Path, registry: Registry) -> None:
    outside = tmp_path / "outside.jsonl"
    write_events(outside, [{"type": "egress.reconfigured", "payload": {}}])
    folder = tmp_path / "home" / "ledgers" / "w@1.0.0"
    folder.mkdir(parents=True)
    try:
        (folder / "call-1.jsonl").symlink_to(outside)
    except OSError:
        pytest.skip("symbolic links are not available here")
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    assert scrape(client).one("toolforge_egress_reconfigurations_total") == 0


# --- no author text ----------------------------------------------------------------------------------------------------------


def hostile_registry(registry: Registry, make_package, tmp_path: Path) -> None:
    record = registry.add_version(
        make_package(
            f"hostile_{SENTINEL.lower().replace('-', '_')}",
            "1.0.0",
            description=f"{SENTINEL} description",
            when_to_use=f"{SENTINEL} use",
        ),
        created_by=f"agent-{SENTINEL}",
    )
    registry.record_call(record.id, False, 5, f"{SENTINEL}Error", session_id=f"{SENTINEL}.secret")
    registry.record_gate(record.id, 'G1"} 1 #x', "passed")
    registry.record_gate(record.id, "G9", "failed", {"hint": SENTINEL})
    registry.record_gate(record.id, "G2", "passed", {"hint": SENTINEL})
    registry.add_problem_report(record.id, SENTINEL, f"{SENTINEL} report")
    registry.add_approval(record.id, {"network": [f"{SENTINEL.lower()}.example"], "secrets": [SENTINEL]})
    with registry.db.transaction() as conn:
        conn.execute(
            "UPDATE versions SET manifest_json = ?, status = ? WHERE id = ?",
            (
                json.dumps({"kind": SENTINEL + '"} 999\n# TYPE y counter', "description": SENTINEL}),
                SENTINEL + '"} 1',
                record.id,
            ),
        )
        conn.execute(
            "INSERT INTO demand (key, query, count, first_seen, last_seen, best_confidence) VALUES (?, ?, 1, 'x', 'y', 'none')",
            ("k", f"{SENTINEL} query"),
        )
    ledgers = tmp_path / "home" / "ledgers" / f"hostile_{SENTINEL.lower().replace('-', '_')}@1.0.0"
    write_events(
        ledgers / "call-1.jsonl",
        [
            {
                "type": "egress.reconfigured",
                "payload": {"before": [SENTINEL], "after": [f"{SENTINEL}.example"]},
            }
        ],
    )
    write_events(
        tmp_path / "home" / "ledgers" / "_builds" / "b.jsonl",
        [
            {
                "type": "forge.build.finished",
                "payload": {"tokens_in": 1, "tokens_out": 2, "model": SENTINEL, "tool": SENTINEL},
            }
        ],
    )


def test_no_tool_name_query_path_or_error_text_is_ever_in_the_output(
    tmp_path: Path, registry: Registry, make_package
) -> None:
    hostile_registry(registry, make_package, tmp_path)
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    response = client.get("/metrics", headers=auth())
    assert response.status_code == 200
    body = response.text
    for forbidden in (
        SENTINEL,
        SENTINEL.lower(),
        "hostile_",
        "word_count",
        str(tmp_path),
        "TimeoutError",
        "pypi.org",
        "agent",
        "x\n# HELP",
        "evil",
    ):
        assert forbidden not in body, forbidden
    Parsed(
        body
    )  # and what is there is still valid text: the hostile gate name and kind did not inject a line


def test_every_label_value_comes_from_a_closed_list(tmp_path: Path, registry: Registry, make_package) -> None:
    seed(registry, make_package)
    hostile_registry(registry, make_package, tmp_path)
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    p = scrape(client)
    gate_ids = {g.id for g in GATE_INFO} | {"other"}
    allowed = {
        ("toolforge_calls_total", "status"): {"ok", "error"},
        ("toolforge_calls_total", "kind"): {*KINDS, "other"},
        ("toolforge_gate_runs_total", "gate"): gate_ids,
        ("toolforge_gate_runs_total", "status"): {*GATE_STATUSES, "other"},
        ("toolforge_gate_duration_seconds_count", "gate"): gate_ids,
        ("toolforge_call_phase_seconds_count", "phase"): set(PHASES),
        ("toolforge_versions", "status"): {*lifecycle.STATUSES, "other"},
        ("toolforge_builds_total", "usage"): {"reported", "not_reported"},
        ("toolforge_builder_tokens_total", "direction"): {"in", "out"},
        ("toolforge_info", "version"): {metrics.__version__},
    }
    for (name, label), values in allowed.items():
        assert p.label_values(name, label) <= values, (name, label)
    # and every label name in the whole output is one of these
    assert {k for _, lab, _ in p.samples for k in lab} <= {
        "status",
        "kind",
        "gate",
        "phase",
        "usage",
        "direction",
        "version",
        "le",
    }
    # the hostile gate name, kind and status were counted as `other`, not dropped silently or shown
    assert p.one("toolforge_gate_runs_total", gate="other", status="passed") == 1
    assert p.one("toolforge_versions", status="other") == 1
    assert p.one("toolforge_calls_total", status="error", kind="other") == 1


def test_the_series_set_does_not_grow_with_the_data(tmp_path: Path, registry: Registry, make_package) -> None:
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    fixed = ("toolforge_calls_total", "toolforge_gate_runs_total", "toolforge_versions")

    def series() -> set[tuple[str, tuple]]:
        return {(n, tuple(sorted(lab.items()))) for n, lab, _ in scrape(client).samples if n in fixed}

    before = series()
    for index in range(30):
        record = registry.add_version(make_package(f"tool_{index}", "1.0.0"), created_by=f"agent-{index}")
        registry.record_call(record.id, index % 2 == 0, 4, f"Err{index}")
        registry.record_gate(record.id, f"G{index}", "passed")
    assert series() == before


def test_a_scrape_reads_only(tmp_path: Path, registry: Registry, make_package) -> None:
    seed(registry, make_package)
    home = tmp_path / "home" / "ledgers"
    write_events(home / "w@1.0.0" / "call-1.jsonl", [{"type": "egress.reconfigured", "payload": {}}])
    before_files = sorted(
        p.relative_to(tmp_path).as_posix()
        for p in (tmp_path / "home").rglob("*")
        if p.is_file() and not p.name.endswith(("-wal", "-shm"))
    )
    rows = registry.db.query_one(
        "SELECT (SELECT COUNT(*) FROM calls) + (SELECT COUNT(*) FROM approvals) + (SELECT COUNT(*) FROM demand) AS n"
    )
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    for _ in range(3):
        scrape(client)
    after_files = sorted(
        p.relative_to(tmp_path).as_posix()
        for p in (tmp_path / "home").rglob("*")
        if p.is_file() and not p.name.endswith(("-wal", "-shm"))
    )
    assert before_files == after_files
    assert (
        registry.db.query_one(
            "SELECT (SELECT COUNT(*) FROM calls) + (SELECT COUNT(*) FROM approvals) + (SELECT COUNT(*) FROM demand) AS n"
        )["n"]
        == rows["n"]
    )
