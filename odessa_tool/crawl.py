"""BFS orchestrator: search a person, extract relatives, recurse."""

from __future__ import annotations

import json
import logging
import re
import weakref
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import presence, sanity
from .candidate_facts import CandidateStore
from .config import CrawlConfig
from .extraction import (
    MarriageFact, ParentChildFact, extract_relatives, split_full_name,
)
from .graph import (
    MAX_DISTINCT_SPOUSES,
    MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS,
    PersonGraph,
    _birth_death_lifespan_allows,
    _describe_conflict,
    _symmetric_endpoint_order,
    build_parent_statement,
    build_relationship,
)
from .http_client import PoliteSession, RequestBudgetExceeded
from .kinship import (
    Kinship,
    blood_scope_counts,
    blood_scope_ids,
    kinship_dot_member_ids,
    kinship_of,
    write_kinship_csv,
    write_kinship_dot,
)
from .models import (
    Evidence,
    FactSource,
    Person,
    RelationCandidate,
    Relationship,
    SearchHit,
    reset_statement_write_counts,
    statement_write_counts,
)
from .normalization import (
    PersonKey,
    VariantTable,
    load_variant_table,
    normalize_display_casing,
    normalize_name,
    normalize_place,
    person_identity_key,
)
from .review_verdicts import VerdictStore, store_path_for_index
from .search_order import TIER_ORDER, SearchQueue
from .site import discover_form, fetch_document, search_all_categories
from .tui import CrawlState, Phase

# The PersonFact fields that can carry provenance (R016) -- the same
# vocabulary extraction.py's per-field evidence dict is keyed by.
# ``death_context`` joins them (M045/S01) so a war-death reading cites the
# verbatim remark in the same per-field provenance as the dated facts;
# ``emigration_destination`` (M062/S01) does the same for a children-row
# migration remark, citing the verbatim row.
_FACT_EVIDENCE_FIELDS = (
    "birth_year", "birth_place", "death_year", "death_place", "sex", "death_context",
    "emigration_destination", "emigration_year",
)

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

# Couple-first register mother-cell vocabulary (M050/S04 T04). A register
# father cell states his child's mother independently on every row, so the
# same child can name the wife, her maiden-name spelling, another surname,
# or the father's own mother. These reason codes name why a withheld mother
# edge was withheld -- DEBUG ledger vocabulary only, never exported.
MOTHER_WITHHOLD_GRANDMOTHER = "grandmother-as-mother"
MOTHER_WITHHOLD_IMPOSSIBLE = "mother-cell-childbearing-impossible"
MOTHER_WITHHOLD_UNRECONCILED = "mother-cell-unreconciled"

# M097/S01 (R188): the ambiguous parent-spouse withhold vocabulary. A parent
# or spouse cell that states no birth data of its own resolves to a recorded
# identity by shared name alone; when the row's own stated child data
# contradicts that identity's recorded birth/death data, the cell names some
# other person. One name-free ledger line per withheld edge carries this
# reason code plus the two person ids (INV-05: never a name, place or
# document text).
PARENT_SPOUSE_WITHHOLD_CONTRADICTED = "name-only-cell-contradicted-by-row"

# M097/S03 (R190): the atomic per-row fact attribution vocabulary. When
# several same-named rows resolve onto one identity, a parent-child row that
# states NO birth data for the child while the identity is dated by a
# DIFFERENT row cannot prove its parents belong to the same person -- and a
# name-only parent cell can only resolve to a same-named stranger or mint a
# fresh one. The row's parent edge is therefore refused. One name-free DEBUG
# ledger line per refused edge carries this reason code plus the two person
# ids (INV-05: never a name, place or document text).
ATOMIC_ROW_WITHHOLD_MIXED_ROW = "birth-date-and-parents-from-different-rows"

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


def _stated_parent_pair_parts(
    pcf: ParentChildFact,
) -> tuple[tuple[str, str], ...]:
    """The two parent cells ONE register row states, as name parts
    (M097/S04, R191).

    A register row names the child's father and mother in independent cells;
    each emitted ``ParentChildFact`` carries its own side as ``parent_name``
    and the opposite cell as ``co_parent_name``, so both facts of one row
    yield the same pair however the cells are ordered. That symmetry is the
    whole point: the parent-pair+birth key the two volumes of one register
    share is built from these parts, and both sides of the row must build the
    identical key (exactly the reason M091/S03 made the parent STATEMENT pair
    symmetric for the parent-conflict split).

    A partially-named cell contributes nothing -- the key needs two full
    names, and half a name is absence of evidence, never a pair (INV-02).
    """
    parts: list[tuple[str, str]] = []
    for cell in (pcf.parent_name, pcf.co_parent_name):
        if not cell:
            continue
        given, surname = split_full_name(cell)
        if given and surname:
            parts.append((given, surname))
    return tuple(parts)


def _document_child_parent_pair(
    names: set[tuple[str, str]] | None,
) -> tuple[tuple[str, str], ...]:
    """The document's stated parent pair for one child name, or ``()``.
    (M097/S04, R191)

    ``names`` is the deduped set of parent name parts this document states
    for the child name (see ``process_search_hit``'s
    ``document_child_parent_names``). Exactly two distinct parents is the
    record's couple and becomes the register-variant key's parent pair;
    zero, or more than two (several same-named children of different
    couples in one document), is not a pair, so the mention keeps the
    historic identity routing -- absence and ambiguity never merge
    anything (INV-02)."""
    if not names or len(names) != 2:
        return ()
    return tuple(name for name in names if name is not None)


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



def _complete_register_parent_pairs(
    graph: PersonGraph,
    variant_table: VariantTable,
    logger: logging.Logger,
    *,
    residual_same_statement_merge: bool = True,
    day_level_birth_tolerance: bool = True,
    same_content_duplicate_merge: bool = True,
) -> int:
    """Post-crawl: record the OTHER parent of a register row, when the row
    states one and the graph already corroborates the couple.

    A columnar register row names both parents of the child in its name cell.
    Reading that row as ONE parent (the crawl subject) stores the
    subject->child edge and the parent-couple spouse edge, but the other
    parent's edge normally waits for that person's own visit -- and that
    visit is often out of the crawl's reach: the other parent is discovered
    BY a collateral subject, one hop past the ``search_discovered_parents``
    relaxation. The graph then holds a childless couple beside a
    single-parent family, and the export renders one family as two FAM
    records (the reported bug).

    This runs after the queue is drained, deliberately: adding the edge
    during the walk changes ``lineage()`` and therefore the hop gate and the
    phase-2 sweep, which alters WHICH people are searched and can re-route
    unrelated identities. A post-crawl correction cannot touch the walk.

    Completion is positive-evidence only (INV-02): the row's other parent
    cell (persisted on the source edge's ``Evidence.co_parent_name``) must
    name exactly ONE already-recorded spouse of the visited parent -- the
    couple this same row states -- so no node is minted and no identity is
    guessed. A cell that matches no recorded spouse (or matches more than
    one), an already-recorded edge, and an edge the ordinary
    sanity/structural gates reject all leave the graph unchanged; a rejected
    edge keeps both people with an INV-03 note, like every other edge.

    M094/S02 T03: the completion can be the missing half of an identity
    question rather than only a family question. A death-register child
    identity whose mother cell was withheld as the grandmother states the
    father cell alone, so the consistency pass's duplicate predicate refuses
    the birth-only identity beside it (one side is missing a parent cell) --
    and the completion then records exactly that cell from the family's own
    recorded mother. The pair is evidence-equal only now, i.e. after the
    consistency pass has returned, so this function re-asks the same
    conservative duplicate predicate over exactly the completed children
    (``PersonGraph.merge_duplicate_identities_for``). Without it the infant
    exports twice: the birth-only node plus the birth+death node the fold
    could not consume.

    Returns the number of edges recorded."""
    additions: list[Relationship] = []
    for rel in list(graph.relationships()):
        if rel.type != "parent-child":
            continue
        co_parent_name = rel.evidence.co_parent_name
        if not co_parent_name:
            continue
        co_given, co_surname = split_full_name(co_parent_name)
        if not (co_given and co_surname):
            continue
        subject = graph.get_person(rel.person_a)
        child = graph.get_person(rel.person_b)
        co_parent = _recorded_agreeing_spouse(
            graph, subject.id, co_given, co_surname, None, None,
            variant_table, allow_data_less=True,
        )
        if co_parent is None or co_parent.id in (subject.id, child.id):
            continue
        if "parent-child" in graph.relation_types_between(co_parent.id, child.id):
            continue
        candidate = Relationship(
            type="parent-child",
            person_a=co_parent.id,
            person_b=child.id,
            confidence=rel.confidence,
            evidence=Evidence(
                document_url=rel.evidence.document_url,
                search_name=co_parent.display_name(),
                category=rel.evidence.category,
                snippet_text=rel.evidence.snippet_text,
                pattern_name=rel.evidence.pattern_name,
                note=rel.evidence.note,
            ),
        )
        violation = sanity.check_parent_child(co_parent, child)
        if violation is None:
            structural_reason = graph.check_structural_integrity(
                co_parent.id, child.id, "parent-child",
            )
            if structural_reason:
                violation = sanity.SanityViolation(structural_reason)
        if violation is not None:
            logger.warning(
                "Not linking %s as parent of %s (register parent pair): %s",
                co_parent.display_name(), child.display_name(), violation.reason,
            )
            graph.merge_person_attrs(
                child.id,
                notes=[
                    f"Not linked as parent-child to {co_parent.display_name()}: "
                    f"{violation.reason} (pattern {rel.evidence.pattern_name}, "
                    f"source {rel.evidence.document_url})"
                ],
            )
            continue
        additions.append(candidate)
    for rel in additions:
        graph.add_relationship(rel)
        logger.debug(
            "[register-parent-pair] completed=%s child=%s",
            rel.person_a, rel.person_b,
        )
    if additions:
        merged = graph.merge_duplicate_identities_for(
            variant_table,
            {rel.person_b for rel in additions},
            logger,
            residual_same_statement_merge=residual_same_statement_merge,
            day_level_birth_tolerance=day_level_birth_tolerance,
            same_content_duplicate_merge=same_content_duplicate_merge,
        )
        if merged:
            logger.info(
                "Register parent-pair completion merged %d duplicate "
                "identity(ies) (see [family-consistency] ledger).",
                len(merged),
            )
    return len(additions)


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


def _subject_row_relative_anchor(
    person: Person,
    subject_fact_person: Person | None,
    subject_fact_states_own_birth_data: bool,
) -> Person | None:
    """The identity a document's relatives anchor at when its subject row
    resolved somewhere other than the visited node (M060/S03).

    The BFS queue stores only (given, surname), so ``person`` -- the node
    popped for this visit -- is the DEFAULT identity under the name. When
    the document's own subject row states its OWN birth data and the facts
    loop routed that fact to a different same-named identity (an already
    existing exact-suffix identity, or one this same fact's conflict minted),
    that identity is what the document describes: its relatives follow the
    fact, not the default the crawl happened to visit.

    Returns the anchor to use, or ``None`` to keep the visited node (a
    data-less subject row -- the reviewed E1 control -- or a row whose fact
    resolved back to the same node). Own-row data only: the D074
    record-context fallback states nothing about which identity this
    document is about, so it never re-anchors."""
    if not subject_fact_states_own_birth_data or subject_fact_person is None:
        return None
    if subject_fact_person.id == person.id:
        return None
    return subject_fact_person


# ---------------------------------------------------------------------------
# The record's own stated family for one row (M060/S05)
# ---------------------------------------------------------------------------
#
# The 1888 split identity is minted from the row that states its own birth
# year: the record states a family for that row -- a spouse and children, or
# the row's own parent pair -- that the 1882 default identity does not have.
# The evidence must be ROW-SCOPED. A compilation document (the 1.2 MB family
# group sheet volumes) repeats one name across dozens of unrelated sheets, so
# collecting members by name+year over the whole document is how one row
# collects thirteen spouses. The parsers already carry the row's own
# provenance: a parent-child fact's ``evidence_snippet`` is the block (family
# sheet) or the raw row line (register) the fact came from, and every person
# fact's per-field evidence is a substring of that same block/line. A fact
# belongs to the row when the row's own stated line is inside the fact's
# snippet -- no name sweep, no year sweep, just the record's own geometry.


def _row_stated_family_blocks(parent_child_facts):
    """The document's parent-child facts grouped by the record they came
    from, in document order -- one entry per family-sheet block or register
    row. Built once per visit and reused for every row that needs its own
    family, so the grouping cost is paid once, never per candidate row."""
    blocks: dict[str, list] = {}
    for pcf in parent_child_facts:
        blocks.setdefault(pcf.evidence_snippet, []).append(pcf)
    return list(blocks.values())


def _row_stated_family_members(
    blocks,
    person_fact,
    fact_given: str,
    fact_surname: str,
    variant_table: VariantTable,
) -> list[tuple[str, str]]:
    """The family the SAME record states for this row -- the family the row
    FORMS: its own stated pair (the row plus its co-parent) and the children
    the record places under exactly that pair.

    Pair-scoped, never block- or document-wide: a family-sheet block or a
    register compilation can carry several households and the row's
    grandparent rows, and collecting every name the block mentions is how one
    row collects a dozen spouses. The row's own stated pair is the unit; when
    the record states more than one co-parent for the row (a fused
    multi-family block), nothing is returned -- an ambiguous family is not
    evidence.

    Deliberately NOT the family the row was BORN into: that parent pair is
    already the evidence of ``resolve_child_identity_suffix_for_parent_conflict``
    (one signal, one home), and deciding it here too minted identities for
    every register child row whose parent cells merely spelled a recorded
    parent differently.

    Members are returned as the record spells them; the graph canonicalizes
    them through its own identity vocabulary. The row itself is never a
    member of its own family.
    """
    row_lines = [value for value in (person_fact.evidence or {}).values() if value]
    if not row_lines:
        return []
    row_key = person_identity_key(fact_given, fact_surname, variant_table)
    if not row_key.is_matchable:
        return []
    row_identity = (row_key.given, row_key.surname)

    def name_identity(raw_name: str | None) -> tuple[str, str] | None:
        if not raw_name:
            return None
        given, surname = split_full_name(raw_name)
        if not (given and surname):
            return None
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        return (key.given, key.surname)

    couple_pairs: set[tuple[tuple[str, str], tuple[str, str]]] = set()
    for record_facts in blocks:
        snippet = record_facts[0].evidence_snippet
        if not any(line in snippet for line in row_lines):
            continue
        for pcf in record_facts:
            parent_key = name_identity(pcf.parent_name)
            co_parent_key = name_identity(pcf.co_parent_name)
            child_key = name_identity(pcf.child_name)
            if row_identity in (parent_key, co_parent_key):
                # The OTHER parent of the pair (the row is one side of it).
                other_parent = parent_key if row_identity == co_parent_key else co_parent_key
                if other_parent is not None and child_key is not None:
                    couple_pairs.add((other_parent, child_key))

    if not couple_pairs:
        return []
    co_parents = {co_parent for co_parent, _child in couple_pairs}
    if len(co_parents) != 1:
        return []
    return [next(iter(co_parents)), *sorted({child for _co, child in couple_pairs})]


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
            # resolution for this cell (the cell states no birth data of its
            # own). When the row's stated child birth year contradicts the
            # recorded wife's birth/death data, the cell names someone else;
            # withhold the reading with the wife as the note's anchor instead
            # of handing her the child.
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
    above: a generation-correcting row that is actually correcting an earlier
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

    Deliberately narrow, absence of evidence is not a contradiction: a cell
    that states its own birth data is a data-backed resolution (the ordinary
    gates own it), and a row that states no child birth year has nothing to
    contradict. The guard's field rollback
    (``graph.ambiguous_parent_spouse_guard``) makes the predicate always
    return None, restoring the pre-M097 linking exactly."""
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

    Deliberately narrow, absence of evidence is never a refusal: a row that
    states the child's own birth data is atomic by itself (the ordinary gates
    own it); a data-backed parent cell is the corroborated path, never a
    bare-name guess; an identity no row dated (no birth provenance) has no
    date to mix; and a row carrying no comparable row text is an honest gap.
    The guard's field rollback (``graph.atomic_row_attribution``) makes the
    predicate always return None, restoring the pre-M097 linking exactly."""
    if not graph.atomic_row_attribution:
        return None
    if pcf.child_birth_year or pcf.child_birth_place:
        # The row states the child's own birth data: the date and the
        # parents both come from this row, so the attribution is atomic.
        return None
    if pcf.parent_birth_year or pcf.parent_birth_place:
        # A parent cell with its own birth data is the ordinary,
        # corroborated resolution -- never a bare-name guess.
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


def _hop_gate_allows(
    config: CrawlConfig,
    graph: PersonGraph,
    person_id: str,
    depth: int,
    *,
    parent_cell_discovered: bool = False,
) -> bool:
    """The tree-search-depth hop gate for enqueuing ``person_id``, discovered
    at ``depth``, for its own search.

    Under ancestors-first (M027/S01) the ancestor (up) climb is bounded by
    ``within_generation_limit`` (max_generations) rather than the tighter
    ``max_tree_search_depth`` hop gate, so phase 1 can reach the oldest
    ancestors; every other person -- descendants, collateral, and every
    person under direct-first/bfs -- keeps the hop gate unchanged.

    M027/S02 phase 2 adds one more relaxation: once the ancestor-anchored
    downward sweep is active, a descendant of the collected direct-ancestor
    set passes the hop gate regardless of depth (the sweep is budget-bounded,
    not depth-bounded).  Inactive under direct-first/bfs, so their gates are
    untouched.

    R089 (M042/S06) adds a second, explicit discovery-class relaxation:
    a person named ONLY by a parent cell (a family-sheet
    ``father:``/``mother:`` grandparent row or a register Father/Mother
    column) may be searched up to ``config.search_discovered_parents`` hop
    levels beyond the normal gate. It is not a general hop-budget increase
    -- only the caller that enqueues the parent side of a
    ``ParentChildFact`` with ``parent_cell_only`` set passes
    ``parent_cell_discovered=True`` -- and the ordinary
    ``_generation_gate_allows`` bound is still required by the caller. With
    ``search_discovered_parents`` <= 0 the pre-M042/S06 gate is restored
    exactly.

    ``config`` is never None here: this is only reached through the
    ``queue is not None`` arm of an enqueue gate, which already guards
    the offline replay path (where ``config=None`` and no BFS growth
    happens).
    """
    if (
        config.search_strategy == "ancestors-first"
        and graph.lineage(person_id) == "ancestor"
    ):
        return True
    if graph.is_phase2_descendant(person_id):
        return True
    if parent_cell_discovered:
        # A non-positive value is the pre-M042/S06 rollback: fall through to
        # the ordinary hop gate instead of letting a negative value tighten
        # it below baseline.
        if config.search_discovered_parents > 0:
            return depth + 1 <= (
                config.max_tree_search_depth + config.search_discovered_parents
            )
    return depth + 1 <= config.max_tree_search_depth


def _generation_gate_allows(
    graph: PersonGraph,
    person_id: str,
    max_generations: int,
) -> bool:
    """The generation cap for enqueuing ``person_id``.

    M027/S02 phase 2: the ancestor-anchored downward sweep carries no
    generation cap -- a descendant of the collected direct-ancestor set is
    searched however deep the leaves run, bounded only by the request
    budget (INV-04).  Every other person -- including all of phase 1 and
    every person under direct-first/bfs -- keeps the ordinary
    ``within_generation_limit`` bound unchanged (``is_phase2_descendant``
    is False when phase 2 is inactive).
    """
    if graph.is_phase2_descendant(person_id):
        return True
    return graph.within_generation_limit(person_id, max_generations)


def _identity_gate_allows(key: PersonKey) -> bool:
    """D-08/M071-S05: the enqueue gate for a NAME-KEYED queue entry.

    A queue entry is a ``(given, surname, depth)`` name tuple whose only
    jobs are to re-resolve that person at pop time (SearchQueue's resolver)
    and to run that person's own name search.  A key missing either name
    part can do neither:

    * it never enters the identity name index (D-08), so the pop resolves
      nothing and calls ``get_or_create_person`` with the bare name, which
      MINTS a fresh placeholder Person -- birth-data-less, edge-less and
      unanchored -- instead of reusing the anchored identity the source row
      already produced (T01's ``_identity_anchor_index``).  That bare node
      reaches ``graph.people()`` exports as a duplicate "Unknown Surname"
      row, and the seeded descendant search runs under the bare name.
    * ``site.search_all_categories`` folds the tuple into the phrase search
      as ``"<given> <surname>"`` / ``"<surname> <given>"``; with either part
      empty both collapse to the remaining part alone, a surname-only (or
      given-only) phrase that cannot identify the person.

    So such a person is recorded from its source row and keeps its node and
    (with T01's anchor) its parent edges -- INV-03 keeps the person -- but is
    never enqueued for its own search.  That matches what direct-first and
    bfs already decline at the hop gate, and it leaves every NAMED
    descendant's eligibility expansion untouched.  Apply this at every
    name-keyed enqueue site; the relatives and sibling-clique loops already
    require both name parts before they get here, so it is a no-op there.
    """
    return key.is_matchable


def _seed_phase2_descendants(
    graph: PersonGraph,
    queue: SearchQueue,
    variant_table: VariantTable,
    visited_identities: set[tuple[str, str]],
) -> tuple[int, int]:
    """M027/S02: after ``activate_phase2``, seed the queue with every
    descendant of the collected direct-ancestor set that has not been
    visited yet, in a deterministic top-down order (generation descending
    -- the root's generation first, then children, then grandchildren).

    This makes the downward sweep enumerate the whole descendant scope
    even when the phase-1 hop gate never enqueued the deeper descendants
    (e.g. ``max_tree_search_depth`` = 0).  A descendant already sitting in
    the queue from phase 1 is re-seeded as a duplicate entry; the pop-time
    visited gate discards it, so the duplicate is harmless.

    M071/S05/T03: a descendant whose canonical filed key is non-matchable
    (D-08 -- a partially-named, anchored placeholder row) is NOT seeded.
    Its name tuple neither resolves at pop nor forms a searchable phrase (see
    ``_identity_gate_allows``), and before this gate the sweep minted a
    fresh bare placeholder person per such filed name.  Returning the two
    counts lets the phase transition log the sweep's shape in one line.

    Returns ``(seeded, skipped_non_matchable)``.
    """
    seeds: list[tuple[tuple[int, int], int, str, tuple[str, str, int]]] = []
    skipped_non_matchable = 0
    for person in graph.people():
        if not graph.is_phase2_descendant(person.id):
            continue
        key = person_identity_key(
            person.primary_given, person.primary_surname, variant_table,
        )
        if not _identity_gate_allows(key):
            skipped_non_matchable += 1
            continue
        identity = (key.given, key.surname)
        if identity in visited_identities:
            continue
        generation = graph.generation(person.id)
        # Sort by generation DESCENDING (0 -> -1 -> -2, i.e. the root's
        # generation first, then children, then grandchildren) so the
        # downward sweep walks from the ancestors toward the leaves.  A
        # generation-less node sorts last (defensive; a descendant always
        # has a generation, since it is pcg-reachable from the root).
        seeds.append((
            (1, 0) if generation is None else (0, -generation),
            person.depth_discovered,
            person.id,
            (person.primary_given, person.primary_surname, person.depth_discovered),
        ))
    seeds.sort()
    for _, _, _, entry in seeds:
        queue.append(entry)
    return len(seeds), skipped_non_matchable


# M060/S02 provenance guard: the column gutter of a register/family-sheet
# source line. A leading ``Surname, Given`` name cell is the text before the
# first run of two or more spaces (the parsers' own ``_split_fields``
# boundary), so a comma appearing later in the line -- a death remark, a
# listed spouse -- can never be mistaken for the name cell's comma.
_CELL_GUTTER_RE = re.compile(r"\s{2,}")
_LEADING_NAME_CELL_RE = re.compile(r"^([^,]+),\s*([^,]+)$")

# M063/S02 (finding 1, counter 14): the separator set a children-list row
# uses between its cells. Mirrors ``scripts/report_identity_defects.py``'s
# ``_CHILD_LIST_SEPARATOR_RE`` verbatim -- the S01 census is the measuring
# instrument, so the guard must recognise exactly the rows it counts.
_CHILD_LIST_SEPARATOR_RE = re.compile(r"[,;\n]+")


def _leading_name_cell_identity(
    raw_line: str, variant_table: VariantTable,
) -> tuple[str, str] | None:
    """The canonical identity of the person a source row's LEADING
    ``Surname, Given`` cell names, or None when the line carries no such
    cell (M060/S02).

    Deliberately narrow, because the guard it feeds must never withhold a
    legitimate fact: the cell is the text before the first column gutter, it
    must hold no label colon and no digit (a labeled family-sheet row such
    as ``husband:   Brenner   Friedrich  1 Mar 1850`` therefore never
    qualifies), and the part before the comma must be ONE token. A row whose
    leading cell is a bare given name (a children-list line) or a year
    column has no parseable name cell and the guard simply does not run --
    absence is honest, never a guess.
    """
    line = (raw_line or "").strip()
    if not line:
        return None
    cell = _CELL_GUTTER_RE.split(line, maxsplit=1)[0].strip()
    if not cell or ":" in cell or any(character.isdigit() for character in cell):
        return None
    match = _LEADING_NAME_CELL_RE.match(cell)
    if match is None:
        return None
    surname = match.group(1).strip()
    given = match.group(2).strip()
    if not surname or not given or len(surname.split()) != 1:
        return None
    key = person_identity_key(given, surname, variant_table)
    if not key.is_matchable:
        return None
    return (key.given, key.surname)


def _looks_like_name_token(token: str) -> bool:
    """True when a cell begins with a word that can be a personal name.

    Mirrors ``scripts/report_identity_defects.py``'s helper of the same
    name (M063/S01 boundary contract): the first word must be letters (plus
    the hyphen or apostrophe a name carries), at least two characters, with
    no digit -- so a date, a film number or a ``keyword:`` label is not a
    name. Only the first word is inspected: a name cell may carry a trailing
    date and place. Names are never rendered, only classified.
    """
    words = token.strip().split()
    if not words:
        return False
    first = words[0]
    if len(first) < 2 or any(character.isdigit() for character in first):
        return False
    return all(character.isalpha() or character in "-'" for character in first)


def _is_bare_child_list_evidence(evidence: str) -> bool:
    """True only for a bare child-list row: an empty surname cell followed
    by two or more name-like tokens (sibling context) -- M063/S02.

    The empty surname cell is a leading comma: the row's first column is
    blank, so the text starts with the separator. Deliberately the same
    predicate as ``scripts/report_identity_defects.py``'s detector of the
    same name, because the S01 census (counter 14) counts exactly these
    rows and this guard must withhold exactly what it counts. A single name
    after the comma is one child, not a sibling list, and is excluded; a
    block snippet or a labelled row does not start with a comma and is
    excluded too. Deterministic and name-free.
    """
    text = (evidence or "").strip()
    if not text.startswith(","):
        return False
    segments = [
        segment
        for segment in _CHILD_LIST_SEPARATOR_RE.split(text[1:])
        if segment.strip()
    ]
    return sum(1 for segment in segments if _looks_like_name_token(segment)) >= 2


def _fact_row_is_bare_child_list(fact) -> bool:
    """True when any vital field this fact supplies cites a bare child-list
    row as its evidence (M063/S02).

    The per-field evidence dict is the only place the row text survives, so
    the check walks exactly the ``_FACT_EVIDENCE_FIELDS`` the fact supplies
    and asks the detector above about each cited row. An empty or unparseable
    row is honest silence and never qualifies (INV-03: a failed check rejects
    the fact, never the person).
    """
    for field_name in _FACT_EVIDENCE_FIELDS:
        if not getattr(fact, field_name, None):
            continue
        if _is_bare_child_list_evidence(fact.evidence.get(field_name, "")):
            return True
    return False


def _fact_lands_on_recorded_spouse_identity(
    graph: PersonGraph, person_id: str, document_url: str,
) -> bool:
    """True when ``person_id`` already holds a spouse edge recorded from a
    DIFFERENT document than ``document_url`` (M063/S02).

    Structural only: the edge's own ``evidence.document_url`` is compared by
    exact string, never a name. A blank recorded URL differs from a non-blank
    one, so a foreign row can never masquerade as the same source.
    """
    for rel in graph.relationships():
        if rel.type != "spouse":
            continue
        if person_id not in (rel.person_a, rel.person_b):
            continue
        if rel.evidence.document_url != document_url:
            return True
    return False


def _fact_source_names_another_person(
    fact, fact_given: str, fact_surname: str, variant_table: VariantTable,
) -> list[str]:
    """The fact's provable fields withheld because its own source row names
    a different person; empty when the provenance agrees (M060/S02).

    INV-02/INV-03 provenance guard: extraction decides WHO a row is about
    from the row's own parsing, but a fact can only be trusted to describe
    its subject when the row it cites actually names that subject. When the
    fact is the row's own mention (``row_name_is_fact_subject``) and one of
    its per-field evidence lines begins with a parseable ``Surname, Given``
    cell whose canonical identity differs from the fact's, every vital field
    the fact supplies comes from a row about somebody else -- so they are
    withheld (the person node stays, with a note) rather than merged.

    Parent-cell facts are skipped by the flag: their evidence row is the
    child's row by design. Facts built without provenance, partially-named
    facts, and rows whose leading cell does not parse are all skipped too --
    the guard can only act on a stated, comparable name, never on silence
    (the same rule ``_birth_data_positively_agrees`` applies to birth data).
    """
    if not getattr(fact, "row_name_is_fact_subject", False):
        return []
    fact_key = person_identity_key(fact_given, fact_surname, variant_table)
    if not fact_key.is_matchable:
        return []
    own = (fact_key.given, fact_key.surname)
    for field_name in _FACT_EVIDENCE_FIELDS:
        row_identity = _leading_name_cell_identity(
            fact.evidence.get(field_name, ""), variant_table,
        )
        if row_identity is None or row_identity == own:
            continue
        return [
            name for name in _FACT_EVIDENCE_FIELDS
            if getattr(fact, name, None)
        ]
    return []


# Death-row attribution guard vocabulary (M094/S01 T02). DEBUG ledger
# only, never exported: the ledger says which two ids the engine chose and
# why, never a name, place or document text (INV-05's review discipline).
DEATH_ACTION_ROUTE = "route-death"
DEATH_ACTION_WITHHOLD = "withhold-death"
DEATH_ACTION_KEEP = "keep-death"
DEATH_REASON_ROUTE = "origin-matches-other-identity"
DEATH_REASON_NO_CORROBORATION = "no-corroboration"
DEATH_REASON_SAME_YEAR_INFANT_FOLD = "same-year-infant-fold"


def _same_year_infant_fold_partner(
    person: Person,
    death_year: str | None,
    corroborating: "list[Person]",
) -> Person | None:
    """The same-named identity the post-crawl birth/death fold can pair
    with this death row, or None (M094/S02 T02).

    A dated death row that SEVERAL same-named identities corroborate is
    ambiguous for name attribution, and withholding it is right for the
    adult classes (the elder/son pair, the 1973 Portland row). It is wrong
    for the same-named infant siblings of one couple: the death register's
    origin column names the same village every infant of the family was
    born in, so both births corroborate the row, while the record itself
    says which infant died -- the one born in that calendar year, on or
    before the stated death at day resolution. That is exactly the
    arithmetic ``PersonGraph._link_child_birth_death_records`` folds by, so
    withholding the row here would delete the only statement of the death
    before the fold can pair it (the measured vanished-Johann shape).

    Deliberately narrow, and in the fold's own vocabulary only (INV-02: no
    similarity, no tolerance): the resolved identity must state no birth
    data of its own (it is the b-less death identity the fold consumes), the
    death must parse, and the candidate must state a birth year, no death,
    the SAME calendar year, and a birth not after the death at day
    resolution. Any other shape -- a birth in another year, an identity that
    already states a death, an unparseable date -- returns None and keeps
    the strict ``no-corroboration`` withhold exactly as before.
    """
    if person.birth_year or person.birth_place:
        return None
    death = sanity.parse_date(death_year)
    if death is None:
        return None
    for candidate in corroborating:
        if candidate.death_year or not candidate.birth_year:
            continue
        birth = sanity.parse_date(candidate.birth_year)
        if birth is None or birth.year != death.year:
            continue
        if birth.approx_day_number() > death.approx_day_number():
            continue
        return candidate
    return None


def _origin_corroborated_fold_partner(
    graph: PersonGraph,
    person: Person,
    given: str,
    surname: str,
    variant_table: VariantTable,
    death_year: str | None,
    origin_place: str | None,
) -> Person | None:
    """The same-named birth identity a b-less death identity's stated origin
    corroborates inside the fold's own lifespan window, or None (M094/S04).

    ``_same_year_infant_fold_partner`` keeps a death only when its own
    calendar year names one sibling. The measured cross-year infant (born
    late one year, died the next) has no same-year partner, so the S01 guard
    withheld that death to nothing even though the register's ORIGIN column
    corroborates the birth identity. This arm keeps that death too, on the
    b-less identity the fold consumes, using the same positive,
    equality-only origin channel S01 already trusts (INV-02: no similarity,
    no tolerance) plus the fold's own ``_birth_death_lifespan_allows``
    window -- never a new arithmetic rule.

    A unique same-calendar-year candidate wins outright (the two-Johann
    shape); with no same-year candidate exactly ONE in-window identity whose
    recorded birth place equals the row's origin is required. Two candidates
    keep the strict ``no-corroboration`` withhold exactly as before, and a
    resolved identity that already states birth data is never the b-less
    death identity this arm is for."""
    if person.birth_year or person.birth_place:
        return None
    death = sanity.parse_date(death_year)
    if death is None or not origin_place:
        return None
    normalized_origin = normalize_place(origin_place)
    if not normalized_origin:
        return None
    candidates: list[Person] = []
    same_year: list[Person] = []
    for candidate in graph.existing_identities(given, surname, variant_table):
        if (
            candidate.id == person.id
            or candidate.death_year
            or not candidate.birth_year
            or not candidate.birth_place
        ):
            continue
        if normalize_place(candidate.birth_place) != normalized_origin:
            continue
        birth = sanity.parse_date(candidate.birth_year)
        if birth is None or not _birth_death_lifespan_allows(birth, death):
            continue
        candidates.append(candidate)
        if birth.year == death.year:
            same_year.append(candidate)
    if len(same_year) == 1:
        return same_year[0]
    if same_year:
        return None
    if len(candidates) == 1:
        return candidates[0]
    return None


def _document_parent_cell_names(
    extraction, variant_table: VariantTable,
) -> dict[tuple[str, str, str | None], tuple[tuple[str, str], ...]]:
    """Map each child identity a document's parent-child facts name to the
    parent-cell names that same row states (M094/S01 T02).

    The death-row corroboration predicate's third channel is the record's
    own parentage: a death row whose ``Father``/``Mother`` cells name a
    person already recorded as this identity's parent corroborates the
    attribution. The register parser emits one ``ParentChildFact`` per row,
    carrying the child side's identity suffix, so the crawl can answer
    "what parents does THIS row state?" without re-parsing: the key is the
    child's canonical identity plus its extraction suffix (the same value
    the row's own ``PersonFact`` carries), which keeps two same-named rows of
    one document with different parent cells apart. Names are kept as
    written; the predicate does the ``person_identity_key`` comparison.
    """
    names: dict[tuple[str, str, str | None], set[tuple[str, str]]] = {}
    for pcf in getattr(extraction, "parent_child_facts", ()):
        child_given, child_surname = (
            pcf.child_explicit_parts or split_full_name(pcf.child_name)
        )
        parent_given, parent_surname = (
            pcf.parent_explicit_parts or split_full_name(pcf.parent_name)
        )
        if not (child_given and child_surname and parent_given and parent_surname):
            continue
        child_key = person_identity_key(
            normalize_display_casing(child_given),
            normalize_display_casing(child_surname),
            variant_table,
        )
        if not child_key.is_matchable:
            continue
        names.setdefault(
            (child_key.given, child_key.surname, pcf.child_identity_suffix),
            set(),
        ).add((parent_given, parent_surname))
    return {key: tuple(sorted(value)) for key, value in names.items()}


