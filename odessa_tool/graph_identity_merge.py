"""Merging duplicate identities after the crawl (INV-02), including the cross-document family-row merge."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import replace
from typing import TYPE_CHECKING

from .graph_identity_keys import _shipped_variant_table
from .graph_records import (
    IDENTITY_EVIDENCE_EXACT,
    IDENTITY_EVIDENCE_FRAGMENT,
    IDENTITY_EVIDENCE_UNION,
    MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS,
    MAX_PARENTS_PER_CHILD,
    FamilyConsistencyChange,
    _symmetric_endpoint_order,
)
from .graph_records import logger as _graph_logger
from .graph_vital_agreement import (
    _CROSS_YEAR_MERGE_NOTE,
    _VITAL_FIELD_LABELS,
    MAX_CROSS_YEAR_DAY_MONTH_DELTA,
    _date_components_agree,
    _date_less_died_vs_dated_death,
    _distinct_dated_death_events,
    _extract_year,
    _spouse_years_conflict,
)
from .models import STATEMENT_FIELDS, Person, Relationship
from .normalization import (
    VariantTable,
    normalize_display_casing,
    normalize_place,
    person_identity_key,
)
from .sanity import MIN_MARRIAGE_AGE_YEARS, MIN_PARENT_CHILD_GAP_YEARS, parse_date

if TYPE_CHECKING:
    import networkx as nx

    from .graph_records import DeferredParentChildClaim
    from .models import FactSource


class IdentityMergeMixin:
    # Annotation-only declarations of the state ``PersonGraph.__init__``
    # creates: this mixin reads them off ``self``, and nothing here binds a
    # value (no runtime effect). Keep the types in step with ``graph.py``.
    _date_tallies: dict[str, dict[str, dict[str, set[str]]]]
    _deferred_parent_child_claims: list[DeferredParentChildClaim]
    _family_children: dict[str, list[str]]
    _family_edge_counts: dict[str, int]
    _family_index_version: int | None
    _family_parents: dict[str, list[str]]
    _family_spouses: dict[str, list[str]]
    _generation: dict[str, int]
    _identity_anchor_index: dict[str, str]
    _identity_index: dict[tuple[str, str, str | None], str]
    _identity_version: int
    _marriage_provenance: dict[frozenset[str], dict[str, FactSource]]
    _marriage_version: int
    _marriage_years_by_person: dict[str, list[int | None]]
    _marriage_years_version: int | None
    _marriages: dict[frozenset[str], tuple[str | None, str | None]]
    _parent_child_graph: nx.DiGraph
    _people: dict[str, Person]
    _phase2_descendants: set[str]
    _topology_version: int
    _withheld_parent_child_pairs: set[tuple[str, str]]
    direct_ancestors: set[str]
    g: nx.MultiDiGraph

    def _identity_key_groups(
        self, variant_table: VariantTable,
    ) -> dict[tuple[str, str], list[str]]:
        """People grouped by their canonical matchable name key, each group in
        deterministic id order. This is the same ``person_identity_key``
        vocabulary every identity decision uses; singleton groups are kept
        because a caller like the spouse repair must also be able to see that
        a name has no alternative identity."""
        groups: dict[tuple[str, str], list[str]] = {}
        for person_id, person in self._people.items():
            key = person_identity_key(
                normalize_display_casing(person.primary_given),
                normalize_display_casing(person.primary_surname),
                variant_table,
            )
            if not key.is_matchable:
                continue
            groups.setdefault((key.given, key.surname), []).append(person_id)
        for ids in groups.values():
            ids.sort(key=lambda pid: int(pid[1:]))
        return groups

    def _identity_groups(self, variant_table: VariantTable) -> list[list[str]]:
        """People grouped by their canonical matchable name key, in
        deterministic id order; singleton groups omitted. This is the same
        ``person_identity_key`` vocabulary every identity decision uses."""
        return [
            ids for ids in self._identity_key_groups(variant_table).values()
            if len(ids) > 1
        ]

    def _same_named_parent_child_in_group(
        self, keeper_id: str, duplicate_id: str, group_ids: list[str],
    ) -> bool:
        """True when merging these two candidates would fold a same-named
        PARENT (or child) into its own child (or parent).

        A same-named parent-child edge is positive structural evidence that
        two people are different (a person cannot be their own parent). The
        direct-pair check in ``_duplicate_merge_allowed`` only sees an edge
        between the two candidates; the measured M080/S03 shape has the
        dateless child split to ``distinct-from-{parent}`` while OTHER
        duplicate nodes of the parent sit in the same name group with no
        edge to the child. A content-equality merge of one of those parent
        duplicates into the child re-imports the parent's vitals and
        re-forms the father-as-own-child pair.

        The unsafe condition is content-specific: for a candidate X that is
        an endpoint of a same-named parent-child edge with R, the merge is
        refused only when the OTHER candidate's exported content equals
        R's. Merging a duplicate of the CHILD into the child (or a duplicate
        of the parent into the parent) stays allowed -- that is the ordinary
        duplicate collapse, and ``test_same_name_duplicate_rejoin`` /
        ``test_death_move_identity_guard`` pin it."""
        members = set(group_ids)
        if not members:
            return False
        _, children_by, parents_by = self._family_index()
        for candidate_id, other_id in (
            (keeper_id, duplicate_id), (duplicate_id, keeper_id),
        ):
            candidate = self._people.get(candidate_id)
            other = self._people.get(other_id)
            if candidate is None or other is None:
                continue
            other_content = self.person_stable_id(other)
            for related_id in (
                list(children_by.get(candidate_id, ()))
                + list(parents_by.get(candidate_id, ()))
            ):
                if related_id == other_id or related_id not in members:
                    continue
                related = self._people.get(related_id)
                if related is not None and self.person_stable_id(related) == other_content:
                    return True
        return False

    def _identity_fact_score(self, person_id: str) -> int:
        person = self._people[person_id]
        return sum(
            1 for value in (
                person.birth_year, person.birth_place, person.death_year,
                person.death_place, person.death_context,
            ) if value
        )

    def _edge_count(self, person_id: str) -> int:
        """Incident relationship ROW count for one person, from the shared
        family index (M073/S01).

        This used to scan every relationship per call. The duplicate-merge
        keeper tie-break calls it once per candidate PAIR inside a nested
        same-name loop, which made that pass O(pairs x edges); the index is
        built once per topology version instead. Self-edges contribute one
        row to the count, exactly as the scan did (it counted a row when
        either endpoint matched)."""
        self._family_index()
        return self._family_edge_counts.get(person_id, 0)

    @staticmethod
    def _has_vital_facts(person: Person) -> bool:
        return any(
            getattr(person, field_name) for field_name, _label in _VITAL_FIELD_LABELS
        )

    def _has_no_vital_facts(self, person_id: str) -> bool:
        return not self._has_vital_facts(self._people[person_id])

    def _family_index(
        self,
    ) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]]:
        """(person -> spouse ids, person -> child ids, person -> parent ids),
        rebuilt lazily when the topology version has moved on.

        ``spouses_of``/``children_of`` each scanned every relationship before
        M073/S01, which is the right cost for one call and quadratic for a
        pass that asks once per person. This index is the same information,
        built in one edge walk and keyed on ``_topology_version`` -- the D085
        invalidation signal every edge mutation already bumps -- so a stale
        index can never be served.

        The lists are RAW: one entry per relationship ROW, in insertion walk
        order, sorted by numeric id. Parallel evidence rows for the same pair
        therefore appear twice. That is deliberate -- the concurrent-union
        gate counts dated children and must dedupe by child itself (see
        ``_concurrent_union_evidence``), so collapsing rows here would change
        a repair decision. Public helpers that promise distinct ids dedupe at
        their own boundary.

        Both the parents half and ``_family_edge_counts`` come out of the
        same walk, so the per-person-degree question the duplicate-merge
        tie-break asks (``_edge_count``) is O(1) instead of one full scan per
        candidate pair. The counts include every relationship type and count
        ROWS, exactly like the scan they replace."""
        if self._family_index_version == self._topology_version:
            return self._family_spouses, self._family_children, self._family_parents
        spouses: dict[str, list[str]] = {}
        children: dict[str, list[str]] = {}
        parents: dict[str, list[str]] = {}
        edge_counts: dict[str, int] = {}
        for rel in self.relationships():
            edge_counts[rel.person_a] = edge_counts.get(rel.person_a, 0) + 1
            if rel.person_b != rel.person_a:
                edge_counts[rel.person_b] = edge_counts.get(rel.person_b, 0) + 1
            if rel.type == "spouse":
                spouses.setdefault(rel.person_a, []).append(rel.person_b)
                spouses.setdefault(rel.person_b, []).append(rel.person_a)
            elif rel.type == "parent-child":
                children.setdefault(rel.person_a, []).append(rel.person_b)
                parents.setdefault(rel.person_b, []).append(rel.person_a)
        for index in (spouses, children, parents):
            for ids in index.values():
                ids.sort(key=lambda pid: int(pid[1:]))
        self._family_spouses = spouses
        self._family_children = children
        self._family_parents = parents
        self._family_edge_counts = edge_counts
        self._family_index_version = self._topology_version
        return spouses, children, parents

    def _indexed_spouses_of(self, person_id: str) -> list[str]:
        return list(self._family_index()[0].get(person_id, ()))

    def _indexed_children_of(self, person_id: str) -> list[str]:
        return list(self._family_index()[1].get(person_id, ()))

    def _has_family_structure(self, person_id: str) -> bool:
        return bool(
            self._indexed_spouses_of(person_id)
            or self._indexed_children_of(person_id)
        )

    def _dated_family_event_years(self, person_id: str) -> list[int]:
        """The stated years of this person's recorded family events: each
        recorded marriage year and each child's stated birth year.

        A recorded marriage counts whether or not its spouse edge survived
        the crawl: ``record_marriage`` stores the union the source states for
        the pair, and the per-document gates routinely refuse the spouse
        *edge* while the marriage row itself is the positive statement that
        names this person as a participant (the measured 1848 infant shape:
        the marriage is recorded, the edge was rejected, and the child edges
        carry no birth year at all). Reading only linked spouses made the
        pass blind to exactly the family it exists to move.

        Undated events are simply absent -- a family that states no year
        anywhere cannot be judged against a death, and inventing a date
        would be a guess. Used by the death-before-family reattachment pass
        (where a family that starts after the death cannot be this person's)
        and by the duplicate-merge guard that keeps the two identities of
        that shape apart."""
        years: list[int] = []
        for marriage_year in self._recorded_marriage_years_by_person().get(
            person_id, (),
        ):
            if marriage_year is not None:
                years.append(marriage_year)
        for child_id in self._indexed_children_of(person_id):
            year = _extract_year(self._people[child_id].birth_year)
            if year is not None:
                years.append(year)
        return years

    def _plausible_family_event_years(
        self, person_id: str, birth_year: int,
    ) -> list[int]:
        """The dated family events that can be this person's own.

        ``_dated_family_event_years`` answers "is any family recorded for this
        person dated?", which is the right question everywhere else. This pass
        asks a different one: which of those events can plausibly be theirs at
        all? An event the person's own stated birth makes impossible -- a
        marriage before ``birth + MIN_MARRIAGE_AGE_YEARS``, a child born before
        ``birth + MIN_PARENT_CHILD_GAP_YEARS`` -- is a misattributed edge the
        chronological withhold pass rejects (sub-pass 11, INV-03), not evidence
        that part of the family is genuinely theirs.

        The distinction is load-bearing on the measured corpus: the 1848
        infant holds a b.1799 child edge (the coupled Michael shape) beside her
        1875 marriage, and reading that impossible edge as a pre-death family
        event shielded the whole family from this pass. Excluding it lets the
        pass judge the family the death actually contradicts, while the move
        itself still leaves that edge for sub-pass 11 to reject on its own
        arithmetic. An undated event stays absent, exactly as in
        ``_dated_family_event_years``.

        One recorded-union scan serves all callers (the same per-pass index
        ``_dated_family_event_years`` uses), so this stays O(edges)."""
        years: list[int] = []
        for marriage_year in self._recorded_marriage_years_by_person().get(
            person_id, (),
        ):
            if marriage_year is None:
                continue
            if marriage_year < birth_year + MIN_MARRIAGE_AGE_YEARS:
                continue
            years.append(marriage_year)
        for child_id in self._indexed_children_of(person_id):
            year = _extract_year(self._people[child_id].birth_year)
            if year is None:
                continue
            if year < birth_year + MIN_PARENT_CHILD_GAP_YEARS:
                continue
            years.append(year)
        return years

    def _recorded_marriage_years_by_person(self) -> dict[str, list[int | None]]:
        """``{person_id: [marriage year, ...]}`` from every recorded union.

        Built in one O(marriages) pass so the family-event projections do not
        rescan ``_marriages`` per person (the pass visits every person). Both
        endpoints of a union carry it: the source states that marriage for
        each of them, and the pair is recorded even when the spouse edge was
        refused. A union with no stated year keeps ``None`` so a caller that
        only needs the dated ones can filter once.

        M073/S02: the result is memoized on ``_marriage_version``. Every
        caller (the pass's per-person and per-candidate event projections)
        read it through ``.get(person_id)`` and iterate, so one shared map
        serves the whole pass -- the same lazy, version-keyed shape
        ``_family_index`` uses for the edge-derived helpers. Without the
        memo each ``_dated_family_event_years`` call rebuilt the whole map,
        which made the projection O(candidates x marriages)."""
        if self._marriage_years_version == self._marriage_version:
            return self._marriage_years_by_person
        by_person: dict[str, list[int | None]] = {}
        for key, (year, _place) in self._marriages.items():
            parsed = _extract_year(year)
            for person_id in key:
                by_person.setdefault(person_id, []).append(parsed)
        self._marriage_years_by_person = by_person
        self._marriage_years_version = self._marriage_version
        return by_person

    def _family_postdates_stated_death(self, person_id: str, other_id: str) -> bool:
        """Would merging these two same-named identities fuse a stated death
        with a family that the death makes impossible?

        Either person's stated death is compared with the union of the two
        identities' dated family events (a marriage year or a child's birth
        year). A family event more than one year after the death -- the same
        one-year posthumous allowance ``sanity`` applies -- means the family
        cannot belong to the dead person, so the pair is two people: the
        death-correct one and the one the family belongs to. Merging them
        would re-create the very contradiction the reattachment pass exists
        to remove (and would let a second reconcile call undo the move), so
        the merge is refused and both identities stay for a human."""
        years = (
            self._dated_family_event_years(person_id)
            + self._dated_family_event_years(other_id)
        )
        if not years:
            return False
        latest = max(years)
        for candidate_id in (person_id, other_id):
            death = parse_date(self._people[candidate_id].death_year)
            if death is not None and latest > death.year + 1:
                return True
        return False

    def _shares_family_neighbor(self, a_id: str, b_id: str) -> bool:
        return bool(
            set(self.spouses_of(a_id)) & set(self.spouses_of(b_id))
            or set(self.children_of(a_id)) & set(self.children_of(b_id))
        )

    def _birth_data_compatible(
        self, a_id: str, b_id: str, *,
        day_level_birth_tolerance: bool = False,
    ) -> bool:
        """Do two identities state the same birth data where both state
        any? A missing side is compatible; a stated pair must agree under the
        machinery's own comparisons (parsed components / normalize_place).

        ``day_level_birth_tolerance`` (M068/S03) relaxes only the DATE
        component: when True the two parsed dates need only agree on the YEAR,
        so a same-year day/month difference -- a transcription discrepancy
        between two sheets, not two people -- is compatible instead of a
        refusal. A different-year pair stays incompatible (the tolerance
        never widens years), and the place check and the ``_extract_year``
        fallback branch are unchanged. The separate
        ``keeper_year != duplicate_year`` refusal in
        ``_duplicate_merge_allowed`` (M060/S05) and that predicate's
        redundancy/anchor checks are untouched, so two data-bearing
        identities born the same year but holding their own families are
        still refused for redundancy, never merged by this tolerance alone.
        False (the default here) restores the pre-S03 year+month+day
        comparison exactly."""
        a, b = self._people[a_id], self._people[b_id]
        if a.birth_year and b.birth_year:
            left, right = parse_date(a.birth_year), parse_date(b.birth_year)
            if left is not None and right is not None:
                components = (
                    ("year",) if day_level_birth_tolerance
                    else ("year", "month", "day")
                )
                if not _date_components_agree(left, right, components):
                    return False
            elif _extract_year(a.birth_year) != _extract_year(b.birth_year):
                return False
        if a.birth_place and b.birth_place:
            if normalize_place(a.birth_place) != normalize_place(b.birth_place):
                return False
        return True

    def _birth_data_positively_agrees(self, a_id: str, b_id: str) -> bool:
        """Do two identities POSITIVELY state the same birth datum?

        Stricter than ``_birth_data_compatible``: at least one birth datum
        (year or place) must be stated on BOTH sides and compare equal under
        the machinery's own comparisons (``_extract_year`` /
        ``normalize_place``). A datum missing on either side is silence, not
        agreement, so two identities that state only a bare name never
        vouch for each other. A stated-but-different datum is disagreement
        and likewise fails. Used where a same-name identity's family
        structure is borrowed (the death-move parent harvest), never where a
        missing side is genuinely no evidence at all (duplicate merge)."""
        a, b = self._people[a_id], self._people[b_id]
        if a.birth_year and b.birth_year:
            left = _extract_year(a.birth_year)
            right = _extract_year(b.birth_year)
            if left is not None and right is not None and left == right:
                return True
        if a.birth_place and b.birth_place:
            if normalize_place(a.birth_place) == normalize_place(b.birth_place):
                return True
        return False

    def _states_only_agreed_vital_facts(
        self, subset_id: str, superset_id: str,
    ) -> bool:
        """Is ``subset_id``'s vital data an agreeing restatement of
        ``superset_id``'s?

        True only when the subset states at least one vital field and every
        field it states is ALSO stated by the other side with an agreeing
        reading, compared at the same field granularity ("birth year",
        "birth place", ...) ``_has_vital_facts`` uses and through the
        machinery's own comparisons (``_extract_year``, ``normalize_place``,
        ``DeathContext.display_value``).

        The asymmetry is the point (M064/S02): a bare restatement of the
        survivor's data adds no account of a second person, so it must not
        be counted as a competing data-bearing identity. A field the subset
        states and the other side does not -- a borrowed death, a foreign
        death place, a second war context -- is a datum the survivor lacks,
        i.e. new information about a person: not a restatement, and
        ``False``. A same-year date at higher precision ("21 Feb 1882"
        against "1882") is the same field reading, not a second datum.
        """
        subset = self._people[subset_id]
        superset = self._people[superset_id]
        stated = 0
        for field_name, _label in _VITAL_FIELD_LABELS:
            value = getattr(subset, field_name)
            if not value:
                continue
            stated += 1
            other = getattr(superset, field_name)
            if not other:
                return False
            if not self._vital_values_agree(field_name, value, other):
                return False
        return stated > 0

    @staticmethod
    def _vital_values_agree(field_name: str, left, right) -> bool:
        """Do two STATED vital values read as the same datum?

        The machinery's own comparisons, never a similarity measure: years
        through ``_extract_year`` (a same-year higher-precision date is the
        same reading), places through ``normalize_place``, a war context
        through ``DeathContext.display_value``. A field with no comparison
        here is not agreement -- fail closed rather than assume."""
        if field_name in ("birth_year", "death_year"):
            left_year = _extract_year(left)
            right_year = _extract_year(right)
            return (
                left_year is not None
                and right_year is not None
                and left_year == right_year
            )
        if field_name in ("birth_place", "death_place"):
            return normalize_place(left) == normalize_place(right)
        if field_name == "death_context":
            return left.display_value() == right.display_value()
        return False

    def _restatement_blocked_by_new_data(
        self, first_id: str, second_id: str, group_ids: list[str],
    ) -> list[str]:
        """The one-sided vital facts that keep this same-name pair split.

        Returns the labels of the vital fields ONE side states and the other
        does not, when the pair is the M064/S02 near miss of the agreeing
        restatement: both sides are data-bearing, every field they BOTH state
        agrees under the machinery's own comparisons, they share no parent
        and no relative, and not both hold a family -- yet one side also
        states a datum the other lacks (a borrowed death, a foreign place),
        so the pair is two accounts of a person rather than one restated.

        Empty list for every other shape: a contradiction (two different
        stated birth years), a pair with a parent or a shared spouse/child,
        a pair where both sides hold their own family (refused for
        redundancy, not for data), a pair whose fields do not overlap at all
        (no agreement to restate), and a group holding a third distinct
        account. Read-only; the reconcile pass turns a non-empty answer into
        the INV-03 note and the DEBUG ledger line.
        """
        if first_id == second_id:
            return []
        if self.relation_types_between(first_id, second_id):
            return []
        first, second = self._people[first_id], self._people[second_id]
        if not (
            self._has_vital_facts(first) and self._has_vital_facts(second)
        ):
            return []
        if self.parents_of(first_id) or self.parents_of(second_id):
            return []
        if self._shares_family_neighbor(first_id, second_id):
            return []
        if (
            self._has_family_structure(first_id)
            and self._has_family_structure(second_id)
        ):
            return []
        shared = 0
        one_sided: list[str] = []
        for field_name, label in _VITAL_FIELD_LABELS:
            left = getattr(first, field_name)
            right = getattr(second, field_name)
            if left and right:
                if not self._vital_values_agree(field_name, left, right):
                    return []
                shared += 1
            elif left or right:
                one_sided.append(label)
        if not shared or not one_sided:
            return []
        # A third data-bearing identity that is not a restatement of either
        # side is a second account: the pair is refused for THAT reason, so a
        # note blaming one-sided data would name the wrong cause.
        for person_id in group_ids:
            if person_id in (first_id, second_id):
                continue
            if not self._has_vital_facts(self._people[person_id]):
                continue
            if self._states_only_agreed_vital_facts(person_id, first_id):
                continue
            if self._states_only_agreed_vital_facts(person_id, second_id):
                continue
            return []
        return one_sided

    @staticmethod
    def _withheld_restatement_note(field_labels: list[str]) -> str:
        """The INV-03 note for a same-name pair the merge keeps split because
        one side states a vital datum the other lacks.

        Names the field labels and never a name, a place value or a document
        path: the note must be safe to paste into a bug report verbatim
        (INV-05), and the pair is same-named so a name would not disambiguate
        them anyway."""
        stated = ", ".join(field_labels)
        return (
            "Identity kept distinct from another same-named person: their "
            "stated vital facts agree on every field both state, but one "
            "side also states something the other does not "
            f"({stated}) -- new information about a person, not a "
            "restatement of one -- verify against the source documents."
        )

    def _note_withheld_duplicate_restatements(
        self, variant_table: VariantTable, logger: logging.Logger,
    ) -> None:
        """Record, on both nodes, why a near-miss same-name pair stays split.

        ``_merge_duplicate_identities`` refuses to collapse a duplicate that
        adds a vital datum the keeper lacks; without this pass that refusal
        is silent and a reviewer sees two same-named nodes with no reason.
        INV-03 shape: the people stay, the WITHHELD merge gets the note. The
        DEBUG ledger line carries ids, the action/reason and the stated years
        only (the ordinary ``[family-consistency]`` vocabulary), so the
        refusal is as observable as a merge. Only a newly appended note logs,
        so a second reconcile call on an unchanged graph is quiet.
        """
        for group_ids in self._identity_groups(variant_table):
            present = [pid for pid in group_ids if pid in self._people]
            for index, first_id in enumerate(present):
                for second_id in present[index + 1:]:
                    field_labels = self._restatement_blocked_by_new_data(
                        first_id, second_id, present,
                    )
                    if not field_labels:
                        continue
                    note = self._withheld_restatement_note(field_labels)
                    noted = False
                    for person_id in (first_id, second_id):
                        person = self._people[person_id]
                        if note in person.notes:
                            continue
                        person.notes.append(note)
                        noted = True
                    if not noted:
                        continue
                    logger.debug(
                        "[family-consistency] action=withhold-merge "
                        "reason=duplicate-vital-datum person=%s related=%s "
                        "birth=%s death=%s",
                        first_id,
                        second_id,
                        self._people[first_id].birth_year or "-",
                        self._people[first_id].death_year or "-",
                    )

    def _one_agreeing_vital_account(
        self, first_id: str, second_id: str, data_bearing: list[str],
    ) -> bool:
        """Are this group's data-bearing identities ONE account plus its
        agreeing restatements?

        The pair must itself stand in the restatement relation (one side
        states only vital data the other also states), and every OTHER
        data-bearing identity in the group must restate one of the pair.
        Then there is no choice between two accounts of different people --
        only one account exists -- which is the licence the bare-hollow
        refusal (INV-02) exists to withhold. A third identity stating a
        datum the pair does not (a different birth place, a foreign death)
        is a distinct account, so the pair stays refused."""
        if not (
            self._states_only_agreed_vital_facts(first_id, second_id)
            or self._states_only_agreed_vital_facts(second_id, first_id)
        ):
            return False
        for person_id in data_bearing:
            if person_id in (first_id, second_id):
                continue
            if self._states_only_agreed_vital_facts(person_id, first_id):
                continue
            if self._states_only_agreed_vital_facts(person_id, second_id):
                continue
            return False
        return True

    def _death_data_compatible(self, a_id: str, b_id: str) -> bool:
        """Two identities may be one person only when they do not state two
        different dated death events (the R099 split signal). A missing side
        is compatible.

        M091 adds the date-less 'died' vs dated-death shape: a family-sheet
        child who 'died' (no date) and a same-named adult with a dated death
        are two people, the same signal the routing split uses -- the
        duplicate merge must not re-fuse them."""
        a, b = self._people[a_id], self._people[b_id]
        if a.death_year and b.death_year and _distinct_dated_death_events(
            a.death_year, b.death_year
        ):
            return False
        if a.death_place and b.death_place:
            if normalize_place(a.death_place) != normalize_place(b.death_place):
                return False
        if _date_less_died_vs_dated_death(
            a.death_context, a.death_year, b.death_context, b.death_year,
        ):
            return False
        return True

    def _recorded_parent_statements_agree(self, a_id: str, b_id: str) -> bool:
        """Do two identities carry the SAME complete parent statement pair?

        The residual-merge evidence for M068/S03: the duplicate-merge
        predicate otherwise compares parent sets by resolved NODE ids, so two
        same-named children whose rows state exactly the same two parents but
        whose parent nodes duplicated are refused as "different parents" and
        stay split forever. This is the same persistence the mint guard reads
        (``_recorded_parent_statements``), never re-derived from the nodes.

        Both sides must be complete: a non-None statement set holding at
        least ``MAX_PARENTS_PER_CHILD`` statements. Incompleteness -- the
        person is not on the parent-child graph, or any recorded parent edge
        lost its statement -- reads None and returns False, so the caller
        keeps the pre-S03 node-id refusal exactly (MEM1172: absence of
        evidence must never become a merge). An empty statement set is "no
        parents recorded", likewise not evidence of sameness."""
        if a_id == b_id:
            return False
        left = self._recorded_parent_statements(a_id)
        right = self._recorded_parent_statements(b_id)
        if left is None or right is None:
            return False
        if len(left) < MAX_PARENTS_PER_CHILD or len(right) < MAX_PARENTS_PER_CHILD:
            return False
        return left == right

    def _holds_fused_spouse_evidence(self, first_id: str, second_id: str) -> bool:
        """Would merging these two identities put two different-generation
        unions back on one person?

        The structural inverse of ``split_fused_spouses``: the combined
        spouse set (both identities' spouses, deduped) contains a pair whose
        stated birth years conflict under ``_spouse_years_conflict`` (more
        than ``CONFLICTING_YEAR_GAP_THRESHOLD`` apart). That pair is the only
        signal left once two same-named people have been fused -- their own
        birth data is gone, their spouses' is not -- so the duplicate merge
        must never reunite the clusters the split pass just separated. A
        missing year conflicts with nothing (the ordinary remarriage case).
        Read-only; no counters are bumped."""
        spouse_ids: list[str] = []
        for person_id in (first_id, second_id):
            for spouse_id in self.spouses_of(person_id):
                if spouse_id not in spouse_ids:
                    spouse_ids.append(spouse_id)
        for index, spouse_a in enumerate(spouse_ids):
            for spouse_b in spouse_ids[index + 1:]:
                if _spouse_years_conflict(
                    self._people[spouse_a].birth_year,
                    self._people[spouse_b].birth_year,
                ):
                    return True
        return False

    def _cross_year_day_month_spouse_pair(
        self, first_id: str, second_id: str,
    ) -> bool:
        """Is this same-name pair one person recorded one year apart at the
        same day and month, with the same recorded spouse? (M075/S02, docs
        section 86 item 1.)

        The measured shape is a grandson recorded twice -- b. 18 Dec 1910 on
        his own sheet and b. 18 Dec 1911 on his father's children list -- with
        the same wife on both rows. Neither node is hollow: each names the
        same full day and month and the same partner, and only the year
        differs, so the ordinary duplicate-merge year refusal (M060/S05)
        leaves two nodes for one person. This predicate is the narrow licence
        to collapse them, and every clause is positive evidence:

        * both sides state a COMPLETE date (year, month and day); a bare year
          or a partial date is silence, never agreement;
        * the month and the day are EQUAL (a differing day/month is the
          section 81 shape and stays outside this rule);
        * the years differ by at least one and at most
          ``MAX_CROSS_YEAR_DAY_MONTH_DELTA`` (a single year boundary);
        * the pair shares at least one recorded spouse identity -- the
          partner the source names on both rows;
        * a place stated on both sides does not contradict
          (``normalize_place``).

        Read-only; no counters are bumped. The caller still runs every other
        duplicate-merge guard, so a concurrent-union or fused-spouse marker, a
        distinct dated death, a conflicting parent pair or a non-redundant
        duplicate still refuses the merge.
        """
        first = self._people[first_id]
        second = self._people[second_id]
        first_date = parse_date(first.birth_year) if first.birth_year else None
        second_date = parse_date(second.birth_year) if second.birth_year else None
        if first_date is None or second_date is None:
            return False
        if None in (first_date.year, first_date.month, first_date.day):
            return False
        if None in (second_date.year, second_date.month, second_date.day):
            return False
        if (first_date.month, first_date.day) != (second_date.month, second_date.day):
            return False
        year_gap = abs(first_date.year - second_date.year)
        if not 0 < year_gap <= MAX_CROSS_YEAR_DAY_MONTH_DELTA:
            return False
        if not (
            set(self._indexed_spouses_of(first_id))
            & set(self._indexed_spouses_of(second_id))
        ):
            return False
        if first.birth_place and second.birth_place:
            if normalize_place(first.birth_place) != normalize_place(second.birth_place):
                return False
        return True

    # ------------------------------------------------------------------
    # Same-content duplicate evidence (M077)
    # ------------------------------------------------------------------

    def _identity_name_key(
        self, person_id: str, variant_table: VariantTable,
    ) -> tuple[str, str] | None:
        """The canonical matchable ``(given, surname)`` key for one node.

        ``None`` for a missing person or a D-08 partial name -- the same
        never-match-on-one-name-part rule ``person_identity_key`` applies
        everywhere else."""
        person = self._people.get(person_id)
        if person is None:
            return None
        key = person_identity_key(
            normalize_display_casing(person.primary_given),
            normalize_display_casing(person.primary_surname),
            variant_table,
        )
        if not key.is_matchable:
            return None
        return key.given, key.surname

    def _parent_name_keys(
        self, person_id: str, variant_table: VariantTable,
    ) -> set[tuple[str, str]]:
        """The canonical name keys of one node's recorded parents.

        Read through the shared family index, so this is the same parent
        data every other per-person helper sees. A parent whose own name is
        not matchable (D-08) contributes nothing: a partial name cannot
        prove a parent shared with another node."""
        keys: set[tuple[str, str]] = set()
        for parent_id in self.parents_of(person_id):
            parent = self._people.get(parent_id)
            if parent is None:
                continue
            key = person_identity_key(
                normalize_display_casing(parent.primary_given),
                normalize_display_casing(parent.primary_surname),
                variant_table,
            )
            if key.is_matchable:
                keys.add((key.given, key.surname))
        return keys

    @staticmethod
    def _parent_name_sets_compatible(
        left: set[tuple[str, str]], right: set[tuple[str, str]],
    ) -> bool:
        """Is one recorded parent set missing data rather than a different
        statement?

        An empty side is silence; a nested side is a dropped cell (the
        parent the other node states is the same person, so the sets are
        one statement with a cell missing); an equal set is the same pair.
        Two non-empty sets that overlap only partly -- a stated different
        parent -- are the INV-02 different-parent bucket and are never
        treated as missing data here."""
        if not left or not right:
            return True
        return left <= right or right <= left

    @staticmethod
    def _full_date_equal(left: str | None, right: str | None) -> bool:
        """Do two stated dates agree on year, month AND day?

        Positive identity evidence only: a partial date (a bare year or
        year+month) is not a full match. Places are compared separately by
        ``_birth_data_compatible``."""
        if not left or not right:
            return False
        left_date, right_date = parse_date(left), parse_date(right)
        if left_date is None or right_date is None:
            return False
        return (
            left_date.year == right_date.year
            and left_date.month is not None
            and right_date.month is not None
            and left_date.day is not None
            and right_date.day is not None
            and left_date.month == right_date.month
            and left_date.day == right_date.day
        )

    def _union_halves(self, first_id: str, second_id: str) -> bool:
        """Are the two nodes' recorded families the two halves of ONE union?

        The measured shape: one duplicate holds the children (their co-parent
        recorded) and the other holds the spouse edge to that same co-parent.
        Four structural links, any one sufficient, all read from the
        source's own recorded edges:

        * a shared spouse or a shared child;
        * a spouse of one is a recorded parent of the other's child;
        * one node's child names the other node's spouse as its other
          parent (the split-spouse shape).

        No name comparison and no similarity measure participates."""
        first_spouses = set(self.spouses_of(first_id))
        second_spouses = set(self.spouses_of(second_id))
        first_children = set(self.children_of(first_id))
        second_children = set(self.children_of(second_id))
        if first_spouses & second_spouses or first_children & second_children:
            return True
        for spouse_id in first_spouses:
            if set(self.children_of(spouse_id)) & second_children:
                return True
        for spouse_id in second_spouses:
            if set(self.children_of(spouse_id)) & first_children:
                return True
        for child_id in first_children:
            if second_spouses & set(self.parents_of(child_id)):
                return True
        for child_id in second_children:
            if first_spouses & set(self.parents_of(child_id)):
                return True
        return False

    def _third_account_conflicts(
        self, fragment_id: str, account_id: str, group_ids: list[str],
    ) -> bool:
        """Would collapsing this fragment onto this account be a guess
        between two accounts?

        A third data-bearing identity in the same name group that is
        COMPATIBLE with the fragment's stated data and CONTRADICTS the
        account's is a second account the fragment could equally restate.
        Merging then would pick one of them -- the INV-02 guess the legacy
        predicate's ``_one_agreeing_vital_account`` guard already refuses.
        A third identity that agrees with the account (or lacks vital data)
        is not a competing reading and does not block the merge."""
        for other_id in group_ids:
            if other_id in (fragment_id, account_id):
                continue
            other = self._people.get(other_id)
            if other is None or not self._has_vital_facts(other):
                continue
            if not self._birth_data_compatible(
                fragment_id, other_id, day_level_birth_tolerance=True,
            ):
                continue
            if not self._birth_data_compatible(
                account_id, other_id, day_level_birth_tolerance=True,
            ):
                return True
        return False

    @staticmethod
    def _spouse_birth_gap_implausible(keeper: Person, spouse: Person) -> bool:
        """Could these two stated birth years not be one marriage?

        Used only when a duplicate merge would MOVE a spouse edge onto the
        survivor. A missing year on either side is silence and never
        withholds; a gap past ``MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS`` cannot be
        one marriage, so the edge is withheld rather than created (INV-03).
        An ordinary wide-age-gap marriage sits far below the bound."""
        keeper_year = _extract_year(keeper.birth_year)
        spouse_year = _extract_year(spouse.birth_year)
        if keeper_year is None or spouse_year is None:
            return False
        return abs(keeper_year - spouse_year) > MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS

    def _only_implausible_spouse_family(self, person_id: str) -> bool:
        """Is this node's only recorded family an impossible spouse edge?

        The measured shape: a same-named fragment minted by the grandparent
        derivation carries one spouse edge to a partner born more than a
        generation away, and no children of its own. That edge cannot be one
        marriage (the same bound the moved-edge withhold uses), so the node
        has no independent family to keep it apart from the account it
        duplicates. A node with children, no spouse, or a plausible spouse is
        not this shape."""
        person = self._people.get(person_id)
        if person is None or self.children_of(person_id):
            return False
        spouses = self.spouses_of(person_id)
        if len(spouses) != 1:
            return False
        spouse = self._people.get(spouses[0])
        return spouse is not None and self._spouse_birth_gap_implausible(
            person, spouse,
        )

    def _identity_evidence(
        self, keeper_id: str, duplicate_id: str, group_ids: list[str],
        variant_table: VariantTable, *,
        day_level_birth_tolerance: bool = True,
    ) -> str | None:
        """The positive link proving two same-name identities are one
        person's records, or ``None`` when they stay split.

        This is the single decision the same-content duplicate collapse is
        built on (M077). It never compares name spellings by similarity: the
        name keys must be canonically EQUAL (the curated variant table is the
        only spelling authority), and then exactly one of three positive
        evidence classes is required:

        ``IDENTITY_EVIDENCE_EXACT``
            identical complete birth date (year, month, day) and a
            compatible stated place;
        ``IDENTITY_EVIDENCE_FRAGMENT``
            one side has no recorded family of its own and its recorded
            parent name keys are a subset of the other's (a dropped cell,
            not a different statement), or both are family-less with a
            shared recorded parent name; and
        ``IDENTITY_EVIDENCE_UNION``
            two family-bearing identities whose recorded families are the
            two halves of one union (``_union_halves``).

        The machinery's existing statements of two people are checked first
        and always refuse: a direct relationship edge, a concurrent-union
        split, a family that postdates a stated death, two distinct dated
        death events, and two stated different sexes. Birth data and parent
        names must also be compatible (missing is silence, a stated
        difference is refusal), and a same-year-only pair never merges across
        differing years.

        A FRAGMENT pair is additionally refused when a third data-bearing
        identity could equally be the account the fragment restates
        (``_third_account_conflicts``): the merge must be the only reading,
        not a pick between two."""
        if keeper_id == duplicate_id:
            return None
        keeper = self._people.get(keeper_id)
        duplicate = self._people.get(duplicate_id)
        if keeper is None or duplicate is None:
            return None
        if self._same_named_parent_child_in_group(keeper_id, duplicate_id, group_ids):
            return None
        keeper_key = self._identity_name_key(keeper_id, variant_table)
        duplicate_key = self._identity_name_key(duplicate_id, variant_table)
        if keeper_key is None or duplicate_key is None or keeper_key != duplicate_key:
            return None
        if self.relation_types_between(keeper_id, duplicate_id):
            return None
        if self._holds_concurrent_union_evidence(keeper_id, duplicate_id):
            return None
        if self._family_postdates_stated_death(keeper_id, duplicate_id):
            return None
        if not self._death_data_compatible(keeper_id, duplicate_id):
            return None
        if keeper.sex and duplicate.sex and keeper.sex != duplicate.sex:
            return None
        # The child birth/death event-linking pass (M050) owns the shape where
        # one node states only a birth and the other only a death: it has the
        # death-after-birth window and the "exactly one death identity"
        # ambiguity rule. Do not pre-empt it with a generic duplicate merge;
        # if its guards decline, both records stay separate (INV-02).
        keeper_birth = bool(keeper.birth_year or keeper.birth_place)
        keeper_death = bool(
            keeper.death_year or keeper.death_place or keeper.death_context
        )
        duplicate_birth = bool(duplicate.birth_year or duplicate.birth_place)
        duplicate_death = bool(
            duplicate.death_year or duplicate.death_place or duplicate.death_context
        )
        if (
            (keeper_birth and not keeper_death
             and duplicate_death and not duplicate_birth)
            or (duplicate_birth and not duplicate_death
                and keeper_death and not keeper_birth)
        ):
            return None
        if not self._birth_data_compatible(
            keeper_id, duplicate_id,
            day_level_birth_tolerance=day_level_birth_tolerance,
        ):
            return None
        keeper_year = _extract_year(keeper.birth_year)
        duplicate_year = _extract_year(duplicate.birth_year)
        if (
            keeper_year is not None
            and duplicate_year is not None
            and keeper_year != duplicate_year
        ):
            return None
        keeper_parents = self._parent_name_keys(keeper_id, variant_table)
        duplicate_parents = self._parent_name_keys(duplicate_id, variant_table)
        if not self._parent_name_sets_compatible(keeper_parents, duplicate_parents):
            return None
        keeper_family = self._has_family_structure(keeper_id)
        duplicate_family = self._has_family_structure(duplicate_id)
        union = self._union_halves(keeper_id, duplicate_id)
        full_date_equal = self._full_date_equal(
            keeper.birth_year, duplicate.birth_year,
        )
        if keeper_family and duplicate_family and not union:
            # Two surviving accounts with their own disjoint families are two
            # people, exactly as the legacy redundancy gate decides -- UNLESS
            # one side's only family structure is a generation-impossible
            # spouse edge. That is not a second family; it is the measured
            # grandparent-derivation artifact, and the merge withholds it
            # rather than carrying it onto the survivor.
            if not (
                full_date_equal
                and (
                    self._only_implausible_spouse_family(keeper_id)
                    or self._only_implausible_spouse_family(duplicate_id)
                )
            ):
                return None
        shared_parent = bool(keeper_parents & duplicate_parents)
        if not (full_date_equal or shared_parent or union):
            return None
        if keeper_family and not duplicate_family:
            fragment_id, account_id = duplicate_id, keeper_id
        elif duplicate_family and not keeper_family:
            fragment_id, account_id = keeper_id, duplicate_id
        else:
            fragment_id, account_id = (
                (duplicate_id, keeper_id)
                if self._identity_fact_score(duplicate_id)
                <= self._identity_fact_score(keeper_id)
                else (keeper_id, duplicate_id)
            )
        if not union:
            fragment_parents = (
                keeper_parents if fragment_id == keeper_id else duplicate_parents
            )
            account_parents = (
                keeper_parents if account_id == keeper_id else duplicate_parents
            )
            # The fragment may be MISSING a parent cell, never CARRY an extra
            # one: a parent the account does not state is a different-parent
            # statement (or a structurally invalid third parent), not a
            # dropped edge. Only the subset direction is missing data.
            if (
                fragment_parents
                and account_parents
                and not fragment_parents <= account_parents
            ):
                return None
        if not union and self._third_account_conflicts(
            fragment_id, account_id, group_ids,
        ):
            return None
        if full_date_equal:
            return IDENTITY_EVIDENCE_EXACT
        if union:
            return IDENTITY_EVIDENCE_UNION
        return IDENTITY_EVIDENCE_FRAGMENT

    def _duplicate_merge_allowed(
        self, keeper_id: str, duplicate_id: str, group_ids: list[str],
        *, residual_same_statement_merge: bool = True,
        day_level_birth_tolerance: bool = True,
        variant_table: VariantTable | None = None,
        same_content_duplicate_merge: bool = True,
    ) -> bool:
        """Would merging these two same-named identities be a conservative
        duplicate collapse rather than a guess between two real people?

        Required: no direct relationship edge between them (a parent, spouse
        or sibling of the same name is a different person, not a
        duplicate), compatible birth/death data, identical parent sets, and
        at least one positive anchor (stated vital data, a non-empty parent
        pair, or a shared spouse/child). The duplicate must additionally be
        redundant: hollow (no vital facts), a restatement with no family
        structure while the keeper has one, or sharing a spouse/child with
        the keeper. With no parent pair and no shared relative, a hollow
        duplicate is only collapsed when the name has a single data-bearing
        identity -- otherwise the choice between real people would be a
        guess (INV-02) -- except for the one evidenced shape where the two
        data-bearing identities are one account and its agreeing
        restatement (``_states_only_agreed_vital_facts``: the duplicate
        states only vital data the keeper also states).

        M068/S03 relaxes only the parent-set requirement: two non-empty parent
        sets that differ by resolved NODE id are one person restated when both
        sides carry the same complete parent statement pair
        (``_recorded_parent_statements_agree``), so the refusal is skipped and
        the remaining checks still decide. ``residual_same_statement_merge``
        False restores the pre-S03 refusal exactly. The concurrent-union and
        fused-spouse marker guards are unconditional.

        M068/S03 also adds ``day_level_birth_tolerance``: when True the birth
        DATE component is compared on the YEAR only (see
        ``_birth_data_compatible``), so a same-year day/month discrepancy no
        longer refuses the pair. It relaxes nothing else -- the separate
        same-year refusal (M060/S05) and the redundancy/anchor checks below
        still decide, and the marker guards run first. False restores the
        pre-S03 year+month+day comparison exactly.

        M075/S02 adds one narrow licence to the M060/S05 same-year refusal:
        a pair that states the SAME day and month, whose years differ by at
        most ``MAX_CROSS_YEAR_DAY_MONTH_DELTA`` (one), and that shares a
        recorded spouse may collapse (``_cross_year_day_month_spouse_pair``).
        That relaxation skips only the birth-date comparison and the
        same-year refusal; the marker guards run first, and the death,
        parent-set, anchor and redundancy checks still decide. The losing
        year survives on the keeper as a non-winning statement and a review
        note records the collapse.

        M077 adds the evidence-based same-content route ahead of this legacy
        body: ``_identity_evidence`` names the positive link (exact content,
        a dropped-parent fragment, or the two halves of one union) and the
        hard guards are re-checked there, so an evidenced pair merges even
        when the legacy parent-set/redundancy clauses would refuse it.
        ``same_content_duplicate_merge=False`` (the field rollback) restores
        the legacy body exactly; the route is also skipped when
        ``residual_same_statement_merge`` is False, so that older rollback
        keeps restoring the pre-M068/S03 decision in full."""
        if keeper_id == duplicate_id:
            return False
        if self._same_named_parent_child_in_group(keeper_id, duplicate_id, group_ids):
            return False
        if same_content_duplicate_merge and residual_same_statement_merge:
            table = variant_table or _shipped_variant_table()
            if self._identity_evidence(
                keeper_id, duplicate_id, group_ids, table,
                day_level_birth_tolerance=day_level_birth_tolerance,
            ) is not None:
                return True
        if self.relation_types_between(keeper_id, duplicate_id):
            return False
        # M061/S02: two identities that each hold their own union, with the
        # two unions' dated childbearing windows interleaving (or sharing more
        # than one year), are the concurrent-union father shape the split pass
        # deliberately created. Collapsing them would put one man's two
        # simultaneous families back on one node -- and would silently undo
        # ``_split_concurrent_union_fathers``, whose duplicate merge runs
        # BEFORE it on the next reconcile call. The same conservative
        # predicate as the split decides, so the pair stays split for a human.
        if self._holds_concurrent_union_evidence(keeper_id, duplicate_id):
            return False
        # M068/S03: the same shape for the FUSED-SPOUSE split (M035/S01).
        # Two identities whose combined spouses state birth years more than
        # CONFLICTING_YEAR_GAP_THRESHOLD apart are two same-named people, each
        # married to a different generation; merging them would re-fuse the
        # clusters ``split_fused_spouses`` separated. Unconditional -- no
        # field rollback relaxes this marker.
        if self._holds_fused_spouse_evidence(keeper_id, duplicate_id):
            return False
        # M075/S02: the one year-differing pair that is still one person. The
        # predicate is deliberately narrow (same day, same month, a single
        # year of drift, one shared recorded spouse) and it relaxes ONLY the
        # birth-date comparison and the M060/S05 same-year refusal below.
        # Every other guard -- markers, death data, parent set, anchor,
        # redundancy -- still decides.
        cross_year_pair = self._cross_year_day_month_spouse_pair(
            keeper_id, duplicate_id,
        )
        if not cross_year_pair and not self._birth_data_compatible(
            keeper_id, duplicate_id,
            day_level_birth_tolerance=day_level_birth_tolerance,
        ):
            return False
        # M060/S05: two identities that each STATE a birth year are only a
        # duplicate when the years are the same. ``_birth_data_compatible``
        # deliberately tolerates a gap inside CONFLICTING_YEAR_GAP_THRESHOLD
        # (18) because a stated difference usually is calendar/typo drift --
        # but that tolerance decides whether a MERGE is allowed, and a merge
        # is irreversible for two real people. The measured shape is two
        # same-named sons of one couple (1882 and 1888, same parents): the
        # 1888 node is minted from its own register row, the family rows of
        # both resolve onto the 1882 default, the 1888 node is then childless
        # by construction and this pass collapsed it as a hollow duplicate.
        # A same-year pair (the intentional P27/P4873 collapse) is unaffected;
        # a data-less node is unaffected, because it states no year to
        # disagree with.
        keeper_year = _extract_year(self._people[keeper_id].birth_year)
        duplicate_year = _extract_year(self._people[duplicate_id].birth_year)
        if (
            not cross_year_pair
            and keeper_year is not None
            and duplicate_year is not None
            and keeper_year != duplicate_year
        ):
            return False
        if not self._death_data_compatible(keeper_id, duplicate_id):
            return False
        # M060/S06: a stated death that precedes the family a same-named
        # identity holds is the death-before-family shape, not a duplicate.
        # Collapsing the pair would put an impossible death back on a family
        # (and would silently undo ``_reattach_death_before_family_edges`` on
        # the next reconcile call), so the pair stays split for a human.
        if self._family_postdates_stated_death(keeper_id, duplicate_id):
            return False
        keeper_parents = set(self.parents_of(keeper_id))
        duplicate_parents = set(self.parents_of(duplicate_id))
        # An empty parent set is missing data, not a conflicting statement;
        # two non-empty sets must agree exactly, except that a hollow
        # restatement may carry only a subset of the survivor's parents
        # (e.g. the death row's child candidate saw only the father side).
        # M068/S03: a pure NODE-id difference is not a different parent
        # statement -- when both sides carry the same complete statement pair
        # the pair is one person restated, so the refusal is skipped and the
        # rest of the predicate (vital compatibility, anchor, redundancy,
        # markers) still decides. ``residual_same_statement_merge`` False
        # restores the pre-S03 refusal exactly; a subset difference stays
        # node-id based either way.
        if keeper_parents and duplicate_parents and keeper_parents != duplicate_parents:
            statements_agree = (
                residual_same_statement_merge
                and self._recorded_parent_statements_agree(keeper_id, duplicate_id)
            )
            if not statements_agree:
                if not (keeper_parents <= duplicate_parents or duplicate_parents <= keeper_parents):
                    return False
                if not (self._has_no_vital_facts(keeper_id) or self._has_no_vital_facts(duplicate_id)):
                    return False
        parents = keeper_parents | duplicate_parents
        shares_neighbor = self._shares_family_neighbor(keeper_id, duplicate_id)
        has_anchor = (
            self._has_vital_facts(self._people[keeper_id])
            or self._has_vital_facts(self._people[duplicate_id])
            or bool(parents)
            or shares_neighbor
        )
        if not has_anchor:
            return False
        if not parents and not shares_neighbor:
            data_bearing = [pid for pid in group_ids if self._has_vital_facts(self._people[pid])]
            if len(data_bearing) > 1 and not self._one_agreeing_vital_account(
                keeper_id, duplicate_id, data_bearing,
            ):
                # A bare same-name node beside two data-bearing people is not
                # enough evidence to pick which one it restates. M064/S02:
                # the refusal is lifted only when the group holds ONE account
                # plus agreeing restatements of it (a duplicate whose own
                # vital data is a subset of the other side's, on every field
                # it states) -- a restatement adds no account of a second
                # person, while a twin that ADDS a datum the other side lacks
                # (a borrowed death, a foreign place) is refused by the subset
                # helper itself.
                return False
        redundant = (
            self._has_no_vital_facts(keeper_id)
            or self._has_no_vital_facts(duplicate_id)
            or (not self._has_family_structure(duplicate_id) and self._has_family_structure(keeper_id))
            or (not self._has_family_structure(keeper_id) and self._has_family_structure(duplicate_id))
            or shares_neighbor
        )
        return redundant

    def _merge_duplicate_identities(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
        *, residual_same_statement_merge: bool = True,
        day_level_birth_tolerance: bool = True,
        same_content_duplicate_merge: bool = True,
        only_person_ids: frozenset[str] | None = None,
    ) -> None:
        """Collapse the duplicate same-named nodes the family rules prove are
        one person (see ``_duplicate_merge_allowed``), preserving the keeper
        with the most independent facts.

        ``residual_same_statement_merge`` threads the S03 parent-statement
        relaxation into the predicate; False restores the pre-S03 node-id
        parent-set refusal exactly. ``day_level_birth_tolerance`` threads the
        S03 same-year date relaxation; False restores the pre-S03
        year+month+day comparison exactly. ``same_content_duplicate_merge``
        (M077) threads the evidence-based same-content route and its field
        rollback; False restores the legacy predicate exactly.

        ``only_person_ids`` restricts the walk to the name groups those
        identities belong to (M094/S02 T03): the post-crawl register
        parent-pair completion makes a pair evidence-equal only AFTER the
        consistency pass has returned, so the caller re-asks this same
        predicate over exactly the children it just completed instead of
        re-running the whole pass. None walks every group (the reconcile
        contract)."""
        for group_ids in self._identity_groups(variant_table):
            if only_person_ids is not None and not only_person_ids.intersection(
                group_ids
            ):
                continue
            while True:
                present = [pid for pid in group_ids if pid in self._people]
                if len(present) < 2:
                    break
                best: tuple[tuple[int, int, int], str, str] | None = None
                for index, first_id in enumerate(present):
                    for second_id in present[index + 1:]:
                        if not self._duplicate_merge_allowed(
                            first_id, second_id, present,
                            residual_same_statement_merge=residual_same_statement_merge,
                            day_level_birth_tolerance=day_level_birth_tolerance,
                            variant_table=variant_table,
                            same_content_duplicate_merge=same_content_duplicate_merge,
                        ):
                            continue
                        keeper_id = max(
                            (first_id, second_id),
                            key=lambda pid: (
                                self._identity_fact_score(pid),
                                self._edge_count(pid),
                                -int(pid[1:]),
                            ),
                        )
                        duplicate_id = (
                            second_id if keeper_id == first_id else first_id
                        )
                        score = (
                            self._identity_fact_score(keeper_id),
                            self._edge_count(keeper_id),
                            -int(duplicate_id[1:]),
                        )
                        if best is None or score > best[0]:
                            best = (score, keeper_id, duplicate_id)
                if best is None:
                    break
                _, keeper_id, duplicate_id = best
                if self._cross_year_day_month_spouse_pair(keeper_id, duplicate_id):
                    # Keep the losing year reviewable on the survivor: the
                    # statement store carries it as a non-winning claim (the
                    # merge moves it across), and this note says why the pair
                    # was collapsed. No stated value is named (INV-05).
                    keeper = self._people[keeper_id]
                    if _CROSS_YEAR_MERGE_NOTE not in keeper.notes:
                        keeper.notes.append(_CROSS_YEAR_MERGE_NOTE)
                self._merge_identity(
                    keeper_id, duplicate_id, "duplicate-identity", changes, logger,
                )

    def merge_duplicate_identities_for(
        self,
        variant_table: VariantTable,
        person_ids: Iterable[str],
        logger: logging.Logger | None = None,
        *,
        residual_same_statement_merge: bool = True,
        day_level_birth_tolerance: bool = True,
        same_content_duplicate_merge: bool = True,
    ) -> list[FamilyConsistencyChange]:
        """Re-ask the duplicate predicate over the name groups of
        ``person_ids`` (M094/S02 T03).

        The post-crawl register parent-pair completion runs AFTER
        ``reconcile_family_consistency`` (adding an edge during the walk would
        change lineage, see
        ``crawl_register_rows._complete_register_parent_pairs``), so a
        death-register identity that stated the father cell alone is only
        evidence-equal to its birth identity once the completion has recorded
        the family's own mother. This entry point collapses exactly those
        pairs: the same conservative predicate and the same field rollbacks
        the consistency pass uses, restricted to the completed children's
        groups, never a new similarity measure (INV-02). Returns the changes
        so the caller can report them on the shared name-free ledger."""
        ids = frozenset(person_ids)
        changes: list[FamilyConsistencyChange] = []
        if not ids:
            return changes
        self._merge_duplicate_identities(
            variant_table, changes, logger or _graph_logger,
            residual_same_statement_merge=residual_same_statement_merge,
            day_level_birth_tolerance=day_level_birth_tolerance,
            same_content_duplicate_merge=same_content_duplicate_merge,
            only_person_ids=ids,
        )
        return changes

    @staticmethod
    def _move_identity_statements(
        keeper: "Person", duplicate: "Person",
    ) -> tuple[int, int]:
        """Move every statement the duplicate holds onto the keeper and
        adopt the duplicate's winner for a field the keeper does not state
        (M065/S01, D195).

        Returns ``(appended, deduped)`` counts -- the name-free quantity the
        identity merge's DEBUG line reports.  A claim the keeper already
        holds (same ``(field, value, document)`` key) is deduped there, with
        the duplicate's matched evidence rows unioned into it; a claim only
        the duplicate held is appended with its document and evidence.  The
        keeper's incumbent pointer always wins: a field is re-pointed only
        when the keeper has no winner, and then at the keeper's own statement
        for the duplicate's winning claim (ids are per-person, so the
        duplicate's id is never transplanted).
        """
        appended = 0
        deduped = 0
        for statement in list(duplicate.statements.values()):
            key = (statement.field, statement.value, statement.document_url)
            existed = key in keeper.statements
            keeper._append_statement(
                statement.field,
                statement.value,
                document_url=statement.document_url,
                evidence=statement.evidence,
            )
            if existed:
                deduped += 1
            else:
                appended += 1
        for field_name in STATEMENT_FIELDS:
            if keeper.winner.get(field_name) is not None:
                continue
            duplicate_winner = duplicate.winner_statement(field_name)
            if duplicate_winner is None:
                continue
            adopted = keeper.statements.get(
                (
                    duplicate_winner.field,
                    duplicate_winner.value,
                    duplicate_winner.document_url,
                )
            )
            if adopted is not None:
                keeper._set_winner(field_name, adopted.statement_id)
        return appended, deduped

    def _merge_identity(
        self, keeper_id: str, duplicate_id: str, reason: str,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Merge ``duplicate_id`` into ``keeper_id``: move its spouse,
        sibling and parent-child edges (dropping exact duplicates and any
        edge that would become a self-loop), move its recorded marriages and
        provenance, fill the keeper's missing facts, re-point its identity-
        index keys and remove the duplicate node.

        D085: this is the one post-construction _identity_index writer. It
        re-points (never silently drops) every key that named the duplicate,
        so a later mention still resolves to the surviving identity, and it
        bumps both identity_version and topology_version. Bumps the topology
        counter once for the edge set and the identity counter once for the
        index re-point; add_relationship's own per-edge bump is harmless."""
        keeper = self._people[keeper_id]
        duplicate = self._people[duplicate_id]

        moved_edges: list[Relationship] = []
        withheld_spouse_ids: set[str] = set()
        for rel in list(self.relationships()):
            if rel.type == "parent-child":
                if rel.person_b == duplicate_id:
                    new_a, new_b = rel.person_a, keeper_id
                elif rel.person_a == duplicate_id:
                    new_a, new_b = keeper_id, rel.person_b
                else:
                    continue
            else:
                if rel.person_a == duplicate_id:
                    new_a, new_b = keeper_id, rel.person_b
                elif rel.person_b == duplicate_id:
                    new_a, new_b = rel.person_a, keeper_id
                else:
                    continue
                if rel.type == "spouse":
                    # M077: a merge must never CREATE an impossible marriage.
                    # The duplicate may hold a wrong-generation spouse edge
                    # (the measured grandparent-derivation artifact); moving
                    # it onto the survivor would put a partner more than a
                    # generation away on the merged record. Withhold the edge
                    # and keep the person, exactly the INV-03 shape.
                    other_id = (
                        rel.person_b if rel.person_a == duplicate_id
                        else rel.person_a
                    )
                    spouse = self._people.get(other_id)
                    if (
                        other_id != keeper_id
                        and spouse is not None
                        and self._spouse_birth_gap_implausible(keeper, spouse)
                    ):
                        withheld_spouse_ids.add(other_id)
                        continue
            if new_a == new_b:
                continue
            if rel.type in ("spouse", "sibling"):
                new_a, new_b = _symmetric_endpoint_order(new_a, new_b)
            evidence = rel.evidence
            if evidence.candidate_person_id == duplicate_id:
                # The merged identity IS the endpoint the spouse candidate
                # resolved onto, so its row's stated reading now belongs to
                # the keeper (M060/S03). Without this re-point the post-crawl
                # spouse repair would skip the moved edge as unattributable.
                evidence = replace(evidence, candidate_person_id=keeper_id)
            moved_edges.append(Relationship(
                type=rel.type, person_a=new_a, person_b=new_b,
                confidence=rel.confidence, evidence=evidence,
                parent_statement=rel.parent_statement,
            ))

        # Move recorded marriages and their provenance onto the keeper.
        moved_marriages = False
        for key in list(self._marriages):
            if duplicate_id not in key:
                continue
            other = next(pid for pid in key if pid != duplicate_id)
            year, place = self._marriages.pop(key)
            new_key = frozenset({keeper_id, other})
            if new_key in self._marriages:
                existing_year, existing_place = self._marriages[new_key]
                self._marriages[new_key] = (existing_year or year, existing_place or place)
            else:
                self._marriages[new_key] = (year, place)
            moved_marriages = True
            if key in self._marriage_provenance:
                provenance = self._marriage_provenance.pop(key)
                target = self._marriage_provenance.setdefault(new_key, {})
                for field_name, source in provenance.items():
                    target.setdefault(field_name, source)
        if moved_marriages:
            # M073/S02: the unions now name the keeper, so the marriage-year
            # projection keyed on the old endpoint is stale.
            self._marriage_version += 1

        # M081/S03: a deferred parent-child claim holds the same endpoint ids
        # the moved edges use, so it follows the merge the same way -- a
        # claim naming the survivor would otherwise be dropped with the
        # duplicate node.
        if self._deferred_parent_child_claims:
            self._deferred_parent_child_claims = [
                replace(
                    claim,
                    relationship=replace(
                        claim.relationship,
                        person_a=(
                            keeper_id
                            if claim.relationship.person_a == duplicate_id
                            else claim.relationship.person_a
                        ),
                        person_b=(
                            keeper_id
                            if claim.relationship.person_b == duplicate_id
                            else claim.relationship.person_b
                        ),
                    ),
                )
                if duplicate_id in (
                    claim.relationship.person_a, claim.relationship.person_b,
                )
                else claim
                for claim in self._deferred_parent_child_claims
            ]

        # M097/S05/T03: a withheld parent-child pair names the same endpoint
        # ids, so a merge must remap it too or the survivor loses the record
        # that its family evidence is incomplete.
        if self._withheld_parent_child_pairs:
            remapped_pairs: set[tuple[str, str]] = set()
            for parent_id, child_id in self._withheld_parent_child_pairs:
                new_parent = (
                    keeper_id if parent_id == duplicate_id else parent_id
                )
                new_child = (
                    keeper_id if child_id == duplicate_id else child_id
                )
                if new_parent != new_child:
                    remapped_pairs.add((new_parent, new_child))
            self._withheld_parent_child_pairs = remapped_pairs

        # Remove the duplicate's edges and node before re-adding moved edges,
        # so a new edge cannot be confused with one of its own old copies.
        self.g.remove_node(duplicate_id)
        if self._parent_child_graph.has_node(duplicate_id):
            self._parent_child_graph.remove_node(duplicate_id)

        # Move the duplicate's statements onto the keeper (M065/S01, D195):
        # every (field, value, document) claim the duplicate held is now a
        # claim the surviving identity holds, deduped on the same key with
        # the evidence tuple unioned, and each field the keeper did not
        # already supply adopts the duplicate's winner.  The keeper's
        # incumbent is decided first, so a value the keeper already states
        # is never displaced -- exactly the old first-set fill's value
        # semantics, but a value that LOST on the duplicate (a coarse date,
        # a conflicting place) moves across as a recorded claim instead of
        # vanishing with the node.
        appended, deduped = self._move_identity_statements(keeper, duplicate)
        if keeper.death_kind is None and duplicate.death_kind is not None:
            # death_kind is a plain field beside the derived death_context;
            # it copies first-set like before.
            keeper.death_kind = duplicate.death_kind
        if (
            keeper.death_origin_place is None
            and duplicate.death_origin_place is not None
        ):
            # M094/S01 T03: the death's stated origin is corroboration
            # provenance for the death facts that just moved, so it
            # follows them across the merge.
            keeper.death_origin_place = duplicate.death_origin_place
        logger.debug(
            "[statements] action=merge-identity person=%s appended=%d "
            "deduped=%d",
            keeper_id,
            appended,
            deduped,
        )
        for field in (
            "birth_year", "birth_place", "death_year", "death_place",
            "death_context", "sex",
        ):
            if field not in keeper.fact_provenance and field in duplicate.fact_provenance:
                keeper.fact_provenance[field] = duplicate.fact_provenance[field]
        for note in duplicate.notes:
            if note not in keeper.notes:
                keeper.notes.append(note)
        for source in duplicate.sources:
            if source not in keeper.sources:
                keeper.sources.append(source)
        keeper.given_names |= duplicate.given_names
        keeper.surnames |= duplicate.surnames
        keeper.depth_discovered = min(keeper.depth_discovered, duplicate.depth_discovered)

        duplicate_tallies = self._date_tallies.pop(duplicate_id, None)
        if duplicate_tallies:
            keeper_tallies = self._date_tallies.setdefault(keeper_id, {})
            for field_name, values in duplicate_tallies.items():
                field_tallies = keeper_tallies.setdefault(field_name, {})
                for value, urls in values.items():
                    field_tallies.setdefault(value, set()).update(urls)

        if keeper_id not in self._generation and duplicate_id in self._generation:
            self._generation[keeper_id] = self._generation[duplicate_id]
        self._generation.pop(duplicate_id, None)
        if duplicate_id in self._phase2_descendants:
            self._phase2_descendants.discard(duplicate_id)
            self._phase2_descendants.add(keeper_id)
        if duplicate_id in self.direct_ancestors:
            self.direct_ancestors.discard(duplicate_id)
            self.direct_ancestors.add(keeper_id)

        del self._people[duplicate_id]
        # Anchor-index entries the merged duplicate owned now point at the
        # surviving identity (the same consolidation the name index gets
        # below). Partial identities are not part of the same-name merge
        # groups in practice, but a dangling anchor must never outlive the
        # node it names.
        for anchor, person_id in list(self._identity_anchor_index.items()):
            if person_id == duplicate_id:
                self._identity_anchor_index[anchor] = keeper_id
        # Consolidate the identity index: the duplicate's keys are removed and
        # the survivor keeps exactly ONE key, preferring the canonical default
        # (unsuffixed) key when either side had one. One canonical index entry
        # per Person is the invariant a name-scoped census (and a later
        # ``existing_identities`` read) relies on; the pass runs after the last
        # document, so no in-run resolution needs the removed spellings.
        duplicate_keys = [
            key for key, person_id in self._identity_index.items()
            if person_id == duplicate_id
        ]
        keeper_keys = [
            key for key, person_id in self._identity_index.items()
            if person_id == keeper_id
        ]
        for key in duplicate_keys:
            self._identity_index.pop(key, None)
        candidate_keys = keeper_keys + duplicate_keys
        chosen_key = next(
            (key for key in candidate_keys if key[2] is None),
            candidate_keys[0] if candidate_keys else None,
        )
        for key in keeper_keys:
            if key != chosen_key:
                self._identity_index.pop(key, None)
        if chosen_key is not None:
            self._identity_index[chosen_key] = keeper_id
        # The composite-sibling index mirrors the name index; the merge above
        # can drop a composite key entirely (a survivor keeps one canonical
        # entry), so rebuild it from the consolidated index (M080/S01 T02).
        self._rebuild_composite_suffix_index()
        self._identity_version += 1
        self._topology_version += 1

        for rel in moved_edges:
            if rel.type == "parent-child":
                if self.would_create_cycle(rel.person_a, rel.person_b):
                    continue
                if self.would_exceed_max_parents(rel.person_b, rel.person_a):
                    continue
            else:
                if self.relation_types_between(rel.person_a, rel.person_b) - {rel.type}:
                    continue
            self.add_relationship(rel)

        # M077: record the spouse edges the merge refused to move. INV-03: the
        # edge is withheld, both people stay, and both carry the reason.
        for other_id in sorted(withheld_spouse_ids, key=lambda pid: int(pid[1:])):
            other = self._people.get(other_id)
            if other is None:
                continue
            note = (
                "Spouse edge withheld when this identity absorbed a duplicate "
                "record: the recorded partner's stated birth year is more "
                "than a plausible generation away from this person's, so the "
                "pair cannot be one marriage -- verify against the source "
                "documents."
            )
            for recipient in (keeper, other):
                if note not in recipient.notes:
                    recipient.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-spouse",
                reason="moved-generation-gap",
                person_id=keeper_id,
                related_ids=(other_id,),
                birth_year=keeper.birth_year,
                death_year=keeper.death_year,
            )

        self._record_consistency_change(
            changes, logger,
            action="merge-identity",
            reason=reason,
            person_id=keeper_id,
            related_ids=(duplicate_id,),
            birth_year=keeper.birth_year,
            death_year=keeper.death_year,
        )

    def _parent_child_document_urls(
        self, parent_id: str, child_id: str,
    ) -> set[str]:
        """The raw ``evidence.document_url`` values of every parent-child
        edge ``parent_id -> child_id``.

        Blank/missing URLs are normalized to ``""`` so the twin guard can
        treat one as a match (a document we cannot name is not a document we
        can prove different). Read-only: no version bump."""
        urls: set[str] = set()
        for _, data in self.g.get_edge_data(parent_id, child_id, default={}).items():
            rel: Relationship = data["rel"]
            if rel.type != "parent-child":
                continue
            urls.add(rel.evidence.document_url or "")
        return urls

    def _cross_document_same_row_allowed(
        self, a_id: str, b_id: str, variant_table: VariantTable,
    ) -> bool:
        """Are these two identities two transcriptions of ONE family-sheet
        row? The full predicate of sub-pass 7; every clause must hold.

        No similarity measure participates (INV-02): the given names must
        DIFFER under ``person_identity_key`` (so the name machinery could
        never fold the pair and is not asked to), while everything else is
        an exact structural statement -- the same fully-dated birth, the same
        recorded parent set, shared children, no direct edge. The twin guard
        is the last clause: for every shared parent the parent-child edges to
        the two identities must name DISJOINT documents, because a single
        document listing both is the positive statement of two people (twins
        or merely two same-dated siblings), and an unnamed document cannot be
        shown to be a different one."""
        if a_id == b_id:
            return False
        a, b = self._people.get(a_id), self._people.get(b_id)
        if a is None or b is None:
            return False
        key_a = person_identity_key(
            normalize_display_casing(a.primary_given),
            normalize_display_casing(a.primary_surname),
            variant_table,
        )
        key_b = person_identity_key(
            normalize_display_casing(b.primary_given),
            normalize_display_casing(b.primary_surname),
            variant_table,
        )
        if not (key_a.is_matchable and key_b.is_matchable):
            return False
        if key_a.surname != key_b.surname:
            return False
        if key_a.given == key_b.given:
            # Same identity key is sub-pass 4's job, never this one.
            return False

        # A full date is required on BOTH sides. A year-only (or month-only)
        # date is the twin-ambiguous shape: same-named children born the same
        # year are an ordinary family, not two transcriptions of one row.
        date_a = parse_date(a.birth_year) if a.birth_year else None
        date_b = parse_date(b.birth_year) if b.birth_year else None
        if date_a is None or date_b is None:
            return False
        for component in ("year", "month", "day"):
            left = getattr(date_a, component)
            right = getattr(date_b, component)
            if left is None or right is None or left != right:
                return False

        if a.birth_place and b.birth_place:
            if normalize_place(a.birth_place) != normalize_place(b.birth_place):
                return False
        if not self._death_data_compatible(a_id, b_id):
            return False
        if a.sex and b.sex and a.sex != b.sex:
            return False

        # A direct edge is positive evidence of two people.
        if self.relation_types_between(a_id, b_id):
            return False

        parents_a = self._recorded_parents(a_id)
        parents_b = self._recorded_parents(b_id)
        if not parents_a or parents_a != parents_b:
            return False

        # The parent-child view, never sibling edges (a sibling edge is
        # optional and a missing one proves nothing): at least two OTHER
        # children of the shared parents. Two co-children make the shared
        # row a family rather than an incidental pair of names.
        co_children: set[str] = set()
        for parent_id in parents_a:
            co_children.update(self.children_of(parent_id))
        co_children -= {a_id, b_id}
        if len(co_children) < 2:
            return False

        # Twin guard: one document asserting both is two people.
        for parent_id in parents_a:
            urls_a = self._parent_child_document_urls(parent_id, a_id)
            urls_b = self._parent_child_document_urls(parent_id, b_id)
            if not urls_a or not urls_b:
                return False
            if "" in urls_a or "" in urls_b:
                return False
            if urls_a & urls_b:
                return False
        return True

    def _merge_cross_document_same_rows(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Merge two differently-named identities that are two transcriptions
        of the same family-sheet row (M057/S02, sub-pass 7).

        The measured shape: two source families transcribe one row and
        disagree on a middle name (same parents, same full birth date, same
        siblings). The name key can never fold them and INV-02 forbids any
        string-similarity guess, so the only honest evidence is structural --
        one family row, two documents, no document asserting both.

        Candidates are persons with a FULLY dated birth (year, month AND day)
        and a non-empty recorded parent set, grouped by (canonical surname,
        recorded parent set, parsed birth date). A pair inside a group is
        considered only when every clause of
        :meth:`_cross_document_same_row_allowed` holds -- differing given
        keys, equal full dates, compatible place/death/sex data, identical
        parent set, at least two other shared children, no direct edge, and
        the twin guard (the two identities' parent-child edge documents are
        disjoint for every shared parent; a blank URL counts as a match).

        The survivor is chosen by the same keeper scoring the duplicate merge
        uses (fact count, then edge count, then the lower id) and merged via
        :meth:`_merge_identity`, which moves the edges/provenance, keeps
        exactly one identity-index key and bumps both version counters. A
        reviewer note naming the two spellings is appended to the keeper
        BEFORE the merge so it survives on the survivor. Idempotent: after the
        merge only one such node remains, so a second call finds nothing.

        Cost: bucketing is one O(people) walk; each merge then costs what
        :meth:`_merge_identity` costs -- one relationship scan plus one
        identity-index scan -- so M merges are O(M * (edges + index keys)).
        That is quadratic only in a degenerate corpus where hundreds of rows
        each carry a second transcription (measured: 5,000 people / 1,000
        merges ~17s); the measured 4,691-row export fires 3 merges, and the
        S01 census reports the candidate and refusal counts before that cost
        can go unnoticed."""
        groups: dict[tuple[str, tuple[str, ...], tuple[int, int, int]], list[str]] = {}
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            person = self._people[person_id]
            birth = parse_date(person.birth_year) if person.birth_year else None
            if (
                birth is None
                or birth.year is None
                or birth.month is None
                or birth.day is None
            ):
                continue
            parents = self._recorded_parents(person_id)
            if not parents:
                continue
            key = person_identity_key(
                normalize_display_casing(person.primary_given),
                normalize_display_casing(person.primary_surname),
                variant_table,
            )
            if not key.is_matchable:
                continue
            group_key = (
                key.surname,
                tuple(sorted(parents, key=lambda pid: int(pid[1:]))),
                (birth.year, birth.month, birth.day),
            )
            groups.setdefault(group_key, []).append(person_id)

        for group_key in sorted(groups):
            while True:
                present = [pid for pid in groups[group_key] if pid in self._people]
                if len(present) < 2:
                    break
                best: tuple[tuple[int, int, int], str, str] | None = None
                for index, first_id in enumerate(present):
                    for second_id in present[index + 1:]:
                        if not self._cross_document_same_row_allowed(
                            first_id, second_id, variant_table,
                        ):
                            continue
                        keeper_id = max(
                            (first_id, second_id),
                            key=lambda pid: (
                                self._identity_fact_score(pid),
                                self._edge_count(pid),
                                -int(pid[1:]),
                            ),
                        )
                        duplicate_id = (
                            second_id if keeper_id == first_id else first_id
                        )
                        score = (
                            self._identity_fact_score(keeper_id),
                            self._edge_count(keeper_id),
                            -int(duplicate_id[1:]),
                        )
                        if best is None or score > best[0]:
                            best = (score, keeper_id, duplicate_id)
                if best is None:
                    break
                _, keeper_id, duplicate_id = best
                keeper = self._people[keeper_id]
                duplicate = self._people[duplicate_id]
                note = (
                    "Identity merged with another transcription of the same "
                    "family row whose given name differs "
                    f"('{keeper.primary_given}' vs '{duplicate.primary_given}')"
                    " -- verify this merge is correct."
                )
                if note not in keeper.notes:
                    keeper.notes.append(note)
                self._merge_identity(
                    keeper_id, duplicate_id, "cross-document-row",
                    changes, logger,
                )
