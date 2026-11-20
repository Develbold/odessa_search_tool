"""The slice's demo proof (R036): a normal run through the real CLI writes
a self-contained review export -- every document_url in the index resolves
inside the output directory, the index references no .odessa_cache path,
and a copy of ONLY the review artifacts re-reads complete (fresh-checkout
simulation with zero cache access and zero network).

MEM033 pair-proof pattern / tests/test_crawl_fact_sources_e2e.py fixture
style: all transport stubbed, synthetic pool names only. Unlike the fact-
sources e2e (which calls run_crawl directly), every test here drives
cli.main so the REAL run_crawl AND the real export wiring are both under
test: run_crawl fills the out-param dicts, the export leg consumes them.
"""

from __future__ import annotations

import hashlib
import json
import shutil

from odessa_tool import cli, crawl
from odessa_tool.models import SearchHit

_FGS_URL = "https://example.invalid/fgs_doc.txt"
_REG_URL = "https://example.invalid/reg_doc.txt"

# Family-group sheet: husband has birth + death + sex, wife has birth +
# sex + a marriage remark (so a marriage is recorded with provenance),
# one child links both parents. Same row grammar as
# tests/test_crawl_fact_sources_e2e.py (2+ space column separator).
_FGS_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)

# Register-format: birth records with Father and Mother columns (REG-FM),
# identical layout to tests/test_crawl_fact_sources_e2e.py's _REG_TEXT.
# No row matches the crawl subject, so the document is fetched and stored
# but cites nothing -- the uncited-fetched-URL case.
_REG_TEXT = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge\n"
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14\n"
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14\n"
    "Steinmark, Pauline            25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14\n"
    "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109\n"
    "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8\n"
    "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14\n"
)

_INDEX_NAME = "GruneWoltdamm_Wilhelm_review.json"
_DOCS_NAME = "GruneWoltdamm_Wilhelm_review_documents"
_GRAPHS_NAME = "GruneWoltdamm_Wilhelm_review_graphs"


def _stub_transport(monkeypatch, hits: list[SearchHit]) -> None:
    """All transport stubbed: the subject search returns ``hits``, every
    other search returns nothing, fetch_document serves the two fixtures."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            return list(hits)
        return []

    def fake_fetch(session, url, logger):
        if url == _FGS_URL:
            return _FGS_TEXT
        if url == _REG_URL:
            return _REG_TEXT
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


def _run_cli(monkeypatch, tmp_path, *extra_args) -> int:
    _stub_transport(
        monkeypatch,
        [
            SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT),
            SearchHit(document_url=_REG_URL, snippet=_REG_TEXT),
        ],
    )
    return cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes", *extra_args,
    ])


def _load_index(output_dir):
    return json.loads((output_dir / _INDEX_NAME).read_text(encoding="utf-8"))


def _cited_urls(index) -> set[str]:
    """Every document_url any reviewable item cites."""
    urls: set[str] = set()
    for person in index["people"]:
        for fact in person["facts"]:
            if fact["document_url"]:
                urls.add(fact["document_url"])
    for rel in index["relationships"]:
        if rel["evidence"]["document_url"]:
            urls.add(rel["evidence"]["document_url"])
    for marriage in index["marriages"]:
        for fact in marriage["facts"]:
            if fact["document_url"]:
                urls.add(fact["document_url"])
    return urls


def _entries_by_url(index) -> dict[str, dict]:
    return {entry["url"]: entry for entry in index["documents"]}


def _stored_text(documents_dir, entry) -> str:
    return json.loads(
        (documents_dir / entry["document"]).read_text(encoding="utf-8")
    )["text"]


def _assert_every_citation_resolves(index, documents_dir) -> None:
    """Every document_url anywhere in the index resolves to a documents
    entry; every non-absent entry's file exists under its sha1 name."""
    entries = _entries_by_url(index)
    cited = _cited_urls(index)
    assert cited, "no citations in the index -- the fixture produced no provenance"
    for url in cited:
        assert url in entries, f"cited url {url!r} missing from the documents store"
        entry = entries[url]
        if entry["kind"] == "absent":
            assert entry["document"] is None
            continue
        assert entry["document"] is not None
        path = documents_dir / entry["document"]
        assert path.is_file(), f"documents file missing for {url!r}: {path}"
        assert entry["document"] == f"{hashlib.sha1(url.encode()).hexdigest()}.json", (
            f"non-deterministic store filename for {url!r}: {entry['document']}"
        )