# Accepted-candidate application (M055/S05/T02). The non-Bessarabian
# relationship parsers emit ``CandidateFact`` rows behind the review gate
# (``candidate_facts.CandidateStore``); a reviewer accepts or rejects one in
# the review explorer, and this vocabulary names what applying the accepted
# ones did.  Nothing here is a second attribution path: an accepted row is
# converted into the same ``RelationCandidate``/``Relationship`` shapes the
# document path emits, then resolved and checked by the same identity,
# sanity and structural gates.
CANDIDATE_APPLY_APPLIED = "applied"
CANDIDATE_APPLY_ALREADY_APPLIED = "already-applied"
CANDIDATE_APPLY_WITHHELD = "withheld"
CANDIDATE_APPLY_SKIPPED = "skipped"

#: Name-free reason codes for the candidate-application ledger.  Gate
#: reasons themselves may name a person (the review note on the Person
#: carries that wording), so the log/ledger records only these codes.
CANDIDATE_WITHHOLD_IDENTITY = "identity"
CANDIDATE_WITHHOLD_PARTIAL_NAME = "partial-name"
CANDIDATE_WITHHOLD_SAME_IDENTITY = "same-identity"
CANDIDATE_WITHHOLD_UNKNOWN_KIND = "unknown-kind"
CANDIDATE_WITHHOLD_UNKNOWN_ROLE = "unknown-role"
CANDIDATE_WITHHOLD_SPOUSE_SEX = "spouse-sex"
CANDIDATE_WITHHOLD_SPOUSE_CONSISTENCY = "spouse-consistency"
CANDIDATE_WITHHOLD_SPOUSE_BIRTH_GAP = "spouse-birth-gap"
CANDIDATE_WITHHOLD_SANITY = "sanity"
CANDIDATE_WITHHOLD_STRUCTURAL = "structural"

#: The ``RelationCandidate.role`` vocabulary :func:`build_relationship`
#: reads direction from.  A parent-child candidate is anchored on the parent
#: (see ``non_bessarabian._project_glueckbm_candidates``), so its row label
#: maps to ``subject-is-parent-list``; the row's own father/mother wording is
#: kept in the withheld note and the candidate's evidence.  Child labels are
#: accepted too, in case a future parser anchors on the child instead.
#: Anything unmapped is withheld fail-closed: guessing the direction of a
#: parent-child claim is exactly the kind of attribution error the review
#: gate exists to prevent.
_CANDIDATE_PARENT_CHILD_ROLE_BY_LABEL = {
    "father": "subject-is-parent-list",
    "mother": "subject-is-parent-list",
    "parent": "subject-is-parent-list",
    "child": "subject-is-child",
    "son": "subject-is-child",
    "daughter": "subject-is-child",
}

#: The confidence an accepted review candidate's edge carries.  It matches
#: the document path's fixed candidate confidence: the reviewer's accept is
#: the authority for the claim, not a number the parser invented, and the
#: value must stay below 1.0 so a reviewed edge is still distinguishable
#: from a directly stated structured fact.
_CANDIDATE_RELATIONSHIP_CONFIDENCE = 0.85


@dataclass(frozen=True)
class CandidateApplicationOutcome:
    """What applying one stored review candidate decided.

    ``candidate_id`` is the S01 content-derived stable id, so the ledger is
    keyed the same way the store is (D201) and a re-run of the pass produces
    the identical key for the identical claim.  ``decision`` is one of the
    ``CANDIDATE_APPLY_*`` values; ``code`` is a name-free reason code safe to
    log verbatim (INV-05's review discipline) while ``reason`` is the
    human-readable detail for callers/tests and is never emitted to a log.
    """

    candidate_id: str
    kind: str
    status: str
    decision: str
    code: str
    reason: str | None = None


@dataclass(frozen=True)
class CandidateApplicationResult:
    """The per-candidate ledger of one accepted-candidate application pass.

    One outcome per distinct stable id, in candidate-id order (the same order
    ``CandidateStore.projection`` serves).  ``applied`` counts the accepted
    claims that produced (or confirmed) a graph edge this pass; a re-run
    reports the same claims as ``already_applied`` and changes nothing.
    """

    outcomes: tuple[CandidateApplicationOutcome, ...] = ()

    def by_decision(self, decision: str) -> tuple[CandidateApplicationOutcome, ...]:
        """Every outcome whose decision equals *decision*."""
        return tuple(o for o in self.outcomes if o.decision == decision)

    @property
    def applied(self) -> tuple[CandidateApplicationOutcome, ...]:
        return self.by_decision(CANDIDATE_APPLY_APPLIED)

    @property
    def already_applied(self) -> tuple[CandidateApplicationOutcome, ...]:
        return self.by_decision(CANDIDATE_APPLY_ALREADY_APPLIED)

    @property
    def withheld(self) -> tuple[CandidateApplicationOutcome, ...]:
        return self.by_decision(CANDIDATE_APPLY_WITHHELD)

    @property
    def skipped(self) -> tuple[CandidateApplicationOutcome, ...]:
        return self.by_decision(CANDIDATE_APPLY_SKIPPED)

    def counts(self) -> dict[str, int]:
        """Decision -> count, numbers only (safe to log verbatim)."""
        return {
            decision: len(self.by_decision(decision))
            for decision in (
                CANDIDATE_APPLY_APPLIED,
                CANDIDATE_APPLY_ALREADY_APPLIED,
                CANDIDATE_APPLY_WITHHELD,
                CANDIDATE_APPLY_SKIPPED,
            )
        }


def _candidate_year_text(value: object) -> str | None:
    """A stored integer year as the ``str`` the document path carries.

    ``CandidateFact`` types its event years as ``int | None`` while
    ``RelationCandidate``/``Person``/``sanity`` all read a year string;
    ``None`` means "the parser did not read it" and stays ``None`` (never
    ``"None"``).
    """
    return None if value is None else str(value)


def _candidate_pattern_name(row: dict) -> str:
    """The stable ``Evidence.pattern_name`` for one accepted candidate.

    Format and kind together name the parser family the reviewer accepted
    (``non_bessarabian_spouse_spouse_candidate``,
    ``non_bessarabian_otherh_parent_child_candidate``).  Deriving it from the
    stored row rather than the parse run is what makes the edge's evidence
    tuple identical on a re-run, which is the dedup key ``add_relationship``
    uses (idempotent by construction, no second bookkeeping store).
    """
    format_value = str(row.get("format") or "unknown").strip().lower().replace(" ", "_")
    kind_value = str(row.get("kind") or "unknown").strip().lower().replace("-", "_")
    return f"non_bessarabian_{format_value}_{kind_value}_candidate"


def _candidate_endpoint_view(
    row: dict,
    name_field: str,
    birth_year_field: str,
    birth_place_field: str,
    relation_type: str,
    role: str,
    pattern_name: str,
) -> RelationCandidate:
    """One endpoint of a stored candidate as a document-path candidate.

    ``_resolve_candidate_endpoint_identity`` reads the birth data ON the
    ``RelationCandidate`` as the *relative's* own stated data, so each
    endpoint of a stored ``CandidateFact`` is resolved through its own view
    carrying that side's data.  Everything else (document, verbatim snippet,
    relation type, direction role, pattern) is shared by both views, so the
    endpoint guard sees the claim exactly as the document path would.
    """
    birth_year = _candidate_year_text(row.get(birth_year_field))
    birth_place = row.get(birth_place_field)
    return RelationCandidate(
        raw_name=str(row.get(name_field) or ""),
        relation_type=relation_type,  # type: ignore[arg-type]
        role=role,
        confidence=_CANDIDATE_RELATIONSHIP_CONFIDENCE,
        pattern_name=pattern_name,
        evidence_snippet=str(row.get("evidence_snippet") or ""),
        document_url=str(row.get("document_url") or ""),
        birth_year=birth_year,
        birth_place=None if birth_place is None else str(birth_place),
    )


@dataclass(frozen=True)
class _CandidatePlan:
    """How one accepted candidate maps onto the document path's shapes."""

    relation_type: str
    role: str
    pattern_name: str
    document_url: str
    marriage_year: str | None = None
    marriage_place: str | None = None
    #: True when the candidate row itself states the marriage, so recording
    #: it is part of applying this decision (a ``kind == "spouse"`` row
    #: only asserts the union and deliberately carries no marriage data).
    states_marriage: bool = False


def _plan_candidate(row: dict) -> tuple[_CandidatePlan | None, str]:
    """Map one stored candidate onto a relation type, direction and evidence.

    Returns ``(plan, code)``: a ``None`` plan comes with the name-free code
    explaining the refusal (unknown kind or unmapped parent-child role), and
    a plan comes with an empty code.  A parent-child claim whose row label is
    not a recognised parent/child word is withheld rather than guessed --
    direction is the one field ``build_relationship`` cannot recover later.
    """
    kind = str(row.get("kind") or "")
    pattern_name = _candidate_pattern_name(row)
    document_url = str(row.get("document_url") or "")
    if kind == "spouse":
        return (
            _CandidatePlan("spouse", "subject-is-spouse", pattern_name, document_url),
            "",
        )
    if kind == "parent-child":
        role_label = str(row.get("role") or "").strip().lower()
        role = _CANDIDATE_PARENT_CHILD_ROLE_BY_LABEL.get(role_label)
        if role is None:
            return None, CANDIDATE_WITHHOLD_UNKNOWN_ROLE
        return _CandidatePlan("parent-child", role, pattern_name, document_url), ""
    if kind == "marriage":
        marriage_year = _candidate_year_text(row.get("marriage_year"))
        marriage_place = row.get("marriage_place")
        return (
            _CandidatePlan(
                "spouse",
                "subject-is-spouse",
                pattern_name,
                document_url,
                marriage_year=marriage_year,
                marriage_place=None if marriage_place is None else str(marriage_place),
                states_marriage=True,
            ),
            "",
        )
    return None, CANDIDATE_WITHHOLD_UNKNOWN_KIND


def _resolve_candidate_endpoint(
    graph: PersonGraph,
    given: str,
    surname: str,
    variant_table: VariantTable,
    depth: int,
    view: RelationCandidate,
) -> tuple[Person, str | None, str | None]:
    """Resolve one candidate endpoint through the document path's identity rules.

    Uses the same two steps the crawl's candidate seam uses:
    ``resolve_identity_suffix`` (with the exact-birth-year variant fallback
    the marriage loop uses) to pick a distinct same-named identity, then
    ``_resolve_candidate_endpoint_identity`` to refuse an endpoint whose
    recorded data contradicts the row (INV-02: no guessing between real
    people).  Returns ``(person, withhold_code, reason)`` -- the person node
    always exists (INV-03), and a non-None code means no edge may be built.
    """
    identity_suffix = graph.resolve_identity_suffix(
        given, surname, variant_table, view.birth_year, view.birth_place,
    ) or graph.resolve_exact_birth_year_variant(
        given, surname, variant_table, view.birth_year,
    )
    person = graph.get_or_create_person(
        given, surname, variant_table, depth + 1, identity_suffix=identity_suffix,
    )
    person, withhold, _ledger_reason, _identity_source = (
        _resolve_candidate_endpoint_identity(
            graph, given, surname, variant_table, depth, view, person,
            # A stored CandidateFact carries no explicit register parent-pair
            # suffix, so the route is never "by identity" in the document
            # path's sense -- a suffix resolved from the row's own birth data
            # is exactly the path the document side also leaves unlabelled.
            False,
        )
    )
    if withhold is not None:
        return person, CANDIDATE_WITHHOLD_IDENTITY, withhold
    return person, None, None


def _note_withheld_candidate(
    graph: PersonGraph,
    subject: Person,
    relative: Person,
    plan: _CandidatePlan,
    reason: str,
    *,
    both_endpoints: bool,
) -> None:
    """Attach the reviewable INV-03 note(s) for one withheld edge.

    Same wording as the document path's refusal notes (pattern and source
    included so a reviewer can adjudicate it); the person nodes are kept, so
    a failed check rejects the edge, never the person.
    """
    relationship_label = "spouse" if plan.relation_type == "spouse" else "parent-child"
    graph.merge_person_attrs(
        relative.id,
        notes=[
            f"Not linked as {relationship_label} to {subject.display_name()}: {reason} "
            f"(pattern {plan.pattern_name}, source {plan.document_url})"
        ],
    )
    if both_endpoints:
        graph.merge_person_attrs(
            subject.id,
            notes=[
                f"Not linked as {relationship_label} to {relative.display_name()}: {reason} "
                f"(pattern {plan.pattern_name}, source {plan.document_url})"
            ],
        )


def _birth_sources(
    document_url: str, birth_year: str | None, birth_place: str | None,
    evidence_text: str, note: str = "",
) -> dict[str, FactSource] | None:
    """One cited source per birth field a record states for a person, each
    quoting ``evidence_text``: the text that states that person's own data
    (R015/R016). None when the record states neither field, so the merge
    records no citation for a value it did not supply."""
    return {
        field: FactSource(document_url, evidence_text, note=note)
        for field, value in (("birth_year", birth_year), ("birth_place", birth_place))
        if value
    } or None


def _apply_one_candidate(
    graph: PersonGraph,
    row: dict,
    variant_table: VariantTable,
    logger: logging.Logger,
    depth: int,
) -> CandidateApplicationOutcome:
    """Apply one accepted stored candidate; return its ledger outcome.

    The path is the document path's, step for step: resolve both endpoints by
    name and stated birth data (never by similarity), refuse an endpoint the
    record contradicts, merge the relative's stated birth data, run the
    chronological check, run the structural check, then add the edge -- or
    withhold it with a review note and no edge (INV-03).  A marriage-stating
    candidate additionally records the marriage, and only after both the
    union and the marriage year passed the same checks the document path
    runs.  A candidate that is already reflected in the graph (same stable
    evidence tuple) reports ``already-applied`` and mutates nothing.
    """
    candidate_id = str(row.get("candidate_id") or "")
    kind = str(row.get("kind") or "")
    status = str(row.get("status") or "")

    plan, code = _plan_candidate(row)
    if plan is None:
        return CandidateApplicationOutcome(
            candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD, code,
        )

    subject_given, subject_surname = split_full_name(str(row.get("subject_name") or ""))
    relative_given, relative_surname = split_full_name(str(row.get("relative_name") or ""))
    if not (subject_given and subject_surname and relative_given and relative_surname):
        return CandidateApplicationOutcome(
            candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
            CANDIDATE_WITHHOLD_PARTIAL_NAME,
            "a candidate endpoint is not a matchable full name",
        )

    subject_view = _candidate_endpoint_view(
        row, "subject_name", "subject_birth_year", "subject_birth_place",
        plan.relation_type, plan.role, plan.pattern_name,
    )
    relative_view = _candidate_endpoint_view(
        row, "relative_name", "relative_birth_year", "relative_birth_place",
        plan.relation_type, plan.role, plan.pattern_name,
    )

    subject, withhold_code, withhold_reason = _resolve_candidate_endpoint(
        graph, subject_given, subject_surname, variant_table, depth, subject_view,
    )
    if withhold_code is not None:
        _log_candidate_ledger(
            logger, subject.id, subject.id, relative_view,
            LEDGER_WITHHOLD, LEDGER_REASON_CONFLICT_UNRESOLVED,
            "birth-data",
        )
        return CandidateApplicationOutcome(
            candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
            withhold_code, withhold_reason,
        )

    relative, withhold_code, withhold_reason = _resolve_candidate_endpoint(
        graph, relative_given, relative_surname, variant_table, depth, relative_view,
    )
    if withhold_code is not None:
        _log_candidate_ledger(
            logger, subject.id, relative.id, relative_view,
            LEDGER_WITHHOLD, LEDGER_REASON_CONFLICT_UNRESOLVED,
            "birth-data",
        )
        return CandidateApplicationOutcome(
            candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
            withhold_code, withhold_reason,
        )
    _log_candidate_ledger(
        logger, subject.id, relative.id, relative_view,
        LEDGER_ADMIT, LEDGER_REASON_DEFAULT, "birth-data",
    )

    if subject.id == relative.id:
        # Both endpoints resolved onto one person: the row states no
        # relationship at all (a person is not their own parent or spouse),
        # and a self-edge would corrupt every downstream structural family.
        return CandidateApplicationOutcome(
            candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
            CANDIDATE_WITHHOLD_SAME_IDENTITY,
            "both candidate endpoints resolve to one recorded identity",
        )

    # Same merge the document path performs for an admitted relative
    # candidate: the row's own stated birth data becomes a cited fact on the
    # relative.  It runs before the chronological checks exactly as it does
    # there -- an unreadable/conflicting value never overwrites the winner.
    if relative_view.birth_year or relative_view.birth_place:
        graph.merge_person_attrs(
            relative.id,
            birth_year=relative_view.birth_year,
            birth_place=relative_view.birth_place,
            fact_sources=_birth_sources(
                relative_view.document_url, relative_view.birth_year,
                relative_view.birth_place, relative_view.evidence_snippet,
            ),
        )

    if plan.relation_type == "spouse":
        # The document path's soft spouse guards, in its order.  A split is
        # deliberately NOT performed here: splitting an identity is identity
        # surgery the crawl's own spouse loop owns, and a post-crawl review
        # application withholds the union for a human instead (INV-03, and the
        # review gate exists precisely to keep such a decision human).
        sex_violation = sanity.check_spouse_sex(subject, relative)
        if sex_violation is not None:
            _note_withheld_candidate(
                graph, subject, relative, plan, sex_violation.reason,
                both_endpoints=False,
            )
            return CandidateApplicationOutcome(
                candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
                CANDIDATE_WITHHOLD_SPOUSE_SEX, sex_violation.reason,
            )
        # A candidate that states no marriage year carries no corroborating
        # union date, so the only chronological evidence is the two resolved
        # people's recorded birth years.  When those are more than a
        # biological generation apart they cannot be one marriage: the edge is
        # withheld (INV-03), both people stay, and the resolved spouse is left
        # for a reviewer rather than fused onto a same-named person of another
        # generation (the E5 Johann Mueller shape).
        if (
            plan.marriage_year is None
            and graph._spouse_birth_gap_implausible(subject, relative)
        ):
            reason = (
                "the candidate states no marriage year and the two recorded "
                f"birth years are more than {MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS} "
                "years apart -- implausible as one marriage, so this is very "
                "likely a same-named spouse of a different generation"
            )
            _log_candidate_ledger(
                logger, subject.id, relative.id, relative_view,
                LEDGER_WITHHOLD, LEDGER_REASON_CHRONOLOGICAL_GAP, "birth-data",
            )
            _note_withheld_candidate(
                graph, subject, relative, plan, reason, both_endpoints=True,
            )
            return CandidateApplicationOutcome(
                candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
                CANDIDATE_WITHHOLD_SPOUSE_BIRTH_GAP, reason,
            )
        conflict = (
            graph.concurrent_spouse_conflict(subject.id, relative.id)
            or graph.concurrent_spouse_conflict(relative.id, subject.id)
        )
        if conflict is not None:
            reason = (
                "an already recorded spouse has a childbearing window that "
                "overlaps this proposed union"
            )
            _note_withheld_candidate(
                graph, subject, relative, plan, reason, both_endpoints=True,
            )
            return CandidateApplicationOutcome(
                candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
                CANDIDATE_WITHHOLD_SPOUSE_CONSISTENCY, reason,
            )
        if _third_spouse_cap_applies(graph, subject, relative):
            reason = (
                f"already linked to {MAX_DISTINCT_SPOUSES} distinct spouses and no "
                "childbearing overlap or birth-year conflict justifies a split -- a "
                "further spouse is very likely another same-named person fused into this one"
            )
            _note_withheld_candidate(
                graph, subject, relative, plan, reason, both_endpoints=True,
            )
            return CandidateApplicationOutcome(
                candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
                CANDIDATE_WITHHOLD_SPOUSE_CONSISTENCY, reason,
            )

    rel = build_relationship(subject, relative, relative_view)

    violation: sanity.SanityViolation | None = None
    gate_code = CANDIDATE_WITHHOLD_SANITY
    if plan.relation_type == "parent-child":
        # Prefer the row's STATED child year over the resolved Person's
        # recorded one: the subject-side birth year is never merged onto the
        # anchor, so a data-less anchor whose row states a child a generation
        # away would otherwise pass the Person-level check silently.  Reusing
        # ``check_parent_child_birth_data`` keeps one plausibility boundary.
        if plan.role == "subject-is-child":
            child_stated_year = subject_view.birth_year or graph.get_person(rel.person_b).birth_year
            violation = sanity.check_parent_child_birth_data(
                graph.get_person(rel.person_a), child_stated_year,
            )
        else:
            child_stated_year = relative_view.birth_year or graph.get_person(rel.person_b).birth_year
            violation = sanity.check_parent_child_birth_data(
                graph.get_person(rel.person_a), child_stated_year,
            )
    else:
        # A spouse candidate's union is checked against the marriage the graph
        # already records for the pair; a marriage-stating candidate checks
        # against its own stated year.  Either way the same check the document
        # path runs guards the edge before it is added.
        marriage_year = plan.marriage_year
        if marriage_year is None:
            recorded = graph.recorded_marriage(subject.id, relative.id)
            marriage_year = recorded[0] if recorded is not None else None
        if marriage_year is not None:
            violation = sanity.check_marriage(subject, relative, marriage_year)

    if violation is None:
        structural_reason = graph.check_structural_integrity(
            rel.person_a, rel.person_b, rel.type,
        )
        if structural_reason:
            violation = sanity.SanityViolation(structural_reason)
            gate_code = CANDIDATE_WITHHOLD_STRUCTURAL

    if violation is not None:
        # One name-free ledger line per withheld chronological edge (INV-05,
        # the M050 ledger convention): reason code and the two ids only.
        if gate_code == CANDIDATE_WITHHOLD_SANITY:
            _log_candidate_ledger(
                logger, subject.id, relative.id, relative_view,
                LEDGER_WITHHOLD, LEDGER_REASON_CHRONOLOGICAL_GAP, "birth-data",
            )
        _note_withheld_candidate(
            graph, subject, relative, plan, violation.reason,
            # INV-03: a chronological refusal is reviewable from either side
            # of the rejected edge, exactly as the document path's
            # ``withhold_relationship`` note is (both Person nodes stay).
            both_endpoints=(
                gate_code == CANDIDATE_WITHHOLD_SANITY
                or plan.relation_type == "spouse"
            ),
        )
        return CandidateApplicationOutcome(
            candidate_id, kind, status, CANDIDATE_APPLY_WITHHELD,
            gate_code, violation.reason,
        )

    existing = graph.relationship_from_evidence(
        rel.person_a, rel.person_b, rel.type,
        rel.evidence.document_url, rel.evidence.pattern_name,
    )
    if existing is not None:
        decision = CANDIDATE_APPLY_ALREADY_APPLIED
    else:
        graph.add_relationship(rel)
        decision = CANDIDATE_APPLY_APPLIED

    if plan.states_marriage and (plan.marriage_year or plan.marriage_place):
        graph.record_marriage(
            subject.id, relative.id, plan.marriage_year, plan.marriage_place,
            fact_sources={
                field_name: FactSource(relative_view.document_url, relative_view.evidence_snippet)
                for field_name, value in (
                    ("marriage_year", plan.marriage_year),
                    ("marriage_place", plan.marriage_place),
                )
                if value
            } or None,
        )

    return CandidateApplicationOutcome(
        candidate_id, kind, status, decision, "ok",
    )


def apply_accepted_candidates(
    graph: PersonGraph,
    store: CandidateStore,
    variant_table: VariantTable,
    logger: logging.Logger,
    *,
    depth: int = 0,
) -> CandidateApplicationResult:
    """Fold a review store's ACCEPTED candidates into *graph* through the gates.

    ``store`` is a ``candidate_facts.CandidateStore`` (anything exposing the
    same ``projection()`` also works).  Only rows whose status is ``accepted``
    are applied; ``pending`` and ``rejected`` rows are counted and skipped
    without touching the graph at all -- no node, no edge, no GEDCOM record
    (the milestone's rejected-candidate guarantee).

    Each accepted row becomes a ``RelationCandidate`` of the same relation
    type and direction the document path emits, and then goes through the
    same identity resolution, chronological sanity check and structural check
    before ``add_relationship`` is called.  A gate refusal keeps both Person
    nodes and adds the reviewable INV-03 note, never the edge.  A marriage
    row additionally records the marriage, and only after the union and its
    stated year passed those checks.

    Idempotent by construction: the candidate id is content-derived and
    stable across re-crawls (D201), and the edge's evidence tuple is derived
    from that same row, so ``add_relationship``'s dedup returns without
    mutating on a second pass.  A re-run therefore reports
    ``already-applied`` and leaves the graph byte-identical; no separate
    "applied" bookkeeping store is needed.

    Adds nodes and edges only: the pass never enqueues a search and never
    touches the request budget or the cache, so folding a reviewed decision
    into a crawl costs no requests (INV-04's budget is untouched).

    Logging is counts and machine codes only -- candidate ids, formats, kinds
    and decision codes, never a name and never a snippet (INV-05's review
    discipline).  The per-person notes the gates leave on the graph carry the
    human wording, as they do on the document path.
    """
    outcomes: list[CandidateApplicationOutcome] = []
    seen: set[str] = set()
    rows = sorted(store.projection(), key=lambda row: str(row.get("candidate_id") or ""))
    for row in rows:
        candidate_id = str(row.get("candidate_id") or "")
        if not candidate_id or candidate_id in seen:
            # The projection is one row per id; the guard makes the pass
            # robust to a looser store and keeps the ledger one-line-per-claim.
            continue
        seen.add(candidate_id)
        status = str(row.get("status") or "")
        kind = str(row.get("kind") or "")
        if status != "accepted":
            outcome = CandidateApplicationOutcome(
                candidate_id, kind, status, CANDIDATE_APPLY_SKIPPED,
                f"status-{status or 'unknown'}",
            )
        else:
            outcome = _apply_one_candidate(graph, row, variant_table, logger, depth)
        logger.debug(
            "[candidate-apply] candidate=%s kind=%s status=%s decision=%s code=%s",
            outcome.candidate_id, outcome.kind, outcome.status,
            outcome.decision, outcome.code,
        )
        outcomes.append(outcome)

    result = CandidateApplicationResult(tuple(outcomes))
    counts = result.counts()
    logger.info(
        "Accepted-candidate application: candidates=%d applied=%d already=%d "
        "withheld=%d skipped=%d",
        len(outcomes), counts[CANDIDATE_APPLY_APPLIED],
        counts[CANDIDATE_APPLY_ALREADY_APPLIED], counts[CANDIDATE_APPLY_WITHHELD],
        counts[CANDIDATE_APPLY_SKIPPED],
    )
    return result


def _dateless_same_name_child_parent_suffix(
    graph: PersonGraph,
    child_given: str,
    child_surname: str,
    variant_table: VariantTable,
    parent_person: Person | None,
    co_parent_person: Person | None,
    child_birth_year: str | None,
) -> str | None:
    """Return the ``distinct-from-{parent}`` suffix for a dateless child
    whose canonical name is the same as one of the record's two parents.

    A family sheet states each child under both parents. When the graph's
    default identity under the child's name is an unrelated same-named
    person from another document, the child's own stated birth place can
    route one parent-side fact to a place-suffixed node while the other
    side resolves the child onto its same-named parent and mints
    ``distinct-from-{parent}``. Both facts must mint the SAME suffix or
    the child is exported twice with one parent each.

    The parent cells are the only evidence used: the record states the
    parent-child fact, and the child's canonical name equals a parent's
    canonical name. A child with a stated birth year is never claimed --
    its normal birth-data suffix is the stronger routing signal. A
    place is deliberately not a disambiguator (M080/S03). When both
    parent cells are same-named (rare), prefer the father (sex M) so
    both facts pick one anchor; zero or several male candidates leave
    the existing behaviour untouched.
    """
    if child_birth_year is not None:
        return None
    candidates: list[tuple[Person, str]] = []
    for candidate in (parent_person, co_parent_person):
        if candidate is None:
            continue
        suffix = graph.resolve_degenerate_same_name_child_suffix(
            candidate.id, child_given, child_surname, variant_table,
        )
        if suffix is None:
            continue
        if all(existing.id != candidate.id for existing, _ in candidates):
            candidates.append((candidate, suffix))
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0][1]
    fathers = [(person, suffix) for person, suffix in candidates if person.sex == "M"]
    if len(fathers) == 1:
        return fathers[0][1]
    return None


def _family_sheet_parent_pair_key(pcf) -> tuple:
    """Symmetric document-local key for a family sheet's two parent cells.

    The two facts of one sheet state the same couple with the parent and
    co-parent cells swapped. Keying on the SET of (canonical name, stated
    birth year, stated birth place) makes both facts hit one cache entry,
    so the second fact reuses the parent nodes the first resolved instead
    of minting a duplicate same-named parent (the P3/P9 shape) and then
    keying the child's distinct-from suffix to a different parent id.
    """
    entries: list[tuple[str, str, str]] = []
    for name, year, place in (
        (pcf.parent_name, pcf.parent_birth_year, pcf.parent_birth_place),
        (pcf.co_parent_name, pcf.co_parent_birth_year, pcf.co_parent_birth_place),
    ):
        if not name:
            continue
        entries.append((
            normalize_name(name),
            year or "",
            normalize_place(place) if place else "",
        ))
    return (pcf.document_url, tuple(sorted(entries)))


