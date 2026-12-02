# P27: Call phase timings

Depends on: P21.

## Goal

Answer the question P21 could not: where does a call's time go? `duration_ms` is the harness run only (about 0.8 s in the recording) while
the span from a call's first event to its last is about 6.2 s, and the events cannot say how that splits between opening the sandbox,
restoring the package, seeding decoys, the audit and teardown (`docs/PERFORMANCE.md`). Without that split nobody can tell whether a warm
pool (S03) would help.

## Scope

`src/toolforge/services/runner.py` (`_in_sandbox`), `src/toolforge/sandbox/` (timing at the seam), `src/toolforge/dashboard/views.py`
and `static/app.js` (call detail), `scripts/summarize_performance.py`, `docs/PERFORMANCE.md`, `demo/recording.py` and
`scripts/build_tour_data.py` (their allowlists), tests.

## Work items

1. **Phases.** Time these phases with the injected clock: `open` (sandbox created), `restore` (package copied in), `seed` (decoys
   planted), `harness` (the run itself), `audit`, `destroy`. Add `phase_ms` (a dictionary of those names to whole milliseconds) and
   `total_ms` to the call's finished event and the call row. `duration_ms` keeps its meaning so nothing that reads it changes.
2. **Numbers only.** A phase event never carries free text. A phase that did not happen is absent, not zero.
3. **Allowlists.** The demo recording and the tour accept only listed fact and metric keys. Add the new keys there deliberately and run the drift
   tests; do not loosen the allowlist.
4. **Dashboard.** The call detail page shows the phases as a stacked bar and a table, drawn from the row.
5. **Performance doc.** `scripts/summarize_performance.py` gains a per-phase table (shortest, median, longest). The committed recording was
   made before this patch, so the table says "not in this recording"; the doc gives the re-recording command from the P21 notes. The person
   re-records on a machine with Docker and commits the result; an agent cannot.

## Tests

With an injected clock and a scripted `FakeRunner`: each phase is timed and the phases add up to `total_ms` within the clock's step; a
failed open still records what ran; the finished event and the row agree; the summary script on a recording that has phases and on one that
has none; the allowlist tests.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
python demo/run_demo.py --replay demo/transcripts/ --record runs/perf-check/   # Docker: run by the person
python scripts/summarize_performance.py
```

## Pitfalls

Do not start a clock after the thing it should include. Do not change what `duration_ms` measures; report the new numbers beside it.
