"""`toolforge images` (P14a, P23): build the runtime image that tool sandboxes run in, and pin base images by digest.

A thin wrapper over `docker build`. It builds `images/runtime/Dockerfile` (a checkout of this repository carries the folder; a copy of
the package without it is told so) and tags the result `toolforge-runtime:py312`, the default `TOOLFORGE_RUNTIME_IMAGE`. Docker is
started with an argument list, never a shell string, and the tag is checked first, so nothing a person types can become an option.
`--context images/desktop --tag toolforge-desktop:py312` builds the second image, for screen plans (S05, docs/screen-plans.md).

The image is local only: it is not on any registry, so a sandbox cannot pull it and `toolforge doctor` says to build it. Building is
the one step that needs the network (the base image and the pinned wheels); running tools never does.

Proven by `tests/test_cli_images.py` (the command line, the refusals, the exit code and the digest line, with a stand-in for Docker)
and `tests/docker/test_runtime_image.py` (a real build).

`toolforge images pin` (P23) is the other half of the supply-chain work: it resolves every base image the repository's Dockerfiles and
compose file name (`python:3.12-slim`, the socket proxy) to a digest, writes the result to `images/digests.json`, rewrites those files to
`image:tag@sha256:...` and refreshes the limitations line that says what is pinned. Docker is started with argument lists, never a shell,
and a reference is checked against `REFERENCE` before it reaches Docker, so a Dockerfile edited to say `FROM --rm` or `FROM "a b"` is
refused rather than passed on. Nothing is written unless every image resolved, and no digest is ever typed in by hand or guessed: it is
what Docker reports after a pull. Proven by `tests/test_cli_images_pin.py` (a stand-in for Docker) and `tests/test_image_pins.py` (the
committed files agree with each other).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from toolforge.config import RUNTIME_IMAGE, load_settings
from toolforge.errors import ToolForgeError, brief

# `name[:tag]` with an optional registry path; a leading dash or a space never matches, so a tag cannot be read as an option.
TAG = re.compile(r"[a-z0-9][a-z0-9._/-]{0,100}(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?")

Run = Callable[[list[str]], int]
Inspect = Callable[[str], "str | None"]
Capture = Callable[[list[str]], "tuple[int, str]"]  # (exit code, what Docker printed on stdout)


def default_context() -> Path:
    """`images/runtime/` of the checkout this package was installed from (an editable install, or running from the repository)."""
    return Path(__file__).resolve().parents[2] / "images" / "runtime"


def build_command(tag: str, context: Path, *, no_cache: bool = False) -> list[str]:
    """The `docker build` argument list. `tag` must already have been checked with `TAG`."""
    command = ["docker", "build", "--tag", tag, "--file", str(context / "Dockerfile")]
    if no_cache:
        command.append("--no-cache")
    command.append(str(context))
    return command


def _run(argv: list[str]) -> int:
    return subprocess.run(argv, check=False).returncode  # noqa: S603 (argument list built by ToolForge, no shell)


def _inspect(tag: str) -> str | None:
    """The image id Docker reports for `tag` (`sha256:...`), or None when it cannot be read."""
    try:
        done = subprocess.run(  # noqa: S603 (fixed docker arguments and the operator's image tag, no shell)
            ["docker", "image", "inspect", "--format", "{{.Id}}", tag],  # noqa: S607 (the operator's own docker, found on PATH)
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    out = done.stdout.strip()
    return out if done.returncode == 0 and out.startswith("sha256:") else None


def build_image(
    tag: str = RUNTIME_IMAGE,
    *,
    context: Path | None = None,
    no_cache: bool = False,
    configured: str | None = None,
    setting: str = "TOOLFORGE_RUNTIME_IMAGE",
    run: Run = _run,
    inspect: Inspect = _inspect,
    which: Callable[[str], str | None] | None = None,
    out=None,
) -> int:
    """Build the runtime image and print what was built. Returns Docker's exit code (0 on success)."""
    out = out if out is not None else sys.stdout
    if not TAG.fullmatch(tag):
        raise ToolForgeError(
            f"{tag[:60]!r} is not a usable image tag",
            code="bad_image_tag",
            hint="use lower-case letters, digits, '.', '_', '-' and '/', then an optional :tag, for example toolforge-runtime:py312",
        )
    folder = context if context is not None else default_context()
    if not (folder / "Dockerfile").is_file():
        raise ToolForgeError(
            f"there is no Dockerfile in {folder}",
            code="no_dockerfile",
            hint="run this from a checkout of the repository (it holds images/runtime/), or name the folder with --context",
        )
    if (which if which is not None else shutil.which)("docker") is None:
        raise ToolForgeError(
            "the docker command was not found",
            code="no_docker_cli",
            hint="install Docker (on Windows, Docker Desktop with WSL2 integration) and run `toolforge doctor`",
        )
    code = run(build_command(tag, folder, no_cache=no_cache))
    if code != 0:
        print(
            f"docker build failed (exit code {code}); the lines above say why. Building needs the network once: "
            "the base image and the pinned wheels are downloaded.",
            file=sys.stderr,
        )
        return code
    image_id = inspect(tag)
    print(f"built {tag} ({image_id[:19] if image_id else 'digest not read'})", file=out)
    if configured is not None and configured != tag:
        print(
            f"note: {setting} is {configured}, so sandboxes do not use this image yet; set {setting}={tag} to use it",
            file=out,
        )
    print("next: run `toolforge doctor` to check it", file=out)
    return 0