def process_search_hit(
    graph: PersonGraph,
    person: Person,
    given: str,
    surname: str,
    text: str,
    document_url: str,
    depth: int,
    config: CrawlConfig | None,
    variant_table: VariantTable,
    logger: logging.Logger,
    queue: "deque[tuple[str, str, int]] | SearchQueue | None" = None,
    visited_identities: set[tuple[str, str]] | None = None,
    terminal_subject_identities: set[tuple[str, str]] | None = None,
    snippet_only: bool = False,
) -> None:
    """Process one search hit: the per-(subject, document) engine unit --
    everything run_crawl does with a hit once its text is resolved, with
    no transport concerns. This is the seam the offline review replay
    rides (review_replay.py, M004/S03): the replay calls it once per
    (subject, document) cross-product pair, so the REAL engine
    (extraction -> identity resolution -> sanity -> structural
    integrity -> graph mutations) serves both the live crawl and the
    replay from exactly one place -- future engine changes flow into the
    replay automatically.

    Extracted verbatim from run_crawl's hit loop, behavior-preserving:
    run_crawl passes its real ``queue`` and ``visited_identities``, so
    the two BFS queue-growth gates below behave exactly as before.

    With ``queue=None`` (the offline replay) no BFS growth happens: the
    two queue-growth gates are guarded on ``queue is not None``, which
    also means ``config`` is never read on that path -- a queue-less
    caller may pass ``config=None`` (the caller owns depth bookkeeping;
    judgments do not consult generations). ``visited_identities`` is
    likewise only read inside those gates.

    ``snippet_only`` (M078/S02) says ``text`` is only the search-result
    snippet for ``document_url`` -- the full document was never fetched
    (fetching off, a fetch that returned nothing, or the per-person
    document cap reached). A snippet has no columnar header and no PROSE
    shape, so the document-shape gates cannot tell it apart from a
    narrative, and a relationship read from an out-of-context window is
    unreliable by construction: the flag makes extraction emit name
    mentions only (see ``extraction.extract_relatives``), so the person
    still appears while the relatives, parent-child, marriage and sibling
    loops below all see empty lists and mint no edge. Default False keeps
    every full-text and replay caller byte-identical.

    ``terminal_subject_identities`` (M085/S01) is the run-scoped set of
    canonical identities that were enqueued as terminal direct search
    subjects (recall seeds, explicit ``search_subjects`` and derived
    surname-less children). Their own search runs, but it is a leaf in the
    search tree: nothing derived from this hit may extend it further. A
    queue-carrying caller passes the live set; the queue-less replay and
    the seam tests leave it None, which keeps their behavior unchanged
    (the derivation is only reachable when ``queue`` is not None)."""
    # The parsed-document cache lives under the response-cache root and is
    # disabled exactly when the response cache is (--no-cache, or an inert
    # cache_dir). A queue-less caller is the offline replay: it passes
    # config=None -- or, in tests, an exploding stand-in -- and must never
    # have config read on this path, so the cache gate includes the queue.
    parsed_cache_dir = (
        config.cache_dir
        if queue is not None and config is not None and config.use_cache
        else None
    )

    graph.merge_person_attrs(person.id, sources=[document_url])

    subject_key = person_identity_key(given, surname, variant_table)
    identity = (subject_key.given, subject_key.surname)

    extraction = extract_relatives(
        text, given, surname, document_url,
        subject_birth_year=person.birth_year,
        subject_birth_place=person.birth_place,
        cache_dir=parsed_cache_dir,
        name_mentions_only=snippet_only,
    )

    # The relatives loop below is the only consumer of the subject-relative
    # candidate list, and the conflict gate further down may re-target this
    # document to a distinct same-named identity. Keep the default list in a
    # local so a routed visit can re-scope it without disturbing the facts
    # (person_facts / parent_child_facts / marriages) already processed above
    # -- those resolve every name independently and are deliberately left
    # anchored to the record's own data (M042/S03, A2).
    relative_candidates = extraction.relatives

    if extraction.self_surname_aliases:
        graph.merge_person_attrs(person.id, surnames=extraction.self_surname_aliases)

    # Birth/death facts are merged first so the plausibility checks
    # below have both people's vital dates available, whichever
    # document originally supplied them.
    #
    # Some of these facts describe a child who also appears in this
    # same document's parent_child_facts (every family-sheet child
    # gets both). Index parent_child_facts by child name so that
    # case can be resolved the same parent-conflict-aware way the
    # parent_child_facts loop below does -- plain resolve_identity_
    # suffix's birth-year/place tolerance alone isn't enough to
    # catch two different same-named children (from unrelated
    # families) born close enough together, and without this a
    # fact like a death date would silently attach to the *wrong*
    # one once the parent_child_facts loop does split them.
    children_parents: dict[
        tuple[str, str], list[tuple[str, str, str | None, str | None, str | None, str | None]]
    ] = {}
    # M097/S04 (R191): the parent names this document states for each child
    # name, deduped -- the row-scoped pair the register-variant identity key
    # reads when the CHILD'S OWN mention (a PersonFact) is minted. Built from
    # both cells of every parent-child fact, so the father-side and
    # mother-side facts of one row contribute the same two names (see
    # ``_stated_parent_pair_parts``). Looked up only for a child name this
    # document states exactly two parents for; zero or several names for one
    # child name is not a pair and keeps the historic routing (INV-02).
    document_child_parent_names: dict[
        tuple[str, str], set[tuple[str, str]]
    ] = {}
    parents_with_children: set[tuple[str, str]] = set()
    for pcf in extraction.parent_child_facts:
        c_given, c_surname = (
            pcf.child_explicit_parts or split_full_name(pcf.child_name)
        )
        p_given, p_surname = (
            pcf.parent_explicit_parts or split_full_name(pcf.parent_name)
        )
        if c_given and c_surname:
            document_child_parent_names.setdefault(
                (c_given, c_surname), set(),
            ).update(_stated_parent_pair_parts(pcf))
        if c_given and c_surname and p_given and p_surname:
            parents_with_children.add((p_given, p_surname))
            # D074: the parent side's identity resolution reads its own row
            # data when stated, else the record-context data extraction
            # attached for that canonical name -- identity routing only.
            p_birth_year = pcf.parent_birth_year if pcf.parent_birth_year is not None else pcf.parent_context_birth_year
            p_birth_place = pcf.parent_birth_place if pcf.parent_birth_place is not None else pcf.parent_context_birth_place
            # T02: the child row's OWN stated birth data rides along too --
            # the degenerate same-name rule below uses it to recognize a
            # data-less child row (the fact consulting this entry can be
            # that row only when neither states any birth data). T03 adds
            # the event-row mark on the fact side: with record-kind honesty
            # a death-kind row's own fact states its when-blob as death
            # data, while the same row's father-cell fact states nothing.
            children_parents.setdefault((c_given, c_surname), []).append(
                (p_given, p_surname, p_birth_year, p_birth_place, pcf.child_birth_year, pcf.child_birth_place)
            )

    # M060/S03 (T02): the identity this document's OWN subject row resolves
    # to, recorded while the facts loop below runs. The relatives loop at the
    # end anchors its candidates at ``document_subject``; when the subject row
    # states its own birth data and that fact resolves to a DIFFERENT
    # same-named identity than the visited node, this is the node those
    # relatives belong to. Only a subject row stating its OWN birth data may
    # re-anchor -- a data-less mention (the reviewed E1 control) keeps the
    # visited node exactly as before. Nothing else is re-anchored: the person
    # facts, parent-child facts, marriages and sibling facts each resolve
    # their own names independently and stay untouched.
    #
    # The first ``is_subject`` fact is the one the gate below also consults
    # (``next(...)``), so the two always describe the same row. A document can
    # carry a second row that matches the searched name too -- e.g. a man and
    # his same-named grandson on different sheets of one compilation. When
    # those rows resolve to different same-named identities the document is
    # itself ambiguous about which person its relatives belong to, so no
    # anchor signal is taken from it and the historic visited-node anchor
    # stands (INV-02's conservative side: never guess between two real
    # people).
    subject_fact_person: Person | None = None
    subject_fact_states_own_birth_data = False
    subject_fact_ambiguous = False

    # M060/S05: the document's parent-child facts grouped by the record they
    # came from, built once for the whole visit. Only rows whose own stated
    # birth year differs from the default identity's stated year consult it
    # (see the family-evidence route in the facts loop below), so this costs
    # one grouping pass per document visit, never a name or year sweep.
    stated_family_blocks = _row_stated_family_blocks(extraction.parent_child_facts)
    # M094/S01 T02: the parent cells each child identity's row states, for
    # the death-row corroboration predicate's structural channel.
    stated_parent_cells = _document_parent_cell_names(extraction, variant_table)

    for pf in extraction.person_facts:
        if pf.explicit_parts is not None:
            fact_given, fact_surname = pf.explicit_parts
        else:
            fact_given, fact_surname = split_full_name(pf.raw_name)
        # Skip rows with neither name part usable.
        if not fact_given and not fact_surname:
            continue
        # A same-sheet collision (extraction.py) already carries its
        # own suffix; otherwise, check whether this fact's own birth
        # data conflicts with whatever's already recorded under this
        # name -- e.g. two different people sharing a name across
        # entirely unrelated documents -- and split there too, not
        # just leave a note after the fact.
        # D074 record-context: the mention's own birth data wins whenever
        # its row states it; only a data-less mention falls back to the
        # birth data the SAME record states for this canonical name in its
        # other labeled rows (extraction.py). Identity-resolution only --
        # the merge_person_attrs call below keeps own row data only, so
        # context-fed values never become person attributes or evidence.
        # Explicit None checks, not `or`: an empty-string value is falsy
        # but not absent.
        pf_birth_year = pf.birth_year if pf.birth_year is not None else pf.context_birth_year
        pf_birth_place = pf.birth_place if pf.birth_place is not None else pf.context_birth_place
        # M060/S05: the row's own stated birth year, plus the family the SAME
        # record states for it, is positive evidence of a second same-named
        # person when the identity this row would otherwise JOIN states
        # another year and does not have that family -- the measured 1888 row
        # beside the 1882 one.
        #
        # Consulted AFTER ``resolve_identity_suffix``, against the identity
        # that call just chose. The measured corpus has BOTH shapes: a row
        # that lands on the unsuffixed default, and (the shape the warm cache
        # actually shows) a row that rejoins a register-parent-pair variant
        # because no unsuffixed default exists at all -- every same-named row
        # rejoins that variant, so a precheck that only read the default key
        # could never fire. Passing the resolved suffix is what makes the
        # route reach the identity the row really joins, with one dict get.
        #
        # The route only answers for a row that states its OWN birth year, so
        # it cannot shadow the conflict path's death-only and place-keyed
        # splits, and it never runs on the per-mention hot path. When it
        # declines (no stated family, a shared family member, a data-less
        # target) the routing ``resolve_identity_suffix`` chose stands.
        # M069/S01: a document-derived suffix is a within-document
        # disambiguator, not evidence that the graph's default identity is a
        # different person. Drop it when that default already states
        # positively agreeing birth data; the fact then routes to the default
        # exactly as an unsuffixed repeat mention would. Own row data only --
        # the D074 context fallback is routing metadata, never a same-person
        # decision.
        pf_extraction_suffix = pf.identity_suffix
        if pf.identity_source != "parent-pair":
            pf_extraction_suffix = graph.resolve_extraction_suffix(
                fact_given, fact_surname, variant_table,
                pf.birth_year, pf.birth_place, pf.identity_suffix,
            )
        identity_suffix = pf_extraction_suffix or graph.resolve_identity_suffix(
            fact_given, fact_surname, variant_table, pf_birth_year, pf_birth_place,
            pf.death_year, pf.death_place, pf.death_context,
            tuple(
                (p_given, p_surname)
                for (p_given, p_surname, _pb, _pp, _cb, _cp) in children_parents.get(
                    (fact_given, fact_surname), ()
                )
            ),
            (fact_given, fact_surname) in parents_with_children,
            # M064/S03: a fact built without provenance (empty document_url)
            # states a datapoint nothing in the record evidences; the graph's
            # source-less mint guard withholds the competing identity such a
            # fact would otherwise mint.
            source_less=_fact_carries_no_source_document(pf.document_url),
        )
        if (
            not pf.identity_suffix
            and pf.birth_year is not None
            and graph.exact_suffix_identity_route
            and graph.identity_year_differs(
                fact_given, fact_surname, variant_table, pf.birth_year,
                identity_suffix=identity_suffix,
            )
        ):
            identity_suffix = graph.resolve_stated_family_identity_suffix(
                fact_given, fact_surname, variant_table, pf.birth_year,
                couple_members=_row_stated_family_members(
                    stated_family_blocks, pf, fact_given, fact_surname, variant_table,
                ),
                identity_suffix=identity_suffix,
            ) or identity_suffix
        if not identity_suffix:
            for (
                parent_given, parent_surname, parent_birth_year, parent_birth_place,
                child_row_birth_year, _child_row_birth_place,
            ) in children_parents.get(
                (fact_given, fact_surname), []
            ):
                # M070/S04: the child's parent-cell mention can name the
                # subject's already-recorded spouse; reconcile it before
                # minting, exactly as the other spouse paths do.
                recorded_spouse = _recorded_agreeing_spouse(
                    graph, person.id, parent_given, parent_surname,
                    parent_birth_year, parent_birth_place, variant_table,
                )
                if recorded_spouse is not None:
                    parent_person = recorded_spouse
                    parent_suffix = _identity_suffix_for_recorded_spouse(
                        graph, recorded_spouse,
                    )
                else:
                    parent_suffix = graph.resolve_identity_suffix(
                        parent_given, parent_surname, variant_table, parent_birth_year, parent_birth_place,
                        source_less=_fact_carries_no_source_document(pf.document_url),
                    )
                    parent_person = graph.get_or_create_person(
                        parent_given, parent_surname, variant_table, depth + 1,
                        identity_suffix=parent_suffix,
                    )
                identity_suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
                    fact_given, fact_surname, variant_table, parent_person.id, pf_birth_year, pf_birth_place,
                )
                if identity_suffix:
                    break
                # T02 degenerate last resort, after the parent-conflict
                # companion above: the record's own parent-child fact names
                # the same canonical person on both sides. This fact
                # resolved no suffix of its own, so it is about to land on
                # the default identity under its name -- and when the parent
                # side resolved to that same default node (parent_suffix is
                # None -- the person_identity_key equality the helper re-
                # checks covers variant-linked spellings), that default is
                # the adult itself, and the fact cannot BE it (a person
                # cannot be their own parent): mint the machinery's existing
                # "distinct-from-{id}" suffix so this fact's data -- typically
                # the infant's death -- lands on the child's own identity
                # BEFORE the pcf loop ever runs (this loop is where the
                # poison would otherwise enter). Purely structural (INV-02:
                # the record's stated parent-child fact, no data predicate).
                if parent_suffix is None:
                    degenerate_suffix = graph.resolve_degenerate_same_name_child_suffix(
                        parent_person.id, fact_given, fact_surname, variant_table,
                    )
                    if degenerate_suffix is not None and (
                        pf.birth_year is None
                        and child_row_birth_year is None
                        and getattr(pf, "row_name_is_fact_subject", True)
                    ):
                        # M080/S03: the death-stating precondition is DROPPED,
                        # but the row-identity mark it carried survives in its
                        # structural form. It used to be that an
                        # event-stating fact (death data in the when-blob)
                        # was the row's own mention, so only that kind of
                        # data-less mention could claim the collapse. A
                        # dateless same-named child (no birth year on the
                        # child row OR the fact) resolving to its own parent
                        # is the same structural collapse: the record still
                        # names one canonical person on both sides of one of
                        # its own parent-child facts, and a person cannot be
                        # their own parent (INV-02: the record's stated
                        # fact, no data predicate). A stated birth PLACE is
                        # not a disambiguator here -- the measured family
                        # sheet prints the village on every children row, so
                        # requiring the place to be absent let the dateless
                        # child's fact merge into the father's row and
                        # inherit his birth year and death (the measured
                        # identical-_STID father-as-own-child pair). A
                        # place that actually distinguishes the child would
                        # already have routed it through its own suffix
                        # machinery, so this branch only sees an agreeing or
                        # absent place. Leaving that mention on the
                        # same-named adult is what let a later subject
                        # visit re-read the adult's row and merge the
                        # parent's birth/death data onto the child node.
                        # The remaining clauses are structural
                        # bookkeeping, not a person-identity predicate: the
                        # fact and the consulted child row must BOTH state
                        # no birth year, and the fact must be the row's OWN name
                        # cell (`row_name_is_fact_subject`) -- without that,
                        # a bare name-only parent-cell fact on the same row
                        # (the register Father column T03 measured, whose
                        # fact is flagged False by registers.py) would claim
                        # the child's split identity and fuse its sex onto
                        # the child, the exact fusion the dropped death mark
                        # used to prevent. A fact carrying its own birth data
                        # (the parent's own row -- another same-named fact
                        # consulting the same entry -- must not be re-routed
                        # off its own identity) and a data-stating child row
                        # (routed through its own suffix machinery) are
                        # never claimed here. A bare name-only mention whose
                        # parent side resolves elsewhere (the T01 three-Jakobs
                        # shape) never reaches this branch at all:
                        # parent_suffix is not None.
                        identity_suffix = degenerate_suffix
                        # M080/S03 observability (slice verification): one
                        # name-free ledger line per split decision, ids and
                        # the machinery's own suffix only. The suffix carries
                        # the parent id ("distinct-from-{id}"), so a reviewer
                        # can trace the split without a name, place or
                        # document text crossing the line (INV-05).
                        logger.debug(
                            "[degenerate-split] action=split reason=dateless-same-name-child "
                            "parent=%s child_suffix=%s source=person_fact",
                            parent_person.id, degenerate_suffix,
                        )
                        logger.info(
                            "[depth %d] Degenerate same-name parent-child fact on %s: the record "
                            "names %s as child of itself (%s) -- routing the mention to the "
                            "distinct-from identity instead of the same-named adult.",
                            depth, document_url, fact_given, parent_person.display_name(),
                        )
                        break
        # M070/S04: reconcile a spouse mention with the subject's ALREADY
        # recorded spouse before minting. A wife named under two source
        # spellings can resolve to a fresh suffix because identity
        # resolution is order-dependent; when one agreeing recorded spouse
        # exists, reopen that node instead (positive data agreement only --
        # see _recorded_agreeing_spouse). An explicit extraction or
        # parent-pair suffix is evidence in its own right and is never
        # overridden here.
        if (
            not pf.identity_suffix
            and pf.identity_source != "parent-pair"
            and pf.document_url
        ):
            recorded_spouse = _recorded_agreeing_spouse(
                graph, person.id, fact_given, fact_surname,
                pf_birth_year, pf_birth_place, variant_table,
            )
            if recorded_spouse is not None:
                identity_suffix = _identity_suffix_for_recorded_spouse(
                    graph, recorded_spouse,
                )
                logger.debug(
                    "[spouse-reconcile] action=reuse-recorded-spouse "
                    "subject=%s spouse=%s field=fact",
                    person.id, recorded_spouse.id,
                )
        # M094/S01 T02 (R165): a dated death row names only the deceased, so
        # the identity it lands on must corroborate it before the death is
        # merged. Capture the same-named identities that exist BEFORE this
        # fact resolves: a fact that mints the identity is its only statement
        # (the M032 death-only split), so it needs no corroboration, while a
        # fact landing on an ALREADY recorded identity is exactly the
        # name-only attribution this guard exists for. Rare path: only a
        # death-stating fact pays the identity-index scan.
        preexisting_same_name_ids: set[str] = set()
        if pf.death_year or pf.death_place:
            preexisting_same_name_ids = {
                candidate.id
                for candidate in graph.existing_identities(
                    fact_given, fact_surname, variant_table,
                )
            }
        fact_person = graph.get_or_create_register_child(
            fact_given, fact_surname, variant_table, depth + 1,
            identity_suffix=identity_suffix,
            birth_date=pf.birth_year,
            birth_place=pf.birth_place,
            parent_pair=(
                tuple(_document_child_parent_pair(
                    document_child_parent_names.get((fact_given, fact_surname)),
                ))
            ),
            identity_anchor=pf.identity_anchor,
        )
        # M060/S02 provenance guard: a fact may only describe the person its
        # own source row names. When this fact is the row's own mention and
        # the row's leading ``Surname, Given`` cell parses to a different
        # canonical identity, no vital field it supplies is merged -- the
        # person node stays (INV-03: the rejected fact never drops the
        # person) with an explanatory note naming the withheld fields and the
        # source URL, and one name-free ledger line records the refusal.
        # Parent-cell facts are exempt (their evidence row is the child's);
        # the exemption, and why a missing or unparseable name cell is not
        # treated as agreement, live in
        # ``_fact_source_names_another_person``.
        foreign_row_fields = _fact_source_names_another_person(
            pf, fact_given, fact_surname, variant_table,
        )
        if foreign_row_fields:
            logger.debug(
                "[fact-provenance] action=withhold reason=source-row-names-other-person "
                "person=%s fields=%s pattern=person_fact",
                fact_person.id, ",".join(foreign_row_fields),
            )
            graph.merge_person_attrs(
                fact_person.id,
                notes=[
                    f"Withheld {', '.join(foreign_row_fields)} from this person: "
                    "the source row's own name cell names a different person "
                    f"(pattern person_fact, source {pf.document_url})"
                ],
            )
            continue
        # M063/S02 (finding 1): a BARE child-list row names nobody, so the
        # source-row guard above cannot see it -- ``_leading_name_cell_identity``
        # returns None for an empty surname cell and the fact passes through.
        # Yet the row is a sibling list from some OTHER family's sheet, and a
        # given name that collides with a spouse identity's fuses the
        # stranger's birth fact onto her: measured shape, a dataless wife 1
        # whose own compilation row states no birth data at all.
        #
        # The guard withholds the fact only when BOTH halves are structural:
        # the row this fact cites is a bare child-list row, AND the resolved
        # person already holds a spouse edge recorded from a DIFFERENT
        # document (a spouse identity whose own row is elsewhere). Then the
        # row cannot be hers -- it is a children list, not her own
        # ``Surname, Given`` row -- so the vital fields stay unmerged, the
        # person node stays with an INV-03 note (never dropped), and her
        # existing spouse edge is untouched. No name comparison, no
        # distance/similarity call: INV-02-safe.
        #
        # ``row_name_is_fact_subject`` keeps the sibling guard's exemption:
        # a parent-cell fact's evidence row is the CHILD's row by design, so
        # a bare child list there names the fact's subject legitimately and
        # must not be withheld.
        #
        # Default ON. The queue=None seam (the offline review replay) must
        # never read config at all -- tests/test_crawl_replay_seam.py pins
        # that invariant with an exploding stand-in -- so the gate
        # short-circuits on ``queue is None`` before touching it, and the
        # replay keeps the guard ON exactly as the live crawl does. A
        # queue-owning caller passes a real config; ``--no-childlist-row-
        # provenance`` (``config.childlist_row_provenance = False``) restores
        # the pre-M063 pass-through exactly.
        childlist_guard_on = (
            queue is None or config is None or config.childlist_row_provenance
        )
        if (
            childlist_guard_on
            and getattr(pf, "row_name_is_fact_subject", True)
            and _fact_row_is_bare_child_list(pf)
            and _fact_lands_on_recorded_spouse_identity(
                graph, fact_person.id, pf.document_url,
            )
        ):
            childlist_withheld_fields = [
                name for name in _FACT_EVIDENCE_FIELDS
                if getattr(pf, name, None)
            ]
            logger.debug(
                "[fact-provenance] action=withhold "
                "reason=bare-child-list-row-on-spouse-identity "
                "fields=%s pattern=person_fact",
                ",".join(childlist_withheld_fields),
            )
            graph.merge_person_attrs(
                fact_person.id,
                notes=[
                    f"Withheld {', '.join(childlist_withheld_fields)} from this "
                    "person: the source row is a bare child-list row (empty "
                    "surname cell, sibling context) from a document other than "
                    "the one recording this person's spouse "
                    f"(pattern person_fact, source {pf.document_url})"
                ],
            )
            continue
        # M094/S01 T02 (R165): death-row attribution guard. A dated death row
        # that names only the deceased (the columnar death register, or a
        # GEDLIST death line) cannot choose between two same-named identities
        # by name. Measured shape: the b.1809 father's 28 Dec 1864 death row
        # (event place "Neu Arcis", stated origin "Poland") merged onto his
        # b.1844 Neu Arcis son, and a 1973 Portland death line merged onto the
        # same node. The death may therefore only attach where a separate
        # statement corroborates the identity -- the row's origin column, its
        # own stated birth data, or its parent cells (the predicate owns the
        # three comparisons, INV-02 equality-only).
        #
        # The guard only fires for a fact landing on an identity that already
        # existed AND only when more than one same-named identity exists: a
        # single identity is not an ambiguity, so a death record naming only
        # that person attaches to it exactly as before (withholding there
        # would lose every ordinary single-identity death). A fact that mints
        # its own identity is that identity's only statement (the M032
        # death-only split / R099 death-event split keep working, so nothing
        # is dropped). A fact that states its own birth data beside the death
        # is self-identifying in the same way whenever the identity states
        # none of it yet -- the row is then the first statement about the
        # person name + data already resolved to, and its death rides on the
        # same record.
        death_target = fact_person
        death_withheld = False
        if (
            (pf.death_year or pf.death_place)
            and pf.bare_death_row
            and fact_person.id in preexisting_same_name_ids
            and len(preexisting_same_name_ids) > 1
        ):
            fact_key = person_identity_key(
                normalize_display_casing(fact_given),
                normalize_display_casing(fact_surname),
                variant_table,
            )
            parent_cell_names = (
                stated_parent_cells.get(
                    (fact_key.given, fact_key.surname, pf.identity_suffix), (),
                )
                if fact_key.is_matchable else ()
            )

            def _corroborates(person_id: str) -> bool:
                return graph.death_row_corroborates_identity(
                    person_id,
                    origin_place=pf.origin_birth_place,
                    stated_birth_year=pf.birth_year,
                    stated_birth_place=pf.birth_place,
                    parent_cell_names=parent_cell_names,
                    variant_table=variant_table,
                )

            corroborated = False
            if fact_person.birth_year or fact_person.birth_place:
                corroborated = _corroborates(fact_person.id)
            elif pf.birth_year or pf.birth_place:
                # First statement of this identity's birth data; the record
                # itself is the corroboration (see the comment above).
                corroborated = True
            else:
                # M094 review (required change 2): a pre-existing b-less
                # landing identity receiving a data-less death fact must
                # still consult the predicate. On a second read of the same
                # register (re-run/replay seams) the identity's recorded
                # parents/death already corroborate the row; skipping this
                # check routed the death onto a DIFFERENT same-named person
                # (leaving both carrying the identical death) or persisted a
                # false withhold note on an identity whose death is recorded.
                corroborated = _corroborates(fact_person.id)
            if not corroborated:
                corroborating = [
                    candidate
                    for candidate in graph.existing_identities(
                        fact_given, fact_surname, variant_table,
                    )
                    if candidate.id != fact_person.id and _corroborates(candidate.id)
                ]
                if len(corroborating) == 1:
                    # Exactly one other same-named identity is corroborated by
                    # this row: the death belongs to that person, not to the
                    # identity name-resolution defaulted to. One name-free
                    # ledger line (ids and reason code only, INV-05).
                    death_target = corroborating[0]
                    logger.debug(
                        "[death-attribution] action=%s reason=%s person=%s target=%s",
                        DEATH_ACTION_ROUTE, DEATH_REASON_ROUTE,
                        fact_person.id, death_target.id,
                    )
                else:
                    # No identity corroborates the row (the 1973 Portland
                    # class) or more than one does (ambiguous): the death
                    # stays unattributed. The person nodes stay with an
                    # INV-03 note; the death fields are never merged onto a
                    # name match.
                    #
                    # M094/S02 T02: unless the row is a same-named infant's
                    # death in the calendar year of one of the identities it
                    # corroborates. That is not an ambiguity the name cannot
                    # resolve; it is exactly the pairing the post-crawl
                    # birth/death fold makes by date, so the death is kept on
                    # the identity it resolved to (the b-less death identity
                    # ``_link_child_birth_death_records`` consumes) instead of
                    # being withheld to nothing -- the vanished-Johann shape.
                    #
                    # Crawl-order caveat: when the corroborated identity has
                    # not been minted yet at attribution time, this withholding
                    # cannot route; the post-crawl
                    # ``_reassign_impossible_death_events`` (which consults the
                    # death's origin once recorded) is the order-independent
                    # backstop for the same shape.
                    fold_partner = _same_year_infant_fold_partner(
                        fact_person, pf.death_year, corroborating,
                    )
                    if fold_partner is None:
                        # M094/S04: the cross-year infant (born one year,
                        # died the next) has no same-year partner; the
                        # register's origin column is still the positive
                        # statement that pairs it with the same-named birth
                        # identity inside the fold's window.
                        fold_partner = _origin_corroborated_fold_partner(
                            graph, fact_person, fact_given, fact_surname,
                            variant_table, pf.death_year, pf.origin_birth_place,
                        )
                    if fold_partner is not None:
                        death_target = fact_person
                        logger.debug(
                            "[death-attribution] action=%s reason=%s "
                            "person=%s target=%s",
                            DEATH_ACTION_KEEP,
                            DEATH_REASON_SAME_YEAR_INFANT_FOLD,
                            fact_person.id, fold_partner.id,
                        )
                    else:
                        death_withheld = True
                        death_target = fact_person
                        logger.debug(
                            "[death-attribution] action=%s reason=%s person=%s",
                            DEATH_ACTION_WITHHOLD, DEATH_REASON_NO_CORROBORATION,
                            fact_person.id,
                        )
        # M060/S03 (T02): remember what the document's own subject row
        # resolved to (identity machinery above: same-sheet suffix,
        # exact-suffix rejoin, degenerate same-name rule). Recorded after the
        # provenance guard, so a subject fact the row itself disowns never
        # anchors the relatives. ``subject_fact_states_own_birth_data`` is
        # the OWN-row predicate, deliberately not the D074 record-context
        # fallback: only the row's own statement is positive evidence about
        # which identity this document describes.
        if pf.is_subject and not subject_fact_ambiguous:
            if subject_fact_person is None:
                subject_fact_person = fact_person
                subject_fact_states_own_birth_data = (
                    pf.birth_year is not None or pf.birth_place is not None
                )
            elif fact_person.id != subject_fact_person.id:
                # A second subject row resolving elsewhere: the document's
                # anchor is ambiguous, so drop the signal entirely (see the
                # declaration above).
                subject_fact_person = None
                subject_fact_ambiguous = True
        # R016: per-field provenance for exactly the fields this
        # fact supplies. A field the fact carries but whose
        # evidence key is absent becomes an empty evidence_text --
        # the honest-gap case, still attributed to the document.
        fact_sources = {
            field_name: FactSource(
                pf.document_url, pf.evidence.get(field_name, ""),
                note=(pf.evidence_notes.get(field_name, "") if pf.evidence_notes else ""),
            )
            for field_name in _FACT_EVIDENCE_FIELDS
            if getattr(pf, field_name)
        }
        graph.merge_person_attrs(
            fact_person.id,
            birth_year=pf.birth_year,
            birth_place=pf.birth_place,
            death_year=(pf.death_year if death_target is fact_person and not death_withheld else None),
            death_place=(pf.death_place if death_target is fact_person and not death_withheld else None),
            sex=pf.sex,
            # M045/S01: a war-death remark states how the person died
            # without stating a dated death. ``death_context`` carries the
            # structured reading and ``death_kind`` the bare kind; both
            # stay None for a plain death. ``DeathContext.year`` is
            # deliberately NOT merged into ``death_year`` -- a missing
            # remark is a disappearance, not a dated death. First-wins
            # comes from merge_person_attrs' existing non-date scalar
            # path (a later differing context is silently ignored), with
            # provenance recorded through fact_sources.
            death_context=(pf.death_context if death_target is fact_person and not death_withheld else None),
            death_kind=(
                pf.death_context.kind
                if pf.death_context is not None
                and death_target is fact_person
                and not death_withheld
                else None
            ),
            # M094/S01 T03: the register's stated origin rides beside the
            # death it corroborates (a plain Person field, no statement),
            # so the post-crawl order-independent backstop can compare the
            # DEATH'S origin against a parent's birth place. Only recorded
            # when the death actually merged onto this identity here.
            death_origin_place=(
                pf.origin_birth_place
                if death_target is fact_person and not death_withheld
                else None
            ),
            # M062/S01: a children-row migration remark ("to Canada" /
            # "nach Caucasus") is where the person went, not a birthplace,
            # so it arrives as its own statement-backed field -- the row's
            # verbatim line is cited through fact_sources above.
            emigration_destination=pf.emigration_destination,
            # A DATED fragment ("m. <name>, 1910 to <destination>") also
            # states the year; it rides beside the destination as its own
            # statement-backed field, None for the whole-cell "to Canada"
            # shape that states no year.
            emigration_year=pf.emigration_year,
            fact_sources=fact_sources or None,
        )
        if death_target is not fact_person or death_withheld:
            # M094/S01 T02: the death did not land on the name-resolved
            # identity. Either it was routed onto the one same-named identity
            # the row corroborates (whose own birth origin/data/parentage is
            # the positive statement that the death is theirs), or it was
            # withheld from every identity because nothing corroborates the
            # name match. Both notes are name-free: ids, field names, the
            # pattern and the source URL only (INV-05).
            death_field_names = [
                name for name in ("death_year", "death_place", "death_context")
                if getattr(pf, name, None) is not None
            ]
            if death_withheld:
                graph.merge_person_attrs(
                    fact_person.id,
                    notes=[
                        f"Withheld {', '.join(death_field_names)} from this person: "
                        "the death record's origin, stated birth data and parent "
                        "cells do not corroborate this same-named identity "
                        f"(pattern person_fact, source {pf.document_url})"
                    ],
                )
            else:
                routed_sources = {
                    field_name: source
                    for field_name, source in fact_sources.items()
                    if field_name in ("death_year", "death_place", "death_context")
                }
                graph.merge_person_attrs(
                    death_target.id,
                    death_year=pf.death_year,
                    death_place=pf.death_place,
                    death_context=pf.death_context,
                    death_kind=(
                        pf.death_context.kind if pf.death_context is not None else None
                    ),
                    death_origin_place=pf.origin_birth_place,
                    fact_sources=routed_sources or None,
                    notes=[
                        "Death attributed from a same-named identity: the death "
                        "record's stated origin, birth data or parent cells "
                        "corroborate this identity "
                        f"(pattern person_fact, source {pf.document_url})"
                    ],
                )
        if pf.death_context is not None:
            logger.info(
                "[depth %d] War-death remark recognized on %s from %s: %s in %s%s.",
                depth, fact_person.display_name(), pf.document_url,
                pf.death_context.kind, pf.death_context.war,
                f" ({pf.death_context.year})" if pf.death_context.year else "",
            )
        violation = sanity.check_lifespan(fact_person)
        if violation:
            logger.warning("[depth %d] %s: %s", depth, fact_person.display_name(), violation.reason)
            graph.merge_person_attrs(fact_person.id, notes=[f"Sanity check: {violation.reason}"])
        # M042/S04: this fact may be the first place the person's birth data
        # is stated -- re-check edges recorded from an earlier, dateless
        # document, and withhold any that the new date makes impossible.
        _withhold_impossible_parent_child_edges(
            graph, fact_person, document_url, logger, depth,
        )

    # The BFS queue only stores (given, surname, depth) -- no
    # identity_suffix -- so `person` above was resolved back to
    # whichever identity is the *default* one for this name, not
    # necessarily the one this document is actually about, if this
    # name has already been split into multiple identities
    # elsewhere. Check this document's own account of the subject
    # (its husband/wife/child row matching this name) against
    # `person`'s already-recorded birth data before trusting any
    # relationship the *relatives* loop below builds directly from
    # `person`'s perspective as subject: a conflict here means this
    # document is very likely about a different same-named
    # individual, so those candidates are skipped for this visit
    # rather than attached to the wrong node. (parent_child_facts
    # and marriages below are unaffected -- both carry their own
    # per-side birth data and resolve every name independently
    # via resolve_identity_suffix, never relying on `person`
    # itself, so they're not vulnerable to this the same way.)
    subject_relationship_conflict: str | None = None
    # D050(a): which identity this document's subject-relative emission
    # anchors at. The visited subject resolved back to the *default*
    # identity under its name (the BFS queue stores no identity_suffix),
    # so when the document's own subject row states birth data that
    # positively conflicts with the default's recorded birth data, the
    # document is about a different same-named individual -- and the
    # sheet's spouse/sibling candidates must not anchor at the default.
    # Pre-M006 they were suppressed wholesale, which split the sheet
    # inconsistently: its parent-child facts and marriage still routed
    # through resolve_identity_suffix to the split-off identity while the
    # spouse edge was dropped entirely (the reproduction banked at
    # .gsd/exec/3dad0847). The gate routes instead: the subject row's
    # stated data resolves through resolve_identity_suffix (the D045
    # choke point) to the same split-off identity it already minted for
    # the subject fact one loop above (rejoin or fresh suffix -- one
    # canonical suffix, so every loop converges on one node), and the
    # relatives anchor there. Split, never merge (INV-02); the default
    # identity keeps its explanatory note and only the attachment moves
    # (INV-03); a non-conflicting document keeps the visited identity as
    # its anchor exactly as before (INV-01), and nothing here touches the
    # request budget (INV-04).
    #
    # M060/S03 (T02): the gate above only fires when the visited node's
    # recorded data POSITIVELY conflicts with the subject row. Two same-named
    # identities closer than CONFLICTING_YEAR_GAP_THRESHOLD (1882 vs 1888)
    # raise no conflict, yet the subject row's own birth data is an exact
    # match for an already-existing split-off identity -- and the facts loop
    # above has already routed that fact there. In that shape the document's
    # relatives must follow the fact, not the visited default: the anchor
    # becomes the identity the subject fact resolved to. The visited node
    # needs no INV-03 note here -- nothing was contradicted, and the
    # conflict branch above keeps owning the contradictory case.
    document_subject = person
    subject_fact = next((pf for pf in extraction.person_facts if pf.is_subject), None)
    if subject_fact is not None:
        # D074: a name-only subject row takes the record-context birth data
        # for its canonical name for BOTH the conflict check and the
        # rejoin-route resolution -- this name-only-subject-row shape is the
        # measured 15-of-22 wrong Jakob-Vennbrook verdicts.
        subject_birth_year = (
            subject_fact.birth_year if subject_fact.birth_year is not None else subject_fact.context_birth_year
        )
        subject_birth_place = (
            subject_fact.birth_place if subject_fact.birth_place is not None else subject_fact.context_birth_place
        )
        subject_relationship_conflict = graph.subject_visit_conflict(
            person.id, subject_birth_year, subject_birth_place,
        )
        if subject_relationship_conflict:
            subject_row_suffix = graph.resolve_identity_suffix(
                given, surname, variant_table, subject_birth_year, subject_birth_place,
                # M064/S03: a subject row built without provenance cannot mint a
                # competing identity from its unevidenced datapoint.
                source_less=_fact_carries_no_source_document(subject_fact.document_url),
            )
            if subject_row_suffix is not None:
                document_subject = graph.get_or_create_person(
                    given, surname, variant_table, depth + 1,
                    identity_suffix=subject_row_suffix,
                )
                logger.info(
                    "[depth %d] Subject row on %s conflicts with %s's recorded birth "
                    "data (%s); routing this document's relatives to the distinct "
                    "same-named identity %s.",
                    depth, document_url, person.display_name(),
                    subject_relationship_conflict, document_subject.display_name(),
                )
                # M042/S03 (A2): extraction ran with the SEARCHED person's
                # birth data, so a register's sibling derivation selected the
                # searched family's parent pair -- and those candidates would
                # now be attached to the ROUTED identity, the other family.
                # The routed identity is the one whose stated data this
                # document's subject row carries, so re-run the same pass with
                # that data and use ITS relatives for this visit. The smallest
                # change that lets only the register (and any other
                # birth-data-scoped derivation) see the routed identity: every
                # other extraction output is unchanged by the birth data and
                # is ignored here.
                relative_candidates = extract_relatives(
                    text, given, surname, document_url,
                    subject_birth_year=subject_birth_year,
                    subject_birth_place=subject_birth_place,
                    cache_dir=parsed_cache_dir,
                ).relatives
            else:
                # Defensive fallback: a conflict was detected but no split
                # identity could be resolved from the row's stated data
                # (not reachable with the current predicates -- both
                # dispositions compare the same two stated values). Keep
                # the pre-M006 disposition -- withhold the sheet's
                # subject-relative candidates entirely (below).
                logger.warning(
                    "[depth %d] Not linking relatives to %s from %s: %s",
                    depth, person.display_name(), document_url, subject_relationship_conflict,
                )
            graph.merge_person_attrs(
                person.id,
                notes=[
                    f"Relatives from {document_url} not linked to this person: "
                    f"{subject_relationship_conflict} -- likely a different same-named "
                    "person's document."
                ],
            )
        else:
            routed_anchor = _subject_row_relative_anchor(
                person, subject_fact_person, subject_fact_states_own_birth_data,
            )
            if routed_anchor is not None:
                # No contradiction, but the subject row's own birth data names
                # a distinct same-named identity (an exact-suffix rejoin, or a
                # split this same fact's conflict minted). Anchor this
                # document's relatives there -- the same anchor the facts loop
                # used for the subject row itself. The relative list is
                # re-derived with the subject row's stated data, exactly as the
                # conflict branch does, so a register's data-scoped sibling
                # derivation sees the right family; every other extraction
                # output is unchanged by the birth data and is ignored here.
                document_subject = routed_anchor
                logger.info(
                    "[depth %d] Subject row on %s states its own birth data (%s), which "
                    "resolves to the distinct same-named identity %s; routing this "
                    "document's relatives there instead of %s.",
                    depth, document_url,
                    subject_birth_year or subject_birth_place,
                    document_subject.display_name(), person.display_name(),
                )
                relative_candidates = extract_relatives(
                    text, given, surname, document_url,
                    subject_birth_year=subject_birth_year,
                    subject_birth_place=subject_birth_place,
                    cache_dir=parsed_cache_dir,
                ).relatives

    # Parent-child pairs pulled directly off a family sheet, not
    # tied to whichever family member the crawl subject matched --
    # this is what lets both parents get linked to every child
    # from a single visit, instead of only the parent who happens
    # to be the subject. Processed before the relatives loop below
    # (which includes sibling/spouse candidates) so a structural
    # parent-child link gets first claim on any pair: when a name
    # collision (e.g. a son named after his father) makes the same
    # Person node look like both someone's parent and someone's
    # sibling, the parent-child link is the one that becomes real
    # GEDCOM FAM structure, while a conflicting sibling/spouse
    # candidate only ever becomes a NOTE anyway -- so it should be
    # the one that loses the tie, not whichever happened to be
    # processed first.
    # M050/S04 T04: a register father cell states his child's mother on
    # every row, and the rows disagree -- the wife's married/maiden
    # surnames, a spelling variant, or the father's own mother. Precompute
    # which non-wife mother cells a second row for the same child and
    # father agrees on; that is the only corroboration that admits a
    # non-spouse mother cell.
    corroborated_mother_cells = _corroborated_mother_cells(
        extraction.parent_child_facts, variant_table,
    )
    # M085/S01 (FR-02): canonical identities of the CHILD sides this
    # document actually enqueued at depth+1. The derived-subject block after
    # this loop consults it: a within-reach child is already being searched
    # by the ordinary walk, and re-enqueuing it at terminal depth would
    # suppress its own descendants' search (D264).
    enqueued_children: set[tuple[str, str]] = set()
    # Every child identity whose parent-child edge THIS document actually
    # recorded -- i.e. one that reached the final enqueue tuple below. A
    # child whose edge was withheld or rejected never reaches that tuple;
    # its row did not establish the relationship, so deriving a search name
    # from it would be a guess (INV-02) and would walk a person the engine
    # just declined to link (INV-03). Derivation therefore requires positive
    # linkage from this hit.
    linked_children: set[tuple[str, str]] = set()
    # A dateless same-named child of a parent is minted once, under
    # distinct-from-{parent}; record that suffix so the sibling loop below
    # resolves the same child instead of minting a second place-suffixed
    # identity. A second, different suffix for the same name marks the
    # document's use ambiguous, and the sibling loop keeps its historic
    # resolution.
    dateless_same_name_child_suffixes: dict[
        tuple[str, str], tuple[str, str | None] | None
    ] = {}
    # The two facts of one family sheet state the same couple with the
    # parent/co-parent cells swapped. Reuse the first fact's resolved
    # parent nodes for the second so a same-named parent duplicated by an
    # unrelated fact (the grandparent rows) cannot key the child's
    # distinct-from suffix to two different parent ids.
    resolved_parent_pairs: dict[tuple, dict[str, Person]] = {}
    # M097/S01 (R188): the parent/spouse pairs this row proves are NOT its
    # child's couple. The parent-child half is rejected by the ordinary
    # sanity gate below; this map carries the reason to the relatives loop so
    # the SAME row's spouse candidate cannot marry the two name-only cells.
    # Keyed by the two resolved person ids, so no name is compared here
    # (INV-02).
    withheld_parent_spouse_pairs: dict[frozenset[str], str] = {}
    for pcf in extraction.parent_child_facts:
        # A partially-named side (exactly one usable name part) carries its
        # explicit parts from extraction; the display name alone loses the
        # empty part to split_full_name's single-token rule. The side may
        # source this edge only through its name-independent source anchor
        # (extraction's block+row identifier), which is what resolves it to
        # that row's own Person instead of minting a fresh placeholder node
        # and what keeps two placeholder rows apart. No anchor, no edge
        # (INV-02: the person stays, the unprovable edge is withheld).
        parent_given, parent_surname = (
            pcf.parent_explicit_parts or split_full_name(pcf.parent_name)
        )
        child_given, child_surname = (
            pcf.child_explicit_parts or split_full_name(pcf.child_name)
        )
        if not (parent_given or parent_surname):
            continue
        if not (child_given or child_surname):
            continue
        if not (parent_given and parent_surname) and not pcf.parent_identity_anchor:
            continue
        if not (child_given and child_surname) and not pcf.child_identity_anchor:
            continue
        parent_key = person_identity_key(parent_given, parent_surname, variant_table)
        child_key = person_identity_key(child_given, child_surname, variant_table)

        # Each side carries its own birth data (extraction.py), so
        # both can be resolved independently here -- checked against
        # whatever's already recorded under that name, the same way
        # the person_facts loop above does -- without depending on
        # some other fact processed earlier/later in this same
        # document to have already resolved (and correctly kept
        # track of) it.
        # D074: each side's identity resolution reads its own row data when
        # stated, else the record-context data extraction attached for that
        # canonical name (identity routing only; the merge below keeps own
        # data only).
        parent_birth_year = pcf.parent_birth_year if pcf.parent_birth_year is not None else pcf.parent_context_birth_year
        parent_birth_place = pcf.parent_birth_place if pcf.parent_birth_place is not None else pcf.parent_context_birth_place
        co_parent_birth_year = (
            pcf.co_parent_birth_year if pcf.co_parent_birth_year is not None
            else pcf.co_parent_context_birth_year
        )
        co_parent_birth_place = (
            pcf.co_parent_birth_place if pcf.co_parent_birth_place is not None
            else pcf.co_parent_context_birth_place
        )
        child_birth_year = pcf.child_birth_year if pcf.child_birth_year is not None else pcf.child_context_birth_year
        child_birth_place = pcf.child_birth_place if pcf.child_birth_place is not None else pcf.child_context_birth_place

        # M050/S04 T04 (couple-first): a register row names its father and
        # mother in separate, independently-spelled cells. Resolve the
        # father side FIRST when the fact's own parent cell is the mother,
        # so the mother cell can be reconciled against the couple before a
        # new identity is minted. Every other fact keeps the historical
        # parent-first order untouched.
        # M050/S04 T05 (generation): a register row states only a bare
        # father given name, and one such name can cover a father and his
        # same-named son. The father is therefore chosen through the mother
        # cell (her recorded spouse is the father generation) before either
        # side is resolved -- from BOTH register-fact directions, because the
        # father-side and mother-side facts of one row must agree.
        mother_cell_side: str | None = None
        if pcf.parent_cell_origin == "register" and pcf.parent_sex == "F":
            mother_cell_side = "parent"
        elif pcf.parent_cell_origin == "register" and pcf.parent_sex == "M":
            mother_cell_side = "co_parent"
        mother_withhold_code: str | None = None
        mother_withhold_reason: str | None = None
        # M091/S03: a register row's co-parent cell can be POSITIVELY rejected
        # by the couple-first rule (unreconciled spelling, grandmother, an
        # impossible childbearing window).  The id pair already drops such a
        # cell (``co_parent_person`` is None); the statement pair must drop it
        # too, because the row's rejected reading is not this couple's stated
        # family and must never drive a parent-pair split (the existing
        # ``mother_withhold_reason``/``father_withhold_reason`` resolver gating
        # encodes the same rule for the fact's own parent side).
        co_parent_cell_withheld = False
        mother_person: Person | None = None
        father_withhold_code: str | None = None
        father_withhold_reason: str | None = None
        father_generation_candidates: tuple[Person, ...] = ()
        father_person: Person | None = None

        if mother_cell_side is not None:
            if mother_cell_side == "parent":
                mother_name = pcf.parent_name
                mother_birth_year, mother_birth_place = parent_birth_year, parent_birth_place
                # The father is the co-parent cell of this fact (absent in a
                # malformed row: then there is no father to resolve).
                father_cell_name = pcf.co_parent_name or ""
                father_cell_given, father_cell_surname = (
                    split_full_name(father_cell_name)
                    if father_cell_name.strip() else ("", "")
                )
            else:
                mother_name = pcf.co_parent_name
                mother_birth_year, mother_birth_place = co_parent_birth_year, co_parent_birth_place
                father_cell_given, father_cell_surname = parent_given, parent_surname
            (
                father_person, father_withhold_code, father_withhold_reason,
                father_generation_candidates,
            ) = _register_father_cell_generation_resolution(
                graph, father_cell_given, father_cell_surname, mother_name,
                child_given, child_surname, child_birth_year, variant_table,
            )
            if father_person is None and father_withhold_code is None:
                # Zero or one same-named identity: the ordinary resolution.
                father_person = _resolve_named_person(
                    graph,
                    pcf.co_parent_name if mother_cell_side == "parent" else pcf.parent_name,
                    co_parent_birth_year if mother_cell_side == "parent" else parent_birth_year,
                    co_parent_birth_place if mother_cell_side == "parent" else parent_birth_place,
                    variant_table, depth, subject_id=person.id,
                )
            if mother_cell_side == "parent":
                # The father is the co-parent cell of this fact; the mother
                # is the fact's own parent side, resolved below through his
                # couple.
                parent_person: Person | None = None
                co_parent_person: Person | None = father_person
            else:
                parent_person = father_person
                co_parent_person = None
        else:
            # M070/S04: a child's parent cell that names the subject's
            # already-recorded spouse is that spouse -- reconcile before
            # minting, exactly as the person-fact/candidate/marriage paths
            # do. Without this the mother cell of the subject's own child
            # mints the second wife node the family sheet already recorded.
            recorded_spouse = _recorded_agreeing_spouse(
                graph, person.id, parent_given, parent_surname,
                parent_birth_year, parent_birth_place, variant_table,
            )
            if recorded_spouse is not None:
                parent_person = recorded_spouse
                logger.debug(
                    "[spouse-reconcile] action=reuse-recorded-spouse "
                    "subject=%s spouse=%s field=parent-cell",
                    person.id, recorded_spouse.id,
                )
            else:
                parent_person = graph.get_or_create_person(
                    parent_given, parent_surname, variant_table, depth + 1,
                    identity_suffix=(
                        graph.resolve_identity_suffix(
                            parent_given, parent_surname, variant_table, parent_birth_year, parent_birth_place,
                            # M064/S03: a parent-child fact without provenance
                            # cannot mint from its unevidenced datapoint.
                            source_less=_fact_carries_no_source_document(pcf.document_url),
                        )
                        or graph.resolve_exact_birth_year_variant(
                            parent_given, parent_surname, variant_table, parent_birth_year,
                        )
                    ),
                    identity_anchor=pcf.parent_identity_anchor,
                )
            # M042/S04 parent pair: the record's OWN other parent for this
            # child (extraction attaches it to every fact). Resolved with its
            # own stated data -- never by bare name -- so the pair is a real,
            # data-backed signal rather than a spelling coincidence.
            co_parent_person = _resolve_named_person(
                graph,
                pcf.co_parent_name,
                co_parent_birth_year,
                co_parent_birth_place,
                variant_table,
                depth,
                subject_id=person.id,
            )

        if mother_cell_side is not None:
            father_identities: tuple[Person, ...] = (
                father_generation_candidates
                or ((father_person,) if father_person is not None else ())
            )
            father_cell_label = (
                father_person.display_name() if father_person is not None
                else f"{father_cell_given} {father_cell_surname}".strip()
            )
            if father_withhold_reason is not None:
                # An ambiguous father generation leaves nothing to anchor the
                # mother cell's couple against; the whole fact is withheld
                # below, so do not mint (or reconcile) either side. The
                # ambiguity itself means no candidate's recorded wife is this
                # mother cell, so the cell conflicts with every one of them.
                mother_person: Person | None = None
                mother_code: str | None = None
                mother_reason: str | None = None
                mother_cell_conflicts = True
            else:
                mother_person, mother_code, mother_reason = _register_mother_cell_resolution(
                    graph, child_birth_year, mother_name, mother_birth_year, mother_birth_place,
                    father_person, variant_table, depth,
                    corroborated_mother_cells.get(
                        _mother_corroboration_key(pcf, variant_table), set(),
                    ),
                )
                mother_cell_conflicts = mother_code == MOTHER_WITHHOLD_UNRECONCILED
            # M060/S04 T02: the row's mother cell can name a family DISTINCT
            # from the recorded father's -- the married-name spelling
            # (``Quirlbach, Dorothea``) beside a recorded wife under another
            # surname. The row then states a second family of a same-named
            # father whose fusion M061 resolves, so the WHOLE parent pair is
            # withheld (linking father-only would be that guess) and the
            # child keeps a reviewable note. The "only member" half of the
            # condition is checked below, once the child node exists.
            second_family_shape = (
                mother_cell_conflicts
                and _states_distinct_second_family(
                    graph, father_cell_given, father_cell_surname,
                    father_identities, mother_name, variant_table,
                )
            )
            if mother_cell_side == "parent":
                # This fact IS the mother edge: a withheld cell blocks it.
                parent_person = mother_person
                mother_withhold_code = mother_code
                mother_withhold_reason = mother_reason
                co_parent_cell_withheld = father_withhold_code is not None
            else:
                # The father-side fact builds no mother edge; a withheld
                # mother cell is simply not offered as a co-parent pair
                # (never minted as a fresh identity from a bare spelling).
                co_parent_person = mother_person if mother_code is None else None
                co_parent_cell_withheld = mother_code is not None
                if second_family_shape and father_withhold_reason is None:
                    # A distinct second family of the same-named father: the
                    # father cell cannot be honoured on its own either.
                    father_withhold_code = FATHER_WITHHOLD_SECOND_FAMILY
                    father_withhold_reason = mother_reason
        else:
            second_family_shape = False
            father_identities = ()
            father_cell_label = ""

        if (
            mother_cell_side is None
            and mother_withhold_reason is None
            and father_withhold_reason is None
        ):
            pair_key = _family_sheet_parent_pair_key(pcf)
            cached_pair = resolved_parent_pairs.get(pair_key)
            if cached_pair is not None:
                cached_parent = cached_pair.get(normalize_name(pcf.parent_name))
                if cached_parent is not None:
                    parent_person = cached_parent
                if pcf.co_parent_name:
                    cached_co_parent = cached_pair.get(
                        normalize_name(pcf.co_parent_name)
                    )
                    if cached_co_parent is not None:
                        co_parent_person = cached_co_parent
            if parent_person is not None and co_parent_person is not None:
                resolved_parent_pairs[pair_key] = {
                    normalize_name(pcf.parent_name): parent_person,
                    normalize_name(pcf.co_parent_name or ""): co_parent_person,
                }

        fact_parent_pair_ids: tuple[str, ...] | None = None
        if (
            co_parent_person is not None
            and parent_person is not None
            and co_parent_person.id != parent_person.id
        ):
            fact_parent_pair_ids = tuple(sorted({parent_person.id, co_parent_person.id}))
        # M091/S02: the row's own reading of its two parent cells, as
        # comparable statements (canonical name + the ROW's stated birth
        # year/place -- never the D074 record-context fallback, which is
        # identity-routing metadata rather than what the row states). The
        # split comparison below is statement-vs-statement whenever both
        # sides are complete; fewer than two matchable cells is never a
        # pair, so None keeps the pre-M042 single-parent fallback exactly.
        #
        # Assembled HERE -- before the primary child-identity-suffix
        # computation -- so the primary resolver call sees the same complete
        # record contract as the third-parent-rejection split below.
        fact_parent_pair_statements = None
        if (
            pcf.co_parent_name
            and parent_person is not None
            and not co_parent_cell_withheld
            and mother_withhold_reason is None
            and father_withhold_reason is None
        ):
            co_parent_given, co_parent_surname = split_full_name(pcf.co_parent_name)
            pair_statements = tuple(
                statement for statement in (
                    build_parent_statement(
                        parent_given, parent_surname,
                        pcf.parent_birth_year, pcf.parent_birth_place,
                        variant_table,
                    ),
                    build_parent_statement(
                        co_parent_given, co_parent_surname,
                        pcf.co_parent_birth_year, pcf.co_parent_birth_place,
                        variant_table,
                    ),
                )
                if statement is not None
            )
            if len(pair_statements) >= 2:
                fact_parent_pair_statements = pair_statements
        # M091/S02: the row's parent PAIR belongs to the primary
        # child-identity computation below, so that one row's father-side and
        # mother-side facts resolve to ONE shared child identity (the
        # pair-atomic gate in the resolver). The single exception is a row
        # whose mother cell had to pick the father's generation among
        # same-named identities (M050/S04): that row CORRECTS an earlier
        # attachment, and its repair -- withhold the stale same-named father
        # edge and the mother edge of the stale couple, then link this row's
        # pair -- needs the child to stay on the identity it already has.
        # Handing the RESOLVED-ID pair to the primary call there can mint a
        # duplicate same-named child instead of repairing one (INV-02), so
        # that half stays withheld for every generation-correcting row.
        #
        # M091/S03: the row's STATEMENT pair is different -- it is symmetric
        # and name-derived (both facts carry the same two parent-cell
        # names), so it cannot depend on which side's co-parent cell resolved
        # into an id. It reaches the primary site for a generation-correcting
        # row, so both facts of the row resolve to the SAME child identity
        # (the statement-atomic gate in the resolver) instead of each taking
        # the historic single-parent path.
        #
        # A row that is actually REPAIRING an existing wrong-generation
        # attachment is the one case where the statement pair must stay
        # withheld: once the earlier couple is complete on the child, the
        # statement-atomic gate would split that pair onto a fresh node and
        # leave the stale one in place -- a duplicate same-named child, not a
        # repair (INV-02). The predicate reads the child identities already
        # carrying an edge from another generation of the selected father;
        # the repair below then moves the pair onto the identity it already
        # owns, exactly as before this slice.
        corrects_stale_father_generation = _has_stale_father_generation_edge(
            graph, child_given, child_surname, father_person,
            father_generation_candidates, variant_table,
        )
        primary_parent_pair_ids: tuple[str, ...] | None = None
        primary_parent_pair_statements = (
            None if corrects_stale_father_generation
            else fact_parent_pair_statements
        )
        if not father_generation_candidates:
            primary_parent_pair_ids = fact_parent_pair_ids
        # child_identity_suffix (set when this child shares a name
        # with the husband/wife/a grandparent in this same sheet)
        # keeps them a distinct Person here even though parent_person
        # was just looked up under the identical (given, surname).
        # resolve_child_identity_suffix_for_parent_conflict catches
        # a case the birth-year/place check alone misses: two
        # different same-named children (e.g. cousins named after
        # the same grandparent) born close enough together to fall
        # within that check's typo tolerance, but whose already-
        # recorded parents make clear they're not the same child.
        # M069/S01: the same agreeing-default drop for a document-derived
        # child suffix, before the graph's own conflict resolution runs.
        pcf_extraction_suffix = pcf.child_identity_suffix
        if pcf.child_identity_source != "parent-pair":
            pcf_extraction_suffix = graph.resolve_extraction_suffix(
                child_given, child_surname, variant_table,
                pcf.child_birth_year, pcf.child_birth_place,
                pcf.child_identity_suffix,
            )
        # A withheld parent cell is known NOT to be this child's parent, so
        # it must never drive a parent-conflict split. Resolved only when the
        # two suffix sources above are absent, exactly as the former
        # ``or``-chain short-circuit did -- it is a pure read of graph state.
        primary_child_suffix = pcf_extraction_suffix or graph.resolve_identity_suffix(
            child_given, child_surname, variant_table, child_birth_year, child_birth_place,
            # M064/S03: the same source-less mint guard for the child side.
            source_less=_fact_carries_no_source_document(pcf.document_url),
        )
        parent_conflict_suffix = None
        if (
            primary_child_suffix is None
            and parent_person is not None
            and mother_withhold_reason is None
            and father_withhold_reason is None
        ):
            parent_conflict_suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
                child_given, child_surname, variant_table, parent_person.id,
                child_birth_year, child_birth_place,
                parent_pair_ids=primary_parent_pair_ids,
                parent_pair_statements=primary_parent_pair_statements,
            )
            # M091/S02: the primary pair-aware split is a decision about a
            # person's identity, so it is reviewable in the run log exactly
            # like the third-parent-rejection split below -- one line per new
            # pair identity, naming the pair's size rather than its people.
            # M091/S03: a split reached with the statement pair alone (a
            # generation-correcting row keeps the resolved-id pair withheld)
            # logs the same way, stating the symmetric pair's size instead.
            if parent_conflict_suffix is not None:
                if primary_parent_pair_ids is not None:
                    logger.info(
                        "[depth %d] Parent pair on %s splits child %s onto its own "
                        "identity: the record states a different parent pair (%d ids) "
                        "than the recorded couple; both parent-side facts of the row "
                        "share this identity.",
                        depth, document_url, pcf.child_name,
                        len(primary_parent_pair_ids),
                    )
                elif primary_parent_pair_statements is not None:
                    logger.info(
                        "[depth %d] Parent pair on %s splits child %s onto its own "
                        "identity: the record states a different parent pair (%d "
                        "statements) than the recorded couple; both parent-side "
                        "facts of the row share this identity.",
                        depth, document_url, pcf.child_name,
                        len(primary_parent_pair_statements),
                    )
        child_identity_suffix = primary_child_suffix or parent_conflict_suffix
        # Both parent-side facts of one family sheet must mint the SAME
        # child identity. The normal child suffix above can route one side
        # to its stated birth place (when the graph's default identity under
        # the name is an unrelated same-named person) while the other side
        # resolves the child onto its same-named parent. The parent-cell
        # name equality plus a dateless child row is the record's own
        # structural evidence that the child is a distinct same-named
        # person; anchor both facts on the father/co-parent's
        # ``distinct-from-{id}`` suffix. An extraction-supplied suffix is a
        # stronger document-local signal and is never overridden.
        if (
            pcf_extraction_suffix is None
            and mother_withhold_reason is None
            and father_withhold_reason is None
        ):
            degenerate_suffix = _dateless_same_name_child_parent_suffix(
                graph, child_given, child_surname, variant_table,
                parent_person, co_parent_person, child_birth_year,
            )
            if degenerate_suffix is not None:
                child_identity_suffix = degenerate_suffix
                dateless_key = (
                    normalize_name(child_given), normalize_name(child_surname),
                )
                dateless_entry = (
                    degenerate_suffix,
                    normalize_place(child_birth_place) if child_birth_place else None,
                )
                if dateless_key not in dateless_same_name_child_suffixes:
                    dateless_same_name_child_suffixes[dateless_key] = dateless_entry
                elif dateless_same_name_child_suffixes[dateless_key] != dateless_entry:
                    dateless_same_name_child_suffixes[dateless_key] = None
        # M070/S04: the "child" side can itself be the subject's recorded
        # spouse (the wife's own parents listed on the husband's sheet);
        # reconcile before minting so a second spelling does not duplicate
        # her.
        recorded_child_spouse = _recorded_agreeing_spouse(
            graph, person.id, child_given, child_surname,
            child_birth_year, child_birth_place, variant_table,
        )
        if recorded_child_spouse is not None:
            child_person = recorded_child_spouse
            child_identity_suffix = _identity_suffix_for_recorded_spouse(
                graph, recorded_child_spouse,
            )
        else:
            child_person = graph.get_or_create_register_child(
                child_given, child_surname, variant_table, depth + 1,
                identity_suffix=child_identity_suffix,
                birth_date=pcf.child_birth_year,
                birth_place=pcf.child_birth_place,
                parent_pair=_stated_parent_pair_parts(pcf),
                identity_anchor=pcf.child_identity_anchor,
            )
        # M061/S03: the positive counterpart of the withhold ledger below --
        # a mother cell written under the father's surname that the wife's
        # given name and childbearing window reconciled. Name-free (ids and
        # the reason only), so the decision is reviewable without re-running
        # the row, exactly like the withhold line.
        if (
            mother_person is not None
            and mother_withhold_reason is None
            and father_person is not None
            and _is_married_name_cell(
                father_person, mother_name, mother_person, variant_table,
            )
        ):
            logger.debug(
                "[mother-cell] father=%s child=%s mother=%s decision=admit "
                "reason=married-name-window",
                father_person.id, child_person.id, mother_person.id,
            )
        # M060/S04 T02: the second-family note claims the source names a
        # DISTINCT family, so it only holds when the child is the family's
        # single recorded member. A child already recorded (or recorded
        # beside a sibling) under the same father is a member of THAT family
        # -- keep the historic behaviour and its ordinary note.
        second_family_isolation = (
            second_family_shape
            and _is_only_member_of_stated_family(
                graph, child_person,
                father_identities
                or ((father_person,) if father_person is not None else ()),
            )
        )
        if (
            second_family_shape
            and not second_family_isolation
            and mother_withhold_reason is not None
            and father_withhold_code == FATHER_WITHHOLD_SECOND_FAMILY
        ):
            # A populated family is not a second one: restore the father-only
            # link the row's father cell states (today's behaviour).
            father_withhold_code = None
            father_withhold_reason = None
        if father_withhold_reason is not None or mother_withhold_reason is not None:
            # INV-03: the rejected edge keeps the child (and the existing
            # node the cell resolved to, when there is one) with an
            # explanatory note; the person is never dropped.
            withhold_reason = (
                father_withhold_reason if father_withhold_reason is not None
                else mother_withhold_reason
            )
            withhold_code = (
                father_withhold_code if father_withhold_reason is not None
                else mother_withhold_code
            )
            if parent_person is not None:
                withheld_label = parent_person.display_name()
            elif father_withhold_reason is not None:
                withheld_label = father_cell_label or "the stated father"
            else:
                withheld_label = "the stated mother"
            logger.info(
                "[depth %d] Not linking %s as parent of %s: %s",
                depth, withheld_label, child_person.display_name(), withhold_reason,
            )
            if second_family_isolation:
                withheld_note = _second_family_isolation_note(
                    child_person, father_cell_label, mother_name, pcf.document_url,
                )
                logger.debug(
                    "[mother-cell] father=%s child=%s decision=withhold "
                    "reason=%s",
                    father_person.id if father_person is not None else None,
                    child_person.id, FATHER_WITHHOLD_SECOND_FAMILY,
                )
            else:
                withheld_note = (
                    f"Not linked as parent-child to {child_person.display_name()}: "
                    f"{withhold_reason} "
                    f"(pattern family_sheet_parent_child_fact, source {pcf.document_url})"
                )
            graph.merge_person_attrs(child_person.id, notes=[withheld_note])
            if parent_person is not None:
                graph.merge_person_attrs(parent_person.id, notes=[withheld_note])
            elif second_family_isolation and father_person is not None:
                # A mother-side fact has no parent node to carry the note;
                # the father identity is the reviewable anchor (M061 links
                # this child once he is split).
                graph.merge_person_attrs(father_person.id, notes=[withheld_note])
            if father_withhold_reason is not None:
                logger.debug(
                    "[father-cell] candidates=%s child=%s decision=withhold reason=%s",
                    [candidate.id for candidate in father_generation_candidates],
                    child_person.id, withhold_code,
                )
            elif not second_family_isolation:
                logger.debug(
                    "[mother-cell] father=%s child=%s decision=withhold reason=%s",
                    father_person.id if father_person is not None else None,
                    child_person.id, withhold_code,
                )
            continue
        if parent_person is None:
            # Unusable parent cell name: nothing to link (the ordinary path
            # refuses it the same way).
            continue
        if parent_person.id == child_person.id or (
            co_parent_person is not None
            and co_parent_person.id == child_person.id
        ):
            # A person cannot be their own parent. Both sides of THIS
            # parent-child fact resolved to one node, and the record named
            # the same canonical person on both sides -- that collapse is
            # the record's positive structural statement that two distinct
            # same-named people are in play (the data-less infant mention
            # and the adult it was named after): the machinery's existing
            # "distinct-from-{id}" suffix keeps them apart, and the parent-
            # child edge is still built through the ordinary sanity/structural
            # gates below. Only a genuinely degenerate, non-same-named pair
            # keeps the old skip (T02).
            #
            # M080/S03 extends the collapse to the CO-PARENT: a family
            # sheet states each child under both parents, and the
            # mother-side fact of a dateless same-named child resolves the
            # child cell to the default identity the father-side fact just
            # used -- i.e. to the child's own father, not to the mother.
            # Without this arm the mother edge stayed on the father node
            # (the measured @I16@/@I278@ pair survived via the mother's
            # FAMC even after the father edge was withheld). Splitting on
            # the co-parent's id mints the SAME distinct-from-{father}
            # identity the father-side arm mints, so both edges land on
            # one child node.
            same_named_parent = (
                parent_person
                if parent_person.id == child_person.id
                else co_parent_person
            )
            degenerate_suffix = graph.resolve_degenerate_same_name_child_suffix(
                same_named_parent.id, child_given, child_surname, variant_table,
            )
            if degenerate_suffix is None:
                continue  # guard against a genuinely degenerate same-identity parent/child pair
            logger.info(
                "[depth %d] Degenerate same-name parent-child fact on %s: %s named a "
                "same-named child -- routing the child side to the distinct identity "
                "instead of skipping the edge.",
                depth, document_url, same_named_parent.display_name(),
            )
            child_person = graph.get_or_create_person(
                child_given, child_surname, variant_table, depth + 1,
                identity_suffix=degenerate_suffix,
            )

        # The parent's own birth data (e.g. a grandparent, who --
        # unlike husband/wife/children -- has no other pathway that
        # records their vital facts) was used above only to decide
        # identity_suffix; persist it here too, or it's lost even
        # though it was right there. The child's own facts are
        # already merged by the person_facts loop above, but doing
        # it again here is harmless (same values, no new conflict).
        # Each merge cites this fact's document per supplied field
        # (R016). A side cites its own isolated row where the builder
        # supplied one (D030: the row where a row is isolable) and the
        # fact's snippet otherwise. Each side's sources are built once
        # per fact and reused by every merge of it below, so an identity
        # the edge is re-routed to is cited exactly like the first one.
        parent_source_text = pcf.parent_evidence_text or pcf.evidence_snippet
        child_source_text = pcf.child_evidence_text or pcf.evidence_snippet
        parent_birth_sources = _birth_sources(
            pcf.document_url, pcf.parent_birth_year, pcf.parent_birth_place,
            parent_source_text, pcf.evidence_note,
        )
        child_birth_sources = _birth_sources(
            pcf.document_url, pcf.child_birth_year, pcf.child_birth_place,
            child_source_text, pcf.evidence_note,
        )
        graph.merge_person_attrs(
            parent_person.id,
            birth_year=pcf.parent_birth_year, birth_place=pcf.parent_birth_place,
            fact_sources=parent_birth_sources,
        )
        graph.merge_person_attrs(
            child_person.id,
            birth_year=pcf.child_birth_year, birth_place=pcf.child_birth_place,
            fact_sources=child_birth_sources,
        )
        # M042/S04: new birth data on either side may make an edge recorded
        # from an earlier dateless document impossible -- withhold it.
        _withhold_impossible_parent_child_edges(graph, parent_person, pcf.document_url, logger, depth)
        _withhold_impossible_parent_child_edges(graph, child_person, pcf.document_url, logger, depth)

        # M050/S04 T05: one child cannot have two same-named fathers. When
        # this row's mother cell positively identifies which generation the
        # father is, an earlier edge to the other same-named identity is the
        # fusion this slice removes -- withhold it (INV-03: the edge, never
        # the person) instead of recording a second father.
        if father_generation_candidates and father_person is not None:
            _withhold_stale_father_generation_edges(
                graph, child_person, father_person,
                father_generation_candidates, pcf.document_url, logger, depth,
            )

        # M042/S04 (D2): a parent-cell claim across an already-recorded
        # sibling pair is contradictory. Resolve it by the parent-pair data
        # -- shared parents support the sibling reading, otherwise the
        # stated parent cell wins -- and make the losing side explicit.
        conflict_disposition = graph.resolve_relation_type_conflict(
            parent_person.id, child_person.id, "parent-child",
        )
        if conflict_disposition is not None and conflict_disposition[0] == "parent-child":
            graph.withhold_relationship(
                parent_person.id, child_person.id, "sibling",
                f"Sibling edge withheld: {conflict_disposition[1]} "
                f"(pattern family_sheet_parent_child_fact, source {pcf.document_url})",
            )

        violation = sanity.check_parent_child(parent_person, child_person)
        # M097/S01 (R188): the row's OWN stated child birth year is evidence
        # even when the identity the name-only cell resolved to does not end
        # up carrying that year on the child node (a differing incumbent
        # year, or a child node minted without it). A parent cell that states
        # no birth data of its own and whose row contradicts the resolved
        # identity is exactly the ambiguous shape this slice withholds; the
        # ordinary gate above owns every data-backed resolution untouched.
        parent_cell_states_own_birth_data = bool(
            pcf.parent_birth_year
            or pcf.parent_birth_place
            or pcf.parent_context_birth_year
            or pcf.parent_context_birth_place
        )
        if violation is None:
            ambiguous_cell_reason = _ambiguous_parent_cell_contradiction(
                graph, parent_person, parent_cell_states_own_birth_data,
                pcf.child_birth_year,
            )
            if ambiguous_cell_reason is not None:
                violation = sanity.SanityViolation(ambiguous_cell_reason)
        # M097/S03 (R190): atomic per-row fact attribution. When the child
        # identity is dated by a DIFFERENT row and this row states no birth
        # data for the child (and names the parent only by name), the row
        # cannot prove its parents belong to the person that date describes.
        # Refuse the edge -- the child keeps its date and the INV-03 note,
        # both Person nodes stay (INV-03). One name-free ledger line records
        # the decision.
        if violation is None:
            mixed_row_reason = _mixed_row_fact_attribution(
                graph, pcf, child_person,
            )
            if mixed_row_reason is not None:
                violation = sanity.SanityViolation(mixed_row_reason)
                logger.debug(
                    "[atomic-row] action=withhold reason=%s child=%s parent=%s",
                    ATOMIC_ROW_WITHHOLD_MIXED_ROW,
                    child_person.id, parent_person.id,
                )
        # M042/S05 (B1): a same-named woman across two marriages. When this
        # parent's recorded marriage to the child's other recorded parent
        # began years after the child's birth, and the same parent has an
        # earlier recorded marriage that accounts for the birth, the child
        # belongs to that earlier union -- not to this later-marriage identity.
        # Only the parent side that carries an earlier marriage is withheld;
        # the other parent's own identity is not contradicted (a child born
        # before its parents' wedding is a real shape), so its edge stays.
        if violation is None and co_parent_person is not None:
            marriage_year, other_marriage_years = _recorded_marriage_context(
                graph, parent_person.id, co_parent_person.id,
            )
            violation = sanity.check_marriage_before_child_birth(
                parent_person, child_person, marriage_year, other_marriage_years,
            )
        if violation is None and conflict_disposition is not None and conflict_disposition[0] == "sibling":
            violation = sanity.SanityViolation(conflict_disposition[1])
        third_parent_rejection = False
        if violation is None:
            structural_reason = graph.check_structural_integrity(parent_person.id, child_person.id, "parent-child")
            if structural_reason:
                violation = sanity.SanityViolation(structural_reason)
                third_parent_rejection = "recorded parents" in structural_reason

        # M042/S04 (D1): the bare parent name may have landed on a
        # same-named default that is chronologically impossible as this
        # child's parent, while the record's own parent PAIR names a
        # different, already-resolved identity (the co-parent's spouse).
        # Re-attempt the edge on that identity before rejecting the right
        # parent for the wrong node's data; only a unique, already-paired
        # identity qualifies, so nothing is guessed.
        if violation is not None and co_parent_person is not None:
            paired_parent_suffix = graph.resolve_parent_identity_suffix_for_co_parent(
                parent_given, parent_surname, variant_table, co_parent_person.id,
            )
            if paired_parent_suffix is not None:
                paired_parent = graph.get_or_create_person(
                    parent_given, parent_surname, variant_table, depth + 1,
                    identity_suffix=paired_parent_suffix,
                )
                paired_violation = sanity.check_parent_child(paired_parent, child_person)
                if paired_violation is None:
                    paired_structural = graph.check_structural_integrity(
                        paired_parent.id, child_person.id, "parent-child",
                    )
                    if paired_structural:
                        paired_violation = sanity.SanityViolation(paired_structural)
                if paired_violation is None:
                    logger.info(
                        "[depth %d] Parent pair on %s picks %s over %s for child %s "
                        "(co-parent %s); re-attempting the parent-child edge.",
                        depth, document_url, paired_parent.display_name(),
                        parent_person.display_name(), child_person.display_name(),
                        co_parent_person.display_name(),
                    )
                    parent_person = paired_parent
                    graph.merge_person_attrs(
                        parent_person.id,
                        birth_year=pcf.parent_birth_year, birth_place=pcf.parent_birth_place,
                        fact_sources=parent_birth_sources,
                    )
                    if fact_parent_pair_ids is not None:
                        fact_parent_pair_ids = tuple(sorted({parent_person.id, co_parent_person.id}))
                    violation = None

        # M042/S04 (D1 third parent): before the structural gate rejects a
        # 3rd distinct parent, compare the recorded parent set with the
        # fact's own parent PAIR. A provably different pair splits the child
        # onto its own identity (bounded to one per (name, parent pair)), so
        # the relationship survives instead of being dropped; an
        # unprovable/incomplete pair keeps today's rejection and warning.
        if (
            violation is not None
            and third_parent_rejection
            and fact_parent_pair_ids is not None
            and graph.would_exceed_max_parents(child_person.id, parent_person.id)
        ):
            split_suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
                child_given, child_surname, variant_table, parent_person.id,
                child_birth_year, child_birth_place, parent_pair_ids=fact_parent_pair_ids,
                parent_pair_statements=fact_parent_pair_statements,
            )
            if split_suffix is not None:
                split_child = graph.get_or_create_person(
                    child_given, child_surname, variant_table, depth + 1,
                    identity_suffix=split_suffix,
                )
                graph.merge_person_attrs(
                    split_child.id,
                    birth_year=pcf.child_birth_year, birth_place=pcf.child_birth_place,
                    fact_sources=child_birth_sources,
                )
                split_violation = sanity.check_parent_child(parent_person, split_child)
                if split_violation is None:
                    split_structural = graph.check_structural_integrity(
                        parent_person.id, split_child.id, "parent-child",
                    )
                    if split_structural:
                        split_violation = sanity.SanityViolation(split_structural)
                if split_violation is None:
                    logger.info(
                        "[depth %d] Parent pair on %s splits child %s from %s: the "
                        "record states a different parent pair %s (stated child data: %s) "
                        "-- routing the edge to the pair-specific identity instead of "
                        "rejecting the third parent.",
                        depth, document_url, child_person.display_name(), split_child.display_name(),
                        [graph.get_person(pid).display_name() for pid in fact_parent_pair_ids],
                        (pcf.child_birth_year or pcf.child_birth_place or "none stated"),
                    )
                    child_person = split_child
                    _withhold_impossible_parent_child_edges(
                        graph, child_person, pcf.document_url, logger, depth,
                    )
                    violation = None

        # Fix 2/A': record the row's labelled parent-cell sex for the Person
        # the edge attaches to; reconcile applies it after the shift repair,
        # only where the parent is still unsexed. The claim cites the
        # parent's own text, whose label (husband:/wife:/father:/mother: on
        # a sheet row, a Father/Mother column on a register row) states
        # the sex.
        if parent_person is not None and pcf.parent_sex in ("M", "F"):
            graph.record_parent_cell_sex(
                parent_person.id, pcf.parent_sex,
                FactSource(pcf.document_url, parent_source_text),
            )

        relationship = Relationship(
            type="parent-child",
            person_a=parent_person.id,
            person_b=child_person.id,
            confidence=0.85,
            evidence=Evidence(
                document_url=pcf.document_url,
                search_name=person.display_name(),
                category="",
                snippet_text=pcf.evidence_snippet,
                pattern_name="family_sheet_parent_child_fact",
                note=pcf.evidence_note,
            ),
            # M068/S02: the row's OWN statement of this parent cell is
            # persisted on the edge at record time, so a later comparison
            # reads what the record said rather than re-deriving it from
            # whatever node a lookup happens to return (the drift that made
            # one row's parent names resolve to three different node sets).
            parent_statement=build_parent_statement(
                parent_given, parent_surname,
                pcf.parent_birth_year, pcf.parent_birth_place,
                variant_table,
            ),
        )
        if violation is not None and child_person.id in graph.children_of(
            parent_person.id,
        ):
            # The same pair is already linked from other evidence, so this
            # row states nothing new to refuse. Writing the refusal note here
            # would claim an edge is missing that the graph holds, and the
            # deferred-claim path would re-add a duplicate edge for a pair
            # that was never refused.
            logger.info(
                "[depth %d] %s is already linked as parent of %s; not "
                "re-applying this row's chronology check (%s).",
                depth, parent_person.display_name(),
                child_person.display_name(), violation.reason,
            )
            continue
        if violation is not None:
            logger.warning(
                "[depth %d] Not linking %s as parent of %s: %s",
                depth, parent_person.display_name(), child_person.display_name(), violation.reason,
            )
            refusal_note = (
                f"Not linked as parent-child to {parent_person.display_name()}: {violation.reason} "
                f"(pattern family_sheet_parent_child_fact, source {pcf.document_url})"
            )
            graph.merge_person_attrs(
                child_person.id,
                notes=[refusal_note],
            )
            # M097/S01 (R188): the parent side of a name-only contradicted
            # cell is the identity the row's content disproves. Two things
            # follow from it, both INV-03-safe: the parent node carries the
            # same reviewable note (both endpoints stay, the edge is what is
            # refused), and the pair is recorded for the relatives loop so
            # the SAME row's spouse candidate cannot marry the two cells the
            # row itself proves are not this child's couple.
            if (
                co_parent_person is not None
                and parent_person.id != co_parent_person.id
            ):
                ambiguous_pair_reason = _ambiguous_parent_cell_contradiction(
                    graph, parent_person, parent_cell_states_own_birth_data,
                    pcf.child_birth_year,
                )
                if ambiguous_pair_reason is not None:
                    graph.merge_person_attrs(
                        parent_person.id, notes=[refusal_note],
                    )
                    withheld_parent_spouse_pairs[
                        frozenset({parent_person.id, co_parent_person.id})
                    ] = ambiguous_pair_reason
            if "before child's birth" in violation.reason:
                # M081/S03: this refusal rests on the parent's currently
                # recorded death, and a later document can prove that death
                # false. Keep the exact claim (endpoints + this row's
                # evidence) so the post-crawl retraction can re-add it
                # without re-deriving an identity from a display name.
                graph.defer_parent_child_claim(relationship, refusal_note)
            continue

        graph.add_relationship(relationship)

        for side_index, (key, key_given, key_surname, key_id, is_parent_cell) in enumerate((
            (parent_key, parent_given, parent_surname, parent_person.id, pcf.parent_cell_only),
            (child_key, child_given, child_surname, child_person.id, False),
        )):
            key_identity = (key.given, key.surname)
            if side_index == 1:
                linked_children.add(key_identity)
            if queue is not None and not _identity_gate_allows(key):
                # M071/S05/T03: a partially-named side is anchored by its
                # source row (T01) and keeps its person + edge, but its
                # (given, surname, depth) entry can neither resolve at pop
                # nor be searched by name -- enqueuing it minted a fresh
                # bare placeholder under every strategy once the hop gate
                # allowed the depth.  Never enqueue it.
                logger.debug(
                    "[depth %d] [identity-gate] action=skip reason=non-matchable "
                    "person=%s",
                    depth, key_id,
                )
                continue
            if (
                queue is not None
                and _hop_gate_allows(
                    config, graph, key_id, depth,
                    parent_cell_discovered=is_parent_cell,
                )
                and _generation_gate_allows(graph, key_id, config.max_generations)
                and key_identity not in visited_identities
            ):
                queue.append((key_given, key_surname, depth + 1))
                if side_index == 1:
                    # The child side (index 1) is the only one a derived
                    # terminal subject must avoid re-enqueueing; a normal
                    # parent is index 0, and is_parent_cell does not
                    # distinguish them (it is False for both).
                    enqueued_children.add(key_identity)

    # M085/S01 (FR-02): surname-less family-sheet children as terminal direct
    # search subjects. Extraction derived each child's (given, family
    # surname) pair subject-relative and placeholder-guarded; this is the one
    # seam that turns a pair into a real search. The contract is the explicit
    # subject / recall seed's: enqueued at max_tree_search_depth, so the
    # child's own relatives are recorded at depth+1 and never pass the
    # enqueue gate -- the child is searched, their descendants are not.
    # No hop or generation gate applies (that gating belongs to the
    # ordinary relationship walk). The only filters are the name-key gate,
    # the already-searched / already-enqueued skip, the positive-linkage
    # requirement (a refused edge is not a search subject), and the
    # root-only depth-0 mode. A terminal subject's own hit derives nothing
    # further, so the terminal contract stays a leaf even when that
    # subject's document names children of its own.
    if (
        config is not None
        and queue is not None
        and config.derive_child_search_subjects
        and config.max_tree_search_depth > 0
        and extraction.child_terminal_subjects
        and not (
            terminal_subject_identities is not None
            and identity in terminal_subject_identities
        )
    ):
        derived_subjects: list[tuple[str, str]] = []
        derived_identities: set[tuple[str, str]] = set()
        skipped_derived = 0
        for derived_given, derived_surname in extraction.child_terminal_subjects:
            derived_key = person_identity_key(
                derived_given, derived_surname, variant_table,
            )
            if not _identity_gate_allows(derived_key):
                # A partially-named row cannot be re-resolved or searched by
                # name (D-08); it keeps its person but is never enqueued.
                skipped_derived += 1
                continue
            derived_identity = (derived_key.given, derived_key.surname)
            if (
                derived_identity in derived_identities
                or (
                    visited_identities is not None
                    and derived_identity in visited_identities
                )
                or (
                    terminal_subject_identities is not None
                    and derived_identity in terminal_subject_identities
                )
                or derived_identity in enqueued_children
                or derived_identity not in linked_children
            ):
                # Already searched, already queued by this hit, or already
                # enqueued at depth+1 by the ordinary walk -- the last case
                # is D264: terminal depth would suppress the child's own
                # descendants, so keep the ordinary expansion.
                skipped_derived += 1
                continue
            derived_identities.add(derived_identity)
            derived_subjects.append((derived_given, derived_surname))
        for derived_given, derived_surname in derived_subjects:
            queue.append(
                (derived_given, derived_surname, config.max_tree_search_depth)
            )
            if terminal_subject_identities is not None:
                derived_key = person_identity_key(
                    derived_given, derived_surname, variant_table,
                )
                terminal_subject_identities.add(
                    (derived_key.given, derived_key.surname)
                )
        logger.info(
            "Derived child search subjects: %d queued as terminal direct "
            "searches (%d skipped: duplicate, already reached, unlinked, or "
            "non-matchable).",
            len(derived_subjects), skipped_derived,
        )

    # Husband x wife marriages pulled off a family sheet, handled
    # here -- before the relatives loop below -- so the spouse
    # candidates there can look up the marriage year/place of the
    # couple they actually belong to. Indexed by resolved Person
    # id pair, not by name pair: two same-named couples in one
    # document (e.g. a grandson married to a woman with his
    # grandmother's name) would otherwise share one index entry
    # and get each other's marriage year checked against their
    # own birth dates.
    marriage_by_pair: dict[frozenset[str], MarriageFact] = {}
    for mf in extraction.marriages:
        a_given, a_surname = split_full_name(mf.spouse_a)
        b_given, b_surname = split_full_name(mf.spouse_b)
        if not (a_given and a_surname and b_given and b_surname):
            continue
        # Both spouses carry their own birth data (extraction.py),
        # so each is resolved independently -- the same way the
        # parent_child_facts loop above resolves its two sides --
        # rather than falling back on the default identity for
        # the name, which after a split is somebody else.
        # D074: same own-data-wins pattern per spouse side.
        a_birth_year = mf.spouse_a_birth_year if mf.spouse_a_birth_year is not None else mf.spouse_a_context_birth_year
        a_birth_place = mf.spouse_a_birth_place if mf.spouse_a_birth_place is not None else mf.spouse_a_context_birth_place
        b_birth_year = mf.spouse_b_birth_year if mf.spouse_b_birth_year is not None else mf.spouse_b_context_birth_year
        b_birth_place = mf.spouse_b_birth_place if mf.spouse_b_birth_place is not None else mf.spouse_b_context_birth_place
        person_a = graph.get_or_create_person(
            a_given, a_surname, variant_table, depth + 1,
            identity_suffix=(
                graph.resolve_identity_suffix(
                    a_given, a_surname, variant_table, a_birth_year, a_birth_place,
                    # M064/S03: a marriage fact without provenance cannot mint
                    # a competing identity from its unevidenced datapoint.
                    source_less=_fact_carries_no_source_document(mf.document_url),
                )
                or graph.resolve_exact_birth_year_variant(
                    a_given, a_surname, variant_table, a_birth_year,
                )
            ),
        )
        # M070/S04: the same reconciliation on the marriage path. A wife
        # named under two source spellings can resolve to a second suffix
        # after her own row was already recorded as this husband's spouse;
        # reopening the recorded spouse keeps one node and one marriage
        # edge per marriage fact. Positive data agreement only.
        recorded_b = _recorded_agreeing_spouse(
            graph, person_a.id, b_given, b_surname,
            b_birth_year, b_birth_place, variant_table,
        )
        if recorded_b is not None:
            person_b = recorded_b
        else:
            person_b = graph.get_or_create_person(
                b_given, b_surname, variant_table, depth + 1,
                identity_suffix=(
                    graph.resolve_identity_suffix(
                        b_given, b_surname, variant_table, b_birth_year, b_birth_place,
                        source_less=_fact_carries_no_source_document(mf.document_url),
                    )
                    or graph.resolve_exact_birth_year_variant(
                        b_given, b_surname, variant_table, b_birth_year,
                    )
                ),
            )
        # D050c: the same-sex spouse-edge guard. Sex is only ever recorded
        # from an explicit structured label (never guessed from a name), so
        # two endpoints both carrying a recorded sex, and the same one, is
        # positive evidence the attachment is wrong -- withhold the
        # marriage: no record_marriage, no marriage_by_pair entry, both
        # person nodes stay with the marriage-refusal note on each, and the
        # log line is INFO (deliberately not the engine's WARNING: a
        # date-free soft guard, finding 21 Class 1c). An unrecorded sex on
        # either side takes the ordinary missing-data path below untouched.
        sex_violation = sanity.check_spouse_sex(person_a, person_b)
        if sex_violation is not None:
            logger.info(
                "[depth %d] Not recording marriage %s x %s: %s",
                depth, person_a.display_name(), person_b.display_name(), sex_violation.reason,
            )
            note = f"Marriage to {{}} not recorded: {sex_violation.reason}"
            graph.merge_person_attrs(person_a.id, notes=[note.format(person_b.display_name())])
            graph.merge_person_attrs(person_b.id, notes=[note.format(person_a.display_name())])
            continue

        # M069/S02 (D050c's shape, for the generation collision): a bride
        # recorded as married to a father AND to his son, both marriages
        # dated within one year, is one register event whose groom resolved
        # by name-only matching to the wrong generation. Withhold the union
        # -- no record_marriage, no spouse edge (its own mirror guard runs in
        # the relatives loop below), all three Person nodes stay with a
        # reviewable note on each (the notes name the collision), and each
        # refusal logs one name-free INFO ledger line (deliberately not the
        # engine's WARNING: a soft, evidence-stated guard in D050c's shape).
        # The stated marriage stays in ``marriage_by_pair`` on purpose, for
        # the rest of the run: the relatives loop needs that year to
        # recognise the very edge this guard withholds, and removing it
        # afterwards would make the mirror guard blind. ``marriage_by_pair``
        # is only ever read per pair (never swept to record marriages), so a
        # withheld fact stored there cannot resurrect the edge; it is a join
        # table, not a list of unions to establish. An unrelated same-surname
        # pair, a serial remarriage years apart, and a missing year on either
        # side all fall through to the ordinary path.
        marriage_by_pair[frozenset({person_a.id, person_b.id})] = mf
        conflict, conflict_spouse_id = _spouse_generation_conflict_for_pair(
            graph, person_a, person_b, mf,
        )
        if conflict is not None:
            # One name-free INFO line (the M042/M044 ledger shape, D215's
            # ``action=refuse-mint`` convention): person ids only, because the
            # names a reviewer needs live in the INV-03 notes on the three
            # records. Deliberately INFO, not the engine's WARNING -- a soft,
            # evidence-stated guard, matching D050c.
            logger.info(
                "[depth %d] [spouse-generation] action=withhold "
                "reason=same-surname-grooms-one-generation-apart "
                "withheld_a=%s withheld_b=%s standing=%s",
                depth, person_a.id, person_b.id, conflict_spouse_id or "none",
            )
            note = f"Marriage to {{}} not recorded: {conflict}"
            graph.merge_person_attrs(
                person_a.id, notes=[note.format(person_b.display_name())],
            )
            graph.merge_person_attrs(
                person_b.id, notes=[note.format(person_a.display_name())],
            )
            _note_spouse_generation_collision(
                graph, person_a, person_b, conflict, conflict_spouse_id,
            )
            continue

        violation = sanity.check_marriage(person_a, person_b, mf.marriage_year)
        if violation is not None:
            # M047/S01 (D047): a marriage rejected because it falls after a
            # spouse's recorded death is only a sheet-level contradiction
            # when that death year came from THIS document. When the death
            # was read from another document, the marriage year on this
            # sheet is the stronger datapoint -- keep the marriage (a real
            # wife is not dropped for a bare external death remark) and make
            # the conflict reviewable on both spouses. Every other violation
            # -- too young, same-document death, or a death with no usable
            # provenance -- keeps the pre-M047 skip below, wording unchanged.
            conflict_spouse = (
                _external_death_conflict_spouse(person_a, person_b, mf)
                if violation.kind == sanity.MARRIAGE_AFTER_DEATH
                else None
            )
            if conflict_spouse is not None:
                logger.warning(
                    "[depth %d] Keeping marriage %s x %s with a conflict note: %s "
                    "(that death year came from %s, the marriage from %s).",
                    depth, person_a.display_name(), person_b.display_name(), violation.reason,
                    conflict_spouse.fact_provenance["death_year"].document_url, mf.document_url,
                )
                kept_note = f"Marriage to {{}} kept with death/marriage conflict: {violation.reason}"
                graph.merge_person_attrs(
                    person_a.id, notes=[kept_note.format(person_b.display_name())],
                )
                graph.merge_person_attrs(
                    person_b.id, notes=[kept_note.format(person_a.display_name())],
                )
            else:
                logger.warning(
                    "[depth %d] Not recording marriage %s x %s: %s",
                    depth, person_a.display_name(), person_b.display_name(), violation.reason,
                )
                note = f"Marriage to {{}} not recorded: {violation.reason}"
                graph.merge_person_attrs(person_a.id, notes=[note.format(person_b.display_name())])
                graph.merge_person_attrs(person_b.id, notes=[note.format(person_a.display_name())])
                continue
        graph.record_marriage(
            person_a.id, person_b.id, mf.marriage_year, mf.marriage_place,
            # Provenance (R016/R031): the marriage year/place cite
            # the MarriageFact's own document and the block snippet
            # it was parsed from (D030: a marriage is a pair of rows,
            # so the block is the honest granularity).
            fact_sources={
                f: FactSource(mf.document_url, mf.evidence_snippet)
                for f in ("marriage_year", "marriage_place") if getattr(mf, f)
            } or None,
        )

    for candidate in ([] if document_subject is None else relative_candidates):
        # The anchor this candidate is attached to. Normally the document's
        # own subject, but the spouse-consistency resolution below may move
        # THIS candidate's family onto a split-off same-named identity; the
        # change is per-candidate, never a re-anchoring of the whole loop.
        edge_subject = document_subject
        rel_given, rel_surname = split_full_name(candidate.raw_name)
        if not rel_given or not rel_surname:
            # A bare single-word match (only a given name, or only a
            # surname) is too ambiguous to safely spawn a distinct
            # person -- it's usually a table cell where the other
            # half of the name was inherited/blank in the source,
            # not a genuinely one-word identity.
            continue
        rel_key = person_identity_key(rel_given, rel_surname, variant_table)
        if (rel_key.given, rel_key.surname) == identity:
            continue  # pattern matched the subject's own name; skip self-edges

        # candidate.birth_year/place (only ever set for a family-
        # sheet spouse row) lets this resolve to a distinct Person
        # when it conflicts with whatever's already recorded under
        # this name -- the same check/persist pattern used for
        # parent_child_facts, so a spouse link doesn't attach to
        # the wrong one of two different same-named people.
        # D074: a data-less candidate takes the record-context birth
        # data extraction attached for its canonical name. Own row data
        # always wins -- see _candidate_identity_birth_data.
        rel_birth_year, rel_birth_place = _candidate_identity_birth_data(candidate)
        # M050/S03: an explicit endpoint identity carried by the candidate
        # (e.g. a date-less register row's resolved parent pair) wins over
        # resolving one from its birth data -- the row's own stable signal
        # is what keeps it off whichever same-named node is the default.
        # A missing (`None`) suffix is not a block: the ``or`` preserves the
        # pre-M050 behaviour for every candidate that carries no explicit
        # suffix, dated register rows included.
        # M069/S01: birth-data-derived candidate suffixes get the same
        # agreeing-default drop. Parent-pair suffixes (the register identity
        # keyed on the resolved parent couple) are NOT birth-data
        # disambiguators -- a same-named same-vitals person with a different
        # parent pair is exactly the D214 split those suffixes carry -- so
        # they are passed through untouched.
        candidate_extraction_suffix = candidate.identity_suffix
        if candidate.identity_source != "parent-pair":
            candidate_extraction_suffix = graph.resolve_extraction_suffix(
                rel_given, rel_surname, variant_table,
                candidate.birth_year, candidate.birth_place,
                candidate.identity_suffix,
            )
        # M070/S04: reconcile a spouse mention with the subject's already
        # recorded spouse BEFORE minting. The sheet's own ``wife:`` row may
        # already be this person; a second spelling then resolves to a fresh
        # suffix only because identity resolution is order-dependent, and
        # minting would leave two wife nodes and two marriage edges for one
        # marriage fact. Positive data agreement only; a data-less or
        # disagreeing mention keeps the ordinary route -- except a
        # row-scoped REMARK mention (``reconciliation_only``), which may
        # name either of the two spellings its own source states and whose
        # source row states no birth data at all. Such a mention can only
        # REOPEN a recorded spouse: it never mints a person and never adds a
        # second edge for a marriage already recorded (section 80).
        recorded_spouse = (
            _recorded_agreeing_spouse(
                graph, edge_subject.id, rel_given, rel_surname,
                rel_birth_year, rel_birth_place, variant_table,
                alternate_names=candidate.alternate_names,
                allow_data_less=candidate.reconciliation_only,
            )
            if candidate.relation_type == "spouse"
            else None
        )
        if recorded_spouse is not None:
            relative = recorded_spouse
            routed_by_identity = True
            logger.debug(
                "[spouse-reconcile] action=reuse-recorded-spouse "
                "subject=%s spouse=%s field=candidate",
                edge_subject.id, recorded_spouse.id,
            )
            if candidate.reconciliation_only:
                # The remark's whole job was to prove this mention is the
                # spouse already on record, so the edge and the marriage fact
                # are already established -- adding them again from a second
                # pattern name would double the edge (section 80).
                logger.debug(
                    "[spouse-reconcile] action=keep-single-edge "
                    "subject=%s spouse=%s field=candidate",
                    edge_subject.id, recorded_spouse.id,
                )
                continue
        elif candidate.reconciliation_only:
            # A name-only remark with no recorded spouse to reopen names
            # nobody this crawl can place: the remark is a spelling hint, not
            # a person source. Drop it -- never mint (INV-02).
            logger.debug(
                "[spouse-reconcile] action=drop-unreconciled-remark "
                "subject=%s subject_mention=%s",
                edge_subject.id, "spouse-remark",
            )
            continue
        else:
            candidate_suffix = candidate_extraction_suffix or graph.resolve_identity_suffix(
                rel_given, rel_surname, variant_table, rel_birth_year, rel_birth_place,
                # M064/S03: a candidate fact with no provenance URL cannot mint a
                # competing identity from its unevidenced datapoint.
                source_less=_fact_carries_no_source_document(candidate.document_url),
            )
            routed_by_identity = candidate_extraction_suffix is not None
            relative = graph.get_or_create_person(
                rel_given, rel_surname, variant_table, depth + 1,
                identity_suffix=candidate_suffix,
            )
        # M042/S04 (D2): the mirror of the family-sheet sibling-clique fix
        # -- a stated sibling candidate whose bare name resolved onto the
        # subject's own same-named PARENT is re-resolved onto the distinct
        # same-named child sharing the subject's recorded parent, before
        # its birth data is merged onto the wrong node.
        if candidate.relation_type == "sibling" and "parent-child" in graph.relation_types_between(
            edge_subject.id, relative.id
        ):
            sibling_suffix = graph.resolve_sibling_identity_suffix_for_parent_collision(
                rel_given, rel_surname, variant_table, edge_subject.id, relative.id,
            )
            if sibling_suffix is not None:
                relative = graph.get_or_create_person(
                    rel_given, rel_surname, variant_table, depth + 1,
                    identity_suffix=sibling_suffix,
                )
                routed_by_identity = True
        # M050/S03 endpoint-identity guard: never build an edge to a node
        # whose recorded vital data contradicts the candidate's own, and
        # never attach an identity-less mention to a default node when the
        # name already covers more than one real person.
        #
        # M050/S05 T01: a candidate withheld HERE was never admitted as a
        # relationship candidate at all -- the record never told us which
        # person it means. Such a refusal must not leave a warning-shaped
        # ``Not linked as ...`` note on the Person: warnings are derived only
        # from candidates that passed identity and were then rejected by a
        # genuine chronological/structural check (that path is untouched
        # below). The decision is recorded on the DEBUG candidate ledger
        # instead, and both Person nodes stay (INV-03: the edge, never the
        # person).
        relative, endpoint_withhold, ledger_reason, endpoint_identity_source = (
            _resolve_candidate_endpoint_identity(
                graph, rel_given, rel_surname, variant_table, depth,
                candidate, relative, routed_by_identity,
            )
        )
        if endpoint_withhold is not None:
            logger.info(
                "[depth %d] Not linking %s as %s to %s: %s",
                depth, relative.display_name(), candidate.relation_type,
                edge_subject.display_name(), endpoint_withhold,
            )
            _log_candidate_ledger(
                logger, edge_subject.id, relative.id, candidate,
                LEDGER_WITHHOLD, ledger_reason, endpoint_identity_source,
            )
            continue
        # M050/S04 T04 (couple-first): when the register subject is a
        # FATHER cell, each register_spouse candidate is a row's mother cell.
        # Reconcile it through his recorded couple exactly as the
        # parent-child loop reconciles the same cell: a spelling variant of a
        # recorded wife IS that wife, his recorded mother is never his wife,
        # and an unreconciled spelling does not become a fresh wife while a
        # recorded one exists. A mother-cell subject's candidates name the
        # father instead, which the father-generation rule owns (T05).
        if candidate.pattern_name == "register_spouse" and edge_subject.sex == "M":
            spouse_partner, mother_code, mother_reason = _register_mother_cell_resolution(
                graph, candidate.register_child_birth_year,
                candidate.raw_name, None, None,
                edge_subject, variant_table, depth, set(),
            )
            if mother_code is not None:
                _withhold_spouse_edge(
                    graph, edge_subject, relative, candidate, depth, logger,
                    mother_reason or "the register mother cell is not the recorded wife",
                )
                _log_candidate_ledger(
                    logger, edge_subject.id, relative.id, candidate,
                    LEDGER_WITHHOLD, mother_code, endpoint_identity_source,
                )
                continue
            if spouse_partner is not None and spouse_partner.id != relative.id:
                relative = spouse_partner
        # M050/S04: a register parent-cell candidate that only reached this
        # subject through the variant table is a spelling guess, not an
        # identity. Admit it only when the graph already corroborates the
        # couple/child; otherwise withhold the edge (INV-03 keeps both
        # Person nodes).
        #
        # M050/S05 T01: like the endpoint-identity refusal above, this is a
        # WITHHELD (never admitted) candidate, so the decision is recorded on
        # the DEBUG candidate ledger only -- no warning-shaped
        # ``Not linked as ...`` note on either endpoint. Only a candidate
        # admitted by identity and then rejected by the chronological /
        # structural gates below leaves a reviewable warning note.
        variant_reason = _variant_parent_uncorroborated_reason(
            graph, edge_subject, relative, candidate, variant_table,
        )
        if variant_reason is not None:
            logger.info(
                "[depth %d] Not linking %s as %s to %s: %s",
                depth, relative.display_name(), candidate.relation_type,
                edge_subject.display_name(), variant_reason,
            )
            _log_candidate_ledger(
                logger, edge_subject.id, relative.id, candidate,
                LEDGER_WITHHOLD, LEDGER_REASON_VARIANT_PARENT_UNCORROBORATED,
                endpoint_identity_source,
            )
            continue
        _log_candidate_ledger(
            logger, edge_subject.id, relative.id, candidate,
            LEDGER_ADMIT, ledger_reason, endpoint_identity_source,
        )
        if candidate.birth_year or candidate.birth_place:
            graph.merge_person_attrs(
                relative.id,
                birth_year=candidate.birth_year, birth_place=candidate.birth_place,
                fact_sources=_birth_sources(
                    candidate.document_url, candidate.birth_year,
                    candidate.birth_place,
                    candidate.birth_evidence_text or candidate.evidence_snippet,
                ),
            )
        # M042/S05 spouse consistency: two spouses whose recorded
        # childbearing windows overlap are not one person's two marriages.
        # The record's own dated children are the evidence; when one side of
        # this proposed spouse edge already has a spouse with an overlapping
        # window, the new union's family is split onto a distinct same-named
        # identity (the hub keeps its first family). When BOTH sides already
        # carry an overlapping union, no split is justified over the other,
        # so the edge is withheld with a note rather than fused (INV-03).
        # M044/S02 adds the last-resort cap: when no overlap is provable
        # (an undated union) and either endpoint already carries
        # MAX_DISTINCT_SPOUSES distinct spouses, a further spouse would
        # make the same-name fusion worse, so the edge is withheld with
        # the same note instead of silently attaching. A duplicate-evidence
        # edge for an already-recorded spouse is not a new identity and is
        # left alone.
        if candidate.relation_type == "spouse":
            # M097/S01 (R188): this document's own parent-child loop may have
            # proved that a name-only parent/spouse cell names someone the
            # row's stated child data contradicts. The spouse candidate is
            # that same cell, so the two parents must not be married off each
            # other either -- one name-free INFO ledger line plus the shared
            # INV-03 note on both endpoints (the M069 shape; names live in
            # the notes, never the ledger).
            withheld_pair_reason = withheld_parent_spouse_pairs.get(
                frozenset({edge_subject.id, relative.id}),
            )
            if withheld_pair_reason is not None:
                logger.info(
                    "[depth %d] [parent-spouse-cell] action=withhold "
                    "reason=%s withheld_a=%s withheld_b=%s",
                    depth, PARENT_SPOUSE_WITHHOLD_CONTRADICTED,
                    edge_subject.id, relative.id,
                )
                _withhold_spouse_edge(
                    graph, edge_subject, relative, candidate, depth, logger,
                    withheld_pair_reason, log_line=False,
                )
                continue
            register_violation = _register_parent_couple_violation(
                edge_subject, relative, candidate,
            )
            if register_violation is not None:
                _withhold_spouse_edge(
                    graph, edge_subject, relative, candidate, depth, logger,
                    register_violation,
                )
                continue
            subject_conflict = graph.concurrent_spouse_conflict(edge_subject.id, relative.id)
            relative_conflict = graph.concurrent_spouse_conflict(relative.id, edge_subject.id)
            if subject_conflict is not None and relative_conflict is not None:
                _withhold_spouse_edge(
                    graph, edge_subject, relative, candidate, depth, logger,
                    "both people already have a recorded spouse whose childbearing "
                    "window overlaps this proposed union",
                )
                continue
            if subject_conflict is not None:
                old_key = frozenset({edge_subject.id, relative.id})
                original_hub = edge_subject
                split_hub_id = graph.split_concurrent_spouse_cluster(edge_subject.id, relative.id)
                edge_subject = graph.get_person(split_hub_id)
                _rekey_marriage_pair(marriage_by_pair, old_key, frozenset({edge_subject.id, relative.id}))
                logger.info(
                    "[depth %d] Concurrent-spouse split on %s: %s keeps %s; the union with "
                    "%s (overlapping childbearing windows) moves to %s.",
                    depth, candidate.document_url, original_hub.display_name(),
                    graph.get_person(subject_conflict).display_name(),
                    relative.display_name(), edge_subject.display_name(),
                )
            elif relative_conflict is not None:
                old_key = frozenset({edge_subject.id, relative.id})
                original_hub = relative
                split_hub_id = graph.split_concurrent_spouse_cluster(relative.id, edge_subject.id)
                relative = graph.get_person(split_hub_id)
                _rekey_marriage_pair(marriage_by_pair, old_key, frozenset({edge_subject.id, relative.id}))
                logger.info(
                    "[depth %d] Concurrent-spouse split on %s: %s keeps %s; the union with "
                    "%s (overlapping childbearing windows) moves to %s.",
                    depth, candidate.document_url, original_hub.display_name(),
                    graph.get_person(relative_conflict).display_name(),
                    edge_subject.display_name(), relative.display_name(),
                )
            elif _third_spouse_cap_applies(graph, edge_subject, relative):
                _withhold_spouse_edge(
                    graph, edge_subject, relative, candidate, depth, logger,
                    f"already linked to {MAX_DISTINCT_SPOUSES} distinct spouses and no "
                    "childbearing overlap or birth-year conflict justifies a split -- a "
                    "further spouse is very likely another same-named person fused into this one",
                )
                continue
        rel = build_relationship(edge_subject, relative, candidate)
        if (
            candidate.pattern_name == "register_child"
            and candidate.relation_type == "parent-child"
            and candidate.co_parent_name
        ):
            # Persist the row's other parent cell on the edge. Nothing acts on
            # it during the crawl (that would change lineage and the search
            # walk); ``_complete_register_parent_pairs`` reads it after the
            # queue is drained.
            rel.evidence.co_parent_name = candidate.co_parent_name

        if candidate.relation_type == "parent-child":
            violation = sanity.check_parent_child(graph.get_person(rel.person_a), graph.get_person(rel.person_b))
        elif candidate.relation_type == "sibling":
            violation = sanity.check_siblings(edge_subject, relative)
        elif candidate.relation_type == "spouse":
            # D050c: the same-sex spouse-edge guard (the marriage loop's
            # mirror, above). Both endpoints carrying a RECORDED sex, and
            # the same one, withholds the edge with an INV-03 note and an
            # INFO log (a soft, date-free guard -- deliberately not the
            # WARNING rejection the chronological checks log); the person
            # nodes stay, and the candidate is not walked further. An
            # unrecorded sex on either side is the ordinary missing-data
            # case and falls through to the date checks unchanged.
            sex_violation = sanity.check_spouse_sex(edge_subject, relative)
            if sex_violation is not None:
                logger.info(
                    "[depth %d] Not linking %s as spouse to %s: %s",
                    depth, relative.display_name(), edge_subject.display_name(), sex_violation.reason,
                )
                graph.merge_person_attrs(
                    relative.id,
                    notes=[
                        f"Not linked as spouse to {edge_subject.display_name()}: {sex_violation.reason} "
                        f"(pattern {candidate.pattern_name}, source {candidate.document_url})"
                    ],
                )
                continue
            mf = marriage_by_pair.get(frozenset({edge_subject.id, relative.id}))
            # M069/S02: the marriage loop's mirror, above. The withheld
            # marriage's own relatives loop still reaches here (the row's
            # wife/husband cell is a spouse candidate), so the edge has to be
            # refused too -- otherwise the export shows the bride married to
            # both generations with only the date withheld. Same predicate,
            # same three-record note shape, same one name-free INFO line (a
            # soft guard); every ordinary path falls through to the date
            # checks unchanged.
            conflict, conflict_spouse_id = _spouse_generation_conflict_for_pair(
                graph, edge_subject, relative, mf,
            )
            if conflict is not None:
                # The same one name-free INFO line as the marriage loop above;
                # the shared helper writes the INV-03 notes but not its own
                # name-bearing log line (``log_line=False``).
                logger.info(
                    "[depth %d] [spouse-generation] action=withhold "
                    "reason=same-surname-grooms-one-generation-apart "
                    "withheld_a=%s withheld_b=%s standing=%s",
                    depth, edge_subject.id, relative.id, conflict_spouse_id or "none",
                )
                _withhold_spouse_edge(
                    graph, edge_subject, relative, candidate, depth, logger,
                    conflict, log_line=False,
                )
                _note_spouse_generation_collision(
                    graph, edge_subject, relative, conflict, conflict_spouse_id,
                )
                continue
            violation = sanity.check_marriage(edge_subject, relative, mf.marriage_year) if mf else None
        else:
            violation = None

        if violation is None:
            structural_reason = graph.check_structural_integrity(rel.person_a, rel.person_b, rel.type)
            if structural_reason:
                violation = sanity.SanityViolation(structural_reason)

        if violation is not None:
            # Recorded as a person (so a GEDCOM entry still exists
            # for manual review) but not linked to the subject, and
            # not walked any further -- the mismatched vital dates
            # are evidence this candidate is very likely a
            # different, same-named person.
            logger.warning(
                "[depth %d] Not linking %s as %s to %s: %s",
                depth, relative.display_name(), candidate.relation_type, person.display_name(), violation.reason,
            )
            graph.merge_person_attrs(
                relative.id,
                notes=[
                    f"Not linked as {candidate.relation_type} to {edge_subject.display_name()}: "
                    f"{violation.reason} (pattern {candidate.pattern_name}, source {candidate.document_url})"
                ],
            )
            continue

        graph.add_relationship(rel)

        rel_identity = (rel_key.given, rel_key.surname)
        if (
            queue is not None
            and _hop_gate_allows(config, graph, relative.id, depth)
            and _generation_gate_allows(graph, relative.id, config.max_generations)
            and rel_identity not in visited_identities
        ):
            queue.append((rel_given, rel_surname, depth + 1))

    # Sibling clique pulled off a family sheet (M029): every unordered
    # child pair the sheet names, independent of which family member the
    # crawl subject matched -- mirroring the parent_child_facts loop above.
    # This is what links a parent's children to each other even when the
    # crawl never searches any child as its own subject (a child's full
    # name almost never appears as a contiguous phrase in the source, so
    # the search-by-name path finds nothing for them).
    #
    # Runs AFTER the relatives loop above so a prose spouse candidate
    # (processed there) keeps its first claim on a pair that the sheet
    # also lists as siblings -- the structural check below then rejects
    # the sibling edge as contradictory, preserving the original
    # spouse-before-sibling order.
    def _dateless_sibling_suffix(
        given: str, surname: str, birth_year: str | None, birth_place: str | None,
    ) -> str | None:
        if birth_year is not None:
            return None
        entry = dateless_same_name_child_suffixes.get(
            (normalize_name(given), normalize_name(surname))
        )
        if entry is None:
            return None
        suffix, place = entry
        if birth_place and place and normalize_place(birth_place) != place:
            return None
        return suffix

    for sf in extraction.sibling_facts:
        a_given, a_surname = split_full_name(sf.sibling_a_name)
        b_given, b_surname = split_full_name(sf.sibling_b_name)
        if not (a_given and a_surname and b_given and b_surname):
            continue
        # Each side resolves independently through its own birth data (or
        # the record-context data, identity routing only), plus a same-sheet
        # collision suffix -- the same check/persist pattern as parent_child_facts.
        a_birth_year = sf.sibling_a_birth_year if sf.sibling_a_birth_year is not None else sf.sibling_a_context_birth_year
        a_birth_place = sf.sibling_a_birth_place if sf.sibling_a_birth_place is not None else sf.sibling_a_context_birth_place
        b_birth_year = sf.sibling_b_birth_year if sf.sibling_b_birth_year is not None else sf.sibling_b_context_birth_year
        b_birth_place = sf.sibling_b_birth_place if sf.sibling_b_birth_place is not None else sf.sibling_b_context_birth_place
        sibling_a = graph.get_or_create_person(
            a_given, a_surname, variant_table, depth + 1,
            identity_suffix=(
                graph.resolve_extraction_suffix(
                    a_given, a_surname, variant_table,
                    sf.sibling_a_birth_year, sf.sibling_a_birth_place,
                    sf.sibling_a_identity_suffix,
                )
                or _dateless_sibling_suffix(
                    a_given, a_surname, a_birth_year, a_birth_place,
                )
                or graph.resolve_identity_suffix(
                    a_given, a_surname, variant_table, a_birth_year, a_birth_place,
                    # M064/S03: the same source-less mint guard, sibling side.
                    source_less=_fact_carries_no_source_document(sf.document_url),
                )
            ),
        )
        sibling_b = graph.get_or_create_person(
            b_given, b_surname, variant_table, depth + 1,
            identity_suffix=(
                graph.resolve_extraction_suffix(
                    b_given, b_surname, variant_table,
                    sf.sibling_b_birth_year, sf.sibling_b_birth_place,
                    sf.sibling_b_identity_suffix,
                )
                or _dateless_sibling_suffix(
                    b_given, b_surname, b_birth_year, b_birth_place,
                )
                or graph.resolve_identity_suffix(
                    b_given, b_surname, variant_table, b_birth_year, b_birth_place,
                    source_less=_fact_carries_no_source_document(sf.document_url),
                )
            ),
        )
        # M042/S04 (D2): a sibling fact whose bare name resolved onto a
        # same-named PARENT of the other child is the same-name-merge
        # corruption, not a real sibling edge. The record itself states the
        # pair; re-resolve that side onto the distinct same-named child
        # that shares the other side's recorded parent (the pcf loop has
        # already minted it for this sheet's child list), so the sibling
        # edge lands where the record puts it. Only an existing, unique,
        # parent-sharing split identity qualifies -- no guessing, and no
        # recursive split.
        for _side in ("a", "b"):
            if sibling_a.id == sibling_b.id:
                break
            if "parent-child" not in graph.relation_types_between(sibling_a.id, sibling_b.id):
                break
            if _side == "a":
                suffix = graph.resolve_sibling_identity_suffix_for_parent_collision(
                    a_given, a_surname, variant_table, sibling_b.id, sibling_a.id,
                )
                if suffix is not None:
                    sibling_a = graph.get_or_create_person(
                        a_given, a_surname, variant_table, depth + 1, identity_suffix=suffix,
                    )
            else:
                suffix = graph.resolve_sibling_identity_suffix_for_parent_collision(
                    b_given, b_surname, variant_table, sibling_a.id, sibling_b.id,
                )
                if suffix is not None:
                    sibling_b = graph.get_or_create_person(
                        b_given, b_surname, variant_table, depth + 1, identity_suffix=suffix,
                    )
        graph.merge_person_attrs(
            sibling_a.id,
            birth_year=sf.sibling_a_birth_year, birth_place=sf.sibling_a_birth_place,
            fact_sources=_birth_sources(
                sf.document_url, sf.sibling_a_birth_year, sf.sibling_a_birth_place,
                sf.sibling_a_evidence_text or sf.evidence_snippet, sf.evidence_note,
            ),
        )
        graph.merge_person_attrs(
            sibling_b.id,
            birth_year=sf.sibling_b_birth_year, birth_place=sf.sibling_b_birth_place,
            fact_sources=_birth_sources(
                sf.document_url, sf.sibling_b_birth_year, sf.sibling_b_birth_place,
                sf.sibling_b_evidence_text or sf.evidence_snippet, sf.evidence_note,
            ),
        )
        _withhold_impossible_parent_child_edges(graph, sibling_a, sf.document_url, logger, depth)
        _withhold_impossible_parent_child_edges(graph, sibling_b, sf.document_url, logger, depth)
        parent_child_collision = (
            sibling_a.id != sibling_b.id
            and "parent-child" in graph.relation_types_between(sibling_a.id, sibling_b.id)
        )
        if sibling_a.id == sibling_b.id:
            # A person cannot be their own sibling: both sides of this
            # sibling fact collapsed to one node (two same-named children
            # with no distinguishing birth data). Keep the person, skip
            # the self-loop (INV-03 shape).
            continue

        # Only link children who share a validly-recorded parent: a child
        # whose parent-child edge was rejected (chronological or structural
        # implausibility) has no parent in the parent-child graph, and must
        # NOT be pulled into the sibling clique -- the rejected edge leaves
        # that person unlinked, not linked to siblings (INV-03).
        pcg = graph._parent_child_graph
        parents_a = set(pcg.predecessors(sibling_a.id)) if pcg.has_node(sibling_a.id) else set()
        parents_b = set(pcg.predecessors(sibling_b.id)) if pcg.has_node(sibling_b.id) else set()
        if not (parents_a & parents_b):
            if parent_child_collision:
                # M042/S04: the contradictory pair is never silently
                # dropped -- the parent-child reading stands, the sibling
                # claim is withheld with an explicit note on both people.
                note = (
                    f"Sibling edge to {{}} withheld: the two are already recorded as "
                    f"parent-child and share no recorded parent (pattern "
                    f"family_sheet_sibling_fact, source {sf.document_url})"
                )
                graph.merge_person_attrs(
                    sibling_a.id, notes=[note.format(sibling_b.display_name())],
                )
                graph.merge_person_attrs(
                    sibling_b.id, notes=[note.format(sibling_a.display_name())],
                )
                logger.info(
                    "[depth %d] Not linking %s as sibling to %s: already recorded as "
                    "parent-child and no shared parent supports the sibling reading.",
                    depth, sibling_b.display_name(), sibling_a.display_name(),
                )
            continue

        violation = sanity.check_siblings(sibling_a, sibling_b)
        if violation is None:
            structural_reason = graph.check_structural_integrity(sibling_a.id, sibling_b.id, "sibling")
            if structural_reason:
                violation = sanity.SanityViolation(structural_reason)
        if violation is not None:
            logger.warning(
                "[depth %d] Not linking %s as sibling to %s: %s",
                depth, sibling_a.display_name(), sibling_b.display_name(), violation.reason,
            )
            graph.merge_person_attrs(
                sibling_b.id,
                notes=[
                    f"Not linked as sibling to {sibling_a.display_name()}: {violation.reason} "
                    f"(pattern family_sheet_sibling_fact, source {sf.document_url})"
                ],
            )
            continue

        a_id, b_id = _symmetric_endpoint_order(sibling_a.id, sibling_b.id)
        graph.add_relationship(Relationship(
            type="sibling",
            person_a=a_id,
            person_b=b_id,
            confidence=0.85,
            evidence=Evidence(
                document_url=sf.document_url,
                search_name=person.display_name(),
                category="",
                snippet_text=sf.evidence_snippet,
                pattern_name="family_sheet_sibling_fact",
                note=sf.evidence_note,
            ),
        ))

        for key, key_given, key_surname, key_id in (
            (person_identity_key(a_given, a_surname, variant_table), a_given, a_surname, sibling_a.id),
            (person_identity_key(b_given, b_surname, variant_table), b_given, b_surname, sibling_b.id),
        ):
            key_identity = (key.given, key.surname)
            if (
                queue is not None
                and _hop_gate_allows(config, graph, key_id, depth)
                and _generation_gate_allows(graph, key_id, config.max_generations)
                and key_identity not in visited_identities
            ):
                queue.append((key_given, key_surname, depth + 1))


