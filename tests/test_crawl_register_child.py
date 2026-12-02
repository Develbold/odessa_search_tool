"""M036/S02 regression suite: the columnar vital register's parent->child
derivation must reach the CRAWL level, not just the parser.

``registers.register_candidates`` (S01) emits the row's NAME cell as a
``register_child`` ``RelationCandidate`` when the crawl subject appears as
that row's Father or Mother cell -- the child named only in a parent's
register row, never in a row of its own.  The parser-level proof lives in
``tests/test_registers.py``; this suite proves the engine consequence: a
parent-cell subject actually MINTS the child node and stores the
parent-child edge through ``crawl.process_search_hit`` (queue-less), which
is what makes the child appear in the GEDCOM export and the review
explorer.  Without that, a child reachable only through its parents stays
invisible to the crawl (the motivating real-world recall shape is a child
who was filed as missing and could only be found this way).

The fixture is a birth register whose five children all share the same
Father + Mother cells, and in which NEITHER parent has a name row of its
own -- both occur only as parents.  Every name below is drawn from
``SYNTHETIC_POOL`` (scripts/scan_personal_data.py) and carries no real
personal data.  The fixed-width ``_reg_row``/``_reg_doc`` helpers and the
register header are the ones already proven to parse and emit
``register_child``/``register_spouse`` in
``tests/test_crawl_recall_relationship.py``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, registers
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship, SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_register_child")

_URL = "https://example.invalid/reg_children.txt"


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


# Five children of Friedrich Steinmark + Christiana Quellenfeld.  NEITHER
# parent has a name row: Friedrich and Christiana occur only in the
# Father/Mother cells, which is exactly the shape the parent->child
# derivation exists for (a child whose only trace is a parent's row).
REG_CHILDREN_TEXT = _reg_doc([
    _reg_row("Steinmark, Lydia", "20 Oct 1904", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Magdalene", "18 Jan 1908", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Pauline", "25 Oct 1909", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Emma", "3 Jul 1910", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Otto", "9 Sep 1906", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
])

_FATHER = ("Friedrich", "Steinmark")
_MOTHER = ("Christiana", "Quellenfeld")
_LYDIA = ("Lydia", "Steinmark")


def _replay(subjects: list[tuple[str, str]], text: str = REG_CHILDREN_TEXT) -> PersonGraph:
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


def _directed_edge(graph: PersonGraph, rel_type: str, parent, child):
    """The relationship edge of ``rel_type`` pointing parent -> child, or None.

    Parent-child edges are directed (``graph.build_relationship`` puts the
    parent in ``person_a`` and the child in ``person_b``), so unlike the
    symmetric sibling/spouse helper this one asserts direction.
    """
    return next(
        (r for r in graph.relationships()
         if r.type == rel_type and r.person_a == parent.id and r.person_b == child.id),
        None,
    )


def _register_child_candidates(given: str, surname: str):
    """The ``register_child`` candidates the parser derives for one subject."""
    result = registers.register_candidates(REG_CHILDREN_TEXT, given, surname, _URL)
    return [c for c in result.candidates if c.pattern_name == "register_child"]


# ---------------------------------------------------------------------------
# The crawl-level consequence: a parent-cell subject mints the child node.
# ---------------------------------------------------------------------------

def test_parent_cell_subject_mints_the_child_node():
    """Replaying Friedrich Steinmark alone -- a father cell in every row and
    no name row of his own -- must mint Lydia Steinmark as a node, carrying
    HER row's birth year, not the subject's (the subject states none)."""
    graph = _replay([_FATHER])
    friedrich = _person_by_name(graph, _FATHER)
    lydia = _person_by_name(graph, _LYDIA)
    assert friedrich is not None, "the replayed subject must be a node"
    assert lydia is not None, "a child named only in a parent's row must become a node"
    assert lydia.birth_year == "20 Oct 1904"
    assert friedrich.birth_year is None, "the subject's own row states no birth data"


def test_parent_cell_subject_stores_a_parent_child_edge():
    """The child node must be LINKED: a parent-child edge with the subject in
    ``person_a`` (parent) and the child in ``person_b`` -- the edge the
    GEDCOM FAM structure and the review explorer read."""
    graph = _replay([_FATHER])
    friedrich = _person_by_name(graph, _FATHER)
    lydia = _person_by_name(graph, _LYDIA)
    assert friedrich is not None and lydia is not None
    edge = _directed_edge(graph, "parent-child", friedrich, lydia)
    assert edge is not None, "the derived child must carry a parent-child edge from the subject"
    assert edge.person_a == friedrich.id
    assert edge.person_b == lydia.id


def test_both_parent_cells_derive_edges_to_the_child():
    """The mother column derives the same relation independently: replaying
    Friedrich AND Christiana gives Lydia parent-child edges to BOTH parents,
    which is what a later recall of the child needs to resolve."""
    graph = _replay([_FATHER, _MOTHER])
    friedrich = _person_by_name(graph, _FATHER)
    christiana = _person_by_name(graph, _MOTHER)
    lydia = _person_by_name(graph, _LYDIA)
    assert friedrich is not None and christiana is not None and lydia is not None
    father_edge = _directed_edge(graph, "parent-child", friedrich, lydia)
    mother_edge = _directed_edge(graph, "parent-child", christiana, lydia)
    assert father_edge is not None, "father cell must derive the edge"
    assert mother_edge is not None, "mother cell must derive the edge"


# ---------------------------------------------------------------------------
# Negative guards (INV-01 subject-relative extraction): the derivation fires
# only when the subject IS the parent, and never for an absent person.
# ---------------------------------------------------------------------------

def test_child_as_subject_emits_no_self_parent_child_edge():
    """Reading the same document as Lydia (a child) must derive no
    parent->child candidate: she is no row's Father/Mother cell, so she is
    never her own parent -- no self edge, no register_child candidate."""
    assert _register_child_candidates(*_LYDIA) == []

    graph = _replay([_LYDIA])
    lydia = _person_by_name(graph, _LYDIA)
    assert lydia is not None
    self_edges = [
        r for r in graph.relationships()
        if r.person_a == lydia.id and r.person_b == lydia.id
    ]
    assert self_edges == [], "a child is not its own parent (INV-01)"


def test_a_non_parent_subject_emits_no_register_child():
    """A subject who is no row's parent (here a name absent from the
    document) derives no register_child candidate and mints no child node."""
    absent = ("Jakob", "Dornfeld")
    assert _register_child_candidates(*absent) == []

    graph = _replay([absent])
    names = {(p.primary_given, p.primary_surname) for p in graph.people()}
    assert names == {absent}, "an absent subject must not pull the register's children in"
    assert _person_by_name(graph, _LYDIA) is None


# ---------------------------------------------------------------------------
# M046/S01: the row's child birth year also validates the parent-couple
# spouse edge. A child's own row can make one named parent impossible; the
# parent-child edge is already rejected, and the parent-couple marriage must
# not survive that same rejection.
# ---------------------------------------------------------------------------

_IMPOSSIBLE_MOTHER_TEXT = _reg_doc([
    _reg_row("Steinmark, Lydia", "16 Oct 1884", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Magdalene", "18 Jan 1886", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Pauline", "25 Oct 1887", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Emma", "3 Jul 1888", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Otto", "9 Sep 1889", "Neu Arcis", "Friedrich",
             "Quellenfeld, Christiana"),
])


def _replay_with_mother_birth_year(mother_birth_year: str):
    """Replay the register with the mother pre-recorded at a chosen birth
    year, as a prior document would have done, then read the father's row."""
    graph = PersonGraph()
    variants = load_variant_table()
    father = graph.get_or_create_person(*_FATHER, variants, 0)
    graph.merge_person_attrs(father.id, birth_year="1850")
    mother = graph.get_or_create_person(*_MOTHER, variants, 0)
    graph.merge_person_attrs(mother.id, birth_year=mother_birth_year)
    crawl.process_search_hit(
        graph, father, *_FATHER, _IMPOSSIBLE_MOTHER_TEXT, _URL, 0,
        config=None, variant_table=variants, logger=_LOG, queue=None,
    )
    return graph, father, mother


