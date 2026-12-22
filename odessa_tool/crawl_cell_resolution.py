"""Register mother-cell and father-cell resolution for the crawl."""

from __future__ import annotations

import logging

from . import sanity
from .crawl_edge_withholding import (
    _ambiguous_parent_cell_contradiction,
)
from .crawl_identity import (
    _canonical_name_key,
    _person_identity_key,
    _resolve_named_person,
)
from .extraction import split_full_name
from .graph import PersonGraph
from .models import Person
from .normalization import VariantTable, person_identity_key

# Couple-first register mother-cell vocabulary (M050/S04 T04). A register
# father cell states his child's mother independently on every row, so the
# same child can name the wife, her maiden-name spelling, another surname,
# or the father's own mother. These reason codes name why a withheld mother
# edge was withheld -- DEBUG ledger vocabulary only, never exported.
MOTHER_WITHHOLD_GRANDMOTHER = "grandmother-as-mother"


MOTHER_WITHHOLD_IMPOSSIBLE = "mother-cell-childbearing-impossible"


MOTHER_WITHHOLD_UNRECONCILED = "mother-cell-unreconciled"


# Second-family vocabulary (M060/S04 T02). A register row can name a couple
# the recorded father's own surname covers but his recorded wife's does not
# (the mother cell writes the married name: ``Quirlbach, Dorothea`` beside a
# recorded wife ``Vennkuhle, Juliana``). That row states a DISTINCT family
# of a same-named father -- the father fusion M061 splits -- so the whole
# parent pair stays withheld and the child is kept with a reviewable note
# rather than linked father-only to the fused identity. DEBUG ledger
# vocabulary only, never exported.
FATHER_WITHHOLD_SECOND_FAMILY = "second-family-isolated"


# The stable phrase the census (scripts/report_identity_defects.py) parses to
# classify the shape as ``mother_conflict_second_family``. The wording is a
# contract: the census's regex and the tests assert this clause verbatim.
SECOND_FAMILY_NOTE_TEMPLATE = (
    "the source names a distinct {father} + {mother} family; "
    "the father fusion is unresolved -- verify against the source documents"
)


# Father-generation vocabulary (M050/S04 T05). One name can cover a father
# and his same-named son, and a register child row states only ``Peter``.
# These reason codes name why a father edge was withheld or replaced -- 
# DEBUG ledger vocabulary only, never exported.
FATHER_WITHHOLD_AMBIGUOUS = "father-generation-ambiguous"


FATHER_REASON_SUPERSEDED = "father-generation-superseded"


def _recorded_couple_partners(graph: PersonGraph, person_id: str) -> list[Person]:
    """Every person the graph already records as this person's couple
    partner: spouse edges plus recorded marriages (M050/S04 T04).

    A marriage can be recorded without its spouse edge ever being built
    (the spouse candidate may have been withheld, or the marriage loop runs
    after the parent-child loop in the same visit), so a couple the record
    states would otherwise be invisible to the couple-first rule. Read-only
    -- checking for corroboration can never mint a person node."""
    partner_ids: dict[str, None] = {pid: None for pid in graph.spouses_of(person_id)}
    for a_id, b_id, _year, _place, _sources in graph.recorded_marriages():
        if a_id == person_id:
            partner_ids.setdefault(b_id, None)
        elif b_id == person_id:
            partner_ids.setdefault(a_id, None)
    return [
        graph.get_person(pid)
        for pid in sorted(partner_ids, key=lambda pid: int(pid[1:]))
    ]


def _mother_corroboration_key(
    fact, variant_table: VariantTable,
) -> tuple | None:
    """The (child, father, stated event data) key a register mother cell is
    corroborated under (M050/S04 T04). Two rows only corroborate each other
    when they describe the same child of the same father at the same stated
    event -- a different date or place is a different event, not a second
    opinion about this one."""
    child_key = _canonical_name_key(fact.child_name, variant_table)
    father_name = fact.co_parent_name if fact.parent_sex == "F" else fact.parent_name
    father_key = _canonical_name_key(father_name, variant_table)
    if child_key is None or father_key is None:
        return None
    return (
        child_key, father_key,
        fact.child_birth_year, fact.child_birth_place,
    )


