"""M005/T001: the ``name``/``name_surname`` statement kinds.

The flat fact contract gains exactly two entries, appended after the eight
vital kinds: ``name`` (the stated given-name text) and ``name_surname``
(the stated full "given surname" text).  Both mint through the one
:class:`FactStatement` funnel -- content-derived stable ids, dedup on
``(field, value, document_url)``, per-statement :class:`FactSource`
evidence -- and the candidates a family-sheet row produces carry the
row-isolated citation (PR #38's ``birth_evidence_text`` pattern).

E1 is held out here: names compare by NFC code points, case-sensitive,
and identity stays an opaque stable id that a name's encoding never
changes.  Every name/place below is a synthetic fixture of the same shape
(INV-05).
"""

from __future__ import annotations

import hashlib
import re

from odessa_tool.graph import build_relationship
from odessa_tool.models import (
    STATEMENT_FIELDS,
    FactSource,
    Person,
    RelationCandidate,
)
from odessa_tool.person_identity import stable_person_id

_DOC = "https://example.invalid/family_sheet.txt"
_OTHER_DOC = "https://example.invalid/family_sheet_2.txt"

_HUSBAND_ROW = (
    "husband:   Tannberg       Gottlieb          15 Dec 1904 Friedenstal"
)
_WIFE_ROW = "wife:      Steinmark        Lydia             20 Oct 1904 Neu Arzis"
_FAMILY_SHEET = (
    _HUSBAND_ROW + "\n"
    + _WIFE_ROW + "\n"
    + "children:                  Otto              16 Aug 1926 Friedenstal\n"
)

_VITAL_FIELDS = (
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
    "sex",
    "death_context",
    "emigration_destination",
    "emigration_year",
)


def _claim_id(field_name: str, value: str, document_url: str) -> str:
    payload = "\x1f".join((field_name, value, document_url))
    return "F" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _spouse_candidate(
    *,
    raw_name: str = "Gottlieb Tannberg",
    birth_evidence_text: str = _HUSBAND_ROW,
    evidence_snippet: str = _FAMILY_SHEET,
    document_url: str = _DOC,
) -> RelationCandidate:
    return RelationCandidate(
        raw_name=raw_name,
        relation_type="spouse",
        role="subject-is-spouse",
        confidence=0.85,
        pattern_name="family_sheet_spouse",
        evidence_snippet=evidence_snippet,
        document_url=document_url,
        birth_year="1904",
        birth_place="Friedenstal",
        birth_evidence_text=birth_evidence_text,
    )


def _couple() -> tuple[Person, Person]:
    return (
        Person("P1", "Lydia", "Steinmark"),
        Person("P2", "Gottlieb", "Tannberg"),
    )


# ----------------------------------------------------------------------
# contract: the two appended kinds
# ----------------------------------------------------------------------

def test_statement_fields_appends_name_kinds_after_the_eight_vital_kinds():
    assert STATEMENT_FIELDS[:-2] == _VITAL_FIELDS
    assert STATEMENT_FIELDS[-2:] == ("name", "name_surname")


def test_name_statement_mints_the_content_id_and_dedups_on_the_claim():
    person = Person("P2", "Gottlieb", "Tannberg")
    evidence = (FactSource(_DOC, _HUSBAND_ROW),)

    first = person._append_statement(
        "name", "Gottlieb", document_url=_DOC, evidence=evidence,
    )
    assert first.stable_id == _claim_id("name", "Gottlieb", _DOC)

    # The same (field, value, document) claim is the same claim, whatever
    # document discovered it again.
    again = person._append_statement(
        "name", "Gottlieb", document_url=_DOC, evidence=evidence,
    )
    assert again is first
    assert len(person.statements_for("name")) == 1

    # A second document restating the value is a new statement.
    second_doc = person._append_statement(
        "name",
        "Gottlieb",
        document_url=_OTHER_DOC,
        evidence=(FactSource(_OTHER_DOC, _HUSBAND_ROW),),
    )
    assert second_doc is not first
    assert second_doc.stable_id == _claim_id("name", "Gottlieb", _OTHER_DOC)
    assert second_doc.stable_id != first.stable_id


