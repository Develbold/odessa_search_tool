# Open tasks

Findings from the analysis pass that were deliberately left open, with
enough context to pick each up cold. Closed findings are not listed here
-- they are in `git log`.

## 1. Only one register format is parsed

`odessa_tool/registers.py` handles REG-FM (separate Father and Mother
columns) and refuses everything else. Still unparsed, per
`docs/vital_record_formats.md`: REG-P (single "Parents" column, 33 docs),
MARR (30), EWZ resettlement index (57), GEDLIST (22), and ~25 one-off
layouts. Of the 57 documents whose header names both a Father and a
Mother, the column splitter refuses 5 outright and a further 9 are
dropped because their father column does not hold names -- those 14 are
the cheapest next increment, since the format is already understood.

## 2. Numbered spouse labels break the whole sheet

`_FAMILY_SHEET_LABEL_RE` matches `wife:` but not `wife 1:` / `wife 2:`,
which the Koblenz sheets use for a remarriage. 2,913 such rows appear in
the cached corpus (1,303 `wife 1`, 1,302 `wife 2`, 112 `wife 3`, plus
`husband 1..3` and `mother 2`).

The cost is not just the skipped row. An unmatched line ends the current
block in `_segment_family_group_sheets`, so the sheet is cut in half and
the children land in a fragment with no husband or wife, which
`_parse_family_group_sheet_block` then discards. This family:

    husband:   Vogt   Andreas    14 Apr 1883 Alt Elft   m. 8 Nov 1909 in Albota
    wife 1:    Farndbrook   Dorothea   12 Jun 1887 Tschemtschelly   d. 1933 in Eichedorf
    wife 2:    Roth      Rosine                                  geb. Sterbgrund
    children:            Oskar       1 Sep 1910   m. Olga Ahlried
                         Else        5 May 1912   m. Gustav Ahlhorst
                         ... 3 more

currently yields one husband, no wife, and no children at all.

Matching the label is trivial; deciding what to do with the result is
not. `_FamilySheet` has a single `wife` slot, and the sheet does not say
which children belong to which marriage. Getting that wrong would invent
parent-child edges rather than merely miss them, so this needs a design
decision before a regex change.

## 3. The parent/child gap check still misses its own target case

`MAX_MOTHER_CHILD_GAP_YEARS = 52` was chosen to catch a skipped
generation, but a grandmother recorded as the mother at the low end of
that range -- a 45-52 year gap, common when both generations married
young -- still passes. Tightening below ~50 would start rejecting genuine
late motherhood, which is well attested in these records. Left as a
partial mitigation. Worth revisiting only if a real case turns up.

## 4. The request budget is still exceeded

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

## 5. Vital facts are exported without their source

Every `BIRT`/`DEAT`/`SEX` value in the GEDCOM is asserted with nothing
saying where it came from. Relationships are already covered --
`_format_provenance` in `gedcom_export.py` writes the document URL and
the evidence snippet into the `FAM` note (or an `INDI` note for
candidates below `min_confidence_for_structural_fam`) -- but the facts
about the individuals themselves are not.

Measured on `odessa_results/MusterWoltdamm_Lydia.ged` (47,979 individuals), of
the 46,437 carrying a birth, death or sex fact:

    no Source: URL at all                  44254   95.3%
    exactly one, still not per-fact          313    0.7%
    several, fact unattributable            1870    4.0%

The 95.3% is structural, not an export bug. `Person.sources` is only
appended in `crawl.py` at the search-hit level -- "this document
mentioned this person" -- so it is populated only for people the crawl
searched in their own right. Almost everyone is created instead from
another person's family sheet, via `person_facts` / `parent_child_facts`,
and `PersonFact` carries no `document_url` and no `evidence_snippet` at
all, unlike `ParentChildFact`, `MarriageFact` and `RelationCandidate`.
So there is nothing for the exporter to write even if it wanted to.

Where a URL does survive, it still does not identify the fact's origin.
`@I3@` Wilhelmine Mueller exports `BIRT 6 FEB 1922 / Blumental` above eight
`Source:` lines, any one of which could be where the date came from; one
individual carries twenty.

