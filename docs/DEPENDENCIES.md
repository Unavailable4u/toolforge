# Dependencies

Every dependency is pinned to one exact version in `pyproject.toml`, and every file that gets installed is named by hash in a lock (see
"The lock" below). `tests/test_dependency_audit.py` keeps this page honest: it fails when a requirement is not an `==` pin, when ToolForge
imports a package it does not declare, when a declared package is never imported, when a licence does not fit an MIT project, when a CI
action is not pinned to a commit, and when the MiniLocker pin below differs from the one in code. `tests/test_lockfile.py` fails when a
lock disagrees with `pyproject.toml`, holds an entry without a hash, or holds something no requirement asked for.

## Python packages

| Package | Pin | Needed for | Licence |
| --- | --- | --- | --- |
| `pydantic` | 2.14.3 | the models: manifests, events, settings | MIT |
| `pydantic-core` | 2.50.4 | custom validation errors (pydantic pins it to its own version) | MIT |
| `pydantic-settings` | 2.16.3 | `TOOLFORGE_*` settings | MIT |
| `jsonschema` | 4.26.0 | checking a tool's input and output schemas | MIT |
| `mcp` | 2.3.0 | the MCP server the agent talks to | MIT |
| `mcp-types` | 2.3.0 | the MCP message types (the SDK pins it to its own version) | MIT |
| `cryptography` | 50.0.2 | Ed25519 signing and verification of bundles | Apache-2.0 or BSD-3-Clause |
| `fastapi` | 0.165.0 | the operator dashboard | MIT |
| `starlette` | 1.10.0 | the dashboard's responses and static files | BSD-3-Clause |
| `uvicorn` | 0.55.0 | serving the dashboard and the HTTP transport | BSD-3-Clause |
| `anyio` | 4.16.0 | the async code in the server, the attack lab and the benchmark | MIT |
| `docker` (extra `sandbox`) | 7.2.0 | MiniLocker's Docker client; ToolForge imports it only to name its errors | Apache-2.0 |
| `pytest` (extra `dev`) | 9.2.0 | the test suite | MIT |
| `ruff` (extra `dev`) | 0.17.5 | lint and format | MIT |
| `uv` (extra `dev`) | 0.13.9 | writes the hashed locks | MIT or Apache-2.0 |
| `pip-audit` (extra `dev`) | 2.10.1 | the weekly vulnerability audit | Apache-2.0 |
| `setuptools` (build) | 84.2.1 | building the package | MIT |

`starlette`, `uvicorn`, `anyio`, `mcp-types` and `pydantic-core` are imported directly by ToolForge but were first installed as
dependencies of other packages. They are declared so that the version ToolForge was tested with is the one that gets installed.

`requests` is imported once, inside a `try`, to recognise Docker's transport errors; it arrives with `docker` and is not declared.

## The lock

An exact `==` pin stops a version from drifting, but not a file from being swapped: whoever can replace a release's file on an index, or a
mirror on the way to you, can change what `pip install` runs. A lock names every file by its SHA-256, and `pip install --require-hashes`
refuses anything else. Three files are generated, never edited, each with `uv pip compile --universal --generate-hashes`:

| File | Holds | Installed by |
| --- | --- | --- |
| `requirements.lock` | the closure of `pyproject.toml` with the `dev` and `sandbox` extras | development and both CI jobs |
| `deploy/requirements.lock` | the closure with the `sandbox` extra only, none of the development tools | `deploy/Dockerfile` (the server, dashboard and egress proxy image) |
| `images/runtime/requirements.txt` | the closure of the libraries listed in `images/runtime/requirements.in` | `images/runtime/Dockerfile` (the image tool sandboxes run in) |

Each entry lists every file the index publishes for that version (wheels for every platform, and the source archive), so one lock serves
every supported Python and operating system (`--universal`); a package that only some platforms need carries its marker. Each entry also
says what asked for it (`# via`), which is how the tests tell a needed package from a leftover.

