"""P4880 (the isolated 1881 child) and the second-family note (M060/S04 T02).

The measured shape: a register row states a child's father as a bare cell
(``Karl``) and the mother as ``Musterberg, Dorothea`` -- the MARRIED name, the
father's own surname -- while the recorded Karl's wife carries a different
surname. Read together the two cells name a couple that is not any recorded
family of that name: a second family of a same-named father. M060
deliberately does not split the father (that is M061), so the child must stay
isolated with a reviewable note instead of being linked father-only to the
fused identity.

Three behaviours are pinned here, all through the real engine seam
(``crawl.process_search_hit`` driving the real register parser and crawl):

1. A unique recorded father: the child node is kept, carries the note naming
   the distinct family, gets NO parent edge, and no second Karl node is
   minted (the father cell resolves to the recorded identity).
2. An ambiguous father generation (two same-named Karls, both chronologically
   viable): the child is kept with the same note and no parent edge -- the
   ambiguity must not be "fixed" by picking a generation.
3. The control shapes that must keep today's behaviour: a mother cell naming
   an UNRELATED surname still gets the historic father-only link (chronology
   may pick the recorded father there), and a child already recorded beside a
   sibling under the same father is not "the only member of that family", so
   the second-family claim does not fire.

Every name is drawn from the committed synthetic pool
(``scripts/scan_personal_data.py``) -- shape only, never real names.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph, Person, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_isolated_parent_cell_note")

_URL_SHEET = "https://example.invalid/quirlbach-karl-family-sheet.txt"
_URL_SHEET_ELDER = "https://example.invalid/quirlbach-karl-elder-family-sheet.txt"
_URL_SHEET_YOUNGER = "https://example.invalid/quirlbach-karl-younger-family-sheet.txt"
_URL_REGISTER = "https://example.invalid/quirlbach-johann-birth-register.txt"
_URL_REGISTER_CONTROL = "https://example.invalid/quirlbach-johann-control-register.txt"

_SURNAME = "Quirlbach"
_FATHER = ("Karl", _SURNAME)
_WIFE = ("Rosina", "Vogt")
_ELDER_WIFE = ("Rosina", "Braun")
_CHILD = ("Johann", _SURNAME)
# The mother cell as the register writes it: the married name, i.e. the
# father's own surname with the second wife's given name.
_MOTHER_CELL = "Quirlbach, Dorothea"
# The control cell: a different surname (the ordinary unreconciled shape).
_FOREIGN_MOTHER_CELL = "Dornbrunn, Katharina"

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


# The recorded family the father cell's name already denotes: Karl + Rosina.
_SHEET = (
    "Family Sheet\n"
    "\n"
    "husband:  Quirlbach   Karl      1 Jan 1856 Arzis\n"
    "wife:     Vogt        Rosina    1 Jan 1860 Arzis\n"
)

# Two generations of one name, both viable as an 1881 child's father: the
# elder Karl (b. 1830) married Rosina Braun, their son Karl (b. 1856) married
# Rosina Vogt. The child's mother cell names neither wife, so no stated data
# picks a generation -- the measured P4880 shape.
_SHEET_ELDER = (
    "Family Sheet\n"
    "\n"
    "husband:  Quirlbach   Karl      1 Jan 1830 Arzis\n"
    "wife:     Braun       Rosina    1 Jan 1835 Arzis\n"
    "children:              Karl      1 Jan 1856 Arzis\n"
)
_SHEET_YOUNGER = (
    "Family Sheet\n"
    "\n"
    "husband:  Quirlbach   Karl      1 Jan 1856 Arzis\n"
    "wife:     Vogt        Rosina    1 Jan 1860 Arzis\n"
)

# Five data rows keep the document columnar; the padding rows name unrelated
# families so the register's parent-pair derivations stay inert.
_PAD_ROWS = [
    _reg_row("Weber, Otto", "2 Mar", "1884 Arzis", "Sterbweiderich", "Mueller, Christina", pge="16"),
    _reg_row("Weber, Amalie", "14 Nov", "1885 Arzis", "Sterbweiderich", "Mueller, Christina", pge="17"),
    _reg_row("Dornbrunn, Jakob", "28 Dec", "1886 Arzis", "Adam", "Quellmoor, Eva", pge="18"),
    _reg_row("Dornbrunn, Eva", "3 Jan", "1889 Arzis", "Adam", "Quellmoor, Eva", pge="19"),
]


def _birth_register(mother_cell: str) -> str:
    return _register(
        "Neu Arcis Birth Records, 1880-1890",
        [
            _reg_row(
                "Quirlbach, Johann", "10 May", "1881 Neu Arcis", "Karl",
                mother_cell,
            ),
            *_PAD_ROWS,
        ],
    )


_REGISTER = _birth_register(_MOTHER_CELL)
_CONTROL_REGISTER = _birth_register(_FOREIGN_MOTHER_CELL)


def _hit(graph: PersonGraph, subject: Person, text: str, url: str) -> None:
    """One (subject, document) unit through the real parser and crawl."""
    crawl.process_search_hit(
        graph, subject, subject.primary_given, subject.primary_surname,
        text, url, 0, config=None,
        variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _people_named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _is_child_of(graph: PersonGraph, parent: Person, child: Person) -> bool:
    return any(
        rel.type == "parent-child"
        and rel.person_a == parent.id
        and rel.person_b == child.id
        for rel in graph.relationships()
    )


def _parent_ids(graph: PersonGraph, person: Person) -> list[str]:
    return graph.parents_of(person.id)


def _second_family_notes(person: Person) -> list[str]:
    return [note for note in person.notes if "the source names a distinct" in note]


# ---------------------------------------------------------------------------
# 1. The measured shape: one recorded Karl, the married-name mother cell
# ---------------------------------------------------------------------------

def test_second_family_keeps_the_child_isolated_with_the_note():
    graph = PersonGraph()
    _hit(graph, graph.get_or_create_person(*_FATHER, _VARIANTS, 0), _SHEET, _URL_SHEET)
    child = graph.get_or_create_person(*_CHILD, _VARIANTS, 0)
    _hit(graph, child, _REGISTER, _URL_REGISTER)

    karls = _people_named(graph, *_FATHER)
    assert len(karls) == 1, (
        "the father cell must resolve to the one recorded identity, never mint "
        f"a second bare Karl node: {[person.id for person in karls]}"
    )
    karl = karls[0]
    child = _people_named(graph, *_CHILD)[0]

    # The child node is kept (INV-03) and carries no parent edge at all:
    # linking father-only would be the father-fusion guess M061 resolves.
    assert _parent_ids(graph, child) == []
    assert not _is_child_of(graph, karl, child)

    # The reviewable note names the distinct family and the unresolved fusion.
    notes = _second_family_notes(child)
    assert notes, child.notes
    assert "the source names a distinct Karl Quirlbach + Dorothea Quirlbach family" in notes[0]
    assert "the father fusion is unresolved" in notes[0]
    assert "verify against the source documents" in notes[0]
    assert "family_sheet_parent_child_fact" in notes[0]

    # The note is attached to the recorded father identity too, so the M061
    # reviewer can act on it without re-deriving the row.
    assert _second_family_notes(karl), karl.notes


# ---------------------------------------------------------------------------
# 2. An ambiguous father generation: the ambiguity is not resolved by guessing
# ---------------------------------------------------------------------------

def test_ambiguous_same_name_father_keeps_the_child_isolated():
    graph = PersonGraph()
    elder_subject = graph.get_or_create_person(*_FATHER, _VARIANTS, 0)
    _hit(graph, elder_subject, _SHEET_ELDER, _URL_SHEET_ELDER)
    younger_subject = graph.get_or_create_person(*_FATHER, _VARIANTS, 0)
    _hit(graph, younger_subject, _SHEET_YOUNGER, _URL_SHEET_YOUNGER)

    karls = _people_named(graph, *_FATHER)
    assert len({person.id for person in karls}) == 2, (
        f"the fixture needs two same-named Karl identities: {[p.id for p in karls]}"
    )

    child = graph.get_or_create_person(*_CHILD, _VARIANTS, 0)
    _hit(graph, child, _REGISTER, _URL_REGISTER)
    child = _people_named(graph, *_CHILD)[0]

    # Neither generation is linked: the row's data picks none.
    assert _parent_ids(graph, child) == []
    for karl in _people_named(graph, *_FATHER):
        assert not _is_child_of(graph, karl, child)

    notes = _second_family_notes(child)
    assert notes, child.notes
    assert "the source names a distinct Karl Quirlbach + Dorothea Quirlbach family" in notes[0]


# ---------------------------------------------------------------------------
# 3. Controls: today's behaviour is untouched for the shapes it describes
# ---------------------------------------------------------------------------

def test_foreign_mother_surname_keeps_the_historic_father_only_link():
    graph = PersonGraph()
    _hit(graph, graph.get_or_create_person(*_FATHER, _VARIANTS, 0), _SHEET, _URL_SHEET)
    child = graph.get_or_create_person(*_CHILD, _VARIANTS, 0)
    _hit(graph, child, _CONTROL_REGISTER, _URL_REGISTER_CONTROL)
    karl = _people_named(graph, *_FATHER)[0]
    child = _people_named(graph, *_CHILD)[0]

    # A cell naming an unrelated surname says nothing about a second family:
    # the recorded father's own data picks him, and his edge is kept.
    assert _is_child_of(graph, karl, child)
    assert not _second_family_notes(child), child.notes
    assert any("does not match this mother cell" in note for note in child.notes), child.notes


def test_the_note_requires_the_child_to_be_the_familys_only_member():
    graph = PersonGraph()
    father = graph.get_or_create_person(*_FATHER, _VARIANTS, 0)
    child = graph.get_or_create_person(*_CHILD, _VARIANTS, 0)
    assert crawl._is_only_member_of_stated_family(graph, child, (father,))

    sibling = graph.get_or_create_person("Magdalene", _SURNAME, _VARIANTS, 0)
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=father.id,
        person_b=sibling.id,
        confidence=0.85,
        evidence=Evidence(
            document_url=_URL_SHEET, search_name="", category="",
            snippet_text="", pattern_name="synthetic",
        ),
    ))
    graph.add_relationship(Relationship(
        type="sibling",
        person_a=child.id,
        person_b=sibling.id,
        confidence=0.85,
        evidence=Evidence(
            document_url=_URL_SHEET, search_name="", category="",
            snippet_text="", pattern_name="synthetic",
        ),
    ))
    assert not crawl._is_only_member_of_stated_family(graph, child, (father,)), (
        "a child recorded beside a sibling under the same father is a member of "
        "that family, not of a second one"
    )


def test_the_second_family_predicate_requires_the_fathers_surname_and_a_wife():
    graph = PersonGraph()
    karl = graph.get_or_create_person(*_FATHER, _VARIANTS, 0)
    wife = graph.get_or_create_person(*_WIFE, _VARIANTS, 0)
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=karl.id,
        person_b=wife.id,
        confidence=0.85,
        evidence=Evidence(
            document_url=_URL_SHEET, search_name="", category="",
            snippet_text="", pattern_name="synthetic",
        ),
    ))

    # The married-name cell: the father's surname beside the recorded wife's
    # DIFFERENT one -- the second-family shape.
    assert crawl._states_distinct_second_family(
        graph, *_FATHER, (karl,), _MOTHER_CELL, _VARIANTS,
    )
    # An unrelated surname is the ordinary unreconciled cell, not a second
    # family (the control shape above keeps its father-only link).
    assert not crawl._states_distinct_second_family(
        graph, *_FATHER, (karl,), _FOREIGN_MOTHER_CELL, _VARIANTS,
    )
    # A surname the recorded wife already carries is not a distinct family.
    assert not crawl._states_distinct_second_family(
        graph, *_FATHER, (karl,), "Vogt, Dorothea", _VARIANTS,
    )
    # No recorded wife means nothing to conflict with: fail closed.
    unwed_graph = PersonGraph()
    lonely = unwed_graph.get_or_create_person(*_FATHER, _VARIANTS, 0)
    assert not crawl._states_distinct_second_family(
        unwed_graph, *_FATHER, (lonely,), _MOTHER_CELL, _VARIANTS,
    )
