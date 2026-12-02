# P22: Security review triage and lint hardening

Depends on: P21.

## Goal

Turn an outside review into evidence instead of hearsay, and make the repository enforce the rules the review was worried about, so the
next review (human or automated) has less to find and every finding has a command that proves or disproves it.

An automated review dated 2026-12-02 listed eleven findings. Each was checked against the code before this patch was planned. Most do not
reproduce. Record that honestly in `docs/SECURITY_REVIEWS.md`; do not "fix" a thing that is not broken, and do not drop the two findings
that are real.

| # | Claim in the review | What the code shows (command to reproduce) | Verdict |
| --- | --- | --- | --- |
| 1 | Bare `except:` in `attacks/runner.py` and `cli_doctor.py` | none anywhere in `src`, `scripts`, `bench`, `demo`, `tests` (`grep -rnE "^\s*except\s*:"`). `except Exception` is used in many places, all with a name | not reproduced; broad handlers still need an audit (item 3) |
| 2 | Unsafe JSON or YAML loading | no `yaml.load` call in the repository's own code; `json.loads` is safe; tools use `yaml.safe_load` in the sandbox | not reproduced |
| 3 | `tempfile.mktemp()` | no use | not reproduced |
| 4 | `open()` without an encoding | every `open(` in `src` is binary; text reads and writes name their encoding | not reproduced; pinned by a test (item 2) |
| 5 | `shell=True` in `minilocker_runner.py` | no `shell=True` anywhere; every `subprocess.run` takes an argument list (`schemacheck.py`, `cli_images.py`, `sandbox/_ml_path.py`) | not reproduced |
| 6 | Path traversal in tar extraction in `packaging.py` | `packaging.py` only writes a tar. Archives are read with `extractfile` into memory after `_member_name` or `_is_unsafe_name`, plain files only, entry and size caps; nothing is ever extracted to disk | not reproduced; pinned by a test (item 2) |
| 7 | `random.Random()` in `llm/client.py` | retry jitter, marked `# noqa: S311 (jitter, not security)`; secrets use `secrets` | by design |
| 8 | Redirect handler without validation (SSRF) | `_NoRedirect` refuses every redirect, which is stricter than validating one | by design |
| 9 | 16 MB allocations at `attacks/catalog.py:524` | a string of hostile fixture code (`MEMORY_BOMB`) that runs inside the sandbox under its memory limit; the host never allocates it | by design |
| 10 | Pinning without hashes, no scanning in CI | exact `==` pins, no hashes, no vulnerability scan | valid: P23 |
| 11 | No security-focused lint rules | `pyproject.toml` selects only `E4,E7,E9,F,I`, yet the code carries `# noqa: S311` and `S310`, comments for rules that are not switched on | valid: this patch |

## Scope

`pyproject.toml` (ruff rules), `docs/SECURITY_REVIEWS.md` (new), `tests/test_security_patterns.py` (new), `tests/test_lint_config.py` (new),
small code changes where a newly enabled rule finds something real, `SECURITY.md` (one link), `CHANGELOG.md`.

## Work items

1. **Lint.** Select `S` (bandit), `B` (bugbear), `BLE` (blind except) and `RUF100` (unused `noqa`) in addition to today's set. Per-file
   ignores only where the reason is written next to the ignore: tests (`S101`, `S105`, `S106`, `S108`) and the attack catalogue and demo
   fixtures if a rule fires on hostile strings. No global ignore. A finding is fixed, or silenced on its own line with
   `# noqa: <code> (reason)`; the reason is mandatory.
2. **Pattern tests.** `tests/test_security_patterns.py` walks the syntax tree of every file under `src/` and fails on: `shell=True`;
   a bare `except:`; `tempfile.mktemp`; `yaml.load` without a safe loader; `tarfile` `extractall` or `extract`; `eval`, `exec`, `pickle`
   and `marshal` outside the attack catalogue; text-mode `open`, `read_text` or `write_text` without `encoding=`. Each rule also has a test
   that feeds the checker a small bad snippet and sees it trip, so a broken checker cannot pass silently.
3. **Broad handlers.** List every `except Exception` and `except BaseException`. Where the code must fail closed (a gate that raises is a
   failed gate; the sandbox boundary; the MCP edge) keep it and annotate it `# noqa: BLE001 (reason)`. Narrow every other one to the
   exceptions that can actually occur. Do not change behaviour a test pins.
4. **SQL.** If `S608` fires on registry queries built with f-strings, prove each one only interpolates a constant (a table or column
   name from a fixed list) and annotate it, or parameterise it.
5. **`docs/SECURITY_REVIEWS.md`.** One section per review: date, source, a table with claim, evidence command, verdict
   (`valid`, `not reproduced`, `by design`, `already planned`) and the patch or test that answers it. State the rule that a review tool's
   output is a lead, not evidence. Put the table above in it, with the commands.
6. **Lint config test.** `tests/test_lint_config.py` asserts the rule set above is selected and that every `noqa` for a security or blind-except
   code in `src/` has a parenthesised reason.

## Tests

The pattern tests and their snippet tests; the lint config test; everything that passed before still passes (the code changes here are
narrowings and annotations).

## Acceptance

```
ruff check . && ruff format --check .
pytest tests/test_security_patterns.py tests/test_lint_config.py
pytest -m "not docker and not llm and not attacks"
python3 scripts/check_guide.py
```

## Pitfalls

Do not widen the ignore list to get a green run. Do not turn a deliberate broad handler into a narrow one where a failure must still be
caught (see work item 3). Do not claim a finding was fixed when it never existed: the table says `not reproduced`.
