# The registry

The registry is the only place that reads or writes tool state: versions, their status, gate results, frozen packages,
approvals, call statistics and search. Code lives in `src/toolforge/registry/`. It is pure standard library (`sqlite3`) and never
runs tool code.

```
$TOOLFORGE_HOME/
  registry.sqlite3          versions, status, gate results, calls, approvals, search index (SQLite, WAL mode)
  blobs/<sha256>.tar.gz     frozen tool packages, named by the SHA-256 of their bytes
```

Look at it with `toolforge registry list` and `toolforge registry show <name>[@<version>]` (add `--json` for scripts). Both are
read-only. A missing measurement is printed as "not measured", never as 0. `toolforge registry gc` is the one command here that deletes, and it
deletes blob files only (see "Garbage collection").

## What is stored

| Table | Holds |
| --- | --- |
| `tools` | One row per tool name and the version that is `active` now (or none). |
| `versions` | One row per version: status, `code_sha` (hash of the package archive), `blob_sha` (the frozen package, once built), the manifest as JSON, who created it, its parent version, timestamps. The tool source is **not** in this table; the blob is the source of truth. |
| `gate_results` | One row per gate run: gate, `passed` / `failed` / `skipped`, detail (plain JSON, capped at 64 KB), start and finish time. |
| `calls` | One row per finished call: ok, duration, error class, session id, time. Since schema version 6 (P27) also `total_ms` and `phase_ms_json`, the same numbers as the call's `forge.call.finished` event. Both are `NULL` ("not measured", never zero) for a call from before that, a session step and a browser plan. |
| `approvals` | One row per approval request: its state (`pending`, `approved`, `denied`), who decided and the request document. The flow is in [approvals](approvals.md). |
| `tool_search` | The full-text index over name, description, `when_to_use` and example text. It has rows only for `active` versions. |
| `demand` | One row per need that `forge_find` could not meet: the cleaned query, how often, first and last seen, best confidence (`none` or `low`). See "Demand signals". |
| `schema_version` | The migrations applied. |

Rules that hold everywhere: versions are immutable, rows are never deleted (except in `demand`, which is pruned; see below), every
timestamp is a UTC ISO string ending in `Z`.
Migrations are an ordered list in `registry/db.py` that is applied once and in order; a database written by a newer ToolForge is
refused rather than guessed at.

## The lifecycle

A tool name has at most one `active` version. `Registry.transition(version_id, to, actor=..., reason=...)` is the only way
a status changes; any move not in this table raises `IllegalTransition` and changes nothing.

<!-- transitions:begin -->
| From | To | Event | Rule |
| --- | --- | --- | --- |
| `submitted` | `verifying` | `forge.verifying` | The pipeline starts. |
| `verifying` | `rejected` | `forge.rejected` | A gate failed. |
| `verifying` | `verified_basic` | `forge.verified` | Every gate that could run passed, but one was skipped. |
| `verifying` | `verified` | `forge.verified` | Gates G1 to G6 passed. |
| `verified_basic` | `active` | `forge.promoted` | Operator `promote` only, with a reason. Refused when the manifest declares network hosts or secrets. |
| `verified_basic` | `pending_approval` | `forge.approval.requested` | The manifest asks for network or secrets and G5 was skipped; the request says so (G7). |
| `verified` | `pending_approval` | `forge.approval.requested` | The manifest asks for network or secrets (G7). |
| `verified` | `active` | `forge.promoted` | Automatic promotion. Refused when the manifest declares network hosts or secrets. |
| `pending_approval` | `active` | `forge.approval.granted` | The operator approves; live examples run first. |
| `pending_approval` | `rejected` | `forge.approval.denied` | The operator denies, the request times out, a live example fails, or a brokered secret has no broker service. |
| `active` | `deprecated` | `forge.deprecated` | A newer version was promoted, or the operator retires it. |
| `active` | `quarantined` | `forge.quarantined` | A runtime violation or a failure rate over the threshold. |
| `quarantined` | `active` | `forge.released` | Operator `release`, with a reason (P08). |
| `deprecated` | `active` | `forge.rolled_back` | Operator `rollback`, with a reason (P12). |
<!-- transitions:end -->

