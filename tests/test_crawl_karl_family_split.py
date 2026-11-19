"""P4880 and P33 under the split-off Karl B (M061/S03).

The measured replay shape, synthetic: one fused Karl carries two unions --
Anna (first, children 1877-1883) and Dorothea (1881 and 1884 rows) -- and
the register writes the mother as the MARRIED name ``Quirlbach, Dorothea``.
Before this slice the married-name cell was unreconciled (M060 withheld the
whole parent pair as a distinct second family), so the 1881 Johann and the
1884 Karoline stayed isolated and the post-crawl concurrent-union split
could not parent them.

This suite drives the real engine seam end to end: the family sheets and
the register document go through ``crawl.process_search_hit`` (real
extraction, real register parser, real crawl), then the graph's own
``reconcile_family_consistency`` runs the S02 concurrent-union split.
Assertions are graph-level: two Karls with disjoint wives, and BOTH
children parented by Karl B + Dorothea.

A control row with a mother cell no recorded wife can be proves the
withhold path still keeps the child with a reviewable note.

Every name is drawn from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph, Person
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_crawl_karl_family_split")

_URL_SHEET_ANNA = "https://example.invalid/quirlbach-karl-anna-family-sheet.txt"
_URL_SHEET_DOROTHEA = "https://example.invalid/quirlbach-karl-dorothea-family-sheet.txt"
_URL_REGISTER = "https://example.invalid/quirlbach-birth-register.txt"

_SURNAME = "Quirlbach"
_SECOND_FAMILY_NOTE_TEMPLATE = (
    "the source names a distinct {father} + {mother} family; "
    "the father fusion is unresolved -- verify against the source documents"
)
# The control cell's given name: no recorded wife carries it, so the
# married-name branch finds no candidate and M060's second-family reading
# (the whole parent pair withheld) is what remains.
_CONTROL_CELL_GIVEN = "Berta"
_FATHER = ("Karl", _SURNAME)
_FIRST_WIFE = ("Anna", "Tannberg")
_SECOND_WIFE = ("Dorothea", "Quellmoor")
# The mother cell as the register writes it: the married name.
_MARRIED_CELL = "Quirlbach, Dorothea"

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


def _register(title: str, rows: list[str]) -> str:
    return "\n".join([title, "", _REG_HEADER, *rows]) + "\n"


# The first union: Karl + Anna, dated children 1877/1880/1883. The
# children rows use the sheet's 2+-space column gutter so the given name
# and the date stay separate fields.
_SHEET_ANNA = (
    "Family Sheet\n"
    "\n"
    "husband:  Quirlbach   Karl      1 Jan 1856 Arzis\n"
    "wife:     Tannberg    Anna      1 Jan 1858 Arzis\n"
    "children:              Gottlieb  1 Jan 1877 Arzis\n"
    "                       Christine  1 Jan 1880 Arzis\n"
    "                       Konrad     1 Jan 1883 Arzis\n"
)

# The second union: Karl + Dorothea. No children on this sheet -- the union's
# dated children come from the register rows below (the measured shape: the
# fusion survived the crawl because the second wife's children were
# withheld, and M061/S02 splits the father afterwards).
_SHEET_DOROTHEA = (
    "Family Sheet\n"
    "\n"
    "husband:  Quirlbach   Karl      1 Jan 1856 Arzis\n"
    "wife:     Quellmoor   Dorothea  1 Jan 1860 Arzis\n"
)

# Two register rows for the second union, both writing the mother's married
# name, plus a control row whose cell no recorded wife can be. The padding
# rows keep the document columnar (the REG-FM parser needs five data rows).
_REGISTER = _register(
    "Neu Arcis Birth Records, 1880-1890",
    [
        _reg_row("Quirlbach, Johann", "10 May", "1881 Neu Arcis", "Karl", _MARRIED_CELL, pge="14"),
        _reg_row("Quirlbach, Karolina", "2 Mar", "1884 Neu Arcis", "Karl", _MARRIED_CELL, pge="15"),
        _reg_row("Quirlbach, Christina", "14 Nov", "1886 Neu Arcis", "Karl", f"Quirlbach, {_CONTROL_CELL_GIVEN}", pge="16"),
        _reg_row("Weber, Otto", "2 Mar", "1884 Arzis", "Sterbweiderich", "Mueller, Christina", pge="17"),
        _reg_row("Dornbrunn, Jakob", "28 Dec", "1886 Arzis", "Adam", "Quellmoor, Eva", pge="18"),
    ],
)


def _hit(graph: PersonGraph, subject: Person, text: str, url: str) -> None:
    """One (subject, document) unit through the real parser and crawl."""
    crawl.process_search_hit(
        graph, subject, subject.primary_given, subject.primary_surname,
        text, url, 0, config=None,
        variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _person(graph: PersonGraph, given: str, surname: str) -> Person:
    return graph.get_or_create_person(given, surname, _VARIANTS, 0)


def _people_named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _parents(graph: PersonGraph, person_id: str) -> set[str]:
    return set(graph.parents_of(person_id))


def _replay(*, split: bool = True) -> PersonGraph:
    """The measured replay: sheets first, then one register visit per row
    (the REG-FM parser emits only the visited subject's row), then the
    post-crawl split. ``split=False`` is the M061/S04 field rollback."""
    graph = PersonGraph()
    karl = _person(graph, *_FATHER)
    _hit(graph, karl, _SHEET_ANNA, _URL_SHEET_ANNA)
    _hit(graph, _person(graph, *_FATHER), _SHEET_DOROTHEA, _URL_SHEET_DOROTHEA)

    for given in ("Johann", "Karolina", "Christina"):
        _hit(graph, _person(graph, given, _SURNAME), _REGISTER, _URL_REGISTER)

    graph.reconcile_family_consistency(
        _VARIANTS, _LOG, split_concurrent_union_fathers=split,
    )
    return graph


# ---------------------------------------------------------------------------
# The demo: P4880 and P33 both land under Karl B + Dorothea
# ---------------------------------------------------------------------------

def test_both_children_are_parented_by_the_split_off_karl_and_dorothea():
    graph = _replay()

    karls = _people_named(graph, *_FATHER)
    assert len(karls) == 2, (
        "the fused Karl must split into two same-named fathers: "
        f"{[person.id for person in karls]}"
    )
    dorothea = _people_named(graph, *_SECOND_WIFE)
    assert len(dorothea) == 1, "the married-name cell must not mint a second Dorothea"
    dorothea = dorothea[0]

    # Karl B is the father the split paired with Dorothea.
    karl_b = next(
        (karl for karl in karls if dorothea.id in graph.spouses_of(karl.id)),
        None,
    )
    assert karl_b is not None, "the split-off Karl B must keep Dorothea"
    karl_a = next(karl for karl in karls if karl.id != karl_b.id)

    # The union each father keeps is disjoint: Anna with A, Dorothea with B.
    anna = _people_named(graph, *_FIRST_WIFE)
    assert len(anna) == 1
    assert set(graph.spouses_of(karl_a.id)) == {anna[0].id}
    assert set(graph.spouses_of(karl_b.id)) == {dorothea.id}

    for given in ("Johann", "Karolina"):
        children = _people_named(graph, given, _SURNAME)
        assert len(children) == 1, f"{given} must stay one node"
        child = children[0]
        assert _parents(graph, child.id) == {karl_b.id, dorothea.id}, (
            f"{given} must be parented by the split-off Karl B + Dorothea, "
            f"not {sorted(_parents(graph, child.id))}"
        )
        # And NOT by the other father or the other wife.
        assert karl_a.id not in _parents(graph, child.id)
        assert anna[0].id not in _parents(graph, child.id)

    # Both children follow their mother's union across the split.
    assert set(graph.children_of(karl_b.id)) >= {
        _people_named(graph, given, _SURNAME)[0].id
        for given in ("Johann", "Karolina")
    }


def test_the_reconciled_cell_is_logged_as_admitted_not_withheld(caplog):
    graph = PersonGraph()
    karl = _person(graph, *_FATHER)
    _hit(graph, karl, _SHEET_ANNA, _URL_SHEET_ANNA)
    _hit(graph, _person(graph, *_FATHER), _SHEET_DOROTHEA, _URL_SHEET_DOROTHEA)

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        johann = _person(graph, "Johann", _SURNAME)
        _hit(graph, johann, _REGISTER, _URL_REGISTER)

    mother_cell_lines = [
        record.getMessage()
        for record in caplog.records
        if "[mother-cell]" in record.getMessage()
    ]
    assert not any(
        "reason=mother-cell-unreconciled" in line for line in mother_cell_lines
    ), f"the married-name cell must not be withheld: {mother_cell_lines}"
    admitted = [
        line for line in mother_cell_lines
        if "decision=admit reason=married-name-window" in line
    ]
    assert admitted, f"the reconciled cell must leave a decision line: {mother_cell_lines}"
    # The ledger is name-free: ids and the reason only (INV-05 review rule).
    assert all("Quirlbach" not in line and "Dorothea" not in line for line in admitted)


# ---------------------------------------------------------------------------
# Control: an unreconcilable cell is still withheld with a note
# ---------------------------------------------------------------------------

def test_an_unreconcilable_cell_keeps_the_child_with_a_note():
    graph = _replay()

    children = _people_named(graph, "Christina", _SURNAME)
    assert len(children) == 1, "INV-03: the child node always stays"
    child = children[0]

    # No recorded wife carries the cell's given name, so no parent edge is
    # recorded at all -- the child keeps the M060 second-family note, which
    # is the reviewable "cannot be reconciled" outcome.
    assert _parents(graph, child.id) == set(), sorted(
        graph.get_person(pid).display_name() for pid in _parents(graph, child.id)
    )
    assert any(
        _SECOND_FAMILY_NOTE_TEMPLATE.format(
            father=f"{_FATHER[0]} {_FATHER[1]}",
            mother=f"{_CONTROL_CELL_GIVEN} {_SURNAME}",
        ) in note
        for note in child.notes
    ), child.notes


# ---------------------------------------------------------------------------
# The field rollback (M061/S04): with the split off the single fused Karl
# keeps both unions, and nothing else in the pass invents or re-fuses one.
# ---------------------------------------------------------------------------

def test_rollback_leaves_the_single_fused_karl_with_both_unions(caplog):
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph = _replay(split=False)

    karls = _people_named(graph, *_FATHER)
    assert len(karls) == 1, (
        "with --no-concurrent-union-father-split no father may be minted: "
        f"{[person.id for person in karls]}"
    )
    karl = karls[0]

    anna = _people_named(graph, *_FIRST_WIFE)
    dorothea = _people_named(graph, *_SECOND_WIFE)
    assert len(anna) == 1 and len(dorothea) == 1
    # The fused shape survives exactly: one Karl, both wives, and no note
    # claiming the unions were split.
    assert set(graph.spouses_of(karl.id)) == {anna[0].id, dorothea[0].id}
    assert not any("concurrent union" in note for note in karl.notes), karl.notes

    # The rollback skips only this sub-pass: the S03 mother-cell
    # reconciliation still runs, so the children keep the parent pair the
    # crawl itself resolved (the fused Karl + Dorothea). They are not
    # isolated and they are not re-parented to a minted father.
    for given in ("Johann", "Karolina"):
        children = _people_named(graph, given, _SURNAME)
        assert len(children) == 1, f"{given} must stay one node"
        assert _parents(graph, children[0].id) == {karl.id, dorothea[0].id}

    messages = [record.getMessage() for record in caplog.records]
    assert not any(
        "action=split-concurrent-union-father" in message
        for message in messages
    ), "the rollback must leave no split ledger line"


def test_the_default_still_splits(caplog):
    """The default is the split: same fixture, one reconcile call, two
    Karls -- the rollback is opt-in, not a silent flip."""
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph = _replay()

    assert len(_people_named(graph, *_FATHER)) == 2
    split_lines = [
        record.getMessage() for record in caplog.records
        if "action=split-concurrent-union-father" in record.getMessage()
    ]
    assert len(split_lines) == 1, split_lines
    assert "reason=overlapping-childbearing-windows" in split_lines[0]


def test_crawl_hands_the_split_setting_to_the_consistency_pass(monkeypatch):
    """The flag is only a rollback if ``run_crawl`` actually forwards it: a
    config field nothing reads fails silently."""
    from odessa_tool.config import CrawlConfig
    from odessa_tool.graph import PersonGraph as _PersonGraph

    captured: dict[str, object] = {}
    real = _PersonGraph.reconcile_family_consistency

    def spy(self, variant_table, logger=None, **kwargs):
        captured.update(kwargs)
        return real(self, variant_table, logger, **kwargs)

    monkeypatch.setattr(_PersonGraph, "reconcile_family_consistency", spy)
    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(
        crawl, "search_all_categories",
        lambda session, form_config, given, surname, logger, village_filter, max_hits, state=None: [],
    )

    config = CrawlConfig(
        given_name="Karl", surname=_SURNAME, contact="test@example.invalid",
        max_requests=1, split_concurrent_union_fathers=False,
    )
    crawl.run_crawl(config, _LOG)

    assert captured.get("split_concurrent_union_fathers") is False

    captured.clear()
    crawl.run_crawl(
        CrawlConfig(
            given_name="Karl", surname=_SURNAME, contact="test@example.invalid",
            max_requests=1,
        ),
        _LOG,
    )
    assert captured.get("split_concurrent_union_fathers") is True
