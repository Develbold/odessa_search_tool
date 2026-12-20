"""Offline red/green battery for the verdict-ground-truth gate
(scripts/verdict_ground_truth_gate.py).

This battery runs everywhere with no corpus: it drives the gate's pure
classification functions (``evaluate_gate``, ``_fact_is_found``,
``_classify_recall``, ``build_export_facts``) against synthetic identity
keys and facts, so the gate's teeth are pinned in the tracked tree and can
never vacuously pass.

INV-05: every name here is synthetic (a made-up "Mustermann" family, matching
the SYNTHETIC_POOL shape used by scripts/scan_personal_data.py); no real
personal data, no gitignored corpus, no network.

The two directions pinned:

- **Green / zero-loss**: a complete correct-marked set plus a recovered
  recall set evaluates with ``correct_lost == 0`` and ``floor_green`` True.
- **Red / loud failure**: dropping one correct-marked fact (a fact-missing
  loss) or one whole person (a stale person-absent loss) reds the floor
  gate — ``correct_lost > 0``, ``floor_green`` False, and the name-free
  console report carries ``FLOOR GATE FAILED`` with a per-kind breakdown.
"""

import json
from types import SimpleNamespace

import pytest

from odessa_tool.normalization import PersonKey, VariantTable
from odessa_tool.review_harness import FactEntry
from odessa_tool.review_verdicts import stable_key_for_fact

from scripts import verdict_ground_truth_gate as gate


# --- synthetic identity keys (INV-05: synthetic names only) ----------------

KA = PersonKey("anna", "mustermann")    # person A: Anna Mustermann
KB = PersonKey("johann", "mustermann")  # person B: Johann Mustermann

_EMPTY_VARIANTS = VariantTable({}, {}, {})


def _orig_export() -> SimpleNamespace:
    """A synthetic original review export carrying three correct-marked
    facts: a person vital fact (birth year), a parent-child relationship,
    and a marriage fact (marriage year).  Owners carry display names so
    ``stable_key_for_fact`` computes meaningful cross-cycle keys."""
    return SimpleNamespace(
        person_keys={"p1": KA, "p2": KB},
        variant_table=_EMPTY_VARIANTS,
        facts_by_id={
            "f1": FactEntry(
                "f1", "person",
                {"field": "birth_year", "value": "1880"},
                {"id": "p1", "primary_given": "Anna", "primary_surname": "Mustermann"},
            ),
            "f2": FactEntry(
                "f2", "relationship",
                {},
                {"type": "parent-child", "person_a": "p1", "person_b": "p2",
                 "person_a_name": "Anna Mustermann", "person_b_name": "Johann Mustermann"},
            ),
            "f3": FactEntry(
                "f3", "marriage",
                {"field": "marriage_year", "value": "1900"},
                {"person_a": "p1", "person_b": "p2",
                 "person_a_name": "Anna Mustermann", "person_b_name": "Johann Mustermann"},
            ),
        },
    )


_ANNA = {"id": "p1", "primary_given": "Anna", "primary_surname": "Mustermann"}
_JOHANN = {"id": "p2", "primary_given": "Johann", "primary_surname": "Mustermann"}


def _fresh_export(
    *,
    drop_fact: bool = False,
    drop_person: bool = False,
    fact_id_prefix: str = "g",
) -> SimpleNamespace:
    """A synthetic replayed export carrying a full ``person_keys`` map,
    an ``index`` (for ``build_export_facts``) and ``facts_by_id`` (for the
    stable_key map).  By default it holds every correct fact;
    ``drop_fact`` removes the birth-year fact (fact-missing), ``drop_person``
    removes person A entirely (stale/person-absent).  The ``facts_by_id``
    ids use ``fact_id_prefix`` so a caller can shift them off the original
    export's ids and still match via stable_key."""
    anna = dict(_ANNA)
    johann = dict(_JOHANN)
    anna["facts"] = [] if (drop_fact or drop_person) else [{"field": "birth_year", "value": "1880"}]
    johann["facts"] = []
    people = [johann] if drop_person else [anna, johann]
    relationships = []
    marriages = []
    facts_by_id = {}
    if not drop_person:
        relationships = [
            {"type": "parent-child", "person_a": "p1", "person_b": "p2",
             "person_a_name": "Anna Mustermann", "person_b_name": "Johann Mustermann"},
        ]
        marriages = [
            {"person_a": "p1", "person_b": "p2",
             "person_a_name": "Anna Mustermann", "person_b_name": "Johann Mustermann",
             "facts": [{"field": "marriage_year", "value": "1900"}]},
        ]
        facts_by_id = {
            f"{fact_id_prefix}1": FactEntry(
                f"{fact_id_prefix}1", "person",
                {"field": "birth_year", "value": "1880"}, _ANNA),
            f"{fact_id_prefix}2": FactEntry(
                f"{fact_id_prefix}2", "relationship", {},
                {"type": "parent-child", "person_a": "p1", "person_b": "p2",
                 "person_a_name": "Anna Mustermann", "person_b_name": "Johann Mustermann"}),
            f"{fact_id_prefix}3": FactEntry(
                f"{fact_id_prefix}3", "marriage",
                {"field": "marriage_year", "value": "1900"},
                {"person_a": "p1", "person_b": "p2",
                 "person_a_name": "Anna Mustermann", "person_b_name": "Johann Mustermann"}),
        }
    return SimpleNamespace(
        person_keys={"p2": KB} if drop_person else {"p1": KA, "p2": KB},
        variant_table=_EMPTY_VARIANTS,
        index={"people": people, "relationships": relationships, "marriages": marriages},
        facts_by_id=facts_by_id,
    )


