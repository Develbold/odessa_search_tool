# Open tasks

Findings from the analysis pass that were deliberately left open, with
enough context to pick each up cold. Closed findings are not listed here
-- they are in `git log`.

## 1. Only one register format is parsed

`odessa_tool/registers.py` handles REG-FM (separate Father and Mother
columns) and refuses everything else. Still unparsed, per
`docs/vital_record_formats.md`: REG-P (single "Parents" column, 33 docs),
MARR (30), EWZ resettlement index (57), GEDLIST (22), and ~25 one-off
layouts.

Of the 57 documents whose header names both a Father and a Mother column:

- **Parsed (roles-incomplete):** registers whose name-column label is not
  "last" or "name" (e.g. "Entry", "Persons") -- the column-0 fallback in
  `_roles` now handles these.
- **Still refused (label-straddles-cut, combined-father-mother-column,
  too-few-header-tokens, too-few-data-rows):** documents whose columns
  cannot be established honestly -- a verbose Father/Mother column label
  wider than its data column, a single combined "Father/Mother" label (a
  different layout), or too little header/data structure to cut on. Each
  refusal is logged at DEBUG with its reason code and the document URL.
- **Non-name father cells (R010 fixed):** rows whose Father column held a
  birth year ("1848"), a dotted place abbreviation ("Kbl."), or other
  digit-bearing content now emit no ParentChildFact for that row (instead
  of fabricating a parent named "1848 Kessler"). The child's PersonFact is
  still emitted (INV-03), and the decision logs once per document at INFO
  with reason `non-name-father-cell` and the affected row count. A two-word
  father cell withheld by the surname rule is name-shaped ambiguity and is
  deliberately NOT counted in that log.

The researcher's earlier measurement behind R009/R010 counted 5 documents
refused outright by the column/role stage and 9 dropped for non-name Father
cells. No response cache was reachable when the survey ran, so the refused
5 were never re-classified into per-reason counts -- `scripts/survey_register_refusals.py`
against a reachable `.odessa_cache` is what fills that in. The two-word
surname rule (25.3% of two-word cells repeat the child's surname, measured
in phase 3) is unchanged. The straddle class remains the cheapest next
increment if it is ever re-examined, since the REG-FM format is already
understood.

## 2. The parent/child gap check still misses its own target case

`MAX_MOTHER_CHILD_GAP_YEARS = 52` was chosen to catch a skipped
generation, but a grandmother recorded as the mother at the low end of
that range -- a 45-52 year gap, common when both generations married
young -- still passes. Tightening below ~50 would start rejecting genuine
late motherhood, which is well attested in these records. Left as a
partial mitigation. Worth revisiting only if a real case turns up.

## 3. The request budget is still exceeded

Documented rather than fixed, by decision. When the budget runs out
mid-person the crawl restarts that person's whole search from the first
category, spending up to `2 * len(ODESSA_CATEGORIES) + max_docs_per_person`
requests past `--max-requests` -- `2 * <categories searched> +
max_docs_per_person`, so 42 with the default all-16-category search and
12 with a single `--categories`. `--no-cache` reaches the full overshoot
every time.

The fix, if it is ever wanted, is to let `search_all_categories` catch
`RequestBudgetExceeded` and resume in place rather than unwinding and
restarting -- which moves the "finish the current person" policy from
`crawl.py` into `site.py`.

## 4. Per-fact provenance: implementation and size measurement

Per-field fact provenance is implemented and tested offline (M002/S05):

- **PersonFact provenance (R015).** `PersonFact.document_url` and
  `PersonFact.evidence` (a per-field dict keyed by `birth_year`,
  `birth_place`, `death_year`, `death_place`, `sex`) are populated by
  `_family_sheet_candidates` and `register_candidates` with the matched
  row text as evidence (D030: `row.raw` for isolable rows in both
  formats).
- **Per-field winner provenance (R016).** `PersonGraph.merge_person_attrs`
  accepts a `fact_sources` dict of `FactSource(document_url, evidence_text)`
  and records exactly which document supplied the winning value per field
  in `Person.fact_provenance` -- no field is attributed to a document that
  did not supply its value.
- **SOUR/PAGE/TEXT citations (R017/R018).** `write_gedcom` emits structured
  `SOUR` citations under each `BIRT`/`DEAT`/`SEX` fact, with `PAGE` citing
  the document URL and `TEXT` quoting the matched row.  A `0 @Sx@ SOUR`
  record with `1 TITL <url>` is emitted once per distinct cited URL.
  python-gedcom parses the output with no dangling xref pointers
  (`tests/test_crawl_fact_sources_e2e.py`, `tests/test_gedcom_fact_sources.py`).

**Size cost, measured on a synthetic 46,000-individual corpus**
(`scripts/measure_evidence_cost.py`; evidence calibrated from real parser
output via `_segment_family_group_sheets`/`_parse_family_group_sheet_block`,
row lengths 63--74 chars, block snippet 268 chars):

    baseline (no provenance)    4,786,848 bytes    4.6 MB   (reference)
    matched-row (row.raw)      20,863,906 bytes   19.9 MB   +335.9%
    block (row.raw[:400])      46,416,906 bytes   44.3 MB   +869.7%

    Full-response projection (rejected -- never materialized):
      46,000 people × 3 facts × 175 KB median doc ≈ 23 GB