# --- pinning base images by digest (P23) --------------------------------------------------------------------------------------------

DIGESTS_FILE = "images/digests.json"
LIMITATIONS_FILE = "docs/KNOWN_LIMITATIONS.md"
COMPOSE_FILE = "docker-compose.yml"
LIMITS_START = "<!-- images-pin:start"
LIMITS_END = "<!-- images-pin:end -->"
UNPINNED_REASON = (
    "not resolved yet: run `toolforge images pin` (needs Docker and the network), then commit the result"
)

IMAGE_NAME = r"[a-z0-9][a-z0-9._/-]{0,100}"
IMAGE_TAG = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# `name`, `name:tag`, `name@sha256:...` or `name:tag@sha256:...`. A leading dash, a space, a quote or a shell character never matches, so
# a reference read from a file cannot become an option or a command when it is handed to Docker. A registry with a port is not accepted.
REFERENCE = re.compile(
    rf"(?P<name>{IMAGE_NAME})(?::(?P<tag>{IMAGE_TAG}))?(?:@(?P<digest>sha256:[0-9a-f]{{64}}))?"
)
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
COMPOSE_DEFAULT = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*:?-(?P<default>[^}]*)\}")
_FROM = re.compile(r"^\s*FROM\s+(?P<rest>\S.*?)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class ImageReference:
    """One image reference, taken apart. `tagged` is the form a person writes before pinning, and the key in `images/digests.json`."""

    name: str
    tag: str | None = None
    digest: str | None = None

    @property
    def tagged(self) -> str:
        return f"{self.name}:{self.tag}" if self.tag else self.name

    @property
    def pinned(self) -> bool:
        return self.digest is not None

    def __str__(self) -> str:
        return f"{self.tagged}@{self.digest}" if self.digest else self.tagged


def parse_reference(value: str) -> ImageReference:
    """The reference in `value`, or a `bad_image_reference` error. Whitespace, a leading dash and anything outside `REFERENCE` is refused."""
    match = REFERENCE.fullmatch(value)
    if match is None:
        raise ToolForgeError(
            f"{brief(value, 60)!r} is not a usable image reference",
            code="bad_image_reference",
            hint="use lower-case letters, digits, '.', '_', '-' and '/', then an optional :tag and an optional @sha256:<64 hex digits>",
        )
    return ImageReference(match["name"], match["tag"], match["digest"])


@dataclass(frozen=True)
class ImageUse:
    """Where a repository file names an image: the file (relative, with `/`), the 1-based line, the reference and how it was written."""

    where: str
    line: int
    reference: ImageReference
    written: str


def _bad_use(where: str, line: int, token: str) -> ToolForgeError:
    return ToolForgeError(
        f"{where} line {line} names {brief(token, 60)!r}, which is not a usable image reference",
        code="bad_image_reference",
        hint="a FROM line or compose image must read name, name:tag or name:tag@sha256:<digest>; a build argument or a space cannot be pinned",
    )


def _dockerfile_uses(content: str, where: str) -> list[ImageUse]:
    uses: list[ImageUse] = []
    stages: set[str] = set()
    for number, row in enumerate(content.splitlines(), start=1):
        match = _FROM.match(row)
        if match is None:
            continue
        words = [word for word in match["rest"].split() if not word.startswith("--")]
        if not words:
            continue
        image = words[0]
        earlier = image in stages
        if len(words) >= 3 and words[1].upper() == "AS":
            stages.add(words[2])
        if earlier or image.lower() == "scratch":
            continue
        try:
            reference = parse_reference(image)
        except ToolForgeError as exc:
            raise _bad_use(where, number, image) from exc
        uses.append(ImageUse(where, number, reference, image))
    return uses


def _compose_uses(content: str, where: str) -> list[ImageUse]:
    """Images the compose file pulls: a service with a `build:` makes its own image, and the `x-control` anchor is not a service."""
    uses: list[ImageUse] = []
    in_services = False
    service: list[tuple[int, str]] = []

    def finish() -> None:
        if any(re.match(r"^ {4}build:", row) for _, row in service):
            return
        for number, row in service:
            match = re.match(r"^ {4}image:\s*(?P<value>.+?)\s*$", row)
            if match is None:
                continue
            value = match["value"].split(" #")[0].strip().strip("\"'")
            default = COMPOSE_DEFAULT.fullmatch(value)
            if default is None and "$" in value:
                continue  # an image taken wholly from the environment has nothing to pin here
            token = default["default"] if default else value
            try:
                reference = parse_reference(token)
            except ToolForgeError as exc:
                raise _bad_use(where, number, token) from exc
            uses.append(ImageUse(where, number, reference, token))

    for number, row in enumerate(content.splitlines(), start=1):
        if re.match(r"^\S", row) and not row.startswith("#"):
            if in_services:
                finish()
                service = []
            in_services = row.startswith("services:")
            continue
        if not in_services:
            continue
        if re.match(r"^ {2}\S", row):
            finish()
            service = []
        service.append((number, row))
    if in_services:
        finish()
    return uses


def repo_root() -> Path:
    """The checkout this package was installed from (an editable install, or running from the repository)."""
    return Path(__file__).resolve().parents[2]


def image_files(root: Path) -> list[Path]:
    """The files that name base images: every `images/*/Dockerfile`, `deploy/Dockerfile` and `docker-compose.yml`, in a fixed order."""
    found = sorted(root.glob("images/*/Dockerfile"))
    found += [root / "deploy" / "Dockerfile", root / COMPOSE_FILE]
    return [path for path in found if path.is_file()]


def scan_uses(root: Path) -> list[ImageUse]:
    """Every image reference the repository's Dockerfiles and compose file pull, in file order."""
    uses: list[ImageUse] = []
    for path in image_files(root):
        where = path.relative_to(root).as_posix()
        content = path.read_text(encoding="utf-8")
        uses += (
            _compose_uses(content, where) if path.name == COMPOSE_FILE else _dockerfile_uses(content, where)
        )
    return uses


@dataclass(frozen=True)
class PinEntry:
    """A row of `images/digests.json`: a tag-form reference and either its digest and the day it was resolved, or why it has none."""

    reference: str
    digest: str | None = None
    date: str | None = None
    reason: str | None = None

    @property
    def pinned(self) -> bool:
        return self.digest is not None

    def as_json(self) -> dict[str, str | None]:
        return {
            "reference": self.reference,
            "status": "pinned" if self.pinned else "unpinned",
            "digest": self.digest,
            "date": self.date,
            "reason": self.reason,
        }


def _bad_digests(why: str) -> ToolForgeError:
    return ToolForgeError(
        f"{DIGESTS_FILE} is not valid: {why}",
        code="bad_digests_file",
        hint="restore it with git, or run `toolforge images pin` from a checkout; never edit a digest by hand",
    )


def load_digests(content: str) -> dict[str, PinEntry]:
    """Parse and check `images/digests.json`. A pinned row has a digest and a date and no reason; an unpinned row has only a reason."""
    try:
        data = json.loads(content)
    except ValueError as exc:
        raise _bad_digests("it is not JSON") from exc
    if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("images"), list):
        raise _bad_digests("expected an object with schema 1 and a list `images`")
    entries: dict[str, PinEntry] = {}
    for row in data["images"]:
        keys = {"reference", "status", "digest", "date", "reason"}
        if not isinstance(row, dict) or set(row) != keys:
            raise _bad_digests(f"every image needs exactly the keys {sorted(keys)}")
        reference = row["reference"]
        if not isinstance(reference, str) or parse_reference(reference).digest is not None:
            raise _bad_digests("`reference` must be the tag form, without a digest")
        if reference in entries:
            raise _bad_digests(f"{brief(reference, 60)} is listed twice")
        if row["status"] == "pinned":
            if not (isinstance(row["digest"], str) and DIGEST.fullmatch(row["digest"])):
                raise _bad_digests(f"{brief(reference, 60)} is pinned without a sha256 digest")
            if (
                not (isinstance(row["date"], str) and DATE.fullmatch(row["date"]))
                or row["reason"] is not None
            ):
                raise _bad_digests(f"{brief(reference, 60)} needs a YYYY-MM-DD date and no reason")
            entries[reference] = PinEntry(reference, row["digest"], row["date"])
        elif row["status"] == "unpinned":
            note = row["reason"]
            if row["digest"] is not None or row["date"] is not None:
                raise _bad_digests(f"{brief(reference, 60)} is unpinned but has a digest or a date")
            if not isinstance(note, str) or not note.strip() or len(note) > 300:
                raise _bad_digests(f"{brief(reference, 60)} is unpinned without a reason")
            entries[reference] = PinEntry(reference, None, None, note)
        else:
            raise _bad_digests(f"{brief(reference, 60)} has a status that is neither pinned nor unpinned")
    return entries


