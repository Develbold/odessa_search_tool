"""Splitting fused spouse clusters and concurrent unions into separate identities."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import networkx as nx

from .graph_identity_keys import _same_identity_name
from .graph_records import (
    MIN_DATED_CHILDREN_PER_CONCURRENT_UNION,
    FamilyConsistencyChange,
    _symmetric_endpoint_order,
    logger,
)
from .graph_vital_agreement import (
    _cluster_spouses_by_birth,
    _extract_year,
    _spouse_year_positively_agrees_with,
    _spouse_years_conflict,
    _windows_are_concurrent,
)
from .models import ParentStatement, Person, Relationship
from .normalization import VariantTable, person_identity_key

if TYPE_CHECKING:
    from .models import FactSource


class SpouseClusterMixin:
    # Annotation-only declarations of the state ``PersonGraph.__init__``
    # creates: this mixin reads them off ``self``, and nothing here binds a
    # value (no runtime effect). Keep the types in step with ``graph.py``.
    _generation: dict[str, int]
    _identity_version: int
    _marriage_provenance: dict[frozenset[str], dict[str, FactSource]]
    _marriage_version: int
    _marriages: dict[frozenset[str], tuple[str | None, str | None]]
    _parent_child_graph: nx.DiGraph
    _people: dict[str, Person]
    _topology_version: int
    g: nx.MultiDiGraph

    def split_concurrent_spouse_cluster(
        self, person_id: str, spouse_id: str,
    ) -> str:
        """Split the family built around ``spouse_id`` off ``person_id`` onto
        a fresh same-named identity and return it (M042/S05).

        Used only after ``concurrent_spouse_conflict`` proved the two
        spouses' childbearing windows overlap: the record's own children are
        the evidence that these are two same-named people, so the second
        union gets its own identity. The spouse edge, the shared children and
        the recorded marriage move with the cluster; the split identity does
        NOT inherit the original's vital data (inherit_vitals=False) -- the
        second record stated none of its own, and copying the first person's
        dates onto it would fabricate facts. INV-03 shape: the original node
        keeps the first family and is never dropped.

        Like ``_split_off_spouse_cluster`` in the fused-spouse pass, the new
        identity is deliberately NOT added to ``_identity_index``: there is
        no canonical birth-data suffix to index under. A later mention of the
        same bare name therefore resolves to the default identity again; the
        next family that document states gets its own split through the same
        concurrent-window rule, but a repeat mention of an ALREADY-split
        second family cannot rejoin it. That residual is the same shape the
        fused-spouse pass already records and is left to the human merge
        (INV-02's conservative duplicate)."""
        return self._split_off_spouse_cluster(
            person_id, [spouse_id], inherit_vitals=False,
            split_reason=(
                "Identity kept distinct from another same-named person: split off because this "
                "person's recorded marriages have overlapping childbearing windows (two wives "
                "with dated, interleaving children) -- verify this split is correct."
            ),
        )

    def split_fused_spouses(
        self, variant_table: VariantTable | None = None,
    ) -> int:
        """Split every person linked to spouses with conflicting birth
        years into one identity per conflict-free spouse cluster, and
        re-attribute a foreign cluster to a same-named descendant when
        its birth data positively agrees with that descendant.

        The fused-spouse defect (docs/open_tasks.md "Second instance of
        the same defect, more severe (a fused spouse)"): name-only
        identity matching (INV-02) merges two *different* same-named
        people -- e.g. two same-named people of different generations --
        into one Person node, each
        with their own spouse of a different generation. The spouses'
        birth years sit more than CONFLICTING_YEAR_GAP_THRESHOLD apart,
        which is the only signal left once the people themselves have
        been fused: their own birth data is gone (it was never kept
        apart), but their spouses' is not.

        For each person with >=2 spouses, cluster those spouses by birth
        year (_cluster_spouses_by_birth): two spouses >threshold apart
        land in different clusters, while a no-birth-year spouse
        conflicts with nothing and stays with the first compatible
        cluster. The first (compatible) cluster stays on the original
        identity. A person whose spouses are all compatible (or carry no
        year) keeps one identity -- that is the ordinary remarriage
        case, which must not be split.

        Every additional cluster is handled conservatively in two steps:

        - RE-ATTRIBUTION (docs/open_tasks.md section 86). When the cluster
          is FOREIGN to the current identity -- every spouse in it that
          states a birth year conflicts with the identity's own stated
          birth year -- and EXACTLY ONE same-named descendant states a
          birth year that positively agrees with the cluster's stated
          years, the cluster's spouse edge (and the children whose
          co-parent sits in the cluster) is re-pointed onto that existing
          descendant. That is the measured patriarch/son/grandson shape:
          the foreign edges belong to the same-named son and grandson,
          which already exist as their own nodes, so no second node with
          the same ``stable_id`` is minted. The gate is positive birth
          agreement on both sides, never a name guess: a missing year on
          either side is silence, a stated disagreement disqualifies the
          candidate, and zero or two+ agreeing candidates fall back to the
          split below (the same conservative rule
          ``resolve_identity_suffix`` uses for rejoining a split-off
          variant).

        - SPLIT (M035/S01, unchanged fallback). Otherwise the cluster is
          split off onto a fresh Person (_split_off_spouse_cluster) that
          re-routes that cluster's spouse edges and the children whose
          co-parent sits in the cluster.

        Returns the number of NEW identities created; a re-attribution
        creates none and is instead observable as one name-free DEBUG
        ``[fused-spouse]`` ledger line per re-attributed cluster. Idempotent:
        a second call finds no remaining conflicting-spouse person and
        returns 0. The snapshot of person ids is taken up front, because
        each split-off identity holds exactly one conflict-free cluster
        and so can never itself need a further split.

        D085: a split bumps _identity_version once (the new Person) and
        _topology_version once per split (the edge moves), via
        _split_off_spouse_cluster; a re-attribution creates no Person but
        bumps _topology_version once per cluster whose edges moved.

        ``variant_table`` only widens the same-name comparison through the
        curated surname/given-name groups (an INV-02-sanctioned identity
        route, never a similarity measure). Without it the comparison is
        exact normalized-name equality; either way the birth-agreement gate
        still decides."""
        splits = 0
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            spouse_ids = self.spouses_of(person_id)
            if len(spouse_ids) < 2:
                continue
            clusters = _cluster_spouses_by_birth(self, spouse_ids)
            if len(clusters) < 2:
                continue
            # Computed once per person, BEFORE any edge moves: the candidate
            # descendants are the same-named people already reachable
            # downward from this identity in the graph as crawled.
            descendants: set[str] | None = None
            for cluster in clusters[1:]:
                if descendants is None:
                    # ``descendants_of`` walks the parent-child-only graph,
                    # which only holds nodes that carry at least one such
                    # edge; a person with none has no descendants to offer
                    # and must not raise (NetworkXError on an absent node).
                    descendants = (
                        self.descendants_of([person_id])
                        if person_id in self._parent_child_graph
                        else set()
                    )
                target_id = self._foreign_spouse_cluster_target(
                    person_id, cluster, descendants, variant_table,
                )
                if target_id is not None:
                    moved = self._reattribute_spouse_cluster(
                        person_id, target_id, cluster,
                    )
                    logger.debug(
                        "[fused-spouse] action=reattribute person=%s target=%s "
                        "spouses=%d children=%d",
                        person_id, target_id, moved[0], moved[1],
                    )
                    continue
                self._split_off_spouse_cluster(person_id, cluster)
                splits += 1
        return splits

    def _foreign_spouse_cluster_target(
        self,
        person_id: str,
        spouse_cluster: list[str],
        descendants: set[str],
        variant_table: VariantTable | None = None,
    ) -> str | None:
        """The one same-named descendant this foreign spouse cluster
        belongs to, or None when the evidence is not positive and unique.

        Three gates, all read-only, in order:

        1. FOREIGN TO THE CURRENT IDENTITY: the identity must state its own
           birth year, and EVERY stated spouse year in the cluster must
           conflict with it (more than CONFLICTING_YEAR_GAP_THRESHOLD
           apart). A no-year spouse is silence, so a cluster holding only
           no-year spouses is never re-attributed. This is what keeps an
           ordinary second marriage at home.
        2. SAME NAME: the candidate's normalized given+surname key equals
           the identity's (variant-table-resolved when a table is given).
           A name match alone never routes anything -- it only selects the
           candidates the birth gate then judges.
        3. POSITIVE, UNIQUE BIRTH AGREEMENT: the candidate must state a
           birth year that agrees with every stated cluster year (within
           CONFLICTING_YEAR_GAP_THRESHOLD, a plausible spousal generation
           gap). Missing data on either side is silence, never agreement.
           Exactly one candidate must agree; zero or two+ stay conservative
           (INV-02: leaving a same-stable_id duplicate for a human is the
           lesser evil).

        The candidate must not be one of the cluster's own spouses, must
        not already be spouse-linked to the identity, and must be a
        descendant in the graph (``descendants``), which is the shape the
        measured defect takes: the fused node is the patriarch and the
        foreign edges belong to his same-named son and grandson."""
        person = self._people.get(person_id)
        if person is None or _extract_year(person.birth_year) is None:
            return None
        stated_cluster_years = [
            self._people[spouse_id].birth_year
            for spouse_id in spouse_cluster
            if spouse_id in self._people
            and _extract_year(self._people[spouse_id].birth_year) is not None
        ]
        if not stated_cluster_years:
            return None
        if not all(
            _spouse_years_conflict(person.birth_year, spouse_year)
            for spouse_year in stated_cluster_years
        ):
            return None

        cluster_ids = set(spouse_cluster)
        agreeing: list[str] = []
        for candidate_id in sorted(
            descendants, key=lambda pid: int(pid[1:]),
        ):
            candidate = self._people.get(candidate_id)
            if candidate is None or candidate_id in cluster_ids:
                continue
            if not _same_identity_name(person, candidate, variant_table):
                continue
            if "spouse" in self.relation_types_between(person_id, candidate_id):
                continue
            if all(
                _spouse_year_positively_agrees_with(
                    spouse_year, candidate.birth_year,
                )
                for spouse_year in stated_cluster_years
            ):
                agreeing.append(candidate_id)
        if len(agreeing) != 1:
            return None
        return agreeing[0]

    def _reattribute_spouse_cluster(
        self, person_id: str, target_id: str, spouse_cluster: list[str],
    ) -> tuple[int, int]:
        """Move a foreign spouse cluster off a fused identity and onto an
        EXISTING same-named descendant, instead of minting a new Person
        that would carry the same ``stable_id`` as the original.

        The spouse edges (with their recorded marriage and provenance)
        are re-pointed exactly as ``_split_off_spouse_cluster`` does, but
        the destination is an already-crawled descendant, so the identity
        count does not grow and the duplicate-``stable_id`` census stops
        seeing a fused-spouse cluster. Children whose co-parent sits in the
        cluster follow only when that does not duplicate an edge the target
        already records and cannot create a parent-child cycle (the
        descendant may itself be one of those children, and moving that
        edge would make it its own child). Every person node is kept
        (INV-03): the original simply loses the foreign edges.

        Returns ``(spouse_edges_moved, child_edges_moved)`` for the caller's
        name-free ledger line. Bumps _topology_version once when any edge
        moved; no _identity_version bump -- no Person is created."""
        moved_spouses = 0
        moved_children = 0
        changed = False
        for spouse_id in spouse_cluster:
            if "spouse" in self.relation_types_between(target_id, spouse_id):
                # The target already holds this union: drop the fused copy
                # rather than add a parallel evidence row, and let the
                # destination keep its own recorded marriage data.
                self._drop_spouse_edges(person_id, spouse_id)
                self._move_marriage(person_id, target_id, spouse_id)
                changed = True
                continue
            self._move_spouse_edges(person_id, target_id, spouse_id)
            moved_spouses += 1

        spouse_set = set(spouse_cluster)
        cycle_checked: dict[str, bool] = {}
        for child_id in self.children_of(person_id):
            if child_id == target_id:
                continue
            co_parents = (
                set(self._parent_child_graph.predecessors(child_id)) - {person_id}
            )
            if not (co_parents & spouse_set):
                continue
            if self._parent_child_graph.has_edge(target_id, child_id):
                # The target already records this child; drop the fused copy
                # instead of adding a parallel parent-child row.
                self._drop_child_edge(person_id, child_id)
                changed = True
                continue
            if child_id not in cycle_checked:
                cycle_checked[child_id] = nx.has_path(
                    self._parent_child_graph, child_id, target_id,
                )
            if cycle_checked[child_id]:
                continue
            self._move_child_edge(person_id, target_id, child_id)
            moved_children += 1

        if moved_spouses or moved_children:
            changed = True
        if changed:
            self._topology_version += 1
        return moved_spouses, moved_children

    def _drop_spouse_edges(self, person_id: str, spouse_id: str) -> None:
        """Remove every spouse relationship row between these two people
        from the relationship graph (the symmetric canonical pair). Used
        when a re-attribution finds the target already holds the union, so
        the fused identity's stale copy must go without being moved."""
        for u, v in ((person_id, spouse_id), (spouse_id, person_id)):
            if not self.g.has_edge(u, v):
                continue
            for key, data in list(self.g.get_edge_data(u, v).items()):
                if data["rel"].type == "spouse":
                    self.g.remove_edge(u, v, key=key)

    def _drop_child_edge(self, person_id: str, child_id: str) -> None:
        """Remove every parent-child row ``person_id -> child_id`` from
        both the relationship graph and the parent-child-only view. Used by
        the re-attribution when the destination already records the child,
        so the stale fused copy must go without being moved."""
        if self.g.has_edge(person_id, child_id):
            for key, data in list(self.g.get_edge_data(person_id, child_id).items()):
                if data["rel"].type == "parent-child":
                    self.g.remove_edge(person_id, child_id, key=key)
        if self._parent_child_graph.has_edge(person_id, child_id):
            self._parent_child_graph.remove_edge(person_id, child_id)

    def _split_off_spouse_cluster(
        self, person_id: str, spouse_cluster: list[str], *,
        inherit_vitals: bool = True, split_reason: str | None = None,
    ) -> str:
        """Split one conflict-free spouse cluster off ``person_id`` onto a
        fresh identity, and return the new person's id.

        The new Person copies the original's attributes (name spellings,
        sex, vital data, sources, provenance, depth) and gains the
        'Identity kept distinct ... split off because this person is
        linked to spouses with conflicting birth data' note, so the
        split is reviewable in every export exactly like the existing
        identity-suffix splits. It is deliberately NOT added to
        _identity_index: the crawl that fused these people has already
        finished, and there is no canonical suffix to index under (the
        two people's own birth data was never kept apart) -- a repeat
        mention would collide with the default key.

        Then the cluster's spouse edges move from the original onto the
        new identity (including the marriage record), and every child of
        the original whose co-parent sits in the cluster follows, so the
        split-off identity carries a complete, internally consistent
        family of its own rather than a spouse with no children. INV-03
        shape: the original person is never dropped -- it keeps the
        first compatible cluster and simply loses the conflicting ones.

        Bumps _identity_version once (the new Person) and
        _topology_version once (the edge moves), satisfying the D085
        contract that every node creation / edge mutation invalidates the
        matching memo."""
        original = self._people[person_id]
        new_id = self._new_id()
        # The vitals keywords ARE the statement path (M065/S01): Person's
        # constructor translates each inherited value into a SOURCE-LESS
        # statement (empty document_url) and points the winner at it, which
        # is exactly the split's provenance-less copy semantics.  The
        # original keeps every documented claim, so documented provenance is
        # partitioned across the split rather than duplicated onto it.
        new_person = Person(
            id=new_id,
            primary_given=original.primary_given,
            primary_surname=original.primary_surname,
            given_names=set(original.given_names),
            surnames=set(original.surnames),
            sex=original.sex,
            birth_year=original.birth_year if inherit_vitals else None,
            birth_place=original.birth_place if inherit_vitals else None,
            death_year=original.death_year if inherit_vitals else None,
            death_place=original.death_place if inherit_vitals else None,
            # M045: a war-death reading is vital data too; a split identity
            # copies it (and its kind) alongside the dated death fields so
            # the split does not silently drop what the source stated.
            death_context=original.death_context if inherit_vitals else None,
            death_kind=original.death_kind if inherit_vitals else None,
            # M094/S01 T03: the death-origin corroboration signal travels
            # with the death it corroborates (plain field, no statement).
            death_origin_place=(
                original.death_origin_place if inherit_vitals else None
            ),
            # M062/S01: an emigration remark is a stated fact like any other
            # vital; copy it on the same inherit_vitals rule so a split
            # identity does not lose where the document said they went.
            emigration_destination=(
                original.emigration_destination if inherit_vitals else None
            ),
            emigration_year=(
                original.emigration_year if inherit_vitals else None
            ),
            notes=list(original.notes),
            sources=list(original.sources),
            depth_discovered=original.depth_discovered,
            fact_provenance=dict(original.fact_provenance) if inherit_vitals else {},
        )
        new_person.notes.append(
            split_reason
            or (
                "Identity kept distinct from another same-named person: split off because this "
                "person is linked to spouses with conflicting birth data -- verify this split "
                "is correct."
            )
        )
        # The inherited vitals are the ORIGINAL's extracted facts, so the
        # split identity must carry the statements that cite the documents
        # which stated them -- not only the constructor's provenance-less
        # copies. Without them the export shows the inherited values with no
        # SOUR citation: a fact no reviewer can trace to the extracted
        # text. Appending never moves the winner (it stays on the
        # constructor's copy); the copied claims only add citations, and
        # their stable ids are the originals' own (the claim is the same
        # claim, M065).
        if inherit_vitals:
            for field_name in (
                "sex", "birth_year", "birth_place",
                "death_year", "death_place", "death_context",
                "emigration_destination", "emigration_year",
            ):
                for statement in original.statements_for(field_name):
                    if not statement.document_url:
                        continue
                    new_person._append_statement(
                        field_name, statement.value,
                        document_url=statement.document_url,
                        evidence=statement.evidence,
                    )
        self._people[new_id] = new_person
        self.g.add_node(new_id)
        # A split identity occupies the same tree slot as its original, so
        # it inherits the generation (when one has been assigned).
        if person_id in self._generation:
            self._generation[new_id] = self._generation[person_id]
        # D085: the new Person is the identity mutation.
        self._identity_version += 1

        spouse_set = set(spouse_cluster)
        for spouse_id in spouse_cluster:
            self._move_spouse_edges(person_id, new_id, spouse_id)
        for child_id in self.children_of(person_id):
            co_parents = set(self._parent_child_graph.predecessors(child_id)) - {person_id}
            if co_parents & spouse_set:
                self._move_child_edge(person_id, new_id, child_id)

        # D085: the edge moves are the topology mutation (one bump, not
        # one per edge).
        self._topology_version += 1
        return new_id

    def _move_spouse_edges(self, old_id: str, new_id: str, spouse_id: str) -> None:
        """Re-point every spouse edge between ``old_id`` and ``spouse_id``
        onto ``new_id`` (in place of ``old_id``), keeping the symmetric
        canonical endpoint order and moving the recorded marriage and its
        provenance alongside the edge."""
        for u, v in ((old_id, spouse_id), (spouse_id, old_id)):
            if not self.g.has_edge(u, v):
                continue
            for key, data in list(self.g.get_edge_data(u, v).items()):
                rel = data["rel"]
                if rel.type != "spouse":
                    continue
                self.g.remove_edge(u, v, key=key)
                a = new_id if rel.person_a == old_id else rel.person_a
                b = new_id if rel.person_b == old_id else rel.person_b
                a, b = _symmetric_endpoint_order(a, b)
                moved = Relationship(
                    type=rel.type, person_a=a, person_b=b,
                    confidence=rel.confidence, evidence=rel.evidence,
                )
                self.g.add_edge(a, b, rel=moved, undirected=True)
        self._move_marriage(old_id, new_id, spouse_id)

    def _move_child_edge(self, old_id: str, new_id: str, child_id: str) -> None:
        """Re-point every parent-child edge ``old_id -> child_id`` onto
        ``new_id -> child_id``, and keep the parent-child-only graph in
        step so lineage / cycle checks still see the correct ancestry.

        The row statement persisted on the edge travels with it (M068/S02):
        the statement is what the record said about this parent CELL, so
        re-pointing the edge to the surviving duplicate node's id must not
        change or drop it -- that is precisely the drift the guard was
        built to compare against."""
        statement: ParentStatement | None = None
        if self._parent_child_graph.has_edge(old_id, child_id):
            statement = self._parent_child_graph.edges[
                old_id, child_id
            ].get("parent_statement")
        if self.g.has_edge(old_id, child_id):
            for key, data in list(self.g.get_edge_data(old_id, child_id).items()):
                rel = data["rel"]
                if rel.type != "parent-child":
                    continue
                self.g.remove_edge(old_id, child_id, key=key)
                moved = Relationship(
                    type=rel.type, person_a=new_id, person_b=child_id,
                    confidence=rel.confidence, evidence=rel.evidence,
                    parent_statement=rel.parent_statement,
                )
                self.g.add_edge(new_id, child_id, rel=moved, undirected=False)
                if statement is None:
                    statement = rel.parent_statement
        if self._parent_child_graph.has_edge(old_id, child_id):
            self._parent_child_graph.remove_edge(old_id, child_id)
        if statement is None:
            self._parent_child_graph.add_edge(new_id, child_id)
        else:
            self._parent_child_graph.add_edge(
                new_id, child_id, parent_statement=statement,
            )

    def _move_marriage(self, old_id: str, new_id: str, spouse_id: str) -> None:
        """Move the recorded marriage (and its provenance) for the couple
        ``{old_id, spouse_id}`` to ``{new_id, spouse_id}``, so the
        split-off identity's family still exports its MARR data.

        When the destination already carries marriage data for the same
        couple (possible on the M075/S01 re-attribution path, whose target
        is an existing person rather than a fresh identity), the
        destination's own claim wins and the stale source entry is dropped:
        the destination is the identity that survives with the union, so its
        recorded data is the one to keep."""
        old_key = frozenset({old_id, spouse_id})
        new_key = frozenset({new_id, spouse_id})
        if old_key == new_key:
            return
        if old_key in self._marriages:
            old_marriage = self._marriages.pop(old_key)
            if new_key not in self._marriages:
                self._marriages[new_key] = old_marriage
            # M073/S02: the union's person key set moved; the year projection
            # must not keep naming the old endpoint.
            self._marriage_version += 1
        if old_key in self._marriage_provenance:
            old_provenance = self._marriage_provenance.pop(old_key)
            if new_key not in self._marriage_provenance:
                self._marriage_provenance[new_key] = old_provenance

    def _split_concurrent_union_fathers(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Split one father's two CONCURRENT recorded unions onto two
        same-named identities (M061/S02).

        The measured shape: one name has children by two wives whose stated
        birth years interleave, and nothing else distinguishes the men -- the
        source gives no marriage row, no name drift and no birth data that
        would route the second family elsewhere, so the crawl merged both
        fathers into one Person with two wives. The children's dates are the
        structural evidence: one man cannot have been having children by two
        women at once, so the interleaving windows are the source's own
        statement that two same-named men are in play.

        A candidate is a Person whose ``sex`` is not stated female (the
        census's father-side rule: a stated mother is the spouse-conflict
        pass's shape, not this one) with EXACTLY two recorded unions. A union
        is the ``(subject, co-parent)`` pair a child's recorded parent rows
        spell, taken from the parent-child view; a child whose second parent
        cell is not recorded is NEVER a union -- the engine must not mint an
        identity out of an absent mother cell -- and a co-parent stated male
        is refused for the same reason. Each union must hold at least
        ``MIN_DATED_CHILDREN_PER_CONCURRENT_UNION`` dated children; a stated
        birth cell with no parseable year refuses the whole candidate (the
        census's ``unparseable_date`` refusal).

        The documented overlap predicate (see ``_windows_are_concurrent``),
        identical to the M061/S01 census: more than one shared calendar year,
        or at least one birth strictly inside the other union's window. Two
        unions whose windows only touch, are one year apart, or are further
        apart refuse -- that is a serial remarriage, the guard this pass must
        never relax. Two union partners carrying one canonical name, or joined
        by any recorded edge, also refuse: that is one woman recorded twice or
        a structurally impossible pair, never two men's wives.

        The older union (earliest first dated child; ties broken by the lower
        co-parent id, i.e. the first recorded) stays on the original father.
        The other union's spouse edge, recorded marriage/provenance and
        children move onto a fresh same-named identity minted by
        ``_mint_concurrent_union_father_identity``; the machinery's existing
        ``distinct-from-{id}`` vocabulary (via
        ``resolve_degenerate_same_name_child_suffix``) gates the mint, so the
        new identity is the same kind of reviewable same-name split every
        other identity decision produces. Both fathers carry an explanatory
        note. The pair is deliberately NOT merged back:
        ``_duplicate_merge_allowed`` refuses a pair that holds disjoint
        concurrent unions (``_holds_concurrent_union_evidence``), which is
        what keeps a second reconcile call -- whose duplicate merge runs
        BEFORE this pass -- from re-fusing them.

        Idempotent: after the move the original father holds one union and
        the new father holds one union, so neither is a candidate on the next
        call. Bumps both D085 counters through the mint and the edge moves.
        The ledger line is names-free: person ids only, no name, place or
        document text (INV-05)."""
        children_by = self._family_index()[1]
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            person = self._people[person_id]
            if person.sex == "F":
                continue
            unions = self._union_children_by_partner(person_id, children_by)
            if len(unions) != 2:
                # Exactly two unions: a third recorded partner makes "which
                # union belongs to which man" a guess, so the shape stays
                # for a human until the evidence names the pairing.
                continue
            first_partner, second_partner = sorted(
                unions, key=lambda pid: int(pid[1:])
            )
            if self.relation_types_between(first_partner, second_partner):
                # Two wives joined by a recorded edge is the census's
                # ``direct_edge`` refusal: the pair is structurally
                # impossible as two concurrent unions, so no split.
                continue
            if self._union_partners_share_name(
                first_partner, second_partner, variant_table,
            ):
                # One woman (or her same-named fragments) recorded twice is
                # the census's ``same_mother`` refusal.
                continue
            windows: dict[str, list[int]] = {}
            for partner_id, child_ids in unions.items():
                window = self._dated_union_window(child_ids)
                if window is None:
                    # Missing dates, fewer than the minimum dated children,
                    # or an unparseable stated date: absence of evidence is
                    # never a split signal.
                    break
                windows[partner_id] = window
            if len(windows) != 2:
                continue
            if not _windows_are_concurrent(
                windows[first_partner], windows[second_partner]
            ):
                # Adjacent, touching or separated windows are the documented
                # remarriage guard.
                continue

            kept_partner, moved_partner = self._older_union_partner(
                first_partner, second_partner, windows,
            )
            if self.resolve_degenerate_same_name_child_suffix(
                person_id, person.primary_given, person.primary_surname,
                variant_table,
            ) is None:
                # The name is not matchable (D-08), so no same-name identity
                # can be minted for it and the split would invent noise.
                continue

            new_id = self._mint_concurrent_union_father_identity(person_id)
            moved_children = list(unions[moved_partner])
            self._move_spouse_edges(person_id, new_id, moved_partner)
            for child_id in moved_children:
                self._move_child_edge(person_id, new_id, child_id)
            # One bump for the edge moves (D085); the mint bumped identity and
            # topology for the node itself.
            self._topology_version += 1

            kept_window = windows[kept_partner]
            moved_window = windows[moved_partner]
            self._add_concurrent_union_split_notes(
                person_id, new_id, kept_partner, moved_partner,
                kept_window, moved_window,
            )
            self._record_consistency_change(
                changes, logger,
                action="split-concurrent-union-father",
                reason="overlapping-childbearing-windows",
                person_id=person_id,
                related_ids=(new_id,),
            )

    def _union_children_by_partner(
        self, person_id: str, children_by: dict[str, list[str]] | None = None,
    ) -> dict[str, list[str]]:
        """``{co-parent id: [child ids]}`` for this person's recorded unions.

        A union is the pair a child's parent rows spell: the child must record
        exactly two parents, this person and one other, and the other must not
        be stated male (a father's union needs a female-or-unknown co-parent).
        A child with only this person recorded has an ABSENT second parent
        cell -- the census's unrecorded bucket, and explicitly not a union the
        split may mint an identity from. Deterministic id order throughout.

        Each child appears at most ONCE per union. ``_family_index()``'s child
        list is built from relationship ROWS, so a child recorded by two
        documents appears twice; counting those entries made a single dated
        child satisfy ``MIN_DATED_CHILDREN_PER_CONCURRENT_UNION`` (M061/S05
        finding, measured on the Karl replay where the Dorothea union held one
        child with two evidence rows). The gate is dated CHILDREN, matching
        the M061/S01 census, which groups by child. Deduplicating here fixes
        both readers of this helper: the split and the duplicate-merge guard
        (``_holds_concurrent_union_evidence``)."""
        children = (
            children_by.get(person_id, ())
            if children_by is not None
            else self._indexed_children_of(person_id)
        )
        unions: dict[str, list[str]] = {}
        seen: dict[str, set[str]] = {}
        for child_id in children:
            co_parents = self._recorded_parents(child_id) - {person_id}
            if len(co_parents) != 1:
                continue
            (partner_id,) = co_parents
            partner = self._people.get(partner_id)
            if partner is None or partner.sex == "M":
                continue
            recorded = seen.setdefault(partner_id, set())
            if child_id in recorded:
                continue
            recorded.add(child_id)
            unions.setdefault(partner_id, []).append(child_id)
        for child_ids in unions.values():
            child_ids.sort(key=lambda pid: int(pid[1:]))
        return unions

    def _dated_union_window(self, child_ids: list[str]) -> list[int] | None:
        """This union's childbearing window as sorted stated birth years.

        Returns None when the union cannot produce a window: a child's stated
        birth cell carries no parseable year (the census's
        ``unparseable_date`` refusal), or fewer than
        ``MIN_DATED_CHILDREN_PER_CONCURRENT_UNION`` children state a year. A
        missing date is silence, never evidence."""
        years: list[int] = []
        for child_id in child_ids:
            child = self._people.get(child_id)
            if child is None:
                return None
            year = _extract_year(child.birth_year)
            if child.birth_year and year is None:
                return None
            if year is not None:
                years.append(year)
        if len(years) < MIN_DATED_CHILDREN_PER_CONCURRENT_UNION:
            return None
        return sorted(years)

    def _union_partners_share_name(
        self, first_id: str, second_id: str, variant_table: VariantTable,
    ) -> bool:
        """Do two co-parents carry one canonical matchable name?

        Two union mothers who are one woman (or her same-named fragments) are
        the census's ``same_mother`` refusal, never two concurrent unions.
        Uses the same ``person_identity_key`` vocabulary -- and the same
        variant table -- as every identity decision; a non-matchable key
        (D-08) is not a shared name."""
        first, second = self._people[first_id], self._people[second_id]
        first_key = person_identity_key(
            first.primary_given, first.primary_surname, variant_table,
        )
        second_key = person_identity_key(
            second.primary_given, second.primary_surname, variant_table,
        )
        if not (first_key.is_matchable and second_key.is_matchable):
            return False
        return (first_key.given, first_key.surname) == (
            second_key.given, second_key.surname,
        )

    def _older_union_partner(
        self, first_partner: str, second_partner: str,
        windows: dict[str, list[int]],
    ) -> tuple[str, str]:
        """Which union stays on the original father: ``(kept, moved)``.

        The older union (earliest first dated child) stays. A tie on the
        first year is broken by the lower co-parent id -- the first-recorded
        union -- so the choice is deterministic and never a guess about the
        men's ages."""
        if (windows[first_partner][0], int(first_partner[1:])) <= (
            windows[second_partner][0], int(second_partner[1:]),
        ):
            return first_partner, second_partner
        return second_partner, first_partner

    def _mint_concurrent_union_father_identity(self, person_id: str) -> str:
        """Create the distinct same-named father the moved union belongs to.

        Name spellings, sex and generation come from the original father --
        the name the source states for both men. No vital fact is copied:
        none of the surviving father's dates are known to describe the second
        man, and inventing one would be a guess. Deliberately NOT added to
        ``_identity_index``: this is the post-crawl ``distinct-from-{id}``
        vocabulary, exactly like ``_split_off_spouse_cluster`` and
        ``_mint_adult_identity_for_family`` -- the crawl is over and there is
        no canonical suffix to index the duplicate spelling under (and
        indexing ``distinct-from-P<n>`` would canonicalize a three-digit id to
        a birth year). Bumps both D085 counters."""
        original = self._people[person_id]
        new_id = self._new_id()
        new_person = Person(
            id=new_id,
            primary_given=original.primary_given,
            primary_surname=original.primary_surname,
            given_names=set(original.given_names),
            surnames=set(original.surnames),
            sex=original.sex,
            depth_discovered=original.depth_discovered,
            notes=[
                "Identity kept distinct from another same-named person: created "
                "for the other of two concurrent recorded unions whose dated "
                "children interleave with the surviving identity's -- verify "
                "this split is correct."
            ],
        )
        self._people[new_id] = new_person
        self.g.add_node(new_id)
        if person_id in self._generation:
            self._generation[new_id] = self._generation[person_id]
        self._identity_version += 1
        self._topology_version += 1
        return new_id

    def _add_concurrent_union_split_notes(
        self, person_id: str, new_id: str,
        kept_partner: str, moved_partner: str,
        kept_window: list[int], moved_window: list[int],
    ) -> None:
        """Record on BOTH fathers why the union was split (years only).

        Neither note names a document or quotes source text; like every other
        family-consistency note it states the arithmetic that justified the
        move so a reviewer can check it against the export."""
        original = self._people[person_id]
        new_father = self._people[new_id]
        kept_partner_person = self._people[kept_partner]
        moved_partner_person = self._people[moved_partner]
        original_note = (
            "Family consistency pass split this person's two recorded unions "
            "onto two same-named identities: the union with "
            f"{kept_partner_person.display_name()} (children born "
            f"{kept_window[0]}-{kept_window[-1]}) and the union with "
            f"{moved_partner_person.display_name()} (children born "
            f"{moved_window[0]}-{moved_window[-1]}) have overlapping "
            "childbearing windows, so one man cannot be the father of both "
            "-- the second union's spouse and children moved to "
            f"{new_father.display_name()} -- verify against the source "
            "documents."
        )
        new_note = (
            "Family consistency pass created this same-named identity for one "
            "recorded union of "
            f"{original.display_name()}: its children (born "
            f"{moved_window[0]}-{moved_window[-1]}) interleave with the other "
            f"union's children (born {kept_window[0]}-{kept_window[-1]}), so "
            "the source states two same-named men rather than one man with "
            "two wives -- verify against the source documents."
        )
        for recipient, note in ((original, original_note), (new_father, new_note)):
            if note not in recipient.notes:
                recipient.notes.append(note)

    def _holds_concurrent_union_evidence(
        self, first_id: str, second_id: str,
    ) -> bool:
        """Do two same-named identities hold DISJOINT concurrent unions?

        This is the duplicate-merge guard the concurrent-union split needs:
        after the split, each father owns one union and the two unions' dated
        windows overlap, so ``_duplicate_merge_allowed`` must refuse to fuse
        them back on the next reconcile call. The check is the split's own
        predicate applied across the pair: each identity must hold at least
        one union with a full dated window, the partner sets must be disjoint
        (shared partners are one family recorded twice, the ordinary merge
        shape), and at least one cross pair of windows must be concurrent.
        Read-only; no counters are bumped."""
        first_unions = self._union_children_by_partner(first_id)
        second_unions = self._union_children_by_partner(second_id)
        if not first_unions or not second_unions:
            return False
        if set(first_unions) & set(second_unions):
            return False
        first_windows = [
            window
            for children in first_unions.values()
            if (window := self._dated_union_window(children)) is not None
        ]
        second_windows = [
            window
            for children in second_unions.values()
            if (window := self._dated_union_window(children)) is not None
        ]
        return any(
            _windows_are_concurrent(left, right)
            for left in first_windows
            for right in second_windows
        )
