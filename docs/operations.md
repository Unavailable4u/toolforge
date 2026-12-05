# Operating ToolForge

For one person who keeps ToolForge running for months. Three things: see how it is behaving (`/metrics`), prove the history was not edited
(`toolforge ledger check`), and move or recover the data (`toolforge registry backup` and `restore`). Everything here is read-only except
`restore`, which writes only into a folder that is new or empty.

The data directory (`$TOOLFORGE_HOME`) is a SQLite file, a folder of blobs and a folder of ledgers ([registry](registry.md)); today the
only other thing in it that matters is `keys/`, if you made a signing key.

## What to watch

`/metrics` is served by the dashboard process, in Prometheus text format. It exists only when the dashboard listens on a loopback address
**and** a token exists (an operator, or the deprecated `TOOLFORGE_DASHBOARD_TOKEN`); otherwise it answers 404. Every request needs
`Authorization: Bearer <token>`, and a viewer may read it, and `Host` and
`Origin` are checked as for the rest of the dashboard ([dashboard](dashboard.md)).

```yaml
scrape_configs:
  - job_name: toolforge
    metrics_path: /metrics
    authorization: { credentials_file: /path/to/token }   # a file holding only the token
    static_configs: [{ targets: ["127.0.0.1:8787"] }]
```

A scrape only reads. Nothing in it is a tool name, a search query, a path, an error message or any other text an author or an agent wrote:
every label value comes from a closed list in code, and a value outside the list is counted as `other`. The set of series is therefore
fixed, and a hostile tool cannot make it grow (`tests/test_dashboard_metrics.py`).

<!-- metrics:begin -->
| Metric | Type | Labels | Meaning, and what to do about it |
| --- | --- | --- | --- |
| `toolforge_info` | gauge | `version` | The ToolForge version that is running. |
| `toolforge_registry_schema_version` | gauge | none | The registry schema version. After an upgrade it should have gone up by the number of new migrations. |
| `toolforge_versions` | gauge | `status` | Tool versions by lifecycle status (all statuses are always present, with 0). A growing `quarantined` or `pending_approval` is work for you. |
| `toolforge_approvals_pending` | gauge | none | Approval requests waiting for you. Overdue ones are denied the next time anyone lists approvals; this gauge does not do that. |
| `toolforge_sessions_open` | gauge | none | Sessions recorded as open. A number that only grows means sessions are not being closed; `toolforge sessions list` shows them. |
| `toolforge_wanted_rows` | gauge | none | Distinct searches that found nothing useful ([demand signals](registry.md)). |
| `toolforge_calls_total` | counter | `status` (`ok`, `error`), `kind` | Finished calls. A rising `error` rate for one kind is the first sign of a broken tool or a broken sandbox image. |
| `toolforge_gate_runs_total` | counter | `gate`, `status` | Gate runs and their results. `skipped` that never goes away means a gate cannot run (no Docker, no model). |
| `toolforge_gate_duration_seconds` | histogram | `gate` | How long gate runs took. G3 includes the mutation step ([verification](verification.md)). |
| `toolforge_call_phase_seconds` | histogram | `phase` | Where call time goes (`open`, `seed`, `restore`, `harness`, `audit`, `destroy`). Calls recorded before phase timings, session steps and browser plans are in no histogram, and a phase that never happened has no series. |
| `toolforge_egress_reconfigurations_total` | counter | none | Egress proxy restarts recorded in the ledgers ([approvals](approvals.md)). Frequent restarts mean runs alternate between different host lists and wait for the proxy. |
| `toolforge_builds_total` | counter | `usage` (`reported`, `not_reported`) | Finished builds in the build ledgers, by whether the model provider reported its token use. |
| `toolforge_builder_tokens_total` | counter | `direction` (`in`, `out`) | Tokens the builder spent, from builds that reported them. **Absent** until one build has reported usage: not measured is never shown as zero. |
| `toolforge_ledger_scan_complete` | gauge | none | 1 when the last scrape read every ledger file, 0 when a limit stopped it. The two ledger-derived counters above, and the builds counter, are then lower bounds. |
<!-- metrics:end -->

The two ledger-derived counters are sums over the ledger files on disk, which are never deleted, so they only grow. A scrape reads at
most 64 MB of ledger files and remembers what it read, so a large history converges over a few scrapes.

## Checking the history

```
toolforge ledger check                       # every ledger file
toolforge ledger check --tool word_count@1.0.0
toolforge ledger check --json                # includes each file's last hash
```

Each ledger file is a hash chain: every event carries the hash of the one before it. The check re-computes the chain with MiniLocker's own
code (the code the dashboard and bundle import use) and reports, for each failing file, the first broken link by line. It exits 0 when
every file verifies and no version has lost its ledger, and 1 otherwise. It changes nothing.

**What a failure means.** The ledgers are the record of what each tool did. A failing file is not repaired, because a repaired history is not a
history. What it tells you depends on the message:

