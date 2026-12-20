"""Candidate-endpoint identity resolution for the crawl (INV-02: name-keyed, never fuzzy)."""

from __future__ import annotations

import logging

from . import sanity
from .extraction import split_full_name
from .graph import PersonGraph, _describe_conflict
from .models import Person, RelationCandidate
from .normalization import VariantTable, normalize_place, person_identity_key


# Candidate-ledger vocabulary (M050/S03). The ledger is a DEBUG-only
# structured diagnostic for the identity decision at the crawl's
# candidate -> endpoint seam: person IDs, pattern/relation names and a
# reason code, never raw document text (INV-05's review discipline -- a
# ledger line must be safe to paste into a bug report verbatim).
LEDGER_ADMIT = "admit"


LEDGER_WITHHOLD = "withhold"


LEDGER_REASON_DEFAULT = "default-identity"


LEDGER_REASON_IDENTITY_SUFFIX = "identity-suffix"


LEDGER_REASON_CONFLICT_RESOLVED = "conflict-resolved"


LEDGER_REASON_CONFLICT_UNRESOLVED = "endpoint-conflict"


LEDGER_REASON_AMBIGUOUS_IDENTITY = "ambiguous-identity"


LEDGER_REASON_VARIANT_PARENT_UNCORROBORATED = "variant-parent-uncorroborated"


#: A candidate that states no marriage year is withheld when the resolved
#: endpoints' recorded birth years are more than a biological generation
#: apart (M080/S02).  DEBUG ledger vocabulary only, never exported.
LEDGER_REASON_CHRONOLOGICAL_GAP = "chronological-gap"


def _fact_carries_no_source_document(document_url: str | None) -> bool:
    """Does this fact carry NO source document of its own (M064/S03)?

    The models allow a fact built without provenance -- ``document_url``
    defaults to the empty string, documented as honest absence rather than a
    fabricated citation. Such a fact's vital datapoint is a claim nothing in
    the record evidences, which is exactly what the source-less mint guard
    must not let split off a competing same-name identity. A fact with a URL
    (every extraction-produced fact on a live crawl) answers False, so the
    guard leaves its identity resolution untouched.

    Deliberately NOT about D074 record-context data: the record does state
    that data, in another block, and its routing/minting behaviour is the
    reviewed M010 contract (``tests/test_record_context_identity.py``)."""
    return not document_url


def _candidate_identity_birth_data(
    candidate: RelationCandidate,
) -> tuple[str | None, str | None]:
    """The birth data an identity decision for this candidate may use
    (M050/S04).

    The row's OWN statement always wins; the D074 record-context data is
    the fallback for a mention whose own row states none, and it is an
    identity-routing hint only (never a fact about the endpoint, never
    merged). Making the preference explicit here is what keeps a
    family-sheet spouse or grandparent-spouse row on the identity its own
    birth year describes -- the S04 spouse-endpoint rule -- instead of on
    whatever person this name happens to be the default for."""
    birth_year = (
        candidate.birth_year
        if candidate.birth_year is not None
        else candidate.context_birth_year
    )
    birth_place = (
        candidate.birth_place
        if candidate.birth_place is not None
        else candidate.context_birth_place
    )
    return birth_year, birth_place


def _candidate_endpoint_conflict(
    candidate: RelationCandidate, relative: Person,
) -> str | None:
    """The conflict note when the candidate's OWN stated birth data
    contradicts what the resolved relative already records.

    Uses ``graph._describe_conflict`` -- the very predicate
    ``merge_person_attrs`` uses to flag a conflicting merge -- so this
    guard introduces no new comparison vocabulary (INV-02's boundary: an
    ordinary detail-level difference like "1902" vs "20 Oct 1902" is not a
    conflict, and a place only differs after ``normalize_place``). Only the
    candidate's own data counts: ``context_birth_year``/``place`` are
    identity-routing hints attached for a canonical name elsewhere in the
    record, never a statement about this endpoint (D074)."""
    for field_name, new_value, existing_value in (
        ("birth_year", candidate.birth_year, relative.birth_year),
        ("birth_place", candidate.birth_place, relative.birth_place),
    ):
        if new_value and existing_value:
            conflict = _describe_conflict(field_name, existing_value, new_value)
            if conflict is not None:
                return conflict
    return None


