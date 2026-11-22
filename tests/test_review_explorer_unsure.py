"""M066/S01 T02: the ``unsure`` bucket in the Verdict summary and the
Open-facts surface.

``unsure`` is a live verdict that is deliberately not a polarity (D204).
These pins hold the one bucket helper (``live_verdict_state``) and the two
payloads that call it to the same rule:

- an unsure record moves a fact out of ``still_open`` and never into
  ``correct``/``incorrect`` or the ``judged`` list;
- the summary exposes an ``unsure`` number per kind and in the three-kind
  totals, while the warning bucket keeps its three numbers;
- the Open-facts payload labels the row ``unsure`` and the seven-state
  partition gives it its own chip, not ``open`` and not ``cleared``;
- ``cleared`` keeps its tombstone meaning, so clearing an unsure record
  returns the fact to open.

All fixtures are synthetic (INV-05).
"""

from __future__ import annotations

import re

from odessa_tool import review_explorer, review_verdicts
from odessa_tool.review_explorer import (
    VERDICT_BUCKET_STATES,
    _SHELL_HTML,
    live_verdict_state,
)

from tests.test_review_explorer import _build_summary_index, _summary_session

SHELL = _SHELL_HTML

_LIVE_BUCKETS = {"correct", "incorrect", "unsure"}


# ---------------------------------------------------------------------------
# The shared bucket helper
# ---------------------------------------------------------------------------


def test_bucket_helper_classifies_the_four_states():
    """``live_verdict_state`` is the single classification the summary,
    the Open-facts rows and the later person rollup share: the two judged
    polarities keep their own names, ``unsure`` is its own state, and
    everything without a live verdict is ``open``."""
    assert set(VERDICT_BUCKET_STATES) == _LIVE_BUCKETS | {"open"}
    assert live_verdict_state({"verdict": "correct"}) == "correct"
    assert live_verdict_state({"verdict": "incorrect"}) == "incorrect"
    assert live_verdict_state({"verdict": "unsure"}) == "unsure"


def test_bucket_helper_treats_no_live_verdict_as_open():
    """No record, a cleared tombstone, a recall report and a hand-edited
    out-of-vocabulary value all read as ``open`` -- the fail-closed shape
    (a drift value never becomes a judgment)."""
    assert live_verdict_state(None) == "open"
    assert live_verdict_state({}) == "open"
    assert live_verdict_state({"verdict": "cleared"}) == "open"
    assert live_verdict_state({"verdict": "missing"}) == "open"
    assert live_verdict_state({"verdict": "maybe"}) == "open"


# ---------------------------------------------------------------------------
# Verdict summary: the unsure number per kind and in the totals
# ---------------------------------------------------------------------------


def test_summary_unsure_moves_a_fact_out_of_still_open_without_judging(tmp_path):
    """The load-bearing pin: an unsure verdict leaves ``still_open`` and
    enters the kind's ``unsure`` number, while ``correct``, ``incorrect``
    and the ``judged`` list are untouched."""
    session = _summary_session(tmp_path)
    before = session.verdict_summary_payload()
    assert before["kinds"]["person"]["still_open"] == 2
    assert before["kinds"]["person"]["unsure"] == 0
    assert before["judged"] == []

    session.verdicts.record(
        fact_id="P1/birth_year",
        verdict="unsure",
        comment="needs a second source",
        person_id="P1",
        fact_kind="person",
    )

    after = session.verdict_summary_payload()

    assert after["kinds"]["person"]["unsure"] == 1
    assert after["kinds"]["person"]["still_open"] == 1  # P2 remains open
    assert after["kinds"]["person"]["correct"] == 0
    assert after["kinds"]["person"]["incorrect"] == 0
    assert after["judged"] == []  # unsure is never a judged fact
    # The judged count is exactly correct + incorrect, before and after.
    assert len(after["judged"]) == 0
    assert after["totals"]["unsure"] == 1
    assert after["totals"]["still_open"] == before["totals"]["still_open"] - 1


