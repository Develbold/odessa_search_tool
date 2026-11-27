"""Per-run tier histogram (M072/S02).

Before this slice the only record of tier ordering was the per-pop
``[depth N] Searching for <name> (tier: ...)`` log stream: nothing persisted a
per-run metric, so the search-order comparison had to hand-parse console text
that log configuration can drop.  ``crawl.write_tier_histogram`` now writes
``<output_dir>/<export_base_name>_tier_histogram.json`` for every run, from the
graph's own per-person tier classification, and
``scripts/compare_search_order.py`` reads that artefact instead of the log.

The battery below pins four things:

* the classification itself (``tier_histogram`` over a hand-built graph,
  including the zero tiers and the honest ``unconnected`` bucket),
* the artefact's contract (deterministic JSON, fixed key order, name-free
  count blocks with the run log's names confined to the search-order detail,
  parent directory created, payload returned so the caller can log it),
* the crawl wiring (written by default, next to the other post-run artefacts,
  with a one-line INFO summary) and its never-fatal failure contract, and
* the comparison harness reading the persisted metric -- including the
  negative paths (missing, malformed, block-less artefact) that must raise
  rather than print zeros.

Offline only; every graph and document fixture is synthetic (INV-05).
"""

from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "compare_search_order.py"


# ---------------------------------------------------------------------------
# Hand-built graphs: the classification itself
# ---------------------------------------------------------------------------

def _rel(rel_type: str, person_a: str, person_b: str) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a,
        person_b=person_b,
        confidence=0.9,
        evidence=Evidence(
            document_url="https://example.invalid/sheet.txt",
            search_name="test",
            category="",
            snippet_text="",
            pattern_name="test",
        ),
    )


def _family_graph() -> PersonGraph:
    """Root + parent + grandparent + child + sibling + spouse + a stranger.

    Mirrors tests/test_graph_lineage.py's roles so the expected tiers are the
    ones ``lineage()`` already pins: one self, two ancestors, one descendant,
    two collaterals (sibling + spouse), one unconnected person with no edge
    at all.
    """
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Lydia", "Steinmark", table, 0)
    graph.set_generation_root(root.id)

    father = graph.get_or_create_person("Jakob", "Steinmark", table, 1)
    grandfather = graph.get_or_create_person("Michael", "Steinmark", table, 2)
    child = graph.get_or_create_person("Otto", "Tannberg", table, 1)
    sibling = graph.get_or_create_person("Anna", "Steinmark", table, 1)
    spouse = graph.get_or_create_person("Gottlieb", "Tannberg", table, 1)
    stranger = graph.get_or_create_person("Wilhelm", "Ferber", table, 1)

    graph.add_relationship(_rel("parent-child", grandfather.id, father.id))
    graph.add_relationship(_rel("parent-child", father.id, root.id))
    graph.add_relationship(_rel("parent-child", root.id, child.id))
    graph.add_relationship(_rel("sibling", root.id, sibling.id))
    graph.add_relationship(_rel("spouse", root.id, spouse.id))
    assert stranger is not None  # no edge: the honest "unconnected" bucket
    return graph


def test_histogram_counts_every_person_by_lineage_tier():
    histogram = crawl.tier_histogram(_family_graph())

    assert histogram == {
        "self": 1,
        "ancestor": 2,
        "descendant": 1,
        "collateral": 2,
        "unconnected": 1,
    }
    # Every person is counted exactly once, and every canonical tier key is
    # present even when it would be zero (a zero is a measurement).
    assert set(histogram) == set(crawl.TIER_ORDER)
    assert sum(histogram.values()) == 7


def test_zero_tiers_are_present_not_omitted():
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Otto", "Weber", table, 0)
    graph.set_generation_root(root.id)

    histogram = crawl.tier_histogram(graph)

    assert histogram["self"] == 1
    assert histogram["descendant"] == 0
    assert histogram["ancestor"] == 0
    assert histogram["collateral"] == 0
    assert histogram["unconnected"] == 0


