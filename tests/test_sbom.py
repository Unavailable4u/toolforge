"""`scripts/make_sbom.py` (P23, work item 5): the structure of the CycloneDX file, that it is built from the committed files only, and that
the same files give the same bytes."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("make_sbom", ROOT / "scripts" / "make_sbom.py")
assert SPEC and SPEC.loader
sbom = importlib.util.module_from_spec(SPEC)
sys.modules["make_sbom"] = sbom
SPEC.loader.exec_module(sbom)

H1, H2, H3 = "1" * 64, "2" * 64, "3" * 64
DIGEST = "sha256:" + "ab" * 32


def make_tree(root: Path, *, pinned: bool = True) -> Path:
    (root / "deploy").mkdir(parents=True)
    (root / "images" / "runtime").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[project]\nname = "toolforge"\nversion = "9.9.9"\n', encoding="utf-8"
    )
    (root / "requirements.lock").write_text(
        f"# header\nSome_Pkg==1.0 \\\n    --hash=sha256:{H1} \\\n    --hash=sha256:{H2}\n    # via toolforge (pyproject.toml)\n"
        f"devtool==3.0 \\\n    --hash=sha256:{H3}\n    # via toolforge (pyproject.toml)\n",
        encoding="utf-8",
    )
    (root / "deploy" / "requirements.lock").write_text(
        f"Some_Pkg==1.0 \\\n    --hash=sha256:{H1}\n    # via toolforge (pyproject.toml)\n", encoding="utf-8"
    )
    (root / "images" / "runtime" / "requirements.txt").write_text(
        f"some-pkg==1.0 \\\n    --hash=sha256:{H2}\n    # via -r images/runtime/requirements.in\n",
        encoding="utf-8",
    )
    rows = [
        {
            "reference": "python:3.12-slim",
            "status": "pinned",
            "digest": DIGEST,
            "date": "2026-12-03",
            "reason": None,
        }
        if pinned
        else {
            "reference": "python:3.12-slim",
            "status": "unpinned",
            "digest": None,
            "date": None,
            "reason": "not yet",
        },
        {
            "reference": "ghcr.io/acme/tool:1",
            "status": "unpinned",
            "digest": None,
            "date": None,
            "reason": "not yet",
        },
    ]
    (root / "images" / "digests.json").write_text(json.dumps({"schema": 1, "images": rows}), encoding="utf-8")
    return root


def components(bom: dict) -> dict[str, dict]:
    return {item["bom-ref"]: item for item in bom["components"]}


def test_a_package_in_several_files_is_one_component_with_every_hash_and_every_user(tmp_path: Path) -> None:
    bom = sbom.build_sbom(make_tree(tmp_path))
    item = components(bom)["pkg:pypi/some-pkg@1.0"]
    assert (
        item["purl"] == "pkg:pypi/some-pkg@1.0" and item["type"] == "library" and item["scope"] == "required"
    )
    assert [h["content"] for h in item["hashes"]] == [H1, H2] and all(
        h["alg"] == "SHA-256" for h in item["hashes"]
    )
    assert [p["value"] for p in item["properties"]] == ["control-plane", "development", "runtime-image"]


def test_a_development_only_package_is_excluded_from_what_ships(tmp_path: Path) -> None:
    item = components(sbom.build_sbom(make_tree(tmp_path)))["pkg:pypi/devtool@3.0"]
    assert item["scope"] == "excluded" and [p["value"] for p in item["properties"]] == ["development"]


def test_a_pinned_image_carries_its_digest_and_an_unpinned_one_never_gets_one(tmp_path: Path) -> None:
    found = components(sbom.build_sbom(make_tree(tmp_path)))
    pinned = found[
        "pkg:oci/python@sha256%3A" + "ab" * 32 + "?repository_url=docker.io/library/python&tag=3.12-slim"
    ]
    assert pinned["type"] == "container" and pinned["hashes"] == [{"alg": "SHA-256", "content": "ab" * 32}]
    loose = found["pkg:oci/tool?repository_url=ghcr.io/acme/tool&tag=1"]
    assert "hashes" not in loose
    values = {p["name"]: p["value"] for p in loose["properties"]}
    assert values["toolforge:pin"] == "unpinned" and values["toolforge:pin-reason"] == "not yet"


def test_the_application_is_the_metadata_component_and_the_format_is_cyclonedx_1_5(tmp_path: Path) -> None:
    bom = sbom.build_sbom(make_tree(tmp_path))
    assert (bom["bomFormat"], bom["specVersion"], bom["version"]) == ("CycloneDX", "1.5", 1)
    assert bom["metadata"]["component"]["version"] == "9.9.9"
    assert bom["serialNumber"].startswith("urn:uuid:")


def test_the_same_files_give_the_same_bytes_and_other_files_do_not(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "a")
    first = sbom.render(sbom.build_sbom(root))
    assert first == sbom.render(sbom.build_sbom(root)) and first.endswith("\n") and "\r" not in first
    other = sbom.render(sbom.build_sbom(make_tree(tmp_path / "b", pinned=False)))
    assert other != first
    assert json.loads(other)["serialNumber"] != json.loads(first)["serialNumber"]


def test_there_is_no_clock_unless_source_date_epoch_is_given(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    assert "timestamp" not in sbom.build_sbom(root)["metadata"]
    stamped = sbom.build_sbom(root, epoch="1700000000")
    assert stamped["metadata"]["timestamp"] == "2023-11-14T22:13:20Z"
    assert stamped["serialNumber"] == sbom.build_sbom(root)["serialNumber"]
    with pytest.raises(ValueError):
        sbom.build_sbom(root, epoch="yesterday")


def test_a_digest_that_is_not_a_sha256_is_refused_rather_than_written(tmp_path: Path) -> None:
    root = make_tree(tmp_path)
    path = root / "images" / "digests.json"
    path.write_text(path.read_text(encoding="utf-8").replace(DIGEST, "sha256:abc"), encoding="utf-8")
    with pytest.raises(ValueError):
        sbom.build_sbom(root)


@pytest.mark.parametrize(
    ("reference", "digest", "purl"),
    [
        ("python:3.12-slim", None, "pkg:oci/python?repository_url=docker.io/library/python&tag=3.12-slim"),
        ("tecnativa/x:latest", None, "pkg:oci/x?repository_url=docker.io/tecnativa/x&tag=latest"),
        ("localhost/a/b:2", None, "pkg:oci/b?repository_url=localhost/a/b&tag=2"),
        (
            "python",
            DIGEST,
            "pkg:oci/python@sha256%3A" + "ab" * 32 + "?repository_url=docker.io/library/python",
        ),
    ],
)
def test_oci_purls(reference: str, digest: str | None, purl: str) -> None:
    assert sbom.oci_purl(reference, digest) == purl


def test_main_writes_the_file_creating_its_folder_and_reports_a_bad_root(tmp_path: Path) -> None:
    root = make_tree(tmp_path / "tree")
    out = tmp_path / "runs" / "sbom.json"
    assert sbom.main(["--root", str(root), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["bomFormat"] == "CycloneDX"
    assert sbom.main(["--root", str(tmp_path / "nothing"), "--out", str(tmp_path / "x.json")]) == 1


def test_the_real_repository_is_described_in_full() -> None:
    bom = sbom.build_sbom(ROOT)
    found = components(bom)
    for lock, used_by in sbom.PYTHON_INVENTORIES:
        for pin in sbom.parse_requirements((ROOT / lock).read_text(encoding="utf-8")):
            item = found[f"pkg:pypi/{sbom.normalise(pin.name)}@{pin.version}"]
            assert {h["content"] for h in item["hashes"]} >= set(pin.hashes)
            assert used_by in [p["value"] for p in item["properties"]]
    digests = json.loads((ROOT / "images" / "digests.json").read_text(encoding="utf-8"))["images"]
    assert sum(1 for item in bom["components"] if item["type"] == "container") == len(digests)
    assert next(item for item in bom["components"] if item["name"] == "pytest")["scope"] == "excluded"
