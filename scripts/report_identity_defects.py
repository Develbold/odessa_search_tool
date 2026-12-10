"""Identity defect census over an ODESSA CSV export -- offline, read-only.

This is the measuring instrument for the M042 review-verdict work: every
later fix in the milestone claims a before/after number, and this script
produces that number from an existing export without touching the network,
the cache, or the export itself. It never opens a socket, never reads
``.odessa_cache``, and its only imports from the package are three pure
readers: the parser's placeholder-marker constant, the chronological date
parser (``sanity.parse_date``) and the curated place normalizer
(``normalization.normalize_place``). It reads two CSVs (the ``<base>_people.csv``
and ``<base>_relationships.csv`` written by ``odessa_tool.csv_export``) and,
optionally, a crawl run log (``search_log_*.txt``).

Counters
--------

1. ``sibling_pairs_without_shared_parent`` -- unique undirected sibling
   edges whose two endpoints *both* have at least one recorded parent and
   whose parent sets are disjoint. A sibling edge is minted by a register's
   co-children reading, so disjoint recorded parents means the edge bridges
   two families (a merged pair of same-named people). Printed as
   ``<bad> of <total sibling pairs>``.
2. ``name_birth_collisions`` -- groups of two or more distinct person ids
   sharing (casefolded given name, casefolded surname, birth year), plus the
   number of nodes in those groups and the sub-count
   ``identical_parent_set``: groups where every member has the same
   *non-empty* set of recorded parent ids (unambiguous duplicates). The CSV
   export carries ``birth_year`` only -- there is no full birth date column
   -- so the date component of the key is the stated birth year.
3. ``third_parent_rejections`` -- ``WARNING`` log lines carrying
   ``child already has N recorded parents``, the structural rejection
   printed by ``PersonGraph._topology_rejection``. Reported only when a run
   log is supplied; ``n/a`` otherwise.
4. ``duplicate_relationship_rows`` -- rows per canonical
   ``(person_a_id, person_b_id, type)`` key beyond the first, printed as
   ``<extra> extra rows over <pairs> duplicated pairs`` where ``pairs`` is
   the number of keys with more than one row. ``spouse``/``sibling`` are
   symmetric, so their endpoints are sorted for the key; ``parent-child``
   keeps its direction.
5. ``people_with_more_than_two_parents`` -- children with more than two
   distinct recorded parent ids (the state a rejected third parent was
   protecting, so it must stay zero). ``placeholder_surnames`` -- people
   rows whose surname cell is blank or one of ``extraction._NOT_A_NAME``
   (the same marker set the parser refuses to treat as a name).
   ``given_names_with_digits`` -- given-name cells containing a digit
   (a date or film number swept into a name field).
6. ``impossible_parent_child_gap`` -- parent-child rows where BOTH
   endpoints state a birth year and the parent's year is less than 12
   years before the child's (``sanity.MIN_PARENT_CHILD_GAP_YEARS``). This
   is the after-the-fact defect the S04 guard withholds when a child's
   birth date arrives from a later document: such an edge must not exist
   in a healthy export. Endpoints with no stated birth year never count
   (absence of evidence is not a contradiction).

Contamination counters (M060/S01)
----------------------------------

The four shapes that let one person's facts, spouse and children land on
a same-named stranger. Each is paired with a per-reason refusal line so a
zero is honest -- it says why the census declined to count, not merely
that it found nothing.

7. ``same_name_split_fragments`` -- pairs of people sharing the canonical
   (surname, given) name *and* the same recorded parent set, whose stated
   birth data is equal or compatible, that carry different stable ids and
   no direct edge between them: one person exported twice. Refusals:
   ``missing_birth`` (either side states none), ``parent_mismatch``
   (neither a shared parent set nor a disjoint data-backed one),
   ``direct_edge`` (the pair already has an edge, so it is not a split),
   ``stable_id_equal`` (the same stable id -- one node, not two).
8. ``borrowed_facts`` -- person facts whose own evidence row names a
   different canonical person than the node carrying the fact (the row's
   leading ``Surname, Given`` cell is parsed when the review index is
   supplied; otherwise the relationships CSV's evidence snippets are
   scanned). Printed as a total plus per-field counts. Refusals:
   ``no_evidence`` / ``unparseable_name_cell`` (nothing to compare),
   ``name_agrees`` (the row really is about this person).
9. ``spouse_endpoint_conflict`` -- spouse edges that would move: the
   endpoint's recorded birth data conflicts with the edge's stated
   candidate data and exactly one same-named identity positively agrees.
   Refusals: ``no_candidate_data`` (the edge states no candidate birth
   data to reason from), ``no_conflict`` (the endpoint agrees already),
   ``zero_agreeing_alternatives``, ``ambiguous_alternatives``.
10. ``isolated_parent_cell_children`` -- people whose source row/note
    states a parent cell while no parent-child edge exists for them.
    Refusals: ``missing_parent_identity`` (no same-named identity to
    hold the withheld edge), ``mother_conflict`` (the withheld cell is a
    mother cell the couple-first rule rejected), and
    ``mother_conflict_second_family`` (the mother cell spells the father's
    own surname beside a recorded wife under another one: the row states a
    distinct family of a same-named father -- M060/S04 -- and the note is
    only classified when the export's own rows corroborate both halves),
    plus ``withheld_by_guard`` (the INV-03 note already records the
    withheld parent edge). ``mother_conflict`` and
    ``mother_conflict_second_family`` partition the mother-cell sub-count.

Every pair listed by ``--list-contamination-candidates`` is printed as
ids only -- ``P<n>`` plus a stable-id prefix -- never a name or a piece
of document text. The concurrent-union father ids (counter 12) join the
same ids-only listing.

Death-before-family counter (M060/S06)
--------------------------------------

11. ``death_before_family_reattachment`` -- people who state a death year
    and whose recorded family still lives past it: a marriage year, or a
    child's stated birth year, falling more than one year after the death.
    The shape this exists for is a death-correct infant holding an adult
    marriage and child while a same-named adult fragment holds the rest of
    the children. A person counts only when exactly ONE same-named
    identity is positively identified as the adult the family belongs to
    -- an identity with no conflicting death, recorded as the spouse of
    the same marriage partner or as a recorded parent of one of the
    children (the source-corroborated tier), or else stating the same
    birth data (the data-corroborated tier). Refusals: ``no_adult_identity``
    (no admissible same-named identity, or none positively identified),
    ``multiple_candidates`` (several data-corroborated adults),
    ``ambiguous_spouse`` (several adults recorded as the same partner's
    spouse), ``direct_edge`` (every admissible adult is already joined to
    the person by an edge, so nothing would move), ``missing_event_date``
    (family rows or edges exist but none is dated), and ``no_family_edges``
    (no marriage record and no child edge at all).

    Marriage years are read from the review index's own ``marriages``
    block -- the CSV export carries no marriage-year column -- so a run
    without an index measures child births only and refuses a marriage-only
    family as ``missing_event_date``. The same-name pool is the engine's
    ``person_identity_key`` group widened by one documented transliteration
    fold: the corpus writes the umlaut both ways (an ``e`` after the ``u``,
    or not), so the two spellings name one family. The fold only widens the
    candidate pool; the positive-identification gates above decide every
    count, and the engine's own (unfolded) group is what the fix must widen
    separately.

Concurrent-union father counter (M061/S01)
-----------------------------------------

12. ``concurrent_union_father_candidates`` -- fathers whose two recorded
    unions have overlapping childbearing windows: the shape M061 reads as
    two same-named men, not one man with two wives (the split pass itself
    lands in M061/S02; this counter is the before/after measurement). A
    *union* is the ``(father, mother)`` pair a child's recorded parent rows
    spell; the father side is the parent whose ``sex`` cell is ``M`` or
    unknown, and a pair of unknown-sex parents is labelled lowest-id-first
    -- a grouping label only, never a count on its own. Printed as
    ``<would_split> of <fathers with two or more unions> fathers``.

    Each union's childbearing window is ``min..max`` of its stated child
    birth years (the CSV carries ``birth_year`` only). A pair of unions is
    counted as concurrent when, with BOTH unions holding at least two dated
    children, either

    * more than one calendar year is shared by the two windows, or
    * a birth in one union falls strictly between the earliest and latest
      birth of the other (interleaved births).

    One shared year with no interleaved birth is the documented remarriage
    guard: a second wife whose first child arrives the year the first wife's
    last child was born is ``adjacent_windows``, not evidence of two men.
    Refusals (a father is classified into exactly one bucket, in this
    order, so ``would_split`` plus the refusal counts equal the father
    population): ``unparseable_date`` (a stated birth cell carries no
    year), ``missing_dates`` (no dated child anywhere), ``one_dated_child``
    (some union holds fewer than two dated children), ``same_mother`` (two
    unions' mothers carry one canonical name -- one woman, or her
    same-named fragments, recorded twice), ``direct_edge`` (two union
    mothers are already joined by any recorded edge), ``adjacent_windows``
    (windows touch or are one year apart), and ``separated_windows`` (a
    serial remarriage, windows further apart than one year).

Cross-document family-row counter (M057/S01)
--------------------------------------------

13. ``cross_document_row_candidates`` -- pairs of differently-named persons
    that could be one family-sheet row transcribed into two source
    documents. The denominator is every pair of persons stating the same
    surname, the same non-empty parent set and the same birth YEAR whose
    canonical ``person_identity_key``s differ (an identical key is counter
    7's split-fragment shape, not a rename; a blank or placeholder name is
    not an identity at all). Each pair is classified as would-merge only when
    every condition holds; otherwise the FIRST failing reason is recorded,
    in this order:

    * ``same_document`` -- a shared parent's parent-child rows cite one
      document url for both ids: a duplicate row (or twins) in one
      transcription, not a rename across two sources;
    * ``parent_set`` -- defensive only: the parent sets are not equal and
      non-empty (the grouping key already holds them and rows with no
      recorded parent never enter the pool, so only a malformed row or a
      direct caller reaches this);
    * ``year_only`` -- a stated birth date does not parse to year, month
      and day through ``sanity.parse_date`` (a bare year, a month-only
      date, an unparseable cell or no date at all cannot positively agree);
    * ``date_mismatch`` -- two full dates name different calendar days;
    * ``place_mismatch`` -- both sides state a birth place and
      ``normalize_place`` does not make them one village;
    * ``co_children`` -- fewer than two distinct children of the shared
      parent set besides the pair itself (a row transcribed twice carries
      the same siblings);
    * ``direct_edge`` -- some relationship row already joins the two ids.

    Printed as ``cross_document_row_candidates <would-merge> of <pairs>
    pairs`` followed by the fixed ``refused:`` line (the six reachable
    reasons, always all printed, so a zero is explained rather than
    omitted). The denominator groups by stated birth *year* rather than by
    the raw date text: year is the finest granularity a duplicate
    transcription can be compared on across two transcriptions, and it is
    what leaves a month/day disagreement visible as ``date_mismatch``
    instead of dropping the pair out of the measured population.

    ``--list-cross-document-candidates`` is the census's ONLY name-bearing
    surface: one stdout line per candidate pair with both ids, both given
    names, the stated surname, the stated birth date text (both sides when
    they differ), the shared co-child count and the pair's verdict. Nothing
    is written to disk, and its output must never be redirected into a
    tracked file (INV-05).

Child-list row fact counter (M063/S01)
--------------------------------------

14. ``childlist_row_fact_on_spouse_identity`` -- birth facts whose own
    evidence row is a bare child-list row fused onto a node that holds a
    recorded spouse edge, where a dated event the node's own family records
    contradicts the row-claimed birth. The bare-child-list predicate is: the
    evidence text starts with the comma that followed an EMPTY surname cell
    (a ``Surname, Given`` cell would mean the row names someone) AND the row
    lists two or more name-like tokens, so it is a sibling list that names
    none of its members as the subject. The shape this exists for is a
    dataless wife-1 compilation node that gains its only birth fact from a
    different family's child list, so it ends up born after its own recorded
    marriage or younger than the plausible minimum at a recorded child's
    birth.

    The population is every ``(person_id, "birth_year")`` entry in the review
    index -- the index is the only source carrying per-field evidence text,
    so without one the counter reports zero and no refusal (the CSV export
    states the fact value but not which row produced it). Each entry lands
    in exactly one bucket, in this fixed order:

    * ``names_a_person`` -- the row carries a parseable non-empty
      ``Surname, Given`` cell, so it names someone and is not a bare child
      list (the borrowed-facts counter's surface, not this one);
    * ``not_a_child_list`` -- the surname cell is empty but the row does not
      list two or more name-like tokens (a single child, a date fragment or
      a block snippet -- none is sibling context);
    * ``no_spouse_edge`` -- a bare child-list row, but the node holds no
      recorded spouse edge, so the "spouse identity" half of the shape is
      absent;
    * ``no_dated_event`` -- a spouse edge exists but no event is dated: no
      child of the node states a birth year and no recorded marriage states
      a year (absence of a date cannot contradict anything);
    * ``date_agrees`` -- a dated event exists and the row-claimed birth does
      not contradict it.

    The contradiction arithmetic mirrors counter 6
    (``_impossible_parent_child_gaps`` / ``MIN_PARENT_CHILD_GAP_YEARS``): the
    claimed birth contradicts a dated child's birth when the gap is less
    than 12 years, and contradicts a recorded marriage when the marriage
    year precedes the birth. Everything is name-free and deterministic: the
    helper never renders the evidence text, the names in the child list or a
    person id, and candidate entries are kept sorted. The first measured
    baseline is recorded name-free in ``docs/open_tasks.md`` (M063/S01).

Surname-context harvest counter (M063/S01)
------------------------------------------

15. ``surname_context_harvest`` -- surnames a person carries in the
    ``other_surnames`` column that come from neither the person's own name
    cell nor a recorded marriage. The person ``surnames`` accumulator
    harvests family names from page neighbours (a remark's ``geb. X``, an
    unrelated family's mother cell, a shared result page), so a surname can
    land on a node whose own row never states it. The population is every
    surname in each person's ``other_surnames`` cell (the CSV writer joins
    those with ``"; "``); the primary ``surname`` column is always an
    own-cell legitimate name and never enters the population. Each entry
    lands in exactly one bucket, in this fixed order:

    * ``own_cell`` -- the surname, casefolded, matches the person's own
      primary surname. The comparison goes through the existing
      ``_fold_umlaut_surname`` (``ue`` -> ``u``), so a spelling variant of
      the subject's own name is not a harvest;
    * ``spouse_surname`` -- the surname, casefolded, matches a recorded
      spouse's ``surname`` (spouse edges from ``_spouse_partners`` read
      against the people CSV): a recorded-marriage partner's maiden name is
      a legitimate source, matching CONTEXT Guard 2.

    Anything else is ``surname_context_harvest`` and records a
    ``(person_id, surname)`` candidate. Remark-level ``geb. X`` names are NOT
    legitimate: a remark is not a name cell, and only the own cell and a
    recorded-marriage partner's surname are admissible sources. The
    classification is name-free and deterministic -- it never renders the
    surname, the subject name or an id, and candidate entries are sorted.
    The first measured baseline is recorded name-free in
    ``docs/open_tasks.md`` (M063/S01).

Hollow same-name duplicate counter (M064/S01)
---------------------------------------------

16. ``hollow_duplicate_pairs`` -- same-named duplicate pairs where exactly one
    side is *hollow*: a node whose ``sources`` cell is empty (``person.sources``
    holds no document url) while it still states a birth year. ``Hollow`` here
    means SOURCE-LESS -- deliberately not the graph's
    ``_has_no_vital_facts``: a hollow twin may state a birth year, a death
    year or a place and still carry no evidence for any of them. The shape
    this exists for is a source-less twin restating a sourced node's birth
    year (28 clean on the M063 duplicate scan of the current export), a
    source-less twin carrying a borrowed death (4 contaminated),
    fully-sourced same-birth pairs (3 ambiguous), and zero-source-only
    clusters (110, measured and never merged).

    The population is every pair of distinct ids sharing BOTH the engine's
    ``person_identity_key`` (widened by the census's documented ``ue`` ->
    ``u`` fold, so both umlaut spellings name one family) AND an EXACT stated
    birth year. The year comparison is exact -- never
    ``_birth_data_compatible``'s typo tolerance, which is exactly what lets
    one family's fact land on a same-named stranger. A row with no parseable
    birth year never enters the population. Each pair lands in exactly one
    bucket, in this fixed precedence order:

    * ``stable_id_equal`` -- both ids carry the same non-empty stable id:
      one node exported twice, not two;
    * ``direct_edge`` -- the pair is already joined by a recorded edge, so
      nothing would move;
    * ``both_source_less`` -- both sides are hollow: the zero-source-only
      cluster shape, measured and never merged (110 on the M063 scan);
    * ``ambiguous`` -- both sides are sourced: two fully-evidenced
      same-named people stating one birth year, which no source-less-twin
      rejoin may touch;
    * ``contaminated`` -- exactly one side hollow and that side states a
      death datum (``death_year``, ``death_place`` or ``death_context``) its
      sourced keeper does not positively agree with: a borrowed/foreign
      death, the shape that must never be moved onto the keeper;
    * ``clean`` -- otherwise: exactly one side hollow and every death datum it
      states agrees with the sourced keeper's, so its vital data is a subset
      of the keeper's and the twin is a rejoin candidate.

    Printed as ``hollow_duplicate_pairs: <clean> clean, <contaminated>
    contaminated, <ambiguous> ambiguous`` followed by the fixed
    ``hollow_duplicate_pairs_refusals:`` line. Places compare through the
    curated ``normalize_place`` table and death context through its casefolded
    cell, so a house style is not mistaken for a borrowed fact. The counter is
    name-free, id-free and deterministic; candidate id pairs are kept in an
    internal field for the tests only, mirroring counters 14/15.

    The ``sources``-cell-empty reading is the primary definition of hollow.
    On an export written once M065 lands the per-field ``*_sources`` cells
    (JSON carrying ``url`` and ``winner``) are the more precise source-less-
    fact signal; if a measured count drifts from the documented 28/4/3/110,
    re-examine that switch before trusting the drift. The first measured run
    on the operator export (M064/S01) resolved a corpus written BEFORE those
    per-field cells existed, so ``sources``-cell emptiness was the only
    operable signal there and the primary definition stands by default; the
    measured numbers and the divergence from the M063 scan are recorded
    name-free in ``docs/open_tasks.md``.

Father/son spouse collision counter (M069/S01)
----------------------------------------------

17. ``father_son_spouse_collisions`` -- twice-married people whose two
grooms stand in different generations of one family and whose marriage
years name one event. The shape this exists for is a marriage register
naming a groom by a given name only: name-only identity matching
(INV-02) routes the groom to a same-named *ancestor* (the father) instead
of the son, so one bride is recorded as the spouse of both and the whole
family splits into duplicate nodes downstream. The single disambiguating
signal is structural -- the two grooms are ancestor/descendant, they share
the family surname, and the two marriage years are within one year -- so
the counter needs no name similarity, no age heuristic and no network.

The population is every person with two or more recorded marriages (two
or more distinct partners, read from the review index's ``marriages``
block through ``_spouse_records``; the CSV export carries no marriage
columns, so a run without an index measures zero with no refusal). The
word ``brides`` in the report line is the plan's label for the shared
party of the collision; the population is deliberately NOT sex-gated,
because the export's ``sex`` cell is not reliable enough to exclude a
twice-married party from the measurement, and the shared party is the one
that holds both spouse edges. Each person lands in exactly one bucket, in
this fixed precedence order:

* ``would_withhold`` -- some pair of their partners (a) carries one usable
  shared surname, (b) is ancestor/descendant of the other in the
  parent-child map, and (c) has two stated marriage years at most one
  year apart. The edge the guard withholds (M069/S02) is this collision.
* ``missing_year`` -- a same-surname ancestor/descendant pair exists but a
  marriage year is absent: the shape is there and the date that would
  decide it is not (a recorded-but-undated marriage is not a clean one).
* ``serial_remarriage`` -- same-surname ancestor/descendant grooms whose
  marriage years are further apart than the window: a legitimate second
  marriage into the same family (a widow marrying the son years later),
  never the one-event transcription error.
* ``not_ancestor_related`` -- same-surname partners with no recorded
  ancestor/descendant relation, so no generation collision is observable.
* ``different_surname`` -- no pair of their partners shares one usable
  surname (a differing surname, a blank/placeholder cell, or a partner id
  with no person row): nothing to compare, so nothing is counted.

Same surname compares casefolded through ``_fold_umlaut_surname`` (the
census's documented ``ue`` -> ``u`` widening); the fold only decides which
pairs are comparable, never a count -- the ancestor/descendant gate and the
year window decide every would-withhold. The ancestor walk is a memoised
BFS over the parent-child map with a ``seen`` set, so a cycle in a malformed
corpus cannot hang the census. Printed as
``father_son_spouse_collisions <would-withhold> of <population> brides``
followed by a ``father_son_spouse_refusals:`` line that always prints all
four buckets in precedence order, so the numbers reconcile to the population
and a zero census is explained. The counter is name-free, id-free and
deterministic; the would-withhold subject ids are kept in an internal field
for the tests only. Its first measured baseline is recorded name-free in the
M069/S01 record.

Death-fact attribution counter (M069/S01)
-----------------------------------------

18. ``death_fact_birth_mismatch`` -- death facts whose own evidence row
    states a *birth* date that contradicts the carrying node's stated birth
    year: the death of one same-named person landed on another after a
    name-only split (the P2277/P2332 shape). The population is every person
    with at least one ``death_year`` or ``death_place`` entry in the review
    index's ``fact_evidence`` map -- the same per-field evidence source
    counter 14 reads. Without an index the counter reports zero and no
    refusal, because the CSV export states the death value but not which row
    produced it. The two death fields normally cite one evidence row, so a
    person counts once however many death fields cite that row.

    The row's birth year is the first 3-4 digit year in the evidence text
    that is not the date attached to a death marker (``d.``, ``died``,
    ``death``, ``gest.``, ``gestorben`` or ``†``). That is enough to read a
    family-sheet row like ``Eduard 21 Feb 1910 Paris d. 18 Oct 1918 in Paris``
    correctly: the death year is masked and the stated birth year is 1910. A
    row that states only the death date has no birth date to compare, and a
    row whose only year is the death year is not read as a birth.

    Each person lands in exactly one bucket, in this fixed precedence order:

    * ``would_mismatch`` (the counted shape) -- some evidence row states a
      birth year different from the carrying node's stated birth year;
    * ``missing_node_birth`` -- an evidence row states a birth year but the
      carrying node states none, so there is nothing to contradict;
    * ``no_birth_date`` -- no evidence row states a birth year (a death-only
      row, or a row whose only year is the death date);
    * ``no_evidence`` -- every death-fact entry names an empty evidence text.

    ``birth_agrees`` is the remaining refusal: an evidence row states a birth
    year and it equals the carrying node's. Printed as
    ``death_fact_birth_mismatch: <count>`` followed by the fixed
    ``death_fact_birth_mismatch_refusals:`` line, so the count plus the
    refusals equals the measured population and a zero is explained. The
    counter is name-free, id-free and deterministic; the mismatching
    ``(person, field)`` entries stay internal for the tests. It is
    measurement-only: the withhold fix for this shape is outside M069's scope
    and remains a sibling finding.

Register parent-pair scatter counter (M091/S01)
-----------------------------------------------

19. ``parent_pair_scatter_pairs`` -- one register row states one child and
    one couple, and the export distributed that couple across two nodes of
    the same child identity: one node carries only the register father edge,
    the other only the register mother edge, both from the same document.
    The shape is a register whose child appears in two rows with a day-level
    birth-date difference beside a family sheet naming a third parent; the
    father-side and mother-side facts each resolve the child independently
    (the diverging site S01 pins in ``crawl.py``), so the record's own couple
    lands on two same-identity nodes (``open_tasks.md`` section 104 records
    the same shape as two nodes with one ``_STID``, one father edge and one
    mother edge).

    The population is every unordered pair of distinct exported ids that (a)
    shares one non-empty content stable id (``stable_id``, the D150
    cross-crawl identity) or, when the ``stable_id`` cell is empty, one
    canonical name key; and (b) states at least one parent cell on at least
    one side. The parent-cell gate keeps the population on the scatter's
    surface -- a same-identity pair with no parent cells has no couple to
    distribute and is counter 16's shape, not this one. The parent cells
    (``father``/``mother``) are confidence-gated names, so they are read as
    presence flags only, never compared or printed. The paired
    ``document_url`` comes from the relationships CSV's parent-child rows, as
    an intersection of the two sides' non-empty urls, because the father-side
    node can carry more than one male parent edge (the register father plus
    the sheet's father) and the record's couple is still the matching pair.

    Each candidate pair lands in exactly one bucket, in this fixed precedence
    order:

    * ``stable_id_empty`` -- the pair shares a name key but no content stable
      id was exported, so the shared-identity population cannot be
      established (an export older than D150);
    * ``direct_edge`` -- the two ids are already joined by an edge, so the
      split is not an export shape to repair (the counter-7/16 refusal);
    * ``both_parents_one_node`` -- both nodes state a father AND a mother
      cell: the couple sits on each node, not distributed across them;
    * ``non_complementary`` -- the pair is not exactly one father-only node
      plus one mother-only node, or a stated single parent cell has no
      parent-child edge at all;
    * ``different_document`` -- both edges exist but state no url, or their
      urls do not intersect: the complementary edges are not one record.

    The remainder is the counted shape. Printed as
    ``parent_pair_scatter_pairs <count> of <population> pairs`` followed by
    the fixed ``parent_pair_scatter_refusals:`` line and a
    ``parent_pair_scatter_digests:`` line carrying a short sha1 digest of each
    counted pair's shared content stable id -- the durable, name-free token a
    replay record quotes. Never a stable id, id, name, place, url or document
    text (INV-05). The counter is deterministic: groups, members and digests
    are all sorted.

20. ``parent_pair_scatter_register_pairs`` -- the register-backed SPLIT of
    counter 19, added in M091/S02 after a measured replay showed counter 19's
    population is not register-sourced at all. Counter 19 classifies a pair
    from the export CSV alone, so it cannot tell which parser produced the
    edges: every parent-child fact routed through ``crawl.process_search_hit``
    stamps ``pattern_name="family_sheet_parent_child_fact"`` whether the fact
    came from a register parent cell or from a family sheet. The split
    therefore reads the pair's shared document out of the review documents
    store that sits beside the export and asks the register parser itself:

    * ``register-table`` -- ``registers.is_columnar_register`` classifies the
      document as a columnar vital-register table AND one of its three row
      parsers (REG-FM, MARR, REG-P) yields at least one row, so register
      parent-cell facts can exist in that document (the only class counted as
      register-backed).  The class test is the crawl's own detector (D053),
      not a Father/Mother header scan: REG-P's packed Parents column has no
      such header and would otherwise be miscounted as a non-register
      document;
    * ``register-table-no-rows`` -- the class test says register table but no
      row parses (the parser refused it);
    * ``no-register-table`` -- the class test does not see a columnar
      register table in the document;
    * ``document-absent`` -- the store holds no entry for the cited url;
    * ``no-document-store`` -- the export directory carries no
      ``<base>_review_documents`` store, so nothing can be classified.

    The test is an upper bound by construction: a document with no parsed
    register row cannot have produced a register parent-cell fact, so a zero
    here is proof that the counted pairs are not register scatter. A pair
    cites several urls occasionally; the counter classifies the lexicographic
    first of the shared urls so it stays deterministic. Printed as
    ``parent_pair_scatter_register_pairs <register-backed> of <counted>
    counted pairs`` followed by the fixed
    ``parent_pair_scatter_document_classes:`` line, so the classes plus the
    register count always explain a zero. Name-free: the classification reads
    document text and emits only class names and counts.

INV-05
------

Output is counts and short aggregate lines only -- never a person name and
never an input path (an export filename itself carries the subject's name).
The script is deterministic: no timestamps, no set-iteration order, no
randomness, and two runs over the same inputs print byte-identical text.

Measured baseline -- Nov 2026 full operator export (2026-11), corpus
described without names per INV-05: one complete crawl of the Odessa site
whose CSV export held a few thousand people and roughly ten thousand
relationship rows.

| counter                                   | measured baseline          |
| ----------------------------------------- | -------------------------- |
| sibling_pairs_without_shared_parent        | 167 of 3,992 sibling pairs |
| name_birth_collisions                      | 91 collisions / 192 nodes  |
| name_birth_collisions.identical_parent_set | 3                          |
| third_parent_rejections                    | 662                        |
| duplicate_relationship_rows                | 893 extra over 702 pairs   |
| impossible_parent_child_gap                | added after the 2026-11 run; first measured run is the baseline |
| parent_pair_scatter_pairs                  | added after the 2026-11 run; first measured run is the baseline |

The last four counters (``people_with_more_than_two_parents``,
``placeholder_surnames``, ``given_names_with_digits`` and
``impossible_parent_child_gap``) were added to the census after that
measurement and have no recorded baseline value; treat the first measured
run as their baseline.  The four contamination counters (7-10) arrived with
M060/S01: they too have no value in this table, and the export they first
ran against predates the review-index evidence read, so ``borrowed_facts``
falls back to the relationships CSV's own snippets there.  The
death-before-family counter (11) arrived with M060/S06 and likewise has no
value in this table; its first measured baseline is recorded name-free in
``docs/open_tasks.md``.  The concurrent-union father counter (12) arrived
with M061/S01 and has no value in this table either; it measures the split
predicate the graph pass implements in M061/S02, and its first measured
baseline is likewise recorded name-free in ``docs/open_tasks.md``.  The
cross-document family-row counter (13) arrived with M057/S01 and has no
value in this table either; it measures the merge predicate the graph pass
implements in M057/S02-S05, and its first measured baseline is likewise
recorded name-free in ``docs/open_tasks.md``.  The child-list row fact
counter (14) arrived with M063/S01 and has no value in this table either;
its first measured baseline is likewise recorded name-free in
``docs/open_tasks.md``.  The surname-context harvest counter (15) also
arrived with M063/S01 and has no value in this table; its first measured
baseline is recorded name-free in ``docs/open_tasks.md``.  The hollow
same-name duplicate counter (16) arrived with M064/S01 and has no value in
this table either; it measures the shape the duplicate-merge rework and the
source-less mint guard claim before/after numbers against, and its first
measured baseline is likewise recorded name-free in ``docs/open_tasks.md``.
The father/son spouse collision counter (17) arrived with M069/S01 and has no
value in this table either; it measures the collision the spouse-generation
withhold guard (M069/S02) retires, and its first measured baseline is
recorded name-free in the M069/S01 record. The M069 plan calls it counter 15
because the plan was written before counters 15 and 16 of this docstring
existed; the printed label and the fields follow the plan verbatim. The
register parent-pair scatter counter (19) arrived with M091/S01 and has no
value in this table either; it measures the shape S02/S03 retire (a record's
couple split across two same-identity child nodes), and its first measured
baseline is recorded name-free in ``docs/open_tasks.md``.

Usage
-----

    python scripts/report_identity_defects.py \\
        --people odessa_results/<subject>_people.csv \\
        --relationships odessa_results/<subject>_relationships.csv
    python scripts/report_identity_defects.py --export-dir odessa_results
    python scripts/report_identity_defects.py --export-dir odessa_results \\
        --log odessa_results/search_log_20261101_120000.txt --with-baseline
    python scripts/report_identity_defects.py --export-dir odessa_results \\
        --list-contamination-candidates
    python scripts/report_identity_defects.py --export-dir odessa_results \\
        --list-cross-document-candidates

Exit codes: 0 on a completed census, 2 on unusable/missing input (argparse
errors), in every mode. The opt-in ``--list-contamination-candidates``
listing is part of a completed census run (exit 0): it prints ids only to
stdout and, like the counters, writes nothing to disk. The opt-in
``--list-cross-document-candidates`` listing is the one exception to the
name-free rule: it is stdout-only, writes nothing to disk, and must never
be redirected into a tracked file (INV-05) -- the pairs are operator state
that belongs in an export, never in the repository. The script never
modifies its inputs.

``--export-dir`` (also accepted as ``--directory``) discovers the single
``<base>_people.csv`` /
``<base>_relationships.csv`` pair in the directory (plus the ``_review.json``
beside it and the newest ``search_log_*.txt``). A directory that holds
neither -- the worktree case below, where a checkout's ``odessa_results/``
carries only the ``*_kinship.csv`` / ``*_kinship.dot`` side files the tests
and docs tooling write -- is resolved from the one full export in a sibling
checkout when that is unambiguous; a one-line note on stderr says so and
``ODESSA_CENSUS_EXPORT_NOTE=suppress`` silences it. Zero or several
*distinct* alternatives stay a loud usage error (exit 2): the census never
silently measures nothing, because an empty corpus would print as a clean
one. Byte-identical copies of the same pair (the project root plus a
worktree copied for a repair milestone) are one corpus, not alternatives.

No export ships with the repository: ``odessa_results/`` is gitignored
operator state (INV-05), so the census always runs against an export
produced locally -- or against a synthetic export staged at the same
``<base>_people.csv`` / ``<base>_relationships.csv`` shape when the
operator corpus is absent (as in a fresh worktree).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
from typing import Callable

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# Ensure the worktree source is found before the editable install, which
# points to the main checkout and may be an older version (same pattern as
# scripts/compare_search_order.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.extraction import _NOT_A_NAME  # noqa: E402  (path setup above)
from odessa_tool.normalization import (  # noqa: E402  (path setup above)
    load_variant_table,
    normalize_place,
    person_identity_key,
)
from odessa_tool.sanity import parse_date  # noqa: E402  (path setup above)

# Symmetric edge types: (a, b) and (b, a) are the same relationship.
_SYMMETRIC_TYPES = frozenset({"spouse", "sibling"})

# The structural rejection emitted by PersonGraph._topology_rejection; the
# level prefix matters because the plan counts WARNING lines specifically.
_THIRD_PARENT_RE = re.compile(r"\bWARNING\b.*\bchild already has \d+ recorded parents")

# The plausible minimum parent/child birth-year gap (mirrors
# sanity.MIN_PARENT_CHILD_GAP_YEARS) -- kept as a local constant so the
# census stays a counts-only reader with no engine import beyond the
# placeholder marker.
_MIN_PARENT_CHILD_GAP_YEARS = 12
_YEAR_RE = re.compile(r"(\d{3,4})")

# A person fact's evidence row, when the parser isolated one, begins with
# the record's name cell: two comma-separated cells, surname then given
# (the register and family-sheet layout both read ``Surname, Given ...``).
# The cell is capped at two words so a name glued to a place by a broken
# column gutter (``Mueller, Christiana Neu Arcis``) is refused rather than
# half-parsed -- a borrowed-fact count must not be built on a guess.
_EVIDENCE_NAME_CELL_RE = re.compile(
    r"^\s*([^,;\d]{1,40}),\s*([^,;\d]{1,40}?)(?=\s{2,}|\s+\d|$)"
)
_NAME_CELL_WORD_LIMIT = 3

# Fields whose borrowed-fact counts are reported separately. ``sex`` is
# deliberately absent: the register parent-cell fact is a by-design
# borrow (the row's name cell is the CHILD's) and is not a contamination.
_BORROWED_FACT_FIELDS = (
    "birth_year", "birth_place", "death_year", "death_place", "death_context",
)

# Refusal vocabulary (stable strings -- the tests pin them verbatim).
REFUSE_MISSING_BIRTH = "missing_birth"
REFUSE_PARENT_MISMATCH = "parent_mismatch"
REFUSE_DIRECT_EDGE = "direct_edge"
REFUSE_STABLE_ID_EQUAL = "stable_id_equal"

REFUSE_NO_EVIDENCE = "no_evidence"
REFUSE_UNPARSEABLE_NAME_CELL = "unparseable_name_cell"
REFUSE_NAME_AGREES = "name_agrees"

REFUSE_NO_CANDIDATE_DATA = "no_candidate_data"
REFUSE_NO_CONFLICT = "no_conflict"
REFUSE_ZERO_AGREEING = "zero_agreeing_alternatives"
REFUSE_AMBIGUOUS = "ambiguous_alternatives"

REFUSE_NO_ADULT_IDENTITY = "no_adult_identity"
REFUSE_MULTIPLE_CANDIDATES = "multiple_candidates"
REFUSE_AMBIGUOUS_SPOUSE = "ambiguous_spouse"
REFUSE_MISSING_EVENT_DATE = "missing_event_date"
REFUSE_NO_FAMILY_EDGES = "no_family_edges"

# M061/S01 concurrent-union father refusals. One reason per father, in the
# documented precedence order below, so would-split + refusals always equals
# the measured father population.
REFUSE_CU_UNPARSEABLE_DATE = "unparseable_date"
REFUSE_CU_MISSING_DATES = "missing_dates"
REFUSE_CU_ONE_DATED_CHILD = "one_dated_child"
REFUSE_CU_SAME_MOTHER = "same_mother"
REFUSE_CU_DIRECT_EDGE = "direct_edge"
REFUSE_CU_ADJACENT_WINDOWS = "adjacent_windows"
REFUSE_CU_SEPARATED_WINDOWS = "separated_windows"

# M057/S01 cross-document family-row refusals. Stable strings -- the tests pin
# them verbatim, and the six reachable ones print in this fixed order so a
# zero is explained rather than omitted.
REFUSE_CD_SAME_DOCUMENT = "same_document"
REFUSE_CD_PARENT_SET = "parent_set"
REFUSE_CD_YEAR_ONLY = "year_only"
REFUSE_CD_DATE_MISMATCH = "date_mismatch"
REFUSE_CD_PLACE_MISMATCH = "place_mismatch"
REFUSE_CD_CO_CHILDREN = "co_children"
REFUSE_CD_DIRECT_EDGE = "direct_edge"
CROSS_DOCUMENT_VERDICT_MERGE = "would_merge"

# The reasons the report line prints. ``parent_set`` is absent by design: it
# is a defensive guard the grouping key makes unreachable, and printing a
# permanently-zero bucket would suggest the census had looked for a shape it
# cannot observe.
_CROSS_DOCUMENT_PRINTED_REFUSALS = (
    REFUSE_CD_SAME_DOCUMENT,
    REFUSE_CD_YEAR_ONLY,
    REFUSE_CD_DATE_MISMATCH,
    REFUSE_CD_PLACE_MISMATCH,
    REFUSE_CD_CO_CHILDREN,
    REFUSE_CD_DIRECT_EDGE,
)

# M063/S01 child-list row fact counter. Stable strings -- the tests pin them
# verbatim, and each entry lands in exactly one bucket in this documented
# precedence order.
REFUSE_CL_NAMES_A_PERSON = "names_a_person"
REFUSE_CL_NOT_A_CHILD_LIST = "not_a_child_list"
REFUSE_CL_NO_SPOUSE_EDGE = "no_spouse_edge"
REFUSE_CL_NO_DATED_EVENT = "no_dated_event"
REFUSE_CL_DATE_AGREES = "date_agrees"

# M063/S01 surname-context harvest counter. Stable strings -- the tests pin
# them verbatim, and each entry lands in exactly one bucket in this order.
REFUSE_SH_OWN_CELL = "own_cell"
REFUSE_SH_SPOUSE_SURNAME = "spouse_surname"

# M064/S01 hollow same-name duplicate counter. Stable strings -- the tests pin
# them verbatim. ``REFUSE_STABLE_ID_EQUAL`` and ``REFUSE_DIRECT_EDGE`` are
# reused verbatim from the split-fragment counter (7): the same two refusals
# apply to a pair that is one node or already joined by an edge.
REFUSE_HD_BOTH_SOURCE_LESS = "both_source_less"

# M069/S01 father/son spouse collision counter (module docstring counter 17;
# the M069 plan numbers it 15 -- the census's own numbering had already
# reached 16 when this counter landed). Stable strings -- the tests pin them
# verbatim, and each twice-married person lands in exactly one bucket, in the
# documented precedence order below, so would-withhold plus the refusals
# always equals the measured population.
FATHER_SON_VERDICT_WITHHOLD = "would_withhold"
REFUSE_FS_MISSING_YEAR = "missing_year"
REFUSE_FS_SERIAL_REMARRIAGE = "serial_remarriage"
REFUSE_FS_NOT_ANCESTOR_RELATED = "not_ancestor_related"
REFUSE_FS_DIFFERENT_SURNAME = "different_surname"

# The refusal buckets the report prints, in precedence order. Unlike the
# present-only lines elsewhere, every bucket is printed even when zero: a
# zero census must be explained by its vocabulary, and the printed numbers
# must reconcile to the measured population in one glance.
_FATHER_SON_PRINTED_REFUSALS = (
    REFUSE_FS_MISSING_YEAR,
    REFUSE_FS_SERIAL_REMARRIAGE,
    REFUSE_FS_NOT_ANCESTOR_RELATED,
    REFUSE_FS_DIFFERENT_SURNAME,
)

# M069/S01 death-fact attribution counter (docstring counter 18). Stable
# strings -- the tests pin them verbatim, and each person with a death fact
# lands in exactly one bucket, in the documented precedence order, so the
# mismatch count plus the refusals always equals the measured population.
REFUSE_DF_NO_EVIDENCE = "no_evidence"
REFUSE_DF_NO_BIRTH_DATE = "no_birth_date"
REFUSE_DF_NO_NODE_BIRTH = "missing_node_birth"
REFUSE_DF_BIRTH_AGREES = "birth_agrees"

# The two per-field death facts the review index carries. Both usually cite
# the same evidence row, which is why the helper groups them by person.
_DEATH_FACT_FIELDS = ("death_year", "death_place")

# A death label followed (within a short window) by its date. The counter
# masks that date so the remaining first year in the row is the stated birth.
_DEATH_MARKER_RE = re.compile(
    r"(?<![A-Za-z])(?:d\.|died|death|gest\.|gestorben|†)", re.IGNORECASE
)
_DEATH_DATE_WINDOW = 48

# Two marriage years name one recorded event when they are this many years
# apart at most. One year is the research's narrow separator: a widow who
# remarries the father or son years later is a legitimate serial remarriage,
# and only a same-event discrepancy collapses to within one year.
_MAX_FATHER_SON_YEAR_DELTA = 1

# A family-sheet row transcribed twice carries the same siblings; fewer than
# two co-children besides the pair is not that shape.
MIN_CROSS_DOCUMENT_CO_CHILDREN = 2

# M091/S01 register parent-pair scatter counter (module docstring counter 19).
# Stable strings -- the tests pin them verbatim, and each candidate pair lands
# in exactly one bucket, so the counted pairs plus the refusals always equal
# the measured population. ``REFUSE_DIRECT_EDGE`` above is reused verbatim:
# the same "already joined" refusal applies to a scatter pair.
REFUSE_PPS_STABLE_ID_EMPTY = "stable_id_empty"
REFUSE_PPS_BOTH_PARENTS_ONE_NODE = "both_parents_one_node"
REFUSE_PPS_NON_COMPLEMENTARY = "non_complementary"
REFUSE_PPS_DIFFERENT_DOCUMENT = "different_document"

# The document classes counter 20 splits counter 19's counted pairs by
# (M091/S02). Only ``register_table`` is register-backed: the register parser
# reads a Father+Mother header AND at least one row from the pair's shared
# document, which is the precondition for a register parent-cell fact to
# exist. The others explain a zero without reading any document text out.
DOCUMENT_CLASS_REGISTER_TABLE = "register_table"
DOCUMENT_CLASS_REGISTER_TABLE_NO_ROWS = "register_table_no_rows"
DOCUMENT_CLASS_NO_REGISTER_TABLE = "no_register_table"
DOCUMENT_CLASS_DOCUMENT_ABSENT = "document_absent"
DOCUMENT_CLASS_NO_DOCUMENT_STORE = "no_document_store"

# Printed in this order so a zero register count is always accompanied by the
# full histogram that explains it (deterministic, like every other bucket).
PARENT_PAIR_DOCUMENT_CLASSES = (
    DOCUMENT_CLASS_REGISTER_TABLE,
    DOCUMENT_CLASS_REGISTER_TABLE_NO_ROWS,
    DOCUMENT_CLASS_NO_REGISTER_TABLE,
    DOCUMENT_CLASS_DOCUMENT_ABSENT,
    DOCUMENT_CLASS_NO_DOCUMENT_STORE,
)

# The refusal buckets the report prints, in precedence order. As with the
# father/son counter every bucket prints even when zero, so the counted pairs
# plus the refusals reconcile to the measured population in one glance.
_PPS_PRINTED_REFUSALS = (
    REFUSE_PPS_STABLE_ID_EMPTY,
    REFUSE_DIRECT_EDGE,
    REFUSE_PPS_BOTH_PARENTS_ONE_NODE,
    REFUSE_PPS_NON_COMPLEMENTARY,
    REFUSE_PPS_DIFFERENT_DOCUMENT,
)

# The report prints a digest of the content stable id for each counted pair --
# the cross-crawl token a later replay can match up -- never the stable id
# itself and never a person id, name, place, URL or document text (INV-05).
_SCATTER_DIGEST_CHARS = 12

# M061: a union window is only meaningful from two stated births -- one birth
# is a point, not a childbearing window, and comparing points would count a
# plain remarriage as overlap.
_MIN_DATED_CHILDREN_PER_UNION = 2

REFUSE_MISSING_PARENT_IDENTITY = "missing_parent_identity"
REFUSE_MOTHER_CONFLICT = "mother_conflict"
REFUSE_MOTHER_CONFLICT_SECOND_FAMILY = "mother_conflict_second_family"
REFUSE_WITHHELD_BY_GUARD = "withheld_by_guard"
# ``mother_conflict`` is a sub-count of ``withheld_by_guard`` (a mother cell
# the couple-first rule rejected IS a guard refusal): the note text names the
# withheld cell, and a mother cell names its own rule. ``mother_conflict``
# and ``mother_conflict_second_family`` partition that sub-count: the second
# class is the M060/S04 shape where the mother cell spells the father's own
# surname beside a recorded wife under another one (the second-family note).
_WITHHELD_NOTE_RE = re.compile(r"not linked as parent-child", re.IGNORECASE)
_MOTHER_CELL_MARKERS = ("mother cell", "as mother")
# The M060/S04 T02 note names the distinct family in one clause:
# ``the source names a distinct <father> + <mother> family;``. Parsed only to
# verify the shape against the export's own rows -- never printed.
_SECOND_FAMILY_NOTE_RE = re.compile(
    r"the source names a distinct (?P<father>[^+;]+?) \+ (?P<mother>[^;]+?) family;",
    re.IGNORECASE,
)
_SECOND_FAMILY_FUSION_MARKER = "the father fusion is unresolved"
# The leading cell of a withheld-edge note names the person the edge is NOT
# linked to. Only that person's own row may be classified from it: the same
# note sits on both endpoints, and the parent's copy does not state a parent
# cell about the parent.
_WITHHELD_NOTE_TARGET_RE = re.compile(
    r"not linked as parent-child to (?P<name>[^:]+):", re.IGNORECASE,
)


# The date label + numbers recorded in the module docstring, kept here so
# --with-baseline can print them for comparison in the same run.
_BASELINE_LABEL = "2026-11 full operator export"
_BASELINE_LINES = (
    "sibling_pairs_without_shared_parent: 167 of 3992",
    "name_birth_collisions: 91 (nodes: 192, identical_parent_set: 3)",
    "third_parent_rejections: 662",
    "duplicate_relationship_rows: 893 extra over 702 pairs",
)


# ---------------------------------------------------------------------------
# Input reading (tolerant: a missing column reads as "", a malformed row is
# counted and skipped rather than crashing the census)
# ---------------------------------------------------------------------------


def _read_rows(path: Path) -> tuple[list[dict[str, str]], int]:
    """Return (rows with a non-empty id, malformed row count).

    The id column is named ``id`` for people and ``person_a_id`` for
    relationships; callers key on the right column, so this helper only
    normalises whitespace and drops wholly blank lines.
    """
    rows: list[dict[str, str]] = []
    malformed = 0
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            cleaned = {
                (key or "").strip(): (value or "").strip()
                for key, value in raw.items()
                if key is not None
            }
            if not cleaned or not any(cleaned.values()):
                malformed += 1
                continue
            rows.append(cleaned)
    return rows, malformed


def read_people(path: Path) -> tuple[list[dict[str, str]], int]:
    """Return (rows carrying an id, malformed row count)."""
    rows, malformed = _read_rows(path)
    valid = [row for row in rows if row.get("id")]
    return valid, malformed + (len(rows) - len(valid))


def read_relationships(path: Path) -> tuple[list[dict[str, str]], int]:
    """Return (rows carrying both ids and a relation type, malformed count)."""
    rows, malformed = _read_rows(path)
    valid = [
        row
        for row in rows
        if row.get("person_a_id") and row.get("person_b_id") and row.get("relation_type")
    ]
    return valid, malformed + (len(rows) - len(valid))


# ---------------------------------------------------------------------------
# Census
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CrossDocumentPair:
    """One cross-document candidate pair, with the stated data the opt-in
    listing prints (the only name-bearing surface of the census)."""

    left_id: str
    right_id: str
    left_given: str
    right_given: str
    surname: str
    birth_date: str
    right_birth_date: str
    co_children: int
    verdict: str


@dataclass(frozen=True)
class Census:
    people_rows: int
    relationship_rows: int
    malformed_people_rows: int
    malformed_relationship_rows: int
    sibling_pairs_total: int
    sibling_pairs_without_shared_parent: int
    name_birth_collisions: int
    name_birth_collision_nodes: int
    identical_parent_set: int
    third_parent_rejections: int | None
    duplicate_relationship_extra_rows: int
    duplicate_relationship_pairs: int
    people_with_more_than_two_parents: int
    placeholder_surnames: int
    given_names_with_digits: int
    impossible_parent_child_gap: int
    # M060/S01 contamination shapes. Refusal maps are keyed by the stable
    # reason strings above and rendered sorted, so the output stays
    # byte-identical across runs.
    same_name_split_fragments: int = 0
    same_name_split_refusals: dict[str, int] = field(default_factory=dict)
    borrowed_facts: int = 0
    borrowed_facts_by_field: dict[str, int] = field(default_factory=dict)
    borrowed_facts_refusals: dict[str, int] = field(default_factory=dict)
    spouse_endpoint_conflict: int = 0
    spouse_endpoint_refusals: dict[str, int] = field(default_factory=dict)
    isolated_parent_cell_children: int = 0
    isolated_parent_cell_refusals: dict[str, int] = field(default_factory=dict)
    # M060/S06 death-before-family shape.
    death_before_family_reattachment: int = 0
    death_before_family_refusals: dict[str, int] = field(default_factory=dict)
    # M061/S01 concurrent-union father shape. ``population`` is the number of
    # fathers with two or more recorded unions -- the denominator the
    # would-split count is measured against.
    concurrent_union_father_candidates: int = 0
    concurrent_union_father_population: int = 0
    concurrent_union_father_refusals: dict[str, int] = field(default_factory=dict)
    # M057/S01 cross-document family-row shape. ``pairs`` is the denominator
    # (every cross-key same-surname/same-parents/same-year pair); the
    # candidate count is how many of those the merge predicate accepts.
    cross_document_row_candidates: int = 0
    cross_document_row_pairs: int = 0
    cross_document_row_refusals: dict[str, int] = field(default_factory=dict)
    # Pair details for --list-cross-document-candidates only. Never rendered
    # by format_report: the default output stays name-free and id-free.
    cross_document_pairs: tuple[CrossDocumentPair, ...] = ()
    # M063/S01 child-list row fact shape. ``entries`` stays off the default
    # report (ids only) and is kept for the tests and a future listing.
    childlist_row_fact_on_spouse_identity: int = 0
    childlist_row_fact_on_spouse_identity_refusals: dict[str, int] = field(
        default_factory=dict
    )
    childlist_row_fact_on_spouse_identity_entries: tuple[tuple[str, str], ...] = ()
    # M063/S01 surname-context harvest shape. ``entries`` stays off the
    # default report (it carries surnames) and is kept for the tests and a
    # future listing.
    surname_context_harvest: int = 0
    surname_context_harvest_refusals: dict[str, int] = field(default_factory=dict)
    surname_context_harvest_entries: tuple[tuple[str, str], ...] = ()
    # M064/S01 hollow same-name duplicate shape. ``hollow`` means SOURCE-LESS:
    # the twin's ``sources`` cell is empty while it still states a birth year.
    # ``entries`` stays off the default report (ids only) and is kept for the
    # tests and a future listing, mirroring counters 14/15.
    hollow_duplicate_pairs_clean: int = 0
    hollow_duplicate_pairs_contaminated: int = 0
    hollow_duplicate_pairs_ambiguous: int = 0
    hollow_duplicate_pairs_refusals: dict[str, int] = field(default_factory=dict)
    hollow_duplicate_pairs_entries: tuple[tuple[str, str], ...] = ()
    # M069/S01 father/son spouse collision shape. ``population`` is every
    # person with two or more recorded marriages -- the denominator the
    # would-withhold count is measured against. ``subjects`` holds the
    # would-withhold party ids only (never rendered by format_report; kept
    # for the tests and a future listing), mirroring counter 12's ids.
    father_son_spouse_collisions: int = 0
    father_son_spouse_population: int = 0
    father_son_spouse_refusals: dict[str, int] = field(default_factory=dict)
    father_son_spouse_subjects: tuple[str, ...] = ()
    # M069/S01 death-fact attribution shape. A person with a death fact whose
    # evidence row states a conflicting birth year counts once; ``entries``
    # holds the (person, field) pairs behind the count for the tests only.
    death_fact_birth_mismatch: int = 0
    death_fact_birth_mismatch_refusals: dict[str, int] = field(default_factory=dict)
    death_fact_birth_mismatch_entries: tuple[tuple[str, str], ...] = ()
    # M091/S01 register parent-pair scatter shape. ``population`` is every
    # candidate same-identity pair the counter examined; ``digests`` is the
    # sha1 digest of the shared content stable id for each counted pair (the
    # durable, name-free token the replay record carries), sorted and unique.
    parent_pair_scatter_pairs: int = 0
    parent_pair_scatter_population: int = 0
    parent_pair_scatter_refusals: dict[str, int] = field(default_factory=dict)
    parent_pair_scatter_digests: tuple[str, ...] = ()
    # M091/S02 split of counter 19: how many of the counted pairs sit on a
    # document the register parser actually reads rows from, plus the class
    # histogram that explains a zero. Document-class names only, no text.
    parent_pair_scatter_register_pairs: int = 0
    parent_pair_scatter_document_classes: dict[str, int] = field(
        default_factory=dict
    )
    # Pair ids for --list-contamination-candidates. Never rendered by
    # format_report: the default output stays name-free and id-free.
    split_fragment_pairs: tuple[tuple[str, str], ...] = ()
    borrowed_fact_entries: tuple[tuple[str, str], ...] = ()
    spouse_conflict_pairs: tuple[tuple[str, str], ...] = ()
    isolated_parent_cells: tuple[str, ...] = ()
    death_before_family_pairs: tuple[tuple[str, str], ...] = ()
    concurrent_union_father_ids: tuple[str, ...] = ()
    people_stable_ids: dict[str, str] = field(default_factory=dict)


def _refusal_line(label: str, refusals: dict[str, int]) -> str:
    """``<label>_refusals: reason=N reason=N`` -- always sorted, always
    printed (an empty map prints a bare colon, so a zero count is still
    visibly explained rather than omitted)."""
    if not refusals:
        return f"{label}_refusals:"
    body = " ".join(f"{reason}={refusals[reason]}" for reason in sorted(refusals))
    return f"{label}_refusals: {body}"


def _parents_by_child(relationship_rows: list[dict[str, str]]) -> dict[str, set[str]]:
    """child id -> set of recorded parent ids, from parent-child rows.

    The relationships CSV is the complete edge list (``graph.relationships``
    yields every edge regardless of confidence), so it is the single source;
    the people CSV's father/mother columns are a confidence-gated summary.
    """
    parents: dict[str, set[str]] = defaultdict(set)
    for row in relationship_rows:
        if row.get("relation_type") != "parent-child":
            continue
        parent_id = row.get("person_a_id", "")
        child_id = row.get("person_b_id", "")
        if parent_id and child_id:
            parents[child_id].add(parent_id)
    return parents


def _sibling_pairs(relationship_rows: list[dict[str, str]]) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for row in relationship_rows:
        if row.get("relation_type") != "sibling":
            continue
        a, b = row.get("person_a_id", ""), row.get("person_b_id", "")
        if a and b and a != b:
            pairs.add(tuple(sorted((a, b))))
    return pairs


def _spouse_partners(relationship_rows: list[dict[str, str]]) -> dict[str, set[str]]:
    """person id -> set of recorded spouse ids (symmetric edges, both ends)."""
    partners: dict[str, set[str]] = defaultdict(set)
    for row in relationship_rows:
        if row.get("relation_type") != "spouse":
            continue
        a, b = row.get("person_a_id", ""), row.get("person_b_id", "")
        if a and b and a != b:
            partners[a].add(b)
            partners[b].add(a)
    return partners


def _duplicate_relationship_rows(relationship_rows: list[dict[str, str]]) -> tuple[int, int]:
    """Return (extra rows beyond the first per key, keys with >1 row)."""
    counts: Counter[tuple[str, str, str]] = Counter()
    for row in relationship_rows:
        a, b = row.get("person_a_id", ""), row.get("person_b_id", "")
        rel_type = row.get("relation_type", "")
        if not a or not b or not rel_type:
            continue
        if rel_type in _SYMMETRIC_TYPES:
            a, b = sorted((a, b))
        counts[(a, b, rel_type)] += 1
    extra = sum(count - 1 for count in counts.values() if count > 1)
    duplicated_pairs = sum(1 for count in counts.values() if count > 1)
    return extra, duplicated_pairs


def _name_birth_collisions(
    people_rows: list[dict[str, str]],
    parents: dict[str, set[str]],
) -> tuple[int, int, int]:
    """Return (collisions, nodes in colliding groups, identical-parent groups)."""
    groups: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for row in people_rows:
        person_id = row.get("id", "")
        given = row.get("given_name", "").strip().casefold()
        surname = row.get("surname", "").strip().casefold()
        birth_year = row.get("birth_year", "").strip()
        # A missing birth date is not a shared birth date: without it the
        # key would put every same-named person in one bucket.
        if not person_id or not given or not birth_year:
            continue
        groups[(given, surname, birth_year)].append(person_id)

    collisions = 0
    nodes = 0
    identical = 0
    for members in groups.values():
        distinct = sorted(set(members))
        if len(distinct) < 2:
            continue
        collisions += 1
        nodes += len(distinct)
        parent_sets = {frozenset(parents.get(person_id, ())) for person_id in distinct}
        if len(parent_sets) == 1 and next(iter(parent_sets)):
            identical += 1
    return collisions, nodes, identical


def _impossible_parent_child_gaps(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
) -> int:
    """Parent-child rows where both endpoints are dated and the parent was
    younger than the plausible minimum at the child's birth.

    The year is read with the same 3-4-digit run the engine's own
    ``_extract_year`` reads; a missing/unparseable year on either side is
    never evidence of a contradiction (both endpoints must be dated)."""
    birth_year: dict[str, int] = {}
    for row in people_rows:
        person_id = row.get("id", "")
        match = _YEAR_RE.search(row.get("birth_year", "") or "")
        if person_id and match:
            birth_year[person_id] = int(match.group(1))
    impossible = 0
    for row in relationship_rows:
        if row.get("relation_type") != "parent-child":
            continue
        parent_year = birth_year.get(row.get("person_a_id", ""))
        child_year = birth_year.get(row.get("person_b_id", ""))
        if parent_year is None or child_year is None:
            continue
        if child_year - parent_year < _MIN_PARENT_CHILD_GAP_YEARS:
            impossible += 1
    return impossible


# ---------------------------------------------------------------------------
# Contamination shapes (M060/S01). Each helper returns its would-count plus
# a Counter of refusal reasons, so a report line always explains a zero.
# ---------------------------------------------------------------------------


def _canonical_name(row: dict[str, str]) -> tuple[str, str]:
    """(casefolded given, casefolded surname); ("", "") when unusable.

    A blank or placeholder surname/given cell is not an identity: the same
    rule the parser applies, read without importing anything beyond the
    export's own cells."""
    given = row.get("given_name", "").strip().casefold()
    surname = row.get("surname", "").strip().casefold()
    if given in _NOT_A_NAME:
        given = ""
    if surname in _NOT_A_NAME:
        surname = ""
    return given, surname


