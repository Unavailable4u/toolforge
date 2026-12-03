# Results

Committed results of evidence runs, one folder and one page per run: `<date>/` and `<date>.md`. Nothing is here until a person has run
`python scripts/run_evidence.py` (it needs Docker and a model) and then `python scripts/publish_evidence.py runs/evidence/<the run>`.

Rules (`docs/BENCHMARK.md`, "Evidence runs"):

* The files are written only by `scripts/publish_evidence.py`, which recomputes every figure from the run's per-run files first. Do not
  edit them: `python scripts/publish_evidence.py --check` and `tests/test_site_data.py` find an edit by its hash and by recomputation.
* Every run, failures included, is in a folder's `bench.json` and `challenger.json`. A breached attack is a breach and a finding.
* They are one machine's, one model's and one date's results. `site/data/evidence.json` says which.
* Older runs stay; a new run gets its own date. The run directories under `runs/` are not committed.
