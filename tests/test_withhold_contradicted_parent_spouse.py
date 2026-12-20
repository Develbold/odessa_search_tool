"""M097/S01 (R188): a name-only parent/spouse cell contradicted by its own
row links no edge.

A register row or family sheet states a child and its parents in independent
cells. A cell that carries NO birth data of its own can only resolve to an
already-recorded identity by the shared name key (INV-02, never edit
distance). When the row's own stated content -- the child's birth year --
contradicts that identity's recorded birth/death data, the cell names some
other, unrecorded person, and the row must not put an edge on the identity it
merely shares a name with.

This suite drives the REAL ``run_crawl`` orchestrator over stubbed transport
(every assertion is graph-level: Person nodes, relationship edges and
``families()``), never a mocked internal. Shapes:

* Contradicted.  ``Christiana Dornfeld`` is recorded born 1900 (a child of the
  Dornfeld sheet). A second sheet names ``Friedrich Steinmark`` (b. 1840) with
  a date-less wife cell ``Dornfeld Christiana`` and children born 1870/1875.
  The name-only wife cell resolves to the recorded 1900 identity, which the
  row's own child years contradict: no spouse edge, and no parent-child edge
  from her to those children.  The INV-03 note and both Person nodes survive,
  and one name-free ``[parent-spouse-cell]`` ledger line records the refusal.
* Control (non-vacuity).  The same cells, but the recorded identity is born
  1850 -- a chronologically plausible mother.  The spouse edge and the
  mother edges MUST still link; the guard narrows only the contradicted case.
* Rollback.  ``ambiguous_parent_spouse_guard = False`` restores the pre-fix
  graph exactly: the wrong spouse edge (and its spouse family) returns.  The
  parent-child edge stays withheld by the pre-existing chronological gate,
  which this flag does not govern.
* Boundaries (fail-open).  A cell that states its own birth data is a
  data-backed resolution the guard leaves to the ordinary gates, and a row
  that states no child birth year has nothing to contradict; neither emits
  the withhold ledger line nor withholds the spouse edge.

Every surname/given name is drawn from the committed synthetic pool (INV-05);
all transport is stubbed and the on-disk cache is disabled.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Person, SearchHit

_LOG = logging.getLogger("test_withhold_contradicted_parent_spouse")

_URL_SUBJECT_SHEET = "https://example.invalid/dornfeld-child-sheet.txt"
_URL_COUPLE_SHEET = "https://example.invalid/steinmark-couple-sheet.txt"

_SUBJECT = ("Christiana", "Dornfeld")
_CHILDREN = (("Lydia", "1 Jan 1870"), ("Magdalene", "1 Jan 1875"))

# The second document: the row names the child's mother ONLY by shared name
# (``Dornfeld Christiana`` with no date) and states each child's birth year.
_COUPLE_SHEET = """Family Sheet

husband:  Steinmark  Friedrich    1 Jan 1840 Arzis
wife:     Dornfeld   Christiana
children:              Lydia       1 Jan 1870 Arzis
                       Magdalene   1 Jan 1875 Arzis
