"""Battery for the M076/S01 dropped-parent-edge re-derivation.

``docs/open_tasks.md`` section 87 records the measured "missing-parent"
shape: the duplicate-``stable_id`` census surfaces one person as two nodes
with the same content stable id (same name, birth and death) and the same
recorded spouse, but one node carries a father *and* a mother cell while the
other's father-or-mother cell is empty.  That empty cell is a parent edge
DROPPED on the split-off node, not a parent disagreement -- INV-02's
deliberate different-parent split requires both nodes to STATE a parent and
for the stated parents to differ.

``PersonGraph.reconcile_family_consistency`` now runs sub-pass 5b
(``rederive_missing_parent_edges``, rolled back field-side by
``--no-parent-edge-rederivation``): it copies the missing cell's edge from
the fuller same-``stable_id`` sibling node before the duplicate merge re-run,
so the pair becomes parent-set equal and collapses through the ordinary
merge.  This module pins both halves of that contract through the shipped
public surface -- ``get_or_create_person`` / ``merge_person_attrs`` /
``add_relationship`` then ``reconcile_family_consistency`` -- the same
surface the crawl writes through:

* the missing cell is re-derived from the sibling node (carrying that edge's
  evidence and its recorded row statement), and the pair then collapses so
  one node carries the full parent pair (the slice demo);
* a genuinely distinct same-named person never gains a fabricated parent --
  a different birth year, a differently stated parent, a recorded sex
  conflict, a different recorded spouse, or a parentless node all leave
  every parent cell exactly as the source resolved it;
* a duplicate *parent node* (same stated name, different node id) is the same
  parent CELL, so the missing cell still re-derives; and the pass is
  idempotent -- a second reconcile cannot re-add an edge;
* the field rollback leaves the empty cell untouched.

The before/after census over the real corpus is an operator measurement and
is not reproducible here, so this battery builds the pair directly at graph
level rather than re-deriving it from a crawl.

INV-05: every person, surname and place here is synthetic.  The surnames are
committed ``scripts/scan_personal_data.py`` ``SYNTHETIC_POOL`` entries
(``dornbrunn``, ``winteraue``, ``kienholz``) and the given names are pooled
too.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, build_parent_statement
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_parent_edge_rederivation")

_DOC = "https://example.invalid/parent_edge_rederivation.txt"
_MOTHER_ROW = _DOC + "#mother-row"

# Synthetic pool names only (INV-05).
SUBJECT = ("Karl", "Dornbrunn")
FATHER = ("Johann", "Dornbrunn")
OTHER_FATHER = ("Gerhard", "Dornbrunn")
MOTHER = ("Elisabeth", "Winteraue")
WIFE = ("Katharina", "Kienholz")
OTHER_WIFE = ("Anna", "Winteraue")
BIRTH_YEAR = "1867"

_REDERIVATION_NOTE_FRAGMENT = "re-derived from another node"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _evidence(url: str = _DOC) -> Evidence:
    return Evidence(
        document_url=url,
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _person(
    graph: PersonGraph, name: tuple[str, str], birth_year: str | None,
    *, suffix: str | None = None, sex: str | None = None,
):
    given, surname = name
    person = graph.get_or_create_person(
        given, surname, VARIANTS, 1, identity_suffix=suffix,
    )
    attrs: dict[str, str] = {}
    if birth_year:
        attrs["birth_year"] = birth_year
    if sex:
        attrs["sex"] = sex
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _link_parent(
    graph: PersonGraph, parent, child, *,
    statement=None, url: str = _DOC,
) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(url),
        parent_statement=statement,
    ))


def _marry(graph: PersonGraph, first, second) -> None:
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=first.id,
        person_b=second.id,
        confidence=0.9,
        evidence=_evidence(),
    ))


def _parent_names(graph: PersonGraph, person_id: str) -> set[tuple[str, str]]:
    """The recorded parent cells of one child as their stated name pairs.

    The census's comparison is the parent's name KEY; for these fixtures the
    parent nodes' canonical names are that key, so a duplicate parent node
    (same name, different id) reads as the same cell here too."""
    return {
        (graph.get_person(pid).primary_given, graph.get_person(pid).primary_surname)
        for pid in graph.parents_of(person_id)
    }


def _subjects(graph: PersonGraph) -> list:
    return [
        person for person in graph.people()
        if (person.primary_given, person.primary_surname) == SUBJECT
    ]


def _survivor_for_stable_id(graph: PersonGraph):
    subjects = _subjects(graph)
    assert len(subjects) == 1, (
        f"expected one surviving subject node, got {[p.id for p in subjects]}"
    )
    return subjects[0]


def _rederivation_changes(changes) -> list:
    return [change for change in changes if change.action == "rederive-parent"]


def _build_same_stable_pair(
    graph: PersonGraph, *,
    full_parents: tuple[tuple[str, str], ...] = (FATHER, MOTHER),
    partial_parents: tuple[tuple[str, str], ...] = (FATHER,),
    full_birth_year: str | None = BIRTH_YEAR,
    partial_birth_year: str | None = BIRTH_YEAR,
    shared_spouse: bool = True,
    full_sex: str | None = None,
    partial_sex: str | None = None,
):
    """Two same-named subject nodes, minted apart by an identity suffix the
    way the crawl mints one from a conflicting document (the same helper
    shape ``tests/test_fused_spouse_collapse.py`` uses), then given the same
    content vitals so their content stable ids agree."""
    parents: dict[tuple[str, str], object] = {}

    def parent_node(name: tuple[str, str]):
        if name not in parents:
            # Fathers born 1840, mothers 1845 -- two distinct generations.
            birth_year = "1845" if name == MOTHER else "1840"
            parents[name] = _person(graph, name, birth_year)
        return parents[name]

    wife = _person(graph, WIFE, "1870")
    full = _person(graph, SUBJECT, full_birth_year, sex=full_sex)
    partial = _person(
        graph, SUBJECT, partial_birth_year,
        suffix=partial_birth_year or BIRTH_YEAR, sex=partial_sex,
    )
    for name in full_parents:
        _link_parent(graph, parent_node(name), full)
    for name in partial_parents:
        _link_parent(graph, parent_node(name), partial)
    _marry(graph, full, wife)
    if shared_spouse:
        _marry(graph, partial, wife)
    else:
        _marry(graph, partial, _person(graph, OTHER_WIFE, "1872"))
    return {"full": full, "partial": partial, "wife": wife, "parents": parents}


def _build_duplicate_parent_node_pair(graph: PersonGraph):
    """The missing cell's stated parent is recorded on a *duplicate node* of
    the same parent name (same name, different node id) -- the census's own
    "one cell" reading (INV-02 keys the cell on the name, never the id).

    The full node's father edge is deliberately bare of a row statement so
    ``_recorded_parent_statements`` reads "incomplete" and the duplicate
    merge keeps the pair split on the node-id comparison: that leaves the
    re-derived edge observable on the partial node after the pass, which is
    what the evidence/statement propagation test needs.
    """
    first_father = _person(graph, FATHER, "1840")
    second_father = _person(graph, FATHER, "1840", suffix="1840")
    mother = _person(graph, MOTHER, "1845")
    wife = _person(graph, WIFE, "1870")
    full = _person(graph, SUBJECT, BIRTH_YEAR)
    partial = _person(graph, SUBJECT, BIRTH_YEAR, suffix=BIRTH_YEAR)
    _link_parent(graph, first_father, full)
    _link_parent(graph, mother, full, statement=build_parent_statement(
        MOTHER[0], MOTHER[1], "1845", "Alt Arcis", VARIANTS,
    ), url=_MOTHER_ROW)
    _link_parent(graph, second_father, partial)
    _marry(graph, full, wife)
    _marry(graph, partial, wife)
    return {
        "full": full,
        "partial": partial,
        "mother": mother,
        "first_father": first_father,
        "second_father": second_father,
    }


# ---------------------------------------------------------------------------
# The demo: a dropped parent cell is re-derived and the pair collapses
# ---------------------------------------------------------------------------


def test_missing_mother_is_re_derived_and_the_pair_collapses():
    graph = PersonGraph()
    fixture = _build_same_stable_pair(graph)
    full, partial = fixture["full"], fixture["partial"]
    assert graph.person_stable_id(full) == graph.person_stable_id(partial), (
        "precondition: the pair must share one content stable id"
    )
    assert _parent_names(graph, partial.id) == {FATHER}, (
        "precondition: the partial node is one cell short"
    )
    assert _parent_names(graph, full.id) == {FATHER, MOTHER}

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    rederived = _rederivation_changes(changes)
    assert len(rederived) == 1
    assert rederived[0].reason == "missing-parent-cell"
    assert rederived[0].person_id == partial.id
    assert rederived[0].related_ids == (full.id, fixture["parents"][MOTHER].id)

    # The pair is parent-set equal after the copy, so the ordinary duplicate
    # merge collapses it: exactly one node for this person, holding both
    # cells and the shared spouse.
    survivor = _survivor_for_stable_id(graph)
    assert _parent_names(graph, survivor.id) == {FATHER, MOTHER}
    assert graph.spouses_of(survivor.id) == [fixture["wife"].id]
    assert any(
        _REDERIVATION_NOTE_FRAGMENT in note for note in survivor.notes
    ), "the INV-03 review note must survive the merge"


def test_missing_father_is_re_derived_from_the_sibling_node():
    graph = PersonGraph()
    fixture = _build_same_stable_pair(
        graph, partial_parents=(MOTHER,),
    )

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    rederived = _rederivation_changes(changes)
    assert len(rederived) == 1
    assert rederived[0].related_ids == (fixture["full"].id, fixture["parents"][FATHER].id)
    survivor = _survivor_for_stable_id(graph)
    assert _parent_names(graph, survivor.id) == {FATHER, MOTHER}


def test_re_derivation_logs_a_name_free_ledger_line(caplog):
    graph = PersonGraph()
    _build_same_stable_pair(graph)

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    lines = [
        record.getMessage() for record in caplog.records
        if "action=rederive-parent" in record.getMessage()
    ]
    assert len(lines) == 1
    assert "reason=missing-parent-cell" in lines[0]
    # Ledger contract: ids, reason and stated years only -- never a name.
    assert "Dornbrunn" not in lines[0]
    assert "Winteraue" not in lines[0]


# ---------------------------------------------------------------------------
# No fabrication: a genuinely distinct same-named person gains nothing
# ---------------------------------------------------------------------------


def test_different_birth_year_is_a_different_person_and_gains_no_parent():
    graph = PersonGraph()
    fixture = _build_same_stable_pair(graph, partial_birth_year="1869")
    full, partial = fixture["full"], fixture["partial"]
    assert graph.person_stable_id(full) != graph.person_stable_id(partial)
    people_before = len(list(graph.people()))

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    assert _rederivation_changes(changes) == []
    assert len(list(graph.people())) == people_before, "no identity may be minted"
    assert graph.get_person(full.id) is full and graph.get_person(partial.id) is partial
    assert _parent_names(graph, full.id) == {FATHER, MOTHER}
    assert _parent_names(graph, partial.id) == {FATHER}


def test_differently_stated_parent_is_never_replaced():
    graph = PersonGraph()
    fixture = _build_same_stable_pair(graph, partial_parents=(OTHER_FATHER,))
    full, partial = fixture["full"], fixture["partial"]

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    assert _rederivation_changes(changes) == []
    # INV-02: both nodes STATE a parent and the stated parents differ -- the
    # different-parent bucket stays split and neither cell is overwritten.
    assert _parent_names(graph, full.id) == {FATHER, MOTHER}
    assert _parent_names(graph, partial.id) == {OTHER_FATHER}


def test_recorded_sex_conflict_keeps_the_pair_apart():
    graph = PersonGraph()
    fixture = _build_same_stable_pair(graph, full_sex="M", partial_sex="F")
    full, partial = fixture["full"], fixture["partial"]

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    assert _rederivation_changes(changes) == []
    assert _parent_names(graph, full.id) == {FATHER, MOTHER}
    assert _parent_names(graph, partial.id) == {FATHER}


def test_no_shared_recorded_spouse_means_no_re_derivation():
    graph = PersonGraph()
    fixture = _build_same_stable_pair(graph, shared_spouse=False)
    full, partial = fixture["full"], fixture["partial"]

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    assert _rederivation_changes(changes) == []
    assert _parent_names(graph, full.id) == {FATHER, MOTHER}
    assert _parent_names(graph, partial.id) == {FATHER}


def test_parentless_duplicate_records_no_re_derivation():
    """A node with no parent data at all proves no dropped edge: the pass
    must not invent one.  A hollow duplicate may still collapse through the
    PRE-EXISTING duplicate merge rule -- that is the merge's own predicate,
    never a re-derived cell -- so the ledger claim is what is pinned."""
    graph = PersonGraph()
    fixture = _build_same_stable_pair(graph, partial_parents=())
    partial = fixture["partial"]
    assert graph.parents_of(partial.id) == []

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    assert _rederivation_changes(changes) == []
    still_alive = partial.id in {person.id for person in graph.people()}
    if still_alive:
        assert graph.parents_of(partial.id) == []
    else:
        assert [change.action for change in changes] == ["merge-identity"]


# ---------------------------------------------------------------------------
# A duplicate parent node is one parent CELL
# ---------------------------------------------------------------------------


def test_duplicate_parent_node_counts_as_the_same_cell():
    graph = PersonGraph()
    fixture = _build_duplicate_parent_node_pair(graph)
    partial, mother = fixture["partial"], fixture["mother"]
    assert _parent_names(graph, partial.id) == {FATHER}
    people_before = len(list(graph.people()))

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    rederived = _rederivation_changes(changes)
    assert len(rederived) == 1
    assert rederived[0].related_ids == (fixture["full"].id, mother.id)
    assert len(list(graph.people())) == people_before, (
        "the re-derived cell must reuse the recorded parent node, never mint one"
    )
    assert _parent_names(graph, partial.id) == {FATHER, MOTHER}
    # The partial node keeps its OWN stated father edge (the duplicate node);
    # only the genuinely missing mother cell was copied.
    assert fixture["second_father"].id in graph.parents_of(partial.id)
    assert fixture["first_father"].id not in graph.parents_of(partial.id)


def test_re_derived_cell_carries_the_sibling_edges_evidence_and_statement():
    graph = PersonGraph()
    fixture = _build_duplicate_parent_node_pair(graph)
    partial, mother = fixture["partial"], fixture["mother"]

    graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    view = graph.parent_child_view()
    assert view.has_edge(mother.id, partial.id)
    copied = view.edges[mother.id, partial.id]["parent_statement"]
    assert copied == build_parent_statement(
        MOTHER[0], MOTHER[1], "1845", "Alt Arcis", VARIANTS,
    ), "the copied cell must stay COMPLETE for the identity guards"
    # The copied edge carries the fuller node's own evidence document.
    representative = graph.g.get_edge_data(mother.id, partial.id)
    evidence_urls = {
        data["rel"].evidence.document_url
        for data in representative.values()
        if data["rel"].type == "parent-child"
    }
    assert evidence_urls == {_MOTHER_ROW}


def test_a_second_reconcile_records_no_further_re_derivation():
    graph = PersonGraph()
    fixture = _build_duplicate_parent_node_pair(graph)

    first = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )
    assert len(_rederivation_changes(first)) == 1
    parents_after_first = _parent_names(graph, fixture["partial"].id)

    second = graph.reconcile_family_consistency(
        VARIANTS, _LOG, same_content_duplicate_merge=False,
    )

    assert _rederivation_changes(second) == []
    assert _parent_names(graph, fixture["partial"].id) == parents_after_first


# ---------------------------------------------------------------------------
# Field rollback
# ---------------------------------------------------------------------------


def test_rollback_switch_leaves_the_empty_cell_untouched():
    graph = PersonGraph()
    fixture = _build_same_stable_pair(graph)
    full, partial = fixture["full"], fixture["partial"]

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, rederive_missing_parent_edges=False,
        same_content_duplicate_merge=False,
    )

    assert _rederivation_changes(changes) == []
    assert graph.get_person(full.id) is full and graph.get_person(partial.id) is partial
    assert _parent_names(graph, full.id) == {FATHER, MOTHER}
    assert _parent_names(graph, partial.id) == {FATHER}