def _corroborated_mother_cells(
    facts: list, variant_table: VariantTable,
) -> dict[tuple, set[tuple[str, str]]]:
    """Which register mother cells a SECOND row for the same child and
    father states identically (M050/S04 T04).

    A register father cell states his child's mother independently on every
    row, so a non-spouse mother spelling is a guess unless two rows for the
    same child (same name, same father, same stated event data) agree on it.
    Returns ``{(child key, father key, child birth year, child birth place):
    {mother key, ...}}`` restricted to mother keys stated by two or more
    such rows. Read-only, computed once per document."""
    stated: dict[tuple, list[tuple[str, str]]] = {}
    for fact in facts:
        if fact.parent_cell_origin != "register" or fact.parent_sex != "M":
            continue
        mother_key = _canonical_name_key(fact.co_parent_name, variant_table)
        if mother_key is None:
            continue
        key = _mother_corroboration_key(fact, variant_table)
        if key is None:
            continue
        stated.setdefault(key, []).append(mother_key)

    corroborated: dict[tuple, set[tuple[str, str]]] = {}
    for key, mother_keys in stated.items():
        counts: dict[tuple[str, str], int] = {}
        for mother_key in mother_keys:
            counts[mother_key] = counts.get(mother_key, 0) + 1
        agreeing = {k for k, count in counts.items() if count >= 2}
        if agreeing:
            corroborated[key] = agreeing
    return corroborated


def _union_child_years(
    graph: PersonGraph, father_id: str, wife_id: str,
) -> list[int]:
    """Birth years of the dated children the record states for this couple
    (both people recorded as parents of the child). Read-only."""
    years: list[int] = []
    for child_id in graph.children_of(father_id):
        if wife_id not in graph.parents_of(child_id):
            continue
        birth = sanity.parse_date(graph.get_person(child_id).birth_year)
        if birth is not None:
            years.append(birth.year)
    return years


def _child_year_fits_union_bounds(
    union_years: list[int], child_year: int, max_gap_years: int,
) -> bool:
    """Could one woman have borne both this child and the union's dated
    children, under the machinery's own parent-child arithmetic?

    A wife's birth year must sit ``MIN_PARENT_CHILD_GAP_YEARS``..
    ``max_gap_years`` before each child she bore. The union's dated children
    bound her birth year to ``[latest - max_gap, earliest - min_gap]``; the
    candidate child adds its own interval. The child is placeable exactly
    when those intervals intersect -- so a child a few years BEFORE the
    recorded children (the measured 1881-before-1884 shape) is admissible,
    while a child decades away is withheld. No new similarity vocabulary;
    the same gap constants every parent-child edge is checked with."""
    lower = max(
        max(union_years) - max_gap_years,
        child_year - max_gap_years,
    )
    upper = min(
        min(union_years) - sanity.MIN_PARENT_CHILD_GAP_YEARS,
        child_year - sanity.MIN_PARENT_CHILD_GAP_YEARS,
    )
    return lower <= upper


def _is_married_name_cell(
    father: Person,
    mother_name: str | None,
    mother_person: Person,
    variant_table: VariantTable,
) -> bool:
    """Is this admission the married-name reading of the mother cell?

    True when the cell's surname is the father's (so the cell was written
    under the husband's name) while the resolved mother is recorded under a
    DIFFERENT surname -- the exact split between ``Quirlbach, Dorothea`` and
    the recorded ``Quellmoor, Dorothea``. Used only to tag the admit ledger
    line; identity has already been decided by the resolution itself."""
    mother_key = _canonical_name_key(mother_name, variant_table)
    if mother_key is None:
        return False
    if mother_key[1] != _person_identity_key(father, variant_table)[1]:
        return False
    return _person_identity_key(mother_person, variant_table)[1] != mother_key[1]