Beyond the table:

* **Operator-only moves** (`actor="operator"`, nothing else is accepted): promoting a `verified_basic` version, approving, releasing
  a quarantined version and rolling back. Promote, release and rollback also need a non-empty reason.
* **Network or secrets need approval.** A version whose manifest declares network hosts or secrets can never go to `active`
  from `verified` or `verified_basic`; it goes through `pending_approval`.
* **Promotion is atomic.** Making a version `active` also deprecates the previous active version, updates `tools.active_version`
  and the search index, all in one transaction. If any step fails, nothing changes. Rollback uses the same code, so it is the
  exact mirror image. Quarantining the active version leaves the tool with no active version until the operator releases it or
  rolls back to an earlier one.
* **Rollback targets are safe by construction.** `deprecated` can only be reached from `active`, so every deprecated version
  passed every gate and approval once.
* **The registry writes no ledger.** `transition` returns the event (`type`, `tool`, `version`, `version_id`, `from`, `to`,
  `actor`, `code_sha`, `ts`, and `reason` when given) for the caller to append. A promotion's event carries a `related` list:
  the events for the versions it deprecated, which belong in those versions' own ledgers.

## Blobs

`registry.blobs` is a content-addressed store: `put(bytes) -> sha`, `get(sha)`, `exists(sha)`, `size(sha)`. Writes go to a temporary
file and are renamed into place, so a reader never sees half a blob. `get` hashes what it reads and raises `blob_corrupt` when it
no longer matches its address, so a damaged blob is never handed to a sandbox. An address is exactly 64 lower-case hex characters;
anything else is refused before any path is built. `attach_blob` records a blob on a version once, and only while the version is
`submitted` or `verifying`.

## Garbage collection

`toolforge registry gc [--dry-run | --no-dry-run] [--older-than DAYS] [--json]` (`registry/gc.py`) removes blob files that nothing can run again:

* the blob of a `rejected` version whose last change is older than `--older-than` days (default 30), unless any version that is not
  rejected-and-old also names the same blob (blobs are content addressed, so identical packages share one file);
* a blob that no version names (left by a crash between `put` and `attach_blob`), once the file is an hour old, so a package being frozen
  at this moment is never taken;
* stray `.tmp-*` files from an interrupted write, under the same hour.

It never touches registry rows (a version keeps its `code_sha`, `blob_sha`, gate results and status), ledgers, approvals or call
statistics, and never the blob of a version in any other status. A rejected version cannot be called, so nothing that ran is lost. It
is a **dry run unless you pass `--no-dry-run`**: the dry run prints what would go and how many bytes, and changes nothing. After a real
run, `registry show` still lists the version; only its frozen package is gone, and `blob_missing` is what asking for it would say.
`tests/test_registry_gc.py` proves each rule with injected clocks.

## Search

`registry.search(query, limit=5)` returns the best active tools, each with name, version, description, score, status, uses and
success rate. The query is reduced to at most 12 plain words and every word is quoted before it reaches SQLite, so a query cannot
carry FTS syntax. Words are stemmed and `word_count` is found by "word". Candidates are the best bm25 matches
(fixed weights favouring the name over the description over the examples); they are then re-ranked with the match, a smoothed success
rate, recency and permissions, and each hit carries a `confidence` and a `why`. The formula and its constants are in `docs/repair.md`.

## Demand signals

A `forge_find` that returns nothing, or whose best match has `low` confidence, is a sign that agents need a tool nobody has built. ToolForge
counts those searches (`services/demand.py`) so that you can see them:

```text
toolforge wanted                  # most asked first
toolforge wanted --min-count 3 --json
```

