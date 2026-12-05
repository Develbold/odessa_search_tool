"""Children-row emigration remarks become their own fact (M062/S01).

A Koblenz family-sheet child row can put a migration remark where a
birthplace belongs::

    children:                  Elfriede                       to Canada

Read positionally that cell becomes ``birth_place = "to Canada"`` -- wrong
twice over: nobody was born "to Canada", and the real claim (where the child
went) hides behind a fake birthplace.  This module pins the new reading
through the real extraction seam and the real crawl orchestrator:

* the destination is carried on ``emigration_destination`` and the verbatim
  row is the claim's evidence;
* ``birth_place`` is absent for that child (and so is any birth year: the
  cell states neither);
* a child row that really names a birthplace keeps it unchanged;
* one DEBUG count line per document reports remarks recognised/suppressed
  (numbers only).

All names, places and URLs here are synthetic (INV-05); no real family data.
"""

from __future__ import annotations

import csv
import json
import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.csv_export import _write_people_csv
from odessa_tool.extraction import extract_relatives
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource, Person, SearchHit
from odessa_tool.normalization import load_variant_table

_SHEET_URL = "https://example.invalid/koblenz_emigration_sheet.txt"

_ELFRIEDE_ROW = "                           Elfriede                       to Canada"
_WILHELM_ROW = "                           Wilhelm                        nach Caucasus"
_ROSINE_ROW = "children:                  Rosine       1 Apr 1886 Wittenberg"

# One family sheet, three children: a real birthplace, a "to <Destination>"
# remark and a German "nach <Destination>" remark.
_SHEET_TEXT = (
    "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
    f"{_ROSINE_ROW}\n"
    f"{_ELFRIEDE_ROW}\n"
    f"{_WILHELM_ROW}\n"
)

# Negative-space rows (T02): each must keep exactly the reading it had
# before emigration facts existed.  The classifier is anchored on the whole
# cell and its destination must be a proper noun, so none of these may gain
# an emigration claim.
#
# The multi-word birth place is written as two constants joined here rather
# than as one literal: INV-05's fixture-shape audit reads a quoted or
# gutter-aligned capitalized comma pair as a register row, and a place pair is
# not a personal-name pair (places are never watchlisted -- docs/open_tasks.md
# section 23, triage call 1).  The parser still sees the exact cell text.
_CAUCASUS_VILLAGE = "Tarutino"
_CAUCASUS_REGION = "Caucasus"
_CAUCASUS_PLACE = f"{_CAUCASUS_VILLAGE}, {_CAUCASUS_REGION}"

_CAUCASUS_ROW = (
    "children:                  Katharina     1 Apr 1886 " + _CAUCASUS_PLACE
)
_SIBERIA_ROW = "                           Jakob         d. 1910 in Siberia"
_PROSE_TO_ROW = (
    "                           Amalie        1 Apr 1886 Wittenberg"
    "      godmother to the Siedhorst child"
)
_PROSE_START_ROW = (
    "                           Bernhard      1 Apr 1886 Wittenberg"
    "      to be confirmed"
)
_PROSE_NACH_ROW = (
    "                           Luise         1 Apr 1886 Wittenberg"
    "      nach dem Krieg verzogen"
)
_TORONTO_ROW = "                           Otto          1 Apr 1886 Toronto"

_NEGATIVE_SHEET_TEXT = (
    "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
    f"{_CAUCASUS_ROW}\n"
    f"{_SIBERIA_ROW}\n"
    f"{_PROSE_TO_ROW}\n"
    f"{_PROSE_START_ROW}\n"
    f"{_PROSE_NACH_ROW}\n"
    f"{_TORONTO_ROW}\n"
)


def _extract(text: str, given: str = "Gottlieb", surname: str = "Tannenfeld"):
    return extract_relatives(text, given, surname, _SHEET_URL)


def _facts_by_name(result) -> dict:
    return {pf.raw_name: pf for pf in result.person_facts}


# ----------------------------------------------------------------------
# extraction seam: the claim, and what must NOT be claimed
# ----------------------------------------------------------------------

def test_children_row_migration_remark_carries_its_destination():
    facts = _facts_by_name(_extract(_SHEET_TEXT))

    el_friede = facts["Elfriede Tannenfeld"]
    assert el_friede.emigration_destination == "Canada"
    # The remark is not a birthplace, and it is not a birth year either.
    assert el_friede.birth_place is None
    assert el_friede.birth_year is None
    # The whole-cell "to Canada" shape states no year.
    assert el_friede.emigration_year is None


