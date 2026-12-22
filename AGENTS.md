# AGENTS.md

Guidance for AI coding agents working in this repository. This is the
single canonical, tool-agnostic instruction file, consumed by Claude Code,
local Ollama models, and any other coding agent. It replaces `CLAUDE.md`.

`README.md` is the user-facing manual and is unusually complete — crawl
semantics, the robots.txt decision, every CLI flag, the sanity-check
tables, and the known limitations are all documented there. Read it
before changing behaviour; this file covers what it doesn't.

## Rules

+ NEVER commit personal or private data to git. Personal data from user input is for testing ONLY
+ NEVER push without user consent
+ INV-05 has a tracked pre-commit gate at `.githooks/pre-commit`. Enable it
  once per clone with `git config core.hooksPath .githooks` (per-clone
  config, not a tracked file). It runs
  `scripts/scan_personal_data.py --tree` and refuses the commit on a hit;
  it skips loudly when `personal_data_watchlist.txt` (repository root,
  explicitly gitignored) is absent, because a fresh clone carries no
  operator watchlist and must not be blocked. The hook also fails closed if
  the watchlist itself is staged, even when force-added. Do not bypass it by
  weakening the guard -- replace the rows.
+ INV-05 also has a generated exact given+family gate. `personal_relatives.txt`
  (repository root, explicitly gitignored) is produced by
  `scripts/generate_relative_names.py` from the operator review export; it
  contains every person's given+family name plus every distinct family name.
  `.githooks/pre-commit` runs
  `--full-names --full-names-only --suppress-committed-lexicon` over the tree
  and blocks on a match; the multi-token filter and lexicon suppression are
  deliberate (a corpus-wide bare-surname match is measured at 1,818 tree hits).
  A fresh clone has no list and the gate skips loudly.