def test_names_compare_by_nfc_case_sensitive_and_ids_are_opaque():
    """E1 held out: NFC code points, case-sensitive; identity is opaque."""
    person = Person("P2", "Gottlieb", "Tannberg")
    composed = "Jos\u00e9"          # one code point for the accented letter
    decomposed = "Jose\u0301"       # e + combining acute
    assert composed != decomposed

    first = person._append_statement("name", composed, document_url=_DOC)
    same_claim = person._append_statement("name", decomposed, document_url=_DOC)

    # NFC: the two encodings are the same claim and the same content id,
    # and the funnel stores the NFC form.
    assert same_claim is first
    assert first.value == composed
    assert first.stable_id == _claim_id("name", composed, _DOC)
    assert re.fullmatch(r"F[0-9a-f]{16}", first.stable_id)
    assert "Jose" not in first.stable_id
    # The in-run handle is the person handle plus a serial, never a name.
    assert first.statement_id == "P2:S1"

    # Case-sensitive: a different case is a different claim.
    upper = person._append_statement("name", "JOS\u00c9", document_url=_DOC)
    assert upper is not first
    assert upper.stable_id != first.stable_id
    assert [statement.value for statement in person.statements_for("name")] == [
        composed,
        "JOS\u00c9",
    ]

    # A person's own stable id is opaque and encoding-independent: the
    # name's encoding never changes identity (same person id either way).
    assert stable_person_id("Jos\u00e9", "Tannberg") == stable_person_id(
        "Jose\u0301", "Tannberg",
    )
    assert re.fullmatch(r"[0-9a-f]{40}", stable_person_id("Jos\u00e9", "Tannberg"))


# ----------------------------------------------------------------------
# minting: the candidate's own row supplies both names
# ----------------------------------------------------------------------

def test_build_relationship_mints_both_names_with_the_row_isolated_citation():
    subject, relative = _couple()
    candidate = _spouse_candidate()

    build_relationship(subject, relative, candidate)

    names = relative.statements_for("name")
    full_names = relative.statements_for("name_surname")
    assert [statement.value for statement in names] == ["Gottlieb"]
    assert [statement.value for statement in full_names] == ["Gottlieb Tannberg"]

    for statement in names + full_names:
        assert statement.document_url == _DOC
        assert statement.evidence == (FactSource(_DOC, _HUSBAND_ROW),)
        # Row isolation (N4): the husband row states the name; the block's
        # other rows do not ride along as this claim's evidence.
        assert statement.evidence[0].evidence_text == _HUSBAND_ROW
        assert "wife:" not in statement.evidence[0].evidence_text

    # The derived reads resolve the same claims.
    assert relative.name == "Gottlieb"
    assert relative.name_surname == "Gottlieb Tannberg"


def test_build_relationship_cites_the_block_when_the_row_states_another_name():
    subject, relative = _couple()
    candidate = _spouse_candidate(
        # A spouse-remark mention quotes a spelling that this row -- the
        # spouse's own sheet row -- does not state.  The row is not the
        # name's source, so the block snippet is the honest citation.
        raw_name="Lena Unrath",
        birth_evidence_text=_WIFE_ROW,
    )

    build_relationship(subject, relative, candidate)

    for statement in (
        relative.statements_for("name") + relative.statements_for("name_surname")
    ):
        assert statement.evidence == (FactSource(_DOC, _FAMILY_SHEET),)


def test_minting_dedups_across_two_candidates_from_the_same_document():
    subject, relative = _couple()

    build_relationship(subject, relative, _spouse_candidate())
    build_relationship(subject, relative, _spouse_candidate())

    assert len(relative.statements_for("name")) == 1
    assert len(relative.statements_for("name_surname")) == 1


def test_no_complete_name_mints_no_name_statement():
    subject, relative = _couple()
    candidate = _spouse_candidate(raw_name="Gottlieb")

    build_relationship(subject, relative, candidate)

    assert relative.statements_for("name") == []
    assert relative.statements_for("name_surname") == []
    assert relative.name is None
    assert relative.name_surname is None


# ----------------------------------------------------------------------
# N2/N4: a name statement without a citation is never emittable
# ----------------------------------------------------------------------

def _n2_gate_emits(statement) -> bool:
    """The serializer's provenance gate over one statement claim.

    odessa_mcp's serializer walks the statement facts and drops any record
    whose citation lacks a document URL or a quotation.  The upstream half
    of that contract is pinned here: a name claim carries both, or it is
    not an emittable fact.
    """
    return bool(
        statement.document_url
        and statement.evidence
        and any(source.evidence_text for source in statement.evidence)
    )


def test_minted_name_statements_pass_the_provenance_gate():
    subject, relative = _couple()
    build_relationship(subject, relative, _spouse_candidate())

    statements = (
        relative.statements_for("name") + relative.statements_for("name_surname")
    )
    assert statements
    assert all(_n2_gate_emits(statement) for statement in statements)


def test_a_source_less_name_statement_is_never_emitted():
    person = Person("P2", "Gottlieb", "Tannberg")
    # The provenance-less compatibility path (a copy, a setter) states no
    # document and brings no quotation.
    person.name = "Gottlieb"
    person.name_surname = "Gottlieb Tannberg"

    for field_name in ("name", "name_surname"):
        statement = person.winner_statement(field_name)
        assert statement is not None
        assert statement.document_url == ""
        assert statement.evidence == ()
        assert not _n2_gate_emits(statement)
