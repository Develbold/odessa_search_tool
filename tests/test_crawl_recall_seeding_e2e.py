"""End-to-end recall-loop proof (D076, S03 T03): the found-person loop
through the real entry points, not only run_crawl's seam.

Three tests, all offline -- the transport is stubbed at the crawl module
seam (tests/test_crawl_budget.py's monkeypatch pattern), every name is a
synthetic-pool name (INV-05), and every artifact lives in tmp_path:

1. Found-person loop at run_crawl level: a live person recall names a
   person documents do find -- the seed is searched by name, its own
   document supplies the birth data plus the parent-child rows that weld
   the identity to the root's family, and the real export_review index
   carries the person entry with the identity, the facts and the seed
   note.
2. Re-run consumption through the REAL cli.main (tests/test_cli.py's
   confirm_robots_disclosure monkeypatch, tests/test_review_export_e2e.py's
   review-format run): run 1 writes the review index into --output-dir;
   the recall is filed against that index with the real VerdictStore API
   (VerdictStore.for_index); run 2 with the SAME root and dir consumes
   its own sidecar, searches the recalled name, and the regenerated
   review index carries the recalled person with facts -- the offline
   proof of "re-run in an export dir consumes its own sidecar, zero
   operator steps".
3. Negative, through the same cli path: a cleared report seeds nothing --
   the reviewer clearing the recall is the loop's completion signal.
"""

from __future__ import annotations

import json

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore
import logging

_LOG = logging.getLogger("test_crawl_recall_seeding_e2e")

_ROOT = ("Wilhelm", "Gruneberg")
_RECALLED = ("Pauline", "Gruneberg")

_FGS_URL = "https://example.invalid/e2e_fgs.txt"
# The root family's sheet as the reviewed export's documents hold it: no
# Pauline row -- she is the missing person the reviewer recalls from
# outside the searched corpus.
_FGS_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)
_SEED_URL = "https://example.invalid/e2e_fgs_pauline.txt"
# The seed's own search result: the same family's sheet WITH Pauline's row.
# Pauline is the searched subject here, so the sheet's emissions are
# subject-relative to her (INV-01): her own birth row, the couple's
# parent-child rows onto her, her sibling.
_SEED_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
    "children:                  Pauline          20 Apr 1928 Tarutino\n"
)

_RECALL_COMMENT = (
    "synthetic fixture: daughter Pauline, b. 1928, named on a sheet the "
    "first run never reached"
)

_INDEX_NAME = "Gruneberg_Wilhelm_review.json"
_VERDICTS_NAME = "Gruneberg_Wilhelm_review_verdicts.jsonl"


def _config(tmp_path) -> CrawlConfig:
    """The export run's config, pointed at tmp_path so the run's own
    sidecar lookup (sibling-of-the-own-review-index) lands in tmp_path."""
    return CrawlConfig(
        given_name=_ROOT[0],
        surname=_ROOT[1],
        max_tree_search_depth=2,
        max_generations=5,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path,
        fetch_full_documents=True,
        # Orthogonal eligibility axis: this battery pins recall-seed
        # consumption and the review export, and a review recall is often
        # not yet recorded (the gate's admission case 3 refuses and retains
        # exactly those). Run the documented field rollback.
        blood_eligibility_gate=False,
    )


