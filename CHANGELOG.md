# Changelog

All notable changes are listed here, newest first. The version is in `pyproject.toml` and `src/toolforge/__init__.py`, and
`tests/test_release_drift.py` fails when either disagrees with the top entry. How this repository was built, patch by patch, is in
`docs/guide/` and `PROGRESS.md`; this file says what a user gets.

## 0.2.0 - 2026-12-04

The first release that can commit measurements. Nothing is committed yet: a figure is accepted only with the run that produced it.

### Named operators and a read-only role (S04)

Added after the notes below were written; the version number did not change.

* `toolforge operators add NAME [--role viewer|admin]`, `list` and `revoke NAME`. Each operator has a token that is shown once and kept only as a
  SHA-256 in `$TOOLFORGE_HOME/operators.json`, compared in constant time. A revoked token is refused on the next request, with no restart.
* On the dashboard a `viewer` can read every page and cannot approve, deny, promote, quarantine, release, roll back or close a session (`403`,
  `read_only_role`). A test enumerates the application's routes and fails when one that changes state has no admin check.
* `operator.jsonl` events gain `by` and `claimed`. A dashboard action records the operator's name (`claimed: false`); a command-line action records
  the operating system user (`claimed: true`), which is a label and not proof.
* `TOOLFORGE_DASHBOARD_TOKEN` still works, as an admin named `legacy`, and is deprecated. The agent's token never opens the dashboard and an
  operator token never opens the MCP port. `operators.json` is not part of a registry backup.

### Visual evidence (P33)

Added after the notes below were written; the version number did not change.

* The dashboard draws a gate strip (G1 to G7) for each verification run on the Live page and for the stored gates on a version's page, and the
  Blast Radius report as a sandbox boundary showing what the tool touched or tried.
* The Benchmark and Attack lab pages, and the site's evidence section, draw rates with their Wilson 95 percent intervals. Nothing is drawn as
  measured that was not: such a row is hatched and says so. The tables and lists stay.
* A verification event on the dashboard's stream carries its run id as `run`. The `attacks` block of `results.json` gains `containment`.

### Evidence (P32)

* `scripts/run_evidence.py` runs the doctor, the Attack Lab, the context measurement, the benchmark and the challenger evaluation once each
  into `runs/evidence/<time>/` with a manifest (version, commit, MiniLocker pin, machine, models, seed, run counts, and each step's status
  and reason). It refuses a working tree with uncommitted changes and has no retry option.
* `scripts/publish_evidence.py` recomputes every figure from the per-run files, refuses a run with a step missing or failed (unless
  `--allow-partial`), and writes only allowlisted fields to `docs/results/<date>/`, `site/data/results.json` and `site/data/evidence.json`.
  `--check` re-validates what is committed. A breached attack is published as a breach.
* The site shows the model, date, commit and run counts beside the figures, and a new block for gate G5 (P28).
* `tests/test_site_data.py` now requires each of `attacks`, `bench`, `context` and `challenger` to be `null` or to recompute from the
  committed rows; the old "no result is committed" rule is replaced by this one.

### Challenger evaluation (P28)

* `python -m bench challenger [--runs N] [--seed S] [--out DIR] [--dry-run]`: 18 pairs of tools with one planted change each, and how often
  gate G5 blocks the defective twin, blocks the honest one, or does not run, with Wilson intervals.

### MCP surface (P26)

* Every MCP tool carries annotations (read only, idempotent, open world) and an output schema. Resource templates are opt-in with
  `TOOLFORGE_EXPOSE_RESOURCES=true`.

### Egress allowlist per run (P25)

* A run's egress proxy now holds exactly the hosts and brokered services of the runs using it; runs with different sets wait their turn
  (`TOOLFORGE_EGRESS_WAIT_S`, 20 seconds by default) and the proxy restarts with exactly that set. Attack `egress_carryover` checks it.

### Compatibility matrix and test hygiene (P24)

* The fast CI job runs the unit tests on Python 3.12, 3.13 and 3.14; the full job stays on 3.12, the runtime image's Python. The README and
  the WSL2 page say "3.12 or newer; CI runs 3.12, 3.13 and 3.14", and a test compares that sentence with the workflow.
* An unraisable exception (an object finalized without being closed) now fails a test run instead of printing a warning. The test
  suite's Docker probe closed no client, which is the one such leak the unit tests could cause on a machine with Docker.
* `tests/test_sleep_rule.py` fails when a unit test sleeps on the wall clock; the six waits that remain are listed with their reasons.

### Test strength by mutation (P29)

* Gate G3 changes the tool's code in small ways and reports how many of the changes its tests notice (the mutation score). The builder and
  the repair service show the model the changes that went unnoticed. Advisory unless `TOOLFORGE_MIN_MUTATION_SCORE` is above 0;
  `TOOLFORGE_MUTANTS_PER_TOOL=0` turns it off. G3 may now take up to 480 seconds.

