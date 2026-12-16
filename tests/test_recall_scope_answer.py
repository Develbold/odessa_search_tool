"""The out-of-scope recall answer class (M093/S03, REPORT_SCHEMA_VERSION 5).

A recall report names a person the review knows is missing from the export.
Under the blood-eligibility gate a third answer exists beside "still missing"
and "now found": the gated crawl was never allowed to search that name, so
"the engine did not derive them" is not evidence about the engine.  These
tests pin SPEC section 9 and 13.3:

- the answer class and its exact reason text, for both recall shapes;
- the counting rule (``recall_out_of_scope`` is the out-of-scope subset of
  ``missing`` and never increments ``still_missing``);
- the ungated/legacy case (no scope supplied) keeps the pre-gate answers
  byte-identically, so the class cannot appear by being labelled.

The scope itself is the documented run recipe: ``kinship.blood_scope_ids``
over the harness's own replay graph, rooted at the export's recorded subject,
then mapped person-id -> identity key through ``replay.person_keys``.  The
replay is replaced by a small in-memory graph so the test exercises the
answer class, not the extraction pipeline.

Every name below is drawn from ``scripts/scan_personal_data.py``'s
``SYNTHETIC_POOL`` (INV-05); nothing here touches the network or the cache.
"""

from __future__ import annotations

import json
import types
from pathlib import Path

from odessa_tool import kinship
from odessa_tool import review_harness as rh
from odessa_tool import review_replay
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table, person_identity_key
from odessa_tool.review_verdicts import VerdictStore

VARIANTS = load_variant_table()
DOC_URL = "https://example.invalid/synthetic-scope-answer.txt"

_ROOT_ID = "P1"
_OUT_OF_SCOPE_GIVEN = "Sophie"
_OUT_OF_SCOPE_SURNAME = "Heidekamp"


# ---------------------------------------------------------------------------
# Fixtures: a minimal ring plus a hand-built review export
# ---------------------------------------------------------------------------

def _person(graph: PersonGraph, given: str, surname: str):
    return graph.get_or_create_person(given, surname, VARIANTS, 0)


def _edge(graph: PersonGraph, person_a, person_b, rel_type: str) -> None:
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=person_a.id,
        person_b=person_b.id,
        confidence=0.9,
        evidence=Evidence(
            document_url=DOC_URL,
            search_name="",
            category="",
            snippet_text="synthetic fixture edge",
            pattern_name="synthetic",
        ),
    ))


def _scope_graph() -> tuple[PersonGraph, dict[str, object]]:
    """The minimal ring: blood line plus one affinal spouse and her parents.

    The reported missing person is absent from the graph entirely, so under
    the gate they are out of scope by construction.
    """
    graph = PersonGraph()
    people = {
        "root": _person(graph, "Lydia", "Steinmark"),
        "father": _person(graph, "Jakob", "Steinmark"),
        "mother": _person(graph, "Anna", "Farnwald"),
        "spouse": _person(graph, "Adele", "Tannberg"),
        "spouse_father": _person(graph, "Gustav", "Moosbeck"),
    }
    _edge(graph, people["father"], people["root"], "parent-child")
    _edge(graph, people["mother"], people["root"], "parent-child")
    _edge(graph, people["root"], people["spouse"], "spouse")
    _edge(graph, people["spouse_father"], people["spouse"], "parent-child")
    return graph, people


def _stub_replay(monkeypatch, graph: PersonGraph) -> types.SimpleNamespace:
    """Replace the whole-graph replay with the in-memory ring.

    Only the attributes the recall classification reads are populated; the
    stub is returned so the test can map ids to keys exactly the way the
    documented caller recipe does.
    """
    replay = types.SimpleNamespace(
        graph=graph,
        person_keys={
            person.id: person_identity_key(
                person.primary_given, person.primary_surname, VARIANTS,
            )
            for person in graph.people()
        },
        corpus_readability=frozenset(),
        parent_child_pairs=frozenset(),
        edge_types_by_pair={},
    )
    monkeypatch.setattr(review_replay, "replay_graph", lambda export: replay)
    return replay


def _export(tmp_path: Path) -> types.SimpleNamespace:
    """A hand-built export carrying one person: the recorded subject."""
    index = {
        "schema_version": 1,
        "subject": {"given": "Lydia", "surname": "Steinmark"},
        "documents_dir": "docs",
        "people": [{
            "id": _ROOT_ID,
            "primary_given": "Lydia",
            "primary_surname": "Steinmark",
            "facts": [],
        }],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }
    index_path = tmp_path / "scope_answer_review.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    return types.SimpleNamespace(index=index, index_path=index_path)


def _file_recalls(export) -> dict[str, dict]:
    """File both recall shapes through the REAL store API.

    - unanchored: a person the export and the replay both lack;
    - anchored: the same person asserted as a sibling of the export's
      subject, so the edge cannot exist either.
    """
    store = VerdictStore.for_index(export.index_path)
    unanchored = store.record_recall_person(
        given=_OUT_OF_SCOPE_GIVEN, surname=_OUT_OF_SCOPE_SURNAME,
        comment="unanchored out-of-scope probe",
    )
    anchored = store.record_recall_person(
        given=_OUT_OF_SCOPE_GIVEN, surname=_OUT_OF_SCOPE_SURNAME,
        relation="sibling", anchor_person_id=_ROOT_ID,
        comment="anchored out-of-scope probe",
    )
    return {"unanchored": unanchored, "anchored": anchored}


