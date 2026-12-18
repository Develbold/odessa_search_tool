"""Configuration for a single odessa_tool crawl run."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# ODESSA site constants
ODESSA_BASE_URL: str = "https://odessa3.org"
ODESSA_SEARCH_PAGE: str = f"{ODESSA_BASE_URL}/search.html"

# The path robots.txt disallows for automated agents -- everything under it
# is where actual documents and search results live. See README.md for the
# full disclosure of why this tool proceeds anyway, under what constraints.
DISALLOWED_PATH_PREFIX: str = "/collections/"

# The 16 data categories listed on the ODESSA search page, for reference
# only: the categories a run actually searches are discovered live from
# the search form's <select> (see site.discover_form), so the tool keeps
# working if the site adds, renames or drops one. This list is what
# --categories names are matched against in practice, but nothing matches
# against *this* copy of it.
ODESSA_CATEGORIES: list[str] = [
    "Bessarabian Collection",
    "Bibliography",
    "Cemetery Records",
    "Census Lists",
    "Church Records",
    "Family Histories",
    "Gedlist Files",
    "History Books",
    "Land Records",
    "Obituaries",
    "Prussia - Poland",
    "Reference Data",
    "Ship and Immigration Records",
    "St. Petersburg Archives",
    "Village Compilations",
    "War Records",
]


@dataclass
class CrawlConfig:
    """All tunables for one crawl run.

    Defaults are deliberately conservative: this tool proceeds against a
    site whose robots.txt disallows the paths it needs to read, on the
    basis of low-volume personal research use. ``max_requests`` is a
    safety budget, not a target to reach -- and not a hard cap: ``crawl.py``
    lets a run that exhausts it finish the person it is in the middle of,
    costing some number of requests beyond it -- deliberately soft, and
    policed from ``crawl.py`` rather than enforced here (INV-04; see
    ``odessa_tool.invariants.INV_04`` and
    ``odessa_tool.invariants.soft_budget_overshoot`` for the bound and
    exactly how it's computed). See README.md.
    """

    given_name: str
    surname: str

    # Crawl bounds. The two are independent and both are needed.
    #
    # max_tree_search_depth bounds *hops* -- how many relationship links
    # the BFS follows out from the subject, whatever kind. It is what
    # contains lateral spread: spouse and sibling links cost no
    # generations at all, so a chain of marriages would otherwise walk
    # the whole village without ever leaving generation 0.
    #
    # max_generations bounds how far *up* the crawl climbs: an ancestor
    # more than this many generations above the subject is not searched.
    # Descendants are deliberately not bounded by it -- following a line
    # forward stays interesting for as long as the hop budget lasts.
    max_tree_search_depth: int = 2
    max_generations: int = 5
    max_requests: int = 100

    # R089 (M042/S06): extra hop levels granted to a person named ONLY by a
    # parent cell (a family-sheet ``father:``/``mother:`` grandparent row or
    # a register Father/Mother column). Such a person -- typically a
    # grandparent or a parent-in-law -- is discovered as an edge endpoint
    # while a relative's document is processed, and a plain
    # ``max_tree_search_depth`` hop gate leaves them unsearched exactly at
    # the boundary, so their own family sheet (and the children recorded
    # there) never enters the graph.
    #
    # The bound is explicit and additive: a parent-cell-discovered person
    # is enqueued when ``hop + 1 <= max_tree_search_depth + this value``
    # AND they pass the ordinary ``max_generations`` bound. The default of
    # 1 searches exactly the next parent-cell hop beyond the normal gate
    # (the measured recall gap); 0 restores the pre-M042/S06 eligibility
    # byte-for-byte, which is the rollback switch and the test control.
    # This is a discovery-class exemption, never a change to the hop budget
    # for any other relationship class.
    search_discovered_parents: int = 1

    # Search order strategy.  The default "ancestors-first" is a two-phase
    # crawl: it climbs the direct ancestor line oldest-first up to
    # max_generations, then sweeps back down -- searching the descendants of
    # those oldest ancestors within the remaining request budget.  Because
    # that downward sweep reaches people a direct-line-first order never
    # does, ancestors-first is an *eligibility expansion*, not a pure
    # re-ordering.  "direct-first" serves the direct line before collateral
    # (ancestors then descendants then siblings/spouses/cousins) and "bfs"
    # restores the original FIFO hop order -- both are rollbacks that search
    # the same people as each other.  max_tree_search_depth and
    # max_generations both still apply.
    search_strategy: str = "ancestors-first"
    max_hits_per_category: int = 20
    max_docs_per_person: int = 10

    # F2 (docs/open_tasks.md section 55): explicit terminal direct search
    # subjects.  Each (given, surname) is searched for its own facts exactly
    # like a review recall seed -- enqueued at max_tree_search_depth, so its
    # relatives are recorded at depth+1 and never pass the enqueue gate -- but
    # unlike a recall seed it bypasses the presence-avoidant gate: the operator
    # asked for this person's own search, not for a missing person to be found.
    # Empty by default: no subjects means byte-identical behaviour.
    search_subjects: tuple[tuple[str, str], ...] = ()

    # M093/S02 (SCOPE-01/02/03/04): blood-affinal traversal eligibility.
    # The gate admits a queue entry only when the person its name resolves to
    # is in the root-relative ring (blood + affinal + in-law parents); an
    # entry outside it is refused and retained, never searched and never
    # deleted. Default-ON, so it needs a field rollback like ``--strategy
    # bfs``: ``False`` restores the pre-gate semantics byte-for-byte for every
    # search, export and graph shape (only the counts-only scope artefact is
    # still written). Threaded from ``--no-blood-eligibility-gate``.
    blood_eligibility_gate: bool = True
    # An explicit ``--search-subject`` whose person is out of scope (or not
    # recorded) is a run-stopping refusal by default -- loud, before any
    # request. This override admits that one subject as a terminal direct
    # search instead, and records the gate state as ``gated-override``. It
    # never admits a relative the subject's documents name: those are recorded
    # and never enqueued. Threaded from ``--allow-out-of-scope-subject``.
    allow_out_of_scope_subject: bool = False
    # The ambiguity fallback's hard request bound (M093/S02/T06): the number
    # of requests the bounded one-hop affinal sweep may spend for a flagged
    # ancestor. 0 disables it; it never relaxes the soft main budget (INV-04).
    # Threaded from ``--ambiguity-fallback-max-requests``.
    ambiguity_fallback_max_requests: int = 96

    # M085/S01 (FR-02): derive a surname-less family-sheet child's own
    # (given, family surname) name pair and enqueue it as a terminal direct
    # search subject. A bare child row names no surname, so the family sheet
    # is the only place the pair can be derived; the child is then searched
    # for its own facts exactly like an explicit subject or recall seed
    # (enqueued at max_tree_search_depth, relatives recorded at depth+1 and
    # never re-enqueued). The derivation is subject-relative and
    # placeholder-guarded (INV-01/D-14), and a within-reach child already
    # enqueued at depth+1 is skipped so its descendants still expand (D264).
    # Default-ON, so it needs a field rollback like ``--strategy bfs`` and
    # ``--no-fetch-documents``. ``False`` skips the derived searches; the one
    # pre-existing change the milestone also carries -- placeholder-aware
    # family-surname recovery in extraction (a placeholder husband surname
    # cell no longer shadows the wife's stated surname) -- stays
    # unconditional and is NOT part of this rollback.
    derive_child_search_subjects: bool = True

    # M088/S01 (FR-03): a searched person whose recorded ``Person.surnames``
    # carries a non-primary surname (a ``geb.`` maiden or ``verh.`` married
    # alternate) is searched again under that alternate as a terminal direct
    # search subject at ``max_tree_search_depth``, exactly like an explicit
    # ``--search-subject`` or recall seed -- its relatives are recorded at
    # depth+1 and never re-enqueued. The derivation fires in ``run_crawl``
    # after a searched person's hits are processed (where ``Person.surnames``
    # is fully populated) and is compared on canonical surnames only, never
    # by edit distance or fuzzy similarity (INV-02). Default-ON, so it needs
    # a field rollback like ``--strategy bfs`` and
    # ``--no-derive-child-search-subjects``: ``False`` restores the
    # pre-feature byte-identical crawl.
    alternate_surname_search: bool = True

    # Politeness
    request_delay_seconds: float = 1.0
    contact: str = ""  # required at the CLI layer; never auto-filled from the operator's own email

    # HTTP response cache -- keyed on (method, url, params/data), stored
    # outside --output-dir so it survives across runs/output dirs (e.g. a
    # re-run after a local code-only change, or resuming after a budget
    # cutoff) instead of forcing every response to be re-fetched live.
    # Cache hits never count against max_requests and skip the delay.
    cache_dir: Path | None = field(default_factory=lambda: Path(".odessa_cache"))
    use_cache: bool = True
    refresh_cache: bool = False

    # Filtering / behavior
    # Which search categories to search, by (partial, case-insensitive)
    # display name as offered by the live search form -- empty means all
    # of them. Every person costs 3 requests per category searched (two
    # exact name orders plus one proximity query), and in practice almost
    # everything extractable lives in one collection, so naming it turns a
    # 48-request-per-person search into a 3-request one. Resolved against
    # the discovered names in site.select_categories, which refuses a name
    # that matches no category or more than one.
    categories: list[str] = field(default_factory=list)

    # ODESSA's documented proximity query (``Given w/175 Surname``) in
    # addition to the two exact name orders.  This is what reaches a person
    # who is named only by a given name on someone else's record -- a bare
    # child row on their parents' family-group sheet, where the family
    # surname appears on the parents' rows but never next to the child, so
    # neither exact phrase exists in the document.  ``False`` restores the
    # two-query search exactly (the rollback switch and the test control).
    proximity_search: bool = True

    village_filter: list[str] = field(default_factory=list)
    fetch_full_documents: bool = True
    min_confidence_for_structural_fam: float = 0.5

    # M060/S03/S04: route a fact that states its OWN birth data to an
    # already-existing same-name identity indexed under exactly that
    # canonical suffix (the EXACT-MATCH rule -- same canonical year or
    # normalized place, never edit distance and never the within-threshold
    # tolerance, INV-02). The lookup is one identity-index key lookup, so it
    # can only rejoin a key an earlier split already minted: it never creates
    # an identity, never mints a new suffix, and never widens the tolerance
    # (a near-miss year like 1883 against an 1888 identity keeps the historic
    # default routing). That narrowness is also why a rollback switch exists:
    # an identity-routing policy that cannot be switched off is an
    # irreversible change, so ``False`` restores the pre-M060 default path
    # exactly -- every non-conflicting fact lands on the default identity --
    # the field rollback this repo pairs with ``--strategy bfs`` and
    # ``--no-fetch-documents``. See README.md's identity-matching section.
    exact_suffix_identity_route: bool = True

    # M060/S06/T04: the death-before-family reattachment rule's field
    # rollback. The predicate: a person states a birth and a death that put
    # them under the minimum marriage age at death, AND every dated family
    # event (each recorded marriage year, each child's stated birth year)
    # falls more than one year after the death -- so the recorded family
    # cannot be that person's at all. The post-crawl family-consistency pass
    # then moves that family onto the same-named adult the SOURCE names for
    # it (the recorded spouse of the same marriage partner, or a recorded
    # parent of one of the children), and withholds the family when two or
    # more identities could own it. This is high impact -- marriages and
    # children change hands between same-named people -- so it needs a field
    # rollback like ``--strategy bfs`` and
    # ``--no-exact-suffix-identity-route``: ``False`` skips the reattachment
    # sub-pass entirely, restoring the pre-M060/S06 shape exactly (the
    # impossible child edges are still withheld with a note, they are just
    # never moved, and the adult fragment stays split). See README.md.
    reattach_death_before_family: bool = True

    # M061/S04: the concurrent-union father split's field rollback. The
    # predicate (M061/S02 sub-pass 8 of the post-crawl family-consistency
    # pass): one person with EXACTLY two recorded unions, where a union is a
    # child's recorded (father, co-parent) pair -- a child with an unrecorded
    # second parent cell is never a union -- and BOTH unions hold at least two
    # children with a parseable stated birth year. When those two childbearing
    # windows overlap beyond a single shared calendar year (or one birth falls
    # strictly inside the other union's window), one man cannot have fathered
    # both sets, so the younger union's spouse edge, recorded marriage and
    # children move onto a fresh distinct same-named identity. The remarriage
    # guard refuses every serial shape -- windows that only touch, sit one year
    # apart, or are further apart stay one father with two wives. This invents
    # a father, which is as high-impact as the death-before-family move, so it
    # needs a field rollback like ``--strategy bfs`` and
    # ``--no-death-before-family-reattach``: ``False`` skips the split
    # sub-pass entirely, leaving the single fused father with both unions
    # exactly as the crawl resolved it. See README.md.
    split_concurrent_union_fathers: bool = True

    # M057/S03: the cross-document family-row merge's field rollback. The
    # predicate (M057/S02 sub-pass 7 of the post-crawl family-consistency
    # pass): two identities with DIFFERENT given names that are two
    # transcriptions of one family-sheet row -- identical fully-dated birth
    # (year, month AND day), identical recorded parent set, at least two
    # other shared children, compatible place/death/sex data and no direct
    # edge -- with the twin guard refusing any pair a single document asserts
    # together (the two identities' parent-child edge document sets must be
    # disjoint; a blank URL counts as a match). The given names differ, so the
    # name key can never fold them and INV-02 forbids a string-similarity
    # guess: this merge is purely structural and never uses edit distance.
    # Because it collapses two differently-named real people into one node it
    # needs a field rollback like ``--strategy bfs`` and
    # ``--no-death-before-family-reattach``: ``False`` skips the merge
    # sub-pass entirely, leaving both transcriptions as separate nodes exactly
    # as the crawl resolved them. See README.md.
    merge_cross_document_rows: bool = True

    # M076/S01: the missing-parent re-derivation's field rollback. The
    # duplicate-`stable_id` census surfaces one person as two nodes with the
    # same content stable id (same name, birth and death) and the same
    # recorded spouse, where one node carries a father and a mother cell and
    # the other's father-or-mother cell is empty. That empty cell is a parent
    # edge dropped on the split-off node -- INV-02's different-parent split
    # requires both nodes to STATE a parent and differ, so a cell one node
    # never states is missing data, not a second family. Sub-pass 5b copies
    # the fuller node's edge (its evidence and row statement) onto the partial
    # node before the duplicate merge re-run, so the pair becomes parent-set
    # equal and collapses; the 8 different-parent clusters, a parentless node
    # and a pair with no shared spouse are never touched. Because it adds
    # parent edges between real people it needs a field rollback like
    # ``--strategy bfs`` and ``--no-cross-document-row-merge``: ``False``
    # skips the re-derivation entirely and leaves the empty cell exactly as
    # the crawl resolved it. See README.md.
    rederive_missing_parent_edges: bool = True

    # M076/S02: the shifted-parent-cell re-attribution's field rollback. The
    # other half of the duplicate-`stable_id` census's parent-cell residual:
    # one person's records put a parent name in the wrong cell (the mother's
    # name in the father cell, or the father's in the mother cell). A cell's
    # role is the sex its labelled column states (D-14) and sex is a
    # statement-backed field, so the shifted name's node holds BOTH values
    # while only the merge winner -- whichever document arrived first --
    # decides the exported HUSB/WIFE slot. Sub-pass 5c moves the winner to
    # the value corroborated by a document that also places a co-parent of the
    # same child in the complementary cell (a complete, self-consistent
    # couple); both-sides-corroborated, neither-corroborated, a one-cell
    # parent, a child without both recorded parents and a value that already
    # wins are left untouched, so a genuinely different parent name never
    # moves. No edge is added, removed or re-pointed and no person is dropped.
    # ``False`` skips the re-attribution entirely, restoring the pre-S02
    # export slotting exactly. See README.md.
    reattribute_shifted_parent_cells: bool = True

    # M077: the same-content duplicate collapse's field rollback. The
    # duplicate-`stable_id` census leaves same-name identities split when the
    # legacy merge predicate refuses a nested parent set or a family-less
    # restatement. The evidence route names the positive link -- identical
    # complete birth data (EXACT_CONTENT), a family-less fragment whose
    # recorded parent names are a subset of the fuller node's (FRAGMENT), or
    # two family-bearing nodes whose recorded families are the two halves of
    # one union (UNION_HALVES) -- and merges only when no direct edge, split
    # marker, differing year/place/sex/parent name or third competing account
    # blocks it. ``False`` restores the legacy predicate exactly (and the
    # final post-withhold merge run is skipped). See README.md.
    same_content_duplicate_merge: bool = True

    # M063/S02 (finding 1): the childlist-row fact-provenance guard's field
    # rollback. A bare children-list row (empty surname cell, two or more
    # name-like tokens after it -- a sibling list, not a ``Surname, Given``
    # name cell) cites nobody, so the source-row guard cannot see it; a given
    # name colliding with a spouse identity's then fuses a stranger family's
    # birth fact onto her. The guard withholds that fact when the cited row is
    # a bare child-list row AND the resolved person already holds a spouse
    # edge recorded from a different document, keeping the person node with an
    # INV-03 note (never dropping it) and leaving her spouse edge alone. It is
    # a default-ON withhold, so it needs a field rollback like
    # ``--strategy bfs`` and ``--no-cross-document-row-merge``: ``False``
    # restores the pre-M063 pass-through exactly (the row-foreign fact is
    # merged as before). See README.md.
    childlist_row_provenance: bool = True

    # M064/S03: the source-less mint guard's field rollback. A fact that
    # carries NO source document of its own for the vital data it states (its
    # ``document_url`` is empty -- the honest-absence shape the models allow)
    # has nothing in the record to evidence its datapoint. Today such a fact
    # that conflicts with the existing default identity mints a competing
    # same-name node: the hollow same-name twin the M064/S01 census measures.
    # The guard withholds that split -- the fact routes to the default
    # identity, which receives an INV-03 note and one name-free
    # ``[identity-mint-guard]`` DEBUG line naming the two ids -- so a
    # source-less datapoint can never create a competing identity. It is
    # default-ON, so it needs a field rollback like ``--strategy bfs`` and
    # ``--no-childlist-row-provenance``: ``False`` restores the pre-M064
    # minting exactly (the source-less fact splits off its own node). See
    # README.md's identity-matching section.
    source_less_mint_guard: bool = True

    # M068/S02: the parent-statement identity guard's field rollback. The
    # M042 third-parent split compares the record's own parent PAIR against
    # the parents already recorded on the child -- today by resolved node ids.
    # Two mentions of one row can resolve the same canonical parent names,
    # with the same stated birth data, to different duplicate nodes; the id
    # comparison then reads a node-only difference as a different family and
    # mints a competing child identity (the Alide failure). The guard moves
    # the comparison to parent STATEMENTS -- canonical name plus the row's
    # stated birth year/place, persisted on the child's parent edges at record
    # time so it cannot drift when a parent node is later merged. Equal
    # statements mint nothing: the row states exactly what is already
    # recorded, the extra parent stays unlinked and the INV-03 note explains
    # it, with one name-free ``[parent-statement]`` DEBUG line naming the two
    # ids. A genuinely different pair still splits exactly as under D214. It
    # is default-ON, so it needs a field rollback like ``--strategy bfs`` and
    # ``--no-source-less-mint-guard``: ``False`` restores the pre-M068
    # node-id comparison exactly. See README.md's identity-matching section.
    parent_statement_identity_guard: bool = True

    # M068/S03: the residual same-statement merge's field rollback. The
    # duplicate-merge predicate (sub-pass 4/6 of the post-crawl
    # family-consistency pass) compares parent sets by resolved NODE ids, so
    # two same-named children whose parent STATEMENTS are equal -- the same
    # canonical names with the same stated birth data -- but whose parent
    # nodes duplicated read as "different parents" and stay split forever.
    # Such a pair exists in any corpus the S02 mint guard arrived too late
    # for. The relaxation lets the pair fall through to the rest of the
    # predicate (vital compatibility, anchor, redundancy and the
    # concurrent-union/fused-spouse markers) instead of refusing on the node
    # difference, so equal statements plus compatible vitals collapse to one
    # node. It is default-ON, so it needs a field rollback like
    # ``--strategy bfs`` and ``--no-parent-statement-identity-guard``:
    # ``False`` restores the pre-M068/S03 node-id refusal exactly. See
    # README.md's identity-matching section.
    residual_same_statement_merge: bool = True

    # M068/S03: the day-level birth tolerance's field rollback. The
    # duplicate-merge predicate compares two stated birth dates on
    # year+month+day, so a same-year day/month difference -- a transcription
    # discrepancy between two sheets, not two people -- reads as
    # "incompatible" and refuses the merge. The tolerance compares the dates
    # on year alone, so a same-year pair merges. It only relaxes the DATE
    # component: the separate same-year refusal in ``_duplicate_merge_allowed``
    # and the redundancy/anchor checks are untouched, so two data-bearing
    # identities born the same year but holding their own families are still
    # refused for redundancy, never merged by the tolerance alone. It is
    # default-ON, so it needs a field rollback like ``--strategy bfs`` and
    # ``--no-parent-statement-identity-guard``: ``False`` restores the
    # pre-M068/S03 year+month+day comparison exactly. See README.md's
    # identity-matching section.
    day_level_birth_tolerance: bool = True

    # M069/S01: the agreeing-suffix rejoin's field rollback. Extraction's
    # within-document same-name split suffixes one same-named row from that
    # row's own birth data so two rows of one document cannot merge. The
    # suffix is document-local, not a claim that an identity already recorded
    # from another subject's pass is a different person: when the document is
    # re-parsed under a second subject (subject matching is name-only across
    # the document), the first-listed same-named row wins the unsuffixed slot
    # and a later row that the graph already holds as its default receives a
    # birth-data suffix, minting a duplicate node for one real person (the
    # measured Alide shape: four exported records for three people). The rejoin
    # drops such a suffix when the unsuffixed default identity already states
    # positively agreeing birth data (the machinery's own
    # ``_fact_positively_agrees_with_variant`` comparison, never a heuristic),
    # and narrows the exact-suffix rejoin so an already-minted split variant
    # cannot shadow that agreeing default. It is default-ON, so it needs a
    # field rollback like ``--strategy bfs`` and
    # ``--no-parent-statement-identity-guard``: ``False`` restores the pre-M069
    # routing exactly. See README.md's identity-matching section.
    agreeing_suffix_rejoin: bool = True

    # M069/S02: the spouse-generation-consistency withhold guard's field
    # rollback. A marriage register row names a bride and a groom; name-only
    # matching (INV-02) can resolve the groom to his own father when father
    # and son share the surname, so one register event appears as a bride
    # married to BOTH a father and his son in the same year. That shape is
    # structural, from the sources themselves: the two grooms share a
    # canonical surname, stand ancestor/descendant of each other in the
    # recorded parent-child graph, and both marriages state a year within
    # ``graph.MAX_SPOUSE_GENERATION_YEAR_DELTA`` (one). The guard then
    # withholds the later union -- no ``record_marriage``, no spouse edge,
    # both grooms and the bride keep their Person nodes, each of the three
    # carries an INV-03 reviewable note naming the collision, and one
    # name-free INFO line is logged (the D050c soft-guard shape, never the
    # engine's WARNING). A serial remarriage years apart, a missing year, an
    # unrelated same-surname pair and a different-surname pair all take the
    # ordinary path untouched. It is default-ON, so it needs a field rollback
    # like ``--strategy bfs`` and ``--no-agreeing-suffix-rejoin``: ``False``
    # restores the pre-M069 recording exactly. See README.md.
    spouse_generation_conflict_guard: bool = True

    # M097/S01 (R188): the ambiguous parent-spouse guard's field rollback. A
    # parent or spouse cell that carries no birth data of its own can only
    # resolve to an already-recorded identity by shared name (INV-02: the
    # name key, never edit distance). When the ROW's own stated content --
    # the child's birth year -- contradicts that identity's recorded
    # birth/death data, the cell names some other, unrecorded person: the
    # guard withholds the parent-child edge and the spouse edge the same row
    # would otherwise record between the two cells, keeps both Person nodes
    # with a reviewable INV-03 note, and logs one name-free ledger line
    # (reason code + person ids only). A cell that states its own birth data,
    # or whose row states no child birth year, is untouched -- absence of
    # evidence is not a contradiction. It is default-ON, so it needs a field
    # rollback like ``--strategy bfs`` and ``--no-spouse-generation-
    # conflict``: ``False`` restores the pre-M097 linking exactly. The flag
    # travels on the graph (``PersonGraph.ambiguous_parent_spouse_guard``) so
    # every resolve call reads one setting. See README.md.
    ambiguous_parent_spouse_guard: bool = True

    # M097/S02 (R189): the cross-row family grouping guard's field rollback.
    # A register row states a child and its parents in independent cells, and
    # a family sheet states the couple once for its block. When the crawl
    # reaches one child through two DIFFERENT rows -- one row's father cell,
    # another row's mother cell -- the graph holds a father edge and a mother
    # edge whose source rows never state that pair together, and
    # ``PersonGraph.families()`` used to union every recorded parent into one
    # inferred FAM (the cross-row "frankenstein" couple). The guard groups a
    # child's parents by the source scope their edges were quoted from (one
    # register row, or one family-sheet block) and by recorded spouse pairs:
    # two parents from different scopes are never paired unless the graph
    # already records their marriage. Each row's own parent keeps its own
    # family; both Person nodes and both parent-child edges survive (INV-03).
    # It is default-ON, so it needs a field rollback like ``--strategy bfs``
    # and ``--no-ambiguous-parent-spouse-guard``: ``False`` restores the
    # pre-M097 union of every recorded parent exactly. The flag travels on the
    # graph (``PersonGraph.cross_row_family_guard``) because ``families()`` is
    # where the grouping happens. See README.md.
    cross_row_family_guard: bool = True

    # M097/S03 (R190): the atomic per-row fact attribution guard's field
    # rollback. When several same-named rows resolve onto one identity, the
    # birth date and the parent identities must come from the same row(s). A
    # parent-child row that states NO birth data for the child, while the
    # child identity is dated by a DIFFERENT row, cannot prove its parents
    # belong to the same person; when the row also names its parent only by
    # name (no parent birth data of its own), the cell can only resolve to a
    # same-named stranger -- or mint a fresh one -- so the guard refuses the
    # parent-child edge: the child keeps the date it was given, an INV-03 note
    # explains the refusal, both Person nodes stay, and nothing is exported as
    # a family. A row that states the child's own birth data is atomic by
    # itself (the ordinary gates own it), and a child no other row dated has
    # no date to mix -- absence of evidence is never a refusal. It is
    # default-ON, so it needs a field rollback like ``--strategy bfs`` and
    # ``--no-cross-row-family-guard``: ``False`` restores the pre-M097 linking
    # of the mixed-row shape exactly. The flag travels on the graph
    # (``PersonGraph.atomic_row_attribution``) so the record-time site reads
    # one setting. See README.md.
    atomic_row_attribution: bool = True

    # M097/S04 (R191): the register-variant (parent-pair+birth) identity
    # key's field rollback. Two register volumes transcribe the same child;
    # each row states the same name, the same FULL birth date, the same birth
    # place and the same two parent names, but the identity suffix the engine
    # mints is document-local (one volume keys the child on its parent pair,
    # another on a birth-year collision suffix, or on nothing), so the SAME
    # child becomes two identities. When one row's parent edge is refused by
    # an ordinary gate, the second identity keeps only the other parent and
    # exports as the mother-only half family the report shows beside the
    # child's real family. With this on (the default) a child mention joins
    # an identity already minted in this run whose stated content is exactly
    # the same -- name key, full date, place and parent pair -- so the family
    # stays one. Exact canonical equality only, and only every-part-complete
    # rows derive a key at all, so a differing day, a differing place, a
    # year-only date or a different parent pair never merge (INV-02). It is
    # default-ON, so it needs a field rollback like ``--strategy bfs`` and
    # ``--no-atomic-row-attribution``: ``False`` restores the pre-M097
    # routing exactly (every mention mints or joins on its own document-local
    # suffix). The flag travels on the graph
    # (``PersonGraph.register_variant_dedup``) because the identity index
    # lives there. See README.md.
    register_variant_dedup: bool = True

    # M097/S05 (R192): the impossible-fact withholding's field rollback.
    # Death-before-birth and birth-later-than-children are stated facts that
    # cannot belong to the person. With this on (the default) they are
    # flagged (``sanity.check_lifespan`` / ``sanity.check_birth_after_children``)
    # and withheld from the export while the person, the other facts and the
    # surviving edges stay (INV-03: reject the fact, never the person):
    # ``PersonGraph._withhold_death_before_birth`` adds the full-DATE
    # comparison to the existing year-only signal, and
    # ``_retract_birth_contradicted_by_children`` withholds a birth its own
    # dated children prove false. It also keeps a WITHHELD parent-child edge
    # from suppressing an otherwise-supported death fact: the death-before-
    # family pass reads a withheld child's stated birth before deciding the
    # whole family postdates the death, and a death-before-birth decision
    # defers when the BIRTH is the side the children prove false. It is
    # default-ON, so it needs a field rollback like ``--strategy bfs`` and
    # ``--no-register-variant-dedup``: ``False`` restores the pre-M097
    # behaviour exactly (the year-only death withhold still runs; the
    # birth retraction and the full-date comparison do not). The flag travels
    # on the graph (``PersonGraph.impossible_fact_withholding``) because the
    # reconcile passes live there. See README.md.
    impossible_fact_withholding: bool = True

    # M066/S03/T02: the review-verdict sidecar re-anchor hook's field
    # rollback.  After this run's review export is written, the sidecar that
    # belongs to the same export base is re-anchored onto the fresh export's
    # fact ids by ``review_verdicts.migrate_verdicts``: append-only, one
    # record per judgment whose stored id shifted, nothing rewritten or
    # deleted.  A re-crawl that renumbers people (D150) therefore keeps the
    # reviewer's verdicts attached with no operator step.  The migration is
    # idempotent (a second run appends nothing) and reports numbers only
    # (INV-05).  ``False`` restores the pre-M066 behaviour exactly -- the
    # sidecar is left untouched and stays re-anchored only by the offline
    # scripts, like ``--strategy bfs`` restores the pre-M027 search order.
    verdict_migration: bool = True

    # M063/S02 (finding 2): the surname-harvest guard's field rollback. The
    # accumulator (``extraction.self_surname_aliases``) harvests ``geb. X`` /
    # ``verh. X`` markers from ANYWHERE in a document, so a person's surname
    # set picks up family names from remark text, unrelated wives' cells and
    # neighbours sharing a result page. The post-crawl pass keeps only the
    # person's own-cell surname (casefold + the census's ``ue`` -> ``u`` fold)
    # and a recorded marriage partner's surname, plus any spelling the
    # variant table explicitly links to the own-cell surname; everything else
    # is removed with an INV-03 note naming the removed count only. Removal is
    # display-only (the surname set is not the identity key), so it needs a
    # field rollback like ``--strategy bfs`` and
    # ``--no-childlist-row-provenance``: ``False`` skips the pass entirely and
    # restores today's full harvest exactly. See README.md.
    surname_harvest_guard: bool = True

    # Output
    output_dir: Path = field(default_factory=lambda: Path("odessa_results"))
    export_formats: list[str] = field(default_factory=lambda: ["gedcom", "graphml", "csv"])

    # Kinship census. Every crawl logs one INFO census block at the end
    # (counts only: blood relatives, spouses of blood relatives, connected
    # only through marriage, not connected; the degree table; and the
    # ambiguity count). This flag adds one INFO line per person with their
    # kinship degree/term and display name -- off by default because those
    # lines carry names. The census is measurement only: it changes no
    # person, relationship, request, or search-order behaviour.
    kinship_detail: bool = False

    # Kinship graph files. Every crawl writes ``<base>_kinship.csv`` (one
    # row per person with the MRCA degree/removal/term) and
    # ``<base>_kinship.dot`` (a spokes-only Graphviz star from the origin to
    # each blood and affinal relative) next to the other exports. Both are
    # personal-data artefacts -- they carry names -- so the flag exists to
    # suppress them for a run whose output leaves the machine. Suppression
    # changes no crawl behaviour, exactly like ``kinship_detail``.
    kinship_graph: bool = True

    @property
    def user_agent(self) -> str:
        contact = self.contact or "no contact info provided"
        return (
            "OdessaGenealogyResearchBot/0.1 "
            f"(personal, low-volume genealogical research; contact: {contact})"
        )

    @property
    def export_base_name(self) -> str:
        """The canonical per-run stem for every export file the CLI writes.

        ``cli.py`` builds every export filename from this one stem -- GEDCOM,
        linked GEDCOM, GraphML, DOT, PNG, CSV, the review index and the
        review documents/graphs dirs -- and the review verdicts sidecar
        lookup keys on it too: the sidecar that belongs to this run's own
        review export is exactly
        ``<output_dir>/<export_base_name>_review_verdicts.jsonl``.

        Computing it here (rather than inline in ``cli.py``, or duplicated
        again in ``crawl.py``) gives the derivation one canonical home so
        the export filenames and the sidecar path cannot drift apart.

        A pure derivation, deliberately free of validation: the CLI layer
        enforces non-empty given/surname, and no consumer benefits from a
        second check here.
        """
        return f"{self.surname}_{self.given_name}".replace(" ", "_")
