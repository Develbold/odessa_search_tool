"""Deterministic serialization of extraction output.

Proving a refactor left extraction behaviour unchanged requires comparing
two runs byte-for-byte -- which means the serialized form can carry
nothing that varies between two runs over the same inputs: no dict
iteration order, no float formatting drift, nothing time- or
path-dependent. ``sort_keys=True`` is the same determinism convention
``http_client._cache_key`` already uses for its cache-key payloads.
Shared by the golden regression test here and the before/after comparison
harness in plan 01-02, so the two never drift into serializing extraction
output two different ways.
"""

from __future__ import annotations

import json
from dataclasses import asdict

from odessa_tool.extraction import extract_relatives


def snapshot_extraction(
    document_text: str, subject_given: str, subject_surname: str, document_url: str
) -> str:
    """Run extraction and return a deterministic, byte-comparable
    serialization of the result.

    ``PersonFact.death_context`` (M045/S01) is an additive optional field:
    omitted from the serialized form while it is None, so every pre-M045
    golden entry keeps its exact bytes (the field carries no behaviour
    until a document states a war death) and the key appears only when a
    remark was actually recognized.

    ``RelationCandidate.identity_suffix``/``identity_source`` (M050/S03)
    are additive optional fields on the same contract: omitted while None,
    so a sheet/prose candidate's golden bytes stay stable and the keys
    appear only when a register row actually carries an explicit endpoint
    identity.  ``parent_match_mode``/``co_parent_name`` (M050/S04) follow
    it: only register parent-cell couples carry them, so every pre-S04
    candidate's bytes are unchanged.

    ``PersonFact.row_name_is_fact_subject`` (M060/S02) is crawl ROUTING
    metadata -- whether the row's own name cell or a parent cell named the
    fact's person -- so it is always dropped from the snapshot for the same
    reason: the byte-stable extraction contract does not carry routing
    bookkeeping.

    ``ParentChildFact.parent_sex``/``parent_cell_origin`` (M050/S04 T04)
    are crawl ROUTING metadata -- which labelled column/row named the
    parent and which document class it came from. They are never an
    extraction fact and never reach an export, so they are always dropped
    from the snapshot: they must not churn the byte-stable extraction
    contract the two original fixture entries are pinned on.

    ``PersonFact.emigration_destination`` (M062/S01) is an additive
    optional field on the same contract as ``death_context``: omitted while
    None, so every pre-M062 golden entry keeps its exact bytes and the key
    appears only when a children-row migration remark was recognized.
    ``PersonFact.emigration_year`` (the dated fragment "m. <name>, 1910 to
    <destination>") follows the same additive-optional contract: omitted
    while None, so the whole-cell "to Canada" shape and every pre-year
    golden entry keep their exact bytes.

    ``PersonFact.identity_anchor`` and ``ParentChildFact``'s
    ``parent_explicit_parts``/``child_explicit_parts``/
    ``parent_identity_anchor``/``child_identity_anchor`` are crawl ROUTING
    metadata (docs/open_tasks.md section 12's name-independent source-row
    anchor and the explicit parts it identifies a partially-named side by).
    They never reach an export, so -- exactly like
    ``parent_sex``/``parent_cell_origin`` above -- they are always dropped
    from the snapshot: they must not churn the byte-stable extraction
    contract the two original fixture entries are pinned on.

    ``ExtractionResult.child_terminal_subjects`` (M085/S01) is the same
    kind of crawl ROUTING metadata: the (given, derived family surname)
    pairs the crawl enqueues as terminal search subjects. They never reach
    an export, so the collection is always dropped from the snapshot; the
    byte-stable extraction contract stays exactly the exported facts it
    has always pinned.

    ``PersonFact.origin_birth_place`` (M094/S01 T01) is the death
    register's stated origin ("Poland") read from its Birthplace/Born
    column -- an additive optional field on the ``death_context``
    contract: omitted while None, so every pre-T01 golden entry keeps its
    exact bytes and the key appears only on a death row that actually
    states an origin.
    """
    result = extract_relatives(document_text, subject_given, subject_surname, document_url)
    payload = asdict(result)
    # M085/S01: derived child search subjects are crawl routing metadata,
    # never an extraction/export fact -- dropped unconditionally so no
    # pre-M085 golden entry churns.
    payload.pop("child_terminal_subjects", None)
    for fact in payload.get("person_facts", []):
        if fact.get("death_context") is None:
            fact.pop("death_context", None)
        # M062/S01: an additive optional field on the same contract -- a
        # pre-M062 document states no emigration, so its bytes stay stable.
        if fact.get("emigration_destination") is None:
            fact.pop("emigration_destination", None)
        # The year of a dated emigration fragment is additive too: omitted
        # while None (the whole-cell "to Canada" shape states no year), so
        # every pre-year golden entry keeps its exact bytes.
        if fact.get("emigration_year") is None:
            fact.pop("emigration_year", None)
        # M094/S01 T01: the death register's stated origin is additive too:
        # omitted while None, so every pre-T01 golden entry keeps its exact
        # bytes and the key appears only on a death row that states one.
        if fact.get("origin_birth_place") is None:
            fact.pop("origin_birth_place", None)
        # M060/S02: ``row_name_is_fact_subject`` is crawl ROUTING metadata
        # (which cell of the row named this fact's person), not an
        # extraction fact: it never reaches an export and must not churn
        # the byte-stable extraction contract, exactly like
        # ``ParentChildFact.parent_sex``/``parent_cell_origin`` below.
        fact.pop("row_name_is_fact_subject", None)
        # M094 review: ``bare_death_row`` is crawl ROUTING metadata (which
        # facts are the bare name+death rows the death-attribution guard
        # exists for), not an extraction fact -- dropped so the byte-stable
        # contract is unchanged.
        fact.pop("bare_death_row", None)
        # Section 12: the partially-named row's source anchor is routing
        # metadata (which source row identified this person), never an
        # extraction fact.
        fact.pop("identity_anchor", None)
    for fact in payload.get("parent_child_facts", []):
        fact.pop("parent_sex", None)
        fact.pop("parent_cell_origin", None)
        # Section 12: the partial side's explicit parts and name-independent
        # row anchor are routing metadata, on the same contract.
        for field_name in (
            "parent_explicit_parts", "child_explicit_parts",
            "parent_identity_anchor", "child_identity_anchor",
        ):
            fact.pop(field_name, None)
        # Each side's own row is an additive optional field on the
        # ``death_context`` contract: omitted while empty, so every record
        # whose snippet is already the row (a register row, a
        # non-Bessarabian record line) keeps its exact bytes and the key
        # appears only on a fact that carries an isolated row.
        for field_name in ("parent_evidence_text", "child_evidence_text"):
            if not fact.get(field_name):
                fact.pop(field_name, None)
    for fact in payload.get("sibling_facts", []):
        # Each sibling's own row follows the same additive optional
        # contract: omitted while empty, so a fact whose snippet is already
        # the row keeps its exact bytes.
        for field_name in ("sibling_a_evidence_text", "sibling_b_evidence_text"):
            if not fact.get(field_name):
                fact.pop(field_name, None)
    for candidate in payload.get("relatives", []):
        # The relative's own row follows the same additive optional
        # contract: omitted while empty, so every candidate whose snippet
        # already states its data keeps its exact bytes.
        for field_name in (
            "identity_suffix", "identity_source",
            "parent_match_mode", "co_parent_name",
        ):
            if candidate.get(field_name) is None:
                candidate.pop(field_name, None)
        if not candidate.get("birth_evidence_text"):
            candidate.pop("birth_evidence_text", None)
        # M070/S04: ``alternate_names`` and ``reconciliation_only`` are
        # additive optional fields on the established contract -- a
        # children-row marriage remark states its extra spellings and its
        # reconcile-only routing, every other candidate carries the empty
        # defaults. They are omitted while empty/False, so every pre-S04
        # golden entry keeps its exact bytes and the keys appear only on the
        # remark candidate that actually carries them.
        if not candidate.get("alternate_names"):
            candidate.pop("alternate_names", None)
        if not candidate.get("reconciliation_only"):
            candidate.pop("reconciliation_only", None)
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)