def test_impossible_mother_withholds_the_register_parent_couple_spouse_edge():
    """The measured P16 shape: mother b. 1878, register child b. 1884. The
    parent-child edge for that mother is rejected with a 6-year gap, so the
    same row must not marry her to the child's father."""
    graph, father, mother = _replay_with_mother_birth_year("1878")

    assert graph.spouses_of(father.id) == [], (
        "a parent-couple spouse edge contradicted by the row's child birth year must be withheld"
    )
    assert any(
        "register row's child" in note and "below the plausible minimum" in note
        for note in mother.notes
    ), "the impossible mother must carry the reviewable refusal note"
    assert any(
        "register row's child" in note for note in father.notes
    ), "the father must carry the refusal note too"

    # INV-03: the people and the plausible edges stay.
    lydia = _person_by_name(graph, _LYDIA)
    assert lydia is not None
    assert _directed_edge(graph, "parent-child", father, lydia) is not None


def test_plausible_register_parent_couple_keeps_the_spouse_edge():
    """Non-vacuity: with a chronologically plausible mother the register
    parent couple is still married."""
    graph, father, mother = _replay_with_mother_birth_year("1860")

    assert graph.spouses_of(father.id) == [mother.id]


# ---------------------------------------------------------------------------
# Parent-pair completion: a row that names the subject as ONE parent cell
# names the child's OTHER parent in the opposite column. Reading that row as
# the mother must not leave every child mother-only when the father is a
# person the same row already married to her -- the export then splits one
# family into a childless couple FAM plus a mother-only child FAM.
# ---------------------------------------------------------------------------