def _assert_facts_cite_held_text(index, documents_dir) -> None:
    """Every reviewable item's evidence text appears verbatim in the
    stored document text -- the snippet-vs-store contract (R-snip): the
    provenance names text that is really there, for person facts,
    relationship edges and marriage facts alike. (Derived values like a
    column-assigned sex are deliberately not asserted: the honest
    provenance is the evidence text, not the value.)"""
    entries = _entries_by_url(index)

    def assert_cited_snippet(fact_id, document_url, evidence_text):
        entry = entries.get(document_url) if document_url else None
        if entry is None or entry["kind"] == "absent":
            return
        text = _stored_text(documents_dir, entry)
        if evidence_text:
            assert evidence_text in text, (
                f"evidence for {fact_id!r} not found in the stored document"
            )

    for person in index["people"]:
        for fact in person["facts"]:
            assert_cited_snippet(
                fact["fact_id"], fact["document_url"], fact["evidence_text"])
    for rel in index["relationships"]:
        evidence = rel["evidence"]
        assert_cited_snippet(
            rel["fact_id"], evidence["document_url"], evidence["evidence_text"])
    for marriage in index["marriages"]:
        for fact in marriage["facts"]:
            assert_cited_snippet(
                fact["fact_id"], fact["document_url"], fact["evidence_text"])


def _assert_self_contained(index_text: str, forbidden_paths: list[str]) -> None:
    assert ".odessa_cache" not in index_text, "index references the HTTP cache"
    for forbidden in forbidden_paths:
        assert forbidden not in index_text, f"absolute path leaked into the index: {forbidden}"


def test_default_run_writes_a_self_contained_review_export(monkeypatch, tmp_path):
    """The demo: a plain cli.main run (default formats, no --formats flag)
    writes a complete review session into --output-dir, and a copy of only
    that output re-reads complete."""
    assert _run_cli(monkeypatch, tmp_path) == 0

    index_path = tmp_path / _INDEX_NAME
    documents_dir = tmp_path / _DOCS_NAME
    graphs_dir = tmp_path / _GRAPHS_NAME
    assert index_path.is_file(), "review index not written"
    assert documents_dir.is_dir(), "documents store not written"
    assert not graphs_dir.exists(), (
        "a default run must not pre-render an export-time graph store"
    )

    index_text = index_path.read_text(encoding="utf-8")
    index = json.loads(index_text)
    _assert_self_contained(index_text, [str(tmp_path)])

    # (a) people / relationships / marriages with provenance
    assert index["subject"] == {"given": "Wilhelm", "surname": "Gruneberg"}
    assert index["documents_dir"] == _DOCS_NAME
    assert len(index["people"]) >= 3, "husband, wife and child expected"
    assert index["relationships"], "parent-child/spouse edges expected"
    assert index["marriages"], "the wife row's m. 1922 remark should record a marriage"
    # M048/S04 (D151): every person and reviewable fact carries the
    # additive cross-crawl id; the in-run id keeps its old shape.
    for person in index["people"]:
        assert len(person["stable_id"]) == 40
        for fact in person["facts"]:
            assert fact["stable_fact_id"] == (
                f"{person['stable_id']}/{fact['field']}"
            )
    for rel in index["relationships"]:
        assert rel["stable_fact_id"].startswith(f"rel/{rel['type']}/")
        assert rel["stable_fact_id"] != rel["fact_id"]
    for marriage in index["marriages"]:
        for fact in marriage["facts"]:
            assert fact["stable_fact_id"].startswith("marriage/")
            assert fact["stable_fact_id"] != fact["fact_id"]
    for rel in index["relationships"]:
        assert rel["evidence"]["document_url"] == _FGS_URL
        assert rel["evidence"]["evidence_text"]
    marriage = index["marriages"][0]
    year_fact = next(f for f in marriage["facts"] if f["field"] == "marriage_year")
    assert year_fact["value"] == "1922"
    assert year_fact["document_url"] == _FGS_URL
    assert year_fact["evidence_text"]
    assert year_fact["fact_id"].startswith("marriage/")

    # (b) every citation resolves; both processed documents are stored --
    # the cited FGS sheet AND the uncited-but-fetched register document.
    entries = _entries_by_url(index)
    _assert_every_citation_resolves(index, documents_dir)
    assert entries[_FGS_URL]["kind"] == "document"
    assert entries[_REG_URL]["kind"] == "document", (
        "the store is every document the crawl processed, cited or not"
    )

    # (c) every person fact's evidence/value appears in the stored text
    _assert_facts_cite_held_text(index, documents_dir)

    # No export-time graph store and no per-person graph keys: the
    # explorer renders each family on demand from the index alone.
    assert "graphs_dir" not in index
    assert all("graph" not in person for person in index["people"])

    # (e) fresh-checkout simulation: copy ONLY the review artifacts to a
    # second directory and re-resolve every reference from the copy alone.
    fresh = tmp_path / "fresh_checkout"
    fresh.mkdir()
    index_copy = fresh / _INDEX_NAME
    docs_copy = fresh / _DOCS_NAME
    shutil.copy2(index_path, index_copy)
    shutil.copytree(documents_dir, docs_copy)

    copied_text = index_copy.read_text(encoding="utf-8")
    copied_index = json.loads(copied_text)
    _assert_self_contained(copied_text, [str(tmp_path), str(fresh)])
    _assert_every_citation_resolves(copied_index, docs_copy)
    _assert_facts_cite_held_text(copied_index, docs_copy)

    # The copied index is enough to render the family graphs on demand;
    # the rendered sheets are real clickable SVGs.
    from odessa_tool.review_graph_render import render_person_svg_bytes

    endpoint_ids = {
        endpoint
        for rel in copied_index["relationships"]
        for endpoint in (rel["person_a"], rel["person_b"])
    }
    assert endpoint_ids, "fixture family has relationships -- graphs expected"
    for person_id in sorted(endpoint_ids):
        svg_bytes = render_person_svg_bytes(copied_index, person_id)
        assert svg_bytes.startswith(b"<?xml") and b"<svg" in svg_bytes, (
            f"on-demand graph for {person_id} is not an SVG document"
        )
        assert b"<a xlink:href" in svg_bytes, (
            f"on-demand graph for {person_id} carries no per-node hyperlinks"
        )


