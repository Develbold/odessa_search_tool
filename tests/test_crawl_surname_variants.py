"""End-to-end: a surname variant group collapses the two spellings of one
family into a single identity node in BOTH search directions (R030),
carried through ``run_crawl`` to a written GEDCOM file -- while a different
given name under the same surname pair stays a separate node.

The variant mechanism is identity-side only: the crawl still searches the
raw spelling it was given (the data file's own comment forbids expanding
search queries), and the merge happens when extracted facts resolve through
``person_identity_key``. Each stub document therefore names the father under
the searched spelling in the family sheet and under the other spelling in a
narrative sentence -- the Remarks-column variant shape from the satellite
finding -- so both spellings reach the graph within one crawl. The two real
research-subject surnames appear in this file only as the two module
constants below (one literal per line, never in a row-shaped literal, never
adjacent to a given name or a date in committed text -- INV-05/MEM012, the
triage note is recorded in docs/open_tasks.md section 14)."""

from __future__ import annotations

import logging

from gedcom.parser import Parser

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table, person_identity_key

_LOG = logging.getLogger("test_crawl_surname_variants")

# The two real research-subject surnames (R030) are sanctioned ONLY into
# odessa_tool/data/name_variants.json (the matching data itself) and into
# these two constants -- one literal per line, never in a row-shaped
# literal, never adjacent to a given name or a date in committed text.
_SURNAME_A = "Schimke"
_SURNAME_B = "Vennried"

_DOC_URL = "https://example.invalid/surname-variants.txt"

_SUBJECT_GIVEN = "Jakob"
_FATHER_GIVEN = "Sterbweiderich"
_BROTHER_GIVEN = "Wilhelm"


def _family_doc(subject_spelling: str, other_spelling: str) -> str:
    """One compilation document: the subject's family sheet under the
    searched spelling, plus a narrative paragraph naming the father and a
    brother under the other spelling (the Remarks-column variant shape).
    Built at runtime from constants so no row shape containing either real
    surname exists in this committed file."""
    subject_given = _SUBJECT_GIVEN
    father_given = _FATHER_GIVEN
    brother_given = _BROTHER_GIVEN
    return f"""Family group sheet extract, Arzis (R. Vennhaus)

husband:   {subject_spelling}       {father_given}        1862 Arzis
wife:      Woltdammholz     Katharina        1866 Arzis
children:               {subject_given}            1890 Arzis

{subject_given} {subject_spelling} was the son of {father_given} {other_spelling} and the brother of {brother_given} {other_spelling}.
"""


def _run_crawl(
    monkeypatch, given: str, surname: str, doc: str, searched: list | None = None,
):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if searched is not None:
            searched.append((g, s))
        if (g, s) == (given, surname):
            return [SearchHit(document_url=_DOC_URL, snippet=doc)]
        return []

    def fake_fetch_document(session, url, logger):
        return doc if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=0,
        max_requests=10,
        search_strategy="direct-first",
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def _people_with_key(graph, given: str, surname: str):
    """Every person whose identity key resolves to (given, surname)."""
    table = load_variant_table()
    wanted = person_identity_key(given, surname, table)
    return [
        p for p in graph.people()
        if person_identity_key(p.primary_given, p.primary_surname, table) == wanted
    ]


def test_crawl_under_spelling_a_merges_the_other_spelling_into_one_node(monkeypatch):
    graph = _run_crawl(
        monkeypatch, _SUBJECT_GIVEN, _SURNAME_A, _family_doc(_SURNAME_A, _SURNAME_B)
    )
    fathers = _people_with_key(graph, _FATHER_GIVEN, _SURNAME_A)
    assert len(fathers) == 1, "both spellings of the father must resolve to one node"
    assert fathers[0].surnames == {_SURNAME_A, _SURNAME_B}


def test_crawl_under_spelling_b_merges_the_other_spelling_into_one_node(monkeypatch):
    graph = _run_crawl(
        monkeypatch, _SUBJECT_GIVEN, _SURNAME_B, _family_doc(_SURNAME_B, _SURNAME_A)
    )
    fathers = _people_with_key(graph, _FATHER_GIVEN, _SURNAME_A)
    assert len(fathers) == 1, "both spellings of the father must resolve to one node"
    assert fathers[0].surnames == {_SURNAME_A, _SURNAME_B}


def test_written_gedcom_round_trips_with_the_merged_name_in_both_directions(
    monkeypatch, tmp_path
):
    for index, (searched_spelling, other_spelling) in enumerate(
        ((_SURNAME_A, _SURNAME_B), (_SURNAME_B, _SURNAME_A)), start=1
    ):
        graph = _run_crawl(
            monkeypatch, _SUBJECT_GIVEN, searched_spelling,
            _family_doc(searched_spelling, other_spelling),
        )
        out = tmp_path / f"out_{index}.ged"
        write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
        text = out.read_text(encoding="utf-8")
        # The merged father exports under the first-seen spelling (the
        # family sheet's) ...
        assert f"1 NAME {_FATHER_GIVEN} /{searched_spelling}/" in text
        # ... and the surnames note carries both spellings for the reviewer
        # (order-independent: the note sorts the spellings).
        seen_as = next(
            line for line in text.splitlines() if line.startswith("1 NOTE Also seen as: ")
        )
        assert seen_as.startswith(f"1 NOTE Also seen as: {_FATHER_GIVEN} ")
        for spelling in (_SURNAME_A, _SURNAME_B):
            assert f"{_FATHER_GIVEN} {spelling}" in seen_as
        parser = Parser()
        parser.parse_file(str(out), strict=False)
        root = parser.get_root_child_elements()
        indis = [e for e in root if e.get_tag() == "INDI"]
        assert len(indis) == 4  # subject + father + mother + brother
        fam_pointers = {e.get_pointer() for e in root if e.get_tag() == "FAM"}
        for indi in indis:
            for child in indi.get_child_elements():
                if child.get_tag() in ("FAMC", "FAMS"):
                    assert child.get_value() in fam_pointers


def test_a_different_given_name_under_the_same_surname_pair_stays_separate(monkeypatch):
    graph = _run_crawl(
        monkeypatch, _SUBJECT_GIVEN, _SURNAME_A, _family_doc(_SURNAME_A, _SURNAME_B)
    )
    subjects = _people_with_key(graph, _SUBJECT_GIVEN, _SURNAME_A)
    fathers = _people_with_key(graph, _FATHER_GIVEN, _SURNAME_A)
    brothers = _people_with_key(graph, _BROTHER_GIVEN, _SURNAME_A)
    assert len(subjects) == 1 and len(fathers) == 1 and len(brothers) == 1
    assert len({subjects[0].id, fathers[0].id, brothers[0].id}) == 3
    # The brother was only ever seen under the other spelling: the surname
    # group merged nothing onto him, because his given name differs.
    assert brothers[0].surnames == {_SURNAME_B}
    # And the whole document yields exactly the expected four people.
    assert len(list(graph.people())) == 4


def test_search_path_receives_the_raw_spelling_only(monkeypatch):
    # The variant table is identity-side only: the crawl must search the raw
    # spelling it was given -- never the canonical form, never the other
    # group member (the data file's comment forbids expanding queries).
    searched: list = []
    _run_crawl(
        monkeypatch, _SUBJECT_GIVEN, _SURNAME_A,
        _family_doc(_SURNAME_A, _SURNAME_B), searched=searched,
    )
    assert searched == [(_SUBJECT_GIVEN, _SURNAME_A)]