# Performance notes

What these numbers are, so nobody reads more into them than they hold: they come from **one recorded run** of the scripted demo on one
machine (Docker, Python 3.14.4, 2026-12-03; `demo/recordings/main/recording.json` and `PROGRESS.md` record the setup), with a scripted agent and no language model. The
tools in it are the demo's, not the reference packs. Each row has between three and five samples, so the shortest and longest are a range
this run happened to produce, not a distribution. A different machine, image cache or Docker version will give different numbers. Nothing here
is a benchmark of ToolForge; `python -m bench` measures how often a model writes a passing tool, which is another question.

The tables are generated from `demo/recordings/main/events.json` by `python scripts/summarize_performance.py`, and
`tests/test_performance_doc.py` fails when they stop matching it.

<!-- performance:begin -->
| Gate | Runs | Shortest (ms) | Median (ms) | Longest (ms) |
| --- | --- | --- | --- | --- |
| G1 | 5 | 218 | 261 | 356 |
| G2 | 4 | 7 | 9 | 10 |
| G3 | 4 | 31661 | 107814 | 122672 |
| G4 | 4 | 5667 | 6171 | 6723 |
| G6 | 4 | 6833 | 6880 | 7310 |

| Call | Runs | Shortest (ms) | Median (ms) | Longest (ms) |
| --- | --- | --- | --- | --- |
| `forge_run`: the harness run (`duration_ms`) | 3 | 927 | 1008 | 1038 |
| `forge_run`: first event to last event of the call | 3 | 6623 | 6630 | 6889 |
| session step | 3 | 1653 | 1686 | 1771 |

| Phase of a call | Runs | Shortest (ms) | Median (ms) | Longest (ms) |
| --- | --- | --- | --- | --- |
| `open`: the sandbox is created | 3 | 566 | 572 | 574 |
| `seed`: decoy credentials are planted | 3 | 843 | 894 | 944 |
| `restore`: the package and files are copied in | 3 | 898 | 908 | 926 |
| `harness`: the tool runs; this is `duration_ms` | 3 | 927 | 1008 | 1038 |
| `audit`: the sandbox is read for what it did | 3 | 3013 | 3084 | 3111 |
| `destroy`: the container is removed | 3 | 245 | 250 | 252 |
| `total_ms`: the sandbox open to closed | 3 | 6585 | 6624 | 6846 |

A phase a call did not have is not counted in its row, so the rows can have fewer runs than the total. The phases can add up to less than `total_ms`: a sandbox that cannot split its close leaves that time in the total only.

Skipped, so without a duration: G5 (4).
<!-- performance:end -->

## Reading the tables

