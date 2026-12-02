# P32: Evidence run and committed results

Depends on: P15, P16, P28.

## Goal

Replace "not measured yet" with measurements, in a way nobody can doubt. Until now the repository commits no attack, benchmark or context
figure on purpose (`tests/test_site_data.py` requires them to be `null`, and `README.md` says "No results are committed"). That rule kept
the project honest while nothing had been run. Now that it can run, change the rule deliberately: **a figure may be committed only with
the provenance that produced it and a test that recomputes it.**

## Scope

`scripts/run_evidence.py` (new), `scripts/publish_evidence.py` (new), `site/data/results.json` and `site/data/evidence.json` (new),
`docs/results/` (new), `scripts/build_site_data.py`, `tests/test_site_data.py`, the evidence section of the site, `README.md`,
`docs/KNOWN_LIMITATIONS.md`, `docs/BENCHMARK.md`, `docs/SITE.md`, `AGENTS.md` (the site rule is unchanged; one sentence on provenance),
version bump to `0.2.0` in the three places `CHANGELOG.md` names.

## Work items

1. **`run_evidence.py`.** Runs in order: `toolforge doctor`, `toolforge attacks run --json`, `python -m bench context`, the benchmark with a
   fixed seed and run count, `python -m bench challenger`. It refuses a dirty working tree. It writes `runs/evidence/<UTC time>/` with
   every step's output and an `evidence.json` manifest: ToolForge version and commit, MiniLocker pin, Python, Docker and OS versions,
   builder and challenger model ids (and whether they are the same), the benchmark prompt hash, seed, run counts, start and finish times, and
   for every step whether it ran, was skipped and why. There is no retry-until-green option.
2. **`publish_evidence.py DIR`.** Validates the run, then recomputes every figure from the per-run files with the benchmark's own functions and
   requires exact agreement with the summary. A partial run (a step skipped) is refused unless `--allow-partial`, in which case the missing
   blocks stay `null` and the manifest says so. It writes the sanitised, small `summary.json` files to `docs/results/<date>/`, a readable
   `docs/results/<date>.md`, `site/data/results.json` and `site/data/evidence.json` (the provenance). Only allowlisted fields are written; no
   free text from a run reaches a committed file.
3. **The rule, rewritten.** `tests/test_site_data.py` now requires each of `attacks`, `bench`, `context` and `challenger` to be `null`
   **or** to match `evidence.json` and the committed summaries by recomputation. `README.md` and `docs/KNOWN_LIMITATIONS.md` ("The repository
   holds no benchmark results", "Results depend on the model and on your run") are rewritten to say whose results they are: one machine,
   one model, one date, shown beside every figure.
4. **Honest reporting.** Every run, failures included, is in the committed summary. A breached attack is published as a breach and becomes
   a finding in the notes, not a line to remove. Differences are called supported only when the intervals do not overlap (as in P16). Small
   samples show their intervals.
5. **Site.** The evidence section fills from `results.json` through `fig()` and keeps "Not measured yet" wherever a block is `null`. It also
   shows the challenger block. The page states the model, the date and the run counts it is showing. The offline and contrast checks still
   pass; `dist` stays under its size cap.

## Tests

The validator rejects a tampered figure, a missing manifest field, a dirty-tree manifest, a partial run without the flag and a file with a
field outside the allowlist; recomputation matches on a generated sample run; the updated site-data rule (null, or provenance-matched);
the site builds offline from a fixture `results.json` and from the all-`null` one; the version appears identically in all three places.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
python scripts/run_evidence.py                   # needs Docker and a model: run by the person
python scripts/publish_evidence.py runs/evidence/<the run>
python scripts/build_site.py --release
python3 scripts/check_guide.py
```

## Pitfalls

Do not publish numbers from a run you would not want repeated. Do not average away a bad run. Do not commit a run directory (`runs/` stays
git-ignored); commit only what `publish_evidence.py` writes.
