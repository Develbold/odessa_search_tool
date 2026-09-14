# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

`README.md` is the user-facing manual and is unusually complete — crawl
semantics, the robots.txt decision, every CLI flag, the sanity-check
tables, and the known limitations are all documented there. Read it
before changing behaviour; this file covers what it doesn't.

## Rules

+ NEVER commit personal or private data to git. Personal data from user input is for testing ONLY 
+ NEVER push without user consent

## Commands

```bash
source .venv/bin/activate            # the venv already exists
pip install -e ".[dev,dot,png,tui]"

pytest                               # whole suite, offline, ~1s
pytest tests/test_crawl_budget.py -k finishes_current_persons_search
```

The one networked test is skipped unless both env vars are set, and must
never run in CI:

```bash
ODESSA_LIVE_TESTS=1 ODESSA_LIVE_TEST_CONTACT="you@example.com" \
  pytest tests/test_live_integration.py
```

A cheap dev run against the live site (one category is ~2 requests per
person instead of 32, and the on-disk cache replays earlier runs for
free):

```bash
odessa-tool --given Karl --surname Stumpp --contact "you@example.com" \
  --categories "Bessarabian Collection" --max-tree-search-depth 1 \
  --max-requests 20 --yes
```

There is no linter or formatter configured. `odessa_results/` and
`.odessa_cache/` are gitignored; the cache is shared across runs and is
what makes a re-run after a code change cost no requests.

## Architecture

`cli.py` builds a `CrawlConfig` (every tunable lives there, including
`min_confidence_for_structural_fam`), then `crawl.run_crawl` does a BFS
and returns a `PersonGraph` that the four exporters serialize. The data
flow is one-directional: `site` → `parsing` → `extraction`/`registers` →
`graph` (+ `sanity`) → `gedcom_export`/`graph_export`/`csv_export`.

Four invariants hold the design together; breaking one silently corrupts
output rather than failing a test:

- **Extraction is subject-relative.** `extraction._family_sheet_candidates`
  only emits from sheets where the *current* subject is the husband, wife,
  a child or a grandparent, so one multi-family Koblenz document yields
  different families per subject. `crawl.py` therefore keeps every fetched
  document's text in `document_texts` and re-reads it for each later
  subject who turns it up (free — no request, no delay, no budget slot).
  Consuming a document once, for whoever found it first, drops the rest.
- **Identity matching is name-only and never fuzzy.** `normalization.py`
  normalizes case/diacritics/punctuation and applies the curated
  `odessa_tool/data/name_variants.json` groups (surnames, given names,
  places). No edit distance, ever — merging two real people is worse than
  leaving duplicates for a human to merge in Gramps. Same-named people are
  split apart by birth data via `PersonGraph.resolve_identity_suffix`,
  not by guessing.
- **A failed sanity check never drops a person.** `sanity.py`
  (chronological) and `PersonGraph.check_structural_integrity` (cycles,
  conflicting relation types, a 3rd parent) reject the *edge*: the person
  still gets a node, a note explaining why, and no further walking from
  them. Checks only fire on genuinely conflicting data — missing dates
  must never trigger a rejection.
- **The request budget is deliberately soft.** `PoliteSession.allow_over_budget`
  is set by `crawl.py` so the person being searched finishes instead of
  being left half-searched, costing up to
  `2 * <categories searched> + max_docs_per_person` extra requests. This is
  a decision, not a bug (see `docs/open_tasks.md` §4); don't "fix" it
  without agreeing on moving the policy into `site.py`.

Two bounds, both required: `max_tree_search_depth` counts relationship
hops (containing sideways spread — spouse/sibling links cost zero
generations), `max_generations` counts signed parent-child distance from
the root and bounds only how far *up* the crawl climbs.

`tui.py`'s `CrawlState` holds live references to the crawl's own working
set (session, graph, queue, visited); passing it in changes nothing about
the crawl, so keep it a pure observer.

## Docs that carry state

- `docs/open_tasks.md` — the backlog: findings deliberately left open,
  each with enough measured context to pick up cold. Closed findings live
  in `git log`, not here. Add to it rather than fixing an unrelated
  problem mid-task.
- `open_problem.md` (untracked, repo root) — Hans's scratchpad of the
  bug currently being chased, usually real document text.
- `docs/vital_record_formats.md` — survey of the register formats, only
  one of which (REG-FM, `registers.py`) is parsed.
- `docs/place_groups_review.txt` — the reviewed source for the
  `place_groups` in `name_variants.json`;
  `tests/test_normalization.py::test_place_groups_match_the_reviewed_list`
  fails if the two drift apart.
- `docs/test_subjects.md` — deceased, historically notable people to use
  for manual live runs.

## Testing conventions

Tests never use real personal data — `tests/fixtures/` documents are
synthetic, and the live test uses Karl Stumpp (1896–1982), a long-dead
public figure. Crawl-level tests stay offline by monkeypatching
`crawl.discover_form`, `crawl.search_all_categories` and
`crawl.fetch_document` (see `tests/test_crawl_budget.py`), which exercises
the real orchestrator against stub transport rather than mocking the logic
under test.
