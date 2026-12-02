# P33: Visual evidence

Depends on: P17, P32.

## Goal

Draw the three things that are hard to read as text, and nothing else. After P17 to P32 the live surfaces are almost all lists and tables: the dashboard
has no SVG or canvas at all (`static/app.js` builds text, tables and badges), and the site's only pictures are the architecture diagram, the gate icons and
the tour stage, which replays a recording. The operator cannot see a tool being forged, the Blast Radius report is the project's main evidence and reads as
a report, and the benchmark and attack figures P32 commits are tables of Wilson intervals that are easy to misread.

Three visuals, each chosen because it carries something text carries badly:

1. **A live gate pipeline** on the dashboard: a tool moving through G1 to G7.
2. **The Blast Radius as a picture**: a sandbox boundary and what the tool touched or tried.
3. **Dot-and-interval plots** for the benchmark, attack and challenger figures, on the dashboard and on the site.

The design rules that already exist apply unchanged: a value that was not measured is hatched and says so, never zero and never a tick
(`site-brief.md`, "Not measured" is its own visual state); nothing is shown by colour alone; every picture has a text alternative and keeps the table it
summarises.

## Scope

`src/toolforge/dashboard/static/{viz.js (new),app.js,style.css,index.html}`, `src/toolforge/dashboard/events.py` (only if a field below is missing from the
event summary), `scripts/build_site.py` and `site/src/{partials/proof.html,styles.css}` (the interval plots), `docs/dashboard.md`, `docs/SITE.md`,
`CHANGELOG.md`, tests. No new dependency, no build step, no image files: every picture is hand-written SVG built from numbers.

## Work items

1. **Gate pipeline (dashboard).** One component, `gateStrip(states)` in `static/viz.js`, drawn on the Live tab (one strip per verification run in
   progress or recently finished) and on the Tool and version page (from the stored gate rows, so the same picture appears with and without a live feed).
   * Seven cells, G1 to G7, in order, each with the gate's short name from the same table the site's gate icons use.
   * States: `pending` (outlined, nothing yet), `running` (a `forge.gate.started` with no finish yet), `passed`, `failed`, `skipped` (dashed outline,
     as in the tour), and `unknown` (hatched, for a gate the feed could not place). Each cell carries the state as a word and, when known, its
     `duration_ms` as text under the cell. Colour is never the only signal.
   * The pure logic lives in `viz.js` as a function from a list of event summaries to seven states, so it can be tested with a scripted sequence:
     `forge.submitted`, then `forge.gate.started` and `forge.gate.passed|failed|skipped` per gate, `forge.verification.aborted`, `forge.verified`,
     `forge.rejected`. An aborted run marks the gate it stopped on and leaves the rest `pending`; it is never drawn as passed.
   * The events already exist and `forge.gate.*` already carries `gate`, `status` and `duration_ms`, which `events.py` whitelists, so no gate timing
     depends on P27. A run needs an id to keep two runs of one tool apart; if the event summary does not carry the verification run id, add it as an
     opaque whitelisted field (it is already in the ledger file name). Nothing else is added to the stream, and no free text from a run reaches the page.
   * The plain event list below the strips stays. The strip adds to it; it does not replace it.
2. **Blast Radius picture (dashboard).** `blastRadius(report)` in `static/viz.js`, drawn above the embedded report on the Tool and version page.
   * It draws from the report's JSON (`GET /versions/{name}/{version}/report`, JSON form), not from the HTML. The embedded HTML report stays below
     as the full record.
   * A sandbox boundary with one row per dimension the report actually has. Row names come from the report; a small label map gives friendly names and
     an unknown dimension is drawn as a generic row, never dropped. Each row is `clean`, `found` (with its count as a number), `not applicable`
     (for example egress under `network none`) or `not measured`, which is hatched. A decoy that was touched is the one thing drawn with emphasis: it is the
     reason the picture exists.
   * The verdict and `ledger_verified` are shown as words beside the picture. A broken ledger or a missing measurement is never smoothed into a
     reassuring picture: if `ledger_verified` is false the whole picture is drawn hatched with that word.
   * All text in the SVG is set with `textContent`; no report text is ever markup.