def _married_name_childbearing_verdict(
    graph: PersonGraph,
    father: Person,
    wife: Person,
    child_birth_year: str | None,
) -> bool | None:
    """Does the child's stated birth year fall inside this wife's recorded
    childbearing window (M061/S03)? ``True``/``False`` when the record holds
    a window, ``None`` when it holds no window evidence at all.

    The window is derived the way every parent-child edge is checked: when
    the wife states her own birth year, ``sanity.check_parent_child_birth_data``
    is the arithmetic that decides -- the same minimum/maximum parent-child
    gap (tighter for a stated female), the same posthumous-birth allowance
    against a stated death. When she states no birth year, the dated children
    she already shares with this father bound her birth year, and the child
    must be compatible with those bounds under the same arithmetic
    (``_child_year_fits_union_bounds``). A cell that no recorded window can
    place is not guessed (``None``). Read-only: both the birth arithmetic and
    the union bounds come from data already in the graph, never from a new
    comparison vocabulary."""
    child_birth = sanity.parse_date(child_birth_year)
    if child_birth is None:
        return None
    if sanity.parse_date(wife.birth_year) is not None:
        return sanity.check_parent_child_birth_data(wife, child_birth_year) is None
    union_years = _union_child_years(graph, father.id, wife.id)
    if not union_years:
        return None
    max_gap_years = (
        sanity.MAX_MOTHER_CHILD_GAP_YEARS if wife.sex == "F"
        else sanity.MAX_FATHER_CHILD_GAP_YEARS
    )
    return _child_year_fits_union_bounds(
        union_years, child_birth.year, max_gap_years,
    )


def _married_name_mother_cell_resolution(
    graph: PersonGraph,
    father: Person,
    mother_name: str,
    mother_key: tuple[str, str],
    child_birth_year: str | None,
    variant_table: VariantTable,
) -> tuple[Person | None, str | None, str | None]:
    """Resolve a mother cell written under the husband's surname -- the
    MARRIED name (M061/S03).

    The measured shape: the 1881 register row writes the mother as
    ``Quirlbach, Dorothea`` -- the married name, not her maiden
    ``Sterbsiek`` -- while every recorded wife of the father's name carries
    a different surname, so the exact-couple rule above cannot see her. The
    cell is reconciled through the father's recorded couples only when the
    record itself supplies all three signals:

    * the cell's surname is the FATHER's surname (that is what makes it a
      married-name form rather than an unrelated spelling),
    * exactly ONE recorded wife of the father carries the cell's given name
      through the variant table (two same-named wives are ambiguity, and an
      ambiguous cell is never guessed), and
    * the child's stated birth year falls inside that wife's recorded
      childbearing window (``_married_name_childbearing_verdict``).

    Returns ``(None, None, None)`` when the cell is not a married-name shape
    or no recorded wife carries its given name -- the caller then keeps the
    ordinary rule untouched. A cell that names one wife the window does not
    place is withheld as ``mother-cell-childbearing-impossible`` (the wife is
    returned as the note's anchor); a cell with no usable window stays
    ``mother-cell-unreconciled``. Never mints a person."""
    father_key = _person_identity_key(father, variant_table)
    if mother_key[1] != father_key[1]:
        return None, None, None
    wives = [
        partner for partner in _recorded_couple_partners(graph, father.id)
        if _person_identity_key(partner, variant_table)[0] == mother_key[0]
    ]
    if not wives:
        return None, None, None
    if len(wives) > 1:
        return None, MOTHER_WITHHOLD_UNRECONCILED, (
            f"the married-name mother cell ({mother_name}) matches "
            f"{len(wives)} recorded wives of {father.display_name()} by given "
            "name; an ambiguous mother cell is not guessed"
        )
    (wife,) = wives
    verdict = _married_name_childbearing_verdict(
        graph, father, wife, child_birth_year,
    )
    if verdict is True:
        return wife, None, None
    if verdict is False:
        return wife, MOTHER_WITHHOLD_IMPOSSIBLE, (
            "the stated mother's recorded data makes this child impossible: "
            f"the child's birth year falls outside "
            f"{wife.display_name()}'s recorded childbearing window"
        )
    return None, MOTHER_WITHHOLD_UNRECONCILED, (
        f"the married-name mother cell ({mother_name}) matches "
        f"{wife.display_name()} by given name, but no recorded date places "
        "this child inside her childbearing window"
    )


