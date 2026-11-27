"""Tests for scripts/measure_identity_ambiguity_census.py (M070/S05).

The census measures the INV-02 conservative residuals recorded in
``docs/open_tasks.md`` sections 17 and 18: the three grandparent-
reconciliation ambiguity classes and the four same-name split-rejoin classes
plus the exact-suffix golden floor. The script is offline, network-free and
name-free by construction; these pins hold it to that.

Loading follows tests/test_measure_death_only_identity_split.py's
importlib.util pattern.
"""

from __future__ import annotations

import importlib.util
import json
import socket
import sys
from pathlib import Path

_SCRIPT_PATH = (
    Path(__file__).parent.parent / "scripts" / "measure_identity_ambiguity_census.py"
)


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "measure_identity_ambiguity_census", _SCRIPT_PATH,
    )
    assert spec is not None, (
        "measure_identity_ambiguity_census.py must stay importable from scripts/"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_grandparent_classes_are_each_attributed_to_their_mechanism():
    script = _load_script()
    result = script.measure_grandparent_classes()

    assert result["clusters"] == 3
    assert result["attributed"] == 3
    classes = result["classes"]

    # The tiebreak is attributed by WHERE the pair landed, not by "some fact
    # exists": both grandparent facts sit on the husband's side and none on
    # the wife's, and the count is derived from the observed facts.
    tiebreak = classes["same_surname_couple"]
    assert tiebreak["disposition"] == "tiebreak_husband_side"
    assert tiebreak["count"] == 1
    assert tiebreak["grandparent_facts"] == 2
    assert tiebreak["husband_side_facts"] == 2
    assert tiebreak["wife_side_facts"] == 0

    # Withheld, not guessed: zero grandparent facts and one withheld-pair line.
    married = classes["married_not_maiden_wife"]
    assert married["disposition"] == "withheld_married_surname"
    assert married["count"] == 1
    assert married["grandparent_facts"] == 0
    assert married["withheld_log_lines"] == 1

    # The first two pairs reconcile (2 facts to each spouse); the third pair
    # contributes nothing and is logged exactly once.
    third = classes["third_pair"]
    assert third["disposition"] == "withheld_third_pair"
    assert third["count"] == 1
    assert third["grandparent_facts"] == 4
    assert third["husband_side_facts"] == 2
    assert third["wife_side_facts"] == 2
    assert third["withheld_log_lines"] == 1


def test_a_contradicting_observation_is_a_loud_failure(monkeypatch, capsys):
    """The attributions must be derived, not asserted: if extraction stops
    producing grandparent facts, the census reports ``unexpected_*`` and the
    CLI exits non-zero instead of printing a plausible count."""
    script = _load_script()

    class _NoFacts:
        parent_child_facts: list = []

    monkeypatch.setattr(script, "extract_relatives", lambda *a, **k: _NoFacts())

    result = script.measure_grandparent_classes()
    assert result["attributed"] == 0
    assert result["classes"]["same_surname_couple"]["disposition"] == (
        "unexpected_tiebreak"
    )
    assert result["classes"]["same_surname_couple"]["count"] == 0
    assert result["classes"]["married_not_maiden_wife"]["disposition"] == (
        "unexpected_edge"
    )

    assert script.main(["--section", "grandparent"]) == 1
    capsys.readouterr()


def test_split_rejoin_classes_hold_the_golden_floor():
    script = _load_script()
    result = script.measure_split_rejoin_classes()

    classes = result["classes"]
    assert classes["multiple_agreeing_variants"]["after"] == "new_identity"
    assert classes["no_agreeing_variant"]["after"] == "new_identity"
    assert classes["no_key_residual"]["after"] == "default"
    assert classes["data_less_variant"]["after"] == "new_identity"
    # The M060/S03 exact-suffix route is the one measured before/after:
    # off it stays on the default (a correct rejoin lost), on it rejoins.
    assert classes["exact_suffix_golden"]["before"] == "default"
    assert classes["exact_suffix_golden"]["after"] == "correct_rejoin"
    assert result["correct_lost_before"] == 1
    assert result["correct_lost_after"] == 0


def test_text_output_is_name_free_and_deterministic(capsys):
    script = _load_script()
    assert script.main([]) == 0
    first = capsys.readouterr().out
    assert script.main([]) == 0
    second = capsys.readouterr().out
    assert first == second

    assert "grandparent_reconciliation:" in first
    assert "split_rejoin:" in first
    assert "correct_lost before=1 after=0" in first
    # No synthetic name, place or id may appear in the census output.
    for forbidden in ("Quellenfeld", "Mueller", "Weber", "Arzis", "Friedenstal", "P1"):
        assert forbidden not in first


def test_json_output_carries_the_same_counts(capsys):
    script = _load_script()
    assert script.main(["--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["grandparent"]["attributed"] == 3
    assert payload["split_rejoin"]["correct_lost_after"] == 0


def test_section_filter_measures_only_the_requested_group(capsys):
    script = _load_script()
    assert script.main(["--section", "grandparent"]) == 0
    out = capsys.readouterr().out
    assert "grandparent_reconciliation:" in out
    assert "split_rejoin:" not in out

    assert script.main(["--section", "split-rejoin"]) == 0
    out = capsys.readouterr().out
    assert "grandparent_reconciliation:" not in out
    assert "split_rejoin:" in out


def test_census_is_offline(monkeypatch):
    script = _load_script()

    def _refuse(*args, **kwargs):
        raise AssertionError("the ambiguity census must not open a socket")

    monkeypatch.setattr(socket, "socket", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    assert script.measure_grandparent_classes()["attributed"] == 3
    assert script.measure_split_rejoin_classes()["correct_lost_after"] == 0