def _scope_for(export, replay) -> frozenset:
    """The documented run recipe: ring ids from the replay graph rooted at
    the export's recorded subject, mapped id -> identity key."""
    subject = export.index["subject"]
    root_key = person_identity_key(subject["given"], subject["surname"], VARIANTS)
    roots = [
        person_id for person_id, key in replay.person_keys.items()
        if key == root_key
    ]
    assert len(roots) == 1, "the replayed graph must hold exactly one subject"
    ring = kinship.blood_scope_ids(replay.graph, roots[0])
    return frozenset(replay.person_keys[person_id] for person_id in ring)


def _case(report, fact_id: str):
    return next(case for case in report.cases if case.fact_id == fact_id)


# ---------------------------------------------------------------------------
# 1. Both recall shapes answer out_of_scope with the pinned reason
# ---------------------------------------------------------------------------

def test_out_of_scope_recall_answers_out_of_scope(monkeypatch, tmp_path):
    """An unanchored and an anchored report whose identity lies outside the
    supplied scope both answer ``out_of_scope`` (never still_missing) with
    the pinned reason text."""
    graph, _people = _scope_graph()
    replay = _stub_replay(monkeypatch, graph)
    export = _export(tmp_path)
    recalls = _file_recalls(export)
    scope = _scope_for(export, replay)

    reported_key = person_identity_key(
        _OUT_OF_SCOPE_GIVEN, _OUT_OF_SCOPE_SURNAME, VARIANTS,
    )
    assert reported_key not in scope, "the fixture's missing person must be out of scope"

    report = rh.run_harness(export.index_path, scope=scope)

    for shape in ("unanchored", "anchored"):
        case = _case(report, recalls[shape]["fact_id"])
        assert case.status == rh.STATUS_OUT_OF_SCOPE
        assert case.reason == rh.REASON_OUT_OF_SCOPE == "out of scope (not searched)"
        assert case.status != rh.STATUS_STILL_MISSING
        assert case.verdict == "missing" and case.kind == "recall"

    # The human and JSON report forms both carry the new status.
    human = rh.format_report(report)
    assert human.count("-> out_of_scope (out of scope (not searched))") == 2
    payload = json.loads(rh.format_json(report))
    assert payload["schema_version"] == 5
    assert {case["status"] for case in payload["cases"]} == {rh.STATUS_OUT_OF_SCOPE}


# ---------------------------------------------------------------------------
# 2. The new count is the out-of-scope subset of `missing`
# ---------------------------------------------------------------------------

def test_out_of_scope_recall_is_never_counted_as_still_missing(monkeypatch, tmp_path):
    """``recall_out_of_scope`` moves the cases out of ``still_missing``;
    ``missing`` still counts every live recall exactly once."""
    graph, _people = _scope_graph()
    replay = _stub_replay(monkeypatch, graph)
    export = _export(tmp_path)
    _file_recalls(export)
    scope = _scope_for(export, replay)

    ungated = rh.run_harness(export.index_path)
    gated = rh.run_harness(export.index_path, scope=scope)

    # Ungated: today's answers stand -- both cases are still_missing.
    assert ungated.counts["missing"] == 2
    assert ungated.counts["still_missing"] == 2
    assert ungated.counts["recall_out_of_scope"] == 0

    # Gated: the same two reports are the out-of-scope subset, and
    # still_missing is not incremented for them.
    assert gated.counts["missing"] == 2, "missing counts every live recall once"
    assert gated.counts["recall_out_of_scope"] == 2
    assert gated.counts["still_missing"] == 0
    assert gated.counts["now_found"] == 0
    assert gated.counts["unreplayable"] == 0

    # The count rides the JSON schema (format_json emits counts verbatim).
    payload = json.loads(rh.format_json(gated))
    assert payload["counts"]["recall_out_of_scope"] == 2
    assert payload["counts"]["still_missing"] == 0


# ---------------------------------------------------------------------------
# 3. An ungated run never emits the class
# ---------------------------------------------------------------------------

def test_ungated_run_never_emits_the_out_of_scope_class(monkeypatch, tmp_path):
    """With no scope supplied -- the ungated/legacy case -- the same reports
    keep their pre-gate answers, and an explicit ``scope=None`` is
    byte-identical to omitting it."""
    graph, _people = _scope_graph()
    _stub_replay(monkeypatch, graph)
    export = _export(tmp_path)
    recalls = _file_recalls(export)

    omitted = rh.run_harness(export.index_path)
    explicit_none = rh.run_harness(export.index_path, scope=None)

    assert rh.format_json(omitted) == rh.format_json(explicit_none)
    assert all(case.status != rh.STATUS_OUT_OF_SCOPE for case in omitted.cases)
    for shape in ("unanchored", "anchored"):
        case = _case(omitted, recalls[shape]["fact_id"])
        assert case.status == rh.STATUS_STILL_MISSING
        assert case.reason is None
    assert omitted.counts["recall_out_of_scope"] == 0
    assert omitted.counts["still_missing"] == 2
