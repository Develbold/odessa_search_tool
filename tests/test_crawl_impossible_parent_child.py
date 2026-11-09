"""M042/S04 acceptance fixture: an impossible parent-child edge is withheld
when the child's birth date arrives AFTER the edge was recorded.

Shape (synthetic-pool names only, INV-05; derived from the measured
review-verdict case, never its real names):

* one family sheet gives a man birth data (b. 1856) plus a wife and
  children in the 1878-1896 window, and one child row is DATELESS;
* that dateless row is linked to the man as his child (no dates, so no
  contradiction is provable yet);
* a second document states the child's birth date (Jan 1863), which falls
  inside the man's own childhood -- he would be 7 at that birth, below
  ``sanity.MIN_PARENT_CHILD_GAP_YEARS`` (12).

The guard re-checks already-recorded edges when the new birth data arrives:
the impossible edge is withheld (INV-03: the person is kept, the edge is
rejected, both endpoints carry a note naming the measured gap), while the
mother's edge (no stated birth data) stays untouched.

Non-vacuity: a child dated 13 years after the father's birth keeps the edge,
and a dateless child keeps it -- absence of evidence is not a contradiction.

The census counter ``impossible_parent_child_gap`` is exercised on the
fixture's own birth years: it must report the impossible row when present
(the pre-fix shape) and zero after the fix, so a regression is visible in
the measured record.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table
from scripts import report_identity_defects as census_script

_LOG = logging.getLogger("test_crawl_impossible_parent_child")
_VARIANTS = load_variant_table()

_URL_A = "https://example.invalid/s04_impossible_a.txt"
_URL_B = "https://example.invalid/s04_impossible_b.txt"


def _replay(
    graph: PersonGraph,
    given: str,
    surname: str,
    text: str,
    url: str,
) -> None:
    """Drive the real engine seam queue-less (the project's ``_replay``
    pattern): extraction -> identity resolution -> gates -> graph."""
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    crawl.process_search_hit(
        graph, person, given, surname, text, url, 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _family_sheet(husband: str, wife: str, children: list[str]) -> str:
    lines = [f"husband:  {husband}\n", f"wife:     {wife}\n"]
    for index, child in enumerate(children):
        label = "children:" if index == 0 else "         "
        lines.append(f"{label}                  {child}\n")
    return "".join(lines)


# The measured shape: a dateless child row in the first document.
_DOC_A_DATELESS = _family_sheet(
    "Mueller      Sterbweiderich  1 Jan 1856 Arzis",
    "Weber        Anna",
    [
        "Karl       1 Jan 1878 Arzis",
        "Otto",
        "Magdalene  1 Jan 1896 Arzis",
    ],
)

# The date that arrives later -- inside the father's own childhood.
_DOC_B_IMPOSSIBLE = _family_sheet(
    "Mueller      Otto       1 Jan 1863 Arzis",
    "Weber        Emma       1 Jan 1868 Arzis",
    ["Karl       1 Jan 1890 Arzis"],
)

# Non-vacuity 1: 13 years after the father's birth -- plausible.
_DOC_B_THIRTEEN_YEARS = _family_sheet(
    "Mueller      Otto       1 Jan 1869 Arzis",
    "Weber        Emma       1 Jan 1872 Arzis",
    ["Karl       1 Jan 1892 Arzis"],
)


def _person(graph: PersonGraph, given: str, surname: str):
    return next(
        (p for p in graph.people()
         if p.primary_given == given and p.primary_surname == surname),
        None,
    )


def _parent_ids(graph: PersonGraph, child) -> set[str]:
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == child.id
    }


def _build_graph(doc_b: str | None = None) -> PersonGraph:
    graph = PersonGraph()
    _replay(graph, "Sterbweiderich", "Mueller", _DOC_A_DATELESS, _URL_A)
    if doc_b is not None:
        _replay(graph, "Otto", "Mueller", doc_b, _URL_B)
    return graph


# ---------------------------------------------------------------------------
# The acceptance case
# ---------------------------------------------------------------------------


def test_impossible_parent_child_edge_is_withheld_when_the_date_arrives(caplog):
    graph = _build_graph(_DOC_B_IMPOSSIBLE)

    father = _person(graph, "Sterbweiderich", "Mueller")
    mother = _person(graph, "Anna", "Weber")
    otto = _person(graph, "Otto", "Mueller")
    assert father is not None and mother is not None and otto is not None

    # INV-03: the person is KEPT, with the birth data the later document
    # stated -- the guard rejects the edge, never the person.
    assert otto.birth_year == "1 Jan 1863"

    assert father.id not in _parent_ids(graph, otto), (
        "the impossible father edge must be withheld"
    )
    assert mother.id in _parent_ids(graph, otto), (
        "the mother has no stated birth data, so her edge is untouched"
    )

    # The withholding note names the measured birth gap, on both endpoints.
    for person in (otto, father):
        assert any(
            "birth-year gap of 7y" in note and "below the plausible minimum" in note
            for note in person.notes
        ), f"the withheld edge must name the birth gap on {person.display_name()}"


def test_withholding_is_logged_as_a_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="test_crawl_impossible_parent_child"):
        _build_graph(_DOC_B_IMPOSSIBLE)
    assert any(
        "Withholding parent-child edge" in record.getMessage()
        and "birth-year gap of 7y" in record.getMessage()
        for record in caplog.records
    )


# ---------------------------------------------------------------------------
# Non-vacuity controls: plausible gaps keep the edge, absence is not proof
# ---------------------------------------------------------------------------


def test_a_child_dated_thirteen_years_after_the_father_keeps_the_edge():
    graph = _build_graph(_DOC_B_THIRTEEN_YEARS)
    father = _person(graph, "Sterbweiderich", "Mueller")
    otto = _person(graph, "Otto", "Mueller")
    assert father is not None and otto is not None
    assert otto.birth_year == "1 Jan 1869"
    assert father.id in _parent_ids(graph, otto), (
        "a 13-year gap is above the plausible minimum and must keep the edge"
    )


def test_a_dateless_child_keeps_the_edge():
    graph = _build_graph(None)
    father = _person(graph, "Sterbweiderich", "Mueller")
    otto = _person(graph, "Otto", "Mueller")
    assert father is not None and otto is not None
    assert otto.birth_year is None
    assert father.id in _parent_ids(graph, otto), (
        "absence of a birth date is not a contradiction"
    )


# ---------------------------------------------------------------------------
# Census counter: the measured record
# ---------------------------------------------------------------------------


def _people_row(person_id: str, given: str, surname: str, birth_year: str) -> dict[str, str]:
    return {
        "id": person_id,
        "given_name": given,
        "surname": surname,
        "birth_year": birth_year,
    }


def _parent_child_row(parent_id: str, child_id: str) -> dict[str, str]:
    return {
        "person_a_id": parent_id,
        "person_b_id": child_id,
        "relation_type": "parent-child",
    }


def test_census_counts_the_impossible_gap_when_present_and_zero_after_the_fix():
    # Positive (pre-fix) shape, using the fixture's own stated years: the
    # father b.1856 and the child b.1863 are 7 years apart -> one defect.
    people = [
        _people_row("f", "Sterbweiderich", "Mueller", "1 Jan 1856"),
        _people_row("c", "Otto", "Mueller", "1 Jan 1863"),
        _people_row("c13", "Otto", "Mueller", "1 Jan 1869"),
        _people_row("c_dateless", "Otto", "Mueller", ""),
    ]
    relationships = [
        _parent_child_row("f", "c"),
        _parent_child_row("f", "c13"),
        _parent_child_row("f", "c_dateless"),
    ]
    result = census_script.census(people, relationships)
    assert result.impossible_parent_child_gap == 1, (
        "both endpoints dated and parent younger than 12 at the birth counts; "
        "the 13-year gap and the dateless child do not"
    )
    assert "impossible_parent_child_gap: 1" in census_script.format_report(result)

    # After the fix: the fixture graph carries no impossible edge, so the
    # census over its own rows reports zero.
    graph = _build_graph(_DOC_B_IMPOSSIBLE)
    fixed_people = [
        _people_row(p.id, p.primary_given, p.primary_surname, p.birth_year or "")
        for p in graph.people()
    ]
    fixed_relationships = [
        _parent_child_row(rel.person_a, rel.person_b)
        for rel in graph.relationships() if rel.type == "parent-child"
    ]
    fixed = census_script.census(fixed_people, fixed_relationships)
    assert fixed.impossible_parent_child_gap == 0
