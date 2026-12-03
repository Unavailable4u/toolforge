# `toolforge doctor`

`toolforge doctor` says whether this machine is ready to run tools in a sandbox, and what to do if not. It reads; it never starts a
container, never pulls an image and makes no request to a model. The one exception is `--clean`, which removes sandbox containers that are
left over (see below). Exit code 1 means a required check failed; a failed optional check is shown as a warning.

The table is the list in `CHECKS` in `src/toolforge/cli_doctor.py`, in the order the command runs them. `tests/test_release_drift.py`
fails when the two disagree.

| Check | Required | What it looks at |
| --- | --- | --- |
| `python` | yes | the interpreter is 3.12 or newer |
| `docker daemon` | yes | a Docker daemon answers; the checks below that need it are skipped when it does not |
| `runtime image` | no | the image tool sandboxes run in is present (`toolforge images build` makes it) |
| `minilocker` | yes | the submodule is checked out at the pinned commit (see `docs/DEPENDENCIES.md`) |
| `egress proxy image` | no | the image the egress proxy starts from is present or can be pulled |
| `image pins` | no | every base image the Dockerfiles and the compose file name carries a digest (`toolforge images pin` writes them); reads files, pulls nothing |
| `leftover containers` | no | sandbox containers older than ten minutes, or belonging to a session whose server is gone |
| `data directory` | yes | `$TOOLFORGE_HOME` exists or can be created, and is writable |
| `challenger model` | no | the second-opinion model is configured, and differs from the builder |
| `builder model` | no | the server-side builder model is configured |

## `--clean`

`toolforge doctor --clean` removes containers labelled `minilocker=sandbox` that are older than ten minutes, or that belong to a session
whose server has gone, and marks those sessions lost. A container of a session that is still open is left alone however old it is.
It does not remove networks or temporary directories: the test suites check for those (`tests/hygiene.py`).
