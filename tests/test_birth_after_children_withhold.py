"""R193 (M097/S05/T02): a stated birth LATER than every recorded child's
birth is withheld from the export while the person and the correct
parent-child edges survive (INV-03).

The measured shape is a garbage birth year on one row -- a cell misaligned
onto the wrong person, or a year that belongs to another generation. The
children's own rows all agree that they were born before it, so the birth is
the fact that cannot be true:

    father birth 1950, recorded children born 1900 and 1910

Every child edge is chronologically impossible under that birth, so the
existing pass (``_withhold_impossible_parent_child_edges``, INV-03) rejects
the EDGES and keeps the birth -- the family fragments and the export still
carries an impossible ``BIRT 1950``. These tests pin the other side of the
contradiction through the real seams: ``sanity.check_birth_after_children``
(the flag) and ``PersonGraph.reconcile_family_consistency`` +
``gedcom_export.write_gedcom`` (the withhold, seen from the export).

The graph pass is deliberately narrow, mirroring the M081/S03 death
retraction: the birth must be ONE statement, at least TWO children must be
dated strictly before it, and those children's winning birth statements must
cite at least two distinct documents, none of them the birth's own document.
A corroborated birth is never outvoted by children, and a single dated child
leaves the contradiction to the existing edge withhold.

Absence of evidence is not evidence of absence (the ``sanity`` module's own
rule): a missing or unparseable child birth is silence, never a
contradiction. All names are from the committed synthetic pool (INV-05); no
document text or URL enters a ledger line.
"""

from __future__ import annotations

import logging
from pathlib import Path

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Person, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.sanity import check_birth_after_children

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_birth_after_children_withhold")
_URL = "https://example.invalid/synthetic-family.txt"
_URL_CHILD_A = "https://example.invalid/synthetic-child-a.txt"
_URL_CHILD_B = "https://example.invalid/synthetic-child-b.txt"


def _person(graph, given, surname, *, suffix=None, url=_URL, **attrs):
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(
            person.id, **attrs,
            fact_sources={
                field: FactSource(url, f"synthetic {field}")
                for field in attrs
            },
        )
    return person


def _edge(graph, a_id, b_id, rel_type, url=_URL):
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=url,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _reconcile(graph):
    return graph.reconcile_family_consistency(_VARIANTS, _LOG)


def _changes(changes, action):
    return [change for change in changes if change.action == action]


def _has_edge(graph, a_id, b_id, rel_type):
    return any(
        rel.type == rel_type
        and rel.person_a == a_id
        and rel.person_b == b_id
        for rel in graph.relationships()
    )


def _indi_block(text: str, person_id: str) -> str:
    """The raw lines of one INDI record, located by its ``_SID`` handle
    (``person.id``), from ``0 @I1@ INDI`` to the next ``0 `` record."""
    blocks = [
        "0 " + part
        for part in text.split("\n0 ")
        if part.startswith("@") and " INDI" in part.split("\n", 1)[0]
    ]
    for block in blocks:
        if f"\n1 _SID {person_id}\n" in block + "\n":
            return block
    raise AssertionError(f"no INDI record for {person_id} in export")


def _indi_xref(text: str, person_id: str) -> str:
    block = _indi_block(text, person_id)
    return block.split()[1]


def _fam_records(text: str) -> list[tuple[str, set[str]]]:
    """Every FAM record with the xrefs of its HUSB/WIFE/CHIL members."""
    families: list[tuple[str, set[str]]] = []
    current: set[str] | None = None
    for line in text.splitlines():
        if line.startswith("0 @") and line.endswith(" FAM"):
            current = set()
            families.append((line.split()[1], current))
        elif line.startswith("0 "):
            current = None
        elif current is not None:
            parts = line.split()
            if len(parts) >= 3 and parts[1] in ("HUSB", "WIFE", "CHIL"):
                current.add(parts[2])
    return families


def _impossible_birth_family(graph):
    """A father whose stated birth (1950) follows both children's, with the
    two parent-child edges and two children citing distinct documents."""
    father = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1950", birth_place="Leipzig", sex="M",
    )
    child_a = _person(
        graph, "Christian", "Ehrenhold",
        birth_year="1900", url=_URL_CHILD_A,
    )
    child_b = _person(
        graph, "Anna", "Ehrenhold",
        birth_year="1910", url=_URL_CHILD_B,
    )
    for child in (child_a, child_b):
        _edge(graph, father.id, child.id, "parent-child")
    return father, child_a, child_b