def test_unknown_tier_label_is_counted_not_dropped():
    """A future classifier label must not silently vanish from the metric."""
    counts = crawl._tier_counts(["self", "future-tier"])

    assert counts["self"] == 1
    assert counts["future-tier"] == 1
    assert set(crawl.TIER_ORDER).issubset(counts)


def test_empty_graph_is_all_zeros():
    assert crawl.tier_histogram(PersonGraph()) == {tier: 0 for tier in crawl.TIER_ORDER}


# ---------------------------------------------------------------------------
# The artefact's contract
# ---------------------------------------------------------------------------

def _write(tmp_path: Path, **kwargs) -> tuple[dict, Path]:
    payload = crawl.write_tier_histogram(
        _family_graph(),
        tmp_path / "results" / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}",
        strategy=kwargs.pop("strategy", "ancestors-first"),
        search_order=kwargs.pop(
            "search_order",
            [("Otto Weber", "self"), ("Jakob Steinmark", "ancestor")],
        ),
    )
    path = tmp_path / "results" / f"Weber_Otto{crawl.TIER_HISTOGRAM_SUFFIX}"
    return payload, path


def test_writes_json_next_to_the_other_post_run_artefacts(tmp_path):
    payload, path = _write(tmp_path)

    # The parent directory is created (a fresh --output-dir works like an
    # existing one, matching the kinship writers) and the file sits under the
    # run's own export stem in output_dir.
    assert path.is_file()
    assert path.name == "Weber_Otto_tier_histogram.json"
    assert path.parent == tmp_path / "results"

    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk == payload
    assert on_disk["strategy"] == "ancestors-first"
    assert on_disk["searched"] == 2
    assert on_disk["search_order"] == [
        {"name": "Otto Weber", "tier": "self"},
        {"name": "Jakob Steinmark", "tier": "ancestor"},
    ]
    assert on_disk["search_tiers"]["ancestor"] == 1
    assert on_disk["search_tiers"]["descendant"] == 0
    assert on_disk["graph_people"] == 7
    assert on_disk["graph_tiers"]["unconnected"] == 1


def test_fixed_key_order_and_deterministic_bytes(tmp_path):
    _, first = _write(tmp_path / "a")
    _, second = _write(tmp_path / "b")

    assert first.read_bytes() == second.read_bytes()
    keys = list(json.loads(first.read_text(encoding="utf-8")))
    assert keys == [
        "strategy", "searched", "search_order",
        "search_tiers", "graph_people", "graph_tiers",
    ]
    # UTF-8 text with a trailing newline, so the file is diff-friendly.
    assert first.read_bytes().endswith(b"\n")


def test_histogram_blocks_stay_name_free(tmp_path):
    """The metric blocks carry tier labels and counts only; names live in the
    ``search_order`` detail (the same names the run log already printed) and
    the graph blocks never carry any."""
    _, path = _write(tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))

    for block in ("search_tiers", "graph_tiers"):
        assert all(isinstance(count, int) for count in payload[block].values())
        assert set(payload[block]) == set(crawl.TIER_ORDER)
    # No person data in the graph-side blocks, and no edges/ids at all.
    assert set(payload) == {
        "strategy", "searched", "search_order", "search_tiers",
        "graph_people", "graph_tiers",
    }


# ---------------------------------------------------------------------------
# Crawl wiring: written by default, next to the kinship files, never fatal
# ---------------------------------------------------------------------------

_ROOT_DOC_URL = "https://example.invalid/otto_family.txt"
_ROOT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)
_CHILD_DOC_URL = "https://example.invalid/karl_family.txt"
_CHILD_TEXT = (
    "husband:   Weber           Karl             1 Jan 1925 Arzis\n"
    "wife:      Kessler         Lydia            1 Jan 1927 Arzis\n"
    "children:                  Michael          1 Jan 1950 Arzis\n"
)

_LOG = logging.getLogger("test_tier_histogram")