def _positive_birth_agreement(
    person: Person, birth_year: str | None, birth_place: str | None,
) -> bool:
    """Does this stated birth data POSITIVELY agree with what ``person``
    already records -- every commonly stated pair conflict-free and at
    least one pair equal (M050/S04)?

    Shares ``_describe_conflict`` with the merge/identity machinery, so the
    comparisons are the ones the engine already uses (INV-02: no new
    vocabulary); equality is additionally required because "no conflict"
    alone is the tolerance band two genuinely different people can share.
    Used only as corroboration evidence, never to route an identity."""
    stated = False
    equal_pair = False
    for field_name, new_value, existing_value in (
        ("birth_year", birth_year, person.birth_year),
        ("birth_place", birth_place, person.birth_place),
    ):
        if not new_value or not existing_value:
            continue
        if _describe_conflict(field_name, existing_value, new_value) is not None:
            return False
        stated = True
        if field_name == "birth_year":
            new_date = sanity.parse_date(new_value)
            existing_date = sanity.parse_date(existing_value)
            equal_pair = equal_pair or (
                new_date is not None
                and existing_date is not None
                and new_date.year == existing_date.year
            )
        else:
            equal_pair = equal_pair or (
                normalize_place(existing_value) == normalize_place(new_value)
            )
    return stated and equal_pair


def _recorded_spouse_matching_name(
    graph: PersonGraph,
    subject_id: str,
    given: str,
    surname: str,
    variant_table: VariantTable,
) -> Person | None:
    """The already-recorded spouse of ``subject_id`` whose canonical
    identity is this name, or None (M050/S04).

    Read-only: it walks the graph's recorded spouse edges rather than
    resolving the name through get_or_create_person, so checking for
    corroboration can never itself mint a person node."""
    key = person_identity_key(given, surname, variant_table)
    if not key.is_matchable:
        return None
    wanted = (key.given, key.surname)
    for spouse_id in graph.spouses_of(subject_id):
        spouse = graph.get_person(spouse_id)
        spouse_key = person_identity_key(
            spouse.primary_given, spouse.primary_surname, variant_table,
        )
        if (spouse_key.given, spouse_key.surname) == wanted:
            return spouse
    return None


def _stated_birth_data_exactly_equal(
    person: Person, birth_year: str | None, birth_place: str | None,
) -> bool:
    """Do this person's recorded birth data and the mention's own stated
    data state the SAME values, field by field (M070/S04)?

    Stricter than ``_positive_birth_agreement``: that predicate tolerates a
    within-threshold year difference beside an equal place, which is right
    for a rejoin route but too loose for collapsing a spouse edge -- two
    real serial spouses can sit a few years apart. Every pair both sides
    state must be EQUAL here (same extracted year, ``normalize_place``-equal
    place), and at least one pair must be stated; missing data is silence,
    never agreement. No new comparison vocabulary (INV-02)."""
    stated = False
    for field_name, new_value, existing_value in (
        ("birth_year", birth_year, person.birth_year),
        ("birth_place", birth_place, person.birth_place),
    ):
        if not new_value or not existing_value:
            continue
        stated = True
        if field_name == "birth_year":
            new_date = sanity.parse_date(new_value)
            existing_date = sanity.parse_date(existing_value)
            if (
                new_date is None
                or existing_date is None
                or new_date.year != existing_date.year
            ):
                return False
        else:
            if normalize_place(new_value) != normalize_place(existing_value):
                return False
    return stated