# ---------------------------------------------------------------------------
# The flag: sanity sees a birth later than every recorded child's birth
# ---------------------------------------------------------------------------

def _bare(birth_year: str | None) -> Person:
    return Person(
        id="P1", primary_given="Gottlieb", primary_surname="Ehrenhold",
        birth_year=birth_year,
    )


def test_check_birth_after_children_flags_a_birth_later_than_the_children():
    violation = check_birth_after_children(_bare("1950"), ["1900", "1910"])
    assert violation is not None
    assert "1950" in violation.reason
    assert "1910" in violation.reason


def test_check_birth_after_children_keeps_a_plausible_birth():
    assert check_birth_after_children(_bare("1870"), ["1900", "1910"]) is None


def test_check_birth_after_children_keeps_a_birth_before_one_of_the_children():
    # One child born after the stated birth is consistent with it, so the
    # children do not all contradict the birth.
    assert check_birth_after_children(_bare("1905"), ["1900", "1920"]) is None


def test_check_birth_after_children_keeps_an_equal_year():
    # Equal years are ordinary year-precision noise, not the class this
    # check owns; the minimum-gap arm of check_parent_child already covers
    # a too-small gap.
    assert check_birth_after_children(_bare("1900"), ["1900"]) is None


def test_check_birth_after_children_keeps_an_unparseable_birth():
    assert check_birth_after_children(_bare(None), ["1900", "1910"]) is None
    assert check_birth_after_children(_bare("unknown"), ["1900", "1910"]) is None


def test_check_birth_after_children_keeps_undated_children():
    # Absence of evidence is not evidence of absence.
    assert check_birth_after_children(_bare("1950"), [None, "not-a-year"]) is None


def test_check_birth_after_children_ignores_the_undated_children_it_cannot_read():
    # The one dated child is before the birth; the unreadable one is silence,
    # not support in either direction.
    violation = check_birth_after_children(_bare("1950"), ["1900", None])
    assert violation is not None


# ---------------------------------------------------------------------------
# The withholder: the impossible birth leaves the person and the edges
# ---------------------------------------------------------------------------

def test_birth_later_than_children_is_withheld():
    graph = PersonGraph()
    father, _child_a, _child_b = _impossible_birth_family(graph)

    changes = _reconcile(graph)

    # The fact is rejected ...
    assert father.birth_year is None
    assert father.birth_place is None
    # ... the person is kept (INV-03) with the name intact ...
    assert graph.get_person(father.id) is not None
    assert father.primary_given == "Gottlieb"
    assert any(
        "withheld this person's stated birth (1950)" in note
        for note in father.notes
    )
    withheld = _changes(changes, "withhold-birth")
    assert len(withheld) == 1
    assert withheld[0].reason == "birth-after-children"
    assert withheld[0].person_id == father.id


def test_withheld_birth_keeps_the_correct_child_edges():
    # The point of withholding the FACT rather than the edges: the children
    # are not evidence against each other, so their edges survive.
    graph = PersonGraph()
    father, child_a, child_b = _impossible_birth_family(graph)

    changes = _reconcile(graph)

    assert father.birth_year is None
    assert _has_edge(graph, father.id, child_a.id, "parent-child")
    assert _has_edge(graph, father.id, child_b.id, "parent-child")
    withheld_edges = _changes(changes, "withhold-edge")
    assert withheld_edges == []
    families = graph.families(min_confidence=0.5)
    assert any(
        father.id == (family.husb_id or family.wife_id)
        and {child_a.id, child_b.id} <= set(family.child_ids)
        for family in families
    )


def test_birth_withhold_is_idempotent():
    graph = PersonGraph()
    father, _child_a, _child_b = _impossible_birth_family(graph)

    _reconcile(graph)
    changes_again = _reconcile(graph)

    assert father.birth_year is None
    assert _changes(changes_again, "withhold-birth") == []