class _Transport:
    def __init__(self) -> None:
        self.searches: list[tuple[str, str]] = []

    def discover_form(self, session, logger):
        return {}

    def search_all_categories(
        self, session, form_config, given, surname, logger,
        village_filter, max_hits, state=None,
    ):
        self.searches.append((given, surname))
        if (given, surname) == ("Otto", "Weber"):
            return [crawl.SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_TEXT)]
        if (given, surname) == ("Karl", "Weber"):
            return [crawl.SearchHit(document_url=_CHILD_DOC_URL, snippet=_CHILD_TEXT)]
        return []

    def fetch_document(self, session, url, logger):
        return {_ROOT_DOC_URL: _ROOT_TEXT, _CHILD_DOC_URL: _CHILD_TEXT}.get(url, "")


def _install(monkeypatch) -> _Transport:
    transport = _Transport()
    monkeypatch.setattr(crawl, "discover_form", transport.discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", transport.search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", transport.fetch_document)
    return transport


def _config(tmp_path: Path, **overrides) -> CrawlConfig:
    return CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path / "results",
        cache_dir=tmp_path / "cache",
        use_cache=False,
        **overrides,
    )


def test_crawl_writes_the_histogram_and_logs_the_counts(tmp_path, monkeypatch, caplog):
    _install(monkeypatch)

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(_config(tmp_path), _LOG)

    path = tmp_path / "results" / "Weber_Otto_tier_histogram.json"
    assert path.is_file(), "run_crawl must persist the per-run tier histogram"

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["strategy"] == "ancestors-first"
    assert payload["graph_people"] == len(list(graph.people()))
    assert sum(payload["graph_tiers"].values()) == payload["graph_people"]
    # The fixture's root is searched first; every discovered relative is then
    # searched by tier (descendants before collaterals).  The whole graph is
    # the root + Karl, Anna, Lydia and Michael.
    assert [tier for _name, tier in
            [(e["name"], e["tier"]) for e in payload["search_order"]]] == [
        "self", "descendant", "descendant", "collateral", "collateral",
    ]
    assert payload["searched"] == 5
    assert payload["search_tiers"]["self"] == 1
    assert payload["search_tiers"]["descendant"] == 2
    assert payload["search_tiers"]["collateral"] == 2
    assert payload["graph_tiers"]["descendant"] == 2  # Karl + Michael
    assert payload["graph_tiers"]["collateral"] == 2  # Anna + Lydia

    messages = [record.getMessage() for record in caplog.records]
    assert any(
        message.startswith("Wrote tier histogram:")
        and str(path) in message
        and "searched 5" in message
        and "self=1" in message
        and "descendant=2" in message
        for message in messages
    ), messages


def test_histogram_sits_next_to_the_kinship_files(tmp_path, monkeypatch):
    _install(monkeypatch)

    crawl.run_crawl(_config(tmp_path), _LOG)

    output_dir = tmp_path / "results"
    names = {path.name for path in output_dir.iterdir()}
    assert "Weber_Otto_tier_histogram.json" in names
    assert {"Weber_Otto_kinship.csv", "Weber_Otto_kinship.dot"} <= names
    # Same directory, same export stem: the metric is a sibling artefact, not
    # a separate reporting tree.
    assert all(
        name.startswith("Weber_Otto") for name in names
    ), sorted(names)


def test_writer_failure_warns_and_never_fails_the_crawl(tmp_path, monkeypatch, caplog):
    _install(monkeypatch)

    def boom(graph, path, *, strategy, search_order):
        raise OSError("deliberate write failure")

    monkeypatch.setattr(crawl, "write_tier_histogram", boom)

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(_config(tmp_path), _LOG)

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
        and "Tier histogram failed" in record.getMessage()
    ]
    assert len(warnings) == 1, warnings
    assert "OSError" in warnings[0]
    assert "deliberate write failure" in warnings[0]

    assert len(list(graph.people())) == 5
    assert not (tmp_path / "results" / "Weber_Otto_tier_histogram.json").exists()


