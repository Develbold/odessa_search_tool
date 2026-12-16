"""The counts-only blood-scope artefact (M093/S02, SPEC section 3.3 / 13.2).

``crawl.write_scope_summary`` is the one per-run scope record.  Exactly nine
keys in fixed order, one enum and integers only, deterministic bytes on an
unchanged run, parent directory created when absent, payload returned -- the
terminal-writer contract ``write_run_summary`` follows, kept separate so the
six-key run summary cannot grow.

INV-05: the synthetic run below uses only SYNTHETIC_POOL names.
"""

from __future__ import annotations

import json
import logging

from odessa_tool import crawl, kinship
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_ORDER = [
    "gate_scope",
    "blood",
    "affinal",
    "in_law_parents",
    "total",
    "excluded_candidates",
    "byproduct_notes",
    "fallback_searches",
    "fallback_cap",
]


def test_scope_summary_fixed_key_order_and_arithmetic(tmp_path):
    """Nine keys, fixed order, components sum to total, deterministic bytes."""
    counts = {
        "gate_scope": "gated",
        "blood": 322,
        "affinal": 69,
        "in_law_parents": 76,
        "total": 467,
        "excluded_candidates": 5,
        "byproduct_notes": 3,
        "fallback_searches": 2,
        "fallback_cap": 96,
    }
    path = tmp_path / "nested" / "Otto_Brenner_scope_summary.json"
    payload = crawl.write_scope_summary(dict(counts), path)

    raw = path.read_text(encoding="utf-8")
    written = json.loads(raw)
    assert list(written) == _ORDER
    assert written == counts
    assert payload == counts
    assert written["blood"] + written["affinal"] + written["in_law_parents"] == written["total"]
    assert raw.endswith("\n")
    assert path.parent.is_dir(), "the writer creates a missing parent directory"

    # Deterministic bytes: re-writing the same counts reproduces the file.
    first = raw
    crawl.write_scope_summary(dict(counts), path)
    assert path.read_text(encoding="utf-8") == first


def test_gate_off_writes_the_full_gate_state(monkeypatch, tmp_path):
    """An ungated run writes ``gate_scope`` ``full`` with its own graph counts."""
    url = "https://example.invalid/otto_nuclear.txt"
    text = (
        "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
        "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
        "children:                 Karl             1 Jan 1920 Arzis\n"
    )

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Otto", "Brenner"):
            return [SearchHit(document_url=url, snippet=text)]
        return []

    def fake_fetch_document(session, fetched_url, logger):
        return text if fetched_url == url else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=2,
        max_generations=5,
        max_requests=50,
        search_strategy="direct-first",
        contact="test@example.invalid",
        output_dir=tmp_path,
        blood_eligibility_gate=False,
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_scope_summary"))

    payload = json.loads(
        (tmp_path / f"{config.export_base_name}{crawl.SCOPE_SUMMARY_SUFFIX}").read_text(
            encoding="utf-8"
        )
    )
    root = next(
        person for person in graph.people()
        if "Otto" in person.given_names and "Brenner" in person.surnames
    )
    blood, affinal, in_law_parents, total = kinship.blood_scope_counts(graph, root.id)
    assert list(payload) == _ORDER
    assert payload["gate_scope"] == "full"
    assert (payload["blood"], payload["affinal"], payload["in_law_parents"], payload["total"]) == (
        blood, affinal, in_law_parents, total,
    )
    assert payload["excluded_candidates"] == 0
    assert payload["byproduct_notes"] == 0
    assert payload["fallback_searches"] == 0
    assert payload["fallback_cap"] == config.ambiguity_fallback_max_requests