The commands, run from the repository root (the pinned `uv` is installed by `pip install -e ".[dev,sandbox]"`, and again by the install
below). Regenerate all three together: the control-plane lock must agree with the development lock on every version they share.

```
uv pip compile pyproject.toml --extra dev --extra sandbox --universal --generate-hashes --python-version 3.12 -o requirements.lock
uv pip compile pyproject.toml --extra sandbox --universal --generate-hashes --python-version 3.12 -o deploy/requirements.lock
uv pip compile images/runtime/requirements.in --universal --generate-hashes --python-version 3.12 -o images/runtime/requirements.txt
```

`uv` keeps the versions already in the output file unless a pin in `pyproject.toml` or `requirements.in` asks for another, so a
regeneration changes only what you changed (add `--upgrade` to move everything, and read the diff). Install from the lock, as CI does:

```
pip install --require-hashes -r requirements.lock
pip install --no-deps -e .
```

### Moving a Python pin

1. Change the version in `pyproject.toml` (or `images/runtime/requirements.in`) and in the table above. For `mcp`, move `mcp-types` to the
   same version; for `pydantic`, move `pydantic-core` to the one `pydantic` pins. A version published in the last two weeks is not taken: a
   new release can carry bad code before anyone notices.
2. Regenerate the three locks with the commands above and read `git diff`: a new package in the closure is a new thing to trust.
3. Install from the lock again (the two commands above; `test_declared_pins_match_what_is_installed` compares the pins with what is
   installed) and run the suite. For the runtime image, also `toolforge images build` and `pytest -m docker`.

### What the lock does not cover

