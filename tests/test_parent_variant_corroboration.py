"""Variant parent-cell corroboration and spouse endpoint identity (M050/S04 T02).

T01 made register parent-cell matching exact-normalized-first and tagged
every couple the variant fallback yields (``parent_match_mode="variant"``,
``co_parent_name`` set).  This suite pins the crawl seam that consumes the
tag:

* a variant-only parent cell (a ``Christine`` mother cell reaching a
  ``Christiana`` subject) is WITHHELD when nothing in the graph corroborates
  the couple -- no spouse edge, no parent-child edges, both Person nodes
  kept, the refusal recorded on the DEBUG candidate ledger (no warning-shaped
  person note -- M050/S05 T01), and the
  ``variant-parent-uncorroborated`` ledger reason;
* the same cell is ADMITTED when the co-parent and the variant-matched
  parent are already recorded as spouses (a legitimate Kessler/Christina
  style variant keeps working);
* a family-sheet spouse row stating a birth year that conflicts with a
  same-named default node lands on its own birth-year identity, never on the
  default -- pinned for both ``family_sheet_spouse`` and
  ``family_sheet_grandparent_spouse``.

The register cases drive the REAL parser through ``crawl.process_search_hit``
(only transport is absent -- the text is passed in), so the exact-first
lookup, the variant tag and the corroboration gate are exercised together.
The spouse cases use the same queue-less seam with extraction stubbed by
real candidates.  Every name is from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.extraction import ExtractionResult
from odessa_tool.graph import PersonGraph, build_relationship
from odessa_tool.models import RelationCandidate
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_parent_variant_corroboration")

_URL_REGISTER = "https://example.invalid/parent-variant-register.txt"
_URL_SHEET = "https://example.invalid/parent-variant-sheet.txt"

# The mother cell is always the "Christine" spelling and the subject is
# "Christiana": no exact cell exists, so the variant fallback is the only
# path to a couple.  The father cell (Sterbweiderich Steinmark) is the co-parent.
_VARIANT_ONLY_REGISTER = """Neu Arcis Birth Records, 1880-1910 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia             18 Oct 1883 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 14
Steinmark, Magdalene         18 Jan 1908 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 16
Steinmark, Heinrich           5 Apr 1902 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 17
Kessler, Magdalene           15 Jul 1860 Arzis         Sterbweiderich       Weber, Christina        2766533/1 18
Dornfeld, Jakob              28 Dec 1861 Neu Arcis     Johann          Quellmoor, Eva          2766532/1 109
Tannberg, Alexander           9 Dec 1904 Arzis         Georg           Kienholz, Katharina     2766533/1 19
"""

# A family sheet that records the SAME couple by the mother's exact
# spelling, so the graph already knows Christiana and Sterbweiderich are married
# before the variant-only register is read.
_COUPLE_SHEET = (
    "husband:  Steinmark   Sterbweiderich   1 Jan 1855 Arzis\n"
    "wife:     Dornfeld    Christiana  1 Jan 1858 Arzis\n"
)


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------

def _subject(graph: PersonGraph, given: str, surname: str):
    return graph.get_or_create_person(given, surname, _VARIANTS, 0)


def _hit(graph: PersonGraph, subject, text: str, url: str) -> None:
    """One (subject, document) unit through the real engine seam."""
    crawl.process_search_hit(
        graph, subject, subject.primary_given, subject.primary_surname,
        text, url, 0, config=None,
        variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _run_candidates(monkeypatch, graph: PersonGraph, subject, candidates, url: str) -> None:
    """The same seam with extraction stubbed by explicit candidates."""
    result = ExtractionResult(relatives=list(candidates))
    monkeypatch.setattr(crawl, "extract_relatives", lambda *a, **k: result)
    _hit(graph, subject, "stub document text", url)


def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type and {rel.person_a, rel.person_b} == {a_id, b_id}
        for rel in graph.relationships()
    )


def _people_named(graph: PersonGraph, given: str, surname: str):
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def _ledger_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "[candidate-ledger]" in r.getMessage()]


def _spouse_candidate(raw_name: str, birth_year: str | None, pattern: str) -> RelationCandidate:
    return RelationCandidate(
        raw_name=raw_name,
        relation_type="spouse",
        role="subject-is-spouse",
        confidence=0.9,
        pattern_name=pattern,
        evidence_snippet="family-sheet row text that must never reach the ledger",
        document_url=_URL_SHEET,
        birth_year=birth_year,
        birth_place="Arzis",
    )


# ---------------------------------------------------------------------------
# Variant parent cell, uncorroborated -> withheld
# ---------------------------------------------------------------------------

def test_variant_only_parent_cell_is_withheld_without_corroboration(caplog):
    graph = PersonGraph()
    christiana = _subject(graph, "Christiana", "Dornfeld")

    with caplog.at_level(logging.DEBUG):
        _hit(graph, christiana, _VARIANT_ONLY_REGISTER, _URL_REGISTER)

    # The couple the row states never becomes an edge ...
    for person in graph.people():
        if person.id == christiana.id:
            continue
        assert not _has_edge(graph, christiana.id, person.id, "spouse"), (
            "a variant-only mother cell must not marry the subject to the row's father"
        )
        assert not _has_edge(graph, christiana.id, person.id, "parent-child"), (
            "a variant-only mother cell must not hand the row's children to the subject"
        )
    # ... but INV-03 keeps every person: the subject and the row's children.
    assert graph.get_person(christiana.id) is christiana
    children = [
        p for p in graph.people()
        if p.primary_surname == "Steinmark"
        and p.primary_given in {"Lydia", "Magdalene", "Heinrich"}
    ]
    assert len(children) == 3, "the row's children keep their Person nodes"

    # M050/S05 T01: a candidate withheld by the identity guard was never
    # admitted, so it leaves no warning-shaped ``Not linked as ...`` note on
    # either endpoint -- the refusal is recorded on the DEBUG ledger only.
    assert not any(
        "Not linked as" in note for note in christiana.notes
    ), "an identity-withheld candidate must not leave a relationship warning note"

    withheld = [line for line in _ledger_lines(caplog) if "decision=withhold" in line]
    assert withheld, "the refusal must be visible in the candidate ledger"
    assert all(
        "reason=variant-parent-uncorroborated" in line for line in withheld
    ), "every withheld variant parent-cell candidate names the corroboration failure"
    assert "document text" not in caplog.text
    assert "family-sheet row text" not in caplog.text


def test_variant_only_mother_cell_is_withheld_for_the_child_direction(caplog):
    """The child-direction pin: the same variant couple's ``register_child``
    candidates (subject = parent, relative = child) are withheld too, so a
    single spelling guess cannot leak in through the parent->child edges."""
    graph = PersonGraph()
    christiana = _subject(graph, "Christiana", "Dornfeld")

    with caplog.at_level(logging.DEBUG):
        _hit(graph, christiana, _VARIANT_ONLY_REGISTER, _URL_REGISTER)

    parent_edges = [
        rel for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_a == christiana.id
    ]
    assert parent_edges == [], "no child may be attached through an uncorroborated variant cell"
    withheld = [line for line in _ledger_lines(caplog) if "decision=withhold" in line]
    assert any("pattern=register_child" in line for line in withheld)


# ---------------------------------------------------------------------------
# Variant parent cell, corroborated by a recorded spouse pair -> admitted
# ---------------------------------------------------------------------------

def test_variant_parent_cell_is_admitted_when_the_spouse_pair_is_recorded(caplog):
    graph = PersonGraph()
    christiana = _subject(graph, "Christiana", "Dornfeld")

    # The couple is already recorded from an exact-spelling family sheet, so
    # the variant mother cell is corroborated rather than guessed.
    _hit(graph, christiana, _COUPLE_SHEET, _URL_SHEET)
    Sterbweiderich = next(
        p for p in graph.people() if p.primary_surname == "Steinmark"
    )
    assert _has_edge(graph, christiana.id, Sterbweiderich.id, "spouse"), (
        "precondition: the exact-spelling sheet records the couple"
    )

    with caplog.at_level(logging.DEBUG):
        _hit(graph, christiana, _VARIANT_ONLY_REGISTER, _URL_REGISTER)

    children = [
        p for p in graph.people()
        if p.primary_surname == "Steinmark"
        and p.primary_given in {"Lydia", "Magdalene", "Heinrich"}
    ]
    assert len(children) == 3
    for child in children:
        assert _has_edge(graph, christiana.id, child.id, "parent-child"), (
            "a corroborated variant parent keeps attaching the row's children"
        )

    ledger = _ledger_lines(caplog)
    assert any("pattern=register_child" in line and "decision=admit" in line for line in ledger)
    assert not any("reason=variant-parent-uncorroborated" in line for line in ledger)


def test_variant_parent_cell_is_admitted_when_the_child_edge_is_recorded(monkeypatch):
    """Corroboration channel 2: the row's child is already recorded under the
    variant-matched parent (an earlier, unambiguous document), so the repeat
    row's parent-child edge is admitted even with no spouse pair recorded."""
    graph = PersonGraph()
    christiana = _subject(graph, "Christiana", "Dornfeld")
    child = graph.get_or_create_person("Lydia", "Steinmark", _VARIANTS, 1)
    graph.add_relationship(build_relationship(
        christiana, child,
        RelationCandidate(
            raw_name="Lydia Steinmark",
            relation_type="parent-child",
            role="subject-is-parent-list",
            confidence=0.9,
            pattern_name="family_sheet_parent_child_fact",
            evidence_snippet="row",
            document_url=_URL_SHEET,
        ),
    ))

    candidate = RelationCandidate(
        raw_name="Lydia Steinmark",
        relation_type="parent-child",
        role="subject-is-parent-list",
        confidence=0.85,
        pattern_name="register_child",
        evidence_snippet="register row",
        document_url=_URL_REGISTER,
        birth_year="18 Oct 1883",
        birth_place="Neu Arcis",
        parent_match_mode="variant",
        co_parent_name="Sterbweiderich Steinmark",
    )
    _run_candidates(monkeypatch, graph, christiana, [candidate], _URL_REGISTER)

    assert _has_edge(graph, christiana.id, child.id, "parent-child")