_ALL_CORRECT = {"f1": {"verdict": "correct"}, "f2": {"verdict": "correct"},
                "f3": {"verdict": "correct"}}


# --- zero-loss (green) direction -------------------------------------------

def test_zero_loss_evaluates_green():
    """A complete correct-marked set with all facts present must pass the
    floor gate: every fact found, zero lost, floor_green True."""
    orig = _orig_export()
    fresh = _fresh_export()
    result = gate.evaluate_gate(orig, fresh, _ALL_CORRECT, {})

    assert result.correct_total == 3
    assert result.correct_found == 3
    assert result.correct_lost == 0
    assert result.correct_not_evaluable == 0
    assert result.floor_green is True

    # The name-free console report must NOT carry the failure line.
    text = gate.format_report_text(result)
    assert "correct-found=3" in text
    assert "correct-lost=0" in text
    assert "FLOOR GATE FAILED" not in text


# --- red direction: a lost fact reds the floor ------------------------------

def test_dropped_fact_reds_floor_gate():
    """A correct-marked fact whose value disappears (person still present)
    is a fact-missing loss and reds the floor gate loudly."""
    orig = _orig_export()
    fresh = _fresh_export(drop_fact=True)
    result = gate.evaluate_gate(orig, fresh, _ALL_CORRECT, {})

    assert result.correct_lost == 1
    assert result.floor_green is False
    assert result.losses[0]["reason"] == gate.REASON_FACT_MISSING
    assert result.losses[0]["kind"] == "person"

    text = gate.format_report_text(result)
    assert "FLOOR GATE FAILED" in text
    assert "person=0 person-absent, 1 fact-missing" in text


def test_dropped_person_reds_floor_gate_as_stale():
    """A correct-marked fact whose person is absent from the replay export
    is a stale (person-absent) loss and reds every fact that rides on it."""
    orig = _orig_export()
    fresh = _fresh_export(drop_person=True)
    result = gate.evaluate_gate(orig, fresh, _ALL_CORRECT, {})

    # All three facts involve person A (f1's owner, f2/f3's endpoint), so
    # dropping A is a stale loss on every one of them.
    assert result.correct_lost == 3
    assert result.floor_green is False
    reasons = {loss["reason"] for loss in result.losses}
    assert reasons == {gate.REASON_PERSON_ABSENT}


# --- incorrect-marked facts are counted, never required ---------------------

def test_incorrect_marked_facts_are_reported_not_required():
    """An incorrect-marked fact is counted, never a floor-gate loss."""
    orig = _orig_export()
    fresh = _fresh_export()
    resolved = dict(_ALL_CORRECT)
    resolved["f9"] = {"verdict": "incorrect"}  # an id the export lacks -> ignored
    resolved["f2"] = {"verdict": "incorrect"}  # re-mark f2 as incorrect
    result = gate.evaluate_gate(orig, fresh, resolved, {})

    assert result.incorrect_reported == 1  # f2, the only real fact marked incorrect
    assert result.correct_total == 2        # f1 + f3 remain correct
    assert result.correct_lost == 0
    assert result.floor_green is True