def _register_mother_cell_resolution(
    graph: PersonGraph,
    child_birth_year: str | None,
    mother_name: str | None,
    mother_birth_year: str | None,
    mother_birth_place: str | None,
    father: Person | None,
    variant_table: VariantTable,
    depth: int,
    corroborated_mothers: set[tuple[str, str]],
) -> tuple[Person | None, str | None, str | None]:
    """Resolve a register row's mother cell through the father's couple
    first (M050/S04 T04), returning ``(mother person, reason code, reason)``.

    A register names the father and the mother in independent columns, and
    the same child's rows disagree (a wife's married and maiden surnames,
    a spelling variant, or the father's own mother). The rule:

    1. A recorded couple partner of the father whose canonical name the
       cell matches IS the mother -- a spelling variant of a recorded wife
       is that wife, not a new person.
    2. The father's recorded mother is never his child's mother: the cell
       is withheld with the ``grandmother-as-mother`` reason.
    3. A cell written under the FATHER's surname is a married-name form: it
       is the one recorded wife whose given name it carries, but only when
       exactly one wife carries that given name and the child's stated year
       falls inside her recorded childbearing window (M061/S03).
    4. An already-recorded identity under the cell's name whose stated birth
       or death makes this child impossible is withheld as
       ``mother-cell-childbearing-impossible`` (the sanity arithmetic, not
       a new comparison).
    5. A non-spouse mother is admitted only when another row for the same
       child and father states the same cell (corroboration), or when the
       father has no recorded partner at all (nothing to reconcile
       against).
    6. Otherwise the cell is ``mother-cell-unreconciled``: no fresh mother
       identity is minted from a bare spelling.

    A withheld cell returns the existing node when one anchors the
    explanation (the grandmother), so the caller can put the INV-03 note on
    both endpoints; otherwise the person is None and the child carries the
    note alone. The function never mutates the graph."""
    if father is None or not mother_name:
        # No father side to anchor the couple: the ordinary resolution is
        # the only available reading (absence of evidence).
        return (
            _resolve_named_person(
                graph, mother_name, mother_birth_year, mother_birth_place,
                variant_table, depth,
            ), None, None,
        )

    mother_key = _canonical_name_key(mother_name, variant_table)
    if mother_key is None:
        return None, None, None

    partners = _recorded_couple_partners(graph, father.id)
    for partner in partners:
        if _person_identity_key(partner, variant_table) == mother_key:
            # M097/S01 (R188): the couple's own name key is still a NAME-ONLY
            # resolution for this cell; a contradicted reading is withheld on the
            # wife instead of handing her the child.
            contradiction = _ambiguous_parent_cell_contradiction(
                graph, partner, False, child_birth_year,
            )
            if contradiction is not None:
                return partner, MOTHER_WITHHOLD_IMPOSSIBLE, contradiction
            return partner, None, None

    for parent_id in graph.parents_of(father.id):
        parent = graph.get_person(parent_id)
        if _person_identity_key(parent, variant_table) == mother_key:
            return parent, MOTHER_WITHHOLD_GRANDMOTHER, (
                f"the stated mother is {father.display_name()}'s recorded mother "
                "(the child's grandmother), not the child's mother"
            )

    # M061/S03: a cell written under the father's surname is the wife's
    # MARRIED name, not an unrelated spelling. Reconcile it against the
    # father's recorded couples by given name and childbearing window before
    # the bare-identity and corroboration rules ever see it. The branch sits
    # after the grandmother rule so a cell that positively names the father's
    # own mother keeps that reading.
    (
        married_name_person, married_name_code, married_name_reason,
    ) = _married_name_mother_cell_resolution(
        graph, father, mother_name, mother_key, child_birth_year, variant_table,
    )
    if married_name_person is not None or married_name_code is not None:
        return married_name_person, married_name_code, married_name_reason

    mother_given, mother_surname = split_full_name(mother_name)
    for person in graph.existing_identities(mother_given, mother_surname, variant_table):
        violation = sanity.check_parent_child_birth_data(person, child_birth_year)
        if violation is not None:
            return person, MOTHER_WITHHOLD_IMPOSSIBLE, (
                "the stated mother's recorded data makes this child impossible: "
                f"{violation.reason}"
            )
    if mother_key in corroborated_mothers or not partners:
        return (
            _resolve_named_person(
                graph, mother_name, mother_birth_year, mother_birth_place,
                variant_table, depth,
            ), None, None,
        )

    return None, MOTHER_WITHHOLD_UNRECONCILED, (
        f"the father's recorded spouse does not match this mother cell "
        f"({mother_name}) and no other row for the same child states it"
    )


