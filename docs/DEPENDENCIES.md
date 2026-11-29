# Dependencies

Every dependency is pinned to one exact version in `pyproject.toml`, and `tests/test_dependency_audit.py` keeps this page honest: it fails
when a requirement is not an `==` pin, when ToolForge imports a package it does not declare, when a declared package is never imported,
when a licence does not fit an MIT project, when a CI action is not pinned to a commit, and when the MiniLocker pin below differs from
the one in code.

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
| `setuptools` (build) | 84.2.1 | building the package | MIT |

`starlette`, `uvicorn`, `anyio`, `mcp-types` and `pydantic-core` are imported directly by ToolForge but were first installed as
dependencies of other packages. They are declared so that the version ToolForge was tested with is the one that gets installed.

`requests` is imported once, inside a `try`, to recognise Docker's transport errors; it arrives with `docker` and is not declared.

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

## Moving a Python pin

Change the version in `pyproject.toml` and in the table above, reinstall with `pip install -e ".[dev,sandbox]"`
(`test_declared_pins_match_what_is_installed` compares the pins with what is installed), and run the suite. For `mcp`, move `mcp-types` to
the same version; for `pydantic`, move `pydantic-core` to the one `pydantic` pins (`pip show pydantic-core` after installing). A version
published in the last two weeks is not taken: a new release can carry bad code before anyone notices.

## CI actions

Every `uses:` in `.github/workflows/` is a full commit SHA with the version in a comment, and no workflow caches anything. To update one,
look up the commit of the release tag you want, replace the SHA and the comment together, and read the release notes first.

## Container images

These are **not** pinned by digest, and the dependency audit does not check them (it covers Python packages and CI actions):

| Image | Where | Pinned by |
| --- | --- | --- |
| `python:3.12-slim` | `images/runtime/Dockerfile`, the base of the sandbox runtime image | tag |
| `python:3.12-slim-bookworm` | `deploy/Dockerfile`, the base of the control image (server, dashboard, egress proxy) | tag |
| `tecnativa/docker-socket-proxy` | `docker-compose.yml`, `SOCKET_PROXY_IMAGE` overrides it | `latest` |

A rebuild can therefore pick up a newer base image. That is a deliberate trade for security updates to the base, and it means a build today
and a build next month are not byte-identical. To pin one, resolve the digest you have tested (`docker buildx imagetools inspect <image>`),
write `image@sha256:<digest>` in its place, and run `pytest -m docker` and the compose smoke run (`scripts/compose_smoke.py`) before
trusting it. The socket proxy is the one that most deserves a pin: it is the only thing in the stack that touches the Docker socket.