* **A hash proves the file is the one that was locked, not that it is safe.** The first lock trusts whatever the index served that day.
* **The build backend.** `pip install --no-deps -e .` (and the control image's `pip install --no-deps .`) builds ToolForge with
  `setuptools==84.2.1` from `[build-system]`: pinned by version, fetched by pip's build isolation, and not checked by hash.
* **Packages inside the base images.** The Debian packages and the Python in `python:3.12-slim` are named by the image digest (below) and
  not listed by the SBOM or covered by `pip-audit`.
* **The desktop image's packages.** `images/desktop/Dockerfile` installs the display, the accessibility bus, the window manager and the
  programs from the Ubuntu 24.04 archive with `apt-get`, by name and not by version: no lock, no hash, and not listed by the SBOM or
  covered by `pip-audit`. The image is optional and is built on your machine.
* **A package a tool asks for.** A tool's own `requirements` are installed in its build gate (G2), by exact version, with the network open
  to `TOOLFORGE_BUILD_ALLOW` only (`docs/verification.md`); they are not in these locks.

## Audit

`.github/workflows/audit.yml` runs `pip-audit --require-hashes --disable-pip` on `requirements.lock` and on
`images/runtime/requirements.txt` every Monday and on demand (Actions, "audit", Run workflow). It is not a job of `ci.yml` on purpose:
`pip-audit` reads an outside advisory database, so its answer can change without a commit, and the jobs that gate a change must give the
same answer for the same files. The deploy lock is a same-version subset of the development lock, so the first run covers it. The same
check by hand: `pip-audit --require-hashes --disable-pip -r requirements.lock`.

A finding is not a failed build. For each one:

1. If a fixed version exists: move the pin (the steps above), regenerate the locks, run the suite.
2. If none exists, or the advisory does not apply to how ToolForge uses the package: write down why, with the advisory id, in the commit
   message and in this page's list below, and leave the pin. An advisory is "not applicable" only after reading what it says is affected.

Advisories recorded as not applicable: none.

## SBOM

`python scripts/make_sbom.py --out runs/sbom.json` writes a CycloneDX 1.5 file (standard library only) from the three locks and
`images/digests.json`: a component for each package (`pkg:pypi/<name>@<version>`, with its hashes, and which of `development`,
`control-plane` and `runtime-image` install it) and for each base image (`pkg:oci/...`, with its digest once pinned). The output is the
same bytes for the same files; set `SOURCE_DATE_EPOCH` to add a timestamp. Attach it to a release (`docs/RELEASE.md`). It lists what
the files say, so an image that is `unpinned` in `images/digests.json` appears without a version or a hash, and says so.

## MiniLocker

MiniLocker is a git submodule at `third_party/minilocker`, pinned to commit `0e76295a986292cdb07795d6efc1570f9d0c1acb`. The same commit is
`PINNED_COMMIT` in `src/toolforge/sandbox/_ml_path.py`, which `toolforge doctor` compares with the checkout. ToolForge imports it only
through `src/toolforge/sandbox/`, and it is not vendored or edited.

To move the pin:

1. Read what changed upstream: `git -C third_party/minilocker log --oneline 0e76295..origin/main`.
2. Check out the new commit: `git -C third_party/minilocker fetch && git -C third_party/minilocker checkout <commit>`.
3. Re-read the parts of MiniLocker that ToolForge relies on and update `docs/guide/03-minilocker-integration.md` (its "Reviewed commit" line
   and every signature that changed).
4. Set `PINNED_COMMIT` in `src/toolforge/sandbox/_ml_path.py` and the commit in this page. `tests/test_dependency_audit.py` fails until
   both agree.
5. Run the whole suite, including `pytest -m docker` and `pytest -m attacks`, and `toolforge doctor`. A pin is only as good as the sandbox
   tests that ran against it.

## CI actions

Every `uses:` in `.github/workflows/` is a full commit SHA with the version in a comment, and no workflow caches anything. To update one,
look up the commit of the release tag you want, replace the SHA and the comment together, and read the release notes first.

## Container images

Four base images are pulled, named in the Dockerfiles and the compose file and listed in `images/digests.json`:

| Image | Where |
| --- | --- |
| `python:3.12-slim` | `images/runtime/Dockerfile`, the base of the sandbox runtime image |
| `python:3.12-slim-bookworm` | `deploy/Dockerfile`, the base of the control image (server, dashboard, egress proxy) |
| `tecnativa/docker-socket-proxy:latest` | `docker-compose.yml`, `SOCKET_PROXY_IMAGE` overrides it |
| `ubuntu:24.04` | `images/desktop/Dockerfile`, the optional desktop image for screen plans (`docs/screen-plans.md`) |

A tag can be moved to different bytes, so each is meant to be named by digest: `image:tag@sha256:<digest>`. A file names it by tag only until
`toolforge images pin` has been run and its result committed. `images/digests.json` says which state each image is in (`pinned`, with the
date it was resolved, or `unpinned`, with the reason), the container images line of `docs/KNOWN_LIMITATIONS.md` is written from it, and
`toolforge doctor` warns for any reference that is still a tag only. A digest is never typed in: it is what Docker reports after a pull.

```
toolforge images pin        # needs Docker and the network; writes images/digests.json and rewrites the files that name the images
git diff                    # review what changed
toolforge images build && pytest -m docker && python scripts/compose_smoke.py
git add -A && git commit    # the digests, the Dockerfiles, docker-compose.yml and docs/KNOWN_LIMITATIONS.md together
```

Nothing is written unless every image resolved. For an image published for several platforms the digest is the index digest, so the pin
holds on every architecture. The socket proxy is the one that most deserves a pin: it is the only thing in the stack that touches the
Docker socket.

**A pin also freezes.** A pinned base image gets no operating-system security update until it is moved, and the SBOM and the audit do not
see inside it. Move it with `toolforge images pin --refresh` (every image is resolved again from its tag), run the same checks as above, and
commit; the date in `images/digests.json` says how old a pin is. Setting `SOCKET_PROXY_IMAGE` replaces the compose default, digest and
all, so an override is the operator's own pin.
