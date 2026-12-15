"""Crawl seam tests: ``crawl.process_search_hit`` is the per-(subject,
document) engine unit the offline review replay rides (M004/S03 T01).

Three pins:

(a) A queue-less seam call never reads ``config`` -- the config argument
    is an object whose ``__getattr__`` raises, so a future engine change
    that reads config on the no-queue path fails this test loudly
    instead of silently mis-replaying (the replay passes config=None).

(b) Engine equivalence: a direct seam call on a synthetic family-sheet
    text builds exactly the same people/relationships/notes as a
    stubbed-transport run_crawl over the same document -- the offline
    crawl-test convention (monkeypatch crawl.discover_form /
    crawl.search_all_categories / crawl.fetch_document), proving the
    extracted block still serves both callers from one place.

(c) ``queue=None`` performs no BFS growth: only the people and
    relationships the single document's own mentions produce, and
    nothing enqueued for later searching.

All names are SYNTHETIC_POOL names (INV-05). No cli.main is called, so
no "odessa" logger handlers are attached (MEM103) and nothing needs
detaching; the test logger carries a NullHandler so the engine's
rejection warnings stay silent."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_DOC_URL = "https://example.invalid/seam_family.txt"

# One synthetic family sheet with a deliberately implausible grandparent
# row: Gustav (1800) is stated as Karl's (1880) father, an 80y gap above
# the plausible maximum (75y), so the engine must REFUSE that parent-
# child link and leave an INV-03 note on Karl -- exercising the person
# creation, edge recording and note paths the replay has to reproduce.
_SHEET = (
    "husband:   Mueller         Karl             1 Jan 1880 Arzis\n"
    "wife:      Weber           Anna             1 Jan 1884 Arzis\n"
    "children:  Berta                            1 Jan 1905 Arzis\n"
    "children:  Otto                             1 Jan 1907 Arzis\n"
    "father:    Mueller         Gustav           1 Jan 1800 Friedenstal\n"
    "mother:    Dornbrunn       Emma             1 Jan 1845 Tarutino\n"
)

_TEST_LOGGER = logging.getLogger("test_crawl_replay_seam")
_TEST_LOGGER.addHandler(logging.NullHandler())


class _ExplodingConfig:
    """A config stand-in that fails the test the moment any attribute is
    read -- the no-queue seam path must never touch config."""

    def __getattr__(self, name):
        raise AssertionError(f"config.{name} was read on the queue=None seam path")


def _graph_projection(graph: PersonGraph):
    """(people, relationships) in a stable order, compared whole: the
    dataclasses carry every attribute the engine writes (names, vital
    facts, notes, sources, evidence), so dataclass equality is the
    equivalence claim."""
    people = sorted(graph.people(), key=lambda p: p.id)
    rels = sorted(graph.relationships(), key=lambda r: (r.person_a, r.person_b, r.type))
    return people, rels


def _seam_graph(table, config, queue=None, visited_identities=None):
    graph = PersonGraph()
    person = graph.get_or_create_person("Karl", "Mueller", table, 0)
    crawl.process_search_hit(
        graph, person, "Karl", "Mueller", _SHEET, _DOC_URL, 0,
        config, table, _TEST_LOGGER, queue=queue,
        visited_identities=visited_identities,
    )
    return graph


def test_no_queue_seam_call_never_reads_config():
    table = load_variant_table()
    graph = _seam_graph(table, _ExplodingConfig())
    # The document's own people/edges were built with no config read
    # anywhere on the path: the queue=None replay rides exactly this
    # call shape, with config=None.
    assert len(list(graph.people())) == 6
    # 6 parent-child/spouse edges plus the M029 sibling clique edge
    # between the sheet's two children.
    assert len(list(graph.relationships())) == 7


def test_seam_call_matches_stubbed_transport_run_crawl(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Karl", "Mueller"):
            return [SearchHit(document_url=_DOC_URL, snippet=_SHEET)]
        return []

    def fake_fetch_document(session, url, logger):
        return _SHEET if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Karl",
        surname="Mueller",
        max_tree_search_depth=2,
        max_generations=3,
        max_requests=10,
        contact="test@example.invalid",
    )
    engine_graph = crawl.run_crawl(config, _TEST_LOGGER)

    table = load_variant_table()
    seam_graph = _seam_graph(table, config)
    # M093/S02/T05: run_crawl's terminal byproduct recording pass is a
    # post-crawl step, not part of the per-document engine unit. Apply it to
    # the seam graph so the equivalence claim compares like with like: Gustav
    # is recorded from the fetched row, unsearched and outside the ring, so he
    # earns the same single note in both graphs.
    crawl.record_out_of_scope_byproducts(seam_graph, "P1", {"P1"}, _TEST_LOGGER)

    engine_people, engine_rels = _graph_projection(engine_graph)
    seam_people, seam_rels = _graph_projection(seam_graph)
    # Same people (id, names, vital facts, notes, sources -- dataclass
    # equality) and same relationships (incl. evidence): one document,
    # one engine unit, identical graph state.
    assert seam_people == engine_people
    assert seam_rels == engine_rels
    # The INV-03 rejection note the engine produced is on the subject in
    # both -- the note path the replay's warning classification reads.
    karl = seam_graph.get_person("P1")
    assert any(
        "Not linked as parent-child to Gustav Mueller" in note for note in karl.notes
    )


def test_queue_none_performs_no_bfs_growth():
    table = load_variant_table()
    # A permissive config: if the seams' BFS gates ran on this path they
    # would happily enqueue everyone the sheet mentions -- but no queue
    # is passed, so nothing may be enqueued and nothing recursed.
    config = CrawlConfig(
        given_name="Karl",
        surname="Mueller",
        max_tree_search_depth=5,
        max_generations=10,
        max_requests=10,
        contact="test@example.invalid",
    )
    graph = _seam_graph(table, config)

    # Exactly the six people the sheet itself mentions -- nobody else
    # was spawned, and no edges beyond the sheet's own statements.
    names = sorted(p.display_name() for p in graph.people())
    assert names == [
        "Anna Weber",
        "Berta Mueller",
        "Emma Dornbrunn",
        "Gustav Mueller",
        "Karl Mueller",
        "Otto Mueller",
    ]
    rels = sorted(
        (r.type, r.person_a, r.person_b) for r in graph.relationships()
    )
    assert rels == [
        ("parent-child", "P1", "P5"),
        ("parent-child", "P1", "P6"),
        ("parent-child", "P3", "P1"),
        ("parent-child", "P4", "P5"),
        ("parent-child", "P4", "P6"),
        ("sibling", "P5", "P6"),
        ("spouse", "P1", "P4"),
    ]