3. **Interval plots.** A dot at the rate and a bar for the Wilson 95 percent interval, one row per configuration or attack class, axis 0 to 100 percent.
   * Every row prints its run count (`n`) and its interval as numbers. A small sample shows its wide interval; nothing is drawn as an exact rate.
   * A configuration with a `null` rate or interval (not measured, or too few runs) is a hatched row that says "Not measured yet", never a dot at zero.
   * No "better" or "worse" wording is added. The existing rule from P16 stands: a difference is called supported only when the intervals do not overlap,
     and the table beside the plot keeps saying so.
   * **Site:** `scripts/build_site.py` writes the plot as inline SVG at build time from `site/data/results.json` through the same `fig()` and null handling
     as the tables, so it works with JavaScript off and needs no script. With all-`null` data the evidence section looks as it does now.
   * **Dashboard:** the Benchmark and Attack lab tabs draw the same plot from the stored result files, in `viz.js`.
4. **Shared look.** Colours are CSS variables already in `style.css` and `site/src/styles.css`; no new palette. Text contrast stays at least 4.5:1 in both
   themes (the site check already enforces it; extend its list of pictures). Any motion stops under `prefers-reduced-motion`; the pipeline needs
   none and a cell may simply change state.
5. **Text alternatives.** Each SVG has a `<title>` and a `<desc>` that say the same as the picture in words (for the pipeline: each gate and its state;
   for the plot: each row's rate, interval and `n`). The table or list the picture summarises is kept on the page.
6. **Docs.** `docs/dashboard.md` and `docs/SITE.md` each gain a short section on the new pictures and the rule that they are drawn from the same data as the
   tables. `CHANGELOG.md` gets an entry. The version is not bumped here (P32 owns `0.2.0`).

## What this patch does not draw

Graphs of the P31 metrics (an operator who wants them points Grafana at the metrics endpoint), the wanted-tools page (P30, a table is enough), the lockfile,
lint, egress and mutation figures (text-shaped), a picture of the ledger's hash chain (it looks like evidence and explains nothing), and the approval
permission diff (the diff is the decision; leave it as P09 and P17 built it). Do not add them here.

## Tests

* The gate-state logic against scripted sequences: a clean run, a failed gate, a skipped G5 (drawn dashed, the version stays `verified_basic`), an aborted
  run, two interleaved runs of different tools, a late or repeated event, and an event for a gate id outside G1 to G7 (ignored, not drawn).
* The Blast Radius picture from reports that are clean, have a decoy event, have a `not measured` dimension, have a broken ledger, and have a dimension
  name the label map does not know.
* Hostile input: a tool label, a gate summary and a dimension name containing markup render as text; the static test's list of forbidden constructs
  (`tests/test_dashboard_static.py`) is run over every `.js` file in `static/`, including `viz.js`, and the dashboard's content-security policy is unchanged.
* Interval plots: positions match the documented formula for a fixture of rates and intervals; a `null` row is hatched and carries the words "Not measured
  yet"; a row with a small `n` still prints `n`; no row is drawn at zero for a missing value.
* The site builds offline from a fixture `results.json` and from the all-`null` one; every SVG has a `<title>` and a `<desc>`; the contrast and offline
  checks pass; `dist` stays under its size cap; the page works with scripts disabled.
* A browser test for the dashboard strip and picture, marked like the existing browser tests (`tests/browser/`), skipped where no browser is installed.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
python scripts/build_site.py --release
python3 scripts/check_guide.py
toolforge dashboard      # manual: open Live while `toolforge submit` runs, then a tool's Blast Radius, then Benchmark
```

## Pitfalls

Do not draw an absence as a zero or a tick. Do not add a chart library; the pictures are a few hundred lines of SVG. Do not let any text from a tool, a run or
a report become markup. Do not put the interval plot's numbers anywhere the table does not also have them. Do not start a sandbox, a run or a benchmark from
the dashboard to make a picture appear; it draws stored and streamed data only (P17).