def _states_distinct_second_family(
    graph: PersonGraph,
    father_cell_given: str,
    father_cell_surname: str,
    father_identities: tuple[Person, ...],
    mother_name: str | None,
    variant_table: VariantTable,
) -> bool:
    """True when the row's mother cell names a family distinct from the
    recorded father's own (M060/S04 T02).

    The measured shape: the register writes the mother under her husband's
    surname -- the married name ``Quirlbach, Dorothea`` -- while every
    recorded wife of the father cell's name carries a different one
    (``Vennkuhle, Juliana``). Read together the two cells state a couple,
    ``<father cell> + <mother cell>``, that no recorded family of that name
    is: the same-named father carries a SECOND family, which is the father
    fusion M061 splits. The child must therefore stay isolated instead of
    being linked father-only to the fused identity.

    ``father_identities`` is every recorded person the father cell's name
    denotes -- the split-off generations when the cell is ambiguous, or the
    one resolved node (M050/S04 T05's candidates). Folding is the machinery's
    own ``person_identity_key`` (INV-02: curated variants, never edit
    distance). The predicate is deliberately narrow: it fires only when the
    mother's surname matches the father cell's AND differs from every
    recorded wife's, and at least one recorded wife exists. A cell naming an
    unrelated surname (the ordinary ``mother-cell-unreconciled`` shape) keeps
    today's father-only behaviour -- nothing about it says "second family".
    Read-only; no person is minted."""
    if not mother_name or not father_cell_given or not father_cell_surname:
        return False
    if not father_identities:
        return False
    mother_key = _canonical_name_key(mother_name, variant_table)
    father_key = person_identity_key(
        father_cell_given, father_cell_surname, variant_table,
    )
    if mother_key is None or not father_key.is_matchable:
        return False
    if mother_key[1] != father_key.surname:
        return False
    wife_surnames = {
        _person_identity_key(partner, variant_table)[1]
        for father in father_identities
        for partner in _recorded_couple_partners(graph, father.id)
    }
    if not wife_surnames:
        return False
    return mother_key[1] not in wife_surnames


def _is_only_member_of_stated_family(
    graph: PersonGraph, child: Person, father_identities: tuple[Person, ...],
) -> bool:
    """True when no other recorded member of the family the row names sits
    beside this child under the same father (M060/S04 T02).

    A register row is a single-child record: it states one child with a
    father and mother cell and says nothing about siblings. The note this
    guard gates claims the source names a DISTINCT family, so it must not
    fire for a child already recorded -- or already recorded beside a sibling
    -- under the same father: a populated family is not a second one and
    keeps the historic father-only link. Read-only."""
    if not father_identities or graph.parents_of(child.id):
        return False
    father_ids = {father.id for father in father_identities}
    for rel in graph.relationships():
        if rel.type != "sibling":
            continue
        if rel.person_a == child.id:
            sibling_id = rel.person_b
        elif rel.person_b == child.id:
            sibling_id = rel.person_a
        else:
            continue
        if father_ids & set(graph.parents_of(sibling_id)):
            return False
    return True