@dataclass
class _RecallSeedStats:
    """The seeding counts ``_recall_search_subjects`` derives (the values
    the old summary line carried), so the gate and the run-log summary can
    report them together without re-deriving the sidecar read."""

    total_recalls: int
    fact_kind_count: int
    partial_count: int
    sidecar: str


def _recall_search_subjects(
    config: CrawlConfig,
    variant_table: VariantTable,
    logger: logging.Logger,
) -> tuple[dict[tuple[str, str], str], _RecallSeedStats]:
    """D076/D090: collect this run's review-recall seeds, before any request is
    spent.

    The sidecar consumed is exactly the one belonging to THIS run's own
    review export -- ``store_path_for_index`` applied to
    ``<output_dir>/<export_base_name>_review.json``, the canonical
    sibling-of-the-index rule the explorer and harness already use -- so a
    re-run of the same root in the same --output-dir picks up the
    reviewer's missing-person recalls for that export, while a run in a
    shared output dir never reads another root's sidecar (a directory-wide
    glob would read every historical sidecar there and couple the offline
    suite to real gitignored odessa_results/ contents; MEM254 -- base
    scoping keeps the ~40 offline crawl tests that use the default
    CWD-relative output_dir hermetic, because synthetic test roots can
    never collide with a real reviewed export base). The crawl is strictly
    read-only on the store, and a missing file is an empty store: zero
    seeds, zero log noise, byte-identical behavior for every existing run
    and test.

    Returns filed name (given, surname as the reviewer filed them,
    whitespace-stripped) -> recall fact_id for the seeds: live (non-cleared)
    person-kind recalls only; both name parts required and stripped (the
    store API cannot produce a hand-edited partial or non-string value --
    mirror the harness's own D-08 guard, because a one-part report can
    never match an identity key and seeding it would only spend requests
    on junk phrase searches); deduped by canonical identity with the
    first-filed recall winning -- two recalls for the same canonical name
    (e.g. different anchors, or a variant-linked spelling) are one by-name
    search in the exact filing the reviewer verified -- the same same-key
    INV-02 semantics the harness answers with, with the searched name the
    filed one, like the root's typed name (identity merging stays canonical:
    the visited gate re-normalizes at pop time); root identity excluded
    (the root is already a direct subject). Fact-kind recalls claim vital
    values for people the export already has -- they are not name-searchable
    subjects and are only counted for the summary log. Relation/anchor stay
    review metadata everywhere: nothing here builds an edge (INV-01/INV-03),
    and the seed note carries only the fact_id, never the comment (INV-05).

    D090 terminal seed contract: each seed is enqueued at
    config.max_tree_search_depth.  Its own search runs exactly like the
    root's, but its relatives are recorded at depth+1 and therefore never
    pass the ``depth + 1 <= max_tree_search_depth`` enqueue gate in
    process_search_hit -- the seed is a leaf in the search tree.

    Returns ``(seeds, stats)``: the filed name (given, surname as the
    reviewer filed them, whitespace-stripped) -> recall fact_id for the
    seeds, plus a ``_RecallSeedStats`` carrying the counts and sidecar path
    the caller's single combined summary line needs.  This function never
    logs the summary itself (the presence-avoidant gate runs after it and
    must be reflected in the same line).
    """
    sidecar = store_path_for_index(
        config.output_dir / f"{config.export_base_name}_review.json"
    )
    if not sidecar.exists():
        return {}, _RecallSeedStats(
            total_recalls=0, fact_kind_count=0, partial_count=0, sidecar=str(sidecar),
        )
    recalls = VerdictStore(sidecar).recalls()
    if not recalls:
        return {}, _RecallSeedStats(
            total_recalls=0, fact_kind_count=0, partial_count=0, sidecar=str(sidecar),
        )

    root_key = person_identity_key(config.given_name, config.surname, variant_table)
    root_identity = (root_key.given, root_key.surname)

    seeds: dict[tuple[str, str], str] = {}
    seen_canonical: set[tuple[str, str]] = set()
    fact_kind_count = 0
    partial_count = 0
    for fact_id, rec in recalls.items():
        if rec.get("recall_kind") != "person":
            fact_kind_count += 1
            continue
        raw_given = rec.get("given")
        raw_surname = rec.get("surname")
        if not (isinstance(raw_given, str) and isinstance(raw_surname, str)):
            partial_count += 1
            logger.info(
                "Skipping recall %s: malformed name parts (both name parts must be strings, "
                "both non-empty) -- not seeded as a search subject.",
                fact_id,
            )
            continue
        given, surname = raw_given.strip(), raw_surname.strip()
        if not (given and surname):
            partial_count += 1
            logger.info(
                "Skipping recall %s: partial name (a one-part report can never match an "
                "identity key, D-08) -- not seeded as a search subject.",
                fact_id,
            )
            continue
        key = person_identity_key(given, surname, variant_table)
        canonical = (key.given, key.surname)
        if canonical == root_identity:
            continue  # the root is already a direct subject
        if canonical in seen_canonical:
            continue  # a same-identity recall already seeded (first-filed wins)
        seen_canonical.add(canonical)
        seeds[(given, surname)] = fact_id

    return seeds, _RecallSeedStats(
        total_recalls=len(recalls),
        fact_kind_count=fact_kind_count,
        partial_count=partial_count,
        sidecar=str(sidecar),
    )


