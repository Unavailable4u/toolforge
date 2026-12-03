# Performance notes

What these numbers are, so nobody reads more into them than they hold: they come from **one recorded run** of the scripted demo on one
machine (WSL2, Docker 29.6.2, Python 3.14.4, 2026-11-28; `PROGRESS.md` records the setup), with a scripted agent and no language model. The
tools in it are the demo's, not the reference packs. Each row has between three and five samples, so the shortest and longest are a range
this run happened to produce, not a distribution. A different machine, image cache or Docker version will give different numbers. Nothing here
is a benchmark of ToolForge; `python -m bench` measures how often a model writes a passing tool, which is another question.

The tables are generated from `demo/recordings/main/events.json` by `python scripts/summarize_performance.py`, and
`tests/test_performance_doc.py` fails when they stop matching it.

<!-- performance:begin -->
| Gate | Runs | Shortest (ms) | Median (ms) | Longest (ms) |
| --- | --- | --- | --- | --- |
| G1 | 5 | 183 | 202 | 243 |
| G2 | 4 | 6 | 7 | 8 |
| G3 | 4 | 8200 | 10762 | 15080 |
| G4 | 4 | 5131 | 5208 | 5259 |
| G6 | 4 | 6098 | 6320 | 7074 |

| Call | Runs | Shortest (ms) | Median (ms) | Longest (ms) |
| --- | --- | --- | --- | --- |
| `forge_run`: the harness run (`duration_ms`) | 3 | 803 | 822 | 1209 |
| `forge_run`: first event to last event of the call | 3 | 6223 | 6230 | 7525 |
| session step | 3 | 1358 | 1408 | 1424 |

Phases of a call: not in this recording. It was made before a call's finished event carried them. To measure them, make a recording on a machine with Docker: `toolforge images build`, then `python demo/run_demo.py --replay demo/transcripts/ --record runs/perf-check/`, then `python scripts/summarize_performance.py runs/perf-check/events.json`.

Skipped, so without a duration: G5 (4).
<!-- performance:end -->

## Reading the tables

* **Gates.** G3 (the tool's own tests and examples in a sandbox) is the longest at about ten seconds, then G6 (containment, with decoys) at
  about six, and G4 (schema fuzz) at about five. G1 is a fraction of a second. G2 takes milliseconds here only because these demo tools
  declare no dependencies; a tool with requirements has to install them from wheels, and that time is not in this table. G5 was skipped (no
  challenger model was configured), so its cost is not measured. G7 is a person, not a gate that runs.
* **A call.** The harness run, which is what `duration_ms` records, is about 0.8 seconds. It does not include opening the sandbox,
  restoring the package, seeding the decoys, the audit or closing the container: `ToolRunner` starts its clock just before the harness runs
  (`services/runner.py`, `_in_sandbox`). The span from a call's first event to its last is about 6.2 seconds, so in this run most of the time
  of a call is outside the harness. The events of this recording show opening the sandbox, seeding decoys, the run, the audit and the teardown
  in that order, but not how long each took, so this recording cannot say how much of that time is the container starting and how much is the
  decoys and the audit.
* **The phases of a call (P27).** A call's finished event and its row in the registry now also carry `phase_ms` and `total_ms`, in whole
  milliseconds, beside `duration_ms` (which still means the harness run alone). `phase_ms` has up to six entries, in the order they happen:
  `open` (the sandbox is created), `seed` (decoy credentials are planted), `restore` (the package and files are copied in), `harness` (the
  run: the same number as `duration_ms`), `audit` (the sandbox is read for what it did) and `destroy` (the container is removed).
  `total_ms` is the sandbox's life as the runner saw it, from just before it was opened to just after it was closed. Host work before that
  (checking the arguments, unpacking the package, the first ledger line) and after it (reading the result) is **not** in it, so it is shorter
  than the span from a call's first event to its last. The runner times `open`, `restore` and `harness` with its own clock; only the sandbox can
  see where inside its `open` and `close` the time went, so MiniLocker's adapter reports `seed`, `audit` and `destroy` itself. A phase that did
  not happen, or that a sandbox could not time (the stand-in used by tests, a failed close), is absent, never zero, and an unsplit close is in
  `total_ms` only. The dashboard's call page draws the phases of one call as a bar and a table. **This recording was made before any of that
  existed**, so the table above says "not in this recording"; run the command under "Not measured" on a machine with Docker, read the table, and
  only then decide whether a warm pool would help.
* **Session steps.** A step in a stateful tool took about 1.4 seconds in this run.

## Not measured

* **Cold start per call, as its own number.** The committed recording does not separate it, as above. A recording made since P27 does (`open`
  and `seed`); this one was not.
* **Memory.** ToolForge records the limits a tool was given, not the peak it used. No figure is given here rather than a guessed one. To
  measure it, run a tool and watch `docker stats --no-stream` for the sandbox container.
* **Tools with dependencies, a hosted challenger, a busy machine, or concurrent calls.**

To make a new recording on your own machine: `toolforge images build`, then
`python demo/run_demo.py --replay demo/transcripts/ --record <folder>`, then `python scripts/summarize_performance.py <folder>/events.json`.
That recording has the phases of every call in it. To replace the committed one with it (so this page's tables are the new numbers), use the
steps in `PROGRESS.md` (re-record into `demo/recordings/main/`, `pytest tests/test_demo_recording.py`, `python scripts/build_tour_data.py`,
`python scripts/build_site_data.py`), then paste the output of `python scripts/summarize_performance.py` between the markers above.

## Future work: a warm pool

If cold start turns out to dominate once it is measured on its own, a pool of idle sandboxes would remove the time to open one. The design
that keeps the isolation story intact, and the rules it would have to follow:

* A pooled sandbox is reused **only for the same tool version** (the same `code_sha`), never for a different tool and never across callers
  or sessions. A sandbox that has run a call is not returned to the pool unless the next call would start from exactly the state a fresh one
  has; the simplest way to be sure is to destroy it and start a new one in the background.
* Decoys are planted fresh for each call, and the audit of one call is closed before the next begins, so one call's tripwire result is never
  another's.
* Network and secrets: a sandbox opened for an approved network or secret is pooled under that approval and discarded when the approval
  ends or the version is quarantined.
* The idle count and idle lifetime are small and set by the operator, and `toolforge doctor --clean` removes pooled sandboxes like any other.

**It is not built.** The numbers above come from three calls on one machine and cannot say where the time goes. Building a pool on them would
be a guess, and a pool is more code that touches the isolation boundary. The parts of a call are now timed on their own (P27); the next step
is to record a run with Docker, read the `open` and `seed` rows against `harness`, and only if they dominate to build the pool (S03).
