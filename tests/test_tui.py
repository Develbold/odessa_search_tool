"""The live status display: what it publishes and how it renders.

``render`` is a pure function over a CrawlState, so everything about
what the operator actually sees is tested here without a terminal, a
``rich`` install, or a running crawl.
"""

from __future__ import annotations

import logging
import sys
from collections import deque

import pytest

from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.http_client import PoliteSession
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.tui import CrawlState, Phase, TuiHandler, TuiUnavailable, render, tui_display

VARIANTS = load_variant_table()


def _evidence() -> Evidence:
    return Evidence(document_url="https://example.invalid/a.txt", search_name="",
                    category="", snippet_text="e", pattern_name="p")


def _session(max_requests: int = 100) -> PoliteSession:
    config = CrawlConfig(
        given_name="Lydia", surname="Steinmark",
        max_requests=max_requests, contact="test@example.invalid",
    )
    return PoliteSession(config, logging.getLogger("test_tui"))


def _state(**overrides) -> CrawlState:
    """A crawl caught mid-run: Lydia at the root with one linked
    daughter, plus an unrelated same-named person with no edge back."""
    graph = PersonGraph()
    root = graph.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    daughter = graph.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 1)
    graph.add_relationship(Relationship("parent-child", root.id, daughter.id, 0.8, _evidence()))
    graph.get_or_create_person("Otto", "Weber", VARIANTS, 1)  # never linked back
    graph.set_generation_root(root.id)

    state = CrawlState(
        root_name=root.display_name(),
        max_tree_search_depth=5,
        max_generations=5,
        variant_table=VARIANTS,
        session=_session(),
        graph=graph,
        root_id=root.id,
        queue=deque([("Johannes", "Steinmark", 3), ("Rosina", "Ehrenhold", 4)]),
        visited={("lydia", "steinmark")},
        current=("Magdalena", "Steinmark", 3),
    )
    for name, value in overrides.items():
        setattr(state, name, value)
    return state


# -- what the crawl publishes ------------------------------------------


def test_upcoming_skips_people_already_searched():
    # The queue is only filtered on pop (crawl.py checks visited_identities
    # after popleft), so an already-searched person sits in it and is
    # discarded the moment they come up. Showing them would promise a
    # search that never happens.
    state = _state(
        queue=deque([("Lydia", "Steinmark", 1), ("Johannes", "Steinmark", 3)]),
        visited={("lydia", "steinmark")},
    )
    assert state.upcoming() == [("Johannes", "Steinmark", 3)]


def test_upcoming_skips_duplicate_queue_entries():
    state = _state(
        queue=deque([("Johannes", "Steinmark", 3), ("Johannes", "Steinmark", 4)]),
        visited=set(),
    )
    assert state.upcoming() == [("Johannes", "Steinmark", 3)]


def test_upcoming_resolves_names_through_the_variant_table():
    # "Magdalene" and "Magdalena" are one person to the crawl, so a queued
    # "Magdalene" after "Magdalena" was searched Mueller be skipped on pop.
    state = _state(
        queue=deque([("Magdalene", "Steinmark", 2)]),
        visited={("magdalena", "steinmark")},
    )
    assert state.upcoming() == []


def test_upcoming_returns_at_most_the_requested_count():
    state = _state(
        queue=deque([(f"Person{i}", "Steinmark", 3) for i in range(20)]),
        visited=set(),
    )
    assert len(state.upcoming(5)) == 5


def test_queue_by_depth_counts_only_people_still_to_be_searched():
    state = _state(
        queue=deque([
            ("Lydia", "Steinmark", 1),      # already searched
            ("Johannes", "Steinmark", 3),
            ("Rosina", "Ehrenhold", 4),
            ("Gottlieb", "Winteraue", 4),
        ]),
        visited={("lydia", "steinmark")},
    )
    assert state.queue_by_depth() == [(3, 1), (4, 2)]
    assert state.pending_count() == 3


def test_counts_separate_relatives_from_everyone_found():
    # The gap is the same-named strangers: people a search turned up under
    # a matching name that no document ever linked back to the subject.
    found, relatives = _state().counts()
    assert (found, relatives) == (3, 2)