"""


def _subject_sheet(birth_year: str, parents_birth: tuple[str, str]) -> str:
    """The document that records the subject before the couple sheet is read."""
    father_birth, mother_birth = parents_birth
    return (
        "Family Sheet\n"
        "\n"
        f"husband:  Dornfeld   Michael  {father_birth} Arzis\n"
        f"wife:     Moosbeck   Marta    {mother_birth} Arzis\n"
        f"children:             Christiana {birth_year} Arzis\n"
    )


# 1900: impossible as the mother of children born 1870/1875.
_CONTRADICTED_SUBJECT_SHEET = _subject_sheet("1 Jan 1900", ("1 Jan 1870", "1 Jan 1872"))
# 1850: a chronologically plausible mother for the same children.
_PLAUSIBLE_SUBJECT_SHEET = _subject_sheet("1 Jan 1850", ("1 Jan 1820", "1 Jan 1825"))


# ---------------------------------------------------------------------------
# Harness: the real orchestrator over stubbed transport
# ---------------------------------------------------------------------------

def _run_stubbed_crawl(
    monkeypatch,
    subject_sheet: str,
    *,
    couple_sheet: str = _COUPLE_SHEET,
    guard: bool = True,
) -> PersonGraph:
    """Drive ``run_crawl`` offline.

    Only the root subject returns hits (the two documents, in order); every
    discovered relative finds nothing.  ``use_cache=False`` keeps the shared
    on-disk cache out of the test.
    """
    documents = [
        (_URL_SUBJECT_SHEET, subject_sheet),
        (_URL_COUPLE_SHEET, couple_sheet),
    ]
    text_by_url = dict(documents)

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == _SUBJECT:
            return [
                SearchHit(document_url=url, snippet=text)
                for url, text in documents
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return text_by_url.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_SUBJECT[0],
        surname=_SUBJECT[1],
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
        use_cache=False,
        ambiguous_parent_spouse_guard=guard,
    )
    return crawl.run_crawl(config, _LOG)


# ---------------------------------------------------------------------------
# Graph-level assertions
# ---------------------------------------------------------------------------

def _people_named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def _one_named(graph: PersonGraph, given: str, surname: str) -> Person:
    people = _people_named(graph, given, surname)
    assert len(people) == 1, f"expected exactly one {given} {surname}, got {len(people)}"
    return people[0]


def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type and {rel.person_a, rel.person_b} == {a_id, b_id}
        for rel in graph.relationships()
    )


def _is_child_of(graph: PersonGraph, parent: Person, child: Person) -> bool:
    return any(
        rel.type == "parent-child"
        and rel.person_a == parent.id
        and rel.person_b == child.id
        for rel in graph.relationships()
    )


def _relationship_keys(graph: PersonGraph) -> set[tuple[str, str, str]]:
    return {
        (rel.type, rel.person_a, rel.person_b)
        for rel in graph.relationships()
    }


def _children(graph: PersonGraph) -> list[Person]:
    return [_one_named(graph, given, surname) for given, surname in (
        (given, "Steinmark") for given, _year in _CHILDREN
    )]


# ---------------------------------------------------------------------------
# Shape 1: the contradicted name-only cell links nothing
# ---------------------------------------------------------------------------

def test_contradicted_name_only_mother_cell_links_no_edge(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run_stubbed_crawl(monkeypatch, _CONTRADICTED_SUBJECT_SHEET)

    christiana = _one_named(graph, "Christiana", "Dornfeld")
    friedrich = _one_named(graph, "Friedrich", "Steinmark")
    children = _children(graph)

    # INV-03: the person survives with the recorded data that contradicted the
    # cell -- the refusal rejects the edge, never the person.
    assert christiana.birth_year == "1 Jan 1900"
    for child in children:
        assert any(
            "Not linked as parent-child" in note for note in child.notes
        ), f"the withheld parent edge must be reviewable on {child.display_name()}"
    assert any(
        "Not linked as parent-child" in note for note in christiana.notes
    ), "the contradicted identity is the edge's other endpoint and carries the note too"

    # No spouse edge between the row's two name-only cells.
    assert not _has_edge(graph, christiana.id, friedrich.id, "spouse"), (
        "a name-only spouse cell contradicted by the row's own child years must "
        "not marry the recorded same-named identity"
    )
    # No parent-child edge from the contradicted identity to the row's children.
    for child in children:
        assert not _is_child_of(graph, christiana, child), (
            "a name-only parent cell contradicted by the row's own child years "
            "must not hand the child to the recorded same-named identity"
        )
        # The father's own edges are data-backed and untouched.
        assert _is_child_of(graph, friedrich, child)

    # No exported family anchors the wrong link: the contradicted identity is
    # never a spouse or parent in a FAM, and no FAM pairs her with the children.
    child_ids = {child.id for child in children}
    for family in graph.families():
        assert christiana.id not in (family.husb_id, family.wife_id), (
            f"family {family.id} must not anchor the contradicted identity"
        )
        if set(family.child_ids) & child_ids:
            assert not ({family.husb_id, family.wife_id} & {christiana.id}), (
                f"family {family.id} must not combine the contradicted identity "
                "with the row's children"
            )

    # One name-free ledger line: reason code + person ids only (INV-05).
    ledger = [
        record.getMessage() for record in caplog.records
        if "[parent-spouse-cell]" in record.getMessage()
    ]
    assert len(ledger) == 1, f"expected one withhold ledger line, got {ledger}"
    assert "action=withhold" in ledger[0]
    assert "reason=name-only-cell-contradicted-by-row" in ledger[0]
    assert f"withheld_a={christiana.id}" in ledger[0]
    assert f"withheld_b={friedrich.id}" in ledger[0]
    for forbidden in ("Christiana", "Dornfeld", "Steinmark", "Arzis", _URL_COUPLE_SHEET):
        assert forbidden not in ledger[0], (
            f"the withhold ledger line must stay name-free (INV-05): {ledger[0]}"
        )


# ---------------------------------------------------------------------------
# Shape 2: non-vacuity -- a plausible name-only cell still links
# ---------------------------------------------------------------------------

def test_plausible_name_only_mother_cell_still_links_the_edges(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run_stubbed_crawl(monkeypatch, _PLAUSIBLE_SUBJECT_SHEET)

    christiana = _one_named(graph, "Christiana", "Dornfeld")
    friedrich = _one_named(graph, "Friedrich", "Steinmark")
    children = _children(graph)

    assert christiana.birth_year == "1 Jan 1850"
    assert _has_edge(graph, christiana.id, friedrich.id, "spouse"), (
        "a name-only spouse cell the row does not contradict must still link"
    )
    for child in children:
        assert _is_child_of(graph, christiana, child), (
            "a name-only parent cell the row does not contradict must still link"
        )
    assert any(
        family.wife_id == christiana.id for family in graph.families()
    ), "the plausible couple must still export a family"
    assert not any(
        "[parent-spouse-cell]" in record.getMessage() for record in caplog.records
    ), "the guard narrows only the contradicted case and must never over-withhold"


# ---------------------------------------------------------------------------
# Shape 3: fail-open boundaries the guard must never over-withhold
# ---------------------------------------------------------------------------

# The wife cell states its own birth year: a data-backed resolution, not a
# name-only one. The ordinary gates own it; this guard must stay out.
_DATED_WIFE_SHEET = """Family Sheet

