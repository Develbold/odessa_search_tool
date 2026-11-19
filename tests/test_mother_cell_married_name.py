"""Married-name mother-cell reconciliation (M061/S03).

A register row states the child's mother in her MARRIED name -- the
husband's surname beside her own given name -- while the recorded wife
carries her maiden surname. The exact-couple rule cannot see her, so M060
withheld the whole parent pair and left the child isolated. This suite pins
the narrower reading that reconciles the cell without guessing:

* a cell whose surname is the father's surname and whose given name matches
  exactly one recorded wife is THAT wife, but only when the child's stated
  birth year falls inside her recorded childbearing window;
* a different given name, two same-named wives, an unrelated surname, a
  child outside the window, and a wife with no recorded dates all withhold
  the cell (never mint a mother, never pick between candidates);
* the pre-existing rules keep precedence: an exact recorded-name match and
  the father's own mother are still resolved before the married-name branch.

Every name is drawn from the committed synthetic pool (INV-05) -- shape
only, never real family data. The helper is exercised directly on a graph
built through the public ``PersonGraph`` API so each decision is asserted as
data; ``tests/test_crawl_karl_family_split.py`` drives the same rule through
the real crawl and the post-crawl split. The final test repeats the
ambiguity refusal through the real engine seam (``crawl.process_search_hit``)
and asserts the EDGE outcome -- a cell that could match two wives records no
parent edge at all, so no reader of the graph can mistake a refusal for a
link.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_mother_cell_married_name")
_URL = "https://example.invalid/synthetic-married-name.txt"
_URL_AMBIGUOUS = "https://example.invalid/synthetic-ambiguous-married-name.txt"

# The measured shape, synthetic: father Karl Quirlbach, wives Anna Tannberg
# (first union) and Dorothea Quellmoor (the wife the married-name cell
# means). The cell writes ``Quirlbach, Dorothea`` -- her husband's surname.
_FATHER = ("Karl", "Quirlbach")
_FIRST_WIFE = ("Anna", "Tannberg")
_SECOND_WIFE = ("Dorothea", "Quellmoor")
_MARRIED_CELL = "Quirlbach, Dorothea"


def _person(graph: PersonGraph, given: str, surname: str, **attrs):
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> None:
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _couple(graph: PersonGraph, *, second_wife_birth: str | None = "1860"):
    """The fused father with his two recorded wives (the pre-split shape)."""
    father = _person(graph, *_FATHER, sex="M", birth_year="1856")
    first = _person(graph, *_FIRST_WIFE, sex="F", birth_year="1858")
    second = _person(graph, *_SECOND_WIFE, sex="F", birth_year=second_wife_birth)
    _edge(graph, father.id, first.id, "spouse")
    _edge(graph, father.id, second.id, "spouse")
    return father, first, second


def _resolve(graph: PersonGraph, father, cell: str, child_birth_year: str | None):
    return crawl._register_mother_cell_resolution(
        graph, child_birth_year, cell, None, None, father, _VARIANTS, 0, set(),
    )


# ---------------------------------------------------------------------------
# The reconciled shape
# ---------------------------------------------------------------------------

def test_married_name_cell_links_the_wife_when_the_window_agrees():
    graph = PersonGraph()
    father, _first, second = _couple(graph)

    mother, code, reason = _resolve(graph, father, _MARRIED_CELL, "1881")

    assert mother is not None and mother.id == second.id, (
        "the married-name cell must land on the recorded Dorothea, not mint a "
        "new mother and not withhold the pair"
    )
    assert code is None, reason
    assert reason is None


def test_a_variant_spelling_of_the_wifes_given_name_still_links():
    graph = PersonGraph()
    father, _first, second = _couple(graph)

    # ``Rosina``/``Rosine`` are the curated variants the machinery already
    # folds (INV-02: the variant table, never edit distance).
    wife = _person(graph, "Rosina", "Quellmoor", sex="F", birth_year="1860")
    _edge(graph, father.id, wife.id, "spouse")

    mother, code, _reason = _resolve(graph, father, "Quirlbach, Rosine", "1881")

    assert mother is not None and mother.id == wife.id
    assert code is None


def test_the_window_can_come_from_the_couples_dated_children():
    graph = PersonGraph()
    father, _first, second = _couple(graph, second_wife_birth=None)

    # No stated birth year for the wife: the dated children she shares with
    # the father bound her birth year under the same parent-child arithmetic.
    for given, year in (("Gottlieb", "1884"), ("Euphrosina", "1887")):
        child = _person(graph, given, "Quirlbach", birth_year=year)
        _edge(graph, father.id, child.id, "parent-child")
        _edge(graph, second.id, child.id, "parent-child")

    inside, code, _reason = _resolve(graph, father, _MARRIED_CELL, "1885")
    assert inside is not None and inside.id == second.id
    assert code is None

    # A child a few years BEFORE the recorded ones is the measured
    # 1881-before-1884 shape: one woman's fertility spans those years, so
    # the same arithmetic places it.
    before, before_code, _reason = _resolve(graph, father, _MARRIED_CELL, "1881")
    assert before is not None and before.id == second.id
    assert before_code is None

    # Decades away: no single birth year can satisfy both bounds, so the
    # cell is withheld (never guessed) with the wife as the note's anchor.
    outside, outside_code, _reason = _resolve(graph, father, _MARRIED_CELL, "1930")
    assert outside_code == crawl.MOTHER_WITHHOLD_IMPOSSIBLE
    assert outside is not None and outside.id == second.id


# ---------------------------------------------------------------------------
# Refusals: never guess
# ---------------------------------------------------------------------------

def test_a_different_given_name_does_not_become_a_wife():
    graph = PersonGraph()
    father, _first, second = _couple(graph)

    mother, code, _reason = _resolve(graph, father, "Quirlbach, Magdalena", "1881")

    assert mother is None
    assert code == crawl.MOTHER_WITHHOLD_UNRECONCILED
    # Neither recorded wife was minted as a fresh mother.
    assert not graph.existing_identities("Magdalena", "Quirlbach", _VARIANTS)


def test_two_same_named_wives_are_ambiguity_not_a_choice():
    graph = PersonGraph()
    father, _first, second = _couple(graph)
    rival = _person(graph, "Dorothea", "Tannberg", sex="F", birth_year="1862")
    _edge(graph, father.id, rival.id, "spouse")

    mother, code, reason = _resolve(graph, father, _MARRIED_CELL, "1881")

    assert mother is None, "an ambiguous married-name cell must not pick a wife"
    assert code == crawl.MOTHER_WITHHOLD_UNRECONCILED
    assert "2 recorded wives" in reason


def test_an_unrelated_surname_is_not_a_married_name():
    graph = PersonGraph()
    father, _first, second = _couple(graph)

    # Dorothea is recorded, but the cell says another family entirely: the
    # married-name branch must not fire on it.
    mother, code, _reason = _resolve(graph, father, "Dornbrunn, Dorothea", "1881")

    assert mother is None
    assert code == crawl.MOTHER_WITHHOLD_UNRECONCILED


def test_a_child_born_outside_the_wifes_window_is_withheld():
    graph = PersonGraph()
    father, _first, second = _couple(graph, second_wife_birth="1800")

    mother, code, reason = _resolve(graph, father, _MARRIED_CELL, "1881")

    assert code == crawl.MOTHER_WITHHOLD_IMPOSSIBLE
    assert mother is not None and mother.id == second.id
    assert "childbearing window" in reason


def test_a_child_before_the_wifes_earliest_possible_birth_is_withheld():
    graph = PersonGraph()
    father, _first, second = _couple(graph, second_wife_birth="1880")

    mother, code, _reason = _resolve(graph, father, _MARRIED_CELL, "1881")

    assert code == crawl.MOTHER_WITHHOLD_IMPOSSIBLE
    assert mother is not None and mother.id == second.id


def test_a_wife_with_no_recorded_dates_is_not_a_guess():
    graph = PersonGraph()
    father, _first, second = _couple(graph, second_wife_birth=None)

    mother, code, reason = _resolve(graph, father, _MARRIED_CELL, "1881")

    assert mother is None
    assert code == crawl.MOTHER_WITHHOLD_UNRECONCILED
    assert "no recorded date places this child" in reason


def test_an_undated_child_cannot_be_placed_in_any_window():
    graph = PersonGraph()
    father, _first, second = _couple(graph)

    mother, code, _reason = _resolve(graph, father, _MARRIED_CELL, None)

    assert mother is None
    assert code == crawl.MOTHER_WITHHOLD_UNRECONCILED


# ---------------------------------------------------------------------------
# Precedence: the existing rules are untouched
# ---------------------------------------------------------------------------

def test_an_exact_recorded_name_match_wins_without_a_window():
    graph = PersonGraph()
    father, first, _second = _couple(graph)

    # The first wife is recorded under the family surname (a married name in
    # the record itself). The exact-couple rule must resolve her before the
    # window arithmetic is consulted -- no birth year, still a match.
    married_wife = _person(graph, "Rosina", "Quirlbach", sex="F")
    _edge(graph, father.id, married_wife.id, "spouse")

    mother, code, _reason = _resolve(graph, father, "Quirlbach, Rosina", "1881")

    assert mother is not None and mother.id == married_wife.id
    assert code is None


def test_the_fathers_mother_is_still_never_the_mother():
    graph = PersonGraph()
    father, _first, _second = _couple(graph)
    grandmother = _person(graph, "Dorothea", "Quirlbach", sex="F", birth_year="1830")
    _edge(graph, grandmother.id, father.id, "parent-child")

    mother, code, _reason = _resolve(graph, father, _MARRIED_CELL, "1881")

    assert code == crawl.MOTHER_WITHHOLD_GRANDMOTHER
    assert mother is not None and mother.id == grandmother.id


# ---------------------------------------------------------------------------
# The refusal through the real engine seam: no edge, not a guessed edge
# ---------------------------------------------------------------------------

_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)


def _reg_row(
    name: str, day_month: str, year_place: str, father: str, mother: str,
    film: str = "2766533/1", pge: str = "14",
) -> str:
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}"
        f"{mother:<25}{film:<10}{pge}"
    )


# The REG-FM parser needs five data rows to keep the document columnar; the
# first row is the visited subject, the rest only pad the table.
_AMBIGUOUS_REGISTER = "\n".join([
    "Neu Arcis Birth Records, 1880-1890",
    "",
    _REG_HEADER,
    _reg_row("Quirlbach, Johann", "10 May", "1881 Neu Arcis", "Karl", _MARRIED_CELL),
    _reg_row("Weber, Otto", "2 Mar", "1884 Arzis", "Sterbweiderich", "Mueller, Christina", pge="17"),
    _reg_row("Dornbrunn, Jakob", "28 Dec", "1886 Arzis", "Adam", "Quellmoor, Eva", pge="18"),
    _reg_row("Moorfeld, Pauline", "4 Jun", "1887 Arzis", "Adam", "Dornbrunn, Eva", pge="19"),
    _reg_row("Quirlbach, Christina", "14 Nov", "1890 Arzis", "Karl", "Quirlbach, Berta", pge="20"),
]) + "\n"


def test_an_exact_recorded_name_match_wins_even_beside_a_same_named_rival():
    graph = PersonGraph()
    father, _first, _second = _couple(graph)
    # Two wives carry the given name ``Dorothea``, so the married-name branch
    # would see ambiguity -- but one of them is recorded under the cell's own
    # surname. The exact-couple rule runs first and must resolve HER, with no
    # window arithmetic at all (T02: exact match first, withhold second).
    exact_wife = _person(graph, "Dorothea", "Quirlbach", sex="F")
    _edge(graph, father.id, exact_wife.id, "spouse")

    mother, code, reason = _resolve(graph, father, _MARRIED_CELL, None)

    assert mother is not None and mother.id == exact_wife.id
    assert code is None, reason


def test_two_wives_withhold_the_parent_edge_in_the_crawl():
    """The married-name branch's ambiguity refusal survives the engine seam.

    Two recorded wives carry the cell's given name, so the branch cannot
    choose one. The row then states a couple no recorded family is (the
    M060 second-family shape), which withholds the WHOLE parent pair: the
    child keeps a node and a note and records NO parent edge. This is the
    assertion the helper-level test cannot make -- refusing to resolve must
    never leave a guessed edge behind for an exporter to read."""
    graph = PersonGraph()
    father = _person(graph, *_FATHER, sex="M", birth_year="1856")
    first_dorothea = _person(graph, "Dorothea", "Tannberg", sex="F", birth_year="1858")
    second_dorothea = _person(graph, *_SECOND_WIFE, sex="F", birth_year="1860")
    _edge(graph, father.id, first_dorothea.id, "spouse")
    _edge(graph, father.id, second_dorothea.id, "spouse")

    johann = _person(graph, "Johann", "Quirlbach")
    crawl.process_search_hit(
        graph, johann, johann.primary_given, johann.primary_surname,
        _AMBIGUOUS_REGISTER, _URL_AMBIGUOUS, 0, config=None,
        variant_table=_VARIANTS, logger=_LOG, queue=None,
    )

    # No edge was guessed in either direction.
    assert set(graph.parents_of(johann.id)) == set(), sorted(
        graph.get_person(pid).display_name()
        for pid in graph.parents_of(johann.id)
    )
    assert set(graph.children_of(first_dorothea.id)) == set()
    assert set(graph.children_of(second_dorothea.id)) == set()

    # Neither wife was picked. The register rel-candidate endpoint does keep
    # its own node (INV-03: a refused check rejects the EDGE, never the
    # person), but that node is isolated -- no spouse edge to the father and
    # no parent edge to the child -- so no exporter can read a guess.
    married_name_nodes = graph.existing_identities("Dorothea", "Quirlbach", _VARIANTS)
    assert len(married_name_nodes) == 1, [
        person.id for person in married_name_nodes
    ]
    minted = married_name_nodes[0]
    assert minted.id not in {first_dorothea.id, second_dorothea.id}
    assert set(graph.relation_types_between(father.id, minted.id)) == set()
    assert set(graph.parents_of(minted.id)) == set()
    assert set(graph.children_of(minted.id)) == set()
    assert set(graph.spouses_of(minted.id)) == set()

    # The child node survives with a reviewable note (INV-03).
    child = graph.get_person(johann.id)
    assert any(
        crawl.SECOND_FAMILY_NOTE_TEMPLATE.format(
            father=f"{_FATHER[0]} {_FATHER[1]}",
            mother="Dorothea Quirlbach",
        ) in note
        for note in child.notes
    ), child.notes


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
