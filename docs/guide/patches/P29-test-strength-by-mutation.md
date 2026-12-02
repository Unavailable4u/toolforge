# P29: Test strength by mutation

Depends on: P11, P12.

## Goal

Go one step past G3's stub check. G3 already fails tests that still pass when the entrypoint is replaced by a function returning `None`, and
`docs/verification.md` is honest that this "proves tests are not vacuous; it does not prove they are good". Measure how good: change the
tool's own code in small ways and see whether its tests notice.

## Scope

`src/toolforge/verify/mutate.py` (new), `src/toolforge/verify/g3_selftest.py`, `src/toolforge/config.py` (two settings), the builder and
repair prompts, `docs/verification.md`, the G3 line in `GATE_INFO` (and the generated gate cards), tests.

## Design

* **Mutants.** A closed list of one-node changes made with the syntax tree of the entrypoint module only (never the tests, never `.deps`):
  comparison swap (`==` and `!=`, `<` and `<=`, `>` and `>=`), arithmetic swap (`+` and `-`, `*` and `/`), `and` and `or` swap, removing a
  `not`, an integer constant plus or minus one, a returned value replaced by `None`, a statement removed. At most
  `mutants_per_tool` (`TOOLFORGE_MUTANTS_PER_TOOL`, default 24, range 0 to 100; 0 turns the step off), chosen deterministically from the
  package's `code_sha` so a re-run is the same.
* **Where they run.** In the **same** sandbox as the rest of G3, network closed, through the same in-sandbox harness, one process per
  mutant with its own timeout and a total budget. No new way to run code.
* **Result.** `mutation: {tried, killed, survived, score, incomplete}` in the gate's summary and metrics. Survivors are listed by file,
  line and mutation kind, never as code text. Some mutants are equivalent (they cannot change behaviour), so 100 percent is not the goal.
* **Advisory by default.** `min_mutation_score` (`TOOLFORGE_MIN_MUTATION_SCORE`, default 0 = never fails the gate). When above 0, a score
  below it fails G3 with a hint naming survivor lines.
* **Feeds the builder.** `forge_build` and `forge_repair` give the model the survivors ("line 14: `>` to `>=` was not noticed by any
  test") with the author's own line text, fenced, so it writes stronger tests.

## Tests

Each mutation kind (golden before and after); determinism for a fixed `code_sha`; the cap; a package with strong tests kills its mutants;
one with `assert True` (already stopped by the stub check) and one with weak tests survive them; an equivalent mutant is reported as
survived, not failed; budget exhaustion gives a partial result marked `incomplete`; a mutant that hangs or crashes counts as killed only if
the harness says so; the builder prompt carries survivors fenced; the setting at 0 leaves G3 exactly as before.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
pytest -m docker tests/docker/test_golden_packs.py      # prints each reference pack's mutation score
python3 scripts/check_guide.py
```

Record the scores of the reference packs in `PROGRESS.md` notes.

## Pitfalls

A hostile test file can detect a mutation (by reading the source) and pass anyway to look strong. Say so in `docs/verification.md`: the score
is evidence, not proof, and G6 and the container remain the boundary. Do not make the step blocking by default.
