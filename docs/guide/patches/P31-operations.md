# P31: Operations: metrics, ledger check, backup and restore

Depends on: P17, P27.

## Goal

Make ToolForge something one person can run for months: see how it is behaving, prove the history was not edited, and move or recover the
registry. The registry is a SQLite file, a folder of blobs and a folder of ledgers (`01-conventions.md`), and today the only way to copy it is
by hand.

If this is too much for one patch, split it before writing code (`AGENTS.md`): `P31a` for the first two items, `P31b` for the third.

## Scope

`src/toolforge/cli_ledger.py` (new), `src/toolforge/cli_registry.py`, `src/toolforge/registry/backup.py` (new),
`src/toolforge/dashboard/app.py` and `metrics.py` (new), `src/toolforge/netguard.py` (one more guarded path), `docs/operations.md` (new),
`docs/dashboard.md`, `docs/registry.md`, tests.

## Work items

1. **`toolforge ledger check [--tool NAME@VERSION] [--json]`.** Verifies the hash chain of every ledger file (or one tool's) and reports the
   first broken link, by file and line. Exit code 0 when all verify, 1 otherwise. Look first at how the tests and `doctor` already verify
   chains through MiniLocker and build on that, do not duplicate it.
2. **`/metrics` on the dashboard process.** Prometheus text exposition written by hand (no new dependency), served only on loopback with the
   dashboard bearer token (extend the guarded paths). Counters and gauges: calls by status and tool kind, gate runs by gate and status,
   gate and call phase durations in fixed buckets (P27), versions by status, pending approvals, open sessions, builder tokens, egress
   reconfigurations (P25), and wanted-tool rows (P30 if built). **No tool name, query, path or any author text is ever a label or a value.**
3. **Backup and restore.** `toolforge registry backup OUT.tar [--no-ledgers]` writes one archive: a consistent copy of the SQLite file made
   with SQLite's own backup call, the blobs, the ledgers, and `meta.json` with the SHA-256 of each member, the ToolForge version and the
   schema version. Signing keys are **excluded** unless `--with-keys` is given, with a plain warning. `toolforge registry restore IN.tar --into
   DIR` refuses a non-empty destination, applies the same hostile-archive rules as bundle import (plain files only, safe names, entry and
   size caps), checks every hash before writing, migrates an older schema and refuses a newer one.
4. **`docs/operations.md`.** What to watch, what each metric means, how to back up and restore, and what a failed ledger check means.

## Tests

Ledger check on a good chain, an edited line, a truncated file and a missing file; the metrics text parses with a small parser in the test and
contains no author text, with hostile tool names in the registry; the route needs the token and the loopback rule; backup then restore gives
the same rows, blobs and verifying ledgers; hostile archives (a link, `../`, an absolute path, a duplicate member, an oversized member, a
hash mismatch, a newer schema) are refused before anything is written; keys are absent by default.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
toolforge ledger check
toolforge registry backup runs/backup.tar && toolforge registry restore runs/backup.tar --into runs/restored
python3 scripts/check_guide.py
```

## Pitfalls

A backup that copies a SQLite file while it is being written is corrupt; use the backup call. A metrics label built from author text is a
hostile-input hole and a cardinality bomb.
