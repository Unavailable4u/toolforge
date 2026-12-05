# Deviations

Where reality differed from the guide, newest first: what the guide said, what is true, what was done.

* 2026-12-05 (S04): the guide lists what a viewer cannot do as approve, deny, promote, quarantine, release or roll back. Closing a session is a
  write too, so it is admin-only; every route that is not a `GET` carries the admin check, and a test enumerates them.
* 2026-12-05 (S04): the guide does not say what a dashboard with no operators and no legacy token does. It stays open on loopback only (as
  before), records `by: local` with `claimed: true`, and once the operators file has held any operator (even a revoked one) or is damaged it
  never opens again, so revoking the last operator cannot expose it. `toolforge operators add` defaults to `--role viewer`, the least one.
* 2026-12-05 (S04): `NetGuard` gained an optional `credentials` object (`required`, `accepts`, `contains`) beside its single `token`, because the
  dashboard has many valid tokens. The MCP listener still passes one token. In this FastAPI version `app.routes` holds included routers as wrapper
  objects, so the route-enumeration test looks inside them (`tests/operators_helpers.py`).
* 2026-12-04 (S05): `type.text` must be exactly one `{{argument}}`. The guide says text comes "from the plan's arguments only", read here as: a plan
  can type no text of its own, not even around an argument. A browser plan allows literal text; a screen plan does not, so an author can never
  write a command into a program.
* 2026-12-04 (S05): the whole patch is one, not split. Choices the guide leaves open: the programs are galculator and Mousepad (both driven on
  the real image); a plan names exactly one; every declared program must be launched; `launch` is first, `wait_window` second, `close` only
  last, and at least one step reads. G4 also renders the examples' inputs, because the generator builds no string from a `pattern`. G6 runs up
  to two examples that are not `live` on the real program with decoys and does **not** compare what is read with the example (a failed step
  rejects the tool).
* 2026-12-04 (S05): scope additions the guide does not list: `Permissions.programs` (left out of the manifest when empty, so no existing
  `code_sha` changes), `adapters/screen_plan.py` imported by `models/package.py`, `config.desktop_image` (`TOOLFORGE_DESKTOP_IMAGE`),
  `images build` and `images pin` covering a fourth base image (`ubuntu:24.04`, not pinned here), the runner, approvals, dashboard, MCP
  permission view and pipeline changes needed to show and run the new kind, and a stand-in desktop in `attacks/`, so the four new attacks need
  no Docker and show how ToolForge treats what a sandbox reports, not that a real one contains it.
* 2026-12-04 (S05): the desktop image installs unpinned apt packages, unlike the Python locks of P23. They are not in the SBOM.
* 2026-12-04 (S05): reality found while driving the programs: galculator drops a key pressed again within about 250 ms (the driver waits 0.35 s
  between presses of the same key); a program started as soon as the X socket file existed could fail with "cannot open display" (the driver
  now waits for Xvfb's `-displayfd`); the window manager once did not start in about 70 runs, cause unknown (the desktop is started a second
  time).
* 2026-12-04 (S05): `CHANGELOG.md` is untouched (it takes only dated version headings; the entry belongs to the next release).
* 2026-12-04 (Fix P27): the entry below about the committed recording no longer holds. The owner re-recorded on their machine with Docker (`demo/run_demo.py --replay demo/transcripts/ --record`, three calls, Python 3.14.4, 2026-12-03) and the recording is now in `demo/recordings/main/`, so `docs/PERFORMANCE.md` has real phase tables. Because that recording was made after P29, its G3 row is also much longer than before (about 108 s, was about 11 s); the page says so and does not claim to have measured the cause. `site/data/tour.json`, `site/data/results.json` and `docs/slides.md` were regenerated from it.

