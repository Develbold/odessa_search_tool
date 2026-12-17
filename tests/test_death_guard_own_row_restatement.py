"""Pin for the death-row guard's own-row restatement scope (M094 review
required change 3).

The guard exists for a dated death row that names ONLY the deceased -- the
columnar death register (``is_subject`` False) or a GEDLIST ``+`` death line
(which cites only its ``name`` as evidence). It must NOT fire for a
family-sheet death remark on the person's OWN restated row: ``is_subject``
marks the sheet identified that row as the crawl subject's own row, and the
row cites itself as the death's evidence. A channel-less death there is the
person's own restatement and must merge -- before the fix it was withheld to
nothing, vanishing the death from the export.

Synthetic-pool names only (INV-05). Drives the real orchestrator through the
stubbed transport seam so extraction, identity resolution, the attribution
guard and post-crawl consistency all run.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_death_guard_own_row_restatement")

_FATHER1 = (
    "Family Sheet\n"
    "\n"
    "husband:  Kienholz   Peter     15 May 1809 Poland\n"
    "wife:     Quellenfeld  Rosina    1 Jan 1811 Poland   m. 1826 in Poland\n"
)
# The father's OWN row restated with only a dated death, no birth data: the
# channel-less own-row remark the guard must merge, not withhold.
_FATHER2 = (
    "Family Sheet\n"
    "\n"
    "husband:  Kienholz   Peter     d. 28 Dec 1864 in Neu Arcis\n"
    "wife:     Quellenfeld  Rosina    1 Jan 1811 Poland   m. 1826 in Poland\n"
)
_SON = (
    "Family Sheet\n"
    "\n"
    "husband:  Kienholz   Peter     15 May 1844 Neu Arcis\n"
    "wife:     Quellmoor  Rosine    1 Jan 1845 Neu Arcis   m. 1864 in Neu Arcis\n"
    "children:               Christina  31 Aug 1866 Neu Arcis\n"
)

_DOCS = {"f1": _FATHER1, "f2": _FATHER2, "son": _SON}


def _run(monkeypatch, tmp_path, caplog):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Peter", "Kienholz"):
            return [
                SearchHit(document_url="f1", snippet=_FATHER1),
                SearchHit(document_url="son", snippet=_SON),
                SearchHit(document_url="f2", snippet=_FATHER2),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return _DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Peter",
        surname="Kienholz",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path,
    )
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        return crawl.run_crawl(config, _LOG)


def _peters(graph):
    return [
        person for person in graph.people()
        if person.primary_given == "Peter" and person.primary_surname == "Kienholz"
    ]


def test_own_row_death_remark_merges_not_withheld(monkeypatch, tmp_path, caplog):
    graph = _run(monkeypatch, tmp_path, caplog)
    peters = _peters(graph)
    assert len(peters) == 2, [
        (p.id, p.birth_year, p.death_year) for p in peters
    ]

    elder = next(p for p in peters if p.birth_year == "15 May 1809")
    son = next(p for p in peters if p.birth_year == "15 May 1844")

    # The father's own restated death merged onto his identity, not vanished.
    assert elder.death_year == "28 Dec 1864", elder.notes
    assert elder.death_place == "Neu Arcis"
    assert son.death_year is None

    # No false withhold note on the identity whose death is recorded.
    assert not any("Withheld death_year" in note for note in elder.notes), elder.notes

    # INV-03: the two same-named identities stay two people.
    assert elder.id != son.id
