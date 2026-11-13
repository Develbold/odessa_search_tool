"""Father generation resolution via the mother's spouse (M050/S04 T05).

One name can cover a father and his same-named son, and a register child row
states only ``Peter``. Resolving that bare cell with no birth data lands on
the default (oldest) identity, attaching the son's children to the
grandfather -- the Neu Arcis Peter Siedkamp shape. This suite pins the rule that
the father's generation is chosen through the row's mother cell:

* the mother cell is a candidate's recorded wife -> that candidate is the
  father, even when chronology alone would leave both generations viable;
* the mother cell is the recorded father's own mother -> the child is that
  generation's child, and the grandmother-as-mother cell stays withheld
  (T04's rule, here on the generation seam);
* the mother cell matches neither recorded wife -> chronology/age alone may
  pick the generation, but only when exactly one candidate is plausible;
  otherwise the father edge is withheld rather than guessed;
* one child never keeps two same-named fathers: when a later row names the
  other generation's wife, the stale father edge (and the mother edge from
  the stale generation's own couple) is withheld.

Every document is an inline synthetic-pool fixture (INV-05) and every
assertion is graph-level (Person nodes and relationship edges). The real
engine seam ``crawl.process_search_hit`` is driven directly so the test
controls document order; nothing about extraction or the crawl is stubbed.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph, Person
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_father_generation_resolution")

_URL_ELDER_SHEET = "https://example.invalid/steinmark-elder-family-sheet.txt"
_URL_YOUNGER_SHEET = "https://example.invalid/steinmark-younger-family-sheet.txt"
_URL_ELDER_BIRTHS = "https://example.invalid/steinmark-elder-birth-register.txt"
_URL_YOUNGER_BIRTHS = "https://example.invalid/steinmark-younger-birth-register.txt"
_URL_UNKNOWN_MOTHER = "https://example.invalid/steinmark-unreconciled-mother-register.txt"
_URL_DEATH = "https://example.invalid/steinmark-christina-death-register.txt"
_URL_DEATH_FIRST = "https://example.invalid/steinmark-christina-death-register-first.txt"
_URL_BIRTH_LATER = "https://example.invalid/steinmark-christina-birth-register-later.txt"

# The reviewed REG-FM geometry (tests/test_registers.py's layout), written
# against the header's own column starts so the parser's data-derived
# gutters land on the intended fields.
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


# Two generations of one name. The elder Peter (b. 1809) married Rosina
# Quellenfeld; their son Peter (b. 1844) married Rosine Tannberg. The son is
# listed among the elder couple's children, so his own birth data is recorded
# under the split identity exactly as the discovered family sheet did.
_SHEET_ELDER = (
    "Family Sheet\n"
    "\n"
    "husband:  Steinmark    Peter     1 Jan 1809 Arzis\n"
    "wife:     Quellenfeld  Rosina    1 Jan 1810 Arzis\n"
    "children:              Gottlieb  1 Jan 1832 Arzis\n"
    "                       Magdalene  1 Jan 1836 Arzis\n"
    "                       Peter      15 May 1844 Arzis\n"
)
_SHEET_YOUNGER = (
    "Family Sheet\n"
    "\n"
    "husband:  Steinmark    Peter     15 May 1844 Arzis\n"
    "wife:     Tannberg     Rosine    1 Jan 1832 Arzis\n"
    "children:              Christina  31 Aug 1866 Arzis\n"
    "                       Jakob      18 Jan 1870 Arzis\n"
)

# A child of the ELDER couple, born 1860: both Peters are chronologically
# plausible fathers (51y and 16y gaps, both inside the father bounds), so the
# generation can ONLY come from the mother cell naming the elder's wife.
_ELDER_BIRTHS = _register(
    "Neu Arcis Birth Records, 1855-1865 (R. Vennhaus)",
    [
        _reg_row("Steinmark, Alexander", "4 Feb", "1860 Neu Arcis", "Peter", "Quellenfeld, Rosina", pge="14"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="15"),
        _reg_row("Tannberg, Alexander", "9 Dec", "1864 Arzis", "Georg", "Kienholz, Katharina", pge="16"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina", pge="17"),
        _reg_row("Weber, Amalie", "14 Nov", "1865 Arzis", "Sterbweiderich", "Mueller, Christina", pge="18"),
    ],
)

# A child of the YOUNGER couple, born 1868: again both Peters are viable by
# chronology alone, and only the mother's recorded spouse decides.
_YOUNGER_BIRTHS = _register(
    "Neu Arcis Birth Records, 1865-1875 (R. Vennhaus)",
    [
        _reg_row("Steinmark, Ida", "18 Jan", "1868 Neu Arcis", "Peter", "Tannberg, Rosine", pge="14"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="15"),
        _reg_row("Tannberg, Alexander", "9 Dec", "1864 Arzis", "Georg", "Kienholz, Katharina", pge="16"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina", pge="17"),
        _reg_row("Weber, Amalie", "14 Nov", "1865 Arzis", "Sterbweiderich", "Mueller, Christina", pge="18"),
    ],
)

_UNKNOWN_MOTHER_BIRTHS = _register(
    "Neu Arcis Birth Records, 1845-1855 (R. Vennhaus)",
    [
        # Born 1848: the younger Peter (b. 1844) is implausibly young, so
        # chronology alone picks the elder; the non-wife mother cell is
        # withheld rather than minted.
        _reg_row("Steinmark, Emil", "9 Mar", "1848 Neu Arcis", "Peter", "Dornbrunn, Katharina", pge="14"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="15"),
        _reg_row("Tannberg, Alexander", "9 Dec", "1864 Arzis", "Georg", "Kienholz, Katharina", pge="16"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina", pge="17"),
        _reg_row("Weber, Amalie", "14 Nov", "1865 Arzis", "Sterbweiderich", "Mueller, Christina", pge="18"),
    ],
)

_AMBIGUOUS_BIRTHS = _register(
    "Neu Arcis Birth Records, 1865-1875 (R. Vennhaus)",
    [
        # Born 1868 with a mother cell that names neither recorded wife: both
        # Peters are chronologically plausible, so the father edge is
        # withheld instead of guessed.
        _reg_row("Steinmark, Otto", "2 Mar", "1868 Neu Arcis", "Peter", "Dornbrunn, Katharina", pge="14"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="15"),
        _reg_row("Tannberg, Alexander", "9 Dec", "1864 Arzis", "Georg", "Kienholz, Katharina", pge="16"),
        _reg_row("Weber, Amalie", "14 Nov", "1865 Arzis", "Sterbweiderich", "Mueller, Christina", pge="17"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina", pge="18"),
    ],
)

# The death row states the father's mother as the mother. Its when-blob is a
# DEATH date, so the row states no birth data of its own.
# Ordering pair for the repair test: a child of the YOUNGER couple who is on
# no family sheet. Its death row is visited first and names the grandmother
# (the elder's wife), so with no recorded father yet the child reads as the
# elder couple's; the birth row then names the son's wife and the edge moves.
_DEATH_FIRST_REGISTER = _register(
    "Neu Arcis Death Records, 1865-1875 (R. Vennhaus)",
    [
        _reg_row("Steinmark, Gustav", "2 Mar", "1869 Neu Arcis", "Peter", "Quellenfeld, Rosina", pge="14"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina", pge="15"),
        _reg_row("Weber, Amalie", "14 Nov", "1865 Arzis", "Sterbweiderich", "Mueller, Christina", pge="16"),
        _reg_row("Dornbrunn, Jakob", "28 Dec", "1866 Arzis", "Adam", "Quellmoor, Eva", pge="17"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="18"),
    ],
)
_BIRTH_LATER_REGISTER = _register(
    "Neu Arcis Birth Records, 1865-1875 (R. Vennhaus)",
    [
        _reg_row("Steinmark, Gustav", "9 Mar", "1868 Neu Arcis", "Peter", "Tannberg, Rosine", pge="14"),
        _reg_row("Dornfeld, Lydia", "18 Oct", "1863 Neu Arcis", "Sterbweiderich", "Dornfeld, Christine", pge="15"),
        _reg_row("Tannberg, Alexander", "9 Dec", "1864 Arzis", "Georg", "Kienholz, Katharina", pge="16"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Mueller, Christina", pge="17"),
        _reg_row("Weber, Amalie", "14 Nov", "1865 Arzis", "Sterbweiderich", "Mueller, Christina", pge="18"),
    ],
)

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


def _build_two_generations() -> PersonGraph:
    graph = _new_graph()
    subject = _subject(graph, "Peter", "Steinmark")
    _hit(graph, subject, _SHEET_ELDER, _URL_ELDER_SHEET)
    _hit(graph, subject, _SHEET_YOUNGER, _URL_YOUNGER_SHEET)
    return graph


# ---------------------------------------------------------------------------
# Graph-level assertions
# ---------------------------------------------------------------------------

def _peters(graph: PersonGraph) -> list[Person]:
    return [
        person for person in graph.people()
        if person.primary_given == "Peter" and person.primary_surname == "Steinmark"
    ]


def _elder_peter(graph: PersonGraph) -> Person:
    return next(p for p in _peters(graph) if p.birth_year and "1809" in p.birth_year)


def _younger_peter(graph: PersonGraph) -> Person:
    return next(p for p in _peters(graph) if p.birth_year and "1844" in p.birth_year)


def _people_named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def _is_child_of(graph: PersonGraph, parent: Person, child: Person) -> bool:
    return any(
        rel.type == "parent-child"
        and rel.person_a == parent.id
        and rel.person_b == child.id
        for rel in graph.relationships()
    )


def _person_named(graph: PersonGraph, given: str, surname: str) -> Person:
    matches = _people_named(graph, given, surname)
    assert len(matches) == 1, f"expected exactly one {given} {surname}, got {matches}"
    return matches[0]


def _assert_one_peter_father(graph: PersonGraph) -> None:
    peter_ids = {p.id for p in _peters(graph)}
    for child in graph.people():
        fathers = [
            graph.get_person(pid) for pid in graph.parents_of(child.id)
            if pid in peter_ids
        ]
        assert len(fathers) <= 1, (
            f"{child.display_name()} must not have two same-named Peter fathers: "
            f"{[f.id for f in fathers]}"
        )


def _assert_endpoints_resolve(graph: PersonGraph) -> None:
    known_ids = {p.id for p in graph.people()}
    assert all(
        rel.person_a in known_ids and rel.person_b in known_ids
        for rel in graph.relationships()
    ), "every relationship endpoint must resolve to an existing person"


# ---------------------------------------------------------------------------
# The mother's recorded spouse decides the generation
# ---------------------------------------------------------------------------

def test_each_child_attaches_to_the_generation_its_mothers_spouse_names():
    graph = _build_two_generations()
    elder = _elder_peter(graph)
    younger = _younger_peter(graph)
    assert elder.id != younger.id

    # Alexander (b. 1860): the mother cell names the ELDER's wife, and both
    # Peters are viable by chronology alone (51y and 16y gaps) -- only the
    # mother's spouse can pick the generation.
    alexander = _subject(graph, "Alexander", "Steinmark")
    _hit(graph, alexander, _ELDER_BIRTHS, _URL_ELDER_BIRTHS)
    alexander = _person_named(graph, "Alexander", "Steinmark")
    assert _is_child_of(graph, elder, alexander), (
        "the row's mother cell names the elder Peter's wife, so the elder "
        "generation is the father"
    )
    assert not _is_child_of(graph, younger, alexander)

    # Ida (b. 1868): the mother cell names the YOUNGER's wife, again with
    # both generations chronologically viable.
    ida = _subject(graph, "Ida", "Steinmark")
    _hit(graph, ida, _YOUNGER_BIRTHS, _URL_YOUNGER_BIRTHS)
    ida = _person_named(graph, "Ida", "Steinmark")
    assert _is_child_of(graph, younger, ida), (
        "the row's mother cell names the son's wife, so the son is the father"
    )
    assert not _is_child_of(graph, elder, ida)

    # Each child keeps exactly the one mother its row names.
    assert {graph.get_person(pid).display_name() for pid in graph.parents_of(alexander.id)} == {
        "Peter Steinmark", "Rosina Quellenfeld",
    }
    assert {graph.get_person(pid).display_name() for pid in graph.parents_of(ida.id)} == {
        "Peter Steinmark", "Rosine Tannberg",
    }

    _assert_one_peter_father(graph)
    _assert_endpoints_resolve(graph)


def test_grandmother_death_row_keeps_the_recorded_younger_father():
    graph = _build_two_generations()
    elder = _elder_peter(graph)
    younger = _younger_peter(graph)

    christina = _subject(graph, "Christina", "Steinmark")
    _hit(graph, christina, _DEATH_REGISTER, _URL_DEATH)
    christina = _person_named(graph, "Christina", "Steinmark")

    # The death row names the family's grandmother. The child already has her
    # birth sheet's father (the son), so the generation does not move.
    assert _is_child_of(graph, younger, christina)
    assert not _is_child_of(graph, elder, christina)
    grandmother = _person_named(graph, "Rosina", "Quellenfeld")
    assert not _is_child_of(graph, grandmother, christina), (
        "the father's mother must never become this child's mother"
    )
    assert any("grandmother" in note for note in christina.notes)
    _assert_one_peter_father(graph)
    _assert_endpoints_resolve(graph)


# ---------------------------------------------------------------------------
# Unknown mother: chronology decides, or the edge is withheld
# ---------------------------------------------------------------------------

def test_unknown_mother_cell_falls_back_to_chronology():
    graph = _build_two_generations()
    elder = _elder_peter(graph)
    younger = _younger_peter(graph)

    emil = _subject(graph, "Emil", "Steinmark")
    _hit(graph, emil, _UNKNOWN_MOTHER_BIRTHS, _URL_UNKNOWN_MOTHER)
    emil = _person_named(graph, "Emil", "Steinmark")

    # b. 1848: the son (b. 1844) is implausibly young as a father, so the
    # elder generation is the only chronologically viable one.
    assert _is_child_of(graph, elder, emil)
    assert not _is_child_of(graph, younger, emil)
    # The register layer still emits a named PersonFact for the withheld
    # mother cell (T04's recorded residual, R004's named-individual contract),
    # so the node exists -- but it never becomes a parent.
    katharinas = _people_named(graph, "Katharina", "Dornbrunn")
    assert all(
        not any(
            pid == emil.id for pid in graph.children_of(person.id)
        )
        for person in katharinas
    ), "an unreconciled non-wife mother cell must not become the child's mother"
    assert any("does not match this mother cell" in note for note in emil.notes)
    _assert_one_peter_father(graph)
    _assert_endpoints_resolve(graph)


def test_ambiguous_generation_withholds_the_father_edge(caplog):
    graph = _build_two_generations()
    elder = _elder_peter(graph)
    younger = _younger_peter(graph)

    otto = _subject(graph, "Otto", "Steinmark")
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        _hit(graph, otto, _AMBIGUOUS_BIRTHS, _URL_UNKNOWN_MOTHER)
    otto = _person_named(graph, "Otto", "Steinmark")

    # b. 1868 with a mother cell naming neither wife: both Peters are
    # plausible, so neither is guessed -- the child keeps its node and an
    # INV-03 note, and no father edge is recorded.
    assert not _is_child_of(graph, elder, otto)
    assert not _is_child_of(graph, younger, otto)
    assert any(
        "no stated data picks one generation" in note for note in otto.notes
    ), "the withheld father edge must carry an INV-03 note"
    assert any(
        "[father-cell]" in record.getMessage()
        and "reason=father-generation-ambiguous" in record.getMessage()
        for record in caplog.records
    ), "the withheld father generation logs its reason"
    _assert_endpoints_resolve(graph)


# ---------------------------------------------------------------------------
# One child, one Peter: a later row naming the other generation's wife moves
# the edge instead of adding a second father
# ---------------------------------------------------------------------------

def test_later_wife_row_moves_the_edge_and_drops_the_stale_father():
    graph = _build_two_generations()
    elder = _elder_peter(graph)
    younger = _younger_peter(graph)

    # First visit: the child is on no family sheet yet, and the death row names
    # the grandmother. With no recorded father, that cell reads as the elder's
    # wife, so the child is (wrongly) attached to the elder generation.
    gustav = _subject(graph, "Gustav", "Steinmark")
    _hit(graph, gustav, _DEATH_FIRST_REGISTER, _URL_DEATH_FIRST)
    gustav = _person_named(graph, "Gustav", "Steinmark")
    assert _is_child_of(graph, elder, gustav), (
        "precondition: with no birth row yet the grandmother cell reads as the "
        "elder couple's child"
    )

    # Second visit: the child's own birth row names the son's wife. That is
    # positive evidence the earlier generation was wrong, so the edge moves.
    _hit(graph, gustav, _BIRTH_LATER_REGISTER, _URL_BIRTH_LATER)
    assert _is_child_of(graph, younger, gustav)
    assert not _is_child_of(graph, elder, gustav), (
        "the stale same-named father edge must be withheld, not kept alongside"
    )
    grandmother = _person_named(graph, "Rosina", "Quellenfeld")
    assert not _is_child_of(graph, grandmother, gustav), (
        "the mother edge built from the contradictory cell moves with the father"
    )
    assert {graph.get_person(pid).display_name() for pid in graph.parents_of(gustav.id)} == {
        "Peter Steinmark", "Rosine Tannberg",
    }
    assert any(
        "other same-named generation" in note for note in gustav.notes
    ), "the replaced father edge must carry an INV-03 note"
    _assert_one_peter_father(graph)
    _assert_endpoints_resolve(graph)
