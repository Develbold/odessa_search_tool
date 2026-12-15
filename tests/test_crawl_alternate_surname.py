"""M088/S01 T03: crawl-level acceptance for alternate-surname searches.

A searched person whose record states a ``geb.``/``verh.`` alternate surname
has that surname recorded on ``Person.surnames`` by extraction's self-alias
harvest. The T01 derivation turns it into a terminal direct search subject;
this file drives the *real* orchestrator over a stubbed transport to prove
the wire behind the default-on ``alternate_surname_search`` rollback (T02):

* the alternate surname is searched and that search's document facts land
  in the graph;
* the alternate subject is terminal -- its own relatives are recorded but
  never searched;
* the feature-off crawl is byte-identical to the pre-feature ordered search
  sequence, the only difference being the appended alternate search;
* a crawl seeded from either surname searches both names exactly once (the
  reverse-direction dedup).

All names and places are synthetic pool vocabulary (INV-05); every document
lives at ``example.invalid``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_crawl_alternate_surname")

# Root (maiden-name) record: its only content is Anna's own alternate
# surname statement, so the ordinary relationship walk discovers nobody.
_ROOT_MAIDEN_DOC = "https://example.invalid/anna_maiden_record.txt"
_ROOT_MAIDEN_TEXT = "Anna Mueller, verh. Weber, was born 1885 in Arzis.\n"

# Alternate (married-name) record: a family sheet whose spouse and child
# facts only exist if the alternate search actually fetched this document.
_ALT_MARRIED_DOC = "https://example.invalid/anna_married_family.txt"
_ALT_MARRIED_TEXT = (
    "husband:   Weber          Otto             1 Jan 1880 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1885 Arzis\n"
    "children:                 Karl             1 Jan 1910 Arzis\n"
)

# Reverse direction: root (married) record names the maiden surname, and
# the alternate (maiden) record names the married surname back.
_ROOT_MARRIED_DOC = "https://example.invalid/anna_married_record.txt"
_ROOT_MARRIED_TEXT = "Anna Weber, geb. Mueller, was born 1885 in Arzis.\n"
_ALT_MAIDEN_DOC = "https://example.invalid/anna_maiden_family.txt"
_ALT_MAIDEN_TEXT = "Anna Mueller, verh. Weber, was born 1885 in Arzis.\n"


def _run(
    monkeypatch,
    tmp_path,
    *,
    given: str,
    surname: str,
    alternate_surname_search: bool = True,
    max_depth: int = 0,
    documents: dict[str, str],
    hits_by_name: dict[tuple[str, str], str],
) -> tuple[list[tuple[str, str]], PersonGraph]:
    """Drive one crawl with a stubbed transport and return (searches, graph)."""
    searches: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, g, s, logger,
                                   village_filter, max_hits, state=None):
        searches.append((g, s))
        url = hits_by_name.get((g, s))
        if url is None:
            return []
        return [SearchHit(document_url=url, snippet=documents[url])]

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=max_depth,
        max_requests=100,
        contact="test@example.invalid",
        output_dir=tmp_path,
        alternate_surname_search=alternate_surname_search,
        # Orthogonal eligibility axis: these tests pin the M088/S01 alternate
        # surname seam, not the M093 blood-affinal gate, so they run the
        # documented field rollback (pre-gate eligibility exactly).
        blood_eligibility_gate=False,
    )
    graph = crawl.run_crawl(config, _LOG)
    return searches, graph


def _has_person(graph, given: str, surname: str) -> bool:
    return any(
        p.primary_given == given and p.primary_surname == surname
        for p in graph.people()
    )


# ---------------------------------------------------------------------------
# Default-on: the alternate surname is searched and its facts land
# ---------------------------------------------------------------------------


def test_alternate_surname_is_searched(monkeypatch, tmp_path):
    """Anna is searched under her recorded verh. (married) surname after her
    maiden-name record states it."""
    searches, _ = _run(
        monkeypatch, tmp_path,
        given="Anna", surname="Mueller",
        documents={_ROOT_MAIDEN_DOC: _ROOT_MAIDEN_TEXT, _ALT_MARRIED_DOC: _ALT_MARRIED_TEXT},
        hits_by_name={
            ("Anna", "Mueller"): _ROOT_MAIDEN_DOC,
            ("Anna", "Weber"): _ALT_MARRIED_DOC,
        },
    )

    assert searches == [("Anna", "Mueller"), ("Anna", "Weber")]


def test_alternate_searchs_document_facts_enter_the_graph(monkeypatch, tmp_path):
    """The spouse and child named on the alternate record prove the alternate
    search actually fetched and processed its own document -- a request alone
    is not evidence."""
    _, graph = _run(
        monkeypatch, tmp_path,
        given="Anna", surname="Mueller",
        documents={_ROOT_MAIDEN_DOC: _ROOT_MAIDEN_TEXT, _ALT_MARRIED_DOC: _ALT_MARRIED_TEXT},
        hits_by_name={
            ("Anna", "Mueller"): _ROOT_MAIDEN_DOC,
            ("Anna", "Weber"): _ALT_MARRIED_DOC,
        },
    )

    assert _has_person(graph, "Otto", "Weber")
    assert _has_person(graph, "Karl", "Weber")


# ---------------------------------------------------------------------------
# The alternate subject is terminal
# ---------------------------------------------------------------------------


def test_alternate_subject_is_terminal(monkeypatch, tmp_path):
    """The alternate subject is searched for its own facts, but it is a leaf:
    Karl is recorded as its child and never enqueued for a search of his
    own, even though the crawl depth would otherwise allow one hop."""
    searches, graph = _run(
        monkeypatch, tmp_path,
        given="Anna", surname="Mueller", max_depth=1,
        documents={_ROOT_MAIDEN_DOC: _ROOT_MAIDEN_TEXT, _ALT_MARRIED_DOC: _ALT_MARRIED_TEXT},
        hits_by_name={
            ("Anna", "Mueller"): _ROOT_MAIDEN_DOC,
            ("Anna", "Weber"): _ALT_MARRIED_DOC,
        },
    )

    # The alternate is enqueued at max_tree_search_depth (1), so its relatives
    # land at depth 2 and never pass the enqueue gate.
    assert ("Anna", "Weber") in searches
    assert ("Karl", "Weber") not in searches
    assert _has_person(graph, "Karl", "Weber")


# ---------------------------------------------------------------------------
# Feature-off: byte-identical to the pre-feature crawl
# ---------------------------------------------------------------------------


def test_feature_off_does_not_search_the_alternate_surname(monkeypatch, tmp_path):
    searches, _ = _run(
        monkeypatch, tmp_path,
        given="Anna", surname="Mueller", alternate_surname_search=False,
        documents={_ROOT_MAIDEN_DOC: _ROOT_MAIDEN_TEXT, _ALT_MARRIED_DOC: _ALT_MARRIED_TEXT},
        hits_by_name={
            ("Anna", "Mueller"): _ROOT_MAIDEN_DOC,
            ("Anna", "Weber"): _ALT_MARRIED_DOC,
        },
    )

    assert searches == [("Anna", "Mueller")]


def test_feature_off_search_sequence_matches_the_pre_feature_crawl(monkeypatch, tmp_path):
    """The flag is a field rollback: the off sequence is exactly the
    pre-feature one, and the only thing feature-on appends is the alternate
    search."""
    documents = {_ROOT_MAIDEN_DOC: _ROOT_MAIDEN_TEXT, _ALT_MARRIED_DOC: _ALT_MARRIED_TEXT}
    hits = {
        ("Anna", "Mueller"): _ROOT_MAIDEN_DOC,
        ("Anna", "Weber"): _ALT_MARRIED_DOC,
    }
    off_searches, _ = _run(
        monkeypatch, tmp_path / "off",
        given="Anna", surname="Mueller", alternate_surname_search=False,
        documents=documents, hits_by_name=hits,
    )
    on_searches, _ = _run(
        monkeypatch, tmp_path / "on",
        given="Anna", surname="Mueller", alternate_surname_search=True,
        documents=documents, hits_by_name=hits,
    )

    assert off_searches == [("Anna", "Mueller")]
    assert on_searches == off_searches + [("Anna", "Weber")]


# ---------------------------------------------------------------------------
# Reverse-direction dedup: no identity is searched twice
# ---------------------------------------------------------------------------


def test_reverse_direction_dedups_each_identity_to_one_search(monkeypatch, tmp_path):
    """Seeded from the maiden surname the crawl derives the married one; the
    married record then states the maiden surname back. The reverse
    statement must not re-search the already-visited identity -- and the
    same holds seeded from the other surname."""
    maiden_searches, _ = _run(
        monkeypatch, tmp_path / "maiden",
        given="Anna", surname="Mueller",
        documents={
            _ROOT_MAIDEN_DOC: _ROOT_MAIDEN_TEXT,
            _ALT_MARRIED_DOC: "Anna Weber, geb. Mueller, was born 1885 in Arzis.\n",
        },
        hits_by_name={
            ("Anna", "Mueller"): _ROOT_MAIDEN_DOC,
            ("Anna", "Weber"): _ALT_MARRIED_DOC,
        },
    )
    married_searches, _ = _run(
        monkeypatch, tmp_path / "married",
        given="Anna", surname="Weber",
        documents={
            _ROOT_MARRIED_DOC: _ROOT_MARRIED_TEXT,
            _ALT_MAIDEN_DOC: _ALT_MAIDEN_TEXT,
        },
        hits_by_name={
            ("Anna", "Weber"): _ROOT_MARRIED_DOC,
            ("Anna", "Mueller"): _ALT_MAIDEN_DOC,
        },
    )

    expected = {("Anna", "Mueller"), ("Anna", "Weber")}
    assert set(maiden_searches) == expected
    assert set(married_searches) == expected
    for searches in (maiden_searches, married_searches):
        assert len(searches) == 2
        assert searches.count(("Anna", "Mueller")) == 1
        assert searches.count(("Anna", "Weber")) == 1


def test_reverse_statement_is_counted_as_a_skip_in_the_name_free_log(monkeypatch, tmp_path, caplog):
    """The mirror of M085's ledger line records the dedup by count only --
    never a name, a surname value or document text (INV-05)."""
    caplog.set_level(logging.INFO, logger=_LOG.name)
    _run(
        monkeypatch, tmp_path,
        given="Anna", surname="Mueller",
        documents={
            _ROOT_MAIDEN_DOC: _ROOT_MAIDEN_TEXT,
            _ALT_MARRIED_DOC: "Anna Weber, geb. Mueller, was born 1885 in Arzis.\n",
        },
        hits_by_name={
            ("Anna", "Mueller"): _ROOT_MAIDEN_DOC,
            ("Anna", "Weber"): _ALT_MARRIED_DOC,
        },
    )

    lines = [m for m in caplog.messages if m.startswith("Alternate surname search subjects:")]
    assert lines == [
        "Alternate surname search subjects: 1 queued as terminal direct searches "
        "(0 skipped: already searched or duplicate).",
        "Alternate surname search subjects: 0 queued as terminal direct searches "
        "(1 skipped: already searched or duplicate).",
    ]
    for line in lines:
        assert "Mueller" not in line and "Weber" not in line and "Anna" not in line
