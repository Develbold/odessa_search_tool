"""The graph's records always carry the pinned logger name.

``graph_records.logger`` is pinned to the literal ``"odessa_tool.graph"``
because the log consumers filter on that exact name: odessa_mcp attaches its
handlers by name (``odessa_mcp/server.py``) and the caplog-based tests pass
``logger="odessa_tool.graph"``.  After the modules behind ``PersonGraph`` were
split, ``__name__`` inside a mixin module is a SIBLING of that logger
(``odessa_tool.graph_identity_merge``), not the logger itself and not a child
of it, so a consumer filtering on the pinned name would stop seeing those
records.

The two entry points that take an optional logger are the ones at risk,
because their fallback is the only place a module-local name can still reach
a log record.  These tests call each one WITHOUT a logger and assert the name
every emitted record carries.

Names are drawn from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()

_GIVEN = "Karl"
_SURNAME = "Dornbrunn"
_BIRTH = "18 Dec 1910"
_URL = "https://example.invalid/graph_logger_name.txt"

#: The one name every graph record must carry; see ``graph_records.logger``.
GRAPH_LOGGER_NAME = "odessa_tool.graph"


def _evidence() -> Evidence:
    return Evidence(
        document_url=_URL,
        search_name="",
        category="",
        snippet_text="synthetic row",
        pattern_name="synthetic",
    )


def _duplicate_pair() -> tuple[PersonGraph, str, str]:
    """Two same-named identities stating one birth date, which the duplicate
    merge collapses -- the shape that makes the merge log a record."""
    graph = PersonGraph()
    first = graph.get_or_create_person(
        _GIVEN, _SURNAME, _VARIANTS, 0, identity_suffix="1910",
    )
    graph.merge_person_attrs(first.id, birth_year=_BIRTH)
    second = graph.get_or_create_person(
        _GIVEN, _SURNAME, _VARIANTS, 0, identity_suffix="statement-second",
    )
    graph.merge_person_attrs(second.id, birth_year=_BIRTH)
    return graph, first.id, second.id


def _record_logger_names(caplog) -> set[str]:
    """The distinct logger names of the records captured, ignoring any the
    test harness itself emits."""
    return {
        record.name
        for record in caplog.records
        if record.name.startswith("odessa_tool.")
    }


def test_reconcile_without_a_logger_logs_under_the_pinned_name(caplog):
    graph, _first_id, _second_id = _duplicate_pair()

    with caplog.at_level(logging.DEBUG):
        changes = graph.reconcile_family_consistency(_VARIANTS)

    # The scenario has to actually log, or the assertion below is vacuous.
    assert [change for change in changes if change.reason == "duplicate-identity"]
    assert _record_logger_names(caplog) == {GRAPH_LOGGER_NAME}


def test_merge_duplicate_identities_for_without_a_logger_uses_the_pinned_name(caplog):
    graph, first_id, second_id = _duplicate_pair()

    with caplog.at_level(logging.DEBUG):
        changes = graph.merge_duplicate_identities_for(
            _VARIANTS, [first_id, second_id],
        )

    assert [change for change in changes if change.reason == "duplicate-identity"]
    assert _record_logger_names(caplog) == {GRAPH_LOGGER_NAME}


def test_a_caller_supplied_logger_is_still_honoured(caplog):
    """The fallback must not override a logger the caller passes."""
    graph, _first_id, _second_id = _duplicate_pair()
    caller_log = logging.getLogger("odessa_tool.graph.test_caller")

    with caplog.at_level(logging.DEBUG):
        graph.reconcile_family_consistency(_VARIANTS, caller_log)

    assert _record_logger_names(caplog) == {"odessa_tool.graph.test_caller"}
