"""R083 regression suite: the columnar vital register must derive the
relationship edges its Father/Mother columns state, so a missing-person
recall closes against a stored edge between two already-present people.

The gap (``odessa_tool/registers.py``: ``register_candidates``) was that
the register parser is subject-relative (INV-01) and emitted only the
crawl subject's OWN register row (a ``PersonFact``) and that row's
``ParentChildFact`` pairs (``father -> subject`` / ``mother -> subject``)
plus each parent's column-stated sex ``PersonFact`` -- never a
``RelationCandidate`` of any type, so there was no sibling (or spouse)
emission path.  Two children who share the same Father and Mother cells
therefore both became nodes and each got parent-child edges to the shared
parents, but no ``sibling`` edge was ever stored between them.  The fix
derives two subject-relative edges from the shared cells:

* ``sibling`` -- two rows sharing the same resolved father AND mother are
  full siblings; the subject's own row names its parent pair, and every
  OTHER row sharing that pair is a sibling of the subject.
* ``spouse`` -- the father and mother a row names are a couple; when the
  SUBJECT appears as a parent cell (father or mother), the other parent is
  the subject's spouse.

Every name below is drawn from ``SYNTHETIC_POOL``
(scripts/scan_personal_data.py) and carries no real personal data.  The
fixed-width column grid and the Father/Mother cell shapes are the same as
``tests/test_review_harness.py``'s committed ``_reg_row`` fixture.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, registers
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_recall_relationship")

_URL = "https://example.invalid/reg_siblings.txt"


def _reg_row(last_first: str, date: str, place: str, father: str, mother: str,
             film: str = "2766533/1 14") -> str:
    """One fixed-width register row on the committed column grid."""
    return f"{last_first:<30}{date:<12}{place:<15}{father:<16}{mother:<25}{film}"


def _reg_doc(rows: list[str]) -> str:
    """A columnar register document (5+ data rows) from fixed-width rows."""
    return (
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
        "\n"
        "Last, First                   Date         Year Place      Father          "
        "Mother                   Film/It\n"
        + "\n".join(rows) + "\n"
    )


# A columnar vital register with the required minimum of 5 data rows.
# Four Steinmark children share the same parents (Sterbweiderich + Christiana
# Quellenfeld): Karl, Gustav, Heinrich and Wilhelm are therefore siblings.
# Christiana's own row names her father (Peter), so she is a node too.
REG_SIBLINGS_TEXT = _reg_doc([
    _reg_row("Steinmark, Karl", "20 Oct 1904", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Gustav", "18 Jan 1908", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Heinrich", "5 Apr 1902", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Wilhelm", "9 Sep 1906", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Quellenfeld, Christiana", "23 Jun 1881", "Neu Arcis", "Peter", ""),
])

# The same columnar shape, a DIFFERENT family: four Mueller children share
# Johann + Elisabeth Weber, so Hans/Heinrich/Otto/Karl are siblings. Elisabeth's
# own row names her father (Georg). Proves the sibling derivation is driven
# by the shared Father/Mother cells, not by the reproduction's names.
REG_SECOND_FAMILY_TEXT = _reg_doc([
    _reg_row("Mueller, Hans", "11 Feb 1903", "Neu Arcis", "Johann",
             "Weber, Elisabeth"),
    _reg_row("Mueller, Heinrich", "17 Jul 1907", "Neu Arcis", "Johann",
             "Weber, Elisabeth"),
    _reg_row("Mueller, Otto", "2 May 1901", "Neu Arcis", "Johann",
             "Weber, Elisabeth"),
    _reg_row("Mueller, Karl", "8 Nov 1905", "Neu Arcis", "Johann",
             "Weber, Elisabeth"),
    _reg_row("Weber, Elisabeth", "14 Mar 1880", "Neu Arcis", "Georg", ""),
])

# Same surname, DIFFERENT parents: Otto Steinmark shares the family surname
# but his father is Wilhelm and his mother Anna Mueller -- a different
# couple from Sterbweiderich + Christiana. Karl and Otto must NOT get a sibling
# edge (a shared surname alone is not parentage).
REG_DIFFERENT_PARENTS_TEXT = _reg_doc([
    _reg_row("Steinmark, Karl", "20 Oct 1904", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Otto", "12 Mar 1909", "Neu Arcis", "Wilhelm",
             "Mueller, Anna"),
    _reg_row("Steinmark, Heinrich", "5 Apr 1902", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Wilhelm", "9 Sep 1906", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Mueller, Anna", "3 Feb 1885", "Neu Arcis", "Peter", ""),
])

# Every row names a father but no mother: there is no couple to derive a
# spouse edge from, and the children's shared father alone is not enough
# to assert full siblinghood (the mother cell is empty, so no parent pair
# resolves).
REG_SINGLE_PARENT_TEXT = _reg_doc([
    _reg_row("Keller, Anna", "20 Oct 1904", "Neu Arcis", "Peter", ""),
    _reg_row("Keller, Maria", "18 Jan 1908", "Neu Arcis", "Peter", ""),
    _reg_row("Keller, Hans", "5 Apr 1902", "Neu Arcis", "Peter", ""),
    _reg_row("Keller, Heinrich", "9 Sep 1906", "Neu Arcis", "Peter", ""),
    _reg_row("Keller, Otto", "3 Mar 1901", "Neu Arcis", "Peter", ""),
])


def _replay(subjects: list[tuple[str, str]], text: str = REG_SIBLINGS_TEXT) -> PersonGraph:
    """Rebuild the graph through the real engine seam (``crawl.process_search_hit``,
    queue-less) over the register, one subject per call -- the same
    cross-product shape ``review_replay.replay_graph`` uses."""
    graph = PersonGraph()
    variant_table = load_variant_table()
    for given, surname in subjects:
        person = graph.get_or_create_person(given, surname, variant_table, 0)
        crawl.process_search_hit(
            graph, person, given, surname, text, _URL, 0,
            config=None, variant_table=variant_table, logger=_LOG, queue=None,
        )
    return graph


def _person_by_name(graph: PersonGraph, name: tuple[str, str]):
    return next(
        (p for p in graph.people() if (p.primary_given, p.primary_surname) == name),
        None,
    )


def _edge_between(graph: PersonGraph, rel_type: str, a, b):
    """The relationship edge of ``rel_type`` between persons ``a`` and ``b``,
    or None. Sibling/spouse edges are symmetric, so the pair is unordered."""
    return next(
        (r for r in graph.relationships()
         if r.type == rel_type and {r.person_a, r.person_b} == {a.id, b.id}),
        None,
    )


# ---------------------------------------------------------------------------
# Honesty precondition (must pass): both siblings and their shared parents
# are already nodes with parent-child edges -- the gap is the sibling edge
# alone, never the people.
# ---------------------------------------------------------------------------

def test_register_siblings_both_become_nodes_with_shared_parent_edges():
    """Karl and Gustav are both nodes and each carries parent-child edges
    to the shared parents Sterbweiderich and Christiana -- proving the register
    document data WAS extracted.  Only the sibling edge was absent."""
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
# Regression: the formerly-dropped sibling edge now stores.
# ---------------------------------------------------------------------------

def test_register_siblings_have_a_sibling_edge():
    """Karl and Gustav, children of the same parents in one register, now
    carry a ``sibling`` edge between them (the T01 xfail, now green)."""
    graph = _replay([
        ("Karl", "Steinmark"), ("Gustav", "Steinmark"),
        ("Heinrich", "Steinmark"), ("Wilhelm", "Steinmark"),
        ("Christiana", "Quellenfeld"),
    ])
    karl = _person_by_name(graph, ("Karl", "Steinmark"))
    gustav = _person_by_name(graph, ("Gustav", "Steinmark"))
    assert karl is not None and gustav is not None
    assert _edge_between(graph, "sibling", karl, gustav) is not None


def test_register_sibling_edge_generalizes_to_another_family():
    """The sibling derivation is driven by the shared Father/Mother cells,
    not the reproduction's names: a different family (Mueller children of
    Johann + Elisabeth Weber) also gets sibling edges between every pair."""
    graph = _replay([
        ("Hans", "Mueller"), ("Heinrich", "Mueller"),
        ("Otto", "Mueller"), ("Karl", "Mueller"),
        ("Elisabeth", "Weber"),
    ], text=REG_SECOND_FAMILY_TEXT)
    hans = _person_by_name(graph, ("Hans", "Mueller"))
    heinrich = _person_by_name(graph, ("Heinrich", "Mueller"))
    otto = _person_by_name(graph, ("Otto", "Mueller"))
    karl = _person_by_name(graph, ("Karl", "Mueller"))
    assert hans is not None and heinrich is not None and otto is not None and karl is not None
    for other in (heinrich, otto, karl):
        assert _edge_between(graph, "sibling", hans, other) is not None


def test_register_spouse_edge_from_a_parents_perspective():
    """The father and mother a row names are a couple. Replaying the
    parents as subjects (Sterbweiderich, then Christiana) stores a ``spouse``
    edge between them -- derived from the child rows' Father/Mother cells,
    i.e. from another (the child's) perspective, per INV-01 only when the
    subject is one of the two spouses."""
    graph = _replay([("Sterbweiderich", "Steinmark"), ("Christiana", "Quellenfeld")])
    Sterbweiderich = _person_by_name(graph, ("Sterbweiderich", "Steinmark"))
    christiana = _person_by_name(graph, ("Christiana", "Quellenfeld"))
    assert Sterbweiderich is not None and christiana is not None
    assert _edge_between(graph, "spouse", Sterbweiderich, christiana) is not None


# ---------------------------------------------------------------------------
# Negative guards: the fix must not fabricate an edge the data does not state.
# ---------------------------------------------------------------------------

def test_register_does_not_fabricate_a_sibling_edge_for_different_parents():
    """Two same-surname people with DIFFERENT parents are not siblings: a
    shared family surname alone is not parentage, so no sibling edge."""
    graph = _replay([
        ("Karl", "Steinmark"), ("Otto", "Steinmark"),
        ("Heinrich", "Steinmark"), ("Wilhelm", "Steinmark"),
        ("Anna", "Mueller"),
    ], text=REG_DIFFERENT_PARENTS_TEXT)
    karl = _person_by_name(graph, ("Karl", "Steinmark"))
    otto = _person_by_name(graph, ("Otto", "Steinmark"))
    assert karl is not None and otto is not None
    assert _edge_between(graph, "sibling", karl, otto) is None
    # Sanity: Karl still has a sibling edge to a genuine sibling.
    heinrich = _person_by_name(graph, ("Heinrich", "Steinmark"))
    assert _edge_between(graph, "sibling", karl, heinrich) is not None


def test_register_does_not_fabricate_a_spouse_edge_without_a_couple():
    """A register whose rows name a father but no mother states no couple,
    so replaying a parent as subject derives no spouse edge (and no full
    sibling edge, since the mother cell is empty)."""
    graph = _replay([("Peter", "Keller"), ("Anna", "Keller")], text=REG_SINGLE_PARENT_TEXT)
    peter = _person_by_name(graph, ("Peter", "Keller"))
    anna = _person_by_name(graph, ("Anna", "Keller"))
    assert peter is not None and anna is not None
    assert _edge_between(graph, "spouse", peter, anna) is None
    # The children share only a father; no full-sibling pair resolves.
    sibling_edges = [r for r in graph.relationships() if r.type == "sibling"]
    assert sibling_edges == []


# ---------------------------------------------------------------------------
# M022/S06 review regression: a parent need not have a register name row.
# ---------------------------------------------------------------------------


def test_register_spouse_candidates_for_parent_cell_only_subjects():
    """Sterbweiderich has no name row in REG_SIBLINGS_TEXT: he occurs only in
    his children's Father cells.  That must still be enough to emit the
    spouse candidate to Christiana; Christiana's own-row presence is not
    what proves the father-side derivation."""
    result = registers.register_candidates(
        REG_SIBLINGS_TEXT, "Sterbweiderich", "Steinmark", _URL,
    )
    spouses = [c for c in result.candidates if c.relation_type == "spouse"]
    assert [(c.raw_name, c.pattern_name) for c in spouses] == [
        ("Christiana Quellenfeld", "register_spouse")
    ]
    # No name row means no subject vital/parent facts, but the relationship
    # evidence in the parent cells remains available to this subject.
    assert result.person_facts == []
    assert result.parent_child_facts == []


def test_register_spouse_candidate_for_mother_cell_only_subject():
    """The symmetric parent-cell-only case: neither parent has a name row,
    yet the mother cell alone still derives the stated couple."""
    text = _reg_doc([
        _reg_row("Steinmark, Karl", "20 Oct 1904", "Neu Arcis", "Sterbweiderich",
                 "Quellenfeld, Christiana"),
        _reg_row("Steinmark, Gustav", "18 Jan 1908", "Neu Arcis", "Sterbweiderich",
                 "Quellenfeld, Christiana"),
        _reg_row("Steinmark, Heinrich", "5 Apr 1902", "Neu Arcis", "Sterbweiderich",
                 "Quellenfeld, Christiana"),
        _reg_row("Steinmark, Wilhelm", "9 Sep 1906", "Neu Arcis", "Sterbweiderich",
                 "Quellenfeld, Christiana"),
        _reg_row("Steinmark, Emma", "3 Jul 1910", "Neu Arcis", "Sterbweiderich",
                 "Quellenfeld, Christiana"),
    ])
    result = registers.register_candidates(
        text, "Christiana", "Quellenfeld", _URL,
    )
    spouses = [c for c in result.candidates if c.relation_type == "spouse"]
    assert [(c.raw_name, c.pattern_name) for c in spouses] == [
        ("Sterbweiderich Steinmark", "register_spouse")
    ]


def test_register_does_not_emit_a_self_spouse_candidate():
    """A malformed row naming the same resolved person in both parent
    columns does not state a couple between two people.  The relationship
    index must withhold the pair rather than manufacture a self edge."""
    text = _reg_doc([
        _reg_row(f"Steinmark, {given}", "20 Oct 1904", "Neu Arcis",
                 "Sterbweiderich", "Steinmark, Sterbweiderich")
        for given in ("Karl", "Gustav", "Heinrich", "Wilhelm", "Emma")
    ])
    result = registers.register_candidates(
        text, "Sterbweiderich", "Steinmark", _URL,
    )
    assert [c for c in result.candidates if c.relation_type == "spouse"] == []