def test_report_json_does_not_crash_on_shifted_incorrect_fact():
    """A migrated incorrect verdict whose ``fact_id`` shifted off the
    original export (resolved by stable_key against the fresh export) still
    formats a report -- the name-bearing label degrades to the id-only
    identity instead of a KeyError."""
    orig = _orig_export()
    fresh = _fresh_export(fact_id_prefix="g")
    sk_relationship = stable_key_for_fact(orig.facts_by_id["f2"])
    resolved = {"gone_f2": {"verdict": "incorrect", "stable_key": sk_relationship}}
    result = gate.evaluate_gate(orig, fresh, resolved, {})

    assert result.incorrect_reported == 1
    payload = json.loads(
        gate.format_report_json(
            result, orig,
            generated_at="2026-01-01T00:00:00+00:00",
            fresh_index="fresh.json",
            fresh_live_requests=0,
        )
    )
    assert len(payload["incorrects"]) == 1
    assert payload["incorrects"][0]["fact"]["resolved_via"] == "stable_key"


# --- current-iteration recall gate (soft) -----------------------------------

def test_person_recall_found_and_open_work():
    """A person-kind recall is found when the identity key is present, and
    open-work when still absent; never reds."""
    orig = _orig_export()
    fresh = _fresh_export()
    recalls = {
        "r1": {"verdict": "missing", "recall_kind": "person",
               "given": "Anna", "surname": "Mustermann"},
        "r2": {"verdict": "missing", "recall_kind": "person",
               "given": "Maria", "surname": "Mustermann"},
    }
    result = gate.evaluate_gate(orig, fresh, {}, recalls)

    assert result.recalls_total == 2
    assert result.recalls_found == 1
    assert result.recalls_open_work == 1
    assert result.recalls_failed == 0
    assert result.floor_green is True  # recalls never red the floor


def test_fact_recall_found_and_open_work():
    """A fact-kind recall is found when (person, field, value) is present,
    open-work when still missing; never reds."""
    orig = _orig_export()
    fresh = _fresh_export()
    recalls = {
        "r3": {"verdict": "missing", "recall_kind": "fact",
               "person_id": "p1", "field": "birth_year", "value": "1880"},
        "r4": {"verdict": "missing", "recall_kind": "fact",
               "person_id": "p1", "field": "birth_year", "value": "1899"},
    }
    result = gate.evaluate_gate(orig, fresh, {}, recalls)

    assert result.recalls_found == 1
    assert result.recalls_open_work == 1
    assert result.recalls_failed == 0
    assert result.floor_green is True


# --- build_export_facts pins the indexer against a synthetic export ---------


def test_fact_id_shifted_fresh_export_matches_via_stable_key():
    """A migrated verdict carrying a ``stable_key`` matches the fresh export
    even when the fresh export's fact_ids have shifted (R083): the fact is
    resolved by stable_key against the fresh export, never by the stale
    fact_id, so a shifted fact_id no longer reds the floor gate."""
    orig = _orig_export()
    # The fresh export's fact ids are shifted (g1/g2/g3 vs f1/f2/f3) but the
    # fact content -- and thus the stable_key -- is unchanged.
    fresh = _fresh_export(fact_id_prefix="g")
    sk_person = stable_key_for_fact(orig.facts_by_id["f1"])
    # The verdict's fact_id no longer exists in the original export (a
    # drifted id), but its stable_key resolves against the fresh export.
    assert "gone_f1" not in orig.facts_by_id
    resolved = {"gone_f1": {"verdict": "correct", "stable_key": sk_person}}

    result = gate.evaluate_gate(orig, fresh, resolved, {})

    assert result.correct_total == 1
    assert result.correct_found == 1
    assert result.correct_lost == 0
    assert result.unknown_facts == 0
    assert result.floor_green is True


def test_migrated_verdict_with_unknown_stable_key_falls_back_to_fact_id():
    """A migrated verdict whose stable_key is absent from the fresh export
    (e.g. the fact itself is now gone) falls back to the original fact_id
    lookup, so an un-shifted fact_id still resolves and the loss is
    classified against the original export's identity keys."""
    orig = _orig_export()
    fresh = _fresh_export(drop_fact=True)  # birth_year fact is gone
    sk_person = stable_key_for_fact(orig.facts_by_id["f1"])
    # stable_key present but the fresh export no longer carries that fact
    # content; the verdict's fact_id still names f1 in the original export.
    resolved = {"f1": {"verdict": "correct", "stable_key": sk_person}}

    result = gate.evaluate_gate(orig, fresh, resolved, {})

    assert result.correct_total == 1
    assert result.correct_found == 0
    assert result.correct_lost == 1
    assert result.losses[0]["reason"] == gate.REASON_FACT_MISSING
    assert result.floor_green is False


