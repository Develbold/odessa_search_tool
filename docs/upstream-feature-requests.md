# Upstream feature requests

Requests to file against this repository, derived from inspection of the
code at v0.3.0 and from this repository's own measurements. Opening them
in the tracker is operator action at ship time; this file is the filing
source.

## Conventions

- **Code anchor.** Every item names the symbol and the file:line at the
  v0.3.0 tag `3b6093f` (GPL-3.0-or-later), never a moving branch tip.
- **Measured evidence.** Every item cites a count taken from a tracked
  document in this repository (`docs/vital_record_formats.md`,
  `docs/open_tasks.md`) or a counted code path. An item with no such
  evidence base is dropped rather than filed (see "Not filed", below).
- **Structural example.** Examples are shapes only: angle-bracket
  placeholders for names, dates and row text. No real research subject
  appears in this file, and none may appear in the filed issue text.
- **One issue per item**, titled `FR-nn: <the gap, in one line>`, carrying
  the anchor, the measured evidence and the structural example below.

The precedent for the shape of the de-scrape requests below is this
repository's own M072 change: the per-run tier histogram
(`odessa_tool/crawl.py` `TIER_HISTOGRAM_SUFFIX` :5374, written at
:6033-6037) replaced a hand-parsed log stream with a persisted,
counts-only artifact, and the comment at :6025-6032 states the
motivation. The requests below ask for the same treatment for the
remaining consumers.

---

## FR-01 — chronicle-format parser for narrative village compilations

**Gap.** Chronicle-style village compilations (narrative and mixed-layout
documents) are read as `DocumentFormat.PROSE` or classified into the
`OTHERH` bucket, where every layout but the two the bucket's parser knows
(glueckbm, kobbess) refuses by name (`otherh-layout-unreadable`). The
PROSE grammar
(`odessa_tool/non_bessarabian.py` `_parse_psl_records`, registered at
:3670) emits a name-mention person fact with no vitals for a row that
states no relationship, and review candidates for the relationships a row
does state; it reads no date at all (its own docstring at :3202-3203:
"No date is read by this grammar, so no fact or candidate invents one").
`_project_records` (:3289) gates `PROSE` and `OTHERH` out of the generic
fact projection (:3303-3308), and the production crawl passes no
`CandidateStore`, so the relationship claims are counted in the
per-document DEBUG line and dropped. A chronicle document that states
birth data and parentage therefore contributes at most a name-mention
fact: the dates and relationships it plainly states never reach the graph.

**Code anchor (v0.3.0 `3b6093f`).** `odessa_tool/non_bessarabian.py`
`DocumentFormat` :239-255, `_project_records` :3289,
`_project_prose_records` :3191-3285,
`register_parser(DocumentFormat.PROSE, ...)` :3670;
`odessa_tool/extraction.py` `_segment_family_group_sheets` :843 and
`_parse_family_group_sheet_block` :1007 (the only format that yields
facts from a compilation sheet).

**Measured evidence.** In the format survey's cache snapshot
(`docs/vital_record_formats.md` § "What was measured"): of 382 fetched
documents, 79 (21%) yield at least one parseable family sheet and 303
(79%) yield none. The unparsed 303 include `PROSE` 61 documents /
233,845 data rows and `OTHERH` 31 documents / ~25 mutually incompatible
layouts. The survey's own reading of that result: "roughly four out of
five documents the crawl pays a rate-limited, budget-capped request for
are read and discarded."

**Structural example.**

    <place> village chronicle, <period>
    <Given> <Surname>, born <DD Mon YYYY> in <place>, son of <Given> <Surname>
    and <Given> <Surname>; married <Given> <Surname> in <YYYY>.

**Ask.** A chronicle-format parser that reads a narrative or mixed row
into person facts with the dates the row states, following the review-gate
convention already in the file (candidates first; a format that cannot be
read refuses by name rather than returning nothing), or a named refusal
code if the layout is out of scope. Dates read only when the row states
them; nothing inferred.

---

## FR-02 — child-row indexing for surname-less family-sheet children