**Matched-row granularity chosen** against the measured +335.9% premium
(vs +869.7% for block, vs ~34,000x for full response).  The real-corpus
re-measure below replaces this projection once a warm-cache run is available.

**What remains is two operator steps:**

1. **Re-measure on a real export.** Run a depth-≥2 crawl with a warm
   cache, export to GEDCOM, and record the actual file-size delta to
   replace the +335.9% projection above.

2. **Final acceptance procedure.** Follow the operator acceptance
   checklist in README.md § "Importing into Gramps" → "Operator acceptance
   checklist": warm-cache depth-1 crawl on a UAT subject, export to GEDCOM,
   import into Gramps, verify `BIRT`/`DEAT`/`SEX` facts carry visible
   `SOUR` citations with the correct document URL and matched row text,
   record outcome and real-export size delta here.

## 5. A warm re-run is CPU-bound, and `normalize_name` is most of it

A cached re-run makes no requests and takes no delay, so develop-and
re-run time is pure computation -- and it is slow. Profiling extraction
over the cached corpus:

        21,154,689 calls   normalization.py:29(<genexpr>)     2.05s
        20,954,234 calls   unicodedata.combining              0.89s
           201,271 calls   normalize_name                     5.24s cumulative

on a single document. `normalize_name` is pure and its effective domain
is tiny -- names repeat constantly -- so it memoizes almost perfectly.
Measured with `lru_cache(maxsize=100_000)` wrapped around it:

        largest document (3.2MB)   683 ms -> 341 ms   per subject
        median document (175 KB)    39 ms ->  28 ms   per subject
        hit rate 184,252 / 217,806 = 85%

Most of the calls come from `registers.py` matching every register row
against the crawl subject.

Nothing about the merge semantics changes -- it is the same function
with the same answers -- so this is a two-line change to
`odessa_tool/normalization.py`. It does not speed up a live run at all,
which is delay-bound.

## 6. Subject-independent parsing is redone for every subject

Extraction is subject-relative by design (see `76bdf81`): one Koblenz
file yields different families depending on who is being searched, so a
document is re-read for every subject whose search turns it up. The
depth-5 run did **701 (subject, document) extractions over 238 distinct
documents -- 538MB of text parsed from ~100MB of distinct text**, a 5.4x
amplification. The most-read document was parsed for 21 different
subjects at 2.5MB each.

But the expensive parts are not subject-relative:

- `registers._parse_rows(text)` takes only the document text, and was
  19% of extraction time on the largest document.
- `extraction._segment_family_group_sheets(document_text)` likewise.

Only the candidate-emission step actually depends on the subject.
Memoizing those two per document -- keyed on the document URL, which
`crawl.py` already holds in `document_texts` -- removes most of the
amplification without touching the subject-relative behaviour that fix
deliberately introduced.

## 7. Most search requests return nothing, and one category never hits

Of the 12,535 search responses in `.odessa_cache`, **7,278 (58.1%)
returned zero hits** -- roughly five hours of `--delay` spent on empty
results.

Per-category yield, recovered by recomputing the SHA-256 cache keys for
405 names x 16 categories (the cache itself records no query, see task 9):

        Bessarabian Collection      760 searches   2803 hits   174 docs
        St. Petersburg Archives     266             503         99
        War Records                 266             249        116
        Gedlist Files               266              54         22
        Ship and Immigration        266              44         17
        Church Records              266              25         18
        Village Compilations        266              23         15
        Land Records                266              20         12
        Prussia - Poland            266              16          8
        Reference Data              266              12          1
        Cemetery / Census / Fam.    266 ea            7 ea        5 ea
        Obituaries                  266               6          4
        Bibliography                266               3          2
        History Books               266               0          0

**History Books returned nothing across all 266 searches.** That is
strong evidence for German-Russian personal names, not proof the
category is empty for every query -- it holds scanned book text, and
nothing here searched it for a book title. Worth a documented default
rather than a hardcoded removal.

Dropping the seven lowest-yield categories would cut search requests by
44%, but they are not redundant: **21 documents are reachable through no
other category**, and they are cemetery records, obituaries, censuses
and family histories -- low-volume, high-value sources for exactly this
tool. `--categories` already exposes the choice; this is a note about
what it costs, not a case for changing the default.

**Both name orders earn their cost.** Across 2,375 comparable pairs,
searching surname-first found documents given-first missed in 22.8% of
them, and given-first found unique documents in 8.3%. Neither order can
be dropped to halve the search cost.

## 8. Response cache: operator migration step

The cache format is implemented and tested offline (M002/S04):

