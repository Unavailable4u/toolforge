# The operator dashboard

`toolforge dashboard` serves a small web page for the person who runs ToolForge. It shows the registry, why a tool was accepted or
rejected, the permissions an approval request asks for, the Blast Radius report, the live event stream, the sessions and the tools agents searched for and did not find, and it lets
the operator approve, deny, promote, quarantine, release, roll back and close a session. It is FastAPI plus one static page of plain
JavaScript. There is no build step and no other dependency.

```text
toolforge dashboard                       # http://127.0.0.1:8787/
toolforge dashboard --port 9000 --runs-dir ./runs
```

It is a **separate process** from `toolforge serve`. Both read the same registry and `TOOLFORGE_HOME`. The MCP server does not import the
dashboard and an agent has no route to it: an agent can ask for approval, only a person can give it.

## Who may reach it

| Setting | Default | Meaning |
| --- | --- | --- |
| `TOOLFORGE_DASHBOARD_HOST` | `127.0.0.1` | Address to bind. Anything that is not loopback needs a token (an operator, or the legacy token) or the command **refuses to start**. |
| `TOOLFORGE_DASHBOARD_PORT` | `8787` | Port. |
| `TOOLFORGE_DASHBOARD_TOKEN` | none | **Deprecated.** One shared bearer token that acts as an admin named `legacy`. Use named operators instead (below). Read from the environment only, never printed. |
| `TOOLFORGE_DASHBOARD_ALLOWED_HOSTS` | none | Extra `Host` values (comma separated), for another name or a reverse proxy. |
| `TOOLFORGE_DASHBOARD_ALLOWED_ORIGINS` | none | Extra `Origin` values (comma separated). |

The rules are the ones the MCP listener uses (`toolforge.netguard`, see [clients.md](clients.md)): the `Host` header must be one the listener
expects, an `Origin` header must be a loopback origin or a configured one, and the token comparison takes the same time wherever the first
difference is. Two things differ because a browser is the client:

* **The page loads without the token, the data does not.** A browser cannot attach a bearer header to a page load, so `/` and
  `/static/*` are served to anyone who passes the `Host` and `Origin` checks. They contain no server data. Everything under `/api` needs
  the token when one is set, and the routes check it again themselves. The page asks for the token, keeps it for that tab only, and sends it in
  an `Authorization` header.
* **There are no cookies.** With no cookie, a page on another origin has nothing to ride on. A request that changes state must also be
  `application/json` (anything else gets `415`), and a foreign `Origin` is refused whether or not a token is set.

There is no encryption. Beyond a trusted network, put a TLS-terminating proxy in front of it. A loopback address protects against other
machines, not against other users or programs on this one.

## Operators and roles

This is a small step up from one shared token. It is not a login system: no passwords, no single sign-on, one registry.

```
toolforge operators add alice --role viewer     # prints alice's token once
toolforge operators add bob --role admin
toolforge operators list                        # names, roles, dates; never a token
toolforge operators revoke alice
```

`$TOOLFORGE_HOME/operators.json` holds, for each operator, a name, a role, the SHA-256 of the token, when it was made and when it was
revoked. A token is 256 random bits from `secrets`, shown once by `add` and never stored in clear, so a hash without a salt is enough: there is
nothing to guess. The file is written in one step with mode `0600`. Names are lower-case, start with a letter, and are never reused (even
after a revocation), so a name in the history always means one person. `legacy`, `local`, `operator`, `forge`, `agent` and a few more are
reserved because the history already uses them for things that are not people.

* **`viewer`** reads every page, including `/metrics`, and decides nothing. **`admin`** can also approve, deny, promote, quarantine,
  release and roll back, and close a session. A viewer who tries gets `403` with the code `read_only_role` before any action runs. Every
  route that is not a `GET` carries the admin check, and `tests/test_dashboard_operators.py` enumerates the application's routes and fails
  when a mutating one does not.
* **A token is compared by its hash, in constant time, against every row** (revoked ones too) before the answer is decided. A revoked token
  is refused on the next request: the file is re-read when it changes, with no restart. A name added while the dashboard runs works at once.
* **It fails closed.** With no operator and no legacy token the dashboard is open on a loopback address only (the history then says `local`,
  a claim). Once the file has held any operator, even if every one is revoked, a token is required: revoking the last operator does not
  open the dashboard. A file that cannot be read in the documented shape accepts nothing. Beyond loopback the dashboard refuses to start with
  nothing configured, and if the file is emptied later it answers `401` to everything under `/api` and `/metrics`.