**Gap.** Family-sheet children are parsed from continuation rows that
carry no surname column: `_CHILD_CONTINUATION_RE`
(`odessa_tool/extraction.py` :192) matches the `children:` block's
indented rows, and `_row_from_fields(..., has_surname_column=False)`
(:1077-1080, with the branch at :667-670 setting `surname = None`) keeps
the given name and the stated dates only. The child's surname is
recoverable from the same sheet -- its `husband:`/`wife:` rows state it --
but the child row itself carries none, and no code path derives a
`(child_given, sheet_surname)` pair for a child row. A cold search by the
child's own name therefore reaches the child only if the site's literal
index happens to hold the surname on that row, and a row that states no
surname cannot match a full-name phrase.

**Code anchor (v0.3.0 `3b6093f`).** `odessa_tool/extraction.py`
`_FAMILY_SHEET_LABEL_RE` :191, `_CHILD_CONTINUATION_RE` :192,
`_row_from_fields` :649-670, child-row construction :1077-1080;
`odessa_tool/site.py` :217-218 (the two-order literal query);
`odessa_tool/config.py` `search_subjects` :119 and
`odessa_tool/crawl.py` :5634-5664 (the existing terminal-direct-subject
enqueue the fix reuses).

**Measured evidence.** `docs/vital_record_formats.md` measures 79
documents yielding at least one parseable family-group sheet; every such
sheet's children are emitted through the continuation-row branch
(:1077-1080), which builds the row with `has_surname_column=False`, so
the child `_PersonRow` carries `surname = None` by construction and no
child row carries a surname field. The operator's gitignored
verification fixture (`case-001`, path and case id only; the identities
are not in any tracked file) records two such family-sheet children:
both are reachable today only by crawling from the parent, and neither is
reachable by a cold search by the child's own name.

**Structural example.**

    children:
        <Given>        <DD Mon YYYY> <place>
        <Given>        <DD Mon YYYY> <place>

(The second column is the stated birth data; the row states no surname.)

**Ask.** Derive the child subjects from the parsed sheets and enqueue
each as a terminal direct search subject under the sheet surname, using
the existing `search_subjects`/queue machinery (no new search mode, no
extra query form), deduped and bounded by the ordinary budget and
politeness gates. Expose the sheet surname alongside the parsed child row
in a structured per-document field so a caller can form the pair without
re-parsing the text.

---

## FR-03 — married-name search semantics

**Gap.** The query is the subject's stored `(given, surname)` in two
literal orders only (`odessa_tool/site.py` :217-218, looped at :226).
There is no alternation across surname conventions, and the variant table
that exists canonicalizes spelling variants of one surname only
(`odessa_tool/data/name_variants.json` `surname_groups`, flattened in
`odessa_tool/normalization.py`). The corpus states the same woman under
two conventions: a register's mother cell states the maiden surname while
a marriage register states the bride under her surname at marriage. A
search built from one of the two cannot reach rows indexed under the
other.

**Code anchor (v0.3.0 `3b6093f`).** `odessa_tool/site.py` :203-218 and
the loop at :226 (the literal two-order phrase, no partial or alternate
form); `odessa_tool/data/name_variants.json` `surname_groups` :3-15;
`odessa_tool/normalization.py` `_flatten_groups` :82 (called at :134);
`odessa_tool/extraction.py` wife-row parsing :1105-1134.

**Measured evidence.** `docs/vital_record_formats.md` measures, over
216,822 REG-FM rows, 170,801 mother cells (78.8%) in the
`Maidensurname, Given` shape, while the MARR family states both spouses as
`Surname, Given` (27,385 of 27,407 groom fields and 27,251 of 27,407 bride
fields parse in that shape). `docs/open_tasks.md` §17 class 2 records the
consequence on the extraction side: a `wife:` row that carries a married
rather than a maiden surname leaves her parents' surname matching neither
stated surname, so the grandparent pair is withheld (persons kept, parent
edge lost) and one INFO line `unreconcilable-grandparent-pair` is logged
per sheet.