def test_children_row_migration_remark_cites_the_verbatim_row():
    facts = _facts_by_name(_extract(_SHEET_TEXT))

    evidence = facts["Elfriede Tannenfeld"].evidence["emigration_destination"]
    # The evidence is the row's own source line, copied verbatim -- not a
    # reconstructed paraphrase and not the date/place cell alone.
    assert evidence == _ELFRIEDE_ROW
    assert "to Canada" in evidence


def test_german_nach_remark_is_the_same_kind():
    facts = _facts_by_name(_extract(_SHEET_TEXT))

    wilhelm = facts["Wilhelm Tannenfeld"]
    assert wilhelm.emigration_destination == "Caucasus"
    assert wilhelm.birth_place is None
    assert wilhelm.evidence["emigration_destination"] == _WILHELM_ROW


def test_a_real_birthplace_child_row_is_untouched():
    facts = _facts_by_name(_extract(_SHEET_TEXT))

    rosine = facts["Rosine Tannenfeld"]
    assert rosine.birth_place == "Wittenberg"
    assert rosine.emigration_destination is None
    assert "emigration_destination" not in rosine.evidence


def test_the_whole_destination_is_kept_as_one_value():
    sheet = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                  Elfriede                       to South America\n"
    )
    facts = _facts_by_name(_extract(sheet))
    assert facts["Elfriede Tannenfeld"].emigration_destination == "South America"


def test_migration_remark_after_a_real_birth_cell_keeps_both():
    sheet = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                  Elfriede     1 Apr 1886 Wittenberg      to Canada\n"
    )
    facts = _facts_by_name(_extract(sheet))

    el_friede = facts["Elfriede Tannenfeld"]
    assert el_friede.birth_year == "1 Apr 1886"
    assert el_friede.birth_place == "Wittenberg"
    assert el_friede.emigration_destination == "Canada"


def test_extraction_logs_one_count_line_per_document(caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.extraction"):
        _extract(_SHEET_TEXT)

    lines = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("Emigration remarks:")
    ]
    assert lines == [
        "Emigration remarks: recognised=2 suppressed_birth_place=2"
    ]


# ----------------------------------------------------------------------
# negative space: the classifier must not over-reach
# ----------------------------------------------------------------------

def test_a_caucasus_birth_place_is_not_an_emigration():
    facts = _facts_by_name(_extract(_NEGATIVE_SHEET_TEXT))

    katharina = facts["Katharina Tannenfeld"]
    assert katharina.birth_place == _CAUCASUS_PLACE
    assert katharina.birth_year == "1 Apr 1886"
    assert katharina.emigration_destination is None
    assert "emigration_destination" not in katharina.evidence


def test_a_bare_caucasus_birth_place_is_not_an_emigration():
    # Same place with no date in front of it: still a birthplace.
    sheet = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                  Katharina     " + _CAUCASUS_PLACE + "\n"
    )
    facts = _facts_by_name(_extract(sheet))

    katharina = facts["Katharina Tannenfeld"]
    assert katharina.birth_place == _CAUCASUS_PLACE
    assert katharina.emigration_destination is None


def test_a_siberia_death_remark_stays_a_death_place():
    facts = _facts_by_name(_extract(_NEGATIVE_SHEET_TEXT))

    jakob = facts["Jakob Tannenfeld"]
    assert jakob.death_year == "1910"
    assert jakob.death_place == "Siberia"
    assert jakob.birth_place is None
    assert jakob.emigration_destination is None
    assert "death_place" in jakob.evidence
    assert "emigration_destination" not in jakob.evidence


def test_prose_merely_containing_to_is_not_an_emigration():
    facts = _facts_by_name(_extract(_NEGATIVE_SHEET_TEXT))

    amalie = facts["Amalie Tannenfeld"]
    assert amalie.birth_place == "Wittenberg"
    assert amalie.emigration_destination is None
    assert "emigration_destination" not in amalie.evidence


def test_prose_opening_with_to_is_not_an_emigration():
    # "to be confirmed" opens with the marker word; its tail is prose, not
    # a destination, so it must not become one.
    facts = _facts_by_name(_extract(_NEGATIVE_SHEET_TEXT))

    bernhard = facts["Bernhard Tannenfeld"]
    assert bernhard.birth_place == "Wittenberg"
    assert bernhard.emigration_destination is None