The dashboard's **Wanted** page shows the same rows. Each row ends with the command that would start a build for it
(`toolforge build '<goal>'`, shell-quoted); nothing is built for you, and a build goes through every gate and approval like any other.

**What is stored.** One row per need in the `demand` table: the query, a count, the first and last time it was seen, and the best confidence
any match reached. Two phrasings of one need share a row: the key is a hash of the query's words, lower-cased, lightly stemmed,
de-duplicated and sorted, so "count words in a file" and "words in a file, count" are one need. Only the first phrasing is kept. The query is
cleaned (no invisible or control characters, whitespace collapsed) and cut to 200 characters. A query in which `secretscan` finds anything
secret-shaped is not stored at all, not even counted. A query with no word in it is not recorded. **No caller identity is stored**: no
session, client or agent id. The query text can still hold whatever an agent typed, such as a name or a path; the secret scan is an early
warning, not a guarantee.

**For how long.** `TOOLFORGE_DEMAND_RETENTION_DAYS` (default 90): every time a miss is recorded, rows not seen for that many days are deleted,
and `toolforge wanted` and the page hide them at once. `0` turns recording off and deletes every row at the next miss.
`TOOLFORGE_DEMAND_MAX_ROWS` (default 2000) caps the table: past it, the rows last seen on the oldest day go first, and among those the
rarest. Pruning happens only when a miss is recorded, so with retention set to 0 and no further searches, old rows stay in the file (hidden
from every view) until the next `forge_find` miss.

**Who can read it.** The operator only. A query is one agent's text, and showing it to another agent would open a channel between them.
`list_wanted` is in `OPERATOR_ONLY`, so the server package can never import it; no meta tool reads the table; and the `forge_find` reply is
the same whether or not a row was written. A failure to record is logged and never reaches the agent.

## Backup and restore

`toolforge registry backup OUT.tar [--no-ledgers] [--with-keys]` writes one archive: a consistent copy of the SQLite file made with SQLite's
own backup call, the blobs, the ledgers, and `meta.json` with the SHA-256 of every member, the ToolForge version and the schema version.
Signing keys are left out unless `--with-keys` is given. `toolforge registry restore IN.tar --into DIR` refuses a non-empty destination,
treats the archive as hostile (plain files only, safe names, entry and size caps), checks every hash before writing, migrates an older
schema and refuses a newer one. The format, the rules and what a ledger check after a restore means are in [operations](operations.md);
the code is `registry/backup.py`. A backup changes nothing in the data directory. It does not include `operators.json` (the dashboard's named operators); add them again after a restore.

## Statistics

`registry.record_call(...)` and `registry.stats(version_id | "name@version" | "name")`. `uses` counts every call; `success_rate`
covers the last 50 calls and is `None` ("not measured") until there are at least 5.

## Limits of this patch

* **History lives in the ledger, not here.** The registry keeps the current status and `updated_at`, not a log of past moves. The
  event that `transition` returns is the history; if a caller fails to append it, that move leaves no trace but the new status.
* **The registry cannot tell who "operator" is.** It accepts the string. The protection is meant to be that no MCP tool
  reaches `transition`, `decide_approval` or `attach_blob`. `tests/test_server_tools.py` has an `ast` test that fails when the
  server package imports `operator_actions` or uses a name in `OPERATOR_ONLY` (`promote`, `release`, `quarantine`, `decide`).
* **Search without FTS5 is cruder.** If this SQLite has no FTS5 when the database is created, search falls back to counting the
  query words found in each tool (scores between 0 and 1, logged once). Scores from the two back ends are not comparable. A database
  created without FTS5 keeps using the fallback even if SQLite is upgraded later.
* **Blobs are not inspected or capped, and collection is manual.** The store trusts the caller for what the bytes are and how big they
  may be (the build gate caps them in P06). Only `toolforge registry gc` deletes a blob, and nothing runs it for you.
* **Local disk only.** SQLite's WAL mode does not work over network file systems. Writers wait at most 5 seconds for each other
  (across processes too) and then fail with `registry_busy`.
