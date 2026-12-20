"""Register-row and family-block interpretation for the crawl (REG-FM rows)."""

from __future__ import annotations

import logging

from . import sanity
from .extraction import ParentChildFact, split_full_name
from .graph import PersonGraph
from .models import Evidence, Person, Relationship
from .normalization import VariantTable, normalize_display_casing, person_identity_key
from .crawl_identity import (
    _recorded_agreeing_spouse,
)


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