What is wanted: each exported fact accompanied by the document URL it was
read from and the returned text that supports it, so a value can be
checked against its source without re-running the crawl.

Three things to settle before writing code:

**Threading the provenance through.** `PersonFact` needs the
`document_url` and `evidence_snippet` fields its sibling fact types
already have, `_family_sheet_candidates` needs to fill them, and
`merge_person_attrs` needs to record provenance per field rather than
appending to a flat `Person.sources` list -- it currently applies
first-seen-wins across `**scalar_attrs` with no memory of which document
won.

**How much returned text.** Not the whole response: cached documents run
up to 3.3MB and the full export is already 67MB. The matched sheet row or
block -- the granularity `evidence_snippet` already uses for
relationships -- is the honest unit. Worth measuring the size increase
before committing, since it lands on ~46k individuals.

**Which GEDCOM shape.** Relationship provenance currently goes in a
`NOTE`, which Gramps shows but treats as prose. Real `SOUR` records with
`PAGE`/`TEXT` under each fact are what a genealogy tool expects and can
filter on, at the cost of a second record type in a writer that has so
far stayed deliberately minimal. Matching the existing `NOTE` style is
cheaper and worse; this is the decision, not the regex.

## 6. A warm re-run is CPU-bound, and `normalize_name` is most of it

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

## 7. Subject-independent parsing is redone for every subject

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

## 8. Most search requests return nothing, and one category never hits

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

## 9. The response cache is uncompressed and records no provenance

`.odessa_cache` holds 243MB across 13,001 files: 12,535 search responses
(49.5MB, median 434 bytes) and 465 documents (165MB, averaging 347KB).

**Uncompressed.** Gzipping a 600-file sample gave 5.9x, which would take
the whole cache from 243MB to about 41MB. These are plain-text genealogy
tables. A read path that accepts both plain and gzipped entries would
avoid re-fetching anything on migration.

**No record of what a key is.** `_cache_write` stores `status_code`,
the final `url`, `text` and Content-Type. Searches are POSTs, so the
stored URL is just the action endpoint -- the name and category exist
only inside the hashed key. The cache cannot be audited, queried ("what
do we have for the Bessarabian category?"), or selectively invalidated.
Recovering the per-category figures in task 8 required brute-forcing
SHA-256 keys across 405 names x 16 categories. Storing the request
payload alongside the response costs about 100 bytes an entry.

**Negative caching is right and works**: those 7,278 empty searches are
never re-fetched.

**One thing deliberately not worth fixing.** Every document fetch pays
an http->https redirect: the site links `http://`, the cache key is
computed on that, and the stored final URL is `https://`. Normalizing
the scheme before requesting would save one round trip -- about 100ms
against a 2,500ms throttle -- but it changes the cache key and would
invalidate all 465 document entries, costing ~20 minutes of re-fetching
and a pile of avoidable load on odessa3.org. Leave it.

## 10. The committed golden regression gives zero coverage of `_parse_rows`'s productive path

Verified by running both memoized functions directly against the two
`GOLDEN_SUBJECTS` fixtures:

    document_family_group_sheet.txt: _parse_rows -> 0 rows | _segment_family_group_sheets -> 2 segments
    document_german_narrative.txt:   _parse_rows -> 0 rows | _segment_family_group_sheets -> 0 segments

`registers._parse_rows` is one of the two functions this phase memoized
(task 7), and `tests/fixtures/` has no REG-FM register document for it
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
a `husband:`/`wife:` row and so contributes nothing to the golden
output (the same numbered-spouse-label gap task 2 describes).
`_parse_rows` is the one function with no coverage at all.

Closing this needs a synthetic REG-FM fixture added to
`tests/fixtures/` and `GOLDEN_SUBJECTS` (reusing the literal already in
`tests/test_registers.py`'s `_DOC`), and `extraction_golden.json`
regenerated against it. Deliberately left for Phase 2 ("Named Invariant
Guards") rather than fixed here.
