import logging

import pytest

from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import PoliteSession, RequestBudgetExceeded


def _session(max_requests=2, tmp_path=None):
    config = CrawlConfig(
        given_name="Test",
        surname="Person",
        contact="test@example.invalid",
        max_requests=max_requests,
        request_delay_seconds=0,
        cache_dir=tmp_path,
    )
    return PoliteSession(config, logging.getLogger("test_http_client"))


def test_check_budget_raises_once_limit_reached(tmp_path):
    session = _session(max_requests=1, tmp_path=tmp_path)
    session.request_count = 1
    with pytest.raises(RequestBudgetExceeded):
        session._check_budget("https://example.invalid/x")


def test_check_budget_allows_over_budget_when_flag_set(tmp_path):
    session = _session(max_requests=1, tmp_path=tmp_path)
    session.request_count = 5  # already well over budget
    session.allow_over_budget = True
    session._check_budget("https://example.invalid/x")  # must not raise


def test_check_budget_still_under_limit_does_not_raise(tmp_path):
    session = _session(max_requests=5, tmp_path=tmp_path)
    session.request_count = 2
    session._check_budget("https://example.invalid/x")  # must not raise
