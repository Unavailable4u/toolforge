#!/usr/bin/env python3
"""Write a CycloneDX 1.5 SBOM of what ToolForge installs and pulls (P23, work item 5). Standard library only.

    python scripts/make_sbom.py --out runs/sbom.json [--root PATH]

The inventory is read from the committed files and nothing else: the hashed locks (`requirements.lock` for development,
`deploy/requirements.lock` for the control-plane image), `images/runtime/requirements.txt` for the runtime image, and
`images/digests.json` for the base images. No package is imported and no registry is asked, so it runs anywhere Python does and
describes the files in the checkout, which is what `pip install --require-hashes` and `docker build` install from.

* A Python package is one component, `pkg:pypi/<name>@<version>` with every published file hash the lock carries. A package in several
  files is one component with a `toolforge:used-by` property for each (`development`, `control-plane`, `runtime-image`). One that
  only `development` uses has the scope `excluded`: it is not part of what ships.
* A base image is a `container` component. A pinned image carries its digest as a SHA-256 hash and in its purl. An unpinned one has
  no version and no hash, and says `toolforge:pin = unpinned` with the reason from `images/digests.json`: the SBOM never invents a digest.
* The output is byte for byte the same for the same inputs. There is no clock: `metadata.timestamp` appears only when
  `SOURCE_DATE_EPOCH` is set, and `serialNumber` is derived from the content.

What it does not list: the operating-system packages inside a base image, and the build backend that `pip install` fetches to build
ToolForge itself (`docs/DEPENDENCIES.md`, "What the lock does not cover"). Proven by `tests/test_sbom.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (file, what installs from it)
PYTHON_INVENTORIES = (
    ("requirements.lock", "development"),
    ("deploy/requirements.lock", "control-plane"),
    ("images/runtime/requirements.txt", "runtime-image"),
)
DIGESTS = "images/digests.json"
SHIPPED = ("control-plane", "runtime-image")
SPEC_VERSION = "1.5"

ENTRY = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;\\]+)\s*(?:;\s*(?P<marker>[^\\]*?))?\s*\\?$"
)
HASH = re.compile(r"^\s+--hash=sha256:(?P<hex>[0-9a-f]{64})\s*\\?$")
VIA_ONE = re.compile(r"^\s+# via (?P<who>\S.*)$")
VIA_START = re.compile(r"^\s+# via\s*$")
VIA_ITEM = re.compile(r"^\s+#\s{3}(?P<who>\S.*)$")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


@dataclass(frozen=True)
class Pin:
    """One entry of a hashed requirements file: an exact version, every file hash, and what asked for it."""

    name: str
    version: str
    hashes: tuple[str, ...]
    via: tuple[str, ...]
    marker: str | None = None

    @property
    def direct(self) -> bool:
        """Asked for by `pyproject.toml` or by an `-r` input file, rather than only by another package in the file."""
        return any("pyproject.toml" in who or who.startswith("-r ") for who in self.via)


def normalise(name: str) -> str:
    """The name PyPI and the purl specification use: lower case, runs of `-`, `_` and `.` become one `-`."""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_requirements(content: str) -> list[Pin]:
    """The pins in a file written by `uv pip compile --generate-hashes`. A line it does not understand is an error, not a gap."""
    pins: list[Pin] = []
    current: dict | None = None
    rows = content.splitlines()
    index = 0

    def close() -> None:
        if current is not None:
            pins.append(
                Pin(
                    current["name"],
                    current["version"],
                    tuple(sorted(set(current["hashes"]))),
                    tuple(current["via"]),
                    current["marker"],
                )
            )

    while index < len(rows):
        row = rows[index]
        index += 1
        if not row.strip() or row.startswith("#"):
            continue
        entry = ENTRY.match(row)
        if entry:
            close()
            marker = entry["marker"].strip() if entry["marker"] else None
            current = {
                "name": entry["name"],
                "version": entry["version"],
                "hashes": [],
                "via": [],
                "marker": marker or None,
            }
            continue
        if current is None:
            raise ValueError(f"line {index} comes before any requirement")
        found = HASH.match(row)
        if found:
            current["hashes"].append(found["hex"])
            continue
        one = VIA_ONE.match(row)
        if one:
            current["via"].append(one["who"].strip())
            continue
        if VIA_START.match(row):
            while index < len(rows) and VIA_ITEM.match(rows[index]):
                current["via"].append(VIA_ITEM.match(rows[index])["who"].strip())  # type: ignore[index]
                index += 1
            continue
        raise ValueError(f"line {index} is not a requirement, a hash or a via comment")
    close()
    return pins


def oci_purl(reference: str, digest: str | None) -> str:
    """`pkg:oci/<name>[@sha256%3A<hex>]?repository_url=<registry/repo>&tag=<tag>` for a Docker Hub or other registry reference."""
    name, _, tag = reference.partition(":")
    first, _, rest = name.partition("/")
    if rest and ("." in first or first == "localhost"):
        registry, repo = first, rest
    else:
        registry, repo = "docker.io", name if rest else f"library/{name}"
    short = repo.rsplit("/", 1)[-1]
    version = f"@sha256%3A{digest.split(':', 1)[1]}" if digest else ""
    query = f"repository_url={registry}/{repo}" + (f"&tag={tag}" if tag else "")
    return f"pkg:oci/{short}{version}?{query}"


def _property(name: str, value: str) -> dict[str, str]:
    return {"name": name, "value": value}


def python_components(root: Path) -> list[dict]:
    """One component per (package, version), merged across the files that install it."""
    merged: dict[tuple[str, str], dict] = {}
    for relative, used_by in PYTHON_INVENTORIES:
        for pin in parse_requirements((root / relative).read_text(encoding="utf-8")):
            name = normalise(pin.name)
            item = merged.setdefault((name, pin.version), {"hashes": set(), "used_by": set()})
            item["hashes"].update(pin.hashes)
            item["used_by"].add(used_by)
    components = []
    for (name, version), item in merged.items():
        purl = f"pkg:pypi/{name}@{version}"
        components.append(
            {
                "type": "library",
                "bom-ref": purl,
                "name": name,
                "version": version,
                "purl": purl,
                "scope": "required" if item["used_by"] & set(SHIPPED) else "excluded",
                "hashes": [{"alg": "SHA-256", "content": digest} for digest in sorted(item["hashes"])],
                "properties": [_property("toolforge:used-by", who) for who in sorted(item["used_by"])],
            }
        )
    return components


def image_components(root: Path) -> list[dict]:
    """One `container` component per base image in `images/digests.json`."""
    data = json.loads((root / DIGESTS).read_text(encoding="utf-8"))
    components = []
    for row in data["images"]:
        reference, digest = row["reference"], row["digest"]
        if digest is not None and not DIGEST.fullmatch(digest):
            raise ValueError(f"{reference} has a digest that is not sha256:<64 hex digits>")
        purl = oci_purl(reference, digest)
        name, _, tag = reference.partition(":")
        component: dict = {
            "type": "container",
            "bom-ref": purl,
            "name": name,
            "purl": purl,
            "properties": [
                _property("toolforge:reference", reference),
                _property("toolforge:pin", "pinned" if digest else "unpinned"),
            ],
        }
        if tag:
            component["version"] = tag
        if digest:
            component["hashes"] = [{"alg": "SHA-256", "content": digest.split(":", 1)[1]}]
        else:
            component["properties"].append(_property("toolforge:pin-reason", str(row["reason"])))
        components.append(component)
    return components


def project_version(root: Path) -> str:
    return str(tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"])


def timestamp(epoch: str | None) -> str | None:
    """`SOURCE_DATE_EPOCH` as a UTC time, or None when it is unset or empty. A value that is not a whole number is an error."""
    if not epoch:
        return None
    if not epoch.isdigit():
        raise ValueError("SOURCE_DATE_EPOCH must be a whole number of seconds")
    return datetime.fromtimestamp(int(epoch), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_sbom(root: Path = ROOT, *, epoch: str | None = None) -> dict:
    """The SBOM as a dict. Same files, same epoch: same dict."""
    version = project_version(root)
    inputs = [relative for relative, _ in PYTHON_INVENTORIES] + [DIGESTS]
    metadata: dict = {
        "tools": {"components": [{"type": "application", "name": "toolforge scripts/make_sbom.py"}]},
        "component": {
            "type": "application",
            "bom-ref": "toolforge",
            "name": "toolforge",
            "version": version,
            "purl": f"pkg:pypi/toolforge@{version}",
        },
        "properties": [_property("toolforge:inputs", ", ".join(inputs))],
    }
    components = sorted(python_components(root) + image_components(root), key=lambda item: item["bom-ref"])
    refs = [item["bom-ref"] for item in components]
    if len(refs) != len(set(refs)):
        raise ValueError("two components have the same bom-ref")
    body = json.dumps({"metadata": metadata, "components": components}, sort_keys=True)
    serial = uuid.uuid5(
        uuid.NAMESPACE_URL, "toolforge-sbom:" + hashlib.sha256(body.encode("utf-8")).hexdigest()
    )
    stamp = timestamp(epoch)
    if stamp:
        metadata["timestamp"] = stamp
    return {
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "serialNumber": f"urn:uuid:{serial}",
        "version": 1,
        "metadata": metadata,
        "components": components,
    }


def render(bom: dict) -> str:
    return json.dumps(bom, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write a CycloneDX SBOM from the committed locks and image digests."
    )
    parser.add_argument("--out", help="the file to write (default: print to standard output)")
    parser.add_argument("--root", default=str(ROOT), help="the checkout to read (default: this one)")
    args = parser.parse_args(argv)
    try:
        bom = build_sbom(Path(args.root), epoch=os.environ.get("SOURCE_DATE_EPOCH"))
    except (OSError, ValueError, KeyError) as exc:
        print(f"make_sbom: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return 1
    content = render(bom)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
        print(f"wrote {args.out}: {len(bom['components'])} components", file=sys.stderr)
    else:
        sys.stdout.write(content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