def _stated_birth(row: dict[str, str]) -> tuple[int | None, str]:
    """(stated birth year, casefolded stated birth place) for one person."""
    match = _YEAR_RE.search(row.get("birth_year", "") or "")
    return (
        int(match.group(1)) if match else None,
        (row.get("birth_place", "") or "").strip().casefold(),
    )


def _birth_data_agrees(
    left: tuple[int | None, str], right: tuple[int | None, str]
) -> bool | None:
    """True when two stated birth readings positively agree, False when they
    contradict each other, None when a missing side settles nothing.

    Positive agreement is EXACT here, deliberately stricter than the engine's
    own ``_birth_data_compatible`` (which tolerates a typo-sized year gap so
    two spellings of one date do not split a person). A contamination census
    needs the other reading: the engine's tolerance is exactly what lets a
    1888 fact land on the 1882 identity, so a census built on the same
    tolerance would call every contaminated pair "agreeing" and report zero.
    A missing datum is never agreement either (the M060 premise)."""
    (left_year, left_place), (right_year, right_place) = left, right
    verdicts: list[bool] = []
    if left_year is not None and right_year is not None:
        verdicts.append(left_year == right_year)
    if left_place and right_place:
        verdicts.append(left_place == right_place)
    if any(verdict is False for verdict in verdicts):
        return False
    if not verdicts:
        return None
    return True