def test_summary_unsure_on_each_kind_is_bucketed_by_index_kind(tmp_path):
    """An unsure record lands in its own kind's number, so a relationship
    or marriage fact is never folded into the person row."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(fact_id="rel/P1-P2", verdict="unsure", comment="",
                 person_id="P1", fact_kind="relationship")
    store.record(fact_id="mar/P1-P2/year", verdict="unsure", comment="",
                 person_id="P1", fact_kind="marriage")

    payload = session.verdict_summary_payload()

    assert payload["kinds"]["relationship"]["unsure"] == 1
    assert payload["kinds"]["relationship"]["still_open"] == 0
    assert payload["kinds"]["marriage"]["unsure"] == 1
    assert payload["kinds"]["marriage"]["still_open"] == 0
    assert payload["kinds"]["person"]["unsure"] == 0
    assert payload["kinds"]["person"]["still_open"] == 2


def test_summary_unsure_overrides_an_earlier_polarity(tmp_path):
    """Last line wins in the store, so unsure after correct is unsure: the
    fact is neither correct nor judged, and it does not fall back to open."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="P1/birth_year", verdict="unsure", comment="",
                 person_id="P1", fact_kind="person")

    payload = session.verdict_summary_payload()

    assert payload["kinds"]["person"]["correct"] == 0
    assert payload["kinds"]["person"]["unsure"] == 1
    assert payload["kinds"]["person"]["still_open"] == 1
    assert payload["judged"] == []


def test_summary_clearing_an_unsure_verdict_returns_it_to_open(tmp_path):
    """``cleared`` keeps its tombstone meaning: the unsure number drops and
    the fact returns to ``still_open``."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(fact_id="P1/birth_year", verdict="unsure", comment="",
                 person_id="P1", fact_kind="person")
    assert session.verdict_summary_payload()["kinds"]["person"]["unsure"] == 1

    store.clear(fact_id="P1/birth_year", person_id="P1", fact_kind="person")
    payload = session.verdict_summary_payload()

    assert payload["kinds"]["person"]["unsure"] == 0
    assert payload["kinds"]["person"]["still_open"] == 2


def test_summary_warning_bucket_has_no_unsure_number(tmp_path):
    """MEM126 keeps the warning bucket's three numbers: an unsure warning
    leaves the row rather than gaining a fourth column, and it never leaks
    into a kind's unsure count."""
    session = _summary_session(tmp_path)
    session.verdicts.record(
        fact_id="P1/warn1", verdict="unsure", comment="",
        person_id="P1", fact_kind="warning",
    )

    payload = session.verdict_summary_payload()

    assert payload["warning"] == {"correct": 0, "incorrect": 0, "still_open": 0}
    assert "unsure" not in payload["warning"]
    for kind in ("person", "relationship", "marriage"):
        assert payload["kinds"][kind]["unsure"] == 0
    assert payload["totals"]["unsure"] == 0


def test_summary_totals_are_the_three_kind_rows_summed(tmp_path):
    """``totals`` is derived from the three kind rows (warning excluded),
    so the totals can never disagree with the per-kind numbers."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(fact_id="P1/birth_year", verdict="unsure", comment="",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="rel/P1-P2", verdict="correct", comment="",
                 person_id="P1", fact_kind="relationship")
    store.record(fact_id="mar/P1-P2/year", verdict="incorrect", comment="",
                 person_id="P1", fact_kind="marriage")

    payload = session.verdict_summary_payload()

    for state in (
        "correct", "incorrect", "unsure", "recall", "still_open", "cleared"
    ):
        expected = sum(
            payload["kinds"][kind][state]
            for kind in ("person", "relationship", "marriage")
        )
        assert payload["totals"][state] == expected, state
    assert payload["totals"]["unsure"] == 1
    assert payload["totals"]["correct"] == 1
    assert payload["totals"]["incorrect"] == 1


def test_summary_and_open_rows_ignore_an_unsure_record_with_drifted_identity(tmp_path):
    """A recycled ``fact_id`` cannot label new content unsure: when the
    unsure record's stored stable_key disagrees with the fact the id now
    names, the fact stays open (the same fail-closed INV-03 shape the
    judged view applies).  A matching key is still unsure."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    info = session.fact_map()["P1/birth_year"]
    matching_key = review_explorer._fact_stable_key(info)
    store.record(
        fact_id="P1/birth_year", verdict="unsure", comment="",
        person_id="P1", fact_kind="person", stable_key=matching_key,
    )
    store.record(
        fact_id="P2/birth_year", verdict="unsure", comment="",
        person_id="P2", fact_kind="person",
        stable_key=review_verdicts.stable_fact_key("Someone Else", "birth_year", "1700"),
    )

    payload = session.verdict_summary_payload()
    assert payload["kinds"]["person"]["unsure"] == 1  # only the matching id
    # P2/birth_year never became unsure, so it is still open work.
    assert payload["kinds"]["person"]["still_open"] == 1
    row = _row_by_fact_id(session.open_facts_payload()["rows"], "P2/birth_year")
    assert row["verdict"] is None
    assert row["counted"] is True