| Message | What happened |
| --- | --- |
| `event N: content tampered` | A line was edited after it was written. |
| `event N: chain broken` or `bad id` | An event was removed from the middle, or events were reordered. |
| `a line is not a valid event` | A line was edited or damaged so that it no longer parses. |
| `the last line is incomplete` | The file was cut off in the middle of a line, or a run is writing to it right now. Run the check again when no run is active. |
| `the file is empty`, `the file holds no events` | The file was truncated or never finished. |
| `does not end with a line ending` | The file was cut off just before the line ending; the next event written would be glued to the last line and damage it. |
| `this is a link or another special file` | Ledger files are plain files and links are never followed. |
| `MISSING name@version: ... no verification ledger` | The registry has gate results for the version but its `verify-*.jsonl` is gone. |

For a failing version, treat what it did as unknown: `toolforge quarantine` it, then decide. Keep the damaged files for inspection; do not
overwrite them. If you also have a backup from before the damage, `restore` it into a new folder and compare.

**What the check cannot see.**

* A file cut off exactly after a complete event still verifies. A hash chain proves that nothing in it was changed or taken out of the
  middle; it cannot prove that the end is the end. If that matters to you, keep the `head` hashes from `--json` somewhere else and compare
  them later (an exported bundle also records the head of its ledger, [provenance](PROVENANCE.md)).
* A deleted call ledger cannot be noticed, because the registry does not record call ledger names. Only a lost verification ledger is noticed.
* Someone who can rewrite a whole file and its chain consistently can do it undetected; the chain is tamper-evident against edits, not
  against an owner of the disk. Backups made earlier are what you compare against.

Without MiniLocker (`git submodule update --init third_party/minilocker`) nothing can be verified and the command says so.

## Backup and restore

```
toolforge registry backup runs/backup.tar                # registry, blobs, ledgers; no signing keys
toolforge registry backup runs/backup.tar --no-ledgers
toolforge registry backup runs/backup.tar --with-keys    # also your PRIVATE signing key; read the warning
toolforge registry restore runs/backup.tar --into runs/restored
TOOLFORGE_HOME=runs/restored toolforge ledger check
```

**What is in a backup.** One uncompressed tar archive: `registry.sqlite3` (a consistent copy made with SQLite's own backup call, so it is
sound while ToolForge is running; copying the file with `cp` while it is in use can give a corrupt copy), `blobs/`, `ledgers/`, `meta.json`
(the SHA-256 and size of every member, the ToolForge version, the registry schema version), and `keys/` only with `--with-keys`.

The operators file (`operators.json`, [dashboard](dashboard.md#operators-and-roles)) is **not** in a backup: it holds a hash of each operator's token, which is a
credential. After a restore, add the operators again with `toolforge operators add`.

**What is not.** Signing keys, unless you ask: the archive then holds `keys/signing.key`, so anyone who can read it can sign tools as you.
Without `--with-keys`, a restored folder has no key and no trusted-key list: run `toolforge keys init` and trust keys again, or restore a
backup made with `--with-keys`. Also not in it: Blast Radius reports (derived; `toolforge report` rebuilds them from the ledgers), and
anything else you put in the folder. Sessions that were open at backup time describe sandboxes that no longer exist; the registry marks
them lost.

`OUT.tar` must not exist (a backup is never overwritten) and must be outside `$TOOLFORGE_HOME`. Write it to another disk. A ledger that is
being written while the backup runs may be cut off in its last line; the ledger check reports that as an incomplete last line.

**Restoring.** The destination must not exist or must be an empty folder; an existing data directory is never merged or overwritten.
Restore treats the archive as hostile input, the same way bundle import does ([provenance](PROVENANCE.md)). Before anything is written to
the destination it reads the whole archive and refuses it for: a member that is not a plain file (a link, folder or device), a name outside
the fixed shapes (`../`, an absolute or backslash path, an unknown file), a member twice or two names that differ only by case, a member
over its size limit, too many members, a hash that does not match `meta.json`, a `meta.json` that does not name exactly the members that are
there, a damaged database, and a registry or format newer than this ToolForge. It then writes into a fresh folder next to the destination,
hashing again as it writes, checks the database and migrates an older registry, and only then moves the folder into place. On any failure
the destination is as it was. After a restore the command runs the ledger check on the restored folder and warns if a chain fails; a
damaged ledger in the backup was damaged before the backup.

Limits: 100,000 members, 16 GB in all, 2 GB for the database, 512 MB for a blob, 64 MB for a ledger file. A data directory beyond them is
refused by the backup with a message saying which file.

Then point `TOOLFORGE_HOME` at the restored folder. Run `toolforge doctor` to see that Docker, the images and the folder are ready.

## A routine

* Daily: a scrape of `/metrics`; alert on `toolforge_ledger_scan_complete == 0` for a long time, on `toolforge_versions{status="quarantined"}`
  rising, and on the `error` share of `toolforge_calls_total`.
* Weekly: `toolforge ledger check` (exit code 1 is the alert) and `toolforge registry backup` to a dated file on another disk; keep a few.
* After each backup you plan to rely on: restore it once into a scratch folder and run the ledger check there. A backup that was never
  restored is a hope.
* Monthly: `toolforge registry gc` (a dry run first) to remove blobs nothing can run again.