def test_a_second_stated_birth_document_is_not_outvoted():
    # A restated birth is corroborated, and two children cannot outvote it
    # (the M081/S03 corroboration rule, mirrored).
    graph = PersonGraph()
    father, _child_a, _child_b = _impossible_birth_family(graph)
    graph.merge_person_attrs(
        father.id, birth_year="1950",
        fact_sources={
            "birth_year": FactSource(
                "https://example.invalid/synthetic-second-birth-doc.txt",
                "synthetic restated birth_year",
            ),
        },
    )
    assert len(father.statements_for("birth_year")) == 2

    _reconcile(graph)

    assert father.birth_year == "1950"


def test_a_single_dated_child_never_withholds_the_birth():
    # One child against one birth is not enough to say which side is wrong;
    # the existing edge withhold keeps judging that shape.
    graph = PersonGraph()
    father = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1950", birth_place="Leipzig", sex="M",
    )
    child = _person(graph, "Christian", "Ehrenhold", birth_year="1900",
                    url=_URL_CHILD_A)
    _edge(graph, father.id, child.id, "parent-child")

    changes = _reconcile(graph)

    assert father.birth_year == "1950"
    assert _changes(changes, "withhold-birth") == []


def test_children_citing_one_document_never_withhold_the_birth():
    # Two children restated by ONE document are one account of the family,
    # not independent corroboration of the contradiction.
    graph = PersonGraph()
    father = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1950", birth_place="Leipzig", sex="M",
    )
    for given, year in (("Christian", "1900"), ("Anna", "1910")):
        child = _person(graph, given, "Ehrenhold", birth_year=year, url=_URL_CHILD_A)
        _edge(graph, father.id, child.id, "parent-child")

    _reconcile(graph)

    assert father.birth_year == "1950"


def test_impossible_birth_leaves_the_persons_death_fact():
    # INV-03 shape: only the impossible fact is rejected.
    graph = PersonGraph()
    father, _child_a, _child_b = _impossible_birth_family(graph)
    graph.merge_person_attrs(
        father.id, death_year="1990",
        fact_sources={"death_year": FactSource(_URL, "synthetic death_year")},
    )

    _reconcile(graph)

    assert father.birth_year is None
    assert father.death_year == "1990"


# ---------------------------------------------------------------------------
# The export: the impossible BIRT is absent, the person and FAM survive
# ---------------------------------------------------------------------------

def _export(graph, tmp_path: Path) -> str:
    out_path = tmp_path / "synthetic.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5)
    return out_path.read_text(encoding="utf-8")


def test_impossible_birth_is_absent_from_the_gedcom(tmp_path):
    graph = PersonGraph()
    father, _child_a, _child_b = _impossible_birth_family(graph)
    # A control identity whose plausible birth must survive the same export.
    control = _person(
        graph, "Gottlieb", "Kienholz",
        birth_year="1877", birth_place="Leipzig", sex="M",
    )

    _reconcile(graph)
    text = _export(graph, tmp_path)

    impossible = _indi_block(text, father.id)
    assert "1 NAME Gottlieb /Ehrenhold/" in impossible
    assert "1 BIRT" not in impossible
    assert "2 DATE 1950" not in impossible

    plausible = _indi_block(text, control.id)
    assert "1 BIRT" in plausible
    assert "2 DATE 1877" in plausible


def test_the_withheld_birth_keeps_the_family_in_the_gedcom(tmp_path):
    graph = PersonGraph()
    father, child_a, child_b = _impossible_birth_family(graph)

    _reconcile(graph)
    text = _export(graph, tmp_path)

    father_xref = _indi_xref(text, father.id)
    child_xrefs = {_indi_xref(text, child_a.id), _indi_xref(text, child_b.id)}
    families = _fam_records(text)
    assert any(
        father_xref in members and child_xrefs <= members
        for _fam, members in families
    )


def test_plausible_birth_reaches_the_gedcom(tmp_path):
    # The negative half of the export check: an ordinary family keeps BIRT.
    graph = PersonGraph()
    father = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1870", birth_place="Leipzig", sex="M",
    )
    for given, year, url in (
        ("Christian", "1900", _URL_CHILD_A),
        ("Anna", "1910", _URL_CHILD_B),
    ):
        child = _person(graph, given, "Ehrenhold", birth_year=year, url=url)
        _edge(graph, father.id, child.id, "parent-child")

    _reconcile(graph)
    text = _export(graph, tmp_path)

    block = _indi_block(text, father.id)
    assert "1 BIRT" in block
    assert "2 DATE 1870" in block
