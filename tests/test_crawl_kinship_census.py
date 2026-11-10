"""Crawl-end kinship census (M043/S01 T02).

The census is a read-only diagnostic block logged at the end of every run;
``--kinship-detail`` adds the per-person lines. These tests run the real
orchestrator over stub transport (the ``tests/test_crawl_budget.py`` house
pattern) and pin:

* the four class counts and the degree table for a synthetic family;
* that the per-person detail is absent by default and present when asked;
* that the census changes nothing -- identical people, relationships and
  request count with and without it;
* that a calculator that raises produces one WARNING and never fails the
  crawl (the Q5 failure path).

All names are SYNTHETIC_POOL names (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig

_LOG = logging.getLogger("test_crawl_kinship_census")

_ROOT_DOC_URL = "https://example.invalid/otto_family.txt"
_ROOT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)

_CHILD_DOC_URL = "https://example.invalid/karl_family.txt"
_CHILD_TEXT = (
    "husband:   Weber           Karl             1 Jan 1925 Arzis\n"
    "wife:      Kessler         Lydia            1 Jan 1927 Arzis\n"
    "children:                  Michael          1 Jan 1950 Arzis\n"
)


class _Transport:
    """Stub transport: counts every request-shaped call, returns the two
    documents for the two searched people and nothing for everyone else."""

    def __init__(self) -> None:
        self.requests = 0

    def discover_form(self, session, logger):
        self.requests += 1
        return {}

    def search_all_categories(
        self, session, form_config, given, surname, logger,
        village_filter, max_hits, state=None,
    ):
        self.requests += 1
        key = (given, surname)
        if key == ("Otto", "Weber"):
            return [crawl.SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_TEXT)]
        if key == ("Karl", "Weber"):
            return [crawl.SearchHit(document_url=_CHILD_DOC_URL, snippet=_CHILD_TEXT)]
        return []

    def fetch_document(self, session, url, logger):
        self.requests += 1
        return {_ROOT_DOC_URL: _ROOT_TEXT, _CHILD_DOC_URL: _CHILD_TEXT}.get(url, "")


def _install(monkeypatch) -> _Transport:
    transport = _Transport()
    monkeypatch.setattr(crawl, "discover_form", transport.discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", transport.search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", transport.fetch_document)
    return transport


def _config(tmp_path, *, kinship_detail: bool = False) -> CrawlConfig:
    return CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path / "results",
        cache_dir=tmp_path / "cache",
        use_cache=False,
        kinship_detail=kinship_detail,
    )


def _census_messages(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if "Kinship" in record.getMessage()]


def test_census_block_counts_and_degree_table(tmp_path, monkeypatch, caplog):
    _install(monkeypatch)

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(_config(tmp_path), _LOG)

    # The fixture: Otto (origin, self), Karl (child, degree 1) and Michael
    # (grandchild, degree 2) are blood; Anna (Otto's spouse) and Lydia
    # (Karl's spouse) are spouses of blood relatives; nobody is connected
    # only through marriage and nobody is unconnected.
    people = {person.primary_given for person in graph.people()}
    assert people == {"Otto", "Anna", "Karl", "Lydia", "Michael"}

    messages = _census_messages(caplog)
    assert any(
        message == (
            "Kinship from Otto Weber: 3 blood relatives, 2 spouses of blood relatives, "
            "0 connected only through marriage, 0 not connected"
        )
        for message in messages
    ), messages
    assert "Kinship degrees: 1: 1 (child)  2: 1 (grandchild)" in messages, messages
    assert (
        "Kinship ambiguity: 0 people reachable by more than one degree (minimum kept)"
        in messages
    ), messages

    # The per-person detail is opt-in: none of its lines may appear.
    assert not any(message.startswith("degree=") for message in messages), messages


def test_kinship_detail_lists_every_person_sorted(tmp_path, monkeypatch, caplog):
    _install(monkeypatch)

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        crawl.run_crawl(_config(tmp_path, kinship_detail=True), _LOG)

    detail = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("degree=")
    ]
    # Blood first by (degree, removal) -- degree = up_root + up_person and
    # removal = |up_root - up_person| (T01's arithmetic, so a child is
    # degree 1 removal 1 and a grandchild degree 2 removal 2) -- then the
    # origin, then the no-blood-path people by name.
    assert detail == [
        "degree=0 removal=0 term=self Otto Weber",
        "degree=1 removal=1 term=child Karl Weber",
        "degree=2 removal=2 term=grandchild Michael Weber",
        "degree=- removal=- term=affinal Anna Mueller",
        "degree=- removal=- term=affinal Lydia Kessler",
    ], detail

    # The counts block still logs (the detail is additive, not a replacement).
    messages = _census_messages(caplog)
    assert any(message.startswith("Kinship from Otto Weber: 3 blood relatives") for message in messages)
    assert any(message.startswith("Kinship degrees:") for message in messages)
    assert any(message.startswith("Kinship ambiguity:") for message in messages)


def test_census_changes_nothing_about_the_graph_or_requests(tmp_path, monkeypatch):
    first = _install(monkeypatch)
    without = crawl.run_crawl(_config(tmp_path / "a"), _LOG)

    second = _install(monkeypatch)
    with_detail = crawl.run_crawl(_config(tmp_path / "b", kinship_detail=True), _LOG)

    def projection(graph):
        people = sorted(
            (person.id, person.primary_given, person.primary_surname)
            for person in graph.people()
        )
        relationships = sorted(
            (rel.type, rel.person_a, rel.person_b)
            for rel in graph.relationships()
        )
        return people, relationships

    assert projection(without) == projection(with_detail)
    # 1 form discovery + Otto search/fetch + Anna search + Karl search/fetch
    # + Lydia search + Michael search = 8 stub calls, with or without the
    # census.
    assert first.requests == second.requests == 8


def test_census_failure_warns_and_never_fails_the_crawl(tmp_path, monkeypatch, caplog):
    _install(monkeypatch)

    def boom(graph, root_id):
        raise RuntimeError("deliberate census failure")

    monkeypatch.setattr(crawl, "kinship_of", boom)

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(_config(tmp_path), _LOG)

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING and "Kinship" in record.getMessage()
    ]
    assert len(warnings) == 1, warnings
    assert "Kinship census failed" in warnings[0]
    assert "RuntimeError" in warnings[0]

    # The crawl still returned its complete graph, and no partial census
    # block was logged.
    assert {person.primary_given for person in graph.people()} == {
        "Otto", "Anna", "Karl", "Lydia", "Michael",
    }
    assert not any(message.startswith("Kinship degrees:") for message in _census_messages(caplog))
