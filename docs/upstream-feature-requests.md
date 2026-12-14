# Upstream feature requests

Requests to file against this repository, derived from inspection of the
code at v0.4.0 and from this repository's own measurements. The document
is PREPARED at the v0.4.0 tag (`b385a266` / `57623ce3`); publication is
deferred per INTENT C5 (owner ruling 2026-12-04) -- no PR filed, no push
-- and this file is the filing source.

> **Upstream has since advanced (revision note, 2026-12-05).** This document's
> anchors are snapshots of the v0.4.0 tag. The upstream main has since merged
> its M077 data-quality, M078 spouse-gate, and M080 identity-disambiguation
> lines; each request should be re-anchored against the current main before any
> future filing. The prepared-state deferral (INTENT C5) is unchanged. Amended 2026-12-11: the delivery
status block below is recorded by the consuming pipeline, and one FR-04
follow-up issue was filed per owner ruling (#40); the deferral otherwise
stands.

## Conventions

- **Code anchor.** Every item names the symbol and the file:line at the
  v0.4.0 tag `b385a266` (commit `57623ce3`, GPL-3.0-or-later), never a
  moving branch tip.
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
(`odessa_tool/crawl.py` `TIER_HISTOGRAM_SUFFIX` :5482, written at :6170)
replaced a hand-parsed log stream with a persisted, counts-only artifact,
and the `write_tier_histogram` docstring at :5518-5565 states the
motivation. The requests below ask for the same treatment for the
remaining consumers.

## Status — verified at v0.5.1 (tag `a55bfa02dac44d29a757d8f6bfa0ed4167c96eee`)

Re-anchored and verified by the consuming pipeline (2026-12-10) against the
released tag; the engine test suite was executed at the tag — 5434 passed,
15 skipped, 2 xfailed, exit 0. Delivery status:

- FR-01 chronicle-format parser — **delivered** (`odessa_tool/parsers_chronicle.py`;
  commits `3fe3bbf`, `2c81012`, `2033a32`; tests
  `test_non_bessarabian_chronicle.py`, `test_registers_chronicle.py`).
- FR-02 child-own-name terminal-subject search — **delivered**
  (`CrawlConfig.derive_child_search_subjects=True`, `config.py:136`; crawl
  enqueue `crawl.py:4651-4714`, commit `e304456`; CLI rollback `cli.py:317`).
- FR-03 married-name search semantics — **delivered**
  (`CrawlConfig.alternate_surname_search=True`, `config.py:150`;
  run_crawl-enqueue after hits `crawl.py:6643-6647`; CLI rollback
  `cli.py:331`; PR #18 merge `1b96b7a`).
- FR-05 per-document fetch outcome — **delivered** (`session.fetch_outcomes`,
  `http_client.py:126`; persisted `<base>_fetch_outcomes.json`;
  commands `cacd4ed`, `422b5e2`, `8b7d400`).
- FR-06 structured terminal run summary — **delivered**
  (`RUN_SUMMARY_SUFFIX`/`write_run_summary`,
  `crawl.py:6010,6155,6965-6988`; commands `99e11cb`, `29321a8`).
- FR-04 per-category search outcome events — **delivered**: the per-category
  record `{"category","orders","orders_attempted","hits","kept","outcome"}`
  plus `<base>_search_outcomes.json` landed (commands `f2384f6`, `4f42863`);
  the asked `orders` name list is now recorded (PR #49), carrying the
  orders the caller itself supplied as its only name values -- the FR-04
  spec's own INV-05 wording at :273-274. Follow-up issue #40 is closed by
  this delivery.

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
fact projection (:3302-3308), and the production crawl passes no
`CandidateStore` (`run_crawl`'s `candidate_store` :5577, "None -- every
caller today" :5611-5612), so the relationship claims are counted in the
per-document DEBUG line and dropped. A chronicle document that states
birth data and parentage therefore contributes at most a name-mention
fact: the dates and relationships it plainly states never reach the graph.

**Code anchor (v0.4.0 `b385a266`).** `odessa_tool/non_bessarabian.py`
`DocumentFormat` :239-255, `_project_records` :3289,
`_project_prose_records` :3191-3287,
`register_parser(DocumentFormat.PROSE, ...)` :3670;
`odessa_tool/extraction.py` `_segment_family_group_sheets` :894 and
`_parse_family_group_sheet_block` :1065 (the only format that yields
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

## FR-02 — child-row indexing for surname-less family-sheet children: the terminal-subject proposal (a by-name query mode)

**Gap.** Family-sheet children are parsed from continuation rows that
carry no surname column: `_CHILD_CONTINUATION_RE`
(`odessa_tool/extraction.py` :192) matches the `children:` block's
indented rows, and `_row_from_fields(..., has_surname_column=False)`
(:1136 and :1169, with the row builder at :690) keeps the given name and
the stated dates only. The child's surname is recoverable from the same
sheet -- its `husband:`/`wife:` rows state it -- but the child row itself
carries none. At this tag the two exact-order phrases
(`odessa_tool/site.py` :241-243) still cannot match such a row, and the
tag's own-name reachability comes from the third, proximity query
(`<given> w/175 <surname>`, :246-250; `PROXIMITY_SEARCH_WINDOW` :193;
default-on `proximity_search` at `odessa_tool/config.py` :152,
`--no-proximity-search` opt-out): the operator-run spike at the tag
proved a cold crawl by a child-only record's own name lands that person's
own facts (recorded name-free as operator evidence; the spike is
env-gated in the consumer's live suite). What the tag does not do is
search the child for the child's own document: nothing enqueues a
child's own-name search when the ordinary graph walk does not reach the
child (beyond `max_tree_search_depth`, or a withheld edge), so a
beyond-hop child's own sheet -- which may state their death -- never
lands. The previous attempt to close that exact gap (the member-side
terminal-subject enqueue at the M002 pin) was never landed upstream: its
PR was closed superseded, and its live signoff recorded the failure mode
this proposal's evidence corrects (below).

**Code anchor (v0.4.0 `b385a266`).** `odessa_tool/extraction.py`
`_FAMILY_SHEET_LABEL_RE` :191, `_CHILD_CONTINUATION_RE` :192,
`_row_from_fields` :690, child-row construction :1136 and :1169;
`odessa_tool/site.py` the query construction :241-250 and
`PROXIMITY_SEARCH_WINDOW` :193; `odessa_tool/config.py` `search_subjects`
:119 and `proximity_search` :152; `odessa_tool/crawl.py` the explicit
terminal direct-search enqueue :5742-5770 (the machinery this proposal
reuses).

**Measured evidence.** (a) The operator-run spike at the tag: a cold
crawl by a child-only record's own name lands that person's own facts --
the by-name reachability the terminal-subject search depends on is proven
at this tag, not conjectured. (b) The tag's own window census: over
113,499 bare child rows in the reviewed corpus, the maximum
child-to-family-surname distance is 157 terms, and live queries confirmed
`w/100` misses rows the engine returns at their measured distance -- 175
covers the maximum with margin (`PROXIMITY_SEARCH_WINDOW` :193,
`docs/open_tasks.md` section 93). (c) The M-2 live-signoff lesson
(`docs/open_tasks.md` section 94): at the old pin a live cold
child-own-name search returned `matched` with 0 facts (34 requests) --
the own-name search only means anything where the pin's query semantics
reach bare child rows, which this tag's proximity query does and the old
pin's did not.

**Structural example.**

    children:
        <Given>        <DD Mon YYYY> <place>
        <Given>        <DD Mon YYYY> <place>

(The second column is the stated birth data; the row states no surname.)

**Ask (the terminal-subject proposal).** A by-name query mode for
surname-less family-sheet children: derive each surname-less child from
the parsed sheets and enqueue the child's own-name search as a terminal
subject through the existing `search_subjects`/queue machinery
(`odessa_tool/config.py` :119, `odessa_tool/crawl.py` :5742-5770),
deduped by canonical identity and bounded by the ordinary budget and
politeness gates, so the child's own document lands. The search the
proposal adds is proven working at this tag by the spike; no new query
syntax is requested.

---

## FR-03 — married-name search semantics

**Gap.** The query is the subject's stored `(given, surname)` in two
literal orders only (`odessa_tool/site.py` :241-243, looped at :258).
There is no alternation across surname conventions, and the variant table
that exists canonicalizes spelling variants of one surname only
(`odessa_tool/data/name_variants.json` `surname_groups` :4-31, flattened
in `odessa_tool/normalization.py`). The corpus states the same woman
under two conventions: a register's mother cell states the maiden
surname while a marriage register states the bride under her surname at
marriage. A search built from one of the two cannot reach rows indexed
under the other.

**Code anchor (v0.4.0 `b385a266`).** `odessa_tool/site.py` :241-243 and
the loop at :258 (the literal two-order phrase, no partial or alternate
form); `odessa_tool/data/name_variants.json` `surname_groups` :4-31;
`odessa_tool/normalization.py` `_flatten_groups` :82 (called at :134);
`odessa_tool/extraction.py` wife-row parsing :1162.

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
away. `search_all_categories` (`odessa_tool/site.py` :196-267) holds
`hits: list[SearchHit]` per person per category, truncates it at
`max_hits_per_category` (:267) and returns only the merged list. What a
consumer can observe is the in-flight phase marker
(`Phase("searching", index, len(categories), category_display)` :255) and
the per-search DEBUG line `"    -> %s (%s)"` :122, stitched with the
request-failure warning :132. All-category runs emit no category list at
all: `select_categories` returns at :157 before the `"Searching %d of %d
categories"` line at :177, so the only per-category signal is the phase
churn and the DEBUG stream. Hit counts are not exposed at all.

**Code anchor (v0.4.0 `b385a266`).** `odessa_tool/site.py`
`search_all_categories` :196-267, the per-category loop :253-267,
`select_categories` :140-178, `run_search` :96-136;
`odessa_tool/crawl.py` :5900 and :5912 (the calling sites).

**Measured evidence.** `docs/open_tasks.md` §7: 12,535 search responses in
the cache, of which 7,278 (58.1%) returned zero hits. Per-category yield,
recomputed from the cache keys, ranges from 2,803 hits over 760 searches
(Bessarabian Collection) to 0 hits over 266 searches (History Books); the
same section records that the cache stores no query, so the yield could
only be recovered by recomputing SHA-256 keys. The engine had every one of
those numbers in memory and emitted none of them. (The tag's third,
proximity query makes the unexposed per-category picture richer, not
smaller: the same counts-only ask covers it.)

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
(`odessa_tool/site.py` :271-290) returns `None` after
`logger.warning("    Failed to fetch document %s: %s", url, exc)` :284,
and no structured record names a failed fetch, so a consumer of the run
cannot tell a failed fetch from a document that was never linked.

**Code anchor (v0.4.0 `b385a266`).** `odessa_tool/site.py`
`fetch_document` :271-290, the failure warning :284; the fetch call sites
in `odessa_tool/crawl.py` :5937 and :5945, with the successful text stored
in `document_texts` at :5952.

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
served from cache)."` (`odessa_tool/crawl.py` :5981-5986). The live
counters behind it are already a structured channel during the run
(`PoliteSession.request_count` / `cache_hit_count`,
`odessa_tool/http_client.py` :106-107, attached as `state.session` at
`odessa_tool/crawl.py` :5775), but nothing survives the process: a
consumer that reads a finished run's counts has only the log text, and
the counts are the numbers that bound the request budget.

**Code anchor (v0.4.0 `b385a266`).** `odessa_tool/crawl.py` the finished
line :5981-5986, the `state.session` attachment :5775; the M072 artifact
precedent :5482, :5518-5565, :6170; `odessa_tool/http_client.py`
:106-107.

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
upstream change, or the capability already exists at `b385a266`.

1. **A new enqueue mechanism for child subjects.** `CrawlConfig.search_subjects`
   (`odessa_tool/config.py` :119) already defines the terminal
   direct-search contract, and `odessa_tool/crawl.py` :5742-5770 already
   enqueues and dedupes it. FR-02 asks for derivation, not machinery.
2. **A RENZ / village-family-list parser.** Already present and
   registered at `b385a266` (`DocumentFormat.RENZ`
   `odessa_tool/non_bessarabian.py` :239, `_parse_renz_records` :1867,
   `register_parser` for RENZ at :3644). Measured in
   `docs/open_tasks.md`: 9 of 9 RENZ documents parse, 5,686 rows, 642
   pairs. Filing a parser request would be unfounded.
3. **Structured document-success events.** Already structured: the text
   store receives every fetched document. Only the failure half is a
   string dependency, and that is FR-05.
4. **A given-only or partial-name query mode.** Settled at this tag: the
   third, proximity query (`<given> w/175 <surname>`) reaches child-only
   records by their own name, and the operator-run spike at the tag
   recorded the proof (a cold crawl by a child-only record's own name
   lands that person's own facts). What remains open is not query syntax
   but the child's own-document fetch, filed above as FR-02's
   terminal-subject proposal.
5. **Changing the default category set.** `--categories` already exposes
   the choice (`odessa_tool/site.py` `select_categories` :140-178), and
   `docs/open_tasks.md` §7 measures why the low-yield categories stay:
   21 documents are reachable through no other category. That is a
   documented cost, not a defect to file.

## Filing discipline (INV-05 / N3)

- Every item above is anchored at `b385a266` and carries a measured count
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
