"""Restricting a run to a subset of the site's search categories.

Searching all 16 categories in both name orders costs up to 32 requests
per person, and in practice nearly every extractable fact comes out of a
single collection -- so a run that only cares about that collection
should not be paying for the other 15. These tests pin down which
categories actually get searched, and that a category name the site does
not offer fails loudly instead of quietly searching nothing.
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

    def __init__(self, categories: list[str]):
        self.config = CrawlConfig(
            given_name="Karl", surname="Stumpp",
            contact="test@example.invalid", categories=categories,
        )


def _searched_categories(monkeypatch, categories: list[str]) -> list[str]:
    """Run a search and report which category display names it hit."""
    searched: list[str] = []

    def fake_run_search(session, form_config, name, category_display, category_value, logger):
        searched.append(category_display)
        return []

    monkeypatch.setattr(site, "run_search", fake_run_search)
    site.search_all_categories(
        _StubSession(categories), _FORM_CONFIG, "Karl", "Stumpp",
        logging.getLogger("test_site_categories"), [], 20,
    )
    return searched


def test_no_restriction_searches_every_discovered_category(monkeypatch):
    searched = _searched_categories(monkeypatch, [])
    # Two name orders per category.
    assert sorted(set(searched)) == sorted(_CATEGORY_MAP)
    assert len(searched) == 2 * len(_CATEGORY_MAP)


def test_restriction_searches_only_the_named_category(monkeypatch):
    searched = _searched_categories(monkeypatch, ["Bessarabian Collection"])
    assert set(searched) == {"Bessarabian Collection"}
    assert len(searched) == 2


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
