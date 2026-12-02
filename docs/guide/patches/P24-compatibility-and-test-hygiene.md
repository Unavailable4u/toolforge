# P24: Compatibility matrix and test hygiene

Depends on: P22.

## Goal

Say which Python versions ToolForge works on because they are tested, not because `requires-python` allows them. The package declares
`>=3.12`, CI runs only 3.12, and the author's own machine runs 3.14 (the P21 recording was made on 3.14.4). The last full run on that
machine printed one unexplained `PytestUnraisableExceptionWarning` (urllib3, in `test_context_budget`).

## Scope

`.github/workflows/ci.yml`, `pyproject.toml` (`requires-python`, pytest `filterwarnings`), the source of the warning, `README.md`,
`docs/guide/06-wsl2-setup.md`, `docs/guide/DEVIATIONS.md` if reality differs, tests.

## Work items

1. **Matrix.** The `fast` job runs on 3.12, 3.13 and 3.14 (`setup-python` stays pinned by commit). The `full` job stays on 3.12: the
   runtime image is Python 3.12 on purpose and the host version is a separate question.
2. **Reality check first.** For each pinned dependency (the lock from P23 if it exists), confirm a wheel exists for each tested Python. If one
   does not, do not hide it: lower the matrix or the `requires-python` ceiling, and write what was found in `DEVIATIONS.md`.
3. **The warning.** Reproduce it (`pytest -W error::pytest.PytestUnraisableExceptionWarning tests/test_context_budget.py`), find which
   object is never closed (a transport, a socket, a file), close it, and add `error::pytest.PytestUnraisableExceptionWarning` to the pytest
   `filterwarnings` so it cannot return.
4. **Version-specific failures.** Fix what the new versions expose in the code; do not skip a test for a version without a written reason
   in the test.
5. **Sleeps.** If no test already forbids `time.sleep` in unmarked tests (a convention in `01-conventions.md`), add one that does.
6. **Documents.** The README and the WSL2 page say "3.12 or newer; CI runs 3.12, 3.13 and 3.14", exactly matching the matrix, and a drift
   test compares the sentence with `ci.yml`.

## Tests

The drift test between the documents and the matrix; the warnings filter is in force (a test raises an unraisable exception in a
subprocess and sees the failure); the sleep rule.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"        # on each Python in the matrix
python3 scripts/check_guide.py
```

## Pitfalls

Do not claim a Python version CI does not run. Do not change the runtime image's Python.
