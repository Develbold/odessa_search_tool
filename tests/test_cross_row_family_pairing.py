"""M097/S02 (R189): a family may not pair a father cell from one register
row with a mother cell quoted from a different row.

A register row states a child and its parents in independent cells.  When the
crawl reaches a child through two DIFFERENT rows -- one row's father cell and
another row's mother cell -- the graph holds a father edge and a mother edge
whose source rows never state that pair together.  ``PersonGraph.families()``
used to union every recorded parent of a child into one inferred FAM, so the
export showed a "frankenstein" couple: the father quoted from row A married
to the mother quoted from row B, with their child.

The rule this suite pins: an inferred family may connect two parents only when
they co-occur in one source scope (the same register row, or the same family
sheet block) or are already a recorded spouse pair.  A cross-row pair is
refused; both Person nodes and both parent-child edges survive (INV-03 -- the
edge grouping is refused, never the person), and each row's own parent still
gets its own family.

Shapes:

* Cross-row, through the REAL engine seam (``crawl.process_search_hit`` over
  two columnar register documents): ``Friedrich Steinmark`` (row A's father
  cell) and ``Christiana Dornfeld`` (row B's mother cell) both parent the same
  ``Lydia Steinmark``.  No family may pair the two; each parent keeps a
  single-parent family with the child.
* Same-row control (direct graph): two parents recorded from one source
  scope still form one family, so the guard narrows only the cross-row case.
* Recorded-spouse control (direct graph): parents whose edges come from
  different scopes are a couple when the graph records their marriage, so the
  independent spouse evidence keeps them together.
* Rollback: ``cross_row_family_guard = False`` restores the pre-fix family
  exactly (the cross-row pair is grouped again).
* Wiring: the default-on ``CrawlConfig`` field and its ``--no-...`` CLI
  rollback flag.

Every surname/given name is drawn from the committed synthetic pool (INV-05);
all transport is stubbed and the on-disk cache is disabled.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.cli import build_arg_parser
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_cross_row_family_pairing")

_URL_ROW_A = "https://example.invalid/cross-row-father-register.txt"
_URL_ROW_B = "https://example.invalid/cross-row-mother-register.txt"

_FATHER = ("Friedrich", "Steinmark")       # row A's father cell
_MOTHER = ("Christiana", "Dornfeld")       # row B's mother cell
_CHILD = ("Lydia", "Steinmark")


def _reg_row(last_first: str, date: str, place: str, father: str,
             mother: str, film: str = "2766533/1 14") -> str:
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


_CHILD_ROWS = (
    ("Steinmark, Lydia", "20 Oct 1904"),
    ("Steinmark, Magdalene", "18 Jan 1908"),
    ("Steinmark, Pauline", "25 Oct 1909"),
    ("Steinmark, Emma", "3 Jul 1910"),
    ("Steinmark, Otto", "9 Sep 1906"),
)

# Row A: the father cell is Friedrich; its mother cell names Quellenfeld
# Christiana.  Row B: its father cell names Michael; the mother cell is
# Dornfeld Christiana.  Replaying Friedrich over A and Christiana Dornfeld
# over B gives Lydia one father edge from each row's own document, never a row
# that states Friedrich + Christiana Dornfeld together.
_DOC_ROW_A = _reg_doc([
    _reg_row(name, date, "Neu Arcis", "Friedrich", "Quellenfeld, Christiana")
    for name, date in _CHILD_ROWS
])
_DOC_ROW_B = _reg_doc([
    _reg_row(name, date, "Neu Arcis", "Michael", "Dornfeld, Christiana")
    for name, date in _CHILD_ROWS
])


def _replay(
    doc: str, url: str, subject: tuple[str, str], *, guard: bool = True,
) -> PersonGraph:
    """Drive the real engine seam (``crawl.process_search_hit``, queue-less)
    once for one subject/document pair, with the guard flag on the graph."""
    graph = PersonGraph(cross_row_family_guard=guard)
    variant_table = load_variant_table()
    given, surname = subject
    person = graph.get_or_create_person(given, surname, variant_table, 0)
    crawl.process_search_hit(
        graph, person, given, surname, doc, url, 0,
        config=None, variant_table=variant_table, logger=_LOG, queue=None,
    )
    return graph


def _two_row_graph(*, guard: bool = True) -> PersonGraph:
    """Replay row A's father and row B's mother into one graph."""
    graph = _replay(_DOC_ROW_A, _URL_ROW_A, _FATHER, guard=guard)
    variant_table = load_variant_table()
    given, surname = _MOTHER
    person = graph.get_or_create_person(given, surname, variant_table, 0)
    crawl.process_search_hit(
        graph, person, given, surname, _DOC_ROW_B, _URL_ROW_B, 0,
        config=None, variant_table=variant_table, logger=_LOG, queue=None,
    )
    return graph


def _person(graph: PersonGraph, name: tuple[str, str]):
    given, surname = name
    matches = [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]
    assert len(matches) == 1, f"expected exactly one {given} {surname}, got {len(matches)}"
    return matches[0]


def _families_with_child(graph: PersonGraph, child_id: str):
    return [fam for fam in graph.families() if child_id in fam.child_ids]


def _parent_pair(fam) -> set[str]:
    return {pid for pid in (fam.husb_id, fam.wife_id) if pid is not None}


# ---------------------------------------------------------------------------
# Shape 1: the cross-row pair never becomes one family
# ---------------------------------------------------------------------------

def test_cross_row_father_and_mother_never_share_a_family():
    graph = _two_row_graph()

    father = _person(graph, _FATHER)
    mother = _person(graph, _MOTHER)
    child = _person(graph, _CHILD)

    # INV-03: both parents and the child keep their nodes.
    assert father.id != mother.id
    assert child.id not in (father.id, mother.id)

    # No exported family pairs the row-A father cell with the row-B mother
    # cell, with or without the child.
    for fam in graph.families():
        parents = _parent_pair(fam)
        assert not ({father.id, mother.id} <= parents), (
            f"family {fam.id} paired a father cell from one row with a mother "
            "cell from another; the two rows never state that pair"
        )
        if child.id in fam.child_ids:
            assert not ({father.id, mother.id} <= parents), (
                f"family {fam.id} combined the cross-row parents under the child"
            )

    # Each row's own parent still parents the child in its own family: the
    # refusal rejects the pairing, never the parent edge (INV-03).
    child_families = _families_with_child(graph, child.id)
    assert any(father.id in _parent_pair(fam) for fam in child_families), (
        "the father edge must still project into a family with the child"
    )
    assert any(mother.id in _parent_pair(fam) for fam in child_families), (
        "the mother edge must still project into a family with the child"
    )


def test_rollback_flag_restores_the_pre_fix_cross_row_family():
    guarded = _two_row_graph()
    rolled_back = _two_row_graph(guard=False)

    guarded_father = _person(guarded, _FATHER)
    guarded_mother = _person(guarded, _MOTHER)
    rolled_father = _person(rolled_back, _FATHER)
    rolled_mother = _person(rolled_back, _MOTHER)

    guarded_pairs = {
        frozenset(_parent_pair(fam)) for fam in guarded.families()
        if guarded_father.id in _parent_pair(fam) and guarded_mother.id in _parent_pair(fam)
    }
    assert not guarded_pairs, (
        "the default-on guard must never pair the cross-row parents"
    )

    rolled_back_pairs = [
        fam for fam in rolled_back.families()
        if {rolled_father.id, rolled_mother.id} <= _parent_pair(fam)
    ]
    assert rolled_back_pairs, (
        "the rollback must restore the pre-M097 cross-row family exactly"
    )
    assert any(
        _person(rolled_back, _CHILD).id in fam.child_ids
        for fam in rolled_back_pairs
    ), "the rollback family must carry the child the two rows name"


# ---------------------------------------------------------------------------
# Shape 2 (control): same-row parents still form one family
# ---------------------------------------------------------------------------

def _graph_with_parent_edges(
    parent_edges: list[tuple[str, str, str]],
    *,
    spouse: tuple[str, str] | None = None,
    guard: bool = True,
) -> PersonGraph:
    """A minimal graph: (parent name, child name, source-scope text) edges."""
    graph = PersonGraph(cross_row_family_guard=guard)
    variant_table = load_variant_table()

    def person(name: str):
        given, surname = name.split(" ", 1)
        return graph.get_or_create_person(given, surname, variant_table, 0)

    for parent_name, child_name, scope in parent_edges:
        parent = person(parent_name)
        child = person(child_name)
        graph.add_relationship(Relationship(
            type="parent-child",
            person_a=parent.id,
            person_b=child.id,
            confidence=0.85,
            evidence=Evidence(
                document_url="https://example.invalid/synthetic.txt",
                search_name="",
                category="",
                snippet_text=scope,
                pattern_name="family_sheet_parent_child_fact",
            ),
        ))
    if spouse is not None:
        a = person(spouse[0])
        b = person(spouse[1])
        graph.add_relationship(Relationship(
            type="spouse",
            person_a=a.id,
            person_b=b.id,
            confidence=0.85,
            evidence=Evidence(
                document_url="https://example.invalid/synthetic.txt",
                search_name="",
                category="",
                snippet_text="husband: Steinmark Friedrich\nwife: Dornfeld Christiana",
                pattern_name="family_sheet_spouse",
            ),
        ))
    return graph


def test_same_row_parents_still_form_one_family():
    scope = "husband: Steinmark Friedrich\nwife: Dornfeld Christiana\nchildren: Steinmark Lydia"
    graph = _graph_with_parent_edges([
        ("Friedrich Steinmark", "Lydia Steinmark", scope),
        ("Christiana Dornfeld", "Lydia Steinmark", scope),
    ])
    father = _person(graph, ("Friedrich", "Steinmark"))
    mother = _person(graph, ("Christiana", "Dornfeld"))
    child = _person(graph, ("Lydia", "Steinmark"))

    fams = _families_with_child(graph, child.id)
    assert len(fams) == 1, (
        "parents quoted from ONE source scope must stay one family"
    )
    assert {father.id, mother.id} == _parent_pair(fams[0]), (
        "the same-row father and mother must be the family's two parents"
    )


def test_recorded_spouse_pair_is_kept_even_across_rows():
    graph = _graph_with_parent_edges(
        [
            ("Friedrich Steinmark", "Lydia Steinmark", "row A"),
            ("Christiana Dornfeld", "Lydia Steinmark", "row B"),
        ],
        spouse=("Friedrich Steinmark", "Christiana Dornfeld"),
    )
    father = _person(graph, ("Friedrich", "Steinmark"))
    mother = _person(graph, ("Christiana", "Dornfeld"))
    child = _person(graph, ("Lydia", "Steinmark"))

    fams = _families_with_child(graph, child.id)
    assert any(
        {father.id, mother.id} <= _parent_pair(fam) for fam in fams
    ), (
        "an independently recorded marriage is the pair's own evidence; the "
        "cross-row grouping guard must not dissolve it"
    )


# ---------------------------------------------------------------------------
# Shape 3: the default-on field rollback and its CLI flag
# ---------------------------------------------------------------------------

def test_config_default_is_on_and_cli_flag_rolls_back():
    assert CrawlConfig(
        given_name="Lydia", surname="Steinmark", contact="test@example.invalid",
    ).cross_row_family_guard is True

    parser = build_arg_parser()
    defaults = parser.parse_args([])
    rolled_back = parser.parse_args(["--no-cross-row-family-guard"])

    assert defaults.cross_row_family_guard is True
    assert rolled_back.cross_row_family_guard is False