def _second_family_isolation_note(
    child: Person,
    father_label: str,
    mother_name: str | None,
    document_url: str,
) -> str:
    """The reviewable INV-03 note for a child the row isolates from a
    same-named father's second family (M060/S04 T02).

    The leading cell names the child, exactly like every other withheld
    parent-cell note (the note is attached to both endpoints, so naming the
    edge's child reads correctly from either one). The body states the
    distinct family the row's two cells name, that the father fusion is
    unresolved, and what a reviewer must do -- verify against the source
    documents. M061 links the child once the father is split; this note is
    what makes that follow-up reviewable instead of a guess."""
    mother_label = mother_name or "the stated mother"
    if mother_name:
        mother_given, mother_surname = split_full_name(mother_name)
        if mother_given and mother_surname:
            mother_label = f"{mother_given} {mother_surname}"
    family = SECOND_FAMILY_NOTE_TEMPLATE.format(
        father=father_label or "the stated father", mother=mother_label,
    )
    return (
        f"Not linked as parent-child to {child.display_name()}: {family} "
        f"(pattern family_sheet_parent_child_fact, source {document_url})"
    )


def _viable_father_generations(
    candidates: tuple[Person, ...], child_birth_year: str | None,
) -> list[Person]:
    """The same-named identities whose own recorded data makes them a
    chronologically plausible parent of a child born in this year
    (M050/S04 T05).

    Uses ``sanity.check_parent_child_birth_data`` -- the same birth-gap and
    posthumous-birth arithmetic every parent-child edge is checked with, so
    the generation choice introduces no new comparison vocabulary. A child
    whose birth year is not stated leaves every candidate viable (absence of
    evidence is not evidence of absence)."""
    if child_birth_year is None:
        return list(candidates)
    return [
        candidate for candidate in candidates
        if sanity.check_parent_child_birth_data(candidate, child_birth_year) is None
    ]