def _recorded_agreeing_spouse(
    graph: PersonGraph,
    subject_id: str,
    given: str,
    surname: str,
    birth_year: str | None,
    birth_place: str | None,
    variant_table: VariantTable,
    *,
    alternate_names: tuple[str, ...] = (),
    allow_data_less: bool = False,
) -> Person | None:
    """The subject's already-recorded spouse this mention names, or None
    (M070/S04).

    A family sheet states the same wife twice when her own ``wife:`` row
    and a marriage remark name her under two source spellings. The two
    mentions can resolve to different same-name identity suffixes because
    identity resolution is order-dependent (the conflicting default
    present at one mention may be gone or rejoined at the next), which
    mints a second wife node with the SAME content identity and records a
    second marriage edge for one marriage fact.

    Reconciliation is positive-evidence only (INV-02):

    - exactly ONE recorded spouse of ``subject_id`` carries a canonical name
      key the mention states (two same-named spouses are a real
      serial-marriage shape -- never pick between them). ``alternate_names``
      are the further full-name spellings the SOURCE states for this
      mention (a children row's ``m. <Given> (<AltGiven>)<Surname>`` remark
      states both), so the record's own words can bind while no similarity
      comparison is made;
    - either the mention states its OWN birth data and every stated pair is
      EXACTLY equal to the spouse's recorded value
      (``_stated_birth_data_exactly_equal`` -- same extracted year,
      ``normalize_place``-equal place), or the caller passes
      ``allow_data_less`` for a row-scoped mention that states no birth data
      at all (a remark), in which case the exactly-one-name match is the
      whole evidence. A disagreeing or within-tolerance-but-different year
      keeps the normal routing exactly, and the default (``allow_data_less
      = False``) keeps the data-stating contract for every other call site.

    Returning the recorded spouse lets the caller use its own identity-index
    suffix, so ``get_or_create_person`` hands back the SAME node instead of
    minting a fresh duplicate."""
    stated_names: list[tuple[str, str]] = [(given, surname)]
    stated_names.extend(split_full_name(alternate) for alternate in alternate_names)
    wanted: set[tuple[str, str]] = set()
    for name_given, name_surname in stated_names:
        if not name_given or not name_surname:
            continue
        name_key = person_identity_key(name_given, name_surname, variant_table)
        if name_key.is_matchable:
            wanted.add((name_key.given, name_key.surname))
    if not wanted:
        return None
    matches: list[Person] = []
    for spouse_id in graph.spouses_of(subject_id):
        spouse = graph.get_person(spouse_id)
        spouse_key = person_identity_key(
            spouse.primary_given, spouse.primary_surname, variant_table,
        )
        if (spouse_key.given, spouse_key.surname) in wanted:
            matches.append(spouse)
    if len(matches) != 1:
        return None
    if not (birth_year or birth_place):
        # A mention with no birth data of its own: the exactly-one-name match
        # is all the evidence there is, so it is only usable for a mention
        # whose own source row states the marriage without stating data (a
        # name-only remark). Every other call site keeps declining.
        return matches[0] if allow_data_less else None
    spouse = matches[0]
    if not _stated_birth_data_exactly_equal(spouse, birth_year, birth_place):
        return None
    return spouse


def _identity_suffix_for_recorded_spouse(
    graph: PersonGraph, spouse: Person,
) -> str | None:
    """The index suffix that reopens ``spouse`` through
    ``get_or_create_person``, or None for the unsuffixed default.

    A person without a matchable index key cannot be reopened by suffix;
    the caller must fall back to the ordinary resolution in that case (the
    ``None`` return is ambiguous only in that harmless way: default and
    unindexed both reopen nothing)."""
    index_key = graph.identity_index_key_for_person(spouse.id)
    return index_key[2] if index_key is not None else None