def test_no_fetch_documents_run_serves_the_processed_snippets(monkeypatch, tmp_path):
    """Q7 negative: --no-fetch-documents never fetches, so every cited URL
    resolves to the snippet the engine actually processed (kind=snippet),
    and an uncited snippet URL has no store entry at all (a snippet that
    cites nothing has no review session to serve)."""
    assert _run_cli(monkeypatch, tmp_path, "--no-fetch-documents") == 0

    index = json.loads((tmp_path / _INDEX_NAME).read_text(encoding="utf-8"))
    documents_dir = tmp_path / _DOCS_NAME
    entries = _entries_by_url(index)

    cited = _cited_urls(index)
    assert _FGS_URL in cited
    assert entries[_FGS_URL]["kind"] == "snippet"
    assert _stored_text(documents_dir, entries[_FGS_URL]) == _FGS_TEXT
    # Nothing was fetched: no document-kind entries exist anywhere.
    assert all(entry["kind"] == "snippet" for entry in entries.values())
    # The register document was processed (its snippet was) but cites
    # nothing, so it has no review session to serve.
    assert _REG_URL not in entries

    _assert_every_citation_resolves(index, documents_dir)
    _assert_facts_cite_held_text(index, documents_dir)


def test_crawl_that_finds_nothing_still_writes_a_valid_review_export(monkeypatch, tmp_path):
    """Q7 negative: a crawl whose searches return nothing still writes a
    valid, empty review export -- the subject alone, no facts, no files."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search(*args, **kwargs):
        return []

    def fake_fetch(session, url, logger):  # pragma: no cover - must not be reached
        raise AssertionError("nothing to fetch")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0

    index = json.loads((tmp_path / _INDEX_NAME).read_text(encoding="utf-8"))
    assert index["subject"] == {"given": "Wilhelm", "surname": "Gruneberg"}
    assert len(index["people"]) == 1
    assert index["people"][0]["facts"] == []
    assert index["relationships"] == []
    assert index["marriages"] == []
    assert index["documents"] == []
    _assert_self_contained(
        (tmp_path / _INDEX_NAME).read_text(encoding="utf-8"), [str(tmp_path)]
    )

def test_register_inference_marker_rides_as_note_not_snippet(monkeypatch, tmp_path):
    """R-snip guard at the register path: a single-part father cell makes
    the parser infer the surname from the family surname. The marker
    must ride as the display-only evidence_note while evidence_text
    stays the bare row -- a verbatim substring of the stored text -- for
    the sex fact AND the parent-child edge, and every other snippet in
    the export stays matched too."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Christiana", "Quellenfeld"):
            return [SearchHit(document_url=_REG_URL, snippet=_REG_TEXT)]
        return []

    def fake_fetch(session, url, logger):
        return {_REG_URL: _REG_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)
    assert cli.main([
        "--given", "Christiana", "--surname", "Quellenfeld",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "review", "--yes",
    ]) == 0

    index = json.loads(
        (tmp_path / "Quellenfeld_Christiana_review.json").read_text(encoding="utf-8"))
    documents_dir = tmp_path / "Quellenfeld_Christiana_review_documents"
    _assert_facts_cite_held_text(index, documents_dir)

    row = next(
        line for line in _REG_TEXT.splitlines() if line.startswith("Quellenfeld, Christiana")
    )
    marker = "(father's surname inferred from the family surname)"
    father = next(p for p in index["people"] if p["primary_given"] == "Peter")
    sex_fact = next(f for f in father["facts"] if f["field"] == "sex")
    # The snippet is the bare row -- a plain substring of what was stored;
    # the marker rides separately, display-only.
    assert sex_fact["evidence_text"] == row[:400]
    assert marker not in sex_fact["evidence_text"]
    assert sex_fact["evidence_note"] == marker
    assert sex_fact["evidence_text"] in _stored_text(documents_dir, _entries_by_url(index)[_REG_URL])

    edge = next(
        r for r in index["relationships"]
        if r["type"] == "parent-child" and r["person_a"] == father["id"]
    )
    assert edge["evidence"]["evidence_text"] == row[:400]
    assert marker not in edge["evidence"]["evidence_text"]
    assert edge["evidence"]["evidence_note"] == marker