def test_recycled_fact_id_with_mismatched_stable_key_is_unknown_fact():
    """A later crawl can recycle an id: ``f1`` still exists but now names
    different content, while the sidecar's record still judges the old
    content.  The stable_key proves the mismatch, so the fact-id fallback
    must refuse it -- counted as an unknown fact, never applied to (or
    scored against) the fact the id now names (INV-03 shape: the verdict
    is refused, the fact and person are untouched)."""
    orig = _orig_export()
    fresh = _fresh_export()
    # Names content that neither export carries: the fresh lookup misses,
    # and f1's own key does not match it either.
    recycled_key = stable_key_for_fact(
        FactEntry(
            "old_f1", "person",
            {"field": "birth_year", "value": "1899"},
            {"id": "p9", "primary_given": "Anna", "primary_surname": "Mustermann"},
        )
    )
    assert recycled_key != stable_key_for_fact(orig.facts_by_id["f1"])
    resolved = {"f1": {"verdict": "correct", "stable_key": recycled_key}}

    result = gate.evaluate_gate(orig, fresh, resolved, {})

    assert result.unknown_facts == 1
    assert result.correct_total == 0
    assert result.incorrect_reported == 0
    assert result.losses == []
    assert result.floor_green is True


def test_unmigrated_verdict_still_resolves_by_fact_id():
    """An un-migrated verdict (no stable_key field) still resolves by its
    original fact_id against the original export -- the pre-change path is
    preserved for records the migration has not yet back-filled."""
    orig = _orig_export()
    fresh = _fresh_export()
    # No stable_key on the record: the fact_id lookup against orig_export is
    # the only resolution path.
    resolved = {"f1": {"verdict": "correct"}}

    result = gate.evaluate_gate(orig, fresh, resolved, {})

    assert result.correct_total == 1
    assert result.correct_found == 1
    assert result.correct_lost == 0
    assert result.floor_green is True


def test_build_export_facts_reads_index_own_state():
    """The present-fact indexer reads a review export's own index into the
    exact-match sets the gate then compares against."""
    fresh_export = SimpleNamespace(
        person_keys={"p1": KA, "p2": KB},
        index={
            "people": [
                {"id": "p1", "facts": [{"field": "birth_year", "value": "1880"}]},
                {"id": "p2", "facts": []},
            ],
            "relationships": [
                {"type": "parent-child", "person_a": "p1", "person_b": "p2"},
            ],
            "marriages": [
                {"person_a": "p1", "person_b": "p2",
                 "facts": [{"field": "marriage_year", "value": "1900"}]},
            ],
        },
    )
    facts = gate.build_export_facts(fresh_export)

    assert facts.person_keys == {KA, KB}
    assert (KA, "birth_year", "1880") in facts.person_facts
    assert (KA, KB) in facts.parent_child_pairs
    assert (gate._sorted_key_pair(KA, KB), "marriage_year", "1900") in facts.marriage_facts


# --- as_counts: the full name-free count dict -------------------------------

def test_as_counts_returns_full_name_free_count_dict():
    """``as_counts`` returns the full name-free count dict -- every expected
    key present, correct values for a synthetic result, and no names or
    non-count fields (losses / recall_details) leaking in (INV-05)."""
    result = gate.GateResult(
        correct_total=5,
        correct_found=4,
        correct_lost=1,
        correct_not_evaluable=0,
        incorrect_reported=2,
        warnings_correct=1,
        warnings_incorrect=0,
        unknown_facts=0,
        recalls_total=3,
        recalls_found=2,
        recalls_open_work=1,
        recalls_failed=0,
    )
    result.losses = [{"fact_id": "f1", "kind": "person", "reason": "fact-missing"}]
    result.recall_details = [{"fact_id": "r1", "outcome": "found", "reason": None}]

    counts = result.as_counts()

    expected = {
        "correct_total": 5,
        "correct_found": 4,
        "correct_lost": 1,
        "correct_not_evaluable": 0,
        "incorrect_reported": 2,
        "warnings_correct": 1,
        "warnings_incorrect": 0,
        "unknown_facts": 0,
        "recalls_total": 3,
        "recalls_found": 2,
        "recalls_open_work": 1,
        "recalls_failed": 0,
    }
    assert counts == expected
    assert set(counts) == set(expected)
    assert all(isinstance(v, int) for v in counts.values())
    # Name-bearing / non-count fields never enter the count dict.
    assert "losses" not in counts
    assert "recall_details" not in counts


