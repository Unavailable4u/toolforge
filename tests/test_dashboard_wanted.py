"""The dashboard's Wanted page (P30): the route, its token rule, its cleaning, and the page's link to it."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest
from dashboard_helpers import TOKEN, auth, make_dashboard

from toolforge.config import Settings
from toolforge.registry import Registry
from toolforge.services.demand import DemandRecorder


@pytest.fixture
def registry(tmp_path: Path):
    with Registry(tmp_path / "home") as reg:
        yield reg


def _record(registry: Registry, *queries: str) -> None:
    recorder = DemandRecorder(registry.db, Settings(home=registry.home))
    for query in queries:
        assert recorder.record(query, [])


def test_the_route_lists_unmet_searches_most_asked_first(tmp_path, registry) -> None:
    _record(registry, "parse ics", "convert heic to png", "png heic convert to")
    _, client, _ = make_dashboard(tmp_path, registry)
    body = client.get("/api/wanted").json()
    assert body["enabled"] is True and body["retention_days"] == 90 and body["min_count"] == 1
    assert [(w["query"], w["count"]) for w in body["wanted"]] == [
        ("convert heic to png", 2),
        ("parse ics", 1),
    ]
    assert body["wanted"][0]["build_command"] == "toolforge build 'convert heic to png'"
    only = client.get("/api/wanted?min_count=2").json()["wanted"]
    assert [w["query"] for w in only] == ["convert heic to png"]
    assert client.get("/api/wanted?min_count=0").status_code == 422


def test_the_route_cleans_agent_text(tmp_path, registry) -> None:
    # Written straight into the table, as an older or stranger writer might have left it.
    with registry.db.transaction() as conn:
        conn.execute(
            "INSERT INTO demand VALUES ('k', ?, 1, '2099-01-01T00:00:00.000Z', '2099-01-01T00:00:00.000Z', 'none')",
            ("<img src=x onerror=alert(1)>‮\x00 parse ics",),
        )
    _, client, _ = make_dashboard(tmp_path, registry)
    [row] = client.get("/api/wanted").json()["wanted"]
    assert "‮" not in row["query"] and "\x00" not in row["query"]
    assert row["build_command"].startswith("toolforge build '")  # quoted: pasting it runs nothing else


def test_the_route_says_when_recording_is_off(tmp_path, registry) -> None:
    _record(registry, "parse ics")
    _, client, _ = make_dashboard(tmp_path, registry, demand_retention_days=0)
    body = client.get("/api/wanted").json()
    assert body["enabled"] is False and body["wanted"] == []


def test_the_route_needs_the_token(tmp_path, registry) -> None:
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=TOKEN)
    assert client.get("/api/wanted").status_code == 401
    assert client.get("/api/wanted", headers=auth()).status_code == 200


def test_the_page_links_to_the_wanted_view() -> None:
    static = resources.files("toolforge.dashboard") / "static"
    assert 'href="#/wanted"' in (static / "index.html").read_text(encoding="utf-8")
    script = (static / "app.js").read_text(encoding="utf-8")
    assert "async function viewWanted()" in script and "api('/wanted')" in script
