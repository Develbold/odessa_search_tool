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
  `SOUR` citations under each `BIRT`/`DEAT`/`MARR` fact, with `PAGE` citing
  the document URL and `TEXT` quoting the matched row.  A `0 @Sx@ SOUR`
  record with `1 TITL <url>` is emitted once per distinct cited URL.
  python-gedcom parses the output with no dangling xref pointers
  (`tests/test_crawl_fact_sources_e2e.py`, `tests/test_gedcom_fact_sources.py`).
- **SEX provenance (R017, SEX leg).** GEDCOM 5.5.1 gives `SEX` no
  subordinate structures, so a `2 SOUR` under `1 SEX` is invalid and Gramps
  reports "Tag recognized but not supported" and skips `PAGE`/`DATA`/`TEXT`
  (measured 2026-12-01 against the operator's import and confirmed in
  Gramps 5.2 `libgedcom.py`: `__person_sex` parses no subordinates and the
  citation falls through to `__ignore`).  `1 SEX` is emitted bare; the same
  `(document, row)` provenance is written in its own `1 NOTE` record
  (`Sex stated as M. Source: <url> -- "<row>"`), visible but not filterable
  as a Citation.  Guarded by
  `tests/test_gedcom_fact_sources.py::test_no_sex_line_carries_a_subordinate_citation`.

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
   import into Gramps, verify `BIRT`/`DEAT` facts carry visible `SOUR`
   citations with the correct document URL and matched row text and that
   `SEX` provenance arrives as a `NOTE` with no "Tag recognized but not
   supported" warning; record outcome and real-export size delta here.
   The SEX half is measured (2026-12-01): the structured-citation shape was
   rejected by Gramps and is now a NOTE; the fix still owes a live Gramps
   import of a new export, plus the size delta.
   **Live import verified (2026-12-01, operator):** a fresh export of the
   fixed writer imported into Gramps with no errors -- the four
   `2 SOUR`/`Skipped subordinate line` warnings are gone and the sex
   provenance arrives as a `NOTE`. The real-export size delta in item 1
   is still unmeasured.

## 5. A warm re-run is CPU-bound, and `normalize_name` is most of it (M011/S02 T05 adds the measured shared-pass record)

**M011 update (2026-10-12, M011/S02 T05): the warm re-run's CPU-bound tail is measured
shared out; what remains per subject is INV-01's own work.**  M011/S02 landed the three
shared per-document extraction passes the pre-refactor profile demanded -- parsed
family-group sheets (`extraction._parsed_family_sheets`), normalized context-window
scan blocks (`extraction._scan_blocks`), and the register identity map
(`registers._identity_index`) -- under D083/D089, with `_PersonRow` frozen under the
D-08 discipline and every subject-relative selection (which family a subject belongs
to, which register rows match, which windows mention the subject) left
subject-relative exactly as INV-01 demands.  Proven byte-identical by the extended
12-entry golden battery (`tests/test_extraction_golden.py`); the seam-stable counter
drops and walls are recorded by `scripts/measure_extraction_cost.py`, before and after
back to back on this machine and this day (MEM273/L021: wall numbers do not compare
across days):

    corpus                 side     wall s   block parses  identity calls  splits
    family-group sheets    pre       6.44         165,000               0      10
    family-group sheets    post      4.00          15,000               0       1
    REG-FM register        pre       1.89               0         300,010      10
    REG-FM register        post      1.48               0          30,010       1

(10-subject sweeps over a 4.5M-char synthetic family-group-sheet collection and a
3.3M-char synthetic REG-FM register; CPython 3.12.3, 2026-10-12; same-day repeats put
the sheets at 3.89-4.17 s and the register at 1.48-1.58 s.)  The counter drops are the
refactor's proof, each against byte-identical extraction output: block parses (1+
subjects)x per block -> 1x per block (165,000 -> 15,000), `_identity` rows x subjects +
want lookups -> rows x 1 + want lookups (300,010 -> 30,010), and `split_paragraphs`
per-subject -> per-document (10 -> 1).  The residual, measured and deliberate: the
subject-relative window pattern scan -- the `PATTERNS` regex loop over each subject's
mention windows (`extract_relatives` self-time, 1.06 s of the 10-subject sheet sweep
measured this day via cProfile) -- is NOT shared and remains the per-subject floor;
subject-relative selection and emission are INV-01's own work, not overhead.  The
`normalize_name` memoization this section measures is untouched by the refactor (the
same 85%-hit-rate memo stands); after S02 a warm re-run is simply less CPU per
subject, and the cold first subject of a document pays the one-time shared builds
instead of a private re-parse.  No CLI flag, cache format, or on-disk state changes;
S02 changes no user-visible behavior.

*Owed operator step (restated in spirit).*  The real-corpus before/after over the
private 243MB `.odessa_cache` stays `scripts/compare_extraction.py`'s job (D-09: its
subject-list inputs and snapshot outputs hold real personal data and are never
committed; the worktree cannot reach the gitignored cache) -- an operator run, never
fabricated as done by the executor; this section's record is the synthetic-corpus
same-machine same-day record only.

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

## 6. Subject-independent parsing is redone for every subject (M011/S02 T05 adds the measured shared-pass record)

**M011 update (2026-10-12, M011/S02 T05): the subject-independent re-scan tail this
section describes is now computed once per document per run.**  Each of the three
subject-independent passes named above is shared: `_segment_family_group_sheets` +
`_parse_family_group_sheet_block` fold into the memoized `_parsed_family_sheets`
per-document tuple consumed by BOTH the candidate emitter and the
context-birth-data builder (their block index alignment is by construction, so the
exclude-own-block rule cannot drift); `_context_windows`' whole-document
paragraph/line rescan becomes the memoized `_scan_blocks` (index-aligned raw +
normalized tuples; `parsing.split_paragraphs` called once per document, every normal-
ized entry a reference into `normalize_name`'s own memo); and the register matcher's
per-subject row scan becomes `registers._identity_index`, a
first-encounter-row-ordered `dict[PersonKey, tuple[_Row, ...]]` from the
already-memoized `_parse_rows`, consulted by ONE lookup per subject.  All three are text-keyed (D-01: keyed on the
document text itself, NEVER the URL this section prescribed -- a URL can carry a
snippet at one fetch and the full document at another, and a URL key would serve the
wrong one), D-06 bounded (`maxsize=1024`), and `_PersonRow` is frozen (D-08) because
the same row objects are handed to every subject.  Selection stays subject-relative
exactly as INV-01 demands (D083/D089); the full output is proven byte-identical by
the 12-entry golden battery.

*Measured same machine, same day* (`scripts/measure_extraction_cost.py`, 10-subject
sweeps over a 4.5M-char synthetic sheet collection and a 3.3M-char synthetic register,
2026-10-12, CPython 3.12.3): block parses 165,000 -> 15,000 (11x), identity 300,010 ->
30,010 (10x), splits 10 -> 1, walls 6.44 -> 4.00 s (sheets) and 1.89 -> 1.48 s
(register); same-day repeats 3.89-4.17 s / 1.48-1.58 s.  What remains per subject is
exactly this section's own premise -- only the candidate-emission half depends on the
subject: the `PATTERNS` regex loop over the subject's mention windows
(`extract_relatives` self-time, 1.06 s of the 10-subject sheet sweep measured this
day), the per-subject selection over the shared blocks, and the emission -- INV-01's
own work, not overhead.

*Owed operator step (restated in spirit).*  The real-corpus before/after over the
private 243MB `.odessa_cache` stays `scripts/compare_extraction.py`'s job (D-09: its
subject-list inputs and snapshot outputs hold real personal data and are never
committed; the worktree cannot reach the gitignored cache) -- an operator run, never
fabricated as done by the executor; this section's record is the synthetic-corpus
same-machine same-day record only.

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

**Closed (2026-11-24):** the gap is gone. `GOLDEN_SUBJECTS` in
`tests/test_extraction_golden.py` now carries a synthetic REG-FM register
(`synthetic_register_full`, read by a subject with multiple same-name rows,
plus `synthetic_register_snippet` and `synthetic_death_register`), so
`registers._parse_rows` is exercised productively by the committed golden
regression -- the zero-coverage state this section recorded no longer holds.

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
`personal_data_watchlist.txt` at the repository root (never committed; moved
there from `.gsd/` on 2026-12-01 and explicitly gitignored, with the
pre-commit hook also refusing to commit it even if force-added):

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

The exact-name counterpart is `personal_relatives.txt` at the repository root
(gitignored): generated from the operator review export by
`scripts/generate_relative_names.py`, it contains every person's given+family
name and every distinct family name. The pre-commit and pytest gates use
`--full-names --full-names-only --suppress-committed-lexicon` over the tracked
tree; the history and message surfaces stay report-only.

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
against bd250c0^, verified). That revision was pruned after the M001 rewrite
and no longer resolves (`git cat-file -t` reports "Not a valid object name" for
both `bd250c0` and `bd250c0^`); section 89 carries the repaired rebuild recipe
and its machine-readable citations.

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

### Reintroduction census after the rewrite (M058/S01, measured 2026-11-16)

The post-rewrite status above is no longer true: two watchlisted unigram
identifiers were reintroduced into four tracked files by post-rewrite
commits, so `--tree` and `--history` both exit 1 again. This addendum is
the measured baseline for M058; it is deliberately name-free (no
identifier, no family token). Measured in the M058 worktree with the
operator watchlist copied in from the main checkout's repository root:

```
python3 scripts/scan_personal_data.py --tree --watchlist personal_data_watchlist.txt
python3 scripts/scan_personal_data.py --history --watchlist personal_data_watchlist.txt
python3 scripts/scan_personal_data.py --all-objects --watchlist personal_data_watchlist.txt
```

| File | Tree hits | Introduced by |
| --- | --- | --- |
| `README.md` | 5 | `41ea612` (2026-11-13, 4 hits) and `34bdcf0` (2026-11-10, 1 hit) |
| `odessa_tool/gedcom_export.py` | 2 | `41ea612` (2026-11-13) |
| `tests/test_docs_review_explorer.py` | 1 | `34bdcf0` (2026-11-10) |
| `tests/test_fused_spouse_split.py` | 13 | `c1684aa` (2026-11-08) |

Counts and exit status as measured:

- `--tree`: **21 hits** across those 4 files (exit 1, expected-red).
- `--history`: **54 blob hits**, 0 assertion failures (exit 1).
- `--all-objects` (report-only, includes unreachable objects): **88 hits**
  (exit 0). This is residue on top of the 374 pre-rewrite relics named in
  the post-rewrite status above. All four introducing commits in the table
  above are post-rewrite (the rewrite date was 2026-09-17).

The scope split: the working-tree half (the 21 hits, replacement and the
restored green `--tree`) is **M058's scope**; the history half (the 54
reachable-blob hits and the residue re-cleanup) is parked as **M059**.

Provenance method and its limitation: the introducing commit for each
hit line was read from `git blame -L <line>,<line> --porcelain`, then
confirmed with a case-insensitive diff pickaxe (`git log -i -G<folded
identifier>`, pattern omitted here because it is the identifier). Plain
`git log -S` was not used: the scanner case- and diacritic-folds tokens,
so a single-spelling pickaxe misses case variants. Note that `git log -1
-- <file>` returns the last commit touching a file, not necessarily the
commit that added the identifier (e.g. `README.md`'s most recent commit
is `41fe602`, which does not add any hit); blame was used instead.

M058's S02 gate is the whole-tree scan going green; until then the
`--tree` exit 1 above is the intended red baseline. This addendum itself
was checked to add no hit: re-running `--tree` after editing this file
still reports 21 hits and no `docs/open_tasks.md` entry.

#### Scanner blind spot found while measuring (underscore-joined forms)

The census above is exactly what the scanner reports, but it is not the
whole tracked surface: the watchlist unigram match is word-boundary
based, so an identifier joined to a following word by an underscore is
never flagged (underscore is a word character to `\b`). A read-only
follow-up sweep found **28 such underscore-joined occurrences across 10
tracked files**, none of which appears in the 21-hit count above. Both
identifiers are represented. Fifteen of the 28 predate the 2026-09-17
rewrite (blame: 2026-09-09/09-10/09-16), i.e. the rewrite's token
replacement shared the same blind spot instead of reintroducing them.

| File | Underscore-joined hits | Introduced by |
| --- | --- | --- |
| `tests/test_extraction.py` | 7 | `787c1a6`, `1bcccbe` (2026-09-09) and `854f136` (2026-09-16) |
| `tests/test_graph.py` | 6 | `d7333e1` (2026-09-09), `806c5b0` (2026-09-10), `854f136` (2026-09-16) |
| `docs/open_tasks.md` | 5 | `e1902dd` (2026-11-10, 4) and `c6d52eb` (2026-11-13, 1) |
| `scripts/audit_review_verdicts.py` | 2 | `c6d52eb` (2026-11-13) |
| `scripts/measure_evidence_cost.py` | 2 | `431726b` (2026-09-21) |
| `tests/test_crawl_grandparent_subject.py` | 2 | `806c5b0` (2026-09-10) and `6b0bf1a` (2026-09-10) |
| `README.md` | 1 | `e1902dd` (2026-11-10) |
| `docs/milestone-draft-parallel-svg-render.md` | 1 | `3c1f83c` (2026-11-09) |
| `scripts/measure_person_identity.py` | 1 | `e1902dd` (2026-11-10) |
| `scripts/non_bessarabian_coverage.py` | 1 | `6b2adfd` (2026-11-16) |

Recorded as an open finding, not fixed here (T01 only measures). S02 must
decide whether replacement and/or scan hardening covers this shape;
otherwise `--tree` can go green while these 28 occurrences remain. The
history half inherits the same blind spot, so M059's re-cleanup needs it
too. `docs/open_tasks.md`'s own five occurrences are pre-existing
(`e1902dd`/`c6d52eb`); this addendum added none.

### M058 closeout: closing counts and the re-entry gate (S02/S03, 2026-11-16)

The reintroduction above is closed for the working tree. Re-measured in the
M058 worktree with the operator watchlist present, after S02's replacement
and S03's hook/docstring work (name-free, counts only):

| scan | hits | exit | disposition |
| --- | --- | --- | --- |
| `--tree --watchlist personal_data_watchlist.txt` | **0** | 0 | green; the M058/S02 replacement holds |
| `--history --watchlist personal_data_watchlist.txt` | **54** blob hits, 0 assertion failures | 1 | **unchanged**; parked as **M059** (history-only) |
| `--all-objects --watchlist personal_data_watchlist.txt` | **88** | 0 | report-only residue; unchanged, folded into M059's re-cleanup |
| `--audit` | **0** findings | 0 | fixture shape pool-clean (always-on, needs no operator state) |

The 21 tree hits in the S01 baseline are gone; the 54 reachable-blob hits
and the 88 all-object residue are not -- they are history, so they cannot be
fixed by editing tracked files. That is exactly why they are parked rather
than silently dropped: `--tree` going green is the M058 gate, and M059 owns
the history rewrite. The underscore-joined blind spot recorded above is
likewise unchanged and out of M058's file set; do not read the green
`--tree` as covering it.

S03 adds the before-commit half so the same identifiers cannot re-enter by
an ordinary edit: a tracked `.githooks/pre-commit` runs the tree scan,
refuses a non-zero scan with the one-line remedy, and skips loudly when the
uncommitted watchlist is absent (fresh clones must not be blocked). Enable
it once per checkout with `git config core.hooksPath .githooks`; that step
is documented in `AGENTS.md`.

Bounded verification for this closeout: the offline suite was run as
`python3 -m pytest -q -k "not test_real_corpus_gate_pins_floor_and_baseline"`,
because the real-corpus verdict gate is an operator replay of the reviewed
export and takes minutes on a machine that holds it (it skips in a fresh
worktree). The full suite in the main checkout remains a separate operator
step. The whole-tree scan was re-run after the docstring edit and still
exits 0 with no `docs/open_tasks.md` hit.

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

**Triage note for the S06 T01 data-file addition:** the `Schimke` /
`Vennried` group in `odessa_tool/data/name_variants.json` `surname_groups`
is an INV-05 **alias**, not the corpus spelling. The real second spelling
was removed from tracked history by the M059/M060 rewrite; the shipped
alias exists only to keep the variant mechanism and its tests guarded, and
`Vennried` does not occur in the fetched corpus at all. The operator's real
spelling pair is supplied at run time by the gitignored
`.odessa_variants.local.json` override (merged onto the shipped groups by
`load_variant_table`; first entry canonical), so no real surname enters
tracked history. The same applies to the M060/S06 umlaut group
(`Ahlstift` / `Ahldamm`): both shipped entries are synthetic aliases, and
the operator's real umlaut pair likewise lives only in the local override.
A crawl without that override splits both real pairs, which is why the
local file is operator state, not an optional extra. The shipped names are
referenced in tests only via one-per-line module constants in
`tests/test_crawl_surname_variants.py`, built into non-row-shaped document
text at runtime, so no row shape containing them is committed. The
authoritative watchlist confirmation is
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

**Closed (2026-11-24):** the deferral landed. `gedcom_export.py` now emits
`1 MARR` with `_emit_citations(lines, 2, fam.marriage_provenance,
["marriage_year", "marriage_place"])`, so the MARR `SOUR` record is derived
from the recorded-marriage provenance -- exactly the FamilyGroup extension
point this section described.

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

**Closed by removal (2026-10-08, M008/S02): the truncation mechanism is
gone entirely.**  `--review-max-document-chars`,
`CrawlConfig.review_document_max_chars`,
`DEFAULT_MAX_DOCUMENT_CHARS`, and `export_review`'s
`max_document_chars` parameter are all deleted, together with
`scripts/measure_review_export_cost.py` and its sync-pin test
(`tests/test_measure_review_export_cost.py`).  The per-cap table above
and the re-measure/tune-the-default operator step are obsolete as
written -- there is nothing left to tune: the store always holds the
full response, every new entry carries `truncated: false` with
`stored_chars == full_chars`, and every cited snippet is
verbatim-matchable in the stored text.  The description and table
above stay as history of the mechanism this section measured.  The
real-corpus store-size observation remains an operator step owed at
the main checkout (the section-8 precedent: this worktree cannot reach
the gitignored `.odessa_cache`), never fabricated here:

- *(operator step, owner: Hans, main checkout)*  On the next fresh
  export from the warm cache, record the real
  `<base>_review_documents/` size here (always-full storage; no cap
  exists to tune).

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

**Closed (2026-10-05):** default changed to 0 (no truncation).
`DEFAULT_MAX_DOCUMENT_CHARS` and `CrawlConfig.review_document_max_chars`
both set to 0; the measure script's recommendation updated to match.
Blind-prefix truncation was the root cause of every "snippet not found
in stored text" / unhighlighted evidence case (298 of 463 person facts,
196 of 324 relationships on the live corpus). The cost of storing whole
documents is ~22 MB vs ~5 MB for the live corpus — negligible for
modern storage and gitignored output. Operators who need the smaller
store can still pass `--review-max-document-chars <cap>`. A regression
test pins the default at 0 and verifies evidence past 200k is stored
and findable.

**Finally closed (2026-10-08, M008/S02): full removal, not windowed
storage.**  The root-fix candidate above landed as deletion instead:
the entire write-side truncation mechanism is gone (section 15's
closure block), so new exports always store whole documents and every
cited snippet is verbatim-matchable in the stored text -- the
snippet-beyond-the-stored-prefix failure this section found can no
longer occur in a new export.  The 1500000 standing mitigation above
is retired with the flag: re-exporting with the current tool is the
whole fix.  Old capped exports keep their honest `truncated` markers
and full reader tolerance -- explorer notices and session counts,
harness `REASON_TRUNCATED`, replay `corpus_readability` -- pinned
against hand-crafted old-style capped fixtures in
`tests/test_review_harness.py` and `tests/test_review_replay.py`.  The
2026-10-05 block above stays as history; its regression test now pins
always-full storage (evidence deep in a register-sized document stored
and findable) rather than a default of 0.

## 17. Grandparent-reconciliation ambiguity classes the engine deliberately leaves undecided (M004/S01 T02/T04, INV-02/INV-03)

**Found while replacing positional grandparent slotting with per-couple
reconciliation (M004/S01).** A compilation sheet's `father:`/`mother:` pair
is now reconciled to one spouse of the subject's couple by the father row's
stated surname, exact-match after normalization (INV-02: no edit distance),
with arrival order inside the couple as tiebreak. Two ambiguity classes
remain undecided, deliberately:

1. **A grandparent surname that matches both spouses.** A same-surname
   marriage (or a one-surname village sheet) makes the father row's surname
   equal both the husband's and the wife's stated surname. The pair then
   falls to the arrival-order tiebreak and can attach to the wrong side
   with no warning at all: the decision is by convention, not evidence, so
   neither INV-03's chronology nor the structural checks may catch it.
2. **A wife whose `wife:` row carries a married instead of maiden
   surname.** Her parents' surname then matches neither stated surname, so
   the pair is withheld: persons kept, parent edge lost (INV-03), and one
   INFO line per sheet (`unreconcilable-grandparent-pair`, naming the
   document URL). This is the recall cost of INV-02's no-fuzzy rule -- the
   right trade by the invariant, but a real recall gap for
   married-surname sheets.

**Measured count.** Class 2 is countable from any crawl or replay log:
`grep -c unreconcilable-grandparent-pair`. No corpus-level count is
recorded here yet: when this slice closed (2026-09-22) the acceptance
corpus's review index and verdict sidecar were not present in the
environment (the gitignored `odessa_results/` held export files only, no
`*_review.json` / `*_review_verdicts.jsonl`), so the measured
`still_wrong 8 -> 0` acceptance run of the M004 roadmap could not be
re-run here. Take the count on the next reviewed session -- and record the
"no edge because the sheet was ambiguous" vs "no edge because extraction
missed it" distinction in tooling where S04's honest-gap work lands.

Also open on the same surface: a third `father:`/`mother:` pair inside ONE
couple (both sides already filled) is treated as unreconcilable rather
than guessed onto a side -- correct for multi-family sheets, but a genuine
three-grandparent-couple sheet (e.g. a widowed grandparent remarried)
would lose its third pair's edge.

### M070/S05 record -- the three grandparent ambiguity classes measured and attributed (2026-11-26, name-free)

`scripts/measure_identity_ambiguity_census.py --section grandparent` reports
one cluster per class and attributes every one to its deciding mechanism:
the same-surname couple reconciles by the arrival-order tiebreak, the
married-not-maiden wife's pair is withheld, and the third pair inside one
couple is withheld. The census is offline and synthetic (no corpus, no
cache, no network); the real-corpus count on the next reviewed session is
still the owed operator step this section names above. Pinned by
`tests/test_measure_identity_ambiguity_census.py`.

## 18. Same-name split rejoin: ambiguity classes the engine deliberately leaves undecided, and the corpus measurement still owed (M004/S02 T04, INV-02)

**Found while documenting the M004/S02 rejoin fix.** A same-named identity
that was legitimately split off from the default one by conflicting birth
(`docs/open_tasks.md` finding 13's split) is now rejoined by repeat
mentions instead of minting fragment nodes: the identity suffix is
canonicalized at the `get_or_create_person` index choke point (the stated
year when a year is parseable, the normalized place otherwise) and a fact
whose stated birth data positively agrees with exactly one split-off
variant routes to that variant's identity. "Positively agrees" is exact
data comparison only (MEM122): every birth-data pair both sides state is
conflict-free under the existing `_describe_conflict` predicates, and at
least one stated pair is EQUAL under the machinery's own comparison (same
extracted year, or `normalize_place`-equal place) -- the
within-threshold year tolerance is the conflict-free condition only and
never by itself routes a rejoin, because a genuinely different second
person sits inside the same tolerance. Zero or multiple agreeing variants
keep minting a new identity. All of this is INV-02-compliant behaviour,
pinned by the widened INV-02 statement (`odessa_tool/invariants.py`) and
its behavioural guards (`tests/test_identity_split_rejoin.py`, the crawl-
level guards in `tests/test_crawl_identity_conflict.py` and
`tests/test_invariants.py`).

**Deliberately-open ambiguity classes** (each is the conservative
 direction by INV-02's own lesser-evil; a fix for any of them must not
 turn into fuzzy matching):

1. **Multiple positively-agreeing variants stay a new identity.** A fact
   that agrees with two or more split-off variants is ambiguous -- the
   engine mints a new identity (a conservative duplicate) rather than
   silently picking between two real people. A future disambiguator would
   need new evidence (e.g. the repeat document's spouse/children overlap),
   not a relaxation of the comparison.
2. **A fact with no positively-agreeing variant stays a new identity.**
   Includes the near-miss shapes: a repeat whose only stated pair falls
   inside the year tolerance but is not exactly equal and shares no equal
   place pair (the crowded-cluster case), and a repeat stated with data
   the variant never recorded.
3. **The no-conflict path routes to the default identity when it names no
   existing suffix key** (the crowded-cluster residual): a fact that does
   not conflict with the default does not consult the variants, so a fact
   whose stated year merely *falls inside* the tolerance lands on the
   default node though a split-off variant sits a few years nearer.
   M060/S03 narrowed this without relaxing it: a fact stating its OWN
   birth data that exactly names an existing canonical index key
   (`(given, surname, suffix)`) rejoins that identity, because the key is
   positive, exact evidence -- the same data that split the person off --
   not the tolerance. Only an existing key routes (a near-miss like 1883
   against an 1888 identity keeps the default), nothing is minted, and the
   hot path stays scan-free (one `_identity_index` dict get; see
   `tests/test_identity_exact_suffix.py`, which pins the no-scan property
   by making `_split_off_variants` raise). The residual that remains is a
   fact whose stated data names no key at all. Any further change here
   must preserve the scan-free hot path.
4. **Data-less variants are never rejoined.** Positive agreement requires
   at least one stated pair, so a split-off identity whose birth data was
   never recorded cannot be a rejoin target; its repeat mentions mint new
   identities (duplicates) until a human merges them.

**Measured count and honest state.** Class 1-2 outcomes are countable
only as "separate nodes minted"; the rejoin direction is countable from
any crawl or replay log: `grep -c identity-rejoined` (one INFO line per
routed rejoin, naming the person and the canonical variant suffix it
rejoined -- the S01 `unreconcilable-grandparent-pair` precedent). No
corpus-level count is recorded here yet: when this slice closed
(2026-09-22) the reviewer's verdict sidecar was again absent from the
environment -- a pruned, count-shaped probe across the home tree found 0
`*_review_verdicts.jsonl` files anywhere, so the verdict-driven
measurement has nothing to replay. The only review indexes present are
two probe-named synthetic artifacts (schema 1, 4 people / 4 stored
documents each, `probe`-named documents store, one in the worktree's
untracked output dir and one outside the project) left by an earlier
engine-path probe -- not the reviewer's Gotthilf corpus -- and running
the harness against one of them with no verdict sidecar yields an
all-zero report (exit 0, every count 0), which is a run but not a
measurement. So the reviewer's Gotthilf-specific before/after (3 nodes
for 2 people pre-fix, per the plan-time probes `.gsd/exec/e4f0e982`
and `.gsd/exec/2712e711`) and the warm-cache regenerated export
re-verification are milestone-level reviewer work, exactly as finding 17
recorded for its own 8-fact measurement. The offline proof actually
obtained is the suite: the 6 fragment reproductions (red at T01, green
after T02), the 4 conservative guards, the crawl-level rejoin and
conservative-guard proofs (T03), and the INV-02 widened-contract guard
(T04, red under an in-process pre-T02 engine simulation, green on the
shipped engine). Take the `identity-rejoined` count on the next reviewed
session against the real corpus, and record the corpus-level
before/after node counts there.

### M070/S05 record -- the split-rejoin classes measured before/after the exact-suffix route (2026-11-26, name-free)

`scripts/measure_identity_ambiguity_census.py --section split-rejoin` reports
the four conservative classes and the exact-suffix golden floor as COUNTS of
designed cases, before and after the M060/S03 route: multiple agreeing
variants / no agreeing variant / a data-less variant stay a new identity, the
no-conflict-no-key residual stays on the default, and the golden floor moves
`default -> correct_rejoin` with `correct_lost before=2 after=0` (two designed
exact rejoins, one keyed on the stated year and one on the stated place).
Each class' count is the number of cases that actually resolved that way
against a declared ground truth, and the CLI fails when a class' cases split
across two answers (`mixed`), when the route perturbs a conservative class,
or when any correct rejoin is lost after the route. The census is synthetic
and offline; the reviewer's real-corpus before/after node counts remain the
owed operator step named above.

## 19. Warning-verdict replay: the identity-note residual, the url-less-kind truncation coupling, and the corpus measurement still owed (M004/S03 T04)

**What shipped (M004/S03):** the review harness's warning verdicts -- the
five INV-03 judgment kinds (family-sheet parent-child rejection
"Not linked as parent-child to ...", relative-edge rejection
"Not linked as {type} to ...", marriage refusal
"Marriage to ... not recorded", visit-conflict withholding
"Relatives from {url} not linked to this person", lifespan flag
"Sanity check: ...") -- are classified by an offline whole-graph replay
(`odessa_tool/review_replay.py`: a deterministic subject x document
cross-product rebuild through `crawl.process_search_hit`, the per-hit
seam extracted in the same slice) into still_rejected / rejection_lifted
/ not-derived, with both honesty gates and warning-inclusive counts
(REPORT_SCHEMA_VERSION 2; README section "The review harness" documents
the semantics).  Three things stay deliberately open:

**(a) The identity-note replay residual.**  The four identity-layer note
kinds -- "Identity kept distinct", "Possible distinct person merged:",
"Sources disagree on", "Place spellings merged:" (the prefix strings at
`review_replay.py:129-132`) -- classify unreplayable with
REASON_IDENTITY_NOTE because no replay question is defined for
split/rejoin/merge judgments.  This is a deliberate refusal, not a parse
failure: the parser recognizes all four and gives them a kind marker
(the distinction from REASON_UNRECOGNIZED_NOTE).  It is also genuinely a
different question from the five judgment kinds: a rejection is a single
withholding that can be reproduced or lifted, while a split/rejoin/merge
is a state of the identity layer -- "these two mentions are the same
person" / "they are not".  A changed `CONFLICTING_YEAR_GAP_THRESHOLD`
(graph.py) moves a split, so "still split" is mechanically answerable,
but the harness has no identity index to answer it against and no
defined question shape for which side of a split the reviewer was
approving.  Deliberately open; the natural S04 follow-up surface once
the recall-gap questions land -- the slice's GraphReplay surface is
exactly where an identity index would be added.  Until then the reason
is honest: no question, no answer, never guessed.

**(b) The url-less-kind truncation coupling.**  Lift claims for judgments
that cite no url (marriage refusals and lifespan flags -- the other
three kinds carry the note's url and the per-judgment `_replay_blocker`
gate) are gated only on the whole store's readability
(`GraphReplay.corpus_readability` empty: no truncated, no rotted store
file).  So for those two kinds a single truncated document anywhere in
the store withholds every lift claim, even when the flagged person's
own documents are fully readable.  The interplay with finding 16's
closure directive: if the root fix lands as evidence-windowed storage,
`corpus_readability` must be re-derived for windowed stores (a stored
text with holes is no longer a prefix, so "truncated" would have to mean
"unreadable", not "shorter than full"); if instead the standing
mitigation stays operator policy (`--review-max-document-chars`), this
gate stays as shipped and the coupling is a note, not an open bug.
Either closure path must keep the gate's invariant (MEM110: lost
evidence is never improvement) -- it exists because graph state is
corpus-global, so ANY unreadable document can fabricate a lift.

**(b) closed by removal (2026-10-08, M008/S02).**  The open branch of
the coupling above is settled: the write-side truncation mechanism is
fully deleted, so the gate stays as shipped for old capped exports
(pre-M008 stores on disk keep being served honestly) while a new
export structurally cannot trip the truncation trigger -- no truncated
store file can be written, every entry carries `truncated: false`.
The rotted-file half of `corpus_readability` remains the live
corruption check it always was, so the gate itself is unchanged.

**(c) The honest measured state.**  The verdict sidecar is still absent
in this environment: a pruned probe across the project tree and the home
workspace tree found 0 `*_review_verdicts.jsonl` files (the MEM124
state, re-verified 2026-09-22 when this slice closed; the only review
indexes present are the two `probe`-named synthetic artifacts finding 18
already recorded).  So the real corpus's false-positive parent-child
rejection -- the verdict that motivated the slice -- is classified as
milestone-level reviewer work, exactly as finding 18 recorded for its
own measurement: review the export in the explorer, then run the
harness.  The offline proof actually obtained is the suite: the
rule-change demo battery (a deliberately changed sanity bound moves an
incorrect verdict from still_rejected counted still_wrong to
rejection_lifted counted fixed, and a correct-verdict rejection to
rejection_lifted counted regressions -- `tests/test_review_harness.py`),
the deterministic replay tests (`tests/test_review_replay.py`: every
judgment kind reproduced, byte-for-byte determinism, honest superset,
truncation/rot readability flags, logger silence, annotation-only), and
the seam tests (`tests/test_crawl_replay_seam.py`).  The count to take
on the next reviewed session is the harness's own still-wrong / fixed /
regressions counts over the reviewer's sidecar: warning verdicts now
join the same three buckets, so one harness run measures both the fact
and the judgment layers.

### M070/S01 record -- the identity-note state questions landed (2026-11-26)

The GraphReplay surface now exposes the graph's canonical identity index
(`identity_index`, its per-person inverse, and `identity_keys_for`), and the
harness answers the split/rejoin/merge state questions against it: "Identity
kept distinct" (`still_split`/`rejoined`/`not_derived`), "Possible distinct
person merged" (`merged`/`split`/`not_derived`), and "Place spellings merged"
(`merged`/`not_merged`), with the answer word in `derived_now` -- the place
kind answers `merged` whenever the note is reproduced OR the curated place
groups still fold the two stated spellings (a different document order that
stops the note being emitted is not a policy change), and only a fold that no
longer holds lifts.
"Sources disagree on" deliberately keeps its value-level sources-disagree
refusal. This closes finding 19a's identity-note residual; the real-corpus
count remains the owed operator step. Pinned by `tests/test_review_harness.py`
and `tests/test_review_replay.py`.

## 20. Recall reports: same-export answering, same-key INV-02 semantics, and the measured state still owed (M004/S04 T04)

**What shipped (M004/S04):** the reviewer records a recall gap as a
structured report in the existing append-only verdict sidecar -- no new
file format, `verdict == "missing"` written only by the store's
`record_recall_person`/`record_recall_fact` (id a content digest
`missing/<12 hex>` that excludes the comment, so re-filing the same gap
updates the same record): report a missing person (at least one name
part; optionally anchored to an export person with relation
parent/child/sibling/spouse, relation and anchor both-or-neither -- or
unanchored) or a missing vital fact (field from the vital vocabulary +
value) for an export person, free-text comment, clear a report through
the same tombstone path.  The explorer files both kinds through the
POST/GET/DELETE /api/recalls trio and shows them on the person page;
the harness answers every live report by riding S03's whole-graph
replay with the same honesty gates the warning classification obeys --
`still_missing` gate-free and conservative, `now_found` gated on
`corpus_readability` being empty, misfiled reports answering
"already in this export" (REPORT_SCHEMA_VERSION 3; README "The review
explorer"/"Marking facts"/"The review harness" document the
semantics).  Four things stay deliberately open:

**(a) Recall answers are same-export only.**  The question is answered
against the export the sidecar belongs to: the frozen stored corpus is
what the whole-graph replay rebuilds, so "still missing" means "not
derivable from the stored documents", never "not on the site".  The
two kinds also key differently, which makes them differently stable
across a regenerated export: a person-kind report keys on identity
keys (name-derived, stable for the same corpus), while a fact-kind
report keys on the export-local person id (P3-style, assigned in graph
construction order -- deterministic for the same input, but not stable
across re-runs whose extraction order differs, so an engine change can
renumber person ids).  Re-running the crawl that produces the export
can therefore land a fact-kind report on a different person or answer
unknown-person against the new export.  This is the known S03-era
id-stability scoping applied to recall reports; nothing re-keys a
fact-kind report automatically, and the honest failure is the
unreplayable unknown-person reason, never a misclassification.

**(b) The same-key INV-02 semantics.**  Matching is identity-key exact
by design (INV-02: no similarity measures, ever), so a same-named
person already in the results is indistinguishable from the missing
one: a report for a name the export already carries answers
already-present against that person, and a report for a genuinely
different same-named person is answered against every identity key the
export and the replay carry.  This is the intended conservative
direction (merging two real people is worse than leaving duplicates
for a human), but it means the recall question cannot disambiguate
same-named gaps; if that ever matters, the answer is the identity
index (finding 19a), never edit distance.

**(c) The honest measured state.**  The reviewer's sidecar is still
absent in this environment: the closeout probe found 0
`*_review_verdicts.jsonl` files across the project tree and the home
workspace tree (the MEM124 state, re-verified 2026-09-22 when this
slice closed; the only review indexes present are the probe-named
synthetic artifact `.gsd-exec-tmp-s02/probe_review.json` that finding
18 recorded, plus this worktree's copy of it).  So classifying the real
missing-sibling report -- the gap that motivated the slice -- remains
milestone-level reviewer work: review the export in the explorer, file
the recall report in the person page's recall section, run the
harness.  The offline proof obtained is the suite: the recall battery
in `tests/test_review_harness.py` + `tests/test_review_harness_e2e.py`
(both directions of the roadmap demo through the real CLI --
still_missing at baseline, now_found after a deliberately changed
engine rule with the counts moving; the honest-superset now_found with
zero engine change; misfiled reports both ways answering
already-present; ordered/unordered direction semantics; the truncation
gate; partial-name/unknown-person/malformed honesty; cleared
tombstones; the counts and summary-line pins) and the explorer filing
battery in `tests/test_review_explorer.py` +
`tests/test_review_explorer_e2e.py`.  The count to take on the next
reviewed session is the harness's own still-missing / now-found counts
over the reviewer's sidecar: recall reports join the same
one-harness-run measurement.

**(d) The identity-note residual stays open.**  Finding 19a's
identity-layer replay question is untouched by this slice: the recall
questions landed, the identity index does not exist, and the four
identity-note kinds still classify unreplayable with the identity-note
reason.  The natural landing surface remains the GraphReplay/replay
module this slice built on.

### M070/S01 record -- the identity-note residual stays closed for recall too (2026-11-26)

The identity index landing above is the same surface finding 20(d) names: the
four identity-note kinds are no longer `REASON_IDENTITY_NOTE`; the three state
kinds classify through the canonical index, and the sources-disagree kind keeps
its explicit refusal. No recall re-keying was added: a recall report still
matches identity keys exactly (INV-02), and the identity index does not widen
that match.

## 21. First full review session against the M004 engine: four defect classes, 25 incorrect verdicts (2026-09-22, operator review; fixes queued as the next milestone)

**Found during the first complete person-by-person review of one
export** (2844 people / 4425 relationships / 126 stored documents,
whole-document store, all names here deliberately omitted -- the real
facts live in the gitignored `odessa_results/*_review.json` index and
`*_review_verdicts.jsonl` sidecar, INV-05).  113 verdicts filed:
84 correct, 25 incorrect (17 distinct fact ids), 3 recall reports,
1 cleared.  The 25 incorrect verdicts resolve to four defect classes,
each with a fix queued as a slice of the next milestone (name-free
fact ids below are export-local and deterministic for the same input):

- **Class 1 -- a different same-named man's entire family sheet
  attached to the subject identity (11 facts).**  One Koblenz register
  sheet states its husband's birth data (day-month-year + place) in
  the row; the subject identity's recorded birth data positively
  conflicts with it (different year AND different place), yet
  `family_sheet_spouse`, `family_sheet_grandparent_spouse` and
  `family_sheet_parent_child_fact` attached the sheet's wife and four
  children to the subject because emission matches by name only
  (INV-01 subject-relative extraction + INV-02 name-only identity).
  Two `en_wife_of` prose matches on differently-surnamed sheets
  produced two male-male spouse edges; the wrong record also supplied
  a death year 17 years before the subject's birth (INV-03 flagged it,
  correctly, but kept the fact).  Fixes queued: (a) birth-data
  agreement gate at family-sheet emission -- a sheet row's stated
  birth data that conflicts with the target identity's recorded birth
  data routes the emitted facts through `resolve_identity_suffix` (the
  D045 choke point) or withholds them with an INV-03 note; (b)
  birth-place conflict becomes an identity-split trigger at
  `get_or_create_person` (extends finding 13's year-gap-only rule;
  conservative, split never merge); (c) same-sex spouse-edge guard --
  withhold spouse/marriage edges between two identities with recorded
  same sex, INFO-coded (INV-03 class).

- **Class 2 -- a place pair missing from the curated place groups
  over-split three identities (3 facts).**  `Friedenstal` and
  `Friedenstahl` are one place per the reviewer; the curated
  place_groups merge `Neu Arzis`/`Neu Arcis` but not this pair, so the
  identity suffix (D045 canonicalization) differs and two Magdalena
  same-named splits and one Karl same-named split stayed separate --
  the reviewer marked the three "Identity kept distinct ... verify
  this split" warnings incorrect.  Fix queued: add the pair to
  `odessa_tool/data/name_variants.json` AND
  `docs/place_groups_review.txt` together (the drift test
  `test_place_groups_match_the_reviewed_list` pins both); both splits
  dissolve via canonicalization.  (A month-level day disagreement in
  one of the pairs stays one person per finding 13's rule.)
  Operator extension (D054, M006/S02): the pair generalizes to a
  systematic rule -- every curated place ending in "tal" gains its
  explicit "tahl" variant (25 groups today), recorded by the sweep
  task M006/S02/T01 with a guard test pinning the rule.

- **Class 3 -- day/year-level disagreement keeps the first-read value
  even when the majority of citations disagrees (3 facts).**  A birth
  year was recorded from the first document read while two later
  citations disagree; the reviewer confirmed the majority value and
  marked the fact and its two "Sources disagree ... keeping the
  first" warnings incorrect.  This is the deliberate D-08/finding 13
  keep-first policy, not a parsing bug (extraction itself confirmed
  correct).  Fix queued: when day/year-level values disagree and
  multiple distinct citations exist, record every cited value in the
  note and keep the plurality value (supersedes keep-first for this
  case only; the identity-split threshold rule is untouched).

- **Class 4 -- a prose pattern fired on a columnar birth index (1
  fact).**  `en_wife_of` matched an Arcis-columnar register row
  (child, birth date, place, father-given, mother surname+given,
  film) and produced a male-male spouse edge between a minted
  father-name identity and an export person.  Fixes queued: the
  Class 1 same-sex guard catches the edge; additionally prose
  patterns must not bind on columnar register classes (the
  `docs/vital_record_formats.md` survey's un-parsed formats) --
  verify the matched `pattern_name` before emitting spouse facts
  from them.

**Measurement note.**  The verdicts are the review harness's input:
after the fixes land, re-export on warm cache and run
`odessa-tool review-harness --json` -- the incorrect verdicts replay
to `rejection_lifted`/`still_rejected`, giving the before/after counts
(17 distinct facts is the baseline; the 3 recall reports ride the same
run per finding 20c).  The export for this session was regenerated
with `--review-max-document-chars 0` (whole documents) because the
whole-store readability gate withholds every lift claim while any
store file is truncated -- 126 stored, 0 truncated.  The finding-16
standing mitigation (1500000) remains for ordinary reviewed sessions;
whole-document storage is the replay-measurement shape.

## 22. Search-order acceptance proof is offline/cache-only; the live warm-cache head-to-head is an operator step, and tier ordering still has no persisted metric (M005/S03 T03)

**Found during M005/S03.**  The slice's acceptance proof for
`search_strategy` shipped as `scripts/compare_search_order.py`, a dev
harness in the `scripts/measure_*_cost.py` precedent (offline,
synthetic by default, printed comparison table).  It runs the real
`crawl.run_crawl` under one identical budget twice -- `--strategy
direct-first` then `--strategy bfs` -- and prints per strategy the
searched sequence in order with each person's tier (read from the
per-pop `[depth N] Searching for <name> (tier: ...)` log lines, not
re-derived from the graph), the counts per tier, the requests spent,
and the set of ancestors reached, then a verdict block.  Two modes,
both network-free by construction:

- `--mode synthetic` (default) stubs `crawl.discover_form`,
  `crawl.search_all_categories` and `crawl.fetch_document` exactly the
  way `tests/test_crawl_direct_first.py` does, over a fixed fixture
  family (root + parents + grandparents on the direct line, three
  siblings as collateral), sized so a handful of person-searches lets
  bfs exhaust the budget laterally while direct-first reaches the
  grandparents.  Exits non-zero unless direct-first reached strictly
  more ancestors than bfs under the same budget, so the script doubles
  as a regression check.
- `--mode cache --cache-dir <dir>` replays against a real warm
  `.odessa_cache` through a cache-only session subclass (the underlying
  `requests.Session` is replaced by a sentinel that raises on any use,
  and a cache miss returns an empty 404-like response instead of
  touching the network -- the script prints cache hits/misses and
  cannot fall back live).  It exits 2 with an explanatory message if
  the search form is not already cached.  Cache mode reports only and
  always exits 0: a real cache's shape is not controllable, so it is
  not asserted against.

**What is still owed.**

- *(operator step, owner: Hans)*  The genuinely live warm-cache run
  against odessa3.org was not executed by this task -- the engine-side
  proof is offline/cache-only by design, and no real personal-data
  output may enter tracked files (INV-05).  The operator step, both
  commands against the same shared warm `.odessa_cache` (the second
  replay's already-cached responses for free, `delay=0` equivalent
  comes from cache reads): pick a subject from `docs/test_subjects.md`
  and run

  ```bash
  odessa-tool --given <G> --surname <S> --contact you@example.com \
    --strategy direct-first --max-requests 40 --max-tree-search-depth 2 \
    --categories "<one category>" --yes
  odessa-tool --given <G> --surname <S> --contact you@example.com \
    --strategy bfs --max-requests 40 --max-tree-search-depth 2 \
    --categories "<one category>" --yes
  ```

  then compare the two runs' `[depth N] Searching for <name> (tier:
  ...)` log lines: under the same budget, direct-first should reach the
  direct line's ancestors while bfs spends its budget laterally
  (collateral/spouse siblings); note the ancestors reached, the
  requests each strategy spent, and whether the budget cut either run
  off mid-person (INV-04's soft budget allows that).  A cheap smoke
  check without a live request after the two runs exist:
  `python scripts/compare_search_order.py --mode cache --cache-dir
  .odessa_cache --given <G> --surname <S>` (exits 2 if the search form
  is not yet in that cache).

- *(S02's recorded monitoring gap -- closed in M072/S02)*  Tier ordering
  used to be observable only in the log stream and the TUI Queue row:
  nothing persisted a per-run metric.  `crawl.run_crawl` now writes
  `<output_dir>/<export_base_name>_tier_histogram.json` next to the other
  post-run artefacts (the kinship files, the review index) on every run.
  It carries two views: `search_tiers` with `search_order` -- the (name,
  tier) pair of every person this run actually searched, in pop order,
  i.e. exactly the numbers and names the per-pop `[depth N] Searching for
  <name> (tier: ...)` lines carried -- and `graph_tiers` with
  `graph_people`, the finished graph's per-person tier histogram from
  `PersonGraph.lineage()`.  The count blocks are name-free; the
  `search_order` detail repeats the run log's names, so the file is a
  personal-data artefact of the same class as `_kinship.csv` (it lives in
  --output-dir, never in a tracked file).  The two views answer different questions and
  can legitimately differ: the whole-graph histogram is identical for
  every strategy that ends with the same people in the graph, so the
  acceptance comparison reads `search_tiers` (the people actually
  reached), not the graph totals.  `compare_search_order.py` now reads the
  persisted artefact per run instead of hand-parsing log lines, and a
  missing/malformed artefact raises rather than reporting zeros; the
  script's scratch output dir is a temp dir, so it never litters the
  operator's `odessa_results/`.  A write failure is one WARNING and never
  fails the crawl, like the kinship writers.  The live warm-cache operator
  step above is unchanged (still the one owed operator action), and the
  run log remains the place names appear.

## 23. M006/S01 fix state for section 21: the four fixes are landed and
pinned offline; the 113-verdict replay measurement is staged and waiting on
the verdict sidecar, which is operator state the isolated worktree cannot reach
(2026-09-24, M006/S01 T06)

**The four fixes are landed and pinned offline.**  Each class from
section 21 has its demo battery in `tests/test_review_harness.py`
(M006/S01 four-class demo battery section): a verdict filed against a
deliberately-wrong engine state classifies `still_X` at the wrong-engine
baseline, then the fix's effect is demonstrated with the zero-regression
direction (counts of `regressions` stay 0 across both states) pinned in
every test.  Two classes classify through the harness end to end
(Class 2's identity-split note moves `still_rejected` ->
`rejection_lifted` when the curated pair dissolves the split; Class 4's
prose-spouse edge on a columnar register moves `still_derived` ->
`fixed`).  Two classes document their honest harness-granularity
residual: the Class 1 emission gate routes the wrong-sheet spouse edge
to the split-off identity, which shares the wrong edge's PersonKey, so
the replay classification stays `still_derived` and the gate is proven
by the visit-conflict note plus the zero-regression direction; the
Class 3 plurality swap is proven at the graph level (the rebuilt export
stores the majority value and lists every cited value in the note)
because the replay's derivation index is extraction-level and still
finds the first-cited value in the stored corpus.  Full offline suite
at the time of writing: 923 passed, 2 skipped, 1 xfailed (817 baseline
plus the milestone's new pins).

**The cache-only re-export.**  `scripts/reexport_cache_only.py`
reconstructs the export command from the recorded search logs (subject
and shape per section 21: tree-search depth 2, 5 generations up, request
budget 5000) and replays it against the
warm cache through a cache-only session whose underlying
`requests.Session` is a raising sentinel, so a live request is
structurally impossible; a cache miss either aborts loudly (default) or
returns a 404-like response with the miss counted
(`scripts/reexport_cache_only.py --help`).  The runner re-reads the
run's own search log afterwards and counts the engine's live-request
lines (`GET  #N` / `POST #N`; cache hits log `(cached)` instead), so the
"zero fetched documents, cache hits only" confirmation is read from the
run's log rather than claimed.  Offline unit tests for the runner live
in `tests/test_reexport_cache_only.py` (miss policy, budget accounting
on the degraded path, the never-a-query-body miss message, the live-line
scan).  The exact command shape for re-running it against this review
session's subject:

```bash
python scripts/reexport_cache_only.py --given <G> --surname <S> \
  --contact <contact> --max-tree-search-depth 2 --max-generations 5 \
  --max-requests 5000 \
  --output-dir odessa_results --cache-dir .odessa_cache
```

The first attempt at this run (three starts on 2026-09-24 before this
task) wrote no export.  Correction recorded during T06's reconciliation
(2026-09-24 ~21:36): the first two starts were recorded as killed but in
fact survived as orphaned processes and ran for hours; T06 terminated
them (verified: no odessa process remains) and the third start was
already gone.  Their swept log copies (recoverable from commit
`2c2ea99`'s tree) record the cache's state honestly -- 31 live / 867
cached (first), 970 live / 3047 cached (second; the "952 by the second
run's kill" figure was this counter mid-flight), 0 live / 2315 cached
(third, a pure replay) -- and their final hours appended no new
requests, only cached-document processing.  Together with the
2026-09-22 session they warm the cache for this replay.

**What the replay measurement still waits on.**  The 2026-09-22 verdict
sidecar (`<base>_review_verdicts.jsonl`, 113 verdicts: 84 correct, 25
incorrect over 17 distinct fact ids, 3 recall reports) is operator state
under gitignore next to the operator's own `odessa_results/`.  The
milestone's isolated worktree cannot see it: the worktree shares the
warm `.odessa_cache` by symlink, but `odessa_results/` itself is not
staged and reaching into the main checkout is barred by the isolation
guard (both the shell wrapper and the exec runner refuse any path that
resolves to the project root).  So T06's replay step
(`review-harness --json` against the fresh export) did NOT run here and
no measured counts are claimed.  Second correction recorded during
T06's reconciliation: the 20:51 "staged" replay had in fact died with
its session before writing any export -- its log
(`search_log_20260924_205138.txt`) holds 1361 request lines, all
cached, zero live-request lines by the runner's own
`_count_live_request_lines`, and no "Wrote review" lines, so no review
index or documents store existed.  A fresh cache-only replay was
dispatched detached on 2026-09-24 21:38 (runner stdout
`odessa_results/.reexport_runner_stdout_2.txt`, search log
`search_log_20260924_213822.txt`) and ran cache-only at every poll,
but it did NOT complete: the process was killed externally at
23:07:44 local mid-crawl after ~89 minutes (runner stdout and search
log both stop at that second; no runner footer, no "Wrote review"
lines, no `*_review.json` or `*_review_documents/` artifacts on disk
when checked 2026-09-25 morning) -- neither exit=0 nor a cache-miss
abort, so the §2a completion check has no passing evidence and no miss
count to record; zero live-request lines at every poll including the
post-mortem scan.  The completion state, store counts, and the exact
verification commands remain pinned in
`.gsd/phases/06-review-fixes-identity-attribution-place/T06-S01-CLOSEOUT-RUNBOOK.md`
(§2), which also restates why inline awaits kept killing sessions;
the efficient resume is the same cache-only command run on the main
checkout (which shares the warm cache through the symlink target), so
one checkout pass completes export + sidecar staging + harness run
together.  The
sidecar's absence is the single remaining input for the measurement,
and the run is one command once the sidecar is staged next to the
fresh export (the harness resolves `<base>_review_verdicts.jsonl` as
the review index's sibling).  Until
then the per-class movement, the regressions-0 check on the 84 correct
verdicts, and the 3 recall reports' classification (finding 20c) are
proven offline by the demo battery, not by the real corpus -- recorded
here as an open measurement, not a hidden one.

- *(operator step, owner: Hans)*  Stage the verdict sidecar next to the
  fresh `<base>_review.json` and run
  `odessa-tool review-harness --json <fresh>_review.json`; record the
  per-class movement, the regressions count on the 84 correct verdicts,
  and the recall outcomes in section 21.

**INV-05 incident, discovered and remediated during T06 (one commit of
history rewrite still owed).**  A prior attempt of this task staged the
re-export's search logs under `odessa_results_M006/` -- a directory name
outside `.gitignore`'s `odessa_results/` pattern -- and the stop-hook
auto-commit swept those three search logs (real register text, real
names, the operator's contact string) plus the worktree's
`.odessa_cache` symlink (an absolute machine path) into one commit
(`2c2ea99`, 2026-09-24).  Remediation in the tree: the three logs are
removed from the working tree, `.gitignore` now carries both
`odessa_results_*/` (milestone-scoped staging) and a bare `.odessa_cache`
line (a symlink is a file to git, so the directory pattern alone let one
get committed), and the runner above plus its tests are name-free.  The
leak remains in that one commit's tree and blobs until the history
rewrite runs; the scan's `--history` gate on the machine that owns the
watchlist is the check that Siedkamp name them.

- *(operator step, owner: Hans)*  Run the history rewrite on the machine
  with the watchlist (the scan's `--history` mode asserts it) so the
  swept search logs leave `2c2ea99`'s tree; also untrack the committed
  `.odessa_cache` symlink (`git rm --cached .odessa_cache`) -- the
  absolute path blob is machine state, not project content (it is
  still tracked as of T06's reconciliation).

- *(operator step, owner: Hans)*  Triage the three pre-existing M001
  token-replacement prose artifacts that remain in `README.md` (TUI
  section, "Name splitting", "Name matching" -- the modal "may" was
  swept by the history rewrite; section 10's residue class): do not
  restore the tokens by hand (INV-05); check each against
  `.gsd/pre-rewrite-backup.bundle` and reword name-free if the sentence
  reads wrong.  The same artifact class may exist elsewhere in docs/ or
  docstrings; do not sweep for it in this milestone.

## 24. Per-person family graph rendering cost at ~200-person scale; skip-toggle decision (M007/S01 T04; re-measured on the M008 SVG contract; re-measured again after M009's measured label-clearance repaint; M011/S01 T05 adds the measured warm re-export skip record; M039/S02 adds the measured stress-family fan-out record)

**2026-11-09 update: the CLI no longer pays this cost at all.** The review
export's graphs step is opt-in (`export_review(..., review_graphs_dir=...)`);
the CLI now passes `None`, so a normal run writes no `<base>_review_graphs/`
directory. The explorer renders a person's family SVG on demand from the
review index (`review_graph_render.py`, same deterministic matplotlib body),
caches it in memory for the session, and writes nothing to the export. A
review session therefore pays the per-sheet cost only for people actually
opened. Everything below remains the measured history of the old
export-time store and the still-supported explicit path; the `--no-review-graphs`
toggle question is moot for the CLI, and the parallel-render draft
(`docs/milestone-draft-parallel-svg-render.md`) is superseded by this
on-demand design.


**M039 update (2026-11-09, M039/S02 T01+T02): the collision model now measures
staggered sub-rows, and the fan-out path's cost and overlap-free guarantee are
recorded at the battery's synthetic stress scale.**  M039/S01 taught dense
same-generation rows to fan out onto measured, deterministic vertical sub-rows
only when the painted collision reaches the `_LABEL_SCALE_MAX` ceiling (D138 --
a measured-collision trigger, never a fixed member count).  S02 closed two gaps
around that path.

*Collision model (T01).*  `_name_collision_scale` no longer reads "different
row" off disjoint painted y extents (`min(box_i.y1) >= max(box_j.y0) => skip`).
A fanned sub-row sits half a layout row below its base row, and a collapsed or
dropped stagger can leave two name boxes disjoint by a pixel or two while their
centers are still horizontally on top of each other.  A pair is now skipped
only on a MEASURED vertical clearance >= the same `_LABEL_GAP_PX` (6 px)
breathing pad the horizontal rule uses; same-row and near-graze sub-row pairs
are both measured on the existing `(w_i + w_j)/2 + 6 px` horizontal rule.
Measured on the real painted geometry: on a collapsed 18-sibling stagger the
battery counts 15 graze pairs (0 < vertical gap < 6 px with overlapping x); the
old row shortcut scored that sheet 1.0000 (clear) while the measured rule
scores 1.2806 (collision).  The two red/green tests in
`tests/test_person_graph_render.py` pin both directions, and the skip remains
pure geometry over the real rendered extents, so the byte-determinism contract
is unchanged.

*Stress-scale cost (T02).*  `scripts/measure_review_graphs_cost.py
--stress-fixtures` measures the SAME synthetic dense fixtures the M039 battery
pins (imported from `tests/test_person_graph_render.py` rather than re-created)
through the real public renderers (`render_person_svg` and the matplotlib body
of `render_person_png`; no `dot` binary is present, so the PNG path is
matplotlib).  Repeats=3, measured 2026-11-09 on CPython 3.12.3 / matplotlib
3.11.2 (gsd_exec fe623abd; a second run landed in the same bands -- siblings
1.27-1.32 s, children 1.05-1.18 s, control 0.32-0.36 s -- while the counts and
zeros were identical in both):

    fixture           nodes  pairs  name ovl  circle ovl  svg mean/ms  svg max/ms  png mean/ms  svg bytes
    dense-siblings      21    210         0           0       1320.0      1392.1       1637.9     86,203
    dense-children      22    231         0           0       1176.2      1236.6       1364.9     67,832
    small-control        9     36         0           0        362.2       438.6        379.8     27,462

*Overlap-free guarantee.*  Every measured pair of painted name boxes is
disjoint -- 0 overlaps over 210 / 231 / 36 pairs -- and no two node circles
touch (0), on both stress shapes.  The SVG renders of the same family are
byte-identical on every repeat, so determinism holds through the fan-out (also
pinned by `test_dense_rows_render_byte_deterministically`).  The painted bands
confirm the fan-out is real: dense-siblings paints its middle row on 2
sub-rows, dense-children paints the bottom row on 2, and the 9-node control
below the ceiling stays on one band per generational row.

*Does the stress cost trip the revisit threshold?  Recorded, not silently
accepted.*  These sheets cost ~1.2-1.3 s SVG and ~1.4-1.6 s PNG per sheet --
about 11-12x the ~108 ms mean of the fresh 189-sheet store run measured the
same day -- and they sit well above this section's ~150 ms per-person revisit
trigger.  That trigger is about a normal sheet: the stress sheets are
deliberately pathological 32-inch sheets with 21-22 nodes, past the 1-15 node
sheet contract, and they exist only where the measured collision trigger (D138)
demands a fan-out.  The 9-node control below the ceiling costs ~0.36 s with one
painted band per row, and the normal 189-sheet store mean is 107.9 ms (below
150 ms), so ordinary output does not trip the trigger.  If a real corpus ever
contains stress-scale families, its cost is now on record here: those sheets
would pay ~1.2 s each instead of the ~108 ms baseline, and the trigger's honest
reading is per-fanned-sheet cost, not a switch to a different code path.

*Fresh store baseline the same day (M039 code).*  A `--people 200` run measured
189 present / 10 absent, mean 107.9 ms/SVG, max 448.8 ms, total 20.43 s,
1,937,205 disk bytes; the warm re-export pass made 0 render calls with
unchanged=189 in 0.06 s (gsd_exec de5737b6).  The earlier M011 record on this
machine was 18.33 s / 96.7 ms / 1,903,216 bytes; the difference is machine/venv
state (matplotlib 3.11.2 here vs the 3.6.3 recorded then), not M039 -- M039
touches only sheets that fan out, and none of the 189 normal families do.  At
20.43 s the no-toggle decision still stands (<= 30 s), with the narrower
headroom recorded rather than smoothed over.  The 10x extrapolation moves with
the fresh mean: ~107.9 ms x ~2 000 ~= 216 s, still above the revisit threshold
exactly as the earlier ~181 s was; the real-corpus replay remains the owed
operator step stated below.

**M011 update (2026-10-12, M011/S01 T05): the warm re-export skip is measured; the
no-toggle decision stands for first exports.**  M011/S01 landed the content-hash render
skip (D082): a family SVG re-renders only when a sha256 of that family's flat graph
content (subject id, node ids, node attrs, edge attrs, edges in render order) differs
from the hash recorded in the store's `_content_hashes.json` sidecar; the export summary
gains the additive `graphs_rendered` / `graphs_unchanged` keys; and the per-person
families come from ONE shared `relationships()` pass (T02's `_ImmediateFamilyIndex`)
instead of a whole-graph walk per render.  `scripts/measure_review_graphs_cost.py` now
reports this as a two-pass record (the real `export_review` into the same temp store
twice -- fresh full render, then re-export -- with the per-person render seam wrapped in
the script's call-through counting/timing proxy).  Measured at `--people 200` on the
system python3 (CPython 3.12.3, matplotlib 3.6.3, Linux 6.17.0-42-generic; the same
machine as every earlier entry in this section):

    pass  present  absent  render calls  unchanged  wall s
    1     189      10      189           0          18.33 s   (mean 96.7 ms, max 411.8 ms, 1,903,216 disk bytes incl. sidecar)
    2     189      10      0             189        0.02 s    (speedup 1015x)

*Regression record (first pass vs the 17.11 s M009-era baseline).*  A second run the
same day landed at 19.26 s, and the M009-era code itself -- the exact `2e82ee5` commit
whose run recorded the 17.11 s baseline on 2026-10-08 -- run TODAY on this machine
measures 18.12 s (mean 95.8 ms/SVG).  Today's old-code (18.12 s) and new-code
(18.33 s / 19.26 s) numbers overlap completely, so the M011 index+hash work introduced
no first-export slowdown (it costs microseconds against ~189 x ~95 ms matplotlib draws);
the gap to the Oct-8 figure is machine-state drift, not code: on today's machine old AND
new code write byte-identical SVG stores (1,888,168 SVG bytes both; + the 15,048-byte
sidecar = the recorded 1,903,216 disk bytes), and the label-stretch diagnostic shows the
SAME 108/189 stretched sheets at slightly smaller factors (today 1.126-1.305 mean 1.260
vs M009's measured 1.150-1.332 mean 1.287) -- the machine's font metrics moved a little
since Oct 8; sheet sizes and timings moved with them.  Byte-reproducibility remains a
within-machine-state property (today's three runs wrote identical byte totals; the M009
cross-day hash above was the same property at that day's machine state).

*Skip record (what the skip buys on a re-export).*  Pass 2 into the SAME store makes
**0 render calls** and reports `unchanged=189` / `rendered=0` from the summary's
`graphs_rendered` / `graphs_unchanged` keys in **0.02 s**, in both recorded runs -- a
warm re-export of an unchanged ~200-person store pays the index rebuild, the per-family
content hashes, and JSON writing only (~1000x less wall than the full render; every
`P<n>.svg`, the review index, and the sidecar stay byte-identical, pinned in
`tests/test_review_export.py`).

*Toggle-decision context, updated honestly.*  The 30 s revisit threshold was about a
`--no-review-graphs` opt-out that would DROP store content.  The M011 skip addresses the
warm re-run cost WITHOUT dropping any store content, so the no-toggle decision STANDS
for first exports (18.33 s ≤ 30 s, unchanged rule); the skip is not a substitute for that
revisit trigger -- a first-export slowdown still trips the same record-and-revisit path.

*Owed operator step (restated).*  Measure the REAL store's warm re-export pass with the
same script shape (main checkout; the worktree cannot reach the gitignored
`.odessa_cache`): warm the store with the section-23 cache replay
(`scripts/reexport_cache_only.py` detached-dispatch + poll), then re-export into the SAME
store -- `odessa-tool ... --review-only` (M011/S01 T04 landed the first-class flag) --
and record the rendered/unchanged breakdown plus wall time from the
"Wrote review graphs (N present, N absent, N rendered, N unchanged)" log line (or
`<base>_review.json`'s `graphs_rendered` / `graphs_unchanged` keys) in this section.

**M009 update (2026-10-08, M009/S01 T02): same-row nodes now sit as far apart as their
painted name labels measure.** `tests/test_person_graph_render.py`'s battery caught
long same-row names overlapping at the unit slot grid, and M009/S01 T01 repaired the
renderer, not the tests: `odessa_tool/graph_export.py` paints the sheet at the unit
slots, measures the painted name-label collisions on the real renderer
(`_name_collision_scale` -- any two same-row painted name boxes must sit
(width_i + width_j)/2 + 6 px apart center to center), and -- only when a pair would
overlap -- repaints ONCE with the x slots and the figure width both scaled by the
measured factor (capped at `_LABEL_SCALE_MAX = 4.0`). Families that already fit render
exactly as before, and the same family always stretches to the same sheet.  Re-measured
with the real SVG renderer through that pass on the same synthetic 200-person graph
(`scripts/measure_review_graphs_cost.py --people 200`):

    people  present  absent  mean ms/SVG  max ms/SVG  total wall s  disk bytes
    199       189      10      90.5 ms     380.5 ms      17.11 s      1,922,157

The label-clearance repaint cost is measured, not estimated: on this graph the synthetic
names are wide uniform tokens ("Given0000 Surname0000"), and 108 of the 189 rendered
sheets stretched (57%; measured factors 1.150-1.332, mean 1.287), moving the M008 SVG
numbers from 14.08 s / 74.4 ms mean per SVG to 17.11 s / 90.5 ms (+~22%). Real surnames
are often shorter, so a real corpus pays less; the stretch itself is bounded by
`_LABEL_SCALE_MAX`.
Byte-reproducibility still holds straight through the measured pass: exporting the same
synthetic 200-person store twice, and again in a second process, produced identical
bytes each time (sha256 `ad7170…a89c16` over all 189 SVGs across every run) -- the measured
factor reads only the painted labels' own font metrics, and the svg element ids stay
salted fixed (`svg.hashsalt`), no date, no RNG anywhere.
The toggle decision restates on the M009 numbers: **17.11 s ≤ 30 s → still no skip
toggle needed** at ~200-person scale.  The 10x extrapolation is now ~90.5 ms x
~2 000 ≈ 181 s -- above the revisit threshold, exactly as the M008 SVG-era ~149 s and
the PNG-era ~95 s already were; the real-corpus replay (the owed operator step below)
settles it with measured numbers.

**M008 update (2026-10-08, M008/S01 T03/T06): the graphs step renders SVG now.**
The per-person store is `P<n>.svg` — a deterministic generational layout (parents on
the top row, the person alone centered with siblings flanking, the spouse heading the
children's row below; no RNG anywhere, the store is byte-reproducible) with every node
a live hyperlink to that person's explorer page (the explorer inlines the SVG so the
per-node anchors are clickable; the whole-tree dot/PNG export paths are untouched).
The Graphviz-first chain and `render_person_png` are retired from the per-person step
(`render_person_png` stays in `graph_export.py` with its contract tests but has no
production caller), and pre-M008 `P<n>.png` stores keep serving as static images.
Re-measured with the real SVG renderer on the same synthetic 200-person graph
(`scripts/measure_review_graphs_cost.py --people 200`, matplotlib SVG path):

    people  present  absent  mean ms/SVG  max ms/SVG  total wall s  disk bytes
    199       189      10      74.4 ms     294.8 ms      14.08 s      1,885,107

Per-node artists (one `<a>` + node glyph + `<text>` label per person, instead of one
node collection) and the selectable-text `svg.fonttype: none` choice cost ~5 s over
the PNG-era 8.99 s at the same scale, and the vector store is ~4x smaller on disk.
The toggle decision restates on the SVG numbers: **14.08 s ≤ 30 s → still no skip
toggle needed** at ~200-person scale.  The 10x extrapolation is now ~74.4 ms x
~2 000 ≈ 149 s — above the revisit threshold, exactly as the PNG-era ~95 s already
was; the real-corpus replay (the owed operator step below) settles it with measured
numbers.

**PNG-era measurement (2026-10-06, `scripts/measure_review_graphs_cost.py --people 200`;
superseded by the SVG re-measure above, kept as the decision's history).**
A deterministic synthetic graph of 199 people (28 three-generation family units of 7 people
each + 10 isolated people; no real names, INV-05) was exported with `export_review` with
`review_graphs_dir` enabled.  `render_person_png` was instrumented with a call-through timing
proxy.  The matplotlib-fallback path was forced by suppressing the `dot` binary (`shutil.which`
patched to return `None` for `"dot"`), matching the pip-guaranteed path after T03's matplotlib
base-dependency promotion (D062; the worktree has no dot binary, making it the exact environment
`pip install -e .` delivers).

**Measured numbers (matplotlib-fallback path, forced, no dot binary):**

    people  present  absent  mean ms/PNG  max ms/PNG  total wall s  disk bytes
    199       189      10      47.5 ms     343.5 ms      8.99 s       7,854,254

- **present** = people with at least one relationship edge → render called.
- **absent** = isolated people with no family edges → honest index entry, no render.
- **mean** and **max** are wall-clock milliseconds per `render_person_png` call.
- **total** is the full graphs-step wall time (all renders + index writing).
- **disk** is total PNG store bytes under `<base>_review_graphs/`.

Per-person cost: ~47.5 ms/person → 10× corpus (~2 000 people) extrapolates to ~95 s on the
matplotlib-fallback path at this machine's matplotlib / display-list overhead.

**Toggle decision, derived from the numbers.**
Threshold: total graphs-step wall time at ~200-person scale ≤ ~30 s (well under a live
crawl's own minutes-long runtime; a cache replay pays it once per export).

Measured total: **8.99 s ≤ 30 s** → **no skip toggle is needed** at current scale.
No `--no-review-graphs` flag or `CrawlConfig` boolean is added.

**Revisit threshold:** if a real corpus replay (see owed operator step below) shows total
wall time > 30 s, or if the per-person cost rises above ~150 ms (matplotlib regression,
larger graph, slower machine), add the minimal skip toggle at that point:
`CrawlConfig.review_graphs` boolean + `--no-review-graphs` CLI flag + README flag-table row +
a pin that the flag reaches the config and the export.  That work belongs in a dedicated
task, not here.

**Linear cost per person (for future extrapolation):** ~47.5 ms × N people total wall time,
plus a small constant for index writing.  A 10× corpus (~2 000 people) would take ~95 s on
the same path — above the revisit threshold; the toggle decision would be revisited then.

**Owed operator step (not fabricated as done).**  The worktree cannot reach the gitignored
`.odessa_cache`, so the warm-cache replay measurement (main checkout;
`scripts/reexport_cache_only.py` detached-dispatch + poll per the section-23 runbook, then
inspect the graphs-step cost on the real ~200-person export — the SVG graphs step since
M008/S01) is the OWED OPERATOR step.  Record the real numbers in this section after the
replay completes.  Exact command shape:

```bash
python scripts/reexport_cache_only.py --given <G> --surname <S> \
  --contact <contact> --max-tree-search-depth 2 --max-generations 5 \
  --max-requests 5000 \
  --output-dir odessa_results --cache-dir .odessa_cache
# After the export completes, record the SVG graphs-step wall time from the
# run log or by checking the <base>_review_graphs/ directory (P<n>.svg files)
# size and comparing with the present/absent counts in <base>_review.json.
```

The offline measurement (this section) replaces the ~60-second naive 200-person extrapolation
from the prior spot context (exec run 9f7a24e2, wall_ms=299 for one fixture PNG).  The real
per-call mean (47.5 ms) is consistent with the spot value; the decision is now derived from
the measured total (8.99 s), not assumed.

## 25. Record-context identity resolution (M010/S01): three landed mechanisms, four deliberate residuals, and the operator-owned real-corpus acceptance (2026-10-09, M010/S01 T04)

**What landed (D074's three mechanisms, zero regressions offline).**  Every
person mention in a record now resolves its identity against the birth data
the same record states for that name, at all five of the crawl's identity
choke points, over the existing identity machinery (no new comparison
predicates, INV-02 untouched): (1) a per-document record-context birth-data
map built from all labeled rows (family-sheet blocks across the page,
birth-kind register rows), attached identity-resolution-only to every
mention that lacks its own birth data and never merged as a person
attribute; (2) a degenerate same-name parent-child split — when a
parent-child fact's two sides resolve to one node, the child side mints the
machinery's existing `distinct-from-{id}` suffix instead of merging an
infant's death data into the same-named adult; (3) register record-kind
honesty — the kind comes from a register's own leading lines, death-kind
rows state their dates as death data (never birth data), and
undecidable/disagreeing/multi-section documents refuse with logged reason
codes.  Both named defect shapes are reproduced offline by synthetic
batteries (the three-same-named-men register page splitting into three
identities with remark-level joins landing on the record-stated man;
the infant-death-row case leaving the adult unpoisoned and his recorded
marriage passing the chronology gate), and the full offline suite at
closeout reads 1088 passed, 3 skipped, 1 xfailed in 47.69 s — identical to
the pre-T04 count, i.e. zero pins flipped beyond the ones each task
documents (T01: the extraction golden regenerated for the new context
fields whose diff adds only null context fields plus the memoization pins
for the new parse calls; T02: none; T03: the memoization one-parse pin,
n hits + 1 miss).

**Residual (a) — the ambiguous-context class stays conservative.**  A
record that states two-or-more *distinct* canonical birth-data values for a
name (after same-sheet collision exclusion) propagates **nothing**: every
mention of that name that lacks its own birth data keeps the exact pre-M010
default routing.  This is deliberately not flipped to a split: the
ambiguous case cannot tell which of the two values is the mention's man,
and a forced guess risks re-routing joins the reviewer previously marked
correct — the one regression class this milestone must not create (its
count is the review harness's `regressions` counter, pinned at 0 in every
battery).  Pinned offline by
`tests/test_record_context_identity.py::test_two_plus_distinct_cross_block_values_propagate_nothing`
and `...::test_two_places_for_one_name_propagate_nothing`.  Revisit trigger:
only if the operator's re-review (below) shows a wrong default-routing
verdict whose record demonstrably stated the two-plus values — a measured
finding, not the expected outcome.

**Residual (b) — the distinct-from fragment cost (the M004/S02 lesson,
section 18).**  The degenerate split's `distinct-from-{parent_id}` suffix
is deliberately **non-canonical across documents**: each document that
repeats the split child's mention can mint a fresh fragment node, and a
data-less split variant can never be a positive-agreement rejoin target
(both pinned in
`tests/test_same_name_parent_child_split.py::test_distinct_from_suffix_behaves_like_any_other_identity_suffix`
and the third-conflicting-man rejoin pin).  The canonical-suffix reuse holds
only within canonicalization of the same distinct-from string, so the split
identity dedupes inside one identity index but not across separately minted
fragments.  This is the accepted over-split trade, same shape as section
18's measured fragment history: split-distinctness warnings remain the
review surface, and human merges happen in Gramps (INV-02's own rationale —
silently merging two real people is the unforgivable error).  Counting the
real fragments minted is part of the owed operator re-review below.

**Residual (c) — the multi-section compilation refusal (survey-faithful).**
The `snebgb-d`-shaped file (a births section and a deaths section in one
file, same column count, near-identical header text, different row
semantics — 1 of the survey's 2 multi-header files in 382 documents) emits
**nothing** under the new kind rules: one column geometry cannot carry two
sections' row semantics, so the second section's dates would ride whichever
slot the first section established — exactly the mislabeled-poison class
this milestone closes.  The refusal follows the survey's own cost
statement: deriving the kind and bailing out "costs 4 of the 49 documents
and buys immunity" — the three `Film NN - a Koblenz Extraction`
documents refuse kind-undecidable, the births+deaths compilation refuses
multi-section (or kind-undecidable when its leading lines name both event
classes; the codes are checked in order, and every refusal logs its reason
in the per-document DEBUG line).  Pinned by
`tests/test_registers_death_kind.py::test_multi_section_document_refuses_and_logs`,
`...::test_kind_undecidable_document_refuses_and_logs`, and
`...::test_refusal_reason_codes_match_the_vocabulary_strings`.  The natural
future increment is a **per-section parse**: split the document at the
second Father+Mother header line and parse each section under its own kind
— worth doing only if the operator's re-export shows the refused documents
carrying people whose families the reviewed corpus loses.

**Residual (d) — death dates stopped masquerading as birth data (intended
behavior change).**  Before M010/T03, every register row's date column
landed in the birth slots regardless of the document's kind — the
plan-time probe of a synthetic aligned death register emitted
`PersonFact birth_year='14 Feb 1921'` — so a death register poisoned its
same-named people's chronology.  Now death-kind rows state
`death_year`/`death_place`, feed no birth data to the record-context map,
and carry no child birth data in their parent-child facts.  **New exports
differ from old ones for death-kind documents by design**: previously
wrong birth years disappear, and any family edge a reviewer approved under
the old poisoning may now change shape (the infant's edge stays, as a
distinct child; the adult's poisoned attributes clear).  This is not a
regression even when the harness counts movement on old verdicts — the
old emission was the defect.  The death-kind battery's reproductions pin
the exact before/after shape.

**Operator acceptance: the real-corpus re-export and re-review is an owed
operator step, never claimed here.**  The slice's honesty contract
(recorded as operator steps at the main checkout, never fabricated)
follows the finding-23 runbook: this isolated worktree has no warm
`.odessa_cache` symlink and no `<base>_review_verdicts.jsonl` verdict
sidecar (both gitignored operator state only the main checkout holds), so
no real-corpus claim is possible from here and none is made.  The owed
steps (owner: Hans, at the main checkout, after this milestone merges):

- *(operator step, owner: Hans)*  With M010 merged into the main checkout,
  run the warm-cache re-export of the reviewed export's exact shape (one
  command; zero live requests expected, confirmed by the runner's own
  live-line count):
  ```bash
  python scripts/reexport_cache_only.py --given <G> --surname <S> \
    --contact <contact> --max-tree-search-depth 2 --max-generations 5 \
    --max-requests 5000 \
    --output-dir odessa_results --cache-dir .odessa_cache
  ```
- *(operator step, owner: Hans)*  In the review explorer, re-review the two
  known defect clusters and record the outcome in this section.  The
  cluster identities are stated name-free here (section 21's INV-05 rule;
  the gitignored M010 roadmap and the task plan name them): (i) the
  three-same-named-men register page whose remark-level marriage and
  children joins previously landed on the wrong man — section 21's largest
  incorrect-verdict cluster (15 of 22 wrong verdicts measured); (ii) the
  infant-death-row poisoning case whose adult's recorded marriage the
  chronology gate previously refused.  Acceptance: previously-incorrect
  marriage/children joins land on the identity the record's own rows
  state; the adult's marriage fact becomes correct instead of
  still-rejected; any new split warnings for the same people are the
  accepted over-split trade (residual (b), merge in Gramps).
- *(operator step, owner: Hans)*  Run the review harness against the fresh
  export with the 2026-09-22 verdict sidecar staged next to it (per
  section 23's staging note) and record the before/after counts here —
  the incorrect/missing counts must demonstrably drop versus section 21's
  25 incorrect / 3 recall baseline, with the harness's `regressions`
  count at 0 on the 84 previously-correct verdicts:
  ```bash
  odessa-tool review-harness --json <fresh>_review.json
  ```
  Also record here the residual frequencies only a real corpus shows:
  how many ambiguous-context records kept default routing (residual (a)),
  how many distinct-from fragments the split minted (residual (b)), and
  which documents the kind rules refused (residual (c)) plus how many
  death-kind rows changed slots (residual (d)).

## 26. Stated-year corroboration vote for disagreed birth years (D075, M010/S02): the vote, its boundaries, three residuals, and the operator-owned real-corpus acceptance (2026-10-09, M010/S02 T01+T02)

**What landed (D075, zero neighbor-battery edits).**  When documents
disagree on a stated year for one person -- still inside
`CONFLICTING_YEAR_GAP_THRESHOLD`, so `_describe_conflict` never flags
them as two people -- the merge settles the field by a corroboration
vote inside the existing plurality machinery
(`PersonGraph._apply_date_plurality`; same name, signature, callers, and
tally structure as M006 gave it).  Values group by the year they state
using the machinery's own `_extract_year` -- equality only, no edit
distance, no new comparison predicate, INV-02 untouched -- and each
year's vote is the union of the distinct `document_url`s that stated it
in any shape, with the same anonymous-1 floor per value as the per-value
tally.  A challenger year with strictly more sources than the incumbent
year's swaps in the vote-tipper's statement and citation: the recorded
`FactSource` is the document whose merge tipped the vote (R016
winner-record rule, unchanged -- not the fullest shape).  The per-field
disagreement note becomes the review surface the demo asked for: it
keeps the `Sources disagree on ...` prefix and its `Verify against the
source documents.` tail, lists every cited value with its per-value
document count AND names every citing document URL, and orders entries
by descending year corroboration -- so the agreeing source cluster a
reviewer must judge (D075's motive: a unanimous-but-wrong cluster must
be catchable by review) is visible on all three surfaces -- the review
explorer, the review harness's identity-note class
(`review_replay.parse_warning_note` still returns `KIND_IDENTITY_NOTE`
on the longer format; the harness's `startswith("Sources disagree on")`
classification is untouched), and the GEDCOM `NOTE` (round-trip-pinned
through python-gedcom, because the URL-bearing note CONC-chunks at 200
chars and a raw-line grep would read only the first chunk).

**Boundary 1 -- the same-year path is byte-for-byte.**  When the
incumbent and the challenger state the SAME year (or a shape from which
no year is readable), the M006 per-value plurality policy runs exactly
as before: same raw-string counts, same anonymous-1 floor, same verdict
phrases, same reviewed note format with no document names.  Pinned
byte-for-byte by
`tests/test_corroboration_vote.py::test_same_year_day_disagreement_keeps_the_m006_per_value_note`.

**Boundary 2 -- far-year conflicts never vote.**  `_describe_conflict`'s
split gate still runs before any voting (gate order unchanged in
`merge_person_attrs`): years further apart than
`CONFLICTING_YEAR_GAP_THRESHOLD` keep the conflicting-note split-flagging
path whatever shapes they take.  Pinned by
`...::test_far_year_shape_variants_never_vote` (both "1950" and
"1 Jan 1950" against a "1906" incumbent stay on the conflict path with no
"Sources disagree" note at all).

**Boundary 3 -- the identity machinery is untouched.**  The vote is a
merge-layer decision only: it never splits or rejoins -- one node, no
`Identity kept distinct` note (INV-02/INV-03) -- and
`resolve_identity_suffix`, `subject_visit_conflict`, `_describe_conflict`,
`_date_refines`, `_canonical_identity_suffix`, the `_date_tallies`
structure, place handling, and every caller are untouched.  S01's
record-context fields feed `resolve_identity_suffix` only; every merge
call site in `crawl.py` (person_facts loop, subject row, parent-fact
sides, relatives loop) already carries `FactSource` provenance, and the
end-to-end battery proves the vote fires through the real orchestrator
across those sites.

**Residual (a) -- the 1-v-1 tie keeps the first-stated year.**  D075's
majority clause covers only 2+ sources vs 1: two documents disagreeing
one-on-one keep the first-stated year (pinned by
`...::test_one_v_one_year_tie_keeps_the_first_stated_year`), and a
2-v-2 tie keeps the incumbent without oscillating (pinned).
A reviewer who needs the other year judges the named-note cluster by
hand -- that is the policy's honest floor, not a bug.

**Residual (b) -- the stored statement is the vote-tipper's shape.**  The
winner's stored VALUE is the tipping merge's statement (the bare tipper
'1908' replaces, not the other document's fuller '18 Jan 1908'), because
the vote chooses a year and attribution honestly follows the tipping
citation (R016).  A fuller same-year statement upgrades the stored shape
only afterwards, through the pre-existing same-year refine path
(`_date_refines`) -- the documented residual, exercised by the refine
pins already committed in `tests/test_graph.py`.

**Residual (c) -- the same-year note still names no documents.**  The
same-year per-value note keeps its reviewed M006 format: source counts
only, no document URLs, even when the shape-split came from multiple
sheets.  Whether same-year notes should also gain the named-document
treatment is an open decision, deliberately not taken alongside D075 (a
format change there would edit a note the operator has already reviewed
and accepted).

**Offline proof.**  T01's graph-layer battery (13 tests in
`tests/test_corroboration_vote.py`: the recorded 1906-vs-1908 shape
(stated name-free here per section 21's INV-05 rule -- `open_problem.md`
carries the real row and the name, untracked), the R016 tipper-citation
record, note content/ordering, the same-year and far-year boundary pins,
arrival-order independence, distinct-url semantics, the never-splits
pin, and the `KIND_IDENTITY_NOTE` parse pin) plus T02's end-to-end
battery through the real `crawl.run_crawl` stub protocol and a
python-gedcom round-trip (`test_corroboration_vote.py::test_corroboration_vote_survives_the_real_crawl_and_reaches_the_gedcom`:
one wife node, her birth a 1908 statement with the tipper's
`FactSource`, all three document URLs in the note, `KIND_IDENTITY_NOTE`,
the reassembled GEDCOM `NOTE` equal to the graph note, `2 DATE 1908` in
the export).  The targeted neighbor batteries
(`test_graph.py`, `test_review_replay.py`,
`test_date_conflict_disposition.py`, `test_crawl_identity_conflict.py`,
`test_review_harness.py`) all pass with ZERO edits -- they are the pin
inventory.  Full offline suite at closeout: 1102 passed, 3 skipped, 1
xfailed (T01's pre-T02 baseline read 1101 passed; the delta is the e2e
test itself).

**Operator acceptance: the real-corpus re-export and re-review is an owed
operator step, never claimed here.**  The recorded 1906-vs-1908
birth-year cluster (recorded only in `open_problem.md`, untracked;
name-free here per section 21's INV-05 rule) lives in the warm
`.odessa_cache` and the `<base>_review_verdicts.jsonl` verdict sidecar --
both gitignored operator state only the main checkout holds.  This
isolated worktree holds neither, so no real-corpus claim is possible
from here and none is made.  The owed steps (owner: Hans, at the main
checkout, after M010 merges), mirroring section 25's runbook:

- *(operator step, owner: Hans)*  Run the warm-cache re-export of the
  reviewed export's exact shape (zero live requests expected, confirmed
  by the runner's own live-line count):
  ```bash
  python scripts/reexport_cache_only.py --given <G> --surname <S> \
    --contact <contact> --max-tree-search-depth 2 --max-generations 5 \
    --max-requests 5000 \
    --output-dir odessa_results --cache-dir .odessa_cache
  ```
- *(operator step, owner: Hans)*  In the review explorer, confirm the
  recorded 1906-vs-1908 cluster now resolves to the corroborated
  majority: the year the two-plus-document cluster states wins the
  field, the first-stated outlier is recorded as the disagreement, and
  the per-field note names every citing document so the cluster is
  judgeable -- including if the whole cluster agrees but is wrong.
- *(operator step, owner: Hans)*  Run the review harness against the
  fresh export with the 2026-09-22 verdict sidecar staged next to it
  (per section 23's staging note) and record the counts here, with the
  harness's `regressions` count at 0 on the previously-correct verdicts:
  ```bash
  odessa-tool review-harness --json <fresh>_review.json
  ```
  Acceptance: the recorded cluster's verdict flips incorrect-to-correct
  (or stays correct with the named-note review surface visible), and no
  previously-correct verdict moves -- as with sections 21 through 25,
  the fix must pay for itself in the recorded review session, not in
  this worktree's synthetic scenarios.

## 27. Recall seeding closes the recall loop through the crawl, but the loop's completion signal stays the reviewer's clear (D076, M010/S03 T02+T03)

**What landed (D076).**  A re-run whose `--output-dir` holds a live
`<base>_review_verdicts.jsonl` for the SAME root -- found via the
canonical sibling-of-the-index rule
(`review_verdicts.store_path_for_index` on the run's own
`CrawlConfig.export_base_name`; base-scoped, never a directory glob,
MEM254) -- seeds every live, full-named, person-kind missing-person
recall as a depth-0 direct search subject before any request is spent.
Seeds are keyed and searched by the reviewer's filed name (stripped),
deduped by canonical `person_identity_key` (first filed wins), roots
excluded (MEM256/pattern P009); each seed-created person carries a
provenance note naming the recall's fact_id, never the comment
(INV-05); fact-kind reports and one-part names are skipped with one
logged line each; the sidecar is only read (`recalls()`) and stays
byte-identical after the run; no sidecar -- or another root's sidecar in
the same dir -- leaves the crawl byte-identical to before (zero seeds,
zero log noise).  `search_order.py`, both crawl bounds and the INV-04
soft budget are untouched: a seed behaves like a second root for bounds
purposes, an interrupted seed finishes its own search, and seeds
classify unconnected until documents weld them to the root's component
(existing pop-time re-promotion).  See section 30: as of D090 the seed's
enqueue depth is the tree-search-depth bound -- a terminal seed.  Proven
offline through the real
`cli.main` in `tests/test_crawl_recall_seeding_e2e.py`: run 1 writes
the review index, a recall is filed with `VerdictStore.for_index`, run
2 searches the recalled name and the regenerated index carries the
person with facts plus the seed note.

**The deliberately-open part -- the loop's completion signal is the
reviewer, not the tool.**  The re-crawl route's closure is export
presence + the workbench person page.  The harness's `now_found` stays
a same-corpus replay answer (finding 20a's scoping, unchanged): it
replays the stored documents of the export the sidecar belongs to, so
a seeded person the NEW export carries answers `already in this
export` -- whether that person is found-with-facts or
searched-but-bare -- and the person page's extracted facts plus the
seed note (`Directly searched: a live review missing-person recall
(<fact_id>) ...`) are the human surface a reviewer judges on.  Nothing
automatically retires a recall the seed route went looking for: the
loop's completion signal is the reviewer clearing each report they
consider answered in the explorer (finding 20a's manual measurement
posture, now with an automated search leg feeding it).

**Cost note.**  A seed costs 2 requests per category per subject, like
any subject: 17 recalled people on a cold cache with all 16 categories
is 500+ requests, so scope `--categories` or raise `--max-requests` for
the follow-up run; a warm-cache re-run makes every previously searched
person free, so the fresh budget goes to the recalled names.  The
cache-only replay interplay is documented in
`scripts/reexport_cache_only.py`'s docstring: a recalled name was never
searched before and misses the warm cache -- the default `--on-miss
abort` fails loudly before any live request, `--on-miss empty404`
completes degraded and the miss count must be reported with the export.
The real reviewed exports' missing-person follow-up run stays operator
work at the main checkout (the slice's live proof level), never
fabricated offline; the reviewed families are named in the operator-owned
gitignored `.odessa_results/` indexes and sidecars only, so this finding
stays name-free like sections 10 and 21.

## 28. Cache read-path memo (D084, M011/S03): repeated cache-key hits re-parse nothing, with the per-run mechanism stated honestly and the real-corpus warm-run record still owed (2026-10-12, M011/S03 T01+T02+T03)

**What landed (D084).**  `PoliteSession._cache_read` now consults a per-run
read memo (a plain dict keyed by the v1 cache key, on the session instance)
before `cache_store.read_entry`: within one session, the second and later
get/post of the same cache key return the SAME parsed `_CachedResponse`
object -- one disk read (gzip inflate + JSON parse) per distinct cache key
per session -- while misses (absent), corrupt and malformed entries are
never memoized, so a mid-run live fetch that writes a good entry self-heals
with exactly one fresh disk read on the next hit. The three guards
(`refresh_cache` / `use_cache` / `cache_dir`) stay first and unchanged, so a
guard-disabled session never consults nor populates the memo; `get`/`post`,
the write path, the on-disk format, the v1 key formula, and the atomic-write
crash-safety are byte-identical untouched; memo hits cost no budget slot and
no delay, and `cache_hit_count` keeps its per-served-request meaning. The
memo is deliberately a per-session dict -- the same per-run-store shape as
`crawl.py`'s `document_texts` (INV-01's free re-read store) -- NOT an
`lru_cache`, so its lifetime is its bound (it dies with the session and can
never leak across runs or processes) and `tests/conftest.py`'s autouse
`clear_memos` fixture is orthogonal by construction. The contract is pinned
at two levels in `tests/test_cache_read_memo.py`: the session-unit battery
(same-object re-hits in both GET and POST shapes, exactly one
`cache_store.read_entry` call per distinct key per session, guard tests,
miss/corrupt/malformed self-heal with exact counts, budget/delay neutrality,
cross-key and cross-session isolation) and a crawl-level seeded-cache replay
proof through the REAL `site.py` path (two same-named subjects issuing
byte-identical search keys in both name orders read their keys once each;
the shared family-sheet document read once and fetched once at transport
level, the INV-01 pin; the never-cached 404 document re-read per hit;
`cache_hit_count` == served requests; seed-vs-replay graph parity).

**The measured record** (`scripts/measure_cache_read_cost.py`, offline,
deterministic, synthetic-only -- its own battery is
`tests/test_measure_cache_read_cost.py`; docstring and this section both
carry the numbers, same machine/day, MEM273/L021).  The synthetic hot entry
models the real hot band (~396KB gz / ~3.1M chars): 3,100,067 chars of
diverse numbered register rows compressed to 517,183 gz bytes (ratio 6.0x --
both sizes sit ~75x above the plan-time probe's pathological 7.2KB, and the
ratio gap to the real ~7.8x band is the synthetic rows' character entropy;
the script reports the actual gz size rather than assuming a number).  One
first disk read -- a fresh `PoliteSession` per read, 8 sessions -- cost
mean 10.9 ms (min 9.8 ms; 8 `read_entry` calls for 8 sessions).  Forty
repeated gets of the same key within one warmed session cost mean 5.4 us
per get, total 0.22 ms, with 0 `read_entry` calls -- served entirely from
the memo (`cache_hit_count` 41 for 41 served requests, 1 of them from
disk).  Arithmetic pre-memo equivalent for the 40-get pass: 40 x 10.9 ms =
435 ms; measured memo-active wall: 0.22 ms (re-hit share ~0, ~2000x on the
pass).  The memo's residency for that pass, from tracemalloc: +2.96 MiB
traced current after the populating read (the parsed response text held
once per distinct key read this run; re-hits add ~0), traced peak +9.36 MiB
including the one populating read's gzip-inflate/JSON-parse transients.

**The honest within-run mechanism statement.**  The repeated-read paths the
memo kills are exactly three: (1) same-named subjects' byte-identical
search POST keys -- `search_all_categories` searches BOTH name orders per
category, so two same-named subjects (INV-02 exists because this corpus is
full of them) re-read each other's keys from disk per subject; (2) a
document fetch that fails or returns empty text never enters
`document_texts` (only truthy texts are stored), so its key is re-read from
disk on every later hit; (3) an over-budget search restart re-reads the
person's already-tried search keys.  What the memo does NOT change:
first-read-per-key per run is inherent and unchanged -- a fresh process re-
reads each entry it touches from disk once, by design, because the memo is
per-run and dies with the session; and register documents are fetched once
per run via `document_texts` under INV-01, so their per-subject cost is
in-memory text reuse, not disk re-reads -- the M011 vision's "per-subject
re-reads of the big registers" gloss resolves to that text-reuse plus the
three enumerated disk-repeat paths, nothing more.

**Owed operator step (MEM079).**  The real-corpus warm-cache contribution
stays the operator's measurement on the main checkout -- the gitignored
`.odessa_cache` is unreachable from worktrees, so the synthetic record
above is the committed measurement surface and the real-corpus number is
never fabricated offline.  Operator, on the main checkout: warm the real
cache (a live depth-1 run, e.g. `odessa-tool --given <G> --surname <S>
--contact <contact> --categories "Bessarabian Collection"
--max-tree-search-depth 1 --max-requests 500 --yes`), then run the warm
cache-only replay (`python scripts/reexport_cache_only.py --given <G>
--surname <S> --contact <contact> --max-tree-search-depth 1 --max-requests
5000 --on-miss abort --cache-dir .odessa_cache`) and record the run's wall
against the M011 S01-era baseline, reporting it BESIDE the committed
synthetic record, never as a substitute for it.  README's "The response
cache" section documents the memo in one paragraph; the user-visible
interface gained no flag, no config field, and no on-disk state.

## 29. Search-walk pop-time classification precompute (D085, M011/S04): the per-pop classify storm is killed with the pop sequence byte-identical, the measured record, and the mutation-bump contract for future code (2026-10-12, M011/S04 T01+T02+T03)

**What landed (D085).**  Two memoizations, both keyed on lazily-updated
`PersonGraph` version counters, with zero ordering-semantics change:

* `PersonGraph.lineage()` (T01) classifies against three root-centric
  reachability sets -- pcg ancestors-of-root, pcg descendants-of-root,
  root's connected component over `self.g.to_undirected(as_view=True)` --
  rebuilt lazily by `_rebuild_lineage_sets` whenever `_topology_version`
  has moved since they were built, instead of running two `nx.has_path`
  BFS plus a full NON-VIEW `to_undirected()` deepcopy per call. The
  self-check (`person_id == root` -> `"self"`) stays FIRST (networkx sets
  exclude their source, so a root on a cycle would otherwise fall through
  to the component set), and ancestor membership is checked before
  descendant membership (the old `has_path(pcg, person_id, root)`-first
  priority, preserved under a forced pcg cycle). The `pcg.has_node(root)`
  guard stays (nx.ancestors/nx.descendants RAISE NetworkXError for a root
  outside the pcg, e.g. one reached only by spouse/sibling welds).
* `SearchQueue` (T02) memoizes resolver results per graph-identity
  version: a plain instance dict keyed by raw (given, surname), cleared
  wholesale when `graph.identity_version` changes -- the only mutation
  that can change a resolution, because new-person creation is the only
  identity-index write and its entries are write-once. Edge additions and
  re-anchoring bump only `topology_version` and deliberately leave the
  resolve memo alone.

The pop-time re-classification itself is UNCHANGED (AGENTS.md's mechanism:
the tier is never stored, re-derived at pop): D085 shares only the
computation per version. Boundaries untouched: crawl.py's enqueue gates
and eligibility, INV-04's soft budget, strategy flag semantics, TIER_ORDER,
bfs mode, append_tier re-promotion logging, the per-pop
"Searching for ... (tier: ...)" lines, and search_order.py's no-crawl-import
rule. Byte-identity is pinned two ways: T01's differential-oracle battery
(`tests/test_lineage_precompute.py`, the old per-call formula inlined as
the oracle, asserted for every person after every mutation step) and T02's
crawl-level golden-order pin (`tests/test_search_walk_golden.py` against
literals captured from PRE-S04 code on 2026-10-12, gsd_exec b2e0491f --
non-circular, and a failure there means a semantic change, never a literal
to update).

**The measured record** (`scripts/measure_search_walk_cost.py`, offline,
deterministic, synthetic-only; its battery is
`tests/test_measure_search_walk_cost.py`; the script docstring and this
section both carry the numbers, same machine/day, MEM273/L021). The
workload builds a synthetic `PersonGraph` + `SearchQueue` directly over
numbered Given#####/Surname##### tokens (INV-05; no transport, no
`.odessa_cache`) and mirrors run_crawl's loop shape: popleft (which
re-classifies everything pending) -> hit (creates + `add_relationship`
mixed parent-child/spouse-welds through the real graph API, both version
axes churning every burst) -> appends the discovered relative names; the
family shape is a binary tree from the subject's parents and children plus
spouse welds plus an isolate band (~1/13 of the pool, name-only mentions --
the INV-03 failed-check-rejects-the-edge shape); the `--queue` ceiling
(default 100, the plan's operating point) drops appends the way the real
enqueue gates' elisions bound the real walk, leaving created-never-searched
persons. Default scale (`--people 200 --queue 100`): 200 pops (queue fully
drained), pending peak 78 / mean 38.1, 8,021 classify events -- every one
of which pre-S04 would have cost the full old formula on a resolved person.
Measured post-S04 walk wall ~70 ms (same-day re-runs land ~59-70 ms);
269 lineage-set rebuilds == the schedule's interlock expectation (274 total
topology bumps -- 273 `add_relationship` bumps + the subject anchor's first
build -- with 5 absorbed into a neighboring rebuild when a same-hit later
append already paid them); rebuild wall 47.2 ms = 67% of the walk; resolve
calls 3,926 == the per-distinct-name-per-identity-version expectation
(derived in-walk from the schedule, not hand-waved); zero non-view
`to_undirected` calls in the walk (a wrapper counts any as_view-falsy
call). Pre-S04 baseline: the old formula expressed inline as code (MEM282
pattern: no toggle): unit mean 2.11 ms over 8 deterministic samples on the
final 200-person graph (deepcopy-dominated: the collateral/unconnected
branch pays the full non-view copy at 5.72 ms; ancestor/descendant samples
short-circuit at 0.02 ms), beside the plan-time calibration 3.48 ms at 179
persons (gsd_exec 7004a1b6, ~2.84 ms of it the non-view copy). Arithmetic
pre-S04 equivalent at that scale: 200 pops x 38.1 mean pending x 2.11 ms
~= 16.0 s, ~230x above the measured walk. At `--people 2000 --queue 100`:
1,814 pops (the ceiling dropped 713 appends; 182 created-never-searched
persons remain), mean pending 86.0, 159,682 classify events, measured walk ~2.57 s
with the rebuild share rising to 90%, arithmetic pre-S04 equivalent
~= 2,290 s (~890x): the win holds and widens with the graph, while the
remaining cost concentrates in the per-burst rebuilds. The honest caveat:
the synthetic walk's pending mass (mean 38 at the default scale) is smaller
than the profile's ~100-pending operating point, so the synthetic record's
16 s band sits below the profile's ~70 s projection (57.5 s cum walk
share); it is the win's order of magnitude that transfers.

**The honest remaining-cost statement.**  What the precompute killed: the
per-pop full-queue re-classification work -- per classify, two
`nx.has_path` BFS plus a full NON-VIEW `to_undirected()` deepcopy plus one
`person_identity_key` normalization; the storm (pops x pending x that
unit) is now one O(1) set membership plus one memo lookup per classify.
What remains inherent, and is the remaining wall: per-burst lineage-set
rebuilds -- two pcg traversals plus one component walk, O(V+E) each, once
per topology-changing burst (the first build per version included; the
recorded share rises 67% -> 90% at 2000-people scale for exactly this
reason) -- and one resolve normalization per distinct name per identity
version. D085 shared the computation per version; it did not (and must
not) remove the pop-time re-derivation.

**The mutation-bump contract for future code.**  Every mutation that can
change what `lineage()` returns or what a (given, surname) resolves to
must bump the matching version counter at its own mutation site:
`identity_version` at the new-person path (the only identity-index write,
write-once), `topology_version` at edge additions and root re-anchoring.
A new mutation path without a bump leaves both memos silently serving
stale answers -- the same failure class as writing a cache entry without
the cache store. Audited at M011/S04 T01/T02: the only node-creating path
is `get_or_create_person`; the edge-adding/re-anchoring paths are
`add_relationship` and `set_generation_root`; `merge_person_attrs` /
`record_marriage` / the date tallies deliberately bump nothing (no
topology, no index change, and `person_identity_key` is a pure function
of the raw name, so accumulated surname spellings cannot change
resolution). Direct mutation of `self.g` / `_parent_child_graph` /
`_identity_index` outside the public methods voids both memos silently;
keep the contract comment in `graph.py`.__init__ accurate if the mutation
sites ever change.

**Owed operator step (MEM079).**  The real-corpus warm-cache walk wall
stays the operator's measurement on the main checkout -- the gitignored
`.odessa_cache` is unreachable from worktrees, so the synthetic record
above is the committed measurement surface and the real-corpus number is
never fabricated offline. Operator, on the main checkout: warm the real
cache (a live depth-1 run, e.g. `odessa-tool --given <G> --surname <S>
--contact <contact> --categories "Bessarabian Collection"
--max-tree-search-depth 1 --max-requests 500 --yes`), then run the warm
cache-only replay (`python scripts/reexport_cache_only.py --given <G>
--surname <S> --contact <contact> --max-tree-search-depth 1 --max-requests
5000 --on-miss abort --cache-dir .odessa_cache`) and record the run's wall
against the M011 S01-era baseline, reporting it BESIDE the committed
synthetic record, never as a substitute for it.

## 30. First post-D076 re-crawl multiplies a reviewed root's relatives metric ~14x; isolated to recall seeding by a no-sidecar replay; the seed-expansion policy question is open (2026-10-12, post-M011 operator observation)

**What happened.**  One reviewed root's re-run (the export base the
sections above track; families stay in the operator-owned gitignored
`odessa_results/` only, so this section stays name-free like sections
10 and 21) finished on 2026-10-12 with 2,591 people / 4,588
relationships / 2,141 linked relatives (`_linked.ged` INDI; the TUI
"relatives" line reports the same reachability metric).  The same root
re-run daily on M008/M009-era code (2026-10-05 through the morning of
2026-10-09, i.e. before M010's seeding landed later that day) finished
consistently with 208 people / 324 relationships (~150 linked) -- 19
searched subjects, 76 cache reads, 0 live requests, identical flags
(tree search depth 1, 5 generations up, budget 5000).  Run logs:
`odessa_results/search_log_20261005_*.txt` ..
`odessa_results/search_log_20261009_085022.txt` (baseline) vs
`odessa_results/search_log_20261012_163627.txt` (seeded).

**The isolation replay (warm cache, current HEAD, exactly one
variable).**  Re-running current code into a FRESH `--output-dir`
carries no `<base>_review_verdicts.jsonl` sidecar (the sidecar is
resolved via sibling-of-the-index on the run's own export base, D076),
so the crawl runs with zero seeds: 205 people / 320 relationships / 19
searched subjects / 144 linked, 0 requests used (76 served from
cache).  That reproduces the old profile to within M010's small
identity residual (208 -> 205 people, 324 -> 320 relationships --
record-context identity + corroboration vote reshaping a few
same-name identities), and simultaneously pins M011 as
behavior-neutral on the real corpus (the same replay probe produced
both profiles).  The driver of the ~14x is therefore D076 recall
seeding alone: this root's sidecar held 17 live person-kind recalls,
deduped to 13 seedable name subjects.

**Mechanism chain.**  A seed is a depth-0 direct subject with the
root's full tree-search-depth allowance from itself (D076, section 27:
"like a second root for bounds purposes").  14 depth-0 subjects (root
+ 13 seeds) -> 105 depth-1 subjects searched (vs ~18 seed-free) ->
every searched subject's multi-family sheets emit their
subject-relative families (INV-01) and every named person is recorded
at `depth_discovered` 2 without being searched: final distribution
0:14, 1:143, 2:2434.  ~2,250 of the 2,591 exist only because the
seeds opened neighborhoods the root's own depth-1 set never reaches
(the seeds' extended in-law networks; ~170-180 recorded depth-2 names
per seed on this corpus).  The run needed only 208 live requests (145
from cache), so budget was not the limiter -- the expansion is
queue-eligibility shaped, not budget shaped.

**The open policy question.**  The recall loop's purpose is the
recalled person appearing in this export with facts for the reviewer
to judge (section 27); nothing in the loop seems to require searching
the seed's relatives.  Options discussed 2026-10-12: (A) keep D076 as
designed; (B) terminal-seed policy -- a seed is searched but
contributes no queue entries (its relatives recorded-not-searched;
likely implementable minimally, e.g. enqueueing seeds at the
tree-depth bound so their relatives land ineligible at that bound+1;
needs verification, the recall test batteries, the README paragraph,
and a decision superseding D076's second-root contract); (C) one-shot
seeding -- skip re-seeding a live recall whose filed identity already
exists in the current export from the previous run, so repeated
re-crawls don't re-expand while the recall stays uncleared; (D) no
code -- the designed completion signal is already the reviewer's
clear (section 27), and clearing answered recalls reverts the next
run toward baseline.

**Chosen (2026-10-12, decision D090 superseding D076's second-root
contract): (B) terminal seeds.**  Measured by the same one-variable
replay, sidecar present, a temporary depth-at-bound prototype (patches
the seed enqueue onto `config.max_tree_search_depth` so each relative
lands at bound+1, past the enqueue gate -- reverted after
measurement): 306 people / 525 relationships / **239 linked** / 30
searched subjects (19 baseline + 11 of the 13 seeds; 2 seeded
identities already visited), **0 live requests** (104 cache reads) --
the recalled people's outcome is identical to the second-root export
(13 of 13 present, 13 of 13 facts-bearing), at 1/8 the graph and the
baseline's order of magnitude.  **Resolution.** Landed in M012/S01
(D090 terminal seeds).

## 31. Missing-person stage-trace audit: tool, battery, and the operator-run classification of the reviewed root, completed and recorded (2026-11-02..2026-11-03, M014/S01 T01+T02+T03)

**What is landed (T01+T02).**  `scripts/audit_missing_people.py` -- a
read-only, zero-network audit that derives the missing list from the
base-scoped verdicts sidecar + the optional operator additions file,
checks presence by exact `person_identity_key` and recorded alternate
spellings (never merges, INV-02), and stamps every absent person with
exactly one verdict from the fixed 12-class vocabulary via a fixed
a..i stage trace, each stage carrying evidence or an explicit
not-evaluable reason.  It writes nothing except its own report JSON
under the configured output dir; sidecar, review index, documents
store and cache dir stay byte-identical with their mtimes (pinned);
the console table is name-free.  `--self-test` proves the trace end to
end through the real writers (synthetic fixtures only).  The battery
`tests/test_audit_missing_people.py` (26 tests, synthetic fixtures
built through the real writers) pins one classification test per
candidate miss class and the M013 malformed-sidecar degrade.  No
other file changed; the full offline suite is green beyond the
1329-passed baseline.

**What the run recorded, and how it got here.**  The real-corpus
classification (T03) is the operator-run audit at the main checkout:
the reviewed root's export base, verdicts sidecar, run logs and
`.odessa_cache` exist only there (MEM079), and the run itself is a
deliberate operator step.  On 2026-11-03 the operator ran it
against the reviewed root's current export base, and the durable
recovery record of this task validated the resulting report JSON
(schema presence, `read_only`, `zero_requests_by_construction`) and
cross-checked its name-free fields by hash-set algebra.  The
worktree-side transcription below cites ONLY those name-free
fields: NO real names and NO base name enter this tracked document
-- every recalled name's single evidence record is its
`dropped_present` row in the gitignored report.  Nothing is
silently skipped: the derived missing list proved EMPTY (zero
currently-missing persons), so the per-person P-key rows, the
escalations and the loop-integrity gaps are empty by construction,
and the recall coverage that proves the emptiness is derived rather
than asserted (run transcript, below).

**The exact operator command.**  Run AT the main checkout, from its
root -- every default path (`--cache-dir .odessa_cache`, run-logs dir
= the index's own directory, additions file, report output next to
the export) resolves relative to the invocation directory, so running
from anywhere else degrades the cache stages to explicit
not-evaluable stamps:

    cd <main checkout>
    python3 .gsd-worktrees/M014/scripts/audit_missing_people.py \
        --index odessa_results/<base>_review.json \
        --additions odessa_results/missing_persons.txt

- `<base>_review.json` is the reviewed root's current review index:
  the newest `<base>_review.json` sibling of the recorded run logs
  (`search_log_*.txt`) in that gitignored directory.  The real base
  name stays in that gitignored space (INV-05) -- it never enters
  this tracked document; if M014's S01 work is already merged there,
  the main checkout's own `python3 scripts/audit_missing_people.py`
  is equivalent.
- Zero live requests by construction: the audit constructs no HTTP
  session at all (replays hand already-stored bytes to the parser),
  so its only file write is the report JSON; if a needed document
  proves NOT to be cached, that finding is an operator-gated
  escalation (the staged-live fallback), never a self-initiated
  fetch.
- Operator's named additions beyond the sidecar go ONLY into
  `odessa_results/missing_persons.txt` (gitignored; one person per
  line, `Given Surname` or tab); a late addition needs no code change
  -- the file is read at run time.
- The console table is name-free: its rows are exactly what gets
  copied into the slots below (this run printed zero P-key rows:
  the derived list was empty).  Each listed person carries a
  P-key (`P1`, `P2`, ... in list order) that maps one-to-one with the
  report JSON's `persons` array (`audit_key` field); real names and
  evidence quotes live ONLY in that gitignored report JSON.

**Recording protocol for the slots (per-plan step 2-4).**

1. *Run transcript*: paste the command as run, the date, the counts
   (missing persons listed; verdict counts; note counts) and the
   zero-live-requests statement into *Run transcript* below.
2. *Per-person classification table*: one row per person, P-key ->
   class -> the loop-integrity reading the console prints -> the
   implicated-or-excluded staleness call. Classes come from the fixed
   vocabulary: `stale-export`; `recall-no-rerun`; `seed-never-ran`;
   `seed-ran-searched-bare`; `no-document`; `withheld-row`;
   `not-extracted`; `present-under-related-identity`; `edge-rejected`;
   `export-mechanism`; `policy-traced-escalation-flag`;
   `unclassified-evidence-gap`.
3. *Escalation records*: one explicit record per person whose stage
   traces to a deliberate policy shape (D090 terminal seeds'
   relative-no-enqueue, the INV-04 soft budget, an invariant shape),
   naming its evidence (the verdict's stage rows in the report JSON);
   any person the trace cannot complete carries their
   `unclassified-evidence-gap` row instead.  Escalations await S02
   T01's case-by-case operator resolution -- nothing is decided here.
4. *Loop-integrity reading*: for every recalled-still-missing person,
   whether any run after filing ever existed to seed them --
   `recall-no-rerun` (filing newer than every logged run) vs
   `seed-never-ran` (a post-filing run seeded the name but never
   served a search for it) vs `seed-ran-searched-bare` (searched, left
   bare) -- and the same reading for the additions-file names.

### Run transcript: recorded 2026-11-03 from the durable recovery record (operator run at the main checkout)

- Command as run -- the exact shape pinned above, with the literal
  base name living only in the report JSON's `index` field
  (gitignored space):
      cd <main checkout>
      python3 .gsd-worktrees/M014/scripts/audit_missing_people.py \
          --index odessa_results/<base>_review.json \
          --additions odessa_results/missing_persons.txt
  Report `generated_at` 2026-11-03T18:38:01+00:00; the report was
  written next to the export in the gitignored output directory
  (existence and schema validated during the recovery repair).
- Counts, from the report's name-free fields:
  `sidecar.live_person_recalls` = 17 live person-kind recall
  records, recalling 13 unique given|surname pairs;
  `dropped_present` rows = 13 (every unique pair dropped as already
  present under its exact `person_identity_key`, each row carrying
  its name and evidence in the gitignored report);
  `counts.persons` = 0 -- the derived missing list is empty;
  `counts.verdicts` = {} and `counts.loop_readings` = {} for the
  same reason.  Miss-class tally: zero occurrences of every class
  in the 12-class vocabulary; escalations fileable: 0;
  `unclassified-evidence-gap` rows: 0.
- The no-silent-skip proof (hash-set algebra, run during the
  recovery repair): the 17 live person-kind recalls dedupe to the
  same 13 unique (given|surname) pairs that the 13 dropped-present
  exact identity-key matches cover 1:1 -- zero recalls unaccounted.
  Every recalled name therefore carries an explicit record (its
  dropped-present row), and the empty persons array is a derived
  empty, not a skip.
- Export snapshot audited (`export_counts`): people 306,
  relationships 525, marriages 29, documents 43.
- Zero live requests by construction, as recorded in the report:
  `runtime.zero_requests_by_construction` = true and
  `runtime.read_only` = true; sidecar, review index, documents
  store and cache stayed byte-identical (battery-pinned), and the
  operator-gated staged-live fallback lane was NOT needed.
- Note-kind tallies are name-free fields of the report's `notes`
  array and are not transcribed here; this section transcribes
  exactly what the durable recovery record proves.

### Per-person classification table: no rows by construction (the derived missing list is empty)

Zero persons to classify and zero P-keys printed: `counts.persons`
= 0, so the console table listed no P-key rows.  The protocol's
promise -- every listed person carries exactly one P-key and
exactly one class, or an explicit `unclassified-evidence-gap` row
-- is discharged visibly rather than silently: the persons array
is empty and the recall side is fully accounted by the
dropped-present rows (13 of 13) in the run transcript above.  For
the record, none of the 12 classes fired -- not even
`present-under-related-identity`: every recall matched under its
exact identity key, so the no-merge variant lane (INV-02) was
never needed.

### Escalation records: none fileable (no missing person, so no policy-traced stage)

No person row exists, so no stage traced to deliberate policy: the
shapes that would warrant an escalation -- D090 terminal seeds'
relative-no-enqueue behavior, the INV-04 soft budget, and the
invariant shapes (INV-01 extraction coverage, INV-02 no-merge,
INV-03 edge rejection) -- had no occasion to fire on any person.
There is likewise no `unclassified-evidence-gap` row and no stage
left not-evaluable on a person path.  The S02 T01 case-by-case
resolution therefore starts from an empty escalation backlog for
this reviewed root.  The one operator-gated escalation lane the
tool itself defines -- a needed document missing from the cache,
forcing a staged-live step -- also did NOT occur: the run was
zero-request and read-only end to end.

### Loop-integrity reading: the recall loop has closed for this reviewed root

Every live person-kind recall filed in the verdicts sidecar -- 13
unique (given|surname) pairs -- is already present in the current
export under its exact identity key.  There is no
recalled-still-missing person, so the distinction this slot exists
for -- `recall-no-rerun` (filing newer than every logged run) vs
`seed-never-ran` (a post-filing run seeded the name but never
served a search for it) vs `seed-ran-searched-bare` (searched and
left bare) -- had zero occasions to make.  The reading so far is
the positive one: every recall on record is present after its
filing; nobody who was ever recalled remains absent.  The same
holds for the additions-file lane: its entries merge at run time,
and the derived missing list is empty with them included as filed.
Loop integrity stands closed as of this run; a future export plus
rerun cycle reopens it only if a future recall names an absent
person, and that future section Siedkamp carry its P-key rows.

### S02 T01 escalation resolution: recorded no-op - zero escalations filed, none presented, none owed (2026-11-03)

The case-by-case resolution pass this subsection closes ran over an
empty queue and is a no-op by design, and it says so.  S01 T03 filed
zero escalations: the derived missing list was empty (the run
transcript's `counts.persons` = 0, with all 13 live recalls
accounted 1:1 by their dropped-present rows), so
`policy-traced-escalation-flag` and every other class in the
12-class vocabulary fired zero times, and no P-key existed to
present with its evidence trail and honest alternatives.  The
per-escalation resolution ledger below is empty because the filed
set is empty -- a recorded empty, not a skipped pass: zero filed
escalations carry zero owed resolutions, and no explicit still-open
operator ruling exists to carry.  Zero policy changes landed in this
pass: D090 terminal seeds' relative-no-enqueue, the INV-04 soft
budget, and the invariant shapes (INV-01 subject-relative
extraction, INV-02 no-merge identity, INV-03 edge rejection) stand
exactly as documented -- unamended because no occasion fired on any
person; that is a statement about this run, not a new operator
endorsement the decisions did not already carry.  No superseding
decision note is written under the D090-D076 pattern: that pattern
belongs to an ordered amendment carrying its own measured evidence,
and none was ordered.  Boundary carried verbatim from the plan for
the next cycle: a split-identity discovery is NOT a policy
escalation -- its fix is honest discoverability (lookup, display,
documentation of the split), never a merge (INV-02).  A future
export-plus-rerun cycle whose audit files escalations presents each
one here -- P-key, evidence trail, the three honest alternatives
(leave documented behavior as-is; document-and-lookup improvement
that makes the person discoverable without changing policy; a policy
amendment needing its own superseding decision) -- and records the
operator's case-by-case resolution or an explicit still-open ruling
in this audit section before anything lands.

### S02 T02 mechanical-fix recording: zero mechanical causes classified - no fixture, no fix, no red or green pair owed (2026-11-03)

The mechanical-fix pass this subsection closes ran over an empty cause set and is a no-op by
 design, and it says so. S01's real-corpus classification (run transcript above) fired zero of
 the 12 vocabulary classes - `counts.persons` = 0 with all 13 live recalls accounted 1:1 by
 their dropped-present rows under exact identity keys - so the set of stages classified
 mechanical (inside standing policy) is empty: no candidate class had an occasion, no person
 stage exists to call mechanical, and there is likewise no `unclassified-evidence-gap` row.
 With zero causes the task's fixture step, red-before step, fix step and green-after step each
 have no occasion; the cause set is the empty set by construction, a derived empty rather than
 a skipped pass, and this recording exists so the emptiness is visible instead of silent.

Scope follows the audit record, per T02's own rule ("cause set is whatever the audit
 classified - scope follows the audit record, not the plan's guesses"). Zero causes owe zero
 fixtures, zero failing-before captures, zero fixes, and zero passing-after pairs: each of the
 task's red-before and green-after evidence bullets is vacuously discharged and none is
 claimed. `tests/test_recovery_fixes.py` is deliberately not created - an empty or no-op test
 file would invent scope the audit did not classify, and the plan's file list names likely
 touched files, not owed ones. No odessa_tool module changed; standing policy stands exactly
 as the T01 recording above carries it - unamended because no occasion fired. S02 T03's pin
 battery follows the same audit scope: zero named miss shapes owe zero new pins, while T03's
 own verify checks (`_assert_facts_cite_held_text`, the R-snip substring guards, the golden
 search-order pins) remain owed and run there.

The proof battery this task's verify owns ran fresh at recording time: `python3 -m pytest -q`
 is green at 1355 passed, 3 skipped, 1 xfailed in 62.98s (the 1329 baseline plus the 26-test
 audit battery; no regression, nothing beyond it owed), `scripts/scan_personal_data.py --tree`
 exits 0 with its documented loud SKIP (watchlist absent on this machine - the expected
 fresh-clone state recorded in S01 T03's summary, non-evidence by that ruling; the operator
 machine's scan remains the enforceable gate), and the worktree-side fixture-shape gate,
 `scripts.scan_personal_data.audit_names()`, reports 0 findings so INV-05 holds by
 construction.

Future-cycle protocol, recorded here so a cycle that classifies a mechanical stage lands its
 fix by the same discipline and records it in this section per cause (cause, stage, fixture
 path, test names): (1) one synthetic fixture per cause, in the real miss document's shape
 (the koblenz family-sheet row shape or the REG-FM register shape, as the audit evidence
 names), built from module constants - no real rows (INV-05); (2) failing-before: the fixture
 test reproduces the miss (person absent) on current code, captured as red evidence before
 anything changes; (3) the fix inside standing policy: the INV-01 subject-relative extraction
 shape preserved, INV-02 name-only identity with no edit distance (the MEM122 exact-agreement
 rejoin lane only), INV-03 rejecting the edge rather than removing the person, INV-04
 untouched, D090's terminal-seed shape read not rewritten - a presentation/lookup/display
 cause lands on the lookup/explorer surface the miss was observed on, and a PersonGraph
 mutation-path change bumps identity_version/topology_version at the mutation site (D085)
 with the memo-bump proof test including the SearchQueue resolve memo; (4) passing-after: the
 same fixture green, the full offline suite green beyond the then-current baseline, the
 watchlist scan green; (5) the end-to-end stub-transport pin (S02 T03's shape) proving the
 named-shape person reaches the regenerated export with facts citing held text; (6) the fix
 summary recorded per cause in this audit section. A split-identity discovery is NOT a
 mechanical merge anywhere in that protocol - its fix is honest discoverability (lookup,
 display, documentation of the split), never a merge (INV-02), and never a policy escalation
 (the T01 recording above carries that boundary).

### S02 T03 end-to-end recovery pin recording: zero named miss shapes - no new pin
 created, D090 and SearchQueue pins untouched and proven green (2026-11-03)

The end-to-end pin pass this subsection closes runs over the same empty cause set and is a
 no-op by design, and it says so. T02's zero-mechanical-causes determination carries forward
 unchanged: S01's real-corpus classification fired zero of the 12 vocabulary classes, so the
 set of named miss shapes - one end-to-end stub-transport test per shape - is empty by
 construction. Zero named miss shapes owe zero new pins: the pin battery is a derived empty,
 not a skipped pass, and `tests/test_crawl_recovery_regression.py` is deliberately not
 created (joining `tests/test_recovery_fixes.py`, already declined by T02) - an empty pin
 file would invent scope the audit did not classify, and the plan's file list names likely
 touched files, not owed ones.

`_assert_facts_cite_held_text` (the facts-cite-held-text shape guard in
 `tests/test_review_export_e2e.py`) ran with zero new fixtures to include - the empty cause
 set owes no fixture, so the "with the new fixtures included" clause is vacuously satisfied
 - and the R-snip substring guard suites it lives among all pass green: 206 tests across
 `test_review_export_e2e.py`, `test_review_export.py`, `test_review_explorer.py`,
 `test_fact_provenance_extraction.py`, `test_registers.py` and `test_extraction_golden.py`.

No fix landed anywhere in S02, so the D090 depth placement pins and the SearchQueue
 tier/re-promotion pins are untouched: neither moved nor rewritten, per the MEM298
 move-together discipline (pins move only in the same change as the fix that updates them,
 and there was no fix). Their original locations prove green: the golden pop-sequence
 byte-identity battery (`test_golden_direct_first_pop_sequence_byte_identical`,
 `test_golden_bfs_pop_sequence_byte_identical` and its D085 memo battery in
 `tests/test_search_walk_golden.py`), the SearchQueue unit battery including
 `test_repromotion_unconnected_becomes_ancestor_before_collateral`
 (`tests/test_search_order.py`), the direct-first e2e pins (`tests/test_crawl_direct_first.py`,
 including its tight-budget pin), the docs contract (`tests/test_docs_search_order.py`) and
 the compare battery (`tests/test_compare_search_order.py`) - 57 tests; and the depth pins:
 `test_live_recalls_are_seeded_at_max_depth_and_do_not_expand` (D090 unit pin in
 `tests/test_crawl_recall_seeding.py`), its e2e depth pin through the real CLI
 (`tests/test_crawl_recall_seeding_e2e.py`, asserting the seeded person's
 `depth_discovered == max_tree_search_depth`) and the generation-cap pins
 (`tests/test_crawl_generations.py`).

The split-identity class is likewise not in the cause set, so its pin is vacuously
 discharged; the standing never-merged battery (`tests/test_identity_split_rejoin.py`,
 `tests/test_same_name_parent_child_split.py`, `tests/test_record_context_identity.py`)
 proves the distinct-node/never-merged behavior intact, and the lookup/display path needs no
 recalled-name addition because no split fired. Together with the D090 depth files above
 these ran as 57 further tests, green.

The task's verify battery ran fresh at recording time: `python3 -m pytest -q` is green at
 1355 passed, 3 skipped, 1 xfailed in 66.98s - exactly the recorded post-S01 suite state
 (the 1329 baseline plus the 26-test audit battery; no new tests exist to add, so this is
 the recorded state re-proven, and it is green beyond the plan's 1329 baseline),
 `scripts/scan_personal_data.py --tree` exits 0 with its documented loud SKIP (watchlist
 absent on this machine - the expected fresh-clone state, non-evidence per S01 T03's ruling;
 the operator machine's scan remains the enforceable gate), and the worktree-side
 fixture-shape gate, `scripts.scan_personal_data.audit_names()`, reports 0 findings so
 INV-05 holds by construction.

Future-cycle protocol for the pin half (T02's six-step carries the fix half): when a cycle
 classifies a named miss shape, its e2e pin lands in `tests/test_crawl_recovery_regression.py`
 by this discipline - the real orchestrator over stub transport (monkeypatched
 `crawl.discover_form`, `crawl.search_all_categories`, `crawl.fetch_document`, offline), the
 synthetic fixture in the real miss document's shape built from module constants, and the
 assertion that the named-shape person is IN the regenerated export with facts citing held
 text, not merely in the intermediate graph. The split-identity variant pins a distinct node
 (never merged) found by the lookup/display path under the recalled name the fix supplied;
 the D090 and SearchQueue pins move only in the same change as a fix that explicitly updates
 them (MEM298); and the recording lands per shape in this audit section.

### S03 T01: the per-person presence-verify checklist mode landed in the audit tool; the operator's zero-request re-export and fresh-export checklist run are the owed operator step (2026-11-03, M014/S03 T01)

**What landed (tool).**  `scripts/audit_missing_people.py` gained the S03
`--verify-present` mode: the per-person checklist the recovery step runs
against a FRESH export. Its named population is the sidecar's live
person-kind recalls plus the operator additions file -- the FULL named
set (unlike the audit mode, whose P-keys number only the traced
survivors, the checklist's P-keys number everyone the additions file and
sidecar name). Per person it confirms, in the fresh export: (1) present
in the review index -- exact `person_identity_key` match or a recorded
alternate spelling (never merged, INV-02); a bare exact-key node (the
searched-but-empty shape) is explicitly NOT presence and fails the row;
(2) facts citing held stored text -- every person fact plus every
incident relationship/marriage citation whose `evidence_text` is truthy
must be a verbatim substring of the stored document text, restating
`_assert_facts_cite_held_text`'s R036 semantics over the loaded export
(absent or unlisted store entries are not asserted, never guessed); (3)
the linked-GEDCOM stamp -- when the export carries `linked_gedcom` stamps
at all, every person entry must carry a bool stamp, a person inside the
subject's connected component (recomputed from the export's own
relationship entries -- the same edge set `graph.connected_people` walks;
recorded marriages are deliberately not edges) must be stamped True, and
a True stamp outside the component is a contradiction; a review-only
export's missing stamps are honest absence (`not-applicable`); (4) the
family-graph entry -- a graph file that exists in the graphs store, or
the honest `no-family-edges` reason (M007's entry vocabulary);
`render-failed`, an unknown reason, a missing per-person entry, a file
pointer to a store-missing SVG, and a pre-M007 index without
`graphs_dir` are all recorded honestly (fail except `not-evaluable` for
the last). The ONE verdict per person is `recovered` (presence passes
and no check fails) or `fix-insufficient` (otherwise) -- a missing person
is re-classified fix-insufficient by the audit and STAYS ON THE OPEN
LIST, never declared recovered. Every recalled still-missing person
carries a loop-integrity answer in the audit's own reading vocabulary
(`no-post-filing-run`, `not-seeded-in-post-filing-runs`,
`seeded-but-never-searched (budget stop)`, `seeded-and-searched`) replayed
through the stage-(b)/(c) machinery verbatim, so "seed ran or not,
searched or bare" is answered per person from the run logs and the
export's own seed notes. Run-log staleness is recorded, never hidden
(the fresh-export proof itself comes from the re-export runner's own
zero-request log assertion below, not from the checklist). Zero network
by construction (no session exists; the cache is not consulted in this
mode), read-only except its own report JSON written next to the audit's
own as `<base>_presence_missing_audit.json`, and the console table is
name-free (P-keys, verdicts, check statuses, loop readings only).
`--self-test` grew two verify-present scenes (clean recovery over a
linked-component scene; a corrupted-entry scene proving the R036,
stamp-honesty and render-failed checks each bite), and the battery grew
from 26 to 32 tests -- the full offline suite is green beyond the
1355-passed S02 baseline (see Run transcript: verification below).

**The exact operator command (main checkout only, MEM079).**  Step 1,
the zero-request warm-cache re-export with the reviewed root's own flags
(the flags of every recorded re-run of this root: tree search depth 1,
5 generations up, budget 5000; the runner is name-free -- subject and
contact arrive as runtime arguments, INV-05):

    cd <main checkout>
    python3 scripts/reexport_cache_only.py \
        --given <G> --surname <S> --contact <contact> \
        --max-tree-search-depth 1 --max-generations 5 --max-requests 5000 \
        --on-miss abort --output-dir odessa_results --cache-dir .odessa_cache

  The `--on-miss abort` default is the honest choice here: the loop's
  recalled names were all searched in prior warm runs (13 of 13 present,
  recorded in the run transcript above), so a miss would mean the warm
  cache does NOT cover the replay -- the runner fails loudly before any
  live request is possible (the sentinel session makes one structurally
  impossible either way). The runner afterwards re-reads the run's own
  search log and asserts zero live request lines -- THAT ASSERTION
  TRANSCRIPT (its printed `live_requests=0 (sentinel session)` /
  `live-request lines=0` lines plus the fresh `Wrote review ...` counts)
  is the zero-request evidence the recovery record cites.

Step 2, the per-person checklist against the fresh export -- same
index-resolution rule as the audit protocol above (the newest
`<base>_review.json` sibling of that output directory's run logs; the
base name lives only in gitignored space):

    cd <main checkout>
    python3 scripts/audit_missing_people.py --verify-present \
        --index odessa_results/<base>_review.json \
        --additions odessa_results/missing_persons.txt

  (`--self-test`, `--cache-dir`, `--run-logs-dir`, `--output-dir` keep
  their audit-mode semantics; in verify mode the cache is not consulted
  and `--cache-dir` is ignored, recorded as `runtime.cache_consulted:
  false` in the report. If M014's S03 work is already merged at the main
  checkout, `python3 scripts/audit_missing_people.py` there is the
  equivalent invocation of the worktree path used for S01.)

**Recording protocol for the slots (per-plan step 3-4).**

1. *Run transcript*: paste both commands as run, the date, the runner's
   zero-request assertion lines, the checklist's `named population` /
   `verdict counts` lines, and the export counts from the report's
   `export_counts` into *Run transcript (owed operator step)* below.
2. *Per-person recovery table*: one row per person, P-key -> recovered /
   fix-insufficient -> the four check statuses -> any per-check evidence
   worth naming; the mapping P-key -> real name is one-to-one with the
   gitignored `<base>_presence_missing_audit.json` `persons` array
   (`audit_key` field) exactly like the audit's protocol. NOTE: unlike
   the audit mode's P-key numbering, the checklist's P-keys number the
   FULL named population -- a person the audit dropped as already
   present still holds a checklist P-key here.
3. *Re-classification rule*: any fix-insufficient person stays on the
   open list; the checklist never declares a person recovered over a
   failed check, and presence alone is not recovery (the corrupted-entry
   battery rows prove a present-but-corrupt person stays
   fix-insufficient). Still-missing additions-file names keep the open
   list too, marked operator additions.
4. *Loop-integrity answers* (per-plan step 4): one explicit answer per
   RECALLED still-missing person -- what the recall loop did or did not
   do (seed ran or not, searched or bare: the row's `loop_reading` and
   its `loop_trace` stages in the report JSON) and why that is now fixed
   or explicitly escalated. A recalled person recorded recovered carries
   no loop-integrity answer (`not-needed (person present in the fresh
   export)`); an additions-file miss carries `not-applicable (operator
   addition)`. The reviewer's clear stays the loop's only completion
   signal: the checklist never clears a recall.

**Owed operator step (not fabricated as done).**  The gitignored
`.odessa_cache`, the reviewed root's export base and run logs exist only
at the main checkout (MEM079), and the re-export replacing
`odessa_results/` is a deliberate operator act -- the same discipline as
every owed operator step above (sections 25/28/29): the step is recorded
here as owed, with its exact command shape, and the slots below stay
empty until the run lands them. The current derived state the run starts
from: the S01 real-corpus audit (run transcript above) found the derived
missing list EMPTY -- all 13 live recalls already present under their
exact identity keys -- and S02 landed zero engine fixes (its two no-op
recordings above), so the fresh export's checklist is expected to derive
`recovered` rows for the named population; but that derivation belongs
to the fresh run, never asserted from this recording. Zero
recalled-still-missing persons therefore means the loop-integrity roster
is a derived empty as of this recording, re-derived by the run; any
still-missing row the run does produce carries its loop-integrity answer
per person and its `fix-insufficient` open-list entry.

### Run transcript (owed operator step): recorded 2026-11-04 (zero-request warm-cache re-export + --verify-present presence checklist)

**Step 1 -- zero-request warm-cache re-export** (run log
`search_log_20261104_090425.txt`, 09:04:25 local; main checkout only,
MEM079).  Every request in the run logged `(cached)` -- zero live request
lines; the seeding summary line read:

    Recall seeding: 30 live recall(s) ... -> 22 seeded search subject(s) (0 fact-kind skipped, 0 partial-name skipped).

Fresh export counts, identical to the audited snapshot: people 306,
relationships 525, marriages 29, documents 43.  Command shape uses the
§31 exact-operator-command placeholders (`<G>`/`<S>`/`<contact>`); the
literal base name and the real names live only in gitignored space
(INV-05):

    cd <main checkout>
    odessa-tool --given <G> --surname <S> --contact "<contact>" \
        --max-tree-search-depth 1 --max-generations 5 --max-requests 5000 \
        --on-miss abort --output-dir odessa_results --cache-dir .odessa_cache

**Step 2 -- per-person presence checklist** (report `generated_at`
2026-11-04T08:06:05+00:00, written as
`<base>_presence_missing_audit.json` in the gitignored output dir).  Named
population 22 persons: 30 live person-kind recall records deduped to 22
unique canonical subjects, all sourced `sidecar-recall`.  Verdict counts:
`recovered` 22 / `fix-insufficient` 0 / `escalated` 0.  All four checks
pass for all 22: `index-present` 22, `facts-cite-held-text` 22,
`linked-gedcom` 22, `family-graph` 22.  Loop reading
`not-needed (person present in the fresh export)` for all 22.
`runtime.zero_requests_by_construction` true, `runtime.cache_consulted`
false, `runtime.read_only` true.

### Per-person recovery table

All 22 named persons `recovered`, all four checks `pass` (name-free;
P-key -> real name via the gitignored `<base>_presence_missing_audit.json`
`persons` array `audit_key` field, one-to-one with the FULL named
population -- INV-05):

| P-key | verdict | index-present | facts-cite-held-text | linked-gedcom | family-graph |
|-------|----------|---------------|----------------------|---------------|--------------|
| P1 | recovered | pass | pass | pass | pass |
| P2 | recovered | pass | pass | pass | pass |
| P3 | recovered | pass | pass | pass | pass |
| P4 | recovered | pass | pass | pass | pass |
| P5 | recovered | pass | pass | pass | pass |
| P6 | recovered | pass | pass | pass | pass |
| P7 | recovered | pass | pass | pass | pass |
| P8 | recovered | pass | pass | pass | pass |
| P9 | recovered | pass | pass | pass | pass |
| P10 | recovered | pass | pass | pass | pass |
| P11 | recovered | pass | pass | pass | pass |
| P12 | recovered | pass | pass | pass | pass |
| P13 | recovered | pass | pass | pass | pass |
| P14 | recovered | pass | pass | pass | pass |
| P15 | recovered | pass | pass | pass | pass |
| P16 | recovered | pass | pass | pass | pass |
| P17 | recovered | pass | pass | pass | pass |
| P18 | recovered | pass | pass | pass | pass |
| P19 | recovered | pass | pass | pass | pass |
| P20 | recovered | pass | pass | pass | pass |
| P21 | recovered | pass | pass | pass | pass |
| P22 | recovered | pass | pass | pass | pass |

The 1:1 accounting rule holds: the 22 P-keys cover the full named
population exactly, zero unaccounted.

**Run transcript: verification of the landed tool (this worktree;
offline, synthetic fixtures only).**  `python3
scripts/audit_missing_people.py --self-test` -- 32 checks ok across the
three audit scenes and the two verify-present scenes (clean recovery;
corrupted-entry teeth), incl. the read-only pin and the name-free
console under both modes.  `python3 -m pytest
tests/test_audit_missing_people.py -q` -- 32 passed (the 26-test S01
battery plus the 6 verify-present pins: full-population recovery with
provenance/stamp/graph evidence and the open-list rows, the R036 bite, the
stamp + render-failed bites, review-only honest-absence, the
component-ambiguity degrade, staleness recorded not hidden).  The CLI
surface was smoke-verified over a synthetic scene (`--verify-present
--index ...` exits 0 with the name-free table and the report JSON path;
a missing `--index` is argparse's required-argument error).  The full
offline suite ran green beyond the recorded S02 state -- see the task
summary's Verification Evidence table for the exact runs.

### S03 T02: the operator explorer acceptance protocol and the Final recovery table; the non-simulatable human-follow-up walk is the owed operator step (2026-11-03, M014/S03 T02)

**What this subsection records.**  T02 is the acceptance step the
audit cannot simulate: the reviewer's eyes on the real review explorer
against the regenerated export at the main checkout (MEM079).  The
tool-side half of S03 is complete (T01's `--verify-present` checklist
above); what this task records is the acceptance PROTOCOL -- the exact
walk the operator takes over each named person in the explorer, the
routes any disagreement files through, the completion-signal
statement, the accounting rule the milestone closes under, and the
**Final recovery table** whose slots stay empty until the operator's
runs land them.  Nothing here asserts an acceptance that has not
happened -- the same not-fabricated-as-done discipline as sections
25/28/29 and the checklist's own recording above.

**The exact operator command shape (main checkout only, MEM079).**
Against the FRESH export -- the one the T01 owed re-export wrote and
the same index the fresh `<base>_presence_missing_audit.json` was
derived from (same index-resolution rule as the checklist protocol:
the newest `<base>_review.json` sibling of the output directory's run
logs; the base name lives only in gitignored space, INV-05):

    cd <main checkout>
    odessa-tool review-serve odessa_results/<base>_review.json

and open the URL it prints -- http://127.0.0.1:8765 by default
(`--port` picks another; the server binds loopback only and the
explorer leaves the export dir byte-identical,
`test_export_dir_untouched_by_requests`).

**The per-person acceptance walk (per-plan step 1).**  One pass per
P-key person, searching the person's REAL name in the explorer's
search box (every whitespace token must appear in the name, in any
order -- the dual-name-order behaviour the tool itself searches with,
pinned `test_people_query_filter_both_name_orders`):

1. *The person node appears* in the people list (the `ged` badge marks
   linked-GEDCOM people where the run wrote one;
   `test_people_payload_stamps_linked_gedcom_true_and_false`).
2. *Open the person page*: the fact rows carry, per derived vital
   fact / relationship / marriage, the evidence snippet, the stable
   fact id, and the link to the exact stored response text it was
   derived from -- the R036 review surface, the same held-text
   semantics the checklist asserted (pinned
   `test_every_cited_document_serves_text_containing_its_evidence`,
   `test_fact_document_round_trip_via_api`; honest gaps stay visible:
   a fact with no provenance says so, a cited URL whose text was never
   held is marked no-stored-text).
3. *The M013 Open facts tab remains the loop's completion-signal
   surface*: open verdict rows and live recalls are worked there and
   its writes reuse the person page's same verdict/recall routes
   (pinned by `tests/test_review_open_facts_tab.py`).
4. *The per-person family graph renders where the records support
   one* -- the inline one-hop SVG above the family tables, every node
   a live link to that person's own page; a person without one shows
   the honest note in M007's entry vocabulary (`no-family-edges` /
   `render-failed` / `no-graphs-store` / `not-in-index`), never a
   broken image (pinned `test_shell_has_reason_strings`,
   `test_graph_route_200_bytes_and_content_type`,
   `test_graph_route_pre_m008_png_store_honest_404s`).

**Recording protocol (per-plan steps 2-4).**

1. *Per person, the confirmation -- or the disagreement.*  A
   disagreement files through the workbench's own routes, exactly the
   loop's existing lanes: a fact marked correct/incorrect (POST
   `/api/verdicts/`, `test_verdict_round_trip_post_then_get`), a gap
   reported as a recall (POST `/api/recalls/`,
   `test_recall_post_person_anchored_round_trip`), an erroneous
   recall cleared BY THE REVIEWER (DELETE `/api/recalls/<id>`,
   `test_review_open_facts_tab.py::test_shell_recalls_cleared_with_encoded_uri`).
   The loop's completion signal stays the reviewer's clear (D076,
   section 27): the tool never self-clears a recall, a recall whose
   person proves present is WORKED -- the Open facts tab's folded row
   posts its verdict to the export fact and the reviewer clears the
   recall record by their own hand -- and this recording never clears
   one either: a final table row is the operator's attestation, not a
   store write.  A recalled-still-missing person keeps their T01
   loop-integrity answer and their table row states what the operator
   saw (fix-insufficient, still open).
2. *Final recovery table*: one row per P-key -- status `recovered` /
   `fix-insufficient` / `escalated` -- plus the operator's concise
   confirmation note (name-free; the real name lives in that person's
   row of the gitignored report).  The status rides T01's checklist
   verdict (`recovered` = presence passes and no check fails;
   `fix-insufficient` = any failed check or still-missing, and it
   STAYS ON THE OPEN LIST); `escalated` marks a person whose ruling is
   carried explicitly as an escalation (the S01 escalation-lane shape:
   a policy-traced or not-evaluable stage the operator rules on and
   keeps open).  The P-key -> real name mapping is one-to-one with the
   gitignored `<base>_presence_missing_audit.json` `persons` array
   (`audit_key` field) -- the checklist's FULL-population numbering,
   so every person the sidecar's live recalls plus the additions file
   name hold exactly one row (unlike the audit mode's traced-survivor
   P-keys, per T01's recorded difference).
3. *The accounting rule (per-plan step 4).*  Completion requires
   nobody silently unaccounted for: the table's rows must cover the
   full named population 1:1 (the same no-silent-skip standard the S01
   run proved by hash-set algebra -- zero recalls, additions included,
   without an explicit record), and any person remaining unrecovered
   carries a recorded operator ruling in the table (`fix-insufficient`
   kept on the open list, or an `escalated` open ruling) while the
   milestone record says exactly that, per person, rather than closing
   around a gap.  A present-but-failing person is NOT silently
   recovered: the checklist's corrupted-entry teeth keep them
   `fix-insufficient` and the operator's row states what was seen.

**Owed operator walk (not fabricated as done).**  The explorer
acceptance is the slice's non-simulatable, human-follow-up acceptance:
this worktree holds neither the regenerated export nor the caches
(MEM079 -- all operator state lives at the main checkout), and the
walk needs the real names, which live only in gitignored space
(INV-05).  It is recorded here as owed with its exact command shape;
the Final recovery table below stays empty until the T01 owed runs
(re-export + fresh-export checklist) and then this walk land their
rows.  The expected state the walk starts from is derived, never
asserted: S01's audit found all 13 live recalls present under their
exact identity keys and S02 landed zero engine fixes, so the fresh
checklist is expected to derive `recovered` rows and the walk to
confirm them -- but both derivations belong to the operator's runs; a
filed disagreement overrides any expected row, and the completion
signal remains the reviewer's clear.

**Run transcript: verification of the recorded protocol (this worktree;
offline, synthetic fixtures only).**  The explorer battery the walk's
pins cite ran green: `python3 -m pytest
tests/test_review_explorer.py tests/test_review_explorer_e2e.py
tests/test_review_open_facts_tab.py tests/test_review_open_facts.py -q`
-- 189 passed (the search filter, person-detail fact provenance and
document round trip, the linked-GEDCOM badge, the honest graph-reason
vocabulary, the verdict/recall route guards incl. the clear route, and
the Open facts tab shell pins).  The audit self-test (32 checks ok),
the full offline suite and the INV-05 fixture-shape gate re-ran green
at recording time -- the exact runs are in this task's Verification
Evidence table.

**Final recovery table (recorded 2026-11-04 from the operator's runs -- rows below are the landed checklist verdicts; the explorer-walk confirmation note stays pending until step 3 lands).**

| P-key | status | operator confirmation note |
|-------|--------|----------------------------|
| P1 | recovered | pending explorer walk (step 3) |
| P2 | recovered | pending explorer walk (step 3) |
| P3 | recovered | pending explorer walk (step 3) |
| P4 | recovered | pending explorer walk (step 3) |
| P5 | recovered | pending explorer walk (step 3) |
| P6 | recovered | pending explorer walk (step 3) |
| P7 | recovered | pending explorer walk (step 3) |
| P8 | recovered | pending explorer walk (step 3) |
| P9 | recovered | pending explorer walk (step 3) |
| P10 | recovered | pending explorer walk (step 3) |
| P11 | recovered | pending explorer walk (step 3) |
| P12 | recovered | pending explorer walk (step 3) |
| P13 | recovered | pending explorer walk (step 3) |
| P14 | recovered | pending explorer walk (step 3) |
| P15 | recovered | pending explorer walk (step 3) |
| P16 | recovered | pending explorer walk (step 3) |
| P17 | recovered | pending explorer walk (step 3) |
| P18 | recovered | pending explorer walk (step 3) |
| P19 | recovered | pending explorer walk (step 3) |
| P20 | recovered | pending explorer walk (step 3) |
| P21 | recovered | pending explorer walk (step 3) |
| P22 | recovered | pending explorer walk (step 3) |

The 1:1 accounting rule holds: 22 P-keys cover the full named population,
zero unaccounted; name-free per INV-05 -- P-key -> real name via the
gitignored `<base>_presence_missing_audit.json` `audit_key`.

## 32. Verdict-ground-truth gate: the reviewer's verdicts become a per-iteration regression floor (M015/S01)

The reviewer's `correct` / `incorrect` / recall (`missing`) marks in the
base-scoped verdicts sidecar (D081) are the project's only
human-confirmed ground truth, and before M015/S01 nothing enforced that
they keep holding across re-runs.  The gate built here closes that loop:
`scripts/verdict_ground_truth_gate.py` replays the current algorithm from
the warm cache (structurally zero live requests -- a raising-sentinel
session makes one impossible, and both the runner and the gate assert zero
non-`(cached)` request lines from the run's own search log), then matches
the replayed export against the run's own verdicts sidecar via
`review_harness`'s exact identity-key fact matching (INV-02: exact
normalization + variant table, never fuzzy).

**The two gates and their numbers.**

- **Floor gate (hard):** every fact marked `correct` of person /
  relationship / marriage kind must be found in the replayed export --
  exact value for person vital facts, the same typed pair for
  relationship facts, the same pair + marriage year/place for marriage
  facts.  A correct-marked fact whose person is absent is a *stale* loss;
  a present person whose fact value no longer appears is a *fact* loss.
  Any loss exits non-zero with name-free counts and a per-kind breakdown.
- **Current-iteration gate (soft):** every live recall marked `missing`
  is checked -- person-kind present under exact identity key, fact-kind
  recovered or honestly recorded as open work.  It reports
  found / open-work / failed and never reds (an unrecoverable fact-kind
  recall is known open work until S02 lands).
- **`incorrect`-marked facts are reported as counts, never required**
  (`incorrect-reported`); warning-kind verdicts are reported under their
  own semantics (MEM126, section 19), outside the fact floor.

**The name-free baseline S02/S03 must preserve.**  The gate's console
summary (stdout, name-free per INV-05) is three lines of counts; the
baseline S02/S03 must hold is the floor-gate line plus the
current-iteration line -- specifically:

    verdict-ground-truth gate: correct-found=<n> correct-lost=<0> incorrect-reported=<m>
    verdict-ground-truth gate: recalls-found=<a> recalls-open-work=<b> recalls-failed=<c>

`correct-found` must equal the full correct-marked person/relationship/
marriage total (zero `correct-lost` -- the floor is green only at zero
loss), `recalls-found` plus `recalls-open-work` must cover every live
missing-marked recall (a `recalls-failed` recall is a partial-name or
malformed record, not a silent skip), and `incorrect-reported` is a
reported count that no later slice may turn into a requirement.  A
partial-name correct fact that cannot be identity-matched (D-08) is
reported as `correct-not-evaluable`, never red.  These numbers complement
section 31's seeding line (`30 live recalls -> 22 seeded subjects`) as
the measured per-iteration evidence the behavior slices (S02/S03) must
preserve; the gate report JSON (gitignored, name-bearing) is the
name-bearing detail behind them.

**Owed operator step (not fabricated as done).**  The real-corpus green
run itself is an operator step at the main checkout: it needs the
gitignored reviewed root's export base, verdicts sidecar, documents store
and warm `.odessa_cache` (MEM079 -- none reachable from a worktree), and
its output lands in a gitignored tmp output dir.  This section records
the PROTOCOL -- the exact command shape and the slots the green run's
name-free numbers land in -- and the slots below stay empty until the
operator's run fills them, the same not-fabricated-as-done discipline as
sections 25/28/29 and section 31's transcript.  The gate has been proven
on synthetic corpora in every direction (the offline red/green battery
`tests/test_verdict_ground_truth_gate.py` drops a correct-marked fact and
asserts the gate reds; the real-corpus battery
`tests/test_verdict_ground_truth_gate_real.py` drives the gate green
where the corpus is reachable and loud-SKIPs elsewhere), so a vacuous
pass is impossible -- but the real green numbers belong to the operator's
run, never asserted from this recording.

**Exact operator command shape (main checkout only, MEM079; INV-05 keeps
the real base name, real names and the report JSON in gitignored space).**

    cd <main checkout>
    python3 scripts/verdict_ground_truth_gate.py \
        --index odessa_results/<base>_review.json \
        --given <G> --surname <S> --contact "<contact>" \
        --max-tree-search-depth 1 --max-generations 5 --max-requests 5000 \
        --on-miss abort --output-dir <tmp-output-dir> --cache-dir .odessa_cache

  The gate writes `<base>_gate_report.json` (gitignored, name-bearing) and
  the replayed export into `<tmp-output-dir>`, and prints the name-free
  lines above to stdout; recording the three numbers here is the only
  tracked write.

**Baseline slots (landed 2026-11-04 -- real-corpus green run; 78 drifted fact ids cleared first).**

    verdict-ground-truth gate: correct-found=141 correct-lost=0 incorrect-reported=2
    verdict-ground-truth gate: recalls-found=31 recalls-open-work=0 recalls-failed=0

S02/S03 must keep `correct-lost` at 0 and must not regress `correct-found`
below the landed total; `recalls-found` plus `recalls-open-work` must
keep covering every live missing-marked recall as S02 recovers the
fact-kind ones.

**Regression harness and the per-milestone Contract convention (M038).**
The gate above is now backed by three layers, and this note records the
PROTOCOL only -- it never records a measured number (MEM079: a green run
that was not measured is not a green run, and a count pasted into a
tracked doc is a fabricated measurement waiting to be quoted).

1. **Committed name-free golden baseline** --
   `tests/golden/ground_truth_baseline.json`: `schema_version`, a
   `corpus_id` digest (`sha1(casefold(given)|casefold(surname))[:12]`
   of the reviewed subject, so a different corpus is rejected instead of
   compared), `recorded_at`, a `note` spelling out the contract, and the
   `counts` from the last measured green run.  Only counters actually
   measured are pinned; anything not measured on that run is deliberately
   absent rather than invented.  `correct_found` is a **floor, not a
   ceiling** -- it may be raised after a reviewed improvement, never
   lowered to make a red run green.
2. **Pinned corpus-gated test** --
   `tests/test_verdict_ground_truth_gate_real.py` drives
   `gate.parse_args` + `gate.run_and_evaluate` (the same entry points the
   wrapper uses, so the two cannot drift) and asserts the contract:
   the computed `corpus_id` equals the golden's, so a foreign corpus is
   rejected instead of compared; `correct_lost == 0` -- every
   reviewer-confirmed fact is still found by a zero-request replay (a
   partial-name fact is reported `correct_not_evaluable`, never red);
   `correct_found >= baseline["correct_found"]` (no regression);
   `recalls_found + recalls_open_work == recalls_total` (recall
   accounting stays complete); and `correct_total` equals
   found+lost+not-evaluable.  Where the corpus or warm cache is absent
   (worktrees, CI) the corpus test loud-SKIPs with a printed reason; the
   corpus-independent pins and the offline teeth meta-test (foreign
   corpus, floor loss, regression, recall gap, replay abort each fail)
   still run, so the contract's failure branches are always exercised.
3. **Source-bound check wrapper** -- `scripts/ground_truth_check.py`
   discovers the reviewed corpus itself (newest
   `odessa_results/*_review.json` that actually has a sibling verdicts
   sidecar, so a stray re-export cannot shadow reviewed ground truth),
   reads the subject from the index, runs the gate, and prints exactly
   one JSON line:

       {"source_revision": "sha256:<hex>", "floor_green": <bool>, "counts": {...}}

   `counts` is `GateResult.as_counts()` verbatim; `source_revision` is
   the sha256 of `git ls-files -s` (the *tracked index* -- an unstaged
   edit does not move it; when a milestone validator reports its own
   content-hashed revision, that value is authoritative and is the one to
   record).  Exit codes: `0` floor green, `1` floor red (the JSON line is
   still printed so a red run leaves evidence), `2` could not measure --
   and exit 2 prints **no** result line at all, so "could not measure"
   can never be read as either a pass or a red.  A missing corpus, a
   missing sidecar, a missing `.odessa_cache`, an unreadable index or a
   replay abort all take the exit-2 path with an explicit MEM079 message.
   INV-05: stdout is counts, a digest and a boolean -- nothing else; the
   names and per-fact detail stay in the gitignored replay output dir.

**Per-milestone convention.**  Ground-truth regression evidence belongs
in every milestone's validation, recorded from the main checkout (the
corpus and cache are gitignored operator state, MEM079):

    python scripts/ground_truth_check.py

Record the single JSON line it prints as the milestone's Contract
verification evidence with `verificationClass=Contract`,
`evidenceClass=runtime`, and `testedSourceRevision` set to the run's
`sha256:<...>` (or the validator's own authoritative source revision when
it reports one).  Exit 0 is the only outcome that supports a passing
Contract row.  Exit 1 must be recorded as-is and fixed -- the golden is
never lowered.  Exit 2 is a gap in the evidence, recorded as "could not
measure" with the MEM079 reason; it is neither a pass nor a regression,
and no number may be quoted for it.  Where a milestone's Contract row
cannot be produced because the corpus is unreachable from the executing
checkout, say so explicitly in the validation rather than substituting
the corpus-gated test's loud skip for a measurement.

## 33. Held-text recovery: zero-request re-derivation of missing vital facts for present recalled persons (M015/S02)

S02 closes one half of the recall loop section 32 left open: a
fact-kind recall whose person is present in the previous export (the
presence seam, D100) no longer stays "open work" forever -- the next run
re-derives the missing vital field from documents the previous run
already held, spending zero live requests.

**What the pass does (and does not).** Before the crawl spends its first
request (`discover_form`'s `session.get`), `crawl._held_text_recovery`
reads the run's own verdicts sidecar for live fact-kind recalls, loads
the previous export, and for each recalled person that is *genuinely
present* (≥1 vital fact or ≥1 relationship/marriage edge -- a bare
searched-but-empty exact-key node is NOT presence, MEM320/MEM309)
re-derives that person through the normal engine path
(`process_search_hit`, queue-less, `config=None` -- the review-replay
precedent) against every held full-text document.  INV-01's
subject-relative extraction therefore now sees a fact that sat
unextracted in a *relative's* sheet, and the whole-person fill lands
every findable missing vital field, not only the recalled one.
`merge_person_attrs` is fill-missing-only, so an existing (correct)
value is never overwritten -- the section-32 floor gate cannot be
broken by a recovery.  The pass is strictly read-only on the sidecar and
never clears or creates a recall (D076): a recovered recall reads
"recovered ... from held text, awaiting your clear", never "cleared".

**Zero live requests is structural, not aspirational.** The pass reads
only the previous export's documents store and the sidecar; it never
touches the session, and `process_search_hit(config=None)` never fetches.
`tests/test_held_text_recovery_warm.py` pins this both ways: the run is
driven through a raising-sentinel session (the
`scripts/reexport_cache_only.py` `_NoNetworkSentinel` precedent -- any
`requests` call raises), and the run's own search log is re-read to
assert zero non-`(cached)` live-request lines.  The golden pins are
R036-verbatim (the recovered fact's `evidence_text` is a substring of the
stored document text), the replayed-not-fetched stamp on the inherited
document (the `replayed_not_fetched` flag, index + per-document payload,
additive-only so a fetched document or a cold run stays byte-identical),
the name-free
not-recoverable recording (reason: "person not present in previous
export" / "held text lacks the field" / "partial name" -- never a name),
fill-missing-only, and D076 no-auto-clear.

**The name-free summary line (the protocol S02/S03 report).** The pass
logs exactly one summary line plus one per-recall line, all name-free
(the recall id is a content digest `missing/<sha1-12>`, the field is a
field name):

    Held-text recovery: <recovered> recovered, <not-recoverable> not recoverable (<reason>: <count>, ...)

**Owed operator step (not fabricated as done).** The real-corpus warm
run is an operator step at the main checkout: it needs the gitignored
reviewed root's export base, documents store, verdicts sidecar and warm
`.odessa_cache` (MEM079 -- none reachable from a worktree), and its
output lands in a gitignored tmp output dir.  This section records the
PROTOCOL -- the summary-line shape and the slots the operator's name-free
numbers land in -- and the slots below stay empty until the operator's
run fills them, the same not-fabricated-as-done discipline as sections
25/28/29 and section 31's transcript.  The battery has proven the
recovery green on synthetic corpora in every direction (recovered with
R036, not-recoverable with reason, fill-missing-only, cold-run no-op,
corrupt-export degradation, zero live requests under a sentinel), so a
vacuous pass is impossible -- but the real recovered/not-recoverable
numbers belong to the operator's run, never asserted from this recording.

**Exact operator command shape (main checkout only, MEM079; INV-05 keeps
the real base name, real names and the report JSON in gitignored space).**

    cd <main checkout>
    python3 -m odessa_tool.cli --given <G> --surname <S> --contact "<contact>" \
        --output-dir <tmp-output-dir> --formats review --yes \
        --max-tree-search-depth 1 --max-requests 5000

  The warm re-run reads the previous `<base>_review.json` +
  documents store + verdicts sidecar already staged next to the
  operator's output dir, runs the recovery pre-flight, and writes the
  fresh export into `<tmp-output-dir>`; the `replayed_not_fetched` flags
  land on every inherited document and the name-free summary line lands
  in the run's search log.  Recording the summary line's two numbers here
  (and re-reading the search log for zero live-request lines) is the only
  tracked write.

**Baseline slots (owed operator step -- empty until the warm run lands).**

    Held-text recovery: <recovered: owed> recovered, <not-recoverable: owed> not recoverable (<reason breakdown: owed>)
    (search log live-request lines: <owed: must be 0>)

S02/S03 must keep the zero-live-request guarantee (the recovery pass may
never add a request), must keep `replayed_not_fetched` honest (only
inherited documents are stamped), and must never auto-clear a recall --
the recovered recall stays live until the operator's explicit clear.

## 34. Presence-avoidant person-kind recall seeding (M015/S03)

S03 closes the other half of the recall loop section 32 left open: a
person-kind recall whose person is present in the previous export under
an exact identity key no longer re-seeds a search subject on the next
warm same-base re-run.  A warm re-run otherwise re-seeds every live
person-kind recall and re-pays its search slots for a person the
previous run already found and learned about (MEM339) -- section 31's
2026-11-03 run recalled 13 unique subjects as 17 records, and section
32's 2026-11-04 run recalled 22 subjects as 30 records, all 22
present-and-recovered.  The presence-avoidant seed gate drops those
seeds, name-free, without touching eligibility or the D056 SearchQueue
tier contract: it narrows only WHO is seeded, never how a seed is
searched, and a cold run stays byte-identical to D090.

**What the gate does (and does not).** Before the crawl spends its first
request, `crawl._recall_search_subjects` reads the run's own verdicts
sidecar for live, full-named, person-kind recalls exactly as D090 did.
`crawl._presence_avoidant_seed_gate` then loads the previous export
through the same presence seam S02 uses (`presence.load_previous_export`
+ `presence.presence_by_identity_key`), resolves each seed's canonical
`(given, surname)` key via `person_identity_key` (variant table applied,
D-08 exact, never fuzzy -- INV-02), and suppresses a seed when that key
maps to a present person (≥1 vital fact or edge) AND is not in the
previous run's still-failing loop-integrity bucket.  The bucket comes
from `presence.audit_failing_keys`, which reads the §31 verify-present
audit JSON (`<base>_presence_missing_audit.json`) and returns the keys
whose `verdict == "fix-insufficient"` (facts failing to cite held text,
linked-gedcom false, or family graph missing -- the escalated /
policy-traced loop readings): a present-but-fix-insufficient person must
still re-seed, because presence alone cannot distinguish "present and
recovered" from "present but fix-insufficient".  Suppression is therefore
`present AND not-fix-insufficient`; an absent person always seeds.

Same-base scoping holds automatically: a different base's export (or an
absent index) yields `None` from the loader and the gate returns the
seeds untouched -- a cold run is byte-identical to D090.  The gate is
best-effort by design: a corrupt/unreadable previous export must never
abort the live crawl, so the load degrades to a name-free warning plus
zero suppression, and an absent/corrupt audit JSON degrades to
presence-seam-only (present -> suppress, absent -> seed).  The gate never
clears or creates a recall (D076): a suppressed recall stays live on the
sidecar, and its suppression is logged name-free with its fact_id.

**Zero live requests is structural, not aspirational.** The gate reads
only the previous export's review index, the audit JSON and the sidecar;
it never touches the session.
`tests/test_presence_avoidant_seeding_warm.py` pins this both ways: the
run is driven through a raising-sentinel session (the
`scripts/reexport_cache_only.py` `_NoNetworkSentinel` precedent -- any
`requests` call raises), and the run's own search log is re-read to
assert zero non-`(cached)` live-request lines.  The golden pins are:
(a) a present-person recall is not re-seeded -- zero seeded subjects,
the summary line reports "0 seeded search subject(s)" with the
"not re-seeded: already present" count, and the per-recall
name-free `Presence-avoidant seeding: recall <fact_id> not re-seeded
(already present).` INFO line names only the fact_id; (b) zero live
requests under the sentinel; (c) an absent-person recall still seeds
even alongside a suppressed present recall in the same warm run; (d)
cold-run byte-identity -- a run with no previous export (or a different
base) seeds every full-named recall exactly as D090, with zero
"not re-seeded"; (e) D076 no-auto-clear -- the recalls stay live after
the run.

**The name-free summary line (the protocol S03 reports).** The pass logs
exactly one combined summary line plus one per-suppression line, all
name-free (the recall id is a content digest `missing/<sha1-12>`, and
the sidecar path is the run's own base name):

    Recall seeding: N live recall(s) in <sidecar> -> M seeded search subject(s) (K not re-seeded: already present, F fact-kind skipped, P partial-name skipped).

`K` is the measured saving this slice adds (the not-re-seeded count);
`F` and `P` are the D090 fact-kind and partial-name skips, unchanged.
The run-log summary keeps the "seeded search subject(s)" substring the
missing-person audit's `_RECALL_SEEDING_RE` already matches, so the §31
audit stays forward-compatible.

**Historical baselines (context, not denominator).** The measured
before-gate numbers that motivate the gate, recorded name-free:

    2026-11-03 (§31): 17 live recall(s) -> 13 seeded search subject(s) -- 13 dropped as already present
    2026-11-04 (§32): 30 live recall(s) -> 22 seeded search subject(s) (0 fact-kind skipped, 0 partial-name skipped) -- 22 recovered, 0 fix-insufficient

The 2026-11-04 population is 22/22 present-and-recovered (fix-insufficient
0), so the gate is expected to suppress every one of its 22 seeds on a
same-base re-run -- but that expectation is context for the protocol,
never asserted as the measured result.

**Owed operator step (not fabricated as done).** The real-corpus warm
run is an operator step at the main checkout: it needs the gitignored
reviewed root's export base, review index, documents store, verdicts
sidecar, the §31 audit JSON and the warm `.odessa_cache` (MEM079 -- none
reachable from a worktree), and its output lands in a gitignored tmp
output dir.  This section records the PROTOCOL -- the summary-line shape
and the slots the operator's name-free numbers land in -- and the slots
below stay empty until the operator's run fills them, the same
not-fabricated-as-done discipline as sections 25/28/29, section 31's
transcript and section 33.  The battery has proven the gate green on
synthetic corpora in every direction (present suppressed, absent seeded,
fix-insufficient seeded, same-base scoping, cold-run byte-identity,
corrupt-export degradation, zero live requests under a sentinel), so a
vacuous pass is impossible -- but the real before/after seeding-line
numbers belong to the operator's run, never asserted from this recording.

**Exact operator command shape (main checkout only, MEM079; INV-05 keeps
the real base name, real names and the report JSON in gitignored space).**

    cd <main checkout>
    odessa-tool --given <G> --surname <S> --contact "<contact>" \
        --output-dir <tmp-output-dir> --formats review --yes \
        --max-tree-search-depth 1 --max-requests 5000

  The warm same-base re-run reads the previous `<base>_review.json` +
  documents store + verdicts sidecar + `<base>_presence_missing_audit.json`
  already staged next to the operator's output dir, runs the gate before
  the first request, and writes the fresh export into `<tmp-output-dir>`.
  Recording the summary line's numbers here (and re-reading the search
  log for zero live-request lines) is the only tracked write.

**Baseline slots (owed operator step -- empty until the warm run lands).**

    Recall seeding: <owed: N> live recall(s) in <owed: sidecar> -> <owed: M> seeded search subject(s) (<owed: K> not re-seeded: already present, <owed: F> fact-kind skipped, <owed: P> partial-name skipped).
    (search log live-request lines: <owed: must be 0>)

S03 must keep the zero-live-request guarantee (the gate may never add a
request), must keep cold-run byte-identity to D090 (no previous export
means no suppression), and must never auto-clear a recall -- a
suppressed recall stays live on the sidecar until the operator's
explicit clear.

## 35. Cache-only replay `--on-miss abort` does not abort: CacheMissError is swallowed by run_search's bare except (MEM340, candidate finding)

`scripts/reexport_cache_only.py --on-miss abort` is meant to fail loudly
on the FIRST cache miss, before the replay spends any further work.  It
does not: the abort is swallowed and the replay grinds through every
cache miss to completion, exiting non-zero only via a post-hoc miss-count
check at the end.

**The mechanism.** `_CacheOnlyReplaySession._serve` raises
`CacheMissError` (a ``RuntimeError`` subclass) when ``--on-miss abort``
hits a miss.  The intent is for that error to propagate up through the
crawl to ``main``'s ``except CacheMissError``, which sets ``rc = 1``.
But the error never gets there: ``site.run_search`` wraps its request in
``except Exception`` (the "network/HTTP errors shouldn't kill the whole
crawl" guard), and a ``RuntimeError`` is an ``Exception``, so the abort is
logged as a warning ("Request failed for ... cache miss ... no live
request was issued") and the search returns an empty hit list instead of
propagating.

**The symptom.** With ``--on-miss abort`` the replay completes the whole
crawl against an uncovered cache -- measured here as 1156 cache-miss
search lines across 76 names (M015 §32, 2026-11-04) -- spending the full
replay's CPU instead of failing on the first miss.  The script still
exits 1, but only because ``main`` independently re-checks
``session.cache_misses > 0`` at the end; the intended abort path never
fires.

**Status.** Open -- not fixed, candidate for a future milestone.  The
practical impact is bounded: the gate refuses the replay either way (the
miss-count check makes the script exit 1) and zero live requests stay
guaranteed.  The cost is wasted time on a full replay that should have
short-circuited.  A fix would make ``run_search`` re-raise
``CacheMissError`` (the way it already re-raises ``RequestBudgetExceeded``)
so the abort propagates as designed.

**Closed (2026-11-24):** the fix landed. `site.run_search` now has an
explicit `except CacheMissError: raise` clause ahead of the bare
`except Exception` network guard, so a cache-only replay abort propagates
to the runner's abort handler instead of being swallowed and finishing with
empty results.

## 36. Register sibling/spouse edge derivation (R083): the missing-relationship recall closes to `now_found` offline; the real-corpus before/after is the owed operator step (M022/S05 T01+T02+T03)

The R083 gap was that the columnar vital register parser
(``odessa_tool/registers.py::register_candidates``) emitted only the
crawl subject's own row, its parent-child facts, and each parent's
column-stated sex -- never a ``RelationCandidate`` of any kind.  Two
register rows sharing the same Father and Mother cells therefore both
became nodes (each with parent-child edges to the shared parents) but
never gained a sibling edge between them, and the named father/mother
couple never gained a spouse edge.  A missing-person recall filed as
"X, sibling of an already-present person" consequently answered
``still_missing``: the replayed graph carried both people and both parents
but not the sibling edge -- the gap was the edge alone, never the people.

**What landed (T01+T02).** The register parser now derives two
subject-relative edges from the shared cells (INV-01 preserved):
``sibling`` -- two rows sharing the same resolved father AND mother are
full siblings, emitted when the subject's own row names that parent pair;
``spouse`` -- the father and mother a row names are a couple, derived when
the subject is one of the two parents.  Both ride a memoized per-document
``_relationship_index`` and are emitted as ``RelationCandidate``s, so
``crawl.py``'s relatives loop stores them through the ordinary
sanity/structural gates (INV-03).  Full siblings only: half-siblings
sharing a single parent are deliberately not linked (the shared-parentage
signal alone does not assert full siblinghood).

**Offline closure proof (T03).**
``tests/test_crawl_recall_relationship_proof.py`` builds the previous
export through the real ``export_review`` API with the pre-T02 parser
(sibling/spouse derivation disabled), files a
``record_recall_person(given="Gustav", surname="Steinmark",
relation="sibling", anchor_person_id=<Karl>)`` through the real
``VerdictStore``, and asserts the same recall answers ``still_missing``
under the pre-T02 parser and ``now_found`` under the current engine, with
the replayed graph carrying the sibling edge (the closure is a stored
edge, never a misfiled report).  Name-free (``SYNTHETIC_POOL`` only,
INV-05) and offline; the full suite is green.

**Owed operator step (not fabricated as done; MEM079).** The real-corpus
before/after is an operator run at the main checkout: it needs the
gitignored reviewed root's export base, verdicts sidecar, documents store
and warm ``.odessa_cache`` -- none reachable from the worktree.  The
``still_missing``/``now_found`` recall counts are the observable signal,
measured against the same export and sidecar with the old and the new
register parser respectively.

**Exact operator command (main checkout only; INV-05 keeps the real base
name, real names and the report JSON in gitignored space).**

    # Before the fix (pre-M022 register parser): a missing-sibling/spouse
    # recall report still counts still_missing.
    odessa-tool review-harness odessa_results/<base>_review.json --json

    # After the fix (M022): the same report flips to now_found.
    odessa-tool review-harness odessa_results/<base>_review.json --json

  Compare the ``"counts"`` block: ``"still_missing"`` should fall and
  ``"now_found"`` rise by the number of live sibling/spouse recall
  reports whose asserted edge the register now derives.  A still-open
  relationship recall (verdict ``missing``, ``recall_kind`` ``person`` with
  ``relation`` ``sibling``/``spouse``) in the base-scoped verdicts sidecar
  is what moves.

**Optional gate (D098).** The verdict-ground-truth gate (section 32)
also re-checks every live recall against the replayed export; a recovered
sibling/spouse edge moves its recall from ``recalls-open-work`` to
``recalls-found``, and the floor's ``correct-lost`` must stay 0:

    cd <main checkout>
    python3 scripts/verdict_ground_truth_gate.py \
        --index odessa_results/<base>_review.json \
        --given <G> --surname <S> --contact "<contact>" \
        --max-tree-search-depth 1 --max-generations 5 --max-requests 5000 \
        --on-miss abort --output-dir <tmp-output-dir> --cache-dir .odessa_cache

### Live recrawl follow-up: recorded 2026-11-06 (operator run at the main checkout)

A live recrawl of the reviewed root finished 2026-11-06 (10:33), the
first live run since the R083 register sibling/spouse derivation landed.
Name-free run facts: 251 people / 416 relationships / 8 live requests
(39 served from cache).  The fresh review index lists 269 parent-child,
74 sibling and 35 spouse relationship edges -- the sibling and spouse
edges the register parser now derives from rows sharing resolved
father/mother cells (this section) alongside the pre-R083 family-sheet
and marriage-record edges.  The still_missing -> now_found
recall-closure measurement against this fresh export remains the owed
operator step (MEM079): run ``odessa-tool review-harness
odessa_results/<base>_review.json --json`` at the main checkout and
compare the ``counts`` block -- the live sibling/spouse recall reports
should move from ``still_missing`` to ``now_found`` now that the export
carries the derived edges.

## 37. Family-sheet sibling edges form a star, not a clique: sibling candidates are emitted without birth data, so same-named siblings cannot be disambiguated (INV-02)

**Found on the reviewed root (2026-11-06); name-free here — real data stays in the gitignored `odessa_results/`.**

A Koblenz family sheet lists N children under one couple, and the review
explorer's per-person family view shows only a *star* around whichever
child has a unique name — the other N-1 sibling↔sibling edges are missing.
Measured on the reviewed root: five full siblings produce only four edges
(the unique-named sibling ↔ each of the other four), not the expected
`N choose 2`.

**Root cause — sibling candidates carry no birth data.** In
`extraction.py` `_family_sheet_candidates`, the `is_child` branch emits a
sibling candidate with `add(name, "subject-is-sibling", "sibling",
"family_sheet_sibling")` — *no* `birth_year`/`birth_place`. Spouse
candidates pass them (`birth_year=h_row.birth_year,
birth_place=h_row.birth_place`). So in `crawl.py`'s relatives loop,
`rel_birth_year` is `None`, `resolve_identity_suffix` returns `None`, and
the sibling resolves to the *default* (first-created) node for that name.
When two same-named people exist (two children of the same given name
across two sheets, split by birth data under INV-02), every sibling edge
for that name lands on the default node — and the other same-named
person's edges are dropped. The record-context fallback in `add()` does
not rescue this: the child row *has* its own birth data, it is simply
never passed.

**Reproduction.** `extract_relatives` and queue-less `process_search_hit`
both emit the full clique (verified against the real document); only
`run_crawl` (real queue + `visited_identities` + identity resolution)
drops the non-hub edges, splitting a same-named child into two nodes
(`Identity kept distinct from another same-named person (disambiguated by
birth year/place)`) while the sibling edge attaches to the default.

**Fix.** Pass the sibling's own birth data through `add()` — mirror the
spouse call:

    add(name, "subject-is-sibling", "sibling", "family_sheet_sibling",
        birth_year=sibling.birth_year, birth_place=sibling.birth_place)

plus a synthetic regression test: a family sheet with two same-named
children of different birth data, where the current code drops one
sibling edge and the fix links both.  Milestone M026.

**Related but separate (D121):** one child's source birth year is a
transcription typo (a year ~90 years off), which the chronological check
correctly rejects as a parent edge; that is a source-data correction, not
this code fix.

**Closed (2026-11-24):** the star is now a clique. `_family_sheet_candidates`
emits a `SiblingFact` for every unordered pair of named children in a sheet
(the "Sibling clique (M029)" path), each carrying both siblings' own
`birth_year`/`birth_place` plus identity suffixes -- so same-named siblings
are disambiguated and the full `N choose 2` edge set is emitted, no longer
only the hub-and-spoke star.

## 38. Two still-missing recall reports on the reviewed root: one source typo (INV-03 correct), one death-year identity leak (candidate fix + workarounds ideated)

**Found on the reviewed root (2026-11-06/07); name-free here — real data
stays in the gitignored `odessa_results/`.**

The reviewed root's recall sidecar holds 9 missing-person reports. The
harness re-classifies them as 5 `now_found`, 2 already-present (misfiled),
and 2 genuinely `still_missing`. The two still-missing are two distinct
root causes — one is correct behaviour, one is a real identity-resolution
gap.

### Case 1 — a source birth-year typo (~90y off): INV-03 working as designed

A family-sheet child carries a birth year ~90 years before its parents'
(the D121 typo noted in §37). `check_parent_child` rejects the edge
(`gap -62y < MIN_PARENT_CHILD_GAP_YEARS 12`); the person node survives
with a sibling edge but no parent edges. This is the documented recall
cost of a source-data error — no engine fix links it without guessing
the year (INV-02 forbids). The warning note is recorded on the person.
Workaround D below (correct the source / document the gap) is the only
honest disposition.

### Case 2 — a same-named infant's death year leaks onto the husband's identity

A father's sheet lists **two same-named sons**: the husband (born 1907,
married 1928) and an infant entry whose stated death year (1890)
precedes its own stated birth year (1894) — a died-before-born source
typo. Three layers each independently fail to split them, and the
infant's death year poisons the husband's identity:

1. `_collision_suffix_for` (extraction.py) only detects a child named
after a *parent/grandparent*, never child-vs-child siblings — two
same-named sons get no suffix.
2. `resolve_identity_suffix` (graph.py) checks only `birth_year`/
`birth_place`; the 13-year gap (1907 vs 1894) is inside
`CONFLICTING_YEAR_GAP_THRESHOLD = 18`, so no split.
3. `death_year` is never passed into identity resolution at all
(crawl.py's person_facts loop derives the suffix from birth data only).

Result: `check_lifespan` logs "death year 1890 precedes birth year 1907",
and `check_marriage` rejects the 1928 marriage (`1928 > 1890`). The
parent-child edges to the couple's children survive (they resolve each
parent independently by name+birth), so the symptom is **children linked
to both parents, but the two parents never linked to each other**.

**Second instance of the same defect, more severe (a fused spouse).**
On the same reviewed root one name fuses FOUR distinct women: the
correct wife (b. ~1878–79, d. 1929) plus three different same-named
women from a death register (died 1867, 1871 and 1878 — each a
different person, distinguished by the register's father/mother
columns). The register states no birth year, and the women's birth
years all sit inside the 18y threshold, so `resolve_identity_suffix`
(birth-only) never splits them; the three death years land on the
default node, each recorded only as a "Possible distinct person
merged" note, never acted on. The node ends up with **two husbands**
(the correct one plus another woman's spouse) and three conflicting
death years (`1929` vs `1871`/`1878`/`1867`). Same fix: death data —
and the death register's father/mother columns — must participate in
identity routing.

### Workarounds ideated (against two cautions: don't lower the threshold; defer the full sibling-collision change)

- **A — context-sensitive conflict threshold.** Thread the fact's
  `document_url` into `resolve_identity_suffix` and use a tiny gap
  (≈0–2y) when the two facts come from the *same* document/sheet (same-
  sheet same-name = provably different people), keep 18y across
  documents (transcription noise). Closes case 2 and the general
  same-sheet sibling merge without globally shrinking the knob.
- **B — death-data identity signal (the targeted fix).** Extend
  `resolve_identity_suffix` to accept `death_year`/`death_place` and
  treat a death-before-birth (the fact's own, or vs the existing
  identity's birth) as a split. Minimal, closes case 2, touches neither
  the threshold nor sibling machinery. Residual: two *living* same-named
  siblings (no death data) still merge.
- **C — sibling-pair collision suffix, scoped to death data.** Extend
  `_collision_suffix_for` to child-vs-child, but only when at least one
  colliding child carries death data (the dead-child/reuse-name pattern
  — a child who died early, then a same-named later child). Cheaper than the fully-general
  sibling collision; defers two-living-same-name (no signal exists, so
  it is correctly left for a human merge).
- **D — no code.** Correct the source typos and/or record the gap; the
  recall report plus the harness `still_missing` are the durable signal.
- **E — death-register parent columns as identity disambiguator.** Death
  records (the "Neu Arcis Death Records 1861–1880" register) state a
  death date plus father/mother columns but no birth year. Use those
  parent columns to disambiguate same-named deceased people whose death
  facts otherwise all route to the default node — the fused-mother case
  (four distinct women) is exactly this. Closes what B alone cannot,
  because there is no birth data to split on.

**Recommendation:** ship **B** (death-data signal — closes Case 2's
death-before-birth) and **E** (death-register parent columns — closes the
fused-mother case, where the register carries no birth year) together as
the one milestone that fixes this issue; then A as the follow-up for the
living-sibling residual, C-scoped as a lower-cost alternative to A if the
change should stay in extraction.py. D for case 1 and as the permanent
safety net.

### Residual after M032/S01 — the cross-document same-place death-before-birth gap

M032/S01 shipped the death-data split at two layers, now deliberately
**asymmetric**:

- **extraction merge (same-document).** `extract_relatives`'s cross-row
  merge splits two same-named facts on death-before-birth *without* a
  place guard, so a father's sheet listing two same-named sons from the
  same village (the §38 Case 2 shape) splits correctly at extraction.
- **`resolve_identity_suffix` (cross-document).** The death-before-birth
  signal is gated on `_fact_positively_agrees_with_variant`, which returns
  True when the fact and the default share a birth *place* even when their
  birth years differ. So two same-named people from the same village whose
  facts arrive in *different* documents — one died before the other was
  born — are still fused: the death leaks onto the default identity and
  `check_marriage`/`check_lifespan` reject the later marriage.

The same-place guard is a real judgment call: "same place = one person
with a death-year typo" vs. "death-before-birth = two people". It
protects against over-splitting a single person whose death year is a
source typo, but it also misses the cross-document same-village case. Left
open deliberately: decide whether death-before-birth should override
place-agreement (aligning `resolve_identity_suffix` with the extraction
merge), or keep the asymmetry and record it as intended.

### M070/S02 record -- death-before-birth overrides a birth-PLACE-only agreement (2026-11-26)

`resolve_identity_suffix` now lets the physical impossibility outrank a shared
birth place when both sides state a birth year AND those years differ. Two
same-named people from one village whose facts arrive in different documents
therefore split instead of fusing their death years, aligning the
cross-document resolver with the extraction merge. The boundary stays narrow:
equal stated years, or a missing year on either side, keep the M047/S03
data-error reading (one node plus the reviewable death note). Pinned by
`tests/test_identity_death_place_override.py`; the existing death-only,
death-event, mint-guard and Gottlieb-shape batteries stay green.

### M047/S03 record — a death-only discrepancy no longer splits an otherwise-identical identity

A person's identity is now **death-only-provenance-aware**: when two
documents already agree on name + birth date + birth place and differ
only on a death datapoint (a death year beyond the conflicting-year gap
threshold, or a `normalize_place`-unequal death place), the two facts stay
on **one** node. The death conflict is recorded as a reviewable
"Sources disagree on death year: …" / "Sources disagree on death place:
…" note (both values, "Verify against the source documents") instead of
the old "Possible distinct person merged: conflicting death year … --
likely two different same-named people" note, which misread one person
with a death-datapoint source error as two people. No death field (or
death-derived suffix) can mint a split when the birth data agrees; a name
or birth conflict still splits exactly as before, and the M032
death-before-birth split is untouched (the residual above stays open).

Offline disposition census over a deterministic synthetic corpus
(`scripts/measure_death_only_identity_split.py`, the S01 measure-script
pattern; no names, no network, no cache): **8 cases -> 5
`merged_one_node_with_note`** (3 death year, 2 death place) and **3
`split`** (2 birth year, 1 birth place), every observed disposition
matching its designed category. Graph-level matrix and the end-to-end
family-sheet shape are pinned by `tests/test_identity_death_only_split.py`
and `tests/test_crawl_gottlieb_shape.py`.

Expected observable effect on the existing identity-defect census: a
**drop in `scripts/report_identity_defects.py`'s `name_birth_collisions`**
count, because the hollow-duplicate shape (the same-named duplicate that
existed only on a conflicting death year) is gone; the M032
death-before-birth split is unchanged, so counts fed by genuine
birth conflict do not move. The real-corpus re-measure against a fresh
operator export is an **owed operator step** (the M032/M042 pattern): the
baseline table in section 41 is the value to compare against, and no
number here is a real-corpus measurement.

**M050/S03 amendment -- the P240/P249 death-event split (R099).** The
paragraph above is scoped to identities whose name + birth data agree.
Two death records for the same name are a second identity when the death
event is the *only* dated anchor either identity has: ``resolve_identity_suffix``
now returns the canonical death-year suffix when both sides state no
birth year and their death years differ (1876 vs 1878 -> two nodes, each
carrying its own death date and the fixed identity-kept-distinct note).
A same-year day/month difference remains one death event reported twice
(plurality note, one node), and a birth-anchored identity keeps the
M047/S03 note-only policy above -- so the Gottlieb shape and the
Heinrich lifespan repeat are unchanged. Pinned by
``tests/test_identity_death_event_split.py`` (split, same-year, both
precedence guards, death-only merge, unparseable year) with the
birth-anchored side still in ``tests/test_identity_death_only_split.py``
and ``tests/test_crawl_gottlieb_shape.py``. The old
``test_death_data_identity_signal.py`` expectation that a birth-less
identity's conflicting death year never splits was the policy this
amendment reverses, and now pins the split instead.

## 39. Register parent→child edge derivation (R083 follow-up): the child named only in a parent's register row is now minted and enqueued (M036/S01+S02)

Section 36 closed two of R083's three missing-relationship directions:
the sibling edge between two rows sharing resolved Father/Mother cells,
and the spouse edge between the couple those cells name.  It stopped
short of the third: the **parent→child** edge from a parent cell to the
row's name cell.  The gap's shape is a person whose name appears in no
register row of its own -- it occurs only as the name cell of a parent's
register row, the row in which the crawl subject is the Father or Mother
cell.  Before M036 the parent's visit derived the spouse (the other parent
cell) but dropped the row's name cell, so the child was never minted or
enqueued: absent from the GEDCOM export, the review explorer, and
therefore from any recall filed against it -- ``still_missing`` forever,
because the person never existed in the replayed graph.

**What landed (M036/S01).** ``odessa_tool/registers.py::register_candidates``
now emits a ``register_child`` ``RelationCandidate`` for every row whose
name cell names the subject's child, i.e. each row in which the subject
appears as the Father or Mother cell.  It reuses
``role="subject-is-parent-list"`` -- an existing role, already in
``graph._SUBJECT_IS_PARENT_ROLES`` -- so ``build_relationship`` maps it to
subject=parent / relative=child and ``crawl.py``'s ordinary relatives loop
mints and enqueues the child (no new role, and no change needed to
``_relationship_index``, whose ``spouses`` map already carries the row's
``child_row``, nor to ``graph.py``, ``review_harness.py`` or
``crawl.py``).  The candidate carries ``pattern_name="register_child"``,
``confidence=0.85``, ``evidence_snippet=child_row.raw[:400]`` and the
child's **own** ``birth_year``/``birth_place`` (not the subject's -- a
parent cell states no birth data), so the child is minted with the birth
data from its own row.

Two properties keep the emission safe and deterministic.  Iteration is
sorted by ``(normalized name, child_row.raw)``, matching the sibling and
spouse loops, so candidate order is byte-stable across processes (Python
set iteration is hash-randomized); a ``seen_children`` dedup keyed on
``(normalized name, birth_year, birth_place)`` suppresses byte-identical
rows while preserving two same-named children with distinct birth data
for identity resolution (INV-02).  A self guard skips a child whose
identity resolves to the subject's own key -- a "junior" named for the
subject, whose row also names the subject as a parent, must not derive a
self parent-child edge.  INV-01 holds: the derivation is subject-relative
and fires only when the subject is one of the row's parents, never from
another person's row.

**Offline closure proof (M036/S02).**
``tests/test_crawl_register_child.py`` (5 tests) drives
``crawl.process_search_hit`` queue-less over a synthetic five-child
register in which neither parent has a name row of its own.  A
father-cell-only subject mints the child with the child row's own birth
year; the parent→child edge is stored with the subject in ``person_a``;
replaying both parents gives the child parent-child edges to both;
replaying the child alone emits no self parent-child edge; and a subject
who is no row's parent emits no ``register_child`` candidate at all.
``tests/test_crawl_register_child_proof.py`` (1 test) is the end-to-end
recall replay-acceptance: the pre-S01 engine is reproduced by filtering
``register_child`` candidates out of ``registers.register_candidates``,
that export lacks the child while still carrying both parents (the spouse
derivation intact), ``record_recall_person(..., relation="child")``
answers ``still_missing`` under the pre-S01 engine and ``now_found`` under
the current one, and
``review_replay.replay_graph(export).parent_child_pairs`` carries both
parent→child edge keys -- a stored relationship, not a misfiled report
(the MEM402 convention).  Name-free, ``SYNTHETIC_POOL`` only for the
concrete example family (the ``Steinmark``/``Quellenfeld`` names, INV-05),
and offline; the full suite is green.

**Scope/closure note.** This is the R083 follow-up to section 36, which
remains the parent finding for the register-derivation family.  No
real-corpus operator step is owed by M036/S01 and M036/S02 (both record
"Follow-ups: None"): the milestone's acceptance is the offline, synthetic
recall proof above, not a live ``still_missing``→``now_found``
measurement.  A future live run against the reviewed root may confirm the
shape in real data, but nothing in this milestone depends on it.

## 40. Variant-conflation cross-link in the register sibling/spouse derivation (R083 follow-up, M037/S01+S02): both derivations now key on the subject's own identity; the identical-birth-data residual stays open

Section 36 landed the register derivations that close R083's missing
sibling and spouse edges, but both were keyed on the name alone -- the
**variant-conflation** the given-name variant table performs, which
collapses two same-named people onto one key -- rather than on the
subject's identity.  Two same-named people in one given-name variant
group -- the shape the name-only identity rule (INV-02) already has to
keep apart everywhere else -- therefore both matched the subject key.
The sibling derivation gathered
``sibling_keys`` from ALL ``matching`` rows, so the subject's parent pair
AND the other same-named person's parent pair both went in, and the
subject was linked to the other person's full siblings as well as its
own.  The spouse derivation read ``spouses.get(want)`` for the same
conflated name, so it emitted every couple whose parent cell resolved to
that name, including the other person's spouse.  The result was a
cross-family link -- edges between people who are not related at all.

Concretely, a register carrying two ``Weber, Anna`` rows (both in the
same given-name variant group, born 1892 and 1906 to different
Father/Mother couples, each with a co-child of its own) made the 1892
subject a sibling of the 1906 family's co-child and a spouse of the 1906
subject's husband.  Those are cross-family edges that must never exist.
Names here are ``SYNTHETIC_POOL`` examples only (INV-05).

**What landed (M037/S01).** The subject's already-resolved birth data
(``person.birth_year``/``person.birth_place``) is threaded from
``crawl.process_search_hit`` into ``extraction.extract_relatives`` and
on to ``registers.register_candidates`` as optional keyword arguments,
defaulting to ``None`` so every direct call site keeps its old behaviour.

- **Siblings are scoped to the subject's OWN rows.**
  ``sibling_sources`` is restricted to the ``matching`` rows
  ``_consistent_with_subject_birth`` accepts.  That comparator is the
  same two comparisons ``_separable`` makes and excludes a row only when
  the row POSITIVELY disagrees with the threaded identity: a different
  birth year (``_YEAR_RE``) or a different normalized birth place
  (``normalize_place``), and only when both sides state the field.  A row
  that states no birth data is deliberately kept -- absence of evidence
  is not a contradiction, so death-kind register rows (which state death
  data only) do not lose their sibling derivation.  ``sibling_keys`` is
  then the parent pairs of the subject's own rows alone, so the other
  same-named person's parent pair never enters.
- **Spouses are WITHHELD under ambiguity.**  A Father/Mother cell states
  no birth data, so a couple it names cannot be attributed to one of two
  same-named identities by birth data.  When the register carries two or
  more distinct same-named identities -- the ``_provably_different``
  partition giving ``len(distinct) >= 2``, or the threaded birth data
  contradicting all but one of the ``matching`` rows
  (``birth_data_separates``) -- the spouse derivation is withheld rather
  than guessed (INV-02: a withheld edge, never a wrong one; INV-03 keeps
  the person and every other derived edge).  The refusal is logged at
  DEBUG with the ``ambiguous-same-name-spouse`` refusal code and the
  document URL.  This holds even when the threaded birth data narrows the
  name rows to one identity: the ambiguity lives in the parent cells,
  which that narrowing cannot touch.
- **Unchanged paths.**  A single-person register keeps both derivations,
  and the parent-cell-only subject whose ``matching`` is empty keeps
  today's spouse derivation; nothing is over-withheld.

**Crawl-level proof (M037/S02).**
``tests/test_crawl_same_name_cross_link.py`` (5 tests) drives the real
engine seam ``crawl.process_search_hit`` queue-less -- extraction,
identity resolution, the sanity/structural gates and the graph mutations
are all production code -- over a synthetic two-couple register with two
same-named subjects.  Assertions are on the SET of edge-endpoint names,
never on node counts: identity resolution is asymmetric between the two
directions (the subject's node carries the pre-set birth year, a
same-named row mints its own by suffix), so a count says nothing about a
cross-link.  The 1892 subject derives only its own co-child as a sibling
(``{Pauline}``) and never the 1906 family's; the 1906 subject
symmetrically derives only its own (``{Emma}``); neither subject gets a
spouse edge while both couples' children are still linked as children
(the withholding is narrow); and a single-person register keeps both a
sibling and a spouse edge.  The non-vacuity control is the
no-pre-seeded-birth-data replay of the same fixture, which reproduces the
legacy conflated sibling set ``{Pauline, Emma}`` -- proving the cross-link
the scoping removes is real, not hypothetical.  The layer-local battery
``tests/test_register_same_name_derivation.py`` covers the same shapes
directly at ``registers.register_candidates``: sibling scoping, the
withhold-and-log path (asserted to emit ``ambiguous-same-name-spouse``),
the unambiguous single-person register, the parent-cell-only subject, and
the ``None``-default backward-compatible shape.  Both batteries are
offline, name-free, ``SYNTHETIC_POOL`` only (INV-05), and the full suite
is green.

**Residual.**  Two extraction-layer residuals remain, both deliberate:

1. With no threaded birth data (the ``None`` default) the legacy
   conflated behaviour is preserved for backward compatibility -- every
   direct ``register_candidates`` call site and any crawl that reaches a
   register hit before the subject's birth data is resolved keeps the old
   all-``matching`` derivation.  The crawl seam threads whatever the node
   already carries, which is why S02 merges the birth year before the
   seam call.
2. The sibling scoping cannot disambiguate two same-named rows that carry
   IDENTICAL birth data (same year AND same place): no birth signal
   exists to split them, so ``_consistent_with_subject_birth`` accepts
   both, both parent pairs stay in ``sibling_keys``, and the sibling
   cross-link persists for that shape.  This is the same INV-02 boundary
   the rest of the identity machinery draws: split only what the data
   itself keeps apart.  (The spouse derivation's own withhold is driven
   by the ``_provably_different`` parent-cell partition, not by birth
   data, so it is unaffected by this residual.)

No real-corpus operator step is owed by M037/S01 and M037/S02 (both
record "Follow-ups: None"): acceptance is the offline synthetic proof
above, matching the M036/S01+S02 closure note in section 39.  A future
live run against the reviewed root may confirm the shape in real data,
but nothing in this milestone depends on it.

### M070/S03 record -- the identical-birth sibling residual is a pinned boundary (2026-11-26)

Two same-named register rows stating identical birth data (same year AND same
normalized place) cannot be split by any birth signal. The M042/S03 multi-pair
withhold declines to attribute either parent pair, so no cross-family sibling
edge is emitted; the spouse derivation's parent-cell withhold is unchanged.
This is the deliberate INV-02 boundary (a human merge in Gramps), recorded in
`registers._consistent_with_subject_birth` and pinned by
`tests/test_register_same_name_derivation.py::test_identical_birth_data_keeps_the_sibling_cross_link_as_a_bound`.
No comparison was relaxed.

## 41. M042 measured outcome: the review-verdict identity fixes, the identity-defect census before/after, and the bounded grandparent-only discovery policy (M042/S01-S06, 2026-11-09)

This is the milestone's measured record: the one place that carries the
census baseline, what each review-verdict mechanism became, and the
explicit default decision for the parent-cell (grandparent-only) discovery
gap.  It closes the operator-scratchpad finding of 2026-11-08 by pointing
at the offline reproduction recorded here; the real-corpus confirmation is
the operator step listed at the end.

### Identity-defect census: baseline and what M042 changed

The measuring instrument is `scripts/report_identity_defects.py` (offline,
read-only, name-free, deterministic; M042/S02).  Its recorded baseline is
the Nov 2026 full operator export, carried in the script's module
docstring:

| counter | Nov 2026 baseline |
|---|---|
| `sibling_pairs_without_shared_parent` | 167 of 3,992 sibling pairs |
| `name_birth_collisions` | 91 collisions / 192 nodes / 3 identical parent sets |
| `third_parent_rejections` | 662 |
| `duplicate_relationship_rows` | 893 extra over 702 pairs |
| `people_with_more_than_two_parents` | post-baseline (first measured run is the baseline) |
| `placeholder_surnames` | post-baseline |
| `given_names_with_digits` | post-baseline |
| `impossible_parent_child_gap` | post-baseline (added in M042/S04) |

The exact command line (a fresh worktree has no export: `odessa_results/`
is gitignored operator state and no export ships with the repository, so
`<base>` below stands for a locally produced one, and `<stamp>` for its
run log):

```
python3 scripts/report_identity_defects.py \
    --export-dir odessa_results \
    --log odessa_results/search_log_<stamp>.txt \
    --with-baseline
```

**Before/after status.**  M042/S03-S05 fixed the mechanisms offline; their
acceptance is the synthetic regression battery, not a live re-measure, so
this section records the baseline and the mechanism closures rather than
invented post-fix corpus numbers.  The real-corpus before/after is the
owed operator step: re-run the census over a fresh export produced by the
current code and record the five counters beside the table above.  The
M041 malformed-name counters (`given_names_with_digits`,
`placeholder_surnames`) remain post-baseline because M041 (R085, the
fused-year/placeholder name recovery) has not landed in this worktree;
the census already counts them, so the same operator run records their
baseline.

### Review-verdict mechanisms: closed, and X0 kept

The 18 operator verdicts reduce to seven mechanisms plus one non-defect.
Each now has a name-free synthetic regression fixture in
`tests/test_review_verdict_regressions.py` (20 passed, zero strict-xfail
markers):

- **A1 / A2** (M042/S03): register sibling derivation is scoped to the
  one parent pair of the row that became the document subject (multi-pair
  withholds with a DEBUG refusal), and conflict routing re-derives the
  candidates with the routed identity's own birth data.
- **B1** (M042/S05): a child born before the parent's later marriage is not
  attached when an earlier recorded union accounts for the birth
  (`sanity.check_marriage_before_child_birth`).
- **C1** (M042/S05): an indexed split identity keeps its own birth place;
  a later conflicting value is recorded as an evidence note, never merged.
- **D1 / D2** (M042/S04): a third parent splits the child onto a
  parent-pair-specific identity instead of being rejected; a same-name
  fusion no longer turns a sibling into a parent, and parent-pair data
  settles the contradiction with explicit notes on both endpoints.
- **E1** (M042/S05): the family-sheet spouse edge already routed the
  candidate's stated birth data to `resolve_identity_suffix`; verified
  already-correct and pinned with its data-less control.
- **X0** remains expected behaviour: disagreeing birth-year sources keep
  the plurality value and warn; it is pinned, not "fixed".

Command:

```
python3 -m pytest tests/test_review_verdict_regressions.py -q
```

### Grandparent-only discovery (R089, M042/S06): the explicit default decision

**The gap.**  A person named *only* by a parent cell -- a family-sheet
`father:`/`mother:` grandparent row or a register Father/Mother column --
is created as a person and linked by one edge, but is enqueued at
`depth + 1`.  At the hop-gate boundary (`--max-tree-search-depth 1`, a
parent cell read on a document processed at depth 1) they fail the gate and
are never searched, so the children on their own family sheet never enter
the graph.  This is the 2026-11-08 operator-scratchpad finding (no
"Searching for" line for a person present only as a father: row; their
children absent while the parent edge exists), reproduced offline in
`tests/test_crawl_grandparent_discovery.py`.

**The decision: a bounded discovery-class allowance, not a general
exemption.**  `--search-discovered-parents` (default **1**) grants the
parent-cell-only class up to N extra relationship hops beyond
`--max-tree-search-depth`, still capped by `--max-generations` and the
request budget.  `0` restores the pre-M042/S06 eligibility exactly and is
the rollback switch and the test control.  Only the parent side of a
`ParentChildFact` whose parent is named only by a parent cell
(`ParentChildFact.parent_cell_only`) gets the allowance; an ordinary
family-sheet child fact's parents (the sheet's own husband:/wife: rows) do
not, which keeps the direct-first/bfs vs ancestors-first eligibility
relationship and the D090 terminal-recall-seed contract intact.

**Why not the wider option.**  Two candidates were measured on a synthetic
four-generation parent-cell-only chain (`--max-tree-search-depth 1`,
`--max-generations 5`):

| variant | people searched | people in graph | relationships | documents read | searched depth distribution |
|---|---:|---:|---:|---:|---|
| pre-fix (bound 0) | 4 | 6 | 8 | 2 | 0:1, 1:3 |
| **bounded knob (default 1)** | **6** | **9** | **16** | **4** | **0:1, 1:3, 2:2** |
| generation-gated exemption (no hop allowance) | 9 | 11 | 23 | 6 | 0:1, 1:3, 2:2, 3:2, 4:1 |

The generation-gated exemption (option (a) in the slice plan) searches
every parent-cell-only generation within `--max-generations`, i.e. it
climbs to generation 5 regardless of hop depth -- on this fixture, three
extra people and two extra documents over the bounded knob, and it would
do the same for every lateral parent within the generation bound.  The
bounded knob closes the measured recall gap (the grandparent and their own
family sheet are reached) with exactly one extra hop and stops there, so
the default is the bounded knob.  The measured graph delta is on the
synthetic chain only; the real-corpus delta is part of the operator run
below.

**Tests (offline, synthetic pool names only, INV-05).**

```
python3 -m pytest tests/test_crawl_grandparent_discovery.py -q
python3 -m pytest tests/test_crawl_budget.py tests/test_search_order.py tests/test_search_walk_golden.py -q
```

The battery pins the fix (grandparent searched, their family sheet's
children present), the non-vacuous control (`--search-discovered-parents
0` reproduces the miss), the literal two-sheet boundary (a grandparent on
the subject's own sheet was already searchable at hop 1), and the
budget-bound control (the extra hop stops one generation short of the next
parent-cell generation).  No cache key or on-disk state changed; the
extraction golden diff is additive-only (`parent_cell_only`).

### Owed operator step

With a warm `.odessa_cache` and a fresh export from the current code,
re-run the census command above and record the five counters beside the
baseline table, then re-run a bounded crawl against the reviewed root and
compare people / relationships / requests / searched-depth distribution
with and without `--search-discovered-parents 1`.  The offline proof is
complete and green; this is the real-corpus confirmation only.

## 42. Verdict carry-forward migration: offline battery green, the real-corpus dry-run baseline still owed (M048/S02, 2026-11-10)

**What shipped (M048/S02).** `scripts/migrate_verdicts_carry_forward.py`
re-binds live verdict records from a previous cycle's `fact_id`s to the
current export's ids by looking up the record's own stored `stable_key`.
It is offline, dry-run by default, append-only, and idempotent: a record
is carried only when the key resolves to exactly one current fact
(`gone` / `ambiguous` are reported and never guessed, and a record with
no stored key is `unverifiable` rather than back-filled from the shifted
index).  `--apply` writes a byte-for-byte `<sidecar>.pre-carry-forward-<UTC>`
backup before appending, preserves each record's original `recorded_at`
so provenance and newest-wins ordering survive, and re-runs as a no-op.
The report is name-free (INV-05); `--fact-ids-file` writes id pairs only.
See the README's "Carrying verdicts across a re-crawl" subsection for the
operator procedure.

**Re-run convergence (M048/S02/T04-T05).** The planner guards every
carry against the target's own live last-wins record: a record is carried
only when that live record is **older** than the record being carried.
An equal-timestamp content tie keeps the live record, as does a strictly
newer live record, so a superseded duplicate can never resurrect as the
newest line and an operator's fresher manual re-review is never
clobbered.  Consequence: once the first `--apply` has run, a second or
third `--apply` exits 0 with `appended=0` and writes no backup; the
target's live content never changes after the first apply.  The
operational smoke in `tests/test_migrate_verdicts_carry_forward.py`
exercises a two-person corpus combining a superseded duplicate, unique
stranded carries, `gone`, `cleared`, a recall report and an
`unverifiable` record; it also pins the `--apply --dry-run` conflict
(exit 2) and the stale-sidecar abort (exit 3, no write).

**Residual: the real dry-run baseline.** The isolated milestone worktree
has no `odessa_results/` and no `.odessa_cache/` (both gitignored, and the
project tree contains no `*_review_verdicts.jsonl`), so the T03 step that
runs the tool against
`odessa_results/Musterberg_Lydia_review_verdicts.jsonl` +
`odessa_results/Musterberg_Lydia_review.json` could not be completed here.
The milestone's measured starting point (48-ROADMAP.md) remains the
reference: 6,134 people, 467 resolved verdicts, 93 applied to the wrong
fact/person via a recycled id, 223 stranded although their stable key
still matches (`175 relationship`, `25 marriage`, `21 person`,
`2 warning`), and 31 genuinely gone.  Note `3,704` keys map to more than
one current fact (max 24), so a non-trivial `ambiguous` count is expected
by design and those records need manual review.

**Owed operator step.** From the project root with a real export present,
run the dry run, record the name-free `carried` / `ambiguous` / `gone` /
`drifted` / `already_bound` / `superseded` counts beside the baseline
above (optionally with `--fact-ids-file`), inspect them, then `--apply`
only if they look right and re-run twice to confirm `appended=0` and no
new backup.  The expected final dry-run/apply counts for a synthetic
corpus are recorded in the M048/S02/T05 task summary; the real-corpus
numbers are the still-owed baseline.  Do not apply against a sidecar
whose verdicts have not been inspected.

## 43. Path-independent person identity: wired end-to-end, the real-corpus re-measure still owed (M048/S03-S04, 2026-11-10)

**The contract (D150, recorded in `odessa_tool/person_identity.py`).**
The cross-crawl identity is the person's **content**, not their
discovery-order handle.  It is built from two parts:

- the INV-02 name key -- `normalization.person_identity_key(given,
  surname, variant_table)`, i.e. normalization plus the curated variant
  table, exact match only, **never** edit distance; and
- the stated birth/death data, canonicalized the way
  `graph._canonical_identity_suffix` canonicalizes an identity suffix (a
  3-4 digit year run out of any date text, otherwise the normalized
  place), kept positionally distinct for birth/death year/place.

`stable_person_id(...)` is the sha1 content digest of those canonical
parts.  Two calls with identical content return the identical id; a
different birth year, place, name, or death datum returns a different
id.  The derivation is a pure function -- no crawl state, no order, no
`P<n>`.  **S03 shipped the contract unwired; S04 adopted it additively**
(see "S04 wiring" below), and `P<n>` remains the in-run handle.

**S04 wiring (D150/D151).** `PersonGraph.person_stable_id(person)`
computes the contract digest on demand from the person's final fields
(never cached at `_new_id` time, because birth/death data arrives later
through `merge_person_attrs`).  It is exposed additively everywhere a
reviewer or downstream tool reads a person: a `stable_id` column beside
`id` in the people CSV, a `1 _STID` line in every GEDCOM INDI record, a
`stable_id` node attribute in the graph exports, and `stable_id` on each
review-index person entry.  Each review-index fact also carries a
`stable_fact_id` derived from stable person ids (person `stable/field`,
relationship and marriage from the two endpoint stable ids, warning
re-keyed on the stable id), and `review_verdicts.stable_fact_id_for_fact`
mirrors `stable_key_for_fact` for resolvers.  New verdict and recall
records persist `stable_fact_id`; `scripts/reanchor_verdicts_by_stable_id.py`
re-anchors live verdicts by it (dry-run default, append-only, byte-for-byte
backup, idempotent), using the legacy `stable_key` only for records that
predate the field and never back-filling an id from the current index.
`P<n>`, the existing fact ids, the export schema versions, and the review
render parity contract are unchanged.  The end-to-end invariance proof is
`tests/test_cross_strategy_stable_ids.py` (real orchestrator, stubbed
transport, two strategies: the same content keeps the same stable id while
`P<n>` handles renumber).

**The measuring instrument.** `scripts/measure_person_identity.py` reads
an exported `<base>_people.csv` (the `id`, `given_name`, `surname`,
`birth_year`, `birth_place`, `death_year`, `death_place` columns) and
prints a name-free, deterministic report:

- `people` -- rows read; `unmatchable_people` -- rows missing a given
  name or surname after normalization (D-08: excluded from every
  grouping, since a partial name must never match);
- `distinct_name_keys` / `name_collisions` -- INV-02 `(given, surname)`
  keys, and how many are shared by more than one person;
- `distinct_identity_keys` / `identity_collisions` -- full identity
  keys, and how many are shared by more than one person.  This is the
  **residual collision**: same name *and* same stated (or absent)
  birth/death data.  It is not a bug to fix; INV-02 deliberately leaves
  those duplicates for a human to merge rather than guessing a split.
- `merged_person_ids` -- distinct person ids that share their stable id
  with at least one other person (a *k*-person group contributes *k*,
  not *k-1*).  Note the unit difference: `identity_collisions` counts
  **groups**, `merged_person_ids` counts **people involved**.
- Every count is paired with an exact `x/y` rate.  No timestamp, name,
  place, person id, or input path is printed; two runs over the same CSV
  are byte-identical and row order does not change a count.

**Measured synthetic prototype (pinned by
`tests/test_measure_person_identity.py`).** A nine-row INV-05 synthetic
corpus -- two mentions of one person with identical 1896/Friedenstal
content stated two ways, a same-named b.1899 split, two same-named rows
with no birth data, a variant-spelled surname pair, one unmatchable
row, and one unique undated row -- measures:

| Counter | Value | Rate |
| --- | --- | --- |
| people / unmatchable | 9 / 1 | -- |
| distinct name keys / name collisions | 3 / 2 | 2/3 |
| distinct identity keys / identity collisions | 5 / 3 | 3/5 |
| merged person ids | 6 | 6/8 |

The three residual collisions are exactly the shapes the contract must
state honestly: the two identical-content duplicates, the two undated
same-named rows, and the variant-spelled pair.  The b.1899 row splits
cleanly onto its own id.

**Recorded real-corpus baseline (restated, not re-measured here).** The
isolated M048 worktree has no `odessa_results/` and no `.odessa_cache/`
(both gitignored), so the census has **not** been run against the real
export yet.  The milestone's measured starting point (`48-ROADMAP.md`,
`48-CONTEXT.md`; 2026-11-09 Musterberg_Lydia export) remains the reference:

- **6,134 people** in the export;
- **3,704 stable (fact) keys map to more than one current fact** (9,512
  facts, maximum multiplicity **24**);
- the three-node shape from the milestone context: two same-named people
  with identical 1896/Friedenstal birth data plus one with birth year
  1899 -- i.e. one name key containing one residual-collision group of
  two and one correctly split person.

**Unit caveat, stated explicitly.** The 3,704 figure counts **verdict
stable keys** across all fact fields/types (person, relationship,
marriage, warning), not people; the census counts **people** per
name/identity key.  The two
numbers therefore bound each other only loosely -- 3,704 is not "3,704
people who Siedkamp merge", and its `max 24` multiplicity is a property of
fact keys, not of a person-identity collision group.  Only the operator
re-measure below turns the baseline into the census's own unit.

**Interpretation.** The contract resolves most name collisions: rows
sharing a name but differing in a stated year/place become distinct
identity keys (the b.1899 split).  What it cannot distinguish -- same
name *and* identical or wholly absent birth/death data -- is reported as
`identity_collisions` and `merged_person_ids`, the duplicates a human
merges in Gramps.  The census makes that residual a measured number on
a given export instead of an assertion, and the `x/y` rates show whether
the residual is a long tail or a systematic gap.

**Owed operator step.** The S04 wiring is in place but the isolated M048
worktree still has no real export, so the real-corpus census remains the
recorded baseline above rather than a re-fabricated number.  From the
project root with a real export present:

```
python scripts/measure_person_identity.py odessa_results/Musterberg_Lydia_people.csv
```

Record the name-free counters beside the baseline above (the report
contains no personal data, so the counts themselves are safe to commit;
the CSV is not -- `odessa_results/` stays gitignored).  This is still the
before/after check that S04's adoption did not change the measured
collision rate: the stable id is additive, so the census over the new CSV
(which now also carries the `stable_id` column) should reproduce the same
people/identity-key counts as its pre-wiring baseline.

## 44. Kinship census: the measured baseline, and why it is measurement only (M043/S01, 2026-11-09)

Every crawl now ends its log with a read-only `Kinship from <root>:` census
block (`odessa_tool/kinship.py` + `crawl._log_kinship_census`):
blood relatives, spouses of blood relatives, people connected only through
marriage, and people not connected. `--kinship-detail` adds one per-person
line (degree, removal, term, name) and is opt-in because it carries names.

### The measured baseline (Nov 2026 full crawl of the reviewed root)

| class | count |
|---|---|
| blood relatives (includes the origin as its own degree-0 relative) | 419 |
| spouses of blood relatives | 81 |
| connected only through marriage (no blood path) | 1,587 |
| not connected | 1,060 |

Degree table for the blood relatives by `degree = up_root + up_person`
(degree >= 1, so the origin's own `self` row is not in it):

| degree | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |
|---|---|---|---|---|---|---|---|---|---|
| people | 6 | 11 | 23 | 37 | 87 | 154 | 81 | 14 | 5 |

The table sums to 418: the headline 419 includes the origin (degree 0,
`self`), the four class counts partition all 3,147 people, and 419 + 81 +
1,587 = 2,087 is exactly the origin's undirected connected component.
62 blood relatives are reachable by more than one degree (endogamy /
pedigree collapse); the minimum degree is kept and all paths are retained,
so the whole census is a floor, not a unique answer.

A warm-cache re-run of the reviewed root must reproduce these numbers, or
state its delta honestly. The measured numbers come from the milestone
analysis carried in `REQUIREMENTS.md`; this section is their durable,
name-free home.

### Why this is measurement only

Hop distance and kinship distance diverge sharply on this corpus (people at
2 hops range from degree 3 to degree 6, and 1,587 connected people have no
blood path at all), so a relationship-distance stop threshold cannot be
guessed. The census supplies the distribution from which that threshold
can later be chosen. It is deliberately **not** a stop itself: no crawl
bound, eligibility gate, search order, cache key, request count, or
existing export changed. The DOT/CSV kinship exports (S02) are the other
half of the same measurement.

### The two files (M043/S02)

Every crawl now writes `<base>_kinship.csv` and `<base>_kinship.dot` into
`--output-dir` (suppress both with `--no-kinship-graph`). Both are derived
from the same memoized classification as the census block:

- **`<base>_kinship.csv`** -- every person, one row, columns
  `id,display_name,given_name,surname,degree,removal,kinship_type,affinal,in_origin_component,path_count`,
  sorted origin/close-kin first. On the measured baseline in the table
  above that is **3,147 rows** (the four census classes partition the
  graph), including the 1,587 connected-only-through-marriage and 1,060
  not-connected people.
- **`<base>_kinship.dot`** -- a radial Graphviz `digraph kin` of
  the origin plus blood and affinal relatives only, laid out with the
  search person at the centre and each kinship degree on its own
  concentric circle (sorted within the ring and spread evenly; `pos`
  pinned under `layout=neato`, `spouse` and `sibling` edges are `dir=none`
  and rank-neutral `constraint=false`).
  On the same baseline that is **500 nodes** (419 blood relatives including
  the origin + 81 spouses of blood relatives) and the distinct recorded
  relationships among those 500, each labelled
  `parent-child`/`spouse`/`sibling` (type only); a pair/type recorded from
  several documents is drawn once. The 2,647
  people with no blood or affinal tie are omitted for renderability; they
  remain in the CSV.

The write is atomic and non-fatal: a failure is one `WARNING` naming the
exception type and the crawl returns its graph unchanged. The two files
are personal-data artefacts (they carry names) and are written next to the
other exports, so they are covered by the same INV-05 handling as the rest
of `--output-dir`.

## 45. M049 review-explorer vocabulary and subject-perspective kinship DOT: the measured baselines (M049/S01-S05, 2026-11-10)

M049 renamed the review explorer's misnamed surfaces and rebuilt the kinship
DOT from the search person's perspective. The observable vocabulary and the
measured shape are recorded here, name-free; section 44 above stays the
historical record of the M043 census and its relationship-edge DOT.

### The seven-state Facts-tab vocabulary (M049/S01, extended by Q13 and M066/S01)

The pane's state filter is seven chips, in rendered order, each carrying a
one-sentence hover meaning (`OPEN_CHIP_LABELS` and `OPEN_CHIP_EXPLANATIONS`
in `odessa_tool/review_explorer.py`):

| chip label | one-sentence meaning |
|---|---|
| `open` | an export fact with no verdict yet |
| `still-missing recall` | a still-missing person or vital fact a reviewer reported missing |
| `correct` | a fact the reviewer labelled correct |
| `incorrect` | a fact the reviewer labelled incorrect |
| `unsure` | a fact the reviewer saw but could not decide from the document |
| `stale` | a verdict on a fact the export no longer lists |
| `cleared` | a fact or recall a reviewer cleared |

The folded-recall rule: a folded still-missing recall whose export fact
carries a label classifies under that label, not under `still-missing
recall`; it is one fact, one row (the recall is still counted as open work,
while the plain adjudicated row is not). The `correct` and `incorrect` chips
are the selection path for facts the reviewer already labelled: the
`/api/open` payload keeps each adjudicated fact's own `verdict` label, so a
summary number can select exactly the facts behind it. The same payload
labels an `unsure` fact `verdict="unsure"` (not counted as open work, not
judged), which is what the `unsure` chip selects; the Verdict summary shows
the same records as its own per-kind `unsure` number and in the three-kind
totals (M066/S01, D204). The seven state literals (`open`, `recall`,
`correct`, `incorrect`, `unsure`, `stale`, `cleared`) are mirrored by
`openRowState()` and the Python partition in
`tests/test_review_open_facts.py`.

### The Facts rename (M049/S04)

The visible tab reads `Facts` (the pane also lists cleared/closed and stale
rows), while the route, DOM ids and internal names are unchanged:
`?tab=open`, `id="tab-open"`, the `OPEN_*` constants and `KNOWN_TABS`'s
`"open"` entry still work exactly as before, so an existing deep link keeps
opening the renamed pane. The pane header now reads `N facts` (`1 fact`), the
empty state `no facts`, and both fetch errors `could not load facts`.

### The Verdict summary drill-down (M049/S03)

The Verdict summary still rolls review progress up per fact kind (person,
relationship, marriage, plus a separate warning bucket). Correct and
incorrect counts list the adjudicated facts behind the count in place below
the table, each with its polarity, fact id and person link (the second
person too for relationship and marriage facts, and `field = value` where
the fact carries one). The data is the `judged` payload key of
`/api/verdict-summary`, so the counts, the stores and the export directory
are unchanged. The summary's state vocabulary also maps correct/incorrect to
their own Facts-tab chips, so the same labels are selectable there. Recall,
still-open and cleared counts keep the Facts-tab deep link, filtered to
exactly one kind and one state.

Quick task 16 made that drill-down a correction surface: each non-stale row
has a `clear` button that appends the same tombstone through
`DELETE /api/verdicts/<fact_id>` the Facts tab uses, updates the local
verdict cache (Discovery aggregates included), re-fetches the rollup and
reopens the same `(kind, verdict)` list so the count and rows move together.
The payload now marks each `judged` entry `stale`. Quick task 17 made those
orphaned labels clearable: `DELETE /api/verdicts/<id>` accepts an id that is
either a current fact or a live stored record, so the summary's stale rows
(and the Facts tab's stale verdict rows) get a `clear stale` action while a
truly unknown id still answers 400. Stale recall rows keep their existing
read-only shape; recall deletion uses the separate `/api/recalls` route.
Bulk clearing and relabeling from the summary remain out of scope.

### The kinship DOT subject-perspective shape (M049/S05)

The DOT is now a spokes-only star: exactly one unlabelled spoke from the
search person to each non-origin member, and no edge joins two relatives.
Membership is unchanged -- the origin plus every blood relative and every
spouse of a blood relative, each on its kinship ring; the kinship CSV, the
census and the ring positions are byte-unchanged. The measured export draws
407 nodes and 406 spokes -- `nodes - 1` -- with zero edges between relatives,
and the crawl-end log reports the same `N nodes, N-1 edges` from the member
set that wrote the file. Section 44 records the M043 relationship-edge DOT
(500 nodes, labelled `parent-child`/`spouse`/`sibling` edges) as the
historical baseline for that milestone's full-crawl export; M049/S05 changed
only the DOT edge style, so a given export's membership, ring positions,
kinship CSV and census are unchanged.

## 46. Relationship identity audit (M050/S01, 2026-11-12): provenance classes, the synthetic shape corpus, and the live run still owed to the S05 closeout

**The measuring instrument.** `scripts/audit_review_verdicts.py` is a
read-only auditor for a review index plus its verdict sidecar (defaults:
`odessa_results/Musterberg_Lydia_review.json` and the sibling
`*_review_verdicts.jsonl`). It loads the index through the explorer's own
`ReviewSession`, builds the current fact map, and reads the sidecar with
the store's last-line-wins-per-fact_id rule, so it classifies exactly the
join the review surfaces apply. Every latest `incorrect` record resolves
in the documented tier order -- `stable_fact_id`, then legacy
`stable_key`, then its own `fact_id` -- and a tier resolves only on a
unique match; an ambiguous tier is reported and skipped rather than
guessed. The report separates:

- `unmatched_old_fact` -- nothing current matches and the record's id is
  gone (stale label; not tuning material);
- `reanchored_fact` -- a stable identity still matches a current fact,
  but the record's own id is no longer that fact;
- `current_fact` -- the record's id still names the fact it labelled;
- `warning` -- the resolved fact is warning-shaped (symptom noise, not an
  extraction error);
- `person` / `relationship` / `marriage` -- the resolved fact's kind,
  i.e. the actionable extraction-error remainder.

The default report is name-free (INV-05): ids, classes, stable-id/key
presence, a structural summary such as `person:birth_year`, and comment
presence + length only -- never names, values, document text, evidence,
URLs, or comment bodies. `--include-comments` is an explicit
operator-debugging opt-in and marks the output not name-free. The script
never opens either input for writing and never touches the graph or an
export; `tests/test_review_verdict_audit.py` hashes both inputs before
and after a run to pin that.

**Provisional classification (planning analysis).** Both live artifacts
are untracked operator state and are absent from this isolated milestone
worktree, so the audit has not been run against the real export here.
No numeric planning-analysis count survives in a committed planning
artifact either, so this record deliberately does not invent numbers: the
planning analysis's surviving output is the actionable shape-class set
below, and the count table stays explicitly unmeasured until the S05/T04
closeout runs the audit on the real corpus and replaces it.

| Measure (audit field) | Provisional value |
| --- | --- |
| total latest `incorrect` records (`total_incorrect`) | not measured here -- owed to the S05 closeout |
| `unmatched_old_fact` | not measured -- owed to S05 |
| `reanchored_fact` | not measured -- owed to S05 |
| `warning` | not measured -- owed to S05 |
| actionable `person` | not measured -- owed to S05 |
| actionable `relationship` | not measured -- owed to S05 |
| actionable `marriage` | not measured -- owed to S05 |

The planned report line to fill at closeout is exactly:

```
audit_review_verdicts: total_incorrect=N unmatched_old_fact=N reanchored_fact=N current_fact=N warning=N person=N relationship=N marriage=N
```

**Actionable shape classes (name-free).** The planning analysis grouped
the actionable incorrect labels into six families, each now shaped as a
synthetic fixture:

- **date-less register sibling** -- a register row names a same-named
  child with no birth date and a parent pair different from the subject's
  own family sheet; the row must carry the parent-pair identity rather
  than attach to the default person;
- **same-name child** -- two same-named register children separated by
  different birth years (and parent pairs), which must stay distinct
  nodes;
- **same-name children of one family sheet** (M050/S02) -- one couple's
  `children:` rows name two children with the same given name (an infant
  who died young, then a later child named after them); the first-listed
  row keeps the name's default identity and every later one carries its
  own canonical birth-year (else death-year) suffix, so each keeps its own
  data on its own node;
- **parent-cell variant** -- a mother/father cell spelled as a curated
  variant must not silently match a different parent person;
- **same-name spouse** -- a family-sheet spouse row states a birth year
  that differs from an existing same-named child; the spouse endpoint is
  its own identity;
- **month-only date** -- a register date token carries a month and year
  with no day number, which must not leak the month into `birth_place`;
- **same-name person** -- the general same-name split that a birth or
  death datum (not the name) must decide.

**Committed synthetic corpus (INV-05).** The shapes are reproducible
without real personal data under `tests/fixtures/relationship_identity/`:
`date_less_register_sibling.txt`, `same_name_birth_data_register.txt`,
`parent_cell_variant.txt`, `same_name_spouse_birth_data.txt`,
`month_only_date_register.txt`, and (S02)
`same_name_children_sheet.txt`. Every name comes from the committed
synthetic pool, and `tests/test_relationship_identity_fixtures.py` (7
tests) pins corpus completeness, each parsed shape, the parser-refusal
path, and a pool audit against `scripts/scan_personal_data.py`. The
month-only fixture pins the S02-fixed parse (`birth_year == "Nov 1883"`,
`birth_place == "Sarata"`): the month stays in the date and no longer
leaks into `birth_place`. The same-name-children fixture pins that the
1883 infant and the 1888 later child stay two nodes with their own
birth/death data (`tests/test_crawl_same_name_children.py` drives the
real `run_crawl` against it).

**Reviewer pointers.** To re-measure, run the auditor from a checkout
where the untracked `odessa_results/` corpus exists (add `--json` for
the machine-readable form; exit 2 means the index is missing/unreadable).
When a new actionable shape appears, add a short deliberately shaped
fixture beside the six above and a focused test in
`tests/test_relationship_identity_fixtures.py` rather than copying a real
row. The live JSON and sidecar stay untracked operator state: never add
them to git, and keep every committed record name-free.

## 47. Couple-first register mother-cell resolution (M050/S04 T04, 2026-11-12): the conservative residual for an unrecorded second wife, and the isolated parent-cell PersonFact

**What is fixed.** A register states a child's father and mother in two
independent columns, and the same child's rows disagree. `crawl.py` now
resolves the father side first and reads the row's mother cell through
his recorded couple: a curated spelling variant of a recorded wife is
that wife, his recorded mother is never his child's mother, an
already-recorded identity whose data makes the child impossible is
withheld, a non-spouse cell is admitted only when a second row for the
same child/father/event states it, and an unreconciled cell is withheld
with an INV-03 note and a `mother-cell-*` DEBUG reason instead of minting
a fresh mother. The same rule guards the `register_spouse` candidate when
the subject is a father cell, so the row's mother cell does not become a
second wife. `tests/test_couple_first_child_resolution.py` pins the
discovered Peter + Rosina shape (variant cell, different surname, death
row naming the grandmother) and a genuine non-overlapping second marriage.

**Deliberately open: the unrecorded second wife.** Because the rule
withholds a non-spouse mother cell whenever the father already has a
recorded partner, a register row for a real second wife whose marriage is
*not* recorded anywhere in the graph loses its mother edge (the father
edge stays; INV-03 keeps both people). This is the plan's stated tradeoff
-- a bare spelling must not mint a wife -- and is the same shape as the
`mother-cell-unreconciled` reason. A later document that records the
second marriage before the register is read (or a corroborating second
row for the same child) resolves it; the ordering dependence is worth
re-measuring on the warm cache before widening the rule.

**Deliberately open: the isolated parent-cell PersonFact.** The register
layer still emits a `PersonFact` for every Father/Mother cell (R004's
named-individual contract, so `families()` can slot HUSB/WIFE from the
column sex). A mother cell withheld by the rule therefore keeps a named
Person node with no edges rather than disappearing. That is INV-03's
shape (a failed check rejects the edge, never the person) and such nodes
are excluded from the subject-relative export by
`connected_people()`; suppressing the PersonFact instead would require
the extraction layer to know the crawl's couple state. Recorded so a
future reader does not mistake the node for a still-linked mother.

## 48. Relationship identity milestone closeout (M050, 2026-11-13): warning provenance, family consistency, and the live audit still owed

This is the S05 closeout record that section 46 pointed at. It states
what the milestone closed, the measurements that are reproducible
offline, and exactly what the live reviewed-corpus run still owes. The
record is name-free (INV-05): no person names, document text, URLs,
family identifiers or reviewer comments appear here, and the live review
index and verdict sidecar remain untracked operator state.

**What the milestone closed.** S01 built the read-only provenance auditor
and the committed synthetic shape corpus. S02 fixed month-only date
parsing and same-name children of one family sheet. S03 enforces a
register candidate's own birth data and parent-pair identity at the
edge-resolution seam, minting a distinct parent-pair identity or
withholding the edge. S04 matches parent cells by exact normalized name
first and resolves a spouse endpoint by its own data. S05/T01 stops an
identity-withheld candidate from producing a warning-shaped person note:
only a candidate admitted by identity can be rejected by the genuine
chronological or structural check, and a withheld candidate records its
decision only on the DEBUG candidate ledger. S05/T02 splits date
disagreement wording into the component that actually differs (day/month
against year, with an explicit "year unclear" phrasing when one side has
no year) while keeping the existing keeping/swapped verdict unchanged.
S05/T03 adds the post-crawl family-consistency and event-linking pass:
child-to-father reassignment by the child's recorded mother, dated-death
reassignment to an origin-matching parent, proven duplicate-identity
merges, same-name birth/death record linking, post-move parent/child
re-checks, and one name-free `[family-consistency]` DEBUG ledger line per
correction. The candidate ledger plus that ledger are the single
observability surface for the identity and family decisions; no new
route, store or schema was added.

**Closeout measurements (this worktree, 2026-11-13).**

| Measure | Instrument | Result |
| --- | --- | --- |
| full offline suite | `.venv/bin/python -m pytest -q` | 2397 passed, 6 skipped, 1 xfailed in 66.7 s |
| audit classifier calibration (synthetic export, read-only) | `scripts/audit_review_verdicts.py` on the S01 synthetic export; the same class mapping is pinned by `tests/test_review_verdict_audit.py` (21 passed) | 5 latest `incorrect` labels: `unmatched_old_fact=1 reanchored_fact=1 warning=1`, actionable `=3 (person=1 relationship=1 marriage=1)`, `malformed_lines=0` |
| live reviewed-corpus audit | `scripts/audit_review_verdicts.py` on its untracked default inputs | not measured here: this isolated worktree holds no review index and no verdict sidecar |

**Why the live counts are absent here.** `odessa_results/` is gitignored
operator state, and a milestone worktree is isolated from the operator's
corpus. An inventory of this worktree finds no `*_review.json` and no
`*_review_verdicts.jsonl` under `odessa_results/`; the only review-shaped
files are synthetic test artifacts under the ignored GSD scratch area.
The auditor is therefore exercised on the committed synthetic battery,
not on the live corpus, and section 46's count table stays explicitly
unmeasured. No live number is invented below.

**Before/after by shape class.** "Before" names the pre-M050 mechanism
behind the reviewed label; "after" names the guard that now owns the
shape. The live actionable-label counts per shape class are part of the
owed operator run; this table records the mechanism change and its
committed synthetic proof instead of a fabricated count.

| Shape class | Before M050 | After M050 | Committed synthetic proof |
| --- | --- | --- | --- |
| date-less register sibling | a date-less row attached to a same-named default person and created a relationship label | distinct register-parents identity or a withheld edge; withheld candidates are ledger-only | `date_less_register_sibling.txt`, `tests/test_warning_provenance.py`, `tests/test_crawl_register_relationship_identity.py` |
| same-name child | two same-named register children separated only by birth data collapsed onto one identity | each child keeps its own birth-year identity suffix | `same_name_birth_data_register.txt`, `tests/test_relationship_identity_fixtures.py` |
| same-name children of one family sheet | the second same-named child of a couple reused the first child's identity | the first-listed row keeps the default; later rows carry their own canonical suffix | `same_name_children_sheet.txt`, `tests/test_crawl_same_name_children.py` |
| parent-cell variant | a curated variant spelling silently matched a different parent person | exact normalized match first; a variant needs birth-data or spouse-pair corroboration, else the edge is withheld | `parent_cell_variant.txt`, `tests/test_parent_variant_corroboration.py` |
| same-name spouse | a spouse row's stated birth year was ignored against an existing same-named child | the spouse endpoint is resolved by its own identity | `same_name_spouse_birth_data.txt`, `tests/test_crawl_same_name_spouse_consistency.py` |
| month-only date | a month-only token leaked the month into `birth_place` | the month stays in the date; the place parses cleanly | `month_only_date_register.txt`, `tests/test_relationship_identity_fixtures.py` |
| same-name person | a name-only match merged people whose stated data disagreed | birth/death data decides; no edit distance is ever used | `tests/test_relationship_identity_fixtures.py`, `tests/test_person_identity.py` |
| withheld-candidate warning | an identity-withheld candidate still wrote a `Not linked as ...` person note | only an admitted candidate can be rejected into a note; withheld candidates are ledger-only | `tests/test_warning_provenance.py` |
| day/month date wording | a day or month difference was reported as a birth-year disagreement | the differing component is named; year wording is used only when years differ | `tests/test_date_disagreement_wording.py` |
| family consistency / event linking | a child row naming only a given name attached to the oldest same-named father, and a death plus a duplicate identity stayed split | post-crawl reassignment, death move, proven merge, birth/death link and re-check under one DEBUG ledger | `tests/test_family_consistency_event_linking.py`, plus the crawl-level two-generation family regression |

**Provenance exclusions.** The auditor's classes are not interchangeable.
`unmatched_old_fact` records are stale labels whose id no longer names
anything current: not tuning material. `warning` records are current but
warning-shaped: symptom noise, not an extraction error. `reanchored_fact`
and `current_fact` are labels that resolve to a live fact through a stable
identity or through the fact's own still-current id; of those, only the
`person` / `relationship` / `marriage` kinds are the actionable
extraction-error remainder. The closeout counts those exclusions
separately and never folds them into the actionable total.

**Owed operator step (live before/after).** From the project root of a
checkout that holds the untracked reviewed corpus, run the audit against
the post-M050 export and record the name-free summary line beside the
calibration row above:

```
python3 scripts/audit_review_verdicts.py \
    --review odessa_results/<corpus>_review.json \
    --verdicts odessa_results/<corpus>_review_verdicts.jsonl
```

The auditor's own defaults are the live review index and its sibling
sidecar, so the flags above simply spell them out with the corpus name
redacted from this committed record.

The summary line has the form
`audit_review_verdicts: total_incorrect=N unmatched_old_fact=N
reanchored_fact=N current_fact=N warning=N person=N relationship=N
marriage=N`; `--json` emits the same structure for a scripted diff and
exit 2 means the review index is missing or unreadable. Compare that
against the pre-M050 review snapshot that produced the reviewed labels,
and record the decline in the actionable `person` / `relationship` /
`marriage` counts by shape class. Until that operator run happens, the
live before/after is owed, not claimed.

**Boundary of the record.** The live review index and verdict sidecar are
untracked operator state: never add them to git, and never copy reviewer
comments or document text into this file. The committed proof surface is
`tests/fixtures/relationship_identity/` (synthetic-pool names only) plus
the focused modules cited in the shape table. When a new actionable shape
appears, add a deliberately shaped fixture beside the existing ones and a
focused test, then extend this table.

## 49. GEDCOM export overview and validation (M052, 2026-11-13)

This is the S04 record for the GEDCOM export family: which file carries
which population, the identity and kinship tags every record carries, and
the read-only validator's result per file. The record is name-free
(INV-05): no person names, document text, URLs, family identifiers or
contact addresses appear here, and the export directory is untracked
operator state.

**What the milestone shipped.** S01 added `--gedcom-kinship` and the
family-closure resolver behind `<base>_kinship.ged`. S02 emitted
`_KINSHIP`/`_AFFINAL`/`_CONNECTION` (plus `_DEGREE`/`_REMOVAL`/
`_KINSHIP_TYPE` on blood records) and a human-readable kinship `NOTE` on
every `INDI` of every export. S03 added the unique within-file `_SID`
handle beside the content-binding `_STID` and the read-only
`odessa_tool.gedcom_validate` module. S05 added the three narrower
opt-in scopes and their flags. S06 stamped the six export-type
memberships per person in the review index and added the People-tab
export-type filter. S04 adds `scripts/validate_gedcom.py` -- a thin
read-only CLI over the validator with exit 0 (all ok), 1 (any error),
2 (usage/IO) and `--json` -- plus this record.

**The six files.** The two defaults are written on every run with the
`gedcom` format; the four opt-in files are additive and combine freely.

| export | flag | file | people | content |
| --- | --- | --- | --- | --- |
| full | (default) | `<base>.ged` | 6,154 | every person in the graph |
| linked | (default) | `<base>_linked.ged` | 4,344 | the origin's connected component |
| blood-relatives | `--gedcom-blood-relatives` | `<base>_blood_relatives.ged` | 407 | origin, blood relatives and their spouses; no family closure, so a spouse's own parents stay out |
| kinship (blood-relatives closure) | `--gedcom-kinship` | `<base>_kinship.ged` | 632 | the blood-relatives seed plus the rest of every family it sits in, so no `FAM` record is partial |
| blood-spouse-parents | `--gedcom-blood-spouse-parents` | `<base>_blood_spouse_parents.ged` | 463 | the blood-relatives seed plus every parent of a spouse |
| blood-spouse-parents closure | `--gedcom-blood-spouse-parents-closure` | `<base>_blood_spouse_parents_closure.ged` | 749 | the family closure of the blood-spouse-parents seed |

The six people counts are the M052 planning census for the reviewed
corpus -- the numbers the scope resolvers were specified against, and the
same 407/632/463/749 figures the README flag rows and overview table
carry. They are not a live measurement made in this isolated worktree;
see the owed per-file table and step below.

`--gedcom-export-all` is a convenience alias for the four opt-in scope
flags: when `gedcom` is among `--formats`, it writes all six files above
in one run. It is not a separate export and it does not bypass the
`gedcom` format gate; it simply selects the four opt-in scopes together.

Quick task 15 extended the same per-person `export_types` membership to
the review explorer's Facts and Verdict summary tabs: one shared
"filter by export type" value narrows the fetched `/api/open` rows
client-side and the summary rollup server-side via
`?export_type=<scope>`. A fact qualifies when any person it names belongs
to the scope (one endpoint of a relationship or marriage is enough); an
unanchored recall names no person and is excluded by a specific scope.
A scope count drill-down carries the same value into the Facts tab.

**Live per-file validation record (owed).** One `INDI` per person, so the
live `INDI` count must equal the people count above. `FAM` and `SOUR` are
per-file and cannot be derived from the person counts, so they stay owed
until the live files are re-validated.

| export | live `INDI` | live `FAM` | live `SOUR` | duplicate `_SID` | duplicate `_STID` groups | dangling refs | live file here |
| --- | --- | --- | --- | --- | --- | --- | --- |
| full | 6,154 expected | owed | owed | 0 expected | > 0 expected | 0 expected | absent |
| linked | 4,344 expected | owed | owed | 0 expected | > 0 expected | 0 expected | absent |
| blood-relatives | 407 expected | owed | owed | 0 expected | > 0 expected | 0 expected | absent |
| kinship (blood-relatives closure) | 632 expected | owed | owed | 0 expected | > 0 expected | 0 expected | absent |
| blood-spouse-parents | 463 expected | owed | owed | 0 expected | > 0 expected | 0 expected | absent |
| blood-spouse-parents closure | 749 expected | owed | owed | 0 expected | > 0 expected | 0 expected | absent |

The expected values apply to every row:

- **duplicate `_SID` = 0.** `_SID` is the graph's `P<n>` handle and must
  be unique within a file; a repeat is an error, never a warning.
- **duplicate `_STID` groups > 0, expected and explained.** `_STID` is
  the content-derived cross-crawl id (name key plus
  canonicalized birth/death data), so two same-named people with no
  disambiguating birth/death data legitimately share one. That is INV-02's
  deliberate "leave the duplicate for a human to merge" residual, not a
  defect; the validator reports each shared group as a `duplicate_stid`
  warning and never fails on it. `_SID` stays the unique record key, so a
  shared `_STID` cannot make two records indistinguishable.
- **dangling refs = 0.** Every `FAMC`/`FAMS`/`HUSB`/`WIFE`/`CHIL` and
  every `SOUR` citation must resolve to a record in the same file.

**What this worktree could measure (offline mechanism proof).** No live
export directory and no on-disk crawl cache exist in the isolated
worktree, so the six synthetic scopes were written through the real
`write_gedcom` and read back through the real validator (evidence
`gsd_exec` ca6e3767), then the same six files were passed to
`scripts/validate_gedcom.py`, which returned exit 0 with six `ok` blocks
(evidence `gsd_exec` 2c2fbec4). The same battery is pinned by
`tests/test_gedcom_integrity.py`:

| export | synthetic `INDI` | `FAM` | `SOUR` | duplicate `_SID` | duplicate `_STID` groups | dangling refs | result |
| --- | --- | --- | --- | --- | --- | --- | --- |
| full | 8 | 3 | 1 | 0 | 1 | 0 | ok |
| linked | 7 | 3 | 1 | 0 | 1 | 0 | ok |
| blood-relatives | 5 | 2 | 1 | 0 | 1 | 0 | ok |
| kinship (blood-relatives closure) | 6 | 3 | 1 | 0 | 1 | 0 | ok |
| blood-spouse-parents | 6 | 3 | 1 | 0 | 1 | 0 | ok |
| blood-spouse-parents closure | 6 | 3 | 1 | 0 | 1 | 0 | ok |

The single `duplicate_stid` group in each synthetic file is the
deliberately split same-name pair: two distinct `Person` nodes that share
one content id, exactly the case the warning exists to surface.
`unique_sid` equals `INDI` in every file.

**Tag coverage.** Every `INDI` of every export carries `_STID` and `_SID`
exactly once, and `_KINSHIP`, `_AFFINAL` and `_CONNECTION` exactly once,
because every write passes the crawl origin as `root_id`. The synthetic
proof measured `_STID` = `_SID` = `_KINSHIP` = `_AFFINAL` = `_CONNECTION`
= `INDI` in all six files. `_DEGREE`/`_REMOVAL`/`_KINSHIP_TYPE` appear on
the blood records only (4 of the 8 people in the synthetic graph);
affinal, unrelated and disconnected people carry the three class tags and
no degree. `SOUR` records exist only when at least one cited vital fact
was exported -- HEAD's `1 SOUR odessa_tool` is not a record and the
validator does not count it.

**Owed operator step (live validation).** From the project root of a
checkout that holds the untracked export directory, regenerate the six
files against the warm cache (no live request) and validate them:

```
python3 scripts/validate_gedcom.py \
    odessa_results/<base>.ged \
    odessa_results/<base>_linked.ged \
    odessa_results/<base>_kinship.ged \
    odessa_results/<base>_blood_relatives.ged \
    odessa_results/<base>_blood_spouse_parents.ged \
    odessa_results/<base>_blood_spouse_parents_closure.ged
```

Expected: exit 0, `duplicate _SID=0`, one or more `duplicate _STID`
warnings (explained above) and no `error:` line. Record the printed
`INDI`/`FAM`/`SOUR` counts in the owed table above and delete the
`owed` markers. `--json` emits the same reports as one array if the
counts are to be filled in by script.

Known gap in the regeneration path: `scripts/reexport_cache_only.py` does
not forward the `--gedcom-*` flags, so its replay writes only the two
default files. Regenerating the four opt-in files needs either the normal
CLI with all four flags against the warm cache, or a flag pass-through
added to that runner. The validator itself is unaffected -- it accepts
any file the operator already has.

**T03 closeout: full suite and validation rerun (2026-11-13).**

- **Full offline suite.** `python3 -m pytest -q` exited 0 on the final
  closeout tree: **2,548 passed, 8 skipped, 1 xfailed** in under 90 s
  (2,557 collected, so nothing was deselected or silently uncollected).
  This worktree has no `.venv`, so
  the identical command ran under system Python 3.12.3 / pytest 9.1.1;
  the suite is CPU-local and network-free, so the interpreter does not
  change the result.
- **Combined export surface.** The fourteen `test_gedcom_*` modules, the
  validator-script guard, this record's guard and the five
  review-export/API/People-filter modules ran as one battery (21 files):
  **238 passed, 1 skipped** in 7.75 s, exit 0. The single skip is the
  operator-watchlist half of the INV-05 guard, which only runs where the
  uncommitted watchlist exists.
- **Live re-validation.** Attempted as the plan requires and still owed:
  this isolated worktree's untracked export directory holds CSV and DOT
  artifacts but no GEDCOM file, and there is no response cache to
  regenerate from. The live table above therefore keeps its `owed` and
  `absent` markers; the six planning counts (6,154 / 4,344 / 407 / 632 /
  463 / 749) are unchanged and still agree with the README overview.
- **Mechanism proof re-run against current source.** The six synthetic
  scopes were written again through `write_gedcom` and handed to
  `scripts/validate_gedcom.py`, which exited 0 with six `ok` blocks
  (evidence `gsd_exec` d9b69b81), reproducing the measured table above
  exactly: INDI 8 / 7 / 5 / 6 / 6 / 6, FAM 3 / 3 / 2 / 3 / 3 / 3,
  SOUR 1 in each, duplicate `_SID` 0 in every file, one duplicate `_STID`
  group in each, no dangling references, and `unique_sid` equal to `INDI`.
  The recorded expectation and the current writer have not drifted.

**Boundary of the record.** The live export directory, the response cache
and the review index are untracked operator state: never add them to git,
and never copy record text into this file. The committed proof surface is
the synthetic scopes in `tests/test_gedcom_integrity.py`,
`tests/test_gedcom_validate.py`, `tests/test_validate_gedcom_script.py`
and `tests/test_gedcom_blood_files.py`, plus the README section this
record points at. Update the tables above when a live re-validation runs;
do not replace the planning census with a partial sample.

## 50. Non-Bessarabian coverage baseline: 551 blood-relative person-document records, 34 covered, 517 uncovered (M053/S01, 2026-11-13)

This is the S01 record for the non-Bessarabian extraction gap: the
definition the rest of M053 is measured against, the command that
reproduces it, the planning measurement of the reviewed corpus, and the
decision on the one source URL the export cites but cannot replay. Like
the other records here it is name-free (INV-05): counts, category names,
format names and public URLs only -- never a person name, row text, export
filename or local path.

**The command.** `scripts/non_bessarabian_coverage.py` is a read-only,
offline audit. It loads the review export through
`review_harness.load_review_export`, reads the strict blood relatives out
of the sibling `<base>_kinship.csv` (`degree` non-empty,
`kinship_type != self`), content-sniffs every stored non-Bessarabian
document, matches each blood relative against the **full stored text**
(`survey_non_bessarabian.matches_known_person`, never the 1,500-char
`SearchHit.snippet`), and counts a `(person, document)` pair as covered
when the person has a fact whose `document_url` is that URL or a
relationship whose `evidence.document_url` is that URL. A document the
cache maps only under the Bessarabian Collection is excluded; a document
found by several searches is counted once, under the first sorted
non-Bessarabian category. The audit writes nothing -- no graph, no cache
entry, no export file, no network request.

```bash
python3 scripts/non_bessarabian_coverage.py          # odessa_results/<base>_review.json + .odessa_cache
python3 scripts/non_bessarabian_coverage.py --json   # the same name-free record, machine-readable
```

`--index`, `--kinship-csv` and `--cache-dir` point it at another export
(`--cache-dir` falls back to `$ODESSA_CACHE_DIR`, then `.odessa_cache`).
A host with no corpus exits 0 with an explicit `no corpus, nothing
measured` line; a present but unreadable index, kinship CSV or cache
exits 2 with one error line and no table. It never prints a
plausible-looking number it did not measure.

**The baseline (planning measurement, 2026-11-13).**

| measure | count |
| --- | --- |
| blood-relative person-document records | 551 |
| full-text name matches | 550 |
| source-declared records with no stored document text | 1 |
| covered | 34 |
| uncovered | 517 |
| uncovered whose document is stored | 516 |
| uncovered without stored text (the missing source URL) | 1 |

Per category -- the four categories the planning record pins, plus the
residual:

| category | records | covered | uncovered |
| --- | --- | --- | --- |
| St. Petersburg Archives | 323 | 34 | 289 |
| War Records | 139 | 0 | 139 |
| Gedlist Files | 26 | 0 | 26 |
| Ship and Immigration Records | 26 | 0 | 26 |
| other non-Bessarabian categories | 37 | 0 | 37 |
| **total** | **551** | **34** | **517** |

The last row is arithmetic, not a separate measurement (551 - 514 pinned
records; every covered record already sits in the St. Petersburg row).
Every covered record is therefore St. Petersburg; the other four rows are
100% uncovered, which is the gap S03 targets.

**Provenance and the owed re-measurement.** These counts are the M053
planning measurement of the operator's warm reviewed corpus -- the figures
the slice and roadmap were specified against. They are **not** a live
re-measurement made in this isolated worktree: its untracked
`odessa_results/` holds only kinship CSV/DOT artifacts and it has no
review export, documents store or response cache, so the identical
command here prints `review export not found; no corpus, nothing
measured` and exits 0 (evidence `gsd_exec` fc081f4b). Re-measure from a
checkout that holds the reviewed export and its warm cache:

```bash
python3 scripts/non_bessarabian_coverage.py
```

The command is deterministic for one corpus (repeated runs print the same
table), but the numbers move when the corpus moves -- a re-review changes
the person set, a new crawl changes the documents and cache categories.
Replace the tables above when that run is made; until then they are the
planning census, not a claim about today's cache.

**Per format is not pinned here.** The current format classifier is a
local sniffer over the existing register helpers
(`registers._find_marr_header` / `_find_header` / `_find_reg_p_header`,
`registers.is_columnar_register`, the GEDLIST legend) with `OTHERH` for an
unrecognized columnar layout, `PROSE` for non-columnar text and `UNKNOWN`
for no readable text; S02 replaces it with the
`detect_document_format` registry. A format baseline recorded now would be
replaced within the same milestone, so only the per-category counts are
pinned. The per-format table prints on every run and is the number to
compare in S03/S04.

**Refusal reasons** print in the same table (the real
`registers._refusal_reason` vocabulary for REG-FM rows, and
`parsed-ok`/`no-rows` for the MARR/REG-P probes). They are deliberately
not frozen here for the same reason as the format rows: S03 changes the
St. Petersburg refusal and subject-match paths, and S02 changes which
formats are even named. Compare refusal histograms before/after rather
than against a copied constant.

**The one missing source URL and the fetch decision.** One strict blood
relative carries a `sources` URL whose document has no stored text. That
is why the record total is one more than the full-text match total, and
why the uncovered total is one more than the uncovered-with-stored count.
The audit prints the URL itself, under `Source URLs without stored text
(absent from the export document store)`; this tracked record does not
carry the value, because the corpus that identifies it is operator state
and the worktree cannot re-derive it -- copying a remembered URL would be
fabrication, not measurement.

**Owed operator step (the URL itself).** Re-run the command from a
checkout that holds the reviewed export and add the single printed URL
here once it is confirmed to be a public, name-free document link. If a
URL ever embeds a person name, record the count and the decision instead
of the value (INV-05).

Decision: **no controlled fetch in M053.** The fetch decision is
format-first: a stored document only raises the covered count once a
parser exists for its format, and M053 lands the detection registry (S02)
and the St. Petersburg fixes (S03) only; no parser lands until the
follow-up milestones. (Section 52, the S04 closeout, names the URL itself
and restates this decision with its reason.) Spending one live request and one robots/delay
cycle now would turn a visible uncovered record into an equally uncovered
stored record. Revisit when the audit's per-format table names the
missing document's format and a parser for that format is scheduled: then
fetch it once under the normal polite-session rules, add a new dated line
here, and let the record move from `without stored text` to `uncovered
with a stored document` -- or to covered, if the parser attributes it to
that person.

**What the numbers are.** Name-only presence in the full document text,
not verified facts: a hit means the given and surname both occur
somewhere in the stored text (either order, variant-resolved under
INV-02, blank parts never matched), so it is candidate evidence a person
is mentioned, not proof the document states a vital event about them.
Coverage means the current engine already emitted a fact or edge from
that URL for that person -- absence means the URL is stored but no derived
row cites it for this person, which is the gap, not an error.

**Boundary of the record.** The review export, documents store and
response cache are untracked operator state: never add them to git, never
copy record text or person names here, and never fill the table from a
partial sample. The committed proof surface is
`tests/test_non_bessarabian_coverage.py` (full-text match beyond the
snippet cap, fact/relationship coverage, uncovered-with-stored, missing
source URL, non-blood and Bessarabian exclusions, deterministic
aggregation, name-free text and JSON, absent/broken corpus exits, read-only
tree snapshot) plus the command itself.

## 51. Post-fix non-Bessarabian re-measurement: refusal classes 8 -> 4, covered records 4 -> 8 on the documented-layout corpus; the real-corpus re-measure stays owed (M053/S03, 2026-11-16)

Section 50 pinned the pre-fix baseline and the command.  This is the S03
post-fix record: the dated before/after tables, the guard batteries that
hold the fixes in place, and the classes still unfixed.  It says plainly
which numbers were measured in this worktree and which were not.

**Both instruments were re-run, and neither fabricated a number.** The
operator's warm corpus (review export, documents store, response cache) is
absent from the worktree M053 was executed in, so the coverage command printed
`non_bessarabian_coverage: review export not found; no corpus, nothing
measured` and exited 0 (evidence `gsd_exec` fd8b8821), and the refusal
survey printed `Cache directory not found: .odessa_cache / No cache
reachable from this worktree -- skipping survey` on stderr and exited 0
(evidence `gsd_exec` aea4430b).  The section-50 baseline (551 records, 34
covered, 517 uncovered, the one missing source URL) is therefore
**unchanged and still the planning census**, not a post-fix claim.  The
real-corpus post-fix counts are the owed operator step at the end of this
record.

### What was measured, and on which corpus

The corpus a worktree *can* hold is the one the committed refusal tests
already pin: the twelve documented St. Petersburg layouts (four layouts
S03/T01 fixed, four refusal classes the fixes deliberately leave refused,
four controls that already parsed).  Each layout is measured as its own
corpus, so one measurement is exactly one `(person, document)` record.

The measurement does not re-implement anything.  The facts come from
`extraction.extract_relatives` -- the call `crawl.process_search_hit` makes
for a stored document -- and the record/covered definition comes from the
real audit, `scripts/non_bessarabian_coverage.build_report`.  A covered
record therefore means the engine turned that document into a fact for that
person under the audit's own definition.  This is
`tests/test_stpete_fix_coverage_delta.py` (11 passed, 0.25 s), whose
aggregate assertions are the guard against drift; the ledger below is that
test's own output (`gsd_exec` 74da26a0).

### Refusals and coverage, before and after

The pre-fix refusal column is the S03/T01 measurement of the pre-fix
header/role logic against these exact layouts, not a re-derivation.  The
post-fix column and every coverage/edge count are measured now.

| document class | pre-fix refusal (S03/T01) | post-fix refusal (measured) | records | covered post-fix | parent edges |
| --- | --- | --- | --- | --- | --- |
| child index (FATHER/MOTHER/CHILD) | roles-incomplete | parsed-ok | 1 | 1 | 2 (father + mother) |
| parent labels containing "name" | roles-incomplete | parsed-ok | 1 | 1 | 2 (father + mother) |
| two mother columns | roles-incomplete | parsed-ok | 1 | 1 | 2 (father + mother) |
| header wrapped over two lines | no-header | parsed-ok | 1 | 1 | 2 (father + mother) |
| label straddles the cut | label-straddles-cut | unchanged | 1 | 0 | 0 |
| combined father/mother column | combined-father-mother-column | unchanged | 1 | 0 | 0 |
| too few data rows | too-few-data-rows | unchanged | 1 | 0 | 0 |
| too few header tokens | too-few-header-tokens | unchanged | 1 | 0 | 0 |
| names-column fallback control | parsed-ok | parsed-ok | 1 | 1 | 2 (father + mother) |
| non-name father cell (year) | parsed-ok | parsed-ok | 1 | 1 | 1 (mother only) |
| non-name father cell (abbreviation) | parsed-ok | parsed-ok | 1 | 1 | 1 (mother only) |
| two-word-ambiguous father control | parsed-ok | parsed-ok | 1 | 1 | 1 (mother only) |
| **total** | **8 refusals** | **4 refusals** | **12** | **8** | |

**The coverage delta.** Covered records 4 -> 8, uncovered 8 -> 4 on the same
corpus.  The pre-fix side is arithmetic on a measured premise, not a copied
number: a refused document yields no fact, so its record cannot be covered
(`test_a_refused_document_yields_no_fact_so_its_record_cannot_cover`
measures exactly that on the four documents that still refuse), and the four
documents the fixes converted were refused pre-fix.  Every converted
document covers its record and emits both parent edges, so the gain is not
bought by dropping edges or by fabricating them.

**No false edges, and two S03/T01 hand-offs now closed.** The fixes add no
fuzzy match, merge no same-named people and invent no parent or spouse.  The
two parent-cell hand-offs S03/T01 left to T02 are measured closed here: the
child index's parent columns, which state each parent's full
surname-and-given-name cell, now
emit both parent edges (previously withheld), and the two-mother-column
layout emits the mother edge composed from its maiden-name and given-name
columns (previously dropped).  The non-name father cells still emit the
mother edge only, so a year or a place abbreviation in a father cell still
produces no parent -- the INV-02 shape the refusal class exists for.

### Guard batteries run (all green, no golden diff)

| battery | command | result |
| --- | --- | --- |
| plan verify (extraction golden + refusals + parent cell) | `pytest tests/test_extraction_golden.py tests/test_registers_refusals.py tests/test_register_parent_cell_matching.py -q` | 77 passed (`gsd_exec` f652ef14) |
| identity + register + new delta guard | `pytest tests/test_register_parent_disambiguation.py tests/test_relationship_candidate_identity.py tests/test_registers.py tests/test_registers_death_kind.py tests/test_register_sibling_subject_match.py tests/test_crawl_same_name_cross_link.py tests/test_stpete_fix_coverage_delta.py -q` | 131 passed (`gsd_exec` d0890805) |
| search order + lineage + marriage | `pytest tests/test_search_walk_golden.py tests/test_search_order.py tests/test_graph_lineage.py tests/test_crawl_marriage_identity.py tests/test_crawl_marriage_sheet_preserved.py tests/test_crawl_direct_first.py -q` | 60 passed (`gsd_exec` 475d6e2f) |
| whole offline suite | `pytest -q` | 2725 passed, 7 skipped, 1 xfailed (`gsd_exec` daa49976) |

No extraction golden diff, no default-output drift, no search-order or
lineage change, no new parent-child or spouse edge outside the measured
classes.  **Nothing was reverted at this re-measure**: no S03 fix reduced
coverage or left a golden diff.  The only revert in S03 happened inside
T02, where an all-pairs parent-pair scoping was narrowed to the fusing-pairs
rule after it changed the extraction golden (recorded as MEM785); the
narrowed rule is part of the green batteries above.

### Remaining unfixable classes (still refused or still withheld, on purpose)

1. **label straddles the cut** -- a verbose label displaces the next header
   token past the nearest data boundary, so the columns cannot be
   established.  Refused rather than guessed: guessing the cut would attach
   rows to the wrong columns (INV-03's shape, on a document instead of a
   person).
2. **combined father/mother column** -- one column names both parents at
   once; decomposing it needs the column-role propagation this slice does
   not own, and splitting the cell by guess would invent a parent.
3. **too few header tokens / too few data rows** -- the geometry floors.  A
   two-row table cannot establish column cuts, and a header with two tokens
   cannot be verified.
4. **the child index's marriage section is not read.**  The layout compiles
   a birth list and a marriage list under one geometry; only the leading
   (birth) section is parsed, so its marriage rows stay unread.  That is the
   deliberate conservative choice -- the kind rules exist so a marriage date
   is never stamped onto a birth row.
5. **two same-named deceased in one death register with different parent
   pairs** -- the rows state no birth data and a death-year conflict is not
   a split signal (D134), so the sibling derivation withholds.  Pre-existing
   M042/S03 A1 behaviour, not a regression.
6. **one couple's same-named child recorded in two different places** -- not
   attributable from the record alone, so the derivation withholds instead of
   choosing a place.

### Owed operator step: the real-corpus post-fix table

Re-run from a checkout that holds the reviewed export and its warm cache:

```bash
python3 scripts/non_bessarabian_coverage.py
python3 scripts/survey_register_refusals.py
```

Record the covered/uncovered totals, the per-category rows, the refusal
histogram and the one missing source URL beside the section-50 baseline and
this section's synthetic delta, dated.  If a fix shows a *lower* covered
count there than the baseline, revert that specific fix and record it as a
remaining gap -- the synthetic corpus cannot see a corpus-dependent
regression.

**Boundary.** Name-free like every measurement record: counts, category /
format / refusal-class names only -- never a person name, row text or local
path, and never a table filled from the synthetic corpus presented as the
real corpus.  The committed proof surface is
`tests/test_stpete_fix_coverage_delta.py` plus the two instruments above.

S04's closeout record is section 52: the command as the standing benchmark
(with `--json`/`--compare`), the post-fix picture with each number's
provenance, the remaining gaps, and the missing source URL named with its
fetch decision.

## 52. M053 closeout: the name-free coverage command is the standing benchmark, the post-fix picture with its provenance, and the one missing source URL's no-fetch decision (M053/S04, 2026-11-16)

Section 50 pinned the pre-fix planning census and the command; section 51
recorded the S03 post-fix delta on the documented-layout corpus and left the
real-corpus re-measure owed. This is the closeout record for M053: the
command as the standing benchmark (now with a baseline/delta workflow), the
dated post-fix picture with each number's provenance stated, the refusal
deltas, the remaining gaps, and the one source URL the export cites but
cannot replay -- named, with its fetch decision and the reason. Name-free
like every measurement record (INV-05): counts, category / format / refusal
class names and public document paths only -- never a person name, row text,
export filename or local path.

### The standing benchmark

`scripts/non_bessarabian_coverage.py` is the reproduction step for every
number in sections 50-52. It is read-only (no graph, no cache entry, no
export file, no network request) and needs only the review export plus its
warm response cache:

```bash
python3 scripts/non_bessarabian_coverage.py                    # the benchmark table
python3 scripts/non_bessarabian_coverage.py --json \
    > odessa_results/nb_coverage.json                          # save a baseline
python3 scripts/non_bessarabian_coverage.py \
    --compare odessa_results/nb_coverage.json                  # report, then the delta
```

The table prints, per category and per format: stored documents, data rows,
`(person, document)` records, covered/uncovered, and register refusal
reasons; then the covered/uncovered totals, the refusal histogram, and the
source URLs without stored text. `--index`, `--kinship-csv` and `--cache-dir`
point it at another export or cache (the cache falls back to
`$ODESSA_CACHE_DIR`, then `.odessa_cache`).

`--json` emits the same record with `schema_version: 1`. `--compare PATH`
reads a saved `--json` record, validates it before measuring anything, and
prints a `Delta vs baseline` block after the report: records / covered /
uncovered, the per-category split (changed rows only), every refusal code
present in either record, and the missing source URLs as
added/removed/unchanged. With `--json --compare` the same delta is attached
as an additive `baseline_delta` key, so the record's top-level
`schema_version` plus its record keys stay the stable contract a baseline
reader keys on. The baseline path is never echoed in the body (an export
filename can carry a person's name), and a saved baseline is untracked
operator state -- never add it to git.

The body is deterministic: sorted categories, formats, refusal codes and
URLs, no timestamp or date anywhere, no names and no row text. Exit `0`
means a report was printed (a machine without the corpus prints one explicit
`review export not found; no corpus, nothing measured` line and also exits
0); exit `2` means an input exists but cannot be read -- one stderr line
naming the file and no table, never a plausible-looking partial measurement
and never a silently ignored baseline.

### The post-fix baseline, and what each number is

M053's fixes were measured where a worktree can measure them (the committed
documented-layout corpus), not on the operator's reviewed corpus. The two
tables below are therefore different corpora and must not be mixed.

**Reviewed corpus -- planning census, dated 2026-11-13, not re-measured
after the fixes.** No review export and no response cache exist in the M053
worktree (the command prints its explicit absent-corpus line and exits 0),
so these remain the section-50 planning figures. They are *not* a post-fix
claim; do not read a fix's effect into them.

| measure | count |
| --- | --- |
| blood-relative person-document records | 551 |
| full-text name matches | 550 |
| source-declared records with no stored document text | 1 |
| covered | 34 |
| uncovered | 517 |
| uncovered whose document is stored | 516 |
| uncovered without stored text (the missing source URL) | 1 |

| category | records | covered | uncovered |
| --- | --- | --- | --- |
| St. Petersburg Archives | 323 | 34 | 289 |
| War Records | 139 | 0 | 139 |
| Gedlist Files | 26 | 0 | 26 |
| Ship and Immigration Records | 26 | 0 | 26 |
| other non-Bessarabian categories | 37 | 0 | 37 |
| **total** | **551** | **34** | **517** |

Every covered record is St. Petersburg; the other rows are 100% uncovered.
The last row is arithmetic (551 - 514 pinned records), not a separate
measurement.

**Documented-layout corpus -- measured post-fix, 2026-11-16.** Twelve
documented St. Petersburg layouts, each as its own single-document corpus,
driven through the real engine (`extraction.extract_relatives`) and the real
audit (`build_report`); this is section 51's ledger, pinned by
`tests/test_stpete_fix_coverage_delta.py`.

| measure | pre-fix | post-fix |
| --- | --- | --- |
| records | 12 | 12 |
| covered | 4 | 8 |
| uncovered | 8 | 4 |
| refusals | 8 | 4 |

The pre-fix covered figure is arithmetic on a measured premise: a refused
document yields no fact, so its record cannot be covered (that premise is
itself asserted in the delta guard). Each converted document covers its
record and emits both stated parent edges, so the gain is not bought by
dropping or fabricating edges.

### Refusal deltas (documented-layout corpus)

| refusal class | pre-fix | post-fix |
| --- | --- | --- |
| `roles-incomplete` | 3 | 0 |
| `no-header` | 1 | 0 |
| `label-straddles-cut` | 1 | 1 |
| `combined-father-mother-column` | 1 | 1 |
| `too-few-data-rows` | 1 | 1 |
| `too-few-header-tokens` | 1 | 1 |
| **total refusals** | **8** | **4** |

The four unchanged classes are deliberate refusals, not unfinished work
(see the gaps below). The reviewed corpus's post-fix refusal histogram is
unmeasured for the same reason as its covered/uncovered totals: the corpus
is absent from this worktree.

### Remaining gaps

1. **Label straddles the cut** -- a verbose label displaces the next header
   token past the nearest data boundary, so the columns cannot be
   established. Refused rather than guessed: guessing the cut would attach
   rows to the wrong columns.
2. **Combined father/mother column** -- one column names both parents;
   decomposing it needs column-role propagation M053 does not own, and
   splitting the cell by guess would invent a parent.
3. **Too few header tokens / too few data rows** -- the geometry floors: a
   two-row table cannot establish cuts, a two-token header cannot be
   verified.
4. **The child index's marriage section is not read** -- only the leading
   (birth) section of that compiled layout is parsed, deliberately, so a
   marriage date is never stamped onto a birth row.
5. **Two same-named deceased in one death register with different parent
   pairs** -- no birth data and no split signal (D134), so the sibling
   derivation withholds. Pre-existing M042/S03 A1 behaviour.
6. **One couple's same-named child recorded in two different places** -- not
   attributable from the record alone, so the derivation withholds.
7. **Format coverage** -- M053/S02 landed the fail-closed format registry,
   but no new parser is enabled by default, so beyond the Bessarabian
   Collection and the REG-FM / columnar register families the reviewed
   corpus stays uncovered: 228 records in the four non-St. Petersburg rows
   above (100% uncovered) plus 289 of the 323 St. Petersburg records. The
   per-format table prints the shape of that gap on every run.
8. **The real-corpus post-fix re-measure is owed** -- from a checkout that
   holds the reviewed export and its warm cache, run the two instruments and
   replace the reviewed-corpus tables with dated post-fix numbers:

   ```bash
   python3 scripts/non_bessarabian_coverage.py
   python3 scripts/survey_register_refusals.py
   ```

   Save a `--json` baseline first, then re-run with `--compare` next time:
   that is the drift signal, not a re-copied constant. If a covered count
   there is *lower* than the section-50 baseline, revert the specific S03 fix
   and record it as a remaining gap -- the documented-layout corpus cannot
   see a corpus-dependent regression.

### The one missing source URL, and the fetch decision

The single record whose source URL has no stored text is a St. Petersburg
Glückstal document:

```
stpete/gluc/link/gluc187m.txt
```

(the path the export's `sources` entry carries; the audit prints it under
`Source URLs without stored text (absent from the export document store)`).
It is why 551 records contain 550 full-text matches, and why 517 uncovered
records contain 516 with a stored document. The path is an ID-based public
document location, so carrying it here does not breach INV-05.

Provenance: the identifier comes from the M053 slice specification of the
planning corpus, not from a re-measurement in this worktree. This record
copies the identifier and claims no measurement of it -- the corpus is
untracked operator state this checkout does not hold.

**Decision: no controlled fetch in M053.** This keeps section 50's
format-first reasoning and states it in one place. Coverage counts a derived
fact or edge citing the URL, not the presence of stored text, so with no
parser scheduled for this document's format a fetch would only move the
record from `uncovered without stored text` to `uncovered with a stored
document` -- one live request and one robots/delay cycle spent for no change
in the measured gap. Nothing was fetched while making this record.

Revisit when the per-format table names this document's format and a parser
for that format is scheduled. If the operator chooses to fetch it:

1. Fetch it once under the normal polite-session rules (robots decision,
   inter-request delay, request budget) -- a single document request, not a
   crawl. No CLI surface change is needed.
2. Re-run `python3 scripts/non_bessarabian_coverage.py` and confirm the
   record moved from the missing-source section to the
   uncovered-with-stored-document bucket (or to covered, if the parser
   attributes it to that person).
3. Add a new dated line here with the outcome; keep the URL as the path form
   above, never the surrounding export row.

**Closeout verification (this worktree, 2026-11-16).** The offline suite and
the INV-05 battery were run on the final tree; exact counts are in the
section-52 closeout evidence below. The coverage command's own contract is
pinned by `tests/test_non_bessarabian_coverage.py` (baseline round trip,
malformed-baseline exit 2, exit codes, determinism, name-free stdout/JSON,
read-only snapshot), the post-fix delta by
`tests/test_stpete_fix_coverage_delta.py`, and the documentation pointers by
the README subsection above.

| check | command | result |
| --- | --- | --- |
| whole offline suite | `.venv/bin/python -m pytest -q` | 2744 passed, 7 skipped, 1 xfailed (66 s) |
| coverage tests | `.venv/bin/python -m pytest tests/test_non_bessarabian_coverage.py -q` | 34 passed |
| post-fix delta guard | `.venv/bin/python -m pytest tests/test_stpete_fix_coverage_delta.py -q` | 11 passed |
| invariants / INV-05 guards | `.venv/bin/python -m pytest tests/test_invariants.py -q` | 17 passed, 1 skipped |
| INV-05 scan self-test | `.venv/bin/python scripts/scan_personal_data.py --self-test` | exit 0, four seeded/negative checks ok |
| full INV-05 watchlist scan | `.venv/bin/python scripts/scan_personal_data.py` | SKIPPED (loud): this machine carries no `personal_data_watchlist.txt`, the expected state on a fresh clone |
| command surface | `.venv/bin/python scripts/non_bessarabian_coverage.py --help` | exit 0, lists `--index` / `--kinship-csv` / `--cache-dir` / `--json` / `--compare` |
| command on this worktree | `.venv/bin/python scripts/non_bessarabian_coverage.py` | exit 0 with the one-line absent-corpus message (no table, no fabricated number) |

**Boundary.** The reviewed corpus (review export, documents store, response
cache) is untracked operator state: never add it or a saved `--json`
baseline to git, never copy record text or person names here, and never fill
these tables from a partial sample or from the documented-layout corpus.
The committed proof surfaces are the command, the two test files named
above, and this record.


## 53. MARR register fused when-columns: the manufactured name/place fusion is fixed in the row parser, the source-glued residue is open (quick task, 2026-11-16)

**Fixed (the manufactured half).** Some of this register family's headers
write adjacent column labels with a single space -- `Date   Year Bride
Last, First`, `Year Marr Place Bride Last, First`, `Film/It   Pge Place
Remarks` -- so `_header_tokens` merges those columns into one label and
`_column_cuts` starts the spouse cut at the year. The row data glues
year-name the same single-space way, so the spouse cell arrived as
`"<year> <Surname>, <Given>"`; `_marr_name`'s single-token rule then read
the fused year as part of the surname piece and the exported name carried
the year inside the given name (`Given 1875`), while the merged `Pge
Place` label read the register page as the marriage place. registers.py
now peels by the label's own evidence (`_peel_leading_year`,
`_peel_fused_place`, `_marr_fused_spouse_cell`, `_marr_when_field` wired
into `_parse_marr_rows`): one leading 3-4 digit year back into the date
blob, the tokens before the surname's comma token back into the place,
and a provenance-fused place band drops its leading page digits.
Clean-labelled spouse columns peel nothing; a cell that does not begin
the labelled shapes keeps the previous reading.

**Measured on the real corpus (name-free counts).** Same 14,180 parsed
MARR rows across 27 documents, no refusals lost. Digit-tainted name
strings 1,431 -> 6 across those documents; numeric marriage_place rows
783 -> 1. In one subject export the manufactured population was 44 of 47
digit-name people, 36 polluted marriage facts and 17 relationship edges;
the same re-measure post-fix leaves only the residue below.

**The residue (open -- source-glued, deliberately not fixed here).** The
7 surviving bad rows are register/transcription shapes, not column
geometry, and need their own conservative policy:

- 5 rows in one Volhynia register whose groom name cell itself states a
  birth date, `<Surname>, <d/m/yy>` (a person's birth date written inside
  the surname cell). The label-side peel is correctly out of reach: the
  groom label names no when-column, and content-based peeling would be
  exactly the unsound guess this parser family refuses.
- 1 row in another register whose bride cell carries a transcriber's
  remark in the name column (`<n> years,` before the surname).
- 1 row whose source states a truncated year (`<day month> <3-digit
  year>`); `_date_and_place` correctly refuses a 3-digit year and the
  place keeps the truncated token.

Same-family open work: the documented EXTR-01 family-sheet single-space
bug (section 11) includes the sibling shape where a Koblenz `wife:`/
`mother:` row states the spouse's birth date and place INSIDE the name
cell itself (`<Surname>  <Given> <full date> <place>`); three exported
people carried names of that shape. Any fix must move the peeled birth
data into its own birth facts with row evidence, and re-derive identities
that were computed from the fused names.

**Tests.** `tests/test_registers.py` adds three fixture documents mirroring
the three observed header shapes plus a clean-label no-overtrigger pin;
surnames and given names come from the committed synthetic pool (INV-05
audit: 0 findings). Fixtures are synthetic; no real row text is quoted.

## 54. M060/S01 contamination census baseline: the four same-name contamination shapes measured on the current export (2026-11-16)

Section 41 recorded the M042 identity-defect census and its five counters.
The four same-name contamination shapes are the ones the slice was opened to
make measurable: they are the shapes behind the four ambiguous same-name
identity ids M060 exists to resolve. M060/S01 extends the same instrument
with four new counters and a per-reason refusal line each, so the M060 fix
can claim a before/after number. This is the first measured baseline for
those four; the numbers are the "before".

### The command

`scripts/report_identity_defects.py` stays offline, read-only and name-free
(INV-05): it opens no socket, reads no `.odessa_cache`, writes nothing to
disk, and prints no person name, no document text and no input filename.
The export lives in `odessa_results/`; the census discovers the one
`*_people.csv`, `*_relationships.csv`, `*_review.json` (per-field
evidence text) and the newest `search_log_*.txt` there:

```bash
python3 scripts/report_identity_defects.py --export-dir odessa_results
```

(The slice plan's `--directory` spelling is accepted as an alias of
`--export-dir`; both discover the same export. Two runs over the same export
print byte-identical text -- verified on the run below, stable md5 over
1,054 bytes.)

### Measured baseline (2026-11-16)

Export shape, name-free: 5,116 people rows, 14,457 relationship rows, 0
malformed rows in either file, review index present.

| counter | measured | per-reason refusals |
|---|---:|---|
| `same_name_split_fragments` | 40 | `parent_mismatch=3260`, `missing_birth=351`, `stable_id_equal=255`, `direct_edge=207` |
| `borrowed_facts` | 32 | `unparseable_name_cell=8189`, `name_agrees=1324` (no `no_evidence`) |
| `borrowed_facts_by_field` | -- | `birth_year=9`, `death_year=8`, `birth_place=6`, `death_place=9` (`death_context`/`relationship` 0) |
| `spouse_endpoint_conflict` | 0 | `no_candidate_data=332` |
| `isolated_parent_cell_children` | 625 | `withheld_by_guard=417`, `missing_parent_identity=208`, `mother_conflict=15` |

The older counters on the same export, for context only (they are M042's
instrument, not this slice's deliverable): `sibling_pairs_without_shared_parent`
186 of 6,966; `name_birth_collisions` 246 (517 nodes, 10 identical parent
sets); `third_parent_rejections` 141; `duplicate_relationship_rows` 1,104
extra over 901 pairs; `people_with_more_than_two_parents` 0;
`placeholder_surnames` 0; `given_names_with_digits` 3;
`impossible_parent_child_gap` 0. These differ from the 2026-11 baseline
table in the script docstring because that table is a different, earlier
full operator export; the numbers here are this export's.

### What the four numbers mean

In one generic sentence each, without names or document text:

- `same_name_split_fragments` counts pairs of people who share a
  canonical (surname, given) name *and* the same recorded parent set, whose
  stated birth data agrees, but who carry different stable ids and no edge
  between them: one person exported twice. The 40 would-count pairs are
  mostly same-name siblings distinguished only by a stated birth date, so
  the counter is an upper bound on true duplicates and the refusal line
  says why the rest were declined (most often `parent_mismatch`, i.e. the
  two same-named people have different recorded parents).
- `borrowed_facts` counts person facts whose own evidence row's leading
  name cell names a *different* canonical person than the node carrying
  the fact: a fact read from one person's row and stored on another. The
  32 are concentrated in the same families the duplicate/shape work
  targets; per-field, birth and death years and places are all affected.
- `spouse_endpoint_conflict` reads the edge's own stated candidate birth
  data (`candidate_birth_year` / `candidate_birth_place`) and counts edges
  that contradict the endpoint they were resolved onto while exactly one
  same-named identity agrees. **This export carries neither column** --
  `csv_export.py` never writes them -- so all 332 spouse edges refuse as
  `no_candidate_data` and the would-count is structurally 0. That zero is
  a data-availability zero, not a clean bill of health: the shape cannot be
  measured until the export carries the candidate's stated reading, which
  is a follow-on (below).
- `isolated_parent_cell_children` counts people whose source row or note
  states a parent cell while no parent-child edge exists. 625 divide into
  417 the INV-03 note already records as withheld (the guard did its job,
  `withheld_by_guard`), 208 with no same-named identity to hold the
  withheld edge (`missing_parent_identity`, the recall gap), and 15 whose
  mother cell the couple-first rule rejected (`mother_conflict`).

### The four predicted shapes, checked against the run

The slice plan predicted four specific instances, one per shape. Checked
against this run by ids (never printed here, per INV-05): three are
confirmed, and the fourth is the data-availability zero above.

1. **The 1882 duplicate pair** -- confirmed as an
   `same_name_split_fragments` candidate: two nodes, one birth date in
   1882, the same parent set, different stable ids.
2. **The borrowed 1861 death** -- confirmed as a `borrowed_facts`
   `death_year`/`death_place` entry on the same 1882 node: its evidence
   row's name cell is a different same-named person, and the cited death
   year is 1861.
3. **The 1882/1888 spouse edge** -- **not measurable on this export**: no
   spouse edge carries candidate birth data (see above). The predicted
   edge's endpoints do exist as same-named people born in 1882 and 1888,
   but the census cannot score it without the candidate columns.
4. **The isolated 1881 child** -- confirmed as an
   `isolated_parent_cell_children` `missing_parent_identity` entry: one
   person born 1881 whose note records a withheld father edge because the
   father cell names several same-named identities.

The opt-in `--list-contamination-candidates` listing prints each candidate
as ids only (`P<n>` plus a stable-id prefix), stdout only, nothing to
disk; it was used to identify the three confirmed instances and is the
only surface that carries ids at all.

### Reproduce the baseline

```bash
python3 scripts/report_identity_defects.py --export-dir odessa_results
python3 scripts/report_identity_defects.py --export-dir odessa_results \
    --list-contamination-candidates   # ids only, stdout
python3 -m pytest -q tests/test_report_identity_defects.py
```

`--directory` is accepted as an alias of `--export-dir`, so the slice
plan's verify line runs unchanged.

### Re-run against this milestone's worktree (2026-11-16)

Re-executed from `.gsd-worktrees/M060` to confirm the numbers above are the
milestone's actual baseline and not a main-checkout artifact:

```bash
python3 scripts/report_identity_defects.py --export-dir odessa_results
```

Exit 0; stdout byte-identical to the recorded run (md5
`bcbb1680f143f099f88712fc96844460`, 1,054 bytes; two consecutive runs on
the same export also match), so every counter and per-reason refusal line
above stands unchanged. The opt-in listing printed the same four
would-counts (40 / 32 / 0 / 625) and their candidates as ids only.

One environment detail worth recording, because it changes a command's
exit code and not its numbers: in a milestone worktree the local
`odessa_results/` holds only the `*_kinship.csv` / `*_kinship.dot` side
files this repo's tests and docs tooling write, not the crawl's export.
`--export-dir odessa_results` now resolves the one full export from the
sibling checkout, prints a single stderr note and keeps stdout, the
name-free surface, unchanged (the export files were staged into the
worktree's `odessa_results/` for the first run and md5-identical to the
sibling-checkout resolution, which is the state the worktree is left in --
side files only). A `--export-dir` that holds neither an export nor a
resolvable sibling export, or that resolves to several, exits 2 rather than
printing an empty census -- an empty census would read as a clean corpus.

### INV-05 status on this tree

The repo-wide suite is **green** here -- `.venv/bin/python -m pytest -q`
reports 2896 passed, 8 skipped, 1 xfailed (one of the skips is the
real-corpus census test, which declines to run when `odessa_results/`
holds only side files rather than exactly one export) -- so no INV-05 red
is open on this tree. The watchlist gate itself still reports its expected loud
**SKIP**: `.venv/bin/python scripts/scan_personal_data.py` finds no
`personal_data_watchlist.txt` on this machine, and the self-test
(`--self-test`) exits 0 with its seeded positive/negative checks.

### Follow-ups

- `spouse_endpoint_conflict` needs `csv_export.py` to write
  `candidate_birth_year` / `candidate_birth_place` on spouse rows before
  the shape can be measured; until then this counter reads 0 by design and
  the 332 `no_candidate_data` refusals are the honest signal.
- `borrowed_facts` has no `no_evidence` refusal on this export because the
  review index supplies an evidence text for every counted field; the
  relationships-snippet fallback (used when no index is present) is what
  exercises `no_evidence`.

## 64. M060/S05 cache-only replay and closeout: the same-name family is three nodes, the validator is clean, and the replay's misses are recorded beside the export (2026-11-18)

(Numbered 55 when written; M054's closeout claimed 55 as well on 2026-11-19 and is the section README points at, so this record takes the next free number. No tracked file cites it by number.)

Section 54 measured the "before". This is the "after" on the corrected engine,
plus the export-side gate the slice was opened for: the GEDCOM/CSV a user
actually receives. INV-05 keeps the whole block name-free -- people are ids,
years and counts only; the subject arrives at runtime as CLI arguments and is
never written here.

### The replay contract (recorded, not implied)

```bash
$REPO/.venv/bin/python scripts/reexport_cache_only.py \
    --given <given> --surname <surname> --contact <contact> \
    --max-tree-search-depth 1 --max-generations 5 --max-requests 5000 \
    --on-miss empty404 \
    --output-dir odessa_results/M060_replay --cache-dir $REPO/.odessa_cache
```

`$REPO` is the checkout root; the milestone worktree's `odessa_results/` is
symlinked to the main checkout's, so the evidence survives a worktree loss.

Measured (exit 0, run 2026-11-18):

| contract item | value |
|---|---:|
| live requests | 0 |
| live-request log lines | 0 |
| cache hits | 6,968 |
| cache misses (`--on-miss empty404`) | 1,918 |
| review documents stored | 405 |
| people rows | 5,236 |
| relationship rows | 15,601 |

**The 1,918 misses are part of the result, not noise.** The run is
recall-seeded from its own `<base>_review_verdicts.jsonl` sidecar: the seeded
names are identities the pre-fix cache never held, so a warm cache cannot
serve them and every seed's search is a guaranteed miss. A fix that mints
identities the pre-fix cache never searched cannot be miss-free; the export is
DEGRADED on those searches and is never presented as a clean replay. Live
requests are still structurally zero -- the replay runner replaces the
transport with a raising sentinel.

### The corrected same-name shape

Group = people rows whose surname equals the depth-0 root's surname and whose
given name is the subject given name or its `s` variant.

| id | birth year | spouse edges | children | duplicate child names | death facts |
|---|---:|---:|---:|---:|---|
| P1386 | 1881 | 0 | 0 | 0 | none |
| P139 | 1882 | 0 (spouse column present) | 6 | 0 | none |
| P193 | 1888 | 1 | 2 | 0 | none |

All ten shape assertions true: exactly three nodes; birth years 1881/1882/1888
each exactly once; no 1861 death on the 1882 node; no death year or death place
anywhere on it; one copy of its child set; the 1888 node carries a spouse and
children; the 1881 node is isolated. The 1882 node carries no World War I death
context and no 1913 union.

`scripts/m060_replay_shape_census.py --export-dir <export> --json` is the
read-only, name-free instrument behind that table; it exits 0 only when the
shape assertions and the GEDCOM gates below all hold.

### The before/after, on the same cache

The pre-fix export (`odessa_results/`, written 2026-11-16 22:43) gives the
controlled comparison, because both exports are replays of the same warm
cache:

| id | birth year | spouse edges | children | duplicate child names | death year |
|---|---:|---:|---:|---:|---:|
| P27 | 1882 | 1 | 0 | 0 | **1861** |
| P4845 | 1882 | 1 | 12 | 6 | none |
| P4852 | 1881 | 0 | 0 | 0 | none |
| P4853 | 1888 | 0 | 0 | 0 | none |

So the "before" is four nodes: **two** 1882 identities (one carrying the
borrowed 1861 death, the other twelve children of which half are duplicates),
and a hollow 1888 node. The "after" is the three-node table above: one 1882
identity with the six children, one 1888 identity with its spouse and two
children, and the isolated 1881 node.

Census counters from `scripts/report_identity_defects.py`, both exports, one
instrument (the "before" run reproduces section 54's numbers byte-for-byte):

| counter | before | after |
|---|---:|---:|
| people rows | 5,115 | 5,236 |
| relationship rows | 14,457 | 15,601 |
| `same_name_split_fragments` | 40 | 35 |
| `borrowed_facts` | 32 | 36 |
| `spouse_endpoint_conflict` | 0 (`no_candidate_data`=332) | 0 (`no_candidate_data`=326) |
| `isolated_parent_cell_children` | 625 | 524 |
| same-name group nodes | 4 | 3 |

Comparability caveat, stated rather than smoothed over: this is not a
controlled A/B on identical inputs. The after export is recall-seeded, carries
1,918 misses, and holds 121 more people rows. `borrowed_facts` rising 32 -> 36
(birth_year 9 -> 8, death_year 8 -> 11, death_place 9 -> 11, birth_place 6 -> 6)
is recorded as measured; the extra people the replay reached bring extra
evidence rows with them, and the counter is not size-normalised. What the fix
claims is the same-name group's shape, and that is controlled: same cache,
same corpus, the routing is the only difference.

Section 54 recorded 5,116 people rows; today's re-read of the same file is
5,115. The export was re-written at 22:43 the same day, after that measurement,
so the two numbers are the same export at two moments, not a contradiction.

### GEDCOM and CSV gate

`scripts/validate_gedcom.py` over the replayed export exits 0:

```
ok (INDI=5236 FAM=1507 SOUR=109, unique _SID=5236, duplicate _STID groups=304)
errors=0  warnings=304
```

- duplicate `_SID` = 0 (5,236 unique over 5,236 records);
- dangling references = 0;
- families with a duplicate child set = 0, in both senses (a repeated `CHIL`
  reference inside one `FAM`, and two `FAM` records sharing an identical child
  set);
- the 304 `duplicate_stid` findings are validator **warnings**: `_STID` is the
  content binding, `_SID` is the identity, and the writer is allowed to share a
  content binding;
- impossible death-before-birth dates are **0 inside the same-name group** but
  17 across the whole export. That residual is pre-existing and unrelated: the
  pre-fix export has 22 of 6,702 INDI (0.33%) and this one 17 of 5,236 (0.32%),
  none of them one of the three nodes. It is reported, not gated, and is a
  follow-up below rather than a claim of this slice.

CSV inspection: `*_people.csv` carries the three ids above and no fourth
same-name node. The 1882 identity's `other_given_names` is empty -- it does not
carry the `s` spelling. The 1881 identity's `other_given_names` holds that one
alternate spelling because its own source row states both spellings; that is a
source-stated fact on an isolated node, not the merge that was fixed. The 1882
identity's `spouses` column names its co-parent, while its relationships rows
carry no explicit spouse edge (the CSV derives the column from GEDCOM family
co-parenthood) -- spouse-shape checks must read the column, not the edges.

Both exports keep their evidence: `odessa_results/M060-replay-evidence.json`
(gitignored operator state) records the replay contract, the counters, the
three nodes, the shape assertions and the validator report from the actual run,
with the miss count beside the export exactly as above.

### Reproduce

```bash
$REPO/.venv/bin/python scripts/reexport_cache_only.py --given <given> \
    --surname <surname> --contact <contact> --max-tree-search-depth 1 \
    --max-generations 5 --max-requests 5000 --on-miss empty404 \
    --output-dir odessa_results/M060_replay --cache-dir $REPO/.odessa_cache
$REPO/.venv/bin/python scripts/m060_replay_shape_census.py \
    --export-dir odessa_results/M060_replay --json
$REPO/.venv/bin/python scripts/validate_gedcom.py \
    odessa_results/M060_replay/*.ged
$REPO/.venv/bin/python scripts/report_identity_defects.py \
    --export-dir odessa_results/M060_replay
```

### Decisions recorded

- **Exact-suffix identity route** (`exact_suffix_identity_route`,
  `--no-exact-suffix-identity-route`): a row whose own stated birth year
  disagrees with the identity it would join mints/joins its own stated-year
  identity, and only the exact stated year is preferred when several variants
  agree; zero or two-plus exact matches stay ambiguous. The flag restores the
  pre-M060 routing exactly and is the field rollback
  (`tests/test_crawl_same_name_contamination.py::test_rollback_flag_keeps_the_1888_facts_on_the_1882_identity`).
- **Row-scoped provenance, never document-wide**: the family that justifies a
  mint is the row's own stated parent pair plus the children that record places
  under that pair. Deriving it by name+year across a whole compilation
  document over-collects (a measured 13 spouses on one document) and must not
  ship.

### Repo-wide suite at closeout (2026-11-18)

`pytest -q` from the milestone worktree: **2,990 passed, 5 skipped, 1
xfailed, 3 failed** in 115 s. The targeted M060 battery is green: 200 passed
across the eleven suites in this slice's task list, and the INV-02 guard
(`tests/test_invariants.py -k inv_02`) 4 passed. The three reds are recorded
here with their measured cause rather than waived:

1. `tests/test_invariants.py::test_inv_05_verdict_store_is_gitignored` and
2. `tests/test_survey_non_bessarabian.py::test_name_match_report_is_written_only_under_gitignored_dir`
   are **worktree-environment** reds, not code reds. This worktree's
   `odessa_results/` is a symlink to the main checkout (created so the
   gitignored replay evidence survives a future worktree loss, as T04's
   evidence did not). `git check-ignore -q odessa_results/...` exits 128 with
   `fatal: pathspec ... is beyond a symbolic link`, so both tests see "NOT
   gitignored". A normal clone with a real `odessa_results/` passes; the
   symlink is operator state, not a tracked file.
3. `tests/test_verdict_ground_truth_gate_real.py::test_real_corpus_gate_pins_floor_and_baseline`
   is **operator-state stale**, with two independently measured causes:
   - With the gate's own `--on-miss abort`, the replay stops on exactly one
     `POST .../hsearch` miss (`cache_hits=1987 cache_misses=1
     live_requests=0`). That miss is the 1888 identity this slice now mints:
     its seed search is not in the pre-fix warm cache. A fix that mints
     identities the pre-fix cache never searched cannot be miss-free from that
     cache (T05's replay contract says the same with 1,918 misses).
   - With `--on-miss empty404`, the replay runs but is degraded on 1,918
     seeded searches, and the floor correctly refuses it: 18 correct-marked
     facts read `fact-missing` (3 person, 15 relationship), `floor_green`
     false. That is the degraded-replay signature, not a proven graph
     regression -- the gate's abort policy exists precisely so a degraded
     replay is never scored.
   - The pinned golden is also older than the operator's verdict store: the
     sidecar was re-anchored on 2026-11-10 (backup
     `..._review_verdicts.jsonl.pre-reanchor-20261110T094226934426Z`) after
     the golden was recorded on 2026-11-04. Under today's store the pre-fix
     export itself resolves 815 correct facts (0 lost), not the golden's 141,
     so the baseline cannot match regardless of this slice's routing.

A warm cache is not repairable offline: the honest closeout is to record the
miss and leave the gate red. The operator step is to warm the cache with the
post-fix algorithm (one live run), then re-record
`tests/golden/ground_truth_baseline.json` -- never lower `correct_found` to
make the red pass.

### Follow-ups

- Verdict-gate re-baseline after one post-fix live warm-up (see the closeout
  block above): regenerate the golden against the re-anchored sidecar, and
  only then expect `test_real_corpus_gate_pins_floor_and_baseline` to run green
  instead of aborting on the minted identity's one uncached search.
- The 17 whole-export impossible death-before-birth dates (0.32%, unchanged in
  rate from the pre-fix export) are a real borrowed-death-fact residual outside
  the same-name group. The graph already notes two of them with a sanity note;
  the rest carry split-identity notes. Making the death-fact provenance check
  apply to every fact, not only same-name joins, is the next measurement.
- `borrowed_facts` 32 -> 36 on a larger, recall-seeded export: re-measure on a
  size-matched export before treating the direction as real.
- `spouse_endpoint_conflict` is still a data-availability zero: the CSV carries
  no `candidate_birth_year` / `candidate_birth_place` columns (326
  `no_candidate_data` refusals). Unchanged from section 54's follow-up.

## 56. M060/S06 death-before-family baseline: the counter that can see an infant holding an adult family (2026-11-18)

Section 54 measured the four contamination shapes. The shape this slice was
opened for was still invisible to the instrument: a death-correct infant
holds an adult marriage and a child while a same-named adult fragment holds
the rest of the children. `scripts/report_identity_defects.py` now carries
counter 11, `death_before_family_reattachment`, so the pass that moves the
family has a before/after number. This is the first measured baseline (the
"before"), recorded name-free and id-free per INV-05.

### The command

The census stays offline, read-only and name-free: it opens no socket, reads
no `.odessa_cache`, writes nothing to disk, and prints no person name, no
document text and no input filename. Marriage years are not in the CSV
export (there is no marriage column), so the counter reads them from the
review index's own `marriages` block beside the export; a run without an
index measures child births only.

```bash
python3 scripts/report_identity_defects.py --export-dir odessa_results
python3 scripts/report_identity_defects.py --export-dir odessa_results \
    --list-contamination-candidates   # ids only, stdout
python3 -m pytest -q tests/test_death_before_family_census.py \
    tests/test_report_identity_defects.py
```

Two consecutive runs over the same export are byte-identical (md5
`4779f3b3ed4418ff0fe837e2277e6dd5`, 1,218 bytes, 25 lines). The export is
the same 5,115 people rows / 14,457 relationship rows measured in section
54, so the numbers are comparable with that baseline.

### What the counter counts

For every person with a parseable death year, it inspects the recorded
marriage years and the children's stated birth years. A person is a
candidate when a family event falls more than one year after the death. A
candidate becomes a would-reattach only when exactly one same-named identity
is positively identified as the adult the family belongs to:

1. the source-corroborated tier -- the identity is recorded as the spouse of
   the same marriage partner, or as a recorded parent of one of the
   children; then
2. the data-corroborated tier -- the identity states the same birth data
   (year or place on both sides).

An identity with a death before the last family event, or a birth too late
to be an adult at the first one, is never admissible. An identity already
joined to the person by an edge is not a reattachment target.

### Measured baseline (2026-11-18)

| counter | measured | per-reason refusals |
|---|---:|---|
| `death_before_family_reattachment` | 10 | `no_family_edges=424`, `no_adult_identity=16`, `missing_event_date=5`, `multiple_candidates=3` |

`ambiguous_spouse` and `direct_edge` are zero on this export; each has a
fixture in the test module that triggers it, plus a healthy twin that does
not.

The ten would-reattaches are the honest upper bound of the shape. Seven are
identified by identical stated birth data (the same stated year, and the
same stated place as well in every one of them) between a person whose stated death
precedes their recorded family and the fragment that states no death: the
duplicate the death belongs to. Three are identified through the source's
own family rows instead (the same recorded marriage partner or the same
recorded child), and one of those three is the slice's own 1848 infant/adult
pair, whose adult fragment states no birth data at all.

### The one documented widening, and what it means for the fix

The counter's same-name pool is the engine's `person_identity_key` group
widened by one transliteration fold: the corpus writes the same umlaut both
ways, and the census reads the two spellings as one family name. The fold is
census-local and documented as such -- INV-02 forbids a similarity heuristic
in the engine's identity decisions, and the variant table is the explicit
link a merge must go through.

Measured effect, stated rather than smoothed: with the engine's own
(unfolded) key the count is 9 and one refusals-bucket entry moves from
`no_adult_identity` to counted; the fold adds exactly that one pair and no
spurious ones.

**This is the actionable finding for the pass.** The 1848 pair is *not* one
name group under the engine's variant table, because the two spellings have
no explicit entry there. The reattachment pass therefore has to either
(a) add the explicit variant-table entry linking the two spellings of this
family name -- the operator-maintained mechanism INV-02 explicitly allows --
or (b) find the adult through the source-corroborated structural link (same
recorded marriage partner, same recorded children) rather than through the
name key. Until one of those lands, the census sees the shape and the engine
does not, and the before/after number cannot move.

### Reproduce

```bash
python3 scripts/report_identity_defects.py --export-dir odessa_results
python3 -m pytest -q tests/test_death_before_family_census.py
```

The verify line in the slice plan names
`.venv/bin/pytest -q tests/test_death_before_family_census.py
tests/test_report_identity_defects.py`; both modules are green here (82
passed).

### Closed by the reattachment pass (T02)

The name-group gap above is closed the way (a) describes: an explicit
surname group now links the two transliterations of that family name in
`odessa_tool/data/name_variants.json`, with a guard in
`tests/test_normalization.py` pinning that one identity key comes out. The
entry alone would have been unsafe, because the duplicate merge would then
have collapsed the name-only adult fragment INTO the death-holding identity
-- exactly the defect. The merge now refuses a pair where a stated death
precedes the family the pair holds (`_family_postdates_stated_death`), so
the fragment survives to be the adult the family moves onto. Both spellings
are the same German surname (the umlaut written with and without its ``e``);
the entry is the curated, reviewable mechanism INV-02 names, not a similarity
heuristic, and the census's ue/u fold found exactly this one pair and no
spurious ones across the whole 5,115-person export.

### Follow-ups

- `no_family_edges=424` is dominated by people with a death year and no
  marriage record and no child edge anywhere in the export; it is the honest
  "nothing to judge" bucket, not a defect count. Do not read it as work.
- The counter reads marriage years from the review index only, so an
  operator running the census against a bare CSV pair sees child births only
  and more `missing_event_date` refusals. That is data availability, not a
  behaviour change.

## 57. M060/S06 death-before-family reattachment: the predicate the measured corpus needed, the census before/after, and the replay that stays degraded (2026-11-18)

> **Superseded by section 58 on the same day.** The analysis below stands as
> the measurement that located the shape; its conclusion (a degraded replay,
> id-level demo unproven) was resolved by section 58's clean replay, which
> also names the two predicate defects this section's widening did not reach.

Section 56 recorded the counter and its first baseline. This section records
what the pass needed in order to act on the corpus the counter measured, the
before/after numbers, the export gates, and the one claim that is *not* proven.
INV-05 keeps it name-free: ids, years and counts only.

### The predicate gap the replay exposed

On the pre-fix export the target family has this shape, by ids:

| identity | birth | death | spouse edges | children | recorded marriage |
|---|---|---|---|---:|---|
| P325 (infant) | 22 Feb 1848 | 14 Aug 1848 | 0 | 1 (a death-record child, no birth year) | 1875 with P68 |
| P374 (adult) | -- | -- | 0 | 4 | 1875 with P68 |

The marriage is **recorded** but its spouse *edge* was refused by the
per-document gate ("marriage year is after the death"), and the pass read
marriage years only through linked spouse edges. So the pass saw no dated
family event at all and skipped the identity; the target-identification tier
was blind in the same way (it looked for the same marriage partner through
edges). Two narrow widenings close that, both in `odessa_tool/graph.py`:

1. `_dated_family_event_years` / `_dated_marriage_years` now read every
   recorded union (`_marriages`, built once per call into a per-person index)
   rather than only linked spouses. A recorded marriage IS the source's
   statement that names the person as a participant, which is exactly what the
   pass's own docstring requires; a refused edge is a gate decision, not a
   retraction of the row.
2. `_death_before_family_target`'s source-corroborated tier accepts a recorded
   marriage with the same partner as corroboration, and the pass offers
   recorded partners alongside spouse edges.

Pinned by
`tests/test_death_before_family_reattachment.py::test_a_recorded_marriage_without_a_spouse_edge_still_moves_the_family`,
which reproduces the measured shape (one no-birth child edge, recorded 1875
marriage, no spouse edge) and asserts the move: infant keeps birth, death and
parents only; the adult owns all children and the recorded marriage; the second
call is a no-op. Built to the same measured before-shape, the pre-widening code
ended in `withhold-family reason=ambiguous-target` — the family was withheld
from a person who could not be identified, which is the honest but useless
answer.

### Census before/after (`scripts/m060_s06_replay_census.py`)

The instrument is new and name-free; it reads the people/relationships CSVs,
the review index's marriage block and the GEDCOM, and prints ids, years and
counts only. Two export-wide counters must be zero:

| counter | before (`odessa_results`, pre-fix) | after (`odessa_results/M060_S06_replay_d1c`) |
|---|---:|---:|
| `death_before_family_identities` (died under 12, every dated family event >1y after the death) | 14 | **0** |
| `borrowed_death_identities` (dated marriage >18y after the death, every event after it) | 11 | **0** |
| `duplicate_child_families` | 0 | 0 |
| people rows | 5,115 | 4,456 |
| relationship rows | 14,457 | 13,151 |

Comparability caveat, stated rather than smoothed: this is not a controlled
A/B. The after export is **94 searches short** of the cache (the M060 identity
changes alter which relatives are found, so the new search set is not fully
cached), so 659 fewer people rows. The counters are not size-normalised; what
the fix claims is that neither predicate has a surviving instance on the
exported graph, and both are zero.

### The export gate

`scripts/m060_s06_replay_census.py` over the replay export:

```
ok (INDI=4456 FAM=1249, unique _SID=4456)
errors=0  duplicate _SID=0  dangling=0  duplicate child families=0
impossible death-before-birth: 6 whole export (pre-fix: 22 of 5,115)
```

The duplicate `_STID` groups remain validator **warnings** (255): `_STID` is
the content binding, `_SID` is the identity. The whole-export
impossible-death-before-birth residual is pre-existing and outside this slice's
families (0.33% before, 0.13% after), reported and not gated.

### The replay contract and its honest status

```bash
$REPO/.venv/bin/python scripts/reexport_cache_only.py --given <given> \
    --surname <surname> --contact <contact> --max-tree-search-depth 1 \
    --max-generations 5 --max-requests 5000 --on-miss empty404 \
    --output-dir odessa_results/M060_S06_replay_d1c --cache-dir $REPO/.odessa_cache
```

Measured: exit 0, live requests **0**, live-request log lines 0, cache hits
6,922, cache misses **94**. The 94 misses are part of the result: the crawl is
DEGRADED on those searches and is never presented as a clean replay. (The same
run at `--max-tree-search-depth 2` misses 5,033, which is why depth 1 is the
contract here — it is the pre-fix export's own shape.)

What the replay proves: no death-before-family or borrowed-death identity
survives anywhere in the exported graph, and the export is structurally valid.
What it does **not** prove: the slice plan's id-level demo ("P325 infant-only,
P374 adult with the full family"). Ids are per-export handles and every replay
re-assigns them; the replay's 1848 infant still holds one child edge and the
recorded marriage after the pass, because under the 94 missing searches its
edges and facts are not the ones the pre-fix export measured (a merged child
with a stated birth makes the family look partly legitimate, so the pass
correctly leaves it alone). The pass itself is proven on the measured
before-shape by the unit test above; a faithful real-corpus A/B needs either a
warm cache that matches the current search set or an offline stored-corpus
replay, and `scripts/replay_stored_corpus.py` (added here) is the instrument
for the latter:

```bash
$REPO/.venv/bin/python scripts/replay_stored_corpus.py \
    --index odessa_results/Musterberg_Lydia_review.json \
    --subject <Given>|<Surname> --subject <Given>|<Surname> \
    --output-dir odessa_results/M060_S06_replay_graph
```

It rebuilds the graph from the index's stored documents through the real
extraction seam (no socket, no cache) and then runs the crawl's post-crawl
passes, so two runs differ only by `--no-death-before-family-reattach`. On the
targeted family it reproduces contaminated merge state (a same-name child of an
earlier generation merges into a register child, giving the pass a family event
before the death), which is why that path is recorded as the next instrument's
work rather than as this slice's evidence.

### Evidence

`odessa_results/M060-S06-replay-evidence.json` (gitignored operator state)
records the replay contract and miss count, the census before/after, the
GEDCOM gates, the pre-fix ids beside the after ids, the predicate widening and
the two open items below.

### Follow-ups

- Re-warm the cache for the 94 new searches (or extend the stored-corpus
  replay) and then repeat the id-level demo; until then the id-level claim is
  unproven while the shape counters are zero.
- The targeted stored-corpus replay mints a dateless same-name adult when the
  recorded-marriage target is not identifiable; that is the designed fallback,
  but on the Ludwig group it can leave two adults for a human to merge. Worth
  measuring once the full stored-corpus replay is affordable.

## 58. M060/S06 closed on a clean replay: the two predicate defects section 57's widening did not reach, the id-level demo proven, and the INV-03 residual stated (2026-11-18)

Section 57 recorded the shape, the census counter and a DEGRADED replay (94
cache misses) that could not pin the slice's id-level demo. The cache was
re-warmed and the replay is now clean: exit 0, 7,018 cache hits, **0** misses,
0 live-request log lines, sentinel transport. The demo is proven on it, but
only after two further predicate defects surfaced -- the ones this section
records. INV-05: ids, years and counts only, no names.

### The two defects the degraded replay hid

Both are in `_reattach_death_before_family_edges` and both are *predicate*
bugs, not corpus quirks:

1. **One impossible edge shielded the whole family.** The pass requires EVERY
   dated family event to fall after the death. The measured 1848 infant also
   held a b.1799 child edge (the coupled Michael shape from T03), and that
   edge -- impossible on its own dates, and rejected by the chronological
   withhold pass either way -- read as "some of this family fits before the
   death". The pass skipped the identity entirely and only the withhold pass
   ever touched it. Fix: `_plausible_family_event_years` drops events the
   person's own stated birth makes impossible (marriage before
   `birth + MIN_MARRIAGE_AGE_YEARS`, child before
   `birth + MIN_PARENT_CHILD_GAP_YEARS`); the move then leaves the impossible
   edge where it is for sub-pass 9 to reject on its own arithmetic.
   Pin: `test_an_impossible_pre_birth_child_does_not_shield_the_family`.

2. **The adult could not be identified without a totally blank fragment.**
   The target search's third tier wanted an identity with no vital facts at
   all. The real adult fragment states a birth PLACE (from another same-named
   person's document -- the infant's own note says so) and holds one child of
   the same family. Name-only identification therefore ended in
   `withhold-family reason=ambiguous-target`. Fix: the tier now asks for a
   *source-stated family link* -- a shared child, a shared recorded partner,
   or a child recorded as a SIBLING of one of this family's children -- and no
   longer requires blankness (a stated place is not a contradiction; the
   candidate has already passed the death/birth arithmetic). A same-named
   adult with a genuinely different family shares none of those links and is
   still withheld. Pins:
   `test_same_family_adult_fragment_is_identified_by_a_sibling_link`,
   `test_a_separate_family_with_the_same_name_is_still_withheld`.

A third, ordering defect showed up only once the move fired: the recorded
1875 union named the infant and the **1837-death Ludwig fragment** at move
time, and that fragment's own reattachment later moved its endpoint to the
adult -- leaving the union keyed to the infant after the infant's family had
already moved. The union therefore follows the PERSON now (every union with
the person as an endpoint moves), which is order-independent and idempotent.
Pin: `test_the_recorded_union_follows_the_person_even_when_it_names_another_id`.

### Clean replay result (`odessa_results/M060_S06_replay_d4`)

Census (`scripts/m060_s06_replay_census.py`, calibrated by stable rows --
name plus stated years -- never by a hardcoded id, because a replay
re-assigns every handle):

| counter | before (`odessa_results`, pre-fix) | after (clean replay) |
|---|---:|---:|
| `death_before_family_identities` (still HOLDS a family edge) | 16 | **0** |
| `borrowed_death_identities` | 15 | **0** |
| `review_only_death_before_family_identities` (family withheld, INV-03) | 8 | 3 |
| `duplicate_child_families` (GEDCOM) | 0 | 0 |
| whole-export impossible DEAT-before-BIRT INDI | 22 of 5,115 | 6 of 4,471 |
| people / relationship rows | 5,115 / 14,457 | 4,471 / 13,165 |

The id-level demo, resolved by stable row:

- the 1848 infant states 1848/1848, keeps its parents, and holds **no**
  spouse edge and **no** child edge;
- the adult fragment (no death) holds the recorded 1875 marriage with the
  partner AND every child the pre-fix pair held between them -- the only
  pre-fix child not carried over is the b.1799 one, which the chronology
  rejects (INV-03: edge rejected, person kept);
- the Ludwig group resolves to one family holder, with the 1837 death left on
  a distinct death-correct identity and no identity holding a death its own
  family contradicts;
- the P374->P397-class parent-child edge is absent (`edge_absent=true`).

GEDCOM gates: duplicate `_SID` 0, dangling references 0, duplicate child
families 0 (both inside one FAM and across FAMs), in-family impossible
DEAT-before-BIRT 0, and the whole-export residual strictly down (22 -> 6).
The census exits 0.

### Why "review-only" is a category, not a failure

Three identities still state a child death while the review index carries a
recorded marriage naming them, and they export NO family edge. That is the
INV-03 answer when the target is ambiguous: the edge is rejected, both people
are kept, and the review index deliberately keeps every source derivation for
a human. Gating that number would gate the invariant itself, so it is
reported beside the gated counter (`--json` key
`review_only_death_before_family_identities`).

### Residuals recorded, not fixed

- **Two spellings of the wife's surname stay two identities** (the register
  itself writes both). The export's inferred FAM groupings attach each child
  to the identity its own row names, so one Ludwig identity shows two inferred
  "wife" groupings plus a third whose HUSB/WIFE assignment the GEDCOM NOTE
  calls arbitrary (neither parent states a sex). Validated against the source
  rows and the exporter's notes; a human merge of the two spellings is the
  intended resolution (INV-02 never guesses a similarity).
- **Duplicate child identities**: the export still carries several identities
  with the same name AND the same stated birth (a pre-existing, export-wide
  shape: 261 such groups). One family now collects two of them as children.
  The pass moved exactly the edges the infant held; it cannot merge the
  duplicates, and the GEDCOM "no duplicate child family" gate is about FAM
  child sets, which is 0.
- The 6 whole-export impossible DEAT-before-BIRT identities are pre-existing
  and outside this slice's families; the census reports them and gates
  "not worse than the pre-fix export".

### Reproduce

```bash
$REPO/.venv/bin/python scripts/reexport_cache_only.py --given <given> \
    --surname <surname> --contact <contact> --max-tree-search-depth 1 \
    --max-generations 5 --max-requests 5000 --on-miss abort \
    --output-dir odessa_results/M060_S06_replay_d4 --cache-dir $REPO/.odessa_cache

$REPO/.venv/bin/python scripts/m060_s06_replay_census.py \
    --export-dir odessa_results/M060_S06_replay_d4 \
    --before-export-dir odessa_results \
    --identify "infant=<given>|<surname>|1848|1848" \
    --identify "adult=<given>|<surname>" \
    --identify "partner=<given>|<surname>|1837|1895" \
    --identify "ludwig=<given>|<surname>|1837|1895" \
    --identify "absent-parent=<given>|<surname>" \
    --identify "absent-child=<given>|<surname>|1799" \
    --before-identify "infant=<given>|<surname>|1848|1848" \
    --before-identify "adult=<given>|<surname>" --json
```

`odessa_results/M060-S06-replay-evidence.json` (gitignored operator state)
carries the replay contract, the before/after census, the GEDCOM gates, the
stable-row calibration beside the pre-fix handles, and the residual
adjudication above.

## 59. Auto-snapshot committed an executor diagnostic dump of stored register documents: untracked at closeout, the history scrub is open (INV-05, 2026-11-18)

What happened. During M060 execution, and before the closeout unit ran, an
automated working-tree snapshot ("pre-dispatch, uncommitted changes after N
inactivity", then an early "chore: auto-commit after stop") swept the whole
milestone worktree -- including an executor temp directory holding the
cache-mode replay's diagnostic output -- into git. The directory contained
~1.2k stored review-document JSON files, each carrying a document's full
fetched register text (0.1-0.25M characters), plus three review JSONs with
structured name fields. That is exactly the data INV-05 keeps out of tracked
files: real families, not synthetic fixtures.

Why the gate did not fire. The milestone worktree's clone carries no
`personal_data_watchlist.txt` (watchlists are deliberately uncommitted
operator state), so the pre-commit hook took its designed loud-skip path.
The hook's own docstring names this as the failure signal on the machine
that owns a watchlist; a snapshot commit made from a worktree is the class
of commit where that signal is silent by design.

Full inventory found by the closeout sweep (`git ls-files`): tracked
operator-corpus artifacts across five directories plus one blob, 1,361
paths in total --

- `.gsd-exec-tmp-t04/` -- 1,188 paths: a cache-mode replay's stored review
  documents (each carrying the document's full fetched register text,
  0.1-0.25M characters) and review JSONs.
- `.gsd-exec-tmp-s02/` -- 5 paths: a review probe with subject/people name
  fields, per-fact evidence text, and 3 stored review documents.
- `.gsd-exec-tmp-s03/` -- 2 paths: a review summary with subject/people
  name fields and evidence text.
- `.gsd-uat-tmp/` -- 20 paths: UAT evidence temp holding review JSONs and
  verdict-store sidecars.
- `.artifacts/browser/` -- 145 paths: GSD browser-session artifacts
  (screenshots, HARs, network logs).
- `odessa_results` -- 1 path: a tracked symlink blob pointing at the
  operator's real output directory.

Containment applied at closeout (2026-11-18): every path above was removed
from the index (`git update-index --force-remove`; disk copies preserved)
and `.gitignore` now covers `.gsd-exec-tmp-*/`, `.gsd-uat-tmp/`,
`.artifacts/` and both spellings of `odessa_results`. The follow-up
auto-commit must land the staged removal; verify with
`git ls-files | grep -cE '^\.(gsd-exec-tmp|gsd-uat-tmp|artifacts)'` == 0,
`git ls-files | grep -c '^odessa_results'` == 0, and `git check-ignore`
covering all five patterns. None of these paths is referenced by any test,
source module or script (checked at closeout).

Still open, narrowed to the `milestone/M074` line (2026-11-27). The
data remains in local history in the sweep-era commits (the temp dumps
first entered via feature-era and snapshot commits -- e32... for the UAT
probe, dba... for the browser artifacts, 745... for the t04 replay dump --
plus a tracked odessa_results symlink), and the INV-05 policy is "tracked
files and git history carry no real personal data". Nothing has been
pushed.

The M059 purge (sections 83/84/88/89) executed the same removal on the
census line: the corpus payload was purged from every ref of that line and
its gates now read 0. It cannot reach the `milestone/M074` line, whose
inherited history re-imported the payload-era parents with that line's
restoration (84.1). That line is where this section's debt now lives:
`--history` measures **125 hits across 40 reachable blobs, 0 structural
assertion failures** in the operator checkout today, and section 88 shows
all 40 blobs are reachable only from `milestone/M074` while `main`'s blob
surface is 0. The scrub is therefore a per-ref problem, not a whole-repo
one. Section 84.2's parked "M074-line M060 pass" is this section's
remaining work.

### 59.1 The guard gap is closed (M072/S01 T01, 2026-11-27)

Hardening option 1 landed in full in `.githooks/pre-commit`, pinned by the
new `tests/test_precommit_guard.py` (19 tests) and the pre-existing
`tests/test_invariants.py` INV-05 guard:

- **Rule 1, operator-artifact fail-closed.** `git ls-files` -- the index,
  i.e. exactly what the commit would contain, and the same surface the
  manual pre-closeout sweep reads -- is matched against the five artifact
  classes inventoried above. Any hit prints the offending paths and the
  do-not-weaken remedy and exits 1. The rule is watchlist-independent by
  design, so it fires in precisely the worktree state where the
  personal-data scan can only skip: the mechanism behind this incident.
- **Rule 2, worktree-aware watchlist.** Inside a `*/.gsd-worktrees/*`
  checkout the hook resolves the parent clone's watchlist
  (`<worktree>/../../personal_data_watchlist.txt`) and invokes the
  scanner with an explicit `--watchlist` from the worktree root. A plain
  checkout never looks outside itself. With no watchlist anywhere the hook
  keeps the K002 loud skip and exits 0.

Option 2 (constraining snapshot commits to source/docs paths) was **not**
taken: GSD owns those commits, and the fix belongs on this side of the
boundary. The manual sweep stays useful as a cheap pre-closeout check
(`git ls-files | grep -E '^\.(gsd-exec-tmp|gsd-uat-tmp|artifacts)'`,
extended to `odessa_results`), but it is now enforced rather than merely
documented.

### 59.2 The operator-owned history scrub (name-free procedure)

This is an operator step, not an agent-executable fix: it needs the real
watchlist (uncommitted operator state, absent from every milestone
worktree), a verified rollback bundle, and an explicit go-ahead before a
one-way rewrite. The repo already owns the tooling -- the four M059 gates
(`scripts/m059_backup_bundle.py`, `m059_rewrite_dry_run.py`,
`m059_rewrite_apply.py`, `m059_resync.py`) -- so do not improvise a fresh
history operation; those tools encode the scope, the fail-closed checks and
the name-free output. Run every step **in the operator checkout that holds
`personal_data_watchlist.txt`**, never in a milestone worktree.

1. **Back up and park.** A fresh all-refs bundle, verified, kept (the
existing `.gsd/pre-removal-*.bundle` backups are never deleted):

       .venv/bin/python scripts/m059_backup_bundle.py --repo . \
         --bundle .gsd/m072-pre-rewrite.bundle \
         --require-ref refs/heads/milestone/M074

   The tool runs `git bundle verify`; a failed verification is a stop
   condition. Rollback is restoring from this bundle, never an automatic
   mutation.

2. **Dry-run the map and compare it to the committed baseline.** The
in-scope id sets live in `docs/m059-purge-inventory.md`; the boundary
(what must not be purged) lives in `docs/m059-purge-scope.md`:

       .venv/bin/python scripts/m059_rewrite_dry_run.py --repo . \
         --watchlist personal_data_watchlist.txt \
         --inventory docs/m059-purge-inventory.md \
         --scope docs/m059-purge-scope.md

   Any drift from the documented counts, or a section-1 ref the map does
   not move, is a stop condition -- re-measure the inventory at the current
   HEAD before applying rather than editing the baseline to fit.

3. **Apply the scrub over the affected paths.** With `--apply` the tool
clones a mirror (the rewrite never runs in the live work tree), scrubs
every matched token to the fixed `REDACTED` placeholder, appends the
one-way trailer to every reachable commit so pre-rewrite ids cannot be
fast-forwarded back, and moves every ref atomically:

       .venv/bin/python scripts/m059_rewrite_apply.py --repo . \
         --watchlist personal_data_watchlist.txt \
         --inventory docs/m059-purge-inventory.md \
         --scope docs/m059-purge-scope.md \
         --bundle .gsd/m072-pre-rewrite.bundle \
         --require-ref refs/heads/milestone/M074 --apply

   Without `--apply` it is a read-only pre-flight and mutates nothing.
   Where the purge is path-shaped rather than token-shaped -- the five
   artifact path classes inventoried above -- the equivalent generic
   operation is

       git filter-repo --invert-paths \
         --path .gsd-exec-tmp-t04/ --path .gsd-exec-tmp-s02/ \
         --path .gsd-exec-tmp-s03/ --path .gsd-uat-tmp/ \
         --path .artifacts/ --path odessa_results \
         --refs milestone/M074 --force

   Prefer the repo tool: it also proves the token surfaces, while a bare
   `filter-repo` run proves only the path surface. `git filter-repo` is not
   installed in this venv at record time; it is a PyPI wheel
   (`pip install git-filter-repo`) and is only the fallback for the
   path-shaped half.

4. **Re-seat the checkouts.** The apply tool deliberately leaves worktrees
untouched. Read the read-only report first and confirm each worktree's
`changed N path(s)` is stale-index drift rather than work in progress, then
apply:

       .venv/bin/python scripts/m059_resync.py --repo . \
         --watchlist personal_data_watchlist.txt \
         --bundle .gsd/m072-pre-rewrite.bundle
       .venv/bin/python scripts/m059_resync.py --repo . \
         --watchlist personal_data_watchlist.txt \
         --bundle .gsd/m072-pre-rewrite.bundle --apply

5. **Post-rewrite acceptance -- the five name-free surfaces.** A rewrite is
done only when the same measurements the gate uses read zero:

   | surface | command | target |
   | --- | --- | --- |
   | tracked tree | `scripts/scan_personal_data.py --tree` | 0 hits, 0 assertion failures |
   | reachable blobs | `... --history` | 0 hits, 0 assertion failures |
   | commit messages | `... --messages` | 0 hits, 0 assertion failures |
   | every object | `... --all-objects` | 0 hits, and equal to `--history` (0 unreachable residue) |
   | confirmed-blob probe | `git rev-list --all --objects` filtered for `32145bd3cedd` | absent |

   Then the suite green (`.venv/bin/pytest`) and `scripts/m059_resync.py`
   exiting 0. `--all-objects` is report-only and always exits 0; acceptance
   reads its printed counts. The other three exit 1 on a hit.

6. **Confirm the remotes are clean.** `git remote -v` must print nothing;
`history_assertions()` inside the scanner already enforces zero configured
remotes on every gate run (R002). If a remote exists, do not push the
rewritten history: delete the remote, or re-create its line from the same
rewrite and force-push **only with explicit operator consent**. A remote
that still holds the pre-rewrite line is not clean even when the local tree
is.

Do not weaken the guard to make this go away; replace the rows, here by
removing them.

**Owed operator step (the single open action).** Run steps 1-6 against
`milestone/M074` in the operator checkout. Until that runs, the sweep-era
commits stay reachable from that ref and 84.2's accepted residue stands.
Everything an agent can own is landed in 59.1; the remainder is
human-gated by design.


\n

## 60. Given-name drift fragment: the "Wilehelm" typo group curates one register block's re-listing into one identity; the marriage-date and the 1878 row stay operator judgment (quick task 18, 2026-11-16)

**Shape.** One MARR register block states one couple three times in
consecutive rows with one-letter groom-name drift and contradictory dates:
the same `<Surname>, <Given>` and `<Surname>, <Given-with-typo>` groom, the
same bride, three stated dates across three register columns. The typo
spelling occurs 4 times across 3 documents of the reviewed corpus
(name-free count), so without curation every re-crawl/re-visit mints a
fresh fragment node beside the connected family node -- zero facts, one
marriage fact, no relationships.

**Fixed (the identity half).** `odessa_tool/data/name_variants.json`
gains the given-name group `["Wilhelm", "Wilehelm"]` (canonical first).
Both spellings now resolve to one identity key, so the drifted row joins
the canonical node instead of minting a fragment; display keeps the
first-created node's source spelling (the curated table is
identity-only -- there is no person-name canonicalizer, by the same rule
that keeps `canonical_place` locations-only). Pins:
`tests/test_normalization.py` (the pair in the variant battery, plus the
merge-only/no-search-expansion pin -- `normalize_name` stays
variant-free, so a typo group can never widen a query), a graph test
(`tests/test_graph.py`: the drifted row collapses onto one node and
`record_marriage`'s first-set rule leaves one marriage row with the
incumbent's date), and an extraction-path replay
(`tests/test_registers.py`: the register block yields one MarriageFact
per stated record, both grooms resolving to one identity key).

**Deliberately still open (reviewer judgment).**

- The block states the couple a third time with a later year (re-listing
  noise or a genuinely distinct event). The graph's own marriage loop
  emitted only the subject-matching rows; the third row's disposition is
  not decidable from the index alone.
- The two dated rows disagree on the wedding date (different stated days,
  different register pages for the same couple). First-set wins in the
  graph, so the exported marriage year is the first row's -- retiring the
  conflict requires the operator's judgment against the source record at
  the disputed register page.
- If the typo spelling were ever shown to be a genuinely different person
  (not a re-listing), the group is a one-line revert; INV-02 still prefers
  a conservative duplicate to a wrong merge.

## 61. M061/S01 concurrent-union father census baseline: 8 of 123 fathers would split, and half of the eight rest on an unrecorded second parent (2026-11-18)

Section 56 recorded the death-before-family counter and its first baseline.
This section records the counter M061/S02 Siedkamp act on, measured on the
operator export **before** the father-split pass exists, so the split has a
before/after number and the candidates have been inspected once while
nothing depends on them.

**Shape.** A father's recorded children fall into two unions whose stated
birth years interleave, or whose windows share more than one calendar year,
while the source gives no marriage row, no name drift and no other signal
that would tell one man's two wives apart from two same-named men.

### The command

The counter is counter 12 of `scripts/report_identity_defects.py`
(`concurrent_union_father_candidates`, M061/S01 T01); the union model, the
overlap threshold and the refusal vocabulary are documented in that module's
docstring and pinned by `tests/test_report_identity_defects.py` (M061/S01
T02). The census stays offline, read-only and name-free: it opens no socket,
reads no `.odessa_cache`, writes nothing to disk, and prints no person name,
no document text and no input filename.

```bash
python3 scripts/report_identity_defects.py --directory odessa_results
python3 scripts/report_identity_defects.py --directory odessa_results \
    --list-contamination-candidates     # ids only, stdout
```

In a fresh milestone worktree `odessa_results/` holds only the side files
the tests write, so the discovery step falls back to the full export in the
sibling checkout. The operator checkout and the repair milestone's worktree
hold byte-identical copies of the same export pair (the repair worktree was
staged with a copy of the operator's export); the resolver now collapses
identical pairs (matched by both filenames and both SHA-256 digests) to one
corpus instead of refusing them as an ambiguous set. `--directory odessa_results` therefore resolves
the export and exits 0, with one note on stderr (`ODESSA_CENSUS_EXPORT_NOTE=suppress`
silences it); zero or several *distinct* exports still exit 2. The collapse
is pinned by `test_byte_identical_sibling_exports_are_one_corpus_not_an_ambiguity`
in the test module, and the ambiguity refusal by its neighbour.

Two consecutive runs are byte-identical (md5
`e505c74e0f9b7b4365a3220851ed7af5`, 1,361 bytes, 27 lines). Exactly one
line is environment-dependent and it is not the union counter:
`third_parent_rejections` reads the newest `search_log_*.txt` beside the
export, so a directory carrying run logs prints a number there (141 here)
and a bare CSV pair prints `n/a`.

### What the counter counts

A *union* is the `(father, mother)` pair a child's recorded parent rows
spell; the father side is the parent whose `sex` cell is `M` or unknown, and
a pair of unknown-sex parents is labelled lowest-id-first as a grouping
label only. Each union's childbearing window is `min..max` of its stated
child birth years. Two unions are concurrent when **both** hold at least two
dated children and either their windows share more than one calendar year or
a birth in one falls strictly between the earliest and latest birth of the
other. A single shared year with no interleaving is the documented
remarriage guard (`adjacent_windows`), not evidence of two men.

The population is every father with two or more recorded union buckets, and
each such father lands in exactly one bucket -- would-split or one refusal
reason -- so `would_split + refusals == population` always holds and a zero
is explained rather than silent. Refusal precedence: data completeness
(`unparseable_date`, `missing_dates`, `one_dated_child`) -> union identity
(`same_mother`) -> edges (`direct_edge`) -> window geometry
(`adjacent_windows`, `separated_windows`).

### Measured baseline (2026-11-18)

The corpus is the same operator export sections 54 and 56 measured -- 5,115
people rows, 14,457 relationship rows, `malformed_*` zero -- so the numbers
below are directly comparable with those baselines.

| counter | measured | per-reason refusals |
|---|---:|---|
| `concurrent_union_father_candidates` | 8 of 123 fathers | `one_dated_child=112`, `separated_windows=2`, `missing_dates=1` |

`8 + 112 + 2 + 1 = 123` reconciles exactly. The opt-in listing prints the
eight candidate fathers as `union-father` rows carrying an id and a
stable-id prefix and nothing else (ids-only, per INV-05); it agrees with the
count (8 rows).

### What the eight are, name-free and id-free

The counter's printed number is 8, and that is the before/after number
S02 inherits. Inspection of the eight shows the number is not eight times
the shape above, because the union model treats "the child's second parent
is not recorded" as a bucket of its own:

- 78 of the 123 fathers' populations include that unrecorded bucket, and for
  47 of them the bucket *is* the second union -- only one second parent is
  actually recorded.
- 76 fathers have two or more recorded second parents of any sex; 52 have
  two or more recorded **female** second parents; 16 carry a bucket whose
  second parent is recorded male, a child with two fathers the graph would
  refuse but the CSV still spells.
- Of the eight would-splits, four have at least one trigger pair between two
  recorded unions (a genuine woman-versus-woman overlap), and five have a
  trigger pair involving the unrecorded bucket, of which four have no other
  trigger at all. The remaining candidate counted in both lists has one
  woman-versus-woman trigger and two unrecorded-bucket triggers.
- Two of the eight rest on a data shape rather than a second union. One
  father's two buckets hold twelve distinct child ids with identical stated
  years six and six -- the same six births recorded twice, once with the
  mother edge and once without: duplicate relationship rows, not two unions.
  Another father's overlap is manufactured by a single child whose stated
  birth year precedes the rest of the family by a century; drop that one
  child and the father is not a candidate at all (the pair no longer shares
  a year or interleaves).

So the honest reading of the baseline is: **8 of 123 as the counter prints
it, 4 of 123 whose overlap is between two recorded unions**, with the gap
catalogued above. Both numbers are recorded here because S02 has to choose
which one it is chasing, and a split pass that acts on all eight would mint
identities out of an absence (no recorded mother) and out of a duplicate
edge.

**The plan's own step 2 expected the single register-block shape to be the
only would-split candidate in this export; measurement disagrees (8).** The
expectation was stale context, not a regression: it described the one shape
the milestone narrative had in mind, and the counter is deliberately broader
than one shape so the before/after number can move for any of them.

### Why the other 115 refuse

`one_dated_child=112` is the dominant bucket by design consequence of the
corpus, not a defect count: the export dates children sparsely, and a union
with a single dated child cannot produce a window at all. `separated_windows=2`
is the wide-gap serial remarriage the predicate deliberately declines, and
`missing_dates=1` is a father with two unions and no dated child anywhere.
`same_mother`, `direct_edge`, `adjacent_windows` and `unparseable_date` are
zero on this export; each still has a fixture in the test module so the
bucket cannot silently become the only tested path.

### What S02 inherits

- The before number is `8 of 123 fathers` exactly as printed, plus the
  refusals above; the same command after the split pass is the "after".
- The narrower actionable set is the four candidates whose overlap is
  between two recorded unions. Decide in S02 whether the unrecorded bucket
  is a union at all -- the engine must never mint an identity from a missing
  mother cell -- and whether the census itself should stop counting it
  (which would move those four into a refusal bucket and make the printed
  number mean what it says).
- The duplicate-edge candidate (twelve children, six dated years, two
  buckets) is a duplicate-relationship-row question, not a split question;
  `duplicate_relationship_rows` already counts the general shape (1,104
  extra rows over 901 pairs on this export).
- The century-early child is an INV-03 chronology question, not a
  concurrency one; the census's `impossible_parent_child_gap` counter is
  zero here because that check needs both births stated, and this outlier's
  father states none.

### Dependency on M060, and where the split lands

The measured corpus is M060's closeout export (the same row counts as
sections 54 and 56). The split is only meaningful on top of M060's identity
work -- the same-name routing that stops a second document's facts landing
on a same-named stranger is what makes "one father, two unions" a shape
rather than a symptom of contamination. This slice measures; **M061/S02
implements the split pass**, and its before/after is this section.

### Reproduce

```bash
python3 -m pytest -q tests/test_report_identity_defects.py
python3 scripts/report_identity_defects.py --directory odessa_results
python3 scripts/report_identity_defects.py --directory odessa_results --list-contamination-candidates
grep -q "concurrent_union_father_candidates" docs/open_tasks.md
```

The first command is the module's own pin; the second and third are the
slice-plan verify and the ids-only listing. Add
`ODESSA_CENSUS_EXPORT_NOTE=suppress` to silence the worktree-discovery note
on stderr (stdout is unchanged either way).

### M061/S05 before/after: the fused shape and the `one_dated_child` refusal (2026-11-19)

The cache-only replay of the named corpus is clean: **7,018 cache hits, 0
misses, 0 live requests, runner exit 0**, and the search log carries 0
live-request lines. Export: **4,475 people rows / 13,175 relationship rows**
(pre-split baseline: 4,471 / 13,174). Evidence JSON:
`odessa_results/M061-replay-evidence.json`, SHA-256
`3cfb737781b357f639573aee09ffce2cd1e39cb3ce83d98b6d48ac7ccf4e4026`; the
validated export `Musterberg_Lydia.ged` hashes
`076ab9d6d2f09b6289a75710da5c87806096395f9a2e2682f7ec7a8bbe4c1fd7`, and
the full count block is in the gitignored
`odessa_results/M061-export-validation.json`.

**The measured shape is fused, not two fathers.** One father identity holds
both recorded wives (2 spouse edges, 13 children). The second union is
refused as `one_dated_child`: it holds **1 distinct dated child** (the 1884
child) against **4 recorded parent-child rows** -- the child is recorded by
two documents, so the union has one distinct dated child, not two. The
split predicate counts distinct children, never evidence rows (D185), so no
second father is minted for this family. The 1884 child is parented to the
father and his recorded wife by the married-name mother-cell reconciliation
(D186); it is not isolated.

**No 1881-born child exists for this family or this surname anywhere in the
export** (0 rows). The original demo's 1881 child is absent from the
corpus; its absence is reported here and no node was invented for it.

**No new duplicate shapes.** Same-named father rows: 1 (no same-year
duplicate groups). Shared child sets: 8, duplicate parent-child rows: 482 --
identical to the pre-split baseline (8 / 482), so the run adds none. The
five real-corpus split actions the run recorded elsewhere are visible in the
consistency ledger: `split-concurrent-union-father=5`, `reattach-family=5`,
`reassign-child=3`, `reassign-death=5`, `merge-identity=114`,
`withhold-edge=104`, `withhold-family=5`, `withhold-parent-borrow=78`.

**Export gate** (`scripts/validate_gedcom.py` plus
`scripts/m060_s06_replay_census.py`): INDI 4,475, FAM 1,254, SOUR 103,
unique `_SID` 4,475, validator errors **0**, duplicate `_SID` **0**,
dangling refs **0**, duplicate child families **0** (no `FAM` repeats a
`CHIL`; no two `FAM`s carry an identical child set). The 256 duplicate
`_STID` groups remain warnings (`_STID` is the content binding, `_SID` the
identity). The CSV-level duplicate counter above is a different measure --
identical child *identity* sets across parent pairs -- and its 8 groups are
the pre-existing baseline shape, unchanged by this run. Whole-export
impossible DEAT-before-BIRT is **6 of 4,475**, the
pre-existing residual M060/S06 recorded as 6 of 4,456 and reported without
gating; **0** of them are in the M061 family. Source-stated impossible dates
are preserved with a sanity note (INV-03), so the count is reported, not
gated.

**Before/after census.** Before (section above): `8 of 123 fathers` would
split. After the run on the replay export:
`concurrent_union_father_candidates: 3 of 104 fathers`, refusals
`one_dated_child=97`, `separated_windows=2`, `missing_dates=1`,
`same_mother=1` (3+97+2+1+1 = 104). Five split actions account for the drop;
the exports differ in size (replay 4,475 vs the baseline export), so the
direction and the recorded refusal counts are the claim, not a controlled
A/B.

### Reproduce the S05 before/after

```bash
python3 scripts/validate_gedcom.py --json odessa_results/M061_replay/Musterberg_Lydia.ged
python3 scripts/m060_s06_replay_census.py --export-dir odessa_results/M061_replay --json
python3 scripts/m061_replay_census.py --export-dir odessa_results/M061_replay \
    --father '<given>|<surname>' --expect-fused \
    --child later='<given>|<surname>|1884' \
    --probe-child earlier='<given>|<surname>|1881' --json
python3 scripts/report_identity_defects.py --export-dir odessa_results/M061_replay
```

The name specs are runtime arguments and are deliberately not tracked
(INV-05); the census prints ids, years and counts only. The GEDCOM gate
reports the whole-export impossible-death-before-birth count without gating
it, because that residual is pre-existing and outside this milestone's
families (same convention as M060/S06).

### M061/S05 closeout: suites green, the fused shape and its refusal stated (2026-11-19)

**Targeted suites.** The seven M061 batteries
(`test_concurrent_union_father_split`, `test_mother_cell_married_name`,
`test_crawl_karl_family_split`, `test_report_identity_defects`,
`test_family_consistency_event_linking`, `test_crawl_peter_Siedkamp_family`,
`test_cli`) run **177 passed, 1 skipped**; `test_invariants.py -k inv_02`
runs **4 passed**. The one skip is the operator-export guard in
`test_report_identity_defects.py` (`odessa_results/` holds no top-level
`*_people.csv` pair in this worktree -- the export lives in
`M061_replay/` and the sibling checkout), not a failure.

**Repo-wide suite.** `pytest -q` runs **3,125 passed, 7 skipped, 1
xfailed, 0 failed** (84s). No remaining red. The seven skips are all
operator-state guards: the INV-05 watchlist scans (no uncommitted
`personal_data_watchlist.txt` on a fresh worktree/clone; the always-on
fixture-shape half of INV-05 still runs), the networked live test
(`ODESSA_LIVE_TESTS` unset), the real-export census guard above, and the
reviewed-corpus verdict gate (needs the operator export + warm cache).

**Evidence digests.** Replay evidence
`odessa_results/M061-replay-evidence.json` SHA-256
`3cfb737781b357f639573aee09ffce2cd1e39cb3ce83d98b6d48ac7ccf4e4026`;
validated export `Musterberg_Lydia.ged` SHA-256
`076ab9d6d2f09b6289a75710da5c87806096395f9a2e2682f7ec7a8bbe4c1fd7`.
The name-free replay block (all 18 checks true) is
`odessa_results/M061-export-validation.json`. Clean replay counts: 7,018
cache hits, 0 misses, 0 live requests, runner exit 0; export 4,475 people
rows / 13,175 relationship rows (pre-split 4,471 / 13,174).

**The refusal is correct, not a missing split.** The named family's second
union holds **1 distinct dated child** (the 1884 child) against **4
recorded parent-child rows** -- the same child recorded by two documents.
D185 fixes the predicate to count *distinct dated children* deduped by
child identity, never relationship rows, with
`MIN_DATED_CHILDREN_PER_CONCURRENT_UNION = 2`. Counting rows would have
given that union two dated children and licensed the stale two-father
split; counting distinct children yields the measured `one_dated_child`
refusal. The split remains proven **acting** elsewhere: the replay records
**5 real-corpus split actions** (`split-concurrent-union-father=5`:
P229->P4585, P235->P4586, P1481->P4587, P1963->P4588, P3778->P4589), each
with the `distinct-from-*` review note, plus 5 `reattach-family` and 3
`reassign-child` actions.

**The 1884 parenting.** The 1884 child (P1242) has exactly two parents --
the father P7 and his recorded wife P1238 -- placed by the married-name
mother-cell reconciliation (D186), so it is not isolated and was not
parented by a split. The father identity is fused: one row, two spouse
edges (P1238, P8), 13 children. **No 1881-born child exists** for this
surname anywhere in the export (0 rows); the original demo's 1881 child is
reported absent, never invented. No second same-named father was minted
for this family, and the duplicate-shape counters are unchanged from the
pre-split baseline (shared child sets 8, duplicate parent-child rows 482).

**Key files.** Engine: `odessa_tool/graph.py` (sub-pass 7
`_split_concurrent_union_fathers`, `_mint_concurrent_union_father_identity`,
`_move_spouse_edges`, `_holds_concurrent_union_evidence`),
`odessa_tool/config.py` (`split_concurrent_union_fathers`),
`odessa_tool/cli.py` (`--no-concurrent-union-father-split`),
`odessa_tool/crawl.py` (flag forwarding),
`odessa_tool/extraction.py`/`registers.py` (married-name mother cell).
Measurement/evidence: `scripts/report_identity_defects.py`,
`scripts/validate_gedcom.py`, `scripts/m060_s06_replay_census.py`,
`scripts/m061_replay_census.py`, `scripts/reexport_cache_only.py`.
Tests: the seven batteries above. Docs: this section, `README.md`.

**Decisions.** D185 (the predicate counts distinct dated children per
union) and D186 (married-name mother-cell reconciliation parents the 1884
child to the recorded wife without splitting the father).

**Known limitations.**
1. *The original demo is stale.* It expects two Karl identities and an
   1881 child parented to the second father. The measured corpus is one
   fused father; the second union is correctly refused
   (`one_dated_child`). Do not chase the two-Karl shape.
2. *P4880 is absent.* The 1881 child the S03/S04 plans named as "P4880"
   has no row in the current export (0 same-surname 1881 rows). S03's
   fixture-level proof stands; the real-export proof for that id cannot
   exist because the corpus no longer holds the row.
3. *Spouse-less minted fathers.* When a split union is co-parent-only (no
   recorded spouse edge), `_move_spouse_edges` moves nothing: the minted
   father carries its children but no spouse edge, and
   `_mint_concurrent_union_father_identity` copies no vital facts (no
   birth/death date is known to describe the second man). Such a node is
   reviewable but structurally thin; a human should pair it with the
   recorded co-parent.
4. *Whole-export DEAT-before-BIRT residual* is 6 of 4,475 (0 in the M061
   family); source-stated impossible dates are preserved with a sanity
   note (INV-03), reported not gated.

**Follow-ups.**
1. A human reviewer should confirm each of the five real-corpus split
   actions (all carry the `distinct-from-*` verify note).
2. The T01 evidence artifact still carries the stale demo assertions
   (`two_father_identities: false`, `no_father_identity_holds_two_spouses:
   false`) because it was built to the original demo. A future evidence
   builder should replace them with fused-shape checks so a false-looking
   claim is not misread as a failure.
3. `scripts/m060_s06_replay_census.py::_gedcom_report` reads issue key
   `kind` while `validate_gedcom` emits `code`, so its duplicate-`_SID`/
   dangling counters would read 0 even when errors exist (latent; this
   export's error list is empty). Fix under its own pin.
4. The INV-05 watchlist scans skip on any clone without the operator
   watchlist; they must be run on the operator machine before any
   personal-data-sensitive commit.

## 62. M057 cross-document family-row identity merge closed on a cache-only replay: 3 of 795 pairs would merge before, 0 of 778 after, and the 768 same-document co-listings are the stated residual (2026-11-19)

M057 merges two differently-named person nodes only when their records are
one family-sheet row transcribed twice. This section records the reading
instrument's first measurement -- counter 13,
`cross_document_row_candidates` -- taken **before** the graph pass existed,
and then the after measurement S05 took on a cache-only replay, so the
merge has a before/after number and its precision on the real corpus is
measured rather than argued (D-08 measurement-first, the M042 pattern).
S01-S04 own the baseline text below; S05 owns the replay and the closeout
status.

**Shape.** Two person nodes carry the same surname, the same recorded
parent set and one stated birth date, but different canonical
`person_identity_key`s: the row was transcribed into two source documents
and the given name drifted between them. The counter counts the pairs as
a denominator and classifies each one as would-merge or refused-with-reason,
so the predicate and its real-corpus precision are both pinned.

### The command

The census stays offline, read-only and name-free: it opens no socket,
reads no `.odessa_cache`, writes nothing to disk, and prints no person
name, no document text and no input filename. Counter 13's model, refusal
precedence and listing are documented in the script's module docstring and
pinned by `tests/test_report_identity_defects.py` (M057/S01 T02).

```bash
python3 scripts/report_identity_defects.py --directory odessa_results
python3 scripts/report_identity_defects.py --directory odessa_results \
    --list-cross-document-candidates   # the ONLY name-bearing surface
python3 -m pytest -q tests/test_report_identity_defects.py
```

In a fresh milestone worktree `odessa_results/` holds only the side files
the tests write, so the discovery step falls back to the full export in the
sibling checkout (one note on stderr;
`ODESSA_CENSUS_EXPORT_NOTE=suppress` silences it, stdout unchanged). Two
consecutive runs over the same export are byte-identical (md5
`f193871394add71c7d6bb020dce756fc`, 1,539 bytes, 29 lines).

### The corpus measured

The 2026-11-19 operator export: **4,691 people rows / 13,574 relationship
rows**, `malformed_*` zero, with the same day's search log beside it (so
`third_parent_rejections` prints a number, 150, instead of `n/a`). This is
a **different export** from the one sections 54/56/61 measured (5,115 /
14,457), so the numbers below are this export's baseline, not a delta on
that one.

### What the counter counts

The denominator is every pair of persons stating the same surname, the
same non-empty parent set and the same birth **year** whose canonical
identity keys differ (an identical key is counter 7's split-fragment shape;
a blank or placeholder name is not an identity). Year, not raw date text,
is the grouping key: it is the finest granularity two transcriptions can be
compared on, and it leaves a month/day disagreement visible as
`date_mismatch` instead of dropping the pair out of the population.

Each pair is classified would-merge only when every condition holds,
otherwise the FIRST failing reason is recorded, in this order:
`same_document` (a shared parent's rows cite one document for both ids --
a duplicate row or twins in one transcription), `parent_set` (defensive
only), `year_only` (a side's date does not parse to year+month+day),
`date_mismatch` (two full dates name different days), `place_mismatch`
(both sides state a place and `normalize_place` does not make them one
village), `co_children` (fewer than two distinct children of the shared
parent set besides the pair), `direct_edge` (some row already joins the
pair).

### Measured baseline (2026-11-19)

| counter | measured | per-reason refusals |
|---|---:|---|
| `cross_document_row_candidates` | 3 of 795 pairs | `same_document=768`, `year_only=19`, `date_mismatch=4`, `place_mismatch=1`, `co_children=0`, `direct_edge=0` |

`3 + 768 + 19 + 4 + 1 = 795` reconciles exactly.

The printed denominator is mostly **not** cross-document at all: 768 of the
795 pairs are co-listed in one document by a shared parent's rows (the
`same_document` guard -- blank birth years group many same-surname siblings
of one family sheet together). Subtracting those, **27 pairs are genuinely
cross-document, and 3 of those 27 pass every remaining check.** Both
readings are recorded: 3 of 795 as printed, and 3 of 27 conditional on the
pair not being one document's duplicate row or twins. S02 inherits both.

### What the three are, name-free

- **Two pairs** have two-token given names that agree on the first token
  and differ on the second (one same-length variant, one differing by two
  letters), an identical stated full birth date, and six and five shared
  co-children respectively.
- **One pair** has single-token given names with no shared token, an
  identical stated full birth date, and four shared co-children.

All three cite disjoint documents on the shared parent's parent-child rows
(that is exactly what the `same_document` refusal establishes for the other
768) and all clear the two-co-child floor.

**The plan's own step 2 expected two would-merge pairs, one of them a
prefix truncation; measurement finds three and none is a prefix
truncation.** The expectation was stale context, not a regression -- the
same class of note as section 61: the predicate is deliberately broader
than the single shape the milestone narrative had in mind, so the
before/after number can move for any of them. Do not narrow the counter to
match the old expectation; record what it measures.

### Why the other 792 refuse

`same_document=768` dominates and is a data-shape property (one family
sheet lists many same-surname children with no birth year, so they group
and are then refused by their shared document), not a defect count.
`year_only=19` is a genuinely cross-document pair where at least one side
states only a year, so no full-date agreement can be established;
`date_mismatch=4` is two full dates naming different days;
`place_mismatch=1` is both sides stating different places.
`co_children` and `direct_edge` are zero on this export; each still has a
fixture in the test module so neither bucket can become the only tested
path.

### Verification state and INV-05 (S05 closeout, 2026-11-19)

T03's plan text expected the repo-wide suite to be red on pre-existing
INV-05 watchlist hits (21 across 4 tracked files). **That baseline was
closed by M058/S02** -- the hits were replaced and `--tree` went green
against the operator watchlist -- so the expectation is stale and this
milestone does **not** close on a red tree.

Measured in this worktree on 2026-11-19:

| check | result |
|---|---|
| repo-wide `python3 -m pytest -q` | **3,176 passed, 8 skipped, 1 xfailed, 0 failed** (78.44s) |
| `tests/test_identity_cross_document_row.py` | 19 passed |
| `tests/test_crawl_cross_document_row.py` | 5 passed |
| `tests/test_report_identity_defects.py` | 96 passed, 1 skipped (operator-export guard) |
| `tests/test_normalization.py` | 45 passed |
| `tests/test_family_consistency_event_linking.py` | 9 passed |
| `tests/test_cli.py` | 58 passed |
| `tests/test_invariants.py -k inv_02` | 5 passed |
| `tests/test_invariants.py -k "inv_05 or personal"` | 4 passed, 1 skipped |

INV-05's watchlist half **cannot run in this worktree**: there is no
`personal_data_watchlist.txt` (the documented fresh-clone state), so
both `scripts/scan_personal_data.py --tree` and `--audit` print their loud
`SKIPPED` line and exit 0. That is a **skip, not a pass** -- it is not
evidence that any touched file is clean, and a later reader must not read it
as one. What does run is INV-05's always-on fixture-shape half
(`audit_names()` through `tests/test_invariants.py`): **0 findings** over
`tests/*.py` and `tests/fixtures/**`, so the synthetic fixtures added by
S01-S04 are pool-clean. The milestone's own text stays name-free by
construction: the census's only name-bearing surface is its opt-in
`--list-cross-document-candidates`, inspected once on stdout and never
copied to disk or into this section. The plan's step-3 expectation that
`--tree` would report the four pre-existing hit files is stale for the same
M058/S02 reason -- those hits no longer exist, and the scan cannot be re-run
here without the operator watchlist.

This section is name-free and id-free (INV-05). The opt-in listing was
inspected once, on stdout, and nothing from it was copied here or written
to disk; the listing remains the census's only name-bearing surface.

### What S02 inherits

- The before number is **`3 of 795 pairs`** exactly as printed (with the
  narrower **3 of 27** cross-document reading), plus the refusals above;
  the same command after the merge pass is the "after".
- The predicate, its refusal precedence and the seven reasons are pinned
  arithmetically (would-merge plus every refusal equals the denominator)
  and against row-order reversal by `tests/test_report_identity_defects.py`.
- `same_document` must stay a refusal: one sheet's duplicate rows and twins
  are not a rename, and merging them would collapse two real people.

### The predicate as implemented (S02–S04)

The census measures it; S02 implemented it as sub-pass 7 of
`PersonGraph.reconcile_family_consistency`
(`PersonGraph._merge_cross_document_same_rows`, each pair tested by
`PersonGraph._cross_document_same_row_allowed`). Two nodes merge only when
**every** clause holds:

- both names are matchable, the canonical surnames are equal and the
  canonical **given keys differ** -- the pair the name machinery could
  never fold, so this pass never overrules a name decision (an identical
  key is the duplicate merge's job);
- both birth dates parse to **year, month and day** and all three
  components are equal;
- stated birth places are compatible under `normalize_place`, the death
  data is compatible and stated sexes agree;
- the recorded parent sets are non-empty and identical;
- at least two **other** children of that shared parent set exist in the
  parent-child view (a family row, not an incidental pair);
- no relationship of any type already joins the pair (a direct edge is
  positive evidence of two people);
- the **twin guard**: for every shared parent, the parent-child edges to
  the two identities cite document URLs that are present, non-blank and
  **disjoint** -- a blank URL counts as a match and refuses, because an
  unnamed document cannot be shown to be a different one.

The merge moves edges and provenance through the same `_merge_identity`
writer the duplicate merge uses (one identity-index key, both version
counters bumped), keeps the richer node by the duplicate merge's keeper
score, and appends a name-only reviewer note naming both spellings to the
survivor. The invariant statement carries the same clause (INV-02 in
`odessa_tool/invariants.py`, entry point named there); the decision record
is D187.

The census and the pass agree on this export, including the blank-URL
convention that differs between them: the census treats a blank cell as no
shared evidence (so it could still count a would-merge), while the pass
refuses a blank URL on a shared-parent edge. Measured here, all three
would-merge pairs carry named, disjoint document URLs on every
shared-parent edge, so the disagreement does not move a number on this
corpus.

### The refused classes

The predicate accepts **no name evidence** -- names are neither compared
nor scored, only required to differ -- so a pair whose names agree on a
prefix, or differ by a longer second given name, is neither helped nor
hurt by that resemblance; it merges only if the structure above holds.
What is refused, with this export's census counts:

- **Same-document co-listing** (768 of 795): one document lists both
  identities as children of the same parent set -- a duplicate row or
  twins, the positive statement of two people, never a rename.
- **Year-only or partial dates** (19): without a full year+month+day on
  both sides no date can positively agree, and same-year siblings are an
  ordinary family.
- **A longer second given name** or any other name resemblance: never
  evidence in either direction. A name-similarity rule is exactly what
  INV-02 forbids and would fold real siblings.
- **Differing full dates** (4) and **differing stated places** (1): the
  two rows do not describe the same event.
- **Fewer than two co-children, a differing parent set, or an existing
  direct edge** (0 each here; each keeps its own fixture, so no bucket can
  become an untested path).

A refusal is not a rejection of either person: `_cross_document_same_row_allowed`
returning False mutates nothing, so both identities keep their nodes and
notes -- the same shape INV-03 gives a rejected edge.

### The residual within-document class, and what would fix it

The 768 same-document co-listings are the residual, and this merge can
never fold them: the only evidence that they are one row is the document
itself asserting both identities, which is indistinguishable from twins or
an ordinary set of same-dated siblings. Collapsing them would be a guess
with two real people at stake, so they stay separate nodes for a human to
merge by hand.

What would fix that class is a **duplicate-row signal inside one
document** -- the same row transcribed twice with an identical name
spelling, the same parents, and the same full date and place -- resolved
as a within-document de-duplication rule keyed on the row's own identity.
It must not widen the predicate above: the twin guard is the clause that
keeps this pass honest, and a duplicate-row signal is a different question
from a cross-document rename.

### Rollback

`--no-cross-document-row-merge`
(`CrawlConfig.merge_cross_document_rows=False`) skips sub-pass 7 and leaves
both transcriptions as separate nodes exactly as the crawl resolved them.
It is the field triage switch for this pass; the default is on.

### Decision record and the after measurement

D187 records the predicate as implemented, its evidence (disjoint
documents, identical full date, shared parent pair, co-children), why the
same-document test excludes twins, the measured S01 yield above, the
rejected alternatives (a global variant-table spelling claim, token-wise
variant resolution with its stable-id re-mint, and a name-similarity
score), and that it is revisable if a census ever shows a wrong merge.
The **after** number is S05's cache-only replay of the reviewed corpus: the
same census command over the replay directory reports **0 of 778 pairs**, a
reduction of exactly the three merged pairs (measured below).

### The after measurement: a cache-only A/B on one engine (S05)

S05 replayed the reviewed corpus through `scripts/reexport_cache_only.py`
with `--on-miss abort` (a raising sentinel session, so a live request is
structurally impossible) at the export's own logged scope: tree search depth
1, 5 generations, request budget 5,000, all 16 categories. The operator
export's graph predates the milestone's engine state (4,691 people vs 4,475
from a current-engine replay at the identical flags), so the **controlled**
A/B runs both arms through the current engine over the same warm cache:
merge OFF (`--no-cross-document-row-merge`, the S03 rollback flag) and merge
ON. Comparing the after replay against the older operator export would have
mixed the merge with engine drift.

Provenance, identical for both arms: **7,018 cache hits, 0 misses, 0
live-request search-log lines**, 393 review documents stored, sentinel
transport. The merge-ON export is byte-identical across two runs (people md5
`5ad2617ce63d91a0a4162ba2ee4310d5`, relationships md5
`3a96bd11414b3b35c9510b429ef4f7da`).

| census line | before (merge OFF) | after (merge ON) |
|---|---:|---:|
| `cross_document_row_candidates` | 3 of 781 pairs | **0 of 778 pairs** |
| `same_document` | 754 | 754 |
| `year_only` | 18 | 18 |
| `date_mismatch` | 5 | 5 |
| `place_mismatch` | 1 | 1 |
| `co_children` | 0 | 0 |
| `direct_edge` | 0 | 0 |
| people rows | 4,475 | 4,472 |
| relationship rows | 13,175 | 13,175 |

`781 - 778 = 3` exactly, and the three removed pairs are the three the
census called would-merge; every refusal count is unchanged, so the pass
consumed only its own candidates. The operator export's own baseline stays
**3 of 795** (4,691 people / 13,574 relationship rows / 554 review
documents) because that graph predates the milestone; the 14-pair difference
between 795 and 781 is engine/corpus drift, not the merge. Both readings are
recorded so the milestone headline (3 -> 0 on the reviewed corpus) and the
reproducible A/B (3 of 781 -> 0 of 778) cannot be mistaken for each other.

The residual is unchanged and is the **within-document class** described
above: 768 of 795 on the operator export, 754 of 781 on the reproducible A/B
baseline. Those pairs are one document's co-listings (duplicate row or
twins), which this predicate deliberately refuses; the pass cannot fold them
and neither should it.

Export inspection (read-only; counts and name-shape classes only):

- each of the three predicted pairs is a single node, and the survivor's
  `given_name` plus `other_given_names` covers both spellings;
- a name-only "transcription of the same family row" note sits on exactly
  those three survivors;
- their parent-child, sibling and spouse edges are intact (pre-merge edge
  unions 1, 7 and 9 per pair; none missing);
- one representative of each refused class (`same_document`, `year_only`,
  `date_mismatch`, `place_mismatch`) is still two nodes with unchanged given
  names and no merge note;
- no merge occurred that the census did not predict.

The plan's step-2 expectation ("2 of 30 -> 0 of 28", one specifically named
pair) is stale in both count and denominator -- S01 already reconciled the
2-of-30 part against measurement. Do not narrow the counter or the pass to
match it.

### Reproduce

```bash
# The after measurement (cache-only A/B; both arms, same warm cache)
python3 scripts/reexport_cache_only.py --given <given> --surname <surname> \
    --contact noreply@example.com --max-tree-search-depth 1 \
    --max-generations 5 --max-requests 5000 --on-miss abort \
    --output-dir odessa_results_replay_baseline --no-cross-document-row-merge
python3 scripts/reexport_cache_only.py --given <given> --surname <surname> \
    --contact noreply@example.com --max-tree-search-depth 1 \
    --max-generations 5 --max-requests 5000 --on-miss abort \
    --output-dir odessa_results_replay
python3 scripts/report_identity_defects.py --directory odessa_results_replay_baseline
python3 scripts/report_identity_defects.py --directory odessa_results_replay

# The before number and the predicate's own tests
python3 scripts/report_identity_defects.py --directory odessa_results
python3 scripts/report_identity_defects.py --directory odessa_results --list-cross-document-candidates
grep -q "cross_document_row_candidates" docs/open_tasks.md
python3 -m pytest -q tests/test_report_identity_defects.py
```

Both replay directories are gitignored operator output; the numbers above are
what a re-run of these commands reproduces (the cache is shared and warm, so
the replay costs no requests).

## 55. M054 non-Bessarabian person-fact parsers: EWZ, GEDLIST, CEM coverage closeout (M054/S04, 2026-11-19)

Sections 50-52 measured the non-Bessarabian gap for M053 and left every
non-St. Petersburg category 100% uncovered. M054 landed three parsers for the
highest-yield, lowest-risk formats -- the EWZ resettlement index (War
Records), the GEDLIST sigil list (Gedlist Files) and the CEM cemetery listing
(Cemetery Records) -- on M053's `register_parser` seam. This is the S04
closeout: what landed, what the audit can now name, the dated M053 baseline
each delta is measured against, the named limitations, and the one operator
step still owed. Name-free like every measurement record (INV-05): counts,
category / format / refusal class names and public document paths only --
never a person name, row text, export filename or local path.

(Section number: the plan named this closeout section 53 because it was
written to follow section 52, the M053 closeout. By the time it landed,
sections 53 and 54 already held two later quick-task records, so it takes the
next free number rather than renumbering history; README points here.)

### What landed (S01-S03)

Three fail-closed parsers in `odessa_tool/non_bessarabian.py`, registered
through M053's `register_parser` / `_PARSERS` dispatch, so the extraction
seam, the crawl, the CLI and every exporter are unchanged:

- **EWZ** (`_parse_ewz_records`, format `EWZ`, refusal
  `ewz-columns-unreliable`): one record per resettlement-index row -- the
  verbatim `Surname, Given` name, a day+month+year birth date and birth
  place, and a `gest. <date> [place]` death read from the remarks cell.
  Consecutive rows sharing a film+frame number are one household per the
  source's own arrangement, but the document states no such relationship, so
  no edge is inferred from it.
- **GEDLIST** (`_parse_gedlist_records`, format `GEDLIST`, refusal
  `gedlist-sigils-unreliable`): one record per sigil-delimited row -- `*`
  date and place for birth, `+` date and place for death, either or both
  absent (down to a name-only row).
- **CEM** (`_parse_cem_records`, format `CEM`, refusal
  `cem-columns-unreliable`): one burial record per cemetery-listing row --
  the verbatim name, the death/burial date and the cemetery; the plot bands
  are left unread.

All three emit **subject-relative person facts only** (INV-01): only the
current subject's own row is projected, and no parent / mother / spouse /
child field is ever set, so no parent-child or marriage fact -- and hence no
relationship edge -- can be inferred from these documents. Every emitted
field carries row-level provenance (`raw_line` plus matched-row evidence). A
**truncated name is emitted verbatim as its own identity** (INV-02), never
fuzzy-matched: a conservative duplicate for a human to merge beats a wrong
merge. Refusals are named, document-deterministic and cacheable -- the
`_UNCACHEABLE_REFUSALS` set gained nothing -- and the contract is
all-or-nothing: one unreadable row refuses the whole document instead of
emitting misaligned people. The M053 detection refusals (`empty-document`,
`ambiguous-header`, `conflicting-headers`, `missing-roles`) and the `OTHERH` /
`PROSE` buckets are unchanged.

### What S04 added

`scripts/non_bessarabian_coverage.py` keeps its own local sniffing layer,
deliberately: adopting the S02 registry wholesale would move the benchmark
rather than measure it, and the M053 baseline would stop being comparable.
That layer had no CEM name, so cemetery documents fell through to `OTHERH`
(or `PROSE`) and the per-format table could never show a Cemetery Records
delta. S04 adds `FORMAT_CEM` beside `FORMAT_EWZ`, inserts it into
`FORMAT_ORDER` between `EWZ` and `OTHERH` (the table's row order stays a
deterministic contract), mirrors the production signature locally -- two or
more distinct cemetery/plot tokens in the columnar header plus a name label
-- and treats CEM as a columnar format in `_header_index` and
`document_row_count`. `document_refusal` is untouched: CEM, like EWZ /
GEDLIST / `OTHERH`, reports `None` there.

The per-format table now names **EWZ, GEDLIST and CEM**. The per-document
DEBUG health line (`format=<FMT> rows=<n> cache=... parser_version=...
refusal=<reason>`, URL and counts only, no names) and the named refusal
vocabulary from S01/S02/S03 are unchanged. No new runtime observability was
added.

`tests/test_non_bessarabian_coverage.py` gains a "Format sniffing" section
that pins the three branches against the committed fixtures
(`tests/test_non_bessarabian_ewz.py`, `tests/test_non_bessarabian_gedlist.py`,
`tests/test_non_bessarabian_cem.py`): detection for each format, row counts
6 / 6 / 7, CEM's slot in `FORMAT_ORDER`, and the branch boundaries
(name-label, single-token, empty text). The EWZ and GEDLIST sniffer branches
had no direct test before.

### The baseline each delta is measured against (M053 planning census)

Copied from section 52's reviewed-corpus table, which copies section 50's
2026-11-13 planning measurement. **Not re-measured**: the corpus is absent
from this worktree (see the next subsection).

| category | records | covered | uncovered |
| --- | --- | --- | --- |
| St. Petersburg Archives | 323 | 34 | 289 |
| War Records | 139 | 0 | 139 |
| Gedlist Files | 26 | 0 | 26 |
| Ship and Immigration Records | 26 | 0 | 26 |
| other non-Bessarabian categories | 37 | 0 | 37 |
| **total** | **551** | **34** | **517** |

The Cemetery Records, Census Lists and Family Histories categories sit in
that arithmetic residual row (37 records), so the record count the CEM parser
can reach is small. Section 7's per-category search table measured 7 hits /
5 documents for each of those three categories on the planning crawl, which
is the same shape: low volume, and therefore a correspondingly small CEM
delta -- the value there is per-document depth, not coverage percentage. No
per-format baseline is copied here: the per-format table prints on every run
and the M054 deltas are the before/after comparison to make, not a constant
to freeze.

### The deltas are owed, not measured here

The War Records / Gedlist Files / Cemetery Records covered-uncovered deltas
against the baseline above are **owed operator measurements**. This worktree
holds no review export, no documents store and no warm response cache (only
synthetic kinship artifacts), so the command prints
`review export not found; no corpus, nothing measured` and exits 0. No
coverage number in this section was measured here, and none was invented:
every figure above is the M053 planning census with its provenance stated.

**Owed operator step** -- from a checkout that holds the export and its warm
cache:

```bash
python3 scripts/non_bessarabian_coverage.py --json > odessa_results/nb_coverage.json
python3 scripts/non_bessarabian_coverage.py --compare odessa_results/nb_coverage.json
```

The first saves a `--json` baseline (untracked operator state -- never add it
to git); the second prints the report plus the per-category delta against
that baseline. Add a dated line here with the War Records / Gedlist Files /
Cemetery Records delta. If a covered count is *lower* than the M053 baseline,
that is a regression to revert and record, not a constant to re-copy.

**Done on 2026-11-19** on the warm host; the numbers are in the next
subsection. They are not a gain.

### Measured on the warm host, 2026-11-19: covered records do not move

The owed operator step above was run on the machine that holds the reviewed
corpus. Provenance: a clean cache-only replay of the export's own shape
(tree-search depth 1, 5 generations up, budget 5000) on `main` at `8ab3ddc`
-- 6,337 cache hits, 0 misses, 0 live-request lines in the run's own log --
then the audit twice, both printing the identical report (deterministic for
this corpus). Corpus: 554 indexed documents (401 non-Bessarabian stored, 153
Bessarabian excluded), 5,104 people, 83 strict blood relatives, 7,283
records.

| category | records | covered | uncovered |
| --- | --- | --- | --- |
| War Records | 3106 | 1 | 3105 |
| Gedlist Files | 509 | 0 | 509 |
| Cemetery Records | 185 | 0 | 185 |
| St. Petersburg Archives | 2198 | 7 | 2191 |
| every other non-Bessarabian category | 1285 | 0 | 1285 |
| **total** | **7283** | **8** | **7275** |

These are **not** the 2026-11-13 planning-census corpus: the export grew from
551 to 7,283 records while the covered count fell from 34 to 8. The census
was one export and one cache, and the numbers move when the corpus does
(section 50 says so), so the drop is not evidence about M054 -- the
like-for-like comparison is the A/B below, not this table against the
census.

**A/B on one cache and one engine.** Replaying the identical command with
the three M054 parsers *unregistered* yields 5,440 records over 262 stored
non-Bessarabian documents, **covered 8** -- the same 7 REG-FM + 1 EWZ split.
Registered: 7,283 records, covered 8. The benchmark's covered count does not
move. (The two runs are not document-for-document controlled: the parsers'
facts change identity splits and hence the search set -- 4,761 people / 393
documents with them off against 5,104 / 554 with them on -- so the record
totals differ by design.)

**The parsers do emit.** The M054-on export carries 420 distinct (person,
EWZ document) fact pairs and 24 GEDLIST pairs (the M054-off replay carries
290 and 19 -- the prose path also cites these documents). The run log
records 650 EWZ document reads with 12 `ewz-columns-unreliable` refusals and
58 GEDLIST reads with 17 `gedlist-sigils-unreliable` refusals, so both
parsers run and refuse by name on the real corpus.

**Why the metric cannot see them.** Coverage counts (strict blood relative,
document) pairs. Run the parser over *every* such pair: of the 2,722 EWZ
pairs it would attribute 89; of the 326 GEDLIST pairs, 6. Exactly one EWZ
pair is covered, and a pair is already covered with the parsers off, so no
newly covered pair is attributable to M054. The reason is structural, not a
parser defect: the crawl reads a document for the subject whose search
returned it (plus later free re-reads), while the coverage record pairs every
blood relative whose name appears anywhere in the document. The
subject-relative projection (INV-01) therefore reaches only the pairs whose
person was actually the reader -- 89 + 6 is the ceiling on this corpus.

**CEM has nothing to measure here.** All 12 Cemetery Records documents sniff
as PROSE (11) or UNKNOWN (1) under *both* the audit's local sniffer and the
production registry: this corpus holds no cemetery listing, so the CEM
parser sees zero documents.

**What the measured delta is.** War Records 0 -> 1 covered (not attributable
to the parser), Gedlist Files 0 -> 0, Cemetery Records 0 -> 0. The first of
the two owned follow-ups -- measure yield as facts attributed per format -- is
now the census below. The second -- a replay at a shape that searches the
blood relatives the parsers can resolve, recorded as a separate benchmark
because it changes the search shape -- is recorded further down as F2, and it
refutes its own premise.

### The yield census (2026-11-19): 14,135 attributable pairs, 1 of 95 covered

`scripts/non_bessarabian_yield_census.py` is the first follow-up as an
instrument: name-free, read-only, deterministic, 12 s on the warm corpus,
pinned by `tests/test_non_bessarabian_yield_census.py` (11 tests). It runs the
production parse and projection over every in-scope stored document against
every person the graph knows and pairs a person with a document only when a
parsed record's identity matches theirs (INV-01: the subject's own row emits).
It calls `project_parsed_document` -- the projection split out of
`non_bessarabian_candidates`, so the census cannot drift from the crawl's own
seam -- and parses without the parsed-document cache, so it writes nothing.

| format | documents (parsed / refused) | rows | attributable pairs | persons | person facts | blood pairs |
| --- | --- | --- | --- | --- | --- | --- |
| EWZ | 130 (123 / 7) | 382092 | 13040 | 2957 | 33407 | 89 |
| GEDLIST | 16 (12 / 4) | 116182 | 1095 | 740 | 2252 | 6 |
| CEM | 0 | 0 | 0 | 0 | 0 | 0 |
| **total** | **146 (135 / 11)** | **498274** | **14135** | -- | **35659** | **95** |

(Persons are per format and are not summed: one person may be attributable in
both.)

**The export contrast narrows the ambiguity.** Every one of the 420 EWZ and
24 GEDLIST (person, document) pairs the export cites is attributable
(`export_only = 0` for both): the export cites no pair the parsers could not
have produced for that person. The export carries no seam marker, so this
cannot prove which seam wrote a given fact -- but it removes "the prose path
cited a document with no matching row" as the explanation for those pairs.
The other side is the attribution gap: **12,620 of the 13,040 EWZ pairs
(97 %) and 1,071 of the 1,095 GEDLIST pairs** are pairs the parser could
attribute that the export never cites. "Never cites" is not "never read": F2
below measured that the crawl does parse many of them for the right person,
and the citation is what is missing.

Three readings:

- **The parsers are not the bottleneck.** 123 EWZ documents yield ~106
  attributable pairs and ~272 person facts each; 12 GEDLIST documents ~91 and
  ~188. The benchmark's 8 covered records sit inside this output; the coverage
  metric sees only the strict-blood slice of it (89 of the 13,040 EWZ pairs,
  0.7 %) and the export attributes 1 of those 95.
- **GEDLIST refusal rate is the next thing to look at.** EWZ refuses 7 of 130
  documents (5.4 %); GEDLIST refuses 4 of 16 (25 %) -- all
  `gedlist-sigils-unreliable`. That is fail-closed behaviour, not a defect (a
  document is refused rather than mis-segmented), but a quarter of the real
  Gedlist documents not parsing is a measured gap worth a real-document
  review, and it is the strongest argument for the planned `c`/`b` sigil
  work if the refusals involve those sigils.
- **CEM still has nothing.** Zero CEM documents, matching the coverage run
  and the production registry.

The census counts what the production registry names, so its per-format
document counts are not the audit's: 130 EWZ documents against the audit's
129, and 255 documents in formats with no registered parser here (76 UNKNOWN,
68 PROSE, plus the register families). That divergence is the documented
reason the coverage audit keeps its own local sniffing layer.

Reproduce:

```bash
python3 scripts/non_bessarabian_yield_census.py            # text table
python3 scripts/non_bessarabian_yield_census.py --json \
    > odessa_results/nb_yield.json                          # untracked record
```

### F2, the targeted replay (2026-11-19): the 95-pair ceiling is a provenance bound, not a crawl-order one

**What shipped.** `--search-subject NAME` (repeatable; "Given Surname" or
"Surname, Given"; a one-part name is refused at parse time by D-08) sets
`CrawlConfig.search_subjects`, and `crawl.run_crawl` enqueues each one as a
**terminal direct subject** at `max_tree_search_depth` -- the recall-seed
contract: the person's own search runs, the relatives it finds land at
`depth + 1` and never pass the enqueue gate. The list is deduped by canonical
identity against the root and the recall seeds and bypasses the
presence-avoidant recall gate (an explicit subject is an instruction to run
that search, not a claim that a person is missing). Empty by default, so
nothing else changes. `scripts/reexport_cache_only.py` forwards the flag, so a
targeted replay is reproducible. Pinned by `tests/test_search_subjects.py`
(7 tests) plus the runner's forwarding test.

**The run.** Same shape as the standing benchmark (depth 1, 5 generations,
budget 5000) plus the **53** blood relatives the census attributes (the union
behind the 89 + 6 pairs), which collapse to **31 distinct search identities**
-- a by-name search cannot separate two people who share a name, so the
searchable set is smaller than the person set by construction.

| stage | result |
| --- | --- |
| dry run (cache only, `--on-miss empty404`, 0 live requests) | 31 subjects, 8,775 cache hits, 160 misses over 20 distinct URLs |
| live top-up | **133 live requests**, the rest replayed from cache; 588 documents stored (was 554) |
| corpus after | 430 non-Bessarabian stored documents, 6,448 people, 79 strict blood relatives (was 83) |
| covered records | **8 -> 12** (REG-FM 7 -> 10, EWZ 1 -> 2, GEDLIST 0, CEM 0) |
| the attributable blood pairs | 57 stable by name + document (person ids shifted with the larger graph); **1 became covered** |

The REG-FM gain is a side effect of the new documents; the targeted effect is
one EWZ pair. The corpus moved again (records 7,283 -> 6,508, blood 83 -> 79),
so this is a separate benchmark, not a re-baselining -- the reason it was
specified that way.

**Why the ceiling is unreachable -- measured.** Joining the run's own
per-document lines to its "Searching for" lines shows the crawl *did* run the
parser for the right person:

- of the 81 blood-attributable pairs on the post-run export, **66 had the
  document parsed for that exact person**, 15 were parsed only for someone
  else, and **0 were never parsed**;
- of the 79 uncovered pairs, 77 persons already carry provenance URLs from
  other documents; **54** state a value absent or different from the person's
  current value (the statement lost the merge), **23** restate a value already
  present (the first-cited document keeps the pointer), and 2 persons carry no
  fact rows at all;
- the export carries **2.13 provenance-carrying fact rows per person** on
  average (max 6) -- one pointer per vital field, first-cited wins.

So the bound is the export's provenance granularity, not the search order.
Parser statements are absorbed into the graph (33k EWZ facts) but only the
statement that *wins* a vital field leaves a citation. The coverage benchmark
therefore cannot register parser reach above roughly one pair per vital field
per person, whatever the search shape. F1's "97 % unvisited" reads correctly
as **97 % unattributed**: this run visited (parsed) 66 of 81 blood pairs and
the export cited 2.

**What this settles.** No further search-shape experiment is warranted while
the metric is one-pointer-per-field -- it cannot see the result. Recording
every statement's document (fact-level provenance, not winner-only) is a data
model decision for a milestone, and it is the change that would make both
benchmarks measure what they were built to measure. GEDLIST's 25 % refusal
rate stands as an independent, parser-side follow-up.

Reproduce (the subject list comes from the census; it is never printed):

```bash
python3 scripts/non_bessarabian_coverage.py --json > odessa_results/nb_coverage_before_f2.json
# then the same crawl plus --search-subject for each blood person the census attributes
python3 scripts/reexport_cache_only.py ... --search-subject "<given surname>"   # cache-only preview
python3 scripts/non_bessarabian_coverage.py --json > odessa_results/nb_coverage_f2.json
```

### Named limitations

- **GEDLIST `c` / `b` sigils are unread.** `c` (christened) and `b` (buried)
  are outside the survey's recoverable set for that parser; the parser emits
  birth/death facts only, and a row carrying those sigils keeps them as
  verbatim name text rather than segmenting them.
- **CEM plot coordinates are not emitted.** Section / Lot / Row are plot
  bands, not person facts: they have no `ParsedRecord` field and survive only
  inside `raw_line` evidence.
- **The multi-cemetery compilation does not parse.** The real compilation
  `cemeteries/sodak/link/bonhomsd.txt` (10 headers) refuses
  `conflicting-headers` at detection -- sections that share geometry but not
  semantics are declined rather than guessed -- so only single-header CEM
  listings ever reach the parser.
- **An EWZ header separating `Year` and `Birth Place` with 2+ spaces
  refuses** `ewz-columns-unreliable`: the bare `Year` header token snaps to
  the gutter on the wrong side of the year value. The surveyed corpus writes
  the single-space `Year Birth Place` token, so this is fail-closed behaviour
  on a shape not present in that corpus -- a large unexplained War Records
  gap in the owed measurement above should trigger a real-header review
  rather than a parser change.
- **A CEM header whose death band is literally `Death Place`** matches the
  death-*date* label regex first and would read a place string as a date
  (recorded by S03 as a real-corpus follow-up; not a shape observed in the
  surveyed fixture).
- **The audit's local sniffer gates columnar detection on
  `registers.is_columnar_register`**, whose keyword list is register-flavoured
  (`Film`/`Frame`/`Year`/`Reg`/`Pge`/`Page`/`Remarks`/`Born`/`Birth`/`Death`).
  A cemetery header carrying none of those keywords would audit as `PROSE`
  even though the production registry would name it CEM. This is a
  local-sniffer artifact, not production behaviour; the committed fixtures
  and the real CEM listings carry such a keyword.

### Closeout verification (this worktree, 2026-11-19)

| check | command | result |
| --- | --- | --- |
| whole offline suite | `python3 -m pytest -q` | 2963 passed, 8 skipped, 1 xfailed (83 s) |
| coverage audit battery | `python3 -m pytest tests/test_non_bessarabian_coverage.py -q` | 42 passed |
| EWZ / GEDLIST / CEM / registry batteries | `python3 -m pytest tests/test_non_bessarabian_ewz.py tests/test_non_bessarabian_gedlist.py tests/test_non_bessarabian_cem.py tests/test_non_bessarabian_format_registry.py -q` | 147 passed |
| invariants / INV-05 guards | `python3 -m pytest tests/test_invariants.py -q` | 18 passed, 1 skipped (the watchlist-driven scan test; this worktree carries no operator watchlist) |
| command on this worktree | `python3 scripts/non_bessarabian_coverage.py` | exit 0 with the one-line absent-corpus message (no table, no fabricated number) |
| INV-05 tree scan | `python3 scripts/scan_personal_data.py --tree` | exits 0 with the loud "watchlist not found" skip -- the expected state on a fresh clone / worktree; the committed fixture-shape audit in `tests/test_invariants.py` is green |

**Boundary.** The review export, documents store, response cache and a saved
`--json` baseline are untracked operator state: never add them to git, never
copy record text or person names here, and never fill these tables from a
partial sample. The committed proof surfaces are the three parser test
files, `tests/test_non_bessarabian_coverage.py`,
`tests/test_non_bessarabian_format_registry.py`, and the command itself.

### Statement-mode coverage (M065/S05): the re-derivation F2 predicted, with the real-corpus numbers still owed

F2 settled that the coverage bound was provenance granularity, not crawl
order: the export kept one citation per vital field (first-cited/winning
claim wins), so the benchmark could not see the 66 of 81 blood pairs the run
had parsed for the right person. D195 predicted the fix: a coverage view that
reads every recorded statement's document, not just the derived winner's.
M065/S05 adds exactly that as `--statement-mode` on
`scripts/non_bessarabian_coverage.py`.

- The default stays winner-based (`mode: "winner"`): `covered` is the same
  M053 baseline, and the F2 `covered 8 -> 12` records stay comparable.
- `--statement-mode` (`mode: "statement"`) recomputes `covered` from each
  person's `statements[].document_url` plus the unchanged relationship
  evidence. The record set is identical in both modes, so only the numerator
  moves; statement coverage is a strict superset of winner coverage, and the
  difference is the losing claims' documents.
- The `--json` record gains a top-level `mode` field, and `--compare` refuses
  a cross-mode baseline (exit 2, one line naming the mismatch). A baseline
  without a `mode` key reads as `winner`, the mode it was measured in.

**The real-corpus re-derivation is owed and operator-owned.** This worktree
carries no review export, documents store or response cache, so the numbers
below are the F2 figures and the prediction, **not** a fresh measurement;
nothing here is re-derived locally and MEM945's rule applies -- do not fill
this in from a partial sample or a guess. On the F2 corpus the expectation is:

| mode | covered blood-relative person-document records |
| --- | --- |
| winner (default) | **12** of 81 (unchanged; the F2 number) |
| statement (`--statement-mode`) | expected to approach **66** of 81 -- the pairs the F2 run parsed for the right person (D195) |

The exact reproduction sequence on the warm host holding that corpus (both
runs read-only, both name-free; the saved records are untracked operator
state):

```bash
python3 scripts/non_bessarabian_coverage.py --json \
    > odessa_results/nb_coverage_statement_winner.json
python3 scripts/non_bessarabian_coverage.py --statement-mode --json \
    > odessa_results/nb_coverage_statement_reach.json
```

The first record should keep `totals.covered` at 12 (`mode: "winner"`); the
second should report `mode: "statement"` with a covered count approaching 66.
If it does not, the gap is in the statements' document provenance, not in the
mode, and should be investigated before the number is recorded anywhere.
Record the two files (or their totals and the corpus shape) beside the F2
record in this section once measured; until then this remains an owed
warm-host step. The semantics themselves are pinned offline by
`tests/test_non_bessarabian_coverage.py` (synthetic two-document
disagreement fixtures, cross-mode refusal, schema-1 back-compat).

## 63. BUG TICKET — M057 closed while two row-context contamination shapes it should see were measurable: a bare child-list row's birth fact fused onto a spouse identity, and person surnames harvested from page neighbours (2026-11-19)

Ticket recorded from an operator analysis of the current M061 corpus export
(P1587 and its two recorded spouses). Both shapes are the *refusal side* of
exactly the family-row provenance class M057 owns: M057's census (counter 13)
partitions cross-key same-parents/same-date pairs, but neither shape lives in
that partition, so M057 closed with a clean instrument while both defects
exist and are reproduced below. Fix belongs to the same instrument first
(measurement), then to the row-provenance guards M060/S02-S03 built.

### Finding 1 — bare child-list row fused onto a spouse identity (P1588)

A person node that carries a spouse edge from one compilation document
(`leipzig.txt`, the two-wife row) also carries its **only** birth fact from a
*bare child-list row of a different family* in a different document
(`kloest.txt`): a row whose surname column is empty and which the crawler
read as that person's birth (value `1884`). The node's own facts contradict
its recorded marriage: a person born 1884 cannot be the mother in the
compilation block that states the same node's spouse role and a dated child
born 24 Feb 1896. The same fused node also holds a second spouse edge into
yet another family whose real wife is a distinct same-named identity (the
`kloest.txt` husband-row block gives that wife a full stated birth date,
30 Sep 1885 Freudenfeld — so three same-named women exist and at least two
are provably distinct).

Measured consequences on the current export:

- The fused wife node keeps the (true) wife-1 spouse edge — the event is
  attested by the compilation itself — while carrying an impossible birth
  fact and a foreign spouse edge.
- The genuinely distinct Venndamm-wife identity exists separately (P2585,
  split via its own birth data), so the split machinery worked *there* —
  the failure is that the child-list row contributed a birth fact to the
  wrong node at all.

**Why M057's instrument missed it:** counter 13's denominator is
cross-key same-parents/same-date *pairs*; this shape is one node carrying
one row-foreign fact. It would also be invisible to a merge predicate —
the correct behaviour (never attach a bare sibling-row fact to a spouse
identity) is an extraction-time provenance rule, which the boundary map
routes to `graph.py`/M060's `row_name_is_fact_subject` (facts whose row
names another person are withheld; here the row names **nobody** — the
surname cell is empty — so the existing guard passes it through).

### Finding 2 — person `surnames` harvested from page neighbours (P1587)

The subject node's `surnames` list contains four family names that appear in
**no row naming the subject**: measured against the corpus, `leipzig.txt`
contains zero rows for two of them, one appears only inside a remark naming
a *Kalkhorst wife* ("geb. Vennstift", 1925 to Brazil) and in unrelated index
listings, and the fourth sits in an unrelated family's mother cell on
neighbouring film pages and in `hsearch` result rows that merely shared
result pages with the unrelated search query. The subject's real row context
supplies only its own surname and the wife surnames of its recorded
marriage rows; the rest is page-neighbour harvest.

**Why M057's instrument missed it:** same reason — the accumulator's output
is per-node field content, not a pair to merge, so no cross-document-row
counter can see it.

### Proposed instrument (counters 14/15, name-free, byte-identical)

- `childlist_row_fact_on_spouse_identity` — a fact whose evidence row has an
  empty surname column and a children-list shape, attached to a node holding
  a spouse edge, where the node or the marriage carries a dated event the
  row-claimed birth contradicts.
- `surname_context_harvest` — a `surnames` entry for which no row naming the
  subject carries that surname in the subject's own name cell or as the
  subject's recorded marriage partner's maiden name.

Acceptance for the fix (whoever picks this up): counters land in
`scripts/report_identity_defects.py`; both measured before-counts on the
current export are recorded name-free alongside the reproduction commands;
synthetic fixtures from the synthetic pool pin both shapes (a dataless
wife-1 compilation with a pre-remarriage child must NOT gain the foreign
birth fact and must keep the wife-1 edge, with an INV-03 note; a subject
surrounded by neighbour-family rows must collect only its own surnames);
guards rollback-gated and default-on; a cache-only replay shows the
before/after with the spouse edges preserved and the withheld facts noted;
repo-wide suite stays green.

### Measured before-counts (M063/S01)

First measured baseline for the two new counters, recorded name-free (counts,
fixed-sorted per-reason refusals and the reproduction command only -- no
person name, input path or document text):

| counter | count | refusals |
| --- | --- | --- |
| `childlist_row_fact_on_spouse_identity` | 0 | `names_a_person=866 not_a_child_list=3303` |
| `surname_context_harvest` | 1324 | `own_cell=2 spouse_surname=17` |

The child-list counter is zero because every indexed birth-year evidence
entry was refused as `names_a_person` or `not_a_child_list`: no bare
child-list row reached the spouse-edge test on this export, so the refusal
split explains the zero rather than hiding it. The surname counter counts
`other_surnames` entries that are neither the subject's own name cell nor a
recorded marriage partner's surname.

Reproduce (offline, read-only; also the S02/S03 after-ward comparison):

```bash
python3 scripts/report_identity_defects.py --export-dir odessa_results
```

### Reproduction (gitignored operator state; commands name-free)

Evidence with the name-bearing detail (analysis, row extracts, document
URLs and P-ids in context) is recorded untracked at
`.gsd/forensics/issue-m057-blindspot-row-context-2026-11-19.md`.
The reproduction surface is the review export under `odessa_results/` and
the cached documents under `.odessa_cache/` for
`collections/bess/koblenz/link/leipzig.txt` (films R57neu/1394-1395) and
`collections/bess/koblenz/link/kloest.txt` (film R57neu/1384).

### Status after M063/S02 (guards landed, default-on, rollback-gated)

Both guards are implemented and documented: the childlist-row
fact-provenance withhold runs inside the fact merge (bare child-list row +
spouse edge recorded from a different document -> vital fields withheld,
INV-03 note, spouse edge untouched) and the surname-harvest pass runs after
the family-consistency reconciliation (own-cell surname + recorded-marriage
partner surname kept, everything else removed with a count-only note). Both
carry a `CrawlConfig` field and a CLI rollback
(`--no-childlist-row-provenance`, `--no-surname-harvest-guard`), are
described in README's flag table and relationships prose, and are pinned by
`tests/test_crawl_row_provenance_guards.py` plus README drift tests in
`tests/test_cli.py`.

Repo-wide suite at the end of S02: **3304 passed, 7 skipped, 1 xfailed** --
no red, so no red-identity classification was needed. `tests/test_invariants.py`
is green (INV-02 untouched, no similarity call introduced) and
`scripts/scan_personal_data.py --tree` exits 0; on this worktree the scan
skips loudly because `personal_data_watchlist.txt` is untracked
operator state, which the scanner documents as the expected fresh-clone
state.

The after-counts on the reference corpus (counter 14/15 re-run against a
new export, not the gitignored `odessa_results/` of the S01 baseline) are
the remaining S03 deliverable; the S01 before-counts above stay the
recorded baseline.

### Status after M063/S03 (cache-only replay proof, closeout)

Both guards are now proven through the cache-only replay, not only against
stubbed transport: `tests/test_cache_only_replay_proof.py` replays a
synthetic warm cache with a raising network sentinel (live_requests=0,
misses counted), and asserts the dataless wife-1 node keeps exactly the
compilation's spouse edge, the distinct same-named wife with full birth
data stays a separate identity, the row-foreign birth fact and the
harvested neighbour surname are withheld with name-free INV-03 notes plus
`[fact-provenance]`/`[surname-harvest]` ledger lines, and the replayed
graph exports a `gedcom_validate`-clean file (0 errors, 0 duplicate `_SID`,
0 dangling refs). One empty404 case pins the DEGRADED completion path and
its miss count.

Reproduction (name-free; run at the main checkout, where the warm cache
and the review corpus live -- this worktree carries neither):

```bash
python3 scripts/reexport_cache_only.py \
    --given <given> --surname <surname> --contact <contact> \
    --cache-dir .odessa_cache --output-dir odessa_results --on-miss abort
```

**Owed operator step (live after-counts).** The counter 14/15 after-counts
on the reference corpus are the remaining measurement, following the §49
precedent: re-run the counter script against the fresh cache-only replayed
export (offline, read-only):

```bash
python3 scripts/report_identity_defects.py --export-dir odessa_results
```

Until that is recorded, the S01 before-counts above stay the baseline
(counter 14: 0; counter 15: 1324) and no after-count is claimed.

Repo-wide suite at the end of S03 (fresh run after the proof module landed):
**3315 passed, 8 skipped, 1 xfailed, 0 failed** -- no reds, so no
red-identity classification was needed. All 8 skips and the 1 xfail are
operator-state or optional-extra gates (INV-05 watchlist absent, live
network env unset, no single export in `odessa_results/`, optional `pydot`
absent, reviewed-corpus gate) plus one pre-existing self-documented xfail;
`tests/test_invariants.py` is green (INV-02 untouched).

## 65. M064/S01 hollow same-name duplicate census (counter 16): 65 clean, 8 contaminated, 1 ambiguous on the current export, with the two refusal buckets explaining the rest (2026-11-20)

Baseline for the hollow same-name duplicate shape M064/S02 reworks (the
duplicate-merge predicate) and M064/S03 guards (the source-less mint path).
The shape is a same-named twin that is **hollow** -- its `sources` cell is
empty (no document url on the node) while it still states a birth year --
standing beside a sourced node in the same identity group at the exact same
stated birth year. A *clean* hollow twin's vital data is a subset of the
sourced keeper's; a *contaminated* one states a death datum (year, place or
context) the sourced side does not positively agree with, i.e. a borrowed
death; *ambiguous* is both sides sourced. The counter groups by the census
identity key plus **exact** stated birth year (never the typo-tolerant
`_birth_data_compatible`), so it counts same-birth duplicates only.

Measured on the current export, name-free (counts and fixed-sorted refusal
reasons only -- no person name, P-id, input path or document text):

| counter | count | refusals |
| --- | --- | --- |
| `hollow_duplicate_pairs` | 65 clean, 8 contaminated, 1 ambiguous | `both_source_less=107 stable_id_equal=292` |

The two refusal buckets explain the remainder of the pair population rather
than hiding it: `both_source_less` is a pair of hollow twins (no sourced
keeper to be a duplicate *of* -- measured, never merged, and out of scope for
S02), and `stable_id_equal` is a node exported twice under one stable id
(one person, not two). Precedence is fixed, so the three counts plus the two
refusals always partition every same-key same-birth pair.

Corpus shape, worth reading before treating the clean count as a small,
tidy defect list: 4,890 of the 5,104 people rows on this export carry an
empty `sources` cell, so *hollow* is the common case here and the clean
bucket is the subset that also found a sourced twin at the same birth year.

**Divergence from the M063 duplicate scan.** The M063 scan of the same
shape reported 28 clean / 4 contaminated / 3 ambiguous and 110 zero-source
clusters. The partition differs because that scan had no `stable_id_equal`
bucket and no exact-year grouping of the same population: measured on this
export, the `both_source_less` count (107) is within 3 of the M063 figure
(110), which is the evidence that both describe one corpus partitioned
differently rather than two corpora. The values above are the measured
counter-16 output and replace the M063 scan figures as the recorded
baseline; no reconciliation is invented.

Reproduce (offline, read-only; also the S02/S03 after-ward comparison),
byte-identical across two consecutive runs:

```bash
python3 scripts/report_identity_defects.py --export-dir odessa_results
```

A worktree whose `odessa_results/` holds only the `*_kinship.csv` side files
resolves the one full export in a sibling checkout and says so on stderr;
`ODESSA_CENSUS_EXPORT_NOTE=suppress` silences that note. Pin the output
without touching the repository (INV-05):

```bash
a=$(ODESSA_CENSUS_EXPORT_NOTE=suppress python3 scripts/report_identity_defects.py --export-dir odessa_results)
b=$(ODESSA_CENSUS_EXPORT_NOTE=suppress python3 scripts/report_identity_defects.py --export-dir odessa_results)
[ "$a" = "$b" ] && printf '%s\n' "$a" | grep -E '^hollow_duplicate_pairs'
```

**Before/after discipline.** These are S01 before-counts. S02/S03 re-run
the same command against a fresh export and record their own after-counts
beside this baseline; until such a run exists no after-count is claimed and
these numbers stay the reference. The census is name-free by construction --
stdout only, nothing written to disk, and the candidate id pairs it computes
stay in an internal test-only field, never in the report.

M064/S04's closeout record (section 66) wires this counter into the
cache-only replay instrument and pins its reporting contract. The real-corpus
replay is still the owed operator run, so these remain the reference numbers:
no after-count is claimed in section 66 either.

## 66. M064/S04 cache-only replay proof and closeout: the replay instrument, its GEDCOM gate, and the owed operator run (2026-11-20)

M064/S04 is the milestone's closing slice (hollow same-name duplicate rejoin
and source-less mint guard). This section records the **instrument and its
pinned contract** -- the replay census driver, its verdict vocabulary, the
before-counts it reads and the structural gate it applies. The real-corpus
after-counts are the owed operator run stated at the end; no after-count is
claimed here. Everything below is a count, a fixed-sorted reason string or a
command (INV-05: no person name, id, export filename or document text).

### What the replay census measures

`scripts/m064_replay_census.py` drives the milestone's cache-only replay
(`scripts/reexport_cache_only.py`, unchanged measurement path) or re-reports
an already captured run, and prints three blocks from one run:

1. **Replay provenance, turned into a verdict.** The runner's own accounting
   lines (cache hits, cache misses, the sentinel session's live-request count,
   the search log's live-request line count, the abort marker) become one of
   three verdicts: `CLEAN` (zero misses, zero live requests, zero
   live-request log lines), `DEGRADED` (a served cache miss -- the export is
   measured, never called clean, and no check is gated), `FAILED` (abort, any
   live request or live-request log line, or unreadable provenance -- never
   clean by omission). Exit codes: 0 clean and every gate held, 1 failed or a
   failed gate, 2 bad input or could-not-measure, 3 degraded.
2. **The hollow-pair census, before and after.** Counter 16 of
   `scripts/report_identity_defects.py` (M064/S01, section 65) run over the
   baseline export and the replayed export with the same instrument: clean /
   contaminated / ambiguous, the fixed-sorted refusals, the delta, the
   population each side was measured over, the three INV-03 note row counters
   and the S02/S03 ledger reason counts. The only collapse gate is
   `after_clean_zero`; ambiguous and contaminated counts are reported with
   deltas, not gated -- a both-sourced pair can legitimately merge when it has
   a family-structure asymmetry, and a fresh replay can re-measure a different
   population than the baseline.
3. **The replayed GEDCOM gate.** The replayed export's own `<base>.ged` (the
   file the crawl writes beside `<base>_people.csv`; a larger scoped sibling
   such as `<base>_linked.ged` is not the artifact the claim is about) is read
   back with `odessa_tool.gedcom_validate.validate_gedcom` (M052/S03), and the
   "no duplicate child families" claim is measured on the same text with the
   M060/S06 instrument. `after_gedcom_clean` is the milestone's structural
   claim -- validator `ok` **and** 0 duplicate `_SID`, 0 dangling references,
   0 duplicate child families -- and it is gated on a `CLEAN` replay. Repeated
   `_STID` groups stay validator warnings (`_STID` is the content binding,
   `_SID` the identity). A `CLEAN`-provenance replay whose export carries no
   GEDCOM is **could-not-measure** (exit 2), never clean by omission, and the
   GEDCOM filename is never printed: unlike the search log it carries the
   subject's surname.

Pinned by 43 tests in `tests/test_m064_replay_census.py` (up from 31 at T01;
42 pass and one skips on a fresh clone, where the operator INV-05 watchlist is
absent): the three verdicts and their abort / live-request / live-line /
unreadable paths, note and ledger counting, run and analysis modes,
determinism, name-freedom, and the new GEDCOM block -- valid file, duplicate
`_SID`, dangling reference, duplicate child families, missing GEDCOM,
unreadable GEDCOM, canonical-name discovery against a larger broken sibling,
and degraded/failed replays that still print a dirty GEDCOM while gating
nothing. Two of the 43 guard this section's own record, and an unwritable
`--write-json` path is pinned as could-not-measure (2) rather than a red.

### The measured before-counts (M064/S01, section 65)

| counter | before |
| --- | --- |
| `hollow_duplicate_pairs` | 65 clean, 8 contaminated, 1 ambiguous |
| `hollow_duplicate_pairs_refusals` | `both_source_less=107 stable_id_equal=292` |

### The three expected shapes, and what each one is gated on

1. **Clean** -- a source-less twin restates its sourced keeper's vital data
   and shares no parent or child: collapses to one node, so `clean` is 0
   after. Gated by `after_clean_zero`; this is the one claim counter 16
   measures directly.
2. **Contaminated** -- the hollow twin states a death datum (year, place or
   context) the sourced keeper does not agree with, i.e. a borrowed death:
   withheld, with the S02 INV-03 note on both nodes and one name-free
   `[family-consistency] action=withhold-merge reason=duplicate-vital-datum`
   ledger line. Reported (note row counts and the contaminated delta), not
   gated.
3. **Ambiguous** -- both sides sourced, so the split stays for a human:
   reported, never gated. On this export the bucket is **1** pair, not the 3
   the earlier M063 duplicate scan quoted; section 65 records why (that scan
   had no `stable_id_equal` bucket and no exact-year grouping), and no pair is
   invented to reach three.

### Reproduce (name-free)

Run mode drives the replay and censuses its output. It belongs on the main
checkout, where the warm response cache and the reviewed corpus live; the
output directory must be gitignored, and `--on-miss empty404` completes a
degraded run instead of aborting:

```bash
python3 scripts/m064_replay_census.py \
    --given <given> --surname <surname> --contact <contact> \
    --output-dir odessa_results/M064_S04_replay \
    --cache-dir .odessa_cache \
    --baseline-export-dir odessa_results \
    --max-tree-search-depth 2 --max-generations 5 --max-requests 5000 \
    --on-miss empty404 \
    --write-json odessa_results/M064_S04_replay/census.json
```

`--max-tree-search-depth` must match the crawl that produced the baseline
export for a like-for-like before/after; a depth the cache does not cover
turns the run `DEGRADED` and is reported as such, never as a clean replay.

Analysis mode re-reports an already captured run without replaying (the
captured `--report-json` from the runner, or its printed stdout):

```bash
python3 scripts/m064_replay_census.py \
    --export-dir odessa_results/M064_S04_replay \
    --baseline-export-dir odessa_results \
    --replay-json odessa_results/M064_S04_replay/m064_replay_provenance.json
```

A run is accepted on its own verdict: `CLEAN` plus `after_clean_zero=true`
and `after_gedcom_clean=true` is the acceptance evidence. A `DEGRADED` verdict
is recorded with its miss count and gates nothing. A `CLEAN` verdict whose
recorded population is empty (`after_people_rows=0`, `gedcom indi=0`) is a
vacuous pass, not evidence: record the population beside the counts and treat
an empty export as no proof.

### Suite status (this worktree, 2026-11-20)

- Targeted M064 battery, all four slices
  (`test_m064_replay_census`, `test_reexport_cache_only`,
  `test_report_identity_defects`, `test_duplicate_merge_predicate`,
  `test_identity_mint_guard`, `test_gedcom_validate`,
  `test_cache_only_replay_proof`, `test_invariants`): **283 passed, 4
  skipped**.
- T02's own battery (`test_m064_replay_census` + `test_gedcom_validate`):
  **70 passed, 1 skipped** (43 + 28 collected).
- Repo-wide offline suite with the INV-05 watchlist test deselected, as the
  slice plan specifies: **3561 passed, 8 skipped, 1 deselected, 1 xfailed** --
  **0 failed**, so no red was left to classify by identity. The skips and the
  xfail are the standing operator-state and optional-extra gates (INV-05
  watchlist absent on a fresh clone, live-network env unset, no single export
  in the worktree, optional graph extras absent) plus one pre-existing
  self-documented xfail.

### Owed operator step (explicit, not claimed as done)

> **Resolved 2026-11-23.** The operator replay was run at the main checkout; see
> *Measured operator run* below for the CLEAN verdict, the distribution and the
> leak-check total. The text here is kept as the record of why the worktree
> could not produce it.

**No after-counts are claimed.** This worktree carries no response cache, and
a probe against the reachable operator cache served 1 cache hit against 32
misses for this subject -- `DEGRADED` by construction -- so its
budget-truncated export is not evidence of collapse and is not reported as
one. The real replay runs on the main checkout with the warm cache and the
command above; until its numbers are recorded here, section 65's before-counts
stay the reference and the milestone's collapse/withhold/spare-the-split
claims rest on the S02/S03 graph-level and crawl-seam batteries, the
cache-only replay proof module, and this instrument's pinned reporting
contract. Record the run as a new dated subsection beside these numbers
(name-free: verdict, hit/miss/live counts, population, before/after census,
the three note row counters, the ledger reason counts and the GEDCOM gate), and
state the miss count if it is `DEGRADED`.
## 69. M055/S02 spouse candidates behind the review gate: the parser is registered, the census can see a candidates-only format, and the real Ship/Immigration yield stays owed (2026-11-20)

The SPOUSE household index (`docs/vital_record_formats.md` section 1: 9
documents, 76,257 rows on the survey corpus, living under the Ship and
Immigration category) is the first relationship-bearing non-Bessarabian
format, and therefore the first one that must not be applied. This is the
S02 record: what the parser/candidate split is, the gate that makes
registration safe, the census extension that makes a candidates-only format
measurable, and the one measurement this worktree could not take.

Name-free like every measurement record (INV-05): format names, refusal
codes, counts and public document paths only -- never a person name, row
text, export filename or local path.

### What the parser emits, and why it is not a fact

`odessa_tool/non_bessarabian.py::_parse_spouse_records` (T01) reads one
record per data row: both endpoint names verbatim, the subject's role label
as the document states it (an explicit `Relation`/`Role` cell, else a role
word in the person-band label, else the honest `person`), the row index, the
verbatim line and the subject's stated birth data. A row is a **relationship
statement**, so `kind="spouse"`; a stated marriage year/place is deliberately
unread (`event_date`/`event_place` stay `None`), so no marriage-event claim
is manufactured. Refusals are named, document-deterministic and cacheable:
`spouse-columns-unreliable` covers unestablishable geometry, two name bands,
an empty person cell and an all-blank spouse band.

### The load-bearing gate

A `ParsedRecord` carrying `spouse` is what the generic projection turns into
a `MarriageFact` -- a relationship edge. Registering the SPOUSE parser
without a gate would therefore have added spouse edges to every crawl before
any human looked at them (captured as L278/MEM1024 during T01).
`_project_records` now dispatches on the format: `DocumentFormat.SPOUSE`
goes to `_project_spouse_candidates` and returns before any fact type is
imported, so a SPOUSE document cannot produce a person fact, a parent-child
fact or a marriage. The candidates carry the S01 `CandidateFact` shape
(`format="SPOUSE"`, `kind="spouse"`, role, both endpoints, birth data, URL,
row index, verbatim evidence) and a content-derived stable id (D201), so a
re-crawl renumbers rows and still lands on the same candidate.

INV-01 is unchanged: only a row that names the crawl subject emits a
candidate. A row naming somebody else is that person's statement about the
subject and its role label is the *other* person's role, so replaying it as
the subject's would invent a role the document never gave them; a subject row
with a blank spouse cell states no relationship and emits nothing.

Candidates are persisted only when a caller hands the seam a
`CandidateStore` (`non_bessarabian_candidates(..., candidate_store=...)`);
no production caller supplies one in this slice, so a crawl computes,
counts and drops them -- the graph is untouched either way. The per-document
DEBUG line gained `candidates=N`, so the review-gate yield is visible per
document. Pinned by `tests/test_non_bessarabian_spouse.py` (32 tests,
including end-to-end `extract_relatives` and `crawl.process_search_hit`
assertions that the subject stays the only node, no relationship is recorded
and the document's stated birth data is not folded onto the subject) and by
the registry's registration/refusal test.

### The census now sees a candidates-only format

`scripts/non_bessarabian_yield_census.py` measures what the registered
parsers attribute per format. A candidates-only parser emits no person facts,
so before this change SPOUSE would have reported zero yield however well it
parsed. Schema 2 adds four counters per format -- `candidates`,
`candidate_pairs`, `blood_candidates`, `blood_candidate_pairs` -- and defines
an attributable pair as one where the projection emits **at least one fact
or one candidate**; the fact totals stay facts-only, so the census can never
imply the parser wrote a person fact. Pinned by
`tests/test_non_bessarabian_yield_census.py` (12 tests), including a SPOUSE
corpus whose candidate counters are exact and whose fact counters are zero.

### The Ship/Immigration yield is owed, not measured here

This worktree holds no review export, no documents store and no warm
response cache (only synthetic kinship artifacts), so
`python3 scripts/non_bessarabian_yield_census.py` prints

```
non_bessarabian_yield_census: review export not found; no corpus, nothing measured (pass --index from the crawl's --output-dir)
```

and exits 0. No Ship/Immigration number is claimed here and none was
invented. The last measured corpus (section 55's census, 2026-11-19) held
**130 EWZ + 16 GEDLIST documents with zero SPOUSE parser**; the format was
not measurable then, so this is a new row in the table, not a delta against
a previous SPOUSE number.

**Owed operator step** -- from a checkout that holds the export and its warm
cache (offline, read-only, counts only):

```bash
python3 scripts/non_bessarabian_yield_census.py            # text table
python3 scripts/non_bessarabian_yield_census.py --json \
    > odessa_results/nb_yield.json                          # untracked record
```

Record the dated `SPOUSE` row: `documents`, `parsed`/`refused` (with the
`spouse-columns-unreliable` split), `rows`, `candidate_pairs`, `candidates`
and the `blood_*` pair. The Ship and Immigration category is where the
survey found the family; the census reports by format, so that row is the
measurement. If any refused document dominates, the refusal is the next
thing to investigate (the GEDLIST 25 % refusal in section 55 is the
precedent).

**Measured on 2026-11-20** -- section 70's run closes this row: SPOUSE
`documents=1 parsed=1 refused=0 rows=1,395 candidate_pairs=109
candidates=123 blood_candidate_pairs=2 blood_candidates=2 facts=0`. The
corpus holds one of the survey's nine Ship/Immigration documents; that is a
corpus fact, not a refusal.

### Follow-ups this slice deliberately left open

- **Populate the store from a crawl.** The seam accepts a `CandidateStore`
  and records through it, but no CLI/config path supplies the gitignored
  store path yet; S05's review explorer owns that wiring (it is the same
  change that gives the explorer its read surface).
- **Reciprocal rows are not doubled.** A document that lists the couple in
  both directions yields one candidate per subject row; the subject-relative
  projection anchors on the subject's own row, and a row where the subject
  appears only in the spouse cell is left to that row's own subject.
- **Shared splitter limitation.** Like EWZ/CEM, the parser requires the
  person name to begin at column 0 (`registers._data_rows`); a SPOUSE
  document whose name column is not first refuses rather than guesses.

## 70. M055/S03 Sterbhagen village family lists: couple candidates behind the review gate, and the real Village Compilations yield measured (2026-11-20)

The Sterbhagen Compilations (the `Village Compilations` category) are the second
non-Bessarabian format whose rows state a *relationship*, so it is the
second one that must not be applied without review. This is the S03 record:
the parser (T01), the format gate and candidate projection (T02), the census
change the measurement needed, and the measured yield -- which also closes
the SPOUSE row section 69 left owed.

Name-free like every measurement record (INV-05): format names, refusal
codes, category names, counts and public document paths only -- never a
person name, row text, export filename or local path.

### What the parser reads (T01)

`odessa_tool/non_bessarabian.py::_parse_Sterbhagen_records` reads the real block
layout, not the survey's one-line form: a surname-section marker
(`-AHLBERG-`), the subject at column 0, an optional year line, an indented
`oo` / `-1-oo` / `-2-oo` couple sigil, the indented spouse, its optional year
line, the `. . .` block rule. One `ParsedRecord` per couple: both names
verbatim, `kind="marriage"`, a direction-free `role="spouse"`, the zero-based
couple index and the verbatim *block* as evidence. The inline comma form
(`Surname, Given oo Surname, Given`) still detects and parses as the same
record, so the registry fixture's shape is preserved.

Marriage data is read only from a tail stated after the sigil
(`oo 1873 Testdorf`) -- the one position the document puts it in. The
per-person year lines are deliberately **unread**: the compilation never says
which event a year belongs to, and the blocks disprove the obvious guesses
(one couple's stated years 1922 and 1879 cannot both be marriages), so the
years stay in the evidence. Records state no parent and no child, so no
parent-child edge is derivable. Refusals are named, document-deterministic
and cacheable: `Sterbhagen-layout-unreliable` (a marker with no subject or no
spouse line, unreadable inline sides, a non-Sterbhagen document handed straight to
the parser) and `Sterbhagen-too-few-rows`. `PARSER_VERSION` moved 1 -> 2 in T01
because detection broadened to documents a v1 cache had stored as `PROSE`.

### The load-bearing gate, and why Sterbhagen is symmetric

A record carrying `spouse` is what the generic projection turns into a
`MarriageFact` -- a relationship edge. `_project_records` now dispatches
`DocumentFormat.RENZ` to `_project_Sterbhagen_candidates` and returns **before any
fact type is imported**, so a Sterbhagen document yields zero person facts, zero
parent-child facts, zero marriages and zero edges. Candidates carry the S01
`CandidateFact` shape (`format="Sterbhagen"`, `kind="marriage"`, `role="spouse"`,
both names, the stated `marriage_year`/`marriage_place`, URL, couple index,
verbatim block) and a content-derived stable id (D201). They are persisted
only when the seam is handed a `CandidateStore`; the production crawl passes
none, so it computes, counts in the per-document DEBUG line and drops them.

The one place Sterbhagen differs from SPOUSE is **symmetry**. A SPOUSE row names
the subject in its own cell and the relationship in a spouse column, so only
that row's person is attributable (INV-01). A village family list states a
*couple*: the block's filing subject has no privileged side, so either
endpoint may be the crawl subject and both get a candidate. The two names
are stored sorted (case-insensitively, spellings verbatim) and `role` is
direction-free, so the stored record -- and the stable id, which canonicalizes
the endpoints for `kind="marriage"` -- is identical whichever endpoint the
parser filed first. Pinned by `tests/test_non_bessarabian_Renz.py` (33 tests:
both row orders -> one candidate, either spouse -> one id, renumbered row ->
same id, store round trip with an accepted status carried forward,
`extract_relatives` fact lists empty, `crawl.process_search_hit` leaves one
node and no relationship).

### The census change the measurement needed

`scripts/non_bessarabian_yield_census.py` grouped a document's records by
`record.name` alone. That was correct for every format until now (a row
attributes its own person) but it makes a symmetric couple format look half
as productive as it is: the partner the parser filed second could never be
grouped, so their couple was never projected. The grouping now considers
every name cell a record states (`name`, `spouse`, `child`) -- a linearity
filter only; `project_parsed_document` still decides what is emitted, so
SPOUSE's subject-relative semantics and every existing format's numbers are
unchanged (pinned by the existing SPOUSE census test, whose
partner-only person still gets no pair). Measured effect on this corpus's
Sterbhagen documents: **139 attributable pairs / 277 candidates** under the old
grouping; **642 pairs / 806 candidates** under the symmetric one. 503 pairs
(78 %) come from the partner side -- the number the census would otherwise
have missed.

### Measured yield on the warm corpus, 2026-11-20

Corpus: the reviewed export that holds the warm response cache -- 430 stored
documents in scope (158 Bessarabian-only excluded), 5,104 graph persons,
83 strict blood relatives. Offline, read-only, parses without the
parsed-document cache, writes nothing, 25 s.

| format | documents (parsed / refused) | rows | pairs | persons | facts | candidate pairs | candidates | blood pairs | blood candidates |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Sterbhagen | 9 (9 / 0) | 5,686 | 642 | 412 | 0 | 642 | 806 | 4 | 4 |
| SPOUSE | 1 (1 / 0) | 1,395 | 109 | 109 | 0 | 109 | 123 | 2 | 2 |

(`rows` for a relationship format counts *records* -- RENZ couple blocks,
SPOUSE data rows -- not physical lines. `pairs` and `candidates` are summed
per person, so one person named in several couples yields several
candidates; 806 candidates over 642 pairs means the same person recurs in
more than one couple.)

Readings:

- **The village compilations parse.** 9 of 9 documents, 5,686 couple
  records, **zero refusals** -- the block grammar T01 reverse-engineered from
  the published files holds on every document in this corpus. Average yield
  is ~71 attributable person-document pairs and ~90 candidates per document.
- **The blood slice is tiny, as section 55 predicted.** 4 blood pairs / 3
  blood persons -- the same provenance bound the EWZ/GEDLIST numbers show
  (the crawl reads a document for the subject whose search returned it, while
  the census pairs every graph person the document names). The value is in
  the review queue, not in the benchmark's covered count.
- **`export_pairs=0` is expected, not a gap.** A candidates-only format
  writes no fact, so the export has nothing to cite; the 642 census-only
  pairs are the review-gate yield that has never been applied.
- **SPOUSE is now measured** (section 69's owed row): 1 document, 1,395 rows,
  109 pairs, 123 candidates, 2 blood pairs. Its 1 document against the
  survey's 9 means this corpus holds one of them; that is a corpus fact, not
  a parser refusal (0 refused).
- **CEM still has nothing** (0 documents), unchanged from M054.

Reproduce (from a checkout holding the export and its warm cache; both are
operator state and never tracked):

```bash
python3 scripts/non_bessarabian_yield_census.py            # text table
python3 scripts/non_bessarabian_yield_census.py --json \
    > odessa_results/nb_yield.json                          # untracked record
```

### Follow-ups this slice deliberately leaves open

- **806 candidates is the reviewer load the store has to carry.** Nothing
  persists them yet: no CLI/config path supplies a gitignored
  `CandidateStore` path (S05's review explorer owns that wiring). Until then
  the yield is visible in logs and in the census, not in a review queue.
- **The 60-line header scan is untested beyond 9 documents.** Detection's
  marker scan is bounded by `_HEADER_SCAN_LINES`; every document here puts
  its first marker at line 27-30, so the bound is comfortable but not
  measured against a long front matter.
- **`docs/vital_record_formats.md` still describes Sterbhagen as one couple per
  row.** The block structure is documented in the parser's own section
  comment and in the test module; the survey doc is a historical measurement
  and was not rewritten.

## 71. M055/S04 OTHERH glueckbm parent-child and couple index: candidates behind the review gate, and the published document's real yield measured (2026-11-20)

`stpete/gluc/link/glueckbm.txt` is the single richest unparsed document in
the survey (section 55: 21,062 rows, 18,025 naming a father, a mother and
their child). This is the S04 record: the layout parser (T01), the format
gate and candidate projection (T02), the census change the measurement
needed, and the measured yield -- with the corpus-level census row left owed
for the reason section 69's SPOUSE row was owed.

Name-free like every measurement record (INV-05): format names, refusal
codes, category names, counts and the public document path only -- never a
person name, row text, export filename or local path.

### What the parser reads (T01)

`odessa_tool/non_bessarabian.py::_parse_glueckbm_records` reads the six-band
fixed-width table (`FATHER (GROOM) / MOTHER (BRIDE) / CHILD (MARRIAGE) /
DATE / PLACE / SOURCE`) through the same hybrid splitter EWZ/CEM/SPOUSE use.
The row states its own kind: a **birth row** carries the child and both
parents, a **marriage row** carries the groom and bride and the document's
literal `--- marriage ---` sentinel in the child band. Records keep the
zero-based data-row index and the verbatim line; the parser is registered as
`OTHERH` by a role-word signature (father + mother + child), which is why
`PARSER_VERSION` moved 2 -> 3 in T01 (documents cached as `missing-roles`
must be re-sniffed). Refusals are named, document-deterministic and
cacheable: `otherh-layout-unreadable`, `glueckbm-columns-unreliable`,
`glueckbm-sections-unreliable`.

### The gate, and how a parent-child candidate is anchored (T02)

`_project_records` now dispatches `DocumentFormat.OTHERH` to
`_project_glueckbm_candidates` and returns **before any fact type is
imported**: a glueckbm document yields zero person facts, zero parent-child
facts, zero marriages and zero edges. Every stated pair becomes a
`CandidateFact`:

- **`kind="parent-child"`, anchored on the parent.** `subject_name` is the
  parent cell, `role` is that cell's own label (`father` / `mother`), and
  `relative_name` is the child. Anchoring on the parent is what keeps the
  direction explicit (a child-anchored candidate could only say
  `role="child"` twice and lose which parent a claim is about) and what keeps
  one stated edge to one stable id: a row read for the child and the same row
  read for the parent rebuild identical content, so D201 collapses the two
  viewpoints to one claim (pinned by
  `test_one_stated_edge_keeps_one_identity_across_viewpoints`). The row's
  DATE/PLACE are the *child's* birth, so they land in
  `relative_birth_year`/`relative_birth_place`.
- **`kind="marriage"`, direction-free.** Exactly as for Sterbhagen: endpoints
  sorted, `role="spouse"`, the stated marriage year/place from the row.

INV-01 is exact: the row must name the crawl subject, and only the pair that
includes the subject is emitted -- a father's read of a row yields his
father-child claim, not the mother's. A pair whose two endpoints resolve to
one identity (a child cell repeating the father's name) is skipped rather
than queued as a claim that could only be rejected.

### The child's implied surname

The index prints the child's **given name only** -- measured on the published
document: 17,945 of 17,947 child cells carry no comma (15,584 one token,
2,301 two, 60 three, 2 four) while both parent cells always state
`surname, given`. The surname is implied by the row and it is the father's
stated surname, so `_glueckbm_child_name` resolves it (`father_surname,
child`) before the child becomes an endpoint. This is a row convention read
from the same line, not a similarity guess: INV-02's ban is on fuzzy
identity, and no name is compared or repaired. The two cells that state their
own surname are used verbatim.

A cell whose first token is not capitalised names nobody: the real file's 550
remaining cells are stillbirth descriptors (`stillborn son`, `not given`,
`(infant death, daughte...`), a crossed-out `+ <name>` or a date. Those rows
emit **no** parent-child candidate -- an endpoint that cannot become a node is
not a reviewable claim -- which costs 3.1 % of the birth rows (and the 72
distinct parents that appear only in such rows get no claim at all).

### The census change the measurement needed

`scripts/non_bessarabian_yield_census.py` grouped a document's records by its
own name cells; its grouping now uses the new
`non_bessarabian.record_name_cells(record)` helper, which returns every
identity-usable cell a record states (name, spouse, child, father, mother)
with the glueckbm child's implied surname resolved. Two effects:
parent-child rows now attribute the father and the mother as well as the
child (without it the format would look child-less to the census), and every
format whose records state full names is unchanged (pinned by the existing
SPOUSE/Sterbhagen census tests). The helper is the one home for the rule so the
census filter and the projection cannot drift.

### Measured yield on the published document, 2026-11-20

Read-only, one public fetch, parsed and projected with the production code,
counts logged only. 2,507,975 bytes / 21,097 lines.

| measure | count |
| --- | --- |
| data rows / records / skipped rows | 21,062 / 21,061 / 1 |
| birth records / marriage records | 17,947 / 3,114 |
| birth rows with a resolvable child / child cell names nobody | 17,397 / 550 |
| stated claims (parent-child / marriage / total) | 34,794 / 3,114 / 37,908 |
| distinct person identities the document can attribute | 12,418 |
| attributable pairs (identity -> >=1 candidate) | 12,346 |
| candidates summed per person (parent-child / marriage / total) | 65,990 / 6,148 / 72,138 |
| facts (person / parent-child / marriage) | 0 / 0 / 0 |
| parse + 12.4k per-identity projections | 4.3 s |

Readings:

- **The index parses and projects end to end.** One skipped row of 21,062
  (the row grammar's own counted defect), zero refusals, and 12,346 of the
  document's 12,418 identities get at least one candidate. The 72 that get
  none are exactly the parents whose only rows are stillbirth-descriptor rows
  (see above), so nothing is silently dropped.
- **`candidates` is summed per person, not a count of distinct claims** --
  the census's own convention (Sterbhagen: 806 candidates over 642 pairs). One
  birth row states two claims but is counted for the father, the mother and
  the child, so the summed 72,138 is the reviewer's *queue* if every person
  in the document were a graph person; the distinct claims are the 37,908 in
  the row above.
- **The reviewer load per person is ~5.8 summed candidate emissions**
  (72,138 / 12,346). That is not 5.8 claims: one birth row states two
  claims and is counted once for the father, once for the mother and once
  for the child, so the distinct claims are 2 per resolvable birth row plus
  1 per marriage row -- the 37,908 in the table. A parent-child index is
  inherently denser than a couple list, which is why it is the strictest
  review-gate format of the three.
- **The corpus-level census row is owed, not measured here.** This checkout
  carries no review export and no warm response cache, so
  `python3 scripts/non_bessarabian_yield_census.py` prints its documented
  `no corpus, nothing measured` line and exits 0. The table above is
  document-level; the (person, document) pairs against the real graph and the
  strict-blood slice need the operator corpus -- the same shape section 69's
  SPOUSE row was owed in and section 70 closed.

Reproduce the document-level measurement (public, read-only) by fetching the
one public document and running the production path -- `parse_document`,
then `record_name_cells` + `_split_full_name`/`_identity` to group it by
identity, then `project_parsed_document` per identity -- logging counts only.
The corpus-level row, from a checkout holding the export and its warm cache:

```bash
python3 scripts/non_bessarabian_yield_census.py            # text table
python3 scripts/non_bessarabian_yield_census.py --json \
    > odessa_results/nb_yield.json                          # untracked record
```

### Load at glueckbm scale

The parser and the projection are linear and cheap: the whole published
document (21,061 records) plus 12.4k per-identity projections took 4.3 s,
with the projection loop itself 0.77 s. The resource that saturates first is
the **candidate store's write path**, not the parser: `record_candidate`
re-reads the whole JSONL file once per append to carry a prior status
forward, which the S01 docstring already documents as quadratic. Measured on
synthetic candidates (no personal data): 500 -> 1.1 s, 1,000 -> 3.8 s,
2,000 -> 13.6 s, 4,000 -> 37.9 s. A single glueckbm document's 37,908
distinct claims is ~19x the 2,000-candidate point, i.e. roughly an hour and a
half of appends if S05 persists them one by one -- so persisting this format
needs the batch-write (or stat-validated parse cache) escalation the store's
own docstring names, before any per-format auto-enable decision.

### Follow-ups this slice deliberately leaves open

- **Registering `OTHERH` changes every other bucket document's refusal code.**
  The `OTHERH` bucket holds ~25 one-off layouts; they now refuse as the named,
  cacheable `otherh-layout-unreadable` instead of `no-parser-registered`
  (which was uncacheable). That is the intended fail-closed shape, but it is
  a visible change to the per-document log line for those documents.
- **The 72,138 summed candidates are not persisted.** Nothing supplies a
  gitignored `CandidateStore` path yet; S05's review explorer owns that
  wiring. Until then the yield is visible in logs, in the census and in this
  record.
- **Persisting this format needs a store write-path change, not just a path.**
  The S01 store appends one line per `record_candidate` and re-reads the file
  each time (measured above: 2,000 candidates 13.6 s, 4,000 37.9 s). 37,908
  distinct claims from one document is an order of magnitude past that, so
  S05 must add a batch write or the stat-validated parse cache before
  recording a glueckbm review queue -- and the same holds for the Sterbhagen/SPOUSE
  loads once they are persisted.
- **A descriptor row is a silent skip.** 550 birth rows state a child that
  names nobody; the row is still in the source (and in the parsed records),
  but no candidate carries it. If a reviewer ever needs "the index records a
  stillbirth for this couple", that is a new candidate kind, not a parser
  change.
- **The implied child surname is a convention, not a certainty.** A child of
  an unmarried couple could carry the mother's surname in the source; the
  index gives no cell that says so, and the two comma-bearing child cells are
  too few to calibrate against. If the review sample shows systematic
  mismatches on children, the rule to revisit is here, not in the parser.

## 72. M055/S05 review gate closeout: the explorer, the gate-reusing apply pass, the schema-3 census and the precision table -- no format auto-enables without a reviewed sample (2026-11-21)

This closes M055. The relationship-bearing non-Bessarabian formats (SPOUSE,
Sterbhagen, OTHERH/glueckbm) now emit review candidates, the review explorer lists
and decides them, an accepted decision is applied through the crawl's own
identity/sanity/structural gates, and the parser-yield census measures each
format against a documented auto-enable threshold. This is the S05 record:
what the explorer and the apply pass add (T01/T02), the census extension and
precision gate (T03), the per-format ledger, which formats may auto-enable
today, and the operator sample this checkout cannot supply.

Name-free like every measurement record (INV-05): format names, kinds,
refusal/reason codes, counts, ratios and public document paths only -- never
a person name, row text, export filename or local path. The precision table
is printed by the census; it is never embedded in a log line with names.

### The review explorer's candidate queue (S05/T01)

The explorer gained a read-only `GET /api/candidates` route and a seventh
**Candidates** tab (`?tab=candidates`). The route serves the S01 projection
grouped format-then-kind, with per-group counts and a document-URL ->
stored-document map, so the panel can show each candidate's role, both
endpoints, the verbatim evidence and a link to the stored document. Accept
and reject append one validated decision line to the candidate sidecar
`<base>_review_candidates.jsonl` (a gitignored sibling of the review index);
a decision never edits the export and the explorer never applies it to the
graph. The six pre-existing tabs, their routes and payloads are unchanged.
Pinned by `tests/test_review_explorer_candidates.py`.

### The apply pass reuses the document path's gates (S05/T02)

`crawl.apply_accepted_candidates(graph, store, variant_table, logger)` folds
accepted rows in after the crawl loop and before
`split_fused_spouses`/`reconcile_family_consistency`, so a reviewed edge is
reconciled and exported like any other. Each accepted row becomes the
document path's own shape (`RelationCandidate`/`Relationship`, or a
`MarriageFact`-equivalent recorded union keyed on the evidence tuple); both
endpoints pass `resolve_identity_suffix`/`resolve_exact_birth_year_variant`,
then the same same-sex guard, concurrent-spouse window conflict,
third-spouse cap, `sanity.check_parent_child` / `sanity.check_marriage` and
`graph.check_structural_integrity`. A refusal keeps both Person nodes and
the same reviewable INV-03 note the document path leaves; the edge is never
added. Pending and rejected rows mint no node, edge, marriage or GEDCOM
line, and re-application is a no-op keyed by the candidate's content-derived
stable id (D207). Parent-child rows are parent-anchored, so their label maps
to `subject-is-parent-list`; an unmapped label is withheld fail-closed.
Pinned by `tests/test_candidate_application.py` (19 tests, including a real
`run_crawl` with stubbed transport).

### The census now counts relationship facts, candidate kinds and precision (S05/T03)

`scripts/non_bessarabian_yield_census.py` (schema 3) previously summed only
`person_facts` as `facts`. The projection has three fact lists, so the census
now reports them separately per format:

- `facts` -- person facts (unchanged meaning);
- `parent_child_facts` -- the parent-child facts the generic projection
  emits (`0` for every registered format today, because EWZ/GEDLIST/CEM state
  no relationship and SPOUSE/Sterbhagen/OTHERH are candidates-only);
- `marriages` -- the marriage facts the generic projection emits (also `0`
  for every registered format today);

plus the blood subset of each (`blood_facts`,
`blood_parent_child_facts`, `blood_marriages`). The counters exist so a
future relationship-fact parser is measurable instead of silently invisible,
and the attributable-pair rule now counts any of the three fact lists (a row
that only states a parent-child fact still makes its pair attributable).

Candidates are now also broken down **per kind**: `candidate_kinds` is
`{"spouse": n, "parent-child": n, "marriage": n}` (zeros included, an
unknown kind appended rather than dropped), with
`blood_candidate_kinds` beside it. That is the reviewer queue's actual
shape: Sterbhagen contributes `marriage`, SPOUSE `spouse`, OTHERH both
`parent-child` (two per birth row) and `marriage`.

The census prints a **precision table** built from the reviewed sample: the
candidate sidecar's newest status per candidate (`--candidate-store`, default
the review index's sibling `_review_candidates.jsonl`). Precision is
`accepted / (accepted + rejected)`; a pending row is counted but is not
evidence either way. A missing sidecar is an empty reviewed sample, never an
error; a present but unreadable one exits 2 like every other unreadable
input. The census still writes nothing and issues no request.

### The documented auto-enable threshold

A format may auto-enable -- apply its candidates without per-candidate review
-- only when the reviewed sample holds **at least 30 decided candidates** and
its precision is **at least 98 %**
(`AUTO_ENABLE_MIN_DECIDED` / `AUTO_ENABLE_MIN_PRECISION` in the script, and
`threshold` in the JSON record). The bar is deliberately strict: a review
gate exists to keep unverified relationship edges out of the graph, so one
rejection in thirty (96.7 %) is already below it. Verdicts are:

- `yes` -- decided >= 30 and precision >= 0.98 (`meets-threshold`);
- `no` -- decided >= 30 and precision < 0.98 (`below-threshold`);
- `owed` -- fewer than 30 decided (`too-few-decisions`) or none
  (`no-reviewed-sample`); never auto-enabled by default;
- `not-applicable` -- the format emitted no candidate in the census and none
  is stored (`no-candidates`), which is the fact parsers' case.

The lists `auto_enabled_formats`, `blocked_formats`, `owed_formats` and
`inapplicable_formats` are the audit's answer, and the text report prints
them beside the table.

### Per-format ledger: candidate counts, acceptance, precision, auto-enable

The candidate counts below are the measurements recorded in sections 70-71 on
the operator corpus (same corpus shape, prior dates); this worktree holds no
review export and no warm cache, so it re-measured nothing and claims
nothing new. The reviewed sample is **empty in this checkout** -- no candidate
sidecar exists -- so acceptance is `0 decided`, precision is not measured,
and every candidate-bearing format is `owed` a sample.

| format | candidates (source) | decided | accepted | rejected | precision | auto-enable |
| --- | --- | --- | --- | --- | --- | --- |
| SPOUSE | 123 over 109 pairs (section 70, corpus) | 0 | 0 | 0 | not measured | **owed** (`no-reviewed-sample`) |
| Sterbhagen | 806 over 642 pairs (section 70, corpus) | 0 | 0 | 0 | not measured | **owed** (`no-reviewed-sample`) |
| OTHERH | 72,138 summed / 12,346 pairs (section 71, document-level; corpus row owed) | 0 | 0 | 0 | not measured | **owed** (`no-reviewed-sample`) |
| EWZ / GEDLIST / CEM | 0 (person-fact parsers; no relationship rows) | 0 | 0 | 0 | n/a | not applicable (`no-candidates`) |

**Formats that do auto-enable today: none.** **Formats that do not:**
SPOUSE, Sterbhagen and OTHERH are owed a reviewed sample and are held to manual
review; EWZ, GEDLIST and CEM emit no candidate, so the gate does not apply.
No format can auto-enable from this record, and none is claimed to.

### The owed operator sample (corpus absent here)

This checkout carries no review export, no documents store and no warm
response cache, so the census prints its documented line and exits 0:

```
non_bessarabian_yield_census: review export not found; no corpus, nothing measured (pass --index from the crawl's --output-dir)
```

From a checkout that holds the export and its warm cache (offline, read-only,
counts only):

```bash
# 1. corpus census (schema 3): candidate counts per format and kind
python3 scripts/non_bessarabian_yield_census.py
python3 scripts/non_bessarabian_yield_census.py --json > odessa_results/nb_yield.json

# 2. review the queue (the sidecar is the sample the gate consumes)
odessa-tool review-serve odessa_results/<base>_review.json

# 3. the same census with the reviewed sidecar: per-format precision + verdicts
python3 scripts/non_bessarabian_yield_census.py \
    --candidate-store odessa_results/<base>_review_candidates.jsonl
```

Record the dated per-format row: candidate count (and kind split), decided /
accepted / rejected, precision and the verdict the census prints. **Owed:**
at least 30 decided candidates per format before any `yes` is possible; until
then the table must keep saying `owed`.

Two wiring gaps make step 2 depend on operator-provided state, and both are
follow-ups rather than silent assumptions:

- **Nothing threads a candidate store through a plain crawl yet.** The seam
  accepts one (`non_bessarabian_candidates(..., candidate_store=...)` and
  `run_crawl(..., candidate_store=store)`), but `extraction.extract_relatives`
  and the CLI pass none, so a production crawl computes, logs and drops the
  candidates (their per-document DEBUG line carries total and per-kind
  counts). The explorer serves an existing sidecar; it does not mine one.
  Wiring the store path through `extract_relatives`/`cli.py` is the next
  operator-facing change, and it should also settle the S01 store's quadratic
  write path at glueckbm scale (section 71: ~37,908 claims per document).
- **The apply pass is reachable programmatically, not from the CLI.** An
  accepted sidecar is applied by `run_crawl(..., candidate_store=store)`; no
  flag exposes it yet. Until then the reviewed sample can be collected and
  measured, but applying it to an export is a code-level step.

### Verification for this slice

- `.venv/bin/pytest -q tests/test_non_bessarabian_yield_census.py` --
  20 passed (14 prior + 6 new: relationship-fact counters, the
  attributable-pair rule, the precision gate/verdicts, the inclusive/strict
  threshold boundaries, and pending rows not deciding).
- `.venv/bin/pytest -q tests/test_review_explorer_candidates.py
  tests/test_candidate_application.py` -- the explorer and apply batteries
  from T01/T02 remain green.
- `.venv/bin/pytest -q --deselect
  tests/test_invariants.py::test_inv_05_no_real_personal_data_in_tracked_files`
  -- the repo-wide offline suite.
- `python3 scripts/scan_personal_data.py --tree` -- INV-05 scan (documented
  loud skip when this clone carries no operator watchlist).

## 73. INV-05 re-entry gate: ten watchlist tokens re-entered tracked files in M061/M063-era prose, remediated at the M055 merge gate (2026-11-21)

The watchlist-bearing checkout's `--tree` scan is the only scan that actually runs the operator watchlist; the milestone worktrees carry no watchlist and loud-skip (documented K002 state). The M055 merge gate therefore found what the intervening closeouts could not: 10 hit lines whose tracked text was landed 2026-11-19+ , after M058's last watchlist-bearing green scan (2026-11-16) — four `odessa_tool/crawl.py` comment/docstring lines plus one test module docstring carrying the M061 married-name mother-cell narration, three `scripts/m061_replay_census.py` docstring command lines, and two M063 bug-ticket prose lines (§63). All ten are replaced with the adjacent fixture pool's same-shape equivalents (`Quirlbach` for the father's married-name family, matching the constants the same test body already uses), the exported corpus file-label forms stay untouched per the recorded allowance, no guard or behavior changed, and the mutation check still bites.

Residue recorded by category (name-free, unconfirmed scope per the M059 boundary — operator confirmation owed before any further purge): two unwatchlisted recorded-wife surnames remain beside the M061 mother-cell narration in `odessa_tool/crawl.py` (the "maiden"/"other recorded wife" roles in those same comment blocks and the bug-ticket §63 rows around them). The per-clone pre-commit gate (`git config core.hooksPath .githooks`) is not enabled on this clone; enabling it per clone is the standing re-entry guard.

Verification: `scripts/scan_personal_data.py --tree` exit 1 before / exit 0 after; full offline suite re-run green on the remediated tree.

## 74. M062/S04 emigration census and closeout: the instrument, the recorded destination reference, the zero-birth-place check, the explorer/GEDCOM UAT results, and the owed operator replay (2026-11-22)

M062 made a children-row migration remark (`to Canada` / `nach Kaukasus`) a
first-class `emigration_destination` fact instead of a `birth_place` value,
rendered it in the review explorer and exported it as a GEDCOM 5.5.1 `EMIG`
event. This section is the milestone's closeout record: what the census
instrument measures, the roadmap's recorded distribution it compares
against, the UAT results already executed in this worktree, and the
**operator replay that is still owed** because this checkout carries no
corpus. Everything below is a class name, a count, a command or a fixed
reason string (INV-05: no person name, id, export filename or document
text).

### What the census measures

`scripts/m062_emigration_census.py` reads one replay's review export and
prints, counts only:

1. **Destination class distribution.** Every `emigration_destination`
   statement is classified through one documented map into the six classes
   the roadmap measured plus an `unmapped` bucket. It prints statement,
   person and document counts per class, the distinct wording count, and
   the derived/winner/undocumented statement counts. Raw destination
   wordings are read but never printed.
2. **The zero-`to <Destination>`-birth-place check.** Every `birth_place`
   value on every available surface is scanned for the migration marker:
   the review index's statements and derived facts, the people CSV's
   `birth_place` column and the GEDCOM `2 PLAC` values. The marker regex is
   word-bounded (`to`/`nach` + a word), so `Toronto`/`Nachod` never match.
   An absent CSV or GEDCOM surface prints `n/a` and is excluded from the
   total, never counted as clean.
3. **Replay provenance.** The cache-only runner's `--report-json` payload
   (or captured stdout) is read through the project's shared M064
   provenance instrument. `CLEAN` = exit 0, zero live requests, zero
   live-request log lines, zero cache misses; `DEGRADED` = completed with
   at least one served miss; `FAILED` = abort, live request, missing or
   inconsistent provenance.

**A DEGRADED or FAILED replay prints its miss count and suppresses every
measurement** (`null` in `--json`). A partial-corpus distribution would look
exactly like a corpus figure, so it is never printed as one — that is the
slice's verification contract, not an omission.

Exit codes: 0 CLEAN with every check held; 1 FAILED or a failed check; 2 bad
input; 3 DEGRADED.

### The recorded destination reference (roadmap measurement, not re-measured here)

The M062 roadmap's corpus survey measured ~159 shaped children-row remarks
across 39 documents. The census embeds that recorded distribution as an
informational reference (`MEASURED_CLASS_DISTRIBUTION`) and prints it, with
a per-class delta, beside a clean replay's counts — **reported, never
gated**, because a replay's population depends on its subject and request
budget:

| destination class | shaped rows (recorded) |
| --- | --- |
| America | 97 |
| Caucasus | 14 |
| Canada | 12 |
| USA | 11 |
| Siberia | 6 |
| Brazil | 5 |
| **six named classes, total** | **145** |

The roadmap's ~159 shaped-row total is larger than the 145 named by the
six classes, so up to 14 shaped rows fall outside the reviewed class
vocabulary; the census reports exactly those as `unmapped` rather than
guessing them into a class. The corpus shape the reference was measured on
is **39 documents, ~159 shaped children-row remarks**; a replay's own
population (people/documents the export covers) is printed in the report's
`index` line and must be recorded beside the census figures so a small
export is never read as a small prevalence.

```
expected_class_reference: America=97 Caucasus=14 Canada=12 USA=11 Siberia=6 Brazil=5 named_total=145 ...
```

### The zero-birth-place check: what is proven and what is owed

- **Proven offline over synthetic exports** (S03 UAT-06, gsd_uat_exec
  `4d3b1a83-4969-4eff-ae60-e44177c1415f`): driven through the real crawl
  orchestrator with only the network seams stubbed, a remark-only children
  row produces no `birth_place`/`birth_year` at model level, no statement
  value carries the remark, and no `2 PLAC to <Destination>` survives. The
  scan had emigration TYPE/NOTE and citation content to exclude, so it was
  not vacuous; a separate probe proved the pre-M062 positional read yields
  `birth_place='to Canada'` (the failure this milestone removes). The
  boundary row stating both a place and a remark keeps the birthplace and
  gains the EMIG departure place (S03 UAT-07).
- **Owed corpus-wide**: the census performs the same scan over a real
  replay's review index, people CSV and GEDCOM. Nothing in this checkout
  can stand in for that run.

### Explorer UAT results (S02, verdict PASS, 9/9 checks)

Executed in this worktree on 2026-11-22 (`62-02-ASSESSMENT.md`):

| check | mode | result | evidence |
| --- | --- | --- | --- |
| full offline suite | runtime | PASS | 3851 passed, 4 skipped, 1 xfailed (skip gates documented) |
| explorer emigration + statement batteries | runtime | PASS | 28 passed (`tests/test_review_explorer_emigration.py`, `tests/test_review_explorer_statements.py`) |
| docs/explorer battery | runtime | PASS | 7 passed (`tests/test_docs_review_explorer.py`) |
| served data path: the export carries the emigration fact and both claims | runtime | PASS | 5 named tests; index fact has `fact_id`/`stable_fact_id`, statements keep both claims with exactly one winner |
| correction through the shared verdict route | runtime | PASS | `POST /api/verdicts` on `<person>/emigration_destination`; `/api/open` reports it judged |
| browser: conflict fixture renders the section | browser | PASS | heading + verbatim Canada/Caucasus rows + per-row document links + one winner badge + `conflicting destinations` tooltip; bystander silent; screenshots in `.artifacts/browser/2026-11-22T15-06-*` |
| browser: correction surface reachable | browser | PASS | standard verdict controls present; correct→clear cycle left the page functional |
| render pins over the served shell | runtime | PASS | 8 pinned tests (row/column shape, data-driven winner, statement-derived disagree flag, silent without statements, no markup from data) |
| count surfacing | runtime | PASS | per-person statement list carries the rows; per-document DEBUG line stays numbers-only |

### GEDCOM UAT results (S03, verdict PASS, 9/9 checks)

Re-executed live in this worktree (`62-03-ASSESSMENT.md`, every row an
`gsd_uat_exec` evidence id):

| check | result | evidence |
| --- | --- | --- |
| EMIG block shape, single document | PASS | one `1 EMIG` / `2 TYPE Emigration to Canada` / `2 PLAC Wittenberg` / verbatim `2 NOTE` / `2 SOUR` with `3 PAGE` + `4 TEXT` |
| multi-document same destination | PASS | one event, two `2 SOUR`, one `2 NOTE` per distinct verbatim row |
| validator end to end | PASS | tracked `scripts/validate_gedcom.py` subprocess: exit 0, `ok=true`, `errors==[]`, zero `dangling_*`, `INDI=1`/`SOUR=2` |
| unchanged person byte-identity | PASS | byte-identical to the pre-change golden; no `EMIG` |
| unchanged beside an emigrant | PASS | mixed-export INDI block byte-identical to the standalone golden |
| no destination in birth places/fact values | PASS | zero `to`/`nach` wording in fact values outside EMIG and outside the citation subtree; non-vacuity proven |
| place AND remark on one row | PASS | birthplace kept (`Wittenberg`) and `2 TYPE Emigration to Canada` with `2 PLAC Wittenberg` |
| observability | PASS | one numbers-only `GEDCOM emigration events written: N` INFO line per written file, landing in `search_log_*.txt`; zero only at DEBUG |
| GEDCOM battery + full suite | PASS | 74 passed across the five GEDCOM files; full suite 3866 passed / 4 skipped / 1 xfailed; INV-05 tree scan 0 hits |

### Reproduce (name-free): the operator's two-step run

The census never touches the network; the operator's warm-cache replay is
the single network-touching step, and it writes its own provenance report:

```bash
# 1. cache-only replay (main checkout: warm .odessa_cache + reviewed corpus)
python3 scripts/reexport_cache_only.py \
    --given <given> --surname <surname> --contact <contact> \
    --output-dir odessa_results/M062_replay \
    --cache-dir .odessa_cache \
    --max-tree-search-depth 2 --max-generations 5 --max-requests 5000 \
    --on-miss empty404 \
    --report-json odessa_results/M062_replay/m062_replay_provenance.json

# 2. the census over that replay's own export
python3 scripts/m062_emigration_census.py \
    --export-dir odessa_results/M062_replay \
    --replay-json odessa_results/M062_replay/m062_replay_provenance.json \
    --write-json odessa_results/M062_replay/m062_census.json
```

Acceptance is the run's own verdict: `CLEAN` plus
`birth_place_leaks_zero=true` is the evidence. A `DEGRADED` run is recorded
with its miss count and gates nothing. A `CLEAN` run whose export has zero
emigration statements prints an explicit warning and is not evidence of a
zero-prevalence corpus.

### Owed operator step (explicit, not claimed as done)

**No fresh-replay census number is claimed here.** This worktree carries no
`.odessa_cache` and no `*_review.json`; `odessa_results/` holds only graph
CSVs and DOT files. The instrument is proven over synthetic exports
(a CLEAN run prints its distribution and `total=0` leak check; a DEGRADED
run prints `verdict=DEGRADED cache_misses=N` and suppresses every
measurement), and the roadmap's recorded distribution above is the only
corpus figure in this record. Record the operator run as a dated subsection
beside it — verdict, hit/miss/live counts, the per-class distribution with
its delta against the reference, the leak-check total with each measured
surface, and the population the export covers.

### Measured operator run (2026-11-23, main checkout, zero live requests)

The replay is cache-bound: the warm `.odessa_cache` was populated by the M060
closeout crawl, whose parameters are recorded in
`odessa_results/M060-S06-replay-evidence.json` — `--max-tree-search-depth 1
--max-generations 5 --max-requests 5000 --on-miss abort`. Running the same
request over the same corpus reproduces that hit set exactly, so the census
can be CLEAN with no network.

**First attempt, script defaults (control that the contract works).** With the
default depth/budget the replay asked for 5,033 URLs the cache never held:
`cache_hits=10321 cache_misses=5033 live_requests=0` -> `verdict=DEGRADED`,
exit 0, every measurement suppressed (`emigration: suppressed
(reason=replay-degraded)`). That is the instrument refusing to print a partial
corpus as a corpus figure, exactly as designed.

**Second attempt, cache-supported parameters -> CLEAN.**

```
replay: verdict=CLEAN cache_hits=7018 cache_misses=0 live_requests=0
        search_log_live_request_lines=0 runner_exit=0 source=report-json
index:  schema=2 people=4759 documents=393 relationships=13272
```

Distribution (statements / persons / documents):

| class | statements | persons | documents |
|---|---|---|---|
| America | 8 | 8 | 6 |
| Caucasus | 3 | 3 | 2 |
| Canada | 3 | 3 | 2 |
| USA | 0 | 0 | 0 |
| Siberia | 0 | 0 | 0 |
| Brazil | 0 | 0 | 0 |
| unmapped | 2 | 2 | 2 |

`emigration: statements=16 persons=16 documents=8 derived_facts=16
winner_statements=16 distinct_destinations=6 undocumented_statements=0`.

**Zero-birth-place check, all three surfaces measured:**

```
birth_place_leaks: review_statements=0 review_facts=0 people_csv=0 gedcom_plac=0 total=0
birth_place_leaks surfaces: review,people_csv,gedcom_plac
checks: birth_place_leaks_zero=true  all_checks_true=true
```

This is the corpus-wide half the worktree could only prove offline: no
`to <Destination>` string survives in a review statement, a derived fact, the
people CSV's `birth_place` column or a GEDCOM `2 PLAC` value.

**Population and reference delta (informational, never gated).** This replay
searches one subject, so INV-01's subject-relative extraction emits only the
remarks that touch that subject's own family sheets: **16 statements against
the roadmap's ~159 corpus-wide shaped rows** (`delta=-158`). The per-class
delta against the recorded reference prints beside it
(`America=-89 Caucasus=-11 Canada=-9 USA=-11 Siberia=-6 Brazil=-5 unmapped=2`).
The gap is a property of the replay's population, not of the extraction — the
roadmap count spans 39 documents across many subjects.

**Two follow-ups this measurement surfaced (not filed as defects):**

1. `unmapped=2` — two destination wordings fall outside
   `DESTINATION_CLASS_MAP`. The census reports them as a count precisely so
   they can be triaged; classify them (or accept them as out-of-class) before
   the next corpus census, otherwise the class table under-reports.
2. The CLEAN run's numbers are only reproducible with the cache-supported
   flags. A replay at any other depth/budget Siedkamp honestly report DEGRADED;
   it must never be recorded as a corpus figure.

**Artifacts (untracked, outside the repo).** `/tmp/m062_clean/` holds the
replay export, its provenance JSON and the census's own output;
`/tmp/m062_export/` holds the DEGRADED control run. Copy them into
`odessa_results/` if the operator wants them kept with the corpus.

### Verification for this slice (this worktree, 2026-11-22)

- `.venv/bin/pytest -q tests/test_m062_emigration_census.py` — 52 passed
  (49 at T01 + 3 T02 tests pinning the recorded reference distribution, its
  report line and its JSON payload).
- `.venv/bin/pytest -q tests/test_reexport_cache_only.py` — 14 passed (the
  runner payload the census reads, including the producer-side `degraded`
  flag).
- `.venv/bin/pytest -q --deselect
  tests/test_invariants.py::test_inv_05_no_real_personal_data_in_tracked_files`
  — **3922 passed, 4 skipped, 1 deselected, 1 xfailed, 0 failed** (95.5s).
  The four skips are the standing documented gates (optional graph extras
  absent, the live-network env gate unset, the exactly-one-export census
  gate, the operator-owed ground-truth corpus gate). The deselected INV-05
  node was classified separately: this worktree **does** carry the
  operator watchlist (35 rows), the node passes on its own (1 passed),
  and `python3 scripts/scan_personal_data.py --tree` reports **0 hit(s) —
  clean** (exit 0). There is no INV-05 red to classify; the deselect is
  the slice plan's explicit invocation, not a masking of a failure.
- `.venv/bin/pytest -q tests/test_docs_gedcom_scopes.py
  tests/test_docs_relationship_audit.py tests/test_docs_review_continuity.py
  tests/test_docs_review_explorer.py tests/test_docs_search_order.py` — 49
  passed (the doc/explorer regression batteries, unchanged by this
  section).

Evidence ids for those closeout runs (name-free): census battery
`c27a527a`, cache-only runner `82e0509c`, repo-wide suite `6d23f703`,
docs battery `389062dd`, INV-05 guard node `31053847`, tree scan
`424cebbd`.

## 75. Review-verdict migration on recrawl (M066/S03): the one append-only pass, the counts it prints, the unmatched residue, and the owed operator run

A review-verdict sidecar (`<base>_review_verdicts.jsonl`) is keyed by the
export's `fact_id`, and a re-crawl can renumber those ids even when the
underlying people and facts are unchanged. Since M066/S03 the crawl's
export leg repairs that **by default**, right after the review export is
written: `review_verdicts.migrate_verdicts` reads the latest record per
stored fact id, resolves each through the export's own three-tier order
(`stable_fact_id` -> drift-safe `fact_id` -> unique legacy `stable_key`),
and appends one record under the resolved current id **only when that id
differs from the stored one**. No existing line is rewritten, reordered
or deleted; the pass is idempotent, so a second run appends nothing. The
four `scripts/migrate_verdicts_*.py` / `scripts/reanchor_*` /
`scripts/backfill_*` entry points keep their own CLI contracts and write
shapes but delegate this one resolution-and-append rule, so there is no
second implementation to drift.

**The counts it prints.** One name-free INFO line per pass, numbers only
(no stable key, comment or name -- INV-05):

```
review_verdicts: migration checked=<n> appended=<n> skipped=<n> unmatched=<n> dry_run=false
```

- `checked` -- latest-per-fact-id records read from the sidecar.
- `appended` -- re-anchored lines this pass wrote (for a dry run, the
  count it *would* write; `dry_run=true` says which kind of pass ran).
- `skipped` -- records deliberately left alone: already under their
  resolved id, protected by a live record at least as new, superseded by
  a newer source for the same target, or not migratable at all (`cleared`
  tombstones and `missing` recall reports are never re-anchored).
- `unmatched` -- **the unattachable residue.**

**The residue rule.** `unmatched` is a judgment the resolver could not
name: the fact is gone from the current export, or every identity the
record carries is ambiguous (an identity naming more than one current
fact is never guessed -- INV-02). The residue is left exactly where it
is, reported by count only, and is **never back-filled from the shifted
index**; the reviewer resolves it by hand, or an older snapshot is used
via `scripts/backfill_verdicts_from_snapshot.py`. A malformed sidecar
line is skipped by the shared read path with a line-number-only warning
and is never rewritten.

**Dry run from the command line.** The same pass is exposed offline and
zero-request; the default is a dry run that prints the line above and
writes nothing, and `--apply` is required to append:

```bash
# dry run (default): report the counts, leave every byte alone
odessa-tool review-migrate --index odessa_results/<base>_review.json

# append the re-anchored records (append-only; the source lines stay)
odessa-tool review-migrate --index odessa_results/<base>_review.json --apply
```

`--sidecar` overrides the derived sibling path (the command then reports
on a sidecar that is not beside the index). Exit codes: 0 for a completed
dry or applied pass, 2 for an unreadable/corrupt index, an unwritable
sidecar, or the `--apply`/`--dry-run` conflict. The pipeline hook is
skipped entirely by `--no-verdict-migration`, which restores the
pre-M066 behaviour (the sidecar is untouched and only the offline
scripts re-anchor).

**Owed operator run (explicit, not claimed as done).** The worktree that
built this cannot reach the real (gitignored) corpus or the operator's
real sidecar -- MEM079, the same limitation recorded for every
corpus-dependent closeout in this ledger. The synthetic contract is
proven here; the real-sidecar run is owed to the operator at the main
checkout, and the dry run above is its first step:

1. Run the dry run against the real sidecar and read `checked`,
   `appended` and `unmatched`; `unmatched` is the number of judgments a
   human still has to resolve (the records stay put, so the explorer's
   stale rows are where to find them).
2. Run with `--apply`, then re-run the dry run and confirm
   `appended=0`, proving convergence on the real file.
3. Record the dated counts here, or in the milestone's own record, so the
   residue is carried forward as a number rather than re-discovered.

**Verification (this worktree, offline).** `.venv/bin/pytest -q
tests/test_review_migration.py` pins the migration contract, the
`review-migrate` dry-run/apply behaviour and this ledger entry, so the
repair contract cannot silently disappear;
`grep -q "verdict migration" docs/open_tasks.md` is the same guard from
the shell.

## 76. Review progress: the scoped finish line, the measured before-numbers and the repair command (M066/S04, 2026-11-22)

Review progress is one defined, scoped number rather than an
interpretation.  The definitions (D203, D212, R113):

- **States.** `open` (no verdict yet), `unsure` (seen, but blocked on a
  second source; counted separately and never judged), `correct` and
  `incorrect` (the judged polarity), and `cleared` (an undo tombstone,
  never a judgment of its own -- it retracts a verdict and returns the
  fact to open).  Judged = `correct + incorrect` only.
- **Default scope.** `blood-spouse-parents-closure`.  An unnamed progress
  request counts that GEDCOM export's population, not the whole-export
  corpus; the unscoped view is named `all-facts` in every payload, so no
  payload answers `scope: null` (D212).  The Facts and Verdict summary
  tabs share one export-type filter; the summary tab prints the scope it
  counted and adopts it for drill-downs.  The People list keeps its
  whole-index default and names that scope on every row.
- **Finish line.** `open + unsure = 0`.  Both progress payloads expose the
  sum as `finish_signal` with a `finished` boolean, so a closeout reads
  one scope's remaining obligation without a second interpretation.
  People-done uses the same rule: a person is done only when every fact
  touching them (person, marriage and relationship facts) is judged, and
  warnings are excluded entirely.
- **Warnings are a debug metric.** Never judged, never in a progress
  denominator, no unsure column (MEM126).  They create no obligation --
  that is what keeps a scope finishable.

**The measured before-numbers (the review recorded in D203, on the real
export at the milestone's start).**

- 527 reviewed facts = 1.7% of the 31,123-fact corpus, but 20.3% of the
  1,803 facts in the `blood-spouse-parents-closure` scope -- which is why
  the corpus is not the headline denominator.
- 16 of 165 people done in the closure scope.
- ~6.4 active review days remaining at 226 verdicts/day.
- Warnings 18.6% of facts, 0.2% judged -- a debug metric, not work.
- 196 of 723 correct verdicts no longer resolve against the current
  export: progress must be computed through the resolver, and the
  recrawl migration is what keeps the number honest.

These are the "before" numbers.  The post-S04 closeout number for the same
scope is the operator's next measurement (the Verdict summary tab, or one
`GET /api/progress` call) and is owed, not claimed here -- MEM079: this
worktree cannot reach the operator's corpus or sidecar.

**The repair command.**  When a recrawl renumbers fact ids, the export leg
migrates the sidecar automatically (one append-only, idempotent pass; the
name-free `review_verdicts: migration checked=<n> appended=<n>
skipped=<n> unmatched=<n> dry_run=false` line).  The same pass is
runnable offline, dry run first:

```bash
odessa-tool review-migrate --index odessa_results/<base>_review.json
odessa-tool review-migrate --index odessa_results/<base>_review.json --apply
```

`unmatched` is the residue a human resolves; the records stay put and
surface as stale rows in the explorer.  `--no-verdict-migration` rolls the
pipeline hook back.  The full residue rule and the owed operator run are
section 75's; this section records the progress-number context and points
at the same repair.

**Verification (this worktree, offline).** `tests/test_docs_review_explorer.py`
pins this section's vocabulary, the default scope name (read from
`review_explorer.DEFAULT_PROGRESS_SCOPE`, never hardcoded), the finish
line and the repair command, alongside `tests/test_review_finish_signal.py`'s
payload pins; `grep -q "blood-spouse-parents-closure" README.md` guards
the manual.

## 77. M067 repaired and closed out: the parent-insensitive identity key is retired and the floor is green at 751/751/0 (2026-11-23)

> History, kept in order below: the parent-insensitive key ("Parent-Insensitive
> Identity Key: Birth-Death Data Only") was merged unattended and reverted the
> same day in `f88db89` because it lost 9 reviewer-correct facts below the
> ground-truth floor. The branch `milestone/M067` was preserved for a proper
> repair, the repair was measured, and the final rule and closeout numbers sit
> at the end of this section.

**Why.** `tests/test_verdict_ground_truth_gate_real.py::
test_real_corpus_gate_pins_floor_and_baseline`, run against the operator
corpus, is red on the merged tree and green on the pre-change tree:

| tree | gate result |
|---|---|
| pre-M067 (`1d542da`) | PASS — floor green |
| merged main | FAIL — `correct_total=751 correct_found=742 correct_lost=9` |

The floor is absolute by contract: every fact the reviewer marked correct
must still be found by a zero-request replay. The birth/death-only key
recovered the 28 measured split clusters but lost 9 correct-marked facts
somewhere else, so the split gain traded against recall.

**Why it merged green anyway.** The gate is operator-corpus-gated: a
milestone worktree carries no `odessa_results/*_review.json` and no
`.odessa_cache`, so the node loud-skips there (M067's own S04 audit lists it
under "2× gitignored operator corpus"). The project prefs also skip the
milestone-validation unit, so no real-corpus check ran before the merge.

**Repair shape, when it is picked up.** Re-open from `milestone/M067`, and
make the real-corpus gate part of the slice's own proof rather than a
worktree skip: either run the repair against the operator corpus before
closeout, or add a harness that replays a *tracked, synthetic* corpus so the
floor check is not environment-gated. Acceptance is `correct_lost == 0` at
`correct_total = 751` with the split-regression battery still green; if the
two goals cannot both hold, the split fix must be narrowed (e.g. the
parent-cell-shift class only) until they do.

**State after the revert.** Main is green: 4055 passed, 2 skipped, 1 xfailed;
the INV-05 tree scan is clean; M062 and M066 remain delivered.

**Measured context for the repair (2026-11-23, same corpus, same flags).**
Two CLEAN zero-request replays of the operator corpus (tree search depth 1,
5 generations, 5000-request budget, `--on-miss abort`) — one on the pre-change
tree, one on `milestone/M067` — differ as follows, comparing the exact
`(identity key, field, value)` person-fact sets:

| | pre-change | M067 |
|---|---|---|
| identity keys | 3068 | 2935 |
| person-fact triples | 8714 | 8352 |
| triples lost | — | **404** |

The 404 losses are all *value* losses, not key churn: not one is the same
`(field, value)` reappearing under a shifted identity key. By field:
`birth_year` 171, `birth_place` 144, `sex` 44, `death_year` 26, `death_place`
19. Split by what happened to the node: 144 lost triples belong to names that
still exist in the new export (a fused node kept a different value for the
field), and 260 belong to names with no key in the new export at all.

So the failure shape is **fusion that discards a value**, not a crawl that
stopped finding people. That is the actionable direction for the repair: the
9 correct-marked losses sit inside this 404-triple delta, and the cheapest
narrowing is to refuse the parent-insensitive merge whenever the pair states
*different* values for a disambiguating vital (birth year/place, death
year/place, sex) while keeping the merge for the parent-cell-shift pairs whose
vitals agree — then re-run the gate at `correct_total = 751` and the split
battery together.

**S03/T01 measured result (2026-11-23, repaired tree, same flags).** The S02
conflict-refusing guard is present on the run tree. Measured against the
operator corpus/cache (`corpus_id 53621d352da2`), zero live requests, tree
depth 1, 5 generations, 5000-request budget:

| run shape | outcome | correct_total | found | lost |
|---|---|---|---|---|
| gate with the recorded flags (`--on-miss abort`) | **ABORT** — 7,042 cache hits, 1 miss | — | — | — |
| gate with `--on-miss empty404` (that one uncached search degrades to 404) | completes | 751 | 742 | **9** |
| replay without the sidecar seed (no recall re-seeding; 7,042 hits, 0 misses) | completes | 760 | 751 | **9** |

The abort is a cache-coverage gap, not a crawler failure: every document and
almost every search is cached, but the seeded replay re-issues one search for
a live missing-person recall that the warm cache does not hold. A replay
without the sidecar seed is CLEAN (7,042 hits, 0 misses), and it still loses
9 judged facts — so the loss is not caused by the miss.

The floor is **not green** on the repair. The seeded gate reproduces section
77's merged-tree numbers exactly (`correct_total=751 correct_found=742
correct_lost=9`), `incorrect_reported=1`, recalls `found=13 open_work=0
failed=0` (13 resolving live recalls), `unknown-facts=54` (sidecar drift, not
losses). Loss breakdown by field:

| field | lost |
|---|---|
| birth_year | 3 |
| birth_place | 2 |
| relationship/parent-child | 3 |
| marriage_place | 1 |

By kind/reason: person fact-missing 3, person person-absent 2, marriage
fact-missing 1, relationship fact-missing 3. These 9 are **not** the
"fusion keeps one side's vital" shape S02 refused: they include absent
persons and marriage/relationship edges, not only a conflicting person
vital. The S02 guard therefore did not recover the 9 correct-marked losses.

`tests/golden/ground_truth_baseline.json` was deliberately **not** raised:
it still pins the green pre-change baseline, because pinning these red
numbers would weaken the floor. Per the plan, the residual is reported here
and the proof stops rather than loosening the golden; recovering these 9 is
a named defect for a follow-up repair.

Runbook (names come from the reviewed index's own `subject`, never recorded
here): `python3 scripts/verdict_ground_truth_gate.py --index
odessa_results/<base>_review.json --given <subject-given> --surname
<subject-surname> --contact <placeholder> --output-dir <tmp> --cache-dir
.odessa_cache --max-tree-search-depth 1 --max-generations 5 --max-requests
5000 --on-miss abort`. The warm cache needs a live warming pass for the
recall-seeded search before this can be a clean operator run; until then the
gate's own tracked synthetic corpus remains the always-on half.

**S03/T01 repair (2026-11-23): the parent-insensitive merge is retired; the
floor is green at the recorded total.** The T01 recovery measured the
repaired tree at `correct_total=751 found=742 lost=9` and stopped rather
than loosening the golden. Diagnosis of the nine losses (all name-free
below) showed the conflict guard could not recover them: four were a
same-named pair whose *complete parent pairs* differed while their birth
data agreed, and five were the same shape behind an incomplete or
already-recorded parent cell. Merging those nodes dropped the second
family's reviewer-correct parent-child and marriage facts.

Decision D214 restores the pre-M067 parent-pair identity split: a stated
complete parent pair that differs from the recorded pair keeps the mention
on its own identity, even when birth data agrees; the parent-cell-shift
merge remains only for a shifted/blank cell that names an already-recorded
parent. The conflict guard's birth/death/place split is unchanged.

Measured on the operator corpus with the recorded flags (tree depth 1, 5
generations, 5000-request budget, `--on-miss abort`, zero live requests):

```
verdict-ground-truth gate: correct_total=751 correct_found=751 correct_lost=0
verdict-ground-truth gate: recalls_found=13 recalls_open_work=0 recalls_failed=0
```

**S03/T01 floor proof (2026-11-23): one name-free gate line, measured on the
repaired tree.** Same corpus digest as the golden (`corpus_id
53621d352da2`), same flags, zero live requests; the replay is a CLEAN
zero-miss replay of the warm cache:

```
corpus_id=53621d352da2  correct_total=751  correct_found=751  correct_lost=0  correct_not_evaluable=0  incorrect_reported=1  recalls_found=13  recalls_open_work=0  recalls_failed=0  recalls_total=13  loss_fields=none
```

**Independent re-measurement (2026-11-23, executor attempt 3, same tree and
flags).** The same battery was re-run in the milestone worktree with the
operator corpus linked in (the gitignored `odessa_results` / `.odessa_cache`
symlink the repo's `.gitignore` documents) and reproduced the pinned floor
exactly -- the CLI's own name-free report, zero live requests:

```
correct_total=751  correct_found=751  correct_lost=0  correct_not_evaluable=0  incorrect_reported=1
warnings_correct=11  warnings_incorrect=0  unknown_facts=54
recalls_total=13  recalls_found=13  recalls_open_work=0  recalls_failed=0
```

`pytest -q tests/test_verdict_ground_truth_gate_real.py` is **4 passed** on
that run (corpus id match, floor at zero loss, `correct_found >= 751`, recall
accounting), so the raised golden is reproducible rather than a one-off
reading.

**Harness note: this battery needs a raised `verification_timeout_ms`.** The
corpus-bearing replay takes **580-660 s** (measured: 660.79 s for the whole
four-test file), while the host verification gate's default per-command
budget is 120 s -- the gate then reports exit 124 on an honest green run
("Raise verification_timeout_ms if this command is expected to run longer").
The project preferences therefore set `verification_timeout_ms: 960000`; a
direct plumbing check (`runVerificationGate` with the resolved preferences
and a 130 s command) confirms the raised budget is actually applied. On a
tree that cannot see the corpus (a milestone worktree without the symlink, a
fresh clone) the node loud-SKIPs in ~1 s instead, so the skip is never
mistaken for a proof.

Residual judged-fact delta: **none** -- `correct_lost` is 0, so there is no
field breakdown to attribute. The run also measured `unknown_facts=54`
(review-sidecar drift: verdicts for fact ids this export lacks, not losses),
`warnings_correct=11` and `warnings_incorrect=0` (MEM126 warning semantics,
outside the fact floor). Those three are deliberately **not** pinned in the
golden: drift and warning counts are not part of the export's fact floor.

`tests/golden/ground_truth_baseline.json` is therefore **raised** from the
2026-11-04 baseline (`correct_found=141`, `recalls_total=31`) to this
measured run (`correct_found=751`, `correct_total=751`, `recalls_total=13`),
per section 32's rule that `correct_found` is a floor that may be raised
after a reviewed improvement and never lowered to green a red run. The
offline well-formedness pin duplicates the raised total (`>= 751`) so a
hand-edit that weakens the baseline fails even where the corpus is absent.

The tracked S01 corpora are now actually committed: their verdicts sidecars
were previously matched by the operator-corpus `*_review_verdicts.jsonl`
ignore rule and existed only as untracked files, so a fresh clone could not
run the always-on gate. `.gitignore` now makes an explicit exception for
`tests/fixtures/ground_truth/**/*_review_verdicts.jsonl`. The two batteries
that pinned the retired merge contract were replaced by
`tests/test_identity_parent_pair_floor.py`, which pins the sound rule at the
production seam.

**S03/T02 fact-set delta (2026-11-23, repaired tree, same flags).** The
floor being green is not the whole question: the repair must also get the
*pre-repair fact set* back, not merely the judged subset. A fresh
zero-request replay of the same reviewed corpus (tree depth 1, 5
generations, 5000-request budget, `--on-miss abort`, `corpus_id
53621d352da2`, 564 s, 0 live-request lines) wrote an export index that is
**byte-identical** (sha256 prefix `71a2f30439e9`) to the reviewed corpus's
own pre-repair export index -- the same hash the pre-repair main-tree
replay recorded. On this corpus the repaired tree's exact
`(identity key, field, value)` person-fact set therefore equals the
pre-repair set: **zero residual delta attributable to the identity key**,
not just zero lost judged facts.

The measured triple sets, name-free (the new
`scripts/measure_parent_suffix_fusion_risk.py --baseline-index <a>
--candidate-index <b>` diff mode; counts only):

| replay artifact | name keys | person-fact triples |
|---|---|---|
| pre-repair baseline, older cache (13:03) | 3068 | 8714 |
| parent-insensitive, older cache (13:10) | 2935 | 8352 |
| parent-insensitive, current cache (14:29) | 3054 | 8907 |
| repaired, current cache (this replay) | 3186 | 9269 |

**The documented 404-triple loss is gone.** Of the 404 baseline triples the
parent-insensitive tree dropped, **397 are present in the repaired
replay**. The 7 absent ones are absent from *both* current-cache trees (0
of them in the parent-insensitive current-cache replay), so they are not an
identity-key loss. Their field breakdown is `birth_year=4`, `birth_place=2`,
`death_year=1`; six are re-expressed under the same key and field (two
state the same year after extraction, four state a different value) and one
name key is absent from the export. The named mechanism is corpus growth
between the two measurements, not the repair: the reviewed replay's
document store grew 393 -> 588 documents and its crawl 4759 -> 5098 people
between the 13:03 baseline and the 13:53 reviewed re-export (warm-cache
search log 13:45). No number is left unattributed.

**Same-cache control (the identity key isolated).** Comparing the
parent-insensitive replay with the repaired replay on the *same* current
cache (both 588 documents, 0 live requests):

| direction | triples | by field |
|---|---|---|
| restored by the repair | **403** | birth_year 171, birth_place 146, sex 44, death_year 24, death_place 18 |
| parent-insensitive-only (fusion-created) | **41** | birth_year 18, birth_place 8, sex 6, death_year 5, death_place 4 |

390 of the 403 restored triples are from the documented 404-loss set, and
36 of the 41 parent-insensitive-only triples are from the documented
42-triple fusion-created set (none of the 41 exists in the pre-repair
baseline). The `403 - 41 = +362` net is the exact mirror of the documented
`404 - 42 = -362`, measured on a different cache state -- the repair
restores the same loss shape it removed rather than a different one.

**Fusion-risk census after the repair.** The census over the repaired
export reports 5098 people (5019 matchable), 244 parent-only pairs (239
parent-cell shifts), 65 parent-cell-shift clusters, and **5 no-birth-data
sibling pairs (10 people) still present as separate rows** -- the
wrongly-fused count is zero (a fused pair would no longer be two rows, so
the census could not count it). As a control, the same census over the
parent-insensitive export sees only 49 parent-only pairs (48 shifts), 3
parent-cell-shift clusters and 1 no-birth-data sibling pair: the fusion is
observable as the disappearance of the pairs, the exact direction the
repaired key restores.

Result: zero lost judged facts, zero residual fact-set delta attributable
to the identity key, and every count that differs from the older baseline
attributed above by field and mechanism.

**S04 closeout (2026-11-23): the final rule and the measured end-to-end gate.**
M067 is repaired, not reverted: the parent-insensitive identity key is retired
in favour of the D214 rule, and the section's opening revert is history rather
than the current state.

*The rule.* D214 restores the pre-M067 parent-pair identity split and nothing
wider. A same-named mention whose stated **complete** parent pair differs from
the pair already recorded keeps its own identity, even when birth data agrees.
A shifted or blank parent cell -- no pair, or a one-parent pair -- that names
an already-recorded parent still merges onto that one identity, so the
parent-cell-shift clusters resolve instead of duplicating. A stated vital that
conflicts with the record keeps its own split. No name similarity, edit
distance or phonetic key participates anywhere in the decision (INV-02).

*Measured real-corpus counts* (operator corpus `corpus_id 53621d352da2`, the
recorded flags: tree depth 1, 5 generations, 5000-request budget, `--on-miss
abort`, zero live requests, name-free):

```
correct_total=751  correct_found=751  correct_lost=0  correct_not_evaluable=0  incorrect_reported=1
recalls_found=13  recalls_open_work=0  recalls_failed=0  recalls_total=13
```

So the floor reads 751 found of 751 correct with zero lost, reproducing the
S03/T01 reading rather than a new one; the judged-fact delta remains none.

*Split and gate counts.* The split-regression battery is 47 passed / 1 xfailed
(the single `strict=False` xfail is the deliberate record that the S03
sibling-resolver was not delivered because D214 restored the parent-pair split
instead). The always-on tracked-corpus gate prints its own name-free floor
line: `ground-truth corpus synthetic-mustermann-fusion-drop-v1:
correct_total=5 found=5 lost=0 fields=none`.

*Suite and INV-05.* The full offline suite is green on the milestone
worktree's clean tracked tree at HEAD with no operator corpus or warm cache:
**4095 passed, 9 skipped, 2 xfailed** (repeated runs, 101.3-104.4 s) in the
delivered fresh-clone shape (six watchlist-gated nodes, the live-network
test, the export-dependent identity-defect node, and the real-corpus gate's
loud skip). With the operator watchlist supplied from its uncommitted home
-- the shape the operator machine actually runs -- the six watchlist-gated
nodes go live and the suite is **4101 passed, 3 skipped, 2 xfailed
(102.35 s)**, while the
explicit scan reports `tree scan: 0 hit(s) -- clean`. The watchlist copy was
then removed so the delivered worktree keeps its fresh-clone shape (scan
without operator state skips loudly, never silently passing).

*A note on the fresh-tree venue.* A bare `git archive` export is sufficient for
the split battery (47 passed / 1 xfailed, T01) but not for the whole suite: 7
tests are git-repo-bound (`git ls-files -s` for source revision, `git
check-ignore` for INV-05 output-dir assertions) and fail there with `fatal:
not a git repository` -- 4088 passed, 9 skipped, 2 xfailed otherwise. That is
an environment limit of an archive, not a behavioural red; the suite gate
belongs to a real git worktree, which is what the numbers above use.

No names, identifiers or document text appear in this closeout.

## 78. M068/S01 duplicate `stable_id` census instrument: the definitions, the recorded operator baseline, and the before/after discipline (2026-11-24)

M068's proof obligation is that a *node-only* parent-pair difference stops
minting a person while a genuine *statement* difference keeps its D214 split.
The before-count is D215's measured baseline. The instrument that reproduces
it from an export alone is `scripts/measure_duplicate_stable_id_census.py`
(S01/T01), pinned offline by `tests/test_measure_duplicate_stable_id_census.py`
(S01/T02) against a designed synthetic corpus. This section records the
definitions and the baseline so S04 can quote the before-numbers without a
crawl, a cache or a hard-coded constant.

**Definitions.** The report is name-free (counts and fixed bucket names only,
INV-05), offline (stdlib `csv` plus the pure identity derivation) and
deterministic (two runs over one export print identical bytes; row order
cannot change a count).

- **grouping key** -- the re-derived `stable_id`:
  `person_identity.identity_key(...).stable_id` over the exported
  `given_name`/`surname`/`birth_year`/`birth_place`/`death_year`/`death_place`
  cells. It is the full birth-death identity digest, derived from content
  only (never from a `P<n>` handle).
- **matchable** -- D-08: a row missing either name part is *unmatchable* and
  excluded from every cluster (two rows sharing only a surname are not one
  person). Such rows are still counted in `unmatchable_people`.
- **parent set** -- the `parent-child` edges of the relationships CSV
  (`person_a` is the parent), resolved to the parent's INV-02
  `(given, surname)` **name key**. Parent *names* are compared, never node
  ids: D215 compares parent statements, so two duplicate parent nodes carrying
  one name are one parent (INV-02 -- exact key, no edit distance, no phonetic
  key, no similarity score, ever). Spouse/sibling/self edges, blank endpoints
  and duplicate edges are dropped; an edge whose parent or child is absent, or
  whose parent is unmatchable, is counted in `unusable_relationship_edges`.
- **cluster** -- a `stable_id` group with two or more matchable rows. A group
  of one is not a cluster. `duplicate_nodes = sum(size)` and
  `excess_nodes = sum(size - 1)`, the latter being how many rows a merge
  would have to collapse.
- **attribution** -- every cluster lands in exactly one bucket, in this fixed
  precedence (exhaustive, so the buckets partition the clusters):
  `parent_set_missing` (any member has an empty parent set) >
  `parent_set_same` (all member parent sets equal, non-empty) >
  `parent_set_nested` (one non-empty set a strict subset of another) >
  `parent_set_different` (otherwise: all non-empty, differing and
  incomparable). `same` is the node-id-drift class S02 stops; `different` is
  the genuine statement difference S02 keeps split.

**Recorded operator baseline** (D215's rationale; name-free):

| counter | baseline |
| --- | --- |
| `duplicate_stable_id_clusters` | 263 |
| `excess_nodes` | 335 |
| `parent_set_different_clusters` | 150 |
| `parent_set_nested_clusters` | 39 |
| `parent_set_same_clusters` | 6 |
| `parent_set_missing_clusters` | 67 |

The four buckets sum to 262, one short of the recorded 263 clusters. The
baseline was recorded before the instrument fixed its precedence, so the
residual is **stated rather than reconciled** (the section 65 discipline): the
shipped precedence is exhaustive, so a re-run must print buckets that sum to
the cluster total, and S04's operator re-run replaces both figures. No
count is adjusted to make the arithmetic close here.

**Reproduce** (offline, read-only, writes nothing to disk):

```bash
python3 scripts/measure_duplicate_stable_id_census.py \
    --people <base>_people.csv \
    --relationships <base>_relationships.csv
```

The report is a fixed order -- `people`, `matchable_people`,
`unmatchable_people`, `distinct_stable_ids`,
`duplicate_stable_id_clusters`, `duplicate_nodes`, `excess_nodes`, then one
line per attribution bucket, then `unusable_relationship_edges`. `--json`
prints the same census as `asdict` + `sort_keys` (byte-identical across runs).
Exit 0 on a recorded census; exit 2 on unusable input (missing file, missing
required columns, or a missing argument) with diagnostics on stderr only, so
stdout stays the name-free report. Every count is derived from the export --
none is hard-coded.

**Before/after discipline.** These are S01 before-counts. S04 re-runs the
same command on the post-change export and records its own after-counts
beside them: acceptance is a measured drop in the duplicate-cluster count with
every remaining cluster attributed to a named mechanism, while the M067
same-name split census holds the statement-differing split count. Until such
a run exists no after-count is claimed, and these numbers stay the reference.

## 79. M068 closeout: the final rule and the floor/census contract (2026-11-24)

M068 moves the parent-pair identity comparison off node identity and onto
**statement** identity. This section records the final rule, the floor
contract that pins it offline, the census before/after discipline, the
first-hand numbers this worktree measured, and the operator steps still owed.
It supersedes nothing above: section 78 keeps the census definitions and the
recorded before-baseline, section 77 keeps the D214 repair history; section 79
is the rule those two measured.

**The rule.** Per parent cell, the comparison uses the canonical
(variant-folded) name plus the row-stated birth year/place *as the row states
it* -- and that statement pair is persisted on the child's parent edges at
record time, so it cannot drift when the parent node later merges. Two
consequences:

- A **node-only** difference -- same statements, different resolved node ids --
  mints no identity. The rejoin is refused and the crawl records the name-free
  `[parent-statement] action=refuse-mint reason=node-only` DEBUG line (S02).
  This is the class that used to duplicate one person as two nodes.
- A genuine **statement** difference still keeps the D214 split: a same-named
  mention whose stated complete parent pair differs from the pair already
  recorded keeps its own identity, even when its birth data agrees (the
  pre-M068 contract, untouched).

*S03 refinements.* The full-statement split suffix is keyed on a year-free
`statement-` token: `_statement_identity_suffix` hashes the sorted
`given|surname|birth_year|birth_place` statements and re-encodes the digest
into lowercase letters only, so `_canonical_identity_suffix`'s `_YEAR_RE`
can never misread the suffix as a birth year (the MEM1167 collision shape).
The token is internal and never exported. Two optional relaxations ship
behind flags and default on: the residual same-statement merge
(`--no-residual-same-statement-merge`) and the day-level birth tolerance
(`--no-day-level-birth-tolerance`). Each is refused on any concurrent-union
or fused-spouse marker -- those guards are unconditional, no flag relaxes
them, so a relaxation can never fold a pair whose merge would lose a judged
fact.

**Floor: `correct_lost == 0` at `correct_total == 751`.** The tracked golden
baseline (`tests/golden/ground_truth_baseline.json`, `corpus_id
53621d352da2`, `schema_version 1`) pins `correct_total=751`,
`correct_found=751`, `correct_lost=0`, `correct_not_evaluable=0`, and
`recalls_total=13 / recalls_found=13 / recalls_open_work=0 /
recalls_failed=0`. The `test_golden_baseline_is_well_formed_and_name_free`
node asserts `correct_lost == 0`, `correct_found >= 751`, and the
`correct_total == correct_found + correct_lost + correct_not_evaluable`
invariant -- so the floor is pinned **offline**, in a fresh clone, with no
operator corpus and no warm cache. The floor is held *behaviourally* by the
S02/S03 batteries (statement mint guard, record-time persistence, residual
merge, day-level tolerance) plus the D214 fallback battery: the node-only
refused-mint and the genuine statement-difference split are asserted
side-by-side, so the new refusal widens identity resolution without weakening
the split. Confirming the *live* corpus still reads 751/751/0 is an operator
re-run, owed below -- not claimed here.

**Census before/after: a measured drop, every remaining cluster attributed.**
The before-numbers are D215's recorded operator baseline (quoted from section
78, name-free): **263** duplicate `stable_id` clusters / **335** excess nodes,
attributed 150 `parent_set_different` / 39 `parent_set_nested` / 6
`parent_set_same` / 67 `parent_set_missing` (the four buckets sum one short of
263 because the baseline predates the instrument's exhaustive precedence;
section 78 states that rather than reconciling it). Acceptance for M068 is not
a target number but a **discipline**: the duplicate-cluster count falls by a
measured amount, and every remaining cluster is attributed to a named
mechanism -- the `parent_set_same` node-only drift class collapses (S02 stops
minting it), while `parent_set_different` (the genuine statement difference)
holds. That discipline is now executable offline: S04's
`test_census_reports_measured_drop_of_node_only_class_and_holds_difference`
puts one cluster of each class side by side and asserts the before state
(2 clusters / 2 excess, `same=1`, `different=1`), then the after state with the
node-only cluster collapsed to the residual same-statement merge shape
(1 cluster / 1 excess, `same=0`, `different=1`), and that the measured drop
equals the before `parent_set_same` count for both cluster and excess counts --
so every unit of the drop is tied to the named mechanism and the
statement-differing split is held, not silently dropped. The M067 same-name
split census (`scripts/measure_parent_suffix_fusion_risk.py`) keeps holding
the statement-differing split count, unchanged by S03 because the
`statement-` suffix is internal and never reaches the export. The real
after-counts are owed to the operator re-run; until it exists no after-count
is claimed and section 78's figures stay the reference.

**First-hand numbers measured in this worktree** (no operator corpus, no warm
cache, zero live requests):

| surface | reading |
| --- | --- |
| golden floor (tracked baseline) | `correct_total=751 correct_found=751 correct_lost=0` |
| tracked corpus `synthetic-mustermann-baseline-v1` | `correct_total=4 found=4 lost=0 fields=none` |
| tracked corpus `synthetic-mustermann-fusion-drop-v1` | `correct_total=5 found=5 lost=0 fields=none` |
| census battery designed corpus | 16 people, 5 clusters (one per attribution shape) |
| census before/after discipline | before `clusters=2 excess=2 same=1 different=1` -> after `clusters=1 excess=1 same=0 different=1` |

The two tracked-corpus lines are produced by the production gate path
(`python3 -m scripts.verdict_ground_truth_gate --tracked-corpus ...`) in a
fresh clone, which is what makes the floor check environment-free rather than
operator-gated. The census numbers are the designed synthetic battery, not an
operator export.

**Owed operator steps** (the only work this worktree cannot do; both are
zero-live-request and must run on the machine holding the gitignored corpus
and warm cache):

1. Re-run the real-corpus floor gate:
   `python3 -m pytest "tests/test_verdict_ground_truth_gate_real.py::test_real_corpus_gate_pins_floor_and_baseline" -q`
   (it loud-skips here). Acceptance: it still reads 751/751/0 -- i.e.
   `correct_lost == 0` at `correct_total == 751`.
2. Re-run the census instrument on the post-change export, quoting section
   78's before-counts beside the fresh after-counts:
   `python3 scripts/measure_duplicate_stable_id_census.py --people <base>_people.csv --relationships <base>_relationships.csv`
   Acceptance: the shipped exhaustive precedence makes the four buckets sum to
   the cluster total, the duplicate-cluster count dropped, and every remaining
   cluster is attributed.

No names, places, person ids, document URLs or timestamps appear in this
closeout; the owed steps name commands and placeholders only.

## 80. Duplicate spouse node doubles the marriage edge in the review explorer (2026-11-24)

A husband can appear "married twice" in the review explorer when his wife is
emitted as two person nodes that share one `stable_id` and identical birth
facts, each node carrying its own marriage edge back to the husband. The two
marriage facts share the same `stable_fact_id` (same couple, same year, same
place) -- it is one real marriage recorded twice, not two marriages.

**Trigger.** The source names the wife under two different spellings across
the two lines that mention her:

- a full spouse row (the husband's own family-sheet `wife:` line) carrying the
  wife's maiden surname plus a complete birth date/place; and
- a children-list marriage remark on the husband's row in his parents' sheet,
  shaped `m. <different given name> (<maiden surname>)`, carrying no birth
  data.

The remark-only mention resolves to the same stable identity as the full
spouse row (the parenthetical surname hint folds the two spellings together),
so both copies land on one `stable_id` with one set of birth facts -- yet the
same-name identity layer keeps them as two nodes instead of merging them. The
second node is suffixed with the "Identity kept distinct ... verify this
split is correct" note (`get_or_create_person`, `graph.py`), and carries
`generation=null`, `linked_gedcom=false`. Each node then records its own
marriage edge, so the explorer shows the husband married to the same woman
twice.

**Why it should not split.** The two copies carry identical birth data, which
is the condition under which the same-name merge path should collapse them
(the `parent_set_same` / node-only drift class of section 78). The split fired
anyway. The same mechanism that correctly splits two same-named *siblings*
with different birth dates (the infant-death / name-reuse case) is firing
spuriously on a single wife whose two mentions differ only in given-name
spelling, not in any disambiguating vital.

**Not covered by M068.** Section 79's statement-identity comparison is scoped
to *parent* cells; it does not touch the spouse-emission path, so the spouse
duplication survives it. This is a distinct, still-open path.

**Scope gap.** The wife is an affinal (non-blood) relative, so she falls
outside the blood-relative same-name split review
(`odessa_results/*_same_name_split_review.md`), which is why that report did
not flag it. The duplicate-`stable_id` census (section 78) counts the two
nodes, but this ticket is about the *doubled marriage edge* surface, which the
census does not isolate.

**To reproduce.** Load the latest review export, find a husband whose
`marriages` list contains two entries whose two spouse nodes share one
`stable_id`, and confirm both marriage facts carry the same `stable_fact_id`.
Then cross-check the two source lines (spouse row vs `m.` remark) that produced
the two mentions.

**Likely fix locus.** The spouse-emission path should reconcile the
remark-only `m. <name> (<surname>)` mention against the sheet's own spouse row
before minting a second node, or the same-name merge gate should collapse an
agreeing-birth pair that differs only in given-name spelling. Neither the
duplicate-node count nor the doubled edge is asserted by any current test; the
fix needs a battery that pins "one spouse mention + one remark mention with
the same surname hint => one node, one marriage edge".

### M070/S04 record -- the doubled marriage edge is reconciled before minting (2026-11-26)

A spouse mention now reopens the subject's already-recorded spouse when
exactly one recorded spouse carries the same canonical name key and the
mention's own birth data is EXACTLY equal to that spouse's (same year, same
normalized place). The reconciliation runs on the person-fact, spouse-
candidate, parent-cell, child-cell and marriage paths, before
`get_or_create_person`, so one wife named under two source spellings keeps one
node and one marriage edge. Two same-named recorded spouses (a real serial-
marriage shape), a data-less mention and a within-tolerance-but-different year
all keep the ordinary route; the ledger line is
`[spouse-reconcile] action=reuse-recorded-spouse`. Pinned by
`tests/test_spouse_emission_correctness.py` (including a non-vacuity run with
the guard disabled that reproduces the two-node defect).

**Operator note (owed).** The real-corpus verdict-ground-truth gate was
already red on the main line before this milestone (7 correct facts lost on
the reviewed corpus). The death-place split (M070/S02) adds one intended
re-binding: a marriage fact recorded on a now-split fused identity resolves
to the new identity, so the golden's old fact id reads `fact-missing`. The
golden baseline is an operator-maintained file and was deliberately NOT
regenerated here; the next reviewed session should review the 8 losses and
update `tests/golden/ground_truth_baseline.json` only if the split is
approved as an improvement.

## 81. Backlog (bug): same-name day/month birth disagreement keeps distinct stable ids (2026-11-24)

Two same-named children whose records state the **same year and the same
place** but a different day/month remain two nodes that the duplicate-merge
pass refuses to collapse. They are merge-compatible under
`day_level_birth_tolerance` (same year, same normalized place), but the merge
decision requires a full year+month+day match when no shared-parent or
union-halves link vouches for the pair, so the pair stays split. The measured
shape is a handful of pairs on the reviewed replay; each pair is a same-year
day/month disagreement (a few weeks to a few months apart) with matching
parent name keys.

**Correction (2026-12-04).** The original wording said these pairs "never
share an id" because "the content key is derived from the full stated birth
date". That is wrong against the code: `person_stable_id`
(`odessa_tool/person_identity.py`, `PersonIdentityKey.payload`) joins the
INV-02 name key, birth YEAR, birth place, death YEAR and death place —
`canonical_identity_datum` runs every date field through `_extract_year`,
which keeps one 3-4 digit year and discards day/month. Two same-named records
with the same year and place therefore ALREADY share a `stable_id` and land in
the same duplicate cluster. The split is enforced a layer above the id, in
`_identity_evidence` (`odessa_tool/graph.py`): `_full_date_equal` requires
year AND month AND day, and the terminal gate
`full_date_equal or shared_parent or union` returns no merge for a
same-year/different-day pair that has no shared parent name key and no
union-halves link. `day_level_birth_tolerance` (default True in the merge
path) relaxes `_birth_data_compatible` to year-only but does not feed
`_full_date_equal`, so it never collapses this shape on its own. The options
below are unchanged; option 2's "add a second key" is more precisely "relax
the exact-content link's date comparison for this class".

**Why it is not covered by M069/S01.** The same-content merge licence keys on
`person_stable_id`, and these pairs DO share that id (it is year-only — see
the correction above); the gate they fail is the full-date comparison in
`_identity_evidence` (`_full_date_equal`). Folding them in would mean
comparing a second, weaker key -- name + stated year + normalized place,
deliberately ignoring the day/month -- which is a policy decision about when
a stated date difference is transcription noise and when it is two people.
That decision is not implied by the exact-content rule and must not be
smuggled in through it.

**Policy question.** Should a same-named pair with identical stated year and
place and a within-threshold day/month difference collapse to one identity,
keeping the losing date as a reviewable non-winning statement? The risk is
the legitimate same-year name-reuse shape (an infant and a later child in the
same year), which is why the current identity key keeps the full date.

**Options, for the operator to choose.**

1. **Leave as-is.** Keep distinct content ids; the duplicate-merge pass still
   decides the pair on its other evidence (parent names, family structure,
   markers). The pair stays visible to review but is not counted as a
   duplicate cluster. No code change.
2. **Reconcile-only same-year key.** Add a second key used exclusively by the
   post-crawl duplicate merge: `(canonical name, extracted birth year,
   normalized birth place)` equality with compatible parent name keys,
   merging the pair and preserving the losing day/month as a statement with
   an INV-03 note. `person_stable_id` is deliberately not changed, so
   cross-crawl verdict bindings stay stable.
3. **Same-year family-slice variant.** Extend the M069/S01 licence to a
   same-year/same-place variant behind its own flag, reusing the same
   unconditional marker guards (concurrent union, fused spouse,
   death-before-family) and the same family-slice shapes.

**Acceptance for option 2 or 3.** A synthetic pair with the same name, year
and place, a differing day/month and equal parent name keys merges to one
node; the losing date remains a non-winning statement with a note; a different
year or a differing place still refuses; the concurrent-union and fused-spouse
markers still refuse; the duplicate census attributes the drop; the reviewed
floor gate loses no judged fact; the full offline suite stays green.

**Scope.** Do not fold this into M069/S01: that rule rests on exact content
identity. This item stays open until the policy above is chosen. No names,
places or person ids are recorded here; reproduce by pairing same-`stable_id`
census output with the review statements' stated birth dates.

## 82. M069/S03 closeout: the father/son spouse-collision census before (1 of 75) and after (0 on the post-guard shape), the green floor battery, and the owed CLEAN cache-only replay (2026-11-25)

M069 answers one collision: a marriage register row whose groom resolves by
name-only matching to the father of the man the same bride is already
recorded married to, so one register event is replayed as a second marriage
into the previous generation. S01 added the census counter that makes the
shape visible, S02 added the withhold guard, and S03 runs the floor battery
and records the measurement pair. This section is the closeout record:
the instrument, the before-number, the fixture-battery after-count, the
battery result, and the **live after-number that is still owed** because
this worktree carries no corpus. Everything below is a class name, a count,
a fixed reason string or a command (INV-05: no person name, id, export
filename or document text).

### The instrument

Counter 17 `father_son_spouse_collisions` in
`scripts/report_identity_defects.py` is a name-free, offline, read-only
census over the review export's `marriages` block (counter 15 in the M069
plan text; 15/16 were already taken when S01 landed, so the docstring number
is 17). Its population is every person with two or more recorded marriages
(two or more distinct partners). Each member lands in exactly one bucket in
a fixed precedence order:

| bucket | meaning |
| --- | --- |
| `would_withhold` | some partner pair shares one usable surname, the two partners are ancestor/descendant, and their two stated marriage years are within one (`_MAX_FATHER_SON_YEAR_DELTA = 1`) |
| `missing_year` | the shape holds but one of the two deciding years is absent |
| `serial_remarriage` | same-surname ancestor/descendant grooms more than one year apart: a legitimate second marriage into the family |
| `not_ancestor_related` | same-surname partners with no recorded generation relation |
| `different_surname` | no partner pair shares a usable surname |

`would_withhold` plus the four printed refusals always equals the printed
population, so a zero is explained rather than asserted. The printed line is
`father_son_spouse_collisions <n> of <population> brides` followed by
`father_son_spouse_refusals:` listing the four buckets in that order. The
counter is pinned by the battery in `tests/test_report_identity_defects.py`
(window boundary, each bucket, population partition + reconcile, export
fixture, cycle tolerance, name-free output, two-run byte identity).

The guard itself (S02) is `PersonGraph.spouse_generation_conflict` behind one
crawl helper queried in both orientations, gating both spouse-recording loops
so the mirror loop cannot re-create the withheld edge. It withholds only the
edge: every person node survives with an INV-03 note naming the refused pair,
and one name-free INFO ledger line `[spouse-generation] action=withhold`
(person ids only) is logged per refusal. `--no-spouse-generation-conflict`
(`CrawlConfig.spouse_generation_conflict_guard=False`) is the field rollback.

### The before-number (live export, measured S01)

```
father_son_spouse_collisions 1 of 75 brides
father_son_spouse_refusals: missing_year=0 serial_remarriage=0 not_ancestor_related=33 different_surname=41
```

`1 + 0 + 0 + 33 + 41 = 75` reconciles exactly. Command:

```bash
ODESSA_CENSUS_EXPORT_NOTE=suppress \
    python3 scripts/report_identity_defects.py --directory odessa_results
```

This is a live operator export measured before the guard existed; it is the
before arm of the pair, and it is the only corpus number in this record.

### The synthetic after-count (fixture battery, this worktree)

The guard's mechanism is reproducible offline on the census's own five-bucket
export fixture. The S02 guard withholds the father's union, so the bride keeps
only the standing son's marriage; reproducing that on the fixture (drop the
father/bride row from the review index's `marriages` block) prints:

```
father_son_spouse_collisions 0 of 4 brides
father_son_spouse_refusals: missing_year=1 serial_remarriage=1 not_ancestor_related=1 different_surname=1
```

`0 + 4 = 4` reconciles, the four other buckets are untouched, and the
population moves 5 -> 4 because the withheld subject now has one recorded
partner (the population is "two or more marriages", so a subject whose only
second marriage was the phantom union leaves it). That population movement
is the guard's expected arithmetic, not a counter defect. Pinned by
`tests/test_report_identity_defects.py::test_father_son_spouse_collision_after_the_withheld_union_reports_zero`
(15 passed for the father/son band; 146 deselected). The fixture count is
**0**, and that is all this worktree can honestly claim: it is a shape proof,
not a corpus measurement.

### The floor battery (S03/T01, green)

Every file the guard and counter touch, run offline and file-scoped because
the tree-wide `pytest` invocation is a documented hang in this environment
(69-CONTINUE.md):

| battery | result |
| --- | --- |
| the plan's verify files (`test_graph`, `test_crawl_budget`, `test_report_identity_defects`, `test_invariants`) | 288 passed, 3 skipped at T01; 289 passed, 3 skipped after T02 added the post-guard after-count test |
| spouse/marriage guard files (13 files: fused-spouse split, same-name spouse consistency/contamination, spouse-edge reassignment, marriage identity/sheet/death-conflict, parent+spouse identity, register relationship identity, non-Bessarabian spouse, spouse death remark, sanity) | 125 passed |
| identity files (13 files: cross-document row, death-only/death-event split, exact suffix, mint guard, parent-pair floor, split/rejoin, person identity, measure-person identity, fact provenance, crawl identity conflict/cross-document row/cycle) | 149 passed |
| census files (10 files: kinship, M061/M062/M064 replay censuses, non-Bessarabian yield, death-before-family, duplicate stable id, marriage-death conflicts, death-only split, cache-only replay proof) | 206 passed, 1 skipped |
| marriage-guard callers (11 files: candidate application, death-data identity signal, review recall/replay/verdict regressions, same-name parent-child split, register death kind, agreeing-suffix rejoin, sanity, crawl generations, grandparent subject) | 157 passed |
| focused counter band (`-k father_son_spouse_collision`) | 14 passed then 15 with the after-count test |
| focused guard band (`-k spouse_generation`) | 16 passed |

Every skip is a loud operator-state guard (`pytest.skip` with a message:
no single review export in `odessa_results/`, no operator INV-05 watchlist),
never a silent pass. No test in the selected battery opens a socket; the
networked live test is not selected. The S02 guard and S01 counter therefore
regress nothing in the spouse/marriage, identity, census or crawl-budget
surface.

### Owed operator step (explicit, not claimed as done)

**No live after-number is claimed.** This worktree has no `.odessa_cache` and
`odessa_results/` holds only 46 graph side files (kinship CSVs/DOTs) -- no
single review export, no provenance sidecar -- so the corpus-bound census
tests loud-skip and the replay cannot run here. The M062-pattern acceptance
is the operator's cache-only replay on the warm host, where the after-number
and a `CLEAN` provenance come from one run:

```bash
# 1. cache-only replay (main checkout: warm .odessa_cache + reviewed corpus).
#    Use the SAME --max-tree-search-depth the before-export's log recorded.
python3 scripts/reexport_cache_only.py \
    --given <given> --surname <surname> --contact <contact> \
    --output-dir odessa_results/M069_replay \
    --cache-dir .odessa_cache \
    --max-tree-search-depth <baseline depth> --max-generations 5 --max-requests 5000 \
    --on-miss empty404 \
    --report-json odessa_results/M069_replay/m069_replay_provenance.json

# 2. the census over that replay's own export
ODESSA_CENSUS_EXPORT_NOTE=suppress \
    python3 scripts/report_identity_defects.py --directory odessa_results/M069_replay
```

Acceptance is the pair of printed verdicts, not a remembered number:

1. **Provenance `CLEAN`** -- the runner's own `--report-json`: exit 0,
   `cache_misses=0`, `live_requests=0`, `search_log_live_request_lines=0`
   (the M062 definition). A `DEGRADED` run prints `degraded=true` and its miss
   count; it gates nothing and its census figures are not an after-number.
2. **`father_son_spouse_collisions 0 of <population> brides`** with
   `would_withhold + refusals == population`. The slice demo expects
   `0 of 75`; record the population the replay actually prints rather than
   assuming 75 -- if the withheld union was that subject's only second
   marriage, the population prints 74, exactly as the fixture's 5 -> 4 shows.
   The gated quantity is the **0**, not the denominator.

Known runner limitation, recorded so the operator does not run two identical
arms and call it an A/B: `scripts/reexport_cache_only.py` forwards the M061
and M057 rollback switches but **not** `--no-spouse-generation-conflict`. A
controlled single-engine before/after therefore needs either two direct
`odessa-tool` runs (one with that flag) or a one-line addition to
`_build_cli_argv` plus its pin test. The pair recorded above does not need
one: the before arm is the S01 live export measured pre-guard.

Also record beside the numbers: the run's cache hit/miss counts, the export's
people/relationship row counts and whether it carries a review index, and --
if any `[spouse-generation] action=withhold` line appears -- its count (ids
only; never paste the line's person ids into this file).

### The operator run (executed 2026-11-25): CLEAN provenance, after-number 1 of 73 -- NOT retired

The owed cache-only replay was executed on the main checkout (warm
`.odessa_cache` and the reviewed corpus both present). Provenance is CLEAN,
so the census figures below are a valid after-number measurement -- and they
do **not** retire the collision:

1. **Provenance CLEAN.** The runner's `--report-json` records exit 0,
   `cache_hits=7574`, `cache_misses=0`, `live_requests=0`,
   `search_log_live_request_lines=0`, `degraded=false`, `aborted=false`.
   Crawl summary: 4767 people, 13220 relationships, 0 requests used (7574
   served from cache); the replay export carries a review index (405 stored
   documents).

2. **The after-count is 1, not 0.** The census over the replay prints

   ```
   father_son_spouse_collisions 1 of 73 brides
   father_son_spouse_refusals: missing_year=0 serial_remarriage=0 not_ancestor_related=31 different_surname=41
   death_fact_birth_mismatch: 76
   ```

   `1 + 0 + 0 + 31 + 41 = 73` reconciles. The population moved 75 -> 73, but
   the single `would_withhold` subject is still the milestone's own
   father/son pair: a bride recorded married to two generations of one
   surname, the two marriages dated three days apart. The gated quantity is
   the **0**; the printed count is **1**, so the collision is not retired.

3. **The guard fired once, on a different pair.** The replay's search log
   carries exactly one `[spouse-generation] action=withhold` line (reason
   `same-surname-grooms-one-generation-apart`). That withhold is a *second*
   same-surname ancestor/descendant pair in a different family line -- a
   real collision the guard did catch -- not the primary pair this milestone
   was opened for. The primary pair's phantom marriage fact remains in the
   review index's `marriages` block, sourced from a MARR register the run
   logs as `refusal=no-parser-registered`, and no `[spouse-generation]`
   withhold line corresponds to it. The marriage fact therefore enters the
   marriages block through a path that neither produces a spouse edge nor
   consults the guard, while the parent-child edge the guard's
   ancestor/descendant check needs is finalized only later in the crawl.

**Status: the after-number is 1, not 0 -- M069's "retired" success criterion
is not met on the real corpus.** This is an observed failure, not a missing
measurement. The milestone needs a remediation slice that (a) diagnoses why
the phantom marriage fact is recorded without the guard consulting the
ancestor/descendant signal, and (b) pins the primary pair's withhold as a
regression test. The runner limitation above
(`--no-spouse-generation-conflict` not forwarded) is unchanged and does not
affect this measurement: the after arm runs the guard ON, which is the
default.

### The fix and the re-run (S04, 2026-11-25): after-count 0 of 72

The record-time guard asks ancestor/descendant before the crawl has finished
resolving pair-specific identities, so the primary collision's parent edge is
not yet in the graph and the phantom marriage fact escapes it. S04 adds a
post-crawl pass (`PersonGraph.withhold_spouse_generation_collisions`) that
re-runs the same predicate over the finished parent-child graph and removes
the surviving phantom marriage -- one name-free INFO ledger line, INV-03
notes on the three records, both person nodes stay. Re-run on the same warm
cache:

1. **Provenance CLEAN.** exit 0, `cache_hits=7574`, `cache_misses=0`,
   `live_requests=0`, `search_log_live_request_lines=0`, `degraded=false`.

2. **The after-count is 0.** The census over the fixed replay prints

   ```
   father_son_spouse_collisions 0 of 72 brides
   father_son_spouse_refusals: missing_year=0 serial_remarriage=0 not_ancestor_related=31 different_surname=41
   ```

   `0 + 0 + 0 + 31 + 41 = 72` reconciles. The population moved 73 -> 72: the
   withheld subject now has one recorded partner and left the "two or more
   marriages" population.

3. **Two withhold lines, one per collision.** The replay log carries the
   record-time withhold for the second family line plus the post-crawl
   withhold for the primary pair (the bride, the father and the standing
   son, in that role order). The phantom marriage is gone from the review
   index's `marriages` block; both groom nodes and the bride stay.

The regression is pinned by
`tests/test_graph.py::test_withhold_spouse_generation_collisions_removes_the_phantom_marriage`
(phantom marriage removed, correct marriage kept, both nodes survive) and
`test_withhold_spouse_generation_collisions_rolls_back_with_the_guard_flag`
(`--no-spouse-generation-conflict` restores the pre-M069 export). The floor
battery is green (294 passed / 0 skipped on the plan's four files; broader
spouse/identity/census groups 122 passed).


## 83. INV-05 history name census: the whole-reachable-history name baseline, the corpus cross-check, and the removal-list inputs (2026-11-26)

`scripts/history_name_census.py` (new, tracked on `wip/inv05-history-census`,
read-only, name-free by construction; `--corpus`/`--watchlist` are required
CLI arguments with no committed defaults because the operator corpus filename
is itself a real identifier) sweeps every blob reachable from all refs and
cross-checks names against the operator corpus. Outputs live UNTRACKED in
the census checkout's `.gsd/` (`inv05_history_census.md` + `.jsonl`
sidecar); both carry real names and must never be committed. The sidecar is
the input for the eventual rewrite tooling.

This section is name-free; family identities resolve only through the
operator watchlist (same discipline as section 10).

Method: watchlist passes delegate to `scan_personal_data.scan_text` so
gate-token hits reconcile exactly with `--history` (verified: **8,923**
hits on the census blob set, equal to the gate's count today, which is
**red** -- exit 1, same 8,923 blob hits plus **1 structural assertion
failure: configured remotes exist**, which breaks the R002 assumption the
`--history` gate asserts). Distinctive corpus surnames match as whole words
AND as underscore-joined forms (closing the section-569 blind spot);
watchlist-bigram-partner surnames, pooled/allowlisted surnames, D-17
triage-call-3 common tokens, and given-dominant tokens (>= 15 people as a
given, ratio >= 3) are pair-only (never bare unigrams); row-shaped names
reuse the scanner's audited row regexes; corpus-shaped payload blobs
(review JSON / people CSV / GED) yield exact person-id extractions.

Measured (2026-11-26, from the census worktree; fingerprint before/after
held, so no snapshot committed mid-sweep):

- dirty blobs **1,579** of 2,246 decoded blobs across **20** refs; every
  ref carries some (checkpoints/stash carry the corpus payload, `main`'s
  line carries only non-payload tracked-file matches);
- corpus people present in reachable history: **5,232 / 5,240** (8 clean --
  the newest corpus additions, absent from the history payload snapshot of
  2026-11-17);
- distinct row-shaped names in history: **31,603**;
- net-new surnames (uni-directive candidates, NOT yet watchlisted): **667**,
  top tiers are real corpus families with hundreds of members each; bare-
  unigram proposals need human word-collision review (one short
  lower-cased-word surname collision is called out in the report); full
  proposals with hit counts and blob lists are in the report (B.2);
- commit-message scan found net-new name pairs in **4** reachable commit
  messages (a subject-name pair, a non-Bessarabian family-name mention);
- unreachable residue (`--all-objects` minus reachable): **7,345** blob
  objects with **69** gate hits + **7,345-corpus-pass hits** documented
  report-only (pre-rewrite relics plus gc-pending payload; pruned at the
  next sweep);
- the configured bare origin (created 2026-11-25) carries **1,070** of the
  1,579 dirty blobs on its `main` line -- the corpus payload itself is NOT
  among them, but ~1,050 tracked-file reintroduction blobs are;
- introducing-commit attribution: the corpus payload entered via the
  2026-11-17/2026-11-20 auto-recovery and exec-temp snapshot commits
  (top offenders `745fe72`, `015e0ed0`); the tracked-file reintroductions
  via the 2026-09/2026-11 feature commits (M058-type, since cleaned in
  tree -- history blobs remain reachable from all lines).

Follow-ups owned here (in dependency order): (1) decide removal granularity
-- blob-level purge for payload paths + token replacement for tracked-file
reintroductions, mirroring T03/T05; (2) extend the operator watchlist from
the report's uni/bi proposals (directive order stays load-bearing); (3)
resolve the `--history` remote assertion failure (R002: the bare origin's
line needs its own rewrite + a consented force-push, or origin removal);
(4) M059's rewrite work consumes the sidecar; (5) re-run
`history_name_census.py` post-rewrite for verification (its watchlist pass
reconciles with `--history` byte-exactly by construction).


### T03: the fresh CLEAN re-run and the end-to-end regression pin (2026-11-26)

T03 re-ran the cache-only replay from scratch with the fixed engine and
pinned the bypass at crawl level:

1. **Provenance CLEAN.** `--on-miss abort` (stricter than the earlier
   `empty404` arm) exited 0: `cache_hits=7574`, `cache_misses=0`,
   `live_requests=0`, `search_log_live_request_lines=0`, `degraded=false`,
   `misses_served=0`. Crawl summary: 4767 people, 13220 relationships,
   0 requests used. The export carries a review index (405 stored
   documents, 0 snippets) and 436 recorded marriages.

2. **After-count 0 of 72** on the replay's own export, refusals
   `missing_year=0 serial_remarriage=0 not_ancestor_related=31
   different_surname=41` (`0 + 31 + 41 = 72`). 4710 people rows,
   13108 relationship rows.

3. **Two withhold lines**: the record-time one for the second family line
   (depth-prefixed) and the post-crawl one for the primary pair. The
   post-crawl line is name-free (ids only) after stripping its fixed
   tokens; the phantom union is absent from the export's marriages block,
   the standing union is present, and all three nodes are exported with
   one "wrong generation" / "not recorded" note each.

Artifact layout (all gitignored operator state): `odessa_results/M069_replay`
is the fresh after-fix run above; the pre-fix arm censused 1 of 73 in the
earlier record is preserved as `odessa_results/M069_replay_prefix_engine`
(re-confirmed 1 of 73 on 2026-11-26), so the pair is reproducible without a
code revert. Both arms used `--max-tree-search-depth 1`.

Regression pin:
`tests/test_crawl_budget.py::test_primary_father_son_collision_is_withheld_post_crawl`
runs the primary shape through the real orchestrator over stub transport
(MARR-register phantom fact, parent edge and standing spouse edge finalized
after it), asserts the post-crawl withhold's ledger/note/nodes contract, and
runs the census over the export that crawl writes (`0 of 0` -- the withheld
subject leaves the twice-married population). Its sibling
`test_primary_father_son_collision_rolls_back_to_the_census_count_one`
proves the same corpus counts `1 of 1` with the guard rolled back, so the
zero is the withhold's doing. Floor battery: 298 passed on the plan's four
files; whole offline suite 4252 passed, 1 skipped, 2 xfailed.

## 84. INV-05 history purge (M059): the executed removal, the restored residue, and the parked floor-completion (2026-11-26)

Executed on the census worktree's `wip/inv05-history-census` line; the
operator checkout (this file's line) carries the outcome. Backups: the
pre-removal bundle with every ref (`.gsd/pre-removal-2026-11-26.bundle`,
verified, never delete) plus the retired bare origin's own bundle
(`.gsd/pre-removal-origin-2026-11-26.bundle`).

1. Payload purge: the operator corpus payload (the review index, ~500
   stored documents, exports, search logs -- the 2026-11-17/11-20
   auto-recovery snapshot commits) is purged from every ref via
   `git filter-repo --invert-paths` over the census-derived 420-path
   inventory. Deep history: every subsequent pass token-replaced the
   triaged real family identifiers per the census map (75+ literal
   rules; final map kept untracked in `.gsd/replace_map_2026-11-26.txt`).
2. Gates after the rewrite: `--history` **0 hits, 0 assertion
   failures** (the bare origin's config is gone: R002's zero-remote
   assertion is green); `--all-objects` **0 hits** (the unreachable
   residue is pruned); `--tree` **0 hits**; fixture audit pool-clean.
   The census final pass reports **1,525 / 5,240** corpus persons still
    [superseded 2026-11-26, later; see 84.2]
   attributed -- but only through the RESTORED tracked content below
   (deep history before the restore commit is clean).
3. The replacement collateral on HEAD content was reverted: the
   load-bearing surname variant table (per-group T03 triage data), the
   MEM012-isolated test constants, prose recorded as "residue Hans still
   owns" (section 10), and the reviewed place list return to their
   pre-removal content (committed from a bundle fetch; fetched objects
   pruned). The tracked tree is again the M069 baseline
   (`b4f9840`-content); the suite on it is green: **4,252 passed /
   0 failed**, audit pool-clean.
4. The Y-continuation (full synthetic re-derivation of the tracked
   residue, including the pool extension and the watchlist extension =
   15 uni proposals + 346 observed-pair bi proposals, proposal files kept
   untracked in `.gsd/`) remains parked: per-file conscious re-derivation
   is T03-scale and every bulk attempt produced fixture-pinning
   collateral. The proposal files and the census sidecar are the inputs.
5. Incident records, owned here: (a) the close-loop's unbounded literal
   rules ("Sterbweide" as a bare substring) collided inside place names and
   pool-given spellings across ~150 tracked files -- repaired by restore
   and by surgical inversion; the map's literal rules must never be
   bare-token substrings; (b) the restore commit initially swept GSD's
   untracked in-flight files via `git add -A` (a forbidden pattern) and
   an unbounded `git show` truncation emptied them -- the full pre-loss
   contents are recovered from the restore commit's blob and parked in
   `.gsd/m069_inflight_recovery_2026-11-26/` (14 files, each carrying
   close-loop corruption marks for per-file repair by the GSD line that
   owns them); (c) the census-vs-restores interleaved with live M069
   commits: every destructive step fingerprinted refs before/after and
   re-synced before proceeding.
6. The bare origin (created 2026-11-25, main line an exact subset of
   local) is DELETED per consent; its bundle above is the rollback. The
   watchlist extension (FAM-12../BI-9.. proposals) is a proposal file
   only until Hans merges it; until then the gate's coverage is the
   pre-existing 11 uni + 8 bi directives.

### 84.1 addendum — the M074 line's restoration (2026-11-26, later)

During the step-2 walkthrough the M074 worktree and branch were restored to
their true pre-removal state via the pre-removal bundle
(`milestone/M074 = ab9236b4`, "Wired SHIP..."): the parsers and their tests
are back byte-identical to their pre-removal content (recovery copies vs
bundle trees: 0 differing lines for the fully-corrupted ones), the branch
pointer that an earlier `reset --hard` in the wrong worktree had dragged
onto the M069 line is back on the M074 line, and the suite there is green
(4,629 passed / 0 failed). The M074 line's inherited history still carries
the pre-removal M058-era watchlist tokens (~125 blob hits, counted by the
--history gate) — applying the M059 map to that line is parked as part of
the M060 follow-up, the same accepted-residue pattern as the M069 tree's
restored content. The recovery archive
(`.gsd/m069_inflight_recovery_2026-11-26/`) stays as the clean reference
for the 14 lines GSD never committed.


### 84.2 addendum — the final figures after the re-derivation and the M074 restoration (2026-11-26, evening)

Supersedes the stale figures in 84 above; this is the verified state at
the closing gate run:

- Suite, both lines: the M069 line **4,277 passed / 0 failed**
  (includes the merged census battery), the M074 line at its true
  pre-removal head **4,629 passed / 0 failed** in its own venv.
- Gates: `--tree` **0 hits**, `--history` **133 hits, 0 assertion
  failures**, `--all-objects` sweep **8,923 hits** (the M074 line's
  inherited original history re-imported with its restoration: the M058-era
  reintroduction blobs plus the payload-era parents in that line's shared
  base -- the accepted M060 residue, documented in 84.1).
- Census final pass: **1,825 / 5,240** corpus persons attributed in
  reachable history (clean **3,415**); row-shaped names in reachable
  history: **928**; net-new surname candidates: **73**. The persons
  attribute only through (a) the restored M074 line's inherited original
  history (the M074-line M060 follow-up) and (b) the tracked D-17-sanctioned
  residue on the M069 line (the variant table, isolated constants, prose
  Hans owns).
- The final replace map is stripped of the two known-collateral rule
  classes (the bare `muller` rule that rewrote fold-probe expectations and
  the bare RENZ rules that crossed the registry's underscore-joined
  identity forms); the canonical map file reflects this. The
  fold-probe and RENZ identity re-derivations are committed on the M069
  line.
- Parked as before: the per-family watchlist merge (requires each family's
  tracked occurrences resolved first), the M074-line M060 pass, the
  operator `.gsd`/ state split between the two checkouts (bundles/maps and
  the recovery archive in the operator checkout's `.gsd/`; the corpus
  snapshot, census report and proposal files in the census worktree's
  `.gsd/`) -- consolidate at the next GSD session.

## 85. M071/S06: the four parser modules are wired into the format registry, and the operator replay's floor gate moved by 7 parent-child edges (recorded on the M074 line, 2026-11-25)

**What landed.** `odessa_tool/non_bessarabian.py` now:

* registers the new formats the four M071 modules own -- `SHIP`
  (`parsers_gedlist_ship`), `LAND` and `PROSE` (`parsers_prose_spouse_land`),
  `WAR` (`parsers_war`), and the kobbess half of `OTHERH`
  (`parsers_otherh`) -- so `registered_formats()` returns ten entries;
* consults the modules' content detectors in `detect_document_format_details`
  in a documented order (EWZ first, then SHIP, WAR, LAND, kobbess) through a
  `ContextVar` re-entrancy guard, because PSL's SPOUSE/PROSE branch asks the
  registry for its own classification;
* projects the new records through the same cache-safe `ParsedRecord` seam as
  every earlier format: person facts only for the row's own person (INV-01)
  and relationship claims as review candidates, never `ParentChildFact` /
  `MarriageFact` (D208);
* bumps `PARSER_VERSION` to `"4"` so a warm parsed-document cache re-sniffs
  documents the old classification hid.

`tests/test_format_registry_integration.py` pins the integration (detection
order, adapters, both projections per format, the cache replay, the refusal
names and the debug line). The M054 GEDLIST parser is deliberately kept: the
deeper `parsers_gedlist_ship` GEDLIST grammar changes values on the operator's
reviewed GEDLIST facts, so enabling it is a data-semantics change that needs a
reviewed baseline, not a wiring change. `SHIP` uses that module's grammar and
its ship layouts are new coverage.

**Measured operator-replay regression (open).** `tests/test_verdict_ground_truth_gate_real.py`'s
pinned floor gate is red after the wiring:

```
.venv/bin/pytest tests/test_verdict_ground_truth_gate_real.py -q
correct_total=1741, correct_found=1734, correct_lost=7, recalls_found=15/15
```

All seven losses are `relationship/parent-child` facts of one family (one
parent's seven child edges); every child's identity key is still present in the
fresh export, and the replay's export gains 22 people and loses 11
relationships. The cause is the intended expansion itself: new
subject-relative facts change identity resolution and the crawl path, so the
family's edges land on a different (same-named) node. The golden baseline is an
operator-reviewed artifact -- the gate's own contract forbids lowering
`correct_found` to make a red run pass -- so it was **not** regenerated here.
Operator action: re-review the replay against the corpus and, if the new
attribution is the better reading, regenerate
`tests/golden/ground_truth_baseline.json`; if it is not, disable the
responsible format's registration in `non_bessarabian.py` (the projection
dispatch is format-keyed, so one line does it) and record the outcome here.

**Follow-up work.** (a) Enable the deeper GEDLIST grammar behind a reviewed
re-measure (it triples that family's document reach: 27/27 vs 14/44, name-free
counts in section 55). (b) The M053 coverage audit
(`scripts/non_bessarabian_coverage.py`) still keeps its own local sniffing
layer with no `LAND` / `WAR` / `SHIP` names; adopting the registry there is the
baseline-breaking change its docstring already describes. The offline yield
census (`scripts/non_bessarabian_yield_census.py`) does read the registry and
now counts the new formats automatically.
=======
**Scope.** Do not fold this into M069/S01: that rule rests on exact content
identity. This item stays open until the policy above is chosen. No names,
places or person ids are recorded here; reproduce by pairing same-`stable_id`
census output with the review statements' stated birth dates.


## 86. Backlog (bug): fused-spouse split leaves same-stable_id duplicate nodes with cross-wired spouse edges (recorded on the M074 line, 2026-11-25)

A family-sheet patriarch exports as **three nodes sharing one `stable_id`**
(`c7eaf51b…`, b. 10 Jan 1830 · Poland, d. 15 Sep 1896 · Friedenstal), differing
only in the recorded spouse:

- node A (correct) — spouse b. 20 Oct 1825 (the source's one recorded wife);
- node B (wrong) — spouse b. 27 Mar 1870 (actually the *son's* wife);
- node C (wrong) — spouse b. 7 Mar 1914 (actually the *grandson's* wife).

The source (`Sterbweideent.txt`, Film 6 `R57neu/1350b`) records the patriarch with
exactly one wife (b. 1825). The two foreign spouse edges belong to his
same-named son (b. 18 Nov 1867) and grandson (b. 18 Dec 1910). The fused-spouse
pass split the patriarch into three nodes instead of re-attributing the two
foreign spouse edges to the correct same-named descendants, leaving three
same-`stable_id` nodes (2 excess). This is the fused-spouse-split residual the
`stable_id` census (section 78) buckets under `nested`/`missing`, not the
`parent_set_same` class M068 collapsed. The current census reads 166 duplicate
clusters / 190 excess nodes.

Two related defects in the same family:

1. **Cross-year day/month-same duplicate.** The grandson is recorded twice —
   b. 18 Dec 1910 (own sheet) and b. 18 Dec 1911 (father's children list), same
   wife (b. 7 Mar 1914) — one person, two nodes with different `stable_id`s
   (`598f31d5…` vs `ca25dce0…`). A 1-year discrepancy, distinct from section
   81's same-year day/month case, so section 81 does not cover it.
2. **Parent-cell attribution error.** The patriarch's father exports as the
   mother's placeholder name instead of the source's father name.

This belongs to M070's spouse-emission scope (S03/S04) but is a measured,
distinct case; it is filed here as its own ticket pending a dedicated
milestone. No names are recorded; reproduce via the `stable_id` census output
and the review statements' stated birth dates.


## 87. Backlog (bug): parent-cell residual — dropped parent edges and shifted parent cells (recorded on the M074 line, 2026-11-25)

The duplicate-`stable_id` census surfaces 65 same-name clusters where the same
person (same birth, same spouse) carries **different parent cells** across its
nodes. Sub-shapes (variant-folded, embedded dates stripped):

- **44 "missing-parent"** — one node has a parent, another node's father or
  mother cell is empty: a parent edge dropped on the split-off node.
- **8 "cell-shift"** — a parent name sits in the wrong cell: the mother's name
  in the father cell (4) or the father's name in the mother cell (4).
- **8 "different-parent"** — genuinely different parent names (same name +
  birth, different families): M068's deliberate statement-differing split,
  kept separate under INV-02.
- **6 "none"** — parent disagreement that is not a clean shift (further
  variants / ambiguous).

The **44 missing-parent + 8 cell-shift (52 clusters) are mechanical** targets:
re-derive the dropped edge from the sibling node, and re-attribute the shifted
name to its correct cell. The **8 different-parent + 6 none (14 clusters) are
deliberately left for human review** (INV-02: merging two real people is worse
than leaving duplicates).

Not covered by M070 (identity index / death-before-birth / identical-birth
sibling / spouse-emission / census), M075 (fused-spouse / cross-year / one
parent parse case), nor section 81 (same-year day/month) or section 82
(fused-spouse split). Filed here as its own ticket pending a dedicated
milestone. No names; reproduce via the duplicate-`stable_id` census output and
each cluster's stated parent cells.

**Status (M076/S01, 2026-11-30): the missing-parent half is implemented.**
The post-crawl pass now re-derives a parent edge dropped on the split-off node
(sub-pass 5b, `PersonGraph._rederive_missing_parent_edges`) and carries a
field rollback, `--no-parent-edge-rederivation`. It acts only on a same
content-`stable_id` pair (same name, birth and death) that shares a recorded
spouse and whose partial parent set is a strict name-key subset of the
sibling's; the merge predicate's own guards for two real people (direct edge,
concurrent-union, fused-spouse, family-postdating-death, sex conflict) are
reused, so the **8 different-parent + 6 none (14 clusters) stay for human
review**. The **8 cell-shift** clusters are handled by S02 (sub-pass 5c,
`PersonGraph._reattribute_shifted_parent_cells`, field rollback
`--no-parent-cell-reattribution`). A cell's role is the sex its labelled
column states (D-14: never guessed from the name), and sex is
statement-backed, so a name recorded in the wrong cell leaves its node
holding **both** sexes while only the merge winner -- whichever document
arrived first -- decides the exported HUSB/WIFE slot. The pass moves that
winner to the value corroborated by a document that also places the child's
other parent in the **complementary** cell (a complete, self-consistent
couple), which is how the sibling node's stated pair reaches the graph. It
never adds, removes or re-points an edge and never drops a person; both-sides
corroborated (two records stating opposite complete pairs), neither
corroborated, a one-cell parent, a child with fewer than two recorded parents
and a value that already wins are all left untouched -- so a genuinely
different parent name (the different-parent bucket, INV-02) never moves. The
before/after census on the real corpus is operator-owned.

The dropped-edge contract and its no-fabrication guards are pinned by
`tests/test_parent_edge_rederivation.py` (missing mother, missing father,
duplicate parent node, different birth year, differently stated parent, sex
conflict, no shared spouse, parentless, idempotency, and the
`--no-parent-edge-rederivation` rollback). The shifted-cell contract is pinned
by `tests/test_parent_cell_shift.py` (mother-in-father-cell,
father-in-mother-cell, genuinely different parent name, ambiguity,
idempotency, and the `--no-parent-cell-reattribution` rollback).

## 88. INV-05 purge inventory (M059/S04): the measured name-free baseline, the message-surface expansion, and the confirmed full-name blob (2026-11-27)

`docs/m059-purge-inventory.md` records the committed, name-free baseline the
M059 rewrite compares before and after. Measured on `main` at `69257c5` with
the 11 `uni:` + 8 `bi:` operator watchlist: `--tree` **0** hits;
`--history` **125** hits across **40** reachable blobs (`FAM-1` 98,
`FAM-5` 15, `BI-1` 12); `--messages` **123** hits across **48** commits and
nine directives; `--all-objects` **125** hits across the same 40 blobs, i.e.
**0** unreachable residue; `history_assertions()` **0** failures (no remote,
`.planning` absent everywhere). All 40 blob-hit objects are reachable only
from `milestone/M074`; `main`'s blob surface is clean, while 23 of the 48
message-hit commits sit in every ref's shared base, so the commit-message gate
is repository-wide rather than M074-only.

The exact-full-name audit (3,452 folded full names from 5,240 export people,
generated into a temp path and never committed) widens the surface:
**52** tree lines across **24** files / **12** distinct names (all
synthetic-pool or common-name collisions, **0** watchlist-confirmed);
**762** history lines across **326** blobs / **26** names (5 confirmed,
10 pool, 11 unclassified); **106** message lines across **42** commits /
**23** names (15 confirmed, 8 unclassified). Commit messages carry full
names, contradicting the earlier chat-only "no full names in messages" note,
so the exact-name audit belongs in the post-rewrite checks alongside the
gate.

The one confirmed full-name blob is `32145bd3cedd` (13 watchlist hits,
1 exact-name line), added by `c1684aa` and replaced by `2fb2eda`, reachable
only from `milestone/M074`. `pre-history-rewrite-backup` (`ba45dfe`) carries
0 blob hits and 2 message-hit commits. The slice-plan chat figures
(67/24/101/34/41) are superseded by these measured values; T01 recorded the
same HEAD drift for messages, and no scanner behavior changed (`--history`
stays blobs-only, pinned by T01's additivity test).

Caveat recorded with the inventory: exact-string matches are not identity
proof. Of 43 distinct export full names in reachable surface, 17 are
watchlist-confirmed (they join the automatic purge set through the gate
tokens they carry), 10 are synthetic-pool, and 16 are unclassified collisions
that stay report-only unless separately confirmed.

The purge set itself is fixed in
[`docs/m059-purge-scope.md`](m059-purge-scope.md) (S04/T04), pinned by
`tests/test_m059_purge_scope.py`. It states, in order: **in scope** -- every
watchlist hit in tracked files, the 40 reachable blobs and the 48 commit
messages, the confirmed full-name blob `32145bd3cedd`, and every ref that
carries an in-scope object (`milestone/M074` for the blob surface;
`pre-history-rewrite-backup` = `ba45dfea7641` through its 2 message hits only);
**out of scope** -- the 16 unclassified and 10 synthetic-pool exact-name
strings, report-only and not automatically purged; **validation surfaces** --
`--tree`, `--history`, `--messages`, `--all-objects` and the confirmed
full-name probe, all at 0 after the rewrite; **operator gates** -- fresh
bundle and park, dry-run map, explicit go-ahead, no push. The scope changes
no Git history; the decision is recorded as D226 (supersedes D176, whose
counts predate this HEAD).

## 89. INV-05 resync/reference repair (M059/S03): the repaired archive-rebuild citation, the name-free residue baseline, and the operator-gated resync (2026-11-27)

M059/S03 owns the two safe, non-destructive now-changes that may land before
the rewrite runs -- repairing the planning-archive rebuild recipe's dead
citation and recording the `--all-objects` residue baseline name-free. The
resync itself stays operator-gated behind the parked `--apply` pass
(D226/D229), because it re-seats live worktrees.

### Reference repair

The former archive-rebuild recipe cited the pre-M001-rewrite revision
`bd250c0^` as the source for every archived `.planning/` path. That citation is
dead: `git cat-file -t bd250c0^` (and the bare abbreviation `bd250c0`) reports
"Not a valid object name" -- the object was pruned by the gc that followed the
M001 history rewrite, so the recipe was already broken and would have stayed
broken after the M059 rewrite. The repaired recipe cites two sources that do
resolve, primary first:

- `M059-RECIPE-CITATION: .gsd/phases/01-m001/planning-archive/` -- primary: the
  materialized archive directory, 52 files, the surviving recovery source.
  Resolved as a path (`Path.exists`), so no git object is needed.
- `M059-RECIPE-CITATION: .gsd/m059-pre-rewrite.bundle` -- fallback: the S01
  rollback bundle, re-created at pass time per scope gate 1, from which the
  archive can be rebuilt with `git show` if the materialized copy is lost.

The raw `bd250c0^` citation is gone from the recipe; section 11 keeps its
original measurement prose as history and now carries a pointer here. Each
marker line above is machine-readable on purpose: `scripts/m059_resync.py`
reads this document, resolves the token following each citation marker as a git
object (`git cat-file -t`) or a path (`Path.exists`), and prints one
`recipe citation <token> (<kind>) resolves|DOES NOT resolve` line per source
plus the aggregate `recipe resolves|DOES NOT resolve`. Absent markers print
`recipe citation absent`; a citation that dies later prints as unresolved
without being silently skipped. Markers are prose-neutral: the same token
shape covers tracked paths and hex/rev object names, so a future repair only
replaces a row.

### Residue baseline (pre-rewrite)

Measured on `main` at `9a94d7b` with the 11 `uni:` + 8 `bi:` operator
watchlist through the default (read-only) mode of `scripts/m059_resync.py`:

| surface | hits at record time |
| --- | --- |
| `--tree` | 0 |
| `--history` | 125 hits across 40 reachable blobs |
| `--messages` | 123 hits across 48 commits |
| `--all-objects` | 125 hits across the same 40 blobs |
| residue (`--all-objects` minus `--history`) | **0 unreachable blobs** |
| `history_assertions()` | 0 failures |

The `--all-objects` hit set equals the `--history` reachable hit set exactly,
so the pre-rewrite residue is **0 unreachable**: no unreachable blob carries
the confirmed full-name blob `32145bd3cedd` or any other watchlist hit. The
confirmed-blob probe prints `confirmed-blob 32145bd3cedd present` before the
rewrite (it is reachable from `milestone/M074`); the post-rewrite target is
`absent`. The purge set and the validation surfaces are fixed in section 88 and
[`docs/m059-purge-scope.md`](m059-purge-scope.md) -- this section records the
residue arithmetic, not a second scope.

Same read-only run, name-free: 6 worktrees and 20 refs (15 heads, 4 tags,
1 other). The worktrees are the main checkout, `milestone/M074` and the
detached `M060-repair` tree under `.gsd-worktrees/`, two `gsd-path-verify/*`
trees and one opencode `wip/*` tree; those are exactly the checkouts the
resync has to re-seat. The read-only bundle re-verify line prints
`verify ok (self-contained yes, refs-match-current no, ...)` with three
recorded failures: one checkpoint ref created after the bundle, the `main` ref
advanced past the bundle's creation point, and the resulting HEAD mismatch.
That is the expected state of a rollback artifact -- it describes the moment of
the backup, not the current checkout -- and it is why scope gate 1 re-creates
the bundle at pass time.

### Resync status

The live resync is operator-gated: it runs downstream of the parked `--apply`
pass (D226/D229), once the rewrite has moved every ref. `scripts/m059_resync.py`
is the tool. Its default mode is the read-only, name-free report recorded above
(worktree paths with HEAD shas and branch refs, ref counts, the four gate
surfaces, the residue blob ids, recipe resolution, the confirmed-blob probe and
the read-only bundle re-verify); it mutates nothing. `--apply` re-seats the main
checkout and every worktree onto its rewritten target -- branch worktrees via
`git checkout <ref>`, detached HEADs via the apply tool's deterministic
per-commit rewrite -- then re-runs `--tree`/`--history`/`--messages`, asserts
`history_assertions()` is 0 failures, re-measures the `--all-objects` residue
and runs the suite. Exit contract: **0** = report green / resync applied and
guards green, **1** = stop condition or git failure, **2** = usage error. A
detached HEAD whose rewritten successor cannot be derived or verified fails
closed with the worktree named, before any checkout runs; rollback is restoring
from the S01 bundle, never an automatic mutation. After a resync the residual
unreachable blobs are bounded relics removed by the next `git gc --prune=now`
(the MEM038 precedent). The R002 no-push guard stays intact: the tool never
adds a remote, and `history_assertions()` enforces 0 remotes on every gate run.

### 89.1 addendum — the M059 rewrite applied and every gate closed (2026-11-28)

The M059 one-way rewrite has been APPLIED with operator consent (gate 1
bundle regenerated at `802c18e`, gate 2 dry-run ok, gate 3 apply executed in
the mirror clone). The apply's own post-flight stopped once on the correct
one-way proof (274 pre-rewrite commits still reachable through the stale
detached M060-repair worktree's lineage), and `scripts/m059_resync.py
--apply` re-seated all six worktrees, resolving it. Final verified state:

- `--tree` **0**, `--history` **0**, `--messages` **0**, `--audit`
  **0 findings**, `--all-objects` **0 hits** -- the entire object database
  carries no watchlisted token after the post-resync `gc --prune=now`
  (the 40 unreachable residue blobs are gone). INV-05's history claim is
  restored for every line.
- The one failing test is `tests/test_verdict_ground_truth_gate_real.py`:
  the real-corpus replay now discovers the four wired parser formats'
  document URLs, which the operator cache has never warmed; the gate aborts
  honestly rather than going live. Operator action: warm the cache for the
  wired formats' URL set (or record the skip) in the next GSD session --
  this is the merge's intended behavior change, not a rewrite defect.
- Census after the rewrite: **1,714 / 5,240** people attributed in reachable
  history (clean 3,526; dirty blobs 2,005, net-new surnames 73, residue 0).
  The attributed people ride on (a) the renamed/sanctioned content at HEAD
  (the census sidecar lists them per person) and (b) the inherited
  pre-token-era prose in the renamed history -- the per-family M060 gating
  remains the closing milestone.
- Worktrees re-seated: all six detached/re-pointed to the rewritten tips,
  working trees clean.

### 89.2 addendum — the M074 lineage retired onto main; the floor state after integration (2026-11-28)

After the M059 reset, the two lines' DAG review settled the merge question:
`milestone/M074`'s 268 commits carried the same wired-parser content that
main's integration had already absorbed, with no remaining common ancestor,
so no content merge existed; the lineage was retired instead. The branch
pointer and its worktree were moved onto the integrated tip and the duplicate
(original, pre-rewrite) objects were pruned. Verified closing state:
- the M074 worktree suite: **4,882 passed / 0 failed / 11 skipped** (the
  cache-dependent gates skip on that checkout -- the operator cache lives in
  the operator checkout);
- the operator checkout (main, both GSD lines integrated): **4,877-class
  suite green** incl. the census battery;
- `--tree` **0** and the fixture audit **pool-clean** across both checkouts.

Remaining, owned: (1) the operator cache rewarm for the wired formats' URL
set — operator-only (contact is operator state), after which
`tests/test_verdict_ground_truth_gate_real.py` pins the floor again; (2) the
extended watchlist's own history/message surface (M060): the 47 new `uni:`
directives' inherited occurrences measure 736 blob / 13 message hits — the
M059 apply tool will re-run after the committed inventory is refreshed to
the new baseline (its stop condition fired by design at 23:xx on the moved
baseline); (3) the 24→13 message-hits delta came from the retired lineage's
pruned objects.

### 89.3 addendum — the cache-rewarm ledger item closed as not-required (2026-11-29)

The remaining rewarm item from the 89.2 addendum resolved without any live
request. Re-verification on the integrated tree, from the operator state
as it stands today:

- the zero-request replay exits clean: the operator cache covers the full
  recorded operator posture (depth 1, generations 5, the 5000-request
  cap) end to end -- no abort, no miss;
- the floor holds programmatically: `correct-found=2515`,
  `correct-lost=0`, `incorrect-reported=5`, `recalls-found=15`,
  `recalls-open-work=0`;
- `tests/test_verdict_ground_truth_gate_real.py` runs green as part of the
  suite: **4,892 passed / 1 skipped / 2 xfailed / 0 failed** (the skip is
  the env-gated live test);
- zero new cache entries exist for the date -- the coverage predates the
  close, nothing was fetched to achieve it.

Cause note, stated only as far as verified: the recorded miss state did
not reproduce on the current integrated tree; the earlier degradation
replay's artifacts are therefore obsolete as a warm justification. No
mechanism is asserted here.

Operator-state side note (untracked, verified healthy): a full
cache-only re-export landed this morning and is now the standing corpus
state. Its derived verdicts sidecar supersedes the last recorded
pre-backfill backup with **zero dropped fact ids** and every class
growing; the reviewed fact set is intact.

Remaining ledger item unchanged: the M060 pass over the extended
watchlist's own history/message surface (736 blob / 13 message hits),
after the committed inventory is refreshed to that baseline.

### 89.4 addendum — the M060 message-only pass applied; the INV-05 ledger is empty (2026-11-30)

The remaining surface after the M074-lineage retirement measured message-only:
13 hit lines across 10 commits and seven of the extended watchlist's 58 `uni:`
directives; the blob surface measured 0 (`--history` and `--all-objects` both
zero, the object database carrying no unreachable residue). The new driver
`scripts/m060_message_rewrite.py` re-runs the M059 gate ceremony behind that
contract — the same bundle / dry-run-map / go-ahead / no-push gates, the same
content-driven engine imported from `scripts/m059_rewrite_apply.py`, with a
pass-specific one-way trailer and an empty-blob inventory contract. Applied
2026-11-30 with the operator's explicit go-ahead (bundle`.gsd/m060-pre-rewrite.bundle`,
verified and restore-proofed before the pass):

- the map: 19 refs, 359 reachable commits, 10 message-hit commits, 0 blobs;
- the destructive half hit the one known stop condition: the ref application
  completed (all 19 refs re-pointed, worktrees seated) while the post-flight
  one-way proof still saw the pre-rewrite reachability through stale detached
  worktree HEADs — the same drift class the 89-second-era M059 pass recorded
  (623→897 through a stale worktree). The recovery is gate 4, not another
  rewrite: `scripts/m059_resync.py --apply` re-seated every worktree onto its
  deterministic rewritten successor and re-ran every guard;
- post-resync surfaces: `--tree` / `--history` / `--messages` / `--audit` /
  `--all-objects` all **0**; the one-way proof green; **0 unreachable residue**;
- the full suite reads 4,903 passed / 1 skipped (the env-gated live test) /
  0 failed, unchanged from the pre-rewrite count of the same checkout;
- after `gc --prune=now` the object database is closed over the rewritten
  refs only; the scratch mirror was removed and the verified bundle kept as
  the rollback artifact.

The INV-05 ledger from 89.2/89.3 is now empty: cache verified complete
without a live fill, the watchlist extended with 47 verified `uni:`
directives, the operator state consolidated, and the full history/message
surface zero for the extended watchlist. The guard tests pinning the former
40/48 baseline were migrated to pin the M060 baseline (0 blobs over 10
commit ids, anchor retired, message-only contract), and
`tests/test_m060_message_rewrite.py` adds the driver's fixture battery.

### 89.5 addendum — the ref namespace pruned of unmerged lines (2026-11-30)

The unmerged-branch and worktree disposition, after content verification
against what shipped on main:

- `gsd/quick/1-i-ve-run-the-odessa-search-…` deleted: its two commits'
  substance (the unusable-cache-dir fail-fast, the committed `.odessa_cache`
  symlink removal) shipped on main through other commits; verification showed
  every surviving path present on main.
- `milestone/M040` archived then deleted. The line is **not** obsolete work:
  12 commits building the frozen-corpus capture/replay and external-
  ground-truth facility (capture/curate/golden scripts, five test batteries,
  `tests/golden/famous_ground_truth.json`, 1,689 captured site fixtures under
  a directory-scoped INV-05 exemption decided in that GSD context), plus the
  quick-task Q12 facts-tab half that shipped on main through a later line.
  Deleting unverified would have destroyed it; the line is preserved in
  `.gsd/m040-external-facts-2026-11-30.bundle` (complete-history bundle,
  verified and restore-proofed with the ref explicitly required), and the
  ref is gone.
- Worktree heads are not in the purge contract's ref universe, but the
  always-on message sweep's reachability does include the resync-seated
  detached chains: they measure **0** watchlist hits over 821 commits
  (verified chain-by-chain as well).

Post-prune state: 17 refs (12 branch heads + 4 tags + backup), every branch
merged into main except the operator's intentional
`pre-history-rewrite-backup`; all five INV-05 surfaces **0**; the object
database closed over the pruned reachability.

### 89.6 addendum — the detached worktrees removed; the namespace is at its rest state (2026-11-30)

The four detached worktrees (the two GSD-path verify checkouts, the census
worktree, and the M060-repair scratch) were removed after a per-worktree
check: zero tracked modifications each, and only disposable untracked
scratch (a superseded cache directory, GSD `.project/` metadata, and the
census `venv` whose `git-filter-repo` no tooling needs). The census
worktree's operator state was consolidated in the 89.2 step, so nothing
moved with them. After `gc --prune=now` the object database closes over the
ref reachability alone — 347 commits (= the M060 map's 359 minus the two
deleted lines, plus the two ledger commits) — and all five INV-05 surfaces
measure **0**. The pack shrunk to 18,290 KB. Remaining worktrees: the
operator checkout on `main` and `.gsd-worktrees/M074` on the merged
`milestone/M074` line.

### 89.7 addendum — the README review: the diagram verified, the prose artifacts and the stale defaults repaired (2026-11-30)

A full README review against the code found no false architecture: the
`## Script flow` diagram's core loop matches `cli` / `crawl` / `sanity` /
`graph` exactly, the Usage block's `odessa-tool --given …` form still parses
(the subcommand dispatch is optional and falls through to the crawl path),
and every referenced `scripts/*.py` exists. Repaired in this pass:

- seven prose-corruption sites — two "Siedkamp", three "Mueller", two
  "Sterbhagen" — restored to the sanctioned vocabulary ("contains", "then",
  "may", "would", and the RENZ parser identity). Verified against the
  pre-purge READMEs in the M059 bundle: the corruptions predate the M059/M060
  passes (milestone-era pseudonymization accidents, not rewrite damage);
- the search-introduction paragraph and the diagram's Pop node no longer
  present `direct-first` as the default: the two-phase `ancestors-first`
  crawl is named as the default, matching `cli.py` and the flags table;
- the package layout refreshed from 20 to all 39 modules, each line checked
  against the module's own docstring;
- `review-death-context` now documented (the one registered subcommand the
  README omitted), with its positional-index and `--json` form as registered.

Discovered sibling, deliberately not swept here (D-17-adjacent, one surgical
sweep later under the map's own rules): the corrupted parser-identity form
still appears inside three tracked non-README files' docstrings/tables
(`odessa_tool/candidate_facts.py`, `scripts/non_bessarabian_yield_census.py`,
`tests/test_non_bessarabian_glueckbm.py`) where the RENZ class belongs — the
always-on INV-05 surfaces measure 0 there.

### 89.8 addendum — the README gained a two-goal roadmap (2026-11-30)

Goal 1: 100% verified facts on the author's own reviewed corpus — measured
by the explorer's open + unsure finish line, the review harness
(still-wrong = 0, no regressions) and the standing corpus-gate floor (the
89.3 baseline quoted). Goal 2: all 16 site collections not only searched
but parsed — every fetched document yields provenance-bearing facts or a
surveyed refusal class, measured by
`scripts/non_bessarabian_coverage.py --statement-mode --json --compare`
at zero uncovered records, with the M055 precision gate as the per-format
bar. The goals compound: new parsers widen goal 1's corpus.

### 89.9 addendum — the README example pseudonym cluster purged from history (2026-11-30)

The README's running examples were a pseudonymized form of the author's
reviewed corpus with the given names left intact. The cluster (one family of
seven, a second family pair, one given-name example and one export base —
ten names, thirteen word tokens) was replaced forward with a plainly
synthetic cluster verified against the operator watchlist (commit
`1fb0cc6`, the rename; the driver commits follow), and purged from all
tracked history.

- The measured width collapsed the planned repo-wide scrub: the tokens are
  common German names living in 244 unrelated synthetic fixture files
  (3,968 tree hits), so a repo-wide scrub would have redacted ~4,000
  unrelated pool lines. The purge scoped to the README lineage: every
  reachable blob under the scoped path across history, plus every reachable
  commit message (55 lines, 22 commits) — 1,008 token hits removed,
  verified by the exact subtraction (25,472 → 24,464 remaining, all pool).
- The new driver `scripts/m061_pseudonym_purge.py` (fixture battery
  `tests/test_m061_pseudonym_purge.py`, 8 tests) re-runs the M059/M060
  engine ceremony behind that contract: bundle → measured name-free map
  (69 scoped blobs, 66 token-bearing; 22 message-hit commits) → apply
  (66 blobs + 337 commits rewritten, 17 refs re-pointed) → the scoped
  post-flight (scoped-path blobs token-free, messages token-free, in-scope
  ids unreachable, count preserved, operator watchlist still zero).
- Post-run: `m059_resync --apply` re-seated main and the M074 worktree, all
  five INV-05 surfaces **0**, and the full suite — the collateral gate —
  **4,911 passed / 1 skipped / 0 failed** after one drift-guard correction
  (the drill-down sentence's documented wording, which the pre-corruption
  README's own guard test pins).
- The pre-purge state is preserved in `.gsd/m061-pre-purge.bundle`
  (verified, restore-proofed) by the same rollback doctrine as every earlier
  pass; the token list itself was operator-side temp state and was never
  committed, and was removed after the run.

## 90. Release v0.2.0 (2026-11-30)

The first published release. The package version moves to 0.2.0
(`pyproject.toml` and `odessa_tool/__init__.py`; the site-facing User-Agent
now reads the package version instead of a hard-coded `/0.1`), the full
suite gates it at 4,911 passed / 1 skipped / 0 failed, and the release is
tagged `v0.2.0` and published to the operator's private GitHub repository.
The five INV-05 surfaces measure 0 across every reachable object, so the
published history carries no watchlisted token and no corpus-derived example
name; the untracked operator state (`.gsd/`, `odessa_results/`, the
response cache) stays local and is not part of the release. The no-remote
invariant is preserved: the publish path was transient, and the checkout's
configured-remote assertion is verified again after the publish.

### 90.1 addendum — the release carries GPL-3.0-or-later (2026-11-30)

`LICENSE` is the canonical GNU GPLv3 text, pyproject declares the license
as `GPL-3.0-or-later` with `LICENSE` as its license file (PEP-639 form; the
build floor moved to `setuptools>=77` accordingly), and the README gained
the License section — including the reminder that the license governs the
code and the robots disclosure governs the behaviour. The v0.2.0 tag and
release were re-published so the first public release itself carries the
license text.

### 90.2 addendum — the corpus-derived example names purged from history; the author identity normalized; v0.2.0 re-published (2026-11-30)

A full-name audit against the reviewed corpus export flagged the remaining
corpus-derived names in tracked content and history. Verified per item:

- the two commit messages carrying real corpus full names (given names
  surviving a surname-only scrub plus two non-watchlisted surnames),
- the register-format survey's rows: real site register rows quoted
  verbatim from two real document paths (the surveyed people are NOT
  attributed into the corpus graph, but they are real rows),
- the milestone draft's example: a real observed-collision case carrying a
  real corpus name,
- `docs/test_subjects.md`'s historical figures stay (documented
  public-figure convention; one of them also appears inside the corpus).

Forward fixes: the survey's sample rows rewritten as plainly synthetic
names (same format teaching, synthetic people; the D-17-sanctioned
corrupted-marker rows left verbatim by design), the milestone example
renamed, all synthetic names verified against the operator watchlist.

History purge: the m061 driver's second pass, scoped to the two documents
`--path`-wise plus every reachable commit message. The measured map: 7
scoped blobs (3 token-bearing), 12 message-hit commits, 21/231 hits. The
pass exposed two mechanical lessons, recorded for the next pass:

- `fetch_and_apply_refs` leaves the worktrees *detached* on their old tips;
  the resync's seat step did not re-attach them, so the stale lineage
  (reachable through the worktree HEADs, which `rev-list --all` counts)
  survived one resync-and-gc round until the worktrees were re-attached
  manually;
- the m061 driver never deletes the fetched `refs/rewrite/*` namespace the
  m059 apply deletes (`_delete_rewrite_namespace`) — the namespace is
  delivered-but-residual and must be cleaned in the driver's post-flight.

Post-run: the scoped-path documents and all reachable commit messages
measure zero for the token list; the suite gate held at **4,911 passed /
1 skipped / 0 failed**.

Identity: every commit's author and committer email normalized from the
personal mailbox to the
`63656912+Develbold@users.noreply.github.com` address via a
`git-filter-repo` email-callback pass in a mirror clone, applied back
through the same fetch-and-apply route (18 refs moved, count preserved at
357). The checkout's local identity is configured to the noreply address so
future commits cannot reintroduce the mailbox. The v0.2.0 tag and release
were re-issued a third time on the final pointer; the transient-remote
discipline and the no-remote invariant both verified after the publish.

## 91. Release v0.3.0 (2026-11-30)

The second published release, carrying M075 (Fused-Spouse Split Duplicate
Stable-ID Residual). The package version moves to 0.3.0 (`pyproject.toml`
and `odessa_tool/__init__.py`); the release commit is gated by the full
offline suite — 4,934 passed / 11 skipped / 2 xfailed from a clean
checkout at the tag (the operator checkout's M075 closeout recorded 4,944
passed / 1 skipped / 2 xfailed; the 10 extra skips are the watchlist- and
operator-export-gated scans, which skip when the uncommitted operator
state is absent). The release is tagged `v0.3.0` and published to the
operator's private GitHub repository. No CLI surface is added or removed:
all three fixes refine existing identity/attribution paths, add no new
flags, and each leaves its pre-M075 fallback in place.

### 91.1 — M075: fused-spouse split duplicate stable-ID residual

M075 closes the docs/open_tasks.md §82 duplicate-stable-id residual with
three fixes, each staying on the conservative side of INV-02 (a name match
alone never moves an edge):

- **Fused-spouse split re-attributes on positive evidence (S01,
  `odessa_tool/graph.py`).** `split_fused_spouses` now re-attributes a
  provably foreign spouse cluster onto the one same-named descendant whose
  stated birth year positively agrees, gated on three independent positive
  conditions: the cluster years conflict with the identity's own stated
  year, the normalized name matches, and exactly one same-named descendant
  positively agrees. Missing data is silence, only descendants are
  considered, and every non-qualifying case reproduces the pre-M075 split
  exactly — so the conservative gates are themselves the rollback. The
  patriarch exports as one node with his own wife, the son and grandson
  keep their own wives, and the fused-spouse cluster leaves the
  duplicate-stable-id census (pinned by an export→census battery with a
  paired pre-fix control and an anti-vacuous census guard).
- **Cross-year day/month-same duplicates collapse behind a licence (S02,
  `odessa_tool/graph.py`).** `PersonGraph._duplicate_merge_allowed` consults
  the new `_cross_year_day_month_spouse_pair` predicate: exact day+month
  equality, at most one year apart (`MAX_CROSS_YEAR_DAY_MONTH_DELTA=1`),
  and one shared recorded spouse. The losing year is kept as a non-winning
  birth_year statement plus one value-free review note, so a wrongly
  collapsed person can be re-split from the statements; every existing
  marker/death/parent-set/anchor/redundancy guard still decides first.
- **A blanked parent-cell name is a placeholder, not a surname (S03,
  `odessa_tool/extraction.py`).** A whole-cell run of blanks (___ / ----)
  is classified by `_is_placeholder` as a cell shape, never as a name
  guess; the father's stated name fills the father slot, and a
  placeholder-surnamed mother keeps her given name and her name-free row
  anchor as one node — no fabricated surname, no placeholder token, no
  fabricated edge.

Tests added: `tests/test_fused_spouse_split.py` (21 unit tests),
`tests/test_fused_spouse_collapse.py` (end-to-end export→census battery),
`tests/test_cross_year_day_month.py` (11 tests: the collapse and every
refusal), and `tests/test_parent_cell_attribution.py` (12 tests including a
stubbed-crawl run and a GEDCOM write/parse round trip).

Known residual: on the real Friedenstal document the father's parent-child
edge can still be withheld by the post-crawl same-name duplicate identity
merge; that §87 residual is owned by M076, not a regression of the
parent-cell fix.

## 92. Same-content duplicate evidence (M077, 2026-12-01): the three positive links, the measured census drop, and the date-less ambiguity that stays split

The operator reported nine same-name duplicate pairs in the released closure
GEDCOM (Lydia/Emma/Andreas/Jakob/Ferdinand/Magdalena/Gotthilf/Johann and one
surname-spelling pair). All nine reproduce from the export alone and all fall
in the duplicate-`stable_id` census's residual buckets -- the parent-cell
residual of section 87 plus the surname variant that never had a curated
group. The legacy duplicate predicate refused them for four structural
reasons: a nested parent set where both sides stated a birth place (so neither
was "hollow"), two data-bearing family-less restatements with no family
asymmetry, a withheld-family remnant that went hollow *after* the last merge
run, and a union split across two nodes (one held the spouse, the other the
children). The M076/S01 dropped-edge repair did not reach them because its
gate requires a shared recorded spouse, which a duplicated *child* does not
have.

The fix is one evidence decision (`PersonGraph._identity_evidence`, M077)
ahead of the legacy predicate. Two identities merge only when their canonical
name keys are equal **and** one of three positive links holds:

- **exact content** -- identical complete birth date (year, month, day) and a
  compatible place;
- **fragment** -- one side has no family of its own and its recorded parent
  *name keys* are a subset of the other's (a dropped cell, not a different
  statement), with the fragment never carrying a parent the account does not
  state; or
- **union halves** -- two family-bearing identities whose recorded families
  are the two halves of one union (a shared spouse/child, a spouse of one is
  a parent of the other's child, or one node's child names the other node's
  spouse as its other parent).

The existing statements of two people still refuse: a direct edge, a
concurrent-union split, a family after a stated death, two distinct dated
death events, two stated sexes that differ, a differing stated parent name, a
differing year or place, and a third data-bearing account the fragment could
equally restate. The child birth/death record-link shape stays with its own
pass. A merge never creates an impossible marriage: a moved spouse edge more
than a generation away (the sanity module's mother/child plausibility bound)
is withheld with an INV-03 note on both people, and a family whose *only*
structure is such an edge counts as no independent family, which is the
measured grandparent-derivation fragment. The merge runs once more after the
withhold passes so a family-withheld remnant collapses. Field rollback:
`--no-same-content-duplicate-merge` (it also skips the final run, and
`--no-residual-same-statement-merge` disables the new route so that older
rollback still restores the pre-M068 decision in full). One data fix rides
along: a curated `Brandt`/`Brand` surname group.

**Measured, cache-only, zero live requests.** The before number is the
operator export in the bug report (5,197 people / 14,028 edges); the after is
a clean cache-only replay of the same subject on the current engine (4,583
people, 0 misses, 0 live-request lines). The replay is smaller because its
search budget/seed state is not the operator's, so compare the ratios and the
bucket movement, not the absolute totals:

| census | before | after |
|---|---:|---:|
| duplicate `stable_id` clusters | 158 | 111 |
| excess nodes | 181 | 121 |
| `parent_set_nested` clusters | 27 | 0 |
| `parent_set_same` clusters | 6 | 0 |
| `parent_set_missing` clusters | 43 | 33 |
| `parent_set_different` clusters | 82 | 78 |

All nine reported shapes collapse (the surname pair through the new variant
group; the union-split pair through the union-halves link; the rest through
exact content or fragment). The remaining `parent_set_different` (78) is
section 87's deliberate different-parent residual, and most of the remaining
`parent_set_missing` (33) is the date-less ambiguity: a register row that
states no birth year can restate any of two or more dated same-named
accounts, so the evidence model refuses to pick one (INV-02) and leaves the
duplicate for a human. That is the honest boundary, not an unmeasured guess.

Pinned by `tests/test_identity_evidence.py` (three classes, the negative
guards, the moved-generation-gap withhold, the rollback, idempotency) plus
the updated legacy batteries. Reproduce:

```bash
python scripts/reexport_cache_only.py --given <given> --surname <surname> \
    --contact <contact> --max-tree-search-depth 1 --max-generations 5 \
    --max-requests 5000 --on-miss abort \
    --output-dir <gitignored-dir> --cache-dir .odessa_cache
python scripts/measure_duplicate_stable_id_census.py \
    --people <gitignored-dir>/<base>_people.csv \
    --relationships <gitignored-dir>/<base>_relationships.csv
```

## 93. A person recorded only as a bare child row is reachable via ODESSA's proximity query (2026-12-02)

**The bug.** A search rooted at a person who has no record of their own --
the classic case is a bare child row on their parents' family-group sheet,
where the child row carries only a given name and the family surname sits
on the parents' rows -- exported the root alone with zero relationships.
Neither exact query (`"<given> <surname>"` / `"<surname> <given>"`) occurs
in the document: the two parts are never adjacent, because the child row
does not repeat the surname. The one document the exact queries did find
was a candidates-only couple format, which by design yields no graph edge,
so the crawl had no path to the family sheet at all.

**Root cause and fix.** ODESSA's documented query language supports
proximity search (`phrase1 w/n phrase2`, either order). `site.search_all_
categories` only ever issued the two exact phrases. It now issues a third
query per category, `"<given> w/175 <surname>"`, alongside the two exact
orders; `PROXIMITY_SEARCH_WINDOW` (175 terms) covers the measured maximum
child-to-surname distance (157, see `.gsd/spikes/001/`) with 18 terms of
margin. The proximity query is
what reaches the bare child row; the fetched sheet then goes through the
existing subject-relative extraction unchanged, so INV-01 and INV-02 are
untouched. `--no-proximity-search` removes the third query and restores the
two-query search exactly (the rollback switch and the test control).

**Cost.** A category now costs 3 search requests per person instead of 2.
INV-04's soft-budget arithmetic moves with it: `soft_budget_overshoot`
defaults to `3 * categories + max_docs_per_person` (58 over the default
16-category/10-document shape, 13 with a single category); passing
`queries_per_category=2` states the rollback bound. README, the CLI help,
`CrawlConfig`, `http_client`'s disclosure block and `invariants` all carry
the new figures.

**Tests.** `tests/test_crawl_implicit_record.py` drives the real
`run_crawl` over a synthetic family sheet, with the real
`search_all_categories` and only `site.run_search` stubbed to return the
sheet for the proximity query: the child-only root is linked to both
parents and the sibling, and the `--no-proximity-search` control reproduces
the reported one-person/zero-edge miss. `tests/test_site_categories.py`
pins the three query shapes and the rollback; the INV-04 arithmetic and the
cache-provenance/cache-only replay batteries were updated for the third
query.

**Live verification (warm cache, one category, name-free).** A run rooted
at the reported subject over the Bessarabian Collection only, with the
exact-phrase responses already cached and one live proximity request,
finished with the root carrying both recorded parents and the
family-group document among the fetched sources; the crawl continued into
the discovered family until the request budget stopped it. No real names
or document rows are recorded here (INV-05).

**Known residual.** A same-named person's unrelated record in the same
category does not suppress the proximity query (it is always issued), but
the per-category hit cap keeps the first 20 deduplicated hits, so a target
that a category's exact hits already fill could still be cut. That is the
same cap every search has today, not a proximity-specific defect.

**Correction (2026-12-02).** The window was later raised from 100 to 175.
A live-verified census (`.gsd/spikes/001/`, 113,499 bare child rows over
887 cached documents) found the maximum child-to-surname distance is 157
terms, and live requests confirmed `w/100` misses two real family sheets
returned only at `w/139`/`w/157`. 100 therefore left a real recall gap in
the exact use case the query exists for; 175 covers the maximum with
margin. Recorded as decision D233 (supersedes D232).

## 94. M077 data-quality deferred work: death-before-birth, self-as-parent, identity disambiguation, identical-content rejoin (2026-12-03)

The M077 export-consistency analysis (gitignored
`docs/export-consistency-findings.md`) found six defect classes across the
two `blood_spouse_parents_closure` exports examined for that milestone.
Two were fixed and landed (`80486a2`, `7248844`, `71e801e`):

- **E1** — a remark/place fragment minted as a person name ("d. in Krasna").
  `_row_from_fields` now blanks any given/surname opening with a remark
  prefix (d./m./b./geb./verh./gest.) and the partial-name emission path
  applies `_looks_like_name`.
- **E3 (narrow)** — a known-sex parent slotted as the wrong role when the
  other parent's sex is unrecorded. A recorded M is now always HUSB and a
  recorded F always WIFE, fixing the "male-as-wife" shape without touching
  the same-sex / no-sex keep-and-flag branches.

Four were **deferred** because a broad fix reverses pinned policy (MEM1338):

- **E2 death-before-birth.** Withholding a death that precedes a birth would
  reverse M047/S03 ("a lifespan data error, not a second person") and
  M070/S02 (death-before-birth as a split signal). The observed cases are
  downstream of name-only identity fusion (a death-register row
  "d. 1877, age 6" fusing onto a row "b. 1921"), not a merge bug.
- **E4 self-as-parent / dateless-child-inherits-parent-year.** Sits in
  `resolve_identity_suffix` (K003/K004); a broad fix collides with the same
  pinned policies.
- **E5 stronger identity disambiguation** (birth place + death in the split
  key). The real fix for E2's fusion (one subject built an 18-spouse node),
  but the highest-risk identity-core change — it churns the census/replay
  goldens. Candidate for its own investigation-first milestone.
- **E6 rejoin identical-content identities despite differing parent columns.**
  Would reverse the M077 "differing stated parent" refusal (D214).

**Measured improvement from E1+E3 alone.** A cache-replayed re-run shrank
the first closure 536 -> 264 individuals (185 -> 89 families) and the
second closure 180 -> 133 (51 -> 39 families); E3 male-as-wife went 11 -> 0
and 1 -> 0. E2/E4/E6 counts also dropped as cascading side effects (e.g.
death-before-birth 3 -> 2, gap<=0 4 -> 0, duplicate name+birth 18 -> 7).
The full before/after table lives in the gitignored findings file.

### 94a. M080 closeout (2026-12-05): E5+E4 implemented; the self-as-parent pair is repaired, and the FAMS/E2 criteria are re-scoped after measurement

M080 committed two of the four deferred classes (D238): **E5** stronger
identity disambiguation and **E4** stop inheriting a parent's birth year
onto a same-named dateless child. **E2 and E6 stay deferred** for the
reasons below. What landed, all exact-comparison only (INV-02, no
similarity/edit distance):

- **E5 seam 1, composite split key** (`graph.py`): `resolve_identity_suffix`
mints `composite<16 hex>` from birth year + birth place + death year +
death place whenever a fact states at least two of those datums. A
single-datum fact keeps the historic canonical suffix byte-identically.
A composite rejoin is exact-equality on every stated datum (no year
tolerance), so a near-miss stays split. Name-free DEBUG ledger lines:
`[identity-composite] action=mint|rejoin datums=N person=<id>`.
- **E5 seam 2, data-less chronological edge gate** (`crawl.py`,
`_apply_one_candidate`): a spouse candidate with no stated marriage year
whose endpoints' resolved birth years are farther apart than
`MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS` is withheld (`spouse-birth-gap`); the
parent-child sanity gate now sees the row's *stated* child year. Both
reject the edge only (INV-03, note on both endpoints) and emit
`[candidate-ledger] ... reason=chronological-gap` (ids only). NOTE: this
gate lives on the reviewed-candidate path (`apply_accepted_candidates`),
which the CLI does not yet wire a `CandidateStore` into, so it does not
affect a plain crawl export.
- **E4, self-as-parent split** (`crawl.py`, person-facts degenerate
same-name last resort): the death-stating precondition is gone; a dateless
same-named child that the record's own parent-child fact resolves onto its
same-named parent is split to `distinct-from-<parent-id>`. The row-identity
function is kept structurally via `row_name_is_fact_subject` (register
parent cells are False), so a bare parent cell still cannot claim the
split. One name-free `[degenerate-split] action=split
reason=dateless-same-name-child parent=<id> child_suffix=distinct-from-<id>
source=person_fact` DEBUG line per split.

**Census-instrument correction (important).** `.gsd/export_consistency_analysis.py`
parsed `1 HUSB @I278@`/`1 CHIL @I16@` without stripping the `@...@`
wrappers while keying persons without them, so E3 (wife-slot sex), E4
(parent-child gap) and the new E4b (same-`_STID` parent+child) silently
resolved nothing and always read 0. The pre-M080 "E4 gap<=0 is 0" claim
in the M077/M080 plan was therefore vacuous: the corrected instrument
reads **E4 = 4** on the larger 2026-12-04 closure export, one of which is the
`@I16@`/`@I278@` self-as-parent pair (E4b = 1). The instrument is fixed
(`_ref()` strips the wrappers) and E4b was added as the id- and name-free
self-as-parent detector; it measures the same defect on a replay with a
fresh id space.

**Acceptance re-run (cache-only replay, current engine, 2026-12-05).**
Both closures were replayed through `scripts/reexport_cache_only.py`
(`--gedcom-export-all` added to that script so the closure GEDCOM is
written; new tests in `tests/test_reexport_cache_only.py`) with the
recorded config `--max-tree-search-depth 1 --max-generations 5
--max-requests 5000 --max-docs-per-person 10 --delay 0`, output to
`odessa_results/M080_closure_replay_fix2/` (gitignored). Provenance:

| closure | hits | misses | live | degraded |
|---|---|---|---|---|
| smaller closure | 11,492 | 48 | 0 | yes (48 search POSTs for names the 2026-12-04 cache never held) |
| larger closure | 13,691 | 0 | 0 | no (clean) |

**Root cause and repair (2026-12-05).** The T01 person-fact branch was
necessary but not sufficient. The measured family sheet prints the
village on every `children:` row, so the dateless same-named child row
states a birth *place* ("Lichtental") even though it states no birth
year. Two guards required that place to be absent:
`extraction._record_names_same_name_parent_child_edge` (the same-name
cross-row merge) and the crawl person-facts degenerate branch. The
child's fact therefore merged into the father's same-named fact and rode
the father's 1841 birth year and 1908 death into the child identity. On
the mother-side parent-child fact the child cell resolved to the default
identity (the father) rather than the mother, so the child's `FAMC`
stayed on that father-content node; withholding the father edge in the
family-consistency pass did not remove the FAM grouping because the
mother edge still held it, and E4b stayed 1.

The repair has four clauses, all exact-comparison (INV-02, no
similarity/edit distance):

- `extraction._record_names_same_name_parent_child_edge`: "year-less"
  means no birth *year* on the child side (a stated place is not a
  disambiguator), and the parent/child assignment is order-independent.
  The pcf child side must still state no year, so a b.-1937
  collision-suffixed third row is never claimed.
- `crawl.process_search_hit` person-facts degenerate branch: the guard is
  year-only (`pf.birth_year is None and child_row_birth_year is None`); a
  place that actually distinguishes the child would already have routed
  it through its own suffix machinery.
- `crawl.process_search_hit` pcf loop: the `distinct-from-{id}` split now
  also fires when the child cell resolves to the **co-parent** (the
  mother-side fact resolving the child to the father), minting the same
  `distinct-from-{father}` identity the father-side fact mints, so both
  parent edges land on one child node.
- `graph._duplicate_merge_allowed`: a content-specific guard refuses
  folding a duplicate of a same-named *parent* into its *child* (and vice
  versa) while still collapsing a duplicate of the child into the child;
  otherwise the post-crawl duplicate merge re-imported the father's
  vitals after the split.

Regression pins: `tests/test_extraction_family_sheet_emission.py::
test_place_only_same_named_child_row_is_not_merged_into_the_parent_fact`,
`tests/test_crawl_same_name_children.py::
test_dateless_same_named_child_is_one_child_of_both_parents`, and
`tests/test_same_name_duplicate_rejoin.py::
test_father_duplicate_is_not_folded_into_his_place_only_same_named_child`.

Census before (2026-12-04 exports) -> after (current-engine replay,
2026-12-05), with the corrected instrument:

| metric | larger before | larger after | smaller before | smaller after |
|---|---|---|---|---|
| individuals / families | 524 / 168 | 519 / 164 | 175 / 46 | 175 / 47 |
| E1 remark names | 0 | 0 | 0 | 0 |
| E2 death-before-birth | 4 | **5** | 0 | 0 |
| E3 wife-slot SEX=M | 0 | 0 | 0 | 0 |
| E4 parent-child gap<=0 | 4 | **2** | 0 | 0 |
| E4b same-`_STID` parent+child | 1 | **0** | 0 | 0 |
| E6 dup name+birth / identical-`_STID` | 12 / 5 | 10 / 3 | 1 / 0 | 1 / 0 |
| max FAMS (holders) | **17 (1)** | **19 (1)** | 4 (1) | 4 (1) |

**Verdict after the repair.** The E4 acceptance criterion is met: the
`@I16@`/`@I278@` self-as-parent pair is gone (E4b = 0), the dateless
same-named child is one distinct place-only identity parented by both
parents, and E4 gap<=0 fell 4 -> 2 (the remaining two rows are the
unrelated F146 family, not the pair). E1 and E3 remain 0.

**Post-repair re-verification (2026-12-05, closing attempt).** The
recorded fix2 outputs postdate every source change (last source write
11:11; the larger closure finished 11:34) and were re-read with the
corrected census instrument: the table's counts reproduce exactly
(larger 519/164, E1 0, E2 5, E3 0, E4 2, E4b 0, E6 10/3, max FAMS 19;
smaller 175/47, every defect class 0, E6 1/0, max FAMS 4). A structural
probe of the larger closure confirms the old id pair no longer forms a
parent-child edge (E4b 0) and finds exactly one dateless same-named
child: place-only birth (no birth year), a distinct `_STID` from both
parents, and `FAMC` on the family whose `HUSB` and `WIFE` are its two
parents. The JSON golden probe again reads no identity-suffix value and
`tests/golden/ground_truth_baseline.json` is unchanged (mtime
2026-11-24), so no golden re-baseline was needed.

The FAMS and E2 criteria are **not** met and are re-scoped rather than
papered over. The larger replay is cache-clean but not scope-identical
(519 vs 524 individuals), and the S02 chronological gate lives on the
reviewed-candidate path (`apply_accepted_candidates`), which the CLI
does not wire a `CandidateStore` into -- so a plain crawl export cannot
exercise it, and the E5 FAMS drop it was meant to demonstrate is not
measurable there. The replay's max-FAMS holder is a b.1886 Johann
Mueller with 19 families (the original export's holder is a b.1889
Johann Mueller with 17), a different identity under the composite key,
not the same node gaining families. E2's 5th row (b.1889 / d.1883) is a
fusion artifact in the replay's identity grouping. Both are recorded as
follow-up work: wire the candidate store into the CLI crawl (or
re-measure a comparable scope) before treating FAMS/E2 as an
acceptance metric.

**Golden re-baseline status.** No JSON golden changed under M080:
`tests/fixtures/extraction_golden.json` carries no identity-suffix values,
and `tests/golden/ground_truth_baseline.json` held when the real-corpus
verdict gate was re-run on the repaired tree
(`pytest -q tests/test_verdict_ground_truth_gate_real.py` -> 4 passed in
654s). The only golden diff that landed in M080 is S01/T02's deliberate
identity-suffix literal re-baseline (single year -> composite digest, list
in that task's summary); S02 and S03 added new pins without changing any
existing golden. So "the remaining goldens" needed no re-baseline, and the
recorded before/after diff for this task is the census table above plus the
S01/T02 suffix list.

**Why E2 and E6 remain deferred (unchanged, D238).** E2's narrow withhold
would reverse M047/S03 ("a lifespan data error, not a second person") and
M070/S02 (death-before-birth as a split signal); the observed E2 cases are
downstream of fusion. E6's identical-content rejoin despite differing
parent columns would reverse the M077 "differing stated parent" refusal
(D214) and is the §81 same-name day/month policy question.

## 95. M-2 live-signoff lesson and the gsd-path/odessa-mcp-M002 closeout (2026-12-04)

**The live-signoff lesson.** The M002 children-fix pin (`5b863576`)
carried a member-side enqueue: each surname-less family-sheet child was
queued as a terminal direct-search subject under the sheet surname
(`CrawlConfig.search_family_sheet_children`, default-on). At that pin's
live signoff, a cold search by a child's own name through the site's
two-order query (`odessa_tool/site.py` literal `given surname` /
`surname given` phrases) returned `match_status=matched` with 0 facts in
34 requests -- the child row carries no surname, and neither exact-order
phrase can match it. The same pin's parent-route cold crawl reached both
fixture child rows as terminal subjects:
`children_bound=2/2 identity_signals=10 distinct_person_ids=2/2
facts=429 requests=126 collections=16`. The two runs measure different
things: the own-name search exercises the site's query semantics, while
the terminal-subject enqueue is exercised by a parent-route crawl. At the
v0.4.0 tag the site gained the third, proximity query (section 93), and
the operator-run spike at the tag recorded a cold crawl by a child-only
record's own name landing that person's own facts -- so the own-name
search is the right live vehicle on the tag and was the wrong one at the
old pin.

**Checklist (durable member-work item; name-free).** Before any
member-side live signoff of child reachability:

1. Name the pin and its own-name query construction first -- the query
   list is the thing under test (`search_all_categories`; at the tag the
   two exact orders plus the proximity query).
2. A live cold child-own-name search that returns `matched` with 0 facts
   does not disprove a member-side terminal-subject enqueue: the enqueue
   is exercised by a cold parent-route crawl, never an own-name search.
3. Record both runs name-free -- status, request counts and bound-row
   counts only (`matched`, `children_bound`, `facts`, `requests`,
   `collections`); the subject identities never enter a tracked file.

**Reproduction.** Live, name-free: (a) a cold crawl rooted at the parent
subject with `search_family_sheet_children` default-on at the pin -- the
`children_bound`/`facts`/`requests` summary line; (b) a cold crawl rooted
at one child-only subject's own name -- `matched` with 0 facts at the old
pin. On the v0.4.0 tag the own-name shape (b) is the spike: a cold crawl
by the child-only record's own name lands that person's own facts
(env-gated operator evidence, name-free).

**M002 closeout (recorded once, E11).** Member `odessa-search-tool`,
branch `gsd-path/odessa-mcp-M002` (base `3b6093f`, reviewed head
`5b863576`): disposition recorded in the program member-lock -- withdrawn,
owner ruling 2026-12-02; PR #1 closed superseded; content not landed
upstream. Per INTENT C5 (owner ruling 2026-12-04) the closeout is
documentation-only: the branch `gsd-path/odessa-mcp-M002` is RETAINED on
the upstream remote, and the upstream filings -- the `.gitignore`
`verification-fixtures.json` line, the revised feature-request document,
and the live-signoff checklist item -- are PREPARED at the v0.4.0 tag
with publication deferred: no PR filed, no push, no remote mutation.
This note is the single record of the disposition; the execution is never
repeated and this record is never re-written (E11).

### 94b. M081/S01: Zebt/Sept canonical direction and verdict durability (2026-12-05)

The curated `["Zebt", "Sept"]` surname group was first landed with **Zebt**
canonical. That changed `person_identity_key` for a reviewed Sept-spelling
marriage in the reviewed corpus: the zero-request verdict gate
reported `correct_total=4766`, `correct_found=4764`, `correct_lost=2`
(both lost facts are `marriage_place`/`marriage_year` for the same reviewed
couple, reason `person-absent`). The sidecar's legacy
`stable_key` carries the old surname spelling, so the verdict migration
cannot re-anchor it by content; the canonical direction itself is the
binding.

The group is now **`["Sept", "Zebt"]`** (D242): Sept is the spelling
already present in the reviewed ground truth, so keeping it canonical
preserves the reviewer's fact bindings while still folding both spellings
into one identity -- the milestone's actual goal. Zebt-first was an
arbitrary plan choice, not a data requirement. With the flip the verdict
gate is green (4 passed, 721s) and the bounded full suite passes
(5,079 passed, 2 skipped, 1 deselected, 2 xfailed).

Operational note for any future surname-variant group: the canonical
(first) spelling is part of the durable verdict key. Prefer the spelling
already present in `tests/golden/ground_truth_baseline.json` and the
reviewed sidecars, or run a deliberate verdict re-anchor before landing
the group.

## 96. Backlog (bug): the legacy narrative PATTERNS scanner still attributes a chronicle row's relatives to the crawl subject (M082/S03, 2026-12-06)

**The finding.** The CHRONICLE registry projection (M082/S03) is review-gated
by construction: `_project_chronicle_records` emits the subject's own dated
`PersonFact` plus `CandidateFact` rows and never a `ParentChildFact` or
`MarriageFact` (D208). But `extraction.extract_relatives` also runs its
pre-existing narrative `PATTERNS` scanner over *any* document text before the
non-Bessarabian seam, and a chronicle row's relation clause (`, daughter of X
and Y, married Z`) matches those patterns. Read for a subject in row *n*, the
scanner can therefore emit `RelationCandidate` rows naming people from row
*n+1* -- e.g. the next row's father as the subject's parent -- and
`crawl.process_search_hit` resolves them into graph nodes and edges. Measured
on a three-row synthetic chronicle (three rows, seven stated edges): the
registry projection produced 1 person fact + 3 candidates and zero
relationship facts, while the PATTERNS path produced 4 candidates (3
parent-child, 1 spouse) and the engine graph held 5 people.

**Why it is not a CHRONICLE regression.** The behaviour predates the
milestone: the document shape classified as core `PROSE` before S01, and
`_is_psl_prose_layout` (the D053 withholding gate) returns False for both the
old and the new classification because the chronicle anchor is given-first
`, born`, not PSL's `Surname, Given`. So the scanner behaved identically on
this text before CHRONICLE detection existed.

**Why it matters anyway.** D053's stated defect class -- "a phrase in the row
is a statement about that row's anchor, not about the crawl subject" -- is
exactly this case, and a chronicle compilation is now a recognised format
whose whole contract is subject-relative. The fix belongs in the D053
withholding set (teach `_is_psl_prose_layout`/the prose-layout gate that a
CHRONICLE document's rows each open with their own anchor), not in the
registry projection, and it must be measured against the operator floor
because it can drop pre-existing edges.

**Where this is pinned.** `tests/test_non_bessarabian_chronicle.py` asserts
the registry seam's zero-relationship-fact contract directly
(`test_the_registry_projection_builds_no_parent_child_or_marriage_fact`,
`test_the_relationship_fact_lists_stay_empty`) and documents this residual in
the extraction-seam test's docstring. Fixtures are synthetic (INV-05).

## 97. Closeout audit follow-ups from M082's review/security/tester pass (2026-12-06)

**The finding.** The closeout validation was re-recorded after fresh
review/security/tester audits; none blocked (verdicts APPROVE / LOW-risk),
but four non-blocking items were deliberately left for follow-up rather than
fixed mid-closeout:

1. **The `chronicle-row-unreliable` drift guard is still behaviorally
   unguarded.** The guard (`parsers_chronicle.py` ~line 727, `if not records:
   raise ChronicleRefusal(REFUSAL_CHRONICLE_ROW)`) is reachable through a
   measured path: `_CHRONICLE_ROW_RE` accepts digit-tainted name tokens
   (`Anna2 Mustermann, born`) and clears the detector's 3-row floor, while
   `_usable_given_first_name` rejects them, so detection-claims-but-no-records
   is reachable and refuses by name. The only tests pin the constant string
   and the adapter's mapping; no test feeds a real text that clears detection
   yet yields zero records. (S02/S03 known limitation, re-measured at
   closeout; the exact repro is a digit-tainted row plus clean sibling rows.)
2. **INV-05's always-on audit is blind to given-first rows.**
   `scripts/scan_personal_data.py` `extract_row_names` (lines ~469/~525) only
   extracts sheet-label rows and register `SURNAME, Given` pairs; a given-first
   chronicle row (`Anna Mustermann, born ...`) extracts zero names
   (`extract_row_names(CHRONICLE_TEXT) == []`), so the four M082 files without
   a per-file token guard (`test_non_bessarabian_chronicle.py`,
   `test_crawl_chronicle_acceptance.py`,
   `test_format_registry_integration.py`,
   `test_non_bessarabian_format_registry.py`) rely on the operator watchlist
   scan, which skips loudly when the watchlist is absent; only
   `test_registers_chronicle.py`'s structural pool guard covers a given-first
   shape today. Fixtures are synthetic now; the risk is a future real surname
   re-entering a given-first row.
3. **`parse_document`'s refusal docstring enumeration is stale.** It lists
   ewz/gedlist/cem/spouse/renz/otherh/glueckbm and omits CHRONICLE (and the
   other M071 satellites' vocabulary); pre-existing drift M082 extends rather
   than introduces (odessa_tool/non_bessarabian.py ~line 834). Either extend
   the list or replace it with a pointer to each module's refusal constants.
4. **`CandidateFact.subject_name`'s docstring says "the person the crawl was
   reading the document for", but for parent-child candidates every gated
   projection (WAR/GLUECKBM/PROSE and now CHRONICLE) sets `subject_name` to
   the parent (`odessa_tool/non_bessarabian.py` ~line 3438).** The S04 test
   pins the parent-anchored convention, so the code is right and the
   docstring is misleading (odessa_tool/candidate_facts.py ~line 193).

**Why it matters.** 1 and 2 are the only paths by which a tracked fixture
could carry a real given-first name without the always-on audit noticing (the
watchlist scan is the second line of defense and is per-clone). 3 and 4 are
documentation drift that costs the next parser milestone an hour each.

**Where this is pinned / measured.** Tester audit of M082 closeout
(2026-12-06): suite 208 passed on the six M082 test files, twice, byte-stable;
INV-02/INV-03 guards confirmed present per file; census battery asserts
CHRONICLE registered but has no per-format CHRONICLE candidate-yield counter
test (fold into 1 when touched). Security audit: no I/O/network/shell/crypto
surface added, regexes quantifier-bounded (no ReDoS), refusals fail-closed,
INV-02/INV-03 hold, fixtures synthetic, log lines name-free (one pre-existing
observation: the shared seam DEBUG line logs the document URL, which could
embed a name in a path -- pre-existing convention, not M082).

## 98. The verdict-gate replay was missing the M085 rollback pin, not a stale cache (M088/S01 + M085, 2026-12-07)

`tests/test_verdict_ground_truth_gate_real.py::test_real_corpus_gate_pins_floor_and_baseline`
failed on the operator machine with one honest cache miss
(`POST .../hsearch`). The first write-up of this section blamed a stale
operator cache. That was wrong: the reviewed corpus replay is fully covered
once BOTH default-on search features are pinned back to the cached
traversal shape. The gate pinned only the M088 alternate-surname rollback;
the M085 surname-less child derivation (default-on, stacked underneath this
milestone) was unpinned, and `scripts/verdict_ground_truth_gate.py` did not
forward its flag at all.

Resolution (in this milestone's branch, because it is where the gate
script gained its own rollback): `--no-derive-child-search-subjects` is
forwarded through the gate to `scripts/reexport_cache_only.py` and pinned
in the gate test next to `--no-alternate-surname-search`. Measured on the
reviewed corpus with both pins: the zero-request replay completes
(0 cache misses, 0 live requests) and the production gate path scores
`correct_lost == 0` -- every reviewer-verified fact is still found by the
current engine (5,296 of 5,296; recalls 15 of 15 found, 0 open work).

Operational note for any future default-on search feature: the zero-request
replay contract is a SET of pinned rollbacks, one per default-on behaviour
that appends queries. A new feature must add its own forwarding flag and
pin it in the gate test in the same milestone, or the operator floor goes
red and someone will blame the cache. Re-warming the cache with live
requests would have hidden this instead of fixing it.

## 99. M081 family-fragment acceptance: the death-side retract, the deferred-claim restore, and the measured cluster before/after (2026-12-07)

**The measured defect.** One father's lone 1864 death row contradicts his own
dated children: nine children born 1865-1881 name him in the birth registers.
On the original crawl order the gate withheld those children's edges against
that death (`withhold-edge reason=parent-death-before-child-birth`) and the
family fragmented: the children exported on a husbandless FAM carrying 9
children while the stated marriage FAM carried 1 (INV-03 was rejecting the
edge, but the death was the fact that cannot be true).

**S01 - the death retract** (`_retract_death_contradicted_by_family`,
post-crawl, always-run): a LONE stated death (exactly one statement; a second
document restating the same year corroborates it) is withheld when at least
two children are dated beyond the one-year posthumous allowance, each edge's
only failure is the death arm, and the children's winning birth statements
cite at least two distinct documents other than the death's own.
Inv-03 shape: the death facts + provenance + tally are withheld, the person
and edges stay, one explanatory note on the person. Measured on the corpus
replay: 3 deaths withheld (`P9` stated 1864, `P75` stated 1906, `P211`
stated 1861 - ledger lines with the contradicting children listed).

**S03 - the deferred-claim restore** (the terminal half, order-independence):
the crawl refuses a parent edge the moment the parent's then-recorded death
contradicts the child's birth, so a family read death-first loses the later
children's edges even after the death is retracted. Those claims are now
stored exactly as stated (`DeferredParentChildClaim`: endpoints, the row's
own evidence + parent statement, the refusal note) and re-appraised by
`_restore_deferred_parent_child_claims` after the retract, on the final
graph: re-check `check_parent_child` + `check_structural_integrity`,
re-add a qualifying edge, remove the refusal note, ledger
`action=restore-edge reason=deferred-parent-death`. An uncontested early
death still refuses; a contested death (M081/S02) still restores without
retraction; a third-parent/graph-cycle edge stays refused; claims a merge
re-points follow the merge; second reconcile returns `[]`. The retraction
itself still counts recorded edges only (deferred claims are not evidence),
which keeps the pre-M060/S06 `reattach_death_before_family=False` rollback
byte-identical to its acceptance shape
(`tests/test_death_before_family_reattachment.py`). A row whose pair is
already linked from other evidence is no longer refused a second time (the
refusal note would claim an edge the graph holds). INV-03 shape everywhere:
a failed check rejects the edge or the fact, never the person.

**Measured before/after on the M081 replay corpus A** (202 INDI -> 637 INDI
closure; sizes changed because the repair adds edges, not the threshold):

| closure FAM | before (engine1, 202 INDI) | after (engine4, 637 INDI) |
|---|---|---|
| couple FAM | `@F5@` father `@I202@` b.1844/d.**1864**, 1 child (b.1864) | `@F5@` father `@I603@` b.1844/no death, 10 children (b.1864-1881) |
| husbandless mother FAM | `@F38@`, 9 children | gone |
| mother one-child FAMs | `@F37@`+`@F39@`+`@F40@` | `@F99@`(`@I542@`)+`@F100@`(`@I311@`), 1 child each |
| father candidates | 3 | 3 |
| mother's children off the couple FAM | 11 of 12 | 2 of 12 |
| ledger | withhold-edge only | 3 withhold-death, 19 restore-edge |

Closure sizes by generation: 228 INDI (death recorded, edges withheld) ->
636 (death retracted, recorded edges survive) -> 637 (deferred claims
restored).

**Remaining INV-02 residue (documented, not fixed):** the two off-couple
children sit on FAMs whose husbands are same-named candidates
(`@I542@` b.1835/d.1918 with five FAMs, `@I311@` dateless) - exact-name
identity matching cannot split a same-named spouse with no distinguishing
birth data; and that same `@I542@` holds a second candidate's own
multi-wife surface (`@F110@`-`@F113@`, `@F24@`) inside the cluster census.

**Census / provenance.** `scripts/m081_acceptance_census.py` now keys its
baselines on the export's own subject digest (`corpus_id`, the committed
verdict-golden formula) instead of an INDI threshold - the repaired closure
grew past the old threshold and was mis-keyed onto the other subject's
ceilings; ceilings are the engine4 replay's own measurements. Both replay
censuses hold every gate exit 0 with CLEAN provenance (the engine4 replay's
per-subject export directories under `odessa_results/M081_closure_replay_engine4/`,
one closure + review index + report each; 0 cache misses, 0 live requests,
`validate_gedcom` exit 0). Replay flags
pinned to the zero-request shape: `--max-tree-search-depth 1
--max-generations 5 --max-requests 5000 --no-alternate-surname-search
--no-derive-child-search-subjects --gedcom-export-all`.

**Pinned by:** `tests/test_family_consistency_event_linking.py` (retract
battery 5.8 + deferred-claim battery: restore after retract, contested-death
restore composition, uncontested-death refusal, third-parent refusal,
idempotency), `tests/test_crawl_birth_death_child_linking.py` (crawl-level
order-dependence acceptance: the death-first order ends in the same graph as
the edge-first order, and the restore is on the name-free ledger),
`tests/test_m081_acceptance_census.py` (digest-keyed auto selection,
cluster ceilings, `children_off_couple_fam`).

## 100. M081 family-fragment acceptance (2026-12-06)

**What was measured.** In the 2026-12-04 closures the target couple was
rendered as four FAMs — the stated marriage, a split-off daughter, an
inferred marriage pairing the father with his own mother, and a duplicate
marriage under the alternate surname spelling — plus a duplicate child
given-name-variant node. S01 (mother-cell surname fold + grandmother-as-mother
withhold), S02 (birth-death child linking + contested-death edge survival)
and S03 (cache-replayed re-export) collapse it. The two real research
surnames appear only as the sanctioned one-literal-per-line form used by the
S01/S02 acceptance tests:

```
_SURNAME_A = "Zebt"
_SURNAME_B = "Sept"
```

Everything else here is ids, years and counts.

**Cluster assertion** on the repaired replay closures
(`odessa_results/M081_closure_replay/`, regenerated 2026-12-07 through the
post-S01/S02 engine):

| cluster fact | corpus A (637 INDI / 202 FAM, `corpus_id 53621d352da2`) | corpus B (524 INDI / 165 FAM, `corpus_id d4df2f7c1d91`) |
|---|---|---|
| mother nodes | 1 `@I2@` b.1842 (both spellings folded, "Also seen as") | 1 `@I143@` b.1842 |
| father nodes | 1 `@I603@` b.1844 (of 3 husbands) | 1 `@I142@` b.1844 (of 1) |
| {father,mother} FAMs | 1 `@F5@` | 1 `@F80@` |
| children on that FAM | 10 of 12 (2 off, documented residue, ceiling 2) | 3 of 3 (0 off) |
| inferred spouse-pair FAMs | 0 | 0 |
| duplicate child given-name-variant groups | 0 | 0 |

The pre-repair corpus A closure carried the fragmentation as `@F5@` (the
stated marriage, 1 child, father b.1844/d.1864), a husbandless mother FAM
`@F38@` (9 children) and three one-child mother FAMs
`@F37@`/`@F39@`/`@F40@` — 11 of 12 children off the couple FAM. The repair
moves 10 of 12 onto `@F5@`; the remaining 2 are the same-name-candidate
residue, not the four-FAM shape.

**E1–E6 before/after** (baseline = the 2026-12-04 table in
`docs/export-consistency-findings.md`; after = the M081 replay census):

| class | corpus A base → after | corpus B base → after |
|---|---|---|
| E1 remark-shaped names | 0 → 0 | 0 → 0 |
| E2 death-before-birth | 0 → 2 | 4 → 5 |
| E3 wife-slot but SEX=M | 0 → 0 | 0 → 1 |
| E4 parent-child gap <= 0 | 0 → 0 | 0 → 2 |
| E5 max FAMS | 4 → 8 | 17 → 19 |
| E6 duplicate name+birth groups | 1 → 25 | 12 → 10 |
| E6 identical-_STID splits | 0 → 10 | 5 → 3 |

E1 is 0 in both. E3 and E4 are 0 on the affected corpus A closure; corpus B's
E3=1/E4=2 is not a regression because the archived 2026-12-04 corpus B GEDCOM
itself measures E3=1/E4=4 under the same counters (the older table's zeros
predate the tightened definitions), so the replay sits at or below its own
baseline. The E2/E5/E6 absolute counts rise because the repair restores
withheld edges (corpus A 209 → 637 INDI), so the census gates them against
per-subject post-M081 ceilings keyed by the export's subject digest
(`corpus_id`), not the 2026-12-04 absolute numbers; none exceeded its
measured ceiling.

**Replay provenance.** `scripts/reexport_cache_only.py` re-ran both closures
with zero live requests (a raising transport sentinel makes one structurally
impossible). Corpus A: 11,538 cache hits / 0 misses; corpus B: 13,643 / 0;
both `report_*.json` carry `exit: 0` / `live_requests: 0` / 0 search-log
live-request lines, and both closure GEDCOMs pass `validate_gedcom`. **Both
replays are CLEAN, not degraded** — no miss was served, so the degraded
`--on-miss empty404` branch was never exercised.

**Instrument.** `scripts/m081_acceptance_census.py --export-dir <dir>` is the
read-only, name-free acceptance census (ids/years/counts only). It re-reads
`report_<base>.json` to classify CLEAN/DEGRADED/FAILED, asserts the one-FAM
cluster and every E-class gate, prints the full counts either way, and exits
0 only when all hold. Pinned offline by
`tests/test_m081_acceptance_census.py`.

## 101. Release v0.5.0 (2026-12-07)

The third published release, carrying seven milestones — M078
(spouse-edge prose-spouse gate), M080 (identity disambiguation), M081
(register family fragmentation repair, accepted in §100), M082 (the
CHRONICLE chronic parser), M085 (surname-less child terminal-subject
derivation), M088 (married-name search semantics) and M089
(machine-readable crawl telemetry) — plus the GEDCOM export-history and
semantic-diff tool. The package version moves to 0.5.0
(`pyproject.toml` and `odessa_tool/__init__.py`). The release commit is
gated by the full offline suite — 5406 passed / 2 skipped / 2 xfailed in
13:18 — and the release is
tagged `v0.5.0` and pushed upstream on the operator's consent. The
user-facing record is `CHANGELOG.md` under 0.5.0; milestone detail lives
in §§94a–§100, the M085/M088 rollback flags and the M089 telemetry
artifacts are documented in the README, and the `odessa-diff`/history
snapshot semantics in the README's "Diffing and versioning exports"
section. No CLI flag is added beyond the two documented rollback
switches; every default-on behaviour keeps its named rollback.

### 101.1 — What the release carries

- **Added.** Every written GEDCOM carries a `1 NOTE tool-sha <git-sha>`
  header (a standard `NOTE`, not a custom tag, so Gramps imports it
  warning-free) and is copied into `<output-dir>/history/` under a dated,
  sha-tagged filename; `odessa-diff` (console command;
  `scripts/gedcom_diff.py` is the same from a checkout) diffs two
  exports semantically, keyed by stable `_STID` and parent-pair FAM
  anchoring, ignoring renumbering. CHRONICLE narrative village
  compilations are content-sniffed and parsed into dated subject facts
  and parent-child/marriage candidate facts behind the review gate, with
  the §96 legacy-scanner residual still open. A bare child row's
  (given, family-surname) pair is derived and the child searched as a
  terminal direct subject (M085, default on). A searched person's
  recorded `geb.`/`verh.` surname is searched again as a terminal direct
  subject (M088, default on). Three counts-only JSON artifacts are
  written beside the export on every run (M089):
  `<base>_search_outcomes.json`, `<base>_fetch_outcomes.json` and
  `<base>_run_summary.json`; a write failure is one WARNING.
- **Fixed.** The M081 family-fragment repair: a contested death is
  retracted and the parent-child claims deferred on it restored after
  the crawl (acceptance in §100). The M080 composite identity split key
  (exact rejoin on every stated datum) and the self-as-parent split for
  a dateless same-named child riding its father's identity (§94a). The
  M078 prose-spouse withhold: search hits processed on their snippet
  alone and PROSE-layout list rows mint no spouse edge. A same-surname
  married-name variant group re-keys to one canonical spelling so
  re-crawls preserve verdict bindings.
- **Changed.** The INV-05 pre-commit gate also scans commit messages,
  and its exact full-name matching tolerates plural forms (unigrams and
  bigrams).

Deliberately out of the user-facing record: the §98 verdict-gate replay
pin (review tooling), test/docs commits, open residuals (§96 backlog,
§94 deferred classes) — they are not user-facing behaviour.

## 102. Backlog (finding): place-group cross-link candidates from the 2026-12-08 multilingual village-name research (2026-12-08)

**The finding.** A per-village research pass over all 373 approved
place-spelling groups (`docs/place_groups_review.txt` canonicals) —
one row per group carrying the German transcriptions, the imperial-era
Russian / interwar-Romanian / modern-Ukrainian / Polish names, source
citations and an H/M/L confidence grade — is delivered as
`docs/village_names_review.md` (81.5 KB, 373/373 rows resolved, no
person names, INV-05-safe; untracked until the operator decides to
commit it). Eleven clusters emerged where **multiple approved groups
resolved to the same historical village**, which is the exact defect
class the review file exists to repair (its header rationale: when the
Koblenz sheets and the registers spell one person's village
differently, the person splits into two nodes — the same split happens
across groups, just less visibly).

**Measured rescue arithmetic (dominated by cluster 1).** An earlier
conversational estimate ("~1,500+") was wrong; the measured sum is:

* Confident (H evidence, two independent sources per row): **291
  records stopped being stranded** — Posttal(+148) + Altposttal(+11) +
  Malojaroslawetz II(+87) folded into Alt Posttal(+729) = 246;
  Mischuna(+9) + Mintschuna(+5) into Slabotka(+42) = 14;
  Raschkani(+15) + Rischkanofka(+3) into Rischkanowka(+97) = 18;
  Kloestiz(+3) into Kloestitz(+901); Posharek(+3) into Poscharek(+6);
  Sophiefka(+7) into Sofiewka(+68) = 291.
* Conditional on weaker evidence: Elinow Bereske(+3), Neu Dubitsch(+3),
  the Brisk-spelling family Britsche(+14)/Bristscha(+8)/
  Brischtsche(+12)/Bryszcje L(+6), Karolinow(+7) — ceiling ~344.

**Anti-merge finding (important).** `Sofiental`(+450) and
`Sofiewka`(+68) look like the same village via the GRHC master table
("Sofiental → Sofiewka/Carpenko"), but the researched villages differ:
Sofiental f.1862 Bolhrad (= Sofiyivka) vs Sofiewka f.1892 Kahul (= Sofievca,
Taraclia). Do **not** merge them on current evidence; the +68 group
pairs with `Sophiefka`(+7), not with Sofiental. Birth place is an
identity discriminator (INV-02's neighbourhood): a wrong merge here
would fuse two real villages and every person recorded against them.

**Cluster-7 evidence pass (2026-12-08) — anti-merge CONFIRMED; one
applied merge REVERTED.** The follow-up research reached a decisive
verdict (DIFFERENT-VILLAGES): GRHS carries two separate village records
(Sofiental: Akkerman district, founded by Liebental colonists, Russian
name Stawrowa; Sofiewka: Kahul district, f.1892, parish Albota,
"purchased the land from the estate owner of Aswadurow" — *Homeland Book*
p. 51); the Bessarabiendeutscher Verein index carries
two distinct entries (Sofiental 1863, 343 Germans in 1940; Sofiewka
1892, Sofieni/Sofievca, 759 Germans in 1940); de.wikipedia places
Sofiental at 46°2′57″N 30°17′22″E (Bilhorod-Dnistrovskyi raion,
f.1863 "auf Anordnung der Gräfin Sofia Demidow" — Berthold Mayer,
*Sofiental 1863–1940*, 1973) while ro.wikipedia/en.wiki place Sofievca
in Taraclia, Moldova (1892, Albota parish) — roughly 130 km apart.
The **Sofiental → Carpenko/Sofiewka row in the NDSU GRHC master table
is itself the wrong mapping** (its own rows keep the two apart), so
that table's alternate-name field must not be propagated. Additionally,
the Sophiefka(+7)-into-Sofiewka(+68) join that this section earlier
counted as confident was **REVERTED**: the evidence pass found no
positive Bessarabian tie for the spellings "Sophiefka/Sofiefka" — web
attestations belong to places outside Bessarabia (notably a
Lutsk-district settlement per the Jewish Encyclopedia), and the corpus
carries Volhynian records, so the pair stays split pending a
corpus-record check of the +7 rows' documents. Group count after the
revert: **364**.

**The nine confident clusters and how to verify.** Pick each up cold
with the evidence chains in the review doc's "Cross-link candidates"
section; primary sources to confirm are the NDSU GRHC master table,
GRSL village pages, the JewishGen Bessarabia Geographical Dictionary
(1924 official-form rows), D. Wahl's village lists, the Diesendorf
Ortslexikon, and bessarabien.de's colony register edits. The edit
procedure is the review file's own "HOW TO EDIT" header (merge two
groups = join the two lines; re-run the +N rescue count after). The
strongest cluster also fixes a related defect: the +87 group's
canonical (`Malojaroslawetz II`) is a **Soviet-era spelling** of
Alt-Posttal, i.e. the corpus already carried a Russian-language
spelling as a separate group — the review file's transcription-only
assumption does not hold for post-rename spellings, which is worth a
rule note in the review file's header when this is worked.

**Where this is pinned.** `docs/village_names_review.md` — the 373-row
table (per-row sources and confidence) and its trailing
"Cross-link candidates" section carrying the eleven clusters with the
full evidence chains. This section records only the measured summary
and the anti-merge finding.

**Disposition (2026-12-08, operator-approved).** The seven confident
merges are APPLIED: `place_groups_review.txt` and the synced
`place_groups` in `name_variants.json` now carry 363 groups (ten lines
absorbed; rescue totals re-summed per line; the sync gate's three
invariants verified with the real `normalize_name`). The era-rename
rule amendment is in both files' comments. The five conditional
clusters (7–11) stay SPLIT pending the evidence pass recorded below.

**Evidence pass results (2026-12-08, three research agents).** Cluster
7: RESOLVED — anti-merge CONFIRMED (Sofiental f.1863 Akkerman/Bilhorod
vs Sofiewka f.1892 Kahul/Taraclia; GRHC's "Carpenko/Sofiewka" alternate
field is the wrong mapping), and the Sophiefka(+7) join was REVERTED
(no positive Bessarabian evidence; web attestations are a
Lutsk-district settlement) — 364 groups after the revert. Cluster 8:
KEEP-SEPARATE — "Elinow Bereske" is Helenów-Beresk (Kirchspiel
Tortschin, Horochów/Vladimir-Wolhynsk), a different settlement from the
bare Elinow spelling (which on its variant set is best matched to the
Ewelinow/Pryvitne, Dubno colony) and from the Torczyn-area Helenów;
three distinct places, no merge. Cluster 9: BOTH-QUALIFIERS-REAL — the
1921 Polish gromada list carries Dubiszcze Nowe (48) and Dubiszcze
Stare (44) in one gmina and the SGGEE coordinates sit ~1 km apart; the
corpus "Neu-" spelling is correct as it stands. **Clusters 10–11
evidence pass (same day, same pass).** Cluster 10: Britsche and
Bristscha are the SAME village as the Brischtsche/Bryszcze complex —
no reference index carries an independent Britsche*/Bristscha* colony
and the church-register cross-reference "Brischtische s. Bryszcze
(I, II), Kniahininek, Łuck" shows the drift already in clerk practice;
caveat: a tiny Dubno/Młynów Брищі exists under a different spelling
family. Cluster 11: Karolow and Karlinow are one colony (Diesendorf's
КАРОЛИНОВ = Каролино-Дерман, Novograd-Volynsk/Kurnen, today
Червоноселка; Stumpp's index has exactly one "Karolinow, Kirchspiel
Shitomir" and neither other form), while Karolin and Karlinowka are
provably different colonies. Both verdicts
reached the same bar as the seven applied merges, and on the operator's
approval they were **APPLIED (2026-12-08)**: Brischtsche I now carries
the whole Bryshche complex (+63: +12 Brischtsche, +14 Britsche, +8
Bristscha, +6 Bryszcze L; unnumbered spellings most plausibly Bryszcze
I, caveat recorded on the line), and Karolow carries
Karlinow/Karolinow/Carolinow (+22). Karolin and Karlinowka stay
separate (provably different colonies). Group count after all
dispositions: **359**.

**PR #27 refinement (2026-12-08).** On top of the applied dispositions,
the ambiguous bare spelling `Malojaroslawetz` is **ungrouped** (PR #27,
operator-approved): it could be either colony's Soviet rename, and
silently attributing it to Alt-Posttal was exactly the false-merge PR
#27 warns about. Final mapping: `Malojaroslawetz II` = Alt Posttal,
`Malojaroslawetz I` = Wittenberg, bare `Malojaroslawetz` matches only
itself — a duplicate is better than a false merge (INV-02). The era
renames keep their directional group membership, now pinned by
regression tests (`test_normalize_place_maps_era_renames_to_their_colonies`).
Group count unchanged at **359**.

## 103. Backlog (feature): a --preferred-village-name-language flag for the village-name resolver (2026-12-08)

**The finding.** `scripts/village_name_lookup.py` resolves any known
German/Russian/Romanian/Ukrainian/Polish spelling against the
multilingual village table `docs/village_names_review.md` and selects
the German name (the stored/exported naming). The table already
carries every language form, but nothing lets the operator choose a
different preferred language for display, filter terms, or the
eventual export naming.

**Ask.** A default-on German, operator-overridable switch
`--preferred-village-name-language {german,russian,romanian,ukrainian,polish}`
on the CLI, with the usual named rollback semantics ("German is the
default"): it selects the column the resolver returns as the preferred
name. Selection is exact-name lookup only — never fuzzy (INV-02); the
German name stays the stored/exported naming until a later decision
changes the export contract.

**Dependency.** A machine-readable village-name table (e.g.
`odessa_tool/data/village_names.json`) generated from
`docs/village_names_review.md`, with a drift test guarding the pair
exactly like `docs/place_groups_review.txt` <-> `name_variants.json`.
The lookup helper is the first consumer; the flag is the reason to
package the data.


## 104. Backlog (fix): post-crawl repair for complementary single-parent halves of one dateless same-named child (2026-12-08)

**The finding.** The creation-time fix on
`fix/dateless-same-name-child-coparent` (commit `8a60500`) makes both
parent-side facts of a family sheet mint the same
`distinct-from-{parent}` identity for a dateless child whose canonical
name matches a parent, including when the default identity under the
child's name is an unrelated same-named person from another document.
It also routes the sibling clique to that same child. That closes the
root cause for future crawls.

The post-crawl safety net was deliberately **not** implemented: a graph
already exported by an older engine can still carry the old shape — two
nodes with the same content stable id (`_STID`), one carrying only the
father edge and one carrying only the mother edge (plus the sibling
edges), both dateless and place-only. The existing reconciliation pass
cannot merge them:

- sub-pass 4 (`_duplicate_merge_allowed`) requires the two nodes' parent
  pairs to agree, and one has father-only while the other has
  mother-only;
- sub-pass 5b (same-`_STID` parent-edge re-derivation) requires a shared
  recorded **spouse** and one node carrying **two** parent cells; these
  are child nodes with no spouse and one parent each.

**Ask.** Extend the same-`_STID` repair (or add a new sub-pass) to join
the two complementary halves into one child carrying both parent edges,
without re-crawling. The join may copy the missing parent edge and then
let the ordinary duplicate merge collapse the pair, or merge directly;
reuse the existing edge/provenance/statement machinery rather than
writing a parallel one.

**Guards (all required; a wrong merge is worse than a duplicate,
INV-02).**

- same `_STID`; one node with exactly a father edge, one with exactly a
  mother edge; no direct edge between the pair;
- the two parents must be a **recorded couple** (or the same family
  sheet's stated co-parents), not merely two people who share a child;
- the source family must state **exactly one** child of that name — the
  M050/S02 infant + later same-named-child shape must never be merged;
- neither node carries independent facts (birth/death/sex/occupation)
  that the other does not state; a place-only identity is the intended
  shape;
- zero or several candidate pairs leave the split for a human
  (INV-02/INV-03);
- the edge copy must carry the source row's parent statement and
  evidence, and any topology mutation must bump D085's
  `topology_version`;
- idempotent: after the join the parent sets agree, so a re-run is a
  no-op.

**Why deferred.** The root-cause fix makes this unnecessary for new
crawls; the repair adds a second identity/merge path that must be kept
in sync with the crawl-time gate, and its wrong-merge risk is higher
than the creation-time fix. It needs a corpus replay and golden-count
review before it is safe to turn on.

**Where.** `PersonGraph.reconcile_family_consistency` (sub-pass 5b and
the duplicate-merge ordering), `_rederive_missing_parent_edges`,
`_duplicate_merge_allowed`, and the existing same-`_STID` tests under
`tests/test_same_name_duplicate_rejoin.py` / `tests/test_crawl_same_name_children.py`.

**Verification.** A graph-level test with a synthetic father-only +
mother-only same-`_STID` pair asserts one child with both parents; a
paired test with two genuinely different same-named children of one
couple asserts they stay split; a corpus replay compares
individual/family counts and the same-`_STID` duplicate census before
and after.

## 105. M090/S01 measured record: format-detection memo collapse on the warm cache (2026-12-09)

`scripts/measure_detection_memo.py` replays a bounded cache-only crawl
in-process (no live request is structurally possible) and reads the two
new detection memos' `cache_info()` before exit. On the warm
`.odessa_cache`, a depth-1 replay measured 1,125 satellite-chain misses
(distinct detections) against 770 hits (redundant subject-document
detections collapsed), a 1.68x collapse; the registry-core memo measured
1,125 misses and 1,039 hits, 1.92x. The replay's search gate skips 16
uncached query forms: the warm cache holds one name order per
(name, category), while the current engine issues both exact orders plus
the proximity form, a warm-cache shape difference recorded here so a
future full replay is not mistaken for a bug. Counts only; no names.

## 106. M091/S01 measured record: the register parent-pair scatter reproduces on a warm-cache full-crawl replay (2026-12-10)

`scripts/report_identity_defects.py` counter 19
(`parent_pair_scatter_pairs`, added in M091/S01 T01) counts the shape
section 104 asks to repair: two exported identities that share one
non-empty content stable id, one carrying only a register father edge and
the other only a register mother edge, with both parent-child edges citing
the same non-empty `document_url` -- the record's couple distributed
across two nodes instead of one.

**The replay.** `scripts/reexport_cache_only.py` re-ran the full crawl for
this milestone's pinned review subject under its cache-only sentinel
session (a live request is structurally impossible), tree-search depth 2,
5 generations up, request budget 5,000, `--on-miss empty404` and
`--report-json` into a fresh gitignored export directory
(`odessa_results/M091_replay`; the subject arrives only as runtime
arguments and the export directory is gitignored -- INV-05). Provenance
from the run's own report JSON:

| field | value |
| --- | --- |
| `cache_hits` | 22764 |
| `cache_misses` | 5049 |
| `misses_served` | 5049 |
| `live_requests` | 0 |
| `search_log_live_request_lines` | 0 |
| `degraded` | true |
| `aborted` | false |

So the replay is complete-but-degraded: every budget-consuming request was
a cache miss answered by the 404-like empty response, never a live fetch.
The run's search log records 22,764 `(cached)` lines and zero
`GET  #N`/`POST #N` live-request lines, which is the zero-live-request
confirmation read from the log rather than asserted.

**Why the misses.** The warm `.odessa_cache` holds 61,453 cached POST
search entries covering 3,988 distinct searched names, and their
`sstring` query shapes are 38,774 plain two-token queries and 22,679
proximity (`w/175`) queries -- the current engine's two exact name orders
plus the proximity form (section 105). The replay's crawl reached names
the warm cache never searched (the crawl's search order depends on the
graph it has already discovered, so a fresh replay walks a partially
different name set), and each miss costs a budget slot exactly as a live
request would. The budget therefore ran out mid-queue -- the log's
`Request budget exhausted while searching for ...; finishing this
person's search before stopping` -- at 5,048 used requests and an export
of 11,075 people / 30,239 relationships, rather than the warm run's full
shape. This is the documented `--on-miss empty404` trade-off, not a
countermeasure failure: the degraded flag is produced by the runner, and
the export is never presented above as a clean replay.

**The scatter, measured in that degraded export** (`python
scripts/report_identity_defects.py --export-dir odessa_results/M091_replay`,
exit 0):

```
parent_pair_scatter_pairs 25 of 256 pairs
parent_pair_scatter_refusals: stable_id_empty=0 direct_edge=0 both_parents_one_node=96 non_complementary=130 different_document=5
```

The counted pairs' stable-id digests (sha1 prefix, 12 hex chars, sorted;
the report's `parent_pair_scatter_digests:` line verbatim):

```
02c5bc5b8f50 2cd77197ac84 3aba634ddbb9 3c53cf9b4c97 4528fbd991c6
455becc4d83f 536dcfd650df 57af4363a6f1 6351e5baffeb 683e7e6c05bf
7cbca396309d 89b76607fd4c 8c56c652e510 8ddeb14da3ff a4e13bcde218
af752a7018fb c7c748024879 c7dbb52dd7a2 cd742ba3891f d5163af0b6de
dc5e08af55f5 ddb46a5d63bc ddba6b9e6dcf eef776140b94 fe0f4d6994b3
```

Fifteen of these 25 digests also appear among the 44 distinct digests the
same counter reports on the operator's earlier stored export of the same
corpus (45 counted pairs there, over 44 distinct stable ids) -- the
scatter is the same defect shape in both exports, not a replay artifact,
and the replay reproduces a subset rather than the whole because its
degraded export is smaller.

**What this buys.** Section 104's post-crawl repair now has a repeatable,
name-free reproduction: a warm-cache replay of the pinned review export
plus counter 19's count, refusal split and stable-id digest set. The
repair's acceptance test is exactly these numbers (a full export must go
from 25+ counted pairs to zero, with the
`both_parents_one_node`/`non_complementary`/`different_document` refusals
unchanged), which is what M091/S02-S03 build on. Counts and digests only;
no names, places, urls or document text.

## 107. M091/S01 traced record: the diverging child-resolution site is the per-fact single-parent call (2026-12-10)

Section 106 pins the scatter's reproduction; this section pins **where a
record's parent couple stops being a pair** on its way into the graph, so
M091/S02-S03 can change one site instead of guessing. Everything below is
code shape and counts -- no name, place, url or document text (INV-05).

**The fact path.** `registers.register_candidates` emits two
`ParentChildFact` objects per parsed register row, one father-side and one
mother-side, and each fact carries the row's `co_parent_name` (the
opposite column), `parent_sex` (`"M"` / `"F"`), `parent_cell_only` and
`parent_cell_origin="register"`. Two register layouts do this from a
per-row two-element loop (REG-FM's separate Father/Mother columns and
REG-P's packed Parents column), so every parsed row yields both halves of
the couple as separate facts. `tests/test_m091_resolution_site.py` pins
both loops (loop count, one father side + one mother side, both parent
sexes stated, `co_parent_name` on each emitted fact) from source, not
line numbers.

**The divergence.** `crawl.process_search_hit` calls
`PersonGraph.resolve_child_identity_suffix_for_parent_conflict` at three
sites, and only one of them knows the fact's parent pair:

| call site (shape) | `parent_pair_ids` | `parent_pair_statements` | role |
| --- | --- | --- | --- |
| family-sheet child suffix | absent | absent | per-fact, single parent id |
| primary child-identity-suffix computation | absent | absent | per-fact, single parent id |
| third-parent-rejection split | **passed** | **passed** | pair-aware |

The primary child-suffix computation resolves each father-side and each
mother-side fact *independently*, passing only `parent_person.id` for the
fact currently being processed. The record's pair is assembled
(`fact_parent_pair_ids`, `fact_parent_pair_statements`) but reachable only
at the third-parent-rejection split, which runs after a structural gate
has already flagged a violation. So two facts of one row can take
different identity-suffix decisions -- one routed onto the default
identity that already holds the father-side parent, the other minting or
reusing a different identity for the mother side -- which is exactly the
exported shape counter 19 reports (two identities, one stable id, one
father edge on A and one mother edge on B, same document).

**Pinned by.** `tests/test_m091_resolution_site.py` (8 tests: 4 source
pins plus 4 negative-shape guards; AST / `inspect` based, no line
numbers): the resolver still accepts
`parent_pair_ids` / `parent_pair_statements`; `crawl.py` has at least one
pair-aware and at least one single-parent call site; the sole pair-aware
site is under the `third_parent_rejection` guard (so it is not the primary
computation); `registers.register_candidates` emits both a father and a
mother fact per row with `co_parent_name`. Measured shape at pin time:
3 resolver call sites (1 pair-aware, 2 single-parent), 2 per-row register
parent loops.

**S02/S03 target.** Make the record's parent pair available to the primary
child-identity-suffix computation -- either by feeding
`fact_parent_pair_ids` / `fact_parent_pair_statements` into both per-fact
resolver calls, or by resolving the row's two facts once as a pair and
sharing one suffix -- then prove it against section 106's acceptance
numbers (25+ counted pairs to zero, with the refusal buckets unchanged).
Counts and identifiers only; no names, places, urls or document text.

## 108. M091/S02 measured record: the pair-atomic primary site moves the scatter 25 -> 22, not to zero (2026-12-10)

S02 fed the register row's parent pair into the primary
child-identity-suffix computation (section 107's middle table row) and made
the resolver's entry gate pair-aware, so one row's father-side and
mother-side facts reach the same pair-keyed decision when the pair is
complete. This section records what that did to counter 19 on the same
warm-cache replay as section 106. **It did not reach the acceptance target
(0): the census still counts 22 pairs of 270.**

**The replay.** Same shape as section 106 -- `scripts/reexport_cache_only.py`
for the same pinned review subject, tree-search depth 2, 5 generations up,
budget 5,000, `--on-miss empty404`, into a fresh gitignored export
directory (`odessa_results/M091_replay_s02`; subject only as runtime args,
INV-05), provenance via `--report-json`. Report JSON is byte-identical in
its counters to section 106's run (same traversal, same cache):

| field | value |
| --- | --- |
| `cache_hits` | 22764 |
| `cache_misses` | 5049 |
| `misses_served` | 5049 |
| `live_requests` | 0 |
| `search_log_live_request_lines` | 0 |
| `degraded` | true |
| `aborted` | false |

Export shape: 11,114 people / 30,152 relationships (section 106's degraded
export: 11,075 / 30,239), 5,048 budget slots used. Complete-but-degraded,
never a clean replay.

**Counter 19 before/after** (`scripts/report_identity_defects.py
--export-dir odessa_results/M091_replay_s02`, exit 0):

| measure | S01 baseline (section 106) | S02 (this run) |
| --- | --- | --- |
| `parent_pair_scatter_pairs` | 25 of 256 | **22 of 270** |
| `both_parents_one_node` | 96 | 133 |
| `non_complementary` | 130 | 111 |
| `different_document` | 5 | 4 |
| `stable_id_empty` / `direct_edge` | 0 / 0 | 0 / 0 |
| people / relationships | 11,075 / 30,239 | 11,114 / 30,152 |

Digest set diff against section 106 (sha1 prefixes, sorted): four baseline
digests are gone (683e7e6c05bf, 89b76607fd4c, af752a7018fb, ddba6b9e6dcf),
one new digest appears (ac76cf9b7dcc), and the other 21 carried over. So
the primary-site pair contract repaired part of the surface and perturbed
the rest -- the population itself moved (256 -> 270 pairs) because the
export shape changed, so the buckets are not a strict subset/superset
comparison.

**Residual.** 22 counted pairs survive with exactly the shape the counter
documents: one register father edge on one node, one register mother edge
on a same-identity sibling node, both citing the same document. Section
107's third call site -- the family-sheet child suffix in the
`person_facts`/`children_parents` path -- is still single-parent and is the
remaining pair-blind site; S02's scope deliberately left it (planned for
S03). The acceptance target for the slice is therefore NOT met by S02
alone: the before/after is 25 -> 22, and a further site (or the record's
pair arriving on that path) is required to reach zero. Counts and digests
only; no names, places, urls or document text.

## 109. M091/S02 traced record: counter 19 is a pcf surface, and only 4 of its pairs are register-backed (2026-12-10)

Section 108 left the S02 residual at 22 of 270 counted pairs with no
diagnosis. This section pins what those 22 actually are, with a new
instrument rather than an inference, and changes the milestone's
acceptance reading. Counts, class names and digests only (INV-05).

**The instrument.** `scripts/report_identity_defects.py` counter 20,
`parent_pair_scatter_register_pairs`, is the register-backed SPLIT of
counter 19. Counter 19 classifies a pair from the export CSV alone and
therefore cannot say which parser produced an edge: every parent-child
fact routed through `crawl.process_search_hit` stamps
`pattern_name="family_sheet_parent_child_fact"`, whether the fact came
from a register parent cell or from a family sheet. Counter 20 reads the
pair's shared document out of the `<base>_review_documents` store that
sits beside the export and asks the crawl's own class detector,
`registers.is_columnar_register` (D053), plus the three row parsers
(REG-FM `_parse_rows`, MARR `_parse_marr_rows`, REG-P
`_parse_reg_p_rows`). Only a document that passes the class test AND
yields a row is `register_table`, the one class counted as
register-backed: without a parsed row, no register parent-cell fact can
exist, so a zero is a proof and not an assumption. The other classes are
`register_table_no_rows`, `no_register_table`, `document_absent` and
`no_document_store`; the full histogram always prints, so a zero is
explained. A header-based test would be wrong here: REG-P packs both
parents into one `Parents` column and carries no Father/Mother header,
so the header scan calls a REG-P register a non-register.

**Before/after on the two M091 replays** (same export dirs as sections
106 and 108):

| measure | S01 baseline | S02 |
| --- | --- | --- |
| `parent_pair_scatter_pairs` | 25 of 256 | 22 of 270 |
| `parent_pair_scatter_register_pairs` | **4 of 25** | **4 of 22** |
| document classes | `register_table=4 no_register_table=21` | `register_table=4 no_register_table=18` |
| register-backed digests | `3c53cf9b4c97 455becc4d83f 6351e5baffeb 7cbca396309d` | identical |

So the S02 pair-atomic work moved three **non-register** pairs out of the
counted set and changed **no register-backed pair at all**: the four
register-backed digests are byte-identical before and after. The
slice's zero target was measured on a population that is 82% family-sheet
documents, which is why S02 could not reach it.

**Which site each residual belongs to.** An instrumented cache-only
replay (a temporary monkeypatch around `PersonGraph.add_relationship` and
the resolver, ids hashed, no names logged; the export it produced reads
identically -- 22 of 270, 4 register-backed) recorded every resolver
call with its caller site:

| resolver site | calls | returned a suffix |
| --- | --- | --- |
| `process_search_hit:3339` -- family-sheet child suffix (single-parent) | 22,050 | 271 |
| `process_search_hit:4177` -- primary child-identity site (pair-aware since S02) | 17,973 | 2,056 |
| `process_search_hit:4536` -- third-parent-rejection split (pair-aware) | 1,840 | 1,035 |

Complete-pair calls at the primary site split as
`gap=False recorded=2 statements=2` -> 6,438 merges, `gap=True recorded=2`
-> 1,681 splits / 717 merges, and 65 calls where the **id pair is complete
but the statement pair is not**, which fall to the node-id/name-keyed
suffix instead of the statement digest. That last group, plus rows T02
exempted on the generation-correcting path and rows whose co-parent cell
never resolved into the pair, is where a row's two facts can still reach
two different suffix vocabularies -- the live residual mechanism. A pure
graph-state-drift reading is weaker: all 22 counted pairs have identical
names, birth years and birth places on both nodes.

**Acceptance reading from here.** Counter 19 stays as it is (its
population and refusals are pinned and unchanged, and the new tests assert
counter 20 is a split, not a rescore). The register surface S02 owns is
`parent_pair_scatter_register_pairs`, and it did not improve -- the
remaining work is four register-backed pairs plus a decision about whether
counter 19's family-sheet majority is a separate defect. S03's acceptance
should be stated against the split, with `3c53cf9b4c97 455becc4d83f
6351e5baffeb 7cbca396309d` as the register target and the
`no_register_table` majority recorded as its own open surface.

## 110. M091/S02 measured record: the verdict-ground-truth gate is revalidated after the pair-atomic engine change (2026-12-11)

S02's pair-atomic child-identity resolution (sections 108-109) is an engine
traversal change, so the corpus-gated verdict-ground-truth gate had to be
revalidated. On the pre-warm tree the gate red *before* any correctness
count was evaluated: its zero-request replay reached one cache-uncovered
request (a `POST` search, 9,697 cache hits, 1 miss, 0 live requests,
`exit=1`, raising-sentinel session), so the floor/baseline contract was
UNVERIFIED, not disproven. The uncovered request belonged to a single
subject-level search (a depth-5 descendant) that the pair-atomic traversal
now reaches and the warming run had never searched; the reviewed sidecar's
15 live person recalls were already fully covered by the warm cache. This
is the "at least one subject-level search" traversal delta the engine change
introduced.

**Warm step.** An operator-consented live crawl with the gate's exact pinned
shape (tree-search depth 1, 5 generations up, budget 5,000,
`--no-alternate-surname-search`, `--no-derive-child-search-subjects`,
placeholder contact; subject only as runtime args) issued exactly **48 live
requests** -- the 48 name orders (16 categories x 3 query forms) of that one
subject -- with **11,425 cache hits**, no request failure, `exit=0`. The
shared warm cache is the gitignored `.odessa_cache`; no tracked artifact
changed.

**Revalidated gate.** The replay then completed with zero live requests in
its own search log (**0 live-request lines, 11,473 cache hits**) and the
contract holds:

| measure | value |
| --- | --- |
| `corpus_id` | `53621d352da2` (matches the golden) |
| `correct_lost` (floor) | **0** |
| `correct_found` | **6,996** (pinned floor 751) |
| `correct_total` | 6,996 = found + lost + not-evaluable |
| `recalls_found + recalls_open_work` | 15 + 0 = **15** = `recalls_total` |
| `incorrect_reported` | 17 |
| `warnings_correct` / `warnings_incorrect` | 104 / 24 |
| `unknown_facts` | 68 (not pinned; review-sidecar drift) |

The revalidated floor is therefore unchanged at `correct_lost == 0`, with
the no-regression floor satisfied at 6,996 found.

**Corpus growth is recorded, not re-baselined.** The reviewed sidecar now
judges 6,996 correct facts and 15 live person recalls (2026-11-23 golden:
751 correct, 13 recalls) under the same `corpus_id` -- the review-sidecar
set has expanded since the golden was recorded, so the pinned 751 floor is
now much weaker than the reviewed corpus. Raising
`tests/golden/ground_truth_baseline.json` to 6,996 is a reviewed
re-baseline step (the golden contract says never lower `correct_found`;
raising is allowed only for a reviewed improvement). It is deliberately
**not** done in S02: the measured movement is dominated by review-sidecar
expansion, not by the pair-atomic engine change alone, and an autonomous
baseline raise would freeze a corpus-review artifact the operator has not
confirmed as final. The existing floor is green and unchanged; a future
operator review should decide whether to pin the larger reviewed set.
Counts and a digest only; no names, places, urls or document text.

## 111. M091/S03 measured record: the register-backed residual is still 4 after the statement-atomic pair gate and the primary-site statement pair (2026-12-11)

S03's T01 made the resolver's pair-atomic entry gate statement-atomic (a
complete stated pair splits even when the resolved-id pair is incomplete)
and T02 let the row's statement pair reach the primary child-identity site
for generation-correcting rows (withheld only for a true stale-generation
repair). This section records what that did to counter 20
(`parent_pair_scatter_register_pairs`) on the same warm-cache replay shape
as sections 106, 108 and 109. **The slice's zero target is NOT met: the
register-backed count is 4 of 31, unchanged from S01/S02.**

**The replay.** `scripts/reexport_cache_only.py` for the same pinned review
subject, tree-search depth 2, 5 generations up, budget 5,000,
`--on-miss empty404`, into a fresh gitignored export directory
(`odessa_results/M091_replay_s03`; subject only as runtime args, INV-05),
provenance via `--report-json`. Report JSON (name-free):

| field | value |
| --- | --- |
| `cache_hits` | 30015 |
| `cache_misses` | 5049 |
| `misses_served` | 5049 |
| `live_requests` | 0 |
| `search_log_live_request_lines` | 0 |
| `degraded` | true |
| `aborted` | false |
| `exit` | 0 |

The replay is complete-but-degraded (every miss served the 404-like empty
response; a live request is structurally impossible under the sentinel
session). Export shape: 14,471 people / 38,832 relationships on 5,048 used
budget slots. The hit/traversal shape differs from S01/S02 (22,764 hits,
11,075-11,114 people) -- the identity-resolution changes alter the graph,
which changes the ancestors-first walk and therefore which cached
documents are fetched -- so the counter-19 population moved with it
(270 -> 363 pairs) and the bucket comparison is not a strict subset.

**Counter 19/20 before/after** (`scripts/report_identity_defects.py
--export-dir odessa_results/M091_replay_s03`, exit 0):

| measure | S01 baseline (section 106) | S02 (section 108) | S03 (this run) |
| --- | --- | --- | --- |
| `parent_pair_scatter_pairs` | 25 of 256 | 22 of 270 | 31 of 363 |
| `parent_pair_scatter_register_pairs` | **4 of 25** | **4 of 22** | **4 of 31** |
| document classes | `register_table=4 no_register_table=21` | `register_table=4 no_register_table=18` | `register_table=4 no_register_table=27` |
| `both_parents_one_node` | 96 | 133 | 190 |
| `non_complementary` | 130 | 111 | 137 |
| `different_document` | 5 | 4 | 4 |
| `direct_edge` | 0 | 0 | 1 |
| `stable_id_empty` | 0 | 0 | 0 |

**Register-backed digests.** The four digests section 109 recorded were
`3c53cf9b4c97 455becc4d83f 6351e5baffeb 7cbca396309d`. On the S03 replay
`3c53cf9b4c97` is gone, but three survive verbatim:

```
455becc4d83f 6351e5baffeb 7cbca396309d
```

The count staying at 4 while one digest left and the population grew means
at least one *new* register-backed pair replaced the retired one; the
S03 export's digest line also carries `ac76cf9b7dcc` (first seen in S02).
So the T01/T02 seams repaired some surface (one digest retired) but did not
close the register-backed mechanism: 3 of the 4 recorded register targets
are still distributed across two same-identity child nodes, one carrying
only the register father edge and the other only the register mother edge,
both citing the same register-table document.

**Status and next step (blocking).** This is a rework blocker for S03, not a
zero: the acceptance census must not be lowered. The remaining three
register digests need the same id-hashed, name-free resolver-call
instrumentation section 109 used (caller site + pair completeness +
generation-correcting / withheld-cell flags per register-backed pair) to
name the surviving mechanism before another engine change. Candidate
mechanisms still consistent with the S03 code: a register row whose
co-parent cell is positively withheld (`co_parent_cell_withheld`) so no
statement pair is built; a true stale-generation repair row where T02
deliberately withholds the statement pair at the primary site; and a row
whose statement pair is incomplete (one matchable cell) so the gate falls
back to the node-id comparison. The finding is left open for S03 replan;
nothing here claims the scatter is closed. Counts, class names and digest
prefixes only; no names, places, urls or document text.

## 112. Same-name split fixed by two given-name variant groups; measured on the warm-cache replay (2026-12-11)

A same-person split found while inspecting a family closure was traced to a
gap in the curated given-name variant table, not to the M091 pair/statement
work and not to the December upstream merge. This section records the fix
and its measured effect. Given-name pairs only; no full personal names,
places, urls or document text.

**The split.** One household block lists a child as `Salome`, with the
father but no per-child mother or sex; another block lists the same child
(same day-level birth date and place) as `Salomea`, with both parents and
sex F. `person_identity_key` resolves only identical normalized names or
curated `given_name_groups`, and INV-02 forbids edit-distance matching, so
the two spellings minted two Person nodes. `person_stable_id` is name key
plus vitals, so the two nodes also carry different content stable ids --
which is why the M091 scatter counters (keyed on shared stable id or a
canonical name key) never saw them as one identity. The duplicate was
identical in the S01, S02 and S03 replays, so it predates all of them.

A second, adjacent split was a mother's given name: `Karoline` in one
document, `Karolina` in another. The table already carries the same
morphological pattern (`Elisabeth/Elisabetha`, `Rosine/Rosina`,
`Sophie/Sophia`, `Juliana/Julianna`), so both gaps are omissions rather
than a new policy.

**The fix.** Added two reviewed groups to `odessa_tool/data/name_variants.json`
`given_name_groups`: `["Salome", "Salomea"]` and
`["Karoline", "Karolina"]`. Extended
`tests/test_normalization.py::test_new_given_name_variant_pairs_merge` with
both pairs and added two focused regression tests using the synthetic
surname `Mustermann` (INV-05): the sheet/register spelling pair must resolve
to one key with the first-listed canonical spelling.

**Measured on a fresh warm-cache replay** (`scripts/reexport_cache_only.py`,
tree-search depth 2, 5 generations up, budget 5,000, `--on-miss empty404`,
`--report-json`, into the gitignored `odessa_results/M091_variant_replay`):
exit=0, cache_hits=33197, cache_misses=5049, misses_served=5049,
live_requests=0, search_log_live_request_lines=0, degraded=true,
aborted=false. Export shape 16,725 people / 44,210 relationships, 5,048
requests, 776 searched persons (the S03 replay: 14,471 / 38,832 / 711).

| check | before (S03 export) | after (variant replay) |
| --- | --- | --- |
| the child identity | two nodes: one father-only/no sex/no mother, one both-parents/sex F | **one** node: father, mother, sex F, spouse edge, 10 Feb 1898 |
| the mother identity pair | two nodes (`Karoline` / `Karolina`) | one node (canonical `Karoline`) |
| `parent_pair_scatter_pairs` | 31 of 363 | 37 of 386 |
| `parent_pair_scatter_register_pairs` | 4 of 31 | 4 of 37 |
| `same_name_split_fragments` | 132 | 136 |
| `name_birth_collisions` | 1,006 / 2,149 nodes | 825 / 1,790 nodes |
| `hollow_duplicate_pairs` clean | 205 | 190 |

The duplicate node is gone and the corrected identity now carries both
parents, the sex and the marriage edge. The export did **not** shrink: the
identity merge changes the graph, which changes the ancestors-first search
set, so the replay reached more people (776 vs 711 searched) at the same
request budget. This is the documented identity/search-set coupling (see
the M054 A/B note in section 50), not a regression in the fix: the total is
dominated by traversal drift, while the split itself is closed and the
name+birth collision node count fell.

**Test status.** Full offline suite: 5,665 passed, 2 skipped, 2 xfailed. The
only three failures are the parked M091/S03 replay-census acceptance tests,
which assert the still-unmet zero register-backed scatter (section 111);
they are red before and after this data change and are the parked milestone's
evidence, not a regression. The gate revalidation record remains owed as the
next section when M091 is resumed.

## 113. Surname-group aliases vs the operator override: the S06 1848 reattachment was inert until the real spellings were loaded (2026-12-12)

The two shipped `surname_groups` entries added by M001/S06 and M060/S06
(`Schimke` / `Vennried` and `Ahlstift` / `Ahldamm`) are **INV-05 aliases**,
not corpus spellings. A scan of the 1,004-document warm replay store and of
the full 2026-12-11 operator export finds the first spelling of each group
many times and the second spelling **zero** times; the real second spellings
were removed from tracked history by the M059/M060 rewrite and live only in
the gitignored `.odessa_variants.local.json` operator override.

The override existed but carried only one unrelated operator surname group, so
neither real pair was one identity group at run time. The consequences were
measurable:

* the R030 pair's real second spelling stayed a separate node (no same-given
  counterpart exists in this corpus, so the spelling link alone does not
  force a merge -- correct behaviour, but the alias group had no effect);
* the S06 1848 infant/adult pair never reattached: the pre-fix replay log
  carried **6** `action=reattach-family` lines and **0** with
  `birth=1848 death=1848`.

Adding the two real spelling pairs to `.odessa_variants.local.json` (canonical
first; the file is gitignored operator state and the merged table is loaded
by `load_variant_table`) changed the measured shape on the same warm-cache
replay recipe: **7** reattachments including
`action=reattach-family reason=death-before-family person=P197 related=P2976
birth=1848 death=1848`; people 16,725 -> 16,724; relationships 44,210 ->
44,224; provenance still `exit=0`, `live_requests=0`,
`search_log_live_request_lines=0`, `degraded=true`, `aborted=false`. The
same-name collision node count and split-fragment count each fell by one.

The lesson is operational, not code: a shipped variant group that is an
INV-05 alias is inert on the real corpus, and the operator override is
load-bearing state, not an optional extra. Section 14's triage note now says
so explicitly. No real spelling is recorded here.

## 114. M092/S03 measured record: the record -> warm -> replay loop on the pinned subject (2026-12-12)

This section records the M092 convergence loop on the pinned review subject.
It is a live, resumable pass: the counts below are measured, and the rounds
still owed are listed explicitly so the loop can be picked up cold. Counts,
class names and field names only -- no names, places, urls or document text
(INV-05). The recorded-miss JSONL and the per-round reports are gitignored
operator state under `odessa_results/M092_rounds/`; the pinned certificate,
when the loop converges, is `odessa_results/M092_certificate/replay_report.json`
(asserted by `tests/test_m092_zero_miss_certificate.py`).

**Recipe per round.** `scripts/reexport_cache_only.py`, default sentinel
recipe (tree-search depth 2, 5 generations up, request budget 5,000), fresh
output directory, `--on-miss empty404 --record-misses --report-json`; warm
with `scripts/warm_cache_misses.py --delay 1.0` (never faster), uncapped and
resumable (an already-cached entry costs no request and no delay).

**Round 1 (record).** `cache_hits=34,932`, `cache_misses=5,049`,
`misses_recorded=5,049`, `misses_served=5,049`, `live_requests=0`,
`search_log_live_request_lines=0`, `degraded=true`, `aborted=false`; export
shape 18,841 people / 47,906 relationships; 5,048 requests used; search
phase ~40 minutes (`13:53` -> `14:33`, export tail still running when this
line was written). This reproduces the pre-loop miss count measured in
section 113's recipe lineage (5,049), so the December engine state did not
drift the traversal before the loop started.

**Warm round 1.** Complete: `round1_warm.json` reads `misses_total=5049`,
`healed=4848`, `already_cached=201`, `warmed_attempted=4848`, `http_error=0`,
`network_failed=0`, `not_attempted=0`, `exit=0` -- every one of the 5,049
recorded misses is now served from the cache, with no permanent miss. The
pass ran at the default 1.0 s delay; it is a resumable background process and
an interrupted pass resumes from the cache for free (the 201 already-cached
entries are the resume path proven in the same round).

**Round 2 (record replay): second-order misses, then a real crash.** The
round-1-healed cache collapsed the traversal misses from 5,049 to **386**
recorded misses, confirming the expected second-order shape (healing the
truncated tail unlocks further discovery: `round2_misses.jsonl` holds 386
lines). All 386 were healed -- `round2_warm.json` `misses_total=241`,
`healed=241`; then the second record pass appended `145` more and
`round2b_warm.json` read `misses_total=386`, `already_cached=241`,
`healed=145`, `http_error=0`, `network_failed=0`.

The round-2 record replay then **crashed** instead of writing a report:
`AttributeError: 'NoneType' object has no attribute 'strip'` in
`extraction.split_full_name`, reached from `crawl.process_search_hit` with
`mf.spouse_b is None`. Round 1 could not surface it because every miss was
served as the `empty404` placeholder, which yields no family rows; healing
the cache returned the real document and exposed a family-sheet row whose
spouse cell is absent. Fixed in `18bb042`: `split_full_name` returns
`("", "")` for a `None`/blank value (the marker callers already skip on),
with the `None` and whitespace-only cases pinned in
`tests/test_extraction.py::test_split_full_name`. This is the loop paying
for itself: the certificate would have been unreachable, and the crash only
appeared at the round that first ran against a complete cache.

**Round 3 (record replay, live as this line was written).** Launched on the
fixed engine into a fresh gitignored `r3` dir with the round-1 recipe. At 16
minutes the search phase was still running with **0** recorded misses; at 48
minutes `round3_misses.jsonl` held **48** lines and the search log was still
growing, so healing unlocked a small third-order tail. The miss-count trend
is therefore 5,049 -> 386 -> 48-and-climbing, which is the expected decay
shape rather than a plateau. No `round3_replay.json` exists yet: the round is
still in its search phase, and the certificate test keeps loud-skipping until
the final abort replay writes its report.

**Offline tooling check (zero requests).** The warm/record read path was
exercised without any live request: an empty misses JSONL plus
`scripts/warm_cache_misses.py --max-warm 0` produced
`misses_total=0, warmed_attempted=0, already_cached=0, healed=0,
http_error=0, network_failed=0, not_attempted=0, exit=0`, and the
`--report-json` artifact carries only those counters plus `delay_seconds`,
`max_warm` and `fail_on_error` -- no url, name or document text (INV-05).
This is the executor-side proof that the loop's reporting path is
counts-only; the live healing itself remains the operator's step.

**Remaining steps (pick up here).**

1. Read the round-3 report (`round3_replay.json`); `misses_recorded=0`
   converges the loop. A nonzero count means warm that JSONL at
   `--delay 1.0` and record round 4; round 3 has already recorded a few
   dozen misses, so expect at least one more warm pass. Later-order misses
   stay expected -- a nonzero count is the loop working, not a failure.
2. Final certificate: one `--on-miss abort` replay into
   `odessa_results/M092_certificate` with `--report-json`; the committed test
   then asserts `exit=0`, `cache_misses=0`, `misses_recorded=0`,
   `live_requests=0`, `search_log_live_request_lines=0`, `aborted=false`.
3. If any warm round reports `http_error > 0`, that URL is a permanent miss by
   the standard `>=400`-never-cached filter (tombstones stay deferred, section
   113's milestone decision). Record the count here as open work rather than
   weakening the certificate; no `http_error` has been observed in any warm
   round so far (live corpus: 4,827 kept + 6,967 empty + 0 error).

### 114.1 addendum — the operator warm continuation: the closure finding and a corrected loop reading (2026-12-14)

The loop was continued by the operator on 2026-12-13/14 (v0.7.0 tree) on the pinned
review subject, into the operator checkout's `.odessa_cache`. Per-round artifacts
live under `odessa_results/M092_rewarm_record/` (gitignored; per round a
`misses.jsonl`, plus `replay.json`/`warm.json` reports and a `miss_count.txt`).
No names, places or document text below; the counts are measured.

**Rounds completed** (section-114 recipe; the last used `--max-requests 100000`):

| pass | searched people | graph people | category searches | cache-served | not-in-cache (live / warm-need) | requests used |
|---|---|---|---|---|---|---|
| 2026-12-11 standing corpus (live, pre-v0.7.0) | (not recorded) | 21,765 | 11,794 | 30,356 | 5,041 | 5,041 |
| continuation r1 (budget 5,000) | 1,129 | 26,281 | 18,066 | 50,177 | 5,049 | 5,048 |
| continuation r2 (budget 5,000) | 1,289 | 32,365 | 20,630 | 57,878 | 5,049 (5,028 unique) | 5,048 |
| continuation fullmap (budget 100,000) | 3,714 | 45,892 | 59,434 | 79,302 | 100,049 (100,012 unique POST, 3 unique GET) | 100,048 |

**Warm passes.** Round-A warm healed all 5,049 recorded entries (two resumable
passes; 5,041 unique, `http_error=0`, `network_failed=0`). Round-B warm healed
all 5,049 (5,028 unique + 21 already-cached duplicate lines; 0/0 again). About
10,069 unique search POSTs ran live in total, at the 1.0 s delay through the
real `PoliteSession`. The warm/record key identity is confirmed twice by
subsequent replays serving the healed forms (cache hits 50,177 -> 55,222 on the
abort certificate; 57,878 -> 79,302 into the fullmap pass).

**The continuation inventories are new, not tails.** r2's 5,028 unique forms
share zero identities with r1's 5,041: each completed/healed round unlocks ~160
further searched people (~5,000 forms) — per-round discovery under the clamp,
not a shrinking tail.

**Corrected readings of this section's own round counts.**

- An `empty404` miss consumes a request slot, so a completed record round's miss
  count is the **budget clamp** (5,048 used at budget 5,000; 100,048 at
  100,000), not a convergence signal.
- The section-114 round-2 record (386 misses) was a **crash-truncated partial
  traversal** (it is the round that exposed the `split_full_name` crash): it
  never completed. The recorded trend 5,049 -> 386 -> 48 therefore mixed a
  partial with completed clamped rounds and **overstated convergence**; both
  completed rounds (round 1 and round 3) ended clamped at 5,049.
- The 2026-12-12 morning engine's form set is **wholly disjoint** from the
  evening engine's: `round1_misses.jsonl` (5,040 unique) and
  `round3_misses.jsonl` (5,041 unique) share zero form identities. The engine
  change between the two rounds replaced the request set wholesale — so the
  matching miss counts are a clamp artifact, not corroboration — and the
  section-114 round-1 warm healed forms the current engine no longer requests.
- The section-114 round-3 recording was never warmed (no `round3_warm.json`
  under `M092_rounds/`); this continuation heated that inventory (identical to
  continuation r1) in full.

**Closure finding.** The fullmap pass still ended at its (raised) budget line
with **100,049** misses recorded: the remaining inventory exceeds 100,000
entries. Every category search issues 3 POSTs (5,049/1,686 error-category
searches in r2; 100,049/33,466 in fullmap — both measures ~3.0), i.e. ~48 POSTs
per searched person (59,434 x 3 / 3,714). Across the enriching rounds the
marriage-reachable graph grew 21,765 -> 26,281 -> 32,365 -> 45,892 people, where
the survey-of-corpus note measures the site at ~46,000 individuals — the
traversal closure has become the corpus itself ("connected only through
marriage" alone: 34,416). Warming the remaining inventory is of order 2x10^5
live POSTs (~3-5 days at the 1.0 s delay); no further warm ran after round B,
pending an operator decision. Also new: 3 unique document-GET misses (5 recorded
lines) appeared for the first time — documents reachable only through healed
search content; the warmer heals GETs identically.

**Current state.** The operator cache fully covers the r1 and r2 inventories
(both warm reports exit 0) and does NOT cover the fullmap inventory. The
certificate attempt of 2026-12-13 15:33 (section-114 posture, budget 5,000)
aborted honestly 2h02m in (55,222 hits, 1 miss, exit 1). Both aborted attempts
are preserved under the directory as `replay_report.aborted.v0.7.0.json` (the
morning's) and `replay_report.aborted.pre-m093.json` (the afternoon's, which
had held the canonical `replay_report.json` path); M093/S03 moved the latter
aside because the canonical pin is a zero-miss certificate and the pinned
contract test loud-skips on file absence only, never on a stale report's shape.
A green M092 certificate at this posture is economically out of reach for
this subject without an operator decision. Open, owned alternatives (pick up
here): (a) re-pin the operator posture smaller (e.g. the section-89 recorded
depth-1 posture) and re-measure its closure; (b) review the engine's
marriage-cascade eligibility expansion as an engine finding — the standing
corpus's traversal grew 11,794 -> 59,434 category searches across the release;
(c) decide and schedule the
full-inventory warm explicitly against the site-posture question; (d) hold the
cache at the r1+r2 state and carry the certificate as open work, with
`--on-miss empty404` replays understood to self-degrade. The scratch exports
under `M092_rewarm_record/` (~4 GB) are regenerable from the gitignored state.

The scope-sizing measurement behind alternative (a) is reproducible offline via
`scripts/measure_blood_scope.py` (counts-only, INV-05): in-scope 467 (322 blood
+ 69 affinal + 76 in-law parents), 8.0x request reduction, warm delta 880 forms,
ancestors 8/8 covered by in-scope searches alone.

## 115. M093/S04 measured record: the blood-eligibility gate's offline validation (2026-12-15)

This section records the M093 validation measurement: the gate's scope ring, the
ancestor-recall pre-check and the new per-ancestor completeness report, re-derived
by named functions over the operator state with **zero live requests by
construction**. Counts, class names and enum spellings only -- no subject, person,
place, URL or document text (INV-05). The instrument is
`scripts/measure_blood_scope.py`: it reads the fullmap record round's
kinship/relationships/people CSVs, its recorded-misses JSONL and search log, plus
the warm `.odessa_cache`, and issues no request at all. Run on 2026-12-15 with its
defaults (fullmap dir `odessa_results/M092_rewarm_record/fullmap`, cache
`.odessa_cache`): exit code 0 in 33 s. Section F of its output is the new
completeness report; sections A-E are unchanged for unchanged inputs.

**The measured record** (the boundary-draft ledger template, filled):

| field | value |
| --- | --- |
| `gate_scope` | `gated` (modelled by the ring definition; no gated run report exists -- see below) |
| scope blood | 322 |
| scope affinal | 69 |
| `scope_in_law_parents` | 76 |
| scope total | 467 (322 + 69 + 76) |
| ancestors recovered | 8 of 8 |
| fallback searches | not measured (gated-run artefact key; no gated run of the pinned subject) |
| byproduct notes | not measured (same reason) |
| replay cache hits | not measured (no gated replay report) |
| replay misses | not measured (same reason) |
| replay live requests | not measured (same reason) |
| exit code | 0 (the measurement script; the replay's own exit code is unmeasured) |
| certificate path | `odessa_results/M092_certificate/replay_report.json` (absent: the pin is deliberately vacated, section 114.1) |

**What the measurement says.** The ring reproduces the locked definition exactly:
467 people = 322 blood (including the subject) + 69 affinal spouses + 76 in-law
parents. The fullmap traversal searched 3,714 people, of which 251 matched an
in-scope name form and 3,463 did not; at the measured 48 POSTs per person the
gated shape is 467 x 48 = 22,416 POSTs against the traversal's measured 179,351
requests, the 8.0x reduction the design targets. The gated warm delta is 880
unique in-scope miss forms (~25 min at the 1.0 s delay, and an upper bound:
name matching cannot tell same-named people apart). Ancestor recall is full: 8
ancestors in the line (2 parents, 4 grandparents, 2 great-grandparents), 16
distinct citing documents, 8 of 8 fully in-scope-covered, 0 partially covered, 0
uncovered, **0 at-risk citing documents** -- every citing document is listed by at
least one cached search issued under an in-scope name form.

**Per-ancestor completeness** (SPEC section 7.3's vocabulary, one composite status
per ancestor inside the generation bounds; 8 ancestors):

| status | ancestors |
| --- | --- |
| `parent-pair-cited` | 3 |
| `searched-exhaustively` | 3 |
| `still-ambiguous-after-fallback` | 2 |

The composite status puts the parent pair first, so the three parent-pair-cited
ancestors carry the still-ambiguous ambiguity axis underneath: on the ambiguity
axis alone 5 of 8 are still ambiguous and 3 are searched exhaustively. The
residual is exactly the two flagged ancestors whose parent pair is not cited --
the accepted same-name residual of D-07, reported rather than guessed (INV-02).

**Not measured, and why.** No gated crawl has run on the pinned subject, so the
five gated-run/provenance keys above (`gate_scope` as a *recorded* run posture,
`fallback_searches`, `byproduct_notes`, and the replay counters) have no artefact
to read; the export this measurement consumes is an ungated fullmap round whose
schema predates the scope artefact. The pinned certificate path is deliberately
vacant (section 114.1 moved the pre-M093 aborted report aside), and the two
preserved reports on that path are pre-schema-5 aborted replays of the pre-gate
posture, not gated certificates. The gated ring intersects the fullmap miss
inventory in 880 in-scope forms that are not in the cache, so a zero-miss gated
replay needs that small warm first (880 POSTs, unlike the ~2x10^5 full-closure
warm D-06 excludes); the gated certificate is therefore reachable but not yet
reached, and this record does not claim a green one.

**D-06 non-goal (recorded with the milestone's non-goals).**

> The full-closure cache warm is a deliberately unscheduled non-goal. It is of
> order 2x10^5 live POSTs against the site, reachable only by turning the gate
> off, and no phase of this milestone schedules it. The gate exists to make the
> certificate economically reachable; warming the closure it excludes would
> undo that argument rather than complete it.

The milestone's other non-goals: INV-02 similarity/phonetic matching (an
invariant -- merging real people is worse than leaving duplicates for a human to
merge); category pruning to parent-pair-carrying formats and name-form pruning
(a future milestone); and raising the kinship degree horizon (separate engine
work, KIN-01). The gate changes none of the three.

## 116. M094/S04 measured record: the death-row attribution fixes verified on a clean cache-only re-export (2026-12-16)

This section records the M094 validation measurement: one clean cache-only
re-export of the pinned review subject, the extended replay verifier's single
SC1+SC2 verdict over that export, the section-by-section anomaly-scan diff
against the pre-milestone baseline, and the semantic GEDCOM accounting. Counts,
xrefs, dates, section letters and field names only -- no subject, person, place,
URL or document text (INV-05). The instruments are tracked:
`scripts/s01_death_row_replay_verify.py` (extended in S04/T01 to assert the
infant-fold/family shape) and `scripts/s04_anomaly_scan.py` (S04/T03, the
tracked reconstruction of the deleted one-off anomaly generator). Every export
and report the measurement reads is gitignored operator state.

**Replay recipe (cold-pickable).** `scripts/reexport_cache_only.py` with
`--gedcom-export-all --max-docs-per-person 10 --max-tree-search-depth 1
--max-generations 5 --max-requests 5000 --on-miss abort` into a fresh gitignored
output dir; a cache miss is discovered with `--on-miss empty404 --record-misses`
and healed politely by `scripts/warm_cache_misses.py --delay 1.0` (never faster),
then the replay is re-run clean. The S02 infant fold mints new descendant-tier
search subjects, so this milestone's replay needed one such top-up (31 recorded
misses, 31 healed, 0 http errors) before it was clean. The measurement run:
`cache_hits=11648 cache_misses=0 live_requests=0
degraded=false aborted=false`, 4,040,355-byte export, 317 s.

**The measured verdict** (one name-free line, the extended verifier over the
re-export):

```
verdict=pass younger=@I392@ younger_deat_lines=0 elder=@I345@ elder_deat_lines=7
corroboration_note=yes individuals=427 families=94 infants=4 infant_deat=4
b_less_deat=3 phantom_b_less=0 father_only_infant_fams=0
cache_hits=11648 cache_misses=0 live_requests=0
```

Reading: the identity born 15 May 1844 carries **zero** death lines; the
identity born 1809 carries the 28 Dec 1864 death with a name-free corroboration
note; all four pinned sibling infants export exactly once with both `BIRT` and
`DEAT`; the foldable b-less death-only phantom class is empty
(`phantom_b_less=0`); and no father-only family holds an infant
(`father_only_infant_fams=0`). The verifier's `b_less_deat=3` are pre-existing,
non-foldable death-only identities outside the fold window -- the contract
asserts the foldable class (see 116.1), not zero b-less individuals overall.

**The four defects and their fixes** (the anomaly review's "Defect set
derived", each with the slice that fixed it and the measured after-shape):

| # | defect (pre-fix shape, name-free) | fix (slice) | measured after |
| --- | --- | --- | --- |
| (a) | A death-kind row minted a parent-child family: a father-and-two-children family with no `WIFE` under the b.1844 identity, holding two b-less death-only infants, while the extraction's own grandmother note refused only the mother **edge** and not the family | S02 family suppression (the row's mother cell contradicts the family's recorded mother) | two-child father-only families under that identity `1 -> 0`; `father_only_infant_fams=0`; the single-child father-only family that remains belongs to a real, newly reached son and is reported, never asserted away |
| (b) | Birth+death identities split: every dead infant exported **twice** -- one identity with `BIRT` and one b-less `DEAT`-only phantom -- and two of the four sibling infant deaths were absent from the export entirely (three different outcomes for one row class) | S02 fold (crawl-time coordination + widened post-crawl child birth/death fold) | four pinned infants each export exactly once with `BIRT`+`DEAT` (`4/4`); `phantom_b_less=0`; `infant_deat=4` |
| (c) | Same-named dated death rows merged onto a candidate identity by bare name: a 1864 death row whose birthplace cell names a different origin attached to the b.1844 identity, with a 1973 same-named row sitting inside the same `DEAT` event (an age-129 impossibility) | S01 three-channel corroboration predicate (birthplace/origin cell, stated birth data, parent-cell identity); on refusal the death stays unattributed with the INV-03 note and lands on a parent-pair-suffixed identity instead | the b.1844 identity carries a `DEAT` in the baseline and **none** in the re-export (`1 -> 0`); a b.1809 identity carries the 28 Dec 1864 death (`1` member) with the name-free corroboration note; no 1864/1973 marker survives on the younger identity |
| (d) | No chronology gate covered "a parent's recorded death before the child's birth" (the pre-existing gates compare birth years only), so the ten children born after their parent's recorded death shipped silently | S03 death-before-birth gate (INV-03 shape: withhold the candidate on both endpoints, one name-free ledger line) | children of the b.1844 parent born after its recorded death `10 -> 0` |

**Section-by-section anomaly-scan diff** (pre-milestone export `INDI=123
FAM=25` -> re-export `INDI=427 FAM=94`). Buckets: `shared` (same identity
anchor present in both), `dropped` (an instance gone, all participants survive),
`gone` (a participant vanished), `new_instance` (all participants already
existed in the baseline), `new` (a participant was newly reached).

| section | base | after | shared | dropped | gone | new_instance | new |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A (DEAT-bearing individuals) | 25 | 87 | 18 | 2 | 5 | 5 | 64 |
| B (child born before the marriage) | 5 | 3 | 1 | 0 | 4 | 0 | 2 |
| C (child born after a parent's death) | 10 | 1 | 0 | 10 | 0 | 0 | 1 |
| D (same `_STID` twice) | 2 | 17 | 1 | 1 | 0 | 1 | 15 |
| D2 (same name+birth+place twice) | 2 | 14 | 1 | 1 | 0 | 1 | 12 |
| E (father-only family) | 3 | 14 | 1 | 1 | 1 | 1 | 12 |
| F (spouse-prior-marriage household child) | 5 | 3 | 1 | 0 | 4 | 0 | 2 |
| G (no `FAMC`/`FAMS`) | 19 | 78 | 19 | 0 | 0 | 3 | 53 |

**What the diff says.** The five intended-delta checks all pass
(`--assert-intended`, exit 0): A younger death removed (`1 -> 0`), A elder death
added (`1`, carrying 28 Dec 1864), C impossible children cleared (`10 -> 0`), E
phantom father-only family gone (`1 -> 0`), A infant deaths attached (`4/4`).
The two classes the milestone must not grow add **no instance** (B and F
`new_instance=0`). The raw per-section totals do rise because the re-export
holds 304 more `INDI` records than the baseline (319 added records carry an
identity the baseline never held); the meaningful comparison is
over the pre-existing population:

- D `+1` / D2 `+1`: one identity (birth 5 Mar 1868) is exported twice with the
  same `_STID` under two parent families, one of them mother-only and taken from
  a register row only the re-export reached. The baseline already carried two
  such same-`_STID` pairs -- the pre-existing duplicate-export behaviour, newly
  triggered, not a new class.
- E `+1`: a father-only family links a pre-existing father (b. 6 Jul 1856) to a
  pre-existing son (b. 1885) because the mother link exists only in the prose of
  a newly reached register row.
- G `+3`: three children (births 10 Dec 1921, 8 Apr 1923, 8 Oct 1925) had a
  `FAMC` in the baseline; their family's father identity is absent from the
  re-export, so the pointers are withheld and they appear edgeless -- the INV-03
  shape (the person keeps a node, the edge is rejected). The same cause explains
  one of the three FAM `CHIL` deltas.

**Semantic GEDCOM accounting** (`odessa_tool.gedcom_diff.diff_gedcom`, rendered
name-free; the CLI wrapper's human and `--json` outputs embed person names, so
the library function `scripts/gedcom_diff.py` wraps is what this measurement
records). `INDI`: 332 added / 28 removed / 81 changed, partitioning as 332 =
319 records whose identity is absent from the baseline (newly reached) + 13
whose identity pre-existed (7 of them the intended fact rewrites, since
rewriting `DEAT` re-hashes the content-derived `_STID` into a remove+add pair,
plus duplicate-context records); 28 = 15 lost identities + 13 surviving
identities. `FAM`: 77 added / 8 removed / 9 changed. Changed tags on the 81
shared `INDI` records: `CONC` 35, `CONT` 36, `DATA` 9, `NOTE` 20, `PAGE` 9,
`SOUR` 68, `TEXT` 9, `_DEGREE` 3, `_KINSHIP_TYPE` 3, `_REMOVAL` 3 -- and
**zero fact tags**: no `NAME`/`BIRT`/`DEAT`/`SEX` changed on any shared record.
The seven intended identity rewrites are the only fact-level rewrites in the
whole re-export (anchors 15 May 1844, 19 Mar 1865, 20 Aug 1868 and the four
infant birth dates). FAM changed tags: `CHIL` 3, `CONC` 4, `CONT` 4, `NOTE` 3,
`SOUR` 5, again zero fact tags; the three `CHIL` deltas are two children removed
from a shared couple family (one lost identity plus one duplicate child record
collapsed), a `CHIL` ordering-only change, and three children removed from a
single-parent family (the G cause above).

**README/CLAUDE flag-row assessment.** M094 added **no** CLI flag, no
`CrawlConfig` knob and no rollback switch: `odessa_tool/cli.py` and
`odessa_tool/config.py` are untouched across the milestone (the diff reaches
`crawl.py`, `extraction.py`, `graph.py`, `kinship.py`, `models.py`,
`registers.py`, `review_harness.py`, `search_order.py` and the two scripts). The
three guards are default-on internal correctness fixes: the S01 corroboration
predicate only decides which identity a dated death row attaches to, the S02
fold/suppression only decides whether a death row becomes a second identity or a
second family, and the S03 gate only withholds an impossible candidate on both
endpoints. The user-facing export outcome *does* change (death attribution, one
identity per infant, withheld impossible children), but both README's and
CLAUDE's tables track behaviour that has a **rollback switch**, and adding a row
for a guard with no switch would misrepresent it as toggleable. No row in
`README.md` and no flag/prose row in `AGENTS.md` was therefore changed; this
assessment is the recorded confirmation, not a silent omission.

**Companion closeout.** The gitignored operator review file for the pinned
subject carries the matching `Closeout (M094/S04)` section: item 1 (the
wrong-identity death fusion) is closed with the verified verdict above, and item
5 (the infant `DEAT` dates) is closed as "the reading was right, the downstream
defects were the split and the phantom family". Items 2, 3, 4 and 6-7 of that
review stay open as written; this ledger records only the four defects the
milestone fixed.

### 116.1 What the measurement does not claim

- `phantom_b_less=0` is the **foldable** class. Three pre-existing b-less
  death-only identities remain, outside the fold window; this milestone does not
  reclassify them and nothing here asserts zero b-less individuals overall.
- `--require-unchanged` is a measurement mode, not a pass/fail gate: on the real
  corpus it exits 1 for D/D2/E/G by design, and the new-instance attribution
  above is the reading, not the raw totals.
- The scanner's G detail counts `NOTE`/`CONT` lines, a different metric from the
  operator report's "candidate-bearing note lines"; member counts match, per-line
  detail does not.
- No gated-run certificate is claimed. The clean replay reports
  `cache_misses=0`/`live_requests=0` for the measured recipe only; a different
  traversal shape needs its own top-up.

Both INV-05 gates were re-run over the new tracked text: watchlist tree scan 0
hits and the exact full-names tree gate 0 hits (see the T04 summary for the
commands and counts).

### 116.2 The verdict-ground-truth gate settled: two warm rounds, a clean replay, and a raise-only golden re-pin (2026-12-16)

The M094 engine change (the S01 corroboration predicate and the S02 fold) minted
search subjects the operator cache had never warmed, so the zero-request replay
the gate drives aborted honestly on a cache miss instead of reding on
correctness. Settling it was the recorded S04 handoff -- cache top-up, then the
golden re-pin. Counts only (INV-05): the miss payloads and every produced
export live in gitignored operator state.

**Warm rounds.** The gate's replay shape (`scripts/reexport_cache_only.py` with
`--no-alternate-surname-search --no-derive-child-search-subjects
--no-blood-eligibility-gate --max-tree-search-depth 1 --max-generations 5
--max-requests 5000`) was run degraded (`--on-miss empty404 --record-misses`)
to record every miss in one pass, each round healed politely by
`scripts/warm_cache_misses.py --delay 1.0`:

| round | recorded | healed | already cached | http error | network failed |
| --- | --- | --- | --- | --- | --- |
| 1 | 96 | 96 | 0 | 0 | 0 |
| 2 | 50 | 49 | 1 | 0 | 0 |

Two rounds were needed because healing the first round made new data reachable:
the round-1 degraded export stored 829 review documents, the round-2 export 836,
and a `GET` link page reachable only through the newly present documents was a
fresh miss. That is the honest shape of a chain warm, not a key divergence -- the
warmer derives each key through the same `PoliteSession` the replay uses.

**Clean replay.** After round 2 the replay completes with
`cache_hits=11878 cache_misses=0 live_requests=0 degraded=false aborted=false`
(exit 0, ~333 s). That is the clean posture the gate requires; a degraded replay
would not be evidence.

**Gate counts** (the gate's own name-free stdout over that replay):

```
verdict-ground-truth gate: correct_total=7721 correct_found=7721 correct_lost=0
verdict-ground-truth gate: recalls_found=15 recalls_open_work=0 recalls_failed=0
verdict-ground-truth gate: incorrect_reported=20
verdict-ground-truth gate: warnings correct=116 incorrect=27
verdict-ground-truth gate: unknown_facts=58
```

`correct_not_evaluable=0`, so `correct_total = 7721 = found + lost +
not-evaluable`. The floor holds at zero loss and the recall accounting closes
(15 + 0 = 15).

**Raise-only golden re-pin.** `tests/golden/ground_truth_baseline.json` moves
from the 2026-11-23 total of 751 to the measured 7721, with the counts above.
History, each step reviewed as growth rather than a reset: 141 (2026-11-04) ->
751 (2026-11-23, D214) -> 6996 measured 2026-12-11 (M091/S02) without a re-pin
-> 7721 measured and re-pinned here. Nothing was lowered: `correct_lost` stays
0, `recalls_open_work` and `recalls_failed` stay 0, and the derived total is
restated as found + lost + not-evaluable. The gate test's own compile-time
duplicate of the floor (`test_golden_baseline_is_well_formed_and_name_free`) was
raised to the same 7721, so a hand-edit that walked the baseline back down fails
even where the reviewed corpus is unreachable.

**One INV-05 fixture-shape finding, fixed at the source.** The new
`tests/test_s04_anomaly_scan.py` briefly failed the always-on fixture-shape
audit: a GEDCOM builder's keyword-only signature wrote `husband: str | None =
None` on its own line, and the audit's sheet-label row regex (`^husband:`)
read the type annotation's `None` as a row-valued name (`none`). The fix moves
the label off the line start (the signature opens on the `def` line); the
non-name lexicon was **not** extended, because the row shape -- not a word --
was the false positive. `--audit` is pool-clean again (0 findings).

**Final state.** `pytest -q`: **5934 passed, 3 skipped, 2 xfailed, 0 failed**
(the verdict gate runs green inside the suite, no excluded file). Both INV-05
gates clean over the tree: watchlist scan 0 hits, exact full-names gate 0 hits
across 3552 names in 1 surface.

## 117. mypy gates CI, but 31 modules -- six of the eight graph mixins among them -- are not checked at all (2026-12-22)

**State.** A required `types` CI job runs `python3 -m mypy` over
`odessa_tool` (63 modules). 32 modules are checked strictly; the other 31 are
listed under `ignore_errors` in `[tool.mypy]` and carry the 291 errors mypy
found at adoption. The surface the eight `PersonGraph` mixins share is
declared once in `odessa_tool/graph_surface.py` (see its docstring for the
mechanism) and pinned to the live class by `tests/test_graph_surface.py`.

**What the quarantine costs.** `ignore_errors` switches off every error code
for a listed module, so a NEW error in one of them passes CI -- not only the
pre-existing ones. That includes six of the eight mixins
(`graph_chronology`, `graph_identity`, `graph_identity_merge`,
`graph_integrity`, `graph_reconciliation`, `graph_spouse_clusters`) and
`graph.py` itself: a `self.nope_typo()` planted in `graph_chronology` or
`graph_integrity` passes mypy, while the same typo in `graph_families` fails
it. Until a mixin leaves the list, the surface buys it nothing in CI.

Two ways to narrow that, not yet done:

1. Replace each module's `ignore_errors` with a `disable_error_code` list
   limited to the codes it carries today. None of the 291 is `attr-defined`
   in a graph mixin, so `attr-defined` could stay on for all eight at once.
2. Enforce "remove a module once it is clean": nothing does today, and mypy
   does not warn about an override that suppresses nothing. A CI step that
   runs mypy with the overrides off and fails when a listed module reports
   zero errors would make the list shrink-only.

**The 291, by category:**

    arg-type 95 | attr-defined 59 | assignment 46 | union-attr 35
    call-overload 15 | return-value 11 | operator 11 | no-redef 7

**Biggest clusters, each a systematic cause rather than N judgements.**
`registers.py` holds 81: 42 are attribute reads `_MarriageRow` does not
declare (`given`, `surname`, ...), 12 are `int()` over an `object`-typed value
(from line 958) and 3 iterate that same `object` (lines 963, 1415, 1681).
Then `extraction.py` 35, `review_harness.py` 32, `review_explorer.py` 31,
`crawl.py` 22. Clearing these changes what the code does with those values,
not just their annotations, so each belongs in a pass verified against
behaviour. Reproduce the counts with the overrides switched off:
`sed 's/^ignore_errors = true$/ignore_errors = false/' pyproject.toml >
/tmp/m.toml && mypy --config-file /tmp/m.toml`.

**One real defect found.** `odessa_tool/cli.py:977` passes `frozenset[str]` to
`write_gedcom`'s `only_person_ids`, typed `set[str] | None` (`arg-type`).
Harmless at runtime -- the callee only tests membership -- but a genuine
signature mismatch. `arg-type` is where further real defects are most likely.

**`python_version = "3.14"` disagrees with the support floor.**
`requires-python = ">=3.10"`, ruff's `target-version = "py310"` and the CI
test matrix (3.10, 3.12) all say 3.10. With 3.14 pinned, a 3.11+-only name
passes the gate: `from datetime import UTC` in a checked module passes mypy at
3.14 and fails it at `--python-version 3.10`. Moving the pin costs nothing --
the count is 291 at both -- and would make mypy check the floor; the `types`
job's `python-version` would move with it. Open decision.

**Alternative measured.** `ty` 1.5.0 reported 396 diagnostics in 0.4s against
mypy's 488 in 7.9s over the same 65k lines, before the surface landed. mypy
was chosen for diagnostics that are stable across releases, which a gate
needs. Worth revisiting once the quarantine is short.

## 118. Backlog (findings): a reviewed-correct gen-3 ancestor edge that flips on and off across runs, a red verdict gate, a migrated infant death, and a replay that under-reaches the live run (2026-12-20)

Findings from investigating why the pinned subject's
`*_blood_spouse_parents_closure.ged` has been oscillating between ~180 and ~860
individuals. The headline turned out **not** to be "the last two milestones
inflated the export": the deciding edge is operator-reviewed **correct** and has
been toggling on and off across nine runs since 2026-12-07. Counts, degrees,
dates, xrefs, verdicts, reason codes and field names only -- no subject, person,
place, URL or document text (INV-05). Every export and sidecar this reads is
gitignored operator state.

### 118.1 The whole count swing is one gen-3 ancestor couple, and the edge is reviewed-correct

> **Superseded in part -- see 117.8 (2026-12-22):** the edge measures PRESENT in a
> clean zero-miss replay at `main`, and the flip's mechanism is now pinned to two
> code sites. The nine-run table below stands as recorded.

Nine canonical runs, each the operator's live crawl writing to the results dir.
"gen-3 edge" is the parent-child edge from a gen-3 couple to the subject's
gen-2 ancestor:

| run date | tree depth | budget | gen-3 edge | closure `.ged` |
| --- | ---: | ---: | --- | ---: |
| 2026-12-07 | 1 | 5000 | **yes** | 605 |
| 2026-12-08 | 1 | 5 | no | 304 |
| 2026-12-09 | 1 | 5000 | no | 308 |
| 2026-12-10 | 2 | 5000 | **yes** | 945 |
| 2026-12-11 | 1 | 5000 | no | 320 |
| 2026-12-15 | 1 | 5000 | no | 232 |
| 2026-12-16 | 1 | 5000 | **yes** | 858 |
| 2026-12-17 | 1 | 5000 | no | 176 |
| 2026-12-20 | 1 | 5000 | **yes** | 831 |

Restricting to the seven runs at identical parameters (depth 1, budget 5000,
`--max-generations 5`, `--max-docs-per-person` default), the edge flips **four
times**. The crawl is otherwise stable: the base graph stays ~4500 people
throughout, so the swing is entirely in the blood classification.

Recomputing the blood set offline from the exported GEDCOMs as *(ancestors
within `max_generations`) + (all their descendants)* reproduces the tool's own
census exactly -- **95** for 2026-12-17 and **362** for 2026-12-20 -- and
isolates the cause to two nodes:

- edge absent: 6 ancestors (2 parents, 4 grandparents), max blood degree 5-6.
- edge present: 8 ancestors, `great-grandparent` entering the degree census for
  the first time, max blood degree 8.

That gen-3 couple has **324** descendants in the graph, which is the whole
95 -> 362 blood delta; the spouse and spouse-parent closure layer then carries
176 -> 831. The correlation is exact across all nine runs.

**The edge is correct, and the operator already said so.** The review sidecar
carries `verdict=correct` recorded 2026-12-05 for both parent-child facts into
the gen-2 ancestor (stable keys `<gen3 father> / <gen2 son>|parent-child|` and
`<gen3 mother> / <gen2 son>|parent-child|`). The documentary record agrees:
three parsed register rows state the child with a full birth date, birth place
and **both** parent cells; a marriage row and the generation spacing (1809 ->
1842 -> 1876 -> 1908 -> 1924 -> 1937, no telescoping) are consistent.

So the open task is **not** "stop adding these people". It is: **a
reviewed-correct ancestor edge is non-deterministically present, and its absence
silently drops 267 blood relatives and ~655 closure individuals.** An export the
operator cannot reproduce is not a deliverable. This is the highest-value item
in this section.

Secondary, operator-facing: there is no bound on blood *degree* in the exports
(`--max-generations` bounds only how far the crawl climbs, and its own help text
says an ancestor above the bound is still recorded when a searched relative's
document names them), so one additional ancestor generation multiplies the
closure by ~4.7x with no knob to size it.

### 118.2 The cache-only replay harness under-reaches the live run at the same commit

> **Does not reproduce -- see 117.8 (2026-12-22):** re-measured at the same commit,
> the replay reaches 806 documents and exports 850 closure individuals, so the
> "under-reaches" conclusion inverts. The methodological warning survives and
> sharpens; the figures below do not reproduce.

Measured at HEAD (`dc99a5f`), `scripts/reexport_cache_only.py` with
`--max-tree-search-depth 1 --max-generations 5 --max-requests 5000
--gedcom-export-all --on-miss abort` into a fresh output dir, twice:

| | replay A | replay B | the same-commit live run |
| --- | ---: | ---: | ---: |
| cache hits / misses / live requests | 12323 / 0 / 0 | 12323 / 0 / 0 | 11233 / - / 144 |
| review documents stored | 802 | 802 | 1035 |
| base graph individuals | 4510 | 4510 | 4481 |
| blood relatives | 83 | 83 | 362 |
| closure `.ged` individuals | **189** | **189** | **831** |
| gen-3 edge | absent | absent | present |

Two readings, both load-bearing:

1. **HEAD is deterministic under replay.** A and B agree exactly, so 118.1's
   flip-flop is not run-to-run noise inside one commit.
2. **The replay is not equivalent to the live run.** It reaches 802 of the live
   run's 1035 documents and exports 189 where the live run exports 831. The
   difference is not cache coverage -- the replay has *more* cache hits and zero
   misses.

One identified contributor: **recall seeding reads the review-verdict sidecar
out of the output dir.** The live run logs `15 live recall(s) -> 0 seeded (13
not re-seeded: already present)`; a replay into a fresh dir has no sidecar and
seeds nothing. Copying the sidecar into the replay dir changes the log to `15
live recall(s) -> 13 seeded search subject(s)` and the replay then **aborts on a
cache miss** -- the seeded subjects need documents the warm cache does not hold.
So the replay is reachable in exactly two shapes, neither matching the live run:
without the sidecar it under-reaches, with it the warm cache is insufficient.

**Why this matters beyond this subject:** section 116's entire acceptance
methodology is cache-only replay. If a replay in a fresh dir measures a
materially smaller graph than the operator's export, then every acceptance
census taken that way describes a different graph than the one that ships. The
recipe needs to pin the sidecar (and the cache warmed for its seeds) or the
measurements need re-reading. The 189 the replay produces is also suspiciously
close to the ~180 the operator has been treating as the target, which is worth
checking before anyone "fixes" the count.

### 118.3 The verdict-ground-truth gate is RED on `main`

`tests/test_verdict_ground_truth_gate_real.py::test_real_corpus_gate_pins_floor_and_baseline`
fails against the current operator corpus:

```
incorrect_reported=23 grew past the pinned baseline 22
```

Measured directly via `scripts/verdict_ground_truth_gate.py` (zero-request
replay, `--on-miss abort`): `correct_found=8921 correct_lost=0
incorrect_reported=23 recalls_found=15 recalls_open_work=0 recalls_failed=0
unknown_facts=82`. The floor is green (`correct_lost=0`, and `correct_found`
8921 is well above the pinned 7721 floor); only the **ceiling** is breached.

All 23 are relationship edges: **14 parent-child + 9 sibling**, against the
baseline note's "13 parent-child, 9 sibling". So the growth is exactly **one
parent-child edge**. The ceiling was last re-pinned 21 -> 22 on 2026-12-18.

The failure is **pre-existing on `main`** and is a property of the current
operator export, not of any tracked change: it reads `odessa_results/` and the
golden baseline only.

Not yet attributed. Five of the reviewed-wrong parent-child facts share one
stable key (a same-named child-to-gen-2-ancestor pair), which is the same name
pair involved in 118.5, but the baseline tree's count for that key was not
measured, so the +1 is **not** pinned to it. Measuring the 2026-12-17 tree's
`incorrects` list for that key is the next step; the gate already emits the
name-free per-fact list that makes it auditable.

### 118.4 The derived sibling edges off that attachment are operator-marked incorrect

The same review sidecar carries `verdict=incorrect` with the operator comment
**"not part of the evidence text"** for sibling edges between the gen-2 ancestor
and three of the gen-3 couple's other children (recorded 2026-12-05). The
parent-child edges from the same attachment are marked **correct** (118.1).

So the objection is not to the parentage -- it is that a *sibling* relation was
asserted where the evidence text shown in review states only parent cells. The
sibling is a derivation from two children sharing a parent pair, and the export
presents it with the row evidence of a fact the row does not state.

The sidecar is not internally consistent here: the same sibling pair also
carries a later `verdict=correct` recorded from the other anchor person the same
day. Any fix must start by resolving what the operator actually intends for
derived siblings, not by changing the derivation.

**Shape of the fix (undesigned):** either stop emitting derived siblings as
first-class facts with borrowed row evidence, or label them as derived
(parent-pair-derived) so review can judge them as derivations. Either way the
9 sibling entries in 118.3's ceiling are implicated.

### 118.5 An infant's death date migrated to a same-named person, not a split

Correction to a first reading: this is **not** an identity split. The count of
same-named identities in that family region is 13 in both exports. What changed
is which identity carries a death:

| | 2026-12-17 | 2026-12-20 |
| --- | --- | --- |
| identity b. 25 Feb 1871 (the infant, parents recorded) | `BIRT 25 FEB 1871` + `DEAT 27 FEB 1871` | `BIRT 25 FEB 1871`, **no** `DEAT` |
| identity b. 1857 (no parents recorded) | no `DEAT` | **`DEAT 27 FEB 1871`** |

A two-day infant death moved off the infant it belongs to and onto a same-named
person born fourteen years earlier, where it reads as a death at age 13. Neither
identity carries a note explaining the move. This regresses the M094/S02
birth+death fold recorded in section 116 defect (b), whose contract is that a
dead infant exports **once** with both `BIRT` and `DEAT`.

Adjacent, same couple: their children now span a spouse-pair family (8) plus a
separate single-parent family (2), where the 2026-12-17 export had 10 in the
spouse-pair family. That is the intended *shape* of the M097/S02 cross-row
family guard (each row's own parent keeps its own family), so the question is
whether a recorded spouse pair should re-absorb its own single-parent remnants
at export time -- the guard already exempts parents the graph records as
spouses, and this is the child-side mirror of that exemption.

**Suspected sites (unverified, no bisect run):** the M094/S02 fold window and
the death-row attribution corroboration predicate for the migrated death;
`PersonGraph._family_parent_groups` for the family fragmentation.

### 118.6 A `label-straddles-cut` refusal drops a corroborating primary row

`label-straddles-cut` is a known refusal class (section 1). The new measured
fact is its cost on this subject. Refusal reason counts, 2026-12-20 run:

| reason code | lines |
| --- | ---: |
| `no-header` | 7266 |
| `multi-section` | 787 |
| `kind-undecidable` | 135 |
| `combined-father-mother-column` | 104 |
| `label-straddles-cut` | 91 |
| `kind-disagrees` | 50 |
| `too-few-header-tokens` | 10 |

The 91 `label-straddles-cut` lines cover **4 distinct documents**. One is a
primary birth register stating the gen-2 ancestor's birth row **with both parent
cells** plus two siblings under the same parent pair -- i.e. independent
corroboration of 118.1's edge. It is fetched and stored, then refused with
`rows=0` / `refusal=no-parser-registered`, and appears in no `SOUR` of the
resulting identity.

This also starves a tie-break. That identity's birth day is stated two ways --
by register rows and by one *derived family-sheet* `father:` cell six days
apart -- and the day-level birth tolerance resolves it by plurality over source
documents:

```
Sources disagree on birth date (day differs): '<day A>' (2 sources),
'<day B>' (1 source) -- keeping the plurality value. Verify against the
source documents.
```

Three weaknesses, all measured here: the vote counts documents rather than
independent witnesses (the two winners are two volumes transcribing one parish
register); it ignores source rank (the loser is a derived compilation, the
winners primary register rows); and the day drift it adjudicates is the corpus
house style, not a signal -- the same couple's other children differ by days
between two volumes in four cases (24 vs 28 Jun 1881, 6 vs 16 Apr 1884, 13 vs 18
Feb 1875, 17 vs 18 Jan 1872). With the refused document counted the evidence is
3-1; the rule saw 2-1. It picked the right value for the wrong reason, and the
inverted shape (a derived sheet duplicated into two files against one register
volume) would discard the primary register.

Refusing a document whose columns cannot be cut honestly stays correct (INV-03);
fabricating a parent is strictly worse than dropping a row. What is wrong is
that the refusal is DEBUG-only while it changes a tie-break outcome.

### 118.7 What this record does not claim

- **No commit is pinned for anything here.** No bisect was run. 118.1's edge
  predates the last two milestones by two weeks and flips repeatedly, so a
  single-commit cause is unlikely for it.
- 118.1's correctness verdict rests on the operator's own 2026-12-05 `correct`
  verdicts plus a documentary reading of the stored sources. It is the best
  reading of this corpus, not proof.
- 118.2 identifies recall seeding as *a* contributor to the replay/live gap,
  not as the whole of it: seeding accounts for 13 search subjects, and the gap
  is 233 documents.
- 118.3's +1 is measured but **not attributed**.
- 118.5's family-fragmentation half is a judgement about export shape, not a
  demonstrated data error. The migrated death **is** a regression against a
  contract section 116 already records.

### 117.8 Addendum (2026-12-22): the edge measures present on a clean cache, and the flip's mechanism is pinned

Re-measurement of 117.1 and 117.2 at `main`. Counts, years, bound names, code
sites and field names only; no subject, person, place, URL or document text
(INV-05).

**How the clean replay was obtained.** 117.2's zero-miss replay is no longer
reachable: the same invocation now aborts on the first cache miss. The misses
are all POST search queries -- 9 distinct search strings across 16 categories,
144 entries, zero document fetches -- for collateral subjects no earlier live
run ever searched, so no live run ever issued those queries and the cache has no
answer. `scripts/warm_cache_misses.py` healed all 144 through the polite session
in one round (healed=144, http_error=0, network_failed=0), after which the
replay completes clean.

| | 117.2 as recorded | degraded (`--on-miss empty404`) | **clean (`--on-miss abort`)** |
| --- | ---: | ---: | ---: |
| cache hits | 12,323 | 12,230 | **12,375** |
| cache misses | 0 | 144 (synthetic 404s) | **0** |
| live requests | 0 | 0 | 0 |
| `degraded` | false | true | **false** |
| review documents | 802 | 805 | **806** |
| base graph individuals | 4,510 | 4,556 | **4,556** |
| blood relatives | 83 | 356 | **356** |
| closure `.ged` individuals | 189 | 850 | **850** |
| ancestors | 6 | 8 | **8** |
| gen-3 edge | absent | present | **present** |

**The warming was inert.** Clean against degraded: zero stable-id difference in
the closure (829 both ways), identical 4,556 individuals and 4,397 distinct
stable ids, identical 241-person searched sets, and a three-line difference in
`NOTE` count. For these 9 collateral subjects "no answer" and the real answer
produce the same graph, so the degraded figures were already sound.

**117.1 measures closed at this commit.** The edge is present in a clean
zero-miss replay, including with the exact person content that produced the
edge-absent shape at the older commit (same stable id, same 1864 death). One
commit-pinned clean sample, not a re-run of the nine.

**117.2's conclusion inverts.** The instrument reaches 806 of the live run's
documents and exports 850 where 117.2 recorded 189. The methodological warning
survives in sharper form: the replay's *reachable set* is itself cache-dependent,
so a richer cache can move or break a replay rather than stabilise it. The
recipe that fixes it is iterative warming to convergence -- one round sufficed
here -- and section 116's acceptance census is still owed a re-read against a
converged replay.

**The flip's mechanism, pinned.** 117.1 records that "nothing in the run logs
explains the difference". Two runs at one older commit (identical tool-sha,
identical parameters, differing only in cache state: 32 live requests against 0)
reproduce the flip and locate it. Their logs are byte-identical for 66 lines and
diverge inside the fourth person's search, on the same six documents:

1. `_resolve_mother_cell` rule 2 (`odessa_tool/crawl.py`) fires in the
   edge-absent run: `graph.parents_of(father_id)` already holds a person whose
   identity key matches the mother cell, so the cell is withheld as the father's
   own mother (the child's grandmother).
2. That sets `mother_withhold_reason`, which the guard in the parent-pair split
   path (`odessa_tool/crawl.py`, the `primary_child_suffix is None and ...`
   condition) uses to suppress the split -- by design: a withheld parent cell
   must never drive a parent-conflict split. The same flag gates five linking
   paths.
3. No split, so no pair-specific identity, so the gen-3 couple never attaches:
   6 ancestors instead of 8.

Predicate counts across the three runs -- grandmother withholds 6 / 8 / 6 and
parent-pair splits on the deciding register document 2 / 0 / 3 (older-commit
edge-present, older-commit edge-absent, clean replay at `main`) -- track the
edge state exactly.

Ruled out for that pair, each measured: documents not fetched (all four evidence
documents returned `ok`, including the register stating the attachment row with
both parent cells); search order (identical for the first 170 of 227/232
searches); the per-person document set (identical six); budget (0 live requests,
budget never approached); and hash-order instability (`parents_of` is
`sorted(set(...))`, the couple-partner helper uses insertion-ordered dicts).

**What this addendum does not claim.** The root trigger for the older commit's
divergence is still open: with 66 identical log lines the differing input is
unlogged accumulated state, and it is not pinned. The differing stable ids and
the 1864 death on the gen-3 ancestor are *downstream* of the divergence (both
appear only after log line 2670, the divergence is at line 67), not its cause --
a first reading had that backwards. 117.1's nine-run table still carries no
commit per run, and the runs span a range in which the identity and family
fusion behaviour changed, so it cannot be read as nine samples of one system.
117.3 through 117.6 are untouched by this addendum.

## 118. Backlog (finding): one outlier sibling birth year withholds a correct parent-child edge -- `max(sibling_years)` is not outlier-robust (2026-12-22)

`PersonGraph._child_predates_parent_family` (`odessa_tool/graph.py`) bounds a
parent's birth window from the birth years of that parent's *other* children,
and reduces them with `latest_family = max(sibling_years)`. A single wrong
sibling year -- a transcription typo in the corpus, parsed faithfully -- moves
the floor far enough forward to reject every correctly dated earlier child of
the same parent. Counts, years, bound names and field names only; no subject,
person, place, URL or document text (INV-05).

### 118.1 The arithmetic

Measured instance: a family-sheet child row states a birth 125 years after the
year its siblings and its own family block imply (the source states it; the
parser read it correctly -- this is not a parse defect). The row sits in a
*different* family block of a multi-family document than the parent whose
sibling set it reached.

For one parent/child pair in that family (parent's stated birth 1809, child's
stated birth 1844, a 35y gap the direct `check_parent_child` accepts cleanly):

| sibling set | floor (mother 52y / father 75y bound) | vs. latest possible parent birth (1832) | verdict |
| --- | ---: | ---: | --- |
| with the outlier year present | 1937 / 1914 | floor is later | **edge withheld** |
| outlier removed (latest real sibling 1864) | 1812 / 1789 | floor is earlier | edge admitted |

The bound constants are `MAX_MOTHER_CHILD_GAP_YEARS` (52),
`MAX_FATHER_CHILD_GAP_YEARS` (75) and `MIN_PARENT_CHILD_GAP_YEARS` (12) in
`odessa_tool/sanity.py`; the 52y/75y figures the withhold note prints are what
identified this predicate as the one that fired.

### 118.2 Blast radius, measured at the commit where it was live

Two exports of the same subject at one commit, parameters identical:

| | export 1 | export 2 |
| --- | ---: | ---: |
| `other recorded children` withholds | 70 | 97 |
| of those, driven by the single outlier row | 6 | **36** |
| withholds citing a sibling >90y after the child | 6 | 36 |

Ten distinct children of one parent (stated births 1829, 1832, 1835, 1837,
1840, 1842, 1844, 1846, 1849, 1864) were withheld from that parent on the
strength of the one outlier. The outlier's own node ends the run disconnected
-- its edge is withheld too, but only after it has bounded the window.

### 118.3 A second, separable point: the call site is wider than the docstring

The docstring scopes this predicate to the shape where the parent has **no**
stated birth year ("the measured shape has none on the parent"), and the
sibling-derived bound is the only available evidence. The call site does not
gate on that: it runs the predicate for every parent whose direct
`check_parent_child` returns no violation. In the measured instance the parent
had a stated birth year 35 years before the child's -- consistent, and accepted
by the direct check -- and the sibling-derived bound overrode it.

### 118.4 Status: latent, not live

The predicate is unchanged (a pickaxe search for `sibling_years` across the
range is empty) and `max(sibling_years)` is still present on `main`. What
changed is its input: the identity/family-fusion work stopped the cross-block
mis-attachment that put the outlier into that parent's sibling set. At `main`
the same source row is still fetched and the same person still minted, yet
**zero** withholds cite that year and zero cite any sibling more than 90 years
after the child.

So this is hardening against the next outlier, not a repair of a current
defect. Any corpus row with a mistyped year re-arms it, and the corpus is
transcribed by hand.

### 118.5 Shape of a fix (undesigned)

Both parts would ship default-on with a `--no-*` field rollback, per the usual
posture:

1. **Gate the fallback on the parent having no usable stated birth year** --
   the documented intent. When the parent's own stated birth is already
   consistent with the child, a sibling-derived bound can only subtract.
2. **For the genuinely undated-parent case, drop siblings whose own stated year
   is impossible for that parent before reducing.** Pure arithmetic over stated
   years; no name comparison of any kind, so INV-02 is untouched.

Either way INV-03's posture is already correct and must stay: the withhold
keeps both people and writes a note naming the bound it used, which is the only
reason this was findable from an export.

## 119. Placeholder parent cells, and two identity keys that are not keys (2026-12-22)

Three findings from chasing why one stable id carried fourteen exported
records. One is fixed here; two are measured and reported rather than fixed,
because their fixes are either harmful or a migration. Counts, years, code
sites and field names only; no subject, person, place, URL or document text
(INV-05).

### 119.1 A placeholder parent cell was minting a person (FIXED)

The corpus writes an unknown parent cell as a placeholder token. The
family-sheet parser has refused these since the blanked-surname defect
(section 86 item 2); the register parser's name-shape check
(`registers._father_cell_is_name`) rejected only digit-bearing and dotted
cells, so a placeholder was name-shaped and minted a person per occurrence:
an unknown father column became an exported person whose given name is the
placeholder, under the child's surname.

Each parser owned its own copy of the vocabulary, which is how they drifted.
They import each other only at function scope, so the set and the predicate
now live in `normalization` (`PLACEHOLDER_NAME_TOKENS`,
`is_placeholder_name_cell`), which both import at module scope;
`extraction._NOT_A_NAME` and `_is_placeholder` keep their names and delegate.

Four register parent-cell paths are guarded: REG-FM father (the one that was
minting) and mother, and **both sides of REG-P's single Parents cell, which
had no name-shape check at all**. Same refusal class as the existing non-name
father cells, refused the same way -- no fabricated parent, while the child's
own fact is still emitted (INV-03).

Corpus prevalence, over the 806 documents the pinned subject's run reads:

| placeholder shape | documents | cells |
| --- | ---: | ---: |
| bare `?` | 128 | 5,483 |
| bare "no entry" | 103 | 12,086 |
| bare "unknown" | 33 | 501 |
| bare "none" | 14 | 121 |
| bare "n/a" | 1 | 2 |

That count is a **ceiling, not a cost**: most documents carrying placeholders
are in formats the register parser refuses wholesale, so their cells never
became candidates. The shipped cost was 15 nodes, stable across three
exports. Measured on a clean zero-miss replay before and after:

| | before | after |
| --- | ---: | ---: |
| placeholder-named nodes | 15 | **1** |
| exported individuals | 4,556 | 4,541 |
| records sharing a stable id | 159 | **146** |
| closure `.ged` individuals | 850 | 850 |

**No rollback flag**, deliberately: the sibling non-name rules ship without
one, `register_candidates` takes no config, and a cell that states no name is
not a policy choice. Flag this if the milestone posture should win instead.

### 119.2 The surviving placeholder node is a different case, and should stay (FIXED, presentation only)

One placeholder-named node survives the fix and should. It comes from a death
register row whose remarks record a stillbirth and a lifespan in hours, and
the placeholder sits in the **child's own name column**, not a parent column.
There it means "this child existed and was never named", not "I do not know
who this was" -- the opposite of 119.1, where minting a person fabricates one
from absent data. Blanket-guarding the subject column would delete a real
infant (INV-03's whole posture).

What was wrong is only the **display name**: the export wrote the placeholder
as a given name. GEDCOM's form for an unnamed person is the surname alone,
which `write_gedcom` already emitted when the given part was absent -- a
placeholder was merely truthy. The given part is now treated as absent when
it is one, so that existing branch handles it.

Two surfaces are deliberately **not** changed, and must stay that way:

- `Person.display_name` -- the verdict stable key is built from it (119.3),
  so changing it would silently invalidate every stored verdict.
- the CSV `given_name` column -- it reports what the row states, and the
  placeholder is what the row states.

The minting rule for the subject column is untouched: this is a rendering
change, and an unnamed person keeps their node and every fact (INV-03).

### 119.3 The verdict stable key names more than one fact (CENSUSED, not fixed)

`review_verdicts.stable_key_for_fact` keys a fact on its owner's **display
name** -- for a relationship, the sorted name pair -- plus the field and
value. No birth data, no stable person id, no parentage. So every
relationship fact between any two people sharing those names collapses onto
one key. A test pins the collision against the live key function.

The gate resolved a verdict through a `stable_key -> fact` map built by
**last-write-wins** over the export's fact map, so when two facts collided the
winner depended on export iteration order and a verdict recorded against one
edge was judged against another, with nothing said.

`census_stable_key_ambiguity` now builds that map and counts where it is
ambiguous. **Resolution is unchanged -- last write still wins** -- because
refusing to resolve a colliding key would turn facts the gate currently finds
into `correct_lost` and red the floor gate on an ambiguity nobody has been
shown yet. Surfaced as a conditional console line and a
`stable_key_ambiguity` block in the report JSON, kept outside `counts`
(pinned against the golden baseline). Counts, fact kinds and field labels
only -- the key embeds display names, so neither it nor any name enters the
census.

**Lead, not a conclusion:** this is the shape section 117.3 reports as "five
reviewed-wrong parent-child facts share one stable key", and it is a
candidate explanation for 117.4's sidecar carrying both `correct` and
`incorrect` for what looks like one sibling pair -- two *different* edges
sharing one key would read exactly that way, and the operator would not be
contradicting themselves at all. **Unverified**: the verdict sidecar is not
reachable from a fresh clone, so the test is to pull the records behind that
key and check whether they name different person ids or different source
documents. If they do, 117.4's framing needs rewriting before any work on
derived siblings.

### 119.4 The export's `stable_id` column is not a key (CENSUSED, not fixed)

`person_stable_id` hashes the name key plus birth year/place and death
year/place, and nothing else. Measured on the pinned subject: **138 ids shared
by 297 of 4,556 exported people** (3.1%), multiplicity 129 pairs, seven
triples, one group of four and one of fourteen. **Every colliding record is a
distinct graph person** -- zero groups share a `P<n>` handle -- so this is not
an export duplication bug but a genuine key collision between people the graph
deliberately keeps apart.

Two populations, with different causes:

- **15 groups carry neither a birth nor a death date**, so the id reduces to
  the name key alone. The group of fourteen was this, and 119.1's fix removed
  it: these were placeholder nodes, not people.
- **123 groups carry a birth date and share it**, differing only in recorded
  parentage; 121 of 138 groups carry a recorded parentage. These are the
  identities the **pair-aware parent-conflict split** mints, and they are
  content-identical *by construction*: that split distinguishes people by
  parentage, and the id payload does not include parentage.

So the id's stated contract -- a re-crawl that renumbers `P<n>` still resolves
the same person -- is **not satisfiable from content alone** for the second
population.

Not fixed, and not cheaply fixable. Comparing names is forbidden (INV-02, and
these may really be different people). Adding parentage to the payload would
both shift the id when parentage is later discovered -- destroying the
cross-run stability it exists to provide -- and invalidate every binding
already minted against the current `_IDENTITY_PAYLOAD_VERSION`: a migration,
not a slice. An arrival-ordered disambiguator is worse, because section 117.8
shows arrival order is itself not stable.

What ships instead is `PersonGraph.stable_id_collision_counts` and a third
counts-only artefact, `_identity_summary.json`, beside the scope summary --
deliberately not new keys on the run summary, whose payload is pinned and must
not grow. A run whose ids collide also logs one WARNING naming the counts and
pointing a cross-run consumer at the per-run `P<n>` handle. The artefact is
non-fatal: a failure to write it warns and continues.

Trend across four exports of the same subject, newest last: 178, 175, 159,
**146** colliding records. Improving, and 119.1 accounts for the last step.

### 119.5 Priority, and what this record does not claim

Ordering, after measurement revised it twice:

1. **119.3** -- a verdict silently binding to the wrong edge is a correctness
   problem in the instrument used to judge correctness, and it sits under two
   open findings.
2. **119.1 and 119.2** -- done. Small and local; 119.1's real harm was the
   two placeholder nodes that had been linked into families as spouses.
3. **119.4** -- the genuine design tension, biggest change, least urgent now
   that the fourteen-record group is gone.

Not claimed:

- 119.3's connection to 117.3 and 117.4 is **a lead**. No sidecar record has
  been examined.
- 119.4 is a statement about the *export column*, not about the graph: within
  one run `P<n>` names a person exactly, and the graph is right to keep these
  identities apart.
- 119.1's corpus table counts placeholder *cells*, not nodes they would mint.
  The parsed-format subset was not isolated, so the real exposure is somewhere
  between 1 and 5,483 and nearer the former.
- Separately noted while reading the code: `AGENTS.md` still says REG-P is
  unparsed, but `_parse_reg_p_rows` is wired into `register_candidates`. The
  statement is stale; the architecture note needs correcting independently of
  this section.
