"""War-death wiring (M045/S01/T02).

``war_death.parse_war_death`` (T01) is pure; these tests pin that its
reading reaches the emitted ``PersonFact`` and then the ``Person``:

- extraction turns a ``d. in WW`` family-sheet remark into a
  ``PersonFact.death_context`` whose per-field evidence is the verbatim
  remark (a substring of the row's source line);
- a ``vermisst 1914-1918`` remark keeps its year on the context and
  never leaks into ``Person.death_year`` -- a disappearance is not a
  dated death;
- ``merge_person_attrs`` lets the first war-death context win, records
  its provenance, and leaves a plain dated death's context None.

Every name is invented (INV-05); the sheet geometry follows the
synthetic fixtures of ``tests/test_crawl_fact_provenance.py``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import extract_relatives
from odessa_tool.graph import PersonGraph
from odessa_tool.models import DeathContext, FactSource, SearchHit
from odessa_tool.normalization import load_variant_table
from odessa_tool.war_death import WORLD_WAR_I, WORLD_WAR_II

VARIANTS = load_variant_table()

_SHEET_URL = "https://example.invalid/war_death_sheet.txt"
_WAR_ROW = "husband:   Brenner        Friedrich         1 Mar 1850 Friedenstal            d. in WW"
_MISSING_ROW = "husband:   Brenner        Friedrich         1 Mar 1850 Friedenstal            vermisst 1914-1918"
_PLAIN_ROW = "husband:   Brenner        Friedrich         1 Mar 1850 Friedenstal            d. 1927"
_DATED_WAR_ROW = "husband:   Brenner        Friedrich         1 Mar 1850 Friedenstal            d. 1917 in WWI"


def _fact(text: str, row: str):
    result = extract_relatives(text, "Friedrich", "Brenner", _SHEET_URL)
    matches = [pf for pf in result.person_facts if pf.raw_name == "Friedrich Brenner"]
    assert len(matches) == 1, [pf.raw_name for pf in result.person_facts]
    assert matches[0].evidence.get("birth_year") == row  # the row is the matched-row evidence
    return matches[0]


def test_extraction_emits_death_context_with_verbatim_remark_evidence() -> None:
    fact = _fact(_WAR_ROW + "\n", _WAR_ROW)
    assert fact.death_context == DeathContext(war=WORLD_WAR_I, kind="died", year=None)
    # The evidence is the remark the parser matched, not the whole row --
    # and it stays a plain substring of the row's source line.
    assert fact.evidence["death_context"] == "d. in WW"
    assert fact.evidence["death_context"] in _WAR_ROW
    # A war death is not a dated death: no death_year was invented.
    assert fact.death_year is None


def test_extraction_keeps_the_stated_range_on_the_context_not_the_death_year() -> None:
    fact = _fact(_MISSING_ROW + "\n", _MISSING_ROW)
    assert fact.death_context == DeathContext(
        war=WORLD_WAR_I, kind="missing", year="1914-1918"
    )
    assert fact.death_year is None
    assert fact.evidence["death_context"] == "vermisst 1914-1918"


def test_extraction_plain_dated_death_leaves_death_context_none() -> None:
    fact = _fact(_PLAIN_ROW + "\n", _PLAIN_ROW)
    assert fact.death_context is None
    assert fact.death_year == "1927"
    assert "death_context" not in fact.evidence


def test_extraction_dated_war_death_is_context_not_place() -> None:
    # "d. 1917 in WWI" states a dated death AND a war: the year is a real
    # death_year, the war is a death_context -- never a death_place.
    fact = _fact(_DATED_WAR_ROW + "\n", _DATED_WAR_ROW)
    assert fact.death_year == "1917"
    assert fact.death_place is None
    assert fact.death_context == DeathContext(
        war=WORLD_WAR_I, kind="died", year="1917",
    )
    assert fact.evidence["death_context"] == "d. 1917 in WWI"
    assert fact.evidence["death_context"] in _DATED_WAR_ROW


def test_merge_person_attrs_carries_context_and_first_wins() -> None:
    graph = PersonGraph()
    person = graph.get_or_create_person("Friedrich", "Brenner", VARIANTS, 0)
    first = DeathContext(war=WORLD_WAR_I, kind="died")
    first_source = FactSource(_SHEET_URL, "d. in WW")
    graph.merge_person_attrs(
        person.id,
        death_context=first,
        death_kind=first.kind,
        fact_sources={"death_context": first_source},
    )
    assert person.death_context == first
    assert person.death_kind == "died"
    assert person.fact_provenance["death_context"] == first_source

    # A second, differing reading from another document is silently
    # ignored -- the incumbent value and its provenance both survive.
    graph.merge_person_attrs(
        person.id,
        death_context=DeathContext(war=WORLD_WAR_II, kind="killed"),
        death_kind="killed",
        fact_sources={
            "death_context": FactSource("https://example.invalid/other.txt", "gefallen im 2. Weltkrieg")
        },
    )
    assert person.death_context == first
    assert person.death_kind == "died"
    assert person.fact_provenance["death_context"] == first_source
    # Non-date scalar merge never invents a dated death.
    assert person.death_year is None


def test_plain_death_merge_leaves_death_context_none() -> None:
    graph = PersonGraph()
    person = graph.get_or_create_person("Friedrich", "Brenner", VARIANTS, 0)
    graph.merge_person_attrs(
        person.id,
        death_year="1927",
        fact_sources={"death_year": FactSource(_SHEET_URL, "d. 1927")},
    )
    assert person.death_context is None
    assert person.death_kind is None
    assert "death_context" not in person.fact_provenance
    assert person.death_year == "1927"


def test_run_crawl_carries_death_context_and_provenance(monkeypatch, caplog) -> None:
    """End to end through the real orchestrator with stubbed transport:
    the crawl's fact_sources mapping must supply the verbatim remark, and
    the merged Person must carry both the context and the bare kind."""
    sheet = _WAR_ROW + "\n" + "wife:      Keller         Katharina         22 Sep 1855 Neu Arzis\n"
    hits = [SearchHit(document_url=_SHEET_URL, snippet=sheet)]

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        return list(hits) if (given, surname) == ("Friedrich", "Brenner") else []

    def fake_fetch_document(session, url, logger):
        return sheet if url == _SHEET_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    caplog.set_level(logging.INFO, logger="test_war_death_wiring")
    graph = crawl.run_crawl(
        CrawlConfig(
            given_name="Friedrich",
            surname="Brenner",
            max_tree_search_depth=1,
            max_requests=50,
            contact="test@example.invalid",
        ),
        logging.getLogger("test_war_death_wiring"),
    )
    person = [p for p in graph.people() if p.primary_given == "Friedrich"][0]
    assert person.death_context == DeathContext(war=WORLD_WAR_I, kind="died", year=None)
    assert person.death_kind == "died"
    assert person.fact_provenance["death_context"] == FactSource(_SHEET_URL, "d. in WW")
    assert person.death_year is None
    # Observability: a crawl log names the document that contributed the
    # war-death reading, so a reviewer can trace it back.
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "War-death remark recognized" in message and _SHEET_URL in message
        for message in messages
    )
