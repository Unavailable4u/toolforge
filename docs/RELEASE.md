# Releasing ToolForge

How a release is made, and what has to be true before it is. The current version is in `pyproject.toml` and `src/toolforge/__init__.py`;
`CHANGELOG.md` says what is in it. `tests/test_release_drift.py` fails when those three disagree.

## What a release needs, and what checks it

| Needed | Checked by |
| --- | --- |
| Lint and format clean, unit tests green, guide consistent | job `fast` in `.github/workflows/ci.yml` (and `ruff`, `pytest`, `scripts/check_guide.py` locally) |
| The runtime image builds, the Docker tests and the golden reference packs pass | job `full`: `toolforge images build`, `pytest -m docker` |
| Every attack in the catalogue ends contained | job `full`: `pytest -m attacks` |
| The compose stack starts, answers, and refuses requests without a token | job `full`: `scripts/compose_smoke.py` |
| Nothing is left behind by those runs | the hygiene check at the end of each pytest session (`tests/hygiene.py`), and the last step of `full` |
| Dependencies are pinned, declared, used, and their licences fit | `tests/test_dependency_audit.py` |
| Every package is named by hash in a lock that agrees with `pyproject.toml`; every base image is digest-pinned or listed as unpinned | `tests/test_lockfile.py`, `tests/test_image_pins.py` |
| No known vulnerability in the locked packages that has not been looked at | the weekly `audit` workflow (`.github/workflows/audit.yml`); run it on demand before tagging |
| Error messages leak no host path or Docker identifier | `tests/test_error_audit.py` |
| Every promise in `SECURITY.md` has a test | `tests/test_security_doc.py` |
| The website builds, has no network request and no placeholder | `python scripts/build_site.py --release`, `tests/test_site_*.py` |

## Before tagging

On a clean clone of `main`, with Docker running:

```
git clone --recurse-submodules https://github.com/<owner>/toolforge && cd toolforge
python3 -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements.lock && pip install --no-deps -e .
ruff check . && ruff format --check .
python scripts/check_guide.py
pytest -m "not docker and not llm and not attacks"
toolforge images build
toolforge doctor
pytest -m docker
pytest -m attacks
toolforge doctor --clean
```

`toolforge doctor` before and after should show no leftover containers; a failed hygiene check at the end of a pytest session names what was
left. Then push and wait for both CI jobs to be green on that commit; the local run does not replace them, because CI starts from nothing.

### The evidence on the site

By policy the repository commits no attack or benchmark figure: `site/data/results.json` holds the recording's metadata and nothing else,
and `tests/test_site_data.py` fails if an `attacks`, `bench` or `context` figure is committed (the README and `docs/KNOWN_LIMITATIONS.md`
say the same). A release therefore ships a site whose numbers say "Not measured yet" apart from the recording's own. To look at your own
figures in a local preview, `docs/SITE.md` ("Evidence: refreshing the numbers") has the commands; do not commit the result. To change the
policy and publish figures, change the test, the README and the limitations page in one patch, and say which run they came from.

To rebuild the site as the workflow does: `python scripts/build_site.py --release` (it needs `GITHUB_REPOSITORY`, a git remote, or
`--repo-url`). The committed recording and tour (`demo/recordings/main/`, `site/data/tour.json`) are made as `docs/SITE.md` describes; do not
edit them by hand.

### Set up GitHub, once

* **Settings, Pages, Source: GitHub Actions**, so the workflow can deploy the site.
* **Settings, Code security: private vulnerability reporting enabled**, because `SECURITY.md` sends reports there.

## Tagging

1. Set the date in the top `CHANGELOG.md` heading to the day you tag, if it is not today.
2. Make sure the version in `pyproject.toml` and `src/toolforge/__init__.py` is the one in that heading.
3. Tag the commit CI passed on, and publish:

```
git tag -a v0.1.0 -m "ToolForge 0.1.0"
git push origin v0.1.0
```

4. Write the SBOM and attach it: `python scripts/make_sbom.py --out runs/sbom.json` on the tagged commit (set `SOURCE_DATE_EPOCH` to the commit's
   time if you want a timestamp in it: `git log -1 --format=%ct`). It lists the locked packages and the base images; an image that
   `images/digests.json` calls `unpinned` is listed without a digest.
5. On GitHub, create a release from the tag. Use the matching `CHANGELOG.md` section as the notes, and copy the "Known limits" paragraph into
   them unchanged, and add `runs/sbom.json`.
6. Open the deployed site and check that the tour plays, that every link works and that no section shows a number with no source.

## Not checked by anything here

* A run of the compose stack with a model configured, and a live agent against it.
* Windows outside WSL2.
* Behaviour with a different Docker version, kernel or architecture than the one the recording came from.