# -- rendering ---------------------------------------------------------


def test_render_shows_the_current_person_and_depth():
    out = render(_state())
    assert "Magdalena Steinmark" in out
    assert "depth 3 / 5" in out


def test_render_shows_the_request_budget_and_cache_hits():
    session = _session()
    session.request_count = 68
    session.cache_hit_count = 142
    out = render(_state(session=session))
    assert "68 / 100" in out
    assert "142" in out


def test_render_marks_a_run_that_has_gone_over_budget():
    # crawl.py sets allow_over_budget to finish the person in flight, so
    # the count legitimately passes the budget -- that has to read as
    # intended rather than as a broken gauge.
    session = _session()
    session.request_count = 104
    session.allow_over_budget = True
    out = render(_state(session=session))
    assert "104 / 100" in out
    assert "over budget" in out


def test_render_shows_found_and_relative_counts():
    out = render(_state())
    assert "3 people" in out
    assert "2 relatives of Lydia Steinmark" in out


def test_render_shows_the_search_phase_with_a_bar():
    out = render(_state(phase=Phase("searching", 7, 16, "Bessarabian Collection")))
    assert "searching" in out
    assert "7/16" in out
    assert "Bessarabian Collection" in out
    assert "#" in out and "-" in out


def test_render_bar_fills_in_proportion():
    half = render(_state(phase=Phase("searching", 8, 16)))
    full = render(_state(phase=Phase("searching", 16, 16)))
    assert half.count("#") < full.count("#")
    assert "-" not in _bar_line(full)


def _bar_line(rendered: str) -> str:
    return next(line for line in rendered.splitlines() if "[" in line and "]" in line)


def test_render_shows_the_pending_queue_by_depth():
    out = render(_state(
        queue=deque([("Johannes", "Steinmark", 3), ("Rosina", "Ehrenhold", 4)]),
        visited=set(),
    ))
    assert "2 waiting" in out
    assert "1 at depth 3" in out
    assert "1 at depth 4" in out


def test_render_names_the_next_people_in_the_queue():
    out = render(_state())
    assert "Johannes Steinmark" in out
    assert "Rosina Ehrenhold" in out


def test_render_handles_an_empty_queue():
    out = render(_state(queue=deque(), visited=set()))
    assert "empty" in out


def test_render_before_the_crawl_has_started():
    # cli.py builds the state and starts the display before run_crawl has
    # filled anything in; a first paint must not blow up.
    out = render(CrawlState())
    assert "starting up" in out


def test_render_never_exceeds_the_given_width():
    state = _state(current=("Maximiliana-Wilhelmina" * 6, "Steinmark-Ehrenhold" * 6, 3))
    state.log_lines.append("x" * 400)
    for line in render(state, width=60).splitlines():
        assert len(line) <= 60


def test_render_shows_the_most_recent_log_lines():
    state = _state()
    for i in range(20):
        state.log_lines.append(f"line {i}")
    out = render(state)
    assert "line 19" in out
    assert "line 0" not in out


# -- the logging bridge ------------------------------------------------


def test_tui_handler_captures_formatted_log_lines():
    state = CrawlState()
    handler = TuiHandler(state)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger = logging.getLogger("test_tui_handler_captures")
    logger.handlers.clear()
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.warning("budget reached")
    assert list(state.log_lines) == ["WARNING budget reached"]


def test_tui_handler_keeps_only_the_most_recent_lines():
    state = CrawlState()
    handler = TuiHandler(state)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("test_tui_handler_trims")
    logger.handlers.clear()
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    for i in range(50):
        logger.info("line %d", i)
    assert len(state.log_lines) == state.log_lines.maxlen
    assert list(state.log_lines)[-1] == "line 49"


def test_tui_handler_redraws_on_every_record():
    painted: list[int] = []
    state = CrawlState()
    handler = TuiHandler(state, on_record=lambda: painted.append(1))
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("test_tui_handler_redraws")
    logger.handlers.clear()
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.info("one")
    logger.info("two")
    assert len(painted) == 2


