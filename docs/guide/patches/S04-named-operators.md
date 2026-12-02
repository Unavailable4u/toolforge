# S04: Optional: named operators and a read-only role

Depends on: P17, P31. Not required.

## Goal

Replace "one operator with a shared token" (`docs/KNOWN_LIMITATIONS.md`) with a small step up: several named operators, each with a token
that can be revoked, a read-only role for people who may look but not decide, and the name written into the history. This is not a login
system, accounts with passwords, single sign-on or multi-tenancy; there is still one registry.

## Scope

`src/toolforge/operators.py` (new), `src/toolforge/cli_operators.py` (new), `src/toolforge/netguard.py`,
`src/toolforge/dashboard/app.py`, `src/toolforge/services/operator_actions.py`, `docs/dashboard.md`, `docs/approvals.md`,
`docs/KNOWN_LIMITATIONS.md`, tests.

## Work items

1. **Store.** `$TOOLFORGE_HOME/operators.json`: name, role (`admin` or `viewer`), a SHA-256 of the token, created, revoked. Tokens are long
   random values from `secrets`, printed once by `toolforge operators add NAME --role viewer` and never stored in clear. Compare in constant
   time.
2. **Dashboard.** Each request is checked against the store. A viewer can read every page and cannot approve, deny, promote, quarantine,
   release or roll back. The existing `TOOLFORGE_DASHBOARD_TOKEN` keeps working as an operator named `legacy` with the admin role, and the
   docs say it is deprecated.
3. **History.** `operator.jsonl` events gain `by` (the operator's name). A command-line action has no token, so it records the operating
   system user as `by` with `claimed: true`, and the docs say that is a label and not proof.
4. **The agent's token is separate.** The MCP server's bearer token stays its own thing; an operator token never opens the MCP port and the
   agent token never opens the dashboard (a test for each).
5. **Documents.** The "One operator" limitation becomes "A few operators, one registry", with what is and is not proven.

## Tests

Hashing and constant-time compare; a revoked token is refused; a viewer is refused on every mutating route (the test **enumerates the
application's routes** and fails when a mutating one has no role check); the name lands in the ledger; the legacy token; the token
separation in both directions.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
toolforge operators add alice --role viewer
python3 scripts/check_guide.py
```

## Pitfalls

Do not log a token. Do not present the command-line label as identity.