**Structural example.**

    wife:    <MarriedSurname>, <Given>       <DD Mon YYYY> <place>
    mother:  <MaidenSurname>, <Given>        <DD Mon YYYY> <place>

**Ask.** When one document states both a married and a maiden surname for
one person, record the alternate surname as a search variant and search it
as an additional terminal subject through the existing queue (bounded by
the same budget and delay), or expose the alternate in a structured field
the caller can enqueue. Exact-string alternation only; no fuzzy or
edit-distance matching (INV-02).

---

## FR-04 — machine-readable per-category search outcome events

**Gap.** The per-category outcome exists inside the engine and is thrown
away. `search_all_categories` (`odessa_tool/site.py` :182-236) holds
`hits: list[SearchHit]` per person per category, truncates it at
`max_hits_per_category` (:235) and returns only the merged list. What a
consumer can observe is the in-flight phase marker
(`Phase("searching", index, len(categories), category_display)` :223) and
the per-search DEBUG line `"    -> %s (%s)"` :122, stitched with the
request-failure warning :132. All-category runs emit no category list at
all: `select_categories` returns at :157-158 before the `"Searching %d of
%d categories"` line at :177, so the only per-category signal is the
phase churn and the DEBUG stream. Hit counts are not exposed at all.

**Code anchor (v0.3.0 `3b6093f`).** `odessa_tool/site.py`
`search_all_categories` :182-236, the per-category loop :221-235,
`select_categories` :140-178, `run_search` :96-136;
`odessa_tool/crawl.py` :5807-5864 (the calling loop).

**Measured evidence.** `docs/open_tasks.md` §7: 12,535 search responses in
the cache, of which 7,278 (58.1%) returned zero hits. Per-category yield,
recomputed from the cache keys, ranges from 2,803 hits over 760 searches
(Bessarabian Collection) to 0 hits over 266 searches (History Books); the
same section records that the cache stores no query, so the yield could
only be recovered by recomputing SHA-256 keys. The engine had every one of
those numbers in memory and emitted none of them.

**Structural example.** One event per category per person:

    {"category": "<display name>",
     "orders": ["<given> <surname>", "<surname> <given>"],
     "hits": <int>, "outcome": "<kept|empty|error>", "kept": <int>}

Counts and display names only: no row text, no name value beyond the
orders the caller already supplied, so the record is INV-05-safe.

**Ask.** Emit a per-category search outcome event (category display name,
name orders attempted, hit count, kept count, outcome) from the
per-category loop, and/or persist the same counts in the run's output
directory in the M072 form (a counts-only JSON artifact next to
`_tier_histogram.json`).

---

## FR-05 — structured per-document fetch outcome including failures

**Gap.** The success half is already structured: the caller's text store
receives every fetched document, so a document that was fetched and parsed
is observable. The failure half is a log line only: `fetch_document`
(`odessa_tool/site.py` :239-256) returns `None` after
`logger.warning("    Failed to fetch document %s: %s", url, exc)` :252,
and no structured record names a failed fetch, so a consumer of the run
cannot tell a failed fetch from a document that was never linked.

**Code anchor (v0.3.0 `3b6093f`).** `odessa_tool/site.py`
`fetch_document` :239-256, the failure warning :252; the fetch call site
in `odessa_tool/crawl.py` :5829 and :5837, with the successful text stored
in `document_texts` at :5842.

**Measured evidence.** `docs/vital_record_formats.md` § "What was
measured": 382 fetched documents, of which 303 (79%) yield no parseable
family sheet. `docs/open_tasks.md` §8 records 465 document cache entries
in the real cache at a later census. Because neither a failed fetch nor
an unproductive fetch produces facts, the document outcome is the
load-bearing per-run metric and it currently has no structured form.

**Structural example.**

    {"url": "<document url>", "outcome": "<ok|failed>",
     "error": "<error kind or empty>"}

**Ask.** The failure half of a per-document event: for each fetch, the
URL, the outcome and (on failure) the error kind, emitted as a structured
event or persisted counts artifact. Document successes need no new
channel (see "Not filed").

---

## FR-06 — structured terminal run summary / request counts