- **Compression.** New writes are gzip-compressed `<key>.json.gz`
  entries. The read path accepts both compressed and legacy plain
  `<key>.json` entries, so the migration re-fetches nothing. A 600-file
  gzip sample compressed 5.9x, projecting the real 243MB cache to ~41MB.
- **Request records.** Every newly written entry embeds a request record
  (method, URL, params, data, searched name, category, timestamp). The
  `cache reconstruct` command bootstraps records for pre-audit entries
  offline using SHA-256 key matching against a researcher-supplied names
  file (never committed).
- **Cache CLI.** `odessa-tool cache list|invalidate|migrate|reconstruct`
  -- purely offline subcommands that never construct a session or touch
  the network. See README for usage.
- **Diagnostics.** `scripts/survey_register_refusals.py` and
  `scripts/compare_extraction.py` read both entry formats via
  `cache_store.iter_entries`.

**What remains is the operator step.** Run `odessa-tool cache migrate`
(and optionally `cache reconstruct --names-file <names.txt>`) against
the real 243MB cache and measure the real size delta -- the ~41MB figure
stays the 5.9x sample projection until then.

**Negative caching is right and works**: the 7,278 empty search
responses are never re-fetched.

**One thing deliberately not worth fixing.** Every document fetch pays
an http-to-https redirect: the site links `http://`, the cache key is
computed on that, and the stored final URL is `https://`. Normalizing
the scheme before requesting would save one round trip -- about 100ms
against a 2,500ms throttle -- but it changes the cache key and would
invalidate all 465 document entries, costing ~20 minutes of re-fetching
and avoidable load on odessa3.org. Leave it.

## 9. The committed golden regression gives zero coverage of `_parse_rows`'s productive path

Verified by running both memoized functions directly against the two
`GOLDEN_SUBJECTS` fixtures:

    document_family_group_sheet.txt: _parse_rows -> 0 rows | _segment_family_group_sheets -> 2 segments
    document_german_narrative.txt:   _parse_rows -> 0 rows | _segment_family_group_sheets -> 0 segments

`registers._parse_rows` is one of the two functions this phase memoized
(task 6), and `tests/fixtures/` has no REG-FM register document for it
to parse -- both fixtures return 0 rows. The committed golden file
(`tests/test_extraction_golden.py`, described in its own docstring as
"the permanent CI half of proving unchanged output" for this phase)
therefore never actually calls it productively. The only proof its
cached output is unchanged is the private, never-committed 243MB
corpus comparison run manually via `scripts/compare_extraction.py`,
which cannot run in CI.

`_segment_family_group_sheets` is not in the same position -- it
produces 2 segments on `document_family_group_sheet.txt`, so its
segmenting step is at least exercised, even though neither segment has
a `husband:`/`wife:` row and so contributes nothing to the golden output.
`_parse_rows` is the one function with no coverage at all.

