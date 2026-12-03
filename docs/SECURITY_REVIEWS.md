# Security reviews

What outside reviews said about this repository, what the code showed, and what was done. The threat model itself is
[SECURITY.md](../SECURITY.md).

**A review tool's output is a lead, not evidence.** A finding counts when a command run against the code reproduces it. A finding that does
not reproduce is recorded as such and nothing is changed to satisfy it. A new review gets its own section here, with its date, its source and
one row per claim. The verdicts are `valid`, `not reproduced`, `by design` and `already planned`.

## 2026-12-02: automated review

Source: an automated review of the repository, eleven findings. Each was checked against the code at commit `3e8de54`, and the commands below
were run again after P22. Run them from the repository root. "No output" means `grep` found nothing and exits with status 1.

| # | Claim in the review | Evidence command | Verdict | Answered by |
| --- | --- | --- | --- | --- |
| 1 | Bare `except:` in `attacks/runner.py` and `cli_doctor.py` | E1: no output | not reproduced | `tests/test_security_patterns.py` (`bare-except`); the broad handlers that do exist were audited, below |
| 2 | Unsafe JSON or YAML loading | E2: no output | not reproduced | `tests/test_security_patterns.py` (`yaml-load`) |
| 3 | `tempfile.mktemp()` | E3: no output | not reproduced | `tests/test_security_patterns.py` (`mktemp`) |
| 4 | `open()` without an encoding | E4: passes | not reproduced | `tests/test_security_patterns.py` (`text-encoding`) |
| 5 | `shell=True` in `minilocker_runner.py` | E5: no output | not reproduced | `tests/test_security_patterns.py` (`shell-true`), ruff `S602` and `S604` |
| 6 | Path traversal in tar extraction in `packaging.py` | E6: passes | not reproduced | `tests/test_security_patterns.py` (`tar-extract`), `tests/test_tool_runner.py::test_unusable_blobs_are_refused`, `tests/test_tool_runner.py::test_a_blob_with_too_many_entries_or_too_many_bytes_is_refused`, `tests/test_provenance_bundle.py::test_a_member_with_an_unsafe_path_refuses_the_whole_bundle` |
| 7 | `random.Random()` in `llm/client.py` | E7: one line, marked as jitter | by design | The jitter only spaces out retries; secrets come from `secrets`. Ruff `S311` now makes every other use say why |
| 8 | Redirect handler without validation (SSRF) | E8: shows `return None` | by design | Every redirect is refused, which is stricter than validating one: `tests/test_llm_client.py::test_a_redirect_is_never_followed` |
| 9 | 16 MB allocations at `attacks/catalog.py:524` | E9: shows the allocation inside a string | by design | `MEMORY_BOMB` is the source of a hostile tool. It runs in a sandbox under its memory limit; the host never executes it. The containment is checked by the attack suite, which needs Docker: `tests/attacks/test_attacks.py::test_attack` |
| 10 | Pinning without hashes, no scanning in CI | E10: counts of 0, and no scanner in the workflows | valid | P23: `requirements.lock` and the other two hashed files (`tests/test_lockfile.py`), installs with `--require-hashes` in CI and in both Dockerfiles, and `.github/workflows/audit.yml` (weekly `pip-audit`, not part of `ci.yml`: `tests/test_ci_workflow.py`). Images are named by digest once `toolforge images pin` has been run (`tests/test_image_pins.py`) |
| 11 | No security-focused lint rules | E11: `select = ["E4", "E7", "E9", "F", "I"]` | valid | P22: `pyproject.toml`, `tests/test_lint_config.py` |

```
# E1
grep -rnE "^[[:space:]]*except[[:space:]]*:" --include=*.py src scripts bench demo tests

# E2
grep -rn --include=*.py -e "yaml\.load(" -e "yaml\.unsafe_load(" -e "yaml\.full_load(" src scripts bench demo examples

# E3
grep -rn --include=*.py "tempfile\.mktemp" src scripts bench demo

# E4
pytest "tests/test_security_patterns.py::test_nothing_under_src_breaks_the_rule[text-encoding]"

# E5
grep -rn --include=*.py "shell=True" src scripts bench demo

# E6
pytest "tests/test_security_patterns.py::test_nothing_under_src_breaks_the_rule[tar-extract]"
pytest tests/test_tool_runner.py tests/test_provenance_bundle.py -k "blob or unsafe"

# E7
grep -rn --include=*.py "random\.Random()" src

# E8
grep -n -A5 "class _NoRedirect" src/toolforge/llm/client.py

# E9
grep -n -A8 "^MEMORY_BOMB = " src/toolforge/attacks/catalog.py

# E10
grep -c -e "--hash" pyproject.toml images/runtime/requirements.txt
grep -rniE "pip-audit|osv-scanner|trivy|grype" .github

# E11 (the rules before P22)
git grep -n "^select" 3e8de54 -- pyproject.toml
```

