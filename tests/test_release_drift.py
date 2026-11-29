"""Drift tests added by P21 for what earlier patches had not yet pinned (work item 2).

Already pinned elsewhere, so not repeated here: the tool table in the README and `docs/clients.md` (`test_docs_clients.py`), every setting
documented (`test_docs_drift.py`), the attack catalogue (`test_attacks_catalog.py`), the benchmark task list (`test_bench_tasks.py`),
recipes (`test_recipes.py`), and the site's tool table, gate cards, attack table and settings table (`test_site_build.py`).

Here: the README quick start equals the site's, the `doctor` checks equal their page, the version is the same everywhere, and the
changelog and the security page agree with the code.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from toolforge import __version__
from toolforge.cli_doctor import CHECKS

ROOT = Path(__file__).resolve().parent.parent


def _readme_quickstart() -> list[str]:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("## Quick start", 1)[1].split("\n## ", 1)[0]
    commands = []
    for block in re.findall(r"```\n(.*?)```", section, re.DOTALL):
        for line in block.splitlines():
            command = re.split(r"\s{2,}#", line, maxsplit=1)[0].strip()
            if command:
                commands.append(command.replace("<this repository>", "{{repo_url}}"))
    return commands


def test_the_readme_quick_start_is_the_sites_quick_start() -> None:
    config = json.loads((ROOT / "site" / "site.json").read_text(encoding="utf-8"))
    site = [c for group in config["quickstart"] if group["source"] == "README.md" for c in group["commands"]]
    assert _readme_quickstart() == site, (
        "the README quick start and site/site.json:quickstart have drifted; change both"
    )


def test_the_doctor_page_lists_the_checks_in_order_with_their_required_flag() -> None:
    page = (ROOT / "docs" / "doctor.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| `([^`]+)` \| (yes|no) \|", page, re.MULTILINE)
    assert rows == [(check.name, "yes" if check.required else "no") for check in CHECKS]


def test_the_version_is_the_same_in_code_project_and_changelog() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    top = re.search(r"^## \[?(\d+\.\d+\.\d+)\]?", changelog, re.MULTILINE)
    assert top is not None, "CHANGELOG.md has no version heading"
    assert __version__ == project == top.group(1)


def test_the_changelog_is_newest_first_and_dated() -> None:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    headings = re.findall(r"^## \[?(\d+\.\d+\.\d+)\]? - (\d{4}-\d{2}-\d{2})$", changelog, re.MULTILINE)
    assert headings, "every release heading is `## 0.1.0 - YYYY-MM-DD`"
    versions = [tuple(int(p) for p in v.split(".")) for v, _ in headings]
    assert versions == sorted(versions, reverse=True)
    assert len(headings) == len(re.findall(r"^## ", changelog, re.MULTILINE))


def test_the_security_page_is_linked_from_the_readme_and_names_a_reporting_address() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "SECURITY.md" in readme
    assert re.search(r"security/advisories/new|mailto:|[\w.+-]+@[\w-]+\.[\w.]+", security), (
        "SECURITY.md needs a way to report"
    )