def dumps_digests(entries: Iterable[PinEntry]) -> str:
    """The file's text: sorted by reference, two-space indent, one trailing newline, so the same entries are the same bytes."""
    rows = [entry.as_json() for entry in sorted(entries, key=lambda entry: entry.reference)]
    return json.dumps({"schema": 1, "images": rows}, indent=2, ensure_ascii=True) + "\n"


def limitation_bullet(entries: Iterable[PinEntry]) -> str:
    """The `docs/KNOWN_LIMITATIONS.md` bullet that says what `images/digests.json` says (`tests/test_image_pins.py` checks they agree)."""
    rows = sorted(entries, key=lambda entry: entry.reference)
    loose = [entry for entry in rows if not entry.pinned]
    if not loose:
        newest = max(entry.date or "" for entry in rows)
        return (
            "* **Container images are pinned by digest, which also freezes them.** "
            f"`{DIGESTS_FILE}` names the digest of each of the {len(rows)} base images, last resolved on {newest}. "
            "A pinned base image gets no security update until someone runs `toolforge images pin --refresh` and the tests pass again."
        )
    names = ", ".join(f"`{entry.reference}`" for entry in loose)
    if len(loose) == len(rows):
        title = "Container images are pinned by tag, not by digest."
        count = f"all {len(rows)} base images"
    else:
        title = "Some container images are pinned by tag, not by digest."
        count = f"{len(loose)} of {len(rows)} base images"
    return (
        f"* **{title}** `{DIGESTS_FILE}` lists {count} as unpinned ({names}), so a rebuild can pick up a newer base image. "
        "`toolforge images pin` resolves the digests once, needs Docker and the network, and its result is committed."
    )


