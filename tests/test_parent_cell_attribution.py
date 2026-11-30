"""Pin the parent-cell attribution fix (docs/open_tasks.md section 82 item 2).

The failure this file pins, measured on a real family-group sheet, was a
``mother:`` row whose surname cell is a blanked fill run (``___``) beside a
``father:`` row that states a real surname.  ``_is_placeholder`` used to know
only word placeholders, so the mother's ``___`` was read as a surname.  The
row then composed a name with a fake surname (``Elisabeth ___``) which the
identity machinery could not match (``normalize_name("___") == ""``), minting
one duplicate placeholder node per resolution site.  Those duplicate nodes
took both parent slots of the derived family, so the father cell read as the
mother's placeholder name -- and the real father's edge was refused by the
two-parent cap.

T01 fixed the parse (``odessa_tool/extraction.py``): a whole-cell run of two
or more underscores/dashes is a placeholder cell, not a name.  The mother row
therefore stays a *partially named* row -- given name usable, surname absent
-- and emission resolves it through its own name-free row anchor, exactly the
reopening contract ``tests/test_partial_parent_edge.py`` pins.  This module
pins the observable contract of that fix:

* the father exports as the father's stated name (in the father slot);
* the mother exports as the placeholder-bearing mother -- her stated given
  name only, never a fabricated ``___`` surname;
* no edge is fabricated: no ``___`` identity is minted, the subject has
  exactly the two parents the source states, and the mother's single source
  row maps to a single Person via one shared anchor.

Synthetic fixture only (INV-05): every name is drawn from ``SYNTHETIC_POOL``
(``scripts/scan_personal_data.py``); the place is the fixture batteries' own.
"""

from __future__ import annotations

import logging

from gedcom.parser import Parser

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import _is_placeholder, extract_relatives
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_parent_cell_attribution")

_DOC = "https://example.invalid/parent_cell_attribution.txt"

# The subject (Wilhelm Kessler) is the ``husband:`` row.  His parents are the
# ``father:`` row (a stated surname + given name) and the ``mother:`` row
# whose surname cell is a blanked fill run.  The mother is a real person the
# source states by given name and birth data; only her surname cell is
# blanked, so the fix keeps her and drops only the fabricated surname.
_TEXT = (
    "husband:   Kessler         Wilhelm          1865 Arzis\n"
    "wife:      Kessler         Katharina        1870 Arzis\n"
    "father:    Kessler         Johann           1840 Arzis\n"
    "mother:    ___             Elisabeth        1845 Arzis\n"
    "children:  Emma             1898 Arzis\n"
)

_SUBJECT = ("Wilhelm", "Kessler")
_FATHER = ("Johann", "Kessler")
_MOTHER_GIVEN = "Elisabeth"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _grandparent_facts(result):
    return [
        fact
        for fact in result.parent_child_facts
        if fact.parent_cell_origin == "grandparent"
    ]


def _father_fact(result):
    return next(
        fact
        for fact in _grandparent_facts(result)
        if fact.parent_sex == "M"
    )


def _mother_fact(result):
    return next(
        fact
        for fact in _grandparent_facts(result)
        if fact.parent_sex == "F"
    )


def _all_emitted_names(result) -> list[str]:
    names = [pf.raw_name for pf in result.person_facts]
    names += [fact.parent_name for fact in result.parent_child_facts]
    names += [fact.child_name for fact in result.parent_child_facts]
    names += [fact.co_parent_name for fact in result.parent_child_facts if fact.co_parent_name]
    names += [m.spouse_a_name for m in result.marriages]
    names += [m.spouse_b_name for m in result.marriages]
    return names


def _run_crawl(monkeypatch, text: str = _TEXT) -> PersonGraph:
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if (g, s) == _SUBJECT:
            return [SearchHit(document_url=_DOC, snippet=text)]
        return []

    def fake_fetch_document(session, doc_url, logger):
        return text if doc_url == _DOC else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_SUBJECT[0],
        surname=_SUBJECT[1],
        max_tree_search_depth=0,
        max_requests=10,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def _person(graph: PersonGraph, given: str, surname: str):
    return next(
        person
        for person in graph.people()
        if (person.primary_given, person.primary_surname) == (given, surname)
    )


# ---------------------------------------------------------------------------
# Extraction contract
# ---------------------------------------------------------------------------