# T02/D099: the held-text recovery pass's not-recoverable reasons,
# name-free by construction (a reason string never carries a person's
# name or a recall comment).
_NOT_PRESENT_REASON = "person not present in previous export"
_LACKS_FIELD_REASON = "held text lacks the field"
_PARTIAL_NAME_REASON = "partial name"


def _held_text_recovery(
    config: CrawlConfig,
    graph: PersonGraph,
    variant_table: VariantTable,
    logger: logging.Logger,
    document_texts: dict[str, str],
    inherited_document_urls: set[str],
) -> None:
    """T02/D099: pre-flight held-text recovery for fact-kind recalls.

    A fact-kind recall names a vital field a person in the previous export
    is missing, with the claimed value.  When that person is genuinely
    present in the previous export (the presence seam), the held full-text
    documents the previous run already fetched are re-derived through the
    real engine path -- ``process_search_hit`` with ``queue=None`` -- with
    the recalled person as subject.  INV-01's subject-relative extraction
    therefore now sees a fact that sat unextracted in a relative's sheet,
    and the whole-person fill lands every findable missing vital field,
    not just the recalled one.  ``merge_person_attrs`` is fill-missing-only
    (an existing value is never overwritten), so the S01 floor gate cannot
    be broken.

    This pass spends zero live requests, reads nothing outside the output
    dir, and never clears or creates a recall (D076).  Each inherited
    document's text lands in ``document_texts[url]`` (so the export writes
    it and R036 stays verbatim-matchable) and its url in
    ``inherited_document_urls`` (so the export can stamp
    replayed-not-fetched).  Not-recoverable recalls are logged name-free
    with a reason, never silently; a cold run (no previous export) returns
    having done nothing.
    """
    try:
        export = presence.load_previous_export(config.output_dir, config.export_base_name)
    except (OSError, ValueError) as exc:
        # A corrupt, moved or trimmed previous export cannot be read, but
        # that must never abort the live crawl -- the recovery pass is
        # additive, so it degrades to zero work with a name-free warning.
        # (The review/replay loader stays loud; only this pre-flight pass
        # is forgiving, because its failure costs a recovery, never data.)
        logger.warning("Held-text recovery skipped: cannot load previous export (%s).", exc)
        return
    if export is None:
        # Cold run: no held text to recover from, no presence to seed
        # against -- byte-identical behavior, zero work.
        return

    sidecar = store_path_for_index(
        config.output_dir / f"{config.export_base_name}_review.json"
    )
    if not sidecar.exists():
        return
    recalls = VerdictStore(sidecar).recalls()
    if not recalls:
        return

    present = presence.present_person_ids(export)

    # The inherited held full-text documents: previous DocumentStore
    # entries with kind="document" and readable text.  Inherit them all up
    # front so every recovered fact's citation resolves and R036 stays
    # verbatim-matchable regardless of which recalled person re-derives
    # from which document.
    held_docs: list[tuple[str, str]] = []
    for url in export.documents.stored_urls():
        if export.documents.kind(url) != "document":
            continue
        text = export.documents.text(url)
        if text is None:
            continue
        held_docs.append((url, text))
        document_texts[url] = text
        inherited_document_urls.add(url)

    depth = config.max_tree_search_depth
    recovered = 0
    not_recoverable = 0
    reasons: dict[str, int] = {}

    for fact_id, rec in recalls.items():
        if rec.get("recall_kind") != "fact":
            continue
        person_id = rec.get("person_id")
        if not isinstance(person_id, str) or person_id not in present:
            reason = _NOT_PRESENT_REASON
        else:
            person = export.people_by_id[person_id]
            given = person.get("primary_given") or ""
            surname = person.get("primary_surname") or ""
            if not (given and surname):
                reason = _PARTIAL_NAME_REASON
            else:
                # get-or-create the recalled person in the NEW graph, then
                # re-derive from every inherited document with that person
                # as subject -- the queue-less offline seam, so the real
                # engine (extraction -> identity resolution -> sanity ->
                # structural integrity -> merge) fills the recalled field
                # and every other findable missing vital field.
                recovered_person = graph.get_or_create_person(
                    given, surname, variant_table, depth,
                )
                for url, text in held_docs:
                    process_search_hit(
                        graph, recovered_person, given, surname, text, url, depth,
                        config=None, variant_table=variant_table, logger=logger,
                        queue=None, visited_identities=None,
                    )
                field = rec.get("field")
                if field in _FACT_EVIDENCE_FIELDS and getattr(recovered_person, field, None):
                    recovered += 1
                    logger.info(
                        "Held-text recovery: recall %s recovered (%s) from held text, "
                        "awaiting your clear.",
                        fact_id, field,
                    )
                    continue
                reason = _LACKS_FIELD_REASON

        not_recoverable += 1
        reasons[reason] = reasons.get(reason, 0) + 1
        logger.info(
            "Held-text recovery: recall %s not recoverable (%s).", fact_id, reason,
        )

    if recovered or not_recoverable:
        reason_summary = ", ".join(
            f"{reason}: {count}" for reason, count in sorted(reasons.items())
        )
        logger.info(
            "Held-text recovery: %d recovered, %d not recoverable (%s).",
            recovered, not_recoverable, reason_summary or "no reasons",
        )


