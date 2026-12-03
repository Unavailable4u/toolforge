"""The committed image pins agree with each other (P23, work item 6 and 7): `images/digests.json`, the Dockerfiles, the compose file, the
limitations line and the dependency page. Nothing here pulls an image or asks Docker anything.

The repository ships with every image `unpinned` (a digest is never invented: it is what Docker reports after a pull, and only the person
who runs `toolforge images pin` can obtain it). These tests accept that state and the pinned one, and fail on any mix of the two that the
files would contradict.
"""

from __future__ import annotations

from pathlib import Path

from toolforge import cli_images
from toolforge.cli_doctor import DoctorEnv, check_image_pins
from toolforge.config import load_settings

ROOT = Path(__file__).resolve().parent.parent


def entries() -> dict[str, cli_images.PinEntry]:
    return cli_images.load_digests((ROOT / cli_images.DIGESTS_FILE).read_text(encoding="utf-8"))


def test_every_image_in_the_dockerfiles_and_compose_is_listed_and_the_listing_has_no_extras() -> None:
    named = {use.reference.tagged for use in cli_images.scan_uses(ROOT)}
    assert named == set(entries())


def test_each_reference_is_digest_pinned_exactly_when_the_listing_says_pinned() -> None:
    listed = entries()
    for use in cli_images.scan_uses(ROOT):
        entry = listed[use.reference.tagged]
        where = f"{use.where}:{use.line}"
        if entry.pinned:
            assert use.reference.digest == entry.digest, (
                f"{where} is not named by the digest in {cli_images.DIGESTS_FILE}"
            )
        else:
            assert use.reference.digest is None, (
                f"{where} has a digest that {cli_images.DIGESTS_FILE} does not record"
            )
            assert entry.reason, f"{use.reference.tagged} is unpinned without a reason"


def test_the_limitations_line_is_the_one_the_listing_calls_for() -> None:
    text = (ROOT / cli_images.LIMITATIONS_FILE).read_text(encoding="utf-8")
    assert text.count(cli_images.LIMITS_START) == 1 and text.count(cli_images.LIMITS_END) == 1
    assert text == cli_images.refresh_limitations(text, entries().values()), (
        "docs/KNOWN_LIMITATIONS.md disagrees with images/digests.json: `toolforge images pin` rewrites the line"
    )
    assert "pinned by tag, not by digest" not in text.replace("\n", " ") or any(
        not e.pinned for e in entries().values()
    )


def test_the_dependency_page_lists_every_image() -> None:
    page = (ROOT / "docs" / "DEPENDENCIES.md").read_text(encoding="utf-8")
    for reference in entries():
        assert f"`{reference}`" in page, f"docs/DEPENDENCIES.md does not list {reference}"


def test_doctor_warns_exactly_when_something_is_still_a_tag() -> None:
    result = check_image_pins(DoctorEnv(settings=load_settings()))
    expected = "warn" if any(not e.pinned for e in entries().values()) else "ok"
    assert result.status == expected


def test_no_digest_in_the_repository_files_is_one_the_listing_lacks() -> None:
    known = {e.digest for e in entries().values() if e.digest}
    for use in cli_images.scan_uses(ROOT):
        assert use.reference.digest is None or use.reference.digest in known