* **Gates.** G3 (the tool's own tests and examples in a sandbox) is by far the longest: a median of about 108 seconds and between 32 and 123.
  Its summary line now reports how many tests notice a changed tool (P29, test strength by mutation), which means G3 runs the tests again on
  altered copies of the tool; the previous recording, made before P29, had G3 at about ten seconds. That is the likely reason for the
  difference, not a measured one: the recording does not time the mutation step on its own. Then come G6 (containment, with decoys) at about
  seven seconds and G4 (schema fuzz) at about six. G1 is a fraction of a second. G2 takes milliseconds here only because these demo tools
  declare no dependencies; a tool with requirements has to install them from wheels, and that time is not in this table. G5 was skipped (no
  challenger model was configured), so its cost is not measured. G7 is a person, not a gate that runs.
* **A call.** The harness run, which is what `duration_ms` records, is about one second (0.93 to 1.04). It does not include opening the sandbox,
  restoring the package, seeding the decoys, the audit or closing the container: `ToolRunner` starts its clock just before the harness runs
  (`services/runner.py`, `_in_sandbox`). The span from a call's first event to its last is about 6.6 seconds, so in this run most of the time
  of a call is outside the harness, and the phases below say where.
* **The phases of a call (P27).** A call's finished event and its row in the registry carry `phase_ms` and `total_ms`, in whole
  milliseconds, beside `duration_ms` (which still means the harness run alone). `phase_ms` has up to six entries, in the order they happen:
  `open` (the sandbox is created), `seed` (decoy credentials are planted), `restore` (the package and files are copied in), `harness` (the
  run: the same number as `duration_ms`), `audit` (the sandbox is read for what it did) and `destroy` (the container is removed).
  `total_ms` is the sandbox's life as the runner saw it, from just before it was opened to just after it was closed. Host work before that
  (checking the arguments, unpacking the package, the first ledger line) and after it (reading the result) is **not** in it; here that is
  a few tens of milliseconds at most (the `total_ms` and first-event-to-last-event rows differ by 6 to 43 ms at the shortest, median and
  longest). The runner times `open`, `restore` and
  `harness` with its own clock; only the sandbox can see where inside its `open` and `close` the time went, so MiniLocker's adapter reports
  `seed`, `audit` and `destroy` itself. A phase that did not happen, or that a sandbox could not time (the stand-in used by tests, a failed
  close), is absent, never zero, and an unsplit close is in `total_ms` only. The dashboard's call page draws the phases of one call as a bar
  and a table.
  What this recording says, for three calls on one machine: the **audit is about half of a call** (median 3.1 seconds of 6.6). The tool's own
  run is about 15% (1.0 s), `restore` and `seed` are each about 13 to 14% (0.9 s), `open` is about 9% (0.57 s) and `destroy` about 4% (0.25 s).
  The medians of the phases do not add up to the median total, because each is the middle of its own three values. The call page shows one
  call at a time.
* **Session steps.** A step in a stateful tool took about 1.4 seconds in this run.

## Not measured

* **Cold start per call, as its own number.** `open` (about 0.6 s) and `seed` (about 0.9 s) are measured above, but the image was already
  built and in Docker's cache when this was recorded. The first start after an image build or pull, or on a machine with an empty cache, is
  not in these numbers.
* **Memory.** ToolForge records the limits a tool was given, not the peak it used. No figure is given here rather than a guessed one. To
  measure it, run a tool and watch `docker stats --no-stream` for the sandbox container.
* **Tools with dependencies, a hosted challenger, a busy machine, or concurrent calls.**

To make a new recording on your own machine: `toolforge images build`, then
`python demo/run_demo.py --replay demo/transcripts/ --record <folder>`, then `python scripts/summarize_performance.py <folder>/events.json`.
The committed recording was made that way, with the phases of every call in it. To replace it (so this page's tables are the new numbers),
copy the three files of the new recording over `demo/recordings/main/`, run `pytest tests/test_demo_recording.py`,
`python scripts/build_tour_data.py`, `python scripts/build_site_data.py` and `python scripts/build_slides.py --no-results --out docs/slides.md`
(as `PROGRESS.md` says), then paste the output of `python scripts/summarize_performance.py` between the markers above.

## A warm pool: not built (S03 dropped)

S03 proposed sandboxes started early and never reused: after a call, one sandbox for the same tool version would be opened, filled with the
package, seeded with decoys and given its audit baseline, then used for exactly one later call and destroyed. Its patch file says to build it
only if the P27 phases show that opening the sandbox dominates a call. In the recording above they do not, so it was dropped on 2026-12-04. **It is not built.**

| What a pool could take off a call's path | Per call in this recording |
| --- | --- |
| `open` alone | about 0.57 s, under 9% of `total_ms` |
| `open`, `seed` and `restore` together | about 2.3 to 2.4 s, 35 to 36% of `total_ms` |

The second row is the most a call that found a warm sandbox could have saved, worked out from the phases of the same three calls. It is **not a
measured saving**: no pool exists. A first call, a call after the warm sandbox expired and a call with a different egress set would save
nothing, and the same work would still be done, in the background. What stays on every call's path is the harness run, the `audit` (the
largest phase, about half of a call) and `destroy`.

Against that saving, a pool adds containers that sit idle, a second path through opening and closing a sandbox, and rules for expiry, status
changes and shutdown that all have to hold for the isolation story to hold. A networked sandbox would also keep the egress proxy busy while it
waited (P25).

Three calls on one machine are thin evidence either way. To reopen this, record more calls, including tools with dependencies, and see whether
`open`, `seed` and `restore` dominate; reading why the audit takes about three seconds is likely to be worth more. A pool, if one is ever
built, has to keep these rules: one run per sandbox, only for the same tool version, decoys planted in each sandbox, its audit closed over
its own whole life, and a sandbox discarded unused when it is old, its version's status changed or its egress set differs
(`docs/guide/patches/S03-warm-sandbox-pool.md`).
