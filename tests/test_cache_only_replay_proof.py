"""M063/S03: the row-provenance guards through the real cache-only replay.

S02 pinned both M063 guards (``tests/test_crawl_row_provenance_guards.py``)
over a stubbed-transport ``crawl.run_crawl``; ``tests/test_reexport_cache_only.py``
pinned the cache-replay session mechanics (miss/abort/empty404, fully-covered
completion, zero live requests) with empty search results. This module proves
the *composition*: the guards fire when the documents are served from a warm
on-disk cache through ``scripts/reexport_cache_only.py``'s
``_CacheOnlyReplaySession`` (whose ``requests.Session`` is a raising sentinel,
so a live request is structurally impossible), and the replayed graph exports
a validator-clean GEDCOM.

What is driven through the real session:

- Only ``crawl.discover_form`` and ``crawl.search_all_categories`` are stubbed
  (the S02 fixture protocol: the search surface is not what this slice
  proves). ``crawl.fetch_document`` is the production code: it calls
  ``session.get(url)``, the cache-only session serves the warm entry, and a
  document absent from the cache hits the sentinel/miss policy -- which is
  what makes these tests a cache-only replay rather than a stubbed fetch.
  Search-hit snippets are deliberately inert text, so every fact asserted
  below can only have come from the cached document text.

- The extraction seam is used exactly as S02 used it (MEM971): a foreign
  family-sheet block's rows are subject-relative by INV-01, so a block whose
  subject is not the searched person emits nothing through the bundled
  parsers. The injected facts cite the block's own lines (they are in the
  cached document text), and identity resolution/merges stay production code.

Two same-named wives, and why they stay two:

    Document A (the two-wife compilation) states wife 1 with NO birth data
    and records her parents. Document B (a foreign family's sheet) states a
    same-named wife with full birth data (1885) and a DIFFERENT parent pair,
    whose row supplies the machinery's own canonical birth-year identity key
    (``_canonical_identity_suffix`` -- the same key ``_collision_suffix_for``
    uses for same-sheet collisions). The engine indexes her under ``1885``, so
    ``resolve_identity_suffix`` routes a repeat 1885 mention to her rather
    than to the dataless wife 1 (the exact-suffix rejoin), and the
    family-consistency duplicate pass cannot collapse the pair: the two
    identities record disjoint parent pairs (``_duplicate_merge_allowed``'s
    parent-set gate). No name comparison is involved anywhere -- INV-02.

Everything else is the S02 guard battery verbatim:
    Guard 1 withholds document B's bare child-list birth fact from the
    dataless wife 1, keeps her node and her document-A spouse edge, and
    records one name-free INV-03 note plus one ``[fact-provenance]`` ledger
    line. Guard 2 keeps only the subject's own-cell surname and the recorded
    marriage partner's surname, with one name-free note and one
    ``[surname-harvest]`` ledger line.

Every name is drawn from ``scripts/scan_personal_data.py``'s SYNTHETIC_POOL
(INV-05); every document URL is example.invalid.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import logging
import sys
from pathlib import Path

import pytest

from odessa_tool import crawl
from odessa_tool.cache_store import write_entry
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import ExtractionResult, ParentChildFact, PersonFact
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.gedcom_validate import validate_gedcom
from odessa_tool.http_client import CacheMissError
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "reexport_cache_only.py"
_spec = importlib.util.spec_from_file_location("reexport_cache_only", _SCRIPT)
_reexport = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("reexport_cache_only", _reexport)
_spec.loader.exec_module(_reexport)

_LOG = logging.getLogger("test_cache_only_replay_proof")

# An inert hit snippet: if the cache were not serving the document text, the
# facts asserted below could not exist (S02 drove the text as the snippet; this
# module must prove the *cache* supplied it).
_SNIPPET = "Search result snippet; the family-sheet body is in the linked document."

# ---------------------------------------------------------------------------
# Document A -- the two-wife compilation (guard 1's home document)
# ---------------------------------------------------------------------------

_DOC_A_URL = "https://example.invalid/m063_replay_a.txt"

# Wife 1 states NO birth data on her own row (the dataless identity) and the
# sheet records her parents, which is what keeps her a distinct identity from
# document B's dated same-named wife (disjoint recorded parent pairs).
_DOC_A = "\n".join(
    [
        "Family group sheet extract, Sterbweideenstal (R. Vennhaus)",
        "",
        "husband:   Brenner       Otto        1880 Sterbweideenstal",
        "wife 1:    Kessler       Marta",
        "father:    Kessler       Michael     1850 Sterbweideenstal",
        "mother:    Braun         Anna        1855 Sterbweideenstal",
        "wife 2:    Weber         Katharina   1890 Neu Arzis          m. 1905",
        "children:                 Hans        1906 Sterbweideenstal",
        "                          Anna        1909 Sterbweideenstal",
    ]
)

# ---------------------------------------------------------------------------
# Document B -- a foreign family's sheet (the bare child list + same-named wife)
# ---------------------------------------------------------------------------

_DOC_B_URL = "https://example.invalid/m063_replay_b.txt"

_DOC_B = "\n".join(
    [
        "Family group sheet extract, Tarutino (R. Vennhaus)",
        "",
        "husband:   Steinke       Sterbweiderich   1860 Sterbweideenstal",
        "wife:      Kessler       Marta       1885 Neu Arzis          m. 1904",
        "father:    Kessler       Wilhelm     1830 Sterbweideenstal",
        "mother:    Keller        Rosina      1835 Sterbweideenstal",
        "children:                 Otto        1907 Sterbweideenstal",
    ]
)

_B_WIFE_LINE = "wife:      Kessler       Marta       1885 Neu Arzis          m. 1904"
_B_BLOCK_LINES = "\n".join(_DOC_B.splitlines()[2:])
# The census detector's shape (empty surname cell = leading separator, sibling
# context) rendered over document B's own child list. Injected at the
# extraction seam because today's parsers cite the whole line instead
# (MEM971); the names and years are document B's own.
_BARE_CHILD_LIST_ROW = ", Marta 1900, Otto 1907"

# ---------------------------------------------------------------------------
# Document C -- the surname-harvest paragraph (guard 2's home document)
# ---------------------------------------------------------------------------

_HARVEST_URL = "https://example.invalid/m063_replay_harvest.txt"

_HARVEST_DOC = "\n".join(
    [
        "Family group sheet extract, Sterbweideenstal (R. Vennhaus)",
        "",
        "husband:   Brenner       Otto        1880 Sterbweideenstal",
        "wife:      Keller        Anna        1885 Neu Arzis          m. 1902",
        "children:                 Hans        1905 Sterbweideenstal",
        "husband:   Kienholz      Sterbweiderich   1870 Sterbweideenstal",
        "wife:      Quellenfeld   Katharina   1875 Sterbweideenstal        geb. Brenner",
        "children:                 Emma        1900 Sterbweideenstal",
        "husband:   Steinke       Georg       1865 Sterbweideenstal",
        "wife:      Kessler       Marta       1870 Sterbweideenstal        verh. Steinke",
        "children:                 Otto        1895 Sterbweideenstal",
    ]
)

_ALL_DOCUMENTS = {
    _DOC_A_URL: _DOC_A,
    _DOC_B_URL: _DOC_B,
}


# ---------------------------------------------------------------------------
# The extraction seam (document B only)
# ---------------------------------------------------------------------------


def _fake_extract_factory(real_extract):
    """Delegate to the real extractor everywhere but document B, whose foreign
    block enters through this seam (see the module docstring)."""

    def fake_extract(
        document_text, subject_given, subject_surname, document_url, **kwargs,
    ):
        if document_url != _DOC_B_URL:
            return real_extract(
                document_text, subject_given, subject_surname, document_url, **kwargs,
            )
        result = ExtractionResult()
        # The same-named wife's own row: full birth data, and the machinery's
        # canonical birth-year identity key (what extraction's same-sheet
        # collision handling would mint for such a row).
        result.person_facts.append(
            PersonFact(
                "Marta Kessler",
                "1885",
                "Neu Arzis",
                None,
                None,
                "F",
                "1885",
                False,
                document_url=_DOC_B_URL,
                evidence={"birth_year": _B_WIFE_LINE, "birth_place": _B_WIFE_LINE},
            )
        )
        # Her own (different) parent pair -- what keeps her a separate person
        # from document A's dataless wife 1 in the duplicate-merge pass.
        for parent_name, parent_year in (
            ("Kessler Wilhelm", "1830"),
            ("Keller Rosina", "1835"),
        ):
            result.parent_child_facts.append(
                ParentChildFact(
                    parent_name,
                    "Marta Kessler",
                    _DOC_B_URL,
                    _B_BLOCK_LINES,
                    "1885",
                    parent_birth_year=parent_year,
                    parent_birth_place="Sterbweideenstal",
                    child_birth_year="1885",
                )
            )
        # The foreign bare child-list row: a given-name collision with wife 1,
        # from a document other than the one recording her spouse edge.
        result.person_facts.append(
            PersonFact(
                "Marta Kessler",
                "1900",
                None,
                None,
                None,
                None,
                None,
                False,
                document_url=_DOC_B_URL,
                evidence={"birth_year": _BARE_CHILD_LIST_ROW},
            )
        )
        return result

    return fake_extract


# ---------------------------------------------------------------------------
# Cache-only replay harness
# ---------------------------------------------------------------------------


def _config(tmp_path: Path, given: str, surname: str) -> CrawlConfig:
    return CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path / "out",
        cache_dir=tmp_path / "cache",
    )


def _warm_cache(config: CrawlConfig, documents: dict[str, str], session) -> None:
    """Populate the on-disk cache with a GET entry per document, keyed through
    the session's own key formula (never a hand-rolled key)."""
    config.cache_dir.mkdir(parents=True, exist_ok=True)
    for url, text in documents.items():
        write_entry(
            config.cache_dir,
            session._cache_key("GET", url, None, None),
            {"status_code": 200, "url": url, "text": text, "headers": {}, "request": {}},
        )


