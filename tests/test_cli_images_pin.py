"""`toolforge images pin` (P23, work item 6), with a stand-in for Docker: the argument lists, the refusals, what is written and what is not.

No test here pulls an image: `FakeDocker` answers the two commands `resolve_digest` sends and records them.
"""

from __future__ import annotations

import io
import json
import re
from datetime import date
from pathlib import Path

import pytest

from toolforge import cli, cli_images
from toolforge.cli_images import PinEntry, load_digests, parse_reference, pin_images, scan_uses
from toolforge.errors import ToolForgeError

DOCKERFILE_RUNTIME = "# runtime\nFROM python:3.12-slim\nRUN true\n"
DOCKERFILE_DEPLOY = "FROM python:3.12-slim-bookworm\nRUN true\n"
COMPOSE = """name: toolforge

x-control: &control
  image: toolforge-control:local
  restart: unless-stopped

services:
  docker-proxy:
    image: ${SOCKET_PROXY_IMAGE:-tecnativa/docker-socket-proxy:latest}
    restart: unless-stopped

  runtime-image:
    build:
      context: ./images/runtime
    image: toolforge-runtime:py312

  server:
    <<: *control
    image: ${FROM_ENV}

volumes:
  data:
"""
LIMITS = (
    "# Known limitations\n\n* **One.** Text.\n<!-- images-pin:start (note) -->\n* **Old.** Old text.\n<!-- images-pin:end -->\n"
    "* **Two.** Text.\n"
)
TODAY = date(2026, 12, 3)


def digest_of(name: str) -> str:
    return "sha256:" + f"{abs(hash(name)) % 16**8:08x}" * 8


class FakeDocker:
    """Answers `docker pull` and `docker image inspect` and records every argument list it was given."""

    def __init__(self, *, fail_pull: str | None = None, listing: dict[str, str] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.fail_pull = fail_pull
        self.listing = listing or {}
        self.counter = 0

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        tagged = argv[-1]
        if argv[:3] == ["docker", "pull", "--quiet"]:
            return (1, "") if tagged == self.fail_pull else (0, tagged + "\n")
        assert argv[:5] == ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}"], argv
        if tagged in self.listing:
            return 0, self.listing[tagged]
        name = tagged.split(":")[0]
        repo = name if "/" in name else name  # Docker lists an official image as `python@sha256:...`
        return 0, json.dumps([f"{repo}@{digest_of(tagged + str(self.counter))}"])


def make_checkout(root: Path) -> Path:
    for relative, content in {
        "images/runtime/Dockerfile": DOCKERFILE_RUNTIME,
        "deploy/Dockerfile": DOCKERFILE_DEPLOY,
        "docker-compose.yml": COMPOSE,
        "docs/KNOWN_LIMITATIONS.md": LIMITS,
    }.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    entries = [PinEntry(u.reference.tagged, None, None, "not yet") for u in scan_uses(root)]
    (root / "images" / "digests.json").write_text(cli_images.dumps_digests(entries), encoding="utf-8")
    return root


def snapshot(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def run_pin(root: Path, docker: FakeDocker, **kw) -> tuple[int, str]:
    out = io.StringIO()
    code = pin_images(
        root,
        capture=docker,
        which=kw.pop("which", lambda name: "/usr/bin/docker"),
        today=lambda: TODAY,
        out=out,
        **kw,
    )
    return code, out.getvalue()


# --- what is scanned ---------------------------------------------------------------------------------------------------------------


def test_the_scan_finds_pulled_images_and_skips_built_ones_stages_scratch_and_environment_images(
    tmp_path: Path,
) -> None:
    root = make_checkout(tmp_path)
    (root / "images" / "other").mkdir()
    (root / "images" / "other" / "Dockerfile").write_text(
        "from --platform=linux/amd64 golang:1.23 AS build\nFROM build AS again\nFROM scratch\nFROM alpine:3 AS final\n",
        encoding="utf-8",
    )
    found = [(u.where, u.line, u.reference.tagged) for u in scan_uses(root)]
    assert found == [
        ("images/other/Dockerfile", 1, "golang:1.23"),
        ("images/other/Dockerfile", 4, "alpine:3"),
        ("images/runtime/Dockerfile", 2, "python:3.12-slim"),
        ("deploy/Dockerfile", 1, "python:3.12-slim-bookworm"),
        ("docker-compose.yml", 9, "tecnativa/docker-socket-proxy:latest"),
    ]


def test_the_real_repository_names_four_images() -> None:
    assert sorted({u.reference.tagged for u in scan_uses(cli_images.repo_root())}) == [
        "python:3.12-slim",
        "python:3.12-slim-bookworm",
        "tecnativa/docker-socket-proxy:latest",
        "ubuntu:24.04",  # the optional desktop image (S05)
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "--rm",
        "-x",
        "Upper:tag",
        "a b",
        "a\tb",
        "a;b",
        "$(id)",
        "",
        "x:" + "y" * 200,
        "a@sha256:abc",
        "a:b:c",
        "a\nb",
    ],
)
def test_a_reference_that_could_be_an_option_or_a_shell_string_is_refused(bad: str) -> None:
    with pytest.raises(ToolForgeError) as excinfo:
        parse_reference(bad)
    assert excinfo.value.code == "bad_image_reference"