* **`TOOLFORGE_DASHBOARD_TOKEN` is deprecated.** It still works, as an admin named `legacy`. It is one shared secret, so `by: legacy` proves
  that someone held that secret and nothing about who. Replace it with named operators and unset it.
* **The agent's token is separate.** `TOOLFORGE_SERVER_TOKEN` opens the MCP port and never the dashboard, even if the same value is also set
  as the legacy token or registered as an operator's. An operator token has no route to the MCP port, which compares only its own token.
* **A token is never logged**, never put in an error and never shown by `repr`; a request header that holds one is redacted if it is logged.

**What the history says.** Events written to `operator.jsonl` gain `by` and `claimed`. An action made on the dashboard carries a token, so
`by` is the operator's name and `claimed` is `false`: the token was proved. An action made on the **command line** carries no token, so
`by` is the operating system user and `claimed` is `true`. That is a label the process read from its environment, not proof of who typed it:
anyone who can run the command can run it as anyone. Read `claimed: true` as "the system says", never as an identity. The same holds for
`local`, an unauthenticated loopback dashboard. Automatic events (a timed-out request, a runtime quarantine) have no `by`.

**What this does not do.** The file is not hash-chained, so anyone who can write `$TOOLFORGE_HOME` can add an admin, as they could edit the
registry. Adding and revoking an operator is not itself written to a ledger. There is no expiry, rate limit or lockout. `toolforge registry
backup` does not include `operators.json` (a token hash is a credential), so after a restore the operators are added again. The page shows
the same buttons to a viewer; a viewer's click is refused with a message naming the role.

## What is on the page

* **Registry**: every tool with its active version, how many versions are in each status, the success rate and a description; search by
  name or description and filter by status. A success rate with fewer than five recent calls is drawn hatched and says `not measured`, never `0%`.
* **Tool**: versions with their kind, who made them, the lineage (which version was derived from which), and a link to each version.
* **Version**: its kind, permissions (network, secrets, and whether it drives a browser), the steps of a browser plan, the gate strip and the gates with their summaries and hints, the gate history, the stored Blast Radius report (summary, picture, and the full
  page inside a sandboxed frame), recent calls (each time links to the call's page, which draws where its time went as a stacked bar and a table; a call
  without recorded phases says `not measured` and draws nothing), a **Verify the hash chain** button that re-reads the ledger files a page at a time and checks each
  chain, and the operator actions that apply to its status.
* **Approvals**: the permission diff first (what the version adds to, keeps from and removes from the active one), then, for a browser plan, every step it will run, then the gates, the skipped
  gates, whether each brokered secret has a broker, and what the network allowance does not stop. The diff is the decision, not the description.