def _register_father_cell_generation_resolution(
    graph: PersonGraph,
    father_given: str,
    father_surname: str,
    mother_name: str | None,
    child_given: str,
    child_surname: str,
    child_birth_year: str | None,
    variant_table: VariantTable,
) -> tuple[Person | None, str | None, str | None, tuple[Person, ...]]:
    """Choose WHICH same-named person a register father cell means
    (M050/S04 T05), returning
    ``(father, reason code, reason, candidates)``.

    A register child row states its father in a bare ``Peter`` cell. When
    that name already denotes more than one recorded person -- a father and
    his same-named son, the Neu Arcis shape -- ``get_or_create_person`` with
    no stated birth data lands on the default (oldest) identity and attaches
    the son's children to the grandfather. The father is therefore resolved
    through the row's mother cell, mirroring T04's couple-first rule from the
    other side:

    1. The child already has a recorded father among the candidates. That
       edge decides, EXCEPT when the mother cell is positively the recorded
       wife of a DIFFERENT candidate: then the earlier edge was the wrong
       generation, and the caller replaces it (one child, one father).
    2. Otherwise the mother cell decides: the candidate whose recorded
       couple partner she is. A spelling variant of a recorded wife is that
       wife (INV-02: variant folding, never edit distance).
    3. A mother cell that is a candidate's recorded mother means the child
       is that candidate's sibling; the father is that candidate's other
       recorded parent among the candidates.
    4. Otherwise chronology/age decides: exactly one candidate whose birth
       gap makes the child possible is the father.
    5. Anything left -- including a child with no stated birth year -- is
       ``father-generation-ambiguous``: the caller withholds the father edge
       rather than guessing a generation.

    Returns ``(None, None, None, ())`` when the name denotes at most one
    person, so the caller keeps the ordinary resolution path untouched. Pure
    graph read: nothing here mints a person node."""
    candidates = graph.existing_identities(father_given, father_surname, variant_table)
    if len(candidates) <= 1:
        return None, None, None, ()

    candidate_ids = {candidate.id for candidate in candidates}
    mother_key = _canonical_name_key(mother_name, variant_table)

    # A recorded father edge on the child (any identity under the child's
    # own canonical name) is the row's strongest consistency signal: the same
    # child's rows must not each pick a different generation.
    recorded_fathers = {
        parent_id
        for child in graph.existing_identities(child_given, child_surname, variant_table)
        for parent_id in graph.parents_of(child.id)
        if parent_id in candidate_ids
    }
    recorded_father = (
        graph.get_person(next(iter(recorded_fathers)))
        if len(recorded_fathers) == 1 else None
    )

    # The candidate whose recorded wife the mother cell names, if any.
    mother_wife_of: Person | None = None
    if mother_key is not None:
        for candidate in candidates:
            for partner in _recorded_couple_partners(graph, candidate.id):
                if _person_identity_key(partner, variant_table) == mother_key:
                    mother_wife_of = candidate
                    break
            if mother_wife_of is not None:
                break

    if recorded_father is not None:
        # A mother cell that is the recorded father's OWN mother is the
        # register's known grandmother-as-mother error, not a statement
        # about a different generation: keep the recorded father and let the
        # couple-first mother rule withhold the mother edge.
        mother_is_recorded_fathers_mother = (
            mother_key is not None
            and any(
                _person_identity_key(graph.get_person(pid), variant_table) == mother_key
                for pid in graph.parents_of(recorded_father.id)
            )
        )
        if not mother_is_recorded_fathers_mother and (
            mother_wife_of is not None and mother_wife_of.id != recorded_father.id
        ):
            # Positive contrary evidence: the row names the other
            # generation's wife.
            return mother_wife_of, None, None, candidates
        return recorded_father, None, None, candidates

    if mother_wife_of is not None:
        return mother_wife_of, None, None, candidates

    # The mother cell is a candidate's own recorded mother: this child is
    # that candidate's sibling, so the father is the candidate's father.
    if mother_key is not None:
        for candidate in candidates:
            parent_ids = graph.parents_of(candidate.id)
            mother_parent_ids = [
                pid for pid in parent_ids
                if _person_identity_key(graph.get_person(pid), variant_table) == mother_key
            ]
            if not mother_parent_ids:
                continue
            for pid in parent_ids:
                if pid in candidate_ids and pid not in mother_parent_ids:
                    return graph.get_person(pid), None, None, candidates

    viable = _viable_father_generations(candidates, child_birth_year)
    if len(viable) == 1:
        return viable[0], None, None, candidates

    return None, FATHER_WITHHOLD_AMBIGUOUS, (
        "the father cell names more than one same-named person "
        f"({len(candidates)} recorded identities) and the row names no "
        "recorded wife of either; no stated data picks one generation as "
        "this child's father"
    ), candidates


def _has_stale_father_generation_edge(
    graph: PersonGraph,
    child_given: str,
    child_surname: str,
    selected_father: Person | None,
    candidates: tuple[Person, ...],
    variant_table: VariantTable,
) -> bool:
    """Does any same-named child identity already record a parent-child edge
    from a DIFFERENT generation of the selected father? (M091/S03)

    This is the pure-read predicate behind both the repair itself
    (``_withhold_stale_father_generation_edges``) and the primary-site guard
    in ``crawl.process_search_hit``: a generation-correcting row that is
    actually correcting an earlier
    wrong-generation attachment must keep its child on that existing
    identity, while one that merely has several same-named candidates (no
    stale edge to repair) can hand the statement pair to the primary site.
    The row's candidates all share one canonical name, so a recorded parent
    id among them that is not the selected father IS the stale generation.
    Nothing is minted or mutated; absent candidates or a selected father
    outside them read False (absence of evidence)."""
    if selected_father is None or not candidates:
        return False
    candidate_ids = {candidate.id for candidate in candidates}
    if selected_father.id not in candidate_ids:
        return False
    for child in graph.existing_identities(
        child_given, child_surname, variant_table,
    ):
        for parent_id in graph.parents_of(child.id):
            if parent_id != selected_father.id and parent_id in candidate_ids:
                return True
    return False


