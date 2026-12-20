"""Crawl-time spouse, marriage and parent-child edge withholding (INV-03: reject the edge, never the person)."""

from __future__ import annotations

import logging

from . import sanity
from .extraction import MarriageFact, ParentChildFact
from .graph import MAX_DISTINCT_SPOUSES, PersonGraph
from .models import Person, RelationCandidate


# M097/S01 (R188) withhold vocabulary. One name-free ledger line per
# withheld edge carries this reason code plus the two person ids (INV-05:
# never a name, place or document text). See README.md.
PARENT_SPOUSE_WITHHOLD_CONTRADICTED = "name-only-cell-contradicted-by-row"


# M097/S03 (R190) atomic-attribution vocabulary. One name-free DEBUG
# ledger line per refused edge carries this reason code plus the two
# person ids (INV-05: never a name, place or document text). See README.md.
ATOMIC_ROW_WITHHOLD_MIXED_ROW = "birth-date-and-parents-from-different-rows"


def _recorded_marriage_context(
    graph: PersonGraph, parent_id: str, co_parent_id: str,
) -> tuple[str | None, tuple[str, ...]]:
    """The parent's recorded marriage to the child's other recorded parent,
    plus every OTHER recorded marriage year of that parent.

    Used by the B1 later-marriage check (M042/S05): the marriage year between
    this parent and its co-parent is read against the parent's other unions --
    an earlier union is the positive evidence that a pre-marriage child belongs
    to it rather than to this later-marriage identity. Pure graph read; no
    mutation, no name comparison."""
    pair = {parent_id, co_parent_id}
    marriage_year: str | None = None
    other_years: list[str] = []
    for person_a, person_b, year, _place, _sources in graph.recorded_marriages():
        if not year:
            continue
        if {person_a, person_b} == pair:
            marriage_year = year
        elif parent_id in (person_a, person_b):
            other_years.append(year)
    return marriage_year, tuple(other_years)


def _external_death_conflict_spouse(
    person_a: Person, person_b: Person, marriage: MarriageFact,
) -> Person | None:
    """The spouse whose recorded death year contradicts this marriage while
    itself coming from a DIFFERENT document (M047/S01, D047).

    ``sanity.check_marriage`` fires on the first spouse whose recorded death
    precedes the marriage year, walking ``(spouse_a, spouse_b)`` in that
    order; re-walking the same pair the same way identifies the spouse that
    actually raised the ``marriage_after_death`` violation, so the provenance
    consulted is that spouse's, not the other one's.

    The death year is external only when BOTH the death year's provenance and
    the marriage fact name a document, and those documents differ. Everything
    else -- no provenance at all, an empty URL on either side, or the same
    document -- returns None and keeps the pre-M047 rejection, because a
    death stated by the very sheet that states the marriage is the sheet's own
    contradiction, not another document's stronger datapoint."""
    marriage_date = sanity.parse_date(marriage.marriage_year)
    if marriage_date is None:
        return None
    marriage_url = marriage.document_url
    if not marriage_url:
        return None
    for spouse in (person_a, person_b):
        death = sanity.parse_date(spouse.death_year)
        if death is None or marriage_date.year <= death.year:
            continue
        source = spouse.fact_provenance.get("death_year")
        if source is None or not source.document_url:
            return None
        if source.document_url == marriage_url:
            return None
        return spouse
    return None


def _rekey_marriage_pair(
    marriage_by_pair: dict[frozenset[str], MarriageFact],
    old_key: frozenset[str],
    new_key: frozenset[str],
) -> None:
    """Move this document's marriage entry to the identity pair that actually
    received the spouse edge after a concurrent-spouse split (M042/S05).
    ``graph._split_off_spouse_cluster`` moves the recorded marriage in the
    graph; this keeps the local lookup in step so the spouse edge still sees
    its own marriage year."""
    if old_key == new_key:
        return
    fact = marriage_by_pair.pop(old_key, None)
    if fact is not None:
        marriage_by_pair[new_key] = fact