def _spouse_edge(graph: PersonGraph, a, b) -> bool:
    return any(
        r.type == "spouse"
        and {r.person_a, r.person_b} == {a.id, b.id}
        for r in graph.relationships()
    )


def _complete_parent_pairs(graph: PersonGraph, variants=None) -> int:
    """Run the post-crawl parent-pair completion over a replayed graph.

    The pass is deliberately post-crawl (adding the edge during the walk
    changes lineage and therefore the search set), so a queue-less replay
    must invoke it the way ``run_crawl`` does after the queue is drained.
    """
    return crawl._complete_register_parent_pairs(
        graph, variants or load_variant_table(), _LOG,
    )


def test_mother_only_subject_completes_the_father_edges():
    """The reported shape: reading the register as the MOTHER (who occurs
    only in the Mother column) must still record the father->child edges.
    The row states the father cell, and the same row's parent couple makes
    him the mother's recorded spouse, so the family is one family."""
    graph = _replay([_MOTHER])
    assert _complete_parent_pairs(graph) == 5
    friedrich = _person_by_name(graph, _FATHER)
    christiana = _person_by_name(graph, _MOTHER)
    assert friedrich is not None and christiana is not None

    children = [
        p for p in graph.people()
        if p.primary_surname == "Steinmark" and p.id != friedrich.id
    ]
    assert len(children) == 5, "all five register children must be present"
    for child in children:
        assert _spouse_edge(graph, friedrich, christiana), (
            "the row's own parent couple is still a recorded marriage"
        )
        assert _directed_edge(graph, "parent-child", christiana, child) is not None, (
            f"{child.display_name()} must keep the mother edge"
        )
        assert _directed_edge(graph, "parent-child", friedrich, child) is not None, (
            f"{child.display_name()}'s father cell must become an edge, "
            "not stay an unlinked person"
        )


def test_parent_pair_completion_yields_one_family():
    """The export consequence: both parents and all five children in ONE
    derived family, not a childless couple FAM beside a mother-only FAM."""
    graph = _replay([_MOTHER])
    _complete_parent_pairs(graph)
    friedrich = _person_by_name(graph, _FATHER)
    christiana = _person_by_name(graph, _MOTHER)
    families = graph.families(min_confidence=0.5)
    assert len(families) == 1, f"one family expected, got {len(families)}"
    (family,) = families
    assert {family.husb_id, family.wife_id} == {friedrich.id, christiana.id}
    assert len(family.child_ids) == 5


