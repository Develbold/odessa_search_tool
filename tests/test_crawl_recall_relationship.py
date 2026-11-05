"""Reproduction of R083's dropped-relationship extraction gap: a sibling
edge between two already-present people is never stored from a columnar
vital register.

Root cause (``odessa_tool/registers.py``: ``register_candidates``): the
register parser is subject-relative (INV-01) and emits exactly two
fact classes per parsed document -- the crawl subject's OWN register row
(a ``PersonFact``), and that row's ``ParentChildFact`` pairs
(``father -> subject`` / ``mother -> subject``) plus each parent's
column-stated sex ``PersonFact``.  It never emits a ``RelationCandidate``
of any type: there is no sibling (or spouse) emission path at all.  Two
children who share the same Father and Mother cells therefore both become
nodes -- each is a person fact, and each gets parent-child edges to the
shared parents -- but no ``sibling`` edge is ever stored between them,
even though the register document's data (the shared parentage) was fully
extracted.  A missing-person recall filed as "Gustav Steinmark, sibling
of Karl Steinmark" consequently classifies ``still_missing``: the replayed
graph carries both siblings and both parents, but not the sibling edge.

The register here is entirely synthetic: all names are drawn from
``SYNTHETIC_POOL`` (scripts/scan_personal_data.py) and carry no real
personal data.  The fixed-width column grid and the Father/Mother cell
shapes are the same as ``tests/test_review_harness.py``'s committed
``_reg_row`` fixture.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_recall_relationship")

_URL = "https://example.invalid/reg_siblings.txt"


def _reg_row(last_first: str, date: str, place: str, father: str, mother: str,
             film: str = "2766533/1 14") -> str:
    """One fixed-width register row on the committed column grid."""
    return f"{last_first:<30}{date:<12}{place:<15}{father:<16}{mother:<25}{film}"


# A columnar vital register with the required minimum of 5 data rows.
# Four Steinmark children share the same parents (Sterbweiderich + Christiana
# Quellenfeld): Karl, Gustav, Heinrich and Wilhelm are therefore siblings.
# Christiana's own row names her father (Peter), so she is a node too.
REG_SIBLINGS_TEXT = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date         Year Place      Father          "
    "Mother                   Film/It\n"
    + _reg_row("Steinmark, Karl", "20 Oct 1904", "Neu Arcis", "Sterbweiderich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Gustav", "18 Jan 1908", "Neu Arcis", "Sterbweiderich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Heinrich", "5 Apr 1902", "Neu Arcis", "Sterbweiderich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Wilhelm", "9 Sep 1906", "Neu Arcis", "Sterbweiderich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Quellenfeld, Christiana", "23 Jun 1881", "Neu Arcis", "Peter", "") + "\n"
)


def _replay(subjects: list[tuple[str, str]]) -> PersonGraph:
    """Rebuild the graph through the real engine seam (``crawl.process_search_hit``,
    queue-less) over the register, one subject per call -- the same
    cross-product shape ``review_replay.replay_graph`` uses."""
    graph = PersonGraph()
    variant_table = load_variant_table()
    for given, surname in subjects:
        person = graph.get_or_create_person(given, surname, variant_table, 0)
        crawl.process_search_hit(
            graph, person, given, surname, REG_SIBLINGS_TEXT, _URL, 0,
            config=None, variant_table=variant_table, logger=_LOG, queue=None,
        )
    return graph


def _person_by_name(graph: PersonGraph, name: tuple[str, str]):
    return next(
        (p for p in graph.people() if (p.primary_given, p.primary_surname) == name),
        None,
    )


# ---------------------------------------------------------------------------
# Honesty precondition (must pass today): both siblings and their shared
# parents are already nodes with parent-child edges -- the gap is the
# sibling edge alone, never the people.
# ---------------------------------------------------------------------------

def test_register_siblings_both_become_nodes_with_shared_parent_edges():
    """Karl and Gustav are both nodes and each carries parent-child edges
    to the shared parents Sterbweiderich and Christiana -- proving the register
    document data WAS extracted.  Only the sibling edge is absent."""
    graph = _replay([
        ("Karl", "Steinmark"), ("Gustav", "Steinmark"),
        ("Heinrich", "Steinmark"), ("Wilhelm", "Steinmark"),
        ("Christiana", "Quellenfeld"),
    ])
    karl = _person_by_name(graph, ("Karl", "Steinmark"))
    gustav = _person_by_name(graph, ("Gustav", "Steinmark"))
    Sterbweiderich = _person_by_name(graph, ("Sterbweiderich", "Steinmark"))
    christiana = _person_by_name(graph, ("Christiana", "Quellenfeld"))
    assert karl is not None and gustav is not None, "both siblings must be nodes"
    assert Sterbweiderich is not None and christiana is not None, "shared parents must be nodes"

    def parents_of(child):
        return {
            graph.get_person(r.person_a).primary_given
            for r in graph.relationships()
            if r.type == "parent-child" and r.person_b == child.id
        }

    assert "Sterbweiderich" in parents_of(karl) and "Christiana" in parents_of(karl)
    assert "Sterbweiderich" in parents_of(gustav) and "Christiana" in parents_of(gustav)


# ---------------------------------------------------------------------------
# Reproduction (xfail): the sibling edge itself is dropped.
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    strict=True,
    reason="R083 sibling-edge gap: registers.register_candidates emits only the "
    "subject's own row and its parent-child facts plus parent sex facts -- there "
    "is no sibling (or spouse) emission path, so two register rows sharing the "
    "same Father and Mother cells both become nodes but never get a sibling edge "
    "stored between them",
)
def test_register_siblings_have_a_sibling_edge():
    """Karl and Gustav, children of the same parents in one register, must
    have a ``sibling`` edge between them -- today the register parser never
    derives it, so the edge is dropped while both people stay present."""
    graph = _replay([
        ("Karl", "Steinmark"), ("Gustav", "Steinmark"),
        ("Heinrich", "Steinmark"), ("Wilhelm", "Steinmark"),
        ("Christiana", "Quellenfeld"),
    ])
    karl = _person_by_name(graph, ("Karl", "Steinmark"))
    gustav = _person_by_name(graph, ("Gustav", "Steinmark"))
    sibling = next(
        (r for r in graph.relationships()
         if r.type == "sibling" and {r.person_a, r.person_b} == {karl.id, gustav.id}),
        None,
    )
    assert sibling is not None, (
        "Expected a sibling edge between Karl and Gustav (shared parents "
        "Sterbweiderich + Christiana in one register), but none was stored."
    )