def _ambiguous_parent_cell_contradiction(
    graph: PersonGraph,
    parent: Person,
    cell_states_own_birth_data: bool,
    row_child_birth_year: str | None,
) -> str | None:
    """The R188 reason a name-only parent/spouse cell's resolved identity
    must not link to this row, or None (M097/S01).

    A parent or spouse cell that states NO birth data of its own can only be
    resolved to an already-recorded identity by the shared name key
    (INV-02, never edit distance). When the ROW's own stated content -- the
    child's birth year -- contradicts that identity's recorded birth/death
    data by the ordinary ``sanity.check_parent_child_birth_data`` arithmetic,
    the cell names some other person: it must not record the parent-child
    edge or the spouse edge the same row would otherwise put between the two
    cells. INV-03 shape: both Person nodes stay and the caller writes a
    reviewable note; this predicate is a pure read and mints nothing.

    The two guards below are the narrowness contract; the field rollback
    (``graph.ambiguous_parent_spouse_guard``) makes the predicate always
    return None."""
    if not graph.ambiguous_parent_spouse_guard:
        return None
    if cell_states_own_birth_data or row_child_birth_year is None:
        return None
    violation = sanity.check_parent_child_birth_data(parent, row_child_birth_year)
    if violation is None:
        return None
    return (
        f"the row names {parent.display_name()} only by shared name and states no "
        f"birth data for that cell, so the row's own child data (b. "
        f"{row_child_birth_year}) contradicts that identity's recorded data: "
        f"{violation.reason}"
    )


def _mixed_row_fact_attribution(
    graph: PersonGraph,
    pcf: ParentChildFact,
    child: Person,
) -> str | None:
    """The R190 reason this row's parents cannot be attributed to ``child``,
    or None (M097/S03).

    Fact attribution is atomic per row: when several same-named rows resolve
    onto one identity, a row may supply parent identities only when that same
    row also states the child's own birth data, or when no OTHER row dated the
    identity at all. Otherwise the identity's birth date comes from one row
    while this row would supply its parents -- the mixed-attribution shape the
    demo forbids. A parent cell that states no birth data of its own then
    cannot choose the right same-named parent: it resolves to a stranger, or
    mints a fresh placeholder. The caller refuses the edge and writes the
    INV-03 note; the child keeps the date it was given.

    The four guards below are the narrowness contract: atomic when the row
    states the child's own data, corroborated when the parent cell states
    its own, and honest gaps for a dateless identity and for a row with no
    comparable text. The guard's field rollback
    (``graph.atomic_row_attribution``) makes the predicate always return
    None, restoring the pre-M097 linking exactly."""
    if not graph.atomic_row_attribution:
        return None
    if pcf.child_birth_year or pcf.child_birth_place:
        return None
    if pcf.parent_birth_year or pcf.parent_birth_place:
        return None
    # Which row supplied the child identity's recorded birth data? The
    # winning-value citation is the same FactSource the export cites; a
    # source-less or text-less citation is an honest gap, never evidence of
    # a different row.
    source = (
        child.fact_provenance.get("birth_year")
        or child.fact_provenance.get("birth_place")
    )
    if source is None or not source.document_url or not source.evidence_text:
        return None
    row_text = pcf.child_evidence_text or pcf.evidence_snippet
    if not row_text:
        return None
    if (
        source.document_url == pcf.document_url
        and " ".join(source.evidence_text.split())
        == " ".join(row_text.split())
    ):
        # This very row stated the date: nothing is mixed.
        return None
    return (
        f"the child {child.display_name()} is dated by a different row "
        f"({source.document_url}), and this row states no birth data for the "
        "child and names the parent only by name, so the birth date and the "
        "parent identities cannot come from one row"
    )


def _register_parent_couple_violation(
    subject: Person, relative: Person, candidate: RelationCandidate,
) -> str | None:
    """The sanity reason a register parent-couple spouse edge must be
    withheld, or None (M046/S01).

    A register row emits its parent-couple spouse candidate and its child
    parent-child candidate independently. The child edge already runs the
    parent-vs-child gap check; when that child's birth year makes one of the
    named parents impossible, the same row must not still marry the two
    parents. Only register_spouse candidates carry the child birth year, so
    family-sheet spouse paths are untouched."""
    if (
        candidate.pattern_name != "register_spouse"
        or not candidate.register_child_birth_year
    ):
        return None
    for parent in (subject, relative):
        violation = sanity.check_parent_child_birth_data(
            parent, candidate.register_child_birth_year,
        )
        if violation is not None:
            return (
                f"the register row's child (b. {candidate.register_child_birth_year}) "
                f"makes {parent.display_name()} implausible as a parent: {violation.reason}"
            )
    return None


def _third_spouse_cap_applies(
    graph: PersonGraph, subject: Person, relative: Person,
) -> bool:
    """Would linking this spouse add a third distinct union that no later
    pass could justify splitting (M044/S02)?

    Deliberately false when the candidate already is a spouse (a repeat
    evidence edge changes no identity), when either side still has room
    below MAX_DISTINCT_SPOUSES, or when a spouse birth-year conflict exists
    -- the post-crawl split_fused_spouses pass owns that case and must not
    be preempted by withholding the edge during the crawl."""
    if relative.id in graph.spouses_of(subject.id):
        return False
    if (
        len(graph.spouses_of(subject.id)) < MAX_DISTINCT_SPOUSES
        and len(graph.spouses_of(relative.id)) < MAX_DISTINCT_SPOUSES
    ):
        return False
    if graph.spouse_set_has_birth_year_conflict(subject.id, relative.id):
        return False
    if graph.spouse_set_has_birth_year_conflict(relative.id, subject.id):
        return False
    return True