def _withhold_stale_father_generation_edges(
    graph: PersonGraph,
    child: Person,
    selected_father: Person | None,
    candidates: tuple[Person, ...],
    document_url: str,
    logger: logging.Logger,
    depth: int,
) -> int:
    """Drop an earlier parent-child edge from the WRONG same-named father
    generation (M050/S04 T05).

    One child cannot have two fathers, and the candidates all share one
    canonical name -- the very split the identity machinery made to keep two
    real people apart. Once the row's mother cell positively identifies the
    generation (``_register_father_cell_generation_resolution`` returns a
    candidate), an existing edge from another candidate is the same-name
    fusion this slice removes. INV-03: the edge is withheld with both nodes
    kept and an explanatory note; the topology version is bumped by the
    graph's own withhold path.

    That generation's own couple built both of its edges from the same
    contradictory cell, so any mother edge from one of the stale father's
    recorded partners is withheld with it -- except a partner who is also
    the selected father's partner, where the edge is still true. Without
    this, an ordering where the death row (naming the family's grandmother)
    is visited before the child's birth row would keep the grandmother as a
    mother even after the father edge moved to the right generation."""
    if selected_father is None:
        return 0
    candidate_ids = {candidate.id for candidate in candidates}
    if selected_father.id not in candidate_ids:
        return 0
    stale_father_ids = [
        parent_id for parent_id in graph.parents_of(child.id)
        if parent_id != selected_father.id and parent_id in candidate_ids
    ]
    removed = 0
    for parent_id in stale_father_ids:
        stale_father = graph.get_person(parent_id)
        count = graph.withhold_relationship(
            stale_father.id, child.id, "parent-child",
            f"Not linked as parent-child to {child.display_name()}: the father cell "
            f"resolves to {selected_father.display_name()}, whose recorded wife the "
            "row's mother cell names, not this other same-named generation "
            f"(pattern family_sheet_parent_child_fact, source {document_url})",
        )
        if count:
            removed += count
            logger.debug(
                "[father-cell] child=%s decision=withhold reason=%s "
                "stale-father=%s selected-father=%s",
                child.id, FATHER_REASON_SUPERSEDED, stale_father.id,
                selected_father.id,
            )
        # The previous generation's own couple produced two edges from the
        # same contradictory cell. Both are superseded once the row's mother
        # cell positively identifies the other generation's wife: the stale
        # father edge above, and any mother edge from one of that father's
        # recorded partners (unless that partner is also a partner of the
        # selected father, where the edge is still true).
        selected_partner_ids = {
            partner.id for partner in _recorded_couple_partners(graph, selected_father.id)
        }
        for partner in _recorded_couple_partners(graph, stale_father.id):
            if partner.id in selected_partner_ids:
                continue
            withheld_mother = graph.withhold_relationship(
                partner.id, child.id, "parent-child",
                f"Not linked as parent-child to {child.display_name()}: the mother "
                f"cell resolves to {selected_father.display_name()}'s recorded wife "
                "once the row's father is read as this same-named generation "
                f"(pattern family_sheet_parent_child_fact, source {document_url})",
            )
            if withheld_mother:
                removed += withheld_mother
                logger.debug(
                    "[father-cell] child=%s decision=withhold reason=%s "
                    "stale-mother=%s selected-father=%s",
                    child.id, FATHER_REASON_SUPERSEDED, partner.id,
                    selected_father.id,
                )
    if removed:
        logger.info(
            "[depth %d] Child %s: withheld %d edge(s) to the wrong same-named "
            "father generation; the row's mother cell picks %s.",
            depth, child.display_name(), removed, selected_father.display_name(),
        )
    return removed