def test_a_reference_is_taken_apart_and_put_back() -> None:
    ref = parse_reference("tecnativa/docker-socket-proxy:latest@sha256:" + "a" * 64)
    assert (ref.name, ref.tag, ref.pinned) == ("tecnativa/docker-socket-proxy", "latest", True)
    assert ref.tagged == "tecnativa/docker-socket-proxy:latest" and str(ref).endswith("@sha256:" + "a" * 64)
    assert str(parse_reference("python")) == "python" and not parse_reference("python").pinned


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        ("images/runtime/Dockerfile", "FROM -x\n"),
        ("docker-compose.yml", 'services:\n  a:\n    image: "a b"\n'),
    ],
)
def test_a_bad_reference_in_a_file_stops_everything_before_docker_runs(
    tmp_path: Path, relative: str, content: str
) -> None:
    root = make_checkout(tmp_path)
    (root / relative).write_text(content, encoding="utf-8")
    before, docker = snapshot(root), FakeDocker()
    with pytest.raises(ToolForgeError) as excinfo:
        run_pin(root, docker)
    assert excinfo.value.code == "bad_image_reference" and docker.calls == [] and snapshot(root) == before


# --- pinning -----------------------------------------------------------------------------------------------------------------------


def test_pinning_sends_argument_lists_and_writes_every_file_that_must_agree(tmp_path: Path) -> None:
    root = make_checkout(tmp_path)
    docker = FakeDocker()
    code, text = run_pin(root, docker)
    assert code == 0 and "images/digests.json" in text
    keys = ["python:3.12-slim", "python:3.12-slim-bookworm", "tecnativa/docker-socket-proxy:latest"]
    assert docker.calls == [
        argv
        for key in keys
        for argv in (
            ["docker", "pull", "--quiet", key],
            ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", key],
        )
    ]
    entries = load_digests((root / "images" / "digests.json").read_text(encoding="utf-8"))
    assert sorted(entries) == keys and all(e.pinned and e.date == "2026-12-03" for e in entries.values())
    assert f"FROM python:3.12-slim@{entries['python:3.12-slim'].digest}\n" in (
        root / "images/runtime/Dockerfile"
    ).read_text(encoding="utf-8")
    assert f"FROM python:3.12-slim-bookworm@{entries['python:3.12-slim-bookworm'].digest}\n" in (
        root / "deploy/Dockerfile"
    ).read_text(encoding="utf-8")
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    proxy = entries["tecnativa/docker-socket-proxy:latest"].digest
    assert f"image: ${{SOCKET_PROXY_IMAGE:-tecnativa/docker-socket-proxy:latest@{proxy}}}\n" in compose
    assert "image: toolforge-runtime:py312" in compose and "image: ${FROM_ENV}" in compose
    limits = (root / "docs/KNOWN_LIMITATIONS.md").read_text(encoding="utf-8")
    assert cli_images.limitation_bullet(entries.values()) in limits and "Old text" not in limits
    assert (
        limits.startswith("# Known limitations")
        and "* **One.** Text." in limits
        and "* **Two.** Text." in limits
    )
    assert not [p for p in snapshot(root).values() if "\r" in p]