Closing this needs a synthetic REG-FM fixture added to
`tests/fixtures/` and `GOLDEN_SUBJECTS` (reusing the literal already in
`tests/test_registers.py`'s `_DOC`), and `extraction_golden.json`
regenerated against it. Deliberately left for Phase 2 ("Named Invariant
Guards") rather than fixed here.

## 10. Personal-data census (D-17, M001/S01): the pre-remediation tree and history

Tracked files and git history carried one extended real family's record
as the codebase's standing worked example, a second real register row in
a fixture, and real inline rows for several Koblenz-sheet families.
M001/S01 replaces every tracked occurrence with synthetic fixtures of
the same shape (T03/T04) and then rewrites the history one-way (token
replacement plus a `.planning/` purge) behind a verified backup bundle
(T05). INV-05 (`odessa_tool/invariants.py`, enforced by
`scripts/scan_personal_data.py`) is the permanent guard against silent
re-entry.

This entry is deliberately name-free: the permanent watchlist scan would
flag any real token it re-committed, including its own documentation.
Family identities resolve through the uncommitted operator watchlist
`.gsd/personal_data_watchlist.txt` (never committed; `.gsd/` has zero
commits in this repository's entire history and is double-ignored):

- `FAM-k` is the k-th `uni:` directive in that file, in file order (11
  distinctive surnames).
- `BI-k` is the k-th `bi:` directive in that file, in file order (8
  two-token identifiers).
- **Line numbers refer to the pre-remediation snapshot preserved in
  `.gsd/pre-rewrite-backup.bundle` (created by task T05 of this slice),
  not to the post-rewrite tree** -- the one-way rewrite changes every
  hash, so these refs are only meaningful against the bundle.
- Counts were measured with `scripts/scan_personal_data.py --tree` on
  the pre-remediation tree: 374 watchlist hits across the 26 tracked
  files below, plus 2 hits in the still-tracked
  `.planning/codebase/ARCHITECTURE.md`.

### Working-tree census (26 tracked files)

```
README.md -- BI-3:128; FAM-1:122,125,127,187; FAM-7:127
docs/open_tasks.md -- BI-7:95; FAM-4:30
docs/vital_record_formats.md -- BI-6:121,122,123,383,468,533,535; FAM-1:121,122,123,383,384,387,394,467,512,514,537
odessa_tool/data/name_variants.json -- FAM-1:5; FAM-5:11
odessa_tool/extraction.py -- FAM-5:36,190; FAM-11:36,37
odessa_tool/graph.py -- BI-8:352; FAM-1:351; FAM-5:350,352,353
odessa_tool/registers.py -- BI-6:10,211; FAM-1:10,329
odessa_tool/site.py -- FAM-1:175
tests/fixtures/search_results_h3_pre.html -- FAM-6:8,11,16
tests/test_compare_extraction.py -- BI-1:24; BI-2:22,62,80,103,122,142,163,253; BI-6:32; FAM-1:23,32,62,103; FAM-2:25
tests/test_crawl_cycle.py -- FAM-5:22,24,25,33,35,48
tests/test_crawl_document_reuse.py -- BI-1:21,25,31,35,67,69; BI-2:23; BI-3:28,70; BI-4:71; FAM-1:24; FAM-2:26,32; FAM-3:29
tests/test_crawl_family_linking.py -- FAM-1:19,30,43,82,95; FAM-5:18,67,73
tests/test_crawl_generations.py -- FAM-1:23,28,33,38,45,62,65,66,67,68,93; FAM-5:44,49,54,63,64
tests/test_crawl_grandparent_subject.py -- BI-6:47; BI-8:54,115; FAM-1:11,41,46,158; FAM-5:11,14,18,40,44,53,60,72,90,110,111,114,131,144,147,151,157
tests/test_crawl_sanity.py -- FAM-10:21
tests/test_csv_export.py -- FAM-1:25
tests/test_extraction.py -- BI-1:354,359,369,373,383,388,396,399,400,411,416,428,433; BI-6:197,235,263,448,449,450,453,460; FAM-1:77,78,81,191,196,202,205,215,219,221,229,234,235,261,262,263,322,325,355,384,448,449,450,455,456,459,460; FAM-5:60,61,67,70,190,194,204,207,215,218,219,220,221,229,232,233,241,253,258,259,260,261,283,329,332; FAM-6:152,170,173; FAM-8:357,360,370,386,397,412,429; FAM-9:430,431,434,435; FAM-10:129,336; FAM-11:62,65,68,72
tests/test_gedcom_provenance.py -- FAM-1:31,33,41,68,78,81,88,90,99,105,115; FAM-5:33,45,59,79,80,107,115
tests/test_graph.py -- BI-8:142; FAM-1:114,141,149,241,252,273,282,285,290,296,306,338,341,685,700,701,702,703,714; FAM-5:96,98,107,109,116,141,142,143,147,149,154,157,160,200,348,349,475,476,686
tests/test_graph_generations.py -- BI-3:110,140; FAM-1:39,51,64,96,97,121; FAM-5:52,63,78,79,126,138
tests/test_memoization.py -- BI-1:128,134,137; BI-2:126; BI-3:131,197; BI-4:198; BI-6:33,34,35,38,111; FAM-1:33,34,35,53,110,127; FAM-2:129,135; FAM-3:132
tests/test_normalization.py -- FAM-1:51,66
tests/test_registers.py -- BI-6:24,25,26,29,55,74,75,132; FAM-1:24,25,26,40,41,47,48,49,53,54,69,119,120,131
tests/test_tui.py -- FAM-1:33,43,44,57,58,59,75,76,78,83,86,93,94,101,110,111,115,133,161,185,195,212; FAM-7:57,112,185,196,212
tests/test_tui_relatives.py -- BI-3:42; FAM-1:36,39,67,73; FAM-5:38
```

Reconciliation with the frozen phase-1 estimate (23 files): the census
is 26 because `tests/test_invariants.py` produces zero hits (its rows
already use the committed synthetic pool) while four files the estimate
missed do produce hits (`odessa_tool/extraction.py`,
`tests/test_crawl_cycle.py`, `tests/test_crawl_sanity.py`,
`tests/test_csv_export.py`). 23 - 1 + 4 = 26.

### History-only census (`.planning/`, measured at bd250c0^)

`.planning/` is purged from history by the rewrite, so these need no
working-tree replacement -- but they are why the purge is mandatory.
Measured with the same scanner over `git show bd250c0^:<path>`: 27 hits
across 6 files.

```
.planning/ROADMAP.md            [deleted-from-disk] FAM-4:1 hit
.planning/codebase/ARCHITECTURE.md [still tracked at HEAD] FAM-1:311,319
.planning/phases/01-fast-warm-re-runs/01-03-PLAN.md      [deleted] FAM-1:1, BI-1:1, BI-3:2, BI-4:2, BI-6:1
.planning/phases/01-fast-warm-re-runs/01-03-SUMMARY.md   [deleted] FAM-1:3, BI-1:1, BI-3:2, BI-4:2, BI-6:3
.planning/phases/01-fast-warm-re-runs/01-VERIFICATION.md [deleted] BI-1:1, BI-3:1, BI-4:1
.planning/phases/02-named-invariant-guards/02-PATTERNS.md [deleted] BI-1:1, BI-3:1, BI-4:1
```

The FAM-1 token sits in the tree of **all 152 commits** in the
repository's history (pickaxe `-S` events: 35), so a token-replacement
pass over blobs is the only way history comes out clean. The seven
`03-*` plans S02 needs were archived to
`.gsd/phases/01-m001/planning-archive/` before the purge (byte-identical
against bd250c0^, verified).

### Triage calls recorded here (owned, not silently re-decided)

1. **Places are never watchlisted.** Place tokens are load-bearing
   parsing data (`place_groups` in `name_variants.json`, guarded by
   `tests/test_normalization.py::test_place_groups_match_the_reviewed_list`)
   and appear in `odessa_tool` source as documented place mentions; the
   scanner mechanically suppresses `place_groups` tokens so an
   accidental watchlist entry cannot flood the scan with place hits.
2. **Given names are pooled, not watchlisted** (`SYNTHETIC_POOL` in the
   scanner). A given name alone is not an identifier once surnames are
   synthetic; the common given-name groups in `name_variants.json`
   (Christiana/Magdalena/Magdalene) stay untouched. Extending the pool
   is a conscious reviewable diff.
3. **Common-token surnames are deliberately not unigram watchlist
   entries** -- Falk, Mueller, Fischer, fischer, voigt, reich, zimmer,
   wahl, sauer, roth, herzog would false-positive on ordinary prose.
   Coverage is bigram-only (the 8 BI identifiers) or audit-only (the
   INV-05 fixture-shape audit, which covers row-shaped lines in
   `tests/*.py` and everything under `tests/fixtures/`). **Residue Hans
   still owns:** an occurrence of any of these surnames in prose (docs,
   README, docstrings) that is neither inside a watchlisted bigram nor
   in a row-shaped test line is covered by no automated check -- the
   bigrams catch only the eight watchlisted adjacent pairs. Any such
   line found later is triaged by hand against the backup bundle.
4. **Synthetic surname-group replacement default:** the FAM-1 group at
   `odessa_tool/data/name_variants.json:5` (a 4-variant spelling group:
   base + spelling variant + possessive + archaic variant) is replaced
   in T03 by a synthetic group of identical 4-variant shape, with a base
   surname chosen to have zero prior tracked occurrences (`git grep -iw`
   check before committing). `place_groups` stays byte-identical.
   **Residue:** the FAM-5 group at `:11` is watchlisted but outside
   T03's replacement scope; whether it is replaced like FAM-1 or
   de-watchlisted is a blocking-human-checkpoint (D-03) decision,
   presented with the sanitized diff.

### Post-rewrite status (T05 complete)

The one-way history rewrite ran on 2026-09-17 via two `git-filter-repo`
passes (token replacement + `.planning/` purge). `--history` exits 0;
`--tree` exits 0; `--all-objects` (report-only) shows 374 hits across
residual unreachable blobs -- these are bounded relics of the pre-rewrite
object database and are expected until the main checkout is resynced.

**Manual step required for the main checkout** (`/home/hans/workspace/odessa_search_tool`,
branch `gsd/v1-trustworthy-gedcom`): the filter-repo rewrite rewrote all
branches in the shared `.git`, so the main worktree's index still points
to old pre-rewrite objects. To complete the resync:

```bash
cd /home/hans/workspace/odessa_search_tool
git checkout gsd/v1-trustworthy-gedcom   # re-seat index onto rewritten tree
# Verify no watchlist hits remain in the old-object residue:
cd /home/hans/workspace/odessa_search_tool/.gsd-worktrees/M001
.venv/bin/python scripts/scan_personal_data.py --all-objects
# After resync the 374 unreachable residual blobs Siedkamp be pruned by
# the next `git gc --prune=now` or by time (default 2-week expiry).
```

The backup bundle at `.gsd/pre-rewrite-backup.bundle` is the rollback
path and the authoritative reference for the pre-remediation line numbers
cited in sections above. Never delete it.

## 11. EXTR-01 fix and live UAT deferred (M001/S02 D-01/D-05 gates)

**Bug:** When a `husband:` or `wife:` row in a Koblenz fixed-width family-group
sheet uses only a single space between the surname and given-name columns,
`_split_fields` merges them into one token. `_row_from_fields` assigns the
merged string as `row.surname` and the birth-year field as `row.given`.
`full_name()` produces `"<birth-year> <Surname Given>"`, which starts with a
digit; `_looks_like_name` (`extraction.py:807`) rejects it. The husband or wife
`PersonFact` is silently dropped while the `father:`/`mother:` grandparent rows
-- properly double-space separated -- are emitted correctly.

**Reproduction:** `tests/test_extraction_family_sheet_emission.py::test_extr01_husband_fact_present_when_subject_is_grandparent`
reproduces the bug with a synthetic Koblenz sheet (subject = grandparent;
`husband:` row uses single-space column separation). It is marked
`@pytest.mark.xfail(strict=True)` so the suite stays green now and the marker
fails loudly once the bug is fixed (per D-04).

**Mutation proof (M001/S02 T01):** Bypassing the `_looks_like_name` gate at
`extraction.py:569` (`if name and True:`) flipped the test from `XFAIL` to
`XPASS(strict)`, confirming the diagnosed line is causal.

**Why the fix is deferred:** The D-01 gate requires human confirmation that
`uat1..uat8` (the 8 parent rows visible in the known problematic document)
map to the right subjects. `open_problem.md` and a warm `.odessa_cache` are
untracked and gitignored; neither is present in this worktree. The D-05
warm-cache precondition is undiscoverable in advance because cache keys are
SHA-256 of the request payload, and CACHE-03/04 are parked in M002. The
D-03/D-06 gates require a human reviewer.

**Gate inputs for the fix:** the xfail reproduction test in
`tests/test_extraction_family_sheet_emission.py` plus the mutation proof above.
The fix itself is a targeted change to `_looks_like_name` or to
`_row_from_fields` to detect the column-merge failure before it reaches
`full_name()`. The D-05 live before/after UAT over keys `uat1..uat8` must run
against a warm cache in the main working checkout after the fix is applied.

## 12. Partially-named parents carry no parent edge (R005, M001/S02 T02)

**Withdrawn capability:** A `_PersonRow` whose given-name cell or surname cell
is missing or holds a `_NOT_A_NAME` placeholder (`extraction.py:774`) now emits
one person (with the unusable part empty) rather than being silently dropped, but
`_PersonRow.full_name()` returns `None` for such a row (`extraction.py:228`).
`full_name()` is the gate for `ParentChildFact`, grandparent links, and
`MarriageFact` construction: a placeholder-bearing parent row never sources any
of these relationships.

**What this means in practice:** If a register row lists a child with only a
surname (e.g. the given name column is blank or reads "unknown"), the child is
exported as `1 NAME /Surname/` in GEDCOM, but no parent-child edge is created
from that row. The relationship is simply absent rather than mis-attributed.

**Why this is the right trade:** INV-02 prohibits merging two real people on a
shared placeholder value (e.g. two children both listed as "Unknown Mueller"
should never collapse into one node). A placeholder cannot safely anchor a
relationship chain that would then crawl further. A human reviewing the GEDCOM
can supply the missing name part; the tool cannot guess it.

**Reopening:** Re-enable the parent edge when there is a reliable heuristic for
which placeholder belongs to which real person -- e.g., a column that identifies
the child by film number or register line, independent of their name.

## 13. Two sheets disagreeing on a parent's birth date: split on far years, note on day-level disagreement (D-08, INV-02, M001/S06 T02)

**The recorded finding:** two family sheets disagree about a parent couple's
birth date, and the planning note judged that under D-08 and INV-02 the wife
may split into two individuals, explicitly as a separate finding from the
same-named-people merges. S02's live UAT never ran (deferred per D-12), so
the finding's substance is the recorded SHAPE, not live data: the same
person's (given, surname) appearing in two source documents with disagreeing
birth dates. The real pair is recorded only in `open_problem.md` (untracked,
absent from worktrees) and is deliberately not reproduced in this repository
-- no real name, real date or source text from it appears in any committed
file (D-06).

**The rule, decided under D-08 and INV-02 and now pinned by tests:**

- **Far-apart birth years split.** A second document's birth year for the
  same (given, surname), more than `CONFLICTING_YEAR_GAP_THRESHOLD = 18`
  years from what is already recorded (`graph.py:41`), resolves through
  `PersonGraph.resolve_identity_suffix` (`graph.py:305`, driven from the
  parent-fact paths at `crawl.py:165` and `crawl.py:267`) to an identity
  suffix, and `get_or_create_person` creates a SECOND person node carrying
  the note "Identity kept distinct from another same-named person
  (disambiguated by birth year/place) -- verify this split is correct."
  (`graph.py:296`). Split, never silently blend: a note alone would not stop
  the two identities' relationships from merging into one node (INV-02).
- **Day-level or month-level disagreement keeps one person.** Same or close
  years that disagree on the day or the month never feed the identity split:
  `merge_person_attrs` (`graph.py:431`) appends the note "Sources disagree on
  birth year: '<first>' vs '<second>' -- keeping the first. Verify against
  the source documents." (`_describe_date_disagreement`, `graph.py:137`,
  wired at `graph.py:473`) and the first-seen date wins. A transcription
  discrepancy between two sheets is not evidence of two women. Two
  close-but-different bare years stay entirely silent -- ordinary source
  noise under the same threshold rule.

**Reproduction (the evidence):** `tests/test_date_conflict_disposition.py`
commits a synthetic reproduction of the recorded SHAPE with synthetic-pool
surnames only, each branch proved at both layers: directly against
`PersonGraph` (`test_branch_a_graph_far_apart_birth_years_split_with_the_distinct_identity_note`;
`test_branch_b_graph_day_disagreement_keeps_one_person_and_records_the_note`,
plus the month-level and close-year-only boundary guards) and end to end
through `run_crawl` with two sheet-shaped stub documents
(`test_branch_a_two_sheets_split_the_wife_and_note_survives_into_the_gedcom`,
`test_branch_b_two_sheets_keep_one_wife_and_note_survives_into_the_gedcom`).
Both branches assert their note reaches the written GEDCOM as an INDI NOTE
line (the person-notes export at `gedcom_export.py:249-259`) and that the
written file round-trips with no dangling pointers.

**No code change was needed:** the existing machinery already implements
both halves of the rule -- the split on far years and the
keep-one-person-with-a-note on day-level disagreement -- and the
reproduction pins that behavior; both branches pass unmodified at both
layers. Had the reproduction exposed a gap, the recorded protocol was
either a small code-confirmed fix or a strict-xfail reproduction plus
mutation proof filed in this section; no gap surfaced, so nothing was
filed.

**Triage note for the S06 T01 data-file addition:** the Schimke and Vennried
surnames entered `odessa_tool/data/name_variants.json` `surname_groups` as
real load-bearing matching data (canonical spelling first) -- the identity
fix R030 asked for -- and are referenced in tests only via the module
constants in `tests/test_crawl_surname_variants.py` (one occurrence per
line, built into non-row-shaped document text at runtime), so no row shape
containing them is committed. The authoritative watchlist confirmation is
the scan on the watchlist-bearing main checkout (operator step, the
documented MEM015 pattern): in worktrees the INV-05 tree scan loud-skips
because the uncommitted watchlist is absent there.

**Human follow-up (the one-woman-or-two judgment):** deciding the recorded
pair -- one woman or two -- requires `open_problem.md`, a warm
`.odessa_cache`, and Hans; none of the three is available in a worktree (the
cache is gitignored and the problem file untracked). The rule above is what
the tool does mechanically from here on; which branch the recorded pair
actually falls into stays open until a live run against the warm cache.

## 14. GEDCOM MARR citations (extend `_emit_citations` to MARR once provenance rides FamilyGroup) -- deferred from M003/S01; the review index carries marriage provenance

M003/S01 T01 plumbed marriage provenance end to end -- `MarriageFact`
carries `evidence_snippet` (the family-sheet block snippet, D030: a
marriage is a pair of rows, so the block is the honest granularity) and
`crawl.py` passes `FactSource(document_url, evidence_snippet)` for
`marriage_year`/`marriage_place` into `PersonGraph.record_marriage`,
which stores it under merge_person_attrs' winner-record semantics and
serves it through `recorded_marriages()` -- so the review export (R036)
and R031's "every derived fact traceable to the exact HTTP response"
hold for marriages without touching GEDCOM output.

What stays open is the GEDCOM side: R017's citation scope is
BIRT/DEAT/SEX only (`_emit_citations` is called with
`person.fact_provenance` in `gedcom_export.py`), and MARR year/place are
derived facts of the export -- they live in
`PersonGraph._marriages`/`_marriage_provenance`, keyed by the couple's
frozenset, while a MARR `SOUR` record would be emitted from a
`FamilyGroup` in `graph.families()`. The extension point is therefore to
carry the provenance onto `FamilyGroup` the same way
`group.marriage_year`/`group.marriage_place` are set from
`self._marriages[key]` (graph.py, `families()`), then call
`_emit_citations` from the MARR emit path with the family-level
provenance. Until that lands, the GEDCOM MARR record has no SOUR lines
and the provenance is only visible through the review export -- a
deliberate deferral, not a gap in R036.

## 15. Review documents store: measured truncation budget (R036, D022, M003/S01 T04)

The review export (R036, M003/S01) writes two things under `--output-dir`:
`<base>_review.json` -- the machine-readable review index (per-fact
provenance for person vital facts, the full Evidence of every
relationship edge, and recorded-marriage provenance, each item under a
stable deterministic fact id) -- and `<base>_review_documents/` -- one
stdlib-JSON file per document the crawl processed, keyed by `sha1(url)`,
holding the raw response text (`kind=document`), the snippet the engine
actually processed for a cited-but-unfetched URL (`kind=snippet`), or an
index-only entry with no file for a cited URL whose text was never held
(`kind=absent`). The store is deliberately independent of
`.odessa_cache` and of cache_store's format: a fresh checkout with zero
cache access and zero network can serve a complete review session from
`odessa_results/` alone (proven offline end to end in
`tests/test_review_export_e2e.py`).

Each stored document is truncated at
`CrawlConfig.review_document_max_chars` (default 200_000,
`--review-max-document-chars`; 0 stores whole documents). Truncation is
honest: the file and its index entry carry `truncated`, `stored_chars`,
and the true `full_chars`.

**Per-cap cost, measured on a synthetic 60-document corpus**
(`scripts/measure_review_export_cost.py`; size ladder anchored to the
committed cache census of sections 5-6 -- smallest ~5 KB, median ~175
KB, largest 3.3 MB; 35,161,670 corpus chars; the REAL `export_review`
runs at each cap):

    cap 50000    store  2,500,407 bytes    42 truncated     7.0% retained
    cap 100000   store  4,431,818 bytes    35 truncated    12.4% retained
    cap 200000   store  7,640,140 bytes    29 truncated    21.4% retained
    cap 400000   store 12,702,190 bytes    22 truncated    35.6% retained
    cap 0        store 35,693,214 bytes     0 truncated   100.0% retained

**200_000 chosen** against the measured table: the smallest candidate
cap that stores the anchor-corpus median document (174,680 chars)
whole, so the typical document is reviewed without a truncation gap
while the 3.3 MB tail is capped (35.7 MB -> 7.6 MB stored, 4.7x
smaller). The numbers do not argue for 100_000 (the median document
would be truncated) or for 400_000 (~5 MB more stored bytes for tail
evidence that beyond 200k chars is mostly repeated register rows). The
low retained percentages are the heavy size tail dominating the byte
count, not a loss for typical documents: at 200_000 every document at
or under 200k chars is stored whole (31 of 60 in the ladder). The
recommendation is derived from the numbers, not asserted:
tests/test_measure_review_export_cost.py pins that the script's output
and `CrawlConfig.review_document_max_chars` stay in sync, so if the
anchors move, the script, the config default, and
`tests/test_review_export.py`'s sync pin must move together.

**What remains is the operator step** (the section-8 precedent): where
the real `.odessa_cache` exists, re-measure on the real corpus -- run a
warm-cache crawl with the review export, record the actual
`<base>_review_documents/` size and truncated-document count here, and
if the real median document is far from the ~175 KB anchor, revisit the
default via `scripts/measure_review_export_cost.py` (update
`CrawlConfig.review_document_max_chars` and the sync-pin tests, and
record the new table in this section). INV-05 applies as everywhere:
the committed script uses synthetic data only, and real review exports
live only under the gitignored `odessa_results/`.

## 16. Review store truncation vs cited snippets: close before the next milestone (R036/D-22 follow-up, M003 live UAT)

**Found during the first live-reviewed export (M003 milestone UAT,
2026-09-21; name-free here -- real data stays in the gitignored
`odessa_results/`).** Section 15's blind prefix truncation has a cost
the anchor-corpus ladder did not surface: a cited snippet that sits
beyond the stored prefix can never be matched against what was stored.
On the first live-reviewed export, at the default 200_000 cap, **145 of
566 cited snippets sat beyond the prefix** of three Koblenz registers
(full texts 601k / 939k / 1,196k chars -- the real corpus's reviewable
evidence is dominated by documents far larger than section 15's ~175 KB
median anchor). The explorer showed a flat "snippet not found in stored
text" line; the harness classified the same cases `unreplayable --
stored text truncated`.

**Shipped in the same session (2026-09-21):**

- Surname-inference markers moved out of the matched snippet into a
  display-only `evidence_note` (`registers.py`, `FactSource.note`,
  `Evidence.note`, exported as `evidence_note`); the substring-vs-store
  contract is pinned for person facts, relationship edges and marriage
  facts alike by `_assert_facts_cite_held_text` in
  `tests/test_review_export_e2e.py` (a register-path e2e test fires the
  marker end to end).
- The explorer matches verbatim first, then whitespace-normalized, and
  on a truncated store names the real gap ("the store keeps the first N
  of the full M characters -- this fact's evidence lies beyond the
  stored text") instead of a bare not-found line.

**Mitigation applied (the interim state this section requires closure
on):** the reviewed export was regenerated with
`--review-max-document-chars 1500000`. With the on-disk cache replaying
(32 of 63 lookups served from cache, zero site requests beyond the
original run's budget), the cost is disk only: the store grew from
18 stored / 9 truncated to **31 stored / 1 truncated** (one 1.58M-char
document), the index to ~471 KB / store ~14.8 MB, and all 566 cited
snippets now match verbatim. Until the root fix lands, running future
reviewed sessions on this corpus with that flag is the standing
mitigation.

**Root fix candidate (open, decides the closure):** evidence-windowed
storage -- instead of (or on top of) a blind prefix, store merged
windows (+/- N chars) around every position a cited snippet occupies,
within the same total budget, so the largest registers stay fully
reviewable without raising the cap. Design points to settle: the
`truncated`/`stored_chars`/`full_chars` honesty markers keep their
meaning (a stored text with holes is no longer a prefix);
`review_harness`/`review_explorer` replay and honest-gap logic; the
D-22 measured-budget interplay (re-run
`scripts/measure_review_export_cost.py` with a windowed variant); the
R-snip substring guard stays green. The cheaper closure alternative:
keep the flag as standing operator policy for reviewed sessions on this
corpus and record that choice here.

**Closure directive (operator, 2026-09-21):** closed before the next
milestone is planned -- either implemented (windowed storage, with the
guard test extended to cover windowed stores) or the mitigation
close-out recorded in this section. The section-15 operator step
(re-measure on the real corpus) is discharged by the numbers above.