def _run_replay(
    monkeypatch,
    tmp_path: Path,
    *,
    given: str,
    surname: str,
    hits: dict[tuple[str, str], list[str]],
    documents: dict[str, str],
    on_miss: str = "abort",
):
    """Run the real orchestrator over the cache-only session.

    ``hits`` maps a searched (given, surname) to the document URLs the stub
    search returns; document text itself is never handed to the crawl -- only
    the cache is.
    """
    config = _config(tmp_path, given, surname)
    config.cache_dir.mkdir(parents=True, exist_ok=True)
    probe = _reexport._CacheOnlyReplaySession(config, logging.getLogger("probe"))
    _warm_cache(config, documents, probe)

    _reexport._CacheOnlyReplaySession._on_miss = on_miss
    holder: list[_reexport._CacheOnlyReplaySession] = []

    class _Capturing(_reexport._CacheOnlyReplaySession):
        def __init__(self, cfg, logger):
            super().__init__(cfg, logger)
            holder.append(self)

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, hit_given, hit_surname, logger, village_filter,
        max_hits, state=None,
    ):
        return [
            SearchHit(document_url=url, snippet=_SNIPPET)
            for url in hits.get((hit_given, hit_surname), [])
        ]

    monkeypatch.setattr(crawl, "PoliteSession", _Capturing)
    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(
        crawl, "extract_relatives", _fake_extract_factory(crawl.extract_relatives),
    )

    graph = crawl.run_crawl(config, _LOG)
    return graph, holder[0]