# -- refusing to run half-configured -----------------------------------


# -- queue_by_tier and tier line ------------------------------------------


def test_queue_by_tier_returns_empty_for_plain_deque():
    """Plain deque (pre-SearchQueue) must not raise; fallback is empty list."""
    state = _state()  # queue is a plain deque
    assert state.queue_by_tier() == []


def test_queue_by_tier_returns_empty_when_queue_is_none():
    state = _state(queue=None)
    assert state.queue_by_tier() == []


def test_queue_by_tier_classifies_pending_entries():
    from odessa_tool.models import Relationship
    from odessa_tool.search_order import SearchQueue

    graph = PersonGraph()
    root = graph.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    parent = graph.get_or_create_person("Johann", "Steinmark", VARIANTS, 0)
    graph.add_relationship(Relationship("parent-child", parent.id, root.id, 0.9, _evidence()))
    graph.set_generation_root(root.id)

    # Build name->id map using the known person objects (given_names is a set).
    name_map = {("Lydia", "Steinmark"): root.id, ("Johann", "Steinmark"): parent.id}

    def resolve(g: str, s: str) -> str | None:
        return name_map.get((g, s))

    sq = SearchQueue(graph, strategy="direct-first", resolve=resolve)
    sq.append(("Johann", "Steinmark", 1))   # ancestor
    sq.append(("Unknown", "Person", 2))     # unconnected

    state = CrawlState(
        graph=graph,
        root_id=root.id,
        queue=sq,
        visited=set(),
        variant_table=VARIANTS,
    )

    by_tier = state.queue_by_tier()
    assert ("ancestor", 1) in by_tier
    assert ("unconnected", 1) in by_tier
    # ancestor comes before unconnected (TIER_ORDER: self/ancestor/descendant/collateral/unconnected)
    tiers = [t for t, _ in by_tier]
    assert tiers.index("ancestor") < tiers.index("unconnected")


def test_render_shows_per_tier_breakdown_when_search_queue_used():
    from odessa_tool.models import Relationship
    from odessa_tool.search_order import SearchQueue

    graph = PersonGraph()
    root = graph.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    parent = graph.get_or_create_person("Johann", "Steinmark", VARIANTS, 0)
    graph.add_relationship(Relationship("parent-child", parent.id, root.id, 0.9, _evidence()))
    graph.set_generation_root(root.id)

    name_map = {("Lydia", "Steinmark"): root.id, ("Johann", "Steinmark"): parent.id}

    sq = SearchQueue(graph, strategy="direct-first", resolve=lambda g, s: name_map.get((g, s)))
    sq.append(("Johann", "Steinmark", 1))

    state = CrawlState(
        root_name="Lydia Steinmark",
        max_tree_search_depth=5,
        max_generations=5,
        variant_table=VARIANTS,
        graph=graph,
        root_id=root.id,
        queue=sq,
        visited=set(),
    )

    out = render(state)
    assert "ancestor" in out
    assert "waiting" in out


def test_render_queue_with_plain_deque_still_shows_depth_line():
    """Existing depth breakdown must still appear when queue is a plain deque."""
    out = render(_state(
        queue=deque([("Johannes", "Steinmark", 3), ("Rosina", "Ehrenhold", 4)]),
        visited=set(),
    ))
    assert "2 waiting" in out
    assert "1 at depth 3" in out
    assert "1 at depth 4" in out


# -- refusing to run half-configured -----------------------------------


def test_tui_display_refuses_to_start_without_rich(monkeypatch):
    # --tui is an explicit request. Degrading to plain logging buries the
    # reason under the crawl's own output and leaves a long run without
    # the display that was asked for -- say so and stop instead.
    monkeypatch.setitem(sys.modules, "rich.console", None)
    with pytest.raises(TuiUnavailable) as raised:
        with tui_display(logging.getLogger("test_tui_no_rich"), CrawlState()):
            pass
    message = str(raised.value)
    assert "rich" in message
    assert "pip install" in message