def _limit_markers(content: str) -> tuple[int, int]:
    """Where the `images-pin` block starts and ends in the limitations file, or an error: without them the line would drift."""
    start = content.find(LIMITS_START)
    end = content.find(LIMITS_END)
    if start < 0 or end < start:
        raise ToolForgeError(
            f"{LIMITATIONS_FILE} has no images-pin markers around its container images line",
            code="no_limitations_markers",
            hint="restore the file from git; the markers are `<!-- images-pin:start ... -->` and `<!-- images-pin:end -->`",
        )
    return start, end


def refresh_limitations(content: str, entries: Iterable[PinEntry]) -> str:
    """`content` with the bullet between the `images-pin` markers replaced by the one `entries` call for."""
    start, end = _limit_markers(content)
    head_end = content.index("\n", start) + 1
    return content[:head_end] + limitation_bullet(entries) + "\n" + content[end:]


def _normal(name: str) -> str:
    for prefix in ("index.docker.io/", "docker.io/"):
        if name.startswith(prefix):
            name = name[len(prefix) :]
    return name[len("library/") :] if name.startswith("library/") else name


def repo_digests(listing: str, name: str) -> set[str]:
    """The digests in Docker's `RepoDigests` JSON (`["python@sha256:..."]`) that belong to the repository `name`."""
    try:
        items = json.loads(listing)
    except ValueError:
        return set()
    found: set[str] = set()
    for item in items if isinstance(items, list) else []:
        repo, _, digest = str(item).partition("@")
        if DIGEST.fullmatch(digest) and _normal(repo) == _normal(name):
            found.add(digest)
    return found


