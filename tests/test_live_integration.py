"""Live network test against the real odessa3.org.

Skipped by default and never run in CI: it makes real HTTP requests
against a site whose robots.txt disallows the paths this tool reads (see
README.md). Only run this deliberately, with ODESSA_LIVE_TESTS=1 set and
ODESSA_LIVE_TEST_CONTACT set to your own real contact info -- never
hardcode a contact string here.

Test subject: Karl Stumpp (1896-1982), the well-known historian/chronicler
of the Bessarabian Germans -- a long-deceased public figure, not personal
information about a living individual.
"""

from __future__ import annotations

import os

import pytest

from odessa_tool.config import CrawlConfig
from odessa_tool.crawl import run_crawl
from odessa_tool.logging_setup import setup_logging

pytestmark = pytest.mark.skipif(
    not os.environ.get("ODESSA_LIVE_TESTS"),
    reason="Live network test against odessa3.org; set ODESSA_LIVE_TESTS=1 to run.",
)


def test_live_search_for_karl_stumpp(tmp_path):
    contact = os.environ.get("ODESSA_LIVE_TEST_CONTACT")
    if not contact:
        pytest.skip("Set ODESSA_LIVE_TEST_CONTACT to a real contact string to run this test.")

    config = CrawlConfig(
        given_name="Karl",
        surname="Stumpp",
        max_tree_search_depth=0,
        max_requests=20,
        contact=contact,
        output_dir=tmp_path,
    )
    logger = setup_logging(config.output_dir)
    graph = run_crawl(config, logger)

    assert len(list(graph.people())) >= 1