def test_summary_and_open_rows_keep_a_folded_recall_one_row(tmp_path):
    """One fact, one row: when the reviewer both marked a fact unsure and
    reported it missing, the recall fold wins -- the fact counts as a
    recall, never as unsure or still_open."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(
        fact_id="P2/birth_year", verdict="unsure", comment="",
        person_id="P2", fact_kind="person",
    )
    recall = store.record_recall_fact(
        person_id="P2", field="birth_year", value="1891"
    )

    payload = session.verdict_summary_payload()
    assert payload["kinds"]["person"]["unsure"] == 0
    assert payload["kinds"]["person"]["recall"] == 1
    # Only P1/birth_year remains open; P2 is the recall row.
    assert payload["kinds"]["person"]["still_open"] == 1
    rows = session.open_facts_payload()["rows"]
    folded = _row_by_fact_id(rows, recall["fact_id"])
    # One fact, one row: the folded recall row stands in for the export
    # fact and carries that fact's live label (the M049 fold rule), while
    # the summary counts the fact as a recall -- never as unsure.
    assert folded["store"] == "recall"
    assert folded["export_fact_id"] == "P2/birth_year"
    assert folded["verdict"] == "unsure"
    assert not any(r["fact_id"] == "P2/birth_year" for r in rows)


def test_summary_unsure_is_export_scope_filtered(tmp_path):
    """An unsure fact follows the same any-endpoint scope rule as every
    other count: a person outside the scope's stamped membership drops."""
    index = _build_summary_index()
    for person in index["people"]:
        person["export_types"] = ["kinship"] if person["id"] == "P1" else ["full"]
    session = _summary_session(tmp_path, index)
    session.verdicts.record(
        fact_id="P2/birth_year", verdict="unsure", comment="",
        person_id="P2", fact_kind="person",
    )

    filtered = session.verdict_summary_payload("kinship")
    unfiltered = session.verdict_summary_payload()

    assert filtered["kinds"]["person"]["unsure"] == 0
    assert unfiltered["kinds"]["person"]["unsure"] == 1


# ---------------------------------------------------------------------------
# Open facts: the unsure row and its own chip
# ---------------------------------------------------------------------------


def _row_by_fact_id(rows, fact_id):
    matches = [row for row in rows if row.get("fact_id") == fact_id]
    assert len(matches) == 1, (fact_id, matches)
    return matches[0]


def test_open_facts_unsure_row_is_labelled_and_not_open_work(tmp_path):
    """A fact with a live unsure record keeps its row, carries
    ``verdict="unsure"`` and is no longer counted as open work -- the row
    the unsure chip selects."""
    session = _summary_session(tmp_path)
    before = session.open_facts_payload()
    open_count_before = sum(1 for row in before["rows"] if row["counted"])

    session.verdicts.record(
        fact_id="P1/birth_year", verdict="unsure", comment="check the register",
        person_id="P1", fact_kind="person",
    )
    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")

    assert row["verdict"] == "unsure"
    assert row["judged"] is False
    assert row["counted"] is False
    assert row["recorded_at"] is not None
    assert row["comment"] == "check the register"
    assert sum(1 for r in payload["rows"] if r["counted"]) == open_count_before - 1


def test_open_facts_unsure_row_is_not_correct_or_incorrect(tmp_path):
    """The unsure row never wears a polarity label, so the correct and
    incorrect chips cannot select it."""
    session = _summary_session(tmp_path)
    session.verdicts.record(
        fact_id="P1/birth_year", verdict="unsure", comment="",
        person_id="P1", fact_kind="person",
    )

    payload = session.open_facts_payload()
    row = _row_by_fact_id(payload["rows"], "P1/birth_year")

    assert row["verdict"] not in ("correct", "incorrect")
    assert not any(
        r["fact_id"] == "P1/birth_year" and r["verdict"] in ("correct", "incorrect")
        for r in payload["rows"]
    )