def test_as_counts_matches_report_json_counts():
    """``as_counts`` is the same dict ``format_report_json`` writes under
    ``counts`` -- the programmatic surface and the name-bearing report
    cannot drift (the golden-baseline pin reads ``as_counts``)."""
    orig = _orig_export()
    fresh = _fresh_export()
    result = gate.evaluate_gate(orig, fresh, _ALL_CORRECT, {})

    payload = json.loads(
        gate.format_report_json(
            result, orig,
            generated_at="2026-01-01T00:00:00+00:00",
            fresh_index="fresh.json",
            fresh_live_requests=0,
        )
    )

    assert result.as_counts() == payload["counts"]


# --- parse_args / run_and_evaluate: the programmatic surface ---------------

def test_parse_args_exposes_the_cli_surface_with_defaults():
    """``parse_args`` is the extracted CLI surface: required flags land on
    the Namespace and every tunable keeps its documented default, so the
    real-corpus test drives the programmatic path with the same shape the
    CLI exposes."""
    args = gate.parse_args([
        "--index", "orig_review.json",
        "--given", "Anna",
        "--surname", "Mustermann",
        "--contact", "tester@example.com",
        "--output-dir", "tmp_out",
    ])

    assert args.index == "orig_review.json"
    assert args.given == "Anna"
    assert args.surname == "Mustermann"
    assert args.contact == "tester@example.com"
    assert args.output_dir == "tmp_out"
    # Defaults the replay and report depend on.
    assert args.cache_dir == ".odessa_cache"
    assert args.max_tree_search_depth == 2
    assert args.max_generations == 5
    assert args.max_requests == 5000
    assert args.on_miss == "abort"
    assert args.report is None


def test_parse_args_rejects_a_missing_required_flag():
    """Negative path: a required flag left out is a loud argparse failure
    (SystemExit), never a silently defaulted empty index/given/surname."""
    with pytest.raises(SystemExit):
        gate.parse_args(["--given", "Anna", "--surname", "Mustermann"])


def test_run_and_evaluate_composes_replay_load_and_evaluate(monkeypatch):
    """``run_and_evaluate`` is the programmatic path: it drives the replay,
    loads the gate inputs from (original index, fresh index), and returns
    the raw ``evaluate_gate`` result -- no console report, no report JSON."""
    args = SimpleNamespace(
        index="orig_review.json", given="Anna", surname="Mustermann"
    )
    expected = gate.GateResult(correct_total=1, correct_found=1)
    calls = {}

    def fake_run_replay(got_args):
        calls["replay"] = got_args
        return "fresh_review.json", 0

    def fake_load_gate_inputs(orig_index_path, fresh_index_path):
        calls["load"] = (orig_index_path, fresh_index_path)
        return _orig_export(), _fresh_export(), _ALL_CORRECT, {}

    monkeypatch.setattr(gate, "run_replay", fake_run_replay)
    monkeypatch.setattr(gate, "load_gate_inputs", fake_load_gate_inputs)
    monkeypatch.setattr(gate, "evaluate_gate", lambda *a, **k: expected)

    result = gate.run_and_evaluate(args)

    assert result is expected
    assert calls["replay"] is args
    assert calls["load"] == ("orig_review.json", "fresh_review.json")


def test_as_counts_is_all_zeros_for_a_default_result():
    """Boundary: a fresh ``GateResult`` reports a full zero dict (every key
    present, no accidental omission) -- the baseline shape a green run with
    no verdicts compares against."""
    counts = gate.GateResult().as_counts()

    assert len(counts) == 12
    assert set(counts.values()) == {0}


def test_run_and_evaluate_propagates_replay_failure(monkeypatch):
    """Negative path: a replay failure is a loud SystemExit from the
    programmatic path too -- ``run_and_evaluate`` must never swallow it and
    return a green-looking GateResult for a replay that never ran."""
    def fake_run_replay(got_args):
        raise SystemExit(2)

    monkeypatch.setattr(gate, "run_replay", fake_run_replay)

    with pytest.raises(SystemExit):
        gate.run_and_evaluate(
            SimpleNamespace(
                index="orig_review.json", given="Anna", surname="Mustermann"
            )
        )
