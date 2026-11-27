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

    assert result["clusters"] == 5
    assert result["attributed"] == 5
    assert result["perturbed"] == []
    classes = result["classes"]

    # The four conservative classes: every designed case resolves the same
    # way with the M060/S03 route off and on. The counts are observed, so a
    # class of two cases reports 2 -- not a literal 1.
    for name, word in (
        ("multiple_agreeing_variants", "new_identity"),
        ("no_agreeing_variant", "new_identity"),
        ("no_key_residual", "default"),
        ("data_less_variant", "new_identity"),
    ):
        row = classes[name]
        assert row["count"] == 2, name
        assert row["before"] == word, name
        assert row["after"] == word, name
        assert row["before_count"] == {word: 2}, name
        assert row["after_count"] == {word: 2}, name
        assert row["correct_lost_before"] == 0, name
        assert row["correct_lost_after"] == 0, name

    # The class PRE-CONDITION, computed with the engine's own predicate: the
    # multiple-agreement class really had two candidates for the same fact,
    # and the data-less class really had none that could agree.
    assert classes["multiple_agreeing_variants"]["agreeing_variants"] == 4
    assert classes["data_less_variant"]["agreeing_variants"] == 0

    # The exact-suffix route is the one measured before/after: off, both
    # designed exact rejoins (a year-keyed and a place-keyed split identity)
    # fall back to the default -- correct rejoins lost; on, they land on the
    # variant that states the fact's own data.
    golden = classes["exact_suffix_golden"]
    assert golden["count"] == 2
    assert golden["before"] == "default"
    assert golden["after"] == "correct_rejoin"
    assert golden["before_count"] == {"default": 2}
    assert golden["after_count"] == {"correct_rejoin": 2}
    assert golden["correct_lost_before"] == 2
    assert golden["correct_lost_after"] == 0

    assert result["correct_lost_before"] == 2
    assert result["correct_lost_after"] == 0


def test_a_lost_correct_rejoin_is_a_loud_failure(monkeypatch, capsys):
    """The golden floor must be measured, not asserted: with the exact-suffix
    route inert the two correct rejoins are lost, the census says so, and the
    CLI exits non-zero instead of printing a plausible-looking zero."""
    script = _load_script()
    monkeypatch.setattr(
        script.PersonGraph, "resolve_identity_suffix", lambda *a, **k: None,
    )

    result = script.measure_split_rejoin_classes()
    # Every case whose ground truth is not the default identity is lost: the
    # four conservative classes (2 cases each, all "a new node") plus the two
    # golden-floor rejoins, while the two no-key cases legitimately keep the
    # default.
    assert result["correct_lost_after"] == 8
    assert result["correct_lost_before"] == 8
    assert result["classes"]["exact_suffix_golden"]["correct_lost_after"] == 2
    assert result["attributed"] < result["clusters"]

    assert script.main(["--section", "split-rejoin"]) == 1
    capsys.readouterr()


def test_a_class_split_across_two_answers_is_a_loud_failure(monkeypatch, capsys):
    """Two cases in one class that resolve differently are not an
    attribution: the class reports ``mixed`` and the census fails."""
    script = _load_script()
    monkeypatch.setattr(
        script, "_SPLIT_REJOIN_CLASSES",
        {
            "contradictory": (
                script._SplitRejoinCase(
                    script._case_no_key_residual_without_variant, "1912", None,
                ),
                script._SplitRejoinCase(
                    script._case_data_less_variant, "1914", None,
                ),
            )
        },
    )

    result = script.measure_split_rejoin_classes()
    row = result["classes"]["contradictory"]
    assert row["before"] == "mixed"
    assert row["after"] == "mixed"
    assert row["before_count"] == {"default": 1, "new_identity": 1}
    assert row["correct_lost_after"] == 0
    assert result["attributed"] == 0

    assert script.main(["--section", "split-rejoin"]) == 1
    assert "default=1+new_identity=1" in capsys.readouterr().out


def test_a_perturbed_conservative_class_is_a_loud_failure(monkeypatch, capsys):
    """If the route ever starts changing a conservative class' answer, that
    class is reported perturbed and the census fails: the classes are
    measured, not assumed to be route-proof."""
    script = _load_script()
    original = script._observe_split_rejoin_case

    def _perturbing(case, *, exact_route):
        observation = original(case, exact_route=exact_route)
        if exact_route and observation["disposition"] == "new_identity":
            observation = dict(observation, disposition="default")
        return observation

    monkeypatch.setattr(script, "_observe_split_rejoin_case", _perturbing)

    result = script.measure_split_rejoin_classes()
    assert "multiple_agreeing_variants" in result["perturbed"]
    assert result["attributed"] < result["clusters"]

    assert script.main(["--section", "split-rejoin"]) == 1
    capsys.readouterr()


def test_text_output_is_name_free_and_deterministic(capsys):
    script = _load_script()
    assert script.main([]) == 0
    first = capsys.readouterr().out
    assert script.main([]) == 0
    second = capsys.readouterr().out
    assert first == second

    assert "grandparent_reconciliation:" in first
    assert "split_rejoin:" in first
    assert "correct_lost before=2 after=0" in first
    # No synthetic name, place or id may appear in the census output --
    # including the lower-case normalized place the place-keyed golden case
    # is indexed under.
    for forbidden in (
        "Quellenfeld", "Mueller", "Weber", "Anna", "Jakob",
        "Arzis", "arzis", "Tarutino", "tarutino", "Friedenstal", "P1",
    ):
        assert forbidden not in first


def test_json_output_carries_the_same_counts(capsys):
    script = _load_script()
    assert script.main(["--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["grandparent"]["attributed"] == 3
    split = payload["split_rejoin"]
    assert split["clusters"] == 5
    assert split["attributed"] == 5
    assert split["perturbed"] == []
    assert split["correct_lost_before"] == 2
    assert split["correct_lost_after"] == 0
    assert split["classes"]["exact_suffix_golden"]["after_count"] == {
        "correct_rejoin": 2,
    }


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