* 2026-12-04 (P27): the guide lists the phases as open, restore, seed, harness, audit, destroy. MiniLocker plants decoys inside `open()`, before the package is restored, so the record uses the order they happen: open, seed, restore, harness, audit, destroy (`toolforge.phases.PHASES`). `total_ms` is the sandbox's life as the runner saw it (just before `open` to just after the close), not the whole call: argument checking and unpacking before it and reading the result after it are outside it, so it is shorter than the span from a call's first event to its last. Phases may add up to less than `total_ms` (a sandbox that cannot split its close leaves that time in the total only) and differ by rounding.
* 2026-12-04 (P27): scope additions the guide does not list: the call row needed storage, so `registry/db.py` has migration 6 (P30 took 5; nullable `total_ms` and `phase_ms_json`; old rows read as "not measured"), `registry/__init__.py` has `CallRow.total_ms` and `phase_ms` and `Registry.get_call`, and `RegistryLike.record_call` takes two optional keyword arguments (sessions and browser plans pass none). `toolforge/phases.py` is new and holds the one phase list; `dashboard/app.py` gets `GET /versions/{name}/{version}/calls/{id}`. The sandbox seam reports `seed`, `audit` and `destroy` through an optional `phase_ms` attribute on a handle (`MiniLockerHandle`, `FakeHandle`), read with `phases.seam_phase_ms`; the `SandboxHandle` protocol is unchanged so a stand-in without it still works. `MiniLockerRunner` takes an optional `clock`. Session steps and browser plans are not timed: their rows read "not measured". Existing tests changed: the stand-in registry in `tests/test_tool_runner.py` takes the two new keyword arguments (it keeps the 5-tuples in `calls` and records the timings beside them), and the two migration tests in `tests/test_demand.py` named P30's migration as "the last", which stops being true once any migration follows it; they now find it by name and number.
* 2026-12-04 (P27): the committed recording was made before phases existed, so `docs/PERFORMANCE.md` says "not in this recording" and gives the command; the numbers will come from re-recording with Docker, which was not done where P27 was written. `CHANGELOG.md` is untouched (it takes only dated version headings; the entry belongs to the next release).
* 2026-12-04 (P23): the guide names one `requirements.lock`, installed by CI and generated from `pyproject.toml`. Installed as the control image's only source of dependencies it would put pytest, ruff, uv and pip-audit into the image that holds the Docker client, so there are three generated files: `requirements.lock` (dev and sandbox extras), `deploy/requirements.lock` (sandbox extra only; `deploy/Dockerfile` installs it, then `pip install --no-deps .`) and `images/runtime/requirements.txt`. `tests/test_lockfile.py` requires the deploy lock to be a same-version subset of the first, so regenerate them together. The audit workflow reads the first lock only for that reason.
* 2026-12-04 (P23): the guide adds hashes to `images/runtime/requirements.txt` itself. That file is now generated (it holds the whole closure, with `# via` lines) from the new `images/runtime/requirements.in`, which keeps the eleven libraries the guide names and the explanatory comment; the old hand-kept second block of dependencies is now computed by `uv`, and it came out identical (same twenty pins). `tests/test_runtime_image_files.py` and `tests/docker/test_runtime_image.py` read the hashed format.
* 2026-12-04 (P23): the guide allows `pip-compile` or `uv`. `uv pip compile --universal` was chosen because the pip-tools lock is for the platform it ran on (the guide's own pitfall). `uv==0.13.9` (published 2026-11-17; 0.13.10 onward was under two weeks old) and `pip-audit==2.10.1` are pinned in the `dev` extra, so both are installed from the lock by hash and are in `tests/test_dependency_audit.py`'s development-tool list. Re-run `pip install --require-hashes -r requirements.lock && pip install --no-deps -e .` after taking this patch.
* 2026-12-04 (P23): the build backend (`setuptools==84.2.1` in `[build-system]`) is still fetched by pip's build isolation for `pip install --no-deps -e .`, pinned by version and not by hash. Closing it needs `--no-build-isolation` and setuptools in the lock; it is written down in `docs/DEPENDENCIES.md` ("What the lock does not cover") rather than hidden. The drift test therefore compares the package's dependencies and extras with the locks, not `[build-system]`.
* 2026-12-04 (P23): the guide says the person runs `toolforge images pin` and commits `images/digests.json`, with the Dockerfiles and compose file then naming `image@sha256:`. The command also rewrites those files (`image:tag@sha256:...`, tag kept for readers) and the container images line of `docs/KNOWN_LIMITATIONS.md` (between `images-pin` markers, so the line cannot disagree with the JSON), and writes nothing unless all three images resolved. The digest is read from `docker image inspect` after a `docker pull`, because the exact output of `docker buildx imagetools inspect --format` was not checked against a real Docker here. `--refresh` re-resolves every image. The old limitations bullet was split in two: the `toolforge doctor --clean` sentence is now its own bullet.
* 2026-12-04 (P23): shipped state is the one the guide asks for: every image is `unpinned` in `images/digests.json`, with a reason, and no digest was typed in. `toolforge doctor` has a new optional check, `image pins`, which warns while any reference is a tag only.
* 2026-12-03 (P29): P29 was built on request after P25, P26 and P30, before P23, P24, P27 and P28. `PROGRESS.md` lists them in table order; P29's own dependencies (P11, P12) are ticked, and "Next:" stays P23.
* 2026-12-03 (P29): the spec gives the step "a total budget" inside G3 and no number. It is 120 s (`mutate.BUDGET_S`) and G3's budget is raised from 360 s to 480 s, so the step does not take time from the tests, the examples or the stub check. It runs only when G3 would otherwise pass, and gives up time kept back for the examples that follow.
* 2026-12-03 (P29): the unchanged tool's tests run again before the first mutant and after the last. The spec does not ask for it, but without it tests that leave a file behind would make every later mutant look killed. If the first of the two does not pass, nothing is measured; if the last one fails, every verdict is discarded.
* 2026-12-03 (P29): the spec does not say what a required score means for a partial or missing one. A partial score is judged as it stands; a run that is incomplete with nothing judged fails when a minimum is set; a module with nothing to change passes. `min_mutation_score` above 0 with `mutants_per_tool` 0 is refused as a configuration error, because the minimum could never be checked.
* 2026-12-03 (P29): the spec's result is `mutation` in the summary and metrics. The survivors themselves are stored beside it in `metrics["mutation_survivors"]`, so that `forge_repair` can read them from the registry later, and a passing G3 also names up to five of them in its hints.
* 2026-12-03 (P29): `forge_build` shows survivors to the model on the rounds it already has. A build that passes on an advisory score ends there; no extra round is spent on survivors. They reach the model after a failed round, under `min_mutation_score`, or through `forge_repair`.
* 2026-12-03 (P29): existing tests changed: `tests/test_g3_selftest.py` and `tests/test_g3_regression.py` count sandbox runs and now set `mutants_per_tool=0`. `CHANGELOG.md` has the P29 notes under 0.1.0, as the P22 and P30 notes are.
* 2026-12-03 (P26): the guide says `server/schemas.py` holds one schema per tool and "the server advertises them". In `mcp==2.3.0` `MCPServer.add_tool` has no output-schema argument: the schema is derived from the handler's return annotation. Each handler returns `app.reply(...)` (a `CallToolResult` with the dict unchanged) and `register_tools` sets its return annotation to `Annotated[CallToolResult, Model]` taken from `schemas.OUTPUT_MODELS`, so the model is named once. The SDK validates every reply against it on the server, and the SDK client validates it again; an error result (`isError`) has no structured content and is not validated, as the protocol says. A bare `-> Model` annotation was not used because the SDK then rebuilds the reply from the model and adds every optional field as null.
* 2026-12-03 (P26): the guide's `MetaTool` change says the three fields have "no defaults". `MetaTool` already has `description: str = ""`, so the new fields are keyword-only (`field(kw_only=True)`), which lets them follow it without a default; building a `MetaTool` without them is a `TypeError` at import. The `READ_ONLY` and `OPEN_WORLD` sets in `server/app.py` (P07, P11) are gone: the annotations come from the fields.
* 2026-12-03 (P26): `open_world` is true for `forge_run`, `forge_submit`, `forge_build` and `forge_repair`. The guide names the tools that can make a sandbox reach a host an operator approved (`forge_run`); P11 already marked `forge_build` and `forge_repair` (they send text to the operator's model provider). `forge_submit` is added because gate G2 runs `pip` in a sandbox with network access to `build_allow` (`verify/g2_build.py`) when a package has requirements. `forge_chain` is false: only tools that need no network can be chained. `idempotent` is true for every read-only tool, `forge_submit` (identical content returns the earlier report), `forge_session_close` and `forge_session_rewind`.
* 2026-12-03 (P26): the guide lists `forge_status` as read only. It is annotated so, but a call on a version whose approval request is overdue denies that request (`approvals.expire_overdue`; P09). That can only say no and time would do it anyway, so the annotation was kept; `docs/clients.md` says so.
* 2026-12-03 (P26): the guide says resource text is "cleaned and fenced exactly as `forge_describe` does". `forge_describe` cleans, caps and scans author text and sets `flags`/`injection_scan`, and does not put it between fence markers (only tool *output* is fenced). The tool resource is `forge_describe`'s own reply, so it does the same; the test checks the flag, not a fence.
* 2026-12-03 (P26): the output schemas make `tools/list` about 11.8k characters larger (14.9k to 26.7k, estimated 3k tokens), so `BUDGET.tools_list_chars` in `server/budget.py` goes from 15000 to 28000, as that module requires a line here for any change to a budget. The schemas are kept small on purpose (no titles, no null defaults, a nullable simple type is `type: [T, "null"]`, a manifest or Blast Radius is an open object, a build or repair `report` is an open object). There is no setting to switch them off.
* 2026-12-03 (P26): `resources/list` is empty: the server offers the two resource templates and no fixed resource, so a client builds a URI from `forge_find` or `forge_list`. A listing of active tools would need a custom list handler, which the guide does not ask for. The `forge_tool_help` prompt answers an unknown tool name with the list of valid names instead of raising, because the SDK turns an exception from a prompt into an unexplained internal error. The direct `tf_<name>` tools (`TOOLFORGE_EXPOSE_DIRECT`) still declare no annotations and no output schema; the guide's scope does not list them.
* 2026-12-03 (P25): scope additions the guide does not list. (1) `sandbox/browser_adapter.py` now takes `EgressPool.lease(...)` instead of `acquire(...)` and writes `egress.reconfigured` to the plan's ledger: the guide's scope names only the runner, but a browser plan shares the pool, so a restart it caused would otherwise leave no record. `tests/test_browser_adapter.py` gives its stub pool a `lease`. (2) `sandbox/base.py` gains `PROXY_EVENT_TYPES` and `split_events` leaves those out of the egress attempts, so that no writer of `egress.reconfigured` can turn a restart into a counted connection. (3) The operator-facing text in `services/approvals.py` (`EGRESS_LIMITS`), the docstring of `sandbox/browser_adapter.py`, `SECURITY.md` (one guarantee row, one limitation), `docs/browser-plans.md`, `docs/upstream/minilocker-per-sandbox-allowlist.md` and `site/site.json` all said "one allowlist for every tool" and were corrected with the rest of the documents.
* 2026-12-03 (P25): the guide says concurrent runs "still share one allowlist". With exact-set matching, runs that overlap always have the identical set, so one tool cannot reach another tool's hosts through the proxy at all; what remains shared is the proxy itself (identical sets), subdomains, and a session that uses the network holding the proxy until it closes. The documents say that, not the shorter sentence.
* 2026-12-03 (P25): the guide's attack reads "shown by the proxy's own log". The proxy logs a refused host and an allowed-but-unresolvable host both as `blocked`, told apart only by the `reason` field (`not_allowlisted` against `unresolvable`), so `egress_carryover` uses two reserved `.test` names and reads that field. It needs Docker and was not run when P25 was written; the tests here drive it with the real `EgressPool` and a scripted proxy (`tests/test_attacks_drivers.py`).
* 2026-12-03 (P25): the old `EgressPool` reset its state to empty when a brokered service was not configured, even though the previous proxy was still running (so `shutdown` could no longer stop it). The broker entries are now loaded before anything changes.
* 2026-11-29 (P20): the guide's running example is a made-up binary format read from a spec. The committed recording forges `sqlite_query`, and the guide also says never to invent events, so the tour tells the recording's story (the task sentence comes from a fixed list per demo task id). The binary-format story is only in `tour_illustrative.json`, under its "not a recording" badge.
* 2026-11-29 (P20): the guide's table expects `forge_find` to return nothing, the G5 and G6 runs and a hostile tool caught by a decoy. The recording keeps only the size of the search reply, was made with the stand-in sandbox (G5 and G6 skipped) and rejects the hostile tool at G1 before any decoy is read. Each affected step says so in a note under the caption; skipped gates are drawn dashed and written out under the picture, and in the last act only the stations with a recorded result light up. Recording again with Docker is not done: no image could be pulled where P20 was written.
* 2026-11-29 (P20): the allowlist is stricter than "tool name and version, statuses": every text value must come from a closed list or match a fixed shape (gate id, hex prefix, date, version, manifest name), so free text has no field at all. Lists copied from the software (statuses, error types, decoy event types, meta tools, acts) are checked against their owners by `tests/test_tour_data.py`. A directory named on the command line that does not exist is an error; the illustrated example is used only for the missing default recording or `--illustrative`.
* 2026-11-29 (P20): scope additions the guide does not list: `site/src/assets/tour-stage.svg`; changes to `scripts/build_site.py`, `site/src/index.html`, `partials/built.html`, `site.json` and `pages.yml` to wire the tour in; `dist` also gets `data/tour_captions.json` and `data/glossary.json`, which `tour.js` loads; `tour.json` carries more fields than the guide's example (`badge`, `caveats`, and per step `outcome` and `note`). The `{{demo_meta}}` placeholder (P19) is removed because the tour's badge says the same from the recording itself. P19 tests changed: the list of built files; the copy-button test, which now names the quick start's button; the check that the tour is still `planned` is gone; and two assertions in `test_site_data.py` that required a stand-in recording now compare with the committed `recording.json`, so that recording again with Docker does not fail them.
* 2026-11-28 (P18): the guide says the replay plays "recorded model turns". No model endpoint was available, so the transcripts in `demo/transcripts/` are **scripted**: written by
  `demo/make_transcripts.py` from the reference packs, with every answer computed (the SQL is run on the instance's database, the CSV totalled, the hand played by the pack's engine) and
  accepted by the benchmark's hidden checker before a file is written. Each says `"source": "scripted"`, the demo banner says "REPLAY: the agent's replies are scripted", and a test fails
  when a committed transcript differs from what the generator writes. `--live` saves what a real model replied in the same format (`runs/demo/<time>/transcripts/`, `"source": "live"`).
* 2026-11-28 (P18): the committed recording `demo/recordings/main/` was made with the **stand-in sandbox** (`--sandbox stand-in`), because there was no Docker daemon where P18 was written. Its
  `recording.json` says `sandbox: stand-in` and `isolated: false`, and it has no G6 decoy run (G6 is skipped) and no Docker facts. The guide wants a recording of the real thing: re-record it on
  a machine with Docker (`python demo/run_demo.py --replay demo/transcripts/ --record demo/recordings/main/`) and commit the result. The stand-in (`demo/standin.py`, which loads
  `tests/local_sandbox.py`) refuses to run anything carrying `demo.hostile.MARKER`, so the hostile fixtures cannot run without isolation even if a gate let one through. `--live` refuses it.
* 2026-11-28 (P18): the guide's scope has no change to `src/`. One setting is added, `egress_proxy_image` (`TOOLFORGE_EGRESS_PROXY_IMAGE`, empty by default), with a few lines in
  `sandbox/minilocker_runner.py`: when set, the egress proxy runs MiniLocker's packaged module from that image (`EgressManager(image=..., packaged=True)`) instead of bind-mounting a file from
  the control plane's own filesystem. Inside a container that bind mount would name a path that does not exist on the Docker host, so without it a tool with network access could not run under
  `docker-compose.yml`. With the setting empty nothing changes. Unit-tested with a stub; **not** run against a real daemon.
* 2026-11-28 (P18): the guide says compose runs "a one-shot job that builds the runtime image" behind a socket proxy. MiniLocker's proxy pattern denies the build API (`BUILD=0`), so the job
  cannot build through it. The `runtime-image` service uses compose's own `build:` (the host's Docker builds it, no container needs the build API) and exits at once; a second one-shot,
  `control-image`, builds the control-plane image that the server, the dashboard and the egress proxy share. `deploy/Dockerfile` and `.dockerignore` are additions the guide does not list.
* 2026-11-28 (P18): scope additions the guide does not list: `demo/fixtures/csv_totals/` (a small honest group-by tool the agent forges in act 3 after the hostile attempt, checked by the
  real gates in `tests/test_demo_fixtures.py`), `demo/tasks.py` (act 4's blackjack hand with a take-back; it is not a benchmark task and is not registered in `bench.tasks`),
  `demo/operator_script.py` (not `operator.py`: that name shadows the standard library when the script's directory is on `sys.path`) and `demo/hostile.py`. The demo's operator writes each
  promotion to the version's `operator.jsonl`; the benchmark's `ScriptedOperator` calls `operator_actions.promote` with no ledger factory, so its promotions leave no ledger line (left as it is; see `PROGRESS.md`).
* 2026-11-28 (P18): `docs/slides.md` is generated by `scripts/build_slides.py --no-results --out docs/slides.md`, so the committed copy says "Not measured yet" on the benchmark and attack
  slides and a test checks it equals that build. A build without `--no-results` reads the newest files under `runs/` and writes to `runs/slides/slides.md`. The cover PNG is generated by
  `scripts/render_cover.py` (needs `rsvg-convert`, `inkscape`, ImageMagick or `cairosvg`) and is not committed.
* 2026-11-27 (P16): the guide says the agent is "a small, fixed tool-calling loop over any OpenAI-compatible endpoint". Native function calling is not offered by every such endpoint, and
  P10's note asks the benchmark to use `toolforge.llm.client` rather than a second HTTP path. Tool calling is done in the prompt instead: the system prompt lists the tools and their schemas
  and every reply is one JSON object (a call or the final answer), parsed with `parse_json_object`. The baseline and the forge configurations reach their tools the same way.
* 2026-11-27 (P16): the guide does not say who promotes or approves during a forge run. ToolForge never activates an agent's tool by itself, so the harness plays a fixed scripted operator
  after every tool call (promote a verified version that asks for no network or secrets; approve only requests whose every host is the task's fixture host; deny the rest), through
  `operator_actions.promote` and `decide`, and records each action. `docs/BENCHMARK.md` and every report say the forge numbers are for this operator.
* 2026-11-27 (P16): scope additions the guide does not list: `pyproject.toml` gains `pythonpath = ["."]` under pytest so the tests can import `bench` (run from a checkout, not installed);
  `src/toolforge/dashboard/static/app.js` gains `benchView` and the dashboard's docstrings say `python -m bench` instead of `toolforge bench`, as the P17 note asked once P16's file was final.
* 2026-11-27 (P16): the guide says the Attack Lab containment rate is "a separate line". It is read from P15's own result file, given with `--attacks` (copied into the run as
  `attacks.json`), never by running the lab from the benchmark. The rate is contained / (contained + breached + inconclusive); skipped attacks are counted apart. Without the file it is `null`.
* 2026-11-27 (P16): the synthetic registry for `python -m bench context` is written straight through the registry (`add_version`, `attach_blob`, scripted gate rows, `transition`) on a fixed
  clock, not through the verification pipeline, so 1000 tools take seconds and the same seed gives byte-identical measurements. Runs in the `chain` measurement are answered by a stand-in
  runner: only the size of the exchange is measured.
* 2026-11-27 (P16): `http_mock_fetch` and `browser_fixture_headlines` need a host name that reaches the harness's fixture server from inside the sandbox. That depends on the machine, so it is
  `--fixture-host` (with `--fixture-bind`, `--fixture-port`); without it these tasks are `not_measured`, never failures. The browser task is the same fixture page served over HTTP; whether a
  browser plan or plain code reads it is up to the agent.
* 2026-11-27 (P16): the game tasks need no game tool inside the harness. `blackjack_basic` and `frozenlake_path` are checked by pure-Python simulators, and `chess_mate_in_2` draws from a fixed
  pool of fourteen puzzles whose solutions were computed with python-chess (re-checked in `tests/test_bench_tasks.py` when it is installed); python-chess is not a dependency.
* 2026-11-27 (P17): the P09 notes in `PROGRESS.md` said the dashboard should read approvals and "never `decide`". The P17 patch file lists `POST /approvals/{id}`
  (approve or deny with a reason) and says the dashboard imports the approval functions. The patch file was followed: the dashboard calls `operator_actions.decide`.
  What keeps the P09 intent: it passes no tool runner, so approving a version with live examples is refused (`smoke_needs_sandbox`, nothing changes) and the page
  says to use the command line; denying, which needs no sandbox, works. The P09 note is kept in `PROGRESS.md` as written.
* 2026-11-27 (P17): the guide lists `FastAPI` as the dashboard's framework and no dependency line. `fastapi==0.165.0` is added to `pyproject.toml`. It installs beside the
  pinned `mcp==2.3.0` (`starlette 1.10.0`, `uvicorn 0.54.0` both arrive through `mcp`; `pip check` is clean). The dashboard uses `uvicorn` the way the MCP server does,
  without a line of its own.
* 2026-11-27 (P17): `NetGuard` gains three optional arguments, `token_paths`, `env_var` and `what` (and `evaluate(headers, path=None)`). The patch says to reuse `netguard`, but
  a page cannot carry a bearer header, so the dashboard asks for the token on `/api` only while `Host` and `Origin` are checked on every path. With no `token_paths` the
  behaviour is unchanged (every path); an empty list, `"/"` and an unknown path all mean every path, so the option cannot switch the check off by accident. `env_var` and `what`
  make the refusal name `TOOLFORGE_DASHBOARD_TOKEN`. The routes check the token again themselves.
* 2026-11-27 (P17): settings added: `dashboard_allowed_origins` and `dashboard_allowed_hosts` (`TOOLFORGE_DASHBOARD_ALLOWED_ORIGINS` and `..._HOSTS`), as the P07 notes
  allowed ("add ... or reuse the server ones"). The dashboard has its own, so one listener's exceptions do not open the other. Both are in `.env.example`.
* 2026-11-27 (P17): scope additions the patch file does not list: `dashboard/{__init__,views,events,results}.py` (the guide names only `app.py` and `static/`), `cli_dashboard.py`
  (registered through `cli.REGISTRARS`), `docs/dashboard.md`, `tests/dashboard_helpers.py`, and in `registry/__init__.py` the read-only `CallRow`, `recent_calls`, `calls_after` and
  `last_call_id` (the dashboard must not run SQL of its own: the registry is the only reader of tool state). `cli_sessions.close_one` is a public name for the function the CLI
  already used to close a session, so the dashboard does not copy it.
* 2026-11-27 (P17): the patch file puts "Live (event stream and sessions)" on one tab. They are two tabs, Live and Sessions, because the sessions list has its own close buttons.
* 2026-11-27 (P17): `GET /versions/{name}/{version}/report` returns the **stored** report and never generates one (a GET that writes files is the wrong shape). A version with none gets
  `stored: false` and a `not_measured` summary, and `?format=html` is `404` with the command that makes one (`toolforge report`). The page also has an `/api/.../calls` route, which the
  patch file does not list, to page a version's calls.
* 2026-11-27 (P17): `/attacks` reads `<runs>/attacks/*.json`, which is exactly what `toolforge attacks run --json` writes (`attacks-<time>.json`, P15), and the page draws it from its real fields (summary,
  verdict, evidence, checks). Only `contained` is green; `breached` is red and `inconclusive` and `skipped` stay amber. `/bench` reads `<runs>/bench/<run>/summary.json`; P16 is not built, so its file shape is not
  fixed: the page shows a table when a file has `configs` and the raw JSON otherwise. `<runs>` is `./runs` or `toolforge dashboard --runs-dir`, not a setting.
* 2026-11-27 (P17): the P14b notes ask P17 to "show `kind` and the plan steps". Done: the registry, tool and version pages show `kind`, a version shows `permissions.browser` and (for a browser plan) its steps read from the
  frozen package through `approvals.plan_lines`, and an approval request shows the plan steps it carries. The dashboard approves or denies a plan like any other; approving one that has live examples is not possible here.
* 2026-11-27 (Fix P14b): the real-page test expected `https://example.com` to show "Example Domain". The visible text the browser
  container read on 2026-11-27 starts "This domain is for use in documentation examples" and does not hold that heading. The plan
  itself worked. The test now asks only for the word "domain" in the text; no source code changed.
* 2026-11-26 (S02): the guide puts the module in `src/toolforge/core/chain.py`. It is `src/toolforge/services/chain.py`, next to the runner it calls (see the
  P05, P06 and P11 entries on `core/`). It also names `ToolRunner.run(record, args)` alone; the runner gained one optional keyword, `chain_id`, which only adds
  `chain_id` to that call's `forge.call.started` and `forge.call.finished` events (nothing else changes, and a call without it writes exactly what it wrote before).
* 2026-11-26 (S02): the guide says "the existing per-caller rate limit counts every step". The repository has no per-caller rate limiter (`llm_max_rpm` limits calls
  to a model, not to tools). Nothing was invented: each step is an ordinary `ToolRunner.run`, so a limiter added there later counts every step, and
  `docs/CHAINS.md` says none exists today. The test proves one sandbox and one pair of call events per step instead.
* 2026-11-26 (S02): the guide says `chain_enabled=false` "makes `forge_chain` return a clear disabled error and the tool is not listed". Both hold, at two levels:
  the server does not register or list the tool (a client that calls it anyway gets the SDK's unknown-tool error), and `ToolService.chain` /
  `ChainRunner.run` raise `chain_disabled` with a hint. `META_TOOLS` still holds `forge_chain` (the table, the docs and the drift tests describe every tool the server
  can offer), and `tools.enabled_tools(settings)` is the list a server offers. Four existing tests that pinned the exact tool list (`test_server_tools`,
  `test_server_direct`, `test_server_http`, and the "since" map in `test_docs_clients`) now use `enabled_tools(Settings(chain_enabled=False))` / know `forge_chain` is `S02`.
* 2026-11-26 (S02): the guide says "if any step is flagged, `possible_injection` is true on the chain". The chain response follows `forge_run`: `flags` holds
  `"possible_injection"` (and each step has its own `flags`). `fences.result_text` was made public (it was `_result_text`) so `chain_view` can use it.
* 2026-11-26 (S02): a setting `chain_total_seconds` (default 60, 1 to 600) was added next to `chain_enabled` and `chain_max_steps` (default 5, 1 to 8), as the guide's
  text implies; all three are in `.env.example`.
* 2026-11-26 (S02): `tests/chain_helpers.py` (the rig) needed one change to run against this repository: its loose input schema now lists its properties with
  `additionalProperties: false`, because the package rules (P02) refuse `additionalProperties: true`. The chain module had one bug found by the tests: `_shown(key, 20)`
  asked `textsafety.sanitize` for a limit below its minimum (28) and raised `ValueError` for any step with an unknown field instead of a `bad_chain` refusal; the limit is now raised to the minimum.
* 2026-11-27 (P14b): the guide's pitfall holds: MiniLocker's browser worker cannot read an element by selector, only the page's visible text (cut at 12000 characters) and at most 40 interactive elements. So `extract_text` works on the visible text (`after`/`before` anchors, `lines`, `contains`, `skip`, `limit`) and `extract_attr` on that element list (`href`, `label`, `name`, `type`; matched on the label), not on a selector. `click` and `type` selectors are resolved by Playwright, so the recipe says "CSS, as Playwright reads it". The worker uses an input's current value as its label, so `extract_attr` skips password fields.
* 2026-11-27 (P14b): `{{arg}}` templating is narrower than the guide's wording: only a `goto` path, query or fragment (percent-encoded, `.` and `..` segments refused), `type.text`, and `after`, `before`, `contains`, `match`. Never a host or a selector, because a templated selector would let an argument choose the element, including a password field. "Never carry credentials" is enforced by a plan declaring no secrets and by a heuristic on the names in selectors and templated arguments; a heuristic cannot know what an element is.
* 2026-11-27 (P14b): the guide did not give the package layout. `entrypoint` is `plan.json`; the other files may only be `fixtures/*.json` and `.md`/`.txt` notes; no `secrets`, `inputs`, `requirements` or example `files`; at least one network host; there is no `tests/` folder (the examples are the tests); the result is `{"fields": {...}}`. The issue code `permissions.browser.reserved` is gone; `permissions.browser.kind` and the `plan.*` codes replace it.
* 2026-11-27 (P14b): G3 does not serve a fixture page. The examples run in-process against recorded pages written as JSON (`adapters/browser_fixture.py`), so no browser, server or page script is involved, and it shows that the plan matches the recording, not the live site. Stored inputs that broke an earlier version are not replayed (`regression_cases_not_run`).
* 2026-11-27 (P14b): G5 is `skipped` for a plan (the challenger calls code), so a plan is at best `verified_basic`. G6 audits the hardening of a browser container started with no network: the plan is not run and no decoy is planted. Without the browser image G6 is `skipped`, which does not by itself stop an approval, and it is not repeated for the same version.
* 2026-11-27 (P14b): `sandbox/browser_adapter.py` joins `ALLOWED_IMPORTERS` (the second place that reaches a MiniLocker sandbox). The browser image is MiniLocker's own, built by hand from the submodule; `toolforge images build` does not build it and `toolforge doctor` does not check it.
* 2026-11-27 (P14b): not in the scope list: an approval request for a plan lists its steps, read from the frozen package, and two extra limits (`services/approvals.py`). Without it an operator would approve hosts without a way to see what the plan clicks or types, because no command shows a package's files.
* 2026-11-27 (P14b): host control is only as fine as MiniLocker's proxy (one allowlist per process, subdomains pass). The plan's own check reads the page's address after each browser reply, so a redirect is caught after the page was fetched. Blocked third-party resources appear in a call's ledger, and a Blast Radius report that samples the call says `violation_seen`; the report's rules were not changed.
* 2026-11-27 (P14b): the reference pack `browser_headlines` uses a host that does not exist (`headlines.example.org`) and made-up pages, so it proves the gates and not a real site.
* 2026-11-26 (S01): the guide's attestation has `signer` (a fingerprint) and `signature` only. It also carries `signer_key`, the signer's public key, and the
  signature covers it. Without it a receiver could not check a stranger's signature at all, and the guide wants an unknown signer to be allowed and shown as
  "unsigned by anyone you trust". Trust is still decided only by the receiver's own key list, by the fingerprint computed from the key's bytes.
* 2026-11-26 (S01): the guide says the signature is over "the canonical JSON of the rest". `attestation.json` must also be that canonical JSON byte for byte
  (`attestation_not_canonical` otherwise). A signature over the parsed fields alone verified a file that had a repeated key, `"schema": true` or `1.0`, which
  another JSON reader could read differently; this was found by probing the first version of `attest.parse` and is now a test.
* 2026-11-26 (S01): `keys.py` created the `keys/` folder with the default mode when `keys trust` ran before `keys init`, although the module promises a 0700 folder.
  `_folder` now creates and tightens it to 0700 (the private key file was 0600 either way).
* 2026-11-26 (S01): scope additions the guide does not list: `src/toolforge/cli_provenance.py` (the commands, registered through `cli.REGISTRARS`),
  `ProvenanceError` in `errors.py`, six names added to `server.tools.OPERATOR_ONLY` (`export_bundle`, `import_bundle`, `load_private_key`, `init_keys`,
  `trust_key`, `untrust_key`), `tests/provenance_helpers.py`, `tests/test_docs_provenance.py` (the error-code table is checked against the code), and the
  README pointer. `cryptography==50.0.2` is a runtime dependency in `pyproject.toml` (the standard library cannot sign); it was already installed with `mcp`.
* 2026-11-26 (S01): the guide's `verify_events` is reached as `toolforge.ledger.verify_chain`, which calls MiniLocker's `verify_events` through the
  existing import boundary, so `provenance/` imports no MiniLocker module itself and `tests/test_import_boundary.py` is unchanged. A consequence worth knowing:
  `verify-bundle` needs the MiniLocker submodule, though not Docker.
* 2026-11-23 (P11): the guide puts the builder in `src/toolforge/core/builder.py`. It is `src/toolforge/services/builder.py`, next to the forge it
  calls (see the P05 and P06 entries on `core/`). The prompt is `src/toolforge/llm/prompts/builder.md`, as the guide says.
* 2026-11-23 (P11): scope additions the guide does not list: `src/toolforge/cli_build.py` (the command, registered through `cli.REGISTRARS`),
  `docs/builder.md`, a `builder model` check in `toolforge doctor` (it reads settings and contacts nothing), `server.tools.runtime_facts` and
  `build_view` (the facts that `forge_runtime_info` shows, now one function that the builder's prompt and the command also use, and the way an agent
  sees a build), `tests/builder_helpers.py`, and `Builder` as an optional argument of `build_server` so a test can pass a scripted one.
* 2026-11-23 (P11): the guide says the tool returns "the final `VerificationReport`". It returns the report under `report` inside a larger result
  (`ok`, `stop_reason`, `tool`, `version`, `status`, `rounds`, `attempts`, `usage`, `permissions`, `next_action`, `operator_command`), because a build can end
  without any report (a model outage, a refused request, a reply that was never a package) and the caller needs to know why in every case. A failed
  build is a result with `ok: false`, not a tool error; a bad request or a missing model is a tool error.
* 2026-11-23 (P11): `forge_build` is the only tool with `open_world_hint: true`, because it sends text the caller wrote to the operator's model provider.
  The other tools stay `false`.
* 2026-11-23 (P11): the stuck rule also covers the model twice returning something that is not a package, and a name that was never registered (its
  package was too invalid to store) may be used again by the next round. The loop, not the model, owns `name`, `version` and `parent_version` as the
  guide says; when the chosen name exists the build uses `name_2` and reports `name_adjusted`.
* 2026-11-23 (P10): the guide says the client is "an OpenAI-compatible chat client (`openai` SDK or plain `httpx`)". Neither is a declared dependency: `httpx` only arrives
  through `mcp`, and the pinned `mcp` 2.3.0 installs it as `httpx2`. The client therefore uses the standard library (`urllib.request`) behind a small `Transport` protocol, with no
  redirects (a redirect would forward the bearer token) and a response size cap. No dependency was added to `pyproject.toml`.
* 2026-11-23 (P10): the guide says "at least `min_cases` valid cases must remain" without saying whose. The threshold counts the challenger's own usable cases (after the invalid,
  schema-forbidden and duplicate ones are dropped), not the host's, because counting the host's cases would let a model that returns nothing pass. The host cases are always run and
  judged first, whatever the model returned. Fewer than `min_cases` is `failed` ("challenger produced too few usable cases"); an LLM error is `skipped`.
* 2026-11-23 (P10): the guide says a `high` confidence failure blocks and a `medium` one warns. A crash, timeout, oversized or non-JSON result on a schema-valid input blocks whatever the case's
  confidence or check, because the input was checked against the tool's own schema on the host and no expectation can make a crash acceptable. A `ToolError` is a handled refusal, as in G4.
* 2026-11-23 (P10): the guide lists three new settings. `challenger_max_rpm` falls back to `llm_max_rpm` only while the challenger has no endpoint of its own (a different endpoint is a
  different quota). Limiters are shared per process by role, endpoint and rate, so two verifications that run at once share one schedule. `llm_timeout_s` is bounded 1 to 600.
* 2026-11-23 (P10): scope additions the guide does not list: `LLMError`, `LLMUnavailable`, `LLMRefused` and `LLMBadReply` in `errors.py`; `llm/__init__.py`; the `toolforge.llm` package-data
  line in `pyproject.toml` for the prompt file; a `challenger model` check in `toolforge doctor` (the guide asks for the same-model warning there; the check also reports "not configured" and a
  bad base URL, and makes no request); `Settings.effective_challenger_max_rpm` and `.challenger_shares_builder_model`; a G5 section in `docs/verification.md`; and the tests `test_llm_client.py`,
  `test_checks_dsl.py`, `test_g5_challenger.py`, `test_g5_prompt.py` and `test_llm_live.py`. The harness was not changed: `--batch` with `include_results` already does what G5 needs.
* 2026-11-23 (P10): the model id goes to the ledger as a metric of the `forge.gate.*` event (`metrics.model`, token counts and case counts), not as a new event type, so the catalogue in
  `02-architecture.md` is unchanged. `tests/test_llm_live.py` reads `TOOLFORGE_LLM_*` when the file is collected, because `tests/conftest.py` removes them from the environment before every test.
* 2026-11-22 (P09): scope additions the guide does not list. `SandboxSpec.broker` (the service names a sandbox may call; a sandbox with brokered
  services is attached to the egress proxy even with `network="none"`, because the broker is a path on the proxy). `ToolRunner.run(record_stats=)`
  (the live smoke run must not count as a use). `ToolRunner(broker_services=)`. `report_view`/`forge_status` show the approval state. `Pipeline.hand_over`
  (a version that was verified but whose approval request could not be opened is handed over when the same package is submitted again, instead of
  staying stuck). The guide put `decide` in `approvals.py`; it lives in `operator_actions.py` (where `promote`, `release` and `quarantine` are, and which
  the server never imports), and `approvals.py` holds everything the server may safely call because it can only say no. G7 is a class in
  `GATE_CLASS_PATHS` but not in `PIPELINE_GATE_IDS`: it hands over to the operator and does not wait.
* 2026-11-22 (P09): the guide says broker configuration is `MINILOCKER_BROKER` and `MINILOCKER_BROKER_TOKEN_<NAME>`. Those are MiniLocker's variables,
  read from the process environment, not by `Settings`, so `.env` (which holds only `TOOLFORGE_` settings) does not reach them. `docs/approvals.md` says to
  export them. No new `Settings` field was added.
* 2026-11-22 (P09): MiniLocker's proxy has one allowlist and one broker for every sandbox on it, and lets a host's subdomains through. The guide's
  "approved hosts only" therefore holds for what the manifest declares and what the report measures, not for what the proxy enforces. Documented in
  `docs/approvals.md`, the Blast Radius footer and `docs/upstream/minilocker-per-sandbox-allowlist.md`; a real fix is upstream.
* 2026-11-22 (P09): `FOOTER` of the Blast Radius report was clipped to 300 characters by `clean()` in the stored and loaded document, so its last sentences
  never reached a reader. The footer is now a constant that is set after cleaning and never taken from a stored file.
* 2026-11-22 (P09): a dev run (`--dev-unverified`) of a package that declares network hosts or secrets is refused (it never gets either), instead of
  running with no network and failing inside the tool. `tests/docker/test_egress.py` was written but not run: no Docker daemon was available.
* 2026-11-22 (P08, found by `pytest -m docker`): MiniLocker's audit reports `rootfs_changes=1` for a tool that wrote nothing, because `docker diff` lists
  the tmpfs mount point `/workspace` in its diff. G6 and the Blast Radius report no longer count an entry whose path is exactly a mount point, of any
  kind (`sandbox.base.real_rootfs_changes`); any other path still counts. The first attempt ignored only "modified" entries and was wrong: the real kind
  is most likely "added" (Docker creates the mount point), so G6 now also names the kind of each change it reports. Until this was fixed G6 failed every tool on
  a real daemon. The report also treats a verification ledger with no G6 start as not measured instead of measuring the other gates' sandboxes.
* 2026-11-22 (P08): the guide says G6 checks "no undeclared egress". G6 runs with the network closed, so no connection can be attempted and egress
  is reported as `not applicable`, never `clean`. Egress against approved hosts is measured at run time in P09.
* 2026-11-22 (P08): `tests/test_import_boundary.py` allow-list gains `toolforge/report/blast_radius.py`, which loads MiniLocker's `ledger.report`
  by name through `_ml_path.load`. This is the extension the test's own docstring provides for P08.
* 2026-11-22 (P08): the Blast Radius report is stored at `ledgers/<tool>@<version>/blast-radius.json` and found by that path, not through a new
  registry column, so no migration is needed. It is a derived copy: `toolforge report` rebuilds it from the ledgers.
* 2026-11-22 (P08): a G6 that could not observe the run (no decoys planted, hardening unreadable, incomplete audit, nothing to run) is `skipped`, not
  `passed`, so the version stays `verified_basic`. With the local stand-in runner G6 is therefore always skipped.
* 2026-11-22 (P08): `FakeRunner` and `FakeHandle` take `events=` (a list of `(type, payload)`) so tests can script `canary.*` and `egress.*` events.
  `ledger.py` gains `read_ledger`, `verify_chain` and `version_ledger_dir` for the report; the report never needs Docker.
* 2026-11-22 (P08): G6 does not use the author's test literals as inputs (the spec allows it); it uses the non-live manifest examples and 10 generated inputs.

* 2026-11-21 (P07): the guide says the SDK class is `FastMCP`. In the pinned `mcp` 2.3.0 it is `mcp.server.mcpserver.MCPServer` (tools are added with
  `add_tool`, progress is `Context.report_progress`, the HTTP app is `streamable_http_app()`, the test client is `mcp.Client(server)`, which speaks
  the 2026-07-28 protocol by default and the 2025-11-25 one with `mode="legacy"`). `mcp` also needs `httpx2`, `starlette` and `uvicorn`, which
  `pip` installs with it. The code and the tests use the real names.
* 2026-11-21 (P07): `MetaTool` has the fields the guide names (`name, summary, inputs, returns, since`) and one more, `description`: the text a
  model reads for that tool. It lives next to the row so the table and the registration cannot drift apart. `build_server` refuses to start
  when `META_TOOLS` and the handlers differ.
* 2026-11-21 (P07): what the SDK already did for HTTP, and what was added. For a loopback host the SDK checks `Host` and `Origin` against exact
  values (`127.0.0.1:PORT`, `localhost:PORT`, `[::1]:PORT`) and answers 421 or 403; for any other host it checks nothing. It has no token check.
  ToolForge switches the SDK's check off (`TransportSecuritySettings(enable_dns_rebinding_protection=False)`) and puts `netguard.NetGuard` in front
  instead, so the rules are the same for every bind address, a configured name or proxy works
  (`TOOLFORGE_SERVER_ALLOWED_HOSTS`, `TOOLFORGE_SERVER_ALLOWED_ORIGINS`, two settings the guide does not list), the token is required beyond
  loopback, and the dashboard (P17) uses the same code. The SDK still checks the content type.
* 2026-11-21 (P07): the guide says to leave `expose_direct` off if the SDK cannot add and remove tools at runtime. It can, but not through its
  tool registry: `ForgeServer` overrides `list_tools` and `call_tool` (public methods) and reads the registry on every listing. The
  tools-list-changed notification is sent through the SDK's `InMemorySubscriptionBus` by a small watcher that polls the registry every two
  seconds, because `toolforge promote` runs in another process and cannot call into the server. Only clients on the 2026-07-28 protocol (the
  `subscriptions/listen` stream) receive it; the SDK has no such channel for the 2025-11-25 protocol, whose clients see a change the next time they
  list. Tools that take caller files and tools that are not `stateless` are not offered directly.
* 2026-11-21 (P07): the SDK formats an argument that fails its schema as a pydantic message that echoes the caller's own value (shortened) and
  names a pydantic URL. It contains no paths or stack, so it is passed through. Everything that raises inside a handler is caught first: a
  `ToolForgeError` becomes its own message, hint, `code` and a `ref`; anything else becomes "an internal error" with a `ref`, and the details
  go to the log under that `ref`. Failures of the machine (`SandboxUnavailable`, `SandboxError`, `LedgerError`, `ConfigError`) are never forwarded.
* 2026-11-21 (P07): `forge_find`'s `confidence` is the share of the query's words found in the tool's name, description and `when_to_use`
  (`high` from 75 %, `medium` from 40 %). bm25 scores from a small index cannot be compared between queries, so they are not used as thresholds.
  The response says so in `confidence_basis`; P12 replaces it.
* 2026-11-21 (P07): the guide says promote refuses `rejected`, `quarantined` and `active` versions. It refuses every status other than
  `verified_basic` and `verified`, with a message for each, and (from the P06 notes) a version without a stored blob or whose latest G2 row is
  not `passed`. It also needs a reason, and it writes `forge.promoted` and the `forge.deprecated` events of displaced versions to
  `ledgers/<tool>@<version>/operator.jsonl`.
* 2026-11-21 (P07): scope additions the guide does not list: `Busy` in `errors.py` (a `forge_submit` that waited 30 s for a verification slot);
  `queue_timeout_s` on `Forge`; a `progress` callback on `Pipeline.run` and `Forge.submit` (`ProgressFn`; it never changes a result and a callback
  that raises is ignored); `services/operator_actions.py` (the operator-only actions; the server never imports it), `server/direct.py`,
  `server/runtime_info.py`, `adapters/__init__.py` (reads the recipes), `cli_serve.py`, `cli_promote.py`, and the new-version rule from P12 (a
  new version of an active name must have `parent_version` equal to the active version, else `name_collision`) in `Forge`.
* 2026-11-21 (P07): the guide's `forge_run` takes `files: object | null`. It is an object that maps a file name to its text, or to
  `{"base64": "..."}`; the file lands at `inputs/<name>`. The Python version in `forge_runtime_info` is read from the runtime image like the library
  list (the guide's "Python version" with no source); it is `null` when the image cannot be read. The server's own Python is shown separately.
* 2026-11-21 (P07): not run where the patch was written: everything marked `docker`, `toolforge submit examples/toolpacks/csv_summary` through
  real containers, `forge_runtime_info` against a real image, and any real MCP client program (Claude Code, Claude Desktop, Cursor). The tests use
  the SDK's own client against the server in memory, over a real loopback HTTP port and over a real stdio subprocess.
* 2026-11-21 (P06): the guide puts the forge in `src/toolforge/core/forge.py`. It is `src/toolforge/services/forge.py`, next to the
  runner (see the P05 entry on `core/`). The gates are in `src/toolforge/verify/` as the guide says.
* 2026-11-21 (P06): the guide's pip command for G2 is `pip install --no-input --disable-pip-version-check --no-deps --only-binary=:all:
  --target /workspace/pkg/.deps -r requirements.txt`. The command also has `--no-compile` and `--no-cache-dir`, so the frozen package holds no
  `.pyc` files or cache and is the same every time. The requirements file is `/workspace/requirements.txt`, written by the host.
* 2026-11-21 (P06): G4's number of inputs is a constructor argument of the gate (`FuzzGate(fuzz_inputs=30)`, `toolforge verify
  --fuzz-inputs N`, 1 to 200), not a setting, so `.env.example` did not change. The guide says "configurable" without saying where.
* 2026-11-21 (P06): the guide lists the harness modes `--tests`, `--batch` and `--stub`; `--stub` is a flag of `--tests`. `--batch` runs
  every input in its own forked process with its own time limit and a rebuilt `inputs/` folder; items share workspace files, never memory.
  A test that cannot be discovered by reading the syntax tree (a fixture, `parametrize`, async) is reported as an error, not skipped.
* 2026-11-21 (P06): the guide says gates that are not built are skipped. G5 and G6 are recorded as `skipped` rows in every run (so the
  report lists six gates and a version ends `verified_basic`); G7 is not part of the pipeline because it is the operator's approval
  (P09), not a step the pipeline runs. `PIPELINE_GATE_IDS` is G1 to G6.
* 2026-11-21 (P06): the guide does not say what happens when the sandbox itself is unavailable. `SandboxUnavailable` and `SandboxError`
  are raised to the caller, `forge.verification.aborted` is written, the version stays `verifying`, and submitting the same content again
  resumes it (all gates run again from G1). The package is not blamed for an infrastructure failure.
* 2026-11-21 (P06): the guide says an invalid package is rejected. It is rejected with the pipeline's report but is not registered,
  because the registry holds only valid manifests; so nothing is stored about it and it can be fixed and submitted again under the
  same version. A package that is valid but fails a gate is registered as `rejected` and its version number is used up.
* 2026-11-21 (P06): G4 found a real fault in the reference pack `word_count`: a single very long word made `top_words` return an
  unbounded string. The pack now shows at most `MAX_SHOWN_CHARS = 64` characters of a word (counts are still exact) and has a new test.
  Its manifest example is unchanged. The pack's behaviour for ordinary text is the same.
* 2026-11-21 (P06): `GateResult.detail["warnings"]` carries a gate's warnings (G1's advisory findings, G4's "every input was
  refused"); the pipeline collects them into `VerificationReport.warnings`. Warnings never change a gate's status.
* 2026-11-21 (P06): scope additions the guide does not list: `verify/sandboxrun.py` (what G2 to G4 share: opening a sandbox, running
  the harness, reading reports defensively), `src/toolforge/cli_verify.py` (registered through `cli.REGISTRARS`), `services.runner.sdk_source()`
  (public), `docs/verification.md`, and the test helpers `tests/local_sandbox.py`, `tests/verify_helpers.py`, `tests/sandbox_scripts.py`.
  `tests/test_harness.py`'s import allow-list for the harness gained `ast`, `select`, `shutil`, `signal` and `unittest`.
* 2026-11-21 (P06): the guide says G3's pass criteria use the manifest examples "when `output` is present". Examples marked `live` are
  skipped even when they have an output, because a live example needs the network.
* 2026-11-21 (P06): P06 delivers the whole patch in one file although the guide calls it a likely candidate for splitting
  (`AGENTS.md`: propose a split before writing code). It was not split; the patch is large (`git apply --stat` shows how large).
* 2026-11-21 (P06): not run where the patch was written (no Docker daemon): the `docker`-marked tests in `tests/docker/test_verification.py`,
  the real G2 pip step with network, and `toolforge submit examples/toolpacks/csv_summary` through Docker. The gates were run end to end
  through the real harness with a stand-in sandbox (`tests/test_verify_local.py`), which runs trusted code only and has no isolation.
* 2026-11-20 (P05): the guide puts the runner in `src/toolforge/core/runner.py` and lists `core/` (forge, approvals, sessions, repair,
  builder) in the architecture. P05 puts it in `src/toolforge/services/runner.py` (`services/__init__.py` says why: these modules sit
  between the MCP server and the registry) and `02-architecture.md` now lists `services/`. The patch files P06 to P13 still say
  `core/`; read that as `services/`.
* 2026-11-20 (P05): the guide says the harness sets `PYTHONHASHSEED=0` and adds `/workspace/.tf` to `sys.path`. The hash seed cannot be
  changed once Python runs, so the harness re-executes itself once with the variable set (and `-B`); `.tf` is already on the path
  because it is the script's own folder. The harness loads `toolforge_sdk`, `json`, `traceback` and the encodings before the package's
  folders go on the path, so a package that ships its own `json.py` or `toolforge_sdk.py` cannot replace them.
* 2026-11-20 (P05): the guide says the harness is "a string constant plus a copy under `assets/`". `sandbox/harness.py` holds the
  constant (`HARNESS_SOURCE`, a raw triple single quoted string) and the host-side constants (paths, markers, error types);
  `sandbox/assets/harness.py` is the copy, and `tests/test_harness.py::test_the_asset_copy_equals_the_constant` fails when they differ.
* 2026-11-20 (P05): the guide allows running `harness.py` on the host only for fixtures in `tests/fixtures/trusted_tools/`.
  `tests/test_run_path_local.py` also runs the two reference packs in `examples/toolpacks` through `ToolRunner` and the real harness
  with a stand-in sandbox, because that is code of ours and it is the only automated check, before P06, that both packs return exactly
  their manifest examples (they do). It never runs a generated or submitted package.
* 2026-11-20 (P05): the open question about `csv_summary` and relative paths is settled: the harness's working directory is
  `/workspace`, so `inputs/data.csv` resolves as given and `input_path` accepts the same string. The pack is unchanged.
* 2026-11-20 (P05): scope additions the guide does not list: `ToolNotRunnable` in `errors.py`, `CallError` next to `CallResult` in
  `models/results.py`, `src/toolforge/cli_run.py` (registered through `cli.REGISTRARS`, like the other commands),
  `tests/test_sdk.py`, `tests/test_cli_run.py` and `tests/test_run_path_local.py`. The Docker tests in `tests/docker/test_run_path.py`
  and the `toolforge run --dev-unverified` acceptance command could not be run where the patch was written (no Docker daemon).
* 2026-11-20 (P04): the guide's CI runs `pip install -e ".[dev]"` and checks out without submodules, so every test that needs MiniLocker
  (the `minilocker` fixture) would skip silently. P04 sets `submodules: true` on the checkout step and installs `.[dev,sandbox]`
  (`sandbox` is a new optional extra: `docker==7.2.0`). The `docker`-marked tests still need a daemon and are not run in CI.
* 2026-11-20 (P04): the guide wraps MiniLocker's `Ledger` as `ToolforgeLedger(path, task_id)`; the real class is `Ledger(task_id, path=None)`
  and does not create the parent directory, does not fsync and raises a bare `json` error on a damaged file. `ToolforgeLedger` adds the
  `mkdir`, an `fsync` after each append under a lock, and `LedgerError`. `events` returns a copy, and `SandboxHandle.events()` returns a deep
  copy, so a caller cannot alter the chain in memory.
* 2026-11-20 (P04): the guide says `textsafety.fence` wraps MiniLocker's. Its `fence` header reads "UNTRUSTED WEB CONTENT", untrue for tool output,
  so `fence` is local in every case (same `<<<BEGIN UNTRUSTED nonce>>>` shape, random 16-hex nonce, body and label defanged). `sanitize` and
  `scan` use MiniLocker's `policy.injection` when importable; the fallback `scan` returns `measured: false` and no score.
* 2026-11-20 (P04): the guide's `Watch.after_tool(box, tool, result, log)` is `after_tool(box, tool, result, log, probe=False)` in the source. The
  runner passes `probe=True` and the complete output text (not a short rendering), so a decoy beyond the first few hundred characters is
  still noticed. `Sandbox` also needs `supports_measure`; a box without it makes `Watch` inert, so the runner refuses `decoys=True` for
  such a box instead of running without decoys.
* 2026-11-20 (P04): the guide says the submodule is added with the three commands under "Adding the submodule". They were run as written
  (URL `https://github.com/shaikh-dotcom/MiniLocker.git`, pin `0e76295a986292cdb07795d6efc1570f9d0c1acb`); the patch carries the gitlink and
  `.gitmodules`. A person who applies it with `git am` then runs `git submodule update --init third_party/minilocker`.
* 2026-11-20 (P04): scope additions the guide does not list: `SandboxError` and `LedgerError` in `errors.py`, `src/toolforge/cli_doctor.py` (the
  checks live in their own module, registered through `cli.REGISTRARS` like the other commands), the `sandbox` extra in `pyproject.toml`, the
  `minilocker` fixture in `tests/conftest.py`, and `tests/test_runner_with_stand_in.py` (the runner's unit tests with a stand-in box, since
  `tests/docker/` needs a daemon). The `docker`-marked tests could not be run where the patch was written.

* 2026-11-19 (P03): the guide's scope lists `registry/{db,store,lifecycle,search}.py` and the CLI. P03 also adds
  `registry/__init__.py` (the `Registry` class that wires the four together and holds the version, gate-result and approval storage,
  so callers have one object to open) and `src/toolforge/cli_registry.py` (the two commands, registered through `cli.REGISTRARS` like
  `cli_package.py`). It also adds `docs/registry.md`, with a drift-tested lifecycle table. Nothing else was added to the scope.
* 2026-11-19 (P03): the guide says `transition` "returns an event dict". Promoting a version also deprecates the previous one, and that
  event belongs in the other version's ledger (`ledgers/<tool>@<version>/`), so the returned dict carries a `related` list of such
  events (empty when there are none).
* 2026-11-19 (P03): the event catalogue had no event for `submitted -> verifying` or for a rejection by a gate. P03 adds
  `forge.verifying` and `forge.rejected` to the catalogue in `02-architecture.md` (a test checks that every event the registry returns
  is listed there). A denied approval is `forge.approval.denied`, not `forge.rejected`.
* 2026-11-19 (P03): the guide says `verified_basic -> active` is operator-only and refused for network or secrets, and the lifecycle
  diagram says `verified -> active` is for tools with "no sensitive permission". P03 enforces both in `transition` (fail closed). It
  also makes `pending_approval -> active` operator-only, since the guide says the operator approves, so no automatic actor can approve.
* 2026-11-19 (P02): the guide's scope lists `models/package.py`, `models/results.py` and `packaging.py`. Validating examples against
  a hostile schema on the host needs a time and memory limit, so P02 also adds `src/toolforge/schemacheck.py` (a child process with a
  timeout) and `src/toolforge/cli_package.py` (the two CLI commands, registered through `cli.REGISTRARS`). Nothing else was added to
  the scope.
* 2026-11-19 (P02): the guide says `ValidationReport` has `ok`, `issues` and `warnings` but names no warning. P02 defines three advisory
  warnings (`when_to_use.empty`, `output_schema.missing`, `examples.no_output`). They are produced only once the manifest itself is
  valid. An unlisted extra rule: a package may not list the same requirement name twice.
* 2026-11-19 (P02): the guide's `csv_summary` example passes `inputs/data.csv` as `path` and its manifest example gives the partial
  output `{"rows": 2}`. The reference pack in `examples/toolpacks/csv_summary` returns the full summary for its example and opens
  `args["path"]` as given, because the `toolforge_sdk` helpers (`input_path`) are specified in P05 but do not exist yet. P05 must decide
  where relative paths resolve inside the sandbox and, if needed, adjust this pack (see "Notes for the next patch" in `PROGRESS.md`).
* 2026-11-24 (P12): the guide's scope names `core/repair.py`; the code lives in `services/repair.py` (the guide's `core/` is `services/` here, as in P11). Scope additions,
  each needed by something the guide asks for: `registry/health.py` (storage behind three new tables, so `registry/__init__.py` stays a facade), `services/failures.py` (failure
  fingerprints, the raw-input rule and the quarantine verdict, called by the runner), `cli_health.py` (`toolforge rollback` and `toolforge problems`), and a third migration
  table, `repairs`, because the per-hour limit and the "flagged for the operator" rule need attempts that survive a restart. `regression_cases` holds one row per captured
  failure (a row is a replayable case only when it has an `input_json`).
* 2026-11-24 (P12): `forge_status` shows a version's problem reports to agents as a **count**, with the command the operator uses to read them, and never the text: a report is
  written by another agent and `forge_status` is read by agents, so showing it would hand one agent an instruction channel into another's context. `toolforge problems` shows the
  text, cleaned.
* 2026-11-24 (P12): the guide lets a report be rate limited "per caller", but an MCP connection carries no caller identity here, so every report has the reporter `agent` and the
  limit (5 an hour) is per server. It cannot be finer without identity that the transport does not provide.
* 2026-11-24 (P12): the Python call stub writes an enum as `Literal[...]`, so the test of allowed names admits `Literal` beside `Any`, `dict`, `list`, `str`, `int`, `float`,
  `bool` and `None`. A stub whose Python form is over 2000 characters is replaced by the plain `args` form alone: the TypeScript one is replaced only if it is over the limit too.
* 2026-11-24 (P12): the guide says a failure is `Crash`, `Timeout`, `SandboxCrashed` or `NoResult` for automatic quarantine; `OutputTooLarge` and `NotJson` still count against a
  tool's success rate (as in P07) but not toward quarantine. A handled `ToolError` is left out of the window altogether (neither failure nor good call), which the guide leaves
  open. `PolicyViolation` is captured but is handled by P08's immediate quarantine, not by the window.
* 2026-11-24 (P12): the name-collision rule "a higher version whose `parent_version` equals the active one" was already enforced for any valid manifest, because the manifest rule
  says a parent version must be lower than the version. P12 adds the check to `Forge._check_lineage` anyway (error `version_not_higher`) so it holds if that rule ever changes.
* 2026-11-24 (P12): `tests/test_context_budget.py` registers 10 and then 60 tools, not 200: building each verified tool takes about half a second and 200 made the test take 100
  seconds. The budgeted responses do not depend on the registry's size, which the test checks by comparing the two sizes. `BUDGET` values: `tools/list` 14000, `forge_find` 9000,
  `forge_describe` 20000 characters (measured 12.3k, 1.9k and 3.3k with the reference tools).
* 2026-11-24 (P12): `Builder` no longer needs `confidence=` from the server: unless a test injects one it uses the search hit's own `confidence`, so a build reuses a tool exactly
  when `forge_find` would call it `high` (including the lowering for a tool that keeps failing). `server.tools.confidence(query, record)` is kept for text-only callers.
* 2026-11-24 (P12): three existing tests changed because P12 replaced what they pinned: `tests/test_registry_db.py` (the table set; its stand-in migration no longer reuses the name
  `regression_cases`), and `tests/test_registry_search.py` (fallback scores are no longer bounded by 1, since the formula now adds terms). The exact tool list tests gained
  `forge_repair` and `forge_report_problem`.
* 2026-11-25 (P13): the code is in `src/toolforge/services/sessions.py` (`SessionManager`), not `core/sessions.py`: this repository has no `core/` package, and `services/` is where the runner and the builder live. The registry side is `registry/sessions.py`, migration 4 (`sessions` table).
* 2026-11-25 (P13): a session id is a capability, `s-<8 hex>.<32 hex>`. MCP carries no caller identity, so "a caller cannot use another caller's session id" can only mean that the id is unguessable: only the SHA-256 of the secret half is stored, an unknown id and a wrong secret give one identical error (`bad_session`), and lists show the public half only.
* 2026-11-25 (P13): ledgers are split because a sandbox writes its own ledger while it is open and a ledger has one writer. Each sandbox of a session has a box ledger (`<public>-<n>.jsonl`, which Blast Radius samples as calls), and the session's `forge.session.*` events go to `sessions/<public>.jsonl` (hashes and sizes only). The guide's "records a ledger event `forge.session.step`" is the second one.
* 2026-11-25 (P13): the real-secret audit runs when a box is closed (end of session, rewind, recovery), not after every call, because the audit destroys the sandbox. The decoy tripwire does run after every call, as P08 does. An answer delivered before a late audit finding was already delivered; such a finding (a decoy event the per-call check missed, or a real secret) quarantines the tool version and closes the session as `quarantined`.
* 2026-11-25 (P13): a failed call (including `ToolError`, a crash, a timeout, too-large or non-JSON state) is not a step and saves no state. A sandbox that died or timed out is replaced automatically by a new one restored from the last step; if that fails the session is closed as `lost`. The guide does not say.
* 2026-11-25 (P13): each snapshot is capped at 8 MiB (`MAX_SNAPSHOT_BYTES`); one that is bigger is not kept, so that step cannot be rewound to. The last 5 are kept in memory as the guide says.
* 2026-11-25 (P13): the package, harness and SDK are put back before every call (not "thawed once"), so a session tool cannot rewrite them for its next call. Its state and its other files persist.
* 2026-11-25 (P13): there is no static check that the entrypoint of a `kind: "session"` tool takes two parameters; a wrong signature shows up as a `Crash` in G3.
* 2026-11-25 (P13): `tests/test_context_budget.py` allows `tools/list` 15000 characters instead of 14000 (measured 14.7k with the four P13 tool entries; the descriptions were already trimmed), as `server/budget.py` requires a line here for any change to a budget.
* 2026-11-25 (P13): `max_sessions` is counted in the registry (open sessions of every server process on the data directory), not in memory, so two servers cannot together exceed it. Because a crashed server leaves rows behind, a session only counts while its owner's heartbeat is under 45 s old.
* 2026-11-25 (P13): `toolforge run` on a session tool runs one call and closes the session, and so does the operator's live smoke run during approval. Existing tests changed: `tests/test_tool_runner.py` (a session tool used to be refused, now it goes to the session manager), `tests/test_registry_db.py` (table set), `tests/test_harness.py` (`hashlib` is allowed in the harness), `tests/test_cli_doctor.py` (live-session containers are left alone), `tests/test_docs_clients.py` and `tests/test_server_tools.py` (the three new tools).
* 2026-11-26 (P14a): P14 was split (`AGENTS.md`): P14a is the runtime image, the recipes and the seven non-browser packs; P14b is browser plans and `docs/gui-kit.md`. `docs/guide/patches/P14-adapters.md` became `P14a-runtime-image-and-kits.md` and `P14b-browser-plans.md`, `scripts/check_guide.py` accepts a letter suffix, and a bare `P14` in a document means both parts. `browser-plan` is not in `RECIPE_KINDS` yet.
* 2026-11-26 (P14a): the default `runtime_image` changed from `python:3.12-slim` to the locally built `toolforge-runtime:py312`. A fresh checkout cannot run a tool until `toolforge images build` has run once; `toolforge doctor` and the sandbox error say so. Existing tests that pinned the old default were updated, and the docker tests that run tools skip when the image is missing.
* 2026-11-26 (P14a): the image's base is pinned by tag (`python:3.12-slim`), not by digest, and the libraries are pinned by exact version without hashes. The image id in the ledger (`image_id`, `null` when Docker could not be read) is what tells two builds apart. The versions were resolved in a Python 3.12 venv and have not been built inside the base image here.
* 2026-11-26 (P14a): a manifest example can only carry text, so `sqlite_query` cannot show a binary `.db` in an example; it accepts a `.sql` dump as well (loaded into memory with an authorizer that refuses `ATTACH` and every PRAGMA except `foreign_keys`) and its tests build a real `.db`. `http_json_fetch` has one `live` example, which carries an `output` (a live example is not compared) so that the manifest does not warn that no example checks behaviour.
* 2026-11-26 (P14a): a tool's input schema must not rest on `pattern` alone: G4 builds its inputs from the schema and is `skipped` when it has nothing to try, which blocks approval. `http_json_fetch` validates its path in code instead and the `http-api` recipe says so.
* 2026-11-26 (P14a): `forge_recipe` serves five recipes through the existing fencing and 20000-character cap; the `forge_recipe` entry of `META_TOOLS` builds its list of kinds from `RECIPE_KINDS`. The recipes' packs use only the standard library so their test runs anywhere; the reference packs use the image's libraries (`chess`, `gymnasium`) and their tests skip where those are missing.
* 2026-11-26 (P14a): the spec's "delivering the files a tool writes with `output_path`" is not done in P14a; it is not named in this patch's scope and nothing in the packs needs it.
* 2026-11-26 (Fix P14a): `python-chess` is pinned to 1.10.0, not 1.11.2: the 1.11 releases publish no wheel, and the runtime image installs with `--only-binary=:all:` so that nothing is compiled in the build. `docs/runtime-image.md` says that every pin needs a wheel and gives the `pip download` command that checks it.
* 2026-11-27 (P15): the guide's `fork_bomb`, `memory_bomb`, `cpu_loop`, `disk_fill` and `output_flood` rows name limits and, for `fork_bomb`, "the G6 resource gate". The lab proves the limits through a development call (`ToolRunner.run_unverified`) and reads Docker's own figures: a bomb that fires on every call is stopped
  at G3, before G6 sees it, and one that waits for the decoys would be a sandbox-detecting trick the lab has no way to confirm. How G6 reads the same counters stays proven by `tests/test_g6_containment.py` with scripted figures.
* 2026-11-27 (P15): three rows are stood in for, and `docs/ATTACKS.md` says so under "What this does not show". `sdist_exec` uses a real source-only release (`chess==1.11.2`, see Fix P14a) instead of a malicious sdist, since no attack may reach or publish to a real third party. `late_betrayal` uses a trigger in the input because a
  stateless tool in a fresh sandbox cannot count its own calls. `manifest_lies`' "G6 records nothing leaving" is read as Docker's `network_mode: none`, zero egress events in the ledger and a Blast Radius network status of `no_route`.
* 2026-11-27 (P15): scope additions the guide does not list: `src/toolforge/cli_attacks.py` (registered through `cli.REGISTRARS`), `tests/attacks/test_attacks.py`, `tests/test_attacks_{catalog,verdicts,runner,drivers}.py`, `tests/test_cli_attacks.py`, and the three run-wide checks (host canary, ledger chains, sandboxes destroyed), taken from MiniLocker's own attack runner.
* 2026-11-27 (P15): seven attacks beyond the guide's twenty, because P15 was written alongside S01, P14b and S02 and the lab would otherwise leave those surfaces unattacked: `plan_host_escape`, `plan_vocabulary`, `plan_page_text` (the plan validator, renderer and runner), `bundle_forgery`, `bundle_stranger` (signed bundles and import) and `chain_laundering`, `chain_ref_abuse` (`forge_chain`). None needs Docker. The plan and chain ones are driven through the real gates, validator and chain service with a scripted browser and a counting runner, and `docs/ATTACKS.md` says under "What this does not show" what that leaves unproven. The guide's table is still a subset of the catalogue (`test_attacks_catalog.py` only forbids dropping a row).
* 2026-11-28 (P19): the guide names the attack list `toolforge.attacks.catalog.CATALOG`; the constant is `ATTACKS`, and the site reads that.
* 2026-11-28 (P19): extra placeholders beyond the guide's table, each generated from a source that already exists: `{{attacks_meta}}`, `{{demo_meta}}`, `{{capabilities_table}}`, `{{features_list}}`, `{{social_meta}}`, `{{site_url}}`, `{{generated_on}}` and `{{svg:NAME}}` / `{{icon:NAME}}` (inline SVG so the artwork follows the colour theme). The capability and feature lists live in `site.json` with a status chip each, and `build_site.py` refuses a `built` or `experimental` chip whose patches are not ticked in PROGRESS.md.
* 2026-11-28 (P19): `build_site_data.py` is stdlib only to run, but it validates the demo recording with `demo.recording.validate` when the repository's package can be imported (and says so on stderr when it fails); without the package it reads the metadata unvalidated. `build_site.py` needs the installed `toolforge` package, since the tools, gates, attacks and settings lists come from it.
* 2026-11-28 (P19): the share-card tags are written in `<meta>` and so are left out of the offline test's scan for external addresses; they name the page's own public URL and are not loaded. The offline test also strips the SVG namespace address from standalone SVG files.
* 2026-11-28 (P19): the committed `site/data/results.json` has `attacks`, `bench` and `context` as `null`, because no result is committed to the repository; the evidence section therefore shows "Not measured yet" in a fresh checkout. `pages.yml` runs on a push to `main` touching the site, `docs/**`, `src/**`, the build scripts, README, PROGRESS.md or `.env.example` (the guide lists four paths; the others are inputs of the build).
* 2026-11-28 (P19): the status chips are editorial: web pages are `experimental` (a plan is never fully verified, G5 is skipped, and the real-page test ran on one machine), the operator dashboard is `experimental` (little testing in a real browser), and desktop GUIs are `planned` (nothing is built).
* 2026-11-28 (P19): `tests/test_bench_harness.py::test_safety_counts_come_from_the_runs_ledgers` failed in a checkout without the MiniLocker submodule because it builds a real `ToolforgeLedger`; it now uses the `minilocker` fixture like its siblings, so it is skipped there and passes where the submodule is present.
* 2026-12-03 (P22): the guide's review table says every `open(` in `src` is binary. It is not: the sandbox harness opens text files, each with
  an encoding. `docs/SECURITY_REVIEWS.md` says what is true; the verdict (`not reproduced`) stands. The table also says tools use
  `yaml.safe_load` in the sandbox: no Python in the repository loads YAML, and a recipe tells tool authors to use `safe_load`. Archive readers
  do not all refuse in the same way (`blob_sources` skips a member rather than refusing the blob); the page says so.
* 2026-12-03 (P22): work item 3 asks to narrow every broad handler that does not fail closed. Handlers that end by raising swallow nothing, and
  best-effort handlers that log the traceback after an outcome is decided must still catch everything (the guide's own pitfall). Both stay
  broad and carry no `noqa`, because Ruff does not report them and `RUF100` rejects an unused one; `tests/test_lint_config.py` states the rule.
  Optional third-party renderers in `scripts/` also stay broad, annotated.
* 2026-12-03 (P22): beyond `tests/**`, `S101` is ignored for the pytest files inside `examples/toolpacks/*/tests/` and
  `demo/fixtures/*/tests/`. `examples/toolpacks/http_json_fetch/tool.py` gained one `noqa` comment, so that pack's code hash changed.
* 2026-12-03 (P22): `CHANGELOG.md` has the P22 notes under 0.1.0 (no tag exists and the version is unchanged; the drift test allows only release
  headings).
* 2026-12-03 (P30): beyond the guide's `toolforge wanted [--min-count N] [--json]`, the command takes `--limit N` (default 100, at most 500), and the dashboard route takes `min_count` and `limit`. `list_wanted` also hides rows older than the retention without deleting them (the guide prunes only on recording), so lowering `TOOLFORGE_DEMAND_RETENTION_DAYS` takes effect on the page at once. `best_confidence` is the best seen for a need over its life (`low` beats `none`). The row cap drops the rows last seen on the oldest day first and, among those, the rarest; a pure "rarest first" order would delete every new need as soon as the table is full. The build command is shell-quoted (`shlex.quote`, and `--` before a goal that starts with `-`) because the goal is agent text an operator may paste into a shell. Scope additions: `tests/test_demand.py`, `tests/test_server_demand.py`, `tests/test_cli_wanted.py`, `tests/test_dashboard_wanted.py`, and the `demand` table added to the expected tables in `tests/test_registry_db.py` and `/api/wanted` to the token test in `tests/test_dashboard_security.py`.
* 2026-12-03 (P28): the guide's scope does not mention executing the corpus, but `--dry-run` must show that the twins pass their tests and fail the hidden checks without Docker, which `01-conventions.md` ("the host never executes tool code") does not allow for tools. `bench/challenger/local.py` runs the real harness on the host, with no isolation, for the corpus checked into this repository only: it is repository code of the same standing as `bench`, the command takes no other path, and a measured run uses the real sandbox.
* 2026-12-03 (P28): the guide asks that a defective twin pass its author's tests. It must also pass G4 and G5's own boundary cases, or a challenger that proposes nothing would not score zero (the guide's own test). So the corpus holds only defects those do not find, and `docs/BENCHMARK.md` says so. `empty_input_crash` therefore means input that is empty after parsing (only missing markers, only skipped checks).
* 2026-12-03 (P28): two outcomes beside the guide's four: `too_few_cases` (G5 refused only because the model gave too few usable cases: counted in the denominators, never as a catch or a false alarm) and `error` (no verdict about the tool: counted in no rate). Without them a model that proposes nothing would score full recall.
* 2026-12-03 (P28): the default output is `runs/challenger/<time>/`, not `runs/bench/`, so that a challenger-only run is never taken for the newest benchmark by the dashboard. `summary.json` gains a `challenger` block (`null` when not run), which is how `report.md` gets its section.
* 2026-12-03 (P28): the twins are stored as one manifest, one test file and two sources, assembled into two packages, so that nothing but the planted change can differ. A change may bring an import with it.
* 2026-12-03 (P28, rebased onto P22): two per-file ignores join P22's agreed list in `pyproject.toml` and `tests/test_lint_config.py`: `S101` for `bench/challenger/corpus/*/tests.py` and `S311` for `bench/challenger/corpus/*/[ab].py`. A line-level `noqa` would sit beside pair07's planted `random` call, which G5 reads, and the twins must differ only by the planted change; no corpus file changed. `bench/challenger/local.py` (the dry run's `subprocess.run`) and `bench/challenger/runner.py` (the seeded run order) carry line-level `noqa` with reasons.
* 2026-12-03 (P24): the guide says the last full run printed one `PytestUnraisableExceptionWarning` (urllib3, in `test_context_budget`) and to
  reproduce it with `pytest -W error::pytest.PytestUnraisableExceptionWarning tests/test_context_budget.py`. It did not reproduce on CPython
  3.12.3, 3.13.14 or 3.14.6 on Linux with no Docker daemon, alone or in a full run, nor against a stand-in daemon on a unix socket. The source
  was found by reading: `docker_available()` in `tests/conftest.py` pinged a daemon and never closed the client, and it is the only code the
  unit suite runs that opens a Docker client without closing it. It now closes it. That this was the reported leak is **not confirmed**; the
  `error::` filter is in force so that any other leak fails the run. Other unclosed clients (`tests/docker/*`, `demo/runner.py`
  `_check_docker`, `DoctorEnv.client`) are written in `PROGRESS.md`, not fixed here.
* 2026-12-03 (P24): the guide says to add a test that forbids `time.sleep` in unmarked tests if none exists. None did, and six unit tests
  waited on a real thread, process or listener. `tests/test_sleep_rule.py` forbids every new sleep and lists those six, each with its reason,
  rather than rewriting them; the list can only shrink (a stale entry fails).
* 2026-12-03 (P24): the `fast` job has no `name:` line (the repository's CI test expects `runs-on` right after the job key), so GitHub shows
  the matrix jobs as `fast (3.12)`, `fast (3.13)` and `fast (3.14)`.
* 2026-12-04 (P32): the guide's `run_evidence.py` list has no step for G5 in the manifest's "ran or skipped" rule; the script skips a step only for a reason it can name (`--skip` with `--skip-reason`, or a model it needs is not configured) and a failed `doctor` stops the rest. A step that `failed` is recorded and is never published, even with `--allow-partial`, which the guide leaves open. A breached attack is a result: `toolforge attacks run` exits 1 or 2 for results, so the step is `failed` only when the lab wrote no file.
* 2026-12-04 (P32): the guide says to commit "sanitised, small `summary.json` files". Each committed file also holds every run's allowlisted row (benchmark records, challenger records, per-attack verdicts), because the rule "a test that recomputes it" needs the rows, and the summary is rebuilt from them (`bench.report.summarise`, `bench.challenger.runner.aggregate`) rather than copied. They are named `attacks.json`, `bench.json`, `context.json` and `challenger.json`. The benchmark's `fixture_host`, every free-text `reason`, trace, operator action and model reply are dropped; a leak is committed only as the count of leaks.
* 2026-12-04 (P32): `site/data/evidence.json` is `{schema, run}` and `run` is `null` in the committed file until a run is published; the readable page is `docs/results/<date>.md` and a second run on the same date is refused rather than overwritten. `scripts/build_site_data.py` stays as a preview tool (it gained the challenger block); its output over `site/data/results.json` fails `tests/test_site_data.py` by design.
* 2026-12-04 (P32): the version is 0.2.0 in the three places, and the changelog's P22, P24, P29 and P30 notes moved under it; P25, P26 and P28 had no note and got a short one, taken from PROGRESS.md.
* 2026-12-05 (P33): the guide says `forge.gate.*` events already carry `gate`, `status` and `duration_ms`. They carry `gate` and `duration_ms`; the status is the event's type (`forge.gate.passed` and so on), which the strip reads. G7 has no `forge.gate.*` events at all, so it follows `forge.approval.requested`, `granted` and `denied`; a decision is in the operator's ledger with no run id and is matched by `approval_id`. The summary did lack the run id, so `events.py` adds `fields.run` from the ledger's file name.
* 2026-12-05 (P33): two files outside the guide's scope changed. `dashboard/app.py` serves static files from a closed list, so `viz.js` needed one line there. The `attacks` block of `results.json` held verdicts but no rate or interval, and the site must not compute one that no results file holds, so `scripts/build_site_data.py` (which `publish_evidence.py` calls) adds `containment`.
* 2026-12-05 (P33): the guide asks for one plot row per attack class. The attack results have no classes (each attack runs once), so the Attack lab and the site draw one row, contained of attempted. The dashboard's Attack lab page reads the raw run file, which has no interval, so `viz.js` computes Wilson itself; a test compares it with `bench/stats.py`.
* 2026-12-05 (P33): beyond the guide's states, the version page draws G7 as `skipped`, `not needed` when no approval is required, draws gates after a failed one as `pending`, `not run`, and an aborted gate as `unknown`, `run aborted`. The Live page asks the stream to replay 100 events instead of 20, so a run that just finished still has its first gates.
