"""S03 "After this" demo (M047): a death-only discrepancy never mints a
hollow duplicate on a full Gottlieb-shape family sheet.

The shape: one family sheet names a husband, two wives and six children.
A second document (a death sheet on a *different* URL) restates the
husband's birth data identically -- same name, same birth date, same birth
place -- but gives a death year far outside the source-noise margin of the
one the family sheet itself states. Before M047/S03 that conflicting death
year was surfaced as "Possible distinct person merged: conflicting death
year ... -- likely two different same-named people", and the hollow
duplicate it implied (the P3531 beside P798 shape) sat next to the real
subject even though the two people agreed on everything that anchors an
identity: name, birth date and birth place.

After M047/S03 the husband stays exactly ONE Person node carrying a
reviewable "Sources disagree on death year: ... -- keeping the first.
Verify against the source documents." note. Both wives and all six
children are still nodes, both marriages are still recorded (the first
wife's external death year also exercises S01's kept-with-conflict
path, which must not drop the marriage), and neither the merged-identity
note nor the split-identity note appears.

All names and places here are synthetic (INV-05)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_DEATH_SHEET_URL = "https://example.invalid/tannenfeld_death_sheet.txt"
_FAMILY_SHEET_URL = "https://example.invalid/tannenfeld_family_sheet.txt"

# Doc A (read first): the death sheet. It restates the husband's birth data
# exactly as the family sheet does, but states a death year 26 years after
# the family sheet's own -- a death-only discrepancy, well beyond
# CONFLICTING_YEAR_GAP_THRESHOLD (18). It also carries the first wife's death
# year (1890), which precedes the 1900 marriage the family sheet records --
# S01's kept-with-conflict shape, from a different document than the marriage.
_DEATH_SHEET_TEXT = (
    "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg   d. 1945 in Wittenberg\n"
    "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg   d. 1890 in Wittenberg\n"
)

# Doc B: the full family sheet -- husband, two wives, six children. The
# husband's own death year (1919) conflicts with doc A's (1945) while name +
# birth date + birth place agree. The first wife's row claims the 1900
# marriage (after the death year doc A recorded); the second wife's row
# states the earlier 1882 marriage.
_FAMILY_SHEET_TEXT = (
    "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg   d. 1919 in Wittenberg\n"
    "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg   m. 8 Jan 1900 in Wittenberg\n"
    "wife:      Kienholz        Elisabeth        12 Mar 1864 Wittenberg   m. 3 Jun 1882 in Wittenberg\n"
    "children:                  Emil              7 Feb 1883 Wittenberg\n"
    "                           Rosine            1 Apr 1886 Wittenberg\n"
    "                           Peter            19 Jul 1889 Wittenberg\n"
    "                           Karolina          2 Sep 1892 Wittenberg\n"
    "                           Wilhelm          14 May 1895 Wittenberg\n"
    "                           Marta            23 Nov 1898 Wittenberg\n"
)

_CHILD_GIVEN_NAMES = ("Emil", "Rosine", "Peter", "Karolina", "Wilhelm", "Marta")


def _run(monkeypatch, logger_name: str):
    documents = {_DEATH_SHEET_URL: _DEATH_SHEET_TEXT, _FAMILY_SHEET_URL: _FAMILY_SHEET_TEXT}

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        # The death sheet must be read before the family sheet: both the
        # first wife's external death year and the husband's first-stated
        # death year have to be on the graph before the family sheet merges.
        if (given, surname) == ("Gottlieb", "Tannenfeld"):
            return [
                SearchHit(document_url=_DEATH_SHEET_URL, snippet=_DEATH_SHEET_TEXT),
                SearchHit(document_url=_FAMILY_SHEET_URL, snippet=_FAMILY_SHEET_TEXT),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gottlieb",
        surname="Tannenfeld",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger(logger_name))


def _by_given(graph) -> dict[str, list[object]]:
    people: dict[str, list[object]] = {}
    for person in graph.people():
        people.setdefault(person.primary_given, []).append(person)
    return people


def test_death_only_discrepancy_keeps_one_subject_node_with_a_note(monkeypatch):
    graph = _run(monkeypatch, "test_crawl_gottlieb_shape")

    subjects = _by_given(graph).get("Gottlieb", [])
    # --- exactly ONE husband node: no death-only hollow duplicate ----------
    assert len(subjects) == 1, [
        (p.id, p.display_name(), p.birth_year, p.death_year) for p in subjects
    ]
    husband = subjects[0]
    assert husband.primary_surname == "Tannenfeld"
    assert husband.birth_year == "2 Feb 1862"
    # Places are stored under the curated list's canonical naming (here the
    # reviewed lowercase spelling of the synthetic village).
    assert husband.birth_place is not None
    assert husband.birth_place.lower() == "wittenberg"

    # The death-only discrepancy is recorded as a disagreement, never as a
    # merged-identity or split-identity claim.
    death_notes = [note for note in husband.notes if note.startswith("Sources disagree on death")]
    assert len(death_notes) == 1, death_notes
    assert any("death year" in note for note in death_notes), death_notes
    joined = " | ".join(death_notes)
    # Both stated values survive in the note, with the verification ask.
    assert "1919" in joined and "1945" in joined, joined
    assert "Verify against the source documents." in joined, joined
    assert not any("Possible distinct person merged" in note for note in husband.notes), husband.notes
    assert not any("Identity kept distinct" in note for note in husband.notes), husband.notes
    # Nor does the old merged-identity claim appear anywhere else in the
    # graph for this corpus -- a death-only discrepancy is never identity
    # evidence, whatever node the crawler happens to merge it onto.
    assert not any(
        "Possible distinct person merged" in note
        for person in graph.people()
        for note in person.notes
    ), [(p.display_name(), p.notes) for p in graph.people()]

    # --- the whole sheet is still extracted: two wives and six children ----
    people = _by_given(graph)
    assert len(people.get("Anna Maria", [])) == 1, people.get("Anna Maria")
    assert len(people.get("Elisabeth", [])) == 1, people.get("Elisabeth")
    for given in _CHILD_GIVEN_NAMES:
        assert given in people, f"{given} missing from {sorted(people)}"
        assert len(people[given]) == 1, f"{given} duplicated: {people[given]}"

    first_wife = people["Anna Maria"][0]
    second_wife = people["Elisabeth"][0]

    # The first wife's death year still comes from the death sheet (doc A).
    assert first_wife.death_year == "1890"
    assert first_wife.fact_provenance["death_year"].document_url == _DEATH_SHEET_URL

    # --- both marriages on the sheet are recorded, none dropped -------------
    marriages = {
        frozenset((a, b)): (year, place)
        for a, b, year, place, _sources in graph.recorded_marriages()
    }
    assert frozenset((husband.id, first_wife.id)) in marriages, marriages
    assert frozenset((husband.id, second_wife.id)) in marriages, marriages
    assert marriages[frozenset((husband.id, first_wife.id))][0] == "8 Jan 1900"
    assert marriages[frozenset((husband.id, second_wife.id))][0] == "3 Jun 1882"

    # Nothing was refused: no "not recorded" note anywhere on either spouse.
    for owner in (husband, first_wife, second_wife):
        assert not any("not recorded" in note for note in owner.notes), owner.notes

    # Where the external death year (doc A) collides with this sheet's
    # marriage year (doc B), S01's kept-with-conflict note is still present
    # on both spouses -- the marriage was kept, not silently dropped.
    for owner, other in ((husband, first_wife), (first_wife, husband)):
        conflict_notes = [
            note for note in owner.notes
            if note.startswith(f"Marriage to {other.display_name()} kept with death/marriage conflict:")
        ]
        assert conflict_notes, owner.notes
        assert "marriage year 1900" in conflict_notes[0]
        assert "death year 1890" in conflict_notes[0]


def test_all_six_children_and_both_wives_are_linked(monkeypatch):
    graph = _run(monkeypatch, "test_crawl_gottlieb_shape_links")
    people = _by_given(graph)
    husband = people["Gottlieb"][0]
    first_wife = people["Anna Maria"][0]
    second_wife = people["Elisabeth"][0]

    parent_child_pairs = {
        (rel.person_a, rel.person_b) if rel.type == "parent-child" else (rel.person_b, rel.person_a)
        for rel in graph.relationships()
        if rel.type == "parent-child"
    }
    for given in _CHILD_GIVEN_NAMES:
        child = people[given][0]
        assert (husband.id, child.id) in parent_child_pairs, (
            f"{given} is a Person node but is not linked to its father: {sorted(parent_child_pairs)}"
        )

    # Both wives are linked to the husband (the spouse edges) as well.
    spouse_pairs = {
        frozenset((rel.person_a, rel.person_b))
        for rel in graph.relationships()
        if rel.type == "spouse"
    }
    assert frozenset((husband.id, first_wife.id)) in spouse_pairs, spouse_pairs
    assert frozenset((husband.id, second_wife.id)) in spouse_pairs, spouse_pairs