def _presence_avoidant_seed_gate(
    config: CrawlConfig,
    seeds: dict[tuple[str, str], str],
    variant_table: VariantTable,
    logger: logging.Logger,
) -> tuple[dict[tuple[str, str], str], int]:
    """S03: suppress re-seeding of person-kind recalls already present in the
    previous export under an exact identity key.

    A warm same-base re-run of a root whose review export already found and
    learned about a recalled person (at least one vital fact or edge) would
    otherwise re-seed that recall and re-pay its search slots for nothing
    (MEM339).  This gate drops those seeds, name-free, without touching the
    D056 eligibility or SearchQueue tier contract -- it only narrows WHO is
    seeded, never how a seed is searched.

    The previous export is read through the same presence seam S02 uses
    (``presence.load_previous_export`` + ``presence.presence_by_identity_key``),
    exact keys only (INV-02 / D-08, never fuzzy).  A seed whose canonical
    ``(given, surname)`` key maps to a present person is suppressed (counted,
    and logged name-free with the recall's fact_id) -- UNLESS that key is in
    the previous run's still-failing loop-integrity bucket (the verify-present
    audit's ``fix-insufficient`` verdicts, read via
    ``presence.audit_failing_keys``): a present-but-fix-insufficient person
    (facts failing to cite held text, linked-gedcom false, family graph
    missing) must still re-seed.  Every other seed is kept.
    Same-base scoping holds automatically: a different base's export (or an
    absent index) yields ``None`` from the loader, and the gate returns the
    seeds untouched -- a cold run stays byte-identical to D090.

    Best-effort by design: a corrupt/unreadable previous export must never
    abort the live crawl, so the load degrades to a name-free warning and
    the seeds pass through unchanged (zero suppression, zero waste removed,
    but zero risk).
    """
    if not seeds:
        return seeds, 0

    try:
        export = presence.load_previous_export(config.output_dir, config.export_base_name)
    except (OSError, ValueError) as exc:
        # A corrupt, moved or trimmed previous export cannot be read, but
        # that must never abort the live crawl -- the gate is additive, so
        # it degrades to zero suppression with a name-free warning.
        logger.warning(
            "Presence-avoidant seeding skipped: cannot load previous export (%s).", exc,
        )
        return seeds, 0
    if export is None:
        # Cold run, a different base, or an absent index: no previous
        # presence to seed against -- byte-identical D090 behavior.
        return seeds, 0

    present_by_key = presence.presence_by_identity_key(export)

    # S03/T02: consult the previous run's verify-present audit JSON for the
    # still-failing loop-integrity bucket.  Presence alone cannot distinguish
    # "present and recovered" from "present but fix-insufficient" (facts not
    # citing held text, linked-gedcom false, family graph missing) -- only the
    # audit's fix-insufficient verdict can.  A present-but-fix-insufficient
    # person must still re-seed.  Best-effort: an absent/corrupt audit degrades
    # to presence-seam-only (empty failing set).
    failing_keys = presence.audit_failing_keys(config.output_dir, config.export_base_name)

    gated: dict[tuple[str, str], str] = {}
    suppressed = 0
    for (given, surname), fact_id in seeds.items():
        key = person_identity_key(given, surname, variant_table)
        canonical = (key.given, key.surname)
        # Suppress only when present AND recovered: present-but-fix-insufficient
        # (in the audit's failing bucket) still seeds, and an absent person
        # seeds.
        if canonical in present_by_key and canonical not in failing_keys:
            suppressed += 1
            logger.info(
                "Presence-avoidant seeding: recall %s not re-seeded (already present).",
                fact_id,
            )
        else:
            gated[(given, surname)] = fact_id
    return gated, suppressed


def _kinship_detail_order(census, people):
    """Sort a kinship map for the per-person detail log.

    Blood relatives come first, ordered by ``(degree, removal)``, then
    everyone with no blood path ordered by name. The person id is the final
    tie-breaker so the order is deterministic for same-named people.
    """

    def key(item):
        person_id, kinship = item
        person = people.get(person_id)
        given = person.primary_given if person is not None else ""
        surname = person.primary_surname if person is not None else ""
        return (
            kinship.degree is None,
            kinship.degree if kinship.degree is not None else 0,
            kinship.removal if kinship.removal is not None else 0,
            given,
            surname,
            person_id,
        )

    return sorted(census.items(), key=key)


def _log_kinship_census(
    graph: PersonGraph,
    root_id: str,
    root_name: str,
    logger: logging.Logger,
    *,
    detail: bool,
) -> dict[str, Kinship] | None:
    """Log the crawl-end kinship census for ``root_id`` (read-only).

    Returns the computed map so the caller can write the kinship graph
    files from the same classification (one computation, one failure
    surface); returns ``None`` when the census could not be computed.

    One INFO block: the four class counts, the degree table, and the
    ambiguity count. The four counts partition every Person, with the origin
    itself counted under "blood relatives" as its own degree-0 relative and
    excluded from the degree table (which lists degree >= 1 only); that is
    what makes the headline count one larger than the table's sum on the
    measured corpus (419 vs 418).

    ``detail`` adds one INFO line per person (degree, removal, term, display
    name) sorted by ``(degree, removal, given, surname)``; people with no
    blood path print once with ``degree=-``. It is opt-in because the lines
    carry names.

    Diagnostic only: the census can never fail a crawl. Any exception is
    logged as one WARNING naming the exception type and the crawl continues
    with its graph exactly as it would without the census.
    """
    try:
        census = kinship_of(graph, root_id)
        people = {person.id: person for person in graph.people()}

        blood = sum(1 for k in census.values() if k.degree is not None)
        affinal = sum(1 for k in census.values() if k.affinal)
        in_law_only = sum(
            1 for k in census.values()
            if k.connected and k.degree is None and not k.affinal
        )
        not_connected = sum(1 for k in census.values() if not k.connected)

        by_degree: dict[int, int] = {}
        terms_by_degree: dict[int, set[str]] = {}
        for kinship in census.values():
            if kinship.degree is None or kinship.degree == 0:
                continue
            by_degree[kinship.degree] = by_degree.get(kinship.degree, 0) + 1
            terms_by_degree.setdefault(kinship.degree, set()).add(kinship.term)

        # "Reachable by more than one degree": count distinct degrees, not
        # paths -- two paths of the same degree are not an ambiguous
        # classification and the minimum is the same either way.
        ambiguous = sum(
            1 for k in census.values()
            if len({degree for degree, _ in k.paths}) > 1
        )

        logger.info(
            "Kinship from %s: %d blood relatives, %d spouses of blood relatives, "
            "%d connected only through marriage, %d not connected",
            root_name, blood, affinal, in_law_only, not_connected,
        )
        degree_cells = "  ".join(
            "%d: %d (%s)"
            % (degree, by_degree[degree], "/".join(sorted(terms_by_degree[degree])))
            for degree in sorted(by_degree)
        )
        logger.info("Kinship degrees: %s", degree_cells or "none")
        logger.info(
            "Kinship ambiguity: %d people reachable by more than one degree (minimum kept)",
            ambiguous,
        )

        if detail:
            for person_id, kinship in _kinship_detail_order(census, people):
                person = people.get(person_id)
                name = person.display_name() if person is not None else person_id
                if kinship.degree is None:
                    logger.info(
                        "degree=- removal=- term=%s %s", kinship.term, name,
                    )
                else:
                    logger.info(
                        "degree=%d removal=%d term=%s %s",
                        kinship.degree, kinship.removal, kinship.term, name,
                    )
        return census
    except Exception as exc:  # noqa: BLE001 -- diagnostic only, never fatal
        logger.warning(
            "Kinship census failed (%s: %s); continuing without it.",
            type(exc).__name__, exc,
        )
        return None


# The per-run tier histogram's filename suffix: the CLI's export stem plus
# this suffix, written next to the other post-run artefacts in --output-dir
# (the kinship census/graph files, the review index).
TIER_HISTOGRAM_SUFFIX = "_tier_histogram.json"

# The per-run per-category search outcome artefact's filename suffix: the
# CLI's export stem plus this suffix, written next to the tier histogram and
# the other post-run artefacts in --output-dir.
SEARCH_OUTCOMES_SUFFIX = "_search_outcomes.json"

# The per-run per-document fetch outcome artefact's filename suffix: the
# CLI's export stem plus this suffix, written next to the tier histogram,
# the search outcomes and the other post-run artefacts in --output-dir.
FETCH_OUTCOMES_SUFFIX = "_fetch_outcomes.json"

# The per-run terminal run-summary artefact's filename suffix: the CLI's
# export stem plus this suffix, written next to the tier histogram, the
# search outcomes and the fetch outcomes in --output-dir.
RUN_SUMMARY_SUFFIX = "_run_summary.json"
# M093/S02: the counts-only scope record every run writes beside its other
# terminal artefacts (gated and ungated).  Nine fixed-order keys, one enum and
# integers only -- never a person, URL or document text (INV-05).
SCOPE_SUMMARY_SUFFIX = "_scope_summary.json"
# M093/S02 (SCOPE-03): the source-note prefix the byproduct recording pass
# stamps on a recorded-but-not-searched out-of-scope person.  Kept here so the
# note text and the code that writes it cannot drift.
OUT_OF_SCOPE_NOTE_PREFIX = "Not searched (out of eligibility scope)"


class EligibilityRefusalError(Exception):
    """An explicit search subject lies outside the eligibility ring.

    Raised by :func:`run_crawl` pre-flight -- after the root and recorded
    people exist and before any request is spent -- when a ``--search-subject``
    identity resolves to a person outside ``kinship.blood_scope_ids`` (or to
    no recorded person at all) and the run did not set
    ``allow_out_of_scope_subject``.  ``cli.py`` catches it around both
    ``run_crawl`` call sites and exits non-zero, so the refusal is loud and
    never a silent skip or a search (SPEC section 3, admission case 2).
    """


def _tier_counts(tiers: Iterable[str]) -> dict[str, int]:
    """Zero-filled tier histogram over ``TIER_ORDER``.

    Every one of the five labels is always present (a zero is a measurement:
    no entry of that tier was classified), so two histograms can be compared
    key-by-key without treating a missing key as anything but zero.  An
    unknown label is counted under its own key rather than dropped -- that
    can only happen if a future classifier grows a label this module does not
    know, and silently losing those people would make the metric lie.
    """
    counts = {tier: 0 for tier in TIER_ORDER}
    for tier in tiers:
        counts[tier] = counts.get(tier, 0) + 1
    return counts


def tier_histogram(graph: PersonGraph) -> dict[str, int]:
    """Count every Person in the finished graph by its root-relative tier.

    The tier is ``PersonGraph.lineage()`` -- the same classification the
    search queue reads at pop time (via ``SearchQueue._classify``) -- so the
    histogram is the graph's own per-person answer, not a re-derivation from
    the log stream.  Called after every post-crawl pass, so the counts
    describe the graph that is about to be exported; the per-version lineage
    memo makes one call per person cheap regardless of graph size.

    The root counts as ``self``; a person with no known parent-child path
    counts as ``unconnected`` -- the same honest "not yet known" state the
    queue serves last (INV-03: an unclassifiable entry is never dropped).
    """
    return _tier_counts(graph.lineage(person.id) for person in graph.people())