_OTTO_HITS = {("Otto", "Brenner"): [_DOC_A_URL, _DOC_B_URL]}
_ANNA_HITS = {("Anna", "Keller"): [_HARVEST_URL]}


def _guard1_graph(monkeypatch, tmp_path, *, on_miss: str = "abort"):
    return _run_replay(
        monkeypatch,
        tmp_path,
        given="Otto",
        surname="Brenner",
        hits=_OTTO_HITS,
        documents=_ALL_DOCUMENTS,
        on_miss=on_miss,
    )


def _harvest_graph(monkeypatch, tmp_path):
    return _run_replay(
        monkeypatch,
        tmp_path,
        given="Anna",
        surname="Keller",
        hits=_ANNA_HITS,
        documents={_HARVEST_URL: _HARVEST_DOC},
    )


# ---------------------------------------------------------------------------
# Selection helpers (shape assertions, never node counts for identity claims)
# ---------------------------------------------------------------------------


def _people_named(graph, given: str, surname: str):
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _dataless_wife(graph):
    """Document A's wife 1: the same-named node stating no birth data."""
    matches = [p for p in _people_named(graph, "Marta", "Kessler") if p.birth_year is None]
    assert len(matches) == 1, [person.display_name() for person in _people_named(graph, "Marta", "Kessler")]
    return matches[0]


