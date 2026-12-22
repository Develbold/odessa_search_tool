"""Structural integrity checks and edge withholding for the person graph (INV-03: reject the edge, never the person)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .graph_identity_keys import _fold_umlaut_surname
from .graph_records import (
    MAX_PARENTS_PER_CHILD,
    MAX_SPOUSE_GENERATION_YEAR_DELTA,
    FamilyConsistencyChange,
)
from .graph_vital_agreement import (
    _contested_death_could_spare_child,
    _extract_year,
    _spouse_years_conflict,
    _windows_overlap,
)
from .models import RelationType
from .normalization import PersonKey, VariantTable, normalize_name, person_identity_key
from .sanity import MIN_MARRIAGE_AGE_YEARS, check_parent_child

if TYPE_CHECKING:
    import networkx as nx

    from .models import FactSource, Person


class StructuralIntegrityMixin:
    # Annotation-only declarations of the state ``PersonGraph.__init__``
    # creates: this mixin reads them off ``self``, and nothing here binds a
    # value (no runtime effect). Keep the types in step with ``graph.py``.
    _marriage_provenance: dict[frozenset[str], dict[str, FactSource]]
    _marriage_version: int
    _marriages: dict[frozenset[str], tuple[str | None, str | None]]
    _parent_child_graph: nx.DiGraph
    _people: dict[str, Person]
    _topology_version: int
    _withheld_parent_child_pairs: set[tuple[str, str]]
    g: nx.MultiDiGraph
    spouse_generation_conflict_guard: bool

    def withhold_relationship(
        self, person_a_id: str, person_b_id: str, rel_type: str, note: str,
    ) -> int:
        """Withhold every recorded edge of ``rel_type`` between these two
        people, in either direction (M042/S04). INV-03 shape: the edge is
        rejected, both Person nodes stay, and both get the explanatory
        note -- used when birth data arrives AFTER an edge was recorded and
        makes it impossible (a parent younger than the plausible minimum
        at the child's birth). Returns the number of edges removed.

        Only the graph's own mutation paths are touched: the parent-child
        index edge is removed alongside the relationship edge, the
        topology version is bumped (D085) because a pcg edge changed, and
        the phase-2 descendant set is not rebuilt (it only ever grows as
        the sweep discovers people; a withheld edge is still reviewable in
        the review index). No identity index entry is touched. The withheld
        pair is remembered (``_withheld_parent_child_pairs``) so the
        death-before-family pass does not read its absence as a complete
        family (M097/S05/R192)."""
        removed = 0
        for a, b in ((person_a_id, person_b_id), (person_b_id, person_a_id)):
            for key, data in list(self.g.get_edge_data(a, b, default={}).items()):
                if data["rel"].type != rel_type:
                    continue
                self.g.remove_edge(a, b, key=key)
                removed += 1
                if data["rel"].type == "parent-child":
                    self._withheld_parent_child_pairs.add(
                        (data["rel"].person_a, data["rel"].person_b),
                    )
        if removed and rel_type == "parent-child":
            for a, b in ((person_a_id, person_b_id), (person_b_id, person_a_id)):
                if self._parent_child_graph.has_edge(a, b):
                    self._parent_child_graph.remove_edge(a, b)
        if removed:
            self._topology_version += 1
            for person_id in (person_a_id, person_b_id):
                person = self._people.get(person_id)
                if person is not None and note not in person.notes:
                    person.notes.append(note)
        return removed

    def would_exceed_max_parents(self, child_id: str, parent_id: str) -> bool:
        """Would linking parent_id as a parent of child_id give child_id
        more than MAX_PARENTS_PER_CHILD *distinct* recorded parents?
        Real biological parents come in pairs; a 3rd distinct parent
        recorded for the same child is essentially always a name
        collision (a step-parent from a remarriage, in ODESSA's own
        family-sheet format, gets their own separate sheet/FAM rather
        than a 3rd slot on this one), not a legitimate blended family."""
        if not self._parent_child_graph.has_node(child_id):
            return False
        existing_parents = set(self._parent_child_graph.predecessors(child_id))
        if parent_id in existing_parents:
            return False
        return len(existing_parents) >= MAX_PARENTS_PER_CHILD

    def check_structural_integrity(
        self, person_a_id: str, person_b_id: str, rel_type: RelationType
    ) -> str | None:
        """Topology-only checks run before a new relationship edge is
        added, independent of any date-based plausibility check (see
        sanity.py). Returns a human-readable rejection reason, or None
        if the edge is fine to add.

        Deliberately says nothing about the two parents' recorded sexes.
        A same-sex pair can be a genuinely conflicting pair, but it can
        equally be one parent whose cell was shifted (M076/S02), and that
        is only decidable from the documents the whole graph holds -- so
        the check lives in :meth:`_withhold_same_sex_parent_edges`, after
        the cell-shift repair has had its chance."""
        conflicting_types = self.relation_types_between(person_a_id, person_b_id) - {rel_type}
        if conflicting_types:
            return (
                f"already recorded as {'/'.join(sorted(conflicting_types))} between these two people -- "
                f"can't also be {rel_type}"
            )
        if rel_type == "parent-child":
            if self.would_create_cycle(person_a_id, person_b_id):
                return (
                    "would make someone their own ancestor -- almost certainly two different "
                    "same-named people (e.g. across generations) merged into one"
                )
            if self.would_exceed_max_parents(person_b_id, person_a_id):
                return (
                    f"child already has {MAX_PARENTS_PER_CHILD} recorded parents -- a 3rd distinct "
                    "parent is very likely a different, same-named person merged in error"
                )
        return None

    def _childbearing_window(self, person_id: str, spouse_id: str) -> tuple[int, int] | None:
        """The (first, last) recorded birth year of the children this person
        shares with ``spouse_id``, or None when no such child states a year.

        "Shares" means both people are recorded parents of the child -- the
        parent-pair data the record itself states, never a name guess. A
        missing/unparseable birth year contributes nothing (absence of
        evidence is not evidence of absence), so a childbearing window exists
        only when the record actually dates the children of this union."""
        years: list[int] = []
        for child_id in self.children_of(person_id):
            if not self._parent_child_graph.has_node(child_id):
                continue
            parents = set(self._parent_child_graph.predecessors(child_id))
            if spouse_id not in parents:
                continue
            year = _extract_year(self._people[child_id].birth_year)
            if year is not None:
                years.append(year)
        if not years:
            return None
        return (min(years), max(years))

    def concurrent_spouse_conflict(
        self, person_id: str, candidate_spouse_id: str,
    ) -> str | None:
        """The existing spouse whose recorded childbearing window overlaps
        the window shared with ``candidate_spouse_id``, or None.

        Two wives whose dated children interleave cannot be two marriages of
        one man (M042/S05's spouse-consistency rule): the record's own
        childbearing years are the evidence that two same-named men were
        fused. A spouse with no dated children has no window and conflicts
        with nothing -- the ordinary remarriage case must not be split. Read
        only; the caller decides between splitting and withholding."""
        candidate_window = self._childbearing_window(person_id, candidate_spouse_id)
        if candidate_window is None:
            return None
        for spouse_id in self.spouses_of(person_id):
            if spouse_id == candidate_spouse_id:
                continue
            window = self._childbearing_window(person_id, spouse_id)
            if window is not None and _windows_overlap(window, candidate_window):
                return spouse_id
        return None

    def _ancestor_ids(self, person_id: str) -> set[str]:
        """Every recorded ancestor of ``person_id`` via parent-child edges.

        An iterative walk with a ``seen`` set, not recursion: the
        parent-child graph can hold a cycle (a withheld edge still reaches an
        imported family), and a crawl must not hang on a malformed corpus.
        Read-only -- the caller only asks a question."""
        seen: set[str] = set()
        stack = [person_id]
        while stack:
            current = stack.pop()
            if not self._parent_child_graph.has_node(current):
                continue
            for parent_id in self._parent_child_graph.predecessors(current):
                if parent_id in seen:
                    continue
                seen.add(parent_id)
                stack.append(parent_id)
        return seen

    def _are_ancestor_descendant(self, left_id: str, right_id: str) -> bool:
        """True when one id is a recorded ancestor of the other.

        Structural, never name-based: the marriage guard's only
        disambiguating signal is that the two same-surname spouses stand in
        different generations of one family (M069)."""
        return (
            left_id in self._ancestor_ids(right_id)
            or right_id in self._ancestor_ids(left_id)
        )

    def spouse_generation_conflict(
        self,
        person_id: str,
        candidate_spouse_id: str,
        candidate_marriage_year: str | None = None,
    ) -> str | None:
        """The father/son same-surname collision reason, or None.

        ``person_id`` is the person whose two marriages collide,
        ``candidate_spouse_id`` the spouse a marriage is about to be
        recorded for, and ``candidate_marriage_year`` that marriage's stated
        year (when omitted, the year already recorded for the pair is used --
        the review-apply path records the marriage first). A conflict needs
        all three signals from the sources themselves:

        * ``candidate_spouse_id`` and one already recorded spouse share one
          canonical surname (``normalize_name`` -- casefolded and
          punctuation-folded, never edit distance; INV-02 forbids a
          similarity guess),
        * those two spouses are ancestor and descendant of each other in the
          parent-child graph, and
        * both marriages state a year and those years are within
          ``MAX_SPOUSE_GENERATION_YEAR_DELTA``.

        That shape is one marriage register event whose groom resolved by
        name-only matching to the wrong generation -- a father instead of his
        son -- so the second union is not a marriage at all (M069). Serial
        remarriage years apart, a missing year on either side, an unrelated
        same-surname pair, and a different-surname pair all return None: the
        ordinary paths must stay untouched.

        Read-only: it never mutates the graph, adds a note or bumps a memo.
        INV-03 lives in the caller, which withholds the edge and keeps both
        Person nodes."""
        found = self._spouse_generation_conflict_pair(
            person_id, candidate_spouse_id, candidate_marriage_year,
        )
        return None if found is None else found[1]

    def spouse_generation_conflict_spouse(
        self,
        person_id: str,
        candidate_spouse_id: str,
        candidate_marriage_year: str | None = None,
    ) -> str | None:
        """The already recorded spouse :meth:`spouse_generation_conflict`
        flags, or None.

        Same predicate, same signals, same read-only guarantee -- the id is
        separated out because the crawl's withhold guard puts its INV-03
        note on all three nodes involved (the bride, the candidate groom and
        the groom already recorded), and only the predicate knows which
        existing spouse is the colliding one. Callers that only need the
        reviewable reason call :meth:`spouse_generation_conflict`."""
        found = self._spouse_generation_conflict_pair(
            person_id, candidate_spouse_id, candidate_marriage_year,
        )
        return None if found is None else found[0]

    def _spouse_generation_conflict_pair(
        self,
        person_id: str,
        candidate_spouse_id: str,
        candidate_marriage_year: str | None = None,
    ) -> tuple[str, str] | None:
        """``(existing_spouse_id, reason)`` for the collision, or None.

        The one implementation behind both public predicates; keep the
        wording here so the reason and the id can never disagree."""
        person = self._people.get(person_id)
        candidate = self._people.get(candidate_spouse_id)
        if person is None or candidate is None or person_id == candidate_spouse_id:
            return None
        if candidate_marriage_year is None:
            recorded = self.recorded_marriage(person_id, candidate_spouse_id)
            candidate_marriage_year = recorded[0] if recorded is not None else None
        candidate_year = _extract_year(candidate_marriage_year)
        if candidate_year is None:
            return None
        candidate_surname = normalize_name(candidate.primary_surname)
        if not candidate_surname:
            return None
        for existing_spouse_id in self.spouses_of(person_id):
            if existing_spouse_id == candidate_spouse_id:
                continue
            existing = self._people.get(existing_spouse_id)
            if existing is None:
                continue
            if normalize_name(existing.primary_surname) != candidate_surname:
                continue
            if not self._are_ancestor_descendant(existing_spouse_id, candidate_spouse_id):
                continue
            recorded = self.recorded_marriage(person_id, existing_spouse_id)
            existing_year = _extract_year(recorded[0] if recorded is not None else None)
            if existing_year is None:
                continue
            if abs(existing_year - candidate_year) > MAX_SPOUSE_GENERATION_YEAR_DELTA:
                continue
            return existing_spouse_id, (
                f"{candidate.display_name()} and {existing.display_name()} share the "
                f"surname {candidate.primary_surname!r}, are ancestor and descendant "
                f"of each other, and both marriages are dated "
                f"{candidate_year} and {existing_year} (within "
                f"{MAX_SPOUSE_GENERATION_YEAR_DELTA} year) -- one marriage register "
                "event whose groom resolved to the wrong generation, not a second "
                "marriage"
            )
        return None

    def withhold_spouse_generation_collisions(
        self,
    ) -> list[tuple[str, str, str, str]]:
        """Surviving father/son collisions over the finished parent-child graph.

        Each item is ``(bride_id, phantom_groom_id, standing_groom_id, reason)``
        and the phantom marriage has already been removed from ``_marriages``.

        The record-time guard asks ancestor/descendant before the crawl has
        finished resolving pair-specific identities, so a collision whose
        parent edge is only finalized later (in
        ``reconcile_family_consistency``) escapes it: the phantom marriage
        fact is recorded but its spouse edge is never added, and the census
        still counts ``would_withhold``. This pass re-runs the exact same
        predicate over the finished graph -- for each recorded marriage, the
        groom that collides with a standing spouse edge is the phantom -- and
        removes that phantom marriage, keeping every person node (INV-03)
        and never guessing by name (INV-02). Returns [] when the guard is
        rolled back (``--no-spouse-generation-conflict``).
        """
        if not self.spouse_generation_conflict_guard:
            return []
        withheld: list[tuple[str, str, str, str]] = []
        for person_a, person_b, _year, _place, _sources in self.recorded_marriages():
            for person_id, candidate_id in (
                (person_a, person_b),
                (person_b, person_a),
            ):
                reason = self.spouse_generation_conflict(person_id, candidate_id)
                if reason is None:
                    continue
                standing = self.spouse_generation_conflict_spouse(
                    person_id, candidate_id,
                ) or ""
                key = frozenset({person_id, candidate_id})
                self._marriages.pop(key, None)
                self._marriage_provenance.pop(key, None)
                withheld.append((person_id, candidate_id, standing, reason))
                break
        return withheld

    def spouse_set_has_birth_year_conflict(
        self, person_id: str, candidate_spouse_id: str | None = None,
    ) -> bool:
        """Would this person's spouse set -- optionally including one new
        candidate -- contain a pair of birth years far enough apart for the
        post-crawl ``split_fused_spouses`` pass to separate?

        The crawl's three-spouse cap must not preempt that split (M044/S02).
        A single no-year candidate can still belong to a cluster while two
        existing spouses conflict with each other, so this checks every pair
        in the combined set, not just the candidate against the incumbents.
        A missing year conflicts with nothing, exactly as in
        ``_spouse_years_conflict``."""
        spouse_ids = self.spouses_of(person_id)
        if candidate_spouse_id is not None and candidate_spouse_id not in spouse_ids:
            spouse_ids = spouse_ids + [candidate_spouse_id]
        for index, spouse_a in enumerate(spouse_ids):
            for spouse_b in spouse_ids[index + 1:]:
                if _spouse_years_conflict(
                    self._people[spouse_a].birth_year,
                    self._people[spouse_b].birth_year,
                ):
                    return True
        return False

    # ------------------------------------------------------------------
    # Post-crawl row-provenance guards (M063/S02)
    # ------------------------------------------------------------------

    def withhold_surname_harvest(
        self, variant_table: VariantTable | None = None,
    ) -> int:
        """Remove every ``person.surnames`` entry that no row naming the
        person supports, and return the number of entries removed.

        The accumulator (``extraction.self_surname_aliases``, merged in
        ``crawl.process_search_hit``) harvests ``geb. X`` / ``verh. X``
        markers anywhere in a document, including remarks and neighbouring
        families' rows that share a result page. The S01 census's counter 15
        established the legitimate set: a surname is the person's OWN-CELL
        surname when its casefold+umlaut fold matches the person's
        ``primary_surname``, and a SPOUSE surname when its casefold matches a
        recorded spouse's ``primary_surname``. Anything else was harvested
        from the page context, not from a row naming this person.

        Two deliberate narrowings keep this guard from undoing legitimate
        work:

        1. The ``ue`` -> ``u`` fold is the census's own widen
           (:func:`_fold_umlaut_surname`) and the only one applied.
        2. When a variant table is supplied, a surname it explicitly links
           to the person's primary surname is kept too. That link is the
           engine's sanctioned identity route (INV-02), so both spellings of
           one family name stay on the node exactly as
           ``tests/test_crawl_surname_variants.py`` requires; the census
           counts those spellings as harvest because it has no variant
           table, which is a measuring-instrument limitation, not a licence
           to strip them from the graph.

        Removing a surname is display-only: ``person.surnames`` is neither
        the identity key nor part of ``lineage()`` reachability, and
        ``person_stable_id`` reads only ``primary_surname``. No memo depends
        on this set, so nothing needs a version bump. Every person whose set
        shrinks keeps the node and gains an INV-03 note naming the removed
        COUNT only -- never a surname string or a person id.

        Spouse lookup goes through the shared family index
        (:meth:`_indexed_spouses_of`), so the whole pass is O(people + edges)
        -- the index is built once from the final topology, not per person.
        """
        removed_total = 0
        for person in self.people():
            own_surname = _fold_umlaut_surname(person.primary_surname.casefold())
            spouse_surnames = {
                self._people[spouse_id].primary_surname.casefold()
                for spouse_id in self._indexed_spouses_of(person.id)
                if spouse_id in self._people
            }
            canonical_own_surname = (
                person_identity_key(
                    person.primary_given, person.primary_surname, variant_table,
                ).surname
                if variant_table is not None
                else None
            )

            kept: set[str] = set()
            removed = 0
            for surname in person.surnames:
                folded = _fold_umlaut_surname(surname.casefold())
                if folded == own_surname:
                    kept.add(surname)
                    continue
                if surname.casefold() in spouse_surnames:
                    kept.add(surname)
                    continue
                if canonical_own_surname is not None:
                    canonical = person_identity_key(
                        person.primary_given, surname, variant_table,
                    ).surname
                    if canonical == canonical_own_surname:
                        kept.add(surname)
                        continue
                removed += 1

            if removed:
                person.surnames = kept
                self.merge_person_attrs(
                    person.id,
                    notes=[
                        f"Withheld {removed} surname spelling(s) harvested from "
                        "page neighbours: only this person's own-cell surname and "
                        "a recorded marriage partner's surname are kept (row "
                        "provenance guard, INV-03)."
                    ],
                )
                removed_total += removed
        return removed_total

    def _withhold_death_register_grandparent_cell(
        self, birth_id: str, death_id: str, parent_ids: tuple[str, ...],
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a death identity's contradicting parent cells before
        that identity folds into its birth record.

        The merge moves every edge of the death identity onto the survivor,
        so leaving these cells in place would hand the child extra recorded
        parents -- over ``MAX_PARENTS_PER_CHILD``, so the terminal grandmother
        gate (which decides on exactly two) would never see them and the
        export would pair a son with his mother. Two shapes reach here: the
        register's grandmother-as-mother cell (a parent of the shared father)
        and the M094/S04 origin-corroborated disjoint row (a death identity
        whose recorded parents belong to a different family entirely).
        INV-03 shape: ``withhold_relationship`` rejects the cell edge, keeps
        both Person nodes, and both carry the note (which the merge then
        moves onto the survivor)."""
        child = self._people.get(birth_id)
        if child is None:
            return
        shared_parents = set(self.parents_of(birth_id)) & set(
            self.parents_of(death_id)
        )
        for parent_id in parent_ids:
            parent = self._people.get(parent_id)
            if parent is None:
                continue
            is_grandparent_cell = any(
                parent_id in self.parents_of(shared_id)
                for shared_id in shared_parents
            )
            if is_grandparent_cell:
                note = (
                    "Family consistency pass withheld the parent-child edge from "
                    f"the death record of {child.display_name()} to "
                    f"{parent.display_name()}: the row's parent cell names the "
                    "child's grandparent (the father's own recorded parent), not "
                    "the child's parent -- verify against the source documents."
                )
                reason = "grandmother-as-mother"
            else:
                note = (
                    "Family consistency pass withheld the parent-child edge from "
                    f"the death record of {child.display_name()} to "
                    f"{parent.display_name()}: the death row's parent cell names "
                    "a different family than the birth record's recorded parents, "
                    "while the row's own stated origin (or its event place) "
                    "matches this child's recorded birth place -- the death is "
                    "this child's, the cell is not; verify against the source "
                    "documents."
                )
                reason = "death-row-origin-corroborated"
            removed = self.withhold_relationship(
                parent_id, death_id, "parent-child", note,
            )
            if not removed:
                continue
            death = self._people.get(death_id)
            self._record_consistency_change(
                changes, logger,
                action="withhold-edge",
                reason=reason,
                person_id=death_id,
                related_ids=(parent_id,),
                birth_year=child.birth_year,
                death_year=death.death_year if death is not None else None,
            )

    def _withhold_same_sex_parent_edges(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold the parent edge that leaves a child with two parents of
        one recorded sex (sub-pass 5c's terminal step).

        Sex is only ever set from an explicit row label (D-14), never guessed
        from a name, so a child recorded under two fathers (or two mothers)
        is almost certainly two different same-named people or a conflicting
        source row rather than a real couple -- exporting it would render a
        same-sex HUSB/WIFE pair.

        This cannot live at edge-add time (the M077 shape that was reverted):
        one parent whose cell was SHIFTED produces the same signature, and
        the repair can only recognise it from the complete pair another
        document states for the same child -- evidence that arrives after the
        edge was offered. Rejecting at add time therefore deleted a true
        parent before sub-pass 5c could see the pair, which defeated the
        repair and made the export depend on document arrival order.

        So the crawl records every stated edge, 5c moves a shifted cell to
        its correct role, and only a pair still same-sex afterwards is a
        conflict. INV-03 shape: ``withhold_relationship`` removes the later
        parent's edge(s), keeps both Person nodes, and notes the reason on
        both. The earlier parent in numeric-id (discovery) order keeps the
        child, which is the outcome the former add-time gate produced
        ("the second edge is rejected").

        Scope is exactly two recorded parents, because that is the pair the
        export puts in HUSB/WIFE and the only shape this pass may decide. A
        child with MORE parents is already over ``MAX_PARENTS_PER_CHILD``
        and leaves an identity question (two non-empty, disagreeing parent
        sets are two people, never one to collapse) — withholding one of
        those edges would turn a deliberate split into a mergeable pair, so
        it is left to the duplicate predicate. A parent with no recorded sex
        is missing data, not a conflict, and is never counted. Idempotent:
        the survivor leaves fewer than two same-sex parents behind.
        """
        # One index build for the whole pass: withhold_relationship bumps the
        # topology counter, so asking per child would rebuild the index after
        # every removal (D217).
        _, _, parents_by = self._family_index()
        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            child = self._people[child_id]
            parents = sorted(
                set(parents_by.get(child_id, ())),
                key=lambda pid: int(pid[1:]),
            )
            if len(parents) != 2:
                continue
            first = self._people.get(parents[0])
            second = self._people.get(parents[1])
            if (
                first is None or second is None
                or first.sex not in ("M", "F")
                or second.sex != first.sex
            ):
                continue
            reason = (
                f"child already has a parent recorded {second.sex}; a second "
                f"{second.sex} parent would make a same-sex parent pair -- almost "
                "certainly two different same-named people or a conflicting "
                "source row"
            )
            note = (
                "Family consistency pass withheld the parent-child edge to "
                f"{child.display_name()} from {second.display_name()}: {reason} "
                "-- verify against the source documents."
            )
            removed = self.withhold_relationship(
                second.id, child_id, "parent-child", note,
            )
            if removed:
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-edge",
                    reason="same-sex-parent-pair",
                    person_id=child_id,
                    related_ids=(second.id,),
                    birth_year=child.birth_year,
                    death_year=second.death_year,
                )

    def _withhold_grandmother_mother_edges(
        self,
        variant_table: VariantTable,
        changes: list[FamilyConsistencyChange],
        logger: logging.Logger,
    ) -> None:
        """Withhold a "mother" edge that actually names the father's own
        recorded mother (the child's grandmother).

        The crawl-time register gate (``_register_mother_cell_resolution``
        rule 2) recognises this shape only when the father's parents are
        already recorded when the death row is resolved. A death register row
        visited BEFORE the father's family sheet therefore attaches the child
        to the grandmother as a second parent, and the export derives an
        inferred FAM pairing a son with his mother. This pass runs once after
        every document has merged, so the outcome no longer depends on which
        document the crawl happened to reach first.

        The signal is purely structural and name-keyed (INV-02): the child has
        exactly two recorded parents, one recorded-sex M (the father) and one
        recorded-sex F (the stated mother), and the mother's
        ``person_identity_key`` equals the identity key of one of the
        father's own recorded parents. The curated variant table is the only
        fold used, so a mother written under one spelling in the family sheet
        and another in the register resolves to the same woman while two
        genuinely different people never merge. A person of unrecorded sex, a
        child with fewer or more than two parents, and an unmatchable key
        (D-08) are all left untouched -- missing data is not a contradiction.

        INV-03 shape: ``withhold_relationship`` removes the mother->child
        edge, keeps both Person nodes, and appends the grandmother note to
        both. Idempotent: the survivor leaves fewer than two parents behind,
        so a second reconcile call finds nothing."""
        # One index build for the whole pass (the _withhold_same_sex_parent_edges
        # pattern): withhold_relationship bumps the topology counter, so asking
        # per child would rebuild the index after every removal (D217).
        _, _, parents_by = self._family_index()

        # Cache one identity key per person: the compare is asked once per
        # (child, father-parent) pair and the key itself is pure.
        key_cache: dict[str, PersonKey] = {}

        def identity_key(person_id: str) -> PersonKey | None:
            if person_id not in key_cache:
                person = self._people.get(person_id)
                if person is None:
                    return None
                key_cache[person_id] = person_identity_key(
                    person.primary_given, person.primary_surname,
                    variant_table,
                )
            return key_cache[person_id]

        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            child = self._people[child_id]
            parents = sorted(
                set(parents_by.get(child_id, ())),
                key=lambda pid: int(pid[1:]),
            )
            if len(parents) != 2:
                continue
            father = mother = None
            for parent_id in parents:
                parent = self._people.get(parent_id)
                if parent is None:
                    continue
                if parent.sex == "M":
                    father = parent
                elif parent.sex == "F":
                    mother = parent
            if father is None or mother is None:
                continue
            mother_key = identity_key(mother.id)
            if mother_key is None or not mother_key.is_matchable:
                continue
            matched_parent = None
            for grandparent_id in sorted(
                set(parents_by.get(father.id, ())),
                key=lambda pid: int(pid[1:]),
            ):
                grandparent_key = identity_key(grandparent_id)
                if (
                    grandparent_key is not None
                    and grandparent_key.is_matchable
                    and grandparent_key == mother_key
                ):
                    matched_parent = grandparent_id
                    break
            if matched_parent is None:
                continue
            reason = (
                f"the stated mother is {father.display_name()}'s recorded mother "
                "(the child's grandmother), not the child's mother"
            )
            note = (
                "Family consistency pass withheld the parent-child edge to "
                f"{child.display_name()} from {mother.display_name()}: {reason} "
                "-- verify against the source documents."
            )
            removed = self.withhold_relationship(
                mother.id, child_id, "parent-child", note,
            )
            if removed:
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-edge",
                    reason="grandmother-as-mother",
                    person_id=child_id,
                    related_ids=(mother.id,),
                    birth_year=child.birth_year,
                    death_year=mother.death_year,
                )

    def _withhold_self_as_parent_child_edges(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a parent-child edge whose two sides share one content id.

        A FAM whose parent and child carry the same ``person_stable_id``
        (identical name key and canonicalized vital content) states one
        person on both sides of a parent-child fact, and a person cannot be
        their own parent. The crawl splits the dateless same-named child
        onto its own node, but when no record states a distinguishing datum
        the two nodes' content ids stay byte-identical, so the export still
        renders a father and a child a consumer cannot tell apart (the
        measured father-as-own-child shape).

        This is a terminal pass (always run, no field rollback) exactly like
        the grandmother gate: the contradiction is structural and stated,
        not a repair choice. INV-03 shape: ``withhold_relationship`` removes
        the edge, keeps both Person nodes, and notes the reason on both. A
        parent and child whose content differs (the child states its own
        birth data) are never touched. Idempotent: the survivor leaves no
        same-content parent-child edge behind.
        """
        _, _, parents_by = self._family_index()
        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            child = self._people[child_id]
            child_content = self.person_stable_id(child)
            for parent_id in sorted(
                set(parents_by.get(child_id, ())),
                key=lambda pid: int(pid[1:]),
            ):
                parent = self._people.get(parent_id)
                if parent is None:
                    continue
                if self.person_stable_id(parent) != child_content:
                    continue
                reason = (
                    "parent and child share the same recorded content "
                    "(name and vital data) -- one person cannot be their own parent"
                )
                note = (
                    "Family consistency pass withheld the parent-child edge to "
                    f"{child.display_name()} from {parent.display_name()}: {reason} "
                    "-- verify against the source documents."
                )
                removed = self.withhold_relationship(
                    parent_id, child_id, "parent-child", note,
                )
                if removed:
                    self._record_consistency_change(
                        changes, logger,
                        action="withhold-edge",
                        reason="self-as-parent",
                        person_id=child_id,
                        related_ids=(parent_id,),
                        birth_year=child.birth_year,
                        death_year=parent.death_year,
                    )

    def _withhold_same_sex_spouse_edges(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a spouse edge between two people of the same recorded sex.

        Sex is only ever set from an explicit row label (D-14), never guessed
        from a name, so a spouse pair carrying the same recorded sex is a
        mis-parsed source row or a wrongly merged same-named person --
        exporting it would render a same-sex HUSB/WIFE FAM. The crawl-time
        spouse guard cannot judge an edge a later document or a
        family-consistency repair created, so this terminal pass re-checks
        every spouse edge over the finished graph (always run, like the
        grandmother gate). INV-03 shape: the spouse edge and any recorded
        marriage between the pair are withheld, both people are kept, note
        on both. A pair with unrecorded or opposite sex is untouched.
        Idempotent: the survivor leaves no same-sex spouse edge behind.
        """
        for rel in list(self.relationships()):
            if rel.type != "spouse":
                continue
            person_a = self._people.get(rel.person_a)
            person_b = self._people.get(rel.person_b)
            if (
                person_a is None or person_b is None
                or person_a.sex not in ("M", "F")
                or person_b.sex != person_a.sex
            ):
                continue
            reason = (
                f"both spouses carry the same recorded sex ({person_a.sex}) "
                "-- one of them is very likely a mis-parsed source row or a "
                "wrongly merged same-named person"
            )
            note = (
                "Family consistency pass withheld the spouse edge to "
                f"{person_b.display_name()} from {person_a.display_name()}: "
                f"{reason}. Verify against the source documents."
            )
            for person in (person_a, person_b):
                if note not in person.notes:
                    person.notes.append(note)
            key = frozenset({person_a.id, person_b.id})
            self._marriages.pop(key, None)
            self._marriage_provenance.pop(key, None)
            self._marriage_version += 1
            self.withhold_relationship(
                person_a.id, person_b.id, "spouse", note,
            )
            self._record_consistency_change(
                changes, logger,
                action="withhold-edge",
                reason="same-sex-spouses",
                person_id=person_a.id,
                related_ids=(person_b.id,),
                birth_year=person_a.birth_year,
                death_year=person_b.death_year,
            )

    def _withhold_impossible_marriages(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a recorded marriage whose stated year precedes one
        spouse's recorded birth year by more than the plausible minimum
        marriage age.

        The record-time marriage gate (``sanity.check_marriage``) can only
        judge a union whose spouses already carry birth data when the
        marriage row is applied; a husband's birth year often arrives later,
        from a different document, and then the recorded union silently
        stays impossible -- the measured marriage register shape, where a
        same-named groom born in 1906 kept the 1892 marriage of a different
        same-named man. This terminal pass re-runs the arithmetic over the
        finished graph: a union whose stated year falls before
        ``birth + MIN_MARRIAGE_AGE_YEARS`` for either spouse cannot be that
        spouse's, so both the marriage record and the spouse edge are
        withheld (INV-03 shape: the facts are rejected, both people are
        kept) with a reviewable note on both -- never a guess about which
        same-named person the union really belongs to (INV-02).

        A union whose spouses state no birth year, or whose age at marriage
        is plausible, is untouched. Idempotent: the survivor leaves no
        impossible marriage behind.
        """
        for person_a, person_b, year, _place, _sources in self.recorded_marriages():
            marriage_year = _extract_year(year)
            if marriage_year is None:
                continue
            for person_id, other_id in ((person_a, person_b), (person_b, person_a)):
                person = self._people.get(person_id)
                if person is None:
                    continue
                birth_year = _extract_year(person.birth_year)
                if birth_year is None:
                    continue
                if marriage_year >= birth_year + MIN_MARRIAGE_AGE_YEARS:
                    continue
                other = self._people.get(other_id)
                reason = (
                    f"the stated marriage year {marriage_year} precedes "
                    f"{person.display_name()}'s recorded birth year "
                    f"{birth_year} by more than the plausible minimum "
                    f"marriage age ({MIN_MARRIAGE_AGE_YEARS}y), so the union "
                    "cannot be this person's"
                )
                note = (
                    "Family consistency pass withheld the recorded marriage "
                    f"(year {marriage_year}) between {person.display_name()} and "
                    f"{other.display_name() if other else other_id}: {reason} -- "
                    "verify which same-named person the union belongs to "
                    "against the source documents."
                )
                for recipient in (person, other):
                    if recipient is not None and note not in recipient.notes:
                        recipient.notes.append(note)
                key = frozenset({person_id, other_id})
                self._marriages.pop(key, None)
                self._marriage_provenance.pop(key, None)
                # The marriage-year projection is memoized on this counter
                # (M073/S02); a removal is a store mutation like any other.
                self._marriage_version += 1
                self.withhold_relationship(
                    person_id, other_id, "spouse", note,
                )
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-marriage",
                    reason="marriage-before-birth",
                    person_id=person_id,
                    related_ids=(other_id,),
                    birth_year=person.birth_year,
                    death_year=other.death_year if other else None,
                )
                break

    def _withhold_impossible_parent_child_edges(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Re-run the chronological parent-child check after the moves and
        reject any edge the parent's now-corrected death makes impossible.

        INV-03 shape: ``withhold_relationship`` removes the edge, keeps both
        Person nodes, and notes the reason on both. Only the death-versus-
        birth arithmetic (and a self-edge, which a bad merge can leave) is
        acted on; the ordinary structural checks already ran when the edge
        was first added.

        M060/S06 adds one arithmetic case ``check_parent_child`` cannot see,
        because it needs a birth year on both sides and the measured shape has
        none on the parent: an adult fragment whose other children are dated
        decades after a same-named "child" was born. The parent's own dated
        children state when it could bear children, and one person cannot be
        the parent of both this child and that family
        (``_child_predates_parent_family``). The edge is rejected, both people
        kept -- the Michael shape, where a 1926 death row attached a b.1799
        adult as the son of a woman whose children were born in the 1880s.

        M081/S02 narrows the death-versus-birth arm: when the parent's own
        statements record two or more DISTINCT death years, the derived
        ``death_year`` is whichever contested value won the merge, so the
        edge is not rejected on it unless every stated death year precedes
        the child's birth (``_contested_death_could_spare_child``). A
        contest that cannot flip the verdict is not a contest for this
        child: an edge whose parent's every stated death year is too early
        is withheld exactly like an uncontested early death. Missing or
        disagreeing data is not a contradiction -- the same silence rule
        the grandmother gate follows. The birth-gap arms and a self-edge are
        unaffected: their arithmetic does not rest on the death winner."""
        seen: set[tuple[str, str]] = set()
        # One index build for the whole pass: withhold_relationship bumps the
        # topology counter, so asking per edge would rebuild it per removal.
        _, children_by, _parents_by = self._family_index()
        for rel in list(self.relationships()):
            if rel.type != "parent-child":
                continue
            parent_id, child_id = rel.person_a, rel.person_b
            if (parent_id, child_id) in seen:
                continue
            seen.add((parent_id, child_id))
            if parent_id not in self._people or child_id not in self._people:
                continue
            parent = self._people[parent_id]
            child = self._people[child_id]
            violation = check_parent_child(parent, child)
            if violation is not None:
                reason = violation.reason
                reason_code = "parent-death-before-child-birth"
                if (
                    parent_id != child_id
                    and "before child's birth" in reason
                    and _contested_death_could_spare_child(parent, child)
                ):
                    # The arithmetic rests on whichever contested death year
                    # won the merge, so rejecting the edge on it would make
                    # the export depend on that arbitrary winner. The guard
                    # only declines when the contest could actually flip the
                    # verdict -- at least one stated death year leaves the
                    # child non-posthumous. When every stated year precedes
                    # the child's birth, the edge is impossible under every
                    # reading and is withheld like an uncontested early death.
                    continue
            elif parent_id == child_id:
                reason = "person is their own parent"
                reason_code = "parent-death-before-child-birth"
            else:
                reason = self._child_predates_parent_family(
                    parent_id, child_id, children_by,
                )
                if reason is None:
                    continue
                reason_code = "child-predates-parent-family"
            note = (
                f"Family consistency pass withheld the parent-child edge to "
                f"{child.display_name()}: {reason} -- verify against the source documents."
            )
            removed = self.withhold_relationship(
                parent_id, child_id, "parent-child", note,
            )
            if removed:
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-edge",
                    reason=reason_code,
                    person_id=child_id,
                    related_ids=(parent_id,),
                    birth_year=child.birth_year,
                    death_year=parent.death_year,
                )

    def flag_multiple_spouses(self) -> int:
        """Add a stable 'Linked to N spouses (names) -- verify ...' note
        to every person still linked to >=2 spouses, and return how many
        people were flagged.

        After split_fused_spouses has separated the conflicting clusters,
        a person with >=2 remaining spouses is the *legitimate* remarriage
        case -- one real person who married more than once (or a person
        whose spouses all carry no birth year, so no conflict was
        detectable). That person is not split, but the human reviewer
        must still see that multiple spouses exist and judge them, which
        this note makes visible in every export. The note is deduped by
        the 'Linked to ' prefix, so a re-run replaces the old note rather
        than stacking a second one (idempotent).

        M073/S02: the count is returned from THIS loop instead of the caller
        walking every person a second time for the summary line. The spouse
        lists come from the shared family index, so the whole pass is one
        index build plus O(people + edges) -- the old shape asked a
        full-scan ``spouses_of`` per person here and then again in the
        caller."""
        flagged = 0
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            spouse_ids = self.spouses_of(person_id)
            if len(spouse_ids) < 2:
                continue
            flagged += 1
            names = sorted(self._people[s].display_name() for s in spouse_ids)
            note = (
                f"Linked to {len(spouse_ids)} spouses ({', '.join(names)}) -- verify "
                "these are distinct marriages of one person, not two same-named people "
                "fused into one."
            )
            person = self._people[person_id]
            person.notes = [n for n in person.notes if not n.startswith("Linked to ")]
            person.notes.append(note)
        return flagged
