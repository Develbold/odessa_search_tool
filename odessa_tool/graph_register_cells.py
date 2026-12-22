"""Register parent-cell attribution: re-deriving and re-attributing parent edges from register rows."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from .graph_records import FamilyConsistencyChange, _symmetric_endpoint_order
from .graph_vital_agreement import (
    _birth_death_lifespan_allows,
    _describe_conflict,
    _fact_positively_agrees_with_variant,
)
from .models import FactSource, Relationship
from .normalization import (
    VariantTable,
    normalize_display_casing,
    normalize_place,
    person_identity_key,
)
from .sanity import parse_date

if TYPE_CHECKING:
    # Only the checker sees this base; at runtime it stays ``object``, so the
    # MRO and ``person_graph_source()`` are unchanged. See graph_surface.py.
    from .graph_surface import PersonGraphSurface as _Surface
else:
    _Surface = object

if TYPE_CHECKING:

    pass


class RegisterCellMixin(_Surface):
    # Re-declared here, although ``PersonGraphSurface`` already has them: mypy
    # cannot resolve an inherited attribute's type at an ASSIGNMENT site in
    # this module (the graph_vital_agreement -> graph import cycle defers it),
    # and these are the attributes this mixin writes rather than only reads.
    _parent_cell_sex_claims: list[tuple[str, str, FactSource]]

    def record_parent_cell_sex(
        self, parent_id: str, sex: str, fact_source: FactSource,
    ) -> None:
        """Record the labelled column's sex for one parent (D-14) with the
        row it came from, to be applied by ``reconcile_family_consistency``
        after the parent-cell shift repair (sub-pass 5c). The crawl calls
        this for every parent-child fact whose row states the parent's sex;
        the apply pass fills only a still-unsexed parent, so a cell the
        repair already re-attributed -- or deliberately left ambiguous -- is
        never overwritten. The fact source rides along so the applied sex
        keeps its citation (R015/R016) instead of exporting as a
        source-less value."""
        if sex in ("M", "F"):
            self._parent_cell_sex_claims.append((parent_id, sex, fact_source))

    def _reassign_mismatched_spouse_edges(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move a spouse edge onto the same-named identity its own source
        row states, when the endpoint it was resolved onto now contradicts
        that row (M060/S03).

        A spouse edge built from a candidate mention records the candidate's
        OWN stated birth data on its Evidence (``candidate_person_id`` plus
        ``candidate_birth_year``/``_place``; D074 record-context data is
        deliberately never stamped). The row may have been resolved before a
        later document split the same-name group further, leaving the edge on
        an identity the row's data contradicts -- the measured shape is a
        grandparent-sheet spouse attached to a same-named default while the
        row belongs to another, later-created identity. The crawl's own
        endpoint gate cannot repair an edge that is already in the graph, and
        identity decisions must stay exact (INV-02), so this pass re-decides
        only from the edge's own recorded statement:

        - the endpoint the candidate resolved onto must CONFLICT with the
          candidate's stated data under ``_describe_conflict`` -- the same
          predicate ``merge_person_attrs`` and the crawl's endpoint guard
          use. A missing side is never a conflict, and a within-tolerance
          year difference is source noise, not a mismatch;
        - exactly one same-named identity must POSITIVELY AGREE with the
          stated data (``_fact_positively_agrees_with_variant``: at least one
          stated datum equal under the machinery's own comparisons, none
          contradicting). Zero agreeing identities leave nowhere to move; two
          or more would be a guess between real people. In both cases the
          edge is withheld with an INV-03 note and both Person nodes stay.

        A move carries the edge's Evidence (document, snippet, pattern and
        the candidate's stated reading) unchanged except for the re-pointed
        ``candidate_person_id``, and moves the recorded marriage/provenance
        when removing the edge strands the old pair. A withheld edge leaves
        any recorded marriage in place: the review surface still shows the
        rejected union, while GEDCOM families (derived from edges) no longer
        contain it. Idempotent: a moved edge's endpoint now agrees with its
        own stated data, and a withheld edge is gone, so a second call finds
        nothing left to do."""
        groups = self._identity_key_groups(variant_table)
        for a_id, b_id, edge_key, data in list(self.g.edges(keys=True, data=True)):
            rel: Relationship = data["rel"]
            if rel.type != "spouse" or a_id == b_id:
                continue
            evidence = rel.evidence
            stated_year = evidence.candidate_birth_year
            stated_place = evidence.candidate_birth_place
            candidate_id = evidence.candidate_person_id
            if not candidate_id or (not stated_year and not stated_place):
                continue
            person = self._people.get(candidate_id)
            if person is None:
                continue
            if candidate_id == a_id:
                other_id = b_id
            elif candidate_id == b_id:
                other_id = a_id
            else:
                # The recorded endpoint is no longer on this edge (a defensive
                # divergence; every mutation path keeps it in step). Without a
                # known endpoint the pass must not guess which side to move.
                continue
            other_person = self._people.get(other_id)
            if other_person is None:
                continue

            contradicts = any(
                _describe_conflict(field_name, getattr(person, field_name), stated)
                for field_name, stated in (
                    ("birth_year", stated_year),
                    ("birth_place", stated_place),
                )
                if stated and getattr(person, field_name)
            )
            if not contradicts:
                continue

            # The same-name group is precomputed once for the whole pass: the
            # candidate's own name is the current endpoint's canonical key
            # (the row resolved here), so a dict lookup replaces a full
            # person scan per edge -- keeping the pass O(people + edges).
            name_key = person_identity_key(
                normalize_display_casing(person.primary_given),
                normalize_display_casing(person.primary_surname),
                variant_table,
            )
            agreeing = [
                alt_id
                for alt_id in groups.get((name_key.given, name_key.surname), [])
                if alt_id != candidate_id
                and alt_id != other_id
                and _fact_positively_agrees_with_variant(
                    self._people[alt_id], stated_year, stated_place,
                )
            ]
            if len(agreeing) == 1:
                target_id = agreeing[0]
                self.g.remove_edge(a_id, b_id, key=edge_key)
                # add_relationship bumps the topology counter too, but it may
                # return early on a duplicate-evidence edge, and the removal
                # above already changed topology (D085).
                self._topology_version += 1
                new_a, new_b = _symmetric_endpoint_order(other_id, target_id)
                self.add_relationship(Relationship(
                    type="spouse",
                    person_a=new_a,
                    person_b=new_b,
                    confidence=rel.confidence,
                    evidence=replace(evidence, candidate_person_id=target_id),
                ))
                self._move_stranded_marriage(candidate_id, other_id, target_id)
                self._record_consistency_change(
                    changes, logger,
                    action="reassign-spouse",
                    reason="candidate-birth-data",
                    person_id=target_id,
                    related_ids=(candidate_id, other_id),
                    birth_year=stated_year,
                )
                continue

            clause = (
                "more than one same-named identity agrees with it"
                if agreeing
                else "no same-named identity agrees with it"
            )
            stated = ", ".join(
                part for part in (
                    f"birth year {stated_year!r}" if stated_year else "",
                    f"birth place {stated_place!r}" if stated_place else "",
                ) if part
            )
            reason = (
                "ambiguous-candidate-identity" if agreeing
                else "no-agreeing-identity"
            )
            self.g.remove_edge(a_id, b_id, key=edge_key)
            self._topology_version += 1
            # INV-03 shape: the edge is rejected, both Person nodes stay, and
            # each carries a reviewable note naming the other endpoint. The
            # stated data always describes the CANDIDATE endpoint (the row's
            # own mention), never the partner -- the reason must say so.
            lead = "Family consistency pass withheld the spouse edge to "
            detail = (
                f"the source row states {stated} for {person.display_name()}, "
                f"which conflicts with {{subject}} and {clause} "
                "-- verify against the source documents."
            )
            person_note = lead + other_person.display_name() + ": " + detail.format(
                subject="this identity",
            )
            other_note = lead + person.display_name() + ": " + detail.format(
                subject="that identity",
            )
            for recipient, note in (
                (person, person_note),
                (other_person, other_note),
            ):
                if note not in recipient.notes:
                    recipient.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-spouse",
                reason=reason,
                person_id=candidate_id,
                related_ids=(other_id,),
                birth_year=stated_year,
            )

    def _parent_cell_name_key(
        self, parent_id: str, child_id: str, variant_table: VariantTable,
    ) -> tuple[str, str] | None:
        """The INV-02 name key of one recorded parent cell (M076/S01).

        The row's own ``ParentStatement`` names the cell when it is complete
        (the statement is the record's claim about this cell, never a node's
        later-merged data). A statement-less edge falls back to the parent
        node's canonical name, and an unmatchable parent (D-08) yields None
        so that cell is simply not comparable -- absence of evidence, never a
        fabricated cell."""
        statement = self._parent_child_graph.edges[
            parent_id, child_id
        ].get("parent_statement")
        if statement is not None:
            return (statement.given, statement.surname)
        parent = self._people.get(parent_id)
        if parent is None:
            return None
        key = person_identity_key(
            normalize_display_casing(parent.primary_given),
            normalize_display_casing(parent.primary_surname),
            variant_table,
        )
        if not key.is_matchable:
            return None
        return (key.given, key.surname)

    def _parent_edges_by_cell(
        self, child_id: str, variant_table: VariantTable,
    ) -> dict[tuple[str, str], tuple[str, Relationship]]:
        """One representative parent edge per recorded parent CELL.

        Keyed by the cell's ``(given, surname)`` name key, so two duplicate
        parent nodes carrying one name are one cell (exactly the census's
        parent-set comparison, INV-02). The stored edge is the most recently
        recorded one for that cell -- the same edge whose statement the
        parent-child view carries -- so its evidence and row statement are
        what a re-derivation copies."""
        cells: dict[tuple[str, str], tuple[str, Relationship]] = {}
        if not self._parent_child_graph.has_node(child_id):
            return cells
        for parent_id in sorted(
            self._parent_child_graph.predecessors(child_id),
            key=lambda pid: int(pid[1:]),
        ):
            cell = self._parent_cell_name_key(parent_id, child_id, variant_table)
            if cell is None:
                continue
            edges = self._parent_child_relationships(parent_id, child_id)
            if not edges:
                continue
            cells[cell] = (parent_id, edges[-1])
        return cells

    def _parent_child_relationships(
        self, parent_id: str, child_id: str,
    ) -> list[Relationship]:
        """The parent-child ``Relationship`` rows recorded for one pair, in
        insertion order (the MultiDiGraph keeps every independent source)."""
        return [
            data["rel"]
            for data in self.g.get_edge_data(parent_id, child_id, default={}).values()
            if data["rel"].type == "parent-child"
        ]

    def _shares_a_recorded_spouse(self, first_id: str, second_id: str) -> bool:
        """Do these two nodes record the SAME spouse person (M076/S01)?

        Compared on the spouse's content stable id, not the node id: a spouse
        recorded from two documents can sit on two duplicate nodes that are
        one person, and the re-derivation's gate is "same spouse", not "same
        row". A pair with no spouse on either side shares nothing."""
        first_spouses = {
            self.person_stable_id(self._people[pid])
            for pid in self.spouses_of(first_id)
            if pid in self._people
        }
        second_spouses = {
            self.person_stable_id(self._people[pid])
            for pid in self.spouses_of(second_id)
            if pid in self._people
        }
        return bool(first_spouses & second_spouses)

    def _rederive_missing_parent_edges(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Re-derive a dropped parent edge from a same-stable_id sibling node
        (M076/S01, docs/open_tasks.md section 87 "missing-parent").

        The measured shape: the duplicate-`stable_id` census surfaces one
        person as two nodes with the same content stable id (same name, birth
        and death) and the same recorded spouse, but one node carries a
        father and a mother cell while the other's father-or-mother cell is
        empty. That empty cell is a parent edge DROPPED on the split-off
        node, not a parent disagreement: INV-02's deliberate different-parent
        split (the 8 clusters this pass must not touch) requires both nodes to
        STATE a parent and for the stated parents to differ. A cell one node
        never states is missing data, so copying the sibling node's edge is
        re-derivation, not a merge guess.

        Only when the pair shares a content stable id (same name, birth and
        death), shares a recorded spouse person, has no direct edge between
        the two nodes (a direct edge is positive evidence of two people), has
        a NON-EMPTY partial parent set, and that set is a STRICT name-key
        subset of the fuller node's cells is the missing cell copied. The
        merge predicate's own deliberate-split guards are reused, never
        relaxed: the concurrent-union marker, the fused-spouse marker and a
        family that postdates a stated death all keep the pair apart, and a
        recorded sex conflict is the same direct evidence of two people. A
        node with no parent data at all is left alone (nothing proves a
        dropped edge rather than a genuinely parentless row), and a
        differently stated parent is left alone (the different-parent
        bucket). The copy carries the fuller edge's evidence and
        ``parent_statement`` unchanged -- the same document states this
        person's parent, and the two nodes are one content identity.

        The pass runs before the merge re-run, so the now parent-set-equal
        pair collapses through the ordinary duplicate merge. Idempotent: after
        the copy the two cell sets are equal, so a second call finds no strict
        subset left.

        Cost: one O(people) grouping walk plus, inside each same-stable_id
        group, an O(pairs) scan whose parent-cell read is O(parents) per node
        (at most two) -- bounded by the duplicate-group size, exactly like the
        duplicate merge itself."""
        groups: dict[str, list[str]] = {}
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            stable_id = self.person_stable_id(self._people[person_id])
            groups.setdefault(stable_id, []).append(person_id)

        for stable_id in sorted(groups):
            members = groups[stable_id]
            if len(members) < 2:
                continue
            for index, first_id in enumerate(members):
                for second_id in members[index + 1:]:
                    self._rederive_pair_missing_parents(
                        first_id, second_id, variant_table, changes, logger,
                    )

    def _rederive_pair_missing_parents(
        self, first_id: str, second_id: str, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Apply the M076/S01 guards to one same-stable_id pair and copy the
        missing cell's edge when every guard holds.

        The guards are the conservative ones the duplicate merge already
        uses for "these are two people" -- a direct edge, the concurrent-union
        and fused-spouse markers, a family that postdates a stated death, and
        a recorded sex conflict -- plus this pass's own shared-spouse,
        strict-subset shape. Re-deriving only where the pair is otherwise
        merge-eligible means the copied edge is never stranded on a pair the
        merge deliberately keeps apart."""
        if first_id not in self._people or second_id not in self._people:
            return
        if first_id == second_id:
            return
        # A direct edge is positive evidence of two people (INV-03 shape).
        if self.relation_types_between(first_id, second_id):
            return
        # The deliberate-split markers are the pair's own positive evidence
        # for TWO people: the concurrent-union split and the fused-spouse
        # split created these nodes on purpose, so copying a parent across
        # them would put one man's family back on a node the split exists to
        # keep apart. Reusing the merge predicate's own guards (never a new
        # heuristic) keeps this pass from acting where the merge re-run would
        # refuse and leave the copied edge stranded on a deliberate split.
        if self._holds_concurrent_union_evidence(first_id, second_id):
            return
        if self._holds_fused_spouse_evidence(first_id, second_id):
            return
        if self._family_postdates_stated_death(first_id, second_id):
            return
        first_person = self._people[first_id]
        second_person = self._people[second_id]
        # A recorded, differing sex is a direct statement that these are two
        # people, so a missing cell is missing data, not a dropped edge.
        # Only a conflict (both stated and different) blocks; an unstated sex
        # is not evidence either way (INV-02: never guess from absence).
        if (
            first_person.sex is not None
            and second_person.sex is not None
            and first_person.sex != second_person.sex
        ):
            return
        if not self._shares_a_recorded_spouse(first_id, second_id):
            return
        first_cells = self._parent_edges_by_cell(first_id, variant_table)
        second_cells = self._parent_edges_by_cell(second_id, variant_table)
        if len(first_cells) >= len(second_cells):
            full_id, full_cells = first_id, first_cells
            partial_id, partial_cells = second_id, second_cells
        else:
            full_id, full_cells = second_id, second_cells
            partial_id, partial_cells = first_id, first_cells
        # Only the "one cell empty, the other stated" shape: the partial node
        # must already have a parent (a parentless node is not a dropped edge)
        # and its cells must be a STRICT subset (a differently stated parent
        # is the different-parent bucket and must stay untouched).
        if not partial_cells:
            return
        if not set(partial_cells) < set(full_cells):
            return
        if len(full_cells) - len(partial_cells) != 1:
            return
        partial = self._people[partial_id]
        for cell in sorted(set(full_cells) - set(partial_cells)):
            parent_id, source_rel = full_cells[cell]
            # The parent-child view's own statement is the authoritative one
            # (M068/S02): the copied cell must be COMPLETE exactly as the
            # full node recorded it, never a bare edge the identity guard
            # would later read as "incomplete".
            statement = source_rel.parent_statement
            if (
                statement is None
                and self._parent_child_graph.has_edge(parent_id, full_id)
            ):
                statement = self._parent_child_graph.edges[
                    parent_id, full_id
                ].get("parent_statement")
            # ``add_relationship`` is a no-op when this exact evidence is
            # already recorded; only a real topology change is a
            # re-derivation worth noting or logging.
            before_topology = self._topology_version
            self.add_relationship(Relationship(
                type="parent-child",
                person_a=parent_id,
                person_b=partial_id,
                confidence=source_rel.confidence,
                evidence=source_rel.evidence,
                parent_statement=statement,
            ))
            if self._topology_version == before_topology:
                continue
            note = (
                "Parent edge re-derived from another node for this same "
                "person (same stable identity, birth and recorded spouse): "
                "one parent cell was empty on this node and the sibling node "
                "states the missing parent -- verify against the source "
                "documents."
            )
            if note not in partial.notes:
                partial.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="rederive-parent",
                reason="missing-parent-cell",
                person_id=partial_id,
                related_ids=(full_id, parent_id),
                birth_year=partial.birth_year,
                death_year=partial.death_year,
            )

    def _stated_cell_sexes(self, parent_id: str) -> dict[str, set[str]]:
        """The parent CELL roles one parent node was recorded in, by sex.

        A parent cell's role IS the sex its labelled column states
        (``parent_sex``: ``M`` from a Father column / ``husband:`` /
        ``father:`` row, ``F`` from a Mother column / ``wife:`` /
        ``mother:`` row, never guessed from the name -- D-14), and sex is a
        statement-backed field, so every cell the sources placed this name
        in survives as a statement even when the merge kept only one as the
        winner. Keyed by the stated value, holding the distinct document
        URLs that state it; a source-less statement (empty URL) states no
        document and is dropped, because it cannot corroborate a cell.

        Only the two labelled values participate: anything else is not a
        cell role this machinery ever records."""
        person = self._people.get(parent_id)
        if person is None:
            return {}
        stated: dict[str, set[str]] = {}
        for statement in person.statements_for("sex"):
            value = statement.value
            if value not in ("M", "F") or not statement.document_url:
                continue
            stated.setdefault(value, set()).add(statement.document_url)
        return stated

    def _cell_sex_corroboration(
        self, parent_id: str, co_parent_ids: tuple[str, ...], sex: str,
    ) -> int:
        """How many documents state this parent's cell role as ``sex`` *and*
        place a co-parent of the same child in the COMPLEMENTARY cell.

        That is the sibling node's testimony as the graph can read it: the
        record that names this parent in one cell and the other parent in
        the opposite cell states a complete, internally consistent couple,
        so its reading of this name's cell is the one the source supports. A
        document that names only the one cell -- the shifted row -- states no
        companion and therefore corroborates nothing. The count is of
        DISTINCT documents, so one document repeated is one claim, and a
        document that ALSO states the complementary value for this same
        parent is excluded: it names this name in both cells (for some
        child), so it cannot say which cell is the right one."""
        complementary = "F" if sex == "M" else "M"
        stated = self._stated_cell_sexes(parent_id)
        documents = stated.get(sex, set()) - stated.get(complementary, set())
        if not documents:
            return 0
        corroborating: set[str] = set()
        for co_parent_id in co_parent_ids:
            partner_docs = self._stated_cell_sexes(co_parent_id).get(
                complementary, set()
            )
            corroborating |= documents & partner_docs
        return len(corroborating)

    def _reattribute_shifted_parent_cells(
        self,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move a shifted parent name to its correct cell (M076/S02,
        docs/open_tasks.md section 87 "cell-shift").

        The measured shape: one person's records put a parent name in the
        wrong cell -- the mother's name in the father cell (so the export's
        father column names her and the mother column is empty or holds the
        father's name), or the father's name in the mother cell. A cell's
        role is the sex its labelled column states and sex is stored as a
        statement, so a shifted cell leaves the parent node holding BOTH
        sex values: the shifted document's ``M`` (or ``F``) and the correct
        document's complement. Only the merge winner decides the exported
        slot (``families()`` assigns HUSB/WIFE from the winning sex), and
        the winner is whichever document arrived first -- an accident of
        crawl order, not evidence.

        The tie-break is the source's own testimony, never the name text:
        a document that states this parent's cell role as ``M`` *and* places
        a co-parent of the same child in the complementary ``F`` cell names
        a complete couple, so its reading is self-consistent. A document
        that names only the one cell (the shifted row) has no companion and
        corroborates nothing. Only when exactly one of the two stated values
        has such corroboration and the other has none is the winner moved to
        the corroborated value -- that re-attributes the name to its correct
        cell (``families()`` then puts a mother in the WIFE slot, a father in
        the HUSB slot) without adding, removing or re-pointing any edge.

        Both directions are the same shape, so one pass covers
        mother-in-father-cell and father-in-mother-cell. Nothing is guessed:
        the pass never compares names for similarity (INV-02), never changes
        which person a child is linked to, never adds a parent edge, and
        never drops a person or an edge. Ambiguity is silence, not a guess:
        contradictory testimony on both sides (each cell corroborated, or
        neither), a parent with only one stated cell role, a child without
        both recorded parents (no couple to be consistent with), and a
        value that already wins all leave the node exactly as the crawl
        resolved it -- so the different-parent bucket is untouched, because
        a genuinely different parent name has no complementary co-parent
        statement behind its cell. Idempotent: after the move the
        corroborated value already wins, so a second call records nothing.

        CONDITIONAL (``reattribute_shifted_parent_cells``): skipped entirely
        when the field rollback is off, so the winner stays whichever cell
        the crawl happened to record first."""
        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            parents = self.parents_of(child_id)
            # A cell can only be compared against the opposite cell when the
            # child records both parents: one recorded cell is the ordinary
            # missing-data shape (sub-pass 5b's job), never a shift.
            if len(parents) != 2:
                continue
            for parent_id in parents:
                parent = self._people[parent_id]
                stated = self._stated_cell_sexes(parent_id)
                if set(stated) != {"M", "F"}:
                    continue
                co_parent_ids = tuple(
                    pid for pid in parents if pid != parent_id
                )
                support = {
                    sex: self._cell_sex_corroboration(
                        parent_id, co_parent_ids, sex,
                    )
                    for sex in ("M", "F")
                }
                if bool(support["M"]) == bool(support["F"]):
                    # Both cells corroborated (two records disagree about
                    # the same couple) or neither (no complete pair anywhere)
                    # -- there is no source testimony to re-attribute from.
                    continue
                correct = "F" if support["F"] else "M"
                if parent.sex == correct:
                    # Already re-attributed (or the winner was never wrong):
                    # nothing to change, so a re-run records nothing.
                    continue
                statement = next(
                    (
                        candidate
                        for candidate in parent.statements_for("sex")
                        if candidate.value == correct
                        and candidate.document_url
                    ),
                    None,
                )
                if statement is None:
                    continue
                parent._set_winner("sex", statement.statement_id)
                note = (
                    "Parent cell re-attributed from another document for "
                    "this same child: this name was recorded in the "
                    f"{'mother' if correct == 'M' else 'father'} cell while "
                    "the record stating the complete parent pair places it "
                    f"in the {'father' if correct == 'M' else 'mother'} cell "
                    "-- verify against the source documents."
                )
                if note not in parent.notes:
                    parent.notes.append(note)
                self._record_consistency_change(
                    changes, logger,
                    action="reattribute-parent",
                    reason="shifted-parent-cell",
                    person_id=parent_id,
                    related_ids=(child_id, *co_parent_ids),
                    birth_year=parent.birth_year,
                    death_year=parent.death_year,
                )

    def _link_child_birth_death_records(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Link a child's separate birth and death records when they are the
        same person: same canonical name, the death falls after the birth
        inside ``MAX_CHILD_EVENT_LINK_YEARS``, the parent pair corroborates
        one child, and exactly one death identity matches.

        M081/S02: a death in the SAME calendar year as the birth links too,
        but only when its day-resolution figure is on or after the birth's.
        An infant who died days after birth (b. 25 Feb / d. 27 Feb of one
        year) is one person; a death recorded earlier in the same year than
        the birth is a lifespan data error, not a merge, so it stays two
        nodes (INV-02: exact date comparison only, never a guess).

        M094/S02 widens two guards that the death-register corpus exposed:

        * the parent pair no longer has to be an exact set match. The death
          register's mother cell is frequently the father's OWN mother (the
          grandmother), so the death identity states either a different
          mother or (after the grandmother gate withholds that edge) the
          father alone. ``_birth_death_parent_corroboration`` accepts the
          shared-father subset and the grandparent-cell signature, and the
          contradicting cell is withheld before the merge so the survivor
          keeps the family's recorded mother;
        * the former ``len(matches) != 1`` refusal is replaced by exact
          same-calendar-year disambiguation: two same-named infant siblings
          (the two-Johann shape) each fold onto their own same-year birth,
          while a death two births claim equally -- or a second death in
          another year for one birth identity (R099's two-distinct-death-
          events signal) -- stays separate. Only year/day arithmetic, no
          similarity measure (INV-02).

        M094/S04 adds the CROSS-YEAR tier the real corpus needed: when the
        same-calendar-year disambiguation finds no candidate at all (the
        measured 14-month pair, b. 31 Aug 1866 / d. 20 Oct 1867, competing
        with a same-named death of a different household that the origin
        channel also corroborates), the death row's own ``Father`` cell
        decides -- see ``_unique_father_cell_partner``. It folds only when
        exactly one admitted death names the birth's father AND that death's
        own unique father-agreeing birth is this one, so the ambiguity
        classes stay two people."""
        for group_ids in self._identity_groups(variant_table):
            present = [pid for pid in group_ids if pid in self._people]
            births = [
                pid for pid in present
                if self._people[pid].birth_year and not self._people[pid].death_year
            ]
            deaths = [
                pid for pid in present
                if self._people[pid].death_year
                and not self._people[pid].birth_year
                and not self._people[pid].birth_place
            ]
            for birth_id in births:
                if birth_id not in self._people:
                    continue
                birth = parse_date(self._people[birth_id].birth_year)
                if birth is None:
                    continue
                matches: list[str] = []
                for death_id in deaths:
                    if death_id not in self._people:
                        continue
                    death = parse_date(self._people[death_id].death_year)
                    if death is None:
                        continue
                    if not _birth_death_lifespan_allows(birth, death):
                        continue
                    if (
                        self._birth_death_parent_corroboration(birth_id, death_id)
                        is None
                    ):
                        continue
                    matches.append(death_id)
                if not matches:
                    if self._fold_near_miss(birth_id, deaths):
                        logger.debug(
                            "[family-consistency] action=fold-skip "
                            "reason=no-parent-corroboration person=%s",
                            birth_id,
                        )
                    continue
                death_id = matches[0]
                if len(matches) > 1:
                    # Two or more death identities are in the window: only a
                    # death in the SAME calendar year that is the unique
                    # closest one -- and whose own unique closest same-year
                    # birth is this one -- folds. Mutuality is what keeps the
                    # two-infant shape safe: a death two births claim equally
                    # stays separate.
                    candidate = self._unique_same_year_partner(
                        birth_id, matches, anchor_is_birth=True,
                    )
                    if candidate is not None:
                        if self._unique_same_year_partner(
                            candidate, births, anchor_is_birth=False,
                        ) != birth_id:
                            logger.debug(
                                "[family-consistency] action=fold-skip "
                                "reason=death-claimed-by-another-birth "
                                "person=%s candidates=%d",
                                birth_id, len(matches),
                            )
                            continue
                    else:
                        # M094/S04 cross-year arm: a register death in the
                        # NEXT calendar year (the measured 14-month pair,
                        # b. 31 Aug 1866 / d. 20 Oct 1867) has no same-year
                        # candidate at all, so the parent cells decide.
                        candidate = self._unique_father_cell_partner(
                            birth_id, matches, births,
                            variant_table=variant_table,
                        )
                        if candidate is None:
                            logger.debug(
                                "[family-consistency] action=fold-skip "
                                "reason=cross-year-ambiguous person=%s "
                                "candidates=%d",
                                birth_id, len(matches),
                            )
                            continue
                    death_id = candidate
                if death_id not in self._people:
                    continue
                contradicting = self._birth_death_parent_corroboration(
                    birth_id, death_id,
                )
                if contradicting is None:
                    continue
                if contradicting:
                    self._withhold_death_register_grandparent_cell(
                        birth_id, death_id, contradicting, changes, logger,
                    )
                self._merge_identity(
                    birth_id, death_id, "child-birth-death-linked", changes, logger,
                )

    def _fold_near_miss(
        self, birth_id: str, death_ids: list[str],
    ) -> bool:
        """Is any death identity inside this birth's lifespan window at all?

        Used only to decide whether a refusal deserves a DEBUG line: the
        silence of a birth with no same-named death near it is uninteresting,
        while a same-named death the parent cells refused is exactly the
        question a maintainer asks when a death-only identity survives.
        Read-only."""
        birth = self._people.get(birth_id)
        if birth is None or not birth.birth_year:
            return False
        anchor = parse_date(birth.birth_year)
        if anchor is None:
            return False
        for death_id in death_ids:
            death = self._people.get(death_id)
            if death is None or not death.death_year:
                continue
            date = parse_date(death.death_year)
            if date is not None and _birth_death_lifespan_allows(anchor, date):
                return True
        return False

    def _birth_death_parent_corroboration(
        self, birth_id: str, death_id: str,
    ) -> tuple[str, ...] | None:
        """Which recorded parent edges of the death identity contradict the
        birth identity's family, or ``None`` when the two do not corroborate
        one child.

        The original contract is the exact parent-set comparison (INV-02):
        equal sets corroborate, disjoint or differently-stated sets refuse.
        M094/S02 adds the two asymmetric shapes a death register produces,
        both decided on recorded parent IDS only -- never a name similarity
        measure:

        * the death identity states FEWER parent cells than the birth
          identity (typically the father alone, because the mother cell's
          edge was withheld as the grandmother). A strict subset sharing at
          least one parent is missing data, not a second family;
        * the death identity's one extra cell names a parent of the shared
          parent (the register's grandmother-as-mother shape). The shared
          father cell is the positive corroboration; the extra cell is the
          known contradiction, returned so the caller can withhold it before
          the merge instead of grafting it onto the survivor.

        M094/S04 adds the origin-corroborated disjoint arm: a b-less death
        identity whose recorded parents all belong to a DIFFERENT family
        (the measured wrong-family mother edge, or the grandparent couple a
        father-generation resolution picked before the child's own birth row
        was processed) still corroborates one child when the death row's own
        stated ORIGIN -- or, when the register states no origin separately,
        the death event's own recorded place -- equals the birth identity's
        recorded birth place. That place comparison is the S01 origin
        channel's positive, equality-only comparison (``normalize_place``),
        and every recorded parent edge of the death identity is returned so
        the caller withholds it before the merge; the survivor keeps ONLY the
        birth identity's family. The arm requires a b-less death identity and
        a normalized-equal place pair, never a similarity measure (INV-02).
        A death identity whose recorded parent IS the birth identity is the
        degenerate same-name father/son shape (the father is the child's own
        recorded parent), never a fold: that pair must stay two people.

        A side that states no parents is left alone unless both sides are
        equally empty (the pre-M094/S02 equal-set behaviour), and two shared
        parents or two extra cells are outside this shape and refuse.
        Returns the recorded parent ids to withhold (empty for the
        equal/subset arms)."""
        birth_parents = set(self.parents_of(birth_id))
        death_parents = set(self.parents_of(death_id))
        if birth_parents == death_parents:
            return ()
        shared = birth_parents & death_parents
        if not shared:
            # A side that states no parents is left alone unless both sides
            # are equally empty (the equal-set arm above already returns ()
            # for that case). The origin-corroborated arm is about a b-less
            # death identity whose recorded parents belong to a DIFFERENT
            # family, so it requires BOTH sides to state parents: a
            # parentless death identity whose origin/event place happens to
            # equal the birth identity's birth place must not fold on name +
            # window + place equality alone (M094 review: the grandfather/
            # father-onto-son self-loop class).
            if not death_parents or not birth_parents:
                return None
            death = self._people.get(death_id)
            birth = self._people.get(birth_id)
            death_place = None
            if death is not None:
                death_place = death.death_origin_place or death.death_place
            if (
                death is not None
                and birth is not None
                and birth_id not in death_parents
                and death_place
                and birth.birth_place
                and not death.birth_year
                and not death.birth_place
                and normalize_place(death_place)
                == normalize_place(birth.birth_place)
            ):
                return tuple(sorted(death_parents))
            return None
        if death_parents < birth_parents:
            return ()
        extras = death_parents - birth_parents
        if len(shared) != 1 or len(extras) != 1:
            return None
        (shared_parent,) = shared
        (extra_parent,) = extras
        # The shared parent is the father in the register shape; a recorded
        # F label means the shared cell is the mother and the "grandparent"
        # reading does not hold, so refuse rather than guess (D-14/INV-02).
        shared_person = self._people.get(shared_parent)
        if shared_person is not None and shared_person.sex == "F":
            return None
        if extra_parent not in self.parents_of(shared_parent):
            return None
        return (extra_parent,)

    def _fold_window_admits(self, birth_id: str, death_id: str) -> bool:
        """The fold's own admission test for one birth/death identity pair:
        both are present, the birth is dated and death-less, the death is
        dated and states no birth data, the death falls inside
        ``_birth_death_lifespan_allows``, and their recorded parent cells
        corroborate one child (``_birth_death_parent_corroboration``).
        Read-only."""
        birth = self._people.get(birth_id)
        death = self._people.get(death_id)
        if birth is None or death is None:
            return False
        if not birth.birth_year or birth.death_year:
            return False
        if not death.death_year or death.birth_year or death.birth_place:
            return False
        birth_date = parse_date(birth.birth_year)
        death_date = parse_date(death.death_year)
        if birth_date is None or death_date is None:
            return False
        if not _birth_death_lifespan_allows(birth_date, death_date):
            return False
        return self._birth_death_parent_corroboration(birth_id, death_id) is not None

    def _recorded_parent_given_keys(
        self, person_id: str, variant_table: VariantTable,
    ) -> tuple[set[str], set[str]]:
        """The canonical given-name keys of this person's recorded parents
        -- (every parent, the stated-male subset). Read-only.

        Uses the same ``person_identity_key`` + reviewed variant table every
        other identity decision uses, so the comparison is curated equality
        (Johann/Johannes), never a similarity measure (INV-02)."""
        every: set[str] = set()
        males: set[str] = set()
        for parent_id in self.parents_of(person_id):
            parent = self._people.get(parent_id)
            if parent is None:
                continue
            key = person_identity_key(
                normalize_display_casing(parent.primary_given),
                normalize_display_casing(parent.primary_surname),
                variant_table,
            )
            if not key.is_matchable:
                continue
            every.add(key.given)
            if parent.sex == "M":
                males.add(key.given)
        return every, males

    def _father_cell_agrees(
        self, birth_id: str, death_id: str, variant_table: VariantTable,
    ) -> bool:
        """Do the two records' parent cells name the same father?

        A columnar death register's ``Father`` cell states the DECEASED's
        father, so for one child's birth and death rows it names the same man
        twice. When both sides state a male parent the comparison is on those
        recorded fathers; otherwise it falls back to the whole recorded
        parent-name set. Either way it is canonical given-name equality, so
        the register's grandmother-as-mother cell (which repeats the mother's
        given name) can satisfy the fallback while a genuinely different
        household (another father with another name) cannot."""
        birth_every, birth_males = self._recorded_parent_given_keys(
            birth_id, variant_table,
        )
        death_every, death_males = self._recorded_parent_given_keys(
            death_id, variant_table,
        )
        if birth_males and death_males:
            return bool(birth_males & death_males)
        return bool(birth_every & death_every)

    def _unique_father_cell_partner(
        self, birth_id: str, death_ids: list[str], births: list[str],
        *, variant_table: VariantTable,
    ) -> str | None:
        """The unique CROSS-YEAR death identity whose recorded father cell
        names this birth identity's father, or ``None``.

        ``_unique_same_year_partner`` disambiguates the two-Johann shape by
        exact calendar year. A register death that falls in the NEXT year (the
        measured 14-month pair) has no same-year candidate at all, so that
        guard leaves the whole pair split even though the death row's father
        cell names the birth's father. This arm is the same disambiguation one
        step weaker, and it stays narrow by requiring BOTH directions: among
        the death identities the lifespan window and parent corroboration
        admit, exactly ONE must agree on the father, and that death's own
        unique father-agreeing birth must be this one. Two agreeing deaths, or
        a death two births claim equally, refuse -- R099's
        two-distinct-death-events signal is preserved, and the pair stays two
        people (INV-02: no similarity measure, no nearest-neighbour guess)."""
        agreeing = [
            candidate_id for candidate_id in death_ids
            if candidate_id != birth_id
            and self._fold_window_admits(birth_id, candidate_id)
            and self._father_cell_agrees(birth_id, candidate_id, variant_table)
        ]
        if len(agreeing) != 1:
            return None
        only = agreeing[0]
        back = [
            other_birth_id for other_birth_id in births
            if other_birth_id != only
            and self._fold_window_admits(other_birth_id, only)
            and self._father_cell_agrees(
                other_birth_id, only, variant_table,
            )
        ]
        if len(back) != 1 or back[0] != birth_id:
            return None
        return only

    def _unique_same_year_partner(
        self, anchor_id: str, candidate_ids: list[str], *, anchor_is_birth: bool,
    ) -> str | None:
        """The unique same-calendar-year candidate closest to ``anchor_id``
        under exact date arithmetic, or ``None``.

        ``anchor_is_birth`` selects the direction: a birth looks for its
        death identity and a death for its birth identity, so the caller can
        require MUTUAL uniqueness before folding. Two guards make this the
        narrow M094/S02 disambiguation rather than a nearest-neighbour
        match: only a candidate in the SAME calendar year qualifies (a
        candidate in another year leaves the pair ambiguous, which preserves
        R099's two-distinct-death-events signal for one birth identity), and
        a tie between two candidates refuses. Exact year/day arithmetic only
        -- never a similarity measure (INV-02)."""
        anchor = self._people.get(anchor_id)
        if anchor is None:
            return None
        anchor_date = parse_date(
            anchor.birth_year if anchor_is_birth else anchor.death_year
        )
        if anchor_date is None:
            return None
        ranked: list[tuple[int, int, str]] = []
        for candidate_id in candidate_ids:
            if candidate_id == anchor_id or candidate_id not in self._people:
                continue
            candidate = self._people[candidate_id]
            candidate_date = parse_date(
                candidate.death_year if anchor_is_birth else candidate.birth_year
            )
            if candidate_date is None or candidate_date.year != anchor_date.year:
                continue
            if anchor_is_birth:
                birth_id, death_id = anchor_id, candidate_id
                birth_date, death_date = anchor_date, candidate_date
            else:
                birth_id, death_id = candidate_id, anchor_id
                birth_date, death_date = candidate_date, anchor_date
            if not _birth_death_lifespan_allows(birth_date, death_date):
                continue
            if self._birth_death_parent_corroboration(birth_id, death_id) is None:
                continue
            gap = death_date.approx_day_number() - birth_date.approx_day_number()
            ranked.append((gap, int(candidate_id[1:]), candidate_id))
        if not ranked:
            return None
        ranked.sort()
        if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
            return None
        return ranked[0][2]

    def _apply_parent_cell_sexes(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Apply each recorded parent-cell sex to its parent Person, filling
        only a still-unsexed parent (Fix 2/A'). Runs AFTER the parent-cell
        shift repair (sub-pass 5c): a cell the repair re-attributed already
        carries its corrected sex and is skipped, and a parent the repair
        deliberately left unsexed is skipped too because this only fills a
        gap, never overwrites or guesses. The same-sex co-parent guard that
        follows can then judge a pair that was previously two unsexed
        parents (the arbitrary HUSB/WIFE shape). Idempotent: claims are
        consumed here, so a second reconcile call finds none."""
        claims = self._parent_cell_sex_claims
        self._parent_cell_sex_claims = []
        for parent_id, sex, fact_source in claims:
            parent = self._people.get(parent_id)
            if parent is None or parent.sex is not None:
                continue
            self.merge_person_attrs(
                parent_id, sex=sex, fact_sources={"sex": fact_source},
            )
            self._record_consistency_change(
                changes, logger,
                action="apply-parent-cell-sex",
                reason="apply-parent-cell-sex",
                person_id=parent_id,
                birth_year=parent.birth_year,
                death_year=parent.death_year,
            )