* **Sessions**: open and closed sessions by public name, and a **Close** button.
* **Wanted**: what agents searched for with `forge_find` and did not find (no match, or only a low-confidence one), most asked first: the
  query, how often, the best match it got, first and last seen, and the `toolforge build` command that would start a build for it, to copy.
  The page runs nothing. The queries are agent text, cleaned by the server and written with `textContent`; what is stored and for how long is
  in [the registry](registry.md#demand-signals). With `TOOLFORGE_DEMAND_RETENTION_DAYS=0` the page says recording is off.
* **Attack lab** and **Benchmark**: the newest stored result (see below). An attack run is drawn from the file `toolforge attacks run --json` writes: the counts, then one row per attack with its verdict, its evidence and its checks. Only `contained` is green; `breached` is red, and `inconclusive` and `skipped` stay amber, because an attack that could not be judged is not a defence that held. Both pages draw [interval plots](#the-pictures) above their tables.
* **Live**: one gate strip per verification run on the feed, then new ledger events and finished calls as they happen.

A report that was never stored, a ledger that cannot be verified here and a number that was not measured are shown as gaps. A tick never
stands for something that was not checked.

## The pictures

Three things are drawn (P33), as SVG written by `static/viz.js`; there is no chart library and no image file. Each is drawn from the same data as
the list or table beside it, which stays on the page. A value that was not measured is hatched and says so in words; it is never a zero or a
tick. Every state is a word and an outline style as well as a colour, each picture has a `<title>` and a `<desc>` that say it in words, nothing
moves, and all text is set with `textContent`. Drawing a picture reads stored or streamed data only.

**Gate strip** (Live and Version). Seven cells, G1 to G7, with the short names from `GATE_INFO`. A cell is `pending`, `running`, `passed`,
`failed`, `skipped` (dashed) or `unknown` (hatched).

* On **Live**, a strip is built from the events of one verification run (at most the eight newest runs; the page asks for the last 100 events,
  so an older run may be missing or have gates marked `unknown`). Two runs of one tool are kept apart by the run id in the ledger's file name.
  `duration_ms` is printed under a finished gate. A gate the run went past without the feed showing a result is `unknown`. After an abort, the
  gate it stopped on is `unknown` with `run aborted` and the later ones stay `pending`. After a failure the later ones are `pending`, `not run`.
* G7 has no `forge.gate.*` events: it follows the approval request and the operator's decision, matched by the request's id.
* On **Version**, the strip is built from the stored gate rows, which have no durations. G7 is the approval request's state, or `skipped`,
  `not needed` for a version that asks for no approval. Rows left by an older run after a failed gate are not drawn.

**Blast Radius** (Version). The sandbox as a boundary, with one row per area the stored report has: `clean`, `found` (with a count, and an arrow
crossing the boundary), `not applicable` or `not measured`. A row adds up what the containment run and the sampled real calls saw, and takes
into account every violation the verdict names, so no row is `clean` while the verdict names something in it. A touched decoy is outlined
heavily and says `DECOY TOUCHED`. An area the picture does not know gets a row under its own name and is never `clean`. When the ledger did not
verify, the whole picture is hatched with `ledger not verified`, and only what was found keeps its word. With no stored report nothing is drawn.

**Interval plots** (Benchmark and Attack lab). A dot at the rate and a bar for its Wilson 95 percent interval, one row each, on an axis from 0
to 100 percent, with the rate, the interval and `n` printed. A position is `x = 260 + value × 280` in the drawing's own units, the same as on
the [website](SITE.md#interval-plots). A row without a rate or an interval is hatched and says `Not measured yet`. The Benchmark page plots the
configurations, the Attack Lab line and gate G5 against planted defects. The Attack lab page plots one row, the share of attempted attacks that
were contained (a skipped attack was not attempted), because a stored attack run has no attack classes; its interval is computed in the page
with the same formula as `bench/stats.py`, and a test compares the two.

## What it will not do

* **It never starts a sandbox.** Approving a version whose manifest has live examples has to run them once in a sandbox. The dashboard
  refuses that approval (the version stays `pending_approval`, nothing is written) and the page says to use `toolforge approvals approve`.
  Denying needs no sandbox and works here.
* **It never starts an attack run or a benchmark.** They are command-line tools. The Attack lab and Benchmark pages read what they stored:
  `<runs>/attacks/attacks-<time>.json` and `<runs>/bench/<run>/summary.json`, where `<runs>` is `./runs` or `--runs-dir`. With no file they say
  `no results yet`. There is no endpoint that runs one.
* **It never shows the secret half of a session id.** Calls and sessions are shown by public id only.

## Same functions, same refusals

Every write calls the function the command line calls (`toolforge.services.operator_actions`), so the same refusals apply and the same ledger
events are written, by the same actor (`operator`):

| Page action | Request | Function | Refused when |
| --- | --- | --- | --- |
| Approve, Deny | `POST /api/approvals/{id}` `{decision, reason}` | `decide` | no reason; request already decided; package changed since the request; a secret with no broker; a live example needs a sandbox |
| Promote | `POST /api/versions/{name}/{version}/promote` `{reason}` | `promote` | no reason; status is not `verified_basic` or `verified`; the manifest asks for network or secrets (that is approval) |
| Quarantine | `POST /api/tools/{name}/quarantine` `{reason, version?}` | `quarantine` | not `active` (the version defaults to the active one) |
| Release | `POST /api/tools/{name}/release` `{reason, version}` | `release` | not `quarantined` |
| Roll back | `POST /api/tools/{name}/rollback` `{reason, version}` | `rollback` | never active, or needs an approval it does not have |
| Close | `POST /api/sessions/{id}/close` | `cli_sessions.close_one` | unknown session (a close of a live session is requested and the owning server closes it) |

A reason is required and is written to the ledger. A refusal is `409` (state), `404` (unknown), `400` or `422` (a bad request). When the registry
changed but the ledger line could not be written, the answer is `200` with `ledger_written: false` and a warning, because the change is made and
a retry would be refused: the registry is the truth, the ledger is the history. Overdue approval requests are denied whenever the list or a
request is read, exactly as every `toolforge approvals` command does first; it can only say no.

## Metrics

`GET /metrics` (P31) is Prometheus text, not part of `/api`. It is served only when the listener is bound to a loopback address **and** a
token is set (an operator, or the legacy token); otherwise it answers `404` with `metrics_disabled`. It needs the same bearer token, checked by `NetGuard` and again by the
route. Its content, what each metric means and why no tool name or other author text can appear in it are in
[operations](operations.md).

## The API

All under `/api`; the token rule above applies.

| Route | Answer |
| --- | --- |
| `GET /meta` | version, lifecycle statuses, the gates in plain language, `token_required`, and `operator` (the name, role and `claimed` of the token used) |
| `GET /tools?q=&status=&limit=&offset=` | tools |
| `GET /tools/{name}` | versions and lineage |
| `GET /versions/{name}/{version}` | manifest, permissions, gates with hints, gate history, stats, flags, available actions, recent calls |
| `GET /versions/{name}/{version}/calls?limit=&before=` | calls, newest first, paged backwards; each has `total_ms` and `phase_ms`, or `null` for "not measured" |
| `GET /versions/{name}/{version}/calls/{id}` | one call with its `phases` in order, `total_ms` and `unattributed_ms`; `phases` is `null` when none were recorded; a call of another version is a 404 |
| `GET /versions/{name}/{version}/report?format=json\|html` | the stored Blast Radius report (never generated here) |
| `GET /ledger/{name}/{version}/verify?limit=&offset=` | hash-chain check of one page of ledger files |
| `GET /approvals?status=` and `GET /approvals/{id}` | requests, with the permission diff |
| `GET /sessions?state=open\|all` | sessions |
| `GET /wanted?min_count=&limit=` | unmet `forge_find` searches, most asked first, with the build command (P30) |
| `GET /attacks`, `GET /bench` | stored results |
| `GET /events?replay=&max_events=` | server-sent events: `ready`, then `ledger` and `call` events |

The event stream is built from the registry's `calls` table and from the ledger files, read from where the last poll stopped. An event is a
summary (type, actor, time, tool, a few short fields, and for a verification ledger its run id as `run`); payloads, call arguments and call
results never go on it. A browser's `EventSource` cannot send
a header, so the page reads the stream with `fetch`.

## Text that a tool wrote

A description, a gate hint or a report line is text from a stranger. The server removes invisible and control characters and cuts long text before it leaves
(the same function the MCP server uses), and the page writes it with `textContent` only. `tests/test_dashboard_static.py` fails if the script ever
gains an HTML sink (`innerHTML`, `insertAdjacentHTML`, `document.write`, `eval` and the rest). The one place server HTML is shown, MiniLocker's own
rendering of the Blast Radius report, goes into a frame with an empty `sandbox` attribute and is served with a policy that allows no script. The page's
content-security policy allows scripts from itself only and has no inline script. A description the injection scanner suspects carries a `flagged` badge.

## Limits

* Ledger events on the live page come from at most the 5,000 most recently changed ledger files per poll; call completions come from the registry and are
  not affected. Ledger verification reads at most 8 MB per file and 100 files per request.
* A real browser exercises only the pictures: the Live strip, the Version page's strip and Blast Radius, and the two pages with plots
  (`tests/browser/test_dashboard_browser.py`, headless Chromium). The rest of the page was checked by reading its source, by `node --check` and
  by the tests that drive the API.
* One dashboard process and one registry. Operators are named and have a role, but there are no passwords or accounts, and a command-line name is a claim (see [Operators and roles](#operators-and-roles)).

Proven by `tests/test_dashboard_api.py`, `tests/test_dashboard_security.py`, `tests/test_dashboard_events.py`, `tests/test_dashboard_static.py`,
`tests/test_dashboard_results.py`, `tests/test_dashboard_viz.py` (needs Node), `tests/browser/test_dashboard_browser.py` (needs a browser),
`tests/test_registry_calls.py`, the `token_paths` tests in `tests/test_netguard.py`, and for operators
`tests/test_operators.py`, `tests/test_dashboard_operators.py`, `tests/test_cli_operators.py`, `tests/test_netguard_credentials.py` and
`tests/test_operators_history.py`.