def _stub_transport(monkeypatch, calls: list, seed_responds: bool = True) -> None:
    """Stub the three transport seams on the crawl module: the root's
    search returns the family sheet, the recalled name's search returns
    the updated sheet (when ``seed_responds``), every other search returns
    nothing. ``calls`` records every by-name search in arrival order."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        calls.append((g, s))
        if (g, s) == _ROOT:
            return [SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT)]
        if (g, s) == _RECALLED and seed_responds:
            return [SearchHit(document_url=_SEED_URL, snippet=_SEED_TEXT)]
        return []

    def fake_fetch(session, url, logger):
        return {_FGS_URL: _FGS_TEXT, _SEED_URL: _SEED_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


def _person_by_name(graph, name):
    return next(
        (p for p in graph.people() if (p.primary_given, p.primary_surname) == name),
        None,
    )


def _root_id_in(index: dict) -> str:
    return next(
        p["id"] for p in index["people"]
        if (p["primary_given"], p["primary_surname"]) == _ROOT
    )


def _cli_run(monkeypatch, tmp_path, calls, seed_responds) -> int:
    _stub_transport(monkeypatch, calls, seed_responds)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)
    return cli.main([
        "--given", _ROOT[0], "--surname", _ROOT[1],
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "review", "--yes",
        # The recall sidecar seeds a person who may be outside the blood ring;
        # this e2e pins sidecar consumption, so run the gate rollback.
        "--no-blood-eligibility-gate",
    ])


def _pauline_entry(index: dict):
    return next(
        p for p in index["people"]
        if (p["primary_given"], p["primary_surname"]) == _RECALLED
    )


# ---------------------------------------------------------------------------
# 1. Found-person loop at run_crawl level, then the real export_review
# ---------------------------------------------------------------------------


def test_found_person_recall_runs_the_loop_end_to_end_then_review_exports_it(
    tmp_path, monkeypatch,
):
    """The recall -> seed -> by-name search -> document-welded person ->
    review index proof, at run_crawl level with the real export_review:
    the recalled person carries the extracted facts and the parent-child
    edge, the seed note names the recall id (never the comment), and the
    review index person entry reproduces all of it for the workbench."""
    config = _config(tmp_path)
    # Filed through the real store API before the run, as a reviewer's
    # filing against an earlier export of the same root would be. The
    # anchor stays review metadata; nothing from it is ever used here
    # beyond the id the store minted.
    store = VerdictStore.for_index(tmp_path / _INDEX_NAME)
    rec = store.record_recall_person(
        given=_RECALLED[0], surname=_RECALLED[1],
        relation="child", anchor_person_id="P1", comment=_RECALL_COMMENT,
    )
    before = store.path.read_bytes()

    calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, calls)
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}
    graph = crawl.run_crawl(
        config, _LOG, document_texts=document_texts, snippet_texts=snippet_texts,
    )

    # Root first, then the recalled name searched by name exactly once --
    # in the reviewer's filed spelling, like the root's typed name.
    assert calls[0] == _ROOT
    assert calls.count(_RECALLED) == 1

    root = _person_by_name(graph, _ROOT)
    pauline = _person_by_name(graph, _RECALLED)
    assert root is not None and pauline is not None
    assert pauline.depth_discovered == config.max_tree_search_depth
    # The seed's own document supplied the birth data (her searched search
    # returned the sheet naming her) ...
    assert "1928" in (pauline.birth_year or "")
    assert pauline.birth_place == "Tarutino"
    # ... and welded her identity to the root's component (INV-01: her
    # sheet's couple rows were extracted from her subject perspective).
    edge = next(
        (r for r in graph.relationships()
         if r.type == "parent-child"
         and r.person_a == root.id and r.person_b == pauline.id),
        None,
    )
    assert edge is not None, "the recalled person carries no parent-child edge to the root"
    assert edge.evidence.document_url == _SEED_URL

    note_text = next((n for n in pauline.notes if rec["fact_id"] in n), None)
    assert note_text is not None, "the seeded person must carry its provenance note"
    assert note_text.startswith("Directly searched: a live review missing-person recall")
    assert note_text.endswith("named this person.")
    # INV-05: the reviewer's comment is never in the note.
    assert _RECALL_COMMENT not in " | ".join(pauline.notes)

    # The crawl is a read-only consumer: the sidecar is byte-identical.
    assert store.path.read_bytes() == before

    # The real export_review: the review index's person entry carries the
    # seed identity, the facts and the note -- the workbench surface.
    index_path = tmp_path / _INDEX_NAME
    export_review(
        graph, document_texts, snippet_texts,
        index_path, tmp_path / "Gruneberg_Wilhelm_review_documents",
        subject_given=_ROOT[0], subject_surname=_ROOT[1],
        linked_ids=None,
        review_graphs_dir=tmp_path / "Gruneberg_Wilhelm_review_graphs",
        logger=_LOG,
    )
    index = json.loads(index_path.read_text(encoding="utf-8"))
    entry = _pauline_entry(index)
    assert entry["depth_discovered"] == config.max_tree_search_depth
    facts = {f["field"]: f["value"] for f in entry["facts"]}
    assert "1928" in facts["birth_year"]
    assert facts["birth_place"] == "Tarutino"
    birth = next(f for f in entry["facts"] if f["field"] == "birth_year")
    assert birth["document_url"] == _SEED_URL, "the seed's own document must cite as provenance"
    assert entry["notes"] == [note_text]
    # The person page's human surface: the note rides as the reviewable
    # warning entry too.
    assert any(w["text"] == note_text for w in entry["warnings"])
    # INV-05 on the export surface: the comment never left the store.
    assert _RECALL_COMMENT not in index_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 2. Re-run consumption through the REAL cli.main
# ---------------------------------------------------------------------------


def test_rerun_through_real_cli_consumes_its_own_sidecar(monkeypatch, tmp_path):
    """The offline demo: cli.main run 1 writes the review index; a live
    recall is filed against that index via the real VerdictStore API;
    cli.main run 2 with the SAME root and dir consumes its own sidecar
    (zero operator steps), searches the recalled name, and regenerates
    the review index carrying the recalled person with facts, welded to
    the root's family, with the seed note."""
    calls: list[tuple[str, str]] = []
    run_args = [
        "--given", _ROOT[0], "--surname", _ROOT[1],
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "review", "--yes",
    ]

    # --- run 1: the reviewed export is written; nothing is seeded ---
    assert _cli_run(monkeypatch, tmp_path, calls, seed_responds=False) == 0
    run1_calls = list(calls)

    index_path = tmp_path / _INDEX_NAME
    assert not (tmp_path / _VERDICTS_NAME).exists(), (
        "the crawl never writes verdicts -- only the reviewer's filing does"
    )
    index1 = json.loads(index_path.read_text(encoding="utf-8"))
    assert index1["subject"] == {"given": _ROOT[0], "surname": _ROOT[1]}
    wilhelm_id = _root_id_in(index1)
    assert not any(
        (p["primary_given"], p["primary_surname"]) == _RECALLED
        for p in index1["people"]
    ), "run 1's export must not carry the not-yet-searched recalled person"

    # --- the reviewer files a live recall against that index ---
    store = VerdictStore.for_index(index_path)
    rec = store.record_recall_person(
        given=_RECALLED[0], surname=_RECALLED[1],
        relation="child", anchor_person_id=wilhelm_id, comment=_RECALL_COMMENT,
    )
    sidecar_before = store.path.read_bytes()
    assert run1_calls[0] == _ROOT
    assert _RECALLED not in run1_calls

    # --- run 2: the re-run consumes ITS OWN sidecar, zero operator steps ---
    n_after_run1 = len(calls)
    assert _cli_run(monkeypatch, tmp_path, calls, seed_responds=True) == 0
    run2_calls = calls[n_after_run1:]

    assert run2_calls[0] == _ROOT, "the root is still searched first"
    assert run2_calls.count(_RECALLED) == 1, (
        "the recalled name must be searched by name exactly once on the re-run"
    )

    # The regenerated review index carries the recalled person with the
    # facts her search supplied.
    index2 = json.loads(index_path.read_text(encoding="utf-8"))
    entry = _pauline_entry(index2)
    facts = {f["field"]: f["value"] for f in entry["facts"]}
    assert "1928" in facts["birth_year"]
    assert facts["birth_place"] == "Tarutino"
    # ... welded to the root's family by documents, not by the recall ...
    assert any(
        r["type"] == "parent-child"
        and r["person_a"] == wilhelm_id and r["person_b"] == entry["id"]
        for r in index2["relationships"]
    ), "the seeded person must be welded to the root's family by extracted rows"
    # ... with the provenance note naming her recall id, never the comment.
    note_text = next((n for n in entry["notes"] if rec["fact_id"] in n), None)
    assert note_text is not None
    assert note_text.startswith("Directly searched: a live review missing-person recall")
    assert _RECALL_COMMENT not in " | ".join(entry["notes"])

    # The crawl is a read-only consumer: the sidecar is byte-identical
    # after the re-run.
    assert store.path.read_bytes() == sidecar_before


