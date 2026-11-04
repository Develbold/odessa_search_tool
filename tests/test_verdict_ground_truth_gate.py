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

from types import SimpleNamespace

from odessa_tool.normalization import PersonKey, VariantTable
from odessa_tool.review_harness import FactEntry

from scripts import verdict_ground_truth_gate as gate


# --- synthetic identity keys (INV-05: synthetic names only) ----------------

KA = PersonKey("anna", "mustermann")    # person A: Anna Mustermann
KB = PersonKey("johann", "mustermann")  # person B: Johann Mustermann

_EMPTY_VARIANTS = VariantTable({}, {}, {})


def _orig_export() -> SimpleNamespace:
    """A synthetic original review export carrying three correct-marked
    facts: a person vital fact (birth year), a parent-child relationship,
    and a marriage fact (marriage year)."""
    return SimpleNamespace(
        person_keys={"p1": KA, "p2": KB},
        variant_table=_EMPTY_VARIANTS,
        facts_by_id={
            "f1": FactEntry(
                "f1", "person",
                {"field": "birth_year", "value": "1880"},
                {"id": "p1"},
            ),
            "f2": FactEntry(
                "f2", "relationship",
                {},
                {"type": "parent-child", "person_a": "p1", "person_b": "p2"},
            ),
            "f3": FactEntry(
                "f3", "marriage",
                {"field": "marriage_year", "value": "1900"},
                {"person_a": "p1", "person_b": "p2"},
            ),
        },
    )


def _fresh_facts(*, drop_fact: bool = False, drop_person: bool = False) -> gate.ExportFacts:
    """A synthetic replayed export.  By default it holds every correct
    fact; ``drop_fact`` removes the birth-year fact (fact-missing),
    ``drop_person`` removes person A entirely (stale/person-absent)."""
    person_keys = {KA, KB}
    if drop_person:
        person_keys = {KB}
    person_facts = {(KA, "birth_year", "1880")}
    if drop_fact or drop_person:
        person_facts = set()
    parent_child_pairs = {(KA, KB)}
    marriage_pair = gate._sorted_key_pair(KA, KB)
    if drop_person:
        parent_child_pairs = set()
        marriage_pair = None
    marriage_facts = set()
    marriage_pairs = set()
    if not drop_person:
        marriage_facts = {(marriage_pair, "marriage_year", "1900")}
        marriage_pairs = {marriage_pair}
    return gate.ExportFacts(
        person_keys=person_keys,
        person_facts=person_facts,
        parent_child_pairs=parent_child_pairs,
        symmetric_pairs=set(),
        marriage_facts=marriage_facts,
        marriage_pairs=marriage_pairs,
    )


_ALL_CORRECT = {"f1": {"verdict": "correct"}, "f2": {"verdict": "correct"},
                "f3": {"verdict": "correct"}}


# --- zero-loss (green) direction -------------------------------------------

def test_zero_loss_evaluates_green():
    """A complete correct-marked set with all facts present must pass the
    floor gate: every fact found, zero lost, floor_green True."""
    orig = _orig_export()
    fresh = _fresh_facts()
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
    fresh = _fresh_facts(drop_fact=True)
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
    fresh = _fresh_facts(drop_person=True)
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
    fresh = _fresh_facts()
    resolved = dict(_ALL_CORRECT)
    resolved["f9"] = {"verdict": "incorrect"}  # an id the export lacks -> ignored
    resolved["f2"] = {"verdict": "incorrect"}  # re-mark f2 as incorrect
    result = gate.evaluate_gate(orig, fresh, resolved, {})

    assert result.incorrect_reported == 1  # f2, the only real fact marked incorrect
    assert result.correct_total == 2        # f1 + f3 remain correct
    assert result.correct_lost == 0
    assert result.floor_green is True


# --- current-iteration recall gate (soft) -----------------------------------

def test_person_recall_found_and_open_work():
    """A person-kind recall is found when the identity key is present, and
    open-work when still absent; never reds."""
    orig = _orig_export()
    fresh = _fresh_facts()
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
    fresh = _fresh_facts()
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
