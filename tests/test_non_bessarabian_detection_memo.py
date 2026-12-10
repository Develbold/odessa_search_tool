"""Regression tests for the memoized non-Bessarabian format detectors (M090/S01/T02).

Two detectors that used to run on every call are now memoized on the
document text:

* :func:`odessa_tool.non_bessarabian._detect_registry_core_details` -- the
  registry's own core answer, and
* :func:`odessa_tool.non_bessarabian._detect_with_satellite_parsers` -- the
  core plus the M071 satellite chain.

The wrapper :func:`detect_document_format_details` is deliberately *not*
memoized: it owns the ``_SATELLITE_DETECTION_IN_PROGRESS`` re-entry guard and
is impure.  These tests prove the memoization is both effective (repeated
detection collapses to one miss plus hits) and correct (byte-identical
detection output, guard intact).

Every fixture is synthetic (INV-05): the texts are the committed synthetic
constants from ``tests/test_non_bessarabian_format_registry.py``, never real
personal data.
"""

from __future__ import annotations

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool.non_bessarabian import (
    REFUSAL_AMBIGUOUS_HEADER,
    REFUSAL_CONFLICTING_HEADERS,
    REFUSAL_EMPTY_DOCUMENT,
    REFUSAL_MISSING_ROLES,
    DocumentFormat,
)
from tests.test_non_bessarabian_format_registry import (
    AMBIGUOUS_TEXT,
    CONFLICTING_TEXT,
    MISSING_ROLES_TEXT,
    PROSE_TEXT,
    SPOUSE_TEXT,
)


# ---------------------------------------------------------------------------
# The memos exist, are bounded, and start empty under the autouse fixture
# ---------------------------------------------------------------------------


def test_both_detectors_expose_bounded_cache_info():
    for detector in (
        nb._detect_registry_core_details,
        nb._detect_with_satellite_parsers,
    ):
        info = detector.cache_info()
        assert info.maxsize == 1024
        assert info.currsize == 0
        assert info.hits == 0
        assert info.misses == 0


# ---------------------------------------------------------------------------
# Memoization is effective: repeated detection collapses to one miss + hits
# ---------------------------------------------------------------------------


def test_satellite_chain_collapses_repeated_detection():
    """Two identical detections reach the satellite chain once, then hit it.

    PROSE-shaped text is used deliberately: the satellite chain reaches
    ``detect_psl_layout``, whose nested registry consult exercises the
    re-entry guard *inside* the first call.  The result must still be a single
    chain miss (one distinct document), not one miss per call path.
    """
    first = nb.detect_document_format_details(PROSE_TEXT)
    second = nb.detect_document_format_details(PROSE_TEXT)

    assert first == second
    assert first.format is DocumentFormat.PROSE

    info = nb._detect_with_satellite_parsers.cache_info()
    assert info.misses == 1
    assert info.hits >= 1
    assert info.currsize == 1


def test_registry_core_memo_hits_on_repeat():
    first = nb._detect_registry_core_details(PROSE_TEXT)
    second = nb._detect_registry_core_details(PROSE_TEXT)

    assert first == second
    info = nb._detect_registry_core_details.cache_info()
    assert info.misses == 1
    assert info.hits == 1
    assert info.currsize == 1


def test_cache_clear_resets_both_memos():
    """A cleared memo is a miss again -- the autouse fixture relies on this."""
    text = PROSE_TEXT
    nb.detect_document_format_details(text)
    assert nb._detect_registry_core_details.cache_info().misses == 1
    assert nb._detect_with_satellite_parsers.cache_info().misses == 1

    nb._detect_registry_core_details.cache_clear()
    nb._detect_with_satellite_parsers.cache_clear()

    for detector in (
        nb._detect_registry_core_details,
        nb._detect_with_satellite_parsers,
    ):
        info = detector.cache_info()
        assert (info.hits, info.misses, info.currsize) == (0, 0, 0)

    nb.detect_document_format_details(text)
    assert nb._detect_registry_core_details.cache_info().misses == 1
    assert nb._detect_with_satellite_parsers.cache_info().misses == 1


# ---------------------------------------------------------------------------
# Memoization is correct: the re-entry guard still routes nested calls
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        (SPOUSE_TEXT, DocumentFormat.SPOUSE),
        (PROSE_TEXT, DocumentFormat.PROSE),
    ],
)
def test_detection_completes_without_recursing(text, expected):
    """A SPOUSE- and a PROSE-shaped document both classify without recursion.

    The PROSE path goes ``detect_psl_layout`` -> nested
    ``detect_document_format_details``; without the guard this would recurse
    forever.  The guard must also be reset afterwards.
    """
    detection = nb.detect_document_format_details(text)
    assert detection.format is expected
    assert nb._SATELLITE_DETECTION_IN_PROGRESS.get() is False


def test_nested_call_while_guard_is_set_returns_the_core_answer():
    """Directly prove the guard routes to the core, not back into the chain."""
    token = nb._SATELLITE_DETECTION_IN_PROGRESS.set(True)
    try:
        detection = nb.detect_document_format_details(PROSE_TEXT)
    finally:
        nb._SATELLITE_DETECTION_IN_PROGRESS.reset(token)

    assert detection.format is DocumentFormat.PROSE
    # The guard short-circuits before the satellite memo is ever entered.
    assert nb._detect_with_satellite_parsers.cache_info().misses == 0
    assert nb._detect_registry_core_details.cache_info().misses == 1


# ---------------------------------------------------------------------------
# Negative inputs still fail closed by their named reason (Q7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   \n\n\t\n"])
def test_empty_and_whitespace_documents_still_refuse(text):
    detection = nb.detect_document_format_details(text)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_EMPTY_DOCUMENT


def test_ambiguous_header_still_refuses_by_name():
    detection = nb.detect_document_format_details(AMBIGUOUS_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_AMBIGUOUS_HEADER


def test_conflicting_headers_still_refuse_by_name():
    detection = nb.detect_document_format_details(CONFLICTING_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_CONFLICTING_HEADERS


def test_missing_roles_still_refuse_by_name():
    detection = nb.detect_document_format_details(MISSING_ROLES_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_MISSING_ROLES
