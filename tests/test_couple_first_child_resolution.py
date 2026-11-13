"""Couple-first child resolution and grandmother rejection (M050/S04 T04).

A register states a child's father and mother in two independent columns,
and the same child's rows disagree: the wife's married and maiden surnames,
a spelling variant, or -- on a death row -- the father's own mother. This
suite pins the rule that a child's mother cell is read through the father's
recorded couple before it is allowed to mint an identity:

* the primary regression is shaped on the discovered Peter + Rosina family.
  A father with a recorded wife; one birth row names the wife's variant
  spelling, a duplicate birth row names a different surname, and a death
  row names the father's mother. The child keeps ONE node and a father
  edge, the wife is the only mother, the unreconciled spelling is withheld
  with its INV-03 note, and the grandmother is never a parent.
* a non-spouse mother cell that a second row for the same child and father
  states identically IS corroborated and is admitted (the plan's only
  exception to the recorded-spouse rule).
* a genuine second wife with a non-overlapping childbearing window is still
  allowed, and a birth register that spells her surname as a variant
  resolves through the father's couple to her -- the couple-first rule does
  not collapse a real remarriage into the first wife.

Every document is an inline synthetic-pool fixture (INV-05) and every
assertion is graph-level (Person nodes and relationship edges). The real
engine seam ``crawl.process_search_hit`` is driven directly so the test
controls the document order (the father's sheet is read before the child's
registers, which is what "a recorded spouse" requires); nothing about
extraction or the crawl is stubbed.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph, Person
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_couple_first_child_resolution")

_URL_SHEET = "https://example.invalid/steinmark-peter-family-sheet.txt"
_URL_BIRTH = "https://example.invalid/steinmark-christina-birth-register.txt"
_URL_DEATH = "https://example.invalid/steinmark-christina-death-register.txt"
_URL_CORROBORATION = "https://example.invalid/steinmark-corroborated-mother-register.txt"
_URL_SHEET_FIRST = "https://example.invalid/steinmark-first-family-sheet.txt"
_URL_SHEET_SECOND = "https://example.invalid/tannWoltdamm-second-family-sheet.txt"
_URL_SECOND_WIFE_BIRTH = "https://example.invalid/tannWoltdamm-emil-birth-register.txt"

# The reviewed REG-FM geometry (tests/test_registers.py's layout). The rows
# below are written against the header's own column starts so the parser's
# data-derived gutters land on the intended fields.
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


# Peter (b. 1844) married to Rosine (b. 1832); his parents are Gustav and
# Rosina Quellenfeld (b. 1810) -- the grandmother the death row names.
_SHEET = (
    "Family Sheet\n"
    "\n"
    "husband:  Steinmark    Peter     1 Jan 1844 Arzis\n"
    "wife:     Steinmark    Rosine    1 Jan 1832 Arzis\n"
    "father:   Steinmark    Gustav    1 Jan 1810 Arzis\n"
    "mother:   Quellenfeld  Rosina    1 Jan 1810 Arzis\n"
)

# Two birth rows for the same child (same date and place): the first names
# the wife through the variant-table spelling (Steynmark/Rosina), the
# second names a different surname entirely (Quellmoor). The padding rows
# keep the document columnar (_parse_rows requires five data rows) and the
# father cell is a single given name, so the register infers the family
# surname exactly as the discovered rows did.
_BIRTH_REGISTER = _register(
    "Neu Arcis Birth Records, 1860-1870 (R. Vennhaus)",
    [
        _reg_row("Steinmark, Christina", "31 Aug", "1866 Neu Arcis", "Peter", "Steynmark, Rosina", pge="14"),
        _reg_row("Steinmark, Christina", "31 Aug", "1866 Neu Arcis", "Peter", "Quellmoor, Rosina", pge="15"),
        _reg_row("Steinmark, Jakob", "18 Jan", "1870 Neu Arcis", "Peter", "Quellmoor, Rosina", pge="16"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="17"),
        _reg_row("Tannberg, Alexander", "9 Dec", "1864 Arzis", "Georg", "Kienholz, Katharina", pge="18"),
    ],
)

# The death register's row for the same child names the father's mother as
# the mother. Its when-blob is a DEATH date (the document title says so), so
# the row states no birth data of its own.
_DEATH_REGISTER = _register(
    "Neu Arcis Death Records, 1860-1870 (R. Vennhaus)",
    [
        _reg_row("Steinmark, Christina", "20 Oct", "1867 Neu Arcis", "Peter", "Quellenfeld, Rosina", pge="14"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina", pge="14"),
        _reg_row("Weber, Amalie", "14 Nov", "1865 Arzis", "Sterbweiderich", "Mueller, Christina", pge="15"),
        _reg_row("Dornbrunn, Jakob", "28 Dec", "1866 Arzis", "Adam", "Quellmoor, Eva", pge="109"),
        _reg_row("Steinmark, Magdalene", "18 Jan", "1868 Arzis", "Sterbweiderich", "Quellenfeld, Christiana", pge="16"),
    ],
)

# A corroboration shape: the same child's birth is stated twice, both rows
# naming the same NON-wife mother (Quellmoor, Rosina). Two independent rows
# for the same child and father are the plan's admitted corroboration.
_CORROBORATED_MOTHER_REGISTER = _register(
    "Neu Arcis Birth Records, 1860-1870 (R. Vennhaus)",
    [
        _reg_row("Steinmark, Christina", "31 Aug", "1866 Neu Arcis", "Peter", "Quellmoor, Rosina", pge="14"),
        _reg_row("Steinmark, Christina", "31 Aug", "1866 Neu Arcis", "Peter", "Quellmoor, Rosina", pge="15"),
        _reg_row("Steinmark, Jakob", "18 Jan", "1870 Neu Arcis", "Peter", "Quellmoor, Rosina", pge="16"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="17"),
        _reg_row("Tannberg, Alexander", "9 Dec", "1864 Arzis", "Georg", "Kienholz, Katharina", pge="18"),
    ],
)

# Second-wife shape: Peter (b. 1820) first married Rosine (children
# 1848-1855), then -- after her childbearing window, so the marriage is a
# genuine remarriage -- Barbara Tannberg (children 1866-1872).
_SHEET_FIRST_WIFE = (
    "Family Sheet\n"
    "\n"
    "husband:  Steinmark    Peter     1 Jan 1820 Arzis\n"
    "wife:     Steinmark    Rosine    1 Jan 1825 Arzis\n"
    "children:              Gustav    1 Jan 1848 Arzis\n"
    "                       Magdalene 1 Jan 1855 Arzis\n"
)
_SHEET_SECOND_WIFE = (
    "Family Sheet\n"
    "\n"
    "husband:  Steinmark    Peter     1 Jan 1820 Arzis\n"
    "wife:     Tannberg     Barbara   1 Jan 1835 Arzis\n"
    "children:              Emil      1 Jan 1866 Arzis\n"
    "                       Ida       1 Jan 1872 Arzis\n"
)
# The register names a THIRD child of the second marriage (Jakob, not on
# the sheet), spelling the wife's surname through the variant table
# (Tanenberg/Tannberg); the couple-first rule must land on Barbara, not
# mint a new mother.
_SECOND_WIFE_BIRTH_REGISTER = _register(
    "Neu Arcis Birth Records, 1860-1880 (R. Vennhaus)",
    [
        _reg_row("Steinmark, Jakob", "2 Mar", "1876 Neu Arcis", "Peter", "Tanenberg, Barbara", pge="14"),
        _reg_row("Steinmark, Ida", "18 Jan", "1872 Neu Arcis", "Peter", "Tanenberg, Barbara", pge="15"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="17"),
        _reg_row("Tannberg, Alexander", "9 Dec", "1864 Arzis", "Georg", "Kienholz, Katharina", pge="18"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina", pge="19"),
    ],
)


# ---------------------------------------------------------------------------
# Harness: the real engine seam, document order under test control
# ---------------------------------------------------------------------------

def _new_graph() -> PersonGraph:
    return PersonGraph()


def _subject(graph: PersonGraph, given: str, surname: str) -> Person:
    return graph.get_or_create_person(given, surname, _VARIANTS, 0)


def _hit(graph: PersonGraph, subject: Person, text: str, url: str) -> None:
    """One (subject, document) unit through the real parser and crawl."""
    crawl.process_search_hit(
        graph, subject, subject.primary_given, subject.primary_surname,
        text, url, 0, config=None,
        variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


# ---------------------------------------------------------------------------
# Graph-level assertions
# ---------------------------------------------------------------------------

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


def _people_named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def _spouse_names(graph: PersonGraph, person: Person) -> set[str]:
    return {
        graph.get_person(pid).display_name()
        for pid in graph.spouses_of(person.id)
    }


def _parent_names(graph: PersonGraph, person: Person) -> set[str]:
    return {graph.get_person(pid).display_name() for pid in graph.parents_of(person.id)}


def _assert_endpoints_resolve(graph: PersonGraph) -> None:
    known_ids = {p.id for p in graph.people()}
    assert all(
        rel.person_a in known_ids and rel.person_b in known_ids
        for rel in graph.relationships()
    ), "every relationship endpoint must resolve to an existing person"


# ---------------------------------------------------------------------------
# Primary regression: Peter + Rosine, the discovered family's shape
# ---------------------------------------------------------------------------

def test_child_rows_resolve_one_mother_through_the_fathers_couple(monkeypatch):
    graph = _new_graph()
    peter = _subject(graph, "Peter", "Steinmark")
    _hit(graph, peter, _SHEET, _URL_SHEET)
    christina = _subject(graph, "Christina", "Steinmark")
    _hit(graph, christina, _BIRTH_REGISTER, _URL_BIRTH)
    _hit(graph, christina, _DEATH_REGISTER, _URL_DEATH)

    # One wife edge: the variant-spelled mother cell resolves to the
    # recorded wife, and neither the different-surname cell nor the
    # grandmother becomes a second wife.
    assert _spouse_names(graph, peter) == {"Rosine Steinmark"}, (
        "the father must keep exactly the one recorded wife"
    )

    # One child: both birth rows (and the death row) describe the same
    # child, so the duplicate rows never mint a second Christina.
    christinas = _people_named(graph, "Christina", "Steinmark")
    assert len(christinas) == 1, "duplicate rows for one child must land on one Person"
    child = christinas[0]
    assert child.birth_year == "31 Aug 1866"
    assert child.death_year == "20 Oct 1867", "the death row's date is death data"

    # Father edge present; the only recorded mother is the wife.
    assert _is_child_of(graph, peter, child), "the child must keep its father edge"
    assert _parent_names(graph, child) == {"Peter Steinmark", "Rosine Steinmark"}, (
        "the reconciled variant cell is the child's only mother"
    )

    # The grandmother is a recorded person (Peter's mother) and is NOT a
    # parent of the child.
    grandmothers = _people_named(graph, "Rosina", "Quellenfeld")
    assert len(grandmothers) == 1, "the grandmother node is kept (INV-03)"
    grandmother = grandmothers[0]
    assert _is_child_of(graph, grandmother, peter)
    assert not _is_child_of(graph, grandmother, child), (
        "the father's mother must never become the child's mother"
    )

    # INV-03 notes explain the two withheld mother edges on the child (and
    # on the grandmother), and no different-surname spelling ever became a
    # parent.
    assert any(
        "grandmother" in note and "family_sheet_parent_child_fact" in note
        for note in child.notes
    ), "the withheld grandmother edge must carry an INV-03 note"
    assert any(
        "does not match this mother cell" in note for note in child.notes
    ), "the unreconciled different-surname cell must carry an INV-03 note"
    assert any(
        "grandmother" in note for note in grandmother.notes
    ), "the grandmother carries the explanation for the withheld edge"
    for person in graph.people():
        if person.id == child.id:
            continue
        assert not _is_child_of(graph, person, child) or person.id in {
            peter.id, _people_named(graph, "Rosine", "Steinmark")[0].id,
        }, "no other person may become the child's parent"

    _assert_endpoints_resolve(graph)


def test_withheld_mother_edges_log_their_failure_reason(caplog):
    graph = _new_graph()
    peter = _subject(graph, "Peter", "Steinmark")
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        _hit(graph, peter, _SHEET, _URL_SHEET)
        christina = _subject(graph, "Christina", "Steinmark")
        _hit(graph, christina, _BIRTH_REGISTER, _URL_BIRTH)
        _hit(graph, christina, _DEATH_REGISTER, _URL_DEATH)

    mother_cell_lines = [
        record.getMessage()
        for record in caplog.records
        if "[mother-cell]" in record.getMessage()
    ]
    assert any("reason=grandmother-as-mother" in line for line in mother_cell_lines), (
        "the grandmother refusal logs its reason"
    )
    assert any("reason=mother-cell-unreconciled" in line for line in mother_cell_lines), (
        "the unreconciled spelling logs its reason"
    )


# ---------------------------------------------------------------------------
# Corroboration: a second row for the same child admits a non-wife mother
# ---------------------------------------------------------------------------

def test_non_spouse_mother_is_admitted_when_a_second_row_corroborates_it():
    graph = _new_graph()
    peter = _subject(graph, "Peter", "Steinmark")
    _hit(graph, peter, _SHEET, _URL_SHEET)
    christina = _subject(graph, "Christina", "Steinmark")
    _hit(graph, christina, _CORROBORATED_MOTHER_REGISTER, _URL_CORROBORATION)

    child = _people_named(graph, "Christina", "Steinmark")[0]
    # Two independent rows agree on the same non-wife mother, so the cell is
    # corroborated and admitted -- while the recorded wife is untouched.
    assert _parent_names(graph, child) == {"Peter Steinmark", "Rosina Quellmoor"}
    assert _spouse_names(graph, peter) == {"Rosine Steinmark"}
    _assert_endpoints_resolve(graph)


# ---------------------------------------------------------------------------
# A genuine second wife is still allowed
# ---------------------------------------------------------------------------

def test_genuine_second_wife_with_non_overlapping_window_is_still_allowed():
    graph = _new_graph()
    peter = _subject(graph, "Peter", "Steinmark")
    _hit(graph, peter, _SHEET_FIRST_WIFE, _URL_SHEET_FIRST)
    _hit(graph, peter, _SHEET_SECOND_WIFE, _URL_SHEET_SECOND)

    assert _spouse_names(graph, peter) == {"Rosine Steinmark", "Barbara Tannberg"}, (
        "a remarriage after the first wife's childbearing window is not fused "
        "or withheld"
    )

    jakob = _subject(graph, "Jakob", "Steinmark")
    _hit(graph, jakob, _SECOND_WIFE_BIRTH_REGISTER, _URL_SECOND_WIFE_BIRTH)

    # The register's variant surname cell resolves through the father's
    # couple to the second wife; it does not mint a new mother. Jakob is not
    # on either sheet, so both of his parent edges come from this row.
    assert _parent_names(graph, jakob) == {"Peter Steinmark", "Barbara Tannberg"}
    assert not _people_named(graph, "Rosina", "Tanenberg"), (
        "the variant spelling must not mint a fresh mother identity"
    )
    assert _spouse_names(graph, peter) == {"Rosine Steinmark", "Barbara Tannberg"}
    _assert_endpoints_resolve(graph)
