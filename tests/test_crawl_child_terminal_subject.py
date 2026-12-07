"""M085/S01 T03: crawl-level acceptance for derived surname-less children.

A surname-less children row in the Koblenz family-group-sheet format inherits
the family surname, so the child's own searchable name is
``(child given, family surname)``.  Extraction derives that pair
(T01), the crawl enqueues it as a terminal direct search subject behind the
default-on ``derive_child_search_subjects`` rollback (T02), and this file
drives the *real* orchestrator over a stubbed transport to prove the wire:

* a beyond-hop surname-less child is searched by the derived name and its own
  document's facts land in the graph;
* that child is terminal -- their own child is recorded but never searched;
* the feature-off crawl is byte-identical to the pre-feature search sequence;
* a within-reach child is NOT re-enqueued at terminal depth, so its
  descendants still expand (D264).

All names and places are synthetic pool vocabulary (INV-05); every document
lives at ``example.invalid``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

# Beyond-hop fixture: the root's document is a marriage only (no children
# row), so Karl is never within the ordinary walk.  Anna (the root's wife,
# reached at depth 1) carries the family sheet whose surname-less child Karl
# sits one hop beyond a max_tree_search_depth of 1.
_ROOT_DOC = "https://example.invalid/otto_marriage.txt"
_ANNA_DOC = "https://example.invalid/anna_family.txt"
_KARL_DOC = "https://example.invalid/karl_family.txt"

_ROOT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
)
_ANNA_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)
_KARL_TEXT = (
    "husband:   Weber           Karl             1 Jan 1925 Arzis\n"
    "wife:      Fischer         Berta            1 Jan 1927 Arzis\n"
    "children:                  Emil             1 Jan 1950 Arzis\n"
)

# Within-reach fixture (D264): the root's own sheet names Karl as a
# surname-less child, so the ordinary walk already enqueues him at depth 1
# under max_tree_search_depth 2.  Karl's own sheet names Emil, who must still
# expand because the derived-subject block skipped the already-reached child.
_ROOT_REACH_DOC = "https://example.invalid/otto_family.txt"
_KARL_REACH_DOC = "https://example.invalid/karl_reach_family.txt"
_EMIL_REACH_DOC = "https://example.invalid/emil_reach_family.txt"

_ROOT_REACH_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)
_KARL_REACH_TEXT = (
    "husband:   Weber           Karl             1 Jan 1925 Arzis\n"
    "wife:      Fischer         Berta            1 Jan 1927 Arzis\n"
    "children:                  Emil             1 Jan 1950 Arzis\n"
)
_EMIL_REACH_TEXT = (
    "husband:   Weber           Emil             1 Jan 1950 Arzis\n"
)


def _run(
    monkeypatch,
    tmp_path,
    *,
    derive: bool = True,
    max_depth: int = 1,
    documents: dict[str, str],
    hits_by_name: dict[tuple[str, str], str],
) -> tuple[list[tuple[str, str]], PersonGraph]:
    """Drive one crawl with a stubbed transport and return (searches, graph)."""
    searches: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger,
                                   village_filter, max_hits, state=None):
        searches.append((given, surname))
        url = hits_by_name.get((given, surname))
        if url is None:
            return []
        return [SearchHit(document_url=url, snippet=documents[url])]

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=max_depth,
        max_requests=100,
        contact="test@example.invalid",
        output_dir=tmp_path,
        derive_child_search_subjects=derive,
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_crawl_child_terminal_subject"))
    return searches, graph


def _relationship_exists(graph, a_given: str, a_surname: str, b_given: str, b_surname: str) -> bool:
    people = list(graph.people())
    a = next((p for p in people if p.primary_given == a_given and p.primary_surname == a_surname), None)
    b = next((p for p in people if p.primary_given == b_given and p.primary_surname == b_surname), None)
    if a is None or b is None:
        return False
    return any(
        {rel.person_a, rel.person_b} == {a.id, b.id} and rel.type == "parent-child"
        for rel in graph.relationships()
    )


def _has_person(graph, given: str, surname: str) -> bool:
    return any(
        p.primary_given == given and p.primary_surname == surname
        for p in graph.people()
    )


# ---------------------------------------------------------------------------
# Default-on: the beyond-hop child is searched by their derived name
# ---------------------------------------------------------------------------


def test_beyond_hop_surname_less_child_is_searched_by_derived_name(monkeypatch, tmp_path):
    """Karl sits at depth 2 under max_tree_search_depth 1 (Anna, depth 1,
    names him surname-less).  The derived-subject seam searches him anyway,
    under his derived family surname."""
    searches, graph = _run(
        monkeypatch, tmp_path,
        documents={_ROOT_DOC: _ROOT_TEXT, _ANNA_DOC: _ANNA_TEXT, _KARL_DOC: _KARL_TEXT},
        hits_by_name={
            ("Otto", "Weber"): _ROOT_DOC,
            ("Anna", "Mueller"): _ANNA_DOC,
            ("Karl", "Weber"): _KARL_DOC,
        },
    )

    assert ("Karl", "Weber") in searches
    assert _has_person(graph, "Karl", "Weber")


def test_beyond_hop_childs_own_document_facts_enter_the_graph(monkeypatch, tmp_path):
    """Searching Karl by the derived name fetches his own document, whose
    family sheet names his wife and child -- those facts are what prove the
    document actually landed, not just that a request was spent."""
    searches, graph = _run(
        monkeypatch, tmp_path,
        documents={_ROOT_DOC: _ROOT_TEXT, _ANNA_DOC: _ANNA_TEXT, _KARL_DOC: _KARL_TEXT},
        hits_by_name={
            ("Otto", "Weber"): _ROOT_DOC,
            ("Anna", "Mueller"): _ANNA_DOC,
            ("Karl", "Weber"): _KARL_DOC,
        },
    )

    assert ("Karl", "Weber") in searches
    assert _has_person(graph, "Berta", "Fischer")
    assert _relationship_exists(graph, "Karl", "Weber", "Emil", "Weber")


def test_derived_child_is_terminal(monkeypatch, tmp_path):
    """Karl's own document names his child Emil: Emil is recorded as a
    person and as Karl's child, but the terminal subject's hit must not
    enqueue Emil for a search of his own."""
    searches, graph = _run(
        monkeypatch, tmp_path,
        documents={_ROOT_DOC: _ROOT_TEXT, _ANNA_DOC: _ANNA_TEXT, _KARL_DOC: _KARL_TEXT},
        hits_by_name={
            ("Otto", "Weber"): _ROOT_DOC,
            ("Anna", "Mueller"): _ANNA_DOC,
            ("Karl", "Weber"): _KARL_DOC,
        },
    )

    assert ("Karl", "Weber") in searches
    assert ("Emil", "Weber") not in searches
    assert _has_person(graph, "Emil", "Weber")
    assert _relationship_exists(graph, "Karl", "Weber", "Emil", "Weber")


# ---------------------------------------------------------------------------
# Feature-off: byte-identical to the pre-feature crawl
# ---------------------------------------------------------------------------


def test_feature_off_does_not_search_the_beyond_hop_child(monkeypatch, tmp_path):
    searches, graph = _run(
        monkeypatch, tmp_path, derive=False,
        documents={_ROOT_DOC: _ROOT_TEXT, _ANNA_DOC: _ANNA_TEXT, _KARL_DOC: _KARL_TEXT},
        hits_by_name={
            ("Otto", "Weber"): _ROOT_DOC,
            ("Anna", "Mueller"): _ANNA_DOC,
            ("Karl", "Weber"): _KARL_DOC,
        },
    )

    assert ("Karl", "Weber") not in searches
    # Karl appears only as Anna's recorded child, never as his own document.
    assert not _has_person(graph, "Berta", "Fischer")
    assert not _relationship_exists(graph, "Karl", "Weber", "Emil", "Weber")


def test_feature_off_search_sequence_matches_the_pre_feature_crawl(monkeypatch, tmp_path):
    """The flag is a field rollback: everything before the derived subject is
    the exact same ordered search list as a pre-feature run, and the only
    difference feature-on makes is the appended terminal child search."""
    documents = {_ROOT_DOC: _ROOT_TEXT, _ANNA_DOC: _ANNA_TEXT, _KARL_DOC: _KARL_TEXT}
    hits = {
        ("Otto", "Weber"): _ROOT_DOC,
        ("Anna", "Mueller"): _ANNA_DOC,
        ("Karl", "Weber"): _KARL_DOC,
    }
    off_searches, _ = _run(
        monkeypatch, tmp_path / "off", derive=False,
        documents=documents, hits_by_name=hits,
    )
    on_searches, _ = _run(
        monkeypatch, tmp_path / "on", derive=True,
        documents=documents, hits_by_name=hits,
    )

    assert off_searches == [("Otto", "Weber"), ("Anna", "Mueller")]
    assert on_searches == off_searches + [("Karl", "Weber")]


# ---------------------------------------------------------------------------
# D264: a within-reach child keeps its ordinary expansion
# ---------------------------------------------------------------------------


def test_within_reach_child_is_not_re_enqueued_at_terminal_depth(
    monkeypatch, tmp_path, caplog,
):
    """The root's own sheet already enqueues Karl at depth 1 (reachable under
    max_tree_search_depth 2), so the derived-subject block must skip him
    rather than re-queue him at terminal depth -- otherwise his own child
    Emil would be recorded but never searched."""
    caplog.set_level(logging.INFO, logger="test_crawl_child_terminal_subject")
    searches, graph = _run(
        monkeypatch, tmp_path, derive=True, max_depth=2,
        documents={
            _ROOT_REACH_DOC: _ROOT_REACH_TEXT,
            _KARL_REACH_DOC: _KARL_REACH_TEXT,
            _EMIL_REACH_DOC: _EMIL_REACH_TEXT,
        },
        hits_by_name={
            ("Otto", "Weber"): _ROOT_REACH_DOC,
            ("Anna", "Mueller"): _ROOT_REACH_DOC,
            ("Karl", "Weber"): _KARL_REACH_DOC,
            ("Emil", "Weber"): _EMIL_REACH_DOC,
        },
    )

    # Karl is searched once (ordinary reach), and his descendant expands.
    assert searches.count(("Karl", "Weber")) == 1
    assert ("Emil", "Weber") in searches
    assert _has_person(graph, "Emil", "Weber")
    # The derived-subject block saw a child the ordinary walk already
    # enqueued, so it queued nothing and counted the D264 skip.
    assert any(
        "Derived child search subjects: 0 queued as terminal direct searches (1 skipped"
        in line for line in caplog.messages
    )
