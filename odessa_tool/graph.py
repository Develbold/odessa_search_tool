"""The in-memory family graph: people, relationships, and family-group
derivation for GEDCOM export.

Backed by ``networkx.MultiDiGraph`` so multiple independent pieces of
evidence for the same relationship pair can coexist as separate edges
(each with its own confidence/source), rather than collapsing them. This
is also the object exported wholesale as GraphML/DOT/PNG -- the "graph of
all data" deliverable, distinct from the (confidence-gated) GEDCOM file.
"""

from __future__ import annotations

from collections import deque
from typing import Iterable

import networkx as nx

# A name carrying ``noqa: F401`` in the imports below is unused HERE and
# imported only so that ``graph.<name>`` keeps resolving for callers that
# predate the module split (tests, scripts). The marker is what stops
# ``ruff --fix`` deleting them.
from . import person_identity
from .graph_chronology import ChronologyMixin
from .graph_families import FamilyViewMixin
from .graph_identity import IdentityResolutionMixin
from .graph_identity_keys import (
    _COMPOSITE_SUFFIX_PREFIX,
    _canonical_identity_suffix,
    _composite_identity_suffix,  # noqa: F401
    _statement_identity_suffix,  # noqa: F401
    build_parent_statement,  # noqa: F401
)
from .graph_identity_merge import IdentityMergeMixin
from .graph_integrity import StructuralIntegrityMixin
from .graph_reconciliation import FamilyReconciliationMixin
from .graph_records import (
    _GENERATION_DELTA,
    _SUBJECT_IS_CHILD_ROLES,  # noqa: F401
    _SUBJECT_IS_PARENT_ROLES,  # noqa: F401
    IDENTITY_EVIDENCE_EXACT,  # noqa: F401
    IDENTITY_EVIDENCE_FRAGMENT,  # noqa: F401
    IDENTITY_EVIDENCE_UNION,  # noqa: F401
    MAX_DISTINCT_SPOUSES,  # noqa: F401
    MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS,  # noqa: F401
    MAX_PARENTS_PER_CHILD,  # noqa: F401
    DeferredParentChildClaim,
    Lineage,
    _symmetric_endpoint_order,  # noqa: F401
    build_relationship,  # noqa: F401
    logger,
)
from .graph_register_cells import RegisterCellMixin
from .graph_spouse_clusters import SpouseClusterMixin
from .graph_vital_agreement import (
    _CONFLICT_FIELD_LABELS,
    _DATE_FIELDS,
    _DEATH_FIELDS,
    _PLACE_FIELDS,
    _VITAL_FIELD_LABELS,  # noqa: F401
    CONFLICTING_YEAR_GAP_THRESHOLD,  # noqa: F401
    _birth_death_lifespan_allows,  # noqa: F401
    _cluster_spouses_by_birth,  # noqa: F401
    _date_disagreement_subject,
    _date_refines,
    _death_precedes_birth,  # noqa: F401
    _describe_conflict,
    _describe_death_disagreement,
    _describe_place_merge,
    _extract_year,
    _fact_positively_agrees_with_variant,  # noqa: F401
    _place_merge_note,
    _spouse_years_conflict,  # noqa: F401
)
from .models import (
    STATEMENT_FIELDS,
    FactSource,
    FactStatement,
    Person,
    Relationship,
    RelationType,
)
from .normalization import (
    VariantTable,
    canonical_place,
    normalize_display_casing,
    person_identity_key,
)


