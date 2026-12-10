"""Unit tests for the detection-memo collapse measurement's pure logic.

The measurement itself reads the warm on-disk cache (a gitignored local
artifact), so only its helpers are unit-tested here: the collapse factor,
the name-free line contract, and the cached-query gate's key construction.
All inputs are synthetic (INV-05); no cache directory is touched.
"""

from __future__ import annotations

import re
from collections import namedtuple

import pytest

from scripts.measure_detection_memo import (
    _MEASUREMENT_LINE_RE,
    _query_is_cached,
    collapse_factor,
    format_memo_line,
)

_CacheInfo = namedtuple("_CacheInfo", "hits misses maxsize currsize")


def test_collapse_factor_counts_misses_once():
    # 3 misses, 6 hits -> 9 total detections for 3 distinct documents.
    assert collapse_factor(hits=6, misses=3) == pytest.approx(3.0)


def test_collapse_factor_no_detection_is_one():
    # Degenerate empty-corpus case: nothing detected, nothing to collapse.
    assert collapse_factor(hits=0, misses=0) == 1.0
    assert collapse_factor(hits=5, misses=0) == 1.0


def test_collapse_factor_single_document_no_redundancy():
    assert collapse_factor(hits=0, misses=1) == 1.0


def test_measurement_line_is_name_free_counts_only():
    line = format_memo_line(
        "subjects", _CacheInfo(hits=9, misses=4, maxsize=1024, currsize=4))
    assert _MEASUREMENT_LINE_RE.match(line), line
    # The contract is structural: only the label and integers, no words
    # other than the label and the fixed keys.
    assert set(re.findall(r"[a-z]+", line)) == {
        "subjects", "misses", "hits", "currsize", "maxsize", "collapse", "x",
    }


@pytest.mark.parametrize("label", ["chain", "core"])
def test_measurement_line_labels_are_stable(label):
    line = format_memo_line(
        label, _CacheInfo(hits=0, misses=2, maxsize=1024, currsize=2))
    assert _MEASUREMENT_LINE_RE.match(line), line
    assert line.startswith(f"{label}: ")


def test_measurement_line_never_contains_subject_parts():
    """INV-05: the formatter takes no names, and its output cannot carry one."""
    subject_given, subject_surname = "Givenname", "Surnameplace"
    line = format_memo_line(
        "chain", _CacheInfo(hits=3, misses=1, maxsize=1024, currsize=1))
    assert subject_given not in line
    assert subject_surname not in line


def test_query_gate_checks_the_exact_name_order_and_category():
    seen: list[str] = []

    def reader(key: str):
        seen.append(key)
        return object() if len(seen) == 1 else None

    form = {
        "query_field_name": "sstring",
        "category_field_name": "CATEGORY",
        "method": "post",
        "action_url": "https://odessa3.org/re-cgi-bin/hsearch",
    }
    assert _query_is_cached(form, "Given Surname", "Bessarabia", reader) is True
    assert _query_is_cached(form, "Surname Given", "Bessarabia", reader) is False
    # Distinct name orders/categories produce distinct cache keys.
    assert len(set(seen)) == 2


def test_query_gate_uses_params_for_a_get_form():
    captured: list[str] = []

    def reader(key: str):
        captured.append(key)
        return None

    form = {
        "query_field_name": "q",
        "category_field_name": "cat",
        "method": "get",
        "action_url": "https://example.invalid/search",
    }
    assert _query_is_cached(form, "Name", "Cat", reader) is False
    # GET requests key on params, not data; the gate must not raise.
    assert captured