def _variant_parent_uncorroborated_reason(
    graph: PersonGraph,
    subject: Person,
    relative: Person,
    candidate: RelationCandidate,
    variant_table: VariantTable,
) -> str | None:
    """Why a VARIANT-matched register parent-cell candidate must be
    withheld, or None when the edge is corroborated (M050/S04).

    A parent cell states no birth data, so a cell that only reaches the
    subject through the variant table ("Christine" vs "Christiana") is a
    guess about which spelling the register wrote. T01 tagged every such
    couple instead of dropping it; this gate is where crawl decides. The
    edge is admitted only when something else in the graph already says
    the couple is real -- one of three corroboration channels:

    1. ``co_parent_name`` and the variant-matched parent are already
       recorded as spouses (the row's other parent is a recorded spouse of
       the subject), so the couple exists independently of this spelling;
    2. the row's child is already recorded as the variant parent's child
       (a positive parent-child edge from an earlier, unambiguous
       document) -- the child's own stated birth data agreed there;
    3. the row states the co-parent's birth data and it POSITIVELY agrees
       with the node that name already resolves to (the co-parent side is
       identified, not merely non-conflicting), so the row's family is the
       recorded one.

    Anything else is withheld with an INV-03 note on both endpoints and the
    ledger reason ``variant-parent-uncorroborated``: the child/parent nodes
    stay, the edge does not. A spelling variant whose couple the graph
    already records keeps attaching -- the reduction only removes the
    un-corroborated guesses."""
    if candidate.parent_match_mode != "variant":
        return None

    # (1) The row's other parent is already a recorded spouse of the
    # variant-matched parent. For a register_spouse candidate the relative
    # IS the co-parent; for a register_child candidate it is the row's
    # child, so the lookup is against the name, never the relative id.
    if candidate.co_parent_name:
        co_given, co_surname = split_full_name(candidate.co_parent_name)
        if co_given and co_surname and _recorded_spouse_matching_name(
            graph, subject.id, co_given, co_surname, variant_table,
        ) is not None:
            return None

    # (2) The row's child is already recorded under the variant parent.
    if candidate.relation_type == "parent-child" and "parent-child" in (
        graph.relation_types_between(subject.id, relative.id)
    ):
        return None

    # (3) The co-parent side is positively identified by agreeing birth
    # data. Only a node that ALREADY recorded the data can agree -- a node
    # this very candidate just minted records nothing yet, so a bare name
    # never corroborates itself.
    if candidate.relation_type == "spouse":
        stated_year, stated_place = _candidate_identity_birth_data(candidate)
        if _positive_birth_agreement(relative, stated_year, stated_place):
            return None

    return (
        "the parent cell only matches this person through a name-variant spelling "
        "and nothing else in the graph corroborates the couple (no recorded "
        "spouse pair, no recorded child edge, no agreeing birth data)"
    )


def _log_candidate_ledger(
    logger: logging.Logger,
    subject_id: str,
    relative_id: str,
    candidate: RelationCandidate,
    decision: str,
    reason: str,
    identity_source: str,
) -> None:
    """One structured candidate-ledger line at DEBUG (M050/S03).

    Person IDs and vocabulary only -- no names, no document text, no
    snippets: the ledger says which endpoint the engine chose and why, not
    what the source said (INV-05)."""
    logger.debug(
        "[candidate-ledger] subject=%s relative=%s pattern=%s relation=%s "
        "identity_source=%s decision=%s reason=%s",
        subject_id, relative_id, candidate.pattern_name, candidate.relation_type,
        identity_source, decision, reason,
    )


