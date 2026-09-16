"""Provenance notes must say who the relationship was with.

``_format_provenance`` used to render only the relationship type, the
confidence, the pattern and the source document -- never the other
person. Two different candidates pulled off the same family sheet by the
same pattern therefore produced byte-identical notes, so a parent with
four children carried the same anonymous sentence four times, and there
was no way to tell which child each one was about.
"""

from __future__ import annotations

from pathlib import Path

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _rel(rel_type: str, a: str, b: str, confidence: float = 0.85) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=a,
        person_b=b,
        confidence=confidence,
        evidence=Evidence(
            document_url="https://example.invalid/Sterbweideent.txt",
            search_name="Lydia Steinmark",
            category="",
            snippet_text="husband: Tannberg Gottlieb   wife: Steinmark Lydia",
            pattern_name="family_sheet_parent_child_fact",
        ),
    )


def _mother_with_four_children() -> tuple[PersonGraph, list[str]]:
    graph = PersonGraph()
    mother = graph.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    graph.set_generation_root(mother.id)
    child_names = ["Otto", "Emma", "Adele", "Luci"]
    for name in child_names:
        child = graph.get_or_create_person(name, "Tannberg", VARIANTS, 1)
        # Below min_confidence_for_structural_fam, so each lands as an
        # INDI note rather than being promoted into a FAM.
        graph.add_relationship(_rel("parent-child", mother.id, child.id, confidence=0.2))
    return graph, child_names


def test_each_child_gets_a_distinguishable_note(tmp_path: Path):
    graph, child_names = _mother_with_four_children()
    path = tmp_path / "out.ged"
    write_gedcom(graph, path, min_confidence_for_structural_fam=0.5)
    text = path.read_text(encoding="utf-8")

    for name in child_names:
        assert f"{name} Tannberg" in text, f"the note must name {name}"


def test_a_parents_notes_are_not_all_identical(tmp_path: Path):
    """The regression itself: four candidates, four distinct notes."""
    graph, _ = _mother_with_four_children()
    path = tmp_path / "out.ged"
    write_gedcom(graph, path, min_confidence_for_structural_fam=0.5)

    notes = _indi_notes(path, "Lydia /Steinmark/")
    assert len(notes) == 4
    assert len(set(notes)) == 4, "each candidate must render differently"


def test_the_note_says_which_side_of_a_parent_child_link_this_person_is(tmp_path: Path):
    graph, _ = _mother_with_four_children()
    path = tmp_path / "out.ged"
    write_gedcom(graph, path, min_confidence_for_structural_fam=0.5)

    mother_notes = " ".join(_indi_notes(path, "Lydia /Steinmark/"))
    child_notes = " ".join(_indi_notes(path, "Otto /Tannberg/"))
    assert "parent of Otto Tannberg" in mother_notes
    assert "child of Lydia Steinmark" in child_notes


def test_the_same_relationship_is_not_noted_twice(tmp_path: Path):
    """A genuinely identical entry -- the same pair, same evidence -- is
    still collapsed, the way Person.notes already collapses its own."""
    graph = PersonGraph()
    a = graph.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    graph.set_generation_root(a.id)
    b = graph.get_or_create_person("Martha", "Steinmark", VARIANTS, 1)
    # Two edges for one pair that differ only in direction, so
    # add_relationship's own (a -> b) dedup does not catch them.
    graph.add_relationship(_rel("sibling", a.id, b.id, confidence=0.2))
    graph.add_relationship(_rel("sibling", b.id, a.id, confidence=0.2))

    path = tmp_path / "out.ged"
    write_gedcom(graph, path, min_confidence_for_structural_fam=0.5)

    notes = _indi_notes(path, "Lydia /Steinmark/")
    assert len(notes) == len(set(notes)), "identical entries must collapse"


def test_family_notes_name_both_people(tmp_path: Path):
    graph = PersonGraph()
    mother = graph.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    graph.set_generation_root(mother.id)
    child = graph.get_or_create_person("Otto", "Tannberg", VARIANTS, 1)
    graph.add_relationship(_rel("parent-child", mother.id, child.id, confidence=0.9))

    path = tmp_path / "out.ged"
    write_gedcom(graph, path, min_confidence_for_structural_fam=0.5)
    text = path.read_text(encoding="utf-8")

    assert "0 @F1@ FAM" in text, "a confident link is promoted to a FAM"
    assert "Lydia Steinmark" in text and "Otto Tannberg" in text


def _indi_notes(path: Path, name_line: str) -> list[str]:
    """The note entries on one INDI, reassembled from CONC/CONT."""
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line == f"1 NAME {name_line}")
    record: list[str] = []
    for line in lines[start:]:
        if line.startswith("0 ") and record:
            break
        record.append(line)

    text = ""
    collecting = False
    for line in record:
        if line.startswith("1 NOTE "):
            collecting, text = True, line[len("1 NOTE "):]
        elif collecting and line.startswith("2 CONT"):
            text += "\n" + line[len("2 CONT "):]
        elif collecting and line.startswith("2 CONC"):
            text += line[len("2 CONC "):]
        elif collecting:
            break
    return [entry for entry in text.split("\n") if entry.strip()]