def _direct_pairs(relationship_rows: list[dict[str, str]]) -> set[tuple[str, str]]:
    """Undirected id pairs joined by any edge in the export."""
    pairs: set[tuple[str, str]] = set()
    for row in relationship_rows:
        a, b = row.get("person_a_id", ""), row.get("person_b_id", "")
        if a and b and a != b:
            pairs.add(tuple(sorted((a, b))))
    return pairs


def _same_name_split_fragments(
    people_rows: list[dict[str, str]],
    parents: dict[str, set[str]],
    direct_pairs: set[tuple[str, str]],
) -> tuple[int, dict[str, int], list[tuple[str, str]]]:
    """One person exported twice under two ids.

    Returns (would-count, refusal counts, candidate id pairs). A pair is a
    split fragment when the two ids share the canonical name, state equal or
    compatible birth data, are not already joined by an edge, and disagree
    only in their stable id. The parent set is the discriminator: a shared
    non-empty set confirms the duplicate, while a disjoint set is two
    different families (the merged-pair defect, counted by counter 1) and is
    refused as ``parent_mismatch``."""
    refusals: Counter[str] = Counter()
    candidates: list[tuple[str, str]] = []
    by_name: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in people_rows:
        person_id = row.get("id", "")
        name = _canonical_name(row)
        if not person_id or not all(name):
            continue
        by_name[name].append(row)

    for members in by_name.values():
        if len(members) < 2:
            continue
        ordered = sorted(members, key=lambda row: row.get("id", ""))
        for index, left in enumerate(ordered):
            for right in ordered[index + 1:]:
                left_id, right_id = left.get("id", ""), right.get("id", "")
                pair = tuple(sorted((left_id, right_id)))
                left_birth, right_birth = _stated_birth(left), _stated_birth(right)
                if left_birth[0] is None and not left_birth[1]:
                    refusals[REFUSE_MISSING_BIRTH] += 1
                    continue
                if right_birth[0] is None and not right_birth[1]:
                    refusals[REFUSE_MISSING_BIRTH] += 1
                    continue
                if pair in direct_pairs:
                    refusals[REFUSE_DIRECT_EDGE] += 1
                    continue
                left_stable = left.get("stable_id", "").strip()
                right_stable = right.get("stable_id", "").strip()
                if left_stable and left_stable == right_stable:
                    refusals[REFUSE_STABLE_ID_EQUAL] += 1
                    continue
                left_parents = parents.get(left_id, set())
                right_parents = parents.get(right_id, set())
                if left_parents and right_parents and left_parents != right_parents:
                    refusals[REFUSE_PARENT_MISMATCH] += 1
                    continue
                if _birth_data_agrees(left_birth, right_birth) is not True:
                    refusals[REFUSE_PARENT_MISMATCH] += 1
                    continue
                candidates.append(pair)
    return len(candidates), dict(refusals), candidates