def _resolve_candidate_endpoint_identity(
    graph: PersonGraph,
    rel_given: str,
    rel_surname: str,
    variant_table: VariantTable,
    depth: int,
    candidate: RelationCandidate,
    relative: Person,
    routed_by_identity: bool,
) -> tuple[Person, str | None, str, str]:
    """Decide whether the resolved relative is the endpoint the record
    means (M050/S03), preferring a distinct identity over a wrong node.

    Returns ``(relative, withhold_reason, ledger_reason, identity_source)``.
    ``withhold_reason`` is None when the edge may be attached; otherwise it
    is an INV-03 note fragment and the caller keeps whichever Person node
    was resolved but builds no edge.

    Two ways the resolved node is not a usable endpoint:

    - Its recorded birth data conflicts with the candidate's own stated
      data (``_candidate_endpoint_conflict``). Retry with the candidate's
      positive identity signals in preference order -- its birth data
      through ``resolve_identity_suffix`` first, then its explicit
      register parent-pair ``identity_suffix`` as the fallback -- and
      accept a retried node only when it is a different identity AND
      agrees with the candidate.
    - The candidate states no birth data and carries no identity suffix, so
      the only possible route is the default identity, while split-off
      identities already exist under the name. Any choice would be a
      guess between real people, so the edge is withheld (INV-02).

    The ambiguity branch covers the parent/child relationship shapes this
    slice owns. A spouse candidate's identity is deliberately left to the
    spouse guards (M046/S01, the concurrent-window split, the
    third-spouse cap and S04's spouse endpoint work): the reviewed E1
    control pins a data-less spouse row attaching to the default identity
    (tests/test_review_verdict_regressions.py), so widening this guard to
    spouses would contradict a reviewed expectation this slice does not
    own.

    M050/S04 does NOT need a spouse-specific branch for the other half of
    the rule: the conflict branch above already runs for every relation
    type, so a ``family_sheet_spouse`` or ``family_sheet_grandparent_spouse``
    row whose own birth year/place conflicts with the default same-named
    node is split onto its own identity here (or withheld when no
    agreeing identity can be reached). The caller feeds this decision the
    candidate's OWN data first (``_candidate_identity_birth_data``), which
    is what makes the split key off the row rather than the record
    context. tests/test_parent_variant_corroboration.py pins both family
    sheet spouse shapes.

    ``routed_by_identity`` is True when the caller already applied a
    positive identity signal (the candidate's suffix, or the sibling
    collision re-resolution) -- such a route is never ambiguous."""
    identity_source = candidate.identity_source or (
        "birth-data" if (candidate.birth_year or candidate.birth_place) else "none"
    )
    ledger_reason = LEDGER_REASON_IDENTITY_SUFFIX if routed_by_identity else LEDGER_REASON_DEFAULT
    conflict = _candidate_endpoint_conflict(candidate, relative)
    if conflict is not None:
        retry_suffixes: list[str | None] = []
        if candidate.birth_year or candidate.birth_place:
            retry_suffixes.append(graph.resolve_identity_suffix(
                rel_given, rel_surname, variant_table,
                candidate.birth_year, candidate.birth_place,
            ))
        if candidate.identity_suffix:
            retry_suffixes.append(candidate.identity_suffix)
        for retry_suffix in retry_suffixes:
            retried = graph.get_or_create_person(
                rel_given, rel_surname, variant_table, depth + 1,
                identity_suffix=retry_suffix,
            )
            if (
                retried.id != relative.id
                and _candidate_endpoint_conflict(candidate, retried) is None
            ):
                relative = retried
                conflict = None
                ledger_reason = LEDGER_REASON_CONFLICT_RESOLVED
                break
        if conflict is not None:
            # Neither the birth-data retry nor the explicit suffix landed on
            # an agreeing identity: name the refusal as an unresolved
            # endpoint conflict, not as a successful identity route.
            ledger_reason = LEDGER_REASON_CONFLICT_UNRESOLVED
    if (
        conflict is None
        and candidate.relation_type in ("sibling", "parent-child")
        and not routed_by_identity
        and not (candidate.birth_year or candidate.birth_place)
        and not candidate.identity_suffix
        and graph.identity_variants(rel_given, rel_surname, variant_table)
    ):
        conflict = (
            "more than one same-named identity is recorded and this mention states "
            "no birth data or register parent pair to choose between them"
        )
        ledger_reason = LEDGER_REASON_AMBIGUOUS_IDENTITY
    return relative, conflict, ledger_reason, identity_source


def _resolve_named_person(
    graph: PersonGraph,
    full_name: str | None,
    birth_year: str | None,
    birth_place: str | None,
    variant_table: VariantTable,
    depth: int,
    *,
    subject_id: str | None = None,
) -> Person | None:
    """Resolve a stated full name + its own birth data to a Person through
    the same resolve_identity_suffix/get_or_create seam every other fact
    side uses. None when the name is unusable (both parts are required).

    Used for the record's OWN co-parent (M042/S04 parent pair): resolving
    it with its stated data is what keeps the pair from collapsing onto a
    same-named default different from the one the record means.

    M070/S04: when the caller names the document's subject (``subject_id``),
    a mention that names the subject's already-recorded spouse is reconciled
    to that spouse before any resolution, so a second source spelling cannot
    mint a duplicate wife node."""
    if not full_name:
        return None
    given, surname = split_full_name(full_name)
    if not given or not surname:
        return None
    if subject_id is not None:
        recorded_spouse = _recorded_agreeing_spouse(
            graph, subject_id, given, surname, birth_year, birth_place,
            variant_table,
        )
        if recorded_spouse is not None:
            return recorded_spouse
    return graph.get_or_create_person(
        given, surname, variant_table, depth + 1,
        identity_suffix=graph.resolve_identity_suffix(
            given, surname, variant_table, birth_year, birth_place,
        ),
    )


