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

## Important: read this before running it against the live site

**odessa3.org's `robots.txt` disallows `/collections/`** -- and that is
exactly the path every real document and search result lives under. This
tool queries and fetches pages under that path anyway, on the basis that
this is intended for **low-volume, manually directed, personal
genealogical research** -- not indexing, mirroring, or redistribution of
the site's content.

To keep that true in practice, the tool:

- enforces a **hard cap on total HTTP requests per run** (`--max-requests`,
  default 100) and a **minimum delay between requests** (`--delay`,
  default 2.5s),
- sends a **descriptive User-Agent** naming the tool and a contact you
  provide (`--contact`, required -- use a real way to reach you, e.g. an
  email address; it is never auto-filled from any account information),
- and **shows an explicit disclosure and confirmation prompt** before any
  network request is made (skippable with `--yes` for non-interactive
  use, but the warning is always logged).

If you're not comfortable with this tradeoff, don't run it against the
live site -- or reach out to the site maintainers first and ask for
permission or a bulk-export/API option.

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,dot,png]"
```

- `dot`/`png` extras are optional (nicer graph exports); the core tool
  only needs `requests`, `beautifulsoup4`, `lxml`, `networkx`.
- `dev` extra is only needed to run the test suite (`pytest`,
  `python-gedcom` for the round-trip GEDCOM validation test).

## Usage

```bash
odessa-tool \
  --given Karl --surname Stumpp \
  --contact "you@example.com" \
  --max-depth 1 --max-requests 50 \
  --village-filter Bessarab \
  --output-dir odessa_results \
  --formats gedcom graphml png
```

Key options:

| Flag | Meaning |
|---|---|
| `--given` / `--surname` | Starting person (required) |
| `--max-depth` | How many relative-hops to follow (default 2) |
| `--max-requests` | Hard request budget for the whole run (default 100) |
| `--delay` | Minimum seconds between requests (default 2.5) |
| `--village-filter` | Keep only hits mentioning this place (repeatable) |
| `--contact` | Your contact info, sent in the User-Agent (required) |
| `--yes` | Skip the interactive robots.txt confirmation prompt |
| `--no-fetch-documents` | Only use short search-result snippets, never fetch full documents |
| `--formats` | Any of `gedcom graphml dot png` |

Output files land in `--output-dir` (default `odessa_results/`), named
after the starting person, plus a timestamped log file.

### Importing into Gramps

Gramps: **Family Trees -> Import...** and select the `.ged` file. Every
extracted relationship carries a `NOTE` with its confidence score, the
regex pattern that matched, the source document URL, and the exact
evidence snippet -- use these to manually verify anything that looks
wrong before trusting it.

## How relative extraction works (and its limits)

There is no structured API -- search results are old-CGI-style HTML with
no fixed layout, so relatives are found with **best-effort regex/heuristic
text matching** in both English and German (the two languages Bessarabian-
German documents on the site are typically written in): phrases like "son
of", "wife of", "married", "Sohn des", "Tochter von", "Ehefrau", "geb."/
"verh." for maiden/married names, and higher-confidence structured
family-group-sheet labels like `FATHER:`/`Vater:`/`CHILDREN:`/`Kinder:`.

This is inherently noisy. Known limitations:

- **Cross-family attribution errors.** Multi-family compilation documents
  (cemetery, village, church records) can misattribute a nearby but
  unrelated family's relatives to the person you searched for, especially
  when a given name repeats across generations in one village.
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
  well-documented family can exhaust `--max-requests` before `--max-depth`
  is reached. The crawl always returns what it has found so far rather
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

## Package layout

```
odessa_tool/
  config.py          CrawlConfig, site constants
  logging_setup.py   console + file logging
  http_client.py     rate limiting, retry/backoff, request budget, robots.txt disclosure
  site.py            search-form discovery, search execution, document fetching
  parsing.py         search-result HTML parsing, village filter, text block splitting
  normalization.py   name normalization + variant-table identity resolution
  extraction.py      regex/heuristic relative extraction (English + German)
  models.py          SearchHit, Person, Relationship, Evidence, FamilyGroup, ...
  graph.py           PersonGraph (networkx-backed) + family-group derivation
  gedcom_export.py   hand-rolled GEDCOM 5.5.1 writer
  graph_export.py    GraphML / DOT / PNG export
  crawl.py           BFS orchestrator tying it all together
  cli.py             command-line entry point
```