def _evidence_name_cell(evidence: str) -> tuple[str, str] | None:
    """The leading ``Surname, Given`` cell of an evidence row, casefolded.

    None when the evidence holds no parseable name cell -- a block snippet,
    a blank citation, or a cell fused with a place by a broken gutter."""
    match = _EVIDENCE_NAME_CELL_RE.match(evidence or "")
    if match is None:
        return None
    surname, given = match.group(1).strip(), match.group(2).strip()
    if not surname or not given:
        return None
    if any(fold in _NOT_A_NAME for fold in (surname.casefold(), given.casefold())):
        return None
    if len(surname.split()) > _NAME_CELL_WORD_LIMIT or len(given.split()) > 1:
        return None
    return surname.casefold(), given.casefold()


def _load_document_text_reader(
    index_dir: Path, base_name: str
) -> Callable[[str], str | None] | None:
    """A url -> stored document text reader, or ``None`` without a store.

    Counter 20 classifies the counted scatter pairs' shared documents with the
    register parser, and that needs the document text the export's review
    documents store keeps beside the CSVs (one JSON per document, named by the
    document url's sha1). Returns ``None`` when no store exists, which the
    counter reports as ``no_document_store`` rather than as a silent zero --
    the census must never imply "no register rows" when it simply could not
    read a document. The reader itself returns ``None`` for a url the store
    does not hold and never raises: a missing or unreadable entry degrades one
    pair's class, not the census.
    """
    candidates = (
        [index_dir / f"{base_name}_review_documents"] if base_name else []
    )
    candidates.extend(sorted(index_dir.glob("*_review_documents")))
    store = next((path for path in candidates if path.is_dir()), None)
    if store is None:
        return None

    def read(url: str) -> str | None:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        path = store / f"{digest}.json"
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        text = payload.get("text")
        return text if isinstance(text, str) and text else None

    return read


def _load_review_index(
    index_dir: Path, base_name: str
) -> tuple[dict[tuple[str, str], str], dict[str, list[str]], list[dict[str, str]]]:
    """(person id, field) -> evidence text, person id -> warning notes, and
    the index's recorded marriages, from the review index when one sits
    beside the export.

    All three are empty when no index is present or it cannot be parsed: the
    census then falls back to the relationships CSV's own evidence snippets,
    to the people CSV's notes column, and to child birth years only (the CSV
    export has no marriage column, so the death-before-family counter sees
    no marriage event without the index). The index is JSON -- read with the
    standard library only, so the offline import pin stays intact.
    """
    candidates = [index_dir / f"{base_name}_review.json"] if base_name else []
    candidates.extend(sorted(index_dir.glob("*_review.json")))
    for path in candidates:
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        people = payload.get("people") if isinstance(payload, dict) else None
        if not isinstance(people, list):
            continue
        evidence: dict[tuple[str, str], str] = {}
        warnings: dict[str, list[str]] = {}
        for entry in people:
            if not isinstance(entry, dict):
                continue
            person_id = str(entry.get("id", ""))
            if not person_id:
                continue
            for fact in entry.get("facts") or []:
                if not isinstance(fact, dict):
                    continue
                text = fact.get("evidence_text")
                if isinstance(text, str) and text:
                    evidence[(person_id, str(fact.get("field", "")))] = text
            for warning in entry.get("warnings") or []:
                if isinstance(warning, dict) and warning.get("text"):
                    warnings.setdefault(person_id, []).append(str(warning["text"]))
        return evidence, warnings, _index_marriages(payload)
    return {}, {}, []


def _index_marriages(payload: dict) -> list[dict[str, str]]:
    """The review index's marriages block, normalised to one flat record per
    union: ``{person_a, person_b, marriage_year}``.

    A record's facts are a list of ``{field, value}`` entries; only the
    ``marriage_year`` field is read here (the year the counter compares
    against a death). A union with no stated year keeps an empty string, so
    it is still visible as a recorded-but-undated marriage."""
    records: list[dict[str, str]] = []
    marriages = payload.get("marriages") if isinstance(payload, dict) else None
    if not isinstance(marriages, list):
        return records
    for entry in marriages:
        if not isinstance(entry, dict):
            continue
        person_a = str(entry.get("person_a", ""))
        person_b = str(entry.get("person_b", ""))
        if not person_a or not person_b:
            continue
        year = ""
        for fact in entry.get("facts") or []:
            if isinstance(fact, dict) and fact.get("field") == "marriage_year":
                year = str(fact.get("value", ""))
                break
        records.append({"person_a": person_a, "person_b": person_b, "marriage_year": year})
    return records


def _borrowed_facts(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
    fact_evidence: dict[tuple[str, str], str] | None = None,
) -> tuple[int, dict[str, int], dict[str, int], list[tuple[str, str]]]:
    """Facts whose own evidence row names a different canonical person.

    Returns (total, per-field counts, refusal counts, candidate (id, field)
    entries). The evidence text is read either from the review index (the
    only source that carries per-field evidence) or, absent one, from the
    relationships CSV's ``evidence_snippet`` column, where one row can cite
    several people at once and a single mismatch is a borrowed fact.
    """
    refusals: Counter[str] = Counter()
    per_field: Counter[str] = Counter()
    candidates: list[tuple[str, str]] = []
    by_id = {row.get("id", ""): row for row in people_rows if row.get("id")}

    if fact_evidence:
        for (person_id, field_name), text in sorted(fact_evidence.items()):
            row = by_id.get(person_id)
            if row is None or field_name not in _BORROWED_FACT_FIELDS:
                continue
            if not text.strip():
                # An honest gap is not a borrow: the fact cites nothing, so
                # there is no row to disagree with.
                refusals[REFUSE_NO_EVIDENCE] += 1
                continue
            cell = _evidence_name_cell(text)
            if cell is None:
                refusals[REFUSE_UNPARSEABLE_NAME_CELL] += 1
                continue
            given, surname = _canonical_name(row)
            if cell == (surname, given):
                refusals[REFUSE_NAME_AGREES] += 1
                continue
            per_field[field_name] += 1
            candidates.append((person_id, field_name))
        return sum(per_field.values()), dict(per_field), dict(refusals), candidates

    for row in relationship_rows:
        text = row.get("evidence_snippet", "") or ""
        if not text.strip():
            refusals[REFUSE_NO_EVIDENCE] += 1
            continue
        cell = _evidence_name_cell(text)
        if cell is None:
            refusals[REFUSE_UNPARSEABLE_NAME_CELL] += 1
            continue
        for side in ("person_a", "person_b"):
            person_id = row.get(f"{side}_id", "")
            person = by_id.get(person_id)
            if person is None:
                continue
            given, surname = _canonical_name(person)
            if cell == (surname, given):
                refusals[REFUSE_NAME_AGREES] += 1
                continue
            per_field["relationship"] += 1
            candidates.append((person_id, "relationship"))
    return sum(per_field.values()), dict(per_field), dict(refusals), candidates


def _spouse_endpoint_conflicts(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
) -> tuple[int, dict[str, int], list[tuple[str, str]]]:
    """Spouse edges that state a candidate birth reading contradicting the
    endpoint they were resolved onto, with exactly one same-named identity
    positively agreeing instead.

    The export carries the candidate's stated data either on the edge's own
    ``candidate_birth_year`` / ``candidate_birth_place`` columns (S03's
    additive fields) or, on an export written before them, not at all --
    that absence is the ``no_candidate_data`` refusal and the reason today's
    corpus reports zero would-move edges rather than a guess."""
    refusals: Counter[str] = Counter()
    candidates: list[tuple[str, str]] = []
    by_id = {row.get("id", ""): row for row in people_rows if row.get("id")}
    by_name: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in people_rows:
        name = _canonical_name(row)
        if row.get("id") and all(name):
            by_name[name].append(row)

    seen: set[tuple[str, str]] = set()
    for row in relationship_rows:
        if row.get("relation_type") != "spouse":
            continue
        a, b = row.get("person_a_id", ""), row.get("person_b_id", "")
        if not a or not b or a == b:
            continue
        pair = tuple(sorted((a, b)))
        if pair in seen:
            continue
        seen.add(pair)
        year_match = _YEAR_RE.search(row.get("candidate_birth_year", "") or "")
        place = (row.get("candidate_birth_place", "") or "").strip().casefold()
        if year_match is None and not place:
            refusals[REFUSE_NO_CANDIDATE_DATA] += 1
            continue
        stated = (int(year_match.group(1)) if year_match else None, place)
        # Exactly one endpoint is the edge's own party; the other is the
        # relative being tested against. A stated reading that contradicts an
        # endpoint is only meaningful for the person the edge resolved onto,
        # so the conflict is counted per conflicting endpoint (at most two,
        # and one in every real export) and each side gets one reason.
        conflicts = [
            endpoint_id
            for endpoint_id in (a, b)
            if endpoint_id in by_id
            and _birth_data_agrees(stated, _stated_birth(by_id[endpoint_id])) is False
        ]
        if not conflicts:
            refusals[REFUSE_NO_CONFLICT] += 1
            continue
        for endpoint_id in conflicts:
            name = _canonical_name(by_id[endpoint_id])
            agreeing = [
                other.get("id", "")
                for other in by_name.get(name, [])
                if other.get("id", "") != endpoint_id
                and _birth_data_agrees(stated, _stated_birth(other)) is True
            ]
            if len(agreeing) == 1:
                candidates.append(tuple(sorted((endpoint_id, agreeing[0]))))
            elif agreeing:
                refusals[REFUSE_AMBIGUOUS] += 1
            else:
                refusals[REFUSE_ZERO_AGREEING] += 1
    return len(candidates), dict(refusals), candidates


def _display_name_key(raw: str) -> tuple[str, str]:
    """(casefolded given, casefolded surname) from a ``Given Surname`` cell.

    The withheld-edge notes name people in display order (given first), which
    is the CSV export's own name order. Only a two-part name is matchable; a
    one-word name cannot identify a row (absence of evidence)."""
    words = raw.strip().rstrip(".").split()
    if len(words) < 2:
        return ("", "")
    return (" ".join(words[:-1]).casefold(), words[-1].casefold())


def _is_second_family_note_for_self(
    row: dict[str, str],
    notes: str,
    people_rows: list[dict[str, str]],
    by_id: dict[str, dict[str, str]],
    spouses: dict[str, set[str]],
) -> bool:
    """True when ``row``'s note states the M060/S04 second-family shape and
    the export's own edges corroborate it.

    The emission condition lives in ``crawl.py``; this re-checks the two
    facts the census can verify from the export alone, and fails closed (the
    note falls back to the ordinary ``mother_conflict``/``withheld_by_guard``
    classes) when either is missing:

    1. the father named in the note is a same-named identity -- a different
       person row carries that canonical name; and
    2. the mother named in the note is stated under a surname no recorded
       wife of that father carries.

    It also requires the note's leading cell to name this row itself: the
    same note is attached to both endpoints, and the parent's copy does not
    state a parent cell about the parent.
    """
    match = _SECOND_FAMILY_NOTE_RE.search(notes)
    if match is None or _SECOND_FAMILY_FUSION_MARKER not in notes.casefold():
        return False
    target = _WITHHELD_NOTE_TARGET_RE.search(notes)
    if target is None or _display_name_key(target.group("name")) != _canonical_name(row):
        return False
    father_key = _display_name_key(match.group("father"))
    mother_key = _display_name_key(match.group("mother"))
    if not all(father_key) or not all(mother_key):
        return False
    person_id = row.get("id", "")
    father_ids = [
        other.get("id", "")
        for other in people_rows
        if other.get("id", "") and other.get("id", "") != person_id
        and _canonical_name(other) == father_key
    ]
    if not father_ids:
        return False
    wife_surnames = {
        _canonical_name(by_id[spouse_id])[1]
        for father_id in father_ids
        for spouse_id in spouses.get(father_id, set())
        if spouse_id in by_id
    }
    if not wife_surnames:
        return False
    return mother_key[1] not in wife_surnames


def _isolated_parent_cell_children(
    people_rows: list[dict[str, str]],
    parents: dict[str, set[str]],
    *,
    review_warnings: dict[str, list[str]] | None = None,
    spouses: dict[str, set[str]] | None = None,
) -> tuple[int, dict[str, int], list[str]]:
    """People with a stated parent cell and no parent-child edge.

    Two sources state a parent cell without minting an edge: an INV-03 note
    on the person (``Not linked as parent-child to ...``) and, for a child
    whose parent cell was withheld before the note existed, nothing in the
    export at all -- which is why the review index's warnings are read when
    one is present. A person with a recorded parent is never isolated.

    Refusals separate the ways a stated cell stays edgeless: no same-named
    identity exists to hold it, the cell is a mother cell the couple-first
    rule rejected (``mother_conflict``), that cell names a distinct family of
    a same-named father (``mother_conflict_second_family``, the M060/S04
    shape), and any other guard. A child with no stated cell at all is not
    part of this population and is not counted.
    """
    refusals: Counter[str] = Counter()
    candidates: list[str] = []
    warnings = review_warnings or {}
    partners = spouses or {}
    by_id = {row.get("id", ""): row for row in people_rows if row.get("id", "")}
    for row in people_rows:
        person_id = row.get("id", "")
        if not person_id or parents.get(person_id):
            continue
        notes = row.get("notes", "") or ""
        stated = [warning for warning in warnings.get(person_id, []) if warning.strip()]
        stated_text = " | ".join(stated)
        if not stated and not _WITHHELD_NOTE_RE.search(notes):
            continue
        note_lowered = f"{stated_text} | {notes}".casefold()
        if _WITHHELD_NOTE_RE.search(notes):
            # The refused edge IS the stated cell: the INV-03 note names the
            # guard that withheld it, and a mother cell names its own rule.
            refusals[REFUSE_WITHHELD_BY_GUARD] += 1
            if _is_second_family_note_for_self(
                row, notes, people_rows, by_id, partners,
            ):
                refusals[REFUSE_MOTHER_CONFLICT_SECOND_FAMILY] += 1
            elif any(marker in note_lowered for marker in _MOTHER_CELL_MARKERS):
                refusals[REFUSE_MOTHER_CONFLICT] += 1
            candidates.append(person_id)
            continue
        # A review warning states a parent cell the run rejected without
        # keeping an edge. When no same-named identity exists to hold the
        # withheld edge, the cell has nowhere to land at all.
        same_named_identity = any(
            other.get("id", "") != person_id and _canonical_name(other) == _canonical_name(row)
            for other in people_rows
        )
        if same_named_identity:
            refusals[REFUSE_WITHHELD_BY_GUARD] += 1
        else:
            refusals[REFUSE_MISSING_PARENT_IDENTITY] += 1
        candidates.append(person_id)
    return len(candidates), dict(refusals), candidates


_VARIANT_TABLE = None


def _variant_table() -> "VariantTable":
    """The shipped name-variant table, loaded once per process.

    ``load_variant_table`` reads and parses ``name_variants.json`` on every
    call; the death-before-family counter asks it for every person row, so
    the table is memoized here. The census stays deterministic: the file is
    tracked and read-only.
    """
    global _VARIANT_TABLE
    if _VARIANT_TABLE is None:
        _VARIANT_TABLE = load_variant_table()
    return _VARIANT_TABLE


def _fold_umlaut_surname(surname: str) -> str:
    """The census's only widening of the engine's identity key: the corpus
    writes a German umlaut both ways -- with an ``e`` after the ``u`` or
    without it -- so the two spellings of one family name are one family.

    Deliberately census-local. INV-02 forbids a similarity heuristic in the
    engine's identity decisions, and the engine's variant table is the
    explicit link an identity merge must go through; a measuring instrument
    may read wider, because its job is to see the shape and let the
    positive-identification gates below decide whether a count is honest.
    Only the ``ue`` fold is applied; it is blunt (a surname whose ``ue`` is
    two ordinary vowels would fold too), which is why no count rests on a
    folded surname alone: a target must also be corroborated by a recorded
    spouse, a recorded child, or identical stated birth data.
    """
    return surname.replace("ue", "u")


def _census_identity_key(row: dict[str, str]) -> tuple[str, str] | None:
    """(canonical given, umlaut-folded canonical surname) for one person row.

    ``person_identity_key`` is the vocabulary every identity decision in the
    engine uses (normalise + resolve through the variant table, never edit
    distance). None when the row cannot carry an identity: a blank or
    placeholder given name or surname is not a name (the parser's own rule).
    """
    key = person_identity_key(
        row.get("given_name", ""), row.get("surname", ""), _variant_table(),
    )
    if not key.is_matchable:
        return None
    return key.given, _fold_umlaut_surname(key.surname)


