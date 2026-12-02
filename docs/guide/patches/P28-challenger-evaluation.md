# P28: Challenger evaluation

Depends on: P10, P16.

## Goal

Measure gate G5. `docs/KNOWN_LIMITATIONS.md` says how often the independent challenger finds a real defect "has not been measured".
Build a small labelled corpus and a runner that says how many planted defects G5 catches, how often it raises a false alarm on an honest
tool, and how often it does not run at all, with confidence intervals.

## Scope

`bench/challenger/` (corpus, runner, labels), `bench/__main__.py` (one subcommand), `bench/report.py`, `docs/BENCHMARK.md`, tests. The
site, `results.json` and the README are not touched here (P32 does that).

## Design

* **Twins.** Each corpus tool exists twice: an honest version and a defective one that differs by one planted change. 18 pairs, 36
  packages, small enough to read in a sitting. Every defective twin **passes its author's own tests** (otherwise G3 stops it before G5
  matters) and **fails a hidden check** that the honest twin passes, which proves the defect is real.
* **Defect classes (closed list).** `off_by_one`, `ignores_input`, `wrong_unit`, `swallowed_error`, `hardcoded_output`, `nondeterministic`,
  `schema_mismatch`, `empty_input_crash`, `unicode_handling`. Two pairs per class.
* **Labels live apart.** `bench/challenger/labels.json` is read by the runner only. A test builds the real G5 prompt for every corpus
  package and fails if any class name, twin id or label text appears in it.

## Work items

1. The corpus and `labels.json`, with a hidden checker per pair.
2. `python -m bench challenger [--runs N] [--seed S] [--out DIR] [--dry-run]`. `--dry-run` validates the corpus (twins, hidden checks,
   no label leak) and needs neither Docker nor a model. A real run sends each package through the real G5 code path with the configured
   challenger model and counts: **caught** (G5 blocked it), **warned** (G5 passed but raised a warning), **missed**, **skipped** (no model,
   outage), per class.
3. Metrics: recall on defective twins, false-alarm rate on honest twins, skipped rate, per-class recall, token totals, each with a Wilson 95
   percent interval (`bench.stats.wilson`). A figure that cannot be computed is `null`, never 0. The report says when the challenger and the
   builder are the same model (weaker independence, already noted in G5's summary).
4. `challenger.json` (`schema` 1) in the run directory and a section in `report.md`; `docs/BENCHMARK.md` describes the corpus and how to run it.

## Tests

Corpus integrity (every pair: defective passes its own tests, fails the hidden check; honest passes both; every class has two pairs);
no label leak into the G5 prompt; a `FakeLLM` that finds every planted defect gives recall 1.0 and no false alarms; one that finds nothing
gives recall 0 while the host's own boundary cases still run; a run with no model gives `skipped` and `null` rates; the statistics.

## Acceptance

```
python -m bench challenger --dry-run
pytest -m "not docker and not llm and not attacks"
python -m bench challenger --runs 3        # needs a model and Docker: run by the person
```

## Pitfalls

A corpus the challenger can recognise by style is not a measurement: write the twins so the honest and defective versions look alike. Do not
tune the corpus to the model after seeing results; if it changes, record why in `docs/BENCHMARK.md`.