def write_tier_histogram(
    graph: PersonGraph,
    path: Path,
    *,
    strategy: str,
    search_order: list[tuple[str, str]],
) -> dict:
    """Persist this run's tier histogram as JSON at ``path``.

    Two views, because they answer different questions:

    * ``search_order`` / ``search_tiers`` -- every person this run actually
      searched, in pop order, with the tier it was served at; ``search_tiers``
      is the same sequence's histogram, so it carries exactly the numbers the
      per-pop ``Searching for ... (tier: ...)`` log lines used to be read by
      hand for.  The names are the log line's names (this file is the
      persisted form of that diagnostic stream, like ``_kinship.csv`` it is a
      run artefact in --output-dir, never a tracked file).  Under the default
      ancestors-first strategy the pop tier is the queue's classify answer at
      that moment (a late-discovered ancestor re-promotes pending entries,
      which is exactly what the recorded sequence shows).
    * ``graph_tiers`` -- the finished graph's per-person classification, one
      count per tier across every Person (``tier_histogram``).

    The ``search_tiers``/``graph_tiers`` blocks are counts only; the
    ``search_order`` detail repeats the display names the run log already
    printed at INFO, so the file is a personal-data artefact exactly like the
    kinship files and is written into --output-dir under the same care (never
    a tracked fixture).  Keys are written in a fixed order and the JSON is
    deterministic, so re-running an unchanged crawl produces byte-identical
    content.

    The parent directory is created when absent, matching the kinship writers
    (a fresh --output-dir works exactly like an existing one).  Returns the
    payload written, so the caller can log the counts without re-reading.
    """
    tiers = [tier for _name, tier in search_order]
    payload = {
        "strategy": strategy,
        "searched": len(search_order),
        "search_order": [
            {"name": name, "tier": tier} for name, tier in search_order
        ],
        "search_tiers": _tier_counts(tiers),
        "graph_people": sum(1 for _ in graph.people()),
        "graph_tiers": tier_histogram(graph),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def _write_counts_json(payload: dict, path: Path) -> dict:
    """Write one payload as fixed-indent JSON at ``path``.

    The shared fixed-key, byte-deterministic payload body of the three
    outcome writers: deterministic bytes (re-running an unchanged crawl
    reproduces the file byte-for-byte), the parent directory created when
    absent, a trailing newline, and the payload returned so the caller can
    log the counts without re-reading.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def write_search_outcomes(records: list[dict], path: Path) -> dict:
    """Persist this run's per-category search outcomes as JSON at ``path``.

    ``records`` are the per-category records
    ``site.search_all_categories`` appends to ``session.search_outcomes``:
    one ``{category, orders, orders_attempted, hits, kept, outcome}`` entry
    per searched category, with ``outcome`` one of ``kept`` / ``empty`` /
    ``error``.  ``orders`` is the list of search order strings the caller
    itself supplied for that category (the exact-name orders plus the
    proximity form when enabled), so a record with zero attempts carries an
    empty list, never ``None``.  This artefact is the durable replacement for
    hand-parsing the per-order WARNING/INFO log stream when a category
    silently yielded zero hits or died on a request error.

    The only name values are the search orders the caller itself supplied as
    its subjects (in a multi-person crawl these include relatives the crawl
    discovered), never a hit title, snippet or row text: like the tier
    histogram, this is a name-bearing personal-data file in the gitignored
    output directory, never a tracked fixture (INV-05).  Same contract as
    ``write_tier_histogram`` and ``write_fetch_outcomes``: fixed key order,
    deterministic bytes (re-running an unchanged crawl reproduces the file
    byte-for-byte), parent directory created when absent, and the payload
    returned so the caller can log the counts without re-reading.
    """
    return _write_counts_json({"categories": records}, path)


def write_fetch_outcomes(records: list[dict], path: Path) -> dict:
    """Persist this run's per-document fetch outcomes as JSON at ``path``.

    ``records`` are the counts-only per-document records
    ``site.fetch_document`` appends to ``session.fetch_outcomes``: one
    ``{"url", "outcome"}`` entry with ``outcome == "ok"`` per successful
    fetch, and one ``{"url", "outcome", "error_kind"}`` entry with
    ``outcome == "failed"`` per fetch that raised, where ``error_kind`` is
    the exception type name.  This artefact is the durable replacement for
    hand-parsing the "Failed to fetch document" WARNING stream, and it makes
    a failed fetch distinguishable from a document that was never linked.

    No person text is recorded anywhere: a document URL, an outcome enum and
    an exception type name only -- never an exception message or row text
    (INV-05-safe, so it is safe to leave on for every run).  Same contract as
    ``write_search_outcomes``: fixed key order, deterministic bytes
    (re-running an unchanged crawl reproduces the file byte-for-byte),
    parent directory created when absent, and the payload returned so the
    caller can log the counts without re-reading.
    """
    return _write_counts_json({"fetches": records}, path)


def write_run_summary(summary: dict, path: Path) -> dict:
    """Persist this run's terminal counts as JSON at ``path``.

    The summary is the run's closing tally in one fixed-key-order,
    counts-only document::

        {"people", "relationships", "requests", "cache_served",
         "budget", "categories"}

    Every value is an integer.  ``people`` / ``relationships`` are the
    graph's totals AFTER the post-crawl family-consistency pass -- written
    later than the terminal "Crawl finished:" log line, which reports the
    graph before that pass merges, withholds and restores, so the two
    totals may legitimately differ (the summary is the final graph; the
    earlier line is pre-reconcile).  ``requests`` / ``cache_served`` are
    the session's request and cache-hit counters, ``budget`` is
    ``config.max_requests`` and ``categories`` is the number of
    per-category search outcome records this run produced.  No person name, birth/death value or row text is recorded
    anywhere (INV-05-safe, so it is safe to leave on for every run).

    Same contract as ``write_search_outcomes``: fixed key order,
    deterministic bytes (re-running an unchanged crawl reproduces the file
    byte-for-byte), parent directory created when absent, and the payload
    returned so the caller can log the counts without re-reading.
    """
    return _write_counts_json(
        {
            "people": summary["people"],
            "relationships": summary["relationships"],
            "requests": summary["requests"],
            "cache_served": summary["cache_served"],
            "budget": summary["budget"],
            "categories": summary["categories"],
        },
        path,
    )


def write_scope_summary(counts: dict, path: Path) -> dict:
    """Persist this run's blood-scope gate counts as JSON at ``path``.

    The scope artefact is a second counts-only document, deliberately kept
    out of :func:`write_run_summary` (whose six-key payload is pinned by
    ``tests/test_run_summary.py`` and must not grow).  Exactly the nine
    contract keys of SPEC section 3.3, in that pinned fixed order, with
    ``gate_scope`` the only string and the four ring counts coming from the
    same memoized ``kinship.blood_scope_counts`` call the gate's
    ``blood_scope_ids`` reads, so the artefact and the gate cannot disagree.
    ``excluded_candidates`` is the queue's refused-name accumulator size,
    never subtracted from ``total``; ``byproduct_notes`` and
    ``fallback_searches`` are the passes' own returned counts (served
    admissions for the fallback); ``fallback_cap`` is
    ``config.ambiguity_fallback_max_requests``.

    Counts plus one enum only -- never a person, place, URL, query body or
    document text (INV-05).  Written for both gated and ungated runs, because
    the artefact describes the run rather than the policy.  Same terminal
    writer contract as :func:`write_run_summary`: fixed key order,
    deterministic bytes on an unchanged run, parent directory created when
    absent, and the payload returned so the caller can log the counts without
    re-reading.
    """
    return _write_counts_json(
        {
            "gate_scope": counts["gate_scope"],
            "blood": counts["blood"],
            "affinal": counts["affinal"],
            "in_law_parents": counts["in_law_parents"],
            "total": counts["total"],
            "excluded_candidates": counts["excluded_candidates"],
            "byproduct_notes": counts["byproduct_notes"],
            "fallback_searches": counts["fallback_searches"],
            "fallback_cap": counts["fallback_cap"],
        },
        path,
    )


def record_out_of_scope_byproducts(
    graph: PersonGraph,
    root_id: str,
    searched_person_ids: set[str],
    logger: logging.Logger,
) -> int:
    """Stamp one explanatory note on every recorded-but-not-searched
    out-of-scope person (SPEC section 6, SCOPE-03, INV-03).

    The gate refuses a search slot, never a person: an out-of-scope person who
    appears in a row of a fetched document already keeps a node and that row's
    facts (the extraction path never consults the gate), and this pass adds the
    one thing the export would otherwise leave implicit -- why nobody spent a
    request on them. A Person is noted when all three conditions hold:

    * the person is **not** in the final ``kinship.blood_scope_ids`` ring
      (post-crawl, so the late-discovery ripple's final answer is used);
    * the person was **not** searched in this run -- the mandatory exclusion,
      supplied by the crawl as the run's searched-identity set. Without it a
      person legitimately searched before a re-scope pushed their identity out
      of the ring would carry both search-derived facts and a "not searched"
      note, which is a lie about the run;
    * the person carries at least one fact statement with a document URL (a
      row fact with provenance -- the note names only the documents that
      actually stated something about them).

    The note text is ``OUT_OF_SCOPE_NOTE_PREFIX`` + "; source document(s): " +
    the sorted, deduplicated document URLs joined with ", ".  One note per
    person, never one per document, appended through the public
    :meth:`PersonGraph.merge_person_attrs` notes path so note semantics stay
    shared with every other graph note (and a re-run's identical note dedups
    there rather than accumulating). Sorted and deduplicated so two runs over
    the same documents produce byte-identical note text.

    Structurally cannot search: the pass receives no queue, no session and no
    config, so it cannot construct or enqueue a request. Its only outputs are
    the notes and the returned count (the scope artefact's ``byproduct_notes``
    key). Read-only on membership: it computes the final ring once and never
    mutates a Person beyond appending the note.
    """
    scope = blood_scope_ids(graph, root_id)
    searched = set(searched_person_ids)
    noted = 0
    for person in graph.people():
        if person.id in scope or person.id in searched:
            continue
        document_urls = sorted({
            statement.document_url
            for statement in person.statements.values()
            if statement.document_url
        })
        if not document_urls:
            continue
        note = (
            f"{OUT_OF_SCOPE_NOTE_PREFIX}; source document(s): "
            + ", ".join(document_urls)
        )
        graph.merge_person_attrs(person.id, notes=[note])
        noted += 1
    if noted:
        # Counts only -- never a person, a name or a URL (INV-05).
        logger.info(
            "Out-of-scope byproduct notes: %d recorded person(s) kept with "
            "their row facts and one source note; no search slot spent.",
            noted,
        )
    return noted


# M093/S02/T06 (SCOPE-04, SPEC section 7.1): per-graph memo for the ambiguity
# fallback's trigger scan.  The entry is ``(key, frozenset)`` and the key is
# ``(root_id, topology_version, identity_version)`` -- the same two D085
# counters the kinship memos key on, no third.  The trigger is the graph's
# own identity-split class, which can only change when a Person is created or
# an edge is recorded, so an iteration with no counter change costs one
# dictionary lookup plus a tuple compare.  Weak-keyed like kinship._MEMO: a
# finished crawl's graph (and this entry) can be collected.
_FALLBACK_TRIGGER_MEMO: weakref.WeakKeyDictionary[
    "PersonGraph", tuple[tuple[str, str, str], frozenset[str]],
] = weakref.WeakKeyDictionary()


def ambiguity_fallback_ancestors(
    graph: PersonGraph,
    root_id: str,
    variant_table: VariantTable,
    logger: logging.Logger | None = None,
) -> frozenset[str]:
    """The direct ancestors the ambiguity fallback must compensate for.

    A *flagged ancestor* is a Person for whom all of the following hold
    (SPEC section 7.1):

    * its ``Kinship`` entry has ``degree is not None`` and ``degree > 0`` --
      a blood relative, with the degree test excluding the origin itself
      (degree 0) and every affinal person (degree None);
    * ``up_person == 0`` -- the direct-ancestor ladder of parent, grandparent
      and great-grandparent (the person IS the chosen common ancestor);
    * the graph records the existing identity-split class for the name:
      ``identity_variants(given, surname, variant_table)`` is non-empty or
      ``_is_split_identity(person_id)`` is true.

    The trigger is never a name-similarity test: it reads the split/conflict
    classification the identity guards already maintain, so INV-02's
    exact-comparison rule is not loosened by the fallback's existence (the
    ledger's ``identity-conflict``/``ambiguous-identity`` reason codes name
    the same class at the candidate seam; they are the provenance vocabulary,
    not a second detector).

    Purely read-only, and version-memoized (see
    ``_FALLBACK_TRIGGER_MEMO``) so the per-iteration step is free on an
    iteration where the graph did not change.

    A trigger scan that raises is a diagnostic failure, never a crawl failure:
    the fallback is an opportunistic compensation for the gate's same-name
    blindness, so the run continues without it and one WARNING names the
    exception type (the same contract the post-crawl diagnostic passes use).
    The empty answer is memoized for that graph version too, so a broken scan
    costs one walk and one WARNING rather than one per iteration.
    """
    key = (root_id, graph.topology_version, graph.identity_version)
    cached = _FALLBACK_TRIGGER_MEMO.get(graph)
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        kinship_map = kinship_of(graph, root_id)
        flagged: set[str] = set()
        for person_id, entry in kinship_map.items():
            if entry.degree is None or entry.degree == 0 or entry.up_person != 0:
                continue
            person = graph.get_person(person_id)
            if graph.identity_variants(
                person.primary_given, person.primary_surname, variant_table,
            ):
                flagged.add(person_id)
                continue
            if graph._is_split_identity(person_id):
                flagged.add(person_id)
    except Exception as exc:  # noqa: BLE001 -- diagnostic only, never fatal
        _FALLBACK_TRIGGER_MEMO[graph] = (key, frozenset())
        # Deliberately does not name a person or a field: the exception type is
        # the whole diagnostic, the same counts-only discipline as the other
        # pass warnings.
        (logger or logging.getLogger(__name__)).warning(
            "Ambiguity fallback trigger scan failed (%s); continuing without "
            "the fallback for this graph version.",
            type(exc).__name__,
        )
        return frozenset()
    result = frozenset(flagged)
    _FALLBACK_TRIGGER_MEMO[graph] = (key, result)
    return result


class _AmbiguityFallbackScheduler:
    """Bounded one-hop affinal sweep for same-name-ambiguous ancestors.

    The gate is name-blind at the search layer, so a blood ancestor whose name
    collides with another identity can go under-searched.  D-07 accepts the
    INV-02 same-name risk and bounds the compensation (SPEC section 7): for
    each flagged ancestor (``ambiguity_fallback_ancestors``) the scheduler
    admits that ancestor's ``spouses_of`` neighbourhood and, for each of those
    spouses, their ``parents_of`` -- one hop, then it stops -- as *terminal
    direct search subjects* at ``config.max_tree_search_depth``.  The terminal
    contract carries over unchanged from recall seeds and explicit subjects:
    each admitted person is searched for their own facts, their relatives are
    recorded at the next depth and never re-enqueued.

    Hard bound: the delta of ``session.request_count`` since the first
    fallback enqueue, checked before each further admission, against
    ``config.ambiguity_fallback_max_requests``.  An already-admitted person
    always finishes, so INV-04's soft-budget policy still wins and the cap can
    be overshot by at most one person's search.  ``0`` disables the fallback
    (a distinct rollback from ``--no-blood-eligibility-gate``: it does not
    restore the ungated traversal).

    The sweep searches names only.  It never merges identities, never loosens
    the exact-comparison rule and never turns a withheld edge into a linked
    one; its only effect is bounded search slots for people already connected
    to a flagged ancestor through recorded spouse and parent edges.

    Admission is idempotent per ancestor (``_admitted_ancestors``, a
    crawl-local set), so repeated iterations do not re-enqueue the same
    neighbourhood.  ``enqueued`` is the scheduler's own admission count and
    ``served`` the count of those admissions whose search actually ran --
    the scope artefact's ``fallback_searches`` key carries ``served``, so a
    candidate that can never be served is never reported as a search
    (counts only, INV-05).
    """

    def __init__(
        self,
        *,
        config: CrawlConfig,
        session: PoliteSession,
        graph: PersonGraph,
        root_id: str,
        variant_table: VariantTable,
        queue: SearchQueue,
        terminal_subject_identities: set[tuple[str, str]],
        visited_identities: set[tuple[str, str]],
        logger: logging.Logger,
    ) -> None:
        self._config = config
        self._session = session
        self._graph = graph
        self._root_id = root_id
        self._variant_table = variant_table
        self._queue = queue
        self._terminal_subject_identities = terminal_subject_identities
        self._visited_identities = visited_identities
        self._logger = logger
        # The request counter at the first admitted person: the cap is a
        # delta from here, so the baseline is the run's own fallback start.  A
        # search started before the fallback can never consume the cap.
        self._baseline: int | None = None
        self._admitted_ancestors: set[str] = set()
        self._admitted_identities: set[tuple[str, str]] = set()
        # The not-yet-admitted candidates of every flagged ancestor, in the
        # sweep's one-hop order.  Carried across iterations because admission
        # is one person per iteration (see ``step``).
        self._pending: list[str] = []
        # The identity admitted and not yet served.  Nothing further is
        # admitted while it is outstanding: the cap reads a request delta, so
        # one outstanding admission is what bounds the overshoot to at most
        # one person's search (SPEC section 7.2).  An outstanding admission
        # that can no longer be served (its entry stopped resolving in-ring
        # after the graph moved under it) is abandoned below rather than
        # wedging every later step on it.
        self._outstanding: tuple[str, str] | None = None
        self._outstanding_name: tuple[str, str, int] | None = None
        self._stopped = False
        self.enqueued = 0
        self.served = 0

    def step(self) -> int:
        """Run one per-iteration pass; return the cumulative admitted count.

        Each pass admits at most *one* further fallback person, and nothing at
        all while the previous admission has not been served.  That is what
        makes the request cap measurable: the delta of
        ``session.request_count`` since the first admission can only advance
        once that person's own search has run, so a cap of two people at the
        measured 48 POSTs per person stops the sweep after two -- the cap can
        be overshot by at most one person's search (SPEC section 7.2).  An
        admission skipped because the person is already searched or already a
        terminal subject costs no request, so the pass continues to the next
        candidate instead of wasting an iteration.
        """
        cap = self._config.ambiguity_fallback_max_requests
        if cap <= 0 or self._stopped:
            # ``0`` disables the fallback.  Inert, not a slower path; and a
            # sweep the cap already stopped never restarts.
            return self.enqueued
        if self._outstanding is not None:
            if self._outstanding in self._visited_identities:
                # The outstanding admission's search has run (its identity
                # joined the served set): it moves the request counter, so
                # the next admission may resume.
                self.served += 1
                self._outstanding = None
                self._outstanding_name = None
            else:
                # Still unserved.  Re-ask the queue whether the enqueued name
                # is still servable: a graph move can silently re-scope the
                # entry out of the pop contract (an out-of-ring neighbour,
                # a name whose identity has no default-key slot) and the
                # entry would then be refused at every pop -- waiting on it
                # forever would wedge the sweep (review required change 1).
                # Abandon the admission truthfully: it is never counted as a
                # search, and the sweep proceeds to the next candidate.
                if self._queue.would_serve(self._outstanding_name) is None:
                    self._outstanding = None
                    self._outstanding_name = None
                    self._logger.info(
                        "Ambiguity fallback: one admitted subject's queue entry "
                        "is no longer servable after the latest graph change; "
                        "abandoned without a search (%d admitted, %d served in "
                        "this run).",
                        self.enqueued,
                        self.served,
                    )
                else:
                    # The last admitted person has not been served yet, so the
                    # request counter has not moved on their account: admitting
                    # another now would let the sweep overshoot the cap by more
                    # than one person's search.
                    return self.enqueued
        # Refresh the version-memoized trigger scan and queue each newly
        # flagged ancestor's one-hop neighbourhood exactly once (idempotent
        # per ancestor -- a cap cut-off is never retried later).
        for ancestor_id in sorted(
            ambiguity_fallback_ancestors(
                self._graph, self._root_id, self._variant_table, self._logger,
            ),
            key=lambda pid: int(pid[1:]),
        ):
            if ancestor_id in self._admitted_ancestors:
                continue
            self._admitted_ancestors.add(ancestor_id)
            candidates = self._neighbourhood(ancestor_id)
            self._pending.extend(candidates)
            self._logger.info(
                "Ambiguity fallback: a flagged direct ancestor was admitted "
                "for a one-hop affinal sweep (%d candidate(s) recorded).",
                len(candidates),
            )
        while self._pending:
            if self._cap_reached(cap):
                self._stopped = True
                self._logger.warning(
                    "Ambiguity fallback: request cap reached (%d requests "
                    "since the first fallback enqueue); stopping the sweep "
                    "with %d subject(s) admitted in this run.",
                    cap,
                    self.enqueued,
                )
                return self.enqueued
            candidate_id = self._pending.pop(0)
            if self._admit(candidate_id):
                # Counts only -- never a person or a name (INV-05).
                self._logger.info(
                    "Ambiguity fallback: admitted one terminal direct search "
                    "subject from a flagged ancestor's one-hop affinal "
                    "neighbourhood (%d admitted in this run).",
                    self.enqueued,
                )
                return self.enqueued
        return self.enqueued

    def _neighbourhood(self, ancestor_id: str) -> list[str]:
        """Spouses of the ancestor, then the parents of each of those
        spouses -- one hop, deterministic numeric-id order, distinct."""
        candidates: list[str] = []
        seen: set[str] = set()
        for spouse_id in self._graph.spouses_of(ancestor_id):
            if spouse_id not in seen:
                seen.add(spouse_id)
                candidates.append(spouse_id)
            for parent_id in self._graph.parents_of(spouse_id):
                if parent_id not in seen:
                    seen.add(parent_id)
                    candidates.append(parent_id)
        return candidates

    def _cap_reached(self, cap: int) -> bool:
        """Is the request delta at or above the configured bound?

        The first admission always passes (there is no baseline yet), so a
        person already admitted always finishes: the cap is checked before
        each *further* admission, exactly as SPEC section 7.2 states.
        """
        if self._baseline is None:
            return False
        return self._session.request_count - self._baseline >= cap

    def _admit(self, person_id: str) -> bool:
        """Enqueue one neighbour as a terminal direct subject; True if added.

        A candidate the pop-time contract cannot serve is skipped instead of
        enqueued (same ``queue.would_serve`` verdict a pop would reach), in
        either of two reproduced classes: the candidate's identity has no
        default-key slot (a split-off second wife recorded as a suffixed
        identity resolves ``None`` or to another same-named identity), or a
        pedigree-collapse neighbour sits outside the ring (an in-law clause
        reads only the parents of affinal spouses, so the parent of a
        spouse that is in the ring through its own blood path is an
        out-of-ring orphan).  Enqueueing either would wedge the sweep that
        waits for the entry to be served (review required change 1) and
        count a search that never happens; skipping is name-free and
        honest, and the candidate keeps its byproduct/recall surface.
        """
        person = self._graph.get_person(person_id)
        identity = _person_identity_key(person, self._variant_table)
        if identity in self._visited_identities:
            # Already searched (the ancestor's own spouse is normally the
            # other parent, popped long before the fallback fires).
            return False
        if (
            identity in self._terminal_subject_identities
            or identity in self._admitted_identities
        ):
            # A recall seed / explicit subject / earlier fallback admission.
            return False
        entry = (
            person.primary_given, person.primary_surname,
            self._config.max_tree_search_depth,
        )
        resolved_id = self._queue.would_serve(entry)
        if resolved_id is None or resolved_id != person.id:
            self._logger.info(
                "Ambiguity fallback: one flagged ancestor's neighbour is not "
                "servable as a terminal subject (unresolvable or gate-refused "
                "entry) and is skipped without a search (%d admitted in this run).",
                self.enqueued,
            )
            return False
        self._queue.append(entry)
        self._terminal_subject_identities.add(identity)
        self._admitted_identities.add(identity)
        self._outstanding = identity
        self._outstanding_name = entry
        self.enqueued += 1
        if self._baseline is None:
            self._baseline = self._session.request_count
        return True


def run_crawl(
    config: CrawlConfig,
    logger: logging.Logger,
    state: CrawlState | None = None,
    document_texts: dict[str, str] | None = None,
    snippet_texts: dict[str, str] | None = None,
    inherited_document_urls: set[str] | None = None,
    candidate_store: CandidateStore | None = None,
) -> PersonGraph:
    """Search the starting person, follow their relatives, and return the
    graph. ``state``, when given, is populated with live references to
    this run's working set for the status display (see tui.py); leaving
    it None changes nothing about the crawl.

    ``document_texts`` and ``snippet_texts`` are output parameters, read
    by the caller after the run (the CrawlState populate pattern: pass a
    dict, read it after). When ``document_texts`` is None a fresh store
    is allocated exactly as before -- zero change for existing callers;
    otherwise the caller's dict IS this run's working store, and the
    crawl owns it for the run's duration: every fetched document's
    url -> full response text lands in it (INV-01's free re-read store;
    only the allocation moves, the semantics do not). It is deliberately
    NOT published into the CrawlState -- the status display has no use
    for whole documents, and tui.py stays a pure observer.

    ``snippet_texts`` collects the snippet the engine actually processed
    (url -> snippet) wherever a hit's processed text stayed the snippet:
    full-document fetching off, a fetch that returned nothing, or the
    per-person document cap reached. The first processed snippet wins
    (setdefault); a later fetched full text supersedes it at review-
    export time (review_export.py's precedence). Left None, no snippets
    are recorded -- callers that don't want them pay nothing.

    ``inherited_document_urls`` (T02) collects the urls of the held
    full-text documents the held-text recovery pass re-derived from --
    the documents whose text was inherited from the previous export
    rather than fetched this run, so the review export can stamp them
    ``replayed_not_fetched``.  Same populate-set pattern as the dicts:
    None allocates a fresh set (zero change for existing callers);
    otherwise the caller's set is populated for the run's duration.

    ``candidate_store`` (M055/S05/T02) is an optional
    ``candidate_facts.CandidateStore``.  None -- every caller today -- is a
    byte-identical crawl.  When given, its ACCEPTED relationship candidates
    are folded into the graph after the crawl loop and before the post-crawl
    passes (see :func:`apply_accepted_candidates`); pending and rejected
    rows add nothing, and every accepted row passes the same identity,
    sanity and structural gates the document path uses.  The pass is
    read-only on the store and idempotent on a re-run.

    D076/D090: before any request is spent, the run reads the review-verdicts
    sidecar that belongs to its own export base
    (``<output_dir>/<export_base_name>_review_verdicts.jsonl``, the
    sibling of ``<base>_review.json``, via _recall_search_subjects). Live,
    full-named, person-kind missing-person recalls found there are appended
    after the root as terminal direct search subjects at the current
    --max-tree-search-depth bound, each searched by name like the root and
    carrying a provenance note naming its recall fact_id; the seed's own
    relatives are recorded from its documents but never queued. The crawl is
    strictly read-only on the sidecar. No matching sidecar -- or only
    cleared, fact-kind or one-part recalls -- means zero seeds and
    byte-identical behavior."""
    session = PoliteSession(config, logger)
    # M060/S04/T03: the exact-suffix identity route is a graph setting, so the
    # field rollback travels with the graph every resolve call passes through
    # (``--no-exact-suffix-identity-route`` -> ``False`` restores the pre-M060
    # default routing exactly). See config.CrawlConfig.
    graph = PersonGraph(
        exact_suffix_identity_route=config.exact_suffix_identity_route,
        # M064/S03: the source-less mint guard is a graph setting too, so its
        # field rollback travels with the graph every resolve call passes
        # through (``--no-source-less-mint-guard`` -> ``False`` restores the
        # pre-M064 minting exactly). See config.CrawlConfig.
        source_less_mint_guard=config.source_less_mint_guard,
        # M068/S02: the parent-statement identity guard is a graph setting as
        # well, so its field rollback travels with the graph every resolve
        # call passes through (``--no-parent-statement-identity-guard`` ->
        # ``False`` restores the pre-M068 node-id comparison exactly). The
        # pcf loop below is what supplies the row-stated statements. See
        # config.CrawlConfig.
        parent_statement_identity_guard=config.parent_statement_identity_guard,
        # M069/S01: the agreeing-suffix rejoin is a graph setting as well
        # (``--no-agreeing-suffix-rejoin`` -> ``False`` restores the pre-M069
        # routing exactly). The person-fact and parent-child seams below are
        # what pass it document-derived suffixes. See config.CrawlConfig.
        agreeing_suffix_rejoin=config.agreeing_suffix_rejoin,
        # M069/S02: the spouse-generation-consistency withhold guard is a
        # graph setting too, so its field rollback travels with the graph the
        # marriage loop reads (``--no-spouse-generation-conflict`` ->
        # ``False`` restores the pre-M069 recording exactly). See
        # config.CrawlConfig.
        spouse_generation_conflict_guard=config.spouse_generation_conflict_guard,
        # M097/S01 (R188): the ambiguous parent-spouse withhold guard is a
        # graph setting as well, so its field rollback travels with the graph
        # the record-time parent-child/spouse sites read
        # (``--no-ambiguous-parent-spouse-guard`` -> ``False`` restores the
        # pre-M097 linking exactly). See config.CrawlConfig.
        ambiguous_parent_spouse_guard=config.ambiguous_parent_spouse_guard,
        # M097/S02 (R189): the cross-row family grouping guard is a graph
        # setting too, because ``families()`` is where the grouping happens
        # (``--no-cross-row-family-guard`` -> ``False`` restores the pre-M097
        # union of every recorded parent exactly). See config.CrawlConfig.
        cross_row_family_guard=config.cross_row_family_guard,
        # M097/S03 (R190): the atomic per-row fact attribution guard is a
        # graph setting too, so its field rollback travels with the graph the
        # parent-child record-time site reads
        # (``--no-atomic-row-attribution`` -> ``False`` restores the pre-M097
        # linking of the mixed-row shape exactly). See config.CrawlConfig.
        atomic_row_attribution=config.atomic_row_attribution,
        register_variant_dedup=config.register_variant_dedup,
        # M097/S05 (R192): the impossible-fact withholding's field rollback is
        # a graph setting too, because the reconcile passes that withhold the
        # impossible death/birth facts live there
        # (``--no-impossible-fact-withholding`` -> ``False`` restores the
        # pre-M097 behaviour exactly). See config.CrawlConfig.
        impossible_fact_withholding=config.impossible_fact_withholding,
    )
    # M065/S01/T04: the funnel's appended/deduped tally is process-wide, so
    # one run's count starts here and the single summary line at the end of
    # this run reports only this run's writes (never names, never values).
    reset_statement_write_counts()
    variant_table = load_variant_table()

    # D076/D090: consume the review verdicts sidecar belonging to this run's
    # own export base, BEFORE any request is spent -- a pure local read,
    # so a broken/unreadable sidecar fails here and not mid-crawl. Live,
    # full-named, person-kind missing-person recalls become extra terminal
    # direct search subjects at the current --max-tree-search-depth bound
    # (see _recall_search_subjects for the scoping/dedup/skip rules);
    # zero seeds and byte-identical behavior when no matching sidecar exists.
    recall_seeds, seed_stats = _recall_search_subjects(config, variant_table, logger)

    visited_identities: set[tuple[str, str]] = set()
    # M093/S02/T05: the person nodes this run actually spent a search slot on.
    # The post-crawl byproduct pass needs it (a person recorded from a fetched
    # row but never searched is the byproduct class; a person searched before a
    # late re-scope dropped them out of the ring must never be labelled "not
    # searched").  It is a set membership test, not a re-derived proxy.
    searched_person_ids: set[str] = set()
    # M085/S01: canonical identities enqueued as terminal direct search
    # subjects. A terminal subject is searched for its own facts, but the
    # hit is a leaf: process_search_hit must not derive further child
    # subjects from it (otherwise a derived child's own sheet would enqueue
    # its children, breaking the terminal contract). Populated below with
    # recall seeds, explicit search subjects, and every derived child the
    # seam enqueues.
    terminal_subject_identities: set[tuple[str, str]] = set()
    # Full text of every document fetched so far, keyed by URL. Family-
    # sheet extraction is subject-relative -- _family_sheet_candidates
    # only emits from sheets where the *current* subject is the husband,
    # wife, a child or a grandparent -- so one multi-family Koblenz file
    # yields entirely different families depending on who is being
    # searched. A document therefore has to be re-read for every subject
    # whose search turns it up, rather than being consumed by whichever
    # one reaches it first. Holding the text means those re-reads cost no
    # request, no delay and no budget slot.
    if document_texts is None:
        document_texts = {}
    if inherited_document_urls is None:
        inherited_document_urls = set()

    root_person = graph.get_or_create_person(config.given_name, config.surname, variant_table, 0)
    graph.set_generation_root(root_person.id)

    # T02/D099: the held-text recovery pass runs pre-flight, BEFORE any
    # request is spent (discover_form issues the first session.get below).
    # It re-derives missing vital fields for fact-kind recalls whose person
    # is present in the previous export, from already-held full-text
    # documents, with zero live requests -- the root/seed queue seeding
    # happens after, and the crawl loop after that.
    _held_text_recovery(
        config, graph, variant_table, logger, document_texts, inherited_document_urls,
    )

    # S03/D101: presence-avoidant seed gate -- drop person-kind recall seeds
    # already present under an exact identity key in the previous export, so
    # a warm same-base re-run re-pays no search slot for a person it already
    # found.  Cold runs (no previous export) pass through unchanged.  The
    # single combined summary line below reports the measured saving.
    recall_seeds, suppressed = _presence_avoidant_seed_gate(
        config, recall_seeds, variant_table, logger,
    )
    if seed_stats.total_recalls > 0:
        logger.info(
            "Recall seeding: %d live recall(s) in %s -> %d seeded search subject(s) "
            "(%d not re-seeded: already present, %d fact-kind skipped, %d partial-name skipped).",
            seed_stats.total_recalls, seed_stats.sidecar, len(recall_seeds), suppressed,
            seed_stats.fact_kind_count, seed_stats.partial_count,
        )

    def _resolve_person_id(given: str, surname: str) -> str | None:
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        return graph._identity_index.get((key.given, key.surname, None))

    # M093/S02 (SCOPE-01, admission case 2): explicit --search-subject
    # identities are checked pre-flight -- after the root and every recorded
    # person exist and before discover_form issues the first request.  An
    # explicit subject whose person is out of the root-relative scope ring (or
    # not recorded at all) is a run-stopping refusal: loud, not a silent skip
    # and not a search.  ``allow_out_of_scope_subject`` is the documented route
    # for deliberate out-of-scope targeting; it admits exactly those explicit
    # subjects as terminal direct searches and turns the gate state into
    # ``gated-override``.  Recall seeds are admission case 3 (refused and
    # retained by the queue), never pre-flight-refused.
    override_identities: set[tuple[str, str]] = set()
    if not config.blood_eligibility_gate:
        gate_scope = "full"
    else:
        gate_scope = "gated"
        pre_flight_scope = blood_scope_ids(graph, root_person.id)
        for subject_given, subject_surname in config.search_subjects:
            subject_key = person_identity_key(subject_given, subject_surname, variant_table)
            subject_identity = (subject_key.given, subject_key.surname)
            subject_id = _resolve_person_id(subject_given, subject_surname)
            if subject_id is not None and subject_id in pre_flight_scope:
                continue
            if not config.allow_out_of_scope_subject:
                raise EligibilityRefusalError(
                    "Eligibility refusal: an explicit search subject is outside "
                    "the root's blood-affinal scope ring (blood relative, "
                    "affinal spouse, or in-law parent) or is not recorded: "
                    f"'{subject_given} {subject_surname}' "
                    f"(canonical identity: {subject_identity[0]!r} {subject_identity[1]!r}). "
                    "Use --allow-out-of-scope-subject to search this subject as "
                    "a terminal direct subject, or --no-blood-eligibility-gate "
                    "to restore the pre-gate traversal."
                )
            override_identities.add(subject_identity)
            gate_scope = "gated-override"

    form_config = discover_form(session, logger)

    if config.blood_eligibility_gate:
        # A pure, constant-time predicate: the ring is the memoized
        # per-graph-version ``blood_scope_ids`` answer, so the late-discovered
        # ripple of SPEC section 4 re-scopes a retained entry on the next pop
        # with no queue surgery.  ``override_identities`` is the only addition
        # -- the explicit subjects ``allow_out_of_scope_subject`` admitted.
        overrides = frozenset(override_identities)

        def _eligible(given: str, surname: str, person_id: str | None) -> bool:
            key = person_identity_key(given, surname, variant_table)
            if (key.given, key.surname) in overrides:
                return True
            if person_id is None:
                return False
            return person_id in blood_scope_ids(graph, root_person.id)

        queue: SearchQueue = SearchQueue(
            graph, config.search_strategy,
            resolve=_resolve_person_id, eligible=_eligible,
        )
    else:
        # Gate off: no predicate at all, so the queue is the pre-gate queue
        # byte-for-byte (pop order, length and bool semantics unchanged).
        queue: SearchQueue = SearchQueue(
            graph, config.search_strategy, resolve=_resolve_person_id,
        )
    queue.append((config.given_name, config.surname, 0))
    root_key = person_identity_key(config.given_name, config.surname, variant_table)
    root_identity = (root_key.given, root_key.surname)
    for seed_given, seed_surname in recall_seeds:
        # D090: review recalls seed as a terminal direct subject at the max
        # tree-search depth.  The seed is searched for its own facts like the
        # root, but its relatives are recorded at depth+1 and therefore do not
        # pass the ``depth + 1 <= max_tree_search_depth`` enqueue gate in
        # process_search_hit.  The recall's relation/anchor stay review
        # metadata; relationships are built from documents as always
        # (INV-01/INV-03), never fabricated.
        queue.append((seed_given, seed_surname, config.max_tree_search_depth))
        seed_key = person_identity_key(seed_given, seed_surname, variant_table)
        seed_identity = (seed_key.given, seed_key.surname)
        # A seed that duplicates the root must not turn the ROOT into a
        # terminal leaf: the root is the one hit whose derivation the
        # feature exists for.
        if seed_identity != root_identity:
            terminal_subject_identities.add(seed_identity)

    if config.search_subjects:
        # F2 (docs/open_tasks.md section 55): explicit terminal direct
        # subjects.  Added after the recall seeds and deduped against the root
        # and the seeds by canonical identity, so a list that repeats either
        # cannot search it twice.  The terminal contract is the recall seed's:
        # enqueued at max_tree_search_depth, so relatives found by this search
        # land at depth+1 and never pass the enqueue gate.  The
        # presence-avoidant recall gate does not apply -- an explicit subject
        # is an instruction to run that person's own search now, not a claim
        # that they are missing.
        queued_identities = {
            person_identity_key(config.given_name, config.surname, variant_table)
        }
        queued_identities.update(
            person_identity_key(seed_given, seed_surname, variant_table)
            for seed_given, seed_surname in recall_seeds
        )
        explicit_subjects: list[tuple[str, str]] = []
        for subject_given, subject_surname in config.search_subjects:
            key = person_identity_key(subject_given, subject_surname, variant_table)
            if key in queued_identities:
                continue
            queued_identities.add(key)
            explicit_subjects.append((subject_given, subject_surname))
        for subject_given, subject_surname in explicit_subjects:
            queue.append((subject_given, subject_surname, config.max_tree_search_depth))
            subject_key = person_identity_key(subject_given, subject_surname, variant_table)
            terminal_subject_identities.add((subject_key.given, subject_key.surname))
        logger.info(
            "Explicit search subjects: %d queued as terminal direct searches "
            "(%d duplicate(s) skipped).",
            len(explicit_subjects), len(config.search_subjects) - len(explicit_subjects),
        )

    # M093/S02/T06 (SCOPE-04, SPEC section 7): the bounded one-hop affinal
    # ambiguity fallback.  Created after every other seeding path so the
    # scheduler's own admission dedup sees this run's recall seeds and
    # explicit subjects as already-terminal identities.  Only under the gate:
    # it exists to compensate for the gate's same-name blindness, so with the
    # rollback flag set it never runs and the ungated traversal is the
    # pre-gate traversal exactly.  ``None`` under the rollback, so the
    # per-iteration step below is skipped rather than consulting a dead
    # scheduler.
    fallback: _AmbiguityFallbackScheduler | None = None
    if config.blood_eligibility_gate:
        fallback = _AmbiguityFallbackScheduler(
            config=config,
            session=session,
            graph=graph,
            root_id=root_person.id,
            variant_table=variant_table,
            queue=queue,
            terminal_subject_identities=terminal_subject_identities,
            visited_identities=visited_identities,
            logger=logger,
        )

    if state is not None:
        state.session = session
        state.graph = graph
        state.queue = queue
        state.visited = visited_identities
        state.variant_table = variant_table
        state.root_id = root_person.id
        state.root_name = root_person.display_name()
        state.max_tree_search_depth = config.max_tree_search_depth
        state.max_generations = config.max_generations
    logger.info(
        "Starting crawl from %s (tree search depth %d, %d generations up, "
        "%d extra parent-cell hop(s), request budget %d)",
        root_person.display_name(), config.max_tree_search_depth, config.max_generations,
        config.search_discovered_parents, config.max_requests,
    )

    budget_exhausted = False
    # M027/S02 phase-2 flag: flips once the ancestors-first ancestor climb
    # drains and the downward sweep is seeded.  Tracked locally (not read
    # off the graph) so the transition runs exactly once.
    phase2_started = False
    # M072/S02: (display name, pop tier) for every person actually searched,
    # in pop order.  Appended at the one place a search happens (after the
    # visited gate, next to the per-pop log line that used to be the only
    # record), so the persisted artefact and the log can never disagree.
    search_order: list[tuple[str, str]] = []

    while True:
        # M027/S02 phase transition: once the ancestors-first climb has
        # searched every direct ancestor (the ancestor tier is empty) and
        # at least one was collected, re-anchor on the ancestor set and
        # seed the downward sweep.  Only under ancestors-first; direct-
        # first/bfs never collect direct_ancestors, so the guard stays
        # false and their loop is byte-identical.  Runs before the queue-
        # emptiness check so the transition fires even when the climb
        # drained the queue entirely (e.g. max_tree_search_depth=0 left no
        # descendant/collateral entries to carry the loop).
        if (
            not phase2_started
            and config.search_strategy == "ancestors-first"
            and graph.direct_ancestors
            and queue.tier_counts()["ancestor"] == 0
        ):
            graph.activate_phase2()
            seeded, skipped_non_matchable = _seed_phase2_descendants(
                graph, queue, variant_table, visited_identities,
            )
            phase2_started = True
            logger.info(
                "Phase 2 (ancestors-first): seeded %d descendant(s) for the downward "
                "sweep; %d partially-named descendant(s) skipped (D-08: a given-less "
                "key can be neither re-resolved nor searched by name).",
                seeded, skipped_non_matchable,
            )

        # M093/S02/T06 (SCOPE-04, SPEC section 7): the ambiguity fallback is a
        # per-iteration step -- it reads the graph the last search just
        # mutated, so an identity split recorded while processing a hit flags
        # its direct ancestor one iteration later.  Runs before the
        # queue-emptiness check (like the phase-2 transition) so an iteration
        # that drained the queue can still be reseeded, and never once the
        # hard stop is latched.  The trigger scan is version-memoized, so an
        # iteration with no counter change costs one memo lookup.
        if fallback is not None and not budget_exhausted:
            fallback.step()

        if not queue or budget_exhausted:
            break

        entry = (given, surname, depth) = queue.popleft()
        key = person_identity_key(given, surname, variant_table)
        if not _identity_gate_allows(key):
            # M071/S05/T03 defensive mirror of the enqueue gate: the pop is
            # where a bare name would MINT a fresh placeholder Person (a
            # given-less key never resolves against the identity index), so
            # the invariant is enforced here too.  Every enqueue site already
            # refuses such an entry; a line here means a future site forgot
            # its gate, which is why it warns rather than silently dropping.
            # Name-free by design (structured log convention).
            queue.append_tier.pop(entry, None)
            logger.warning(
                "[identity-gate] action=drop reason=non-matchable depth=%d "
                "(a one-part name cannot be re-resolved or searched; no person minted)",
                depth,
            )
            continue
        identity = (key.given, key.surname)
        if identity in visited_identities:
            queue.append_tier.pop(entry, None)
            continue
        visited_identities.add(identity)

        person = graph.get_or_create_person(given, surname, variant_table, depth)
        searched_person_ids.add(person.id)
        # D076 seed provenance: a live review recall named this person,
        # keyed by the filed name the queue was seeded with (same raw
        # tuple). The fact_id is a content digest (INV-05-safe); the recall
        # comment and anchor stay review metadata, never in the note. The
        # root never gets one (its identity is excluded at load); a seed
        # whose identity was already visited (root or an earlier-searched
        # relative) pops into the visited gate above -- no note, no
        # re-search; correct, it was already searched.
        recall_fact_id = recall_seeds.get((given, surname))
        if recall_fact_id is not None:
            graph.merge_person_attrs(
                person.id,
                notes=[
                    "Directly searched: a live review missing-person recall "
                    f"({recall_fact_id}) in this run's output directory named this person.",
                ],
            )
        if state is not None:
            state.current = (given, surname, depth)
        pop_tier = queue.peek_tier(entry)
        # M027/S01 phase-1: record the direct ancestors the ancestors-first
        # climb actually searches, so phase 2 (S02) can re-anchor on the
        # oldest of them.  The root classifies as "self", so it is never
        # collected here; only genuine direct ancestors are.  Gated on the
        # ancestors-first strategy so direct-first/bfs leave the set empty
        # (phase 1 is not performed under those strategies).
        if pop_tier == "ancestor" and config.search_strategy == "ancestors-first":
            graph.direct_ancestors.add(person.id)
        old_tier = queue.append_tier.pop(entry, pop_tier)
        if old_tier != pop_tier and (
            ("ancestor" == pop_tier and old_tier in ("descendant", "collateral", "unconnected"))
            or ("descendant" == pop_tier and old_tier in ("collateral", "unconnected"))
        ):
            logger.info(
                "[depth %d] Re-promoted %s: %s -> %s",
                depth, person.display_name(), old_tier, pop_tier,
            )
        logger.info("[depth %d] Searching for %s (tier: %s)", depth, person.display_name(), pop_tier)
        search_order.append((person.display_name(), pop_tier))

        search_args = (session, form_config, given, surname, logger, config.village_filter,
                       config.max_hits_per_category, state)
        try:
            hits: list[SearchHit] = search_all_categories(*search_args)
        except RequestBudgetExceeded:
            # Finish this person's own search rather than leaving them
            # partially searched: allow the rest of *their* requests
            # through (categories already tried are free cache hits on
            # retry), then stop before starting anyone new.
            logger.warning(
                "[depth %d] Request budget exhausted while searching for %s; finishing this person's "
                "search before stopping.", depth, person.display_name(),
            )
            session.allow_over_budget = True
            budget_exhausted = True
            hits = search_all_categories(*search_args)

        docs_fetched_for_person = 0
        for hit_index, hit in enumerate(hits, start=1):
            if state is not None:
                state.phase = Phase("reading", hit_index, len(hits))

            text = hit.snippet
            got_full_text = False
            if config.fetch_full_documents and hit.document_url:
                doc_text = document_texts.get(hit.document_url)
                # Only a document nobody has fetched yet costs anything,
                # so only that case counts against the per-person cap.
                if doc_text is None and docs_fetched_for_person < config.max_docs_per_person:
                    # Provenance (R013): both fetch attempts below -- the
                    # normal call and the over-budget retry -- belong to
                    # this one hit's request window, so the document's
                    # cache entry records the search that surfaced it.
                    # The document_texts re-read path above issues no
                    # request and needs no context.
                    try:
                        session.search_context = {
                            "search_name": hit.search_name, "search_category": hit.category,
                        }
                        try:
                            doc_text = fetch_document(session, hit.document_url, logger)
                        except RequestBudgetExceeded:
                            logger.warning(
                                "[depth %d] Request budget exhausted while fetching documents for %s; finishing "
                                "this person's remaining documents before stopping.", depth, person.display_name(),
                            )
                            session.allow_over_budget = True
                            budget_exhausted = True
                            doc_text = fetch_document(session, hit.document_url, logger)
                    finally:
                        session.search_context = None
                    docs_fetched_for_person += 1
                    if doc_text:
                        document_texts[hit.document_url] = doc_text
                if doc_text:
                    text = doc_text
                    got_full_text = True

            # R036: when this hit's processed text stayed the snippet
            # (fetching off, the fetch returned nothing, or the per-person
            # document cap was reached), record the snippet so the review
            # export can serve the text the facts were actually derived
            # from. First processed snippet wins (setdefault); a fetched
            # full text always supersedes it at export time. An empty
            # snippet held no text at all, so it is not recorded -- a
            # cited URL with nothing held stays an honest kind=absent
            # entry, and an empty document_url is not a URL (no document
            # to record).
            if snippet_texts is not None and not got_full_text and hit.document_url and hit.snippet:
                snippet_texts.setdefault(hit.document_url, hit.snippet)

            process_search_hit(
                graph, person, given, surname, text, hit.document_url, depth,
                config, variant_table, logger, queue=queue,
                visited_identities=visited_identities,
                terminal_subject_identities=terminal_subject_identities,
                # M078/S02: a hit whose processed text stayed the snippet
                # (fetching off, the fetch returned nothing, or the
                # per-person document cap was reached) may contribute the
                # person's name but no relationship edge -- a snippet has
                # no header/PROSE shape for the D053 gates to key on.
                snippet_only=not got_full_text,
            )

        if budget_exhausted:
            break
        if session.request_count >= config.max_requests:
            logger.warning("Request budget reached (%d); ending crawl with partial results.", config.max_requests)
            break

        # M088/S01 (FR-03): a searched person whose recorded surnames carry
        # a non-primary alternate (a geb./verh. maiden or married name) is
        # searched again under that alternate. This seam sits after the two
        # budget-break checks above, so an alternate is never enqueued once
        # the crawl is going to stop anyway. The derivation reads the SAME
        # ``person`` the hit loop just mutated (self-alias surnames are
        # merged in place inside process_search_hit), so ``surnames`` is
        # complete here. Each alternate is enqueued at max_tree_search_depth
        # exactly like an explicit --search-subject or recall seed: its own
        # relatives are recorded at depth+1 and never pass the enqueue gate
        # (the M085 terminal-subject contract), and the identity joins the
        # run-scoped terminal set so the child-subject seam cannot extend it
        # further. No depth guard: this is the subject's own name, not a
        # relative, so it fires at max_tree_search_depth == 0 too.
        if config.alternate_surname_search:
            alternate_subjects = derive_alternate_surname_subjects(
                person, variant_table,
            )
            queued_alternates = 0
            skipped_alternates = 0
            for alt_given, alt_surname in alternate_subjects:
                alt_key = person_identity_key(alt_given, alt_surname, variant_table)
                alt_identity = (alt_key.given, alt_key.surname)
                if (
                    alt_identity in visited_identities
                    or alt_identity in terminal_subject_identities
                ):
                    # Already searched (the reverse-direction dedup: a
                    # crawl seeded from the other surname has already run
                    # this identity) or already queued as a terminal
                    # subject.
                    skipped_alternates += 1
                    continue
                queue.append(
                    (alt_given, alt_surname, config.max_tree_search_depth)
                )
                terminal_subject_identities.add(alt_identity)
                queued_alternates += 1
            if alternate_subjects:
                # Mirror of M085's "Derived child search subjects" line:
                # counts only -- never a name, surname value or document
                # text (INV-05).
                logger.info(
                    "Alternate surname search subjects: %d queued as terminal "
                    "direct searches (%d skipped: already searched or duplicate).",
                    queued_alternates, skipped_alternates,
                )

    logger.info(
        "Crawl finished: %d people, %d relationships, %d requests used (%d served from cache).",
        len(list(graph.people())),
        len(list(graph.relationships())),
        session.request_count,
        session.cache_hit_count,
    )

    # M055/S05/T02: fold the review gate's ACCEPTED candidates into the graph
    # before the post-crawl passes run, so a reviewed relationship is
    # reconciled, split and exported exactly like one the document path
    # emitted.  ``candidate_store`` is None for every caller that has not
    # wired a store (no store means byte-identical behaviour); when given,
    # only accepted rows are applied and each still passes the same identity,
    # sanity and structural gates.  A crawl re-run re-records the same stable
    # candidate ids, so the pass reports ``already-applied`` and adds nothing.
    if candidate_store is not None:
        application = apply_accepted_candidates(
            graph, candidate_store, variant_table, logger,
        )
        counts = application.counts()
        logger.info(
            "Review candidates applied: %d applied, %d already recorded, "
            "%d withheld by a gate, %d skipped (not accepted).",
            counts[CANDIDATE_APPLY_APPLIED],
            counts[CANDIDATE_APPLY_ALREADY_APPLIED],
            counts[CANDIDATE_APPLY_WITHHELD],
            counts[CANDIDATE_APPLY_SKIPPED],
        )

    # M035/S02: post-crawl fused-spouse pass. Run only after the crawl
    # is complete so the split sees every spouse edge and can never
    # leave a half-processed person (INV-04's soft budget already
    # finished each person). Pure post-processing: no request budget,
    # no cache, no queue mutation. M075/S01 adds the re-attribution of a
    # foreign spouse cluster to a same-named descendant inside the pass;
    # the call signature is unchanged because the same-name comparison is
    # exact normalized-name equality there (the strictest INV-02 reading).
    splits = graph.split_fused_spouses()
    # M050/S05 T03: post-crawl family consistency and event linking. The
    # crawl resolves documents in isolation, so the last document can leave
    # a family split across same-named identities in a state the per-document
    # gates could not see (the Neu Arcis Peter family: the son's children on
    # the grandfather, the father's death on the son, duplicate identities,
    # a birth and death record on two child nodes). This pass runs after all
    # facts are in and before export, using only the graph's existing
    # comparisons; its DEBUG ledger lines are the single observability
    # surface for every reassign/merge/withhold decision. M060/S06/T04: the
    # death-before-family reattachment sub-pass travels with the call
    # (``--no-death-before-family-reattach`` -> False restores the pre-M060/
    # S06 shape exactly: withhold, never move). See config.CrawlConfig.
    # M061/S04: the concurrent-union father split travels the same way
    # (``--no-concurrent-union-father-split`` -> False skips the split, so no
    # father is minted and the fused father keeps both unions).
    # M057/S03: the cross-document family-row merge travels the same way
    # (``--no-cross-document-row-merge`` -> False skips the merge, so both
    # transcriptions stay separate nodes exactly as the crawl resolved them).
    # M068/S03: the residual same-statement merge and the day-level birth
    # tolerance travel the same way (``--no-residual-same-statement-merge``
    # -> False restores the node-id parent-set refusal exactly;
    # ``--no-day-level-birth-tolerance`` -> False restores the
    # year+month+day comparison exactly).
    # M076/S01: the missing-parent re-derivation travels the same way
    # (``--no-parent-edge-rederivation`` -> False leaves the empty parent cell
    # exactly as the crawl resolved it).
    # M076/S02: the shifted-parent-cell re-attribution travels the same way
    # (``--no-parent-cell-reattribution`` -> False keeps whichever cell role
    # the crawl recorded first).
    consistency_changes = graph.reconcile_family_consistency(
        variant_table,
        logger,
        reattach_death_before_family=config.reattach_death_before_family,
        split_concurrent_union_fathers=config.split_concurrent_union_fathers,
        merge_cross_document_rows=config.merge_cross_document_rows,
        rederive_missing_parent_edges=config.rederive_missing_parent_edges,
        reattribute_shifted_parent_cells=config.reattribute_shifted_parent_cells,
        same_content_duplicate_merge=config.same_content_duplicate_merge,
        residual_same_statement_merge=config.residual_same_statement_merge,
        day_level_birth_tolerance=config.day_level_birth_tolerance,
    )
    if consistency_changes:
        logger.info(
            "Family-consistency pass: %d correction(s) (see [family-consistency] ledger).",
            len(consistency_changes),
        )

    # M069/S04: post-crawl spouse-generation re-check over the finished graph
    # (the record-time guard cannot see a parent edge that pair-specific
    # identity routing finalizes later). One name-free [spouse-generation]
    # ledger line per withheld phantom, INV-03 notes on the three records,
    # every person node kept; --no-spouse-generation-conflict rolls it back.
    _withhold_post_crawl_spouse_generation_collisions(graph, logger)
    # M073/S02: the flagged count comes back from the pass itself, so the
    # multi-spouse question is answered once instead of in a second
    # person-by-person walk here.
    flagged = graph.flag_multiple_spouses()
    logger.info(
        "Fused-spouse split: %d identity(ies) split, %d flagged for review",
        splits,
        flagged,
    )

    # M063/S02 (finding 2): post-crawl surname-harvest guard. Run after
    # reconcile_family_consistency so every spouse edge is final -- a recorded
    # marriage partner's surname is part of the legitimate set. The pass is
    # display-only (the surname set is neither the identity key nor part of
    # lineage reachability) and never drops a person. ``--no-surname-harvest-
    # guard`` -> False skips it entirely, restoring today's full harvest.
    if config.surname_harvest_guard:
        removed_surnames = graph.withhold_surname_harvest(variant_table)
        if removed_surnames:
            logger.debug(
                "[surname-harvest] action=withhold removed=%d",
                removed_surnames,
            )

    # A columnar register row that named the visited subject as ONE parent
    # cell also names the child's other parent. Complete that half of the
    # row's parent pair on the finished graph, so the export does not render
    # one family as a childless couple FAM beside a single-parent FAM. It
    # runs here, after every graph-mutating pass and before the kinship
    # classification and exports: adding the edge during the walk would
    # change lineage and therefore WHICH people the crawl searches. The
    # completion itself re-asks the duplicate predicate over the children it
    # just completed (M094/S02: the death-register child identity states the
    # father alone until this edge lands, so the birth-only identity beside it
    # only becomes evidence-equal now), honouring the same field rollbacks.
    completed_parent_pairs = _complete_register_parent_pairs(
        graph, variant_table, logger,
        residual_same_statement_merge=config.residual_same_statement_merge,
        day_level_birth_tolerance=config.day_level_birth_tolerance,
        same_content_duplicate_merge=config.same_content_duplicate_merge,
    )
    if completed_parent_pairs:
        logger.info(
            "Register parent-pair completion: %d parent-child edge(s) added.",
            completed_parent_pairs,
        )

    # M093/S02/T05 (SCOPE-03): post-crawl byproduct recording, after every
    # graph-mutating pass (reconcile_family_consistency, the spouse/surname
    # passes, the register parent-pair completion) and before the read-only
    # census/artefacts and the exports.  A person the fetched documents named
    # but the gate never searched keeps the node and row facts the extraction
    # path already gave them and gains exactly one explanatory note; the pass
    # receives no queue, so "never a search slot" is structural rather than
    # disciplinary.  Skipped entirely under the rollback: with no eligibility
    # scope in force an unsearched person must not be labelled as excluded, and
    # the ungated export stays byte-identical to the pre-gate one.  The ring it
    # reads is the final per-version memo answer, so a late-discovered blood
    # relative who re-scoped a pending entry is judged by the ring the run
    # finished with, not the one it started with.
    byproduct_notes = 0
    if config.blood_eligibility_gate:
        byproduct_notes = record_out_of_scope_byproducts(
            graph, root_person.id, searched_person_ids, logger,
        )

    # M043/S01: read-only kinship census of the finished graph. Diagnostic
    # only -- it mutates nothing and can never fail the crawl (the helper
    # catches and logs). Counts always; the per-person detail is opt-in
    # because it carries names.
    census = _log_kinship_census(
        graph, root_person.id, root_person.display_name(), logger,
        detail=config.kinship_detail,
    )

    # M043/S02: persist the classification next to the other exports so the
    # operator can open it in a spreadsheet (CSV, every person) or Graphviz
    # (DOT, blood + affinal only -- see write_kinship_dot's membership rule).
    # Same failure contract as the census: a write error is one WARNING and
    # never fails the crawl, and the graph it returns is unchanged. Opt-out
    # because the files carry names (personal data, INV-05). The census map
    # is reused so a failed classification warns once, not twice.
    if not config.kinship_graph:
        logger.info(
            "Kinship graph files suppressed (--no-kinship-graph)."
        )
    elif census is None:
        logger.info(
            "Kinship graph files skipped: the kinship classification census failed."
        )
    else:
        try:
            kinship_csv_path = config.output_dir / f"{config.export_base_name}_kinship.csv"
            kinship_dot_path = config.output_dir / f"{config.export_base_name}_kinship.dot"
            write_kinship_csv(graph, census, kinship_csv_path, root_person.id)
            write_kinship_dot(graph, census, kinship_dot_path, root_person.id)
            dot_nodes = kinship_dot_member_ids(census, root_person.id)
            # The DOT is a spokes-only star centred on the origin, so its
            # edge count is one per non-origin node -- not a relationship
            # count over the graph.
            dot_edges = max(len(dot_nodes) - 1, 0)
            logger.info(
                "Wrote kinship graph: %s (%d people), %s (%d nodes, %d edges)",
                kinship_csv_path, len(list(graph.people())),
                kinship_dot_path, len(dot_nodes), dot_edges,
            )
        except Exception as exc:  # noqa: BLE001 -- diagnostic artefact only, never fatal
            logger.warning(
                "Kinship graph files failed (%s: %s); continuing without them.",
                type(exc).__name__, exc,
            )

    # M072/S02: persist this run's tier histogram next to the other post-run
    # artefacts.  Before M072 the only record of tier ordering was the
    # per-pop "[depth N] Searching for ... (tier: ...)" log stream, which the
    # search-order comparison had to hand-parse; this file is the durable
    # metric it reads instead (and a per-run number no log rotation can
    # lose).  Counts only -- no person, no name, no value -- so it is
    # INV-05-safe to leave on for every run.  Same failure contract as the
    # kinship graph: a write error is one WARNING and never fails the crawl.
    try:
        histogram_path = (
            config.output_dir / f"{config.export_base_name}{TIER_HISTOGRAM_SUFFIX}"
        )
        histogram = write_tier_histogram(
            graph, histogram_path,
            strategy=config.search_strategy,
            search_order=search_order,
        )
        logger.info(
            "Wrote tier histogram: %s (searched %d: %s; graph %d people: %s)",
            histogram_path,
            histogram["searched"],
            ", ".join(
                f"{tier}={count}"
                for tier, count in histogram["search_tiers"].items() if count
            ) or "none",
            histogram["graph_people"],
            ", ".join(
                f"{tier}={count}"
                for tier, count in histogram["graph_tiers"].items() if count
            ) or "none",
        )
    except Exception as exc:  # noqa: BLE001 -- diagnostic artefact only, never fatal
        logger.warning(
            "Tier histogram failed (%s: %s); continuing without it.",
            type(exc).__name__, exc,
        )

    # M089/S01: persist the per-category search outcomes next to the tier
    # histogram.  Before this, a category that yielded nothing was only
    # visible by hand-parsing the per-order WARNING/INFO stream, and a
    # category whose orders all died on request errors was indistinguishable
    # from a genuinely empty one.  Name-bearing artefact (see write_search_outcomes); a write error is one WARNING and never fails the crawl.
    try:
        outcomes_path = (
            config.output_dir / f"{config.export_base_name}{SEARCH_OUTCOMES_SUFFIX}"
        )
        outcomes = write_search_outcomes(session.search_outcomes, outcomes_path)
        records = outcomes["categories"]
        by_outcome = {"kept": 0, "empty": 0, "error": 0}
        for record in records:
            by_outcome[record["outcome"]] = by_outcome.get(record["outcome"], 0) + 1
        logger.info(
            "Wrote search outcomes: %s (%d category searches: %d kept, %d empty, %d error)",
            outcomes_path,
            len(records),
            by_outcome["kept"],
            by_outcome["empty"],
            by_outcome["error"],
        )
    except Exception as exc:  # noqa: BLE001 -- diagnostic artefact only, never fatal
        logger.warning(
            "Search outcomes failed (%s: %s); continuing without them.",
            type(exc).__name__, exc,
        )

    # M089/S02: persist the per-document fetch outcomes next to the tier
    # histogram and the search outcomes.  Before this, a failed document
    # fetch was only a "Failed to fetch document" WARNING line, which is
    # indistinguishable from a document that was never linked.  Counts only
    # -- document URL, an outcome enum and (on failure) an exception type
    # name, never a person, a row or an exception message -- so it is
    # INV-05-safe to leave on for every run.  Same failure contract as the
    # other diagnostics: a write error is one WARNING and never fails the
    # crawl.
    try:
        fetch_outcomes_path = (
            config.output_dir / f"{config.export_base_name}{FETCH_OUTCOMES_SUFFIX}"
        )
        fetch_outcomes = write_fetch_outcomes(
            session.fetch_outcomes, fetch_outcomes_path
        )
        fetches = fetch_outcomes["fetches"]
        ok_count = sum(1 for record in fetches if record["outcome"] == "ok")
        failed_count = sum(1 for record in fetches if record["outcome"] == "failed")
        logger.info(
            "Wrote fetch outcomes: %s (%d fetches: %d ok, %d failed)",
            fetch_outcomes_path,
            len(fetches),
            ok_count,
            failed_count,
        )
    except Exception as exc:  # noqa: BLE001 -- diagnostic artefact only, never fatal
        logger.warning(
            "Fetch outcomes failed (%s: %s); continuing without them.",
            type(exc).__name__, exc,
        )
    # M089/S03: persist the run's terminal counts next to the tier histogram,
    # the search outcomes and the fetch outcomes.  Every count is already
    # available at this late post-crawl-pass point -- the finished graph's
    # people/relationships (built after every graph-mutating pass, so they
    # match the terminal "Crawl finished:" line), the session's request and
    # cache-hit counters, the configured budget and this run's per-category
    # search outcome records.  Counts only -- integers under a single fixed
    # key order, never a person, a value or row text -- so it is INV-05-safe
    # to leave on for every run.  Same failure contract as the other
    # diagnostics: a write error is one WARNING and never fails the crawl.
    try:
        run_summary_path = (
            config.output_dir / f"{config.export_base_name}{RUN_SUMMARY_SUFFIX}"
        )
        run_summary = write_run_summary(
            {
                "people": len(list(graph.people())),
                "relationships": len(list(graph.relationships())),
                "requests": session.request_count,
                "cache_served": session.cache_hit_count,
                "budget": config.max_requests,
                "categories": len(session.search_outcomes),
            },
            run_summary_path,
        )
        logger.info(
            "Wrote run summary: %s (%d people, %d relationships, %d requests, "
            "%d cache-served, budget %d, %d categories)",
            run_summary_path,
            run_summary["people"],
            run_summary["relationships"],
            run_summary["requests"],
            run_summary["cache_served"],
            run_summary["budget"],
            run_summary["categories"],
        )
    except Exception as exc:  # noqa: BLE001 -- diagnostic artefact only, never fatal
        logger.warning(
            "Run summary failed (%s: %s); continuing without it.",
            type(exc).__name__, exc,
        )

    # M093/S02: persist the counts-only blood-scope gate record beside the
    # other terminal artefacts -- for gated AND ungated runs, because it
    # describes the run rather than the policy.  The four ring counts come from
    # the same memoized ``blood_scope_counts`` answer the gate's
    # ``blood_scope_ids`` reads, so the artefact and the gate cannot disagree;
    # ``excluded_candidates`` is the queue's refused-name accumulator at loop
    # exit and is never subtracted from ``total`` (a refused name can still be
    # admitted by the section-4 ripple).  ``byproduct_notes`` is the byproduct
    # pass's own returned count and ``fallback_searches`` the ambiguity
    # scheduler's SERVED-admission count -- admissions whose search actually
    # ran, so an abandoned (un-servable) admission never reports a search
    # it did not spend (0 under the rollback, where the scheduler never
    # runs); ``fallback_cap`` is the configured bound.  Counts plus one enum
    # only (INV-05).  Same failure contract as the run summary: one WARNING,
    # never a failed crawl.
    # A crawl that exits through ``__bool__`` (an all-refused tail) or a
    # budget break never pops again, so the loop exit records every still-
    # pending refusal once (review required change 5): the artefact stops
    # depending on how deep the last serving walk reached.
    queue.record_pending_refusals()
    try:
        scope_path = (
            config.output_dir / f"{config.export_base_name}{SCOPE_SUMMARY_SUFFIX}"
        )
        ring_blood, ring_affinal, ring_in_law, ring_total = blood_scope_counts(
            graph, root_person.id,
        )
        fallback_searches = fallback.served if fallback is not None else 0
        scope_summary = write_scope_summary(
            {
                "gate_scope": gate_scope,
                "blood": ring_blood,
                "affinal": ring_affinal,
                "in_law_parents": ring_in_law,
                "total": ring_total,
                "excluded_candidates": len(queue.excluded_names),
                "byproduct_notes": byproduct_notes,
                "fallback_searches": fallback_searches,
                "fallback_cap": config.ambiguity_fallback_max_requests,
            },
            scope_path,
        )
        logger.info(
            "Wrote scope summary: %s (gate_scope %s, %d blood + %d affinal + "
            "%d in-law = %d in scope, %d excluded candidate name(s), %d "
            "byproduct note(s), %d fallback search(es), fallback cap %d)",
            scope_path,
            scope_summary["gate_scope"],
            scope_summary["blood"],
            scope_summary["affinal"],
            scope_summary["in_law_parents"],
            scope_summary["total"],
            scope_summary["excluded_candidates"],
            scope_summary["byproduct_notes"],
            scope_summary["fallback_searches"],
            scope_summary["fallback_cap"],
        )
    except Exception as exc:  # noqa: BLE001 -- diagnostic artefact only, never fatal
        logger.warning(
            "Scope summary failed (%s: %s); continuing without it.",
            type(exc).__name__, exc,
        )

    # M065/S01/T04: one DEBUG line per run (per process) closing the funnel's
    # tally -- how many claims this run added versus how many write attempts
    # deduped onto a claim already recorded.  Counts only: no person, no
    # field, no value (INV-05 review discipline), so it is safe to leave on
    # at any verbosity and cheap enough to always emit.
    appended, deduped = statement_write_counts()
    logger.debug(
        "[statements] action=summary appended=%d deduped=%d",
        appended,
        deduped,
    )
    return graph