def test_father_cell_keeps_the_fathers_stated_name():
    """A ``father:`` row with a stated surname is the father's own name.

    Before the fix the placeholder-bearing mother row could take the parent
    slot and the father cell surfaced the mother's placeholder name; the
    father row must stay fully named and must not carry partial-row fields.
    """
    result = extract_relatives(_TEXT, *_SUBJECT, _DOC)
    father = _father_fact(result)
    assert father.parent_name == " ".join(_FATHER)
    assert father.parent_sex == "M"
    assert father.parent_explicit_parts is None
    assert father.parent_identity_anchor is None


def test_mother_cell_keeps_her_given_name_and_no_fabricated_surname():
    """The ``___`` surname cell names nobody: the row is the mother's own row.

    The mother is real in the source (labelled ``mother:``, stated given name
    and birth data), so the row survives; only the fake surname is dropped.
    """
    result = extract_relatives(_TEXT, *_SUBJECT, _DOC)
    mother = _mother_fact(result)
    assert mother.parent_name == _MOTHER_GIVEN
    assert mother.parent_sex == "F"
    # Exactly one usable part (the given name); the surname part is absent.
    assert mother.parent_explicit_parts == (_MOTHER_GIVEN, "")


def test_mother_rows_edge_is_anchored_on_her_own_name_free_source_row():
    """The partial mother sources her edge only through a name-free anchor."""
    result = extract_relatives(_TEXT, *_SUBJECT, _DOC)
    mother = _mother_fact(result)
    anchor = mother.parent_identity_anchor
    assert anchor is not None
    assert anchor.startswith(_DOC + "#family-sheet:")
    # The anchor is a source-row position, never the name text.
    assert "___" not in anchor
    assert _MOTHER_GIVEN not in anchor


def test_mother_person_fact_and_her_edge_share_one_row_anchor():
    """One source row -> one Person: the PersonFact and the ParentChildFact
    must carry the same anchor, so no duplicate placeholder node is minted
    for the same row."""
    result = extract_relatives(_TEXT, *_SUBJECT, _DOC)
    mother_facts = [
        pf for pf in result.person_facts if pf.explicit_parts == (_MOTHER_GIVEN, "")
    ]
    assert len(mother_facts) == 1
    person_fact = mother_facts[0]
    assert person_fact.raw_name == _MOTHER_GIVEN
    assert person_fact.sex == "F"
    assert person_fact.identity_anchor is not None
    assert person_fact.identity_anchor == _mother_fact(result).parent_identity_anchor


def test_no_emitted_name_contains_the_placeholder_surname():
    """No fact in the extraction result fabricates a ``___`` name."""
    result = extract_relatives(_TEXT, *_SUBJECT, _DOC)
    assert _all_emitted_names(result)
    for name in _all_emitted_names(result):
        assert "___" not in name, f"fabricated placeholder name emitted: {name!r}"


def test_each_parent_row_sources_exactly_one_grandparent_edge():
    """The father row and the mother row each source one edge, to the one
    child the sheet states -- the placeholder cell adds no second edge."""
    result = extract_relatives(_TEXT, *_SUBJECT, _DOC)
    facts = _grandparent_facts(result)
    assert len(facts) == 2
    assert {fact.child_name for fact in facts} == {" ".join(_SUBJECT)}
    assert [fact.parent_name for fact in facts].count(" ".join(_FATHER)) == 1
    assert [fact.parent_name for fact in facts].count(_MOTHER_GIVEN) == 1


# ---------------------------------------------------------------------------
# Negative / boundary cases
# ---------------------------------------------------------------------------


def test_blank_run_predicate_requires_a_whole_cell_of_two_or_more_fill_chars():
    """Boundary of the cell-shape test: the fix may remove a fabricated
    placeholder name, never invent a new reading of part of a name."""
    for blanked in ("__", "___", "____", "_______", "--", "——", "—–"):
        assert _is_placeholder(blanked), blanked
    # A single fill character, a mixed cell, and a cell that merely contains
    # a fill run keep their previous reading (never inspected in part).
    for not_blanked in ("_", "-", "—", "__x__", "___ Marie", "Elisabeth", ""):
        assert not _is_placeholder(not_blanked), not_blanked