def test_a_second_run_changes_nothing_and_does_not_call_docker(tmp_path: Path) -> None:
    root = make_checkout(tmp_path)
    run_pin(root, FakeDocker())
    before, docker = snapshot(root), FakeDocker()
    code, _ = run_pin(root, docker, which=lambda name: None)  # not even the docker command is needed
    assert code == 0 and docker.calls == [] and snapshot(root) == before


def test_refresh_resolves_every_image_again_and_replaces_the_digest_without_doubling_it(
    tmp_path: Path,
) -> None:
    root = make_checkout(tmp_path)
    run_pin(root, FakeDocker())
    old = load_digests((root / "images" / "digests.json").read_text(encoding="utf-8"))
    docker = FakeDocker()
    docker.counter = 1
    code = pin_images(
        root,
        refresh=True,
        capture=docker,
        which=lambda n: "docker",
        today=lambda: date(2027, 1, 5),
        out=io.StringIO(),
    )
    new = load_digests((root / "images" / "digests.json").read_text(encoding="utf-8"))
    assert code == 0 and len(docker.calls) == 6
    assert all(new[k].digest != old[k].digest and new[k].date == "2027-01-05" for k in new)
    text = (root / "images/runtime/Dockerfile").read_text(encoding="utf-8")
    assert text.count("@sha256:") == 1 and new["python:3.12-slim"].digest in text


def test_one_image_that_cannot_be_pulled_means_nothing_is_written(tmp_path: Path) -> None:
    root = make_checkout(tmp_path)
    before = snapshot(root)
    with pytest.raises(ToolForgeError) as excinfo:
        run_pin(root, FakeDocker(fail_pull="tecnativa/docker-socket-proxy:latest"))
    assert excinfo.value.code == "pull_failed" and snapshot(root) == before


@pytest.mark.parametrize(
    ("listing", "code"),
    [
        ("[]", "no_repo_digest"),
        ("null", "no_repo_digest"),
        ("not json", "no_repo_digest"),
        (json.dumps(["other@sha256:" + "a" * 64]), "no_repo_digest"),
        (json.dumps(["python@sha256:abc"]), "no_repo_digest"),
        (json.dumps(["python@sha256:" + "a" * 64, "python@sha256:" + "b" * 64]), "ambiguous_digest"),
    ],
)
def test_a_digest_is_never_invented(tmp_path: Path, listing: str, code: str) -> None:
    root = make_checkout(tmp_path)
    before = snapshot(root)
    with pytest.raises(ToolForgeError) as excinfo:
        run_pin(root, FakeDocker(listing={"python:3.12-slim": listing}))
    assert excinfo.value.code == code and snapshot(root) == before


def test_docker_hub_spellings_of_the_same_repository_are_accepted(tmp_path: Path) -> None:
    good = "sha256:" + "c" * 64
    assert cli_images.repo_digests(json.dumps([f"docker.io/library/python@{good}"]), "python") == {good}
    assert cli_images.repo_digests(json.dumps([f"library/python@{good}"]), "python") == {good}
    assert cli_images.repo_digests(json.dumps([f"python@{good}"]), "docker.io/library/python") == {good}


def test_the_same_tag_pinned_to_two_digests_is_reported(tmp_path: Path) -> None:
    root = make_checkout(tmp_path)
    run_pin(root, FakeDocker())
    path = root / "deploy" / "Dockerfile"
    path.write_text("FROM python:3.12-slim@sha256:" + "f" * 64 + "\n", encoding="utf-8")
    with pytest.raises(ToolForgeError) as excinfo:
        run_pin(root, FakeDocker())
    assert excinfo.value.code == "inconsistent_digest"


def test_a_missing_docker_command_a_non_checkout_and_missing_markers_are_explained_before_any_pull(
    tmp_path: Path,
) -> None:
    root = make_checkout(tmp_path / "a")
    docker = FakeDocker()
    with pytest.raises(ToolForgeError) as excinfo:
        run_pin(root, docker, which=lambda name: None)
    assert excinfo.value.code == "no_docker_cli" and docker.calls == []
    with pytest.raises(ToolForgeError) as excinfo:
        run_pin(tmp_path / "empty", docker)
    assert excinfo.value.code == "no_checkout"
    (root / "docs/KNOWN_LIMITATIONS.md").write_text("* **One.** Text.\n", encoding="utf-8")
    with pytest.raises(ToolForgeError) as excinfo:
        run_pin(root, docker)
    assert excinfo.value.code == "no_limitations_markers" and docker.calls == []