+ When working in a git worktree, symlink the primary checkout's INV-05
  watchlists (`personal_data_watchlist.txt`, `personal_relatives.txt`) into
  the worktree root — never copy, never skip — or the personal-data
  pre-commit/commit-msg gates run in skip-loudly mode. Do NOT symlink the
  data directories (`.odessa_cache/`, `odessa_results/`): `git check-ignore`
  refuses paths under a symlinked directory (exit 128, "beyond a symbolic
  link"), so the INV-05 scanner would treat their contents as unignored
  files and the guards would go red.

## Commit & PR conventions

+ Every commit message ends with two git trailers as its final body lines:
  `Coding-agent: <agent>` and `Model: <bare model id>`. `<agent>` is set
  dynamically to the tool that actually generated the change — `gsd-pi`,
  `gsd-path`, or `opencode` — and `Model` to the bare id of the model that
  generated it. Append them after any existing trailers (e.g. `GSD-Task`);
  never reword or remove existing text.
+ Every PR body ends with the same two lines as its footer.
+ Never add the agent or the model as the author or a co-author of a commit
  or PR: authorship belongs to the human; the agent/model provenance lives
  only in the two trailers.

## Commands

```bash
source .venv/bin/activate            # the venv already exists
pip install -e ".[dev,dot,tui]"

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
`min_confidence_for_structural_fam`), then `crawl.run_crawl` drives a
`SearchQueue` (`odessa_tool/search_order.py`) whose default strategy is
ancestors-first — a two-phase crawl: climb the direct ancestor line
oldest-first up to `max_generations`, then sweep back down searching the
descendants of those oldest ancestors within the remaining request budget —
and returns a `PersonGraph` that the four exporters serialize.
`--strategy direct-first` serves the direct line before collaterals
(ancestors → descendants → siblings/spouses/cousins) and `--strategy bfs`
restores the old FIFO; both are rollbacks that search the same people as
each other, while ancestors-first searches more (an eligibility expansion).
The data flow is one-directional: `site` → `parsing`
→ `extraction`/`registers` → `graph` (+ `sanity`; lineage classification
reads `PersonGraph.lineage()` from `search_order.py`) →
`gedcom_export`/`graph_export`/`csv_export`.

`crawl.py` and `graph.py` are split by concern; `crawl.py` still holds the
orchestrator (`run_crawl`, `process_search_hit`) and `graph.py` still holds
the one `PersonGraph` class. Behind them:

- `crawl_identity`, `crawl_register_rows`, `crawl_cell_resolution`,
  `crawl_edge_withholding`, `crawl_gating` — free functions the crawl calls.
  `crawl.py` re-imports them, so `crawl.<name>` still resolves, but a
  `monkeypatch` on `crawl.<name>` only reaches calls made from `crawl.py`:
  patch the module that calls the name.
- `graph_identity_keys`, `graph_vital_agreement`, `graph_records` —
  module-level helpers, constants and records. `graph_records.logger` is
  pinned to the name `odessa_tool.graph`; the log consumers filter on it.
- `PersonGraph` composes eight mixins: `graph_identity` (suffix
  resolution), `graph_identity_merge` (post-crawl merge),
  `graph_integrity` (structural checks, edge withholding),
  `graph_reconciliation`, `graph_register_cells`, `graph_spouse_clusters`,
  `graph_chronology`, `graph_families`. One class and one instance: they
  share `self`, and any new mutation path still bumps the version counters.

A new module on the identity path must be added to `_IDENTITY_PATH_MODULES`
in `tests/test_invariants.py`, or the INV-02 guard does not see it. Audits
of the graph's source read `person_graph_source()`, not a single file.

Five invariants hold the design together; breaking one silently corrupts
output rather than failing a test. `odessa_tool/invariants.py` is their
one canonical home — each statement, its consequence, and (for INV-04)
the arithmetic that quantifies it — and `tests/test_invariants.py` is
where the guard for each one lives:

- **INV-01, subject-relative extraction** (`extraction.py`, `crawl.py`).
  `extraction._family_sheet_candidates` only emits from sheets where the
  *current* subject is the husband, wife, a child or a grandparent, so
  one multi-family Koblenz document yields different families per
  subject. `crawl.py` keeps every fetched document's text in
  `document_texts` and re-reads it for each later subject who turns it up
  (free — no request, no delay, no budget slot).
- **INV-02, name-only identity matching** (`normalization.py`, `graph.py`,
  `graph_identity.py`, `graph_identity_keys.py`, `graph_identity_merge.py`,
  `crawl_identity.py`; `_IDENTITY_PATH_MODULES` in `tests/test_invariants.py`
  is the full list the guard enforces). No edit distance, ever — merging two real people is worse
  than leaving duplicates for a human to merge in Gramps. Same-named
  people are split apart by birth data via
  `PersonGraph.resolve_identity_suffix`, not by guessing. The one merge
  that is not name-keyed is the post-crawl cross-document family-row pass,
  `PersonGraph._merge_cross_document_same_rows`: two identities whose
  parent-child documents are disjoint merge only when they share a
  recorded parent pair, an identical full birth date and at least two
  co-children, and no document records both — and it never compares names
  by similarity, distance or phonetic key.
- **INV-03, a failed check rejects the edge, never the person**
  (`sanity.py`, `graph_integrity.py`, `crawl_edge_withholding.py`).
  Chronological (`sanity.py`) and structural
  (`PersonGraph.check_structural_integrity`) checks both leave the person
  with a node and an explanatory note, and simply don't link or walk
  further from the rejected relationship.
- **INV-04, the request budget is deliberately soft** (`http_client.py`,
  `crawl.py`). `PoliteSession.allow_over_budget` is set by `crawl.py` so
  the person being searched finishes instead of being left
  half-searched. This is a decision, not a bug (see `docs/open_tasks.md`
  §4); don't "fix" it without agreeing on moving the policy into
  `site.py`.
- **INV-05, no real personal data in tracked files** (`scripts/scan_personal_data.py`,
  `tests/test_invariants.py`). Tracked files and git history carry no real
  personal data: real families appear only as synthetic fixtures of the same
  shape, enforced by the watchlist-driven scan (the uncommitted, gitignored
  repo-root `personal_data_watchlist.txt`) plus the generated exact-name gate
  (`personal_relatives.txt`) and the fixture-shape audit in
  `scripts/scan_personal_data.py`. A real row that re-enters tracked files
  re-exposes the family the history rewrite removed.

Two bounds, both required: `max_tree_search_depth` counts relationship
hops (containing sideways spread — spouse/sibling links cost zero
generations), `max_generations` counts signed parent-child distance from
the root and bounds only how far *up* the crawl climbs.

Search ordering (`search_order.py`): the default `ancestors-first` strategy
runs two phases (climb the ancestor line oldest-first, then sweep the
descendants of the oldest ancestors budget-only); the `direct-first`
rollback drains tiers ancestors → descendants → collateral most-direct-first
with arrival order preserved within a tier. Tier is never stored —
`SearchQueue.popleft()` re-classifies every pending entry at pop time, and
that re-classification IS the re-promotion mechanism (no separate
reprioritization call exists, and none should be added). Since D085 (M011/S04)
`lineage()` classifies against per-version
reachability sets recomputed lazily on graph mutation, so any new
`PersonGraph` mutation path must bump the matching version counters
(`identity_version`, `topology_version`) or both memos — `SearchQueue`'s
resolve memo included — silently serve stale answers. A
`resolve=None`/unclassifiable entry lands in the `unconnected`
tier, served last and never dropped — this preserves INV-03's shape (a
failed check rejects the tier, never the entry). `bfs` is a single-tier
deque inside the same `SearchQueue` class so all three strategies share one
enqueue gate and eligibility cannot drift.

Ordering/eligibility boundary (maintenance rule): `--strategy` changes who
is searched first and — for `ancestors-first` — who is eligible: it is an
eligibility *expansion* (the phase-2 downward sweep reaches people a
direct-line-first order never does). `direct-first` and `bfs` remain
ordering-only: identical eligibility, no cache keys or on-disk state
involved, and `--strategy bfs` is the field rollback switch.
`max_tree_search_depth`, `max_generations`, and INV-04's soft budget are
untouched by any strategy. `search_order.py` deliberately does not
`import crawl`.

The blood-eligibility gate is an eligibility *restriction*, the mirror image
of the documented ancestors-first expansion: `--strategy` changes who is
searched first (and, for ancestors-first, who is eligible at all), while the
gate removes candidates from every strategy alike. It is the third bound
beside `max_tree_search_depth` (relationship hops) and `max_generations`
(signed parent-child distance): those two say how far the walk goes, the gate
says who may be searched at all. It ships default-on, and
`--no-blood-eligibility-gate` is the field rollback that restores the pre-gate
traversal exactly (an ungated run differs from pre-gate code only by the
counts-only `_scope_summary.json`). The ring is the kinship machinery's own
classification -- the subject, every degree-bearing blood relative, the blood
relatives' recorded spouses and those spouses' recorded parents -- so no
similarity matching is involved (INV-02). An out-of-scope person a fetched row
names keeps a node, that row's facts and one source note, and never a search
slot (INV-03). The certificate attests the gate state, so a gate-off
certificate cannot satisfy the gated contract. No strategy branch may bypass
the gate, and `search_order.py` still imports no crawl: the predicate is
injected.

`tui.py`'s `CrawlState` holds live references to the crawl's own working
set (session, graph, queue, visited); passing it in changes nothing about
the crawl, so keep it a pure observer.

## Docs that carry state

- `docs/open_tasks.md` — the backlog: findings deliberately left open,
  each with enough measured context to pick up cold. Closed findings live
  in `git log`, not here. Add to it rather than fixing an unrelated
  problem mid-task.
- `open_problem.md` (untracked, repo root) — the operator's scratchpad of the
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

Search-order regression battery: `tests/test_search_order.py`
(`SearchQueue` unit tests), `tests/test_crawl_direct_first.py` (acceptance
tests over the real orchestrator with stubbed transport — verifies
direct-first reaches the direct line under budgets where bfs spends
everything laterally), `tests/test_search_walk_golden.py` (byte-identical
golden pop sequences, including the ancestors-first golden),
`tests/test_graph_lineage.py` (lineage
classification).
