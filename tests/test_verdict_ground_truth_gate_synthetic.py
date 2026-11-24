"""Tracked-corpus floor gate battery (M067/S01).

The operator's reviewed corpus is gitignored, so the verdict-ground-truth
gate's floor contract could only execute on the machine holding it.  This
battery drives the gate against the *tracked* synthetic corpora under
``tests/fixtures/ground_truth/`` -- no operator corpus, no warm cache and no
crawl -- and pins:

- the green baseline (every judged fact present -> exit 0);
- the red failure path (a judged fact dropped from the replayed export ->
  exit 1) with a name-free ``fields=`` breakdown of what was lost;
- the guarded fusion shape (M067/S02 T01): a same-named pair whose parent
  columns disagree and whose death years conflict is kept SPLIT by the
  conflict guard, so both judged values survive and the gate is GREEN -- the
  always-on proof that the unguarded fusion loss cannot come back;
- the worktree-runnable property: the tracked driver never drives a replay
  and never reads ``odessa_results`` / ``.odessa_cache``;
- the shared evaluation path: both the real-corpus programmatic path and the
  tracked-corpus path call the one ``evaluate_gate``;
- manifest shape/refusal behavior and INV-05 fixture discipline.

INV-05: every name in the fixtures and every assertion here is synthetic
(the committed synthetic pool); no real personal data is touched.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

from scripts import verdict_ground_truth_gate as gate
from scripts.scan_personal_data import SYNTHETIC_POOL

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ground_truth"
_BASELINE = _FIXTURES / "baseline"
_FUSION = _FIXTURES / "fusion_drop"

_REPLAYED_NAME = "Mustermann_Synthetic_replayed_review.json"

# Names and values that live only in the fixture indexes.  None of them may
# appear in the gate's name-free console line (INV-05) -- they must not even
# be substring hits.
_FIXTURE_SECRETS = (
    "Mustermann", "Anna", "Johann", "Emil",
    "1880", "1882", "1905", "1900", "Syntheticville", "example.invalid",
)

# The guarded corpus's own values and names: the fusion pair's death years,
# the parent-column names, and the subject.  All are synthetic-pool values;
# none may reach the name-free line either.
_FUSION_SECRETS = _FIXTURE_SECRETS + (
    "1950", "1919", "1850", "1855", "1856",
    "Bernhard", "Rosina", "Magdalene", "Tannberg", "Rehberg", "Kessler",
)


def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/synthetic/document-fusion-register",
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path: Path, payload: dict) -> None:
    Path(path).write_text(json.dumps(payload), encoding="utf-8")


def _copy_baseline(tmp_path: Path) -> Path:
    """A writable copy of the tracked green baseline (tracked files only)."""
    dest = tmp_path / "corpus"
    dest.mkdir()
    for path in _BASELINE.iterdir():
        shutil.copyfile(path, dest / path.name)
    return dest


def _drop_field(corpus: Path, person_id: str, field: str) -> None:
    path = corpus / _REPLAYED_NAME
    index = _load(path)
    for person in index["people"]:
        if person["id"] == person_id:
            person["facts"] = [f for f in person["facts"] if f["field"] != field]
    _write(path, index)


# --- green baseline -------------------------------------------------------

def test_tracked_baseline_is_green_and_prints_a_name_free_line(capsys):
    """The tracked corpus evaluates green through the production path and
    the one console line carries the corpus id and floor counts only."""
    corpus_id, result = gate.run_tracked_corpus_gate(_BASELINE)

    assert corpus_id == "synthetic-mustermann-baseline-v1"
    assert result.floor_green is True
    assert result.as_counts() == {
        "correct_total": 4,
        "correct_found": 4,
        "correct_lost": 0,
        "correct_not_evaluable": 0,
        "incorrect_reported": 1,
        "warnings_correct": 0,
        "warnings_incorrect": 0,
        "unknown_facts": 0,
        "recalls_total": 0,
        "recalls_found": 0,
        "recalls_open_work": 0,
        "recalls_failed": 0,
    }

    line = gate.format_tracked_corpus_text(corpus_id, result)
    assert line == (
        "ground-truth corpus synthetic-mustermann-baseline-v1: "
        "correct_total=4 found=4 lost=0 fields=none"
    )
    for secret in _FIXTURE_SECRETS:
        assert secret not in line

    # The CLI path exits 0 and emits exactly that line.
    assert gate.main(["--tracked-corpus", str(_BASELINE)]) == 0
    out = capsys.readouterr().out
    assert line in out
    for secret in _FIXTURE_SECRETS:
        assert secret not in out


# --- red path: a judged fact missing from the replayed export ------------

def test_missing_judged_person_fact_reds_the_gate_with_a_field_report(tmp_path, capsys):
    """Dropping one correct-marked person fact exits non-zero and reports
    the lost field by name -- never the person or the value."""
    corpus = _copy_baseline(tmp_path)
    _drop_field(corpus, "q13", "birth_year")

    code = gate.main(["--tracked-corpus", str(corpus)])
    out = capsys.readouterr().out

    assert code == 1
    assert "correct_total=4 found=3 lost=1 fields=birth_year=1" in out
    for secret in _FIXTURE_SECRETS:
        assert secret not in out

    _, result = gate.run_tracked_corpus_gate(corpus)
    assert result.floor_green is False
    assert [loss["reason"] for loss in result.losses] == [gate.REASON_FACT_MISSING]
    assert [loss["field"] for loss in result.losses] == ["birth_year"]


def test_missing_judged_relationship_reports_the_edge_type(tmp_path, capsys):
    """A relationship has no field, so its breakdown label is the edge type
    -- still a shape name, never a person name."""
    corpus = _copy_baseline(tmp_path)
    path = corpus / _REPLAYED_NAME
    index = _load(path)
    index["relationships"] = [
        rel for rel in index["relationships"] if rel["type"] != "parent-child"
    ]
    _write(path, index)

    assert gate.main(["--tracked-corpus", str(corpus)]) == 1
    out = capsys.readouterr().out
    assert "lost=1" in out
    assert "fields=relationship/parent-child=1" in out
    for secret in _FIXTURE_SECRETS:
        assert secret not in out


# --- the tracked guarded shape: the conflict guard keeps both values ----
#
# M067/S01 T02 pinned the red before-state, where a same-named pair kept apart
# only by its recorded parent columns fused under the birth/death-only identity
# key and dropped the younger side's judged death year.  S02 T01 added the
# conflict guard: a parent-insensitive merge is refused when the pair states
# different disambiguating vitals.  The corpus is now the always-on proof that
# the guard keeps the pair split and the gate green.

def test_tracked_fusion_corpus_is_green_after_the_conflict_guard(capsys):
    """The tracked guarded corpus is green through the production gate path.

    Both judged death years survive (the pair stays split), so every
    correct-marked fact is found and the one name-free line reports
    ``lost=0`` -- never a person or a value."""
    corpus_id, result = gate.run_tracked_corpus_gate(_FUSION)

    assert corpus_id == "synthetic-mustermann-fusion-drop-v1"
    assert result.floor_green is True
    assert result.as_counts() == {
        "correct_total": 5,
        "correct_found": 5,
        "correct_lost": 0,
        "correct_not_evaluable": 0,
        "incorrect_reported": 1,
        "warnings_correct": 0,
        "warnings_incorrect": 0,
        "unknown_facts": 0,
        "recalls_total": 0,
        "recalls_found": 0,
        "recalls_open_work": 0,
        "recalls_failed": 0,
    }
    assert result.losses == []

    line = gate.format_tracked_corpus_text(corpus_id, result)
    assert line == (
        "ground-truth corpus synthetic-mustermann-fusion-drop-v1: "
        "correct_total=5 found=5 lost=0 fields=none"
    )
    for secret in _FUSION_SECRETS:
        assert secret not in line

    # The CLI path exits 0 and emits exactly that line.
    assert gate.main(["--tracked-corpus", str(_FUSION)]) == 0
    out = capsys.readouterr().out
    assert line in out
    for secret in _FUSION_SECRETS:
        assert secret not in out


def test_fusion_corpus_replay_keeps_both_sides_death_years():
    """The replayed export is the guarded shape itself: the pair stays two
    nodes, and each side's death year is a winning fact -- the judged value is
    never dropped."""
    _, original, replayed = gate.load_tracked_corpus(_FUSION)

    orig = _load(original)
    replay = _load(replayed)

    def _emils(index):
        return [
            person for person in index["people"]
            if (person["primary_given"], person["primary_surname"])
            == ("Emil", "Mustermann")
        ]

    # Two same-named men in the original export (kept apart by parent columns).
    assert len(_emils(orig)) == 2
    # Both survive the guarded replay.
    split = _emils(replay)
    assert len(split) == 2

    facts_by_node = [
        {fact["field"]: fact["value"] for fact in person["facts"]}
        for person in split
    ]
    assert {facts["death_year"] for facts in facts_by_node} == {"1950", "1919"}
    assert all(facts["birth_year"] == "1880" for facts in facts_by_node)
    # Each death year is a winning fact on its own node.
    for person, facts in zip(split, facts_by_node):
        winner_values = {
            statement["value"] for statement in person["statements"]
            if statement["field"] == "death_year" and statement["winner"]
        }
        assert winner_values == {facts["death_year"]}


def test_the_conflict_guard_keeps_the_judged_pair_split():
    """Pin the guarded behaviour on the CURRENT implementation, not only on a
    hand-written file: drive the tracked original export's two Emil mentions
    through the production identity seam -- ``resolve_identity_suffix`` then
    the third-parent conflict guard (which now receives the fact's death/sex
    data) -- and assert the pair stays split with both death years.

    This is the S02 counterpart of S01's ``test_the_current_merge_seam_fuses_
    the_judged_pair``: the same seam, the flipped expectation."""
    _, original, replayed = gate.load_tracked_corpus(_FUSION)
    index = _load(original)
    variant_table = load_variant_table()

    by_id = {person["id"]: person for person in index["people"]}
    emils = [
        person for person in index["people"]
        if (person["primary_given"], person["primary_surname"])
        == ("Emil", "Mustermann")
    ]
    assert len(emils) == 2
    stated = [
        {fact["field"]: fact["value"] for fact in person["facts"]}
        for person in emils
    ]

    def _parents(child_id: str) -> list[str]:
        return [
            rel["person_a"] for rel in index["relationships"]
            if rel["type"] == "parent-child" and rel["person_b"] == child_id
        ]

    graph = PersonGraph()

    def _route(person_id: str, values: dict) -> object:
        suffix = graph.resolve_identity_suffix(
            "Emil", "Mustermann", variant_table,
            values.get("birth_year"), values.get("birth_place"),
            values.get("death_year"), values.get("death_place"),
        )
        node = graph.get_or_create_person(
            "Emil", "Mustermann", variant_table, 1, identity_suffix=suffix,
        )
        graph.merge_person_attrs(
            node.id,
            birth_year=values.get("birth_year"),
            birth_place=values.get("birth_place"),
            death_year=values.get("death_year"),
            death_place=values.get("death_place"),
            sex=values.get("sex"),
        )
        return node

    # First document: the elder Emil, with the recorded parent pair.
    elder = _route(emils[0]["id"], stated[0])
    for parent_id in _parents(emils[0]["id"]):
        parent = by_id[parent_id]
        parent_node = graph.get_or_create_person(
            parent["primary_given"], parent["primary_surname"], variant_table, 0,
        )
        graph.add_relationship(Relationship(
            type="parent-child", person_a=parent_node.id, person_b=elder.id,
            confidence=0.9, evidence=_evidence(),
        ))

    # Second document: the younger Emil, whose own parent pair differs.
    # The pair is positive evidence of a second family, which is exactly
    # where crawl's fact loop asks the conflict guard.
    suffix = graph.resolve_identity_suffix(
        "Emil", "Mustermann", variant_table,
        stated[1].get("birth_year"), stated[1].get("birth_place"),
        stated[1].get("death_year"), stated[1].get("death_place"),
    )
    assert suffix is None, "birth data agrees; the plain resolve path fuses"
    younger_parent_nodes = []
    for parent_id in _parents(emils[1]["id"]):
        parent = by_id[parent_id]
        younger_parent_nodes.append(
            graph.get_or_create_person(
                parent["primary_given"], parent["primary_surname"],
                variant_table, 0,
            )
        )
    candidate = graph.resolve_child_identity_suffix_for_parent_conflict(
        "Emil", "Mustermann", variant_table, younger_parent_nodes[-1].id,
        stated[1].get("birth_year"), stated[1].get("birth_place"),
        parent_pair_ids=tuple(node.id for node in younger_parent_nodes),
    )
    assert candidate is not None, "a different complete parent pair must split"
    assert candidate.startswith("parents-")
    suffix = candidate
    assert suffix is not None, "the conflict guard must refuse the fusion"
    younger = graph.get_or_create_person(
        "Emil", "Mustermann", variant_table, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(
        younger.id,
        birth_year=stated[1].get("birth_year"),
        birth_place=stated[1].get("birth_place"),
        death_year=stated[1].get("death_year"),
        death_place=stated[1].get("death_place"),
        sex=stated[1].get("sex"),
    )

    emil_nodes = [
        person for person in graph._people.values()
        if (person.primary_given, person.primary_surname) == ("Emil", "Mustermann")
    ]
    assert len(emil_nodes) == 2, (
        "the conflict guard must keep the pair split; the unguarded seam "
        "collapsed it to one node and dropped the younger death year"
    )
    assert {person.death_year for person in emil_nodes} == {"1950", "1919"}
    assert elder.id != younger.id

    # The tracked replayed index IS this implementation's output for the pair:
    # the fixture cannot drift into a hand-drawn shape without the derivation
    # and the tracked export disagreeing here.
    replayed_emils = [
        person for person in _load(replayed)["people"]
        if (person["primary_given"], person["primary_surname"])
        == ("Emil", "Mustermann")
    ]
    assert len(replayed_emils) == 2
    tracked_facts = {
        (
            person["primary_given"], person["primary_surname"],
            fact["field"], fact["value"],
        )
        for person in replayed_emils
        for fact in person["facts"]
    }
    derived_facts = {
        (
            person.primary_given, person.primary_surname,
            field, getattr(person, field),
        )
        for person in emil_nodes
        for field in ("birth_year", "birth_place", "death_year", "death_place", "sex")
        if getattr(person, field)
    }
    assert derived_facts == tracked_facts


# --- worktree-runnable: no operator corpus, no warm cache ----------------

def test_tracked_gate_never_drives_a_replay_or_reads_operator_state(tmp_path, monkeypatch):
    """The tracked driver must run from a bare directory: no replay, no
    ``odessa_results`` discovery, no ``.odessa_cache`` read/write."""
    corpus = _copy_baseline(tmp_path)
    monkeypatch.chdir(tmp_path)

    def _boom(*_args, **_kwargs):
        raise AssertionError(
            "the tracked-corpus gate must never drive a replay: a fresh clone "
            "has no warm cache, so the tracked replayed index IS the replay shape"
        )

    monkeypatch.setattr(gate, "run_replay", _boom)

    corpus_id, result = gate.run_tracked_corpus_gate(corpus)

    assert corpus_id == "synthetic-mustermann-baseline-v1"
    assert result.floor_green is True
    assert not (tmp_path / ".odessa_cache").exists()
    assert not (tmp_path / "odessa_results").exists()


def test_tracked_corpus_sidecar_names_facts_the_original_export_carries():
    """Fixture integrity: every judged sidecar record resolves to a fact in
    the tracked original index, so the corpus cannot silently lose its teeth
    to an id drift."""
    _, original, replayed = gate.load_tracked_corpus(_BASELINE)

    orig_export, fresh_export, resolved, recalls = gate.load_gate_inputs(
        original, replayed
    )

    assert orig_export.index["schema_version"] == 2
    assert recalls == {}
    assert len(resolved) == 5
    assert set(resolved) <= set(orig_export.facts_by_id)
    # The replayed export deliberately carries shifted ids: no fact id is
    # shared, so the green baseline is matched through the stable_key tier.
    assert set(orig_export.facts_by_id).isdisjoint(fresh_export.facts_by_id)


# --- one evaluation path for both corpora --------------------------------

def test_both_corpora_go_through_the_one_evaluation_path(tmp_path, monkeypatch):
    """Integration closure: the tracked driver and the operator path both
    call ``evaluate_gate`` -- the comparison is never re-implemented."""
    calls = []
    real_evaluate = gate.evaluate_gate

    def spy(orig_export, fresh_export, resolved, recalls):
        calls.append(orig_export.index_path)
        return real_evaluate(orig_export, fresh_export, resolved, recalls)

    monkeypatch.setattr(gate, "evaluate_gate", spy)

    gate.run_tracked_corpus_gate(_BASELINE)
    assert len(calls) == 1

    _, original, replayed = gate.load_tracked_corpus(_BASELINE)
    # The real-corpus programmatic path, with only the replay driving stubbed
    # (the warm cache it needs is operator state a clone does not hold).
    monkeypatch.setattr(gate, "run_replay", lambda _args: (replayed, 0))
    result = gate.run_and_evaluate(
        SimpleNamespace(index=original, given="Anna", surname="Mustermann")
    )

    assert len(calls) == 2
    assert calls[0] == calls[1] == original
    assert result.floor_green is True


# --- manifest shape and refusal behavior ---------------------------------

def test_missing_manifest_is_a_loud_clean_exit(tmp_path, capsys):
    """No manifest means no corpus: exit 2 with a stderr error, never a
    green-looking run."""
    assert gate.main(["--tracked-corpus", str(tmp_path)]) == 2
    assert "error" in capsys.readouterr().err.lower()


def test_manifest_refuses_a_reference_that_escapes_the_corpus(tmp_path):
    """A tracked corpus is self-contained: an absolute or parent-climbing
    file reference is a malformed manifest, refused loudly."""
    corpus = _copy_baseline(tmp_path)
    manifest_path = corpus / gate.TRACKED_CORPUS_MANIFEST
    manifest = _load(manifest_path)
    manifest["original_index"] = "../elsewhere_review.json"
    _write(manifest_path, manifest)

    with pytest.raises(ValueError, match="bare sibling"):
        gate.load_tracked_corpus(corpus)


def test_tracked_corpus_flag_is_mutually_exclusive_with_replay_flags():
    """The two modes have different input contracts; mixing them is a
    loud argparse failure rather than a silently chosen one."""
    with pytest.raises(SystemExit):
        gate.parse_args(
            [
                "--tracked-corpus", str(_BASELINE),
                "--index", "orig_review.json",
            ]
        )


# --- INV-05 fixture discipline -------------------------------------------


def _tracked_corpus_dirs() -> list[Path]:
    """Every tracked corpus directory (one holding a corpus manifest)."""
    return sorted(
        path.parent
        for path in _FIXTURES.glob(f"*/{gate.TRACKED_CORPUS_MANIFEST}")
    )


def test_tracked_corpus_set_is_deliberate():
    """The tracked corpus set is a conscious list: a new corpus (and its
    green/red role) cannot appear without updating this battery."""
    assert [path.name for path in _tracked_corpus_dirs()] == ["baseline", "fusion_drop"]

    baseline_id, _, _ = gate.load_tracked_corpus(_BASELINE)
    fusion_id, _, _ = gate.load_tracked_corpus(_FUSION)
    assert baseline_id != fusion_id
    # One corpus proves the floor can be green; the other pins the guarded
    # fusion shape (the conflict guard keeps the pair split, so it is green
    # too -- the red path is proved separately by the drop-a-fact battery).
    # Both are needed, so neither may be dropped.
    assert gate.run_tracked_corpus_gate(_BASELINE)[1].floor_green is True
    assert gate.run_tracked_corpus_gate(_FUSION)[1].floor_green is True


def test_tracked_corpora_use_only_synthetic_pool_names():
    """Every name in every tracked corpus is in the committed synthetic pool,
    and no fixture file mentions the gitignored operator corpus."""
    for corpus_dir in _tracked_corpus_dirs():
        _, original, replayed = gate.load_tracked_corpus(corpus_dir)

        for index_path in (original, replayed):
            index = _load(index_path)
            for person in index["people"]:
                assert person["primary_surname"].casefold() in SYNTHETIC_POOL
                assert person["primary_given"].casefold() in SYNTHETIC_POOL

        for path in corpus_dir.iterdir():
            assert "odessa_results" not in path.read_text(encoding="utf-8")