# ---------------------------------------------------------------------------
# Spouse endpoint identity (family sheet + grandparent spouse)
# ---------------------------------------------------------------------------

def test_family_sheet_spouse_row_lands_on_its_own_birth_year_identity(monkeypatch):
    """The row states Andreas b. 1887; the same-named default node is the
    child b. 1922.  The spouse edge must land on the 1887 identity and the
    1922 node must keep its own birth data."""
    graph = PersonGraph()
    subject = _subject(graph, "Adele", "Sonnenwald")
    default_andreas = graph.get_or_create_person("Andreas", "Sonnenwald", _VARIANTS, 1)
    graph.merge_person_attrs(
        default_andreas.id, birth_year="1 Jan 1922", birth_place="Arzis",
    )

    candidate = _spouse_candidate("Andreas Sonnenwald", "1 Jan 1887", "family_sheet_spouse")
    _run_candidates(monkeypatch, graph, subject, [candidate], _URL_SHEET)

    andreas_nodes = _people_named(graph, "Andreas", "Sonnenwald")
    assert len(andreas_nodes) == 2, "the conflicting row must mint its own identity"
    split = next(p for p in andreas_nodes if p.id != default_andreas.id)
    assert split.birth_year == "1 Jan 1887"
    assert _has_edge(graph, subject.id, split.id, "spouse")
    assert not _has_edge(graph, subject.id, default_andreas.id, "spouse"), (
        "the spouse edge must never attach to the conflicting default node"
    )
    assert default_andreas.birth_year == "1 Jan 1922", (
        "the child identity keeps its own birth data"
    )


