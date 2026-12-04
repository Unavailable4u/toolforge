# S03: Optional: warm sandbox pool

**Dropped on 2026-12-04; do not build.** P27's numbers do not show that opening the sandbox dominates a call (`PROGRESS.md`, `docs/PERFORMANCE.md`). The text below is kept as the design that was considered.

Depends on: P25, P27. Not required. Build it only if the numbers from P27 show that opening the sandbox dominates a call. If they do not, mark
it `[-]` in `PROGRESS.md` with the numbers as the reason.

## Goal

Cut the cost of a cold start without giving up the isolation story. `docs/PERFORMANCE.md` set the rule in P21: a sandbox may be reused only
for the same tool version, never across callers. This patch is stricter than that: a pooled sandbox is **started early, never reused.**

## Scope

`src/toolforge/sandbox/pool.py` (new), `src/toolforge/services/runner.py`, `src/toolforge/sandbox/minilocker_runner.py`, `src/toolforge/config.py`
(`warm_pool_size`, default 0 which means off; `warm_ttl_s`, default 120), `src/toolforge/cli_doctor.py`, `docs/PERFORMANCE.md`,
`docs/KNOWN_LIMITATIONS.md`, attacks, tests.

## Design

* After a call to tool version V ends, the pool may open one sandbox for V ahead of the next call: the same image, limits and network
  policy, the package restored, decoys seeded, the audit baseline taken. It has **run nothing**.
* The next call for V takes it, runs once, and the sandbox is destroyed. No sandbox runs two calls. No state, file or process carries between
  callers because nothing is ever reused after a run.
* A warm sandbox older than `warm_ttl_s`, or for a version that was promoted away, quarantined or deprecated in the meantime, is destroyed
  unused. A call whose egress set differs from the warm sandbox's takes a cold one.
* The audit compares the end state with the baseline taken at pre-start, so anything that happened while the sandbox sat idle shows as a
  violation. Containers carry the usual labels so the reaper and `toolforge doctor --clean` find them after a crash.

## Work items

1. **Check the seam first.** Read MiniLocker's sandbox handle: can it be opened, prepared and then run later through the existing adapter,
   with the audit baseline taken at preparation? If it cannot be done without editing `third_party/minilocker`, stop, mark this patch `[-]`
   with the reason, and record it in `DEVIATIONS.md`.
2. `pool.py` with `take(version)` and `refill(version)`; the runner uses it when `warm_pool_size > 0`.
3. A new attack, `warm_residue`: run 1 of a tool plants a file and a process; run 2 of the same version must see neither.
4. Measure before and after with P27's phases and say how much it saved, or that it saved nothing.

## Tests

With a fake sandbox: one run per sandbox, always; expiry; a different version never gets another's; a status change drains it; an egress
mismatch goes cold; shutdown drains the pool; pooled sandboxes carry the reaper label. Attack driver test for `warm_residue`.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
pytest -m docker tests/docker
toolforge attacks run --only warm_residue
```

## Pitfalls

A pool is a cache of risk. If the numbers do not justify it, do not ship it.
