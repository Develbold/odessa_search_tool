"""Offline crawl battery for D076/D090 recall seeding: run_crawl reads the
verdicts sidecar belonging to ITS OWN export base -- the sibling of
``<base>_review.json`` in --output-dir -- and seeds every live, full-named,
person-kind missing-person recall as a terminal direct search subject at the
max tree-search depth, searched by name exactly like the root. Without a
matching sidecar (or with only cleared / fact-kind / one-part recalls) the
behavior is byte-identical: zero seeds, zero log noise.

Every sidecar is written through the REAL VerdictStore API into tmp_path --
no test reads a gitignored output directory (INV-05: all names are
SYNTHETIC_POOL names)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import RequestBudgetExceeded
from odessa_tool.models import SearchHit
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index

_LOG = logging.getLogger("test_crawl_recall_seeding")

_ROOT = ("Otto", "Weber")
_SEED_A = ("Anna", "Ahrensfeld")
_SEED_B = ("Friedrich", "Kessler")

_SEED_B_DOC_URL = "https://example.invalid/seed_friedrich_kessler"
# A family sheet where _SEED_B is the searched subject (husband), with a
# spouse and a child.  Used to prove the terminal-seed contract: the seed
# is searched, but its relatives are recorded and never queued.
_SEED_B_DOC_TEXT = (
    "husband:   Kessler         Friedrich        1 Jan 1900 Arzis\n"
    "wife:      Weber           Anna             2 Feb 1900 Arzis     m. 1920\n"
    "children:                  Karl             3 Mar 1925 Arzis\n"
)


def _config(tmp_path, given: str = _ROOT[0], surname: str = _ROOT[1]) -> CrawlConfig:
    return CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path,
        fetch_full_documents=False,
        # Orthogonal eligibility axis: these tests pin recall-seed seeding,
        # and a review recall is by definition often not yet recorded -- the
        # blood-affinal gate's admission case 3 refuses and retains exactly
        # those. Run the documented field rollback so the seed semantics are
        # tested in their pre-gate form.
        blood_eligibility_gate=False,
    )


def _sidecar(config: CrawlConfig):
    """The sidecar this run would consume: sibling-of-the-own-review-index."""
    return store_path_for_index(config.output_dir / f"{config.export_base_name}_review.json")


def _stub_transport(monkeypatch, search_calls):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        search_calls.append((g, s))
        return []

    def fake_fetch_document(session, url, logger):
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)


def _run(monkeypatch, tmp_path, search_calls, config=None):
    config = config if config is not None else _config(tmp_path)
    _stub_transport(monkeypatch, search_calls)
    return crawl.run_crawl(config, _LOG)


def _person_by_name(graph, name: tuple[str, str]):
    return next(
        (p for p in graph.people() if (p.primary_given, p.primary_surname) == name),
        None,
    )


# ---------------------------------------------------------------------------
# Zero-change pin: no sidecar, nothing happens
# ---------------------------------------------------------------------------


def test_no_sidecar_only_root_searched_and_no_seeding_log(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    assert not _sidecar(config).exists()
    search_calls: list[tuple[str, str]] = []
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run(monkeypatch, tmp_path, search_calls, config)

    assert search_calls == [_ROOT]
    assert len(list(graph.people())) == 1
    assert [(p.primary_given, p.primary_surname) for p in graph.people()] == [_ROOT]
    assert not any("Recall seeding:" in r.getMessage() for r in caplog.records)
    assert not any("Skipping recall" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# The seeding itself: live full-named person recalls
# ---------------------------------------------------------------------------


def test_live_recalls_seeded_root_first_with_provenance_note(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    store = VerdictStore(_sidecar(config))
    rec_a = store.record_recall_person(
        given=_SEED_A[0], surname=_SEED_A[1], comment="reviewer knows this person is missing"
    )
    rec_b = store.record_recall_person(given=_SEED_B[0], surname=_SEED_B[1])
    search_calls: list[tuple[str, str]] = []
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run(monkeypatch, tmp_path, search_calls, config)

    # Root first, then both seeds in sidecar order, each searched by name
    # as a terminal direct subject at the max tree-search depth.
    assert search_calls == [_ROOT, _SEED_A, _SEED_B]

    seed_a = _person_by_name(graph, _SEED_A)
    seed_b = _person_by_name(graph, _SEED_B)
    assert seed_a is not None and seed_b is not None
    assert (
        seed_a.depth_discovered == config.max_tree_search_depth
        and seed_b.depth_discovered == config.max_tree_search_depth
    )

    expected_note_a = (
        "Directly searched: a live review missing-person recall "
        f"({rec_a['fact_id']}) in this run's output directory named this person."
    )
    expected_note_b = (
        "Directly searched: a live review missing-person recall "
        f"({rec_b['fact_id']}) in this run's output directory named this person."
    )
    assert seed_a.notes == [expected_note_a]
    assert seed_b.notes == [expected_note_b]
    # INV-05: the recall comment is review metadata, never in the note.
    assert "reviewer knows this person is missing" not in seed_a.notes
    # The root carries no seeded note.
    root = _person_by_name(graph, _ROOT)
    assert root.notes == []

    # Exactly one INFO summary: counts and sidecar path. The recalled
    # people's names appear only in their ordinary per-subject search
    # logs, never in the summary (the root's name necessarily rides the
    # sidecar path itself -- the run's export base).
    summaries = [r.getMessage() for r in caplog.records if "Recall seeding:" in r.getMessage()]
    assert len(summaries) == 1
    msg = summaries[0]
    assert str(config.output_dir / "Weber_Otto_review_verdicts.jsonl") in msg
    assert "2 live recall(s)" in msg
    assert "2 seeded search subject(s)" in msg
    assert "0 fact-kind skipped" in msg
    assert "0 partial-name skipped" in msg
    assert "Anna" not in msg and "Friedrich" not in msg


def test_live_recalls_are_seeded_at_max_depth_and_do_not_expand(tmp_path, monkeypatch):
    """D090: a seed is a terminal direct subject at the max tree-search
    depth.  Its own search runs, but its relatives are recorded at depth+1
    and never pass the enqueue gate -- both the parent-child-fact gate and
    the relatives loop stay behind the depth bound.

    M078/S02: the seed's document is fetched as full text here -- the
    snippet relationship gate deliberately mints no edge from snippet
    text, and this test pins the depth/enqueue behaviour, not snippet
    extraction."""
    config = _config(tmp_path)
    config.fetch_full_documents = True
    VerdictStore(_sidecar(config)).record_recall_person(given=_SEED_B[0], surname=_SEED_B[1])
    search_calls: list[tuple[str, str]] = []

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        search_calls.append((g, s))
        if (g, s) == _SEED_B:
            return [SearchHit(document_url=_SEED_B_DOC_URL, snippet=_SEED_B_DOC_TEXT)]
        return []

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(
        crawl, "fetch_document",
        lambda session, url, logger: _SEED_B_DOC_TEXT if url == _SEED_B_DOC_URL else "",
    )
    graph = crawl.run_crawl(config, _LOG)

    # Root and the seed itself are searched; the seed's spouse and child are
    # recorded but never enqueued (depth+1 > max_tree_search_depth).
    assert search_calls == [_ROOT, _SEED_B]
    seed = _person_by_name(graph, _SEED_B)
    assert seed is not None
    assert seed.depth_discovered == config.max_tree_search_depth

    spouse = _person_by_name(graph, ("Anna", "Weber"))
    child = _person_by_name(graph, ("Karl", "Kessler"))
    assert spouse is not None and child is not None

    marriage = next(
        (r for r in graph.relationships() if r.type == "spouse"
         and {r.person_a, r.person_b} == {seed.id, spouse.id}),
        None,
    )
    assert marriage is not None, "spouse recorded from the seed's document"
    parent_child_edge = next(
        (r for r in graph.relationships() if r.type == "parent-child"
         and r.person_b == child.id and r.person_a in (seed.id, spouse.id)),
        None,
    )
    assert parent_child_edge is not None, "child recorded from the seed's document"


def test_terminal_seed_at_depth_bound_zero_records_relatives_but_does_not_expand(
    tmp_path, monkeypatch,
):
    """The bound-0 case: even when --max-tree-search-depth is 0 the seed
    is searched at depth 0 (== the bound), and its relatives are recorded
    at depth 1 without being queued -- identical to a normal bound-0 run.

    M078/S02: full-text fetch, for the same reason as the max-depth case
    above -- snippet text contributes no relationship edge."""
    config = _config(tmp_path)
    config.max_tree_search_depth = 0
    config.fetch_full_documents = True
    VerdictStore(_sidecar(config)).record_recall_person(given=_SEED_B[0], surname=_SEED_B[1])
    search_calls: list[tuple[str, str]] = []

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        search_calls.append((g, s))
        if (g, s) == _SEED_B:
            return [SearchHit(document_url=_SEED_B_DOC_URL, snippet=_SEED_B_DOC_TEXT)]
        return []

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(
        crawl, "fetch_document",
        lambda session, url, logger: _SEED_B_DOC_TEXT if url == _SEED_B_DOC_URL else "",
    )
    graph = crawl.run_crawl(config, _LOG)

    assert search_calls == [_ROOT, _SEED_B]
    seed = _person_by_name(graph, _SEED_B)
    assert seed is not None
    assert seed.depth_discovered == 0 == config.max_tree_search_depth
    # Relatives were recorded, not queued.
    assert _person_by_name(graph, ("Anna", "Weber")) is not None
    assert _person_by_name(graph, ("Karl", "Kessler")) is not None
    assert len(list(graph.relationships())) >= 1


# ---------------------------------------------------------------------------
# Read-only consumer pin
# ---------------------------------------------------------------------------


def test_sidecar_file_is_byte_identical_after_the_run(tmp_path, monkeypatch):
    config = _config(tmp_path)
    store = VerdictStore(_sidecar(config))
    store.record_recall_person(given=_SEED_A[0], surname=_SEED_A[1])
    store.record_recall_person(given=_SEED_B[0], surname=_SEED_B[1])
    before = _sidecar(config).read_bytes()

    graph = _run(monkeypatch, tmp_path, [])

    assert _sidecar(config).read_bytes() == before
    # ...and the run still consumed it as search subjects.
    assert _person_by_name(graph, _SEED_A) is not None
    assert _person_by_name(graph, _SEED_B) is not None


# ---------------------------------------------------------------------------
# Skips: cleared, fact-kind, partial-name
# ---------------------------------------------------------------------------


def test_cleared_recall_is_not_seeded(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    store = VerdictStore(_sidecar(config))
    rec = store.record_recall_person(given=_SEED_A[0], surname=_SEED_A[1])
    store.clear(
        fact_id=rec["fact_id"], person_id=rec["person_id"], fact_kind=rec["fact_kind"]
    )
    search_calls: list[tuple[str, str]] = []
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run(monkeypatch, tmp_path, search_calls, config)

    assert search_calls == [_ROOT]
    assert _person_by_name(graph, _SEED_A) is None
    # Nothing live -> no seeding summary either.
    assert not any("Recall seeding:" in r.getMessage() for r in caplog.records)


def test_fact_kind_recall_is_not_seeded_but_counted(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    VerdictStore(_sidecar(config)).record_recall_fact(
        person_id="person-fixture-1", field="birth_year", value="1901"
    )
    search_calls: list[tuple[str, str]] = []
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run(monkeypatch, tmp_path, search_calls, config)

    assert search_calls == [_ROOT]
    assert len(list(graph.people())) == 1
    summaries = [r.getMessage() for r in caplog.records if "Recall seeding:" in r.getMessage()]
    assert len(summaries) == 1
    assert "1 live recall(s)" in summaries[0]
    assert "0 seeded search subject(s)" in summaries[0]
    assert "1 fact-kind skipped" in summaries[0]


def test_partial_name_recalls_skipped_one_log_line_each(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    store = VerdictStore(_sidecar(config))
    # The real store API accepts a one-part name (at least one part
    # required); whitespace-padded parts stay fileable, too.
    r_given_only = store.record_recall_person(given=_SEED_A[0], surname="")
    r_surname_only = store.record_recall_person(given="", surname=_SEED_B[1])
    r_whitespace = store.record_recall_person(given="   ", surname="")
    # Whitespace *padding* around a full name is NOT a partial: it seeds.
    record_padded = store.record_recall_person(given=f" {_SEED_B[0]} ", surname=f" {_SEED_B[1]} ")
    search_calls: list[tuple[str, str]] = []
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = _run(monkeypatch, tmp_path, search_calls, config)

    # Only the padded full-named recall was seeded and searched.
    assert search_calls == [_ROOT, _SEED_B]
    assert _person_by_name(graph, _SEED_B) is not None

    # One INFO skip line per partial recall, naming its fact_id.
    skips = [
        r.getMessage() for r in caplog.records
        if r.getMessage().startswith("Skipping recall ") and "partial name" in r.getMessage()
    ]
    assert len(skips) == 3
    for rec in (r_given_only, r_surname_only, r_whitespace):
        assert sum(rec["fact_id"] in m for m in skips) == 1, rec["fact_id"]

    # The padded recall's note names ITS fact_id (whitespace was stripped
    # away, the identity still matched).
    seed = _person_by_name(graph, _SEED_B)
    assert any(record_padded["fact_id"] in n for n in seed.notes)

    # Summary: 4 live, 1 seeded, 0 fact-kind, 3 partial-name skipped.
    summaries = [r.getMessage() for r in caplog.records if "Recall seeding:" in r.getMessage()]
    assert len(summaries) == 1
    msg = summaries[0]
    assert "4 live recall(s)" in msg and "1 seeded search subject(s)" in msg
    assert "0 fact-kind skipped" in msg and "3 partial-name skipped" in msg


# ---------------------------------------------------------------------------
# Dedup and root exclusion
# ---------------------------------------------------------------------------


def test_duplicate_identity_recalls_are_one_search_first_filed_wins(
    tmp_path, monkeypatch, caplog
):
    config = _config(tmp_path)
    store = VerdictStore(_sidecar(config))
    rec_first = store.record_recall_person(
        given=_SEED_A[0], surname=_SEED_A[1],
        relation="sibling", anchor_person_id="person-anchor-1",
    )
    rec_second = store.record_recall_person(
        given=_SEED_A[0], surname=_SEED_A[1],
        relation="child", anchor_person_id="person-anchor-2",
    )
    assert rec_first["fact_id"] != rec_second["fact_id"]

    search_calls: list[tuple[str, str]] = []

    def recording_search(session, form_config, g, s, log, village_filter, max_hits, state=None):
        search_calls.append((g, s))
        return []

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(crawl, "search_all_categories", recording_search)
    monkeypatch.setattr(crawl, "fetch_document", lambda session, url, logger: "")
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    # Two recalls for the same canonical name are one by-name search
    # (INV-02 same-key semantics); the root is searched exactly once --
    # a recall naming the root never becomes a second root search.
    assert search_calls.count(_SEED_A) == 1
    assert search_calls.count(_ROOT) == 1
    assert search_calls[0] == _ROOT
    summary = next(r.getMessage() for r in caplog.records if "Recall seeding:" in r.getMessage())
    assert "2 live recall(s)" in summary
    assert "1 seeded search subject(s)" in summary

    # First-filed recall wins the provenance note.
    seed = _person_by_name(graph, _SEED_A)
    assert any(rec_first["fact_id"] in n for n in seed.notes)
    assert not any(rec_second["fact_id"] in n for n in seed.notes)


# ---------------------------------------------------------------------------
# Base scoping pin
# ---------------------------------------------------------------------------


def test_different_base_sidecar_in_same_dir_is_not_consumed(tmp_path, monkeypatch):
    """Root Otto Weber's run must not read another root's sidecar that
    happens to live in the same output dir."""
    config = _config(tmp_path)
    other_index = tmp_path / "Steinmark_Hans_review.json"
    other_store = VerdictStore(store_path_for_index(other_index))
    other_store.record_recall_person(given=_SEED_A[0], surname=_SEED_A[1])
    assert other_index.name != _sidecar(config).name

    search_calls: list[tuple[str, str]] = []
    graph = _run(monkeypatch, tmp_path, search_calls, config)

    assert search_calls == [_ROOT]
    assert _person_by_name(graph, _SEED_A) is None
    assert len(list(graph.people())) == 1


def test_crawl_with_nondefault_root_consumes_its_own_sidecar(tmp_path, monkeypatch):
    """Base scoping by the run's own export base, not fixed names."""
    config = _config(tmp_path, given="Hans", surname="Steinmark")
    VerdictStore(_sidecar(config)).record_recall_person(given=_SEED_A[0], surname=_SEED_A[1])
    search_calls: list[tuple[str, str]] = []
    graph = _run(monkeypatch, tmp_path, search_calls, config)
    assert search_calls == [("Hans", "Steinmark"), _SEED_A]
    assert _person_by_name(graph, _SEED_A) is not None