# ---------------------------------------------------------------------------
# The comparison harness reads the persisted metric (no log hand-parsing)
# ---------------------------------------------------------------------------

def _load_script():
    spec = importlib.util.spec_from_file_location("compare_search_order_histogram", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_SYNTHETIC_KWARGS = dict(
    given_name="Otto",
    surname="Brenner",
    max_requests=8,
    max_tree_search_depth=2,
    max_generations=5,
    categories=[],
    contact="compare-script@example.invalid",
)


def test_harness_reads_the_histogram_and_consumes_it(tmp_path):
    mod = _load_script()
    config_kwargs = dict(_SYNTHETIC_KWARGS, output_dir=tmp_path)

    order, _requests = mod._run_strategy(
        "direct-first", config_kwargs, mode="synthetic",
    )

    assert order, "the harness must report the run's searched sequence"
    assert all(isinstance(name, str) and tier in crawl.TIER_ORDER
               for name, tier in order)
    assert order[0] == ("Otto Brenner", "self")
    tiers = [tier for _name, tier in order]
    assert tiers.count("ancestor") >= 1

    # Consumed, not left behind: the second strategy writes the same path, so
    # a leftover file could never be reported for a run that wrote nothing.
    assert not list(tmp_path.glob(f"*{crawl.TIER_HISTOGRAM_SUFFIX}"))


def test_harness_no_longer_hand_parses_log_lines():
    mod = _load_script()

    assert not hasattr(mod, "_SearchLogHandler")
    assert not hasattr(mod, "_parse_search_lines")


def test_harness_raises_when_no_histogram_was_persisted(tmp_path, monkeypatch):
    mod = _load_script()

    def no_write(graph, path, *, strategy, search_order):
        return {}

    monkeypatch.setattr(crawl, "write_tier_histogram", no_write)

    with pytest.raises(mod._HistogramUnavailable) as excinfo:
        mod._run_strategy(
            "direct-first", dict(_SYNTHETIC_KWARGS, output_dir=tmp_path), mode="synthetic",
        )
    assert "no tier histogram was persisted" in str(excinfo.value)


def test_harness_raises_on_a_malformed_histogram(tmp_path, monkeypatch):
    mod = _load_script()

    def write_garbage(graph, path, *, strategy, search_order):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        return {}

    monkeypatch.setattr(crawl, "write_tier_histogram", write_garbage)

    with pytest.raises(mod._HistogramUnavailable) as excinfo:
        mod._run_strategy(
            "direct-first", dict(_SYNTHETIC_KWARGS, output_dir=tmp_path), mode="synthetic",
        )
    assert "cannot read the tier histogram" in str(excinfo.value)
    # The unusable file is removed, so the next run cannot pick it up.
    assert not list(tmp_path.glob(f"*{crawl.TIER_HISTOGRAM_SUFFIX}"))


def test_harness_raises_when_a_block_is_missing(tmp_path, monkeypatch):
    mod = _load_script()

    def write_partial(graph, path, *, strategy, search_order):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"strategy": strategy, "searched": 0, "search_order": []}),
            encoding="utf-8",
        )
        return {}

    monkeypatch.setattr(crawl, "write_tier_histogram", write_partial)

    with pytest.raises(mod._HistogramUnavailable) as excinfo:
        mod._run_strategy(
            "direct-first", dict(_SYNTHETIC_KWARGS, output_dir=tmp_path), mode="synthetic",
        )
    assert "search_tiers" in str(excinfo.value) or "graph_tiers" in str(excinfo.value)


def test_main_reports_the_persisted_metric_and_still_passes(capsys, tmp_path):
    mod = _load_script()

    rc = mod.main(["--mode", "synthetic", "--max-requests", "8"])
    out = capsys.readouterr().out

    assert rc == 0
    assert "Tier counts:" in out
    assert "Ancestors reached:" in out
    assert "metric:" in out and crawl.TIER_HISTOGRAM_SUFFIX in out
    assert "PASS: direct-first reached" in out