def test_parent_pair_completion_targets_the_named_cell_among_two_spouses():
    """A mother with an unrelated earlier marriage: the completion must pick
    the spouse the row's father cell names, never merely "the" spouse."""
    graph = PersonGraph()
    variants = load_variant_table()
    mother = graph.get_or_create_person(*_MOTHER, variants, 0)
    decoy = graph.get_or_create_person("Gustav", "Dornfeld", variants, 1)
    graph.add_relationship(Relationship(
        "spouse", mother.id, decoy.id, 0.9,
        Evidence(
            document_url="https://example.invalid/other.txt",
            search_name="Christiana Quellenfeld",
            category="",
            snippet_text="wife: Quellenfeld Christiana",
            pattern_name="family_sheet_spouse",
        ),
    ))
    crawl.process_search_hit(
        graph, mother, *_MOTHER, REG_CHILDREN_TEXT, _URL, 0,
        config=None, variant_table=variants, logger=_LOG, queue=None,
    )
    _complete_parent_pairs(graph, variants)
    friedrich = _person_by_name(graph, _FATHER)
    assert friedrich is not None
    lydia = _person_by_name(graph, _LYDIA)
    assert _directed_edge(graph, "parent-child", friedrich, lydia) is not None
    assert not any(
        r.type == "parent-child" and r.person_a == decoy.id
        for r in graph.relationships()
    ), "the unrelated spouse must not be made a parent"


def test_parent_pair_completion_keeps_a_withheld_couple_unlinked():
    """When the row's parent couple is withheld (here the mother is
    chronologically impossible), the same row must not smuggle the mother
    back in through the child: no invented edge, INV-03 note stays."""
    graph, father, mother = _replay_with_mother_birth_year("1878")
    assert _complete_parent_pairs(graph) == 0
    assert graph.spouses_of(father.id) == []
    assert graph.parents_of(_person_by_name(graph, _LYDIA).id) == [father.id]


def test_parent_pair_completion_adds_no_duplicate_edge():
    """Replaying both parents -- the fully searched shape -- still leaves
    one parent-child edge per (parent, child)."""
    graph = _replay([_FATHER, _MOTHER])
    assert _complete_parent_pairs(graph) == 0
    friedrich = _person_by_name(graph, _FATHER)
    christiana = _person_by_name(graph, _MOTHER)
    for child in [
        p for p in graph.people()
        if p.primary_surname == "Steinmark" and p.id != friedrich.id
    ]:
        for parent in (friedrich, christiana):
            count = sum(
                1 for r in graph.relationships()
                if r.type == "parent-child"
                and r.person_a == parent.id and r.person_b == child.id
            )
            assert count == 1, (
                f"{parent.display_name()} -> {child.display_name()} "
                f"must be recorded exactly once, got {count}"
            )


def test_run_crawl_completes_the_parent_pair_after_the_walk(monkeypatch, tmp_path):
    """The orchestrator calls the completion pass after the queue drains.

    This is the wiring guard: a queue-less ``process_search_hit`` replay
    cannot prove ``run_crawl`` invokes the pass, and invoking it during the
    walk would change lineage and therefore the search set. Only the MOTHER
    is ever searched here -- the father is discovered solely through her
    rows, so his own visit cannot supply the edge.
    """
    searched: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits,
        state=None,
    ):
        searched.append((given, surname))
        if (given, surname) == _MOTHER:
            return [SearchHit(document_url=_URL, snippet=REG_CHILDREN_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return REG_CHILDREN_TEXT if url == _URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    graph = crawl.run_crawl(
        CrawlConfig(
            given_name=_MOTHER[0],
            surname=_MOTHER[1],
            max_tree_search_depth=0,
            max_generations=5,
            max_requests=50,
            contact="test@example.invalid",
            output_dir=tmp_path,
            export_formats=[],
            kinship_graph=False,
        ),
        _LOG,
    )

    assert searched == [_MOTHER], (
        "only the mother may be searched; the completion must not depend on "
        "the father's own visit"
    )
    friedrich = _person_by_name(graph, _FATHER)
    christiana = _person_by_name(graph, _MOTHER)
    families = graph.families(min_confidence=0.5)
    assert len(families) == 1, f"one family expected, got {len(families)}"
    (family,) = families
    assert {family.husb_id, family.wife_id} == {friedrich.id, christiana.id}
    assert len(family.child_ids) == 5
