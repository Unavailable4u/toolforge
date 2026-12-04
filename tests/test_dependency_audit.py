"""The dependency audit (P21, work item 5): exact pins, every direct import declared, nothing declared and unused, licences that fit an
MIT project, and no CI action referenced by a floating tag. How to update the MiniLocker pin is in `docs/DEPENDENCIES.md`, which a test
here also checks against the pin in code.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

# import name -> distribution name, where they differ
DISTRIBUTION = {
    "mcp_types": "mcp-types",
    "pydantic_core": "pydantic-core",
    "pydantic_settings": "pydantic-settings",
}
# Imported from `src/toolforge` but deliberately not declared, each with the reason.
UNDECLARED_OK = {
    "requests": "imported only inside a try block to name docker's transport errors; it arrives with the optional `docker` package",
    "toolforge_sdk": "the in-sandbox SDK that the sandbox image provides (`src/toolforge/sandbox/assets`), not a host dependency",
    "gi": "the accessibility bindings of the desktop image (`images/desktop`), imported only by the screen driver inside that sandbox (S05)",
    "screen_plan": "`adapters/screen_plan.py`, which the screen adapter copies beside the driver inside the sandbox (S05)",
}
# Declared but not imported by ToolForge's code, each with the reason.
DECLARED_NOT_IMPORTED = {
    "docker": "the optional `sandbox` extra: MiniLocker imports it",
    "pytest": "development tool",
    "ruff": "development tool",
    "uv": "development tool: writes the hashed locks (P23)",
    "pip-audit": "development tool: the weekly vulnerability audit (P23)",
    "setuptools": "build backend",
}
LICENCE_OK = ("MIT", "BSD", "Apache", "ISC", "PSF", "MPL-2.0", "Python-2.0", "Unlicense")


def _requirement_lines() -> list[tuple[str, str]]:
    found = [(r, "build-system") for r in PYPROJECT["build-system"]["requires"]]
    found += [(r, "dependencies") for r in PYPROJECT["project"]["dependencies"]]
    for extra, items in PROJECT_EXTRAS().items():
        found += [(r, f"extra {extra}") for r in items]
    return found


def PROJECT_EXTRAS() -> dict[str, list[str]]:
    return PYPROJECT["project"].get("optional-dependencies", {})


def _name(requirement: str) -> str:
    return re.split(r"[=<>!~\[ ;]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def test_every_requirement_is_pinned_to_one_exact_version() -> None:
    loose = [
        f"{r} ({where})" for r, where in _requirement_lines() if not re.fullmatch(r"[\w.\-]+==[\w.\-]+", r)
    ]
    assert not loose, f"pin these with ==: {loose}"


def _third_party_imports() -> set[str]:
    stdlib = set(sys.stdlib_module_names)
    found: set[str] = set()
    for path in (ROOT / "src" / "toolforge").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    return {m for m in found if m not in stdlib and m != "toolforge"}


def test_every_direct_import_is_a_declared_dependency() -> None:
    declared = {_name(r) for r, _ in _requirement_lines()}
    missing = []
    for module in sorted(_third_party_imports()):
        if module in UNDECLARED_OK:
            continue
        if DISTRIBUTION.get(module, module).lower().replace("_", "-") not in declared:
            missing.append(module)
    assert not missing, (
        f"ToolForge imports {missing} but does not declare it in pyproject.toml (pin it, or explain it in UNDECLARED_OK)"
    )


def test_no_declared_dependency_is_unused() -> None:
    imported = {DISTRIBUTION.get(m, m).lower().replace("_", "-") for m in _third_party_imports()}
    unused = []
    for requirement, where in _requirement_lines():
        name = _name(requirement)
        if name not in imported and name not in DECLARED_NOT_IMPORTED:
            unused.append(f"{name} ({where})")
    assert not unused, f"declared but never imported by src/toolforge: {unused}"


def test_the_exceptions_lists_have_no_dead_entries() -> None:
    declared = {_name(r) for r, _ in _requirement_lines()}
    assert {n for n in DECLARED_NOT_IMPORTED} <= declared
    assert {m for m in UNDECLARED_OK if m not in ("mcp",)} <= _third_party_imports() | {
        "tool",
        "local_sandbox",
    }


def test_declared_pins_match_what_is_installed() -> None:
    """The versions the suite runs against are the versions the project says it was tested with."""
    wrong = []
    for requirement, _ in _requirement_lines():
        name, _, wanted = requirement.partition("==")
        try:
            have = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue  # build-time only (setuptools), or an extra that is not installed here
        if have != wanted:
            wrong.append(f"{name}: pinned {wanted}, installed {have}")
    assert not wrong, wrong


def _licence(name: str) -> str:
    info = metadata.metadata(name)
    text = info.get("License-Expression") or info.get("License") or ""
    if not text or len(text) > 80:
        text = " ".join(
            c.split("::")[-1].strip() for c in info.get_all("Classifier") or [] if c.startswith("License ::")
        )
    return text


@pytest.mark.parametrize("name", sorted({_name(r) for r, w in _requirement_lines() if w != "build-system"}))
def test_each_dependency_has_a_licence_that_fits_an_mit_project(name: str) -> None:
    try:
        text = _licence(name)
    except metadata.PackageNotFoundError:
        pytest.skip(f"{name} is an optional extra that is not installed here")
    assert text, f"{name} declares no licence: look it up and record it in docs/DEPENDENCIES.md"
    assert any(ok.lower() in text.lower() for ok in LICENCE_OK), (
        f"{name} is {text!r}; is it compatible with MIT?"
    )


# --- CI --------------------------------------------------------------------------------------------------------------------------


def _workflow_texts() -> dict[str, str]:
    return {
        p.name: p.read_text(encoding="utf-8") for p in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    }


def test_every_action_in_every_workflow_is_pinned_to_a_commit() -> None:
    for name, text in _workflow_texts().items():
        for ref in re.findall(r"uses:\s*(\S+)", text):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref), (
                f"{name}: {ref} is a floating reference; pin it to a commit"
            )


def test_no_workflow_runs_an_unpinned_container_image_or_remote_script() -> None:
    for name, text in _workflow_texts().items():
        assert not re.search(r"docker://|curl[^\n|]*\|\s*(ba)?sh|wget[^\n|]*\|\s*(ba)?sh", text), (
            f"{name}: runs unpinned code"
        )
        for image in re.findall(r"^\s*image:\s*(\S+)", text, re.MULTILINE):
            assert "@sha256:" in image, f"{name}: image {image} is not pinned by digest"


def test_no_workflow_caches_anything() -> None:
    """A cache can hide a dependency problem (the release job must install from nothing)."""
    for name, text in _workflow_texts().items():
        assert not re.search(r"actions/cache|cache:\s*(pip|npm|true)|cache-dependency-path", text), (
            f"{name} caches"
        )


def test_workflows_run_with_read_only_tokens_by_default() -> None:
    for name, text in _workflow_texts().items():
        assert "pull_request_target" not in text, name
        assert re.search(r"^permissions:\s*\n\s+contents: read", text, re.MULTILINE), (
            f"{name} must start from contents: read"
        )


# --- the MiniLocker pin ----------------------------------------------------------------------------------------------------------


def test_the_dependency_page_names_the_pin_in_code_and_how_to_move_it() -> None:
    from toolforge.sandbox._ml_path import PINNED_COMMIT

    page = (ROOT / "docs" / "DEPENDENCIES.md").read_text(encoding="utf-8")
    assert PINNED_COMMIT in page
    for needle in (
        "git -C third_party/minilocker",
        "PINNED_COMMIT",
        "docs/guide/03-minilocker-integration.md",
        "toolforge doctor",
    ):
        assert needle in page, f"docs/DEPENDENCIES.md does not mention {needle}"