# --- the file and the line that describe the pins ----------------------------------------------------------------------------------

GOOD = {
    "schema": 1,
    "images": [
        {
            "reference": "a:1",
            "status": "pinned",
            "digest": "sha256:" + "a" * 64,
            "date": "2026-12-03",
            "reason": None,
        },
        {"reference": "b:2", "status": "unpinned", "digest": None, "date": None, "reason": "not yet"},
    ],
}


def mutated(edit) -> str:
    data = json.loads(json.dumps(GOOD))
    edit(data)
    return json.dumps(data)


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        mutated(lambda d: d.update(schema=2)),
        mutated(lambda d: d["images"][0].pop("date")),
        mutated(lambda d: d["images"][0].update(digest=None)),
        mutated(lambda d: d["images"][0].update(digest="sha256:abc")),
        mutated(lambda d: d["images"][0].update(date="yesterday")),
        mutated(lambda d: d["images"][0].update(reason="why")),
        mutated(lambda d: d["images"][1].update(reason="")),
        mutated(lambda d: d["images"][1].update(digest="sha256:" + "a" * 64)),
        mutated(lambda d: d["images"][1].update(status="maybe")),
        mutated(lambda d: d["images"][1].update(reference="a:1")),
        mutated(lambda d: d["images"][1].update(reference="b:2@sha256:" + "a" * 64)),
    ],
)
def test_a_digests_file_that_breaks_the_format_is_refused(content: str) -> None:
    with pytest.raises(ToolForgeError) as excinfo:
        load_digests(content)
    assert excinfo.value.code == "bad_digests_file"


def test_the_digests_file_round_trips_to_the_same_bytes() -> None:
    entries = load_digests(json.dumps(GOOD))
    text = cli_images.dumps_digests(entries.values())
    assert text.endswith("}\n") and load_digests(text) == entries
    assert cli_images.dumps_digests(reversed(list(entries.values()))) == text


BULLET = re.compile(r"^\* \*\*[^*\n]+\.\*\* \S[^\n]*$")


@pytest.mark.parametrize(
    ("entries", "title", "needle"),
    [
        (
            [PinEntry("a:1", None, None, "x"), PinEntry("b:2", None, None, "x")],
            "pinned by tag, not by digest",
            "all 2 base images",
        ),
        (
            [PinEntry("a:1", "sha256:" + "a" * 64, "2026-12-03"), PinEntry("b:2", None, None, "x")],
            "Some container images",
            "1 of 2",
        ),
        (
            [
                PinEntry("a:1", "sha256:" + "a" * 64, "2026-11-01"),
                PinEntry("b:2", "sha256:" + "b" * 64, "2026-12-03"),
            ],
            "pinned by digest",
            "2026-12-03",
        ),
    ],
)
def test_the_limitations_bullet_says_what_the_digests_file_says_in_the_format_the_website_parses(
    entries: list[PinEntry], title: str, needle: str
) -> None:
    line = cli_images.limitation_bullet(entries)
    assert BULLET.match(line) and title in line and needle in line and "\n" not in line
    body = line.split("** ", 1)[1]
    assert 1 <= len(re.findall(r"[^.!?]+[.!?](?:\s|$)", body)) <= 3
    assert not re.search(r"\b\d+(\.\d+)?\s?%", line)


# --- the command line --------------------------------------------------------------------------------------------------------------


def test_the_pin_command_is_registered_and_passes_its_options_on(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[object, bool]] = []
    monkeypatch.setattr(
        cli_images, "pin_images", lambda root=None, *, refresh=False: seen.append((root, refresh)) or 0
    )
    assert (
        cli.main(["images", "pin"]) == 0
        and cli.main(["images", "pin", "--refresh", "--root", "somewhere"]) == 0
    )
    assert seen == [(None, False), (Path("somewhere"), True)]


def test_a_folder_that_is_not_a_checkout_is_a_clean_error_with_exit_code_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["images", "pin", "--root", str(tmp_path)]) == 1
    assert "no_checkout" in capsys.readouterr().err