# ---------------------------------------------------------------------------
# 3. Negative through the real cli path: a cleared report seeds nothing
# ---------------------------------------------------------------------------


def test_cleared_recall_seeds_nothing_through_the_real_cli(monkeypatch, tmp_path):
    """The reviewer clearing a recall is the loop's completion signal: a
    re-run after the clear must not search the recalled name again, and
    the regenerated export must not carry the person (nothing else would
    discover her -- the transport answers nothing for her name)."""
    calls: list[tuple[str, str]] = []
    assert _cli_run(monkeypatch, tmp_path, calls, seed_responds=False) == 0
    n_after_run1 = len(calls)

    index_path = tmp_path / _INDEX_NAME
    wilhelm_id = _root_id_in(json.loads(index_path.read_text(encoding="utf-8")))

    store = VerdictStore.for_index(index_path)
    rec = store.record_recall_person(
        given=_RECALLED[0], surname=_RECALLED[1],
        relation="child", anchor_person_id=wilhelm_id,
    )
    store.clear(
        fact_id=rec["fact_id"], person_id=rec["person_id"], fact_kind=rec["fact_kind"],
    )
    assert store.recalls() == {}, "the tombstoned recall must be gone from the live set"

    assert _cli_run(monkeypatch, tmp_path, calls, seed_responds=True) == 0
    run2_calls = calls[n_after_run1:]

    assert run2_calls.count(_RECALLED) == 0, (
        "a cleared report must seed nothing -- the clear is the completion signal"
    )
    index2 = json.loads(index_path.read_text(encoding="utf-8"))
    assert not any(
        (p["primary_given"], p["primary_surname"]) == _RECALLED
        for p in index2["people"]
    )