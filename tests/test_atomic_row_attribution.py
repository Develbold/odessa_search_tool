"""M097/S03 (R190): fact attribution is atomic per row for ambiguous
identities.

When several same-named rows resolve onto one identity, the birth date and
the parent identities must come from the same row(s).  A child who is dated by
one document's own row and then parented by another document's row -- a row
that states NO birth data for the child and names the parent only by name --
is the mixed-attribution shape: the identity keeps row A's date while row B
supplies its parents.  When the correct parent is not yet in the graph, the
name-only cell can only resolve to a same-named stranger, so the wrong edge is
refused: the child keeps the date, an INV-03 note explains the refusal, both
Person nodes stay, and no parent edge (and therefore no exported family) is
recorded.

Shapes:

* Mixed-row refusal through the REAL engine seam
  (``crawl.process_search_hit``): ``Lina Steinmark`` is dated 1900 by the
  first document's own row; the second document's row states her with no
  birth data and names ``Jakob Dornfeld`` -- a parent not yet in the graph --
  only by name.  No parent edge may land on the dated identity.
* Rollback: ``atomic_row_attribution = False`` restores the pre-fix edge
  exactly.
* Corroborated-row control: when the second row states the child's own birth
  date, that ONE row supplies both the date and the parents, so the edge is
  recorded as before.
* Dateless-identity control: when the identity carries no birth date from any
  other row, nothing is mixed and the edge is recorded as before.
* Wiring: the default-on ``CrawlConfig`` field and its ``--no-...`` CLI
  rollback flag.

Every surname/given name is invented (INV-05); extraction is replaced by
fixed facts for the two synthetic documents and no transport runs.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.cli import build_arg_parser
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import ExtractionResult, ParentChildFact, PersonFact
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_atomic_row_attribution")

_URL_DATED = "https://example.invalid/atomic-dated-row.txt"
_URL_PARENTS = "https://example.invalid/atomic-parents-row.txt"

_CHILD = ("Lina", "Steinmark")
_PARENT = ("Jakob", "Dornfeld")

# Row A: the child's own row states her birth year.
_ROW_DATED = "Steinmark, Lina              1900  Friedenstal"
# Row B: the child's row states NO birth data for her...
_ROW_PARENTS_CHILD = "                              Steinmark  Lina              Friedenstal"
# ...and the father cell names the parent only by name (no birth data).
_ROW_PARENTS_PARENT = "father:    Dornfeld         Jakob"


def _extraction_for(url: str, *, row_child_birth_year: str | None) -> ExtractionResult:
    """The fixed extraction of each synthetic document."""
    if url == _URL_DATED:
        return ExtractionResult(person_facts=[PersonFact(
            raw_name="Lina Steinmark",
            birth_year="1900",
            document_url=_URL_DATED,
            evidence={"birth_year": _ROW_DATED},
        )])
    assert url == _URL_PARENTS
    return ExtractionResult(parent_child_facts=[ParentChildFact(
        parent_name="Jakob Dornfeld",
        child_name="Lina Steinmark",
        document_url=_URL_PARENTS,
        evidence_snippet=_ROW_PARENTS_CHILD,
        child_evidence_text=_ROW_PARENTS_CHILD,
        parent_evidence_text=_ROW_PARENTS_PARENT,
        child_birth_year=row_child_birth_year,
    )])


def _replay(
    monkeypatch,
    *,
    guard: bool = True,
    dated_row: bool = True,
    row_child_birth_year: str | None = None,
) -> PersonGraph:
    """Drive the real engine seam once per synthetic document, in order.

    ``dated_row`` replays the row that dates the child; the parents row is
    always replayed second, so the child identity already carries whatever
    date another row supplied when the parent attribution is judged.
    """

    def fake_extract(document_text, given, surname, document_url, **kwargs):
        return _extraction_for(
            document_url, row_child_birth_year=row_child_birth_year,
        )

    monkeypatch.setattr(crawl, "extract_relatives", fake_extract)
    graph = PersonGraph(atomic_row_attribution=guard)
    variant_table = load_variant_table()
    given, surname = _CHILD
    person = graph.get_or_create_person(given, surname, variant_table, 0)
    urls = [_URL_DATED] if dated_row else []
    urls.append(_URL_PARENTS)
    for url in urls:
        crawl.process_search_hit(
            graph, person, given, surname, "synthetic document text", url, 0,
            config=None, variant_table=variant_table, logger=_LOG, queue=None,
        )
    return graph


def _one_person(graph: PersonGraph, name: tuple[str, str]):
    given, surname = name
    matches = [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]
    assert len(matches) == 1, (
        f"expected exactly one {given} {surname}, got {len(matches)}"
    )
    return matches[0]


def _refusal_notes(person) -> list[str]:
    return [note for note in person.notes if "Not linked as parent-child" in note]


# ---------------------------------------------------------------------------
# Shape 1: the mixed-row attribution is refused
# ---------------------------------------------------------------------------

def test_child_is_not_dated_from_one_row_and_parented_from_another(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    graph = _replay(monkeypatch)

    child = _one_person(graph, _CHILD)
    parent = _one_person(graph, _PARENT)

    # The birth date still comes from the row that stated it -- the fix
    # refuses the EDGE, never the fact (the row-B attribution is withheld).
    assert child.birth_year == "1900"

    # No parent edge from the row that states no child birth data lands on
    # the identity the other row dated; the parent the row names keeps its
    # node (INV-03: the edge is refused, never the person).
    assert graph.parents_of(child.id) == []
    assert child.id not in graph.children_of(parent.id)
    assert not [
        fam for fam in graph.families() if child.id in fam.child_ids
    ], "the refused edge must not project into an exported family"

    # The refusal is reviewable on the child node: the person and the note
    # survive, exactly INV-03's shape.
    assert _refusal_notes(child), (
        f"expected an INV-03 refusal note on the child, got {child.notes}"
    )

    # One name-free ledger line: reason code + person ids only (INV-05).
    ledger = [
        record.getMessage() for record in caplog.records
        if "[atomic-row]" in record.getMessage()
    ]
    assert len(ledger) == 1, f"expected one withhold ledger line, got {ledger}"
    assert "action=withhold" in ledger[0]
    assert f"reason={crawl.ATOMIC_ROW_WITHHOLD_MIXED_ROW}" in ledger[0]
    assert f"child={child.id}" in ledger[0]
    assert f"parent={parent.id}" in ledger[0]
    for forbidden in (
        "Lina", "Steinmark", "Dornfeld", "Friedenstal",
        _URL_DATED, _URL_PARENTS,
    ):
        assert forbidden not in ledger[0], (
            f"the withhold ledger line must stay name-free (INV-05): {ledger[0]}"
        )


def test_rollback_flag_restores_the_pre_fix_parent_edge(monkeypatch):
    rolled_back = _replay(monkeypatch, guard=False)

    child = _one_person(rolled_back, _CHILD)
    parent = _one_person(rolled_back, _PARENT)

    assert rolled_back.parents_of(child.id) == [parent.id], (
        "the rollback must restore the pre-M097 mixed-row parent edge exactly"
    )
    assert any(
        child.id in fam.child_ids for fam in rolled_back.families()
    ), "the rollback family must carry the child the row names"


# ---------------------------------------------------------------------------
# Shape 2 (controls): same-row attribution still links
# ---------------------------------------------------------------------------

def test_row_stating_the_childs_own_birth_date_still_links(monkeypatch):
    # The second row states the child's own birth date, so ONE row supplies
    # both the date and the parent: the attribution is atomic and the edge is
    # recorded exactly as before.
    graph = _replay(monkeypatch, row_child_birth_year="1900")

    child = _one_person(graph, _CHILD)
    parent = _one_person(graph, _PARENT)

    assert graph.parents_of(child.id) == [parent.id]
    assert child.birth_year == "1900"
    assert _refusal_notes(child) == []


def test_dateless_identity_still_links(monkeypatch):
    # No other row dated this identity, so there is no date to attribute to a
    # different row: absence of evidence is never a refusal.
    graph = _replay(monkeypatch, dated_row=False)

    child = _one_person(graph, _CHILD)
    parent = _one_person(graph, _PARENT)

    assert child.birth_year is None
    assert graph.parents_of(child.id) == [parent.id]
    assert _refusal_notes(child) == []


# ---------------------------------------------------------------------------
# Shape 3: the default-on field rollback and its CLI flag
# ---------------------------------------------------------------------------

def test_config_default_is_on_and_cli_flag_rolls_back():
    assert CrawlConfig(
        given_name="Lina", surname="Steinmark", contact="test@example.invalid",
    ).atomic_row_attribution is True

    parser = build_arg_parser()
    defaults = parser.parse_args([])
    rolled_back = parser.parse_args(["--no-atomic-row-attribution"])

    assert defaults.atomic_row_attribution is True
    assert rolled_back.atomic_row_attribution is False
