"""Restricting a run to a subset of the site's search categories.

Searching all 16 categories costs up to 48 requests per person by default
(two exact name orders plus one proximity query), and in practice nearly
every extractable fact comes out of a single collection -- so a run that
only cares about that collection should not be paying for the other 15.
These tests pin down which categories actually get searched, the three
query shapes each category receives, and that a category name the site
does not offer fails loudly instead of quietly searching nothing.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import site
from odessa_tool.config import CrawlConfig

_CATEGORY_MAP = {
    "Bessarabian Collection": "bess",
    "Bibliography": "bib",
    "Cemetery Records": "cem",
    "Census Lists": "cens",
}

_FORM_CONFIG = {
    "action_url": "https://example.invalid/search.cgi",
    "method": "get",
    "query_field_name": "query",
    "category_field_name": "db",
    "category_map": _CATEGORY_MAP,
}


class _StubSession:
    """Only what search_all_categories reads off a session: the run's
    config. Every actual request is stubbed out via run_search."""

    def __init__(self, categories: list[str], proximity_search: bool = True):
        self.config = CrawlConfig(
            given_name="Karl", surname="Stumpp",
            contact="test@example.invalid", categories=categories,
            proximity_search=proximity_search,
        )


def _searched_queries(
    monkeypatch, categories: list[str], *, proximity_search: bool = True,
) -> list[tuple[str, str]]:
    """Run a search and report (category, query) for every request."""
    searched: list[tuple[str, str]] = []

    def fake_run_search(session, form_config, name, category_display, category_value, logger):
        searched.append((category_display, name))
        return []

    monkeypatch.setattr(site, "run_search", fake_run_search)
    site.search_all_categories(
        _StubSession(categories, proximity_search=proximity_search),
        _FORM_CONFIG, "Karl", "Stumpp",
        logging.getLogger("test_site_categories"), [], 20,
    )
    return searched


def _searched_categories(monkeypatch, categories: list[str]) -> list[str]:
    """Run a search and report which category display names it hit."""
    return [category for category, _query in _searched_queries(monkeypatch, categories)]


def test_no_restriction_searches_every_discovered_category(monkeypatch):
    searched = _searched_categories(monkeypatch, [])
    # Three queries per category: given-first, surname-first, proximity.
    assert sorted(set(searched)) == sorted(_CATEGORY_MAP)
    assert len(searched) == 3 * len(_CATEGORY_MAP)


def test_restriction_searches_only_the_named_category(monkeypatch):
    searched = _searched_categories(monkeypatch, ["Bessarabian Collection"])
    assert set(searched) == {"Bessarabian Collection"}
    assert len(searched) == 3


def test_every_category_gets_the_two_exact_orders_and_one_proximity_query(monkeypatch):
    """The proximity query is what reaches a child named only by a given
    name on a family sheet; it must be issued in each category alongside
    the two exact phrase orders."""
    queries = _searched_queries(monkeypatch, ["Bessarabian Collection"])
    names = [name for _category, name in queries]
    assert names == [
        "Karl Stumpp",
        "Stumpp Karl",
        "Karl w/100 Stumpp",
    ]


def test_no_proximity_search_restores_the_two_exact_orders(monkeypatch):
    queries = _searched_queries(
        monkeypatch, ["Bessarabian Collection"], proximity_search=False,
    )
    names = [name for _category, name in queries]
    assert names == ["Karl Stumpp", "Stumpp Karl"]


def test_a_one_part_name_does_not_double_the_exact_query(monkeypatch):
    """The two exact orders are only two when the surname differs; the
    proximity query still runs."""
    searched: list[str] = []

    def fake_run_search(session, form_config, name, category_display, category_value, logger):
        searched.append(name)
        return []

    monkeypatch.setattr(site, "run_search", fake_run_search)
    site.search_all_categories(
        _StubSession(["Bessarabian Collection"]), _FORM_CONFIG, "Karl", "Karl",
        logging.getLogger("test_site_categories"), [], 20,
    )
    assert searched == ["Karl Karl", "Karl w/100 Karl"]


def test_matching_is_case_insensitive_and_accepts_an_unambiguous_prefix(monkeypatch):
    searched = _searched_categories(monkeypatch, ["bessarabian"])
    assert set(searched) == {"Bessarabian Collection"}


def test_several_categories_can_be_named_at_once(monkeypatch):
    searched = _searched_categories(monkeypatch, ["bessarabian", "Bibliography"])
    assert set(searched) == {"Bessarabian Collection", "Bibliography"}


def test_a_name_matching_nothing_fails_and_lists_the_valid_names(monkeypatch):
    with pytest.raises(ValueError) as excinfo:
        _searched_categories(monkeypatch, ["Bessarabain"])
    message = str(excinfo.value)
    assert "Bessarabain" in message
    for display in _CATEGORY_MAP:
        assert display in message


def test_an_ambiguous_name_fails_rather_than_guessing(monkeypatch):
    with pytest.raises(ValueError) as excinfo:
        _searched_categories(monkeypatch, ["Ce"])
    message = str(excinfo.value)
    assert "Cemetery Records" in message
    assert "Census Lists" in message
