# The website

A static, single-page site that explains ToolForge to someone who has never heard of it. It is built from `site/src` into `site/dist` by
`scripts/build_site.py`, with no Node and no bundler, and published to GitHub Pages by `.github/workflows/pages.yml`. The page makes no
network request, sets no cookie and runs no analytics.

## Build and preview

```
pip install -e .
python scripts/build_site.py                      # a preview build into site/dist
python -m http.server -d site/dist 8000           # then open http://localhost:8000 (not file://)
python scripts/build_site.py --release            # what the workflow runs
```

The build prints where it got the repository address: `--repo-url`, then `repo_url` in `site/site.json`, then `GITHUB_REPOSITORY`, then the
`origin` remote (an ssh remote is turned into an https address; a token in a remote is dropped). With none of them it uses a placeholder and
warns. `--release` refuses a placeholder, so a dead GitHub button cannot be published. No address is ever typed into a script or a page.

## Where each part comes from

The page is `site/src/index.html` plus one file per section in `site/src/partials/`. A `{{placeholder}}` is filled from the one place that
already knows the answer, so a list is never copied by hand.

| Placeholder | Source |
| --- | --- |
| `{{tools_table}}` | `META_TOOLS` in `toolforge/server/tools.py` |
| `{{gates_cards}}` | `GATE_INFO` in `toolforge/verify/pipeline.py` and the icons in `site/src/assets/gates/` |
| `{{settings_table}}` | the `Settings` fields, described by the comments in `.env.example` |
| `{{attacks_table}}`, `{{attacks_meta}}` | `ATTACKS` in `toolforge/attacks/catalog.py`, joined with `site/data/results.json` |
| `{{bench_table}}`, `{{bench_meta}}`, `{{context_table}}`, `{{challenger_table}}`, `{{challenger_meta}}` | `site/data/results.json` |
| `{{attacks_plot}}`, `{{bench_plot}}`, `{{challenger_plot}}` | `site/data/results.json`, drawn as [interval plots](#interval-plots); empty while the block is `null` |
| `{{evidence_meta}}` | `site/data/evidence.json`: the model, date, commit and machine of the run the figures come from |
| `{{tour_intro}}` | the badge, story and caveats in `site/data/tour.json` |
| `{{tour_steps}}`, `{{tour_progress}}`, `{{tour_glossary}}`, `{{tour_first_title}}`, `{{tour_first_caption}}`, `{{tour_first_note}}`, `{{tour_first_doc}}` | `site/src/tour_captions.json`, `site/src/glossary.json` and the notes in `site/data/tour.json` |
| `{{tour_quickstart}}` | the same `quickstart` list in `site/site.json` as `{{quickstart}}` |
| `{{limitations}}` | the bullets of `docs/KNOWN_LIMITATIONS.md` |
| `{{quickstart}}`, `{{capabilities_table}}`, `{{features_list}}` | `site/site.json` |
| `{{partial:NAME}}`, `{{svg:NAME}}`, `{{icon:NAME}}` | `site/src/partials/NAME.html`, `site/src/assets/NAME.svg`, `site/src/assets/gates/NAME.svg` |
| `{{repo_url}}`, `{{title}}`, `{{tagline}}`, `{{description}}`, `{{version}}`, `{{generated_on}}`, `{{site_url}}`, `{{social_meta}}` | the resolved address, `site/site.json`, the package version and `results.json` |

An unknown placeholder or partial stops the build. The output is deterministic: two builds are byte-identical.

## Editing the copy

Edit the files in `site/src/partials/`; they are plain HTML. The rules the tests hold you to:

* One sentence at the start of each section that someone could repeat to a friend, in a `<p class="summary">`.
* The tour's words are not in the partial: see [Tour](#tour).
* No inline `<style>`, `style=` attribute, inline `<script>` or event handler: the page's Content-Security-Policy is `default-src 'self'`
  and the browser tests run under it.
* Never write a measured number into HTML. Numbers come from `results.json` through the generated sections, wrapped in `<span class="fig">`.
* A capability or feature in `site/site.json` carries a status chip. `built` and `experimental` need every patch it names to be ticked in
  `PROGRESS.md`; the build checks this. `planned` is for what does not exist.
* Each quick start command in `site/site.json` must appear in the document it names (`README.md` or `docs/clients.md`); a test checks it.

## Evidence: refreshing the numbers

The committed `site/data/results.json` and `site/data/evidence.json` are written by `scripts/publish_evidence.py` from a validated evidence
run (`scripts/run_evidence.py`; see `docs/BENCHMARK.md`, "Evidence runs"). Each of `attacks`, `bench`, `context` and `challenger` is `null` or
equals what the committed rows in `docs/results/<date>/` recompute to, and `tests/test_site_data.py` checks it, so a `results.json` written by
hand or from local runs fails. The page shows the model, the date and the run counts beside the figures, and keeps the hatched "Not
measured yet" wherever a block is `null`.

`scripts/build_site_data.py` is for a local preview. It reads the newest of each of these, and anything missing becomes `null`:

```
toolforge attacks run --json                              # runs/attacks/attacks-<time>.json   (needs Docker)
python -m bench ...                                       # runs/bench/<time>/summary.json      (needs Docker and a model)
python -m bench context --out runs/bench/context          # context figures: no Docker, no model
python -m bench challenger --out runs/challenger/<time>   # G5 against planted defects (needs Docker and a model)
python scripts/build_site_data.py --out /tmp/preview.json # a preview: never commit what this writes over site/data/results.json
```

Until a run is published the committed snapshot holds no attack, benchmark, context or challenger figure. It carries the metadata of the
recorded demo (`demo/recordings/main/`), which the script validates with `demo.recording.validate` first. That recording was made with a real
Docker sandbox through MiniLocker, so G6 ran in it; G5 was skipped because no challenger model was configured, and the [tour](#tour) says so
next to its badge.

## Interval plots

The evidence section draws the measured rates as dot-and-interval plots (P33): a dot at the rate and a bar for its Wilson 95 percent interval,
one row each, on an axis from 0 to 100 percent. They are inline SVG written by `scripts/build_site.py` at build time, so they need no script,
no image file and no request. A position is `x = 260 + value × 280` in the drawing's own units, the same as the
[dashboard's](dashboard.md#the-pictures), and a test compares the two.

* They are drawn from the same data as the tables, which stay on the page, and print no number a table does not also print. Measured numbers
  carry the `fig` mark here too.
* Every row prints `n`. A row without a rate or an interval is hatched and says `Not measured yet`; it is never a dot at zero.
* While a block of `results.json` is `null` its plot is not written at all, so with no published run the section looks as it did before.
* Each plot has a `<title>` and a `<desc>` that give every row's rate, interval and `n` in words. On a narrow screen the plot scrolls inside
  its own box and the page does not.
* The attack plot is one row, the containment rate over attempted attacks. `scripts/build_site_data.py` puts it in the `attacks` block as
  `containment` (`successes`, `trials`, `rate`, `wilson_95`), computed with `bench/stats.py`.

## Tour

The `#tour` section walks one tool through twelve steps: asked for, searched for, forged, checked by G1 to G7, used, reused, and in the last act
caught. It plays the events of one recorded demo run.

| File | What it holds |
| --- | --- |
| `site/data/tour.json` | generated and committed: the badge, the caveats and, per step, the allowed events |
| `scripts/build_tour_data.py` | turns a recording into that file (standard library only) |
| `site/src/tour_captions.json` | per step: `title`, `simple`, `technical`, the glossary `terms` it uses and the `doc` it links to |
| `site/src/glossary.json` | term id to `term`, `plain` and `analogy` |
| `site/src/tour_illustrative.json` | the sample story used only when there is no recording |
| `site/src/partials/tour.html`, `tour.js`, `tour.css`, `assets/tour-stage.svg` | the page itself |

### Re-record and rebuild

On a machine with Docker, so that the recording holds the real G6 decoy run:

```
toolforge images build
python demo/run_demo.py --replay demo/transcripts/ --record demo/recordings/main/
python scripts/build_tour_data.py                 # writes site/data/tour.json from demo/recordings/main
python scripts/build_site_data.py                 # the recording's metadata in results.json
pytest tests/test_demo_recording.py tests/test_tour_data.py tests/test_site_data.py
python scripts/build_site.py --release
```

Commit the recording, `site/data/tour.json` and `site/data/results.json` together: a test fails when `tour.json` is not what the committed
recording builds. A recording kept under another name is built with `python scripts/build_tour_data.py demo/recordings/<name>`; the drift test
reads `demo/recordings/main/`. Large run folders stay under `runs/` and are not committed.

Then read the tour. The captions say what the software does; each step's note, under the caption, says what this recording shows of it.
After a recording made with Docker, update the sentences that describe the old one by hand: the end of
[What the page says about its source](#what-the-page-says-about-its-source), the end of the Evidence section above, and the tour's line in
`docs/KNOWN_LIMITATIONS.md`.

### What may reach the page

A recording is treated as untrusted input. The script copies only the keys listed in `FACTS`, `METRICS` and `PERMISSIONS`: gate ids, statuses
and other words from closed lists, counts, durations, 12-character hash prefixes and tool names with a version. No open text is copied, so
source code, prompts, environment values and a tool's own words have no field to travel in. Event labels come from fixed templates. When the
repository's code can be imported the script also runs `demo.recording.validate` and refuses a recording that fails it; without it, it says on
stderr that only the allowlist was applied.

A tool's name is chosen by whoever wrote the tool. It is shown only when it has the shape of a manifest name (3 to 41 lower-case letters,
digits and underscores, starting with a letter, with an optional version), and the page writes it as text, never as HTML.

### What the page says about its source

* With a recording: "Recorded from a real run on `<date>`, ToolForge `<version>`". A recording made with the stand-in sandbox, or with scripted
  agent replies, adds a sentence saying so beside the badge.
* Without one (`site/data/tour.json` missing, or `--illustrative`): "Illustrated example, not a recording", sample events with no times and no
  figures. Naming a directory that does not exist is an error, so a typing mistake cannot publish the sample.
* A step without events says "No event recorded for this step." Skipped and failed gates are reported as such. Nothing is filled in.

The committed `demo/recordings/main/` was made with a real Docker sandbox (`isolated: true`) and a scripted agent. G6 runs in it, and the
hostile `expense_totals_quiet` is caught touching three planted decoys, so the `trap` and `caught` steps show the catch. G5 is skipped, because
no challenger model was configured, so `second_opinion` says so.

### Editing captions

In a caption `[[term_id]]` or `[[term_id|words shown]]` makes a glossary button and backticks make code. `tests/test_tour_captions.py` holds
both variants to: at most 45 words, Simple sentences of at most 20 words on average, no jargon in Simple text unless it is a marked term, every
reference resolving, and file and tool names that exist.

### Controls

Back, Next and a numbered list of steps; left and right arrow keys, Home and End while focus is inside the tour; a Simple and Technical toggle
(the choice is kept in the browser's local storage, the only thing the site stores for the tour); Play, off by default, 5 seconds a step, which
waits while the pointer or focus is on the text, the events or the step list. Without JavaScript, or when a data file does not load, the twelve
steps are a written list.

## The social preview image

The build renders `docs/assets/cover.svg` to `assets/social.png` with the converter `scripts/render_cover.py` finds. With none installed it
warns, leaves the image out and uses a plain share card; the site is otherwise identical. The workflow installs `librsvg2-bin` for this.

## Deploying

Once, in the repository's **Settings, Pages, Source**, choose **GitHub Actions**. After that a push to `main` that touches the site, the
docs, the code its lists come from or the build scripts builds and deploys it. The site address is `https://<owner>.github.io/<repo>/`; every
link in the page is relative so that the sub-path works. Each action in the workflow is pinned to a full commit SHA with its tag in a comment.

## Tests

```
pytest tests/test_site_build.py tests/test_site_html.py tests/test_site_offline.py tests/test_site_data.py
pytest tests/test_tour_data.py tests/test_tour_captions.py tests/test_tour_static.py
pytest -m browser          # needs: pip install playwright && playwright install chromium
```

The browser tests load the built site over a local server in headless Chromium at several widths: no console errors, no failed or
cross-origin request, no sideways scroll, a working theme toggle, menu, copy button and keyboard path, reduced motion respected, and a page that
reads fully with JavaScript off. They are skipped when Playwright or its Chromium is missing.
