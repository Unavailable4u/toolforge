# P30: Demand signals

Depends on: P12, P17.

## Goal

Tell the operator which tools agents keep asking for and not finding. Every `forge_find` that returns nothing, or only low-confidence
matches, is a signal about a missing capability, and today it is thrown away. Record it, count it, and show it to the person who decides what
gets built, without giving agents a way to read what other agents asked.

## Scope

`src/toolforge/registry/db.py` (one new migration, appended), `src/toolforge/services/demand.py` (new), `src/toolforge/server/tools.py`
(one call in `forge_find`), `src/toolforge/cli_wanted.py` (new), `src/toolforge/cli.py`, `src/toolforge/dashboard/views.py` and `static/`
(a page), `src/toolforge/config.py` (two settings), `docs/registry.md`, `docs/dashboard.md`, `.env.example`, tests.

## Work items

1. **Table.** A new migration (never edit a released one) adds `demand`: `key`, `query`, `count`, `first_seen`, `last_seen`,
   `best_confidence`. `key` is a hash of the sorted, normalised query tokens, so "count words in a file" and "words in a file, count" are one
   row.
2. **Recording.** `DemandRecorder.record(query, results)` runs inside `forge_find` when there are no results or the best is `low`. The
   query is agent text: cleaned, capped at 200 characters, and scanned with `secretscan`; a query that looks like it holds a secret is not
   stored at all. A recording failure never changes the answer to the agent.
3. **Reading is operator-only.** `list_wanted` is added to `OPERATOR_ONLY` so the server package can never import it, and no meta tool
   reads the table. The agent's `forge_find` reply does not change.
4. **Operator views.** `toolforge wanted [--min-count N] [--json]` and a "Wanted" page on the dashboard: query, count, first and last seen,
   and the command to start a build (`toolforge build "<goal>"`, which still goes through every gate and approval).
5. **Retention.** `demand_retention_days` (`TOOLFORGE_DEMAND_RETENTION_DAYS`, default 90; 0 keeps nothing) and
   `demand_max_rows` (default 2000, oldest and rarest dropped first); the prune runs when a row is recorded.
6. **Documents.** `docs/registry.md` says what is stored and for how long; `docs/dashboard.md` describes the page.

## Tests

The migration; two phrasings of one need share a row; a hostile query is stored cleaned and capped; a secret-shaped query is not stored;
a recording error does not reach the agent; retention and the row cap with an injected clock; the guard test still passes with
`list_wanted` listed; the CLI and the dashboard route; a `forge_find` with a good match records nothing.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
toolforge wanted --json
python3 scripts/check_guide.py
```

## Pitfalls

Queries can hold names, paths and secrets. Store the least that is useful, say what that is in the docs, and let the operator turn it off
(retention 0).
