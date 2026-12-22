"""Chronology repairs: retracting facts that contradict the family's dates and relocating death-before-family edges."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .graph_records import FamilyConsistencyChange
from .graph_vital_agreement import _contested_death_could_spare_child, _extract_year
from .models import Person
from .normalization import VariantTable
from .sanity import (
    MAX_FATHER_CHILD_GAP_YEARS,
    MAX_MOTHER_CHILD_GAP_YEARS,
    MAX_POSTHUMOUS_BIRTH_YEARS,
    MIN_MARRIAGE_AGE_YEARS,
    MIN_PARENT_CHILD_GAP_YEARS,
    check_birth_after_children,
    check_parent_child,
    parse_date,
)

if TYPE_CHECKING:
    import networkx as nx

    from .graph_records import DeferredParentChildClaim
    from .models import FactSource


class ChronologyMixin:
    # Annotation-only declarations of the state ``PersonGraph.__init__``
    # creates: this mixin reads them off ``self``, and nothing here binds a
    # value (no runtime effect). Keep the types in step with ``graph.py``.
    _deferred_parent_child_claims: list[DeferredParentChildClaim]
    _generation: dict[str, int]
    _identity_version: int
    _marriage_provenance: dict[frozenset[str], dict[str, FactSource]]
    _marriage_version: int
    _marriages: dict[frozenset[str], tuple[str | None, str | None]]
    _people: dict[str, Person]
    _topology_version: int
    g: nx.MultiDiGraph
    impossible_fact_withholding: bool

    def _move_stranded_marriage(
        self, old_id: str, partner_id: str, new_id: str,
    ) -> None:
        """Move the recorded marriage of ``old_id``/``partner_id`` onto
        ``new_id``/``partner_id`` when the just-removed spouse edge was the
        old pair's last one.

        The marriage record is provenance of the union, not of the edge, so a
        moved endpoint must not leave it keyed to a pair that no longer has a
        spouse edge. When the old pair still carries another spouse edge the
        record stays with it; when the new pair already records a marriage the
        two are merged first-set, exactly like ``_merge_identity``."""
        old_key = frozenset({old_id, partner_id})
        if old_key not in self._marriages:
            return
        still_linked = any(
            data["rel"].type == "spouse"
            for data in self.g.get_edge_data(old_id, partner_id, default={}).values()
        )
        if still_linked:
            return
        new_key = frozenset({new_id, partner_id})
        year, place = self._marriages.pop(old_key)
        existing_year, existing_place = self._marriages.get(new_key, (None, None))
        self._marriages[new_key] = (existing_year or year, existing_place or place)
        # M073/S02: the union's person key set moved; the year projection
        # must not keep naming the old endpoint.
        self._marriage_version += 1
        provenance = self._marriage_provenance.pop(old_key, {})
        if provenance:
            target = self._marriage_provenance.setdefault(new_key, {})
            for field_name, source in provenance.items():
                target.setdefault(field_name, source)

    def _reattach_death_before_family_edges(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move a family off a death-correct identity onto the adult the
        source records it belongs to (M060/S06).

        The measured shape: an infant's birth-and-death row and an adult's
        marriage/child rows resolve onto ONE identity because the name is the
        same, so the infant holds a marriage recorded 27 years after it died
        while a same-named adult fragment holds the rest of the children.
        ``_withhold_impossible_parent_child_edges`` rejects each impossible
        child edge but leaves the person holding them, and the withheld
        children are never attached to the adult -- the family is destroyed
        rather than moved.

        A person is a candidate when they state a birth and a death that put
        them UNDER the minimum marriage age at death (``sanity``'s 12-year
        floor) and EVERY dated family event that can plausibly be theirs (each
        spouse's recorded marriage year, each child's stated birth year, minus
        the events their own birth makes impossible -- see
        ``_plausible_family_event_years``) falls more than one year after the
        death -- the same one-year posthumous allowance ``sanity`` applies.
        All three halves are load-bearing. The age half is what separates this
        shape from an adult with a stale or borrowed death and one late child:
        that person was old enough to have some of the family, so their late
        edge belongs to the chronological withhold pass. A person who died as a
        child can have had no family at all, so the whole recorded family is
        someone else's. The "all" half keeps the pass off a family with any
        plausible pre-death event, where moving it would corrupt a real
        parent's family; the plausibility filter is what keeps one impossible
        edge (the measured b.1799 child of an 1848 infant) from masking the
        family the death does contradict. Missing dates are silence: no birth
        year or no dated family event is never evidence of this shape.

        The adult is then identified from the machinery's own vocabulary, in
        this order, and only when exactly one identity matches that tier:

        1. the source's own family rows -- the identity is the recorded spouse
           of the same marriage partner, or a recorded parent of one of the
           children;
        2. identical stated birth data (``_birth_data_positively_agrees``);
        3. the same family unit, stated by the source -- the identity's own
           recorded family overlaps this one (a shared child, a shared partner
           or a child stated as a sibling of one of these children), so the two
           fragments are one person's family;
        4. a placeholder: the identity states no vital facts at all and holds
           no family of its own, so nothing about it can conflict and moving
           the family onto it invents no fact. Preferred over minting yet
           another identity; two or more such placeholders are a guess and
           are refused.

        Two or more identities matching a tier is an ambiguity: every edge of
        the family is withheld with an INV-03 note on both sides (the family
        is rejected as evidence, no person is dropped). With no candidate at
        all, a distinct same-name identity is minted with no death and the
        family moves onto it -- the plan's conservative fallback, and the same
        choice INV-02 makes everywhere else: a duplicate a human can merge
        beats a wrong merge. The death-correct person keeps birth, death,
        parents and siblings only.

        Only the edges and the recorded marriage move; the Person's facts,
        provenance and notes stay where the source put them. Idempotent: the
        moved person has no family left (so it is no longer a candidate), the
        receiving adult can never itself be a candidate (it states no death,
        or a death that follows the family it now holds), and the
        duplicate-merge guard refuses to re-fuse the pair."""
        group_of: dict[str, tuple[str, str]] = {}
        groups = self._identity_key_groups(variant_table)
        for key, ids in groups.items():
            for pid in ids:
                group_of[pid] = key
        # The family index is built once and shared by every per-person check
        # in this pass (see _family_index): the scan is O(edges) once instead
        # of O(edges) per person. A move only ever ADDS family to a receiving
        # adult that never states a child death, so the snapshot stays sound
        # for every later candidate.
        spouses_by, children_by, _parents_by = self._family_index()
        # Explicit sibling edges (the source's own row linking two children of
        # one couple) are the one family link that survives when the father
        # edge was refused: tier 4 of the target search reads them, so the
        # pass builds the map once here instead of rescanning per candidate.
        siblings_by: dict[str, set[str]] = {}
        for rel in self.relationships():
            if rel.type != "sibling":
                continue
            siblings_by.setdefault(rel.person_a, set()).add(rel.person_b)
            siblings_by.setdefault(rel.person_b, set()).add(rel.person_a)
        # Every recorded union names both of its participants, whether or not
        # the per-document gate kept the spouse edge (the measured 1848 shape:
        # the marriage row records the pair, the edge was refused). The family
        # this pass moves is the one the source states, so the recorded pair is
        # part of it and the partner is a partner for corroboration too.
        recorded_partners: dict[str, set[str]] = {}
        for key in self._marriages:
            ids = sorted(key)
            for endpoint in ids:
                recorded_partners.setdefault(endpoint, set()).update(
                    other for other in ids if other != endpoint
                )

        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            person = self._people[person_id]
            death = parse_date(person.death_year)
            if death is None:
                continue
            birth_year = _extract_year(person.birth_year)
            if birth_year is None:
                # Without the person's own birth the death alone cannot say
                # whether they were ever old enough to have this family.
                continue
            spouses = sorted(
                set(spouses_by.get(person_id, ()))
                | recorded_partners.get(person_id, set())
            )
            children = list(children_by.get(person_id, ()))
            if not spouses and not children:
                continue
            # Only the events that can be this person's own. A dated edge
            # their stated birth makes impossible (the measured b.1799 child
            # of an 1848 infant) is already rejected by the chronological
            # withhold pass, so it is not evidence that part of the family is
            # genuinely theirs -- letting one shield the whole family is how
            # the measured 1848 pair escaped this pass beside its 1875
            # marriage. The move itself leaves such an edge where it is, for
            # that withhold pass to reject.
            dated = self._plausible_family_event_years(person_id, birth_year)
            if not dated:
                continue
            earliest_event = min(dated)
            latest_event = max(dated)
            if earliest_event <= death.year + 1:
                # Some of this family fits before the death, so at least part
                # of it may genuinely be this person's; not this shape.
                continue
            movable_children = [
                child_id for child_id in children
                if (
                    (child_birth := _extract_year(
                        self._people[child_id].birth_year))
                    is None
                    or child_birth >= birth_year + MIN_PARENT_CHILD_GAP_YEARS
                )
            ]
            if not spouses and not movable_children:
                continue
            if death.year - birth_year >= MIN_MARRIAGE_AGE_YEARS:
                # They died as an adult, so some of the family may really be
                # theirs; a late child edge here is the ordinary
                # parent-death-before-child-birth case the withhold pass
                # already owns, not a whole family on the wrong person.
                continue

            key = group_of.get(person_id)
            if key is None:
                # A name missing one of its two parts is not an identity the
                # engine can match on (D-08), so there is no adult to identify
                # and minting another half-name would only add noise.
                continue
            same_named = [pid for pid in groups.get(key, []) if pid != person_id]
            admissible = [
                pid for pid in same_named
                if self._death_before_family_target_admissible(
                    pid, earliest_event, latest_event,
                )
                and not self.relation_types_between(person_id, pid)
            ]

            if admissible:
                target_id = self._death_before_family_target(
                    person_id, admissible, spouses, movable_children,
                    siblings_by,
                )
            else:
                # No same-named identity can be the adult: mint one, which is
                # the plan's conservative fallback (a duplicate a human can
                # merge beats a wrong merge).
                target_id = self._mint_adult_identity_for_family(person_id)
            if target_id is None:
                ambiguous = sorted(admissible, key=lambda pid: int(pid[1:]))
                note = (
                    "Family consistency pass withheld this person's recorded "
                    f"family: {len(ambiguous)} same-named identities could be "
                    "the adult it belongs to -- verify against the source "
                    "documents."
                )
                for other_id in ambiguous:
                    other = self._people[other_id]
                    other_note = (
                        "Family consistency pass withheld the recorded family of "
                        f"{person.display_name()}: {len(ambiguous)} same-named "
                        "identities could be the adult it belongs to -- verify "
                        "against the source documents."
                    )
                    if other_note not in other.notes:
                        other.notes.append(other_note)
                for spouse_id in spouses:
                    self.withhold_relationship(
                        person_id, spouse_id, "spouse", note,
                    )
                for child_id in children:
                    self.withhold_relationship(
                        person_id, child_id, "parent-child", note,
                    )
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-family",
                    reason="ambiguous-target",
                    person_id=person_id,
                    related_ids=tuple(sorted(ambiguous, key=lambda p: int(p[1:]))),
                    # Years only, per this pass's ledger contract: the whole
                    # point of the line is that it is pasteable into a bug
                    # report with no name, day or month in it.
                    birth_year=str(birth_year),
                    death_year=str(death.year),
                )
                continue

            if target_id == person_id:  # defensive: a target is never the subject
                continue
            if any(
                self.would_create_cycle(target_id, child_id)
                for child_id in movable_children
            ):
                # Re-pointing one of these child edges at the adult would make
                # the adult their own descendant. Leave the whole shape for a
                # human rather than moving half a family.
                continue
            self._move_family_to_identity(
                person_id, target_id, spouses, movable_children,
            )
            target = self._people[target_id]
            moved_note = (
                "Family consistency pass moved this person's recorded marriage "
                f"and children to {target.display_name()}, the adult identity the "
                f"source records for them: the earliest dated family event "
                f"({earliest_event}) follows this person's death ({death.year}) "
                "-- verify against the source documents."
            )
            target_note = (
                "Family consistency pass moved "
                f"{person.display_name()}'s recorded marriage and children onto "
                f"this identity: their earliest dated family event "
                f"({earliest_event}) follows that person's death "
                f"({death.year}) -- verify against the source documents."
            )
            for recipient, note in ((person, moved_note), (target, target_note)):
                if note not in recipient.notes:
                    recipient.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="reattach-family",
                reason="death-before-family",
                person_id=person_id,
                related_ids=(target_id,),
                birth_year=str(birth_year),
                death_year=str(death.year),
            )

    def _dated_marriage_years(self, person_id: str) -> list[int]:
        """The stated years of this person's recorded marriages only.

        Same source as ``_dated_family_event_years`` (every recorded union,
        edge or not), separated because the borrowed-death pass needs the
        marriage on its own: a dated marriage names this person as a
        participant, while a child edge is a name-only attribution."""
        return [
            year
            for year in self._recorded_marriage_years_by_person().get(person_id, ())
            if year is not None
        ]

    def _death_before_family_target_admissible(
        self, other_id: str, earliest_event: int, latest_event: int,
    ) -> bool:
        """Can this same-named identity be the adult the family belongs to?

        Two arithmetic refusals, both from stated data only: a stated death
        before the family's last dated event (the identity is not alive when
        the family it holds was formed), and a stated birth too late to be an
        adult at the family's first dated event (``sanity``'s own 12-year
        floor, the same one its parent-child and marriage checks use). A
        missing value is silence, never a refusal."""
        other = self._people[other_id]
        other_death = parse_date(other.death_year)
        if other_death is not None and other_death.year < latest_event:
            return False
        other_birth = _extract_year(other.birth_year)
        if other_birth is not None and other_birth > earliest_event - MIN_MARRIAGE_AGE_YEARS:
            return False
        return True

    def _death_before_family_target(
        self, person_id: str, admissible: list[str],
        spouses: list[str], children: list[str],
        siblings_by: dict[str, set[str]] | None = None,
    ) -> str | None:
        """The one identity the family belongs to, or None when two or more
        identities match the same tier (see the pass docstring for the four
        tiers). The caller only asks when ``admissible`` is non-empty; the
        minted-adult fallback belongs to the caller, so this stays a pure
        decision."""
        spouses_by = self._family_index()[0]
        corroborated = [
            other_id for other_id in admissible
            if any(
                other_id in spouses_by.get(spouse_id, ())
                # A recorded marriage is the source's own statement that the
                # pair are spouses, and it survives a refused spouse EDGE (the
                # measured shape: the marriage row names both, the per-document
                # gate rejected the edge, so only ``_marriages`` holds it).
                or frozenset({other_id, spouse_id}) in self._marriages
                for spouse_id in spouses
            )
            or any(
                other_id in self._recorded_parents(child_id)
                for child_id in children
            )
        ]
        if len(corroborated) == 1:
            return corroborated[0]
        if len(corroborated) > 1:
            return None

        birth_identified = [
            other_id for other_id in admissible
            if self._birth_data_positively_agrees(person_id, other_id)
        ]
        if len(birth_identified) == 1:
            return birth_identified[0]
        if len(birth_identified) > 1:
            return None

        # 3. The same family unit, stated by the source. The identity's own
        # recorded family demonstrably overlaps this family: a shared recorded
        # partner, a shared child, or a child recorded as a sibling of one of
        # these children. The measured adult fragment is exactly this -- a
        # same-named mother whose child is a sibling of this family's child,
        # from the same register page -- while a same-named adult with a
        # genuinely different family has none of those links and stays
        # refused. No blankness requirement: the candidate has already passed
        # ``_death_before_family_target_admissible`` (no death before the
        # family, no birth too late for it), and a stated place or birth is
        # not a contradiction of the family the way a stated death is -- the
        # measured fragment carries a birth PLACE from another same-named
        # person's document, which is a contamination note, never evidence
        # that the family is someone else's. Ranked above the blank-placeholder
        # tier because a stated family link is evidence, not merely absence of
        # conflict.
        same_unit = [
            other_id for other_id in admissible
            if self._shares_recorded_family_unit(
                other_id, spouses, children, siblings_by,
            )
        ]
        if len(same_unit) == 1:
            return same_unit[0]
        if len(same_unit) > 1:
            return None

        placeholders = [
            other_id for other_id in admissible
            if self._has_no_vital_facts(other_id)
            and not self._has_family_structure(other_id)
        ]
        if len(placeholders) == 1:
            return placeholders[0]
        return None

    def _shares_recorded_family_unit(
        self, other_id: str, spouses: list[str], children: list[str],
        siblings_by: dict[str, set[str]] | None = None,
    ) -> bool:
        """Does this identity's own recorded family overlap the family being
        moved, by a link the SOURCE states? (tier 4 of the target search.)

        Three links, any one sufficient, and never a name:

        * a shared child;
        * a shared recorded partner -- a spouse edge or a recorded union, the
          same union the family's own marriage row lives in;
        * a child of this identity recorded as a SIBLING of one of the family's
          children (``siblings_by``: the explicit sibling edges, built once by
          the pass). This is the measured adult fragment's link: the register
          page states the two children as siblings of one couple, so the two
          same-named mothers are one woman, and the one with a stated death is
          the one the death refutes.

        A same-named adult with a separate family shares none of these, so the
        tier stays silent and the family is withheld -- a duplicate a human can
        merge beats a wrong merge (INV-02)."""
        if any(
            child_id in self._indexed_children_of(other_id) for child_id in children
        ):
            return True
        other_spouses = set(self._indexed_spouses_of(other_id))
        for key in self._marriages:
            if other_id in key:
                other_spouses.update(pid for pid in key if pid != other_id)
        if other_spouses & set(spouses):
            return True
        if siblings_by is None:
            siblings_by = {}
            for rel in self.relationships():
                if rel.type != "sibling":
                    continue
                siblings_by.setdefault(rel.person_a, set()).add(rel.person_b)
                siblings_by.setdefault(rel.person_b, set()).add(rel.person_a)
        siblings_of_family = set()
        for child_id in children:
            siblings_of_family.update(siblings_by.get(child_id, ()))
        return bool(set(self._indexed_children_of(other_id)) & siblings_of_family)

    def _mint_adult_identity_for_family(self, person_id: str) -> str:
        """Create a distinct same-name identity with no death for a family
        that has no identifiable adult, and return its id.

        The name spellings, sex and generation come from the death-correct
        person (the name the source states for the family); no vital fact is
        copied, because none of the dead person's dates describe the adult and
        inventing one would be a guess. Deliberately NOT added to
        ``_identity_index``: the crawl is over and there is no canonical
        suffix to index under, exactly like ``_split_off_spouse_cluster``.
        Bumps both D085 counters (a new Person and the edge moves that
        follow)."""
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
                "for a recorded family whose earliest dated event follows the "
                "other identity's death, with no identifiable adult to move the "
                "family onto -- verify this split is correct."
            ],
        )
        self._people[new_id] = new_person
        self.g.add_node(new_id)
        if person_id in self._generation:
            self._generation[new_id] = self._generation[person_id]
        self._identity_version += 1
        self._topology_version += 1
        return new_id

    def _move_family_to_identity(
        self, person_id: str, target_id: str,
        spouses: list[str], children: list[str],
    ) -> None:
        """Move every spouse edge, recorded marriage and child edge off
        ``person_id`` onto ``target_id``, preserving each edge's evidence.

        The whole family moves, not just the dated part: the person died
        before reaching adulthood, so none of it can be theirs. The caller
        passes the family it already read from the pass's index, so the move
        costs one walk over this person's own edges. Bumps the topology
        counter once for the edge set (D085); the marriage record moves with
        its edge so the export still carries the MARR data.

        The recorded unions are moved by ENDPOINT, not by the ``spouses``
        list: sub-passes 2-5 and the merge guard may re-key a union's other
        endpoint between the snapshot the caller read and this move (the
        measured corpus: the infant's 1875 union named the 1837-death Ludwig
        fragment at move time and the adult Ludwig after that fragment's own
        reattachment). A person who cannot have had a family must carry no
        marriage record whichever same-named partner the union names right
        now, so every union with ``person_id`` as an endpoint follows the
        person onto the adult. Idempotent: afterwards no union names
        ``person_id``."""
        for spouse_id in spouses:
            self._move_spouse_edges(person_id, target_id, spouse_id)
        for key in [
            key for key in self._marriages if person_id in key
        ]:
            other = next(iter(key - {person_id}), None)
            if other is None or other == target_id:
                continue
            self._move_marriage(person_id, target_id, other)
        for child_id in children:
            self._move_child_edge(person_id, target_id, child_id)
        self._topology_version += 1

    def _child_born_after(self, person_id: str, year: int) -> bool:
        """Does person have a dated child born after ``year``? Used by the
        d./m. same-date retraction to corroborate the 'married' reading (the
        person lived to have children after the marriage date)."""
        for child_id in self.children_of(person_id):
            child_birth = _extract_year(self._people[child_id].birth_year)
            if child_birth is not None and child_birth > year:
                return True
        return False

    def _retract_same_date_death_as_marriage(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a death whose full date equals a recorded marriage date
        on the same person (M091: the d./m. transcription error).

        One grandparent row transcribed as "d. 7 Jan 1910" in one sheet and
        "m. 7 Jan 1910" in another states the SAME date as both a death and a
        marriage. A person cannot die and marry on one day, so one reading is a
        transcription error, and the marriage is the reading the person's own
        children corroborate (born after it). The death is withheld; the
        deferred parent-child claims restore in the next sub-pass.

        Narrow by construction: only a single-statement death whose FULL date
        (year + month + day) equals a recorded marriage's full date. A
        year-only (or year+month) overlap is ordinary source noise, never a
        transcription error, and a death restated by a second document is a
        corroborated fact this pass must not outvote (mirroring M081/S03)."""
        marriage_years: dict[str, list[str]] = {}
        for a_id, b_id, year, _place, _sources in self.recorded_marriages():
            if year:
                marriage_years.setdefault(a_id, []).append(year)
                marriage_years.setdefault(b_id, []).append(year)
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            person = self._people[person_id]
            death = parse_date(person.death_year)
            if death is None or death.day is None:
                continue
            if len(person.statements_for("death_year")) != 1:
                continue
            for marriage_year in marriage_years.get(person_id, ()):
                marriage = parse_date(marriage_year)
                if marriage is None or marriage.day is None:
                    continue
                if (
                    death.year == marriage.year
                    and death.month == marriage.month
                    and death.day == marriage.day
                ):
                    # Only withhold when a dated child is born AFTER the
                    # marriage date -- that corroborates the "married"
                    # reading over the "died" one. No such child leaves the
                    # d./m. same-date ambiguity for a human.
                    if not self._child_born_after(person_id, marriage.year):
                        continue
                    withheld_year = self._withhold_death_facts(person_id)
                    if withheld_year is None:
                        continue
                    note = (
                        "Family consistency pass withheld this person's stated "
                        f"death ({withheld_year}): the same full date is recorded "
                        "as a marriage on this person, so the death is a d./m. "
                        "transcription error -- verify against the source "
                        "documents."
                    )
                    if note not in person.notes:
                        person.notes.append(note)
                    self._record_consistency_change(
                        changes, logger,
                        action="withhold-death",
                        reason="same-date-as-marriage",
                        person_id=person_id,
                        related_ids=(),
                        death_year=withheld_year,
                    )
                    break

    def _retract_death_contradicted_by_family(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a lone stated death that the person's own dated children
        prove false (M081/S03).

        The measured corpus shape: one death-register row states the
        father's death in 1864, while nine children born 1865-1881 cite the
        birth registers that name him as their father. ``check_parent_child``
        then rejects each child edge ("parent died N years before child's
        birth"), which fragments the family: the children export on a
        husbandless FAM and the stated marriage on another -- and the edge
        withhold acts on the wrong side of the contradiction, because the
        DEATH is the fact that cannot be true.

        The check is deliberately narrow, so an ordinary misassigned child or
        a single mistyped date still takes the existing edge withhold:

        * the death is ONE statement -- a second document restating the same
          year corroborates it, and a number of children cannot outvote a
          corroborated death (matching ``_stated_death_years``'s
          silence-not-contradiction rule);
        * at least TWO children are dated beyond the one-year posthumous
          allowance, and each edge is otherwise chronologically plausible
          (the only ``check_parent_child`` failure is the death arm, never a
          birth gap);
        * those children's winning birth statements cite at least TWO
          distinct documents, none of them the death's own document -- the
          contradiction is independently corroborated rather than one
          register disagreeing with itself.

        When it fires, the death facts are withheld
        (``_withhold_death_facts``, the same INV-03 shape: reject the fact,
        keep the person) and the edges stay. Deterministic and
        order-independent: it reads the final graph, iterates ids in numeric
        order, and each parent is judged from its own children, so no earlier
        withhold in the same pass can flip the decision."""
        _, children_by, _ = self._family_index()
        posthumous = MAX_POSTHUMOUS_BIRTH_YEARS
        for parent_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if parent_id not in self._people:
                continue
            parent = self._people[parent_id]
            death = parse_date(parent.death_year)
            if death is None:
                continue
            death_statements = parent.statements_for("death_year")
            if len(death_statements) != 1:
                continue
            death_document = death_statements[0].document_url
            contradicting: list[tuple[str, str]] = []
            child_ids = set(children_by.get(parent_id, ()))
            for child_id in sorted(
                child_ids,
                key=lambda pid: int(pid[1:]),
            ):
                child = self._people.get(child_id)
                if child is None:
                    continue
                violation = check_parent_child(parent, child)
                if (
                    violation is None
                    or "before child's birth" not in violation.reason
                ):
                    continue
                child_birth = parse_date(child.birth_year)
                if (
                    child_birth is None
                    or child_birth.year - death.year <= posthumous
                ):
                    continue
                winner = child.winner_statement("birth_year")
                if winner is None or not winner.document_url:
                    continue
                contradicting.append((child_id, winner.document_url))
            if len(contradicting) < 2:
                continue
            independent = {
                url for _, url in contradicting if url != death_document
            }
            if len(independent) < 2:
                continue
            withheld_year = self._withhold_death_facts(parent_id)
            if withheld_year is None:  # defensive: the parse above succeeded
                continue
            note = (
                "Family consistency pass withheld this person's stated death "
                f"({withheld_year}): {len(contradicting)} dated children are "
                "each recorded by a different document after that year, so "
                "the death cannot be this person's -- verify against the "
                "source documents."
            )
            if note not in parent.notes:
                parent.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-death",
                reason="contradicted-by-dated-children",
                person_id=parent_id,
                related_ids=tuple(child_id for child_id, _ in contradicting),
                birth_year=parent.birth_year,
                death_year=withheld_year,
            )

    def _birth_after_children_contradiction(
        self, parent_id: str,
    ) -> list[tuple[str, str]]:
        """The children whose dated births make this parent's stated birth
        impossible, with the document each birth statement cites.

        The shared predicate of the M097/S05/T02 retraction and the T03
        death-before-birth guard: both must agree on WHICH side of the
        contradiction is impossible. Returns ``[]`` unless the birth is ONE
        statement, at least two children are dated strictly before it, and
        those children's winning birth statements cite at least two distinct
        documents other than the birth's own -- the corroboration doctrine
        ``_retract_death_contradicted_by_family`` already applies. Read-only.
        """
        parent = self._people.get(parent_id)
        if parent is None or parse_date(parent.birth_year) is None:
            return []
        birth_statements = parent.statements_for("birth_year")
        if len(birth_statements) != 1:
            return []
        birth_document = birth_statements[0].document_url
        children_by = self._family_index()[1]
        child_ids = sorted(
            (
                child_id
                for child_id in children_by.get(parent_id, ())
                if child_id in self._people
                and self._people[child_id] is not parent
            ),
            key=lambda pid: int(pid[1:]),
        )
        if len(child_ids) < 2:
            return []
        if check_birth_after_children(
            parent,
            [self._people[child_id].birth_year for child_id in child_ids],
        ) is None:
            return []
        contradicting: list[tuple[str, str]] = []
        for child_id in child_ids:
            child = self._people[child_id]
            winner = child.winner_statement("birth_year")
            if winner is None or not winner.document_url:
                continue
            contradicting.append((child_id, winner.document_url))
        if len(contradicting) < 2:
            return []
        independent = {
            url for _, url in contradicting if url != birth_document
        }
        if len(independent) < 2:
            return []
        return contradicting

    def _retract_birth_contradicted_by_children(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a stated birth that the person's own dated children prove
        false (M097/S05/T02).

        The mirror image of ``_retract_death_contradicted_by_family``: there
        the DEATH is the fact the family contradicts, here it is the BIRTH.
        With the stated birth kept, ``check_parent_child`` fragments the
        family by rejecting every child edge; the measured shape and its
        narrowness are pinned by ``tests/test_birth_after_children_withhold.py``
        and spelled out on ``_birth_after_children_contradiction``. When
        it fires, the birth facts are withheld (``_withhold_birth_facts``)
        and the child edges stay.

        The pass runs before the deferred-claim restore, so a parent-child
        claim the crawl refused on a death arm is judged against the
        corrected person; a claim refused on its own too-small birth gap
        was never deferred, which is why the edges this pass can save are
        the ones already on the graph. Deterministic: it reads the final
        graph and judges each parent from its own children; idempotent.
        The whole pass is the S05 field rollback's subject: with
        ``impossible_fact_withholding`` False the pre-M097 edge withhold
        is restored exactly."""
        if not self.impossible_fact_withholding:
            return
        for parent_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if parent_id not in self._people:
                continue
            parent = self._people[parent_id]
            contradicting = self._birth_after_children_contradiction(parent_id)
            if not contradicting:
                continue
            withheld_year = self._withhold_birth_facts(parent_id)
            if withheld_year is None:  # defensive: the parse above succeeded
                continue
            note = (
                "Family consistency pass withheld this person's stated birth "
                f"({withheld_year}): {len(contradicting)} dated children are "
                "each recorded before that year, so the birth cannot be this "
                "person's -- verify against the source documents."
            )
            if note not in parent.notes:
                parent.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-birth",
                reason="birth-after-children",
                person_id=parent_id,
                related_ids=tuple(child_id for child_id, _ in contradicting),
                birth_year=withheld_year,
            )

    def _restore_deferred_parent_child_claims(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Re-add a parent-child claim the crawl refused on the parent's
        now-retracted (or contested) death (M081/S03).

        The crawl gate refuses an edge as soon as the parent's currently
        recorded death precedes the child's birth, so the answer depends on
        document order. This pass asks the same question once, on the final
        graph, after ``_retract_death_contradicted_by_family`` has removed a
        lone death that the person's own dated children prove false, and
        after the S02 contested-death rule has decided that a
        multiply-stated death is not a contradiction. An edge whose parent
        still carries an uncontested early death stays refused, with its
        INV-03 note; a structurally impossible edge (a cycle, a third
        parent) stays refused too, because that is not a death-order
        question.

        Claims are consumed whether restored or not, so a second reconcile
        call finds none and returns ``[]``."""
        if not self._deferred_parent_child_claims:
            return
        claims = self._deferred_parent_child_claims
        self._deferred_parent_child_claims = []
        for claim in claims:
            rel = claim.relationship
            parent = self._people.get(rel.person_a)
            child = self._people.get(rel.person_b)
            if parent is None or child is None or parent is child:
                continue
            violation = check_parent_child(parent, child)
            if violation is not None:
                if not (
                    "before child's birth" in violation.reason
                    and _contested_death_could_spare_child(parent, child)
                ):
                    continue
            structural = self.check_structural_integrity(
                rel.person_a, rel.person_b, "parent-child",
            )
            if structural is not None:
                continue
            self.add_relationship(rel)
            if claim.note in child.notes:
                child.notes.remove(claim.note)
            self._record_consistency_change(
                changes, logger,
                action="restore-edge",
                reason="deferred-parent-death",
                person_id=rel.person_b,
                related_ids=(rel.person_a,),
                birth_year=child.birth_year,
            )

    def _child_predates_parent_family(
        self, parent_id: str, child_id: str,
        children_by: dict[str, list[str]] | None = None,
    ) -> str | None:
        """The stated-birth contradiction that rejects a parent-child edge the
        ordinary checks cannot judge, or ``None`` when there is no evidence.

        ``check_parent_child`` compares the two people's own dates and needs a
        birth year on both. The measured Michael shape has none on the parent:
        an adult fragment with dated children (born 1881-1892 in the corpus
        shape) and a same-named "child" born 1799, attached from a 1926 death
        row that belongs to a different same-named man. The parent's OTHER
        children's birth years bound where the parent's own birth can fall --
        a parent of a child born in 1881 cannot be born before
        ``1881 - MAX_*_CHILD_GAP_YEARS`` -- while being this child's parent
        requires a birth on or before ``child_birth - MIN_PARENT_CHILD_GAP_YEARS``.
        When the second falls before the first, one person cannot be both
        parents and the edge is rejected.

        Only other CHILDREN's dates are used: a marriage year is a union
        date that can legitimately sit decades after its children (a later
        remarriage record), so it is not a statement about the parent's birth.
        Only the same sex-specific maximum ``sanity`` uses is applied (a
        missing sex takes the looser father bound). Any missing date is
        silence: no child birth, or no other dated child, returns ``None``.
        """
        parent = self._people[parent_id]
        child = self._people[child_id]
        child_birth = _extract_year(child.birth_year)
        if child_birth is None:
            return None
        if children_by is None:
            children_by = self._family_index()[1]
        sibling_years = [
            year
            for sibling_id in children_by.get(parent_id, ())
            if sibling_id != child_id
            and (year := _extract_year(self._people[sibling_id].birth_year))
            is not None
        ]
        if not sibling_years:
            return None
        max_gap = (
            MAX_MOTHER_CHILD_GAP_YEARS if parent.sex == "F"
            else MAX_FATHER_CHILD_GAP_YEARS
        )
        latest_family = max(sibling_years)
        birth_floor = latest_family - max_gap
        latest_possible_parent_birth = child_birth - MIN_PARENT_CHILD_GAP_YEARS
        if birth_floor <= latest_possible_parent_birth:
            return None
        return (
            f"this child's stated birth ({child_birth}) predates the parent's "
            f"other recorded children (from {latest_family}) by more than the "
            f"plausible maximum ({max_gap}y), so one person cannot be the "
            f"parent of both"
        )