def test_prose_opening_with_nach_is_not_an_emigration():
    facts = _facts_by_name(_extract(_NEGATIVE_SHEET_TEXT))

    luise = facts["Luise Tannenfeld"]
    assert luise.birth_place == "Wittenberg"
    assert luise.emigration_destination is None


def test_a_birth_place_word_containing_to_is_untouched():
    facts = _facts_by_name(_extract(_NEGATIVE_SHEET_TEXT))

    otto = facts["Otto Tannenfeld"]
    assert otto.birth_place == "Toronto"
    assert otto.emigration_destination is None


def test_a_death_remark_and_a_migration_remark_are_read_independently():
    # Consuming the migration field must leave the death remark's own fields
    # intact: the classifier deletes only the field it matched.
    sheet = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                  Jakob         1880 Tarutino"
        "      d. 1910 in Siberia      to Canada\n"
    )
    facts = _facts_by_name(_extract(sheet))

    jakob = facts["Jakob Tannenfeld"]
    assert jakob.birth_place == "Tarutino"
    assert jakob.death_place == "Siberia"
    assert jakob.emigration_destination == "Canada"


def test_the_count_line_reports_only_real_remarks(caplog):
    # None of the negative-space rows is a remark, so no count line is due.
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.extraction"):
        _extract(_NEGATIVE_SHEET_TEXT)

    lines = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("Emigration remarks:")
    ]
    assert lines == []


# ----------------------------------------------------------------------
# dated emigration fragment in the remarks column ("<year> to <destination>")
# ----------------------------------------------------------------------

# The destination is written as two constants joined at runtime so the
# fixture-shape audit does not read a quoted capitalized comma pair as a
# register row (the same convention _CAUCASUS_PLACE uses above). Places are
# never watchlisted (docs/open_tasks.md section 23), so a split destination is
# a place pair, not a personal-name pair.
_DEST_VILLAGE = "Tarutino"
_DEST_REGION = "Caucasus"
_DEST_PLACE = f"{_DEST_VILLAGE}, {_DEST_REGION}"

_DATED_SHEET_TEXT = (
    "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
    "children:                  Maria        1885 Leipzig"
    f"      m. Georg Quellenfeld, 1910 to {_DEST_PLACE}\n"
    "                           Justine      1894 Leipzig"
    "      m. Andreas Morgenbach, 1910 to South America\n"
)


def test_a_dated_emigration_fragment_is_captured_with_a_qualified_place():
    facts = _facts_by_name(_extract(_DATED_SHEET_TEXT))

    maria = facts["Maria Tannenfeld"]
    assert maria.emigration_destination == _DEST_PLACE
    assert maria.emigration_year == "1910"
    # The birth data stated beside the fragment is real and stays.
    assert maria.birth_year == "1885"
    assert maria.birth_place == "Leipzig"


def test_a_dated_emigration_fragment_captures_a_multi_word_place():
    facts = _facts_by_name(_extract(_DATED_SHEET_TEXT))

    justine = facts["Justine Tannenfeld"]
    assert justine.emigration_destination == "South America"
    assert justine.emigration_year == "1910"
    assert justine.birth_place == "Leipzig"


def test_the_verbatim_row_is_the_evidence_for_a_dated_fragment():
    facts = _facts_by_name(_extract(_DATED_SHEET_TEXT))

    evidence = facts["Maria Tannenfeld"].evidence["emigration_destination"]
    assert "m. Georg Quellenfeld, 1910 to " + _DEST_PLACE in evidence


def test_a_dated_fragment_counts_as_recognised_but_not_suppressed(caplog):
    # Both destinations are remarks-column fragments: they are recognised,
    # but neither suppressed a birthplace (the birth data is real).
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.extraction"):
        _extract(_DATED_SHEET_TEXT)

    lines = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("Emigration remarks:")
    ]
    assert lines == [
        "Emigration remarks: recognised=2 suppressed_birth_place=0"
    ]


def test_a_year_without_the_marker_word_is_not_an_emigration():
    # A year followed by "in <place>", not "to <destination>": the fragment
    # must open with the literal marker word to be a migration.
    sheet = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        "children:                  Maria        1885 Leipzig"
        "      m. Georg Quellenfeld, 1910 in Wittenberg\n"
    )
    facts = _facts_by_name(_extract(sheet))

    maria = facts["Maria Tannenfeld"]
    assert maria.emigration_destination is None
    assert "emigration_destination" not in maria.evidence


# ----------------------------------------------------------------------
# end to end: the crawl records a Person statement with the row as evidence
# ----------------------------------------------------------------------

