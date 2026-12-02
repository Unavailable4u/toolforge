# P23: Supply chain: hashed lockfile, audit, SBOM, image digests

Depends on: P22.

## Goal

Make "exactly what was tested" provable for everything ToolForge installs or pulls: Python packages by hash, base images by digest, and a
machine-readable inventory (SBOM) of both. Today every requirement is an exact `==` pin, which stops drift in versions but not a changed or
substituted file, and the container images are pinned by tag only (`docs/KNOWN_LIMITATIONS.md` says so).

## Scope

`requirements.lock` (new), `images/runtime/requirements.txt` (hashes added), `images/digests.json` (new), `scripts/make_sbom.py` (new),
`src/toolforge/cli_images.py` (`toolforge images pin`), `src/toolforge/cli_doctor.py` (one check), `.github/workflows/ci.yml` and
`.github/workflows/audit.yml` (new), `docs/DEPENDENCIES.md`, `docs/KNOWN_LIMITATIONS.md`, `deploy/Dockerfile`, `images/*/Dockerfile`,
`docker-compose.yml`, tests.

## Work items

1. **Hashed lock.** Generate `requirements.lock` from `pyproject.toml` with hashes (`pip-compile --generate-hashes` from pip-tools, or
   `uv pip compile --generate-hashes`; pick one, pin it in the `dev` extra, write the exact command in `docs/DEPENDENCIES.md`). The lock
   holds every published file hash of each pinned version, so one lock serves each Python version the project supports. CI installs with
   `pip install --require-hashes -r requirements.lock` and then `pip install --no-deps -e .`.
2. **Runtime image hashes.** `images/runtime/requirements.txt` gets hashes too, and its `pip install` gains `--require-hashes`. The
   existing test that compares the library table in `docs/runtime-image.md` with that file keeps working.
3. **Drift test.** `tests/test_lockfile.py`: every `==` pin in `pyproject.toml` appears in the lock at the same version; every lock entry
   has at least one hash; nothing in the lock is unused (it is the resolved closure, listed as such); the runtime requirements all have hashes.
4. **Audit workflow.** `.github/workflows/audit.yml` runs `pip-audit` against the lock and the runtime requirements on a weekly schedule and
   on demand, every action pinned by commit as elsewhere. It is not in the `fast` job: it reads an outside advisory database, so it can
   change its answer without a commit. `docs/DEPENDENCIES.md` says what to do with a finding (update the pin, regenerate the lock, run the
   suite; or record why a finding does not apply, with the advisory id).
5. **SBOM.** `scripts/make_sbom.py` (standard library only) writes a CycloneDX JSON file from the lock, the runtime requirements and
   `images/digests.json`: a component for each package (`purl` `pkg:pypi/<name>@<version>`, with its hashes) and each image. Output is byte
   for byte the same for the same inputs (no clock unless `SOURCE_DATE_EPOCH` is set).
6. **Image digests.** `toolforge images pin` resolves each base image and the compose socket-proxy image to its digest and writes
   `images/digests.json` (reference, digest, date). Dockerfiles and `docker-compose.yml` then name `image@sha256:...`. `toolforge doctor`
   warns for any image reference in the repository that is a tag only. **Never invent a digest.** The patch ships the command and the
   checks; the person runs `toolforge images pin` once (needs Docker and the network) and commits the result. Until then
   `images/digests.json` lists each reference as `unpinned` with the reason, and the drift test accepts exactly that.
7. **Documents.** `docs/KNOWN_LIMITATIONS.md`: the "pinned by tag" line is rewritten to match whatever `images/digests.json` says
   (a test ties the two). `docs/RELEASE.md` gains "attach the SBOM".

## Tests

`tests/test_lockfile.py`; SBOM structure and determinism; `images pin` against a stub Docker (argument lists, no shell, refuses a
reference with whitespace or a leading dash); the doctor check; a test that every image reference in Dockerfiles and compose is either
digest-pinned or listed `unpinned`; the limitations line agrees with `digests.json`.

## Acceptance

```
pip install --require-hashes -r requirements.lock && pip install --no-deps -e .
python scripts/make_sbom.py --out runs/sbom.json
pytest -m "not docker and not llm and not attacks"
toolforge images pin        # needs Docker and network: run by the person, then commit images/digests.json
```

## Pitfalls

A lock made on one platform must still install on the others the project supports: use the all-hashes form. Do not add `pip-audit` to a job
that has to be deterministic. Do not run a registry pull from a test.