def _withhold_spouse_edge(
    graph: PersonGraph,
    subject: Person,
    relative: Person,
    candidate: RelationCandidate,
    depth: int,
    logger: logging.Logger,
    reason: str,
    *,
    log_line: bool = True,
) -> None:
    """Withhold one proposed spouse edge with the INV-03 shape shared by
    both spouse-consistency refusals (M042/S05, M044/S02): an INFO log line
    plus the same reviewable note on both Person nodes, carrying the pattern
    and source so the reviewer can adjudicate the withheld union.

    ``log_line=False`` suppresses the INFO line for a caller that emits its
    own (M069/S02 logs one name-free ``[spouse-generation] action=withhold``
    ledger line -- names belong in the reviewable NOTES, not the console).
    The notes on both nodes are written either way."""
    if log_line:
        logger.info(
            "[depth %d] Not linking %s as spouse to %s: %s",
            depth, relative.display_name(), subject.display_name(), reason,
        )
    graph.merge_person_attrs(
        subject.id,
        notes=[
            f"Not linked as spouse to {relative.display_name()}: {reason} "
            f"(pattern {candidate.pattern_name}, source {candidate.document_url})"
        ],
    )
    graph.merge_person_attrs(
        relative.id,
        notes=[
            f"Not linked as spouse to {subject.display_name()}: {reason} "
            f"(pattern {candidate.pattern_name}, source {candidate.document_url})"
        ],
    )


def _spouse_generation_conflict_for_pair(
    graph: PersonGraph,
    person_a: Person,
    person_b: Person,
    marriage_fact: MarriageFact | None,
) -> tuple[str | None, str | None]:
    """The M069/S02 collision for a proposed union, as ``(reason, spouse_id)``.

    Returns ``(None, None)`` when the guard's field rollback is off, when no
    marriage is stated (a missing year is not evidence), or on every ordinary
    path -- serial remarriage, unrelated same-surname pair, different
    surname. The predicate is asked in both orientations because the register
    may list either spouse first; ``spouse_id`` is the already recorded groom
    or bride that collides, so the caller can put the INV-03 note on all
    three records (the withheld couple's two nodes plus the one whose union
    already stands)."""
    if not graph.spouse_generation_conflict_guard:
        return None, None
    year = marriage_fact.marriage_year if marriage_fact is not None else None
    for shared_id, candidate_id in (
        (person_a.id, person_b.id), (person_b.id, person_a.id),
    ):
        conflict = graph.spouse_generation_conflict(shared_id, candidate_id, year)
        if conflict is not None:
            return conflict, graph.spouse_generation_conflict_spouse(
                shared_id, candidate_id, year,
            )
    return None, None


def _note_spouse_generation_collision(
    graph: PersonGraph,
    person_a: Person,
    person_b: Person,
    conflict: str,
    existing_spouse_id: str | None,
) -> None:
    """The INV-03 note on the third record of the collision: the spouse whose
    union already stands, so the reviewer sees all three nodes. The two
    withheld endpoints carry their own notes; this one names the withheld
    pair explicitly (his own marriage was not the one withheld)."""
    if existing_spouse_id in (None, person_a.id, person_b.id):
        return
    graph.merge_person_attrs(
        existing_spouse_id,
        notes=[
            f"Marriage of {person_a.display_name()} to "
            f"{person_b.display_name()} not recorded: {conflict}"
        ],
    )