**Gap.** The run's terminal summary is one formatted log line:
`"Crawl finished: %d people, %d relationships, %d requests used (%d
served from cache)."` (`odessa_tool/crawl.py` :5873-5879). The live
counters behind it are already a structured channel during the run
(`PoliteSession.request_count` / `cache_hit_count`,
`odessa_tool/http_client.py` :106-107, attached as `state.session` at
`odessa_tool/crawl.py` :5667), but nothing survives the process: a
consumer that reads a finished run's counts has only the log text, and
the counts are the numbers that bound the request budget.

**Code anchor (v0.3.0 `3b6093f`).** `odessa_tool/crawl.py` the finished
line :5873-5879, the `state.session` attachment :5667; the M072 artifact
precedent :5374, :6025-6037; `odessa_tool/http_client.py` :106-107.

**Measured evidence.** `docs/open_tasks.md` §3 records the measured budget
overshoot: the crawl restarts a person's whole search when the budget runs
out, spending up to `2 * len(ODESSA_CATEGORIES) + max_docs_per_person`
requests past `--max-requests` -- 42 requests with the default all-16
category search, 12 with a single `--categories` value. `docs/open_tasks.md`
§7 records 12,535 search responses in the cache. The run that spends those
requests reports them once, as text.

**Structural example.**

    {"people": <int>, "relationships": <int>, "requests_used": <int>,
     "served_from_cache": <int>, "budget": <int>, "categories": <int>}

**Ask.** A run-complete structured report (final people, relationships,
request count, cache-served count, budget and category count) persisted in
the output directory in the M072 counts-only form, or a documented stable
contract on the `state.session` counters as the fallback.

---

## Not filed (no upstream evidence base — E3)

These were considered and dropped: the evidence does not support an
upstream change, or the capability already exists at `3b6093f`.

1. **A new enqueue mechanism for child subjects.** `CrawlConfig.search_subjects`
   (`odessa_tool/config.py` :119) already defines the terminal
   direct-search contract, and `odessa_tool/crawl.py` :5634-5664 already
   enqueues and dedupes it. FR-02 asks for derivation, not machinery.
2. **A RENZ / village-family-list parser.** Already present and
   registered at `3b6093f` (`DocumentFormat.RENZ`
   `odessa_tool/non_bessarabian.py` :249, `_parse_renz_records` :1867,
   `register_parser` for RENZ in the registration block). Measured in
   `docs/open_tasks.md`: 9 of 9 RENZ documents parse, 5,686 rows, 642
   pairs. Filing a parser request would be unfounded.
3. **Structured document-success events.** Already structured: the text
   store receives every fetched document. Only the failure half is a
   string dependency, and that is FR-05.
4. **A given-only or partial-name query mode.** No evidence base yet: the
   engine's only query construction is the two-order full-name phrase
   (`odessa_tool/site.py` :203-218). Whether that phrase reaches
   surname-less rows is a property of the site's index, not of this
   repository's code, and the fixture run that would settle it is the
   SC2 verification. Filed only if that run shows the full-name phrase
   cannot reach the rows.
5. **Changing the default category set.** `--categories` already exposes
   the choice (`odessa_tool/site.py` `select_categories` :140-178), and
   `docs/open_tasks.md` §7 measures why the low-yield categories stay:
   21 documents are reachable through no other category. That is a
   documented cost, not a defect to file.

## Filing discipline (INV-05 / N3)

- Every item above is anchored at `3b6093f` and carries a measured count
  from a tracked document; an item that loses its anchor or its count when
  the code moves is re-derived before filing, not re-worded around.
- Filed text carries structural examples only. No research subject's name,
  date of birth or date of death, and no verbatim row from a fetched
  document, appears in an issue title, body or comment.
- This file, and the commit message that lands it, are scanned against the
  operator watchlist (the tree's INV-05 scanner) immediately before
  filing; a hit blocks the filing until the row is replaced.
- Counts, display names and error kinds are the only payloads requested
  above; every requested artifact is INV-05-safe by construction, in the
  same counts-only form as the M072 tier histogram.