def test_grandparent_spouse_row_lands_on_its_own_birth_year_identity(monkeypatch):
    """Same guard for the grandparent-spouse pattern: the other grandparent
    row states Georg b. 1825 while a same-named default node is b. 1900."""
    graph = PersonGraph()
    subject = _subject(graph, "Dorothea", "Steinmark")
    default_georg = graph.get_or_create_person("Georg", "Winteraue", _VARIANTS, 1)
    graph.merge_person_attrs(
        default_georg.id, birth_year="1 Jan 1900", birth_place="Arzis",
    )

    candidate = _spouse_candidate("Georg Winteraue", "12 Jun 1825", "family_sheet_grandparent_spouse")
    _run_candidates(monkeypatch, graph, subject, [candidate], _URL_SHEET)

    georg_nodes = _people_named(graph, "Georg", "Winteraue")
    assert len(georg_nodes) == 2
    split = next(p for p in georg_nodes if p.id != default_georg.id)
    assert split.birth_year == "12 Jun 1825"
    assert _has_edge(graph, subject.id, split.id, "spouse")
    assert not _has_edge(graph, subject.id, default_georg.id, "spouse")
    assert default_georg.birth_year == "1 Jan 1900"


def test_data_less_spouse_row_still_attaches_to_the_default(monkeypatch):
    """Non-vacuity control (the reviewed E1 shape): a spouse row stating no
    birth data has no identity signal, so it still attaches to the default
    rather than being over-withheld."""
    graph = PersonGraph()
    subject = _subject(graph, "Adele", "Sonnenwald")
    default_andreas = graph.get_or_create_person("Andreas", "Sonnenwald", _VARIANTS, 1)
    graph.merge_person_attrs(default_andreas.id, birth_year="1 Jan 1922")

    candidate = _spouse_candidate("Andreas Sonnenwald", None, "family_sheet_spouse")
    candidate.birth_place = None
    _run_candidates(monkeypatch, graph, subject, [candidate], _URL_SHEET)

    assert _has_edge(graph, subject.id, default_andreas.id, "spouse")
    assert len(_people_named(graph, "Andreas", "Sonnenwald")) == 1