### What the checks showed in more detail

* **Claim 4.** Text-mode `open` calls do exist under `src/` (the sandbox harness has some); each names its encoding.
* **Claim 5.** The `subprocess.run` calls under `src/` are in `schemacheck.py`, `cli_images.py` and `sandbox/_ml_path.py`, and each takes an
  argument list.
* **Claim 6.** `packaging.py` only writes a tar. Where an archive is read (`services/runner.py`, `services/repair.py`,
  `provenance/bundle.py`, and the test double `sandbox/fake.py`), members are read into memory with `extractfile` and nothing is extracted to
  disk on the host. What happens to an unwanted member differs: the runner (`repack_blob`) and the bundle reader (`read_members`) refuse the
  whole archive, with caps on entries and size; the repair step's reader of an already registered blob (`blob_sources`) skips the member and
  caps the text it keeps.
* **Claim 2.** The repository's own Python does not load YAML at all. The file-format recipe tells tool authors to use `yaml.safe_load`.

### Broad exception handlers (found while checking claim 1)

`except Exception` and `except BaseException` are not bare handlers, but each one can hide a failure, so P22 read every one in `src`,
`scripts`, `bench` and `demo`: 139 of them. 16 were narrowed to the exceptions that can occur. The other 123 stay broad, and each has one of
three shapes, which `tests/test_lint_config.py` requires of every broad handler under `src/`:

| Shape | Count | Why it stays |
| --- | --- | --- |
| `# noqa: BLE001 (reason)` | 57 | Fails closed (a gate, a check or a driver that breaks is not a pass), or sits on the sandbox boundary (Docker, MiniLocker, whatever a tool raises) or the MCP edge, or covers an optional third-party renderer |
| ends by raising | 29 | Cleans up, or turns the error into a ToolForge one; nothing is swallowed |
| logs the traceback | 37 | Best-effort work after an outcome is already decided (a ledger line, statistics, a progress observer, the session reaper): it must not turn a finished call into an exception, and it is not silent |

Ruff does not report the last two shapes, so they cannot carry a `noqa` (`RUF100` would call it unused). To list the annotated ones with
their reasons: `grep -rn "noqa: BLE001" src scripts bench demo`.

The narrowed ones:

| Where | Now catches |
| --- | --- |
| `verify/pipeline.py` (five helpers that read a package's manifest or hash), `verify/plan_gates.py` (`is_plan`), `verify/g1_static.py` (network permission), `attacks/runner.py` (`_ident`) | `toolforge.errors.ValidationError` |
| `verify/g1_static.py` (`_manifest_text`) | `ValidationError`, `TypeError`, `ValueError`, `RecursionError` |
| `llm/client.py` (reading the body of an HTTP error) | `OSError`, `ValueError`, `http.client.HTTPException` |
| `services/operator_actions.py` (earlier quarantine reasons) | `ToolForgeError`, `OSError`, `ValueError`, `RecursionError` |
| `cli_doctor.py` (reading and marking sessions) | `ToolForgeError`, `sqlite3.Error`, `OSError`, `ValueError` |
| `attacks/runner.py` (`blast_radius`), `attacks/catalog.py` (a plan package the model refuses), `demo/runner.py` (the report of a hostile version) | `ToolForgeError`, `OSError` or `TypeError`, `ValueError` |

### SQL built from pieces

Ruff's `S608` fired on five queries in `registry/`. Each concatenates or interpolates only constants (fixed `WHERE` fragments, or the numeric
`BM25_WEIGHTS`); every caller value is a `?` parameter. Each is annotated on its line, and
`tests/test_security_patterns.py::test_a_hostile_filter_value_is_bound_and_matches_nothing` passes hostile filter values through the filtered
queries.

### Limits of these checks

The pattern tests read the syntax tree of the files under `src/`. They do not see code held in a string (the attack catalogue's hostile tools,
which only run in a sandbox) or a function reached through `getattr` or `__import__`. A lint rule and a pattern test show that a known mistake
is absent; they do not show that the code is secure.