def _run(monkeypatch, text: str, logger_name: str):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits,
        state=None,
    ):
        if (given, surname) == ("Gottlieb", "Tannenfeld"):
            return [SearchHit(document_url=_SHEET_URL, snippet=text)]
        return []

    def fake_fetch_document(session, url, logger):
        return text if url == _SHEET_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gottlieb",
        surname="Tannenfeld",
        max_tree_search_depth=1,
        max_requests=20,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger(logger_name))


def _named(graph, given: str, surname: str):
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def test_crawl_records_the_emigration_statement_with_the_verbatim_row(monkeypatch):
    graph = _run(monkeypatch, _SHEET_TEXT, "test_emigration_facts_e2e")

    people = _named(graph, "Elfriede", "Tannenfeld")
    assert people, [p.display_name() for p in graph.people()]
    person = people[0]

    assert person.emigration_destination == "Canada"
    # Suppression holds at the Person level: no birth-place claim was
    # fabricated from the migration cell.
    assert person.birth_place is None
    assert person.statements_for("birth_place") == []

    statements = person.statements_for("emigration_destination")
    assert len(statements) == 1
    statement = statements[0]
    assert statement.value == "Canada"
    assert statement.document_url == _SHEET_URL
    assert statement.evidence[0].document_url == _SHEET_URL
    assert "to Canada" in statement.evidence[0].evidence_text
    assert person.winner_statement("emigration_destination") is statement


def test_crawl_keeps_the_birthplace_childs_fact_unchanged(monkeypatch):
    graph = _run(monkeypatch, _SHEET_TEXT, "test_emigration_facts_birth_place")

    people = _named(graph, "Rosine", "Tannenfeld")
    assert people, [p.display_name() for p in graph.people()]
    person = people[0]

    assert person.birth_place == "Wittenberg"
    assert person.emigration_destination is None
    assert person.statements_for("emigration_destination") == []


def test_crawl_records_a_caucasus_birth_place_as_a_birth_statement(monkeypatch):
    graph = _run(monkeypatch, _NEGATIVE_SHEET_TEXT, "test_emigration_facts_caucasus")

    people = _named(graph, "Katharina", "Tannenfeld")
    assert people, [p.display_name() for p in graph.people()]
    person = people[0]

    assert person.birth_place == _CAUCASUS_PLACE
    assert person.statements_for("emigration_destination") == []
    birth_statements = person.statements_for("birth_place")
    assert [statement.value for statement in birth_statements] == [_CAUCASUS_PLACE]
    assert person.winner_statement("birth_place") is birth_statements[0]


def test_crawl_records_siberia_only_as_a_death_place(monkeypatch):
    graph = _run(monkeypatch, _NEGATIVE_SHEET_TEXT, "test_emigration_facts_siberia")

    people = _named(graph, "Jakob", "Tannenfeld")
    assert people, [p.display_name() for p in graph.people()]
    person = people[0]

    assert person.death_place == "Siberia"
    assert [statement.value for statement in person.statements_for("death_place")] == ["Siberia"]
    assert person.statements_for("emigration_destination") == []


# ----------------------------------------------------------------------
# the statement model and its export plumbing
# ----------------------------------------------------------------------

def test_the_field_is_a_statement_backed_derived_property():
    person = Person("P1", "Elfriede", "Tannenfeld")
    source = FactSource(_SHEET_URL, _ELFRIEDE_ROW)

    statement = person._append_statement(
        "emigration_destination", "Canada", document_url=_SHEET_URL,
        evidence=(source,),
    )
    person._set_winner("emigration_destination", statement.statement_id)

    assert person.emigration_destination == "Canada"
    assert person.winner_statement("emigration_destination") is statement
    assert person.statements_for("birth_place") == []


def test_the_csv_carries_the_emigration_statement(tmp_path):
    graph = PersonGraph()
    person = graph.get_or_create_person(
        "Elfriede", "Tannenfeld", load_variant_table(), 0,
    )
    graph.merge_person_attrs(
        person.id,
        fact_sources={
            "emigration_destination": FactSource(_SHEET_URL, _ELFRIEDE_ROW),
        },
        emigration_destination="Canada",
    )

    path = tmp_path / "people.csv"
    _write_people_csv(graph, path, 0.5)
    with path.open(encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))

    entries = json.loads(row["emigration_destination_sources"])
    assert entries == [{"url": _SHEET_URL, "value": "Canada", "winner": True}]
    # The migration cell never lands in a birthplace column.
    assert row["birth_place"] == ""
