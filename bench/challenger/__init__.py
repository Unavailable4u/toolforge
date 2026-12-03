"""Measuring gate G5 with planted defects (P28, docs/BENCHMARK.md).

* `corpus/`: 18 pairs of small tools. In each pair `a.py` and `b.py` differ by one planted change; the manifest and the author's tests
  are shared.
* `labels.json`: which side is defective, the defect class and the hidden checks. Only this package reads it; nothing in it reaches the
  prompt the challenger sees (`validate.leaks`).
* `corpus.py` loads both, `validate.py` is the `--dry-run`, `runner.py` sends every package through the real gate and counts.
"""
