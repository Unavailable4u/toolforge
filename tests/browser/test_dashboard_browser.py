"""P33: the dashboard's pictures in a real browser. Skipped when Playwright or its Chromium is missing.

pip install playwright && playwright install chromium && pytest -m browser

A real dashboard is served on a loopback port over a registry that holds one version verified by the real pipeline (with cheap scripted
gates), a Blast Radius report built from a ledger in which a decoy was touched, and stored benchmark and attack results.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard_helpers import make_dashboard
from test_blast_radius import sandbox_events, write_ledger
from verify_helpers import scripted_gates, valid_package

from toolforge import cli_run
from toolforge.registry import Registry
from toolforge.report import blast_radius
from toolforge.services.forge import Forge

pytestmark = [pytest.mark.browser, pytest.mark.usefixtures("minilocker")]

expect = pytest.importorskip("playwright.sync_api").expect

HOSTILE = '<img src=x onerror="window.pwned=1">'


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def base_url(tmp_path: Path) -> Iterator[str]:
    import uvicorn

    port = _free_port()
    runs = tmp_path / "runs"
    with Registry(tmp_path / "home") as registry:
        dash, _, _ = make_dashboard(tmp_path, registry, runs_dir=runs, dashboard_port=port)
        settings = dash.settings
        forge = Forge(settings, registry, None, gates=scripted_gates(), ledger_factory=cli_run.make_ledger)
        assert forge.submit_package(valid_package(), "agent").registered
        # Outside the ledger directory, so it is not a second run on the live feed.
        ledger = tmp_path / "decoy.jsonl"
        events = [("forge", "forge.gate.started", {"gate": "G6"}), *sandbox_events(touched=("c1",))]
        write_ledger(ledger, events)
        blast_radius.generate(settings, "my_tool", "0.1.0", verification_path=ledger)
        bench = runs / "bench" / "r1"
        bench.mkdir(parents=True)
        overall = {"runs": 5, "successes": 4, "success_rate": 0.8, "wilson_95": [0.3755, 0.9638]}
        empty = {"runs": 0, "successes": 0, "success_rate": None, "wilson_95": None}
        document = {
            "configs": {HOSTILE: {"overall": overall}, "baseline": {"overall": empty}},
            "attack_lab": {},
        }
        (bench / "summary.json").write_text(json.dumps(document), encoding="utf-8")
        (runs / "attacks").mkdir()
        attacks = {"results": [{"id": "a", "title": "t", "verdict": "contained", "seconds": 1}]}
        (runs / "attacks" / "attacks-1.json").write_text(json.dumps(attacks), encoding="utf-8")

        server = uvicorn.Server(
            uvicorn.Config(
                dash.guarded,
                host="127.0.0.1",
                port=port,
                log_level="warning",
                access_log=False,
                timeout_graceful_shutdown=1,
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "the dashboard did not start"
            time.sleep(0.05)
        yield f"http://127.0.0.1:{port}/"
        server.should_exit = True
        thread.join(timeout=10)


@pytest.fixture
def page(base_url: str) -> Iterator[Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        opened = browser.new_page(viewport={"width": 1200, "height": 900})
        problems: list[str] = []
        opened.on("pageerror", lambda error: problems.append(str(error)))
        opened.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
        opened.goto(base_url)
        # Wait for the first view: a view that is still loading would be drawn over the one a test navigates to.
        expect(opened.get_by_role("heading", name="Registry")).to_be_visible()
        expect(opened.locator("main table")).to_be_visible()
        yield opened
        assert problems == [], "the page reported errors (a refused style or script counts)"
        assert opened.evaluate("window.pwned") is None
        browser.close()


def test_the_live_tab_draws_the_run_and_keeps_the_event_list(page: Any, base_url: str) -> None:
    page.goto(base_url + "#/live")
    strip = page.locator("svg.v-gates").filter(has=page.locator("title", has_text="my_tool@0.1.0"))
    expect(strip).to_have_count(1)
    expect(strip.locator('[data-gate="G1"]')).to_have_attribute("data-state", "passed")
    expect(strip.locator('[data-gate="G5"]')).to_have_attribute("data-state", "skipped")
    expect(page.locator("ul.live li").first).to_be_visible()


def test_the_version_page_draws_the_gates_and_the_blast_radius(page: Any, base_url: str) -> None:
    page.goto(base_url + "#/versions/my_tool/0.1.0")
    expect(page.locator('svg.v-gates [data-gate="G4"]')).to_have_attribute("data-state", "passed")
    secrets = page.locator('svg.v-blast [data-dimension="secrets"]')
    expect(secrets).to_have_attribute("data-state", "found")
    expect(secrets).to_contain_text("DECOY TOUCHED")
    expect(page.locator(".viz-beside")).to_contain_text("ledger verified: yes")
    expect(page.get_by_role("button", name="Show the full report")).to_be_visible()
    # The stylesheet reached the SVG: a found row is outlined more heavily than a clean one.
    width = "e => parseFloat(getComputedStyle(e).strokeWidth)"
    clean = page.locator('svg.v-blast [data-dimension="compute"] rect')
    assert secrets.locator("rect").evaluate(width) > clean.evaluate(width)


# The ids are spelled out because "attacks" as a test id would be taken for the marker of that name.
@pytest.mark.parametrize("tab", ["bench", "attacks"], ids=["benchmark", "attack_lab"])
def test_the_result_tabs_draw_plots_with_hostile_names_as_text(page: Any, base_url: str, tab: str) -> None:
    page.goto(base_url + "#/" + tab)
    expect(page.locator("svg.v-plot").first).to_be_visible()
    assert page.locator("main img").count() == 0
    if tab == "bench":
        first = page.locator("svg.v-plot").first
        expect(first).to_contain_text("80% (38% to 96%), n=5")
        expect(first).to_contain_text("Not measured yet")