def _born_1885_wife(graph):
    matches = [p for p in _people_named(graph, "Marta", "Kessler") if p.birth_year == "1885"]
    assert len(matches) == 1, [person.display_name() for person in _people_named(graph, "Marta", "Kessler")]
    return matches[0]


def _spouse_edges(graph, person_id: str):
    return [
        rel for rel in graph.relationships()
        if rel.type == "spouse" and person_id in (rel.person_a, rel.person_b)
    ]


def _ledger_lines(caplog, marker: str) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if marker in record.getMessage()
    ]


# ---------------------------------------------------------------------------
# The replay itself: zero live requests, documents served from the cache
# ---------------------------------------------------------------------------


def test_cache_only_replay_serves_the_documents_with_zero_live_requests(monkeypatch, tmp_path):
    """The guards below run on documents the cache-only session served: every
    GET is a cache hit, no budget slot is spent, and the network sentinel is
    never reached (live_requests = 0 by construction)."""
    graph, session = _guard1_graph(monkeypatch, tmp_path)

    assert session.cache_hit_count == 2  # one GET per cached document
    assert session.cache_misses == 0
    assert session.missed_urls == []
    assert session.request_count == 0  # live_requests=0
    assert _people_named(graph, "Otto", "Brenner"), "the replay produced a graph"


def test_the_network_sentinel_refuses_every_live_path(tmp_path):
    """The session's underlying transport is the raising sentinel, so a live
    request is structurally impossible -- not merely discouraged."""
    config = _config(tmp_path, "Otto", "Brenner")
    session = _reexport._CacheOnlyReplaySession(config, logging.getLogger("test"))
    with pytest.raises(AssertionError) as excinfo:
        session.session.get("https://example.invalid/live")
    assert "live network call" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Guard 1 -- the dataless wife 1 and the row-foreign birth fact
# ---------------------------------------------------------------------------


def test_wife1_keeps_her_node_and_the_document_a_spouse_edge(monkeypatch, tmp_path):
    graph, _session = _guard1_graph(monkeypatch, tmp_path)

    wife = _dataless_wife(graph)
    # The row-foreign birth fact never fused onto her.
    assert wife.birth_year is None
    assert wife.birth_place is None
    # INV-03: the rejected fact drops neither the node nor her own sex/edge.
    assert wife.sex == "F"
    edges = _spouse_edges(graph, wife.id)
    assert len(edges) == 1, edges
    assert edges[0].evidence.document_url == _DOC_A_URL
    partner_id = (
        edges[0].person_b if edges[0].person_a == wife.id else edges[0].person_a
    )
    partner = graph.get_person(partner_id)
    assert (partner.primary_given, partner.primary_surname) == ("Otto", "Brenner")


