# Changelog

Notable user-facing changes, newest first. The v0.2.0 and v0.3.0 release
records are in `docs/open_tasks.md` §90–§91; §92 onward holds the later
milestone detail.

## Unreleased

### Added

- **GEDCOM place enrichment (default-on).** Every `PLAC` value the curated
  `place_enrichment.json` dataset resolves now carries its enrichment as
  GEDCOM 5.5.1 place structure: the historic name stays the `PLAC` value,
  coordinates land under `MAP`/`LATI`/`LONG` as cardinal-prefixed decimals,
  and the current name is a `NOTE` with a `current name:` prefix (no standard
  GEDCOM tag exists for a current/alternate place name). `--no-place-enrichment`
  restores the bare-name writer byte-for-byte.

### Fixed

- **Dated war-death remark no longer becomes a place.** `d. 1917 in WWI` (and
  the `died <date> in <war>` form) was read as a dated death whose place is
  the war name, exporting `2 PLAC WWI`. It is now read as a dated death plus
  a war-death context (`2 DATE 1917` + `2 CAUS World War I` + the verbatim
  `NOTE`), never a fabricated place.

- **`verdict-ground-truth` report no longer crashes on a shifted fact id.**
  A migrated incorrect/lost verdict whose `fact_id` shifted off the original
  export (resolved by `stable_key` against the replayed export) now degrades
  the name-bearing report label to the id-only identity instead of raising
  `KeyError` while formatting the report.

## 0.7.1 — 2026-12-14

### Added

- **Curated place-enrichment dataset.** `odessa_tool/data/place_enrichment.json`
  ships beside `name_variants.json`: one row per canonical `place_groups`
  spelling group — 359 rows in total, 149 of them enriched with the place's
  current name, coordinates (latitude/longitude), a Wikipedia reference where
  one exists, and `place_type`; the other 210 rows are canonical-only with
  their unconfirmed fields omitted. Every row carries its own provenance.

- **Per-category `orders` name-list (FR-04).** The structured per-category
  search-outcome record in `<base>_search_outcomes.json` now carries the
  `orders` name-list alongside the counts, completing the previously
  counts-only record; a category with zero search attempts yields an empty
  list, never `null`.

### Verification

- `tests/test_place_enrichment.py` pins the dataset contract (one row per
  canonical group, omit-empty encoding, provenance) and
  `tests/test_search_outcomes.py` pins the `orders` name-list, including the
  empty-list case.

## 0.7.0 — 2026-12-13

### Added

- **Lossless replay miss recording.** `scripts/reexport_cache_only.py` can
  now record every cache miss exactly as `_serve` received it
  (`--record-misses PATH`; default off, appended to a gitignored JSONL).
  The payload is stored verbatim (`method`, `url`, `params`, `data`) so a
  warmer re-derives the identical cache key. Recording never writes the
  response cache and keeps the miss an `--on-miss abort` run stopped on;
  the JSON report gains a name-free `misses_recorded` count.
- **Cache warmer.** `scripts/warm_cache_misses.py` heals a recorded misses
  file through the real `PoliteSession`, inheriting cache-key derivation,
  the write path and politeness (delay, user agent, retries, cap) instead
  of reimplementing them. Rounds are idempotent and resumable, `--max-warm`
  caps only new fetches (`--max-warm 0` is a free scan), HTTP >= 400 is
  reported as `http_error` and never cached, and the round report is
  counts-only and name-free.
- **Record -> warm -> replay verification protocol.** README documents the
  whole loop, the `odessa_results/M092_certificate` convention and the
  `--report-json` certificate. A committed skipif-guarded contract test
  (`tests/test_m092_zero_miss_certificate.py`) asserts a green `--on-miss
  abort` replay once the operator-generated certificate exists, and
  loud-skips (never passes) while it is absent.
- **Persistent extraction cache (M090).** The subject-independent
  per-document extraction parses -- family-group sheets, scan blocks,
  record-context maps -- now persist across runs under
  `<cache_dir>/extraction_cache/`, keyed on `(document_url, cache version,
  sha256(document_text))`; warm runs reuse them byte-identically and
  `--no-cache` runs are unchanged. Registry-core and satellite-detection
  chains are memoized per document.

### Changed

- **Child-identity resolution refinements (M091).** The parent-conflict
  child-identity resolver's entry gate is now statement-atomic, and a
  register row's two parent statements reach the primary
  child-identity-suffix computation as a pair. Exported graphs can differ
  from 0.6.0 where a row's parent pair previously scattered across
  same-identity sibling nodes; the measured before/after is recorded in
  `docs/open_tasks.md` §106–§108.

### Fixed

- **Blank spouse cell in replay.** A family-sheet marriage row can carry an
  absent spouse cell (`None` or whitespace-only); `split_full_name` now
  returns `("", "")` for both instead of raising `AttributeError` or
  `IndexError`, and delegates to the shared `models.split_person_name`
  split.

### Verification

- Full offline suite from the release tree: 5,715 passed, 3 skipped,
  2 xfailed.

## 0.6.0 — 2026-12-12

### Added

- **Name statement kinds.** A document's own claim about who a relative
  is is now a first-class, provenance-cited fact: `name` (the stated
  given name) and `name_surname` (the stated full "given surname" text),
  minted with row-isolated citations through the one fact-statement
  funnel and appended after the eight vital kinds, so existing consumers
  keep their field order. Consumed by odessa_mcp M005
  (relatives-as-persons).

## 0.5.1 — 2026-12-09

### Fixed

- **Gramps import warning.** The producing-code stamp moved from a custom
  `2 _TOOL_SHA <git-sha>` header tag to a standard `1 NOTE tool-sha <git-sha>`
  header note, so Gramps no longer reports "Line ignored as not understood"
  on import. In-file traceability (the exact git SHA) is unchanged.