def _withhold_post_crawl_spouse_generation_collisions(
    graph: PersonGraph, logger: logging.Logger,
) -> int:
    """Re-run the M069 spouse-generation guard over the finished graph.

    The record-time guard (``_spouse_generation_conflict_for_pair``) asks
    ancestor/descendant before pair-specific identities have finished
    resolving, so the primary father/son collision's parent edge is not yet
    in the graph when the phantom marriage fact is recorded and the fact
    escapes it (recorded into the marriages block, no spouse edge -- so the
    census still counts ``would_withhold``). This pass runs after
    ``reconcile_family_consistency`` and re-asks the same predicate over the
    finished graph, withholding each surviving phantom marriage.

    INV-03 shape, exactly as the record-time guard: the marriage fact is not
    recorded and the edge stays rejected, every Person node survives, and all
    three records carry a reviewable note -- the two withheld endpoints plus
    the spouse whose union already stands. The one INFO ledger line per
    withheld union is name-free (person ids only) because the names a
    reviewer needs live in those notes. INV-02 is untouched: the predicate
    matches canonical surnames for equality only, never an edit-distance or
    phonetic guess.

    ``--no-spouse-generation-conflict`` rolls the whole pass back -- the
    graph method returns [] so nothing is withheld, logged or annotated.
    Returns the number of withheld phantom marriages."""
    withheld = graph.withhold_spouse_generation_collisions()
    for bride_id, phantom_id, standing_id, reason in withheld:
        bride = graph.get_person(bride_id)
        phantom = graph.get_person(phantom_id)
        logger.info(
            "[spouse-generation] action=withhold "
            "reason=same-surname-grooms-one-generation-apart "
            "withheld_a=%s withheld_b=%s standing=%s",
            bride_id, phantom_id, standing_id or "none",
        )
        note = f"Marriage to {{}} not recorded: {reason}"
        if bride is not None:
            graph.merge_person_attrs(
                bride_id,
                notes=[note.format(phantom.display_name() if phantom is not None else phantom_id)],
            )
        if phantom is not None:
            graph.merge_person_attrs(
                phantom_id,
                notes=[note.format(bride.display_name() if bride is not None else bride_id)],
            )
        if bride is not None and phantom is not None:
            _note_spouse_generation_collision(
                graph, bride, phantom, reason, standing_id or None,
            )
    return len(withheld)


def _withhold_impossible_parent_child_edges(
    graph: PersonGraph,
    person: Person,
    document_url: str,
    logger: logging.Logger,
    depth: int,
) -> None:
    """Re-check edges recorded BEFORE this person's birth data arrived
    (M042/S04 impossible-gap guard).

    A dateless child row can be linked to its parent when the record
    states no dates; when a later document states the child's birth year,
    an already-recorded parent-child edge can become physically impossible
    (the parent was younger than ``MIN_PARENT_CHILD_GAP_YEARS`` at the
    child's birth). The edge is then withheld -- the person and every other
    edge stay (INV-03), both endpoints carry a note naming the measured
    birth gap, and the withholding is logged. Only this below-minimum gap is
    re-checked: absence of evidence is not a contradiction (missing dates
    never fire), and the other chronological bounds were already enforced
    when their edge was first recorded.

    Deliberately narrow: this is the after-the-fact mirror of
    ``sanity.check_parent_child``'s below-minimum arm, for exactly the case
    where the birth fact arrives on a document processed after the edge."""
    pcg = graph._parent_child_graph
    if not pcg.has_node(person.id):
        return
    person_birth = sanity.parse_date(person.birth_year)
    if person_birth is None:
        return

    def _gap_violation(parent: Person, child: Person) -> str | None:
        parent_birth = sanity.parse_date(parent.birth_year)
        child_birth = sanity.parse_date(child.birth_year)
        if parent_birth is None or child_birth is None:
            return None
        gap = child_birth.year - parent_birth.year
        if gap >= sanity.MIN_PARENT_CHILD_GAP_YEARS:
            return None
        return (
            f"parent/child birth-year gap of {gap}y is below the plausible minimum "
            f"({sanity.MIN_PARENT_CHILD_GAP_YEARS}y)"
        )

    for parent_id in list(pcg.predecessors(person.id)):
        parent = graph.get_person(parent_id)
        reason = _gap_violation(parent, person)
        if reason is None:
            continue
        note = (
            f"Not linked as parent-child to {parent.display_name()}: {reason} -- the "
            f"child's birth data arrived after the edge was first recorded "
            f"(source {document_url})"
        )
        removed = graph.withhold_relationship(parent_id, person.id, "parent-child", note)
        if removed:
            logger.warning(
                "[depth %d] Withholding parent-child edge %s -> %s on %s: %s",
                depth, parent.display_name(), person.display_name(), document_url, reason,
            )

    for child_id in list(pcg.successors(person.id)):
        child = graph.get_person(child_id)
        reason = _gap_violation(person, child)
        if reason is None:
            continue
        note = (
            f"Not linked as parent-child to {child.display_name()}: {reason} -- the "
            f"parent's birth data arrived after the edge was first recorded "
            f"(source {document_url})"
        )
        removed = graph.withhold_relationship(person.id, child_id, "parent-child", note)
        if removed:
            logger.warning(
                "[depth %d] Withholding parent-child edge %s -> %s on %s: %s",
                depth, person.display_name(), child.display_name(), document_url, reason,
            )