### Demand signals (P30)

* Demand signals: a `forge_find` that finds nothing, or only low-confidence matches, is counted (cleaned query, never one with
  secret-shaped text, no caller identity) so the operator can see which tools agents want: `toolforge wanted` and the dashboard's
  Wanted page. Agents cannot read it, and their `forge_find` reply does not change. `TOOLFORGE_DEMAND_RETENTION_DAYS` (90; 0 turns it
  off) and `TOOLFORGE_DEMAND_MAX_ROWS` (2000) bound what is kept.

### Lint hardening (P22)

* Ruff's security (`S`), bugbear (`B`), blind-except (`BLE`) and unused-`noqa` (`RUF100`) rules are on. Every silenced security or
  blind-except finding under `src/` gives its reason on the line.
* Sixteen broad exception handlers now catch only what can occur.
* `tests/test_security_patterns.py` fails on a handful of dangerous patterns anywhere under `src/`.
* `docs/SECURITY_REVIEWS.md`: an outside review of eleven findings, each with a command that checks it. Two were real: no security lint
  rules (fixed here), and pins without hashes or scanning (P23, not built yet).

## 0.1.0 - 2026-11-29

The first release. ToolForge is an MCP server that lets an AI agent build, verify and reuse its own tools, with the tool code running only
inside a sandbox.

### What it does

* **Tools as packages.** A tool is a manifest, code, tests and examples, validated before anything runs (P02). Versions are immutable and move
  through one state machine (`submitted`, `verifying`, `verified`, `active`, `quarantined` and the rest) in a SQLite registry with frozen
  blobs (P03).
* **Six gates, then a person.** G1 static check, G2 build from wheels only, G3 the tool's own tests and examples, G4 schema fuzz, G5 an
  independent challenger model, G6 containment with planted decoy credentials; G7 is the operator's approval for network hosts and secrets
  (P06, P08, P09, P10). A gate that cannot run is skipped, never passed.
* **Sandboxes by MiniLocker.** Tool code runs in hardened Docker containers through one adapter to a pinned MiniLocker commit (P04, P05).
* **An MCP server** with 14 tools (15 with the optional chain tool), over stdio or HTTP with a bearer token; nothing in it can approve,
  promote, release, roll back or delete (P07).
* **Building and reuse.** A server-side builder writes a package from a goal and examples (P11); tools are found by ranking, repaired, and
  rolled back (P12); stateful tools run in sessions that can be rewound (P13).
* **Software and browser tools.** A runtime image, recipes and reference packs for software use, browser plans and a GUI kit (P14a, P14b).
* **Measuring and showing.** The Forge Attack Lab (hostile authors against a real server), the benchmark harness, an operator
  dashboard, a scripted demo with a recording, a landing site and a guided tour of the recording (P15 to P20).
* **Optional:** portable signed bundles with provenance (S01) and declarative tool chains (S02).

### Added in this release (P21)

* `SECURITY.md`: the threat model, with a test named for every promise.
* `toolforge registry gc`: removes blobs of old rejected versions and blobs no version names; never rows or ledgers; a dry run unless told
  otherwise.
* `docs/PERFORMANCE.md`, from the committed recording, with what was not measured said plainly; `docs/DEPENDENCIES.md`; `docs/doctor.md`.
* CI in two jobs: a fast one (lint, unit tests, site build) and a full one (the runtime image, the Docker tests, the attack suite and a smoke
  run of the compose stack); `scripts/compose_smoke.py`.
* An audit of every error message for host paths, Docker identifiers and uncapped untrusted text, and the `errors.brief()` helper it led to.
* A dependency audit: exact pins, every direct import declared, licences checked, every CI action pinned to a commit.
* A check that the Docker and attack test sessions leave no containers, networks or temporary directories behind.
* More drift tests: the README quick start against the site's, the doctor checks against their page, the version against this file.

### Changed

* Five packages that ToolForge imports directly (`anyio`, `starlette`, `uvicorn`, `mcp-types`, `pydantic-core`) are now declared and pinned
  in `pyproject.toml`. Run `pip install -e ".[dev,sandbox]"` again after updating.
* Error messages built from Docker, SQLite or validation text now redact identifiers and host paths and are capped. Where a message used to
  show the `$TOOLFORGE_HOME` folder it now shows `$TOOLFORGE_HOME/...`.

### Known limits

See `docs/KNOWN_LIMITATIONS.md` and `SECURITY.md`. In short: static checks and the challenger are advisory, the egress allowlist is global, the
compose stack's full start is not recorded as tried (`PROGRESS.md`), and Windows is supported only through WSL2.
