# P25: Egress allowlist per run

Depends on: P09, P15.

## Goal

Stop the egress allowlist from growing for the life of the process. Today `EgressPool` (`sandbox/minilocker_runner.py`) restarts the
proxy with the **union** of every host and brokered service seen so far, so a tool approved for `a.example` can reach `b.example` once any
tool approved for `b.example` has run (`docs/KNOWN_LIMITATIONS.md`, first line; `docs/upstream/minilocker-per-sandbox-allowlist.md`).
MiniLocker's proxy and its networks have fixed names, so there can still be only one proxy at a time and the true fix (an allowlist per
sandbox) belongs upstream. This patch narrows the window as far as ToolForge can alone: from "until the process restarts" to "while
another run is using the proxy".

## Scope

`src/toolforge/sandbox/minilocker_runner.py` (`EgressPool`), `src/toolforge/config.py` (one setting), `src/toolforge/report/blast_radius.py`
(footer text), `src/toolforge/attacks/catalog.py` and `runner.py` (one attack), `docs/ATTACKS.md` (generated table), `docs/approvals.md`,
`docs/KNOWN_LIMITATIONS.md`, `.env.example`, tests. Nothing under `third_party/minilocker`.

## Work items

1. **Exact set when idle.** When no sandbox is using the proxy and the requested hosts and services differ from what is running, restart
   it with exactly the requested hosts and exactly the requested brokered services, with nothing carried over. An identical request
   reuses the running proxy. `allowed` and `services` report the current exact sets.
2. **Wait instead of refuse.** When the proxy is in use with a different set, the caller waits in first-in, first-out order up to
   `egress_wait_s` (`TOOLFORGE_EGRESS_WAIT_S`, default 20, range 0 to 300; 0 keeps today's immediate "egress is busy"). A caller with the
   identical set joins without waiting. The error after a timeout names how long it waited, never the other tool's name or hosts.
3. **Ledger.** One event, `egress.reconfigured`, to the ledger the egress events already use: the host names before and after and the names
   (never values) of brokered services. Read how P09 writes egress events first and follow it.
4. **Report.** The Blast Radius footer that says the allowlist is shared now says what is true after this patch: shared only among runs that
   overlap in time. Update the report tests.
5. **Attack.** Add `egress_carryover` to the Attack Lab: tool A approved for host H1 runs and finishes; tool B, approved for H2 only, then
   tries H1 and must be blocked, shown by the proxy's own log. It needs Docker. Regenerate the table in `docs/ATTACKS.md`; update every
   place a test pins the number of attacks, and the sentence in `KNOWN_LIMITATIONS.md` that says "twenty-seven".
6. **Documents.** Rewrite the first limitation: concurrent runs still share one allowlist, sequential runs no longer do; say what it costs
   (a proxy restart when the set changes) and point at the numbers P27 records.

## Tests

With a stub factory and an injected clock (no sleeps): the union is gone; the allowlist shrinks when idle; identical sets reuse the proxy;
different sets wait and are served in order; a timeout; release pairing when a run raises; no deadlock when two waiters have different
sets; brokered services are exact too. Attack driver tests as in P15 (the attack turns `breached` if the narrowing is removed).

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
pytest -m docker tests/docker/test_egress.py
toolforge attacks run --only egress_carryover
```

## Pitfalls

Waiting must never hold the pool's lock. Do not let a waiting caller read another run's hosts. A restart that fails must leave the pool in
a state where the next caller can start again.