def test_mother_row_with_no_usable_cell_emits_no_edge_and_no_person():
    """INV-03 shape: a row that names nobody is rejected as a source, while
    the father row beside it still sources its edge."""
    text = (
        "husband:   Kessler         Wilhelm          1865 Arzis\n"
        "wife:      Kessler         Katharina        1870 Arzis\n"
        "father:    Kessler         Johann           1840 Arzis\n"
        "mother:    ___             ___              1845 Arzis\n"
    )
    result = extract_relatives(text, *_SUBJECT, _DOC)
    grandparent_names = {fact.parent_name for fact in _grandparent_facts(result)}
    assert grandparent_names == {" ".join(_FATHER)}
    assert all("___" not in name for name in _all_emitted_names(result))


def test_truncated_parent_cell_row_is_ignored_without_raising():
    """A malformed one-field ``mother:`` row has no name columns at all; the
    parse skips it (and the father's edge still comes through)."""
    text = (
        "husband:   Kessler         Wilhelm          1865 Arzis\n"
        "wife:      Kessler         Katharina        1870 Arzis\n"
        "father:    Kessler         Johann           1840 Arzis\n"
        "mother:    ___\n"
    )
    result = extract_relatives(text, *_SUBJECT, _DOC)
    grandparent_names = {fact.parent_name for fact in _grandparent_facts(result)}
    assert grandparent_names == {" ".join(_FATHER)}
    assert all("___" not in name for name in _all_emitted_names(result))


# ---------------------------------------------------------------------------
# End-to-end: the demo (crawl + GEDCOM export)
# ---------------------------------------------------------------------------


def test_subject_has_exactly_the_two_parents_the_source_states(monkeypatch):
    graph = _run_crawl(monkeypatch)
    wilhelm = _person(graph, *_SUBJECT)
    parents = [graph.get_person(pid) for pid in graph.parents_of(wilhelm.id)]
    # Exactly two -- the blank cell neither steals the father slot nor adds
    # a second placeholder parent.
    assert len(parents) == 2
    assert {
        ((person.primary_given, person.primary_surname), person.sex)
        for person in parents
    } == {(_FATHER, "M"), ((_MOTHER_GIVEN, ""), "F")}


def test_no_placeholder_identity_is_minted_by_the_crawl(monkeypatch):
    graph = _run_crawl(monkeypatch)
    assert all(
        "___" not in (person.primary_given or "")
        and "___" not in (person.primary_surname or "")
        for person in graph.people()
    )
    # One node for the mother's single source row -- not one per resolution
    # site (the recorded duplicate-node symptom).
    assert sum(
        1 for person in graph.people() if person.primary_given == _MOTHER_GIVEN
    ) == 1
    assert _person(graph, _MOTHER_GIVEN, "").primary_surname == ""


def test_gedcom_export_names_the_father_and_keeps_the_mother_surname_less(
    monkeypatch, tmp_path
):
    graph = _run_crawl(monkeypatch)
    out = tmp_path / "parent_cell_attribution.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")

    name_lines = [line for line in text.splitlines() if line.startswith("1 NAME")]
    assert "1 NAME Johann /Kessler/" in name_lines
    assert "1 NAME Elisabeth //" in name_lines
    assert all("___" not in line for line in name_lines)

    # The exported family really places the stated father in the father slot
    # (not the placeholder), with the placeholder-bearing mother beside him.
    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()

    def name_of(pointer: str) -> str:
        indi = next(e for e in root if e.get_tag() == "INDI" and e.get_pointer() == pointer)
        return next(c.get_value() for c in indi.get_child_elements() if c.get_tag() == "NAME")

    def pointer_named(name: str) -> str:
        return next(
            e.get_pointer()
            for e in root
            if e.get_tag() == "INDI"
            and any(
                c.get_tag() == "NAME" and c.get_value() == name
                for c in e.get_child_elements()
            )
        )

    subject_pointer = pointer_named("Wilhelm /Kessler/")
    parent_fams = [
        fam
        for fam in (e for e in root if e.get_tag() == "FAM")
        if any(
            child.get_tag() == "CHIL" and child.get_value() == subject_pointer
            for child in fam.get_child_elements()
        )
    ]
    assert len(parent_fams) == 1
    fam = parent_fams[0]
    members = {c.get_tag(): c.get_value() for c in fam.get_child_elements()}
    assert name_of(members["HUSB"]) == "Johann /Kessler/"
    assert name_of(members["WIFE"]) == "Elisabeth //"

    # No dangling family pointers in the round trip.
    fam_pointers = {e.get_pointer() for e in root if e.get_tag() == "FAM"}
    for indi in (e for e in root if e.get_tag() == "INDI"):
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in fam_pointers
