"""R083 end-to-end recall-closure proof (M022/S05 T03): a missing-person
recall filed as "sibling of an already-present person" closes to
``now_found`` against a relationship edge the register parser (T02) now
derives -- with zero engine monkeypatching on the closing run.

The proof is honest on both ends:

- The *previous export* is built through the REAL engine seam
  (``crawl.process_search_hit``, queue-less) with the T02 sibling/spouse
  derivation disabled, reproducing exactly what the pre-T02 register
  parser produced: Karl and Gustav (and their three register-mates) are
  all nodes carrying parent-child edges to the shared parents Sterbweiderich
  and Christiana Quellenfeld, but no sibling edge between the children.
  This is written through the REAL ``export_review`` API into
  ``tmp_path`` -- no test reads a gitignored output directory.

- The *before* state is measured by running ``review_harness.run_harness``
  with the derivation still disabled (the pre-T02 engine), which answers
  ``still_missing``.  The *after* state re-runs the same harness with the
  derivation restored (the current engine, T02 active) and answers
  ``now_found``.  The replayed graph is then inspected directly to prove
  the edge is genuinely present -- the recall is not a misfiled report.

Every name below is drawn from ``SYNTHETIC_POOL``
(scripts/scan_personal_data.py), casefolded; no real personal data is
carried.  The fixed-width column grid and Father/Mother cell shapes are
the same as ``tests/test_crawl_recall_relationship.py``.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from odessa_tool import crawl, registers, review_harness, review_replay
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore

_LOG = logging.getLogger("test_crawl_recall_relationship_proof")

_URL = "https://example.invalid/reg_siblings.txt"

# The register replay subjects, in the order the previous run walked them.
# Every subject becomes a node; the shared parents Sterbweiderich and Christiana
# Quellenfeld become nodes via the parent-child facts the register always
# emitted (pre- and post-T02 alike).
_SUBJECTS = [
    ("Karl", "Steinmark"),
    ("Gustav", "Steinmark"),
    ("Heinrich", "Steinmark"),
    ("Wilhelm", "Steinmark"),
    ("Christiana", "Quellenfeld"),
]


def _reg_row(last_first: str, date: str, place: str, father: str, mother: str,
             film: str = "2766533/1 14") -> str:
    """One fixed-width register row on the committed column grid."""
    return f"{last_first:<30}{date:<12}{place:<15}{father:<16}{mother:<25}{film}"


def _reg_doc(rows: list[str]) -> str:
    """A columnar register document (5+ data rows) from fixed-width rows."""
    return (
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
        "\n"
        "Last, First                   Date         Year Place      Father          "
        "Mother                   Film/It\n"
        + "\n".join(rows) + "\n"
    )


# Four Steinmark children share the same parents (Sterbweiderich + Christiana
# Quellenfeld): Karl, Gustav, Heinrich and Wilhelm are therefore siblings.
# Christiana's own row names her father (Peter), so she is a node too.
REG_SIBLINGS_TEXT = _reg_doc([
    _reg_row("Steinmark, Karl", "20 Oct 1904", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Gustav", "18 Jan 1908", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Heinrich", "5 Apr 1902", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Wilhelm", "9 Sep 1906", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Quellenfeld, Christiana", "23 Jun 1881", "Neu Arcis", "Peter", ""),
])


def _no_relationships(document_text: str):
    """The pre-T02 register parser's relationship index: no sibling and no
    spouse derivation.  ``register_candidates`` consumes this as
    ``siblings, spouses_exact, spouses_variant = _relationship_index(...)``,
    so returning three empty dicts leaves the sibling/spouse candidate lists
    empty while the parent-child facts and parent sex facts still emit (they
    never touched the relationship index)."""
    return ({}, {}, {})


def _build_register_graph() -> PersonGraph:
    """Rebuild the graph through the real engine seam (one
    ``crawl.process_search_hit`` call per subject), the same cross-product
    shape ``review_replay.replay_graph`` uses.  Whatever
    ``registers._relationship_index`` resolves to at call time decides
    whether sibling/spouse edges are derived (INV-01: only the subject's
    own edges)."""
    graph = PersonGraph()
    variant_table = load_variant_table()
    for given, surname in _SUBJECTS:
        person = graph.get_or_create_person(given, surname, variant_table, 0)
        crawl.process_search_hit(
            graph, person, given, surname, REG_SIBLINGS_TEXT, _URL, 0,
            config=None, variant_table=variant_table, logger=_LOG, queue=None,
        )
    return graph


def _export_person(index: dict, given: str, surname: str) -> dict:
    return next(
        p for p in index["people"]
        if p["primary_given"] == given and p["primary_surname"] == surname
    )


def _sibling_edge_between(index: dict, a_id: str, b_id: str) -> bool:
    return any(
        rel["type"] == "sibling" and {rel["person_a"], rel["person_b"]} == {a_id, b_id}
        for rel in index["relationships"]
    )


def test_recall_closes_against_a_derived_register_sibling_edge(tmp_path, monkeypatch):
    """The slice demo end to end: a missing-person recall filed as
    "Gustav Steinmark, sibling of Karl Steinmark" is ``still_missing``
    under the pre-T02 register parser (sibling derivation disabled) and
    flips to ``now_found`` under the current engine -- with the replayed
    graph carrying the sibling edge, so the closure is real and not a
    misfiled report."""
    # -- Build the PRE-T02 export: sibling/spouse derivation disabled. ----
    monkeypatch.setattr(registers, "_relationship_index", _no_relationships)
    prev_graph = _build_register_graph()
    index_path = tmp_path / "Steinmark_Karl_review.json"
    documents_dir = tmp_path / "Steinmark_Karl_review_documents"
    export_review(
        prev_graph,
        {_URL: REG_SIBLINGS_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given="Karl",
        subject_surname="Steinmark",
        linked_ids=None,
        review_graphs_dir=None,
    )

    # -- Honesty precondition: both people are present, the edge is not. --
    index = json.loads(index_path.read_text(encoding="utf-8"))
    karl = _export_person(index, "Karl", "Steinmark")
    gustav = _export_person(index, "Gustav", "Steinmark")
    assert karl is not None and gustav is not None, "both siblings must be nodes"
    assert not _sibling_edge_between(index, karl["id"], gustav["id"]), (
        "the pre-T02 export must NOT carry the sibling edge -- the gap is "
        "the edge alone, never the people"
    )

    # -- File the recall through the REAL store API. ----------------------
    store = VerdictStore.for_index(index_path)
    rec = store.record_recall_person(
        given="Gustav", surname="Steinmark", relation="sibling",
        anchor_person_id=karl["id"],
        comment="Gustav is Karl's brother per the register's shared parents",
    )

    # -- Before (pre-T02 parser, still disabled): still_missing. ----------
    before = review_harness.run_harness(index_path)
    before_case = next(c for c in before.cases if c.fact_id == rec["fact_id"])
    assert before_case.status == review_harness.STATUS_STILL_MISSING
    assert before.counts["still_missing"] == 1
    assert before.counts["now_found"] == 0

    # -- After (T02 active): the same recall closes to now_found. ----------
    monkeypatch.undo()
    after = review_harness.run_harness(index_path)
    after_case = next(c for c in after.cases if c.fact_id == rec["fact_id"])
    assert after_case.status == review_harness.STATUS_NOW_FOUND
    assert after_case.reason is None
    assert after.counts["missing"] == 1
    assert after.counts["still_missing"] == 0
    assert after.counts["now_found"] == 1

    # -- The closure is real: the replayed graph carries the edge. ---------
    export = review_harness.load_review_export(index_path)
    replay = review_replay.replay_graph(export)
    karl_key = export.person_keys[karl["id"]]
    gustav_key = export.person_keys[gustav["id"]]
    pair = frozenset((karl_key, gustav_key))
    assert "sibling" in replay.edge_types_by_pair.get(pair, frozenset())