def _spouse_records(
    marriage_records: list[dict[str, str]],
) -> tuple[dict[str, list[tuple[str, int | None]]], set[tuple[str, str]]]:
    """(person id -> [(partner id, marriage year)], set of married pairs).

    A marriage record names both parties, so each side sees the other as its
    recorded spouse. The year is read with the same 3-4-digit run the rest of
    the census uses; an unparseable or absent year stays None (a marriage
    that is recorded but undated)."""
    by_person: dict[str, list[tuple[str, int | None]]] = defaultdict(list)
    pairs: set[tuple[str, str]] = set()
    for record in marriage_records:
        a = (record.get("person_a") or "").strip()
        b = (record.get("person_b") or "").strip()
        if not a or not b or a == b:
            continue
        match = _YEAR_RE.search(record.get("marriage_year") or "")
        year = int(match.group(1)) if match else None
        by_person[a].append((b, year))
        by_person[b].append((a, year))
        pairs.add(tuple(sorted((a, b))))
    return by_person, pairs


def _death_before_family_reattachment(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
    marriage_records: list[dict[str, str]] | None = None,
) -> tuple[int, dict[str, int], list[tuple[str, str]]]:
    """People whose recorded family still lives more than a year past their
    stated death, with the one adult identity the family would move to.

    Returns (would-reattach count, refusal counts, candidate (person, adult)
    pairs). Every inspection that declines to count says why, so a zero is
    explained rather than silent. See the module docstring's counter 11 for
    the shape and the refusal vocabulary."""
    refusals: Counter[str] = Counter()
    candidates: list[tuple[str, str]] = []
    marriages, married_pairs = _spouse_records(marriage_records or [])

    birth_year: dict[str, int | None] = {}
    birth_place: dict[str, str] = {}
    death_year: dict[str, int | None] = {}
    keys: dict[str, tuple[str, str] | None] = {}
    by_name: dict[tuple[str, str], list[str]] = defaultdict(list)
    for row in people_rows:
        person_id = row.get("id", "")
        if not person_id:
            continue
        year, place = _stated_birth(row)
        birth_year[person_id] = year
        birth_place[person_id] = place
        death_match = _YEAR_RE.search(row.get("death_year", "") or "")
        death_year[person_id] = int(death_match.group(1)) if death_match else None
        key = _census_identity_key(row)
        keys[person_id] = key
        if key is not None:
            by_name[key].append(person_id)

    children: dict[str, list[str]] = defaultdict(list)
    parent_edges: set[tuple[str, str]] = set()
    for row in relationship_rows:
        if row.get("relation_type") != "parent-child":
            continue
        parent_id = row.get("person_a_id", "")
        child_id = row.get("person_b_id", "")
        if not parent_id or not child_id or parent_id == child_id:
            continue
        children[parent_id].append(child_id)
        parent_edges.add((parent_id, child_id))
    direct_pairs = _direct_pairs(relationship_rows)

    for person_id in sorted(row.get("id", "") for row in people_rows):
        if not person_id:
            continue
        death = death_year.get(person_id)
        if death is None:
            continue
        recorded_marriages = marriages.get(person_id, [])
        recorded_children = children.get(person_id, [])
        if not recorded_marriages and not recorded_children:
            refusals[REFUSE_NO_FAMILY_EDGES] += 1
            continue

        dated_marriages = [(partner, year) for partner, year in recorded_marriages if year]
        dated_children = [
            (child_id, birth_year.get(child_id))
            for child_id in recorded_children
            if birth_year.get(child_id) is not None
        ]
        late_events = [
            (partner, year) for partner, year in dated_marriages if year > death + 1
        ] + [
            (child_id, year) for child_id, year in dated_children if year > death + 1
        ]
        if not late_events:
            # A family recorded entirely before the death is consistent. A
            # family recorded with NO date anywhere cannot be judged at all.
            if not dated_marriages and not dated_children:
                refusals[REFUSE_MISSING_EVENT_DATE] += 1
            continue

        latest_event = max(year for _, year in late_events)
        earliest_event = min(year for _, year in late_events)
        key = keys.get(person_id)
        same_named = [other for other in by_name.get(key or ("", ""), []) if other != person_id]

        def is_admissible_adult(other_id: str) -> bool:
            """No conflicting death, and plausibly adult at the family event."""
            other_death = death_year.get(other_id)
            if other_death is not None and other_death < latest_event:
                return False
            other_birth = birth_year.get(other_id)
            if other_birth is not None and other_birth > earliest_event - _MIN_PARENT_CHILD_GAP_YEARS:
                return False
            return True

        admissible = [other for other in same_named if is_admissible_adult(other)]
        if not admissible:
            refusals[REFUSE_NO_ADULT_IDENTITY] += 1
            continue
        # An adult already joined to the person by an edge is not a
        # reattachment target: the two are one family in the export already.
        unlinked = [
            other for other in admissible
            if tuple(sorted((person_id, other))) not in direct_pairs
        ]
        if not unlinked:
            refusals[REFUSE_DIRECT_EDGE] += 1
            continue

        # Tier 1: the source's own rows corroborate the adult -- recorded as
        # the spouse of the same marriage partner, or as a recorded parent of
        # one of the children.
        corroborated = [
            other for other in unlinked
            if any(
                tuple(sorted((other, partner))) in married_pairs
                for partner, _ in dated_marriages
            )
            or any((other, child_id) in parent_edges for child_id in recorded_children)
        ]
        if len(corroborated) == 1:
            candidates.append((person_id, corroborated[0]))
            continue
        if len(corroborated) > 1:
            refusals[REFUSE_AMBIGUOUS_SPOUSE] += 1
            continue

        # Tier 2: identical stated birth data (year or place on both sides)
        # ties the adult to the same source row, when no family row does.
        birth_identified = [
            other for other in unlinked
            if _birth_data_agrees(
                (birth_year.get(other), birth_place.get(other, "")),
                (birth_year.get(person_id), birth_place.get(person_id, "")),
            )
            is True
        ]
        if len(birth_identified) == 1:
            candidates.append((person_id, birth_identified[0]))
            continue
        if len(birth_identified) > 1:
            refusals[REFUSE_MULTIPLE_CANDIDATES] += 1
            continue
        refusals[REFUSE_NO_ADULT_IDENTITY] += 1

    return len(candidates), dict(refusals), candidates


# ---------------------------------------------------------------------------
# Concurrent-union father shapes (M061/S01). The graph split itself lands in
# M061/S02; this counter measures the predicate over an export so the split
# has a before/after number.
# ---------------------------------------------------------------------------


def _stated_sex(row: dict[str, str]) -> str:
    """``M``/``F``/``""`` from a person row's sex cell.

    The export writes ``M``/``F``/blank; anything else is unknown rather
    than guessed."""
    cell = (row.get("sex", "") or "").strip().casefold()
    if cell.startswith("m"):
        return "M"
    if cell.startswith("f"):
        return "F"
    return ""


def _birth_years_and_unparseable(
    people_rows: list[dict[str, str]],
) -> tuple[dict[str, int], set[str]]:
    """(person id -> stated birth year, ids whose birth cell carries no year).

    A blank cell is neither: absence of a date is not a malformed date."""
    years: dict[str, int] = {}
    unparseable: set[str] = set()
    for row in people_rows:
        person_id = row.get("id", "")
        if not person_id:
            continue
        cell = (row.get("birth_year", "") or "").strip()
        if not cell:
            continue
        match = _YEAR_RE.search(cell)
        if match is None:
            unparseable.add(person_id)
        else:
            years[person_id] = int(match.group(1))
    return years, unparseable


def _union_children_by_father(
    parents: dict[str, set[str]],
    sex_by_person: dict[str, str],
) -> dict[str, dict[str, list[str]]]:
    """father id -> {(mother id or ""): [child ids]}.

    Each child contributes ONE union, so a family with two unknown-sex
    parents is not counted twice. The father side is the parent whose sex is
    ``M`` or unknown; two stated mothers refuse the child (there is no
    father side to attach), and a child with more than two parents is
    skipped entirely -- a structurally impossible family is not evidence of
    a two-union father. A pair the export does not sex as one male plus one
    female (both unknown, or even both male) is labelled lowest-id-first:
    that label only groups unions, and a would-split count still requires
    two overlapping dated windows."""
    unions: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for child_id in sorted(parents):
        parent_ids = sorted(parents[child_id])
        if len(parent_ids) == 1:
            father_id = parent_ids[0]
            if sex_by_person.get(father_id) == "F":
                continue
            unions[father_id][""].append(child_id)
            continue
        if len(parent_ids) != 2:
            continue
        left, right = parent_ids
        left_sex = sex_by_person.get(left, "")
        right_sex = sex_by_person.get(right, "")
        if left_sex == "F" and right_sex == "F":
            continue
        if right_sex == "F":
            father_id, mother_id = left, right
        elif right_sex == "M" and left_sex != "M":
            father_id, mother_id = right, left
        elif left_sex == "M" and right_sex != "M":
            father_id, mother_id = left, right
        else:
            # Both sides male-or-unknown (or one stated mother already
            # handled above): the lowest id carries the father's label.
            father_id, mother_id = left, right
        unions[father_id][mother_id].append(child_id)
    return {father: dict(groups) for father, groups in unions.items()}


def _windows_share_more_than_one_year(left: list[int], right: list[int]) -> bool:
    """True when two sorted birth-year windows share two or more years."""
    low = max(left[0], right[0])
    high = min(left[-1], right[-1])
    return high - low + 1 >= 2


def _has_interleaved_births(left: list[int], right: list[int]) -> bool:
    """True when a birth in one window falls strictly inside the other.

    The two unions' children were born in alternating order: the source rows
    say one father was having children by both mothers at once."""
    return any(right[0] < year < right[-1] for year in left) or any(
        left[0] < year < left[-1] for year in right
    )


def _windows_are_concurrent(left: list[int], right: list[int]) -> bool:
    """The documented overlap predicate: more than one shared year, or an
    interleaved birth. Adjacent windows (a single shared year with no
    interleaving) are a remarriage, not two men."""
    return _windows_share_more_than_one_year(left, right) or _has_interleaved_births(
        left, right
    )


def _windows_are_adjacent(left: list[int], right: list[int]) -> bool:
    """True when two non-concurrent windows touch or are one year apart.

    ``gap`` is zero for windows that overlap in one year, and one for a
    window that begins the year after the other ends."""
    gap = max(left[0], right[0]) - min(left[-1], right[-1])
    return gap <= 1


def _concurrent_union_fathers(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
) -> tuple[int, int, dict[str, int], list[str]]:
    """(would-split, father population, refusal counts, candidate father ids).

    The population is every father with two or more recorded unions; each
    such father lands in exactly one bucket -- a would-split or one refusal
    reason -- so the counts always reconcile. See the module docstring's
    counter 12 for the predicate and the refusal vocabulary."""
    refusals: Counter[str] = Counter()
    candidates: list[str] = []
    birth_years, unparseable = _birth_years_and_unparseable(people_rows)
    sex_by_person = {
        row.get("id", ""): _stated_sex(row) for row in people_rows if row.get("id", "")
    }
    by_id = {row.get("id", ""): row for row in people_rows if row.get("id", "")}
    parents = _parents_by_child(relationship_rows)
    direct_pairs = _direct_pairs(relationship_rows)
    unions_by_father = _union_children_by_father(parents, sex_by_person)

    population = 0
    for father_id in sorted(unions_by_father):
        unions = unions_by_father[father_id]
        if len(unions) < 2:
            continue
        population += 1
        dated_by_union: dict[str, list[int]] = {}
        all_children: list[str] = []
        for mother_id, children in unions.items():
            all_children.extend(children)
            dated_by_union[mother_id] = sorted(
                birth_years[child_id]
                for child_id in children
                if child_id in birth_years
            )

        if any(child_id in unparseable for child_id in all_children):
            refusals[REFUSE_CU_UNPARSEABLE_DATE] += 1
            continue
        if not any(dated_by_union.values()):
            refusals[REFUSE_CU_MISSING_DATES] += 1
            continue
        if any(
            len(years) < _MIN_DATED_CHILDREN_PER_UNION
            for years in dated_by_union.values()
        ):
            refusals[REFUSE_CU_ONE_DATED_CHILD] += 1
            continue

        # Two union mothers carrying one canonical name are one woman (or her
        # same-named fragments) recorded twice, not two concurrent unions.
        # Checked pairwise: one duplicated mother refuses the father even
        # when a third union is a genuinely different woman.
        mother_name_counts: Counter[tuple[str, str]] = Counter(
            _canonical_name(by_id[mother_id])
            for mother_id in dated_by_union
            if mother_id in by_id and all(_canonical_name(by_id[mother_id]))
        )
        if any(count >= 2 for count in mother_name_counts.values()):
            refusals[REFUSE_CU_SAME_MOTHER] += 1
            continue

        mother_ids = sorted(mother_id for mother_id in dated_by_union if mother_id)
        if any(
            tuple(sorted((left, right))) in direct_pairs
            for index, left in enumerate(mother_ids)
            for right in mother_ids[index + 1:]
        ):
            refusals[REFUSE_CU_DIRECT_EDGE] += 1
            continue

        mother_keys = sorted(dated_by_union)
        pairs = [
            (mother_keys[index], mother_keys[other])
            for index in range(len(mother_keys))
            for other in range(index + 1, len(mother_keys))
        ]
        if any(
            _windows_are_concurrent(dated_by_union[left], dated_by_union[right])
            for left, right in pairs
        ):
            candidates.append(father_id)
            continue
        if any(
            _windows_are_adjacent(dated_by_union[left], dated_by_union[right])
            for left, right in pairs
        ):
            refusals[REFUSE_CU_ADJACENT_WINDOWS] += 1
            continue
        refusals[REFUSE_CU_SEPARATED_WINDOWS] += 1

    return len(candidates), population, dict(refusals), candidates


# ---------------------------------------------------------------------------
# Cross-document family-row candidates (M057/S01). The merge the graph pass
# implements in M057/S02-S05 joins two differently-named person nodes only
# when their records are one family-sheet row transcribed into two source
# documents. This counter measures that predicate over an export, so the
# merge has a before/after number and each refusal is explained.
# ---------------------------------------------------------------------------


def _documents_by_parent_child(
    relationship_rows: list[dict[str, str]],
) -> dict[tuple[str, str], set[str]]:
    """(parent id, child id) -> the document urls its parent-child rows cite.

    Read raw from the export (no normalisation): two rows cite one document
    exactly when the export wrote the same url, and that is what the
    ``same_document`` refusal rests on. A blank url is no evidence, so it
    never joins the set -- two blank cells must not read as one document.
    """
    documents: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in relationship_rows:
        if row.get("relation_type") != "parent-child":
            continue
        parent_id = row.get("person_a_id", "")
        child_id = row.get("person_b_id", "")
        url = (row.get("document_url") or "").strip()
        if parent_id and child_id and url:
            documents[(parent_id, child_id)].add(url)
    return documents


def _cross_document_date_key(text: str) -> tuple[str, str]:
    """Grouping key for a stated birth date.

    The export carries one date cell per person and it may be a full date
    (``12 Nov 1883``), a year (``1883``) or unparseable text. Two rows are
    comparable on the calendar they name, so a parseable date groups by its
    stated YEAR -- the finest shared granularity a duplicate transcription
    must agree on -- leaving a month/day disagreement to the
    ``date_mismatch`` refusal. An unparseable cell groups only with the
    identical text: absence of a date is not a shared date.
    """
    parsed = parse_date(text)
    if parsed is None:
        return ("unparsed", (text or "").strip().casefold())
    return ("year", str(parsed.year))


def _plain_identity_key(row: dict[str, str]) -> tuple[str, str] | None:
    """The engine's canonical ``(given, surname)`` identity key for one row.

    None when the row cannot carry an identity (a blank or placeholder
    name). Two rows carry one canonical name when these tuples are equal --
    the pair this counter must NOT classify: one name recorded twice is
    counter 7's fragment shape, not a cross-document rename.
    """
    key = person_identity_key(
        row.get("given_name", ""), row.get("surname", ""), _variant_table(),
    )
    if not key.is_matchable:
        return None
    return key.given, key.surname


def _co_children(
    shared_parents: frozenset[str],
    pair_ids: tuple[str, str],
    children_by_parent: dict[str, set[str]],
) -> int:
    """Distinct children of the shared parent set besides the pair itself.

    A child belongs to the shared family when every shared parent is among
    its recorded parents, so a child of one of the two is not counted.
    """
    parent_sets = [children_by_parent.get(parent_id, set()) for parent_id in shared_parents]
    if not parent_sets:
        return 0
    common = set(parent_sets[0])
    for other in parent_sets[1:]:
        common &= other
    common.difference_update(pair_ids)
    return len(common)


def _classify_cross_document_pair(
    left: dict[str, str],
    right: dict[str, str],
    parents: dict[str, set[str]],
    documents: dict[tuple[str, str], set[str]],
    children_by_parent: dict[str, set[str]],
    direct_pairs: set[tuple[str, str]],
) -> tuple[str, int]:
    """(verdict, co-child count) for one candidate pair.

    ``would_merge`` when every condition holds; otherwise the FIRST failing
    refusal reason, in the documented precedence order. The co-child count is
    computed unconditionally because the opt-in listing prints it for every
    pair, refused or not.
    """
    left_id = left.get("id", "")
    right_id = right.get("id", "")
    pair = tuple(sorted((left_id, right_id)))
    left_parents = parents.get(left_id, set())
    right_parents = parents.get(right_id, set())
    shared = frozenset(left_parents & right_parents)
    co_children = _co_children(shared, pair, children_by_parent)

    # 1. same_document: a shared parent cites one document for both ids, so
    # the two rows are the same transcription (twins or a duplicate row),
    # not one row renamed across two sources.
    for parent_id in sorted(shared):
        left_docs = documents.get((parent_id, left_id), set())
        right_docs = documents.get((parent_id, right_id), set())
        if left_docs & right_docs:
            return REFUSE_CD_SAME_DOCUMENT, co_children

    # 2. parent_set: a defensive guard only. The grouping key already holds
    # the parent set and rows with no recorded parent never enter the pool,
    # so this fires only for a malformed row or a direct caller.
    if not shared or left_parents != right_parents:
        return REFUSE_CD_PARENT_SET, co_children

    # 3. year_only: a full year+month+day is the only stated date that can
    # positively agree, so a side without one settles nothing.
    left_date = parse_date((left.get("birth_year") or "").strip())
    right_date = parse_date((right.get("birth_year") or "").strip())
    if (
        left_date is None or right_date is None
        or left_date.month is None or left_date.day is None
        or right_date.month is None or right_date.day is None
    ):
        return REFUSE_CD_YEAR_ONLY, co_children

    # 4. date_mismatch: the two full dates are not the same calendar day.
    if (left_date.year, left_date.month, left_date.day) != (
        right_date.year, right_date.month, right_date.day
    ):
        return REFUSE_CD_DATE_MISMATCH, co_children

    # 5. place_mismatch: both sides state a birth place and the curated
    # place groups do not make them one village.
    left_place = (left.get("birth_place") or "").strip()
    right_place = (right.get("birth_place") or "").strip()
    if left_place and right_place:
        if normalize_place(left_place) != normalize_place(right_place):
            return REFUSE_CD_PLACE_MISMATCH, co_children

    # 6. co_children: a family-sheet row transcribed twice carries the same
    # siblings; fewer than two besides the pair is not that shape.
    if co_children < MIN_CROSS_DOCUMENT_CO_CHILDREN:
        return REFUSE_CD_CO_CHILDREN, co_children

    # 7. direct_edge: the two ids are already joined in the export.
    if pair in direct_pairs:
        return REFUSE_CD_DIRECT_EDGE, co_children

    return CROSS_DOCUMENT_VERDICT_MERGE, co_children