husband:  Steinmark  Friedrich    1 Jan 1840 Arzis
wife:     Dornfeld   Christiana   1 Jan 1900 Arzis
children:              Lydia       1 Jan 1870 Arzis
                       Magdalene   1 Jan 1875 Arzis
"""

# No stated child birth year: the row contains nothing with which to
# contradict the resolved identity, and absence of evidence is not evidence.
_UNDATED_CHILDREN_SHEET = """Family Sheet

husband:  Steinmark  Friedrich    1 Jan 1840 Arzis
wife:     Dornfeld   Christiana
children:              Lydia       Arzis
                       Magdalene   Arzis
"""


def test_dated_mother_cell_is_data_backed_and_still_marries(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run_stubbed_crawl(
            monkeypatch, _CONTRADICTED_SUBJECT_SHEET,
            couple_sheet=_DATED_WIFE_SHEET,
        )

    christiana = _one_named(graph, "Christiana", "Dornfeld")
    friedrich = _one_named(graph, "Friedrich", "Steinmark")

    assert _has_edge(graph, christiana.id, friedrich.id, "spouse"), (
        "a mother cell that states its own birth data is a data-backed "
        "resolution; the ambiguous name-only guard must not withhold it"
    )
    assert not any(
        "[parent-spouse-cell]" in record.getMessage() for record in caplog.records
    ), "the name-only guard must stay out of a data-backed cell's path"


def test_row_without_stated_child_year_is_not_withheld(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run_stubbed_crawl(
            monkeypatch, _CONTRADICTED_SUBJECT_SHEET,
            couple_sheet=_UNDATED_CHILDREN_SHEET,
        )

    christiana = _one_named(graph, "Christiana", "Dornfeld")
    friedrich = _one_named(graph, "Friedrich", "Steinmark")
    children = _children(graph)

    assert _has_edge(graph, christiana.id, friedrich.id, "spouse")
    for child in children:
        assert _is_child_of(graph, christiana, child), (
            "a row that states no child birth year gives the guard nothing "
            "to contradict; the ordinary path must keep the parent edge"
        )
    assert not any(
        "[parent-spouse-cell]" in record.getMessage() for record in caplog.records
    ), "absence of a stated child year is not a contradiction"


# ---------------------------------------------------------------------------
# Shape 4: field rollback restores the pre-fix graph
# ---------------------------------------------------------------------------

def test_rollback_flag_restores_the_pre_fix_spouse_edge(monkeypatch):
    guarded = _run_stubbed_crawl(monkeypatch, _CONTRADICTED_SUBJECT_SHEET)
    rolled_back = _run_stubbed_crawl(
        monkeypatch, _CONTRADICTED_SUBJECT_SHEET, guard=False,
    )

    guarded_christiana = _one_named(guarded, "Christiana", "Dornfeld")
    guarded_friedrich = _one_named(guarded, "Friedrich", "Steinmark")
    rolled_back_christiana = _one_named(rolled_back, "Christiana", "Dornfeld")
    rolled_back_friedrich = _one_named(rolled_back, "Friedrich", "Steinmark")

    assert not _has_edge(
        guarded, guarded_christiana.id, guarded_friedrich.id, "spouse",
    )
    assert _has_edge(
        rolled_back,
        rolled_back_christiana.id,
        rolled_back_friedrich.id,
        "spouse",
    ), "the rollback must restore the pre-M097 spouse edge exactly"
    assert any(
        family.wife_id == rolled_back_christiana.id
        for family in rolled_back.families()
    ), "the rollback must restore the pre-M097 spouse family"

    # Byte-identical rollback of the changed behavior: the guarded graph is
    # the rolled-back graph minus exactly the withheld spouse edge.  Nothing
    # else moves (the parent-child edge stays withheld by the pre-existing
    # chronological gate, which this flag does not govern).
    canonical_guard = {
        (rel_type, *sorted({person_a, person_b}))
        for rel_type, person_a, person_b in _relationship_keys(guarded)
    }
    canonical_rolled_back = {
        (rel_type, *sorted({person_a, person_b}))
        for rel_type, person_a, person_b in _relationship_keys(rolled_back)
    }
    assert canonical_rolled_back - canonical_guard == {
        ("spouse", *sorted({rolled_back_christiana.id, rolled_back_friedrich.id})),
    }, "the guard must change exactly one edge relative to the rollback"