def test_wife1_row_foreign_birth_fact_is_withheld_with_a_name_free_note(monkeypatch, tmp_path):
    graph, _session = _guard1_graph(monkeypatch, tmp_path)

    wife = _dataless_wife(graph)
    notes = [note for note in wife.notes if "bare child-list row" in note]
    assert len(notes) == 1, wife.notes
    assert "birth_year" in notes[0]
    assert _DOC_B_URL in notes[0]
    # The INV-03 note is name-free: it names the withheld field and the
    # source URL only (INV-05's review discipline).
    assert "Marta" not in notes[0] and "Kessler" not in notes[0]


def test_wife1_withhold_records_one_name_free_ledger_line(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    _guard1_graph(monkeypatch, tmp_path)

    lines = _ledger_lines(caplog, "[fact-provenance]")
    assert len(lines) == 1, lines
    assert "action=withhold" in lines[0]
    assert "reason=bare-child-list-row-on-spouse-identity" in lines[0]
    assert "fields=birth_year" in lines[0]
    assert "Marta" not in lines[0] and "Kessler" not in lines[0]


# ---------------------------------------------------------------------------
# INV-02 -- the distinct same-named wife stays a separate identity
# ---------------------------------------------------------------------------


def test_distinct_same_named_wife_stays_a_separate_identity(monkeypatch, tmp_path):
    graph, _session = _guard1_graph(monkeypatch, tmp_path)

    wife = _dataless_wife(graph)
    born = _born_1885_wife(graph)
    # Two distinct nodes carrying the same name, one dataless and one dated.
    assert wife.id != born.id
    assert wife.display_name() == born.display_name() == "Marta Kessler"
    assert born.birth_place == "Neu Arcis"  # normalized from "Neu Arzis"
    # The family-consistency duplicate pass did not fuse them: each identity
    # keeps its own recorded parent pair, and no parent is shared.
    wife_parents = set(graph.parents_of(wife.id))
    born_parents = set(graph.parents_of(born.id))
    assert len(wife_parents) == 2
    assert len(born_parents) == 2
    assert wife_parents.isdisjoint(born_parents)
    # The dataless wife 1 holds the document-A spouse edge; the split-off
    # wife holds none from document A.
    assert [rel.evidence.document_url for rel in _spouse_edges(graph, wife.id)] == [
        _DOC_A_URL
    ]
    assert _spouse_edges(graph, born.id) == []


def test_same_named_wife_split_is_the_engines_own_birth_year_route(monkeypatch, tmp_path):
    """A repeat mention stating 1885 rejoins the split-off wife through
    ``resolve_identity_suffix``'s exact-suffix rejoin -- the engine's own
    birth-data route, not a name comparison (INV-02)."""
    graph, _session = _guard1_graph(monkeypatch, tmp_path)
    born = _born_1885_wife(graph)
    variant_table = load_variant_table()

    assert graph.resolve_identity_suffix(
        "Marta", "Kessler", variant_table, "1885", None,
    ) == "1885"
    # A mention stating the row-foreign 1900 stays on the dataless wife 1 --
    # hence the guard, not a third identity, is what handles it.
    assert graph.resolve_identity_suffix(
        "Marta", "Kessler", variant_table, "1900", None,
    ) is None
    assert _dataless_wife(graph).id != born.id


def test_family_consistency_does_not_collapse_the_same_named_pair(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    _guard1_graph(monkeypatch, tmp_path)

    merge_lines = _ledger_lines(caplog, "reason=duplicate-identity")
    assert merge_lines == [], merge_lines


# ---------------------------------------------------------------------------
# Guard 2 -- the surname-harvest filter
# ---------------------------------------------------------------------------


def test_surname_harvest_guard_withholds_the_page_neighbour_spelling(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    graph, session = _harvest_graph(monkeypatch, tmp_path)

    assert session.cache_hit_count == 1 and session.request_count == 0

    anna = _people_named(graph, "Anna", "Keller")[0]
    # Own-cell "Keller" and the recorded-marriage partner's "Brenner" stay;
    # the neighbour row's "verh. Steinke" is withheld.
    assert anna.surnames == {"Keller", "Brenner"}

    notes = [note for note in anna.notes if "harvested from page neighbours" in note]
    assert len(notes) == 1, anna.notes
    assert "1 surname spelling(s)" in notes[0]
    assert "Steinke" not in notes[0] and "Keller" not in notes[0]

    lines = _ledger_lines(caplog, "[surname-harvest]")
    assert len(lines) == 1, lines
    assert "action=withhold" in lines[0]
    assert "removed=1" in lines[0]
    assert "Steinke" not in lines[0] and "Keller" not in lines[0]


# ---------------------------------------------------------------------------
# The replayed graph exports a validator-clean GEDCOM
# ---------------------------------------------------------------------------


def test_replayed_graph_exports_a_validator_clean_gedcom(monkeypatch, tmp_path):
    graph, _session = _guard1_graph(monkeypatch, tmp_path)
    variant_table = load_variant_table()
    root = graph.get_or_create_person("Otto", "Brenner", variant_table, 0)

    path = tmp_path / "m063_replay.ged"
    write_gedcom(
        graph,
        path,
        min_confidence_for_structural_fam=0.5,
        root_id=root.id,
    )

    report = validate_gedcom(path)
    assert report["ok"] is True
    assert report["errors"] == []  # 0 errors, 0 dangling refs, 0 duplicate _SID
    counts = report["counts"]
    assert counts["indi"] > 0
    assert counts["unique_sid"] == counts["indi"]


# ---------------------------------------------------------------------------
# Miss policies -- abort fails loudly, empty404 completes DEGRADED
# ---------------------------------------------------------------------------


def test_abort_policy_fails_loudly_when_the_foreign_document_is_uncached(monkeypatch, tmp_path):
    with pytest.raises(CacheMissError) as excinfo:
        _run_replay(
            monkeypatch,
            tmp_path,
            given="Otto",
            surname="Brenner",
            hits=_OTTO_HITS,
            documents={_DOC_A_URL: _DOC_A},  # document B never fetched live
            on_miss="abort",
        )
    assert "cache miss" in str(excinfo.value)
    assert "no live request was issued" in str(excinfo.value)


def test_empty404_replay_completes_degraded_and_reports_the_miss(monkeypatch, tmp_path, capsys):
    """The runner survives an uncached document under ``--on-miss empty404``:
    the export completes, the miss is counted, and the printed report carries
    the hit/miss/live-request counts that make the degradation explicit."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    config = _config(tmp_path, "Otto", "Brenner")
    config.cache_dir.mkdir(parents=True, exist_ok=True)
    probe = _reexport._CacheOnlyReplaySession(config, logging.getLogger("probe"))
    _warm_cache(config, {_DOC_A_URL: _DOC_A}, probe)  # document B deliberately absent

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, hit_given, hit_surname, logger, village_filter,
        max_hits, state=None,
    ):
        if (hit_given, hit_surname) == ("Otto", "Brenner"):
            return [
                SearchHit(document_url=url, snippet=_SNIPPET)
                for url in (_DOC_A_URL, _DOC_B_URL)
            ]
        return []

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(
        crawl, "extract_relatives", _fake_extract_factory(crawl.extract_relatives),
    )

    with contextlib.redirect_stdout(io.StringIO()) as captured:
        rc = _reexport.main(
            [
                "--given", "Otto", "--surname", "Brenner",
                "--contact", "test@example.invalid",
                "--output-dir", str(tmp_path / "out"),
                "--cache-dir", str(tmp_path / "cache"),
                "--on-miss", "empty404",
                "--max-requests", "50",
                "--max-docs-per-person", "10",
                "--max-tree-search-depth", "1",
                "--max-generations", "2",
            ]
        )

    output = captured.getvalue()
    assert rc == 0  # the degraded replay completes
    assert "cache_hits=1 cache_misses=1 live_requests=0" in output
    assert "MISS GET " + _DOC_B_URL in output
    assert "live-request lines=0" in output
    assert "Wrote GEDCOM" in output  # the export still landed
