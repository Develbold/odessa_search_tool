# odessa_tool

A genealogy research aid for [odessa3.org](https://odessa3.org), a search
database for German-Russian / Bessarabian ancestry. Starting from one
person's given name and surname, it searches the site, follows relatives
mentioned in the documents it finds, and repeats the search for each new
relative it discovers -- building up a family graph as it goes.

Output:

- A **GEDCOM 5.5.1 file**, importable into [Gramps](https://gramps-project.org/).
- A **graph export** (GraphML, and optionally DOT/PNG) of everything
  found, including low-confidence candidates that didn't make it into the
  GEDCOM file -- useful for spotting extraction noise.
- A **CSV export** (one file for people, one for relationships) -- a flat
  spreadsheet view of everything found, evidence included.

## Important: read this before running it against the live site

**odessa3.org's `robots.txt` disallows `/collections/`** -- and that is
exactly the path every real document and search result lives under. This
tool queries and fetches pages under that path anyway, on the basis that
this is intended for **low-volume, manually directed, personal
genealogical research** -- not indexing, mirroring, or redistribution of
the site's content.

To keep that true in practice, the tool:

- enforces a **request budget per run** (`--max-requests`, default 100)
  and a **minimum delay between requests** (`--delay`, default 2.5s),
- sends a **descriptive User-Agent** naming the tool and a contact you
  provide (`--contact`, required -- use a real way to reach you, e.g. an
  email address; it is never auto-filled from any account information),
- and **shows an explicit disclosure and confirmation prompt** before any
  network request is made (skippable with `--yes` for non-interactive
  use, but the warning is always logged).

**The request budget is not a hard cap, and you should know by how much
it can be missed.** When the budget runs out in the middle of a person,
the crawl finishes that one person rather than leaving them half
searched, and the requests it spends doing so are allowed through past
the budget. Finishing one person costs at most 2 name orders x however
many categories the run searches, plus `max_docs_per_person` document
fetches (default 10): **a run can therefore issue up to
`2 * <categories searched> + --max-docs-per-person` requests more than
`--max-requests`**. By default that is all 16 categories x 2 = 32 search
requests plus 10 fetches = **42 requests**, i.e. 142 with the default
budget of 100. Narrowing the search with `--categories` shrinks it in
proportion: a single category costs 2 x 1 + 10 = **12**. This happens at
most once per run, because the crawl stops as soon as that person is
done.

With the cache on, the overshoot is usually smaller than that: restarting
the person's search replays whatever it had already fetched from disk
instead of re-fetching it. **`--no-cache` removes that mitigation
entirely** -- the restarted search re-issues every search request live,
every time, so the overshoot is the full bound. Measured against a
stubbed transport with a budget of 20, at the default all-16-categories
setting: 42 live requests with the cache on, 62 with `--no-cache`.

If you're not comfortable with this tradeoff, don't run it against the
live site -- or reach out to the site maintainers first and ask for
permission or a bulk-export/API option.

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,dot,png,tui]"
```

- `dot`/`png`/`tui` extras are optional (nicer graph exports, live
  status display); the core tool only needs `requests`,
  `beautifulsoup4`, `lxml`, `networkx`.
- `dev` extra is only needed to run the test suite (`pytest`,
  `python-gedcom` for the round-trip GEDCOM validation test).

## Usage

```bash
odessa-tool \
  --given Karl --surname Stumpp \
  --contact "you@example.com" \
  --max-tree-search-depth 1 --max-requests 50 \
  --village-filter Bessarab \
  --output-dir odessa_results \
  --formats gedcom graphml png
```

Key options:

| Flag | Meaning |
|---|---|
| `--given` / `--surname` | Starting person (required) |
| `--max-tree-search-depth` | How many relationship hops to follow out from the starting person (default 2). This is what bounds *sideways* spread: spouse and sibling links cost no generations at all, so a chain of marriages walks the whole village if nothing stops it |
| `--max-generations` | How many generations *above* the starting person to search (default 5). An ancestor further up is still recorded when a searched relative's document names them, it is just not searched in its own right. Descendants are deliberately not bounded by this -- following a line forward is limited only by `--max-tree-search-depth` |
| `--max-requests` | Request budget for the whole run (default 100) -- not a hard cap: a run can go up to `2 * <categories searched> + --max-docs-per-person` requests over it (42 by default, 12 with a single `--categories`), see above |
| `--delay` | Minimum seconds between requests (default 2.5) |
| `--max-docs-per-person` | How many not-yet-fetched documents to open per person (default 10). A document already fetched for someone else is re-read for free and does not count against this |
| `--categories` | Only search these search categories, named as the site's search page shows them (default: all 16). Matched case-insensitively against any part of the name, so `--categories bessarabian` picks "Bessarabian Collection"; a name matching nothing, or more than one category, is an error listing the valid names. Each category costs 2 requests per person, so this is the single biggest lever on how expensive a run is |
| `--village-filter` | Keep only hits mentioning this place (repeatable) |
| `--contact` | Your contact info, sent in the User-Agent (required) |
| `--yes` | Skip the interactive robots.txt confirmation prompt |
| `--no-fetch-documents` | Only use short search-result snippets, never fetch full documents |
| `--formats` | Any of `gedcom graphml dot png csv` (default: `gedcom graphml csv`) |
| `--tui` | Show a live status block instead of scrolling log lines (see below). Needs the `tui` extra |
| `--cache-dir` | On-disk HTTP response cache directory (default `.odessa_cache`), shared across runs/output dirs |
| `--no-cache` | Disable the cache entirely -- always fetch live, never read or write it. Also makes the `--max-requests` overshoot worse (see above) |
| `--refresh-cache` | Ignore cached responses (always fetch live) but still overwrite the cache with fresh results |

Output files land in `--output-dir` (default `odessa_results/`), named
after the starting person, plus a timestamped log file.

### Watching a run with `--tui`

A crawl spends most of its time waiting out `--delay`, so `--tui`
replaces the scrolling log with a status block that says what it is
doing:

```
Searching   REDACTED REDACTED   ·  depth 3 / 5
Progress    searching  [######--------]  7/16  Bessarabian Collection
Requests    68 / 100  (+142 from cache)
Found       19 people · 7 relatives of REDACTED REDACTED
Queue       7 waiting · 2 at depth 3, 4 at depth 4, 1 at depth 5
Up next     REDACTED REDACTED (3) · REDACTED Weber (3) · REDACTED Roth (4)
            · REDACTED Zimmer (4) · REDACTED Falk (4)
```

Read it as follows.

- **Progress** is the current person only, and it is exact: the
  categories to search are known before the search starts, and the hits
  to read are known once it finishes. There is deliberately **no overall
  percentage** -- the crawl discovers new relatives as it goes, so the
  denominator grows and any "N% complete" would be made up.
- **Found** vs **relatives**: the second number counts people the crawl
  can reach from the starting person by some chain of relationships and
  who sit no more than `--max-generations` above them -- the same bound
  the crawl itself walks under. The gap is same-named people whose
  documents never linked back.

  It is deliberately *not* the size of the starting person's connected
  component. "Connected" accepts a chain of any length, and because every
  marriage welds two family trees together, that number grows to most of
  the corpus: on a real 47,979-person run, 42,718 people -- 89% -- were
  "connected" to the subject, at a median distance of 9 relationship hops.
  `_linked.ged` is still written from that connected component, so it
  stays similarly broad; the status block no longer reports it as though
  it meant kinship.
- **Queue** counts only people who Mueller really be searched. The crawl
  discards already-seen people when it pops them rather than when it
  enqueues them, so the raw queue is longer than the work remaining.
- **Requests** can pass the budget and say so: a run that exhausts
  `--max-requests` finishes the person it is on (see above).
- The bar restarting at `1/16` with `over budget` shown is that same
  finish-the-current-person retry, not a glitch.

Needs `rich` (`pip install -e ".[tui]"`). Without it, `--tui` stops with
an error and an install hint before spending a single request, rather
than quietly running the whole crawl without the display it was started
for. When `rich` is present but stdout is not a terminal (piping a run to
a file), it says so and falls back to ordinary console output -- piping
is a deliberate act, a missing package is not. The timestamped log file
is written in full in every case.

### Importing into Gramps

Gramps: **Family Trees -> Import...** and select the `.ged` file. Every
extracted relationship carries a `NOTE` with its confidence score, the
regex pattern that matched, the source document URL, and the exact
evidence snippet -- use these to manually verify anything that looks
wrong before trusting it.

**Per-fact provenance (SOUR/PAGE/TEXT).** Every `BIRT`, `DEAT`, and `SEX`
fact in the GEDCOM now carries a structured citation: `2 SOUR @Sx@` pointing
to a `0 @Sx@ SOUR` record whose `1 TITL` is the source document URL; the
citation also carries `3 PAGE` (the document URL again, for quick filtering)
and `3 DATA`/`4 TEXT` with the matched source row. When two documents
disagree on a field, the citation names the document whose value won (first
seen, or the more precise date); the existing conflict `NOTE` still flags
the disagreement. A fact the tool could not source exports without a
citation rather than a fabricated one.

In Gramps these arrive as filterable **Source** and **Citation** entries:
set **Page** to the document URL and the **Text** field shows the matched
row. Use the Gramps source/citation filter to pull up every fact from a
particular document.

**SEX caveat.** GEDCOM 5.5.1 defines no subordinate records under `SEX`
(unlike `BIRT`/`DEAT`). The citation is emitted per the requirement, and a
Gramps version that drops it still imports the file correctly -- the
acceptance checklist (below) records what this Gramps installation does.

**Operator acceptance checklist.** After a code change touching provenance
or GEDCOM export, run this procedure and record the outcome in
`docs/open_tasks.md` section 4:

1. Warm the cache: run a depth-1 crawl on a UAT subject (see
   [`docs/test_subjects.md`](docs/test_subjects.md)) with
   `--max-tree-search-depth 1 --categories "Bessarabian Collection"` until
   it completes without missing any cached responses (halt-on-miss protocol).
2. Export: `--formats gedcom` -- record the GEDCOM file size with and
   without provenance for the real-corpus size delta.
3. Import into Gramps: **Family Trees -> Import...**, select the `.ged`.
4. Open any person with a `BIRT` fact. Verify the citation shows the
   document URL as **Page** and the matched source row as **Text**; use
   the source/citation filter to confirm the `0 @Sx@ SOUR` record is
   findable by URL.
5. Record the outcome (pass/fail, Gramps version, file-size delta) in
   `docs/open_tasks.md` section 4 to replace the projected +335.9%.

### The response cache

Every HTTP response is cached to disk under `--cache-dir` (default
`.odessa_cache/`). Cache hits cost neither a slot in `--max-requests` nor
the `--delay` wait, so re-running the same query after a code change or
a budget-limited run replays from disk instead of re-fetching from the
live site.

**Format.** Entries are stored as gzip-compressed JSON at
`<key>.json.gz`, where `<key>` is the SHA-256 of the request identity
(method + URL + params/body). Each entry embeds a request record with the
method, URL, params, data, the searched name and category, and a
fetched-at timestamp. Keys are unchanged from the original formula, so an
older uncompressed cache keeps working without any re-fetch: the read
path accepts both plain `<key>.json` and compressed `<key>.json.gz`
entries transparently.

**Cache commands.** Four offline subcommands operate on the cache without
touching the network:

```bash
# Compress all plain entries in place (atomic, crash-safe, idempotent).
odessa-tool cache migrate

# List entries, filtered by searched name and/or category.
# Name matching is order-insensitive: "Karl Stumpp" matches "Stumpp Karl".
# Category matching is case-insensitive substring.
odessa-tool cache list --name "Karl Stumpp" --category bessarabian --limit 0

# Preview what would be deleted, then delete.
odessa-tool cache invalidate --category "History Books" --dry-run
odessa-tool cache invalidate --category "History Books"

# Bootstrap request records for entries written before the record format.
# The names file holds one "Given Surname" per line -- it contains your
# real search names and must never be committed to git.
odessa-tool cache reconstruct --names-file my_names.txt
```

**Caveats.** Entries written before the request-record format carry no
searched name or category, so they appear in an unfiltered `cache list`
(by URL only) but match no `--name` or `--category` filter. Run
`cache reconstruct` with a names file to bootstrap records for them;
reconstruction discovers the site's search form from the cached search
page, so it works only when the search page is already in the cache and
never fetches anything. The names file is personal data -- the same rule
as `scripts/compare_extraction.py`'s `--subjects` file -- and must never
be committed to git. `cache list` reads every entry file once, so an
unfiltered full-cache listing takes seconds to a minute offline. The
http-to-https redirect the site issues stays unnormalized deliberately --
normalizing the scheme would change cache keys and invalidate all
document entries, costing avoidable re-fetch time and load on
odessa3.org.

## How it works

### The search

The crawl is a breadth-first walk starting from `--given`/`--surname`, at
depth 0. For each person popped off the queue:

1. **Search every category twice.** ODESSA's search matches the query as a
   literal, word-order-sensitive phrase, not a word-order-independent
   match. Structured vital-record tables (birth/marriage/cemetery/family-
   group listings -- most of the site) store names surname-first
   ("REDACTED, REDACTED"), while prose (bibliography, narrative history)
   tends to use given-name-first order. Both `"<given> <surname>"` and
   `"<surname> <given>"` are searched, in every one of the site's 16 data
   categories, and the (deduplicated) results merged. That is 32 requests
   per person, and the categories are far from equally productive: a
   measurement over 389 cached documents found 99.8% of all extractable
   facts came from documents surfaced by the "Bessarabian Collection"
   category alone, so `--categories "Bessarabian Collection"` cuts a
   person's search from 32 requests to 2 at almost no cost in facts. The
   category list is read from the search page's own form, not hardcoded,
   and `--categories` names are matched against what that form offers.
2. **Fetch the full document** behind each hit (unless `--no-fetch-documents`
   is set), up to `--max-docs-per-person` newly-fetched documents per
   person -- the short search snippet alone is often truncated
   mid-relative. A document fetched earlier in the run is kept in memory
   and re-read for each later person who turns it up, costing no request
   and no budget slot: relative extraction is *subject-relative* (below),
   so one multi-family document yields entirely different families
   depending on who is being searched, and mining it for only the first
   person who found it would silently drop the rest.
3. **Every HTTP response is cached to disk** (`--cache-dir`, keyed on
   method + URL + params/body). A cache hit costs neither a slot in
   `--max-requests` nor the `--delay` wait, so re-running the same query
   (after a local code change, or resuming a run that hit its budget)
   replays from disk instead of re-fetching from the live site.
4. Each fetched document is run through **relative extraction** (below),
   which returns candidate relatives, birth/death/sex facts, marriage
   facts, and parent-child facts to fold into the graph.
5. Every newly-discovered relative is added to the queue at `depth + 1`,
   until `--max-tree-search-depth` or `--max-requests` is reached. An
   ancestor more than `--max-generations` above the starting person is
   recorded but never queued.

The two bounds do different jobs and you need both. A person's
*generation* is their signed distance from the starting person along
parent-child links -- +1 per step towards a parent, -1 towards a child,
and **0 across a spouse or sibling link**, which move sideways within one
generation. So a generation cap alone bounds nothing: husband -> his
sister -> her husband -> her husband's sister runs arbitrarily far
without ever leaving generation 0. `--max-tree-search-depth` is what
contains that; `--max-generations` stops a single lineage being climbed
forever.

### How relationships get established

There is no structured API -- search results are old-CGI-style HTML with
no fixed layout. Two complementary extraction mechanisms run over every
document's text:

- **Regex/heuristic phrase matching**, in both English and German (the two
  languages Bessarabian-German documents on the site are typically written
  in): phrases like "son of", "wife of", "married", "Sohn des", "Tochter
  von", "Ehefrau", "geb."/"verh." for maiden/married names. These matches
  are **subject-centric** -- they link the crawl's current subject to one
  named relative found nearby in the text.
- **Family-group-sheet parsing**, for ODESSA's structured "Koblenz
  extraction" tables (`husband:`/`wife:`/`children:`/`father:`/`mother:`
  row labels, one person per row). Once a sheet is confirmed to be about
  the crawl subject (they match the husband, wife, or one of the
  children), every parent-child pair in that sheet is extracted directly
  -- both parents to every child, and both spouses' own parents -- **not
  just the ones touching the subject**. This is what lets a single visit
  to one document link an entire family, rather than requiring the crawl
  to separately re-discover and revisit every family member.

  **Remarriage sheets and the husband-only rule.** When a sheet lists
  more than one wife (`wife 1:` / `wife 2:`), the sheet does not say
  which marriage a child belongs to. Rather than invent a mother-child
  edge that a reviewer cannot verify from the export, the tool attaches
  children to the husband (the unambiguous side) only, and leaves the
  mother edge absent. If a sheet lists more than one husband, the same
  rule applies in reverse: children attach to the wife only. If both
  sides are numbered, no parent edge is emitted at all. In every case
  the child still appears as a named person in the export -- a missing
  parent link is an honest signal that the source did not resolve it,
  not a lost person. The missing link can be supplied by a human
  reviewer in Gramps.

Every candidate relative becomes a graph node via **identity matching**:
name normalization (case/diacritics/punctuation-insensitive) plus an
explicit, user-maintained spelling-variant table
(`odessa_tool/data/name_variants.json`) -- deliberately no fuzzy/edit-
distance matching, since silently merging two different people is worse
for a genealogy tool than leaving duplicate nodes for a human to merge by
hand in Gramps.

### Sanity checks

Real source documents contain typos, misaligned table columns, and (most
commonly) two different real people who happen to share a name -- often
across generations, e.g. a grandson named after his grandfather. Before
any new relationship edge is added to the graph, it's checked against two
independent families of sanity check. **A failing check never drops the
candidate**: the person still gets a `Person`/GEDCOM entry (so a human can
review them), but the relationship is not linked, a note is attached
explaining why, and the crawl does not walk any further from that
candidate. Checks only fire when there's actual conflicting data --
missing dates or missing structure never trigger a rejection.

**Chronological plausibility** (`odessa_tool/sanity.py`), checked wherever
enough birth/death/marriage data is known:

| Check | Rule |
|---|---|
| Parent/child age gap | Child must be born ≥ 12 years after the parent, and no more than 52 years after a parent recorded as female / 75 years after a parent recorded as male. A parent whose sex was never recorded gets the looser 75-year bound |
| Posthumous birth | A child born more than 1 year after a parent's death is rejected |
| Lifespan | Death year ≥ birth year, and lifespan ≤ 110 years |
| Marriage age | Both spouses must be ≥ 12 years old at the marriage year, and the marriage must fall before either spouse's death |
| Sibling birth spacing | Two siblings born ≥ 9 months apart, unless the full day+month+year is identical (twins) -- only enforced when full dates are known for both |

**Graph-structural integrity** (`PersonGraph.check_structural_integrity`,
`odessa_tool/graph.py`), independent of any date data:

| Check | Rule |
|---|---|
| Ancestry cycles | A new parent-child edge is rejected if the proposed child is already recorded as an ancestor of the proposed parent -- nobody can be their own ancestor |
| Conflicting relation types | `parent-child`, `spouse`, and `sibling` are mutually exclusive between any two people; whichever type was established first wins |
| Too many parents | A 3rd *distinct* parent recorded for one child is rejected -- real biological parents come in pairs, and even a step-parent from a remarriage gets their own family-group sheet in ODESSA's format rather than a 3rd slot on this one |

Both families of check exist because of the same underlying cause: the
project's identity matching is deliberately name-only (see above), so two
distinct real people sharing a name/generation are the single biggest
source of bad data -- these checks catch the two ways that shows up
(implausible dates, and impossible graph shapes) without trying to solve
the harder identity-resolution problem itself.

### Script flow

```mermaid
flowchart TD
    Start(["CLI: --given / --surname / ..."]) --> Init["Build CrawlConfig,<br/>seed queue with root person"]
    Init --> Loop{"Queue empty,<br/>or budget exhausted?"}
    Loop -- yes --> Export["Write GEDCOM / GraphML / CSV"]
    Loop -- no --> Pop["Pop next (given, surname, depth)"]
    Pop --> Visited{"Already visited?"}
    Visited -- yes --> Loop
    Visited -- no --> Search["Search each selected category<br/>(all 16 unless --categories),<br/>both name orders<br/>(cache checked first)"]
    Search --> Hits{"Any hits?"}
    Hits -- no --> Loop
    Hits -- yes --> Fetch["Fetch full document<br/>(or use search snippet)"]
    Fetch --> Extract["extract_relatives():<br/>regex patterns +<br/>family-group-sheet parser"]
    Extract --> Facts["Merge birth/death/sex facts;<br/>check_lifespan()"]
    Facts --> ForEach["For each candidate relative /<br/>parent-child fact / marriage fact"]
    ForEach --> DateCheck{"Chronological<br/>sanity check"}
    DateCheck -- fail --> Reject["Keep person as a node;<br/>attach note;<br/>DON'T link; DON'T walk further"]
    DateCheck -- pass --> StructCheck{"Structural check:<br/>cycle / type conflict /<br/>3rd parent"}
    StructCheck -- fail --> Reject
    StructCheck -- pass --> Link["Add relationship edge;<br/>enqueue relative at depth+1"]
    Reject --> Loop
    Link --> Loop
```

This is inherently noisy. Known limitations:

- **Cross-family attribution errors.** Multi-family compilation documents
  (cemetery, village, church records) can misattribute a nearby but
  unrelated family's relatives to the person you searched for, especially
  when a given name repeats across generations in one village. The sanity
  checks above catch this whenever it produces an implausible date or an
  impossible graph shape, but a misattribution that happens to look
  chronologically and structurally fine Mueller still get through.
- **Confidence gating.** A relationship only becomes a structural
  `HUSB`/`WIFE`/`CHIL` link in the GEDCOM file if its confidence is at or
  above `min_confidence_for_structural_fam` (default 0.5, in
  `odessa_tool/config.py`). Everything else -- including all sibling
  relationships, which GEDCOM has no standalone tag for -- is recorded
  only as a `NOTE` for manual review. The GraphML/DOT/PNG export always
  includes *everything*, gated or not, so you can see what got filtered.
- **Name splitting and sex.** Splitting a matched name into given/surname
  assumes Western given-then-surname order and Mueller be wrong for
  patronymics or multi-word surnames. `SEX` is only ever written from an
  explicit, high-confidence structured label -- never guessed from a name.
- **Name matching.** Spelling-variant merging (`odessa_tool/data/name_variants.json`)
  is exact-match-after-normalization plus an explicit variant table you
  can extend -- there's no fuzzy matching, so two spellings not listed
  together Mueller show up as separate (duplicate) people for you to merge
  by hand in Gramps.
- **Partial results by design.** The request budget means a
  well-documented family can exhaust `--max-requests` before
  `--max-tree-search-depth` is reached. The crawl always returns what it has found so far rather
  than failing outright.

Treat the output as a **research aid that needs manual review**, not a
ground-truth family tree.

## Test cases

Tests never use real personal data. Fixtures (`tests/fixtures/`) are
synthetic documents written for this project. The one test that talks to
the real site (`tests/test_live_integration.py`) is skipped by default and
uses **Karl Stumpp (1896-1982)**, the well-known historian/chronicler of
the Bessarabian Germans -- a long-deceased public figure -- as its test
subject; it never runs in CI.

For manual/live verification runs beyond that one automated test, see
[`docs/test_subjects.md`](docs/test_subjects.md) -- a curated list of
deceased, historically notable Bessarabian Germans (sourced from
Wikipedia) to try with the CLI yourself. Living people are deliberately
excluded, and this list is not wired into the automated test suite.

## Development

```bash
pip install -e ".[dev,dot,png]"
pytest                       # offline unit tests only
ODESSA_LIVE_TESTS=1 ODESSA_LIVE_TEST_CONTACT="you@example.com" pytest tests/test_live_integration.py
```

To measure the file-size cost of per-fact provenance across a synthetic
corpus (no network, no personal data):

```bash
python scripts/measure_evidence_cost.py          # default 46,000 people
python scripts/measure_evidence_cost.py --people 2000   # quick smoke-check
```

This prints baseline vs matched-row vs block GEDCOM sizes and percentages.
The measured numbers for the ~46k corpus live in `docs/open_tasks.md`
section 4; once a real warm-cache run is available, update that section
with the actual export delta.

## Package layout

```
odessa_tool/
  config.py          CrawlConfig, site constants
  invariants.py      the five architectural invariants (INV-01..INV-05) and
                      the soft-budget arithmetic, named and quoted by
                      tests/test_invariants.py -- no runtime call site
  logging_setup.py   console + file logging
  http_client.py     rate limiting, retry/backoff, request budget, robots.txt disclosure
  cache_store.py     cache entry format: read/write/iterate/migrate (IO-only, no HTTP imports)
  cache_cli.py       offline cache subcommands: list, invalidate, migrate, reconstruct
  site.py            search-form discovery, search execution, document fetching
  parsing.py         search-result HTML parsing, village filter, text block splitting
  normalization.py   name normalization + variant-table identity resolution
  extraction.py      regex/heuristic + family-group-sheet relative extraction (English + German)
  sanity.py          chronological plausibility checks (age gaps, lifespan, marriage age, sibling spacing)
  models.py          SearchHit, Person, Relationship, Evidence, FamilyGroup, ...
  graph.py           PersonGraph (networkx-backed): identity merge, structural-integrity checks, family-group derivation
  gedcom_export.py   hand-rolled GEDCOM 5.5.1 writer
  graph_export.py    GraphML / DOT / PNG export
  csv_export.py      flat people/relationships CSV export
  crawl.py           BFS orchestrator tying it all together
  tui.py             live status display for a running crawl (--tui)
  cli.py             command-line entry point
```