- **Posthumous children with a contested death.** A parent whose documents
  record two different death years is kept attached to a child born after
  the later of the two only when at least one stated death year could make
  the child plausible. When every stated death year precedes the child's
  birth, the parent-child edge is now withheld (the person and child stay),
  so the export no longer shows a person with children born years after
  their death.
- **Same-name co-parent pair.** A child whose two recorded co-parents are a
  same-named identity split is no longer exported as a couple with the same
  name in both slots; one parent is kept and the shape is flagged with a
  review note.
- **Dateless same-named child.** A dateless same-named child converges onto
  one identity across both of a record's parent facts, so a record's stated
  couple no longer splits across two child nodes.
- **Unsexed co-parents.** A parent's labelled cell sex is applied after the
  parent-cell shift repair and its source carried through to the export, so
  two unsexed co-parents no longer render an arbitrary HUSB/WIFE pair.
- **GEDCOM SEX provenance.** A sex value with no linked source now says so,
  and conflicting sex citations are suppressed.
- **Prose spouse extraction.** A prose couple phrase is held to its own
  sentence, and a family-sheet fact's evidence quotes the whole block it was
  parsed from.

### Added

- **Local variant-table override.** A gitignored `.odessa_variants.local.json`
  merges operator-specific surname variants at load without entering tracked
  history.

### Verification

- Full offline suite from the release commit: 5447 passed, 2 skipped,
  2 xfailed.

## 0.5.0 — 2026-12-07

### Added

- **Export history and semantic diff.** Every GEDCOM carries a
  `2 _TOOL_SHA <git-sha>` header naming the exact code that produced it,
  and each written export is also copied into `<output-dir>/history/`
  under a dated, sha-tagged filename. `odessa-diff before.ged after.ged`
  diffs two exports semantically — individuals keyed by their stable
  `_STID`, families by their parent pair — so id/position renumbering is
  ignored and only real additions, removals and field changes surface.
  `--json`, `--unified` and `--exit-code` support scripts.
- **Chronicle parsing.** Village-chronicle narrative compilations are
  content-sniffed (`CHRONICLE`) and parsed into dated subject facts and
  parent-child/marriage candidate facts behind the review gate — a
  chronicle's prose still mints no graph edge by itself.
- **Surname-less child search.** A bare child row on a family sheet has
  its (given, family-surname) pair derived — placeholder-aware — and the
  child is searched for its own facts as a terminal direct subject
  (default on). `--no-derive-child-search-subjects` restores the old shape.
- **Married-name search.** A searched person's recorded `geb.`/`verh.`
  surname is searched again as a terminal direct subject (default on).
  `--no-alternate-surname-search` restores the old shape.
- **Machine-readable telemetry.** Every run writes three counts-only JSON
  artifacts beside the export: `<base>_search_outcomes.json`
  (per-category kept/empty/error), `<base>_fetch_outcomes.json`
  (per-document ok/failed) and `<base>_run_summary.json` (people,
  relationships, requests, cache-served, budget). A write failure is one
  WARNING and never fails the crawl.

### Fixed

- **Family fragmentation.** A parent's recorded death that family
  evidence contradicts is retracted, and the parent-child claims deferred
  on it are restored, so a register family no longer fragments into
  single-parent pieces.
- **Identity split precision.** A same-named pair stating at least two of
  birth year/place and death year/place now keys a composite identity
  split, rejoined only on exact agreement; a dateless same-named child no
  longer rides its father's birth year and death.
- **Prose-spouse gate.** Cemetery/history-list rows and search hits
  processed on their snippet alone no longer mint spouse edges from
  subject-relative prose.
- **Married-name canonical.** A same-surname married-name variant group
  re-keys to the one canonical spelling, so re-crawls preserve identity
  and review-verdict bindings.

### Changed

- **INV-05 gate.** The pre-commit gate also scans commit messages, and
  exact full-name matching now tolerates plural forms.

### Verification

- Full offline suite from the release commit: 5406 passed, 2 skipped,
  2 xfailed.

## 0.4.0 — 2026-12-02

### Added

- **Proximity search.** Every searched category also issues ODESSA's
  proximity query (`<given> w/175 <surname>`), reaching a child named only
  by a given name on a family-group sheet when neither exact phrase
  `"<given> <surname>"` / `"<surname> <given>"` occurs. The query reaches a
  child row whose family surname sits up to 175 terms away.
  `--no-proximity-search` restores the two-query search exactly.
- **Dated emigration remarks.** A children-row remark such as
  "m. <spouse>, 1910 to <destination>" is recorded as an emigration
  destination instead of being dropped; the birth data stated alongside it
  is kept.

### Fixed

- **Duplicate identities.** Same-content duplicate people collapse;
  dropped parent edges are re-derived and shifted parent cells are
  re-attributed after the crawl.
- **Register parent pairs.** A register row's other parent edge is completed
  after the crawl, so a family is no longer exported as a childless couple
  beside a single-parent family.
- **Same-sex parent pairs.** A second same-sex parent edge is withheld
  instead of rendering a same-sex HUSB/WIFE pair.
- **GEDCOM SEX provenance.** Sex provenance is written as a `NOTE` rather
  than an invalid `2 SOUR` under `SEX`, removing the Gramps "tag not
  supported" import warning.
- **Place-as-person.** A fixed-width `children:` row's remark is no longer
  comma-split into a name, so a place fragment is not minted as a person.

### Changed

- **INV-05 gate.** The pre-commit gate also blocks exact given+family
  names; the operator watchlist now lives at the repository root and stays
  untracked. A fresh clone skips both checks loudly.

### Verification

- Full offline suite from the release commit: 5031 passed, 2 skipped,
  2 xfailed.
