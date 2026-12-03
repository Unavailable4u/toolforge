"""The doctor's image pin check (P23): it reads files only, and warns for any base image named by tag alone."""

from __future__ import annotations

from pathlib import Path

from toolforge import cli_images
from toolforge.cli_doctor import CHECKS, DoctorEnv, check_image_pins, render, run_checks
from toolforge.config import load_settings

DIGEST = "@sha256:" + "d" * 64


def checkout(root: Path, *, runtime: str, deploy: str) -> Path:
    (root / "images" / "runtime").mkdir(parents=True)
    (root / "deploy").mkdir()
    (root / "images" / "runtime" / "Dockerfile").write_text(f"FROM {runtime}\n", encoding="utf-8")
    (root / "deploy" / "Dockerfile").write_text(f"FROM {deploy}\n", encoding="utf-8")
    (root / "images" / "digests.json").write_text(cli_images.dumps_digests([]), encoding="utf-8")
    return root


def env_for(root: Path | None) -> DoctorEnv:
    def no_docker() -> object:
        raise AssertionError("the pin check must not ask Docker anything")

    return DoctorEnv(settings=load_settings(), checkout=root, client_factory=no_docker)


def test_a_tag_only_image_is_a_warning_that_names_it_and_the_command_that_fixes_it(tmp_path: Path) -> None:
    root = checkout(tmp_path, runtime="python:3.12-slim", deploy=f"python:3.12-slim-bookworm{DIGEST}")
    result = check_image_pins(env_for(root))
    assert result.status == "warn" and "1 of 2" in result.message and "python:3.12-slim" in result.message
    assert "python:3.12-slim-bookworm" not in result.message
    assert "toolforge images pin" in (result.hint or "")


def test_all_images_pinned_is_ok(tmp_path: Path) -> None:
    root = checkout(
        tmp_path, runtime=f"python:3.12-slim{DIGEST}", deploy=f"python:3.12-slim-bookworm{DIGEST}"
    )
    result = check_image_pins(env_for(root))
    assert result.status == "ok" and "all 2" in result.message


def test_a_folder_that_is_not_a_checkout_is_skipped(tmp_path: Path) -> None:
    assert check_image_pins(env_for(tmp_path)).status == "skip"


def test_an_unreadable_reference_is_a_warning_not_a_crash(tmp_path: Path) -> None:
    root = checkout(tmp_path, runtime="-x", deploy="python:3.12")
    assert check_image_pins(env_for(root)).status == "warn"


def test_it_is_an_optional_check_in_the_list_and_prints_with_the_others(tmp_path: Path) -> None:
    check = next(item for item in CHECKS if item.name == "image pins")
    assert check.required is False
    root = checkout(tmp_path, runtime="python:3.12-slim", deploy="python:3.12-slim-bookworm")
    text = render(run_checks(env_for(root), [check]))
    assert "[WARN] image pins" in text and "hint: pin them once" in text
