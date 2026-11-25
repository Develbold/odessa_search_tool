"""Integration test for M035/S02: the fused-spouse split, wired through
run_crawl's post-crawl pass.

Reproduces the fused-spouse case with synthetic names/villages of the same
shape. A root subject (Sterbweiderich Tannberg, a child of the first couple)
reaches a "Karl Tannberg" who appears as the husband (father) of three
different family sheets, each with a different mother: Kienholz (b. 1854),
Ahornbeck (b. 1878) and Quellenfeld (no birth year).

Karl's own birth data is kept close together (b. 1858 vs 1859, both
Sterbweideenstal) so name-only identity matching fuses the two real Karls into
one Person during the crawl (INV-02): their own birth years sit inside
resolve_identity_suffix's 18-year typo tolerance. The only signal left is
their spouses' birth years, 24 years apart. run_crawl's post-crawl
split_fused_spouses() must therefore separate them into exactly two Karl
identities -- one keeping Kienholz + the no-year Quellenfeld (the compatible
cluster) with children Sterbweiderich/Jakob/Maria, one carrying Ahornbeck with
children Gottlieb/Bernhard -- and flag_multiple_spouses() must leave the
remarriage Karl (still linked to 2 spouses) with the 'Linked to 2 spouses'
note for human review.

M060/S05 note: the same shape is now split EARLIER, at identity resolution.
The Ahornbeck sheet states its own 1859 birth year and its own family
(Elisabeth + Gottlieb/Bernhard), which the recorded 1858 identity (Anna
Kienholz + three children) does not have, so the crawl mints the 1859
identity from that row and the post-crawl fused-spouse pass finds nothing
left to split. The asserted SHAPE is unchanged -- exactly two Karls with the
two families, each reviewable -- and the pass itself keeps its unit battery
in tests/test_fused_spouse_split.py (including the shapes where the rows
state no differing year, which still need it).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

_ROOT_DOC_URL = "https://example.invalid/tannWoltdamm_kienholz.txt"
_AHORNBECK_DOC_URL = "https://example.invalid/tannWoltdamm_ahornbeck.txt"
_QUELLENFELD_DOC_URL = "https://example.invalid/tannWoltdamm_quellenfeld.txt"

# Sheet 1: Karl Tannberg (b. 1858) x Kienholz (b. 1854) -> Sterbweiderich/Jakob/Maria.
_ROOT_DOC_TEXT = (
    "husband:   Tannberg       Karl              1 Mar 1858 Sterbweideenstal\n"
    "wife:      Kienholz       Anna              1 Mar 1854 Sterbweideenstal\n"
    "children:                 Sterbweiderich         1 Jan 1880 Sterbweideenstal\n"
    "                          Jakob             1 Feb 1882 Sterbweideenstal\n"
    "                          Maria             1 Mar 1884 Sterbweideenstal\n"
)

# Sheet 2: Karl Tannberg (b. 1859) x Ahornbeck (b. 1878) -> Gottlieb/Bernhard.
_AHORNBECK_DOC_TEXT = (
    "husband:   Tannberg       Karl              1 Mar 1859 Sterbweideenstal\n"
    "wife:      Ahornbeck      Elisabeth         20 Jun 1878 Sterbweideenstal\n"
    "children:                 Gottlieb          1 Jan 1900 Sterbweideenstal\n"
    "                          Bernhard          1 Feb 1902 Sterbweideenstal\n"
)

# Sheet 3: Karl Tannberg (b. 1858) x Quellenfeld (no birth year) -- the remarriage.
_QUELLENFELD_DOC_TEXT = (
    "husband:   Tannberg       Karl              1 Mar 1858 Sterbweideenstal\n"
    "wife:      Quellenfeld    Katharina\n"
)


def _run(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Sterbweiderich", "Tannberg"):
            return [SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_DOC_TEXT)]
        if (given, surname) == ("Karl", "Tannberg"):
            return [
                SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_DOC_TEXT),
                SearchHit(document_url=_AHORNBECK_DOC_URL, snippet=_AHORNBECK_DOC_TEXT),
                SearchHit(document_url=_QUELLENFELD_DOC_URL, snippet=_QUELLENFELD_DOC_TEXT),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {
            _ROOT_DOC_URL: _ROOT_DOC_TEXT,
            _AHORNBECK_DOC_URL: _AHORNBECK_DOC_TEXT,
            _QUELLENFELD_DOC_URL: _QUELLENFELD_DOC_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Sterbweiderich",
        surname="Tannberg",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_fused_spouse_split")
    return crawl.run_crawl(config, logger)


def _spouse_names(graph, person):
    return sorted(graph.get_person(sid).display_name() for sid in graph.spouses_of(person.id))


def _child_names(graph, person):
    return sorted(graph.get_person(cid).display_name() for cid in graph.children_of(person.id))


def test_run_crawl_splits_fused_spouses_and_flags_remarriage(monkeypatch):
    graph = _run(monkeypatch)

    people_by_name: dict[tuple[str, str], list] = {}
    for p in graph.people():
        people_by_name.setdefault((p.primary_given, p.primary_surname), []).append(p)

    karls = people_by_name[("Karl", "Tannberg")]
    assert len(karls) == 2, f"expected exactly two Karl Tannberg identities, got {len(karls)}"

    # Identify the remarriage Karl (still linked to 2 spouses: Kienholz +
    # Quellenfeld) vs the split-off Karl (linked only to Ahornbeck).
    remarriage_karl = next(k for k in karls if len(graph.spouses_of(k.id)) == 2)
    ahornbeck_karl = next(k for k in karls if k.id != remarriage_karl.id)

    # The original identity keeps the compatible cluster: Kienholz (b. 1854)
    # plus the no-birth-year Quellenfeld (a no-year spouse conflicts with
    # nothing and stays with the first cluster), with children
    # Sterbweiderich/Jakob/Maria.
    assert _spouse_names(graph, remarriage_karl) == ["Anna Kienholz", "Katharina Quellenfeld"]
    assert _child_names(graph, remarriage_karl) == [
        "Sterbweiderich Tannberg", "Jakob Tannberg", "Maria Tannberg",
    ]

    # The split-off identity carries Ahornbeck (b. 1878) and her children.
    assert _spouse_names(graph, ahornbeck_karl) == ["Elisabeth Ahornbeck"]
    assert _child_names(graph, ahornbeck_karl) == [
        "Bernhard Tannberg", "Gottlieb Tannberg",
    ]

    # The split-off identity must be reviewable: it records why it was split.
    # Since M060/S05 the split happens earlier -- at identity resolution, from
    # the row's own stated year and the family that row states -- so the note
    # is the mint's evidence note rather than the post-crawl fused-spouse
    # pass's "linked to spouses with conflicting birth data" wording. The
    # requirement is the same: a reviewable explanation on the split node.
    assert any(
        n.startswith("Identity kept distinct") and "verify this split is correct" in n
        for n in ahornbeck_karl.notes
    ), "the split-off Karl must carry a reviewable 'Identity kept distinct' note"

    # The remarriage Karl (still linked to 2 spouses) must carry the
    # multi-spouse note for human review.
    assert any(
        n.startswith("Linked to 2 spouses") for n in remarriage_karl.notes
    ), "the remarriage Karl must carry the 'Linked to 2 spouses' note"

    # The split-off Karl is linked to a single spouse, so it must not be flagged.
    assert not any(n.startswith("Linked to ") for n in ahornbeck_karl.notes)


def test_run_crawl_reports_the_count_from_the_flagging_pass_itself(monkeypatch):
    """M073/S02: the summary line's flagged count is the value
    ``flag_multiple_spouses`` returns from its own loop.

    Before this change crawl.py walked every person a second time with
    ``spouses_of`` to recompute ``len(...) >= 2`` -- the same question the pass
    had just answered, at the same O(n x e) cost. A sentinel return pins the
    caller to the returned value: a regression to the second walk would log a
    real count instead."""

    class _RecordingHandler(logging.Handler):
        def __init__(self):
            super().__init__()
            self.records: list[logging.LogRecord] = []

        def emit(self, record):
            if "flagged for review" in record.getMessage():
                self.records.append(record)

    handler = _RecordingHandler()
    logger_name = "test_crawl_fused_spouse_split"
    logger = logging.getLogger(logger_name)
    logger.addHandler(handler)
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    monkeypatch.setattr(
        PersonGraph, "flag_multiple_spouses", lambda self: 4242,
    )
    try:
        _run(monkeypatch)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    assert len(handler.records) == 1, "exactly one summary line per crawl"
    message = handler.records[0].getMessage()
    assert "4242 flagged for review" in message, (
        f"crawl.py must log the pass-returned count, got: {message!r}"
    )


def test_run_crawl_flag_count_matches_the_notes_the_pass_wrote(monkeypatch):
    """With the real pass in place, the logged count is the number of people
    that actually carry the reviewable multi-spouse note -- the count and the
    notes are produced by the same loop."""

    class _RecordingHandler(logging.Handler):
        def __init__(self):
            super().__init__()
            self.records: list[logging.LogRecord] = []

        def emit(self, record):
            if "flagged for review" in record.getMessage():
                self.records.append(record)

    handler = _RecordingHandler()
    logger = logging.getLogger("test_crawl_fused_spouse_split")
    logger.addHandler(handler)
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    try:
        graph = _run(monkeypatch)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    noted = [
        person.id
        for person in graph.people()
        if any(n.startswith("Linked to ") for n in person.notes)
    ]
    assert len(noted) == 1, "this fixture has exactly one remarriage identity"
    assert len(handler.records) == 1
    assert "1 flagged for review" in handler.records[0].getMessage()