# ---------------------------------------------------------------------------
# Malformed sidecar content
# ---------------------------------------------------------------------------


def test_malformed_line_skipped_good_recall_still_seeds(tmp_path, monkeypatch, capsys):
    config = _config(tmp_path)
    store = VerdictStore(_sidecar(config))
    rec = store.record_recall_person(given=_SEED_A[0], surname=_SEED_A[1])
    with open(_sidecar(config), "a", encoding="utf-8") as fh:
        fh.write("{not valid json\n")

    search_calls: list[tuple[str, str]] = []
    graph = _run(monkeypatch, tmp_path, search_calls, config)

    # The store's skip discipline: the malformed line is skipped with a
    # stderr warning (line number + path, content never echoed), and the
    # good recall still seeds.
    assert "skipping malformed line 2" in capsys.readouterr().err
    assert search_calls == [_ROOT, _SEED_A]
    seed = _person_by_name(graph, _SEED_A)
    assert any(rec["fact_id"] in n for n in seed.notes)


# ---------------------------------------------------------------------------
# INV-04 interplay: a budget exhausted mid-seed finishes that seed
# ---------------------------------------------------------------------------


def test_budget_exhaustion_finishes_current_seed_and_stops_before_next(
    tmp_path, monkeypatch, caplog
):
    config = _config(tmp_path)
    store = VerdictStore(_sidecar(config))
    rec_a = store.record_recall_person(given=_SEED_A[0], surname=_SEED_A[1])
    rec_b = store.record_recall_person(given=_SEED_B[0], surname=_SEED_B[1])
    search_calls: list[tuple[str, str]] = []

    def fake_search(session, form_config, g, s, log, village_filter, max_hits, state=None):
        search_calls.append((g, s))
        if (g, s) == _SEED_A and not session.allow_over_budget:
            # Simulate the budget having just run out while the first
            # seed's search was starting.
            raise RequestBudgetExceeded("budget exhausted mid-search")
        return []

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", lambda session, url, logger: "")

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)  # must return the graph, not raise

    # The root was searched, then the first seed's own search was
    # finished via the over-budget allowance -- and no later seed was
    # ever started.
    assert search_calls == [_ROOT, _SEED_A, _SEED_A]
    seed_a = _person_by_name(graph, _SEED_A)
    assert seed_a is not None
    assert any(rec_a["fact_id"] in n for n in seed_a.notes)
    assert _person_by_name(graph, _SEED_B) is None
    warnings = [
        r.getMessage() for r in caplog.records
        if "Request budget exhausted" in r.getMessage()
        and "finishing this person's search" in r.getMessage()
    ]
    assert len(warnings) == 1