"""M036/S02 recall replay-acceptance proof: a child named only in a
parent's register row flips from ``still_missing`` to ``now_found``.

S01 made ``registers.register_candidates`` emit a ``register_child``
parent-child candidate when the crawl subject appears as a row's Father or
Mother cell -- the child named only in a parent's register row, never in a
row of its own.  ``tests/test_crawl_register_child.py`` proves that at the
crawl level; this suite proves the recall-level claim the milestone is
actually accepted on, mirroring the R083 sibling/spouse closure proof in
``tests/test_crawl_recall_relationship_proof.py``.

The proof is honest on both ends:

- The *previous export* is built through the REAL engine seam
  (``crawl.process_search_hit``, queue-less) with S01's parent->child
  derivation disabled, reproducing exactly what the pre-S01 register
  parser produced: the two parents are nodes (Sterbweiderich is the replayed
  subject, Christiana is minted by the register's spouse derivation), but
  their children -- including Lydia, the recall target -- are not.  It is
  written through the REAL ``export_review`` API into ``tmp_path``; no
  test reads a gitignored output directory.

- The *before* state is measured by running ``review_harness.run_harness``
  with the derivation still disabled (the pre-S01 engine), which answers
  ``still_missing``.  The *after* state re-runs the same harness with the
  derivation restored (the current engine, S01 active) and answers
  ``now_found``.  The replayed graph is then inspected directly -- the
  MEM402 convention, because ``now_found`` alone does not prove the edge
  is genuinely stored -- and must carry parent-child edges from BOTH
  parents to the child.

Every name below is drawn from ``SYNTHETIC_POOL``
(``scripts/scan_personal_data.py``), casefolded; no real personal data is
carried.  The motivating real-world recall shape (a child filed as
missing whose only trace is a parent's register row) is described
name-free.  The fixed-width column grid and Father/Mother cell shapes are
the same as ``tests/test_crawl_recall_relationship.py``.
"""

from __future__ import annotations

import json
import logging

from odessa_tool import crawl, registers, review_harness, review_replay
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table, person_identity_key
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore

_LOG = logging.getLogger("test_crawl_register_child_proof")

_URL = "https://example.invalid/reg_children_proof.txt"

# The register replay subjects: the two parents, each of whom occurs only
# in the Father/Mother cells and never in a name row of its own.
_SUBJECTS = [
    ("Sterbweiderich", "Steinmark"),
    ("Christiana", "Quellenfeld"),
]

_RECALL_TARGET = ("Lydia", "Steinmark")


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