def test_variant_tag_does_not_touch_a_non_register_candidate(monkeypatch):
    """Only register parent-cell candidates carry the tag; a family-sheet
    spouse candidate with no tag is never gated by the corroboration rule."""
    graph = PersonGraph()
    subject = _subject(graph, "Adele", "Sonnenwald")
    candidate = _spouse_candidate("Konrad Winteraue", "1 Jan 1880", "family_sheet_spouse")
    assert candidate.parent_match_mode is None

    _run_candidates(monkeypatch, graph, subject, [candidate], _URL_SHEET)

    konrad = next(p for p in graph.people() if p.primary_given == "Konrad")
    assert _has_edge(graph, subject.id, konrad.id, "spouse")


# ---------------------------------------------------------------------------
# Negative paths: malformed corroboration handles are refused, never raised
# ---------------------------------------------------------------------------

def test_variant_candidate_with_malformed_co_parent_name_is_withheld(monkeypatch):
    """A co-parent name that is a bare given name cannot identify anyone, so
    channel 1 cannot corroborate. The gate must withhold quietly instead of
    raising on split_full_name or minting a node from half a name."""
    graph = PersonGraph()
    subject = _subject(graph, "Christiana", "Dornfeld")
    candidate = RelationCandidate(
        raw_name="Sterbweiderich Steinmark",
        relation_type="spouse",
        role="subject-is-spouse",
        confidence=0.85,
        pattern_name="register_spouse",
        evidence_snippet="register row",
        document_url=_URL_REGISTER,
        parent_match_mode="variant",
        co_parent_name="Sterbweiderich",  # bare given name, not a person
    )

    _run_candidates(monkeypatch, graph, subject, [candidate], _URL_REGISTER)

    assert list(graph.relationships()) == [], (
        "no edge may be built from an unidentifiable co-parent"
    )
    assert not any("Not linked as" in note for note in subject.notes), (
        "an identity-withheld variant candidate records the ledger decision, not a warning note"
    )


def test_variant_candidate_with_unparseable_birth_data_is_not_corroborated(monkeypatch):
    """Stated birth data the shared date parser cannot read must not count as
    a positive agreement -- absence of an interpretable date is not
    corroboration (INV-02's conservative direction)."""
    graph = PersonGraph()
    subject = _subject(graph, "Christiana", "Dornfeld")
    candidate = RelationCandidate(
        raw_name="Sterbweiderich Steinmark",
        relation_type="spouse",
        role="subject-is-spouse",
        confidence=0.85,
        pattern_name="register_spouse",
        evidence_snippet="register row",
        document_url=_URL_REGISTER,
        birth_year="year unknown",
        birth_place="Arzis",
        parent_match_mode="variant",
        co_parent_name="Sterbweiderich Steinmark",
    )

    _run_candidates(monkeypatch, graph, subject, [candidate], _URL_REGISTER)

    assert list(graph.relationships()) == []
    assert not any("Not linked as" in note for note in subject.notes), (
        "an identity-withheld variant candidate records the ledger decision, not a warning note"
    )