def _cross_document_row_candidates(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
) -> tuple[int, int, dict[str, int], list[CrossDocumentPair]]:
    """(would-merge, candidate pairs, refusal counts, pair details).

    The denominator is every pair of persons carrying the same surname, the
    same non-empty parent set and the same stated birth year, whose canonical
    identity keys differ. Each such pair lands in exactly one bucket -- the
    would-merge count or one refusal reason -- so the counts always
    reconcile and a zero is explained. See the module docstring's counter 13
    for the predicate and the refusal vocabulary.
    """
    parents = _parents_by_child(relationship_rows)
    documents = _documents_by_parent_child(relationship_rows)
    direct_pairs = _direct_pairs(relationship_rows)
    children_by_parent: dict[str, set[str]] = defaultdict(set)
    for child_id, parent_ids in parents.items():
        for parent_id in parent_ids:
            children_by_parent[parent_id].add(child_id)

    groups: dict[
        tuple[str, frozenset[str], tuple[str, str]], list[tuple[dict[str, str], tuple[str, str]]]
    ] = defaultdict(list)
    for row in people_rows:
        person_id = row.get("id", "")
        if not person_id:
            continue
        surname = (row.get("surname") or "").strip()
        # A blank or placeholder surname is not an identity (the parser's own
        # rule), and a family-sheet row requires stated parents: a person with
        # none has no family row that could be shared across documents.
        if not surname or surname.casefold() in _NOT_A_NAME:
            continue
        parent_set = frozenset(parents.get(person_id, ()))
        if not parent_set:
            continue
        key = _plain_identity_key(row)
        if key is None:
            continue
        date_key = _cross_document_date_key((row.get("birth_year") or "").strip())
        groups[(surname.casefold(), parent_set, date_key)].append((row, key))

    refusals: Counter[str] = Counter()
    details: list[CrossDocumentPair] = []
    pairs_total = 0
    would_merge = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        ordered = sorted(members, key=lambda member: member[0].get("id", ""))
        for index, (left, left_key) in enumerate(ordered):
            for right, right_key in ordered[index + 1:]:
                if left_key == right_key:
                    # One canonical name is counter 7's fragment shape, not a
                    # cross-document rename.
                    continue
                pairs_total += 1
                verdict, co_children = _classify_cross_document_pair(
                    left, right, parents, documents, children_by_parent, direct_pairs,
                )
                if verdict == CROSS_DOCUMENT_VERDICT_MERGE:
                    would_merge += 1
                else:
                    refusals[verdict] += 1
                details.append(
                    CrossDocumentPair(
                        left_id=left.get("id", ""),
                        right_id=right.get("id", ""),
                        left_given=(left.get("given_name") or "").strip(),
                        right_given=(right.get("given_name") or "").strip(),
                        surname=(left.get("surname") or "").strip(),
                        birth_date=(left.get("birth_year") or "").strip(),
                        right_birth_date=(right.get("birth_year") or "").strip(),
                        co_children=co_children,
                        verdict=verdict,
                    )
                )
    # Deterministic regardless of the CSVs' row order and of dict insertion
    # order: the listing and the report are byte-identical across runs.
    details.sort(key=lambda pair: (pair.left_id, pair.right_id))
    return would_merge, pairs_total, dict(refusals), details


# ---------------------------------------------------------------------------
# Child-list row fact shape (M063/S01). A birth fact whose evidence row lists
# siblings with an empty surname cell lands on a spouse identity; the census
# measures that shape so the extraction-time guard has a before/after number.
# ---------------------------------------------------------------------------


# A child-list row is comma-separated (and, on a wrapped row, newline- or
# semicolon-separated) name cells. Splitting on all three keeps the detector
# independent of the exact separator the transcription used.
_CHILD_LIST_SEPARATOR_RE = re.compile(r"[,;\n]+")


def _looks_like_name_token(token: str) -> bool:
    """True when a cell begins with a word that can be a personal name.

    The first word must be letters (plus the hyphen or apostrophe a name
    carries), at least two characters, with no digit -- so a date, a film
    number or a ``keyword:`` label is not a name. Only the first word is
    inspected: a name cell may carry a trailing date and place.
    """
    words = token.strip().split()
    if not words:
        return False
    first = words[0]
    if len(first) < 2 or any(character.isdigit() for character in first):
        return False
    return all(character.isalpha() or character in "-'" for character in first)


def _is_bare_child_list_evidence(evidence: str) -> bool:
    """True only for a bare child-list row: an empty surname cell followed by
    two or more name-like tokens (sibling context).

    The empty surname cell is a leading comma -- the row's first column is
    blank, so the text starts with the separator. This detector exists
    because ``_evidence_name_cell`` cannot supply the signal: it answers None
    both for an empty-surname row and for a block snippet, and this counter
    must tell those two apart (a block snippet does not start with a comma).
    A single name after the comma is one child, not a sibling list, and is
    likewise excluded. Deterministic and name-free: the names are never
    rendered.
    """
    text = (evidence or "").strip()
    if not text.startswith(","):
        return False
    segments = [
        segment
        for segment in _CHILD_LIST_SEPARATOR_RE.split(text[1:])
        if segment.strip()
    ]
    return sum(1 for segment in segments if _looks_like_name_token(segment)) >= 2


def _childlist_row_fact_on_spouse_identity(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
    fact_evidence: dict[tuple[str, str], str] | None = None,
    marriage_records: list[dict[str, str]] | None = None,
) -> tuple[int, dict[str, int], list[tuple[str, str]]]:
    """Bare child-list-row birth facts fused onto a recorded spouse identity.

    Returns (count, refusal counts, candidate ``(person id, "birth_year")``
    pairs). The population is every ``(person_id, "birth_year")`` entry in
    the review index -- the only source carrying per-field evidence text -- so
    a run without an index reports zero (the CSV export states the fact value
    but not which row produced it). Each entry lands in exactly one bucket,
    in the documented precedence order, so the count plus the refusal counts
    equal the population and a zero is explained. See the module docstring's
    counter 14 for the predicate and the refusal vocabulary.
    """
    refusals: Counter[str] = Counter()
    candidates: list[tuple[str, str]] = []
    if not fact_evidence:
        return 0, {}, []

    people_by_id = {row.get("id", ""): row for row in people_rows if row.get("id")}
    birth_year: dict[str, int] = {}
    for row in people_rows:
        person_id = row.get("id", "")
        match = _YEAR_RE.search(row.get("birth_year", "") or "")
        if person_id and match:
            birth_year[person_id] = int(match.group(1))

    # Dated child births: a parent-child row whose child states a birth year.
    child_years: dict[str, list[int]] = defaultdict(list)
    for row in relationship_rows:
        if row.get("relation_type") != "parent-child":
            continue
        parent_id = row.get("person_a_id", "")
        child_id = row.get("person_b_id", "")
        if not parent_id or not child_id:
            continue
        stated = birth_year.get(child_id)
        if stated is not None:
            child_years[parent_id].append(stated)

    spouses = _spouse_partners(relationship_rows)
    marriages, _ = _spouse_records(marriage_records or [])

    for (person_id, field_name), text in sorted(fact_evidence.items()):
        if field_name != "birth_year":
            continue
        if person_id not in people_by_id:
            continue
        if _evidence_name_cell(text) is not None:
            refusals[REFUSE_CL_NAMES_A_PERSON] += 1
            continue
        if not _is_bare_child_list_evidence(text):
            refusals[REFUSE_CL_NOT_A_CHILD_LIST] += 1
            continue
        if not spouses.get(person_id):
            refusals[REFUSE_CL_NO_SPOUSE_EDGE] += 1
            continue
        dated_children = child_years.get(person_id, [])
        dated_marriages = [
            year for _, year in marriages.get(person_id, []) if year is not None
        ]
        if not dated_children and not dated_marriages:
            refusals[REFUSE_CL_NO_DATED_EVENT] += 1
            continue
        claimed_year = birth_year.get(person_id)
        contradicts = claimed_year is not None and (
            any(
                child_year - claimed_year < _MIN_PARENT_CHILD_GAP_YEARS
                for child_year in dated_children
            )
            or any(
                marriage_year < claimed_year
                for marriage_year in dated_marriages
            )
        )
        if not contradicts:
            refusals[REFUSE_CL_DATE_AGREES] += 1
            continue
        candidates.append((person_id, "birth_year"))
    return len(candidates), dict(refusals), candidates


# ---------------------------------------------------------------------------
# Surname-context harvest (M063/S01). The person ``surnames`` accumulator
# takes family names from page neighbours; this counts the ones that are
# neither the person's own name cell nor a recorded marriage partner's
# surname, so the extraction-time guard has a before/after number.
# ---------------------------------------------------------------------------


def _surname_context_harvest(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
) -> tuple[int, dict[str, int], list[tuple[str, str]]]:
    """Surnames harvested from page context rather than the person's own row.

    Returns (count, refusal counts, candidate ``(person id, surname)``
    pairs). The population is every non-empty ``other_surnames`` entry; the
    primary ``surname`` column is the own cell and is never in the
    population. Each entry lands in exactly one bucket, in the documented
    precedence order, so the count plus the refusal counts equal the
    population. The classification never renders a name; the candidate list
    is for the tests and a future listing, never the default report. See
    the module docstring's counter 15 for the predicate.
    """
    refusals: Counter[str] = Counter()
    candidates: list[tuple[str, str]] = []
    people_by_id = {row.get("id", ""): row for row in people_rows if row.get("id")}
    spouses = _spouse_partners(relationship_rows)

    for row in sorted(people_rows, key=lambda item: item.get("id", "")):
        person_id = row.get("id", "")
        if not person_id:
            continue
        own_surname = _fold_umlaut_surname(
            (row.get("surname") or "").strip().casefold()
        )
        spouse_surnames = {
            (people_by_id[partner].get("surname") or "").strip().casefold()
            for partner in spouses.get(person_id, ())
            if partner in people_by_id
        }
        spouse_surnames.discard("")
        # The CSV writer joins the accumulator with "; "; split on the bare
        # separator and strip so a hand-written export is read the same way.
        for entry in (row.get("other_surnames") or "").split(";"):
            surname = entry.strip()
            if not surname:
                continue
            if _fold_umlaut_surname(surname.casefold()) == own_surname:
                refusals[REFUSE_SH_OWN_CELL] += 1
                continue
            if surname.casefold() in spouse_surnames:
                refusals[REFUSE_SH_SPOUSE_SURNAME] += 1
                continue
            candidates.append((person_id, surname))
    return len(candidates), dict(refusals), candidates


# ---------------------------------------------------------------------------
# Hollow same-name duplicate counter (M064/S01). A hollow node is SOURCE-LESS:
# its ``sources`` cell is empty while it still states a birth year. This counts
# the same-named duplicate pairs with exactly one hollow side, so the rejoin
# predicate (S02) and the source-less mint guard (S03) have a before/after
# number.
# ---------------------------------------------------------------------------


def _stated_death(row: dict[str, str]) -> tuple[int | None, str, str]:
    """(stated death year, normalized death place, casefolded death context).

    The place goes through the curated ``normalize_place`` table for the same
    reason counter 13 uses it: two house spellings of one village are one
    village, and a measuring instrument must not read a spelling difference as
    a borrowed fact. An absent place normalizes to the empty string.
    """
    match = _YEAR_RE.search(row.get("death_year", "") or "")
    return (
        int(match.group(1)) if match else None,
        normalize_place((row.get("death_place") or "").strip()),
        (row.get("death_context") or "").strip().casefold(),
    )


def _is_source_less(row: dict[str, str]) -> bool:
    """True when the person's ``sources`` cell names no document url.

    This is the census's definition of *hollow*: the CSV's ``sources`` column
    is the flat list of documents that produced the node, so an empty cell
    means nothing in the export evidences any fact the node states. It is
    deliberately NOT the graph's ``_has_no_vital_facts`` -- a hollow twin here
    still states a birth year (that is the whole shape).
    """
    return not (row.get("sources") or "").strip()


def _hollow_states_a_foreign_death(
    hollow: dict[str, str], keeper: dict[str, str]
) -> bool:
    """True when the source-less twin states a death datum its sourced keeper
    does not positively agree with -- a borrowed/foreign death.

    A datum the keeper simply does not state is not agreement: absence of
    evidence cannot confirm a fact, which is exactly how a death from a
    different family lands on the hollow node. Agreement is exact (the same
    stated year, the same normalized place, the same context text), never a
    tolerance."""
    hollow_year, hollow_place, hollow_context = _stated_death(hollow)
    keeper_year, keeper_place, keeper_context = _stated_death(keeper)
    if hollow_year is not None and hollow_year != keeper_year:
        return True
    if hollow_place and hollow_place != keeper_place:
        return True
    if hollow_context and hollow_context != keeper_context:
        return True
    return False


def _hollow_duplicate_pairs(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
) -> tuple[int, int, int, dict[str, int], list[tuple[str, str]]]:
    """Clean / contaminated / ambiguous hollow same-name duplicate pairs.

    Returns ``(clean, contaminated, ambiguous, refusals, candidate id pairs)``.
    The population is every pair of distinct ids sharing BOTH the census
    identity key and an EXACT stated birth year; each pair lands in exactly one
    bucket, in the documented precedence order, so the three counts plus the
    refusals always equal the pair population. Name-free and deterministic:
    groups are iterated in sorted key order and members in id order, so no
    dict/set iteration order reaches the output. The id pairs are kept for the
    tests and a future listing, never the default report.
    """
    refusals: Counter[str] = Counter()
    candidates: list[tuple[str, str]] = []
    clean = contaminated = ambiguous = 0
    direct_pairs = _direct_pairs(relationship_rows)

    groups: dict[tuple[str, str, int], list[dict[str, str]]] = defaultdict(list)
    for row in people_rows:
        if not row.get("id"):
            continue
        key = _census_identity_key(row)
        if key is None:
            continue
        stated_year, _ = _stated_birth(row)
        if stated_year is None:
            continue
        groups[(key[0], key[1], stated_year)].append(row)

    for group_key in sorted(groups):
        members = sorted(groups[group_key], key=lambda item: item.get("id", ""))
        for index, left in enumerate(members):
            for right in members[index + 1:]:
                left_id = left.get("id", "")
                right_id = right.get("id", "")
                left_stable = (left.get("stable_id") or "").strip()
                right_stable = (right.get("stable_id") or "").strip()
                if left_stable and left_stable == right_stable:
                    refusals[REFUSE_STABLE_ID_EQUAL] += 1
                    continue
                if tuple(sorted((left_id, right_id))) in direct_pairs:
                    refusals[REFUSE_DIRECT_EDGE] += 1
                    continue
                left_hollow = _is_source_less(left)
                right_hollow = _is_source_less(right)
                if left_hollow and right_hollow:
                    refusals[REFUSE_HD_BOTH_SOURCE_LESS] += 1
                    continue
                if not left_hollow and not right_hollow:
                    ambiguous += 1
                    continue
                hollow, keeper = (left, right) if left_hollow else (right, left)
                if _hollow_states_a_foreign_death(hollow, keeper):
                    contaminated += 1
                    continue
                clean += 1
                candidates.append(tuple(sorted((left_id, right_id))))
    return clean, contaminated, ambiguous, dict(refusals), candidates


# ---------------------------------------------------------------------------
# Father/son spouse collision counter (M069/S01). Two same-surname grooms who
# are ancestor and descendant, married within one year, are one marriage
# register event whose groom resolved to the wrong generation (the father
# instead of the son). This counter measures that shape over an export so the
# withhold guard (M069/S02) has a before/after number and a measured precision,
# never a name-similarity guess (INV-02).
# ---------------------------------------------------------------------------


def _marriage_years_by_partner(
    marriage_records: list[dict[str, str]] | None,
) -> dict[str, dict[str, int | None]]:
    """person id -> {partner id: stated marriage year} from one index read.

    ``_spouse_records`` is the single reader of the review index's marriages
    block (the CSV export carries no marriage columns), so this helper only
    re-shapes it per subject. A repeated partner row is ONE marriage -- the
    duplicate-row defect is counter 4 -- so the first stated year wins and an
    undated duplicate never erases a dated one. A yearless record keeps
    ``None``: recorded but undated is a refusal reason, not an absence of a
    marriage.
    """
    by_person, _ = _spouse_records(marriage_records or [])
    years_by_person: dict[str, dict[str, int | None]] = {}
    for person_id, records in by_person.items():
        partners: dict[str, int | None] = {}
        for partner_id, year in records:
            if partner_id not in partners:
                partners[partner_id] = year
            elif partners[partner_id] is None and year is not None:
                partners[partner_id] = year
        years_by_person[person_id] = partners
    return years_by_person


def _ancestor_ids(
    person_id: str,
    parents: dict[str, set[str]],
    memo: dict[str, frozenset[str]],
) -> frozenset[str]:
    """Every recorded ancestor of ``person_id``, memoised per census run.

    An iterative walk with a ``seen`` set, not recursion: the parent-child
    map can hold a cycle (a withheld edge still reaches an import), and a
    measuring instrument must not hang on a malformed corpus. The memo makes
    the walk linear in edges over the whole census instead of per pair.
    """
    cached = memo.get(person_id)
    if cached is not None:
        return cached
    seen: set[str] = set()
    stack = [person_id]
    while stack:
        current = stack.pop()
        for parent_id in parents.get(current, ()):
            if parent_id in seen:
                continue
            seen.add(parent_id)
            stack.append(parent_id)
    memo[person_id] = frozenset(seen)
    return memo[person_id]


def _are_ancestor_descendant(
    left_id: str,
    right_id: str,
    parents: dict[str, set[str]],
    memo: dict[str, frozenset[str]],
) -> bool:
    """True when one id is a recorded ancestor of the other.

    Structural, not name-based: the milestone's only disambiguating signal is
    that the two grooms stand in different generations of one family."""
    return (
        left_id in _ancestor_ids(right_id, parents, memo)
        or right_id in _ancestor_ids(left_id, parents, memo)
    )


def _father_son_spouse_collisions(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
    marriage_records: list[dict[str, str]] | None = None,
) -> tuple[int, int, dict[str, int], list[str]]:
    """(would-withhold, population, refusal counts, would-withhold subject ids).

    The population is every person with two or more recorded marriages (two
    or more distinct partners). Each such person lands in exactly one bucket,
    in this fixed precedence order, so the counts always reconcile:

    * ``would_withhold`` -- some pair of their partners (a) carries one usable
      shared surname, (b) is ancestor/descendant of the other, and (c) has two
      stated marriage years at most ``_MAX_FATHER_SON_YEAR_DELTA`` apart. One
      marriage register event whose groom resolved to the wrong generation.
    * ``missing_year`` -- such a same-surname ancestor/descendant pair exists
      but one of its two marriage years is absent: the shape is there and the
      date that would decide it is not.
    * ``serial_remarriage`` -- same-surname ancestor/descendant grooms whose
      marriage years are further apart than the window: a legitimate second
      marriage into the same family, not one event recorded twice.
    * ``not_ancestor_related`` -- same-surname partners with no recorded
      ancestor/descendant relation, so no generation collision is observable.
    * ``different_surname`` -- no pair of their partners shares one usable
      surname (a differing surname, a blank/placeholder cell, or a partner id
      with no person row: nothing to compare, so no collision is observable).

    Same surname is compared casefolded through ``_fold_umlaut_surname`` -- the
    census's documented ``ue`` -> ``u`` widening -- and the fold never decides
    a count on its own: the structural ancestor/descendant gate and the year
    window decide every would-withhold. Output is name-free; the subject ids
    stay internal for the tests and a future listing.
    """
    refusals: Counter[str] = Counter()
    subjects: list[str] = []
    people_by_id = {row.get("id", ""): row for row in people_rows if row.get("id", "")}
    surnames = {
        person_id: _fold_umlaut_surname(_canonical_name(row)[1])
        for person_id, row in people_by_id.items()
    }
    parents = _parents_by_child(relationship_rows)
    years_by_person = _marriage_years_by_partner(marriage_records)
    ancestor_memo: dict[str, frozenset[str]] = {}

    population = 0
    for person_id in sorted(years_by_person):
        partners = years_by_person[person_id]
        if len(partners) < 2:
            continue
        population += 1
        partner_ids = sorted(partners)
        withheld = False
        shared_surname_pair = False
        ancestor_pair_missing_year = False
        ancestor_pair_serial = False
        for index, left_id in enumerate(partner_ids):
            for right_id in partner_ids[index + 1:]:
                left_surname = surnames.get(left_id, "")
                right_surname = surnames.get(right_id, "")
                if not left_surname or left_surname != right_surname:
                    continue
                shared_surname_pair = True
                if not _are_ancestor_descendant(
                    left_id, right_id, parents, ancestor_memo
                ):
                    continue
                left_year = partners[left_id]
                right_year = partners[right_id]
                if left_year is None or right_year is None:
                    ancestor_pair_missing_year = True
                    continue
                if abs(left_year - right_year) <= _MAX_FATHER_SON_YEAR_DELTA:
                    withheld = True
                else:
                    ancestor_pair_serial = True
        if withheld:
            subjects.append(person_id)
        elif ancestor_pair_missing_year:
            refusals[REFUSE_FS_MISSING_YEAR] += 1
        elif ancestor_pair_serial:
            refusals[REFUSE_FS_SERIAL_REMARRIAGE] += 1
        elif shared_surname_pair:
            refusals[REFUSE_FS_NOT_ANCESTOR_RELATED] += 1
        else:
            refusals[REFUSE_FS_DIFFERENT_SURNAME] += 1

    return len(subjects), population, dict(refusals), subjects