def _canonical_name_key(
    full_name: str | None, variant_table: VariantTable,
) -> tuple[str, str] | None:
    """The variant-folded (given, surname) identity key a stated full name
    denotes, or None when the name is unusable (M050/S04 T04).

    Folding is the machinery's own ``person_identity_key`` (INV-02: no edit
    distance, no new comparison): two register cells that differ only by a
    curated spelling variant (Rosine/Rosina, Steynmark/Steinmark) share one
    key, while a genuinely different surname stays distinct."""
    if not full_name:
        return None
    given, surname = split_full_name(full_name)
    if not given or not surname:
        return None
    key = person_identity_key(given, surname, variant_table)
    if not key.is_matchable:
        return None
    return key.given, key.surname


def _person_identity_key(person: Person, variant_table: VariantTable) -> tuple[str, str]:
    """The variant-folded identity key of an already-recorded Person."""
    key = person_identity_key(person.primary_given, person.primary_surname, variant_table)
    return key.given, key.surname


# M088/S01 (FR-03): the conservative per-person bound on how many alternate
# surnames a single searched person may derive as terminal direct search
# subjects. One is enough for the primary two-surname case (a woman recorded
# under both her maiden and married name) and for the two-direction
# acceptance in S02; a larger bound multiplies the `geb.`/`verh.` harvest's
# fan-out (the S01 high risk) without a measured need. Raise only with
# measured justification.
MAX_ALTERNATE_SURNAME_SUBJECTS_PER_PERSON = 1


def derive_alternate_surname_subjects(
    person: Person, variant_table: VariantTable,
) -> list[tuple[str, str]]:
    """Derive a searched person's alternate-surname terminal subjects.

    ``Person.surnames`` is populated by extraction's ``geb.``/``verh.``
    ``self_alias`` harvest and merged in ``process_search_hit``; a surname
    in that set that is NOT the person's own primary surname is an
    alternate convention (a maiden name recorded beside a married name, or
    the reverse) and is a searchable signal for the same person. This pure
    function turns it into bounded, deduped ``(given, alternate_surname)``
    pairs; the crawl (T03) enqueues each at ``max_tree_search_depth``.

    Deterministic by construction: the set is iterated ``sorted`` and the
    output is capped at ``MAX_ALTERNATE_SURNAME_SUBJECTS_PER_PERSON``, so
    the byte-identical rollback test can compare ordered sequences.

    Skips, each exact-string only (INV-02 -- no edit distance, no fuzzy
    comparison anywhere):

    * a derived key missing either name part (D-08: a one-part name can
      neither resolve nor be searched). A person with an empty
      ``primary_given`` therefore yields ``[]`` -- every derived key is
      non-matchable.
    * a surname whose canonical (variant-folded) form equals the canonical
      form of the person's own primary surname: a spelling variant of the
      person's own name is not an alternate convention, and searching it
      would duplicate the primary search.
    * a canonical surname already emitted: two spellings of one alternate
      surname yield exactly one subject.

    The raw source spelling is emitted (``(primary_given, surname)``), not
    the canonical form -- the search phrase uses the spelling the record
    states, while identity/dedup compares canonically.
    """
    given = person.primary_given
    primary_canonical_surname = person_identity_key(
        given, person.primary_surname, variant_table,
    ).surname
    emitted_canonical_surnames: set[str] = set()
    subjects: list[tuple[str, str]] = []
    for surname in sorted(person.surnames):
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            # D-08: a key missing either part can be neither re-resolved nor
            # searched by name (an empty primary_given lands here too).
            continue
        if key.surname == primary_canonical_surname:
            # A spelling variant of the person's own surname is not an
            # alternate convention; the primary search already covers it.
            continue
        if key.surname in emitted_canonical_surnames:
            # Two spellings of one alternate surname are one subject.
            continue
        emitted_canonical_surnames.add(key.surname)
        subjects.append((given, surname))
        if len(subjects) >= MAX_ALTERNATE_SURNAME_SUBJECTS_PER_PERSON:
            break
    return subjects