def _capture(argv: list[str]) -> tuple[int, str]:
    """Run Docker and return (exit code, stdout). Its stderr goes to the terminal, so a failed pull explains itself."""
    try:
        done = subprocess.run(  # noqa: S603 (argument list of fixed words and a reference checked by parse_reference, no shell)
            argv, check=False, stdout=subprocess.PIPE, encoding="utf-8", errors="replace", timeout=900
        )
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return done.returncode, done.stdout


def resolve_digest(reference: ImageReference, capture: Capture = _capture) -> str:
    """Pull `reference` and return the digest Docker reports for it. For a multi-platform image that is the index digest, so the pin
    holds on every architecture. Never invents one: if Docker reports none for this repository, or two, it is an error."""
    tagged = reference.tagged
    code, _ = capture(["docker", "pull", "--quiet", tagged])
    if code != 0:
        raise ToolForgeError(
            f"docker could not pull {tagged}",
            code="pull_failed",
            hint="the lines above say why; pinning needs the network and a reachable registry",
        )
    code, listing = capture(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", tagged])
    found = repo_digests(listing, reference.name) if code == 0 else set()
    if len(found) != 1:
        raise ToolForgeError(
            f"docker reported {len(found)} digests for {tagged}, so none was written",
            code="no_repo_digest" if not found else "ambiguous_digest",
            hint="an image with no registry digest (built or loaded locally) cannot be pinned; pull it from a registry",
        )
    return next(iter(found))


def _utc_today() -> date:
    return datetime.now(UTC).date()


def pin_images(
    root: Path | None = None,
    *,
    refresh: bool = False,
    capture: Capture = _capture,
    which: Callable[[str], str | None] | None = None,
    today: Callable[[], date] = _utc_today,
    out=None,
) -> int:
    """Resolve each base image to a digest and write the result everywhere it must agree. Writes nothing unless all of them resolved.

    Without `refresh` only an image that some file still names by tag is resolved; with it every image is looked up again from its tag.
    """
    out = out if out is not None else sys.stdout
    folder = root if root is not None else repo_root()
    if not (folder / "images").is_dir() or not (folder / "docs").is_dir():
        raise ToolForgeError(
            "this is not a ToolForge checkout (no images/ or docs/ folder)",
            code="no_checkout",
            hint="run `toolforge images pin` from a clone of the repository, installed with `pip install --no-deps -e .`",
        )
    uses = scan_uses(folder)  # refuses a bad reference before any command runs
    if not uses:
        raise ToolForgeError(
            "no image references were found in the Dockerfiles or the compose file", code="no_images"
        )
    groups: dict[str, list[ImageUse]] = {}
    for use in uses:
        groups.setdefault(use.reference.tagged, []).append(use)
    digests_path = folder / DIGESTS_FILE
    existing = load_digests(digests_path.read_text(encoding="utf-8")) if digests_path.is_file() else {}
    limits_path = folder / LIMITATIONS_FILE
    limits_old = limits_path.read_text(encoding="utf-8") if limits_path.is_file() else None
    if limits_old is not None:
        _limit_markers(limits_old)  # fails now, before any pull, if the markers are gone
    need = [key for key, items in groups.items() if refresh or any(not use.reference.pinned for use in items)]
    if need and (which if which is not None else shutil.which)("docker") is None:
        raise ToolForgeError(
            "the docker command was not found",
            code="no_docker_cli",
            hint="install Docker (on Windows, Docker Desktop with WSL2 integration) and run `toolforge doctor`",
        )
    final: dict[str, str] = {}
    for key, items in groups.items():
        if key in need:
            final[key] = resolve_digest(parse_reference(key), capture)
            continue
        have = {use.reference.digest for use in items}
        if len(have) != 1:
            raise ToolForgeError(
                f"{key} is pinned to different digests in different files",
                code="inconsistent_digest",
                hint="run `toolforge images pin --refresh` to resolve it once and write the same digest everywhere",
            )
        final[key] = str(next(iter(have)))
    day = today().isoformat()
    entries = []
    for key in sorted(final):
        old = existing.get(key)
        kept = old is not None and old.digest == final[key] and key not in need
        entries.append(PinEntry(key, final[key], old.date if kept and old and old.date else day))
    changes: dict[Path, str] = {digests_path: dumps_digests(entries)}
    by_file: dict[str, list[ImageUse]] = {}
    for use in uses:
        by_file.setdefault(use.where, []).append(use)
    for where, items in by_file.items():
        path = folder / where
        rows = path.read_text(encoding="utf-8").split("\n")
        for use in items:
            target = f"{use.reference.tagged}@{final[use.reference.tagged]}"
            rows[use.line - 1] = rows[use.line - 1].replace(use.written, target, 1)
        changes[path] = "\n".join(rows)
    if limits_old is not None:
        changes[limits_path] = refresh_limitations(limits_old, entries)
    for path, content in changes.items():
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            path.write_text(content, encoding="utf-8", newline="\n")
    for entry in entries:
        print(f"{entry.reference}: {entry.digest}", file=out)
    print(
        f"wrote {DIGESTS_FILE}, the Dockerfiles, {COMPOSE_FILE} and {LIMITATIONS_FILE}. next: review `git diff`, run `toolforge images build`, "
        "`pytest -m docker` and `python scripts/compose_smoke.py` before trusting the digests, then commit them together.",
        file=out,
    )
    return 0


def configured_for(context: Path | None, runtime_image: str, desktop_image: str) -> str:
    """The setting that should name the tag just built: the desktop image for `images/desktop` (S05), else the runtime image."""
    return desktop_image if context is not None and context.resolve().name == "desktop" else runtime_image


def _cmd_build(args: argparse.Namespace) -> int:
    settings = load_settings()
    context = Path(args.context) if args.context else None
    desktop = context is not None and context.resolve().name == "desktop"
    return build_image(
        args.tag,
        context=context,
        no_cache=args.no_cache,
        configured=configured_for(context, settings.runtime_image, settings.desktop_image),
        setting="TOOLFORGE_DESKTOP_IMAGE" if desktop else "TOOLFORGE_RUNTIME_IMAGE",
    )


def _cmd_pin(args: argparse.Namespace) -> int:
    return pin_images(Path(args.root) if args.root else None, refresh=args.refresh)


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "images",
        help="build the runtime image tool sandboxes run in, and pin base images by digest",
        description="The runtime image: python:3.12-slim plus a fixed set of pinned libraries (docs/runtime-image.md).",
    )
    sub = parser.add_subparsers(dest="images_command", metavar="<action>", required=True)
    build = sub.add_parser(
        "build",
        help=f"build {RUNTIME_IMAGE} from images/runtime/ (needs the network once)",
        description="A thin wrapper over `docker build`. The image stays on this machine; nothing is pushed.",
    )
    build.add_argument("--tag", default=RUNTIME_IMAGE, help=f"image name and tag (default {RUNTIME_IMAGE})")
    build.add_argument(
        "--context", help="folder with the Dockerfile (default: images/runtime/ of this checkout)"
    )
    build.add_argument("--no-cache", action="store_true", help="rebuild every layer")
    build.set_defaults(handler=_cmd_build)
    pin = sub.add_parser(
        "pin",
        help=f"resolve the base images to digests and write {DIGESTS_FILE} (needs Docker and the network)",
        description=(
            "Pulls each base image the Dockerfiles and docker-compose.yml name, reads the digest Docker reports, and rewrites those files "
            f"to name image:tag@sha256:<digest>. Also writes {DIGESTS_FILE} and the container images line of {LIMITATIONS_FILE}. "
            "Nothing is written unless every image resolved."
        ),
    )
    pin.add_argument(
        "--refresh",
        action="store_true",
        help="look every image up again from its tag, even one that is already pinned",
    )
    pin.add_argument("--root", help="the checkout to pin (default: the one this package was installed from)")
    pin.set_defaults(handler=_cmd_pin)


__all__ = [
    "DIGESTS_FILE",
    "TAG",
    "build_command",
    "build_image",
    "configured_for",
    "default_context",
    "dumps_digests",
    "limitation_bullet",
    "load_digests",
    "parse_reference",
    "pin_images",
    "refresh_limitations",
    "register",
    "repo_root",
    "resolve_digest",
    "scan_uses",
]

if __name__ == "__main__":  # pragma: no cover
    sys.exit("run this through the `toolforge` command")