# ---------------------------------------------------------------------------
# S03 T02: linked-GEDCOM membership stamps at the CLI level
# ---------------------------------------------------------------------------


def _indi_names(ged_path):
    """The NAME values of the INDI records a GEDCOM file contains (the
    GEDCOM writer remaps person ids to @Ix@ xrefs, so names are the
    cross-export handle). NAME lines are tracked per record, so the
    SUBM record's NAME never pollutes the set."""
    names = []
    in_indi = False
    for line in ged_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("0 "):
            in_indi = line.endswith(" INDI")
        elif in_indi and line.startswith("1 NAME "):
            names.append(line[len("1 NAME "):])
    return names


def test_default_run_stamps_linked_gedcom_membership_matching_the_linked_gedcom(
    monkeypatch, tmp_path,
):
    """S03 T02: a gedcom+review run (the defaults) stamps every index
    person entry with linked_gedcom, and the linked_gedcom-true set
    agrees with the people the linked GEDCOM export actually contains
    (same membership set write_gedcom received as only_person_ids).
    Entry sets are compared by exported NAME strings -- the GEDCOM
    remaps person ids to @Ix@ xrefs, so the original Pn ids do not
    appear there."""
    assert _run_cli(monkeypatch, tmp_path) == 0

    index = _load_index(tmp_path)
    people = index["people"]
    assert people, "fixture produced no people"

    # Every index person entry carries the bool -- linked and unlinked
    # alike -- so the explorer can badge without guessing.
    for person in people:
        assert "linked_gedcom" in person, (
            f"person {person['id']} entry carries no linked_gedcom stamp"
        )
        assert isinstance(person["linked_gedcom"], bool)
    # Schema 2 (M065/S02, D193): additive ``statements`` per person beside
    # the unchanged ``facts``; both loaders accept schema_version 1 and 2.
    assert index["schema_version"] == 2, "schema 2: additive statements per person"

    # The linked-true set is exactly the linked GEDCOM's INDI contents.
    true_names = {
        f"{person['primary_given']} /{person['primary_surname']}/"
        for person in people if person["linked_gedcom"]
    }
    assert true_names, "the subject at least is always linked"
    exported = set(_indi_names(tmp_path / "GruneWoltdamm_Wilhelm_linked.ged"))
    assert exported == true_names, (
        "the linked_gedcom-true index entries must agree with the people "
        "written into the exported linked GEDCOM"
    )
    # The stamp filters: the linked GEDCOM lists the stamped people only,
    # and the plain (full) GEDCOM lists at least the same set.
    full_exported = set(_indi_names(tmp_path / "GruneWoltdamm_Wilhelm.ged"))
    assert exported <= full_exported, (
        "the linked GEDCOM is a subset of the full one"
    )


def test_review_only_run_serves_the_index_unmarked(monkeypatch, tmp_path):
    """S03 T02: a review-only export wrote no linked GEDCOM -- the index
    carries 'linked_gedcom' nowhere (the honest unmarked list, byte-
    identical to the pre-S03 shape), and no .ged is written."""
    assert _run_cli(monkeypatch, tmp_path, "--formats", "review") == 0

    index_text = (tmp_path / _INDEX_NAME).read_text(encoding="utf-8")
    assert "linked_gedcom" not in index_text, (
        "a review-only export serves the list honestly without the badge field"
    )
    assert not (tmp_path / "GruneWoltdamm_Wilhelm.ged").exists()
    assert not (tmp_path / "GruneWoltdamm_Wilhelm_linked.ged").exists()
