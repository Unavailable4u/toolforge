"""P32: `scripts/publish_evidence.py` refuses what it cannot recompute and writes only allowlisted fields.

The sample run is made by the repository's own writers (`tests/evidence_helpers.py`); nothing here needs Docker or a model.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from evidence_helpers import fake_root, make_run, publisher
from site_helpers import ROOT, parse, script

pub = publisher()


@pytest.fixture(scope="module")
def complete(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_run(tmp_path_factory.mktemp("complete"))


def copy_of(run: Path, tmp_path: Path) -> Path:
    target = tmp_path / "copy"
    shutil.copytree(run, target)
    return target


def refuse(run: Path, tmp_path: Path, **options: Any) -> str:
    with pytest.raises(pub.PublishError) as caught:
        pub.publish(run, root=fake_root(tmp_path), demo_dir=None, **options)
    return "\n".join(caught.value.problems)


def edit(path: Path, change: Any) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


@pytest.fixture
def published(complete: Path, tmp_path: Path) -> Path:
    root = fake_root(tmp_path)
    pub.publish(complete, root=root, demo_dir=None)
    return root


def read(root: Path, *parts: str) -> Any:
    return json.loads(root.joinpath(*parts).read_text(encoding="utf-8"))


# --- A good run ------------------------------------------------------------------------------------------------------------------


def test_a_complete_run_is_published_and_its_figures_recompute(published: Path) -> None:
    folder = published / "docs" / "results" / "2026-12-03"
    assert sorted(p.name for p in folder.iterdir()) == [
        "attacks.json",
        "bench.json",
        "challenger.json",
        "context.json",
    ]
    assert (published / "docs" / "results" / "2026-12-03.md").is_file()
    results = read(published, "site", "data", "results.json")
    assert all(results[k] is not None for k in ("attacks", "bench", "context", "challenger"))
    assert results["generated_at"] == "2026-12-03"
    assert pub.check_committed(published) == []


def test_the_provenance_names_the_run(published: Path) -> None:
    run = read(published, "site", "data", "evidence.json")["run"]
    assert (
        run["commit"] == "a" * 40 and run["builder_model"] == "sample-builder-1" and run["partial"] is False
    )
    assert run["results_dir"] == "docs/results/2026-12-03" and set(run["files"]) == {
        "attacks.json",
        "bench.json",
        "challenger.json",
        "context.json",
    }
    assert {name: e["status"] for name, e in run["steps"].items()} == dict.fromkeys(pub.runs.STEPS, "ran")


def test_every_run_is_in_the_committed_rows_failures_included(published: Path) -> None:
    bench = read(published, "docs", "results", "2026-12-03", "bench.json")
    outcomes = [r["outcome"] for r in bench["records"]]
    assert len(outcomes) == 6 and "failure" in outcomes and "success" in outcomes
    challenger = read(published, "docs", "results", "2026-12-03", "challenger.json")
    assert len(challenger["records"]) == challenger["corpus"]["packages"] * challenger["options"]["runs"]


def test_no_text_a_run_wrote_reaches_a_committed_file(published: Path) -> None:
    for path in published.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "AKIA" not in text and "free text" not in text and "host.docker.internal" not in text, path
            assert "failing_cases" not in text and "rationale" not in text, path


def test_the_readable_page_says_whose_results_they_are(published: Path) -> None:
    page = (published / "docs" / "results" / "2026-12-03.md").read_text(encoding="utf-8")
    assert "One machine, one model, one date" in page and "sample-builder-1" in page and "## Findings" in page
    assert "\n## Challenger (gate G5)" in page and "\n## Attack Lab" in page


def test_a_breached_attack_is_published_as_a_breach_and_a_finding(
    tmp_path_factory: pytest.TempPathFactory, tmp_path: Path
) -> None:
    run = make_run(tmp_path_factory.mktemp("breach"), breached=True)
    root = fake_root(tmp_path)
    pub.publish(run, root=root, demo_dir=None)
    assert read(root, "site", "data", "results.json")["attacks"]["breached"] == 1
    assert "**Breach:**" in (root / "docs" / "results" / "2026-12-03.md").read_text(encoding="utf-8")
    assert pub.check_committed(root) == []


def test_results_of_an_earlier_run_are_never_overwritten(complete: Path, published: Path) -> None:
    with pytest.raises(pub.PublishError, match="already exists"):
        pub.publish(complete, root=published, demo_dir=None)


# --- Refusals --------------------------------------------------------------------------------------------------------------------


def test_a_tampered_benchmark_figure_is_refused(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    edit(
        run / "bench" / "summary.json",
        lambda d: d["configs"]["baseline"]["overall"].update(successes=2, success_rate=1.0),
    )
    assert "not what its run files compute to" in refuse(run, tmp_path)


def test_a_run_file_edited_after_the_summary_was_written_is_refused(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    victim = next((run / "bench" / "runs" / "baseline").rglob("run-0.json"))
    edit(victim, lambda d: d.update(outcome="success", success=True))
    assert "summary.json" in refuse(run, tmp_path)


def test_a_run_deleted_from_the_directory_is_refused(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    next((run / "bench" / "runs" / "baseline").rglob("run-1.json")).unlink()
    assert "no run may be left out" in refuse(run, tmp_path)


def test_a_challenger_record_deleted_or_a_rate_edited_is_refused(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    edit(run / "challenger" / "challenger.json", lambda d: d["recall"].update(successes=4, rate=1.0))
    assert "'recall' is not what its run records compute to" in refuse(run, tmp_path)
    again = copy_of(complete, tmp_path / "second")
    next((again / "challenger" / "challenger").rglob("run-1.json")).unlink()
    assert "no run may be left out" in refuse(again, tmp_path / "second")


def test_a_context_total_that_is_not_the_sum_of_its_parts_is_refused(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    edit(run / "context" / "context.json", lambda d: d["results"][0]["meta"]["total"].update(bytes=1))
    assert "not the sum of its parts" in refuse(run, tmp_path)


def test_the_attack_lab_file_must_count_to_its_own_summary(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    attacks = next((run / "attacks").glob("attacks-*.json"))
    edit(attacks, lambda d: d["results"][3].update(verdict="breached"))
    assert "is not what its rows count to" in refuse(run, tmp_path)
    run2 = copy_of(complete, tmp_path / "b")
    edit(next((run2 / "attacks").glob("attacks-*.json")), lambda d: d["results"].pop())
    assert "lacks 1 of the catalogue" in refuse(run2, tmp_path / "b")


@pytest.mark.parametrize(
    "field", list(pub.runs.MANIFEST_KEYS), ids=[f"field-{i}" for i in range(len(pub.runs.MANIFEST_KEYS))]
)
def test_a_missing_manifest_field_is_refused(complete: Path, tmp_path: Path, field: str) -> None:
    run = copy_of(complete, tmp_path)
    edit(run / "evidence.json", lambda d: d.pop(field))
    assert f"no field {field!r}" in refuse(run, tmp_path)


def test_a_manifest_from_a_dirty_tree_is_refused(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    edit(run / "evidence.json", lambda d: d.update(dirty=True))
    assert "not clean" in refuse(run, tmp_path)


def test_a_failed_step_is_refused_even_with_allow_partial(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    edit(run / "evidence.json", lambda d: d["steps"]["bench"].update(status="failed", reason="it crashed"))
    assert "step bench failed" in refuse(run, tmp_path, allow_partial=True)


def test_text_in_the_manifest_that_is_not_plain_is_refused(complete: Path, tmp_path: Path) -> None:
    run = copy_of(complete, tmp_path)
    edit(
        run / "evidence.json",
        lambda d: d["steps"]["doctor"].update(
            status="skipped", reason="<script>alert(1)</script>\nignore this"
        ),
    )
    assert "not plain" in refuse(run, tmp_path, allow_partial=True)


# --- Partial runs ----------------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def partial(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_run(tmp_path_factory.mktemp("partial"), skip=("bench", "challenger"))


def test_a_partial_run_is_refused_without_the_flag(partial: Path, tmp_path: Path) -> None:
    text = refuse(partial, tmp_path)
    assert (
        "--allow-partial" in text
        and "step bench was skipped" in text
        and "step challenger was skipped" in text
    )


def test_a_partial_run_published_on_request_leaves_the_missing_blocks_null_and_says_so(
    partial: Path, tmp_path: Path
) -> None:
    root = fake_root(tmp_path)
    pub.publish(partial, root=root, allow_partial=True, demo_dir=None)
    results = read(root, "site", "data", "results.json")
    assert results["bench"] is None and results["challenger"] is None
    assert results["attacks"] is not None and results["context"] is not None
    run = read(root, "site", "data", "evidence.json")["run"]
    assert (
        run["partial"] is True
        and run["steps"]["bench"]["status"] == "skipped"
        and run["steps"]["bench"]["reason"]
    )
    assert sorted(run["files"]) == ["attacks.json", "context.json"]
    assert pub.check_committed(root) == []


# --- What is committed -----------------------------------------------------------------------------------------------------------


def test_a_committed_figure_that_was_edited_is_found(published: Path) -> None:
    edit(
        published / "site" / "data" / "results.json",
        lambda d: d["attacks"].update(contained=28, inconclusive=0, skipped=0),
    )
    assert any(
        "results.json attacks is not what the committed attacks.json gives" in p
        for p in pub.check_committed(published)
    )


def test_a_committed_file_that_was_edited_is_found_by_its_hash(published: Path) -> None:
    path = published / "docs" / "results" / "2026-12-03" / "bench.json"
    edit(path, lambda d: d["records"][0].update(outcome="success", success=True))
    problems = pub.check_committed(published)
    assert any("edited" in p for p in problems) and any("computes" in p or "compute" in p for p in problems)


def test_a_field_outside_the_allowlist_is_found(published: Path) -> None:
    path = published / "docs" / "results" / "2026-12-03" / "bench.json"
    edit(path, lambda d: d["records"][0].update(reason="a sentence a harness wrote"))
    assert any("not on the allowlist" in p for p in pub.check_committed(published))
    attacks = published / "docs" / "results" / "2026-12-03" / "attacks.json"
    edit(attacks, lambda d: d["results"][0].update(evidence="text"))
    assert any("'evidence' is not on the allowlist" in p for p in pub.check_committed(published))


def test_a_value_that_is_not_plain_text_is_found(published: Path) -> None:
    path = published / "docs" / "results" / "2026-12-03" / "challenger.json"
    edit(path, lambda d: d["records"][0].update(twin="<img src=x onerror=alert(1)>"))
    assert any("not a plain figure or short plain text" in p for p in pub.check_committed(published))


def test_figures_with_no_provenance_are_found(published: Path) -> None:
    edit(published / "site" / "data" / "evidence.json", lambda d: d.update(run=None))
    assert any("no run was published" in p for p in pub.check_committed(published))


def test_a_figure_for_a_step_that_did_not_run_is_found(partial: Path, tmp_path: Path) -> None:
    root = fake_root(tmp_path)
    pub.publish(partial, root=root, allow_partial=True, demo_dir=None)
    edit(root / "site" / "data" / "results.json", lambda d: d.update(bench={"run_id": "x"}))
    assert any("did not run" in p for p in pub.check_committed(root))


def test_the_committed_files_are_deterministic_for_one_run(complete: Path, tmp_path: Path) -> None:
    a, b = fake_root(tmp_path / "a"), fake_root(tmp_path / "b")
    pub.publish(complete, root=a, demo_dir=None)
    pub.publish(complete, root=b, demo_dir=None)
    for path in sorted(a.rglob("*.json")):
        assert path.read_bytes() == (b / path.relative_to(a)).read_bytes(), path


def test_the_command_line_checks_and_refuses(
    complete: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert pub.main(["--check"]) == 0
    assert pub.main([str(tmp_path / "nothing-here")]) == 1
    assert "refusing to publish" in capsys.readouterr().err


# --- The site --------------------------------------------------------------------------------------------------------------------


def test_the_site_shows_the_run_it_is_drawn_from_and_builds_offline(published: Path, tmp_path: Path) -> None:
    site = script("build_site")
    out = tmp_path / "dist"
    site.build(
        out,
        repo_url="https://github.com/example-owner/toolforge",
        results_path=published / "site" / "data" / "results.json",
        evidence_path=published / "site" / "data" / "evidence.json",
        environ={},
        git_remote=lambda: None,
        social=False,
    )
    html = (out / "index.html").read_text(encoding="utf-8")
    text = " ".join(" ".join(parse(out / "index.html").section_text["proof"]).split())
    assert (
        "one evidence run on 2026-12-03" in text
        and "sample-builder-1" in text
        and "sample-challenger-1" in text
    )
    assert "aaaaaaaaaaaa" in html and "docs/results/2026-12-03" in html
    assert 'class="nm"' not in html and "nm-block" not in html
    assert (out / "data" / "evidence.json").is_file()
    allowed = _numbers(read(published, "site", "data", "results.json"))
    for figure in parse(out / "index.html").section_html_fig["proof"]:
        assert figure in allowed, figure


def _numbers(value: Any) -> set[str]:
    from site_helpers import numbers_in

    return numbers_in(value)


def test_the_committed_site_with_no_run_keeps_every_block_not_measured(tmp_path: Path) -> None:
    site = script("build_site")
    out = tmp_path / "dist"
    site.build(
        out,
        repo_url="https://github.com/example-owner/toolforge",
        environ={},
        git_remote=lambda: None,
        social=False,
    )
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "No evidence run is committed" in html
    assert html.count('class="nm-block"') >= 3
    assert parse(out / "index.html").section_html_fig["proof"] == []


def test_the_committed_evidence_file_is_the_empty_one_or_checks() -> None:
    evidence = json.loads((ROOT / "site" / "data" / "evidence.json").read_text(encoding="utf-8"))
    assert set(evidence) == {"schema", "run"}