class PersonGraph(
    IdentityResolutionMixin,
    FamilyViewMixin,
    StructuralIntegrityMixin,
    SpouseClusterMixin,
    FamilyReconciliationMixin,
    IdentityMergeMixin,
    RegisterCellMixin,
    ChronologyMixin,
):
    def __init__(
        self,
        *,
        exact_suffix_identity_route: bool = True,
        source_less_mint_guard: bool = True,
        parent_statement_identity_guard: bool = True,
        agreeing_suffix_rejoin: bool = True,
        spouse_generation_conflict_guard: bool = True,
        ambiguous_parent_spouse_guard: bool = True,
        cross_row_family_guard: bool = True,
        atomic_row_attribution: bool = True,
        register_variant_dedup: bool = True,
        impossible_fact_withholding: bool = True,
    ) -> None:
        """``exact_suffix_identity_route`` is the M060/S03 routing rule's
        field rollback switch (see ``config.CrawlConfig``): with it True (the
        default) ``resolve_identity_suffix`` rejoins a fact that states its
        own birth data to an already-existing identity indexed under exactly
        that canonical suffix; with it False the pre-M060 default path is
        restored exactly -- the fact lands on the default identity.

        ``source_less_mint_guard`` is the M064/S03 mint guard's field rollback
        (see ``config.CrawlConfig``): with it True (the default) a fact that
        carries no source document cannot mint a competing identity -- the
        split is withheld and the fact routes to the existing default
        identity with an INV-03 note; with it False the pre-M064 minting is
        restored exactly (the source-less fact splits off its own node).

        ``parent_statement_identity_guard`` is the M068/S02 mint guard's
        field rollback (see ``config.CrawlConfig``): with it True (the
        default) ``resolve_child_identity_suffix_for_parent_conflict``
        compares the record's parent STATEMENTS (canonical names + the
        row's own stated birth data) when both sides state a complete pair,
        so a repeat mention that differs only by which duplicate parent
        node resolved mints no new identity; with it False the pre-M068
        D214 node-id comparison is restored exactly.

        ``agreeing_suffix_rejoin`` is the M069/S01 agreeing-suffix rejoin's
        field rollback (see ``config.CrawlConfig``): with it True (the
        default) a document-derived identity suffix (the within-document
        same-name split) is dropped when the unsuffixed DEFAULT identity
        already states positively agreeing birth data -- the suffix exists
        to keep two same-named rows of one document apart, not to mint a
        second node for a person the graph already holds. It also narrows
        ``resolve_identity_suffix``'s exact-suffix rejoin so an agreeing
        default is never shadowed by an already-minted split variant. With
        it False both behaviours are the pre-M069 ones exactly.

        ``spouse_generation_conflict_guard`` is the M069/S02 withhold guard's
        field rollback (see ``config.CrawlConfig``): with it True (the
        default) the crawl's marriage loop asks
        :meth:`spouse_generation_conflict` before recording a union and
        withholds one whose same-surname grooms stand in different
        generations within a year; with it False the loop records the union
        exactly as the pre-M069 crawl did. The predicate itself is always
        available -- the flag only decides whether the guard is applied.

        ``ambiguous_parent_spouse_guard`` is the M097/S01 (R188)
        ambiguous-parent-spouse withhold guard's field rollback (see
        ``config.CrawlConfig``): with it True (the default) a parent or
        spouse cell that carries no birth data of its own and whose row's
        own stated child data contradicts the identity the cell resolved to
        by shared name records no edge -- the crawl withholds the parent
        edge and the row's spouse pair, keeping both Person nodes with an
        INV-03 note; with it False the pre-M097 linking is restored exactly.
        The predicate lives in ``crawl_edge_withholding.py``; this flag is
        the one setting both the record-time and the register mother-cell
        site read.

        ``cross_row_family_guard`` is the M097/S02 (R189) cross-row family
        grouping guard's field rollback (see ``config.CrawlConfig``): with it
        True (the default) ``families()`` may put two recorded parents of one
        child in the same inferred family only when the parent-child edges
        that name them were stated in the same source scope (one register row,
        or one family-sheet block) or the two people are already a recorded
        spouse pair. A father cell from one row and a mother cell from another
        are never paired merely because a child carries an edge from each;
        each row's own parent keeps its own family, both nodes and both edges
        surviving (INV-03). With it False the pre-M097 union of every recorded
        parent is restored exactly.

        ``atomic_row_attribution`` is the M097/S03 (R190) per-row attribution
        guard's field rollback (see ``config.CrawlConfig``): with it True (the
        default) the crawl refuses a parent-child edge whose row states no
        birth data for the child while the child identity is dated by a
        DIFFERENT row and the row names its parent only by name -- the birth
        date and the parent identities never come from different rows. The
        child keeps its date and an INV-03 note, both Person nodes stay, and
        no edge (and therefore no exported family) is recorded. With it False
        the pre-M097 linking of that mixed-row shape is restored exactly. The
        predicate lives in ``crawl_edge_withholding.py``; this flag is the
        one setting the parent-child record-time site reads.

        ``register_variant_dedup`` is the M097/S04 (R191) parent-pair+birth
        identity key's field rollback (see ``config.CrawlConfig``): with it
        True (the default) a register row's child mention joins an identity
        already minted in this run whose recorded content is exactly the
        same (``person_identity.register_variant_identity_key``), so two
        volumes transcribing one child build ONE identity instead of a
        full family plus a half family. With it False the pre-M097 routing
        is restored exactly. The lookup lives in
        ``get_or_create_register_child``; the exact-equality rules live on
        the key itself.

        ``impossible_fact_withholding`` is the M097/S05 (R192) impossible-fact
        withholding's field rollback (see ``config.CrawlConfig``): with it
        True (the default) the full-date death-before-birth comparison and
        the birth-after-children retraction withhold the impossible FACT
        while the person, the other facts, the surviving edges and an
        otherwise-supported death stay (INV-03) -- a death-before-birth
        decision defers when the birth is the side the children prove
        false. With it False the pre-M097 behaviour is restored exactly.
        """
        self.exact_suffix_identity_route: bool = exact_suffix_identity_route
        self.source_less_mint_guard: bool = source_less_mint_guard
        self.parent_statement_identity_guard: bool = parent_statement_identity_guard
        self.agreeing_suffix_rejoin: bool = agreeing_suffix_rejoin
        self.spouse_generation_conflict_guard: bool = spouse_generation_conflict_guard
        self.ambiguous_parent_spouse_guard: bool = ambiguous_parent_spouse_guard
        self.cross_row_family_guard: bool = cross_row_family_guard
        self.atomic_row_attribution: bool = atomic_row_attribution
        self.register_variant_dedup: bool = register_variant_dedup
        self.impossible_fact_withholding: bool = impossible_fact_withholding
        # Parent-child edges a pass has WITHHELD (parent_id, child_id). A
        # withheld edge is not evidence the relationship is true, but its
        # disappearance must not be read as "this family is complete and all
        # of it follows the person's death" -- absence of evidence is not
        # evidence of absence. The death-before-family pass consults this
        # record so a withheld edge cannot suppress an otherwise-supported
        # death fact (M097/S05/R192). Re-adding the edge removes the record.
        self._withheld_parent_child_pairs: set[tuple[str, str]] = set()
        self.g: nx.MultiDiGraph = nx.MultiDiGraph()
        self._people: dict[str, Person] = {}
        self._identity_index: dict[tuple[str, str, str | None], str] = {}
        # Composite split suffixes currently registered in ``_identity_index``,
        # grouped by canonical (given, surname) (M080/S01 T02). The exact-
        # suffix rejoin must recognise a split identity minted under the
        # composite form (``_composite_identity_suffix``) even when the
        # repeat mention states only a subset of the datums the composite
        # encodes -- the per-name list keeps that lookup a dict get instead
        # of an identity-index scan on the no-conflict hot path. Written only
        # beside the two ``_identity_index`` write sites (new-person creation
        # and the post-crawl merge consolidation), never read by exporters.
        self._composite_suffixes: dict[tuple[str, str], list[str]] = {}
        # Name-independent source anchors (partially-named rows only):
        # anchor string -> person id. Purely additive beside
        # ``_identity_index`` -- a fact without an anchor never reads it, and
        # a non-matchable name still never enters the name index (D-08 /
        # INV-02). See ``get_or_create_person``.
        self._identity_anchor_index: dict[str, str] = {}
        # M097/S04 (R191): the parent-pair+birth key's mint-time bindings,
        # key digest -> person id (see ``get_or_create_register_child``).
        # Read-time-validated against ``_people`` and ``_identity_index``
        # -- a post-crawl identity merge cannot serve a stale binding, and
        # no version counter needs a bump (the ``_identity_anchor_index``
        # shape). The digest is opaque, so a log line can carry it
        # without a name or date (INV-05).
        self._register_variant_index: dict[str, str] = {}
        self._marriages: dict[frozenset[str], tuple[str | None, str | None]] = {}
        # Marriage provenance (R016/R031): per couple, the FactSource of
        # each marriage field that WON the merge -- recorded exactly when
        # the call's value is the one that survives, never for a losing
        # value, and only for fields the winning call actually supplied
        # provenance for (absent/None = honest gap, never fabricated).
        self._marriage_provenance: dict[frozenset[str], dict[str, FactSource]] = {}
        # A parent-child-only view, kept separate from self.g (which also
        # holds spouse/sibling edges that don't imply ancestry), so cycle
        # detection can run a plain reachability check on just descent.
        self._parent_child_graph: nx.DiGraph = nx.DiGraph()
        # Signed generation offset from the crawl subject, for everyone
        # reachable from them: +1 per step towards a parent, -1 towards a
        # child, unchanged across a spouse/sibling edge. Absent means
        # "no relationship path back to the subject" -- an unrelated
        # same-named person, not generation 0.
        self._generation: dict[str, int] = {}
        self._generation_root: str | None = None
        self._next_id: int = 1
        # Per-person, per-field citation tallies for the plurality policy
        # (T04): person_id -> field_name -> value_string -> set of document_urls
        # that cited that value. Populated only for _DATE_FIELDS via
        # merge_person_attrs when fact_sources carries a document_url.
        self._date_tallies: dict[str, dict[str, dict[str, set[str]]]] = {}
        # D085 memoization contract: these two counters are the invalidation
        # signal for the lazy lineage reachability sets (_lineage_* below)
        # and, via identity_version, for SearchQueue's per-version resolve
        # memo (search_order.py). Every mutation that can change what
        # lineage() returns or what a (given, surname) pair resolves to
        # must bump the matching counter at its own mutation site. Audited
        # for D085: the node-creating (and _identity_index-writing) paths
        # are get_or_create_person's new-person path and the post-crawl
        # identity merge (_merge_identity, which removes the merged
        # identity's index keys and leaves its survivor one canonical
        # entry, bumping both counters), the only ordinary edge-adding path
        # is add_relationship (the post-crawl pass also moves edges through
        # that same method),
        # re-anchoring the generation root is set_generation_root
        # (topology -- the root anchors every classification), and an
        # _identity_index entry is otherwise written once at creation.
        # merge_person_attrs / the date tallies need no
        # bump: no topology, no index change, and person_identity_key is a
        # pure function of the raw name. record_marriage bumps neither of
        # these -- it changes no node and no edge -- but it does bump
        # ``_marriage_version`` below, which keys the marriage-year
        # projection. Direct mutation of self.g /
        # _parent_child_graph / _identity_index outside the public methods
        # voids both memos silently.
        self._identity_version: int = 0
        self._topology_version: int = 0
        # A per-version index of the family edges (person -> spouse ids,
        # person -> child ids), built lazily by ``_family_index`` when
        # ``_family_index_version`` falls behind ``_topology_version``.
        # ``spouses_of``/``children_of`` scan every relationship, which is
        # fine for one call and quadratic for a pass that asks once per
        # person; the post-crawl consistency pass asks many times. Keyed on
        # the topology counter for the same D085 reason the lineage sets
        # are: every edge mutation bumps it, so a stale index can never be
        # served.
        self._family_index_version: int | None = None
        self._family_spouses: dict[str, list[str]] = {}
        self._family_children: dict[str, list[str]] = {}
        self._family_parents: dict[str, list[str]] = {}
        # M073/S01: person -> number of incident relationship ROWS (every
        # type, parallel evidence rows counted separately), built in the same
        # lazy pass as the family index and keyed on the same counter. The
        # duplicate-merge keeper tie-break asks for one person's edge count
        # inside a nested same-name-pair loop, where the old per-call
        # ``relationships()`` scan made the pass O(pairs x edges). Built from
        # the raw edge walk, so it counts ROWS exactly like ``_edge_count``
        # always has -- it is a count of evidence, not of distinct relatives,
        # and the keeper choice depends on that distinction staying put.
        self._family_edge_counts: dict[str, int] = {}
        # M073/S02: person -> [recorded marriage year, ...] (one entry per
        # recorded union endpoint, ``None`` when that union states no year),
        # rebuilt lazily by ``_recorded_marriage_years_by_person`` when
        # ``_marriage_years_version`` falls behind ``_marriage_version``.
        # The post-crawl passes project a person's dated family events once
        # per candidate (``_dated_family_event_years`` and its two siblings),
        # and building this map inside each of those calls made the pass
        # O(candidates x marriages). It needs its OWN counter, not
        # ``_topology_version``: ``record_marriage`` changes no edge (called
        # during the crawl, before any topology bump) and ``_move_marriage``
        # re-keys a union before its caller bumps topology, so a
        # topology-keyed memo could serve a stale key set in between. Every
        # ``_marriages`` mutation bumps ``_marriage_version`` -- the same
        # D085 rule the family/lineage indexes follow, applied to the one
        # projection that is not derived from edges.
        self._marriage_version: int = 0
        self._marriage_years_version: int | None = None
        self._marriage_years_by_person: dict[str, list[int | None]] = {}
        # M073/S02: person -> [recorded marriage year, ...] (one entry per
        # recorded union endpoint, ``None`` when that union states no year),
        # rebuilt lazily by ``_recorded_marriage_years_by_person`` when
        # ``_marriage_years_version`` falls behind ``_marriage_version``.
        # The post-crawl passes project a person's dated family events once
        # per candidate (``_dated_family_event_years`` and its two siblings),
        # and building this map inside each of those calls made the pass
        # O(candidates x marriages). It needs its OWN counter, not
        # ``_topology_version``: ``record_marriage`` changes no edge (called
        # during the crawl, before any topology bump) and ``_move_marriage``
        # re-keys a union before its caller bumps topology, so a
        # topology-keyed memo could serve a stale key set in between. Every
        # ``_marriages`` mutation bumps ``_marriage_version`` -- the same
        # D085 rule the family/lineage indexes follow, applied to the one
        # projection that is not derived from edges.
        self._marriage_version: int = 0
        self._marriage_years_version: int | None = None
        self._marriage_years_by_person: dict[str, list[int | None]] = {}
        # M081/S03: parent-child claims the crawl refused only because the
        # parent's currently recorded death precedes the child's birth. The
        # refusal depends on document order, so the exact edge is kept here
        # for the post-crawl retraction to reconsider once every stated
        # child is known. Consumed by reconcile_family_consistency; never
        # consulted by a lineage/kinship/export projection.
        self._deferred_parent_child_claims: list[DeferredParentChildClaim] = []
        # Fix 2/A': parent-cell sex claims recorded by the crawl's parent-
        # child loop. A register/family-sheet row labels the parent's sex via
        # its column (D-14), but that statement can be lost when the parent
        # identity is split off after it merged. The claim is applied by
        # reconcile_family_consistency AFTER the parent-cell shift repair
        # (sub-pass 5c), only where the parent is still unsexed -- so it can
        # never re-introduce a shifted cell's wrong label nor guess a sex the
        # repair deliberately left ambiguous. The claim carries the row's
        # FactSource so the applied sex keeps its citation (R015/R016)
        # rather than exporting as a source-less value. Consumed by
        # reconcile_family_consistency; never consulted by a
        # lineage/kinship/export projection.
        self._parent_cell_sex_claims: list[tuple[str, str, FactSource]] = []
        # lineage()'s per-version reachability sets, built lazily by
        # _rebuild_lineage_sets when _lineage_sets_version falls behind
        # _topology_version (two pcg traversals + one component walk per
        # topology bump, instead of two BFS + a non-view to_undirected()
        # deepcopy per call). Untouched by identity bumps: a new Person
        # starts unconnected, so membership of existing nodes cannot change
        # until an edge is added.
        self._lineage_sets_version: int | None = None
        self._lineage_ancestors: set[str] = set()
        self._lineage_descendants: set[str] = set()
        self._lineage_component: set[str] = set()
        # M027/S01 phase-1: the direct-ancestor person ids the crawl actually
        # searched during the ancestors-first ancestor climb (oldest-first).
        # Populated by crawl.run_crawl when strategy == "ancestors-first";
        # phase 2 (S02) re-anchors on the oldest members of this set.  Empty
        # under direct-first/bfs (phase 1 is not performed).
        self.direct_ancestors: set[str] = set()
        # M027/S02 phase-2: the ancestor-anchored downward sweep state.
        # ``_phase2_active`` flips true once ``activate_phase2`` has run
        # (only under ancestors-first, after the phase-1 climb drains);
        # ``_phase2_descendants`` is the descendant scope -- everyone
        # reachable downward from any direct ancestor via parent-child
        # edges -- and grows as the sweep discovers deeper descendants.
        # Empty and inactive under direct-first/bfs (phase 2 is not
        # performed), so their enqueue gates stay byte-identical.
        self._phase2_active: bool = False
        self._phase2_descendants: set[str] = set()

    @property
    def identity_version(self) -> int:
        """Bumped whenever a new Person is created (the only
        _identity_index mutation); the per-version key SearchQueue's resolve
        memo invalidates on (D085). Read-only -- the bump sites live on the
        mutation paths themselves."""
        return self._identity_version

    @property
    def topology_version(self) -> int:
        """Bumped by every graph-topology change (relationship edge or a
        re-anchored generation root); the version the lineage reachability
        sets are keyed on (D085). Read-only."""
        return self._topology_version

    def parent_child_view(self) -> nx.DiGraph:
        """The parent-child-only view (parent -> child), as a live graph.

        Read-only: callers must treat it as a view and never mutate it.
        Exposed so kinship.py can walk descent without reaching into the
        private attribute from another module (and without copying the
        graph per call). Every mutation goes through add_relationship /
        split paths, which keep this view in lockstep with the topology
        counter."""
        return self._parent_child_graph
    def person_stable_id(self, person: Person) -> str:
        """The path-independent content id for one person (M048/S04, D150).

        ``P<n>`` is the in-run handle (discovery/arrival order, renumbered
        on every re-crawl); this id is derived only from the person's
        exported content -- name key plus canonicalized birth/death data
        -- so a re-crawl that renumbers ``P<n>`` still resolves the same
        person. It is intentionally computed on demand from the person's
        *final* fields rather than cached at ``_new_id`` time: birth/death
        data arrives later through :meth:`merge_person_attrs`, and an id
        minted at creation would bind to an empty suffix.

        The canonicalization is :mod:`odessa_tool.person_identity`'s
        contract (its copy of ``_canonical_identity_suffix`` is pinned
        against ``graph_identity_keys``'s helper by the S03 property
        test). Any
        change to the canonical parts -- name key or the four
        disambiguating data fields -- must bump
        ``person_identity._IDENTITY_PAYLOAD_VERSION``; otherwise every
        previously minted cross-crawl binding silently points at a
        different person.
        """
        return person_identity.stable_person_id(
            person.primary_given,
            person.primary_surname,
            birth_year=person.birth_year,
            birth_place=person.birth_place,
            death_year=person.death_year,
            death_place=person.death_place,
        )

    def stable_id_collision_counts(self) -> dict[str, int]:
        """How many exported people share a ``person_stable_id`` with another.

        The stable id is derived from the name key plus birth/death data and
        nothing else, so two identities the graph keeps apart on *parentage*
        -- what the pair-aware parent-conflict split mints -- are
        content-identical and collide. The id's contract ("a re-crawl that
        renumbers ``P<n>`` still resolves the same person") is therefore not
        satisfiable from content alone for that population.

        Fixing it is not available cheaply: comparing names is forbidden
        (INV-02), and adding parentage to the payload would both change on
        later discovery and invalidate every binding already minted against
        the current ``_IDENTITY_PAYLOAD_VERSION``. So the collision is
        measured and reported, and a consumer that needs per-person identity
        reads ``P<n>`` within a run (docs/open_tasks.md section 119).

        Counts only -- never an id, a name or a value (INV-05)::

            {"people", "distinct_stable_ids", "colliding_stable_ids",
             "colliding_people", "largest_collision"}

        ``largest_collision`` is the biggest group's size, or 0 when none
        collide, so a single outlier group is visible behind the totals.
        """
        per_id: dict[str, int] = {}
        people = 0
        for person in self.people():
            people += 1
            stable_id = self.person_stable_id(person)
            per_id[stable_id] = per_id.get(stable_id, 0) + 1
        groups = [n for n in per_id.values() if n > 1]
        return {
            "people": people,
            "distinct_stable_ids": len(per_id),
            "colliding_stable_ids": len(groups),
            "colliding_people": sum(groups),
            "largest_collision": max(groups, default=0),
        }

    def _new_id(self) -> str:
        pid = f"P{self._next_id}"
        self._next_id += 1
        return pid

    def get_or_create_person(
        self, given: str, surname: str, variant_table: VariantTable, depth: int,
        identity_suffix: str | None = None, identity_anchor: str | None = None,
    ) -> Person:
        # ODESSA source text sometimes writes a name in ALL CAPS for
        # emphasis (e.g. a surname in narrative prose); undo that here,
        # at the single choke point every given/surname pair passes
        # through, so every downstream export sees ordinary title case.
        # Identity matching is unaffected -- person_identity_key already
        # normalizes case on its own.
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        # identity_suffix (typically a birth year) is folded into the
        # dedup key only when the caller explicitly supplies one -- e.g.
        # a child named after their own parent/grandparent within one
        # family sheet, or a split-off repeat mention -- to keep the two
        # apart. It never appears in any displayed/exported name, only
        # here as an index disambiguator. The suffix is canonicalized
        # first (_canonical_identity_suffix): suffixes arrive from
        # several producers stating the same person's disambiguating
        # birth data at different shapes (a full date vs the bare year,
        # a place with punctuation noise), and indexing the raw string
        # would mint one Person per stated shape for one real person.
        index_key = (key.given, key.surname, _canonical_identity_suffix(identity_suffix))

        # D-08 / INV-02: a key missing either name part is non-matchable.
        # Never read from or write to _identity_index for such a key; two
        # rows that share only a surname (or only a given name) must always
        # create separate nodes, never collapse into one Person.
        #
        # A non-matchable identity can still be *identified* -- not by its
        # name, but by the name-independent source anchor its own row
        # carries (docs/open_tasks.md section 12's reopening condition: a
        # film number / register line / family-sheet row). That is the one
        # thing the anchor index does: the SAME source row's facts (its own
        # person mention and the parent-child edges it emits) resolve to one
        # Person, while two different placeholder rows keep two nodes. The
        # anchor index is never consulted for a fact without an anchor, so
        # pre-existing identity behaviour is byte-identical.
        anchor_id = self._identity_anchor_index.get(identity_anchor) if identity_anchor else None
        if anchor_id is not None:
            person = self._people[anchor_id]
            person.given_names.add(given)
            person.surnames.add(surname)
            person.depth_discovered = min(person.depth_discovered, depth)
            return person

        if key.is_matchable:
            existing_id = self._identity_index.get(index_key)
            if existing_id:
                person = self._people[existing_id]
                person.given_names.add(given)
                person.surnames.add(surname)
                person.depth_discovered = min(person.depth_discovered, depth)
                # A caller that supplied an anchor gets it registered even
                # when the name index answered first, so a later fact from
                # the same source row resolves through the anchor too.
                if identity_anchor:
                    self._identity_anchor_index[identity_anchor] = person.id
                return person

        person = Person(
            id=self._new_id(),
            primary_given=given,
            primary_surname=surname,
            given_names={given},
            surnames={surname},
            depth_discovered=depth,
        )
        if identity_suffix:
            person.notes.append(
                "Identity kept distinct from another same-named person (disambiguated by birth/"
                "death data or register parent columns) -- verify this split is correct."
            )
        self._people[person.id] = person
        if key.is_matchable:
            self._identity_index[index_key] = person.id
            canonical_suffix = index_key[2]
            if (
                canonical_suffix is not None
                and canonical_suffix.startswith(_COMPOSITE_SUFFIX_PREFIX)
            ):
                siblings = self._composite_suffixes.setdefault(
                    (key.given, key.surname), [],
                )
                if canonical_suffix not in siblings:
                    siblings.append(canonical_suffix)
        if identity_anchor:
            self._identity_anchor_index[identity_anchor] = person.id
        self.g.add_node(person.id)
        # D085: bumped at the END of the new-person path -- the only
        # _identity_index write in the codebase (and only when matchable,
        # but a non-matchable new node is bumped too: one simple bump
        # point on the one node-creation path; the wasted resolve-memo
        # clear costs one O(distinct pending names) rebuild and can never
        # produce a wrong answer). The existing-person return above never
        # bumps: it only widens given_names/surnames and lowers
        # depth_discovered, none of which change resolution.
        self._identity_version += 1
        return person

    def _register_variant_key(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        birth_date: str | None,
        birth_place: str | None,
        parent_pair: Iterable[tuple[str, str]],
    ) -> "person_identity.RegisterVariantIdentityKey | None":
        """The M097/S04 (R191) parent-pair+birth key for one child mention,
        or ``None`` -- with the field rollback (``register_variant_dedup``)
        off, or whenever the mention lacks a part the key needs, in both
        cases keeping the historic minting exactly."""
        if not self.register_variant_dedup:
            return None
        return person_identity.register_variant_identity_key(
            given,
            surname,
            birth_date=birth_date,
            birth_place=birth_place,
            parent_pair=parent_pair,
            variant_table=variant_table,
        )

    def get_or_create_register_child(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        depth: int,
        identity_suffix: str | None = None,
        *,
        birth_date: str | None = None,
        birth_place: str | None = None,
        parent_pair: Iterable[tuple[str, str]] = (),
        identity_anchor: str | None = None,
    ) -> Person:
        """Get-or-create one register row's child, keyed on its own content
        (M097/S04, R191).

        Two volumes transcribing one child under two document-local suffixes
        otherwise mint it twice, and the half that keeps one parent exports
        as a half family the post-crawl merges cannot repair (see
        :class:`person_identity.RegisterVariantIdentityKey` for the
        measured shape). So the rejoin happens here, at mint time: a
        mention whose stated content (name key, FULL birth date, birth
        place, two parent names) matches an identity already minted in
        this run joins it via :meth:`get_or_create_person` with that
        identity's own index suffix, so the ordinary bookkeeping happens
        exactly as it does for any repeat mention.

        Additive by construction (the INV-02 argument): the key is only
        ever CONSULTED, never used to mint -- no key, no binding or a
        stale binding keeps the historic path, and exact canonical
        equality only, never similarity and never a tolerance. A binding
        is validated at read time against ``_people`` and the identity
        index; idempotent. One name-free INFO ledger line (person id plus
        a truncated opaque digest) records the rejoin (INV-05)."""
        key = self._register_variant_key(
            given, surname, variant_table, birth_date, birth_place, parent_pair,
        )
        if key is not None:
            bound_id = self._register_variant_index.get(key.stable_id)
            if bound_id is not None:
                bound_key = (
                    self.identity_index_key_for_person(bound_id)
                    if bound_id in self._people
                    else None
                )
                if bound_key is not None:
                    logger.info(
                        "[register-variant] action=rejoin "
                        "reason=same-name-birth-date-place-parent-pair "
                        "person=%s key=%s",
                        bound_id,
                        key.stable_id[:12],
                    )
                    return self.get_or_create_person(
                        given, surname, variant_table, depth,
                        identity_suffix=bound_key[2],
                        identity_anchor=identity_anchor,
                    )
                self._register_variant_index.pop(key.stable_id, None)
        person = self.get_or_create_person(
            given, surname, variant_table, depth,
            identity_suffix=identity_suffix,
            identity_anchor=identity_anchor,
        )
        if key is not None:
            self._register_variant_index[key.stable_id] = person.id
        return person

    def _add_date_tally(
        self, person_id: str, field_name: str, value: str, url: str | None
    ) -> None:
        if url is None:
            return
        (
            self._date_tallies
            .setdefault(person_id, {})
            .setdefault(field_name, {})
            .setdefault(value, set())
            .add(url)
        )

    def _date_tally_count(self, person_id: str, field_name: str, value: str) -> int:
        count = len(
            self._date_tallies.get(person_id, {}).get(field_name, {}).get(value, set())
        )
        return max(1, count)

    def _format_date_disagreement_note(
        self,
        field_name: str,
        existing: str,
        new_value: str,
        values_str: str,
        verdict: str,
    ) -> str:
        """Render a plurality-policy date note whose label matches what
        actually disagrees (M050/S05).

        The tally text (``values_str``) and the keeping/swapped verdict are
        unchanged from the reviewed M006/D075 policy; only the field label and
        the leading phrase follow the day/month/year split. ``year unclear``
        is stated as its own sentence because it is a data gap, not a
        component difference.
        """
        label, detail = _date_disagreement_subject(
            field_name, existing, new_value, death_wording=field_name in _DEATH_FIELDS,
        )
        detail_clause = f" ({detail})" if detail and detail != "year unclear" else ""
        unclear_sentence = " Year unclear." if detail == "year unclear" else ""
        return (
            f"Sources disagree on {label}{detail_clause}: {values_str} -- "
            f"{verdict}.{unclear_sentence} Verify against the source documents."
        )

    def _record_statement(
        self,
        person: "Person",
        field_name: str,
        value: object,
        new_source: "FactSource | None",
    ) -> "FactStatement":
        """Append one arriving document's claim to the person's statement
        store (M065/S01, D195).

        Called before the merge's winner policy runs, so a value that
        loses -- a less precise date, a conflicting place, a losing
        plurality challenger, a split identity's rejected place -- is
        still recorded with the document that stated it.  Appending never
        moves the winner; the caller points the field separately and only
        when today's policy would have stored that value.

        The statement's value is the spelling the field itself stores:
        places use their canonical naming (the same `canonical_place` the
        first-set write applies), every other field its raw value.  A
        claim arriving without a `FactSource` is recorded source-less
        (empty `document_url`), exactly the provenance-less copy
        semantics today's write had.
        """
        if field_name in _PLACE_FIELDS:
            model_value = canonical_place(value)
            if not model_value:
                model_value = value
        else:
            model_value = value
        document_url = new_source.document_url if new_source is not None else ""
        evidence = (new_source,) if new_source is not None else ()
        return person._append_statement(
            field_name,
            model_value,
            document_url=document_url,
            evidence=evidence,
        )

    def _apply_date_plurality(
        self,
        person: "Person",
        person_id: str,
        field_name: str,
        existing: str,
        new_value: str,
        new_source: "FactSource | None",
    ) -> str | None:
        """Plurality citation policy for a day/month disagreement or within-
        threshold year difference that does not trigger an identity split.

        Two tiers, both inside the existing tally machinery:

        - Same stated year (or a shape from which no year can be read):
          per-value citation counts exactly as the M006 policy defined
          them -- raw value strings, the anonymous-1 floor on the count,
          and the reviewed note that names no documents. This tier owns
          day/month disagreements between two shapes of one year.
        - Differing stated years (D075): a corroboration vote keyed by
          the machinery's own _extract_year -- every value ever cited
          for the field groups by the year it states, each year's vote
          is the number of distinct document_urls that stated it in any
          shape (same anonymous-1 floor per value), and a challenger
          year with strictly more sources than the incumbent year's
          swaps in the tipper's value and citation (R016 winner-record
          rule, unchanged). This is the year dimension of the same
          plurality idea: two documents stating one year at two shapes
          ("18 Jan 1908" and bare "1908") corroborate that year, so a
          first-stated outlier year ("1906") cannot keep the field just
          because the shapes never tallied together.

        Ties keep the incumbent in both tiers (no oscillation). Returns
        the replacement note (always non-None when field_name is a date
        label), listing every cited value: the same-year tier with its
        source count and verdict exactly as reviewed (M006, byte-for-
        byte, no document names); the year-vote tier additionally names
        every citing document URL and the winning year's corroboration,
        so the agreeing source cluster a reviewer must judge (including
        a unanimous-but-wrong one) is visible in the note. The
        'Sources disagree on {label}: ' prefix is kept intact so
        review_replay.parse_warning_note continues to recognise it."""
        label = _CONFLICT_FIELD_LABELS.get(field_name)
        if label is None:
            return None
        challenger_url = new_source.document_url if new_source else None
        # The challenger's own statement: merge_person_attrs appended it
        # before calling here, so this resolves the recorded claim rather
        # than minting a second one.  A caller that reached here without
        # that append still gets a correct record through the same helper.
        challenger_statement = self._record_statement(
            person, field_name, new_value, new_source
        )
        self._add_date_tally(person_id, field_name, new_value, challenger_url)

        incumbent_year = _extract_year(existing)
        challenger_year = _extract_year(new_value)

        def _unit(n: int) -> str:
            return "source" if n == 1 else "sources"

        if (
            incumbent_year is None
            or challenger_year is None
            or incumbent_year == challenger_year
        ):
            # Tier 1 -- per-value plurality, byte-for-byte the reviewed M006
            # policy: raw value strings, anonymous-1 floor, no document names.
            incumbent_count = self._date_tally_count(person_id, field_name, existing)
            challenger_count = self._date_tally_count(person_id, field_name, new_value)
            field_tallies = self._date_tallies.get(person_id, {}).get(field_name, {})
            all_values: set[str] = set(field_tallies.keys()) | {existing, new_value}

            def _fmt(v: str) -> str:
                n = self._date_tally_count(person_id, field_name, v)
                return f"{v!r} ({n} {_unit(n)})"

            sorted_vals = sorted(
                all_values,
                key=lambda v: (-self._date_tally_count(person_id, field_name, v), v),
            )
            values_str = ", ".join(_fmt(v) for v in sorted_vals)

            if challenger_count > incumbent_count:
                person._set_winner(field_name, challenger_statement.statement_id)
                if new_source is not None:
                    person.fact_provenance[field_name] = new_source
                verdict = f"swapped to plurality value {new_value!r}"
            elif incumbent_count > 1:
                verdict = "keeping the plurality value"
            else:
                verdict = "keeping the first"

            return self._format_date_disagreement_note(
                field_name, existing, new_value, values_str, verdict,
            )

        # Tier 2 -- differing stated years (D075): the corroboration vote.
        # Votes come off the existing value -> set(url) tallies, grouped by
        # the year each value states (plus the current incumbent and this
        # challenger, which may not be tally keys when no FactSource ever
        # carried a URL for them); each year's vote is the max(1, len(urls))
        # anonymous-1 floor _date_tally_count already applies.
        tallied = self._date_tallies.get(person_id, {}).get(field_name, {})
        stated_values = list(tallied.keys())
        for v in (existing, new_value):
            if v not in stated_values:
                stated_values.append(v)
        year_group_urls: dict[int, set[str]] = {}
        for v in stated_values:
            year_group_urls.setdefault(_extract_year(v), set()).update(tallied.get(v, ()))

        def _year_votes(v: str) -> int:
            return max(1, len(year_group_urls.get(_extract_year(v), ())))

        incumbent_votes = _year_votes(existing)
        challenger_votes = _year_votes(new_value)

        def _fmt(v: str) -> str:
            n = self._date_tally_count(person_id, field_name, v)
            entry = f"{v!r} ({n} {_unit(n)}"
            urls = sorted(tallied.get(v, ()))
            if urls:
                entry += ": " + ", ".join(urls)
            return entry + ")"

        def _year_rank(v: str) -> tuple[int, int]:
            year = _extract_year(v)
            # Most-corroborated year first; ties read chronologically;
            # a value with no readable year (a bystander) sorts last.
            return (1, year) if year is not None else (2, 0)

        sorted_vals = sorted(
            stated_values,
            key=lambda v: (
                -_year_votes(v),
                _year_rank(v),
                -self._date_tally_count(person_id, field_name, v),
                v,
            ),
        )
        values_str = ", ".join(_fmt(v) for v in sorted_vals)

        if challenger_votes > incumbent_votes:
            person._set_winner(field_name, challenger_statement.statement_id)
            if new_source is not None:
                person.fact_provenance[field_name] = new_source
            verdict = (
                f"swapped to plurality value {new_value!r} "
                f"(year {challenger_year} corroborated by "
                f"{challenger_votes} {_unit(challenger_votes)} vs {incumbent_votes})"
            )
        elif incumbent_votes > 1:
            verdict = "keeping the plurality value"
        else:
            verdict = "keeping the first"

        return self._format_date_disagreement_note(
            field_name, existing, new_value, values_str, verdict,
        )

    def merge_person_attrs(
        self,
        person_id: str,
        sources: list[str] | None = None,
        notes: list[str] | None = None,
        surnames: list[str] | None = None,
        fact_sources: dict[str, FactSource] | None = None,
        **scalar_attrs,
    ) -> None:
        person = self._people[person_id]
        if sources:
            for s in sources:
                if s and s not in person.sources:
                    person.sources.append(s)
        if notes:
            for n in notes:
                if n and n not in person.notes:
                    person.notes.append(n)
        if surnames:
            for s in surnames:
                if s:
                    person.surnames.add(normalize_display_casing(s))
        for field_name, value in scalar_attrs.items():
            if not value:
                continue
            # Provenance (R016): recorded exactly when a value wins the
            # merge -- first-set, a date refinement, or a plurality swap
            # that replaces it. An equal, conflicting, or place-merged
            # second value never overwrites the incumbent's provenance (the
            # citation must name the document whose value actually survives);
            # a field absent from fact_sources (or None there) records
            # nothing and overwrites nothing -- the honest-gap case,
            # exported without a SOUR citation rather than a fabricated one.
            new_source = fact_sources.get(field_name) if fact_sources else None
            existing = getattr(person, field_name, None)
            if field_name not in STATEMENT_FIELDS:
                # A plain scalar beside the derived vitals (today only
                # death_kind, which duplicates death_context.kind). It has
                # no statement store and keeps today's first-set
                # assignment; a second value never overwrote it anyway
                # (its label is absent from _CONFLICT_FIELD_LABELS, so the
                # conflict/plurality branches below produce nothing).
                if not existing:
                    setattr(person, field_name, value)
                continue
            # M065/S01: record the arriving document's claim before the
            # winner policy runs, so a value that loses -- a less precise
            # date, a conflicting place, a losing plurality challenger, a
            # split identity's rejected place -- stays on the record with
            # the document that stated it (D195). Appending never moves
            # the winner; the branches below do, exactly where today's
            # write happened.
            incoming = self._record_statement(
                person, field_name, value, new_source
            )
            if not existing:
                # Places are stored under their canonical naming (the
                # first-listed spelling from the curated place groups), so
                # the export names a village the way the reviewed list
                # declares it -- _record_statement appended exactly that
                # spelling as the winner's value. Person names are NOT
                # canonicalized here: they keep their source spelling.
                if field_name in _PLACE_FIELDS:
                    note = _place_merge_note(field_name, value)
                    if note and note not in person.notes:
                        person.notes.append(note)
                person._set_winner(field_name, incoming.statement_id)
                if new_source is not None:
                    person.fact_provenance[field_name] = new_source
                    if field_name in _DATE_FIELDS:
                        self._add_date_tally(
                            person_id, field_name, value, new_source.document_url
                        )
                continue
            if value == existing:
                if field_name in _DATE_FIELDS and new_source is not None:
                    self._add_date_tally(
                        person_id, field_name, existing, new_source.document_url
                    )
                continue  # incumbent's value and provenance both kept
            if field_name in _DATE_FIELDS and _date_refines(existing, value):
                # Same date, stated more precisely. Migrate the incumbent's
                # tally to the refined value key so future challengers
                # compare against the right count.
                if new_source is not None:
                    p_tallies = self._date_tallies.setdefault(person_id, {})
                    f_tallies = p_tallies.setdefault(field_name, {})
                    old_tally = f_tallies.pop(existing, set())
                    old_tally.add(new_source.document_url)
                    f_tallies[value] = old_tally
                person._set_winner(field_name, incoming.statement_id)
                if new_source is not None:
                    person.fact_provenance[field_name] = new_source
                # A refiner without provenance of its own leaves the
                # incumbent's citation in place rather than clearing it:
                # overwriting nothing is the honest choice when the more
                # precise value carries no text to attribute.
                continue
            if field_name in _DATE_FIELDS and _date_refines(value, existing):
                # The new value is less precise than the incumbent (the
                # incumbent already states this date at higher resolution):
                # silently discard, no note, no tally change.
                continue
            # A second, different value for a field that's already set.
            # M042/S05 (C1): a split identity keeps its own birth place.
            # The split itself was established by the record's own birth
            # data, so the place that split states is the identity's anchor;
            # a later document's conflicting place must not replace it (and
            # the value that loses stays visible as an evidence note). An
            # UNSPLIT same-named node keeps the ordinary honest-conflict note
            # below -- the guard narrows the split case only.
            if (
                field_name in _PLACE_FIELDS
                and self._is_split_identity(person_id)
                and _describe_conflict(field_name, existing, value) is not None
            ):
                label = _CONFLICT_FIELD_LABELS[field_name]
                source = (
                    new_source.document_url if new_source is not None
                    else "another document"
                )
                split_note = (
                    f"Split identity keeps its own {label} {existing!r}; ignored "
                    f"conflicting {label} {value!r} from {source} -- this identity "
                    "was split on birth data."
                )
                if split_note not in person.notes:
                    person.notes.append(split_note)
                continue
            # Far-year differences are flagged as a possible merged identity
            # (INV-02/INV-03) but never split here -- that is
            # resolve_identity_suffix's job.  Day/month disagreements and
            # within-threshold year differences apply the plurality policy:
            # track citation counts, swap to the majority value when the
            # challenger's distinct-document count exceeds the incumbent's,
            # and replace the per-field note with the updated tally summary.
            # Place-field disagreements leave a merge note unchanged.
            conflict_note = _describe_conflict(field_name, existing, value)
            if conflict_note is not None and field_name in _DEATH_FIELDS:
                # M047/S03: a death-only discrepancy on an identity already
                # merged here is a source disagreement, never a
                # merged-identity signal. Name + birth data (kept above) are
                # the identity anchors; both resolve-layer death splits (the
                # M032 death-before-birth impossibility and M050/S03's two
                # distinct dated death events) already happened in
                # resolve_identity_suffix before this merge. When the
                # death-year note cannot be stated in date form the plurality
                # path below still records a disagreement (and never the
                # merged-identity note).
                conflict_note = _describe_death_disagreement(field_name, existing, value)
            if conflict_note is None and field_name in _DATE_FIELDS:
                plurality_note = self._apply_date_plurality(
                    person, person_id, field_name, existing, value, new_source
                )
                if plurality_note:
                    # Replace, never accumulate, the one per-field disagreement
                    # note. The label can switch between "birth year" and
                    # "birth date" as later values differ on another
                    # component, so remove both spellings for this field.
                    prefixes = (
                        ("Sources disagree on death date", "Sources disagree on death year")
                        if field_name in _DEATH_FIELDS
                        else ("Sources disagree on birth date", "Sources disagree on birth year")
                    )
                    person.notes = [
                        n for n in person.notes if not n.startswith(prefixes)
                    ]
                    person.notes.append(plurality_note)
                continue
            if conflict_note is None and field_name in _PLACE_FIELDS:
                conflict_note = _describe_place_merge(field_name, existing, value)
            if conflict_note and conflict_note not in person.notes:
                person.notes.append(conflict_note)

    def record_marriage(
        self, person_a_id: str, person_b_id: str, year: str | None, place: str | None,
        fact_sources: dict[str, FactSource] | None = None,
    ) -> None:
        if not year and not place:
            return
        key = frozenset({person_a_id, person_b_id})
        existing_year, existing_place = self._marriages.get(key, (None, None))
        canonical = canonical_place(place) if place else None
        self._marriages[key] = (existing_year or year, existing_place or canonical)
        # M073/S02: the marriage-year projection is keyed on this counter.
        self._marriage_version += 1
        # Provenance (R016), mirroring merge_person_attrs' winner-record
        # rule: recorded exactly when this call's value wins the merge --
        # here that means the slot was empty, since marriage merging is
        # first-set only (no date-refinement path). A call whose value
        # loses never replaces the incumbent's provenance, and a winning
        # field absent from fact_sources (or None there) records nothing
        # and overwrites nothing -- the honest-gap case, exported without
        # a citation rather than a fabricated one.
        if fact_sources:
            for field_name, value, existing_value in (
                ("marriage_year", year, existing_year),
                ("marriage_place", place, existing_place),
            ):
                new_source = fact_sources.get(field_name)
                if value and not existing_value and new_source is not None:
                    self._marriage_provenance.setdefault(key, {})[field_name] = new_source

    def recorded_marriages(self) -> list[tuple[str, str, str | None, str | None, dict[str, FactSource]]]:
        """Every recorded marriage, in a deterministic order, with the
        provenance of each field a winning call supplied.

        Returns one ``(person_a_id, person_b_id, marriage_year,
        marriage_place, fact_sources)`` tuple per recorded marriage: the
        id pair is sorted within itself and the list is sorted, so a
        downstream export stays byte-deterministic regardless of the
        order record_marriage happened to be called in. The provenance
        dict is a copy -- mutating a returned dict must not corrupt the
        graph. Every recorded marriage is included, whatever the
        structural-family confidence that produced it: the review
        session covers all derivations, confident and not.
        """
        rows = []
        for key, (year, place) in self._marriages.items():
            ids = sorted(key)
            person_a = ids[0]
            person_b = ids[1] if len(ids) > 1 else ids[0]
            rows.append((person_a, person_b, year, place, dict(self._marriage_provenance.get(key, {}))))
        rows.sort(key=lambda row: (row[0], row[1]))
        return rows

    def would_create_cycle(self, parent_id: str, child_id: str) -> bool:
        """Would a parent_id -> child_id parent-child edge make someone
        their own ancestor? True if child_id is already recorded as an
        ancestor of parent_id (a path child_id -> ... -> parent_id
        already exists in the parent-child-only graph), which is only
        possible from a real document contradiction or -- far more
        commonly -- two distinct same-named people (e.g. across
        generations) having been merged into one Person by name-only
        identity matching."""
        if parent_id == child_id:
            return True
        if not self._parent_child_graph.has_node(child_id) or not self._parent_child_graph.has_node(parent_id):
            return False
        return nx.has_path(self._parent_child_graph, child_id, parent_id)

    def set_generation_root(self, person_id: str) -> None:
        """Anchor generation counting on the crawl subject, who is
        generation 0 by definition. Everyone else is placed relative to
        them as relationship edges arrive."""
        self._generation_root = person_id
        # D085: unconditional bump -- the root anchors every lineage()
        # classification ("self" vs everything else, and which component
        # the reachability sets are rooted at), so re-anchoring is a
        # topology change as far as the lineage sets are concerned.
        self._topology_version += 1
        self._assign_generation(person_id, 0)

    def generation(self, person_id: str) -> int | None:
        """This person's generation offset from the crawl subject, or
        None if no chain of relationships reaches them."""
        return self._generation.get(person_id)

    def _generation_neighbours(self, person_id: str):
        """(neighbour id, generation delta) for every relationship edge
        touching ``person_id``, in both directions -- an edge is just as
        walkable from its child end as from its parent end."""
        for other in self.g.successors(person_id):
            for _, data in self.g.get_edge_data(person_id, other).items():
                yield other, _GENERATION_DELTA[data["rel"].type]
        for other in self.g.predecessors(person_id):
            for _, data in self.g.get_edge_data(other, person_id).items():
                yield other, -_GENERATION_DELTA[data["rel"].type]

    def _assign_generation(self, person_id: str, generation: int) -> None:
        """Place ``person_id`` and everyone reachable from them who has
        no generation yet.

        First placement wins: this corpus contradicts itself often enough
        (the same name used across generations) that a later path back to
        the subject can disagree, and re-deriving on every edge would let
        one bad link shift a whole branch. A person is therefore assigned
        exactly once, which also keeps the total propagation work across
        a crawl linear in the size of the graph."""
        if person_id in self._generation:
            return
        self._generation[person_id] = generation
        pending = deque([person_id])
        while pending:
            current = pending.popleft()
            current_generation = self._generation[current]
            for other, delta in self._generation_neighbours(current):
                if other not in self._generation:
                    self._generation[other] = current_generation + delta
                    pending.append(other)

    def count_relatives(self, max_generations: int) -> int:
        """How many people are relatives of the crawl subject: reachable
        from them by some chain of relationships, and no more than
        ``max_generations`` above them. Descendants are not bounded here
        -- that is what the tree-search depth is for.

        Deliberately not ``len(connected_people(root))``, which counts
        the whole connected component and so grows to most of the corpus
        once marriages have welded the village's families together."""
        return sum(1 for gen in self._generation.values() if gen <= max_generations)

    def within_generation_limit(self, person_id: str, max_generations: int) -> bool:
        """Is this person close enough to the subject to be worth
        searching? Someone with no generation yet has no known path back
        to the subject at all, so there is nothing to be beyond the limit
        -- they are allowed through, and bounded by the tree-search depth
        like everyone else."""
        generation = self._generation.get(person_id)
        return generation is None or generation <= max_generations

    def descendants_of(self, person_ids: Iterable[str]) -> set[str]:
        """Every node reachable downward from any of ``person_ids`` via
        parent-child edges (the transitive closure over the
        parent-child-only graph).  Used by phase 2 (M027/S02) to compute
        the ancestor-anchored descendant scope from the collected direct
        ancestors.  Purely read-only on the pcg -- no memo bump needed
        (nothing here changes topology or identity)."""
        result: set[str] = set()
        stack = list(person_ids)
        while stack:
            pid = stack.pop()
            for child in self._parent_child_graph.successors(pid):
                if child not in result:
                    result.add(child)
                    stack.append(child)
        return result

    def activate_phase2(self) -> None:
        """M027/S02: re-anchor on the collected direct ancestors and mark
        the ancestor-anchored downward sweep active.

        Computes ``_phase2_descendants`` as everyone currently reachable
        downward from ``direct_ancestors`` via parent-child edges, then
        flips ``_phase2_active`` so ``is_phase2_descendant`` (and, through
        it, SearchQueue's classification and ``crawl_gating``'s enqueue
        gates)
        start consulting the ancestor-anchored scope instead of
        root-relative lineage.  Idempotent: a second call is a no-op.  The
        scope grows afterward as ``add_relationship`` links a descendant
        parent to a newly-discovered child.

        Does not bump ``_topology_version``: activation changes no node,
        edge or generation root -- it only computes a read-only reachable
        set, and the phase-2 classification lives outside the lineage
        memo (which stays root-relative)."""
        if self._phase2_active:
            return
        self._phase2_descendants = self.descendants_of(self.direct_ancestors)
        self._phase2_active = True

    def is_phase2_descendant(self, person_id: str) -> bool:
        """True only while phase 2 is active and ``person_id`` is a
        descendant of the collected direct-ancestor set -- the
        ancestor-anchored classification, distinct from root-relative
        ``lineage()`` (a root sibling like August is ``"collateral"`` by
        lineage but a phase-2 descendant).  Always False under
        direct-first/bfs and before ``activate_phase2`` runs."""
        return self._phase2_active and person_id in self._phase2_descendants

    def lineage(self, person_id: str) -> Lineage:
        """Classify ``person_id`` relative to the crawl root using
        parent-child reachability only.

        Spouse and sibling edges never confer ancestry: a sibling of the
        root is ``"collateral"``, not ``"ancestor"``, regardless of any
        generation label. The generation number is deliberately not
        consulted because it conflates an uncle (generation +1, same as a
        parent) with a direct ancestor.

        ``"unconnected"`` is an honest "no known parent-child path yet" --
        a normal state during an incomplete crawl. S02 must keep this
        distinct from ``"collateral"``: ``"unconnected"`` means *no
        parent-child edge at all*, while ``"collateral"`` means *reachable
        via a shared ancestor or lateral edge, but not on the direct
        line*.

        D085 per-version precompute: after those two checks, the answer
        comes from three *root-centric reachability sets* built lazily by
        _rebuild_lineage_sets whenever _topology_version has moved since
        they were last built -- two pcg traversals (ancestors/descendants
        of the root) plus one component walk on the undirected view, once
        per topology bump instead of two nx.has_path BFS and a full
        non-view to_undirected() deepcopy per call. The self-check must
        stay FIRST: nx.ancestors/nx.descendants exclude the source node,
        so a cycle containing the root would otherwise fall through to the
        collateral set (component membership includes the root).
        Ancestor membership is checked before descendant membership so a
        node on a forced pcg cycle classifies as it always did ("ancestor",
        matching the old has_path(pcg, person_id, root)-first priority).
        Invalidation contract for future mutation paths: any code that
        adds a node, edge, or re-anchors the generation root must bump
        _topology_version at the site that performs the change (and node
        creation bumps _identity_version, for SearchQueue's resolve
        memo), or every memo silently serves stale classifications.
        """
        root = self._generation_root
        if root is None:
            return "unconnected"
        if person_id == root:
            return "self"
        if self._lineage_sets_version != self._topology_version:
            self._rebuild_lineage_sets(root)
        if person_id in self._lineage_ancestors:
            return "ancestor"
        if person_id in self._lineage_descendants:
            return "descendant"
        if person_id in self._lineage_component:
            return "collateral"
        return "unconnected"

    def _rebuild_lineage_sets(self, root: str) -> None:
        """The one D085 lineage-memo rebuild: three root-centric
        reachability sets, keyed to self._topology_version. nx.ancestors /
        nx.descendants RAISE NetworkXError when the root is not a pcg node
        (e.g. a root reached only by spouse/sibling welds), so the
        pcg.has_node(root) guard the old per-call formula carried stays as
        the emptiness branch -- a root outside the pcg makes every other
        person collateral-or-unconnected via the component walk alone."""
        pcg = self._parent_child_graph
        if pcg.has_node(root):
            self._lineage_ancestors = nx.ancestors(pcg, root)
            self._lineage_descendants = nx.descendants(pcg, root)
        else:
            self._lineage_ancestors = set()
            self._lineage_descendants = set()
        # The same view-based walk connected_people() uses -- no deepcopy.
        # root is always a node of self.g (set_generation_root walks
        # self.g.successors on it), so the view walk cannot miss it.
        self._lineage_component = nx.node_connected_component(
            self.g.to_undirected(as_view=True), root
        )
        self._lineage_sets_version = self._topology_version

    def relation_types_between(self, person_a_id: str, person_b_id: str) -> set[str]:
        """Every relationship type already recorded between these two
        people, checking both edge directions -- parent-child is stored
        directionally (parent -> child), while spouse/sibling are
        conceptually symmetric but still only ever stored one way."""
        types: set[str] = set()
        for _, data in self.g.get_edge_data(person_a_id, person_b_id, default={}).items():
            types.add(data["rel"].type)
        for _, data in self.g.get_edge_data(person_b_id, person_a_id, default={}).items():
            types.add(data["rel"].type)
        return types

    def resolve_relation_type_conflict(
        self, person_a_id: str, person_b_id: str, proposed_type: str,
    ) -> tuple[str, str] | None:
        """Dispose of a proposed relationship type that contradicts one
        already recorded between the same two people (M042/S04, D2), using
        the parent-PAIR data as the tie-breaker instead of first-wins.

        Returns ``(winner_type, note)`` when the conflict is specifically a
        parent-child-vs-sibling contradiction, else None (the caller keeps
        today's check_structural_integrity rejection for every other
        conflict). A shared recorded parent set is positive evidence for
        the sibling reading; the two people cannot then also be parent and
        child -- so the sibling edge stands and the parent-child proposal
        is withheld. Without a shared parent set, the explicit parent-cell
        evidence behind the parent-child proposal wins and the name-derived
        sibling edge is withheld. Either way the losing side carries the
        returned note on both endpoints -- nothing is dropped silently."""
        existing = self.relation_types_between(person_a_id, person_b_id) - {proposed_type}
        if not existing:
            return None
        if proposed_type == "parent-child" and "sibling" in existing:
            pcg = self._parent_child_graph
            parents_a = set(pcg.predecessors(person_a_id)) if pcg.has_node(person_a_id) else set()
            parents_b = set(pcg.predecessors(person_b_id)) if pcg.has_node(person_b_id) else set()
            if parents_a & parents_b:
                return (
                    "sibling",
                    "these two share a recorded parent, so the stated sibling edge stands -- "
                    "this parent-child claim is withheld as contradictory",
                )
            return (
                "parent-child",
                "the stated parent-child record wins over a name-derived sibling edge that "
                "shares no recorded parent -- the sibling edge is withheld as contradictory",
            )
        return None

    def relationship_from_evidence(
        self,
        person_a_id: str,
        person_b_id: str,
        rel_type: RelationType,
        document_url: str,
        pattern_name: str,
    ) -> Relationship | None:
        """The edge this exact evidence already produced, or None.

        :meth:`add_relationship` treats a re-emitted claim as the same edge
        when the endpoints, type, document and pattern all match, so a
        re-crawl (or a re-applied review decision) never duplicates one
        source claim.  This is that dedup predicate, exposed so a caller can
        tell "would add a new edge" from "already recorded" *before*
        mutating the graph (M055/S05/T02: the accepted-candidate pass is
        idempotent by construction, and reports which case it hit).  Like
        ``add_relationship``, the lookup is direction-sensitive for
        parent-child edges and endpoint-order-sensitive for the symmetric
        kinds -- callers pass the pair exactly as :func:`build_relationship`
        canonicalized it.
        """
        for _, data in self.g.get_edge_data(person_a_id, person_b_id, default={}).items():
            existing: Relationship = data["rel"]
            if (
                existing.type == rel_type
                and existing.evidence.document_url == document_url
                and existing.evidence.pattern_name == pattern_name
            ):
                return existing
        return None

    def recorded_marriage(
        self, person_a_id: str, person_b_id: str
    ) -> tuple[str | None, str | None] | None:
        """The ``(year, place)`` recorded for this pair, or None.

        Reads the same pair-keyed store :meth:`record_marriage` writes.  A
        review candidate applied after the crawl can therefore run
        ``sanity.check_marriage`` against a marriage an earlier document
        already established -- exactly what the crawl's own spouse loop
        does through its ``marriage_by_pair`` index (M055/S05/T02).

        Pair order is irrelevant (the key is a frozenset); an unrecorded
        pair returns None rather than an empty tuple, so "no marriage"
        never looks like "a marriage with no data".
        """
        return self._marriages.get(frozenset({person_a_id, person_b_id}))

    def defer_parent_child_claim(self, rel: Relationship, note: str) -> None:
        """Keep a parent-child claim refused only on the parent's currently
        recorded death (M081/S03).

        ``reconcile_family_consistency`` consumes these claims after
        ``_retract_death_contradicted_by_family``: a retracted (or contested)
        death makes the edge admissible again, and the exact edge is
        re-added. Deduped on the edge's own evidence identity so re-reading
        one document cannot stack copies.
        """
        if rel.type != "parent-child" or rel.person_a == rel.person_b:
            return
        key = (
            rel.person_a, rel.person_b,
            rel.evidence.document_url, rel.evidence.pattern_name,
        )
        for claim in self._deferred_parent_child_claims:
            existing = claim.relationship
            if (
                existing.person_a, existing.person_b,
                existing.evidence.document_url, existing.evidence.pattern_name,
            ) == key:
                return
        self._deferred_parent_child_claims.append(
            DeferredParentChildClaim(relationship=rel, note=note)
        )

    def add_relationship(self, rel: Relationship) -> None:
        if self.relationship_from_evidence(
            rel.person_a, rel.person_b, rel.type,
            rel.evidence.document_url, rel.evidence.pattern_name,
        ) is not None:
            return  # already recorded from this exact evidence
        undirected = rel.type in ("spouse", "sibling")
        self.g.add_edge(rel.person_a, rel.person_b, rel=rel, undirected=undirected)
        if rel.type == "parent-child":
            # A re-added edge is recorded again, so its earlier withhold is no
            # longer "missing family evidence" for the death-fact pass.
            self._withheld_parent_child_pairs.discard(
                (rel.person_a, rel.person_b),
            )
            self._parent_child_graph.add_edge(
                rel.person_a, rel.person_b,
                parent_statement=rel.parent_statement,
            )
            # M027/S02: a descendant's newly-linked child joins the
            # ancestor-anchored phase-2 scope (the downward sweep discovers
            # deeper descendants as it searches).  Inactive under
            # direct-first/bfs and before activate_phase2 runs, so this
            # mutates nothing there.
            if self._phase2_active and rel.person_a in self._phase2_descendants:
                self._phase2_descendants.add(rel.person_b)
        # D085: bumped only here -- the duplicate-evidence early return
        # above mutates nothing, so bumping there would only waste rebuilds.
        self._topology_version += 1

        # This edge may be the one that first connects either end back to
        # the subject, in whichever direction it happens to point.
        delta = _GENERATION_DELTA[rel.type]
        a_generation = self._generation.get(rel.person_a)
        b_generation = self._generation.get(rel.person_b)
        if a_generation is not None and b_generation is None:
            self._assign_generation(rel.person_b, a_generation + delta)
        elif b_generation is not None and a_generation is None:
            self._assign_generation(rel.person_a, b_generation - delta)

    def people(self):
        return self._people.values()

    def get_person(self, person_id: str) -> Person:
        return self._people[person_id]

    def relationships(self):
        for _, _, data in self.g.edges(data=True):
            yield data["rel"]

    def connected_people(self, root_id: str) -> set[str]:
        """Every person reachable from ``root_id`` via any relationship
        edge (spouse, parent-child, or sibling; any confidence),
        direction ignored -- the crawl subject's actual family-tree
        component. A same-named person whose document conflicted with
        the subject (see subject_visit_conflict) or was otherwise
        rejected still gets its own Person node via get_or_create_person,
        but never an edge tying it back to this tree -- this is what
        write_gedcom's ``only_person_ids`` filters out for the
        subject-relatives-only export."""
        if root_id not in self.g:
            return {root_id}
        return set(nx.node_connected_component(self.g.to_undirected(as_view=True), root_id))