def test_open_facts_clearing_unsure_returns_the_fact_to_open(tmp_path):
    """The cleared tombstone is still the only undo: the row returns to the
    open state (null verdict, counted, tombstone provenance)."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(fact_id="P1/birth_year", verdict="unsure", comment="",
                 person_id="P1", fact_kind="person")
    cleared = store.clear(
        fact_id="P1/birth_year", person_id="P1", fact_kind="person"
    )

    row = _row_by_fact_id(session.open_facts_payload()["rows"], "P1/birth_year")

    assert row["verdict"] is None
    assert row["judged"] is False
    assert row["counted"] is True
    assert row["recorded_at"] == cleared["recorded_at"]


def test_open_facts_stale_unsure_record_gets_a_stale_row(tmp_path):
    """An unsure record whose fact the export dropped still surfaces (as a
    stale row), so no live record disappears silently from the ledger."""
    session = _summary_session(tmp_path)
    session.verdicts.record(
        fact_id="P9/gone", verdict="unsure", comment="",
        person_id="P9", fact_kind="person",
    )

    row = _row_by_fact_id(session.open_facts_payload()["rows"], "P9/gone")

    assert row["stale"] is True
    assert row["verdict"] == "unsure"
    assert row["counted"] is False
    assert row["judged"] is False


def test_open_facts_cleared_unsure_has_no_stale_row(tmp_path):
    """A cleared unsure record is not live, so the stale-row path emits
    nothing for it (the tombstone is history, not a row)."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(fact_id="P9/gone", verdict="unsure", comment="",
                 person_id="P9", fact_kind="person")
    store.clear(fact_id="P9/gone", person_id="P9", fact_kind="person")

    assert not any(
        row["fact_id"] == "P9/gone"
        for row in session.open_facts_payload()["rows"]
    )


# ---------------------------------------------------------------------------
# Shell pins: the chip, the summary column and the write action
# ---------------------------------------------------------------------------


def test_open_facts_shell_has_the_seven_state_unsure_chip():
    states = re.search(r"var OPEN_ROW_STATES = \[([^\]]*)\];", SHELL)
    assert states is not None
    listed = re.findall(r'"([^"]+)"', states.group(1))
    assert "unsure" in listed
    assert len(listed) == 7
    labels = re.search(r"var OPEN_CHIP_LABELS = \{([^}]*)\};", SHELL)
    assert labels is not None
    assert 'unsure: "unsure"' in labels.group(1)
    explanations = re.search(r"var OPEN_CHIP_EXPLANATIONS = \{([^}]*)\};", SHELL)
    assert explanations is not None
    assert "unsure:" in explanations.group(1)


def test_open_row_state_partition_has_an_unsure_branch():
    start = SHELL.index("function openRowState(row)")
    zone = SHELL[start:SHELL.index("\nfunction ", start)]
    assert 'if (row.verdict === "unsure") { return "unsure"; }' in zone
    # The unsure branch precedes the recall/verdict fallbacks, so an
    # unsure row is never misread as cleared (its recorded_at is set).
    assert zone.index('"unsure"') < zone.index('row.store === "recall"')


def test_open_facts_actions_offer_unsure():
    """The reviewer can create the state from the surface that displays
    it: both verdict write paths (plain fact row and folded recall row)
    post ``unsure`` through the existing route."""
    start = SHELL.index("function renderOpenActions(row, errSpan)")
    zone = SHELL[start:SHELL.index("function openVerdictFactKind(row)")]
    assert zone.count('actionButton("unsure"') == 2
    assert 'submitOpenVerdict(row, "unsure"' in zone
    assert 'submitOpenVerdictOnExportFact(row, "unsure"' in zone


def test_summary_shell_renders_the_unsure_column_and_maps_the_chip():
    assert 'unsure: "unsure"' in SHELL  # SUMMARY_STATE_MAP entry
    assert '"unsure"' in SHELL
    # The header and the per-kind cell.
    assert '["kind", "correct", "incorrect", "unsure", "recall", "still open", "cleared"]' in SHELL
    assert 'summaryCell(kind, "unsure", row.unsure)' in SHELL
    # The warning bucket has no unsure number: its column is inert.
    assert 'summaryCell("warning", "correct", warning.correct)' in SHELL
    assert 'summaryCell("warning", "unsure"' not in SHELL


def test_summary_judged_list_stays_polarity_only(tmp_path):
    """The drill-down list behind the correct/incorrect counts never
    carries an unsure entry -- it is the judged set, not every live
    label."""
    session = _summary_session(tmp_path)
    store = session.verdicts
    store.record(fact_id="P1/birth_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="P2/birth_year", verdict="unsure", comment="",
                 person_id="P2", fact_kind="person")

    judged = session.verdict_summary_payload()["judged"]

    assert [row["fact_id"] for row in judged] == ["P1/birth_year"]
    assert all(row["verdict"] in ("correct", "incorrect") for row in judged)


def test_bucket_helper_is_the_one_classification():
    """One helper is the only classification: the open-row, folded-recall
    and summary paths call ``live_verdict_state`` instead of re-deriving
    the buckets, and it is defined exactly once."""
    with open(review_explorer.__file__, encoding="utf-8") as fh:
        text = fh.read()
    assert text.count("def live_verdict_state(") == 1
    # Call sites: the definition itself, the two lookups inside
    # _effective_verdict_state, and the stale-unsure scan in
    # open_facts_payload.  Every payload path funnels through these.
    assert text.count("live_verdict_state(") >= 4