# Five children of Sterbweiderich Steinmark + Christiana Quellenfeld.  NEITHER
# parent has a name row: both occur only in the Father/Mother cells, which
# is exactly the shape the parent->child derivation exists for.
REG_CHILDREN_TEXT = _reg_doc([
    _reg_row("Steinmark, Lydia", "20 Oct 1904", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Magdalene", "18 Jan 1908", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Pauline", "25 Oct 1909", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Emma", "3 Jul 1910", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
    _reg_row("Steinmark, Otto", "9 Sep 1906", "Neu Arcis", "Sterbweiderich",
             "Quellenfeld, Christiana"),
])


def _build_register_graph() -> PersonGraph:
    """Rebuild the graph through the real engine seam (one
    ``crawl.process_search_hit`` call per subject, queue-less) -- the same
    cross-product shape ``review_replay.replay_graph`` uses.  Whatever
    ``registers.register_candidates`` resolves to at call time decides
    whether the parent->child edges are derived (INV-01: only the
    subject's own children)."""
    graph = PersonGraph()
    variant_table = load_variant_table()
    for given, surname in _SUBJECTS:
        person = graph.get_or_create_person(given, surname, variant_table, 0)
        crawl.process_search_hit(
            graph, person, given, surname, REG_CHILDREN_TEXT, _URL, 0,
            config=None, variant_table=variant_table, logger=_LOG, queue=None,
        )
    return graph


def _export_person(index: dict, given: str, surname: str):
    """The exported person entry with this name, or None."""
    return next(
        (p for p in index["people"]
         if p["primary_given"] == given and p["primary_surname"] == surname),
        None,
    )


def test_recall_closes_against_a_derived_register_child_edge(tmp_path, monkeypatch):
    """The slice demo end to end: a missing-person recall filed as
    "Lydia Steinmark, child of Sterbweiderich Steinmark" is ``still_missing``
    under the pre-S01 register parser (parent->child derivation disabled)
    and flips to ``now_found`` under the current engine -- with the
    replayed graph carrying parent-child edges from BOTH parents, so the
    closure is real and not a misfiled report."""
    # -- Reproduce the pre-S01 engine: drop only register_child candidates
    # while keeping register_spouse (so Christiana still becomes a node).
    # ``extract_relatives`` re-imports ``register_candidates`` at call
    # time, so this patch is picked up by the whole-graph replay.  No
    # ``cache_clear()`` is needed: the wrapper filters candidates, it does
    # not change the ``_relationship_index``/``_parse_rows`` memoized
    # values.
    _real_register_candidates = registers.register_candidates

    def _without_child_derivation(document_text, given, surname, url, **kwargs):
        result = _real_register_candidates(document_text, given, surname, url, **kwargs)
        result.candidates = [
            c for c in result.candidates if c.pattern_name != "register_child"
        ]
        return result

    monkeypatch.setattr(registers, "register_candidates", _without_child_derivation)

    # -- Build the PRE-S01 export through the real engine seam + writer. ---
    prev_graph = _build_register_graph()
    index_path = tmp_path / "Steinmark_Sterbweiderich_review.json"
    documents_dir = tmp_path / "Steinmark_Sterbweiderich_review_documents"
    export_review(
        prev_graph,
        {_URL: REG_CHILDREN_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given="Sterbweiderich",
        subject_surname="Steinmark",
        linked_ids=None,
        review_graphs_dir=None,
    )

    # -- Honesty precondition: both parents are present, the child is not. -
    index = json.loads(index_path.read_text(encoding="utf-8"))
    Sterbweiderich = _export_person(index, "Sterbweiderich", "Steinmark")
    christiana = _export_person(index, "Christiana", "Quellenfeld")
    assert Sterbweiderich is not None, "the replayed subject must be a node"
    assert christiana is not None, "the register's spouse derivation must mint the other parent"
    assert _export_person(index, *_RECALL_TARGET) is None, (
        "the pre-S01 export must NOT carry the child -- the gap is the "
        "parent->child derivation alone, never the parents"
    )

    # -- File the recall through the REAL store API. -----------------------
    store = VerdictStore.for_index(index_path)
    rec = store.record_recall_person(
        given="Lydia", surname="Steinmark", relation="child",
        anchor_person_id=Sterbweiderich["id"],
        comment="Lydia is Sterbweiderich's child per the register's Father cell",
    )

    # -- Before (pre-S01 parser, still disabled): still_missing. -----------
    before = review_harness.run_harness(index_path)
    before_case = next(c for c in before.cases if c.fact_id == rec["fact_id"])
    assert before_case.status == review_harness.STATUS_STILL_MISSING
    assert before.counts["still_missing"] == 1
    assert before.counts["now_found"] == 0

    # -- After (S01 active): the same recall closes to now_found. ----------
    monkeypatch.undo()
    after = review_harness.run_harness(index_path)
    after_case = next(c for c in after.cases if c.fact_id == rec["fact_id"])
    assert after_case.status == review_harness.STATUS_NOW_FOUND
    assert after_case.reason is None
    assert after.counts["missing"] == 1
    assert after.counts["still_missing"] == 0
    assert after.counts["now_found"] == 1

    # -- The closure is real: the replayed graph carries edges from BOTH
    # parents (MEM402: ``now_found`` alone is not enough).
    export = review_harness.load_review_export(index_path)
    replay = review_replay.replay_graph(export)
    lydia_key = person_identity_key("Lydia", "Steinmark", export.variant_table)
    Sterbweiderich_key = export.person_keys[Sterbweiderich["id"]]
    christiana_key = export.person_keys[christiana["id"]]

    assert (Sterbweiderich_key, lydia_key) in replay.parent_child_pairs, (
        "the Father cell must derive the parent-child edge"
    )
    assert (christiana_key, lydia_key) in replay.parent_child_pairs, (
        "the Mother cell must derive the parent-child edge independently"
    )