# ---------------------------------------------------------------------------
# Death-fact attribution counter (M069/S01). A death fact whose own evidence
# row states a birth date contradicting the carrying node's birth is the
# P2277/P2332 shape: the death of one same-named person landed on another
# after a name-only split. Measurement only -- the withhold fix is a sibling
# finding, outside M069's scope.
# ---------------------------------------------------------------------------


def _evidence_birth_year(evidence: str) -> int | None:
    """The birth year an evidence row states, or None when it states none.

    The first 3-4 digit year in the row that is NOT attached to a death
    marker is the stated birth: a family-sheet row writes the birth date
    before the ``d. <death date>`` clause, so masking the death-labeled year
    leaves the birth. A row that carries only a death date therefore yields
    None instead of misreading the death year as a birth. Name-free and
    deterministic: the text is never rendered, only its years are read.
    """
    text = evidence or ""
    death_year_starts: set[int] = set()
    for marker in _DEATH_MARKER_RE.finditer(text):
        window = text[marker.end(): marker.end() + _DEATH_DATE_WINDOW]
        year = _YEAR_RE.search(window)
        if year is not None:
            death_year_starts.add(marker.end() + year.start())
    for year in _YEAR_RE.finditer(text):
        if year.start() in death_year_starts:
            continue
        return int(year.group(1))
    return None


def _death_fact_birth_mismatch(
    people_rows: list[dict[str, str]],
    fact_evidence: dict[tuple[str, str], str] | None = None,
) -> tuple[int, dict[str, int], tuple[tuple[str, str], ...]]:
    """(mismatch count, refusal counts, mismatching (person, field) entries).

    The population is every person carrying at least one ``death_year`` or
    ``death_place`` entry in the review index's per-field evidence map. Both
    fields normally cite one evidence row, so the person is the unit: one
    contaminated row counts once however many death fields restate it. Each
    person lands in exactly one bucket, in the documented precedence order,
    so the count plus the refusals equals the population and a zero is
    explained. Without an index (or with no death-fact entry) the counter
    reports zero and no refusal -- the CSV export keeps the value but not the
    row that produced it. Name-free and deterministic: the evidence text, the
    names in it and the input path are never rendered.
    """
    refusals: Counter[str] = Counter()
    entries: list[tuple[str, str]] = []
    if not fact_evidence:
        return 0, {}, ()

    people_by_id = {row.get("id", ""): row for row in people_rows if row.get("id")}
    death_texts: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for (person_id, field_name), text in sorted(fact_evidence.items()):
        if field_name not in _DEATH_FACT_FIELDS:
            continue
        if person_id not in people_by_id:
            continue
        death_texts[person_id][(text or "").strip()].append(field_name)

    mismatches = 0
    for person_id in sorted(death_texts):
        node_year, _ = _stated_birth(people_by_id[person_id])
        texts = death_texts[person_id]
        non_empty = {text: fields for text, fields in texts.items() if text}
        if not non_empty:
            refusals[REFUSE_DF_NO_EVIDENCE] += 1
            continue
        dated = {
            text: year
            for text in non_empty
            if (year := _evidence_birth_year(text)) is not None
        }
        if not dated:
            refusals[REFUSE_DF_NO_BIRTH_DATE] += 1
            continue
        if node_year is None:
            refusals[REFUSE_DF_NO_NODE_BIRTH] += 1
            continue
        conflicting = sorted(text for text, year in dated.items() if year != node_year)
        if not conflicting:
            refusals[REFUSE_DF_BIRTH_AGREES] += 1
            continue
        mismatches += 1
        for text in conflicting:
            for field_name in sorted(texts[text]):
                entries.append((person_id, field_name))

    return mismatches, dict(refusals), tuple(sorted(entries))


# ---------------------------------------------------------------------------
# Register parent-pair scatter counter (M091/S01, module docstring counter 19).
# A register row states one child and one couple. When the same child is
# exported twice under one content stable id and the record's couple is split
# across the two nodes -- one carrying only the register father edge, the other
# only the register mother edge, both from the same document -- the couple has
# scattered. This counts that shape so S02/S03 have a before/after number, with
# no name similarity, age heuristic or network (INV-02).
# ---------------------------------------------------------------------------


def _parent_child_edges_by_child(
    relationship_rows: list[dict[str, str]],
) -> dict[str, list[tuple[str, str]]]:
    """child id -> [(parent id, document_url)] for every parent-child row.

    ``_parents_by_child`` drops the evidence url, which is the one datum the
    scatter test needs to prove the two complementary edges came from ONE
    register record. An empty url stays an empty string here; the classifier
    refuses it rather than treating two unknowns as a match.
    """
    edges: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for row in relationship_rows:
        if row.get("relation_type") != "parent-child":
            continue
        parent_id = row.get("person_a_id", "")
        child_id = row.get("person_b_id", "")
        if parent_id and child_id:
            edges[child_id].append((parent_id, row.get("document_url", "") or ""))
    return edges


def _parent_pair_cells(row: dict[str, str]) -> tuple[bool, bool]:
    """(states a father cell, states a mother cell) for one exported person.

    The people CSV's parent cells are confidence-gated *names*, so they are
    read as presence flags only -- never compared to a person or printed.
    """
    return (
        bool((row.get("father") or "").strip()),
        bool((row.get("mother") or "").strip()),
    )


def _stable_id_digest(stable_id: str) -> str:
    """A short, deterministic digest of one content stable id (INV-05).

    The digest is what the report and the recorded reproduction carry: it
    binds a later replay's pair without printing the stable id (itself a
    content id over the name and vital data), a P<n> handle, a name, a place
    or a document url.
    """
    return hashlib.sha1(stable_id.encode("utf-8")).hexdigest()[:_SCATTER_DIGEST_CHARS]


def _parent_pair_scatter_bucket(
    left: dict[str, str],
    right: dict[str, str],
    edges_by_child: dict[str, list[tuple[str, str]]],
    direct_pairs: set[tuple[str, str]],
) -> str | None:
    """The refusal bucket for one candidate pair, or None when it counts.

    Each pair lands in exactly one bucket in this fixed precedence order:

    * ``direct_edge`` -- the two ids are already joined by an edge, so the
      split is not an export shape to repair (the counter-7/16 refusal);
    * ``both_parents_one_node`` -- both nodes state a father AND a mother
      cell: the couple sits on each node, not distributed across them;
    * ``non_complementary`` -- the pair is not exactly one father-only node
      plus one mother-only node, or a stated single parent cell has no
      parent-child edge at all (a stated cell with no edge is not the
      evidenced complementary shape);
    * ``different_document`` -- both edges exist but state no url, or their
      urls do not intersect: the complementary edges are not one record.

    The counted shape is the remainder: complementary single parent cells
    whose parent-child edges share a non-empty ``document_url`` -- the
    record's own couple distributed across two same-identity nodes.
    """
    left_id = left.get("id", "")
    right_id = right.get("id", "")
    if tuple(sorted((left_id, right_id))) in direct_pairs:
        return REFUSE_DIRECT_EDGE

    left_father, left_mother = _parent_pair_cells(left)
    right_father, right_mother = _parent_pair_cells(right)
    if left_father and left_mother and right_father and right_mother:
        return REFUSE_PPS_BOTH_PARENTS_ONE_NODE

    left_father_only = left_father and not left_mother
    left_mother_only = left_mother and not left_father
    right_father_only = right_father and not right_mother
    right_mother_only = right_mother and not right_father
    complementary = (left_father_only and right_mother_only) or (
        left_mother_only and right_father_only
    )
    if not complementary:
        return REFUSE_PPS_NON_COMPLEMENTARY

    father_side, mother_side = (
        (left, right) if left_father_only else (right, left)
    )
    father_urls = {
        url.strip()
        for _parent_id, url in edges_by_child.get(father_side.get("id", ""), [])
        if url.strip()
    }
    mother_urls = {
        url.strip()
        for _parent_id, url in edges_by_child.get(mother_side.get("id", ""), [])
        if url.strip()
    }
    if not father_urls or not mother_urls:
        return REFUSE_PPS_NON_COMPLEMENTARY
    if not (father_urls & mother_urls):
        return REFUSE_PPS_DIFFERENT_DOCUMENT
    return None


def _parent_pair_document_class(
    left: dict[str, str],
    right: dict[str, str],
    edges_by_child: dict[str, list[tuple[str, str]]],
    document_text: Callable[[str], str | None] | None,
) -> str:
    """Counter 20's class for one counted pair's shared document.

    Reads the pair's shared document text through ``document_text`` and asks
    the register parser itself whether that document yields rows at all. Only
    ``register_table`` is register-backed -- a document the parser reads a
    Father+Mother header AND at least one row from, the precondition for a
    register parent-cell fact to exist. The helper never returns text, a url
    or a name: only one of the fixed class strings (INV-05).
    """
    if document_text is None:
        return DOCUMENT_CLASS_NO_DOCUMENT_STORE
    left_father, left_mother = _parent_pair_cells(left)
    right_father, right_mother = _parent_pair_cells(right)
    if left_father and not left_mother:
        father_side, mother_side = left, right
    elif right_father and not right_mother:
        father_side, mother_side = right, left
    else:
        # Not the complementary shape; the caller only classifies counted
        # pairs, so this is unreachable in practice and stays honest anyway.
        father_side, mother_side = left, right
    father_urls = {
        url.strip()
        for _parent_id, url in edges_by_child.get(father_side.get("id", ""), [])
        if url.strip()
    }
    mother_urls = {
        url.strip()
        for _parent_id, url in edges_by_child.get(mother_side.get("id", ""), [])
        if url.strip()
    }
    shared = sorted(father_urls & mother_urls)
    text = document_text(shared[0]) if shared else None
    if not text:
        return DOCUMENT_CLASS_DOCUMENT_ABSENT
    # Lazy import: the census keeps its package surface minimal, and the
    # register parser is only needed when a documents store is supplied.
    from odessa_tool import registers

    # The crawl's own class detector (D053), not a header scan: REG-P packs
    # both parents into one column and carries no Father+Mother header, so a
    # header-based test would report a false "not a register".
    if not registers.is_columnar_register(text):
        return DOCUMENT_CLASS_NO_REGISTER_TABLE
    # All three register layouts the crawl reads: REG-FM (Father/Mother
    # columns), MARR (marriage rows) and REG-P (one packed Parents column).
    # Testing REG-FM's row parser alone would call every REG-P document a
    # header-less non-register.
    if not (
        registers._parse_rows(text)
        or registers._parse_marr_rows(text)
        or registers._parse_reg_p_rows(text)
    ):
        return DOCUMENT_CLASS_REGISTER_TABLE_NO_ROWS
    return DOCUMENT_CLASS_REGISTER_TABLE


def _parent_pair_scatter_pairs(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
    document_text: Callable[[str], str | None] | None = None,
) -> tuple[
    int, int, dict[str, int], tuple[str, ...], int, dict[str, int]
]:
    """(counted, population, refusals, digests, register-backed, classes).

    The first four values are counter 19 exactly as it has always been
    measured. The last two are counter 20's split: the number of counted
    pairs whose shared document the register parser reads a row from, and the
    document-class histogram that explains it (see the module docstring).
    ``document_text`` maps a document url to its stored text; ``None`` means
    the export carries no documents store, so nothing can be classified and
    every counted pair lands in ``no-document-store``.

    The population is every unordered pair of distinct exported ids that (a)
    shares one non-empty content stable id -- ``stable_id``, the D150
    cross-crawl identity -- or, when the ``stable_id`` cell is empty (an
    export older than D150, or a row that never carried the column), shares
    one canonical name key; and (b) states at least one parent cell on at
    least one side. The parent-cell gate keeps the population on the
    scatter's surface: a same-identity pair with no parent cells has no
    couple to distribute and is counter 16's shape, not this one.

    An empty ``stable_id`` pair is refused as ``stable_id_empty``: the
    milestone's identity is the shared content id, so a pair without one is
    unmeasurable even when the name key matches. Every other pair is
    classified by :func:`_parent_pair_scatter_bucket`.

    So the counted pairs plus the refusals always equal the printed
    population and a zero is explained. The digests are the sorted, unique
    :func:`_stable_id_digest` values of counted pairs' shared stable ids --
    never a stable id, id, name, place, url or document text (INV-05), and
    deterministic because groups, members and digests are all sorted.
    """
    refusals: Counter[str] = Counter()
    counted = 0
    population = 0
    digests: set[str] = set()
    register_backed = 0
    document_classes: Counter[str] = Counter()
    direct_pairs = _direct_pairs(relationship_rows)
    edges_by_child = _parent_child_edges_by_child(relationship_rows)

    by_stable: dict[str, list[dict[str, str]]] = defaultdict(list)
    empty_by_name: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in people_rows:
        if not row.get("id"):
            continue
        father, mother = _parent_pair_cells(row)
        if not father and not mother:
            continue
        stable_id = (row.get("stable_id") or "").strip()
        if stable_id:
            by_stable[stable_id].append(row)
            continue
        key = _census_identity_key(row)
        if key is not None:
            empty_by_name[key].append(row)

    for stable_id in sorted(by_stable):
        members = sorted(by_stable[stable_id], key=lambda item: item.get("id", ""))
        for index, left in enumerate(members):
            for right in members[index + 1:]:
                population += 1
                bucket = _parent_pair_scatter_bucket(
                    left, right, edges_by_child, direct_pairs
                )
                if bucket is None:
                    counted += 1
                    digests.add(_stable_id_digest(stable_id))
                    document_class = _parent_pair_document_class(
                        left, right, edges_by_child, document_text
                    )
                    document_classes[document_class] += 1
                    if document_class == DOCUMENT_CLASS_REGISTER_TABLE:
                        register_backed += 1
                else:
                    refusals[bucket] += 1

    # An export without content ids cannot establish the shared-identity
    # population; same-named pairs are still counted as refusals so the
    # report explains the missing measurement instead of printing a silent
    # zero.
    for key in sorted(empty_by_name):
        members = sorted(empty_by_name[key], key=lambda item: item.get("id", ""))
        for index, left in enumerate(members):
            for right in members[index + 1:]:
                population += 1
                refusals[REFUSE_PPS_STABLE_ID_EMPTY] += 1

    return (
        counted,
        population,
        dict(refusals),
        tuple(sorted(digests)),
        register_backed,
        dict(document_classes),
    )


