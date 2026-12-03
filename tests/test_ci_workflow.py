"""The shape of `.github/workflows/ci.yml` (P21, work item 3): two jobs, and what each must run. A green run of each job on a clean clone is
recorded in the release notes; this file only keeps the file from losing a step. Pinning and caching are checked in
`tests/test_dependency_audit.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

CI = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def _job(name: str) -> str:
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \w+:\n|\Z)", CI, re.MULTILINE | re.DOTALL)
    assert match, f"ci.yml has no job {name}"
    return match.group(1)


def test_there_are_exactly_two_jobs_fast_and_full() -> None:
    assert re.findall(r"^  (\w+):\n    (?:needs: \w+\n    )?runs-on", CI, re.MULTILINE) == ["fast", "full"]


def test_the_fast_job_is_lint_unit_tests_and_the_site_build_with_no_docker() -> None:
    fast = _job("fast")
    for needle in (
        "ruff check .",
        "ruff format --check .",
        "scripts/check_guide.py",
        'pytest -m "not docker and not llm and not attacks"',
        "scripts/build_site.py",
    ):
        assert needle in fast, needle
    assert "docker compose" not in fast and "images build" not in fast


def test_the_full_job_waits_for_the_fast_one_and_runs_the_real_stack() -> None:
    full = _job("full")
    assert "needs: fast" in full
    for needle in (
        "toolforge images build",
        "pytest -m docker",
        "pytest -m attacks",
        "docker compose up",
        "scripts/compose_smoke.py",
        "docker compose down",
        "toolforge doctor --clean",
    ):
        assert needle in full, needle


def test_the_stack_is_stopped_and_checked_even_when_a_step_failed() -> None:
    full = _job("full")
    for step in ("Stop the compose stack", "Nothing is left behind"):
        assert re.search(rf"name: {step}\n\s+if: always\(\)", full), step


def test_the_smoke_run_uses_tokens_that_are_generated_not_committed() -> None:
    full = _job("full")
    assert full.count("openssl rand -hex 32") == 2
    assert not re.search(r"TOKEN[:=]\s*[\"']?[0-9a-f]{16,}", CI)


# --- P23: installs by hash, and the weekly audit ----------------------------------------------------------------------------------

AUDIT = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "audit.yml").read_text(
    encoding="utf-8"
)


def test_both_jobs_install_from_the_hashed_lock_and_then_install_the_package_without_resolving() -> None:
    for name in ("fast", "full"):
        job = _job(name)
        assert "pip install --require-hashes -r requirements.lock" in job, name
        assert "pip install --no-deps -e ." in job, name
        assert 'pip install -e ".[dev,sandbox]"' not in job, name


def test_the_audit_is_a_scheduled_and_on_demand_workflow_that_ci_does_not_depend_on() -> None:
    assert re.search(r"^on:\n  schedule:\n    - cron: \"[^\"]+\"\n  workflow_dispatch:", AUDIT, re.MULTILINE)
    assert "pull_request" not in AUDIT and "push:" not in AUDIT
    assert "pip-audit" not in CI, "the audit reads an outside database; it must not gate a change"


def test_the_audit_checks_the_lock_and_the_runtime_requirements_by_hash_with_the_tool_from_the_lock() -> None:
    assert "pip install --require-hashes -r requirements.lock" in AUDIT
    for target in ("requirements.lock", "images/runtime/requirements.txt"):
        assert re.search(rf"pip-audit --require-hashes --disable-pip -r {re.escape(target)}\n", AUDIT), target
