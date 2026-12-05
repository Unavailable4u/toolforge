"""P33: the site's dot-and-interval plots. Inline SVG written at build time from `results.json`; a missing value is a hatched row."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from site_helpers import ROOT, build_data, build_dist, numbers_in, sample_runs, script
from viz_helpers import viz

site = script("build_site")
data = script("build_site_data")
PLOTS = ("plot-attacks", "plot-bench", "plot-challenger")


def _svg(html: str, key: str) -> str:
    found = re.search(
        rf'<svg class="plot"[^>]*aria-labelledby="{key}-title {key}-desc">.*?</svg>', html, re.S
    )
    assert found, f"no plot {key}"
    return found[0]


@pytest.fixture(scope="module")
def measured(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], str, Path]:
    tmp = tmp_path_factory.mktemp("plots")
    results = build_data(sample_runs(tmp, challenger=True), tmp / "r.json")
    dist = build_dist(tmp, results=results)
    return results, (dist / "index.html").read_text(encoding="utf-8"), dist


def test_the_page_and_the_dashboard_use_the_same_positions() -> None:
    plot = viz(("constant", ["PLOT"]))[0]
    assert plot == site.PLOT


def test_positions_follow_the_documented_formula() -> None:
    row = site.PlotRow("a", 5, 0.2, [0.0362, 0.6245])
    svg = site.interval_plot("k", "t", [row])
    left, width = site.PLOT["left"], site.PLOT["width"]
    assert f'cx="{round(left + 0.2 * width, 2)}"' in svg
    assert (
        f'x1="{round(left + 0.0362 * width, 2)}"' in svg and f'x2="{round(left + 0.6245 * width, 2)}"' in svg
    )
    assert "n=5" in svg or 'n=<tspan class="fig">5</tspan>' in svg


@pytest.mark.parametrize(
    ("n", "rate", "interval"),
    [(3, None, None), (3, 0.5, None), (3, None, [0.1, 0.9]), (0, None, None), (None, 0.5, [0.1, 0.9])],
)
def test_a_missing_value_is_a_hatched_row_and_never_a_dot_at_zero(n: Any, rate: Any, interval: Any) -> None:
    svg = site.interval_plot("k", "t", [site.PlotRow("a", n, rate, interval)])
    assert "<circle" not in svg and 'class="p-interval"' not in svg
    assert 'class="p-nm"' in svg and 'fill="url(#k-hatch)"' in svg
    assert "Not measured yet" in svg and "%" not in svg
    if n is not None:
        assert f'n=<tspan class="fig">{n}</tspan>' in svg


def test_a_label_with_markup_is_text() -> None:
    svg = site.interval_plot("k", "<t>", [site.PlotRow("<script>x</script>", 1, 1.0, [0.2, 1.0])])
    assert (
        "<script>" not in svg and "&lt;script&gt;" in svg and '<title id="k-title">&lt;t&gt;</title>' in svg
    )


def test_the_attack_containment_figures_are_the_benchmarks(measured: Any) -> None:
    from bench import report

    results, _, _ = measured
    block = results["attacks"]
    share = block["containment"]
    document = {"results": [{"id": k, "verdict": v} for k, v in block["per_attack"].items()]}
    lab = report.attack_lab(document)
    assert (share["rate"], share["wilson_95"]) == (lab["containment_rate"], lab["wilson_95"])
    assert share["trials"] == block["total"] - block["skipped"] and share["successes"] == block["contained"]


def test_an_unknown_verdict_leaves_containment_unmeasured() -> None:
    block = data.attacks_block({"results": [{"id": "a", "verdict": "maybe"}]}, "x")
    assert block["containment"] == {"successes": None, "trials": None, "rate": None, "wilson_95": None}


def test_every_plot_has_a_title_a_description_and_every_row_with_n(measured: Any) -> None:
    results, html, _ = measured
    for key in PLOTS:
        svg = _svg(html, key)
        assert 'role="img"' in svg and f'<title id="{key}-title">' in svg and f'<desc id="{key}-desc">' in svg
    bench = _svg(html, "plot-bench")
    desc = re.search(r"<desc[^>]*>(.*?)</desc>", bench, re.S)[1]
    for config in results["bench"]["configs"].values():
        overall = config["overall"]
        low, high = (round(v * 100) for v in overall["wilson_95"])
        assert (
            f"{round(overall['success_rate'] * 100)}%, interval {low}% to {high}%, n={overall['runs']}"
            in desc
        )
    assert bench.count("<circle") == len(results["bench"]["configs"])


def test_a_plot_prints_no_number_its_table_does_not(measured: Any) -> None:
    results, html, _ = measured
    allowed = numbers_in(results)
    tables = " ".join(re.findall(r"<table.*?</table>", html, re.S))
    in_tables = set(re.findall(r'<span class="fig">([^<]*)</span>', tables))
    for key in PLOTS:
        figures = re.findall(r'<tspan class="fig">([^<]*)</tspan>', _svg(html, key))
        assert figures
        for figure in figures:
            assert figure in allowed and figure in in_tables, f"{key}: {figure}"


def test_plots_need_no_script_and_load_nothing(measured: Any) -> None:
    _, html, dist = measured
    for key in PLOTS:
        svg = _svg(html, key)
        assert "<script" not in svg and "href" not in svg and "style=" not in svg
        assert all(ref.startswith("#") for ref in re.findall(r"url\(([^)]*)\)", svg))
    assert sum(p.stat().st_size for p in dist.rglob("*") if p.is_file()) < 400 * 1024


def test_with_all_null_data_there_is_no_plot(tmp_path: Path) -> None:
    snapshot = json.loads((ROOT / "site" / "data" / "results.json").read_text(encoding="utf-8"))
    html = (build_dist(tmp_path, results=snapshot) / "index.html").read_text(encoding="utf-8")
    assert 'class="plot' not in html


def test_a_null_configuration_in_a_result_is_hatched(tmp_path: Path) -> None:
    overall = {"runs": 0, "successes": 0, "success_rate": None, "wilson_95": None, "not_measured": 3}
    results = {
        "schema": 1,
        "generated_at": "2026-11-21",
        "bench": {"run_id": "x", "runs": 0, "configs": {"baseline": {"overall": overall, "tiers": {}}}},
    }
    html = (build_dist(tmp_path, results=results) / "index.html").read_text(encoding="utf-8")
    svg = _svg(html, "plot-bench")
    assert "Not measured yet" in svg and "<circle" not in svg


def test_the_plot_text_uses_colours_the_contrast_test_checks() -> None:
    """The pictures add no palette: their text is `fg` or `muted` on `surface`, pairs `test_text_colours_meet_aa_contrast` holds to 4.5:1."""
    css = (ROOT / "site" / "src" / "styles.css").read_text(encoding="utf-8")
    block = css[css.index("/* Interval plots (P33)") : css.index("/* Tables */")]
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b|rgb\(", block), "no new colour"
    assert re.search(r"\.plot-wrap \{[^}]*background: var\(--surface\)", block)
    fills = re.findall(r"\.plot (?:text|\.p-axis) \{\s*fill: var\(--([\w-]+)\)", block)
    assert fills == ["fg", "muted"]
    from test_site_html import PAIRS

    assert {("fg", "surface"), ("muted", "surface")} <= set(PAIRS)