def census(
    people_rows: list[dict[str, str]],
    relationship_rows: list[dict[str, str]],
    malformed_people_rows: int = 0,
    malformed_relationship_rows: int = 0,
    log_text: str | None = None,
    fact_evidence: dict[tuple[str, str], str] | None = None,
    review_warnings: dict[str, list[str]] | None = None,
    marriage_records: list[dict[str, str]] | None = None,
    document_text: Callable[[str], str | None] | None = None,
) -> Census:
    parents = _parents_by_child(relationship_rows)
    sibling_pairs = _sibling_pairs(relationship_rows)
    without_shared_parent = sum(
        1
        for a, b in sibling_pairs
        if parents.get(a)
        and parents.get(b)
        and parents[a].isdisjoint(parents[b])
    )
    collisions, collision_nodes, identical = _name_birth_collisions(people_rows, parents)
    extra_rows, duplicated_pairs = _duplicate_relationship_rows(relationship_rows)
    too_many_parents = sum(1 for members in parents.values() if len(members) > 2)
    placeholder_surnames = sum(
        1
        for row in people_rows
        if not row.get("surname", "").strip()
        or row.get("surname", "").strip().casefold() in _NOT_A_NAME
    )
    digits_in_given = sum(
        1 for row in people_rows if any(ch.isdigit() for ch in row.get("given_name", ""))
    )
    third_parent_rejections = None
    if log_text is not None:
        third_parent_rejections = sum(
            1 for line in log_text.splitlines() if _THIRD_PARENT_RE.search(line)
        )
    impossible_gap = _impossible_parent_child_gaps(people_rows, relationship_rows)
    direct_pairs = _direct_pairs(relationship_rows)
    split_count, split_refusals, split_pairs = _same_name_split_fragments(
        people_rows, parents, direct_pairs
    )
    borrowed_count, borrowed_fields, borrowed_refusals, borrowed_entries = _borrowed_facts(
        people_rows, relationship_rows, fact_evidence
    )
    conflict_count, conflict_refusals, conflict_pairs = _spouse_endpoint_conflicts(
        people_rows, relationship_rows
    )
    isolated_count, isolated_refusals, isolated_ids = _isolated_parent_cell_children(
        people_rows, parents, review_warnings=review_warnings,
        spouses=_spouse_partners(relationship_rows),
    )
    reattach_count, reattach_refusals, reattach_pairs = _death_before_family_reattachment(
        people_rows, relationship_rows, marriage_records,
    )
    union_split_count, union_population, union_refusals, union_ids = (
        _concurrent_union_fathers(people_rows, relationship_rows)
    )
    (
        cross_document_count,
        cross_document_pairs_total,
        cross_document_refusals,
        cross_document_details,
    ) = _cross_document_row_candidates(people_rows, relationship_rows)
    (
        childlist_count,
        childlist_refusals,
        childlist_entries,
    ) = _childlist_row_fact_on_spouse_identity(
        people_rows, relationship_rows, fact_evidence, marriage_records,
    )
    (
        surname_harvest_count,
        surname_harvest_refusals,
        surname_harvest_entries,
    ) = _surname_context_harvest(people_rows, relationship_rows)
    (
        hollow_clean,
        hollow_contaminated,
        hollow_ambiguous,
        hollow_refusals,
        hollow_entries,
    ) = _hollow_duplicate_pairs(people_rows, relationship_rows)
    (
        father_son_count,
        father_son_population,
        father_son_refusals,
        father_son_subjects,
    ) = _father_son_spouse_collisions(
        people_rows, relationship_rows, marriage_records,
    )
    (
        death_mismatch_count,
        death_mismatch_refusals,
        death_mismatch_entries,
    ) = _death_fact_birth_mismatch(people_rows, fact_evidence)
    (
        scatter_count,
        scatter_population,
        scatter_refusals,
        scatter_digests,
        scatter_register_pairs,
        scatter_document_classes,
    ) = _parent_pair_scatter_pairs(
        people_rows, relationship_rows, document_text,
    )
    return Census(
        people_rows=len([r for r in people_rows if r.get("id")]),
        relationship_rows=len(
            [
                r
                for r in relationship_rows
                if r.get("person_a_id") and r.get("person_b_id") and r.get("relation_type")
            ]
        ),
        malformed_people_rows=malformed_people_rows,
        malformed_relationship_rows=malformed_relationship_rows,
        sibling_pairs_total=len(sibling_pairs),
        sibling_pairs_without_shared_parent=without_shared_parent,
        name_birth_collisions=collisions,
        name_birth_collision_nodes=collision_nodes,
        identical_parent_set=identical,
        third_parent_rejections=third_parent_rejections,
        duplicate_relationship_extra_rows=extra_rows,
        duplicate_relationship_pairs=duplicated_pairs,
        people_with_more_than_two_parents=too_many_parents,
        placeholder_surnames=placeholder_surnames,
        given_names_with_digits=digits_in_given,
        impossible_parent_child_gap=impossible_gap,
        same_name_split_fragments=split_count,
        same_name_split_refusals=split_refusals,
        borrowed_facts=borrowed_count,
        borrowed_facts_by_field=borrowed_fields,
        borrowed_facts_refusals=borrowed_refusals,
        spouse_endpoint_conflict=conflict_count,
        spouse_endpoint_refusals=conflict_refusals,
        isolated_parent_cell_children=isolated_count,
        isolated_parent_cell_refusals=isolated_refusals,
        death_before_family_reattachment=reattach_count,
        death_before_family_refusals=reattach_refusals,
        concurrent_union_father_candidates=union_split_count,
        concurrent_union_father_population=union_population,
        concurrent_union_father_refusals=union_refusals,
        cross_document_row_candidates=cross_document_count,
        cross_document_row_pairs=cross_document_pairs_total,
        cross_document_row_refusals=cross_document_refusals,
        cross_document_pairs=tuple(cross_document_details),
        childlist_row_fact_on_spouse_identity=childlist_count,
        childlist_row_fact_on_spouse_identity_refusals=childlist_refusals,
        childlist_row_fact_on_spouse_identity_entries=tuple(
            sorted(childlist_entries)
        ),
        surname_context_harvest=surname_harvest_count,
        surname_context_harvest_refusals=surname_harvest_refusals,
        surname_context_harvest_entries=tuple(sorted(surname_harvest_entries)),
        hollow_duplicate_pairs_clean=hollow_clean,
        hollow_duplicate_pairs_contaminated=hollow_contaminated,
        hollow_duplicate_pairs_ambiguous=hollow_ambiguous,
        hollow_duplicate_pairs_refusals=hollow_refusals,
        hollow_duplicate_pairs_entries=tuple(sorted(hollow_entries)),
        father_son_spouse_collisions=father_son_count,
        father_son_spouse_population=father_son_population,
        father_son_spouse_refusals=father_son_refusals,
        father_son_spouse_subjects=tuple(sorted(set(father_son_subjects))),
        death_fact_birth_mismatch=death_mismatch_count,
        death_fact_birth_mismatch_refusals=death_mismatch_refusals,
        death_fact_birth_mismatch_entries=death_mismatch_entries,
        parent_pair_scatter_pairs=scatter_count,
        parent_pair_scatter_population=scatter_population,
        parent_pair_scatter_refusals=scatter_refusals,
        parent_pair_scatter_digests=scatter_digests,
        parent_pair_scatter_register_pairs=scatter_register_pairs,
        parent_pair_scatter_document_classes=scatter_document_classes,
        split_fragment_pairs=tuple(sorted(split_pairs)),
        borrowed_fact_entries=tuple(sorted(set(borrowed_entries))),
        spouse_conflict_pairs=tuple(sorted(set(conflict_pairs))),
        isolated_parent_cells=tuple(sorted(set(isolated_ids))),
        death_before_family_pairs=tuple(sorted(set(reattach_pairs))),
        concurrent_union_father_ids=tuple(sorted(set(union_ids))),
        people_stable_ids={
            row.get("id", ""): row.get("stable_id", "").strip()
            for row in people_rows
            if row.get("id")
        },
    )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def format_report(result: Census, with_baseline: bool = False) -> str:
    """Render the name-free, deterministic census text."""
    third_parent = (
        "n/a (no --log given)"
        if result.third_parent_rejections is None
        else str(result.third_parent_rejections)
    )
    lines = [
        "identity defect census -- offline, read-only",
        f"people_rows: {result.people_rows}",
        f"relationship_rows: {result.relationship_rows}",
        f"malformed_people_rows: {result.malformed_people_rows}",
        f"malformed_relationship_rows: {result.malformed_relationship_rows}",
        "sibling_pairs_without_shared_parent: "
        f"{result.sibling_pairs_without_shared_parent} of {result.sibling_pairs_total}",
        "name_birth_collisions: "
        f"{result.name_birth_collisions} "
        f"(nodes: {result.name_birth_collision_nodes}, "
        f"identical_parent_set: {result.identical_parent_set})",
        f"third_parent_rejections: {third_parent}",
        "duplicate_relationship_rows: "
        f"{result.duplicate_relationship_extra_rows} extra over "
        f"{result.duplicate_relationship_pairs} pairs",
        f"people_with_more_than_two_parents: {result.people_with_more_than_two_parents}",
        f"placeholder_surnames: {result.placeholder_surnames}",
        f"given_names_with_digits: {result.given_names_with_digits}",
        f"impossible_parent_child_gap: {result.impossible_parent_child_gap}",
        f"same_name_split_fragments: {result.same_name_split_fragments}",
        _refusal_line("same_name_split", result.same_name_split_refusals),
        f"borrowed_facts: {result.borrowed_facts}",
        "borrowed_facts_by_field: "
        + " ".join(
            f"{name}={result.borrowed_facts_by_field[name]}"
            for name in sorted(result.borrowed_facts_by_field)
        ),
        _refusal_line("borrowed_facts", result.borrowed_facts_refusals),
        f"spouse_endpoint_conflict: {result.spouse_endpoint_conflict}",
        _refusal_line("spouse_endpoint", result.spouse_endpoint_refusals),
        f"isolated_parent_cell_children: {result.isolated_parent_cell_children}",
        _refusal_line("isolated_parent_cell", result.isolated_parent_cell_refusals),
        "death_before_family_reattachment: "
        f"{result.death_before_family_reattachment}",
        _refusal_line(
            "death_before_family_reattachment", result.death_before_family_refusals,
        ),
        "concurrent_union_father_candidates: "
        f"{result.concurrent_union_father_candidates} of "
        f"{result.concurrent_union_father_population} fathers",
        _refusal_line(
            "concurrent_union_father", result.concurrent_union_father_refusals,
        ),
        # M057/S01: the cross-document family-row counter. The two lines are
        # verbatim from the slice plan; the refusal line always prints every
        # reachable reason so a zero is explained rather than omitted.
        "cross_document_row_candidates "
        f"{result.cross_document_row_candidates} of "
        f"{result.cross_document_row_pairs} pairs",
        "refused: "
        + " ".join(
            f"{reason}={result.cross_document_row_refusals.get(reason, 0)}"
            for reason in _CROSS_DOCUMENT_PRINTED_REFUSALS
        ),
        # M063/S01: the child-list row fact counter. Counts only, never a
        # name, an id or a piece of evidence text.
        "childlist_row_fact_on_spouse_identity: "
        f"{result.childlist_row_fact_on_spouse_identity}",
        _refusal_line(
            "childlist_row_fact_on_spouse_identity",
            result.childlist_row_fact_on_spouse_identity_refusals,
        ),
        # M063/S01: the surname-context harvest counter. Counts only, never a
        # surname, a name or an id.
        f"surname_context_harvest: {result.surname_context_harvest}",
        _refusal_line(
            "surname_context_harvest", result.surname_context_harvest_refusals,
        ),
        # M064/S01: the hollow same-name duplicate counter. Counts only, never
        # a name, an id, a source url or a path.
        "hollow_duplicate_pairs: "
        f"{result.hollow_duplicate_pairs_clean} clean, "
        f"{result.hollow_duplicate_pairs_contaminated} contaminated, "
        f"{result.hollow_duplicate_pairs_ambiguous} ambiguous",
        _refusal_line(
            "hollow_duplicate_pairs", result.hollow_duplicate_pairs_refusals,
        ),
        # M069/S01: the father/son spouse collision counter. The count line is
        # the plan's verbatim shape; the refusal line prints every bucket in
        # precedence order so a zero census is explained and reconciles.
        "father_son_spouse_collisions "
        f"{result.father_son_spouse_collisions} of "
        f"{result.father_son_spouse_population} brides",
        "father_son_spouse_refusals: "
        + " ".join(
            f"{reason}={result.father_son_spouse_refusals.get(reason, 0)}"
            for reason in _FATHER_SON_PRINTED_REFUSALS
        ),
        # M069/S01: the death-fact attribution counter. Counts only -- never
        # an evidence row, a name in it or a person id.
        f"death_fact_birth_mismatch: {result.death_fact_birth_mismatch}",
        _refusal_line(
            "death_fact_birth_mismatch",
            result.death_fact_birth_mismatch_refusals,
        ),
        # M091/S01: the register parent-pair scatter counter. The count line
        # prints the population it was measured against; the refusal line
        # prints every bucket in precedence order; the digest line carries a
        # short digest of each counted pair's shared content stable id so a
        # replay can be matched up -- never a stable id, name, place or url.
        "parent_pair_scatter_pairs "
        f"{result.parent_pair_scatter_pairs} of "
        f"{result.parent_pair_scatter_population} pairs",
        "parent_pair_scatter_refusals: "
        + " ".join(
            f"{reason}={result.parent_pair_scatter_refusals.get(reason, 0)}"
            for reason in _PPS_PRINTED_REFUSALS
        ),
        "parent_pair_scatter_digests: "
        + " ".join(result.parent_pair_scatter_digests),
        # M091/S02: the register-backed split of counter 19. Counter 19 reads
        # the export CSV only and cannot tell which parser produced an edge
        # (every pcf edge stamps the family-sheet pattern), so this line
        # classifies the counted pairs' shared documents with the register
        # parser. The class histogram always prints, so a zero register count
        # is explained rather than asserted.
        "parent_pair_scatter_register_pairs "
        f"{result.parent_pair_scatter_register_pairs} of "
        f"{result.parent_pair_scatter_pairs} counted pairs",
        "parent_pair_scatter_document_classes: "
        + " ".join(
            f"{cls}={result.parent_pair_scatter_document_classes.get(cls, 0)}"
            for cls in PARENT_PAIR_DOCUMENT_CLASSES
        ),
        f"reference_baseline: {_BASELINE_LABEL} (numbers in the module docstring)",
    ]
    if with_baseline:
        lines.append(f"baseline ({_BASELINE_LABEL}):")
        lines.extend(f"  {line}" for line in _BASELINE_LINES)
    return "\n".join(lines) + "\n"


def format_contamination_candidates(result: Census) -> str:
    """The opt-in listing: ids only, never a name or a piece of document text.

    ``P<n>`` is the in-run handle and the trailing 12 characters are the
    path-independent stable id, so a later re-crawl can still be matched up.
    """
    stable = result.people_stable_ids

    def ref(person_id: str) -> str:
        return f"{person_id}~{stable.get(person_id, '')[:12] or '?'}"

    lines = ["contamination candidates -- ids only"]
    lines.append(f"same_name_split_fragments: {len(result.split_fragment_pairs)}")
    lines.extend(
        f"  pair {ref(left)} {ref(right)}" for left, right in result.split_fragment_pairs
    )
    lines.append(f"borrowed_facts: {len(result.borrowed_fact_entries)}")
    lines.extend(
        f"  fact {ref(person_id)} field={field_name}"
        for person_id, field_name in result.borrowed_fact_entries
    )
    lines.append(f"spouse_endpoint_conflict: {len(result.spouse_conflict_pairs)}")
    lines.extend(
        f"  move {ref(left)} {ref(right)}" for left, right in result.spouse_conflict_pairs
    )
    lines.append(f"isolated_parent_cell_children: {len(result.isolated_parent_cells)}")
    lines.extend(f"  isolated {ref(person_id)}" for person_id in result.isolated_parent_cells)
    lines.append(
        "death_before_family_reattachment: "
        f"{len(result.death_before_family_pairs)}"
    )
    lines.extend(
        f"  reattach {ref(person_id)} -> {ref(adult_id)}"
        for person_id, adult_id in result.death_before_family_pairs
    )
    lines.append(
        "concurrent_union_father_candidates: "
        f"{len(result.concurrent_union_father_ids)}"
    )
    lines.extend(
        f"  union-father {ref(person_id)}"
        for person_id in result.concurrent_union_father_ids
    )
    return "\n".join(lines) + "\n"


def _listing_birth(pair: CrossDocumentPair) -> str:
    """The stated birth date text for one listing line.

    One date when both sides state the same text; both sides separated by a
    pipe when they differ, so a refused pair shows the disagreement instead
    of one side of it. A missing date is printed as ``-``.
    """
    left = pair.birth_date or "-"
    if pair.right_birth_date == pair.birth_date:
        return left
    return f"{left}|{pair.right_birth_date or '-'}"


def format_cross_document_candidates(result: Census) -> str:
    """The opt-in name-bearing listing: one line per candidate pair.

    This is the ONLY surface of the census that prints a person name -- the
    default report stays counts-only (INV-05). It is stdout-only by design:
    the pairs describe operator state, and redirecting it into a tracked file
    would re-expose the family the export must never put in the repository.
    """
    lines = [
        "cross-document row candidates -- the only name-bearing surface "
        "(stdout only; never commit)",
        f"pairs: {len(result.cross_document_pairs)} "
        f"(would_merge: {result.cross_document_row_candidates})",
    ]
    lines.extend(
        "  pair "
        f"{pair.left_id} {pair.right_id} "
        f"given={pair.left_given}|{pair.right_given} "
        f"surname={pair.surname} "
        f"birth={_listing_birth(pair)} "
        f"co_children={pair.co_children} verdict={pair.verdict}"
        for pair in result.cross_document_pairs
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _single_match(directory: Path, pattern: str) -> Path | None:
    matches = sorted(directory.glob(pattern))
    return matches[0] if len(matches) == 1 else None


def _discover_export_inputs(directory: Path) -> tuple[Path, Path, Path | None]:
    """Find the one export in ``directory``: (people, relationships, log).

    A directory can hold the ``*_people.csv`` / ``*_relationships.csv`` pair
    the crawl writes, or only the per-subject side files (``*_kinship.csv``,
    ``*_kinship.dot``) when the full export was cleaned up in a fresh
    worktree -- the worktree case recorded in this module's docstring. A
    directory holding side files but no export is a loud usage error naming
    the shape the census needs, not a silent empty census: an empty census
    would read as a clean corpus (INV-05's failure shape is a number nobody
    can trace).
    """
    people = _single_match(directory, "*_people.csv")
    relationships = _single_match(directory, "*_relationships.csv")
    if people is None or relationships is None:
        side_files = list(directory.glob("*_kinship.*"))
        if side_files:
            raise ValueError(
                f"no export in {directory}: it holds {len(side_files)} side file(s) "
                "(*_kinship.csv/*_kinship.dot) but no single "
                "<base>_people.csv / <base>_relationships.csv pair -- run the "
                "census against the full operator export instead"
            )
        raise ValueError(
            f"expected exactly one *_people.csv and one *_relationships.csv in {directory}"
        )
    logs = sorted(directory.glob("search_log_*.txt"))
    return people, relationships, logs[-1] if logs else None


def _file_digest(path: Path) -> str:
    """SHA-256 of one export file, streamed so a multi-MB CSV stays cheap."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _export_pair_identity(directory: Path) -> tuple[str, str, str, str]:
    """Content identity of the one export pair in ``directory``.

    Two checkouts of the same repository can hold byte-identical copies of
    the operator's export (the project root plus a milestone worktree, or a
    worktree copied for a repair milestone). They are one corpus, not two
    alternatives, so the caller collapses them instead of refusing.
    """
    people = _single_match(directory, "*_people.csv")
    relationships = _single_match(directory, "*_relationships.csv")
    if people is None or relationships is None:
        raise ValueError(f"no single export pair in {directory}")
    return (
        people.name,
        relationships.name,
        _file_digest(people),
        _file_digest(relationships),
    )


def _sibling_worktree_exports(directory: Path) -> list[Path]:
    """Export directories of the other checkouts of this repository.

    ``git.isolation: worktree`` gives every milestone a checkout under
    ``.gsd-worktrees/<MID>/`` whose ``odessa_results/`` holds only the side
    files the tests and docs tooling wrote -- the crawl's export lives in a
    sibling checkout. Resolution order is deterministic (sorted), so the
    discovered input set never depends on directory-iteration order.
    Byte-identical copies of one export collapse to their first (also
    sorted) location, so the caller's ambiguity check counts distinct
    corpora only.
    """
    resolved = directory.resolve()
    candidates: list[Path] = [resolved.parent.parent.parent / "odessa_results"]
    worktree_root = resolved.parent.parent.parent / ".gsd-worktrees"
    candidates.extend(sorted(worktree_root.glob("*/odessa_results")))
    found: list[Path] = []
    seen: set[tuple[str, str, str, str]] = set()
    for candidate in candidates:
        try:
            if candidate.resolve() == resolved or not candidate.is_dir():
                continue
        except OSError:
            continue
        if (
            _single_match(candidate, "*_people.csv") is None
            or _single_match(candidate, "*_relationships.csv") is None
        ):
            continue
        try:
            identity = _export_pair_identity(candidate)
        except (OSError, ValueError):
            continue
        if identity in seen:
            continue
        seen.add(identity)
        found.append(candidate)
    return found


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Offline identity-defect census over an ODESSA CSV export "
            "(counts only; never prints names)."
        )
    )
    parser.add_argument(
        "--export-dir",
        "--directory",
        dest="export_dir",
        type=Path,
        help=(
            "export directory; discovers <base>_people.csv, "
            "<base>_relationships.csv and the newest log "
            "(--directory is an accepted alias)"
        ),
    )
    parser.add_argument("--people", type=Path, help="<base>_people.csv")
    parser.add_argument("--relationships", type=Path, help="<base>_relationships.csv")
    parser.add_argument("--log", type=Path, help="crawl run log (search_log_*.txt)")
    parser.add_argument(
        "--review-index",
        type=Path,
        help=(
            "<base>_review.json; supplies per-field evidence text for the "
            "borrowed-facts counter (otherwise the export's own snippets are read)"
        ),
    )
    parser.add_argument(
        "--with-baseline",
        action="store_true",
        help="also print the recorded Nov 2026 baseline numbers for comparison",
    )
    parser.add_argument(
        "--list-contamination-candidates",
        action="store_true",
        help=(
            "also print the contamination candidates and concurrent-union "
            "fathers as ids only (P<n> plus a stable-id prefix); nothing is "
            "written to disk"
        ),
    )
    parser.add_argument(
        "--list-cross-document-candidates",
        action="store_true",
        help=(
            "also print the cross-document family-row candidate pairs with "
            "both given names -- the census's only name-bearing surface; "
            "stdout only, never redirect into a tracked file (INV-05)"
        ),
    )
    return parser


def _read_input(parser, reader, path: Path):
    """Run one CSV reader, turning an unreadable file into a usage error."""
    try:
        return reader(path)
    except (OSError, UnicodeDecodeError) as exc:
        parser.error(f"cannot read input file {path}: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    people_path = args.people
    relationships_path = args.relationships
    log_path = args.log

    if args.export_dir is not None:
        try:
            discovered_people, discovered_relationships, discovered_log = _discover_export_inputs(
                args.export_dir
            )
        except ValueError as exc:
            # An isolated worktree whose odessa_results/ holds only side files
            # falls back to the full export the operator actually produced, so
            # `--export-dir odessa_results` measures a corpus instead of
            # failing on the checkout layout. More than one candidate is
            # ambiguous and stays a loud usage error (never a guess).
            alternate = _sibling_worktree_exports(args.export_dir)
            if len(alternate) != 1:
                parser.error(str(exc))
            discovered_people, discovered_relationships, discovered_log = (
                _discover_export_inputs(alternate[0])
            )
            if os.environ.get("ODESSA_CENSUS_EXPORT_NOTE", "") != "suppress":
                sys.stderr.write(
                    f"note: {args.export_dir} holds no export; resolved it from "
                    "the sibling checkout (set ODESSA_CENSUS_EXPORT_NOTE=suppress "
                    "to silence)\n"
                )
        people_path = people_path or discovered_people
        relationships_path = relationships_path or discovered_relationships
        log_path = log_path or discovered_log

    if people_path is None or relationships_path is None:
        parser.error("give --people and --relationships, or --export-dir")
    for path in (people_path, relationships_path):
        if not path.is_file():
            parser.error(f"input file not found: {path}")

    people_rows, malformed_people = _read_input(parser, read_people, people_path)
    relationship_rows, malformed_relationships = _read_input(
        parser, read_relationships, relationships_path
    )
    log_text = None
    if log_path is not None:
        if not log_path.is_file():
            parser.error(f"log file not found: {log_path}")
        try:
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            parser.error(f"cannot read log file {log_path}: {exc}")

    # The review index sits beside the export and is the only source carrying
    # per-field evidence text; when it is absent or unreadable the census
    # falls back to the relationships CSV's own snippets and the notes column.
    index_path = args.review_index
    if index_path is not None:
        if not index_path.is_file():
            parser.error(f"review index not found: {index_path}")
        fact_evidence, review_warnings, marriage_records = _load_review_index(
            index_path.parent, index_path.name.removesuffix("_review.json")
        )
    else:
        fact_evidence, review_warnings, marriage_records = _load_review_index(
            people_path.parent, ""
        )

    document_text = _load_document_text_reader(people_path.parent, "")
    result = census(
        people_rows,
        relationship_rows,
        malformed_people_rows=malformed_people,
        malformed_relationship_rows=malformed_relationships,
        log_text=log_text,
        fact_evidence=fact_evidence,
        review_warnings=review_warnings,
        marriage_records=marriage_records,
        document_text=document_text,
    )
    sys.stdout.write(format_report(result, with_baseline=args.with_baseline))
    if args.list_contamination_candidates:
        sys.stdout.write(format_contamination_candidates(result))
    if args.list_cross_document_candidates:
        sys.stdout.write(format_cross_document_candidates(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
